"""Modal DFF dùng chung cho các màn hình bảng danh sách / Tabulator nhóm CẤU HÌNH (Task 117).

Tuân thủ:
- UI-001: Đặt tại app/ui/components/ để tái sử dụng xuyên suốt các màn hình mà không import chéo page.
- CAND-UI-002: Đăng ký callback tường minh theo từng (form_key, entity_code, open_trigger_id), không trộn MATCH với static ID.
- CAND-UI-004: Tuyệt đối không đặt hậu tố -body cho bất kỳ container ID nào bên trong dmc.Modal.
"""

from __future__ import annotations

import time
from typing import Any

import dash_mantine_components as dmc
from dash import Input, Output, callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash.exceptions import PreventUpdate

from app.core.session import get_current_ctx
from app.dynamic_form.dff_service import (
    can_read_dff_entity,
    can_write_dff_entity,
    load_dff_record_for_modal,
)
from app.dynamic_form.ids import (
    df_modal_content_id,
    df_modal_id,
    df_save_btn_id,
    df_saved_signal_id,
)
from app.dynamic_form.renderer import build_ext_form
from app.services.perm import is_admin
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.dff_tab import dff_designer_button
from app.ui.components.notification import toast_success

_REGISTERED_MODAL_KEYS: set[str] = set()
_REGISTERED_ROW_ACTION_KEYS: set[str] = set()


def df_modal_header_id(form_key: str) -> dict[str, str]:
    return {"type": "df-modal-header", "form": form_key}


def df_cancel_btn_id(form_key: str) -> dict[str, str]:
    return {"type": "df-cancel-btn", "form": form_key}


def df_modal_toast_id(form_key: str) -> dict[str, str]:
    return {"type": "df-modal-toast", "form": form_key}


def forward_dff_row_action(action_data: Any) -> dict[str, Any]:
    """Chuyển tiếp thao tác dòng {action: 'dff', id: ...} từ Tabulator sang Store mở Modal DFF."""
    if not isinstance(action_data, dict) or str(action_data.get("action") or "") != "dff":
        raise PreventUpdate
    row_id = action_data.get("id")
    if row_id is None or row_id == "" or isinstance(row_id, bool):
        raise PreventUpdate
    return {"record_id": row_id, "ts": action_data.get("ts") or time.time()}


def dff_modal_shell(
    form_key: str,
    open_trigger_id: str,
    title_prefix: str = "Thông tin mở rộng",
) -> html.Div:
    """Dựng Store trigger, Store saved-signal, NotificationContainer và dmc.Modal chuẩn DFF."""
    return html.Div(
        [
            dcc.Store(id=open_trigger_id, data=None),
            dcc.Store(id=df_saved_signal_id(form_key), data=None),
            dmc.NotificationContainer(
                id=df_modal_toast_id(form_key),
                position="top-right",
                zIndex=9999,
            ),
            dmc.Modal(
                id=df_modal_id(form_key),
                opened=False,
                centered=True,
                size="lg",
                trapFocus=False,
                title=dmc.Group(
                    [dmc.Text(title_prefix, fw=700, size="sm")],
                    id=df_modal_header_id(form_key),
                    gap="sm",
                    align="center",
                ),
                children=dmc.Stack(
                    [
                        html.Div(id=df_modal_content_id(form_key)),
                        dmc.Group(
                            [
                                button_subtle("Hủy", id=df_cancel_btn_id(form_key), size="xs"),
                                button_primary("Lưu", id=df_save_btn_id(form_key), icon="lucide:save", size="xs"),
                            ],
                            justify="flex-end",
                            gap="xs",
                        ),
                    ],
                    gap="sm",
                ),
            ),
        ]
    )


def open_dff_modal_view(
    trigger_data: dict[str, Any] | None,
    *,
    form_key: str,
    entity_code: str,
    title_prefix: str = "Thông tin mở rộng",
) -> tuple[bool, list[Any], Any, bool]:
    """Hàm thuần/testable mở Modal DFF từ payload {record_id, ts}."""
    if not isinstance(trigger_data, dict) or trigger_data.get("record_id") in (None, ""):
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate

    if not can_read_dff_entity(ctx, entity_code):
        return (
            True,
            [dmc.Text(title_prefix, fw=700, size="sm")],
            dmc.Alert(
                "Bạn không có quyền xem thông tin mở rộng của mục này.",
                color="red",
                variant="light",
            ),
            True,
        )

    record_id = trigger_data["record_id"]
    is_adm = is_admin(ctx)
    can_write = can_write_dff_entity(ctx, entity_code)
    designer_btn = dff_designer_button(entity_code, is_adm)

    loaded = load_dff_record_for_modal(entity_code, record_id)
    if loaded is None:
        header = [dmc.Text(title_prefix, fw=700, size="sm")]
        if designer_btn is not None:
            header.append(designer_btn)
        return (
            True,
            header,
            dmc.Alert("Không tìm thấy bản ghi cần xem thông tin mở rộng.", color="red", variant="light"),
            True,
        )

    core_ctx, ext_dict, rec_title = loaded
    header = [dmc.Text(f"{title_prefix} — {rec_title}", fw=700, size="sm")]
    if designer_btn is not None:
        header.append(designer_btn)

    built = build_ext_form(
        entity_code,
        "edit",
        ext_dict,
        ctx,
        form_key=form_key,
        record_id=record_id,
        context_values=core_ctx,
        ext_only=True,
    )
    if built is None:
        return (
            True,
            header,
            dmc.Alert(
                "Hiện chưa có trường mở rộng nào được phát hành cho danh mục này.",
                color="blue",
                variant="light",
            ),
            True,
        )

    comp, _ver = built
    return True, header, comp, (not can_write)


def register_dff_modal_callbacks(
    form_key: str,
    entity_code: str,
    open_trigger_id: str,
    title_prefix: str = "Thông tin mở rộng",
    *,
    row_action_trigger_id: str | None = None,
) -> None:
    """Đăng ký bộ callback Mở, Đóng/Toast và (tùy chọn) chuyển tiếp row_action_trigger_id cho Modal DFF."""
    reg_key = f"{form_key}::{entity_code}::{open_trigger_id}"
    if reg_key not in _REGISTERED_MODAL_KEYS:
        _REGISTERED_MODAL_KEYS.add(reg_key)

        @callback(
            Output(df_modal_id(form_key), "opened", allow_duplicate=True),
            Output(df_modal_header_id(form_key), "children"),
            Output(df_modal_content_id(form_key), "children"),
            Output(df_save_btn_id(form_key), "disabled"),
            Input(open_trigger_id, "data"),
            prevent_initial_call=True,
        )
        def _on_open_dff_modal(trigger_data: dict[str, Any] | None) -> tuple[bool, list[Any], Any, bool]:
            return open_dff_modal_view(
                trigger_data,
                form_key=form_key,
                entity_code=entity_code,
                title_prefix=title_prefix,
            )

        @callback(
            Output(df_modal_id(form_key), "opened", allow_duplicate=True),
            Output(df_modal_toast_id(form_key), "sendNotifications", allow_duplicate=True),
            Input(df_cancel_btn_id(form_key), "n_clicks"),
            Input(df_saved_signal_id(form_key), "data"),
            prevent_initial_call=True,
        )
        def _on_close_or_saved_dff_modal(
            cancel_clicks: int | None,
            saved_signal: dict[str, Any] | None,
        ) -> tuple[Any, Any]:
            trig = dash_ctx.triggered_id
            if trig == df_cancel_btn_id(form_key):
                if not cancel_clicks:
                    raise PreventUpdate
                return False, no_update
            if trig == df_saved_signal_id(form_key):
                if not saved_signal:
                    raise PreventUpdate
                return False, [toast_success("Đã lưu thông tin mở rộng")]
            raise PreventUpdate

    if row_action_trigger_id:
        row_key = f"{row_action_trigger_id}->{open_trigger_id}"
        if row_key not in _REGISTERED_ROW_ACTION_KEYS:
            _REGISTERED_ROW_ACTION_KEYS.add(row_key)

            @callback(
                Output(open_trigger_id, "data", allow_duplicate=True),
                Input(row_action_trigger_id, "data"),
                prevent_initial_call=True,
            )
            def _on_row_action_open_dff(action_data: Any) -> dict[str, Any]:
                return forward_dff_row_action(action_data)
