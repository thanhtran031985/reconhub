"""Nghiệp vụ Nhật ký chạy, Giám sát lỗi Hệ thống/AI & Báo lỗi Toàn cục (Task 1004)."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.engine.ops_telemetry import (
    compute_error_fingerprint,
    mask_sensitive_payload,
    mask_sensitive_text,
    validate_image_magic_bytes,
)
from app.repo.ops_incident_repo import (
    get_support_attachment_with_ticket,
    get_support_ticket,
    get_system_event,
    get_user_summary,
    insert_support_attachment,
    insert_support_ticket,
    insert_ticket_comment,
    list_active_users_for_assign,
    update_support_ticket_triage,
    upsert_system_event,
)
from app.repo.ops_incident_repo import (
    list_support_tickets as repo_list_support_tickets,
)
from app.repo.ops_incident_repo import (
    list_system_events as repo_list_system_events,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ops_incident import (
    OpsClientErrorDTO,
    OpsSupportTicketCreateDTO,
    OpsSupportTicketFilterDTO,
    OpsSysEventFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketEscalateDTO,
    OpsTicketTriageDTO,
    normalize_page_path,
)
from app.services import logger, service
from app.services.lookup import ensure_default_lookup_data, list_active_lookup_codes
from app.services.notification import notify_admins, notify_user
from app.services.perm import is_admin as _is_admin
from app.services.perm import require_admin, requires_menu

DEFAULT_SUPPORT_TEAMS: list[dict[str, str]] = [
    {"code": "UI", "label": "UI / Giao diện", "color": "blue", "icon": "lucide:layout"},
    {"code": "BACKEND", "label": "Backend / Nghiệp vụ", "color": "teal", "icon": "lucide:server"},
    {"code": "AI", "label": "AI / Ollama", "color": "purple", "icon": "lucide:sparkles"},
    {"code": "DATA", "label": "Dữ liệu / Oracle", "color": "orange", "icon": "lucide:database"},
    {"code": "INFRA", "label": "Hệ thống / Hạ tầng", "color": "gray", "icon": "lucide:cpu"},
]


def _iso(dt: Any) -> str | None:
    if isinstance(dt, datetime):
        return dt.isoformat()
    return str(dt) if dt is not None else None


def _serialize_event(row: dict[str, Any], *, include_detail: bool = False) -> dict[str, Any]:
    out = {
        "id": int(row["ID"]),
        "event_type": str(row["EVENT_TYPE"]),
        "request_id": row.get("REQUEST_ID"),
        "error_code": row.get("ERROR_CODE"),
        "error_fingerprint": str(row.get("ERROR_FINGERPRINT") or ""),
        "occurrence_count": int(row.get("OCCURRENCE_COUNT") or 1),
        "page_path": row.get("PAGE_PATH"),
        "user_name": row.get("USER_NAME"),
        "summary": str(row.get("SUMMARY") or ""),
        "question_text": row.get("QUESTION_TEXT"),
        "answer_text": row.get("ANSWER_TEXT"),
        "duration_ms": int(row["DURATION_MS"]) if row.get("DURATION_MS") is not None else None,
        "ai_msg_id": int(row["AI_MSG_ID"]) if row.get("AI_MSG_ID") is not None else None,
        "first_seen_at": _iso(row.get("FIRST_SEEN_AT")),
        "last_seen_at": _iso(row.get("LAST_SEEN_AT")),
        "linked_ticket_count": int(row.get("linked_ticket_count") or 0),
    }
    if include_detail:
        trace_raw = row.get("TRACE_JSON")
        trace_obj: Any = None
        if isinstance(trace_raw, str) and trace_raw.strip():
            try:
                trace_obj = json.loads(trace_raw)
            except Exception:
                trace_obj = trace_raw
        out["trace"] = trace_obj
        out["trace_json"] = trace_raw
        out["stacktrace_masked"] = row.get("STACKTRACE_MASKED")
        out["linked_tickets"] = [
            {
                "id": int(t["ID"]),
                "ticket_code": str(t["TICKET_CODE"]),
                "status": str(t["STATUS"]),
                "team_code": t.get("TEAM_CODE"),
            }
            for t in (row.get("linked_tickets") or [])
        ]
    return out


def _serialize_attachment(att: dict[str, Any]) -> dict[str, Any]:
    att_id = int(att["ID"])
    return {
        "id": att_id,
        "ticket_id": int(att["TICKET_ID"]),
        "file_name": str(att["FILE_NAME"]),
        "mime_type": str(att["MIME_TYPE"]),
        "size_bytes": int(att["SIZE_BYTES"]),
        "uploaded_by": str(att["UPLOADED_BY"]),
        "created_at": _iso(att.get("CREATED_AT")),
        "preview_url": f"/download/support-attachment/{att_id}?inline=1",
        "download_url": f"/download/support-attachment/{att_id}",
    }


def _serialize_comment(cmt: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(cmt["ID"]),
        "ticket_id": int(cmt["TICKET_ID"]),
        "author_username": str(cmt["AUTHOR_USERNAME"]),
        "body": str(cmt["BODY"]),
        "created_at": _iso(cmt.get("CREATED_AT")),
    }


def _serialize_ticket(row: dict[str, Any], *, include_detail: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "ticket_code": str(row["TICKET_CODE"]),
        "source": str(row["SOURCE"]),
        "linked_event_id": int(row["LINKED_EVENT_ID"]) if row.get("LINKED_EVENT_ID") is not None else None,
        "request_id": row.get("REQUEST_ID"),
        "page_path": row.get("PAGE_PATH"),
        "browser_info": row.get("BROWSER_INFO"),
        "team_code": row.get("TEAM_CODE"),
        "priority": str(row["PRIORITY"]),
        "status": str(row["STATUS"]),
        "reporter_username": str(row["REPORTER_USERNAME"]),
        "assignee_user_id": int(row["ASSIGNEE_USER_ID"]) if row.get("ASSIGNEE_USER_ID") is not None else None,
        "assignee_username": row.get("assignee_username"),
        "assignee_full_name": row.get("assignee_full_name"),
        "title": str(row["TITLE"]),
        "description": str(row["DESCRIPTION"] or ""),
        "root_cause": row.get("ROOT_CAUSE"),
        "fix_guide": row.get("FIX_GUIDE"),
        "row_version": int(row.get("ROW_VERSION") or 1),
        "created_at": _iso(row.get("CREATED_AT")),
        "updated_at": _iso(row.get("UPDATED_AT")),
        "attachment_count": int(row.get("attachment_count") or len(row.get("attachments") or [])),
        "comment_count": int(row.get("comment_count") or len(row.get("comments") or [])),
    }
    if include_detail:
        out["attachments"] = [_serialize_attachment(a) for a in (row.get("attachments") or [])]
        out["comments"] = [_serialize_comment(c) for c in (row.get("comments") or [])]
    return out


def _decode_attachment_bytes(raw_b64: str) -> bytes:
    cleaned = str(raw_b64 or "").strip()
    if "," in cleaned and cleaned.lower().startswith("data:"):
        cleaned = cleaned.split(",", 1)[1].strip()
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Dữ liệu ảnh base64 không hợp lệ.") from exc


def _resolve_storage_dir() -> Path:
    settings = get_settings()
    base = Path(settings.RECON_STORAGE_DIR).resolve()
    target = (base / "support_attachments").resolve()
    if not target.is_relative_to(base):
        raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Thư mục lưu ảnh không hợp lệ.")
    target.mkdir(parents=True, exist_ok=True)
    return target


def record_system_event(
    *,
    event_type: str,
    summary: str,
    request_id: str | None = None,
    error_code: str | None = None,
    fingerprint_seed: str | None = None,
    page_path: str | None = None,
    user_name: str | None = None,
    question_text: str | None = None,
    answer_text: str | None = None,
    duration_ms: int | None = None,
    trace_payload: Any = None,
    stacktrace: str | None = None,
    ai_msg_id: int | None = None,
    dedup_by_fingerprint: bool = True,
) -> int | None:
    """Hàm nội bộ fail-safe ghi nhật ký hệ thống / AI Analyst; không bao giờ raise làm hỏng luồng chính."""
    try:
        masked_summary = mask_sensitive_text(summary, max_len=500)
        masked_stack = mask_sensitive_text(stacktrace, max_len=16000) if stacktrace else None
        masked_trace_str: str | None = None
        if trace_payload is not None:
            safe_obj = mask_sensitive_payload(trace_payload)
            masked_trace_str = json.dumps(safe_obj, ensure_ascii=False, default=str)[:32000]
        fp = compute_error_fingerprint(event_type, fingerprint_seed or masked_summary)
        eng = get_recon_engine()
        now = utc_now_naive()
        with eng.begin() as conn:
            return upsert_system_event(
                conn,
                event_type=event_type,
                request_id=request_id,
                error_code=error_code,
                error_fingerprint=fp,
                page_path=normalize_page_path(page_path),
                user_name=user_name,
                summary=masked_summary,
                question_text=mask_sensitive_text(question_text, max_len=4000) if question_text else None,
                answer_text=mask_sensitive_text(answer_text, max_len=8000) if answer_text else None,
                duration_ms=duration_ms,
                trace_json=masked_trace_str,
                stacktrace_masked=masked_stack,
                ai_msg_id=ai_msg_id,
                now=now,
                dedup_by_fingerprint=dedup_by_fingerprint,
            )
    except Exception as exc:  # noqa: BLE001 — Telemetry fail-safe
        logger.warning("ops_telemetry_record_failed", event_type=event_type, error=str(exc))
        return None


def sync_ai_run_event(
    *,
    user_name: str,
    question: str,
    answer: str | None,
    duration_ms: int,
    ai_msg_id: int,
    trace_payload: dict[str, Any] | None,
    compiled_sql: str | None = None,
    status: str = "OK",
    error_code: str | None = None,
    error_message: str | None = None,
) -> int | None:
    """Đồng bộ kết quả chạy AI Analyst sang RECON_SYS_EVENT_LOG để Admin tra cứu tập trung."""
    summary = (
        f"[AI {status}] {question[:180]}"
        if status == "OK"
        else f"[AI {status}] {error_code or 'ERROR'}: {(error_message or question)[:180]}"
    )
    enriched_trace = dict(trace_payload or {})
    if compiled_sql:
        enriched_trace["compiled_sql"] = compiled_sql
    enriched_trace["status"] = status
    if error_message:
        enriched_trace["error_message"] = error_message
    return record_system_event(
        event_type="AI_RUN",
        summary=summary,
        request_id=f"ai-{ai_msg_id}",
        error_code=error_code,
        fingerprint_seed=f"AI_RUN|{ai_msg_id}|{status}",
        page_path="/ai-analyst",
        user_name=user_name,
        question_text=question,
        answer_text=answer or error_message,
        duration_ms=duration_ms,
        trace_payload=enriched_trace,
        stacktrace=error_message if status != "OK" else None,
        ai_msg_id=ai_msg_id,
        dedup_by_fingerprint=False,
    )


@service
@requires_menu("ops_incidents")
def list_system_events(ctx: Ctx, filters: OpsSysEventFilterDTO | None = None) -> dict[str, Any]:
    require_admin(ctx)
    f = filters or OpsSysEventFilterDTO()
    eng = get_recon_engine()
    with eng.connect() as conn:
        rows = repo_list_system_events(conn, event_type=f.event_type, search=f.search, limit=f.limit)
    return {"items": [_serialize_event(r) for r in rows]}


@service
@requires_menu("ops_incidents")
def get_system_event_detail(ctx: Ctx, event_id: int) -> dict[str, Any]:
    require_admin(ctx)
    eng = get_recon_engine()
    with eng.connect() as conn:
        row = get_system_event(conn, event_id)
    if row is None:
        raise ServiceError(ErrorCode.OPS_EVENT_NOT_FOUND, "Không tìm thấy dòng nhật ký hệ thống.")
    return _serialize_event(row, include_detail=True)


@service
def record_client_error(ctx: Ctx | None, dto: OpsClientErrorDTO) -> dict[str, Any]:
    """Nhận lỗi JavaScript runtime gửi từ trình duyệt và gắn request_id để người dùng báo lỗi."""
    req_id = f"ui-{uuid.uuid4().hex[:10]}"
    user_name = ctx.username if ctx is not None else "anonymous"
    event_id = record_system_event(
        event_type="UI_CLIENT_ERROR",
        summary=dto.message,
        request_id=req_id,
        error_code="UI_RUNTIME_ERROR",
        fingerprint_seed=dto.message,
        page_path=dto.page_path,
        user_name=user_name,
        trace_payload={"browser_info": dto.browser_info, "page_path": dto.page_path},
        stacktrace=dto.stack,
        dedup_by_fingerprint=True,
    )
    return {"id": event_id, "request_id": req_id}


def _check_ticket_access(ctx: Ctx, ticket: dict[str, Any]) -> None:
    if _is_admin(ctx):
        return
    is_reporter = str(ticket.get("REPORTER_USERNAME") or "") == ctx.username
    assignee_uid = ticket.get("ASSIGNEE_USER_ID")
    is_assignee = assignee_uid is not None and int(assignee_uid) == ctx.user_id
    if not (is_reporter or is_assignee):
        raise ServiceError(ErrorCode.FORBIDDEN, "Bạn không có quyền xem hoặc thao tác phiếu hỗ trợ này.")


@service
def create_support_ticket(ctx: Ctx, dto: OpsSupportTicketCreateDTO) -> dict[str, Any]:
    """Cho phép mọi người dùng đã đăng nhập báo lỗi từ bất kỳ màn hình nào."""
    eng = get_recon_engine()
    now = utc_now_naive()
    saved_paths: list[Path] = []
    staged_files: list[tuple[str, str, int, Path]] = []

    if dto.attachments:
        root_dir = _resolve_storage_dir()
        month_dir = (root_dir / now.strftime("%Y%m")).resolve()
        if not month_dir.is_relative_to(root_dir):
            raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Đường dẫn lưu tệp không hợp lệ.")
        month_dir.mkdir(parents=True, exist_ok=True)
        for att in dto.attachments:
            raw_bytes = _decode_attachment_bytes(att.content_base64)
            try:
                mime, ext = validate_image_magic_bytes(att.file_name, raw_bytes)
            except ValueError as exc:
                raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, str(exc)) from exc
            file_path = (month_dir / f"{uuid.uuid4().hex}{ext}").resolve()
            if not file_path.is_relative_to(root_dir):
                raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Đường dẫn lưu tệp không hợp lệ.")
            staged_files.append((att.file_name, mime, len(raw_bytes), file_path))
            file_path.write_bytes(raw_bytes)
            saved_paths.append(file_path)

    clean_page = normalize_page_path(dto.page_path)
    try:
        with eng.begin() as conn:
            ticket_id, ticket_code = insert_support_ticket(
                conn,
                source="FROM_EVENT_LOG" if dto.linked_event_id else "USER_REPORT",
                linked_event_id=dto.linked_event_id,
                request_id=dto.request_id.strip() if dto.request_id else None,
                page_path=clean_page,
                browser_info=dto.browser_info,
                team_code=dto.team_code,
                priority=dto.priority,
                status="NEW",
                reporter_username=ctx.username,
                assignee_user_id=None,
                title=mask_sensitive_text(dto.title, max_len=200),
                description=mask_sensitive_text(dto.description, max_len=8000),
                now=now,
            )
            for fname, mime, sz, fpath in staged_files:
                insert_support_attachment(
                    conn,
                    ticket_id=ticket_id,
                    file_name=fname,
                    mime_type=mime,
                    size_bytes=sz,
                    storage_path=str(fpath),
                    uploaded_by=ctx.username,
                    now=now,
                )
            write_audit_log(
                conn,
                entity="RECON_SUPPORT_TICKET",
                entity_id=ticket_id,
                action="CREATE",
                actor=ctx.username,
                new_data={
                    "ticket_code": ticket_code,
                    "priority": dto.priority,
                    "page_path": clean_page,
                    "attachment_count": len(staged_files),
                },
                now=now,
            )
            created = get_support_ticket(conn, ticket_id)
        assert created is not None
    except Exception:
        for p in saved_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        raise

    serialized = _serialize_ticket(created, include_detail=True)
    notify_ticket_reported_to_admins(serialized)
    return serialized


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def list_support_tickets(
    ctx: Ctx,
    filters: OpsSupportTicketFilterDTO | None = None,
    *,
    only_mine: bool = False,
) -> dict[str, Any]:
    f = filters or OpsSupportTicketFilterDTO()
    eng = get_recon_engine()
    is_adm = _is_admin(ctx)
    scope_mine = only_mine or not is_adm
    with eng.connect() as conn:
        rows = repo_list_support_tickets(
            conn,
            only_reporter_username=ctx.username if scope_mine else None,
            only_user_id=None if (is_adm or only_mine) else ctx.user_id,
            team_code=f.team_code,
            status=f.status,
            source=f.source,
            search=f.search,
            limit=f.limit,
        )
    return {"items": [_serialize_ticket(r) for r in rows], "is_admin": is_adm}


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def get_support_ticket_detail(ctx: Ctx, ticket_id: int) -> dict[str, Any]:
    eng = get_recon_engine()
    with eng.connect() as conn:
        ticket = get_support_ticket(conn, ticket_id)
    if ticket is None:
        raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
    _check_ticket_access(ctx, ticket)
    return _serialize_ticket(ticket, include_detail=True)


@service
@requires_menu("ops_incidents")
def escalate_event_to_ticket(ctx: Ctx, dto: OpsTicketEscalateDTO) -> dict[str, Any]:
    require_admin(ctx)
    eng = get_recon_engine()
    now = utc_now_naive()
    assignee_username: str | None = None

    with eng.begin() as conn:
        ev = get_system_event(conn, dto.event_id)
        if ev is None:
            raise ServiceError(ErrorCode.OPS_EVENT_NOT_FOUND, "Không tìm thấy dòng nhật ký để giao team.")
        if dto.assignee_user_id is not None:
            u = get_user_summary(conn, dto.assignee_user_id)
            if u is None or str(u["IS_ACTIVE"]) != "Y":
                raise ServiceError(ErrorCode.NOT_FOUND, "Người được giao xử lý không tồn tại hoặc đang khóa.")
            assignee_username = str(u["USERNAME"])

        title = (dto.title or f"[{ev['EVENT_TYPE']}] {str(ev['SUMMARY'])[:140]}").strip()
        desc_parts = [f"Tạo từ Nhật ký hệ thống #{ev['ID']} ({ev['EVENT_TYPE']})."]
        if ev.get("REQUEST_ID"):
            desc_parts.append(f"Mã tham chiếu: {ev['REQUEST_ID']}")
        if ev.get("USER_NAME"):
            desc_parts.append(f"Người thực hiện: {ev['USER_NAME']}")
        if ev.get("QUESTION_TEXT"):
            desc_parts.append(f"Câu hỏi AI: {ev['QUESTION_TEXT']}")
        if ev.get("ANSWER_TEXT"):
            desc_parts.append(f"Kết quả / Lỗi AI: {ev['ANSWER_TEXT']}")
        if ev.get("SUMMARY"):
            desc_parts.append(f"Tóm tắt: {ev['SUMMARY']}")

        ticket_id, ticket_code = insert_support_ticket(
            conn,
            source="FROM_EVENT_LOG",
            linked_event_id=int(ev["ID"]),
            request_id=ev.get("REQUEST_ID"),
            page_path=ev.get("PAGE_PATH"),
            browser_info=None,
            team_code=dto.team_code,
            priority=dto.priority,
            status="TRIAGED" if (dto.team_code or dto.assignee_user_id) else "NEW",
            reporter_username=str(ev.get("USER_NAME") or ctx.username),
            assignee_user_id=dto.assignee_user_id,
            title=title[:200],
            description="\n".join(desc_parts),
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=ticket_id,
            action="ESCALATE_FROM_EVENT",
            actor=ctx.username,
            new_data={
                "ticket_code": ticket_code,
                "linked_event_id": int(ev["ID"]),
                "team_code": dto.team_code,
                "assignee_user_id": dto.assignee_user_id,
            },
            now=now,
        )
        created = get_support_ticket(conn, ticket_id)
    assert created is not None

    # DB-002: Gọi notify_user SAU khi transaction commit
    if assignee_username:
        notify_user(
            eng,
            assignee_username,
            "OPS_TICKET_ASSIGNED",
            f"Phiếu sự cố mới {ticket_code}",
            f"{ctx.username} vừa giao bạn xử lý phiếu {ticket_code}: {created['TITLE']}",
            link=f"/ops-incidents?ticket_id={ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=ticket_id,
        )
    serialized = _serialize_ticket(created, include_detail=True)
    notify_ticket_reported_to_admins(serialized)
    return serialized


@service
@requires_menu("ops_incidents")
def triage_support_ticket(ctx: Ctx, dto: OpsTicketTriageDTO) -> dict[str, Any]:
    require_admin(ctx)
    eng = get_recon_engine()
    now = utc_now_naive()
    assignee_username: str | None = None
    reporter_username: str | None = None
    ticket_code = ""
    ticket_title = ""

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        if int(current["ROW_VERSION"]) != dto.expected_row_version:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Phiếu đã được người khác cập nhật trước đó. Vui lòng tải lại trước khi lưu.",
            )
        if dto.assignee_user_id is not None:
            u = get_user_summary(conn, dto.assignee_user_id)
            if u is None or str(u["IS_ACTIVE"]) != "Y":
                raise ServiceError(ErrorCode.NOT_FOUND, "Người được giao xử lý không tồn tại hoặc đang khóa.")
            assignee_username = str(u["USERNAME"])

        reporter_username = str(current["REPORTER_USERNAME"])
        ticket_code = str(current["TICKET_CODE"])
        ticket_title = str(current["TITLE"])

        ok = update_support_ticket_triage(
            conn,
            ticket_id=dto.ticket_id,
            team_code=dto.team_code,
            priority=dto.priority,
            status=dto.status,
            assignee_user_id=dto.assignee_user_id,
            root_cause=mask_sensitive_text(dto.root_cause, max_len=8000) if dto.root_cause else None,
            fix_guide=mask_sensitive_text(dto.fix_guide, max_len=8000) if dto.fix_guide else None,
            expected_row_version=dto.expected_row_version,
            now=now,
        )
        if not ok:
            raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị thay đổi đồng thời. Vui lòng thử lại.")

        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="TRIAGE_UPDATE",
            actor=ctx.username,
            old_data={
                "team_code": current.get("TEAM_CODE"),
                "status": current.get("STATUS"),
                "priority": current.get("PRIORITY"),
                "assignee_user_id": current.get("ASSIGNEE_USER_ID"),
            },
            new_data={
                "team_code": dto.team_code,
                "status": dto.status,
                "priority": dto.priority or current.get("PRIORITY"),
                "assignee_user_id": dto.assignee_user_id,
                "has_root_cause": bool(dto.root_cause),
                "has_fix_guide": bool(dto.fix_guide),
            },
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    # DB-002: Gửi thông báo sau commit
    if assignee_username:
        notify_user(
            eng,
            assignee_username,
            "OPS_TICKET_ASSIGNED",
            f"Phân công phiếu {ticket_code}",
            f"Bạn được giao xử lý {ticket_code} (Team {dto.team_code or 'chung'} · {dto.status}): {ticket_title}",
            link=f"/ops-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    if reporter_username and reporter_username != ctx.username:
        notify_user(
            eng,
            reporter_username,
            "OPS_TICKET_UPDATED",
            f"Cập nhật phiếu {ticket_code} ({dto.status})",
            f"{ctx.username} đã cập nhật trạng thái {dto.status} cho phản hồi '{ticket_title}'.",
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )

    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def add_ticket_comment(ctx: Ctx, dto: OpsTicketCommentDTO) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    notify_targets: list[tuple[str, str]] = []
    ticket_code = ""

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)

        ticket_code = str(current["TICKET_CODE"])
        reporter = str(current["REPORTER_USERNAME"])
        assignee_un = current.get("assignee_username")
        if reporter != ctx.username:
            notify_targets.append((reporter, f"/my-incidents?ticket_id={dto.ticket_id}"))
        if assignee_un and assignee_un != ctx.username and str(assignee_un) != reporter:
            notify_targets.append((str(assignee_un), f"/ops-incidents?ticket_id={dto.ticket_id}"))

        cmt_id = insert_ticket_comment(
            conn,
            ticket_id=dto.ticket_id,
            author_username=ctx.username,
            body=mask_sensitive_text(dto.body, max_len=4000),
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="ADD_COMMENT",
            actor=ctx.username,
            new_data={"comment_id": cmt_id},
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    for target_user, target_link in notify_targets:
        notify_user(
            eng,
            target_user,
            "OPS_TICKET_UPDATED",
            f"Bình luận mới ở {ticket_code}",
            f"{ctx.username}: {dto.body[:120]}",
            link=target_link,
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )

    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def get_support_attachment_for_download(ctx: Ctx, attachment_id: int) -> dict[str, Any]:
    eng = get_recon_engine()
    with eng.connect() as conn:
        row = get_support_attachment_with_ticket(conn, attachment_id)
    if row is None:
        raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy ảnh đính kèm.")
    _check_ticket_access(ctx, row)
    return {
        "id": int(row["ID"]),
        "ticket_id": int(row["TICKET_ID"]),
        "file_name": str(row["FILE_NAME"]),
        "mime_type": str(row["MIME_TYPE"]),
        "abs_path": str(row["STORAGE_PATH"]),
    }


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def get_support_metadata_options(ctx: Ctx) -> dict[str, Any]:
    """Lấy danh mục Team từ RECON_LOOKUP_CODE (OPS_SUPPORT_TEAM) và danh sách user hoạt động."""
    eng = get_recon_engine()
    teams: list[dict[str, str]] = []
    users: list[dict[str, Any]] = []
    with eng.begin() as conn:
        ensure_default_lookup_data(conn)
        if _is_admin(ctx):
            users = [
                {
                    "id": int(u["ID"]),
                    "username": str(u["USERNAME"]),
                    "full_name": str(u["FULL_NAME"]),
                }
                for u in list_active_users_for_assign(conn)
            ]
    try:
        lookup_res = list_active_lookup_codes(ctx, lookup_type="OPS_SUPPORT_TEAM")
        rows = lookup_res.data if (lookup_res.ok and isinstance(lookup_res.data, list)) else []
        for r in rows:
            if not isinstance(r, dict):
                continue
            teams.append(
                {
                    "code": str(r["lookup_code"]),
                    "label": str(r["meaning"]),
                    "color": str(r.get("color_badge") or "blue"),
                    "icon": str(r.get("icon_name") or "lucide:users"),
                }
            )
    except Exception:
        teams = list(DEFAULT_SUPPORT_TEAMS)

    if not teams:
        teams = list(DEFAULT_SUPPORT_TEAMS)
    return {"teams": teams, "users": users, "is_admin": _is_admin(ctx)}


def notify_ticket_reported_to_admins(ticket: dict[str, Any]) -> None:
    """Báo cho Admin khi có user gửi phiếu P1/P2 mới (gọi ngoài transaction)."""
    try:
        if str(ticket.get("priority") or "") in ("P1", "P2"):
            eng = get_recon_engine()
            notify_admins(
                eng,
                "OPS_TICKET_REPORTED",
                f"Phiếu sự cố {ticket.get('ticket_code')}",
                f"{ticket.get('reporter_username')} gửi phản hồi {ticket.get('priority')}: {ticket.get('title')}",
                link=f"/ops-incidents?ticket_id={ticket.get('id')}",
                dedup_minutes=0,
            )
    except Exception:
        pass
