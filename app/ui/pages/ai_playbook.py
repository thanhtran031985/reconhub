"""Trang Kho tri thức AI & Màn hình (/ai-playbook) — Task 999 Bước 5.

Giao diện Master–Detail Fluent Compact (không cuộn toàn trang ở 1440x900 và 1366x768):
- Thanh công cụ trên 1 dòng gọn: chuyển phân khu (Tất cả / Khung chuẩn / Hồ sơ màn hình),
  tìm kiếm, lọc Tầng / Danh mục / Dự án nguồn, chip báo Screen Drift (chỉ hiện khi > 0),
  và cụm nút hành động phân nhóm bằng dấu `|` (Đồng bộ Repo, Nhập gói dự án, Thêm mục,
  Đóng gói cho Dự án mới).
- Cột trái Master (~42%): Tabulator Grid dùng chung `00_tabulator_shared.js`, đủ 4 trạng thái
  dữ liệu (đang tải, trống, lỗi giữ dữ liệu cũ kèm Thử lại, có dữ liệu).
- Cột phải Detail (~58%): Header gọn kèm nút quản trị inline + 3 Tab cuộn nội bộ độc lập:
  1. Tổng quan & Cảnh báo lỗi (metadata kiến trúc, 2 thẻ Cảnh báo Nghiệp vụ & Kỹ thuật, Markdown).
  2. Trình sinh Prompt Đa-Stack (chọn 6 Tech Stack đích, biến mẫu, bật/tắt cảnh báo, Sao chép).
  3. Xem trước Chuẩn Đa-AI (5 hệ sinh thái AI) & Lịch sử phiên bản (Khôi phục phiên bản).
- 5 Modal: Thêm/Chỉnh sửa mục, Thăng hạng tầng, Xác nhận xóa, Nhập gói kb-bundle.json,
  Đóng gói Starter Kit (.zip) cho Dự án mới.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

import dash
import dash_mantine_components as dmc
from dash import (
    ALL,
    ClientsideFunction,
    Input,
    Output,
    State,
    callback,
    clientside_callback,
    dcc,
    html,
    no_update,
)
from dash import ctx as dash_ctx
from dash_iconify import DashIconify
from pydantic import ValidationError

import app.services.ai_playbook as kb_svc
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.schemas.ai_playbook import (
    KB_AI_TARGET_LABELS,
    KB_AI_TARGETS,
    KB_CATEGORIES,
    KB_CATEGORY_LABELS,
    KB_EXPORT_MODE_LABELS,
    KB_EXPORT_MODES,
    KB_SCOPE_TIER_LABELS,
    KB_SCOPE_TIERS,
    KbBundlePayloadDTO,
    KbItemCreateDTO,
    KbItemUpdateDTO,
    KbPromoteTierDTO,
    KbPromptCompileRequestDTO,
)
from app.services.ai_playbook import (
    compile_kb_item_prompt,
    create_kb_item,
    delete_kb_item,
    get_kb_item_detail,
    get_kb_task_artifact_files,
    import_kb_bundle,
    list_kb_overview,
    preview_kb_item_ai_format,
    promote_kb_item_tier,
    restore_kb_item_revision,
    sync_from_reconhub_repo,
    update_kb_item,
)
from app.services.perm import has_role, page_gate
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_danger, button_primary
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import toast_error, toast_success
from app.ui.formatters import format_number, format_vn_minute_dt

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/ai-playbook",
        title="Kho tri thức AI & Màn hình — ReconHub",
        name="Kho tri thức AI & Màn hình",
    )
except Exception:
    pass

MENU_CODE = "ai_playbook"

_BANG_CHAR = chr(33)

VIEW_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả"},
    {"value": "STANDARDS", "label": "Khung chuẩn"},
    {"value": "BLUEPRINTS", "label": "Hồ sơ màn hình"},
]

TIER_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả tầng"},
    *[{"value": tier, "label": KB_SCOPE_TIER_LABELS[tier]} for tier in KB_SCOPE_TIERS],
]

TIER_SELECT_OPTIONS: list[dict[str, str]] = [
    {"value": tier, "label": KB_SCOPE_TIER_LABELS[tier]} for tier in KB_SCOPE_TIERS
]

CATEGORY_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả danh mục"},
    *[{"value": cat, "label": KB_CATEGORY_LABELS[cat]} for cat in KB_CATEGORIES],
    {"value": "TASK_ARTIFACT", "label": "Hồ sơ Task (task/plan/decisions)"},
]

CATEGORY_SELECT_OPTIONS: list[dict[str, str]] = [
    {"value": cat, "label": KB_CATEGORY_LABELS[cat]} for cat in KB_CATEGORIES
]

AI_TARGET_SEGMENT_OPTIONS: list[dict[str, str]] = [
    {"value": "antigravity", "label": "Antigravity / Codex"},
    {"value": "claude", "label": "Claude Code"},
    {"value": "cursor", "label": "Cursor (.mdc)"},
    {"value": "copilot", "label": "GitHub Copilot"},
    {"value": "windsurf", "label": "Windsurf / Cline"},
]

AI_TARGET_MULTI_OPTIONS: list[dict[str, str]] = [
    {"value": code, "label": KB_AI_TARGET_LABELS[code]} for code in KB_AI_TARGETS
]

EXPORT_MODE_SEGMENT_OPTIONS: list[dict[str, str]] = [
    {"value": "NEW_PROJECT", "label": "1. Khởi tạo Dự án Mới (Starter Kit)"},
    {"value": "SYSTEM_BLUEPRINT", "label": "2. Chuyển đổi Hệ thống sang AI & Stack Khác (Full Blueprint)"},
]

KNOWN_STACK_PACKS: list[dict[str, str]] = [
    {"value": "python-dash-mantine", "label": "python-dash-mantine"},
    {"value": "sqlalchemy-sqlite-oracle", "label": "sqlalchemy-sqlite-oracle"},
    {"value": "nextjs-ts-tailwind", "label": "nextjs-ts-tailwind"},
    {"value": "react-fastapi-postgres", "label": "react-fastapi-postgres"},
    {"value": "angular-dotnet-sqlserver", "label": "angular-dotnet-sqlserver"},
]

DEFAULT_STACK_PROFILE_OPTIONS: list[dict[str, str]] = [
    {"value": "python-dash-mantine", "label": "Python 3.12 + Dash 3 + Mantine v8 (DMC 2.x)"},
    {"value": "nextjs-ts-tailwind", "label": "Next.js App Router + TypeScript + Tailwind CSS"},
    {"value": "react-fastapi-postgres", "label": "React + TypeScript + FastAPI + PostgreSQL"},
    {"value": "vue-nestjs-postgres", "label": "Vue 3 + TypeScript + NestJS + PostgreSQL"},
    {"value": "angular-dotnet-sqlserver", "label": "Angular + .NET 8 + SQL Server"},
    {"value": "custom", "label": "Tech Stack tùy chỉnh"},
]

_TIER_BADGE_COLORS: dict[str, str] = {
    "UNIVERSAL": "ok",
    "STACK_PACK": "info",
    "PROJECT_LOCAL": "purple",
}

_SEVERITY_COLORS: dict[str, str] = {
    "HIGH": "crit",
    "MEDIUM": "warn",
    "LOW": "info",
}

_SEVERITY_LABELS: dict[str, str] = {
    "HIGH": "Cao",
    "MEDIUM": "Trung bình",
    "LOW": "Thấp",
}

TASK_FILE_TABS: list[str] = ["task.md", "plan.md", "decisions.md", "checklist.md"]

SHOT_KIND_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả"},
    {"value": "SCREEN", "label": "Màn hình chính"},
    {"value": "FEATURE", "label": "Chức năng / Tab"},
    {"value": "MODAL", "label": "Modal / Drawer"},
]

SHOT_KIND_LABELS: dict[str, str] = {
    "SCREEN": "Màn hình chính",
    "FEATURE": "Chức năng / Tab",
    "MODAL": "Modal / Drawer",
}

SHOT_KIND_BADGE_COLORS: dict[str, str] = {
    "SCREEN": "primary",
    "FEATURE": "info",
    "MODAL": "purple",
}

MAX_IMPORT_UPLOAD_BYTES: int = 10 * 1024 * 1024
MAX_IMPORT_B64_CHARS: int = ((MAX_IMPORT_UPLOAD_BYTES + 2) // 3) * 4 + 64
IMPORT_TEXTAREA_PREVIEW_LIMIT_BYTES: int = 150 * 1024
_LARGE_UPLOAD_PREVIEW_MARKER: str = "/* RECONHUB_KB_LARGE_BUNDLE_PREVIEW */"


# ---------------------------------------------------------------------------
# Pure Helpers (chuẩn hóa dữ liệu, dựng URL tải gói, render thành phần)
# ---------------------------------------------------------------------------


def _can_edit_kb(ctx: Ctx | None) -> bool:
    return bool(ctx is not None and has_role(ctx, "ADMIN"))


def _clean_msg(text: str | None) -> str:
    return str(text or "").replace(_BANG_CHAR, ".").strip()


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:3]:
        loc = ".".join(str(x) for x in err.get("loc", []))
        raw_msg = str(err.get("msg") or "Dữ liệu không hợp lệ").replace("Value error, ", "")
        msg = _clean_msg(raw_msg)
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) if parts else "Dữ liệu chưa hợp lệ."


def _inline_switch(switch_el: Any) -> html.Div:
    return html.Div(className="rh-inline-switch-cell", children=[switch_el])


def _toolbar_sep(*, visible: bool = True, comp_id: str | None = None) -> html.Span:
    kwargs: dict[str, Any] = {
        "className": "kb-toolbar-sep",
        "style": {} if visible else {"display": "none"},
        "children": "|",
    }
    if comp_id:
        kwargs["id"] = comp_id
    return html.Span(**kwargs)


def build_stack_profile_options(stack_profiles: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    if not stack_profiles:
        return list(DEFAULT_STACK_PROFILE_OPTIONS)
    opts: list[dict[str, str]] = []
    seen: set[str] = set()
    for prof in stack_profiles:
        code = str(prof.get("code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        label = str(prof.get("name") or prof.get("label") or code).strip()
        opts.append({"value": code, "label": label})
    return opts or list(DEFAULT_STACK_PROFILE_OPTIONS)


def build_project_filter_options(projects: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = [{"value": "ALL", "label": "Tất cả dự án"}]
    seen: set[str] = set()
    for proj in projects or []:
        code = str(proj.get("code") or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        opts.append({"value": code, "label": code})
    return opts


def build_project_select_options(projects: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = []
    seen: set[str] = set()
    for proj in projects or []:
        code = str(proj.get("code") or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        name = str(proj.get("name") or code).strip()
        opts.append({"value": code, "label": f"{code} — {name}" if name != code else code})
    if not opts:
        opts = [
            {"value": "GLOBAL", "label": "GLOBAL — Chuẩn chung"},
            {"value": "RECONHUB", "label": "RECONHUB — ReconHub"},
        ]
    return opts


def build_master_grid_rows(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for it in items or []:
        cat = str(it.get("category") or "").upper()
        arch = str(it.get("archetype_code") or "").upper()
        cat_label = "Hồ sơ Task" if arch == "TASK_ARTIFACT" else KB_CATEGORY_LABELS.get(cat, cat)
        biz_cnt = len(it.get("business_pitfalls") or [])
        tech_cnt = len(it.get("tech_pitfalls") or [])
        rows.append(
            {
                "id": int(it["id"]),
                "code": str(it.get("code") or ""),
                "title": str(it.get("title") or ""),
                "summary": str(it.get("summary") or ""),
                "scope_tier": str(it.get("scope_tier") or "PROJECT_LOCAL").upper(),
                "category": cat,
                "archetype_code": arch,
                "category_label": cat_label,
                "project_code": str(it.get("project_code") or "GLOBAL").upper(),
                "business_pitfall_count": biz_cnt,
                "tech_pitfall_count": tech_cnt,
                "pitfall_count": biz_cnt + tech_cnt,
                "item_version": int(it.get("item_version") or 1),
            }
        )
    return rows


def build_starter_kit_download_url(
    *,
    export_mode: str | None = "NEW_PROJECT",
    project_name: str | None,
    project_code: str | None,
    target_stack: str | None,
    db_dialect: str | None,
    tiers: list[str] | None,
    stack_packs: list[str] | None,
    ai_targets: list[str] | None,
    include_blueprints: bool | None,
    include_explorer: bool | None,
    include_task_artifacts: bool | None = True,
    include_screenshots: bool | None = True,
) -> str:
    """Dựng URL GET `/download/ai-playbook-kit?...` tương thích hoàn toàn với `app/routes/kb_routes.py`."""
    eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    if eff_mode not in KB_EXPORT_MODES:
        eff_mode = "NEW_PROJECT"
    eff_name = str(project_name or "NewProject").strip() or "NewProject"
    eff_code = str(project_code or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    eff_stack = str(target_stack or "python-dash-mantine").strip() or "python-dash-mantine"
    eff_db = str(db_dialect or "PostgreSQL").strip() or "PostgreSQL"
    eff_tiers = [str(t).strip().upper() for t in (tiers or []) if str(t).strip()] or [
        "UNIVERSAL",
        "STACK_PACK",
    ]
    eff_packs = [str(p).strip() for p in (stack_packs or []) if str(p).strip()]
    eff_ai = [str(a).strip().lower() for a in (ai_targets or []) if str(a).strip()] or list(
        KB_AI_TARGETS
    )

    params: dict[str, str] = {
        "export_mode": eff_mode,
        "project_name": eff_name,
        "project_code": eff_code,
        "target_stack": eff_stack,
        "db_dialect": eff_db,
        "tiers": ",".join(eff_tiers),
        "ai_targets": ",".join(eff_ai),
        "include_blueprints": "1" if include_blueprints else "0",
        "include_explorer": "1" if include_explorer else "0",
        "include_task_artifacts": "1" if include_task_artifacts else "0",
        "include_screenshots": "1" if include_screenshots else "0",
    }
    if eff_packs:
        params["stack_packs"] = ",".join(eff_packs)
    return f"/download/ai-playbook-kit?{urlencode(params)}"


def build_bundle_download_url(
    *,
    export_mode: str | None = "NEW_PROJECT",
    project_code: str | None = "NEW_PROJECT",
    target_stack: str | None = "python-dash-mantine",
    tiers: list[str] | None = None,
    stack_packs: list[str] | None = None,
    include_blueprints: bool | None = True,
    include_task_artifacts: bool | None = True,
) -> str:
    """Dựng URL GET `/download/ai-playbook-bundle?...` đồng bộ chế độ lọc và khử bí mật với Starter Kit."""
    eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    if eff_mode not in KB_EXPORT_MODES:
        eff_mode = "NEW_PROJECT"
    eff_code = str(project_code or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    eff_stack = str(target_stack or "python-dash-mantine").strip() or "python-dash-mantine"
    eff_tiers = [str(t).strip().upper() for t in (tiers or []) if str(t).strip()] or [
        "UNIVERSAL",
        "STACK_PACK",
    ]
    eff_packs = [str(p).strip() for p in (stack_packs or []) if str(p).strip()]
    params: dict[str, str] = {
        "export_mode": eff_mode,
        "project_code": eff_code,
        "target_stack": eff_stack,
        "tiers": ",".join(eff_tiers),
    }
    if eff_packs:
        params["stack_packs"] = ",".join(eff_packs)
    if eff_mode == "SYSTEM_BLUEPRINT":
        params["include_blueprints"] = "1" if include_blueprints else "0"
        params["include_task_artifacts"] = "1" if include_task_artifacts else "0"
    return f"/download/ai-playbook-bundle?{urlencode(params)}"


def render_export_mode_banner(
    export_mode: str | None,
    *,
    blueprint_count: int | None = None,
    table_count: int | None = None,
) -> Any:
    """Hiển thị thẻ tóm tắt thành phần gói xuất theo từng chế độ đóng gói."""
    eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    if eff_mode not in KB_EXPORT_MODES:
        eff_mode = "NEW_PROJECT"
    mode_label = KB_EXPORT_MODE_LABELS.get(eff_mode, eff_mode)
    if eff_mode == "SYSTEM_BLUEPRINT":
        db_part = (
            f"system-blueprint/DATABASE_SCHEMA.md ({table_count} bảng)"
            if table_count
            else "system-blueprint/DATABASE_SCHEMA.md (toàn bộ bảng CSDL)"
        )
        bp_part = (
            f"trọn bộ {blueprint_count} screen-blueprints/<CODE>.md"
            if blueprint_count
            else "trọn bộ screen-blueprints/<CODE>.md"
        )
        desc = (
            "Xuất 5 chuẩn AI + trọn bộ docs/PRD.md, docs/DESIGN_SYSTEM.md, docs/specs/ "
            f"+ {db_part} + system-blueprint/SCREEN_INTERACTION_MAP.md "
            f"+ {bp_part} kèm Deep Screen Anatomy biên dịch sang Tech Stack đích "
            "+ kb-explorer.html."
        )
        cls = "kb-mode-card is-blueprint"
        badge_color = "purple"
        badge_text = "Full Blueprint"
    else:
        desc = (
            "Xuất 5 chuẩn AI + docs/DESIGN_SYSTEM.md Fluent Compact + designs/tokens.json "
            "+ khuôn docs/PRD.template.md và docs/specs/00..07 + 00_BOOTSTRAP_NEW_PROJECT.md "
            "+ kb-explorer.html (không xuất dữ liệu nội bộ dự án hiện hữu)."
        )
        cls = "kb-mode-card"
        badge_color = "info"
        badge_text = "Starter Kit"
    return html.Div(
        className=cls,
        children=[
            dmc.Group(
                justify="space-between",
                align="center",
                gap="xs",
                children=[
                    dmc.Text(mode_label, size="xs", fw=600, c="var(--ink)"),
                    dmc.Badge(badge_text, color=badge_color, variant="light", size="xs"),
                ],
            ),
            dmc.Text(desc, size="xs", c="dimmed"),
        ],
    )


def _render_master_stats_chips(stats: dict[str, Any] | None) -> list[Any]:
    st = stats or {}
    return [
        dmc.Badge(f"Chung {int(st.get('universal') or 0)}", color="ok", variant="light", size="xs"),
        dmc.Badge(f"Stack {int(st.get('stack_pack') or 0)}", color="info", variant="light", size="xs"),
        dmc.Badge(f"Riêng {int(st.get('project_local') or 0)}", color="purple", variant="light", size="xs"),
    ]


def _render_drift_chip_props(drift: dict[str, Any] | None) -> tuple[str, dict[str, str]]:
    uncovered = list((drift or {}).get("uncovered_business_pages") or [])
    if not uncovered:
        return "", {"display": "none"}
    return f"Thiếu hồ sơ: {len(uncovered)} màn hình", {}


def render_detail_header_info(item: dict[str, Any] | None) -> Any:
    if not item:
        return dmc.Text("Chưa chọn mục tri thức", size="sm", fw=600, c="dimmed")
    tier = str(item.get("scope_tier") or "PROJECT_LOCAL").upper()
    cat = str(item.get("category") or "").upper()
    ver = int(item.get("item_version") or 1)
    return html.Div(
        className="kb-detail-header-left",
        children=[
            html.Div(
                className="kb-detail-header-title-row",
                children=[
                    dmc.Badge(
                        str(item.get("code") or ""),
                        variant="outline",
                        color="primary",
                        size="sm",
                        className="kb-mono",
                    ),
                    dmc.Text(str(item.get("title") or ""), size="sm", fw=600, c="var(--ink)"),
                ],
            ),
            dmc.Group(
                gap=6,
                wrap="wrap",
                children=[
                    dmc.Badge(
                        KB_SCOPE_TIER_LABELS.get(tier, tier),
                        color=_TIER_BADGE_COLORS.get(tier, "gray"),
                        variant="light",
                        size="xs",
                    ),
                    dmc.Badge(
                        KB_CATEGORY_LABELS.get(cat, cat),
                        color="gray",
                        variant="light",
                        size="xs",
                    ),
                    dmc.Badge(
                        str(item.get("project_code") or "GLOBAL"),
                        color="gray",
                        variant="outline",
                        size="xs",
                        className="kb-mono",
                    ),
                    dmc.Badge(
                        f"v{ver}",
                        color="info",
                        variant="outline",
                        size="xs",
                        className="kb-mono",
                    ),
                ],
            ),
        ],
    )


def _as_str_list(val: Any) -> list[str]:
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, (list, tuple, set)):
        out: list[str] = []
        for entry in val:
            s = str(entry or "").strip()
            if s:
                out.append(s)
        return out
    return []


def _render_meta_cell(label: str, values: list[str]) -> html.Div | None:
    if not values:
        return None
    return html.Div(
        className="kb-meta-cell",
        children=[
            html.Span(label, className="kb-meta-label"),
            html.Div(
                className="kb-meta-chips",
                children=[html.Span(v, className="kb-chip-mono", title=v) for v in values[:12]],
            ),
        ],
    )


def render_detail_meta_panel(item: dict[str, Any] | None) -> Any:
    if not item:
        return None
    meta = dict(item.get("meta") or {})
    routes = _as_str_list(meta.get("routes") or meta.get("route"))
    page_files = _as_str_list(meta.get("page_files") or meta.get("source_files"))
    ux_pattern = _as_str_list(meta.get("ux_pattern") or item.get("archetype_code"))
    roles = _as_str_list(meta.get("roles"))
    tables = _as_str_list(meta.get("tables"))
    services = _as_str_list(meta.get("services"))
    lessons = _as_str_list(meta.get("related_lessons"))
    stack_pack = _as_str_list(item.get("stack_pack_code"))
    source_ref = _as_str_list(item.get("source_ref"))

    cells = [
        c
        for c in [
            _render_meta_cell("Tuyến đường (Routes)", routes),
            _render_meta_cell("Tệp màn hình (Page Files)", page_files),
            _render_meta_cell("Mẫu UX / Kiến trúc", ux_pattern),
            _render_meta_cell("Phân quyền (Roles)", roles),
            _render_meta_cell("Bảng CSDL (Tables)", tables),
            _render_meta_cell("Dịch vụ liên quan (Services)", services),
            _render_meta_cell("Bài học liên kết", lessons),
            _render_meta_cell("Gói công nghệ (Stack Pack)", stack_pack),
            _render_meta_cell("Tệp nguồn tham chiếu", source_ref),
        ]
        if c is not None
    ]
    summary = str(item.get("summary") or "").strip()
    children: list[Any] = []
    if summary:
        children.append(dmc.Text(summary, size="xs", c="dimmed"))
    if cells:
        children.append(html.Div(className="kb-meta-grid", children=cells))
    return dmc.Stack(gap="xs", children=children) if children else None


def _render_pitfall_card(
    *,
    title: str,
    subtitle: str,
    icon: str,
    tone_cls: str,
    pitfalls: list[dict[str, Any]],
) -> html.Div:
    items_ui: list[Any] = []
    if not pitfalls:
        items_ui.append(
            dmc.Text("Chưa ghi nhận cảnh báo lỗi cho mục này.", size="xs", c="dimmed")
        )
    else:
        for pf in pitfalls:
            sev = str(pf.get("severity") or "HIGH").upper()
            sev_color = _SEVERITY_COLORS.get(sev, "gray")
            sev_label = _SEVERITY_LABELS.get(sev, sev)
            pf_title = str(pf.get("title") or "Cảnh báo")
            pf_detail = str(pf.get("detail") or "")
            pf_guard = str(pf.get("guard") or "").strip()
            body_nodes: list[Any] = [
                dmc.Group(
                    gap=6,
                    align="center",
                    wrap="nowrap",
                    children=[
                        dmc.Badge(sev_label, color=sev_color, variant="light", size="xs"),
                        dmc.Text(pf_title, size="xs", fw=600, c="var(--ink)"),
                    ],
                ),
            ]
            if pf_detail:
                body_nodes.append(html.Div(pf_detail, className="kb-pitfall-detail"))
            if pf_guard:
                body_nodes.append(
                    html.Div(f"Phòng tránh: {pf_guard}", className="kb-pitfall-guard")
                )
            items_ui.append(html.Div(className="kb-pitfall-item", children=body_nodes))

    return html.Div(
        className=f"kb-pitfall-card {tone_cls}",
        children=[
            dmc.Group(
                justify="space-between",
                align="center",
                gap=6,
                children=[
                    dmc.Group(
                        gap=6,
                        align="center",
                        children=[
                            DashIconify(icon=icon, width=16),
                            dmc.Text(title, size="sm", fw=600, c="var(--ink)"),
                        ],
                    ),
                    dmc.Badge(f"{len(pitfalls)} mục", color="gray", variant="light", size="xs"),
                ],
            ),
            dmc.Text(subtitle, size="xs", c="dimmed"),
            dmc.Stack(gap=6, children=items_ui),
        ],
    )


def render_detail_pitfalls_panel(item: dict[str, Any] | None) -> Any:
    if not item:
        return None
    biz = list(item.get("business_pitfalls") or [])
    tech = list(item.get("tech_pitfalls") or [])
    return html.Div(
        className="kb-pitfall-grid",
        children=[
            _render_pitfall_card(
                title="Cảnh báo Lỗi Nghiệp vụ & Biên dữ liệu",
                subtitle="Độc lập ngôn ngữ và framework, giữ nguyên khi đổi Tech Stack",
                icon="lucide:shield-alert",
                tone_cls="is-business",
                pitfalls=biz,
            ),
            _render_pitfall_card(
                title="Cảnh báo Lỗi Kỹ thuật & UI/UX",
                subtitle="Ràng buộc triển khai, hiệu năng, bảo mật và trải nghiệm giao diện",
                icon="lucide:wrench",
                tone_cls="is-tech",
                pitfalls=tech,
            ),
        ],
    )


def _format_anatomy_entry(entry: Any) -> str:
    if entry is None:
        return ""
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, Mapping):
        primary = (
            entry.get("id")
            or entry.get("name")
            or entry.get("code")
            or entry.get("field")
            or entry.get("column_name")
            or entry.get("title")
            or entry.get("label")
            or entry.get("entity")
        )
        secondary = entry.get("type") or entry.get("kind") or entry.get("datatype") or entry.get("role")
        if primary and secondary:
            return f"{primary} ({secondary})"
        if primary:
            return str(primary).strip()
        parts = [f"{k}: {v}" for k, v in entry.items() if v not in (None, "", [], {})]
        return ", ".join(parts[:4])
    if isinstance(entry, Sequence):
        parts = [_format_anatomy_entry(part) for part in entry]
        return ", ".join(p for p in parts if p)
    return str(entry).strip()


def _anatomy_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, Mapping):
        txt = _format_anatomy_entry(val)
        return [txt] if txt else []
    if isinstance(val, Sequence):
        out: list[str] = []
        for entry in val:
            txt = _format_anatomy_entry(entry)
            if txt:
                out.append(txt)
        return out
    s = str(val).strip()
    return [s] if s else []


def _anatomy_kv_cell(label: str, raw_val: Any, *, max_chips: int = 16) -> html.Div | None:
    values = _anatomy_str_list(raw_val)
    if not values:
        return None
    visible = values[:max_chips]
    chips = [html.Span(v, className="kb-chip-mono", title=v) for v in visible]
    if len(values) > max_chips:
        chips.append(
            html.Span(
                f"+{len(values) - max_chips} mục",
                className="kb-chip-mono",
                title=", ".join(values[max_chips:]),
            )
        )
    return html.Div(
        className="kb-meta-cell",
        children=[
            html.Span(label, className="kb-meta-label"),
            html.Div(className="kb-meta-chips", children=chips),
        ],
    )


def _anatomy_join_cell(val: Any) -> str:
    items = _anatomy_str_list(val)
    return ", ".join(items) if items else "—"


def _anatomy_block_shell(
    num: int,
    title: str,
    badge_text: str,
    icon: str,
    body_children: list[Any],
) -> html.Div:
    return html.Div(
        className="kb-anatomy-block",
        children=[
            html.Div(
                className="kb-anatomy-block-head",
                children=[
                    dmc.Group(
                        gap=6,
                        align="center",
                        children=[
                            DashIconify(icon=icon, width=14),
                            dmc.Text(f"{num}. {title}", size="xs", fw=600, c="var(--ink)"),
                        ],
                    ),
                    dmc.Badge(badge_text, color="gray", variant="light", size="xs"),
                ],
            ),
            *body_children,
        ],
    )


def _render_anatomy_layout_block(layout_raw: Any) -> html.Div:
    layout_map: Mapping[str, Any] = layout_raw if isinstance(layout_raw, Mapping) else {}
    field_specs = [
        ("Vùng bố cục (Regions)", layout_map.get("regions")),
        ("Nhóm thanh công cụ (Toolbar)", layout_map.get("toolbar_groups")),
        ("Bộ lọc (Filters)", layout_map.get("filters")),
        ("Thẻ nội dung (Tabs)", layout_map.get("tabs")),
        ("Bảng dữ liệu (Grids)", layout_map.get("grids")),
        ("Modal và Drawer", layout_map.get("modals_and_drawers")),
        ("Trường nhập liệu (Form Fields)", layout_map.get("form_fields")),
    ]
    cells = [c for c in (_anatomy_kv_cell(lbl, raw) for lbl, raw in field_specs) if c is not None]
    total_parts = sum(len(_anatomy_str_list(raw)) for _, raw in field_specs)
    body: list[Any] = (
        [html.Div(className="kb-anatomy-kv-grid", children=cells)]
        if cells
        else [dmc.Text("Chưa có thông số bố cục và thành phần UI.", size="xs", c="dimmed")]
    )
    return _anatomy_block_shell(
        1,
        "Bố cục và Thành phần UI",
        f"{total_parts} thành phần",
        "lucide:layout-template",
        body,
    )


def _render_anatomy_interaction_block(raw_im: Any) -> html.Div:
    rows_raw: list[Any] = []
    if isinstance(raw_im, Mapping):
        candidate = raw_im.get("rows") or raw_im.get("callbacks") or raw_im.get("items") or []
        if isinstance(candidate, Sequence) and not isinstance(candidate, str):
            rows_raw = list(candidate)
    elif isinstance(raw_im, Sequence) and not isinstance(raw_im, str):
        rows_raw = list(raw_im)

    table_rows: list[Any] = []
    for entry in rows_raw:
        if not isinstance(entry, Mapping):
            continue
        fn_name = str(entry.get("callback_fn") or entry.get("name") or "callback").strip()
        kind = str(entry.get("kind") or "server").strip()
        table_rows.append(
            html.Tr(
                children=[
                    html.Td(html.Span(fn_name, className="kb-mono")),
                    html.Td(kind),
                    html.Td(_anatomy_join_cell(entry.get("triggers"))),
                    html.Td(_anatomy_join_cell(entry.get("states"))),
                    html.Td(_anatomy_join_cell(entry.get("service_calls"))),
                    html.Td(_anatomy_join_cell(entry.get("outputs"))),
                    html.Td(_anatomy_join_cell(entry.get("side_effects"))),
                ]
            )
        )

    if table_rows:
        body: list[Any] = [
            html.Div(
                className="kb-anatomy-table-wrap",
                children=html.Table(
                    className="kb-anatomy-table",
                    children=[
                        html.Thead(
                            html.Tr(
                                children=[
                                    html.Th("Hàm Callback"),
                                    html.Th("Loại"),
                                    html.Th("Triggers (Input)"),
                                    html.Th("States"),
                                    html.Th("Service Calls"),
                                    html.Th("Outputs"),
                                    html.Th("Tác dụng phụ (Side Effects)"),
                                ]
                            )
                        ),
                        html.Tbody(children=table_rows),
                    ],
                ),
            )
        ]
    else:
        body = [dmc.Text("Chưa có dữ liệu ma trận tương tác callback.", size="xs", c="dimmed")]

    return _anatomy_block_shell(
        2,
        "Ma trận Tương tác và Luồng Callback",
        f"{len(table_rows)} luồng",
        "lucide:git-branch",
        body,
    )


def _render_anatomy_rbac_block(raw_api: Any) -> html.Div:
    api_map: Mapping[str, Any] = raw_api if isinstance(raw_api, Mapping) else {}
    specs = [
        ("Mã Menu (menu_codes)", api_map.get("menu_codes")),
        ("Vai trò được phép (allowed_roles)", api_map.get("allowed_roles")),
        ("Chốt chặn ghi (write_guard)", api_map.get("write_guard")),
        ("DTOs / Schemas (dtos)", api_map.get("dtos")),
        ("Hàm Service (service_functions)", api_map.get("service_functions")),
        ("Thực thể Audit (audit_entities)", api_map.get("audit_entities")),
    ]
    cells = [c for c in (_anatomy_kv_cell(lbl, raw) for lbl, raw in specs) if c is not None]
    total = sum(len(_anatomy_str_list(raw)) for _, raw in specs)
    body: list[Any] = (
        [html.Div(className="kb-anatomy-kv-grid", children=cells)]
        if cells
        else [dmc.Text("Chưa có thông số hợp đồng API, RBAC và Audit.", size="xs", c="dimmed")]
    )
    return _anatomy_block_shell(
        3,
        "Hợp đồng API, Phân quyền RBAC và Audit",
        f"{total} mục",
        "lucide:shield-check",
        body,
    )


def _render_anatomy_db_block(raw_db: Any) -> html.Div:
    tables_list: list[Mapping[str, Any]] = []
    if isinstance(raw_db, Mapping):
        if "table_name" in raw_db or "columns" in raw_db:
            tables_list = [raw_db]
        elif isinstance(raw_db.get("tables"), Sequence) and not isinstance(raw_db.get("tables"), str):
            tables_list = [t for t in raw_db["tables"] if isinstance(t, Mapping)]
        else:
            for k, v in raw_db.items():
                if isinstance(v, Mapping):
                    merged = {"table_name": k, **v}
                    tables_list.append(merged)
    elif isinstance(raw_db, Sequence) and not isinstance(raw_db, str):
        tables_list = [t for t in raw_db if isinstance(t, Mapping)]

    subtables_ui: list[Any] = []
    for tbl in tables_list:
        tname = str(tbl.get("table_name") or "TABLE").strip()
        domain = str(tbl.get("domain") or "").strip()
        desc = str(tbl.get("description") or "").strip()
        pk_text = _anatomy_join_cell(tbl.get("primary_key"))

        head_badges: list[Any] = [
            dmc.Badge(tname, color="primary", variant="outline", size="xs", className="kb-mono"),
        ]
        if domain:
            head_badges.append(dmc.Badge(domain, color="info", variant="light", size="xs"))
        if pk_text != "—":
            head_badges.append(html.Span(f"PK: {pk_text}", className="kb-chip-mono"))

        tbl_children: list[Any] = [dmc.Group(gap=6, wrap="wrap", children=head_badges)]
        if desc:
            tbl_children.append(dmc.Text(desc, size="xs", c="dimmed"))

        cols_raw = tbl.get("columns")
        if isinstance(cols_raw, Sequence) and not isinstance(cols_raw, str) and cols_raw:
            if isinstance(cols_raw[0], Mapping):
                col_rows: list[Any] = []
                for col in cols_raw:
                    if not isinstance(col, Mapping):
                        continue
                    cname = str(col.get("name") or col.get("column_name") or "").strip()
                    ctype = str(col.get("type") or col.get("datatype") or col.get("sql_type") or "").strip()
                    nullable = col.get("nullable")
                    null_txt = "NULL" if nullable is True else ("NOT NULL" if nullable is False else str(nullable or "—"))
                    note = str(col.get("description") or col.get("note") or col.get("default") or "—").strip()
                    col_rows.append(
                        html.Tr(
                            children=[
                                html.Td(html.Span(cname or "—", className="kb-mono")),
                                html.Td(html.Span(ctype or "—", className="kb-mono")),
                                html.Td(null_txt),
                                html.Td(note),
                            ]
                        )
                    )
                tbl_children.append(
                    html.Div(
                        className="kb-anatomy-table-wrap",
                        children=html.Table(
                            className="kb-anatomy-table",
                            children=[
                                html.Thead(
                                    html.Tr(
                                        children=[
                                            html.Th("Tên cột"),
                                            html.Th("Kiểu dữ liệu"),
                                            html.Th("Nullable"),
                                            html.Th("Mô tả / Mặc định"),
                                        ]
                                    )
                                ),
                                html.Tbody(children=col_rows),
                            ],
                        ),
                    )
                )
            else:
                col_cell = _anatomy_kv_cell("Danh sách cột", cols_raw, max_chips=24)
                if col_cell is not None:
                    tbl_children.append(col_cell)

        extra_cells = [
            c
            for c in [
                _anatomy_kv_cell("Khóa ngoại (Foreign Keys)", tbl.get("foreign_keys")),
                _anatomy_kv_cell("Chỉ mục (Indexes)", tbl.get("indexes")),
                _anatomy_kv_cell("Ràng buộc (Check Constraints)", tbl.get("check_constraints")),
            ]
            if c is not None
        ]
        if extra_cells:
            tbl_children.append(html.Div(className="kb-anatomy-kv-grid", children=extra_cells))

        subtables_ui.append(html.Div(className="kb-anatomy-subtable", children=tbl_children))

    body: list[Any] = (
        subtables_ui
        if subtables_ui
        else [dmc.Text("Màn hình này không sử dụng bảng CSDL riêng.", size="xs", c="dimmed")]
    )
    return _anatomy_block_shell(
        4,
        "Schema Cơ sở dữ liệu (CSDL)",
        f"{len(tables_list)} bảng",
        "lucide:database",
        body,
    )


def _render_anatomy_state_machine_block(raw_sm: Any) -> html.Div:
    machines: list[Mapping[str, Any]] = []
    if isinstance(raw_sm, Mapping):
        if any(k in raw_sm for k in ("entity", "states", "transitions", "mermaid")):
            machines = [raw_sm]
    elif isinstance(raw_sm, Sequence) and not isinstance(raw_sm, str):
        machines = [m for m in raw_sm if isinstance(m, Mapping)]

    parts: list[Any] = []
    for sm in machines:
        entity = str(sm.get("entity") or "Entity").strip()
        states_list = _anatomy_str_list(sm.get("states"))
        trans_raw = sm.get("transitions")
        mermaid_src = str(sm.get("mermaid") or "").strip()

        sub_children: list[Any] = [
            dmc.Group(
                gap=6,
                wrap="wrap",
                children=[
                    dmc.Badge(entity, color="primary", variant="outline", size="xs", className="kb-mono"),
                    *[html.Span(st, className="kb-chip-mono") for st in states_list[:16]],
                ],
            )
        ]

        if isinstance(trans_raw, Sequence) and not isinstance(trans_raw, str) and trans_raw:
            if isinstance(trans_raw[0], Mapping):
                t_rows: list[Any] = []
                for tr in trans_raw:
                    if not isinstance(tr, Mapping):
                        continue
                    src = str(tr.get("from_state") or tr.get("from") or tr.get("source") or "—")
                    dst = str(tr.get("to_state") or tr.get("to") or tr.get("target") or "—")
                    ev = str(tr.get("event") or tr.get("trigger") or tr.get("action") or "—")
                    gd = str(tr.get("guard") or tr.get("condition") or "—")
                    t_rows.append(
                        html.Tr(
                            children=[
                                html.Td(html.Span(src, className="kb-mono")),
                                html.Td(html.Span(dst, className="kb-mono")),
                                html.Td(ev),
                                html.Td(gd),
                            ]
                        )
                    )
                sub_children.append(
                    html.Div(
                        className="kb-anatomy-table-wrap",
                        children=html.Table(
                            className="kb-anatomy-table",
                            children=[
                                html.Thead(
                                    html.Tr(
                                        children=[
                                            html.Th("Từ trạng thái"),
                                            html.Th("Sang trạng thái"),
                                            html.Th("Sự kiện / Hành động"),
                                            html.Th("Điều kiện bảo vệ"),
                                        ]
                                    )
                                ),
                                html.Tbody(children=t_rows),
                            ],
                        ),
                    )
                )
            else:
                tr_cell = _anatomy_kv_cell("Chuyển trạng thái", trans_raw)
                if tr_cell is not None:
                    sub_children.append(tr_cell)

        if mermaid_src:
            sub_children.append(html.Pre(mermaid_src, className="kb-anatomy-mermaid"))

        parts.append(html.Div(className="kb-anatomy-subtable", children=sub_children))

    body: list[Any] = (
        parts
        if parts
        else [dmc.Text("Màn hình này không có máy trạng thái phức tạp.", size="xs", c="dimmed")]
    )
    return _anatomy_block_shell(
        5,
        "Máy trạng thái (State Machine)",
        f"{len(machines)} luồng",
        "lucide:workflow",
        body,
    )


def render_detail_deep_anatomy_panel(item: dict[str, Any] | None) -> Any:
    """Hiển thị 5 khối Giải phẫu Màn hình Sâu từ `item['meta']['deep_anatomy']` (trả None khi không có)."""
    if not item:
        return None
    meta = item.get("meta")
    if not isinstance(meta, Mapping):
        return None
    deep = meta.get("deep_anatomy")
    if not isinstance(deep, Mapping) or not deep:
        return None

    return html.Div(
        className="kb-anatomy-shell",
        children=[
            html.Div(
                className="kb-anatomy-header",
                children=[
                    dmc.Group(
                        gap=6,
                        align="center",
                        children=[
                            DashIconify(icon="lucide:cpu", width=16),
                            dmc.Text(
                                "Giải phẫu Màn hình Sâu (5 khối độc lập ngôn ngữ)",
                                size="sm",
                                fw=600,
                                c="var(--ink)",
                            ),
                        ],
                    ),
                    dmc.Badge("Deep Screen Anatomy", color="primary", variant="light", size="xs"),
                ],
            ),
            _render_anatomy_layout_block(deep.get("layout_and_components")),
            _render_anatomy_interaction_block(deep.get("interaction_matrix")),
            _render_anatomy_rbac_block(deep.get("api_rbac_audit_contract")),
            _render_anatomy_db_block(deep.get("database_schema")),
            _render_anatomy_state_machine_block(deep.get("state_machine")),
        ],
    )


def render_detail_content_panel(item: dict[str, Any] | None) -> Any:
    if not item:
        return None
    content = str(item.get("content_md") or "").strip()
    if not content:
        return None
    return html.Div(
        className="kb-markdown-card",
        children=[
            dcc.Markdown(content, dangerously_allow_html=False),
        ],
    )


def _infer_doc_role(doc: Mapping[str, Any]) -> str:
    raw_role = str(doc.get("doc_role") or doc.get("doc_kind") or "").strip().upper()
    if raw_role:
        return raw_role
    code = str(doc.get("code") or "").strip().upper()
    cat = str(doc.get("category") or "").strip().upper()
    if code.startswith("DOC_SPEC_"):
        return "SPEC"
    if code == "DOC_RECONHUB_PRD" or code.endswith("_PRD"):
        return "PRD"
    if cat == "DESIGN_SYSTEM" or "DESIGN_SYSTEM" in code:
        return "DESIGN_SYSTEM"
    if cat == "PROMPT_TEMPLATE" or code.startswith("PROMPT_"):
        return "PROMPT"
    return ""


def _compact_screen_context(
    raw_ctx: Mapping[str, Any] | None,
    item: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chuẩn hóa metadata ngữ cảnh màn hình để lưu gọn trong dcc.Store (UI-012)."""
    data = raw_ctx if isinstance(raw_ctx, Mapping) else {}
    project_docs: list[dict[str, Any]] = []
    for doc in data.get("project_docs") or []:
        if not isinstance(doc, Mapping) or doc.get("id") is None:
            continue
        role = _infer_doc_role(doc)
        project_docs.append(
            {
                "id": int(doc["id"]),
                "code": str(doc.get("code") or "").strip(),
                "title": str(doc.get("title") or doc.get("code") or "").strip(),
                "category": str(doc.get("category") or "").strip().upper(),
                "doc_role": role,
                "doc_kind": role,
            }
        )

    related_tasks: list[dict[str, Any]] = []
    for idx, task in enumerate(data.get("related_tasks") or []):
        if not isinstance(task, Mapping):
            continue
        raw_id = task.get("item_id") if task.get("item_id") is not None else task.get("id")
        task_item_id = int(raw_id) if raw_id is not None else None
        code = str(task.get("task_code") or task.get("code") or f"TASK_{idx + 1}").strip()
        title = str(task.get("title") or code).strip()
        raw_files_obj = task.get("task_files") if task.get("task_files") is not None else task.get("files")
        has_inline_files = isinstance(raw_files_obj, Mapping) and bool(
            task.get("files_loaded", True)
        )
        files: dict[str, str] = {}
        if has_inline_files:
            assert isinstance(raw_files_obj, Mapping)
            for fname in TASK_FILE_TABS:
                alt_key = fname.replace(".", "_")
                val = raw_files_obj.get(fname)
                if val is None:
                    val = raw_files_obj.get(alt_key)
                if val is None:
                    val = task.get(alt_key)
                if val is None and fname == "task.md":
                    val = task.get("content_md")
                files[fname] = str(val or "")
        related_tasks.append(
            {
                "key": f"{task_item_id if task_item_id is not None else idx}:{code}",
                "item_id": task_item_id,
                "code": code,
                "title": title,
                "task_dir": str(task.get("task_dir") or task.get("task_slug") or ""),
                "available_files": list(task.get("available_files") or TASK_FILE_TABS),
                "files_loaded": has_inline_files,
                "files": files,
            }
        )

    item_meta = item.get("meta") if isinstance(item, Mapping) else {}
    item_meta_map: Mapping[str, Any] = item_meta if isinstance(item_meta, Mapping) else {}
    is_direct_task = bool(
        item
        and (
            str(item.get("category") or "").upper() == "TASK_ARTIFACT"
            or str(item.get("archetype_code") or "").upper() == "TASK_ARTIFACT"
            or str(item_meta_map.get("artifact_kind") or "").upper() == "TASK_ARTIFACT"
        )
    )
    if not related_tasks and is_direct_task:
        assert item is not None
        item_id_val = int(item["id"]) if item.get("id") is not None else None
        code = str(item.get("code") or "TASK_ARTIFACT").strip()
        meta_files_obj = item_meta_map.get("task_files")
        meta_files: Mapping[str, Any] = meta_files_obj if isinstance(meta_files_obj, Mapping) else {}
        direct_files: dict[str, str] = {}
        for fname in TASK_FILE_TABS:
            alt_key = fname.replace(".", "_")
            val = meta_files.get(fname)
            if val is None:
                val = meta_files.get(alt_key)
            if val is None and fname == "task.md":
                val = item.get("content_md")
            direct_files[fname] = str(val or "")
        related_tasks.append(
            {
                "key": f"{item_id_val if item_id_val is not None else 0}:{code}",
                "item_id": item_id_val,
                "code": code,
                "title": str(item.get("title") or code).strip(),
                "task_dir": str(item_meta_map.get("task_dir") or ""),
                "available_files": list(TASK_FILE_TABS),
                "files_loaded": True,
                "files": direct_files,
            }
        )

    screenshots: list[dict[str, Any]] = []
    for shot in data.get("screenshots") or []:
        if not isinstance(shot, Mapping):
            continue
        url = str(shot.get("url") or "").strip()
        if not url:
            continue
        kind = str(shot.get("kind") or "SCREEN").strip().upper()
        if kind not in SHOT_KIND_LABELS:
            kind = "SCREEN"
        screenshots.append(
            {
                "kind": kind,
                "title": str(shot.get("title") or shot.get("filename") or "Ảnh chụp màn hình").strip(),
                "caption": str(shot.get("caption") or "").strip(),
                "url": url,
                "available": bool(shot.get("available", True)),
            }
        )

    return {
        "item_id": int(item["id"]) if (item and item.get("id") is not None) else None,
        "project_code": str(
            data.get("project_code") or (item.get("project_code") if item else "") or "RECONHUB"
        )
        .strip()
        .upper(),
        "project_docs": project_docs,
        "related_tasks": related_tasks,
        "screenshots": screenshots,
    }


def _fetch_screen_context(
    ctx: Ctx | None,
    item_id: int | None,
    item: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if ctx is None or not item_id:
        return _compact_screen_context({}, item)
    fn = getattr(kb_svc, "get_kb_screen_context", None)
    if callable(fn):
        try:
            res = fn(ctx, int(item_id))
            if getattr(res, "ok", False) and isinstance(getattr(res, "data", None), Mapping):
                return _compact_screen_context(res.data, item)
        except Exception:
            pass
    return _compact_screen_context({}, item)


_CORE_DOC_SHORT_LABELS: dict[str, str] = {
    "PRD": "PRD",
    "DESIGN_SYSTEM": "Design System",
    "PROMPT": "Prompt",
}


def _build_spec_jump_select(spec_options: list[dict[str, str]]) -> dmc.Select:
    return dmc.Select(
        id="kb-project-spec-jump-select",
        data=spec_options,
        value=None,
        placeholder="Mở Spec 00–11...",
        size="xs",
        clearable=True,
        w=210,
        style={} if spec_options else {"display": "none"},
        **{"aria-label": "Mở nhanh tài liệu Spec dự án"},
    )


def render_project_docs_panel(project_docs: Sequence[Mapping[str, Any]] | None) -> Any:
    docs = [d for d in (project_docs or []) if isinstance(d, Mapping) and d.get("id") is not None]
    if not docs:
        return html.Div(
            className="kb-project-jump-bar",
            children=[
                DashIconify(icon="lucide:book-open", width=14),
                dmc.Text("Tài liệu dự án:", size="xs", fw=600, c="var(--ink-soft)"),
                dmc.Text("Chưa có tài liệu dự án liên kết.", size="xs", c="dimmed"),
                _build_spec_jump_select([]),
            ],
        )

    chips: list[Any] = [
        dmc.Group(
            gap=4,
            align="center",
            children=[
                DashIconify(icon="lucide:book-open", width=14),
                dmc.Text("Tài liệu dự án:", size="xs", fw=600, c="var(--ink-soft)"),
            ],
        )
    ]
    spec_options: list[dict[str, str]] = []
    for doc in docs:
        doc_id = int(doc["id"])
        role = _infer_doc_role(doc)
        code = str(doc.get("code") or "").strip()
        full_title = str(doc.get("title") or code or f"Tài liệu {doc_id}").strip()
        if role == "SPEC":
            short_code = code.removeprefix("DOC_SPEC_") if code.upper().startswith("DOC_SPEC_") else code
            spec_label = f"{short_code} — {full_title}" if (short_code and short_code not in full_title) else full_title
            spec_options.append({"value": str(doc_id), "label": spec_label})
            continue
        btn_label = _CORE_DOC_SHORT_LABELS.get(role, full_title)
        chips.append(
            dmc.Button(
                btn_label,
                id={"type": "kb-jump-item", "item_id": doc_id},
                size="compact-xs",
                variant="light",
                color="primary",
                leftSection=DashIconify(icon="lucide:file-text", width=12),
                n_clicks=0,
            )
        )
    chips.append(_build_spec_jump_select(spec_options))
    return html.Div(className="kb-project-jump-bar", children=chips)


def _resolve_task_file_content(task_entry: Mapping[str, Any] | None, file_name: str | None) -> str:
    if not task_entry:
        return "Chưa có dữ liệu hồ sơ task."
    eff_file = str(file_name or "task.md").strip()
    if eff_file not in TASK_FILE_TABS:
        eff_file = "task.md"
    files_obj = task_entry.get("files")
    files: Mapping[str, Any] = files_obj if isinstance(files_obj, Mapping) else {}
    content = str(files.get(eff_file) or "").strip()
    if not content:
        return f"Tệp {eff_file} hiện chưa có nội dung cho task này."
    return content


def _build_task_panel_state(
    screen_ctx: Mapping[str, Any] | None,
    selected_task_key: str | None = None,
    active_file: str | None = "task.md",
    current_item_id: int | None = None,
) -> tuple[list[dict[str, str]], str | None, str, bool]:
    tasks = list((screen_ctx or {}).get("related_tasks") or [])
    options: list[dict[str, str]] = []
    chosen: Mapping[str, Any] | None = None
    for t in tasks:
        if not isinstance(t, Mapping):
            continue
        key = str(t.get("key") or "")
        code = str(t.get("code") or key)
        title = str(t.get("title") or code)
        label = f"{code} — {title}" if title and title != code else code
        options.append({"value": key, "label": label})
        if selected_task_key and key == selected_task_key:
            chosen = t
    if chosen is None and tasks:
        chosen = tasks[0]
    selected_val = str(chosen.get("key")) if chosen else None
    preview_text = _resolve_task_file_content(chosen, active_file)
    target_id = chosen.get("item_id") if chosen else None
    open_disabled = target_id is None or (current_item_id is not None and int(target_id) == int(current_item_id))
    return options, selected_val, preview_text, open_disabled


def _filter_screenshots(
    screenshots: Sequence[Mapping[str, Any]] | None,
    kind_filter: str | None = "ALL",
) -> list[dict[str, Any]]:
    eff_kind = str(kind_filter or "ALL").strip().upper() or "ALL"
    out: list[dict[str, Any]] = []
    for shot in screenshots or []:
        if not isinstance(shot, Mapping) or not shot.get("url"):
            continue
        skind = str(shot.get("kind") or "SCREEN").strip().upper()
        if eff_kind != "ALL" and skind != eff_kind:
            continue
        out.append(dict(shot))
    return out


def render_screenshots_grid(
    screenshots: Sequence[Mapping[str, Any]] | None,
    kind_filter: str | None = "ALL",
) -> Any:
    filtered = _filter_screenshots(screenshots, kind_filter)
    if not filtered:
        msg = (
            "Chưa có ảnh chụp màn hình nào cho mục này."
            if not (screenshots or [])
            else "Không có ảnh chụp nào khớp bộ lọc đang chọn."
        )
        return dmc.Text(msg, size="xs", c="dimmed")

    cards: list[Any] = []
    for idx, shot in enumerate(filtered):
        kind = str(shot.get("kind") or "SCREEN").upper()
        kind_label = SHOT_KIND_LABELS.get(kind, kind)
        badge_color = SHOT_KIND_BADGE_COLORS.get(kind, "info")
        title = str(shot.get("title") or f"Ảnh chụp {idx + 1}")
        is_available = bool(shot.get("available", True))
        thumb_node: Any = (
            html.Img(
                src=str(shot["url"]),
                alt=title,
                className="kb-shot-thumb",
            )
            if is_available
            else html.Div(
                className="kb-shot-fallback",
                children=[
                    DashIconify(icon="lucide:image-off", width=18),
                    html.Span("Ảnh chụp chưa sẵn sàng trên đĩa", className="kb-cell-soft"),
                ],
            )
        )
        cards.append(
            html.Button(
                id={"type": "kb-open-shot", "index": idx},
                type="button",
                className="kb-shot-card",
                n_clicks=0,
                children=[
                    thumb_node,
                    dmc.Badge(kind_label, color=badge_color, variant="light", size="xs"),
                    dmc.Text(title, size="xs", fw=600, c="var(--ink)", lineClamp=1),
                ],
            )
        )
    return cards


def render_revisions_panel(
    revisions: list[dict[str, Any]] | None,
    *,
    current_version: int,
    can_edit: bool,
) -> Any:
    if not revisions:
        return dmc.Text("Chưa có lịch sử phiên bản nào được ghi nhận.", size="xs", c="dimmed")
    rows: list[Any] = []
    for rev in revisions:
        ver = int(rev.get("item_version") or 1)
        created_vn = format_vn_minute_dt(rev.get("created_at"))
        author = str(rev.get("created_by") or "system")
        note = str(rev.get("change_note") or "Cập nhật nội dung")
        is_current = ver == current_version

        right_el: Any = None
        if is_current:
            right_el = dmc.Badge("Hiện tại", color="ok", variant="light", size="xs")
        elif can_edit:
            right_el = dmc.Button(
                "Khôi phục",
                id={"type": "kb-btn-restore-rev", "version": ver},
                variant="light",
                color="primary",
                size="xs",
                leftSection=DashIconify(icon="lucide:history", width=13),
            )

        rows.append(
            html.Div(
                className="kb-rev-row",
                children=[
                    html.Div(
                        className="kb-rev-meta",
                        children=[
                            dmc.Badge(f"v{ver}", color="info", variant="outline", size="xs", className="kb-mono"),
                            dmc.Text(created_vn, size="xs", c="dimmed", className="kb-mono"),
                            dmc.Text(author, size="xs", fw=600, c="var(--ink)"),
                            dmc.Text(note, size="xs", c="var(--ink)"),
                        ],
                    ),
                    right_el,
                ],
            )
        )
    return html.Div(className="kb-revisions-list", children=rows)


def _format_prompt_stats(compiled: dict[str, Any] | None) -> str:
    if not compiled:
        return "0 ký tự"
    chars = format_number(compiled.get("char_count") or 0)
    biz = int(compiled.get("business_pitfall_count") or 0)
    tech = int(compiled.get("tech_pitfall_count") or 0)
    return f"{chars} ký tự · {biz} bẫy nghiệp vụ · {tech} bẫy kỹ thuật"


def _parse_pitfalls_json_input(raw_text: str | None, field_label: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    text = str(raw_text or "").strip()
    if not text:
        return [], None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, f"{field_label} không phải JSON hợp lệ: {exc.msg}."
    if not isinstance(parsed, list):
        return None, f"{field_label} phải là mảng JSON các đối tượng cảnh báo."
    return parsed, None


# ---------------------------------------------------------------------------
# Modals Builders (0 child ID trùng `<modal-id>-body`, `-header`, `-title`)
# ---------------------------------------------------------------------------


def _build_editor_modal(project_options: list[dict[str, str]]) -> dmc.Modal:
    stack_pack_values = [o["value"] for o in KNOWN_STACK_PACKS]
    return dmc.Modal(
        id="kb-editor-modal",
        title="Thêm / Chỉnh sửa Mục Tri thức",
        size="xl",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="kb-ed-content",
            gap="xs",
            children=[
                html.Div(id="kb-ed-feedback"),
                dmc.SimpleGrid(
                    cols=3,
                    spacing="xs",
                    children=[
                        dmc.Select(
                            id="kb-ed-project",
                            label="Dự án nguồn",
                            data=project_options,
                            value="GLOBAL",
                            allowDeselect=False,
                            size="xs",
                        ),
                        dmc.TextInput(
                            id="kb-ed-code",
                            label="Mã mục tri thức",
                            placeholder="Nhập mã định danh chữ hoa",
                            size="xs",
                            className="kb-mono-input",
                        ),
                        dmc.Select(
                            id="kb-ed-category",
                            label="Danh mục",
                            data=CATEGORY_SELECT_OPTIONS,
                            value="ARCHITECTURE",
                            allowDeselect=False,
                            size="xs",
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=3,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="kb-ed-title",
                            label="Tiêu đề",
                            placeholder="Nhập tiêu đề mục tri thức",
                            size="xs",
                        ),
                        dmc.Select(
                            id="kb-ed-tier",
                            label="Tầng tri thức",
                            data=TIER_SELECT_OPTIONS,
                            value="UNIVERSAL",
                            allowDeselect=False,
                            size="xs",
                        ),
                        dmc.Autocomplete(
                            id="kb-ed-stack-pack",
                            label="Mã Stack Pack",
                            placeholder="Chỉ nhập khi chọn tầng Theo Stack",
                            data=stack_pack_values,
                            value="",
                            size="xs",
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="kb-ed-archetype",
                            label="Mẫu kiến trúc (Archetype)",
                            placeholder="Nhập mã mẫu kiến trúc nếu có",
                            size="xs",
                            className="kb-mono-input",
                        ),
                        dmc.TextInput(
                            id="kb-ed-summary",
                            label="Tóm tắt ngắn",
                            placeholder="Mô tả ngắn gọn mục đích của mục tri thức",
                            size="xs",
                        ),
                    ],
                ),
                dmc.Textarea(
                    id="kb-ed-content-md",
                    label="Nội dung chi tiết (Markdown)",
                    placeholder="Nhập tài liệu quy chuẩn hoặc hồ sơ kiến trúc bằng Markdown",
                    minRows=5,
                    autosize=True,
                    maxRows=10,
                    size="xs",
                ),
                dmc.Textarea(
                    id="kb-ed-prompt-md",
                    label="Khuôn Prompt cốt lõi (Markdown)",
                    placeholder="Nhập khuôn đặc tả triển khai dùng cho Trình sinh Prompt Đa-Stack",
                    minRows=4,
                    autosize=True,
                    maxRows=8,
                    size="xs",
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.Textarea(
                            id="kb-ed-biz-pitfalls-json",
                            label="Cảnh báo Lỗi Nghiệp vụ (JSON)",
                            placeholder="Nhập danh sách cảnh báo lỗi nghiệp vụ dạng mảng JSON",
                            minRows=3,
                            autosize=True,
                            maxRows=6,
                            size="xs",
                            className="kb-mono-input",
                        ),
                        dmc.Textarea(
                            id="kb-ed-tech-pitfalls-json",
                            label="Cảnh báo Lỗi Kỹ thuật và UI/UX (JSON)",
                            placeholder="Nhập danh sách cảnh báo kỹ thuật dạng mảng JSON",
                            minRows=3,
                            autosize=True,
                            maxRows=6,
                            size="xs",
                            className="kb-mono-input",
                        ),
                    ],
                ),
                dmc.TextInput(
                    id="kb-ed-change-note",
                    label="Ghi chú thay đổi phiên bản",
                    placeholder="Ghi ngắn lý do tạo mới hoặc cập nhật phiên bản",
                    size="xs",
                ),
                dmc.Group(
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                    children=[
                        dmc.Button("Hủy", id="kb-ed-cancel", variant="subtle", color="gray", size="xs"),
                        button_primary("Lưu mục", id="kb-ed-save", icon="lucide:save", size="xs"),
                    ],
                ),
            ],
        ),
    )


def _build_promote_modal() -> dmc.Modal:
    stack_pack_values = [o["value"] for o in KNOWN_STACK_PACKS]
    return dmc.Modal(
        id="kb-promote-modal",
        title="Thăng hạng tầng tri thức",
        size="md",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="kb-prom-content",
            gap="xs",
            children=[
                html.Div(id="kb-prom-feedback"),
                html.Div(id="kb-prom-info"),
                dmc.Select(
                    id="kb-prom-target-tier",
                    label="Tầng đích",
                    data=[
                        {"value": "UNIVERSAL", "label": KB_SCOPE_TIER_LABELS["UNIVERSAL"]},
                        {"value": "STACK_PACK", "label": KB_SCOPE_TIER_LABELS["STACK_PACK"]},
                    ],
                    value="UNIVERSAL",
                    allowDeselect=False,
                    size="xs",
                ),
                dmc.Autocomplete(
                    id="kb-prom-stack-pack",
                    label="Mã gói công nghệ (Stack Pack)",
                    placeholder="Bắt buộc khi thăng hạng lên tầng Theo Stack",
                    data=stack_pack_values,
                    value="",
                    size="xs",
                ),
                dmc.TextInput(
                    id="kb-prom-note",
                    label="Ghi chú thăng hạng",
                    placeholder="Nêu lý do chuẩn hóa thành tri thức dùng chung",
                    size="xs",
                ),
                dmc.Group(
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                    children=[
                        dmc.Button("Hủy", id="kb-prom-cancel", variant="subtle", color="gray", size="xs"),
                        dmc.Button(
                            "Xác nhận thăng hạng",
                            id="kb-prom-confirm",
                            color="teal",
                            variant="filled",
                            size="xs",
                            leftSection=DashIconify(icon="lucide:arrow-up-circle", width=14),
                        ),
                    ],
                ),
            ],
        ),
    )


def _build_delete_modal() -> dmc.Modal:
    return dmc.Modal(
        id="kb-delete-modal",
        title="Xác nhận xóa mục tri thức",
        size="sm",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="kb-del-content",
            gap="sm",
            children=[
                html.Div(
                    id="kb-del-summary",
                    children=dmc.Text(
                        "Thao tác này sẽ xóa mục tri thức cùng toàn bộ lịch sử phiên bản liên quan.",
                        size="sm",
                    ),
                ),
                dmc.Group(
                    justify="flex-end",
                    gap="xs",
                    children=[
                        dmc.Button("Hủy", id="kb-del-cancel", variant="subtle", color="gray", size="xs"),
                        button_danger("Xác nhận xóa", id="kb-del-confirm", size="xs"),
                    ],
                ),
            ],
        ),
    )


def _build_import_modal() -> dmc.Modal:
    return dmc.Modal(
        id="kb-import-modal",
        title="Nhập gói tri thức kb-bundle.json",
        size="lg",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="kb-imp-content",
            gap="xs",
            children=[
                html.Div(id="kb-import-feedback"),
                dcc.Upload(
                    id="kb-import-upload",
                    accept=".json,application/json",
                    multiple=False,
                    max_size=MAX_IMPORT_UPLOAD_BYTES,
                    children=html.Div(
                        className="kb-upload-dropzone",
                        children=[
                            dmc.Group(
                                justify="center",
                                gap=6,
                                children=[
                                    DashIconify(icon="lucide:file-up", width=16),
                                    dmc.Text(
                                        "Kéo thả hoặc bấm để chọn tệp kb-bundle.json từ dự án khác (tối đa 10 MB)",
                                        size="xs",
                                        fw=600,
                                    ),
                                ],
                            ),
                        ],
                    ),
                ),
                html.Div(id="kb-import-file-status"),
                dmc.Textarea(
                    id="kb-import-json-text",
                    label="Nội dung gói JSON (có thể dán trực tiếp)",
                    placeholder="Chọn tệp hoặc dán nội dung JSON gói trao đổi tri thức tại đây",
                    minRows=8,
                    maxRows=12,
                    autosize=False,
                    size="xs",
                    className="kb-mono-input",
                ),
                dmc.Group(
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                    children=[
                        dmc.Button("Hủy", id="kb-import-cancel", variant="subtle", color="gray", size="xs"),
                        button_primary(
                            "Nhập và hợp nhất",
                            id="kb-import-confirm",
                            icon="lucide:upload",
                            size="xs",
                        ),
                    ],
                ),
            ],
        ),
    )


def _build_export_modal(stack_options: list[dict[str, str]]) -> dmc.Modal:
    default_href = build_starter_kit_download_url(
        export_mode="NEW_PROJECT",
        project_name="NewProject",
        project_code="NEW_PROJECT",
        target_stack="python-dash-mantine",
        db_dialect="PostgreSQL",
        tiers=["UNIVERSAL", "STACK_PACK"],
        stack_packs=["python-dash-mantine", "sqlalchemy-sqlite-oracle"],
        ai_targets=list(KB_AI_TARGETS),
        include_blueprints=True,
        include_explorer=True,
    )
    default_bundle_href = build_bundle_download_url(
        export_mode="NEW_PROJECT",
        project_code="NEW_PROJECT",
        target_stack="python-dash-mantine",
        tiers=["UNIVERSAL", "STACK_PACK"],
        stack_packs=["python-dash-mantine", "sqlalchemy-sqlite-oracle"],
        include_blueprints=True,
        include_task_artifacts=False,
    )
    return dmc.Modal(
        id="kb-export-modal",
        title="Đóng gói Tri thức & Blueprint Đa-AI (.zip)",
        size="lg",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="kb-exp-content",
            gap="xs",
            children=[
                dmc.SegmentedControl(
                    id="kb-exp-mode",
                    fullWidth=True,
                    size="xs",
                    value="NEW_PROJECT",
                    data=EXPORT_MODE_SEGMENT_OPTIONS,
                ),
                html.Div(
                    id="kb-exp-mode-banner",
                    children=render_export_mode_banner("NEW_PROJECT"),
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="kb-exp-project-name",
                            label="Tên dự án mới",
                            value="NewProject",
                            size="xs",
                            debounce=250,
                        ),
                        dmc.TextInput(
                            id="kb-exp-project-code",
                            label="Mã dự án",
                            value="NEW_PROJECT",
                            size="xs",
                            debounce=250,
                            className="kb-mono-input",
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.Select(
                            id="kb-exp-target-stack",
                            label="Tech Stack đích",
                            data=stack_options,
                            value="python-dash-mantine",
                            allowDeselect=False,
                            size="xs",
                        ),
                        dmc.TextInput(
                            id="kb-exp-db-dialect",
                            label="Hệ quản trị CSDL",
                            value="PostgreSQL",
                            size="xs",
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.MultiSelect(
                            id="kb-exp-tiers",
                            label="Các tầng tri thức đóng gói",
                            data=TIER_SELECT_OPTIONS,
                            value=["UNIVERSAL", "STACK_PACK"],
                            size="xs",
                        ),
                        dmc.MultiSelect(
                            id="kb-exp-stack-packs",
                            label="Gói công nghệ đi kèm",
                            data=KNOWN_STACK_PACKS,
                            value=["python-dash-mantine", "sqlalchemy-sqlite-oracle"],
                            size="xs",
                        ),
                    ],
                ),
                dmc.MultiSelect(
                    id="kb-exp-ai-targets",
                    label="Hệ sinh thái AI đích",
                    data=AI_TARGET_MULTI_OPTIONS,
                    value=list(KB_AI_TARGETS),
                    size="xs",
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        _inline_switch(
                            dmc.Switch(
                                id="kb-exp-inc-blueprints",
                                label="Đính kèm Hồ sơ Màn hình tham chiếu",
                                checked=True,
                                size="xs",
                            )
                        ),
                        _inline_switch(
                            dmc.Switch(
                                id="kb-exp-inc-explorer",
                                label="Đính kèm trang tra cứu kb-explorer.html",
                                checked=True,
                                size="xs",
                            )
                        ),
                        _inline_switch(
                            dmc.Switch(
                                id="kb-exp-inc-tasks",
                                label="Kèm Hồ sơ Task (task/plan/decisions/checklist)",
                                checked=True,
                                disabled=True,
                                size="xs",
                            )
                        ),
                        _inline_switch(
                            dmc.Switch(
                                id="kb-exp-inc-screenshots",
                                label="Kèm Ảnh chụp Screenshot",
                                checked=True,
                                disabled=True,
                                size="xs",
                            )
                        ),
                    ],
                ),
                dmc.Text(
                    id="kb-exp-summary",
                    size="xs",
                    c="dimmed",
                    children="Gói xuất gồm đủ 5 chuẩn AI, khung tài liệu khởi tạo, kb-bundle.json và kb-explorer.html.",
                ),
                dmc.Group(
                    justify="space-between",
                    align="center",
                    mt="xs",
                    children=[
                        html.A(
                            id="kb-exp-bundle-link",
                            href=default_bundle_href,
                            target="_blank",
                            className="kb-download-anchor",
                            children=dmc.Button(
                                "Tải kb-bundle.json",
                                variant="default",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:file-json", width=14),
                            ),
                        ),
                        dmc.Group(
                            gap="xs",
                            children=[
                                dmc.Button("Đóng", id="kb-exp-close", variant="subtle", color="gray", size="xs"),
                                html.A(
                                    id="kb-exp-download-link",
                                    href=default_href,
                                    target="_blank",
                                    className="kb-download-anchor",
                                    children=dmc.Button(
                                        "Tải gói Starter Kit (.zip)",
                                        id="kb-exp-download-btn",
                                        variant="filled",
                                        color="primary",
                                        size="xs",
                                        leftSection=DashIconify(icon="lucide:download", width=14),
                                    ),
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    )


# ---------------------------------------------------------------------------
# Page Layout
# ---------------------------------------------------------------------------


def layout(**_: Any) -> Any:
    """Layout chính của màn hình Kho tri thức AI & Màn hình (/ai-playbook)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ds-gate-wrap",
            children=[
                dcc.Location(id="kb-gate-redirect", href=gate),
                alert_box(
                    "Bạn không có quyền truy cập trang Kho tri thức AI và Màn hình.",
                    tone="crit",
                ),
            ],
        )

    assert ctx is not None
    can_edit = _can_edit_kb(ctx)

    overview_res = list_kb_overview(ctx)
    if overview_res.ok and isinstance(overview_res.data, dict):
        ov_data = overview_res.data
        projects = list(ov_data.get("projects") or [])
        items = list(ov_data.get("items") or [])
        stats = dict(ov_data.get("stats") or {})
        drift = dict(ov_data.get("drift") or {})
        stack_profiles = list(ov_data.get("stack_profiles") or [])
        can_edit = bool(ov_data.get("can_edit", can_edit))
        overview_err: str | None = None
    else:
        projects = []
        items = []
        stats = {}
        drift = {}
        stack_profiles = []
        overview_err = _clean_msg(overview_res.message or "Không thể tải danh sách kho tri thức.")

    grid_rows = build_master_grid_rows(items)
    initial_selected_id: int | None = int(grid_rows[0]["id"]) if grid_rows else None
    project_filter_opts = build_project_filter_options(projects)
    project_select_opts = build_project_select_options(projects)
    stack_options = build_stack_profile_options(stack_profiles)

    initial_item: dict[str, Any] | None = None
    initial_revisions: list[dict[str, Any]] = []
    initial_prompt_text = ""
    initial_prompt_stats = "0 ký tự"
    initial_ai_path = ""
    initial_ai_code = ""

    if initial_selected_id is not None:
        det_res = get_kb_item_detail(ctx, initial_selected_id)
        if det_res.ok and isinstance(det_res.data, dict):
            initial_item = dict(det_res.data.get("item") or {})
            initial_revisions = list(det_res.data.get("revisions") or [])

            prompt_res = compile_kb_item_prompt(
                ctx,
                KbPromptCompileRequestDTO(
                    item_id=initial_selected_id,
                    target_stack="python-dash-mantine",
                    variables={
                        "project_name": "NewProject",
                        "entity_name": "Entity",
                        "db_dialect": "PostgreSQL",
                    },
                    include_business_pitfalls=True,
                    include_tech_pitfalls=True,
                ),
            )
            if prompt_res.ok and isinstance(prompt_res.data, dict):
                initial_prompt_text = str(prompt_res.data.get("prompt_md") or "")
                initial_prompt_stats = _format_prompt_stats(prompt_res.data)

            ai_res = preview_kb_item_ai_format(
                ctx,
                initial_selected_id,
                "antigravity",
                project_name="NewProject",
                target_stack="python-dash-mantine",
            )
            if ai_res.ok and isinstance(ai_res.data, dict):
                initial_ai_path = str(ai_res.data.get("file_path") or "")
                initial_ai_code = str(ai_res.data.get("content") or "")

    drift_text, drift_style = _render_drift_chip_props(drift)
    admin_style: dict[str, str] = {} if can_edit else {"display": "none"}
    show_promote = bool(
        can_edit
        and initial_item is not None
        and str(initial_item.get("scope_tier") or "").upper() != "UNIVERSAL"
    )
    promote_style: dict[str, str] = {} if show_promote else {"display": "none"}
    has_item = initial_item is not None
    initial_screen_ctx = _fetch_screen_context(ctx, initial_selected_id, initial_item)
    (
        initial_task_opts,
        initial_task_val,
        initial_task_preview,
        initial_task_open_disabled,
    ) = _build_task_panel_state(
        initial_screen_ctx,
        current_item_id=initial_selected_id,
    )
    initial_has_docs = bool(initial_screen_ctx.get("project_docs"))
    initial_show_shots = bool(
        (initial_item and str(initial_item.get("category") or "").upper() == "SCREEN_BLUEPRINT")
        or initial_screen_ctx.get("screenshots")
    )

    return html.Div(
        className="kb-page-root",
        children=[
            # Stores & Toast slot
            dcc.Store(id="kb-items-store", data=grid_rows),
            dcc.Store(id="kb-projects-store", data=projects),
            dcc.Store(id="kb-selected-item-id", data=initial_selected_id),
            dcc.Store(id="kb-active-item-store", data=initial_item),
            dcc.Store(id="kb-screen-context-store", data=initial_screen_ctx),
            dcc.Store(id="kb-lightbox-index", data=0),
            dcc.Store(id="kb-refresh-seq", data=0),
            dcc.Store(id="kb-editor-state", data=None),
            dmc.NotificationContainer(id="kb-toast-slot", position="top-right", zIndex=9999),
            html.Div(id="kb-js-sink-grid", style={"display": "none"}),
            html.Div(id="kb-js-sink-copy", style={"display": "none"}),
            # Row 1: Single-row Filter & Action Toolbar
            html.Div(
                className="kb-toolbar",
                children=[
                    html.Div(
                        className="kb-toolbar-group",
                        children=[
                            dmc.SegmentedControl(
                                id="kb-view-mode",
                                data=VIEW_MODE_OPTIONS,
                                value="ALL",
                                size="xs",
                            ),
                            dmc.Badge(
                                drift_text,
                                id="kb-drift-badge",
                                color="warn",
                                variant="light",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:alert-triangle", width=12),
                                style=drift_style,
                            ),
                            dmc.TextInput(
                                id="kb-search",
                                placeholder="Tìm mã, tiêu đề, tuyến, bảng...",
                                leftSection=DashIconify(icon="lucide:search", width=14),
                                size="xs",
                                w=120,
                                debounce=250,
                                **{"aria-label": "Tìm kiếm mục tri thức"},
                            ),
                            dmc.Select(
                                id="kb-filter-tier",
                                data=TIER_FILTER_OPTIONS,
                                value="ALL",
                                allowDeselect=False,
                                size="xs",
                                w=96,
                                **{"aria-label": "Lọc theo tầng tri thức"},
                            ),
                            dmc.Select(
                                id="kb-filter-category",
                                data=CATEGORY_FILTER_OPTIONS,
                                value="ALL",
                                allowDeselect=False,
                                size="xs",
                                w=108,
                                **{"aria-label": "Lọc theo danh mục"},
                            ),
                            dmc.Select(
                                id="kb-filter-project",
                                data=project_filter_opts,
                                value="ALL",
                                allowDeselect=False,
                                size="xs",
                                w=86,
                                **{"aria-label": "Lọc theo dự án"},
                            ),
                            dmc.Tooltip(
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:filter-x", width=14),
                                    id="kb-btn-clear-filter",
                                    variant="subtle",
                                    color="gray",
                                    size="sm",
                                    n_clicks=0,
                                    **{"aria-label": "Xóa bộ lọc"},
                                ),
                                label="Xóa bộ lọc",
                                withArrow=True,
                                openDelay=250,
                            ),
                        ],
                    ),
                    html.Div(
                        className="kb-toolbar-actions",
                        children=[
                            dmc.Button(
                                "Đồng bộ Repo",
                                id="kb-btn-sync-repo",
                                variant="default",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:refresh-cw", width=14),
                                disabled=not can_edit,
                                style=admin_style,
                            ),
                            dmc.Button(
                                "Nhập gói dự án",
                                id="kb-btn-open-import",
                                variant="default",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:upload", width=14),
                                disabled=not can_edit,
                                style=admin_style,
                            ),
                            _toolbar_sep(visible=can_edit),
                            dmc.Button(
                                "Thêm mục",
                                id="kb-btn-new-item",
                                variant="light",
                                color="primary",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:plus", width=14),
                                disabled=not can_edit,
                                style=admin_style,
                            ),
                            _toolbar_sep(visible=can_edit),
                            dmc.Button(
                                "Đóng gói cho Dự án mới",
                                id="kb-btn-open-export",
                                variant="filled",
                                color="primary",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:package-plus", width=14),
                            ),
                        ],
                    ),
                ],
            ),
            # Row 2: Master-Detail Split Workspace
            html.Div(
                className="kb-workspace",
                children=[
                    # Left Master Pane (~42%)
                    html.Div(
                        className="kb-master-pane",
                        children=[
                            html.Div(
                                className="kb-pane-header",
                                children=[
                                    dmc.Group(
                                        gap=6,
                                        align="center",
                                        children=[
                                            DashIconify(icon="lucide:book-open-check", width=15),
                                            dmc.Text("Kho tri thức", size="xs", fw=600, c="var(--ink)"),
                                            dmc.Badge(
                                                f"{len(grid_rows)} mục",
                                                id="kb-master-count",
                                                color="primary",
                                                variant="light",
                                                size="xs",
                                            ),
                                        ],
                                    ),
                                    dmc.Group(
                                        gap=6,
                                        align="center",
                                        children=[
                                            dmc.Group(
                                                id="kb-master-stats",
                                                gap=4,
                                                children=_render_master_stats_chips(stats),
                                            ),
                                            dmc.Tooltip(
                                                dmc.Switch(
                                                    id="kb-sync-write-md",
                                                    label="Xuất MD",
                                                    checked=False,
                                                    size="xs",
                                                    disabled=not can_edit,
                                                    style=admin_style,
                                                ),
                                                label="Xuất cây Markdown ra docs/ai-playbook/ khi bấm Đồng bộ Repo",
                                                withArrow=True,
                                                openDelay=250,
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            # Trạng thái lỗi (giữ dữ liệu cũ + Thử lại, mount tĩnh tuân thủ CAND-UI-005)
                            html.Div(
                                id="kb-master-error-bar",
                                className="kb-master-error-bar",
                                style={} if overview_err else {"display": "none"},
                                children=dmc.Group(
                                    justify="space-between",
                                    align="center",
                                    gap="xs",
                                    children=[
                                        dmc.Group(
                                            gap=6,
                                            align="center",
                                            children=[
                                                DashIconify(icon="lucide:alert-circle", width=15),
                                                dmc.Text(
                                                    overview_err or "",
                                                    id="kb-master-error-text",
                                                    size="xs",
                                                    c="crit",
                                                ),
                                            ],
                                        ),
                                        dmc.Button(
                                            "Thử lại",
                                            id="kb-btn-retry",
                                            variant="light",
                                            color="red",
                                            size="xs",
                                            leftSection=DashIconify(icon="lucide:refresh-cw", width=13),
                                        ),
                                    ],
                                ),
                            ),
                            html.Div(
                                id="kb-master-empty",
                                className="kb-master-empty",
                                style={"display": "none"} if grid_rows else {},
                                children=empty_state(
                                    title="Không có mục tri thức phù hợp",
                                    description="Thay đổi bộ lọc tìm kiếm hoặc chọn phân khu khác để xem toàn bộ kho tri thức.",
                                    icon="lucide:search-x",
                                ),
                            ),
                            html.Div(
                                id="kb-master-grid-wrap",
                                className="kb-master-grid-wrap",
                                style={} if grid_rows else {"display": "none"},
                                children=html.Div(
                                    id="kb-master-grid",
                                    className="kb-tabulator-host",
                                ),
                            ),
                        ],
                    ),
                    # Right Detail Pane (~58%)
                    html.Div(
                        className="kb-detail-pane",
                        children=[
                            html.Div(
                                className="kb-detail-header",
                                children=[
                                    html.Div(
                                        id="kb-detail-header-info",
                                        children=render_detail_header_info(initial_item),
                                    ),
                                    html.Div(
                                        className="kb-detail-header-actions",
                                        style=admin_style,
                                        children=[
                                            dmc.Button(
                                                "Chỉnh sửa",
                                                id="kb-btn-edit-item",
                                                variant="default",
                                                size="xs",
                                                leftSection=DashIconify(icon="lucide:pencil", width=13),
                                                disabled=(not can_edit) or (not has_item),
                                            ),
                                            _toolbar_sep(visible=show_promote, comp_id="kb-btn-open-promote-sep"),
                                            dmc.Button(
                                                "Thăng hạng",
                                                id="kb-btn-open-promote",
                                                variant="light",
                                                color="teal",
                                                size="xs",
                                                leftSection=DashIconify(icon="lucide:arrow-up-circle", width=13),
                                                disabled=(not can_edit) or (not has_item),
                                                style=promote_style,
                                            ),
                                            _toolbar_sep(visible=can_edit),
                                            dmc.Button(
                                                "Xóa",
                                                id="kb-btn-open-delete",
                                                variant="subtle",
                                                color="red",
                                                size="xs",
                                                leftSection=DashIconify(icon="lucide:trash-2", width=13),
                                                disabled=(not can_edit) or (not has_item),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                id="kb-detail-error-bar",
                                className="kb-master-error-bar",
                                style={"display": "none"},
                                children=dmc.Group(
                                    gap=6,
                                    align="center",
                                    children=[
                                        DashIconify(icon="lucide:alert-circle", width=15),
                                        dmc.Text(
                                            "",
                                            id="kb-detail-error-text",
                                            size="xs",
                                            c="crit",
                                        ),
                                    ],
                                ),
                            ),
                            html.Div(
                                id="kb-detail-empty",
                                className="kb-detail-empty",
                                style={"display": "none"} if has_item else {},
                                children=empty_state(
                                    title="Chọn một mục tri thức ở danh sách bên trái",
                                    description="Xem hồ sơ kiến trúc, cảnh báo lỗi nghiệp vụ và biên dịch Prompt Đa-Stack cho dự án mới.",
                                    icon="lucide:file-code-2",
                                ),
                            ),
                            html.Div(
                                id="kb-detail-tabs-shell",
                                className="kb-detail-tabs-shell",
                                style={} if has_item else {"display": "none"},
                                children=dmc.Tabs(
                                    id="kb-detail-tabs",
                                    value="overview",
                                    className="kb-tabs-root",
                                    children=[
                                        dmc.TabsList(
                                            px="sm",
                                            children=[
                                                dmc.TabsTab(
                                                    "Tổng quan & Cảnh báo lỗi",
                                                    value="overview",
                                                    leftSection=DashIconify(icon="lucide:shield-alert", width=14),
                                                ),
                                                dmc.TabsTab(
                                                    "Trình sinh Prompt Đa-Stack",
                                                    value="prompt",
                                                    leftSection=DashIconify(icon="lucide:sparkles", width=14),
                                                ),
                                                dmc.TabsTab(
                                                    "Xem trước Chuẩn Đa-AI & Lịch sử",
                                                    value="cross_ai",
                                                    leftSection=DashIconify(icon="lucide:layers", width=14),
                                                ),
                                            ],
                                        ),
                                        # Tab 1: Tổng quan & Cảnh báo lỗi
                                        dmc.TabsPanel(
                                            value="overview",
                                            className="kb-tab-panel",
                                            children=html.Div(
                                                className="kb-tab-scroll",
                                                children=[
                                                    html.Div(
                                                        id="kb-detail-meta-panel",
                                                        children=render_detail_meta_panel(initial_item),
                                                    ),
                                                    html.Div(
                                                        id="kb-project-docs-panel",
                                                        style={} if initial_has_docs else {"display": "none"},
                                                        children=render_project_docs_panel(
                                                            initial_screen_ctx.get("project_docs")
                                                        ),
                                                    ),
                                                    html.Div(
                                                        id="kb-task-artifacts-panel",
                                                        className="kb-task-artifacts-box",
                                                        style={} if initial_task_opts else {"display": "none"},
                                                        children=[
                                                            dmc.Group(
                                                                justify="space-between",
                                                                align="center",
                                                                wrap="wrap",
                                                                gap="xs",
                                                                children=[
                                                                    dmc.Group(
                                                                        gap=6,
                                                                        align="center",
                                                                        children=[
                                                                            DashIconify(
                                                                                icon="lucide:folder-kanban",
                                                                                width=15,
                                                                            ),
                                                                            dmc.Text(
                                                                                "Hồ sơ Task liên quan",
                                                                                size="sm",
                                                                                fw=600,
                                                                                c="var(--ink)",
                                                                            ),
                                                                        ],
                                                                    ),
                                                                    dmc.Group(
                                                                        gap="xs",
                                                                        align="center",
                                                                        children=[
                                                                            dmc.Select(
                                                                                id="kb-task-select",
                                                                                data=initial_task_opts,
                                                                                value=initial_task_val,
                                                                                allowDeselect=False,
                                                                                size="xs",
                                                                                w=280,
                                                                                **{
                                                                                    "aria-label": "Chọn task liên quan"
                                                                                },
                                                                            ),
                                                                            dmc.Button(
                                                                                "Mở mục Task đầy đủ",
                                                                                id="kb-btn-open-full-task",
                                                                                variant="light",
                                                                                size="xs",
                                                                                leftSection=DashIconify(
                                                                                    icon="lucide:external-link",
                                                                                    width=13,
                                                                                ),
                                                                                disabled=initial_task_open_disabled,
                                                                            ),
                                                                        ],
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Tabs(
                                                                id="kb-task-file-tabs",
                                                                value="task.md",
                                                                children=dmc.TabsList(
                                                                    children=[
                                                                        dmc.TabsTab("task.md", value="task.md"),
                                                                        dmc.TabsTab("plan.md", value="plan.md"),
                                                                        dmc.TabsTab(
                                                                            "decisions.md", value="decisions.md"
                                                                        ),
                                                                        dmc.TabsTab(
                                                                            "checklist.md", value="checklist.md"
                                                                        ),
                                                                    ]
                                                                ),
                                                            ),
                                                            html.Pre(
                                                                id="kb-task-file-preview",
                                                                className="kb-code-preview kb-code-preview-sm",
                                                                children=initial_task_preview,
                                                            ),
                                                        ],
                                                    ),
                                                    html.Div(
                                                        id="kb-screenshots-panel",
                                                        className="kb-task-artifacts-box",
                                                        style={} if initial_show_shots else {"display": "none"},
                                                        children=[
                                                            dmc.Group(
                                                                justify="space-between",
                                                                align="center",
                                                                wrap="wrap",
                                                                gap="xs",
                                                                children=[
                                                                    dmc.Group(
                                                                        gap=6,
                                                                        align="center",
                                                                        children=[
                                                                            DashIconify(
                                                                                icon="lucide:images",
                                                                                width=15,
                                                                            ),
                                                                            dmc.Text(
                                                                                "Thư viện Screenshot",
                                                                                size="sm",
                                                                                fw=600,
                                                                                c="var(--ink)",
                                                                            ),
                                                                        ],
                                                                    ),
                                                                    dmc.SegmentedControl(
                                                                        id="kb-shot-kind-filter",
                                                                        data=SHOT_KIND_FILTER_OPTIONS,
                                                                        value="ALL",
                                                                        size="xs",
                                                                    ),
                                                                ],
                                                            ),
                                                            html.Div(
                                                                id="kb-shot-grid",
                                                                className="kb-shot-grid",
                                                                children=render_screenshots_grid(
                                                                    initial_screen_ctx.get("screenshots"),
                                                                    "ALL",
                                                                ),
                                                            ),
                                                        ],
                                                    ),
                                                    html.Div(
                                                        id="kb-detail-anatomy-panel",
                                                        children=render_detail_deep_anatomy_panel(initial_item),
                                                    ),
                                                    html.Div(
                                                        id="kb-detail-pitfalls-panel",
                                                        children=render_detail_pitfalls_panel(initial_item),
                                                    ),
                                                    html.Div(
                                                        id="kb-detail-content-panel",
                                                        children=render_detail_content_panel(initial_item),
                                                    ),
                                                ],
                                            ),
                                        ),
                                        # Tab 2: Trình sinh Prompt Đa-Stack
                                        dmc.TabsPanel(
                                            value="prompt",
                                            className="kb-tab-panel",
                                            children=html.Div(
                                                className="kb-tab-flex",
                                                children=[
                                                    html.Div(
                                                        className="kb-prompt-controls",
                                                        children=[
                                                            dmc.SimpleGrid(
                                                                cols=4,
                                                                spacing="xs",
                                                                children=[
                                                                    dmc.Select(
                                                                        id="kb-prompt-stack",
                                                                        label="Tech Stack đích",
                                                                        data=stack_options,
                                                                        value="python-dash-mantine",
                                                                        allowDeselect=False,
                                                                        size="xs",
                                                                    ),
                                                                    dmc.TextInput(
                                                                        id="kb-prompt-var-project",
                                                                        label="Tên dự án",
                                                                        value="NewProject",
                                                                        size="xs",
                                                                        debounce=250,
                                                                    ),
                                                                    dmc.TextInput(
                                                                        id="kb-prompt-var-entity",
                                                                        label="Đối tượng nghiệp vụ",
                                                                        value="Entity",
                                                                        size="xs",
                                                                        debounce=250,
                                                                    ),
                                                                    dmc.TextInput(
                                                                        id="kb-prompt-var-db",
                                                                        label="Hệ quản trị CSDL",
                                                                        value="PostgreSQL",
                                                                        size="xs",
                                                                        debounce=250,
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Group(
                                                                gap="md",
                                                                align="center",
                                                                children=[
                                                                    _inline_switch(
                                                                        dmc.Switch(
                                                                            id="kb-prompt-inc-biz",
                                                                            label="Kèm bẫy nghiệp vụ",
                                                                            checked=True,
                                                                            size="xs",
                                                                        )
                                                                    ),
                                                                    _inline_switch(
                                                                        dmc.Switch(
                                                                            id="kb-prompt-inc-tech",
                                                                            label="Kèm bẫy kỹ thuật",
                                                                            checked=True,
                                                                            size="xs",
                                                                        )
                                                                    ),
                                                                ],
                                                            ),
                                                        ],
                                                    ),
                                                    html.Div(
                                                        className="kb-preview-bar",
                                                        children=[
                                                            dmc.Group(
                                                                gap="xs",
                                                                align="center",
                                                                children=[
                                                                    dmc.Button(
                                                                        "Sao chép Prompt",
                                                                        id="kb-btn-copy-prompt",
                                                                        variant="light",
                                                                        color="primary",
                                                                        size="xs",
                                                                        leftSection=DashIconify(icon="lucide:copy", width=14),
                                                                    ),
                                                                    html.Span(
                                                                        id="kb-copy-prompt-status",
                                                                        className="kb-copy-feedback",
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Text(
                                                                initial_prompt_stats,
                                                                id="kb-prompt-stats",
                                                                size="xs",
                                                                c="dimmed",
                                                                className="kb-mono",
                                                            ),
                                                        ],
                                                    ),
                                                    html.Pre(
                                                        initial_prompt_text,
                                                        id="kb-prompt-output",
                                                        className="kb-code-preview",
                                                    ),
                                                ],
                                            ),
                                        ),
                                        # Tab 3: Xem trước Chuẩn Đa-AI & Lịch sử
                                        dmc.TabsPanel(
                                            value="cross_ai",
                                            className="kb-tab-panel",
                                            children=html.Div(
                                                className="kb-tab-scroll",
                                                children=[
                                                    dmc.SegmentedControl(
                                                        id="kb-ai-preview-target",
                                                        data=AI_TARGET_SEGMENT_OPTIONS,
                                                        value="antigravity",
                                                        size="xs",
                                                        fullWidth=True,
                                                    ),
                                                    html.Div(
                                                        className="kb-preview-bar",
                                                        children=[
                                                            html.Span(
                                                                initial_ai_path,
                                                                id="kb-ai-preview-path",
                                                                className="kb-chip-mono",
                                                            ),
                                                            dmc.Group(
                                                                gap="xs",
                                                                align="center",
                                                                children=[
                                                                    html.Span(
                                                                        id="kb-copy-ai-status",
                                                                        className="kb-copy-feedback",
                                                                    ),
                                                                    dmc.Button(
                                                                        "Sao chép nội dung",
                                                                        id="kb-btn-copy-ai-preview",
                                                                        variant="light",
                                                                        color="primary",
                                                                        size="xs",
                                                                        leftSection=DashIconify(icon="lucide:copy", width=14),
                                                                    ),
                                                                ],
                                                            ),
                                                        ],
                                                    ),
                                                    html.Pre(
                                                        initial_ai_code,
                                                        id="kb-ai-preview-code",
                                                        className="kb-code-preview kb-code-preview-sm",
                                                    ),
                                                    dmc.Group(
                                                        gap=6,
                                                        align="center",
                                                        children=[
                                                            DashIconify(icon="lucide:history", width=15),
                                                            dmc.Text(
                                                                "Lịch sử phiên bản",
                                                                size="sm",
                                                                fw=600,
                                                                c="var(--ink)",
                                                            ),
                                                        ],
                                                    ),
                                                    html.Div(
                                                        id="kb-revisions-panel",
                                                        children=render_revisions_panel(
                                                            initial_revisions,
                                                            current_version=int(
                                                                (initial_item or {}).get("item_version") or 1
                                                            ),
                                                            can_edit=can_edit,
                                                        ),
                                                    ),
                                                ],
                                            ),
                                        ),
                                    ],
                                ),
                            ),
                        ],
                    ),
                ],
            ),
            # 5 Modals
            _build_editor_modal(project_select_opts),
            _build_promote_modal(),
            _build_delete_modal(),
            _build_import_modal(),
            _build_export_modal(stack_options),
            _build_shot_lightbox_modal(),
        ],
    )


def _build_shot_lightbox_modal() -> dmc.Modal:
    return dmc.Modal(
        id="kb-shot-lightbox-modal",
        title=dmc.Group(
            gap="xs",
            align="center",
            children=[
                DashIconify(icon="lucide:image", width=16),
                dmc.Text("Xem ảnh chụp màn hình", id="kb-shot-lightbox-title", size="sm", fw=600),
            ],
        ),
        size="xl",
        centered=True,
        opened=False,
        children=dmc.Stack(
            gap="xs",
            children=[
                html.Img(
                    id="kb-shot-lightbox-img",
                    src="",
                    alt="Ảnh chụp màn hình phóng to",
                    className="kb-lightbox-img",
                ),
                dmc.Text("", id="kb-shot-lightbox-caption", size="xs", c="dimmed"),
                dmc.Group(
                    justify="space-between",
                    align="center",
                    children=[
                        dmc.Group(
                            gap="xs",
                            children=[
                                dmc.Button(
                                    "Trước",
                                    id="kb-shot-prev",
                                    variant="light",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:chevron-left", width=14),
                                    disabled=True,
                                ),
                                dmc.Button(
                                    "Sau",
                                    id="kb-shot-next",
                                    variant="light",
                                    size="xs",
                                    rightSection=DashIconify(icon="lucide:chevron-right", width=14),
                                    disabled=True,
                                ),
                            ],
                        ),
                        dmc.Button("Đóng", id="kb-shot-close", variant="subtle", color="gray", size="xs"),
                    ],
                ),
            ],
        ),
    )


# ---------------------------------------------------------------------------
# Clientside Callbacks (Tabulator Master Grid + Clipboard Copy)
# ---------------------------------------------------------------------------

clientside_callback(
    ClientsideFunction(namespace="kb_playbook", function_name="renderMasterGrid"),
    Output("kb-js-sink-grid", "children"),
    Input("kb-items-store", "data"),
    Input("kb-selected-item-id", "data"),
)

clientside_callback(
    ClientsideFunction(namespace="kb_playbook", function_name="copyPrompt"),
    Output("kb-js-sink-copy", "children"),
    Input("kb-btn-copy-prompt", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    ClientsideFunction(namespace="kb_playbook", function_name="copyAiPreview"),
    Output("kb-js-sink-copy", "children", allow_duplicate=True),
    Input("kb-btn-copy-ai-preview", "n_clicks"),
    prevent_initial_call=True,
)


# ---------------------------------------------------------------------------
# Server Callbacks (tuân thủ nghiêm CAND-UI-005 — không trộn static + dynamic)
# ---------------------------------------------------------------------------


@callback(
    Output("kb-items-store", "data"),
    Output("kb-projects-store", "data"),
    Output("kb-filter-project", "data"),
    Output("kb-ed-project", "data"),
    Output("kb-selected-item-id", "data"),
    Output("kb-master-count", "children"),
    Output("kb-master-stats", "children"),
    Output("kb-drift-badge", "children"),
    Output("kb-drift-badge", "style"),
    Output("kb-master-error-bar", "style"),
    Output("kb-master-error-text", "children"),
    Output("kb-master-empty", "style"),
    Output("kb-master-grid-wrap", "style"),
    Input("kb-view-mode", "value"),
    Input("kb-search", "value"),
    Input("kb-filter-tier", "value"),
    Input("kb-filter-category", "value"),
    Input("kb-filter-project", "value"),
    Input("kb-refresh-seq", "data"),
    Input("kb-btn-retry", "n_clicks"),
    State("kb-selected-item-id", "data"),
    State("kb-items-store", "data"),
    State("kb-projects-store", "data"),
    prevent_initial_call=True,
)
def load_kb_overview_cb(
    view_mode: str | None,
    search: str | None,
    tier: str | None,
    category: str | None,
    project_code: str | None,
    _refresh_seq: int | None,
    _retry_clicks: int | None,
    current_selected_id: int | None,
    previous_rows: list[dict[str, Any]] | None,
    previous_projects: list[dict[str, Any]] | None = None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            {},
            "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại.",
            no_update,
            no_update,
        )

    eff_tier = None if (not tier or tier == "ALL") else str(tier).strip().upper()
    eff_cat = None if (not category or category == "ALL") else str(category).strip().upper()
    eff_proj = None if (not project_code or project_code == "ALL") else str(project_code).strip().upper()
    eff_view = str(view_mode or "ALL").strip().upper()

    res = list_kb_overview(
        ctx,
        search=(search or "").strip() or None,
        category=eff_cat,
        scope_tier=eff_tier,
        project_code=eff_proj,
        view_mode=eff_view,
    )
    if not res.ok or not isinstance(res.data, dict):
        # Giữ nguyên dữ liệu cũ khi gặp lỗi (4-state UI)
        has_prev = bool(previous_rows)
        return (
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            {},
            _clean_msg(res.message or "Không thể tải danh sách kho tri thức."),
            {"display": "none"} if has_prev else {},
            {} if has_prev else {"display": "none"},
        )

    data = res.data
    projects = list(data.get("projects") or [])
    rows = build_master_grid_rows(list(data.get("items") or []))
    row_ids = {int(r["id"]) for r in rows}

    next_selected: int | None
    if current_selected_id is not None and int(current_selected_id) in row_ids:
        next_selected = int(current_selected_id)
    elif rows:
        next_selected = int(rows[0]["id"])
    else:
        next_selected = None

    drift_text, drift_style = _render_drift_chip_props(data.get("drift"))
    has_rows = bool(rows)
    projects_unchanged = previous_projects is not None and projects == previous_projects

    return (
        rows,
        no_update if projects_unchanged else projects,
        no_update if projects_unchanged else build_project_filter_options(projects),
        no_update if projects_unchanged else build_project_select_options(projects),
        no_update if next_selected == current_selected_id else next_selected,
        f"{len(rows)} mục",
        _render_master_stats_chips(data.get("stats")),
        drift_text,
        drift_style,
        {"display": "none"},
        "",
        {"display": "none"} if has_rows else {},
        {} if has_rows else {"display": "none"},
    )


@callback(
    Output("kb-active-item-store", "data"),
    Output("kb-detail-header-info", "children"),
    Output("kb-detail-meta-panel", "children"),
    Output("kb-detail-pitfalls-panel", "children"),
    Output("kb-detail-content-panel", "children"),
    Output("kb-revisions-panel", "children"),
    Output("kb-detail-empty", "style"),
    Output("kb-detail-tabs-shell", "style"),
    Output("kb-btn-open-promote", "style"),
    Output("kb-btn-open-promote-sep", "style"),
    Output("kb-btn-edit-item", "disabled"),
    Output("kb-btn-open-delete", "disabled"),
    Output("kb-detail-anatomy-panel", "children"),
    Output("kb-screen-context-store", "data"),
    Output("kb-project-docs-panel", "children"),
    Output("kb-task-artifacts-panel", "style"),
    Output("kb-task-select", "data"),
    Output("kb-task-select", "value"),
    Output("kb-task-file-tabs", "value"),
    Output("kb-task-file-preview", "children"),
    Output("kb-btn-open-full-task", "disabled"),
    Output("kb-shot-kind-filter", "value"),
    Output("kb-shot-grid", "children"),
    Output("kb-project-docs-panel", "style"),
    Output("kb-screenshots-panel", "style"),
    Output("kb-detail-error-bar", "style"),
    Output("kb-detail-error-text", "children"),
    Input("kb-selected-item-id", "data"),
    Input("kb-refresh-seq", "data"),
    State("kb-active-item-store", "data"),
    prevent_initial_call=True,
)
def load_kb_detail_cb(
    selected_item_id: int | None,
    _refresh_seq: int | None,
    previous_item: dict[str, Any] | None = None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    can_edit = _can_edit_kb(ctx)
    empty_ctx = _compact_screen_context({}, None)
    if ctx is None:
        err_msg = "Phiên đăng nhập đã hết hạn, vui lòng đăng nhập lại."
        if previous_item:
            return (no_update,) * 25 + ({}, err_msg)
        return (
            None,
            render_detail_header_info(None),
            None,
            None,
            None,
            render_revisions_panel([], current_version=1, can_edit=can_edit),
            {},
            {"display": "none"},
            {"display": "none"},
            {"display": "none"},
            True,
            True,
            None,
            empty_ctx,
            render_project_docs_panel([]),
            {"display": "none"},
            [],
            None,
            "task.md",
            "Chưa có dữ liệu hồ sơ task.",
            True,
            "ALL",
            render_screenshots_grid([], "ALL"),
            {"display": "none"},
            {"display": "none"},
            {},
            err_msg,
        )

    if not selected_item_id:
        return (
            None,
            render_detail_header_info(None),
            None,
            None,
            None,
            render_revisions_panel([], current_version=1, can_edit=can_edit),
            {},
            {"display": "none"},
            {"display": "none"},
            {"display": "none"},
            True,
            True,
            None,
            empty_ctx,
            render_project_docs_panel([]),
            {"display": "none"},
            [],
            None,
            "task.md",
            "Chưa có dữ liệu hồ sơ task.",
            True,
            "ALL",
            render_screenshots_grid([], "ALL"),
            {"display": "none"},
            {"display": "none"},
            {"display": "none"},
            "",
        )

    res = get_kb_item_detail(ctx, int(selected_item_id))
    if not res.ok or not isinstance(res.data, dict):
        err_msg = _clean_msg(res.message or "Không thể tải chi tiết mục tri thức.")
        if previous_item:
            return (no_update,) * 25 + ({}, err_msg)
        return (
            None,
            render_detail_header_info(None),
            None,
            None,
            None,
            render_revisions_panel([], current_version=1, can_edit=can_edit),
            {},
            {"display": "none"},
            {"display": "none"},
            {"display": "none"},
            True,
            True,
            None,
            empty_ctx,
            render_project_docs_panel([]),
            {"display": "none"},
            [],
            None,
            "task.md",
            "Chưa có dữ liệu hồ sơ task.",
            True,
            "ALL",
            render_screenshots_grid([], "ALL"),
            {"display": "none"},
            {"display": "none"},
            {},
            err_msg,
        )

    item = dict(res.data.get("item") or {})
    revisions = list(res.data.get("revisions") or [])
    eff_can_edit = bool(res.data.get("can_edit", can_edit))
    show_promote = eff_can_edit and str(item.get("scope_tier") or "").upper() != "UNIVERSAL"
    promote_style: dict[str, str] = {} if show_promote else {"display": "none"}

    screen_ctx = _fetch_screen_context(ctx, int(selected_item_id), item)
    task_opts, task_val, task_preview, task_open_disabled = _build_task_panel_state(
        screen_ctx,
        current_item_id=int(selected_item_id),
    )
    docs_style: dict[str, str] = {} if screen_ctx.get("project_docs") else {"display": "none"}
    is_screen_bp = str(item.get("category") or "").upper() == "SCREEN_BLUEPRINT"
    shots_style: dict[str, str] = (
        {} if (is_screen_bp or bool(screen_ctx.get("screenshots"))) else {"display": "none"}
    )

    return (
        item,
        render_detail_header_info(item),
        render_detail_meta_panel(item),
        render_detail_pitfalls_panel(item),
        render_detail_content_panel(item),
        render_revisions_panel(
            revisions,
            current_version=int(item.get("item_version") or 1),
            can_edit=eff_can_edit,
        ),
        {"display": "none"},
        {},
        promote_style,
        promote_style,
        not eff_can_edit,
        not eff_can_edit,
        render_detail_deep_anatomy_panel(item),
        screen_ctx,
        render_project_docs_panel(screen_ctx.get("project_docs")),
        {} if task_opts else {"display": "none"},
        task_opts,
        task_val,
        "task.md",
        task_preview,
        task_open_disabled,
        "ALL",
        render_screenshots_grid(screen_ctx.get("screenshots"), "ALL"),
        docs_style,
        shots_style,
        {"display": "none"},
        "",
    )


@callback(
    Output("kb-view-mode", "value", allow_duplicate=True),
    Output("kb-search", "value", allow_duplicate=True),
    Output("kb-filter-tier", "value", allow_duplicate=True),
    Output("kb-filter-category", "value", allow_duplicate=True),
    Output("kb-filter-project", "value", allow_duplicate=True),
    Input("kb-btn-clear-filter", "n_clicks"),
    State("kb-view-mode", "value"),
    State("kb-search", "value"),
    State("kb-filter-tier", "value"),
    State("kb-filter-category", "value"),
    State("kb-filter-project", "value"),
    prevent_initial_call=True,
)
def clear_kb_filters_cb(
    n_clicks: int | None,
    view_mode: str | None,
    search: str | None,
    tier: str | None,
    category: str | None,
    project: str | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 5
    return (
        "ALL" if (view_mode and view_mode != "ALL") else no_update,
        "" if (search and search.strip()) else no_update,
        "ALL" if (tier and tier != "ALL") else no_update,
        "ALL" if (category and category != "ALL") else no_update,
        "ALL" if (project and project != "ALL") else no_update,
    )


@callback(
    Output("kb-selected-item-id", "data", allow_duplicate=True),
    Output("kb-project-spec-jump-select", "value"),
    Input("kb-project-spec-jump-select", "value"),
    State("kb-selected-item-id", "data"),
    prevent_initial_call=True,
)
def jump_to_spec_doc_cb(
    spec_item_id: str | None,
    current_selected_id: int | None,
) -> tuple[Any, Any]:
    if not spec_item_id or not str(spec_item_id).strip().isdigit():
        return no_update, no_update
    target_id = int(str(spec_item_id).strip())
    if current_selected_id is not None and int(current_selected_id) == target_id:
        return no_update, None
    return target_id, None


@callback(
    Output("kb-view-mode", "value", allow_duplicate=True),
    Output("kb-search", "value", allow_duplicate=True),
    Output("kb-filter-tier", "value", allow_duplicate=True),
    Output("kb-filter-category", "value", allow_duplicate=True),
    Output("kb-filter-project", "value", allow_duplicate=True),
    Input("kb-selected-item-id", "data"),
    State("kb-items-store", "data"),
    State("kb-view-mode", "value"),
    State("kb-search", "value"),
    State("kb-filter-tier", "value"),
    State("kb-filter-category", "value"),
    State("kb-filter-project", "value"),
    prevent_initial_call=True,
)
def ensure_selected_visible_in_filters_cb(
    selected_item_id: int | None,
    current_rows: list[dict[str, Any]] | None,
    view_mode: str | None,
    search: str | None,
    tier: str | None,
    category: str | None,
    project: str | None,
) -> tuple[Any, ...]:
    """Khi nhảy tới Tài liệu dự án / Spec / Task đang bị bộ lọc ẩn ở Master, tự mở bộ lọc để đồng bộ."""
    if not selected_item_id:
        return (no_update,) * 5
    visible_ids = {int(r["id"]) for r in (current_rows or []) if isinstance(r, Mapping) and r.get("id") is not None}
    if int(selected_item_id) in visible_ids:
        return (no_update,) * 5
    has_active_filter = bool(
        (view_mode and view_mode != "ALL")
        or (search and search.strip())
        or (tier and tier != "ALL")
        or (category and category != "ALL")
        or (project and project != "ALL")
    )
    if not has_active_filter:
        return (no_update,) * 5
    return (
        "ALL" if (view_mode and view_mode != "ALL") else no_update,
        "" if (search and search.strip()) else no_update,
        "ALL" if (tier and tier != "ALL") else no_update,
        "ALL" if (category and category != "ALL") else no_update,
        "ALL" if (project and project != "ALL") else no_update,
    )


@callback(
    Output("kb-selected-item-id", "data", allow_duplicate=True),
    Input({"type": "kb-jump-item", "item_id": ALL}, "n_clicks"),
    State("kb-selected-item-id", "data"),
    prevent_initial_call=True,
)
def jump_to_kb_item_cb(
    n_clicks_list: list[int | None] | None,
    current_selected_id: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict) or trig.get("type") != "kb-jump-item":
        return no_update
    if not any(c for c in (n_clicks_list or []) if c):
        return no_update
    raw_target = trig.get("item_id")
    if raw_target is None:
        return no_update
    target_id = int(raw_target)
    if current_selected_id is not None and int(current_selected_id) == target_id:
        return no_update
    return target_id


@callback(
    Output("kb-task-file-preview", "children", allow_duplicate=True),
    Output("kb-btn-open-full-task", "disabled", allow_duplicate=True),
    Input("kb-task-select", "value"),
    Input("kb-task-file-tabs", "value"),
    State("kb-screen-context-store", "data"),
    State("kb-selected-item-id", "data"),
    prevent_initial_call=True,
)
def update_task_artifact_preview_cb(
    selected_task_key: str | None,
    active_file: str | None,
    screen_ctx: dict[str, Any] | None,
    current_item_id: int | None,
) -> tuple[str, bool]:
    tasks = list((screen_ctx or {}).get("related_tasks") or [])
    chosen: Mapping[str, Any] | None = None
    for t in tasks:
        if isinstance(t, Mapping) and selected_task_key and str(t.get("key") or "") == str(selected_task_key):
            chosen = t
            break
    if chosen is None and tasks and isinstance(tasks[0], Mapping):
        chosen = tasks[0]

    if chosen is not None and not bool(chosen.get("files_loaded", bool(chosen.get("files")))):
        ctx = get_current_ctx()
        task_ref = chosen.get("item_id") if chosen.get("item_id") is not None else chosen.get("code")
        proj_code = str((screen_ctx or {}).get("project_code") or "RECONHUB")
        if ctx is not None and task_ref is not None:
            lazy_res = get_kb_task_artifact_files(ctx, task_ref, project_code=proj_code)
            if lazy_res.ok and isinstance(lazy_res.data, Mapping):
                raw_tf = lazy_res.data.get("task_files")
                tf_map: Mapping[str, Any] = raw_tf if isinstance(raw_tf, Mapping) else {}
                loaded_entry = dict(chosen)
                loaded_entry["files_loaded"] = True
                loaded_entry["files"] = {
                    fname: str(tf_map.get(fname.replace(".", "_")) or "")
                    for fname in TASK_FILE_TABS
                }
                preview_text = _resolve_task_file_content(loaded_entry, active_file)
                target_id = chosen.get("item_id")
                open_disabled = target_id is None or (
                    current_item_id is not None and int(target_id) == int(current_item_id)
                )
                return preview_text, open_disabled

    _opts, _val, preview_text, open_disabled = _build_task_panel_state(
        screen_ctx,
        selected_task_key=selected_task_key,
        active_file=active_file,
        current_item_id=current_item_id,
    )
    return preview_text, open_disabled


@callback(
    Output("kb-selected-item-id", "data", allow_duplicate=True),
    Input("kb-btn-open-full-task", "n_clicks"),
    State("kb-task-select", "value"),
    State("kb-screen-context-store", "data"),
    State("kb-selected-item-id", "data"),
    prevent_initial_call=True,
)
def open_full_task_item_cb(
    n_clicks: int | None,
    selected_task_key: str | None,
    screen_ctx: dict[str, Any] | None,
    current_selected_id: int | None,
) -> Any:
    if not n_clicks:
        return no_update
    for task in (screen_ctx or {}).get("related_tasks") or []:
        if not isinstance(task, Mapping):
            continue
        if selected_task_key and str(task.get("key") or "") != str(selected_task_key):
            continue
        raw_id = task.get("item_id")
        if raw_id is None:
            return no_update
        target_id = int(raw_id)
        if current_selected_id is not None and int(current_selected_id) == target_id:
            return no_update
        return target_id
    return no_update


@callback(
    Output("kb-shot-grid", "children", allow_duplicate=True),
    Input("kb-shot-kind-filter", "value"),
    State("kb-screen-context-store", "data"),
    prevent_initial_call=True,
)
def filter_screenshots_cb(
    kind_filter: str | None,
    screen_ctx: dict[str, Any] | None,
) -> Any:
    return render_screenshots_grid((screen_ctx or {}).get("screenshots"), kind_filter)


@callback(
    Output("kb-shot-lightbox-modal", "opened"),
    Output("kb-lightbox-index", "data"),
    Output("kb-shot-lightbox-img", "src"),
    Output("kb-shot-lightbox-title", "children"),
    Output("kb-shot-lightbox-caption", "children"),
    Output("kb-shot-prev", "disabled"),
    Output("kb-shot-next", "disabled"),
    Input({"type": "kb-open-shot", "index": ALL}, "n_clicks"),
    Input("kb-shot-prev", "n_clicks"),
    Input("kb-shot-next", "n_clicks"),
    Input("kb-shot-close", "n_clicks"),
    State("kb-lightbox-index", "data"),
    State("kb-shot-kind-filter", "value"),
    State("kb-screen-context-store", "data"),
    prevent_initial_call=True,
)
def control_shot_lightbox_cb(
    open_clicks: list[int | None] | None,
    prev_clicks: int | None,
    next_clicks: int | None,
    close_clicks: int | None,
    current_index: int | None,
    kind_filter: str | None,
    screen_ctx: dict[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    if trig == "kb-shot-close" and close_clicks:
        return False, no_update, no_update, no_update, no_update, no_update, no_update

    shots = _filter_screenshots((screen_ctx or {}).get("screenshots"), kind_filter)
    if not shots:
        return False, 0, "", "Xem ảnh chụp màn hình", "", True, True

    new_idx: int | None = None
    if isinstance(trig, dict) and trig.get("type") == "kb-open-shot":
        if not any(c for c in (open_clicks or []) if c):
            return (no_update,) * 7
        raw_idx = trig.get("index")
        if raw_idx is None:
            return (no_update,) * 7
        new_idx = int(raw_idx)
    elif trig == "kb-shot-prev" and prev_clicks:
        new_idx = int(current_index or 0) - 1
    elif trig == "kb-shot-next" and next_clicks:
        new_idx = int(current_index or 0) + 1
    else:
        return (no_update,) * 7

    if new_idx < 0:
        new_idx = 0
    if new_idx >= len(shots):
        new_idx = len(shots) - 1

    shot = shots[new_idx]
    kind = str(shot.get("kind") or "SCREEN").upper()
    kind_label = SHOT_KIND_LABELS.get(kind, kind)
    title = str(shot.get("title") or f"Ảnh chụp {new_idx + 1}")
    caption_base = str(shot.get("caption") or "").strip()
    counter = f"{new_idx + 1}/{len(shots)} · {kind_label}"
    caption = f"{counter} — {caption_base}" if caption_base else counter

    return (
        True,
        new_idx,
        str(shot["url"]),
        title,
        caption,
        new_idx <= 0,
        new_idx >= len(shots) - 1,
    )


@callback(
    Output("kb-prompt-output", "children"),
    Output("kb-prompt-stats", "children"),
    Input("kb-selected-item-id", "data"),
    Input("kb-prompt-stack", "value"),
    Input("kb-prompt-var-project", "value"),
    Input("kb-prompt-var-entity", "value"),
    Input("kb-prompt-var-db", "value"),
    Input("kb-prompt-inc-biz", "checked"),
    Input("kb-prompt-inc-tech", "checked"),
    Input("kb-refresh-seq", "data"),
    prevent_initial_call=True,
)
def compile_prompt_cb(
    selected_item_id: int | None,
    target_stack: str | None,
    project_name: str | None,
    entity_name: str | None,
    db_dialect: str | None,
    include_biz: bool | None,
    include_tech: bool | None,
    _refresh_seq: int | None,
) -> tuple[str, str]:
    ctx = get_current_ctx()
    if ctx is None or not selected_item_id:
        return "", "0 ký tự"
    res = compile_kb_item_prompt(
        ctx,
        KbPromptCompileRequestDTO(
            item_id=int(selected_item_id),
            target_stack=str(target_stack or "python-dash-mantine").strip() or "python-dash-mantine",
            variables={
                "project_name": str(project_name or "NewProject").strip() or "NewProject",
                "entity_name": str(entity_name or "Entity").strip() or "Entity",
                "db_dialect": str(db_dialect or "PostgreSQL").strip() or "PostgreSQL",
            },
            include_business_pitfalls=bool(include_biz),
            include_tech_pitfalls=bool(include_tech),
        ),
    )
    if not res.ok or not isinstance(res.data, dict):
        return _clean_msg(res.message or "Không thể biên dịch Prompt."), "0 ký tự"
    return str(res.data.get("prompt_md") or ""), _format_prompt_stats(res.data)


@callback(
    Output("kb-ai-preview-path", "children"),
    Output("kb-ai-preview-code", "children"),
    Input("kb-selected-item-id", "data"),
    Input("kb-ai-preview-target", "value"),
    Input("kb-prompt-stack", "value"),
    Input("kb-prompt-var-project", "value"),
    Input("kb-refresh-seq", "data"),
    prevent_initial_call=True,
)
def preview_cross_ai_cb(
    selected_item_id: int | None,
    ai_target: str | None,
    target_stack: str | None,
    project_name: str | None,
    _refresh_seq: int | None,
) -> tuple[str, str]:
    ctx = get_current_ctx()
    if ctx is None or not selected_item_id:
        return "", ""
    res = preview_kb_item_ai_format(
        ctx,
        int(selected_item_id),
        str(ai_target or "antigravity").strip().lower() or "antigravity",
        project_name=str(project_name or "NewProject").strip() or "NewProject",
        target_stack=str(target_stack or "python-dash-mantine").strip() or "python-dash-mantine",
    )
    if not res.ok or not isinstance(res.data, dict):
        return "", _clean_msg(res.message or "Không thể xem trước định dạng AI.")
    return str(res.data.get("file_path") or ""), str(res.data.get("content") or "")


@callback(
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("kb-btn-sync-repo", "n_clicks"),
    State("kb-refresh-seq", "data"),
    State("kb-sync-write-md", "checked"),
    running=[(Output("kb-btn-sync-repo", "loading"), True, False)],
    prevent_initial_call=True,
)
def sync_repo_cb(
    n_clicks: int | None,
    refresh_seq: int | None,
    write_md: bool | None = False,
) -> tuple[Any, Any]:
    if not n_clicks:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    res = sync_from_reconhub_repo(ctx, write_markdown_tree=bool(write_md))
    if not res.ok or not isinstance(res.data, dict):
        return no_update, [toast_error(_clean_msg(res.message or "Không thể đồng bộ từ repository."))]
    d = res.data
    md_cnt = int(d.get("markdown_files_written") or 0)
    md_suffix = f" Đã xuất {md_cnt} tệp Markdown ra docs/ai-playbook/." if md_cnt > 0 else ""
    msg = (
        f"Đã đồng bộ từ Repo ReconHub: thêm mới {int(d.get('inserted') or 0)}, "
        f"cập nhật metadata {int(d.get('updated_meta') or 0)}, "
        f"bảo toàn chỉnh sửa {int(d.get('skipped_customized') or 0)}.{md_suffix}"
    )
    return int(refresh_seq or 0) + 1, [toast_success(msg, title="Đồng bộ hoàn tất")]


@callback(
    Output("kb-editor-modal", "opened"),
    Output("kb-editor-modal", "title"),
    Output("kb-editor-state", "data"),
    Output("kb-ed-project", "value"),
    Output("kb-ed-code", "value"),
    Output("kb-ed-title", "value"),
    Output("kb-ed-category", "value"),
    Output("kb-ed-tier", "value"),
    Output("kb-ed-stack-pack", "value"),
    Output("kb-ed-archetype", "value"),
    Output("kb-ed-summary", "value"),
    Output("kb-ed-content-md", "value"),
    Output("kb-ed-prompt-md", "value"),
    Output("kb-ed-biz-pitfalls-json", "value"),
    Output("kb-ed-tech-pitfalls-json", "value"),
    Output("kb-ed-change-note", "value"),
    Output("kb-ed-feedback", "children"),
    Input("kb-btn-new-item", "n_clicks"),
    Input("kb-btn-edit-item", "n_clicks"),
    Input("kb-ed-cancel", "n_clicks"),
    State("kb-active-item-store", "data"),
    prevent_initial_call=True,
)
def toggle_editor_modal_cb(
    new_clicks: int | None,
    edit_clicks: int | None,
    cancel_clicks: int | None,
    active_item: dict[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    if trig == "kb-ed-cancel" and cancel_clicks:
        return (False,) + (no_update,) * 16

    if trig == "kb-btn-new-item" and new_clicks:
        return (
            True,
            "Thêm mục tri thức mới",
            {"mode": "create", "item_id": None, "row_version": None},
            "GLOBAL",
            "",
            "",
            "ARCHITECTURE",
            "UNIVERSAL",
            "",
            "",
            "",
            "",
            "",
            "[]",
            "[]",
            "Khởi tạo mục tri thức mới",
            None,
        )

    if trig == "kb-btn-edit-item" and edit_clicks and isinstance(active_item, dict) and active_item.get("id"):
        return (
            True,
            f"Chỉnh sửa mục tri thức: {active_item.get('code') or ''}",
            {
                "mode": "edit",
                "item_id": int(active_item["id"]),
                "row_version": int(active_item.get("row_version") or 1),
            },
            str(active_item.get("project_code") or "GLOBAL"),
            str(active_item.get("code") or ""),
            str(active_item.get("title") or ""),
            str(active_item.get("category") or "ARCHITECTURE"),
            str(active_item.get("scope_tier") or "UNIVERSAL"),
            str(active_item.get("stack_pack_code") or ""),
            str(active_item.get("archetype_code") or ""),
            str(active_item.get("summary") or ""),
            str(active_item.get("content_md") or ""),
            str(active_item.get("prompt_core_md") or ""),
            json.dumps(active_item.get("business_pitfalls") or [], ensure_ascii=False, indent=2),
            json.dumps(active_item.get("tech_pitfalls") or [], ensure_ascii=False, indent=2),
            "",
            None,
        )

    return (no_update,) * 17


@callback(
    Output("kb-editor-modal", "opened", allow_duplicate=True),
    Output("kb-ed-feedback", "children", allow_duplicate=True),
    Output("kb-selected-item-id", "data", allow_duplicate=True),
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("kb-ed-save", "n_clicks"),
    State("kb-editor-state", "data"),
    State("kb-ed-project", "value"),
    State("kb-ed-code", "value"),
    State("kb-ed-title", "value"),
    State("kb-ed-category", "value"),
    State("kb-ed-tier", "value"),
    State("kb-ed-stack-pack", "value"),
    State("kb-ed-archetype", "value"),
    State("kb-ed-summary", "value"),
    State("kb-ed-content-md", "value"),
    State("kb-ed-prompt-md", "value"),
    State("kb-ed-biz-pitfalls-json", "value"),
    State("kb-ed-tech-pitfalls-json", "value"),
    State("kb-ed-change-note", "value"),
    State("kb-refresh-seq", "data"),
    running=[(Output("kb-ed-save", "loading"), True, False)],
    prevent_initial_call=True,
)
def save_editor_item_cb(
    n_clicks: int | None,
    editor_state: dict[str, Any] | None,
    project_code: str | None,
    code: str | None,
    title: str | None,
    category: str | None,
    scope_tier: str | None,
    stack_pack_code: str | None,
    archetype_code: str | None,
    summary: str | None,
    content_md: str | None,
    prompt_core_md: str | None,
    biz_json: str | None,
    tech_json: str | None,
    change_note: str | None,
    refresh_seq: int | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return no_update, no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, alert_box("Phiên đăng nhập đã hết hạn.", tone="crit"), no_update, no_update, no_update

    biz_list, biz_err = _parse_pitfalls_json_input(biz_json, "Cảnh báo Lỗi Nghiệp vụ")
    if biz_err is not None or biz_list is None:
        return no_update, alert_box(biz_err or "JSON cảnh báo nghiệp vụ không hợp lệ.", tone="crit"), no_update, no_update, no_update

    tech_list, tech_err = _parse_pitfalls_json_input(tech_json, "Cảnh báo Lỗi Kỹ thuật")
    if tech_err is not None or tech_list is None:
        return no_update, alert_box(tech_err or "JSON cảnh báo kỹ thuật không hợp lệ.", tone="crit"), no_update, no_update, no_update

    state_obj = editor_state or {"mode": "create", "item_id": None, "row_version": None}
    mode = str(state_obj.get("mode") or "create")

    eff_tier_val = str(scope_tier or "UNIVERSAL").strip().upper()
    eff_pack_val = (str(stack_pack_code or "").strip() or None) if eff_tier_val == "STACK_PACK" else None
    payload: dict[str, Any] = {
        "code": str(code or "").strip(),
        "project_code": str(project_code or "GLOBAL").strip(),
        "title": str(title or "").strip(),
        "category": str(category or "ARCHITECTURE").strip(),
        "scope_tier": eff_tier_val,
        "stack_pack_code": eff_pack_val,
        "archetype_code": str(archetype_code or "").strip() or None,
        "summary": str(summary or "").strip() or None,
        "content_md": str(content_md or ""),
        "prompt_core_md": str(prompt_core_md or "").strip() or None,
        "business_pitfalls": biz_list,
        "tech_pitfalls": tech_list,
        "change_note": str(change_note or "").strip() or None,
    }

    try:
        if mode == "edit" and state_obj.get("item_id"):
            dto_u = KbItemUpdateDTO.model_validate(payload)
            res = update_kb_item(
                ctx,
                int(state_obj["item_id"]),
                dto_u,
                expected_row_version=state_obj.get("row_version"),
            )
        else:
            dto_c = KbItemCreateDTO.model_validate(payload)
            res = create_kb_item(ctx, dto_c)
    except ValidationError as exc:
        return no_update, alert_box(_format_validation_error(exc), tone="crit"), no_update, no_update, no_update

    if not res.ok or not isinstance(res.data, dict):
        return (
            no_update,
            alert_box(_clean_msg(res.message or "Không thể lưu mục tri thức."), tone="crit"),
            no_update,
            no_update,
            no_update,
        )

    saved = res.data
    action_txt = "Đã cập nhật" if mode == "edit" else "Đã thêm mới"
    return (
        False,
        None,
        int(saved["id"]),
        int(refresh_seq or 0) + 1,
        [toast_success(f"{action_txt} mục {saved.get('code')} (v{saved.get('item_version')}).")],
    )


@callback(
    Output("kb-promote-modal", "opened"),
    Output("kb-prom-info", "children"),
    Output("kb-prom-target-tier", "data"),
    Output("kb-prom-target-tier", "value"),
    Output("kb-prom-stack-pack", "value"),
    Output("kb-prom-note", "value"),
    Output("kb-prom-feedback", "children"),
    Input("kb-btn-open-promote", "n_clicks"),
    Input("kb-prom-cancel", "n_clicks"),
    State("kb-active-item-store", "data"),
    prevent_initial_call=True,
)
def toggle_promote_modal_cb(
    open_clicks: int | None,
    cancel_clicks: int | None,
    active_item: dict[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    if trig == "kb-prom-cancel" and cancel_clicks:
        return (False,) + (no_update,) * 6

    if trig == "kb-btn-open-promote" and open_clicks and isinstance(active_item, dict) and active_item.get("id"):
        cur_tier = str(active_item.get("scope_tier") or "PROJECT_LOCAL").upper()
        if cur_tier == "STACK_PACK":
            opts = [{"value": "UNIVERSAL", "label": KB_SCOPE_TIER_LABELS["UNIVERSAL"]}]
            default_target = "UNIVERSAL"
        else:
            opts = [
                {"value": "UNIVERSAL", "label": KB_SCOPE_TIER_LABELS["UNIVERSAL"]},
                {"value": "STACK_PACK", "label": KB_SCOPE_TIER_LABELS["STACK_PACK"]},
            ]
            default_target = "UNIVERSAL"
        info_node = dmc.Text(
            f"Mục {active_item.get('code')} hiện ở tầng {KB_SCOPE_TIER_LABELS.get(cur_tier, cur_tier)} "
            f"(dự án {active_item.get('project_code')}). Khi thăng hạng, mục sẽ chuyển về kho GLOBAL.",
            size="xs",
            c="dimmed",
        )
        return (
            True,
            info_node,
            opts,
            default_target,
            str(active_item.get("stack_pack_code") or ""),
            "",
            None,
        )

    return (no_update,) * 7


@callback(
    Output("kb-promote-modal", "opened", allow_duplicate=True),
    Output("kb-prom-feedback", "children", allow_duplicate=True),
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("kb-prom-confirm", "n_clicks"),
    State("kb-active-item-store", "data"),
    State("kb-prom-target-tier", "value"),
    State("kb-prom-stack-pack", "value"),
    State("kb-prom-note", "value"),
    State("kb-refresh-seq", "data"),
    running=[(Output("kb-prom-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_promote_cb(
    n_clicks: int | None,
    active_item: dict[str, Any] | None,
    target_tier: str | None,
    stack_pack_code: str | None,
    change_note: str | None,
    refresh_seq: int | None,
) -> tuple[Any, ...]:
    if not n_clicks or not isinstance(active_item, dict) or not active_item.get("id"):
        return no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, alert_box("Phiên đăng nhập đã hết hạn.", tone="crit"), no_update, no_update

    try:
        eff_target_tier = str(target_tier or "UNIVERSAL").strip().upper()
        dto = KbPromoteTierDTO.model_validate(
            {
                "target_tier": eff_target_tier,
                "stack_pack_code": (str(stack_pack_code or "").strip() or None)
                if eff_target_tier == "STACK_PACK"
                else None,
                "change_note": str(change_note or "").strip() or None,
                "row_version": active_item.get("row_version"),
            }
        )
    except ValidationError as exc:
        return no_update, alert_box(_format_validation_error(exc), tone="crit"), no_update, no_update

    res = promote_kb_item_tier(
        ctx,
        int(active_item["id"]),
        dto,
        expected_row_version=active_item.get("row_version"),
    )
    if not res.ok or not isinstance(res.data, dict):
        return no_update, alert_box(_clean_msg(res.message or "Không thể thăng hạng mục tri thức."), tone="crit"), no_update, no_update

    promoted = res.data
    tier_lbl = KB_SCOPE_TIER_LABELS.get(str(promoted.get("scope_tier")), str(promoted.get("scope_tier")))
    return (
        False,
        None,
        int(refresh_seq or 0) + 1,
        [toast_success(f"Đã thăng hạng {promoted.get('code')} lên tầng {tier_lbl}.")],
    )


@callback(
    Output("kb-delete-modal", "opened"),
    Output("kb-del-summary", "children"),
    Input("kb-btn-open-delete", "n_clicks"),
    Input("kb-del-cancel", "n_clicks"),
    State("kb-active-item-store", "data"),
    prevent_initial_call=True,
)
def toggle_delete_modal_cb(
    open_clicks: int | None,
    cancel_clicks: int | None,
    active_item: dict[str, Any] | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "kb-del-cancel" and cancel_clicks:
        return False, no_update
    if trig == "kb-btn-open-delete" and open_clicks and isinstance(active_item, dict) and active_item.get("id"):
        summary = dmc.Text(
            f"Bạn có chắc chắn muốn xóa mục {active_item.get('code')} — {active_item.get('title')} "
            "cùng toàn bộ lịch sử phiên bản. Thao tác này sẽ được ghi nhận vào nhật ký kiểm toán.",
            size="sm",
        )
        return True, summary
    return no_update, no_update


@callback(
    Output("kb-delete-modal", "opened", allow_duplicate=True),
    Output("kb-selected-item-id", "data", allow_duplicate=True),
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("kb-del-confirm", "n_clicks"),
    State("kb-active-item-store", "data"),
    State("kb-refresh-seq", "data"),
    running=[(Output("kb-del-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_delete_cb(
    n_clicks: int | None,
    active_item: dict[str, Any] | None,
    refresh_seq: int | None,
) -> tuple[Any, ...]:
    if not n_clicks or not isinstance(active_item, dict) or not active_item.get("id"):
        return no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return False, no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    res = delete_kb_item(ctx, int(active_item["id"]))
    if not res.ok:
        return False, no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể xóa mục tri thức."))]

    return (
        False,
        None,
        int(refresh_seq or 0) + 1,
        [toast_success(f"Đã xóa mục tri thức {active_item.get('code')}.")],
    )


@callback(
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "kb-btn-restore-rev", "version": ALL}, "n_clicks"),
    State("kb-selected-item-id", "data"),
    State("kb-refresh-seq", "data"),
    State("kb-active-item-store", "data"),
    prevent_initial_call=True,
)
def restore_revision_cb(
    n_clicks_list: list[int | None],
    selected_item_id: int | None,
    refresh_seq: int | None,
    active_item: dict[str, Any] | None = None,
) -> tuple[Any, Any]:
    if not n_clicks_list or not any(c for c in n_clicks_list if c):
        return no_update, no_update
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict) or trig.get("type") != "kb-btn-restore-rev" or not selected_item_id:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    expected_rv: int | None = None
    if (
        isinstance(active_item, Mapping)
        and active_item.get("id") is not None
        and int(active_item["id"]) == int(selected_item_id)
        and active_item.get("row_version") is not None
    ):
        expected_rv = int(active_item["row_version"])

    target_ver = int(trig["version"])
    res = restore_kb_item_revision(
        ctx,
        int(selected_item_id),
        target_ver,
        expected_row_version=expected_rv,
    )
    if not res.ok or not isinstance(res.data, dict):
        return no_update, [toast_error(_clean_msg(res.message or "Không thể khôi phục phiên bản."))]

    return (
        int(refresh_seq or 0) + 1,
        [toast_success(f"Đã khôi phục nội dung từ phiên bản v{target_ver} thành v{res.data.get('item_version')}.")],
    )


@callback(
    Output("kb-import-modal", "opened"),
    Output("kb-import-feedback", "children"),
    Output("kb-import-file-status", "children"),
    Input("kb-btn-open-import", "n_clicks"),
    Input("kb-import-cancel", "n_clicks"),
    prevent_initial_call=True,
)
def toggle_import_modal_cb(
    open_clicks: int | None,
    cancel_clicks: int | None,
) -> tuple[Any, Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "kb-import-cancel" and cancel_clicks:
        return False, None, None
    if trig == "kb-btn-open-import" and open_clicks:
        return True, None, None
    return no_update, no_update, no_update


def _decode_import_upload_contents(contents: str) -> tuple[bytes | None, str | None, str | None]:
    """Giải mã an toàn chuỗi data URL base64, kiểm tra giới hạn 10 MB trước khi b64decode."""
    if not contents or "," not in contents:
        return None, None, "Nội dung tệp tải lên trống hoặc không đúng định dạng."
    _, b64_part = contents.split(",", 1)
    b64_clean = b64_part.strip()
    if len(b64_clean) > MAX_IMPORT_B64_CHARS:
        return None, None, "Tệp tải lên vượt quá giới hạn dung lượng 10 MB."
    try:
        raw_bytes = base64.b64decode(b64_clean, validate=False)
    except Exception:
        return None, None, "Tệp tải lên không phải dữ liệu Base64 hợp lệ."
    if len(raw_bytes) > MAX_IMPORT_UPLOAD_BYTES:
        return None, None, "Tệp tải lên vượt quá giới hạn dung lượng 10 MB."
    try:
        decoded = raw_bytes.decode("utf-8")
        parsed = json.loads(decoded)
    except Exception:
        return None, None, "Tệp tải lên không phải JSON UTF-8 hợp lệ."
    if not isinstance(parsed, dict):
        return None, None, "Gói kb-bundle.json phải là đối tượng JSON."
    return raw_bytes, decoded, None


@callback(
    Output("kb-import-json-text", "value"),
    Output("kb-import-file-status", "children", allow_duplicate=True),
    Output("kb-import-feedback", "children", allow_duplicate=True),
    Input("kb-import-upload", "contents"),
    State("kb-import-upload", "filename"),
    prevent_initial_call=True,
)
def parse_import_upload_cb(
    contents: str | None,
    filename: str | None,
) -> tuple[Any, Any, Any]:
    if not contents or "," not in contents:
        return no_update, no_update, no_update
    raw_bytes, decoded, err_msg = _decode_import_upload_contents(contents)
    if err_msg is not None or raw_bytes is None or decoded is None:
        return (
            no_update,
            None,
            alert_box(err_msg or "Tệp tải lên không phải JSON UTF-8 hợp lệ.", tone="crit"),
        )
    safe_name = str(filename or "kb-bundle.json")
    if len(raw_bytes) > IMPORT_TEXTAREA_PREVIEW_LIMIT_BYTES:
        size_kb = max(1, len(raw_bytes) // 1024)
        preview_snippet = (
            f"{_LARGE_UPLOAD_PREVIEW_MARKER}\n"
            f"{decoded[:4096]}\n"
            f"... [Tệp {safe_name} ({size_kb} KB) lớn hơn 150 KB nên chỉ hiển thị phần đầu để giữ mượt giao diện. "
            "Bấm Nhập và hợp nhất để nạp toàn bộ dữ liệu tệp]"
        )
        badge = dmc.Badge(
            f"Đã nạp tệp lớn: {safe_name} ({size_kb} KB — chế độ xem trước gọn)",
            color="info",
            variant="light",
            size="xs",
        )
        return preview_snippet, badge, None
    return (
        decoded,
        dmc.Badge(f"Đã nạp tệp: {safe_name}", color="ok", variant="light", size="xs"),
        None,
    )


@callback(
    Output("kb-import-modal", "opened", allow_duplicate=True),
    Output("kb-import-feedback", "children", allow_duplicate=True),
    Output("kb-refresh-seq", "data", allow_duplicate=True),
    Output("kb-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("kb-import-confirm", "n_clicks"),
    State("kb-import-json-text", "value"),
    State("kb-refresh-seq", "data"),
    State("kb-import-upload", "contents"),
    running=[(Output("kb-import-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_import_cb(
    n_clicks: int | None,
    json_text: str | None,
    refresh_seq: int | None,
    upload_contents: str | None = None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, alert_box("Phiên đăng nhập đã hết hạn.", tone="crit"), no_update, no_update

    raw = str(json_text or "").strip()
    if raw.startswith(_LARGE_UPLOAD_PREVIEW_MARKER) and upload_contents:
        _bytes, full_decoded, up_err = _decode_import_upload_contents(upload_contents)
        if up_err is not None or full_decoded is None:
            return (
                no_update,
                alert_box(up_err or "Không thể đọc tệp kb-bundle.json đã tải lên.", tone="crit"),
                no_update,
                no_update,
            )
        raw = full_decoded

    if not raw:
        return no_update, alert_box("Vui lòng chọn tệp hoặc dán nội dung kb-bundle.json.", tone="warn"), no_update, no_update
    if len(raw.encode("utf-8")) > MAX_IMPORT_UPLOAD_BYTES:
        return no_update, alert_box("Nội dung gói JSON vượt quá giới hạn 10 MB.", tone="crit"), no_update, no_update

    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return no_update, alert_box("Gói kb-bundle.json phải là đối tượng JSON.", tone="crit"), no_update, no_update
        dto = KbBundlePayloadDTO.model_validate(parsed)
    except json.JSONDecodeError as exc:
        return no_update, alert_box(f"Cú pháp JSON không hợp lệ: {exc.msg}.", tone="crit"), no_update, no_update
    except ValidationError as exc:
        return no_update, alert_box(_format_validation_error(exc), tone="crit"), no_update, no_update

    res = import_kb_bundle(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return no_update, alert_box(_clean_msg(res.message or "Không thể nhập gói tri thức."), tone="crit"), no_update, no_update

    d = res.data
    msg = (
        f"Đã nhập gói thành công: thêm {int(d.get('inserted') or 0)}, "
        f"cập nhật {int(d.get('updated') or 0)}, bỏ qua trùng {int(d.get('skipped') or 0)}."
    )
    return False, None, int(refresh_seq or 0) + 1, [toast_success(msg, title="Nhập gói dự án")]


@callback(
    Output("kb-export-modal", "opened"),
    Input("kb-btn-open-export", "n_clicks"),
    Input("kb-exp-close", "n_clicks"),
    prevent_initial_call=True,
)
def toggle_export_modal_cb(
    open_clicks: int | None,
    close_clicks: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if trig == "kb-exp-close" and close_clicks:
        return False
    if trig == "kb-btn-open-export" and open_clicks:
        return True
    return no_update


@callback(
    Output("kb-exp-download-link", "href"),
    Output("kb-exp-summary", "children"),
    Output("kb-exp-mode-banner", "children"),
    Output("kb-exp-download-btn", "children"),
    Input("kb-exp-project-name", "value"),
    Input("kb-exp-project-code", "value"),
    Input("kb-exp-target-stack", "value"),
    Input("kb-exp-db-dialect", "value"),
    Input("kb-exp-tiers", "value"),
    Input("kb-exp-stack-packs", "value"),
    Input("kb-exp-ai-targets", "value"),
    Input("kb-exp-inc-blueprints", "checked"),
    Input("kb-exp-inc-explorer", "checked"),
    Input("kb-exp-mode", "value"),
    Input("kb-exp-inc-tasks", "checked"),
    Input("kb-exp-inc-screenshots", "checked"),
    running=[(Output("kb-exp-download-btn", "loading"), True, False)],
    prevent_initial_call=True,
)
def update_export_download_link_cb(
    project_name: str | None,
    project_code: str | None,
    target_stack: str | None,
    db_dialect: str | None,
    tiers: list[str] | None,
    stack_packs: list[str] | None,
    ai_targets: list[str] | None,
    include_blueprints: bool | None,
    include_explorer: bool | None,
    export_mode: str | None = "NEW_PROJECT",
    include_task_artifacts: bool | None = True,
    include_screenshots: bool | None = True,
) -> tuple[str, str, Any, str]:
    eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    if eff_mode not in KB_EXPORT_MODES:
        eff_mode = "NEW_PROJECT"

    href = build_starter_kit_download_url(
        export_mode=eff_mode,
        project_name=project_name,
        project_code=project_code,
        target_stack=target_stack,
        db_dialect=db_dialect,
        tiers=tiers,
        stack_packs=stack_packs,
        ai_targets=ai_targets,
        include_blueprints=include_blueprints,
        include_explorer=include_explorer,
        include_task_artifacts=include_task_artifacts,
        include_screenshots=include_screenshots,
    )
    eff_ai = ai_targets or list(KB_AI_TARGETS)
    eff_tiers = tiers or ["UNIVERSAL", "STACK_PACK"]
    mode_tag = "Full Blueprint" if eff_mode == "SYSTEM_BLUEPRINT" else "Starter Kit"
    btn_label = (
        "Tải Full System Blueprint (.zip)"
        if eff_mode == "SYSTEM_BLUEPRINT"
        else "Tải gói Starter Kit (.zip)"
    )
    summary = (
        f"Chế độ {mode_tag} · {len(eff_ai)} chuẩn AI · "
        f"{len(eff_tiers)} tầng tri thức · "
        f"Stack đích: {target_stack or 'python-dash-mantine'} · "
        f"CSDL: {db_dialect or 'PostgreSQL'}."
    )
    return href, summary, render_export_mode_banner(eff_mode), btn_label


@callback(
    Output("kb-exp-bundle-link", "href"),
    Output("kb-exp-inc-tasks", "disabled"),
    Output("kb-exp-inc-screenshots", "disabled"),
    Input("kb-exp-mode", "value"),
    Input("kb-exp-project-code", "value"),
    Input("kb-exp-target-stack", "value"),
    Input("kb-exp-tiers", "value"),
    Input("kb-exp-stack-packs", "value"),
    Input("kb-exp-inc-blueprints", "checked"),
    Input("kb-exp-inc-tasks", "checked"),
    prevent_initial_call=True,
)
def sync_export_bundle_and_switches_cb(
    export_mode: str | None,
    project_code: str | None,
    target_stack: str | None,
    tiers: list[str] | None,
    stack_packs: list[str] | None,
    include_blueprints: bool | None,
    include_tasks: bool | None,
) -> tuple[str, bool, bool]:
    eff_mode = str(export_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"
    if eff_mode not in KB_EXPORT_MODES:
        eff_mode = "NEW_PROJECT"
    is_new_proj = eff_mode == "NEW_PROJECT"
    bundle_href = build_bundle_download_url(
        export_mode=eff_mode,
        project_code=project_code,
        target_stack=target_stack,
        tiers=tiers,
        stack_packs=stack_packs,
        include_blueprints=include_blueprints,
        include_task_artifacts=False if is_new_proj else include_tasks,
    )
    return bundle_href, is_new_proj, is_new_proj
