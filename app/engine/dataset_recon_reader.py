"""Đọc dữ liệu từ bảng Dataset nội bộ RECON_DS_<CODE> sang Polars DataFrame string-first cho engine đối soát."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import polars as pl
from sqlalchemy import Connection, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.db.engine import get_recon_engine
from app.engine.sql_dialect import quote_identifier
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.template_config import TemplateConfig

DATASET_TABLE_RE = re.compile(r"^RECON_DS_[A-Z][A-Z0-9_]{0,20}$")
DATASET_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,20}$")


def validate_dataset_table_name(table_name: str) -> str:
    """Xác thực nghiêm ngặt tên bảng Dataset phải bắt đầu bằng RECON_DS_ và đúng chuẩn định danh."""
    clean = str(table_name or "").strip().upper()
    if not DATASET_TABLE_RE.match(clean):
        raise ServiceError(
            ErrorCode.SQL_NOT_ALLOWED,
            f"Tên bảng Dataset không hợp lệ hoặc không được phép truy cập: '{table_name}'.",
        )
    return clean


def extract_dataset_ref(
    params_dict: dict[str, Any] | None,
    *,
    dataset_id: int | None = None,
    dataset_code: str | None = None,
    dataset_table: str | None = None,
) -> tuple[int | None, str | None, str | None] | None:
    """Trích xuất tham chiếu Dataset từ trường trực tiếp hoặc từ PARAMS_JSON."""
    extra = params_dict if isinstance(params_dict, dict) else {}
    raw_id = dataset_id if dataset_id is not None else extra.get("dataset_id", extra.get("input_dataset_id"))
    raw_code = dataset_code if dataset_code is not None else extra.get("dataset_code")
    raw_tbl = dataset_table if dataset_table is not None else extra.get("dataset_table")

    ds_id = int(raw_id) if raw_id is not None and str(raw_id).strip() != "" else None
    ds_code = str(raw_code).strip() if raw_code is not None and str(raw_code).strip() != "" else None
    ds_tbl = str(raw_tbl).strip() if raw_tbl is not None and str(raw_tbl).strip() != "" else None

    if ds_id is None and ds_code is None and ds_tbl is None:
        return None
    return ds_id, ds_code, ds_tbl


def _find_physical_table_name(conn: Connection, target_upper: str) -> str | None:
    """Tìm tên bảng vật lý thực tế (không phân biệt hoa thường) trong RECON_APP."""
    inspector = inspect(conn)
    for t_name in inspector.get_table_names():
        if str(t_name).upper() == target_upper:
            return str(t_name)
    return None


def resolve_dataset_input_meta(
    conn: Connection,
    *,
    dataset_id: int | None = None,
    dataset_code: str | None = None,
    dataset_table: str | None = None,
) -> dict[str, Any]:
    """Phân giải và kiểm tra tính hợp lệ/active của bảng Dataset đầu vào cho Recon Run."""
    resolved_id: int | None = None
    resolved_code: str | None = None
    resolved_table: str | None = None
    row_count_cached: int | None = None

    if dataset_id is not None:
        try:
            row = (
                conn.execute(
                    text(
                        "SELECT ID, CODE, TABLE_NAME, IS_ACTIVE, ROW_COUNT_CACHED "
                        "FROM RECON_DATASET WHERE ID = :ds_id"
                    ),
                    {"ds_id": int(dataset_id)},
                )
                .mappings()
                .first()
            )
        except SQLAlchemyError as exc:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy Dataset id={dataset_id}.") from exc

        if row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy Dataset với id {dataset_id}.")
        if str(row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Dataset '{row['CODE']}' đang bị vô hiệu hóa.")
        resolved_id = int(row["ID"])
        resolved_code = str(row["CODE"]).strip().upper()
        resolved_table = validate_dataset_table_name(str(row["TABLE_NAME"]))
        row_count_cached = int(row["ROW_COUNT_CACHED"]) if row["ROW_COUNT_CACHED"] is not None else None

    elif dataset_code is not None and dataset_code.strip():
        clean_code = dataset_code.strip().upper()
        if clean_code.startswith("RECON_DS_"):
            dataset_table = clean_code
        else:
            if not DATASET_CODE_RE.match(clean_code):
                raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Mã Dataset không hợp lệ: '{dataset_code}'.")
            resolved_code = clean_code
            try:
                row = (
                    conn.execute(
                        text(
                            "SELECT ID, CODE, TABLE_NAME, IS_ACTIVE, ROW_COUNT_CACHED "
                            "FROM RECON_DATASET WHERE UPPER(CODE) = :code"
                        ),
                        {"code": clean_code},
                    )
                    .mappings()
                    .first()
                )
            except SQLAlchemyError:
                row = None

            if row is not None:
                if str(row["IS_ACTIVE"]).upper() != "Y":
                    raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Dataset '{clean_code}' đang bị vô hiệu hóa.")
                resolved_id = int(row["ID"])
                resolved_table = validate_dataset_table_name(str(row["TABLE_NAME"]))
                row_count_cached = int(row["ROW_COUNT_CACHED"]) if row["ROW_COUNT_CACHED"] is not None else None
            else:
                resolved_table = validate_dataset_table_name(f"RECON_DS_{clean_code}")

    if resolved_table is None:
        if not dataset_table or not dataset_table.strip():
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Chưa chỉ định bảng Dataset đầu vào.")
        resolved_table = validate_dataset_table_name(dataset_table)
        try:
            row = (
                conn.execute(
                    text(
                        "SELECT ID, CODE, TABLE_NAME, IS_ACTIVE, ROW_COUNT_CACHED "
                        "FROM RECON_DATASET WHERE UPPER(TABLE_NAME) = :tbl"
                    ),
                    {"tbl": resolved_table},
                )
                .mappings()
                .first()
            )
        except SQLAlchemyError:
            row = None

        if row is not None:
            if str(row["IS_ACTIVE"]).upper() != "Y":
                raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Dataset '{resolved_table}' đang bị vô hiệu hóa.")
            resolved_id = int(row["ID"])
            resolved_code = str(row["CODE"]).strip().upper()
            row_count_cached = int(row["ROW_COUNT_CACHED"]) if row["ROW_COUNT_CACHED"] is not None else None

    phys_name = _find_physical_table_name(conn, resolved_table)
    if phys_name is None:
        raise ServiceError(ErrorCode.TABLE_NOT_FOUND, f"Không tìm thấy bảng dữ liệu Dataset '{resolved_table}'.")

    return {
        "dataset_id": resolved_id,
        "dataset_code": resolved_code,
        "dataset_table": resolved_table,
        "physical_table": phys_name,
        "row_count_cached": row_count_cached,
    }


def format_dataset_cell_as_str(val: Any) -> str | None:
    """Chuyển giá trị ô DB sang chuỗi chuẩn (không mất độ chính xác Decimal, không sinh ký hiệu khoa học)."""
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if isinstance(val, bool):
        return "1" if val else "0"
    if isinstance(val, Decimal):
        text_val = format(val, "f")
        if "." in text_val:
            text_val = text_val.rstrip("0").rstrip(".")
        return text_val or "0"
    if isinstance(val, datetime):
        return val.isoformat(sep=" ") if val.microsecond else val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, float):
        text_val = format(Decimal(str(val)), "f")
        if "." in text_val:
            text_val = text_val.rstrip("0").rstrip(".")
        return text_val or "0"
    return str(val)


def _norm_col_key(name: str) -> str:
    nfc = unicodedata.normalize("NFC", str(name or ""))
    return re.sub(r"\s+", " ", nfc.strip()).lower()


def prepare_dataset_df_for_template(
    df: pl.DataFrame,
    config: TemplateConfig,
    col_labels: dict[str, str] | None = None,
) -> pl.DataFrame:
    """Ánh xạ tên cột Dataset sang tiêu đề kỳ vọng của TemplateConfig (hỗ trợ cả tên trường logic, cột DB và nhãn)."""
    if df.columns == ["__row_no"]:
        return df

    labels_by_upper = {k.upper(): v for k, v in (col_labels or {}).items() if v}
    norm_to_actual: dict[str, str] = {}
    for col in df.columns:
        if col == "__row_no":
            continue
        norm_to_actual.setdefault(_norm_col_key(col), col)
        lbl = labels_by_upper.get(col.upper())
        if lbl:
            norm_to_actual.setdefault(_norm_col_key(lbl), col)

    rename_map: dict[str, str] = {}
    used_sources: set[str] = set()
    used_targets: set[str] = set(df.columns)

    for f in config.fields:
        candidates: list[str] = []
        if f.excel:
            candidates.append(f.excel)
        candidates.extend(f.excel_aliases)
        candidates.append(f.name)
        if f.db:
            candidates.append(f.db)
        if f.label:
            candidates.append(f.label)

        matched_col: str | None = None
        for cand in candidates:
            actual = norm_to_actual.get(_norm_col_key(cand))
            if actual is not None and actual not in used_sources:
                matched_col = actual
                break

        if matched_col is None:
            continue

        used_sources.add(matched_col)
        target_name = f.excel or f.name
        if target_name != matched_col and target_name not in (used_targets - {matched_col}):
            rename_map[matched_col] = target_name
            used_targets.discard(matched_col)
            used_targets.add(target_name)

    return df.rename(rename_map) if rename_map else df


def read_dataset_for_recon(
    table_name: str,
    *,
    config: TemplateConfig | None = None,
    engine: Engine | None = None,
    max_rows: int = 1_000_000,
) -> pl.DataFrame:
    """Đọc dữ liệu từ bảng Dataset RECON_DS_<CODE> sang Polars DataFrame string-first kèm __row_no."""
    safe_table = validate_dataset_table_name(table_name)
    eng = engine or get_recon_engine()

    with eng.connect() as conn:
        meta = resolve_dataset_input_meta(conn, dataset_table=safe_table)
        phys_table = str(meta["physical_table"])

        col_labels: dict[str, str] = {}
        if meta["dataset_id"] is not None:
            try:
                lbl_rows = conn.execute(
                    text("SELECT COL_NAME, LABEL FROM RECON_DATASET_COL WHERE DATASET_ID = :ds_id"),
                    {"ds_id": int(meta["dataset_id"])},
                ).fetchall()
                col_labels = {str(r[0]).upper(): str(r[1]) for r in lbl_rows if r[0] and r[1]}
            except SQLAlchemyError:
                col_labels = {}

        inspector = inspect(conn)
        phys_cols = inspector.get_columns(phys_table)
        upper_to_phys = {str(c["name"]).upper(): str(c["name"]) for c in phys_cols}

        id_col = upper_to_phys.get("__ID")
        row_no_col = upper_to_phys.get("__ROW_NO")
        business_cols = [str(c["name"]) for c in phys_cols if not str(c["name"]).startswith("__")]

        select_parts: list[str] = []
        if id_col:
            select_parts.append(f'{quote_identifier(id_col)} AS "__SRC_ID"')
        if row_no_col:
            select_parts.append(f'{quote_identifier(row_no_col)} AS "__SRC_ROW_NO"')
        for bc in business_cols:
            select_parts.append(quote_identifier(bc))

        if not select_parts:
            return pl.DataFrame(schema={"__row_no": pl.Int64})

        sql = f"SELECT {', '.join(select_parts)} FROM {quote_identifier(phys_table)}"
        if id_col:
            sql += f" ORDER BY {quote_identifier(id_col)} ASC"

        result = conn.execute(text(sql))
        col_buffers: dict[str, list[str | None]] = {bc: [] for bc in business_cols}
        row_numbers: list[int] = []

        offset_idx = (1 if id_col else 0) + (1 if row_no_col else 0)
        total_fetched = 0

        while True:
            chunk = result.fetchmany(10_000)
            if not chunk:
                break
            for row in chunk:
                total_fetched += 1
                if total_fetched > max_rows:
                    raise ServiceError(
                        ErrorCode.EXCEL_TOO_MANY_ROWS,
                        f"Số dòng trong Dataset '{safe_table}' vượt quá giới hạn tối đa ({max_rows:,} dòng).",
                    )
                if id_col and row[0] is not None:
                    row_numbers.append(int(row[0]))
                elif row_no_col and row[1 if id_col else 0] is not None:
                    row_numbers.append(int(row[1 if id_col else 0]))
                else:
                    row_numbers.append(total_fetched)

                for b_idx, bc in enumerate(business_cols):
                    col_buffers[bc].append(format_dataset_cell_as_str(row[offset_idx + b_idx]))

    series_list: list[pl.Series] = [
        pl.Series(bc, col_buffers[bc], dtype=pl.Utf8) for bc in business_cols
    ]
    series_list.append(pl.Series("__row_no", row_numbers, dtype=pl.Int64))
    df = pl.DataFrame(series_list)

    if config is not None:
        df = prepare_dataset_df_for_template(df, config, col_labels=col_labels)
    return df
