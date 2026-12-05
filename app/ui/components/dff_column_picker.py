"""Shared dmc.Table column visibility picker ('Ẩn/hiện cột (k/N)') & standalone 'Mở rộng' cell button."""

from __future__ import annotations

from typing import Any

import dash_mantine_components as dmc
from dash_iconify import DashIconify


def _normalize_col_group(
    cols: list[dict[str, Any]] | None,
    group_name: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in cols or []:
        if not isinstance(raw, dict):
            continue
        field_key = str(raw.get("field") or "").strip()
        if not field_key or field_key in seen:
            continue
        seen.add(field_key)
        item = dict(raw)
        item["field"] = field_key
        item["label"] = str(raw.get("label") or raw.get("code") or field_key)
        item["default_visible"] = bool(raw.get("default_visible", True))
        item["locked"] = bool(raw.get("locked", False)) if group_name == "base" else False
        item["primary"] = bool(raw.get("primary", False)) if group_name == "base" else False
        item["group"] = group_name
        out.append(item)
    return out


def combine_picker_columns(
    base_cols: list[dict[str, Any]] | None,
    ext_cols: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Gộp danh sách cột theo đúng thứ tự ưu tiên: Cột trong bảng (base) trước, Cột mở rộng (ext) sau."""
    norm_base = _normalize_col_group(base_cols, "base")
    base_fields = {str(c["field"]) for c in norm_base}
    norm_ext = [
        c for c in _normalize_col_group(ext_cols, "ext") if str(c["field"]) not in base_fields
    ]
    return [*norm_base, *norm_ext]


def default_visibility_map(
    base_cols: list[dict[str, Any]] | None,
    ext_cols: list[dict[str, Any]] | None = None,
) -> dict[str, bool]:
    """Bản đồ hiển thị mặc định: cột chuẩn luôn True, cột mở rộng theo default_visible (show_in_list)."""
    combined = combine_picker_columns(base_cols, ext_cols)
    return {
        str(col["field"]): (True if col.get("locked") else bool(col.get("default_visible", True)))
        for col in combined
    }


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


def resolve_visible_table_cols(
    base_cols: list[dict[str, Any]] | None,
    ext_cols: list[dict[str, Any]] | None,
    stored_map: dict[str, bool] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Phân giải danh sách cột đang hiển thị trên bảng theo thứ tự chuẩn: (visible_base_cols, visible_ext_cols).

    Đảm bảo:
    - Cột chuẩn có locked=True luôn hiển thị.
    - Nếu người dùng bỏ chọn hết sạch khi có base_cols, giữ lại ít nhất cột chuẩn đầu tiên để bảng không rỗng 0 cột.
    - Cột chuẩn luôn tách riêng và đứng trước cột mở rộng.
    """
    norm_base = _normalize_col_group(base_cols, "base")
    base_fields = {str(c["field"]) for c in norm_base}
    norm_ext = [
        c for c in _normalize_col_group(ext_cols, "ext") if str(c["field"]) not in base_fields
    ]
    vis_map = stored_map if isinstance(stored_map, dict) else {}

    vis_base: list[dict[str, Any]] = []
    for col in norm_base:
        fk = str(col["field"])
        if col.get("locked"):
            is_vis = True
        elif fk in vis_map:
            is_vis = bool(vis_map[fk])
        else:
            is_vis = bool(col.get("default_visible", True))
        if is_vis:
            vis_base.append(col)

    vis_ext: list[dict[str, Any]] = []
    for col in norm_ext:
        fk = str(col["field"])
        if fk in vis_map:
            is_vis = bool(vis_map[fk])
        else:
            is_vis = bool(col.get("default_visible", True))
        if is_vis:
            vis_ext.append(col)

    if norm_base and not vis_base and not vis_ext:
        primary_col = next((c for c in norm_base if c.get("primary")), norm_base[0])
        vis_base.append(primary_col)

    return vis_base, vis_ext


def values_to_visibility_map(
    all_cols: list[dict[str, Any]],
    selected_fields: list[str] | None,
) -> dict[str, bool]:
    """Chuyển danh sách value từ dmc.CheckboxGroup thành bản đồ lưu dcc.Store(local), bảo vệ cột locked / tối thiểu 1 cột."""
    chosen = {str(v) for v in (selected_fields or [])}
    valid_cols = [c for c in (all_cols or []) if isinstance(c, dict) and c.get("field")]
    result: dict[str, bool] = {}
    has_base_col = False
    first_base_field: str | None = None
    primary_base_field: str | None = None

    for col in valid_cols:
        fk = str(col["field"])
        is_base = str(col.get("group") or ("ext" if fk.startswith("ext__") else "base")) == "base"
        if is_base:
            has_base_col = True
            if first_base_field is None:
                first_base_field = fk
            if col.get("primary") and primary_base_field is None:
                primary_base_field = fk
        if is_base and col.get("locked"):
            result[fk] = True
        else:
            result[fk] = fk in chosen

    fallback_field = primary_base_field or first_base_field
    if has_base_col and fallback_field is not None and not any(result.values()):
        result[fallback_field] = True

    return result


def table_column_picker(
    checkbox_group_id: Any,
    base_cols: list[dict[str, Any]] | None,
    ext_cols: list[dict[str, Any]] | None = None,
    stored_map: dict[str, bool] | None = None,
    *,
    quick_action_type: str | None = None,
) -> Any:
    """Nút 'Ẩn/hiện cột (k/N)' dùng chung cho bảng dmc.Table (/data-sources, /lookups và màn hình tương lai).

    - Nhóm 'Cột trong bảng' luôn hiển thị ở trên, nhóm 'Cột mở rộng' (nếu có) hiển thị phía dưới.
    - Khi danh sách cột rỗng hoàn toàn, vẫn giữ dmc.CheckboxGroup ẩn trong DOM để an toàn CAND-UI-005.
    """
    norm_base = _normalize_col_group(base_cols, "base")
    base_fields = {str(c["field"]) for c in norm_base}
    norm_ext = [
        c for c in _normalize_col_group(ext_cols, "ext") if str(c["field"]) not in base_fields
    ]
    total_count = len(norm_base) + len(norm_ext)
    if total_count == 0:
        return dmc.Box(
            dmc.CheckboxGroup(id=checkbox_group_id, children=[], value=[]),
            display="none",
        )

    vis_base, vis_ext = resolve_visible_table_cols(norm_base, norm_ext, stored_map)
    checked_fields = [str(c["field"]) for c in vis_base] + [str(c["field"]) for c in vis_ext]
    only_one_left = len(checked_fields) <= 1 and len(norm_base) > 0

    sections: list[Any] = []
    if norm_base:
        sections.append(dmc.Text("Cột trong bảng", size="xs", fw=700, c="dimmed"))
        base_items = [
            dmc.Checkbox(
                label=str(c["label"]),
                value=str(c["field"]),
                size="xs",
                disabled=bool(c.get("locked")) or (only_one_left and str(c["field"]) in checked_fields),
            )
            for c in norm_base
        ]
        sections.append(dmc.Stack(base_items, gap="xs"))

    if norm_ext:
        if norm_base:
            sections.append(dmc.Divider(my=2))
        sections.append(dmc.Text("Cột mở rộng", size="xs", fw=700, c="dimmed"))
        ext_items = [
            dmc.Checkbox(
                label=str(c["label"]),
                value=str(c["field"]),
                size="xs",
                disabled=only_one_left and str(c["field"]) in checked_fields,
            )
            for c in norm_ext
        ]
        sections.append(dmc.Stack(ext_items, gap="xs"))

    dropdown_children: list[Any] = []
    if quick_action_type:
        dropdown_children.append(
            dmc.Group(
                [
                    dmc.Button(
                        "Hiện tất cả",
                        id={"type": quick_action_type, "action": "show_all"},
                        variant="subtle",
                        color="blue",
                        size="compact-xs",
                    ),
                    dmc.Button(
                        "Mặc định",
                        id={"type": quick_action_type, "action": "default"},
                        variant="subtle",
                        color="gray",
                        size="compact-xs",
                    ),
                ],
                justify="space-between",
                gap="xs",
                mb=4,
            )
        )
        dropdown_children.append(dmc.Divider(mb=6))

    dropdown_children.append(
        dmc.ScrollArea(
            dmc.CheckboxGroup(
                id=checkbox_group_id,
                value=checked_fields,
                children=dmc.Stack(sections, gap="xs"),
            ),
            mah=280,
            type="auto",
        )
    )

    menu_key = (
        f"{checkbox_group_id.get('type')}-{checkbox_group_id.get('index')}"
        if isinstance(checkbox_group_id, dict)
        else str(checkbox_group_id)
    )
    return dmc.Menu(
        [
            dmc.MenuTarget(
                dmc.Button(
                    f"Ẩn/hiện cột ({len(checked_fields)}/{total_count})",
                    size="xs",
                    variant="default",
                    leftSection=DashIconify(icon="lucide:columns-3", width=14),
                    className="rh-hover-border-btn",
                )
            ),
            dmc.MenuDropdown(
                dropdown_children,
                p="xs",
                miw=235,
            ),
        ],
        id=f"rh-col-menu-{menu_key}",
        closeOnItemClick=False,
        position="bottom-end",
        shadow="md",
    )


def dff_table_column_picker(
    checkbox_group_id: Any,
    all_ext_cols: list[dict[str, Any]],
    stored_map: dict[str, bool] | None = None,
    *,
    base_cols: list[dict[str, Any]] | None = None,
    quick_action_type: str | None = None,
) -> Any:
    """Wrapper tương thích ngược gọi sang table_column_picker ('Ẩn/hiện cột (k/N)')."""
    return table_column_picker(
        checkbox_group_id,
        base_cols,
        all_ext_cols,
        stored_map,
        quick_action_type=quick_action_type,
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
