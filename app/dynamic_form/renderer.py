"""Dynamic Form Renderer — dựng component DMC từ metadata (Task 115)."""

from __future__ import annotations

from typing import Any, Literal

import dash_mantine_components as dmc
from dash import dcc, html
from sqlalchemy import inspect

import app.db.engine as db_engine
from app.core.context import Ctx
from app.db.metadata import metadata as app_metadata
from app.dynamic_form import repository as repo
from app.dynamic_form.coercion import (
    CoercionError,
    coerce_bool_with_format,
    coerce_value,
    parse_bool_checked,
)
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
from app.dynamic_form.seeds import DFF_CORE_FIELD_CODES, DFF_ENTITIES


def _resolve_lov_options(ctx: Ctx | None, lov_code: str | None) -> list[dict[str, str]]:
    return resolve_lov_options_by_code(ctx, lov_code)


def _render_control(
    form_key: str,
    f: FieldMeta,
    val: Any,
    disabled: bool,
    lov_options: list[dict[str, str]],
    *,
    align_with_labeled_row: bool = False,
    row_has_help_text: bool = False,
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
        checked = parse_bool_checked(val, fmt)
        widget = str(fmt.get("bool_widget") or "switch").lower()
        bool_comp: Any
        if widget == "checkbox":
            bool_comp = dmc.Checkbox(
                id=df_bool_id(form_key, f.field_code),
                label=common_label,
                description=desc,
                checked=checked,
                disabled=disabled,
                size=ctrl_size,
                mt=0,
            )
        else:
            bool_comp = dmc.Switch(
                id=df_bool_id(form_key, f.field_code),
                label=common_label,
                description=desc,
                checked=checked,
                disabled=disabled,
                size=ctrl_size,
                mt=0,
            )
        children_nodes: list[Any] = []
        if align_with_labeled_row:
            children_nodes.append(
                html.Div(
                    "\u00a0",
                    className=f"df-bool-label-spacer df-bool-size-{ctrl_size}",
                )
            )
            if row_has_help_text and not desc:
                children_nodes.append(
                    html.Div(
                        "\u00a0",
                        className="df-bool-desc-spacer",
                    )
                )
        children_nodes.append(
            html.Div(
                bool_comp,
                className=f"df-bool-control df-bool-size-{ctrl_size}",
            )
        )
        return html.Div(children_nodes, className="df-bool-wrapper")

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


def extract_ext_form_spec(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    *,
    core_columns: set[str] | None = None,
) -> tuple[list[FieldMeta], dict[str, Any]]:
    """Lọc riêng các trường EXT đang hoạt động và bố cục tương ứng (loại bỏ hàng/nhóm/tab rỗng)."""
    upper_core = {c.upper() for c in core_columns} if core_columns else set()
    ext_fields = [
        f
        for f in fields
        if f.storage == "EXT"
        and f.status == "ACTIVE"
        and not (f.column_name and f.column_name.strip())
        and f.field_code.upper() not in upper_core
    ]
    ext_by_code = {f.field_code: f for f in ext_fields}
    if not ext_by_code:
        return [], {"tabs": []}

    filtered_tabs: list[dict[str, Any]] = []
    placed_order: list[str] = []
    placed_seen: set[str] = set()
    for tab in layout_json.get("tabs") or []:
        if tab.get("visible", True) is False:
            continue
        filtered_secs: list[dict[str, Any]] = []
        for sec in tab.get("sections") or []:
            filtered_rows: list[list[dict[str, Any]]] = []
            for row in sec.get("rows") or []:
                ext_cells = [cell for cell in row if str(cell.get("f") or "") in ext_by_code]
                if ext_cells:
                    for cell in ext_cells:
                        fc_str = str(cell["f"])
                        if fc_str not in placed_seen:
                            placed_seen.add(fc_str)
                            placed_order.append(fc_str)
                    filtered_rows.append(ext_cells)
            if filtered_rows:
                sec_copy = {**sec, "rows": filtered_rows}
                if str(sec.get("code") or "") == "SEC_GENERAL" or str(sec.get("label") or "").startswith("Ngữ cảnh "):
                    sec_copy["show_title"] = False
                filtered_secs.append(sec_copy)
        if filtered_secs:
            filtered_tabs.append({**tab, "sections": filtered_secs})

    placed_fields = [ext_by_code[fc] for fc in placed_order]
    return placed_fields, {"tabs": filtered_tabs}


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
    context_values: dict[str, Any] | None = None,
    empty_tab_messages: dict[str, str] | None = None,
    ext_only: bool = False,
) -> Any:
    """Dựng cây component DMC từ danh sách FieldMeta và layout_json."""
    fk = form_key or entity_code
    active_fields = [f for f in fields if f.status == "ACTIVE"]
    by_code = {f.field_code: f for f in active_fields}
    role_codes = {r.value if hasattr(r, "value") else str(r) for r in (ctx.roles if ctx else set())}

    values: dict[str, Any] = {}
    for f in active_fields:
        if record is not None and f.field_code in record and (mode == "edit" or record.get(f.field_code) is not None):
            values[f.field_code] = record.get(f.field_code)
        elif f.default_value not in (None, ""):
            try:
                values[f.field_code] = coerce_value(f.data_type, f.default_value, f.format_json)
            except CoercionError:
                values[f.field_code] = f.default_value
        else:
            values[f.field_code] = (
                coerce_bool_with_format(False, f.format_json)
                if f.data_type == "BOOL"
                else ([] if f.data_type == "MULTI_LOV" else None)
            )

    eval_values = dict(context_values or {})
    eval_values.update(values)
    vis_map = evaluate_visibility_map(active_fields, eval_values)
    ro_map = evaluate_readonly_map(active_fields, eval_values, mode=mode)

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
                visible_row_fields = [
                    by_code[str(c.get("f") or "")]
                    for c in row
                    if str(c.get("f") or "") in by_code
                    and not any(by_code[str(c.get("f") or "")].role_rules.get(rc) == "HIDDEN" for rc in role_codes)
                ]
                row_has_non_bool = any(rf.data_type != "BOOL" for rf in visible_row_fields)
                row_has_help = any(rf.data_type != "BOOL" and bool(rf.help_text) for rf in visible_row_fields)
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
                    ctrl = _render_control(
                        fk,
                        field_obj,
                        values.get(fc),
                        disabled,
                        opts,
                        align_with_labeled_row=row_has_non_bool,
                        row_has_help_text=row_has_help,
                    )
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
        panel_children: Any = sec_nodes
        if not sec_nodes and empty_tab_messages and t_code in empty_tab_messages:
            panel_children = [dmc.Alert(empty_tab_messages[t_code], color="blue", variant="light")]
        tab_panels.append(dmc.TabsPanel(panel_children, value=t_code, pt="xs"))

    meta_payload = {
        "entity_code": entity_code,
        "form_key": fk,
        "mode": mode,
        "record_id": record_id,
        "use_draft": use_draft,
        "ext_only": bool(ext_only),
        "context_values": dict(context_values or {}),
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
                "bool_pair": str((f.format_json or {}).get("bool_pair") or "true_false"),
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


def _resolve_core_columns(entity_code: str, core_columns: set[str] | None = None) -> set[str]:
    resolved: set[str] = {c.upper() for c in core_columns} if core_columns else set()
    if entity_code in DFF_ENTITIES:
        resolved |= {c.upper() for c in DFF_CORE_FIELD_CODES.get(entity_code, frozenset())}
    try:
        entity = repo.get_entity(entity_code)
        if entity is not None and entity.table_name:
            target = entity.table_name.strip().upper()
            for tname, tbl in app_metadata.tables.items():
                if tname.upper() == target:
                    resolved |= {c.name.upper() for c in tbl.columns}
                    return resolved
            engine = db_engine.get_recon_engine()
            with engine.connect() as conn:
                resolved |= {c["name"].upper() for c in inspect(conn).get_columns(entity.table_name)}
    except Exception:
        pass
    return resolved


def build_ext_form(
    entity_code: str,
    mode: Literal["new", "edit"],
    ext_record: dict[str, Any] | None,
    ctx: Ctx | None,
    *,
    form_key: str | None = None,
    record_id: str | int | None = None,
    context_values: dict[str, Any] | None = None,
    core_columns: set[str] | None = None,
    ext_only: bool = False,
) -> tuple[Any, int] | None:
    """Dựng form chỉ gồm các trường EXT (DFF) từ bản PUBLISHED. Trả (component, version) hoặc None."""
    pub = repo.get_published(entity_code)
    if pub is None:
        return None
    fields, layout = pub
    resolved_core = _resolve_core_columns(entity_code, core_columns)
    ext_fields, ext_layout = extract_ext_form_spec(
        fields,
        layout.layout_json,
        core_columns=resolved_core or None,
    )
    if not ext_fields:
        return None
    comp = build_form_from_meta(
        entity_code=entity_code,
        fields=ext_fields,
        layout_json=ext_layout,
        mode=mode,
        record=ext_record,
        ctx=ctx,
        form_key=form_key,
        record_id=record_id,
        context_values=context_values,
        ext_only=ext_only,
    )
    return comp, int(layout.version)
