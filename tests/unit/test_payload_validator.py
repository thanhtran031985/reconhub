"""Unit tests cho động cơ Validate Payload động (Task 1015 Bước 2)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Connection, create_engine, event, text
from sqlalchemy.engine import Engine

from app.db.metadata import metadata, recon_lookup_code, recon_lookup_type
from app.engine.payload_validator import (
    eval_condition,
    safe_eval_decimal_expr,
    validate_payload,
)
from app.schemas.inbound_api import (
    ConditionalRule,
    CrossFieldRule,
    FieldDataType,
    FieldValidationRule,
    LookupRule,
    PayloadValidationConfig,
    ReferentialCheckRule,
)


def _make_sqlite_engine() -> Engine:
    eng = create_engine("sqlite:///:memory:", future=True)
    metadata.create_all(eng, tables=[recon_lookup_type, recon_lookup_code])
    return eng


def _seed_lookup_codes(conn: Connection) -> None:
    conn.execute(
        recon_lookup_type.insert(),
        [
            {"LOOKUP_TYPE": "CURRENCY", "TYPE_NAME": "Tiền tệ", "IS_SYSTEM": "N", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "ORDER_STATUS", "TYPE_NAME": "Trạng thái đơn", "IS_SYSTEM": "N", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "CANCEL_REASON", "TYPE_NAME": "Lý do hủy", "IS_SYSTEM": "N", "IS_ACTIVE": "Y"},
        ],
    )
    conn.execute(
        recon_lookup_code.insert(),
        [
            {"LOOKUP_TYPE": "CURRENCY", "LOOKUP_CODE": "VND", "MEANING": "Việt Nam Đồng", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "CURRENCY", "LOOKUP_CODE": "USD", "MEANING": "Đô la Mỹ", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "CURRENCY", "LOOKUP_CODE": "OLD_CUR", "MEANING": "Ngừng dùng", "IS_ACTIVE": "N"},
            {"LOOKUP_TYPE": "ORDER_STATUS", "LOOKUP_CODE": "NEW", "MEANING": "Mới tạo", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "ORDER_STATUS", "LOOKUP_CODE": "CANCELLED", "MEANING": "Đã hủy", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "CANCEL_REASON", "LOOKUP_CODE": "CUSTOMER_REQ", "MEANING": "Khách yêu cầu", "IS_ACTIVE": "Y"},
            {"LOOKUP_TYPE": "CANCEL_REASON", "LOOKUP_CODE": "DEPRECATED", "MEANING": "Cũ", "IS_ACTIVE": "N"},
        ],
    )


def _create_order_dataset_table(conn: Connection, *, with_soft_delete: bool = True) -> None:
    cols = [
        '"__ID" INTEGER PRIMARY KEY AUTOINCREMENT',
        '"__BATCH_ID" INTEGER NOT NULL',
        '"__ROW_NO" INTEGER NOT NULL',
        '"__INGESTED_AT" TIMESTAMP NOT NULL',
        '"__UPDATED_AT" TIMESTAMP',
        '"ORDER_NO" VARCHAR(60) NOT NULL',
        '"CUSTOMER_CODE" VARCHAR(60)',
    ]
    if with_soft_delete:
        cols.extend(
            [
                '"__IS_DELETED" VARCHAR(1) DEFAULT \'N\'',
                '"__DELETED_AT" TIMESTAMP',
                '"__EVENT_VERSION" INTEGER',
            ]
        )
    conn.execute(text(f'CREATE TABLE "RECON_DS_O2C_ORDER" ({", ".join(cols)})'))


# ---------------------------------------------------------------------------
# 1. Field-level validation tests
# ---------------------------------------------------------------------------


class TestFieldValidation:
    def test_required_rejects_none_empty_whitespace_and_empty_list(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(field="code", required=True),
                FieldValidationRule(field="note", required=True),
                FieldValidationRule(field="items", required=True),
                FieldValidationRule(field="qty", required=True, data_type=FieldDataType.INTEGER),
                FieldValidationRule(field="active", required=True, data_type=FieldDataType.BOOLEAN),
            ]
        )
        # 0 and False are valid non-empty values for required fields
        errors = validate_payload(
            {"code": None, "note": "   ", "items": [], "qty": 0, "active": False},
            cfg,
        )
        assert {(e.field, e.rule_code, e.path) for e in errors} == {
            ("code", "REQUIRED", "$.code"),
            ("note", "REQUIRED", "$.note"),
            ("items", "REQUIRED", "$.items"),
        }

    def test_data_types_string_decimal_integer_date_datetime_boolean(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(field="s", data_type=FieldDataType.STRING),
                FieldValidationRule(field="n", data_type=FieldDataType.NUMBER),
                FieldValidationRule(field="d", data_type=FieldDataType.DECIMAL),
                FieldValidationRule(field="i", data_type=FieldDataType.INTEGER),
                FieldValidationRule(field="dt", data_type=FieldDataType.DATE),
                FieldValidationRule(field="ts", data_type=FieldDataType.DATETIME),
                FieldValidationRule(field="b", data_type=FieldDataType.BOOLEAN),
            ]
        )

        # Valid payload
        valid = {
            "s": "hello",
            "n": "123.45",
            "d": Decimal("99.99"),
            "i": 42,
            "dt": "2026-05-15",
            "ts": "2026-05-15T10:30:00Z",
            "b": "Y",
        }
        assert validate_payload(valid, cfg) == []

        # Valid boolean variants
        for bval in (True, False, "true", "FALSE", "Y", "n", "0", "1"):
            assert validate_payload({"b": bval}, PayloadValidationConfig(fields=[cfg.fields[-1]])) == []

        # Invalid payload: bool rejected as number/decimal/integer, fractional rejected as integer, bad date/datetime/bool
        invalid = {
            "s": 12345,
            "n": True,
            "d": "NaN",
            "i": "12.5",
            "dt": "2026-02-30",
            "ts": "2026-05-15",  # missing time component
            "b": "maybe",
        }
        errors = validate_payload(invalid, cfg)
        assert len(errors) == 7
        assert {e.field for e in errors} == {"s", "n", "d", "i", "dt", "ts", "b"}
        assert all(e.rule_code == "INVALID_TYPE" for e in errors)

        # Also reject Infinity and bool for INTEGER
        inf_errs = validate_payload(
            {"d": "Infinity", "i": False},
            PayloadValidationConfig(
                fields=[
                    FieldValidationRule(field="d", data_type=FieldDataType.DECIMAL),
                    FieldValidationRule(field="i", data_type=FieldDataType.INTEGER),
                ]
            ),
        )
        assert {e.field for e in inf_errs} == {"d", "i"}

    def test_min_max_length_regex_enum_and_date_format(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(
                    field="amount",
                    data_type=FieldDataType.DECIMAL,
                    min_value=Decimal("10.00"),
                    max_value=Decimal("100.00"),
                ),
                FieldValidationRule(
                    field="code",
                    data_type=FieldDataType.STRING,
                    min_length=4,
                    max_length=8,
                    regex=r"^[A-Z]{2}-\d+$",
                ),
                FieldValidationRule(field="channel", enum=["WEB", "POS", "ERP"]),
                FieldValidationRule(field="bill_date", data_type=FieldDataType.DATE, date_format="%d/%m/%Y"),
            ]
        )

        assert (
            validate_payload(
                {"amount": "50.25", "code": "SO-100", "channel": "ERP", "bill_date": "25/12/2026"},
                cfg,
            )
            == []
        )

        # Below min, too short + regex fail, invalid enum, wrong date format
        errs_low = validate_payload(
            {"amount": "9.99", "code": "a1", "channel": "FAX", "bill_date": "2026-12-25"},
            cfg,
        )
        codes = {(e.field, e.rule_code) for e in errs_low}
        assert ("amount", "MIN_VALUE") in codes
        assert ("code", "MIN_LENGTH") in codes
        assert ("code", "REGEX_MISMATCH") in codes
        assert ("channel", "ENUM_MISMATCH") in codes
        assert ("bill_date", "INVALID_DATE_FORMAT") in codes

        # Above max, too long
        errs_high = validate_payload(
            {"amount": "100.01", "code": "SO-123456789"},
            cfg,
        )
        high_codes = {(e.field, e.rule_code) for e in errs_high}
        assert ("amount", "MAX_VALUE") in high_codes
        assert ("code", "MAX_LENGTH") in high_codes

    def test_nested_records_path_for_single_and_batch_payloads(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(field="order_no", required=True),
                FieldValidationRule(
                    field="qty",
                    records_path="$.lines[*]",
                    required=True,
                    data_type=FieldDataType.INTEGER,
                    min_value=Decimal("1"),
                ),
            ]
        )

        # Single root object
        single_errs = validate_payload(
            {
                "order_no": "ORD-001",
                "lines": [
                    {"sku": "A", "qty": 2},
                    {"sku": "B", "qty": 0},
                ],
            },
            cfg,
        )
        assert len(single_errs) == 1
        assert single_errs[0].path == "$.lines[1].qty"
        assert single_errs[0].row_index == 0
        assert single_errs[0].field == "qty"
        assert single_errs[0].rule_code == "MIN_VALUE"

        # Batch payload (list of root objects)
        batch_errs = validate_payload(
            [
                {"order_no": "ORD-001", "lines": [{"qty": 3}]},
                {"order_no": "ORD-002", "lines": [{"qty": -5}]},
            ],
            cfg,
        )
        assert len(batch_errs) == 1
        assert batch_errs[0].path == "$[1].lines[0].qty"
        assert batch_errs[0].row_index == 1
        assert batch_errs[0].field == "qty"

    def test_regex_pathological_length_guard(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[FieldValidationRule(field="desc", regex=r"^[a-z]+$")]
        )
        errs = validate_payload({"desc": "a" * 10_001}, cfg)
        assert len(errs) == 1
        assert errs[0].rule_code == "REGEX_MISMATCH"

    def test_none_and_dict_config_and_wrapped_records_path(self) -> None:
        assert validate_payload({"a": 1}, None) == []

        raw_cfg = {
            "records_path": "$.orders",
            "fields": [
                {"field": "order_no", "required": True},
                {"field": "qty", "records_path": "$.lines[*]", "data_type": "INTEGER", "min_value": "1"},
            ],
        }
        errs = validate_payload(
            {"orders": [{"order_no": "O1", "lines": [{"qty": 0}]}]},
            raw_cfg,
        )
        assert len(errs) == 1
        assert errs[0].path == "$.orders[0].lines[0].qty"
        assert errs[0].row_index == 0
        assert errs[0].rule_code == "MIN_VALUE"


# ---------------------------------------------------------------------------
# 2. Lookup validation (batched SQLite RECON_LOOKUP_CODE)
# ---------------------------------------------------------------------------


class TestLookupValidation:
    def test_in_lookup_real_sqlite_batched_single_query_and_rejects_inactive(self) -> None:
        eng = _make_sqlite_engine()
        with eng.begin() as conn:
            _seed_lookup_codes(conn)

        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(field="currency", lookup=LookupRule(lookup_type="CURRENCY")),
                FieldValidationRule(field="status", lookup=LookupRule(lookup_type="ORDER_STATUS")),
            ],
            conditional=[
                ConditionalRule(
                    name="cancel_reason_lookup",
                    when={"field": "status", "op": "eq", "value": "CANCELLED"},
                    then_required=["cancel_reason"],
                    then_rules=[
                        FieldValidationRule(
                            field="cancel_reason",
                            lookup=LookupRule(lookup_type="CANCEL_REASON"),
                        )
                    ],
                )
            ],
        )

        payload = [
            {"currency": "VND", "status": "NEW"},
            {"currency": "OLD_CUR", "status": "CANCELLED", "cancel_reason": "DEPRECATED"},
            {"currency": "EUR", "status": "CANCELLED", "cancel_reason": "CUSTOMER_REQ"},
            {"currency": "USD", "status": "NEW"},
        ]

        executed_sqls: list[str] = []

        def _before_cursor_execute(
            conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
        ) -> None:
            executed_sqls.append(statement)

        event.listen(eng, "before_cursor_execute", _before_cursor_execute)
        try:
            with eng.connect() as conn:
                errors = validate_payload(payload, cfg, conn=conn)
        finally:
            event.remove(eng, "before_cursor_execute", _before_cursor_execute)

        # Must load ALL lookup types (fields + conditional.then_rules) in ONE batched query
        lookup_queries = [s for s in executed_sqls if "RECON_LOOKUP_CODE" in s]
        assert len(lookup_queries) == 1

        # Verify rejected inactive & unknown lookup codes
        err_keys = {(e.row_index, e.field, e.rule_code) for e in errors}
        assert err_keys == {
            (1, "currency", "INVALID_LOOKUP"),  # OLD_CUR is inactive
            (1, "cancel_reason", "INVALID_LOOKUP"),  # DEPRECATED is inactive
            (2, "currency", "INVALID_LOOKUP"),  # EUR does not exist
        }

    def test_lookup_provider_pure_unit_mode(self) -> None:
        calls: list[set[str]] = []

        def provider(types: set[str]) -> dict[str, set[str]]:
            calls.append(set(types))
            return {"CURRENCY": {"VND", "USD"}}

        cfg = PayloadValidationConfig(
            fields=[FieldValidationRule(field="currency", lookup=LookupRule(lookup_type="currency"))]
        )
        assert validate_payload({"currency": "VND"}, cfg, lookup_provider=provider) == []
        errs = validate_payload({"currency": "JPY"}, cfg, lookup_provider=provider)
        assert len(errs) == 1
        assert errs[0].rule_code == "INVALID_LOOKUP"
        assert calls == [{"CURRENCY"}, {"CURRENCY"}]


# ---------------------------------------------------------------------------
# 3. Conditional rules (when -> then_required & then_rules)
# ---------------------------------------------------------------------------


class TestConditionalRules:
    def test_when_and_or_ops_then_required_and_then_rules(self) -> None:
        cfg = PayloadValidationConfig(
            conditional=[
                ConditionalRule(
                    name="export_tax_rule",
                    when={
                        "and": [
                            {"field": "order_type", "op": "in", "value": ["EXPORT", "INTERCO"]},
                            {
                                "or": [
                                    {"field": "currency", "op": "neq", "value": "VND"},
                                    {"field": "total_amount", "op": "gt", "value": 1000},
                                ]
                            },
                            {"field": "exempt_flag", "op": "empty"},
                        ]
                    },
                    then_required=["customs_no"],
                    then_rules=[
                        FieldValidationRule(
                            field="customs_no",
                            regex=r"^CUS-\d{4}$",
                        ),
                        FieldValidationRule(
                            field="exchange_rate",
                            required=True,
                            data_type=FieldDataType.DECIMAL,
                            min_value=Decimal("1"),
                        ),
                    ],
                )
            ]
        )

        # Condition NOT matched (domestic VND low amount) -> no error
        assert (
            validate_payload(
                {"order_type": "DOMESTIC", "currency": "VND", "total_amount": 500},
                cfg,
            )
            == []
        )

        # Condition NOT matched (exempt_flag is not_empty) -> no error
        assert (
            validate_payload(
                {"order_type": "EXPORT", "currency": "USD", "total_amount": 2000, "exempt_flag": "Y"},
                cfg,
            )
            == []
        )

        # Condition matched -> missing customs_no and exchange_rate
        errs = validate_payload(
            {"order_type": "EXPORT", "currency": "USD", "total_amount": 200},
            cfg,
        )
        assert {(e.field, e.rule_code) for e in errs} == {
            ("customs_no", "CONDITIONAL_REQUIRED"),
            ("exchange_rate", "REQUIRED"),
        }

        # Condition matched -> bad regex and min_value
        errs2 = validate_payload(
            {
                "order_type": "INTERCO",
                "currency": "VND",
                "total_amount": 1500,
                "customs_no": "BAD",
                "exchange_rate": "0.5",
            },
            cfg,
        )
        assert {(e.field, e.rule_code) for e in errs2} == {
            ("customs_no", "REGEX_MISMATCH"),
            ("exchange_rate", "MIN_VALUE"),
        }

    def test_eval_condition_fail_closed_on_invalid_op_or_deep_nesting(self) -> None:
        assert eval_condition({"field": "x", "op": "not_empty"}, {"x": "ok"}) is True
        assert eval_condition({"field": "x", "op": "not_empty"}, {"x": "  "}) is False
        assert eval_condition({"field": "x", "op": "gte", "value": 10}, {"x": "10.0"}) is True
        assert eval_condition({"field": "x", "op": "lte", "value": 10}, {"x": 11}) is False
        # Invalid op fails closed (False)
        assert eval_condition({"field": "x", "op": "eval_magic", "value": 1}, {"x": 1}) is False

        # Nesting > 10 levels fails closed (False)
        deep: dict[str, Any] = {"field": "x", "op": "eq", "value": "ok"}
        for _ in range(12):
            deep = {"and": [deep]}
        assert eval_condition(deep, {"x": "ok"}) is False


# ---------------------------------------------------------------------------
# 4. Cross-field & Decimal Aggregate rules
# ---------------------------------------------------------------------------


class TestCrossFieldAndAggregate:
    def test_date_and_numeric_cross_field_rules(self) -> None:
        cfg = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(name="due_after_order", left="due_date", op="gte", right="order_date"),
                CrossFieldRule(name="discount_cap", left="discount", op="lte", right="subtotal"),
            ]
        )
        assert (
            validate_payload(
                {"order_date": "2026-05-01", "due_date": "2026-05-10", "subtotal": "100.00", "discount": "25.00"},
                cfg,
            )
            == []
        )
        errs = validate_payload(
            {"order_date": "2026-05-10", "due_date": "2026-05-01", "subtotal": "100.00", "discount": "120.00"},
            cfg,
        )
        assert {(e.field, e.rule_code) for e in errs} == {
            ("due_date", "CROSS_FIELD"),
            ("discount", "CROSS_FIELD"),
        }

    def test_decimal_sum_exact_0_1_plus_0_2_equals_0_3_and_tolerance(self) -> None:
        cfg = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(
                    name="order_total_matches_lines",
                    left="total_amount",
                    op="eq",
                    right="sum(lines.qty * lines.unit_price)",
                )
            ]
        )
        # Classic float trap: 0.1 + 0.2 == 0.30000000000000004 in IEEE 754 float,
        # must pass with exact Decimal math and zero tolerance!
        exact_payload = {
            "total_amount": 0.3,
            "lines": [
                {"qty": 1, "unit_price": 0.1},
                {"qty": 1, "unit_price": 0.2},
            ],
        }
        assert validate_payload(exact_payload, cfg) == []

        # Mismatch fails without tolerance
        mismatch_payload = {
            "total_amount": "0.31",
            "lines": [
                {"qty": 1, "unit_price": "0.10"},
                {"qty": 1, "unit_price": "0.20"},
            ],
        }
        errs = validate_payload(mismatch_payload, cfg)
        assert len(errs) == 1
        assert errs[0].rule_code == "CROSS_FIELD"
        assert errs[0].path == "$.total_amount"

        # Passes with tolerance=0.01
        cfg_tol = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(
                    name="order_total_with_tol",
                    left="total_amount",
                    op="eq",
                    right="sum(lines.qty * lines.unit_price)",
                    tolerance=Decimal("0.01"),
                )
            ]
        )
        assert validate_payload(mismatch_payload, cfg_tol) == []

        # Exceeds tolerance -> fails
        too_far = {
            "total_amount": "0.32",
            "lines": [
                {"qty": 1, "unit_price": "0.10"},
                {"qty": 1, "unit_price": "0.20"},
            ],
        }
        assert len(validate_payload(too_far, cfg_tol)) == 1

    def test_sum_variants_and_empty_child_list(self) -> None:
        variants = [
            "sum(lines.amount)",
            "sum($.lines[*].qty * unit_price)",
            "sum(lines: qty * unit_price)",
        ]
        payload = {
            "total": "35.50",
            "lines": [
                {"qty": 2, "unit_price": "10.25", "amount": "20.50"},
                {"qty": 3, "unit_price": "5.00", "amount": "15.00"},
            ],
        }
        for expr in variants:
            cfg = PayloadValidationConfig(
                cross_field=[CrossFieldRule(name="chk", left="total", op="eq", right=expr)]
            )
            assert validate_payload(payload, cfg) == [], f"Failed for {expr}"

        # Missing or empty lines -> sum = 0
        cfg_empty = PayloadValidationConfig(
            cross_field=[CrossFieldRule(name="chk", left="total", op="eq", right="sum(lines.qty * lines.unit_price)")]
        )
        assert validate_payload({"total": 0, "lines": []}, cfg_empty) == []
        assert validate_payload({"total": 0}, cfg_empty) == []

    def test_skip_if_null_behavior(self) -> None:
        cfg_skip = PayloadValidationConfig(
            cross_field=[CrossFieldRule(name="r1", left="due_date", op="gte", right="order_date", skip_if_null=True)]
        )
        assert validate_payload({"order_date": "2026-05-01", "due_date": None}, cfg_skip) == []

        cfg_no_skip = PayloadValidationConfig(
            cross_field=[CrossFieldRule(name="r1", left="due_date", op="gte", right="order_date", skip_if_null=False)]
        )
        errs = validate_payload({"order_date": "2026-05-01", "due_date": None}, cfg_no_skip)
        assert len(errs) == 1
        assert errs[0].rule_code == "CROSS_FIELD"

    def test_arithmetic_expression_dotted_paths_and_safe_eval_decimal_expr(self) -> None:
        assert safe_eval_decimal_expr("-a + +b * 2", {"a": "1.5", "b": "2.25"}) == Decimal("3.00")
        assert safe_eval_decimal_expr("0.1 + 0.2", {}) == Decimal("0.3")

        cfg = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(name="net_calc", left="net_amount", op="eq", right="subtotal - discount"),
                CrossFieldRule(name="nested_dates", left="header.due_date", op="gte", right="header.order_date"),
                CrossFieldRule(
                    name="neq_tol",
                    left="paid_amount",
                    op="neq",
                    right="0",
                    tolerance=Decimal("0.01"),
                    compare_as="DECIMAL",
                ),
            ]
        )
        assert (
            validate_payload(
                {
                    "subtotal": "100.00",
                    "discount": "12.50",
                    "net_amount": "87.50",
                    "paid_amount": "0.05",
                    "header": {"order_date": "2026-06-01", "due_date": "2026-06-15"},
                },
                cfg,
            )
            == []
        )
        errs = validate_payload(
            {
                "subtotal": "100.00",
                "discount": "12.50",
                "net_amount": "80.00",
                "paid_amount": "0.005",  # within 0.01 of 0 -> fails neq with tolerance
                "header": {"order_date": "2026-06-15", "due_date": "2026-06-01"},
            },
            cfg,
        )
        assert len(errs) == 3
        assert {e.field for e in errs} == {"net_amount", "paid_amount", "header.due_date"}


# ---------------------------------------------------------------------------
# 5. Referential check (exists_in on real SQLite RECON_DS_O2C_ORDER)
# ---------------------------------------------------------------------------


class TestReferentialCheck:
    def test_exists_in_with_soft_delete_and_batched_queries(self) -> None:
        eng = _make_sqlite_engine()
        now = datetime.now(UTC).replace(tzinfo=None)
        with eng.begin() as conn:
            _create_order_dataset_table(conn, with_soft_delete=True)
            conn.execute(
                text(
                    'INSERT INTO "RECON_DS_O2C_ORDER" '
                    '("__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "ORDER_NO", "CUSTOMER_CODE", "__IS_DELETED") '
                    "VALUES (:b, :r, :ts, :ono, :cust, :del)"
                ),
                [
                    {"b": 1, "r": 1, "ts": now, "ono": "ORD-100", "cust": "C1", "del": "N"},
                    {"b": 1, "r": 2, "ts": now, "ono": "ORD-101", "cust": "C2", "del": None},
                    {"b": 1, "r": 3, "ts": now, "ono": "ORD-DEL", "cust": "C3", "del": "Y"},
                ],
            )

        cfg = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(
                    field="order_no",
                    dataset_code="O2C_ORDER",
                    key_col="ORDER_NO",
                    exclude_deleted=True,
                )
            ]
        )
        payload = [
            {"invoice_no": "INV-1", "order_no": "ORD-100"},
            {"invoice_no": "INV-2", "order_no": "ORD-101"},
            {"invoice_no": "INV-3", "order_no": "ORD-DEL"},  # soft-deleted -> must reject
            {"invoice_no": "INV-4", "order_no": "ORD-999"},  # missing -> must reject
        ]

        executed_sqls: list[str] = []

        def _before_cursor_execute(
            conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
        ) -> None:
            executed_sqls.append(statement)

        event.listen(eng, "before_cursor_execute", _before_cursor_execute)
        try:
            with eng.connect() as conn:
                errs = validate_payload(payload, cfg, conn=conn)
        finally:
            event.remove(eng, "before_cursor_execute", _before_cursor_execute)

        # Must be ONE batched SELECT against RECON_DS_O2C_ORDER (0 N+1)
        ds_selects = [s for s in executed_sqls if "RECON_DS_O2C_ORDER" in s and s.strip().upper().startswith("SELECT")]
        assert len(ds_selects) == 1

        assert {(e.row_index, e.field, e.rule_code) for e in errs} == {
            (2, "order_no", "REFERENTIAL_NOT_FOUND"),
            (3, "order_no", "REFERENTIAL_NOT_FOUND"),
        }

        # With exclude_deleted=False, ORD-DEL is accepted
        cfg_incl = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(
                    field="order_no",
                    dataset_code="O2C_ORDER",
                    key_col="ORDER_NO",
                    exclude_deleted=False,
                )
            ]
        )
        with eng.connect() as conn:
            errs_incl = validate_payload(payload, cfg_incl, conn=conn)
        assert {(e.row_index, e.field) for e in errs_incl} == {(3, "order_no")}

    def test_exists_in_legacy_table_without_is_deleted_column_and_chunking(self) -> None:
        eng = _make_sqlite_engine()
        now = datetime.now(UTC).replace(tzinfo=None)
        with eng.begin() as conn:
            _create_order_dataset_table(conn, with_soft_delete=False)
            conn.execute(
                text(
                    'INSERT INTO "RECON_DS_O2C_ORDER" '
                    '("__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "ORDER_NO", "CUSTOMER_CODE") '
                    "VALUES (:b, :r, :ts, :ono, :cust)"
                ),
                [{"b": 1, "r": i + 1, "ts": now, "ono": f"ORD-{i:04d}", "cust": "C"} for i in range(600)],
            )

        cfg = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(
                    field="order_no",
                    dataset_code="O2C_ORDER",
                    key_col="ORDER_NO",
                    exclude_deleted=True,  # must gracefully work even without __IS_DELETED column
                )
            ]
        )
        # 550 distinct keys -> should chunk into 2 SELECT queries (500 + 50), NOT 550!
        payload = [{"order_no": f"ORD-{i:04d}"} for i in range(549)] + [{"order_no": "ORD-MISSING"}]

        executed_sqls: list[str] = []

        def _before_cursor_execute(
            conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
        ) -> None:
            executed_sqls.append(statement)

        event.listen(eng, "before_cursor_execute", _before_cursor_execute)
        try:
            with eng.connect() as conn:
                errs = validate_payload(payload, cfg, conn=conn)
        finally:
            event.remove(eng, "before_cursor_execute", _before_cursor_execute)

        ds_selects = [s for s in executed_sqls if "RECON_DS_O2C_ORDER" in s and s.strip().upper().startswith("SELECT")]
        assert len(ds_selects) == 2
        assert len(errs) == 1
        assert errs[0].row_index == 549
        assert errs[0].rule_code == "REFERENTIAL_NOT_FOUND"

    def test_exists_in_respects_when_condition_and_provider(self) -> None:
        checked: list[tuple[str, str, set[str], bool]] = []

        def ref_provider(table: str, col: str, keys: set[str], exclude_deleted: bool) -> set[str]:
            checked.append((table, col, set(keys), exclude_deleted))
            return {"ORD-001"}

        cfg = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(
                    field="order_no",
                    dataset_code="O2C_ORDER",
                    key_col="ORDER_NO",
                    when={"field": "action", "op": "neq", "value": "DELETE"},
                )
            ]
        )
        payload = [
            {"action": "INSERT", "order_no": "ORD-001"},
            {"action": "DELETE", "order_no": "ORD-GONE"},  # skipped by `when`
        ]
        assert validate_payload(payload, cfg, referential_provider=ref_provider) == []
        assert checked == [("RECON_DS_O2C_ORDER", "ORDER_NO", {"ORD-001"}, True)]

    def test_exists_in_missing_table_and_missing_db_fail_closed(self) -> None:
        cfg = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(field="order_no", dataset_code="O2C_ORDER", key_col="ORDER_NO")
            ]
        )
        # No conn and no provider -> fail-closed
        errs_no_db = validate_payload({"order_no": "ORD-001"}, cfg)
        assert len(errs_no_db) == 1
        assert errs_no_db[0].rule_code == "REFERENTIAL_UNAVAILABLE"

        # Table does not exist in DB -> fail-closed REFERENTIAL_NOT_FOUND
        eng = _make_sqlite_engine()
        with eng.connect() as conn:
            errs_no_tbl = validate_payload({"order_no": "ORD-001"}, cfg, conn=conn)
        assert len(errs_no_tbl) == 1
        assert errs_no_tbl[0].rule_code == "REFERENTIAL_NOT_FOUND"

    def test_exists_in_typed_numeric_date_and_datetime_skips_unparseable_binds(self) -> None:
        eng = _make_sqlite_engine()
        now = datetime.now(UTC).replace(tzinfo=None)
        with eng.begin() as conn:
            conn.execute(
                text(
                    'CREATE TABLE "RECON_DS_TYPED_REF" ('
                    '"__ID" INTEGER PRIMARY KEY AUTOINCREMENT, '
                    '"__BATCH_ID" INTEGER NOT NULL, '
                    '"__ROW_NO" INTEGER NOT NULL, '
                    '"__INGESTED_AT" TIMESTAMP NOT NULL, '
                    '"__IS_DELETED" VARCHAR(1) DEFAULT \'N\', '
                    '"NUM_ID" NUMERIC(28, 6) NOT NULL, '
                    '"REF_DATE" DATE NOT NULL, '
                    '"REF_TS" TIMESTAMP NOT NULL'
                    ")"
                )
            )
            conn.execute(
                text(
                    'INSERT INTO "RECON_DS_TYPED_REF" '
                    '("__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "__IS_DELETED", "NUM_ID", "REF_DATE", "REF_TS") '
                    "VALUES (:b, :r, :ts, :del, :nid, :rd, :rts)"
                ),
                [
                    {
                        "b": 1,
                        "r": 1,
                        "ts": now,
                        "del": "N",
                        "nid": 100,
                        "rd": "2026-05-01",
                        "rts": "2026-05-01 10:30:00",
                    },
                    {
                        "b": 1,
                        "r": 2,
                        "ts": now,
                        "del": "N",
                        "nid": "100.5",
                        "rd": "2026-05-02",
                        "rts": "2026-05-02 15:45:00",
                    },
                    {
                        "b": 1,
                        "r": 3,
                        "ts": now,
                        "del": "Y",
                        "nid": 200,
                        "rd": "2026-05-03",
                        "rts": "2026-05-03 08:00:00",
                    },
                ],
            )

        cfg = PayloadValidationConfig(
            referential=[
                ReferentialCheckRule(field="num_id", dataset_code="TYPED_REF", key_col="NUM_ID"),
                ReferentialCheckRule(field="ref_date", dataset_code="TYPED_REF", key_col="REF_DATE"),
                ReferentialCheckRule(field="ref_ts", dataset_code="TYPED_REF", key_col="REF_TS"),
            ]
        )
        payload = [
            # Canonical numeric "100.00" -> matches DB 100; ISO datetime with T matches space-separated SQLite TIMESTAMP
            {"num_id": "100.00", "ref_date": "2026-05-01", "ref_ts": "2026-05-01T10:30:00"},
            {"num_id": "100.50", "ref_date": "2026-05-02", "ref_ts": "2026-05-02 15:45:00"},
            # Soft-deleted key 200 -> REFERENTIAL_NOT_FOUND
            {"num_id": 200, "ref_date": "2026-05-03", "ref_ts": "2026-05-03 08:00:00"},
            # Unparseable values MUST NOT be bound to SQL (avoids ORA-01722 / ORA-01861) and MUST fail cleanly
            {"num_id": "NOT_A_NUM", "ref_date": "not-a-date", "ref_ts": "not-a-ts"},
        ]

        captured_params: list[Any] = []

        def _before_cursor_execute(
            conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
        ) -> None:
            if "RECON_DS_TYPED_REF" in statement and statement.strip().upper().startswith("SELECT"):
                captured_params.append(parameters)

        event.listen(eng, "before_cursor_execute", _before_cursor_execute)
        try:
            with eng.connect() as conn:
                errs = validate_payload(payload, cfg, conn=conn)
        finally:
            event.remove(eng, "before_cursor_execute", _before_cursor_execute)

        assert {(e.row_index, e.field, e.rule_code) for e in errs} == {
            (2, "num_id", "REFERENTIAL_NOT_FOUND"),
            (2, "ref_date", "REFERENTIAL_NOT_FOUND"),
            (2, "ref_ts", "REFERENTIAL_NOT_FOUND"),
            (3, "num_id", "REFERENTIAL_NOT_FOUND"),
            (3, "ref_date", "REFERENTIAL_NOT_FOUND"),
            (3, "ref_ts", "REFERENTIAL_NOT_FOUND"),
        }

        # Verify unparseable strings were NEVER bound in any SQLite/Oracle SELECT IN (...) query
        flat_bound_vals: list[Any] = []
        for p in captured_params:
            if isinstance(p, dict):
                flat_bound_vals.extend(p.values())
            elif isinstance(p, (list, tuple)):
                flat_bound_vals.extend(p)
        assert "NOT_A_NUM" not in flat_bound_vals
        assert "not-a-date" not in flat_bound_vals
        assert "not-a-ts" not in flat_bound_vals
        # "100.00" is adapted to int(100) on SQLite (Decimal on Oracle)
        assert 100 in flat_bound_vals


# ---------------------------------------------------------------------------
# 6. Security & Performance: Safe AST evaluator + per-call AST caching
# ---------------------------------------------------------------------------


class TestAstSecurity:
    @pytest.mark.parametrize(
        "malicious_expr",
        [
            "__import__('os').system('echo 1')",
            "open('/etc/passwd').read()",
            "a.b",
            "f()",
            "a[0]",
            "(lambda x: x)(1)",
            "a ** 1000000",
            "1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + 1))))))))))",
            " + ".join(["a"] * 40),
            "10 / 0",
        ],
    )
    def test_safe_eval_decimal_expr_rejects_unsafe_ast(self, malicious_expr: str) -> None:
        with pytest.raises(ValueError):
            safe_eval_decimal_expr(malicious_expr, {"a": 1, "b": 2})

    def test_validate_payload_reports_malicious_cross_field_as_clean_error(self) -> None:
        cfg = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(
                    name="bad_expr",
                    left="total",
                    op="eq",
                    right="__import__('os').system('echo 1')",
                ),
                CrossFieldRule(
                    name="bad_sum",
                    left="total",
                    op="eq",
                    right="sum(__import__('os').system('echo 1'))",
                ),
                CrossFieldRule(
                    name="deep_expr",
                    left="total",
                    op="eq",
                    right="1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + 1))))))))))",
                ),
            ]
        )
        errs = validate_payload({"total": 1, "lines": []}, cfg)
        assert len(errs) == 3
        assert all(e.rule_code == "INVALID_EXPRESSION" for e in errs)

    def test_validate_payload_caches_parsed_ast_across_batch_rows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        real_parse = ast.parse
        parse_calls: list[str] = []

        def _counting_parse(source: Any, *args: Any, **kwargs: Any) -> Any:
            parse_calls.append(str(source))
            return real_parse(source, *args, **kwargs)

        monkeypatch.setattr(ast, "parse", _counting_parse)

        cfg = PayloadValidationConfig(
            cross_field=[
                CrossFieldRule(name="net_calc", left="net_amount", op="eq", right="subtotal - discount"),
                CrossFieldRule(
                    name="sum_lines",
                    left="subtotal",
                    op="eq",
                    right="sum(lines.qty * lines.unit_price)",
                ),
            ]
        )
        batch = [
            {
                "subtotal": "30.00",
                "discount": "5.00",
                "net_amount": "25.00",
                "lines": [{"qty": 2, "unit_price": "10.00"}, {"qty": 1, "unit_price": "10.00"}],
            }
            for _ in range(25)
        ]
        assert validate_payload(batch, cfg) == []
        # 25 rows x 2 expressions -> must parse each unique expression ONCE (2 calls total, not 50)
        assert len(parse_calls) == 2


class TestTask1017MultiRuleAndActionFiltering:
    def test_multiple_rules_same_field_with_distinct_messages_and_when(self) -> None:
        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(
                    rule_id="r1",
                    field="order_no",
                    required=True,
                    message="Mã đơn không được rỗng",
                ),
                FieldValidationRule(
                    rule_id="r2",
                    field="order_no",
                    min_length=6,
                    message="Mã đơn tối thiểu 6 ký tự",
                ),
                FieldValidationRule(
                    rule_id="r3",
                    field="order_no",
                    regex=r"^SO-\d+$",
                    when={"field": "order_type", "op": "eq", "value": "STANDARD"},
                    message="Đơn chuẩn phải có định dạng SO-<số>",
                ),
            ]
        )

        # Violates both r2 (length < 6) and r3 (regex, since order_type == STANDARD)
        errs = validate_payload({"order_no": "X1", "order_type": "STANDARD"}, cfg)
        assert len(errs) == 2
        assert {e.message for e in errs} == {
            "Mã đơn tối thiểu 6 ký tự",
            "Đơn chuẩn phải có định dạng SO-<số>",
        }

        # When order_type != STANDARD, r3 is skipped -> only r2 fires
        errs_draft = validate_payload({"order_no": "X1", "order_type": "INTERNAL"}, cfg)
        assert len(errs_draft) == 1
        assert errs_draft[0].message == "Mã đơn tối thiểu 6 ký tự"

    def test_apply_on_actions_skips_insert_update_rules_on_delete(self) -> None:
        from app.schemas.inbound_api import ActionModeConfig

        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(
                    field="order_no",
                    required=True,
                    apply_on_actions=["INSERT", "UPDATE", "DELETE"],
                    message="Luôn bắt buộc mã đơn",
                ),
                FieldValidationRule(
                    field="customer_code",
                    required=True,
                    apply_on_actions=["INSERT", "UPDATE"],
                    message="Thiếu mã khách hàng",
                ),
                FieldValidationRule(
                    records_path="$.lines[*]",
                    field="qty",
                    required=True,
                    min_value=Decimal("1"),
                    apply_on_actions=["INSERT", "UPDATE"],
                    message="Số lượng phải >= 1",
                ),
            ],
            conditional=[
                ConditionalRule(
                    name="vip_note",
                    when={"field": "tier", "op": "eq", "value": "VIP"},
                    then_required=["vip_note"],
                    apply_on_actions=["INSERT", "UPDATE"],
                )
            ],
            cross_field=[
                CrossFieldRule(
                    name="sum_check",
                    left="total_amount",
                    op="eq",
                    right="sum(lines.qty * lines.unit_price)",
                    apply_on_actions=["INSERT", "UPDATE"],
                )
            ],
            referential=[
                ReferentialCheckRule(
                    field="customer_code",
                    dataset_code="O2C_CUST",
                    key_col="CUST_CODE",
                    skip_if_null=False,
                    apply_on_actions=["INSERT", "UPDATE"],
                )
            ],
        )

        action_cfg = ActionModeConfig(mode="PAYLOAD_FIELD", action_field="action")

        # 1. DELETE payload only sends business key (even with non-list lines ignored) -> 0 errors!
        delete_payload = {"action": "DELETE", "order_no": "SO-001", "tier": "VIP", "lines": "ignored"}
        ref_calls: list[tuple[str, str]] = []

        def _fake_ref(tbl: str, col: str, keys: set[str], excl: bool) -> set[str]:
            ref_calls.append((tbl, col))
            return set()

        errs_del = validate_payload(
            delete_payload,
            cfg,
            action_config=action_cfg,
            http_method="POST",
            referential_provider=_fake_ref,
        )
        assert errs_del == []
        assert ref_calls == []  # Referential check wasn't even queried on DELETE

        # 2. DELETE missing order_no still fails because order_no applies to DELETE
        errs_del_missing = validate_payload(
            {"action": "DELETE"},
            cfg,
            action_config=action_cfg,
            http_method="POST",
        )
        assert len(errs_del_missing) == 1
        assert errs_del_missing[0].field == "order_no"

        # 3. INSERT missing customer_code & bad line qty fails properly
        errs_ins = validate_payload(
            {
                "action": "INSERT",
                "order_no": "SO-002",
                "total_amount": "100",
                "lines": [{"qty": 0, "unit_price": "10"}],
            },
            cfg,
            action_config=action_cfg,
            http_method="POST",
            referential_provider=_fake_ref,
        )
        assert {e.field for e in errs_ins} >= {"customer_code", "qty", "total_amount"}

        # 4. UPSERT matches rules configured with ["INSERT", "UPDATE"]
        errs_ups = validate_payload(
            {"action": "UPSERT", "order_no": "SO-003"},
            cfg,
            action_config=action_cfg,
            http_method="POST",
            referential_provider=_fake_ref,
        )
        assert any(e.field == "customer_code" for e in errs_ups)

        # 5. HTTP_METHOD DELETE also resolves action = DELETE
        http_action_cfg = ActionModeConfig(mode="HTTP_METHOD")
        errs_http_del = validate_payload(
            {"order_no": "SO-004"},
            cfg,
            action_config=http_action_cfg,
            http_method="DELETE",
            referential_provider=_fake_ref,
        )
        assert errs_http_del == []

    def test_insert_only_rule_skipped_on_update_and_upsert(self) -> None:
        from app.schemas.inbound_api import ActionModeConfig

        cfg = PayloadValidationConfig(
            fields=[
                FieldValidationRule(
                    field="initial_channel",
                    required=True,
                    apply_on_actions=["INSERT"],
                    message="Kênh khởi tạo bắt buộc khi tạo mới",
                )
            ]
        )
        action_cfg = ActionModeConfig(mode="PAYLOAD_FIELD", action_field="action")
        assert len(validate_payload({"action": "INSERT"}, cfg, action_config=action_cfg)) == 1
        assert validate_payload({"action": "UPDATE"}, cfg, action_config=action_cfg) == []
        assert validate_payload({"action": "UPSERT"}, cfg, action_config=action_cfg) == []
