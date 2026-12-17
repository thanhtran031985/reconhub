"""Trích xuất JSONPath an toàn, ánh xạ trường, phân trang và chuyển đổi Polars (Task 121 Bước 2).

Nguyên tắc:
- Không dùng ``eval`` hoặc thư viện ngoài; bộ phân tích JSONPath thuần Python chống ReDoS.
- Bảo toàn độ chính xác số thập phân tài chính bằng ``Decimal`` (``parse_json_safe``).
- Chuyển đổi bản ghi sang Polars DataFrame dạng chuỗi trước (string-first ``pl.String``)
  khớp chuẩn đọc dữ liệu đầu vào của ReconHub trước khi qua bước chuẩn hóa kiểu.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

import polars as pl

from app.engine.normalize import _apply_norm_ops

PaginationMode = Literal["NONE", "PAGE", "OFFSET", "CURSOR"]

_COL_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,59}$")
_IDENT_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class _KeyToken:
    key: str


@dataclass(frozen=True)
class _IndexToken:
    index: int


@dataclass(frozen=True)
class _WildcardToken:
    pass


_PathToken = _KeyToken | _IndexToken | _WildcardToken


@dataclass(frozen=True)
class _CompiledFieldRule:
    target_col: str
    raw_source: str
    tokens: tuple[_PathToken, ...]
    allow_literal_key: bool
    default: Any
    norm_ops: list[str | dict[str, Any]]


@dataclass(frozen=True)
class PageFetchEnvelope:
    """Gói phản hồi một trang kèm siêu dữ liệu HTTP phục vụ thu thập đa luồng an toàn."""

    payload: Any
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PaginationResult:
    """Kết quả thu thập dữ liệu phân trang từ nguồn REST API."""

    records: list[dict[str, Any]]
    pages_fetched: int
    truncated_by_max_rows: bool
    truncated_by_max_pages: bool
    resolved_records_path: str | None = None
    stopped_by_duplicate_page: bool = False
    total_pages_hint: int | None = None
    total_records_hint: int | None = None
    page_traces: list[dict[str, Any]] = field(default_factory=list)


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Hằng số JSON phi chuẩn không được phép: {token!r}")


def parse_json_safe(raw: str | bytes) -> Any:
    """Giải mã JSON bảo toàn số thập phân bằng ``Decimal`` (không mất chính xác float)."""
    if isinstance(raw, bytes):
        text = raw.decode("utf-8-sig")
    elif isinstance(raw, str):
        text = raw.lstrip("\ufeff")
    else:
        raise ValueError("Dữ liệu JSON đầu vào phải là str hoặc bytes")

    try:
        return json.loads(text, parse_float=Decimal, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON không hợp lệ: {exc}") from exc


def _compile_json_path(path: str | None) -> tuple[_PathToken, ...]:
    """Biên dịch đường dẫn JSONPath con (``$``, ``$.data.items``, ``$.results[0].rows``, ``[*]``)."""
    if path is None:
        return ()
    expr = path.strip()
    if not expr or expr == "$":
        return ()

    idx = 0
    length = len(expr)
    if expr.startswith("$"):
        idx = 1
        if idx < length and expr[idx] == ".":
            idx += 1
            if idx == length:
                raise ValueError(f"Đường dẫn JSONPath kết thúc bằng dấu chấm không hợp lệ: {path!r}")
        elif idx < length and expr[idx] != "[":
            raise ValueError(f"Đường dẫn JSONPath thiếu dấu '.' hoặc '[' sau '$': {path!r}")

    tokens: list[_PathToken] = []
    while idx < length:
        ch = expr[idx]
        if ch == ".":
            idx += 1
            if idx >= length or expr[idx] in {".", "["}:
                raise ValueError(f"Đường dẫn JSONPath chứa dấu chấm rỗng không hợp lệ: {path!r}")
            continue

        if ch == "[":
            close_idx = expr.find("]", idx + 1)
            if close_idx == -1:
                raise ValueError(f"Đường dẫn JSONPath thiếu dấu đóng ']': {path!r}")
            inner = expr[idx + 1 : close_idx].strip()
            if not inner:
                raise ValueError(f"Cặp ngoặc vuông rỗng trong JSONPath: {path!r}")

            if inner == "*":
                tokens.append(_WildcardToken())
            elif (inner.startswith("'") and inner.endswith("'")) or (inner.startswith('"') and inner.endswith('"')):
                if len(inner) < 2:
                    raise ValueError(f"Khóa chuỗi trong ngoặc vuông không hợp lệ: {path!r}")
                tokens.append(_KeyToken(inner[1:-1]))
            elif inner.isascii() and inner.isdigit():
                tokens.append(_IndexToken(int(inner)))
            else:
                raise ValueError(f"Chỉ số ngoặc vuông không hợp lệ trong JSONPath ({inner!r}): {path!r}")

            idx = close_idx + 1
            if idx < length and expr[idx] not in {".", "["}:
                raise ValueError(f"Thiếu dấu '.' sau ']' trong JSONPath: {path!r}")
        else:
            next_dot = expr.find(".", idx)
            next_bracket = expr.find("[", idx)
            stops = [pos for pos in (next_dot, next_bracket) if pos != -1]
            end_idx = min(stops) if stops else length
            seg = expr[idx:end_idx]
            if not seg or not _IDENT_SEGMENT_RE.match(seg):
                raise ValueError(f"Tên trường không hợp lệ trong JSONPath ({seg!r}): {path!r}")
            tokens.append(_KeyToken(seg))
            idx = end_idx
            if idx < length and expr[idx] == "." and idx + 1 >= length:
                raise ValueError(f"Đường dẫn JSONPath kết thúc bằng dấu chấm không hợp lệ: {path!r}")

    return tuple(tokens)


def _eval_tokens(current: Any, tokens: Sequence[_PathToken], pos: int = 0) -> Any:
    while pos < len(tokens):
        if current is None:
            return None
        tok = tokens[pos]
        if isinstance(tok, _KeyToken):
            if isinstance(current, Mapping):
                current = current.get(tok.key)
            else:
                return None
            pos += 1
        elif isinstance(tok, _IndexToken):
            if isinstance(current, Sequence) and not isinstance(current, (str, bytes, bytearray)):
                if 0 <= tok.index < len(current):
                    current = current[tok.index]
                else:
                    return None
            else:
                return None
            pos += 1
        else:
            # Wildcard [*] trên danh sách
            if not isinstance(current, Sequence) or isinstance(current, (str, bytes, bytearray)):
                return None
            projected: list[Any] = []
            remaining = tokens[pos + 1 :]
            for elem in current:
                sub = _eval_tokens(elem, remaining, 0)
                if sub is None:
                    continue
                if isinstance(sub, list) and remaining:
                    projected.extend(sub)
                else:
                    projected.append(sub)
            return projected
    return current


def extract_json_path(payload: Any, path: str | None = "$") -> Any:
    """Trích xuất giá trị từ dữ liệu JSON theo biểu thức JSONPath an toàn."""
    tokens = _compile_json_path(path)
    return _eval_tokens(payload, tokens, 0)


_COMMON_ENVELOPE_ARRAY_KEYS: tuple[str, ...] = (
    "items",
    "data",
    "records",
    "rows",
    "results",
    "value",
    "content",
    "entries",
    "list",
    "result",
    "payload",
)

_COMMON_OUTER_WRAPPERS: tuple[str, ...] = (
    "data",
    "result",
    "response",
    "body",
    "payload",
    "d",
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([Zz]|[+-]\d{2}:?\d{2})?$")


def _format_segment_token(seg: str) -> str:
    if _IDENT_SEGMENT_RE.match(seg):
        return f".{seg}"
    escaped = seg.replace("'", "")
    return f"['{escaped}']"


def _is_list_of_mappings(val: Any) -> bool:
    return isinstance(val, list) and all(isinstance(it, Mapping) for it in val[:50])


def discover_records_json_path(payload: Any) -> tuple[str, list[dict[str, Any]]]:
    """Tự động dò tìm mảng bản ghi ``list[dict]`` từ phản hồi JSON (chuẩn Cloud Auto-Detect)."""
    if _is_list_of_mappings(payload):
        return "$", [dict(it) for it in payload]

    if isinstance(payload, Mapping):
        # 1. Các khóa mảng chuẩn doanh nghiệp ở cấp 1 (ưu tiên mảng có phần tử trước mảng rỗng)
        empty_match_1: str | None = None
        for k in _COMMON_ENVELOPE_ARRAY_KEYS:
            if k in payload and _is_list_of_mappings(payload[k]):
                p_expr = f"${_format_segment_token(k)}"
                if payload[k]:
                    return p_expr, [dict(it) for it in payload[k]]
                if empty_match_1 is None:
                    empty_match_1 = p_expr

        # 2. Các gói bọc 2 tầng (VD: $.data.items, $.result.records, $.d.results của OData/GraphQL/Spring)
        empty_match_2: str | None = None
        for outer_k in _COMMON_OUTER_WRAPPERS:
            sub = payload.get(outer_k)
            if isinstance(sub, Mapping):
                for inner_k in _COMMON_ENVELOPE_ARRAY_KEYS:
                    if inner_k in sub and _is_list_of_mappings(sub[inner_k]):
                        p_expr = f"${_format_segment_token(outer_k)}{_format_segment_token(inner_k)}"
                        if sub[inner_k]:
                            return p_expr, [dict(it) for it in sub[inner_k]]
                        if empty_match_2 is None:
                            empty_match_2 = p_expr
                for sub_k, sub_v in sub.items():
                    if _is_list_of_mappings(sub_v):
                        p_expr = f"${_format_segment_token(outer_k)}{_format_segment_token(str(sub_k))}"
                        if sub_v:
                            return p_expr, [dict(it) for it in sub_v]
                        if empty_match_2 is None:
                            empty_match_2 = p_expr

        # 3. Bất kỳ trường cấp 1 nào có kiểu list[dict]
        empty_any: str | None = None
        for k, val in payload.items():
            if _is_list_of_mappings(val):
                p_expr = f"${_format_segment_token(str(k))}"
                if val:
                    return p_expr, [dict(it) for it in val]
                if empty_any is None:
                    empty_any = p_expr

        chosen_empty = empty_match_1 or empty_match_2 or empty_any
        if chosen_empty is not None:
            return chosen_empty, []

    raise ValueError(
        "Không tìm thấy mảng đối tượng JSON (list[dict]) trong phản hồi API. "
        "Vui lòng nhập cụ thể đường dẫn JSONPath (ví dụ: $.data.items)."
    )


def extract_records(
    payload: Any,
    records_json_path: str | None = "$",
    *,
    max_rows: int | None = None,
) -> list[dict[str, Any]]:
    """Trích xuất danh sách bản ghi (``list[dict]``) tại ``records_json_path`` (hỗ trợ ``AUTO``)."""
    if max_rows is not None and max_rows < 1:
        raise ValueError(f"max_rows phải >= 1 (nhận: {max_rows})")

    if records_json_path is not None and records_json_path.strip().upper() in ("AUTO", "$AUTO"):
        _, auto_rows = discover_records_json_path(payload)
        return auto_rows[:max_rows] if max_rows is not None else auto_rows

    extracted = extract_json_path(payload, records_json_path)
    if extracted is None:
        return []
    if not isinstance(extracted, list):
        hint = ""
        if isinstance(extracted, Mapping):
            list_keys = [str(k) for k, v in list(extracted.items())[:20] if isinstance(v, list)]
            if list_keys:
                suggested = ", ".join(f"$.{k}" for k in list_keys[:5])
                hint = f" (gợi ý JSONPath mảng có sẵn: {suggested})"
        raise ValueError(
            f"Giá trị tại đường dẫn {records_json_path or '$'!r} phải là danh sách (list), "
            f"nhận kiểu {type(extracted).__name__}{hint}"
        )

    sliced = extracted[:max_rows] if max_rows is not None else extracted
    out: list[dict[str, Any]] = []
    for i, item in enumerate(sliced):
        if not isinstance(item, Mapping):
            raise ValueError(
                f"Phần tử thứ {i} tại {records_json_path or '$'!r} phải là object (dict), "
                f"nhận kiểu {type(item).__name__}"
            )
        out.append(dict(item))
    return out


def _validate_target_col_name(col_name: str) -> str:
    clean = col_name.strip()
    if not _COL_NAME_RE.match(clean):
        raise ValueError(
            f"Tên cột đích Dataset không hợp lệ: {col_name!r} "
            "(bắt buộc khớp ^[A-Z][A-Z0-9_]{0,59}$ và không dùng tiền tố hệ thống '__')"
        )
    return clean


def _compile_field_mapping(
    field_mapping: Mapping[str, str | Mapping[str, Any]] | Sequence[Mapping[str, Any]],
) -> list[_CompiledFieldRule]:
    rules: list[_CompiledFieldRule] = []

    if isinstance(field_mapping, Mapping):
        for target_raw, spec in field_mapping.items():
            target_col = _validate_target_col_name(str(target_raw))
            if isinstance(spec, str):
                src_path = spec.strip()
                default_val: Any = None
                norm_ops: list[str | dict[str, Any]] = []
            elif isinstance(spec, Mapping):
                raw_src = spec.get("source") or spec.get("source_path")
                if not isinstance(raw_src, str) or not raw_src.strip():
                    raise ValueError(f"Cột {target_col!r} thiếu khai báo đường dẫn 'source'")
                src_path = raw_src.strip()
                default_val = spec.get("default")
                raw_norm = spec.get("norm") or []
                if not isinstance(raw_norm, list):
                    raise ValueError(f"Quy tắc 'norm' của cột {target_col!r} phải là list")
                norm_ops = list(raw_norm)
            else:
                raise ValueError(f"Cấu hình ánh xạ cho cột {target_col!r} không hợp lệ")

            if not src_path:
                raise ValueError(f"Đường dẫn nguồn cho cột {target_col!r} không được rỗng")

            rules.append(
                _CompiledFieldRule(
                    target_col=target_col,
                    raw_source=src_path,
                    tokens=_compile_json_path(src_path),
                    allow_literal_key=not src_path.startswith("$"),
                    default=default_val,
                    norm_ops=norm_ops,
                )
            )
    elif isinstance(field_mapping, Sequence) and not isinstance(field_mapping, (str, bytes)):
        for idx, item in enumerate(field_mapping):
            if not isinstance(item, Mapping):
                raise ValueError(f"Phần tử ánh xạ thứ {idx} phải là dict")
            raw_target = item.get("target") or item.get("col_name") or item.get("target_col")
            raw_src = item.get("source") or item.get("source_path")
            if not isinstance(raw_target, str) or not raw_target.strip():
                raise ValueError(f"Phần tử ánh xạ thứ {idx} thiếu tên cột đích ('target'/'col_name')")
            if not isinstance(raw_src, str) or not raw_src.strip():
                raise ValueError(f"Phần tử ánh xạ thứ {idx} thiếu đường dẫn nguồn ('source'/'source_path')")

            target_col = _validate_target_col_name(raw_target)
            src_path = raw_src.strip()
            raw_norm = item.get("norm") or []
            if not isinstance(raw_norm, list):
                raise ValueError(f"Quy tắc 'norm' của cột {target_col!r} phải là list")

            rules.append(
                _CompiledFieldRule(
                    target_col=target_col,
                    raw_source=src_path,
                    tokens=_compile_json_path(src_path),
                    allow_literal_key=not src_path.startswith("$"),
                    default=item.get("default"),
                    norm_ops=list(raw_norm),
                )
            )
    else:
        raise ValueError("field_mapping phải là dict hoặc danh sách quy tắc ánh xạ")

    return rules


def apply_field_mapping(
    records: Sequence[Mapping[str, Any]],
    field_mapping: Mapping[str, str | Mapping[str, Any]] | Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Ánh xạ các trường nguồn (kể cả lồng nhau như ``customer.code``) sang cột ``COL_NAME`` của Dataset.

    Hỗ trợ ``field_mapping`` ở 2 dạng:
    1. Dict ``{COL_NAME: source_path | {"source": ..., "default": ..., "norm": [...]}}``
    2. List ``[{"source": "customer.code", "target": "CUSTOMER_CODE", "default": ..., "norm": [...]}]``
    """
    compiled = _compile_field_mapping(field_mapping)
    if not records:
        return []

    mapped_rows: list[dict[str, Any]] = []
    for rec in records:
        row_out: dict[str, Any] = {}
        for rule in compiled:
            if rule.allow_literal_key and rule.raw_source in rec:
                val = rec[rule.raw_source]
            else:
                val = _eval_tokens(rec, rule.tokens, 0)

            if val is None:
                val = rule.default

            if val is not None and rule.norm_ops:
                val = _apply_norm_ops(str(val), rule.norm_ops)

            row_out[rule.target_col] = val
        mapped_rows.append(row_out)

    return mapped_rows


def _coerce_scalar_to_str(val: Any) -> str | None:
    """Ép kiểu giá trị bất kỳ về chuỗi phục vụ DataFrame string-first (giữ nguyên None)."""
    if val is None:
        return None
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, Decimal):
        return format(val, "f")
    if isinstance(val, str):
        return val
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, (Mapping, list, tuple)):
        return json.dumps(val, ensure_ascii=False, default=str)
    return str(val)


def records_to_polars_df(
    records: Sequence[Mapping[str, Any]],
    *,
    columns: Sequence[str] | None = None,
    include_row_no: bool = False,
) -> pl.DataFrame:
    """Chuyển danh sách dict sang Polars DataFrame dạng chuỗi trước (mọi cột dữ liệu ``pl.String``)."""
    if columns is not None:
        col_names = list(columns)
    else:
        seen: dict[str, None] = {}
        for rec in records:
            for k in rec:
                if k != "__row_no" and k not in seen:
                    seen[k] = None
        col_names = list(seen.keys())

    schema: dict[str, Any] = {col: pl.String for col in col_names}
    if not records:
        if include_row_no:
            schema["__row_no"] = pl.Int64
        return pl.DataFrame(schema=schema)

    col_series: dict[str, Any] = {col: [_coerce_scalar_to_str(rec.get(col)) for rec in records] for col in col_names}
    df = pl.DataFrame(col_series, schema=schema)
    if include_row_no:
        df = df.with_columns(pl.Series("__row_no", list(range(1, len(records) + 1)), dtype=pl.Int64))
    return df


def _eval_has_more_flag(val: Any) -> bool:
    """Đánh giá giá trị JSONPath điều kiện tiếp tục phân trang (boolean ``has_next`` hoặc chuỗi cursor)."""
    if val is None or val is False:
        return False
    if val is True:
        return True
    if isinstance(val, (int, float, Decimal)):
        return val != 0
    if isinstance(val, str):
        s = val.strip().lower()
        return s not in ("", "false", "0", "no", "n", "null", "none")
    return bool(val)


def _auto_detect_has_more_false(payload: Any) -> bool:
    """Phát hiện cờ ``has_next`` / ``hasMore`` tường minh bằng ``False`` ở gốc hoặc trong ``pagination`` / ``meta``."""
    if not isinstance(payload, Mapping):
        return False
    flag_keys = ("has_next", "hasNext", "has_more", "hasMore")
    for fk in flag_keys:
        if fk in payload and payload[fk] is False:
            return True
    for wrap_key in ("pagination", "page_info", "pageInfo", "meta"):
        sub = payload.get(wrap_key)
        if isinstance(sub, Mapping):
            for fk in flag_keys:
                if fk in sub and sub[fk] is False:
                    return True
    return False


def _auto_detect_has_more_true(payload: Any) -> bool:
    """Phát hiện cờ ``has_next`` / ``hasMore`` tường minh bằng ``True`` ở gốc hoặc trong ``pagination`` / ``meta``."""
    if not isinstance(payload, Mapping):
        return False
    flag_keys = ("has_next", "hasNext", "has_more", "hasMore")
    for fk in flag_keys:
        if fk in payload and payload[fk] is True:
            return True
    for wrap_key in ("pagination", "page_info", "pageInfo", "meta"):
        sub = payload.get(wrap_key)
        if isinstance(sub, Mapping):
            for fk in flag_keys:
                if fk in sub and sub[fk] is True:
                    return True
    return False


def _coerce_non_neg_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val >= 0 else None
    if isinstance(val, Decimal) and val == int(val):
        iv = int(val)
        return iv if iv >= 0 else None
    if isinstance(val, str):
        s = val.strip()
        if s.isascii() and s.isdigit():
            return int(s)
    return None


def extract_pagination_hints(payload: Any) -> tuple[int | None, int | None]:
    """Trích xuất ``(total_pages_hint, total_records_hint)`` từ phản hồi JSON (gốc hoặc ``pagination``/``meta``/``result``)."""
    if not isinstance(payload, Mapping):
        return None, None

    page_keys = ("total_pages", "totalPages", "pageCount", "page_count")
    record_keys = ("total_records", "totalRecords", "totalCount", "total_count", "total")
    wrappers = ("pagination", "meta", "result", "page_info", "pageInfo", "data", "Result", "Data")

    total_pages: int | None = None
    total_records: int | None = None

    sources: list[Mapping[str, Any]] = [payload]
    for wk in wrappers:
        sub = payload.get(wk)
        if isinstance(sub, Mapping):
            sources.append(sub)

    for src in sources:
        if total_pages is None:
            for pk in page_keys:
                if pk in src:
                    cand_p = _coerce_non_neg_int(src.get(pk))
                    if cand_p is not None and cand_p > 0:
                        total_pages = cand_p
                        break
        if total_records is None:
            for rk in record_keys:
                if rk in src:
                    cand_r = _coerce_non_neg_int(src.get(rk))
                    if cand_r is not None:
                        total_records = cand_r
                        break
        if total_pages is not None and total_records is not None:
            break

    return total_pages, total_records


def _compute_batch_sha256(batch: Sequence[Mapping[str, Any]]) -> str:
    serialized = json.dumps(batch, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


_MAX_TRACE_HEAD_ITEMS = 5000


def _append_capped_trace(traces: list[dict[str, Any]], entry: dict[str, Any]) -> None:
    """Giữ tối đa 5,000 trang đầu + trang cuối cùng trong RAM để an toàn khi chạy 100k trang."""
    if len(traces) <= _MAX_TRACE_HEAD_ITEMS:
        traces.append(entry)
    else:
        traces[_MAX_TRACE_HEAD_ITEMS] = entry


def _format_page_label(
    mode: PaginationMode,
    *,
    seq_no: int,
    marker: int | str | None,
    total_pages_hint: int | None,
) -> str:
    if mode in ("NONE", "PAGE"):
        p_num = marker if marker is not None else seq_no
        if total_pages_hint is not None and total_pages_hint > 0:
            return f"Trang {p_num} / {total_pages_hint}"
        return f"Trang {p_num}"
    if mode == "OFFSET":
        off = marker if marker is not None else 0
        return f"Offset {off}"
    return f"Cursor #{seq_no}"


def _notify_page_callbacks(
    on_page_progress: Callable[..., None] | None,
    on_page_event: Callable[[dict[str, Any]], None] | None,
    *,
    pages_fetched: int,
    rows_accumulated: int,
    trace_entry: dict[str, Any],
) -> None:
    if on_page_event is not None:
        on_page_event(trace_entry)
    if on_page_progress is None:
        return
    try:
        sig = inspect.signature(on_page_progress)
        params = list(sig.parameters.values())
        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        pos_params = [
            p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        if has_varargs or len(pos_params) >= 4:
            on_page_progress(
                pages_fetched,
                rows_accumulated,
                trace_entry.get("total_pages_hint"),
                trace_entry.get("total_records_hint"),
            )
        elif len(pos_params) == 1:
            on_page_progress(trace_entry)
        else:
            on_page_progress(pages_fetched, rows_accumulated)
    except (TypeError, ValueError):
        on_page_progress(pages_fetched, rows_accumulated)


def _unwrap_fetch_outcome(raw_outcome: Any) -> tuple[Any, dict[str, Any]]:
    if isinstance(raw_outcome, PageFetchEnvelope):
        return raw_outcome.payload, dict(raw_outcome.meta)
    return raw_outcome, {}


def collect_paginated_records(
    fetch_page_fn: Callable[[dict[str, Any]], Any],
    *,
    mode: PaginationMode = "NONE",
    records_json_path: str | None = "$",
    page_param: str = "page",
    page_size_param: str | None = "page_size",
    offset_param: str = "offset",
    limit_param: str | None = "limit",
    cursor_param: str = "cursor",
    next_cursor_json_path: str | None = None,
    page_size: int = 100,
    start_page: int = 1,
    start_offset: int = 0,
    max_pages: int = 100,
    max_rows: int = 100_000,
    concurrency: int = 1,
    on_page_progress: Callable[..., None] | None = None,
    on_page_event: Callable[[dict[str, Any]], None] | None = None,
) -> PaginationResult:
    """Thu thập bản ghi qua các chế độ phân trang ``NONE | PAGE | OFFSET | CURSOR`` (hỗ trợ chống lặp SHA-256 & tải song song)."""
    if max_pages < 1:
        raise ValueError(f"max_pages phải >= 1 (nhận: {max_pages})")
    if max_rows < 1:
        raise ValueError(f"max_rows phải >= 1 (nhận: {max_rows})")
    if page_size < 1:
        raise ValueError(f"page_size phải >= 1 (nhận: {page_size})")
    if concurrency < 1:
        raise ValueError(f"concurrency phải >= 1 (nhận: {concurrency})")
    if mode not in ("NONE", "PAGE", "OFFSET", "CURSOR"):
        raise ValueError(f"Chế độ phân trang không hỗ trợ: {mode!r}")

    if mode == "CURSOR" and (not next_cursor_json_path or not next_cursor_json_path.strip()):
        raise ValueError("Chế độ phân trang CURSOR yêu cầu khai báo next_cursor_json_path")

    all_records: list[dict[str, Any]] = []
    pages_fetched = 0
    truncated_by_max_rows = False
    truncated_by_max_pages = False
    stopped_by_duplicate_page = False
    latest_total_pages_hint: int | None = None
    latest_total_records_hint: int | None = None
    page_traces: list[dict[str, Any]] = []

    is_auto_path = records_json_path is not None and records_json_path.strip().upper() in ("AUTO", "$AUTO")
    resolved_path: str | None = None if is_auto_path else (records_json_path or "$")

    def _update_hints(payload: Any) -> None:
        nonlocal latest_total_pages_hint, latest_total_records_hint
        tp, tr = extract_pagination_hints(payload)
        if tp is not None:
            latest_total_pages_hint = tp
        if tr is not None:
            latest_total_records_hint = tr

    def _record_trace(
        *,
        seq_no: int,
        marker: int | str | None,
        rows_returned: int,
        stop_reason: str,
        http_meta: Mapping[str, Any],
    ) -> None:
        trace_entry: dict[str, Any] = {
            **http_meta,
            "seq_no": seq_no,
            "page_number_or_offset": marker,
            "page_label": _format_page_label(
                mode,
                seq_no=seq_no,
                marker=marker,
                total_pages_hint=latest_total_pages_hint,
            ),
            "rows_returned": rows_returned,
            "total_rows_accumulated": len(all_records),
            "total_pages_hint": latest_total_pages_hint,
            "total_records_hint": latest_total_records_hint,
            "stop_reason": stop_reason,
        }
        _notify_page_callbacks(
            on_page_progress,
            on_page_event,
            pages_fetched=seq_no,
            rows_accumulated=len(all_records),
            trace_entry=trace_entry,
        )
        _append_capped_trace(page_traces, trace_entry)

    if mode == "NONE":
        payload, http_meta = _unwrap_fetch_outcome(fetch_page_fn({}))
        pages_fetched = 1
        _update_hints(payload)
        if is_auto_path:
            resolved_path, batch = discover_records_json_path(payload)
        else:
            batch = extract_records(payload, records_json_path)
        if len(batch) > max_rows:
            all_records.extend(batch[:max_rows])
            truncated_by_max_rows = True
            stop_reason = "Chạm giới hạn dòng tối đa (dừng)"
        else:
            all_records.extend(batch)
            stop_reason = "Mảng rỗng (dừng)" if not batch else "Chế độ không phân trang (1 lần gọi)"
        _record_trace(
            seq_no=1,
            marker=1,
            rows_returned=len(batch),
            stop_reason=stop_reason,
            http_meta=http_meta,
        )
        return PaginationResult(
            records=all_records,
            pages_fetched=pages_fetched,
            truncated_by_max_rows=truncated_by_max_rows,
            truncated_by_max_pages=False,
            resolved_records_path=resolved_path,
            stopped_by_duplicate_page=False,
            total_pages_hint=latest_total_pages_hint,
            total_records_hint=latest_total_records_hint,
            page_traces=page_traces,
        )

    current_page = start_page
    current_offset = start_offset
    current_cursor: str | None = None
    seen_cursors: set[str] = set()
    prev_batch_hash: str | None = None

    def _build_params_for_marker(marker: int | str | None) -> dict[str, Any]:
        p: dict[str, Any] = {}
        if mode == "PAGE":
            p[page_param] = int(marker) if marker is not None else start_page
            if page_size_param:
                p[page_size_param] = page_size
        elif mode == "OFFSET":
            p[offset_param] = int(marker) if marker is not None else start_offset
            if limit_param:
                p[limit_param] = page_size
        elif mode == "CURSOR":
            if marker is not None:
                p[cursor_param] = str(marker)
            if limit_param:
                p[limit_param] = page_size
        return p

    def _consume_fetched_page(
        payload: Any,
        http_meta: Mapping[str, Any],
        marker: int | str | None,
    ) -> bool:
        """Xử lý 1 trang theo thứ tự tăng dần; trả ``True`` nếu cần dừng phân trang ngay."""
        nonlocal pages_fetched, resolved_path, prev_batch_hash
        nonlocal truncated_by_max_rows, truncated_by_max_pages, stopped_by_duplicate_page
        nonlocal current_cursor

        pages_fetched += 1
        _update_hints(payload)
        if is_auto_path and resolved_path is None:
            resolved_path, batch = discover_records_json_path(payload)
        else:
            batch = extract_records(payload, resolved_path or records_json_path)

        if not batch:
            _record_trace(
                seq_no=pages_fetched,
                marker=marker,
                rows_returned=0,
                stop_reason="Mảng rỗng (dừng)",
                http_meta=http_meta,
            )
            return True

        if mode in ("PAGE", "OFFSET"):
            cur_hash = _compute_batch_sha256(batch)
            if prev_batch_hash is not None and cur_hash == prev_batch_hash:
                stopped_by_duplicate_page = True
                _record_trace(
                    seq_no=pages_fetched,
                    marker=marker,
                    rows_returned=len(batch),
                    stop_reason="Trùng dữ liệu trang trước (dừng chống lặp)",
                    http_meta=http_meta,
                )
                return True
            prev_batch_hash = cur_hash

        remaining = max_rows - len(all_records)
        if len(batch) >= remaining:
            all_records.extend(batch[:remaining])
            if len(batch) > remaining:
                truncated_by_max_rows = True
            elif mode == "CURSOR" or (next_cursor_json_path and next_cursor_json_path.strip()):
                nxt = extract_json_path(payload, next_cursor_json_path)
                truncated_by_max_rows = _eval_has_more_flag(nxt)
            elif _auto_detect_has_more_false(payload):
                truncated_by_max_rows = False
            else:
                truncated_by_max_rows = len(batch) >= page_size

            stop_msg = (
                "Chạm giới hạn dòng tối đa (dừng)"
                if truncated_by_max_rows
                else (
                    "has_next=false (dừng)" if _auto_detect_has_more_false(payload) else "Đủ dữ liệu trang cuối (dừng)"
                )
            )
            _record_trace(
                seq_no=pages_fetched,
                marker=marker,
                rows_returned=len(batch),
                stop_reason=stop_msg,
                http_meta=http_meta,
            )
            return True

        all_records.extend(batch)

        should_stop = False
        stop_reason = "Còn dữ liệu (tiếp tục)"

        if mode in ("PAGE", "OFFSET"):
            if next_cursor_json_path and next_cursor_json_path.strip():
                has_more = _eval_has_more_flag(extract_json_path(payload, next_cursor_json_path))
                if not has_more:
                    should_stop = True
                    stop_reason = "has_next=false (dừng)"
                else:
                    stop_reason = "has_next=true (tiếp tục)"
            elif _auto_detect_has_more_false(payload):
                should_stop = True
                stop_reason = "has_next=false (dừng)"
            elif (
                mode == "PAGE"
                and isinstance(marker, int)
                and latest_total_pages_hint is not None
                and latest_total_pages_hint > 0
                and marker >= start_page + latest_total_pages_hint - 1
            ):
                should_stop = True
                stop_reason = f"Đạt trang cuối ({marker} / {latest_total_pages_hint}, dừng)"
            elif (mode == "PAGE" and page_size_param and len(batch) < page_size) or (
                mode == "OFFSET" and limit_param and len(batch) < page_size
            ):
                should_stop = True
                stop_reason = "Trang cuối (ít hơn cỡ trang, dừng)"
            elif (
                mode == "OFFSET"
                and latest_total_records_hint is not None
                and latest_total_records_hint > 0
                and len(all_records) >= latest_total_records_hint
            ):
                should_stop = True
                stop_reason = "Đủ tổng số bản ghi (dừng)"
            elif _auto_detect_has_more_true(payload):
                stop_reason = "has_next=true (tiếp tục)"
        elif mode == "CURSOR":
            nxt_val = extract_json_path(payload, next_cursor_json_path)
            if nxt_val is None or str(nxt_val).strip() == "":
                should_stop = True
                stop_reason = "Hết cursor tiếp theo (dừng)"
            else:
                next_cursor_str = str(nxt_val).strip()
                if next_cursor_str in seen_cursors:
                    raise ValueError(f"Phát hiện vòng lặp cursor trùng lặp từ nguồn API ({next_cursor_str!r})")
                seen_cursors.add(next_cursor_str)
                current_cursor = next_cursor_str
                stop_reason = "Có cursor tiếp theo (tiếp tục)"

        if not should_stop and pages_fetched >= max_pages:
            truncated_by_max_pages = True
            should_stop = True
            stop_reason = "Đủ số trang tối đa"

        _record_trace(
            seq_no=pages_fetched,
            marker=marker,
            rows_returned=len(batch),
            stop_reason=stop_reason,
            http_meta=http_meta,
        )
        return should_stop

    eff_workers = min(int(concurrency), 20) if mode in ("PAGE", "OFFSET") else 1

    # Chạy tuần tự cho CURSOR hoặc khi concurrency == 1
    if eff_workers <= 1:
        while pages_fetched < max_pages:
            marker: int | str | None
            if mode == "PAGE":
                marker = current_page
            elif mode == "OFFSET":
                marker = current_offset
            else:
                marker = current_cursor

            prev_len = len(all_records)
            payload, http_meta = _unwrap_fetch_outcome(fetch_page_fn(_build_params_for_marker(marker)))
            if _consume_fetched_page(payload, http_meta, marker):
                break
            if mode == "PAGE":
                current_page += 1
            elif mode == "OFFSET":
                current_offset += len(all_records) - prev_len
    else:
        # Song song theo đợt (wave): LUÔN gọi Trang 1 trước để lấy Token cache + total_pages_hint
        first_marker = current_page if mode == "PAGE" else current_offset
        prev_len = len(all_records)
        first_payload, first_meta = _unwrap_fetch_outcome(fetch_page_fn(_build_params_for_marker(first_marker)))
        stopped_first = _consume_fetched_page(first_payload, first_meta, first_marker)
        first_added = len(all_records) - prev_len

        if not stopped_first and pages_fetched < max_pages:
            if mode == "PAGE":
                current_page += 1
            else:
                current_offset += first_added

            eff_step = page_size if limit_param else max(1, first_added)
            # Nếu OFFSET có batch khác bước nhảy dự kiến, lui về tuần tự để không lệch offset
            if mode == "OFFSET" and first_added != eff_step:
                while pages_fetched < max_pages:
                    prev_l = len(all_records)
                    p_out, h_meta = _unwrap_fetch_outcome(fetch_page_fn(_build_params_for_marker(current_offset)))
                    if _consume_fetched_page(p_out, h_meta, current_offset):
                        break
                    current_offset += len(all_records) - prev_l
            else:
                with ThreadPoolExecutor(max_workers=eff_workers) as pool:
                    done_all = False
                    while not done_all and pages_fetched < max_pages:
                        remaining_pages_cap = max_pages - pages_fetched
                        wave_size = min(eff_workers, remaining_pages_cap)

                        if mode == "PAGE" and latest_total_pages_hint is not None and latest_total_pages_hint > 0:
                            hint_last_page = start_page + latest_total_pages_hint - 1
                            if current_page <= hint_last_page:
                                wave_size = min(wave_size, hint_last_page - current_page + 1)
                            else:
                                wave_size = 1
                        elif (
                            mode == "OFFSET" and latest_total_records_hint is not None and latest_total_records_hint > 0
                        ):
                            hint_end_off = start_offset + latest_total_records_hint
                            if current_offset < hint_end_off:
                                est_pages_left = (hint_end_off - current_offset + eff_step - 1) // eff_step
                                wave_size = min(wave_size, max(1, est_pages_left))
                            else:
                                wave_size = 1

                        wave_markers: list[int] = [
                            (current_page + idx) if mode == "PAGE" else (current_offset + idx * eff_step)
                            for idx in range(wave_size)
                        ]
                        futures: list[Future[Any]] = [
                            pool.submit(fetch_page_fn, _build_params_for_marker(mk)) for mk in wave_markers
                        ]

                        next_consume_idx = 0
                        pending_futs: set[Future[Any]] = set(futures)
                        wave_added_rows = 0

                        while next_consume_idx < len(futures):
                            if not futures[next_consume_idx].done() and pending_futs:
                                _, pending_futs = wait(pending_futs, return_when=FIRST_COMPLETED)

                            while next_consume_idx < len(futures) and futures[next_consume_idx].done():
                                fut = futures[next_consume_idx]
                                mk = wave_markers[next_consume_idx]
                                raw_out = fut.result()
                                p_out, h_meta = _unwrap_fetch_outcome(raw_out)
                                before_cnt = len(all_records)
                                should_stop_now = _consume_fetched_page(p_out, h_meta, mk)
                                wave_added_rows += len(all_records) - before_cnt
                                next_consume_idx += 1

                                if should_stop_now:
                                    done_all = True
                                    for rest_fut in futures[next_consume_idx:]:
                                        rest_fut.cancel()
                                    break

                            if done_all:
                                break

                        if not done_all:
                            if mode == "PAGE":
                                current_page += wave_size
                            else:
                                current_offset += wave_added_rows

    return PaginationResult(
        records=all_records,
        pages_fetched=pages_fetched,
        truncated_by_max_rows=truncated_by_max_rows,
        truncated_by_max_pages=truncated_by_max_pages,
        resolved_records_path=resolved_path,
        stopped_by_duplicate_page=stopped_by_duplicate_page,
        total_pages_hint=latest_total_pages_hint,
        total_records_hint=latest_total_records_hint,
        page_traces=page_traces,
    )


def _sanitize_col_name_from_json_key(raw_key: str, used: set[str]) -> str:
    """Chuyển tên trường JSON bất kỳ (camelCase, snake_case, dấu chấm/gạch) thành COL_NAME chuẩn <= 30 ký tự."""
    # Tách camelCase -> snake_case trước khi viết hoa
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(raw_key).strip())
    upper = re.sub(r"[^A-Za-z0-9_]+", "_", snake).strip("_").upper()
    while "__" in upper:
        upper = upper.replace("__", "_")
    if not upper or not upper[0].isalpha():
        upper = f"COL_{upper}" if upper else "COL_VAL"
    base = upper[:26] if len(upper) > 30 else upper
    candidate = base[:30]
    suffix = 2
    while candidate in used:
        tag = f"_{suffix}"
        candidate = f"{base[: 30 - len(tag)]}{tag}"
        suffix += 1
    used.add(candidate)
    return candidate


def infer_dataset_schema_from_records(
    records: Sequence[Mapping[str, Any]],
    *,
    max_columns: int = 100,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Tự động suy luận danh sách cột Dataset (STRING/NUMBER/DATE/DATETIME) và ánh xạ trường từ dữ liệu mẫu JSON."""
    raw_keys: list[str] = []
    seen_keys: set[str] = set()
    for rec in records[:200]:
        for rk in rec:
            ks = str(rk)
            if ks not in seen_keys:
                seen_keys.add(ks)
                raw_keys.append(ks)
                if len(raw_keys) >= max_columns:
                    break
        if len(raw_keys) >= max_columns:
            break

    used_col_names: set[str] = set()
    columns: list[dict[str, Any]] = []
    field_mapping: list[dict[str, Any]] = []

    for idx, rk in enumerate(raw_keys):
        col_name = _sanitize_col_name_from_json_key(rk, used_col_names)
        non_null_vals = [rec[rk] for rec in records[:200] if rk in rec and rec[rk] is not None and rec[rk] != ""]

        data_type = "STRING"
        max_len: int | None = 500
        precision: int | None = None
        scale: int | None = None

        if non_null_vals:
            if all(isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) for v in non_null_vals):
                data_type = "NUMBER"
                max_len = None
                precision = 28
                scale = 6
            elif all(isinstance(v, str) and bool(_ISO_DATE_RE.match(v.strip())) for v in non_null_vals):
                data_type = "DATE"
                max_len = None
            elif all(isinstance(v, str) and bool(_ISO_DATETIME_RE.match(v.strip())) for v in non_null_vals):
                data_type = "DATETIME"
                max_len = None
            else:
                observed_max = max(len(_coerce_scalar_to_str(v) or "") for v in non_null_vals)
                max_len = max(255, min(4000, observed_max * 2))

        col_spec: dict[str, Any] = {
            "col_name": col_name,
            "label": rk[:200],
            "data_type": data_type,
            "is_required": False,
            "is_business_key": False,
            "source_header": rk[:200],
            "display_order": (idx + 1) * 10,
        }
        if max_len is not None:
            col_spec["max_length"] = max_len
        if precision is not None:
            col_spec["precision"] = precision
        if scale is not None:
            col_spec["scale"] = scale
        columns.append(col_spec)

        # Chỉ sinh quy tắc ánh xạ tường minh khi khóa JSON không khớp trực tiếp không phân biệt hoa/thường
        if rk.lower() != col_name.lower():
            src_expr = rk if _IDENT_SEGMENT_RE.match(rk) else f"${_format_segment_token(rk)}"
            field_mapping.append({"source": src_expr, "target": col_name})

    return columns, field_mapping


_TOKEN_PRIORITY_KEYS: tuple[str, ...] = (
    "access_token",
    "accessToken",
    "token",
    "jwt",
    "id_token",
    "idToken",
    "sessionToken",
    "session_token",
    "authToken",
    "auth_token",
    "bearerToken",
    "apiKey",
    "api_key",
    "AccessToken",
    "Token",
)

_TOKEN_ENVELOPE_WRAPPERS: tuple[str, ...] = (
    "result",
    "data",
    "response",
    "payload",
    "body",
    "Result",
    "Data",
    "d",
)

_JWT_LIKE_RE = re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")


def _mask_token_preview(raw_tok: str) -> str:
    s = raw_tok.strip()
    if len(s) <= 12:
        return "***"
    return f"{s[:6]}...{s[-4:]} (len={len(s)})"


def mask_secrets_in_json_preview(payload: Any, *, extracted_token: str | None = None) -> Any:
    """Che bớt phần giữa của các giá trị token/secret trong bản xem trước JSON (tuân thủ không lộ nguyên văn secret ra UI)."""
    secret_key_subs = ("token", "secret", "password", "apikey", "api_key")

    def _walk(node: Any, parent_key: str = "") -> Any:
        if isinstance(node, Mapping):
            return {str(k): _walk(v, str(k)) for k, v in node.items()}
        if isinstance(node, list):
            return [_walk(it, parent_key) for it in node[:100]]
        if isinstance(node, str):
            pk_low = parent_key.lower()
            is_extracted = bool(extracted_token and node.strip() == extracted_token.strip())
            is_secret_field = any(sub in pk_low for sub in secret_key_subs) or bool(_JWT_LIKE_RE.match(node.strip()))
            if is_extracted or is_secret_field:
                return _mask_token_preview(node)
        return node

    return _walk(payload)


def discover_session_token(
    payload: Any,
    response_headers: Mapping[str, str] | None = None,
    extract_spec: str = "AUTO",
) -> tuple[str, str, list[dict[str, str]]]:
    """Trích xuất chuỗi Token xác thực từ phản hồi Login (hỗ trợ AUTO, JSONPath hoặc ``header:<Tên>``).

    Returns:
        ``(resolved_path, token_value, candidates)`` trong đó ``candidates`` liệt kê các đường dẫn
        ứng viên tìm thấy kèm bản xem trước đã che một phần.
    """
    hdr_map = {str(k).lower(): (str(k), str(v).strip()) for k, v in (response_headers or {}).items() if str(v).strip()}
    candidates: list[dict[str, str]] = []
    seen_paths: set[str] = set()

    def _add_candidate(path_str: str, val_str: str) -> None:
        if path_str not in seen_paths and val_str:
            seen_paths.add(path_str)
            candidates.append({"path": path_str, "preview": _mask_token_preview(val_str)})

    # Thu thập ứng viên từ JSON payload (tối đa 3 tầng để hiển thị gợi ý trên UI)
    raw_by_path: dict[str, str] = {}
    if isinstance(payload, str) and payload.strip():
        raw_by_path["$"] = payload.strip()
        _add_candidate("$", payload.strip())
    elif isinstance(payload, Mapping):
        # 1. Cấp 1 theo thứ tự ưu tiên chuẩn công nghiệp
        for k in _TOKEN_PRIORITY_KEYS:
            v = payload.get(k)
            if isinstance(v, str) and v.strip():
                p = f"${_format_segment_token(k)}"
                raw_by_path[p] = v.strip()
                _add_candidate(p, v.strip())

        # 2. Cấp 2 trong các gói bọc phổ biến (ABP $.result.accessToken, $.data.token, ...)
        for wrap in _TOKEN_ENVELOPE_WRAPPERS:
            sub = payload.get(wrap)
            if isinstance(sub, str) and sub.strip() and bool(_JWT_LIKE_RE.match(sub.strip())):
                p = f"${_format_segment_token(wrap)}"
                raw_by_path[p] = sub.strip()
                _add_candidate(p, sub.strip())
            elif isinstance(sub, Mapping):
                for k in _TOKEN_PRIORITY_KEYS:
                    v = sub.get(k)
                    if isinstance(v, str) and v.strip():
                        p = f"${_format_segment_token(wrap)}{_format_segment_token(k)}"
                        raw_by_path[p] = v.strip()
                        _add_candidate(p, v.strip())

        # 3. Quét đệ quy tìm trường có định dạng JWT hoặc tên kết thúc bằng token/key (tối đa tầng 4)
        def _scan_deep(obj: Any, prefix: str, depth: int) -> None:
            if depth > 4 or not isinstance(obj, Mapping):
                return
            for k_raw, v_raw in obj.items():
                ks = str(k_raw)
                cur_p = f"{prefix}{_format_segment_token(ks)}"
                if isinstance(v_raw, str) and v_raw.strip():
                    vs = v_raw.strip()
                    kl = ks.lower()
                    if bool(_JWT_LIKE_RE.match(vs)) or (
                        any(kl.endswith(sfx) for sfx in ("token", "jwt", "sessionid", "apikey", "api_key"))
                        and not kl.startswith("encrypted")
                    ):
                        raw_by_path.setdefault(cur_p, vs)
                        _add_candidate(cur_p, vs)
                elif isinstance(v_raw, Mapping):
                    _scan_deep(v_raw, cur_p, depth + 1)

        _scan_deep(payload, "$", 1)

    # 4. Ứng viên trên HTTP Response Headers
    for h_low in ("x-subject-token", "x-auth-token", "authorization", "x-access-token"):
        if h_low in hdr_map:
            orig_h, h_val = hdr_map[h_low]
            clean_hv = h_val[7:].strip() if h_val.lower().startswith("bearer ") else h_val
            if clean_hv:
                hp = f"header:{orig_h}"
                raw_by_path.setdefault(hp, clean_hv)
                _add_candidate(hp, clean_hv)

    spec = (extract_spec or "AUTO").strip()
    if not spec or spec.upper() in ("AUTO", "$AUTO"):
        if candidates:
            best_path = candidates[0]["path"]
            return best_path, raw_by_path[best_path], candidates
        raise ValueError(
            "Không tự động tìm thấy trường Token trong phản hồi đăng nhập. "
            "Hãy bấm 'Gọi thử & Xem JSON' để kiểm tra cấu trúc và điền JSONPath của trường chứa token."
        )

    if spec.lower().startswith("header:"):
        target_hdr = spec[7:].strip().lower()
        if target_hdr in hdr_map:
            orig_h, h_val = hdr_map[target_hdr]
            clean_hv = h_val[7:].strip() if h_val.lower().startswith("bearer ") else h_val
            if clean_hv:
                return f"header:{orig_h}", clean_hv, candidates
        raise ValueError(f"Không tìm thấy HTTP Response Header '{spec[7:].strip()}' chứa token.")

    extracted = extract_json_path(payload, spec)
    if isinstance(extracted, (str, int)) and str(extracted).strip():
        tok_str = str(extracted).strip()
        _add_candidate(spec, tok_str)
        return spec, tok_str, candidates

    hint = f" (gợi ý tìm thấy: {', '.join(c['path'] for c in candidates[:4])})" if candidates else ""
    raise ValueError(f"Không tìm thấy chuỗi Token hợp lệ tại đường dẫn '{spec}'{hint}.")


# ---------------------------------------------------------------------------
# Trích xuất cây trường JSON mẫu phục vụ Multi-Target & Rule Builder (Task 1016)
# ---------------------------------------------------------------------------


def _infer_sample_value_type(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "boolean"
    if isinstance(val, int):
        return "integer"
    if isinstance(val, (Decimal, float)):
        return "number"
    if isinstance(val, str):
        s = val.strip()
        if _ISO_DATE_RE.fullmatch(s):
            return "date"
        if _ISO_DATETIME_RE.fullmatch(s):
            return "datetime"
        return "string"
    if isinstance(val, Mapping):
        return "object"
    if isinstance(val, Sequence):
        return "array"
    return "string"


def _format_sample_preview(val: Any, max_len: int = 80) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        s = "true" if val else "false"
    elif isinstance(val, Decimal):
        s = format(val, "f")
    elif isinstance(val, (Mapping, list, tuple)):
        s = json.dumps(val, ensure_ascii=False, default=str)
    else:
        s = str(val)
    return s if len(s) <= max_len else f"{s[: max_len - 3]}..."


def _merge_sample_mappings(items: Sequence[Any], max_inspect: int = 5) -> dict[str, Any]:
    """Hợp nhất khóa từ tối đa ``max_inspect`` phần tử object đầu tiên để không bỏ sót trường tùy chọn."""
    merged: dict[str, Any] = {}
    for item in items[:max_inspect]:
        if not isinstance(item, Mapping):
            continue
        for k, v in item.items():
            ks = str(k)
            if ks not in merged or (merged[ks] is None and v is not None):
                merged[ks] = v
    return merged


def extract_sample_field_tree(
    raw_json: str | bytes | Mapping[str, Any] | Sequence[Any],
    *,
    max_depth: int = 8,
    max_nodes: int = 300,
) -> dict[str, Any]:
    """Trích xuất cây trường nguồn từ JSON mẫu cho Inbound Data API Studio.

    Trả về:
    - ``root_records_path``: ``"$"`` nếu gốc là object, ``"$[*]"`` nếu gốc là mảng object.
    - ``root_fields``: danh sách ``{"path", "value_type", "sample_preview"}`` cho trường gốc / object lồng nhau.
    - ``array_targets``: danh sách các mảng đối tượng con (vd ``$.lines[*]``) kèm danh sách trường con ``fields``.
    - ``all_paths``: danh sách phẳng mọi đường dẫn gốc + ``<array>[].<field>`` cho dropdown chọn nhanh.
    """
    if isinstance(max_depth, bool) or max_depth < 1:
        raise ValueError(f"max_depth phải >= 1 (nhận: {max_depth})")
    if isinstance(max_nodes, bool) or max_nodes < 1:
        raise ValueError(f"max_nodes phải >= 1 (nhận: {max_nodes})")

    if isinstance(raw_json, (str, bytes)):
        parsed = parse_json_safe(raw_json)
    else:
        parsed = raw_json

    if isinstance(parsed, Mapping):
        root_records_path = "$"
        root_obj: dict[str, Any] = {str(k): v for k, v in parsed.items()}
    elif isinstance(parsed, Sequence) and not isinstance(parsed, (str, bytes, bytearray)):
        if not parsed or not isinstance(parsed[0], Mapping):
            raise ValueError("Payload JSON mảng phải chứa ít nhất một đối tượng (dict).")
        if any(not isinstance(it, Mapping) for it in parsed[:50]):
            raise ValueError("Mọi phần tử trong mảng JSON mẫu phải là đối tượng (dict).")
        root_records_path = "$[*]"
        root_obj = _merge_sample_mappings(parsed)
    else:
        raise ValueError("Payload JSON mẫu phải là đối tượng (object) hoặc mảng đối tượng (array of objects).")

    root_fields: list[dict[str, str]] = []
    array_targets: list[dict[str, Any]] = []
    all_paths: list[str] = []
    seen_all_paths: set[str] = set()
    node_count = [0]
    truncated = [False]

    def _add_all_path(p: str) -> None:
        if p not in seen_all_paths:
            seen_all_paths.add(p)
            all_paths.append(p)

    def _walk_flat_fields(
        obj: Mapping[str, Any],
        prefix: str,
        depth: int,
        out_list: list[dict[str, str]],
        path_prefix_for_all: str | None = None,
    ) -> None:
        for raw_k, val in obj.items():
            if node_count[0] >= max_nodes:
                truncated[0] = True
                return
            key = str(raw_k)
            dot_path = f"{prefix}.{key}" if prefix else key
            if isinstance(val, Mapping):
                if not val or depth >= max_depth:
                    node_count[0] += 1
                    out_list.append(
                        {
                            "path": dot_path,
                            "value_type": "object",
                            "sample_preview": "{}" if not val else _format_sample_preview(val),
                        }
                    )
                    _add_all_path(f"{path_prefix_for_all}{dot_path}" if path_prefix_for_all else dot_path)
                else:
                    _walk_flat_fields(val, dot_path, depth + 1, out_list, path_prefix_for_all)
            elif isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray)):
                node_count[0] += 1
                out_list.append(
                    {
                        "path": dot_path,
                        "value_type": "array",
                        "sample_preview": _format_sample_preview(val),
                    }
                )
                _add_all_path(f"{path_prefix_for_all}{dot_path}" if path_prefix_for_all else dot_path)
            else:
                node_count[0] += 1
                out_list.append(
                    {
                        "path": dot_path,
                        "value_type": _infer_sample_value_type(val),
                        "sample_preview": _format_sample_preview(val),
                    }
                )
                _add_all_path(f"{path_prefix_for_all}{dot_path}" if path_prefix_for_all else dot_path)

    def _walk_root(obj: Mapping[str, Any], prefix: str, depth: int) -> None:
        for raw_k, val in obj.items():
            if node_count[0] >= max_nodes:
                truncated[0] = True
                return
            key = str(raw_k)
            dot_path = f"{prefix}.{key}" if prefix else key

            if isinstance(val, Mapping):
                if not val or depth >= max_depth:
                    node_count[0] += 1
                    root_fields.append(
                        {
                            "path": dot_path,
                            "value_type": "object",
                            "sample_preview": "{}" if not val else _format_sample_preview(val),
                        }
                    )
                    _add_all_path(dot_path)
                else:
                    _walk_root(val, dot_path, depth + 1)
            elif isinstance(val, Sequence) and not isinstance(val, (str, bytes, bytearray)):
                is_obj_array = len(val) > 0 and isinstance(val[0], Mapping) and all(
                    isinstance(it, Mapping) for it in val[:50]
                )
                if is_obj_array and depth < max_depth:
                    node_count[0] += 1
                    child_obj = _merge_sample_mappings(val)
                    child_fields: list[dict[str, str]] = []
                    _walk_flat_fields(
                        child_obj,
                        "",
                        depth + 1,
                        child_fields,
                        path_prefix_for_all=f"{dot_path}[].",
                    )
                    array_targets.append(
                        {
                            "records_path": f"$.{dot_path}[*]",
                            "field_name": dot_path,
                            "fields": child_fields,
                        }
                    )
                else:
                    node_count[0] += 1
                    root_fields.append(
                        {
                            "path": dot_path,
                            "value_type": "array",
                            "sample_preview": _format_sample_preview(val),
                        }
                    )
                    _add_all_path(dot_path)
            else:
                node_count[0] += 1
                root_fields.append(
                    {
                        "path": dot_path,
                        "value_type": _infer_sample_value_type(val),
                        "sample_preview": _format_sample_preview(val),
                    }
                )
                _add_all_path(dot_path)

    _walk_root(root_obj, "", 1)
    return {
        "root_records_path": root_records_path,
        "root_fields": root_fields,
        "array_targets": array_targets,
        "all_paths": all_paths,
        "truncated": truncated[0],
    }
