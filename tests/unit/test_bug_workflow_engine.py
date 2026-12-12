"""Unit tests Bước 1 (Task 1006) — Pure Engine app/engine/bug_workflow.py."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app.engine.bug_workflow import (
    ALLOWED_TRANSITIONS,
    BugWorkflowRuleError,
    detect_parent_cycle,
    is_overdue,
    validate_approver_assignee,
    validate_extension_dates,
    validate_transition,
)
from app.schemas.errors import ErrorCode


def test_allowed_transitions_matrix_valid_paths() -> None:
    assert "IN_PROGRESS" in ALLOWED_TRANSITIONS["NEW"]
    assert "BLOCKED" in ALLOWED_TRANSITIONS["TRIAGED"]
    assert "PENDING_APPROVAL" in ALLOWED_TRANSITIONS["IN_PROGRESS"]
    assert "VERIFIED" in ALLOWED_TRANSITIONS["PENDING_APPROVAL"]
    assert "CLOSED" in ALLOWED_TRANSITIONS["VERIFIED"]
    assert ALLOWED_TRANSITIONS["CLOSED"] == frozenset()
    assert ALLOWED_TRANSITIONS["CANCELLED"] == frozenset()

    validate_transition("NEW", "IN_PROGRESS")
    validate_transition("TRIAGED", "BLOCKED", blocked_reason="Chờ dữ liệu mẫu")
    validate_transition("BLOCKED", "IN_PROGRESS")
    validate_transition("IN_PROGRESS", "PENDING_APPROVAL", assignee_user_id=2, approver_user_id=3)
    validate_transition("PENDING_APPROVAL", "VERIFIED", assignee_user_id=2, approver_user_id=3)
    validate_transition("PENDING_APPROVAL", "IN_PROGRESS", reject_note="Vẫn lỗi khi lọc NULL")
    validate_transition("IN_PROGRESS", "CANCELLED", cancel_reason="Không còn tái hiện")
    validate_transition("VERIFIED", "CLOSED")


@pytest.mark.parametrize(
    ("from_st", "to_st", "kwargs", "expected_code"),
    [
        ("CLOSED", "IN_PROGRESS", {}, ErrorCode.OPS_INVALID_TRANSITION),
        ("CANCELLED", "NEW", {}, ErrorCode.OPS_INVALID_TRANSITION),
        ("NEW", "VERIFIED", {}, ErrorCode.OPS_INVALID_TRANSITION),
        ("VERIFIED", "IN_PROGRESS", {}, ErrorCode.OPS_INVALID_TRANSITION),
        ("IN_PROGRESS", "BLOCKED", {"blocked_reason": "   "}, ErrorCode.VALIDATION_ERROR),
        ("PENDING_APPROVAL", "IN_PROGRESS", {"reject_note": ""}, ErrorCode.VALIDATION_ERROR),
        ("TRIAGED", "CANCELLED", {"cancel_reason": None}, ErrorCode.VALIDATION_ERROR),
        (
            "IN_PROGRESS",
            "PENDING_APPROVAL",
            {"assignee_user_id": 5, "approver_user_id": 5},
            ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN,
        ),
        (
            "IN_PROGRESS",
            "PENDING_APPROVAL",
            {"assignee_user_id": 5, "approver_user_id": None},
            ErrorCode.VALIDATION_ERROR,
        ),
    ],
)
def test_validate_transition_rejects_invalid_and_missing_reasons(
    from_st: str, to_st: str, kwargs: dict[str, object], expected_code: ErrorCode
) -> None:
    with pytest.raises(BugWorkflowRuleError) as exc:
        validate_transition(from_st, to_st, **kwargs)  # type: ignore[arg-type]
    assert exc.value.code == expected_code


def test_anti_self_approval_helper() -> None:
    validate_approver_assignee(2, 3)
    validate_approver_assignee(None, 3)
    validate_approver_assignee(2, None)
    with pytest.raises(BugWorkflowRuleError) as exc:
        validate_approver_assignee(7, 7)
    assert exc.value.code == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN


def test_is_overdue_respects_terminal_statuses_and_vn_date() -> None:
    today = date(2026, 12, 12)
    assert is_overdue(date(2026, 12, 11), "IN_PROGRESS", today=today) is True
    assert is_overdue(date(2026, 12, 12), "IN_PROGRESS", today=today) is False
    assert is_overdue(date(2026, 12, 13), "NEW", today=today) is False
    assert is_overdue(datetime(2026, 12, 10, 15, 0), "BLOCKED", today=today) is True
    assert is_overdue("2026-12-01", "PENDING_APPROVAL", today=today) is True
    assert is_overdue(None, "IN_PROGRESS", today=today) is False
    # Terminal statuses are never overdue even if past due
    for done_st in ("VERIFIED", "CLOSED", "CANCELLED"):
        assert is_overdue(date(2026, 1, 1), done_st, today=today) is False


def test_detect_parent_cycle_and_max_depth() -> None:
    # Hợp lệ: root (0 tổ tiên) -> con cấp 5 (4 tổ tiên)
    detect_parent_cycle(10, [])
    detect_parent_cycle(10, [9, 8, 7, 6], max_depth=5)

    # Vượt quá 5 cấp (5 tổ tiên -> tạo cấp 6)
    with pytest.raises(BugWorkflowRuleError) as exc_depth:
        detect_parent_cycle(10, [9, 8, 7, 6, 5], max_depth=5)
    assert exc_depth.value.code == ErrorCode.OPS_PARENT_CYCLE_DETECTED

    # Self-cycle hoặc cycle A -> B -> A
    with pytest.raises(BugWorkflowRuleError) as exc_self:
        detect_parent_cycle(10, [10], max_depth=5)
    assert exc_self.value.code == ErrorCode.OPS_PARENT_CYCLE_DETECTED

    with pytest.raises(BugWorkflowRuleError) as exc_loop:
        detect_parent_cycle(10, [11, 12, 10], max_depth=5)
    assert exc_loop.value.code == ErrorCode.OPS_PARENT_CYCLE_DETECTED


def test_validate_extension_dates() -> None:
    validate_extension_dates(date(2026, 12, 12), date(2026, 12, 15))
    with pytest.raises(BugWorkflowRuleError) as exc_none:
        validate_extension_dates(None, date(2026, 12, 15))
    assert exc_none.value.code == ErrorCode.VALIDATION_ERROR

    with pytest.raises(BugWorkflowRuleError) as exc_le:
        validate_extension_dates(date(2026, 12, 15), date(2026, 12, 15))
    assert exc_le.value.code == ErrorCode.VALIDATION_ERROR
