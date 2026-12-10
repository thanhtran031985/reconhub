"""Unit tests cho Pure SLA Engine, 1-hop Delegation, Quorum & ISSUE Rule Engine (Task 133 — Bước 2)."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.engine.approval_rules import (
    ISSUE_DYNAMIC_FIELDS,
    build_issue_eval_context,
    compute_issue_snapshot_sha256,
    describe_condition_group,
    evaluate_condition_group,
    extract_dynamic_fields_for_entity,
    lint_policy_definition,
    resolve_step_approver_details,
    resolve_step_eligible_approvers,
    simulate_policy_flow,
)
from app.engine.approval_sla import (
    BusinessHoursConfig,
    classify_sla_urgency,
    compute_sla_due_at,
    detect_delegation_cycle,
    is_delegation_active,
    parse_business_hours_config,
    resolve_delegated_approvers,
)
from app.schemas.ocr import DEFAULT_OCR_DOC_TYPES

# ---------------------------------------------------------------------------
# 1. BusinessHoursConfig & parse_business_hours_config
# ---------------------------------------------------------------------------


def test_parse_business_hours_config_defaults_and_custom_json() -> None:
    default_cfg = parse_business_hours_config(None)
    assert default_cfg.workdays == (0, 1, 2, 3, 4)
    assert (default_cfg.start_hour, default_cfg.start_minute) == (8, 0)
    assert (default_cfg.end_hour, default_cfg.end_minute) == (17, 30)
    assert default_cfg.holidays == frozenset()
    assert default_cfg.tz_offset_hours == 7

    # Shorthand HH:MM + chuỗi ngày lễ + thứ 7 làm việc
    custom = parse_business_hours_config(
        {
            "workdays": [0, 1, 2, 3, 4, 5],
            "start": "08:30",
            "end": "17:00",
            "holidays": ["2026-04-30", " 2026-05-01 "],
            "tz_offset_hours": 7,
        }
    )
    assert custom.workdays == (0, 1, 2, 3, 4, 5)
    assert (custom.start_hour, custom.start_minute) == (8, 30)
    assert (custom.end_hour, custom.end_minute) == (17, 0)
    assert custom.holidays == frozenset({"2026-04-30", "2026-05-01"})

    # Khung giờ không hợp lệ (end <= start) phải rơi về mặc định an toàn
    bad_window = parse_business_hours_config(
        {"start_hour": 18, "start_minute": 0, "end_hour": 9, "end_minute": 0}
    )
    assert (bad_window.start_hour, bad_window.start_minute) == (8, 0)
    assert (bad_window.end_hour, bad_window.end_minute) == (17, 30)


# ---------------------------------------------------------------------------
# 2. compute_sla_due_at (WALL_CLOCK & BUSINESS_HOURS)
# ---------------------------------------------------------------------------


def test_compute_sla_due_at_wall_clock_and_invalid_hours() -> None:
    start_utc = datetime(2026, 4, 17, 9, 0, 0)  # 16:00 VN Thứ 6
    assert compute_sla_due_at(start_utc, None) is None
    assert compute_sla_due_at(start_utc, 0) is None
    assert compute_sla_due_at(start_utc, -4) is None

    due = compute_sla_due_at(start_utc, 8, "WALL_CLOCK")
    assert due == datetime(2026, 4, 17, 17, 0, 0)
    assert due is not None and due.tzinfo is None

    # Nhận đầu vào tz-aware (+07:00) và trả naive UTC
    vn_tz = timezone(timedelta(hours=7))
    start_vn_aware = datetime(2026, 4, 17, 16, 0, 0, tzinfo=vn_tz)
    assert compute_sla_due_at(start_vn_aware, 8, "WALL_CLOCK") == datetime(2026, 4, 17, 17, 0, 0)


def test_compute_sla_due_at_business_hours_edge_cases_weekend_and_holiday() -> None:
    cfg = BusinessHoursConfig()  # T2–T6, 08:00–17:30 VN (UTC+7)

    # 1. Trong cùng ngày làm việc: T2 09:00 VN (02:00 UTC) + 4h -> T2 13:00 VN (06:00 UTC)
    mon_09_vn_utc = datetime(2026, 4, 13, 2, 0, 0)
    assert compute_sla_due_at(mon_09_vn_utc, 4, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 13, 6, 0, 0
    )

    # 2. Bắt đầu trước giờ làm việc: T2 06:30 VN (23:30 Chủ nhật UTC) + 2h -> T2 10:00 VN (03:00 UTC)
    mon_0630_vn_utc = datetime(2026, 4, 12, 23, 30, 0)
    assert compute_sla_due_at(mon_0630_vn_utc, 2, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 13, 3, 0, 0
    )

    # 3. Bắt đầu sau giờ làm việc: T2 18:00 VN (11:00 UTC) + 3h -> T3 11:00 VN (04:00 UTC)
    mon_1800_vn_utc = datetime(2026, 4, 13, 11, 0, 0)
    assert compute_sla_due_at(mon_1800_vn_utc, 3, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 14, 4, 0, 0
    )

    # 4. Vắt qua cuối tuần: T6 16:00 VN (09:00 UTC) + 4h
    #    T6 còn 1h30 (đến 17:30), nghỉ T7/CN, T2 08:00 + 2h30 = T2 10:30 VN (03:30 UTC)
    fri_1600_vn_utc = datetime(2026, 4, 17, 9, 0, 0)
    assert compute_sla_due_at(fri_1600_vn_utc, 4, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 20, 3, 30, 0
    )

    # 5. Bắt đầu vào Thứ 7 10:00 VN (03:00 UTC) + 2h -> T2 10:00 VN (03:00 UTC)
    sat_1000_vn_utc = datetime(2026, 4, 18, 3, 0, 0)
    assert compute_sla_due_at(sat_1000_vn_utc, 2, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 20, 3, 0, 0
    )

    # 6. Vắt qua ngày lễ Thứ 2 (2026-04-20): T6 16:00 VN + 4h -> Thứ 3 10:30 VN (03:30 UTC)
    cfg_holiday = BusinessHoursConfig(holidays=frozenset({"2026-04-20"}))
    assert compute_sla_due_at(fri_1600_vn_utc, 4, "BUSINESS_HOURS", business_cfg=cfg_holiday) == datetime(
        2026, 4, 21, 3, 30, 0
    )

    # 7. Tròn 2 ngày hành chính (19h = 2 * 9h30m): T2 08:00 VN + 19h -> T3 17:30 VN (10:30 UTC)
    mon_0800_vn_utc = datetime(2026, 4, 13, 1, 0, 0)
    assert compute_sla_due_at(mon_0800_vn_utc, 19, "BUSINESS_HOURS", business_cfg=cfg) == datetime(
        2026, 4, 14, 10, 30, 0
    )


# ---------------------------------------------------------------------------
# 3. classify_sla_urgency
# ---------------------------------------------------------------------------


def test_classify_sla_urgency_none_on_track_warning_and_breached() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)

    # NONE
    res_none = classify_sla_urgency(None, now_utc=now)
    assert res_none["status"] == "NONE"
    assert res_none["remaining_seconds"] is None
    assert "!" not in res_none["label"]

    # ON_TRACK: còn 6 giờ 15 phút
    due_ok = now + timedelta(hours=6, minutes=15)
    res_ok = classify_sla_urgency(
        due_ok,
        now_utc=now,
        started_at=now - timedelta(hours=2),
        remind_before_minutes=60,
    )
    assert res_ok["status"] == "ON_TRACK"
    assert res_ok["remaining_seconds"] == 6 * 3600 + 15 * 60
    assert res_ok["label"] == "Còn 6 giờ 15 phút"

    # WARNING do ngưỡng remind_before_minutes: còn 40 phút (remind=60)
    due_warn_remind = now + timedelta(minutes=40)
    res_warn_remind = classify_sla_urgency(
        due_warn_remind,
        now_utc=now,
        remind_before_minutes=60,
    )
    assert res_warn_remind["status"] == "WARNING"
    assert res_warn_remind["remaining_seconds"] == 40 * 60
    assert res_warn_remind["label"] == "Sắp quá hạn · còn 40 phút"

    # WARNING do tỷ lệ còn <= 25% tổng thời lượng (started 7h trước, còn 1h / tổng 8h = 12.5%)
    due_warn_pct = now + timedelta(hours=1)
    res_warn_pct = classify_sla_urgency(
        due_warn_pct,
        now_utc=now,
        started_at=now - timedelta(hours=7),
    )
    assert res_warn_pct["status"] == "WARNING"
    assert res_warn_pct["label"] == "Sắp quá hạn · còn 1 giờ"

    # Đúng biên 25% -> WARNING; trên biên 25% -> ON_TRACK
    assert (
        classify_sla_urgency(
            now + timedelta(hours=2),
            now_utc=now,
            started_at=now - timedelta(hours=6),
        )["status"]
        == "WARNING"
    )
    assert (
        classify_sla_urgency(
            now + timedelta(hours=2, seconds=1),
            now_utc=now,
            started_at=now - timedelta(hours=6),
        )["status"]
        == "ON_TRACK"
    )

    # Định dạng nhiều ngày
    res_days = classify_sla_urgency(now + timedelta(days=2, hours=5), now_utc=now)
    assert res_days["status"] == "ON_TRACK"
    assert res_days["label"] == "Còn 2 ngày 5 giờ"

    # BREACHED: quá hạn 2 giờ 10 phút
    due_past = now - timedelta(hours=2, minutes=10)
    res_breached = classify_sla_urgency(due_past, now_utc=now)
    assert res_breached["status"] == "BREACHED"
    assert res_breached["remaining_seconds"] == -(2 * 3600 + 10 * 60)
    assert res_breached["label"] == "Quá hạn 2 giờ 10 phút"

    # BREACHED đúng mốc bằng 0
    res_exact = classify_sla_urgency(now, now_utc=now)
    assert res_exact["status"] == "BREACHED"
    assert res_exact["remaining_seconds"] == 0
    assert "Quá hạn" in res_exact["label"]


# ---------------------------------------------------------------------------
# 4. is_delegation_active
# ---------------------------------------------------------------------------


def test_is_delegation_active_window_entity_and_policy_filters() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)
    base_del: dict[str, Any] = {
        "from_username": "ktt_01",
        "to_username": "ktt_02",
        "entity_type": "OCR_DOC",
        "policy_id": 12,
        "valid_from": "2026-04-17T08:00:00",
        "valid_to": "2026-04-17T18:00:00",
        "is_active": "Y",
    }

    assert is_delegation_active(base_del, now_utc=now, entity_type="ocr_doc", policy_id=12) is True
    # Đúng hai đầu mút valid_from và valid_to đều hợp lệ
    assert (
        is_delegation_active(base_del, now_utc=datetime(2026, 4, 17, 8, 0, 0), entity_type="OCR_DOC", policy_id=12)
        is True
    )
    assert (
        is_delegation_active(base_del, now_utc=datetime(2026, 4, 17, 18, 0, 0), entity_type="OCR_DOC", policy_id=12)
        is True
    )

    # Ngoài khoảng thời gian hoặc đã tắt
    assert (
        is_delegation_active(base_del, now_utc=datetime(2026, 4, 17, 7, 59, 59), entity_type="OCR_DOC", policy_id=12)
        is False
    )
    assert (
        is_delegation_active(base_del, now_utc=datetime(2026, 4, 17, 18, 0, 1), entity_type="OCR_DOC", policy_id=12)
        is False
    )
    assert (
        is_delegation_active({**base_del, "is_active": "N"}, now_utc=now, entity_type="OCR_DOC", policy_id=12)
        is False
    )

    # Sai phân hệ hoặc sai policy_id
    assert is_delegation_active(base_del, now_utc=now, entity_type="ISSUE", policy_id=12) is False
    assert is_delegation_active(base_del, now_utc=now, entity_type="OCR_DOC", policy_id=99) is False
    assert is_delegation_active(base_del, now_utc=now, entity_type="OCR_DOC", policy_id=None) is False

    # Wildcard "*" và policy_id=None khớp mọi phân hệ & quy trình
    wildcard_del = {**base_del, "entity_type": "*", "policy_id": None, "is_active": True}
    assert is_delegation_active(wildcard_del, now_utc=now, entity_type="ISSUE", policy_id=99) is True


# ---------------------------------------------------------------------------
# 5. detect_delegation_cycle (1-hop & chống vòng lặp)
# ---------------------------------------------------------------------------


def test_detect_delegation_cycle_blocks_self_reverse_and_chaining() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)
    active = [
        {
            "from_username": "user_b",
            "to_username": "user_c",
            "is_active": "Y",
            "valid_from": now - timedelta(days=1),
            "valid_to": now + timedelta(days=1),
        },
        {
            "from_username": "user_expired",
            "to_username": "user_a",
            "is_active": "Y",
            "valid_from": now - timedelta(days=5),
            "valid_to": now - timedelta(days=1),
        },
    ]

    # 1. Tự ủy quyền
    err_self = detect_delegation_cycle("user_a", "USER_A", active, now_utc=now)
    assert err_self is not None and "chính mình" in err_self and "!" not in err_self

    # 2. Vòng lặp ngược (user_c -> user_b khi user_b -> user_c đang bật)
    err_rev = detect_delegation_cycle("user_c", "user_b", active, now_utc=now)
    assert err_rev is not None and "vòng lặp" in err_rev.casefold()

    # 3. Bắc cầu chiều đi (user_a -> user_b khi user_b -> user_c đang bật)
    err_chain_out = detect_delegation_cycle("user_a", "user_b", active, now_utc=now)
    assert err_chain_out is not None and "bắc cầu" in err_chain_out.casefold()

    # 4. Bắc cầu chiều đến (user_c -> user_d khi user_b -> user_c đang bật)
    err_chain_in = detect_delegation_cycle("user_c", "user_d", active, now_utc=now)
    assert err_chain_in is not None and "bắc cầu" in err_chain_in.casefold()

    # 5. Hợp lệ: nhiều người cùng ủy quyền trực tiếp cho 1 người (fan-in: user_a -> user_c)
    assert detect_delegation_cycle("user_a", "user_c", active, now_utc=now) is None

    # 6. Hợp lệ: ủy quyền đã hết hạn (user_expired -> user_a) không chặn user_a -> user_d
    assert detect_delegation_cycle("user_a", "user_d", active, now_utc=now) is None


# ---------------------------------------------------------------------------
# 6. resolve_delegated_approvers (1-hop + Maker–Checker Guard)
# ---------------------------------------------------------------------------


def test_resolve_delegated_approvers_happy_path_and_maker_checker_guard() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)
    delegations = [
        {
            "from_username": "ktt_01",
            "to_username": "deputy_01",
            "entity_type": "OCR_DOC",
            "policy_id": None,
            "valid_from": now - timedelta(hours=2),
            "valid_to": now + timedelta(days=2),
            "reason": "Nghỉ phép năm",
            "is_active": "Y",
        },
        {
            "from_username": "ktt_02",
            "to_username": "submitter_01",  # Sẽ bị chặn bởi Maker–Checker
            "entity_type": "*",
            "policy_id": None,
            "valid_from": now - timedelta(hours=2),
            "valid_to": now + timedelta(days=2),
            "reason": "Đi công tác",
            "is_active": "Y",
        },
        {
            "from_username": "ktt_01",
            "to_username": "locked_user",  # Không nằm trong active_users -> bỏ qua
            "entity_type": "*",
            "policy_id": None,
            "valid_from": now - timedelta(hours=2),
            "valid_to": now + timedelta(days=2),
            "reason": "Tài khoản khóa",
            "is_active": "Y",
        },
    ]
    active_users = {"ktt_01", "ktt_02", "deputy_01", "submitter_01"}

    res = resolve_delegated_approvers(
        ["ktt_01", "ktt_02"],
        delegations,
        active_users=active_users,
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=5,
        blocked_users={"submitter_01"},
    )

    # deputy_01 được bổ sung; ktt_01 và ktt_02 vẫn giữ quyền nếu quay lại sớm; submitter_01 bị chặn
    assert res["effective_approvers"] == ["deputy_01", "ktt_01", "ktt_02"]
    assert res["delegated_from_map"] == {"deputy_01": "ktt_01"}
    assert res["delegation_pairs"] == [
        {"from_username": "ktt_01", "to_username": "deputy_01", "reason": "Nghỉ phép năm"}
    ]
    assert len(res["blocked_delegations"]) == 1
    assert res["blocked_delegations"][0]["from_username"] == "ktt_02"
    assert res["blocked_delegations"][0]["to_username"] == "submitter_01"

    # Khi bản thân người duyệt gốc bị chặn Maker–Checker (là submitter), cả người gốc lẫn người nhận ủy quyền đều bị chặn
    res_orig_blocked = resolve_delegated_approvers(
        ["ktt_01"],
        delegations,
        active_users=active_users,
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=5,
        blocked_users={"ktt_01"},
    )
    assert res_orig_blocked["effective_approvers"] == []
    assert res_orig_blocked["delegated_from_map"] == {}
    assert res_orig_blocked["delegation_pairs"] == []
    assert res_orig_blocked["blocked_delegations"] == [
        {
            "from_username": "ktt_01",
            "to_username": "deputy_01",
            "reason": "Người ủy quyền bị chặn theo quy tắc Maker-Checker",
        }
    ]


def test_resolve_delegated_approvers_blocks_inactive_and_strict_four_eyes_in_simulate() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)
    delegations = [
        {
            "from_username": "ktt_inactive",
            "to_username": "deputy_01",
            "entity_type": "*",
            "policy_id": None,
            "valid_from": now - timedelta(hours=1),
            "valid_to": now + timedelta(days=2),
            "reason": "Tài khoản đã khóa",
            "is_active": "Y",
        },
        {
            "from_username": "director_01",
            "to_username": "deputy_02",
            "entity_type": "OCR_DOC",
            "policy_id": 50,
            "valid_from": now - timedelta(hours=1),
            "valid_to": now + timedelta(days=2),
            "reason": "Đi công tác",
            "is_active": "Y",
        },
    ]

    # 1. Người duyệt gốc không nằm trong active_users -> KHÔNG được phép rò rỉ quyền qua ủy quyền
    res_inactive = resolve_delegated_approvers(
        ["ktt_inactive"],
        delegations,
        active_users={"deputy_01"},
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=50,
    )
    assert res_inactive["effective_approvers"] == []
    assert res_inactive["delegated_from_map"] == {}
    assert res_inactive["delegation_pairs"] == []

    # 2. simulate_policy_flow: khi submitter (director_01) bị chặn Maker–Checker, ủy quyền director_01 -> deputy_02
    #    PHẢI bị chặn (deputy_02 không phải submitter nhưng không được nhận quyền duyệt thay từ người bị chặn)
    policy = {
        "id": 50,
        "entity_type": "OCR_DOC",
        "scope_filter": {"doc_type_codes": ["INVOICE"]},
        "condition_rules": None,
        "maker_checker_mode": "STRICT_FOUR_EYES",
    }
    steps = [
        {
            "step_no": 1,
            "step_name": "Cấp 1 gán director_01 có ủy quyền deputy_02",
            "approver_type": "USERS",
            "approver_refs": ["director_01"],
            "approval_mode": "ANY_ONE",
        },
    ]
    sim_self = simulate_policy_flow(
        policy,
        steps,
        {"doc_type_code": "INVOICE"},
        submitter_username="director_01",
        role_members_map={},
        active_users={"op_01", "director_01", "deputy_02"},
        active_delegations=delegations,
        now_utc=now,
    )
    assert sim_self["steps"][0]["sim_status"] == "MAKER_CHECKER_CONFLICT"
    assert sim_self["steps"][0]["eligible_approvers"] == []
    assert sim_self["steps"][0]["blocked_delegations"] == [
        {
            "from_username": "director_01",
            "to_username": "deputy_02",
            "reason": "Người ủy quyền bị chặn theo quy tắc Maker-Checker",
        }
    ]

    # 3. STRICT_FOUR_EYES prior_approvers: director_01 đã duyệt cấp trước -> cấp sau chặn cả director_01 và deputy_02
    step2_details = resolve_step_approver_details(
        steps[0],
        {},
        {"op_01", "director_01", "deputy_02"},
        maker_checker_mode="STRICT_FOUR_EYES",
        submitter_username="op_01",
        prior_approvers={"director_01"},
        active_delegations=delegations,
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=50,
    )
    assert step2_details["eligible_approvers"] == []
    assert step2_details["blocked_approvers"] == ["director_01"]
    assert step2_details["blocked_delegations"] == [
        {
            "from_username": "director_01",
            "to_username": "deputy_02",
            "reason": "Người ủy quyền bị chặn theo quy tắc Maker-Checker",
        }
    ]


# ---------------------------------------------------------------------------
# 7. ISSUE Dynamic Fields, Eval Context & Snapshot SHA-256
# ---------------------------------------------------------------------------


def test_issue_dynamic_fields_context_and_snapshot_sha256() -> None:
    # extract_dynamic_fields_for_entity phân nhánh đúng theo entity_type
    issue_fields = extract_dynamic_fields_for_entity("ISSUE")
    assert len(issue_fields) == len(ISSUE_DYNAMIC_FIELDS)
    by_key = {f["key"]: f for f in issue_fields}
    assert by_key["abs_diff_amount"]["type"] == "decimal"
    assert by_key["diff_amount"]["type"] == "decimal"
    assert by_key["has_assignee"]["type"] == "bool"
    for expected_key in (
        "status",
        "reason_code",
        "template_code",
        "profile_code",
        "abs_diff_amount",
        "diff_amount",
        "has_assignee",
        "key_text",
    ):
        assert expected_key in by_key

    ocr_fields = extract_dynamic_fields_for_entity("OCR_DOC", DEFAULT_OCR_DOC_TYPES, ["INVOICE"])
    assert any(f["key"] == "total_amount" for f in ocr_fields)
    assert extract_dynamic_fields_for_entity("UNKNOWN_ENTITY") == []

    # build_issue_eval_context dùng Decimal thuần và tự tính abs_diff_amount
    issue_row: dict[str, Any] = {
        "id": 42,
        "status": "in_progress",
        "reason_code": "timing_diff",
        "assignee_id": 7,
        "note": "Chênh lệch thời điểm ghi nhận",
        "profile_code": "p_main",
        "key_hash": "abc123",
        "key_text": "HD-2026-001",
    }
    ctx = build_issue_eval_context(issue_row, template_code="dtp_hoa_don", diff_amount="-25,500,000.50")
    assert ctx["status"] == "IN_PROGRESS"
    assert ctx["reason_code"] == "TIMING_DIFF"
    assert ctx["template_code"] == "DTP_HOA_DON"
    assert ctx["profile_code"] == "P_MAIN"
    assert ctx["diff_amount"] == Decimal("-25500000.50")
    assert ctx["abs_diff_amount"] == Decimal("25500000.50")
    assert ctx["has_assignee"] is True
    assert ctx["key_text"] == "HD-2026-001"

    cond = {
        "logic": "ALL",
        "rules": [
            {"field": "abs_diff_amount", "op": "GTE", "value": "20,000,000"},
            {"field": "has_assignee", "op": "EQ", "value": True},
        ],
    }
    assert evaluate_condition_group(cond, ctx) is True
    desc = describe_condition_group(cond)
    assert "Giá trị chênh lệch tuyệt đối >= 20.000.000" in desc
    assert "Đã phân công xử lý = Có" in desc

    # compute_issue_snapshot_sha256 ổn định canonical (chữ hoa/thường & khoảng trắng)
    issue_upper = {
        "ID": 42,
        "STATUS": " IN_PROGRESS ",
        "REASON_CODE": "TIMING_DIFF",
        "ASSIGNEE_ID": 7,
        "NOTE": "  Chênh lệch thời điểm ghi nhận ",
        "PROFILE_CODE": "P_MAIN",
        "KEY_HASH": "abc123",
    }
    hash_a = compute_issue_snapshot_sha256(issue_row)
    hash_b = compute_issue_snapshot_sha256(issue_upper)
    assert len(hash_a) == 64
    assert hash_a == hash_b
    assert compute_issue_snapshot_sha256({**issue_row, "note": "Ghi chú khác"}) != hash_a


# ---------------------------------------------------------------------------
# 8. resolve_step_approver_details & escalated_refs
# ---------------------------------------------------------------------------


def test_resolve_step_approver_details_with_delegation_and_escalation() -> None:
    now = datetime(2026, 4, 17, 10, 0, 0)
    step = {"approver_type": "ROLE", "approver_refs": ["KTT"]}
    role_map = {"KTT": ["ktt_01"], "ADMIN": ["admin_01"]}
    active_users = {"ktt_01", "deputy_01", "admin_01", "ceo_01", "op_01"}
    delegations = [
        {
            "from_username": "ktt_01",
            "to_username": "deputy_01",
            "entity_type": "OCR_DOC",
            "policy_id": 10,
            "valid_from": now - timedelta(hours=1),
            "valid_to": now + timedelta(hours=5),
            "reason": "Nghỉ phép",
            "is_active": True,
        }
    ]

    details = resolve_step_approver_details(
        step,
        role_map,
        active_users,
        maker_checker_mode="NO_SELF_APPROVE",
        submitter_username="op_01",
        active_delegations=delegations,
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=10,
        escalated_refs=["ADMIN", "ceo_01"],
    )
    assert details["base_approvers"] == ["ktt_01", "admin_01", "ceo_01"]
    assert details["eligible_approvers"] == ["ktt_01", "admin_01", "ceo_01", "deputy_01"]
    assert details["delegated_from_map"] == {"deputy_01": "ktt_01"}
    assert len(details["delegation_pairs"]) == 1
    assert details["blocked_delegations"] == []

    # Backward-compatible tuple helper trả cùng kết quả
    elig, blk = resolve_step_eligible_approvers(
        step,
        role_map,
        active_users,
        maker_checker_mode="NO_SELF_APPROVE",
        submitter_username="admin_01",
        active_delegations=delegations,
        now_utc=now,
        entity_type="OCR_DOC",
        policy_id=10,
        escalated_refs=["ADMIN"],
    )
    assert elig == ["ktt_01", "deputy_01"]
    assert blk == ["admin_01"]


# ---------------------------------------------------------------------------
# 9. lint_policy_definition (QUORUM & SLA / Escalation)
# ---------------------------------------------------------------------------


def test_lint_policy_definition_quorum_sla_and_escalation_rules() -> None:
    steps = [
        {
            "step_no": 1,
            "step_name": "Cấp 1 Quorum vượt số người",
            "approver_type": "USERS",
            "approver_refs": ["u1", "u2"],
            "approval_mode": "QUORUM",
            "quorum_count": 3,  # QUORUM_EXCEEDS_APPROVERS
            "sla_hours": None,
            "escalation_action": "WARN_ONLY",  # ESCALATION_WITHOUT_SLA
        },
        {
            "step_no": 2,
            "step_name": "Cấp 2 Escalate rỗng & Remind quá SLA",
            "approver_type": "ROLE",
            "approver_refs": ["KTT"],
            "approval_mode": "ANY_ONE",
            "sla_hours": 2,
            "remind_before_minutes": 120,  # SLA_REMIND_EXCEEDS_SLA (120 >= 2*60)
            "escalation_action": "ESCALATE_TO",
            "escalate_to_type": "USERS",
            "escalate_to_refs": ["locked_admin"],  # ESCALATE_TARGET_EMPTY
        },
        {
            "step_no": 3,
            "step_name": "Cấp 3 Quorum = 0 & Escalate chưa nhập ref",
            "approver_type": "USERS",
            "approver_refs": ["u1", "u2"],
            "approval_mode": "QUORUM",
            "quorum_count": 0,  # INVALID_QUORUM
            "sla_hours": 4,
            "escalation_action": "ESCALATE_TO",
            "escalate_to_type": "ROLE",
            "escalate_to_refs": [],  # ESCALATE_TARGET_EMPTY
        },
    ]

    issues = lint_policy_definition(
        {"condition_rules": None},
        steps,
        active_roles={"KTT", "ADMIN"},
        active_users={"u1", "u2", "ktt_01", "admin_01"},
        role_members_map={"KTT": ["ktt_01"], "ADMIN": ["admin_01"]},
    )
    by_code = {(i["code"], i["step_no"]): i["level"] for i in issues}
    assert by_code[("QUORUM_EXCEEDS_APPROVERS", 1)] == "error"
    assert by_code[("ESCALATION_WITHOUT_SLA", 1)] == "error"
    assert by_code[("SLA_REMIND_EXCEEDS_SLA", 2)] == "warning"
    assert by_code[("ESCALATE_TARGET_EMPTY", 2)] == "error"
    assert by_code[("INVALID_QUORUM", 3)] == "error"
    assert by_code[("ESCALATE_TARGET_EMPTY", 3)] == "error"

    # Cấu hình GĐ2 hợp lệ phải sạch 0 lỗi
    clean_steps = [
        {
            "step_no": 1,
            "step_name": "Cấp 1 Quorum 2/3 có SLA & Leo thang ADMIN",
            "approver_type": "USERS",
            "approver_refs": ["u1", "u2", "ktt_01"],
            "approval_mode": "QUORUM",
            "quorum_count": 2,
            "allow_bulk": True,
            "sla_hours": 8,
            "sla_calendar_mode": "BUSINESS_HOURS",
            "remind_before_minutes": 60,
            "escalation_action": "ESCALATE_TO",
            "escalate_to_type": "ROLE",
            "escalate_to_refs": ["ADMIN"],
        }
    ]
    clean_issues = lint_policy_definition(
        {"condition_rules": None},
        clean_steps,
        active_roles={"ADMIN"},
        active_users={"u1", "u2", "ktt_01", "admin_01"},
        role_members_map={"ADMIN": ["admin_01"]},
    )
    assert clean_issues == []


# ---------------------------------------------------------------------------
# 10. simulate_policy_flow (SLA + Delegation + Quorum + ISSUE)
# ---------------------------------------------------------------------------


def test_simulate_policy_flow_includes_sla_delegation_quorum_and_issue_entity() -> None:
    fri_1600_vn_utc = datetime(2026, 4, 17, 9, 0, 0)
    policy = {
        "id": 77,
        "entity_type": "ISSUE",
        "scope_filter": {},
        "condition_rules": {
            "logic": "ALL",
            "rules": [{"field": "abs_diff_amount", "op": "GTE", "value": "20,000,000"}],
        },
        "maker_checker_mode": "NO_SELF_APPROVE",
    }
    steps = [
        {
            "step_no": 1,
            "step_name": "Tổ trưởng xử lý chênh lệch",
            "approver_type": "USERS",
            "approver_refs": ["lead_01", "lead_02"],
            "approval_mode": "QUORUM",
            "quorum_count": 2,
            "allow_bulk": False,
            "sla_hours": 4,
            "sla_calendar_mode": "BUSINESS_HOURS",
            "escalation_action": "ESCALATE_TO",
            "escalate_to_refs": ["ADMIN"],
        },
        {
            "step_no": 2,
            "step_name": "Phê duyệt lãnh đạo",
            "approver_type": "USERS",
            "approver_refs": ["director_01"],
            "approval_mode": "ANY_ONE",
            "allow_bulk": True,
            "sla_hours": 12,
            "sla_calendar_mode": "WALL_CLOCK",
            "escalation_action": "WARN_ONLY",
        },
    ]
    delegations: list[dict[str, Any]] = [
        {
            "from_username": "lead_01",
            "to_username": "lead_deputy",
            "entity_type": "ISSUE",
            "policy_id": 77,
            "valid_from": fri_1600_vn_utc - timedelta(hours=1),
            "valid_to": fri_1600_vn_utc + timedelta(days=3),
            "reason": "Nghỉ phép",
            "is_active": "Y",
        },
        {
            "from_username": "director_01",
            "to_username": "op_01",  # Trùng submitter -> phải bị chặn Maker–Checker
            "entity_type": "*",
            "policy_id": None,
            "valid_from": fri_1600_vn_utc - timedelta(hours=1),
            "valid_to": fri_1600_vn_utc + timedelta(days=3),
            "reason": "Ủy quyền nhầm người trình",
            "is_active": "Y",
        },
    ]

    issue_ctx = build_issue_eval_context(
        {"status": "OPEN", "reason_code": "AMOUNT_DIFF", "assignee_id": 5},
        template_code="DTP_HD",
        diff_amount="-35,000,000",
    )
    sim = simulate_policy_flow(
        policy,
        steps,
        issue_ctx,
        submitter_username="op_01",
        role_members_map={"ADMIN": ["admin_01"]},
        active_users={"op_01", "lead_01", "lead_02", "lead_deputy", "director_01", "admin_01"},
        active_delegations=delegations,
        now_utc=fri_1600_vn_utc,
        business_cfg=BusinessHoursConfig(),
    )

    assert sim["matched_scope"] is True
    assert sim["matched_condition"] is True
    assert sim["will_trigger"] is True

    s1 = sim["steps"][0]
    assert s1["sim_status"] == "WILL_RUN"
    assert s1["quorum_count"] == 2
    assert s1["allow_bulk"] is False
    assert s1["sla_hours"] == 4
    assert s1["sla_calendar_mode"] == "BUSINESS_HOURS"
    # T6 16:00 VN + 4h hành chính -> T2 10:30 VN (03:30 UTC)
    assert s1["predicted_due_at"] == "2026-04-20T03:30:00"
    assert s1["escalation_action"] == "ESCALATE_TO"
    assert s1["escalate_to_refs"] == ["ADMIN"]
    assert "lead_deputy" in s1["eligible_approvers"]
    assert s1["delegation_pairs"] == [
        {"from_username": "lead_01", "to_username": "lead_deputy", "reason": "Nghỉ phép"}
    ]
    assert s1["blocked_delegations"] == []

    s2 = sim["steps"][1]
    assert s2["sim_status"] == "WILL_RUN"
    assert s2["allow_bulk"] is True
    assert s2["predicted_due_at"] == "2026-04-17T21:00:00"
    assert s2["eligible_approvers"] == ["director_01"]
    assert s2["delegation_pairs"] == []
    assert len(s2["blocked_delegations"]) == 1
    assert s2["blocked_delegations"][0]["to_username"] == "op_01"


# ---------------------------------------------------------------------------
# 11. Purity AST Check (no SQLAlchemy, no eval/exec/float)
# ---------------------------------------------------------------------------


def test_approval_sla_and_rules_modules_are_pure_and_safe() -> None:
    root = Path(__file__).resolve().parents[2]
    for rel in ("app/engine/approval_sla.py", "app/engine/approval_rules.py"):
        source = (root / rel).read_text(encoding="utf-8")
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
