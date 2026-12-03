"""Unit tests cho Coercion, Field Validation & Config Validator (Task 115 Bước 4)."""

from __future__ import annotations

import pytest

from app.dynamic_form.coercion import CoercionError, coerce_value
from app.dynamic_form.models import EntityMeta, FieldMeta
from app.dynamic_form.validation import validate_config, validate_field_value


def test_coercion_numbers_vn_and_us_and_errors() -> None:
    assert coerce_value("NUMBER", "1.234,5") == 1234.5
    assert coerce_value("NUMBER", "1234.5") == 1234.5
    assert coerce_value("NUMBER", "-42") == -42.0
    assert coerce_value("NUMBER", "") is None
    with pytest.raises(CoercionError):
        coerce_value("NUMBER", "abc")


def test_coercion_date_bool_multi_lov() -> None:
    assert coerce_value("DATE", "03/12/2026") == "2026-12-03"
    assert coerce_value("DATE", "2026-12-03") == "2026-12-03"
    with pytest.raises(CoercionError):
        coerce_value("DATE", "99/99/2026")

    assert coerce_value("BOOL", True) is True
    assert coerce_value("BOOL", "true") is True
    assert coerce_value("BOOL", "0") is False

    assert coerce_value("MULTI_LOV", ["A", "B"]) == ["A", "B"]
    assert coerce_value("MULTI_LOV", "A, B") == ["A", "B"]
    assert coerce_value("MULTI_LOV", None) == []


def test_field_validation_constraints() -> None:
    f_req = FieldMeta(entity_code="E", field_code="NAME", label="Tên", data_type="TEXT", required=True)
    assert validate_field_value(f_req, "") is not None
    assert validate_field_value(f_req, "OK") is None

    f_regex = FieldMeta(
        entity_code="E",
        field_code="CODE",
        label="Mã",
        data_type="TEXT",
        validation_json={"max_len": 10, "regex": r"^[A-Z0-9_]+$"},
    )
    assert validate_field_value(f_regex, "bad-code") is not None
    assert validate_field_value(f_regex, "TOO_LONG_12345") is not None
    assert validate_field_value(f_regex, "VALID_01") is None

    f_num = FieldMeta(
        entity_code="E",
        field_code="QTY",
        label="Số lượng",
        data_type="NUMBER",
        validation_json={"min": 1, "max": 100},
    )
    assert validate_field_value(f_num, 0) is not None
    assert validate_field_value(f_num, 101) is not None
    assert validate_field_value(f_num, 50) is None

    f_lov = FieldMeta(entity_code="E", field_code="ENV", label="Môi trường", data_type="LOV", lov_code="LOV_ENV")
    assert validate_field_value(f_lov, "INVALID", lov_values={"DEV", "UAT"}) is not None
    assert validate_field_value(f_lov, "UAT", lov_values={"DEV", "UAT"}) is None


def test_config_validator_errors_and_warnings() -> None:
    ent = EntityMeta(entity_code="E", entity_name="Test", table_name="T", pk_column="ID")
    fields = [
        FieldMeta(entity_code="E", field_code="F1", label="F1", data_type="TEXT", storage="CORE", column_name="NOPE", required=True),
        FieldMeta(entity_code="E", field_code="F2", label="F2", data_type="NUMBER", validation_json={"min": 10, "max": 5}),
        FieldMeta(entity_code="E", field_code="F3", label="F3", data_type="LOV"),  # thiếu lov_code
        FieldMeta(entity_code="E", field_code="F4", label="F4", data_type="TEXT"),  # chưa đặt lên layout -> warning
    ]
    layout = {
        "tabs": [
            {
                "code": "T1",
                "label": "Tab 1",
                "sections": [
                    {
                        "code": "S1",
                        "label": "Sec 1",
                        "rows": [
                            [{"f": "F1", "span": 8}, {"f": "F2", "span": 6}],  # > 12
                            [{"f": "F3", "span": 6}],
                        ],
                    }
                ],
            }
        ]
    }
    res = validate_config(ent, fields, layout, table_columns={"ID", "CODE"}, active_lov_codes={"LOV_1"})
    codes = {e["code"] for e in res["errors"]}
    assert "SPAN_OVERFLOW" in codes
    assert "CORE_COLUMN_MISSING" in codes
    assert "MIN_GT_MAX" in codes
    assert "LOV_REQUIRED" in codes
    assert any(w["code"] == "UNPLACED_ACTIVE_FIELD" and w["field_code"] == "F4" for w in res["warnings"])
