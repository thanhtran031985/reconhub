"""Service quản lý Thư viện Danh sách giá trị dùng chung (Shared LOV — kiểu Oracle APEX).

Task 111:
- Đăng ký tập trung các LOV loại STATIC, SQL (gắn Data Source, SELECT-only qua sql_guard), LOOKUP.
- Hỗ trợ kiểm tra SQL & xem trước dữ liệu (tối đa 50 dòng).
- Theo dõi nơi đang sử dụng (Used By) từ RECON_RPT_PARAM_LOV và chặn xóa khi còn tham chiếu.
- Mọi thay đổi ghi RECON_AUDIT_LOG trong cùng transaction; khi sửa SQL/Data Source tự xóa cache LOV cũ.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import Connection, func, select

import app.db.engine as db_engine
from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.db.metadata import (
    recon_data_source,
    recon_lookup_type,
    recon_report,
    recon_report_template,
    recon_rpt_lov_cache,
    recon_rpt_param,
    recon_rpt_param_lov,
    recon_rpt_shared_lov,
    recon_rpt_tpl_ver,
)
from app.engine.sql_guard import check_report_sql
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import requires_menu
from app.services.report_source import describe_report_sql, open_checked_connection

_CODE_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,59}$")
_SHARED_LOV_TYPES = ("STATIC", "SQL", "LOOKUP")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class SharedLovCreateDTO(BaseModel):
    """Payload tạo mới một Shared LOV."""

    code: str = Field(pattern=_CODE_RE)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    lov_type: Literal["STATIC", "SQL", "LOOKUP"] = "STATIC"
    data_source_id: int | None = None
    sql_text: str | None = None
    lookup_type: str | None = None
    static_json: list[dict[str, Any]] | None = None
    cache_seconds: int = Field(default=300, ge=0, le=3600)
    max_rows: int = Field(default=5000, ge=1, le=5000)
    is_active: bool = True


class SharedLovUpdateDTO(BaseModel):
    """Payload cập nhật một Shared LOV (optimistic concurrency qua row_version)."""

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    lov_type: Literal["STATIC", "SQL", "LOOKUP"] = "STATIC"
    data_source_id: int | None = None
    sql_text: str | None = None
    lookup_type: str | None = None
    static_json: list[dict[str, Any]] | None = None
    cache_seconds: int = Field(default=300, ge=0, le=3600)
    max_rows: int = Field(default=5000, ge=1, le=5000)
    is_active: bool | None = None
    row_version: int = Field(ge=1)


class SharedLovSqlTestDTO(BaseModel):
    """Payload kiểm tra & xem trước SQL cho LOV."""

    data_source_id: int
    sql_text: str = Field(min_length=1)
    sample_binds: dict[str, Any] = Field(default_factory=dict)
    preview_limit: int = Field(default=50, ge=1, le=200)


def invalidate_lov_sql_cache(conn: Connection, data_source_id: int | None, sql_text: str | None) -> int:
    """Xóa các bản ghi cache ứng với cặp (data_source_id, sql_text)."""
    if data_source_id is None or not (sql_text or "").strip():
        return 0
    base = hashlib.sha256(f"{data_source_id}|{sql_text}".encode()).hexdigest()
    res = conn.execute(
        recon_rpt_lov_cache.delete().where(
            recon_rpt_lov_cache.c.CACHE_KEY.like(f"{base}:%")
        )
    )
    return int(res.rowcount or 0)


def validate_shared_lov_definition(
    conn: Connection,
    *,
    lov_type: str,
    data_source_id: int | None,
    sql_text: str | None,
    lookup_type: str | None,
    static_json: list[dict[str, Any]] | None,
) -> tuple[int | None, str | None, str | None, list[dict[str, str]] | None]:
    """Chuẩn hóa và kiểm tra cấu trúc Shared LOV theo loại."""
    t = str(lov_type or "").upper()
    if t not in _SHARED_LOV_TYPES:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Loại Shared LOV phải là một trong: {', '.join(_SHARED_LOV_TYPES)}.",
        )
    if t == "STATIC":
        if not static_json:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "LOV STATIC cần ít nhất một mục Value/Label.",
            )
        cleaned: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in static_json:
            if not isinstance(item, dict) or "value" not in item or "label" not in item:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Mỗi mục STATIC cần có đủ value và label.",
                )
            val = str(item["value"]).strip()
            lbl = str(item["label"]).strip()
            if not val:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Giá trị value trong LOV STATIC không được rỗng.",
                )
            if val in seen:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Giá trị STATIC bị trùng: {val!r}.",
                )
            seen.add(val)
            cleaned.append({"value": val, "label": lbl or val})
        return None, None, None, cleaned

    if t == "SQL":
        clean_sql = (sql_text or "").strip()
        if data_source_id is None or not clean_sql:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "LOV SQL cần chọn Data Source và nhập câu lệnh SQL.",
            )
        ds = conn.execute(
            select(recon_data_source.c.ID).where(recon_data_source.c.ID == data_source_id)
        ).first()
        if ds is None:
            raise ServiceError(
                ErrorCode.NOT_FOUND,
                f"Nguồn dữ liệu ID={data_source_id} không tồn tại.",
            )
        ok, reason, _binds = check_report_sql(clean_sql)
        if not ok:
            raise ServiceError(
                ErrorCode.SQL_NOT_ALLOWED,
                reason or "Câu lệnh SQL LOV không hợp lệ.",
            )
        return int(data_source_id), clean_sql, None, None

    # LOOKUP
    clean_lk = (lookup_type or "").strip()
    if not clean_lk:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "LOV LOOKUP cần chọn loại danh mục (Lookup Type).",
        )
    lk_row = (
        conn.execute(
            select(recon_lookup_type.c.IS_ACTIVE).where(
                recon_lookup_type.c.LOOKUP_TYPE == clean_lk
            )
        )
        .mappings()
        .first()
    )
    if lk_row is None:
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            f"Lookup Type {clean_lk!r} không tồn tại.",
        )
    if lk_row["IS_ACTIVE"] != "Y":
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Lookup Type {clean_lk!r} đã ngừng hoạt động.",
        )
    return None, None, clean_lk, None


def shared_lov_summary_dict(row: Any, *, usage_count: int = 0, ds_name: str | None = None) -> dict[str, Any]:
    """Chuyển dòng DB RECON_RPT_SHARED_LOV thành dict trả cho UI/service."""
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"],
        "lov_type": str(row["LOV_TYPE"]),
        "data_source_id": int(row["DATA_SOURCE_ID"]) if row["DATA_SOURCE_ID"] is not None else None,
        "data_source_name": ds_name,
        "sql_text": row["SQL_TEXT"],
        "lookup_type": row["LOOKUP_TYPE"],
        "static_json": row["STATIC_JSON"],
        "cache_seconds": int(row["CACHE_SECONDS"]),
        "max_rows": int(row["MAX_ROWS"]),
        "is_active": row["IS_ACTIVE"] == "Y",
        "usage_count": usage_count,
        "created_by": str(row["CREATED_BY"]),
        "created_at": row["CREATED_AT"].isoformat() if row["CREATED_AT"] else None,
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": row["UPDATED_AT"].isoformat() if row["UPDATED_AT"] else None,
        "row_version": int(row["ROW_VERSION"]),
    }


def _usage_counts_map(conn: Connection) -> dict[int, int]:
    rows = conn.execute(
        select(
            recon_rpt_param_lov.c.SHARED_LOV_ID,
            func.count(recon_rpt_param_lov.c.PARAM_ID),
        )
        .where(recon_rpt_param_lov.c.SHARED_LOV_ID.is_not(None))
        .group_by(recon_rpt_param_lov.c.SHARED_LOV_ID)
    ).all()
    return {int(sid): int(cnt) for sid, cnt in rows if sid is not None}


def _ds_names_map(conn: Connection) -> dict[int, str]:
    rows = conn.execute(
        select(recon_data_source.c.ID, recon_data_source.c.NAME)
    ).all()
    return {int(did): str(name) for did, name in rows}


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def list_shared_lovs(
    ctx: Ctx,
    *,
    search: str | None = None,
    lov_type: str | None = None,
    active_only: bool = False,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách Shared LOV trong thư viện."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        stmt = select(recon_rpt_shared_lov).order_by(recon_rpt_shared_lov.c.CODE)
        if active_only:
            stmt = stmt.where(recon_rpt_shared_lov.c.IS_ACTIVE == "Y")
        if lov_type and lov_type.upper() in _SHARED_LOV_TYPES:
            stmt = stmt.where(recon_rpt_shared_lov.c.LOV_TYPE == lov_type.upper())
        rows = conn.execute(stmt).mappings().all()
        usage_map = _usage_counts_map(conn)
        ds_map = _ds_names_map(conn)

    q = (search or "").strip().lower()
    items: list[dict[str, Any]] = []
    for r in rows:
        sid = int(r["ID"])
        ds_id = int(r["DATA_SOURCE_ID"]) if r["DATA_SOURCE_ID"] is not None else None
        item = shared_lov_summary_dict(
            r,
            usage_count=usage_map.get(sid, 0),
            ds_name=ds_map.get(ds_id) if ds_id is not None else None,
        )
        if q:
            hay = f"{item['code']} {item['name']} {item.get('description') or ''}".lower()
            if q not in hay:
                continue
        items.append(item)
    return items


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def options_shared_lovs(ctx: Ctx, *, include_id: int | None = None) -> list[dict[str, Any]]:
    """Danh sách tùy chọn Shared LOV đang hoạt động (cho dropdown Setup LOV)."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        rows = (
            conn.execute(
                select(recon_rpt_shared_lov).order_by(recon_rpt_shared_lov.c.CODE)
            )
            .mappings()
            .all()
        )
        ds_map = _ds_names_map(conn)

    out: list[dict[str, Any]] = []
    for r in rows:
        sid = int(r["ID"])
        is_act = r["IS_ACTIVE"] == "Y"
        if not is_act and (include_id is None or sid != int(include_id)):
            continue
        ds_id = int(r["DATA_SOURCE_ID"]) if r["DATA_SOURCE_ID"] is not None else None
        out.append(
            {
                "id": sid,
                "code": str(r["CODE"]),
                "name": str(r["NAME"]),
                "lov_type": str(r["LOV_TYPE"]),
                "data_source_id": ds_id,
                "data_source_name": ds_map.get(ds_id) if ds_id is not None else None,
                "lookup_type": r["LOOKUP_TYPE"],
                "cache_seconds": int(r["CACHE_SECONDS"]),
                "is_active": is_act,
                "label": f"{r['CODE']} — {r['NAME']} ({r['LOV_TYPE']})",
                "value": str(sid),
            }
        )
    return out


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def get_shared_lov(ctx: Ctx, lov_id: int) -> dict[str, Any]:
    """Đọc chi tiết một Shared LOV kèm danh sách nơi đang sử dụng."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        row = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
        usages = _query_usages(conn, lov_id)
        ds_map = _ds_names_map(conn)
        ds_id = int(row["DATA_SOURCE_ID"]) if row["DATA_SOURCE_ID"] is not None else None
        data = shared_lov_summary_dict(
            row,
            usage_count=len(usages),
            ds_name=ds_map.get(ds_id) if ds_id is not None else None,
        )
        data["usages"] = usages
        return data


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def create_shared_lov(ctx: Ctx, payload: dict[str, Any]) -> dict[str, Any]:
    """Tạo mới Shared LOV trong thư viện dùng chung."""
    dto = SharedLovCreateDTO(**payload)
    code_upper = dto.code.strip().upper()
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        exists = conn.execute(
            select(recon_rpt_shared_lov.c.ID).where(
                func.upper(recon_rpt_shared_lov.c.CODE) == code_upper
            )
        ).first()
        if exists is not None:
            raise ServiceError(
                ErrorCode.CONFLICT,
                f"Mã Shared LOV {code_upper!r} đã tồn tại.",
            )
        ds_id, clean_sql, clean_lk, clean_static = validate_shared_lov_definition(
            conn,
            lov_type=dto.lov_type,
            data_source_id=dto.data_source_id,
            sql_text=dto.sql_text,
            lookup_type=dto.lookup_type,
            static_json=dto.static_json,
        )
        now = _now()
        res = conn.execute(
            recon_rpt_shared_lov.insert().values(
                CODE=code_upper,
                NAME=dto.name.strip(),
                DESCRIPTION=(dto.description or "").strip() or None,
                LOV_TYPE=dto.lov_type,
                DATA_SOURCE_ID=ds_id,
                SQL_TEXT=clean_sql,
                LOOKUP_TYPE=clean_lk,
                STATIC_JSON=clean_static,
                CACHE_SECONDS=dto.cache_seconds,
                MAX_ROWS=dto.max_rows,
                IS_ACTIVE="Y" if dto.is_active else "N",
                CREATED_BY=ctx.username,
                CREATED_AT=now,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        pk = res.inserted_primary_key
        if pk is None:
            raise ServiceError(ErrorCode.INTERNAL_ERROR, "Không tạo được Shared LOV.")
        lov_id = int(pk[0])
        write_audit_log(
            conn,
            "RECON_RPT_SHARED_LOV",
            lov_id,
            "CREATE_SHARED_LOV",
            ctx.username,
            new_data={"code": code_upper, "lov_type": dto.lov_type},
        )
        created = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        assert created is not None
        ds_map = _ds_names_map(conn)
        return shared_lov_summary_dict(
            created,
            usage_count=0,
            ds_name=ds_map.get(ds_id) if ds_id is not None else None,
        )


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def update_shared_lov(ctx: Ctx, lov_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Cập nhật Shared LOV (kiểm tra ROW_VERSION + xóa cache LOV cũ nếu là SQL)."""
    dto = SharedLovUpdateDTO(**payload)
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        old_row = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        if old_row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
        if int(old_row["ROW_VERSION"]) != dto.row_version:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Shared LOV đã được người khác cập nhật. Vui lòng tải lại trước khi lưu.",
            )
        ds_id, clean_sql, clean_lk, clean_static = validate_shared_lov_definition(
            conn,
            lov_type=dto.lov_type,
            data_source_id=dto.data_source_id,
            sql_text=dto.sql_text,
            lookup_type=dto.lookup_type,
            static_json=dto.static_json,
        )
        # Xóa cache của cả câu SQL cũ và mới để tham chiếu động có hiệu lực tức thì.
        invalidate_lov_sql_cache(conn, old_row["DATA_SOURCE_ID"], old_row["SQL_TEXT"])
        invalidate_lov_sql_cache(conn, ds_id, clean_sql)

        new_active = (
            ("Y" if dto.is_active else "N")
            if dto.is_active is not None
            else str(old_row["IS_ACTIVE"])
        )
        new_rv = int(old_row["ROW_VERSION"]) + 1
        now = _now()
        conn.execute(
            recon_rpt_shared_lov.update()
            .where(recon_rpt_shared_lov.c.ID == lov_id)
            .values(
                NAME=dto.name.strip(),
                DESCRIPTION=(dto.description or "").strip() or None,
                LOV_TYPE=dto.lov_type,
                DATA_SOURCE_ID=ds_id,
                SQL_TEXT=clean_sql,
                LOOKUP_TYPE=clean_lk,
                STATIC_JSON=clean_static,
                CACHE_SECONDS=dto.cache_seconds,
                MAX_ROWS=dto.max_rows,
                IS_ACTIVE=new_active,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_rv,
            )
        )
        write_audit_log(
            conn,
            "RECON_RPT_SHARED_LOV",
            lov_id,
            "UPDATE_SHARED_LOV",
            ctx.username,
            old_data={"lov_type": str(old_row["LOV_TYPE"]), "is_active": str(old_row["IS_ACTIVE"])},
            new_data={"lov_type": dto.lov_type, "is_active": new_active, "row_version": new_rv},
        )
        updated = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        assert updated is not None
        usages = _query_usages(conn, lov_id)
        ds_map = _ds_names_map(conn)
        data = shared_lov_summary_dict(
            updated,
            usage_count=len(usages),
            ds_name=ds_map.get(ds_id) if ds_id is not None else None,
        )
        data["usages"] = usages
        return data


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def toggle_shared_lov_status(ctx: Ctx, lov_id: int, is_active: bool) -> dict[str, Any]:
    """Bật / tắt trạng thái hoạt động của một Shared LOV."""
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        row = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
        flag = "Y" if is_active else "N"
        new_rv = int(row["ROW_VERSION"]) + 1
        conn.execute(
            recon_rpt_shared_lov.update()
            .where(recon_rpt_shared_lov.c.ID == lov_id)
            .values(
                IS_ACTIVE=flag,
                UPDATED_BY=ctx.username,
                UPDATED_AT=_now(),
                ROW_VERSION=new_rv,
            )
        )
        write_audit_log(
            conn,
            "RECON_RPT_SHARED_LOV",
            lov_id,
            "TOGGLE_SHARED_LOV",
            ctx.username,
            old_data={"is_active": str(row["IS_ACTIVE"])},
            new_data={"is_active": flag},
        )
        updated = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        assert updated is not None
        return shared_lov_summary_dict(updated)


def _query_usages(conn: Connection, lov_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(
                recon_report.c.ID.label("report_id"),
                recon_report.c.CODE.label("report_code"),
                recon_report.c.NAME.label("report_name"),
                recon_rpt_tpl_ver.c.ID.label("version_id"),
                recon_rpt_tpl_ver.c.VERSION_NO.label("version_no"),
                recon_rpt_tpl_ver.c.STATUS.label("version_status"),
                recon_rpt_tpl_ver.c.SOURCE_TYPE.label("source_type"),
                recon_rpt_param.c.ID.label("param_id"),
                recon_rpt_param.c.CODE.label("param_code"),
                recon_rpt_param.c.LABEL.label("param_label"),
            )
            .join(recon_rpt_param, recon_rpt_param.c.ID == recon_rpt_param_lov.c.PARAM_ID)
            .join(recon_rpt_tpl_ver, recon_rpt_tpl_ver.c.ID == recon_rpt_param.c.VERSION_ID)
            .join(
                recon_report_template,
                recon_report_template.c.ID == recon_rpt_tpl_ver.c.TEMPLATE_ID,
            )
            .join(recon_report, recon_report.c.ID == recon_report_template.c.REPORT_ID)
            .where(recon_rpt_param_lov.c.SHARED_LOV_ID == lov_id)
            .order_by(recon_report.c.CODE, recon_rpt_tpl_ver.c.VERSION_NO.desc())
        )
        .mappings()
        .all()
    )
    return [
        {
            "report_id": int(r["report_id"]),
            "report_code": str(r["report_code"]),
            "report_name": str(r["report_name"]),
            "version_id": int(r["version_id"]),
            "version_no": int(r["version_no"]),
            "version_status": str(r["version_status"]),
            "source_type": str(r["source_type"] or "CUSTOM_SQL"),
            "param_id": int(r["param_id"]),
            "param_code": str(r["param_code"]),
            "param_label": str(r["param_label"]),
        }
        for r in rows
    ]


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def list_shared_lov_usages(ctx: Ctx, lov_id: int) -> list[dict[str, Any]]:
    """Liệt kê tất cả báo cáo/tham số đang tham chiếu tới Shared LOV này."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        exists = conn.execute(
            select(recon_rpt_shared_lov.c.ID).where(recon_rpt_shared_lov.c.ID == lov_id)
        ).first()
        if exists is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
        return _query_usages(conn, lov_id)


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def delete_shared_lov(ctx: Ctx, lov_id: int) -> dict[str, Any]:
    """Xóa Shared LOV khi chưa có báo cáo/tham số nào sử dụng."""
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        row = (
            conn.execute(
                select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == lov_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
        usages = _query_usages(conn, lov_id)
        if usages:
            sample = ", ".join(f"{u['report_code']}.{u['param_code']}" for u in usages[:3])
            raise ServiceError(
                ErrorCode.CONFLICT,
                f"Không thể xóa Shared LOV {row['CODE']} vì đang được dùng bởi {len(usages)} tham số ({sample}).",
            )
        invalidate_lov_sql_cache(conn, row["DATA_SOURCE_ID"], row["SQL_TEXT"])
        conn.execute(
            recon_rpt_shared_lov.delete().where(recon_rpt_shared_lov.c.ID == lov_id)
        )
        write_audit_log(
            conn,
            "RECON_RPT_SHARED_LOV",
            lov_id,
            "DELETE_SHARED_LOV",
            ctx.username,
            old_data={"code": str(row["CODE"]), "lov_type": str(row["LOV_TYPE"])},
        )
        return {"deleted": True, "code": str(row["CODE"])}


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def test_shared_lov_sql(ctx: Ctx, payload: dict[str, Any]) -> dict[str, Any]:
    """Kiểm tra cú pháp SELECT-only, cột VALUE/LABEL và chạy xem trước tối đa preview_limit dòng."""
    dto = SharedLovSqlTestDTO(**payload)
    clean_sql = dto.sql_text.strip()
    ok, reason, binds = check_report_sql(clean_sql)
    if not ok:
        raise ServiceError(
            ErrorCode.SQL_NOT_ALLOWED,
            reason or "Câu lệnh SQL LOV không hợp lệ.",
        )
    described = describe_report_sql(dto.data_source_id, clean_sql, 60)
    names = [str(c["name"]).upper() for c in described["columns"]]
    if "VALUE" not in names or "LABEL" not in names:
        raise ServiceError(
            ErrorCode.SQL_DESCRIBE_FAILED,
            "SQL LOV bắt buộc phải trả về 2 cột có alias VALUE và LABEL.",
        )
    missing = [b for b in binds if b not in dto.sample_binds]
    if missing:
        return {
            "valid": True,
            "binds": binds,
            "missing_binds": missing,
            "rows": [],
            "message": f"Cú pháp hợp lệ (VALUE, LABEL). Câu lệnh có tham số phụ thuộc :{missing[0]} nên bỏ qua nạp dòng mẫu.",
        }
    with open_checked_connection(dto.data_source_id, 60) as src_conn:
        cursor = src_conn.cursor()
        try:
            cursor.execute(clean_sql, {b: dto.sample_binds[b] for b in binds})
            desc = cursor.description or []
            col_names = [str(d[0]).upper() for d in desc]
            v_idx = col_names.index("VALUE")
            l_idx = col_names.index("LABEL")
            fetched = (cursor.fetchmany(dto.preview_limit) or [])[: dto.preview_limit]
            rows = [
                {"value": str(r[v_idx]) if r[v_idx] is not None else "", "label": str(r[l_idx]) if r[l_idx] is not None else ""}
                for r in fetched
            ]
        finally:
            try:
                cursor.close()
            except Exception:
                pass
    return {
        "valid": True,
        "binds": binds,
        "missing_binds": [],
        "rows": rows,
        "message": f"Hợp lệ (VALUE, LABEL) — nạp thử {len(rows)} dòng.",
    }
