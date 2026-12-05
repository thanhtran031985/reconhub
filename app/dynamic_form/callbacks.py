"""Pattern-matching callbacks dùng chung cho mọi Dynamic Form (Task 115–117)."""

from __future__ import annotations

import time
from typing import Any

import dash_mantine_components as dmc
from dash import ALL, MATCH, ClientsideFunction, Input, Output, State, callback, clientside_callback, no_update
from dash.exceptions import PreventUpdate

from app.core.session import get_current_ctx
from app.dynamic_form.dff_service import save_record_ext_only
from app.dynamic_form.ids import extract_df_inputs_to_dict
from app.dynamic_form.save_service import save_record
from app.dynamic_form.seeds import DFF_ENTITIES
from app.services.perm import is_admin

# 1. Clientside Rules Engine: ẩn/hiện & readonly tức thì không qua server
clientside_callback(
    ClientsideFunction(namespace="dynamic_form", function_name="applyRules"),
    Output({"type": "df-wrap", "form": MATCH, "field": ALL}, "style"),
    Output({"type": "df-input", "form": MATCH, "field": ALL}, "disabled"),
    Input({"type": "df-input", "form": MATCH, "field": ALL}, "value"),
    Input({"type": "df-bool", "form": MATCH, "field": ALL}, "checked"),
    State({"type": "df-input", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-bool", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-wrap", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-meta", "form": MATCH}, "data"),
    prevent_initial_call=True,
)


@callback(
    Output({"type": "df-error", "form": MATCH, "field": ALL}, "children"),
    Output({"type": "df-global-error", "form": MATCH}, "children"),
    Output({"type": "df-saved-signal", "form": MATCH}, "data"),
    Input({"type": "df-save-btn", "form": MATCH}, "n_clicks"),
    State({"type": "df-input", "form": MATCH, "field": ALL}, "value"),
    State({"type": "df-input", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-bool", "form": MATCH, "field": ALL}, "checked"),
    State({"type": "df-bool", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-error", "form": MATCH, "field": ALL}, "id"),
    State({"type": "df-meta", "form": MATCH}, "data"),
    prevent_initial_call=True,
)
def _handle_dynamic_form_save(
    n_clicks: int | None,
    input_values: list[Any] | None,
    input_ids: list[dict[str, str]] | None,
    bool_values: list[Any] | None,
    bool_ids: list[dict[str, str]] | None,
    error_ids: list[dict[str, str]] | None,
    meta_store: dict[str, Any] | None,
) -> tuple[list[Any], Any, Any]:
    """Lưu dữ liệu Dynamic Form (hoặc chỉ EXT_ATTRS cho DFF entities / ext_only=True) và phát df-saved-signal."""
    if not n_clicks or not meta_store:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        return [no_update] * len(error_ids or []), dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red"), no_update

    values = extract_df_inputs_to_dict(input_ids, input_values, bool_ids, bool_values)

    entity_code = str(meta_store.get("entity_code") or "").strip().upper()
    if not entity_code:
        raise PreventUpdate
    mode = meta_store.get("mode", "new")
    record_id = meta_store.get("record_id")
    use_draft = bool(meta_store.get("use_draft", False)) and is_admin(ctx)
    ext_only = bool(meta_store.get("ext_only", False)) or (entity_code in DFF_ENTITIES)

    if ext_only:
        if record_id is None or record_id == "":
            return (
                [no_update] * len(error_ids or []),
                dmc.Alert("Thiếu mã bản ghi khi lưu thông tin mở rộng.", color="red", variant="light", mb="xs"),
                no_update,
            )
        res = save_record_ext_only(
            ctx=ctx,
            entity_code=entity_code,
            record_id=record_id,
            values=values,
        )
    else:
        res = save_record(
            entity_code=entity_code,
            mode="edit" if mode == "edit" else "new",
            record_id=record_id,
            values=values,
            ctx=ctx,
            dry_run=False,
            use_draft=use_draft,
        )

    err_list = [res.errors.get(eid["field"], "") if not res.ok else "" for eid in (error_ids or [])]
    if not res.ok:
        global_msg = res.errors.get("_global") or res.message
        alert = dmc.Alert(global_msg, color="red", variant="light", mb="xs") if global_msg else None
        return err_list, alert, no_update

    signal = {
        "entity_code": entity_code,
        "record_id": res.record_id,
        "mode": mode,
        "ext_only": ext_only,
        "message": res.message,
        "ts": time.time(),
    }
    return err_list, None, signal
