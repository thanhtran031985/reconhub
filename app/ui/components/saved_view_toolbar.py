"""Thanh công cụ, Modal và Clientside Callbacks Quản lý Template / Saved Views dùng chung."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash import Input, Output, State, clientside_callback, dcc, html
from dash_iconify import DashIconify

_SOFT_BORDER = "1px solid color-mix(in srgb, var(--mantine-color-default-border) 55%, transparent)"
_SOFT_RED_BORDER = "1px solid color-mix(in srgb, var(--mantine-color-red-6) 35%, transparent)"

_REGISTERED_SAVED_VIEW_KEYS: set[str] = set()


def _floating_icon_btn(
    *,
    btn_id: str,
    label: str,
    icon: str,
    color: str = "gray",
    variant: str = "subtle",
    tooltip_id: str | None = None,
    extra_props: dict[str, Any] | None = None,
) -> Any:
    """Nút icon gọn kèm Tooltip khi hover cho thanh floating Saved Views."""
    btn_kwargs: dict[str, Any] = {
        "id": btn_id,
        "variant": variant,
        "color": color,
        "size": 34,
        "radius": "xl",
        "className": "rh-sv-icon-btn",
        "aria-label": label,
    }
    if extra_props:
        btn_kwargs.update(extra_props)
    tooltip_kwargs: dict[str, Any] = {
        "label": label,
        "position": "left",
        "withArrow": True,
        "openDelay": 150,
    }
    if tooltip_id is not None:
        tooltip_kwargs["id"] = tooltip_id
    return dmc.Tooltip(
        dmc.ActionIcon(
            DashIconify(icon=icon, width=18),
            **btn_kwargs,
        ),
        **tooltip_kwargs,
    )


def saved_view_toolbar(
    prefix: str,
    *,
    mb: str | None = None,
    select_id: str | None = None,
    btn_prefix: str | None = None,
    notification_id: str | None = None,
    select_w: int = 220,
    variant: str = "inline",
) -> Any:
    """Dựng thanh công cụ Saved Views chuẩn Fluent Compact kèm slot #<prefix>-ext-cols-slot
    cho nút 'Ẩn/hiện cột (k/N)' (bắt buộc gắn ReconTabulatorDFF.mountColumnPicker trên mọi màn hình).

    variant:
        - "inline" (mặc định): thẻ Paper nằm ngang phía trên lưới.
        - "floating": nút nổi (FAB) cố định góc phải bên dưới, bấm để ẩn/hiện thanh toolbar dạng icon + tooltip.
    """
    sel_id = select_id or f"{prefix}-view-select"
    bp = btn_prefix or f"{prefix}-btn"
    notif_id = notification_id or f"{prefix}-grid-notification"

    if variant == "floating":
        toolbar_panel = dmc.Paper(
            dmc.Stack(
                [
                    _floating_icon_btn(
                        btn_id=f"{sel_id}-picker",
                        tooltip_id=f"{prefix}-view-picker-tooltip",
                        label="Chọn Template/View",
                        icon="lucide:layers",
                        extra_props={
                            "data-sv-view-picker": sel_id,
                            "data-sv-prefix": prefix,
                        },
                    ),
                    dmc.Divider(orientation="horizontal", w=20),
                    _floating_icon_btn(
                        btn_id=f"{bp}-save-view",
                        label="Lưu vị trí cột",
                        icon="lucide:save",
                        color="blue",
                        variant="light",
                    ),
                    _floating_icon_btn(
                        btn_id=f"{bp}-save-as-view",
                        label="Lưu thành View mới...",
                        icon="lucide:file-plus-2",
                    ),
                    _floating_icon_btn(
                        btn_id=f"{bp}-set-default",
                        label="Đặt mặc định",
                        icon="lucide:star",
                    ),
                    _floating_icon_btn(
                        btn_id=f"{bp}-reset-default",
                        label="Khôi phục gốc",
                        icon="lucide:rotate-ccw",
                    ),
                    _floating_icon_btn(
                        btn_id=f"{bp}-delete-view",
                        label="Xóa View",
                        icon="lucide:trash-2",
                        color="red",
                    ),
                    dmc.Divider(orientation="horizontal", w=20),
                    dmc.Tooltip(
                        html.Span(
                            id=f"{prefix}-ext-cols-slot",
                            className="rh-sv-ext-cols-slot",
                            **{"data-icon-only": "1"},  # type: ignore[arg-type]
                        ),
                        id=f"{prefix}-ext-cols-tooltip",
                        label="Ẩn/hiện cột",
                        position="left",
                        withArrow=True,
                        openDelay=150,
                    ),
                ],
                gap=4,
                align="center",
            ),
            id=f"{prefix}-sv-toolbar",
            withBorder=True,
            radius="xl",
            shadow="md",
            className="rh-sv-floating-bar",
            **{"aria-label": "Thanh công cụ Template/View"},
        )

        fab_btn = dmc.Tooltip(
            dmc.ActionIcon(
                [
                    html.Span(
                        DashIconify(icon="lucide:layout-grid", width=18),
                        className="rh-sv-fab-icon-closed",
                    ),
                    html.Span(
                        DashIconify(icon="lucide:x", width=18),
                        className="rh-sv-fab-icon-open",
                    ),
                ],
                id=f"{prefix}-sv-fab",
                variant="filled",
                color="blue",
                radius="xl",
                size=38,
                className="rh-sv-fab",
                **{
                    "aria-label": "Template/View",
                    "aria-expanded": "false",
                    "aria-controls": f"{prefix}-sv-toolbar",
                    "data-sv-fab-toggle": prefix,
                },
            ),
            id=f"{prefix}-sv-fab-tooltip",
            label="Template/View",
            position="left",
            withArrow=True,
            openDelay=150,
        )

        return html.Div(
            [
                dcc.Input(
                    id=sel_id,
                    type="hidden",
                    value="default",
                    style={"display": "none"},
                ),
                html.Span(
                    id=notif_id,
                    className="rh-sv-floating-notif",
                    **{"aria-live": "polite"},  # type: ignore[arg-type]
                ),
                html.Div(
                    [toolbar_panel, fab_btn],
                    className="rh-sv-floating-row",
                ),
            ],
            id=f"{prefix}-sv-dock",
            className="rh-sv-floating-dock",
            **{"data-sv-dock": prefix, "data-sv-select-id": sel_id},  # type: ignore[arg-type]
        )

    paper_kwargs: dict[str, Any] = {
        "withBorder": True,
        "radius": "sm",
        "style": {"backgroundColor": "var(--surface-2, #FAFAFA)"},
    }
    if mb is not None:
        paper_kwargs["mb"] = mb

    return dmc.Paper(
        dmc.Group(
            [
                dmc.Group(
                    [
                        DashIconify(icon="lucide:layout-grid", width=16, color="var(--ink-soft)"),
                        dmc.Text("Template/View:", size="xs", fw=600),
                        dmc.Select(
                            id=sel_id,
                            data=[{"label": "Mặc định hệ thống", "value": "default"}],
                            value="default",
                            size="xs",
                            w=select_w,
                            styles={"input": {"height": "28px", "minHeight": "28px", "fontSize": "12px"}},
                        ),
                        dmc.Button(
                            "Lưu vị trí cột",
                            id=f"{bp}-save-view",
                            size="xs",
                            color="blue",
                            style={"height": "28px", "fontSize": "12px"},
                        ),
                        dmc.Button(
                            "Lưu thành View mới...",
                            id=f"{bp}-save-as-view",
                            size="xs",
                            variant="default",
                            style={"height": "28px", "fontSize": "12px"},
                        ),
                        dmc.Button(
                            "Đặt mặc định",
                            id=f"{bp}-set-default",
                            size="xs",
                            variant="subtle",
                            color="gray",
                            style={"height": "28px", "fontSize": "12px", "border": _SOFT_BORDER},
                        ),
                        dmc.Button(
                            "Khôi phục gốc",
                            id=f"{bp}-reset-default",
                            size="xs",
                            variant="subtle",
                            color="gray",
                            style={"height": "28px", "fontSize": "12px", "border": _SOFT_BORDER},
                        ),
                        dmc.Button(
                            "Xóa View",
                            id=f"{bp}-delete-view",
                            size="xs",
                            variant="subtle",
                            color="red",
                            style={"height": "28px", "fontSize": "12px", "border": _SOFT_RED_BORDER},
                        ),
                        html.Span(id=f"{prefix}-ext-cols-slot"),
                    ],
                    gap="xs",
                    align="center",
                ),
                html.Span(
                    id=notif_id,
                    style={
                        "fontSize": "11px",
                        "color": "var(--ok, #2B8A3E)",
                        "fontWeight": "600",
                        "transition": "opacity 0.3s ease",
                        "opacity": "0",
                    },
                ),
            ],
            justify="space-between",
            align="center",
            p="xs",
        ),
        **paper_kwargs,
    )


def saved_view_modals(
    modal_prefix: str,
    *,
    noun: str = "Template / View",
    save_btn_label: str | None = None,
    delete_btn_label: str | None = None,
    default_checkbox_label: str = "Đặt làm giao diện mặc định khi mở trang",
    placeholder: str = "Nhập tên view (vd: Xem nhanh, Báo cáo cá nhân...)",
) -> list[Any]:
    """Dựng bộ 2 Modal (Lưu View mới & Xóa View) dùng chung với đúng quy ước ID `<modal_prefix>-*`."""
    short_noun = "View" if noun == "View" else "Template"
    resolved_save_lbl = save_btn_label or f"Lưu {short_noun}"
    resolved_del_lbl = delete_btn_label or f"Xóa {short_noun}"

    save_modal = dmc.Modal(
        id=f"{modal_prefix}-save-view-modal",
        title=dmc.Group(
            [
                DashIconify(icon="lucide:layout-grid", width=18, color="var(--primary, #2563EB)"),
                dmc.Text(f"Lưu {noun} mới", fw=600, size="sm"),
            ],
            gap="xs",
        ),
        children=dmc.Stack(
            [
                dmc.TextInput(
                    id=f"{modal_prefix}-new-view-name",
                    label=f"Tên {noun}",
                    placeholder=placeholder,
                    withAsterisk=True,
                    size="sm",
                ),
                dmc.Checkbox(
                    id=f"{modal_prefix}-new-view-default",
                    label=default_checkbox_label,
                    size="sm",
                ),
                dmc.Group(
                    [
                        dmc.Button(
                            "Hủy",
                            id=f"{modal_prefix}-cancel-save-view-btn",
                            variant="subtle",
                            color="gray",
                            size="xs",
                        ),
                        dmc.Button(
                            resolved_save_lbl,
                            id=f"{modal_prefix}-confirm-save-view-btn",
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

    delete_modal = dmc.Modal(
        id=f"{modal_prefix}-delete-view-modal",
        title=dmc.Group(
            [
                DashIconify(icon="lucide:trash-2", width=18, color="var(--crit, #DC2626)"),
                dmc.Text(f"Xóa {noun}", fw=600, size="sm", c="var(--crit, #DC2626)"),
            ],
            gap="xs",
        ),
        children=dmc.Stack(
            [
                dmc.Text(
                    f"Bạn có chắc chắn muốn xóa {noun} này? Thao tác này không thể hoàn tác.",
                    size="sm",
                    c="dimmed",
                ),
                dmc.Group(
                    [
                        dmc.Button(
                            "Hủy",
                            id=f"{modal_prefix}-cancel-delete-view-btn",
                            variant="subtle",
                            color="gray",
                            size="xs",
                        ),
                        dmc.Button(
                            resolved_del_lbl,
                            id=f"{modal_prefix}-confirm-delete-view-btn",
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
    return [save_modal, delete_modal]


def register_saved_view_callbacks(
    prefix: str,
    controller_expr: str,
    *,
    modal_prefix: str | None = None,
    select_id: str | None = None,
    btn_prefix: str | None = None,
    notification_id: str | None = None,
    empty_name_error: str = "Vui lòng nhập tên cho Template / View.",
) -> None:
    """Đăng ký 9 clientside callbacks điều khiển thanh công cụ & modal Saved Views (idempotent)."""
    mp = modal_prefix or prefix
    sel_id = select_id or f"{prefix}-view-select"
    bp = btn_prefix or f"{prefix}-btn"
    notif_id = notification_id or f"{prefix}-grid-notification"

    reg_key = f"{prefix}:{mp}:{sel_id}:{bp}:{notif_id}"
    if reg_key in _REGISTERED_SAVED_VIEW_KEYS:
        return
    _REGISTERED_SAVED_VIEW_KEYS.add(reg_key)

    clientside_callback(
        f"""
        function(n_clicks) {{
            if (n_clicks && {controller_expr}) {{
                {controller_expr}.saveCurrentView();
            }}
            return window.dash_clientside.no_update;
        }}
        """,
        Output(notif_id, "children", allow_duplicate=True),
        Input(f"{bp}-save-view", "n_clicks"),
        prevent_initial_call=True,
    )

    clientside_callback(
        """
        function(n_clicks) {
            var nu = window.dash_clientside.no_update;
            if (!n_clicks) return [nu, nu, nu, nu];
            return [true, "", null, false];
        }
        """,
        Output(f"{mp}-save-view-modal", "opened"),
        Output(f"{mp}-new-view-name", "value"),
        Output(f"{mp}-new-view-name", "error"),
        Output(f"{mp}-new-view-default", "checked"),
        Input(f"{bp}-save-as-view", "n_clicks"),
        prevent_initial_call=True,
    )

    clientside_callback(
        """
        function(n_clicks) {
            if (!n_clicks) return window.dash_clientside.no_update;
            return false;
        }
        """,
        Output(f"{mp}-save-view-modal", "opened", allow_duplicate=True),
        Input(f"{mp}-cancel-save-view-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(n_clicks, name, isDefault) {{
            var nu = window.dash_clientside.no_update;
            if (!n_clicks) return [nu, nu];
            var vName = (name || "").trim();
            if (!vName) {{
                return [true, {empty_name_error!r}];
            }}
            if ({controller_expr} && {controller_expr}.saveNewView) {{
                {controller_expr}.saveNewView(vName, !!isDefault);
            }}
            return [false, null];
        }}
        """,
        Output(f"{mp}-save-view-modal", "opened", allow_duplicate=True),
        Output(f"{mp}-new-view-name", "error", allow_duplicate=True),
        Input(f"{mp}-confirm-save-view-btn", "n_clicks"),
        State(f"{mp}-new-view-name", "value"),
        State(f"{mp}-new-view-default", "checked"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(n_clicks, viewId) {{
            if (n_clicks && {controller_expr}) {{
                {controller_expr}.setDefaultView(viewId || "default");
            }}
            return window.dash_clientside.no_update;
        }}
        """,
        Output(notif_id, "children", allow_duplicate=True),
        Input(f"{bp}-set-default", "n_clicks"),
        State(sel_id, "value"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(n_clicks) {{
            if (n_clicks && {controller_expr}) {{
                {controller_expr}.resetToDefault();
            }}
            return window.dash_clientside.no_update;
        }}
        """,
        Output(notif_id, "children", allow_duplicate=True),
        Input(f"{bp}-reset-default", "n_clicks"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(n_clicks, viewId) {{
            if (!n_clicks) return window.dash_clientside.no_update;
            var activeId = ({controller_expr} && {controller_expr}.activeViewId)
                ? {controller_expr}.activeViewId
                : viewId;
            if (!activeId || activeId === "default") {{
                if ({controller_expr} && {controller_expr}.showStatusNotification) {{
                    {controller_expr}.showStatusNotification("Không thể xóa View mặc định hệ thống.");
                }}
                return false;
            }}
            return true;
        }}
        """,
        Output(f"{mp}-delete-view-modal", "opened"),
        Input(f"{bp}-delete-view", "n_clicks"),
        State(sel_id, "value"),
        prevent_initial_call=True,
    )

    clientside_callback(
        """
        function(n_clicks) {
            if (!n_clicks) return window.dash_clientside.no_update;
            return false;
        }
        """,
        Output(f"{mp}-delete-view-modal", "opened", allow_duplicate=True),
        Input(f"{mp}-cancel-delete-view-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(n_clicks, viewId) {{
            if (!n_clicks) return window.dash_clientside.no_update;
            var activeId = ({controller_expr} && {controller_expr}.activeViewId)
                ? {controller_expr}.activeViewId
                : viewId;
            if ({controller_expr} && {controller_expr}.deleteView) {{
                {controller_expr}.deleteView(activeId);
            }}
            return false;
        }}
        """,
        Output(f"{mp}-delete-view-modal", "opened", allow_duplicate=True),
        Input(f"{mp}-confirm-delete-view-btn", "n_clicks"),
        State(sel_id, "value"),
        prevent_initial_call=True,
    )

    clientside_callback(
        f"""
        function(viewId) {{
            if (viewId && {controller_expr}) {{
                {controller_expr}.applyView(viewId);
            }}
            return window.dash_clientside.no_update;
        }}
        """,
        Output(notif_id, "children", allow_duplicate=True),
        Input(sel_id, "value"),
        prevent_initial_call=True,
    )
