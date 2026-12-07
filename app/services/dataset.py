"""Service quản trị Dataset nội bộ, Upload/Preview/Ingest 4 chế độ & Rollback (Task 120)."""

from __future__ import annotations

import hashlib
import io
import tempfile
import zipfile
from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import polars as pl
from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import to_iso, utc_now_naive
from app.db.dialect import resolve_conn_dialect_name
from app.db.engine import get_recon_engine
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    recon_data_source,
    recon_dataset,
    recon_dataset_col,
    recon_ingest_batch,
)
from app.engine.catalog import invalidate_catalog_cache
from app.engine.dataset_ddl import (
    add_physical_dataset_column,
    create_physical_dataset_table,
    drop_physical_dataset_table,
)
from app.engine.dataset_recon_reader import format_dataset_cell_as_str
from app.engine.dataset_writer import (
    delete_batch_rows,
    preview_dataset_file,
    read_raw_tabular_file,
    validate_and_prepare_dataset_df,
    write_dataframe_to_dataset,
)
from app.engine.reader import list_sheets
from app.engine.sql_dialect import paged_sql, quote_identifier
from app.schemas.dataset import (
    MAX_DATASET_COLUMNS,
    DatasetAddColDTO,
    DatasetColSpec,
    DatasetCreateDTO,
    DatasetUpdateDTO,
    DedupPolicy,
    DedupPolicyInput,
    WriteMode,
    WriteModeInput,
    validate_dataset_table_name,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import has_role, requires_menu
from app.services.webhook_outbound import emit_outbound_event

INTERNAL_DATASET_DS_NAME = "RECON_APP_DATASET"
INTERNAL_DATASET_PURPOSE = "DATASET"

_MAX_UPLOAD_HARD_CAP_MB = 50
_MAX_ZIP_ENTRIES = 5_000
_MAX_UNCOMPRESSED_XLSX_BYTES = 1024 * 1024 * 1024  # 1 GiB
_ALLOWED_UPLOAD_EXTS = frozenset({".xlsx", ".csv"})
_BINARY_SIGNATURES = (
    b"PK\x03\x04",
    b"\x7fELF",
    b"%PDF-",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"\xd0\xcf\x11\xe0",
)


def _require_schema_owner(ctx: Ctx, engine: Engine) -> None:
    """Chỉ ADMIN và TEMPLATE_OWNER được tạo/sửa cấu trúc Dataset hoặc rollback đợt nạp."""
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "AD", "TO", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) hoặc Chủ mẫu (TEMPLATE_OWNER) mới được thay đổi cấu trúc hoặc hoàn tác Dataset.",
        )


def _validate_dataset_upload_bytes(filename: str, content: bytes) -> str:
    """Kiểm tra dung lượng <= 50MB, phần mở rộng (.xlsx/.csv), magic bytes, chống macro & zip bomb."""
    if not filename or not filename.strip():
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tên file tải lên không được để trống.")
    if not content:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Nội dung file tải lên đang rỗng.")

    settings = get_settings()
    max_mb = min(int(settings.MAX_UPLOAD_SIZE_MB), _MAX_UPLOAD_HARD_CAP_MB)
    max_bytes = max_mb * 1024 * 1024
    if len(content) > max_bytes:
        raise ServiceError(
            ErrorCode.FILE_TOO_LARGE,
            f"Dung lượng file vượt quá giới hạn tối đa cho phép ({max_mb} MB).",
        )

    ext = Path(filename).suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        raise ServiceError(
            ErrorCode.FILE_TYPE_NOT_ALLOWED,
            f"Định dạng file '{ext or filename}' không được phép. Chỉ chấp nhận .xlsx (không macro) hoặc .csv.",
        )

    if ext == ".xlsx":
        if not content.startswith(b"PK\x03\x04"):
            raise ServiceError(
                ErrorCode.FILE_TYPE_NOT_ALLOWED,
                "Nội dung file không khớp chuẩn Excel (.xlsx). File có thể bị giả mạo phần mở rộng hoặc bị hỏng.",
            )
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                infos = zf.infolist()
        except zipfile.BadZipFile as exc:
            raise ServiceError(
                ErrorCode.FILE_TYPE_NOT_ALLOWED,
                "Cấu trúc nén của file Excel (.xlsx) không hợp lệ.",
            ) from exc

        if len(infos) > _MAX_ZIP_ENTRIES:
            raise ServiceError(
                ErrorCode.FILE_TOO_LARGE,
                "File Excel chứa số lượng thành phần nén vượt ngưỡng an toàn.",
            )
        total_uncompressed = sum(max(int(info.file_size), 0) for info in infos)
        if total_uncompressed > _MAX_UNCOMPRESSED_XLSX_BYTES:
            raise ServiceError(
                ErrorCode.FILE_TOO_LARGE,
                "Tổng dung lượng giải nén của file Excel vượt quá giới hạn an toàn 1 GB.",
            )
        for info in infos:
            lower_name = info.filename.lower()
            if "vbaproject.bin" in lower_name or lower_name.endswith(".bin") and "xl/vbaproject" in lower_name:
                raise ServiceError(
                    ErrorCode.FILE_TYPE_NOT_ALLOWED,
                    "Không chấp nhận file Excel có chứa macro (VBA).",
                )
    else:
        # .csv
        if b"\x00" in content:
            raise ServiceError(
                ErrorCode.FILE_TYPE_NOT_ALLOWED,
                "File CSV chứa byte nhị phân (NULL byte) không hợp lệ.",
            )
        if content.startswith(_BINARY_SIGNATURES):
            raise ServiceError(
                ErrorCode.FILE_TYPE_NOT_ALLOWED,
                "Nội dung file CSV mang chữ ký tệp nhị phân không hợp lệ.",
            )
        sample = content[:16384]
        try:
            sample.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                sample.decode("latin-1")
            except Exception as exc:
                raise ServiceError(
                    ErrorCode.FILE_TYPE_NOT_ALLOWED,
                    "Không thể giải mã văn bản từ file CSV.",
                ) from exc

    return ext


def _json_safe_value(val: Any) -> Any:
    if val is None or isinstance(val, (str, int, bool)):
        return val
    if isinstance(val, Decimal):
        return format_dataset_cell_as_str(val)
    if isinstance(val, (datetime, date)):
        return to_iso(val)
    return format_dataset_cell_as_str(val)


def _col_row_to_spec(row: Any) -> DatasetColSpec:
    norm_raw = row["NORM_RULES_JSON"]
    norm_list = list(norm_raw) if isinstance(norm_raw, list) else []
    return DatasetColSpec(
        col_name=str(row["COL_NAME"]),
        label=str(row["LABEL"]),
        data_type=str(row["DATA_TYPE"]),  # type: ignore[arg-type]
        max_length=int(row["MAX_LENGTH"]) if row["MAX_LENGTH"] is not None else None,
        precision=int(row["PRECISION"]) if row["PRECISION"] is not None else None,
        scale=int(row["SCALE"]) if row["SCALE"] is not None else None,
        is_required=(str(row["IS_REQUIRED"]).upper() == "Y"),
        is_business_key=(str(row["IS_BUSINESS_KEY"]).upper() == "Y"),
        format_hint=row["FORMAT_HINT"],
        norm_rules=norm_list,
        display_order=int(row["DISPLAY_ORDER"] or 10),
    )


def _serialize_col_row(row: Any) -> dict[str, Any]:
    norm_raw = row["NORM_RULES_JSON"]
    return {
        "id": int(row["ID"]),
        "dataset_id": int(row["DATASET_ID"]),
        "col_name": str(row["COL_NAME"]),
        "label": str(row["LABEL"]),
        "data_type": str(row["DATA_TYPE"]),
        "max_length": int(row["MAX_LENGTH"]) if row["MAX_LENGTH"] is not None else None,
        "precision": int(row["PRECISION"]) if row["PRECISION"] is not None else None,
        "scale": int(row["SCALE"]) if row["SCALE"] is not None else None,
        "is_required": str(row["IS_REQUIRED"]).upper() == "Y",
        "is_business_key": str(row["IS_BUSINESS_KEY"]).upper() == "Y",
        "format_hint": row["FORMAT_HINT"],
        "norm_rules": list(norm_raw) if isinstance(norm_raw, list) else [],
        "display_order": int(row["DISPLAY_ORDER"] or 10),
    }


def _serialize_batch_row(row: Any) -> dict[str, Any]:
    err_sample = row["ERROR_SAMPLE_JSON"]
    return {
        "id": int(row["ID"]),
        "dataset_id": int(row["DATASET_ID"]),
        "flow_id": int(row["FLOW_ID"]) if row["FLOW_ID"] is not None else None,
        "source_type": str(row["SOURCE_TYPE"]),
        "source_ref": row["SOURCE_REF"],
        "storage_path": row["STORAGE_PATH"],
        "write_mode": str(row["WRITE_MODE"]),
        "range_from": row["RANGE_FROM"],
        "range_to": row["RANGE_TO"],
        "status": str(row["STATUS"]),
        "total_rows": int(row["TOTAL_ROWS"] or 0),
        "inserted_rows": int(row["INSERTED_ROWS"] or 0),
        "updated_rows": int(row["UPDATED_ROWS"] or 0),
        "deleted_rows": int(row["DELETED_ROWS"] or 0),
        "rejected_rows": int(row["REJECTED_ROWS"] or 0),
        "error_code": row["ERROR_CODE"],
        "error_message": row["ERROR_MESSAGE"],
        "error_sample": list(err_sample) if isinstance(err_sample, list) else [],
        "started_at": to_iso(row["STARTED_AT"]),
        "finished_at": to_iso(row["FINISHED_AT"]),
        "rolled_back_at": to_iso(row["ROLLED_BACK_AT"]),
        "rolled_back_by": row["ROLLED_BACK_BY"],
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
    }


def _serialize_dataset_row(
    row: Any,
    *,
    col_count: int | None = None,
    columns: list[dict[str, Any]] | None = None,
    recent_batches: list[dict[str, Any]] | None = None,
    internal_ds_id: int | None = None,
) -> dict[str, Any]:
    bks = row["BUSINESS_KEYS_JSON"]
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"],
        "table_name": str(row["TABLE_NAME"]),
        "business_keys": list(bks) if isinstance(bks, list) else [],
        "partition_col": row["PARTITION_COL"],
        "org_col": row["ORG_COL"],
        "default_write_mode": str(row["DEFAULT_WRITE_MODE"]),
        "row_count_cached": int(row["ROW_COUNT_CACHED"] or 0),
        "last_ingested_at": to_iso(row["LAST_INGESTED_AT"]),
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
        "ext_attrs": row.get("EXT_ATTRS") if hasattr(row, "get") else row["EXT_ATTRS"],
    }
    if col_count is not None:
        out["column_count"] = col_count
    if columns is not None:
        out["columns"] = columns
        out["column_count"] = len(columns)
    if recent_batches is not None:
        out["recent_batches"] = recent_batches
    if internal_ds_id is not None:
        out["internal_data_source_id"] = internal_ds_id
    return out


def _load_dataset_or_404(conn: Connection, dataset_id: int) -> Any:
    row = conn.execute(select(recon_dataset).where(recon_dataset.c.ID == int(dataset_id))).mappings().first()
    if row is None:
        raise ServiceError(ErrorCode.DATASET_NOT_FOUND, f"Không tìm thấy Dataset với id={dataset_id}.")
    return row


def _load_dataset_col_rows(conn: Connection, dataset_id: int) -> list[Any]:
    rows = (
        conn.execute(
            select(recon_dataset_col)
            .where(recon_dataset_col.c.DATASET_ID == int(dataset_id))
            .order_by(recon_dataset_col.c.DISPLAY_ORDER.asc(), recon_dataset_col.c.ID.asc())
        )
        .mappings()
        .all()
    )
    return list(rows)


def _find_internal_ds_id(conn: Connection) -> int | None:
    row = conn.execute(
        select(recon_data_source.c.ID)
        .where(
            (recon_data_source.c.NAME == INTERNAL_DATASET_DS_NAME)
            | (recon_data_source.c.PURPOSE == INTERNAL_DATASET_PURPOSE)
        )
        .order_by(recon_data_source.c.ID.asc())
    ).first()
    return int(row[0]) if row is not None else None


def _ensure_internal_dataset_source_conn(conn: Connection, actor: str, now: datetime) -> dict[str, Any]:
    """Đăng ký idempotent Data Source nội bộ RECON_APP_DATASET (PURPOSE='DATASET') trong transaction hiện hữu."""
    dialect = resolve_conn_dialect_name(conn)
    db_type = "SQLITE" if dialect == "SQLITE" else "ORACLE"
    default_schema = "main" if db_type == "SQLITE" else ((conn.engine.url.username or "").upper() or None)

    existing = (
        conn.execute(
            select(recon_data_source)
            .where(
                (recon_data_source.c.NAME == INTERNAL_DATASET_DS_NAME)
                | (recon_data_source.c.PURPOSE == INTERNAL_DATASET_PURPOSE)
            )
            .order_by(recon_data_source.c.ID.asc())
        )
        .mappings()
        .first()
    )

    if existing is None:
        res = conn.execute(
            recon_data_source.insert().values(
                NAME=INTERNAL_DATASET_DS_NAME,
                ENV="DEV",
                PURPOSE=INTERNAL_DATASET_PURPOSE,
                DB_TYPE=db_type,
                HOST=None,
                PORT=None,
                SERVICE_NAME=None,
                FILE_PATH=None,
                USERNAME=None,
                PASSWORD_ENC=None,
                DEFAULT_SCHEMA=default_schema,
                CALL_TIMEOUT_S=600,
                MAX_ROWS=1_000_000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY=actor,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = pk_from_insert(res)
        write_audit_log(
            conn,
            "RECON_DATA_SOURCE",
            ds_id,
            "CREATE",
            actor,
            new_data={
                "name": INTERNAL_DATASET_DS_NAME,
                "purpose": INTERNAL_DATASET_PURPOSE,
                "db_type": db_type,
            },
            now=now,
        )
    else:
        ds_id = int(existing["ID"])
        if str(existing["IS_ACTIVE"]).upper() != "Y" or str(existing["DB_TYPE"]).upper() != db_type:
            conn.execute(
                recon_data_source.update()
                .where(recon_data_source.c.ID == ds_id)
                .values(
                    PURPOSE=INTERNAL_DATASET_PURPOSE,
                    DB_TYPE=db_type,
                    DEFAULT_SCHEMA=default_schema,
                    IS_ACTIVE="Y",
                    UPDATED_AT=now,
                )
            )

    return {
        "id": ds_id,
        "name": INTERNAL_DATASET_DS_NAME,
        "purpose": INTERNAL_DATASET_PURPOSE,
        "db_type": db_type,
        "is_active": True,
    }


def _count_physical_rows(conn: Connection, table_name: str) -> int:
    safe_table = validate_dataset_table_name(table_name)
    dialect = resolve_conn_dialect_name(conn)
    quoted = quote_identifier(safe_table, dialect)
    cnt = conn.execute(text(f"SELECT COUNT(*) FROM {quoted}")).scalar_one()
    return int(cnt or 0)


# ---------------------------------------------------------------------------
# Public Service API
# ---------------------------------------------------------------------------


@service
@requires_menu("datasets")
def ensure_internal_dataset_source(ctx: Ctx) -> dict[str, Any]:
    """Đảm bảo Data Source nội bộ RECON_APP_DATASET (PURPOSE='DATASET') đã sẵn sàng."""
    engine = get_recon_engine()
    _require_schema_owner(ctx, engine)
    now = utc_now_naive()
    with engine.begin() as conn:
        info = _ensure_internal_dataset_source_conn(conn, ctx.username, now)
    invalidate_catalog_cache(int(info["id"]))
    return info


@service
@requires_menu("datasets")
def list_datasets(
    ctx: Ctx,
    *,
    q: str | None = None,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách Dataset kèm số cột (0 N+1 query)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        stmt = select(recon_dataset).order_by(recon_dataset.c.CODE.asc())
        if not include_inactive:
            stmt = stmt.where(recon_dataset.c.IS_ACTIVE == "Y")
        rows = conn.execute(stmt).mappings().all()

        col_counts: dict[int, int] = {}
        if rows:
            cnt_rows = conn.execute(
                select(recon_dataset_col.c.DATASET_ID, func.count(recon_dataset_col.c.ID)).group_by(
                    recon_dataset_col.c.DATASET_ID
                )
            ).all()
            col_counts = {int(ds_id): int(cnt) for ds_id, cnt in cnt_rows}

        internal_ds_id = _find_internal_ds_id(conn)
        items = [
            _serialize_dataset_row(
                r,
                col_count=col_counts.get(int(r["ID"]), 0),
                internal_ds_id=internal_ds_id,
            )
            for r in rows
        ]

    if q and q.strip():
        term = q.strip().lower()
        items = [
            it
            for it in items
            if term in it["code"].lower() or term in it["name"].lower() or term in it["table_name"].lower()
        ]
    return items


@service
@requires_menu("datasets", "run", any_of=True)
def list_active_dataset_options(ctx: Ctx) -> list[dict[str, Any]]:
    """Liệt kê Dataset đang active để chọn trên màn hình Chạy đối soát (/runs/new) hoặc Kho dữ liệu."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(recon_dataset).where(recon_dataset.c.IS_ACTIVE == "Y").order_by(recon_dataset.c.CODE.asc())
            )
            .mappings()
            .all()
        )
        return [
            {
                "id": int(r["ID"]),
                "code": str(r["CODE"]),
                "name": str(r["NAME"]),
                "table_name": str(r["TABLE_NAME"]),
                "partition_col": r["PARTITION_COL"],
                "org_col": r["ORG_COL"],
                "row_count_cached": int(r["ROW_COUNT_CACHED"] or 0),
                "last_ingested_at": to_iso(r["LAST_INGESTED_AT"]),
            }
            for r in rows
        ]


@service
@requires_menu("datasets")
def get_dataset_detail(ctx: Ctx, dataset_id: int, *, batch_limit: int = 20) -> dict[str, Any]:
    """Lấy chi tiết cấu trúc cột và lịch sử đợt nạp gần nhất của một Dataset."""
    _ = ctx
    engine = get_recon_engine()
    cap = max(1, min(int(batch_limit), 200))
    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        col_rows = _load_dataset_col_rows(conn, dataset_id)
        batch_rows = (
            conn.execute(
                select(recon_ingest_batch)
                .where(recon_ingest_batch.c.DATASET_ID == int(dataset_id))
                .order_by(recon_ingest_batch.c.ID.desc())
                .limit(cap)
            )
            .mappings()
            .all()
        )
        internal_ds_id = _find_internal_ds_id(conn)
        return _serialize_dataset_row(
            ds_row,
            columns=[_serialize_col_row(c) for c in col_rows],
            recent_batches=[_serialize_batch_row(b) for b in batch_rows],
            internal_ds_id=internal_ds_id,
        )


@service
@requires_menu("datasets")
def list_ingest_batches(ctx: Ctx, dataset_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
    """Liệt kê lịch sử các đợt nạp của một Dataset."""
    _ = ctx
    engine = get_recon_engine()
    cap = max(1, min(int(limit), 500))
    with engine.connect() as conn:
        _load_dataset_or_404(conn, dataset_id)
        rows = (
            conn.execute(
                select(recon_ingest_batch)
                .where(recon_ingest_batch.c.DATASET_ID == int(dataset_id))
                .order_by(recon_ingest_batch.c.ID.desc())
                .limit(cap)
            )
            .mappings()
            .all()
        )
        return [_serialize_batch_row(r) for r in rows]


@service
@requires_menu("datasets")
def create_dataset(ctx: Ctx, payload: dict[str, Any] | DatasetCreateDTO) -> dict[str, Any]:
    """Khởi tạo Dataset mới, tạo bảng vật lý RECON_DS_<CODE>, đồng bộ RECON_APP_DATASET và ghi audit."""
    engine = get_recon_engine()
    _require_schema_owner(ctx, engine)
    dto = payload if isinstance(payload, DatasetCreateDTO) else DatasetCreateDTO(**payload)
    now = utc_now_naive()

    with engine.begin() as conn:
        dup = conn.execute(
            select(recon_dataset.c.ID).where(
                (recon_dataset.c.CODE == dto.code) | (recon_dataset.c.TABLE_NAME == dto.table_name)
            )
        ).first()
        if dup is not None:
            raise ServiceError(
                ErrorCode.DATASET_CODE_EXISTS,
                f"Mã Dataset '{dto.code}' (bảng {dto.table_name}) đã tồn tại.",
            )

        # Thực thi DDL tạo bảng vật lý trước khi ghi metadata (an toàn với implicit commit của Oracle)
        create_physical_dataset_table(conn, dto)

        try:
            try:
                res = conn.execute(
                    recon_dataset.insert().values(
                        CODE=dto.code,
                        NAME=dto.name,
                        DESCRIPTION=dto.description,
                        TABLE_NAME=dto.table_name,
                        BUSINESS_KEYS_JSON=dto.business_keys,
                        PARTITION_COL=dto.partition_col,
                        ORG_COL=dto.org_col,
                        DEFAULT_WRITE_MODE=str(dto.default_write_mode),
                        ROW_COUNT_CACHED=0,
                        LAST_INGESTED_AT=None,
                        IS_ACTIVE="Y",
                        CREATED_BY=ctx.username,
                        CREATED_AT=now,
                        UPDATED_BY=ctx.username,
                        UPDATED_AT=now,
                        ROW_VERSION=1,
                    )
                )
            except IntegrityError as exc:
                raise ServiceError(
                    ErrorCode.DATASET_CODE_EXISTS,
                    f"Mã Dataset '{dto.code}' đã tồn tại.",
                ) from exc

            ds_id = pk_from_insert(res)
            col_payloads = [
                {
                    "DATASET_ID": ds_id,
                    "COL_NAME": col.col_name,
                    "LABEL": col.label,
                    "DATA_TYPE": str(col.data_type),
                    "MAX_LENGTH": col.max_length,
                    "PRECISION": col.precision,
                    "SCALE": col.scale,
                    "IS_REQUIRED": "Y" if (col.is_required or col.is_business_key) else "N",
                    "IS_BUSINESS_KEY": "Y" if col.is_business_key else "N",
                    "FORMAT_HINT": col.format_hint,
                    "NORM_RULES_JSON": col.norm_rules if col.norm_rules else None,
                    "DISPLAY_ORDER": idx * 10 if col.display_order == 10 and idx > 1 else col.display_order,
                }
                for idx, col in enumerate(dto.columns, start=1)
            ]
            conn.execute(recon_dataset_col.insert(), col_payloads)
            internal_ds = _ensure_internal_dataset_source_conn(conn, ctx.username, now)

            write_audit_log(
                conn,
                "RECON_DATASET",
                ds_id,
                "CREATE",
                ctx.username,
                new_data={
                    "code": dto.code,
                    "name": dto.name,
                    "table_name": dto.table_name,
                    "business_keys": dto.business_keys,
                    "partition_col": dto.partition_col,
                    "default_write_mode": str(dto.default_write_mode),
                    "columns": [c.col_name for c in dto.columns],
                },
                now=now,
            )
        except Exception:
            if resolve_conn_dialect_name(conn) == "ORACLE":
                try:
                    drop_physical_dataset_table(conn, dto.table_name, if_exists=True)
                except Exception:
                    pass
            raise

        ds_row = _load_dataset_or_404(conn, ds_id)
        col_rows = _load_dataset_col_rows(conn, ds_id)
        detail = _serialize_dataset_row(
            ds_row,
            columns=[_serialize_col_row(c) for c in col_rows],
            recent_batches=[],
            internal_ds_id=int(internal_ds["id"]),
        )

    invalidate_catalog_cache()
    return detail


@service
@requires_menu("datasets")
def update_dataset(
    ctx: Ctx,
    dataset_id: int,
    payload: dict[str, Any] | DatasetUpdateDTO,
) -> dict[str, Any]:
    """Cập nhật thông tin cấu hình Dataset (có kiểm tra ROW_VERSION & ghi RECON_AUDIT_LOG)."""
    engine = get_recon_engine()
    _require_schema_owner(ctx, engine)
    raw_fields_set = set(payload.keys()) if isinstance(payload, dict) else set(payload.model_fields_set)
    dto = payload if isinstance(payload, DatasetUpdateDTO) else DatasetUpdateDTO(**payload)
    now = utc_now_naive()

    with engine.begin() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        current_rv = int(ds_row["ROW_VERSION"] or 1)
        if dto.expected_row_version is not None and dto.expected_row_version != current_rv:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Cấu hình Dataset đã bị thay đổi bởi phiên khác. Vui lòng tải lại trước khi lưu.",
            )

        col_rows = _load_dataset_col_rows(conn, dataset_id)
        col_names = {str(c["COL_NAME"]) for c in col_rows}

        new_name = dto.name if dto.name is not None else str(ds_row["NAME"])
        new_desc = dto.description if "description" in raw_fields_set else ds_row["DESCRIPTION"]
        new_part = dto.partition_col if "partition_col" in raw_fields_set else ds_row["PARTITION_COL"]
        new_org = dto.org_col if "org_col" in raw_fields_set else ds_row["ORG_COL"]
        new_mode = (
            str(dto.default_write_mode) if dto.default_write_mode is not None else str(ds_row["DEFAULT_WRITE_MODE"])
        )
        new_active = ("Y" if dto.is_active else "N") if dto.is_active is not None else str(ds_row["IS_ACTIVE"])

        if new_part is not None and new_part not in col_names:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                f"Cột phân vùng '{new_part}' không tồn tại trong Dataset.",
            )
        if new_org is not None and new_org not in col_names:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                f"Cột đơn vị '{new_org}' không tồn tại trong Dataset.",
            )

        bks = list(ds_row["BUSINESS_KEYS_JSON"]) if isinstance(ds_row["BUSINESS_KEYS_JSON"], list) else []
        if new_mode == WriteMode.UPSERT and not bks:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                "Không thể đặt chế độ mặc định UPSERT cho Dataset chưa khai báo BUSINESS_KEYS.",
            )
        if new_mode == WriteMode.REPLACE_RANGE and not new_part:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                "Không thể đặt chế độ mặc định REPLACE_RANGE khi chưa chọn PARTITION_COL.",
            )

        new_rv = current_rv + 1
        conn.execute(
            recon_dataset.update()
            .where(recon_dataset.c.ID == int(dataset_id))
            .values(
                NAME=new_name,
                DESCRIPTION=new_desc,
                PARTITION_COL=new_part,
                ORG_COL=new_org,
                DEFAULT_WRITE_MODE=new_mode,
                IS_ACTIVE=new_active,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_rv,
            )
        )

        write_audit_log(
            conn,
            "RECON_DATASET",
            dataset_id,
            "UPDATE",
            ctx.username,
            old_data={
                "name": str(ds_row["NAME"]),
                "default_write_mode": str(ds_row["DEFAULT_WRITE_MODE"]),
                "partition_col": ds_row["PARTITION_COL"],
                "org_col": ds_row["ORG_COL"],
                "is_active": str(ds_row["IS_ACTIVE"]),
            },
            new_data={
                "name": new_name,
                "default_write_mode": new_mode,
                "partition_col": new_part,
                "org_col": new_org,
                "is_active": new_active,
            },
            now=now,
        )

        updated_row = _load_dataset_or_404(conn, dataset_id)
        internal_ds_id = _find_internal_ds_id(conn)
        detail = _serialize_dataset_row(
            updated_row,
            columns=[_serialize_col_row(c) for c in col_rows],
            internal_ds_id=internal_ds_id,
        )

    invalidate_catalog_cache()
    return detail


@service
@requires_menu("datasets")
def add_dataset_column(
    ctx: Ctx,
    dataset_id: int,
    payload: dict[str, Any] | DatasetAddColDTO,
) -> dict[str, Any]:
    """Bổ sung cột nghiệp vụ mới vào metadata RECON_DATASET_COL và bảng vật lý RECON_DS_<CODE>."""
    engine = get_recon_engine()
    _require_schema_owner(ctx, engine)
    dto = payload if isinstance(payload, DatasetAddColDTO) else DatasetAddColDTO(**payload)
    now = utc_now_naive()

    with engine.begin() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        existing_cols = _load_dataset_col_rows(conn, dataset_id)
        if len(existing_cols) >= MAX_DATASET_COLUMNS:
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                f"Dataset '{ds_row['CODE']}' đã đạt giới hạn tối đa {MAX_DATASET_COLUMNS} cột.",
            )
        if any(str(c["COL_NAME"]) == dto.col_name for c in existing_cols):
            raise ServiceError(
                ErrorCode.DATASET_INVALID_SCHEMA,
                f"Cột '{dto.col_name}' đã tồn tại trong Dataset '{ds_row['CODE']}'.",
            )

        max_order = max((int(c["DISPLAY_ORDER"] or 0) for c in existing_cols), default=0)
        eff_order = dto.display_order if dto.display_order != 10 else max_order + 10

        # Thực thi ALTER TABLE vật lý trước khi ghi metadata (an toàn với implicit commit trên Oracle)
        add_physical_dataset_column(conn, str(ds_row["TABLE_NAME"]), dto)

        conn.execute(
            recon_dataset_col.insert().values(
                DATASET_ID=int(dataset_id),
                COL_NAME=dto.col_name,
                LABEL=dto.label,
                DATA_TYPE=str(dto.data_type),
                MAX_LENGTH=dto.max_length,
                PRECISION=dto.precision,
                SCALE=dto.scale,
                IS_REQUIRED="Y" if dto.is_required else "N",
                IS_BUSINESS_KEY="N",
                FORMAT_HINT=dto.format_hint,
                NORM_RULES_JSON=dto.norm_rules if dto.norm_rules else None,
                DISPLAY_ORDER=eff_order,
            )
        )
        conn.execute(
            recon_dataset.update()
            .where(recon_dataset.c.ID == int(dataset_id))
            .values(
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=int(ds_row["ROW_VERSION"] or 1) + 1,
            )
        )

        write_audit_log(
            conn,
            "RECON_DATASET",
            dataset_id,
            "ADD_COLUMN",
            ctx.username,
            new_data={
                "col_name": dto.col_name,
                "label": dto.label,
                "data_type": str(dto.data_type),
            },
            now=now,
        )

        updated_ds = _load_dataset_or_404(conn, dataset_id)
        new_cols = _load_dataset_col_rows(conn, dataset_id)
        internal_ds_id = _find_internal_ds_id(conn)
        detail = _serialize_dataset_row(
            updated_ds,
            columns=[_serialize_col_row(c) for c in new_cols],
            internal_ds_id=internal_ds_id,
        )

    invalidate_catalog_cache()
    return detail


@service
@requires_menu("datasets")
def preview_dataset_upload(
    ctx: Ctx,
    dataset_id: int,
    filename: str,
    content: bytes,
    *,
    sheet_name: str | None = None,
    header_row: int = 1,
    data_start_row: int | None = None,
    preview_limit: int = 50,
) -> dict[str, Any]:
    """Kiểm tra bảo mật file upload và trả về xem trước 50 dòng hợp lệ đầu tiên + danh sách lỗi dòng."""
    _ = ctx
    ext = _validate_dataset_upload_bytes(filename, content)
    engine = get_recon_engine()

    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        col_rows = _load_dataset_col_rows(conn, dataset_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir) / f"preview{ext}"
        tmp_path.write_bytes(content)
        sheets = list_sheets(tmp_path)
        preview = preview_dataset_file(
            tmp_path,
            col_specs,
            sheet_name=sheet_name,
            header_row=header_row,
            data_start_row=data_start_row,
            preview_limit=preview_limit,
        )

    safe_preview_rows = [{k: _json_safe_value(v) for k, v in r.items()} for r in preview.preview_rows]
    return {
        "dataset_id": int(ds_row["ID"]),
        "dataset_code": str(ds_row["CODE"]),
        "sheets": sheets,
        "columns": preview.columns,
        "source_headers": preview.source_headers,
        "missing_required_columns": preview.missing_required_columns,
        "total_rows": preview.total_rows,
        "valid_rows": preview.valid_rows,
        "rejected_rows": preview.rejected_rows,
        "preview_rows": safe_preview_rows,
        "errors": [e.model_dump() for e in preview.errors],
        "warnings": preview.warnings,
    }


def ingest_records_or_df_to_dataset(
    dataset_id: int,
    data: pl.DataFrame | Sequence[dict[str, Any]],
    *,
    actor: str,
    source_type: Literal["FILE_UPLOAD", "REST_API", "WEBHOOK"] = "REST_API",
    source_ref: str | None = None,
    storage_path: str | None = None,
    flow_id: int | None = None,
    write_mode: WriteModeInput | None = None,
    dedup_policy: DedupPolicyInput = DedupPolicy.LAST_WINS,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    reject_on_row_errors: bool = True,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Hàm lõi nạp dữ liệu dùng chung cho Upload trực tiếp (/datasets), REST API Flow (Task 121) và Webhook (Task 122)."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()

    with eng.connect() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        if str(ds_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Dataset '{ds_row['CODE']}' đang bị vô hiệu hóa, không thể nạp dữ liệu.",
            )
        col_rows = _load_dataset_col_rows(conn, dataset_id)

    col_specs = [_col_row_to_spec(c) for c in col_rows]
    table_name = str(ds_row["TABLE_NAME"])
    bks = list(ds_row["BUSINESS_KEYS_JSON"]) if isinstance(ds_row["BUSINESS_KEYS_JSON"], list) else []
    part_col: str | None = str(ds_row["PARTITION_COL"]) if ds_row["PARTITION_COL"] else None
    eff_mode = WriteMode(str(write_mode)) if write_mode is not None else WriteMode(str(ds_row["DEFAULT_WRITE_MODE"]))

    if isinstance(data, pl.DataFrame):
        raw_df = data
    elif data:
        raw_df = pl.DataFrame(list(data), infer_schema_length=None, strict=False)
    else:
        raw_df = pl.DataFrame(schema={c.col_name: pl.Utf8 for c in col_specs})

    valid_df, row_errors, rejected_rows, missing_req_cols = validate_and_prepare_dataset_df(raw_df, col_specs)
    total_rows = raw_df.height
    err_samples = [e.model_dump() for e in row_errors[:50]]

    if missing_req_cols or (reject_on_row_errors and rejected_rows > 0):
        err_msg = (
            f"Thiếu cột bắt buộc trong dữ liệu nguồn: {', '.join(missing_req_cols)}."
            if missing_req_cols
            else f"Có {rejected_rows}/{total_rows} dòng không hợp lệ ({row_errors[0].message if row_errors else ''})."
        )
        with eng.begin() as conn:
            res_fail = conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=int(dataset_id),
                    FLOW_ID=flow_id,
                    SOURCE_TYPE=source_type,
                    SOURCE_REF=source_ref,
                    STORAGE_PATH=storage_path,
                    WRITE_MODE=str(eff_mode),
                    RANGE_FROM=to_iso(range_from) if range_from is not None else None,
                    RANGE_TO=to_iso(range_to) if range_to is not None else None,
                    STATUS="FAILED",
                    TOTAL_ROWS=total_rows,
                    INSERTED_ROWS=0,
                    UPDATED_ROWS=0,
                    DELETED_ROWS=0,
                    REJECTED_ROWS=rejected_rows,
                    ERROR_CODE=str(ErrorCode.DATASET_INVALID_SCHEMA),
                    ERROR_MESSAGE=err_msg[:1000],
                    ERROR_SAMPLE_JSON=err_samples if err_samples else None,
                    STARTED_AT=now,
                    FINISHED_AT=now,
                    CREATED_BY=actor,
                    CREATED_AT=now,
                )
            )
            failed_batch_id = pk_from_insert(res_fail)

        try:
            emit_outbound_event(
                "INGEST_FAILED",
                f"ingest-batch-{failed_batch_id}",
                {
                    "dataset_id": int(dataset_id),
                    "dataset_code": str(ds_row["CODE"]),
                    "table_name": table_name,
                    "batch_id": failed_batch_id,
                    "flow_id": flow_id,
                    "source_type": source_type,
                    "source_ref": source_ref,
                    "write_mode": str(eff_mode),
                    "total_rows": total_rows,
                    "rejected_rows": rejected_rows,
                    "error_code": str(ErrorCode.DATASET_INVALID_SCHEMA),
                    "error_message": err_msg[:500],
                },
                dataset_id=int(dataset_id),
                engine=eng,
            )
        except Exception:
            pass

        raise ServiceError(
            ErrorCode.DATASET_INVALID_SCHEMA,
            err_msg,
            details={
                "batch_id": failed_batch_id,
                "rejected_rows": rejected_rows,
                "missing_columns": missing_req_cols,
                "errors": err_samples,
            },
        )

    try:
        with eng.begin() as conn:
            res_batch = conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=int(dataset_id),
                    FLOW_ID=flow_id,
                    SOURCE_TYPE=source_type,
                    SOURCE_REF=source_ref,
                    STORAGE_PATH=storage_path,
                    WRITE_MODE=str(eff_mode),
                    STATUS="PROCESSING",
                    TOTAL_ROWS=total_rows,
                    REJECTED_ROWS=rejected_rows,
                    ERROR_SAMPLE_JSON=err_samples if err_samples else None,
                    STARTED_AT=now,
                    CREATED_BY=actor,
                    CREATED_AT=now,
                )
            )
            batch_id = pk_from_insert(res_batch)

            summary = write_dataframe_to_dataset(
                conn,
                table_name,
                col_specs,
                valid_df,
                batch_id=batch_id,
                write_mode=eff_mode,
                business_keys=bks,
                dedup_policy=dedup_policy,
                partition_col=part_col,
                range_from=range_from,
                range_to=range_to,
                ingested_at=now,
                already_prepared=True,
            )

            live_count = _count_physical_rows(conn, table_name)
            done_at = utc_now_naive()

            conn.execute(
                recon_ingest_batch.update()
                .where(recon_ingest_batch.c.ID == batch_id)
                .values(
                    STATUS="DONE",
                    RANGE_FROM=summary.range_from,
                    RANGE_TO=summary.range_to,
                    TOTAL_ROWS=total_rows,
                    INSERTED_ROWS=summary.inserted_rows,
                    UPDATED_ROWS=summary.updated_rows,
                    DELETED_ROWS=summary.deleted_rows,
                    REJECTED_ROWS=rejected_rows,
                    FINISHED_AT=done_at,
                )
            )

            conn.execute(
                recon_dataset.update()
                .where(recon_dataset.c.ID == int(dataset_id))
                .values(
                    ROW_COUNT_CACHED=live_count,
                    LAST_INGESTED_AT=done_at,
                    UPDATED_BY=actor,
                    UPDATED_AT=done_at,
                )
            )

            write_audit_log(
                conn,
                "RECON_INGEST_BATCH",
                batch_id,
                f"INGEST_{eff_mode}",
                actor,
                new_data={
                    "dataset_id": int(dataset_id),
                    "table_name": table_name,
                    "source_type": source_type,
                    "source_ref": source_ref,
                    "flow_id": flow_id,
                    "write_mode": str(eff_mode),
                    "total_rows": total_rows,
                    "inserted_rows": summary.inserted_rows,
                    "updated_rows": summary.updated_rows,
                    "deleted_rows": summary.deleted_rows,
                    "rejected_rows": rejected_rows,
                    "range_from": summary.range_from,
                    "range_to": summary.range_to,
                    "row_count_cached": live_count,
                },
                now=done_at,
            )

            batch_row = (
                conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == batch_id)).mappings().one()
            )
            batch_dict = _serialize_batch_row(batch_row)
    except (ServiceError, IntegrityError) as exc:
        if isinstance(exc, ServiceError):
            svc_exc = exc
        else:
            svc_exc = ServiceError(
                ErrorCode.DATASET_WRITE_CONFLICT,
                "Xung đột khóa duy nhất khi ghi dữ liệu vào bảng Dataset.",
            )
        fail_at = utc_now_naive()
        err_list = svc_exc.details.get("errors") if isinstance(svc_exc.details, dict) else None
        with eng.begin() as conn_fail:
            res_fail2 = conn_fail.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=int(dataset_id),
                    FLOW_ID=flow_id,
                    SOURCE_TYPE=source_type,
                    SOURCE_REF=source_ref,
                    STORAGE_PATH=storage_path,
                    WRITE_MODE=str(eff_mode),
                    RANGE_FROM=to_iso(range_from) if range_from is not None else None,
                    RANGE_TO=to_iso(range_to) if range_to is not None else None,
                    STATUS="FAILED",
                    TOTAL_ROWS=total_rows,
                    INSERTED_ROWS=0,
                    UPDATED_ROWS=0,
                    DELETED_ROWS=0,
                    REJECTED_ROWS=rejected_rows,
                    ERROR_CODE=str(svc_exc.code)[:60],
                    ERROR_MESSAGE=str(svc_exc.message)[:1000],
                    ERROR_SAMPLE_JSON=err_list if isinstance(err_list, list) and err_list else None,
                    STARTED_AT=now,
                    FINISHED_AT=fail_at,
                    CREATED_BY=actor,
                    CREATED_AT=now,
                )
            )
            failed_batch_id2 = pk_from_insert(res_fail2)
        try:
            emit_outbound_event(
                "INGEST_FAILED",
                f"ingest-batch-{failed_batch_id2}",
                {
                    "dataset_id": int(dataset_id),
                    "dataset_code": str(ds_row["CODE"]),
                    "table_name": table_name,
                    "batch_id": failed_batch_id2,
                    "flow_id": flow_id,
                    "source_type": source_type,
                    "source_ref": source_ref,
                    "write_mode": str(eff_mode),
                    "total_rows": total_rows,
                    "rejected_rows": rejected_rows,
                    "error_code": str(svc_exc.code)[:60],
                    "error_message": str(svc_exc.message)[:500],
                },
                dataset_id=int(dataset_id),
                engine=eng,
            )
        except Exception:
            pass
        if isinstance(exc, ServiceError):
            raise
        raise svc_exc from exc

    invalidate_catalog_cache()
    try:
        emit_outbound_event(
            "INGEST_COMPLETED",
            f"ingest-batch-{batch_id}",
            {
                "dataset_id": int(dataset_id),
                "dataset_code": str(ds_row["CODE"]),
                "table_name": table_name,
                "batch_id": batch_id,
                "flow_id": flow_id,
                "source_type": source_type,
                "source_ref": source_ref,
                "write_mode": str(eff_mode),
                "total_rows": total_rows,
                "inserted_rows": summary.inserted_rows,
                "updated_rows": summary.updated_rows,
                "deleted_rows": summary.deleted_rows,
                "rejected_rows": rejected_rows,
                "range_from": summary.range_from,
                "range_to": summary.range_to,
                "row_count_cached": live_count,
            },
            dataset_id=int(dataset_id),
            engine=eng,
        )
    except Exception:
        pass
    return {
        "batch": batch_dict,
        "summary": summary.model_dump(),
        "row_count_cached": live_count,
    }


@service
@requires_menu("datasets")
def ingest_dataset_upload(
    ctx: Ctx,
    dataset_id: int,
    filename: str,
    content: bytes,
    *,
    write_mode: WriteModeInput | None = None,
    dedup_policy: DedupPolicyInput = DedupPolicy.LAST_WINS,
    range_from: date | datetime | str | None = None,
    range_to: date | datetime | str | None = None,
    sheet_name: str | None = None,
    header_row: int = 1,
    data_start_row: int | None = None,
    reject_on_row_errors: bool = True,
) -> dict[str, Any]:
    """Tải file .xlsx/.csv lên kho tạm, kiểm tra bảo mật và nạp nguyên tử vào RECON_DS_<CODE>."""
    ext = _validate_dataset_upload_bytes(filename, content)
    engine = get_recon_engine()
    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        if str(ds_row["IS_ACTIVE"]).upper() != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Dataset '{ds_row['CODE']}' đang bị vô hiệu hóa, không thể nạp dữ liệu.",
            )

    safe_orig_name = Path(filename).name[:200]
    sha = hashlib.sha256(content).hexdigest()

    settings = get_settings()
    storage_dir = Path(settings.RECON_STORAGE_DIR) / "datasets"
    storage_dir.mkdir(parents=True, exist_ok=True)
    storage_path = storage_dir / f"{sha}{ext}"
    if not storage_path.exists():
        storage_path.write_bytes(content)

    raw_df, _ = read_raw_tabular_file(
        storage_path,
        sheet_name=sheet_name,
        header_row=header_row,
        data_start_row=data_start_row,
    )

    return ingest_records_or_df_to_dataset(
        dataset_id,
        raw_df,
        actor=ctx.username,
        source_type="FILE_UPLOAD",
        source_ref=safe_orig_name,
        storage_path=str(storage_path),
        write_mode=write_mode,
        dedup_policy=dedup_policy,
        range_from=range_from,
        range_to=range_to,
        reject_on_row_errors=reject_on_row_errors,
        engine=engine,
    )


@service
@requires_menu("datasets")
def rollback_ingest_batch(
    ctx: Ctx,
    batch_id: int,
    *,
    dataset_id: int | None = None,
) -> dict[str, Any]:
    """Hoàn tác (xóa theo __BATCH_ID) một đợt nạp APPEND ở trạng thái DONE, cập nhật số dòng và ghi RECON_AUDIT_LOG."""
    engine = get_recon_engine()
    _require_schema_owner(ctx, engine)
    now = utc_now_naive()

    with engine.begin() as conn:
        batch_row = (
            conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == int(batch_id))).mappings().first()
        )
        if batch_row is None:
            raise ServiceError(
                ErrorCode.INGEST_BATCH_NOT_FOUND,
                f"Không tìm thấy đợt nạp với id={batch_id}.",
            )
        if dataset_id is not None and int(batch_row["DATASET_ID"]) != int(dataset_id):
            raise ServiceError(
                ErrorCode.INGEST_BATCH_NOT_FOUND,
                f"Đợt nạp id={batch_id} không thuộc Dataset id={dataset_id}.",
            )

        status = str(batch_row["STATUS"]).upper()
        wmode = str(batch_row["WRITE_MODE"]).upper()
        if status == "ROLLED_BACK":
            raise ServiceError(
                ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED,
                f"Đợt nạp #{batch_id} đã được hoàn tác trước đó.",
            )
        if status != "DONE":
            raise ServiceError(
                ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED,
                f"Chỉ cho phép hoàn tác đợt nạp ở trạng thái DONE (hiện tại: {status}).",
            )
        if wmode != WriteMode.APPEND:
            raise ServiceError(
                ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED,
                f"Chỉ hỗ trợ hoàn tác theo lô cho chế độ APPEND (đợt nạp #{batch_id} dùng chế độ {wmode}).",
            )

        ds_id = int(batch_row["DATASET_ID"])
        ds_row = _load_dataset_or_404(conn, ds_id)
        table_name = str(ds_row["TABLE_NAME"])

        deleted_count = delete_batch_rows(conn, table_name, int(batch_id))
        live_count = _count_physical_rows(conn, table_name)

        conn.execute(
            recon_ingest_batch.update()
            .where(recon_ingest_batch.c.ID == int(batch_id))
            .values(
                STATUS="ROLLED_BACK",
                ROLLED_BACK_AT=now,
                ROLLED_BACK_BY=ctx.username,
            )
        )
        conn.execute(
            recon_dataset.update()
            .where(recon_dataset.c.ID == ds_id)
            .values(
                ROW_COUNT_CACHED=live_count,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
            )
        )

        write_audit_log(
            conn,
            "RECON_INGEST_BATCH",
            int(batch_id),
            "ROLLBACK",
            ctx.username,
            old_data={"status": status, "write_mode": wmode},
            new_data={
                "status": "ROLLED_BACK",
                "dataset_id": ds_id,
                "table_name": table_name,
                "deleted_rows": deleted_count,
                "row_count_cached": live_count,
            },
            now=now,
        )

        updated_batch = (
            conn.execute(select(recon_ingest_batch).where(recon_ingest_batch.c.ID == int(batch_id))).mappings().one()
        )
        batch_dict = _serialize_batch_row(updated_batch)

    invalidate_catalog_cache()
    return {
        "batch": batch_dict,
        "deleted_rows": deleted_count,
        "row_count_cached": live_count,
    }


@service
@requires_menu("datasets")
def query_dataset_sample(
    ctx: Ctx,
    dataset_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
    batch_id: int | None = None,
) -> dict[str, Any]:
    """Đọc dữ liệu mẫu có phân trang từ bảng vật lý RECON_DS_<CODE> cho Tab Dữ liệu mẫu trên UI."""
    _ = ctx
    eff_limit = max(1, min(int(limit), 5000))
    eff_offset = max(0, int(offset))
    engine = get_recon_engine()

    with engine.connect() as conn:
        ds_row = _load_dataset_or_404(conn, dataset_id)
        col_rows = _load_dataset_col_rows(conn, dataset_id)
        table_name = validate_dataset_table_name(str(ds_row["TABLE_NAME"]))
        dialect = resolve_conn_dialect_name(conn)
        quoted_table = quote_identifier(table_name, dialect)

        biz_col_names = [str(c["COL_NAME"]) for c in col_rows]
        sys_col_names = ["__ID", "__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "__UPDATED_AT"]
        all_col_names = sys_col_names + biz_col_names
        quoted_cols_sql = ", ".join(quote_identifier(cn, dialect) for cn in all_col_names)

        binds: dict[str, Any] = {}
        where_sql = ""
        if batch_id is not None:
            batch_col = quote_identifier("__BATCH_ID", dialect)
            where_sql = f" WHERE {batch_col} = :b_id"
            binds["b_id"] = int(batch_id)
            total_rows = int(
                conn.execute(text(f"SELECT COUNT(*) FROM {quoted_table}{where_sql}"), binds).scalar_one() or 0
            )
        else:
            total_rows = int(ds_row["ROW_COUNT_CACHED"] or 0)

        id_col = quote_identifier("__ID", dialect)
        base_sql = f"SELECT {quoted_cols_sql} FROM {quoted_table}{where_sql} ORDER BY {id_col} DESC"
        final_sql = paged_sql(base_sql, eff_limit, eff_offset, dialect)
        raw_rows = conn.execute(text(final_sql), binds).fetchall()

        sample_rows: list[dict[str, Any]] = []
        for r in raw_rows:
            item: dict[str, Any] = {}
            for idx, cn in enumerate(all_col_names):
                item[cn] = _json_safe_value(r[idx])
            sample_rows.append(item)

        return {
            "dataset_id": int(ds_row["ID"]),
            "table_name": table_name,
            "columns": [_serialize_col_row(c) for c in col_rows],
            "rows": sample_rows,
            "total_rows": total_rows,
            "limit": eff_limit,
            "offset": eff_offset,
        }
