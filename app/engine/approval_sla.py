"""Pure SLA Calendar, Urgency Classifier & 1-hop Delegation Engine (Task 133).

Toàn bộ hàm trong module này là hàm thuần 100%:
- Không import SQLAlchemy, không truy cập DB hay I/O.
- Không dùng ``eval()``, ``exec()`` hay ``float()``; mọi tính toán thời gian dùng
  ``datetime`` / ``timedelta`` và số nguyên chính xác.
- Mọi mốc thời gian vào/ra chuẩn hóa về naive UTC (đồng bộ ``utc_now_naive()``
  của ReconHub), riêng chế độ ``BUSINESS_HOURS`` quy đổi theo múi giờ cấu hình
  (mặc định Việt Nam UTC+7).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app.core.time import utc_now_naive

_DEFAULT_WORKDAYS: tuple[int, ...] = (0, 1, 2, 3, 4)  # Thứ 2 .. Thứ 6
_DEFAULT_START_HOUR: int = 8
_DEFAULT_START_MINUTE: int = 0
_DEFAULT_END_HOUR: int = 17
_DEFAULT_END_MINUTE: int = 30
_DEFAULT_TZ_OFFSET_HOURS: int = 7
_MAX_CALENDAR_SCAN_DAYS: int = 3660  # Chặn vòng lặp vô hạn nếu cấu hình ngày lễ bất thường


@dataclass(frozen=True)
class BusinessHoursConfig:
    """Cấu hình khung giờ làm việc hành chính cho chế độ SLA ``BUSINESS_HOURS``."""

    workdays: tuple[int, ...] = _DEFAULT_WORKDAYS
    start_hour: int = _DEFAULT_START_HOUR
    start_minute: int = _DEFAULT_START_MINUTE
    end_hour: int = _DEFAULT_END_HOUR
    end_minute: int = _DEFAULT_END_MINUTE
    holidays: frozenset[str] = frozenset()
    tz_offset_hours: int = _DEFAULT_TZ_OFFSET_HOURS


# ---------------------------------------------------------------------------
# Internal pure helpers
# ---------------------------------------------------------------------------


def _get_ci(data: Mapping[str, Any], lower_key: str, upper_key: str | None = None, default: Any = None) -> Any:
    if lower_key in data:
        return data[lower_key]
    if upper_key and upper_key in data:
        return data[upper_key]
    return default


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_truthy_active(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        return value.strip().upper() in {"Y", "TRUE", "1", "YES"}
    return False


def _to_naive_utc(value: Any) -> datetime | None:
    """Chuẩn hóa ``datetime`` (naive UTC hoặc tz-aware) / chuỗi ISO về naive UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        norm = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        try:
            parsed = datetime.fromisoformat(norm)
        except ValueError:
            return None
        if parsed.tzinfo is not None:
            return parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    return None


def _parse_hhmm(raw: Any) -> tuple[int, int] | None:
    if not isinstance(raw, str):
        return None
    parts = raw.strip().split(":")
    if len(parts) != 2:
        return None
    hh = _safe_int(parts[0])
    mm = _safe_int(parts[1])
    if hh is None or mm is None:
        return None
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return hh, mm
    return None


def _delta_seconds(delta: timedelta) -> int:
    """Chuyển ``timedelta`` sang số nguyên giây chính xác (không dùng ``float``)."""
    return delta.days * 86400 + delta.seconds


def _format_duration_vi(total_seconds: int) -> str:
    """Định dạng thời lượng ngắn gọn bằng tiếng Việt (không emoji, không dấu chấm than)."""
    secs = abs(int(total_seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60

    if days > 0:
        if hours > 0:
            return f"{days} ngày {hours} giờ"
        return f"{days} ngày"
    if hours > 0:
        if minutes > 0:
            return f"{hours} giờ {minutes} phút"
        return f"{hours} giờ"
    if minutes > 0:
        return f"{minutes} phút"
    return "dưới 1 phút"


def _is_workday(day: date, workdays_set: set[int], holidays: frozenset[str]) -> bool:
    return day.weekday() in workdays_set and day.isoformat() not in holidays


# ---------------------------------------------------------------------------
# 1. Business Hours Config Parser
# ---------------------------------------------------------------------------


def parse_business_hours_config(
    raw: Mapping[str, Any] | BusinessHoursConfig | None,
) -> BusinessHoursConfig:
    """Phân tích cấu hình khung giờ làm việc từ ``RECON_APP_SETTING`` / dict JSON."""
    if raw is None:
        return BusinessHoursConfig()
    if isinstance(raw, BusinessHoursConfig):
        return raw

    # Workdays
    raw_workdays = raw.get("workdays")
    parsed_days: list[int] = []
    if isinstance(raw_workdays, str):
        for part in raw_workdays.split(","):
            val = _safe_int(part.strip())
            if val is not None and 0 <= val <= 6:
                parsed_days.append(val)
    elif isinstance(raw_workdays, (list, tuple, set, frozenset)):
        for item in raw_workdays:
            val = _safe_int(item)
            if val is not None and 0 <= val <= 6:
                parsed_days.append(val)
    workdays = tuple(sorted(set(parsed_days))) if parsed_days else _DEFAULT_WORKDAYS

    # Start / End HH:MM (hỗ trợ cả start_hour/start_minute và shorthand start="08:00")
    sh = _safe_int(raw.get("start_hour"))
    sm = _safe_int(raw.get("start_minute"))
    if sh is None:
        hhmm = _parse_hhmm(raw.get("start"))
        if hhmm is not None:
            sh, sm = hhmm
    start_hour = sh if sh is not None and 0 <= sh <= 23 else _DEFAULT_START_HOUR
    start_minute = sm if sm is not None and 0 <= sm <= 59 else _DEFAULT_START_MINUTE

    eh = _safe_int(raw.get("end_hour"))
    em = _safe_int(raw.get("end_minute"))
    if eh is None:
        hhmm_end = _parse_hhmm(raw.get("end"))
        if hhmm_end is not None:
            eh, em = hhmm_end
    end_hour = eh if eh is not None and 0 <= eh <= 23 else _DEFAULT_END_HOUR
    end_minute = em if em is not None and 0 <= em <= 59 else _DEFAULT_END_MINUTE

    if (end_hour * 60 + end_minute) <= (start_hour * 60 + start_minute):
        start_hour, start_minute = _DEFAULT_START_HOUR, _DEFAULT_START_MINUTE
        end_hour, end_minute = _DEFAULT_END_HOUR, _DEFAULT_END_MINUTE

    # Holidays (YYYY-MM-DD)
    raw_holidays = raw.get("holidays")
    holiday_items: set[str] = set()
    if isinstance(raw_holidays, str):
        for part in raw_holidays.split(","):
            token = part.strip()
            if token:
                holiday_items.add(token)
    elif isinstance(raw_holidays, (list, tuple, set, frozenset)):
        for item in raw_holidays:
            token = str(item or "").strip()
            if token:
                holiday_items.add(token)

    tz_raw = _safe_int(raw.get("tz_offset_hours"))
    tz_offset = tz_raw if tz_raw is not None and -12 <= tz_raw <= 14 else _DEFAULT_TZ_OFFSET_HOURS

    return BusinessHoursConfig(
        workdays=workdays,
        start_hour=start_hour,
        start_minute=start_minute,
        end_hour=end_hour,
        end_minute=end_minute,
        holidays=frozenset(holiday_items),
        tz_offset_hours=tz_offset,
    )


# ---------------------------------------------------------------------------
# 2. SLA Due Time Calculation (WALL_CLOCK & BUSINESS_HOURS)
# ---------------------------------------------------------------------------


def compute_sla_due_at(
    started_at: datetime,
    sla_hours: int | None,
    calendar_mode: str = "WALL_CLOCK",
    *,
    business_cfg: BusinessHoursConfig | None = None,
) -> datetime | None:
    """Tính mốc hạn SLA (naive UTC) theo chế độ ``WALL_CLOCK`` hoặc ``BUSINESS_HOURS``."""
    if sla_hours is None or sla_hours <= 0:
        return None

    start_utc = _to_naive_utc(started_at)
    if start_utc is None:
        return None

    mode = str(calendar_mode or "WALL_CLOCK").strip().upper()
    if mode != "BUSINESS_HOURS":
        return start_utc + timedelta(hours=int(sla_hours))

    cfg = business_cfg or BusinessHoursConfig()
    workdays_set = {d for d in cfg.workdays if 0 <= d <= 6} or set(_DEFAULT_WORKDAYS)

    start_h, start_m = cfg.start_hour, cfg.start_minute
    end_h, end_m = cfg.end_hour, cfg.end_minute
    if (
        not (0 <= start_h <= 23 and 0 <= start_m <= 59 and 0 <= end_h <= 23 and 0 <= end_m <= 59)
        or (end_h * 60 + end_m) <= (start_h * 60 + start_m)
    ):
        start_h, start_m = _DEFAULT_START_HOUR, _DEFAULT_START_MINUTE
        end_h, end_m = _DEFAULT_END_HOUR, _DEFAULT_END_MINUTE

    tz_delta = timedelta(hours=cfg.tz_offset_hours)
    cur_local = start_utc + tz_delta
    remaining = timedelta(hours=int(sla_hours))

    days_scanned = 0
    while remaining > timedelta(0):
        if days_scanned >= _MAX_CALENDAR_SCAN_DAYS:
            return start_utc + timedelta(hours=int(sla_hours))

        cur_day = cur_local.date()
        if not _is_workday(cur_day, workdays_set, cfg.holidays):
            next_day = cur_day + timedelta(days=1)
            cur_local = datetime(next_day.year, next_day.month, next_day.day, start_h, start_m)
            days_scanned += 1
            continue

        day_start = datetime(cur_day.year, cur_day.month, cur_day.day, start_h, start_m)
        day_end = datetime(cur_day.year, cur_day.month, cur_day.day, end_h, end_m)

        if cur_local < day_start:
            cur_local = day_start
        if cur_local >= day_end:
            next_day = cur_day + timedelta(days=1)
            cur_local = datetime(next_day.year, next_day.month, next_day.day, start_h, start_m)
            days_scanned += 1
            continue

        avail = day_end - cur_local
        if remaining <= avail:
            cur_local = cur_local + remaining
            remaining = timedelta(0)
            break

        remaining -= avail
        next_day = cur_day + timedelta(days=1)
        cur_local = datetime(next_day.year, next_day.month, next_day.day, start_h, start_m)
        days_scanned += 1

    return cur_local - tz_delta


# ---------------------------------------------------------------------------
# 3. SLA Urgency Classifier
# ---------------------------------------------------------------------------


def classify_sla_urgency(
    due_at: datetime | None,
    *,
    now_utc: datetime | None = None,
    started_at: datetime | None = None,
    remind_before_minutes: int | None = None,
) -> dict[str, Any]:
    """Phân loại trạng thái SLA: ``NONE`` | ``ON_TRACK`` | ``WARNING`` | ``BREACHED``."""
    if due_at is None:
        return {
            "status": "NONE",
            "remaining_seconds": None,
            "label": "Không giới hạn SLA",
        }

    due_utc = _to_naive_utc(due_at)
    if due_utc is None:
        return {
            "status": "NONE",
            "remaining_seconds": None,
            "label": "Không giới hạn SLA",
        }

    now = _to_naive_utc(now_utc) if now_utc is not None else utc_now_naive()
    if now is None:
        now = utc_now_naive()

    if now >= due_utc:
        overdue_seconds = _delta_seconds(now - due_utc)
        return {
            "status": "BREACHED",
            "remaining_seconds": -overdue_seconds,
            "label": f"Quá hạn {_format_duration_vi(overdue_seconds)}",
        }

    remaining_seconds = _delta_seconds(due_utc - now)
    is_warning = False

    if remind_before_minutes is not None and remind_before_minutes > 0:
        if remaining_seconds <= int(remind_before_minutes) * 60:
            is_warning = True

    if not is_warning and started_at is not None:
        start_utc = _to_naive_utc(started_at)
        if start_utc is not None and due_utc > start_utc:
            total_seconds = _delta_seconds(due_utc - start_utc)
            if remaining_seconds * 4 <= total_seconds:
                is_warning = True

    if is_warning:
        return {
            "status": "WARNING",
            "remaining_seconds": remaining_seconds,
            "label": f"Sắp quá hạn · còn {_format_duration_vi(remaining_seconds)}",
        }

    return {
        "status": "ON_TRACK",
        "remaining_seconds": remaining_seconds,
        "label": f"Còn {_format_duration_vi(remaining_seconds)}",
    }


# ---------------------------------------------------------------------------
# 4. Delegation Active Window & Scope Check
# ---------------------------------------------------------------------------


def is_delegation_active(
    delegation: Mapping[str, Any],
    *,
    now_utc: datetime,
    entity_type: str | None = None,
    policy_id: int | None = None,
) -> bool:
    """Kiểm tra bản ghi ủy quyền có đang hiệu lực tại ``now_utc`` và khớp phạm vi hay không."""
    if not _is_truthy_active(_get_ci(delegation, "is_active", "IS_ACTIVE", False)):
        return False

    now = _to_naive_utc(now_utc)
    valid_from = _to_naive_utc(_get_ci(delegation, "valid_from", "VALID_FROM"))
    valid_to = _to_naive_utc(_get_ci(delegation, "valid_to", "VALID_TO"))
    if now is None or valid_from is None or valid_to is None:
        return False
    if not (valid_from <= now <= valid_to):
        return False

    del_entity = str(_get_ci(delegation, "entity_type", "ENTITY_TYPE", "*") or "*").strip().upper()
    if entity_type is not None and del_entity != "*":
        target_entity = str(entity_type).strip().upper()
        if target_entity and del_entity != target_entity:
            return False

    del_policy_id = _safe_int(_get_ci(delegation, "policy_id", "POLICY_ID"))
    if del_policy_id is not None:
        if policy_id is None or int(policy_id) != del_policy_id:
            return False

    return True


# ---------------------------------------------------------------------------
# 5. Delegation 1-hop & Cycle Detection
# ---------------------------------------------------------------------------


def detect_delegation_cycle(
    from_username: str,
    to_username: str,
    active_delegations: Sequence[Mapping[str, Any]],
    *,
    now_utc: datetime | None = None,
) -> str | None:
    """Chặn tự ủy quyền, vòng lặp ngược (A <-> B) và ủy quyền bắc cầu nhiều tầng (A -> B -> C)."""
    frm = str(from_username or "").strip()
    to = str(to_username or "").strip()
    if not frm or not to:
        return "Thiếu thông tin người ủy quyền hoặc người nhận ủy quyền."

    frm_cf = frm.casefold()
    to_cf = to.casefold()
    if frm_cf == to_cf:
        return "Không thể tự ủy quyền phê duyệt cho chính mình."

    now = _to_naive_utc(now_utc) if now_utc is not None else None

    for item in active_delegations:
        if not _is_truthy_active(_get_ci(item, "is_active", "IS_ACTIVE", True)):
            continue
        if now is not None:
            vf = _to_naive_utc(_get_ci(item, "valid_from", "VALID_FROM"))
            vt = _to_naive_utc(_get_ci(item, "valid_to", "VALID_TO"))
            if vf is not None and vt is not None:
                if not (vf <= now <= vt):
                    continue
            elif vt is not None and vt < now:
                continue
            elif vf is not None and vf > now:
                continue

        d_from = str(_get_ci(item, "from_username", "FROM_USERNAME", "") or "").strip()
        d_to = str(_get_ci(item, "to_username", "TO_USERNAME", "") or "").strip()
        if not d_from or not d_to:
            continue

        d_from_cf = d_from.casefold()
        d_to_cf = d_to.casefold()

        # Vòng lặp trực tiếp to -> from
        if d_from_cf == to_cf and d_to_cf == frm_cf:
            return (
                f"Phát hiện vòng lặp ủy quyền giữa '{frm}' và '{to}' "
                f"(người nhận hiện đang ủy quyền ngược lại)."
            )

        # Bắc cầu chiều đi: from -> to -> X
        if d_from_cf == to_cf:
            return (
                f"Không hỗ trợ ủy quyền bắc cầu nhiều tầng: "
                f"'{to}' hiện đang ủy quyền phê duyệt cho '{d_to}'."
            )

        # Bắc cầu chiều đến: Y -> from -> to
        if d_to_cf == frm_cf:
            return (
                f"Không hỗ trợ ủy quyền bắc cầu nhiều tầng: "
                f"'{d_from}' hiện đang ủy quyền phê duyệt cho '{frm}'."
            )

    return None


# ---------------------------------------------------------------------------
# 6. 1-hop Direct Delegation Resolution with Maker–Checker Guard
# ---------------------------------------------------------------------------


def resolve_delegated_approvers(
    base_approvers: Sequence[str],
    active_delegations: Sequence[Mapping[str, Any]],
    *,
    active_users: set[str],
    now_utc: datetime,
    entity_type: str | None = None,
    policy_id: int | None = None,
    blocked_users: set[str] | None = None,
) -> dict[str, Any]:
    """Giải quyết danh sách người duyệt hiệu lực theo ủy quyền trực tiếp 1 tầng có chặn Maker–Checker."""
    blocked_folded = {
        str(u).strip().casefold() for u in (blocked_users or set()) if str(u or "").strip()
    }

    cleaned_base: list[str] = []
    base_folded: set[str] = set()
    for raw_u in base_approvers:
        u = str(raw_u or "").strip()
        if not u:
            continue
        u_cf = u.casefold()
        if u_cf not in base_folded:
            base_folded.add(u_cf)
            cleaned_base.append(u)

    # Nhóm ủy quyền đang hiệu lực theo from_username (casefold)
    by_from: dict[str, list[Mapping[str, Any]]] = {}
    for item in active_delegations:
        if not is_delegation_active(item, now_utc=now_utc, entity_type=entity_type, policy_id=policy_id):
            continue
        d_from = str(_get_ci(item, "from_username", "FROM_USERNAME", "") or "").strip()
        d_to = str(_get_ci(item, "to_username", "TO_USERNAME", "") or "").strip()
        if not d_from or not d_to or d_from.casefold() == d_to.casefold():
            continue
        by_from.setdefault(d_from.casefold(), []).append(item)

    effective_set: set[str] = set()
    delegated_from_map: dict[str, str] = {}
    delegation_pairs: list[dict[str, str]] = []
    blocked_delegations: list[dict[str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    seen_blocked_pairs: set[tuple[str, str]] = set()

    for u in cleaned_base:
        u_cf = u.casefold()
        if u not in active_users:
            continue

        if u_cf not in blocked_folded:
            effective_set.add(u)

        for item in by_from.get(u_cf, ()):
            to_u = str(_get_ci(item, "to_username", "TO_USERNAME", "") or "").strip()
            reason = str(_get_ci(item, "reason", "REASON", "") or "").strip()
            if not to_u or to_u not in active_users:
                continue

            to_cf = to_u.casefold()
            if u_cf in blocked_folded:
                pair_key = (u_cf, to_cf)
                if pair_key not in seen_blocked_pairs:
                    seen_blocked_pairs.add(pair_key)
                    blocked_delegations.append(
                        {
                            "from_username": u,
                            "to_username": to_u,
                            "reason": "Người ủy quyền bị chặn theo quy tắc Maker-Checker",
                        }
                    )
                continue

            if to_cf in blocked_folded:
                pair_key = (u_cf, to_cf)
                if pair_key not in seen_blocked_pairs:
                    seen_blocked_pairs.add(pair_key)
                    blocked_delegations.append(
                        {
                            "from_username": u,
                            "to_username": to_u,
                            "reason": "Người nhận ủy quyền vi phạm quy tắc kiểm soát Maker–Checker trên hồ sơ này.",
                        }
                    )
                continue

            effective_set.add(to_u)
            if to_cf not in base_folded and to_u not in delegated_from_map:
                delegated_from_map[to_u] = u

            pair_key = (u_cf, to_cf)
            if pair_key not in seen_pairs:
                seen_pairs.add(pair_key)
                delegation_pairs.append(
                    {
                        "from_username": u,
                        "to_username": to_u,
                        "reason": reason,
                    }
                )

    return {
        "effective_approvers": sorted(effective_set),
        "delegated_from_map": delegated_from_map,
        "delegation_pairs": delegation_pairs,
        "blocked_delegations": blocked_delegations,
    }
