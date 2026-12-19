"""Service Quản trị Kho Tri thức AI Engineering Playbook & Screen Knowledge Base (Task 999).

Trách nhiệm:
- Lazy-seed lần đầu 2 dự án hệ thống (``GLOBAL``, ``RECONHUB``) và toàn bộ 58 mục tri thức
  (8 trụ cột Khung Chuẩn + 27 Hồ sơ Màn hình ReconHub) kèm bản ghi lịch sử ``v1``.
- CRUD mục tri thức & dự án, kiểm soát phiên bản ``ITEM_VERSION`` + lịch sử
  ``RECON_KB_ITEM_REVISION``, khóa lạc quan ``expected_row_version`` (``SEC-001``)
  và bộ lọc chống rò rỉ khóa bí mật trước khi lưu.
- Thăng hạng tầng tri thức (``PROJECT_LOCAL`` -> ``STACK_PACK`` / ``UNIVERSAL``), khôi phục
  phiên bản lịch sử.
- Đồng bộ 2 chiều từ repository ReconHub (không ghi đè Prompt/Cảnh báo lỗi đã tinh chỉnh,
  tùy chọn xuất cây Markdown ra ``docs/ai-playbook/``).
- Biên dịch Prompt Đa-Stack, xem trước chuẩn Đa-AI, đóng gói Starter Kit ``.zip`` và
  Nhập/Hợp nhất gói ``kb-bundle.json`` liên dự án.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.engine.kb_cross_ai_exporter import (
    BUNDLE_SCHEMA_VERSION,
    _sanitize_item_for_export,
    build_starter_kit_zip_bytes,
    filter_items_for_export,
    find_secret_violations,
    list_ai_targets,
    preview_item_for_ai_target,
)
from app.engine.kb_introspector import (
    detect_screen_drift,
    introspect_reconhub_repo,
    scan_dash_page_entries,
    scan_screen_screenshots_manifest,
)
from app.engine.kb_prompt_compiler import (
    DEFAULT_STACK_CODE,
    compile_prompt,
    list_stack_profiles,
)
from app.engine.kb_seed_catalog import _blueprint_specs, build_full_seed_catalog
from app.repo import ai_playbook_repo as kb_repo
from app.schemas.ai_playbook import (
    KbBundleExportOptionsDTO,
    KbBundlePayloadDTO,
    KbItemCreateDTO,
    KbItemUpdateDTO,
    KbProjectCreateDTO,
    KbPromoteTierDTO,
    KbPromptCompileRequestDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import is_admin, requires_menu

_DEFAULT_REPO_ROOT: Path = Path(__file__).resolve().parents[2]

# Cache RAM chữ ký đã kiểm tra backfill theo engine_key -> (count_items, ver_sum, blueprint_specs_count)
_BACKFILL_VERIFIED_CACHE: dict[str, tuple[int, int, int]] = {}

# Cache nhẹ danh sách page_files của SCREEN_BLUEPRINT theo (engine_key, item_id, row_version)
# để màn hình tổng quan/lọc không phải nạp 1.5 MB META_JSON lặp lại.
_BLUEPRINT_PAGE_FILES_CACHE: dict[tuple[str, int, int], list[str]] = {}


def _engine_cache_key(engine: Engine) -> str:
    url = getattr(engine, "url", None)
    return str(url) if url is not None else str(id(engine))


def invalidate_kb_backfill_cache(engine: Engine | None = None) -> None:
    """Xóa cờ cache kiểm tra backfill và cache page_files khi có thay đổi CRUD / Đồng bộ / Nhập gói."""
    if engine is None:
        _BACKFILL_VERIFIED_CACHE.clear()
        _BLUEPRINT_PAGE_FILES_CACHE.clear()
    else:
        ekey = _engine_cache_key(engine)
        _BACKFILL_VERIFIED_CACHE.pop(ekey, None)
        for cache_key in [k for k in _BLUEPRINT_PAGE_FILES_CACHE if k[0] == ekey]:
            _BLUEPRINT_PAGE_FILES_CACHE.pop(cache_key, None)

_AUTO_SCANNED_BLUEPRINT_META_KEYS: tuple[str, ...] = (
    "routes",
    "page_files",
    "menu_codes",
    "services",
    "related_lessons",
    "callback_count",
    "imported_components",
    "deep_anatomy",
    "related_tasks",
    "screenshots",
)

# ---------------------------------------------------------------------------
# Bộ lọc chống lộ khóa bí mật / mật khẩu thực trong nội dung KB (dùng chung engine)
# ---------------------------------------------------------------------------

_SAFE_FILENAME_RE: re.Pattern[str] = re.compile(r"[^A-Za-z0-9_\-]+")


def _assert_no_secrets(payload: Mapping[str, Any]) -> None:
    """Chặn lưu trữ khóa bí mật hoặc mật khẩu thực vào kho tri thức."""
    fields_to_scan = {
        "title": payload.get("title"),
        "summary": payload.get("summary"),
        "content_md": payload.get("content_md"),
        "prompt_core_md": payload.get("prompt_core_md"),
        "source_ref": payload.get("source_ref"),
        "business_pitfalls": payload.get("business_pitfalls"),
        "tech_pitfalls": payload.get("tech_pitfalls"),
        "meta": payload.get("meta"),
    }
    violations = find_secret_violations(fields_to_scan)
    if violations:
        first = violations[0]
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            first["message"],
            details={"field": first["field"], "rule": first["rule"]},
        )


# ---------------------------------------------------------------------------
# Helpers nội bộ
# ---------------------------------------------------------------------------


def _require_admin(ctx: Ctx, action_label: str, *, engine: Engine) -> None:
    if not is_admin(ctx, engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            f"Chỉ quản trị viên mới có quyền {action_label}.",
        )


def _safe_file_slug(code: str, fallback: str = "kb_item") -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", (code or "").strip()).strip("_")
    return cleaned[:64] if cleaned else fallback


def _build_item_snapshot(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "code": str(item.get("code") or ""),
        "project_code": str(item.get("project_code") or "GLOBAL"),
        "title": str(item.get("title") or ""),
        "category": str(item.get("category") or ""),
        "scope_tier": str(item.get("scope_tier") or ""),
        "stack_pack_code": item.get("stack_pack_code"),
        "archetype_code": item.get("archetype_code"),
        "summary": str(item.get("summary") or ""),
        "content_md": str(item.get("content_md") or ""),
        "prompt_core_md": str(item.get("prompt_core_md") or ""),
        "business_pitfalls": copy.deepcopy(list(item.get("business_pitfalls") or [])),
        "tech_pitfalls": copy.deepcopy(list(item.get("tech_pitfalls") or [])),
        "meta": copy.deepcopy(dict(item.get("meta") or {})),
        "source_ref": item.get("source_ref"),
        "is_active": bool(item.get("is_active", True)),
    }


def _drift_blueprints_with_cache(
    conn: Connection,
    engine: Engine,
    bp_versions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Lấy danh sách ``page_files`` của Screen Blueprint có cache theo ``(engine, id, row_version)``."""
    if not bp_versions:
        return []
    ekey = _engine_cache_key(engine)
    missing_ids: list[int] = []
    version_by_id: dict[int, int] = {}
    for bp in bp_versions:
        bid = int(bp["id"])
        rver = int(bp.get("row_version") or 1)
        version_by_id[bid] = rver
        if (ekey, bid, rver) not in _BLUEPRINT_PAGE_FILES_CACHE:
            missing_ids.append(bid)

    if missing_ids:
        loaded_meta = kb_repo.list_blueprint_meta_by_ids(conn, missing_ids)
        for bid in missing_ids:
            rver = version_by_id[bid]
            meta = loaded_meta.get(bid) or {}
            raw_pfs = meta.get("page_files") or []
            pfs = [str(pf).strip() for pf in raw_pfs if isinstance(pf, str) and pf.strip()]
            _BLUEPRINT_PAGE_FILES_CACHE[(ekey, bid, rver)] = pfs

    return [
        {
            "code": str(bp.get("code") or ""),
            "category": "SCREEN_BLUEPRINT",
            "meta": {
                "page_files": list(
                    _BLUEPRINT_PAGE_FILES_CACHE.get((ekey, int(bp["id"]), version_by_id[int(bp["id"])]), [])
                )
            },
        }
        for bp in bp_versions
    ]


def _compute_screen_drift(
    items: list[dict[str, Any]],
    repo_root: Path | None = None,
) -> dict[str, Any]:
    root = repo_root or _DEFAULT_REPO_ROOT
    scanned_pages = scan_dash_page_entries(root)
    if not scanned_pages:
        return {
            "covered_pages": [],
            "uncovered_business_pages": [],
            "uncovered_utility_pages": [],
            "total_pages": 0,
            "total_business_pages": 0,
            "coverage_pct": 100.0,
        }
    blueprints = [it for it in items if it.get("category") == "SCREEN_BLUEPRINT"]
    return detect_screen_drift(scanned_pages, blueprints)


def _needs_deep_catalog_backfill(conn: Connection) -> bool:
    """Kiểm tra DB đã seed từ phiên bản cũ còn thiếu SCREEN_BLUEPRINT mới hoặc thiếu ``deep_anatomy``, ``related_tasks``, ``screenshots``."""
    if kb_repo.get_project_by_code(conn, "RECONHUB") is None:
        return False
    blueprints = kb_repo.list_reconhub_blueprint_meta_rows(conn)
    if not blueprints:
        return False
    required_keys = ("deep_anatomy", "related_tasks", "screenshots")
    if any(
        not isinstance(bp.get("meta"), Mapping)
        or any(k not in bp["meta"] for k in required_keys)
        for bp in blueprints
    ):
        return True
    expected_bp_codes = {
        str(s.get("code") or "").strip().upper()
        for s in _blueprint_specs()
        if s.get("code")
    }
    existing_bp_codes = {
        str(bp.get("code") or "").strip().upper()
        for bp in blueprints
        if bp.get("code")
    }
    missing_bp_codes = expected_bp_codes - existing_bp_codes
    if missing_bp_codes:
        deleted_bp_codes = kb_repo.list_deleted_reconhub_blueprint_codes(conn)
        if missing_bp_codes - deleted_bp_codes:
            return True
    return False


def _backfill_deep_catalog_in_tx(
    conn: Connection,
    *,
    actor: str = "system",
    repo_root: Path | None = None,
) -> bool:
    """Nâng cấp không phá hủy cho DB hiện hữu: chèn Tài liệu Sống còn thiếu và bù meta deep_anatomy."""
    if not _needs_deep_catalog_backfill(conn):
        return False

    root = repo_root if repo_root is not None else _DEFAULT_REPO_ROOT
    catalog = build_full_seed_catalog(root)
    now = utc_now_naive()

    existing_all = kb_repo.list_items(conn, only_active=False)
    existing_by_key: dict[tuple[str, str], dict[str, Any]] = {
        (str(it["project_code"]).upper(), str(it["code"]).upper()): it
        for it in existing_all
    }

    changed = False
    for raw_item in catalog["items"]:
        pcode = str(raw_item.get("project_code") or "GLOBAL").strip().upper()
        code = str(raw_item["code"]).strip().upper()
        key = (pcode, code)
        cur = existing_by_key.get(key)

        if cur is None:
            item_values = {
                "CODE": code,
                "PROJECT_CODE": pcode,
                "TITLE": str(raw_item["title"]).strip(),
                "CATEGORY": str(raw_item["category"]).strip().upper(),
                "SCOPE_TIER": str(raw_item["scope_tier"]).strip().upper(),
                "STACK_PACK_CODE": raw_item.get("stack_pack_code"),
                "ARCHETYPE_CODE": raw_item.get("archetype_code"),
                "SUMMARY": raw_item.get("summary"),
                "CONTENT_MD": str(raw_item["content_md"]),
                "PROMPT_CORE_MD": raw_item.get("prompt_core_md"),
                "BUSINESS_PITFALLS_JSON": raw_item.get("business_pitfalls") or [],
                "TECH_PITFALLS_JSON": raw_item.get("tech_pitfalls") or [],
                "META_JSON": raw_item.get("meta") or {},
                "SOURCE_REF": raw_item.get("source_ref"),
                "ITEM_VERSION": 1,
                "IS_ACTIVE": "Y",
                "CREATED_BY": actor,
                "CREATED_AT": now,
                "UPDATED_BY": actor,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            }
            item_id = kb_repo.insert_item(conn, item_values)
            created = kb_repo.get_item_by_id(conn, item_id)
            if created is not None:
                kb_repo.insert_revision(
                    conn,
                    {
                        "ITEM_ID": item_id,
                        "ITEM_VERSION": 1,
                        "SNAPSHOT_JSON": _build_item_snapshot(created),
                        "CHANGE_NOTE": "Nâng cấp tự động Tài liệu Sống và bài học mới từ ReconHub",
                        "CREATED_BY": actor,
                        "CREATED_AT": now,
                    },
                )
            changed = True
            continue

        if str(cur["category"]).upper() == "SCREEN_BLUEPRINT":
            seed_meta = dict(raw_item.get("meta") or {})
            merged_meta = dict(cur.get("meta") or {})
            for auto_key in _AUTO_SCANNED_BLUEPRINT_META_KEYS:
                if auto_key in seed_meta:
                    merged_meta[auto_key] = seed_meta[auto_key]
            if merged_meta != dict(cur.get("meta") or {}):
                upd_fields: dict[str, Any] = {
                    "META_JSON": merged_meta,
                    "UPDATED_BY": actor,
                    "UPDATED_AT": now,
                    "ROW_VERSION": int(cur["row_version"]) + 1,
                }
                if int(cur.get("item_version") or 1) == 1:
                    upd_fields["CONTENT_MD"] = str(raw_item["content_md"])
                affected = kb_repo.update_item(
                    conn,
                    int(cur["id"]),
                    upd_fields,
                    expected_row_version=int(cur["row_version"]),
                )
                if affected == 0:
                    raise ServiceError(
                        ErrorCode.STALE_DATA,
                        "Dữ liệu mục tri thức vừa bị thay đổi đồng thời trong lúc nâng cấp. Vui lòng thử lại.",
                    )
                changed = True

    return changed


def _ensure_seeded(engine: Engine, *, actor: str = "system", repo_root: Path | None = None) -> bool:
    ekey = _engine_cache_key(engine)
    bp_specs_len = len(_blueprint_specs())
    with engine.connect() as conn:
        total_count = kb_repo.count_items(conn)
        has_items = total_count > 0
        if has_items:
            sig = (total_count, kb_repo.sum_item_version_signature(conn), bp_specs_len)
            if _BACKFILL_VERIFIED_CACHE.get(ekey) == sig:
                return False
            needs_backfill = _needs_deep_catalog_backfill(conn)
            if not needs_backfill:
                _BACKFILL_VERIFIED_CACHE[ekey] = sig
                return False
        else:
            needs_backfill = False
    try:
        with engine.begin() as conn:
            if kb_repo.count_items(conn) == 0:
                changed = ensure_seeded_in_tx(conn, actor=actor, repo_root=repo_root)
            else:
                changed = _backfill_deep_catalog_in_tx(conn, actor=actor, repo_root=repo_root)
            final_sig = (
                kb_repo.count_items(conn),
                kb_repo.sum_item_version_signature(conn),
                bp_specs_len,
            )
        _BACKFILL_VERIFIED_CACHE[ekey] = final_sig
        return changed
    except IntegrityError:
        invalidate_kb_backfill_cache(engine)
        with engine.connect() as conn:
            if kb_repo.count_items(conn) > 0:
                return False
        raise


def ensure_seeded_in_tx(
    conn: Connection,
    *,
    actor: str = "system",
    repo_root: Path | None = None,
) -> bool:
    """Lazy-seed 2 dự án hệ thống và trọn bộ 58 mục tri thức khởi tạo nếu kho đang trống."""
    if kb_repo.count_items(conn) > 0:
        return False

    root = repo_root if repo_root is not None else _DEFAULT_REPO_ROOT
    catalog = build_full_seed_catalog(root)
    now = utc_now_naive()

    for proj in catalog["projects"]:
        pcode = str(proj["code"]).strip().upper()
        if kb_repo.get_project_by_code(conn, pcode) is None:
            kb_repo.insert_project(
                conn,
                {
                    "CODE": pcode,
                    "NAME": str(proj["name"]).strip(),
                    "TECH_STACK_SUMMARY": proj.get("tech_stack_summary"),
                    "DESCRIPTION": proj.get("description"),
                    "IS_SYSTEM": "Y" if proj.get("is_system", True) else "N",
                    "CREATED_BY": actor,
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
            )

    for raw_item in catalog["items"]:
        item_values = {
            "CODE": str(raw_item["code"]).strip().upper(),
            "PROJECT_CODE": str(raw_item.get("project_code") or "GLOBAL").strip().upper(),
            "TITLE": str(raw_item["title"]).strip(),
            "CATEGORY": str(raw_item["category"]).strip().upper(),
            "SCOPE_TIER": str(raw_item["scope_tier"]).strip().upper(),
            "STACK_PACK_CODE": raw_item.get("stack_pack_code"),
            "ARCHETYPE_CODE": raw_item.get("archetype_code"),
            "SUMMARY": raw_item.get("summary"),
            "CONTENT_MD": str(raw_item["content_md"]),
            "PROMPT_CORE_MD": raw_item.get("prompt_core_md"),
            "BUSINESS_PITFALLS_JSON": raw_item.get("business_pitfalls") or [],
            "TECH_PITFALLS_JSON": raw_item.get("tech_pitfalls") or [],
            "META_JSON": raw_item.get("meta") or {},
            "SOURCE_REF": raw_item.get("source_ref"),
            "ITEM_VERSION": 1,
            "IS_ACTIVE": "Y",
            "CREATED_BY": actor,
            "CREATED_AT": now,
            "UPDATED_BY": actor,
            "UPDATED_AT": now,
            "ROW_VERSION": 1,
        }
        item_id = kb_repo.insert_item(conn, item_values)
        snapshot = _build_item_snapshot(
            {
                "code": item_values["CODE"],
                "project_code": item_values["PROJECT_CODE"],
                "title": item_values["TITLE"],
                "category": item_values["CATEGORY"],
                "scope_tier": item_values["SCOPE_TIER"],
                "stack_pack_code": item_values["STACK_PACK_CODE"],
                "archetype_code": item_values["ARCHETYPE_CODE"],
                "summary": item_values["SUMMARY"],
                "content_md": item_values["CONTENT_MD"],
                "prompt_core_md": item_values["PROMPT_CORE_MD"],
                "business_pitfalls": item_values["BUSINESS_PITFALLS_JSON"],
                "tech_pitfalls": item_values["TECH_PITFALLS_JSON"],
                "meta": item_values["META_JSON"],
                "source_ref": item_values["SOURCE_REF"],
                "is_active": True,
            }
        )
        kb_repo.insert_revision(
            conn,
            {
                "ITEM_ID": item_id,
                "ITEM_VERSION": 1,
                "SNAPSHOT_JSON": snapshot,
                "CHANGE_NOTE": "Khởi tạo tri thức gốc từ ReconHub",
                "CREATED_BY": actor,
                "CREATED_AT": now,
            },
        )

    return True


def _write_markdown_mirror(
    repo_root: Path,
    items: list[dict[str, Any]],
) -> int:
    """Xuất bản sao Markdown chuẩn ra ``<repo_root>/docs/ai-playbook/`` có khóa đường dẫn an toàn."""
    resolved_root = repo_root.resolve()
    playbook_dir = (resolved_root / "docs" / "ai-playbook").resolve()
    if not playbook_dir.is_relative_to(resolved_root):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Đường dẫn thư mục xuất Markdown vượt ra ngoài phạm vi dự án.",
        )

    standards_dir = playbook_dir / "standards"
    blueprints_dir = playbook_dir / "blueprints"
    standards_dir.mkdir(parents=True, exist_ok=True)
    blueprints_dir.mkdir(parents=True, exist_ok=True)

    written = 0
    used_paths: set[Path] = set()
    index_lines = [
        "# AI Engineering Playbook (Đồng bộ tự động từ ReconHub)",
        "",
        "| Mã | Tiêu đề | Danh mục | Tầng | Dự án | Phiên bản |",
        "|---|---|---|---|---|---|",
    ]
    for item in items:
        code = str(item["code"])
        project_code = str(item.get("project_code") or "GLOBAL").strip().upper()
        safe_code = _safe_file_slug(code)
        safe_proj = _safe_file_slug(project_code, fallback="PROJ")
        sub_dir = blueprints_dir if item["category"] == "SCREEN_BLUEPRINT" else standards_dir

        candidate_name = (
            f"{safe_proj}__{safe_code}"
            if project_code not in {"GLOBAL", "RECONHUB"}
            else safe_code
        )
        target = (sub_dir / f"{candidate_name}.md").resolve()
        if target in used_paths:
            candidate_name = f"{safe_proj}__{safe_code}"
            target = (sub_dir / f"{candidate_name}.md").resolve()
            idx = 2
            while target in used_paths:
                target = (sub_dir / f"{candidate_name}-{idx}.md").resolve()
                idx += 1

        if not target.is_relative_to(playbook_dir):
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Tên tệp xuất không hợp lệ cho mã {code}.",
            )
        used_paths.add(target)

        body_lines = [
            f"# {item['title']}",
            "",
            f"- Mã: `{code}`",
            f"- Danh mục: `{item['category']}`",
            f"- Tầng: `{item['scope_tier']}`",
            f"- Dự án: `{item['project_code']}`",
            f"- Phiên bản: `v{item['item_version']}`",
            "",
        ]
        if item.get("summary"):
            body_lines.extend([str(item["summary"]), ""])
        body_lines.append(str(item.get("content_md") or ""))
        if item.get("prompt_core_md"):
            body_lines.extend(["", "## Khuôn Prompt cốt lõi", "", str(item["prompt_core_md"])])

        biz = item.get("business_pitfalls") or []
        if biz:
            body_lines.extend(["", "## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu", ""])
            for idx, pf in enumerate(biz, start=1):
                body_lines.append(
                    f"{idx}. **[{pf.get('severity', 'HIGH')}] {pf.get('title', '')}**: "
                    f"{pf.get('detail', '')} (Phòng tránh: {pf.get('guard', '')})"
                )

        tech = item.get("tech_pitfalls") or []
        if tech:
            body_lines.extend(["", "## Cảnh báo Lỗi Kỹ thuật và UI/UX", ""])
            for idx, pf in enumerate(tech, start=1):
                body_lines.append(
                    f"{idx}. **[{pf.get('severity', 'HIGH')}] {pf.get('title', '')}**: "
                    f"{pf.get('detail', '')} (Phòng tránh: {pf.get('guard', '')})"
                )

        target.write_text("\n".join(body_lines).strip() + "\n", encoding="utf-8")
        written += 1

        rel_link = target.relative_to(playbook_dir).as_posix()
        title_esc = str(item["title"]).replace("|", "\\|")
        index_lines.append(
            f"| [`{code}`]({rel_link}) | {title_esc} | `{item['category']}` | "
            f"`{item['scope_tier']}` | `{item['project_code']}` | `v{item['item_version']}` |"
        )

    readme_path = (playbook_dir / "README.md").resolve()
    if not readme_path.is_relative_to(playbook_dir):
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Đường dẫn tệp chỉ mục không hợp lệ.")
    readme_path.write_text("\n".join(index_lines).strip() + "\n", encoding="utf-8")
    written += 1
    return written


# ---------------------------------------------------------------------------
# Public Service APIs (mọi hàm đều gắn @service + @requires_menu("ai_playbook"))
# ---------------------------------------------------------------------------


@service
@requires_menu("ai_playbook")
def list_kb_overview(
    ctx: Ctx,
    *,
    search: str | None = None,
    category: str | None = None,
    scope_tier: str | None = None,
    project_code: str | None = None,
    stack_pack_code: str | None = None,
    view_mode: str | None = None,
    include_inactive: bool = False,
    include_detail_fields: bool = True,
) -> dict[str, Any]:
    """Lấy tổng quan kho tri thức (tự động lazy-seed lần đầu nếu bảng trống)."""
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    has_filters = any(
        [
            bool(search and search.strip()),
            bool(category and category.strip()),
            bool(scope_tier and scope_tier.strip()),
            bool(project_code and project_code.strip()),
            bool(stack_pack_code and stack_pack_code.strip()),
            bool(view_mode and view_mode.strip() and view_mode.strip().upper() != "ALL"),
            include_inactive,
        ]
    )

    with eng.connect() as conn:
        projects = kb_repo.list_projects(conn)
        if has_filters:
            items = kb_repo.list_items(
                conn,
                search=search,
                category=category,
                scope_tier=scope_tier,
                project_code=project_code,
                stack_pack_code=stack_pack_code,
                only_active=not include_inactive,
                view_mode=view_mode,
                include_content=False,
                include_meta=include_detail_fields,
                include_prompt=include_detail_fields,
            )
            if include_detail_fields:
                stats, drift_items = kb_repo.list_overview_stats_and_blueprints(conn)
            else:
                stats, bp_versions = kb_repo.list_overview_stats_and_blueprint_versions(conn)
                drift_items = _drift_blueprints_with_cache(conn, eng, bp_versions)
        else:
            items = kb_repo.list_items(
                conn,
                only_active=True,
                include_content=False,
                include_meta=include_detail_fields,
                include_prompt=include_detail_fields,
            )
            stats = {
                "total": len(items),
                "universal": sum(1 for it in items if it["scope_tier"] == "UNIVERSAL"),
                "stack_pack": sum(1 for it in items if it["scope_tier"] == "STACK_PACK"),
                "project_local": sum(1 for it in items if it["scope_tier"] == "PROJECT_LOCAL"),
                "blueprints": sum(1 for it in items if it["category"] == "SCREEN_BLUEPRINT"),
                "standards": sum(1 for it in items if it["category"] != "SCREEN_BLUEPRINT"),
            }
            if include_detail_fields:
                drift_items = items
            else:
                bp_versions = [
                    {
                        "id": int(it["id"]),
                        "code": str(it.get("code") or ""),
                        "row_version": int(it.get("row_version") or 1),
                    }
                    for it in items
                    if it["category"] == "SCREEN_BLUEPRINT"
                ]
                drift_items = _drift_blueprints_with_cache(conn, eng, bp_versions)

    drift = _compute_screen_drift(drift_items)

    return {
        "projects": projects,
        "items": items,
        "stats": stats,
        "drift": drift,
        "stack_profiles": list_stack_profiles(),
        "ai_targets": list_ai_targets(),
        "can_edit": is_admin(ctx, engine=eng),
    }


@service
@requires_menu("ai_playbook")
def get_kb_item_detail(ctx: Ctx, item_id: int) -> dict[str, Any]:
    """Lấy chi tiết 1 mục tri thức kèm lịch sử phiên bản."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        item = kb_repo.get_item_by_id(conn, item_id)
        if item is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức yêu cầu.")
        revisions = kb_repo.list_revisions(conn, item_id, limit=30)

    return {
        "item": item,
        "revisions": revisions,
        "stack_profiles": list_stack_profiles(),
        "ai_targets": list_ai_targets(),
        "can_edit": is_admin(ctx, engine=eng),
    }


@service
@requires_menu("ai_playbook")
def create_kb_project(ctx: Ctx, dto: KbProjectCreateDTO | dict[str, Any]) -> dict[str, Any]:
    """Tạo dự án nguồn mới trong ``RECON_KB_PROJECT`` (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "tạo dự án trong kho tri thức", engine=eng)
    validated = dto if isinstance(dto, KbProjectCreateDTO) else KbProjectCreateDTO.model_validate(dto)

    now = utc_now_naive()
    with eng.begin() as conn:
        if kb_repo.get_project_by_code(conn, validated.code) is not None:
            raise ServiceError(
                ErrorCode.CONFLICT,
                f"Mã dự án {validated.code} đã tồn tại trong kho tri thức.",
            )
        proj_id = kb_repo.insert_project(
            conn,
            {
                "CODE": validated.code,
                "NAME": validated.name,
                "TECH_STACK_SUMMARY": validated.tech_stack_summary,
                "DESCRIPTION": validated.description,
                "IS_SYSTEM": "N",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "UPDATED_AT": now,
            },
        )
        created = kb_repo.get_project_by_code(conn, validated.code)
        write_audit_log(
            conn,
            entity="KB_PROJECT",
            entity_id=proj_id,
            action="CREATE",
            actor=ctx.username,
            new_data=created,
            now=now,
        )
    assert created is not None
    return created


@service
@requires_menu("ai_playbook")
def create_kb_item(ctx: Ctx, dto: KbItemCreateDTO | dict[str, Any]) -> dict[str, Any]:
    """Thêm mục tri thức mới kèm bản ghi lịch sử ``v1`` và Audit Log (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "thêm mục tri thức mới", engine=eng)
    validated = dto if isinstance(dto, KbItemCreateDTO) else KbItemCreateDTO.model_validate(dto)
    _assert_no_secrets(validated.model_dump())

    now = utc_now_naive()
    with eng.begin() as conn:
        if kb_repo.get_project_by_code(conn, validated.project_code) is None:
            raise ServiceError(
                ErrorCode.KB_PROJECT_NOT_FOUND,
                f"Không tìm thấy dự án {validated.project_code}.",
            )
        if kb_repo.get_item_by_project_code(conn, validated.project_code, validated.code) is not None:
            raise ServiceError(
                ErrorCode.KB_ITEM_CODE_EXISTS,
                f"Mã mục tri thức {validated.code} đã tồn tại trong dự án {validated.project_code}.",
            )

        eff_stack_pack = validated.stack_pack_code if validated.scope_tier == "STACK_PACK" else None
        item_id = kb_repo.insert_item(
            conn,
            {
                "CODE": validated.code,
                "PROJECT_CODE": validated.project_code,
                "TITLE": validated.title,
                "CATEGORY": validated.category,
                "SCOPE_TIER": validated.scope_tier,
                "STACK_PACK_CODE": eff_stack_pack,
                "ARCHETYPE_CODE": validated.archetype_code,
                "SUMMARY": validated.summary,
                "CONTENT_MD": validated.content_md,
                "PROMPT_CORE_MD": validated.prompt_core_md,
                "BUSINESS_PITFALLS_JSON": validated.business_pitfalls,
                "TECH_PITFALLS_JSON": validated.tech_pitfalls,
                "META_JSON": validated.meta,
                "SOURCE_REF": validated.source_ref,
                "ITEM_VERSION": 1,
                "IS_ACTIVE": "Y" if validated.is_active else "N",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        created = kb_repo.get_item_by_id(conn, item_id)
        assert created is not None

        kb_repo.insert_revision(
            conn,
            {
                "ITEM_ID": item_id,
                "ITEM_VERSION": 1,
                "SNAPSHOT_JSON": _build_item_snapshot(created),
                "CHANGE_NOTE": validated.change_note or "Tạo mới mục tri thức",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            entity="KB_ITEM",
            entity_id=item_id,
            action="CREATE",
            actor=ctx.username,
            new_data={
                "code": created["code"],
                "project_code": created["project_code"],
                "category": created["category"],
                "scope_tier": created["scope_tier"],
                "item_version": created["item_version"],
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)
    return created


@service
@requires_menu("ai_playbook")
def update_kb_item(
    ctx: Ctx,
    item_id: int,
    dto: KbItemUpdateDTO | dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> dict[str, Any]:
    """Cập nhật mục tri thức, kiểm tra khóa lạc quan, tăng ``ITEM_VERSION`` và lưu lịch sử (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "chỉnh sửa mục tri thức", engine=eng)
    validated = dto if isinstance(dto, KbItemUpdateDTO) else KbItemUpdateDTO.model_validate(dto)
    fields_set = validated.model_fields_set
    eff_row_ver = expected_row_version if expected_row_version is not None else validated.row_version

    now = utc_now_naive()
    with eng.begin() as conn:
        existing = kb_repo.get_item_by_id(conn, item_id)
        if existing is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức cần cập nhật.")

        cur_row_ver = int(existing["row_version"])
        if eff_row_ver is not None and int(eff_row_ver) != cur_row_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu đã được cập nhật bởi phiên làm việc khác, vui lòng tải lại trước khi lưu.",
            )

        new_code = validated.code if ("code" in fields_set and validated.code is not None) else existing["code"]
        new_proj = (
            validated.project_code
            if ("project_code" in fields_set and validated.project_code is not None)
            else existing["project_code"]
        )
        new_title = validated.title if ("title" in fields_set and validated.title is not None) else existing["title"]
        new_cat = (
            validated.category
            if ("category" in fields_set and validated.category is not None)
            else existing["category"]
        )
        new_tier = (
            validated.scope_tier
            if ("scope_tier" in fields_set and validated.scope_tier is not None)
            else existing["scope_tier"]
        )
        new_pack = (
            validated.stack_pack_code if "stack_pack_code" in fields_set else existing["stack_pack_code"]
        )
        if new_tier != "STACK_PACK":
            new_pack = None
        if new_tier == "STACK_PACK" and not new_pack:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Cần chỉ định mã Stack Pack khi chọn tầng Theo Stack.",
            )

        new_arch = (
            validated.archetype_code if "archetype_code" in fields_set else existing["archetype_code"]
        )
        new_summary = validated.summary if "summary" in fields_set else existing["summary"]
        new_content = (
            validated.content_md
            if ("content_md" in fields_set and validated.content_md is not None)
            else existing["content_md"]
        )
        new_prompt = (
            validated.prompt_core_md if "prompt_core_md" in fields_set else existing["prompt_core_md"]
        )
        new_biz = (
            validated.business_pitfalls
            if ("business_pitfalls" in fields_set and validated.business_pitfalls is not None)
            else existing["business_pitfalls"]
        )
        new_tech = (
            validated.tech_pitfalls
            if ("tech_pitfalls" in fields_set and validated.tech_pitfalls is not None)
            else existing["tech_pitfalls"]
        )
        new_meta = (
            validated.meta
            if ("meta" in fields_set and validated.meta is not None)
            else existing["meta"]
        )
        new_source_ref = (
            validated.source_ref if "source_ref" in fields_set else existing["source_ref"]
        )
        new_is_active = (
            validated.is_active
            if ("is_active" in fields_set and validated.is_active is not None)
            else existing["is_active"]
        )

        merged_for_guard = {
            "title": new_title,
            "summary": new_summary,
            "content_md": new_content,
            "prompt_core_md": new_prompt,
            "source_ref": new_source_ref,
            "business_pitfalls": new_biz,
            "tech_pitfalls": new_tech,
            "meta": new_meta,
        }
        _assert_no_secrets(merged_for_guard)

        if new_proj != existing["project_code"]:
            if kb_repo.get_project_by_code(conn, new_proj) is None:
                raise ServiceError(
                    ErrorCode.KB_PROJECT_NOT_FOUND,
                    f"Không tìm thấy dự án {new_proj}.",
                )

        if (new_proj, new_code) != (existing["project_code"], existing["code"]):
            dup = kb_repo.get_item_by_project_code(conn, new_proj, new_code)
            if dup is not None and int(dup["id"]) != int(item_id):
                raise ServiceError(
                    ErrorCode.KB_ITEM_CODE_EXISTS,
                    f"Mã mục tri thức {new_code} đã tồn tại trong dự án {new_proj}.",
                )

        next_version = int(existing["item_version"]) + 1
        next_row_version = cur_row_ver + 1

        affected = kb_repo.update_item(
            conn,
            item_id,
            {
                "CODE": new_code,
                "PROJECT_CODE": new_proj,
                "TITLE": new_title,
                "CATEGORY": new_cat,
                "SCOPE_TIER": new_tier,
                "STACK_PACK_CODE": new_pack,
                "ARCHETYPE_CODE": new_arch,
                "SUMMARY": new_summary,
                "CONTENT_MD": new_content,
                "PROMPT_CORE_MD": new_prompt,
                "BUSINESS_PITFALLS_JSON": new_biz,
                "TECH_PITFALLS_JSON": new_tech,
                "META_JSON": new_meta,
                "SOURCE_REF": new_source_ref,
                "ITEM_VERSION": next_version,
                "IS_ACTIVE": "Y" if new_is_active else "N",
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": next_row_version,
            },
            expected_row_version=cur_row_ver,
        )
        if affected == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu đã được cập nhật bởi phiên làm việc khác, vui lòng tải lại trước khi lưu.",
            )

        updated = kb_repo.get_item_by_id(conn, item_id)
        assert updated is not None

        kb_repo.insert_revision(
            conn,
            {
                "ITEM_ID": item_id,
                "ITEM_VERSION": next_version,
                "SNAPSHOT_JSON": _build_item_snapshot(updated),
                "CHANGE_NOTE": validated.change_note or f"Cập nhật nội dung phiên bản v{next_version}",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            entity="KB_ITEM",
            entity_id=item_id,
            action="UPDATE",
            actor=ctx.username,
            old_data={
                "code": existing["code"],
                "project_code": existing["project_code"],
                "scope_tier": existing["scope_tier"],
                "item_version": existing["item_version"],
            },
            new_data={
                "code": updated["code"],
                "project_code": updated["project_code"],
                "scope_tier": updated["scope_tier"],
                "item_version": updated["item_version"],
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)
    return updated


@service
@requires_menu("ai_playbook")
def delete_kb_item(ctx: Ctx, item_id: int) -> dict[str, Any]:
    """Xóa mục tri thức cùng toàn bộ lịch sử phiên bản và ghi Audit Log (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "xóa mục tri thức", engine=eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        existing = kb_repo.get_item_by_id(conn, item_id)
        if existing is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức cần xóa.")

        kb_repo.delete_item(conn, item_id)
        write_audit_log(
            conn,
            entity="KB_ITEM",
            entity_id=item_id,
            action="DELETE",
            actor=ctx.username,
            old_data={
                "code": existing["code"],
                "project_code": existing["project_code"],
                "title": existing["title"],
                "category": existing["category"],
                "scope_tier": existing["scope_tier"],
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)
    return {"deleted": True, "id": int(item_id), "code": existing["code"]}


@service
@requires_menu("ai_playbook")
def promote_kb_item_tier(
    ctx: Ctx,
    item_id: int,
    dto: KbPromoteTierDTO | dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> dict[str, Any]:
    """Thăng hạng mục tri thức lên tầng dùng chung cao hơn (chỉ ADMIN).

    - ``PROJECT_LOCAL`` -> ``STACK_PACK`` hoặc ``UNIVERSAL`` (chuyển ``PROJECT_CODE`` sang ``GLOBAL``).
    - ``STACK_PACK`` -> ``UNIVERSAL`` (giữ ``PROJECT_CODE = GLOBAL``, xóa ``STACK_PACK_CODE``).
    """
    eng = get_recon_engine()
    _require_admin(ctx, "thăng hạng tầng mục tri thức", engine=eng)
    validated = dto if isinstance(dto, KbPromoteTierDTO) else KbPromoteTierDTO.model_validate(dto)
    eff_row_ver = expected_row_version if expected_row_version is not None else validated.row_version

    tier_rank = {"PROJECT_LOCAL": 0, "STACK_PACK": 1, "UNIVERSAL": 2}
    now = utc_now_naive()

    with eng.begin() as conn:
        existing = kb_repo.get_item_by_id(conn, item_id)
        if existing is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức cần thăng hạng.")

        cur_row_ver = int(existing["row_version"])
        if eff_row_ver is not None and int(eff_row_ver) != cur_row_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu đã được cập nhật bởi phiên làm việc khác, vui lòng tải lại trước khi thăng hạng.",
            )

        old_tier = str(existing["scope_tier"])
        target_tier = str(validated.target_tier)
        if tier_rank.get(target_tier, -1) <= tier_rank.get(old_tier, -1):
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Chỉ hỗ trợ thăng hạng lên tầng cao hơn tầng hiện tại ({old_tier}).",
            )

        target_project = "GLOBAL"
        if kb_repo.get_project_by_code(conn, target_project) is None:
            kb_repo.insert_project(
                conn,
                {
                    "CODE": target_project,
                    "NAME": "Chuẩn chung toàn hệ thống",
                    "TECH_STACK_SUMMARY": "Stack-agnostic",
                    "DESCRIPTION": "Kho tri thức chung cho mọi dự án",
                    "IS_SYSTEM": "Y",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_AT": now,
                },
            )

        collision = kb_repo.get_item_by_project_code(conn, target_project, existing["code"])
        if collision is not None and int(collision["id"]) != int(item_id):
            raise ServiceError(
                ErrorCode.KB_ITEM_CODE_EXISTS,
                f"Đã tồn tại mục mã {existing['code']} trong kho GLOBAL, vui lòng đổi mã trước khi thăng hạng.",
            )

        next_version = int(existing["item_version"]) + 1
        next_row_version = cur_row_ver + 1
        new_pack = validated.stack_pack_code if target_tier == "STACK_PACK" else None

        affected = kb_repo.update_item(
            conn,
            item_id,
            {
                "PROJECT_CODE": target_project,
                "SCOPE_TIER": target_tier,
                "STACK_PACK_CODE": new_pack,
                "ITEM_VERSION": next_version,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": next_row_version,
            },
            expected_row_version=cur_row_ver,
        )
        if affected == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu đã được cập nhật bởi phiên làm việc khác, vui lòng tải lại trước khi thăng hạng.",
            )

        promoted = kb_repo.get_item_by_id(conn, item_id)
        assert promoted is not None

        note = validated.change_note or f"Thăng hạng từ {old_tier} lên {target_tier}"
        kb_repo.insert_revision(
            conn,
            {
                "ITEM_ID": item_id,
                "ITEM_VERSION": next_version,
                "SNAPSHOT_JSON": _build_item_snapshot(promoted),
                "CHANGE_NOTE": note,
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            entity="KB_ITEM",
            entity_id=item_id,
            action="PROMOTE_TIER",
            actor=ctx.username,
            old_data={
                "project_code": existing["project_code"],
                "scope_tier": old_tier,
                "stack_pack_code": existing["stack_pack_code"],
                "item_version": existing["item_version"],
            },
            new_data={
                "project_code": promoted["project_code"],
                "scope_tier": promoted["scope_tier"],
                "stack_pack_code": promoted["stack_pack_code"],
                "item_version": promoted["item_version"],
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)
    return promoted


@service
@requires_menu("ai_playbook")
def restore_kb_item_revision(
    ctx: Ctx,
    item_id: int,
    target_version: int,
    *,
    expected_row_version: int | None = None,
) -> dict[str, Any]:
    """Khôi phục nội dung mục tri thức từ một phiên bản lịch sử, tạo phiên bản mới (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "khôi phục phiên bản mục tri thức", engine=eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        existing = kb_repo.get_item_by_id(conn, item_id)
        if existing is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức cần khôi phục.")

        cur_row_ver = int(existing["row_version"])
        if expected_row_version is not None and int(expected_row_version) != cur_row_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu đã được cập nhật bởi phiên làm việc khác, vui lòng tải lại trước khi khôi phục.",
            )

        rev = kb_repo.get_revision(conn, item_id, target_version)
        if rev is None:
            raise ServiceError(
                ErrorCode.KB_REVISION_NOT_FOUND,
                f"Không tìm thấy phiên bản v{target_version} trong lịch sử mục tri thức.",
            )

        snap = rev.get("snapshot") or {}
        restored_title = str(snap.get("title") or existing["title"])
        restored_summary = snap.get("summary") if "summary" in snap else existing["summary"]
        restored_content = str(snap.get("content_md") or existing["content_md"])
        restored_prompt = snap.get("prompt_core_md") if "prompt_core_md" in snap else existing["prompt_core_md"]
        restored_biz = list(snap.get("business_pitfalls") or [])
        restored_tech = list(snap.get("tech_pitfalls") or [])
        restored_meta = dict(snap.get("meta") or {})
        restored_source_ref = snap.get("source_ref") if "source_ref" in snap else existing["source_ref"]
        restored_arch = snap.get("archetype_code") if "archetype_code" in snap else existing["archetype_code"]

        _assert_no_secrets(
            {
                "title": restored_title,
                "summary": restored_summary,
                "content_md": restored_content,
                "prompt_core_md": restored_prompt,
                "source_ref": restored_source_ref,
                "business_pitfalls": restored_biz,
                "tech_pitfalls": restored_tech,
                "meta": restored_meta,
            }
        )

        next_version = int(existing["item_version"]) + 1
        next_row_version = int(existing["row_version"]) + 1

        affected = kb_repo.update_item(
            conn,
            item_id,
            {
                "TITLE": restored_title,
                "SUMMARY": restored_summary,
                "CONTENT_MD": restored_content,
                "PROMPT_CORE_MD": restored_prompt,
                "BUSINESS_PITFALLS_JSON": restored_biz,
                "TECH_PITFALLS_JSON": restored_tech,
                "META_JSON": restored_meta,
                "SOURCE_REF": restored_source_ref,
                "ARCHETYPE_CODE": restored_arch,
                "ITEM_VERSION": next_version,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": next_row_version,
            },
            expected_row_version=int(existing["row_version"]),
        )
        if affected == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
            )
        restored = kb_repo.get_item_by_id(conn, item_id)
        assert restored is not None

        kb_repo.insert_revision(
            conn,
            {
                "ITEM_ID": item_id,
                "ITEM_VERSION": next_version,
                "SNAPSHOT_JSON": _build_item_snapshot(restored),
                "CHANGE_NOTE": f"Khôi phục nội dung từ phiên bản v{target_version}",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            entity="KB_ITEM",
            entity_id=item_id,
            action="RESTORE_REVISION",
            actor=ctx.username,
            old_data={"item_version": existing["item_version"]},
            new_data={"item_version": next_version, "restored_from": int(target_version)},
            now=now,
        )
    invalidate_kb_backfill_cache(eng)
    return restored


@service
@requires_menu("ai_playbook")
def compile_kb_item_prompt(
    ctx: Ctx,
    dto: KbPromptCompileRequestDTO | dict[str, Any],
) -> dict[str, Any]:
    """Biên dịch Prompt Đa-Stack kèm khối Cảnh báo Lỗi cho một mục tri thức."""
    validated = (
        dto
        if isinstance(dto, KbPromptCompileRequestDTO)
        else KbPromptCompileRequestDTO.model_validate(dto)
    )
    eng = get_recon_engine()
    with eng.connect() as conn:
        item = kb_repo.get_item_by_id(conn, validated.item_id)
        if item is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức để biên dịch Prompt.")

    compiled = compile_prompt(
        item,
        target_stack=validated.target_stack,
        variables=validated.variables,
        include_business_pitfalls=validated.include_business_pitfalls,
        include_tech_pitfalls=validated.include_tech_pitfalls,
    )
    compiled["item_id"] = int(item["id"])
    compiled["code"] = item["code"]
    compiled["title"] = item["title"]
    return compiled


@service
@requires_menu("ai_playbook")
def preview_kb_item_ai_format(
    ctx: Ctx,
    item_id: int,
    ai_target: str,
    *,
    project_name: str = "NewProject",
    target_stack: str = DEFAULT_STACK_CODE,
) -> dict[str, str]:
    """Xem trước định dạng tệp biên dịch gốc cho 1 trong 5 hệ sinh thái AI coding agents."""
    eng = get_recon_engine()
    with eng.connect() as conn:
        item = kb_repo.get_item_by_id(conn, item_id)
        if item is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy mục tri thức để xem trước.")

    try:
        return preview_item_for_ai_target(
            item,
            ai_target,
            project_name=project_name,
            target_stack=target_stack,
        )
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc


@service
@requires_menu("ai_playbook")
def sync_from_reconhub_repo(
    ctx: Ctx,
    *,
    write_markdown_tree: bool = False,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Đồng bộ bài học & metadata AST từ repository ReconHub mà không ghi đè nội dung đã sửa (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "đồng bộ kho tri thức từ repository", engine=eng)

    root = (repo_root if repo_root is not None else _DEFAULT_REPO_ROOT).resolve()
    snapshot = introspect_reconhub_repo(root)
    catalog = build_full_seed_catalog(root, repo_snapshot=snapshot)
    now = utc_now_naive()

    inserted = 0
    updated_meta = 0
    skipped_customized = 0

    with eng.begin() as conn:
        for proj in catalog["projects"]:
            pcode = str(proj["code"]).strip().upper()
            if kb_repo.get_project_by_code(conn, pcode) is None:
                kb_repo.insert_project(
                    conn,
                    {
                        "CODE": pcode,
                        "NAME": str(proj["name"]).strip(),
                        "TECH_STACK_SUMMARY": proj.get("tech_stack_summary"),
                        "DESCRIPTION": proj.get("description"),
                        "IS_SYSTEM": "Y" if proj.get("is_system", True) else "N",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                        "UPDATED_AT": now,
                    },
                )

        existing_all = kb_repo.list_items(conn, only_active=False)
        existing_by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(it["project_code"]).upper(), str(it["code"]).upper()): it
            for it in existing_all
        }

        for seed_item in catalog["items"]:
            proj_code = str(seed_item.get("project_code") or "GLOBAL").strip().upper()
            code = str(seed_item["code"]).strip().upper()
            key = (proj_code, code)

            if key not in existing_by_key:
                new_id = kb_repo.insert_item(
                    conn,
                    {
                        "CODE": code,
                        "PROJECT_CODE": proj_code,
                        "TITLE": str(seed_item["title"]).strip(),
                        "CATEGORY": str(seed_item["category"]).strip().upper(),
                        "SCOPE_TIER": str(seed_item["scope_tier"]).strip().upper(),
                        "STACK_PACK_CODE": seed_item.get("stack_pack_code"),
                        "ARCHETYPE_CODE": seed_item.get("archetype_code"),
                        "SUMMARY": seed_item.get("summary"),
                        "CONTENT_MD": str(seed_item["content_md"]),
                        "PROMPT_CORE_MD": seed_item.get("prompt_core_md"),
                        "BUSINESS_PITFALLS_JSON": seed_item.get("business_pitfalls") or [],
                        "TECH_PITFALLS_JSON": seed_item.get("tech_pitfalls") or [],
                        "META_JSON": seed_item.get("meta") or {},
                        "SOURCE_REF": seed_item.get("source_ref"),
                        "ITEM_VERSION": 1,
                        "IS_ACTIVE": "Y",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                        "UPDATED_BY": ctx.username,
                        "UPDATED_AT": now,
                        "ROW_VERSION": 1,
                    },
                )
                created = kb_repo.get_item_by_id(conn, new_id)
                assert created is not None
                kb_repo.insert_revision(
                    conn,
                    {
                        "ITEM_ID": new_id,
                        "ITEM_VERSION": 1,
                        "SNAPSHOT_JSON": _build_item_snapshot(created),
                        "CHANGE_NOTE": "Đồng bộ bổ sung tự động từ repository ReconHub",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                    },
                )
                existing_by_key[key] = created
                inserted += 1
                continue

            cur = existing_by_key[key]
            cur_cat = str(cur["category"]).upper()

            if cur_cat == "SCREEN_BLUEPRINT":
                seed_meta = dict(seed_item.get("meta") or {})
                merged_meta = dict(cur.get("meta") or {})
                for auto_key in _AUTO_SCANNED_BLUEPRINT_META_KEYS:
                    if auto_key in seed_meta:
                        merged_meta[auto_key] = seed_meta[auto_key]

                is_customized = (
                    str(cur.get("prompt_core_md") or "").strip()
                    != str(seed_item.get("prompt_core_md") or "").strip()
                    or list(cur.get("business_pitfalls") or [])
                    != list(seed_item.get("business_pitfalls") or [])
                    or list(cur.get("tech_pitfalls") or [])
                    != list(seed_item.get("tech_pitfalls") or [])
                    or str(cur.get("content_md") or "").strip()
                    != str(seed_item.get("content_md") or "").strip()
                )
                if is_customized:
                    skipped_customized += 1

                if merged_meta != dict(cur.get("meta") or {}):
                    affected = kb_repo.update_item(
                        conn,
                        int(cur["id"]),
                        {
                            "META_JSON": merged_meta,
                            "UPDATED_BY": ctx.username,
                            "UPDATED_AT": now,
                            "ROW_VERSION": int(cur["row_version"]) + 1,
                        },
                        expected_row_version=int(cur["row_version"]),
                    )
                    if affected == 0:
                        raise ServiceError(
                            ErrorCode.STALE_DATA,
                            "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
                        )
                    updated_meta += 1
                continue

            if cur_cat == "LESSON_LEARNED":
                seed_content = str(seed_item["content_md"])
                seed_title = str(seed_item["title"]).strip()
                seed_summary = str(seed_item.get("summary") or "")
                seed_meta = dict(seed_item.get("meta") or {})
                seed_ref = seed_item.get("source_ref")
                changed = (
                    str(cur.get("content_md") or "") != seed_content
                    or str(cur.get("title") or "") != seed_title
                    or str(cur.get("summary") or "") != seed_summary
                    or dict(cur.get("meta") or {}) != seed_meta
                    or cur.get("source_ref") != seed_ref
                )
                if changed:
                    next_ver = int(cur["item_version"]) + 1
                    affected = kb_repo.update_item(
                        conn,
                        int(cur["id"]),
                        {
                            "TITLE": seed_title,
                            "SUMMARY": seed_summary,
                            "CONTENT_MD": seed_content,
                            "META_JSON": seed_meta,
                            "SOURCE_REF": seed_ref,
                            "ITEM_VERSION": next_ver,
                            "UPDATED_BY": ctx.username,
                            "UPDATED_AT": now,
                            "ROW_VERSION": int(cur["row_version"]) + 1,
                        },
                        expected_row_version=int(cur["row_version"]),
                    )
                    if affected == 0:
                        raise ServiceError(
                            ErrorCode.STALE_DATA,
                            "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
                        )
                    refreshed = kb_repo.get_item_by_id(conn, int(cur["id"]))
                    assert refreshed is not None
                    kb_repo.insert_revision(
                        conn,
                        {
                            "ITEM_ID": int(cur["id"]),
                            "ITEM_VERSION": next_ver,
                            "SNAPSHOT_JSON": _build_item_snapshot(refreshed),
                            "CHANGE_NOTE": "Đồng bộ bài học từ docs/ai-memory/",
                            "CREATED_BY": ctx.username,
                            "CREATED_AT": now,
                        },
                    )
                    updated_meta += 1
                continue

            # Hồ sơ Task từ docs/tasks/NN-slug/: cập nhật plan/decisions/checklist và related_screens khi chưa bị sửa tay
            is_task_artifact_item = (
                str(cur.get("archetype_code") or "").strip().upper() == "TASK_ARTIFACT"
                or str((seed_item.get("meta") or {}).get("artifact_kind") or "").strip().upper() == "TASK_ARTIFACT"
            )
            if is_task_artifact_item:
                is_user_customized = (
                    int(cur.get("item_version") or 1) > 1
                    or bool(str(cur.get("prompt_core_md") or "").strip())
                    or bool(cur.get("business_pitfalls"))
                    or bool(cur.get("tech_pitfalls"))
                )
                if is_user_customized:
                    skipped_customized += 1
                    continue
                seed_content = str(seed_item["content_md"])
                seed_title = str(seed_item["title"]).strip()
                seed_summary = str(seed_item.get("summary") or "")
                seed_meta = dict(seed_item.get("meta") or {})
                seed_ref = seed_item.get("source_ref")
                changed_task = (
                    str(cur.get("content_md") or "") != seed_content
                    or str(cur.get("title") or "") != seed_title
                    or str(cur.get("summary") or "") != seed_summary
                    or dict(cur.get("meta") or {}) != seed_meta
                    or cur.get("source_ref") != seed_ref
                )
                if changed_task:
                    affected = kb_repo.update_item(
                        conn,
                        int(cur["id"]),
                        {
                            "TITLE": seed_title,
                            "SUMMARY": seed_summary,
                            "CONTENT_MD": seed_content,
                            "META_JSON": seed_meta,
                            "SOURCE_REF": seed_ref,
                            "UPDATED_BY": ctx.username,
                            "UPDATED_AT": now,
                            "ROW_VERSION": int(cur["row_version"]) + 1,
                        },
                        expected_row_version=int(cur["row_version"]),
                    )
                    if affected == 0:
                        raise ServiceError(
                            ErrorCode.STALE_DATA,
                            "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
                        )
                    updated_meta += 1
                continue

            # Tài liệu Sống từ docs/*.md và docs/specs/*.md: đồng bộ khi chưa bị tùy chỉnh thủ công (v1)
            if bool((seed_item.get("meta") or {}).get("is_living_doc")):
                seed_content = str(seed_item["content_md"])
                seed_title = str(seed_item["title"]).strip()
                seed_summary = str(seed_item.get("summary") or "")
                seed_meta = dict(seed_item.get("meta") or {})
                seed_ref = seed_item.get("source_ref")
                if int(cur.get("item_version") or 1) > 1:
                    skipped_customized += 1
                    continue
                changed_doc = (
                    str(cur.get("content_md") or "") != seed_content
                    or str(cur.get("title") or "") != seed_title
                    or str(cur.get("summary") or "") != seed_summary
                    or dict(cur.get("meta") or {}) != seed_meta
                    or cur.get("source_ref") != seed_ref
                )
                if changed_doc:
                    next_ver = int(cur["item_version"]) + 1
                    affected = kb_repo.update_item(
                        conn,
                        int(cur["id"]),
                        {
                            "TITLE": seed_title,
                            "SUMMARY": seed_summary,
                            "CONTENT_MD": seed_content,
                            "META_JSON": seed_meta,
                            "SOURCE_REF": seed_ref,
                            "ITEM_VERSION": next_ver,
                            "UPDATED_BY": ctx.username,
                            "UPDATED_AT": now,
                            "ROW_VERSION": int(cur["row_version"]) + 1,
                        },
                        expected_row_version=int(cur["row_version"]),
                    )
                    if affected == 0:
                        raise ServiceError(
                            ErrorCode.STALE_DATA,
                            "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
                        )
                    refreshed = kb_repo.get_item_by_id(conn, int(cur["id"]))
                    assert refreshed is not None
                    kb_repo.insert_revision(
                        conn,
                        {
                            "ITEM_ID": int(cur["id"]),
                            "ITEM_VERSION": next_ver,
                            "SNAPSHOT_JSON": _build_item_snapshot(refreshed),
                            "CHANGE_NOTE": "Đồng bộ Tài liệu Sống từ docs/",
                            "CREATED_BY": ctx.username,
                            "CREATED_AT": now,
                        },
                    )
                    updated_meta += 1
                continue

            # Các danh mục chuẩn khác: bảo toàn chỉnh sửa của người dùng, chỉ cập nhật meta nếu có khóa mới
            is_customized = (
                str(cur.get("content_md") or "").strip()
                != str(seed_item.get("content_md") or "").strip()
                or str(cur.get("prompt_core_md") or "").strip()
                != str(seed_item.get("prompt_core_md") or "").strip()
                or list(cur.get("business_pitfalls") or [])
                != list(seed_item.get("business_pitfalls") or [])
                or list(cur.get("tech_pitfalls") or [])
                != list(seed_item.get("tech_pitfalls") or [])
            )
            if is_customized:
                skipped_customized += 1

        active_items_after = kb_repo.list_items(conn, only_active=True)
        active_blueprints = [it for it in active_items_after if it["category"] == "SCREEN_BLUEPRINT"]
        drift = detect_screen_drift(snapshot["pages"], active_blueprints)

        write_audit_log(
            conn,
            entity="KB_SYNC",
            entity_id="RECONHUB",
            action="SYNC_REPO",
            actor=ctx.username,
            new_data={
                "inserted": inserted,
                "updated_meta": updated_meta,
                "skipped_customized": skipped_customized,
                "uncovered_business_pages": drift["uncovered_business_pages"],
                "write_markdown_tree": write_markdown_tree,
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)

    md_written = 0
    if write_markdown_tree:
        md_written = _write_markdown_mirror(root, active_items_after)

    return {
        "inserted": inserted,
        "updated_meta": updated_meta,
        "skipped_customized": skipped_customized,
        "uncovered_business_pages": drift["uncovered_business_pages"],
        "drift": drift,
        "markdown_files_written": md_written,
    }


_SCREEN_CODE_SEGMENT_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_SCREENSHOT_FILENAME_RE: re.Pattern[str] = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.png$", re.IGNORECASE
)


def resolve_kb_screenshot_file(
    screen_code: str,
    filename: str,
    *,
    repo_root: Path | None = None,
) -> Path:
    """Xác thực đường dẫn ảnh PNG trong ``docs/ai-playbook/screenshots/`` chống path traversal."""
    sc_clean = (screen_code or "").strip()
    fn_clean = (filename or "").strip()
    if (
        not sc_clean
        or not fn_clean
        or ".." in sc_clean
        or ".." in fn_clean
        or not _SCREEN_CODE_SEGMENT_RE.match(sc_clean)
        or not _SCREENSHOT_FILENAME_RE.match(fn_clean)
    ):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Định danh màn hình hoặc tên tệp ảnh chụp không hợp lệ.",
        )

    root = repo_root if repo_root is not None else _DEFAULT_REPO_ROOT
    base_dir = (root / "docs" / "ai-playbook" / "screenshots").resolve()
    target = (base_dir / sc_clean / fn_clean).resolve()
    try:
        target.relative_to(base_dir)
    except ValueError as exc:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Đường dẫn ảnh chụp nằm ngoài thư mục cho phép.",
        ) from exc

    if not target.is_file():
        raise ServiceError(
            ErrorCode.NOT_FOUND,
            "Không tìm thấy ảnh chụp màn hình được yêu cầu.",
        )
    return target


def _extract_task_dir_from_ref(source_ref: str | None) -> str:
    if not source_ref:
        return ""
    norm = source_ref.replace("\\", "/").strip("/")
    parts = norm.split("/")
    if len(parts) >= 3 and parts[0] == "docs" and parts[1] == "tasks":
        return parts[2]
    return ""


def _extract_task_files_dict(item: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    raw_meta = item.get("meta")
    m_meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
    raw_files_obj = m_meta.get("task_files")
    raw_files: Mapping[str, Any] = raw_files_obj if isinstance(raw_files_obj, Mapping) else {}
    task_md = str(raw_files.get("task_md") or item.get("content_md") or "")
    plan_md = str(raw_files.get("plan_md") or "")
    decisions_md = str(raw_files.get("decisions_md") or "")
    checklist_md = str(raw_files.get("checklist_md") or "")
    task_files = {
        "task_md": task_md,
        "plan_md": plan_md,
        "decisions_md": decisions_md,
        "checklist_md": checklist_md,
    }
    available_files: list[str] = []
    for fname, key in (
        ("task.md", "task_md"),
        ("plan.md", "plan_md"),
        ("decisions.md", "decisions_md"),
        ("checklist.md", "checklist_md"),
    ):
        if task_files[key].strip():
            available_files.append(fname)
    return task_files, available_files


def _select_effective_screenshots(
    item: Mapping[str, Any],
    db_shots: list[Any],
    manifest_shots: list[dict[str, Any]],
    repo_root: Path,
) -> list[Any]:
    """Ưu tiên danh sách screenshot mới hơn/đầy đủ hơn từ manifest.json trên đĩa (0ms mtime cache)."""
    if not manifest_shots:
        return db_shots
    if not db_shots:
        return manifest_shots

    db_rel_paths = {
        str(s.get("rel_path") or "").strip().lstrip("/")
        for s in db_shots
        if isinstance(s, Mapping) and s.get("rel_path")
    }
    manifest_rel_paths = {
        str(s.get("rel_path") or "").strip().lstrip("/")
        for s in manifest_shots
        if isinstance(s, Mapping) and s.get("rel_path")
    }
    db_from_manifest = (
        any(isinstance(s, Mapping) and "captured_at" in s for s in db_shots)
        or (bool(db_rel_paths) and db_rel_paths <= manifest_rel_paths)
    )
    if not db_from_manifest:
        return db_shots

    if len(manifest_shots) > len(db_shots) or manifest_rel_paths != db_rel_paths:
        return manifest_shots

    manifest_path = repo_root / "docs" / "ai-playbook" / "screenshots" / "manifest.json"
    updated_iso = str(item.get("updated_at") or "").strip()
    if manifest_path.is_file() and updated_iso:
        try:
            manifest_dt = datetime.fromtimestamp(manifest_path.stat().st_mtime, tz=UTC).replace(tzinfo=None)
            clean_iso = updated_iso[:-1] if updated_iso.endswith("Z") else updated_iso
            item_dt = datetime.fromisoformat(clean_iso).replace(tzinfo=None)
            if manifest_dt > item_dt:
                return manifest_shots
        except (OSError, ValueError):
            pass
    return manifest_shots if len(manifest_shots) >= len(db_shots) else db_shots


@service
@requires_menu("ai_playbook")
def get_kb_task_artifact_files(
    ctx: Ctx,
    task_ref: int | str,
    *,
    project_code: str = "RECONHUB",
) -> dict[str, Any]:
    """Nạp lười nội dung 4 tệp Markdown (`task/plan/decisions/checklist`) của 1 Task Artifact khi người dùng chọn."""
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    norm_proj = (project_code or "RECONHUB").strip().upper()
    with eng.connect() as conn:
        task_item: dict[str, Any] | None = None
        if isinstance(task_ref, int) or (isinstance(task_ref, str) and task_ref.strip().isdigit()):
            task_item = kb_repo.get_item_by_id(conn, int(str(task_ref).strip()))
        if task_item is None and isinstance(task_ref, str) and task_ref.strip():
            task_item = kb_repo.get_item_by_project_code(conn, norm_proj, task_ref.strip().upper())
        if task_item is None:
            raise ServiceError(ErrorCode.KB_ITEM_NOT_FOUND, "Không tìm thấy hồ sơ Task yêu cầu.")

    raw_meta = task_item.get("meta")
    t_meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
    t_dir = str(t_meta.get("task_dir") or _extract_task_dir_from_ref(task_item.get("source_ref")) or "")
    task_files, available_files = _extract_task_files_dict(task_item)
    return {
        "id": int(task_item["id"]),
        "code": str(task_item["code"]),
        "title": str(task_item["title"]),
        "task_dir": t_dir,
        "task_num": t_meta.get("task_num"),
        "available_files": available_files,
        "task_files": task_files,
    }


def _build_screen_context_in_conn(
    conn: Connection,
    item: Mapping[str, Any],
    *,
    repo_root: Path = _DEFAULT_REPO_ROOT,
) -> dict[str, Any]:
    """Dựng ngữ cảnh liên kết màn hình từ 1 ``Connection`` đang mở và ``item`` đã tải."""
    project_code = str(item.get("project_code") or "RECONHUB").strip().upper()
    raw_item_meta = item.get("meta")
    meta: Mapping[str, Any] = raw_item_meta if isinstance(raw_item_meta, Mapping) else {}

    proj_candidates = kb_repo.list_project_context_candidates(conn, project_code)

    task_by_code: dict[str, dict[str, Any]] = {}
    task_by_dir: dict[str, dict[str, Any]] = {}
    project_docs: list[dict[str, Any]] = []

    for p_it in proj_candidates:
        raw_p_meta = p_it.get("meta")
        p_meta: Mapping[str, Any] = raw_p_meta if isinstance(raw_p_meta, Mapping) else {}
        is_task = (
            str(p_it.get("archetype_code") or "").strip().upper() == "TASK_ARTIFACT"
            or str(p_meta.get("artifact_kind") or "").strip().upper() == "TASK_ARTIFACT"
        )
        if is_task:
            t_code = str(p_it.get("code") or "").strip().upper()
            t_dir = str(
                p_meta.get("task_dir")
                or _extract_task_dir_from_ref(p_it.get("source_ref"))
                or ""
            ).strip()
            p_entry = dict(p_it)
            p_entry["_task_dir"] = t_dir
            if t_code:
                task_by_code[t_code] = p_entry
            if t_dir:
                task_by_dir[t_dir] = p_entry
            continue

        doc_role = str(p_meta.get("doc_role") or "").strip().upper()
        p_cat = str(p_it.get("category") or "").strip().upper()
        if (
            doc_role in {"PRD", "DESIGN_SYSTEM", "SPEC", "PROMPT"}
            or p_cat == "PROMPT_TEMPLATE"
            or bool(p_meta.get("is_living_doc"))
            or bool(p_meta.get("is_project_doc"))
        ):
            project_docs.append(
                {
                    "id": int(p_it["id"]),
                    "code": str(p_it["code"]),
                    "title": str(p_it["title"]),
                    "doc_role": doc_role or None,
                    "category": p_cat,
                }
            )

    related_tasks: list[dict[str, Any]] = []
    seen_task_keys: set[str] = set()
    raw_related = meta.get("related_tasks")
    if isinstance(raw_related, list):
        for entry in raw_related:
            req_num: Any = None
            if isinstance(entry, Mapping):
                req_code = str(entry.get("code") or "").strip().upper()
                req_dir = str(entry.get("task_dir") or "").strip()
                req_num = entry.get("task_num")
            else:
                req_code = ""
                req_dir = str(entry or "").strip()
            matched = (task_by_code.get(req_code) if req_code else None) or (
                task_by_dir.get(req_dir) if req_dir else None
            )
            if matched is None:
                continue
            dedup_key = str(matched["code"]).upper()
            if dedup_key in seen_task_keys:
                continue
            seen_task_keys.add(dedup_key)

            eff_dir = str(matched.get("_task_dir") or req_dir)
            is_first = len(related_tasks) == 0
            if is_first:
                full_first = kb_repo.get_item_by_id(conn, int(matched["id"]))
                if full_first is not None:
                    raw_f_meta = full_first.get("meta")
                    f_meta: Mapping[str, Any] = raw_f_meta if isinstance(raw_f_meta, Mapping) else {}
                    task_files, available_files = _extract_task_files_dict(full_first)
                    related_tasks.append(
                        {
                            "id": int(matched["id"]),
                            "code": str(matched["code"]),
                            "task_dir": str(f_meta.get("task_dir") or eff_dir),
                            "task_id": str(f_meta.get("task_dir") or eff_dir),
                            "task_slug": str(f_meta.get("task_dir") or eff_dir),
                            "task_num": f_meta.get("task_num") if f_meta.get("task_num") is not None else req_num,
                            "title": str(matched.get("title") or ""),
                            "status": "ACTIVE",
                            "available_files": available_files,
                            "files_loaded": True,
                            "task_files": task_files,
                        }
                    )
                    continue

            related_tasks.append(
                {
                    "id": int(matched["id"]),
                    "code": str(matched["code"]),
                    "task_dir": eff_dir,
                    "task_id": eff_dir,
                    "task_slug": eff_dir,
                    "task_num": req_num,
                    "title": str(matched.get("title") or ""),
                    "status": "ACTIVE",
                    "available_files": ["task.md", "plan.md", "decisions.md", "checklist.md"],
                    "files_loaded": False,
                }
            )

    manifest_shots = scan_screen_screenshots_manifest(repo_root).get(str(item["code"]), [])
    raw_db_shots = meta.get("screenshots")
    db_shots_list = list(raw_db_shots) if isinstance(raw_db_shots, list) else []
    effective_shots = _select_effective_screenshots(
        item,
        db_shots_list,
        manifest_shots,
        repo_root,
    )

    screenshots_base = (repo_root / "docs" / "ai-playbook" / "screenshots").resolve()
    screenshots: list[dict[str, Any]] = []
    for shot in effective_shots:
        if not isinstance(shot, Mapping):
            continue
        rel_path = str(shot.get("rel_path") or "").strip().lstrip("/")
        if not rel_path or ".." in rel_path or "\\" in rel_path:
            continue
        shot_entry = dict(shot)
        shot_entry["url"] = f"/download/kb-screenshot/{rel_path}"
        candidate_file = (screenshots_base / rel_path).resolve()
        shot_entry["available"] = bool(
            candidate_file.is_relative_to(screenshots_base) and candidate_file.is_file()
        )
        screenshots.append(shot_entry)

    return {
        "item_id": int(item["id"]),
        "code": str(item["code"]),
        "project_code": project_code,
        "related_tasks": related_tasks,
        "project_docs": project_docs,
        "screenshots": screenshots,
    }


@service
@requires_menu("ai_playbook")
def get_kb_screen_context(ctx: Ctx, item_id: int) -> dict[str, Any]:
    """Nạp lười ngữ cảnh liên kết của màn hình (`related_tasks`, `project_docs`, `screenshots`)."""
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    with eng.connect() as conn:
        item = kb_repo.get_item_by_id(conn, int(item_id))
        if item is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy mục tri thức.")
        return _build_screen_context_in_conn(conn, item)


@service
@requires_menu("ai_playbook")
def get_kb_initial_page_data(
    ctx: Ctx,
    *,
    target_stack: str = DEFAULT_STACK_CODE,
    ai_target: str = "antigravity",
    project_name: str = "NewProject",
    entity_name: str = "Entity",
    db_dialect: str = "PostgreSQL",
) -> dict[str, Any]:
    """Nạp toàn bộ dữ liệu khởi tạo trang `/ai-playbook` trong 1 connection DB duy nhất."""
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    initial_item: dict[str, Any] | None = None
    initial_revisions: list[dict[str, Any]] = []
    initial_screen_context: dict[str, Any] = {}

    with eng.connect() as conn:
        projects = kb_repo.list_projects(conn)
        items = kb_repo.list_items(
            conn,
            only_active=True,
            include_content=False,
            include_meta=False,
            include_prompt=False,
        )
        stats = {
            "total": len(items),
            "universal": sum(1 for it in items if it["scope_tier"] == "UNIVERSAL"),
            "stack_pack": sum(1 for it in items if it["scope_tier"] == "STACK_PACK"),
            "project_local": sum(1 for it in items if it["scope_tier"] == "PROJECT_LOCAL"),
            "blueprints": sum(1 for it in items if it["category"] == "SCREEN_BLUEPRINT"),
            "standards": sum(1 for it in items if it["category"] != "SCREEN_BLUEPRINT"),
        }
        bp_versions = [
            {
                "id": int(it["id"]),
                "code": str(it.get("code") or ""),
                "row_version": int(it.get("row_version") or 1),
            }
            for it in items
            if it["category"] == "SCREEN_BLUEPRINT"
        ]
        drift_items = _drift_blueprints_with_cache(conn, eng, bp_versions)

        if items:
            first_id = int(items[0]["id"])
            initial_item = kb_repo.get_item_by_id(conn, first_id)
            if initial_item is not None:
                initial_revisions = kb_repo.list_revisions(conn, first_id, limit=30)
                initial_screen_context = _build_screen_context_in_conn(conn, initial_item)

    drift = _compute_screen_drift(drift_items)

    prompt_compiled: dict[str, Any] | None = None
    ai_preview: dict[str, str] | None = None
    if initial_item is not None:
        prompt_compiled = compile_prompt(
            initial_item,
            target_stack=target_stack,
            variables={
                "project_name": project_name,
                "entity_name": entity_name,
                "db_dialect": db_dialect,
            },
            include_business_pitfalls=True,
            include_tech_pitfalls=True,
        )
        prompt_compiled["item_id"] = int(initial_item["id"])
        prompt_compiled["code"] = initial_item["code"]
        prompt_compiled["title"] = initial_item["title"]
        try:
            ai_preview = preview_item_for_ai_target(
                initial_item,
                ai_target,
                project_name=project_name,
                target_stack=target_stack,
            )
        except ValueError:
            ai_preview = None

    return {
        "projects": projects,
        "items": items,
        "stats": stats,
        "drift": drift,
        "stack_profiles": list_stack_profiles(),
        "ai_targets": list_ai_targets(),
        "can_edit": is_admin(ctx, engine=eng),
        "initial_item": initial_item,
        "initial_revisions": initial_revisions,
        "initial_screen_context": initial_screen_context,
        "initial_prompt": prompt_compiled,
        "initial_ai_preview": ai_preview,
    }


@service
@requires_menu("ai_playbook")
def export_starter_kit_zip(
    ctx: Ctx,
    dto: KbBundleExportOptionsDTO | dict[str, Any],
) -> dict[str, Any]:
    """Đóng gói Gói Starter Kit Hybrid Đa-AI thành bytes ``.zip`` trong bộ nhớ."""
    validated = (
        dto
        if isinstance(dto, KbBundleExportOptionsDTO)
        else KbBundleExportOptionsDTO.model_validate(dto)
    )
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    with eng.connect() as conn:
        projects = kb_repo.list_projects(conn)
        items = kb_repo.list_items(conn, only_active=True)

    options_dict = validated.model_dump()
    try:
        zip_bytes, manifest = build_starter_kit_zip_bytes(items, projects, options=options_dict)
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
    safe_slug = _safe_file_slug(validated.project_code.lower(), fallback="starter_kit")
    suffix = "system_blueprint" if validated.export_mode == "SYSTEM_BLUEPRINT" else "starter_kit"
    filename = f"{safe_slug}_{suffix}.zip"

    return {
        "filename": filename,
        "zip_bytes": zip_bytes,
        "manifest": manifest,
    }


@service
@requires_menu("ai_playbook")
def export_kb_bundle_json(
    ctx: Ctx,
    *,
    project_code: str | None = None,
    export_mode: str | None = None,
    include_tiers: list[str] | None = None,
    stack_packs: list[str] | None = None,
    target_stack: str | None = None,
    include_screen_blueprints: bool | None = None,
    include_task_artifacts: bool | None = None,
) -> dict[str, Any]:
    """Xuất tệp trao đổi liên dự án ``kb-bundle.json`` đã lọc phạm vi và khử sạch bí mật."""
    eng = get_recon_engine()
    _ensure_seeded(eng, actor=ctx.username)

    norm_proj = project_code.strip().upper() if project_code and project_code.strip() else None
    has_mode_filter = any(
        x is not None
        for x in (
            export_mode,
            include_tiers,
            stack_packs,
            target_stack,
            include_screen_blueprints,
            include_task_artifacts,
        )
    )

    with eng.connect() as conn:
        all_projects = kb_repo.list_projects(conn)
        if has_mode_filter:
            raw_items = kb_repo.list_items(conn, only_active=True)
        else:
            raw_items = kb_repo.list_items(conn, project_code=norm_proj, only_active=True)

    if has_mode_filter:
        eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
        if eff_mode not in {"NEW_PROJECT", "SYSTEM_BLUEPRINT"}:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Chế độ đóng gói không hợp lệ: {export_mode}.",
            )
        eff_tiers = (
            [str(t).strip().upper() for t in include_tiers if str(t).strip()]
            if include_tiers is not None
            else (
                ["UNIVERSAL", "STACK_PACK"]
                if eff_mode == "NEW_PROJECT"
                else ["UNIVERSAL", "STACK_PACK", "PROJECT_LOCAL"]
            )
        )
        eff_packs = [str(p).strip() for p in (stack_packs or []) if str(p).strip()]
        if eff_mode == "NEW_PROJECT":
            filter_opts: dict[str, Any] = {
                "export_mode": "NEW_PROJECT",
                "include_tiers": eff_tiers,
                "stack_packs": eff_packs,
                "target_stack": target_stack,
                "include_screen_blueprints": bool(include_screen_blueprints)
                if (norm_proj == "RECONHUB" and include_screen_blueprints)
                else False,
                "include_task_artifacts": False,
                "selected_project_codes": [norm_proj]
                if (norm_proj and norm_proj != "RECONHUB")
                else (["RECONHUB"] if norm_proj == "RECONHUB" else ["GLOBAL"]),
            }
        else:
            filter_opts = {
                "export_mode": "SYSTEM_BLUEPRINT",
                "include_tiers": eff_tiers,
                "stack_packs": eff_packs,
                "target_stack": target_stack,
                "include_screen_blueprints": True
                if include_screen_blueprints is None
                else bool(include_screen_blueprints),
                "include_task_artifacts": True
                if include_task_artifacts is None
                else bool(include_task_artifacts),
            }
            if norm_proj:
                filter_opts["selected_project_codes"] = [norm_proj]

        try:
            filtered = filter_items_for_export(raw_items, filter_opts)
        except ValueError as exc:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

        if eff_mode == "NEW_PROJECT" and norm_proj != "RECONHUB":
            filtered = [
                it
                for it in filtered
                if str(it.get("project_code") or "").strip().upper() != "RECONHUB"
            ]

        items = [_sanitize_item_for_export(it) for it in filtered]
        ref_proj_codes = {"GLOBAL"} | {
            str(it.get("project_code") or "GLOBAL").strip().upper() for it in items
        }
        if norm_proj and (eff_mode != "NEW_PROJECT" or norm_proj != "RECONHUB"):
            ref_proj_codes.add(norm_proj)
        projects = [
            p for p in all_projects if str(p.get("code") or "").strip().upper() in ref_proj_codes
        ]
        source_project = norm_proj or ("NEW_PROJECT" if eff_mode == "NEW_PROJECT" else "RECONHUB")
        slug_base = _safe_file_slug(source_project.lower(), fallback="kb")
        filename = (
            f"{slug_base}_kb-bundle.json"
            if (norm_proj or eff_mode == "NEW_PROJECT")
            else "kb-bundle.json"
        )
    else:
        items = [_sanitize_item_for_export(it) for it in raw_items]
        if norm_proj:
            proj_codes = {norm_proj} | {str(it["project_code"]).upper() for it in items}
            projects = [p for p in all_projects if str(p["code"]).upper() in proj_codes]
            source_project = norm_proj
            filename = f"{_safe_file_slug(norm_proj.lower())}_kb-bundle.json"
        else:
            projects = all_projects
            source_project = "RECONHUB"
            filename = "kb-bundle.json"

    payload: dict[str, Any] = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "exported_at": utc_now_naive().isoformat() + "Z",
        "source_project": source_project,
        "projects": projects,
        "items": items,
    }
    if export_mode:
        payload["export_mode"] = str(export_mode).strip().upper()
    return {
        "filename": filename,
        "payload": payload,
    }


@service
@requires_menu("ai_playbook")
def import_kb_bundle(
    ctx: Ctx,
    dto: KbBundlePayloadDTO | dict[str, Any],
) -> dict[str, Any]:
    """Nhập và hợp nhất gói ``kb-bundle.json`` từ dự án khác theo khóa ``(PROJECT_CODE, CODE)`` (chỉ ADMIN)."""
    eng = get_recon_engine()
    _require_admin(ctx, "nhập gói tri thức từ dự án khác", engine=eng)

    if isinstance(dto, KbBundlePayloadDTO):
        bundle = dto
    elif isinstance(dto, Mapping):
        normalized = dict(dto)
        if not normalized.get("source_project"):
            fallback_src = (
                normalized.get("project_code")
                or normalized.get("project_name")
                or "IMPORTED"
            )
            normalized["source_project"] = _safe_file_slug(str(fallback_src), "IMPORTED").upper()[:60]
        try:
            bundle = KbBundlePayloadDTO.model_validate(normalized)
        except Exception as exc:
            raise ServiceError(
                ErrorCode.KB_BUNDLE_INVALID,
                f"Cấu trúc tệp kb-bundle.json không hợp lệ: {exc}",
            ) from exc
    else:
        raise ServiceError(
            ErrorCode.KB_BUNDLE_INVALID,
            "Dữ liệu gói nhập phải là đối tượng JSON hợp lệ.",
        )

    if not bundle.schema_version.startswith("1."):
        raise ServiceError(
            ErrorCode.KB_BUNDLE_INVALID,
            f"Phiên bản schema gói không được hỗ trợ: {bundle.schema_version}.",
        )

    # Validate toàn bộ dự án & mục tri thức trước khi mở transaction ghi (all-or-nothing)
    validated_projects: list[KbProjectCreateDTO] = []
    for idx, raw_proj in enumerate(bundle.projects, start=1):
        try:
            validated_projects.append(KbProjectCreateDTO.model_validate(raw_proj))
        except Exception as exc:
            raise ServiceError(
                ErrorCode.KB_BUNDLE_INVALID,
                f"Dự án thứ {idx} trong gói không hợp lệ: {exc}",
            ) from exc

    validated_items: list[KbItemCreateDTO] = []
    for idx, raw_item in enumerate(bundle.items, start=1):
        try:
            item_dto = KbItemCreateDTO.model_validate(raw_item)
        except Exception as exc:
            raise ServiceError(
                ErrorCode.KB_BUNDLE_INVALID,
                f"Mục tri thức thứ {idx} trong gói không hợp lệ: {exc}",
            ) from exc
        _assert_no_secrets(item_dto.model_dump())
        validated_items.append(item_dto)

    now = utc_now_naive()
    projects_created = 0
    inserted = 0
    updated = 0
    skipped = 0

    with eng.begin() as conn:
        known_projects = {str(p["code"]).upper() for p in kb_repo.list_projects(conn)}

        for p_dto in validated_projects:
            if p_dto.code not in known_projects:
                kb_repo.insert_project(
                    conn,
                    {
                        "CODE": p_dto.code,
                        "NAME": p_dto.name,
                        "TECH_STACK_SUMMARY": p_dto.tech_stack_summary,
                        "DESCRIPTION": p_dto.description,
                        "IS_SYSTEM": "N",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                        "UPDATED_AT": now,
                    },
                )
                known_projects.add(p_dto.code)
                projects_created += 1

        # Tự tạo bản ghi dự án cho mọi project_code có trong items nhưng chưa khai báo trong projects[]
        for it_dto in validated_items:
            if it_dto.project_code not in known_projects:
                kb_repo.insert_project(
                    conn,
                    {
                        "CODE": it_dto.project_code,
                        "NAME": it_dto.project_code,
                        "TECH_STACK_SUMMARY": None,
                        "DESCRIPTION": f"Dự án được tạo tự động khi nhập gói từ {bundle.source_project}",
                        "IS_SYSTEM": "N",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                        "UPDATED_AT": now,
                    },
                )
                known_projects.add(it_dto.project_code)
                projects_created += 1

        existing_all = kb_repo.list_items(conn, only_active=False)
        existing_by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(it["project_code"]).upper(), str(it["code"]).upper()): it
            for it in existing_all
        }

        for it_dto in validated_items:
            key = (it_dto.project_code, it_dto.code)
            existing = existing_by_key.get(key)
            eff_pack = it_dto.stack_pack_code if it_dto.scope_tier == "STACK_PACK" else None

            if existing is None:
                new_id = kb_repo.insert_item(
                    conn,
                    {
                        "CODE": it_dto.code,
                        "PROJECT_CODE": it_dto.project_code,
                        "TITLE": it_dto.title,
                        "CATEGORY": it_dto.category,
                        "SCOPE_TIER": it_dto.scope_tier,
                        "STACK_PACK_CODE": eff_pack,
                        "ARCHETYPE_CODE": it_dto.archetype_code,
                        "SUMMARY": it_dto.summary,
                        "CONTENT_MD": it_dto.content_md,
                        "PROMPT_CORE_MD": it_dto.prompt_core_md,
                        "BUSINESS_PITFALLS_JSON": it_dto.business_pitfalls,
                        "TECH_PITFALLS_JSON": it_dto.tech_pitfalls,
                        "META_JSON": it_dto.meta,
                        "SOURCE_REF": it_dto.source_ref,
                        "ITEM_VERSION": 1,
                        "IS_ACTIVE": "Y" if it_dto.is_active else "N",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                        "UPDATED_BY": ctx.username,
                        "UPDATED_AT": now,
                        "ROW_VERSION": 1,
                    },
                )
                created = kb_repo.get_item_by_id(conn, new_id)
                assert created is not None
                kb_repo.insert_revision(
                    conn,
                    {
                        "ITEM_ID": new_id,
                        "ITEM_VERSION": 1,
                        "SNAPSHOT_JSON": _build_item_snapshot(created),
                        "CHANGE_NOTE": f"Nhập mới từ gói {bundle.source_project}",
                        "CREATED_BY": ctx.username,
                        "CREATED_AT": now,
                    },
                )
                existing_by_key[key] = created
                inserted += 1
                continue

            # Kiểm tra xem nội dung có thực sự thay đổi không
            is_same = (
                str(existing["title"]) == it_dto.title
                and str(existing["category"]) == it_dto.category
                and str(existing["scope_tier"]) == it_dto.scope_tier
                and existing["stack_pack_code"] == eff_pack
                and existing["archetype_code"] == it_dto.archetype_code
                and (existing["summary"] or None) == it_dto.summary
                and str(existing["content_md"]) == it_dto.content_md
                and (existing["prompt_core_md"] or None) == it_dto.prompt_core_md
                and list(existing["business_pitfalls"] or []) == it_dto.business_pitfalls
                and list(existing["tech_pitfalls"] or []) == it_dto.tech_pitfalls
                and dict(existing["meta"] or {}) == it_dto.meta
                and existing["source_ref"] == it_dto.source_ref
                and bool(existing["is_active"]) == it_dto.is_active
            )
            if is_same:
                skipped += 1
                continue

            next_ver = int(existing["item_version"]) + 1
            next_row_ver = int(existing["row_version"]) + 1
            affected = kb_repo.update_item(
                conn,
                int(existing["id"]),
                {
                    "TITLE": it_dto.title,
                    "CATEGORY": it_dto.category,
                    "SCOPE_TIER": it_dto.scope_tier,
                    "STACK_PACK_CODE": eff_pack,
                    "ARCHETYPE_CODE": it_dto.archetype_code,
                    "SUMMARY": it_dto.summary,
                    "CONTENT_MD": it_dto.content_md,
                    "PROMPT_CORE_MD": it_dto.prompt_core_md,
                    "BUSINESS_PITFALLS_JSON": it_dto.business_pitfalls,
                    "TECH_PITFALLS_JSON": it_dto.tech_pitfalls,
                    "META_JSON": it_dto.meta,
                    "SOURCE_REF": it_dto.source_ref,
                    "ITEM_VERSION": next_ver,
                    "IS_ACTIVE": "Y" if it_dto.is_active else "N",
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": next_row_ver,
                },
                expected_row_version=int(existing["row_version"]),
            )
            if affected == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Dữ liệu mục tri thức vừa bị thay đổi đồng thời. Vui lòng tải lại.",
                )
            merged_item = kb_repo.get_item_by_id(conn, int(existing["id"]))
            assert merged_item is not None
            kb_repo.insert_revision(
                conn,
                {
                    "ITEM_ID": int(existing["id"]),
                    "ITEM_VERSION": next_ver,
                    "SNAPSHOT_JSON": _build_item_snapshot(merged_item),
                    "CHANGE_NOTE": f"Hợp nhất từ gói {bundle.source_project}",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                },
            )
            existing_by_key[key] = merged_item
            updated += 1

        write_audit_log(
            conn,
            entity="KB_BUNDLE",
            entity_id=bundle.source_project,
            action="IMPORT",
            actor=ctx.username,
            new_data={
                "source_project": bundle.source_project,
                "projects_created": projects_created,
                "inserted": inserted,
                "updated": updated,
                "skipped": skipped,
            },
            now=now,
        )
    invalidate_kb_backfill_cache(eng)

    return {
        "projects_created": projects_created,
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
    }
