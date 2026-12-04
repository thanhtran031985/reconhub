"""Unit tests cho Form Designer state thuần Python (Task 115 Bước 7)."""

from __future__ import annotations

from app.dynamic_form.designer_state import (
    add_field,
    add_section,
    add_tab,
    change_span,
    default_layout,
    delete_field,
    move_in_row,
    place_field,
    placed_field_codes,
    remove_tab,
    rename_field_code,
    split_to_new_row,
    unplace_field,
    update_section_props,
    update_tab_props,
)
from app.dynamic_form.models import FieldMeta


def test_place_unplace_span_move_split() -> None:
    layout = default_layout()
    layout = place_field(layout, "F1", span=6)
    layout = place_field(layout, "F2", tab_idx=0, sec_idx=0, row_idx=0, span=6)
    assert placed_field_codes(layout) == ["F1", "F2"]
    assert layout["tabs"][0]["sections"][0]["rows"][0] == [{"f": "F1", "span": 6}, {"f": "F2", "span": 6}]

    # Đổi chỗ trong dòng
    layout = move_in_row(layout, "F1", "right")
    assert layout["tabs"][0]["sections"][0]["rows"][0] == [{"f": "F2", "span": 6}, {"f": "F1", "span": 6}]

    # Đổi span
    layout = change_span(layout, "F1", -2)
    assert layout["tabs"][0]["sections"][0]["rows"][0][1]["span"] == 4

    # Tách xuống dòng riêng
    layout = split_to_new_row(layout, "F1")
    assert len(layout["tabs"][0]["sections"][0]["rows"]) == 2

    # Gỡ khỏi form & xóa dòng rỗng
    layout = unplace_field(layout, "F1")
    assert placed_field_codes(layout) == ["F2"]
    assert len(layout["tabs"][0]["sections"][0]["rows"]) == 1


def test_add_tab_remove_tab_and_rename_delete_field() -> None:
    fields = [
        FieldMeta(entity_code="E", field_code="A", label="A"),
        FieldMeta(entity_code="E", field_code="B", label="B", visible_when={"field": "A", "op": "eq", "value": "1"}),
    ]
    layout = default_layout()
    layout = place_field(layout, "A", span=6)
    layout = place_field(layout, "B", span=6)

    # Thêm tab & section
    layout = add_tab(layout)
    assert len(layout["tabs"]) == 2
    layout = add_section(layout, 1)
    assert len(layout["tabs"][1]["sections"]) == 2

    # Xóa tab 1 OK, không cho xóa nếu chỉ còn 1 tab
    layout = remove_tab(layout, 1)
    assert len(layout["tabs"]) == 1
    layout = remove_tab(layout, 0)
    assert len(layout["tabs"]) == 1

    # Rename field cập nhật cả layout và rule
    fields, layout = rename_field_code(fields, layout, "A", "A_NEW")
    assert fields[1].visible_when == {"field": "A_NEW", "op": "eq", "value": "1"}
    assert "A_NEW" in placed_field_codes(layout)

    # Thêm field mới
    fields, new_code = add_field(fields, "E")
    assert new_code.startswith("FIELD_")

    # Xóa field trong bản nháp -> xóa hẳn khỏi danh sách nháp & canvas
    fields, layout = delete_field(fields, layout, "A_NEW", published_codes={"A_NEW"})
    assert all(f.field_code != "A_NEW" for f in fields)
    assert "A_NEW" not in placed_field_codes(layout)
    fields, layout = delete_field(fields, layout, new_code, published_codes={"A_NEW"})
    assert all(f.field_code != new_code for f in fields)

    # Cập nhật thuộc tính Tab & Section
    layout = update_tab_props(layout, 0, label="Tab mới sửa", visible=False)
    assert layout["tabs"][0]["label"] == "Tab mới sửa"
    assert layout["tabs"][0]["visible"] is False
    layout = update_section_props(layout, 0, 0, label="Nhóm mới", bordered=False, show_title=False)
    assert layout["tabs"][0]["sections"][0]["label"] == "Nhóm mới"
    assert layout["tabs"][0]["sections"][0]["bordered"] is False
    assert layout["tabs"][0]["sections"][0]["show_title"] is False
