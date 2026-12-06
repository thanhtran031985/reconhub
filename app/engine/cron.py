"""Bộ phân tích biểu thức Cron 5 trường thuần Python theo giờ Việt Nam (Task 121 Bước 2).

Định dạng 5 trường chuẩn POSIX/Vixie Cron:
    ``minute (0-59)  hour (0-23)  dom (1-31)  month (1-12)  dow (0-7, 0 & 7 = Chủ Nhật)``

Cú pháp hỗ trợ trên từng trường:
- ``*``: mọi giá trị hợp lệ của trường
- ``*/N``: bước nhảy ``N`` từ giá trị nhỏ nhất
- ``A``: giá trị đơn lẻ
- ``A-B``: khoảng liên tục từ ``A`` đến ``B`` (``A <= B``)
- ``A,B,C``: danh sách phân tách dấu phẩy
- ``A-B/N`` (hoặc ``A/N``): bước nhảy ``N`` trong khoảng
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.core.time import utc_now_naive

# Múi giờ Việt Nam (UTC+7 cố định, không phụ thuộc gói tzdata trên Windows)
VN_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")
_VN_OFFSET = timedelta(hours=7)

_MAX_DAYS_IN_MONTH = {
    1: 31,
    2: 29,
    3: 31,
    4: 30,
    5: 31,
    6: 30,
    7: 31,
    8: 31,
    9: 30,
    10: 31,
    11: 30,
    12: 31,
}

# Tối đa 8 năm tìm kiếm để bao phủ cả trường hợp 29/02 qua năm thế kỷ không nhuận
_SEARCH_HORIZON_YEARS = 8


@dataclass(frozen=True)
class CronSchedule:
    """Biểu diễn đã biên dịch và kiểm tra hợp lệ của biểu thức Cron 5 trường."""

    expr: str
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    doms: tuple[int, ...]
    months: tuple[int, ...]
    dows: tuple[int, ...]
    dom_is_wildcard: bool
    dow_is_wildcard: bool


def _parse_uint(token: str, field_label: str) -> int:
    if not token or not token.isascii() or not token.isdigit():
        raise ValueError(f"Giá trị không hợp lệ {token!r} trong trường {field_label}")
    return int(token)


def _parse_cron_field(
    raw_field: str,
    *,
    min_val: int,
    max_val: int,
    field_label: str,
    is_dow: bool = False,
) -> tuple[tuple[int, ...], bool]:
    if not raw_field:
        raise ValueError(f"Trường {field_label} rỗng trong biểu thức Cron")

    is_pure_wildcard = raw_field == "*"
    parse_max = 7 if is_dow else max_val
    values: set[int] = set()

    parts = raw_field.split(",")
    for part in parts:
        if not part:
            raise ValueError(f"Phần tử rỗng quanh dấu ',' trong trường {field_label}: {raw_field!r}")

        step = 1
        base = part
        if "/" in part:
            slash_pieces = part.split("/")
            if len(slash_pieces) != 2 or not slash_pieces[0] or not slash_pieces[1]:
                raise ValueError(f"Cú pháp bước nhảy '/' không hợp lệ trong trường {field_label}: {part!r}")
            base = slash_pieces[0]
            step = _parse_uint(slash_pieces[1], field_label)
            if step <= 0:
                raise ValueError(f"Bước nhảy phải >= 1 trong trường {field_label}: {part!r}")

        if base == "*":
            # Với dow: '*' hoặc '*/N' duyệt trên 0..6 (7 ngày trong tuần)
            span_end = 6 if is_dow else parse_max
            start, end = min_val, span_end
        elif "-" in base:
            dash_pieces = base.split("-")
            if len(dash_pieces) != 2 or not dash_pieces[0] or not dash_pieces[1]:
                raise ValueError(f"Khoảng giá trị '-' không hợp lệ trong trường {field_label}: {part!r}")
            start = _parse_uint(dash_pieces[0], field_label)
            end = _parse_uint(dash_pieces[1], field_label)
            if start < min_val or end > parse_max or start > end:
                raise ValueError(
                    f"Khoảng {start}-{end} nằm ngoài giới hạn [{min_val}, {parse_max}] trong trường {field_label}"
                )
        else:
            val = _parse_uint(base, field_label)
            if val < min_val or val > parse_max:
                raise ValueError(
                    f"Giá trị {val} nằm ngoài giới hạn [{min_val}, {parse_max}] trong trường {field_label}"
                )
            if "/" in part:
                start = val
                end = 6 if (is_dow and val <= 6) else parse_max
            else:
                start = end = val

        for v in range(start, end + 1, step):
            values.add(0 if (is_dow and v == 7) else v)

    if not values:
        raise ValueError(f"Trường {field_label} không sinh ra giá trị hợp lệ nào: {raw_field!r}")

    return tuple(sorted(values)), is_pure_wildcard


def parse_cron(cron_expr: str) -> CronSchedule:
    """Phân tích và kiểm tra hợp lệ biểu thức Cron 5 trường ``minute hour dom month dow``."""
    if not isinstance(cron_expr, str):
        raise ValueError("Biểu thức Cron phải là chuỗi ký tự")

    cleaned = cron_expr.strip()
    if not cleaned:
        raise ValueError("Biểu thức Cron không được rỗng")

    fields = cleaned.split()
    if len(fields) != 5:
        raise ValueError(
            f"Biểu thức Cron phải gồm đúng 5 trường 'minute hour dom month dow' "
            f"(nhận {len(fields)} trường: {cron_expr!r})"
        )

    minutes, _ = _parse_cron_field(fields[0], min_val=0, max_val=59, field_label="minute")
    hours, _ = _parse_cron_field(fields[1], min_val=0, max_val=23, field_label="hour")
    doms, dom_wc = _parse_cron_field(fields[2], min_val=1, max_val=31, field_label="dom")
    months, _ = _parse_cron_field(fields[3], min_val=1, max_val=12, field_label="month")
    dows, dow_wc = _parse_cron_field(fields[4], min_val=0, max_val=6, field_label="dow", is_dow=True)

    # Kiểm tra lịch không thể thỏa mãn (ví dụ 31/02 hoặc ngày 31 của các tháng 30 ngày khi dow='*')
    if not dom_wc and dow_wc:
        has_valid_calendar_pair = any(d <= _MAX_DAYS_IN_MONTH[m] for m in months for d in doms)
        if not has_valid_calendar_pair:
            raise ValueError(f"Biểu thức Cron không bao giờ khớp ngày hợp lệ trong năm: {cron_expr!r}")

    return CronSchedule(
        expr=cleaned,
        minutes=minutes,
        hours=hours,
        doms=doms,
        months=months,
        dows=dows,
        dom_is_wildcard=dom_wc,
        dow_is_wildcard=dow_wc,
    )


def _day_matches(sched: CronSchedule, dt: datetime, dom_set: set[int], dow_set: set[int]) -> bool:
    """Kiểm tra ngày theo chuẩn POSIX Cron (0 = Chủ Nhật, 1 = Thứ Hai, ..., 6 = Thứ Bảy)."""
    cron_dow = (dt.weekday() + 1) % 7
    dom_ok = dt.day in dom_set
    dow_ok = cron_dow in dow_set
    if not sched.dom_is_wildcard and not sched.dow_is_wildcard:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


def _next_greater_or_equal(sorted_vals: tuple[int, ...], target: int) -> int | None:
    for v in sorted_vals:
        if v >= target:
            return v
    return None


def next_cron_run(
    cron_expr: str | CronSchedule,
    after_dt_vn: datetime | None = None,
) -> datetime:
    """Tính thời điểm chạy kế tiếp (``> after_dt_vn``) theo giờ Việt Nam (UTC+7).

    - Nếu ``after_dt_vn`` là naive datetime: coi trực tiếp là giờ Việt Nam và trả naive datetime.
    - Nếu ``after_dt_vn`` có ``tzinfo``: quy đổi sang ``VN_TZ`` (UTC+7) trước khi tính và trả
      datetime gắn ``tzinfo=VN_TZ``.
    """
    sched = parse_cron(cron_expr) if isinstance(cron_expr, str) else cron_expr

    if after_dt_vn is None:
        base_vn = datetime.now(VN_TZ).replace(tzinfo=None)
        preserve_tz = False
    elif after_dt_vn.tzinfo is not None:
        base_vn = after_dt_vn.astimezone(VN_TZ).replace(tzinfo=None)
        preserve_tz = True
    else:
        base_vn = after_dt_vn
        preserve_tz = False

    # Điểm xét sớm nhất là phút tròn liền sau base_vn (luôn đảm bảo candidate > after_dt_vn)
    candidate = base_vn.replace(second=0, microsecond=0) + timedelta(minutes=1)
    max_year = candidate.year + _SEARCH_HORIZON_YEARS

    month_set = set(sched.months)
    dom_set = set(sched.doms)
    dow_set = set(sched.dows)
    hour_set = set(sched.hours)
    minute_set = set(sched.minutes)

    while candidate.year <= max_year:
        if candidate.month not in month_set:
            nxt_m = _next_greater_or_equal(sched.months, candidate.month)
            if nxt_m is not None:
                candidate = datetime(candidate.year, nxt_m, 1, 0, 0)
            else:
                candidate = datetime(candidate.year + 1, sched.months[0], 1, 0, 0)
            continue

        if not _day_matches(sched, candidate, dom_set, dow_set):
            candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
            continue

        if candidate.hour not in hour_set:
            nxt_h = _next_greater_or_equal(sched.hours, candidate.hour)
            if nxt_h is not None:
                candidate = candidate.replace(hour=nxt_h, minute=0)
            else:
                candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
            continue

        if candidate.minute not in minute_set:
            nxt_min = _next_greater_or_equal(sched.minutes, candidate.minute)
            if nxt_min is not None:
                candidate = candidate.replace(minute=nxt_min)
            else:
                candidate = (candidate + timedelta(hours=1)).replace(minute=0)
            continue

        return candidate.replace(tzinfo=VN_TZ) if preserve_tz else candidate

    raise ValueError(f"Không tìm thấy thời điểm chạy kế tiếp trong {_SEARCH_HORIZON_YEARS} năm cho {sched.expr!r}")


def next_cron_run_utc_naive(
    cron_expr: str | CronSchedule,
    after_utc_naive: datetime | None = None,
) -> datetime:
    """Tính ``NEXT_RUN_AT`` dạng UTC naive (chuẩn lưu DB ``RECON_APP``) từ biểu thức Cron giờ VN."""
    base_utc = after_utc_naive if after_utc_naive is not None else utc_now_naive()
    if base_utc.tzinfo is not None:
        base_utc = base_utc.astimezone(timezone.utc).replace(tzinfo=None)
    next_vn_naive = next_cron_run(cron_expr, base_utc + _VN_OFFSET)
    return next_vn_naive - _VN_OFFSET
