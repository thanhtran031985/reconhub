"""Engine đọc file bảng biểu, chuẩn hóa kiểu Polars/Decimal và ghi nguyên tử 4 chế độ vào RECON_DS_<CODE>."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy import Connection, Engine, text

from app.core.time import to_iso, utc_now_naive
from app.db.dialect import adapt_dataset_bind_value, resolve_conn_dialect_name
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
    try:
        return validate_dataset_table_name(table_name)
    except ValueError as exc:
        raise ServiceError(_ERR_INVALID_SCHEMA, str(exc)) from exc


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


def _canonical_key_tuple(row: dict[str, Any], key_specs: Sequence[DatasetColSpec]) -> tuple[Any, ...]:
    return tuple(_canonical_key_value(row.get(spec.col_name), spec.data_type) for spec in key_specs)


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
) -> int:
    if not rows:
        return 0

    sys_cols = [
        quote_identifier("__BATCH_ID", dialect),
        quote_identifier("__ROW_NO", dialect),
        quote_identifier("__INGESTED_AT", dialect),
        quote_identifier("__UPDATED_AT", dialect),
    ]
    biz_cols = [quote_identifier(c.col_name, dialect) for c in safe_cols]
    all_cols_sql = ", ".join(sys_cols + biz_cols)

    bind_placeholders = [":sb_id", ":sr_no", ":si_at", ":su_at"] + [f":b{i}" for i in range(len(safe_cols))]
    vals_sql = ", ".join(bind_placeholders)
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
            for idx, col in enumerate(safe_cols):
                params[f"b{idx}"] = adapt_dataset_bind_value(r.get(col.col_name), str(col.data_type), dialect)
            payload.append(params)
        conn.execute(insert_stmt, payload)
        inserted += len(chunk)
    return inserted


def _fetch_existing_keys_for_chunk(
    conn: Connection,
    quoted_table: str,
    key_specs: Sequence[DatasetColSpec],
    chunk_rows: Sequence[dict[str, Any]],
    dialect: str,
) -> set[tuple[Any, ...]]:
    """Truy vấn 1 lần cho cả chunk để tìm các khóa nghiệp vụ đã tồn tại trong bảng (0 N+1 query)."""
    if not chunk_rows:
        return set()

    quoted_keys = [quote_identifier(k.col_name, dialect) for k in key_specs]
    select_cols_sql = ", ".join(quoted_keys)
    binds: dict[str, Any] = {}

    if len(key_specs) == 1:
        kspec = key_specs[0]
        placeholders: list[str] = []
        for r_idx, row in enumerate(chunk_rows):
            pname = f"p{r_idx}"
            placeholders.append(f":{pname}")
            binds[pname] = adapt_dataset_bind_value(row.get(kspec.col_name), str(kspec.data_type), dialect)
        in_list_sql = ", ".join(placeholders)
        cond_sql = f"{quoted_keys[0]} IN ({in_list_sql})"
    else:
        tuple_cols_sql = ", ".join(quoted_keys)
        tuple_groups: list[str] = []
        for r_idx, row in enumerate(chunk_rows):
            inner: list[str] = []
            for k_idx, kspec in enumerate(key_specs):
                pname = f"p{r_idx}_{k_idx}"
                inner.append(f":{pname}")
                binds[pname] = adapt_dataset_bind_value(row.get(kspec.col_name), str(kspec.data_type), dialect)
            tuple_groups.append(f"({', '.join(inner)})")
        cond_sql = f"({tuple_cols_sql}) IN ({', '.join(tuple_groups)})"

    query = text(f"SELECT {select_cols_sql} FROM {quoted_table} WHERE {cond_sql}")
    db_rows = conn.execute(query, binds).fetchall()

    existing: set[tuple[Any, ...]] = set()
    for db_r in db_rows:
        canon = tuple(_canonical_key_value(db_r[idx], kspec.data_type) for idx, kspec in enumerate(key_specs))
        existing.add(canon)
    return existing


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
) -> int:
    if not rows_to_update:
        return 0

    key_names = {k.col_name for k in key_specs}
    non_key_specs = [c for c in safe_cols if c.col_name not in key_names]

    set_parts: list[str] = [
        f"{quote_identifier('__BATCH_ID', dialect)} = :sb_id",
        f"{quote_identifier('__ROW_NO', dialect)} = :sr_no",
        f"{quote_identifier('__UPDATED_AT', dialect)} = :su_at",
    ]
    for idx, col in enumerate(non_key_specs):
        set_parts.append(f"{quote_identifier(col.col_name, dialect)} = :u{idx}")

    where_parts = [f"{quote_identifier(k.col_name, dialect)} = :wk{idx}" for idx, k in enumerate(key_specs)]
    set_clause = ", ".join(set_parts)
    where_clause = " AND ".join(where_parts)
    update_stmt = text(f"UPDATE {quoted_table} SET {set_clause} WHERE {where_clause}")

    payload: list[dict[str, Any]] = []
    for r in rows_to_update:
        params: dict[str, Any] = {
            "sb_id": int(batch_id),
            "sr_no": int(r.get("__row_no", 1)),
            "su_at": updated_at_bind,
        }
        for idx, col in enumerate(non_key_specs):
            params[f"u{idx}"] = adapt_dataset_bind_value(r.get(col.col_name), str(col.data_type), dialect)
        for idx, kspec in enumerate(key_specs):
            params[f"wk{idx}"] = adapt_dataset_bind_value(r.get(kspec.col_name), str(kspec.data_type), dialect)
        payload.append(params)

    conn.execute(update_stmt, payload)
    return len(rows_to_update)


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


def write_dataframe_to_dataset(
    conn_or_engine: Engine | Connection,
    table_name: str,
    columns: Sequence[DatasetColSpec],
    df: pl.DataFrame,
    *,
    batch_id: int,
    write_mode: WriteModeInput = WriteMode.APPEND,
    business_keys: Sequence[str] | None = None,
    dedup_policy: DedupPolicyInput = DedupPolicy.LAST_WINS,
    partition_col: str | None = None,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    ingested_at: datetime | None = None,
    chunk_size: int = 1000,
    already_prepared: bool = False,
) -> IngestWriteSummary:
    """Ghi DataFrame vào bảng vật lý RECON_DS_<CODE> theo 4 chế độ trong 1 DB transaction nguyên tử."""
    if chunk_size < 1:
        raise ValueError("chunk_size phải >= 1.")

    safe_table = _safe_table_name(table_name)
    safe_cols = _safe_col_specs(columns)
    col_map = {c.col_name: c for c in safe_cols}
    mode = WriteMode(str(write_mode))
    dedup = DedupPolicy(str(dedup_policy))
    dialect = resolve_conn_dialect_name(conn_or_engine)
    quoted_table = quote_identifier(safe_table, dialect)

    if already_prepared:
        all_rows = _extract_prepared_rows(df, safe_cols, safe_table)
    else:
        # Chuẩn hóa & xác thực toàn bộ dòng dữ liệu trước khi mở transaction ghi
        valid_df, row_errors, rejected_count, missing_req_cols = validate_and_prepare_dataset_df(df, safe_cols)
        if missing_req_cols or rejected_count > 0:
            first_msg = row_errors[0].message if row_errors else f"Thiếu cột bắt buộc: {', '.join(missing_req_cols)}"
            raise ServiceError(
                _ERR_INVALID_SCHEMA,
                f"Dữ liệu nạp vào bảng '{safe_table}' không hợp lệ ({rejected_count} dòng lỗi): {first_msg}",
                details={"errors": [e.model_dump() for e in row_errors], "missing_columns": missing_req_cols},
            )
        all_rows = valid_df.to_dicts()

    total_incoming = len(all_rows)
    now_dt = ingested_at if ingested_at is not None else utc_now_naive()
    now_bind = adapt_dataset_bind_value(now_dt, "DATETIME", dialect)

    # Kiểm tra cấu hình đặc thù theo từng WRITE_MODE trước khi ghi
    eff_bks = list(business_keys) if business_keys is not None else [c.col_name for c in safe_cols if c.is_business_key]
    key_specs: list[DatasetColSpec] = []
    if mode == WriteMode.UPSERT:
        if not eff_bks:
            raise ServiceError(
                _ERR_INVALID_SCHEMA,
                f"Chế độ UPSERT trên bảng '{safe_table}' yêu cầu khai báo BUSINESS_KEYS.",
            )
        for bk in eff_bks:
            if bk not in col_map:
                raise ServiceError(_ERR_INVALID_SCHEMA, f"Khóa nghiệp vụ '{bk}' không tồn tại trong cấu trúc cột.")
            key_specs.append(col_map[bk])

    eff_part_col = partition_col.strip() if partition_col and partition_col.strip() else None
    part_spec: DatasetColSpec | None = None
    norm_from: Any = None
    norm_to: Any = None

    if mode == WriteMode.REPLACE_RANGE:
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

    # Khử trùng nội bộ lô cho chế độ UPSERT trước khi chạm DB
    deduped_rows = all_rows
    if mode == WriteMode.UPSERT and all_rows:
        seen_positions: dict[tuple[Any, ...], int] = {}
        dup_errors: list[IngestRowError] = []
        unique_list: list[dict[str, Any]] = []

        for r in all_rows:
            kt = _canonical_key_tuple(r, key_specs)
            if any(part is None for part in kt):
                raise ServiceError(
                    _ERR_INVALID_SCHEMA,
                    f"Dòng {r.get('__row_no')} có giá trị rỗng trên khóa nghiệp vụ.",
                )
            if kt in seen_positions:
                if dedup == DedupPolicy.REJECT_DUPLICATE:
                    dup_errors.append(
                        IngestRowError(
                            row_no=int(r.get("__row_no", 0)),
                            col_name=",".join(eff_bks),
                            error_code="DUPLICATE_KEY",
                            message=f"Trùng khóa nghiệp vụ {kt} trong cùng lô nạp.",
                        )
                    )
                else:
                    # LAST_WINS: ghi đè vị trí đã thấy bằng bản ghi mới nhất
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
        deduped_rows = unique_list

    inserted_rows = 0
    updated_rows = 0
    deleted_rows = 0

    with _atomic_tx(conn_or_engine) as conn:
        if mode == WriteMode.APPEND:
            inserted_rows = _insert_rows_chunked(
                conn,
                quoted_table,
                safe_cols,
                all_rows,
                batch_id=batch_id,
                ingested_at_bind=now_bind,
                dialect=dialect,
                chunk_size=chunk_size,
            )

        elif mode == WriteMode.UPSERT:
            # Giới hạn chunk truy vấn IN <= 1000 để tương thích giới hạn biểu thức IN của Oracle
            eff_upsert_chunk = min(chunk_size, 1000)
            for offset in range(0, len(deduped_rows), eff_upsert_chunk):
                chunk = deduped_rows[offset : offset + eff_upsert_chunk]
                existing_keys = _fetch_existing_keys_for_chunk(conn, quoted_table, key_specs, chunk, dialect)

                to_insert: list[dict[str, Any]] = []
                to_update: list[dict[str, Any]] = []
                for r in chunk:
                    if _canonical_key_tuple(r, key_specs) in existing_keys:
                        to_update.append(r)
                    else:
                        to_insert.append(r)

                if to_insert:
                    inserted_rows += _insert_rows_chunked(
                        conn,
                        quoted_table,
                        safe_cols,
                        to_insert,
                        batch_id=batch_id,
                        ingested_at_bind=now_bind,
                        dialect=dialect,
                        chunk_size=eff_upsert_chunk,
                    )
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
                    )

        elif mode == WriteMode.REPLACE_RANGE:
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
            )

        elif mode == WriteMode.TRUNCATE_LOAD:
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
            )

    return IngestWriteSummary(
        table_name=safe_table,
        batch_id=int(batch_id),
        write_mode=mode,
        total_rows=total_incoming,
        inserted_rows=inserted_rows,
        updated_rows=updated_rows,
        deleted_rows=deleted_rows,
        rejected_rows=0,
        range_from=to_iso(norm_from) if norm_from is not None else None,
        range_to=to_iso(norm_to) if norm_to is not None else None,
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
