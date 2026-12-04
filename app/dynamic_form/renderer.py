"""Dynamic Form Renderer — dựng component DMC từ metadata (Task 115)."""

from __future__ import annotations

from typing import Any, Literal

import dash_mantine_components as dmc
from dash import dcc, html

from app.core.context import Ctx
from app.dynamic_form import repository as repo
from app.dynamic_form.coercion import CoercionError, coerce_value
from app.dynamic_form.ids import (
    df_bool_id,
    df_error_id,
    df_global_error_id,
    df_input_id,
    df_meta_id,
    df_wrap_id,
)
from app.dynamic_form.lov_helper import resolve_lov_options_by_code
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.rules import evaluate_readonly_map, evaluate_visibility_map
from app.dynamic_form.save_service import load_record_values


def _resolve_lov_options(ctx: Ctx | None, lov_code: str | None) -> list[dict[str, str]]:
    return resolve_lov_options_by_code(ctx, lov_code)


def _render_control(
    form_key: str,
    f: FieldMeta,
    val: Any,
    disabled: bool,
    lov_options: list[dict[str, str]],
) -> Any:
    dtype = f.data_type
    fmt = f.format_json or {}
    val_cfg = f.validation_json or {}
    ctrl_size = str(fmt.get("size") or "xs")
    if ctrl_size not in ("xs", "sm", "md", "lg"):
        ctrl_size = "xs"
    common_label = f"{f.label} *" if f.required else f.label
    desc = f.help_text or None

    if dtype == "BOOL":
        return dmc.Switch(
            id=df_bool_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            checked=bool(val) if val is not None else False,
            disabled=disabled,
            size=ctrl_size,
            mt="xs",
        )

    if dtype == "TEXTAREA":
        return dmc.Textarea(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            value="" if val is None else str(val),
            autosize=True,
            minRows=2,
            inputProps={"maxLength": int(val_cfg["max_len"])} if val_cfg.get("max_len") else {},
            disabled=disabled,
            size=ctrl_size,
        )

    if dtype == "CODE_SQL":
        return dmc.Textarea(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            value="" if val is None else str(val),
            autosize=True,
            minRows=4,
            disabled=disabled,
            size=ctrl_size,
            styles={"input": {"fontFamily": "var(--rh-font-mono, monospace)"}},
        )

    if dtype == "NUMBER":
        decimals = int(fmt.get("decimals", 0) or 0)
        thousand_sep = "," if fmt.get("thousand_sep", True) else None
        return dmc.NumberInput(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            value=val,
            decimalScale=decimals,
            thousandSeparator=thousand_sep,
            min=val_cfg.get("min"),
            max=val_cfg.get("max"),
            disabled=disabled,
            size=ctrl_size,
        )

    if dtype == "DATE":
        date_fmt = str(fmt.get("date") or "DD/MM/YYYY")
        return dmc.DatePickerInput(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            value=val,
            valueFormat=date_fmt,
            clearable=not f.required,
            disabled=disabled,
            size=ctrl_size,
        )

    if dtype == "LOV":
        return dmc.Select(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            data=lov_options,
            value=None if val is None else str(val),
            searchable=True,
            clearable=not f.required,
            disabled=disabled,
            size=ctrl_size,
        )

    if dtype == "MULTI_LOV":
        return dmc.MultiSelect(
            id=df_input_id(form_key, f.field_code),
            label=common_label,
            description=desc,
            data=lov_options,
            value=list(val) if isinstance(val, list) else [],
            searchable=True,
            clearable=True,
            disabled=disabled,
            size=ctrl_size,
        )

    return dmc.TextInput(
        id=df_input_id(form_key, f.field_code),
        label=common_label,
        description=desc,
        value="" if val is None else str(val),
        inputProps={"maxLength": int(val_cfg["max_len"])} if val_cfg.get("max_len") else {},
        disabled=disabled,
        size=ctrl_size,
    )


def build_form_from_meta(
    entity_code: str,
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    mode: Literal["new", "edit"],
    record: dict[str, Any] | None,
    ctx: Ctx | None,
    *,
    form_key: str | None = None,
    record_id: str | int | None = None,
    use_draft: bool = False,
    lov_options_map: dict[str, list[dict[str, str]]] | None = None,
    extra_slots: dict[str, Any] | None = None,
) -> Any:
    """Dựng cây component DMC từ danh sách FieldMeta và layout_json."""
    fk = form_key or entity_code
    active_fields = [f for f in fields if f.status == "ACTIVE"]
    by_code = {f.field_code: f for f in active_fields}
    role_codes = {r.value if hasattr(r, "value") else str(r) for r in (ctx.roles if ctx else set())}

    values: dict[str, Any] = {}
    for f in active_fields:
        if mode == "edit" and record is not None and f.field_code in record:
            values[f.field_code] = record.get(f.field_code)
        elif f.default_value not in (None, ""):
            try:
                values[f.field_code] = coerce_value(f.data_type, f.default_value)
            except CoercionError:
                values[f.field_code] = f.default_value
        else:
            values[f.field_code] = False if f.data_type == "BOOL" else ([] if f.data_type == "MULTI_LOV" else None)

    vis_map = evaluate_visibility_map(active_fields, values)
    ro_map = evaluate_readonly_map(active_fields, values, mode=mode)

    tabs = layout_json.get("tabs") or []
    tab_list = []
    tab_panels = []

    for idx, tab in enumerate(tabs):
        if tab.get("visible", True) is False:
            continue
        t_code = str(tab.get("code") or f"TAB_{idx}")
        t_label = str(tab.get("label") or t_code)
        tab_list.append(dmc.TabsTab(t_label, value=t_code))

        sec_nodes = []
        for sec in tab.get("sections") or []:
            row_nodes = []
            for row in sec.get("rows") or []:
                col_nodes = []
                for cell in row:
                    fc = str(cell.get("f") or "")
                    field_obj = by_code.get(fc)
                    if field_obj is None:
                        continue
                    role_hidden = any(field_obj.role_rules.get(rc) == "HIDDEN" for rc in role_codes)
                    if role_hidden:
                        continue
                    role_ro = any(field_obj.role_rules.get(rc) == "READONLY" for rc in role_codes)
                    disabled = bool(ro_map.get(fc, False) or role_ro)
                    visible = bool(vis_map.get(fc, True))
                    span = min(12, max(1, int(cell.get("span") or 6)))

                    opts = (
                        lov_options_map[fc]
                        if lov_options_map and fc in lov_options_map
                        else (_resolve_lov_options(ctx, field_obj.lov_code) if field_obj.data_type in ("LOV", "MULTI_LOV") else [])
                    )
                    ctrl = _render_control(fk, field_obj, values.get(fc), disabled, opts)
                    cell_children = [
                        ctrl,
                        dmc.Text(id=df_error_id(fk, fc), size="xs", c="red", mt=2),
                    ]
                    if extra_slots and fc in extra_slots:
                        cell_children.append(dmc.Box(extra_slots[fc], mt="xs"))

                    col_nodes.append(
                        dmc.GridCol(
                            html.Div(
                                cell_children,
                                id=df_wrap_id(fk, fc),
                                style={} if visible else {"display": "none"},
                            ),
                            span={"base": 12, "sm": span},
                        )
                    )
                if col_nodes:
                    row_nodes.append(dmc.Grid(col_nodes, gutter="sm", mb="xs"))
            if row_nodes:
                show_title = bool(sec.get("show_title", True))
                sec_title = sec.get("label") or ""
                sec_children: list[Any] = []
                if show_title and sec_title:
                    sec_children.append(dmc.Text(str(sec_title), fw=600, size="sm", mb="xs"))
                sec_children.extend(row_nodes)
                sec_nodes.append(
                    dmc.Paper(
                        sec_children,
                        withBorder=bool(sec.get("bordered", True)),
                        p="sm",
                        mb="sm",
                        radius="sm",
                    )
                )
        tab_panels.append(dmc.TabsPanel(sec_nodes, value=t_code, pt="xs"))

    meta_payload = {
        "entity_code": entity_code,
        "form_key": fk,
        "mode": mode,
        "record_id": record_id,
        "use_draft": use_draft,
        "fields": [
            {
                "field_code": f.field_code,
                "status": f.status,
                "data_type": f.data_type,
                "readonly": f.readonly,
                "immutable_on_edit": f.immutable_on_edit,
                "visible_when": f.visible_when,
                "readonly_when": f.readonly_when,
                "lov_code": f.lov_code,
                "lov_binds": f.lov_binds,
                "role_readonly": any(f.role_rules.get(rc) == "READONLY" for rc in role_codes),
            }
            for f in active_fields
        ],
    }

    first_tab = str(tabs[0].get("code") or "TAB_0") if tabs else "MAIN"
    body = (
        dmc.Tabs([dmc.TabsList(tab_list), *tab_panels], value=first_tab)
        if len(tabs) > 1
        else html.Div(tab_panels[0].children if tab_panels else [])
    )

    return html.Div(
        [
            dcc.Store(id=df_meta_id(fk), data=meta_payload),
            html.Div(id=df_global_error_id(fk)),
            body,
        ]
    )


def build_form(
    entity_code: str,
    mode: Literal["new", "edit"],
    record: dict[str, Any] | None,
    ctx: Ctx | None,
    *,
    form_key: str | None = None,
    record_id: str | int | None = None,
    use_draft: bool = False,
    extra_slots: dict[str, Any] | None = None,
) -> Any:
    """Nạp metadata từ DB (PUBLISHED hoặc nháp) và dựng form."""
    meta_pair = repo.get_draft(entity_code) if use_draft else repo.get_published(entity_code)
    if meta_pair is None:
        return dmc.Alert(
            f"Entity '{entity_code}' chưa có phiên bản biểu mẫu được phát hành.",
            color="yellow",
            variant="light",
        )
    fields, layout = meta_pair
    if mode == "edit" and record is None and record_id is not None:
        record = load_record_values(entity_code, record_id, use_draft=use_draft)
    return build_form_from_meta(
        entity_code=entity_code,
        fields=fields,
        layout_json=layout.layout_json,
        mode=mode,
        record=record,
        ctx=ctx,
        form_key=form_key,
        record_id=record_id,
        use_draft=use_draft,
        extra_slots=extra_slots,
    )
