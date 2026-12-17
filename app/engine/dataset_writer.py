"""Engine đọc file bảng biểu, chuẩn hóa kiểu Polars/Decimal và ghi nguyên tử đa chế độ & đa bảng vào RECON_DS_<CODE>."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

import polars as pl
from sqlalchemy import Connection, Engine, text

from app.core.time import to_iso, utc_now_naive
from app.db.dialect import adapt_dataset_bind_value, resolve_conn_dialect_name
from app.engine.dataset_ddl import _inspect_physical_table_columns, ensure_dataset_lifecycle_columns
from app.engine.normalize import EXCEL_DATE_EPOCH, _apply_norm_ops, _to_python_strftime
from app.engine.reader import list_sheets, read_sheet
from app.engine.sql_dialect import quote_identifier
from app.schemas.dataset import (
    DEFAULT_NUMBER_PRECISION,
    DEFAULT_NUMBER_SCALE,
    DEFAULT_STRING_MAX_LENGTH,
    DatasetColSpec,
    DatasetDataType,
    DatasetDataTypeInput,
    DedupPolicy,
    DedupPolicyInput,
    IngestPreviewResult,
    IngestRowError,
    IngestWriteSummary,
    WriteMode,
    WriteModeInput,
    validate_dataset_col_name,
    validate_dataset_table_name,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.template_config import FileSpec

_ERR_INVALID_SCHEMA = "DATASET_INVALID_SCHEMA"
_ERR_WRITE_CONFLICT = "DATASET_WRITE_CONFLICT"
_ALLOWED_TABULAR_EXTENSIONS = frozenset({".csv", ".xlsx"})
_ORACLE_IN_CHUNK_LIMIT = 500
_LIFECYCLE_COL_SET = frozenset({"__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION"})
_VALID_ROW_ACTIONS = frozenset({"INSERT", "UPDATE", "UPSERT", "DELETE"})
_VALID_DELETE_POLICIES = frozenset({"SOFT_DELETE", "HARD_DELETE"})
_FALLBACK_DATETIME_FORMATS = (
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y",
)


@dataclass(frozen=True)
class MultiTargetWriteSpec:
    """Đặc tả một bước ghi bảng Dataset trong giao dịch nguyên tử đa bảng Cha–Con."""

    step_order: int
    target_name: str
    table_name: str
    columns: Sequence[DatasetColSpec]
    df: pl.DataFrame
    batch_id: int
    write_mode: WriteMode | str
    business_keys: Sequence[str] = ()
    parent_keys: Sequence[str] = ()
    parent_key_tuples: Sequence[tuple[Any, ...]] = ()
    parent_delete_only_tuples: Sequence[tuple[Any, ...]] = ()
    row_actions: Sequence[str] | None = None
    event_versions: Sequence[str | None] | None = None
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"] = "SOFT_DELETE"
    dedup_policy: DedupPolicy | str = DedupPolicy.LAST_WINS


@dataclass
class _StepKeyOutcomes:
    """Trạng thái khóa nghiệp vụ kết xuất từ 1 bước ghi phục vụ điều phối bước con (Cha–Con)."""

    skipped_stale_keys: set[tuple[Any, ...]] = field(default_factory=set)
    deleted_keys: dict[tuple[Any, ...], tuple[Any, ...]] = field(default_factory=dict)
    applied_keys: set[tuple[Any, ...]] = field(default_factory=set)

    def mark_applied(self, canon_key: tuple[Any, ...]) -> None:
        self.applied_keys.add(canon_key)
        self.deleted_keys.pop(canon_key, None)
        self.skipped_stale_keys.discard(canon_key)

    def mark_deleted(self, canon_key: tuple[Any, ...], raw_key: tuple[Any, ...]) -> None:
        self.deleted_keys[canon_key] = raw_key
        self.applied_keys.discard(canon_key)
        self.skipped_stale_keys.discard(canon_key)

    def mark_skipped_stale(self, canon_key: tuple[Any, ...]) -> None:
        if canon_key not in self.applied_keys and canon_key not in self.deleted_keys:
            self.skipped_stale_keys.add(canon_key)


@dataclass
class MultiTargetWriteResult:
    """Kết quả tổng hợp sau khi thực thi ghi nguyên tử đa bảng Cha–Con."""

    per_target: list[tuple[str, IngestWriteSummary]]
    total_received: int
    total_inserted: int
    total_updated: int
    total_deleted: int
    total_skipped_stale: int


def _normalize_event_version(val: Any) -> str | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, str):
        s = val.strip()
        return s if s else None
    s = str(val).strip()
    return s if s else None


def _try_parse_decimal_version(raw: Any, norm_s: str) -> Decimal | None:
    if isinstance(raw, bool):
        return None
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(norm_s)
    except (InvalidOperation, ValueError):
        return None
    return dec if dec.is_finite() else None


def _try_parse_iso_datetime_version(raw: Any, norm_s: str) -> datetime | None:
    dt: datetime | None = None
    if isinstance(raw, datetime):
        dt = raw
    elif "-" in norm_s or "T" in norm_s or ":" in norm_s:
        iso_s = norm_s[:-1] + "+00:00" if norm_s.endswith(("Z", "z")) else norm_s
        try:
            dt = datetime.fromisoformat(iso_s)
        except ValueError:
            return None
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def compare_event_version(incoming: Any, existing: Any) -> int:
    """So sánh phiên bản sự kiện để chống ghi đè ngược (out-of-order): -1 nếu cũ (stale), 0 nếu bằng, 1 nếu mới hơn.

    - Nếu incoming hoặc existing rỗng/None -> trả về 1 (cho phép ghi).
    - Ưu tiên so sánh số bằng Decimal (ví dụ "10" > "2").
    - Tiếp theo thử phân tích ngày giờ ISO-8601 (chuẩn hóa UTC naive).
    - Cuối cùng so sánh chuỗi chuẩn hóa.
    """
    inc_s = _normalize_event_version(incoming)
    ex_s = _normalize_event_version(existing)
    if inc_s is None or ex_s is None:
        return 1

    d_inc = _try_parse_decimal_version(incoming, inc_s)
    d_ex = _try_parse_decimal_version(existing, ex_s)
    if d_inc is not None and d_ex is not None:
        if d_inc < d_ex:
            return -1
        if d_inc > d_ex:
            return 1
        return 0

    dt_inc = _try_parse_iso_datetime_version(incoming, inc_s)
    dt_ex = _try_parse_iso_datetime_version(existing, ex_s)
    if dt_inc is not None and dt_ex is not None:
        if dt_inc < dt_ex:
            return -1
        if dt_inc > dt_ex:
            return 1
        return 0

    if inc_s < ex_s:
        return -1
    if inc_s > ex_s:
        return 1
    return 0


@contextmanager
def _atomic_tx(conn_or_engine: Engine | Connection) -> Iterator[Connection]:
    """Đảm bảo toàn bộ thao tác ghi/xóa chạy trong 1 giao dịch nguyên tử (hoặc SAVEPOINT nếu đã có tx)."""
    if isinstance(conn_or_engine, Engine):
        with conn_or_engine.begin() as conn:
            yield conn
    elif conn_or_engine.in_transaction():
        with conn_or_engine.begin_nested():
            yield conn_or_engine
    else:
        with conn_or_engine.begin():
            yield conn_or_engine


def _safe_table_name(table_name: str) -> str:
    return validate_dataset_table_name(table_name)


def _safe_col_specs(columns: Sequence[DatasetColSpec]) -> list[DatasetColSpec]:
    if not columns:
        raise ServiceError(_ERR_INVALID_SCHEMA, "Danh sách cột Dataset không được để trống.")
    seen: set[str] = set()
    out: list[DatasetColSpec] = []
    for col in columns:
        try:
            validate_dataset_col_name(col.col_name)
        except ValueError as exc:
            raise ServiceError(_ERR_INVALID_SCHEMA, str(exc)) from exc
        if col.col_name in seen:
            raise ServiceError(_ERR_INVALID_SCHEMA, f"Trùng tên cột '{col.col_name}'.")
        seen.add(col.col_name)
        out.append(col)
    return out


def read_raw_tabular_file(
    path: Path | str,
    *,
    sheet_name: str | None = None,
    header_row: int = 1,
    data_start_row: int | None = None,
    skip_footer_rows: int = 0,
) -> tuple[pl.DataFrame, list[str]]:
    """Đọc file .csv hoặc .xlsx dạng chuỗi trước (string-first) kèm __row_no qua reader.py."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext not in _ALLOWED_TABULAR_EXTENSIONS:
        raise ServiceError(
            ErrorCode.FILE_TYPE_NOT_ALLOWED,
            f"Định dạng file '{ext or p.name}' không được hỗ trợ (chỉ chấp nhận .xlsx hoặc .csv).",
        )
    if not p.is_file():
        raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy file dữ liệu: {p.name}")

    if ext == ".csv":
        target_sheet = "Sheet1"
    elif sheet_name and sheet_name.strip():
        target_sheet = sheet_name.strip()
    else:
        sheets = list_sheets(p)
        if not sheets:
            raise ServiceError(ErrorCode.SHEET_NOT_FOUND, "File Excel không có sheet nào.")
        target_sheet = sheets[0]

    eff_start = data_start_row if data_start_row is not None else header_row + 1
    spec = FileSpec(
        sheet=target_sheet,
        header_row=header_row,
        data_start_row=eff_start,
        skip_footer_rows=skip_footer_rows,
    )
    return read_sheet(p, spec)


def _match_source_columns(
    df_cols: Sequence[str],
    columns: Sequence[DatasetColSpec],
) -> dict[str, str | None]:
    """Ánh xạ mỗi cột Dataset sang tên cột trong DataFrame nguồn (ưu tiên source_header -> col_name -> label)."""
    exact_lookup = {c: c for c in df_cols if c != "__row_no"}
    upper_lookup = {c.strip().upper(): c for c in df_cols if c != "__row_no"}

    mapping: dict[str, str | None] = {}
    for col in columns:
        candidates = [c for c in (col.source_header, col.col_name, col.label) if c]
        matched: str | None = None
        for cand in candidates:
            if cand in exact_lookup:
                matched = exact_lookup[cand]
                break
            up = cand.strip().upper()
            if up in upper_lookup:
                matched = upper_lookup[up]
                break
        mapping[col.col_name] = matched
    return mapping


def _parse_date_or_datetime(
    raw_val: Any,
    col: DatasetColSpec,
) -> tuple[date | datetime | None, str | None, str | None]:
    is_date = col.data_type == DatasetDataType.DATE
    if isinstance(raw_val, datetime):
        return (raw_val.date() if is_date else raw_val), None, None
    if isinstance(raw_val, date):
        return (raw_val if is_date else datetime(raw_val.year, raw_val.month, raw_val.day)), None, None

    str_val = str(raw_val).strip()
    if col.norm_rules:
        str_val = _apply_norm_ops(str_val, col.norm_rules)
    if not str_val:
        if col.is_required or col.is_business_key:
            return None, "MISSING_REQUIRED", f"Thiếu giá trị bắt buộc ở cột '{col.col_name}'."
        return None, None, None

    # 1. Thử format_hint nếu có
    if col.format_hint:
        py_fmt = _to_python_strftime(col.format_hint)
        try:
            dt = datetime.strptime(str_val, py_fmt)
            return (dt.date() if is_date else dt), None, None
        except ValueError:
            pass

    # 2. Thử ISO-8601 (chỉ khi có dấu phân cách '-' hoặc 'T')
    if "-" in str_val or "T" in str_val:
        iso_norm = str_val[:-1] + "+00:00" if str_val.endswith(("Z", "z")) else str_val
        try:
            dt = datetime.fromisoformat(iso_norm)
            if dt.tzinfo is not None:
                dt = dt.replace(tzinfo=None)
            return (dt.date() if is_date else dt), None, None
        except ValueError:
            pass

    # 3. Thử các định dạng phổ biến ngày Việt Nam & ISO
    for fb_fmt in _FALLBACK_DATETIME_FORMATS:
        try:
            dt = datetime.strptime(str_val, fb_fmt)
            return (dt.date() if is_date else dt), None, None
        except ValueError:
            continue

    # 4. Thử Excel serial date (hợp lệ trong khoảng 1..100000 ~ năm 1900..2173)
    try:
        serial_num = float(str_val)
        if 1.0 <= serial_num <= 100000.0:
            dt = EXCEL_DATE_EPOCH + timedelta(days=serial_num)
            return (dt.date() if is_date else dt), None, None
    except (ValueError, OverflowError):
        pass

    return None, "PARSE_DATE", f"Giá trị '{str_val}' ở cột '{col.col_name}' không đúng định dạng ngày/giờ."


def _normalize_dataset_cell(
    raw_val: Any,
    col: DatasetColSpec,
    *,
    thousand_sep: str = ",",
    decimal_sep: str = ".",
) -> tuple[Any, str | None, str | None]:
    """Chuẩn hóa 1 giá trị ô theo DatasetColSpec; trả về (giá trị chuẩn, error_code, message)."""
    if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
        if col.is_required or col.is_business_key:
            return None, "MISSING_REQUIRED", f"Thiếu giá trị bắt buộc ở cột '{col.col_name}'."
        return None, None, None

    if col.data_type == DatasetDataType.STRING:
        str_val = str(raw_val).strip()
        if col.norm_rules:
            str_val = _apply_norm_ops(str_val, col.norm_rules)
        if not str_val:
            if col.is_required or col.is_business_key:
                return None, "MISSING_REQUIRED", f"Thiếu giá trị bắt buộc ở cột '{col.col_name}'."
            return None, None, None
        max_len = col.max_length if col.max_length is not None else DEFAULT_STRING_MAX_LENGTH
        if len(str_val) > max_len:
            return (
                None,
                "STRING_TOO_LONG",
                f"Giá trị cột '{col.col_name}' vượt quá độ dài tối đa {max_len} ký tự.",
            )
        return str_val, None, None

    if col.data_type == DatasetDataType.NUMBER:
        if isinstance(raw_val, bool):
            return None, "PARSE_NUMBER", f"Giá trị '{raw_val}' ở cột '{col.col_name}' không phải kiểu số hợp lệ."

        try:
            if isinstance(raw_val, Decimal):
                num = raw_val
            elif isinstance(raw_val, int):
                num = Decimal(raw_val)
            else:
                str_val = str(raw_val).strip()
                if col.norm_rules:
                    str_val = _apply_norm_ops(str_val, col.norm_rules)
                if not str_val:
                    if col.is_required or col.is_business_key:
                        return None, "MISSING_REQUIRED", f"Thiếu giá trị bắt buộc ở cột '{col.col_name}'."
                    return None, None, None
                clean_str = str_val.replace(thousand_sep, "").replace(decimal_sep, ".").strip()
                num = Decimal(clean_str)

            if not num.is_finite():
                return None, "PARSE_NUMBER", f"Giá trị số không hữu hạn ở cột '{col.col_name}'."

            if not isinstance(raw_val, Decimal):
                for op in col.norm_rules:
                    if isinstance(op, dict) and "multiply" in op:
                        num = num * Decimal(str(op["multiply"]))
        except (InvalidOperation, ValueError):
            return None, "PARSE_NUMBER", f"Giá trị '{raw_val}' ở cột '{col.col_name}' không phải kiểu số hợp lệ."

        prec = col.precision if col.precision is not None else DEFAULT_NUMBER_PRECISION
        scale = col.scale if col.scale is not None else DEFAULT_NUMBER_SCALE
        norm_num = num.normalize()
        if norm_num != 0:
            _, digits, exp = norm_num.as_tuple()
            exp_int = int(exp)
            int_digits = max(0, len(digits) + exp_int)
            if int_digits > (prec - scale):
                return (
                    None,
                    "NUMBER_OVERFLOW",
                    f"Giá trị '{raw_val}' ở cột '{col.col_name}' vượt quá giới hạn NUMBER({prec},{scale}).",
                )
            if -exp_int > scale:
                quant = Decimal(10) ** (-scale)
                num = num.quantize(quant, rounding=ROUND_HALF_UP)

        return num, None, None

    if col.data_type in (DatasetDataType.DATE, DatasetDataType.DATETIME):
        return _parse_date_or_datetime(raw_val, col)

    return str(raw_val), None, None


def _build_polars_schema(columns: Sequence[DatasetColSpec]) -> dict[str, Any]:
    schema: dict[str, Any] = {"__row_no": pl.Int64}
    for col in columns:
        if col.data_type == DatasetDataType.STRING:
            schema[col.col_name] = pl.Utf8
        elif col.data_type == DatasetDataType.NUMBER:
            prec = col.precision if col.precision is not None else DEFAULT_NUMBER_PRECISION
            sc = col.scale if col.scale is not None else DEFAULT_NUMBER_SCALE
            schema[col.col_name] = pl.Decimal(prec, sc)
        elif col.data_type == DatasetDataType.DATE:
            schema[col.col_name] = pl.Date
        elif col.data_type == DatasetDataType.DATETIME:
            schema[col.col_name] = pl.Datetime
    return schema


def validate_and_prepare_dataset_df(
    raw_df: pl.DataFrame,
    columns: Sequence[DatasetColSpec],
    *,
    thousand_sep: str = ",",
    decimal_sep: str = ".",
    max_error_samples: int = 50,
) -> tuple[pl.DataFrame, list[IngestRowError], int, list[str]]:
    """Chuẩn hóa & kiểm kiểu DataFrame theo danh sách cột Dataset.

    Trả về: (valid_df có kiểu Polars Decimal/Date/Datetime/Utf8, danh sách lỗi mẫu, số dòng lỗi, danh sách cột bắt buộc bị thiếu header).
    """
    safe_cols = _safe_col_specs(columns)
    source_map = _match_source_columns(raw_df.columns, safe_cols)
    missing_req_cols = [
        col.col_name
        for col in safe_cols
        if (col.is_required or col.is_business_key) and source_map.get(col.col_name) is None
    ]

    errors: list[IngestRowError] = []
    if raw_df.is_empty() and missing_req_cols:
        for mcol in missing_req_cols:
            if len(errors) < max_error_samples:
                errors.append(
                    IngestRowError(
                        row_no=1,
                        col_name=mcol,
                        error_code="MISSING_COLUMN",
                        message=f"File tải lên thiếu cột bắt buộc '{mcol}'.",
                        raw_value=None,
                    )
                )

    has_row_no = "__row_no" in raw_df.columns
    valid_records: list[dict[str, Any]] = []
    rejected_rows = 0

    for idx, row in enumerate(raw_df.iter_rows(named=True), start=1):
        row_no = int(row["__row_no"]) if has_row_no and row.get("__row_no") is not None else idx
        row_ok = True
        prepared_row: dict[str, Any] = {"__row_no": row_no}

        for col in safe_cols:
            src_col = source_map.get(col.col_name)
            raw_val = row.get(src_col) if src_col is not None else None
            val, err_code, err_msg = _normalize_dataset_cell(
                raw_val,
                col,
                thousand_sep=thousand_sep,
                decimal_sep=decimal_sep,
            )
            if err_code is not None:
                row_ok = False
                if len(errors) < max_error_samples:
                    errors.append(
                        IngestRowError(
                            row_no=row_no,
                            col_name=col.col_name,
                            error_code=err_code,
                            message=err_msg or err_code,
                            raw_value=str(raw_val) if raw_val is not None else None,
                        )
                    )
            else:
                prepared_row[col.col_name] = val

        if row_ok:
            valid_records.append(prepared_row)
        else:
            rejected_rows += 1

    pl_schema = _build_polars_schema(safe_cols)
    valid_df = pl.DataFrame(valid_records, schema=pl_schema)
    return valid_df, errors, rejected_rows, missing_req_cols


def preview_dataset_file(
    path: Path | str,
    columns: Sequence[DatasetColSpec],
    *,
    sheet_name: str | None = None,
    header_row: int = 1,
    data_start_row: int | None = None,
    skip_footer_rows: int = 0,
    thousand_sep: str = ",",
    decimal_sep: str = ".",
    preview_limit: int = 50,
    max_error_samples: int = 50,
) -> IngestPreviewResult:
    """Đọc file .csv/.xlsx, kiểm tra kiểu dữ liệu/cột bắt buộc và trả về xem trước 50 dòng hợp lệ đầu tiên."""
    raw_df, warnings = read_raw_tabular_file(
        path,
        sheet_name=sheet_name,
        header_row=header_row,
        data_start_row=data_start_row,
        skip_footer_rows=skip_footer_rows,
    )
    source_headers = [c for c in raw_df.columns if c != "__row_no"]
    valid_df, errors, rejected_rows, missing_req_cols = validate_and_prepare_dataset_df(
        raw_df,
        columns,
        thousand_sep=thousand_sep,
        decimal_sep=decimal_sep,
        max_error_samples=max_error_samples,
    )
    cap = max(0, int(preview_limit))
    preview_rows = valid_df.head(cap).to_dicts() if cap > 0 and not valid_df.is_empty() else []
    return IngestPreviewResult(
        columns=[c.col_name for c in columns],
        source_headers=source_headers,
        missing_required_columns=missing_req_cols,
        total_rows=raw_df.height,
        valid_rows=valid_df.height,
        rejected_rows=rejected_rows,
        preview_rows=preview_rows,
        errors=errors,
        warnings=warnings,
    )


def _canonical_key_value(val: Any, data_type: DatasetDataTypeInput) -> Any:
    """Đưa giá trị khóa nghiệp vụ về dạng bất biến để so khớp chính xác giữa Python và SQLite/Oracle."""
    if val is None:
        return None
    if data_type == DatasetDataType.NUMBER:
        dec = val if isinstance(val, Decimal) else Decimal(str(val))
        return Decimal(0) if dec == 0 else dec.normalize()
    if data_type == DatasetDataType.DATE:
        if isinstance(val, datetime):
            return val.date().isoformat()
        if isinstance(val, date):
            return val.isoformat()
        return str(val)[:10]
    if data_type == DatasetDataType.DATETIME:
        if isinstance(val, datetime):
            return val.strftime("%Y-%m-%d %H:%M:%S.%f") if val.microsecond else val.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(val, date):
            return f"{val.isoformat()} 00:00:00"
        s = str(val).strip().replace("T", " ")
        if "." in s:
            base, frac = s.split(".", 1)
            frac_digits = frac[:6].ljust(6, "0")
            return f"{base[:19]}.{frac_digits}" if int(frac_digits) != 0 else base[:19]
        return s[:19]
    return str(val)


def canonical_key_tuple(row: Mapping[str, Any], key_specs: Sequence[DatasetColSpec]) -> tuple[Any, ...]:
    """Chuẩn hóa bộ khóa từ bản ghi để so khớp chính xác với khóa trả về bởi fetch_existing_key_states."""
    return tuple(_canonical_key_value(row.get(spec.col_name), spec.data_type) for spec in key_specs)


def normalize_canonical_key_tuple(row: Mapping[str, Any], key_specs: Sequence[DatasetColSpec]) -> tuple[Any, ...]:
    """Chuẩn hóa giá trị ô theo kiểu cột vật lý (trim chuỗi, parse ngày DD/MM/YYYY, Decimal) trước khi tạo khóa chuẩn."""
    parts: list[Any] = []
    for spec in key_specs:
        raw_val = row.get(spec.col_name)
        norm_val, err_code, _ = _normalize_dataset_cell(raw_val, spec)
        eff_val = norm_val if err_code is None else raw_val
        parts.append(_canonical_key_value(eff_val, spec.data_type))
    return tuple(parts)


_canonical_key_tuple = canonical_key_tuple


def _is_empty_key_value(val: Any) -> bool:
    return val is None or (isinstance(val, str) and not val.strip())


def _normalize_delete_policy(policy: str) -> Literal["SOFT_DELETE", "HARD_DELETE"]:
    norm = str(policy or "SOFT_DELETE").strip().upper()
    if norm == "SOFT_DELETE":
        return "SOFT_DELETE"
    if norm == "HARD_DELETE":
        return "HARD_DELETE"
    raise ValueError(f"Chính sách xóa '{policy}' không hợp lệ (chỉ hỗ trợ SOFT_DELETE hoặc HARD_DELETE).")


def _resolve_key_specs(
    keys: Sequence[str],
    col_map: dict[str, DatasetColSpec],
    *,
    label: str,
    table_name: str,
) -> list[DatasetColSpec]:
    resolved: list[DatasetColSpec] = []
    seen: set[str] = set()
    for k in keys:
        kn = str(k).strip()
        if not kn:
            continue
        if kn not in col_map:
            raise ValueError(f"Cột {label} '{kn}' không tồn tại trong cấu trúc cột của bảng '{table_name}'.")
        if kn not in seen:
            seen.add(kn)
            resolved.append(col_map[kn])
    if not resolved:
        raise ValueError(
            f"Bắt buộc khai báo {label} không rỗng cho bảng '{table_name}' (từ chối UPDATE/DELETE không điều kiện khóa)."
        )
    return resolved


def _table_has_lifecycle_columns(conn: Connection, safe_table: str, dialect: str) -> bool:
    existing_cols = _inspect_physical_table_columns(conn, safe_table, dialect)
    return _LIFECYCLE_COL_SET <= existing_cols


def _build_key_in_clause(
    key_specs: Sequence[DatasetColSpec],
    key_tuples: Sequence[tuple[Any, ...]],
    dialect: str,
    *,
    param_prefix: str = "p",
) -> tuple[str, dict[str, Any]]:
    """Sinh biểu thức SQL IN tương thích SQLite & Oracle (hỗ trợ khóa đơn và khóa tổ hợp)."""
    quoted_keys = [quote_identifier(k.col_name, dialect) for k in key_specs]
    binds: dict[str, Any] = {}

    if len(key_specs) == 1:
        kspec = key_specs[0]
        placeholders: list[str] = []
        for r_idx, kt in enumerate(key_tuples):
            pname = f"{param_prefix}{r_idx}"
            placeholders.append(f":{pname}")
            binds[pname] = adapt_dataset_bind_value(kt[0], str(kspec.data_type), dialect)
        return f"{quoted_keys[0]} IN ({', '.join(placeholders)})", binds

    tuple_cols_sql = ", ".join(quoted_keys)
    tuple_groups: list[str] = []
    for r_idx, kt in enumerate(key_tuples):
        inner: list[str] = []
        for k_idx, kspec in enumerate(key_specs):
            pname = f"{param_prefix}{r_idx}_{k_idx}"
            inner.append(f":{pname}")
            binds[pname] = adapt_dataset_bind_value(kt[k_idx], str(kspec.data_type), dialect)
        tuple_groups.append(f"({', '.join(inner)})")
    return f"({tuple_cols_sql}) IN ({', '.join(tuple_groups)})", binds


def _insert_rows_chunked(
    conn: Connection,
    quoted_table: str,
    safe_cols: Sequence[DatasetColSpec],
    rows: Sequence[dict[str, Any]],
    *,
    batch_id: int,
    ingested_at_bind: Any,
    dialect: str,
    chunk_size: int,
    include_lifecycle: bool = False,
    col_write_on: Mapping[str, str] | None = None,
) -> int:
    if not rows:
        return 0

    insert_cols = [
        c
        for c in safe_cols
        if col_write_on is None
        or str(col_write_on.get(c.col_name, "ALWAYS")).upper() not in ("UPDATE_ONLY", "IGNORE")
    ]

    sys_cols = [
        quote_identifier("__BATCH_ID", dialect),
        quote_identifier("__ROW_NO", dialect),
        quote_identifier("__INGESTED_AT", dialect),
        quote_identifier("__UPDATED_AT", dialect),
    ]
    bind_placeholders = [":sb_id", ":sr_no", ":si_at", ":su_at"]
    if include_lifecycle:
        sys_cols.extend(
            [
                quote_identifier("__IS_DELETED", dialect),
                quote_identifier("__DELETED_AT", dialect),
                quote_identifier("__EVENT_VERSION", dialect),
            ]
        )
        bind_placeholders.extend([":si_del", ":sd_at", ":sev"])

    biz_cols = [quote_identifier(c.col_name, dialect) for c in insert_cols]
    all_cols_sql = ", ".join(sys_cols + biz_cols)
    vals_sql = ", ".join(bind_placeholders + [f":b{i}" for i in range(len(insert_cols))])
    insert_stmt = text(f"INSERT INTO {quoted_table} ({all_cols_sql}) VALUES ({vals_sql})")

    inserted = 0
    for offset in range(0, len(rows), chunk_size):
        chunk = rows[offset : offset + chunk_size]
        payload: list[dict[str, Any]] = []
        for r in chunk:
            params: dict[str, Any] = {
                "sb_id": int(batch_id),
                "sr_no": int(r.get("__row_no", 1)),
                "si_at": ingested_at_bind,
                "su_at": None,
            }
            if include_lifecycle:
                params["si_del"] = "N"
                params["sd_at"] = None
                params["sev"] = _normalize_event_version(r.get("__event_version"))
            for idx, col in enumerate(insert_cols):
                params[f"b{idx}"] = adapt_dataset_bind_value(r.get(col.col_name), str(col.data_type), dialect)
            payload.append(params)
        conn.execute(insert_stmt, payload)
        inserted += len(chunk)
    return inserted


def _merge_existing_state_entry(
    existing: dict[tuple[Any, ...], tuple[str | None, str]],
    canon: tuple[Any, ...],
    row_ev: str | None,
    row_del: str,
) -> None:
    if canon not in existing:
        existing[canon] = (row_ev, row_del)
        return
    prev_ev, prev_del = existing[canon]
    # Giữ phiên bản mới nhất nếu bảng có nhiều dòng cùng khóa; ưu tiên trạng thái đang hoạt động ('N').
    if row_ev is not None and (prev_ev is None or compare_event_version(row_ev, prev_ev) > 0):
        best_ev: str | None = row_ev
    else:
        best_ev = prev_ev
    best_del = "N" if (prev_del == "N" or row_del == "N") else "Y"
    existing[canon] = (best_ev, best_del)


def _fetch_existing_state_for_tuples(
    conn: Connection,
    quoted_table: str,
    key_specs: Sequence[DatasetColSpec],
    raw_tuples: Sequence[tuple[Any, ...]],
    dialect: str,
    *,
    include_lifecycle: bool = False,
    active_only: bool = False,
) -> dict[tuple[Any, ...], tuple[str | None, str]]:
    """Truy vấn 1 lần cho cả chunk (<= 500 khóa) lấy khóa đã tồn tại kèm (__EVENT_VERSION, __IS_DELETED)."""
    if not raw_tuples or not key_specs:
        return {}

    quoted_keys = [quote_identifier(k.col_name, dialect) for k in key_specs]
    select_cols = list(quoted_keys)
    if include_lifecycle:
        select_cols.append(quote_identifier("__EVENT_VERSION", dialect))
        select_cols.append(quote_identifier("__IS_DELETED", dialect))
    select_cols_sql = ", ".join(select_cols)

    cond_sql, binds = _build_key_in_clause(key_specs, raw_tuples, dialect)
    if include_lifecycle and active_only:
        q_del = quote_identifier("__IS_DELETED", dialect)
        cond_sql = f"({cond_sql}) AND ({q_del} IS NULL OR {q_del} <> 'Y')"

    query = text(f"SELECT {select_cols_sql} FROM {quoted_table} WHERE {cond_sql}")
    db_rows = conn.execute(query, binds).fetchall()

    n_keys = len(key_specs)
    existing: dict[tuple[Any, ...], tuple[str | None, str]] = {}
    for db_r in db_rows:
        canon = tuple(_canonical_key_value(db_r[idx], kspec.data_type) for idx, kspec in enumerate(key_specs))
        row_ev = _normalize_event_version(db_r[n_keys]) if include_lifecycle else None
        raw_del = str(db_r[n_keys + 1] or "N").strip().upper() if include_lifecycle else "N"
        row_del = "Y" if raw_del == "Y" else "N"
        _merge_existing_state_entry(existing, canon, row_ev, row_del)
    return existing


def _fetch_existing_state_for_chunk(
    conn: Connection,
    quoted_table: str,
    key_specs: Sequence[DatasetColSpec],
    chunk_rows: Sequence[dict[str, Any]],
    dialect: str,
    *,
    include_lifecycle: bool = False,
    active_only: bool = False,
) -> dict[tuple[Any, ...], tuple[str | None, str]]:
    """Truy vấn 1 lần cho cả chunk (<= 500 khóa) lấy khóa đã tồn tại kèm (__EVENT_VERSION, __IS_DELETED)."""
    if not chunk_rows:
        return {}
    raw_tuples = [tuple(row.get(k.col_name) for k in key_specs) for row in chunk_rows]
    return _fetch_existing_state_for_tuples(
        conn,
        quoted_table,
        key_specs,
        raw_tuples,
        dialect,
        include_lifecycle=include_lifecycle,
        active_only=active_only,
    )


def _normalize_unique_key_tuples(
    key_specs: Sequence[DatasetColSpec],
    key_tuples: Sequence[tuple[Any, ...]],
) -> list[tuple[Any, ...]]:
    """Chuẩn hóa và khử trùng các bộ khóa đầu vào theo `key_specs` (bỏ qua bộ khóa rỗng/sai kiểu)."""
    n_keys = len(key_specs)
    seen_canon: set[tuple[Any, ...]] = set()
    norm_tuples: list[tuple[Any, ...]] = []
    for raw_t in key_tuples:
        if len(raw_t) != n_keys:
            continue
        norm_vals: list[Any] = []
        valid = True
        for idx, kspec in enumerate(key_specs):
            rv = raw_t[idx]
            if _is_empty_key_value(rv):
                valid = False
                break
            val, err_code, _ = _normalize_dataset_cell(rv, kspec)
            if err_code is not None or _is_empty_key_value(val):
                valid = False
                break
            norm_vals.append(val)
        if not valid:
            continue
        canon = tuple(_canonical_key_value(norm_vals[i], key_specs[i].data_type) for i in range(n_keys))
        if canon not in seen_canon:
            seen_canon.add(canon)
            norm_tuples.append(tuple(norm_vals))
    return norm_tuples


def fetch_existing_key_states(
    conn: Connection,
    table_name: str,
    key_specs: Sequence[DatasetColSpec],
    key_tuples: Sequence[tuple[Any, ...]],
    *,
    active_only: bool = False,
    chunk_size: int = _ORACLE_IN_CHUNK_LIMIT,
) -> dict[tuple[Any, ...], tuple[str | None, str]]:
    """Truy vấn lô (<= 500 khóa/truy vấn, 0 N+1) trạng thái hiện hữu theo khóa trên bảng RECON_DS_*.

    Trả về ánh xạ ``canonical_key_tuple -> (max_event_version, is_deleted)`` với ``is_deleted`` là ``'N'`` hoặc ``'Y'``.
    Tự động chuẩn hóa kiểu giá trị khóa theo ``key_specs`` (an toàn trên SQLite & Oracle) và bỏ qua bộ khóa sai kiểu/rỗng.
    """
    safe_table = _safe_table_name(table_name)
    if not key_specs or not key_tuples:
        return {}
    for kspec in key_specs:
        validate_dataset_col_name(kspec.col_name)

    norm_tuples = _normalize_unique_key_tuples(key_specs, key_tuples)
    if not norm_tuples:
        return {}

    dialect = resolve_conn_dialect_name(conn)
    quoted_table = quote_identifier(safe_table, dialect)
    include_lifecycle = _table_has_lifecycle_columns(conn, safe_table, dialect)
    eff_chunk = min(max(1, int(chunk_size)), _ORACLE_IN_CHUNK_LIMIT)

    existing: dict[tuple[Any, ...], tuple[str | None, str]] = {}
    for offset in range(0, len(norm_tuples), eff_chunk):
        chunk_tuples = norm_tuples[offset : offset + eff_chunk]
        chunk_res = _fetch_existing_state_for_tuples(
            conn,
            quoted_table,
            key_specs,
            chunk_tuples,
            dialect,
            include_lifecycle=include_lifecycle,
            active_only=active_only,
        )
        for canon, (row_ev, row_del) in chunk_res.items():
            _merge_existing_state_entry(existing, canon, row_ev, row_del)
    return existing


def fetch_rows_by_business_keys(
    conn: Connection,
    table_name: str,
    key_specs: Sequence[DatasetColSpec],
    key_tuples: Sequence[tuple[Any, ...]],
    *,
    select_cols: Sequence[str] = (),
    active_only: bool = True,
    chunk_size: int = _ORACLE_IN_CHUNK_LIMIT,
) -> dict[tuple[Any, ...], dict[str, Any]]:
    """Truy vấn lô (<= 500 khóa, không dùng lastrowid, tương thích SQLite & Oracle) lấy ``__ID`` & các cột tham chiếu.

    Trả về ánh xạ ``canonical_key_tuple -> {"__ID": int, <COL>: value, ...}``.
    """
    safe_table = _safe_table_name(table_name)
    if not key_specs or not key_tuples:
        return {}
    for kspec in key_specs:
        validate_dataset_col_name(kspec.col_name)

    norm_tuples = _normalize_unique_key_tuples(key_specs, key_tuples)
    if not norm_tuples:
        return {}

    dialect = resolve_conn_dialect_name(conn)
    quoted_table = quote_identifier(safe_table, dialect)
    include_lifecycle = _table_has_lifecycle_columns(conn, safe_table, dialect)
    physical_cols = _inspect_physical_table_columns(conn, safe_table, dialect)

    extra_cols: list[str] = []
    seen_extra: set[str] = {"__ID"} | {k.col_name.upper() for k in key_specs}
    for raw_c in select_cols:
        cu = str(raw_c or "").strip().upper()
        if not cu or cu in seen_extra:
            continue
        safe_c = validate_dataset_col_name(cu)
        if physical_cols is None or safe_c.upper() in physical_cols:
            seen_extra.add(safe_c.upper())
            extra_cols.append(safe_c)

    key_col_names = [k.col_name for k in key_specs]
    select_list = ["__ID"] + key_col_names + extra_cols
    select_sql = ", ".join(quote_identifier(c, dialect) for c in select_list)
    q_id = quote_identifier("__ID", dialect)
    del_filter = (
        f" AND ({quote_identifier('__IS_DELETED', dialect)} IS NULL "
        f"OR {quote_identifier('__IS_DELETED', dialect)} <> 'Y')"
        if (active_only and include_lifecycle)
        else ""
    )

    eff_chunk = min(max(1, int(chunk_size)), _ORACLE_IN_CHUNK_LIMIT)
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for offset in range(0, len(norm_tuples), eff_chunk):
        chunk_tuples = norm_tuples[offset : offset + eff_chunk]
        where_clause, params = _build_key_in_clause(key_specs, chunk_tuples, dialect)
        sql = text(f"SELECT {select_sql} FROM {quoted_table} WHERE {where_clause}{del_filter} ORDER BY {q_id} ASC")
        for row in conn.execute(sql, params).fetchall():
            row_dict: dict[str, Any] = {"__ID": int(row[0]) if row[0] is not None else None}
            key_vals: list[Any] = []
            for idx, kspec in enumerate(key_specs):
                raw_kv = row[1 + idx]
                norm_kv, err_c, _ = _normalize_dataset_cell(raw_kv, kspec)
                val_kv = norm_kv if err_c is None else raw_kv
                row_dict[kspec.col_name] = val_kv
                key_vals.append(_canonical_key_value(val_kv, kspec.data_type))
            base_extra = 1 + len(key_specs)
            for e_idx, ecol in enumerate(extra_cols):
                row_dict[ecol] = row[base_extra + e_idx]
            out[tuple(key_vals)] = row_dict
    return out


def delete_rows_by_parent_keys(
    conn: Connection,
    table_name: str,
    parent_key_specs: Sequence[DatasetColSpec],
    parent_key_tuples: Sequence[tuple[Any, ...]],
    *,
    batch_id: int,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"] = "SOFT_DELETE",
    deleted_at: datetime | None = None,
    chunk_size: int = _ORACLE_IN_CHUNK_LIMIT,
) -> int:
    """Xóa (SOFT/HARD) các dòng bảng con khớp danh sách khóa cha theo lô <= 500 trên cùng Connection/transaction."""
    safe_table = _safe_table_name(table_name)
    if not parent_key_specs or not parent_key_tuples:
        return 0
    for pspec in parent_key_specs:
        validate_dataset_col_name(pspec.col_name)
    norm_tuples = _normalize_unique_key_tuples(parent_key_specs, parent_key_tuples)
    if not norm_tuples:
        return 0

    dialect = resolve_conn_dialect_name(conn)
    quoted_table = quote_identifier(safe_table, dialect)
    include_lifecycle = _table_has_lifecycle_columns(conn, safe_table, dialect)
    now_dt = deleted_at if deleted_at is not None else utc_now_naive()
    now_bind = adapt_dataset_bind_value(now_dt, "DATETIME", dialect)
    return _delete_rows_by_parent_keys(
        conn,
        quoted_table,
        parent_key_specs,
        norm_tuples,
        batch_id=batch_id,
        deleted_at_bind=now_bind,
        dialect=dialect,
        delete_policy=_normalize_delete_policy(delete_policy),
        include_lifecycle=include_lifecycle,
        chunk_size=chunk_size,
    )


def count_active_rows_for_keys(
    conn: Connection,
    table_name: str,
    key_specs: Sequence[DatasetColSpec],
    key_tuples: Sequence[tuple[Any, ...]],
    *,
    chunk_size: int = _ORACLE_IN_CHUNK_LIMIT,
) -> int:
    """Đếm tổng số dòng đang active (chưa soft-delete) khớp tập khóa (chuẩn hóa kiểu SQLite & Oracle)."""
    safe_table = _safe_table_name(table_name)
    if not key_specs or not key_tuples:
        return 0
    for kspec in key_specs:
        validate_dataset_col_name(kspec.col_name)

    norm_tuples = _normalize_unique_key_tuples(key_specs, key_tuples)
    if not norm_tuples:
        return 0

    dialect = resolve_conn_dialect_name(conn)
    quoted_table = quote_identifier(safe_table, dialect)
    include_lifecycle = _table_has_lifecycle_columns(conn, safe_table, dialect)
    del_filter = (
        f" AND ({quote_identifier('__IS_DELETED', dialect)} IS NULL "
        f"OR {quote_identifier('__IS_DELETED', dialect)} <> 'Y')"
        if include_lifecycle
        else ""
    )
    eff_chunk = min(max(1, int(chunk_size)), _ORACLE_IN_CHUNK_LIMIT)
    total = 0
    for offset in range(0, len(norm_tuples), eff_chunk):
        chunk_tuples = norm_tuples[offset : offset + eff_chunk]
        where_clause, params = _build_key_in_clause(key_specs, chunk_tuples, dialect)
        sql = text(f"SELECT COUNT(*) FROM {quoted_table} WHERE {where_clause}{del_filter}")
        total += int(conn.execute(sql, params).scalar_one() or 0)
    return total


def _fetch_existing_keys_for_chunk(
    conn: Connection,
    quoted_table: str,
    key_specs: Sequence[DatasetColSpec],
    chunk_rows: Sequence[dict[str, Any]],
    dialect: str,
) -> set[tuple[Any, ...]]:
    """Truy vấn 1 lần cho cả chunk để tìm các khóa nghiệp vụ đã tồn tại trong bảng (0 N+1 query)."""
    return set(
        _fetch_existing_state_for_chunk(
            conn,
            quoted_table,
            key_specs,
            chunk_rows,
            dialect,
            include_lifecycle=False,
        ).keys()
    )


def _update_rows_by_keys(
    conn: Connection,
    quoted_table: str,
    safe_cols: Sequence[DatasetColSpec],
    key_specs: Sequence[DatasetColSpec],
    rows_to_update: Sequence[dict[str, Any]],
    *,
    batch_id: int,
    updated_at_bind: Any,
    dialect: str,
    include_lifecycle: bool = False,
    update_col_names: set[str] | None = None,
    col_write_on: Mapping[str, str] | None = None,
    active_only: bool = False,
) -> int:
    if not rows_to_update:
        return 0

    key_names = {k.col_name for k in key_specs}
    base_non_key_specs = [
        c
        for c in safe_cols
        if c.col_name not in key_names
        and (update_col_names is None or c.col_name in update_col_names)
        and (
            col_write_on is None
            or str(col_write_on.get(c.col_name, "ALWAYS")).upper() not in ("INSERT_ONLY", "IGNORE")
        )
    ]

    has_per_row_presence = any(r.get("__present_cols") is not None for r in rows_to_update)
    if not has_per_row_presence:
        groups: list[tuple[list[DatasetColSpec], list[dict[str, Any]], bool]] = [
            (base_non_key_specs, list(rows_to_update), update_col_names is not None)
        ]
    else:
        grouped_map: dict[tuple[str, ...], tuple[list[DatasetColSpec], list[dict[str, Any]]]] = {}
        for r in rows_to_update:
            p_cols = r.get("__present_cols")
            if p_cols is None:
                eff_specs = base_non_key_specs
            else:
                eff_specs = [c for c in base_non_key_specs if c.col_name in p_cols]
            sig = tuple(c.col_name for c in eff_specs)
            if sig not in grouped_map:
                grouped_map[sig] = (eff_specs, [])
            grouped_map[sig][1].append(r)
        groups = [(specs_g, rows_g, False) for specs_g, rows_g in grouped_map.values()]

    where_parts = [f"{quote_identifier(k.col_name, dialect)} = :wk{idx}" for idx, k in enumerate(key_specs)]
    if include_lifecycle and active_only:
        q_del = quote_identifier("__IS_DELETED", dialect)
        where_parts.append(f"({q_del} IS NULL OR {q_del} <> 'Y')")
    where_clause = " AND ".join(where_parts)

    total_updated = 0
    for non_key_specs, grp_rows, legacy_coalesce_req in groups:
        set_parts: list[str] = [
            f"{quote_identifier('__BATCH_ID', dialect)} = :sb_id",
            f"{quote_identifier('__ROW_NO', dialect)} = :sr_no",
            f"{quote_identifier('__UPDATED_AT', dialect)} = :su_at",
        ]
        if include_lifecycle:
            q_ev = quote_identifier("__EVENT_VERSION", dialect)
            set_parts.extend(
                [
                    f"{quote_identifier('__IS_DELETED', dialect)} = 'N'",
                    f"{quote_identifier('__DELETED_AT', dialect)} = NULL",
                    f"{q_ev} = COALESCE(:sev, {q_ev})",
                ]
            )

        for idx, col in enumerate(non_key_specs):
            q_col = quote_identifier(col.col_name, dialect)
            if col.is_required and (legacy_coalesce_req or has_per_row_presence):
                set_parts.append(f"{q_col} = COALESCE(:u{idx}, {q_col})")
            else:
                set_parts.append(f"{q_col} = :u{idx}")

        set_clause = ", ".join(set_parts)
        update_stmt = text(f"UPDATE {quoted_table} SET {set_clause} WHERE {where_clause}")

        payload: list[dict[str, Any]] = []
        for r in grp_rows:
            params: dict[str, Any] = {
                "sb_id": int(batch_id),
                "sr_no": int(r.get("__row_no", 1)),
                "su_at": updated_at_bind,
            }
            if include_lifecycle:
                params["sev"] = _normalize_event_version(r.get("__event_version"))
            for idx, col in enumerate(non_key_specs):
                params[f"u{idx}"] = adapt_dataset_bind_value(r.get(col.col_name), str(col.data_type), dialect)
            for idx, kspec in enumerate(key_specs):
                params[f"wk{idx}"] = adapt_dataset_bind_value(r.get(kspec.col_name), str(kspec.data_type), dialect)
            payload.append(params)

        conn.execute(update_stmt, payload)
        total_updated += len(grp_rows)
    return total_updated


def _delete_rows_by_keys(
    conn: Connection,
    quoted_table: str,
    key_specs: Sequence[DatasetColSpec],
    rows_to_delete: Sequence[dict[str, Any]],
    *,
    batch_id: int,
    deleted_at_bind: Any,
    dialect: str,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"],
    include_lifecycle: bool,
    existing_state: Mapping[tuple[Any, ...], tuple[str | None, str]] | None = None,
) -> int:
    if not rows_to_delete:
        return 0

    if delete_policy == "SOFT_DELETE":
        if not include_lifecycle:
            raise ValueError(
                "Bảng Dataset chưa có các cột vòng đời mềm (__IS_DELETED, __DELETED_AT, __EVENT_VERSION); "
                "cần gọi ensure_dataset_lifecycle_columns trước khi xóa mềm."
            )
        if existing_state is not None:
            active_rows = [
                r
                for r in rows_to_delete
                if (state := existing_state.get(_canonical_key_tuple(r, key_specs))) is not None and state[1] != "Y"
            ]
        else:
            active_rows = list(rows_to_delete)

        if not active_rows:
            return 0

        where_parts = [f"{quote_identifier(k.col_name, dialect)} = :wk{idx}" for idx, k in enumerate(key_specs)]
        where_clause = " AND ".join(where_parts)
        q_del = quote_identifier("__IS_DELETED", dialect)
        q_ev = quote_identifier("__EVENT_VERSION", dialect)
        stmt = text(
            f"UPDATE {quoted_table} "
            f"SET {q_del} = 'Y', "
            f"{quote_identifier('__DELETED_AT', dialect)} = :sd_at, "
            f"{quote_identifier('__UPDATED_AT', dialect)} = :su_at, "
            f"{quote_identifier('__BATCH_ID', dialect)} = :sb_id, "
            f"{q_ev} = COALESCE(:sev, {q_ev}) "
            f"WHERE {where_clause} AND ({q_del} IS NULL OR {q_del} <> 'Y')"
        )
        total_deleted = 0
        for offset in range(0, len(active_rows), _ORACLE_IN_CHUNK_LIMIT):
            chunk = active_rows[offset : offset + _ORACLE_IN_CHUNK_LIMIT]
            payload: list[dict[str, Any]] = []
            for r in chunk:
                params: dict[str, Any] = {
                    "sd_at": deleted_at_bind,
                    "su_at": deleted_at_bind,
                    "sb_id": int(batch_id),
                    "sev": _normalize_event_version(r.get("__event_version")),
                }
                for idx, kspec in enumerate(key_specs):
                    params[f"wk{idx}"] = adapt_dataset_bind_value(
                        r.get(kspec.col_name), str(kspec.data_type), dialect
                    )
                payload.append(params)
            res = conn.execute(stmt, payload)
            if res.rowcount is not None and res.rowcount >= 0:
                total_deleted += int(res.rowcount)
            else:
                total_deleted += len(payload)
        return total_deleted

    # HARD_DELETE: gom xóa theo lô <= 500 khóa qua _build_key_in_clause (1 SQL / chunk, 0 N+1)
    total_deleted = 0
    for offset in range(0, len(rows_to_delete), _ORACLE_IN_CHUNK_LIMIT):
        del_chunk = rows_to_delete[offset : offset + _ORACLE_IN_CHUNK_LIMIT]
        raw_tuples = [tuple(r.get(kspec.col_name) for kspec in key_specs) for r in del_chunk]
        cond_sql, binds = _build_key_in_clause(key_specs, raw_tuples, dialect)
        stmt = text(f"DELETE FROM {quoted_table} WHERE {cond_sql}")
        res = conn.execute(stmt, binds)
        total_deleted += max(0, int(res.rowcount or 0))
    return total_deleted


def _delete_rows_by_parent_keys(
    conn: Connection,
    quoted_table: str,
    parent_key_specs: Sequence[DatasetColSpec],
    parent_key_tuples: Sequence[tuple[Any, ...]],
    *,
    batch_id: int,
    deleted_at_bind: Any,
    dialect: str,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"],
    include_lifecycle: bool,
    chunk_size: int,
) -> int:
    if not parent_key_tuples:
        return 0

    eff_chunk = min(max(1, chunk_size), _ORACLE_IN_CHUNK_LIMIT)
    total_deleted = 0
    for offset in range(0, len(parent_key_tuples), eff_chunk):
        chunk_tuples = parent_key_tuples[offset : offset + eff_chunk]
        cond_sql, binds = _build_key_in_clause(parent_key_specs, chunk_tuples, dialect)

        if delete_policy == "SOFT_DELETE":
            if not include_lifecycle:
                raise ValueError(
                    "Bảng Dataset chưa có các cột vòng đời mềm (__IS_DELETED, __DELETED_AT, __EVENT_VERSION); "
                    "cần gọi ensure_dataset_lifecycle_columns trước khi xóa mềm."
                )
            q_del = quote_identifier("__IS_DELETED", dialect)
            stmt = text(
                f"UPDATE {quoted_table} "
                f"SET {q_del} = 'Y', "
                f"{quote_identifier('__DELETED_AT', dialect)} = :sd_at, "
                f"{quote_identifier('__UPDATED_AT', dialect)} = :su_at, "
                f"{quote_identifier('__BATCH_ID', dialect)} = :sb_id "
                f"WHERE {cond_sql} AND ({q_del} IS NULL OR {q_del} <> 'Y')"
            )
            binds["sd_at"] = deleted_at_bind
            binds["su_at"] = deleted_at_bind
            binds["sb_id"] = int(batch_id)
        else:
            stmt = text(f"DELETE FROM {quoted_table} WHERE {cond_sql}")

        res = conn.execute(stmt, binds)
        total_deleted += max(0, int(res.rowcount or 0))
    return total_deleted


def _normalize_range_bound(
    raw_bound: date | datetime | str,
    part_spec: DatasetColSpec,
    *,
    is_upper: bool,
) -> Any:
    """Chuẩn hóa cận khoảng lọc REPLACE_RANGE khớp kiểu cột phân vùng."""
    was_date_only = isinstance(raw_bound, date) and not isinstance(raw_bound, datetime)
    if isinstance(raw_bound, str):
        stripped = raw_bound.strip()
        if len(stripped) <= 10 and " " not in stripped and "T" not in stripped:
            was_date_only = True

    val, err_code, err_msg = _normalize_dataset_cell(raw_bound, part_spec)
    if err_code is not None or val is None:
        raise ServiceError(
            ErrorCode.INVALID_RANGE,
            f"Giá trị khoảng lọc '{raw_bound}' không hợp lệ cho cột phân vùng '{part_spec.col_name}': {err_msg}",
        )
    if part_spec.data_type == DatasetDataType.DATETIME and is_upper and was_date_only and isinstance(val, datetime):
        return datetime(val.year, val.month, val.day, 23, 59, 59, 999999)
    return val


def _extract_prepared_rows(
    df: pl.DataFrame, safe_cols: Sequence[DatasetColSpec], safe_table: str
) -> list[dict[str, Any]]:
    """Đọc trực tiếp các dòng từ DataFrame đã qua validate_and_prepare_dataset_df (không chạy lại norm_rules)."""
    missing_req = [
        c.col_name for c in safe_cols if (c.is_required or c.is_business_key) and c.col_name not in df.columns
    ]
    if missing_req:
        raise ServiceError(
            _ERR_INVALID_SCHEMA,
            f"DataFrame chuẩn bị cho bảng '{safe_table}' thiếu cột bắt buộc: {', '.join(missing_req)}.",
            details={"missing_columns": missing_req},
        )

    has_row_no = "__row_no" in df.columns
    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(df.to_dicts(), start=1):
        row_no = int(raw_row["__row_no"]) if has_row_no and raw_row.get("__row_no") is not None else idx
        item: dict[str, Any] = {"__row_no": row_no}
        for col in safe_cols:
            val = raw_row.get(col.col_name)
            if val is None or (isinstance(val, str) and val == ""):
                if col.is_required or col.is_business_key:
                    raise ServiceError(
                        _ERR_INVALID_SCHEMA,
                        f"Dòng {row_no} thiếu giá trị bắt buộc ở cột '{col.col_name}'.",
                    )
                item[col.col_name] = None
            else:
                item[col.col_name] = val
        rows.append(item)
    return rows


def _resolve_internal_and_summary_mode(
    write_mode: WriteModeInput | Literal["INSERT", "UPDATE"] | str,
) -> tuple[str, WriteMode]:
    raw = str(write_mode or "").strip().upper()
    if raw == "INSERT":
        return "APPEND", WriteMode.APPEND
    if raw == "UPDATE":
        return "UPDATE", WriteMode.ACTION_DRIVEN
    try:
        wm = WriteMode(raw)
    except ValueError as exc:
        raise ValueError(f"Chế độ ghi Dataset '{write_mode}' không hợp lệ.") from exc
    return wm.value, wm


def _normalize_row_actions(row_actions: Sequence[str] | None, expected_len: int) -> list[str]:
    if row_actions is None:
        raise ValueError("Chế độ ACTION_DRIVEN bắt buộc truyền danh sách row_actions khớp từng dòng dữ liệu.")
    if len(row_actions) != expected_len:
        raise ValueError(
            f"Độ dài row_actions ({len(row_actions)}) không khớp số dòng DataFrame ({expected_len})."
        )
    out: list[str] = []
    for idx, act in enumerate(row_actions, start=1):
        norm = str(act or "").strip().upper()
        if norm not in _VALID_ROW_ACTIONS:
            raise ValueError(
                f"Hành động dòng {idx} không hợp lệ: {act!r} (chỉ hỗ trợ INSERT, UPDATE, UPSERT, DELETE)."
            )
        out.append(norm)
    return out


def _normalize_event_versions_list(
    event_versions: Sequence[str | None] | None,
    expected_len: int,
) -> list[str | None] | None:
    if event_versions is None:
        return None
    if len(event_versions) != expected_len:
        raise ValueError(
            f"Độ dài event_versions ({len(event_versions)}) không khớp số dòng DataFrame ({expected_len})."
        )
    return [_normalize_event_version(v) for v in event_versions]


def _check_raw_df_keys_non_empty(
    df: pl.DataFrame,
    key_specs: Sequence[DatasetColSpec],
    *,
    label: str,
    row_indices: Sequence[int] | None = None,
) -> dict[str, str]:
    """Kiểm tra chặt cột khóa có mặt và không chứa NULL/chuỗi rỗng trước khi chuẩn hóa (tránh lọt UPDATE/DELETE không khóa)."""
    source_map = _match_source_columns(df.columns, key_specs)
    resolved_src: dict[str, str] = {}
    for kspec in key_specs:
        src = source_map.get(kspec.col_name)
        if src is None:
            raise ValueError(f"DataFrame thiếu cột {label} '{kspec.col_name}'.")
        resolved_src[kspec.col_name] = src

    if df.is_empty():
        return resolved_src

    target_idx_set = set(row_indices) if row_indices is not None else None
    has_row_no = "__row_no" in df.columns
    for idx, raw_row in enumerate(df.iter_rows(named=True)):
        if target_idx_set is not None and idx not in target_idx_set:
            continue
        row_no = int(raw_row["__row_no"]) if has_row_no and raw_row.get("__row_no") is not None else idx + 1
        for kspec in key_specs:
            val = raw_row.get(resolved_src[kspec.col_name])
            if _is_empty_key_value(val):
                raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên {label} '{kspec.col_name}'.")
    return resolved_src


def _prepare_delete_rows(
    df: pl.DataFrame,
    key_specs: Sequence[DatasetColSpec],
    safe_table: str,
    *,
    already_prepared: bool,
) -> list[dict[str, Any]]:
    if df.is_empty():
        return []
    key_src = _check_raw_df_keys_non_empty(df, key_specs, label="khóa nghiệp vụ")
    has_row_no = "__row_no" in df.columns
    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(df.iter_rows(named=True), start=1):
        row_no = int(raw_row["__row_no"]) if has_row_no and raw_row.get("__row_no") is not None else idx
        item: dict[str, Any] = {"__row_no": row_no}
        for kspec in key_specs:
            raw_val = raw_row.get(key_src[kspec.col_name])
            if already_prepared:
                val = raw_val
            else:
                val, err_code, err_msg = _normalize_dataset_cell(raw_val, kspec)
                if err_code is not None:
                    raise ServiceError(
                        _ERR_INVALID_SCHEMA,
                        f"Dòng {row_no} khóa '{kspec.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                    )
            if _is_empty_key_value(val):
                raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{kspec.col_name}'.")
            item[kspec.col_name] = val
        rows.append(item)
    return rows


def _prepare_update_rows(
    df: pl.DataFrame,
    safe_cols: Sequence[DatasetColSpec],
    key_specs: Sequence[DatasetColSpec],
    safe_table: str,
    *,
    already_prepared: bool,
) -> tuple[list[dict[str, Any]], set[str]]:
    if df.is_empty():
        return [], set()
    _check_raw_df_keys_non_empty(df, key_specs, label="khóa nghiệp vụ")
    source_map = _match_source_columns(df.columns, safe_cols)
    present_cols = [c for c in safe_cols if source_map.get(c.col_name) is not None]
    key_names = {k.col_name for k in key_specs}
    present_names = {c.col_name for c in present_cols}

    has_row_no = "__row_no" in df.columns
    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(df.iter_rows(named=True), start=1):
        row_no = int(raw_row["__row_no"]) if has_row_no and raw_row.get("__row_no") is not None else idx
        item: dict[str, Any] = {"__row_no": row_no}
        for col in present_cols:
            src_col = source_map[col.col_name]
            assert src_col is not None
            raw_val = raw_row.get(src_col)
            if col.col_name in key_names:
                if already_prepared:
                    val = raw_val
                else:
                    val, err_code, err_msg = _normalize_dataset_cell(raw_val, col)
                    if err_code is not None:
                        raise ServiceError(
                            _ERR_INVALID_SCHEMA,
                            f"Dòng {row_no} khóa '{col.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                        )
                if _is_empty_key_value(val):
                    raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{col.col_name}'.")
                item[col.col_name] = val
            else:
                if raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
                    item[col.col_name] = None
                elif already_prepared:
                    item[col.col_name] = raw_val
                else:
                    val, err_code, err_msg = _normalize_dataset_cell(raw_val, col)
                    if err_code is not None:
                        raise ServiceError(
                            _ERR_INVALID_SCHEMA,
                            f"Dòng {row_no} cột '{col.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                        )
                    item[col.col_name] = val
        rows.append(item)
    return rows, present_names


def _prepare_action_driven_rows(
    df: pl.DataFrame,
    safe_cols: Sequence[DatasetColSpec],
    key_specs: Sequence[DatasetColSpec],
    norm_actions: Sequence[str],
    safe_table: str,
    *,
    already_prepared: bool,
) -> tuple[list[dict[str, Any]], set[str]]:
    if df.is_empty():
        return [], set()

    keyed_indices = [i for i, act in enumerate(norm_actions) if act in ("UPDATE", "UPSERT", "DELETE")]
    if keyed_indices:
        _check_raw_df_keys_non_empty(df, key_specs, label="khóa nghiệp vụ", row_indices=keyed_indices)

    source_map = _match_source_columns(df.columns, safe_cols)
    present_cols = [c for c in safe_cols if source_map.get(c.col_name) is not None]
    present_names = {c.col_name for c in present_cols}
    key_names = {k.col_name for k in key_specs}
    has_row_no = "__row_no" in df.columns

    rows: list[dict[str, Any]] = []
    for idx, raw_row in enumerate(df.iter_rows(named=True)):
        act = norm_actions[idx]
        row_no = int(raw_row["__row_no"]) if has_row_no and raw_row.get("__row_no") is not None else idx + 1
        item: dict[str, Any] = {"__row_no": row_no, "__action": act}

        if act == "DELETE":
            for kspec in key_specs:
                src = source_map.get(kspec.col_name)
                if src is None:
                    raise ValueError(f"DataFrame thiếu cột khóa nghiệp vụ '{kspec.col_name}'.")
                raw_val = raw_row.get(src)
                if already_prepared:
                    val = raw_val
                else:
                    val, err_code, err_msg = _normalize_dataset_cell(raw_val, kspec)
                    if err_code is not None:
                        raise ServiceError(
                            _ERR_INVALID_SCHEMA,
                            f"Dòng {row_no} khóa '{kspec.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                        )
                if _is_empty_key_value(val):
                    raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{kspec.col_name}'.")
                item[kspec.col_name] = val
        elif act == "UPDATE":
            for col in present_cols:
                src = source_map[col.col_name]
                assert src is not None
                raw_val = raw_row.get(src)
                if col.col_name in key_names:
                    if already_prepared:
                        val = raw_val
                    else:
                        val, err_code, err_msg = _normalize_dataset_cell(raw_val, col)
                        if err_code is not None:
                            raise ServiceError(
                                _ERR_INVALID_SCHEMA,
                                f"Dòng {row_no} khóa '{col.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                            )
                    if _is_empty_key_value(val):
                        raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{col.col_name}'.")
                    item[col.col_name] = val
                elif raw_val is None or (isinstance(raw_val, str) and raw_val.strip() == ""):
                    item[col.col_name] = None
                elif already_prepared:
                    item[col.col_name] = raw_val
                else:
                    val, err_code, err_msg = _normalize_dataset_cell(raw_val, col)
                    if err_code is not None:
                        raise ServiceError(
                            _ERR_INVALID_SCHEMA,
                            f"Dòng {row_no} cột '{col.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                        )
                    item[col.col_name] = val
        else:
            # INSERT / UPSERT: chuẩn hóa đầy đủ mọi cột Dataset
            for col in safe_cols:
                src = source_map.get(col.col_name)
                raw_val = raw_row.get(src) if src is not None else None
                if already_prepared:
                    if raw_val is None or (isinstance(raw_val, str) and raw_val == ""):
                        if col.is_required or col.is_business_key:
                            if act == "UPSERT" and col.col_name in key_names:
                                raise ValueError(
                                    f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{col.col_name}'."
                                )
                            raise ServiceError(
                                _ERR_INVALID_SCHEMA,
                                f"Dòng {row_no} thiếu giá trị bắt buộc ở cột '{col.col_name}'.",
                            )
                        val = None
                    else:
                        val = raw_val
                else:
                    val, err_code, err_msg = _normalize_dataset_cell(raw_val, col)
                    if err_code is not None:
                        if act == "UPSERT" and col.col_name in key_names and err_code == "MISSING_REQUIRED":
                            raise ValueError(
                                f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{col.col_name}'."
                            )
                        raise ServiceError(
                            _ERR_INVALID_SCHEMA,
                            f"Dòng {row_no} cột '{col.col_name}' trên bảng '{safe_table}' không hợp lệ: {err_msg}",
                        )
                if act == "UPSERT" and col.col_name in key_names and _is_empty_key_value(val):
                    raise ValueError(f"Dòng {row_no} có giá trị rỗng/null trên khóa nghiệp vụ '{col.col_name}'.")
                item[col.col_name] = val

        rows.append(item)
    return rows, present_names


def _dedup_rows_by_key(
    rows: Sequence[dict[str, Any]],
    key_specs: Sequence[DatasetColSpec],
    key_names: Sequence[str],
    dedup: DedupPolicy,
) -> tuple[list[dict[str, Any]], int]:
    """Khử trùng theo khóa nghiệp vụ trong cùng lô nạp (tôn trọng REJECT_DUPLICATE và __EVENT_VERSION)."""
    seen_positions: dict[tuple[Any, ...], int] = {}
    dup_errors: list[IngestRowError] = []
    unique_list: list[dict[str, Any]] = []
    intra_skipped_stale = 0

    for r in rows:
        for kspec in key_specs:
            if _is_empty_key_value(r.get(kspec.col_name)):
                raise ValueError(
                    f"Dòng {r.get('__row_no')} có giá trị rỗng/null trên khóa nghiệp vụ '{kspec.col_name}'."
                )
        kt = _canonical_key_tuple(r, key_specs)
        if kt in seen_positions:
            if dedup == DedupPolicy.REJECT_DUPLICATE:
                dup_errors.append(
                    IngestRowError(
                        row_no=int(r.get("__row_no", 0)),
                        col_name=",".join(key_names),
                        error_code="DUPLICATE_KEY",
                        message=f"Trùng khóa nghiệp vụ {kt} trong cùng lô nạp.",
                    )
                )
            else:
                prev = unique_list[seen_positions[kt]]
                if compare_event_version(r.get("__event_version"), prev.get("__event_version")) < 0:
                    intra_skipped_stale += 1
                else:
                    unique_list[seen_positions[kt]] = r
        else:
            seen_positions[kt] = len(unique_list)
            unique_list.append(r)

    if dup_errors:
        raise ServiceError(
            _ERR_WRITE_CONFLICT,
            f"Phát hiện {len(dup_errors)} dòng trùng khóa nghiệp vụ trong cùng lô nạp (chính sách REJECT_DUPLICATE).",
            details={"errors": [e.model_dump() for e in dup_errors[:50]]},
        )
    return unique_list, intra_skipped_stale


def _normalize_raw_parent_tuples(
    raw_tuples: Sequence[tuple[Any, ...]] | None,
    parent_key_specs: Sequence[DatasetColSpec],
    safe_table: str,
) -> list[tuple[tuple[Any, ...], tuple[Any, ...]]]:
    """Chuẩn hóa danh sách bộ khóa cha tường minh thành cặp (raw_norm_tuple, canon_tuple)."""
    if not raw_tuples:
        return []
    n_pks = len(parent_key_specs)
    seen_canon: set[tuple[Any, ...]] = set()
    out: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
    for t_idx, raw_t in enumerate(raw_tuples, start=1):
        if len(raw_t) != n_pks:
            raise ValueError(
                f"Bộ khóa cha thứ {t_idx} trên bảng '{safe_table}' có {len(raw_t)} phần tử, cần đúng {n_pks}."
            )
        norm_vals: list[Any] = []
        for p_idx, pspec in enumerate(parent_key_specs):
            rv = raw_t[p_idx]
            if _is_empty_key_value(rv):
                raise ValueError(f"Bộ khóa cha thứ {t_idx} có giá trị rỗng/null ở cột '{pspec.col_name}'.")
            val, err_code, err_msg = _normalize_dataset_cell(rv, pspec)
            if err_code is not None or _is_empty_key_value(val):
                raise ValueError(
                    f"Bộ khóa cha thứ {t_idx} cột '{pspec.col_name}' không hợp lệ: {err_msg or 'rỗng'}"
                )
            norm_vals.append(val)
        canon = tuple(_canonical_key_value(norm_vals[i], parent_key_specs[i].data_type) for i in range(n_pks))
        if canon not in seen_canon:
            seen_canon.add(canon)
            out.append((tuple(norm_vals), canon))
    return out


def _normalize_parent_key_tuples(
    raw_tuples: Sequence[tuple[Any, ...]] | None,
    all_rows: Sequence[dict[str, Any]],
    parent_key_specs: Sequence[DatasetColSpec],
    safe_table: str,
) -> dict[tuple[Any, ...], tuple[Any, ...]]:
    """Thu thập và kiểm tra toàn bộ tập bộ khóa cha hợp lệ cho REPLACE_BY_PARENT_KEY (canon -> raw_norm)."""
    n_pks = len(parent_key_specs)
    resolved_by_canon: dict[tuple[Any, ...], tuple[Any, ...]] = {}

    for norm_t, canon in _normalize_raw_parent_tuples(raw_tuples, parent_key_specs, safe_table):
        resolved_by_canon.setdefault(canon, norm_t)

    for r in all_rows:
        row_vals: list[Any] = []
        for pspec in parent_key_specs:
            rv = r.get(pspec.col_name)
            if _is_empty_key_value(rv):
                raise ValueError(
                    f"Dòng {r.get('__row_no')} có giá trị rỗng/null trên khóa cha '{pspec.col_name}'."
                )
            row_vals.append(rv)
        canon = tuple(_canonical_key_value(row_vals[i], parent_key_specs[i].data_type) for i in range(n_pks))
        resolved_by_canon.setdefault(canon, tuple(row_vals))

    return resolved_by_canon


def _execute_action_driven_wave(
    conn: Connection,
    quoted_table: str,
    safe_cols: Sequence[DatasetColSpec],
    key_specs: Sequence[DatasetColSpec],
    wave_rows: Sequence[dict[str, Any]],
    *,
    batch_id: int,
    now_bind: Any,
    dialect: str,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"],
    include_lifecycle: bool,
    present_col_names: set[str],
    key_outcomes: _StepKeyOutcomes | None = None,
    col_write_on: Mapping[str, str] | None = None,
    strict_insert_conflict: bool = False,
) -> tuple[int, int, int, int]:
    """Thực thi 1 wave các dòng ACTION_DRIVEN có khóa phân biệt (<= 500 dòng, 1 SELECT kiểm tra tồn tại)."""
    if not wave_rows:
        return 0, 0, 0, 0

    lookup_actions = ("INSERT", "UPDATE", "UPSERT", "DELETE") if (strict_insert_conflict and key_specs) else ("UPDATE", "UPSERT", "DELETE")
    lookup_rows = [r for r in wave_rows if r.get("__action") in lookup_actions]
    existing_map = (
        _fetch_existing_state_for_chunk(
            conn,
            quoted_table,
            key_specs,
            lookup_rows,
            dialect,
            include_lifecycle=include_lifecycle,
        )
        if lookup_rows and key_specs
        else {}
    )

    to_insert: list[dict[str, Any]] = []
    to_update_full_active: list[dict[str, Any]] = []
    to_update_full_resurrect: list[dict[str, Any]] = []
    to_update_partial: list[dict[str, Any]] = []
    to_delete: list[dict[str, Any]] = []
    conflict_keys: list[tuple[Any, ...]] = []
    seen_insert_keys: set[tuple[Any, ...]] = set()
    skipped_stale = 0

    for r in wave_rows:
        act = str(r.get("__action"))
        if act == "INSERT":
            if strict_insert_conflict and key_specs:
                kt_ins = _canonical_key_tuple(r, key_specs)
                ex_ins = existing_map.get(kt_ins)
                if (ex_ins is not None and ex_ins[1] != "Y") or kt_ins in seen_insert_keys:
                    conflict_keys.append(kt_ins)
                    continue
                seen_insert_keys.add(kt_ins)
            to_insert.append(r)
            if key_outcomes is not None and key_specs:
                key_outcomes.mark_applied(_canonical_key_tuple(r, key_specs))
            continue

        kt = _canonical_key_tuple(r, key_specs)
        raw_kt = tuple(r.get(k.col_name) for k in key_specs)
        existing = existing_map.get(kt)
        if act == "UPSERT":
            if existing is None:
                to_insert.append(r)
                if key_outcomes is not None:
                    key_outcomes.mark_applied(kt)
            else:
                existing_ev, existing_del = existing
                if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                    skipped_stale += 1
                    if key_outcomes is not None:
                        key_outcomes.mark_skipped_stale(kt)
                else:
                    if existing_del == "Y":
                        to_update_full_resurrect.append(r)
                    else:
                        to_update_full_active.append(r)
                    if key_outcomes is not None:
                        key_outcomes.mark_applied(kt)
        elif act == "UPDATE":
            if existing is None or existing[1] == "Y":
                continue
            existing_ev, _ = existing
            if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                skipped_stale += 1
                if key_outcomes is not None:
                    key_outcomes.mark_skipped_stale(kt)
            else:
                to_update_partial.append(r)
                if key_outcomes is not None:
                    key_outcomes.mark_applied(kt)
        elif act == "DELETE":
            if existing is None:
                if key_outcomes is not None:
                    key_outcomes.mark_deleted(kt, raw_kt)
                continue
            existing_ev, _ = existing
            if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                skipped_stale += 1
                if key_outcomes is not None:
                    key_outcomes.mark_skipped_stale(kt)
            else:
                to_delete.append(r)
                if key_outcomes is not None:
                    key_outcomes.mark_deleted(kt, raw_kt)

    if conflict_keys:
        preview = ", ".join(str(k) for k in conflict_keys[:10])
        raise ServiceError(
            ErrorCode.INGEST_API_CONFLICT,
            f"Trùng khóa nghiệp vụ khi INSERT ({len(conflict_keys)} khóa đã tồn tại): {preview}",
            details={"conflicts": [list(k) for k in conflict_keys[:50]]},
        )

    ins_cnt = 0
    upd_cnt = 0
    del_cnt = 0

    if to_insert:
        ins_cnt += _insert_rows_chunked(
            conn,
            quoted_table,
            safe_cols,
            to_insert,
            batch_id=batch_id,
            ingested_at_bind=now_bind,
            dialect=dialect,
            chunk_size=_ORACLE_IN_CHUNK_LIMIT,
            include_lifecycle=include_lifecycle,
            col_write_on=col_write_on,
        )
    if to_update_full_active:
        upd_cnt += _update_rows_by_keys(
            conn,
            quoted_table,
            safe_cols,
            key_specs,
            to_update_full_active,
            batch_id=batch_id,
            updated_at_bind=now_bind,
            dialect=dialect,
            include_lifecycle=include_lifecycle,
            col_write_on=col_write_on,
            active_only=True,
        )
    if to_update_full_resurrect:
        upd_cnt += _update_rows_by_keys(
            conn,
            quoted_table,
            safe_cols,
            key_specs,
            to_update_full_resurrect,
            batch_id=batch_id,
            updated_at_bind=now_bind,
            dialect=dialect,
            include_lifecycle=include_lifecycle,
            col_write_on=col_write_on,
            active_only=False,
        )
    if to_update_partial:
        upd_cnt += _update_rows_by_keys(
            conn,
            quoted_table,
            safe_cols,
            key_specs,
            to_update_partial,
            batch_id=batch_id,
            updated_at_bind=now_bind,
            dialect=dialect,
            include_lifecycle=include_lifecycle,
            update_col_names=present_col_names,
            col_write_on=col_write_on,
            active_only=True,
        )
    if to_delete:
        del_cnt += _delete_rows_by_keys(
            conn,
            quoted_table,
            key_specs,
            to_delete,
            batch_id=batch_id,
            deleted_at_bind=now_bind,
            dialect=dialect,
            delete_policy=delete_policy,
            include_lifecycle=include_lifecycle,
            existing_state=existing_map,
        )

    return ins_cnt, upd_cnt, del_cnt, skipped_stale


def _write_dataframe_on_conn(
    conn: Connection,
    table_name: str,
    columns: Sequence[DatasetColSpec],
    df: pl.DataFrame,
    *,
    batch_id: int,
    write_mode: WriteModeInput | Literal["INSERT", "UPDATE"] | str = WriteMode.APPEND,
    business_keys: Sequence[str] | None = None,
    dedup_policy: DedupPolicyInput | str = DedupPolicy.LAST_WINS,
    partition_col: str | None = None,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    ingested_at: datetime | None = None,
    chunk_size: int = 1000,
    already_prepared: bool = False,
    parent_keys: Sequence[str] | None = None,
    parent_key_tuples: Sequence[tuple[Any, ...]] | None = None,
    parent_delete_only_tuples: Sequence[tuple[Any, ...]] | None = None,
    row_actions: Sequence[str] | None = None,
    event_versions: Sequence[str | None] | None = None,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"] = "SOFT_DELETE",
    row_present_cols: Sequence[set[str]] | None = None,
    col_write_on: Mapping[str, str] | None = None,
    strict_insert_conflict: bool = False,
    _skip_parent_key_tuples: set[tuple[Any, ...]] | None = None,
    _cascade_delete_parent_keys: Mapping[tuple[Any, ...], tuple[Any, ...]] | None = None,
    _key_outcomes: _StepKeyOutcomes | None = None,
) -> IngestWriteSummary:
    """Thực thi ghi DataFrame vào RECON_DS_<CODE> trực tiếp trên 1 Connection đã nằm trong transaction."""
    if chunk_size < 1:
        raise ValueError("chunk_size phải >= 1.")

    safe_table = _safe_table_name(table_name)
    safe_cols = _safe_col_specs(columns)
    col_map = {c.col_name: c for c in safe_cols}
    internal_mode, summary_mode = _resolve_internal_and_summary_mode(write_mode)
    dedup = DedupPolicy(str(dedup_policy))
    norm_delete_policy = _normalize_delete_policy(delete_policy)
    dialect = resolve_conn_dialect_name(conn)
    quoted_table = quote_identifier(safe_table, dialect)
    include_lifecycle = _table_has_lifecycle_columns(conn, safe_table, dialect)

    norm_evs = _normalize_event_versions_list(event_versions, df.height)
    norm_actions: list[str] = []
    if internal_mode == "ACTION_DRIVEN":
        norm_actions = _normalize_row_actions(row_actions, df.height)

    eff_bks = list(business_keys) if business_keys is not None else [c.col_name for c in safe_cols if c.is_business_key]
    key_specs: list[DatasetColSpec] = []
    needs_business_keys = internal_mode in ("UPSERT", "UPDATE", "DELETE") or (
        internal_mode == "ACTION_DRIVEN" and any(a in ("UPDATE", "UPSERT", "DELETE") for a in norm_actions)
    )
    if needs_business_keys:
        key_specs = _resolve_key_specs(
            eff_bks,
            col_map,
            label="khóa nghiệp vụ (business_keys)",
            table_name=safe_table,
        )
    elif internal_mode in ("ACTION_DRIVEN", "APPEND") and eff_bks:
        # Giữ key_specs cho ACTION_DRIVEN toàn INSERT hoặc APPEND strict_insert_conflict
        key_specs = [col_map[k] for k in eff_bks if k in col_map]

    eff_pks = list(parent_keys) if parent_keys is not None else []
    parent_key_specs: list[DatasetColSpec] = []
    if internal_mode == "REPLACE_BY_PARENT_KEY":
        parent_key_specs = _resolve_key_specs(
            eff_pks,
            col_map,
            label="khóa cha (parent_keys)",
            table_name=safe_table,
        )

    # Chuẩn bị dòng theo từng chế độ (kiểm khóa rỗng -> ValueError trước khi chuẩn hóa tổng quát)
    present_col_names: set[str] = {c.col_name for c in safe_cols}
    if internal_mode == "DELETE":
        all_rows = _prepare_delete_rows(df, key_specs, safe_table, already_prepared=already_prepared)
    elif internal_mode == "UPDATE":
        all_rows, present_col_names = _prepare_update_rows(
            df, safe_cols, key_specs, safe_table, already_prepared=already_prepared
        )
    elif internal_mode == "ACTION_DRIVEN":
        all_rows, present_col_names = _prepare_action_driven_rows(
            df, safe_cols, key_specs, norm_actions, safe_table, already_prepared=already_prepared
        )
    elif internal_mode == "REPLACE_BY_PARENT_KEY":
        if df.is_empty():
            all_rows = []
        else:
            _check_raw_df_keys_non_empty(df, parent_key_specs, label="khóa cha")
            if already_prepared:
                all_rows = _extract_prepared_rows(df, safe_cols, safe_table)
            else:
                valid_df, row_errors, rejected_count, missing_req_cols = validate_and_prepare_dataset_df(df, safe_cols)
                if missing_req_cols or rejected_count > 0:
                    first_msg = (
                        row_errors[0].message if row_errors else f"Thiếu cột bắt buộc: {', '.join(missing_req_cols)}"
                    )
                    raise ServiceError(
                        _ERR_INVALID_SCHEMA,
                        f"Dữ liệu nạp vào bảng '{safe_table}' không hợp lệ ({rejected_count} dòng lỗi): {first_msg}",
                        details={"errors": [e.model_dump() for e in row_errors], "missing_columns": missing_req_cols},
                    )
                all_rows = valid_df.to_dicts()
    else:
        if internal_mode == "UPSERT" and not df.is_empty():
            _check_raw_df_keys_non_empty(df, key_specs, label="khóa nghiệp vụ")
        if already_prepared:
            all_rows = _extract_prepared_rows(df, safe_cols, safe_table)
        else:
            valid_df, row_errors, rejected_count, missing_req_cols = validate_and_prepare_dataset_df(df, safe_cols)
            if missing_req_cols or rejected_count > 0:
                first_msg = (
                    row_errors[0].message if row_errors else f"Thiếu cột bắt buộc: {', '.join(missing_req_cols)}"
                )
                raise ServiceError(
                    _ERR_INVALID_SCHEMA,
                    f"Dữ liệu nạp vào bảng '{safe_table}' không hợp lệ ({rejected_count} dòng lỗi): {first_msg}",
                    details={"errors": [e.model_dump() for e in row_errors], "missing_columns": missing_req_cols},
                )
            all_rows = valid_df.to_dicts()

    if norm_evs is not None:
        for row, ev in zip(all_rows, norm_evs, strict=True):
            row["__event_version"] = ev
    if row_present_cols is not None and len(row_present_cols) == len(all_rows):
        for row, pset in zip(all_rows, row_present_cols, strict=True):
            row["__present_cols"] = set(pset)

    total_incoming = len(all_rows)
    now_dt = ingested_at if ingested_at is not None else utc_now_naive()
    now_bind = adapt_dataset_bind_value(now_dt, "DATETIME", dialect)

    eff_part_col = partition_col.strip() if partition_col and partition_col.strip() else None
    part_spec: DatasetColSpec | None = None
    norm_from: Any = None
    norm_to: Any = None

    if internal_mode == "REPLACE_RANGE":
        if not eff_part_col or eff_part_col not in col_map:
            raise ServiceError(
                _ERR_INVALID_SCHEMA,
                f"Chế độ REPLACE_RANGE trên bảng '{safe_table}' yêu cầu cột phân vùng PARTITION_COL hợp lệ.",
            )
        part_spec = col_map[eff_part_col]

        if (range_from is None) != (range_to is None):
            raise ServiceError(
                ErrorCode.INVALID_RANGE,
                "Phải truyền đồng thời cả range_from và range_to, hoặc để trống cả hai để suy từ dữ liệu.",
            )

        part_vals = [r.get(eff_part_col) for r in all_rows]
        if any(v is None for v in part_vals):
            raise ServiceError(
                _ERR_INVALID_SCHEMA,
                f"Chế độ REPLACE_RANGE không cho phép giá trị rỗng ở cột phân vùng '{eff_part_col}'.",
            )

        if range_from is not None and range_to is not None:
            norm_from = _normalize_range_bound(range_from, part_spec, is_upper=False)
            norm_to = _normalize_range_bound(range_to, part_spec, is_upper=True)
            if norm_from > norm_to:
                raise ServiceError(ErrorCode.INVALID_RANGE, "range_from không được lớn hơn range_to.")
            for r in all_rows:
                pv = r[eff_part_col]
                if pv < norm_from or pv > norm_to:
                    raise ServiceError(
                        ErrorCode.INVALID_RANGE,
                        f"Dòng {r.get('__row_no')} có '{eff_part_col}' = {pv} nằm ngoài khoảng [{to_iso(norm_from)}, {to_iso(norm_to)}].",
                    )
        else:
            if not all_rows:
                raise ServiceError(
                    _ERR_INVALID_SCHEMA,
                    "Không thể tự suy khoảng REPLACE_RANGE từ lô dữ liệu rỗng; vui lòng truyền rõ range_from và range_to.",
                )
            non_null_vals: list[Any] = [v for v in part_vals if v is not None]
            norm_from = min(non_null_vals)
            norm_to = max(non_null_vals)

    resolved_parent_by_canon: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    delete_only_parent_canon: set[tuple[Any, ...]] = set()
    if internal_mode == "REPLACE_BY_PARENT_KEY":
        explicit_delete_only = _normalize_raw_parent_tuples(
            parent_delete_only_tuples,
            parent_key_specs,
            safe_table,
        )
        for norm_t, canon in explicit_delete_only:
            resolved_parent_by_canon.setdefault(canon, norm_t)
            delete_only_parent_canon.add(canon)

        base_parent_map = _normalize_parent_key_tuples(
            parent_key_tuples,
            all_rows,
            parent_key_specs,
            safe_table,
        )
        for canon, norm_t in base_parent_map.items():
            resolved_parent_by_canon.setdefault(canon, norm_t)

        if _cascade_delete_parent_keys:
            n_pks = len(parent_key_specs)
            for c_canon, c_raw in _cascade_delete_parent_keys.items():
                if c_canon in resolved_parent_by_canon:
                    delete_only_parent_canon.add(c_canon)
                elif len(c_raw) == n_pks:
                    norm_vals: list[Any] = []
                    valid_cascade = True
                    for idx, pspec in enumerate(parent_key_specs):
                        rv = c_raw[idx]
                        if _is_empty_key_value(rv):
                            valid_cascade = False
                            break
                        val, err_code, _ = _normalize_dataset_cell(rv, pspec)
                        if err_code is not None or _is_empty_key_value(val):
                            valid_cascade = False
                            break
                        norm_vals.append(val)
                    if valid_cascade:
                        norm_c_canon = tuple(
                            _canonical_key_value(norm_vals[i], parent_key_specs[i].data_type) for i in range(n_pks)
                        )
                        resolved_parent_by_canon.setdefault(norm_c_canon, tuple(norm_vals))
                        delete_only_parent_canon.add(norm_c_canon)

    inserted_rows = 0
    updated_rows = 0
    deleted_rows = 0
    skipped_stale = 0
    eff_in_chunk = min(chunk_size, _ORACLE_IN_CHUNK_LIMIT)

    if internal_mode == "APPEND":
        if strict_insert_conflict and key_specs and all_rows:
            seen_batch_keys: set[tuple[Any, ...]] = set()
            conflicts: list[tuple[Any, ...]] = []
            for offset in range(0, len(all_rows), eff_in_chunk):
                chunk = all_rows[offset : offset + eff_in_chunk]
                existing_active = _fetch_existing_state_for_chunk(
                    conn,
                    quoted_table,
                    key_specs,
                    chunk,
                    dialect,
                    include_lifecycle=include_lifecycle,
                    active_only=True,
                )
                for r in chunk:
                    kt = _canonical_key_tuple(r, key_specs)
                    if kt in existing_active or kt in seen_batch_keys:
                        conflicts.append(kt)
                    else:
                        seen_batch_keys.add(kt)
            if conflicts:
                preview = ", ".join(str(k) for k in conflicts[:10])
                raise ServiceError(
                    ErrorCode.INGEST_API_CONFLICT,
                    f"Trùng khóa nghiệp vụ khi INSERT ({len(conflicts)} khóa đã tồn tại): {preview}",
                    details={"conflicts": [list(k) for k in conflicts[:50]]},
                )
        inserted_rows = _insert_rows_chunked(
            conn,
            quoted_table,
            safe_cols,
            all_rows,
            batch_id=batch_id,
            ingested_at_bind=now_bind,
            dialect=dialect,
            chunk_size=chunk_size,
            include_lifecycle=include_lifecycle,
            col_write_on=col_write_on,
        )
        if _key_outcomes is not None and key_specs:
            for r in all_rows:
                _key_outcomes.mark_applied(_canonical_key_tuple(r, key_specs))

    elif internal_mode == "UPSERT":
        deduped_rows, intra_stale = (
            _dedup_rows_by_key(all_rows, key_specs, [k.col_name for k in key_specs], dedup)
            if all_rows
            else ([], 0)
        )
        skipped_stale += intra_stale
        for offset in range(0, len(deduped_rows), eff_in_chunk):
            chunk = deduped_rows[offset : offset + eff_in_chunk]
            existing_map = _fetch_existing_state_for_chunk(
                conn,
                quoted_table,
                key_specs,
                chunk,
                dialect,
                include_lifecycle=include_lifecycle,
            )

            to_insert: list[dict[str, Any]] = []
            to_update_active: list[dict[str, Any]] = []
            to_update_resurrect: list[dict[str, Any]] = []
            for r in chunk:
                kt = _canonical_key_tuple(r, key_specs)
                existing = existing_map.get(kt)
                if existing is not None:
                    existing_ev, existing_del = existing
                    if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                        skipped_stale += 1
                        if _key_outcomes is not None:
                            _key_outcomes.mark_skipped_stale(kt)
                    else:
                        if existing_del == "Y":
                            to_update_resurrect.append(r)
                        else:
                            to_update_active.append(r)
                        if _key_outcomes is not None:
                            _key_outcomes.mark_applied(kt)
                else:
                    to_insert.append(r)
                    if _key_outcomes is not None:
                        _key_outcomes.mark_applied(kt)

            if to_insert:
                inserted_rows += _insert_rows_chunked(
                    conn,
                    quoted_table,
                    safe_cols,
                    to_insert,
                    batch_id=batch_id,
                    ingested_at_bind=now_bind,
                    dialect=dialect,
                    chunk_size=eff_in_chunk,
                    include_lifecycle=include_lifecycle,
                    col_write_on=col_write_on,
                )
            if to_update_active:
                updated_rows += _update_rows_by_keys(
                    conn,
                    quoted_table,
                    safe_cols,
                    key_specs,
                    to_update_active,
                    batch_id=batch_id,
                    updated_at_bind=now_bind,
                    dialect=dialect,
                    include_lifecycle=include_lifecycle,
                    col_write_on=col_write_on,
                    active_only=True,
                )
            if to_update_resurrect:
                updated_rows += _update_rows_by_keys(
                    conn,
                    quoted_table,
                    safe_cols,
                    key_specs,
                    to_update_resurrect,
                    batch_id=batch_id,
                    updated_at_bind=now_bind,
                    dialect=dialect,
                    include_lifecycle=include_lifecycle,
                    col_write_on=col_write_on,
                    active_only=False,
                )

    elif internal_mode == "UPDATE":
        deduped_rows, intra_stale = (
            _dedup_rows_by_key(all_rows, key_specs, [k.col_name for k in key_specs], dedup)
            if all_rows
            else ([], 0)
        )
        skipped_stale += intra_stale
        for offset in range(0, len(deduped_rows), eff_in_chunk):
            chunk = deduped_rows[offset : offset + eff_in_chunk]
            existing_map = _fetch_existing_state_for_chunk(
                conn,
                quoted_table,
                key_specs,
                chunk,
                dialect,
                include_lifecycle=include_lifecycle,
            )
            to_update = []
            for r in chunk:
                kt = _canonical_key_tuple(r, key_specs)
                existing = existing_map.get(kt)
                if existing is None or existing[1] == "Y":
                    continue
                existing_ev, _ = existing
                if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                    skipped_stale += 1
                    if _key_outcomes is not None:
                        _key_outcomes.mark_skipped_stale(kt)
                else:
                    to_update.append(r)
                    if _key_outcomes is not None:
                        _key_outcomes.mark_applied(kt)
            if to_update:
                updated_rows += _update_rows_by_keys(
                    conn,
                    quoted_table,
                    safe_cols,
                    key_specs,
                    to_update,
                    batch_id=batch_id,
                    updated_at_bind=now_bind,
                    dialect=dialect,
                    include_lifecycle=include_lifecycle,
                    update_col_names=present_col_names,
                    col_write_on=col_write_on,
                    active_only=True,
                )

    elif internal_mode == "DELETE":
        deduped_rows, intra_stale = (
            _dedup_rows_by_key(all_rows, key_specs, [k.col_name for k in key_specs], dedup)
            if all_rows
            else ([], 0)
        )
        skipped_stale += intra_stale
        for offset in range(0, len(deduped_rows), eff_in_chunk):
            chunk = deduped_rows[offset : offset + eff_in_chunk]
            existing_map = _fetch_existing_state_for_chunk(
                conn,
                quoted_table,
                key_specs,
                chunk,
                dialect,
                include_lifecycle=include_lifecycle,
            )
            to_delete: list[dict[str, Any]] = []
            for r in chunk:
                kt = _canonical_key_tuple(r, key_specs)
                raw_kt = tuple(r.get(k.col_name) for k in key_specs)
                existing = existing_map.get(kt)
                if existing is None:
                    if _key_outcomes is not None:
                        _key_outcomes.mark_deleted(kt, raw_kt)
                    continue
                existing_ev, _ = existing
                if compare_event_version(r.get("__event_version"), existing_ev) < 0:
                    skipped_stale += 1
                    if _key_outcomes is not None:
                        _key_outcomes.mark_skipped_stale(kt)
                else:
                    to_delete.append(r)
                    if _key_outcomes is not None:
                        _key_outcomes.mark_deleted(kt, raw_kt)
            if to_delete:
                deleted_rows += _delete_rows_by_keys(
                    conn,
                    quoted_table,
                    key_specs,
                    to_delete,
                    batch_id=batch_id,
                    deleted_at_bind=now_bind,
                    dialect=dialect,
                    delete_policy=norm_delete_policy,
                    include_lifecycle=include_lifecycle,
                    existing_state=existing_map,
                )

    elif internal_mode == "ACTION_DRIVEN":
        if dedup == DedupPolicy.REJECT_DUPLICATE and key_specs and all_rows:
            _dedup_rows_by_key(all_rows, key_specs, [k.col_name for k in key_specs], dedup)

        # Gom theo wave bảo toàn đúng thứ tự khi cùng 1 khóa lặp lại (ví dụ INSERT rồi UPDATE/DELETE)
        wave_rows: list[dict[str, Any]] = []
        wave_keys: set[tuple[Any, ...]] = set()
        for r in all_rows:
            kt_opt = _canonical_key_tuple(r, key_specs) if key_specs else None
            if len(wave_rows) >= eff_in_chunk or (kt_opt is not None and kt_opt in wave_keys):
                w_ins, w_upd, w_del, w_stale = _execute_action_driven_wave(
                    conn,
                    quoted_table,
                    safe_cols,
                    key_specs,
                    wave_rows,
                    batch_id=batch_id,
                    now_bind=now_bind,
                    dialect=dialect,
                    delete_policy=norm_delete_policy,
                    include_lifecycle=include_lifecycle,
                    present_col_names=present_col_names,
                    key_outcomes=_key_outcomes,
                    col_write_on=col_write_on,
                    strict_insert_conflict=strict_insert_conflict,
                )
                inserted_rows += w_ins
                updated_rows += w_upd
                deleted_rows += w_del
                skipped_stale += w_stale
                wave_rows = []
                wave_keys = set()
            wave_rows.append(r)
            if kt_opt is not None:
                wave_keys.add(kt_opt)

        if wave_rows:
            w_ins, w_upd, w_del, w_stale = _execute_action_driven_wave(
                conn,
                quoted_table,
                safe_cols,
                key_specs,
                wave_rows,
                batch_id=batch_id,
                now_bind=now_bind,
                dialect=dialect,
                delete_policy=norm_delete_policy,
                include_lifecycle=include_lifecycle,
                present_col_names=present_col_names,
                key_outcomes=_key_outcomes,
                col_write_on=col_write_on,
                strict_insert_conflict=strict_insert_conflict,
            )
            inserted_rows += w_ins
            updated_rows += w_upd
            deleted_rows += w_del
            skipped_stale += w_stale

    elif internal_mode == "REPLACE_BY_PARENT_KEY":
        skip_parent_canon: set[tuple[Any, ...]] = (
            set(_skip_parent_key_tuples) if _skip_parent_key_tuples else set()
        )

        # 1. Lọc trước các dòng con thuộc khóa cha đã bị đánh dấu stale ở bước trước
        non_skipped_rows: list[dict[str, Any]] = []
        for r in all_rows:
            r_canon = _canonical_key_tuple(r, parent_key_specs)
            if r_canon in skip_parent_canon:
                skipped_stale += 1
            else:
                non_skipped_rows.append(r)

        # 2. Chống ghi đè ngược (out-of-order) khi các dòng con có mang __EVENT_VERSION
        incoming_ver_by_parent: dict[tuple[Any, ...], str] = {}
        for r in non_skipped_rows:
            r_canon = _canonical_key_tuple(r, parent_key_specs)
            if r_canon in delete_only_parent_canon:
                continue
            r_ev = _normalize_event_version(r.get("__event_version"))
            if r_ev is None:
                continue
            prev_ev = incoming_ver_by_parent.get(r_canon)
            if prev_ev is None or compare_event_version(r_ev, prev_ev) > 0:
                incoming_ver_by_parent[r_canon] = r_ev

        stale_by_child_ver: set[tuple[Any, ...]] = set()
        if include_lifecycle and incoming_ver_by_parent:
            ver_check_tuples = [resolved_parent_by_canon[c] for c in incoming_ver_by_parent]
            existing_active_map: dict[tuple[Any, ...], tuple[str | None, str]] = {}
            for offset in range(0, len(ver_check_tuples), eff_in_chunk):
                chunk_raw = ver_check_tuples[offset : offset + eff_in_chunk]
                chunk_state = _fetch_existing_state_for_tuples(
                    conn,
                    quoted_table,
                    parent_key_specs,
                    chunk_raw,
                    dialect,
                    include_lifecycle=True,
                    active_only=True,
                )
                for c_key, (c_ev, c_del) in chunk_state.items():
                    _merge_existing_state_entry(existing_active_map, c_key, c_ev, c_del)

            for c_canon, in_ev in incoming_ver_by_parent.items():
                ex = existing_active_map.get(c_canon)
                if ex is not None:
                    ex_ev, _ = ex
                    if compare_event_version(in_ev, ex_ev) < 0:
                        stale_by_child_ver.add(c_canon)
                        skip_parent_canon.add(c_canon)
                        if _key_outcomes is not None:
                            _key_outcomes.mark_skipped_stale(c_canon)

        # 3. Xác định tập khóa cha cần xóa và các dòng con thực sự được chèn mới (không chèn cho cha DELETE/stale)
        tuples_to_delete: list[tuple[Any, ...]] = [
            raw_t for canon, raw_t in resolved_parent_by_canon.items() if canon not in skip_parent_canon
        ]
        rows_to_insert: list[dict[str, Any]] = []
        for r in non_skipped_rows:
            r_canon = _canonical_key_tuple(r, parent_key_specs)
            if r_canon in stale_by_child_ver:
                skipped_stale += 1
                continue
            if r_canon in delete_only_parent_canon:
                continue
            rows_to_insert.append(r)

        if _key_outcomes is not None:
            for canon, raw_t in resolved_parent_by_canon.items():
                if canon in skip_parent_canon:
                    _key_outcomes.mark_skipped_stale(canon)
                elif canon in delete_only_parent_canon:
                    _key_outcomes.mark_deleted(canon, raw_t)
                else:
                    _key_outcomes.mark_applied(canon)

        if tuples_to_delete:
            deleted_rows = _delete_rows_by_parent_keys(
                conn,
                quoted_table,
                parent_key_specs,
                tuples_to_delete,
                batch_id=batch_id,
                deleted_at_bind=now_bind,
                dialect=dialect,
                delete_policy=norm_delete_policy,
                include_lifecycle=include_lifecycle,
                chunk_size=eff_in_chunk,
            )
        if rows_to_insert:
            inserted_rows = _insert_rows_chunked(
                conn,
                quoted_table,
                safe_cols,
                rows_to_insert,
                batch_id=batch_id,
                ingested_at_bind=now_bind,
                dialect=dialect,
                chunk_size=chunk_size,
                include_lifecycle=include_lifecycle,
                col_write_on=col_write_on,
            )

    elif internal_mode == "REPLACE_RANGE":
        assert part_spec is not None and eff_part_col is not None
        quoted_part = quote_identifier(eff_part_col, dialect)
        del_cond = f"{quoted_part} >= :p_from AND {quoted_part} <= :p_to"
        del_stmt = text(f"DELETE FROM {quoted_table} WHERE {del_cond}")
        del_res = conn.execute(
            del_stmt,
            {
                "p_from": adapt_dataset_bind_value(norm_from, str(part_spec.data_type), dialect),
                "p_to": adapt_dataset_bind_value(norm_to, str(part_spec.data_type), dialect),
            },
        )
        deleted_rows = max(0, int(del_res.rowcount or 0))
        inserted_rows = _insert_rows_chunked(
            conn,
            quoted_table,
            safe_cols,
            all_rows,
            batch_id=batch_id,
            ingested_at_bind=now_bind,
            dialect=dialect,
            chunk_size=chunk_size,
            include_lifecycle=include_lifecycle,
        )

    elif internal_mode == "TRUNCATE_LOAD":
        # Dùng DELETE thay vì TRUNCATE DDL để đảm bảo tự động rollback trên cả SQLite và Oracle nếu INSERT lỗi
        del_res = conn.execute(text(f"DELETE FROM {quoted_table}"))
        deleted_rows = max(0, int(del_res.rowcount or 0))
        inserted_rows = _insert_rows_chunked(
            conn,
            quoted_table,
            safe_cols,
            all_rows,
            batch_id=batch_id,
            ingested_at_bind=now_bind,
            dialect=dialect,
            chunk_size=chunk_size,
            include_lifecycle=include_lifecycle,
        )

    return IngestWriteSummary(
        table_name=safe_table,
        batch_id=int(batch_id),
        write_mode=summary_mode,
        total_rows=total_incoming,
        inserted_rows=inserted_rows,
        updated_rows=updated_rows,
        deleted_rows=deleted_rows,
        rejected_rows=0,
        skipped_stale=skipped_stale,
        range_from=to_iso(norm_from) if norm_from is not None else None,
        range_to=to_iso(norm_to) if norm_to is not None else None,
    )


def _should_pre_ensure_lifecycle(conn_or_engine: Engine | Connection) -> bool:
    """Chỉ chạy DDL ensure_dataset_lifecycle_columns khi KHÔNG nằm trong transaction (an toàn Oracle DB-002)."""
    if isinstance(conn_or_engine, Engine):
        return True
    return not conn_or_engine.in_transaction()


def write_dataframe_to_dataset(
    conn_or_engine: Engine | Connection,
    table_name: str,
    columns: Sequence[DatasetColSpec],
    df: pl.DataFrame,
    *,
    batch_id: int,
    write_mode: WriteModeInput | Literal["INSERT", "UPDATE"] | str = WriteMode.APPEND,
    business_keys: Sequence[str] | None = None,
    dedup_policy: DedupPolicyInput | str = DedupPolicy.LAST_WINS,
    partition_col: str | None = None,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    ingested_at: datetime | None = None,
    chunk_size: int = 1000,
    already_prepared: bool = False,
    parent_keys: Sequence[str] | None = None,
    parent_key_tuples: Sequence[tuple[Any, ...]] | None = None,
    parent_delete_only_tuples: Sequence[tuple[Any, ...]] | None = None,
    row_actions: Sequence[str] | None = None,
    event_versions: Sequence[str | None] | None = None,
    delete_policy: Literal["SOFT_DELETE", "HARD_DELETE"] = "SOFT_DELETE",
    row_present_cols: Sequence[set[str]] | None = None,
    col_write_on: Mapping[str, str] | None = None,
    strict_insert_conflict: bool = False,
) -> IngestWriteSummary:
    """Ghi DataFrame vào bảng vật lý RECON_DS_<CODE> trong 1 DB transaction nguyên tử."""
    safe_table = _safe_table_name(table_name)
    internal_mode, _ = _resolve_internal_and_summary_mode(write_mode)

    needs_lifecycle = (
        internal_mode in ("DELETE", "UPDATE", "ACTION_DRIVEN", "REPLACE_BY_PARENT_KEY")
        or event_versions is not None
    )
    if needs_lifecycle and _should_pre_ensure_lifecycle(conn_or_engine):
        ensure_dataset_lifecycle_columns(conn_or_engine, safe_table)

    with _atomic_tx(conn_or_engine) as conn:
        return _write_dataframe_on_conn(
            conn,
            safe_table,
            columns,
            df,
            batch_id=batch_id,
            write_mode=write_mode,
            business_keys=business_keys,
            dedup_policy=dedup_policy,
            partition_col=partition_col,
            range_from=range_from,
            range_to=range_to,
            ingested_at=ingested_at,
            chunk_size=chunk_size,
            already_prepared=already_prepared,
            parent_keys=parent_keys,
            parent_key_tuples=parent_key_tuples,
            parent_delete_only_tuples=parent_delete_only_tuples,
            row_actions=row_actions,
            event_versions=event_versions,
            delete_policy=delete_policy,
            row_present_cols=row_present_cols,
            col_write_on=col_write_on,
            strict_insert_conflict=strict_insert_conflict,
        )


def execute_multi_target_write(
    conn_or_engine: Engine | Connection,
    specs: Sequence[MultiTargetWriteSpec],
    *,
    ingested_at: datetime | None = None,
    chunk_size: int = 500,
) -> MultiTargetWriteResult:
    """Thực thi ghi nguyên tử đa bảng (Cha–Con) theo thứ tự step_order trong DUY NHẤT 1 DB transaction.

    - Kiểm tra tên bảng RECON_DS_* cho mọi đích trước khi chạm DB.
    - Bổ sung cột vòng đời mềm (ensure_dataset_lifecycle_columns) TRƯỚC khi mở transaction (DB-002 / Oracle).
    - Nếu bất kỳ bảng nào (ví dụ Con ở bước 2) phát sinh lỗi, toàn bộ giao dịch (gồm cả Cha ở bước 1) tự rollback.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size phải >= 1.")

    ordered_specs = sorted(specs, key=lambda s: s.step_order)
    unique_tables: list[str] = []
    seen_tables: set[str] = set()
    for spec in ordered_specs:
        safe_tbl = validate_dataset_table_name(spec.table_name)
        if safe_tbl not in seen_tables:
            seen_tables.add(safe_tbl)
            unique_tables.append(safe_tbl)

    if _should_pre_ensure_lifecycle(conn_or_engine):
        for tbl in unique_tables:
            ensure_dataset_lifecycle_columns(conn_or_engine, tbl)

    now_dt = ingested_at if ingested_at is not None else utc_now_naive()
    per_target: list[tuple[str, IngestWriteSummary]] = []
    total_received = 0
    total_inserted = 0
    total_updated = 0
    total_deleted = 0
    total_skipped_stale = 0

    with _atomic_tx(conn_or_engine) as conn:
        stale_by_order: dict[int, set[tuple[Any, ...]]] = {}
        deleted_by_order: dict[int, dict[tuple[Any, ...], tuple[Any, ...]]] = {}

        for spec in ordered_specs:
            earlier_stale: set[tuple[Any, ...]] = set()
            earlier_deleted: dict[tuple[Any, ...], tuple[Any, ...]] = {}
            for prev_order, s_keys in stale_by_order.items():
                if prev_order < spec.step_order:
                    earlier_stale.update(s_keys)
            for prev_order, d_keys in deleted_by_order.items():
                if prev_order < spec.step_order:
                    earlier_deleted.update(d_keys)

            step_outcomes = _StepKeyOutcomes()
            internal_mode, _ = _resolve_internal_and_summary_mode(spec.write_mode)
            summary = _write_dataframe_on_conn(
                conn,
                spec.table_name,
                spec.columns,
                spec.df,
                batch_id=spec.batch_id,
                write_mode=spec.write_mode,
                business_keys=spec.business_keys,
                dedup_policy=spec.dedup_policy,
                ingested_at=now_dt,
                chunk_size=chunk_size,
                parent_keys=spec.parent_keys,
                parent_key_tuples=spec.parent_key_tuples,
                parent_delete_only_tuples=spec.parent_delete_only_tuples,
                row_actions=spec.row_actions,
                event_versions=spec.event_versions,
                delete_policy=spec.delete_policy,
                _skip_parent_key_tuples=(
                    earlier_stale if internal_mode == "REPLACE_BY_PARENT_KEY" and earlier_stale else None
                ),
                _cascade_delete_parent_keys=(
                    earlier_deleted if internal_mode == "REPLACE_BY_PARENT_KEY" and earlier_deleted else None
                ),
                _key_outcomes=step_outcomes,
            )
            if step_outcomes.skipped_stale_keys:
                stale_by_order.setdefault(spec.step_order, set()).update(step_outcomes.skipped_stale_keys)
            if step_outcomes.deleted_keys:
                deleted_by_order.setdefault(spec.step_order, {}).update(step_outcomes.deleted_keys)

            per_target.append((spec.target_name, summary))
            total_received += summary.total_rows
            total_inserted += summary.inserted_rows
            total_updated += summary.updated_rows
            total_deleted += summary.deleted_rows
            total_skipped_stale += summary.skipped_stale

    return MultiTargetWriteResult(
        per_target=per_target,
        total_received=total_received,
        total_inserted=total_inserted,
        total_updated=total_updated,
        total_deleted=total_deleted,
        total_skipped_stale=total_skipped_stale,
    )


def delete_batch_rows(
    conn_or_engine: Engine | Connection,
    table_name: str,
    batch_id: int,
) -> int:
    """Xóa toàn bộ các dòng thuộc một đợt nạp (__BATCH_ID) phục vụ Rollback đợt nạp APPEND."""
    safe_table = _safe_table_name(table_name)
    dialect = resolve_conn_dialect_name(conn_or_engine)
    quoted_table = quote_identifier(safe_table, dialect)
    quoted_batch_col = quote_identifier("__BATCH_ID", dialect)
    cond = f"{quoted_batch_col} = :b_id"
    stmt = text(f"DELETE FROM {quoted_table} WHERE {cond}")

    with _atomic_tx(conn_or_engine) as conn:
        res = conn.execute(stmt, {"b_id": int(batch_id)})
        return max(0, int(res.rowcount or 0))
