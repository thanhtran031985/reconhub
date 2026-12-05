"""Thao tác state thuần Python cho Form Designer (Task 115)."""

from __future__ import annotations

import copy
from typing import Any, Literal

from app.dynamic_form.models import FieldMeta


def default_layout() -> dict[str, Any]:
    """Layout mặc định 1 tab + 1 section rỗng."""
    return {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Thông tin chung",
                "sections": [
                    {"code": "SEC_1", "label": "Thông tin cơ bản", "rows": []},
                ],
            }
        ]
    }


def default_span_for(data_type: str) -> int:
    if data_type in ("TEXTAREA", "CODE_SQL"):
        return 12
    if data_type == "BOOL":
        return 3
    return 6


def _cleanup_empty_rows(layout: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            sec["rows"] = [r for r in (sec.get("rows") or []) if r]
    return out


def placed_field_codes(layout: dict[str, Any]) -> list[str]:
    """Trả danh sách mã field đã đặt trên form theo thứ tự."""
    codes: list[str] = []
    for tab in layout.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f"):
                        codes.append(str(cell["f"]))
    return codes


def unplace_field(layout: dict[str, Any], field_code: str) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                row[:] = [c for c in row if c.get("f") != field_code]
    return _cleanup_empty_rows(out)


def place_field(
    layout: dict[str, Any],
    field_code: str,
    *,
    tab_idx: int = 0,
    sec_idx: int = 0,
    row_idx: int | None = None,
    col_idx: int | None = None,
    span: int = 6,
) -> dict[str, Any]:
    """Đặt (hoặc di chuyển) một field vào vị trí cụ thể trên layout."""
    out = unplace_field(layout, field_code)
    tabs = out.setdefault("tabs", [])
    if not tabs:
        tabs.append({"code": "MAIN", "label": "Thông tin chung", "sections": [{"code": "SEC_1", "label": "Chung", "rows": []}]})
    tab = tabs[min(max(0, tab_idx), len(tabs) - 1)]
    secs = tab.setdefault("sections", [])
    if not secs:
        secs.append({"code": "SEC_1", "label": "Chung", "rows": []})
    sec = secs[min(max(0, sec_idx), len(secs) - 1)]
    rows = sec.setdefault("rows", [])

    cell = {"f": field_code, "span": min(12, max(1, int(span)))}
    if row_idx is None or row_idx < 0 or row_idx >= len(rows):
        rows.append([cell])
    else:
        target_row = rows[row_idx]
        if col_idx is None or col_idx < 0 or col_idx > len(target_row):
            target_row.append(cell)
        else:
            target_row.insert(col_idx, cell)
    return _cleanup_empty_rows(out)


def change_span(layout: dict[str, Any], field_code: str, delta: int) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f") == field_code:
                        cur = int(cell.get("span") or 6)
                        cell["span"] = min(12, max(1, cur + delta))
    return out


def set_span(layout: dict[str, Any], field_code: str, span: int) -> dict[str, Any]:
    """Đặt trực tiếp độ rộng (1..12) cho một field trên layout."""
    out = copy.deepcopy(layout)
    clamped = min(12, max(1, int(span)))
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f") == field_code:
                        cell["span"] = clamped
    return out


def move_in_row(layout: dict[str, Any], field_code: str, direction: Literal["left", "right"]) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for idx, cell in enumerate(row):
                    if cell.get("f") == field_code:
                        swap_idx = idx - 1 if direction == "left" else idx + 1
                        if 0 <= swap_idx < len(row):
                            row[idx], row[swap_idx] = row[swap_idx], row[idx]
                        return out
    return out


def move_to_prev_row(layout: dict[str, Any], field_code: str) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            rows = sec.get("rows") or []
            for r_idx, row in enumerate(rows):
                for c_idx, cell in enumerate(row):
                    if cell.get("f") == field_code and r_idx > 0:
                        rows[r_idx - 1].append(row.pop(c_idx))
                        return _cleanup_empty_rows(out)
    return out


def split_to_new_row(layout: dict[str, Any], field_code: str) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    for tab in out.get("tabs") or []:
        for sec in tab.get("sections") or []:
            rows = sec.get("rows") or []
            for r_idx, row in enumerate(rows):
                for c_idx, cell in enumerate(row):
                    if cell.get("f") == field_code and len(row) > 1:
                        rows.insert(r_idx + 1, [row.pop(c_idx)])
                        return _cleanup_empty_rows(out)
    return out


def add_tab(layout: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    tabs = out.setdefault("tabs", [])
    n = len(tabs) + 1
    existing = {t.get("code") for t in tabs}
    while f"TAB_{n}" in existing:
        n += 1
    tabs.append(
        {
            "code": f"TAB_{n}",
            "label": f"Tab mới {n}",
            "sections": [{"code": f"SEC_{n}_1", "label": "Thông tin chung", "rows": []}],
        }
    )
    return out


def remove_tab(layout: dict[str, Any], tab_idx: int) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if len(tabs) <= 1 or not (0 <= tab_idx < len(tabs)):
        return out
    tabs.pop(tab_idx)
    return out


def add_section(layout: dict[str, Any], tab_idx: int) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if not (0 <= tab_idx < len(tabs)):
        return out
    secs = tabs[tab_idx].setdefault("sections", [])
    n = len(secs) + 1
    existing = {s.get("code") for s in secs}
    while f"SEC_{n}" in existing:
        n += 1
    secs.append({"code": f"SEC_{n}", "label": f"Nhóm {n}", "rows": []})
    return out


def remove_section(layout: dict[str, Any], tab_idx: int, sec_idx: int) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if not (0 <= tab_idx < len(tabs)):
        return out
    secs = tabs[tab_idx].get("sections") or []
    if 0 <= sec_idx < len(secs):
        secs.pop(sec_idx)
    return out


def move_section(layout: dict[str, Any], tab_idx: int, sec_idx: int, delta: int) -> dict[str, Any]:
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if not (0 <= tab_idx < len(tabs)):
        return out
    secs = tabs[tab_idx].get("sections") or []
    target = sec_idx + delta
    if 0 <= sec_idx < len(secs) and 0 <= target < len(secs):
        secs[sec_idx], secs[target] = secs[target], secs[sec_idx]
    return out


def add_field(fields: list[FieldMeta], entity_code: str) -> tuple[list[FieldMeta], str]:
    existing = {f.field_code for f in fields}
    n = len(fields) + 1
    while f"FIELD_{n}" in existing:
        n += 1
    code = f"FIELD_{n}"
    new_fields = copy.deepcopy(fields)
    new_fields.append(
        FieldMeta(
            entity_code=entity_code,
            field_code=code,
            label=f"Trường {n}",
            data_type="TEXT",
            storage="EXT",
            show_in_list=True,
            status="ACTIVE",
        )
    )
    return new_fields, code


def _replace_rule_field(rule: dict[str, Any] | None, old_code: str, new_code: str | None) -> dict[str, Any] | None:
    if not isinstance(rule, dict):
        return rule
    if "field" in rule:
        if rule["field"] == old_code:
            if new_code is None:
                return None
            out = copy.deepcopy(rule)
            out["field"] = new_code
            return out
        return copy.deepcopy(rule)
    for k in ("and", "or"):
        if isinstance(rule.get(k), list):
            items = [_replace_rule_field(sub, old_code, new_code) for sub in rule[k]]
            items = [x for x in items if x is not None]
            return {k: items} if items else None
    return copy.deepcopy(rule)


def rename_field_code(
    fields: list[FieldMeta],
    layout: dict[str, Any],
    old_code: str,
    new_code: str,
) -> tuple[list[FieldMeta], dict[str, Any]]:
    new_fields = copy.deepcopy(fields)
    for f in new_fields:
        if f.field_code == old_code:
            f.field_code = new_code
        f.visible_when = _replace_rule_field(f.visible_when, old_code, new_code)
        f.readonly_when = _replace_rule_field(f.readonly_when, old_code, new_code)

    new_layout = copy.deepcopy(layout)
    for tab in new_layout.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f") == old_code:
                        cell["f"] = new_code
    return new_fields, new_layout


def delete_field(
    fields: list[FieldMeta],
    layout: dict[str, Any],
    field_code: str,
    published_codes: set[str] | None = None,
) -> tuple[list[FieldMeta], dict[str, Any]]:
    """Xóa field khỏi bản nháp (gỡ khỏi canvas, danh sách field nháp và rule tham chiếu)."""
    _ = published_codes  # Bản published cũ giữ snapshot riêng trong FIELDS_JSON
    new_fields = [f for f in copy.deepcopy(fields) if f.field_code != field_code]
    for f in new_fields:
        f.visible_when = _replace_rule_field(f.visible_when, field_code, None)
        f.readonly_when = _replace_rule_field(f.readonly_when, field_code, None)
    return new_fields, unplace_field(layout, field_code)


def update_tab_props(
    layout: dict[str, Any],
    tab_idx: int,
    *,
    label: str | None = None,
    visible: bool | None = None,
) -> dict[str, Any]:
    """Cập nhật tên / trạng thái ẩn-hiện của một Tab."""
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if 0 <= tab_idx < len(tabs):
        if label is not None and label.strip():
            tabs[tab_idx]["label"] = label.strip()
        if visible is not None:
            tabs[tab_idx]["visible"] = bool(visible)
    return out


def update_section_props(
    layout: dict[str, Any],
    tab_idx: int,
    sec_idx: int,
    *,
    label: str | None = None,
    bordered: bool | None = None,
    show_title: bool | None = None,
) -> dict[str, Any]:
    """Cập nhật tên / đường kẻ viền / ẩn-hiện tên của một Section."""
    out = copy.deepcopy(layout)
    tabs = out.get("tabs") or []
    if 0 <= tab_idx < len(tabs):
        secs = tabs[tab_idx].get("sections") or []
        if 0 <= sec_idx < len(secs):
            if label is not None and label.strip():
                secs[sec_idx]["label"] = label.strip()
            if bordered is not None:
                secs[sec_idx]["bordered"] = bool(bordered)
            if show_title is not None:
                secs[sec_idx]["show_title"] = bool(show_title)
    return out
