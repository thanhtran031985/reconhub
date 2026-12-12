"""Pure Analytics Engine tổng hợp KPI, MTTR & phân bổ tiến độ Bug (Task 1010).

Tuân thủ WorkHub BR-14: chỉ tổng hợp theo quy trình/trạng thái/Team/ưu tiên/nguồn,
KHÔNG chấm điểm hoặc xếp hạng KPI cá nhân nhân viên.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from app.engine.bug_workflow import parse_date_opt


def _parse_dt_opt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def compute_bug_report_summary(
    tickets: Sequence[Mapping[str, Any]],
    *,
    teams: Sequence[Mapping[str, Any]] | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> dict[str, Any]:
    """Tổng hợp KPI vận hành và bảng phân bổ từ danh sách phiếu đã lọc qua ACL."""
    team_labels: dict[str, str] = {}
    for tm in teams or ():
        code = str(tm.get("code") or "").strip()
        if code:
            team_labels[code] = str(tm.get("label") or code)

    filtered: list[dict[str, Any]] = []
    for raw in tickets:
        item = dict(raw)
        if from_date is not None or to_date is not None:
            ref_d = parse_date_opt(item.get("due_date")) or parse_date_opt(item.get("created_at"))
            if ref_d is None:
                continue
            if from_date is not None and ref_d < from_date:
                continue
            if to_date is not None and ref_d > to_date:
                continue
        filtered.append(item)

    total = len(filtered)
    completed_cnt = 0
    overdue_cnt = 0
    mttr_samples: list[float] = []
    status_counts: dict[str, int] = {}
    prio_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    team_acc: dict[str, dict[str, Any]] = {}
    overdue_items: list[dict[str, Any]] = []

    for item in filtered:
        st = str(item.get("status") or "NEW").upper().strip()
        prio = str(item.get("priority") or "P3").upper().strip()
        src = str(item.get("source_type") or "USER_REPORT").upper().strip()
        tcode = str(item.get("team_code") or "UNASSIGNED").strip() or "UNASSIGNED"
        is_done = st in ("VERIFIED", "CLOSED")
        is_over = bool(item.get("is_overdue"))

        status_counts[st] = status_counts.get(st, 0) + 1
        prio_counts[prio] = prio_counts.get(prio, 0) + 1
        source_counts[src] = source_counts.get(src, 0) + 1

        if tcode not in team_acc:
            team_acc[tcode] = {
                "team_code": tcode,
                "team_label": "Chưa phân Team" if tcode == "UNASSIGNED" else team_labels.get(tcode, tcode),
                "total": 0,
                "completed": 0,
                "overdue": 0,
            }
        team_acc[tcode]["total"] += 1
        if is_done:
            completed_cnt += 1
            team_acc[tcode]["completed"] += 1
            c_dt = _parse_dt_opt(item.get("created_at"))
            done_dt = _parse_dt_opt(item.get("completed_at")) or _parse_dt_opt(item.get("updated_at"))
            if c_dt is not None and done_dt is not None and done_dt >= c_dt:
                mttr_samples.append((done_dt - c_dt).total_seconds() / 3600.0)
        if is_over:
            overdue_cnt += 1
            team_acc[tcode]["overdue"] += 1
            overdue_items.append(item)

    completion_pct = round(completed_cnt * 100.0 / total, 1) if total > 0 else 0.0
    avg_mttr = round(sum(mttr_samples) / len(mttr_samples), 1) if mttr_samples else 0.0

    overdue_items.sort(key=lambda r: (str(r.get("due_date") or "9999-12-31"), int(r.get("id") or 0)))
    by_team = sorted(team_acc.values(), key=lambda r: (-int(r["total"]), str(r["team_code"])))
    by_status = [{"status": k, "count": v} for k, v in sorted(status_counts.items())]
    by_priority = [{"priority": k, "count": v} for k, v in sorted(prio_counts.items())]
    by_source = [{"source": k, "count": v} for k, v in sorted(source_counts.items())]

    return {
        "kpi": {
            "total": total,
            "completed_cnt": completed_cnt,
            "completion_pct": completion_pct,
            "overdue_cnt": overdue_cnt,
            "avg_resolution_hours": avg_mttr,
        },
        "by_status": by_status,
        "by_team": by_team,
        "by_priority": by_priority,
        "by_source": by_source,
        "overdue_items": overdue_items[:50],
        "filtered_items": filtered,
    }
