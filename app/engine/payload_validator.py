"""Động cơ Validate Payload động cấu hình hóa (Task 1015 Bước 2).

Đặc tính cốt lõi:
- Hàm thuần Python, tuyệt đối không dùng ``eval()`` hay ``exec()``.
- Biểu thức số học dùng AST whitelist nghiêm ngặt tính toán bằng ``Decimal`` (không sai số float).
- Hỗ trợ đủ 4 tầng kiểm tra:
  1. Field-level (required, data_type, min/max, min_length/max_length, regex, enum, date_format, lookup).
  2. Conditional rules (when -> then_required, then_rules; fail-closed khi toán tử lạ hoặc lồng > 10 cấp).
  3. Cross-field & Aggregate rules (so sánh 2 trường, biểu thức số học, tổng mảng con ``sum(...)`` bằng Decimal).
  4. Referential check (``exists_in`` trên ``RECON_DS_*`` nạp lô bằng ``chunked_values``, 0 N+1, chống SQLi).
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, DivisionByZero, InvalidOperation, Overflow
from typing import Any, cast

from sqlalchemy import Connection, Date, DateTime, Float, Integer, Numeric, select, text
from sqlalchemy import inspect as sa_inspect

from app.db.dialect import adapt_dataset_bind_value, resolve_conn_dialect_name
from app.db.helpers import ORACLE_SAFE_IN_CHUNK, chunked_values
from app.db.metadata import recon_lookup_code
from app.engine.json_extract import extract_json_path, extract_records
from app.engine.sql_dialect import quote_identifier
from app.schemas.dataset import validate_dataset_col_name, validate_dataset_table_name
from app.schemas.inbound_api import (
    ALLOWED_ACTIONS,
    VALID_CONDITION_OPS,
    ActionLiteral,
    ActionModeConfig,
    CrossFieldRule,
    FieldDataType,
    FieldValidationRule,
    PayloadValidationConfig,
    PayloadValidationError,
    ReferentialCheckRule,
)

MAX_AST_NODES = 64
MAX_AST_DEPTH = 10
MAX_EXPR_LENGTH = 500
MAX_CONDITION_DEPTH = 10
MAX_REGEX_LEN = 300
MAX_REGEX_INPUT_LEN = 10_000

_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub)
_BOOL_STR_TRUE = frozenset({"true", "y", "1"})
_BOOL_STR_FALSE = frozenset({"false", "n", "0"})
_BOOL_STR_ALL = _BOOL_STR_TRUE | _BOOL_STR_FALSE

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SIMPLE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOTTED_PATH_RE = re.compile(
    r"^(?:\$\.)?[A-Za-z_][A-Za-z0-9_]*(?:\[[0-9]+\])?(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\[[0-9]+\])?)*$"
)
_SUM_CALL_RE = re.compile(r"^sum\((.*)\)$", re.IGNORECASE | re.DOTALL)
_CHILD_PATH_RE = re.compile(
    r"^(?:\$\.)?[A-Za-z_][A-Za-z0-9_]*(?:\[\*\])?(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\[\*\])?)*$"
)
_PREFIXED_FIELD_RE = re.compile(
    r"(?:\$\.)?[A-Za-z_][A-Za-z0-9_]*(?:\[\*\])?(?:\.[A-Za-z_][A-Za-z0-9_]*(?:\[\*\])?)+"
)
_STEP_TOKEN_RE = re.compile(r"(?:\.?(?P<key>[A-Za-z0-9_-]+))|(?:\[(?P<bracket>\*|\d+)\])")


@dataclass(frozen=True)
class _ScopedRecord:
    row_index: int
    prefix: str
    data: dict[str, Any]


@dataclass(frozen=True)
class _PendingRefCheck:
    rule: ReferentialCheckRule
    table_name: str
    key_col: str
    row_index: int
    path: str
    key_value: str


# ---------------------------------------------------------------------------
# Helpers: Kiểu dữ liệu & Giá trị cơ bản
# ---------------------------------------------------------------------------


def _is_empty_value(val: Any) -> bool:
    """Xác định giá trị rỗng cho quy tắc required / empty (0 và False KHÔNG bị coi là rỗng)."""
    if val is None:
        return True
    if isinstance(val, str):
        return val.strip() == ""
    if isinstance(val, (list, dict)):
        return len(val) == 0
    return False


def _parse_decimal_strict(val: Any) -> Decimal:
    """Chuyển đổi giá trị sang Decimal hữu hạn, từ chối bool / NaN / Infinity."""
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Giá trị không phải số hợp lệ: {val!r}")
    if isinstance(val, Decimal):
        dec = val
    elif isinstance(val, int):
        dec = Decimal(val)
    elif isinstance(val, float):
        try:
            dec = Decimal(str(val))
        except InvalidOperation as exc:
            raise ValueError(f"Giá trị số thực không hợp lệ: {val!r}") from exc
    elif isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            raise ValueError("Chuỗi số rỗng")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Chuỗi không phải số hợp lệ: {val!r}") from exc
    else:
        raise ValueError(f"Kiểu giá trị không phải số: {type(val).__name__}")

    if not dec.is_finite():
        raise ValueError(f"Giá trị số phải hữu hạn: {val!r}")
    return dec


def _try_parse_decimal(val: Any) -> Decimal | None:
    try:
        return _parse_decimal_strict(val)
    except ValueError:
        return None


def _try_parse_date(val: Any, date_format: str | None = None) -> date | None:
    if isinstance(val, datetime):
        return None if date_format is not None else val.date()
    if isinstance(val, date):
        return val
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned:
        return None
    if date_format is not None:
        try:
            return datetime.strptime(cleaned, date_format).date()
        except ValueError:
            return None
    if not _ISO_DATE_RE.fullmatch(cleaned):
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        return None


def _try_parse_datetime(val: Any, date_format: str | None = None) -> datetime | None:
    if isinstance(val, datetime):
        return val
    if not isinstance(val, str):
        return None
    cleaned = val.strip()
    if not cleaned:
        return None
    if date_format is not None:
        try:
            return datetime.strptime(cleaned, date_format)
        except ValueError:
            return None
    if "T" not in cleaned and "t" not in cleaned and " " not in cleaned:
        return None
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        return None


def _is_valid_boolean(val: Any) -> bool:
    if isinstance(val, bool):
        return True
    if isinstance(val, str):
        return val.strip().lower() in _BOOL_STR_ALL
    return False


def _norm_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, Decimal):
        return format(val, "f")
    return str(val)


def _scalar_to_key_str(val: Any) -> str:
    if isinstance(val, Decimal):
        if val == val.to_integral_value():
            return str(int(val))
        return format(val, "f")
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def _has_dunder_segment(path: str) -> bool:
    cleaned = path.replace("$", "")
    for seg in cleaned.split("."):
        base = seg.split("[", 1)[0].strip()
        if base.startswith("__"):
            return True
    return False


def _resolve_field_value(record: Mapping[str, Any], field: str) -> Any:
    if field in record:
        return record[field]
    if _has_dunder_segment(field):
        return None
    if "." in field or "[" in field or field.startswith("$"):
        try:
            return extract_json_path(record, field)
        except ValueError:
            return None
    return record.get(field)


def _format_field_path(prefix: str, field: str) -> str:
    clean = field.strip()
    if clean.startswith("$."):
        clean = clean[2:]
    elif clean.startswith("$"):
        clean = clean[1:]
    if not clean:
        return prefix
    if clean.startswith("["):
        return f"{prefix}{clean}"
    return f"{prefix}.{clean}"


# ---------------------------------------------------------------------------
# Bộ đánh giá biểu thức số học Decimal qua AST whitelist (KHÔNG eval/exec)
# ---------------------------------------------------------------------------


def _validate_ast_node(node: ast.AST, depth: int, counter: list[int]) -> None:
    counter[0] += 1
    if counter[0] > MAX_AST_NODES:
        raise ValueError(f"Biểu thức vượt quá giới hạn {MAX_AST_NODES} nút AST")
    if depth > MAX_AST_DEPTH:
        raise ValueError(f"Biểu thức lồng quá sâu (tối đa {MAX_AST_DEPTH} cấp)")

    if isinstance(node, ast.Expression):
        _validate_ast_node(node.body, depth, counter)
        return

    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BINOPS):
            raise ValueError(f"Toán tử hai ngôi không được phép: {type(node.op).__name__}")
        _validate_ast_node(node.left, depth + 1, counter)
        _validate_ast_node(node.right, depth + 1, counter)
        return

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARYOPS):
            raise ValueError(f"Toán tử một ngôi không được phép: {type(node.op).__name__}")
        _validate_ast_node(node.operand, depth + 1, counter)
        return

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float, str)):
            raise ValueError(f"Hằng số không được phép trong biểu thức số học: {node.value!r}")
        _parse_decimal_strict(node.value)
        return

    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise ValueError("Ngữ cảnh biến không hợp lệ")
        if node.id.startswith("__"):
            raise ValueError(f"Tên biến không được phép: {node.id!r}")
        return

    raise ValueError(f"Cấu trúc AST không được phép: {type(node).__name__}")


_ExprCacheEntry = ast.Expression | tuple[str, ast.Expression] | ValueError


def _compile_decimal_ast(
    expr: str,
    compiled_expr_cache: dict[str, _ExprCacheEntry] | None = None,
) -> ast.Expression:
    cleaned = expr.strip()
    cache_key = f"expr:{cleaned}"
    if compiled_expr_cache is not None and cache_key in compiled_expr_cache:
        cached = compiled_expr_cache[cache_key]
        if isinstance(cached, ValueError):
            raise ValueError(str(cached))
        if isinstance(cached, ast.Expression):
            return cached

    try:
        if not cleaned:
            raise ValueError("Biểu thức số học không được rỗng")
        if len(cleaned) > MAX_EXPR_LENGTH:
            raise ValueError(f"Biểu thức vượt quá độ dài tối đa {MAX_EXPR_LENGTH} ký tự")
        try:
            tree = ast.parse(cleaned, mode="eval")
        except SyntaxError as exc:
            raise ValueError(f"Cú pháp biểu thức không hợp lệ: {exc.msg}") from exc
        _validate_ast_node(tree, 0, [0])
    except ValueError as exc:
        if compiled_expr_cache is not None:
            compiled_expr_cache[cache_key] = exc
        raise

    if compiled_expr_cache is not None:
        compiled_expr_cache[cache_key] = tree
    return tree


def _eval_decimal_ast(
    node: ast.AST,
    record: Mapping[str, Any],
    *,
    allow_none: bool = False,
) -> Decimal | None:
    if isinstance(node, ast.Expression):
        return _eval_decimal_ast(node.body, record, allow_none=allow_none)

    if isinstance(node, ast.Constant):
        return _parse_decimal_strict(node.value)

    if isinstance(node, ast.Name):
        if node.id not in record or record[node.id] is None:
            if allow_none:
                return None
            raise ValueError(f"Thiếu giá trị số cho trường '{node.id}'")
        return _parse_decimal_strict(record[node.id])

    if isinstance(node, ast.UnaryOp):
        operand = _eval_decimal_ast(node.operand, record, allow_none=allow_none)
        if operand is None:
            return None
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError(f"Toán tử một ngôi không được phép: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left = _eval_decimal_ast(node.left, record, allow_none=allow_none)
        right = _eval_decimal_ast(node.right, record, allow_none=allow_none)
        if left is None or right is None:
            return None
        try:
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            elif isinstance(node.op, ast.Div):
                if right == Decimal("0"):
                    raise ValueError("Không thể chia cho 0")
                result = left / right
            else:
                raise ValueError(f"Toán tử hai ngôi không được phép: {type(node.op).__name__}")
        except (DivisionByZero, InvalidOperation, Overflow) as exc:
            raise ValueError(f"Lỗi tính toán Decimal: {exc}") from exc
        if not result.is_finite():
            raise ValueError("Kết quả tính toán Decimal không hữu hạn")
        return result

    raise ValueError(f"Cấu trúc AST không được phép: {type(node).__name__}")


def safe_eval_decimal_expr(expr: str, record: Mapping[str, Any]) -> Decimal:
    """Đánh giá biểu thức số học an toàn qua AST whitelist và trả về ``Decimal``."""
    tree = _compile_decimal_ast(expr)
    result = _eval_decimal_ast(tree, record, allow_none=False)
    if result is None:
        raise ValueError("Biểu thức trả về giá trị rỗng")
    return result


# ---------------------------------------------------------------------------
# Phân tích và tính tổng mảng con ``sum(...)`` bằng Decimal
# ---------------------------------------------------------------------------


def _normalize_child_key(path: str) -> str:
    cleaned = path.strip()
    if cleaned.startswith("$."):
        cleaned = cleaned[2:]
    elif cleaned.startswith("$"):
        cleaned = cleaned[1:]
    return cleaned.replace("[*]", "")


def _parse_sum_expr(
    expr: str,
    compiled_expr_cache: dict[str, _ExprCacheEntry] | None = None,
) -> tuple[str, ast.Expression]:
    """Phân tích biểu thức ``sum(...)`` sang ``(child_path, compiled_item_ast)``.

    Hỗ trợ các cú pháp:
    - ``sum(lines.amount)``
    - ``sum(lines.qty * lines.unit_price)``
    - ``sum($.lines[*].qty * unit_price)``
    - ``sum(lines: qty * unit_price)``
    """
    cleaned = expr.strip()
    cache_key = f"sum:{cleaned}"
    if compiled_expr_cache is not None and cache_key in compiled_expr_cache:
        cached = compiled_expr_cache[cache_key]
        if isinstance(cached, ValueError):
            raise ValueError(str(cached))
        if isinstance(cached, tuple):
            return cached

    try:
        m = _SUM_CALL_RE.fullmatch(cleaned)
        if m is None:
            raise ValueError("Biểu thức sum() không hợp lệ")
        inner = m.group(1).strip()
        if not inner:
            raise ValueError("Biểu thức bên trong sum() không được rỗng")

        if ":" in inner:
            raw_path, raw_item_expr = inner.split(":", 1)
            child_path = raw_path.strip()
            item_expr = raw_item_expr.strip()
            if not _CHILD_PATH_RE.fullmatch(child_path) or _has_dunder_segment(child_path):
                raise ValueError(f"Đường dẫn mảng con trong sum() không hợp lệ: {child_path!r}")
            parsed_pair = (child_path, _compile_decimal_ast(item_expr, compiled_expr_cache))
        else:
            matches = list(_PREFIXED_FIELD_RE.finditer(inner))
            if not matches:
                raise ValueError("Biểu thức sum() phải chỉ định mảng con, ví dụ sum(lines.amount)")

            chosen_path: str | None = None
            chosen_norm: str | None = None
            rebuilt_parts: list[str] = []
            last_end = 0

            for match in matches:
                token = match.group(0)
                if _has_dunder_segment(token):
                    raise ValueError(f"Định danh không được phép trong sum(): {token!r}")

                wildcard_pos = token.rfind("[*].")
                if wildcard_pos != -1:
                    prefix = token[: wildcard_pos + 3]
                    field_name = token[wildcard_pos + 4 :]
                else:
                    dot_pos = token.rfind(".")
                    prefix = token[:dot_pos]
                    field_name = token[dot_pos + 1 :]

                if not _SIMPLE_IDENT_RE.fullmatch(field_name):
                    raise ValueError(f"Tên trường trong sum() không hợp lệ: {field_name!r}")
                if not _CHILD_PATH_RE.fullmatch(prefix):
                    raise ValueError(f"Đường dẫn mảng con trong sum() không hợp lệ: {prefix!r}")

                norm = _normalize_child_key(prefix)
                if chosen_norm is None:
                    chosen_norm = norm
                    chosen_path = prefix
                elif norm != chosen_norm:
                    raise ValueError("Biểu thức sum() chỉ hỗ trợ tổng hợp trên một mảng con duy nhất")

                rebuilt_parts.append(inner[last_end : match.start()])
                rebuilt_parts.append(field_name)
                last_end = match.end()

            rebuilt_parts.append(inner[last_end:])
            item_expr = "".join(rebuilt_parts).strip()
            assert chosen_path is not None
            # Biên dịch và xác thực AST ngay cả khi mảng con rỗng (fail-closed)
            compiled = _compile_decimal_ast(item_expr, compiled_expr_cache)
            parsed_pair = (chosen_path, compiled)
    except ValueError as exc:
        if compiled_expr_cache is not None:
            compiled_expr_cache[cache_key] = exc
        raise

    if compiled_expr_cache is not None:
        compiled_expr_cache[cache_key] = parsed_pair
    return parsed_pair


def _eval_sum_expr(
    expr: str,
    record: Mapping[str, Any],
    *,
    compiled_expr_cache: dict[str, _ExprCacheEntry] | None = None,
) -> Decimal:
    child_path, compiled = _parse_sum_expr(expr, compiled_expr_cache)
    items = extract_json_path(record, child_path)
    if items is None:
        return Decimal("0")
    if not isinstance(items, list):
        raise ValueError(f"Đường dẫn '{child_path}' trong sum() không phải danh sách")

    total = Decimal("0")
    for idx, item in enumerate(items):
        if not isinstance(item, Mapping):
            raise ValueError(f"Phần tử thứ {idx} trong '{child_path}' không phải đối tượng JSON")
        line_val = _eval_decimal_ast(compiled, item, allow_none=False)
        if line_val is None:
            raise ValueError(f"Dòng con thứ {idx} trong '{child_path}' có giá trị rỗng")
        total += line_val
    return total


# ---------------------------------------------------------------------------
# Bộ đánh giá cây điều kiện ``when`` (fail-closed)
# ---------------------------------------------------------------------------


def _compare_datetimes(left: datetime, right: datetime) -> tuple[datetime, datetime]:
    if (left.tzinfo is None) == (right.tzinfo is None):
        return left, right
    l_utc = left.astimezone(UTC).replace(tzinfo=None) if left.tzinfo is not None else left
    r_utc = right.astimezone(UTC).replace(tzinfo=None) if right.tzinfo is not None else right
    return l_utc, r_utc


def _apply_order_op(op: str, left: Any, right: Any) -> bool:
    if op == "gt":
        return bool(left > right)
    if op == "gte":
        return bool(left >= right)
    if op == "lt":
        return bool(left < right)
    if op == "lte":
        return bool(left <= right)
    return False


def _values_equal(actual: Any, expected: Any) -> bool:
    if actual is None or expected is None:
        return actual is None and expected is None
    if isinstance(actual, bool) or isinstance(expected, bool):
        return _norm_str(actual).strip().lower() == _norm_str(expected).strip().lower()
    l_dec = _try_parse_decimal(actual)
    r_dec = _try_parse_decimal(expected)
    if l_dec is not None and r_dec is not None:
        return l_dec == r_dec
    return _norm_str(actual) == _norm_str(expected)


def eval_condition(
    node: Mapping[str, Any] | None,
    record: Mapping[str, Any],
    _depth: int = 0,
) -> bool:
    """Đánh giá cây điều kiện ``when`` an toàn (fail-closed khi toán tử lạ hoặc lồng > 10 cấp)."""
    if not isinstance(node, Mapping) or not node:
        return False
    if _depth > MAX_CONDITION_DEPTH:
        return False

    if "and" in node or "or" in node:
        if len(node) != 1:
            return False
        is_and = "and" in node
        children = node["and"] if is_and else node["or"]
        if not isinstance(children, list) or not children:
            return False
        if is_and:
            return all(eval_condition(child, record, _depth + 1) for child in children)
        return any(eval_condition(child, record, _depth + 1) for child in children)

    field_name = node.get("field")
    op = node.get("op")
    if not isinstance(field_name, str) or not field_name.strip():
        return False
    if not isinstance(op, str) or op not in VALID_CONDITION_OPS:
        return False

    raw = _resolve_field_value(record, field_name)
    if op == "empty":
        return _is_empty_value(raw)
    if op == "not_empty":
        return not _is_empty_value(raw)

    expected = node.get("value")
    if op == "eq":
        return _values_equal(raw, expected)
    if op == "neq":
        return not _values_equal(raw, expected)
    if op == "in":
        if isinstance(expected, (list, tuple, set)):
            return any(_values_equal(raw, item) for item in expected)
        if isinstance(expected, str):
            choices = [part.strip() for part in expected.split(",") if part.strip()]
            return _norm_str(raw) in choices
        return False

    # gt / gte / lt / lte
    if raw is None or expected is None:
        return False
    l_dec = _try_parse_decimal(raw)
    r_dec = _try_parse_decimal(expected)
    if l_dec is not None and r_dec is not None:
        return _apply_order_op(op, l_dec, r_dec)

    l_dt = _try_parse_datetime(raw)
    r_dt = _try_parse_datetime(expected)
    if l_dt is not None and r_dt is not None:
        l_cmp, r_cmp = _compare_datetimes(l_dt, r_dt)
        return _apply_order_op(op, l_cmp, r_cmp)

    l_d = _try_parse_date(raw)
    r_d = _try_parse_date(expected)
    if l_d is not None and r_d is not None:
        return _apply_order_op(op, l_d, r_d)

    return _apply_order_op(op, _norm_str(raw), _norm_str(expected))


# ---------------------------------------------------------------------------
# Trích xuất bản ghi gốc & bản ghi lồng nhau theo ``records_path``
# ---------------------------------------------------------------------------


def _normalize_base_prefix(records_path: str) -> str:
    clean = records_path.strip()
    if not clean or clean == "$":
        return "$"
    if clean.endswith("[*]"):
        clean = clean[:-3]
    if not clean.startswith("$"):
        clean = f"$.{clean}"
    return clean


def _extract_root_records(
    payload: Any,
    records_path: str,
) -> tuple[list[_ScopedRecord], list[PayloadValidationError]]:
    errors: list[PayloadValidationError] = []
    path_expr = (records_path or "$").strip() or "$"

    if path_expr.upper() in ("AUTO", "$AUTO"):
        try:
            rows = extract_records(payload, path_expr)
        except ValueError as exc:
            return [], [
                PayloadValidationError(
                    path="$",
                    row_index=0,
                    field="$",
                    rule_code="INVALID_PAYLOAD",
                    message=str(exc),
                )
            ]
        return [_ScopedRecord(row_index=i, prefix=f"$[{i}]", data=row) for i, row in enumerate(rows)], []

    if path_expr == "$":
        if isinstance(payload, Mapping):
            return [_ScopedRecord(row_index=0, prefix="$", data=dict(payload))], []
        if isinstance(payload, list):
            out: list[_ScopedRecord] = []
            for idx, item in enumerate(payload):
                if isinstance(item, Mapping):
                    out.append(_ScopedRecord(row_index=idx, prefix=f"$[{idx}]", data=dict(item)))
                else:
                    errors.append(
                        PayloadValidationError(
                            path=f"$[{idx}]",
                            row_index=idx,
                            field="$",
                            rule_code="INVALID_RECORD_TYPE",
                            message=f"Phần tử thứ {idx} phải là đối tượng JSON",
                        )
                    )
            return out, errors
        return [], [
            PayloadValidationError(
                path="$",
                row_index=0,
                field="$",
                rule_code="INVALID_PAYLOAD",
                message="Payload phải là đối tượng JSON hoặc danh sách bản ghi",
            )
        ]

    try:
        extracted = extract_json_path(payload, path_expr)
    except ValueError as exc:
        return [], [
            PayloadValidationError(
                path=path_expr,
                row_index=0,
                field="$",
                rule_code="INVALID_PAYLOAD",
                message=str(exc),
            )
        ]

    base_prefix = _normalize_base_prefix(path_expr)
    if extracted is None:
        return [], []
    if isinstance(extracted, Mapping):
        return [_ScopedRecord(row_index=0, prefix=base_prefix, data=dict(extracted))], []
    if isinstance(extracted, list):
        out_list: list[_ScopedRecord] = []
        for idx, item in enumerate(extracted):
            item_prefix = f"{base_prefix}[{idx}]"
            if isinstance(item, Mapping):
                out_list.append(_ScopedRecord(row_index=idx, prefix=item_prefix, data=dict(item)))
            else:
                errors.append(
                    PayloadValidationError(
                        path=item_prefix,
                        row_index=idx,
                        field="$",
                        rule_code="INVALID_RECORD_TYPE",
                        message=f"Phần tử thứ {idx} tại '{path_expr}' phải là đối tượng JSON",
                    )
                )
        return out_list, errors

    return [], [
        PayloadValidationError(
            path=base_prefix,
            row_index=0,
            field="$",
            rule_code="INVALID_PAYLOAD",
            message=f"Giá trị tại '{path_expr}' phải là đối tượng JSON hoặc danh sách bản ghi",
        )
    ]


def _parse_relative_steps(records_path: str) -> list[tuple[str, str]]:
    """Phân tách ``records_path`` con thành chuỗi bước ``('key'|'wildcard'|'index', val)``."""
    clean = records_path.strip()
    if clean.startswith("$"):
        clean = clean[1:]
    if clean.startswith("."):
        clean = clean[1:]
    if not clean:
        return []

    steps: list[tuple[str, str]] = []
    pos = 0
    while pos < len(clean):
        m = _STEP_TOKEN_RE.match(clean, pos)
        if m is None:
            raise ValueError(f"Đường dẫn records_path không hợp lệ: {records_path!r}")
        key = m.group("key")
        bracket = m.group("bracket")
        if key is not None:
            steps.append(("key", key))
        elif bracket == "*":
            steps.append(("wildcard", "*"))
        elif bracket is not None:
            steps.append(("index", bracket))
        pos = m.end()
    return steps


def _extract_scoped_records(
    parent_records: list[_ScopedRecord],
    records_path: str | None,
) -> tuple[list[_ScopedRecord], list[PayloadValidationError]]:
    if records_path is None or not records_path.strip() or records_path.strip() == "$":
        return parent_records, []

    try:
        steps = _parse_relative_steps(records_path)
    except ValueError as exc:
        return [], [
            PayloadValidationError(
                path=records_path,
                row_index=0,
                field=records_path,
                rule_code="INVALID_RECORDS_PATH",
                message=str(exc),
            )
        ]

    if not steps:
        return parent_records, []

    out: list[_ScopedRecord] = []
    errors: list[PayloadValidationError] = []
    last_key_name = next((val for kind, val in reversed(steps) if kind == "key"), records_path)

    for parent in parent_records:
        frontier: list[tuple[Any, str]] = [(parent.data, parent.prefix)]
        for kind, val in steps:
            next_frontier: list[tuple[Any, str]] = []
            for cur_obj, cur_prefix in frontier:
                if cur_obj is None:
                    continue
                if kind == "key":
                    if isinstance(cur_obj, Mapping):
                        child_val = cur_obj.get(val)
                        if child_val is not None:
                            next_frontier.append((child_val, f"{cur_prefix}.{val}"))
                elif kind == "wildcard":
                    if isinstance(cur_obj, list):
                        for j, elem in enumerate(cur_obj):
                            next_frontier.append((elem, f"{cur_prefix}[{j}]"))
                    else:
                        errors.append(
                            PayloadValidationError(
                                path=cur_prefix,
                                row_index=parent.row_index,
                                field=last_key_name,
                                rule_code="INVALID_TYPE",
                                message=f"Trường '{last_key_name}' phải là danh sách",
                            )
                        )
                elif kind == "index":
                    idx = int(val)
                    if isinstance(cur_obj, list) and 0 <= idx < len(cur_obj):
                        next_frontier.append((cur_obj[idx], f"{cur_prefix}[{idx}]"))
            frontier = next_frontier

        for final_obj, final_prefix in frontier:
            if isinstance(final_obj, list):
                for j, elem in enumerate(final_obj):
                    elem_prefix = f"{final_prefix}[{j}]"
                    if isinstance(elem, Mapping):
                        out.append(_ScopedRecord(row_index=parent.row_index, prefix=elem_prefix, data=dict(elem)))
                    else:
                        errors.append(
                            PayloadValidationError(
                                path=elem_prefix,
                                row_index=parent.row_index,
                                field=last_key_name,
                                rule_code="INVALID_RECORD_TYPE",
                                message=f"Phần tử thứ {j} tại '{final_prefix}' phải là đối tượng JSON",
                            )
                        )
            elif isinstance(final_obj, Mapping):
                out.append(_ScopedRecord(row_index=parent.row_index, prefix=final_prefix, data=dict(final_obj)))
            else:
                errors.append(
                    PayloadValidationError(
                        path=final_prefix,
                        row_index=parent.row_index,
                        field=last_key_name,
                        rule_code="INVALID_RECORD_TYPE",
                        message=f"Giá trị tại '{final_prefix}' phải là đối tượng JSON",
                    )
                )

    return out, errors


# ---------------------------------------------------------------------------
# Nạp lô Lookup & Referential check (0 N+1, chống SQL injection)
# ---------------------------------------------------------------------------


def _collect_needed_lookup_types(config: PayloadValidationConfig) -> set[str]:
    needed: set[str] = set()
    for f_rule in config.fields:
        if f_rule.lookup is not None:
            needed.add(f_rule.lookup.lookup_type.strip().upper())
    for c_rule in config.conditional:
        for sub_rule in c_rule.then_rules:
            if sub_rule.lookup is not None:
                needed.add(sub_rule.lookup.lookup_type.strip().upper())
    return needed


def _load_lookup_map_from_db(conn: Connection, lookup_types: set[str]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {lt: set() for lt in lookup_types}
    for chunk in chunked_values(sorted(lookup_types), ORACLE_SAFE_IN_CHUNK):
        stmt = select(
            recon_lookup_code.c.LOOKUP_TYPE,
            recon_lookup_code.c.LOOKUP_CODE,
        ).where(
            recon_lookup_code.c.LOOKUP_TYPE.in_(chunk),
            recon_lookup_code.c.IS_ACTIVE == "Y",
        )
        for l_type, l_code in conn.execute(stmt).fetchall():
            key = str(l_type).strip().upper()
            result.setdefault(key, set()).add(str(l_code))
    return result


def _infer_dataset_col_dtype(sa_col_type: Any) -> str:
    """Suy ra kiểu dữ liệu chuẩn Dataset ('NUMBER'|'DATE'|'DATETIME'|'STRING') từ SQLAlchemy column type."""
    type_str = str(sa_col_type).upper().strip() if sa_col_type is not None else ""
    if "TIMESTAMP" in type_str or "DATETIME" in type_str:
        return "DATETIME"
    if type_str == "DATE" or type_str.startswith("DATE(") or isinstance(sa_col_type, Date):
        return "DATE"
    if isinstance(sa_col_type, DateTime):
        return "DATETIME"
    if isinstance(sa_col_type, (Numeric, Integer, Float)) or any(
        tok in type_str for tok in ("INT", "NUM", "DEC", "REAL", "FLOA", "DOUB")
    ):
        return "NUMBER"
    return "STRING"


def _parse_and_canonicalize_ref_key(raw_val: Any, col_dtype: str) -> tuple[Any, Any] | None:
    """Chuẩn hóa giá trị khóa tham chiếu theo kiểu cột vật lý -> (typed_val, canonical_key) hoặc None nếu sai kiểu."""
    if raw_val is None:
        return None
    if col_dtype == "NUMBER":
        dec = _try_parse_decimal(raw_val)
        if dec is None:
            return None
        canon = Decimal(0) if dec == 0 else dec.normalize()
        return canon, canon
    if col_dtype == "DATE":
        parsed_d = _try_parse_date(raw_val)
        if parsed_d is None:
            parsed_dt = _try_parse_datetime(raw_val)
            if parsed_dt is not None:
                parsed_d = parsed_dt.date()
        if parsed_d is None:
            return None
        return parsed_d, parsed_d.isoformat()
    if col_dtype == "DATETIME":
        parsed_dt = _try_parse_datetime(raw_val)
        if parsed_dt is None:
            parsed_d = _try_parse_date(raw_val)
            if parsed_d is not None:
                parsed_dt = datetime(parsed_d.year, parsed_d.month, parsed_d.day)
        if parsed_dt is None:
            return None
        if parsed_dt.tzinfo is not None:
            parsed_dt = parsed_dt.replace(tzinfo=None)
        canon_dt = (
            parsed_dt.strftime("%Y-%m-%d %H:%M:%S.%f")
            if parsed_dt.microsecond
            else parsed_dt.strftime("%Y-%m-%d %H:%M:%S")
        )
        return parsed_dt, canon_dt
    s = raw_val if isinstance(raw_val, str) else _scalar_to_key_str(raw_val)
    return s, s


def _load_existing_keys_from_db(
    conn: Connection,
    table_name: str,
    key_col: str,
    keys: set[str],
    exclude_deleted: bool,
    table_columns_cache: dict[str, dict[str, str] | None],
) -> set[str]:
    safe_table = validate_dataset_table_name(table_name)
    safe_col = validate_dataset_col_name(key_col)

    if safe_table not in table_columns_cache:
        inspector = sa_inspect(conn)
        if not inspector.has_table(safe_table):
            table_columns_cache[safe_table] = None
        else:
            table_columns_cache[safe_table] = {
                str(col["name"]).upper(): _infer_dataset_col_dtype(col.get("type"))
                for col in inspector.get_columns(safe_table)
            }

    cols_meta = table_columns_cache[safe_table]
    if cols_meta is None or safe_col.upper() not in cols_meta:
        return set()

    col_dtype = cols_meta[safe_col.upper()]
    has_is_deleted = "__IS_DELETED" in cols_meta
    dialect = resolve_conn_dialect_name(conn)
    q_table = quote_identifier(safe_table, dialect)
    q_col = quote_identifier(safe_col, dialect)
    q_del = quote_identifier("__IS_DELETED", dialect)

    canon_to_candidates: dict[Any, list[str]] = {}
    seen_canon: set[Any] = set()
    bind_values: list[Any] = []
    for cand_str in sorted(keys):
        parsed = _parse_and_canonicalize_ref_key(cand_str, col_dtype)
        if parsed is None:
            # Giá trị không phân tích được theo kiểu NUMBER/DATE/DATETIME -> bỏ qua bind để tránh ORA-01722/ORA-01861
            continue
        typed_val, canon = parsed
        canon_to_candidates.setdefault(canon, []).append(cand_str)
        if canon not in seen_canon:
            seen_canon.add(canon)
            bind_values.append(adapt_dataset_bind_value(typed_val, col_dtype, dialect))

    if not bind_values:
        return set()

    found: set[str] = set()
    for chunk in chunked_values(bind_values, ORACLE_SAFE_IN_CHUNK):
        bind_names = [f"k_{i}" for i in range(len(chunk))]
        placeholders = ", ".join(f":{name}" for name in bind_names)
        params = {name: val for name, val in zip(bind_names, chunk, strict=True)}
        sql_str = f"SELECT DISTINCT {q_col} FROM {q_table} WHERE {q_col} IN ({placeholders})"
        if exclude_deleted and has_is_deleted:
            sql_str += f" AND ({q_del} IS NULL OR {q_del} <> 'Y')"
        rows = conn.execute(text(sql_str), params).fetchall()
        for row in rows:
            if row[0] is not None:
                parsed_db = _parse_and_canonicalize_ref_key(row[0], col_dtype)
                if parsed_db is not None:
                    _, db_canon = parsed_db
                    for matched_cand in canon_to_candidates.get(db_canon, ()):
                        found.add(matched_cand)
    return found


# ---------------------------------------------------------------------------
# Tầng 1: Field-level Validation
# ---------------------------------------------------------------------------


def _validate_single_field_rule(
    rule: FieldValidationRule,
    rec: _ScopedRecord,
    *,
    lookup_map: Mapping[str, set[str]] | None,
    compiled_regex_cache: dict[str, re.Pattern[str]],
) -> list[PayloadValidationError]:
    errors: list[PayloadValidationError] = []
    val = _resolve_field_value(rec.data, rule.field)
    path = _format_field_path(rec.prefix, rule.field)

    if _is_empty_value(val):
        if rule.required:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="REQUIRED",
                    message=rule.message or f"Trường '{rule.field}' là bắt buộc",
                )
            )
        return errors

    parsed_dec: Decimal | None = None

    # 1. Kiểm tra kiểu dữ liệu & định dạng ngày giờ
    if rule.data_type is not None:
        dtype = rule.data_type
        if dtype == FieldDataType.STRING:
            if not isinstance(val, str):
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="INVALID_TYPE",
                        message=rule.message or f"Trường '{rule.field}' phải là chuỗi ký tự",
                    )
                )
                return errors
        elif dtype in (FieldDataType.NUMBER, FieldDataType.DECIMAL):
            parsed_dec = _try_parse_decimal(val)
            if parsed_dec is None:
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="INVALID_TYPE",
                        message=rule.message or f"Trường '{rule.field}' phải là số thập phân hợp lệ",
                    )
                )
                return errors
        elif dtype == FieldDataType.INTEGER:
            parsed_dec = _try_parse_decimal(val)
            if parsed_dec is None or parsed_dec != parsed_dec.to_integral_value():
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="INVALID_TYPE",
                        message=rule.message or f"Trường '{rule.field}' phải là số nguyên hợp lệ",
                    )
                )
                return errors
        elif dtype == FieldDataType.DATE:
            if _try_parse_date(val, rule.date_format) is None:
                code = "INVALID_DATE_FORMAT" if rule.date_format else "INVALID_TYPE"
                fmt_hint = f" theo định dạng '{rule.date_format}'" if rule.date_format else " theo chuẩn YYYY-MM-DD"
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code=code,
                        message=rule.message or f"Trường '{rule.field}' phải là ngày hợp lệ{fmt_hint}",
                    )
                )
                return errors
        elif dtype == FieldDataType.DATETIME:
            if _try_parse_datetime(val, rule.date_format) is None:
                code = "INVALID_DATE_FORMAT" if rule.date_format else "INVALID_TYPE"
                fmt_hint = f" theo định dạng '{rule.date_format}'" if rule.date_format else " theo chuẩn ISO 8601"
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code=code,
                        message=rule.message or f"Trường '{rule.field}' phải là ngày giờ hợp lệ{fmt_hint}",
                    )
                )
                return errors
        elif dtype == FieldDataType.BOOLEAN:
            if not _is_valid_boolean(val):
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="INVALID_TYPE",
                        message=rule.message or f"Trường '{rule.field}' phải là giá trị logic boolean hợp lệ",
                    )
                )
                return errors
    elif rule.date_format is not None:
        if _try_parse_datetime(val, rule.date_format) is None:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="INVALID_DATE_FORMAT",
                    message=rule.message or f"Trường '{rule.field}' không khớp định dạng ngày giờ '{rule.date_format}'",
                )
            )
            return errors

    # 2. Kiểm tra cận số học min_value / max_value bằng Decimal
    if rule.min_value is not None or rule.max_value is not None:
        if parsed_dec is None:
            parsed_dec = _try_parse_decimal(val)
        if parsed_dec is None:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="INVALID_TYPE",
                    message=rule.message or f"Trường '{rule.field}' phải là số để kiểm tra miền giá trị",
                )
            )
            return errors
        if rule.min_value is not None and parsed_dec < rule.min_value:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="MIN_VALUE",
                    message=rule.message or f"Trường '{rule.field}' phải lớn hơn hoặc bằng {rule.min_value}",
                )
            )
        if rule.max_value is not None and parsed_dec > rule.max_value:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="MAX_VALUE",
                    message=rule.message or f"Trường '{rule.field}' phải nhỏ hơn hoặc bằng {rule.max_value}",
                )
            )

    text_val = val if isinstance(val, str) else _norm_str(val)

    # 3. Kiểm tra độ dài chuỗi min_length / max_length
    if rule.min_length is not None and len(text_val) < rule.min_length:
        errors.append(
            PayloadValidationError(
                path=path,
                row_index=rec.row_index,
                field=rule.field,
                rule_code="MIN_LENGTH",
                message=rule.message or f"Trường '{rule.field}' phải có tối thiểu {rule.min_length} ký tự",
            )
        )
    if rule.max_length is not None and len(text_val) > rule.max_length:
        errors.append(
            PayloadValidationError(
                path=path,
                row_index=rec.row_index,
                field=rule.field,
                rule_code="MAX_LENGTH",
                message=rule.message or f"Trường '{rule.field}' không được vượt quá {rule.max_length} ký tự",
            )
        )

    # 4. Kiểm tra Regex (chặn độ dài bất thường chống ReDoS)
    if rule.regex is not None:
        if len(rule.regex) > MAX_REGEX_LEN or len(text_val) > MAX_REGEX_INPUT_LEN:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="REGEX_MISMATCH",
                    message=rule.message or f"Giá trị trường '{rule.field}' vượt giới hạn kiểm tra biểu thức chính quy",
                )
            )
        else:
            pat = compiled_regex_cache.get(rule.regex)
            if pat is None:
                pat = re.compile(rule.regex)
                compiled_regex_cache[rule.regex] = pat
            if pat.search(text_val) is None:
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="REGEX_MISMATCH",
                        message=rule.message or f"Trường '{rule.field}' không đúng định dạng quy định",
                    )
                )

    # 5. Kiểm tra Enum (khớp chuỗi chính xác)
    if rule.enum is not None:
        if text_val not in rule.enum:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="ENUM_MISMATCH",
                    message=rule.message or f"Giá trị '{text_val}' của trường '{rule.field}' không nằm trong tập cho phép",
                )
            )

    # 6. Kiểm tra Lookup (RECON_LOOKUP_CODE đã nạp lô)
    if rule.lookup is not None:
        l_type = rule.lookup.lookup_type.strip().upper()
        if lookup_map is None:
            errors.append(
                PayloadValidationError(
                    path=path,
                    row_index=rec.row_index,
                    field=rule.field,
                    rule_code="LOOKUP_UNAVAILABLE",
                    message=rule.lookup.message
                    or rule.message
                    or f"Không có nguồn tra cứu danh mục '{l_type}' cho trường '{rule.field}'",
                )
            )
        else:
            allowed_codes = lookup_map.get(l_type, set())
            if text_val not in allowed_codes:
                errors.append(
                    PayloadValidationError(
                        path=path,
                        row_index=rec.row_index,
                        field=rule.field,
                        rule_code="INVALID_LOOKUP",
                        message=rule.lookup.message
                        or rule.message
                        or f"Giá trị '{text_val}' của trường '{rule.field}' không tồn tại trong danh mục '{l_type}'",
                    )
                )

    return errors


# ---------------------------------------------------------------------------
# Tầng 3: Cross-field & Aggregate Validation
# ---------------------------------------------------------------------------


def _eval_cross_operand(
    expr: str,
    record: Mapping[str, Any],
    *,
    skip_if_null: bool,
    compiled_expr_cache: dict[str, _ExprCacheEntry] | None = None,
) -> Any:
    s = expr.strip()
    if not s:
        raise ValueError("Biểu thức đối chiếu không được rỗng")

    if s.lower().startswith("sum(") and s.endswith(")"):
        return _eval_sum_expr(s, record, compiled_expr_cache=compiled_expr_cache)

    if s in record:
        return record[s]

    if _SIMPLE_IDENT_RE.fullmatch(s) and not s.startswith("__"):
        return None

    if _DOTTED_PATH_RE.fullmatch(s) and not _has_dunder_segment(s):
        return extract_json_path(record, s)

    tree = _compile_decimal_ast(s, compiled_expr_cache)
    return _eval_decimal_ast(tree, record, allow_none=skip_if_null)


def _compare_cross_values(
    left_val: Any,
    right_val: Any,
    *,
    op: str,
    compare_as: str,
    tolerance: Decimal,
) -> tuple[bool, str | None]:
    """So sánh 2 giá trị theo chế độ ``compare_as``. Trả ``(ok, error_detail)``."""
    mode = compare_as.upper()

    if mode == "AUTO":
        l_dec = _try_parse_decimal(left_val)
        r_dec = _try_parse_decimal(right_val)
        if l_dec is not None and r_dec is not None:
            mode = "DECIMAL"
        else:
            l_dt = _try_parse_datetime(left_val)
            r_dt = _try_parse_datetime(right_val)
            if l_dt is not None and r_dt is not None:
                mode = "DATETIME"
            else:
                l_d = _try_parse_date(left_val)
                r_d = _try_parse_date(right_val)
                if l_d is not None and r_d is not None:
                    mode = "DATE"
                else:
                    mode = "STRING"

    if mode == "DECIMAL":
        l_dec = _try_parse_decimal(left_val)
        r_dec = _try_parse_decimal(right_val)
        if l_dec is None or r_dec is None:
            return False, "Không thể chuyển đổi giá trị sang Decimal để so sánh"
        diff = abs(l_dec - r_dec)
        if op == "eq":
            return diff <= tolerance, None
        if op == "neq":
            return diff > tolerance, None
        return _apply_order_op(op, l_dec, r_dec), None

    if mode == "DATE":
        l_d = _try_parse_date(left_val)
        r_d = _try_parse_date(right_val)
        if l_d is None or r_d is None:
            return False, "Không thể chuyển đổi giá trị sang ngày (DATE) để so sánh"
        if op == "eq":
            return l_d == r_d, None
        if op == "neq":
            return l_d != r_d, None
        return _apply_order_op(op, l_d, r_d), None

    if mode == "DATETIME":
        l_dt = _try_parse_datetime(left_val)
        r_dt = _try_parse_datetime(right_val)
        if l_dt is None or r_dt is None:
            return False, "Không thể chuyển đổi giá trị sang ngày giờ (DATETIME) để so sánh"
        l_cmp, r_cmp = _compare_datetimes(l_dt, r_dt)
        if op == "eq":
            return l_cmp == r_cmp, None
        if op == "neq":
            return l_cmp != r_cmp, None
        return _apply_order_op(op, l_cmp, r_cmp), None

    l_str = _norm_str(left_val)
    r_str = _norm_str(right_val)
    if op == "eq":
        return l_str == r_str, None
    if op == "neq":
        return l_str != r_str, None
    return _apply_order_op(op, l_str, r_str), None


def _validate_cross_field_rule(
    rule: CrossFieldRule,
    rec: _ScopedRecord,
    *,
    compiled_expr_cache: dict[str, _ExprCacheEntry] | None = None,
) -> PayloadValidationError | None:
    path = _format_field_path(rec.prefix, rule.left)
    try:
        left_val = _eval_cross_operand(
            rule.left,
            rec.data,
            skip_if_null=rule.skip_if_null,
            compiled_expr_cache=compiled_expr_cache,
        )
        right_val = _eval_cross_operand(
            rule.right,
            rec.data,
            skip_if_null=rule.skip_if_null,
            compiled_expr_cache=compiled_expr_cache,
        )
    except ValueError as exc:
        return PayloadValidationError(
            path=path,
            row_index=rec.row_index,
            field=rule.left,
            rule_code="INVALID_EXPRESSION",
            message=f"Biểu thức không hợp lệ trong quy tắc '{rule.name}': {exc}",
        )

    if left_val is None or right_val is None:
        if rule.skip_if_null:
            return None
        return PayloadValidationError(
            path=path,
            row_index=rec.row_index,
            field=rule.left,
            rule_code="CROSS_FIELD",
            message=rule.message or f"Thiếu giá trị để đối chiếu quy tắc '{rule.name}'",
        )

    ok, detail = _compare_cross_values(
        left_val,
        right_val,
        op=rule.op,
        compare_as=rule.compare_as,
        tolerance=rule.tolerance,
    )
    if ok:
        return None

    default_msg = (
        detail
        if detail is not None
        else f"Vi phạm quy tắc đối chiếu '{rule.name}': {rule.left} ({left_val}) {rule.op} {rule.right} ({right_val})"
    )
    return PayloadValidationError(
        path=path,
        row_index=rec.row_index,
        field=rule.left,
        rule_code="CROSS_FIELD",
        message=rule.message or default_msg,
    )


# ---------------------------------------------------------------------------
# Entry point chính: ``validate_payload`` & phân giải hành động
# ---------------------------------------------------------------------------


def resolve_record_action(
    record: Mapping[str, Any],
    *,
    action_cfg: ActionModeConfig,
    http_method: str = "POST",
) -> ActionLiteral:
    """Phân giải hành động nghiệp vụ (INSERT/UPDATE/UPSERT/DELETE) cho 1 bản ghi JSON."""
    method_key = (http_method or "POST").strip().upper()
    if action_cfg.mode == "HTTP_METHOD":
        return action_cfg.method_map.get(method_key, action_cfg.default_action)
    if action_cfg.mode == "FIXED":
        return action_cfg.default_action

    # PAYLOAD_FIELD
    raw_val = _resolve_field_value(record, action_cfg.action_field)
    if raw_val is not None and str(raw_val).strip():
        key = str(raw_val).strip().upper()
        mapped_val = action_cfg.value_map.get(key)
        if mapped_val is not None:
            return mapped_val
        if key in ALLOWED_ACTIONS:
            return cast(ActionLiteral, key)
    return action_cfg.method_map.get(method_key, action_cfg.default_action)


def _action_matches(current_action: str | None, apply_on_actions: Sequence[str] | None) -> bool:
    """Kiểm tra hành động hiện tại có nằm trong phạm vi áp dụng của rule hay không."""
    if not apply_on_actions or current_action is None:
        return True
    act = current_action.strip().upper()
    allowed = {str(a).strip().upper() for a in apply_on_actions}
    if act in allowed:
        return True
    if act == "UPSERT" and "INSERT" in allowed and "UPDATE" in allowed:
        return True
    return False


def validate_payload(
    payload: Any,
    config: PayloadValidationConfig | Mapping[str, Any] | None,
    *,
    conn: Connection | None = None,
    lookup_provider: Callable[[set[str]], Mapping[str, set[str]]] | None = None,
    referential_provider: Callable[[str, str, set[str], bool], set[str]] | None = None,
    action_config: ActionModeConfig | Mapping[str, Any] | None = None,
    http_method: str | None = None,
    row_actions: Sequence[str] | None = None,
) -> list[PayloadValidationError]:
    """Validate payload JSON theo 4 tầng cấu hình (Field, Conditional, Cross-field/Sum, Referential)."""
    if config is None:
        return []
    cfg = config if isinstance(config, PayloadValidationConfig) else PayloadValidationConfig.model_validate(config)

    root_records, errors = _extract_root_records(payload, cfg.records_path)
    if not root_records:
        return errors

    eff_action_cfg: ActionModeConfig | None = None
    if action_config is not None:
        eff_action_cfg = (
            action_config
            if isinstance(action_config, ActionModeConfig)
            else ActionModeConfig.model_validate(action_config)
        )
    elif http_method is not None and row_actions is None:
        eff_action_cfg = ActionModeConfig(mode="HTTP_METHOD")

    root_action_by_row: dict[int, str] = {}
    if row_actions is not None:
        for idx, rec in enumerate(root_records):
            if idx < len(row_actions) and row_actions[idx]:
                root_action_by_row[rec.row_index] = str(row_actions[idx]).strip().upper()
    elif eff_action_cfg is not None:
        eff_method = http_method or "POST"
        for rec in root_records:
            root_action_by_row[rec.row_index] = resolve_record_action(
                rec.data,
                action_cfg=eff_action_cfg,
                http_method=eff_method,
            )

    def _record_action(rec: _ScopedRecord, *, is_root: bool) -> str | None:
        if not root_action_by_row:
            return None
        if not is_root and eff_action_cfg is not None and eff_action_cfg.mode == "PAYLOAD_FIELD":
            child_raw = _resolve_field_value(rec.data, eff_action_cfg.action_field)
            if child_raw is not None and str(child_raw).strip():
                key = str(child_raw).strip().upper()
                mapped = eff_action_cfg.value_map.get(key)
                if mapped is not None:
                    return mapped
                if key in ALLOWED_ACTIONS:
                    return key
        return root_action_by_row.get(rec.row_index)

    compiled_regex_cache: dict[str, re.Pattern[str]] = {}
    compiled_expr_cache: dict[str, _ExprCacheEntry] = {}
    scoped_cache: dict[str | None, tuple[list[_ScopedRecord], list[PayloadValidationError]]] = {
        None: (root_records, [])
    }
    emitted_scope_err_keys: set[tuple[str | None, int, str, str]] = set()

    def _get_scoped(
        records_path: str | None,
        apply_on_actions: Sequence[str] | None = None,
    ) -> tuple[list[_ScopedRecord], bool]:
        norm_path = records_path.strip() if records_path else None
        if norm_path in ("", "$"):
            norm_path = None
        if norm_path is None:
            return root_records, True
        if root_action_by_row and apply_on_actions:
            if not any(
                _action_matches(root_action_by_row.get(r.row_index), apply_on_actions)
                for r in root_records
            ):
                return [], False
        if norm_path not in scoped_cache:
            scoped_cache[norm_path] = _extract_scoped_records(root_records, norm_path)
        scoped, scope_errs = scoped_cache[norm_path]
        for s_err in scope_errs:
            if root_action_by_row and apply_on_actions:
                if not _action_matches(root_action_by_row.get(s_err.row_index), apply_on_actions):
                    continue
            err_key = (norm_path, s_err.row_index, s_err.path, s_err.rule_code)
            if err_key not in emitted_scope_err_keys:
                emitted_scope_err_keys.add(err_key)
                errors.append(s_err)
        return scoped, False

    # Nạp lô toàn bộ Lookup types cần dùng trong 1 truy vấn duy nhất (0 N+1)
    needed_lookup_types = _collect_needed_lookup_types(cfg)
    lookup_map: Mapping[str, set[str]] | None = None
    if needed_lookup_types:
        if lookup_provider is not None:
            raw_map = lookup_provider(set(needed_lookup_types))
            lookup_map = {str(k).strip().upper(): {str(v) for v in vals} for k, vals in raw_map.items()}
        elif conn is not None:
            lookup_map = _load_lookup_map_from_db(conn, needed_lookup_types)

    # Tầng 1: Field-level rules (hỗ trợ nhiều rule độc lập cùng field + when + apply_on_actions)
    for f_rule in cfg.fields:
        scoped_recs, is_root = _get_scoped(f_rule.records_path, f_rule.apply_on_actions)
        for rec in scoped_recs:
            if not _action_matches(_record_action(rec, is_root=is_root), f_rule.apply_on_actions):
                continue
            if f_rule.when is not None and not eval_condition(f_rule.when, rec.data):
                continue
            errors.extend(
                _validate_single_field_rule(
                    f_rule,
                    rec,
                    lookup_map=lookup_map,
                    compiled_regex_cache=compiled_regex_cache,
                )
            )

    # Tầng 2: Conditional rules (when -> then_required & then_rules)
    for c_rule in cfg.conditional:
        scoped_recs, is_root = _get_scoped(c_rule.records_path, c_rule.apply_on_actions)
        for rec in scoped_recs:
            rec_act = _record_action(rec, is_root=is_root)
            if not _action_matches(rec_act, c_rule.apply_on_actions):
                continue
            if not eval_condition(c_rule.when, rec.data):
                continue
            for req_field in c_rule.then_required:
                req_val = _resolve_field_value(rec.data, req_field)
                if _is_empty_value(req_val):
                    errors.append(
                        PayloadValidationError(
                            path=_format_field_path(rec.prefix, req_field),
                            row_index=rec.row_index,
                            field=req_field,
                            rule_code="CONDITIONAL_REQUIRED",
                            message=c_rule.message
                            or f"Trường '{req_field}' là bắt buộc theo quy tắc '{c_rule.name}'",
                        )
                    )
            for sub_rule in c_rule.then_rules:
                if sub_rule.records_path:
                    sub_targets, sub_scope_errs = _extract_scoped_records([rec], sub_rule.records_path)
                    errors.extend(sub_scope_errs)
                    sub_is_root = False
                else:
                    sub_targets = [rec]
                    sub_is_root = is_root
                for target_rec in sub_targets:
                    if not _action_matches(
                        _record_action(target_rec, is_root=sub_is_root), sub_rule.apply_on_actions
                    ):
                        continue
                    if sub_rule.when is not None and not eval_condition(sub_rule.when, target_rec.data):
                        continue
                    errors.extend(
                        _validate_single_field_rule(
                            sub_rule,
                            target_rec,
                            lookup_map=lookup_map,
                            compiled_regex_cache=compiled_regex_cache,
                        )
                    )

    # Tầng 3: Cross-field & Aggregate rules
    for cf_rule in cfg.cross_field:
        scoped_recs, is_root = _get_scoped(cf_rule.records_path, cf_rule.apply_on_actions)
        for rec in scoped_recs:
            if not _action_matches(_record_action(rec, is_root=is_root), cf_rule.apply_on_actions):
                continue
            cf_err = _validate_cross_field_rule(
                cf_rule,
                rec,
                compiled_expr_cache=compiled_expr_cache,
            )
            if cf_err is not None:
                errors.append(cf_err)

    # Tầng 4: Referential check (exists_in trên RECON_DS_*, nạp lô 0 N+1)
    if cfg.referential:
        pending_checks: list[_PendingRefCheck] = []
        grouped_keys: dict[tuple[str, str, bool], set[str]] = {}

        for ref_rule in cfg.referential:
            safe_table = validate_dataset_table_name(ref_rule.target_table_name)
            safe_col = validate_dataset_col_name(ref_rule.key_col)

            scoped_recs, is_root = _get_scoped(ref_rule.records_path, ref_rule.apply_on_actions)
            for rec in scoped_recs:
                if not _action_matches(_record_action(rec, is_root=is_root), ref_rule.apply_on_actions):
                    continue
                if ref_rule.when is not None and not eval_condition(ref_rule.when, rec.data):
                    continue
                raw_val = _resolve_field_value(rec.data, ref_rule.field)
                path = _format_field_path(rec.prefix, ref_rule.field)
                if _is_empty_value(raw_val):
                    if not ref_rule.skip_if_null:
                        errors.append(
                            PayloadValidationError(
                                path=path,
                                row_index=rec.row_index,
                                field=ref_rule.field,
                                rule_code="REFERENTIAL_REQUIRED",
                                message=ref_rule.message
                                or f"Trường tham chiếu '{ref_rule.field}' không được để trống",
                            )
                        )
                    continue

                key_str = _scalar_to_key_str(raw_val)
                group_id = (safe_table, safe_col, ref_rule.exclude_deleted)
                grouped_keys.setdefault(group_id, set()).add(key_str)
                pending_checks.append(
                    _PendingRefCheck(
                        rule=ref_rule,
                        table_name=safe_table,
                        key_col=safe_col,
                        row_index=rec.row_index,
                        path=path,
                        key_value=key_str,
                    )
                )

        if pending_checks:
            existing_by_group: dict[tuple[str, str, bool], set[str] | None] = {}
            table_columns_cache: dict[str, dict[str, str] | None] = {}

            for (tbl, col, excl_del), key_set in grouped_keys.items():
                if referential_provider is not None:
                    existing_by_group[(tbl, col, excl_del)] = {
                        str(k) for k in referential_provider(tbl, col, set(key_set), excl_del)
                    }
                elif conn is not None:
                    existing_by_group[(tbl, col, excl_del)] = _load_existing_keys_from_db(
                        conn,
                        tbl,
                        col,
                        key_set,
                        excl_del,
                        table_columns_cache,
                    )
                else:
                    existing_by_group[(tbl, col, excl_del)] = None

            for chk in pending_checks:
                existing = existing_by_group[(chk.table_name, chk.key_col, chk.rule.exclude_deleted)]
                if existing is None:
                    errors.append(
                        PayloadValidationError(
                            path=chk.path,
                            row_index=chk.row_index,
                            field=chk.rule.field,
                            rule_code="REFERENTIAL_UNAVAILABLE",
                            message=chk.rule.message
                            or f"Không có kết nối CSDL để kiểm tra khóa '{chk.rule.field}' tại bảng {chk.table_name}",
                        )
                    )
                elif chk.key_value not in existing:
                    errors.append(
                        PayloadValidationError(
                            path=chk.path,
                            row_index=chk.row_index,
                            field=chk.rule.field,
                            rule_code="REFERENTIAL_NOT_FOUND",
                            message=chk.rule.message
                            or f"Giá trị '{chk.key_value}' của trường '{chk.rule.field}' không tồn tại trong bảng {chk.table_name}",
                        )
                    )

    return errors
