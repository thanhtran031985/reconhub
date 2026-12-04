"""Trang Thư viện Danh sách giá trị dùng chung (/report-lovs) — Bước 3 Task 111.

Thiết kế Master–Detail Fluent Compact theo phong cách Oracle APEX Shared Components → LOV:
- Cột trái (Master ~35%): Tìm kiếm, lọc loại LOV (Tất cả / SQL / STATIC / LOOKUP),
  nút "+ Tạo LOV", danh sách Shared LOV kèm badge loại, trạng thái và số tham số sử dụng.
- Cột phải (Detail ~65%):
  - Tab "Cấu hình LOV": Mã, Tên, Mô tả, Trạng thái, Loại nguồn (STATIC / SQL / LOOKUP),
    nút Kiểm tra SQL & Xem trước dữ liệu (bảng tối đa 50 dòng), Lưu Shared LOV.
  - Tab "Nơi đang sử dụng": Danh sách báo cáo/phiên bản/tham số đang tham chiếu.
"""

from __future__ import annotations

import time
from typing import Any, Literal

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.dynamic_form import repository as df_repo
from app.dynamic_form.coercion import coerce_bool_with_format
from app.dynamic_form.ids import df_saved_signal_id
from app.dynamic_form.renderer import build_form_from_meta, extract_ext_form_spec
from app.dynamic_form.rules import evaluate_visibility_map
from app.services.data_source import options_data_sources
from app.services.perm import is_admin, page_gate
from app.services.shared_lov import (
    SHARED_LOV_CORE_COLUMNS,
    create_shared_lov,
    delete_shared_lov,
    get_shared_lov,
    has_published_lov_ext_fields,
    list_shared_lovs,
    normalize_lov_core_context,
    options_lookup_types,
    update_shared_lov,
    validate_shared_lov_ext_fields,
)
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.lov_helpers import (
    format_static_lov_text,
    parse_static_lov_text,
    run_sql_test_helper,
)
from app.ui.components.modal_confirm import modal_confirm
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.page_header import page_header
from app.ui.components.skeleton_grid import skeleton_grid

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/report-lovs",
        title="Thư viện LOV — ReconHub",
    )
except Exception:
    pass

MENU_CODE = "report_lov"
RLOV_FORM_KEY = "RLOV_DF"

LOV_TYPE_FILTER_OPTIONS = [
    {"label": "Tất cả loại", "value": "ALL"},
    {"label": "SQL (Truy vấn DB)", "value": "SQL"},
    {"label": "STATIC (Tĩnh)", "value": "STATIC"},
    {"label": "LOOKUP (Danh mục hệ thống)", "value": "LOOKUP"},
]

SHARED_LOV_TYPE_OPTIONS = [
    {"label": "SQL — Truy vấn Data Source", "value": "SQL"},
    {"label": "STATIC — Danh sách tĩnh (value|label)", "value": "STATIC"},
    {"label": "LOOKUP — Danh mục hệ thống", "value": "LOOKUP"},
]

LOV_TYPE_COLORS: dict[str, str] = {
    "SQL": "blue",
    "STATIC": "teal",
    "LOOKUP": "violet",
}


def _parse_optional_int(val: Any, default: int) -> int:
    """Chuyển giá trị NumberInput (có thể là '', None hoặc chuỗi không hợp lệ) về int an toàn."""
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    text = str(val).strip()
    if not text:
        return default
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _ds_options(ctx: Ctx | None) -> list[dict[str, str]]:
    if ctx is None:
        return []
    res = options_data_sources(ctx, purpose="SOURCE")
    if not res.ok or not res.data:
        return []
    return [
        {
            "label": f"{opt.name} ({opt.env} · {opt.db_type})",
            "value": str(opt.id),
        }
        for opt in res.data
    ]


def _lookup_type_options(ctx: Ctx | None) -> list[dict[str, str]]:
    if ctx is None:
        return []
    res = options_lookup_types(ctx)
    if not res.ok or not res.data:
        return []
    return [
        {
            "label": str(t.get("label") or t["value"]),
            "value": str(t["value"]),
        }
        for t in res.data
    ]


def render_lov_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
    has_filter: bool = False,
) -> Any:
    """Render danh sách Shared LOV ở cột trái với đủ 4 trạng thái."""
    if loading:
        return skeleton_grid(rows=5)
    if error:
        return dmc.Stack(
            [
                alert_box("Không tải được thư viện LOV", error, tone="crit"),
                dmc.Group(
                    [
                        dmc.Anchor("Thử lại", href="/report-lovs", id="rlov-retry-btn", size="sm"),
                    ]
                ),
            ],
            gap="sm",
        )
    if not items:
        return empty_state(
            title="Không có Shared LOV khớp bộ lọc" if has_filter else "Chưa có Shared LOV nào",
            description=(
                "Thử đổi từ khóa tìm kiếm hoặc loại nguồn."
                if has_filter
                else "Bấm + Tạo LOV để đăng ký danh sách giá trị dùng chung cho các báo cáo."
            ),
            icon="lucide:list-filter",
        )

    cards: list[Any] = []
    for item in items:
        lid = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        ltype = str(item.get("lov_type") or "STATIC")
        is_act = bool(item.get("is_active", True))
        usage_cnt = int(item.get("usage_count") or 0)
        is_selected = selected_id is not None and lid == int(selected_id)
        del_disabled = usage_cnt > 0
        del_label = (
            f"Đang dùng bởi {usage_cnt} tham số, không thể xóa {code}"
            if del_disabled
            else f"Xóa Shared LOV {code}"
        )

        badges: list[Any] = [
            dmc.Badge(
                ltype,
                size="xs",
                color=LOV_TYPE_COLORS.get(ltype, "gray"),
                variant="light",
            ),
            dmc.Badge(
                f"{usage_cnt} tham số",
                size="xs",
                color="gray",
                variant="light",
                tt="none",
            ),
        ]
        if item.get("data_source_name"):
            badges.append(
                dmc.Badge(
                    str(item["data_source_name"]),
                    size="xs",
                    color="cyan",
                    variant="outline",
                    tt="none",
                )
            )
        if not is_act:
            badges.append(
                dmc.Badge("Ngừng dùng", size="xs", color="gray", variant="filled", tt="none")
            )

        cards.append(
            dmc.Paper(
                dmc.Group(
                    [
                        dmc.Button(
                            id={"type": "rlov-select-item", "id": lid},
                            n_clicks=0,
                            variant="subtle",
                            color="gray",
                            justify="flex-start",
                            className="rlov-item-btn",
                            **{"aria-label": f"Chọn Shared LOV {code} ({name})"},
                            children=dmc.Stack(
                                [
                                    dmc.Text(name, size="sm", fw=700),
                                    dmc.Text(code, size="xs", c="dimmed", className="rh-code"),
                                    dmc.Group(badges, gap="xs", wrap="wrap"),
                                ],
                                gap=4,
                            ),
                        ),
                        dmc.Tooltip(
                            label=del_label,
                            withArrow=True,
                            children=dmc.ActionIcon(
                                DashIconify(icon="lucide:trash-2", width=15),
                                id={"type": "rlov-delete-item", "id": lid},
                                n_clicks=0,
                                variant="subtle",
                                color="red",
                                size="sm",
                                disabled=del_disabled,
                                **{"aria-label": del_label},
                            ),
                        ),
                    ],
                    gap="xs",
                    align="center",
                    wrap="nowrap",
                ),
                withBorder=True,
                radius="sm",
                p="sm",
                className="rlov-card rlov-card-selected" if is_selected else "rlov-card",
            )
        )
    return dmc.Stack(cards, gap="xs")


def _render_usages_table(usages: list[dict[str, Any]]) -> Any:
    if not usages:
        return empty_state(
            title="Chưa có báo cáo nào sử dụng",
            description="Shared LOV này chưa được gắn vào tham số của báo cáo nào.",
            icon="lucide:link-2",
        )
    rows = []
    for u in usages:
        is_studio = str(u.get("source_type") or "") == "SEMANTIC_MODEL"
        href = f"/report-studio/{u['report_id']}" if is_studio else f"/report-admin/{u['report_id']}"
        rows.append(
            dmc.TableTr(
                [
                    dmc.TableTd(
                        dmc.Anchor(
                            str(u["report_code"]),
                            href=href,
                            size="xs",
                            fw=600,
                            className="rh-code",
                        )
                    ),
                    dmc.TableTd(dmc.Text(str(u["report_name"]), size="xs")),
                    dmc.TableTd(
                        dmc.Badge(
                            "Report Studio" if is_studio else str(u.get("source_type") or "SQL"),
                            size="xs",
                            variant="light",
                            color="indigo" if is_studio else "blue",
                        )
                    ),
                    dmc.TableTd(
                        dmc.Badge(
                            f"v{u['version_no']} · {u['version_status']}",
                            size="xs",
                            variant="light",
                            color="green" if u["version_status"] == "ACTIVE" else "gray",
                        )
                    ),
                    dmc.TableTd(dmc.Text(str(u["param_code"]), size="xs", className="rh-code")),
                    dmc.TableTd(dmc.Text(str(u["param_label"]), size="xs")),
                ]
            )
        )
    return dmc.Table(
        [
            dmc.TableThead(
                dmc.TableTr(
                    [
                        dmc.TableTh("Mã báo cáo"),
                        dmc.TableTh("Tên báo cáo"),
                        dmc.TableTh("Loại báo cáo"),
                        dmc.TableTh("Phiên bản"),
                        dmc.TableTh("Mã tham số"),
                        dmc.TableTh("Nhãn tham số"),
                    ]
                )
            ),
            dmc.TableTbody(rows),
        ],
        withTableBorder=True,
        highlightOnHover=True,
        verticalSpacing="xs",
    )


def render_lov_detail_panel(
    ctx: Ctx | None,
    detail: dict[str, Any] | None,
    *,
    mode: str = "empty",
    active_tab: str = "config",
) -> Any:
    """Render cột phải (Detail): Tab Cấu hình LOV chuẩn, Tab Thông tin mở rộng (EXT) nếu có, và Nơi đang sử dụng.

    Lưu ý: Luôn mount đủ các input IDs của cả 3 loại LOV (STATIC, SQL, LOOKUP)
    trong Tab Cấu hình LOV để callback Dash không báo thiếu ID khi đổi loại.
    """
    ds_opts = _ds_options(ctx)
    lk_opts = _lookup_type_options(ctx)

    is_form = mode in ("create", "edit")
    data = detail or {}
    is_edit = mode == "edit" and data.get("id") is not None
    ltype = str(data.get("lov_type") or ("SQL" if ds_opts else "STATIC")).upper()
    code_val = str(data.get("code") or "")
    name_val = str(data.get("name") or "")
    desc_val = str(data.get("description") or "")
    ds_val = (
        str(data["data_source_id"])
        if data.get("data_source_id") is not None
        else (ds_opts[0]["value"] if ds_opts else None)
    )
    sql_val = str(data.get("sql_text") or "SELECT CODE AS VALUE, NAME AS LABEL FROM ...")
    lk_val = str(data.get("lookup_type") or "") or None
    static_txt = format_static_lov_text(data.get("static_json"))
    raw_cache = data.get("cache_seconds")
    cache_val = _parse_optional_int(raw_cache, 300)
    max_rows_val = _parse_optional_int(data.get("max_rows"), 5000)
    active_val = bool(data.get("is_active", True))
    usages = list(data.get("usages") or [])

    core_ctx_values: dict[str, Any] = normalize_lov_core_context(
        {
            "CODE": code_val,
            "NAME": name_val,
            "DESCRIPTION": desc_val,
            "IS_ACTIVE": "Y" if active_val else "N",
            "LOV_TYPE": ltype,
            "DATA_SOURCE_ID": ds_val,
            "LOOKUP_TYPE": lk_val,
            "CACHE_SECONDS": cache_val,
            "MAX_ROWS": max_rows_val,
            "STATIC_JSON": static_txt,
            "SQL_TEXT": sql_val,
        }
    )
    ext_attrs_map = dict(data.get("ext_attrs") or {}) if is_edit else {}
    pub_pair = df_repo.get_published("LOV")
    ext_fields_only: list[Any] = []
    ext_form_comp: Any = None
    pub_ver: int | None = None
    if pub_pair is not None:
        ext_fields_only, ext_layout = extract_ext_form_spec(
            pub_pair[0],
            pub_pair[1].layout_json,
            core_columns=set(SHARED_LOV_CORE_COLUMNS),
        )
        if ext_fields_only:
            ext_form_comp = build_form_from_meta(
                entity_code="LOV",
                fields=ext_fields_only,
                layout_json=ext_layout,
                mode="edit" if is_edit else "new",
                record=ext_attrs_map if is_edit else None,
                ctx=ctx,
                form_key=RLOV_FORM_KEY,
                record_id=int(data["id"]) if is_edit else None,
                context_values=core_ctx_values,
            )
            pub_ver = int(pub_pair[1].version)

    config_header_right: list[Any] = [
        dmc.Switch(
            id="rlov-active-input",
            label="Đang hoạt động",
            checked=active_val,
            size="sm",
        )
    ]
    if ext_form_comp is None and ctx is not None and is_admin(ctx):
        config_header_right.append(
            dmc.Anchor(
                "Thiết kế mở rộng",
                href="/form-designer",
                size="xs",
                fw=500,
                className="rh-hover-border-btn",
            )
        )

    core_form_ui = dmc.Stack(
        [
            dmc.Group(
                [
                    dmc.Text(
                        f"Chỉnh sửa Shared LOV: {code_val}" if is_edit else "Đăng ký Shared LOV mới",
                        fw=700,
                        size="md",
                    ),
                    dmc.Group(config_header_right, gap="sm", align="center"),
                ],
                justify="space-between",
                align="center",
            ),
            dmc.Grid(
                [
                    dmc.GridCol(
                        dmc.TextInput(
                            id="rlov-code-input",
                            label="Mã LOV *",
                            placeholder="VD: LOV_CHI_NHANH",
                            value=code_val,
                            disabled=is_edit,
                            size="xs",
                            className="rh-code",
                            description="Chữ cái, số, gạch dưới; giữ cố định sau khi tạo.",
                        ),
                        span={"base": 12, "md": 5},
                    ),
                    dmc.GridCol(
                        dmc.TextInput(
                            id="rlov-name-input",
                            label="Tên hiển thị *",
                            placeholder="VD: Danh sách Chi nhánh toàn hàng",
                            value=name_val,
                            size="xs",
                            description="Tên hiển thị khi chọn trong Report Studio / Quản trị báo cáo.",
                        ),
                        span={"base": 12, "md": 7},
                    ),
                ],
                gutter="sm",
            ),
            dmc.TextInput(
                id="rlov-desc-input",
                label="Mô tả",
                placeholder="Ghi chú nguồn dữ liệu hoặc quy ước sử dụng…",
                value=desc_val,
                size="xs",
            ),
            dmc.Select(
                id="rlov-type-input",
                label="Loại nguồn dữ liệu LOV *",
                data=SHARED_LOV_TYPE_OPTIONS,
                value=ltype,
                clearable=False,
                size="xs",
            ),
            # 1. Khối STATIC
            html.Div(
                id="rlov-static-box",
                style={"display": "block" if ltype == "STATIC" else "none"},
                children=dmc.Stack(
                    [
                        dmc.Textarea(
                            id="rlov-static-input",
                            label="Danh sách giá trị tĩnh (mỗi dòng: value|label) *",
                            value=static_txt,
                            minRows=5,
                            maxRows=14,
                            autosize=True,
                            placeholder="HN|Chi nhánh Hà Nội\nHCM|Chi nhánh TP. Hồ Chí Minh",
                            size="xs",
                            className="rh-code",
                        ),
                        dmc.Text(
                            "Phần trước dấu | lưu làm giá trị lọc, phần sau hiển thị cho người dùng.",
                            size="xs",
                            c="dimmed",
                        ),
                    ],
                    gap="xs",
                ),
            ),
            # 2. Khối SQL
            html.Div(
                id="rlov-sql-box",
                style={"display": "block" if ltype == "SQL" else "none"},
                children=dmc.Stack(
                    [
                        dmc.Grid(
                            [
                                dmc.GridCol(
                                    dmc.Select(
                                        id="rlov-ds-input",
                                        label="Data Source nguồn *",
                                        data=ds_opts,
                                        value=ds_val,
                                        placeholder="Chọn Data Source…",
                                        searchable=True,
                                        clearable=False,
                                        size="xs",
                                    ),
                                    span={"base": 12, "md": 6},
                                ),
                                dmc.GridCol(
                                    dmc.NumberInput(
                                        id="rlov-cache-input",
                                        label="Cache (giây, 0–3600)",
                                        value=cache_val,
                                        min=0,
                                        max=3600,
                                        size="xs",
                                    ),
                                    span={"base": 6, "md": 3},
                                ),
                                dmc.GridCol(
                                    dmc.NumberInput(
                                        id="rlov-maxrows-input",
                                        label="Tối đa dòng",
                                        value=max_rows_val,
                                        min=1,
                                        max=5000,
                                        size="xs",
                                    ),
                                    span={"base": 6, "md": 3},
                                ),
                            ],
                            gutter="sm",
                        ),
                        dmc.Textarea(
                            id="rlov-sql-input",
                            label="Câu lệnh SQL LOV (SELECT-only, bắt buộc alias VALUE và LABEL) *",
                            value=sql_val,
                            minRows=4,
                            maxRows=12,
                            autosize=True,
                            size="xs",
                            className="rh-code",
                        ),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Kiểm tra SQL & Xem trước",
                                    id="rlov-test-sql-btn",
                                    variant="light",
                                    color="blue",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:play", width=14),
                                ),
                                dmc.Text(
                                    "Hỗ trợ bind phụ thuộc (ví dụ :P_TINH) cho Cascading LOV.",
                                    size="xs",
                                    c="dimmed",
                                ),
                            ],
                            gap="sm",
                        ),
                        html.Div(id="rlov-test-sql-result", className="rlov-sql-preview"),
                    ],
                    gap="xs",
                ),
            ),
            # 3. Khối LOOKUP
            html.Div(
                id="rlov-lookup-box",
                style={"display": "block" if ltype == "LOOKUP" else "none"},
                children=dmc.Stack(
                    [
                        dmc.Select(
                            id="rlov-lookup-input",
                            label="Loại danh mục hệ thống (Lookup Type) *",
                            data=lk_opts,
                            value=lk_val,
                            placeholder="Chọn Lookup Type…",
                            searchable=True,
                            clearable=True,
                            size="xs",
                        ),
                        dmc.Text(
                            "Tái sử dụng các mã đang hoạt động trong trang Danh mục hệ thống (/lookups).",
                            size="xs",
                            c="dimmed",
                        ),
                    ],
                    gap="xs",
                ),
            ),
        ],
        gap="sm",
    )

    tabs_list_items: list[Any] = [
        dmc.TabsTab(
            "Cấu hình LOV",
            value="config",
            leftSection=DashIconify(icon="lucide:sliders", width=14),
        ),
    ]
    tabs_panels: list[Any] = [
        dmc.TabsPanel(
            value="config",
            children=core_form_ui,
        ),
    ]

    if ext_form_comp is not None and pub_ver is not None:
        filled_ext_cnt = sum(
            1
            for f in ext_fields_only
            if ext_attrs_map.get(f.field_code) not in (None, "", [])
        )
        ext_right_badge = (
            dmc.Badge(str(filled_ext_cnt), size="xs", color="teal", variant="light", tt="none")
            if filled_ext_cnt > 0
            else None
        )
        tabs_list_items.append(
            dmc.TabsTab(
                "Thông tin mở rộng",
                value="ext",
                leftSection=DashIconify(icon="lucide:puzzle", width=14),
                rightSection=ext_right_badge,
            )
        )
        ext_panel_children: list[Any] = []
        if ctx is not None and is_admin(ctx):
            ext_panel_children.append(
                dmc.Group(
                    [
                        dmc.Anchor(
                            "Thiết kế form",
                            href="/form-designer",
                            size="xs",
                            fw=600,
                            className="rh-hover-border-btn",
                        )
                    ],
                    justify="flex-end",
                    align="center",
                )
            )
        ext_panel_children.append(ext_form_comp)
        tabs_panels.append(
            dmc.TabsPanel(
                value="ext",
                children=dmc.Stack(
                    ext_panel_children,
                    gap="xs",
                ),
            )
        )

    tabs_list_items.append(
        dmc.TabsTab(
            f"Nơi đang sử dụng ({len(usages)})",
            value="usages",
            disabled=not is_edit,
            leftSection=DashIconify(icon="lucide:git-branch", width=14),
        )
    )
    tabs_panels.append(
        dmc.TabsPanel(
            value="usages",
            children=_render_usages_table(usages),
        )
    )

    eff_tab = "config"
    if active_tab == "ext" and ext_form_comp is not None:
        eff_tab = "ext"
    elif active_tab == "usages" and is_edit:
        eff_tab = "usages"

    form_body = html.Div(
        style={"display": "block" if is_form else "none"},
        children=dmc.Tabs(
            id="rlov-detail-tabs",
            value=eff_tab,
            children=[
                dmc.TabsList(tabs_list_items, mb="sm"),
                *tabs_panels,
            ],
        ),
    )

    empty_guide = html.Div(
        style={"display": "none" if is_form else "block"},
        children=empty_state(
            title="Chọn hoặc tạo một Shared LOV",
            description="Chọn một mục ở cột bên trái để chỉnh sửa, hoặc bấm + Tạo LOV để khai báo danh sách giá trị dùng chung kiểu Oracle APEX.",
            icon="lucide:list-filter",
        ),
    )

    return html.Div([empty_guide, form_body])


def save_lov_helper(
    ctx: Ctx,
    *,
    mode: str,
    selected_id: int | None,
    row_version: int,
    code: str | None,
    name: str | None,
    description: str | None,
    lov_type: str | None,
    ds_val: str | int | None,
    sql_text: str | None,
    lookup_type: str | None,
    static_text: str | None,
    cache_seconds: int | None,
    max_rows: int | None,
    is_active: bool | None,
    ext_attrs: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Lưu tạo mới hoặc cập nhật Shared LOV qua service."""
    clean_name = (name or "").strip()
    if not clean_name:
        return None, "Vui lòng nhập Tên hiển thị cho Shared LOV."
    ltype = str(lov_type or "STATIC").upper()
    payload: dict[str, Any] = {
        "name": clean_name,
        "description": (description or "").strip() or None,
        "lov_type": ltype,
        "cache_seconds": _parse_optional_int(cache_seconds, 300),
        "max_rows": _parse_optional_int(max_rows, 5000),
        "is_active": True if is_active is None else bool(is_active),
    }
    if ext_attrs is not None:
        payload["ext_attrs"] = ext_attrs
    if ltype == "STATIC":
        payload["static_json"] = parse_static_lov_text(static_text)
    elif ltype == "SQL":
        payload["data_source_id"] = int(ds_val) if ds_val not in (None, "") else None
        payload["sql_text"] = (sql_text or "").strip() or None
    elif ltype == "LOOKUP":
        payload["lookup_type"] = (lookup_type or "").strip() or None

    if mode == "edit" and selected_id is not None:
        payload["row_version"] = int(row_version or 1)
        res = update_shared_lov(ctx, int(selected_id), payload)
    else:
        clean_code = (code or "").strip().upper()
        if not clean_code:
            return None, "Vui lòng nhập Mã LOV (ví dụ: LOV_CHI_NHANH)."
        payload["code"] = clean_code
        res = create_shared_lov(ctx, payload)

    if not res.ok or not res.data:
        return None, res.message or "Không lưu được Shared LOV."
    full = get_shared_lov(ctx, int(res.data["id"]))
    return (full.data if full.ok and full.data else res.data), None


def layout(**_kwargs: Any) -> Any:
    """Layout chính của màn hình Thư viện Shared LOV (/report-lovs)."""
    ctx = get_current_ctx()
    if ctx is None:
        return html.Div(
            [
                dcc.Location(id="rlov-auth-redirect", href="/login"),
                alert_box("Bạn cần đăng nhập để truy cập trang này.", tone="crit"),
            ]
        )
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            [
                dcc.Location(id="rlov-auth-redirect", href=gate),
                alert_box("Bạn không có quyền truy cập Thư viện LOV.", tone="crit"),
            ]
        )

    res = list_shared_lovs(ctx)
    items = res.data if res.ok and res.data is not None else None
    err = None if res.ok else (res.message or "Lỗi tải dữ liệu.")
    first_detail: dict[str, Any] | None = None
    first_id: int | None = None
    init_mode = "empty"
    if items:
        first_id = int(items[0]["id"])
        d_res = get_shared_lov(ctx, first_id)
        if d_res.ok and d_res.data:
            first_detail = d_res.data
            init_mode = "edit"

    return html.Div(
        className="rlov-page",
        children=[
            dmc.NotificationContainer(id="rlov-notif", position="top-right"),
            dcc.Store(id=df_saved_signal_id(RLOV_FORM_KEY), data=None),
            dcc.Store(
                id="rlov-state-store",
                data={
                    "mode": init_mode,
                    "selected_id": first_id,
                    "row_version": int((first_detail or {}).get("row_version") or 1),
                    "pending_delete_id": None,
                },
            ),
            page_header(
                title="Thư viện LOV",
                subtitle="Đăng ký danh sách giá trị dùng chung (SQL, Static, Lookup) để tái sử dụng trên Report Studio và Quản trị báo cáo.",
                actions=dmc.Group(
                    [
                        button_subtle("Làm mới", id="rlov-refresh-btn", icon="lucide:refresh-cw", size="xs"),
                        button_primary("Tạo LOV", id="rlov-create-btn", icon="lucide:plus", size="xs"),
                        button_primary(
                            "Lưu cập nhật" if init_mode == "edit" else "Tạo Shared LOV",
                            id="rlov-save-btn",
                            icon="lucide:save",
                            size="xs",
                            disabled=(init_mode == "empty"),
                        ),
                    ],
                    gap="xs",
                    className="rlov-header-actions",
                ),
            ),
            html.Div(
                className="rlov-workspace",
                children=[
                    dmc.Paper(
                        withBorder=True,
                        radius="sm",
                        p="sm",
                        className="rlov-master",
                        children=[
                            dmc.Group(
                                [
                                    dmc.TextInput(
                                        id="rlov-search-input",
                                        placeholder="Tìm theo mã hoặc tên…",
                                        leftSection=DashIconify(icon="lucide:search", width=14),
                                        size="xs",
                                        debounce=250,
                                        style={"flex": 1},
                                    ),
                                    dmc.Select(
                                        id="rlov-filter-type",
                                        data=LOV_TYPE_FILTER_OPTIONS,
                                        value="ALL",
                                        clearable=False,
                                        size="xs",
                                    ),
                                ],
                                gap="xs",
                                mb="sm",
                            ),
                            html.Div(
                                id="rlov-master-body",
                                className="rlov-scroll",
                                children=render_lov_master_list(
                                    items,
                                    selected_id=first_id,
                                    error=err,
                                ),
                            ),
                        ],
                    ),
                    dmc.Paper(
                        withBorder=True,
                        radius="sm",
                        p="md",
                        className="rlov-detail",
                        children=html.Div(
                            id="rlov-detail-body",
                            className="rlov-scroll",
                            children=render_lov_detail_panel(
                                ctx,
                                first_detail,
                                mode=init_mode,
                            ),
                        ),
                    ),
                ],
            ),
            modal_confirm(
                id="rlov-delete-modal",
                title="Xác nhận xóa Shared LOV",
                description=html.Div(
                    "Bạn có chắc chắn muốn xóa vĩnh viễn Shared LOV này khỏi thư viện dùng chung?",
                    id="rlov-delete-modal-desc",
                ),
                confirm_label="Xóa Shared LOV",
                danger=True,
            ),
        ],
    )


@callback(
    Output("rlov-static-box", "style"),
    Output("rlov-sql-box", "style"),
    Output("rlov-lookup-box", "style"),
    Input("rlov-type-input", "value"),
    prevent_initial_call=True,
)
def handle_lov_type_toggle(
    lov_type: str | None,
) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """Ẩn / hiện khung cấu hình theo loại nguồn LOV đang chọn."""
    t = str(lov_type or "STATIC").upper()
    return (
        {"display": "block" if t == "STATIC" else "none"},
        {"display": "block" if t == "SQL" else "none"},
        {"display": "block" if t == "LOOKUP" else "none"},
    )


@callback(
    Output("rlov-master-body", "children", allow_duplicate=True),
    Input("rlov-search-input", "value"),
    Input("rlov-filter-type", "value"),
    Input("rlov-refresh-btn", "n_clicks"),
    State("rlov-state-store", "data"),
    prevent_initial_call=True,
)
def handle_lov_filter_or_refresh(
    search: str | None,
    lov_type: str | None,
    _refresh: int | None,
    state: dict[str, Any] | None,
) -> Any:
    """Lọc hoặc làm mới danh sách Shared LOV bên trái."""
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    t_filter = None if not lov_type or lov_type == "ALL" else str(lov_type)
    res = list_shared_lovs(ctx, search=search, lov_type=t_filter)
    has_filter = bool((search or "").strip()) or bool(t_filter)
    selected_id = (state or {}).get("selected_id")
    if not res.ok:
        return render_lov_master_list(None, error=res.message or "Lỗi tải dữ liệu.")
    return render_lov_master_list(res.data or [], selected_id=selected_id, has_filter=has_filter)


@callback(
    Output("rlov-state-store", "data", allow_duplicate=True),
    Output("rlov-master-body", "children", allow_duplicate=True),
    Output("rlov-detail-body", "children", allow_duplicate=True),
    Input("rlov-create-btn", "n_clicks"),
    Input({"type": "rlov-select-item", "id": ALL}, "n_clicks"),
    State("rlov-state-store", "data"),
    State("rlov-search-input", "value"),
    State("rlov-filter-type", "value"),
    prevent_initial_call=True,
)
def handle_lov_select_or_new(
    create_clicks: int | None,
    select_clicks: list[int | None] | None,
    state: dict[str, Any] | None,
    search: str | None,
    lov_type: str | None,
) -> tuple[dict[str, Any], Any, Any]:
    """Bấm + Tạo LOV hoặc chọn một Shared LOV ở cột trái."""
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    new_state = dict(state or {})

    if trig == "rlov-create-btn":
        if not create_clicks:
            raise PreventUpdate
        new_state["mode"] = "create"
        new_state["selected_id"] = None
        new_state["row_version"] = 1
        t_filter = None if not lov_type or lov_type == "ALL" else str(lov_type)
        list_res = list_shared_lovs(ctx, search=search, lov_type=t_filter)
        master_ui = render_lov_master_list(
            list_res.data or [],
            selected_id=None,
            has_filter=bool((search or "").strip() or t_filter),
        )
        return new_state, master_ui, render_lov_detail_panel(ctx, None, mode="create")

    if isinstance(trig, dict) and trig.get("type") == "rlov-select-item":
        if not any(select_clicks or []):
            raise PreventUpdate
        lid = int(trig["id"])
        d_res = get_shared_lov(ctx, lid)
        if not d_res.ok or not d_res.data:
            raise PreventUpdate
        new_state["mode"] = "edit"
        new_state["selected_id"] = lid
        new_state["row_version"] = int(d_res.data.get("row_version") or 1)
        t_filter = None if not lov_type or lov_type == "ALL" else str(lov_type)
        list_res = list_shared_lovs(ctx, search=search, lov_type=t_filter)
        master_ui = render_lov_master_list(
            list_res.data or [],
            selected_id=lid,
            has_filter=bool((search or "").strip() or t_filter),
        )
        return new_state, master_ui, render_lov_detail_panel(ctx, d_res.data, mode="edit")

    raise PreventUpdate


@callback(
    output=[
        Output({"type": "df-wrap", "form": RLOV_FORM_KEY, "field": ALL}, "style", allow_duplicate=True),
        Output({"type": "df-meta", "form": ALL}, "data", allow_duplicate=True),
    ],
    inputs={
        "lov_type": Input("rlov-type-input", "value"),
        "is_active": Input("rlov-active-input", "checked"),
        "code": Input("rlov-code-input", "value"),
        "name": Input("rlov-name-input", "value"),
        "description": Input("rlov-desc-input", "value"),
        "ds_val": Input("rlov-ds-input", "value"),
        "lookup_type": Input("rlov-lookup-input", "value"),
        "cache_seconds": Input("rlov-cache-input", "value"),
        "max_rows": Input("rlov-maxrows-input", "value"),
        "static_text": Input("rlov-static-input", "value"),
        "sql_text": Input("rlov-sql-input", "value"),
    },
    state={
        "wrap_ids": State({"type": "df-wrap", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
        "meta_list": State({"type": "df-meta", "form": ALL}, "data"),
        "df_input_values": State({"type": "df-input", "form": RLOV_FORM_KEY, "field": ALL}, "value"),
        "df_input_ids": State({"type": "df-input", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
        "df_bool_values": State({"type": "df-bool", "form": RLOV_FORM_KEY, "field": ALL}, "checked"),
        "df_bool_ids": State({"type": "df-bool", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
    },
    prevent_initial_call=True,
)
def handle_sync_ext_context_rules(
    lov_type: str | None,
    is_active: bool | None,
    wrap_ids: list[dict[str, str]] | None,
    meta_list: list[dict[str, Any] | None] | None,
    df_input_values: list[Any] | None = None,
    df_input_ids: list[dict[str, str]] | None = None,
    df_bool_values: list[Any] | None = None,
    df_bool_ids: list[dict[str, str]] | None = None,
    code: str | None = None,
    name: str | None = None,
    description: str | None = None,
    ds_val: str | None = None,
    lookup_type: str | None = None,
    cache_seconds: int | None = None,
    max_rows: int | None = None,
    static_text: str | None = None,
    sql_text: str | None = None,
) -> tuple[list[Any], list[Any]]:
    """Cập nhật ngữ cảnh CORE vào tab Thông tin mở rộng để rule visible_when chạy tức thì."""
    if not wrap_ids:
        raise PreventUpdate
    pub = df_repo.get_published("LOV")
    if pub is None:
        raise PreventUpdate
    ext_fields, _ = extract_ext_form_spec(
        pub[0],
        pub[1].layout_json,
        core_columns=set(SHARED_LOV_CORE_COLUMNS),
    )
    if not ext_fields:
        raise PreventUpdate

    eff_type = str(lov_type or "STATIC").upper()
    ctx_updates: dict[str, Any] = {
        "LOV_TYPE": eff_type,
        "IS_ACTIVE": "Y" if (True if is_active is None else bool(is_active)) else "N",
    }
    if code is not None:
        ctx_updates["CODE"] = str(code).strip().upper()
    if name is not None:
        ctx_updates["NAME"] = str(name).strip()
    if description is not None:
        ctx_updates["DESCRIPTION"] = str(description).strip()
    if ds_val is not None:
        ctx_updates["DATA_SOURCE_ID"] = str(ds_val) if ds_val != "" else None
    if lookup_type is not None:
        ctx_updates["LOOKUP_TYPE"] = str(lookup_type).strip() or None
    if cache_seconds is not None:
        ctx_updates["CACHE_SECONDS"] = _parse_optional_int(cache_seconds, 300)
    if max_rows is not None:
        ctx_updates["MAX_ROWS"] = _parse_optional_int(max_rows, 5000)
    if static_text is not None:
        ctx_updates["STATIC_JSON"] = str(static_text)
    if sql_text is not None:
        ctx_updates["SQL_TEXT"] = str(sql_text)

    has_trailing_core_inputs = any(
        x is not None
        for x in (code, name, description, ds_val, lookup_type, cache_seconds, max_rows, static_text, sql_text)
    )
    if has_trailing_core_inputs:
        if eff_type != "STATIC" and "STATIC_JSON" in ctx_updates:
            ctx_updates["STATIC_JSON"] = None
        if eff_type != "SQL":
            if "DATA_SOURCE_ID" in ctx_updates:
                ctx_updates["DATA_SOURCE_ID"] = None
            if "SQL_TEXT" in ctx_updates:
                ctx_updates["SQL_TEXT"] = None
        if eff_type != "LOOKUP" and "LOOKUP_TYPE" in ctx_updates:
            ctx_updates["LOOKUP_TYPE"] = None

    existing_ctx: dict[str, Any] = {}
    for meta in meta_list or []:
        if isinstance(meta, dict) and meta.get("form_key") == RLOV_FORM_KEY:
            raw_ctx = meta.get("context_values")
            if isinstance(raw_ctx, dict):
                existing_ctx.update(raw_ctx)
            break

    eval_vals: dict[str, Any] = dict(existing_ctx)
    eval_vals.update(ctx_updates)
    if has_trailing_core_inputs:
        eval_vals = normalize_lov_core_context(eval_vals)
    ext_by_code = {f.field_code: f for f in ext_fields}
    for id_obj, val in zip(df_input_ids or [], df_input_values or [], strict=False):
        if id_obj and id_obj.get("field"):
            eval_vals[id_obj["field"]] = val
    for id_obj, val in zip(df_bool_ids or [], df_bool_values or [], strict=False):
        if id_obj and id_obj.get("field"):
            fc = id_obj["field"]
            f_meta = ext_by_code.get(fc)
            eval_vals[fc] = coerce_bool_with_format(bool(val), f_meta.format_json if f_meta else None)

    if has_trailing_core_inputs:
        active_all = [f for f in pub[0] if f.status == "ACTIVE"]
        vis_map = evaluate_visibility_map(active_all, eval_vals)
    else:
        vis_map = evaluate_visibility_map(ext_fields, eval_vals)
    wrap_styles: list[Any] = [
        ({} if vis_map.get(wid.get("field", ""), True) else {"display": "none"})
        for wid in wrap_ids
    ]
    new_metas: list[Any] = []
    for meta in meta_list or []:
        if isinstance(meta, dict) and meta.get("form_key") == RLOV_FORM_KEY:
            updated = dict(meta)
            meta_ctx = dict(meta.get("context_values") or {})
            meta_ctx.update(ctx_updates)
            if has_trailing_core_inputs:
                if eff_type != "STATIC" and "STATIC_JSON" in meta_ctx:
                    meta_ctx["STATIC_JSON"] = None
                if eff_type != "SQL":
                    if "DATA_SOURCE_ID" in meta_ctx:
                        meta_ctx["DATA_SOURCE_ID"] = None
                    if "SQL_TEXT" in meta_ctx:
                        meta_ctx["SQL_TEXT"] = None
                if eff_type != "LOOKUP" and "LOOKUP_TYPE" in meta_ctx:
                    meta_ctx["LOOKUP_TYPE"] = None
            updated["context_values"] = meta_ctx
            new_metas.append(updated)
        else:
            new_metas.append(dash.no_update)
    return wrap_styles, new_metas


@callback(
    Output("rlov-test-sql-result", "children"),
    Output("rlov-notif", "sendNotifications", allow_duplicate=True),
    Input("rlov-test-sql-btn", "n_clicks"),
    State("rlov-ds-input", "value"),
    State("rlov-sql-input", "value"),
    prevent_initial_call=True,
)
def handle_lov_sql_test(
    n_clicks: int | None,
    ds_val: str | None,
    sql_text: str | None,
) -> tuple[Any, list[Any]]:
    """Nút Kiểm tra SQL & Xem trước dữ liệu."""
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    return run_sql_test_helper(ctx, ds_val=ds_val, sql_text=sql_text)


@callback(
    Output("rlov-save-btn", "children"),
    Output("rlov-save-btn", "disabled"),
    Input("rlov-state-store", "data"),
)
def handle_sync_save_btn(state: dict[str, Any] | None) -> tuple[str, bool]:
    """Đồng bộ nhãn và trạng thái nút Lưu trên thanh tiêu đề theo chế độ hiện tại."""
    mode = str((state or {}).get("mode") or "empty")
    if mode == "edit":
        return "Lưu cập nhật", False
    if mode == "create":
        return "Tạo Shared LOV", False
    return "Tạo Shared LOV", True


@callback(
    Output("rlov-state-store", "data", allow_duplicate=True),
    Output("rlov-master-body", "children", allow_duplicate=True),
    Output("rlov-detail-body", "children", allow_duplicate=True),
    Output("rlov-notif", "sendNotifications", allow_duplicate=True),
    Output({"type": "df-error", "form": RLOV_FORM_KEY, "field": ALL}, "children", allow_duplicate=True),
    Output(df_saved_signal_id(RLOV_FORM_KEY), "data", allow_duplicate=True),
    Output("rlov-detail-tabs", "value", allow_duplicate=True),
    Input("rlov-save-btn", "n_clicks"),
    State("rlov-state-store", "data"),
    State("rlov-code-input", "value"),
    State("rlov-name-input", "value"),
    State("rlov-desc-input", "value"),
    State("rlov-type-input", "value"),
    State("rlov-ds-input", "value"),
    State("rlov-sql-input", "value"),
    State("rlov-lookup-input", "value"),
    State("rlov-static-input", "value"),
    State("rlov-cache-input", "value"),
    State("rlov-maxrows-input", "value"),
    State("rlov-active-input", "checked"),
    State("rlov-search-input", "value"),
    State("rlov-filter-type", "value"),
    State({"type": "df-input", "form": RLOV_FORM_KEY, "field": ALL}, "value"),
    State({"type": "df-input", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
    State({"type": "df-bool", "form": RLOV_FORM_KEY, "field": ALL}, "checked"),
    State({"type": "df-bool", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
    State({"type": "df-error", "form": RLOV_FORM_KEY, "field": ALL}, "id"),
    State("rlov-detail-tabs", "value"),
    prevent_initial_call=True,
)
def handle_lov_save(
    n_clicks: int | None,
    state: dict[str, Any] | None,
    code: str | None,
    name: str | None,
    description: str | None,
    lov_type: str | None,
    ds_val: str | None,
    sql_text: str | None,
    lookup_type: str | None,
    static_text: str | None,
    cache_seconds: int | None,
    max_rows: int | None,
    is_active: bool | None,
    search: str | None,
    filter_type: str | None,
    df_input_values: list[Any] | None = None,
    df_input_ids: list[dict[str, str]] | None = None,
    df_bool_values: list[Any] | None = None,
    df_bool_ids: list[dict[str, str]] | None = None,
    df_error_ids: list[dict[str, str]] | None = None,
    active_tab: str | None = "config",
) -> tuple[Any, Any, Any, list[Any], list[Any], Any, Any]:
    """Lưu tạo mới hoặc cập nhật Shared LOV (hợp nhất CORE từ tab Cấu hình LOV + EXT từ tab Thông tin mở rộng)."""
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    cur = dict(state or {})
    err_ids_list = list(df_error_ids or [])
    cur_mode: Literal["new", "edit"] = (
        "edit" if cur.get("mode") == "edit" and cur.get("selected_id") is not None else "new"
    )

    ext_attrs_payload: dict[str, Any] | None = None
    if has_published_lov_ext_fields():
        raw_ext: dict[str, Any] = {}
        for id_obj, val in zip(df_input_ids or [], df_input_values or [], strict=False):
            if id_obj and id_obj.get("field"):
                raw_ext[id_obj["field"]] = val
        for id_obj, val in zip(df_bool_ids or [], df_bool_values or [], strict=False):
            if id_obj and id_obj.get("field"):
                raw_ext[id_obj["field"]] = bool(val)
        core_ctx: dict[str, Any] = normalize_lov_core_context(
            {
                "CODE": (code or "").strip().upper(),
                "NAME": (name or "").strip(),
                "DESCRIPTION": (description or "").strip(),
                "IS_ACTIVE": "Y" if (True if is_active is None else bool(is_active)) else "N",
                "LOV_TYPE": str(lov_type or "STATIC").upper(),
                "DATA_SOURCE_ID": str(ds_val) if ds_val not in (None, "") else None,
                "LOOKUP_TYPE": (lookup_type or "").strip() or None,
                "CACHE_SECONDS": _parse_optional_int(cache_seconds, 300),
                "MAX_ROWS": _parse_optional_int(max_rows, 5000),
                "STATIC_JSON": static_text or "",
                "SQL_TEXT": sql_text or "",
            }
        )
        ext_res = validate_shared_lov_ext_fields(
            ctx,
            mode=cur_mode,
            lov_id=cur.get("selected_id"),
            raw_ext_values=raw_ext,
            context_values=core_ctx,
        )
        if not ext_res.ok:
            f_errs = (ext_res.details or {}).get("field_errors") if isinstance(ext_res.details, dict) else {}
            if not isinstance(f_errs, dict):
                f_errs = {}
            err_children = [
                f_errs.get(eid["field"], "") if isinstance(eid, dict) else "" for eid in err_ids_list
            ]
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error(ext_res.message or "Dữ liệu mở rộng chưa hợp lệ.")],
                err_children,
                dash.no_update,
                "ext",
            )
        ext_attrs_payload = ext_res.data or {}

    saved, err = save_lov_helper(
        ctx,
        mode=str(cur.get("mode") or "create"),
        selected_id=cur.get("selected_id"),
        row_version=int(cur.get("row_version") or 1),
        code=code,
        name=name,
        description=description,
        lov_type=lov_type,
        ds_val=ds_val,
        sql_text=sql_text,
        lookup_type=lookup_type,
        static_text=static_text,
        cache_seconds=cache_seconds,
        max_rows=max_rows,
        is_active=is_active,
        ext_attrs=ext_attrs_payload,
    )
    if err or saved is None:
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            [toast_error(err or "Không lưu được.")],
            ["" for _ in err_ids_list],
            dash.no_update,
            "config",
        )

    lid = int(saved["id"])
    cur["mode"] = "edit"
    cur["selected_id"] = lid
    cur["row_version"] = int(saved.get("row_version") or 1)
    t_filter = None if not filter_type or filter_type == "ALL" else str(filter_type)
    list_res = list_shared_lovs(ctx, search=search, lov_type=t_filter)
    master_ui = render_lov_master_list(
        list_res.data or [],
        selected_id=lid,
        has_filter=bool((search or "").strip() or t_filter),
    )
    detail_ui = render_lov_detail_panel(ctx, saved, mode="edit", active_tab=active_tab or "config")
    signal: Any = (
        {
            "entity_code": "LOV",
            "record_id": lid,
            "mode": cur_mode,
            "message": f"Đã lưu Shared LOV {saved['code']}.",
            "ts": time.time(),
        }
        if ext_attrs_payload is not None
        else dash.no_update
    )
    return (
        cur,
        master_ui,
        detail_ui,
        [toast_success(f"Đã lưu Shared LOV {saved['code']}.")],
        ["" for _ in err_ids_list],
        signal,
        dash.no_update,
    )


@callback(
    Output("rlov-delete-modal", "opened", allow_duplicate=True),
    Output("rlov-state-store", "data", allow_duplicate=True),
    Input({"type": "rlov-delete-item", "id": ALL}, "n_clicks"),
    Input("rlov-delete-modal-cancel", "n_clicks"),
    State("rlov-state-store", "data"),
    prevent_initial_call=True,
)
def handle_lov_delete_modal(
    del_clicks: list[int | None] | None,
    cancel_clicks: int | None,
    state: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any]]:
    """Mở / đóng modal xác nhận xóa Shared LOV."""
    trig = dash.callback_context.triggered_id
    cur = dict(state or {})
    if trig == "rlov-delete-modal-cancel":
        if not cancel_clicks:
            raise PreventUpdate
        cur["pending_delete_id"] = None
        return False, cur
    if isinstance(trig, dict) and trig.get("type") == "rlov-delete-item":
        if not any(del_clicks or []):
            raise PreventUpdate
        cur["pending_delete_id"] = int(trig["id"])
        return True, cur
    raise PreventUpdate


@callback(
    Output("rlov-delete-modal", "opened", allow_duplicate=True),
    Output("rlov-state-store", "data", allow_duplicate=True),
    Output("rlov-master-body", "children", allow_duplicate=True),
    Output("rlov-detail-body", "children", allow_duplicate=True),
    Output("rlov-notif", "sendNotifications", allow_duplicate=True),
    Input("rlov-delete-modal-confirm", "n_clicks"),
    State("rlov-state-store", "data"),
    State("rlov-search-input", "value"),
    State("rlov-filter-type", "value"),
    prevent_initial_call=True,
)
def handle_lov_delete_confirm(
    confirm_clicks: int | None,
    state: dict[str, Any] | None,
    search: str | None,
    filter_type: str | None,
) -> tuple[Any, Any, Any, Any, list[Any]]:
    """Thực hiện xóa Shared LOV sau khi xác nhận."""
    if not confirm_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    cur = dict(state or {})
    del_id = cur.get("pending_delete_id")
    if del_id is None:
        raise PreventUpdate
    res = delete_shared_lov(ctx, int(del_id))
    cur["pending_delete_id"] = None
    if not res.ok:
        return False, cur, dash.no_update, dash.no_update, [toast_error(res.message or "Không xóa được Shared LOV.")]

    if cur.get("selected_id") == int(del_id):
        cur["selected_id"] = None
        cur["mode"] = "empty"
    t_filter = None if not filter_type or filter_type == "ALL" else str(filter_type)
    list_res = list_shared_lovs(ctx, search=search, lov_type=t_filter)
    items = list_res.data or []
    master_ui = render_lov_master_list(
        items,
        selected_id=cur.get("selected_id"),
        has_filter=bool((search or "").strip() or t_filter),
    )
    detail_ui = (
        render_lov_detail_panel(ctx, None, mode="empty")
        if cur.get("selected_id") is None
        else dash.no_update
    )
    code_str = (res.data or {}).get("code", "")
    return False, cur, master_ui, detail_ui, [toast_success(f"Đã xóa Shared LOV {code_str}.")]
