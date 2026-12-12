"""Pure Bug SLA Reminder & Overdue Evaluator (Task 1009).

Không chứa SQLAlchemy hay I/O; xác định phiếu sắp đến hạn (cửa sổ cấu hình N ngày)
và phiếu quá hạn theo ngày hiện tại giờ Việt Nam.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from app.engine.bug_workflow import TERMINAL_STATUSES, parse_date_opt, today_vn

REMINDER_SETTING_KEY = "ops_bug_reminder_days_before"
DEFAULT_REMINDER_DAYS_BEFORE = 2


def parse_reminder_days(raw: str | int | None) -> int:
    """Đọc số ngày nhắc trước hạn từ cài đặt; fallback về mặc định 2 nếu không hợp lệ."""
    if raw is None or isinstance(raw, bool):
        return DEFAULT_REMINDER_DAYS_BEFORE
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_REMINDER_DAYS_BEFORE
    return max(0, min(60, val))


def evaluate_bug_sla_candidates(
    tickets: Sequence[Mapping[str, Any]],
    *,
    today: date | None = None,
    reminder_days_before: int = DEFAULT_REMINDER_DAYS_BEFORE,
) -> dict[str, list[dict[str, Any]]]:
    """Phân loại các phiếu active cần nhắc DUE_SOON hoặc cảnh báo OVERDUE."""
    ref_day = today or today_vn()
    window = max(0, int(reminder_days_before))
    due_soon: list[dict[str, Any]] = []
    overdue: list[dict[str, Any]] = []

    for row in tickets:
        st = str(row.get("status") or row.get("STATUS") or "").upper().strip()
        if st in TERMINAL_STATUSES:
            continue
        raw_due = row.get("due_date") if "due_date" in row else row.get("DUE_DATE")
        due_dt = parse_date_opt(raw_due)
        if due_dt is None:
            continue

        if due_dt < ref_day:
            overdue.append(
                {
                    **dict(row),
                    "due_date": due_dt.isoformat(),
                    "days_overdue": (ref_day - due_dt).days,
                }
            )
        elif ref_day <= due_dt <= ref_day + timedelta(days=window):
            due_soon.append(
                {
                    **dict(row),
                    "due_date": due_dt.isoformat(),
                    "days_left": (due_dt - ref_day).days,
                }
            )

    return {"due_soon": due_soon, "overdue": overdue}
