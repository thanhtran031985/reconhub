"""Pure Rule Engine cho Luồng Bug & Giao việc (Tasks 1006–1010).

Toàn bộ hàm trong module này là hàm thuần:
- Không import SQLAlchemy, không truy cập DB hay I/O.
- Dùng múi giờ ``Asia/Ho_Chi_Minh`` cho đánh giá hạn xử lý (overdue / due soon).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.schemas.errors import ErrorCode


def _resolve_vn_tz() -> tzinfo:
    try:
        return ZoneInfo("Asia/Ho_Chi_Minh")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")


VN_TZ: tzinfo = _resolve_vn_tz()

TERMINAL_STATUSES: frozenset[str] = frozenset({"VERIFIED", "CLOSED", "CANCELLED"})
IMMUTABLE_STATUSES: frozenset[str] = frozenset({"VERIFIED", "CLOSED", "CANCELLED"})

# Bảng chuyển trạng thái chuẩn gắn với CheckConstraint DB ck_ops_tkt_status
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "NEW": frozenset({"TRIAGED", "IN_PROGRESS", "BLOCKED", "CANCELLED"}),
    "TRIAGED": frozenset({"IN_PROGRESS", "BLOCKED", "CANCELLED"}),
    "IN_PROGRESS": frozenset({"BLOCKED", "PENDING_APPROVAL", "VERIFIED", "CANCELLED"}),
    "BLOCKED": frozenset({"IN_PROGRESS", "PENDING_APPROVAL", "CANCELLED"}),
    "FIXED": frozenset({"PENDING_APPROVAL", "VERIFIED", "IN_PROGRESS"}),
    "PENDING_APPROVAL": frozenset({"VERIFIED", "IN_PROGRESS", "CANCELLED"}),
    "VERIFIED": frozenset({"CLOSED"}),
    "CLOSED": frozenset(),
    "CANCELLED": frozenset(),
}


class BugWorkflowRuleError(ValueError):
    """Lỗi nghiệp vụ thuần mang ErrorCode chuẩn để service chuyển sang ServiceError."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def today_vn() -> date:
    """Ngày hiện tại theo múi giờ Việt Nam (Asia/Ho_Chi_Minh)."""
    return datetime.now(VN_TZ).date()


def parse_date_opt(value: date | datetime | str | None) -> date | None:
    """Chuyển an toàn date / datetime / chuỗi ISO thành ``date``."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def validate_approver_assignee(assignee_user_id: int | None, approver_user_id: int | None) -> None:
    """Cấm Assignee và Approver là cùng một người."""
    if assignee_user_id is not None and approver_user_id is not None:
        if int(assignee_user_id) == int(approver_user_id):
            raise BugWorkflowRuleError(
                ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN,
                "Người xử lý và Người duyệt nghiệm thu không được là cùng một người.",
            )


def allowed_next_statuses(current_status: str) -> tuple[str, ...]:
    """Trả các trạng thái hợp lệ tiếp theo từ trạng thái hiện tại."""
    return tuple(sorted(ALLOWED_TRANSITIONS.get(str(current_status or "").upper(), frozenset())))


def validate_transition(
    from_status: str,
    to_status: str,
    *,
    assignee_user_id: int | None = None,
    approver_user_id: int | None = None,
    blocked_reason: str | None = None,
    reject_note: str | None = None,
    cancel_reason: str | None = None,
) -> None:
    """Kiểm tra tính hợp lệ khi chuyển trạng thái phiếu theo State Machine chặt."""
    src = str(from_status or "").upper()
    dst = str(to_status or "").upper()
    allowed = ALLOWED_TRANSITIONS.get(src)
    if allowed is None or dst not in allowed:
        raise BugWorkflowRuleError(
            ErrorCode.OPS_INVALID_TRANSITION,
            f"Không thể chuyển trạng thái từ {src} sang {dst}.",
        )

    if dst == "BLOCKED" and not str(blocked_reason or "").strip():
        raise BugWorkflowRuleError(
            ErrorCode.VALIDATION_ERROR,
            "Vui lòng nhập lý do bị chặn khi chuyển sang trạng thái BLOCKED.",
        )

    if src == "PENDING_APPROVAL" and dst == "IN_PROGRESS" and not str(reject_note or "").strip():
        raise BugWorkflowRuleError(
            ErrorCode.VALIDATION_ERROR,
            "Vui lòng nhập lý do trả lại khi từ chối nghiệm thu.",
        )

    if dst == "CANCELLED" and not str(cancel_reason or "").strip():
        raise BugWorkflowRuleError(
            ErrorCode.VALIDATION_ERROR,
            "Vui lòng nhập lý do hủy phiếu.",
        )

    if src == "IN_PROGRESS" and dst == "VERIFIED":
        if (
            assignee_user_id is None
            or approver_user_id is None
            or int(assignee_user_id) != int(approver_user_id)
        ):
            raise BugWorkflowRuleError(
                ErrorCode.OPS_INVALID_TRANSITION,
                "Cần gửi qua bước Chờ duyệt khi Người xử lý và Người duyệt là hai người khác nhau.",
            )

    if dst == "PENDING_APPROVAL":
        if approver_user_id is None:
            raise BugWorkflowRuleError(
                ErrorCode.VALIDATION_ERROR,
                "Cần chỉ định Người duyệt trước khi gửi nghiệm thu.",
            )
        validate_approver_assignee(assignee_user_id, approver_user_id)

    if src == "PENDING_APPROVAL" and dst == "VERIFIED":
        validate_approver_assignee(assignee_user_id, approver_user_id)


def compute_parent_progress_from_children(children: Sequence[Mapping[str, Any]]) -> int | None:
    """Tính % tiến độ việc cha bằng trung bình cộng % các việc con chưa bị hủy (loại CANCELLED)."""
    active = [
        c
        for c in children
        if str(c.get("STATUS") or c.get("status") or "").upper() != "CANCELLED"
    ]
    if not active:
        return None
    total = 0
    for c in active:
        raw_pct = c.get("PROGRESS_PCT") if "PROGRESS_PCT" in c else c.get("progress_pct")
        total += int(raw_pct or 0)
    return max(0, min(100, round(total / len(active))))


def is_overdue(
    due_date: date | datetime | str | None,
    status: str,
    *,
    today: date | None = None,
) -> bool:
    """Kiểm tra quá hạn theo giờ VN; phiếu đã hoàn tất/đóng/hủy không bao giờ quá hạn."""
    if str(status or "").upper() in TERMINAL_STATUSES:
        return False
    parsed = parse_date_opt(due_date)
    if parsed is None:
        return False
    ref_day = today or today_vn()
    return parsed < ref_day


def is_due_soon(
    due_date: date | datetime | str | None,
    status: str,
    *,
    days_ahead: int = 2,
    today: date | None = None,
) -> bool:
    """Phiếu chưa kết thúc và sắp đến hạn trong vòng ``days_ahead`` ngày (tính cả hôm nay)."""
    if str(status or "").upper() in TERMINAL_STATUSES:
        return False
    parsed = parse_date_opt(due_date)
    if parsed is None:
        return False
    ref_day = today or today_vn()
    return ref_day <= parsed <= (ref_day + timedelta(days=max(0, int(days_ahead))))


def detect_parent_cycle(
    candidate_id: int | None,
    parent_chain: Sequence[int],
    *,
    max_depth: int = 5,
) -> None:
    """Chặn vòng lặp cha-con và giới hạn độ sâu tối đa ``max_depth`` cấp (root = cấp 1)."""
    seen: set[int] = set()
    for pid in parent_chain:
        pid_int = int(pid)
        if candidate_id is not None and pid_int == int(candidate_id):
            raise BugWorkflowRuleError(
                ErrorCode.OPS_PARENT_CYCLE_DETECTED,
                "Không thể tạo liên kết vòng lặp giữa công việc cha và sub-task.",
            )
        if pid_int in seen:
            raise BugWorkflowRuleError(
                ErrorCode.OPS_PARENT_CYCLE_DETECTED,
                "Phát hiện vòng lặp trong cây phân cấp công việc.",
            )
        seen.add(pid_int)

    # Cây có tối đa max_depth cấp: root có 0 tổ tiên (cấp 1), cấp N có N-1 tổ tiên.
    # Khi node mới có số tổ tiên >= max_depth thì node mới nằm ở cấp >= max_depth + 1.
    if len(parent_chain) >= int(max_depth):
        raise BugWorkflowRuleError(
            ErrorCode.OPS_PARENT_CYCLE_DETECTED,
            f"Chỉ cho phép phân cấp sub-task tối đa {max_depth} cấp.",
        )


def validate_extension_dates(old_due_date: date | None, requested_due_date: date) -> None:
    """Ngày xin gia hạn phải lớn hơn hạn xử lý hiện tại."""
    if old_due_date is None:
        raise BugWorkflowRuleError(
            ErrorCode.VALIDATION_ERROR,
            "Phiếu chưa có hạn xử lý để gửi yêu cầu gia hạn.",
        )
    if requested_due_date <= old_due_date:
        raise BugWorkflowRuleError(
            ErrorCode.VALIDATION_ERROR,
            "Ngày hạn đề xuất phải lớn hơn ngày hạn hiện tại.",
        )
