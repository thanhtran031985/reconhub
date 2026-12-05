"""Shared dmc.Table DFF column picker & standalone 'Mở rộng' cell button (Task 117 — Round 2)."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash_iconify import DashIconify


def resolve_visible_ext_cols(
    all_ext_cols: list[dict[str, Any]],
    stored_map: dict[str, bool] | None,
) -> list[dict[str, Any]]:
    """Lọc danh sách cột mở rộng đang bật dựa trên stored_map (localStorage) hoặc default_visible."""
    if not all_ext_cols:
        return []
    vis_map = stored_map if isinstance(stored_map, dict) else {}
    out: list[dict[str, Any]] = []
    for col in all_ext_cols:
        field_key = str(col.get("field") or "")
        if not field_key:
            continue
        if field_key in vis_map:
            is_vis = bool(vis_map[field_key])
        else:
            is_vis = bool(col.get("default_visible", True))
        if is_vis:
            out.append(col)
    return out


def values_to_visibility_map(
    all_ext_cols: list[dict[str, Any]],
    selected_fields: list[str] | None,
) -> dict[str, bool]:
    """Chuyển danh sách value được tick từ dmc.CheckboxGroup thành bản đồ lưu dcc.Store(local)."""
    chosen = set(selected_fields or [])
    return {
        str(col["field"]): (str(col["field"]) in chosen)
        for col in all_ext_cols
        if col.get("field")
    }


def dff_table_column_picker(
    checkbox_group_id: Any,
    all_ext_cols: list[dict[str, Any]],
    stored_map: dict[str, bool] | None = None,
) -> Any:
    """Nút 'Cột mở rộng (k/N)' dùng cho bảng dmc.Table (/data-sources, /lookups).

    Khi không có trường EXT nào được Publish, vẫn giữ dmc.CheckboxGroup ẩn trong DOM
    để callback tĩnh không vi phạm CAND-UI-005.
    """
    valid_cols = [c for c in (all_ext_cols or []) if c.get("field")]
    if not valid_cols:
        return dmc.Box(
            dmc.CheckboxGroup(id=checkbox_group_id, children=[], value=[]),
            display="none",
        )

    visible_cols = resolve_visible_ext_cols(valid_cols, stored_map)
    checked_fields = [str(c["field"]) for c in visible_cols]
    checkbox_items = [
        dmc.Checkbox(
            label=str(c.get("label") or c.get("code") or c.get("field") or ""),
            value=str(c["field"]),
            size="xs",
        )
        for c in valid_cols
    ]

    return dmc.Menu(
        [
            dmc.MenuTarget(
                dmc.Button(
                    f"Cột mở rộng ({len(checked_fields)}/{len(valid_cols)})",
                    size="xs",
                    variant="default",
                    leftSection=DashIconify(icon="lucide:columns-3", width=14),
                    className="rh-hover-border-btn",
                )
            ),
            dmc.MenuDropdown(
                dmc.ScrollArea(
                    dmc.CheckboxGroup(
                        id=checkbox_group_id,
                        value=checked_fields,
                        children=dmc.Stack(checkbox_items, gap="xs"),
                    ),
                    mah=260,
                    type="auto",
                ),
                p="xs",
                miw=220,
            ),
        ],
        closeOnItemClick=False,
        position="bottom-end",
        shadow="md",
    )


def dff_open_cell_button(
    btn_id: dict[str, Any],
    tooltip: str = "Nhập / xem thông tin mở rộng",
) -> Any:
    """Nút căn giữa cho cột độc lập dmc.TableTh('Mở rộng') / dmc.TableTd."""
    return dmc.Tooltip(
        label=tooltip,
        withArrow=True,
        children=dmc.ActionIcon(
            DashIconify(icon="lucide:sliders-horizontal", width=15),
            id=btn_id,
            variant="subtle",
            color="blue",
            size="sm",
            **{"aria-label": tooltip},
        ),
    )
