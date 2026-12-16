"""Shared SQLAlchemy Core helpers for RECON_APP queries, chunking, and settings."""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Iterator, Sequence
from datetime import datetime
from typing import Any, TypeVar

from sqlalchemy import Connection, Engine, select

from app.core.time import utc_now_naive
from app.db.metadata import recon_app_setting

ORACLE_SAFE_IN_CHUNK = 500
_T = TypeVar("_T", bound=Hashable)


def pk_from_insert(res: Any, default: int | None = None) -> int:
    """Extract integer primary key from a single-row SQLAlchemy insert result."""
    pk = res.inserted_primary_key
    if pk and pk[0] is not None:
        return int(pk[0])
    if default is not None:
        return default
    raise RuntimeError("Insert did not return primary key")


def chunked_ints(values: Iterable[int], size: int = ORACLE_SAFE_IN_CHUNK) -> Iterator[list[int]]:
    """Yield unique sorted integer chunks safe for Oracle IN (...) (< 1000 items)."""
    items = sorted({int(v) for v in values})
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def chunked_values(values: Iterable[_T], size: int = ORACLE_SAFE_IN_CHUNK) -> Iterator[list[_T]]:
    """Yield deduplicated chunks preserving first-seen order, safe for Oracle IN (...)."""
    if size <= 0:
        raise ValueError("size must be > 0")
    unique_items: list[_T] = list(dict.fromkeys(values))
    for idx in range(0, len(unique_items), size):
        yield unique_items[idx : idx + size]


def get_app_settings(target: Engine | Connection, keys: Sequence[str]) -> dict[str, str]:
    """Read multiple RECON_APP_SETTING values in a single IN (...) query."""
    key_list = [str(k) for k in keys if k]
    if not key_list:
        return {}
    stmt = select(recon_app_setting.c.KEY, recon_app_setting.c.VALUE).where(
        recon_app_setting.c.KEY.in_(key_list)
    )
    if isinstance(target, Engine):
        with target.connect() as conn:
            rows = conn.execute(stmt).all()
    else:
        rows = target.execute(stmt).all()
    return {str(k): str(v) for k, v in rows if v is not None}


def get_app_setting(target: Engine | Connection, key: str) -> str | None:
    """Read a single RECON_APP_SETTING value."""
    return get_app_settings(target, (key,)).get(key)


def upsert_app_setting(
    conn: Connection,
    key: str,
    value: str,
    updated_by: str,
    now: datetime | None = None,
) -> None:
    """Insert or update a single RECON_APP_SETTING key inside an open transaction."""
    ts = now if now is not None else utc_now_naive()
    existing = conn.execute(
        select(recon_app_setting.c.KEY).where(recon_app_setting.c.KEY == key)
    ).scalar_one_or_none()
    if existing is None:
        conn.execute(
            recon_app_setting.insert().values(
                KEY=key,
                VALUE=str(value),
                UPDATED_BY=updated_by,
                UPDATED_AT=ts,
            )
        )
    else:
        conn.execute(
            recon_app_setting.update()
            .where(recon_app_setting.c.KEY == key)
            .values(VALUE=str(value), UPDATED_BY=updated_by, UPDATED_AT=ts)
        )
