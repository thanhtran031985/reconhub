"""Trang Form Designer (/form-designer) — Task 115 Bước 7.

Giao diện 3 cột Fluent Compact:
- Cột trái: Chọn Entity, nút + Field, tìm kiếm, nhóm Chưa đặt / Đã đặt.
- Cột giữa: Tabs (+ Tab), Sections (+ Section, ↑/↓/Xóa), Canvas lưới 12 cột (+/− span, kéo thả HTML5).
- Cột phải: Panel thuộc tính field (giữ focus khi gõ), quy tắc hiển thị, nút di chuyển.
- Thanh kiểm tra lỗi ở dưới + Modal Phiên bản, Metadata JSON, Xem trước (Dry-run),
  và Modal Kiểm tra Attach Form (dùng chính `dynamic_form_modal` + `build_form` + `df-saved-signal`).
"""

from __future__ import annotations

import copy
import json
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify
from sqlalchemy import inspect

import app.db.engine as db_engine
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.dynamic_form import repository as repo
from app.dynamic_form.designer_state import (
    add_field,
    add_section,
    add_tab,
    change_span,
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
    split_to_new_row,
    unplace_field,
)
from app.dynamic_form.ids import df_modal_content_id, df_modal_id, df_saved_signal_id
from app.dynamic_form.lov_helper import list_active_lov_codes
from app.dynamic_form.models import VALID_DATA_TYPES, EntityMeta, FieldMeta
from app.dynamic_form.renderer import build_form, build_form_from_meta
from app.dynamic_form.save_service import save_record
from app.dynamic_form.validation import validate_config
from app.services.perm import is_admin
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.dynamic_form_modal import dynamic_form_modal
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.page_header import page_header

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/form-designer",
        title="Form Designer – ReconHub",
    )
except Exception:
    pass

ATTACH_TEST_FORM_KEY = "DF_ATTACH_TEST"


def _ensure_default_entity(actor: str) -> list[EntityMeta]:
    entities = repo.list_entities(active_only=False)
    if entities:
        return entities
    lov_ent = EntityMeta(
        entity_code="LOV",
        entity_name="Thư viện LOV (Demo)",
        table_name="RECON_RPT_SHARED_LOV",
        pk_column="ID",
        ext_column="EXT_ATTRS",
        menu_code="report_lov",
    )
    repo.upsert_entity(lov_ent, actor=actor)
    seed_fields = [
        FieldMeta(
            entity_code="LOV",
            field_code="CODE",
            label="Mã LOV",
            data_type="TEXT",
            storage="CORE",
            column_name="CODE",
            required=True,
            immutable_on_edit=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="NAME",
            label="Tên LOV",
            data_type="TEXT",
            storage="CORE",
            column_name="NAME",
            required=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="LOV_TYPE",
            label="Loại nguồn",
            data_type="TEXT",
            storage="CORE",
            column_name="LOV_TYPE",
            default_value="STATIC",
            required=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="DESCRIPTION",
            label="Mô tả",
            data_type="TEXTAREA",
            storage="CORE",
            column_name="DESCRIPTION",
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="IS_ACTIVE",
            label="Trạng thái (Y/N)",
            data_type="TEXT",
            storage="CORE",
            column_name="IS_ACTIVE",
            default_value="Y",
            required=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="CACHE_SECONDS",
            label="Cache (giây)",
            data_type="NUMBER",
            storage="CORE",
            column_name="CACHE_SECONDS",
            default_value="300",
            required=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="MAX_ROWS",
            label="Số dòng tối đa",
            data_type="NUMBER",
            storage="CORE",
            column_name="MAX_ROWS",
            default_value="500",
            required=True,
        ),
    ]
    seed_layout = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Thông tin chung",
                "sections": [
                    {
                        "code": "SEC_1",
                        "label": "Cấu hình LOV",
                        "rows": [
                            [{"f": "CODE", "span": 4}, {"f": "NAME", "span": 6}, {"f": "IS_ACTIVE", "span": 2}],
                            [{"f": "LOV_TYPE", "span": 4}, {"f": "CACHE_SECONDS", "span": 4}, {"f": "MAX_ROWS", "span": 4}],
                            [{"f": "DESCRIPTION", "span": 12}],
                        ],
                    }
                ],
            }
        ]
    }
    repo.save_draft("LOV", seed_fields, seed_layout, actor=actor)
    return repo.list_entities(active_only=False)


def _table_columns_for(table_name: str) -> set[str]:
    try:
        engine = db_engine.get_db_engine()
        with engine.connect() as conn:
            return {c["name"] for c in inspect(conn).get_columns(table_name)}
    except Exception:
        return set()


def _active_lov_codes(ctx: Ctx) -> set[str]:
    return list_active_lov_codes(ctx)


def _fields_from_state(raw_fields: list[dict[str, Any]], entity_code: str) -> list[FieldMeta]:
    return [repo.dict_to_field({**d, "entity_code": entity_code}) for d in (raw_fields or [])]


def _fields_to_state(fields: list[FieldMeta]) -> list[dict[str, Any]]:
    return [repo.field_to_dict(f) for f in fields]


def _render_palette(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    selected_field: str | None,
    search: str,
) -> list[Any]:
    placed = set(placed_field_codes(layout_json))
    q = (search or "").strip().lower()
    unplaced_items = []
    placed_items = []

    for f in fields:
        if q and q not in f.field_code.lower() and q not in f.label.lower():
            continue
        is_sel = f.field_code == selected_field
        badges = [
            dmc.Badge(f.data_type, size="xs", variant="light", color="blue"),
            dmc.Badge(f.storage, size="xs", variant="outline", color="teal" if f.storage == "CORE" else "gray"),
        ]
        if f.status == "INACTIVE":
            badges.append(dmc.Badge("OFF", size="xs", color="red"))

        card = html.Div(
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            dmc.Text(f"{f.label}{' *' if f.required else ''}", size="xs", fw=600, truncate="end"),
                            dmc.Group(badges, gap=4),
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
                style={
                    "cursor": "grab",
                    "borderColor": "var(--mantine-color-blue-6)" if is_sel else None,
                    "backgroundColor": "var(--mantine-color-blue-light)" if is_sel else None,
                },
            ),
            id={"type": "fd-palette-item", "field": f.field_code},
            n_clicks=0,
            draggable="true",
            **{"data-fd-field": f.field_code},  # type: ignore[arg-type]
        )
        if f.field_code in placed:
            placed_items.append(card)
        else:
            unplaced_items.append(card)

    return [
        html.Div(
            [
                dmc.Text(f"Chưa đặt lên form ({len(unplaced_items)})", size="xs", fw=700, c="dimmed", mb=4),
                *(unplaced_items or [dmc.Text("Không có trường nào.", size="xs", c="dimmed", mb="sm")]),
            ],
            **{"data-fd-drop": "unplace"},  # type: ignore[arg-type]
            style={"minHeight": "48px"},
        ),
        dmc.Divider(my="xs"),
        dmc.Text(f"Đã đặt ({len(placed_items)})", size="xs", fw=700, c="dimmed", mb=4),
        *(placed_items or [dmc.Text("Chưa đặt trường nào.", size="xs", c="dimmed")]),
    ]


def _render_canvas(
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    active_tab: int,
    selected_field: str | None,
) -> Any:
    by_code = {f.field_code: f for f in fields}
    tabs = layout_json.get("tabs") or []
    if not tabs:
        return dmc.Text("Chưa có tab nào.", size="sm", c="dimmed")

    safe_tab = min(max(0, active_tab), len(tabs) - 1)
    tab_btns = [
        dmc.Group(
            [
                dmc.Button(
                    t.get("label") or t.get("code"),
                    id={"type": "fd-tab-btn", "idx": idx},
                    variant="filled" if idx == safe_tab else "light",
                    size="xs",
                )
                for idx, t in enumerate(tabs)
            ]
            + [
                dmc.Button("＋ Tab", id="fd-add-tab-btn", variant="subtle", size="xs"),
                dmc.Button(
                    "Xóa tab",
                    id="fd-del-tab-btn",
                    variant="subtle",
                    color="red",
                    size="xs",
                    disabled=len(tabs) <= 1,
                ),
            ],
            gap=6,
            mb="xs",
        )
    ]

    cur_tab = tabs[safe_tab]
    sec_cards = []
    for s_idx, sec in enumerate(cur_tab.get("sections") or []):
        rows = sec.get("rows") or []
        row_nodes = []

        # Khe thả đầu section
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
                is_sel = fc == selected_field
                label = f"{f.label}{' *' if f and f.required else ''}" if f else str(fc)
                meta_txt = f"{fc} · {f.storage if f else '?'}"
                card = html.Div(
                    dmc.Paper(
                        [
                            dmc.Group(
                                [
                                    dmc.Text(label, size="xs", fw=600, truncate="end"),
                                    dmc.Group(
                                        [
                                            dmc.ActionIcon(
                                                DashIconify(icon="lucide:minus", width=12),
                                                id={"type": "fd-span-dec", "field": fc},
                                                size="xs",
                                                variant="subtle",
                                            ),
                                            dmc.Text(f"{span}/12", size="xs", c="dimmed"),
                                            dmc.ActionIcon(
                                                DashIconify(icon="lucide:plus", width=12),
                                                id={"type": "fd-span-inc", "field": fc},
                                                size="xs",
                                                variant="subtle",
                                            ),
                                        ],
                                        gap=2,
                                    ),
                                ],
                                justify="space-between",
                                wrap="nowrap",
                            ),
                            dmc.Text(meta_txt, size="xs", c="dimmed", ff="monospace"),
                        ],
                        withBorder=True,
                        p="xs",
                        radius="xs",
                        style={
                            "cursor": "pointer",
                            "borderColor": "var(--mantine-color-blue-6)" if is_sel else None,
                            "backgroundColor": "var(--mantine-color-blue-light)" if is_sel else None,
                        },
                    ),
                    id={"type": "fd-canvas-card", "field": fc},
                    n_clicks=0,
                    draggable="true",
                    **{
                        "data-fd-field": fc,
                        "data-fd-drop": "card",
                        "data-fd-tab": str(safe_tab),
                        "data-fd-sec": str(s_idx),
                        "data-fd-row": str(r_idx),
                        "data-fd-col": str(c_idx),
                    },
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

        sec_cards.append(
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            dmc.Text(str(sec.get("label") or sec.get("code")), fw=600, size="sm"),
                            dmc.Group(
                                [
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:arrow-up", width=14),
                                        id={"type": "fd-sec-up", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:arrow-down", width=14),
                                        id={"type": "fd-sec-down", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:trash-2", width=14),
                                        id={"type": "fd-sec-del", "idx": s_idx},
                                        size="xs",
                                        variant="subtle",
                                        color="red",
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
            )
        )

    return html.Div(
        [
            *tab_btns,
            *sec_cards,
            dmc.Button("＋ Section", id="fd-add-sec-btn", variant="light", size="xs", fullWidth=True),
        ]
    )


def _render_properties_panel(
    field: FieldMeta | None,
    all_fields: list[FieldMeta],
    is_placed: bool,
    is_published_field: bool,
    lov_options: list[dict[str, str]],
) -> Any:
    if field is None:
        return dmc.Text("Chọn một field ở danh sách hoặc canvas để cấu hình.", size="xs", c="dimmed")

    other_active = [
        {"label": f"{f.field_code} — {f.label}", "value": f.field_code}
        for f in all_fields
        if f.field_code != field.field_code and f.status == "ACTIVE"
    ]
    vis = field.visible_when or {}
    vis_field = vis.get("field") if isinstance(vis, dict) else None
    vis_op = vis.get("op") if isinstance(vis, dict) else "eq"
    vis_val = vis.get("value") if isinstance(vis, dict) else ""

    return dmc.Stack(
        [
            dmc.TextInput(
                id="fd-prop-code",
                label="Mã field",
                value=field.field_code,
                disabled=is_published_field,
                size="xs",
            ),
            dmc.TextInput(id="fd-prop-label", label="Nhãn *", value=field.label, size="xs"),
            dmc.TextInput(id="fd-prop-help", label="Help text", value=field.help_text or "", size="xs"),
            dmc.Select(
                id="fd-prop-dtype",
                label="Kiểu dữ liệu",
                data=[{"label": t, "value": t} for t in VALID_DATA_TYPES],
                value=field.data_type,
                size="xs",
            ),
            dmc.SegmentedControl(
                id="fd-prop-storage",
                data=[{"label": "EXT (JSON)", "value": "EXT"}, {"label": "CORE (Cột)", "value": "CORE"}],
                value=field.storage,
                disabled=is_published_field,
                size="xs",
                fullWidth=True,
            ),
            dmc.TextInput(
                id="fd-prop-col",
                label="Tên cột DB (khi CORE)",
                value=field.column_name or "",
                disabled=field.storage != "CORE",
                size="xs",
            ),
            dmc.Select(
                id="fd-prop-lov",
                label="Shared LOV (khi LOV/MULTI_LOV)",
                data=lov_options,
                value=field.lov_code,
                searchable=True,
                clearable=True,
                disabled=field.data_type not in ("LOV", "MULTI_LOV"),
                size="xs",
            ),
            dmc.TextInput(id="fd-prop-default", label="Giá trị mặc định", value=field.default_value or "", size="xs"),
            dmc.Group(
                [
                    dmc.Checkbox(id="fd-prop-req", label="Bắt buộc", checked=field.required, size="xs"),
                    dmc.Checkbox(id="fd-prop-ro", label="Chỉ đọc", checked=field.readonly, size="xs"),
                    dmc.Checkbox(id="fd-prop-imm", label="Khóa khi sửa", checked=field.immutable_on_edit, size="xs"),
                ],
                gap="xs",
            ),
            dmc.Divider(label="Điều kiện hiển thị", labelPosition="left"),
            dmc.Select(
                id="fd-prop-vis-field",
                label="Hiện khi field",
                data=other_active,
                value=vis_field,
                clearable=True,
                size="xs",
            ),
            dmc.Group(
                [
                    dmc.Select(
                        id="fd-prop-vis-op",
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
                    ),
                    dmc.TextInput(
                        id="fd-prop-vis-val",
                        label="Giá trị",
                        value="" if vis_val is None else str(vis_val),
                        size="xs",
                        style={"flex": 1},
                    ),
                ],
                gap="xs",
            ),
            dmc.Divider(label="Vị trí & Thao tác", labelPosition="left"),
            dmc.Group(
                [
                    dmc.Button("← Trái", id="fd-move-left-btn", size="xs", variant="light", disabled=not is_placed),
                    dmc.Button("Phải →", id="fd-move-right-btn", size="xs", variant="light", disabled=not is_placed),
                    dmc.Button("↑ Nối dòng", id="fd-move-up-btn", size="xs", variant="light", disabled=not is_placed),
                    dmc.Button("↵ Dòng riêng", id="fd-split-row-btn", size="xs", variant="light", disabled=not is_placed),
                ],
                gap=4,
            ),
            dmc.Group(
                [
                    dmc.Button(
                        "Gỡ khỏi form" if is_placed else "＋ Đặt vào section đầu",
                        id="fd-toggle-place-btn",
                        size="xs",
                        variant="outline",
                    ),
                    dmc.Button("Xóa field", id="fd-del-field-btn", size="xs", color="red", variant="subtle"),
                ],
                justify="space-between",
            ),
        ],
        gap="xs",
    )


def layout(**_kwargs: Any) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        return dmc.Alert("Chỉ Quản trị viên (Admin) mới được truy cập Form Designer.", color="red", m="md")

    entities = _ensure_default_entity(ctx.username)
    first_code = entities[0].entity_code if entities else "LOV"
    fields, draft_layout = repo.get_draft(first_code)
    pub = repo.get_published(first_code)
    pub_ver = pub[1].version if pub else None

    return dmc.Box(
        [
            dcc.Store(id="fd-entity-store", data=first_code),
            dcc.Store(id="fd-fields-store", data=_fields_to_state(fields)),
            dcc.Store(id="fd-layout-store", data=draft_layout.layout_json),
            dcc.Store(id="fd-active-tab-store", data=0),
            dcc.Store(id="fd-selected-field-store", data=fields[0].field_code if fields else None),
            dcc.Store(id="fd-dnd-event", data=None),
            page_header(
                "Form Designer",
                "Thiết kế biểu mẫu động theo lưới 12 cột, rule ẩn/hiện và publish theo phiên bản.",
                actions=[
                    dmc.Badge(f"Đang dùng v{pub_ver}" if pub_ver else "Chưa publish", id="fd-pub-badge", variant="light"),
                    button_subtle("Phiên bản", id="fd-versions-btn", leftSection=DashIconify(icon="lucide:history", width=15)),
                    button_subtle("Metadata JSON", id="fd-json-btn", leftSection=DashIconify(icon="lucide:braces", width=15)),
                    button_subtle("Xem trước (Dry-run)", id="fd-preview-btn", leftSection=DashIconify(icon="lucide:eye", width=15)),
                    button_subtle("Kiểm tra Attach Form", id="fd-attach-test-btn", leftSection=DashIconify(icon="lucide:plug-zap", width=15)),
                    button_primary("Publish", id="fd-publish-btn", leftSection=DashIconify(icon="lucide:rocket", width=15)),
                ],
            ),
            dmc.Grid(
                [
                    # Cột trái: Palette
                    dmc.GridCol(
                        dmc.Paper(
                            [
                                dmc.Group(
                                    [
                                        dmc.Select(
                                            id="fd-entity-select",
                                            data=[{"label": f"{e.entity_code} — {e.entity_name}", "value": e.entity_code} for e in entities],
                                            value=first_code,
                                            size="xs",
                                            style={"flex": 1},
                                        ),
                                        dmc.Button("＋ Field", id="fd-add-field-btn", size="xs"),
                                    ],
                                    gap="xs",
                                    mb="xs",
                                ),
                                dmc.TextInput(
                                    id="fd-search-input",
                                    placeholder="Tìm mã hoặc nhãn...",
                                    size="xs",
                                    mb="xs",
                                ),
                                html.Div(id="fd-palette-wrap", style={"maxHeight": "65vh", "overflowY": "auto"}),
                            ],
                            withBorder=True,
                            p="sm",
                            radius="sm",
                        ),
                        span={"base": 12, "md": 3},
                    ),
                    # Cột giữa: Canvas
                    dmc.GridCol(
                        dmc.Paper(
                            html.Div(id="fd-canvas-wrap", style={"maxHeight": "72vh", "overflowY": "auto"}),
                            withBorder=True,
                            p="sm",
                            radius="sm",
                        ),
                        span={"base": 12, "md": 6},
                    ),
                    # Cột phải: Properties
                    dmc.GridCol(
                        dmc.Paper(
                            html.Div(id="fd-prop-wrap", style={"maxHeight": "72vh", "overflowY": "auto"}),
                            withBorder=True,
                            p="sm",
                            radius="sm",
                        ),
                        span={"base": 12, "md": 3},
                    ),
                ],
                gutter="sm",
            ),
            dmc.Paper(id="fd-validator-bar", withBorder=True, p="xs", mt="xs", radius="sm"),
            # Modals
            dmc.Modal(
                id="fd-preview-modal",
                title="Xem trước & Kiểm tra Lưu thử (Dry-run)",
                size="lg",
                opened=False,
                children=[
                    html.Div(id="fd-preview-content"),
                    dmc.Group(
                        [
                            dmc.Button("Kiểm tra & Lưu thử (Dry-run)", id="fd-dryrun-btn", size="xs"),
                        ],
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
            # Modal Kiểm tra Attach Form dùng component chuẩn dynamic_form_modal
            dynamic_form_modal(ATTACH_TEST_FORM_KEY, title="Kiểm tra Attach Form (Live Modal)", size="lg", save_label="Lưu qua GenericSaveService"),
            html.Div(id="fd-attach-feedback"),
        ],
        p="sm",
    )


@callback(
    Output("fd-palette-wrap", "children"),
    Output("fd-canvas-wrap", "children"),
    Output("fd-validator-bar", "children"),
    Input("fd-fields-store", "data"),
    Input("fd-layout-store", "data"),
    Input("fd-active-tab-store", "data"),
    Input("fd-selected-field-store", "data"),
    Input("fd-search-input", "value"),
    State("fd-entity-store", "data"),
)
def _render_designer_views(
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    active_tab: int | None,
    selected_field: str | None,
    search: str | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any]:
    if not entity_code:
        raise PreventUpdate
    ctx = get_current_ctx()
    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = layout_json or default_layout()
    palette = _render_palette(fields, layout_data, selected_field, search or "")
    canvas = _render_canvas(fields, layout_data, int(active_tab or 0), selected_field)

    ent = repo.get_entity(entity_code)
    val_res: dict[str, list[dict[str, Any]]] = {"errors": [], "warnings": []}
    if ent and ctx:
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
            dmc.Badge(f"{len(errs)} lỗi", color="red" if errs else "green", variant="light"),
            dmc.Badge(f"{len(warns)} cảnh báo", color="yellow" if warns else "gray", variant="light"),
            dmc.Text(errs[0]["message"] if errs else (warns[0]["message"] if warns else "Cấu hình hợp lệ, sẵn sàng Publish."), size="xs", c="red" if errs else "dimmed"),
        ],
        gap="xs",
    )
    return palette, canvas, bar


@callback(
    Output("fd-prop-wrap", "children"),
    Input("fd-selected-field-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
)
def _render_prop_panel(
    selected_field: str | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> Any:
    if not entity_code:
        return []
    ctx = get_current_ctx()
    fields = _fields_from_state(raw_fields or [], entity_code)
    target = next((f for f in fields if f.field_code == selected_field), None)
    placed = set(placed_field_codes(layout_json or {}))
    pub = repo.get_published(entity_code)
    pub_codes = {f.field_code for f in pub[0]} if pub else set()
    lov_opts = [{"label": c, "value": c} for c in sorted(_active_lov_codes(ctx))] if ctx else []
    return _render_properties_panel(
        target,
        fields,
        is_placed=bool(selected_field and selected_field in placed),
        is_published_field=bool(selected_field and selected_field in pub_codes),
        lov_options=lov_opts,
    )


@callback(
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-selected-field-store", "data", allow_duplicate=True),
    Output("fd-active-tab-store", "data", allow_duplicate=True),
    Input("fd-add-field-btn", "n_clicks"),
    Input("fd-add-tab-btn", "n_clicks"),
    Input("fd-del-tab-btn", "n_clicks"),
    Input("fd-add-sec-btn", "n_clicks"),
    Input({"type": "fd-palette-item", "field": ALL}, "n_clicks"),
    Input({"type": "fd-canvas-card", "field": ALL}, "n_clicks"),
    Input({"type": "fd-tab-btn", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-span-dec", "field": ALL}, "n_clicks"),
    Input({"type": "fd-span-inc", "field": ALL}, "n_clicks"),
    Input({"type": "fd-sec-up", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-sec-down", "idx": ALL}, "n_clicks"),
    Input({"type": "fd-sec-del", "idx": ALL}, "n_clicks"),
    Input("fd-dnd-event", "data"),
    Input("fd-move-left-btn", "n_clicks"),
    Input("fd-move-right-btn", "n_clicks"),
    Input("fd-move-up-btn", "n_clicks"),
    Input("fd-split-row-btn", "n_clicks"),
    Input("fd-toggle-place-btn", "n_clicks"),
    Input("fd-del-field-btn", "n_clicks"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-selected-field-store", "data"),
    State("fd-active-tab-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _handle_canvas_and_layout_actions(
    _add_f: Any,
    _add_t: Any,
    _del_t: Any,
    _add_s: Any,
    _pal_clicks: Any,
    _card_clicks: Any,
    _tab_clicks: Any,
    _dec_clicks: Any,
    _inc_clicks: Any,
    _sec_up: Any,
    _sec_down: Any,
    _sec_del: Any,
    dnd_evt: dict[str, Any] | None,
    _mv_l: Any,
    _mv_r: Any,
    _mv_u: Any,
    _sp_r: Any,
    _tgl_p: Any,
    _del_f: Any,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    selected_field: str | None,
    active_tab: int | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not entity_code:
        raise PreventUpdate
    trig = dash_ctx.triggered_id
    if trig is None:
        raise PreventUpdate

    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = copy.deepcopy(layout_json or default_layout())
    cur_tab = int(active_tab or 0)
    sel = selected_field
    changed_draft = False

    if trig == "fd-add-field-btn":
        fields, new_code = add_field(fields, entity_code)
        sel = new_code
        changed_draft = True
    elif trig == "fd-add-tab-btn":
        layout_data = add_tab(layout_data)
        cur_tab = len(layout_data.get("tabs") or []) - 1
        changed_draft = True
    elif trig == "fd-del-tab-btn":
        layout_data = remove_tab(layout_data, cur_tab)
        cur_tab = max(0, cur_tab - 1)
        changed_draft = True
    elif trig == "fd-add-sec-btn":
        layout_data = add_section(layout_data, cur_tab)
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
        sel = fc
        changed_draft = True
    elif trig == "fd-move-left-btn" and sel:
        layout_data = move_in_row(layout_data, sel, "left")
        changed_draft = True
    elif trig == "fd-move-right-btn" and sel:
        layout_data = move_in_row(layout_data, sel, "right")
        changed_draft = True
    elif trig == "fd-move-up-btn" and sel:
        layout_data = move_to_prev_row(layout_data, sel)
        changed_draft = True
    elif trig == "fd-split-row-btn" and sel:
        layout_data = split_to_new_row(layout_data, sel)
        changed_draft = True
    elif trig == "fd-toggle-place-btn" and sel:
        if sel in set(placed_field_codes(layout_data)):
            layout_data = unplace_field(layout_data, sel)
        else:
            f_obj = next((f for f in fields if f.field_code == sel), None)
            layout_data = place_field(layout_data, sel, tab_idx=cur_tab, sec_idx=0, span=default_span_for(f_obj.data_type if f_obj else "TEXT"))
        changed_draft = True
    elif trig == "fd-del-field-btn" and sel:
        pub = repo.get_published(entity_code)
        pub_codes = {f.field_code for f in pub[0]} if pub else set()
        fields, layout_data = delete_field(fields, layout_data, sel, pub_codes)
        sel = fields[0].field_code if fields else None
        changed_draft = True
    elif isinstance(trig, dict):
        t = trig.get("type")
        val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not val:
            raise PreventUpdate
        if t in ("fd-palette-item", "fd-canvas-card"):
            sel = str(trig["field"])
        elif t == "fd-tab-btn":
            cur_tab = int(trig["idx"])
        elif t == "fd-span-dec":
            layout_data = change_span(layout_data, str(trig["field"]), -1)
            changed_draft = True
        elif t == "fd-span-inc":
            layout_data = change_span(layout_data, str(trig["field"]), +1)
            changed_draft = True
        elif t == "fd-sec-up":
            layout_data = move_section(layout_data, cur_tab, int(trig["idx"]), -1)
            changed_draft = True
        elif t == "fd-sec-down":
            layout_data = move_section(layout_data, cur_tab, int(trig["idx"]), +1)
            changed_draft = True
        elif t == "fd-sec-del":
            layout_data = remove_section(layout_data, cur_tab, int(trig["idx"]))
            changed_draft = True

    if changed_draft:
        repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
        return _fields_to_state(fields), layout_data, sel, cur_tab
    return no_update, no_update, sel, cur_tab


@callback(
    Output("fd-fields-store", "data", allow_duplicate=True),
    Output("fd-layout-store", "data", allow_duplicate=True),
    Output("fd-selected-field-store", "data", allow_duplicate=True),
    Input("fd-prop-code", "value"),
    Input("fd-prop-label", "value"),
    Input("fd-prop-help", "value"),
    Input("fd-prop-dtype", "value"),
    Input("fd-prop-storage", "value"),
    Input("fd-prop-col", "value"),
    Input("fd-prop-lov", "value"),
    Input("fd-prop-default", "value"),
    Input("fd-prop-req", "checked"),
    Input("fd-prop-ro", "checked"),
    Input("fd-prop-imm", "checked"),
    Input("fd-prop-vis-field", "value"),
    Input("fd-prop-vis-op", "value"),
    Input("fd-prop-vis-val", "value"),
    State("fd-selected-field-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _update_field_properties(
    code_val: str | None,
    label_val: str | None,
    help_val: str | None,
    dtype_val: str | None,
    storage_val: str | None,
    col_val: str | None,
    lov_val: str | None,
    default_val: str | None,
    req_val: bool | None,
    ro_val: bool | None,
    imm_val: bool | None,
    vis_field: str | None,
    vis_op: str | None,
    vis_val: str | None,
    selected_field: str | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
    entity_code: str | None,
) -> tuple[Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not entity_code or not selected_field:
        raise PreventUpdate
    fields = _fields_from_state(raw_fields or [], entity_code)
    layout_data = copy.deepcopy(layout_json or default_layout())
    target = next((f for f in fields if f.field_code == selected_field), None)
    if target is None:
        raise PreventUpdate

    target.label = label_val or target.label
    target.help_text = help_val or None
    if dtype_val and dtype_val != target.data_type:
        target.data_type = dtype_val  # type: ignore[assignment]
        target.default_value = None
        if dtype_val not in ("LOV", "MULTI_LOV"):
            target.lov_code = None
    if storage_val:
        target.storage = storage_val  # type: ignore[assignment]
    target.column_name = (col_val or "").strip() or None
    target.lov_code = lov_val or None
    target.default_value = default_val if default_val not in (None, "") else None
    target.required = bool(req_val)
    target.readonly = bool(ro_val)
    target.immutable_on_edit = bool(imm_val)
    if vis_field:
        target.visible_when = {"field": vis_field, "op": vis_op or "eq", "value": vis_val or ""}
    else:
        target.visible_when = None

    new_sel = selected_field
    if code_val and code_val.strip().upper() != selected_field:
        new_code = code_val.strip().upper()
        if not any(f.field_code == new_code for f in fields):
            fields, layout_data = rename_field_code(fields, layout_data, selected_field, new_code)
            new_sel = new_code

    repo.save_draft(entity_code, fields, layout_data, actor=ctx.username)
    return _fields_to_state(fields), layout_data, new_sel


@callback(
    Output("fd-pub-badge", "children"),
    Input("fd-publish-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    State("fd-fields-store", "data"),
    State("fd-layout-store", "data"),
    prevent_initial_call=True,
)
def _publish_form(
    n_clicks: int | None,
    entity_code: str | None,
    raw_fields: list[dict[str, Any]] | None,
    layout_json: dict[str, Any] | None,
) -> Any:
    if not n_clicks or not entity_code:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        toast_error("Không có quyền Publish.")
        return no_update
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
        toast_error(f"Không thể Publish: còn {len(val_res['errors'])} lỗi cấu hình.")
        return no_update
    repo.save_draft(entity_code, fields, layout_json or default_layout(), actor=ctx.username)
    ver = repo.publish(entity_code, note="Publish từ Form Designer", actor=ctx.username)
    toast_success(f"Đã publish v{ver} thành công.")
    return f"Đang dùng v{ver}"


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
    if not n_clicks or not entity_code:
        raise PreventUpdate
    ctx = get_current_ctx()
    fields = _fields_from_state(raw_fields or [], entity_code)
    comp = build_form_from_meta(
        entity_code=entity_code,
        fields=fields,
        layout_json=layout_json or default_layout(),
        mode="new",
        record=None,
        ctx=ctx,
        form_key="DF_PREVIEW",
        use_draft=True,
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
    if not n_clicks or not entity_code:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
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


# --- Modal Kiểm tra Attach Form (dùng chính dynamic_form_modal + build_form) ---
@callback(
    Output(df_modal_id(ATTACH_TEST_FORM_KEY), "opened", allow_duplicate=True),
    Output(df_modal_content_id(ATTACH_TEST_FORM_KEY), "children"),
    Input("fd-attach-test-btn", "n_clicks"),
    State("fd-entity-store", "data"),
    prevent_initial_call=True,
)
def _open_attach_test_modal(n_clicks: int | None, entity_code: str | None) -> tuple[bool, Any]:
    if not n_clicks or not entity_code:
        raise PreventUpdate
    ctx = get_current_ctx()
    pub = repo.get_published(entity_code)
    # Nếu chưa publish bản nào, cho phép kiểm tra trên bản nháp
    comp = build_form(
        entity_code=entity_code,
        mode="new",
        record=None,
        ctx=ctx,
        form_key=ATTACH_TEST_FORM_KEY,
        use_draft=pub is None,
    )
    return True, comp


@callback(
    Output(df_modal_id(ATTACH_TEST_FORM_KEY), "opened", allow_duplicate=True),
    Output("fd-attach-feedback", "children"),
    Input(df_saved_signal_id(ATTACH_TEST_FORM_KEY), "data"),
    prevent_initial_call=True,
)
def _on_attach_form_saved(signal: dict[str, Any] | None) -> tuple[bool, Any]:
    if not signal:
        raise PreventUpdate
    toast_success(f"Attach Form đã lưu thành công (record_id={signal.get('record_id')}).")
    return False, dmc.Alert(
        f"Đã nhận tín hiệu df-saved-signal: entity={signal.get('entity_code')}, record_id={signal.get('record_id')}.",
        color="green",
        withCloseButton=True,
        mt="xs",
    )
