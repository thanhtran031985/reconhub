"""Service quản lý Thư viện Danh sách giá trị dùng chung (Shared LOV — kiểu Oracle APEX).

Task 111:
- Đăng ký tập trung các LOV loại STATIC, SQL (gắn Data Source, SELECT-only qua sql_guard), LOOKUP.
- Hỗ trợ kiểm tra SQL & xem trước dữ liệu (tối đa 50 dòng).
- Theo dõi nơi đang sử dụng (Used By) từ RECON_RPT_PARAM_LOV và chặn xóa khi còn tham chiếu.
- Mọi thay đổi ghi RECON_AUDIT_LOG trong cùng transaction; khi sửa SQL/Data Source tự xóa cache LOV cũ.
"""

from __future__ import annotations

import hashlib
import json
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
SHARED_LOV_CORE_COLUMNS: frozenset[str] = frozenset(
    {
        "CODE",
        "NAME",
        "IS_ACTIVE",
        "DESCRIPTION",
        "LOV_TYPE",
        "STATIC_JSON",
        "DATA_SOURCE_ID",
        "CACHE_SECONDS",
        "MAX_ROWS",
        "SQL_TEXT",
        "LOOKUP_TYPE",
    }
)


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
    ext_attrs: dict[str, Any] | None = None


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
    ext_attrs: dict[str, Any] | None = None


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


def parse_static_lov_text(text_val: str | None) -> list[dict[str, str]]:
    """Chuyển văn bản nhiều dòng 'value|label' thành danh sách [{'value', 'label'}]."""
    if not text_val:
        return []
    items: list[dict[str, str]] = []
    for raw_line in str(text_val).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "|" in line:
            val, lbl = line.split("|", 1)
        else:
            val, lbl = line, line
        items.append({"value": val.strip(), "label": lbl.strip() or val.strip()})
    return items


def format_static_lov_text(items: list[dict[str, Any]] | None) -> str:
    """Chuyển danh sách [{'value', 'label'}] thành văn bản nhiều dòng."""
    if not items:
        return ""
    return "\n".join(f"{i.get('value', '')}|{i.get('label', '')}" for i in items)


def _parse_ext_attrs(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if not raw:
        return {}
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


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
        "ext_attrs": _parse_ext_attrs(row.get("EXT_ATTRS") if hasattr(row, "get") else None),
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
                EXT_ATTRS=json.dumps(dto.ext_attrs or {}, ensure_ascii=False),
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
        upd_values: dict[str, Any] = {
            "NAME": dto.name.strip(),
            "DESCRIPTION": (dto.description or "").strip() or None,
            "LOV_TYPE": dto.lov_type,
            "DATA_SOURCE_ID": ds_id,
            "SQL_TEXT": clean_sql,
            "LOOKUP_TYPE": clean_lk,
            "STATIC_JSON": clean_static,
            "CACHE_SECONDS": dto.cache_seconds,
            "MAX_ROWS": dto.max_rows,
            "IS_ACTIVE": new_active,
            "UPDATED_BY": ctx.username,
            "UPDATED_AT": now,
            "ROW_VERSION": new_rv,
        }
        if dto.ext_attrs is not None:
            merged_ext = _parse_ext_attrs(old_row.get("EXT_ATTRS"))
            merged_ext.update(dto.ext_attrs)
            upd_values["EXT_ATTRS"] = json.dumps(merged_ext, ensure_ascii=False)
        conn.execute(
            recon_rpt_shared_lov.update()
            .where(recon_rpt_shared_lov.c.ID == lov_id)
            .values(**upd_values)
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


@service
@requires_menu("lookup", "report_lov", "report_studio", "report_admin", any_of=True)
def options_lookup_types(ctx: Ctx) -> list[dict[str, str]]:
    """Danh sách Lookup Type đang hoạt động cho màn hình LOV / Dynamic Form."""
    from app.services.lookup import ensure_default_lookup_data

    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
        rows = (
            conn.execute(
                select(recon_lookup_type.c.LOOKUP_TYPE, recon_lookup_type.c.TYPE_NAME)
                .where(recon_lookup_type.c.IS_ACTIVE == "Y")
                .order_by(recon_lookup_type.c.LOOKUP_TYPE)
            )
            .mappings()
            .all()
        )
    return [
        {
            "label": f"{r['LOOKUP_TYPE']} — {r['TYPE_NAME'] or r['LOOKUP_TYPE']}",
            "value": str(r["LOOKUP_TYPE"]),
        }
        for r in rows
    ]


def build_shared_lov_df_record(
    detail: dict[str, Any] | None,
    *,
    fields: list[Any] | None = None,
    default_ds_id: str | None = None,
) -> dict[str, Any]:
    """Chuyển bản ghi Shared LOV sang dict {FIELD_CODE: value} cho Dynamic Form Renderer."""
    if detail is None:
        return {"DATA_SOURCE_ID": default_ds_id} if default_ds_id else {}

    field_types = {getattr(f, "field_code", ""): getattr(f, "data_type", "") for f in (fields or [])}
    out: dict[str, Any] = dict(detail.get("ext_attrs") or {})
    is_act_bool = bool(detail.get("is_active", True))
    out["CODE"] = str(detail.get("code") or "")
    out["NAME"] = str(detail.get("name") or "")
    out["DESCRIPTION"] = str(detail.get("description") or "")
    out["LOV_TYPE"] = str(detail.get("lov_type") or "STATIC").upper()
    out["IS_ACTIVE"] = is_act_bool if field_types.get("IS_ACTIVE") == "BOOL" else ("Y" if is_act_bool else "N")
    out["DATA_SOURCE_ID"] = (
        str(detail["data_source_id"])
        if detail.get("data_source_id") is not None
        else default_ds_id
    )
    out["SQL_TEXT"] = str(detail.get("sql_text") or "SELECT CODE AS VALUE, NAME AS LABEL FROM ...")
    out["LOOKUP_TYPE"] = str(detail.get("lookup_type") or "") or None
    out["STATIC_JSON"] = format_static_lov_text(detail.get("static_json"))
    raw_cache = detail.get("cache_seconds")
    out["CACHE_SECONDS"] = int(raw_cache) if raw_cache is not None else 300
    out["MAX_ROWS"] = int(detail.get("max_rows") or 5000)
    return out


def _placed_codes(layout_json: dict[str, Any]) -> set[str]:
    placed: set[str] = set()
    for tab in layout_json.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f"):
                        placed.add(str(cell["f"]))
    return placed


def _coerce_is_active_flag(raw: Any) -> str:
    if isinstance(raw, bool):
        return "Y" if raw else "N"
    s = str(raw or "Y").strip().upper()
    return "N" if s in ("N", "FALSE", "0", "NO", "OFF") else "Y"


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def save_shared_lov_dynamic(
    ctx: Ctx,
    *,
    mode: Literal["new", "edit"],
    lov_id: int | None = None,
    row_version: int = 1,
    values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Lưu Shared LOV từ Dynamic Form (kết hợp metadata PUBLISHED + validation nghiệp vụ)."""
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.coercion import CoercionError, coerce_value
    from app.dynamic_form.lov_helper import resolve_lov_options_by_code
    from app.dynamic_form.rules import evaluate_readonly_map, evaluate_visibility_map
    from app.dynamic_form.validation import validate_field_value

    pub = df_repo.get_published("LOV")
    if pub is None:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Entity LOV chưa có phiên bản Dynamic Form được phát hành.",
        )
    fields, layout = pub
    placed = _placed_codes(layout.layout_json)
    active_fields = [f for f in fields if f.status == "ACTIVE" and f.field_code in placed]
    by_code = {f.field_code: f for f in active_fields}

    engine = db_engine.get_recon_engine()
    submitted = dict(values or {})
    role_codes = {r.value if hasattr(r, "value") else str(r) for r in ctx.roles}

    with engine.begin() as conn:
        old_row: Any = None
        existing_ext: dict[str, Any] = {}
        existing_values: dict[str, Any] = {}
        if mode == "edit":
            if lov_id is None:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, "Thiếu mã bản ghi Shared LOV khi cập nhật.")
            old_row = (
                conn.execute(
                    select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == int(lov_id))
                )
                .mappings()
                .first()
            )
            if old_row is None:
                raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy Shared LOV.")
            if int(old_row["ROW_VERSION"]) != int(row_version or 1):
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Shared LOV đã được người khác cập nhật. Vui lòng tải lại trước khi lưu.",
                )
            existing_ext = _parse_ext_attrs(old_row.get("EXT_ATTRS"))
            existing_values = build_shared_lov_df_record(
                shared_lov_summary_dict(old_row),
                fields=active_fields,
            )

        locked_codes: set[str] = {
            f.field_code
            for f in active_fields
            if f.readonly
            or (mode == "edit" and f.immutable_on_edit)
            or any(f.role_rules.get(rc) in ("HIDDEN", "READONLY") for rc in role_codes)
        }
        merged_raw: dict[str, Any] = dict(existing_values)
        if mode == "new":
            for f in active_fields:
                if f.field_code in locked_codes and f.field_code not in merged_raw and f.default_value not in (None, ""):
                    try:
                        merged_raw[f.field_code] = coerce_value(f.data_type, f.default_value, f.format_json)
                    except CoercionError:
                        merged_raw[f.field_code] = f.default_value
        for k, v in submitted.items():
            if k in by_code and k not in locked_codes:
                merged_raw[k] = v

        vis_map = evaluate_visibility_map(active_fields, merged_raw)
        ro_map = evaluate_readonly_map(active_fields, merged_raw, mode=mode)

        field_errors: dict[str, str] = {}
        core_vals: dict[str, Any] = {}
        ext_updates: dict[str, Any] = {}

        for f in active_fields:
            fc = f.field_code
            is_vis = vis_map.get(fc, True)
            is_ro = ro_map.get(fc, False)
            role_hidden = any(f.role_rules.get(rc) == "HIDDEN" for rc in role_codes)
            role_ro = any(f.role_rules.get(rc) == "READONLY" for rc in role_codes)
            if not is_vis or is_ro or role_hidden or role_ro:
                # Giữ nguyên giá trị hiện có / mặc định cho cột CORE nếu bị ẩn hoặc chỉ đọc
                if f.storage == "CORE" and f.column_name:
                    col_up = f.column_name.upper()
                    if mode == "edit" and old_row is not None and col_up in old_row:
                        core_vals[col_up] = old_row[col_up]
                    elif f.default_value not in (None, ""):
                        try:
                            core_vals[col_up] = coerce_value(f.data_type, f.default_value, f.format_json)
                        except CoercionError:
                            pass
                continue

            raw_val = submitted.get(fc)
            try:
                coerced = coerce_value(f.data_type, raw_val, f.format_json)
            except CoercionError as exc:
                field_errors[fc] = str(exc)
                continue

            lov_vals: set[str] | None = None
            if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code:
                opts = resolve_lov_options_by_code(ctx, f.lov_code)
                lov_vals = {o["value"] for o in opts}
            err_msg = validate_field_value(f, coerced, lov_values=lov_vals)
            if err_msg:
                field_errors[fc] = err_msg
                continue

            if f.storage == "CORE":
                col_up = (f.column_name or fc).upper()
                core_vals[col_up] = coerced
            else:
                ext_updates[fc] = coerced

        if field_errors:
            first_msg = next(iter(field_errors.values()))
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                first_msg,
                details={"field_errors": field_errors},
            )

        code_val = str(core_vals.get("CODE") or submitted.get("CODE") or (old_row["CODE"] if old_row is not None else "")).strip().upper()
        name_val = str(core_vals.get("NAME") or "").strip()
        if mode == "new":
            if not _CODE_RE.match(code_val):
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Mã LOV chỉ gồm chữ cái, số, gạch dưới (tối đa 60 ký tự).",
                    details={"field_errors": {"CODE": "Mã LOV không hợp lệ."}},
                )
            dup = conn.execute(
                select(recon_rpt_shared_lov.c.ID).where(func.upper(recon_rpt_shared_lov.c.CODE) == code_val)
            ).first()
            if dup is not None:
                raise ServiceError(
                    ErrorCode.CONFLICT,
                    f"Mã Shared LOV {code_val!r} đã tồn tại.",
                    details={"field_errors": {"CODE": f"Mã Shared LOV {code_val!r} đã tồn tại."}},
                )
        if not name_val:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Vui lòng nhập Tên hiển thị cho Shared LOV.",
                details={"field_errors": {"NAME": "Tên hiển thị là bắt buộc."}},
            )

        lov_type_val = str(core_vals.get("LOV_TYPE") or "STATIC").strip().upper()
        raw_ds = core_vals.get("DATA_SOURCE_ID")
        ds_id_in = int(raw_ds) if raw_ds not in (None, "") else None
        sql_in = core_vals.get("SQL_TEXT")
        lk_in = core_vals.get("LOOKUP_TYPE")
        raw_static = core_vals.get("STATIC_JSON")
        static_in = (
            raw_static
            if isinstance(raw_static, list)
            else parse_static_lov_text(str(raw_static) if raw_static is not None else None)
        )

        try:
            ds_id, clean_sql, clean_lk, clean_static = validate_shared_lov_definition(
                conn,
                lov_type=lov_type_val,
                data_source_id=ds_id_in,
                sql_text=str(sql_in) if sql_in is not None else None,
                lookup_type=str(lk_in) if lk_in is not None else None,
                static_json=static_in,
            )
        except ServiceError as exc:
            target_field = "LOV_TYPE"
            if lov_type_val == "STATIC":
                target_field = "STATIC_JSON"
            elif lov_type_val == "SQL":
                target_field = "DATA_SOURCE_ID" if ds_id_in is None else "SQL_TEXT"
            elif lov_type_val == "LOOKUP":
                target_field = "LOOKUP_TYPE"
            raise ServiceError(
                exc.code,
                exc.message,
                details={"field_errors": {target_field: exc.message}},
            ) from exc

        raw_cache_val = core_vals.get("CACHE_SECONDS")
        raw_max_val = core_vals.get("MAX_ROWS")
        cache_sec = int(float(raw_cache_val)) if raw_cache_val not in (None, "") else 300
        max_rows_val = int(float(raw_max_val)) if raw_max_val not in (None, "") else 5000
        if not (0 <= cache_sec <= 3600):
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Cache (giây) phải nằm trong khoảng 0–3600.",
                details={"field_errors": {"CACHE_SECONDS": "Giá trị phải trong [0, 3600]."}},
            )
        if not (1 <= max_rows_val <= 5000):
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Số dòng tối đa phải nằm trong khoảng 1–5000.",
                details={"field_errors": {"MAX_ROWS": "Giá trị phải trong [1, 5000]."}},
            )

        desc_val = str(core_vals.get("DESCRIPTION") or "").strip() or None
        is_active_flag = _coerce_is_active_flag(core_vals.get("IS_ACTIVE"))
        merged_ext = dict(existing_ext)
        merged_ext.update(ext_updates)
        ext_json_str = json.dumps(merged_ext, ensure_ascii=False)
        now = _now()

        if mode == "new":
            res = conn.execute(
                recon_rpt_shared_lov.insert().values(
                    CODE=code_val,
                    NAME=name_val[:200],
                    DESCRIPTION=desc_val[:1000] if desc_val else None,
                    LOV_TYPE=lov_type_val,
                    DATA_SOURCE_ID=ds_id,
                    SQL_TEXT=clean_sql,
                    LOOKUP_TYPE=clean_lk,
                    STATIC_JSON=clean_static,
                    CACHE_SECONDS=cache_sec,
                    MAX_ROWS=max_rows_val,
                    IS_ACTIVE=is_active_flag,
                    EXT_ATTRS=ext_json_str,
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
            saved_id = int(pk[0])
            write_audit_log(
                conn,
                "RECON_RPT_SHARED_LOV",
                saved_id,
                "CREATE_SHARED_LOV",
                ctx.username,
                new_data={"code": code_val, "lov_type": lov_type_val, "df_version": layout.version, "ext_attrs": merged_ext},
            )
        else:
            assert old_row is not None
            saved_id = int(old_row["ID"])
            invalidate_lov_sql_cache(conn, old_row["DATA_SOURCE_ID"], old_row["SQL_TEXT"])
            invalidate_lov_sql_cache(conn, ds_id, clean_sql)
            new_rv = int(old_row["ROW_VERSION"]) + 1
            conn.execute(
                recon_rpt_shared_lov.update()
                .where(recon_rpt_shared_lov.c.ID == saved_id)
                .values(
                    NAME=name_val[:200],
                    DESCRIPTION=desc_val[:1000] if desc_val else None,
                    LOV_TYPE=lov_type_val,
                    DATA_SOURCE_ID=ds_id,
                    SQL_TEXT=clean_sql,
                    LOOKUP_TYPE=clean_lk,
                    STATIC_JSON=clean_static,
                    CACHE_SECONDS=cache_sec,
                    MAX_ROWS=max_rows_val,
                    IS_ACTIVE=is_active_flag,
                    EXT_ATTRS=ext_json_str,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                    ROW_VERSION=new_rv,
                )
            )
            write_audit_log(
                conn,
                "RECON_RPT_SHARED_LOV",
                saved_id,
                "UPDATE_SHARED_LOV",
                ctx.username,
                old_data={"lov_type": str(old_row["LOV_TYPE"]), "is_active": str(old_row["IS_ACTIVE"])},
                new_data={"lov_type": lov_type_val, "is_active": is_active_flag, "row_version": new_rv, "df_version": layout.version, "ext_attrs": merged_ext},
            )

        saved_row = (
            conn.execute(select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.ID == saved_id))
            .mappings()
            .first()
        )
        assert saved_row is not None
        usages = _query_usages(conn, saved_id)
        ds_map = _ds_names_map(conn)
        data = shared_lov_summary_dict(
            saved_row,
            usage_count=len(usages),
            ds_name=ds_map.get(ds_id) if ds_id is not None else None,
        )
        data["usages"] = usages
        return data


def normalize_lov_core_context(context_values: dict[str, Any] | None) -> dict[str, Any]:
    """Chuẩn hóa ngữ cảnh các trường CORE theo LOV_TYPE (ẩn cột không thuộc loại LOV hiện tại)."""
    out = dict(context_values or {})
    if "LOV_TYPE" not in out:
        return out
    ltype = str(out.get("LOV_TYPE") or "STATIC").strip().upper()
    out["LOV_TYPE"] = ltype
    if ltype != "STATIC":
        out["STATIC_JSON"] = None
    if ltype != "SQL":
        out["DATA_SOURCE_ID"] = None
        out["CACHE_SECONDS"] = None
        out["MAX_ROWS"] = None
        out["SQL_TEXT"] = None
    if ltype != "LOOKUP":
        out["LOOKUP_TYPE"] = None
    return out


def has_published_lov_ext_fields() -> bool:
    """Kiểm tra entity LOV đã publish và có ít nhất 1 trường EXT đang hoạt động gắn trên layout hay chưa."""
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.renderer import extract_ext_form_spec

    pub = df_repo.get_published("LOV")
    if pub is None:
        return False
    fields, layout = pub
    ext_fields, _ = extract_ext_form_spec(
        fields,
        layout.layout_json,
        core_columns=set(SHARED_LOV_CORE_COLUMNS),
    )
    return len(ext_fields) > 0


@service
@requires_menu("report_lov", "report_studio", "report_admin", any_of=True)
def validate_shared_lov_ext_fields(
    ctx: Ctx,
    *,
    mode: Literal["new", "edit"],
    lov_id: int | None = None,
    raw_ext_values: dict[str, Any] | None = None,
    context_values: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Kiểm tra & hợp nhất dữ liệu các trường EXT (DFF) của Shared LOV theo metadata PUBLISHED."""
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.coercion import CoercionError, coerce_bool_with_format, coerce_value
    from app.dynamic_form.lov_helper import resolve_lov_options_by_code
    from app.dynamic_form.renderer import extract_ext_form_spec
    from app.dynamic_form.rules import evaluate_readonly_map, evaluate_visibility_map
    from app.dynamic_form.validation import validate_field_value

    pub = df_repo.get_published("LOV")
    if pub is None:
        return {}
    fields, layout = pub
    ext_fields, _ = extract_ext_form_spec(
        fields,
        layout.layout_json,
        core_columns=set(SHARED_LOV_CORE_COLUMNS),
    )
    if not ext_fields:
        return {}

    existing_ext: dict[str, Any] = {}
    if mode == "edit" and lov_id is not None:
        engine = db_engine.get_recon_engine()
        with engine.connect() as conn:
            raw_ext_col = conn.execute(
                select(recon_rpt_shared_lov.c.EXT_ATTRS).where(recon_rpt_shared_lov.c.ID == int(lov_id))
            ).scalar_one_or_none()
            existing_ext = _parse_ext_attrs(raw_ext_col)

    role_codes = {r.value if hasattr(r, "value") else str(r) for r in ctx.roles}
    ext_by_code = {f.field_code: f for f in ext_fields}
    ext_codes = set(ext_by_code.keys())
    locked_codes: set[str] = {
        f.field_code
        for f in ext_fields
        if f.readonly
        or (mode == "edit" and f.immutable_on_edit)
        or any(f.role_rules.get(rc) in ("HIDDEN", "READONLY") for rc in role_codes)
    }

    submitted = dict(raw_ext_values or {})
    eval_values: dict[str, Any] = normalize_lov_core_context(context_values)
    eval_values.update(existing_ext)
    if mode == "new":
        for f in ext_fields:
            if f.field_code in locked_codes and f.field_code not in eval_values and f.default_value not in (None, ""):
                try:
                    eval_values[f.field_code] = coerce_value(f.data_type, f.default_value, f.format_json)
                except CoercionError:
                    eval_values[f.field_code] = f.default_value
    for k, v in submitted.items():
        if k in ext_codes and k not in locked_codes:
            f_meta = ext_by_code[k]
            if f_meta.data_type == "BOOL" and isinstance(v, bool):
                eval_values[k] = coerce_bool_with_format(v, f_meta.format_json)
            else:
                eval_values[k] = v

    if "LOV_TYPE" in eval_values:
        active_all = [f for f in fields if f.status == "ACTIVE"]
        vis_map = evaluate_visibility_map(active_all, eval_values)
    else:
        vis_map = evaluate_visibility_map(ext_fields, eval_values)
    ro_map = evaluate_readonly_map(ext_fields, eval_values, mode=mode)

    field_errors: dict[str, str] = {}
    ext_updates: dict[str, Any] = {}
    for f in ext_fields:
        fc = f.field_code
        is_vis = vis_map.get(fc, True)
        is_ro = ro_map.get(fc, False)
        role_hidden = any(f.role_rules.get(rc) == "HIDDEN" for rc in role_codes)
        role_ro = any(f.role_rules.get(rc) == "READONLY" for rc in role_codes)
        if not is_vis or is_ro or role_hidden or role_ro:
            continue

        raw_val = submitted.get(fc)
        try:
            coerced = coerce_value(f.data_type, raw_val, f.format_json)
        except CoercionError as exc:
            field_errors[fc] = str(exc)
            continue

        lov_vals: set[str] | None = None
        if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code:
            opts = resolve_lov_options_by_code(ctx, f.lov_code)
            lov_vals = {o["value"] for o in opts}
        err_msg = validate_field_value(f, coerced, lov_values=lov_vals)
        if err_msg:
            field_errors[fc] = err_msg
            continue
        ext_updates[fc] = coerced

    if field_errors:
        first_msg = next(iter(field_errors.values()))
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            first_msg,
            details={"field_errors": field_errors},
        )

    merged_ext = dict(existing_ext)
    merged_ext.update(ext_updates)
    return merged_ext
