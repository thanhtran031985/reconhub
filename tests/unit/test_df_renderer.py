"""Unit tests cho DynamicFormRenderer & dynamic_form_modal (Task 115 Bước 6)."""

from __future__ import annotations

import time

from app.core.context import Ctx, Role
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.renderer import build_form_from_meta
from app.ui.components.dynamic_form_modal import dynamic_form_modal


def _ctx() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles={Role.ADMIN})


def test_render_all_8_data_types_and_extra_slot() -> None:
    fields = [
        FieldMeta(entity_code="E", field_code="F_TXT", label="Text", data_type="TEXT", required=True),
        FieldMeta(entity_code="E", field_code="F_TA", label="Textarea", data_type="TEXTAREA"),
        FieldMeta(entity_code="E", field_code="F_SQL", label="SQL", data_type="CODE_SQL"),
        FieldMeta(entity_code="E", field_code="F_NUM", label="Number", data_type="NUMBER", format_json={"decimals": 2, "thousand_sep": True}),
        FieldMeta(entity_code="E", field_code="F_DATE", label="Date", data_type="DATE", format_json={"date": "DD/MM/YYYY"}),
        FieldMeta(entity_code="E", field_code="F_BOOL", label="Bool", data_type="BOOL"),
        FieldMeta(entity_code="E", field_code="F_LOV", label="LOV", data_type="LOV"),
        FieldMeta(entity_code="E", field_code="F_MLOV", label="MultiLOV", data_type="MULTI_LOV"),
    ]
    layout = {
        "tabs": [
            {
                "code": "T1",
                "label": "Chung",
                "sections": [
                    {
                        "code": "S1",
                        "label": "Chính",
                        "rows": [
                            [{"f": "F_TXT", "span": 6}, {"f": "F_NUM", "span": 6}],
                            [{"f": "F_DATE", "span": 4}, {"f": "F_BOOL", "span": 2}, {"f": "F_LOV", "span": 6}],
                            [{"f": "F_MLOV", "span": 12}],
                            [{"f": "F_TA", "span": 12}],
                            [{"f": "F_SQL", "span": 12}],
                        ],
                    }
                ],
            }
        ]
    }
    comp = build_form_from_meta(
        entity_code="E",
        fields=fields,
        layout_json=layout,
        mode="new",
        record=None,
        ctx=_ctx(),
        lov_options_map={"F_LOV": [{"label": "A", "value": "A"}], "F_MLOV": [{"label": "X", "value": "X"}]},
        extra_slots={"F_SQL": "EXTRA_ACTION_SLOT"},
    )
    txt = str(comp)
    assert "df-input" in txt
    assert "df-wrap" in txt
    assert "df-error" in txt
    assert "EXTRA_ACTION_SLOT" in txt


def test_render_50_fields_under_300ms() -> None:
    fields = [
        FieldMeta(entity_code="PERF", field_code=f"F_{i:02d}", label=f"Field {i}", data_type="TEXT")
        for i in range(50)
    ]
    rows = [[{"f": f"F_{i:02d}", "span": 6}, {"f": f"F_{i+1:02d}", "span": 6}] for i in range(0, 50, 2)]
    layout = {"tabs": [{"code": "T1", "label": "Tab 1", "sections": [{"code": "S1", "label": "S1", "rows": rows}]}]}
    t0 = time.perf_counter()
    build_form_from_meta("PERF", fields, layout, mode="new", record=None, ctx=_ctx())
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < 300, f"Render 50 fields took {elapsed_ms:.1f}ms"


def test_dynamic_form_modal_structure_avoids_body_suffix() -> None:
    modal = dynamic_form_modal("DEMO", title="Biểu mẫu Demo")
    s = str(modal)
    assert "df-modal" in s
    assert "df-save-btn" in s
    assert "df-saved-signal" in s
    assert "-body" not in s
