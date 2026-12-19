"""Repository SQLAlchemy Core cho AI Engineering Playbook & Screen Knowledge Base (Task 999).

Hỗ trợ song song SQLite và Oracle:
- Chỉ dùng SQLAlchemy Core (``select``, ``insert``, ``update``, ``delete``).
- Dùng ``pk_from_insert`` từ ``app/db/helpers.py`` (tuân thủ ``DB-002``).
- Giải mã an toàn các cột JSON text (``BUSINESS_PITFALLS_JSON``, ``TECH_PITFALLS_JSON``,
  ``META_JSON``, ``SNAPSHOT_JSON``) với fallback sạch khi dữ liệu rỗng hoặc lỗi định dạng.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Connection, and_, case, delete, desc, func, or_, select

from app.core.time import to_iso
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_audit_log,
    recon_kb_item,
    recon_kb_item_revision,
    recon_kb_project,
)

# ---------------------------------------------------------------------------
# JSON Text helpers (tương thích cột Text SQLite & CLOB Oracle)
# ---------------------------------------------------------------------------


def _parse_json_list(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [dict(x) if isinstance(x, dict) else {"detail": str(x)} for x in raw]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [dict(x) if isinstance(x, dict) else {"detail": str(x)} for x in parsed]
        except ValueError:
            return []
    return []


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def _dump_json(value: Any, *, default: Any) -> str:
    if value is None:
        return json.dumps(default, ensure_ascii=False)
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _prepare_item_values(values: dict[str, Any]) -> dict[str, Any]:
    prepared = dict(values)
    if "BUSINESS_PITFALLS_JSON" in prepared:
        prepared["BUSINESS_PITFALLS_JSON"] = _dump_json(prepared["BUSINESS_PITFALLS_JSON"], default=[])
    if "TECH_PITFALLS_JSON" in prepared:
        prepared["TECH_PITFALLS_JSON"] = _dump_json(prepared["TECH_PITFALLS_JSON"], default=[])
    if "META_JSON" in prepared:
        prepared["META_JSON"] = _dump_json(prepared["META_JSON"], default={})
    return prepared


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def serialize_project(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "tech_stack_summary": str(row["TECH_STACK_SUMMARY"] or ""),
        "description": str(row["DESCRIPTION"] or ""),
        "is_system": str(row["IS_SYSTEM"] or "N").upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
    }


def serialize_item(row: Any) -> dict[str, Any]:
    has_content = "CONTENT_MD" in row
    has_prompt = "PROMPT_CORE_MD" in row
    has_meta = "META_JSON" in row
    return {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "project_code": str(row["PROJECT_CODE"]),
        "title": str(row["TITLE"]),
        "category": str(row["CATEGORY"]),
        "scope_tier": str(row["SCOPE_TIER"]),
        "stack_pack_code": str(row["STACK_PACK_CODE"]) if row["STACK_PACK_CODE"] else None,
        "archetype_code": str(row["ARCHETYPE_CODE"]) if row["ARCHETYPE_CODE"] else None,
        "summary": str(row["SUMMARY"] or ""),
        "content_md": str(row["CONTENT_MD"] or "") if has_content else "",
        "prompt_core_md": (
            str(row["PROMPT_CORE_MD"]) if (has_prompt and row["PROMPT_CORE_MD"] is not None) else ""
        ),
        "business_pitfalls": _parse_json_list(row["BUSINESS_PITFALLS_JSON"]),
        "tech_pitfalls": _parse_json_list(row["TECH_PITFALLS_JSON"]),
        "meta": _parse_json_dict(row["META_JSON"]) if has_meta else {},
        "source_ref": str(row["SOURCE_REF"]) if row["SOURCE_REF"] else None,
        "item_version": int(row["ITEM_VERSION"] or 1),
        "is_active": str(row["IS_ACTIVE"] or "Y").upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]) if row["UPDATED_BY"] else None,
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
    }


def serialize_revision(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "item_id": int(row["ITEM_ID"]),
        "item_version": int(row["ITEM_VERSION"]),
        "snapshot": _parse_json_dict(row["SNAPSHOT_JSON"]),
        "change_note": str(row["CHANGE_NOTE"] or ""),
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
    }


# ---------------------------------------------------------------------------
# RECON_KB_PROJECT
# ---------------------------------------------------------------------------


def list_projects(conn: Connection) -> list[dict[str, Any]]:
    stmt = select(recon_kb_project).order_by(
        desc(recon_kb_project.c.IS_SYSTEM),
        recon_kb_project.c.CODE.asc(),
    )
    rows = conn.execute(stmt).mappings().all()
    return [serialize_project(r) for r in rows]


def get_project_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    norm_code = code.strip().upper()
    row = (
        conn.execute(select(recon_kb_project).where(recon_kb_project.c.CODE == norm_code))
        .mappings()
        .first()
    )
    return serialize_project(row) if row is not None else None


def insert_project(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_kb_project.insert().values(**values))
    return pk_from_insert(res)


# ---------------------------------------------------------------------------
# RECON_KB_ITEM
# ---------------------------------------------------------------------------


def count_items(conn: Connection) -> int:
    val = conn.execute(select(func.count()).select_from(recon_kb_item)).scalar_one()
    return int(val or 0)


def sum_item_version_signature(conn: Connection) -> int:
    """Chữ ký O(1) tổng (ITEM_VERSION + ROW_VERSION) để cache kiểm tra backfill mà không đọc CLOB."""
    val = conn.execute(
        select(
            func.coalesce(
                func.sum(recon_kb_item.c.ITEM_VERSION + recon_kb_item.c.ROW_VERSION),
                0,
            )
        ).select_from(recon_kb_item)
    ).scalar_one()
    return int(val or 0)


def list_deleted_reconhub_blueprint_codes(conn: Connection) -> set[str]:
    """Lấy tập mã SCREEN_BLUEPRINT của RECONHUB đã bị Admin chủ động xóa (từ RECON_AUDIT_LOG)."""
    stmt = select(recon_audit_log.c.OLD_JSON).where(
        and_(
            recon_audit_log.c.ENTITY == "KB_ITEM",
            recon_audit_log.c.ACTION == "DELETE",
        )
    )
    rows = conn.execute(stmt).scalars().all()
    deleted_codes: set[str] = set()
    for raw in rows:
        parsed = _parse_json_dict(raw)
        if (
            str(parsed.get("project_code") or "").strip().upper() == "RECONHUB"
            and str(parsed.get("category") or "").strip().upper() == "SCREEN_BLUEPRINT"
            and parsed.get("code")
        ):
            deleted_codes.add(str(parsed["code"]).strip().upper())
    return deleted_codes


_LIGHT_META_JSON_COL = case(
    (recon_kb_item.c.ARCHETYPE_CODE == "TASK_ARTIFACT", None),
    else_=recon_kb_item.c.META_JSON,
).label("META_JSON")

_CONTEXT_META_JSON_COL = case(
    (recon_kb_item.c.ARCHETYPE_CODE == "TASK_ARTIFACT", None),
    (recon_kb_item.c.CATEGORY == "SCREEN_BLUEPRINT", None),
    else_=recon_kb_item.c.META_JSON,
).label("META_JSON")

_OVERVIEW_COLUMNS = (
    recon_kb_item.c.ID,
    recon_kb_item.c.CODE,
    recon_kb_item.c.PROJECT_CODE,
    recon_kb_item.c.TITLE,
    recon_kb_item.c.CATEGORY,
    recon_kb_item.c.SCOPE_TIER,
    recon_kb_item.c.STACK_PACK_CODE,
    recon_kb_item.c.ARCHETYPE_CODE,
    recon_kb_item.c.SUMMARY,
    recon_kb_item.c.PROMPT_CORE_MD,
    recon_kb_item.c.BUSINESS_PITFALLS_JSON,
    recon_kb_item.c.TECH_PITFALLS_JSON,
    _LIGHT_META_JSON_COL,
    recon_kb_item.c.SOURCE_REF,
    recon_kb_item.c.ITEM_VERSION,
    recon_kb_item.c.IS_ACTIVE,
    recon_kb_item.c.CREATED_BY,
    recon_kb_item.c.CREATED_AT,
    recon_kb_item.c.UPDATED_BY,
    recon_kb_item.c.UPDATED_AT,
    recon_kb_item.c.ROW_VERSION,
)

_UI_OVERVIEW_COLUMNS = (
    recon_kb_item.c.ID,
    recon_kb_item.c.CODE,
    recon_kb_item.c.PROJECT_CODE,
    recon_kb_item.c.TITLE,
    recon_kb_item.c.CATEGORY,
    recon_kb_item.c.SCOPE_TIER,
    recon_kb_item.c.STACK_PACK_CODE,
    recon_kb_item.c.ARCHETYPE_CODE,
    recon_kb_item.c.SUMMARY,
    recon_kb_item.c.BUSINESS_PITFALLS_JSON,
    recon_kb_item.c.TECH_PITFALLS_JSON,
    recon_kb_item.c.SOURCE_REF,
    recon_kb_item.c.ITEM_VERSION,
    recon_kb_item.c.IS_ACTIVE,
    recon_kb_item.c.CREATED_BY,
    recon_kb_item.c.CREATED_AT,
    recon_kb_item.c.UPDATED_BY,
    recon_kb_item.c.UPDATED_AT,
    recon_kb_item.c.ROW_VERSION,
)


def list_items(
    conn: Connection,
    *,
    search: str | None = None,
    category: str | None = None,
    scope_tier: str | None = None,
    project_code: str | None = None,
    stack_pack_code: str | None = None,
    only_active: bool = True,
    view_mode: str | None = None,
    include_content: bool = True,
    include_meta: bool = True,
    include_prompt: bool = True,
) -> list[dict[str, Any]]:
    conditions: list[Any] = []
    if only_active:
        conditions.append(recon_kb_item.c.IS_ACTIVE == "Y")

    if view_mode:
        mode_norm = view_mode.strip().upper()
        if mode_norm == "BLUEPRINTS":
            conditions.append(recon_kb_item.c.CATEGORY == "SCREEN_BLUEPRINT")
        elif mode_norm == "STANDARDS":
            conditions.append(recon_kb_item.c.CATEGORY != "SCREEN_BLUEPRINT")

    if category:
        cat_norm = category.strip().upper()
        if cat_norm == "TASK_ARTIFACT":
            conditions.append(
                or_(
                    recon_kb_item.c.CATEGORY == "TASK_ARTIFACT",
                    recon_kb_item.c.ARCHETYPE_CODE == "TASK_ARTIFACT",
                )
            )
        elif cat_norm == "PRD_SPEC_ADR":
            conditions.append(
                and_(
                    recon_kb_item.c.CATEGORY == "PRD_SPEC_ADR",
                    or_(
                        recon_kb_item.c.ARCHETYPE_CODE.is_(None),
                        recon_kb_item.c.ARCHETYPE_CODE != "TASK_ARTIFACT",
                    ),
                )
            )
        elif cat_norm:
            conditions.append(recon_kb_item.c.CATEGORY == cat_norm)

    if scope_tier:
        tier_norm = scope_tier.strip().upper()
        if tier_norm:
            conditions.append(recon_kb_item.c.SCOPE_TIER == tier_norm)

    if project_code:
        proj_norm = project_code.strip().upper()
        if proj_norm:
            conditions.append(recon_kb_item.c.PROJECT_CODE == proj_norm)

    if stack_pack_code:
        pack_norm = stack_pack_code.strip()
        if pack_norm:
            conditions.append(recon_kb_item.c.STACK_PACK_CODE == pack_norm)

    if search:
        kw = search.strip().lower()
        if kw:
            pattern = f"%{_escape_like(kw)}%"
            non_task_meta = case(
                (recon_kb_item.c.ARCHETYPE_CODE == "TASK_ARTIFACT", ""),
                else_=func.coalesce(recon_kb_item.c.META_JSON, ""),
            )
            conditions.append(
                or_(
                    func.lower(recon_kb_item.c.CODE).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.TITLE).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.SUMMARY).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.CONTENT_MD).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.ARCHETYPE_CODE).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.STACK_PACK_CODE).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.SOURCE_REF).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.BUSINESS_PITFALLS_JSON).like(pattern, escape="\\"),
                    func.lower(recon_kb_item.c.TECH_PITFALLS_JSON).like(pattern, escape="\\"),
                    func.lower(non_task_meta).like(pattern, escape="\\"),
                )
            )

    tier_rank = case(
        (recon_kb_item.c.SCOPE_TIER == "UNIVERSAL", 0),
        (recon_kb_item.c.SCOPE_TIER == "STACK_PACK", 1),
        else_=2,
    )
    if include_content:
        stmt = select(recon_kb_item)
    elif not include_meta and not include_prompt:
        stmt = select(*_UI_OVERVIEW_COLUMNS)
    else:
        cols = list(_OVERVIEW_COLUMNS)
        if not include_prompt:
            cols.remove(recon_kb_item.c.PROMPT_CORE_MD)
        if not include_meta:
            cols.remove(_LIGHT_META_JSON_COL)
        stmt = select(*cols)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    stmt = stmt.order_by(
        tier_rank.asc(),
        recon_kb_item.c.CATEGORY.asc(),
        recon_kb_item.c.PROJECT_CODE.asc(),
        recon_kb_item.c.CODE.asc(),
    )
    rows = conn.execute(stmt).mappings().all()
    return [serialize_item(r) for r in rows]


def list_overview_stats_and_blueprints(
    conn: Connection,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Truy vấn nhẹ chỉ lấy thống kê tầng/loại và ``META_JSON`` của Screen Blueprint đang hoạt động."""
    bp_meta_col = case(
        (recon_kb_item.c.CATEGORY == "SCREEN_BLUEPRINT", recon_kb_item.c.META_JSON),
        else_=None,
    ).label("BP_META_JSON")
    stmt = select(
        recon_kb_item.c.CODE,
        recon_kb_item.c.CATEGORY,
        recon_kb_item.c.SCOPE_TIER,
        bp_meta_col,
    ).where(recon_kb_item.c.IS_ACTIVE == "Y")
    rows = conn.execute(stmt).mappings().all()
    stats = {
        "total": len(rows),
        "universal": 0,
        "stack_pack": 0,
        "project_local": 0,
        "blueprints": 0,
        "standards": 0,
    }
    blueprints: list[dict[str, Any]] = []
    for r in rows:
        tier = str(r["SCOPE_TIER"] or "").upper()
        cat = str(r["CATEGORY"] or "").upper()
        if tier == "UNIVERSAL":
            stats["universal"] += 1
        elif tier == "STACK_PACK":
            stats["stack_pack"] += 1
        elif tier == "PROJECT_LOCAL":
            stats["project_local"] += 1
        if cat == "SCREEN_BLUEPRINT":
            stats["blueprints"] += 1
            blueprints.append(
                {
                    "code": str(r["CODE"] or ""),
                    "category": cat,
                    "meta": _parse_json_dict(r["BP_META_JSON"]),
                }
            )
        else:
            stats["standards"] += 1
    return stats, blueprints


def list_overview_stats_and_blueprint_versions(
    conn: Connection,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """Truy vấn rất nhẹ lấy thống kê và ``(ID, CODE, ROW_VERSION)`` của Screen Blueprint (không đọc ``META_JSON``)."""
    stmt = select(
        recon_kb_item.c.ID,
        recon_kb_item.c.CODE,
        recon_kb_item.c.CATEGORY,
        recon_kb_item.c.SCOPE_TIER,
        recon_kb_item.c.ROW_VERSION,
    ).where(recon_kb_item.c.IS_ACTIVE == "Y")
    rows = conn.execute(stmt).mappings().all()
    stats = {
        "total": len(rows),
        "universal": 0,
        "stack_pack": 0,
        "project_local": 0,
        "blueprints": 0,
        "standards": 0,
    }
    bp_versions: list[dict[str, Any]] = []
    for r in rows:
        tier = str(r["SCOPE_TIER"] or "").upper()
        cat = str(r["CATEGORY"] or "").upper()
        if tier == "UNIVERSAL":
            stats["universal"] += 1
        elif tier == "STACK_PACK":
            stats["stack_pack"] += 1
        elif tier == "PROJECT_LOCAL":
            stats["project_local"] += 1
        if cat == "SCREEN_BLUEPRINT":
            stats["blueprints"] += 1
            bp_versions.append(
                {
                    "id": int(r["ID"]),
                    "code": str(r["CODE"] or ""),
                    "row_version": int(r["ROW_VERSION"] or 1),
                }
            )
        else:
            stats["standards"] += 1
    return stats, bp_versions


def list_blueprint_meta_by_ids(
    conn: Connection,
    item_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """Đọc ``META_JSON`` theo lô ID (chia lô Oracle-safe qua ``chunked_ints``)."""
    out: dict[int, dict[str, Any]] = {}
    for batch in chunked_ints(item_ids):
        stmt = select(recon_kb_item.c.ID, recon_kb_item.c.META_JSON).where(
            recon_kb_item.c.ID.in_(batch)
        )
        for r in conn.execute(stmt).mappings().all():
            out[int(r["ID"])] = _parse_json_dict(r["META_JSON"])
    return out


def list_reconhub_blueprint_meta_rows(conn: Connection) -> list[dict[str, Any]]:
    """Đọc ``CODE, META_JSON`` của ``SCREEN_BLUEPRINT`` thuộc ``RECONHUB`` trong 1 truy vấn duy nhất."""
    stmt = select(
        recon_kb_item.c.ID,
        recon_kb_item.c.CODE,
        recon_kb_item.c.ROW_VERSION,
        recon_kb_item.c.META_JSON,
    ).where(
        and_(
            recon_kb_item.c.PROJECT_CODE == "RECONHUB",
            recon_kb_item.c.CATEGORY == "SCREEN_BLUEPRINT",
        )
    )
    rows = conn.execute(stmt).mappings().all()
    return [
        {
            "id": int(r["ID"]),
            "code": str(r["CODE"] or ""),
            "row_version": int(r["ROW_VERSION"] or 1),
            "meta": _parse_json_dict(r["META_JSON"]),
        }
        for r in rows
    ]


def list_project_context_candidates(
    conn: Connection,
    project_code: str,
) -> list[dict[str, Any]]:
    """Truy vấn nhẹ chỉ mục tài liệu dự án & Task Artifact (không nạp CONTENT_MD, task_files hay META_JSON của SCREEN_BLUEPRINT)."""
    norm_proj = project_code.strip().upper()
    stmt = (
        select(
            recon_kb_item.c.ID,
            recon_kb_item.c.CODE,
            recon_kb_item.c.TITLE,
            recon_kb_item.c.CATEGORY,
            recon_kb_item.c.ARCHETYPE_CODE,
            recon_kb_item.c.SOURCE_REF,
            _CONTEXT_META_JSON_COL,
        )
        .where(
            and_(
                recon_kb_item.c.PROJECT_CODE == norm_proj,
                recon_kb_item.c.IS_ACTIVE == "Y",
            )
        )
        .order_by(recon_kb_item.c.CODE.asc())
    )
    rows = conn.execute(stmt).mappings().all()
    return [
        {
            "id": int(r["ID"]),
            "code": str(r["CODE"]),
            "title": str(r["TITLE"]),
            "category": str(r["CATEGORY"]),
            "archetype_code": str(r["ARCHETYPE_CODE"]) if r["ARCHETYPE_CODE"] else None,
            "source_ref": str(r["SOURCE_REF"]) if r["SOURCE_REF"] else None,
            "meta": _parse_json_dict(r["META_JSON"]),
        }
        for r in rows
    ]


def has_reconhub_blueprint_missing_deep_anatomy(conn: Connection) -> bool:
    """Kiểm tra có ``SCREEN_BLUEPRINT`` nào của ``RECONHUB`` thiếu khóa ``deep_anatomy`` không."""
    stmt = select(recon_kb_item.c.META_JSON).where(
        and_(
            recon_kb_item.c.PROJECT_CODE == "RECONHUB",
            recon_kb_item.c.CATEGORY == "SCREEN_BLUEPRINT",
        )
    )
    rows = conn.execute(stmt).mappings().all()
    if not rows:
        return False
    return any("deep_anatomy" not in _parse_json_dict(r["META_JSON"]) for r in rows)


def get_item_by_id(conn: Connection, item_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_kb_item).where(recon_kb_item.c.ID == int(item_id)))
        .mappings()
        .first()
    )
    return serialize_item(row) if row is not None else None


def get_item_by_project_code(conn: Connection, project_code: str, code: str) -> dict[str, Any] | None:
    norm_proj = project_code.strip().upper()
    norm_code = code.strip().upper()
    row = (
        conn.execute(
            select(recon_kb_item).where(
                and_(
                    recon_kb_item.c.PROJECT_CODE == norm_proj,
                    recon_kb_item.c.CODE == norm_code,
                )
            )
        )
        .mappings()
        .first()
    )
    return serialize_item(row) if row is not None else None


def insert_item(conn: Connection, values: dict[str, Any]) -> int:
    prepared = _prepare_item_values(values)
    res = conn.execute(recon_kb_item.insert().values(**prepared))
    return pk_from_insert(res)


def update_item(
    conn: Connection,
    item_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    prepared = _prepare_item_values(values)
    stmt = recon_kb_item.update().where(recon_kb_item.c.ID == int(item_id))
    if expected_row_version is not None:
        stmt = stmt.where(recon_kb_item.c.ROW_VERSION == int(expected_row_version))
    res = conn.execute(stmt.values(**prepared))
    return int(res.rowcount or 0)


def delete_item(conn: Connection, item_id: int) -> int:
    iid = int(item_id)
    conn.execute(
        delete(recon_kb_item_revision).where(recon_kb_item_revision.c.ITEM_ID == iid)
    )
    res = conn.execute(delete(recon_kb_item).where(recon_kb_item.c.ID == iid))
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# RECON_KB_ITEM_REVISION
# ---------------------------------------------------------------------------


def insert_revision(conn: Connection, values: dict[str, Any]) -> int:
    prepared = dict(values)
    if "SNAPSHOT_JSON" in prepared:
        prepared["SNAPSHOT_JSON"] = _dump_json(prepared["SNAPSHOT_JSON"], default={})
    res = conn.execute(recon_kb_item_revision.insert().values(**prepared))
    return pk_from_insert(res)


def list_revisions(conn: Connection, item_id: int, *, limit: int = 30) -> list[dict[str, Any]]:
    stmt = (
        select(recon_kb_item_revision)
        .where(recon_kb_item_revision.c.ITEM_ID == int(item_id))
        .order_by(
            recon_kb_item_revision.c.ITEM_VERSION.desc(),
            recon_kb_item_revision.c.ID.desc(),
        )
        .limit(max(1, int(limit)))
    )
    rows = conn.execute(stmt).mappings().all()
    return [serialize_revision(r) for r in rows]


def get_revision(conn: Connection, item_id: int, item_version: int) -> dict[str, Any] | None:
    stmt = (
        select(recon_kb_item_revision)
        .where(
            and_(
                recon_kb_item_revision.c.ITEM_ID == int(item_id),
                recon_kb_item_revision.c.ITEM_VERSION == int(item_version),
            )
        )
        .order_by(recon_kb_item_revision.c.ID.desc())
        .limit(1)
    )
    row = conn.execute(stmt).mappings().first()
    return serialize_revision(row) if row is not None else None
