"""Repository đọc/ghi metadata Dynamic Form, versioning & cache (Task 115)."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, update

import app.db.engine as db_engine
from app.core.time import utc_now_naive
from app.db.metadata import recon_df_entity, recon_df_field, recon_df_layout
from app.dynamic_form.errors import DynamicFormError
from app.dynamic_form.models import EntityMeta, FieldMeta, LayoutMeta

# Cache trong bộ nhớ: (db_key, entity_code) -> (fields, layout) của bản PUBLISHED hiện tại
_PUBLISHED_CACHE: dict[tuple[str, str], tuple[list[FieldMeta], LayoutMeta]] = {}
_ENTITY_CACHE: dict[tuple[str, str], EntityMeta] = {}


def _db_key() -> str:
    try:
        return str(db_engine.get_recon_engine().url)
    except Exception:
        return "default"


def _now() -> datetime:
    return utc_now_naive()


def clear_cache(entity_code: str | None = None) -> None:
    """Xóa cache metadata (toàn bộ hoặc theo entity_code)."""
    if entity_code is None:
        _PUBLISHED_CACHE.clear()
        _ENTITY_CACHE.clear()
    else:
        for k in [k for k in _PUBLISHED_CACHE if k[1] == entity_code]:
            _PUBLISHED_CACHE.pop(k, None)
        for k in [k for k in _ENTITY_CACHE if k[1] == entity_code]:
            _ENTITY_CACHE.pop(k, None)


def _json_loads_dict(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _json_loads_opt_dict(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _json_dumps(obj: Any) -> str | None:
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False)


def field_to_dict(f: FieldMeta) -> dict[str, Any]:
    """Chuyển FieldMeta sang dict chuẩn hóa."""
    return asdict(f)


def dict_to_field(d: dict[str, Any]) -> FieldMeta:
    """Khôi phục FieldMeta từ dict snapshot."""
    return FieldMeta(
        entity_code=str(d["entity_code"]),
        field_code=str(d["field_code"]),
        label=str(d["label"]),
        data_type=d.get("data_type", "TEXT"),
        storage=d.get("storage", "EXT"),
        column_name=d.get("column_name"),
        help_text=d.get("help_text"),
        required=bool(d.get("required", False)),
        default_value=d.get("default_value"),
        lov_code=d.get("lov_code"),
        lov_binds=dict(d.get("lov_binds") or {}),
        format_json=dict(d.get("format_json") or {}),
        validation_json=dict(d.get("validation_json") or {}),
        visible_when=copy.deepcopy(d.get("visible_when")),
        readonly_when=copy.deepcopy(d.get("readonly_when")),
        readonly=bool(d.get("readonly", False)),
        immutable_on_edit=bool(d.get("immutable_on_edit", False)),
        searchable=bool(d.get("searchable", False)),
        show_in_list=bool(d.get("show_in_list", False)),
        role_rules=dict(d.get("role_rules") or {}),
        status=d.get("status", "ACTIVE"),
    )


def _row_to_entity(row: Any) -> EntityMeta:
    return EntityMeta(
        entity_code=row.ENTITY_CODE,
        entity_name=row.ENTITY_NAME,
        table_name=row.TABLE_NAME,
        pk_column=row.PK_COLUMN,
        ext_column=row.EXT_COLUMN or "EXT_ATTRS",
        list_title_field=row.LIST_TITLE_FIELD,
        list_subtitle_field=row.LIST_SUBTITLE_FIELD,
        menu_code=row.MENU_CODE,
        is_active=bool(row.IS_ACTIVE),
    )


def _row_to_field(row: Any) -> FieldMeta:
    return FieldMeta(
        entity_code=row.ENTITY_CODE,
        field_code=row.FIELD_CODE,
        label=row.LABEL,
        data_type=row.DATA_TYPE,
        storage=row.STORAGE,
        column_name=row.COLUMN_NAME,
        help_text=row.HELP_TEXT,
        required=bool(row.REQUIRED),
        default_value=row.DEFAULT_VALUE,
        lov_code=row.LOV_CODE,
        lov_binds=_json_loads_dict(row.LOV_BINDS_JSON),
        format_json=_json_loads_dict(row.FORMAT_JSON),
        validation_json=_json_loads_dict(row.VALIDATION_JSON),
        visible_when=_json_loads_opt_dict(row.VISIBLE_WHEN),
        readonly_when=_json_loads_opt_dict(row.READONLY_WHEN),
        readonly=bool(row.READONLY),
        immutable_on_edit=bool(row.IMMUTABLE_ON_EDIT),
        searchable=bool(row.SEARCHABLE),
        show_in_list=bool(row.SHOW_IN_LIST),
        role_rules=_json_loads_dict(row.ROLE_RULES_JSON),
        status=row.STATUS,
    )


def _row_to_layout(row: Any) -> LayoutMeta:
    fields_raw = None
    if row.FIELDS_JSON:
        try:
            parsed = json.loads(row.FIELDS_JSON)
            if isinstance(parsed, list):
                fields_raw = parsed
        except Exception:
            fields_raw = None
    return LayoutMeta(
        entity_code=row.ENTITY_CODE,
        version=int(row.VERSION),
        status=row.STATUS,
        layout_json=_json_loads_dict(row.LAYOUT_JSON),
        fields_json=fields_raw,
        note=row.NOTE,
        published_by=row.PUBLISHED_BY,
        published_at=row.PUBLISHED_AT,
        updated_by=row.UPDATED_BY,
        updated_at=row.UPDATED_AT,
    )


def list_entities(active_only: bool = True) -> list[EntityMeta]:
    """Liệt kê các entity đã đăng ký Dynamic Form."""
    engine = db_engine.get_recon_engine()
    stmt = select(recon_df_entity).order_by(recon_df_entity.c.ENTITY_CODE)
    if active_only:
        stmt = stmt.where(recon_df_entity.c.IS_ACTIVE == 1)
    with engine.connect() as conn:
        return [_row_to_entity(r) for r in conn.execute(stmt).all()]


def get_entity(entity_code: str, *, use_cache: bool = True) -> EntityMeta | None:
    """Lấy thông tin một entity theo mã."""
    key = (_db_key(), entity_code)
    if use_cache and key in _ENTITY_CACHE:
        return copy.deepcopy(_ENTITY_CACHE[key])
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        row = conn.execute(select(recon_df_entity).where(recon_df_entity.c.ENTITY_CODE == entity_code)).first()
    if row is None:
        return None
    ent = _row_to_entity(row)
    _ENTITY_CACHE[key] = copy.deepcopy(ent)
    return ent


def upsert_entity(entity: EntityMeta, actor: str) -> None:
    """Tạo hoặc cập nhật đăng ký entity."""
    engine = db_engine.get_recon_engine()
    now = _now()
    with engine.begin() as conn:
        exists = conn.execute(
            select(recon_df_entity.c.ENTITY_CODE).where(recon_df_entity.c.ENTITY_CODE == entity.entity_code)
        ).first()
        values = {
            "ENTITY_NAME": entity.entity_name,
            "TABLE_NAME": entity.table_name,
            "PK_COLUMN": entity.pk_column,
            "EXT_COLUMN": entity.ext_column or "EXT_ATTRS",
            "LIST_TITLE_FIELD": entity.list_title_field,
            "LIST_SUBTITLE_FIELD": entity.list_subtitle_field,
            "MENU_CODE": entity.menu_code,
            "IS_ACTIVE": 1 if entity.is_active else 0,
            "UPDATED_BY": actor,
            "UPDATED_AT": now,
        }
        if exists:
            conn.execute(update(recon_df_entity).where(recon_df_entity.c.ENTITY_CODE == entity.entity_code).values(**values))
        else:
            conn.execute(
                insert(recon_df_entity).values(
                    ENTITY_CODE=entity.entity_code,
                    CREATED_BY=actor,
                    CREATED_AT=now,
                    **values,
                )
            )
    clear_cache(entity.entity_code)


def delete_entity(entity_code: str) -> None:
    """Xóa một entity cùng toàn bộ field và layout liên quan."""
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        conn.execute(delete(recon_df_layout).where(recon_df_layout.c.ENTITY_CODE == entity_code))
        conn.execute(delete(recon_df_field).where(recon_df_field.c.ENTITY_CODE == entity_code))
        conn.execute(delete(recon_df_entity).where(recon_df_entity.c.ENTITY_CODE == entity_code))
    clear_cache(entity_code)


def _save_draft_conn(
    conn: Connection,
    entity_code: str,
    fields: list[FieldMeta],
    layout: dict[str, Any],
    actor: str,
) -> None:
    now = _now()
    conn.execute(delete(recon_df_field).where(recon_df_field.c.ENTITY_CODE == entity_code))
    if fields:
        conn.execute(
            insert(recon_df_field),
            [
                {
                    "ENTITY_CODE": entity_code,
                    "FIELD_CODE": f.field_code,
                    "LABEL": f.label,
                    "HELP_TEXT": f.help_text,
                    "DATA_TYPE": f.data_type,
                    "STORAGE": f.storage,
                    "COLUMN_NAME": f.column_name,
                    "REQUIRED": 1 if f.required else 0,
                    "DEFAULT_VALUE": f.default_value,
                    "LOV_CODE": f.lov_code,
                    "LOV_BINDS_JSON": _json_dumps(f.lov_binds) if f.lov_binds else None,
                    "FORMAT_JSON": _json_dumps(f.format_json) if f.format_json else None,
                    "VALIDATION_JSON": _json_dumps(f.validation_json) if f.validation_json else None,
                    "VISIBLE_WHEN": _json_dumps(f.visible_when) if f.visible_when else None,
                    "READONLY_WHEN": _json_dumps(f.readonly_when) if f.readonly_when else None,
                    "READONLY": 1 if f.readonly else 0,
                    "IMMUTABLE_ON_EDIT": 1 if f.immutable_on_edit else 0,
                    "SEARCHABLE": 1 if f.searchable else 0,
                    "SHOW_IN_LIST": 1 if f.show_in_list else 0,
                    "ROLE_RULES_JSON": _json_dumps(f.role_rules) if f.role_rules else None,
                    "STATUS": f.status,
                    "CREATED_BY": actor,
                    "CREATED_AT": now,
                    "UPDATED_BY": actor,
                    "UPDATED_AT": now,
                }
                for f in fields
            ],
        )
    draft_exists = conn.execute(
        select(recon_df_layout.c.VERSION).where(
            recon_df_layout.c.ENTITY_CODE == entity_code,
            recon_df_layout.c.VERSION == 0,
        )
    ).first()
    layout_str = json.dumps(layout, ensure_ascii=False)
    if draft_exists:
        conn.execute(
            update(recon_df_layout)
            .where(recon_df_layout.c.ENTITY_CODE == entity_code, recon_df_layout.c.VERSION == 0)
            .values(STATUS="DRAFT", LAYOUT_JSON=layout_str, UPDATED_BY=actor, UPDATED_AT=now)
        )
    else:
        conn.execute(
            insert(recon_df_layout).values(
                ENTITY_CODE=entity_code,
                VERSION=0,
                STATUS="DRAFT",
                LAYOUT_JSON=layout_str,
                FIELDS_JSON=None,
                UPDATED_BY=actor,
                UPDATED_AT=now,
            )
        )


def save_draft(entity_code: str, fields: list[FieldMeta], layout: dict[str, Any], actor: str) -> None:
    """Lưu bản nháp (version=0) của entity trong 1 transaction."""
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        ent = conn.execute(
            select(recon_df_entity.c.ENTITY_CODE).where(recon_df_entity.c.ENTITY_CODE == entity_code)
        ).first()
        if ent is None:
            raise DynamicFormError("ENTITY_NOT_FOUND", f"Không tìm thấy entity {entity_code}.")
        _save_draft_conn(conn, entity_code, fields, layout, actor)


def get_draft(entity_code: str) -> tuple[list[FieldMeta], LayoutMeta]:
    """Đọc bản nháp (fields + layout version=0). Nếu chưa có, trả nháp rỗng mặc định."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        f_rows = conn.execute(
            select(recon_df_field)
            .where(recon_df_field.c.ENTITY_CODE == entity_code)
            .order_by(recon_df_field.c.FIELD_CODE)
        ).all()
        l_row = conn.execute(
            select(recon_df_layout).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.VERSION == 0,
            )
        ).first()
    fields = [_row_to_field(r) for r in f_rows]
    if l_row is None:
        layout = LayoutMeta(
            entity_code=entity_code,
            version=0,
            status="DRAFT",
            layout_json={"tabs": [{"code": "MAIN", "label": "Thông tin chung", "sections": [{"code": "SEC_1", "label": "Chung", "rows": []}]}]},
        )
    else:
        layout = _row_to_layout(l_row)
    return fields, layout


def get_published(entity_code: str) -> tuple[list[FieldMeta], LayoutMeta] | None:
    """Đọc bản PUBLISHED hiện tại (dùng cache in-memory)."""
    key = (_db_key(), entity_code)
    if key in _PUBLISHED_CACHE:
        fields, layout = _PUBLISHED_CACHE[key]
        return copy.deepcopy(fields), copy.deepcopy(layout)

    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        l_row = conn.execute(
            select(recon_df_layout).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.STATUS == "PUBLISHED",
            )
        ).first()
    if l_row is None:
        return None
    layout = _row_to_layout(l_row)
    fields = [dict_to_field(d) for d in (layout.fields_json or [])]
    _PUBLISHED_CACHE[key] = (copy.deepcopy(fields), copy.deepcopy(layout))
    return fields, layout


def list_versions(entity_code: str) -> list[LayoutMeta]:
    """Liệt kê tất cả các phiên bản (bao gồm DRAFT=0 và các version đã publish)."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            select(recon_df_layout)
            .where(recon_df_layout.c.ENTITY_CODE == entity_code)
            .order_by(recon_df_layout.c.VERSION.desc())
        ).all()
    return [_row_to_layout(r) for r in rows]


def list_ever_published_field_codes(entity_code: str) -> set[str]:
    """Trả về tập hợp tất cả field_code từng xuất hiện trong các phiên bản đã publish (VERSION > 0)."""
    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            select(recon_df_layout.c.FIELDS_JSON).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.VERSION > 0,
            )
        ).all()
    codes: set[str] = set()
    for (raw_fields,) in rows:
        if not raw_fields:
            continue
        try:
            parsed = json.loads(raw_fields)
        except Exception:
            continue
        if isinstance(parsed, list):
            for item in parsed:
                if isinstance(item, dict) and item.get("field_code"):
                    codes.add(str(item["field_code"]))
    return codes


def publish(entity_code: str, note: str | None, actor: str) -> int:
    """Publish bản nháp thành phiên bản PUBLISHED mới trong 1 transaction."""
    engine = db_engine.get_recon_engine()
    now = _now()
    with engine.begin() as conn:
        draft_row = conn.execute(
            select(recon_df_layout).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.VERSION == 0,
            )
        ).first()
        if draft_row is None:
            raise DynamicFormError("DRAFT_NOT_FOUND", f"Chưa có bản nháp cho {entity_code}.")

        f_rows = conn.execute(
            select(recon_df_field)
            .where(recon_df_field.c.ENTITY_CODE == entity_code)
            .order_by(recon_df_field.c.FIELD_CODE)
        ).all()
        fields_snapshot = [field_to_dict(_row_to_field(r)) for r in f_rows]

        max_ver = conn.execute(
            select(func.coalesce(func.max(recon_df_layout.c.VERSION), 0)).where(
                recon_df_layout.c.ENTITY_CODE == entity_code
            )
        ).scalar_one()
        next_ver = int(max_ver) + 1

        conn.execute(
            update(recon_df_layout)
            .where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.STATUS == "PUBLISHED",
            )
            .values(STATUS="ARCHIVED", UPDATED_BY=actor, UPDATED_AT=now)
        )
        conn.execute(
            insert(recon_df_layout).values(
                ENTITY_CODE=entity_code,
                VERSION=next_ver,
                STATUS="PUBLISHED",
                LAYOUT_JSON=draft_row.LAYOUT_JSON,
                FIELDS_JSON=json.dumps(fields_snapshot, ensure_ascii=False),
                NOTE=note,
                PUBLISHED_BY=actor,
                PUBLISHED_AT=now,
                UPDATED_BY=actor,
                UPDATED_AT=now,
            )
        )
    clear_cache(entity_code)
    return next_ver


def restore_version_to_draft(entity_code: str, version: int, actor: str) -> None:
    """Khôi phục snapshot của một version cũ vào bản nháp (không tự publish)."""
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        ver_row = conn.execute(
            select(recon_df_layout).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.VERSION == version,
            )
        ).first()
        if ver_row is None:
            raise DynamicFormError("VERSION_NOT_FOUND", f"Không tìm thấy phiên bản v{version} của {entity_code}.")
        layout = _row_to_layout(ver_row)
        fields = [dict_to_field(d) for d in (layout.fields_json or [])]
        _save_draft_conn(conn, entity_code, fields, layout.layout_json, actor)


def discard_draft(entity_code: str, actor: str) -> None:
    """Hủy bản nháp hiện tại bằng cách nạp lại từ bản PUBLISHED đang hoạt động."""
    pub = get_published(entity_code)
    if pub is None:
        raise DynamicFormError("PUBLISHED_NOT_FOUND", f"Chưa có phiên bản PUBLISHED cho {entity_code}.")
    fields, layout = pub
    save_draft(entity_code, fields, layout.layout_json, actor)


def unpublish(entity_code: str, actor: str) -> int | None:
    """Chuyển bản PUBLISHED đang hoạt động về ARCHIVED (đưa entity về trạng thái Draft)."""
    engine = db_engine.get_recon_engine()
    now = _now()
    with engine.begin() as conn:
        pub_row = conn.execute(
            select(recon_df_layout.c.VERSION).where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.STATUS == "PUBLISHED",
            )
        ).first()
        if pub_row is None:
            return None
        ver = int(pub_row.VERSION)
        conn.execute(
            update(recon_df_layout)
            .where(
                recon_df_layout.c.ENTITY_CODE == entity_code,
                recon_df_layout.c.STATUS == "PUBLISHED",
            )
            .values(STATUS="ARCHIVED", UPDATED_BY=actor, UPDATED_AT=now)
        )
    clear_cache(entity_code)
    return ver


def update_field_show_in_list(
    entity_code: str,
    field_code: str,
    show_in_list: bool,
    actor: str = "system",
) -> None:
    """Cập nhật cờ show_in_list trực tiếp trên cả bản nháp RECON_DF_FIELD và bản PUBLISHED (nếu có)."""
    code = str(entity_code).strip().upper()
    fc = str(field_code).strip()
    flag = 1 if show_in_list else 0
    now = _now()
    engine = db_engine.get_recon_engine()
    with engine.begin() as conn:
        conn.execute(
            update(recon_df_field)
            .where(
                recon_df_field.c.ENTITY_CODE == code,
                recon_df_field.c.FIELD_CODE == fc,
                recon_df_field.c.STORAGE == "EXT",
            )
            .values(SHOW_IN_LIST=flag, UPDATED_BY=actor, UPDATED_AT=now)
        )
        pub_row = conn.execute(
            select(recon_df_layout.c.VERSION, recon_df_layout.c.FIELDS_JSON).where(
                recon_df_layout.c.ENTITY_CODE == code,
                recon_df_layout.c.STATUS == "PUBLISHED",
            )
        ).first()
        if pub_row is not None and pub_row.FIELDS_JSON:
            try:
                parsed = json.loads(pub_row.FIELDS_JSON)
            except Exception:
                parsed = None
            if isinstance(parsed, list):
                updated_snapshot = False
                for item in parsed:
                    if isinstance(item, dict) and str(item.get("field_code")) == fc and str(item.get("storage") or "EXT") == "EXT":
                        item["show_in_list"] = bool(show_in_list)
                        updated_snapshot = True
                if updated_snapshot:
                    conn.execute(
                        update(recon_df_layout)
                        .where(
                            recon_df_layout.c.ENTITY_CODE == code,
                            recon_df_layout.c.VERSION == int(pub_row.VERSION),
                        )
                        .values(
                            FIELDS_JSON=json.dumps(parsed, ensure_ascii=False),
                            UPDATED_BY=actor,
                            UPDATED_AT=now,
                        )
                    )
    clear_cache(code)
