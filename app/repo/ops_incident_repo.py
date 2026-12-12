"""Repository SQLAlchemy Core cho Nhật ký chạy, Lỗi hệ thống & Luồng Bug/Giao việc (Tasks 1004–1006)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, case, delete, exists, func, or_, select, update

from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_notification,
    recon_support_attachment,
    recon_support_checklist,
    recon_support_collab,
    recon_support_comment,
    recon_support_event,
    recon_support_ext_req,
    recon_support_ticket,
    recon_sys_event_log,
    recon_user,
)
from app.engine.bug_workflow import compute_parent_progress_from_children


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
    ticket_kind: str = "BUG",
    parent_ticket_id: int | None = None,
    linked_event_id: int | None,
    request_id: str | None,
    page_path: str | None,
    browser_info: str | None,
    team_code: str | None,
    priority: str,
    status: str,
    reporter_username: str,
    assignee_user_id: int | None,
    approver_user_id: int | None = None,
    start_date: date | None = None,
    due_date: date | None = None,
    original_due_date: date | None = None,
    progress_pct: int = 0,
    title: str,
    description: str,
    now: datetime,
) -> tuple[int, str]:
    temp_code = f"TMP-{uuid.uuid4().hex[:12].upper()}"
    prefix = "TSK" if str(ticket_kind).upper() == "TASK" else "INC"
    res = conn.execute(
        recon_support_ticket.insert().values(
            TICKET_CODE=temp_code,
            SOURCE=source,
            TICKET_KIND=ticket_kind,
            PARENT_TICKET_ID=int(parent_ticket_id) if parent_ticket_id is not None else None,
            LINKED_EVENT_ID=int(linked_event_id) if linked_event_id is not None else None,
            REQUEST_ID=request_id[:32] if request_id else None,
            PAGE_PATH=page_path[:200] if page_path else None,
            BROWSER_INFO=browser_info[:300] if browser_info else None,
            TEAM_CODE=team_code[:50] if team_code else None,
            PRIORITY=priority,
            STATUS=status,
            REPORTER_USERNAME=reporter_username[:60],
            ASSIGNEE_USER_ID=int(assignee_user_id) if assignee_user_id is not None else None,
            APPROVER_USER_ID=int(approver_user_id) if approver_user_id is not None else None,
            START_DATE=start_date,
            DUE_DATE=due_date,
            ORIGINAL_DUE_DATE=original_due_date,
            PROGRESS_PCT=int(progress_pct),
            TITLE=title[:200],
            DESCRIPTION=description,
            ROW_VERSION=1,
            CREATED_AT=now,
            UPDATED_AT=now,
        )
    )
    new_id = pk_from_insert(res)
    ticket_code = f"{prefix}-{new_id:05d}"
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


def _participant_expr(user_id: int, username: str) -> Any:
    collab_exists = exists(
        select(recon_support_collab.c.ID).where(
            recon_support_collab.c.TICKET_ID == recon_support_ticket.c.ID,
            recon_support_collab.c.USER_ID == int(user_id),
        )
    )
    return or_(
        recon_support_ticket.c.REPORTER_USERNAME == username,
        recon_support_ticket.c.ASSIGNEE_USER_ID == int(user_id),
        recon_support_ticket.c.APPROVER_USER_ID == int(user_id),
        collab_exists,
    )


def get_ticket_collaborators_map(conn: Connection, ticket_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    for batch in chunked_ints(ticket_ids):
        rows = (
            conn.execute(
                select(
                    recon_support_collab.c.TICKET_ID,
                    recon_support_collab.c.USER_ID,
                    recon_user.c.USERNAME,
                    recon_user.c.FULL_NAME,
                )
                .join(recon_user, recon_user.c.ID == recon_support_collab.c.USER_ID)
                .where(recon_support_collab.c.TICKET_ID.in_(batch))
                .order_by(recon_user.c.USERNAME.asc())
            )
            .mappings()
            .all()
        )
        for r in rows:
            tid = int(r["TICKET_ID"])
            out.setdefault(tid, []).append(
                {
                    "user_id": int(r["USER_ID"]),
                    "username": str(r["USERNAME"]),
                    "full_name": str(r["FULL_NAME"]),
                }
            )
    return out


def _batch_user_map(conn: Connection, user_ids: list[int]) -> dict[int, dict[str, str]]:
    user_map: dict[int, dict[str, str]] = {}
    for batch in chunked_ints(sorted(set(user_ids))):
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
    return user_map


def _apply_ticket_list_filters(
    stmt: Any,
    *,
    only_reporter_username: str | None = None,
    only_user_id: int | None = None,
    viewer_user_id: int | None = None,
    viewer_username: str | None = None,
    is_admin: bool = False,
    view_mode: str | None = None,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    ticket_kind: str | None = None,
    approver_user_id: int | None = None,
    assignee_user_id: int | None = None,
    parent_ticket_id: int | None = None,
    due_scope: str | None = None,
    today_vn_date: date | None = None,
    search: str | None = None,
) -> Any:
    uid = viewer_user_id if viewer_user_id is not None else only_user_id
    uname = viewer_username if viewer_username is not None else only_reporter_username
    mode = str(view_mode or "").lower().strip()

    if mode == "reported" and uname is not None:
        stmt = stmt.where(recon_support_ticket.c.REPORTER_USERNAME == uname)
    elif mode == "assigned" and uid is not None:
        collab_exists = exists(
            select(recon_support_collab.c.ID).where(
                recon_support_collab.c.TICKET_ID == recon_support_ticket.c.ID,
                recon_support_collab.c.USER_ID == int(uid),
            )
        )
        stmt = stmt.where(or_(recon_support_ticket.c.ASSIGNEE_USER_ID == int(uid), collab_exists))
    elif mode == "pending_approval" and uid is not None:
        pending_ext_exists = exists(
            select(recon_support_ext_req.c.ID).where(
                recon_support_ext_req.c.TICKET_ID == recon_support_ticket.c.ID,
                recon_support_ext_req.c.STATUS == "PENDING",
            )
        )
        stmt = stmt.where(
            recon_support_ticket.c.APPROVER_USER_ID == int(uid),
            or_(recon_support_ticket.c.STATUS == "PENDING_APPROVAL", pending_ext_exists),
        )
    elif uid is not None and uname is not None:
        participant_cond = _participant_expr(int(uid), uname)
        if is_admin and mode != "mine":
            stmt = stmt.where(or_(recon_support_ticket.c.TICKET_KIND == "BUG", participant_cond))
        else:
            stmt = stmt.where(participant_cond)
    elif only_reporter_username is not None:
        stmt = stmt.where(recon_support_ticket.c.REPORTER_USERNAME == only_reporter_username)

    if team_code:
        stmt = stmt.where(recon_support_ticket.c.TEAM_CODE == team_code)
    if status:
        stmt = stmt.where(recon_support_ticket.c.STATUS == status)
    if source:
        stmt = stmt.where(recon_support_ticket.c.SOURCE == source)
    if ticket_kind:
        stmt = stmt.where(recon_support_ticket.c.TICKET_KIND == ticket_kind)
    if approver_user_id is not None:
        stmt = stmt.where(recon_support_ticket.c.APPROVER_USER_ID == int(approver_user_id))
    if assignee_user_id is not None:
        stmt = stmt.where(recon_support_ticket.c.ASSIGNEE_USER_ID == int(assignee_user_id))
    if parent_ticket_id is not None:
        stmt = stmt.where(recon_support_ticket.c.PARENT_TICKET_ID == int(parent_ticket_id))

    if due_scope and today_vn_date is not None:
        ds = due_scope.upper().strip()
        active_cond = recon_support_ticket.c.STATUS.notin_(("VERIFIED", "CLOSED", "CANCELLED"))
        if ds == "OVERDUE":
            stmt = stmt.where(
                recon_support_ticket.c.DUE_DATE.is_not(None),
                recon_support_ticket.c.DUE_DATE < today_vn_date,
                active_cond,
            )
        elif ds == "DUE_SOON":
            stmt = stmt.where(
                recon_support_ticket.c.DUE_DATE.is_not(None),
                recon_support_ticket.c.DUE_DATE >= today_vn_date,
                recon_support_ticket.c.DUE_DATE <= (today_vn_date + timedelta(days=2)),
                active_cond,
            )
        elif ds == "NO_DUE":
            stmt = stmt.where(recon_support_ticket.c.DUE_DATE.is_(None))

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
    return stmt


def _hydrate_ticket_items(conn: Connection, rows: Sequence[Any]) -> list[dict[str, Any]]:
    items = [dict(r) for r in rows]
    if not items:
        return items

    tids = [int(r["ID"]) for r in items]
    user_ids: list[int] = []
    for r in items:
        if r.get("ASSIGNEE_USER_ID") is not None:
            user_ids.append(int(r["ASSIGNEE_USER_ID"]))
        if r.get("APPROVER_USER_ID") is not None:
            user_ids.append(int(r["APPROVER_USER_ID"]))

    att_counts: dict[int, int] = {}
    cmt_counts: dict[int, int] = {}
    chk_counts: dict[int, tuple[int, int]] = {}
    sub_counts: dict[int, tuple[int, int]] = {}
    ext_pending_counts: dict[int, int] = {}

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
        for tid, tot, done_cnt in conn.execute(
            select(
                recon_support_checklist.c.TICKET_ID,
                func.count(recon_support_checklist.c.ID),
                func.sum(case((recon_support_checklist.c.IS_DONE == "Y", 1), else_=0)),
            )
            .where(recon_support_checklist.c.TICKET_ID.in_(batch))
            .group_by(recon_support_checklist.c.TICKET_ID)
        ).all():
            chk_counts[int(tid)] = (int(tot or 0), int(done_cnt or 0))
        for pid, tot, done_cnt in conn.execute(
            select(
                recon_support_ticket.c.PARENT_TICKET_ID,
                func.count(recon_support_ticket.c.ID),
                func.sum(case((recon_support_ticket.c.STATUS.in_(("VERIFIED", "CLOSED")), 1), else_=0)),
            )
            .where(recon_support_ticket.c.PARENT_TICKET_ID.in_(batch))
            .group_by(recon_support_ticket.c.PARENT_TICKET_ID)
        ).all():
            if pid is not None:
                sub_counts[int(pid)] = (int(tot or 0), int(done_cnt or 0))
        for tid, cnt in conn.execute(
            select(recon_support_ext_req.c.TICKET_ID, func.count(recon_support_ext_req.c.ID))
            .where(recon_support_ext_req.c.TICKET_ID.in_(batch), recon_support_ext_req.c.STATUS == "PENDING")
            .group_by(recon_support_ext_req.c.TICKET_ID)
        ).all():
            ext_pending_counts[int(tid)] = int(cnt)

    collab_map = get_ticket_collaborators_map(conn, tids)
    user_map = _batch_user_map(conn, user_ids)

    for item in items:
        tid = int(item["ID"])
        aid = int(item["ASSIGNEE_USER_ID"]) if item.get("ASSIGNEE_USER_ID") is not None else None
        apid = int(item["APPROVER_USER_ID"]) if item.get("APPROVER_USER_ID") is not None else None
        item["attachment_count"] = att_counts.get(tid, 0)
        item["comment_count"] = cmt_counts.get(tid, 0)
        ctot, cdone = chk_counts.get(tid, (0, 0))
        item["checklist_total"] = ctot
        item["checklist_done"] = cdone
        stot, sdone = sub_counts.get(tid, (0, 0))
        item["subtask_total"] = stot
        item["subtask_done"] = sdone
        item["pending_extension_count"] = ext_pending_counts.get(tid, 0)
        item["collaborators"] = collab_map.get(tid, [])
        uinfo = user_map.get(aid) if aid is not None else None
        item["assignee_username"] = uinfo["username"] if uinfo else None
        item["assignee_full_name"] = uinfo["full_name"] if uinfo else None
        apinfo = user_map.get(apid) if apid is not None else None
        item["approver_username"] = apinfo["username"] if apinfo else None
        item["approver_full_name"] = apinfo["full_name"] if apinfo else None
    return items


def list_support_tickets_tree_paged(
    conn: Connection,
    *,
    page: int = 1,
    page_size: int = 20,
    **filter_kwargs: Any,
) -> tuple[list[dict[str, Any]], int]:
    """Phân trang theo việc cha gốc (20 cha/trang) và kéo toàn bộ cây con lồng dưới cha."""
    root_kwargs = dict(filter_kwargs)
    if root_kwargs.get("parent_ticket_id") is None:
        # Lấy danh sách tất cả ID khớp bộ lọc, sau đó thu gọn về các root ID nằm trong quyền xem
        matched_stmt = _apply_ticket_list_filters(
            select(recon_support_ticket.c.ID, recon_support_ticket.c.PARENT_TICKET_ID).order_by(
                recon_support_ticket.c.UPDATED_AT.desc(),
                recon_support_ticket.c.ID.desc(),
            ),
            **root_kwargs,
        )
        matched_rows = conn.execute(matched_stmt).all()
        matched_ids = {int(r[0]) for r in matched_rows}
        root_ids: list[int] = []
        seen_roots: set[int] = set()
        for r in matched_rows:
            tid = int(r[0])
            pid = int(r[1]) if r[1] is not None else None
            if pid is None:
                if tid not in seen_roots:
                    seen_roots.add(tid)
                    root_ids.append(tid)
            elif pid not in matched_ids:
                # Nếu lọc trúng việc con mà cha không khớp bộ lọc -> tìm cha gốc trực tiếp
                chain = get_parent_ancestor_chain(conn, pid, max_hops=5)
                top_id = chain[-1] if chain else pid
                if top_id not in seen_roots:
                    seen_roots.add(top_id)
                    root_ids.append(top_id)
        total = len(root_ids)
        if total == 0:
            return [], 0
        offset = max(0, (int(page) - 1) * int(page_size))
        page_root_ids = root_ids[offset : offset + int(page_size)]
    else:
        return list_support_tickets_paged(conn, page=page, page_size=page_size, **filter_kwargs)

    # Kéo các root + toàn bộ hậu duệ (tối đa 5 cấp)
    all_rows_by_id: dict[int, dict[str, Any]] = {}
    for batch in chunked_ints(page_root_ids):
        r_rows = conn.execute(select(recon_support_ticket).where(recon_support_ticket.c.ID.in_(batch))).mappings().all()
        for rr in r_rows:
            all_rows_by_id[int(rr["ID"])] = dict(rr)

    frontier = list(page_root_ids)
    for _depth in range(5):
        if not frontier:
            break
        next_frontier: list[int] = []
        for batch in chunked_ints(frontier):
            c_rows = (
                conn.execute(
                    select(recon_support_ticket)
                    .where(recon_support_ticket.c.PARENT_TICKET_ID.in_(batch))
                    .order_by(recon_support_ticket.c.ID.asc())
                )
                .mappings()
                .all()
            )
            for cr in c_rows:
                cid = int(cr["ID"])
                if cid not in all_rows_by_id:
                    all_rows_by_id[cid] = dict(cr)
                    next_frontier.append(cid)
        frontier = next_frontier

    hydrated = _hydrate_ticket_items(conn, list(all_rows_by_id.values()))
    by_id = {int(it["ID"]): it for it in hydrated}
    children_of: dict[int, list[dict[str, Any]]] = {}
    for it in hydrated:
        pid_raw = it.get("PARENT_TICKET_ID")
        if pid_raw is not None and int(pid_raw) in by_id:
            children_of.setdefault(int(pid_raw), []).append(it)

    ordered: list[dict[str, Any]] = []

    def _walk(node_id: int, depth: int) -> None:
        node = by_id.get(node_id)
        if node is None:
            return
        kids = sorted(children_of.get(node_id, []), key=lambda x: int(x["ID"]))
        node["tree_depth"] = depth
        node["has_children"] = len(kids) > 0
        ordered.append(node)
        for k in kids:
            _walk(int(k["ID"]), depth + 1)

    for rid in page_root_ids:
        _walk(rid, 0)
    return ordered, total


def list_support_tickets_paged(
    conn: Connection,
    *,
    page: int = 1,
    page_size: int = 20,
    **filter_kwargs: Any,
) -> tuple[list[dict[str, Any]], int]:
    count_stmt = _apply_ticket_list_filters(select(func.count(recon_support_ticket.c.ID)), **filter_kwargs)
    total = int(conn.execute(count_stmt).scalar() or 0)
    if total == 0:
        return [], 0

    data_stmt = _apply_ticket_list_filters(
        select(recon_support_ticket).order_by(
            recon_support_ticket.c.UPDATED_AT.desc(),
            recon_support_ticket.c.ID.desc(),
        ),
        **filter_kwargs,
    )
    offset = max(0, (int(page) - 1) * int(page_size))
    rows = conn.execute(data_stmt.offset(offset).limit(int(page_size))).mappings().all()
    return _hydrate_ticket_items(conn, rows), total


def list_support_tickets(
    conn: Connection,
    *,
    limit: int = 100,
    **filter_kwargs: Any,
) -> list[dict[str, Any]]:
    stmt = _apply_ticket_list_filters(
        select(recon_support_ticket).order_by(
            recon_support_ticket.c.UPDATED_AT.desc(),
            recon_support_ticket.c.ID.desc(),
        ),
        **filter_kwargs,
    )
    rows = conn.execute(stmt.limit(limit)).mappings().all()
    return _hydrate_ticket_items(conn, rows)


def get_support_ticket(conn: Connection, ticket_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_support_ticket).where(recon_support_ticket.c.ID == int(ticket_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    out = dict(row)

    uid_list: list[int] = []
    if out.get("ASSIGNEE_USER_ID") is not None:
        uid_list.append(int(out["ASSIGNEE_USER_ID"]))
    if out.get("APPROVER_USER_ID") is not None:
        uid_list.append(int(out["APPROVER_USER_ID"]))

    subtasks = (
        conn.execute(
            select(recon_support_ticket)
            .where(recon_support_ticket.c.PARENT_TICKET_ID == int(ticket_id))
            .order_by(recon_support_ticket.c.ID.asc())
        )
        .mappings()
        .all()
    )
    ext_reqs = (
        conn.execute(
            select(recon_support_ext_req)
            .where(recon_support_ext_req.c.TICKET_ID == int(ticket_id))
            .order_by(recon_support_ext_req.c.CREATED_AT.desc(), recon_support_ext_req.c.ID.desc())
        )
        .mappings()
        .all()
    )
    for st in subtasks:
        if st.get("ASSIGNEE_USER_ID") is not None:
            uid_list.append(int(st["ASSIGNEE_USER_ID"]))
    for er in ext_reqs:
        uid_list.append(int(er["REQUESTER_USER_ID"]))
        uid_list.append(int(er["APPROVER_USER_ID"]))

    umap = _batch_user_map(conn, uid_list)
    aid = int(out["ASSIGNEE_USER_ID"]) if out.get("ASSIGNEE_USER_ID") is not None else None
    apid = int(out["APPROVER_USER_ID"]) if out.get("APPROVER_USER_ID") is not None else None
    out["assignee_username"] = umap[aid]["username"] if aid and aid in umap else None
    out["assignee_full_name"] = umap[aid]["full_name"] if aid and aid in umap else None
    out["approver_username"] = umap[apid]["username"] if apid and apid in umap else None
    out["approver_full_name"] = umap[apid]["full_name"] if apid and apid in umap else None

    parent_row = None
    if out.get("PARENT_TICKET_ID") is not None:
        pr = (
            conn.execute(
                select(
                    recon_support_ticket.c.ID,
                    recon_support_ticket.c.TICKET_CODE,
                    recon_support_ticket.c.TITLE,
                    recon_support_ticket.c.STATUS,
                    recon_support_ticket.c.TICKET_KIND,
                ).where(recon_support_ticket.c.ID == int(out["PARENT_TICKET_ID"]))
            )
            .mappings()
            .first()
        )
        parent_row = dict(pr) if pr is not None else None
    out["parent_ticket"] = parent_row

    collab_map = get_ticket_collaborators_map(conn, [int(ticket_id)])
    out["collaborators"] = collab_map.get(int(ticket_id), [])

    subtask_list: list[dict[str, Any]] = []
    for st in subtasks:
        st_d = dict(st)
        sa_id = int(st_d["ASSIGNEE_USER_ID"]) if st_d.get("ASSIGNEE_USER_ID") is not None else None
        st_d["assignee_username"] = umap[sa_id]["username"] if sa_id and sa_id in umap else None
        st_d["assignee_full_name"] = umap[sa_id]["full_name"] if sa_id and sa_id in umap else None
        subtask_list.append(st_d)
    out["subtasks"] = subtask_list
    out["subtask_total"] = len(subtask_list)
    out["subtask_done"] = sum(1 for s in subtask_list if s.get("STATUS") in ("VERIFIED", "CLOSED"))

    chk_rows = (
        conn.execute(
            select(recon_support_checklist)
            .where(recon_support_checklist.c.TICKET_ID == int(ticket_id))
            .order_by(recon_support_checklist.c.SORT_ORDER.asc(), recon_support_checklist.c.ID.asc())
        )
        .mappings()
        .all()
    )
    out["checklist"] = [dict(c) for c in chk_rows]
    out["checklist_total"] = len(out["checklist"])
    out["checklist_done"] = sum(1 for c in out["checklist"] if str(c.get("IS_DONE") or "") == "Y")

    ext_list: list[dict[str, Any]] = []
    for er in ext_reqs:
        erd = dict(er)
        req_u = umap.get(int(erd["REQUESTER_USER_ID"]), {})
        app_u = umap.get(int(erd["APPROVER_USER_ID"]), {})
        erd["requester_username"] = req_u.get("username")
        erd["requester_full_name"] = req_u.get("full_name")
        erd["approver_username"] = app_u.get("username")
        erd["approver_full_name"] = app_u.get("full_name")
        ext_list.append(erd)
    out["extension_requests"] = ext_list
    out["pending_extension_count"] = sum(1 for er in ext_list if str(er.get("STATUS") or "") == "PENDING")

    evt_rows = (
        conn.execute(
            select(recon_support_event)
            .where(recon_support_event.c.TICKET_ID == int(ticket_id))
            .order_by(recon_support_event.c.CREATED_AT.desc(), recon_support_event.c.ID.desc())
        )
        .mappings()
        .all()
    )
    out["events"] = [dict(e) for e in evt_rows]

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


def update_support_ticket_fields(
    conn: Connection,
    *,
    ticket_id: int,
    values: dict[str, Any],
    expected_row_version: int,
) -> bool:
    payload = dict(values)
    payload["ROW_VERSION"] = int(expected_row_version) + 1
    res = conn.execute(
        update(recon_support_ticket)
        .where(
            recon_support_ticket.c.ID == int(ticket_id),
            recon_support_ticket.c.ROW_VERSION == int(expected_row_version),
        )
        .values(**payload)
    )
    return int(res.rowcount or 0) > 0


def update_support_ticket_triage(
    conn: Connection,
    *,
    ticket_id: int,
    team_code: str | None,
    priority: str | None,
    status: str,
    assignee_user_id: int | None,
    approver_user_id: int | None = None,
    start_date: date | None = None,
    due_date: date | None = None,
    original_due_date: date | None = None,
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
        "UPDATED_AT": now,
    }
    if priority is not None:
        vals["PRIORITY"] = priority
    if approver_user_id is not None:
        vals["APPROVER_USER_ID"] = int(approver_user_id)
    if start_date is not None:
        vals["START_DATE"] = start_date
    if due_date is not None:
        vals["DUE_DATE"] = due_date
    if original_due_date is not None:
        vals["ORIGINAL_DUE_DATE"] = original_due_date
    return update_support_ticket_fields(
        conn,
        ticket_id=ticket_id,
        values=vals,
        expected_row_version=expected_row_version,
    )


def get_parent_ancestor_chain(
    conn: Connection,
    start_parent_id: int | None,
    *,
    max_hops: int = 10,
) -> list[int]:
    """Lấy chuỗi ID tổ tiên từ parent trực tiếp lên gốc (giới hạn bước để tránh vòng vô tận)."""
    chain: list[int] = []
    cur = int(start_parent_id) if start_parent_id is not None else None
    for _ in range(max_hops):
        if cur is None:
            break
        row = (
            conn.execute(
                select(recon_support_ticket.c.ID, recon_support_ticket.c.PARENT_TICKET_ID).where(
                    recon_support_ticket.c.ID == cur
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            break
        chain.append(int(row["ID"]))
        next_pid = row.get("PARENT_TICKET_ID")
        if next_pid is None or int(next_pid) in chain:
            if next_pid is not None and int(next_pid) in chain:
                chain.append(int(next_pid))
            break
        cur = int(next_pid)
    return chain


def sync_ticket_collaborators(
    conn: Connection,
    *,
    ticket_id: int,
    user_ids: list[int],
    added_by: str,
    now: datetime,
) -> tuple[list[int], list[int]]:
    """Đồng bộ bảng RECON_SUPPORT_COLLAB; trả (added_ids, removed_ids)."""
    target_set = {int(u) for u in user_ids}
    existing_rows = conn.execute(
        select(recon_support_collab.c.USER_ID).where(recon_support_collab.c.TICKET_ID == int(ticket_id))
    ).all()
    existing_set = {int(r[0]) for r in existing_rows}

    to_add = sorted(target_set - existing_set)
    to_remove = sorted(existing_set - target_set)

    if to_remove:
        conn.execute(
            delete(recon_support_collab).where(
                recon_support_collab.c.TICKET_ID == int(ticket_id),
                recon_support_collab.c.USER_ID.in_(to_remove),
            )
        )
    for uid in to_add:
        conn.execute(
            recon_support_collab.insert().values(
                TICKET_ID=int(ticket_id),
                USER_ID=uid,
                ADDED_BY=added_by[:60],
                CREATED_AT=now,
            )
        )
    return to_add, to_remove


def insert_ticket_event(
    conn: Connection,
    *,
    ticket_id: int,
    actor_username: str,
    event_code: str,
    detail: dict[str, Any] | None = None,
    now: datetime,
) -> int:
    detail_json = json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None
    res = conn.execute(
        recon_support_event.insert().values(
            TICKET_ID=int(ticket_id),
            ACTOR_USERNAME=actor_username[:60],
            EVENT_CODE=event_code[:50],
            DETAIL_JSON=detail_json,
            CREATED_AT=now,
        )
    )
    return pk_from_insert(res)


def insert_checklist_item(
    conn: Connection,
    *,
    ticket_id: int,
    title: str,
    is_done: bool,
    sort_order: int,
    done_by: str | None,
    now: datetime,
) -> int:
    res = conn.execute(
        recon_support_checklist.insert().values(
            TICKET_ID=int(ticket_id),
            TITLE=title[:300],
            IS_DONE="Y" if is_done else "N",
            SORT_ORDER=int(sort_order),
            DONE_BY=done_by[:60] if (is_done and done_by) else None,
            DONE_AT=now if is_done else None,
            CREATED_AT=now,
        )
    )
    return pk_from_insert(res)


def get_checklist_item(conn: Connection, item_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_support_checklist).where(recon_support_checklist.c.ID == int(item_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def update_checklist_item_done(
    conn: Connection,
    *,
    item_id: int,
    is_done: bool,
    done_by: str,
    now: datetime,
) -> None:
    conn.execute(
        update(recon_support_checklist)
        .where(recon_support_checklist.c.ID == int(item_id))
        .values(
            IS_DONE="Y" if is_done else "N",
            DONE_BY=done_by[:60] if is_done else None,
            DONE_AT=now if is_done else None,
        )
    )


def delete_checklist_item(conn: Connection, item_id: int) -> None:
    conn.execute(delete(recon_support_checklist).where(recon_support_checklist.c.ID == int(item_id)))


def get_pending_extension_for_ticket(conn: Connection, ticket_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_support_ext_req).where(
                recon_support_ext_req.c.TICKET_ID == int(ticket_id),
                recon_support_ext_req.c.STATUS == "PENDING",
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def insert_extension_request(
    conn: Connection,
    *,
    ticket_id: int,
    requester_user_id: int,
    approver_user_id: int,
    old_due_date: date,
    requested_due_date: date,
    reason: str,
    now: datetime,
) -> int:
    res = conn.execute(
        recon_support_ext_req.insert().values(
            TICKET_ID=int(ticket_id),
            REQUESTER_USER_ID=int(requester_user_id),
            APPROVER_USER_ID=int(approver_user_id),
            OLD_DUE_DATE=old_due_date,
            REQUESTED_DUE_DATE=requested_due_date,
            REASON=reason,
            STATUS="PENDING",
            CREATED_AT=now,
        )
    )
    return pk_from_insert(res)


def get_extension_request(conn: Connection, ext_req_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_support_ext_req).where(recon_support_ext_req.c.ID == int(ext_req_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def update_extension_request_review(
    conn: Connection,
    *,
    ext_req_id: int,
    status: str,
    review_note: str | None,
    reviewed_by: str,
    now: datetime,
) -> bool:
    res = conn.execute(
        update(recon_support_ext_req)
        .where(
            recon_support_ext_req.c.ID == int(ext_req_id),
            recon_support_ext_req.c.STATUS == "PENDING",
        )
        .values(
            STATUS=status,
            REVIEW_NOTE=review_note,
            REVIEWED_BY=reviewed_by[:60],
            REVIEWED_AT=now,
        )
    )
    return int(res.rowcount or 0) > 0


def void_pending_extensions_for_ticket(
    conn: Connection, *, ticket_id: int, actor_username: str, now: datetime
) -> int:
    res = conn.execute(
        update(recon_support_ext_req)
        .where(
            recon_support_ext_req.c.TICKET_ID == int(ticket_id),
            recon_support_ext_req.c.STATUS == "PENDING",
        )
        .values(
            STATUS="VOID",
            REVIEW_NOTE="Tự hủy do thông tin phiếu được cập nhật.",
            REVIEWED_BY=actor_username[:60],
            REVIEWED_AT=now,
        )
    )
    return int(res.rowcount or 0)


def reassign_pending_extension_approver(conn: Connection, *, ticket_id: int, new_approver_user_id: int) -> int:
    res = conn.execute(
        update(recon_support_ext_req)
        .where(
            recon_support_ext_req.c.TICKET_ID == int(ticket_id),
            recon_support_ext_req.c.STATUS == "PENDING",
        )
        .values(APPROVER_USER_ID=int(new_approver_user_id))
    )
    return int(res.rowcount or 0)


def recalculate_parent_progress_chain(
    conn: Connection,
    *,
    child_ticket_id: int,
    now: datetime,
) -> None:
    """Tính lại % tiến độ cho chuỗi việc cha từ trung bình cộng % con chưa hủy."""
    cur = (
        conn.execute(select(recon_support_ticket.c.PARENT_TICKET_ID).where(recon_support_ticket.c.ID == int(child_ticket_id)))
        .first()
    )
    parent_id = int(cur[0]) if cur and cur[0] is not None else None
    seen: set[int] = set()
    for _ in range(5):
        if parent_id is None or parent_id in seen:
            break
        seen.add(parent_id)
        kids = (
            conn.execute(
                select(recon_support_ticket.c.ID, recon_support_ticket.c.STATUS, recon_support_ticket.c.PROGRESS_PCT)
                .where(recon_support_ticket.c.PARENT_TICKET_ID == parent_id)
            )
            .mappings()
            .all()
        )
        avg_pct = compute_parent_progress_from_children([dict(k) for k in kids])
        if avg_pct is not None:
            conn.execute(
                update(recon_support_ticket)
                .where(recon_support_ticket.c.ID == parent_id)
                .values(PROGRESS_PCT=avg_pct, UPDATED_AT=now)
            )
        nxt = (
            conn.execute(select(recon_support_ticket.c.PARENT_TICKET_ID).where(recon_support_ticket.c.ID == parent_id))
            .first()
        )
        parent_id = int(nxt[0]) if nxt and nxt[0] is not None else None


def cascade_cancel_descendants(
    conn: Connection,
    *,
    root_ticket_id: int,
    reason: str,
    actor_username: str,
    now: datetime,
) -> list[dict[str, Any]]:
    """Hủy toàn bộ việc con chưa hoàn tất (!= VERIFIED/CLOSED/CANCELLED) khi hủy việc cha."""
    terminal = {"VERIFIED", "CLOSED", "CANCELLED"}
    cancelled_rows: list[dict[str, Any]] = []
    frontier = [int(root_ticket_id)]
    seen: set[int] = {int(root_ticket_id)}
    for _ in range(5):
        if not frontier:
            break
        next_frontier: list[int] = []
        for batch in chunked_ints(frontier):
            kids = (
                conn.execute(
                    select(recon_support_ticket).where(recon_support_ticket.c.PARENT_TICKET_ID.in_(batch))
                )
                .mappings()
                .all()
            )
            for k in kids:
                kid = int(k["ID"])
                if kid in seen:
                    continue
                seen.add(kid)
                next_frontier.append(kid)
                if str(k.get("STATUS") or "").upper() not in terminal:
                    conn.execute(
                        update(recon_support_ticket)
                        .where(recon_support_ticket.c.ID == kid)
                        .values(
                            STATUS="CANCELLED",
                            CANCEL_REASON=reason,
                            UPDATED_AT=now,
                            ROW_VERSION=recon_support_ticket.c.ROW_VERSION + 1,
                        )
                    )
                    void_pending_extensions_for_ticket(conn, ticket_id=kid, actor_username=actor_username, now=now)
                    cancelled_rows.append(dict(k))
        frontier = next_frontier
    return cancelled_rows


def insert_ticket_comment(
    conn: Connection,
    *,
    ticket_id: int,
    author_username: str,
    body: str,
    now: datetime,
    reply_to_comment_id: int | None = None,
    attachment_id: int | None = None,
) -> int:
    res = conn.execute(
        recon_support_comment.insert().values(
            TICKET_ID=int(ticket_id),
            AUTHOR_USERNAME=author_username[:60],
            BODY=body,
            REPLY_TO_COMMENT_ID=int(reply_to_comment_id) if reply_to_comment_id is not None else None,
            ATTACHMENT_ID=int(attachment_id) if attachment_id is not None else None,
            IS_DELETED="N",
            CREATED_AT=now,
        )
    )
    conn.execute(
        update(recon_support_ticket)
        .where(recon_support_ticket.c.ID == int(ticket_id))
        .values(UPDATED_AT=now)
    )
    return pk_from_insert(res)


def soft_delete_ticket_comment_row(conn: Connection, *, comment_id: int) -> None:
    conn.execute(
        update(recon_support_comment)
        .where(recon_support_comment.c.ID == int(comment_id))
        .values(IS_DELETED="Y", BODY="[Tin nhắn đã thu hồi]")
    )


def get_ticket_comment(conn: Connection, comment_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_support_comment).where(recon_support_comment.c.ID == int(comment_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def update_ticket_comment_body(conn: Connection, *, comment_id: int, body: str) -> None:
    conn.execute(
        update(recon_support_comment).where(recon_support_comment.c.ID == int(comment_id)).values(BODY=body)
    )


def get_support_attachment_with_ticket(conn: Connection, attachment_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(
                recon_support_attachment,
                recon_support_ticket.c.REPORTER_USERNAME,
                recon_support_ticket.c.ASSIGNEE_USER_ID,
                recon_support_ticket.c.APPROVER_USER_ID,
                recon_support_ticket.c.TICKET_KIND,
                recon_support_ticket.c.TICKET_CODE,
            )
            .join(recon_support_ticket, recon_support_ticket.c.ID == recon_support_attachment.c.TICKET_ID)
            .where(recon_support_attachment.c.ID == int(attachment_id))
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def get_users_summary_map(conn: Connection, user_ids: list[int]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for batch in chunked_ints(sorted(set(int(u) for u in user_ids))):
        rows = (
            conn.execute(
                select(recon_user.c.ID, recon_user.c.USERNAME, recon_user.c.FULL_NAME, recon_user.c.IS_ACTIVE).where(
                    recon_user.c.ID.in_(batch)
                )
            )
            .mappings()
            .all()
        )
        for r in rows:
            out[int(r["ID"])] = dict(r)
    return out


def get_user_summary(conn: Connection, user_id: int) -> dict[str, Any] | None:
    return get_users_summary_map(conn, [user_id]).get(int(user_id))


def list_active_tickets_with_due(
    conn: Connection,
    *,
    terminal_statuses: Sequence[str],
) -> list[dict[str, Any]]:
    """Lấy danh sách phiếu còn mở có Hạn xử lý (phục vụ Worker nhắc hạn SLA)."""
    stmt = (
        select(
            recon_support_ticket.c.ID,
            recon_support_ticket.c.TICKET_CODE,
            recon_support_ticket.c.TITLE,
            recon_support_ticket.c.STATUS,
            recon_support_ticket.c.PRIORITY,
            recon_support_ticket.c.DUE_DATE,
            recon_support_ticket.c.ASSIGNEE_USER_ID,
            recon_support_ticket.c.APPROVER_USER_ID,
            recon_support_ticket.c.REPORTER_USERNAME,
        )
        .where(
            recon_support_ticket.c.DUE_DATE.is_not(None),
            recon_support_ticket.c.STATUS.notin_(list(terminal_statuses)),
        )
        .order_by(recon_support_ticket.c.DUE_DATE.asc(), recon_support_ticket.c.ID.asc())
    )
    rows = conn.execute(stmt).mappings().all()
    out = [dict(r) for r in rows]
    if not out:
        return out
    uids: list[int] = []
    for r in out:
        if r.get("ASSIGNEE_USER_ID") is not None:
            uids.append(int(r["ASSIGNEE_USER_ID"]))
        if r.get("APPROVER_USER_ID") is not None:
            uids.append(int(r["APPROVER_USER_ID"]))
    umap = get_users_summary_map(conn, uids)
    for r in out:
        aid = int(r["ASSIGNEE_USER_ID"]) if r.get("ASSIGNEE_USER_ID") is not None else None
        apid = int(r["APPROVER_USER_ID"]) if r.get("APPROVER_USER_ID") is not None else None
        r["assignee_username"] = umap[aid]["USERNAME"] if (aid is not None and aid in umap) else None
        r["approver_username"] = umap[apid]["USERNAME"] if (apid is not None and apid in umap) else None
    return out


def list_sent_bug_sla_notifications(
    conn: Connection,
    *,
    related_type: str,
) -> set[tuple[int, str, int]]:
    """Tập `(USER_ID, TYPE, RELATED_ID)` đã bắn thông báo SLA Bug trong ngày để chống trùng."""
    rows = conn.execute(
        select(
            recon_notification.c.USER_ID,
            recon_notification.c.TYPE,
            recon_notification.c.RELATED_ID,
        ).where(
            recon_notification.c.RELATED_TYPE == related_type,
            recon_notification.c.TYPE.in_(["OPS_BUG_DUE_SOON", "OPS_BUG_OVERDUE"]),
            recon_notification.c.RELATED_ID.is_not(None),
        )
    ).all()
    return {(int(r[0]), str(r[1]), int(r[2])) for r in rows}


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
