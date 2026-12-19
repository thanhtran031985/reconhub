"""Trình thiết kế Mapping & Validate kéo-thả 3 cột cho Inbound Data API (Task 1017 — Bước 4).

Kiến trúc chuẩn Task 126 (`webhook_payload_mapper`):
- Component độc lập trong ``app/ui/components/`` (không import ``app/ui/pages/*`` theo ``UI-001``).
- Modal toàn khung ``size="95%"``, 0 ID hậu tố ``-body`` (``CAND-UI-004``), 100% design tokens
  từ ``app/ui/assets/inbound_visual_mapper.css``, 3 cột cuộn dọc độc lập ``minmax(0, 1fr)`` (``UI-010``).
- Tương tác kéo-thả, thêm/sửa/xóa đa rule theo field và cấu hình 6 nguồn chạy pure DOM clientside
  qua ``window.ReconInboundMapper`` (0 ``innerHTML`` chống XSS, 0 vòng lặp ``ALL`` theo ``UI-012`` / ``UI-015``).
- Live Preview ở Cột phải luôn gọi server-side ``preview_inbound_visual_mapper`` (RBAC + AST + 0 commit DB)
  và nút **Áp dụng** đồng bộ 0ms về draft stores trên ``/inbound-apis`` (``UI-011``).
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, dcc, html, no_update
from dash_iconify import DashIconify
from pydantic import ValidationError

from app.core.session import get_current_ctx
from app.schemas.inbound_api import (
    InboundApiTargetIn,
    PayloadValidationConfig,
    PostActionConfig,
    parse_field_mapping_spec,
)
from app.services.inbound_api import preview_inbound_visual_mapper, update_inbound_api
from app.services.inbound_api_blueprints import get_sample_payloads_for_api
from app.services.perm import has_role
from app.ui.components.inbound_api_builders import _clean_text, _format_json_block, _render_validation_error_rows
from app.ui.components.notification import toast_error, toast_success

_PREVIEW_METHOD_OPTIONS = [
    {"value": "POST", "label": "POST"},
    {"value": "PUT", "label": "PUT"},
    {"value": "DELETE", "label": "DELETE"},
]


def _strip_api_secrets_local(data: Mapping[str, Any]) -> dict[str, Any]:
    """Loại bỏ các khóa bí mật nếu có trước khi đồng bộ về dcc.Store (UI-001 độc lập pages)."""
    cleaned: dict[str, Any] = {}
    for raw_k, val in data.items():
        k = str(raw_k)
        kl = k.lower()
        if kl.endswith("_enc") or kl.startswith("plain_"):
            continue
        if kl in {"secret", "client_secret", "api_secret", "password", "access_token", "token"}:
            continue
        if ("secret" in kl or "password" in kl) and not kl.startswith("has_"):
            continue
        if isinstance(val, Mapping):
            cleaned[k] = _strip_api_secrets_local(val)
        elif isinstance(val, list):
            cleaned[k] = [_strip_api_secrets_local(item) if isinstance(item, Mapping) else item for item in val]
        else:
            cleaned[k] = val
    return cleaned


def _format_pydantic_validation_error(exc: ValidationError) -> str:
    errs = exc.errors()
    if not errs:
        return "Cấu hình Mapping hoặc Validate chưa hợp lệ."
    first = errs[0]
    loc = ".".join(str(x) for x in first.get("loc", ()))
    msg = _clean_text(first.get("msg") or "Giá trị không hợp lệ")
    return f"{loc}: {msg}" if loc else msg


def render_visual_mapper_preview_panel(
    preview: Mapping[str, Any] | None,
    *,
    error_message: str | None = None,
) -> html.Div:
    """Render kết quả Live Preview ở Cột phải (HỢP LỆ / N LỖI 422 / XUNG ĐỘT 409 + Master & Detail)."""
    if error_message:
        return html.Div(
            className="ivm-preview-card",
            children=[
                dmc.Badge(
                    "Lỗi cấu hình / JSON",
                    id="ivm-preview-status-badge",
                    color="crit",
                    variant="light",
                    size="sm",
                    leftSection=DashIconify(icon="lucide:x-circle", width=13),
                ),
                dmc.Text(_clean_text(error_message), size="xs", c="red"),
            ],
        )

    if not isinstance(preview, Mapping):
        return html.Div(
            className="ivm-preview-card",
            children=dmc.Text(
                "Chọn hoặc dán JSON mẫu ở tab 1. Chọn JSON mẫu để xem trước kết quả Validate và dữ liệu ánh xạ Master–Detail.",
                size="xs",
                c="dimmed",
            ),
        )

    val_errors = list(preview.get("validation_errors") or [])
    tot_conflict = int(preview.get("total_would_conflict") or 0)
    is_valid = bool(preview.get("valid", False))
    targets = list(preview.get("targets") or [])

    if is_valid:
        status_badge = dmc.Badge(
            "HỢP LỆ",
            id="ivm-preview-status-badge",
            color="ok",
            variant="light",
            size="sm",
            leftSection=DashIconify(icon="lucide:check-circle-2", width=13),
        )
    elif val_errors:
        status_badge = dmc.Badge(
            f"{len(val_errors)} LỖI 422",
            id="ivm-preview-status-badge",
            color="crit",
            variant="light",
            size="sm",
            leftSection=DashIconify(icon="lucide:alert-triangle", width=13),
        )
    else:
        status_badge = dmc.Badge(
            f"XUNG ĐỘT 409 ({tot_conflict})",
            id="ivm-preview-status-badge",
            color="warn",
            variant="light",
            size="sm",
            leftSection=DashIconify(icon="lucide:shield-alert", width=13),
        )

    summary_strip = dmc.Group(
        [
            status_badge,
            dmc.Badge(f"Thêm: {int(preview.get('total_would_insert') or 0)}", color="ok", variant="outline", size="xs"),
            dmc.Badge(f"Sửa: {int(preview.get('total_would_update') or 0)}", color="info", variant="outline", size="xs"),
            dmc.Badge(f"Xóa: {int(preview.get('total_would_delete') or 0)}", color="warn", variant="outline", size="xs"),
        ],
        gap="xs",
        wrap="wrap",
    )

    blocks: list[Any] = [html.Div(className="ivm-preview-card", children=[summary_strip])]

    if val_errors:
        blocks.append(
            html.Div(
                className="ivm-preview-card",
                children=[
                    dmc.Text(f"Chi tiết lỗi Validate ({len(val_errors)})", size="xs", fw=600, c="red"),
                    _render_validation_error_rows(val_errors),
                ],
            )
        )

    sim_resp = preview.get("simulated_response")
    if isinstance(sim_resp, Mapping):
        sim_st = int(sim_resp.get("http_status") or 200)
        sim_key = _clean_text(sim_resp.get("matched_key") or "")
        sim_hdrs = sim_resp.get("headers") if isinstance(sim_resp.get("headers"), Mapping) else {}
        sim_body = sim_resp.get("body")
        sim_st_color = "ok" if 200 <= sim_st < 300 else ("warn" if sim_st == 409 else "crit")
        sim_children: list[Any] = [
            dmc.Group(
                [
                    dmc.Text("Phản hồi HTTP mô phỏng", size="xs", fw=600),
                    dmc.Badge(f"HTTP {sim_st}", color=sim_st_color, variant="light", size="xs", className="ivm-mono"),
                    dmc.Badge(
                        f"Mẫu: {sim_key}" if sim_key else "Mặc định ReconHub",
                        color="primary" if sim_key else "off",
                        variant="outline",
                        size="xs",
                        className="ivm-mono",
                    ),
                ],
                gap="xs",
                wrap="wrap",
            )
        ]
        if sim_hdrs:
            hdr_badges = [
                dmc.Badge(f"{_clean_text(k)}: {_clean_text(v)}", color="info", variant="light", size="xs", className="ivm-mono")
                for k, v in list(sim_hdrs.items())[:8]
            ]
            sim_children.append(dmc.Group(hdr_badges, gap="xs", wrap="wrap"))
        sim_children.append(html.Pre(_format_json_block(sim_body), className="ivm-preview-pre"))
        blocks.append(html.Div(id="ivm-sim-response-card", className="ivm-preview-card", children=sim_children))

    target_cards: list[Any] = []
    for tgt in targets:
        if not isinstance(tgt, Mapping):
            continue
        t_name = _clean_text(tgt.get("target_name") or "Target")
        t_step = int(tgt.get("step_order") or 1)
        t_table = _clean_text(tgt.get("table_name") or "")
        t_action = _clean_text(tgt.get("write_action") or "")
        sample_rows = list(tgt.get("sample_rows") or [])
        conflicts = list(tgt.get("conflicts") or [])
        row_notes = list(tgt.get("row_notes") or [])

        header_row = dmc.Group(
            [
                dmc.Text(f"Bước {t_step}: {t_name}", size="xs", fw=600),
                dmc.Badge(t_table, color="info", variant="light", size="xs", className="ivm-mono") if t_table else None,
                dmc.Badge(t_action, color="off", variant="outline", size="xs", className="ivm-mono") if t_action else None,
                dmc.Badge(f"{len(sample_rows)} dòng", color="primary", variant="light", size="xs"),
            ],
            gap="xs",
            wrap="wrap",
        )

        card_children: list[Any] = [header_row]
        if conflicts:
            card_children.append(
                dmc.Text("Xung đột 409: " + "; ".join(_clean_text(c) for c in conflicts[:5]), size="xs", c="red")
            )

        note_badges: list[Any] = []
        for rn in row_notes[:5]:
            if not isinstance(rn, Mapping):
                continue
            sk = list(rn.get("skipped_cols") or [])
            if sk:
                note_badges.append(
                    dmc.Badge(
                        f"Dòng {int(rn.get('row_index', 0)) + 1} bỏ qua: {', '.join(str(x) for x in sk[:4])}",
                        color="warn",
                        variant="light",
                        size="xs",
                    )
                )
        if note_badges:
            card_children.append(dmc.Group(note_badges, gap="xs", wrap="wrap"))

        if sample_rows:
            card_children.append(
                html.Pre(
                    _format_json_block(sample_rows[:10]),
                    className="ivm-preview-pre",
                )
            )
        else:
            card_children.append(dmc.Text("Không có dòng dữ liệu nào được ghi ở bước này.", size="xs", c="dimmed"))

        target_cards.append(html.Div(className="ivm-preview-card", children=card_children))

    if target_cards:
        blocks.append(html.Div(className="ivm-preview-targets-grid", children=target_cards))

    return html.Div(blocks, id="ivm-preview-content-wrap")


def render_inbound_visual_mapper_modal() -> html.Div:
    """Dựng Modal thiết kế OIC Visual Mapper 3 tab + Popup Luật Master–Detail (size='95%', 0 ID hậu tố -body)."""
    tabs_bar = html.Div(
        id="ivm-main-tabs",
        className="ivm-tabs-bar",
        children=[
            html.Div(
                className="ivm-tabs-list",
                role="tablist",
                children=[
                    html.Button(
                        id="ivm-tab-btn-json",
                        type="button",
                        role="tab",
                        className="ivm-tab-btn",
                        children=[
                            DashIconify(icon="lucide:file-json", width=14),
                            html.Span("1. Chọn JSON mẫu"),
                        ],
                    ),
                    html.Button(
                        id="ivm-tab-btn-mapping",
                        type="button",
                        role="tab",
                        className="ivm-tab-btn ivm-tab-btn-active",
                        children=[
                            DashIconify(icon="lucide:git-compare", width=14),
                            html.Span("2. Mapping JSON & Dataset"),
                        ],
                    ),
                    html.Button(
                        id="ivm-tab-btn-preview",
                        type="button",
                        role="tab",
                        className="ivm-tab-btn",
                        children=[
                            DashIconify(icon="lucide:eye", width=14),
                            html.Span("3. Xem trước trực tiếp"),
                            html.Span(id="ivm-tab-preview-badge", className="ivm-badge ivm-badge-pill"),
                        ],
                    ),
                    html.Button(
                        id="ivm-tab-btn-response",
                        type="button",
                        role="tab",
                        className="ivm-tab-btn",
                        children=[
                            DashIconify(icon="lucide:send", width=14),
                            html.Span("4. Phản hồi (Response)"),
                            html.Span(id="ivm-tab-resp-badge", className="ivm-badge ivm-badge-pill ivm-badge-primary"),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="ivm-tabs-actions",
                children=[
                    html.Button(
                        id="ivm-btn-open-rules-popup",
                        type="button",
                        className="ivm-btn ivm-btn-xs ivm-btn-soft",
                        children=[
                            DashIconify(icon="lucide:shield-check", width=13),
                            html.Span("Luật Validate (0)", id="ivm-rules-total-label"),
                        ],
                    ),
                ],
            ),
        ],
    )

    # Tab 1: Chọn / Dán JSON mẫu
    tab_panel_json = html.Div(
        id="ivm-tab-panel-json",
        className="ivm-tab-panel",
        children=[html.Div(id="ivm-json-host", className="ivm-json-tab-grid")],
    )

    # Tab 2: Mapping JSON & Dataset — 3 Card (Cây JSON | SVG | Bảng Dataset | Cột đích đang chọn)
    left_col = html.Div(
        id="ivm-col-left",
        className="ivm-col-card",
        children=[
            html.Div(
                className="ivm-col-header",
                children=[
                    html.Div(
                        className="ivm-col-title-row",
                        children=[
                            html.Span(
                                className="ivm-col-title",
                                children=[
                                    DashIconify(icon="lucide:braces", width=15),
                                    html.Span("Nguồn: Cây Payload JSON"),
                                ],
                            ),
                            html.Button(
                                "Chọn JSON",
                                id="ivm-btn-goto-json",
                                type="button",
                                className="ivm-btn ivm-btn-xs",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                id="ivm-left-scroll",
                className="ivm-col-scroll",
                children=[html.Div(id="ivm-left-host")],
            ),
        ],
    )

    svg_gutter = html.Div(
        id="ivm-svg-gutter",
        className="ivm-svg-gutter",
    )

    mid_col = html.Div(
        id="ivm-col-mid",
        className="ivm-col-card",
        children=[
            html.Div(
                className="ivm-col-header",
                children=[
                    html.Div(
                        className="ivm-col-title-row",
                        children=[
                            html.Span(
                                className="ivm-col-title",
                                children=[
                                    DashIconify(icon="lucide:database", width=15),
                                    html.Span("Đích: Bảng Dataset Cha–Con"),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                id="ivm-mid-scroll",
                className="ivm-col-scroll",
                children=[html.Div(id="ivm-mid-host")],
            ),
        ],
    )

    oic_stage = html.Div(
        id="ivm-oic-stage",
        className="ivm-oic-stage",
        children=[
            left_col,
            svg_gutter,
            mid_col,
            html.Div(id="ivm-svg-host", className="ivm-svg-overlay"),
        ],
    )

    inspector_col = html.Div(
        id="ivm-col-inspector",
        className="ivm-col-card ivm-inspector-card",
        children=[
            html.Div(
                className="ivm-col-header",
                children=[
                    html.Div(
                        className="ivm-col-title-row",
                        children=[
                            html.Span(
                                className="ivm-col-title",
                                children=[
                                    DashIconify(icon="lucide:sliders-horizontal", width=15),
                                    html.Span("Cột đích đang chọn"),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                id="ivm-inspector-scroll",
                className="ivm-col-scroll",
                children=[html.Div(id="ivm-inspector-host")],
            ),
        ],
    )

    tab_panel_mapping = html.Div(
        id="ivm-tab-panel-mapping",
        className="ivm-tab-panel ivm-tab-panel-active",
        children=[
            html.Div(
                id="ivm-workspace",
                className="ivm-workspace",
                children=[oic_stage, inspector_col],
            ),
        ],
    )

    # Tab 3: Xem trước trực tiếp (Live Preview toàn khung)
    preview_card = html.Div(
        id="ivm-col-right",
        className="ivm-col-card ivm-preview-tab-card",
        children=[
            html.Div(
                className="ivm-col-header",
                children=[
                    html.Div(
                        className="ivm-col-title-row",
                        children=[
                            html.Span(
                                className="ivm-col-title",
                                children=[
                                    DashIconify(icon="lucide:eye", width=15),
                                    html.Span("Xem trước trực tiếp (Validate & Mô phỏng dữ liệu ghi)"),
                                ],
                            ),
                            dmc.Group(
                                [
                                    dmc.Select(
                                        id="ivm-preview-method",
                                        data=_PREVIEW_METHOD_OPTIONS,
                                        value="POST",
                                        allowDeselect=False,
                                        size="xs",
                                        w=92,
                                        **{"aria-label": "Phương thức xem trước"},
                                    ),
                                    dmc.Button(
                                        "Chạy thử",
                                        id="ivm-btn-run-preview",
                                        size="xs",
                                        variant="light",
                                        color="primary",
                                        leftSection=DashIconify(icon="lucide:play", width=12),
                                    ),
                                ],
                                gap="xs",
                                wrap="nowrap",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                id="ivm-right-scroll",
                className="ivm-col-scroll",
                children=[
                    dcc.Loading(
                        type="dot",
                        delay_show=250,
                        children=html.Div(
                            id="ivm-live-preview-slot",
                            children=render_visual_mapper_preview_panel(None),
                        ),
                    )
                ],
            ),
        ],
    )

    tab_panel_preview = html.Div(
        id="ivm-tab-panel-preview",
        className="ivm-tab-panel",
        children=[preview_card],
    )

    # Tab 4: Tùy biến phản hồi HTTP theo (Method × Outcome) dạng Master–Detail
    tab_panel_response = html.Div(
        id="ivm-tab-panel-response",
        className="ivm-tab-panel",
        children=[html.Div(id="ivm-response-host", className="ivm-resp-tab-grid")],
    )

    # Popup quản lý Luật Validate dạng Master–Detail (Pure DOM trong cùng modal để tránh xung đột FocusTrap)
    rules_overlay = html.Div(
        id="ivm-rules-overlay",
        className="ivm-rules-overlay",
        role="dialog",
        children=[
            html.Div(id="ivm-rules-dialog", className="ivm-rules-dialog"),
        ],
    )

    modal_content = html.Div(
        className="ivm-modal-root",
        children=[
            tabs_bar,
            html.Div(
                className="ivm-tabs-stage",
                children=[tab_panel_json, tab_panel_mapping, tab_panel_preview, tab_panel_response],
            ),
            rules_overlay,
            html.Div(
                className="ivm-footer",
                children=[
                    dmc.Text(
                        "Kéo-thả trường JSON sang cột DB để nối dây ánh xạ, chọn cột DB để cấu hình bên phải, bấm nút Luật để mở cửa sổ Master–Detail.",
                        size="xs",
                        c="dimmed",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Hủy",
                                id="ivm-btn-cancel",
                                size="xs",
                                variant="default",
                            ),
                            dmc.Button(
                                "Áp dụng & Lưu",
                                id="ivm-btn-apply",
                                size="xs",
                                color="primary",
                                leftSection=DashIconify(icon="lucide:check", width=13),
                            ),
                        ],
                        gap="xs",
                    ),
                ],
            ),
        ],
    )

    return html.Div(
        id="ivm-wrapper",
        children=[
            dcc.Store(id="ivm-init-store", data=None),
            dcc.Store(id="ivm-latest-draft-store", data=None),
            dcc.Store(id="ivm-preview-trigger-store", data=None),
            dcc.Store(id="ivm-noop-store", data=None),
            dmc.Modal(
                id="ivm-modal",
                title="Trình thiết kế Mapping & Validate (OIC Visual Mapper)",
                opened=False,
                size="95%",
                centered=True,
                closeOnClickOutside=False,
                children=[modal_content],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Callbacks: Mở Modal, Hydrate Clientside, Live Preview Server-side & Áp dụng
# ---------------------------------------------------------------------------


def cb_open_visual_mapper_modal(
    open_clicks: int | None,
    _target_clicks: list[int | None] | None,
    detail: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None,
    targets: Sequence[Mapping[str, Any]] | None,
    post_action: Mapping[str, Any] | None,
    meta: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    code_val: str | None,
    delete_policy_val: str | None,
    ev_col_val: str | None,
    action_mode_val: str | None,
    action_field_val: str | None,
    default_action_val: str | None,
) -> tuple[Any, Any, Any, Any]:
    trig = dash.ctx.triggered_id
    initial_idx = 0
    if isinstance(trig, dict):
        if trig.get("type") != "ia-mv-open-target-btn":
            return no_update, no_update, no_update, no_update
        trig_val = dash.ctx.triggered[0].get("value") if dash.ctx.triggered else None
        if not trig_val:
            return no_update, no_update, no_update, no_update
        try:
            initial_idx = max(0, int(trig.get("idx") or 0))
        except (TypeError, ValueError):
            initial_idx = 0
    elif trig == "ia-btn-open-visual-mapper":
        if not open_clicks:
            return no_update, no_update, no_update, no_update
    else:
        return no_update, no_update, no_update, no_update

    d = detail if isinstance(detail, Mapping) else {}
    can_edit = bool((perms or {}).get("can_edit", False))
    is_active = bool(d.get("is_active", False))
    locked = (not can_edit) or is_active

    api_code = str(code_val or d.get("code") or "PREVIEW").strip().upper() or "PREVIEW"
    presets = get_sample_payloads_for_api(api_code)
    default_sample = json.dumps(presets[0]["payload"], ensure_ascii=False, indent=2) if presets else "{}"

    t_list = [dict(t) for t in (targets or []) if isinstance(t, Mapping)]
    if t_list and initial_idx >= len(t_list):
        initial_idx = 0

    init_payload: dict[str, Any] = {
        "nonce": int(time.time() * 1000),
        "locked": locked,
        "api_code": api_code,
        "delete_policy": str(delete_policy_val or d.get("delete_policy") or "SOFT_DELETE"),
        "event_version_col": str(ev_col_val or d.get("event_version_col") or "").strip() or None,
        "action_mode_config": {
            "mode": str(action_mode_val or "PAYLOAD_FIELD"),
            "action_field": str(action_field_val or "action").strip() or "action",
            "default_action": str(default_action_val or "UPSERT"),
        },
        "rules": dict(rules) if isinstance(rules, Mapping) else {"records_path": "$", "fields": [], "conditional": [], "cross_field": [], "referential": []},
        "targets": t_list,
        "post_action": (
            dict(post_action)
            if isinstance(post_action, Mapping)
            else {
                "emit_outbound_event": True,
                "event_type": "INBOUND_API_APPLIED",
                "target_hooks": {},
                "response_templates": {},
            }
        ),
        "meta": dict(meta) if isinstance(meta, Mapping) else {"datasets": [], "lookup_types": [], "hooks": []},
        "presets": presets,
        "sample_json": default_sample,
        "http_method": "POST",
        "initial_target_idx": initial_idx,
    }
    return True, init_payload, locked, "POST"


# Tách callback tĩnh và callback pattern-matching ALL (CAND-UI-005)
@callback(
    Output("ivm-modal", "opened", allow_duplicate=True),
    Output("ivm-init-store", "data", allow_duplicate=True),
    Output("ivm-btn-apply", "disabled", allow_duplicate=True),
    Output("ivm-preview-method", "value", allow_duplicate=True),
    Input("ia-btn-open-visual-mapper", "n_clicks"),
    State("ia-selected-api-store", "data"),
    State("ia-rules-store", "data"),
    State("ia-targets-store", "data"),
    State("ia-post-action-store", "data"),
    State("ia-meta-store", "data"),
    State("ia-perms-store", "data"),
    State("ia-f-code", "value"),
    State("ia-f-delete-policy", "value"),
    State("ia-f-event-version-col", "value"),
    State("ia-f-action-mode", "value"),
    State("ia-f-action-field", "value"),
    State("ia-f-default-action", "value"),
    prevent_initial_call=True,
)
def _cb_open_visual_mapper_static(
    open_clicks: int | None,
    detail: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None,
    targets: Sequence[Mapping[str, Any]] | None,
    post_action: Mapping[str, Any] | None,
    meta: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    code_val: str | None,
    delete_policy_val: str | None,
    ev_col_val: str | None,
    action_mode_val: str | None,
    action_field_val: str | None,
    default_action_val: str | None,
) -> tuple[Any, Any, Any, Any]:
    return cb_open_visual_mapper_modal(
        open_clicks,
        None,
        detail,
        rules,
        targets,
        post_action,
        meta,
        perms,
        code_val,
        delete_policy_val,
        ev_col_val,
        action_mode_val,
        action_field_val,
        default_action_val,
    )


@callback(
    Output("ivm-modal", "opened", allow_duplicate=True),
    Output("ivm-init-store", "data", allow_duplicate=True),
    Output("ivm-btn-apply", "disabled", allow_duplicate=True),
    Output("ivm-preview-method", "value", allow_duplicate=True),
    Input({"type": "ia-mv-open-target-btn", "idx": ALL}, "n_clicks"),
    State("ia-selected-api-store", "data"),
    State("ia-rules-store", "data"),
    State("ia-targets-store", "data"),
    State("ia-post-action-store", "data"),
    State("ia-meta-store", "data"),
    State("ia-perms-store", "data"),
    State("ia-f-code", "value"),
    State("ia-f-delete-policy", "value"),
    State("ia-f-event-version-col", "value"),
    State("ia-f-action-mode", "value"),
    State("ia-f-action-field", "value"),
    State("ia-f-default-action", "value"),
    prevent_initial_call=True,
)
def _cb_open_visual_mapper_target(
    target_clicks: list[int | None] | None,
    detail: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None,
    targets: Sequence[Mapping[str, Any]] | None,
    post_action: Mapping[str, Any] | None,
    meta: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    code_val: str | None,
    delete_policy_val: str | None,
    ev_col_val: str | None,
    action_mode_val: str | None,
    action_field_val: str | None,
    default_action_val: str | None,
) -> tuple[Any, Any, Any, Any]:
    return cb_open_visual_mapper_modal(
        None,
        target_clicks,
        detail,
        rules,
        targets,
        post_action,
        meta,
        perms,
        code_val,
        delete_policy_val,
        ev_col_val,
        action_mode_val,
        action_field_val,
        default_action_val,
    )


clientside_callback(
    """
    function(initData) {
        if (initData && window.ReconInboundMapper && typeof window.ReconInboundMapper.hydrate === "function") {
            window.ReconInboundMapper.hydrate(initData);
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("ivm-noop-store", "data"),
    Input("ivm-init-store", "data"),
    prevent_initial_call=True,
)


clientside_callback(
    """
    function(methodVal) {
        if (methodVal && window.ReconInboundMapper && typeof window.ReconInboundMapper.setPreviewMethod === "function") {
            window.ReconInboundMapper.setPreviewMethod(methodVal);
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("ivm-noop-store", "data", allow_duplicate=True),
    Input("ivm-preview-method", "value"),
    prevent_initial_call=True,
)


@callback(
    Output("ivm-live-preview-slot", "children"),
    Input("ivm-preview-trigger-store", "data"),
    Input("ivm-btn-run-preview", "n_clicks"),
    State("ivm-latest-draft-store", "data"),
    State("ivm-preview-method", "value"),
    State("ivm-modal", "opened"),
    prevent_initial_call=True,
)
def cb_run_visual_mapper_live_preview(
    trigger_draft: Mapping[str, Any] | None,
    _run_clicks: int | None,
    latest_draft: Mapping[str, Any] | None,
    method_val: str | None,
    modal_opened: bool | None = True,
) -> Any:
    if not modal_opened:
        return no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update
    draft = latest_draft if isinstance(latest_draft, Mapping) else trigger_draft
    if not isinstance(draft, Mapping):
        return render_visual_mapper_preview_panel(None)

    sample_raw = str(draft.get("sample_json") or "").strip()
    if not sample_raw:
        return render_visual_mapper_preview_panel(None)

    eff_method = str(method_val or draft.get("http_method") or "POST").upper()
    res = preview_inbound_visual_mapper(
        ctx,
        payload=sample_raw,
        validation_rules=draft.get("rules") if isinstance(draft.get("rules"), Mapping) else None,
        targets=list(draft.get("targets") or []),
        action_mode_config=draft.get("action_mode_config") if isinstance(draft.get("action_mode_config"), Mapping) else None,
        delete_policy=str(draft.get("delete_policy") or "SOFT_DELETE"),
        event_version_col=draft.get("event_version_col"),
        post_action_config=draft.get("post_action") if isinstance(draft.get("post_action"), Mapping) else None,
        http_method=eff_method,
        api_code=str(draft.get("api_code") or "PREVIEW"),
    )
    if not res.ok:
        return render_visual_mapper_preview_panel(None, error_message=res.message or "Không thể xem trước.")
    return render_visual_mapper_preview_panel(res.data if isinstance(res.data, Mapping) else None)


@callback(
    Output("ivm-modal", "opened", allow_duplicate=True),
    Output("ia-rules-store", "data", allow_duplicate=True),
    Output("ia-targets-store", "data", allow_duplicate=True),
    Output("ia-post-action-store", "data", allow_duplicate=True),
    Output("ia-selected-api-store", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ivm-btn-apply", "n_clicks"),
    Input("ivm-btn-cancel", "n_clicks"),
    State("ivm-latest-draft-store", "data"),
    State("ia-selected-api-store", "data"),
    State("ia-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_apply_or_cancel_visual_mapper(
    apply_clicks: int | None,
    cancel_clicks: int | None,
    latest_draft: Mapping[str, Any] | None,
    detail: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, Any]:
    trig = dash.ctx.triggered_id
    if trig == "ivm-btn-cancel" and cancel_clicks:
        return False, no_update, no_update, no_update, no_update, no_update

    if trig != "ivm-btn-apply" or not apply_clicks:
        return no_update, no_update, no_update, no_update, no_update, no_update

    ctx = get_current_ctx()
    if ctx is None or not has_role(ctx, "ADMIN", "TEMPLATE_OWNER"):
        return (
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được áp dụng thay đổi Mapping & Validate.")],
        )

    if isinstance(detail, Mapping) and bool(detail.get("is_active", False)):
        return (
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error("API đang bật. Vui lòng tạm ngưng trước khi áp dụng chỉnh sửa.")],
        )

    if not isinstance(latest_draft, Mapping):
        return False, no_update, no_update, no_update, no_update, no_update

    # Fail-closed Pydantic validation trước khi ghi CSDL / đưa vào draft stores
    raw_rules = latest_draft.get("rules")
    raw_targets = list(latest_draft.get("targets") or [])
    raw_post = latest_draft.get("post_action")

    try:
        norm_rules = PayloadValidationConfig.model_validate(raw_rules or {}).model_dump(mode="json")
        norm_post = PostActionConfig.model_validate(raw_post or {}).model_dump(mode="json")
        norm_targets: list[dict[str, Any]] = []
        for idx, t in enumerate(raw_targets, start=1):
            if not isinstance(t, Mapping):
                continue
            ds_id_raw = t.get("target_dataset_id")
            if ds_id_raw is None or str(ds_id_raw).strip() == "":
                raise ValueError(f"Bước {idx} ({t.get('target_name') or 'Target'}): Vui lòng chọn Dataset đích.")
            raw_fm = dict(t.get("field_mapping") or {})
            for col_v in raw_fm.values():
                parse_field_mapping_spec(col_v)
            dto = InboundApiTargetIn.model_validate(
                {
                    "step_order": idx,
                    "target_name": str(t.get("target_name") or f"Target {idx}"),
                    "target_dataset_id": int(ds_id_raw),
                    "records_path": str(t.get("records_path") or "$"),
                    "parent_key_inherit": dict(t.get("parent_key_inherit") or {}),
                    "write_action_default": str(t.get("write_action_default") or "UPSERT"),
                    "delete_policy_override": t.get("delete_policy_override") or None,
                    "business_key_cols": list(t.get("business_key_cols") or []),
                    "parent_key_cols": list(t.get("parent_key_cols") or []),
                    "field_mapping": raw_fm,
                    "event_version_source": t.get("event_version_source") or None,
                    "dedup_policy": str(t.get("dedup_policy") or "LAST_WINS"),
                    "is_enabled": bool(t.get("is_enabled", True)),
                }
            )
            norm_targets.append(dto.model_dump(mode="json"))
    except (ValidationError, ValueError) as exc:
        msg = _format_pydantic_validation_error(exc) if isinstance(exc, ValidationError) else _clean_text(str(exc))
        return no_update, no_update, no_update, no_update, no_update, [toast_error(msg)]

    # Nếu API đã tồn tại trong CSDL (đang tạm ngưng), ghi thẳng xuống CSDL để không bao giờ mất khi tìm kiếm/chuyển API
    detail_id = detail.get("id") if isinstance(detail, Mapping) else None
    if detail_id is not None and str(detail_id).strip() != "":
        expected_rv = int(detail.get("row_version") or 1) if isinstance(detail, Mapping) else 1
        upd_res = update_inbound_api(
            ctx,
            int(detail_id),
            {
                "validation_rules": norm_rules,
                "targets": norm_targets,
                "post_action_config": norm_post,
                "expected_row_version": expected_rv,
            },
        )
        if not upd_res.ok or not isinstance(upd_res.data, Mapping):
            err_msg = _clean_text(upd_res.message or "Không thể lưu cấu hình Mapping & Phản hồi xuống CSDL.")
            return no_update, no_update, no_update, no_update, no_update, [toast_error(err_msg)]
        saved_detail = _strip_api_secrets_local(upd_res.data)
        saved_rules = saved_detail.get("validation_rules") if isinstance(saved_detail.get("validation_rules"), Mapping) else norm_rules
        saved_targets = list(saved_detail.get("targets") or norm_targets)
        saved_post = (
            dict(saved_detail["post_action_config"])
            if isinstance(saved_detail.get("post_action_config"), Mapping)
            else norm_post
        )
        saved_post.setdefault("target_hooks", {})
        saved_post.setdefault("response_templates", {})
        return (
            False,
            saved_rules,
            saved_targets,
            saved_post,
            saved_detail,
            [toast_success("Đã lưu cấu hình Mapping, Validate & Phản hồi vào CSDL.")],
        )

    return (
        False,
        norm_rules,
        norm_targets,
        norm_post,
        no_update,
        [toast_success("Đã áp dụng cấu hình vào bản nháp API mới. Nhấn Lưu cấu hình để tạo API vào CSDL.")],
    )
