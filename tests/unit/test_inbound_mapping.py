"""Unit tests for Task 1017 Step 2: 6-source Inbound Mapping Engine & Hook Registry."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy import text

from app.db.metadata import metadata as app_metadata
from app.db.metadata import recon_lookup_code, recon_lookup_type
from app.engine.dataset_ddl import create_physical_dataset_table
from app.engine.inbound_hooks import (
    InboundHookContext,
    list_inbound_hooks,
    register_inbound_hook,
    run_inbound_hook,
)
from app.engine.inbound_mapping import (
    eval_mapping_expr,
    evaluate_target_mapping,
    extract_json_path_with_presence,
    generate_ulid,
    generate_uuidv7,
    is_json_path_present,
    normalize_field_mapping,
)
from app.schemas.dataset import DatasetColSpec, DatasetDataType
from app.schemas.errors import ServiceError
from app.schemas.inbound_api import (
    AutoKeyKind,
    LookupDeriveConfig,
    MappingSourceType,
    MissingPolicy,
    WriteOnPolicy,
)


def _make_sqlite_engine() -> sa.Engine:
    eng = sa.create_engine("sqlite:///:memory:", future=True)
    app_metadata.create_all(eng)
    return eng


def test_uuidv7_and_ulid_generators() -> None:
    u1 = generate_uuidv7()
    u2 = generate_uuidv7()
    parsed1 = uuid.UUID(u1)
    parsed2 = uuid.UUID(u2)
    assert parsed1.version == 7
    assert parsed2.version == 7
    assert u1 != u2

    ul1 = generate_ulid()
    ul2 = generate_ulid()
    assert len(ul1) == 26
    assert len(ul2) == 26
    assert ul1 == ul1.upper()
    assert ul1 != ul2


def test_extract_json_path_with_presence_and_child_array_key_detection() -> None:
    rec = {"order_no": "SO-1", "note": None, "customer": {"code": "C1", "email": None}}

    assert extract_json_path_with_presence(rec, "$.order_no") == (True, "SO-1")
    assert extract_json_path_with_presence(rec, "$.note") == (True, None)
    assert extract_json_path_with_presence(rec, "$.missing_field") == (False, None)
    assert extract_json_path_with_presence(rec, "$.customer.email") == (True, None)
    assert extract_json_path_with_presence(rec, "$.customer.phone") == (False, None)

    assert is_json_path_present({"order_no": "SO-1", "lines": []}, "$.lines[*]") is True
    assert is_json_path_present({"order_no": "SO-1", "lines": [{"sku": "A"}]}, "$.lines[*]") is True
    assert is_json_path_present({"order_no": "SO-1"}, "$.lines[*]") is False
    assert is_json_path_present({"order_no": "SO-1", "data": {"lines": []}}, "$.data.lines[*]") is True
    assert is_json_path_present({"order_no": "SO-1", "data": {}}, "$.data.lines[*]") is False


def test_eval_mapping_expr_decimal_string_functions_and_security() -> None:
    ctx = {
        "qty": "3",
        "unit_price": "10.125",
        "discount": None,
        "prefix": "SO",
        "code": "001",
        "status": "VIP",
        "$parent": {"__ID": 42, "CURRENCY": "VND"},
        "$api_code": "O2C_ORDER_API",
    }
    # Decimal arithmetic + round (HALF_UP)
    assert eval_mapping_expr("round(qty * unit_price, 2)", ctx) == Decimal("30.38")
    # Classic float trap stays exact Decimal
    assert eval_mapping_expr("0.1 + 0.2", {}) == Decimal("0.3")
    # coalesce & concat & if_else
    assert eval_mapping_expr("coalesce(discount, 0)", ctx) == Decimal("0")
    assert eval_mapping_expr("concat(prefix, '-', code, ':', $parent.CURRENCY)", ctx) == "SO-001:VND"
    assert eval_mapping_expr("if_else(status == 'VIP', qty * 100, qty * 50)", ctx) == Decimal("300")
    assert eval_mapping_expr("if_else(status == 'NORMAL', 1, 2)", ctx) == Decimal("2")
    assert eval_mapping_expr("$parent.__ID", ctx) == 42

    # Division by zero fails cleanly
    with pytest.raises(ValueError, match="Chia cho 0"):
        eval_mapping_expr("10 / 0", {})

    # Security: RCE / dunder / disallowed calls blocked fail-closed
    for bad in (
        "__import__('os').system('echo 1')",
        "eval('1+1')",
        "open('/etc/passwd')",
        "().__class__.__base__",
        "x.__dict__",
        "[x for x in range(10)]",
    ):
        with pytest.raises(ValueError):
            eval_mapping_expr(bad, ctx)


def test_evaluate_target_mapping_all_6_sources_presence_write_on_and_batched_lookup() -> None:
    eng = _make_sqlite_engine()
    now = datetime(2026, 12, 17, 2, 30, 0, tzinfo=timezone.utc)

    # Seed lookup + reference dataset RECON_DS_CUST_REF
    with eng.begin() as conn:
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="O2C_CURRENCY",
                TYPE_NAME="Tiền tệ",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert(),
            [
                {
                    "LOOKUP_TYPE": "O2C_CURRENCY",
                    "LOOKUP_CODE": "VND",
                    "MEANING": "Việt Nam Đồng",
                    "IS_ACTIVE": "Y",
                },
                {
                    "LOOKUP_TYPE": "O2C_CURRENCY",
                    "LOOKUP_CODE": "USD",
                    "MEANING": "Đô la Mỹ",
                    "IS_ACTIVE": "Y",
                },
            ],
        )
        create_physical_dataset_table(
            conn,
            "RECON_DS_CUST_REF",
            [
                DatasetColSpec(col_name="CUST_CODE", label="Mã KH", data_type=DatasetDataType.STRING, is_business_key=True),
                DatasetColSpec(col_name="REGION", label="Vùng", data_type=DatasetDataType.STRING),
            ],
        )
        conn.execute(
            text(
                'INSERT INTO "RECON_DS_CUST_REF" ("__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "__IS_DELETED", "CUST_CODE", "REGION") '
                "VALUES (1, 1, '2026-12-17 00:00:00', 'N', 'C01', 'NORTH'), "
                "(1, 2, '2026-12-17 00:00:00', 'Y', 'C_DEL', 'DELETED_REGION')"
            )
        )

    mapping = {
        "ORDER_UUID": {
            "source": MappingSourceType.AUTO_KEY.value,
            "auto_key_kind": AutoKeyKind.UUIDV7.value,
            "write_on": WriteOnPolicy.INSERT_ONLY.value,
        },
        "ORDER_NO": "$.order_no",
        "NOTE": {
            "source": MappingSourceType.PAYLOAD.value,
            "path": "$.note",
            "default": "DEFAULT_NOTE",
            "missing_policy": MissingPolicy.KEEP_OLD.value,
        },
        "REMARK": {
            "source": MappingSourceType.PAYLOAD.value,
            "path": "$.remark",
            "default": "AUTO_REMARK",
            "missing_policy": MissingPolicy.USE_DEFAULT.value,
        },
        "CLEARABLE": {
            "source": MappingSourceType.PAYLOAD.value,
            "path": "$.clearable",
            "missing_policy": MissingPolicy.SET_NULL.value,
        },
        "SOURCE_APP": {
            "source": MappingSourceType.CONSTANT.value,
            "value": "SAP_ERP",
            "write_on": WriteOnPolicy.INSERT_ONLY.value,
        },
        "INGEST_TIME_VN": {
            "source": MappingSourceType.SYSTEM.value,
            "system_var": "$now_vn",
            "write_on": WriteOnPolicy.INSERT_ONLY.value,
        },
        "UPDATED_AT_UTC": {
            "source": MappingSourceType.SYSTEM.value,
            "system_var": "$now_utc",
            "write_on": WriteOnPolicy.UPDATE_ONLY.value,
        },
        "API_CODE": "$api_code",
        "CURRENCY_NAME": {
            "source": MappingSourceType.LOOKUP_DERIVE.value,
            "lookup_derive": LookupDeriveConfig(
                source_kind="LOOKUP_CODE",
                source_field="$.currency",
                lookup_type="O2C_CURRENCY",
                return_field="LABEL",
                default="KHAC",
            ).model_dump(mode="json"),
        },
        "CUST_REGION": {
            "source": MappingSourceType.LOOKUP_DERIVE.value,
            "lookup_derive": LookupDeriveConfig(
                source_kind="DATASET",
                source_field="$.customer_code",
                dataset_code="CUST_REF",
                key_col="CUST_CODE",
                return_col="REGION",
                exclude_deleted=True,
                default="UNKNOWN",
            ).model_dump(mode="json"),
        },
        "LINE_TOTAL": {
            "source": MappingSourceType.EXPR.value,
            "expr": "round(qty * unit_price, 2)",
        },
        "PARENT_ID": "$parent.__ID",
        "IGNORED_COL": {
            "source": MappingSourceType.CONSTANT.value,
            "value": "SKIP_ME",
            "write_on": WriteOnPolicy.IGNORE.value,
        },
    }

    raw_rows = [
        # Row 0: note absent (KEEP_OLD), remark absent (USE_DEFAULT), clearable absent (SET_NULL)
        {"order_no": "SO-100", "currency": "VND", "customer_code": "C01", "qty": "2", "unit_price": "15.555"},
        # Row 1: note explicitly null -> MUST be in present_cols with None! customer C_DEL soft-deleted -> UNKNOWN
        {
            "order_no": "SO-101",
            "note": None,
            "currency": "EUR",
            "customer_code": "C_DEL",
            "qty": "1",
            "unit_price": "99.99",
        },
    ]

    with eng.connect() as conn:
        res = evaluate_target_mapping(
            raw_rows,
            mapping,
            conn=conn,
            parent_contexts=[{"__ID": 701}, {"__ID": 702}],
            system_context={
                "api_code": "O2C_ORDER_API",
                "idempotency_key": "IDEMP-1",
                "batch_id": 55,
                "http_method": "POST",
                "now_utc": now,
            },
        )

    assert res.errors == []
    assert len(res.records) == 2

    r0, r1 = res.records[0], res.records[1]
    assert uuid.UUID(r0["ORDER_UUID"]).version == 7
    assert r0["ORDER_NO"] == "SO-100"
    assert r0["SOURCE_APP"] == "SAP_ERP"
    assert r0["API_CODE"] == "O2C_ORDER_API"
    assert str(r0["INGEST_TIME_VN"]).startswith("2026-12-17T09:30:00")
    assert r0["CURRENCY_NAME"] == "Việt Nam Đồng"
    assert r0["CUST_REGION"] == "NORTH"
    assert r0["LINE_TOTAL"] == Decimal("31.11")
    assert r0["PARENT_ID"] == 701
    assert "IGNORED_COL" not in r0

    # Presence tracking on row 0 vs row 1
    assert "NOTE" not in res.row_present_cols[0]  # absent + KEEP_OLD -> skipped on UPDATE
    assert r0["NOTE"] == "DEFAULT_NOTE"  # default still available if INSERT branch runs
    assert "REMARK" in res.row_present_cols[0]
    assert r0["REMARK"] == "AUTO_REMARK"
    assert "CLEARABLE" in res.row_present_cols[0]
    assert r0["CLEARABLE"] is None

    assert "NOTE" in res.row_present_cols[1]  # explicit null -> MUST update to NULL
    assert r1["NOTE"] is None
    assert r1["CURRENCY_NAME"] == "KHAC"
    assert r1["CUST_REGION"] == "UNKNOWN"  # soft-deleted C_DEL excluded!
    assert r1["PARENT_ID"] == 702

    assert res.col_write_on["ORDER_UUID"] == WriteOnPolicy.INSERT_ONLY
    assert res.col_write_on["UPDATED_AT_UTC"] == WriteOnPolicy.UPDATE_ONLY
    assert res.col_write_on["IGNORED_COL"] == WriteOnPolicy.IGNORE

    # Backward compatibility check for normalize_field_mapping
    legacy_specs = normalize_field_mapping({"ORDER_NO": "order_no", "CURR": {"path": "$.curr", "default": "VND"}})
    assert legacy_specs["ORDER_NO"].source == MappingSourceType.PAYLOAD
    assert legacy_specs["CURR"].default == "VND"


def test_inbound_hook_registry_whitelist_and_execution() -> None:
    hooks = list_inbound_hooks()
    codes = {h["code"] for h in hooks}
    assert "TRIM_UPPER_STRINGS" in codes

    # Built-in hook runs cleanly
    ctx = InboundHookContext(
        api_code="O2C_ORDER_API",
        step_order=1,
        target_name="Order",
        http_method="POST",
        records=[{"ORDER_NO": "  so-01  ", "NOTE": "   ", "AMOUNT": Decimal("10")}],
        raw_records=[{"order_no": "  so-01  "}],
    )
    out = run_inbound_hook("TRIM_UPPER_STRINGS", ctx)
    assert out[0]["ORDER_NO"] == "SO-01"
    assert out[0]["NOTE"] is None
    assert out[0]["AMOUNT"] == Decimal("10")

    # Custom registered hook works
    def _custom_tag(hctx: InboundHookContext) -> list[dict[str, object]]:
        res = []
        for row in hctx.records:
            cp = dict(row)
            cp["TAG"] = f"HOOK:{hctx.api_code}"
            res.append(cp)
        return res

    register_inbound_hook("TEST_CUSTOM_TAG_HOOK", _custom_tag, label="Test Tag Hook")
    out2 = run_inbound_hook("TEST_CUSTOM_TAG_HOOK", ctx)
    assert out2[0]["TAG"] == "HOOK:O2C_ORDER_API"

    # Unregistered hook fails closed
    with pytest.raises(ServiceError):
        run_inbound_hook("UNREGISTERED_DYNAMIC_IMPORT", ctx)


def test_expr_decimal_overflow_and_partial_update_presence_for_lookup_and_expr() -> None:
    """Regression cho Ponytail #2 & #5: EXPR tràn số ra ValueError (không 500) và partial UPDATE giữ cột LOOKUP/EXPR."""
    # #5: round() tràn precision Decimal -> ValueError sạch (không văng InvalidOperation)
    with pytest.raises(ValueError):
        eval_mapping_expr("round(999999999999999999999999999, 2)", {})
    with pytest.raises(ValueError):
        eval_mapping_expr("1e999999 * 1e999999", {})

    # #2: Partial UPDATE bỏ qua trường đầu vào của LOOKUP_DERIVE & EXPR -> KHÔNG thêm vào row_present_cols
    mapping = {
        "ORDER_NO": {"source": MappingSourceType.PAYLOAD.value, "path": "order_no"},
        "CURR_LABEL": {
            "source": MappingSourceType.LOOKUP_DERIVE.value,
            "write_on": WriteOnPolicy.ALWAYS.value,
            "lookup_derive": {
                "source_kind": "LOOKUP_CODE",
                "source_field": "currency",
                "lookup_type": "CURR",
                "return_field": "LABEL",
                "default": "UNKNOWN",
            },
        },
        "CALC_TOTAL": {
            "source": MappingSourceType.EXPR.value,
            "write_on": WriteOnPolicy.ALWAYS.value,
            "expr": "round(qty * unit_price, 2)",
        },
    }
    res_missing = evaluate_target_mapping(
        [{"order_no": "SO-1"}],
        mapping,
        lookup_derive_provider=lambda _cfg, _keys: {"VND": "Đồng"},
    )
    assert res_missing.errors == []
    assert "ORDER_NO" in res_missing.row_present_cols[0]
    assert "CURR_LABEL" not in res_missing.row_present_cols[0]
    assert res_missing.records[0]["CURR_LABEL"] == "UNKNOWN"  # default preserved for INSERT branch
    assert "CALC_TOTAL" not in res_missing.row_present_cols[0]

    # EXPR referencing $parent.<COL> & $parent.__ID MUST evaluate without JSONPath crash
    res_parent_expr = evaluate_target_mapping(
        [{"line_no": 1}],
        {
            "LINE_KEY": {
                "source": MappingSourceType.EXPR.value,
                "expr": "concat($parent.ORDER_NO, '-', $parent.__ID, '-', line_no)",
            }
        },
        parent_contexts=[{"__ID": 42, "ORDER_NO": "SO-99"}],
    )
    assert res_parent_expr.errors == []
    assert res_parent_expr.records[0]["LINE_KEY"] == "SO-99-42-1"
    assert "LINE_KEY" in res_parent_expr.row_present_cols[0]

    res_present = evaluate_target_mapping(
        [{"order_no": "SO-1", "currency": "VND", "qty": "2", "unit_price": "10"}],
        mapping,
        lookup_derive_provider=lambda _cfg, _keys: {"VND": "Đồng"},
    )
    assert "CURR_LABEL" in res_present.row_present_cols[0]
    assert res_present.records[0]["CURR_LABEL"] == "Đồng"
    assert "CALC_TOTAL" in res_present.row_present_cols[0]
    assert res_present.records[0]["CALC_TOTAL"] == Decimal("20.00")
