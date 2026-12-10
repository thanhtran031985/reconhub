"""Unit tests cho Pure Rule Engine, Linter & Flow Simulator (Task 132 — Bước 2)."""

from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.engine.approval_rules import (
    build_ocr_eval_context,
    compute_ocr_snapshot_sha256,
    describe_condition_group,
    evaluate_condition_group,
    extract_dynamic_fields_from_doc_types,
    lint_policy_definition,
    match_active_policy,
    matches_policy_scope,
    resolve_step_eligible_approvers,
    simulate_policy_flow,
)
from app.schemas.approval import (
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ConditionGroupDTO,
    ConditionLeafDTO,
)
from app.schemas.ocr import DEFAULT_OCR_DOC_TYPES

# ---------------------------------------------------------------------------
# 1. extract_dynamic_fields_from_doc_types
# ---------------------------------------------------------------------------


def test_extract_dynamic_fields_filters_doc_type_and_appends_system_fields() -> None:
    fields = extract_dynamic_fields_from_doc_types(DEFAULT_OCR_DOC_TYPES, doc_type_codes=["invoice"])
    by_key = {f["key"]: f for f in fields}

    assert "total_amount" in by_key
    assert by_key["total_amount"]["label"] == "Tổng tiền thanh toán"
    assert by_key["total_amount"]["type"] == "decimal"
    assert by_key["total_amount"]["group"] == "Header (INVOICE)"

    assert "seller_tax_code" in by_key
    assert by_key["seller_tax_code"]["type"] == "str"

    # Không chứa trường đặc thù của PO/DO
    assert "vendor_code" not in by_key
    assert "vehicle_no" not in by_key

    # Luôn nối đủ biến hệ thống ở cuối
    for sys_key in (
        "doc_type_code",
        "source_channel",
        "confidence_score",
        "has_validation_error",
        "has_validation_warning",
        "line_count",
    ):
        assert sys_key in by_key
        assert by_key[sys_key]["group"] == "Hệ thống"


def test_extract_dynamic_fields_deduplicates_across_all_doc_types() -> None:
    fields = extract_dynamic_fields_from_doc_types(DEFAULT_OCR_DOC_TYPES, doc_type_codes=None)
    keys = [f["key"] for f in fields]
    assert len(keys) == len(set(keys))
    # Có trường từ cả INVOICE, PO, SO, DO
    assert "seller_tax_code" in keys
    assert "vendor_code" in keys
    assert "customer_code" in keys
    assert "vehicle_no" in keys


def test_extract_dynamic_fields_supports_upper_keys_and_boolean_type() -> None:
    raw_doc_types = [
        {
            "CODE": "CUSTOM_DOC",
            "HEADER_SCHEMA_JSON": [
                {"name": "is_urgent", "label": "Khẩn cấp", "data_type": "boolean"},
                {"name": "item_qty", "label": "Số lượng tổng", "data_type": "integer"},
            ],
        },
        {
            "code": "",
            "header_schema": [
                {"name": "extra_note", "label": "Ghi chú thêm", "data_type": "string"},
            ],
        },
    ]
    fields = extract_dynamic_fields_from_doc_types(raw_doc_types)
    by_key = {f["key"]: f for f in fields}
    assert by_key["is_urgent"]["type"] == "bool"
    assert by_key["is_urgent"]["group"] == "Header (CUSTOM_DOC)"
    assert by_key["item_qty"]["type"] == "decimal"
    assert by_key["extra_note"]["group"] == "Header chứng từ"


# ---------------------------------------------------------------------------
# 2. build_ocr_eval_context
# ---------------------------------------------------------------------------


def test_build_ocr_eval_context_coerces_types_and_merges_system_fields() -> None:
    invoice_type = DEFAULT_OCR_DOC_TYPES[0]
    doc_row: dict[str, Any] = {
        "doc_type_code": "invoice",
        "source_channel": "watch_folder",
        "confidence_score": "0.945",
        "header": {
            "doc_no": " 0001234 ",
            "total_amount": "50,000,000",
            "subtotal_amount": "45.454.545,45",
            "tax_amount": "",
            "custom_flag": True,
            "custom_amount": "12,500",
            "custom_ratio": 0.25,
        },
        "validation": {
            "errors": [],
            "warnings": ["Chênh lệch làm tròn 1 đồng"],
        },
    }

    ctx = build_ocr_eval_context(doc_row, invoice_type, line_count=4)
    assert ctx["doc_no"] == "0001234"
    assert ctx["total_amount"] == Decimal("50000000")
    assert isinstance(ctx["total_amount"], Decimal)
    assert ctx["subtotal_amount"] == Decimal("45454545.45")
    assert ctx["tax_amount"] is None
    assert ctx["custom_flag"] is True
    assert ctx["custom_amount"] == "12,500"
    assert isinstance(ctx["custom_ratio"], Decimal)
    assert ctx["custom_ratio"] == Decimal("0.25")

    assert ctx["doc_type_code"] == "INVOICE"
    assert ctx["source_channel"] == "WATCH_FOLDER"
    assert ctx["confidence_score"] == Decimal("0.945")
    assert ctx["has_validation_error"] is False
    assert ctx["has_validation_warning"] is True
    assert ctx["line_count"] == Decimal("4")


def test_build_ocr_eval_context_defaults_and_bool_schema() -> None:
    doc_type = {
        "code": "PO",
        "header_schema": [
            {"name": "is_urgent", "label": "Khẩn", "data_type": "boolean"},
            {"name": "total_amount", "label": "Tổng", "data_type": "currency"},
        ],
    }
    doc_row = {
        "doc_type_code": "po",
        "header": {"is_urgent": "Y", "total_amount": "not_a_number"},
        "validation": {"errors": ["Thiếu MST"]},
    }
    ctx = build_ocr_eval_context(doc_row, doc_type, line_count=0)
    assert ctx["source_channel"] == "WEB_UI"
    assert ctx["confidence_score"] is None
    assert ctx["is_urgent"] is True
    assert ctx["has_validation_error"] is True
    assert ctx["has_validation_warning"] is False
    assert ctx["line_count"] == Decimal("0")


# ---------------------------------------------------------------------------
# 3. compute_ocr_snapshot_sha256
# ---------------------------------------------------------------------------


def test_compute_ocr_snapshot_sha256_canonical_and_order_independent() -> None:
    doc_a = {
        "doc_type_code": "invoice",
        "header": {"total_amount": Decimal("50000000.00"), "doc_no": "HD01"},
    }
    lines_a = [
        {
            "id": 99,
            "line_no": 2,
            "item_code": "B",
            "item_name": "Sản phẩm B",
            "unit": "Cái",
            "qty": Decimal("2.00"),
            "unit_price": "10000000",
            "discount": Decimal("0.00"),
            "tax_rate": "10",
            "line_amount": Decimal("20000000.000"),
            "needs_review": True,
        },
        {
            "id": 98,
            "line_no": 1,
            "item_code": "A",
            "item_name": "Sản phẩm A",
            "unit": "Hộp",
            "qty": "3",
            "unit_price": Decimal("10000000"),
            "discount": "0",
            "tax_rate": Decimal("10.0"),
            "line_amount": "30000000",
            "needs_review": False,
        },
    ]

    doc_b = {
        "doc_type_code": "INVOICE",
        "header": {"doc_no": " HD01 ", "total_amount": "50000000"},
    }
    lines_b = [
        {
            "line_no": 1,
            "item_code": "A",
            "item_name": "Sản phẩm A",
            "unit": "Hộp",
            "qty": Decimal("3"),
            "unit_price": "10000000.00",
            "discount": Decimal("0"),
            "tax_rate": "10",
            "line_amount": Decimal("30000000"),
        },
        {
            "line_no": 2,
            "item_code": "B",
            "item_name": "Sản phẩm B",
            "unit": "Cái",
            "qty": "2",
            "unit_price": Decimal("10000000"),
            "discount": "0",
            "tax_rate": Decimal("10"),
            "line_amount": "20000000",
        },
    ]

    hash_a = compute_ocr_snapshot_sha256(doc_a, lines_a)
    hash_b = compute_ocr_snapshot_sha256(doc_b, lines_b)

    assert len(hash_a) == 64
    assert hash_a == hash_b

    # Thay đổi 1 đồng ở line_amount phải đổi hash
    lines_mutated = [dict(lines_b[0]), {**lines_b[1], "line_amount": "20000001"}]
    assert compute_ocr_snapshot_sha256(doc_b, lines_mutated) != hash_a

    # Thay đổi header phải đổi hash
    doc_mutated = {**doc_b, "header": {**doc_b["header"], "doc_no": "HD02"}}
    assert compute_ocr_snapshot_sha256(doc_mutated, lines_b) != hash_a


# ---------------------------------------------------------------------------
# 4. evaluate_condition_group
# ---------------------------------------------------------------------------


def test_evaluate_condition_group_decimal_boundaries_and_commas() -> None:
    ctx: dict[str, Any] = {
        "total_amount": Decimal("50000000"),
        "tiny": Decimal("0.3"),
        "dynamic_str_num": "1,250,000.50",
        "missing_num": None,
        "empty_str": "",
        "bad_num": "ABC",
    }

    assert evaluate_condition_group(None, ctx) is True
    assert evaluate_condition_group({"logic": "ALL", "rules": []}, ctx) is True

    # Biên Decimal chính xác
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GTE", "value": "50,000,000"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GT", "value": "50,000,000"}]}, ctx
    ) is False
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GT", "value": "49,999,999.99"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "LT", "value": "50,000,000.01"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "LTE", "value": "50000000.00"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "total_amount", "op": "EQ", "value": "50,000,000.00"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "tiny", "op": "NEQ", "value": "0.30000000000000004"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "dynamic_str_num", "op": "GT", "value": "1,250,000"}]}, ctx
    ) is True

    # Giá trị thiếu hoặc không phải số với GT/GTE/LT/LTE -> False, không ném exception
    for field_name in ("missing_num", "empty_str", "bad_num", "unknown_field"):
        for op in ("GT", "GTE", "LT", "LTE"):
            assert (
                evaluate_condition_group(
                    {"logic": "ALL", "rules": [{"field": field_name, "op": op, "value": "100"}]}, ctx
                )
                is False
            )


def test_evaluate_condition_group_strings_lists_booleans_and_empty() -> None:
    ctx: dict[str, Any] = {
        "currency": " vnd ",
        "seller_name": "Công ty TNHH ABC Việt Nam",
        "has_validation_warning": False,
        "has_validation_error": True,
        "zero_amt": Decimal("0"),
        "blank_note": "   ",
        "none_note": None,
    }

    # String EQ / NEQ không phân biệt hoa thường, trim
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "EQ", "value": "VND"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "NEQ", "value": "USD"}]}, ctx
    ) is True

    # IN / NOT_IN hỗ trợ cả list lẫn chuỗi dấu phẩy
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "IN", "value": ["USD", "VND"]}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "IN", "value": "EUR, vnd , JPY"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "NOT_IN", "value": "EUR, USD"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "currency", "op": "NOT_IN", "value": ["VND"]}]}, ctx
    ) is False

    # CONTAINS
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "seller_name", "op": "CONTAINS", "value": "abc việt"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "seller_name", "op": "CONTAINS", "value": "xyz"}]}, ctx
    ) is False

    # Bool chuẩn: True/False/"true"/"false"/"y"/"n"/"1"/"0"
    for truthy in (True, "true", "TRUE", "y", "Y", "1"):
        assert evaluate_condition_group(
            {"logic": "ALL", "rules": [{"field": "has_validation_error", "op": "EQ", "value": truthy}]}, ctx
        ) is True
    for falsy in (False, "false", "FALSE", "n", "N", "0"):
        assert evaluate_condition_group(
            {"logic": "ALL", "rules": [{"field": "has_validation_warning", "op": "EQ", "value": falsy}]}, ctx
        ) is True

    # IS_EMPTY / NOT_EMPTY (False và 0 KHÔNG phải rỗng)
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "blank_note", "op": "IS_EMPTY"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "none_note", "op": "IS_EMPTY"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "zero_amt", "op": "NOT_EMPTY"}]}, ctx
    ) is True
    assert evaluate_condition_group(
        {"logic": "ALL", "rules": [{"field": "has_validation_warning", "op": "NOT_EMPTY"}]}, ctx
    ) is True


def test_evaluate_condition_group_nested_all_any_and_dto() -> None:
    dto = ConditionGroupDTO(
        logic="ANY",
        rules=[
            ConditionLeafDTO(field="total_amount", op="GTE", value="100,000,000"),
            ConditionGroupDTO(
                logic="ALL",
                rules=[
                    ConditionLeafDTO(field="doc_type_code", op="EQ", value="INVOICE"),
                    ConditionLeafDTO(field="has_validation_warning", op="EQ", value=True),
                ],
            ),
        ],
    )

    assert evaluate_condition_group(
        dto, {"total_amount": Decimal("120000000"), "doc_type_code": "PO", "has_validation_warning": False}
    ) is True
    assert evaluate_condition_group(
        dto, {"total_amount": Decimal("10000000"), "doc_type_code": "INVOICE", "has_validation_warning": True}
    ) is True
    assert evaluate_condition_group(
        dto, {"total_amount": Decimal("10000000"), "doc_type_code": "INVOICE", "has_validation_warning": False}
    ) is False


# ---------------------------------------------------------------------------
# 5 & 6. matches_policy_scope & match_active_policy
# ---------------------------------------------------------------------------


def test_matches_policy_scope_and_match_active_policy_priority() -> None:
    ctx = {
        "doc_type_code": "INVOICE",
        "source_channel": "HTTP_API",
        "total_amount": Decimal("80000000"),
    }

    p_inactive = {
        "id": 1,
        "code": "P_INACTIVE",
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"], "source_channels": []},
        "condition_rules": None,
        "priority": 1,
        "is_active": False,
    }
    p_other_entity = {
        "id": 2,
        "code": "P_ISSUE",
        "entity_type": "ISSUE",
        "scope_filter": {},
        "condition_rules": None,
        "priority": 1,
        "is_active": True,
    }
    p_low_prio = {
        "id": 10,
        "code": "P_GENERAL",
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": [], "source_channels": []},
        "condition_rules": None,
        "priority": 50,
        "is_active": "Y",
    }
    p_high_prio_tie_b = {
        "id": 22,
        "code": "P_HIGH_B",
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"], "source_channels": ["HTTP_API"]},
        "condition_rules": {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GTE", "value": "50,000,000"}]},
        "priority": 10,
        "is_active": True,
    }
    p_high_prio_tie_a = {
        "id": 15,
        "code": "P_HIGH_A",
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"], "source_channels": ["HTTP_API"]},
        "condition_rules": {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GTE", "value": "50,000,000"}]},
        "priority": 10,
        "is_active": "Y",
    }
    p_wrong_channel = {
        "id": 3,
        "code": "P_WEB_ONLY",
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"], "source_channels": ["WEB_UI"]},
        "condition_rules": None,
        "priority": 2,
        "is_active": True,
    }

    assert matches_policy_scope(p_other_entity, "OCR_DOC", ctx) is False
    assert matches_policy_scope(p_wrong_channel, "OCR_DOC", ctx) is False
    assert matches_policy_scope(p_high_prio_tie_a, "OCR_DOC", ctx) is True

    matched = match_active_policy(
        [p_inactive, p_other_entity, p_low_prio, p_high_prio_tie_b, p_high_prio_tie_a, p_wrong_channel],
        "OCR_DOC",
        ctx,
    )
    assert matched is not None
    assert matched["code"] == "P_HIGH_A"

    # Khi không có policy khớp -> None
    assert match_active_policy([p_inactive, p_wrong_channel], "OCR_DOC", ctx) is None


# ---------------------------------------------------------------------------
# 7. describe_condition_group
# ---------------------------------------------------------------------------


def test_describe_condition_group_vietnamese_readable() -> None:
    rules = {
        "logic": "ALL",
        "rules": [
            {"field": "total_amount", "op": "LT", "value": "50,000,000"},
            {"field": "has_validation_warning", "op": "EQ", "value": False},
        ],
    }
    desc = describe_condition_group(rules, field_labels={"total_amount": "Tổng tiền thanh toán"})
    assert desc == "Tổng tiền thanh toán < 50.000.000 VÀ Có cảnh báo hậu kiểm = Không"

    assert describe_condition_group(None) == ""
    assert describe_condition_group({"logic": "ALL", "rules": []}) == ""

    nested = {
        "logic": "ANY",
        "rules": [
            {"field": "doc_type_code", "op": "IN", "value": ["INVOICE", "PO"]},
            {
                "logic": "ALL",
                "rules": [
                    {"field": "seller_tax_code", "op": "IS_EMPTY"},
                    {"field": "confidence_score", "op": "LT", "value": "0.8"},
                ],
            },
        ],
    }
    nested_desc = describe_condition_group(nested, field_labels={"seller_tax_code": "MST người bán"})
    assert "HOẶC" in nested_desc
    assert "VÀ" in nested_desc
    assert "MST người bán đang trống" in nested_desc
    assert "0,8" in nested_desc


# ---------------------------------------------------------------------------
# 8. resolve_step_eligible_approvers
# ---------------------------------------------------------------------------


def test_resolve_step_eligible_approvers_role_users_and_maker_checker() -> None:
    role_members = {
        "KTT": ["ktt_01", "ktt_02", "locked_user"],
        "OPS": ["op_01", "ktt_01"],
    }
    active = {"ktt_01", "ktt_02", "op_01", "ceo_01"}

    step_role = {"approver_type": "ROLE", "approver_refs": ["KTT", "OPS"]}

    # NONE: giữ nguyên tất cả user active, loại trùng và giữ thứ tự
    elig, blk = resolve_step_eligible_approvers(
        step_role, role_members, active, maker_checker_mode="NONE", submitter_username="op_01"
    )
    assert elig == ["ktt_01", "ktt_02", "op_01"]
    assert blk == []

    # NO_SELF_APPROVE: chặn submitter
    elig, blk = resolve_step_eligible_approvers(
        step_role, role_members, active, maker_checker_mode="NO_SELF_APPROVE", submitter_username="op_01"
    )
    assert elig == ["ktt_01", "ktt_02"]
    assert blk == ["op_01"]

    # STRICT_FOUR_EYES: chặn cả submitter lẫn prior_approvers
    elig, blk = resolve_step_eligible_approvers(
        step_role,
        role_members,
        active,
        maker_checker_mode="STRICT_FOUR_EYES",
        submitter_username="op_01",
        prior_approvers={"ktt_01"},
    )
    assert elig == ["ktt_02"]
    assert blk == ["ktt_01", "op_01"]

    # USERS mode
    step_users = {"approver_type": "USERS", "approver_refs": ["ceo_01", "locked_user", "ceo_01"]}
    elig_u, blk_u = resolve_step_eligible_approvers(
        step_users, role_members, active, maker_checker_mode="NO_SELF_APPROVE", submitter_username="ceo_01"
    )
    assert elig_u == []
    assert blk_u == ["ceo_01"]


# ---------------------------------------------------------------------------
# 9. lint_policy_definition
# ---------------------------------------------------------------------------


def test_lint_policy_definition_clean_policy_returns_no_issues() -> None:
    policy = ApprovalPolicySaveDTO(
        code="INV_2_STEP",
        name="Duyệt hóa đơn 2 cấp",
        condition_rules=ConditionGroupDTO(
            logic="ALL",
            rules=[ConditionLeafDTO(field="total_amount", op="GTE", value="10,000,000")],
        ),
        steps=[
            ApprovalPolicyStepDTO(
                step_no=1,
                step_name="Kiểm soát",
                approver_type="ROLE",
                approver_refs=["TEMPLATE_OWNER"],
                approval_mode="ANY_ONE",
                send_back_target="SUBMITTER",
            ),
            ApprovalPolicyStepDTO(
                step_no=2,
                step_name="Kế toán trưởng",
                approver_type="USERS",
                approver_refs=["ktt_01", "ktt_02"],
                approval_mode="ALL",
                skip_condition=ConditionGroupDTO(
                    logic="ALL",
                    rules=[ConditionLeafDTO(field="total_amount", op="LT", value="50,000,000")],
                ),
                send_back_target="PREVIOUS_STEP",
            ),
        ],
    )

    issues = lint_policy_definition(
        policy,
        policy.steps,
        active_roles={"TEMPLATE_OWNER", "ADMIN"},
        active_users={"to_01", "ktt_01", "ktt_02"},
        role_members_map={"TEMPLATE_OWNER": ["to_01"]},
    )
    assert issues == []


def test_lint_policy_definition_detects_all_error_and_warning_codes() -> None:
    # 1. Không có cấp duyệt + điều kiện policy lỗi
    issues_empty = lint_policy_definition(
        {
            "condition_rules": {
                "logic": "ALL",
                "rules": [
                    {"field": "", "op": "EQ", "value": "1"},
                    {"field": "total_amount", "op": "BAD_OP", "value": "1"},
                    {"field": "total_amount", "op": "GTE", "value": None},
                ],
            }
        },
        [],
        active_roles={"ADMIN"},
        active_users={"admin"},
    )
    codes_empty = {(i["level"], i["code"], i["step_no"]) for i in issues_empty}
    assert ("error", "NO_STEPS", None) in codes_empty
    assert ("error", "INVALID_CONDITION", None) in codes_empty

    # 2. Đủ loại lỗi trên steps
    steps = [
        {
            "step_no": 1,
            "step_name": "Cấp 1",
            "approver_type": "ROLE",
            "approver_refs": [],  # STEP_NO_APPROVERS
            "approval_mode": "ANY_ONE",
            "send_back_target": "PREVIOUS_STEP",  # STEP1_SENDBACK_PREVIOUS
        },
        {
            "step_no": 3,  # NON_CONTIGUOUS_STEPS (nhảy từ 1 lên 3)
            "step_name": "Cấp 3",
            "approver_type": "ROLE",
            "approver_refs": ["UNKNOWN_ROLE", "EMPTY_ROLE"],  # ROLE_EMPTY_OR_UNKNOWN
            "approval_mode": "ANY_ONE",
            "skip_condition": {
                "logic": "ALL",
                "rules": [{"field": "total_amount", "op": "GT", "value": ""}],  # INVALID_CONDITION
            },
        },
        {
            "step_no": 4,
            "step_name": "Cấp 4",
            "approver_type": "USERS",
            "approver_refs": ["active_u1", "locked_u2"],  # USER_INACTIVE_OR_UNKNOWN + ALL_MODE_SINGLE_APPROVER
            "approval_mode": "ALL",
        },
    ]

    issues = lint_policy_definition(
        {"condition_rules": None},
        steps,
        active_roles={"EMPTY_ROLE"},
        active_users={"active_u1"},
        role_members_map={"EMPTY_ROLE": ["locked_u2"]},
    )

    by_code = {(i["code"], i["step_no"]): i["level"] for i in issues}
    assert by_code[("NON_CONTIGUOUS_STEPS", None)] == "error"
    assert by_code[("STEP_NO_APPROVERS", 1)] == "error"
    assert by_code[("STEP1_SENDBACK_PREVIOUS", 1)] == "warning"
    assert by_code[("INVALID_CONDITION", 3)] == "error"
    assert by_code[("ALL_MODE_SINGLE_APPROVER", 4)] == "warning"
    assert by_code[("USER_INACTIVE_OR_UNKNOWN", 4)] == "warning"

    role_issues = [i for i in issues if i["code"] == "ROLE_EMPTY_OR_UNKNOWN" and i["step_no"] == 3]
    assert len(role_issues) == 2
    assert {i["level"] for i in role_issues} == {"error", "warning"}


# ---------------------------------------------------------------------------
# 10. simulate_policy_flow
# ---------------------------------------------------------------------------


def test_simulate_policy_flow_run_skip_and_no_self_approve() -> None:
    policy = {
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"], "source_channels": []},
        "condition_rules": {"logic": "ALL", "rules": [{"field": "total_amount", "op": "GTE", "value": "10,000,000"}]},
        "maker_checker_mode": "NO_SELF_APPROVE",
    }
    steps = [
        {
            "step_no": 1,
            "step_name": "Kiểm soát chứng từ",
            "approver_type": "ROLE",
            "approver_refs": ["OPS_CHECK"],
            "approval_mode": "ANY_ONE",
            "skip_condition": None,
        },
        {
            "step_no": 2,
            "step_name": "Kế toán trưởng",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01"],
            "approval_mode": "ANY_ONE",
            "skip_condition": {
                "logic": "ALL",
                "rules": [
                    {"field": "total_amount", "op": "LT", "value": "50,000,000"},
                    {"field": "has_validation_warning", "op": "EQ", "value": False},
                ],
            },
        },
    ]
    role_map = {"OPS_CHECK": ["op_01", "checker_01"]}
    active = {"op_01", "checker_01", "ktt_01"}

    # Hóa đơn 30tr sạch lỗi -> kích hoạt, Cấp 1 chạy (chặn op_01), Cấp 2 tự động SKIP
    sim_small = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "INVOICE", "source_channel": "WEB_UI", "total_amount": Decimal("30000000"), "has_validation_warning": False},
        submitter_username="op_01",
        role_members_map=role_map,
        active_users=active,
        field_labels={"total_amount": "Tổng tiền thanh toán"},
    )
    assert sim_small["matched_scope"] is True
    assert sim_small["matched_condition"] is True
    assert sim_small["will_trigger"] is True
    assert sim_small["steps"][0]["sim_status"] == "WILL_RUN"
    assert sim_small["steps"][0]["eligible_approvers"] == ["checker_01"]
    assert sim_small["steps"][0]["blocked_approvers"] == ["op_01"]
    assert sim_small["steps"][1]["sim_status"] == "WILL_SKIP"
    assert "50.000.000" in sim_small["steps"][1]["skip_summary"]

    # Hóa đơn 5tr -> không thỏa điều kiện kích hoạt
    sim_unmatched = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "INVOICE", "total_amount": Decimal("5000000"), "has_validation_warning": False},
        submitter_username="op_01",
        role_members_map=role_map,
        active_users=active,
    )
    assert sim_unmatched["matched_scope"] is True
    assert sim_unmatched["matched_condition"] is False
    assert sim_unmatched["will_trigger"] is False


def test_simulate_policy_flow_strict_four_eyes_and_all_mode_conflict() -> None:
    policy = {
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"]},
        "condition_rules": None,
        "maker_checker_mode": "STRICT_FOUR_EYES",
    }
    steps = [
        {
            "step_no": 1,
            "step_name": "Cấp 1 duy nhất ktt_01",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01"],
            "approval_mode": "ANY_ONE",
        },
        {
            "step_no": 2,
            "step_name": "Cấp 2 lặp lại ktt_01",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01"],
            "approval_mode": "ANY_ONE",
        },
        {
            "step_no": 3,
            "step_name": "Cấp 3 chế độ ALL chứa submitter",
            "approver_type": "USERS",
            "approver_refs": ["op_01", "ceo_01"],
            "approval_mode": "ALL",
        },
    ]

    sim = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "INVOICE", "total_amount": Decimal("100000000")},
        submitter_username="op_01",
        role_members_map={},
        active_users={"op_01", "ktt_01", "ceo_01"},
    )
    assert sim["will_trigger"] is True
    assert sim["steps"][0]["sim_status"] == "WILL_RUN"
    assert sim["steps"][0]["eligible_approvers"] == ["ktt_01"]

    # Cấp 2 bị xung đột 4-Eyes vì ktt_01 là người duyệt duy nhất của Cấp 1
    assert sim["steps"][1]["sim_status"] == "MAKER_CHECKER_CONFLICT"
    assert sim["steps"][1]["eligible_approvers"] == []
    assert sim["steps"][1]["blocked_approvers"] == ["ktt_01"]

    # Cấp 3 chế độ ALL bị xung đột vì op_01 (submitter) nằm trong danh sách bắt buộc đồng thuận
    assert sim["steps"][2]["sim_status"] == "MAKER_CHECKER_CONFLICT"
    assert sim["steps"][2]["eligible_approvers"] == ["ceo_01"]
    assert sim["steps"][2]["blocked_approvers"] == ["op_01"]


def test_simulate_policy_flow_skipped_step_does_not_block_four_eyes_and_empty_skip_runs() -> None:
    policy = {
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"]},
        "condition_rules": None,
        "maker_checker_mode": "STRICT_FOUR_EYES",
    }
    # Cố ý truyền thứ tự step ngược [2, 1] để kiểm tra sort theo step_no
    steps = [
        {
            "step_no": 2,
            "step_name": "Cấp 2 dùng lại ktt_01",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01"],
            "approval_mode": "ANY_ONE",
            "skip_condition": {"logic": "ALL", "rules": []},  # Rỗng -> KHÔNG được skip
        },
        {
            "step_no": 1,
            "step_name": "Cấp 1 tự động skip",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01"],
            "approval_mode": "ANY_ONE",
            "skip_condition": {
                "logic": "ALL",
                "rules": [{"field": "total_amount", "op": "LT", "value": "50,000,000"}],
            },
        },
    ]

    sim = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "INVOICE", "total_amount": Decimal("20000000")},
        submitter_username="op_01",
        role_members_map={},
        active_users={"op_01", "ktt_01"},
    )
    assert [s["step_no"] for s in sim["steps"]] == [1, 2]
    assert sim["steps"][0]["sim_status"] == "WILL_SKIP"
    # Vì Cấp 1 bị skip nên ktt_01 không nằm trong prior_approvers -> Cấp 2 chạy bình thường
    assert sim["steps"][1]["sim_status"] == "WILL_RUN"
    assert sim["steps"][1]["eligible_approvers"] == ["ktt_01"]

    # Khác phạm vi -> matched_scope=False, will_trigger=False
    sim_other = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "PO", "total_amount": Decimal("20000000")},
        submitter_username="op_01",
        role_members_map={},
        active_users={"op_01", "ktt_01"},
    )
    assert sim_other["matched_scope"] is False
    assert sim_other["will_trigger"] is False


def test_lint_policy_definition_all_inactive_users_is_error_and_unary_valid() -> None:
    steps = [
        {
            "step_no": "1",
            "step_name": "Cấp 1",
            "approver_type": "USERS",
            "approver_refs": ["locked_only"],
            "approval_mode": "ANY_ONE",
            "skip_condition": {
                "logic": "ALL",
                "rules": [
                    {"field": "po_no", "op": "IS_EMPTY", "value": None},
                    {"field": "total_amount", "op": "GT", "value": "not-a-number"},
                ],
            },
        },
        {
            "step_no": "1",
            "step_name": "Cấp 1 trùng số",
            "approver_type": "USERS",
            "approver_refs": ["active_u1"],
            "approval_mode": "ANY_ONE",
        },
    ]
    issues = lint_policy_definition(
        {"condition_rules": {"logic": "ALL", "rules": [{"field": "doc_no", "op": "NOT_EMPTY"}]}},
        steps,
        active_roles=set(),
        active_users={"active_u1"},
    )
    assert any(i["code"] == "USER_INACTIVE_OR_UNKNOWN" and i["level"] == "error" and i["step_no"] == 1 for i in issues)
    assert any(i["code"] == "NON_CONTIGUOUS_STEPS" and i["level"] == "error" for i in issues)
    # Chỉ báo INVALID_CONDITION cho GT "not-a-number", không báo sai cho IS_EMPTY/NOT_EMPTY
    invalid_conds = [i for i in issues if i["code"] == "INVALID_CONDITION"]
    assert len(invalid_conds) == 1
    assert invalid_conds[0]["step_no"] == 1


# ---------------------------------------------------------------------------
# 11. Kiến trúc thuần (no SQLAlchemy, no eval, no float)
# ---------------------------------------------------------------------------


def test_approval_rules_module_is_pure_and_safe() -> None:
    src_path = Path(__file__).resolve().parents[2] / "app" / "engine" / "approval_rules.py"
    source = src_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("sqlalchemy")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("sqlalchemy")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in {"eval", "exec", "float"}
