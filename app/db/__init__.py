"""Database models, engine, and dialect helpers."""

from __future__ import annotations

from app.db.engine import register_sqlite_datetime_adapters

register_sqlite_datetime_adapters()
