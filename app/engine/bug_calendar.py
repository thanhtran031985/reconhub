"""Pure Monthly Calendar Grid & Ticket Badge Engine (Task 1009).

Toàn bộ hàm là hàm thuần, không I/O hay truy cập DB, tái sử dụng chung cho mọi
màn hình lịch deadline 7 cột T2–CN theo chuẩn ngày Việt Nam.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from app.engine.bug_workflow import parse_date_opt, today_vn


def build_month_grid(year: int, month: int, *, today: date | None = None) -> dict[str, Any]:
    """Sinh ma trận lịch tháng 7 cột (T2..CN), hỗ trợ tháng 6 tuần và 29/02 năm nhuận."""
    ref_today = today or today_vn()
    cal = calendar.Calendar(firstweekday=0)
    raw_weeks = cal.monthdatescalendar(int(year), int(month))
    weeks: list[list[dict[str, Any]]] = []
    for wk in raw_weeks:
        row: list[dict[str, Any]] = []
        for d in wk:
            row.append(
                {
                    "date": d,
                    "iso": d.isoformat(),
                    "day": d.day,
                    "in_month": d.month == int(month),
                    "is_today": d == ref_today,
                }
            )
        weeks.append(row)

    last_day = calendar.monthrange(int(year), int(month))[1]
    month_start = date(int(year), int(month), 1)
    month_end = date(int(year), int(month), last_day)
    grid_start = weeks[0][0]["date"]
    grid_end = weeks[-1][-1]["date"]

    prev_y, prev_m = (int(year) - 1, 12) if int(month) == 1 else (int(year), int(month) - 1)
    next_y, next_m = (int(year) + 1, 1) if int(month) == 12 else (int(year), int(month) + 1)

    return {
        "year": int(year),
        "month": int(month),
        "label": f"Tháng {int(month):02d}/{int(year)}",
        "weeks": weeks,
        "month_start": month_start,
        "month_end": month_end,
        "grid_start": grid_start,
        "grid_end": grid_end,
        "prev_ym": (prev_y, prev_m),
        "next_ym": (next_y, next_m),
    }


def summarize_month_calendar(
    tickets: Sequence[Mapping[str, Any]],
    year: int,
    month: int,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Gắn badge START/DUE/SAME_DAY lên lưới lịch và đếm phiếu mỗi tháng tối đa 1 lần."""
    grid = build_month_grid(year, month, today=today)
    m_start: date = grid["month_start"]
    m_end: date = grid["month_end"]
    g_start: date = grid["grid_start"]
    g_end: date = grid["grid_end"]

    events_by_date: dict[str, list[dict[str, Any]]] = {}
    status_counts: dict[str, int] = {"ALL": 0}
    seen_month_ids: set[int] = set()

    for raw in tickets:
        tid = int(raw["id"])
        st = str(raw.get("status") or "NEW")
        s_dt = parse_date_opt(raw.get("start_date"))
        d_dt = parse_date_opt(raw.get("due_date"))
        if s_dt is None and d_dt is None:
            continue

        in_month = False
        if s_dt is not None and m_start <= s_dt <= m_end:
            in_month = True
        if d_dt is not None and m_start <= d_dt <= m_end:
            in_month = True
        if in_month and tid not in seen_month_ids:
            seen_month_ids.add(tid)
            status_counts["ALL"] += 1
            status_counts[st] = status_counts.get(st, 0) + 1

        base_info = {
            "ticket_id": tid,
            "ticket_code": str(raw.get("ticket_code") or f"INC-{tid}"),
            "title": str(raw.get("title") or "(Không có tiêu đề)"),
            "status": st,
            "priority": str(raw.get("priority") or "P3"),
            "ticket_kind": str(raw.get("ticket_kind") or "BUG"),
            "team_code": raw.get("team_code"),
            "assignee_username": raw.get("assignee_username"),
            "is_overdue": bool(raw.get("is_overdue")),
        }

        if s_dt is not None and d_dt is not None and s_dt == d_dt:
            if g_start <= s_dt <= g_end:
                events_by_date.setdefault(s_dt.isoformat(), []).append({**base_info, "kind": "SAME_DAY"})
            continue

        if s_dt is not None and g_start <= s_dt <= g_end:
            events_by_date.setdefault(s_dt.isoformat(), []).append({**base_info, "kind": "START"})
        if d_dt is not None and g_start <= d_dt <= g_end:
            events_by_date.setdefault(d_dt.isoformat(), []).append({**base_info, "kind": "DUE"})

    return {
        **grid,
        "events_by_date": events_by_date,
        "status_counts": status_counts,
        "month_ticket_count": len(seen_month_ids),
    }
