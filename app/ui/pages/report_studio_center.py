"""Trang Report Studio Center (/report-studio) — Bước 3 task 109.

Danh sách báo cáo Studio: lọc từng cột trong header lưới Tabulator + menu
thao tác nổi (Thiết kế, Xem, Clone, Phát hành, Lưu trữ, Ảnh hưởng), modal
tạo báo cáo mới (chỉ liệt kê Semantic Model đang ACTIVE).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, dcc, html
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.dynamic_form.dff_service import (
    enrich_rows_with_ext_columns,
    get_all_published_ext_columns,
)
from app.dynamic_form.ids import df_saved_signal_id
from app.schemas.errors import ServiceError
from app.schemas.report_studio import StudioCloneDTO, StudioReportCreateDTO
from app.services.perm import is_admin, page_gate
from app.services.report_center_export import (
    export_reports_list_docx,
    export_reports_list_excel,
    export_reports_list_pdf,
    send_reports_list_email,
)
from app.services.report_studio import (
    archive_studio_report,
    clone_studio_report,
    create_studio_report,
    get_studio_draft,
    list_studio_reports,
    publish_studio_report,
)
from app.services.semantic_model import diff_model_versions, get_model, impact_analysis, list_models
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.dff_modal import dff_modal_shell, register_dff_modal_callbacks
from app.ui.components.dff_tab import dff_designer_button
from app.ui.components.drawer import drawer_right
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.modal_confirm import modal_confirm
from app.ui.components.notification import notify_success, toast_error, toast_success
from app.ui.components.page_header import page_header
from app.ui.components.saved_view_toolbar import saved_view_toolbar
from app.ui.components.skeleton_grid import skeleton_grid

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/report-studio",
        title="Report Studio – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "report_studio"
DFF_ENTITY_CODE = "REPORT_STUDIO"
DFF_FORM_KEY = "rs-dff"
DFF_OPEN_TRIGGER_ID = "rs-dff-open-trigger"

STATUS_LABELS: dict[str, str] = {
    "DRAFT": "Bản nháp",
    "DRY_RUN_OK": "Đã kiểm tra",
    "ACTIVE": "Đang phát hành",
    "ARCHIVED": "Đã lưu trữ",
}


def _fmt_dt(val: Any) -> str:
    if not val:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y %H:%M")
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", ""))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(val)


def filter_studio_reports(
    reports: list[dict[str, Any]] | None,
    query: str | None = None,
    status: str | None = "ALL",
    model_version_id: str | int | None = None,
) -> list[dict[str, Any]]:
    """Lọc danh sách báo cáo Studio theo từ khóa, trạng thái, model."""
    items = list(reports or [])
    q = (query or "").strip().lower()
    st = str(status or "ALL").upper()
    mv = str(model_version_id).strip() if model_version_id not in (None, "", "ALL") else ""
    out: list[dict[str, Any]] = []
    for r in items:
        if mv and str(r.get("model_version_id")) != mv:
            continue
        r_status = str(r.get("version_status") or "DRAFT").upper()
        if st != "ALL" and r_status != st:
            continue
        if q:
            hay = " ".join(
                str(x or "")
                for x in (
                    r.get("code"),
                    r.get("name"),
                    r.get("category_code"),
                    r.get("model_code"),
                    r.get("description"),
                )
            ).lower()
            if q not in hay:
                continue
        out.append(r)
    return out


def studio_reports_to_grid_rows(
    reports: list[dict[str, Any]],
    ctx: Ctx | None = None,
) -> list[dict[str, Any]]:
    """Chuẩn hóa danh sách báo cáo Studio sang dữ liệu dòng cho Tabulator (kèm cột mở rộng DFF)."""
    rows: list[dict[str, Any]] = []
    for r in reports:
        status = str(r.get("version_status") or "DRAFT").upper()
        rows.append(
            {
                "id": int(r["id"]),
                "code": str(r.get("code") or ""),
                "name": str(r.get("name") or ""),
                "category_code": str(r.get("category_code") or ""),
                "model_code": str(r.get("model_code") or ""),
                "model_version_id": int(r["model_version_id"]),
                "version_no": int(r.get("version_no") or 0),
                "version_label": f"v{int(r.get('version_no') or 0)}",
                "visual_count": int(r.get("visual_count") or 0),
                "status": status,
                "status_label": STATUS_LABELS.get(status, status),
                "is_archived": not bool(r.get("is_active", True)),
                "can_publish": status == "DRY_RUN_OK",
                "ext_attrs": r.get("ext_attrs"),
            }
        )
    enriched_rows, _ = enrich_rows_with_ext_columns(ctx, DFF_ENTITY_CODE, rows)
    return enriched_rows


def _render_tabulator_content(rows: list[dict[str, Any]]) -> Any:
    """Nội dung lưới Tabulator (thanh Saved Views + bảng + Store dữ liệu)."""
    model_options = [
        {"label": code, "value": code}
        for code in sorted({str(r.get("model_code") or "") for r in rows} - {""})
    ]
    ext_columns = get_all_published_ext_columns(DFF_ENTITY_CODE)
    return dmc.Box(
        [
            saved_view_toolbar("rs", mb="xs"),
            html.Div(
                id="rs-tabulator-table",
                style={
                    "flex": 1,
                    "minHeight": "360px",
                    "width": "100%",
                },
            ),
            dcc.Store(
                id="rs-tabulator-ready-data",
                data={
                    "items": rows,
                    "model_options": model_options,
                    "ext_columns": ext_columns,
                },
            ),
            html.Div(id="rs-tabulator-dummy-output", style={"display": "none"}),
        ],
        style={
            "flex": 1,
            "minHeight": 0,
            "display": "flex",
            "flexDirection": "column",
            "overflow": "hidden",
        },
    )


def render_studio_reports_body(
    rows: list[dict[str, Any]],
    *,
    loading: bool = False,
    error_msg: str | None = None,
) -> Any:
    """Dựng vùng hiển thị chính theo đúng 4 trạng thái Fluent Compact (Tabulator)."""
    if loading:
        return skeleton_grid(rows=8, cols=7, id="rs-center-skeleton")

    if error_msg and not rows:
        return error_state(
            id="rs-center-error",
            title="Không thể tải danh sách báo cáo Studio",
            message=error_msg,
            action=button_primary(
                "Thử lại",
                id={"type": "rs-center-retry-btn", "k": "full"},
                icon="lucide:refresh-cw",
                size="xs",
            ),
        )

    parts: list[Any] = []
    if error_msg:
        parts.append(
            error_state(
                id="rs-center-error-banner",
                title="Không thể làm mới danh sách báo cáo",
                message=f"{error_msg} Đang hiển thị dữ liệu đã tải trước đó.",
                action=button_primary(
                    "Thử lại",
                    id={"type": "rs-center-retry-btn", "k": "banner"},
                    icon="lucide:refresh-cw",
                    size="xs",
                ),
                banner_only=True,
            )
        )

    if not rows:
        return empty_state(
            title="Chưa có báo cáo Studio",
            description="Tạo báo cáo đầu tiên từ một Semantic Model đang phát hành.",
            action=button_primary(
                "Tạo báo cáo",
                id={"type": "rs-center-empty-create-btn", "k": "empty"},
                icon="lucide:plus",
            ),
        )

    parts.append(_render_tabulator_content(rows))
    if len(parts) == 1:
        return parts[0]
    return dmc.Stack(parts, gap="xs", style={"flex": 1, "minHeight": 0})


def studio_model_options(ctx: Ctx) -> list[dict[str, str]]:
    """Chỉ liệt kê Semantic Model đang có version ACTIVE (để tạo báo cáo)."""
    res = list_models(ctx)
    if not res.ok or not res.data:
        return []
    opts: list[dict[str, str]] = []
    for m in res.data:
        active_id = m.get("active_version_id")
        if not active_id or m.get("is_archived"):
            continue
        act_no = m.get("active_version_no")
        label = f"{m.get('code')} — {m.get('name')}"
        if act_no:
            label += f" (v{act_no})"
        opts.append({"label": label, "value": str(active_id)})
    return opts


def render_create_report_modal(ctx: Ctx) -> Any:
    """Modal tạo báo cáo Studio mới (chỉ chọn model ACTIVE)."""
    opts = studio_model_options(ctx)
    return dmc.Modal(
        id="rs-center-create-modal",
        title=dmc.Text("Tạo báo cáo Studio mới", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-center-create-alert"),
                dmc.TextInput(
                    id="rs-center-create-code",
                    label="Mã báo cáo",
                    description="Chữ hoa, số và dấu gạch dưới (bất biến sau khi tạo).",
                    placeholder="VD: RPT_SALES_MONTHLY",
                    withAsterisk=True,
                    size="xs",
                    className="rh-code",
                ),
                dmc.TextInput(
                    id="rs-center-create-name",
                    label="Tên báo cáo",
                    placeholder="VD: Báo cáo doanh thu theo tháng",
                    withAsterisk=True,
                    size="xs",
                ),
                dmc.Select(
                    id="rs-center-create-model",
                    label="Semantic Model (đang phát hành)",
                    data=opts,
                    value=opts[0]["value"] if opts else None,
                    searchable=True,
                    withAsterisk=True,
                    size="xs",
                ),
                dmc.Textarea(
                    id="rs-center-create-desc",
                    label="Mô tả",
                    placeholder="Mục đích sử dụng của báo cáo...",
                    minRows=2,
                    size="xs",
                ),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-center-create-cancel", size="xs"),
                        button_primary(
                            "Tạo & mở Studio",
                            id="rs-center-create-submit",
                            icon="lucide:arrow-right",
                            size="xs",
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )


def submit_create_studio_report(
    ctx: Ctx | None,
    *,
    code: str | None,
    name: str | None,
    model_version_id: str | int | None,
    description: str | None = None,
) -> tuple[int | None, str | None, list[dict[str, Any]] | None, dict[str, Any] | None]:
    """Validate DTO, gọi create_studio_report và nạp lại danh sách."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None, None
    try:
        mv_id = int(str(model_version_id)) if model_version_id not in (None, "") else 0
    except ValueError:
        mv_id = 0
    if mv_id <= 0:
        return None, "Vui lòng chọn Semantic Model đang phát hành.", None, None
    try:
        dto = StudioReportCreateDTO(
            code=str(code or "").strip().upper(),
            name=str(name or "").strip(),
            description=str(description or "").strip() or None,
            model_version_id=mv_id,
        )
    except Exception:
        return (
            None,
            "Mã báo cáo chỉ gồm chữ hoa, số, dấu gạch dưới (bắt đầu bằng chữ cái) và tên không được rỗng.",
            None,
            None,
        )
    res = create_studio_report(ctx, dto.model_dump())
    if not res.ok or not res.data:
        return None, res.message or "Không thể tạo báo cáo.", None, None
    list_res = list_studio_reports(ctx)
    rows = studio_reports_to_grid_rows(list_res.data or [], ctx=ctx) if list_res.ok else None
    new_id = int(res.data["report"]["id"])
    return new_id, None, rows, toast_success(f"Đã tạo báo cáo {dto.code}.")


def submit_clone_studio_report(
    ctx: Ctx | None,
    *,
    source_report_id: int | None,
    code: str | None,
    name: str | None,
) -> tuple[str | None, list[dict[str, Any]] | None, dict[str, Any] | None]:
    """Nhân bản báo cáo Studio (bản nháp mới, không tự phát hành)."""
    if ctx is None:
        return "Phiên đăng nhập đã hết hạn.", None, None
    if not source_report_id:
        return "Thiếu thông tin báo cáo gốc để nhân bản.", None, None
    try:
        dto = StudioCloneDTO(
            code=str(code or "").strip().upper(),
            name=str(name or "").strip(),
        )
    except Exception:
        return (
            "Mã báo cáo mới chỉ gồm chữ hoa, số, gạch dưới và tên không được để trống.",
            None,
            None,
        )
    res = clone_studio_report(ctx, int(source_report_id), dto.model_dump())
    if not res.ok or not res.data:
        return res.message or "Không thể nhân bản báo cáo.", None, None
    list_res = list_studio_reports(ctx)
    rows = studio_reports_to_grid_rows(list_res.data or [], ctx=ctx) if list_res.ok else None
    return None, rows, toast_success(f"Đã nhân bản sang báo cáo {dto.code}.")


def confirm_archive_studio_report(
    ctx: Ctx | None,
    report_id: int | None,
) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None, str | None]:
    """Lưu trữ báo cáo Studio (không xóa vật lý dữ liệu)."""
    if ctx is None:
        return None, None, "Phiên đăng nhập đã hết hạn."
    if not report_id:
        return None, None, "Thiếu thông tin báo cáo cần lưu trữ."
    res = archive_studio_report(ctx, int(report_id))
    if not res.ok:
        return None, None, res.message or "Không thể lưu trữ báo cáo."
    list_res = list_studio_reports(ctx)
    rows = studio_reports_to_grid_rows(list_res.data or [], ctx=ctx) if list_res.ok else None
    code = (res.data or {}).get("code") or f"#{report_id}"
    return rows, toast_success(f"Đã chuyển báo cáo {code} sang trạng thái Lưu trữ."), None


def build_impact_drawer_content(ctx: Ctx | None, report_id: int | None) -> Any:
    """Drawer Ảnh hưởng: breaking changes của model + visual bị ảnh hưởng."""
    if ctx is None:
        return alert_box(title="Chưa đăng nhập", message="Vui lòng đăng nhập lại.", tone="crit")
    if not report_id:
        return empty_state(
            title="Chưa chọn báo cáo",
            description="Chọn nút Ảnh hưởng trên một dòng báo cáo để kiểm tra tác động.",
        )
    listed = list_studio_reports(ctx)
    target = next((r for r in (listed.data or []) if int(r["id"]) == int(report_id)), None)
    if target is None:
        return error_state(title="Không đọc được báo cáo", message="Báo cáo không còn trong danh sách.")
    detail_res = get_studio_draft(ctx, int(target["version_id"]))
    if not detail_res.ok or not detail_res.data:
        return error_state(
            title="Không đọc được bản nháp báo cáo",
            message=detail_res.message or "Vui lòng thử lại.",
        )
    model_bundle = detail_res.data.get("model") or {}
    model = model_bundle.get("model") or {}
    model_id = int(model.get("id") or 0)
    report_mv_id = int((detail_res.data.get("version") or {}).get("model_version_id") or 0)
    report_mv_status = str((model_bundle.get("version") or {}).get("status") or "")

    model_info_res = get_model(ctx, model_id)
    model_info = model_info_res.data if (model_info_res.ok and isinstance(model_info_res.data, dict)) else {}
    draft_ver = model_info.get("draft_version") if isinstance(model_info.get("draft_version"), dict) else None
    active_mv_id = model_info.get("active_version_id")
    compare_ver_id = (
        int(draft_ver["id"])
        if draft_ver and draft_ver.get("id")
        else (int(active_mv_id) if active_mv_id else None)
    )
    imp_res = impact_analysis(ctx, model_id, target_version_id=compare_ver_id)
    if not imp_res.ok or not imp_res.data:
        return error_state(
            title="Không phân tích được ảnh hưởng",
            message=imp_res.message or "Vui lòng thử lại.",
        )
    imp = imp_res.data
    breaking = list(imp.get("breaking_changes") or [])
    report_code = str(target.get("code") or "")
    visuals = (
        [v for v in (imp.get("visuals") or []) if str(v.get("report_code") or "") == report_code]
        if breaking
        else []
    )
    # Nếu báo cáo đang pin phiên bản model cũ (ARCHIVED) và model đã có bản
    # mới hơn, kiểm tra diff trực tiếp giữa bản mới đó với phiên bản model đang pin.
    archived_pinned = report_mv_status.upper() == "ARCHIVED" or (
        active_mv_id is not None and report_mv_id > 0 and int(active_mv_id) != report_mv_id
    )
    if archived_pinned and compare_ver_id and report_mv_id and compare_ver_id != report_mv_id and not breaking:
        diff_res = diff_model_versions(ctx, compare_ver_id, report_mv_id)
        if diff_res.ok and isinstance(diff_res.data, dict):
            breaking = list(diff_res.data.get("breaking_changes") or [])
    blocks: list[Any] = [
        dmc.Paper(
            dmc.Group(
                [
                    dmc.Stack(
                        [
                            dmc.Text(str(target.get("name") or ""), fw=600, size="sm"),
                            dmc.Text(str(target.get("code") or ""), size="xs", c="dimmed", className="rh-code"),
                        ],
                        gap=2,
                    ),
                    dmc.Badge(
                        STATUS_LABELS.get(str(target.get("version_status") or ""), ""),
                        size="xs",
                        variant="light",
                    ),
                ],
                justify="space-between",
                align="center",
            ),
            withBorder=True,
            p="xs",
            radius="sm",
            bg="var(--surface-2)",
        )
    ]
    if archived_pinned:
        blocks.append(
            alert_box(
                title="Báo cáo đang gắn phiên bản model cũ (ARCHIVED)",
                message="Phiên bản model mà báo cáo đang pin đã lưu trữ; chạy/xem trước sẽ bị chặn cho tới khi cập nhật sang phiên bản model mới.",
                tone="warn",
            )
        )
    if breaking:
        blocks.append(
            alert_box(
                title=f"Phát hiện {len(breaking)} thay đổi phá vỡ cấu trúc (Breaking changes)",
                message=dmc.Stack(
                    [dmc.Text(f"• {b.get('message') or b}", size="xs") for b in breaking[:10]],
                    gap=4,
                ),
                tone="warn",
            )
        )
    else:
        blocks.append(
            alert_box(
                title="Không có breaking change chưa phát hành",
                message="Cấu trúc model hiện tại tương thích với báo cáo này.",
                tone="ok",
            )
        )
    blocks.append(dmc.Text("Visual bị ảnh hưởng", fw=600, size="sm"))
    if visuals:
        blocks.append(
            dmc.Stack(
                [
                    dmc.Paper(
                        dmc.Group(
                            [
                                dmc.Text(str(v.get("visual_title") or v.get("code") or v), size="xs", fw=600),
                                dmc.Badge(str(v.get("report_code") or ""), size="xs", variant="light"),
                            ],
                            justify="space-between",
                        ),
                        withBorder=True,
                        p="xs",
                        radius="sm",
                    )
                    for v in visuals
                ],
                gap="xs",
            )
        )
    else:
        blocks.append(
            empty_state(
                title="Chưa có visual bị ảnh hưởng",
                description="Chưa có visual nào trong báo cáo dùng field/measure đã thay đổi.",
                icon="lucide:check-circle-2",
            )
        )
    return dmc.Stack(blocks, gap="sm")


def layout() -> Any:
    """Layout chính của Report Studio Center (/report-studio)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate is not None:
        return gate
    assert ctx is not None

    initial_reports: list[dict[str, Any]] = []
    initial_err: str | None = None
    try:
        res = list_studio_reports(ctx)
        if res.ok:
            initial_reports = list(res.data or [])
        else:
            initial_err = res.message or "Không tải được danh sách báo cáo."
    except ServiceError as exc:
        initial_err = exc.message

    initial_rows = studio_reports_to_grid_rows(initial_reports, ctx=ctx)

    clone_modal = dmc.Modal(
        id="rs-center-clone-modal",
        title=dmc.Text("Nhân bản báo cáo Studio", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-center-clone-alert"),
                dmc.Text(id="rs-center-clone-src-label", size="xs", c="dimmed"),
                dmc.TextInput(
                    id="rs-center-clone-code",
                    label="Mã báo cáo mới",
                    withAsterisk=True,
                    size="xs",
                    className="rh-code",
                ),
                dmc.TextInput(
                    id="rs-center-clone-name",
                    label="Tên báo cáo mới",
                    withAsterisk=True,
                    size="xs",
                ),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-center-clone-cancel", size="xs"),
                        button_primary("Nhân bản", id="rs-center-clone-submit", icon="lucide:copy", size="xs"),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )

    impact_drawer = drawer_right(
        id="rs-center-impact-drawer",
        title="Phân tích ảnh hưởng (Impact Analysis)",
        children=html.Div(id="rs-center-impact-content"),
        size=520,
        opened=False,
    )

    archive_modal = modal_confirm(
        id="rs-center-archive-modal",
        title="Lưu trữ báo cáo Studio",
        description=dmc.Stack(
            [
                dmc.Text(id="rs-center-archive-desc", size="sm"),
                dmc.Text(
                    "Giữ lại: Toàn bộ lịch sử phiên bản và dữ liệu báo cáo vẫn còn trong DB.",
                    size="xs",
                    c="dimmed",
                ),
            ],
            gap="xs",
        ),
        confirm_label="Lưu trữ báo cáo",
        danger=True,
        opened=False,
    )

    publish_modal = dmc.Modal(
        id="rs-center-publish-modal",
        title=dmc.Text("Phát hành báo cáo Studio", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-center-publish-alert"),
                dmc.Text(id="rs-center-publish-src-label", size="xs", c="dimmed"),
                dmc.Textarea(
                    id="rs-center-publish-note",
                    label="Change note",
                    placeholder="Mô tả thay đổi trong phiên bản phát hành...",
                    minRows=2,
                    withAsterisk=True,
                    size="xs",
                ),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-center-publish-cancel", size="xs"),
                        button_primary("Phát hành", id="rs-center-publish-submit", icon="lucide:upload-cloud", size="xs"),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )

    export_menu = dmc.Menu(
        [
            dmc.MenuTarget(
                button_subtle(
                    "Xuất danh sách",
                    id="rs-export-menu-btn",
                    icon="lucide:download",
                    rightSection=DashIconify(icon="lucide:chevron-down", width=12),
                    size="xs",
                )
            ),
            dmc.MenuDropdown(
                [
                    dmc.MenuItem(
                        "Xuất Excel (.xlsx)",
                        id="rs-export-excel-btn",
                        leftSection=DashIconify(icon="lucide:file-spreadsheet", width=14, color="#1D6F42"),
                    ),
                    dmc.MenuItem(
                        "Xuất Word (.docx)",
                        id="rs-export-word-btn",
                        leftSection=DashIconify(icon="lucide:file-text", width=14, color="#185ABD"),
                    ),
                    dmc.MenuItem(
                        "Xuất PDF (.pdf)",
                        id="rs-export-pdf-btn",
                        leftSection=DashIconify(icon="lucide:file-type-2", width=14, color="#E02424"),
                    ),
                    dmc.MenuDivider(),
                    dmc.MenuItem(
                        "Gửi qua Email...",
                        id="rs-export-email-btn",
                        leftSection=DashIconify(icon="lucide:mail", width=14, color="#0C8599"),
                    ),
                ]
            ),
        ],
        position="bottom-end",
        withArrow=True,
    )

    save_view_modal = dmc.Modal(
        id="rs-save-view-modal",
        title=dmc.Group(
            [
                DashIconify(icon="lucide:layout-grid", width=18, color="var(--primary, #2563EB)"),
                dmc.Text("Lưu View mới", fw=600, size="sm"),
            ],
            gap="xs",
        ),
        children=dmc.Stack(
            [
                dmc.TextInput(
                    id="rs-new-view-name",
                    label="Tên View",
                    placeholder="Nhập tên view (vd: Xem nhanh, Báo cáo cá nhân...)",
                    withAsterisk=True,
                    size="sm",
                ),
                dmc.Checkbox(
                    id="rs-new-view-default",
                    label="Đặt làm giao diện mặc định khi mở trang",
                    size="sm",
                ),
                dmc.Group(
                    [
                        dmc.Button(
                            "Hủy",
                            id="rs-cancel-save-view-btn",
                            variant="subtle",
                            color="gray",
                            size="xs",
                        ),
                        dmc.Button(
                            "Lưu View",
                            id="rs-confirm-save-view-btn",
                            color="primary",
                            size="xs",
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="sm",
                ),
            ],
            gap="md",
        ),
        opened=False,
        size="sm",
        centered=True,
    )

    delete_view_modal = dmc.Modal(
        id="rs-delete-view-modal",
        title=dmc.Group(
            [
                DashIconify(icon="lucide:trash-2", width=18, color="#DC2626"),
                dmc.Text("Xóa View", fw=600, size="sm", c="#DC2626"),
            ],
            gap="xs",
        ),
        children=dmc.Stack(
            [
                dmc.Text(
                    "Bạn có chắc chắn muốn xóa View này? Thao tác này không thể hoàn tác.",
                    size="sm",
                    c="dimmed",
                ),
                dmc.Group(
                    [
                        dmc.Button(
                            "Hủy",
                            id="rs-cancel-delete-view-btn",
                            variant="subtle",
                            color="gray",
                            size="xs",
                        ),
                        dmc.Button(
                            "Xóa View",
                            id="rs-confirm-delete-view-btn",
                            color="red",
                            size="xs",
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="sm",
                ),
            ],
            gap="md",
        ),
        opened=False,
        size="sm",
        centered=True,
    )

    email_modal = dmc.Modal(
        id="rs-email-modal",
        title=dmc.Text("Gửi danh sách Báo cáo Studio qua Email", fw=700, size="md"),
        opened=False,
        size="md",
        children=dmc.Stack(
            [
                dmc.Text(
                    "Chọn định dạng tệp đính kèm và nhập danh sách địa chỉ email nhận thư. "
                    "Hệ thống sẽ kết xuất theo đúng bộ lọc hiện tại và gửi thư qua máy chủ SMTP đã cấu hình.",
                    size="sm",
                    c="dimmed",
                ),
                dmc.CheckboxGroup(
                    id="rs-email-formats",
                    label="Định dạng tệp đính kèm",
                    description="Chọn ít nhất 1 định dạng",
                    children=dmc.Group(
                        [
                            dmc.Checkbox(label="Excel (.xlsx)", value="XLSX"),
                            dmc.Checkbox(label="Word (.docx)", value="DOCX"),
                            dmc.Checkbox(label="PDF (.pdf)", value="PDF"),
                        ],
                        gap="md",
                    ),
                    value=["XLSX"],
                ),
                dmc.TextInput(
                    id="rs-email-recipients",
                    label="Người nhận (To)",
                    placeholder="vd: nguoinhan@company.com, ketoan@company.com",
                    description="Nhiều email cách nhau bằng dấu phẩy",
                    required=True,
                ),
                dmc.TextInput(
                    id="rs-email-subject",
                    label="Tiêu đề email",
                    placeholder="vd: [ReconHub] Danh sách Báo cáo Studio",
                    required=True,
                ),
                dmc.Textarea(
                    id="rs-email-notes",
                    label="Lời nhắn kèm theo (tùy chọn)",
                    placeholder="Nhập nội dung ghi chú cho người nhận...",
                    minRows=3,
                ),
                html.Div(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:loader-2", width=14, color="#228be6"),
                                dmc.Text(
                                    "Đang kết xuất tệp và gửi email qua SMTP...",
                                    size="xs",
                                    c="blue",
                                    fw=500,
                                ),
                            ],
                            gap=6,
                            mb=4,
                        ),
                        dmc.Progress(
                            value=100,
                            animated=True,
                            striped=True,
                            color="blue",
                            size="sm",
                            radius="xs",
                        ),
                    ],
                    id="rs-email-progress-container",
                    style={"display": "none"},
                ),
                html.Div(id="rs-email-alert"),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-email-cancel-btn"),
                        button_primary("Gửi email", id="rs-email-submit-btn", icon="lucide:send"),
                    ],
                    justify="flex-end",
                    gap="sm",
                    mt="sm",
                ),
            ],
            gap="sm",
        ),
    )

    return dmc.Box(
        [
            dcc.Location(id="rs-center-redirect", refresh=True),
            dcc.Store(id="rs-center-reports-store", data=initial_reports),
            dcc.Store(id="rs-center-selected-id", data=None),
            dcc.Store(id="rs-center-selected-version-id", data=None),
            dcc.Store(id="rs-row-action-trigger"),
            dcc.Download(id="rs-list-download"),
            dmc.NotificationContainer(id="rs-center-notif", position="top-right", **{"aria-live": "polite"}),
            # Input ẩn giữ bộ lọc hiện tại từ header filter Tabulator để phục vụ Export / Gửi Email
            html.Div(
                [
                    dcc.Input(id="rs-filter-search", value="", type="hidden"),
                    dcc.Input(id="rs-filter-status", value="", type="hidden"),
                    dcc.Input(id="rs-filter-model", value="", type="hidden"),
                ],
                style={"display": "none"},
            ),
            page_header(
                title="Report Studio",
                subtitle="Thiết kế báo cáo từ Semantic Model (Table, Matrix, KPI, Bar, Line).",
                actions=[
                    act
                    for act in (
                        dff_designer_button(DFF_ENTITY_CODE, is_admin(ctx)),
                        dmc.ActionIcon(
                            DashIconify(icon="lucide:refresh-cw", width=14),
                            id="rs-center-refresh-btn",
                            variant="subtle",
                            color="gray",
                            size="sm",
                            **{"aria-label": "Làm mới danh sách"},
                        ),
                        export_menu,
                        button_primary(
                            "Tạo báo cáo",
                            id="rs-center-create-btn",
                            icon="lucide:plus",
                            size="xs",
                            radius="xl",
                            **{"aria-label": "Tạo báo cáo Studio mới"},  # type: ignore[arg-type]
                        ),
                    )
                    if act is not None
                ],
                mb=0,
            ),
            html.Div(
                render_studio_reports_body(
                    initial_rows,
                    loading=False,
                    error_msg=initial_err,
                ),
                id="rs-center-body",
                className="rs-center-body",
                **{"aria-live": "polite"},  # type: ignore[arg-type]
            ),
            html.Div(id="rs-email-toast"),
            render_create_report_modal(ctx),
            clone_modal,
            impact_drawer,
            archive_modal,
            publish_modal,
            save_view_modal,
            delete_view_modal,
            email_modal,
            dff_modal_shell(DFF_FORM_KEY, DFF_OPEN_TRIGGER_ID),
        ],
        id="rs-center-page",
        className="rs-center-page",
    )


@callback(
    Output("rs-center-reports-store", "data"),
    Output("rs-center-body", "children"),
    Input("rs-center-refresh-btn", "n_clicks"),
    Input({"type": "rs-center-retry-btn", "k": ALL}, "n_clicks"),
    State("rs-center-reports-store", "data"),
    prevent_initial_call=True,
)
def handle_center_refresh_or_retry(
    refresh_clicks: int | None,
    retry_clicks: list[int | None] | None,
    cached_reports: list[dict[str, Any]] | None,
) -> tuple[Any, Any]:
    """Nạp lại danh sách từ service khi bấm Làm mới/Thử lại (lọc ở Tabulator)."""
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate

    trig = dash.callback_context.triggered_id
    if trig is None:
        raise PreventUpdate
    is_retry = isinstance(trig, dict) and trig.get("type") == "rs-center-retry-btn"
    if is_retry and not any(retry_clicks or []):
        raise PreventUpdate
    if trig == "rs-center-refresh-btn" and not refresh_clicks:
        raise PreventUpdate
    if not is_retry and trig != "rs-center-refresh-btn":
        raise PreventUpdate

    res = list_studio_reports(ctx)
    if res.ok:
        reports = list(res.data or [])
        return reports, render_studio_reports_body(studio_reports_to_grid_rows(reports, ctx=ctx))
    err_msg = res.message or "Không tải được danh sách báo cáo."
    return (
        dash.no_update,
        render_studio_reports_body(
            studio_reports_to_grid_rows(list(cached_reports or []), ctx=ctx),
            error_msg=err_msg,
        ),
    )


@callback(
    Output("rs-center-create-modal", "opened"),
    Output("rs-center-create-alert", "children"),
    Output("rs-center-create-code", "value"),
    Output("rs-center-create-name", "value"),
    Output("rs-center-create-desc", "value"),
    Input("rs-center-create-btn", "n_clicks"),
    Input({"type": "rs-center-empty-create-btn", "k": ALL}, "n_clicks"),
    Input("rs-center-create-cancel", "n_clicks"),
    prevent_initial_call=True,
)
def handle_create_modal_toggle(
    btn_clicks: int | None,
    empty_clicks: list[int | None] | None,
    cancel_clicks: int | None,
) -> tuple[bool, Any, Any, Any, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "rs-center-create-cancel" and cancel_clicks:
        return False, None, dash.no_update, dash.no_update, dash.no_update
    if trig == "rs-center-create-btn" and btn_clicks:
        return True, None, "", "", ""
    if isinstance(trig, dict) and trig.get("type") == "rs-center-empty-create-btn" and any(empty_clicks or []):
        return True, None, "", "", ""
    raise PreventUpdate


@callback(
    Output("rs-center-create-modal", "opened", allow_duplicate=True),
    Output("rs-center-create-alert", "children", allow_duplicate=True),
    Output("rs-center-redirect", "href", allow_duplicate=True),
    Output("rs-center-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-center-create-submit", "n_clicks"),
    State("rs-center-create-code", "value"),
    State("rs-center-create-name", "value"),
    State("rs-center-create-model", "value"),
    State("rs-center-create-desc", "value"),
    prevent_initial_call=True,
)
def handle_create_submit(
    n_clicks: int | None,
    code: str | None,
    name: str | None,
    model_version_id: str | None,
    desc: str | None,
) -> tuple[bool, Any, Any, Any]:
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    new_id, err, _rows, toast = submit_create_studio_report(
        ctx, code=code, name=name, model_version_id=model_version_id, description=desc
    )
    if err or not new_id:
        return True, alert_box(message=err or "Không thể tạo báo cáo.", tone="crit"), dash.no_update, dash.no_update
    return False, None, f"/report-studio/{new_id}", [toast] if toast else dash.no_update


@callback(
    Output("rs-center-redirect", "href", allow_duplicate=True),
    Output("rs-center-selected-id", "data"),
    Output("rs-center-selected-version-id", "data"),
    Output("rs-center-clone-modal", "opened", allow_duplicate=True),
    Output("rs-center-clone-alert", "children", allow_duplicate=True),
    Output("rs-center-clone-src-label", "children"),
    Output("rs-center-clone-code", "value"),
    Output("rs-center-clone-name", "value"),
    Output("rs-center-impact-drawer", "opened", allow_duplicate=True),
    Output("rs-center-impact-content", "children"),
    Output("rs-center-archive-modal", "opened", allow_duplicate=True),
    Output("rs-center-archive-desc", "children"),
    Output("rs-center-publish-modal", "opened", allow_duplicate=True),
    Output("rs-center-publish-alert", "children", allow_duplicate=True),
    Output("rs-center-publish-src-label", "children"),
    Input("rs-row-action-trigger", "data"),
    State("rs-center-reports-store", "data"),
    prevent_initial_call=True,
)
def handle_grid_action(
    trigger_data: dict[str, Any] | None,
    reports: list[dict[str, Any]] | None,
) -> tuple[Any, ...]:
    if not isinstance(trigger_data, dict):
        raise PreventUpdate
    action = str(trigger_data.get("action") or "")
    report_id = trigger_data.get("id")
    if not action or not report_id:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate

    target = next((r for r in (reports or []) if int(r["id"]) == int(report_id)), None) or {}
    code = str(target.get("code") or f"#{report_id}")
    name = str(target.get("name") or "")

    no = dash.no_update
    if action == "design":
        return f"/report-studio/{int(report_id)}", int(report_id), int(target.get("version_id") or 0), no, no, no, no, no, no, no, no, no, no, no, no
    if action == "view":
        return f"/reports/{int(report_id)}", int(report_id), no, no, no, no, no, no, no, no, no, no, no, no, no
    if action == "clone":
        return (
            no,
            int(report_id),
            no,
            True,
            None,
            f"Nhân bản từ báo cáo gốc: {code} — {name}",
            f"{code}_COPY",
            f"{name} (Bản sao)",
            no,
            no,
            no,
            no,
            no,
            no,
            no,
        )
    if action == "impact":
        content = build_impact_drawer_content(ctx, int(report_id))
        return no, int(report_id), no, no, no, no, no, no, True, content, no, no, no, no, no
    if action == "archive":
        msg = f"Sẽ chuyển báo cáo {code} ({name}) sang trạng thái Lưu trữ (giữ lại toàn bộ phiên bản và dữ liệu)."
        return no, int(report_id), no, no, no, no, no, no, no, no, True, msg, no, no, no
    if action == "publish":
        if str(target.get("version_status") or "") != "DRY_RUN_OK":
            return (
                no, int(report_id), no, no, no, no, no, no, no, no, no, no,
                True,
                alert_box(message="Chỉ phát hành được bản nháp đã kiểm tra (DRY_RUN_OK). Hãy mở Studio và bấm Kiểm tra trước.", tone="warn"),
                f"Báo cáo: {code} — {name}",
            )
        return (
            no, int(report_id), int(target.get("version_id") or 0), no, no, no, no, no,
            no, no, no, no, True, None, f"Báo cáo: {code} — {name}",
        )
    raise PreventUpdate


@callback(
    Output("rs-center-clone-modal", "opened", allow_duplicate=True),
    Output("rs-center-clone-alert", "children", allow_duplicate=True),
    Output("rs-center-reports-store", "data", allow_duplicate=True),
    Output("rs-center-body", "children", allow_duplicate=True),
    Output("rs-center-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-center-clone-submit", "n_clicks"),
    Input("rs-center-clone-cancel", "n_clicks"),
    State("rs-center-selected-id", "data"),
    State("rs-center-clone-code", "value"),
    State("rs-center-clone-name", "value"),
    prevent_initial_call=True,
)
def handle_clone_submit(
    sub_clicks: int | None,
    cancel_clicks: int | None,
    src_id: int | None,
    code: str | None,
    name: str | None,
) -> tuple[bool, Any, Any, Any, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "rs-center-clone-cancel":
        return False, None, dash.no_update, dash.no_update, dash.no_update
    if not sub_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    err, _rows, toast = submit_clone_studio_report(ctx, source_report_id=src_id, code=code, name=name)
    if err or ctx is None:
        return True, alert_box(message=err or "Không thể nhân bản.", tone="crit"), dash.no_update, dash.no_update, dash.no_update
    reports = list_studio_reports(ctx).data or []
    return False, None, reports, render_studio_reports_body(studio_reports_to_grid_rows(reports, ctx=ctx)), [toast] if toast else dash.no_update


@callback(
    Output("rs-center-archive-modal", "opened", allow_duplicate=True),
    Output("rs-center-reports-store", "data", allow_duplicate=True),
    Output("rs-center-body", "children", allow_duplicate=True),
    Output("rs-center-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-center-archive-modal-confirm", "n_clicks"),
    Input("rs-center-archive-modal-cancel", "n_clicks"),
    State("rs-center-selected-id", "data"),
    prevent_initial_call=True,
)
def handle_archive_confirm(
    conf_clicks: int | None,
    cancel_clicks: int | None,
    report_id: int | None,
) -> tuple[bool, Any, Any, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "rs-center-archive-modal-cancel":
        return False, dash.no_update, dash.no_update, dash.no_update
    if not conf_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    _rows, toast, err = confirm_archive_studio_report(ctx, report_id)
    if err or ctx is None:
        return False, dash.no_update, dash.no_update, [toast_error(err or "Không thể lưu trữ báo cáo.")]
    reports = list_studio_reports(ctx).data or []
    return False, reports, render_studio_reports_body(studio_reports_to_grid_rows(reports, ctx=ctx)), [toast] if toast else dash.no_update


@callback(
    Output("rs-center-publish-modal", "opened", allow_duplicate=True),
    Output("rs-center-publish-alert", "children", allow_duplicate=True),
    Output("rs-center-reports-store", "data", allow_duplicate=True),
    Output("rs-center-body", "children", allow_duplicate=True),
    Output("rs-center-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-center-publish-submit", "n_clicks"),
    Input("rs-center-publish-cancel", "n_clicks"),
    State("rs-center-selected-version-id", "data"),
    State("rs-center-publish-note", "value"),
    prevent_initial_call=True,
)
def handle_publish_submit(
    sub_clicks: int | None,
    cancel_clicks: int | None,
    version_id: int | None,
    note: str | None,
) -> tuple[bool, Any, Any, Any, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "rs-center-publish-cancel":
        return False, None, dash.no_update, dash.no_update, dash.no_update
    if not sub_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not version_id:
        return True, alert_box(message="Thiếu thông tin phiên bản để phát hành.", tone="crit"), dash.no_update, dash.no_update, dash.no_update
    res = publish_studio_report(ctx, int(version_id), {"change_note": note or ""})
    if not res.ok:
        return True, alert_box(message=res.message or "Không thể phát hành.", tone="crit"), dash.no_update, dash.no_update, dash.no_update
    reports = list_studio_reports(ctx).data or []
    return (
        False,
        None,
        reports,
        render_studio_reports_body(studio_reports_to_grid_rows(reports, ctx=ctx)),
        [toast_success("Đã phát hành báo cáo Studio.")],
    )


register_dff_modal_callbacks(
    DFF_FORM_KEY,
    DFF_ENTITY_CODE,
    DFF_OPEN_TRIGGER_ID,
    row_action_trigger_id="rs-row-action-trigger",
)


@callback(
    Output("rs-center-reports-store", "data", allow_duplicate=True),
    Output("rs-center-body", "children", allow_duplicate=True),
    Input(df_saved_signal_id(DFF_FORM_KEY), "data"),
    prevent_initial_call=True,
)
def handle_dff_saved_refresh(saved_signal: dict[str, Any] | None) -> tuple[Any, Any]:
    """Làm mới danh sách và cột xem nhanh sau khi lưu Thông tin mở rộng."""
    if not saved_signal:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    res = list_studio_reports(ctx)
    if not res.ok:
        raise PreventUpdate
    reports = list(res.data or [])
    return reports, render_studio_reports_body(studio_reports_to_grid_rows(reports, ctx=ctx))


# Clientside callbacks cho Tabulator Interactive Grid & Saved Views
clientside_callback(
    """
    function(data) {
        if (!data || !Array.isArray(data.items)) return "";
        function mountTabulator() {
            var container = document.getElementById("rs-tabulator-table");
            if (container && window.reportStudioTabulator && window.reportStudioTabulator.init) {
                var initFn = function() {
                    window.reportStudioTabulator.init(
                        "rs-tabulator-table",
                        data.items,
                        false,
                        data.model_options || [],
                        data.ext_columns || []
                    );
                };
                if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
                    window.reconLazy.ensureTabulator().then(initFn).catch(function(err) {
                        console.error("[report-studio] Không tải được Tabulator:", err);
                    });
                } else {
                    initFn();
                }
            } else {
                setTimeout(mountTabulator, 100);
            }
        }
        setTimeout(mountTabulator, 50);
        return "";
    }
    """,
    Output("rs-tabulator-dummy-output", "children"),
    Input("rs-tabulator-ready-data", "data"),
)

clientside_callback(
    """
    function(n_clicks) {
        if (n_clicks && window.reportStudioTabulator) {
            window.reportStudioTabulator.saveCurrentView();
        }
        return "";
    }
    """,
    Output("rs-grid-notification", "children", allow_duplicate=True),
    Input("rs-btn-save-view", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) {
            return [
                window.dash_clientside.no_update,
                window.dash_clientside.no_update,
                window.dash_clientside.no_update,
                window.dash_clientside.no_update
            ];
        }
        return [true, "", null, false];
    }
    """,
    Output("rs-save-view-modal", "opened"),
    Output("rs-new-view-name", "value"),
    Output("rs-new-view-name", "error"),
    Output("rs-new-view-default", "checked"),
    Input("rs-btn-save-as-view", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) return window.dash_clientside.no_update;
        return false;
    }
    """,
    Output("rs-save-view-modal", "opened", allow_duplicate=True),
    Input("rs-cancel-save-view-btn", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, name, isDefault) {
        if (!n_clicks) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var vName = (name || "").trim();
        if (!vName) {
            return [true, "Vui lòng nhập tên cho View."];
        }
        if (window.reportStudioTabulator && window.reportStudioTabulator.saveNewView) {
            window.reportStudioTabulator.saveNewView(vName, !!isDefault);
        }
        return [false, null];
    }
    """,
    Output("rs-save-view-modal", "opened", allow_duplicate=True),
    Output("rs-new-view-name", "error", allow_duplicate=True),
    Input("rs-confirm-save-view-btn", "n_clicks"),
    State("rs-new-view-name", "value"),
    State("rs-new-view-default", "checked"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (n_clicks && window.reportStudioTabulator) {
            window.reportStudioTabulator.setDefaultView(viewId || "default");
        }
        return "";
    }
    """,
    Output("rs-grid-notification", "children", allow_duplicate=True),
    Input("rs-btn-set-default", "n_clicks"),
    State("rs-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (n_clicks && window.reportStudioTabulator) {
            window.reportStudioTabulator.resetToDefault();
        }
        return "";
    }
    """,
    Output("rs-grid-notification", "children", allow_duplicate=True),
    Input("rs-btn-reset-default", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (!n_clicks) return window.dash_clientside.no_update;
        var activeId = (window.reportStudioTabulator && window.reportStudioTabulator.activeViewId)
            ? window.reportStudioTabulator.activeViewId
            : viewId;
        if (!activeId || activeId === "default") {
            if (window.reportStudioTabulator && window.reportStudioTabulator.showStatusNotification) {
                window.reportStudioTabulator.showStatusNotification("Không thể xóa View mặc định hệ thống.");
            }
            return false;
        }
        return true;
    }
    """,
    Output("rs-delete-view-modal", "opened"),
    Input("rs-btn-delete-view", "n_clicks"),
    State("rs-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) return window.dash_clientside.no_update;
        return false;
    }
    """,
    Output("rs-delete-view-modal", "opened", allow_duplicate=True),
    Input("rs-cancel-delete-view-btn", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (!n_clicks) return window.dash_clientside.no_update;
        var activeId = (window.reportStudioTabulator && window.reportStudioTabulator.activeViewId)
            ? window.reportStudioTabulator.activeViewId
            : viewId;
        if (window.reportStudioTabulator && window.reportStudioTabulator.deleteView) {
            window.reportStudioTabulator.deleteView(activeId);
        }
        return false;
    }
    """,
    Output("rs-delete-view-modal", "opened", allow_duplicate=True),
    Input("rs-confirm-delete-view-btn", "n_clicks"),
    State("rs-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(viewId) {
        if (viewId && window.reportStudioTabulator) {
            window.reportStudioTabulator.applyView(viewId);
        }
        return "";
    }
    """,
    Output("rs-grid-notification", "children", allow_duplicate=True),
    Input("rs-view-select", "value"),
    prevent_initial_call=True,
)


# Callback xuất danh sách báo cáo (Excel / Word / PDF)
@callback(
    Output("rs-list-download", "data"),
    Input("rs-export-excel-btn", "n_clicks"),
    Input("rs-export-word-btn", "n_clicks"),
    Input("rs-export-pdf-btn", "n_clicks"),
    State("rs-filter-search", "value"),
    State("rs-filter-status", "value"),
    State("rs-filter-model", "value"),
    prevent_initial_call=True,
)
def handle_export_reports_list(
    excel_clicks: Any,
    word_clicks: Any,
    pdf_clicks: Any,
    search_val: str | None,
    status_val: str | None,
    model_val: str | None,
) -> Any:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return None

    trigger_id = ctx_dash.triggered[0]["prop_id"].split(".")[0]
    ctx = get_current_ctx()
    if ctx is None:
        return None

    q = search_val or ""
    st = status_val or ""
    mc = model_val or ""

    if trigger_id == "rs-export-excel-btn":
        res = export_reports_list_excel(ctx, search_term=q, status_filter=st, model_code=mc)
        if res.ok and res.data:
            return dcc.send_bytes(  # type: ignore[attr-defined, no-untyped-call]
                res.data["content"],
                filename=str(res.data.get("filename") or "danh_sach_bao_cao.xlsx"),
            )
    elif trigger_id == "rs-export-word-btn":
        res = export_reports_list_docx(ctx, search_term=q, status_filter=st, model_code=mc)
        if res.ok and res.data:
            return dcc.send_bytes(  # type: ignore[attr-defined, no-untyped-call]
                res.data["content"],
                filename=str(res.data.get("filename") or "danh_sach_bao_cao.docx"),
            )
    elif trigger_id == "rs-export-pdf-btn":
        res = export_reports_list_pdf(ctx, search_term=q, status_filter=st, model_code=mc)
        if res.ok and res.data:
            return dcc.send_bytes(  # type: ignore[attr-defined, no-untyped-call]
                res.data["content"],
                filename=str(res.data.get("filename") or "danh_sach_bao_cao.pdf"),
            )

    return None


# Clientside callback kích hoạt thanh Progress bar và vô hiệu hóa nút Gửi ngay khi click
clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        return [{"display": "block", "marginTop": "8px", "marginBottom": "8px"}, true];
    }
    """,
    Output("rs-email-progress-container", "style", allow_duplicate=True),
    Output("rs-email-submit-btn", "disabled", allow_duplicate=True),
    Input("rs-email-submit-btn", "n_clicks"),
    prevent_initial_call=True,
)


# Callback hợp nhất điều khiển mở/đóng và gửi email danh sách báo cáo
@callback(
    Output("rs-email-modal", "opened"),
    Output("rs-email-subject", "value"),
    Output("rs-email-recipients", "value"),
    Output("rs-email-alert", "children"),
    Output("rs-email-toast", "children"),
    Output("rs-email-progress-container", "style", allow_duplicate=True),
    Output("rs-email-submit-btn", "disabled", allow_duplicate=True),
    Input("rs-export-email-btn", "n_clicks"),
    Input("rs-email-cancel-btn", "n_clicks"),
    Input("rs-email-submit-btn", "n_clicks"),
    State("rs-email-modal", "opened"),
    State("rs-email-recipients", "value"),
    State("rs-email-formats", "value"),
    State("rs-email-subject", "value"),
    State("rs-email-notes", "value"),
    State("rs-filter-search", "value"),
    State("rs-filter-status", "value"),
    State("rs-filter-model", "value"),
    prevent_initial_call=True,
)
def handle_email_modal_actions(
    export_clicks: Any,
    cancel_clicks: Any,
    submit_clicks: Any,
    is_opened: bool,
    recipients_val: str | None,
    formats_val: list[str] | None,
    subject_val: str | None,
    notes_val: str | None,
    search_val: str | None,
    status_val: str | None,
    model_val: str | None,
) -> tuple[Any, Any, Any, Any, Any, dict[str, str], bool]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        raise PreventUpdate

    trigger_id = ctx_dash.triggered[0]["prop_id"].split(".")[0]

    # 1. Bấm mở Modal từ menu "Gửi qua Email..."
    if trigger_id == "rs-export-email-btn":
        today_str = datetime.now().strftime("%d/%m/%Y")
        default_subject = f"[ReconHub] Danh sách Báo cáo Studio — {today_str}"
        return True, default_subject, "", None, dash.no_update, {"display": "none"}, False

    # 2. Bấm nút Hủy
    if trigger_id == "rs-email-cancel-btn":
        return False, dash.no_update, dash.no_update, None, dash.no_update, {"display": "none"}, False

    # 3. Bấm nút Gửi email
    if trigger_id == "rs-email-submit-btn":
        ctx = get_current_ctx()
        if ctx is None:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Lỗi xác thực", "Chưa đăng nhập.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients_raw = (recipients_val or "").strip()
        if not recipients_raw:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Thiếu thông tin", "Vui lòng nhập ít nhất một địa chỉ email người nhận.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients = [r.strip() for r in recipients_raw.split(",") if r.strip()]
        formats = formats_val or []
        if not formats:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Thiếu thông tin", "Vui lòng chọn ít nhất một định dạng tệp đính kèm.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        res = send_reports_list_email(
            ctx=ctx,
            to_emails=recipients,
            format_types=formats,
            search_term=search_val or "",
            status_filter=status_val or "",
            model_code=model_val or "",
            custom_subject=(subject_val or "").strip(),
            notes=(notes_val or "").strip(),
        )

        if not res.ok:
            return (
                True,
                dash.no_update,
                dash.no_update,
                alert_box("Gửi email thất bại", res.message or "Lỗi không xác định khi gửi email.", tone="crit"),
                dash.no_update,
                {"display": "none"},
                False,
            )

        recipients_str = ", ".join(res.data.get("to_emails", [])) if res.data else recipients_raw
        return (
            False,
            dash.no_update,
            dash.no_update,
            None,
            notify_success(f"Đã gửi email danh sách báo cáo thành công tới: {recipients_str}"),
            {"display": "none"},
            False,
        )

    raise PreventUpdate
