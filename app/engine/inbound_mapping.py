"""Động cơ ánh xạ 6 nguồn Business Logic an toàn (0 eval) cho Inbound Data API (Task 1017 Bước 2).

Hỗ trợ đầy đủ 6 nhóm nguồn cấu hình hóa:
1. ``PAYLOAD``: trích xuất JSONPath phân biệt vắng mặt (absent) vs gửi tường minh ``null``
   (``missing_policy``: ``KEEP_OLD`` | ``SET_NULL`` | ``USE_DEFAULT``) + chuẩn hóa ``norm``.
2. ``CONSTANT``: hằng số cố định.
3. ``SYSTEM``: 9 biến hệ thống whitelist (``$now_vn``, ``$now_utc``, ``$today_vn``, ``$uuid4``,
   ``$ulid``, ``$api_code``, ``$idempotency_key``, ``$batch_id``, ``$http_method``).
4. ``EXPR``: biểu thức tính toán ``Decimal`` / chuỗi dùng AST whitelist nghiêm ngặt (0 ``eval``).
5. ``LOOKUP_DERIVE``: tra cứu bổ sung theo lô ``<= 500`` (0 N+1) từ ``RECON_LOOKUP_CODE`` hoặc ``RECON_DS_*``.
6. ``AUTO_KEY`` (``UUIDV7`` / ``ULID`` / ``DB_IDENTITY``) & ``PARENT_REF`` (``$parent.__ID``, ``$parent.<COL>``).

Cờ phạm vi ghi ``write_on``: ``ALWAYS`` | ``INSERT_ONLY`` | ``UPDATE_ONLY`` | ``IGNORE``.
"""

from __future__ import annotations

import ast
import re
import secrets
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation, Overflow
from typing import Any

from sqlalchemy import Connection, select, text
from sqlalchemy import inspect as sa_inspect

from app.db.dialect import adapt_dataset_bind_value, resolve_conn_dialect_name
from app.db.helpers import ORACLE_SAFE_IN_CHUNK, chunked_values
from app.db.metadata import recon_lookup_code
from app.engine.json_extract import (
    _compile_json_path,
    _IndexToken,
    _KeyToken,
    _PathToken,
    _WildcardToken,
)
from app.engine.normalize import _apply_norm_ops
from app.engine.sql_dialect import quote_identifier
from app.schemas.dataset import validate_dataset_col_name, validate_dataset_table_name
from app.schemas.inbound_api import (
    ALLOWED_SYSTEM_VARS,
    AutoKeyKind,
    FieldMappingSpec,
    LookupDeriveConfig,
    MappingSourceType,
    MissingPolicy,
    WriteOnPolicy,
    parse_field_mapping_spec,
)

VN_TZ = timezone(timedelta(hours=7))
_CROCKFORD_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

MAX_EXPR_LENGTH = 500
MAX_EXPR_NODES = 80
MAX_EXPR_DEPTH = 12
_ALLOWED_EXPR_FUNCS = frozenset({"round", "coalesce", "concat", "if_else"})

# Quét chuỗi literal giữ nguyên, chỉ thay thế biến $parent.* hoặc $<system_var> ngoài chuỗi
_EXPR_TOKEN_RE = re.compile(
    r"""(?P<str>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")|(?P<sym>\$(?:parent\.(?:__ID|[A-Za-z][A-Za-z0-9_]*)|[A-Za-z][A-Za-z0-9_]*))"""
)


@dataclass
class TargetMappingEvalResult:
    """Kết quả đánh giá ánh xạ cho toàn bộ bản ghi của 1 Target."""

    specs: dict[str, FieldMappingSpec]
    records: list[dict[str, Any]]
    row_present_cols: list[set[str]]
    col_write_on: dict[str, WriteOnPolicy]
    col_missing_policy: dict[str, MissingPolicy | None]
    db_identity_cols: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Bộ sinh khóa tự động thuần stdlib (UUIDv7 RFC 9562 & ULID Crockford B32)
# ---------------------------------------------------------------------------


def generate_uuidv7() -> str:
    """Sinh UUIDv7 chuẩn RFC 9562 (48-bit Unix ms + version 7 + variant 10 + 74-bit random)."""
    ts_ms = time.time_ns() // 1_000_000
    rand_bytes = secrets.token_bytes(10)
    rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF
    rand_b = int.from_bytes(rand_bytes[2:], "big") & ((1 << 62) - 1)
    val = (
        ((ts_ms & ((1 << 48) - 1)) << 80)
        | (0x7 << 76)
        | (rand_a << 64)
        | (0b10 << 62)
        | rand_b
    )
    return str(uuid.UUID(int=val))


def generate_ulid() -> str:
    """Sinh ULID 26 ký tự Crockford Base32 (48-bit Unix ms + 80-bit random, sắp xếp được theo thời gian)."""
    ts_ms = time.time_ns() // 1_000_000
    rand_80 = int.from_bytes(secrets.token_bytes(10), "big")
    combined = ((ts_ms & ((1 << 48) - 1)) << 80) | rand_80
    chars: list[str] = []
    for _ in range(26):
        chars.append(_CROCKFORD_B32[combined & 0x1F])
        combined >>= 5
    chars.reverse()
    return "".join(chars)


# ---------------------------------------------------------------------------
# 2. Trích xuất JSONPath có phân biệt hiện diện (absent vs explicit null)
# ---------------------------------------------------------------------------


def _eval_tokens_with_presence(
    current: Any,
    tokens: Sequence[_PathToken],
    pos: int = 0,
) -> tuple[bool, Any]:
    while pos < len(tokens):
        tok = tokens[pos]
        if isinstance(tok, _KeyToken):
            if isinstance(current, Mapping) and tok.key in current:
                current = current[tok.key]
            else:
                return False, None
            pos += 1
        elif isinstance(tok, _IndexToken):
            if isinstance(current, Sequence) and not isinstance(current, (str, bytes, bytearray)):
                if 0 <= tok.index < len(current):
                    current = current[tok.index]
                else:
                    return False, None
            else:
                return False, None
            pos += 1
        else:
            if not isinstance(current, Sequence) or isinstance(current, (str, bytes, bytearray)):
                return False, None
            remaining = tokens[pos + 1 :]
            projected: list[Any] = []
            for elem in current:
                ok, sub = _eval_tokens_with_presence(elem, remaining, 0)
                if not ok:
                    continue
                if isinstance(sub, list) and remaining:
                    projected.extend(sub)
                else:
                    projected.append(sub)
            return True, projected
    return True, current


def extract_json_path_with_presence(record: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    """Trả về ``(is_present, value)`` để phân biệt key vắng mặt ``(False, None)`` vs gửi tường minh ``null`` ``(True, None)``."""
    raw = (path or "").strip()
    if not raw or raw == "$":
        return True, record
    if raw in record:
        return True, record[raw]
    tokens = _compile_json_path(raw)
    if not tokens:
        return True, record
    return _eval_tokens_with_presence(record, tokens, 0)


def is_json_path_present(record: Mapping[str, Any], path: str) -> bool:
    """Kiểm tra khóa chứa mảng con (vd ``$.lines[*]`` -> ``lines``) có xuất hiện tường minh trong bản ghi cha hay không.

    Dùng cho ``REPLACE_BY_PARENT_KEY`` khi ``UPDATE`` Master:
    - Không gửi ``lines`` -> ``False`` (giữ nguyên toàn bộ dòng con hiện có).
    - Gửi ``lines: []`` hoặc ``lines: [...]`` -> ``True`` (thay thế dòng con).
    - Gửi ``lines: null`` -> ``False`` (không vô tình xóa sạch dòng con).
    """
    raw = (path or "").strip()
    if not raw or raw == "$":
        return True
    tokens = _compile_json_path(raw)
    if not tokens:
        return True
    prefix_tokens: list[_PathToken] = []
    for tok in tokens:
        if isinstance(tok, _WildcardToken):
            break
        prefix_tokens.append(tok)
    if not prefix_tokens:
        return True
    present, val = _eval_tokens_with_presence(record, prefix_tokens, 0)
    return present and val is not None


# ---------------------------------------------------------------------------
# 3. Chuẩn hóa đặc tả field_mapping (tương thích ngược Task 1015/1016)
# ---------------------------------------------------------------------------


def normalize_field_mapping(field_mapping: Mapping[str, Any] | None) -> dict[str, FieldMappingSpec]:
    """Chuẩn hóa toàn bộ ``field_mapping`` về ``dict[COL_NAME, FieldMappingSpec]``."""
    if not field_mapping:
        return {}
    out: dict[str, FieldMappingSpec] = {}
    for col_k, raw_spec in field_mapping.items():
        col_name = validate_dataset_col_name(str(col_k))
        out[col_name] = parse_field_mapping_spec(raw_spec)
    return out


# ---------------------------------------------------------------------------
# 4. Bộ đánh giá biểu thức EXPR qua AST whitelist (0 eval, tính bằng Decimal)
# ---------------------------------------------------------------------------


def _to_decimal_expr(val: Any) -> Decimal:
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Giá trị không thể chuyển sang số Decimal: {val!r}")
    if isinstance(val, Decimal):
        dec = val
    elif isinstance(val, int):
        dec = Decimal(val)
    elif isinstance(val, float):
        dec = Decimal(str(val))
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            raise ValueError("Chuỗi số rỗng trong biểu thức EXPR")
        try:
            dec = Decimal(s)
        except InvalidOperation as exc:
            raise ValueError(f"Chuỗi không phải số hợp lệ trong EXPR: {val!r}") from exc
    else:
        raise ValueError(f"Kiểu giá trị không hỗ trợ phép toán số học: {type(val).__name__}")
    if not dec.is_finite():
        raise ValueError(f"Giá trị số không hữu hạn trong EXPR: {val!r}")
    return dec


def _try_decimal_expr(val: Any) -> Decimal | None:
    try:
        return _to_decimal_expr(val)
    except ValueError:
        return None


def _stringify_expr(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, Decimal):
        return format(val, "f")
    return str(val)


def _fn_round(*args: Any) -> Any:
    if not 1 <= len(args) <= 2:
        raise ValueError("Hàm round(val, ndigits=0) nhận 1 hoặc 2 tham số")
    val = args[0]
    if val is None:
        return None
    dec = _to_decimal_expr(val)
    ndigits = int(_to_decimal_expr(args[1])) if len(args) == 2 else 0
    if ndigits < -10 or ndigits > 12:
        raise ValueError("Số chữ số làm tròn trong round() phải nằm trong [-10, 12]")
    quant = Decimal(10) ** (-ndigits)
    try:
        out = dec.quantize(quant, rounding=ROUND_HALF_UP)
    except (InvalidOperation, Overflow) as exc:
        raise ValueError("Giá trị số quá lớn hoặc không hợp lệ khi gọi round() trong EXPR") from exc
    if not out.is_finite():
        raise ValueError("Kết quả hàm round() không phải số hữu hạn")
    return out


def _fn_coalesce(*args: Any) -> Any:
    for arg in args:
        if arg is None:
            continue
        if isinstance(arg, str) and arg.strip() == "":
            continue
        return arg
    return None


def _fn_concat(*args: Any) -> str:
    return "".join(_stringify_expr(a) for a in args)


def _fn_if_else(*args: Any) -> Any:
    if len(args) != 3:
        raise ValueError("Hàm if_else(cond, true_val, false_val) cần đúng 3 tham số")
    cond, true_val, false_val = args
    return true_val if bool(cond) else false_val


_EXPR_FUNC_MAP: dict[str, Callable[..., Any]] = {
    "round": _fn_round,
    "coalesce": _fn_coalesce,
    "concat": _fn_concat,
    "if_else": _fn_if_else,
}


def _rewrite_dollar_symbols(expr: str) -> tuple[str, dict[str, str]]:
    """Thay biến ``$parent.*`` / ``$var`` ngoài chuỗi literal bằng định danh tạm hợp lệ cho ``ast.parse``."""
    sym_map: dict[str, str] = {}

    def _repl(match: re.Match[str]) -> str:
        if match.group("str") is not None:
            return match.group("str")
        raw_sym = match.group("sym")
        placeholder = f"__rh_sym_{len(sym_map)}__"
        sym_map[placeholder] = raw_sym
        return placeholder

    rewritten = _EXPR_TOKEN_RE.sub(_repl, expr)
    return rewritten, sym_map


def _validate_expr_ast(node: ast.AST, sym_map: Mapping[str, str]) -> None:
    nodes_count = 0

    def _walk(cur: ast.AST, depth: int) -> None:
        nonlocal nodes_count
        nodes_count += 1
        if nodes_count > MAX_EXPR_NODES:
            raise ValueError(f"Biểu thức EXPR vượt quá giới hạn {MAX_EXPR_NODES} nút AST")
        if depth > MAX_EXPR_DEPTH:
            raise ValueError(f"Biểu thức EXPR lồng sâu quá {MAX_EXPR_DEPTH} cấp")

        if isinstance(cur, ast.Expression):
            _walk(cur.body, depth + 1)
        elif isinstance(cur, ast.Constant):
            if not isinstance(cur.value, (int, float, str, bool, type(None))):
                raise ValueError(f"Hằng số không được phép trong EXPR: {type(cur.value).__name__}")
        elif isinstance(cur, ast.Name):
            if cur.id not in sym_map and cur.id.startswith("__"):
                raise ValueError(f"Định danh dunder bị cấm trong EXPR: {cur.id!r}")
        elif isinstance(cur, ast.Attribute):
            if cur.attr.startswith("__"):
                raise ValueError(f"Truy cập thuộc tính dunder bị cấm trong EXPR: {cur.attr!r}")
            _walk(cur.value, depth + 1)
        elif isinstance(cur, ast.BinOp):
            if not isinstance(cur.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                raise ValueError(f"Toán tử số học không được phép trong EXPR: {type(cur.op).__name__}")
            _walk(cur.left, depth + 1)
            _walk(cur.right, depth + 1)
        elif isinstance(cur, ast.UnaryOp):
            if not isinstance(cur.op, (ast.UAdd, ast.USub, ast.Not)):
                raise ValueError(f"Toán tử đơn ngôi không được phép trong EXPR: {type(cur.op).__name__}")
            _walk(cur.operand, depth + 1)
        elif isinstance(cur, ast.BoolOp):
            if not isinstance(cur.op, (ast.And, ast.Or)):
                raise ValueError(f"Toán tử logic không được phép trong EXPR: {type(cur.op).__name__}")
            for v in cur.values:
                _walk(v, depth + 1)
        elif isinstance(cur, ast.Compare):
            _walk(cur.left, depth + 1)
            for op in cur.ops:
                if not isinstance(op, (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE)):
                    raise ValueError(f"Toán tử so sánh không được phép trong EXPR: {type(op).__name__}")
            for comp in cur.comparators:
                _walk(comp, depth + 1)
        elif isinstance(cur, ast.Call):
            if not isinstance(cur.func, ast.Name):
                raise ValueError("Chỉ cho phép gọi hàm thuần trong danh sách whitelist của EXPR")
            fn_name = cur.func.id.lower()
            if fn_name not in _ALLOWED_EXPR_FUNCS:
                raise ValueError(f"Hàm '{cur.func.id}' không nằm trong whitelist của EXPR")
            if cur.keywords:
                raise ValueError("Không hỗ trợ tham số từ khóa trong hàm EXPR")
            for arg in cur.args:
                _walk(arg, depth + 1)
        else:
            raise ValueError(f"Cú pháp không được phép trong EXPR: {type(cur).__name__}")

    _walk(node, 0)


def _resolve_expr_symbol(raw_sym: str, context: Mapping[str, Any]) -> Any:
    if raw_sym in context:
        return context[raw_sym]
    if raw_sym.startswith("$parent."):
        parent_map = context.get("$parent")
        if isinstance(parent_map, Mapping):
            col_key = raw_sym[len("$parent.") :]
            if col_key in parent_map:
                return parent_map[col_key]
            upper_k = col_key.upper()
            if upper_k in parent_map:
                return parent_map[upper_k]
        return None
    return None


def _compare_expr_pair(op: ast.cmpop, left: Any, right: Any) -> bool:
    if isinstance(op, ast.Eq):
        ld, rd = _try_decimal_expr(left), _try_decimal_expr(right)
        if ld is not None and rd is not None:
            return ld == rd
        return bool(left == right)
    if isinstance(op, ast.NotEq):
        return not _compare_expr_pair(ast.Eq(), left, right)
    if left is None or right is None:
        return False
    ld, rd = _try_decimal_expr(left), _try_decimal_expr(right)
    if ld is not None and rd is not None:
        if isinstance(op, ast.Lt):
            return ld < rd
        if isinstance(op, ast.LtE):
            return ld <= rd
        if isinstance(op, ast.Gt):
            return ld > rd
        if isinstance(op, ast.GtE):
            return ld >= rd
    ls, rs = _stringify_expr(left), _stringify_expr(right)
    if isinstance(op, ast.Lt):
        return ls < rs
    if isinstance(op, ast.LtE):
        return ls <= rs
    if isinstance(op, ast.Gt):
        return ls > rs
    if isinstance(op, ast.GtE):
        return ls >= rs
    return False


def _compile_expr(expr: str) -> tuple[ast.Expression, dict[str, str]]:
    clean = (expr or "").strip()
    if not clean:
        raise ValueError("Biểu thức EXPR không được rỗng")
    if len(clean) > MAX_EXPR_LENGTH:
        raise ValueError(f"Biểu thức EXPR vượt quá {MAX_EXPR_LENGTH} ký tự")
    rewritten, sym_map = _rewrite_dollar_symbols(clean)
    try:
        parsed = ast.parse(rewritten, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Cú pháp biểu thức EXPR không hợp lệ: {exc.msg}") from exc
    if not isinstance(parsed, ast.Expression):
        raise ValueError("Biểu thức EXPR phải là biểu thức đơn")
    _validate_expr_ast(parsed, sym_map)
    return parsed, sym_map


def eval_mapping_expr(
    expr: str,
    context: Mapping[str, Any],
    *,
    compiled_cache: dict[str, tuple[ast.Expression, dict[str, str]]] | None = None,
) -> Any:
    """Đánh giá biểu thức ``EXPR`` an toàn bằng AST whitelist (0 ``eval``, số học ``Decimal``)."""
    clean = (expr or "").strip()
    cached = compiled_cache.get(clean) if compiled_cache is not None else None
    if cached is not None:
        tree, sym_map = cached
    else:
        tree, sym_map = _compile_expr(clean)
        if compiled_cache is not None:
            compiled_cache[clean] = (tree, sym_map)

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or node.value is None or isinstance(node.value, str):
                return node.value
            if isinstance(node.value, (int, float)):
                return Decimal(str(node.value))
            raise ValueError(f"Hằng số không hỗ trợ: {node.value!r}")
        if isinstance(node, ast.Name):
            if node.id in sym_map:
                return _resolve_expr_symbol(sym_map[node.id], context)
            if node.id in context:
                return context[node.id]
            up = node.id.upper()
            if up in context:
                return context[up]
            return None
        if isinstance(node, ast.Attribute):
            base = _eval(node.value)
            if isinstance(base, Mapping):
                if node.attr in base:
                    return base[node.attr]
                up = node.attr.upper()
                return base.get(up)
            return None
        if isinstance(node, ast.UnaryOp):
            val = _eval(node.operand)
            if isinstance(node.op, ast.Not):
                return not bool(val)
            if val is None:
                return None
            dec = _to_decimal_expr(val)
            return dec if isinstance(node.op, ast.UAdd) else -dec
        if isinstance(node, ast.BinOp):
            lv = _eval(node.left)
            rv = _eval(node.right)
            if lv is None or rv is None:
                return None
            ld = _to_decimal_expr(lv)
            rd = _to_decimal_expr(rv)
            try:
                if isinstance(node.op, ast.Add):
                    out_d = ld + rd
                elif isinstance(node.op, ast.Sub):
                    out_d = ld - rd
                elif isinstance(node.op, ast.Mult):
                    out_d = ld * rd
                elif isinstance(node.op, ast.Div):
                    if rd == 0:
                        raise ValueError("Chia cho 0 trong biểu thức EXPR")
                    out_d = ld / rd
                else:
                    raise ValueError(f"Toán tử không hỗ trợ trong EXPR: {type(node.op).__name__}")
            except DivisionByZero as exc:
                raise ValueError("Chia cho 0 trong biểu thức EXPR") from exc
            except (InvalidOperation, Overflow) as exc:
                raise ValueError("Tràn số học hoặc phép toán Decimal không hợp lệ trong biểu thức EXPR") from exc
            if not out_d.is_finite():
                raise ValueError("Kết quả số học trong biểu thức EXPR không hữu hạn")
            return out_d
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                res_val: Any = True
                for v in node.values:
                    res_val = _eval(v)
                    if not bool(res_val):
                        return False
                return True
            for v in node.values:
                if bool(_eval(v)):
                    return True
            return False
        if isinstance(node, ast.Compare):
            cur_left = _eval(node.left)
            for op, comp in zip(node.ops, node.comparators, strict=True):
                cur_right = _eval(comp)
                if not _compare_expr_pair(op, cur_left, cur_right):
                    return False
                cur_left = cur_right
            return True
        if isinstance(node, ast.Call):
            assert isinstance(node.func, ast.Name)
            fn = _EXPR_FUNC_MAP[node.func.id.lower()]
            args = [_eval(a) for a in node.args]
            return fn(*args)
        raise ValueError(f"Nút AST không hỗ trợ: {type(node).__name__}")

    return _eval(tree)


# ---------------------------------------------------------------------------
# 5. Tra cứu bổ sung theo lô LOOKUP_DERIVE (<= 500, 0 N+1)
# ---------------------------------------------------------------------------


def _batch_resolve_lookup_derive(
    conn: Connection,
    cfg: LookupDeriveConfig,
    keys: set[str],
    table_cols_cache: dict[str, dict[str, str] | None],
) -> dict[str, Any]:
    if not keys:
        return {}

    result: dict[str, Any] = {}
    if cfg.source_kind == "LOOKUP_CODE":
        assert cfg.lookup_type is not None
        match_col = recon_lookup_code.c.LOOKUP_CODE if cfg.match_by == "CODE" else recon_lookup_code.c.MEANING
        ret_col_map = {
            "LABEL": recon_lookup_code.c.MEANING,
            "CODE": recon_lookup_code.c.LOOKUP_CODE,
            "DESCRIPTION": recon_lookup_code.c.DESCRIPTION,
            "EXTRA_JSON": recon_lookup_code.c.EXT_ATTRS,
        }
        ret_col = ret_col_map[cfg.return_field]
        for chunk in chunked_values(sorted(keys), ORACLE_SAFE_IN_CHUNK):
            stmt = (
                select(match_col.label("k"), ret_col.label("v"))
                .where(recon_lookup_code.c.LOOKUP_TYPE == cfg.lookup_type)
                .where(recon_lookup_code.c.IS_ACTIVE == "Y")
                .where(match_col.in_(chunk))
            )
            for lrow in conn.execute(stmt).mappings().all():
                if lrow["k"] is not None:
                    result[str(lrow["k"])] = lrow["v"]
        return result

    # DATASET (RECON_DS_* only)
    safe_table = validate_dataset_table_name(cfg.target_table_name)
    assert cfg.key_col is not None and cfg.return_col is not None
    safe_key = validate_dataset_col_name(cfg.key_col)
    safe_ret = validate_dataset_col_name(cfg.return_col)

    if safe_table not in table_cols_cache:
        inspector = sa_inspect(conn)
        if not inspector.has_table(safe_table):
            table_cols_cache[safe_table] = None
        else:
            cols_info: dict[str, str] = {}
            for col in inspector.get_columns(safe_table):
                t_str = str(col.get("type") or "").upper()
                if any(tok in t_str for tok in ("INT", "NUM", "DEC", "REAL", "FLOA", "DOUB")):
                    cols_info[str(col["name"]).upper()] = "NUMBER"
                else:
                    cols_info[str(col["name"]).upper()] = "STRING"
            table_cols_cache[safe_table] = cols_info

    cols_meta = table_cols_cache[safe_table]
    if cols_meta is None or safe_key.upper() not in cols_meta or safe_ret.upper() not in cols_meta:
        return {}

    key_dtype = cols_meta[safe_key.upper()]
    has_del = "__IS_DELETED" in cols_meta
    dialect = resolve_conn_dialect_name(conn)
    q_table = quote_identifier(safe_table, dialect)
    q_key = quote_identifier(safe_key, dialect)
    q_ret = quote_identifier(safe_ret, dialect)
    q_del = quote_identifier("__IS_DELETED", dialect)

    bind_vals: list[Any] = []
    canon_to_str: dict[str, list[str]] = {}
    for k_str in sorted(keys):
        if key_dtype == "NUMBER":
            dec_k = _try_decimal_expr(k_str)
            if dec_k is None:
                continue
            canon = format(Decimal(0) if dec_k == 0 else dec_k.normalize(), "f")
            canon_to_str.setdefault(canon, []).append(k_str)
            bind_vals.append(adapt_dataset_bind_value(dec_k, "NUMBER", dialect))
        else:
            canon_to_str.setdefault(k_str, []).append(k_str)
            bind_vals.append(k_str)

    if not bind_vals:
        return {}

    for chunk in chunked_values(bind_vals, ORACLE_SAFE_IN_CHUNK):
        bind_names = [f"lk_{i}" for i in range(len(chunk))]
        placeholders = ", ".join(f":{name}" for name in bind_names)
        params = {name: val for name, val in zip(bind_names, chunk, strict=True)}
        sql_str = f"SELECT {q_key}, {q_ret} FROM {q_table} WHERE {q_key} IN ({placeholders})"
        if cfg.exclude_deleted and has_del:
            sql_str += f" AND ({q_del} IS NULL OR {q_del} <> 'Y')"
        for db_row in conn.execute(text(sql_str), params).fetchall():
            if db_row[0] is not None:
                raw_db_k = db_row[0]
                if key_dtype == "NUMBER":
                    dec_db = _try_decimal_expr(raw_db_k)
                    db_canon = (
                        format(Decimal(0) if dec_db == 0 else dec_db.normalize(), "f")
                        if dec_db is not None
                        else str(raw_db_k)
                    )
                else:
                    db_canon = str(raw_db_k)
                for orig_k in canon_to_str.get(db_canon, [db_canon]):
                    result[orig_k] = db_row[1]
    return result


# ---------------------------------------------------------------------------
# 6. Hàm đánh giá trung tâm ``evaluate_target_mapping``
# ---------------------------------------------------------------------------


def _resolve_system_var(
    var_name: str,
    *,
    now_utc: datetime,
    sys_ctx: Mapping[str, Any],
) -> Any:
    if var_name == "$now_utc":
        return now_utc.strftime("%Y-%m-%dT%H:%M:%S")
    if var_name == "$now_vn":
        now_vn = now_utc.replace(tzinfo=timezone.utc).astimezone(VN_TZ)
        return now_vn.strftime("%Y-%m-%dT%H:%M:%S")
    if var_name == "$today_vn":
        now_vn = now_utc.replace(tzinfo=timezone.utc).astimezone(VN_TZ)
        return now_vn.strftime("%Y-%m-%d")
    if var_name == "$uuid4":
        return str(uuid.uuid4())
    if var_name == "$ulid":
        return generate_ulid()
    if var_name == "$api_code":
        return str(sys_ctx.get("api_code") or "")
    if var_name == "$idempotency_key":
        return sys_ctx.get("idempotency_key")
    if var_name == "$batch_id":
        return sys_ctx.get("batch_id")
    if var_name == "$http_method":
        return str(sys_ctx.get("http_method") or "POST").upper()
    return None


def _apply_norm_if_needed(val: Any, norm_ops: Sequence[str | dict[str, Any]]) -> Any:
    if not norm_ops or val is None:
        return val
    if isinstance(val, str):
        return _apply_norm_ops(val, list(norm_ops))
    return _apply_norm_ops(str(val), list(norm_ops))


def evaluate_target_mapping(
    raw_records: Sequence[Mapping[str, Any]],
    field_mapping: Mapping[str, Any],
    *,
    conn: Connection | None = None,
    parent_contexts: Sequence[Mapping[str, Any]] | None = None,
    inherited_extras: Sequence[Mapping[str, Any]] | None = None,
    system_context: Mapping[str, Any] | None = None,
    lookup_derive_provider: Callable[[LookupDeriveConfig, set[str]], Mapping[str, Any]] | None = None,
) -> TargetMappingEvalResult:
    """Đánh giá đầy đủ 6 nguồn ánh xạ + theo dõi hiện diện trường + cờ ``write_on`` cho 1 Target."""
    specs = normalize_field_mapping(field_mapping)
    sys_ctx = dict(system_context or {})
    raw_now = sys_ctx.get("now_utc")
    if isinstance(raw_now, datetime):
        now_utc = raw_now.astimezone(timezone.utc).replace(tzinfo=None) if raw_now.tzinfo else raw_now
    else:
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    col_write_on: dict[str, WriteOnPolicy] = {col: sp.write_on for col, sp in specs.items()}
    col_missing_policy: dict[str, MissingPolicy | None] = {col: sp.missing_policy for col, sp in specs.items()}
    db_identity_cols: set[str] = {
        col
        for col, sp in specs.items()
        if sp.source == MappingSourceType.AUTO_KEY and sp.auto_key_kind == AutoKeyKind.DB_IDENTITY
    }

    n_rows = len(raw_records)
    records: list[dict[str, Any]] = [{} for _ in range(n_rows)]
    row_present_cols: list[set[str]] = [set() for _ in range(n_rows)]
    errors: list[str] = []

    lookup_specs: list[tuple[str, FieldMappingSpec]] = []
    expr_specs: list[tuple[str, FieldMappingSpec]] = []

    # Pha 1: PAYLOAD, CONSTANT, SYSTEM, AUTO_KEY, PARENT_REF + inherited_extras cũ
    for idx, raw_rec in enumerate(raw_records):
        out_rec = records[idx]
        present = row_present_cols[idx]
        p_ctx = parent_contexts[idx] if parent_contexts is not None and idx < len(parent_contexts) else {}

        for col_name, sp in specs.items():
            if sp.write_on == WriteOnPolicy.IGNORE:
                continue
            if sp.source == MappingSourceType.LOOKUP_DERIVE:
                if idx == 0:
                    lookup_specs.append((col_name, sp))
                continue
            if sp.source == MappingSourceType.EXPR:
                if idx == 0:
                    expr_specs.append((col_name, sp))
                continue

            if sp.source == MappingSourceType.PAYLOAD:
                assert sp.path is not None
                is_present, val = extract_json_path_with_presence(raw_rec, sp.path)
                if is_present:
                    if val is None:
                        if sp.missing_policy == MissingPolicy.USE_DEFAULT:
                            out_rec[col_name] = _apply_norm_if_needed(sp.default, sp.norm)
                        else:
                            out_rec[col_name] = None
                        present.add(col_name)
                    else:
                        out_rec[col_name] = _apply_norm_if_needed(val, sp.norm)
                        present.add(col_name)
                else:
                    eff_policy = sp.missing_policy or MissingPolicy.KEEP_OLD
                    if eff_policy == MissingPolicy.SET_NULL:
                        out_rec[col_name] = None
                        present.add(col_name)
                    elif eff_policy == MissingPolicy.USE_DEFAULT:
                        out_rec[col_name] = _apply_norm_if_needed(sp.default, sp.norm)
                        present.add(col_name)
                    else:
                        # KEEP_OLD: không đưa vào present (bỏ qua khi UPDATE), nhưng vẫn có default nếu INSERT
                        out_rec[col_name] = (
                            _apply_norm_if_needed(sp.default, sp.norm) if sp.default is not None else None
                        )
            elif sp.source == MappingSourceType.CONSTANT:
                out_rec[col_name] = sp.value
                present.add(col_name)
            elif sp.source == MappingSourceType.SYSTEM:
                assert sp.system_var is not None
                out_rec[col_name] = _resolve_system_var(sp.system_var, now_utc=now_utc, sys_ctx=sys_ctx)
                present.add(col_name)
            elif sp.source == MappingSourceType.AUTO_KEY:
                if sp.auto_key_kind == AutoKeyKind.UUIDV7:
                    out_rec[col_name] = generate_uuidv7()
                    present.add(col_name)
                elif sp.auto_key_kind == AutoKeyKind.ULID:
                    out_rec[col_name] = generate_ulid()
                    present.add(col_name)
                # DB_IDENTITY: do CSDL tự sinh (__ID), không gán cột khi INSERT/UPDATE
            elif sp.source == MappingSourceType.PARENT_REF:
                assert sp.parent_ref is not None
                p_col = sp.parent_ref[len("$parent.") :]
                p_val = p_ctx.get(p_col) if p_col in p_ctx else p_ctx.get(p_col.upper())
                out_rec[col_name] = p_val
                if p_val is not None:
                    present.add(col_name)

        # Kế thừa khóa cha dạng legacy parent_key_inherit (nếu chưa có giá trị)
        if inherited_extras is not None and idx < len(inherited_extras):
            for inh_col, inh_val in inherited_extras[idx].items():
                col_u = str(inh_col).upper()
                if col_u not in out_rec or out_rec[col_u] is None:
                    out_rec[col_u] = inh_val
                    if inh_val is not None:
                        present.add(col_u)

    # Pha 2: Batched LOOKUP_DERIVE (0 N+1)
    if lookup_specs and n_rows > 0:
        table_cols_cache: dict[str, dict[str, str] | None] = {}
        for col_name, sp in lookup_specs:
            assert sp.lookup_derive is not None
            ld_cfg = sp.lookup_derive
            row_keys: list[str | None] = []
            row_src_present: list[bool] = []
            unique_keys: set[str] = set()
            for idx, raw_rec in enumerate(raw_records):
                ok_src, src_val = extract_json_path_with_presence(raw_rec, ld_cfg.source_field)
                col_present_in_mapped = ld_cfg.source_field.upper() in row_present_cols[idx]
                src_present = ok_src or col_present_in_mapped
                if not ok_src or src_val is None:
                    src_val = records[idx].get(ld_cfg.source_field.upper())
                row_src_present.append(src_present)
                if src_val is None or (isinstance(src_val, str) and not src_val.strip()):
                    row_keys.append(None)
                else:
                    k_str = _stringify_expr(src_val).strip()
                    row_keys.append(k_str)
                    unique_keys.add(k_str)

            resolved_map: Mapping[str, Any] = {}
            if unique_keys:
                if lookup_derive_provider is not None:
                    resolved_map = lookup_derive_provider(ld_cfg, set(unique_keys))
                elif conn is not None:
                    resolved_map = _batch_resolve_lookup_derive(conn, ld_cfg, unique_keys, table_cols_cache)

            force_when_missing = sp.missing_policy in (MissingPolicy.SET_NULL, MissingPolicy.USE_DEFAULT)
            for idx, k_opt in enumerate(row_keys):
                if not row_src_present[idx] and not force_when_missing:
                    # Partial UPDATE: trường khóa nguồn vắng mặt -> giữ nguyên cột đích (KEEP_OLD), vẫn giữ default cho nhánh INSERT
                    records[idx][col_name] = ld_cfg.default
                    continue
                if k_opt is not None and k_opt in resolved_map:
                    records[idx][col_name] = resolved_map[k_opt]
                elif sp.missing_policy == MissingPolicy.SET_NULL:
                    records[idx][col_name] = None
                else:
                    records[idx][col_name] = ld_cfg.default
                row_present_cols[idx].add(col_name)

    # Pha 3: EXPR (đánh giá bằng AST whitelist, cho phép tham chiếu cột đã ánh xạ + $parent + $system)
    if expr_specs and n_rows > 0:
        compiled_cache: dict[str, tuple[ast.Expression, dict[str, str]]] = {}
        ref_names_cache: dict[str, set[str]] = {}
        sys_vars_base = {
            "$now_utc": _resolve_system_var("$now_utc", now_utc=now_utc, sys_ctx=sys_ctx),
            "$now_vn": _resolve_system_var("$now_vn", now_utc=now_utc, sys_ctx=sys_ctx),
            "$today_vn": _resolve_system_var("$today_vn", now_utc=now_utc, sys_ctx=sys_ctx),
            "$api_code": _resolve_system_var("$api_code", now_utc=now_utc, sys_ctx=sys_ctx),
            "$idempotency_key": _resolve_system_var("$idempotency_key", now_utc=now_utc, sys_ctx=sys_ctx),
            "$batch_id": _resolve_system_var("$batch_id", now_utc=now_utc, sys_ctx=sys_ctx),
            "$http_method": _resolve_system_var("$http_method", now_utc=now_utc, sys_ctx=sys_ctx),
        }

        def _get_expr_refs(expr_text: str) -> set[str]:
            clean_key = (expr_text or "").strip()
            if clean_key in ref_names_cache:
                return ref_names_cache[clean_key]
            try:
                tree_c, alias_m = compiled_cache.get(clean_key) or _compile_expr(clean_key)
                compiled_cache[clean_key] = (tree_c, alias_m)
            except ValueError:
                ref_names_cache[clean_key] = set()
                return set()
            refs: set[str] = set()
            func_nodes: set[int] = set()
            for n in ast.walk(tree_c):
                if isinstance(n, ast.Call):
                    func_nodes.add(id(n.func))
            for n in ast.walk(tree_c):
                if isinstance(n, ast.Name) and id(n) not in func_nodes:
                    refs.add(alias_m.get(n.id, n.id))
            ref_names_cache[clean_key] = refs
            return refs

        for idx, raw_rec in enumerate(raw_records):
            p_ctx = parent_contexts[idx] if parent_contexts is not None and idx < len(parent_contexts) else {}
            expr_ctx: dict[str, Any] = dict(raw_rec)
            expr_ctx.update(records[idx])
            expr_ctx.update(sys_vars_base)
            expr_ctx["$parent"] = p_ctx

            for col_name, sp in expr_specs:
                assert sp.expr is not None
                refs = _get_expr_refs(sp.expr)
                force_when_missing = sp.missing_policy in (MissingPolicy.SET_NULL, MissingPolicy.USE_DEFAULT)
                any_input_present = not refs or any(
                    r_name in sys_vars_base
                    or r_name in ALLOWED_SYSTEM_VARS
                    or ((r_name == "$parent" or r_name.startswith("$parent.")) and bool(p_ctx))
                    or (not r_name.startswith("$") and is_json_path_present(raw_rec, r_name))
                    or r_name.upper() in row_present_cols[idx]
                    for r_name in refs
                )
                try:
                    val = eval_mapping_expr(sp.expr, expr_ctx, compiled_cache=compiled_cache)
                except ValueError as exc:
                    errors.append(f"Dòng {idx}, cột {col_name}: {exc}")
                    val = sp.default
                records[idx][col_name] = val
                expr_ctx[col_name] = val
                if any_input_present or force_when_missing:
                    row_present_cols[idx].add(col_name)

    return TargetMappingEvalResult(
        specs=specs,
        records=records,
        row_present_cols=row_present_cols,
        col_write_on=col_write_on,
        col_missing_policy=col_missing_policy,
        db_identity_cols=db_identity_cols,
        errors=errors,
    )
