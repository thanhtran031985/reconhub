"""Trang Form Designer (/form-designer) — Task 115 (Master-Detail + 3 cột Fluent Compact).

- Master (cột trái, thu gọn được): Danh sách Entity, nút + Entity, Sửa/Xóa Entity.
- Detail (3 cột):
  1. Palette Field: + Field, tìm kiếm, filter Tất cả / Chưa gắn / Đã gắn.
  2. Canvas 12 cột: Tabs (+ Tab, click để sửa), Sections (+ Section, click để sửa),
     Card field (phân biệt rõ field bắt buộc, +/- span, kéo thả HTML5).
  3. Panel thuộc tính: hiển thị động theo đối tượng đang chọn (Tab / Section / Field).
- Footer cố định ở đáy (100% zoom thấy trọn vẹn) + Modal Xem trước (Dry-run), Phiên bản, JSON.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any
from urllib.parse import parse_qs

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify
from flask import has_request_context, request
from sqlalchemy import inspect

import app.db.engine as db_engine
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.db.metadata import metadata as app_metadata
from app.dynamic_form import repository as repo
from app.dynamic_form.designer_state import (
    add_field,
    add_section,
    add_tab,
    default_layout,
    default_span_for,
    delete_field,
    move_in_row,
    move_section,
    move_to_prev_row,
    place_field,
    placed_field_codes,
    remove_section,
    remove_tab,
    rename_field_code,
    set_span,
    split_to_new_row,
    unplace_field,
    update_section_props,
    update_tab_props,
)
from app.dynamic_form.lov_helper import list_active_lov_codes, list_lov_selector_options
from app.dynamic_form.models import VALID_DATA_TYPES, EntityMeta, FieldMeta
from app.dynamic_form.renderer import build_form_from_meta
from app.dynamic_form.save_service import save_record
from app.dynamic_form.seeds import DFF_CORE_FIELD_CODES, DFF_ENTITIES, ensure_all_dff_seeds
from app.dynamic_form.validation import validate_config
from app.services.perm import is_admin, menu_state, page_gate
from app.ui.components.notification import toast_error, toast_success

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/form-designer",
        title="Form Designer – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "form_designer"

_FIELD_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,49}$")
_SIZE_OPTIONS = [
    {"label": "Nhỏ (xs)", "value": "xs"},
    {"label": "Vừa (sm)", "value": "sm"},
    {"label": "Trung bình (md)", "value": "md"},
    {"label": "Lớn (lg)", "value": "lg"},
]
_BOOL_WIDGET_OPTIONS = [
    {"label": "Switch", "value": "switch"},
    {"label": "Checkbox", "value": "checkbox"},
]
_BOOL_PAIR_OPTIONS = [
    {"label": "true / false", "value": "true_false"},
    {"label": "yes / no", "value": "yes_no"},
    {"label": "YES / NO", "value": "YES_NO"},
    {"label": "Y / N", "value": "Y_N"},
    {"label": "1 / 0", "value": "1_0"},
]


def _is_core_locked_field(entity_code: str | None, field_code: str | None) -> bool:
    if not entity_code or not field_code or entity_code not in DFF_ENTITIES:
        return False
    return field_code in DFF_CORE_FIELD_CODES.get(entity_code, frozenset())


def _ensure_default_entity(actor: str) -> list[EntityMeta]:
    ensure_all_dff_seeds(actor=actor)
    return repo.list_entities(active_only=False)


def _resolve_requested_entity(entities: list[EntityMeta], requested_code: str | None) -> str:
    valid_codes = {e.entity_code for e in entities}
    if requested_code:
        cand = str(requested_code).strip().upper()
        if cand in valid_codes:
            return cand
    if "LOV" in valid_codes:
        return "LOV"
    return entities[0].entity_code if entities else "LOV"


def _all_db_tables() -> list[str]:
    try:
        engine = db_engine.get_recon_engine()
        with engine.connect() as conn:
            return sorted(inspect(conn).get_table_names())
    except Exception:
        return []


def _table_columns_and_pks(table_name: str) -> tuple[list[str], list[str]]:
    target = str(table_name or "").strip()
    if not target:
        return [], []
    target_upper = target.upper()
    for tname, tbl in app_metadata.tables.items():
        if tname.upper() == target_upper:
            cols = [str(c.name) for c in tbl.columns]
            pks = [str(c.name) for c in tbl.primary_key.columns]
            return cols, pks
    try:
        engine = db_engine.get_recon_engine()
        with engine.connect() as conn:
            insp = inspect(conn)
            cols = [str(c["name"]) for c in insp.get_columns(target)]
            pk = insp.get_pk_constraint(target)
            pks = [str(c) for c in (pk.get("constrained_columns") or [])]
            return cols, pks
    except Exception:
        return [], []


def _table_columns_for(table_name: str) -> set[str]:
    cols, _ = _table_columns_and_pks(table_name)
    return set(cols)


def _table_pk_for(table_name: str) -> str:
    cols, pks = _table_columns_and_pks(table_name)
    if pks:
        return ",".join(pks)
    for col in cols:
        if col.upper() == "ID":
            return col
    return cols[0] if cols else "ID"


def _table_pk_column_options(
    table_name: str | None,
    current_val: str | None = None,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Dựng danh sách LOV cột khóa chính cho `table_name` (ưu tiên cột PK có badge ở đầu)."""
    cur = str(current_val or "").strip()
    if not table_name or not str(table_name).strip():
        base_opts: list[dict[str, Any]] = [{"value": "ID", "label": "ID", "is_pk": True}]
        native_vals = {"ID"}
        if cur and cur not in native_vals:
            base_opts.append({"value": cur, "label": cur, "is_pk": False})
        return base_opts, native_vals

    all_cols, pk_cols = _table_columns_and_pks(str(table_name))
    options: list[dict[str, Any]] = []
    seen: set[str] = set()

    if len(pk_cols) > 1:
        comp_val = ",".join(pk_cols)
        comp_label = ", ".join(pk_cols)
        options.append({"value": comp_val, "label": comp_label, "is_pk": True, "pk_kind": "composite"})
        seen.add(comp_val)

    for col in pk_cols:
        if col not in seen:
            options.append({"value": col, "label": col, "is_pk": True, "pk_kind": "single"})
            seen.add(col)

    for col in all_cols:
        if col not in seen:
            options.append({"value": col, "label": col, "is_pk": False})
            seen.add(col)

    native_vals = set(seen)
    if not options:
        options.append({"value": "ID", "label": "ID", "is_pk": True})
        native_vals.add("ID")
        seen.add("ID")

    if cur and cur not in seen:
        cur_parts = {p.strip().upper() for p in cur.split(",") if p.strip()}
        pk_upper = {p.upper() for p in pk_cols}
        options.append({"value": cur, "label": cur, "is_pk": bool(pk_upper and cur_parts == pk_upper)})

    return options, native_vals


def _active_lov_codes(ctx: Ctx) -> set[str]:
    return list_active_lov_codes(ctx)


def _fields_from_state(raw_fields: list[dict[str, Any]], entity_code: str) -> list[FieldMeta]:
    return [repo.dict_to_field({**d, "entity_code": entity_code}) for d in (raw_fields or [])]


def _fields_to_state(fields: list[FieldMeta]) -> list[dict[str, Any]]:
    return [repo.field_to_dict(f) for f in fields]


def _render_master_entities(entities: list[EntityMeta], selected_entity: str | None) -> list[Any]:
    if not entities:
        return [dmc.Text("Chưa có entity nào. Bấm + Entity để tạo.", size="xs", c="dimmed")]
    items = []
    for e in entities:
        is_sel = e.entity_code == selected_entity
        pub = repo.get_published(e.entity_code)
        pub_ver = pub[1].version if pub else None
        status_badge = dmc.Badge(
            f"v{pub_ver}" if pub_ver else "Draft",
            size="xs",
            variant="light",
            color="teal" if pub_ver else "gray",
        )
        items.append(
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            html.Div(
                                [
                                    dmc.Group([dmc.Text(e.entity_code, size="xs", fw=700, ff="monospace"), status_badge], gap=4, wrap="nowrap"),
                                    dmc.Text(e.entity_name, size="xs", c="dimmed", truncate="end"),
                                ],
                                id={"type": "fd-ent-item", "code": e.entity_code},
                                n_clicks=0,
                                style={"flex": 1, "minWidth": 0, "cursor": "pointer"},
                            ),
                            dmc.ActionIcon(
                                DashIconify(icon="lucide:pencil", width=12),
                                id={"type": "fd-ent-edit", "code": e.entity_code},
                                size="xs",
                                variant="subtle",
                                disabled=pub_ver is not None,
                            ),
                        ],
                        justify="space-between",
                        wrap="nowrap",
                        gap=4,
                    ),
                ],
                withBorder=True,
                p=6,
                mb=6,
                radius="xs",
                style={
                    "borderColor": "var(--mantine-color-blue-6)" if is_sel else None,
                    "backgroundColor": "var(--mantine-color-blue-light)" if is_sel else None,
                    "borderLeft": "3px solid var(--mantine-color-teal-6)" if pub_ver else None,
                },
            )
        )
    return items


def _label_with_required(label: str, required: bool) -> Any:
    if not required:
        return dmc.Text(label, size="xs", fw=600, truncate="end")
    return dmc.Text(
        [
            label,
            dmc.Text(" *", c="red", fw=700, span=True),
        ],
        size="xs",
        fw=600,
        truncate="end",
    )


def _render_palette(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    selected_field: str | None,
    search: str,
    placed_filter: str,
    is_locked: bool = False,
    entity_code: str = "",
) -> list[Any]:
    placed = set(placed_field_codes(layout_json))
    q = (search or "").strip().lower()
    unplaced_items = []
    placed_items = []

    for f in fields:
        if q and q not in f.field_code.lower() and q not in f.label.lower():
            continue
        is_placed = f.field_code in placed
        if placed_filter == "unplaced" and is_placed:
            continue
        if placed_filter == "placed" and not is_placed:
            continue

        is_sel = f.field_code == selected_field
        is_core_locked = _is_core_locked_field(entity_code, f.field_code)
        storage_badge = (
            dmc.Badge(
                "CORE",
                size="xs",
                variant="light",
                color="teal",
                leftSection=DashIconify(icon="lucide:lock", width=10),
            )
            if is_core_locked
            else dmc.Badge(f.storage, size="xs", variant="outline", color="teal" if f.storage == "CORE" else "gray")
        )
        badges = [
            dmc.Badge(f.data_type, size="xs", variant="light", color="blue"),
            storage_badge,
        ]
        if f.storage == "EXT" and f.show_in_list:
            badges.append(dmc.Badge("Bảng", size="xs", variant="light", color="indigo", tt="none"))
        if f.required:
            badges.insert(0, dmc.Badge("Bắt buộc", size="xs", variant="light", color="red"))

        card_style: dict[str, Any] = {
            "cursor": "grab",
            "borderColor": "var(--mantine-color-blue-6)" if is_sel else None,
            "backgroundColor": "var(--mantine-color-blue-light)" if is_sel else None,
        }
        if f.required:
            card_style["borderLeft"] = "3px solid var(--mantine-color-red-5)"

        card = html.Div(
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            _label_with_required(f.label, f.required),
                            dmc.Group(badges, gap=3, wrap="nowrap"),
                        ],
                        justify="space-between",
                        wrap="nowrap",
                    ),
                    dmc.Text(f.field_code, size="xs", c="dimmed", ff="monospace"),
                ],
                withBorder=True,
                p=6,
                mb=6,
                radius="xs",
                style=card_style,
            ),
            id={"type": "fd-palette-item", "field": f.field_code},
            n_clicks=0,
            draggable="false" if is_locked else "true",
            **{"data-fd-field": f.field_code},  # type: ignore[arg-type]
        )
        if is_placed:
            placed_items.append(card)
        else:
            unplaced_items.append(card)

    parts: list[Any] = []
    if placed_filter in ("all", "unplaced"):
        parts.append(
            html.Div(
                [
                    dmc.Text(f"Chưa gắn lên form ({len(unplaced_items)})", size="xs", fw=700, c="dimmed", mb=4),
                    *(unplaced_items or [dmc.Text("Không có trường nào.", size="xs", c="dimmed", mb="sm")]),
                ],
                **{"data-fd-drop": "unplace"},  # type: ignore[arg-type]
                style={"minHeight": "40px"},
            )
        )
    if placed_filter == "all":
        parts.append(dmc.Divider(my="xs"))
    if placed_filter in ("all", "placed"):
        parts.append(dmc.Text(f"Đã gắn ({len(placed_items)})", size="xs", fw=700, c="dimmed", mb=4))
        parts.extend(placed_items or [dmc.Text("Chưa gắn trường nào.", size="xs", c="dimmed")])
    return parts


def _render_canvas(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    active_tab: int,
    selected_target: dict[str, Any] | None,
    is_locked: bool = False,
    entity_code: str = "",
) -> Any:
    by_code = {f.field_code: f for f in fields}
    tabs = layout_json.get("tabs") or []
    if not tabs:
        return dmc.Text("Chưa có tab nào.", size="sm", c="dimmed")

    safe_tab = min(max(0, active_tab), len(tabs) - 1)
    sel_kind = (selected_target or {}).get("kind")
    sel_field = (selected_target or {}).get("field")
    sel_sec = (selected_target or {}).get("sec")

    tab_btns = [
        dmc.Group(
            [
                dmc.Button(
                    [
                        t.get("label") or t.get("code"),
                        dmc.Badge("Ẩn", size="xs", color="gray", ml=4) if t.get("visible", True) is False else None,
                    ],
                    id={"type": "fd-tab-btn", "idx": idx},
                    variant="filled" if idx == safe_tab else "light",
                    size="xs",
                    h=26,
                )
                for idx, t in enumerate(tabs)
            ]
            + [
                dmc.Button("＋ Tab", id={"type": "fd-canvas-action", "action": "add-tab"}, variant="subtle", size="xs", h=26, disabled=is_locked),
            ],
            gap=6,
            mb="xs",
        )
    ]

    cur_tab = tabs[safe_tab]
    sec_cards = []
    for s_idx, sec in enumerate(cur_tab.get("sections") or []):
        rows = sec.get("rows") or []
        bordered = bool(sec.get("bordered", True))
        is_sec_sel = sel_kind == "section" and sel_sec == s_idx
        row_nodes = []

        row_nodes.append(
            html.Div(
                dmc.Text("Kéo field vào đây để tạo dòng mới", size="xs", c="dimmed", ta="center"),
                **{"data-fd-drop": "gap", "data-fd-tab": str(safe_tab), "data-fd-sec": str(s_idx), "data-fd-row": "-1"},  # type: ignore[arg-type]
                style={"border": "1px dashed var(--mantine-color-gray-4)", "borderRadius": "4px", "padding": "4px", "marginBottom": "6px"},
            )
        )

        for r_idx, row in enumerate(rows):
            total_span = sum(int(c.get("span") or 6) for c in row)
            overflow = total_span > 12
            cols = []
            for c_idx, cell in enumerate(row):
                fc = cell.get("f")
                span = min(12, max(1, int(cell.get("span") or 6)))
                f = by_code.get(fc)
                is_sel = sel_kind == "field" and fc == sel_field
                req = bool(f and f.required)
                is_core_locked = _is_core_locked_field(entity_code, fc)
                label_node = _label_with_required(f.label if f else str(fc), req)
                card_badges: list[Any] = []
                if is_sel and f is not None:
                    card_badges.append(dmc.Badge(f.data_type, size="xs", variant="light", color="blue", tt="none"))
                if f is not None and f.storage == "EXT" and f.show_in_list:
                    card_badges.append(dmc.Badge("Bảng", size="xs", variant="light", color="indigo", tt="none"))
                title_row: Any = (
                    dmc.Group(
                        [label_node, *card_badges],
                        gap=6,
                        wrap="nowrap",
                    )
                    if card_badges
                    else label_node
                )
                meta_txt = f"{fc} · CORE · Form chuẩn" if is_core_locked else f"{fc} · {f.storage if f else '?'}"
                meta_node = (
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:lock", width=11),
                            dmc.Text(meta_txt, size="xs", c="dimmed", ff="monospace"),
                        ],
                        gap=4,
                        wrap="nowrap",
                    )
                    if is_core_locked
                    else dmc.Text(meta_txt, size="xs", c="dimmed", ff="monospace")
                )
                card_style: dict[str, Any] = {
                    "cursor": "pointer",
                    "borderColor": "var(--mantine-color-blue-6)" if is_sel else None,
                    "backgroundColor": "var(--mantine-color-blue-light)" if is_sel else None,
                }
                if req and not is_sel:
                    card_style["borderLeft"] = "3px solid var(--mantine-color-red-5)"

                card = dmc.Paper(
                    [
                        dmc.Group(
                            [
                                html.Div(
                                    [
                                        title_row,
                                        meta_node,
                                    ],
                                    id={"type": "fd-canvas-card", "field": fc},
                                    n_clicks=0,
                                    draggable="false" if is_locked else "true",
                                    style={"flex": 1, "minWidth": 0, "cursor": "pointer"},
                                    **{
                                        "data-fd-field": fc,
                                        "data-fd-drop": "card",
                                        "data-fd-tab": str(safe_tab),
                                        "data-fd-sec": str(s_idx),
                                        "data-fd-row": str(r_idx),
                                        "data-fd-col": str(c_idx),
                                    },
                                ),
                                dmc.Select(
                                    id={"type": "fd-span-select", "field": fc},
                                    data=[{"label": f"{i}/12", "value": str(i)} for i in range(1, 13)],
                                    value=str(span),
                                    size="xs",
                                    w=76,
                                    allowDeselect=False,
                                    disabled=is_locked,
                                ),
                            ],
                            justify="space-between",
                            wrap="nowrap",
                            gap=4,
                        ),
                    ],
                    withBorder=True,
                    p="xs",
                    radius="xs",
                    style=card_style,
                )
                cols.append(dmc.GridCol(card, span=span))

            if total_span < 12:
                cols.append(
                    dmc.GridCol(
                        html.Div(
                            dmc.Text("＋ Cuối dòng", size="xs", c="dimmed", ta="center"),
                            **{  # type: ignore[arg-type]
                                "data-fd-drop": "rowend",
                                "data-fd-tab": str(safe_tab),
                                "data-fd-sec": str(s_idx),
                                "data-fd-row": str(r_idx),
                            },
                            style={"border": "1px dashed var(--mantine-color-gray-4)", "borderRadius": "4px", "padding": "10px 4px"},
                        ),
                        span=12 - total_span,
                    )
                )

            row_box = dmc.Box(
                [
                    dmc.Grid(cols, gutter="xs"),
                    dmc.Text(f"Tổng độ rộng {total_span} > 12", size="xs", c="red", mt=2) if overflow else None,
                ],
                p=4,
                mb="xs",
                style={"border": "1px solid var(--mantine-color-red-6)", "borderRadius": "4px"} if overflow else {},
            )
            row_nodes.append(row_box)

        sec_style: dict[str, Any] = {}
        if is_sec_sel:
            sec_style["borderColor"] = "var(--mantine-color-blue-6)"
        elif not bordered:
            sec_style["borderStyle"] = "dashed"

        sec_cards.append(
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            html.Div(
                                dmc.Group(
                                    [
                                        dmc.Text(str(sec.get("label") or sec.get("code")), fw=600, size="sm"),
                                        dmc.Badge("Ẩn tên", size="xs", color="gray", variant="light") if sec.get("show_title", True) is False else None,
                                        dmc.Badge("Không viền", size="xs", color="gray", variant="light") if not bordered else None,
                                    ],
                                    gap=6,
                                ),
                                id={"type": "fd-sec-header", "idx": s_idx},
                                n_clicks=0,
                                style={"cursor": "pointer", "flex": 1},
                            ),
                            dmc.Group(
                                [
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:arrow-up", width=14),
                                        id={"type": "fd-sec-up", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                        disabled=is_locked,
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:arrow-down", width=14),
                                        id={"type": "fd-sec-down", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                        disabled=is_locked,
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:trash-2", width=14),
                                        id={"type": "fd-sec-del", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                        color="red",
                                        disabled=is_locked,
                                    ),
                                ],
                                gap=2,
                            ),
                        ],
                        justify="space-between",
                        mb="xs",
                    ),
                    *row_nodes,
                ],
                withBorder=True,
                p="sm",
                mb="sm",
                radius="sm",
                style=sec_style,
            )
        )

    return html.Div(
        [
            *tab_btns,
            *sec_cards,
            dmc.Button("＋ Section", id={"type": "fd-canvas-action", "action": "add-sec"}, variant="light", size="xs", fullWidth=True, disabled=is_locked),
        ]
    )


def _render_tab_properties(tab: dict[str, Any], tab_idx: int, total_tabs: int, is_locked: bool = False) -> Any:
    return dmc.Stack(
        [
            dmc.Text("Thuộc tính Tab", fw=700, size="xs", c="blue"),
            dmc.TextInput(id="fd-tab-prop-code-ro", label="Mã Tab", value=str(tab.get("code") or ""), disabled=True, size="xs"),
            dmc.TextInput(id={"type": "fd-tab-prop-val", "prop": "label"}, label="Tên Tab *", value=str(tab.get("label") or ""), debounce=True, size="xs", disabled=is_locked),
            dmc.Switch(id={"type": "fd-tab-prop-chk", "prop": "visible"}, label="Hiển thị Tab trên form", checked=bool(tab.get("visible", True)), size="xs", disabled=is_locked),
            dmc.Divider(),
            dmc.Button(
                "Xóa Tab này",
                id={"type": "fd-prop-action", "action": "del-tab"},
                color="red",
                variant="light",
                size="xs",
                disabled=is_locked or total_tabs <= 1,
                leftSection=DashIconify(icon="lucide:trash-2", width=14),
            ),
        ],
        gap="xs",
    )


def _render_section_properties(sec: dict[str, Any], sec_idx: int, is_locked: bool = False) -> Any:
    return dmc.Stack(
        [
            dmc.Text("Thuộc tính Section", fw=700, size="xs", c="blue"),
            dmc.TextInput(id="fd-sec-prop-code-ro", label="Mã Section", value=str(sec.get("code") or ""), disabled=True, size="xs"),
            dmc.TextInput(id={"type": "fd-sec-prop-val", "prop": "label"}, label="Tên Section *", value=str(sec.get("label") or ""), debounce=True, size="xs", disabled=is_locked),
            dmc.Switch(id={"type": "fd-sec-prop-chk", "prop": "show_title"}, label="Hiện tên Section", checked=bool(sec.get("show_title", True)), size="xs", disabled=is_locked),
            dmc.Switch(id={"type": "fd-sec-prop-chk", "prop": "bordered"}, label="Hiện đường kẻ viền", checked=bool(sec.get("bordered", True)), size="xs", disabled=is_locked),
        ],
        gap="xs",
    )


def _render_field_properties(
    field: FieldMeta,
    all_fields: list[FieldMeta],
    is_placed: bool,
    is_published_field: bool,
    lov_options: list[dict[str, str]],
    is_locked: bool = False,
    is_core_locked: bool = False,
) -> Any:
    other_active = [
        {"label": f"{f.field_code} — {f.label}", "value": f.field_code}
        for f in all_fields
        if f.field_code != field.field_code and f.status == "ACTIVE"
    ]
    vis = field.visible_when or {}
    vis_field = vis.get("field") if isinstance(vis, dict) else None
    vis_op = vis.get("op") if isinstance(vis, dict) else "eq"
    vis_val = vis.get("value") if isinstance(vis, dict) else ""

    move_icons = dmc.Group(
        [
            dmc.Tooltip(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:arrow-left", width=14),
                    id={"type": "fd-prop-action", "action": "move-left"},
                    size="sm",
                    variant="light",
                    disabled=is_locked or not is_placed,
                ),
                label="Đổi sang trái",
            ),
            dmc.Tooltip(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:arrow-right", width=14),
                    id={"type": "fd-prop-action", "action": "move-right"},
                    size="sm",
                    variant="light",
                    disabled=is_locked or not is_placed,
                ),
                label="Đổi sang phải",
            ),
            dmc.Tooltip(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:corner-right-up", width=14),
                    id={"type": "fd-prop-action", "action": "move-up"},
                    size="sm",
                    variant="light",
                    disabled=is_locked or not is_placed,
                ),
                label="Nối lên dòng trên",
            ),
            dmc.Tooltip(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:corner-down-left", width=14),
                    id={"type": "fd-prop-action", "action": "split-row"},
                    size="sm",
                    variant="light",
                    disabled=is_locked or not is_placed,
                ),
                label="Tách xuống dòng riêng",
            ),
            dmc.Button(
                "Gỡ khỏi form" if is_placed else "＋ Đặt vào form",
                id={"type": "fd-prop-action", "action": "toggle-place"},
                size="compact-xs",
                variant="subtle",
                className="rh-hover-border-btn",
                disabled=is_locked,
                ml="auto",
            ),
        ],
        gap=6,
        wrap="nowrap",
    )

    fmt_cfg = field.format_json or {}
    cur_size = str(fmt_cfg.get("size") or "xs")
    cur_bool_widget = str(fmt_cfg.get("bool_widget") or "switch")
    cur_bool_pair = str(fmt_cfg.get("bool_pair") or "true_false")
    bool_cfg_row = (
        dmc.Group(
            [
                dmc.Box(
                    [
                        dmc.Text("Kiểu nút", size="xs", fw=500, mb=4),
                        dmc.SegmentedControl(
                            id={"type": "fd-field-prop-val", "prop": "bool_widget"},
                            data=_BOOL_WIDGET_OPTIONS,
                            value=cur_bool_widget if cur_bool_widget in ("switch", "checkbox") else "switch",
                            size="xs",
                            disabled=is_locked,
                        ),
                    ]
                ),
                dmc.Select(
                    id={"type": "fd-field-prop-val", "prop": "bool_pair"},
                    label="Active / Inactive",
                    data=_BOOL_PAIR_OPTIONS,
                    value=cur_bool_pair if cur_bool_pair in ("true_false", "yes_no", "YES_NO", "Y_N", "1_0") else "true_false",
                    size="xs",
                    allowDeselect=False,
                    disabled=is_locked,
                    style={"flex": 1},
                ),
            ],
            gap="xs",
            align="flex-end",
            wrap="nowrap",
        )
        if field.data_type == "BOOL"
        else None
    )
    return dmc.Stack(
        [
            dmc.Group(
                [
                    dmc.Text("Thuộc tính Field", fw=700, size="xs", c="blue"),
                    dmc.Badge(field.data_type, size="xs", variant="light", color="blue", tt="none"),
                ],
                justify="space-between",
                align="center",
            ),
            dmc.TextInput(
                id={"type": "fd-field-prop-val", "prop": "code"},
                label="Mã field (Enter/rời ô để đổi)",
                value=field.field_code,
                disabled=is_locked or is_core_locked or is_published_field,
                debounce=True,
                size="xs",
            ),
            dmc.TextInput(id={"type": "fd-field-prop-val", "prop": "label"}, label="Nhãn *", value=field.label, debounce=True, size="xs", disabled=is_locked),
            dmc.TextInput(id={"type": "fd-field-prop-val", "prop": "help"}, label="Help text", value=field.help_text or "", debounce=True, size="xs", disabled=is_locked),
            dmc.Group(
                [
                    dmc.Select(
                        id={"type": "fd-field-prop-val", "prop": "dtype"},
                        label="Kiểu dữ liệu",
                        data=[{"label": t, "value": t} for t in VALID_DATA_TYPES],
                        value=field.data_type,
                        size="xs",
                        disabled=is_locked,
                        style={"flex": 1},
                    ),
                    dmc.Select(
                        id={"type": "fd-field-prop-val", "prop": "size"},
                        label="Chiều cao",
                        data=_SIZE_OPTIONS,
                        value=cur_size,
                        size="xs",
                        w=110,
                        allowDeselect=False,
                        disabled=is_locked,
                    ),
                ],
                gap="xs",
                wrap="nowrap",
            ),
            *([bool_cfg_row] if bool_cfg_row is not None else []),
            move_icons,
            dmc.SegmentedControl(
                id={"type": "fd-field-prop-val", "prop": "storage"},
                data=[{"label": "EXT (JSON)", "value": "EXT"}, {"label": "CORE (Cột)", "value": "CORE"}],
                value=field.storage,
                disabled=is_locked or is_core_locked or is_published_field,
                size="xs",
                fullWidth=True,
            ),
            dmc.TextInput(
                id={"type": "fd-field-prop-val", "prop": "col"},
                label="Tên cột DB (khi CORE)",
                value=field.column_name or "",
                disabled=is_locked or is_core_locked or field.storage != "CORE",
                debounce=True,
                size="xs",
            ),
            dmc.Select(
                id={"type": "fd-field-prop-val", "prop": "lov"},
                label="Shared LOV (khi LOV/MULTI_LOV)",
                data=lov_options,
                value=field.lov_code,
                searchable=True,
                clearable=True,
                disabled=is_locked or field.data_type not in ("LOV", "MULTI_LOV"),
                size="xs",
            ),
            dmc.TextInput(id={"type": "fd-field-prop-val", "prop": "default"}, label="Giá trị mặc định", value=field.default_value or "", debounce=True, size="xs", disabled=is_locked),
            dmc.Group(
                [
                    dmc.Checkbox(id={"type": "fd-field-prop-chk", "prop": "req"}, label="Bắt buộc", checked=field.required, size="xs", disabled=is_locked),
                    dmc.Checkbox(id={"type": "fd-field-prop-chk", "prop": "ro"}, label="Chỉ đọc", checked=field.readonly, size="xs", disabled=is_locked),
                    dmc.Checkbox(id={"type": "fd-field-prop-chk", "prop": "imm"}, label="Khóa khi sửa", checked=field.immutable_on_edit, size="xs", disabled=is_locked),
                ],
                gap="xs",
                wrap="wrap",
            ),
            dmc.Switch(
                id={"type": "fd-field-prop-chk", "prop": "show_list"},
                label="Mặc định hiện cột trên bảng",
                description="Người dùng vẫn có thể ẩn/hiện lại trực tiếp ở nút Ẩn/hiện cột trên bảng",
                checked=bool(field.show_in_list),
                size="xs",
                disabled=field.storage != "EXT",
            ),
            dmc.Divider(label="Điều kiện hiển thị", labelPosition="left"),
            dmc.Select(
                id={"type": "fd-field-prop-val", "prop": "vis_field"},
                label="Hiện khi field",
                data=other_active,
                value=vis_field,
                clearable=True,
                size="xs",
                disabled=is_locked,
            ),
            dmc.Group(
                [
                    dmc.Select(
                        id={"type": "fd-field-prop-val", "prop": "vis_op"},
                        label="Toán tử",
                        data=[
                            {"label": "=", "value": "eq"},
                            {"label": "!=", "value": "neq"},
                            {"label": "Trong danh sách", "value": "in"},
                            {"label": "Rỗng", "value": "empty"},
                            {"label": "Không rỗng", "value": "not_empty"},
                        ],
                        value=vis_op or "eq",
                        size="xs",
                        w=120,
                        disabled=is_locked,
                    ),
                    dmc.TextInput(
                        id={"type": "fd-field-prop-val", "prop": "vis_val"},
                        label="Giá trị",
                        value="" if vis_val is None else str(vis_val),
                        debounce=True,
                        size="xs",
                        disabled=is_locked,
                        style={"flex": 1},
                    ),
                ],
                gap="xs",
            ),
            dmc.Divider(),
            dmc.Button("Xóa field khỏi bản nháp", id={"type": "fd-prop-action", "action": "del-field"}, size="xs", color="red", variant="light", disabled=is_locked or is_core_locked),
        ],
        gap="xs",
    )


def layout(**kwargs: Any) -> Any:
    ctx = get_current_ctx()
    if ctx is None:
        return html.Div(
            [
                dcc.Location(id="fd-gate-redirect", href="/login", refresh=True),
                dmc.Alert("Vui lòng đăng nhập để truy cập Form Designer.", color="red", m="md"),
            ]
        )
    st = menu_state(MENU_CODE)
    if st and st.get("removed"):
        return html.Div(
            [
                dcc.Location(id="fd-gate-redirect", href="/forbidden", refresh=True),
                dmc.Alert("Chức năng đã bị gỡ khỏi hệ thống.", color="red", m="md"),
            ]
        )
    if not is_admin(ctx):
        gate = page_gate(ctx, MENU_CODE) or "/forbidden"
        return html.Div(
            [
                dcc.Location(id="fd-gate-redirect", href=gate, refresh=True),
                dmc.Alert("Chỉ Quản trị viên (Admin) mới được truy cập Form Designer.", color="red", m="md"),
            ]
        )

    entities = _ensure_default_entity(ctx.username)
    req_entity = kwargs.get("entity")
    if not req_entity and has_request_context():
        req_entity = request.args.get("entity")
    first_code = _resolve_requested_entity(entities, str(req_entity) if req_entity else None)
    fields, draft_layout = repo.get_draft(first_code)
    pub = repo.get_published(first_code)
    pub_ver = pub[1].version if pub else None
    init_target = {"kind": "field", "field": fields[0].field_code} if fields else {"kind": "tab", "tab": 0}

    return html.Div(
        [
            dcc.Location(id="fd-url", refresh=False),
            dmc.NotificationContainer(id="fd-notif", position="top-right", zIndex=9999),
            dcc.Store(id="fd-entity-store", data=first_code),
            dcc.Store(id="fd-fields-store", data=_fields_to_state(fields)),
            dcc.Store(id="fd-layout-store", data=draft_layout.layout_json),
            dcc.Store(id="fd-active-tab-store", data=0),
            dcc.Store(id="fd-selected-target-store", data=init_target),
            dcc.Store(id="fd-dnd-event", data=None),
            dcc.Store(id="fd-master-collapsed", data=False),
            dcc.Store(id="fd-ent-modal-mode", data="new"),
            # Header gọn nhẹ (không subtitle, nút size xs)
            dmc.Group(
                [
                    dmc.Group(
                        [
                            dmc.ActionIcon(
                                DashIconify(icon="lucide:panel-left", width=15),
                                id="fd-toggle-master-btn",
                                size="sm",
                                variant="light",
                            ),
                            dmc.Title("Form Designer", order=4),
                        ],
                        gap="xs",
                    ),
                    dmc.Group(
                        [
                            dmc.Button("Phiên bản", id="fd-versions-btn", leftSection=DashIconify(icon="lucide:history", width=14), variant="subtle", size="xs", h=26, px="xs"),
                            dmc.Button("Metadata JSON", id="fd-json-btn", leftSection=DashIconify(icon="lucide:braces", width=14), variant="subtle", size="xs", h=26, px="xs"),
                            dmc.Button("Xem trước (Dry-run)", id="fd-preview-btn", leftSection=DashIconify(icon="lucide:eye", width=14), variant="light", size="xs", h=26, px="xs"),
                            dmc.Button("Chuyển về Draft", id="fd-unpublish-btn", leftSection=DashIconify(icon="lucide:undo-2", width=14), variant="light", color="orange", size="xs", h=26, px="xs", disabled=pub_ver is None),
                            dmc.Button("Publish", id="fd-publish-btn", leftSection=DashIconify(icon="lucide:rocket", width=14), size="xs", h=26, px="sm", disabled=pub_ver is not None),
                        ],
                        gap=6,
                    ),
                ],
                justify="space-between",
                wrap="wrap",
                gap="xs",
                mb="xs",
                style={"flexShrink": 0},
            ),
            # Thân Master - Detail 4 phần nằm gọn trong viewport
            html.Div(
                [
                    # Master: Danh sách Entity
                    dmc.Paper(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Entity", fw=700, size="xs"),
                                    dmc.Button("＋ Entity", id="fd-add-ent-btn", size="xs", h=24, px="xs"),
                                ],
                                justify="space-between",
                                mb="xs",
                            ),
                            html.Div(
                                _render_master_entities(entities, first_code),
                                id="fd-master-list",
                                style={"flex": 1, "overflowY": "auto"},
                            ),
                        ],
                        id="fd-master-col",
                        withBorder=True,
                        p="xs",
                        radius="sm",
                        style={"width": "185px", "flexShrink": 0, "display": "flex", "flexDirection": "column", "height": "100%"},
                    ),
                    # Detail cột 1: Palette Field
                    dmc.Paper(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Trường dữ liệu", fw=700, size="xs"),
                                    dmc.Button("＋ Field", id="fd-add-field-btn", size="xs", h=24, px="xs", disabled=pub_ver is not None),
                                ],
                                justify="space-between",
                                mb=6,
                            ),
                            dmc.TextInput(id="fd-search-input", placeholder="Tìm mã hoặc nhãn...", debounce=300, size="xs", mb=6),
                            dmc.SegmentedControl(
                                id="fd-placed-filter",
                                data=[
                                    {"label": "Tất cả", "value": "all"},
                                    {"label": "Chưa gắn", "value": "unplaced"},
                                    {"label": "Đã gắn", "value": "placed"},
                                ],
                                value="all",
                                size="xs",
                                fullWidth=True,
                                mb="xs",
                            ),
                            html.Div(id="fd-palette-wrap", style={"flex": 1, "overflowY": "auto"}),
                        ],
                        withBorder=True,
                        p="xs",
                        radius="sm",
                        style={"width": "235px", "flexShrink": 0, "display": "flex", "flexDirection": "column", "height": "100%"},
                    ),
                    # Detail cột 2: Canvas 12 cột
                    dmc.Paper(
                        html.Div(id="fd-canvas-wrap", style={"height": "100%", "overflowY": "auto"}),
                        withBorder=True,
                        p="xs",
                        radius="sm",
                        style={"flex": 1, "minWidth": 0, "height": "100%"},
                    ),
                    # Detail cột 3: Panel thuộc tính
                    dmc.Paper(
                        html.Div(id="fd-prop-wrap", style={"height": "100%", "overflowY": "auto"}),
                        withBorder=True,
                        p="xs",
                        radius="sm",
                        style={"width": "285px", "flexShrink": 0, "height": "100%"},
                    ),
                ],
                style={"display": "flex", "gap": "8px", "flex": 1, "minHeight": 0, "overflow": "hidden", "width": "100%"},
            ),
            # Footer cố định đáy
            dmc.Paper(id="fd-validator-bar", withBorder=True, p="xs", mt="xs", radius="sm", style={"flexShrink": 0}),
            # Modal Tạo / Sửa Entity
            dmc.Modal(
                id="fd-entity-modal",
                title="Đăng ký / Sửa Entity",
                size="md",
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            dmc.TextInput(id="fd-ent-code-in", label="Mã Entity *", placeholder="VD: DATA_SOURCE", size="xs"),
                            dmc.TextInput(id="fd-ent-name-in", label="Tên biểu mẫu *", placeholder="VD: Nguồn dữ liệu", size="xs"),
                            dmc.Select(
                                id="fd-ent-table-in",
                                label="Bảng DB vật lý *",
                                data=[{"label": t, "value": t} for t in _all_db_tables()],
                                searchable=True,
                                size="xs",
                            ),
                            dmc.Group(
                                [
                                    dmc.Select(
                                        id="fd-ent-pk-in",
                                        label="Cột khóa chính *",
                                        data=[{"value": "ID", "label": "ID", "is_pk": True}],
                                        value="ID",
                                        searchable=True,
                                        allowDeselect=False,
                                        size="xs",
                                        style={"flex": 1},
                                        renderOption={"function": "renderEntityPkOption"},
                                    ),
                                    dmc.TextInput(id="fd-ent-ext-in", label="Cột EXT JSON", value="EXT_ATTRS", size="xs", style={"flex": 1}),
                                ],
                                gap="xs",
                            ),
                            dmc.TextInput(id="fd-ent-menu-in", label="Mã Menu phân quyền", placeholder="Tùy chọn", size="xs"),
                            dmc.Group(
                                [
                                    dmc.Button("Xóa Entity", id="fd-ent-del-btn", color="red", variant="light", size="xs"),
                                    dmc.Button("Lưu Entity", id="fd-ent-save-btn", size="xs"),
                                ],
                                justify="space-between",
                                mt="xs",
                            ),
                        ],
                        gap="xs",
                    )
                ],
            ),
            # Modal Xem trước (Dry-run)
            dmc.Modal(
                id="fd-preview-modal",
                title="Xem trước & Kiểm tra Lưu thử (Dry-run)",
                size="lg",
                opened=False,
                children=[
                    html.Div(id="fd-preview-content"),
                    dmc.Group(
                        [dmc.Button("Kiểm tra & Lưu thử (Dry-run)", id="fd-dryrun-btn", size="xs")],
                        justify="flex-end",
                        mt="sm",
                    ),
                    html.Div(id="fd-dryrun-result", className="mt-2"),
                ],
            ),
            dmc.Modal(
                id="fd-json-modal",
                title="Metadata JSON (Bản nháp)",
                size="lg",
                opened=False,
                children=[dmc.Code(id="fd-json-code", block=True)],
            ),
            dmc.Modal(
                id="fd-versions-modal",
                title="Lịch sử phiên bản",
                size="lg",
                opened=False,
                children=[html.Div(id="fd-versions-content")],
            ),
        ],
        style={"height": "calc(100vh - 68px)", "display": "flex", "flexDirection": "column", "padding": "8px 12px", "overflow": "hidden"},
    )


@callback(
    Output("fd-master-col", "style"),
    Output("fd-master-collapsed", "data"),
    Input("fd-toggle-master-btn", "n_clicks"),
    State("fd-master-collapsed", "data"),
    prevent_initial_call=True,
)
def _toggle_master_panel(n_clicks: int | None, collapsed: bool | None) -> tuple[dict[str, Any], bool]:
    if not n_clicks:
        raise PreventUpdate
    new_state = not bool(collapsed)
    if new_state:
        return {"display": "none"}, True
    return {"width": "185px", "flexShrink": 0, "display": "flex", "flexDirection": "column", "height": "100%"}, False


@callback(
    Output("fd-entity-modal", "opened"),
    Output("fd-ent-modal-mode", "data"),
    Output("fd-ent-code-in", "value"),
    Output("fd-ent-code-in", "disabled"),
    Output("fd-ent-name-in", "value"),
    Output("fd-ent-table-in", "value"),
    Output("fd-ent-pk-in", "data"),
    Output("fd-ent-pk-in", "value"),
    Output("fd-ent-ext-in", "value"),
    Output("fd-ent-menu-in", "value"),
    Output("fd-ent-del-btn", "disabled"),
    Input("fd-add-ent-btn", "n_clicks"),
    Input({"type": "fd-ent-edit", "code": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def _open_entity_modal(_add_clicks: Any, _edit_clicks: Any) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    trig = dash_ctx.triggered_id
    if trig == "fd-add-ent-btn":
        pk_opts, _ = _table_pk_column_options(None, "ID")
        return True, "new", "", False, "", None, pk_opts, "ID", "EXT_ATTRS", "", True
    if isinstance(trig, dict) and trig.get("type") == "fd-ent-edit":
        val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not val:
            raise PreventUpdate
        ent = repo.get_entity(str(trig["code"]), use_cache=False)
        if ent is None:
            raise PreventUpdate
        pk_opts, _ = _table_pk_column_options(ent.table_name, ent.pk_column)
        return (
            True,
            "edit",
            ent.entity_code,
            True,
            ent.entity_name,
            ent.table_name,
            pk_opts,
            ent.pk_column,
            ent.ext_column,
            ent.menu_code or "",
            False,
        )
    raise PreventUpdate


@callback(
    Output("fd-ent-pk-in", "data", allow_duplicate=True),
    Output("fd-ent-pk-in", "value", allow_duplicate=True),
    Input("fd-ent-table-in", "value"),
    State("fd-ent-modal-mode", "data"),
    State("fd-ent-pk-in", "value"),
    prevent_initial_call=True,
)
def _autofill_entity_pk(
    table_name: str | None,
    modal_mode: str | None = None,
    pk_in: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not table_name:
        opts, _ = _table_pk_column_options(None, "ID")
        return opts, "ID"
    tname = str(table_name)
    cur_pk = (pk_in or "").strip()
    _, native_vals = _table_pk_column_options(tname)
    table_cols_upper = {c.upper() for c in _table_columns_for(tname)}
    cur_parts = [p.strip() for p in cur_pk.split(",") if p.strip()]
    cur_is_valid_for_table = bool(cur_pk) and (
        cur_pk in native_vals
        or (bool(cur_parts) and all(p.upper() in table_cols_upper for p in cur_parts))
    )
    next_val = _table_pk_for(tname) if (modal_mode == "new" or not cur_is_valid_for_table) else cur_pk
    opts, _ = _table_pk_column_options(tname, next_val)
    return opts, next_val


@callback(
    Output("fd-entity-modal", "opened", allow_duplicate=True),
    Output("fd-master-list", "children", allow_duplicate=True),
    Output("fd-entity-store", "data", allow_duplicate=True),
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-active-tab-store", "data", allow_duplicate=True),
    Output("fd-selected-target-store", "data", allow_duplicate=True),
    Output("fd-unpublish-btn", "disabled", allow_duplicate=True),
    Output("fd-publish-btn", "disabled", allow_duplicate=True),
    Output("fd-add-field-btn", "disabled", allow_duplicate=True),
    Output("fd-notif", "sendNotifications", allow_duplicate=True),
    Input("fd-ent-save-btn", "n_clicks"),
    Input("fd-ent-del-btn", "n_clicks"),
    Input({"type": "fd-ent-item", "code": ALL}, "n_clicks"),
    State("fd-ent-code-in", "value"),
    State("fd-ent-name-in", "value"),
    State("fd-ent-table-in", "value"),
    State("fd-ent-pk-in", "value"),
    State("fd-ent-ext-in", "value"),
    State("fd-ent-menu-in", "value"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _handle_master_entity_actions(
    _save_clicks: Any,
    _del_clicks: Any,
    _item_clicks: Any,
    code_in: str | None,
    name_in: str | None,
    table_in: str | None,
    pk_in: str | None,
    ext_in: str | None,
    menu_in: str | None,
    cur_entity: str | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    trig = dash_ctx.triggered_id
    target_code = cur_entity or "LOV"
    modal_open: Any = no_update
    notif: Any = no_update

    if trig == "fd-ent-save-btn":
        code = (code_in or "").strip().upper()
        name = (name_in or "").strip()
        if not code or not name or not table_in:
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
                no_update,
                [toast_error("Vui lòng nhập Mã Entity, Tên biểu mẫu và Bảng DB.")],
            )
        if str(table_in) not in set(_all_db_tables()):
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
                no_update,
                [toast_error(f"Bảng DB '{table_in}' không hợp lệ hoặc không tồn tại.")],
            )
        table_cols = _table_columns_for(str(table_in))
        table_col_by_upper = {c.upper(): c for c in table_cols}
        pk_parts = [p.strip() for p in (pk_in or "").split(",") if p.strip()]
        invalid_pk_cols = [p for p in pk_parts if p.upper() not in table_col_by_upper]
        if not pk_parts or invalid_pk_cols:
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
                no_update,
                [toast_error(f"Cột khóa chính '{pk_in or ''}' không thuộc bảng '{table_in}'.")],
            )
        normalized_pk = ",".join(table_col_by_upper[p.upper()] for p in pk_parts)
        repo.upsert_entity(
            EntityMeta(
                entity_code=code,
                entity_name=name,
                table_name=str(table_in),
                pk_column=normalized_pk,
                ext_column=(ext_in or "EXT_ATTRS").strip() or "EXT_ATTRS",
                menu_code=(menu_in or "").strip() or None,
            ),
            actor=ctx.username,
        )
        target_code = code
        modal_open = False
        notif = [toast_success(f"Đã lưu Entity {code}.")]
    elif trig == "fd-ent-del-btn":
        code = (code_in or "").strip().upper()
        if code:
            repo.delete_entity(code)
            notif = [toast_success(f"Đã xóa Entity {code}.")]
        entities_left = repo.list_entities(active_only=False)
        target_code = entities_left[0].entity_code if entities_left else ""
        modal_open = False
    elif isinstance(trig, dict) and trig.get("type") == "fd-ent-item":
        val = _triggered_value(trig)
        if not val:
            raise PreventUpdate
        target_code = str(trig["code"])

    entities = repo.list_entities(active_only=False)
    master_children = _render_master_entities(entities, target_code)
    if not target_code:
        return modal_open, master_children, "", [], default_layout(), 0, None, True, True, True, notif

    fields, draft_layout = repo.get_draft(target_code)
    pub = repo.get_published(target_code)
    is_locked = pub is not None
    init_target = {"kind": "field", "field": fields[0].field_code} if fields else {"kind": "tab", "tab": 0}
    return (
        modal_open,
        master_children,
        target_code,
        _fields_to_state(fields),
        draft_layout.layout_json,
        0,
        init_target,
        not is_locked,
        is_locked,
        is_locked,
        notif,
    )


@callback(
    Output("fd-palette-wrap", "children"),
    Output("fd-canvas-wrap", "children"),
    Output("fd-validator-bar", "children"),
    Input("fd-fields-store", "data"),
    Input("fd-layout-store", "data"),
    Input("fd-active-tab-store", "data"),
    Input("fd-selected-target-store", "data"),
    Input("fd-search-input", "value"),
    Input("fd-placed-filter", "value"),
    Input("fd-publish-btn", "disabled"),
    State("fd-entity-store", "data"),
)
def _render_designer_views(
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    active_tab: int | None,
    selected_target: dict[str, Any] | None,
    search: str | None,
    placed_filter: str | None,
    _pub_disabled: bool | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not entity_code:
        return [dmc.Text("Chọn hoặc tạo Entity ở danh sách bên trái.", size="xs", c="dimmed")], [], dmc.Text("Chưa chọn Entity.", size="xs")
    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = layout_json or default_layout()
    sel_field = (selected_target or {}).get("field") if (selected_target or {}).get("kind") == "field" else None
    is_locked = repo.get_published(entity_code) is not None

    palette = _render_palette(fields, layout_data, sel_field, search or "", placed_filter or "all", is_locked=is_locked, entity_code=entity_code)
    canvas = _render_canvas(fields, layout_data, int(active_tab or 0), selected_target, is_locked=is_locked, entity_code=entity_code)

    ent = repo.get_entity(entity_code)
    val_res: dict[str, list[dict[str, Any]]] = {"errors": [], "warnings": []}
    if ent:
        val_res = validate_config(
            ent,
            fields,
            layout_data,
            table_columns=_table_columns_for(ent.table_name),
            active_lov_codes=_active_lov_codes(ctx),
        )
    errs = val_res["errors"]
    warns = val_res["warnings"]
    bar = dmc.Group(
        [
            dmc.Badge(f"{len(errs)} lỗi", color="red" if errs else "green", variant="light", size="sm"),
            dmc.Badge(f"{len(warns)} cảnh báo", color="yellow" if warns else "gray", variant="light", size="sm"),
            dmc.Text(errs[0]["message"] if errs else (warns[0]["message"] if warns else "Cấu hình hợp lệ, sẵn sàng Publish."), size="xs", c="red" if errs else "dimmed"),
        ],
        gap="xs",
    )
    return palette, canvas, bar


@callback(
    Output("fd-prop-wrap", "children"),
    Input("fd-selected-target-store", "data"),
    Input("fd-active-tab-store", "data"),
    Input("fd-publish-btn", "disabled"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
)
def _render_prop_panel(
    selected_target: dict[str, Any] | None,
    active_tab: int | None,
    _pub_disabled: bool | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not entity_code:
        return []
    layout_data = layout_json or default_layout()
    tabs = layout_data.get("tabs") or []
    t_idx = min(max(0, int(active_tab or 0)), len(tabs) - 1) if tabs else 0
    kind = (selected_target or {}).get("kind", "field")
    pub = repo.get_published(entity_code)
    is_locked = pub is not None

    if kind == "tab" and tabs:
        return _render_tab_properties(tabs[t_idx], t_idx, len(tabs), is_locked=is_locked)

    if kind == "section" and tabs:
        secs = tabs[t_idx].get("sections") or []
        s_idx = int((selected_target or {}).get("sec", 0))
        if 0 <= s_idx < len(secs):
            return _render_section_properties(secs[s_idx], s_idx, is_locked=is_locked)

    sel_field = (selected_target or {}).get("field")
    fields = _fields_from_state(raw_fields or [], entity_code)
    target = next((f for f in fields if f.field_code == sel_field), None)
    if target is None:
        return dmc.Text("Chọn Tab, Section hoặc Field để cấu hình.", size="xs", c="dimmed")

    placed = set(placed_field_codes(layout_data))
    ever_pub_codes = repo.list_ever_published_field_codes(entity_code)
    is_core_locked = _is_core_locked_field(entity_code, target.field_code)
    lov_opts = list_lov_selector_options(ctx)
    return _render_field_properties(
        target,
        fields,
        is_placed=bool(sel_field and sel_field in placed),
        is_published_field=bool(sel_field and (is_core_locked or sel_field in ever_pub_codes)),
        lov_options=lov_opts,
        is_locked=is_locked,
        is_core_locked=is_core_locked,
    )


@callback(
    Output("fd-layout-store", "data", allow_duplicate=True),
    Input({"type": "fd-span-select", "field": ALL}, "value"),
    State({"type": "fd-span-select", "field": ALL}, "id"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _handle_span_select_change(
    span_vals: list[str | None] | None,
    span_ids: list[dict[str, str]] | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not entity_code or not dash_ctx.triggered:
        raise PreventUpdate
    if repo.get_published(entity_code) is not None:
        raise PreventUpdate
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict) or trig.get("type") != "fd-span-select":
        raise PreventUpdate
    fc = str(trig.get("field") or "")
    new_val = None
    for id_obj, val in zip(span_ids or [], span_vals or [], strict=False):
        if id_obj and id_obj.get("field") == fc:
            new_val = val
            break
    if not new_val:
        raise PreventUpdate
    new_span = int(new_val)
    layout_data = layout_json or default_layout()
    # Chỉ lưu nếu span thực sự thay đổi so với layout hiện tại (tránh trigger thừa khi mount)
    cur_span = None
    for tab in layout_data.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f") == fc:
                        cur_span = int(cell.get("span") or 6)
    if cur_span == new_span:
        raise PreventUpdate
    fields = _fields_from_state(raw_fields or [], entity_code)
    updated_layout = set_span(layout_data, fc, new_span)
    repo.save_draft(entity_code, fields, updated_layout, actor=ctx.username)
    return updated_layout


def _triggered_value(trig_id: Any) -> Any:
    """Lấy giá trị của input vừa kích hoạt (fallback qua inputs_list khi dict ID chứa ký tự Unicode)."""
    if dash_ctx.triggered:
        val = dash_ctx.triggered[0].get("value")
        if val is not None:
            return val
    for group in dash_ctx.inputs_list:
        items = group if isinstance(group, list) else [group]
        for item in items:
            if isinstance(item, dict) and item.get("id") == trig_id:
                return item.get("value")
    return None


@callback(
    Output("fd-selected-target-store", "data", allow_duplicate=True),
    Input({"type": "fd-palette-item", "field": ALL}, "n_clicks"),
    Input({"type": "fd-canvas-card", "field": ALL}, "n_clicks"),
    Input({"type": "fd-sec-header", "idx": ALL}, "n_clicks"),
    State("fd-active-tab-store", "data"),
    prevent_initial_call=True,
)
def _handle_selection_click(
    _pal_clicks: Any,
    _card_clicks: Any,
    _sec_clicks: Any,
    active_tab: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    trig_val = _triggered_value(trig)
    if not trig_val:
        raise PreventUpdate
    t = trig.get("type")
    if t in ("fd-palette-item", "fd-canvas-card"):
        return {"kind": "field", "field": str(trig["field"])}
    if t == "fd-sec-header":
        return {"kind": "section", "tab": int(active_tab or 0), "sec": int(trig["idx"])}
    raise PreventUpdate


@callback(
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-selected-target-store", "data", allow_duplicate=True),
    Output("fd-active-tab-store", "data", allow_duplicate=True),
    Input("fd-add-field-btn", "n_clicks"),
    Input({"type": "fd-canvas-action", "action": ALL}, "n_clicks"),
    Input({"type": "fd-prop-action", "action": ALL}, "n_clicks"),
    Input({"type": "fd-tab-btn", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-sec-up", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-sec-down", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-sec-del", "idx": ALL}, "n_clicks"),
    Input("fd-dnd-event", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-selected-target-store", "data"),
    State("fd-active-tab-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _handle_canvas_and_layout_actions(
    _add_f: Any,
    _canvas_actions: Any,
    _prop_actions: Any,
    _tab_clicks: Any,
    _sec_up: Any,
    _sec_down: Any,
    _sec_del: Any,
    dnd_evt: dict[str, Any] | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    selected_target: dict[str, Any] | None,
    active_tab: int | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not entity_code:
        raise PreventUpdate
    trig = dash_ctx.triggered_id
    if trig is None:
        raise PreventUpdate
    is_tab_switch = isinstance(trig, dict) and trig.get("type") == "fd-tab-btn"
    if not is_tab_switch and repo.get_published(entity_code) is not None:
        raise PreventUpdate

    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = copy.deepcopy(layout_json or default_layout())
    cur_tab = int(active_tab or 0)
    target = copy.deepcopy(selected_target)
    sel_field = target.get("field") if isinstance(target, dict) and target.get("kind") == "field" else None
    changed_draft = False

    if trig == "fd-add-field-btn":
        fields, new_code = add_field(fields, entity_code)
        target = {"kind": "field", "field": new_code}
        changed_draft = True
    elif trig == "fd-dnd-event" and isinstance(dnd_evt, dict) and dnd_evt.get("field"):
        fc = str(dnd_evt["field"])
        kind = dnd_evt.get("kind")
        f_obj = next((f for f in fields if f.field_code == fc), None)
        span = default_span_for(f_obj.data_type if f_obj else "TEXT")
        if kind == "unplace":
            layout_data = unplace_field(layout_data, fc)
        elif kind == "gap":
            layout_data = place_field(layout_data, fc, tab_idx=int(dnd_evt.get("tab", 0)), sec_idx=int(dnd_evt.get("sec", 0)), row_idx=None, span=span)
        elif kind == "rowend":
            layout_data = place_field(layout_data, fc, tab_idx=int(dnd_evt.get("tab", 0)), sec_idx=int(dnd_evt.get("sec", 0)), row_idx=dnd_evt.get("row"), span=span)
        elif kind == "card":
            layout_data = place_field(layout_data, fc, tab_idx=int(dnd_evt.get("tab", 0)), sec_idx=int(dnd_evt.get("sec", 0)), row_idx=dnd_evt.get("row"), col_idx=dnd_evt.get("col"), span=span)
        target = {"kind": "field", "field": fc}
        changed_draft = True
    elif isinstance(trig, dict):
        t = trig.get("type")
        trig_val = _triggered_value(trig)
        if not trig_val:
            raise PreventUpdate
        if t == "fd-canvas-action":
            act = trig.get("action")
            if act == "add-tab":
                layout_data = add_tab(layout_data)
                cur_tab = len(layout_data.get("tabs") or []) - 1
                target = {"kind": "tab", "tab": cur_tab}
                changed_draft = True
            elif act == "add-sec":
                layout_data = add_section(layout_data, cur_tab)
                secs = (layout_data.get("tabs") or [])[cur_tab].get("sections") or []
                target = {"kind": "section", "tab": cur_tab, "sec": max(0, len(secs) - 1)}
                changed_draft = True
        elif t == "fd-prop-action":
            act = trig.get("action")
            if act == "del-tab":
                layout_data = remove_tab(layout_data, cur_tab)
                cur_tab = max(0, cur_tab - 1)
                target = {"kind": "tab", "tab": cur_tab}
                changed_draft = True
            elif act == "move-left" and sel_field:
                layout_data = move_in_row(layout_data, sel_field, "left")
                changed_draft = True
            elif act == "move-right" and sel_field:
                layout_data = move_in_row(layout_data, sel_field, "right")
                changed_draft = True
            elif act == "move-up" and sel_field:
                layout_data = move_to_prev_row(layout_data, sel_field)
                changed_draft = True
            elif act == "split-row" and sel_field:
                layout_data = split_to_new_row(layout_data, sel_field)
                changed_draft = True
            elif act == "toggle-place" and sel_field:
                if sel_field in set(placed_field_codes(layout_data)):
                    layout_data = unplace_field(layout_data, sel_field)
                else:
                    f_obj = next((f for f in fields if f.field_code == sel_field), None)
                    layout_data = place_field(layout_data, sel_field, tab_idx=cur_tab, sec_idx=0, span=default_span_for(f_obj.data_type if f_obj else "TEXT"))
                changed_draft = True
            elif act == "del-field" and sel_field:
                if _is_core_locked_field(entity_code, sel_field):
                    raise PreventUpdate
                fields, layout_data = delete_field(fields, layout_data, sel_field)
                target = {"kind": "field", "field": fields[0].field_code} if fields else {"kind": "tab", "tab": cur_tab}
                changed_draft = True
        elif t == "fd-tab-btn":
            cur_tab = int(trig["idx"])
            target = {"kind": "tab", "tab": cur_tab}
        elif t == "fd-sec-up":
            layout_data = move_section(layout_data, cur_tab, int(trig["idx"]), -1)
            changed_draft = True
        elif t == "fd-sec-down":
            layout_data = move_section(layout_data, cur_tab, int(trig["idx"]), +1)
            changed_draft = True
        elif t == "fd-sec-del":
            layout_data = remove_section(layout_data, cur_tab, int(trig["idx"]))
            target = {"kind": "tab", "tab": cur_tab}
            changed_draft = True

    if changed_draft:
        repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
        return _fields_to_state(fields), layout_data, target, cur_tab
    return no_update, no_update, target, cur_tab


@callback(
    Output("fd-layout-store", "data", allow_duplicate=True),
    Input({"type": "fd-tab-prop-val", "prop": ALL}, "value"),
    Input({"type": "fd-tab-prop-chk", "prop": ALL}, "checked"),
    State({"type": "fd-tab-prop-val", "prop": ALL}, "id"),
    State({"type": "fd-tab-prop-chk", "prop": ALL}, "id"),
    State("fd-active-tab-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _update_tab_properties(
    vals: list[Any] | None,
    chks: list[Any] | None,
    val_ids: list[dict[str, str]] | None,
    chk_ids: list[dict[str, str]] | None,
    active_tab: int | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not entity_code or not dash_ctx.triggered:
        raise PreventUpdate
    if repo.get_published(entity_code) is not None:
        raise PreventUpdate
    vmap = {i["prop"]: v for i, v in zip(val_ids or [], vals or [], strict=False) if i and i.get("prop")}
    cmap = {i["prop"]: v for i, v in zip(chk_ids or [], chks or [], strict=False) if i and i.get("prop")}
    if not vmap and not cmap:
        raise PreventUpdate
    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = update_tab_props(
        layout_json or default_layout(),
        int(active_tab or 0),
        label=vmap.get("label"),
        visible=cmap.get("visible"),
    )
    if layout_data == (layout_json or default_layout()):
        raise PreventUpdate
    repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
    return layout_data


@callback(
    Output("fd-layout-store", "data", allow_duplicate=True),
    Input({"type": "fd-sec-prop-val", "prop": ALL}, "value"),
    Input({"type": "fd-sec-prop-chk", "prop": ALL}, "checked"),
    State({"type": "fd-sec-prop-val", "prop": ALL}, "id"),
    State({"type": "fd-sec-prop-chk", "prop": ALL}, "id"),
    State("fd-selected-target-store", "data"),
    State("fd-active-tab-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _update_section_properties(
    vals: list[Any] | None,
    chks: list[Any] | None,
    val_ids: list[dict[str, str]] | None,
    chk_ids: list[dict[str, str]] | None,
    selected_target: dict[str, Any] | None,
    active_tab: int | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not entity_code or not dash_ctx.triggered or not isinstance(selected_target, dict) or selected_target.get("kind") != "section":
        raise PreventUpdate
    if repo.get_published(entity_code) is not None:
        raise PreventUpdate
    vmap = {i["prop"]: v for i, v in zip(val_ids or [], vals or [], strict=False) if i and i.get("prop")}
    cmap = {i["prop"]: v for i, v in zip(chk_ids or [], chks or [], strict=False) if i and i.get("prop")}
    if not vmap and not cmap:
        raise PreventUpdate
    sec_idx = int(selected_target.get("sec", 0))
    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = update_section_props(
        layout_json or default_layout(),
        int(active_tab or 0),
        sec_idx,
        label=vmap.get("label"),
        bordered=cmap.get("bordered"),
        show_title=cmap.get("show_title"),
    )
    if layout_data == (layout_json or default_layout()):
        raise PreventUpdate
    repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
    return layout_data


@callback(
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-selected-target-store", "data", allow_duplicate=True),
    Output("fd-notif", "sendNotifications", allow_duplicate=True),
    Input({"type": "fd-field-prop-val", "prop": ALL}, "value"),
    Input({"type": "fd-field-prop-chk", "prop": ALL}, "checked"),
    State({"type": "fd-field-prop-val", "prop": ALL}, "id"),
    State({"type": "fd-field-prop-chk", "prop": ALL}, "id"),
    State("fd-selected-target-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _update_field_properties(
    vals: list[Any] | None,
    chks: list[Any] | None,
    val_ids: list[dict[str, str]] | None,
    chk_ids: list[dict[str, str]] | None,
    selected_target: dict[str, Any] | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not entity_code or not dash_ctx.triggered or not isinstance(selected_target, dict) or selected_target.get("kind") != "field":
        raise PreventUpdate
    selected_field = selected_target.get("field")
    if not selected_field:
        raise PreventUpdate
    vmap = {i["prop"]: v for i, v in zip(val_ids or [], vals or [], strict=False) if i and i.get("prop")}
    cmap = {i["prop"]: v for i, v in zip(chk_ids or [], chks or [], strict=False) if i and i.get("prop")}
    if not vmap and not cmap:
        raise PreventUpdate

    fields = _fields_from_state(raw_fields or [], entity_code)
    target = next((f for f in fields if f.field_code == selected_field), None)
    if target is None:
        raise PreventUpdate

    if repo.get_published(entity_code) is not None:
        trig_id = getattr(dash_ctx, "triggered_id", None)
        if (
            isinstance(trig_id, dict)
            and trig_id.get("type") == "fd-field-prop-chk"
            and trig_id.get("prop") == "show_list"
            and target.storage == "EXT"
            and "show_list" in cmap
        ):
            new_show = bool(cmap["show_list"])
            if new_show == bool(target.show_in_list):
                raise PreventUpdate
            target.show_in_list = new_show
            repo.update_field_show_in_list(entity_code, target.field_code, new_show, actor=ctx.username)
            return (
                _fields_to_state(fields),
                no_update,
                no_update,
                [toast_success("Đã cập nhật mặc định hiển thị cột trên bảng.")],
            )
        raise PreventUpdate

    layout_data = copy.deepcopy(layout_json or default_layout())
    before_snapshot = repo.field_to_dict(target)

    ever_published_codes = repo.list_ever_published_field_codes(entity_code)
    is_core_locked = _is_core_locked_field(entity_code, str(selected_field))
    is_field_locked = is_core_locked or (str(selected_field) in ever_published_codes)

    code_val = vmap.get("code")
    label_val = vmap.get("label")
    help_val = vmap.get("help")
    dtype_val = vmap.get("dtype")
    size_val = vmap.get("size")
    storage_val = vmap.get("storage")
    col_val = vmap.get("col")
    lov_val = vmap.get("lov")
    default_val = vmap.get("default")
    vis_field = vmap.get("vis_field")
    vis_op = vmap.get("vis_op")
    vis_val = vmap.get("vis_val")

    target.label = (label_val or "").strip() or target.label
    target.help_text = help_val or None
    if dtype_val and dtype_val != target.data_type:
        target.data_type = dtype_val
        target.default_value = None
    fmt = dict(target.format_json or {})
    if size_val in ("xs", "sm", "md", "lg"):
        fmt["size"] = str(size_val)
    if target.data_type == "BOOL":
        bw = vmap.get("bool_widget")
        bp = vmap.get("bool_pair")
        if bw in ("switch", "checkbox"):
            fmt["bool_widget"] = str(bw)
        elif "bool_widget" not in fmt:
            fmt["bool_widget"] = "switch"
        if bp in ("true_false", "yes_no", "YES_NO", "Y_N", "1_0"):
            fmt["bool_pair"] = str(bp)
        elif "bool_pair" not in fmt:
            fmt["bool_pair"] = "true_false"
    else:
        fmt.pop("bool_widget", None)
        fmt.pop("bool_pair", None)
    target.format_json = fmt
    if not is_field_locked:
        if storage_val == "CORE":
            target.storage = "CORE"
        elif storage_val == "EXT":
            target.storage = "EXT"
    if not is_core_locked:
        if target.storage == "EXT":
            target.column_name = None
        else:
            target.column_name = (col_val or "").strip() or None
    if target.data_type not in ("LOV", "MULTI_LOV"):
        target.lov_code = None
    else:
        target.lov_code = lov_val or None
    target.default_value = default_val if default_val not in (None, "") else None
    target.required = bool(cmap.get("req", target.required))
    target.readonly = bool(cmap.get("ro", target.readonly))
    target.immutable_on_edit = bool(cmap.get("imm", target.immutable_on_edit))
    if target.storage == "EXT":
        target.show_in_list = bool(cmap.get("show_list", target.show_in_list))
    if vis_field:
        op = vis_op or "eq"
        clean_vis_val = "" if op in ("empty", "not_empty") else ("" if vis_val is None else str(vis_val).strip())
        target.visible_when = {"field": vis_field, "op": op, "value": clean_vis_val}
    else:
        target.visible_when = None

    new_sel = selected_field
    notif: Any = no_update
    if not is_field_locked and code_val and str(code_val).strip().upper() != selected_field:
        new_code = str(code_val).strip().upper()
        if not _FIELD_CODE_RE.match(new_code):
            notif = [toast_error(f"Mã field '{new_code}' sai định dạng (chỉ gồm A-Z, 0-9, _, bắt đầu bằng chữ cái).")]
        elif any(f.field_code == new_code for f in fields):
            notif = [toast_error(f"Mã field '{new_code}' đã tồn tại.")]
        else:
            fields, layout_data = rename_field_code(fields, layout_data, selected_field, new_code)
            new_sel = new_code

    if new_sel == selected_field and repo.field_to_dict(target) == before_snapshot:
        if notif is not no_update:
            return no_update, no_update, no_update, notif
        raise PreventUpdate

    repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
    next_target: Any = {"kind": "field", "field": new_sel} if new_sel != selected_field else no_update
    return _fields_to_state(fields), layout_data, next_target, notif


@callback(
    Output("fd-unpublish-btn", "disabled", allow_duplicate=True),
    Output("fd-publish-btn", "disabled", allow_duplicate=True),
    Output("fd-add-field-btn", "disabled", allow_duplicate=True),
    Output("fd-master-list", "children", allow_duplicate=True),
    Output("fd-notif", "sendNotifications", allow_duplicate=True),
    Input("fd-publish-btn", "n_clicks"),
    Input("fd-unpublish-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    prevent_initial_call=True,
)
def _handle_publish_toggle(
    pub_clicks: int | None,
    unpub_clicks: int | None,
    entity_code: str | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any]:
    trig = dash_ctx.triggered_id
    if not entity_code or trig not in ("fd-publish-btn", "fd-unpublish-btn"):
        raise PreventUpdate
    if trig == "fd-publish-btn" and not pub_clicks:
        raise PreventUpdate
    if trig == "fd-unpublish-btn" and not unpub_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        return no_update, no_update, no_update, no_update, [toast_error("Không có quyền thao tác Publish/Draft.")]

    if trig == "fd-unpublish-btn":
        ver = repo.unpublish(entity_code, actor=ctx.username)
        if ver is None:
            return True, False, False, no_update, [toast_error("Entity này hiện chưa có bản publish.")]
        master_children = _render_master_entities(repo.list_entities(active_only=False), entity_code)
        return (
            True,
            False,
            False,
            master_children,
            [toast_success(f"Đã chuyển từ v{ver} (Published) về trạng thái Draft.")],
        )

    ent = repo.get_entity(entity_code)
    if ent is None:
        raise PreventUpdate
    fields = _fields_from_state(raw_fields or [], entity_code)
    val_res = validate_config(
        ent,
        fields,
        layout_json or {},
        table_columns=_table_columns_for(ent.table_name),
        active_lov_codes=_active_lov_codes(ctx),
    )
    if val_res["errors"]:
        return (
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error(f"Không thể Publish: còn {len(val_res['errors'])} lỗi cấu hình.")],
        )
    repo.save_draft(entity_code, fields, layout_json or default_layout(), actor=ctx.username)
    ver = repo.publish(entity_code, note="Publish từ Form Designer", actor=ctx.username)
    master_children = _render_master_entities(repo.list_entities(active_only=False), entity_code)
    return (
        False,
        True,
        True,
        master_children,
        [toast_success(f"Đã publish v{ver} thành công. Bấm \"Chuyển về Draft\" nếu muốn chỉnh sửa lại.")],
    )


def _build_dff_preview_layout(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    entity_code: str = "",
) -> dict[str, Any]:
    """Tách layout xem trước cho entity DFF thành 2 tab: Thông tin mở rộng (EXT) và Ngữ cảnh Form chuẩn (CORE)."""
    by_code = {f.field_code: f for f in fields}
    core_codes = DFF_CORE_FIELD_CODES.get(entity_code, frozenset())
    ext_sections: list[dict[str, Any]] = []
    core_sections: list[dict[str, Any]] = []

    for t_idx, tab in enumerate(layout_json.get("tabs") or []):
        tab_visible = tab.get("visible", True) is not False
        for s_idx, sec in enumerate(tab.get("sections") or []):
            ext_rows: list[list[dict[str, Any]]] = []
            core_rows: list[list[dict[str, Any]]] = []
            for row in sec.get("rows") or []:
                ext_cells: list[dict[str, Any]] = []
                core_cells: list[dict[str, Any]] = []
                for cell in row:
                    fc = str(cell.get("f") or "")
                    f_obj = by_code.get(fc)
                    if f_obj is None:
                        continue
                    if (
                        f_obj.storage == "EXT"
                        and f_obj.status == "ACTIVE"
                        and not (f_obj.column_name and f_obj.column_name.strip())
                        and fc not in core_codes
                    ):
                        if tab_visible:
                            ext_cells.append(dict(cell))
                    else:
                        core_cells.append(dict(cell))
                if ext_cells:
                    ext_rows.append(ext_cells)
                if core_cells:
                    core_rows.append(core_cells)
            sec_base = {k: v for k, v in sec.items() if k != "rows"}
            sec_code = str(sec.get("code") or f"SEC_{s_idx}")
            if ext_rows:
                ext_sections.append({**sec_base, "code": f"EXT_{t_idx}_{sec_code}", "rows": ext_rows})
            if core_rows:
                core_sections.append({**sec_base, "code": f"CORE_{t_idx}_{sec_code}", "rows": core_rows})

    return {
        "tabs": [
            {
                "code": "DFF_EXT",
                "label": "Thông tin mở rộng (DFF)",
                "visible": True,
                "sections": ext_sections,
            },
            {
                "code": "DFF_CORE",
                "label": "Ngữ cảnh Form chuẩn (CORE)",
                "visible": True,
                "sections": core_sections,
            },
        ]
    }


@callback(
    Output("fd-preview-modal", "opened"),
    Output("fd-preview-content", "children"),
    Input("fd-preview-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    prevent_initial_call=True,
)
def _open_preview_modal(
    n_clicks: int | None,
    entity_code: str | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
) -> tuple[bool, Any]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not n_clicks or not entity_code:
        raise PreventUpdate
    fields = _fields_from_state(raw_fields or [], entity_code)
    base_layout = layout_json or default_layout()
    is_dff = entity_code in DFF_ENTITIES
    preview_layout = _build_dff_preview_layout(fields, base_layout, entity_code=entity_code) if is_dff else base_layout
    empty_msgs = (
        {
            "DFF_EXT": (
                "Chưa có trường mở rộng (EXT) nào được gắn lên form. "
                "Trên màn hình nghiệp vụ, vùng 'Thông tin mở rộng' sẽ chỉ hiển thị khi có ít nhất 1 trường EXT."
            )
        }
        if is_dff
        else None
    )
    comp = build_form_from_meta(
        entity_code=entity_code,
        fields=fields,
        layout_json=preview_layout,
        mode="new",
        record=None,
        ctx=ctx,
        form_key="DF_PREVIEW",
        use_draft=True,
        empty_tab_messages=empty_msgs,
    )
    return True, comp


@callback(
    Output("fd-dryrun-result", "children"),
    Input("fd-dryrun-btn", "n_clicks"),
    State({"type": "df-input", "form": "DF_PREVIEW", "field": ALL}, "value"),
    State({"type": "df-input", "form": "DF_PREVIEW", "field": ALL}, "id"),
    State({"type": "df-bool", "form": "DF_PREVIEW", "field": ALL}, "checked"),
    State({"type": "df-bool", "form": "DF_PREVIEW", "field": ALL}, "id"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _run_dry_run_preview(
    n_clicks: int | None,
    in_vals: list[Any] | None,
    in_ids: list[dict[str, str]] | None,
    bool_vals: list[Any] | None,
    bool_ids: list[dict[str, str]] | None,
    entity_code: str | None,
) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not n_clicks or not entity_code:
        raise PreventUpdate
    values: dict[str, Any] = {}
    for id_obj, val in zip(in_ids or [], in_vals or [], strict=False):
        if id_obj and id_obj.get("field"):
            values[id_obj["field"]] = val
    for id_obj, val in zip(bool_ids or [], bool_vals or [], strict=False):
        if id_obj and id_obj.get("field"):
            values[id_obj["field"]] = bool(val)
    res = save_record(entity_code, "new", None, values, ctx, dry_run=True, use_draft=True)
    if not res.ok:
        return dmc.Alert(json.dumps(res.errors, ensure_ascii=False, indent=2), title=res.message, color="red", mt="xs")
    return dmc.Code(json.dumps(res.dry_run_payload, ensure_ascii=False, indent=2), block=True, mt="xs")


@callback(
    Output("fd-json-modal", "opened"),
    Output("fd-json-code", "children"),
    Input("fd-json-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    prevent_initial_call=True,
)
def _open_json_modal(n_clicks: int | None, entity_code: str | None, raw_fields: Any, layout_json: Any) -> tuple[bool, str]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not n_clicks or not entity_code:
        raise PreventUpdate
    payload = {"entity_code": entity_code, "fields": raw_fields, "layout": layout_json}
    return True, json.dumps(payload, ensure_ascii=False, indent=2)


@callback(
    Output("fd-versions-modal", "opened"),
    Output("fd-versions-content", "children"),
    Input("fd-versions-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _open_versions_modal(n_clicks: int | None, entity_code: str | None) -> tuple[bool, Any]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise PreventUpdate
    if not n_clicks or not entity_code:
        raise PreventUpdate
    vers = repo.list_versions(entity_code)
    rows = [
        dmc.TableTr(
            [
                dmc.TableTd(f"v{v.version}" if v.version > 0 else "Nháp (v0)"),
                dmc.TableTd(v.status),
                dmc.TableTd(v.published_by or v.updated_by or "—"),
                dmc.TableTd(v.note or "—"),
            ]
        )
        for v in vers
    ]
    tbl = dmc.Table(
        [
            dmc.TableThead(dmc.TableTr([dmc.TableTh("Phiên bản"), dmc.TableTh("Trạng thái"), dmc.TableTh("Người sửa"), dmc.TableTh("Ghi chú")])),
            dmc.TableTbody(rows),
        ]
    )
    return True, tbl


@callback(
    Output("fd-master-list", "children", allow_duplicate=True),
    Output("fd-entity-store", "data", allow_duplicate=True),
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-active-tab-store", "data", allow_duplicate=True),
    Output("fd-selected-target-store", "data", allow_duplicate=True),
    Output("fd-unpublish-btn", "disabled", allow_duplicate=True),
    Output("fd-publish-btn", "disabled", allow_duplicate=True),
    Output("fd-add-field-btn", "disabled", allow_duplicate=True),
    Input("fd-url", "search"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _sync_entity_from_url_query(
    url_search: str | None,
    cur_entity: str | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx) or not url_search:
        raise PreventUpdate
    qs = parse_qs(url_search.lstrip("?"))
    ent_list = qs.get("entity")
    raw_ent = ent_list[0] if ent_list else None
    if not raw_ent:
        raise PreventUpdate
    cand = str(raw_ent).strip().upper()
    entities = repo.list_entities(active_only=False)
    valid_codes = {e.entity_code for e in entities}
    if cand not in valid_codes or cand == cur_entity:
        raise PreventUpdate
    master_children = _render_master_entities(entities, cand)
    fields, draft_layout = repo.get_draft(cand)
    is_locked = repo.get_published(cand) is not None
    init_target = {"kind": "field", "field": fields[0].field_code} if fields else {"kind": "tab", "tab": 0}
    return (
        master_children,
        cand,
        _fields_to_state(fields),
        draft_layout.layout_json,
        0,
        init_target,
        not is_locked,
        is_locked,
        is_locked,
    )
