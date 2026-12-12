"""Repository SQLAlchemy Core cho Nhật ký chạy, Lỗi hệ thống & Phiếu hỗ trợ (Task 1004)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, func, or_, select, update

from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_support_attachment,
    recon_support_comment,
    recon_support_ticket,
    recon_sys_event_log,
    recon_user,
)


def _append_recent_request_id(existing_trace_json: str | None, req_id: str | None) -> str | None:
    if not req_id:
        return existing_trace_json
    payload: dict[str, Any] = {}
    if existing_trace_json:
        try:
            loaded = json.loads(existing_trace_json)
            if isinstance(loaded, dict):
                payload = loaded
        except Exception:
            payload = {}
    recent = list(payload.get("recent_request_ids") or [])
    if req_id not in recent:
        recent.append(req_id)
    payload["recent_request_ids"] = recent[-25:]
    return json.dumps(payload, ensure_ascii=False, default=str)


def upsert_system_event(
    conn: Connection,
    *,
    event_type: str,
    request_id: str | None,
    error_code: str | None,
    error_fingerprint: str,
    page_path: str | None,
    user_name: str | None,
    summary: str,
    question_text: str | None,
    answer_text: str | None,
    duration_ms: int | None,
    trace_json: str | None,
    stacktrace_masked: str | None,
    ai_msg_id: int | None,
    now: datetime,
    dedup_by_fingerprint: bool = True,
) -> int:
    """Ghi sự kiện hệ thống; gom OCCURRENCE_COUNT nếu trùng fingerprint (trừ AI_RUN)."""
    if dedup_by_fingerprint:
        existing = (
            conn.execute(
                select(
                    recon_sys_event_log.c.ID,
                    recon_sys_event_log.c.TRACE_JSON,
                )
                .where(
                    recon_sys_event_log.c.EVENT_TYPE == event_type,
                    recon_sys_event_log.c.ERROR_FINGERPRINT == error_fingerprint,
                )
                .order_by(recon_sys_event_log.c.ID.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if existing is not None:
            event_id = int(existing["ID"])
            merged_trace = trace_json or existing["TRACE_JSON"]
            merged_trace = _append_recent_request_id(merged_trace, request_id)
            upd: dict[str, Any] = {
                "OCCURRENCE_COUNT": recon_sys_event_log.c.OCCURRENCE_COUNT + 1,
                "LAST_SEEN_AT": now,
                "SUMMARY": summary[:500],
            }
            if request_id:
                upd["REQUEST_ID"] = request_id[:32]
            if page_path:
                upd["PAGE_PATH"] = page_path[:200]
            if user_name:
                upd["USER_NAME"] = user_name[:60]
            if error_code:
                upd["ERROR_CODE"] = error_code[:64]
            if stacktrace_masked:
                upd["STACKTRACE_MASKED"] = stacktrace_masked
            if merged_trace is not None:
                upd["TRACE_JSON"] = merged_trace
            conn.execute(update(recon_sys_event_log).where(recon_sys_event_log.c.ID == event_id).values(**upd))
            return event_id

    initial_trace = _append_recent_request_id(trace_json, request_id) if dedup_by_fingerprint else trace_json
    res = conn.execute(
        recon_sys_event_log.insert().values(
            EVENT_TYPE=event_type,
            REQUEST_ID=request_id[:32] if request_id else None,
            ERROR_CODE=error_code[:64] if error_code else None,
            ERROR_FINGERPRINT=error_fingerprint[:64],
            OCCURRENCE_COUNT=1,
            PAGE_PATH=page_path[:200] if page_path else None,
            USER_NAME=user_name[:60] if user_name else None,
            SUMMARY=summary[:500],
            QUESTION_TEXT=question_text,
            ANSWER_TEXT=answer_text,
            DURATION_MS=int(duration_ms) if duration_ms is not None else None,
            TRACE_JSON=initial_trace,
            STACKTRACE_MASKED=stacktrace_masked,
            AI_MSG_ID=int(ai_msg_id) if ai_msg_id is not None else None,
            FIRST_SEEN_AT=now,
            LAST_SEEN_AT=now,
        )
    )
    return pk_from_insert(res)


def list_system_events(
    conn: Connection,
    *,
    event_type: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = select(recon_sys_event_log).order_by(
        recon_sys_event_log.c.LAST_SEEN_AT.desc(),
        recon_sys_event_log.c.ID.desc(),
    )
    if event_type:
        stmt = stmt.where(recon_sys_event_log.c.EVENT_TYPE == event_type)
    if search and search.strip():
        kw = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                recon_sys_event_log.c.REQUEST_ID.ilike(kw),
                recon_sys_event_log.c.USER_NAME.ilike(kw),
                recon_sys_event_log.c.SUMMARY.ilike(kw),
                recon_sys_event_log.c.QUESTION_TEXT.ilike(kw),
                recon_sys_event_log.c.ERROR_CODE.ilike(kw),
                recon_sys_event_log.c.PAGE_PATH.ilike(kw),
                recon_sys_event_log.c.TRACE_JSON.ilike(kw),
            )
        )
    rows = conn.execute(stmt.limit(limit)).mappings().all()
    items = [dict(r) for r in rows]

    # Nạp hàng loạt số ticket liên kết (chống N+1)
    event_ids = [int(r["ID"]) for r in items]
    linked_map: dict[int, int] = {}
    if event_ids:
        for batch in chunked_ints(event_ids):
            trows = conn.execute(
                select(recon_support_ticket.c.LINKED_EVENT_ID, func.count(recon_support_ticket.c.ID).label("cnt"))
                .where(recon_support_ticket.c.LINKED_EVENT_ID.in_(batch))
                .group_by(recon_support_ticket.c.LINKED_EVENT_ID)
            ).all()
            for eid, cnt in trows:
                if eid is not None:
                    linked_map[int(eid)] = int(cnt)
    for row in items:
        row["linked_ticket_count"] = linked_map.get(int(row["ID"]), 0)
    return items


def get_system_event(conn: Connection, event_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_sys_event_log).where(recon_sys_event_log.c.ID == int(event_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    out = dict(row)
    trows = (
        conn.execute(
            select(
                recon_support_ticket.c.ID,
                recon_support_ticket.c.TICKET_CODE,
                recon_support_ticket.c.STATUS,
                recon_support_ticket.c.TEAM_CODE,
            )
            .where(recon_support_ticket.c.LINKED_EVENT_ID == int(event_id))
            .order_by(recon_support_ticket.c.ID.desc())
        )
        .mappings()
        .all()
    )
    out["linked_tickets"] = [dict(t) for t in trows]
    return out


def insert_support_ticket(
    conn: Connection,
    *,
    source: str,
    linked_event_id: int | None,
    request_id: str | None,
    page_path: str | None,
    browser_info: str | None,
    team_code: str | None,
    priority: str,
    status: str,
    reporter_username: str,
    assignee_user_id: int | None,
    title: str,
    description: str,
    now: datetime,
) -> tuple[int, str]:
    temp_code = f"TMP-{uuid.uuid4().hex[:12].upper()}"
    res = conn.execute(
        recon_support_ticket.insert().values(
            TICKET_CODE=temp_code,
            SOURCE=source,
            LINKED_EVENT_ID=int(linked_event_id) if linked_event_id is not None else None,
            REQUEST_ID=request_id[:32] if request_id else None,
            PAGE_PATH=page_path[:200] if page_path else None,
            BROWSER_INFO=browser_info[:300] if browser_info else None,
            TEAM_CODE=team_code[:50] if team_code else None,
            PRIORITY=priority,
            STATUS=status,
            REPORTER_USERNAME=reporter_username[:60],
            ASSIGNEE_USER_ID=int(assignee_user_id) if assignee_user_id is not None else None,
            TITLE=title[:200],
            DESCRIPTION=description,
            ROW_VERSION=1,
            CREATED_AT=now,
            UPDATED_AT=now,
        )
    )
    new_id = pk_from_insert(res)
    ticket_code = f"INC-{new_id:05d}"
    conn.execute(
        update(recon_support_ticket)
        .where(recon_support_ticket.c.ID == new_id)
        .values(TICKET_CODE=ticket_code)
    )
    return new_id, ticket_code


def insert_support_attachment(
    conn: Connection,
    *,
    ticket_id: int,
    file_name: str,
    mime_type: str,
    size_bytes: int,
    storage_path: str,
    uploaded_by: str,
    now: datetime,
) -> int:
    res = conn.execute(
        recon_support_attachment.insert().values(
            TICKET_ID=int(ticket_id),
            FILE_NAME=file_name[:255],
            MIME_TYPE=mime_type[:80],
            SIZE_BYTES=int(size_bytes),
            STORAGE_PATH=storage_path[:500],
            UPLOADED_BY=uploaded_by[:60],
            CREATED_AT=now,
        )
    )
    return pk_from_insert(res)


def list_support_tickets(
    conn: Connection,
    *,
    only_reporter_username: str | None = None,
    only_user_id: int | None = None,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = select(recon_support_ticket).order_by(
        recon_support_ticket.c.UPDATED_AT.desc(),
        recon_support_ticket.c.ID.desc(),
    )
    if only_reporter_username is not None:
        if only_user_id is not None:
            stmt = stmt.where(
                or_(
                    recon_support_ticket.c.REPORTER_USERNAME == only_reporter_username,
                    recon_support_ticket.c.ASSIGNEE_USER_ID == int(only_user_id),
                )
            )
        else:
            stmt = stmt.where(recon_support_ticket.c.REPORTER_USERNAME == only_reporter_username)
    if team_code:
        stmt = stmt.where(recon_support_ticket.c.TEAM_CODE == team_code)
    if status:
        stmt = stmt.where(recon_support_ticket.c.STATUS == status)
    if source:
        stmt = stmt.where(recon_support_ticket.c.SOURCE == source)
    if search and search.strip():
        kw = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                recon_support_ticket.c.TICKET_CODE.ilike(kw),
                recon_support_ticket.c.TITLE.ilike(kw),
                recon_support_ticket.c.REQUEST_ID.ilike(kw),
                recon_support_ticket.c.REPORTER_USERNAME.ilike(kw),
                recon_support_ticket.c.PAGE_PATH.ilike(kw),
            )
        )

    rows = conn.execute(stmt.limit(limit)).mappings().all()
    items = [dict(r) for r in rows]
    if not items:
        return items

    tids = [int(r["ID"]) for r in items]
    assignee_ids = sorted({int(r["ASSIGNEE_USER_ID"]) for r in items if r["ASSIGNEE_USER_ID"] is not None})

    att_counts: dict[int, int] = {}
    cmt_counts: dict[int, int] = {}
    user_map: dict[int, dict[str, str]] = {}

    for batch in chunked_ints(tids):
        for tid, cnt in conn.execute(
            select(recon_support_attachment.c.TICKET_ID, func.count(recon_support_attachment.c.ID))
            .where(recon_support_attachment.c.TICKET_ID.in_(batch))
            .group_by(recon_support_attachment.c.TICKET_ID)
        ).all():
            att_counts[int(tid)] = int(cnt)
        for tid, cnt in conn.execute(
            select(recon_support_comment.c.TICKET_ID, func.count(recon_support_comment.c.ID))
            .where(recon_support_comment.c.TICKET_ID.in_(batch))
            .group_by(recon_support_comment.c.TICKET_ID)
        ).all():
            cmt_counts[int(tid)] = int(cnt)

    for batch in chunked_ints(assignee_ids):
        for urow in (
            conn.execute(
                select(recon_user.c.ID, recon_user.c.USERNAME, recon_user.c.FULL_NAME).where(
                    recon_user.c.ID.in_(batch)
                )
            )
            .mappings()
            .all()
        ):
            user_map[int(urow["ID"])] = {
                "username": str(urow["USERNAME"]),
                "full_name": str(urow["FULL_NAME"]),
            }

    for item in items:
        tid = int(item["ID"])
        aid = int(item["ASSIGNEE_USER_ID"]) if item["ASSIGNEE_USER_ID"] is not None else None
        item["attachment_count"] = att_counts.get(tid, 0)
        item["comment_count"] = cmt_counts.get(tid, 0)
        uinfo = user_map.get(aid) if aid is not None else None
        item["assignee_username"] = uinfo["username"] if uinfo else None
        item["assignee_full_name"] = uinfo["full_name"] if uinfo else None
    return items


def get_support_ticket(conn: Connection, ticket_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_support_ticket).where(recon_support_ticket.c.ID == int(ticket_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    out = dict(row)
    if out.get("ASSIGNEE_USER_ID") is not None:
        urow = (
            conn.execute(
                select(recon_user.c.USERNAME, recon_user.c.FULL_NAME).where(
                    recon_user.c.ID == int(out["ASSIGNEE_USER_ID"])
                )
            )
            .mappings()
            .first()
        )
        out["assignee_username"] = str(urow["USERNAME"]) if urow else None
        out["assignee_full_name"] = str(urow["FULL_NAME"]) if urow else None
    else:
        out["assignee_username"] = None
        out["assignee_full_name"] = None

    atts = (
        conn.execute(
            select(recon_support_attachment)
            .where(recon_support_attachment.c.TICKET_ID == int(ticket_id))
            .order_by(recon_support_attachment.c.ID.asc())
        )
        .mappings()
        .all()
    )
    cmts = (
        conn.execute(
            select(recon_support_comment)
            .where(recon_support_comment.c.TICKET_ID == int(ticket_id))
            .order_by(recon_support_comment.c.CREATED_AT.asc(), recon_support_comment.c.ID.asc())
        )
        .mappings()
        .all()
    )
    out["attachments"] = [dict(a) for a in atts]
    out["comments"] = [dict(c) for c in cmts]
    return out


def update_support_ticket_triage(
    conn: Connection,
    *,
    ticket_id: int,
    team_code: str | None,
    priority: str | None,
    status: str,
    assignee_user_id: int | None,
    root_cause: str | None,
    fix_guide: str | None,
    expected_row_version: int,
    now: datetime,
) -> bool:
    vals: dict[str, Any] = {
        "TEAM_CODE": team_code[:50] if team_code else None,
        "STATUS": status,
        "ASSIGNEE_USER_ID": int(assignee_user_id) if assignee_user_id is not None else None,
        "ROOT_CAUSE": root_cause,
        "FIX_GUIDE": fix_guide,
        "ROW_VERSION": int(expected_row_version) + 1,
        "UPDATED_AT": now,
    }
    if priority is not None:
        vals["PRIORITY"] = priority
    res = conn.execute(
        update(recon_support_ticket)
        .where(
            recon_support_ticket.c.ID == int(ticket_id),
            recon_support_ticket.c.ROW_VERSION == int(expected_row_version),
        )
        .values(**vals)
    )
    return int(res.rowcount or 0) > 0


def insert_ticket_comment(
    conn: Connection,
    *,
    ticket_id: int,
    author_username: str,
    body: str,
    now: datetime,
) -> int:
    res = conn.execute(
        recon_support_comment.insert().values(
            TICKET_ID=int(ticket_id),
            AUTHOR_USERNAME=author_username[:60],
            BODY=body,
            CREATED_AT=now,
        )
    )
    conn.execute(
        update(recon_support_ticket)
        .where(recon_support_ticket.c.ID == int(ticket_id))
        .values(UPDATED_AT=now)
    )
    return pk_from_insert(res)


def get_support_attachment_with_ticket(conn: Connection, attachment_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(
                recon_support_attachment,
                recon_support_ticket.c.REPORTER_USERNAME,
                recon_support_ticket.c.ASSIGNEE_USER_ID,
                recon_support_ticket.c.TICKET_CODE,
            )
            .join(recon_support_ticket, recon_support_ticket.c.ID == recon_support_attachment.c.TICKET_ID)
            .where(recon_support_attachment.c.ID == int(attachment_id))
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_user_summary(conn: Connection, user_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_user.c.ID, recon_user.c.USERNAME, recon_user.c.FULL_NAME, recon_user.c.IS_ACTIVE).where(
                recon_user.c.ID == int(user_id)
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def list_active_users_for_assign(conn: Connection) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(recon_user.c.ID, recon_user.c.USERNAME, recon_user.c.FULL_NAME)
            .where(recon_user.c.IS_ACTIVE == "Y")
            .order_by(recon_user.c.USERNAME.asc())
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]
