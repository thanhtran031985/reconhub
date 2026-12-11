"""Repository SQLAlchemy Core cho AI Report Analyst (Task 1003)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, select, update

from app.db.helpers import pk_from_insert
from app.db.metadata import recon_ai_analyst_msg, recon_ai_analyst_session


def list_sessions_by_owner(conn: Connection, owner_username: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(recon_ai_analyst_session).order_by(
        recon_ai_analyst_session.c.UPDATED_AT.desc(),
        recon_ai_analyst_session.c.ID.desc(),
    )
    if owner_username is not None:
        stmt = stmt.where(recon_ai_analyst_session.c.CREATED_BY == owner_username)
    rows = conn.execute(stmt.limit(limit)).mappings().all()
    return [dict(r) for r in rows]


def get_session(conn: Connection, session_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ai_analyst_session).where(recon_ai_analyst_session.c.ID == int(session_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def insert_session(
    conn: Connection,
    *,
    title: str,
    model_id: int,
    model_version_id: int,
    ollama_model: str,
    created_by: str,
    now: datetime,
) -> int:
    res = conn.execute(
        recon_ai_analyst_session.insert().values(
            TITLE=title,
            MODEL_ID=int(model_id),
            MODEL_VERSION_ID=int(model_version_id),
            OLLAMA_MODEL=ollama_model,
            CREATED_BY=created_by,
            CREATED_AT=now,
            UPDATED_AT=now,
        )
    )
    return pk_from_insert(res)


def touch_session(conn: Connection, session_id: int, *, now: datetime, ollama_model: str | None = None) -> None:
    vals: dict[str, Any] = {"UPDATED_AT": now}
    if ollama_model:
        vals["OLLAMA_MODEL"] = ollama_model
    conn.execute(update(recon_ai_analyst_session).where(recon_ai_analyst_session.c.ID == int(session_id)).values(**vals))


def delete_session_row(conn: Connection, session_id: int) -> None:
    conn.execute(delete(recon_ai_analyst_msg).where(recon_ai_analyst_msg.c.SESSION_ID == int(session_id)))
    conn.execute(delete(recon_ai_analyst_session).where(recon_ai_analyst_session.c.ID == int(session_id)))


def list_messages_for_session(conn: Connection, session_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(recon_ai_analyst_msg)
            .where(recon_ai_analyst_msg.c.SESSION_ID == int(session_id))
            .order_by(recon_ai_analyst_msg.c.ID.asc())
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


def get_message(conn: Connection, msg_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ai_analyst_msg).where(recon_ai_analyst_msg.c.ID == int(msg_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def insert_message(
    conn: Connection,
    *,
    session_id: int,
    role: str,
    content: str,
    created_by: str,
    now: datetime,
    intent_json: str | None = None,
    chart_spec_json: str | None = None,
    compiled_sql: str | None = None,
    binds_json: str | None = None,
    row_count: int | None = None,
    duration_ms: int | None = None,
    status: str = "OK",
    error_code: str | None = None,
    error_message: str | None = None,
) -> int:
    res = conn.execute(
        recon_ai_analyst_msg.insert().values(
            SESSION_ID=int(session_id),
            ROLE=role,
            CONTENT=content,
            INTENT_JSON=intent_json,
            CHART_SPEC_JSON=chart_spec_json,
            COMPILED_SQL=compiled_sql,
            BINDS_JSON=binds_json,
            ROW_COUNT=row_count,
            DURATION_MS=duration_ms,
            STATUS=status,
            ERROR_CODE=error_code,
            ERROR_MESSAGE=error_message,
            CREATED_BY=created_by,
            CREATED_AT=now,
        )
    )
    return pk_from_insert(res)


def update_message_retest(
    conn: Connection,
    msg_id: int,
    *,
    intent_json: str,
    chart_spec_json: str,
    compiled_sql: str,
    binds_json: str,
    row_count: int,
    duration_ms: int,
    status: str = "OK",
) -> None:
    conn.execute(
        update(recon_ai_analyst_msg)
        .where(recon_ai_analyst_msg.c.ID == int(msg_id))
        .values(
            INTENT_JSON=intent_json,
            CHART_SPEC_JSON=chart_spec_json,
            COMPILED_SQL=compiled_sql,
            BINDS_JSON=binds_json,
            ROW_COUNT=row_count,
            DURATION_MS=duration_ms,
            STATUS=status,
            ERROR_CODE=None,
            ERROR_MESSAGE=None,
        )
    )
