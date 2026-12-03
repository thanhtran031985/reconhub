"""Unit tests cho Dynamic Form Rules Engine (Task 115 Bước 3)."""

from __future__ import annotations

import json
from pathlib import Path

from app.dynamic_form.models import FieldMeta
from app.dynamic_form.rules import detect_rule_cycles, eval_rule, evaluate_visibility_map

CASES_PATH = Path(__file__).resolve().parents[1] / "dynamic_form" / "rules_cases.json"


def test_rules_cases_python() -> None:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    for c in cases:
        assert eval_rule(c["rule"], c["values"]) is c["expected"], c["name"]


def test_recursive_hidden_propagation() -> None:
    fields = [
        FieldMeta(entity_code="E", field_code="A", label="A"),
        FieldMeta(
            entity_code="E",
            field_code="B",
            label="B",
            visible_when={"field": "A", "op": "eq", "value": "1"},
        ),
        FieldMeta(
            entity_code="E",
            field_code="C",
            label="C",
            visible_when={"field": "B", "op": "eq", "value": "2"},
        ),
    ]
    # A=0 => B ẩn => C cũng phải ẩn dù values["B"] == "2"
    vis = evaluate_visibility_map(fields, {"A": "0", "B": "2"})
    assert vis == {"A": True, "B": False, "C": False}


def test_detect_rule_cycles() -> None:
    fields = [
        FieldMeta(
            entity_code="E",
            field_code="A",
            label="A",
            visible_when={"field": "B", "op": "eq", "value": "1"},
        ),
        FieldMeta(
            entity_code="E",
            field_code="B",
            label="B",
            visible_when={"field": "A", "op": "eq", "value": "1"},
        ),
    ]
    cycles = detect_rule_cycles(fields)
    assert "A" in cycles or "B" in cycles


def test_js_rules_asset_contains_core_operators() -> None:
    js_path = Path(__file__).resolve().parents[2] / "app" / "ui" / "assets" / "dynamic_form_rules.js"
    js_text = js_path.read_text(encoding="utf-8")
    for token in ("eq", "neq", "in", "empty", "not_empty", "applyRules", "evaluateVisibilityMap"):
        assert token in js_text
