from __future__ import annotations

import time
import unicodedata
from datetime import date, datetime
from pathlib import Path
from typing import Any

import polars as pl
from pydantic import BaseModel, ConfigDict

from app.engine.aggregate import aggregate
from app.engine.compare import compare
from app.engine.control_total import ControlTotalResult, check_control_total
from app.engine.filters import apply_profile_filters, apply_row_filters, apply_time_filter
from app.engine.mapping import resolve_columns
from app.engine.merge_files import merge_excel_files, sum_control_totals
from app.engine.normalize import derive, normalize
from app.engine.reader import read_sheet
from app.engine.sql_builder import build_source_sql
from app.engine.sql_guard import check_sql
from app.engine.summary import build_summary
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.template_config import ProfileSpec, RowFilters, TemplateConfig


class PipelineResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    result_df: pl.DataFrame
    invalid_df: pl.DataFrame
    summary: dict[str, Any]
    profile: ProfileSpec
    control_total: ControlTotalResult | None


def _parse_datetime(val: Any) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day)
    if isinstance(val, str):
        cleaned = val.strip()
        try:
            return datetime.fromisoformat(cleaned)
        except Exception:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"):
                try:
                    return datetime.strptime(cleaned, fmt)
                except Exception:
                    pass
    return None


def resolve_profile(config: TemplateConfig, profile_code: str | None) -> ProfileSpec:
    """Chọn Profile theo mã (mặc định: profile mặc định, rồi profile đầu tiên).

    Dùng chung cho run_pipeline và run_executor (task 67: executor build trước
    câu SQL nguồn để lưu lại khi chạy lỗi).
    """
    if profile_code:
        for p in config.profiles:
            if p.code == profile_code:
                return p
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Không tìm thấy profile '{profile_code}'.")
    for p in config.profiles:
        if p.is_default:
            return p
    return config.profiles[0]


def _filter_applicable_row_filters(df: pl.DataFrame, row_filters: RowFilters) -> RowFilters:
    """Chỉ giữ các điều kiện lọc dòng có cột thực sự tồn tại trong DataFrame (dùng cho nguồn Dataset)."""
    if not row_filters.drop_if and not row_filters.keep_if:
        return row_filters
    present_cols = {unicodedata.normalize("NFC", c).strip().lower() for c in df.columns if c != "__row_no"}
    drop_if = [
        flt
        for flt in row_filters.drop_if
        if unicodedata.normalize("NFC", flt.field or flt.excel_col or "").strip().lower() in present_cols
    ]
    keep_if = [
        flt
        for flt in row_filters.keep_if
        if unicodedata.normalize("NFC", flt.field or flt.excel_col or "").strip().lower() in present_cols
    ]
    return RowFilters(drop_if=drop_if, keep_if=keep_if)


def run_pipeline(
    excel_path: str | Path | None = None,
    *,
    config: TemplateConfig,
    profile_code: str | None = None,
    params: dict[str, Any] | None = None,
    fetcher: Any = None,
    excel_files: list[tuple[str | Path, str]] | None = None,
    raw_df: pl.DataFrame | None = None,
) -> PipelineResult:
    """Chạy trọn vẹn đối soát theo Spec 04 mục 0.

    excel_files: gộp nhiều file [(đường dẫn, tên hiển thị)] — dùng cho
    chạy theo bộ (spec 10 §5.6). Khi có excel_files thì bỏ qua excel_path.
    raw_df: DataFrame string-first đọc từ bảng Dataset nội bộ RECON_DS_<CODE>.
    """
    start_time = time.perf_counter()
    params_dict = params or {}

    # 1. Chọn Profile phù hợp
    profile = resolve_profile(config, profile_code)

    # 2–6. Đọc + lọc + control total + mapping + chuẩn hóa (Excel).
    # Gộp nhiều file (spec 10 §5.6): mỗi file xử lý riêng theo cùng
    # FileSpec, header đã map phải khớp, control total kiểm từng file.
    ct_res: ControlTotalResult | None = None
    if excel_files is not None:
        merged = merge_excel_files(excel_files, config)
        excel_rows_read = sum(m.rows_read for m in merged)
        excel_rows_invalid = sum(m.rows_invalid for m in merged)
        ct_res = sum_control_totals(merged)
        valid_parts = [m.valid_df for m in merged if not m.valid_df.is_empty()]
        invalid_parts = [m.invalid_df for m in merged if not m.invalid_df.is_empty()]
        derived_excel = pl.concat(valid_parts, how="diagonal") if valid_parts else pl.DataFrame()
        invalid_df = pl.concat(invalid_parts, how="diagonal") if invalid_parts else pl.DataFrame()
    elif raw_df is not None:
        excel_rows_read = len(raw_df)
        applicable_rf = _filter_applicable_row_filters(raw_df, config.file.row_filters)
        filtered_raw = apply_row_filters(raw_df, applicable_rf)
        mapped_df, _ = resolve_columns(filtered_raw, config.fields)
        norm_excel, invalid_df = normalize(mapped_df, config.fields, side="excel")
        excel_rows_invalid = len(invalid_df)
        derived_excel = derive(norm_excel, config.derived)
    else:
        if excel_path is None:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Thiếu file Excel để đối soát.")
        # 2. Đọc file Excel
        raw_df, _ = read_sheet(excel_path, config.file)
        excel_rows_read = len(raw_df)

        # 3. Lọc dòng Excel thô (drop_if, keep_if, loại bỏ footer v.v.)
        filtered_raw = apply_row_filters(raw_df, config.file.row_filters)

        # 4. Kiểm tra Control total (Spec 04 mục 3: trên dữ liệu sau row_filters, trước lọc thời gian)
        if config.control_total:
            ct_res = check_control_total(
                raw_df,
                filtered_raw,
                config.control_total,
                config.fields,
                thousand_sep=config.file.thousand_sep or ",",
                decimal_sep=config.file.decimal_sep or ".",
            )

        # 5. Mapping cột
        try:
            mapped_df, _ = resolve_columns(filtered_raw, config.fields)
        except ServiceError as exc:
            if exc.code == ErrorCode.EXCEL_COLUMN_MISSING and excel_path:
                from app.engine.inspect import detect_header_row
                p = Path(excel_path)
                if p.suffix.lower() == ".csv":
                    from app.engine.reader import _detect_csv_delimiter
                    delim = _detect_csv_delimiter(p)
                    raw_full = pl.read_csv(p, has_header=False, separator=delim, infer_schema_length=0, truncate_ragged_lines=True)
                else:
                    raw_full = pl.read_excel(source=p, sheet_name=config.file.sheet or None, engine="calamine", has_header=False, infer_schema_length=0)
                h_detected, d_detected = detect_header_row(raw_full)
                if h_detected != config.file.header_row:
                    new_file_spec = config.file.model_copy(update={"header_row": h_detected, "data_start_row": d_detected})
                    raw_df, _ = read_sheet(excel_path, new_file_spec)
                    excel_rows_read = len(raw_df)
                    filtered_raw = apply_row_filters(raw_df, new_file_spec.row_filters)
                    if config.control_total:
                        ct_res = check_control_total(
                            raw_df,
                            filtered_raw,
                            config.control_total,
                            config.fields,
                            thousand_sep=config.file.thousand_sep or ",",
                            decimal_sep=config.file.decimal_sep or ".",
                        )
                    mapped_df, _ = resolve_columns(filtered_raw, config.fields)
                else:
                    raise
            else:
                raise

        # 6. Chuẩn hóa & Dẫn xuất (Excel)
        norm_excel, invalid_df = normalize(mapped_df, config.fields, side="excel")
        excel_rows_invalid = len(invalid_df)
        derived_excel = derive(norm_excel, config.derived)

    # 7. Lọc theo thời gian (Excel) — chỉ khi apply_range_excel bật.
    # Mặc định pipeline giữ True để các caller trực tiếp cũ không đổi hành
    # vi; đường chạy qua UI/service luôn truyền giá trị đã lưu của run.
    p_from = _parse_datetime(params_dict.get("p_from"))
    p_to = _parse_datetime(params_dict.get("p_to"))

    excel_rows_out_of_range = 0
    if config.time_filter and p_from and p_to and params_dict.get("apply_range_excel", True):
        tf_res = apply_time_filter(derived_excel, config.time_filter, p_from, p_to)
        derived_excel = tf_res.df
        excel_rows_out_of_range = tf_res.out_of_range_count

    # 8. Lọc theo Profile (Excel)
    if profile.filters:
        derived_excel = apply_profile_filters(derived_excel, profile.filters)

    # 9. Gộp dữ liệu Excel
    for g in profile.group_by:
        if g not in derived_excel.columns:
            for f in config.fields:
                if f.db == g and f.name in derived_excel.columns:
                    derived_excel = derived_excel.with_columns(pl.col(f.name).alias(g))
                    break
    for m in profile.measures:
        if m.field and m.field != "*" and m.field not in derived_excel.columns:
            for f in config.fields:
                if f.db == m.field and f.name in derived_excel.columns:
                    derived_excel = derived_excel.with_columns(pl.col(f.name).alias(m.field))
                    break

    excel_agg = aggregate(derived_excel, profile)
    excel_groups = len(excel_agg)

    # 10. Lấy dữ liệu DB
    source_sql: str | None = None
    # Cờ này chỉ đúng khi dữ liệu thật sự lấy qua SQL do build_source_sql
    # sinh ra (đường chạy qua /runs/new và worker). Khi đó, nếu
    # pushdown_aggregate bật (mặc định), Oracle đã GROUP BY sẵn và trả về
    # các cột tên measure (ví dụ TOTAL_TONG_TIEN), không còn cột trường gốc
    # (ví dụ TONG_TIEN). Giai đoạn gộp phía dưới bắt buộc phải biết điều
    # này, nếu không nó sẽ gộp lại theo tên trường gốc, không tìm thấy cột
    # nên tổng SUM ra 0 cho mọi nhóm DB — đúng triệu chứng "Thiếu trong
    # Excel nhưng cột DB toàn 0" và các nhóm Excel 0 bị khớp giả.
    # Fetcher dạng DataFrame/callable (test, golden) trả dữ liệu chi tiết,
    # không qua SQL pushdown nên cờ này phải là False.
    db_pushdown_applied = False
    if isinstance(fetcher, pl.DataFrame):
        db_raw = fetcher
    elif callable(fetcher):
        db_raw = fetcher(config, profile, p_from, p_to, 1_000_000, 600)
    elif hasattr(fetcher, "fetch_df"):
        sql, binds = build_source_sql(config, profile, params_dict)
        ok, err_msg = check_sql(sql, list(binds.keys()))
        if not ok:
            raise ServiceError(ErrorCode.SQL_NOT_ALLOWED, err_msg or "SQL không hợp lệ.")
        source_sql = sql
        db_pushdown_applied = bool(profile.aggregate and config.db_source.pushdown_aggregate)
        db_raw = fetcher.fetch_df(None, sql, binds)
    else:
        db_raw = pl.DataFrame()

    if source_sql is None:
        try:
            source_sql, _ = build_source_sql(config, profile, params_dict)
        except Exception:
            pass

    db_rows = len(db_raw)

    # Đổi tên cột từ DB sang tên trường logic — CHỈ khi dữ liệu là chi tiết.
    # Khi pushdown, các cột Oracle trả về ĐÃ là tên logic (tên group_by và
    # tên measure), không phải tên cột vật lý, nên không được đổi tên nữa.
    # Ví dụ profile BY_INVOICE_VTOS: measure TOTAL_AMOUNT có trường nguồn
    # tên khác (ví dụ SO_TIEN) với cột DB là TOTAL_AMOUNT. Đổi tên lúc này
    # sẽ đổi cột measure TOTAL_AMOUNT thành SO_TIEN, làm nhánh pushdown
    # của aggregate không tìm thấy cột TOTAL_AMOUNT nữa, giá trị DB thành
    # None cho mọi nhóm và KPI "Tổng tiền DB" ra 0 dù Oracle đọc được
    # hàng nghìn bản ghi.
    if not db_pushdown_applied:
        db_col_to_field: dict[str, str] = {}
        for f in config.fields:
            if f.db:
                db_col_to_field[f.db] = f.name
                db_col_to_field[f.db.upper()] = f.name
        rename_db = {c: db_col_to_field[c] for c in db_raw.columns if c in db_col_to_field and c != db_col_to_field[c]}
        if rename_db:
            db_raw = db_raw.rename(rename_db)

    # Lọc thời gian phía DB nếu dữ liệu DB chưa lọc (ví dụ DataFrame thô)
    if config.time_filter and p_from and p_to:
        tf_field = config.time_filter.excel_field or config.time_filter.db_column
        if tf_field and tf_field in db_raw.columns:
            tf_res_db = apply_time_filter(db_raw, config.time_filter, p_from, p_to)
            db_raw = tf_res_db.df

    # Chuẩn hóa & Dẫn xuất (DB)
    norm_db, _ = normalize(db_raw, config.fields, side="db")
    derived_db = derive(norm_db, config.derived)

    # Lọc theo Profile (DB)
    if profile.filters:
        derived_db = apply_profile_filters(derived_db, profile.filters)

    # Gộp dữ liệu DB (dùng đúng nhánh pushdown khi Oracle đã gộp sẵn)
    for g in profile.group_by:
        if g not in derived_db.columns:
            for f in config.fields:
                if f.db == g and f.name in derived_db.columns:
                    derived_db = derived_db.with_columns(pl.col(f.name).alias(g))
                    break
                elif f.name == g and f.db and f.db in derived_db.columns:
                    derived_db = derived_db.with_columns(pl.col(f.db).alias(g))
                    break

    db_agg = aggregate(derived_db, profile, is_db_pushdown=db_pushdown_applied)
    db_groups = len(db_agg)

    # 11. Ghép và so sánh kết quả
    result_df = compare(excel_agg, db_agg, profile)

    # 12. Tổng hợp số liệu
    duration_ms = int((time.perf_counter() - start_time) * 1000)
    summary_dict = build_summary(
        result_df=result_df,
        profile=profile,
        excel_rows_read=excel_rows_read,
        excel_rows_out_of_range=excel_rows_out_of_range,
        excel_rows_invalid=excel_rows_invalid,
        excel_groups=excel_groups,
        db_rows=db_rows,
        db_groups=db_groups,
        control_total_res=ct_res,
        duration_ms=duration_ms,
        config=config,
        source_sql=source_sql,
    )

    return PipelineResult(
        result_df=result_df,
        invalid_df=invalid_df,
        summary=summary_dict,
        profile=profile,
        control_total=ct_res,
    )
