"""Shared UTC time and datetime formatting helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any


def utc_now_naive() -> datetime:
    """Return current UTC timestamp as a naive datetime (RECON_APP storage standard)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_utc_naive(dt: datetime | None) -> datetime:
    """Normalize a datetime to naive UTC (defaults to current UTC time when None)."""
    if dt is None:
        return utc_now_naive()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def to_iso(value: Any) -> str | None:
    """Convert a datetime/date to ISO-8601 string, preserving strings and None."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def format_dt(value: Any, fmt: str = "%d/%m/%Y %H:%M", empty: str = "—") -> str:
    """Format a datetime, date, or ISO string with strftime; fallback to empty/str."""
    if value is None or value == "":
        return empty
    if isinstance(value, (datetime, date)):
        return value.strftime(fmt)
    text_val = str(value).strip()
    if not text_val:
        return empty
    try:
        norm = text_val[:-1] + "+00:00" if text_val.endswith(("Z", "z")) else text_val
        return datetime.fromisoformat(norm).strftime(fmt)
    except ValueError:
        return text_val
