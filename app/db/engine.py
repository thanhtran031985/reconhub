from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import NullPool

from app.core.config import get_settings


def _adapt_sqlite_date(val: date) -> str:
    return val.isoformat()


def _adapt_sqlite_datetime(val: datetime) -> str:
    return val.isoformat(" ")


def register_sqlite_datetime_adapters() -> None:
    """Đăng ký adapter ISO-8601 cho sqlite3 trên Python 3.12+ (tránh DeprecationWarning)."""
    sqlite3.register_adapter(date, _adapt_sqlite_date)
    sqlite3.register_adapter(datetime, _adapt_sqlite_datetime)


register_sqlite_datetime_adapters()

_ENGINE_CACHE: dict[str, Engine] = {}
_ENGINE_LOCK = threading.Lock()


def _is_in_memory_sqlite(db_url: str) -> bool:
    lower = db_url.strip().lower()
    return (
        ":memory:" in lower
        or "mode=memory" in lower
        or lower in ("sqlite://", "sqlite:///")
    )


def _set_sqlite_pragmas(dbapi_connection: Any, connection_record: Any) -> None:
    """Thiết lập PRAGMA cho kết nối SQLite."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


def get_sqlite_engine(db_url: str) -> Engine:
    """Tạo SQLAlchemy engine cho SQLite với cấu hình PRAGMA tối ưu.

    File-based SQLite dùng NullPool để không giữ file handle mở trên Windows
    sau khi đóng connection (tránh WinError 32 khi backup/restore hoặc xóa tmp_path).
    """
    kwargs: dict[str, Any] = {
        "connect_args": {"check_same_thread": False},
    }
    if not _is_in_memory_sqlite(db_url):
        kwargs["poolclass"] = NullPool
    else:
        kwargs["pool_pre_ping"] = True
    engine = create_engine(db_url, **kwargs)
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def get_oracle_engine(db_url: str) -> Engine:
    """Tạo SQLAlchemy engine cho Oracle sử dụng python-oracledb ở chế độ Thin."""
    return create_engine(
        db_url,
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,
        pool_recycle=3600,
    )


def _build_engine(db_url: str) -> Engine:
    if db_url.startswith("sqlite"):
        return get_sqlite_engine(db_url)
    if "oracle" in db_url:
        return get_oracle_engine(db_url)
    return create_engine(db_url, pool_pre_ping=True)


def get_db_engine(db_url: str | None = None) -> Engine:
    """Trả về SQLAlchemy engine phù hợp với chuỗi kết nối (có cache theo URL)."""
    if db_url is None:
        settings = get_settings()
        db_url = settings.effective_db_url

    if db_url.startswith("sqlite") and _is_in_memory_sqlite(db_url):
        return get_sqlite_engine(db_url)

    with _ENGINE_LOCK:
        cached = _ENGINE_CACHE.get(db_url)
        if cached is not None:
            return cached
        engine = _build_engine(db_url)
        _ENGINE_CACHE[db_url] = engine
        return engine


def get_recon_engine(db_url: str | None = None) -> Engine:
    """Alias tương thích ngược ủy quyền động cho get_db_engine."""
    return get_db_engine(db_url)


def dispose_db_engines() -> None:
    """Đóng toàn bộ connection pool và xóa cache engine (dùng khi restore/teardown test)."""
    with _ENGINE_LOCK:
        engines = list(_ENGINE_CACHE.values())
        _ENGINE_CACHE.clear()
    for eng in engines:
        try:
            eng.dispose()
        except Exception:
            pass
