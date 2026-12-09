"""Trình thiết kế Mapping kéo thả Field -> JSON (3 cột) cho Outbound Webhook CUSTOM_JSON.

Kiến trúc:
- Thành phần độc lập trong ``app/ui/components/`` (không import ``app/ui/pages/*``).
- Khung Modal 3 cột chuẩn Fluent Compact sử dụng 100% design token từ
  ``app/ui/assets/webhook_payload_mapper.css`` và tương tác mượt tại trình duyệt
  qua ``window.ReconWebhookMapper`` (``app/ui/assets/webhook_payload_mapper.js``).
- Mọi xác thực, nạp ngữ cảnh, nhập JSON mẫu đối tác và xem trước trực tiếp đi qua
  tầng ``app/services/webhook_outbound.py`` (RBAC + AST an toàn).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import Input, Output, State, callback, clientside_callback, dcc, html
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.engine.webhook_events import AUDIT_DOMAIN_GROUPS, DOMAIN_EVENT_CATALOG
from app.services.webhook_outbound import (
    get_webhook_mapper_context,
    import_webhook_mapper_sample,
    preview_outbound_payload,
    update_webhook_subscription,
)
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.notification import toast_error, toast_success

MAPPER_DEFAULT_EVENTS: tuple[str, ...] = (
    "REPORT_EXPORT_READY",
    "REPORT_EXPORT_FAILED",
    "BATCH_RUN_COMPLETED",
    "RECON_RUN_COMPLETED",
    "RECON_MISMATCH_DETECTED",
    "INGEST_COMPLETED",
    "INGEST_FAILED",
    "AUDIT.USER.CREATE_USER",
    "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT",
    "AUDIT.*",
)

_MAPPER_EVENT_LABEL_MAP: dict[str, str] = {
    **{item["value"]: item["label"] for item in DOMAIN_EVENT_CATALOG},
    **{
        str(item["value"]): str(item["label"])
        for grp in AUDIT_DOMAIN_GROUPS
        for item in grp.get("items", [])
    },
    "AUDIT.USER.CREATE_USER": "AUDIT.USER.CREATE_USER — Audit: Tạo người dùng",
    "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT": "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT — Audit: Xuất file báo cáo",
}

_IMPORT_PANEL_HIDDEN_CLS = "wpm-col-header wpm-import-panel wpm-hidden"
_IMPORT_PANEL_SHOWN_CLS = "wpm-col-header wpm-import-panel"


def _sanitize_ui_text(text: str | None, fallback: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return fallback
    return raw.replace("!", ".")


def build_mapper_event_options(selected_events: Sequence[str] | None = None) -> list[dict[str, str]]:
    """Dựng danh sách sự kiện mẫu cho bộ chọn ở cột trái của trình thiết kế JSON."""
    ordered_codes: list[str] = []
    seen: set[str] = set()
    for raw_ev in list(selected_events or []) + list(MAPPER_DEFAULT_EVENTS):
        ev = str(raw_ev or "").strip().upper()
        if not ev or ev in seen:
            continue
        seen.add(ev)
        ordered_codes.append(ev)
    return [{"value": code, "label": _MAPPER_EVENT_LABEL_MAP.get(code, code)} for code in ordered_codes]


def _resolve_working_template(
    raw_json_val: str | None,
    sync_data: dict[str, Any] | None,
    prev_ctx: dict[str, Any] | None,
    fallback_form_tpl: str | None = None,
    *,
    latest_data: dict[str, Any] | None = None,
    cur_mode: str | None = None,
) -> str:
    """Ưu tiên lấy chuỗi mẫu mới nhất người dùng đang soạn mà không làm mất dữ liệu.

    Ở chế độ Trực quan, ô ``dcc.Textarea`` đang ẩn (``display: none``) nên có thể giữ
    chuỗi cũ; ưu tiên ``wpm-latest-template-store`` (0ms) → ``wpm-sync-template-store``
    → ``raw_json_val`` → ``prev_ctx``. Ở chế độ Mã JSON, ưu tiên ``raw_json_val``.
    """
    eff_mode = str(cur_mode or "").strip().lower()
    if eff_mode == "code":
        if isinstance(raw_json_val, str):
            return raw_json_val
        if isinstance(latest_data, dict):
            latest_tpl = latest_data.get("template")
            if isinstance(latest_tpl, str):
                return latest_tpl
        if isinstance(sync_data, dict):
            sync_tpl = sync_data.get("template")
            if isinstance(sync_tpl, str):
                return sync_tpl
    else:
        if isinstance(latest_data, dict):
            latest_tpl = latest_data.get("template")
            if isinstance(latest_tpl, str):
                return latest_tpl
        if isinstance(sync_data, dict):
            sync_tpl = sync_data.get("template")
            if isinstance(sync_tpl, str):
                return sync_tpl
        if isinstance(raw_json_val, str):
            return raw_json_val
    if isinstance(prev_ctx, dict):
        init_tpl = prev_ctx.get("initial_template")
        if isinstance(init_tpl, str):
            return init_tpl
    return str(fallback_form_tpl or "")


def _render_preview_error_alert(message: str) -> Any:
    return dmc.Box(
        px="xs",
        pt="xs",
        children=dmc.Alert(
            _sanitize_ui_text(message, "Cú pháp mẫu JSON chưa hợp lệ."),
            title="Lỗi cú pháp mẫu JSON",
            color="red",
            variant="light",
            radius="sm",
            p="xs",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
        ),
    )


def _render_import_error_alert(message: str) -> Any:
    return dmc.Alert(
        _sanitize_ui_text(message, "Không thể phân tích JSON mẫu của hệ thống đích."),
        title="JSON mẫu không hợp lệ",
        color="red",
        variant="light",
        radius="sm",
        p="xs",
        icon=DashIconify(icon="lucide:alert-circle", width=16),
    )


def render_webhook_payload_mapper_modal() -> html.Div:
    """Dựng Modal 3 cột Trình thiết kế Mapping kéo thả Field -> JSON kèm các Store nội bộ."""
    default_event_options = build_mapper_event_options()

    left_column = html.Div(
        id="wpm-col-left",
        className="wpm-col-card",
        children=[
            html.Div(
                className="wpm-col-header",
                children=dmc.Stack(
                    gap=6,
                    children=[
                        dmc.Group(
                            justify="space-between",
                            align="center",
                            gap="xs",
                            children=[
                                dmc.Group(
                                    gap=6,
                                    align="center",
                                    children=[
                                        DashIconify(icon="lucide:database", width=15),
                                        dmc.Text("Dữ liệu nguồn", size="xs", fw=700),
                                    ],
                                ),
                                dmc.Badge("Kéo hoặc nhấn +", size="xs", variant="light", color="blue"),
                            ],
                        ),
                        dmc.Select(
                            id="wpm-event-select",
                            label="Sự kiện mẫu",
                            data=default_event_options,
                            value="INGEST_COMPLETED",
                            searchable=True,
                            clearable=False,
                            size="xs",
                        ),
                        dmc.TextInput(
                            id="wpm-source-search",
                            label="Tìm trường nguồn",
                            placeholder="Nhập tên trường hoặc đường dẫn...",
                            leftSection=DashIconify(icon="lucide:search", width=14),
                            size="xs",
                        ),
                    ],
                ),
            ),
            html.Div(id="wpm-source-tree-host", className="wpm-col-scroll"),
        ],
    )

    middle_column = html.Div(
        id="wpm-col-middle",
        className="wpm-col-card",
        children=[
            html.Div(
                className="wpm-col-header",
                children=dmc.Stack(
                    gap=6,
                    children=[
                        dmc.Group(
                            justify="space-between",
                            align="center",
                            wrap="wrap",
                            gap=6,
                            children=[
                                dmc.Group(
                                    gap=4,
                                    wrap="wrap",
                                    children=[
                                        dmc.Button(
                                            "MS Teams Adaptive Card",
                                            id="wpm-preset-teams-btn",
                                            leftSection=DashIconify(icon="lucide:layout-template", width=13),
                                            variant="light",
                                            color="primary",
                                            size="compact-xs",
                                            radius="sm",
                                        ),
                                        dmc.Button(
                                            "Slack Block Kit",
                                            id="wpm-preset-slack-btn",
                                            leftSection=DashIconify(icon="lucide:hash", width=13),
                                            variant="light",
                                            color="primary",
                                            size="compact-xs",
                                            radius="sm",
                                        ),
                                        dmc.Button(
                                            "ERP JSON phẳng",
                                            id="wpm-preset-erp-btn",
                                            leftSection=DashIconify(icon="lucide:braces", width=13),
                                            variant="light",
                                            color="primary",
                                            size="compact-xs",
                                            radius="sm",
                                        ),
                                    ],
                                ),
                                button_subtle(
                                    "Nhập JSON mẫu",
                                    id="wpm-import-toggle-btn",
                                    icon="lucide:file-code",
                                    color="primary",
                                    size="compact-xs",
                                    style={"whiteSpace": "nowrap"},
                                ),
                            ],
                        ),
                        dmc.Group(
                            justify="space-between",
                            align="center",
                            wrap="wrap",
                            gap=8,
                            children=[
                                dmc.SegmentedControl(
                                    id="wpm-mode-segmented",
                                    value="visual",
                                    size="xs",
                                    data=[
                                        {"value": "visual", "label": "Trực quan"},
                                        {"value": "code", "label": "Mã JSON"},
                                    ],
                                ),
                                dmc.Text("Cấu trúc JSON đích", size="xs", c="dimmed", fw=600),
                            ],
                        ),
                        html.Div(id="wpm-tree-parse-notice", className="wpm-parse-notice wpm-hidden"),
                    ],
                ),
            ),
            html.Div(
                id="wpm-import-panel",
                className=_IMPORT_PANEL_HIDDEN_CLS,
                children=dmc.Stack(
                    gap=6,
                    children=[
                        dmc.Textarea(
                            id="wpm-import-input",
                            label="JSON mẫu của hệ thống đích",
                            placeholder="Dán đối tượng hoặc mảng JSON mẫu...",
                            autosize=False,
                            minRows=3,
                            maxRows=5,
                            size="xs",
                            className="ig-mono",
                        ),
                        html.Div(id="wpm-import-error"),
                        dmc.Group(
                            justify="flex-end",
                            gap=6,
                            children=[
                                button_subtle("Đóng", id="wpm-import-close-btn", size="xs"),
                                button_primary(
                                    "Dựng cây từ JSON mẫu",
                                    id="wpm-import-apply-btn",
                                    icon="lucide:wand-sparkles",
                                    size="xs",
                                ),
                            ],
                        ),
                    ],
                ),
            ),
            html.Div(id="wpm-tree-editor-host", className="wpm-col-scroll"),
            html.Div(
                id="wpm-code-editor-wrap",
                className="wpm-col-scroll wpm-code-wrap wpm-hidden",
                children=dcc.Textarea(
                    id="wpm-raw-json-input",
                    className="wpm-code-textarea",
                    spellCheck=False,
                ),
            ),
        ],
    )

    right_column = html.Div(
        id="wpm-col-right",
        className="wpm-col-card",
        children=[
            html.Div(
                className="wpm-col-header",
                children=dmc.Group(
                    justify="space-between",
                    align="center",
                    wrap="wrap",
                    gap=6,
                    children=[
                        dmc.Group(
                            gap=6,
                            align="center",
                            children=[
                                DashIconify(icon="lucide:eye", width=15),
                                dmc.Text("Xem trước trực tiếp", size="xs", fw=700),
                                dmc.Badge(
                                    "Hợp lệ",
                                    id="wpm-preview-status-badge",
                                    size="xs",
                                    variant="light",
                                    color="teal",
                                ),
                            ],
                        ),
                        button_subtle(
                            "Sao chép JSON",
                            id="wpm-copy-preview-btn",
                            icon="lucide:copy",
                            size="compact-xs",
                            style={"whiteSpace": "nowrap"},
                        ),
                    ],
                ),
            ),
            html.Div(id="wpm-preview-error-slot"),
            html.Div(
                id="wpm-col-right-scroll",
                className="wpm-col-scroll",
                children=html.Pre("{}", id="wpm-live-preview-pre", className="wpm-preview-pre"),
            ),
        ],
    )

    modal_content = html.Div(
        id="wpm-modal-root",
        className="wpm-root",
        children=[
            html.Div(
                className="wpm-grid-3col",
                children=[left_column, middle_column, right_column],
            ),
            html.Div(
                className="wpm-footer",
                children=[
                    dmc.Text(
                        "Kéo trường từ cột trái thả vào ô giá trị ở cột giữa hoặc nhấn dấu cộng để chèn nhanh.",
                        size="xs",
                        c="dimmed",
                    ),
                    dmc.Group(
                        gap=8,
                        children=[
                            button_subtle("Hủy", id="wpm-cancel-btn", size="xs"),
                            button_primary(
                                "Áp dụng & Lưu",
                                id="wpm-apply-btn",
                                icon="lucide:check",
                                size="xs",
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    return html.Div(
        id="wpm-container",
        children=[
            dcc.Store(id="wpm-context-store", data=None),
            dcc.Store(id="wpm-sync-template-store", data=None),
            dcc.Store(id="wpm-latest-template-store", data=None),
            dcc.Store(id="wpm-imported-store", data=None),
            dcc.Store(id="wpm-copy-done-store", data=None),
            html.Div(id="wpm-init-js-sink", className="wpm-hidden"),
            html.Div(id="wpm-preset-js-sink", className="wpm-hidden"),
            html.Div(id="wpm-mode-js-sink", className="wpm-hidden"),
            html.Div(id="wpm-import-js-sink", className="wpm-hidden"),
            html.Div(id="wpm-search-js-sink", className="wpm-hidden"),
            dmc.Modal(
                id="wpm-modal",
                title="Trình thiết kế Mapping kéo thả Field → JSON",
                size="94vw",
                centered=True,
                opened=False,
                closeOnClickOutside=False,
                padding="sm",
                children=modal_content,
            ),
        ],
    )


# ─── Server Callbacks ────────────────────────────────────────────────────────


@callback(
    Output("wpm-modal", "opened", allow_duplicate=True),
    Output("wpm-event-select", "data"),
    Output("wpm-event-select", "value"),
    Output("wpm-context-store", "data"),
    Output("wpm-mode-segmented", "value", allow_duplicate=True),
    Output("wpm-raw-json-input", "value", allow_duplicate=True),
    Output("wpm-live-preview-pre", "children", allow_duplicate=True),
    Output("wpm-preview-error-slot", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "color", allow_duplicate=True),
    Output("wpm-source-search", "value"),
    Output("wpm-import-panel", "className", allow_duplicate=True),
    Output("wpm-import-error", "children", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("wpm-sync-template-store", "data", allow_duplicate=True),
    Output("wpm-latest-template-store", "data", allow_duplicate=True),
    Input("ig-out-open-mapper-btn", "n_clicks"),
    Input("wpm-event-select", "value"),
    Input("wpm-cancel-btn", "n_clicks"),
    State("ig-out-payload-template", "value"),
    State("ig-out-events", "value"),
    State("wpm-modal", "opened"),
    State("wpm-context-store", "data"),
    State("wpm-raw-json-input", "value"),
    State("wpm-sync-template-store", "data"),
    State("wpm-latest-template-store", "data"),
    State("wpm-mode-segmented", "value"),
    prevent_initial_call=True,
)
def handle_wpm_open_or_event_change(
    open_clicks: int | None,
    selected_event: str | None,
    cancel_clicks: int | None,
    form_payload_tpl: str | None,
    form_selected_events: list[str] | None,
    modal_opened: bool | None,
    prev_ctx: dict[str, Any] | None,
    raw_json_val: str | None,
    sync_data: dict[str, Any] | None,
    latest_data: dict[str, Any] | None = None,
    cur_mode: str | None = None,
) -> tuple[Any, ...]:
    """Mở Modal thiết kế JSON, đổi sự kiện mẫu (giữ nguyên mẫu đang soạn) hoặc đóng Modal."""
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return (dash.no_update,) * 16
    trig = ctx_dash.triggered_id

    if trig == "wpm-cancel-btn":
        if not cancel_clicks:
            return (dash.no_update,) * 16
        return (False,) + (dash.no_update,) * 13 + (None, None)

    prev_seq = int(prev_ctx.get("_seq", 0)) if isinstance(prev_ctx, dict) else 0
    next_seq = prev_seq + 1

    if trig == "ig-out-open-mapper-btn":
        if not open_clicks:
            return (dash.no_update,) * 16
        ctx = get_current_ctx()
        if ctx is None:
            return (dash.no_update,) * 13 + (
                [toast_error("Phiên đăng nhập đã hết hạn.")],
                dash.no_update,
                dash.no_update,
            )

        default_ev = next(
            (str(ev).strip().upper() for ev in (form_selected_events or []) if str(ev or "").strip()),
            "INGEST_COMPLETED",
        )
        res = get_webhook_mapper_context(
            ctx,
            sample_event_type=default_ev,
            payload_template=form_payload_tpl,
        )
        if not res.ok or not res.data:
            err_msg = _sanitize_ui_text(res.message, "Không thể mở trình thiết kế JSON.")
            return (dash.no_update,) * 13 + (
                [toast_error(err_msg, title="Lỗi khởi tạo")],
                dash.no_update,
                dash.no_update,
            )

        d = res.data
        resolved_ev = str(d.get("sample_event_type") or default_ev).strip().upper()
        ev_options = build_mapper_event_options([resolved_ev, *(form_selected_events or [])])
        init_mode = "code" if d.get("parse_error") else "visual"
        ctx_payload: dict[str, Any] = {
            **d,
            "_seq": next_seq,
            "preserve_template_on_event_change": False,
        }

        preview_err = d.get("preview_error")
        if preview_err:
            pre_text: Any = "{}"
            err_slot: Any = _render_preview_error_alert(str(preview_err))
            badge_lbl = "Lỗi cú pháp"
            badge_col = "red"
        else:
            pre_text = str(d.get("preview_json") or "{}")
            err_slot = None
            badge_lbl = "Hợp lệ"
            badge_col = "teal"

        return (
            True,
            ev_options,
            resolved_ev,
            ctx_payload,
            init_mode,
            str(d.get("initial_template") or ""),
            pre_text,
            err_slot,
            badge_lbl,
            badge_col,
            "",
            _IMPORT_PANEL_HIDDEN_CLS,
            None,
            dash.no_update,
            None,
            None,
        )

    if trig == "wpm-event-select":
        if not modal_opened or not selected_event or not str(selected_event).strip():
            return (dash.no_update,) * 16
        norm_ev = str(selected_event).strip().upper()
        if isinstance(prev_ctx, dict) and str(prev_ctx.get("sample_event_type") or "").strip().upper() == norm_ev:
            return (dash.no_update,) * 16

        ctx = get_current_ctx()
        if ctx is None:
            return (dash.no_update,) * 13 + (
                [toast_error("Phiên đăng nhập đã hết hạn.")],
                dash.no_update,
                dash.no_update,
            )

        working_tpl = _resolve_working_template(
            raw_json_val,
            sync_data,
            prev_ctx,
            form_payload_tpl,
            latest_data=latest_data,
            cur_mode=cur_mode,
        )
        res = get_webhook_mapper_context(
            ctx,
            sample_event_type=norm_ev,
            payload_template=working_tpl,
            fallback_to_default=False,
        )
        if not res.ok or not res.data:
            err_msg = _sanitize_ui_text(res.message, "Không thể nạp dữ liệu mẫu cho sự kiện đã chọn.")
            return (dash.no_update,) * 13 + (
                [toast_error(err_msg, title="Lỗi tải sự kiện mẫu")],
                dash.no_update,
                dash.no_update,
            )

        d = res.data
        ctx_payload = {
            **d,
            "_seq": next_seq,
            "preserve_template_on_event_change": True,
        }
        preview_err = d.get("preview_error")
        if preview_err:
            pre_text = dash.no_update
            err_slot = _render_preview_error_alert(str(preview_err))
            badge_lbl = "Lỗi cú pháp"
            badge_col = "red"
        else:
            pre_text = str(d.get("preview_json") or "{}")
            err_slot = None
            badge_lbl = "Hợp lệ"
            badge_col = "teal"

        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            ctx_payload,
            dash.no_update,
            dash.no_update,
            pre_text,
            err_slot,
            badge_lbl,
            badge_col,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    return (dash.no_update,) * 16


@callback(
    Output("wpm-live-preview-pre", "children", allow_duplicate=True),
    Output("wpm-preview-error-slot", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "color", allow_duplicate=True),
    Input("wpm-sync-template-store", "data"),
    State("wpm-event-select", "value"),
    State("wpm-modal", "opened"),
    prevent_initial_call=True,
)
def handle_wpm_live_preview(
    sync_data: dict[str, Any] | None,
    sample_event_type: str | None,
    modal_opened: bool | None = True,
) -> tuple[Any, Any, Any, Any]:
    """Cập nhật cột Xem trước trực tiếp mỗi khi cây trực quan hoặc Mã JSON thay đổi."""
    if not modal_opened or not isinstance(sync_data, dict) or "template" not in sync_data:
        return (dash.no_update,) * 4

    ctx = get_current_ctx()
    if ctx is None:
        return (
            dash.no_update,
            _render_preview_error_alert("Phiên đăng nhập đã hết hạn."),
            "Lỗi xác thực",
            "red",
        )

    compile_err = str(sync_data.get("compile_error") or "").strip()
    sync_mode = str(sync_data.get("mode") or "visual").strip().lower()
    if compile_err and sync_mode != "code":
        return (
            dash.no_update,
            _render_preview_error_alert(compile_err),
            "Lỗi cú pháp",
            "red",
        )

    tpl = str(sync_data.get("template") or "")
    ev = str(sample_event_type or "INGEST_COMPLETED").strip().upper() or "INGEST_COMPLETED"
    res = preview_outbound_payload(
        ctx,
        payload_mode="CUSTOM_JSON",
        payload_template=tpl,
        sample_event_type=ev,
    )
    if not res.ok or not res.data:
        err_msg = _sanitize_ui_text(res.message, "Cú pháp mẫu JSON chưa hợp lệ.")
        return (
            dash.no_update,
            _render_preview_error_alert(err_msg),
            "Lỗi cú pháp",
            "red",
        )

    return (
        str(res.data.get("json_text") or "{}"),
        None,
        "Hợp lệ",
        "teal",
    )


@callback(
    Output("wpm-imported-store", "data"),
    Output("wpm-raw-json-input", "value", allow_duplicate=True),
    Output("wpm-live-preview-pre", "children", allow_duplicate=True),
    Output("wpm-preview-error-slot", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "color", allow_duplicate=True),
    Output("wpm-import-panel", "className", allow_duplicate=True),
    Output("wpm-import-error", "children", allow_duplicate=True),
    Output("wpm-import-input", "value", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("wpm-sync-template-store", "data", allow_duplicate=True),
    Output("wpm-latest-template-store", "data", allow_duplicate=True),
    Input("wpm-import-apply-btn", "n_clicks"),
    State("wpm-import-input", "value"),
    State("wpm-event-select", "value"),
    prevent_initial_call=True,
)
def handle_wpm_import_sample(
    n_clicks: int | None,
    raw_sample: str | None,
    sample_event_type: str | None,
) -> tuple[Any, ...]:
    """Chuyển đổi JSON mẫu của hệ thống đối tác sang cây trực quan và cập nhật bản xem trước."""
    if not n_clicks:
        return (dash.no_update,) * 12

    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 7 + (
            _render_import_error_alert("Phiên đăng nhập đã hết hạn."),
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    ev = str(sample_event_type or "INGEST_COMPLETED").strip().upper() or "INGEST_COMPLETED"
    res = import_webhook_mapper_sample(
        ctx,
        sample_json_text=str(raw_sample or ""),
        sample_event_type=ev,
    )
    if not res.ok or not res.data:
        err_msg = _sanitize_ui_text(res.message, "Cú pháp JSON mẫu không hợp lệ.")
        return (dash.no_update,) * 7 + (
            _render_import_error_alert(err_msg),
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    d = res.data
    tpl = str(d.get("template") or "")
    ts_now = time.time_ns()
    imported_payload = {
        "tree": d["tree"],
        "template": tpl,
        "_ts": ts_now,
    }
    latest_payload = {
        "template": tpl,
        "mode": "visual",
        "compile_error": None,
        "_ts": ts_now,
    }
    return (
        imported_payload,
        tpl,
        str(d.get("preview_json") or "{}"),
        None,
        "Hợp lệ",
        "teal",
        _IMPORT_PANEL_HIDDEN_CLS,
        None,
        "",
        [
            toast_success(
                "Đã dựng cây JSON trực quan từ dữ liệu mẫu của hệ thống đích.",
                title="Đã nhập JSON mẫu",
            )
        ],
        None,
        latest_payload,
    )


@callback(
    Output("ig-out-payload-template", "value", allow_duplicate=True),
    Output("wpm-modal", "opened", allow_duplicate=True),
    Output("wpm-live-preview-pre", "children", allow_duplicate=True),
    Output("wpm-preview-error-slot", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "children", allow_duplicate=True),
    Output("wpm-preview-status-badge", "color", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("ig-out-payload-mode", "value", allow_duplicate=True),
    Output("ig-out-row-version", "data", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Input("wpm-apply-btn", "n_clicks"),
    State("wpm-raw-json-input", "value"),
    State("wpm-sync-template-store", "data"),
    State("wpm-context-store", "data"),
    State("wpm-event-select", "value"),
    State("wpm-mode-segmented", "value"),
    State("wpm-latest-template-store", "data"),
    State("ig-out-selected-id", "data"),
    State("ig-out-row-version", "data"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_wpm_apply_to_form(
    n_clicks: int | None,
    raw_json_val: str | None,
    sync_data: dict[str, Any] | None,
    prev_ctx: dict[str, Any] | None,
    sample_event_type: str | None,
    cur_mode: str | None = None,
    latest_data: dict[str, Any] | None = None,
    selected_sub_id: int | str | None = None,
    row_version: int | str | None = None,
    refresh_seq: int | None = None,
) -> tuple[Any, ...]:
    """Xác thực mẫu JSON mới nhất, đẩy về biểu mẫu và lưu thẳng xuống DB khi đang sửa bản ghi có sẵn."""
    if not n_clicks:
        return (dash.no_update,) * 10

    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 6 + (
            [toast_error("Phiên đăng nhập đã hết hạn.")],
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    eff_mode = str(
        cur_mode
        or (latest_data.get("mode") if isinstance(latest_data, dict) else None)
        or (sync_data.get("mode") if isinstance(sync_data, dict) else None)
        or "visual"
    ).strip().lower()
    if eff_mode != "code":
        latest_err = str(latest_data.get("compile_error") or "").strip() if isinstance(latest_data, dict) else ""
        sync_err = str(sync_data.get("compile_error") or "").strip() if isinstance(sync_data, dict) else ""
        latest_ts = int(latest_data.get("_ts") or 0) if isinstance(latest_data, dict) else 0
        sync_ts = int(sync_data.get("_ts") or 0) if isinstance(sync_data, dict) else 0
        compile_err = latest_err or (
            "" if (isinstance(latest_data, dict) and latest_ts > sync_ts) else sync_err
        )
        if compile_err:
            err_msg = _sanitize_ui_text(compile_err, "Cây JSON trực quan đang có lỗi, chưa thể áp dụng.")
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                _render_preview_error_alert(err_msg),
                "Lỗi cú pháp",
                "red",
                [toast_error(err_msg, title="Chưa thể áp dụng mẫu JSON")],
                dash.no_update,
                dash.no_update,
                dash.no_update,
            )

    tpl = _resolve_working_template(
        raw_json_val,
        sync_data,
        prev_ctx,
        None,
        latest_data=latest_data,
        cur_mode=cur_mode,
    )
    ev = str(sample_event_type or "INGEST_COMPLETED").strip().upper() or "INGEST_COMPLETED"
    res = preview_outbound_payload(
        ctx,
        payload_mode="CUSTOM_JSON",
        payload_template=tpl,
        sample_event_type=ev,
    )
    if not res.ok or not res.data:
        err_msg = _sanitize_ui_text(res.message, "Mẫu JSON hiện có lỗi cú pháp, chưa thể áp dụng.")
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            _render_preview_error_alert(err_msg),
            "Lỗi cú pháp",
            "red",
            [toast_error(err_msg, title="Chưa thể áp dụng mẫu JSON")],
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    sub_id_int: int | None = None
    if selected_sub_id is not None and not isinstance(selected_sub_id, bool):
        raw_sid = str(selected_sub_id).strip()
        if raw_sid:
            try:
                sub_id_int = int(raw_sid)
            except ValueError:
                sub_id_int = None

    if sub_id_int is not None:
        rv_int: int | None = None
        if row_version is not None and not isinstance(row_version, bool):
            raw_rv = str(row_version).strip()
            if raw_rv:
                try:
                    rv_int = int(raw_rv)
                except ValueError:
                    rv_int = None

        upd_res = update_webhook_subscription(
            ctx,
            sub_id_int,
            {
                "payload_mode": "CUSTOM_JSON",
                "payload_template": tpl,
                "row_version": rv_int,
            },
        )
        if not upd_res.ok or not upd_res.data:
            err_msg = _sanitize_ui_text(upd_res.message, "Không thể lưu mẫu JSON vào cơ sở dữ liệu.")
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                _render_preview_error_alert(err_msg),
                "Lỗi lưu DB",
                "red",
                [toast_error(err_msg, title="Chưa thể lưu mẫu JSON")],
                dash.no_update,
                dash.no_update,
                dash.no_update,
            )

        next_rv = int(upd_res.data.get("row_version") or ((rv_int or 1) + 1))
        next_seq = int(refresh_seq or 0) + 1
        return (
            tpl,
            False,
            str(res.data.get("json_text") or "{}"),
            None,
            "Hợp lệ",
            "teal",
            [
                toast_success(
                    "Đã áp dụng và lưu mẫu JSON tùy chỉnh vào cơ sở dữ liệu.",
                    title="Đã lưu mẫu JSON",
                )
            ],
            "CUSTOM_JSON",
            next_rv,
            next_seq,
        )

    return (
        tpl,
        False,
        str(res.data.get("json_text") or "{}"),
        None,
        "Hợp lệ",
        "teal",
        [
            toast_success(
                "Đã áp dụng mẫu JSON vào biểu mẫu. Nhấn Lưu đăng ký để tạo mới vào cơ sở dữ liệu.",
                title="Đã áp dụng mẫu JSON",
            )
        ],
        "CUSTOM_JSON",
        dash.no_update,
        dash.no_update,
    )


@callback(
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("wpm-copy-done-store", "data"),
    prevent_initial_call=True,
)
def handle_wpm_copy_toast(copy_data: dict[str, Any] | None) -> Any:
    """Hiển thị thông báo sau khi sao chép JSON xem trước vào bộ nhớ tạm."""
    if isinstance(copy_data, dict) and copy_data.get("copied"):
        return [toast_success("Đã sao chép JSON xem trước vào bộ nhớ tạm.", title="Đã sao chép")]
    return dash.no_update


# ─── Clientside Callbacks (kết nối window.ReconWebhookMapper) ────────────────


clientside_callback(
    """
    function(ctxData) {
        if (!ctxData) return window.dash_clientside.no_update;
        function tryInit(attempt) {
            if (window.ReconWebhookMapper && typeof window.ReconWebhookMapper.initContext === "function") {
                window.ReconWebhookMapper.initContext(ctxData);
                return;
            }
            if (attempt < 20) {
                setTimeout(function() { tryInit(attempt + 1); }, 30);
            }
        }
        tryInit(0);
        return String(ctxData._seq || Date.now());
    }
    """,
    Output("wpm-init-js-sink", "children"),
    Input("wpm-context-store", "data"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(teamsClicks, slackClicks, erpClicks) {
        var ctx = window.dash_clientside && window.dash_clientside.callback_context;
        var triggered = (ctx && ctx.triggered) ? ctx.triggered : [];
        if (!triggered.length || !triggered[0].value) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var propId = String(triggered[0].prop_id || "");
        var presetKey = null;
        if (propId.indexOf("wpm-preset-teams-btn") === 0 && teamsClicks) {
            presetKey = "TEAMS_ADAPTIVE_CARD";
        } else if (propId.indexOf("wpm-preset-slack-btn") === 0 && slackClicks) {
            presetKey = "SLACK_BLOCK_KIT";
        } else if (propId.indexOf("wpm-preset-erp-btn") === 0 && erpClicks) {
            presetKey = "ERP_FLAT_JSON";
        }
        if (!presetKey || !window.ReconWebhookMapper || typeof window.ReconWebhookMapper.applyPreset !== "function") {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var res = window.ReconWebhookMapper.applyPreset(presetKey);
        if (!res || !res.ok) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        return [presetKey + ":" + Date.now(), "visual"];
    }
    """,
    Output("wpm-preset-js-sink", "children"),
    Output("wpm-mode-segmented", "value", allow_duplicate=True),
    Input("wpm-preset-teams-btn", "n_clicks"),
    Input("wpm-preset-slack-btn", "n_clicks"),
    Input("wpm-preset-erp-btn", "n_clicks"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(importedData) {
        if (!importedData || !importedData.tree) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        if (!window.ReconWebhookMapper || typeof window.ReconWebhookMapper.applyImportedTree !== "function") {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var res = window.ReconWebhookMapper.applyImportedTree(importedData.tree, importedData.template || "");
        if (!res || !res.ok) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        return [String(importedData._ts || Date.now()), "visual"];
    }
    """,
    Output("wpm-import-js-sink", "children"),
    Output("wpm-mode-segmented", "value", allow_duplicate=True),
    Input("wpm-imported-store", "data"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(modeVal, modalOpened) {
        if (!modalOpened || !modeVal) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var modalRoot = document.getElementById("wpm-modal-root");
        if (!modalRoot || !modalRoot.getAttribute("data-wpm-mode")) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        if (!window.ReconWebhookMapper || typeof window.ReconWebhookMapper.setMode !== "function") {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var targetMode = modeVal === "code" ? "code" : "visual";
        var curState = typeof window.ReconWebhookMapper.getState === "function"
            ? window.ReconWebhookMapper.getState()
            : null;
        if (curState && curState.mode === targetMode) {
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }
        var res = window.ReconWebhookMapper.setMode(targetMode);
        if (res && !res.ok && res.mode && res.mode !== targetMode) {
            return [res.mode + ":err:" + Date.now(), res.mode];
        }
        return [targetMode + ":" + Date.now(), window.dash_clientside.no_update];
    }
    """,
    Output("wpm-mode-js-sink", "children"),
    Output("wpm-mode-segmented", "value", allow_duplicate=True),
    Input("wpm-mode-segmented", "value"),
    State("wpm-modal", "opened"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(queryText) {
        if (window.ReconWebhookMapper && typeof window.ReconWebhookMapper.filterSourceTree === "function") {
            window.ReconWebhookMapper.filterSourceTree(queryText || "");
        }
        return String(queryText || "");
    }
    """,
    Output("wpm-search-js-sink", "children"),
    Input("wpm-source-search", "value"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(nClicks) {
        if (!nClicks) return window.dash_clientside.no_update;
        if (window.ReconWebhookMapper && typeof window.ReconWebhookMapper.copyPreviewText === "function") {
            return window.ReconWebhookMapper.copyPreviewText();
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("wpm-copy-done-store", "data"),
    Input("wpm-copy-preview-btn", "n_clicks"),
    prevent_initial_call=True,
)


clientside_callback(
    f"""
    function(toggleClicks, closeClicks, curCls) {{
        var ctx = window.dash_clientside && window.dash_clientside.callback_context;
        var triggered = (ctx && ctx.triggered) ? ctx.triggered : [];
        if (!triggered.length || !triggered[0].value) {{
            return [window.dash_clientside.no_update, window.dash_clientside.no_update];
        }}
        var propId = String(triggered[0].prop_id || "");
        if (propId.indexOf("wpm-import-close-btn") === 0 && closeClicks) {{
            return ["{_IMPORT_PANEL_HIDDEN_CLS}", null];
        }}
        if (propId.indexOf("wpm-import-toggle-btn") === 0 && toggleClicks) {{
            var cls = String(curCls || "");
            if (cls.indexOf("wpm-hidden") !== -1) {{
                return ["{_IMPORT_PANEL_SHOWN_CLS}", null];
            }}
            return ["{_IMPORT_PANEL_HIDDEN_CLS}", null];
        }}
        return [window.dash_clientside.no_update, window.dash_clientside.no_update];
    }}
    """,
    Output("wpm-import-panel", "className", allow_duplicate=True),
    Output("wpm-import-error", "children", allow_duplicate=True),
    Input("wpm-import-toggle-btn", "n_clicks"),
    Input("wpm-import-close-btn", "n_clicks"),
    State("wpm-import-panel", "className"),
    prevent_initial_call=True,
)
