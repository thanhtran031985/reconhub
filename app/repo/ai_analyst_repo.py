"""Repository SQLAlchemy Core cho AI Report Analyst (Task 1003 & Task 1012)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, func, select, update

from app.db.helpers import pk_from_insert
from app.db.metadata import (
    recon_ai_analyst_model_cfg,
    recon_ai_analyst_msg,
    recon_ai_analyst_session,
    recon_ai_analyst_verified_q,
)


def list_sessions_by_owner(conn: Connection, owner_username: str | None = None, *, limit: int = 50) -> list[dict[str, Any]]:
    msg_count_sub = (
        select(func.count(recon_ai_analyst_msg.c.ID))
        .where(recon_ai_analyst_msg.c.SESSION_ID == recon_ai_analyst_session.c.ID)
        .correlate(recon_ai_analyst_session)
        .scalar_subquery()
        .label("msg_count")
    )
    stmt = select(recon_ai_analyst_session, msg_count_sub).order_by(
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


def touch_session(
    conn: Connection,
    session_id: int,
    *,
    now: datetime,
    ollama_model: str | None = None,
    title: str | None = None,
) -> None:
    vals: dict[str, Any] = {"UPDATED_AT": now}
    if ollama_model:
        vals["OLLAMA_MODEL"] = ollama_model
    if title is not None and title.strip():
        vals["TITLE"] = title.strip()[:120]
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
    trace_json: str | None = None,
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
            TRACE_JSON=trace_json,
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
    trace_json: str | None = None,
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
            TRACE_JSON=trace_json,
            ROW_COUNT=row_count,
            DURATION_MS=duration_ms,
            STATUS=status,
            ERROR_CODE=None,
            ERROR_MESSAGE=None,
        )
    )


def update_message_execution(
    conn: Connection,
    msg_id: int,
    *,
    content: str | None = None,
    intent_json: str | None = None,
    chart_spec_json: str | None = None,
    compiled_sql: str | None = None,
    binds_json: str | None = None,
    trace_json: str | None = None,
    row_count: int | None = None,
    duration_ms: int | None = None,
    status: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    vals: dict[str, Any] = {}
    if content is not None:
        vals["CONTENT"] = content
    if intent_json is not None:
        vals["INTENT_JSON"] = intent_json
    if chart_spec_json is not None:
        vals["CHART_SPEC_JSON"] = chart_spec_json
    if compiled_sql is not None:
        vals["COMPILED_SQL"] = compiled_sql
    if binds_json is not None:
        vals["BINDS_JSON"] = binds_json
    if trace_json is not None:
        vals["TRACE_JSON"] = trace_json
    if row_count is not None:
        vals["ROW_COUNT"] = row_count
    if duration_ms is not None:
        vals["DURATION_MS"] = duration_ms
    if status is not None:
        vals["STATUS"] = status
        if status == "OK":
            vals["ERROR_CODE"] = None
            vals["ERROR_MESSAGE"] = None
    if error_code is not None:
        vals["ERROR_CODE"] = error_code
    if error_message is not None:
        vals["ERROR_MESSAGE"] = error_message
    if vals:
        conn.execute(update(recon_ai_analyst_msg).where(recon_ai_analyst_msg.c.ID == int(msg_id)).values(**vals))


def _get_model_cfg_row(conn: Connection, model_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(
                recon_ai_analyst_model_cfg.c.MODEL_ID,
                recon_ai_analyst_model_cfg.c.ALLOWED_FIELD_CODES_JSON,
                recon_ai_analyst_model_cfg.c.SAMPLE_QUESTIONS_JSON,
            ).where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_model_field_cfg(conn: Connection, model_id: int) -> list[str] | None:
    row = _get_model_cfg_row(conn, model_id)
    if row is None or not row["ALLOWED_FIELD_CODES_JSON"]:
        return None
    try:
        data = json.loads(str(row["ALLOWED_FIELD_CODES_JSON"]))
        if not isinstance(data, list):
            return None
        codes = [str(c) for c in data if c]
        return codes if codes else None
    except Exception:
        return None


def get_model_sample_questions(conn: Connection, model_id: int) -> list[str] | None:
    row = _get_model_cfg_row(conn, model_id)
    if row is None or not row.get("SAMPLE_QUESTIONS_JSON"):
        return None
    try:
        data = json.loads(str(row["SAMPLE_QUESTIONS_JSON"]))
        if not isinstance(data, list):
            return None
        qs = [str(q).strip() for q in data if str(q or "").strip()]
        return qs if qs else None
    except Exception:
        return None


def upsert_model_field_cfg(
    conn: Connection,
    *,
    model_id: int,
    field_codes: list[str],
    updated_by: str,
    now: datetime,
) -> None:
    clean_codes = [str(c).strip() for c in field_codes if str(c).strip()]
    row = _get_model_cfg_row(conn, model_id)
    has_samples = bool(row and row.get("SAMPLE_QUESTIONS_JSON"))
    if not clean_codes:
        if row is not None and has_samples:
            conn.execute(
                update(recon_ai_analyst_model_cfg)
                .where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
                .values(
                    ALLOWED_FIELD_CODES_JSON="[]",
                    UPDATED_BY=updated_by,
                    UPDATED_AT=now,
                )
            )
        elif row is not None:
            conn.execute(
                delete(recon_ai_analyst_model_cfg).where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
            )
        return
    payload = json.dumps(clean_codes, ensure_ascii=False)
    if row is None:
        conn.execute(
            recon_ai_analyst_model_cfg.insert().values(
                MODEL_ID=int(model_id),
                ALLOWED_FIELD_CODES_JSON=payload,
                UPDATED_BY=updated_by,
                UPDATED_AT=now,
            )
        )
    else:
        conn.execute(
            update(recon_ai_analyst_model_cfg)
            .where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
            .values(
                ALLOWED_FIELD_CODES_JSON=payload,
                UPDATED_BY=updated_by,
                UPDATED_AT=now,
            )
        )


def upsert_model_sample_questions(
    conn: Connection,
    *,
    model_id: int,
    questions: list[str],
    updated_by: str,
    now: datetime,
) -> None:
    clean_qs = [str(q).strip()[:500] for q in questions if str(q or "").strip()]
    row = _get_model_cfg_row(conn, model_id)
    has_fields = bool(get_model_field_cfg(conn, model_id))
    if not clean_qs:
        if row is not None and has_fields:
            conn.execute(
                update(recon_ai_analyst_model_cfg)
                .where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
                .values(
                    SAMPLE_QUESTIONS_JSON=None,
                    UPDATED_BY=updated_by,
                    UPDATED_AT=now,
                )
            )
        elif row is not None:
            conn.execute(
                delete(recon_ai_analyst_model_cfg).where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
            )
        return
    payload = json.dumps(clean_qs, ensure_ascii=False)
    if row is None:
        conn.execute(
            recon_ai_analyst_model_cfg.insert().values(
                MODEL_ID=int(model_id),
                ALLOWED_FIELD_CODES_JSON="[]",
                SAMPLE_QUESTIONS_JSON=payload,
                UPDATED_BY=updated_by,
                UPDATED_AT=now,
            )
        )
    else:
        conn.execute(
            update(recon_ai_analyst_model_cfg)
            .where(recon_ai_analyst_model_cfg.c.MODEL_ID == int(model_id))
            .values(
                SAMPLE_QUESTIONS_JSON=payload,
                UPDATED_BY=updated_by,
                UPDATED_AT=now,
            )
        )


def list_verified_queries(
    conn: Connection,
    model_id: int,
    *,
    active_only: bool = True,
    limit: int = 50,
) -> list[dict[str, Any]]:
    stmt = (
        select(recon_ai_analyst_verified_q)
        .where(recon_ai_analyst_verified_q.c.MODEL_ID == int(model_id))
        .order_by(recon_ai_analyst_verified_q.c.USE_COUNT.desc(), recon_ai_analyst_verified_q.c.ID.desc())
    )
    if active_only:
        stmt = stmt.where(recon_ai_analyst_verified_q.c.IS_ACTIVE == "Y")
    rows = conn.execute(stmt.limit(limit)).mappings().all()
    return [dict(r) for r in rows]


def upsert_verified_query(
    conn: Connection,
    *,
    model_id: int,
    question_pattern: str,
    normalized_key: str,
    intent_json: str,
    chart_spec_json: str | None,
    actor: str,
    now: datetime,
) -> int:
    existing = (
        conn.execute(
            select(recon_ai_analyst_verified_q)
            .where(
                recon_ai_analyst_verified_q.c.MODEL_ID == int(model_id),
                recon_ai_analyst_verified_q.c.NORMALIZED_KEY == normalized_key,
            )
        )
        .mappings()
        .first()
    )
    if existing is not None:
        vq_id = int(existing["ID"])
        conn.execute(
            update(recon_ai_analyst_verified_q)
            .where(recon_ai_analyst_verified_q.c.ID == vq_id)
            .values(
                QUESTION_PATTERN=question_pattern[:500],
                INTENT_JSON=intent_json,
                CHART_SPEC_JSON=chart_spec_json,
                USE_COUNT=int(existing.get("USE_COUNT") or 1) + 1,
                IS_ACTIVE="Y",
                UPDATED_AT=now,
            )
        )
        return vq_id
    res = conn.execute(
        recon_ai_analyst_verified_q.insert().values(
            MODEL_ID=int(model_id),
            QUESTION_PATTERN=question_pattern[:500],
            NORMALIZED_KEY=normalized_key[:500],
            INTENT_JSON=intent_json,
            CHART_SPEC_JSON=chart_spec_json,
            USE_COUNT=1,
            IS_ACTIVE="Y",
            CREATED_BY=actor,
            CREATED_AT=now,
            UPDATED_AT=now,
        )
    )
    return pk_from_insert(res)


def get_verified_query(conn: Connection, vq_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_ai_analyst_verified_q).where(recon_ai_analyst_verified_q.c.ID == int(vq_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def find_verified_query_by_key(
    conn: Connection,
    model_id: int,
    normalized_key: str,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_ai_analyst_verified_q).where(
                recon_ai_analyst_verified_q.c.MODEL_ID == int(model_id),
                recon_ai_analyst_verified_q.c.NORMALIZED_KEY == normalized_key[:500],
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def delete_verified_query(conn: Connection, vq_id: int) -> None:
    conn.execute(delete(recon_ai_analyst_verified_q).where(recon_ai_analyst_verified_q.c.ID == int(vq_id)))
