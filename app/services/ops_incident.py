"""Nghiệp vụ Nhật ký chạy, Giám sát lỗi Hệ thống & Luồng Bug/Giao việc (Tasks 1004–1006)."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import get_app_setting
from app.engine.bug_analytics import compute_bug_report_summary
from app.engine.bug_calendar import summarize_month_calendar
from app.engine.bug_export import (
    EXPORT_MAX_ROWS_SETTING_KEY,
    build_bug_report_csv,
    build_bug_report_excel,
    parse_export_max_rows,
)
from app.engine.bug_sla import (
    REMINDER_SETTING_KEY,
    evaluate_bug_sla_candidates,
    parse_reminder_days,
)
from app.engine.bug_workflow import (
    IMMUTABLE_STATUSES,
    TERMINAL_STATUSES,
    BugWorkflowRuleError,
    detect_parent_cycle,
    is_due_soon,
    is_overdue,
    parse_date_opt,
    today_vn,
    validate_approver_assignee,
    validate_extension_dates,
    validate_transition,
)
from app.engine.ops_telemetry import (
    compute_error_fingerprint,
    mask_sensitive_payload,
    mask_sensitive_text,
    validate_image_magic_bytes,
)
from app.repo.ops_incident_repo import (
    cascade_cancel_descendants,
    get_checklist_item,
    get_extension_request,
    get_parent_ancestor_chain,
    get_pending_extension_for_ticket,
    get_support_attachment_with_ticket,
    get_support_ticket,
    get_system_event,
    get_ticket_collaborators_map,
    get_ticket_comment,
    get_user_summary,
    get_users_summary_map,
    insert_checklist_item,
    insert_extension_request,
    insert_support_attachment,
    insert_support_ticket,
    insert_ticket_comment,
    insert_ticket_event,
    list_active_tickets_with_due,
    list_active_users_for_assign,
    list_sent_bug_sla_notifications,
    reassign_pending_extension_approver,
    recalculate_parent_progress_chain,
    soft_delete_ticket_comment_row,
    sync_ticket_collaborators,
    update_checklist_item_done,
    update_extension_request_review,
    update_support_ticket_fields,
    update_support_ticket_triage,
    update_ticket_comment_body,
    upsert_system_event,
    void_pending_extensions_for_ticket,
)
from app.repo.ops_incident_repo import (
    delete_checklist_item as repo_delete_checklist_item,
)
from app.repo.ops_incident_repo import (
    list_support_tickets as repo_list_support_tickets,
)
from app.repo.ops_incident_repo import (
    list_support_tickets_paged as repo_list_support_tickets_paged,
)
from app.repo.ops_incident_repo import (
    list_support_tickets_tree_paged as repo_list_support_tickets_tree_paged,
)
from app.repo.ops_incident_repo import (
    list_system_events as repo_list_system_events,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.ops_incident import (
    OpsApproverTransferDTO,
    OpsChecklistItemDTO,
    OpsChecklistToggleDTO,
    OpsClientErrorDTO,
    OpsCollaboratorsUpdateDTO,
    OpsCommentUpdateDTO,
    OpsExtensionRequestDTO,
    OpsExtensionReviewDTO,
    OpsSupportTicketCreateDTO,
    OpsSupportTicketFilterDTO,
    OpsSysEventFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketEscalateDTO,
    OpsTicketTransitionDTO,
    OpsTicketTriageDTO,
    OpsTicketUpdateDTO,
    normalize_page_path,
)
from app.services import logger, service
from app.services.lookup import ensure_default_lookup_data, list_active_lookup_codes
from app.services.notification import notify_admins, notify_user
from app.services.perm import is_admin as _is_admin
from app.services.perm import require_admin, requires_menu

COMMENT_EDIT_WINDOW_MINUTES: int = 15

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
    if isinstance(dt, date):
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


def _serialize_comment(cmt: dict[str, Any], *, att_map: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    att_id = int(cmt["ATTACHMENT_ID"]) if cmt.get("ATTACHMENT_ID") is not None else None
    att_obj = att_map.get(att_id) if (att_id is not None and att_map) else None
    is_del = str(cmt.get("IS_DELETED") or "N") == "Y"
    return {
        "id": int(cmt["ID"]),
        "ticket_id": int(cmt["TICKET_ID"]),
        "author_username": str(cmt["AUTHOR_USERNAME"]),
        "body": "[Tin nhắn đã thu hồi]" if is_del else str(cmt["BODY"]),
        "reply_to_comment_id": int(cmt["REPLY_TO_COMMENT_ID"]) if cmt.get("REPLY_TO_COMMENT_ID") is not None else None,
        "attachment_id": None if is_del else att_id,
        "attachment": None if is_del else att_obj,
        "is_deleted": is_del,
        "created_at": _iso(cmt.get("CREATED_AT")),
    }


def _serialize_checklist_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(item["ID"]),
        "ticket_id": int(item["TICKET_ID"]),
        "title": str(item["TITLE"]),
        "is_done": str(item.get("IS_DONE") or "N") == "Y",
        "sort_order": int(item.get("SORT_ORDER") or 0),
        "done_by": item.get("DONE_BY"),
        "done_at": _iso(item.get("DONE_AT")),
        "created_at": _iso(item.get("CREATED_AT")),
    }


def _serialize_extension_request(er: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(er["ID"]),
        "ticket_id": int(er["TICKET_ID"]),
        "requester_user_id": int(er["REQUESTER_USER_ID"]),
        "requester_username": er.get("requester_username"),
        "requester_full_name": er.get("requester_full_name"),
        "approver_user_id": int(er["APPROVER_USER_ID"]),
        "approver_username": er.get("approver_username"),
        "approver_full_name": er.get("approver_full_name"),
        "old_due_date": _iso(er.get("OLD_DUE_DATE")),
        "requested_due_date": _iso(er.get("REQUESTED_DUE_DATE")),
        "reason": str(er.get("REASON") or ""),
        "status": str(er.get("STATUS") or "PENDING"),
        "review_note": er.get("REVIEW_NOTE"),
        "reviewed_by": er.get("REVIEWED_BY"),
        "reviewed_at": _iso(er.get("REVIEWED_AT")),
        "created_at": _iso(er.get("CREATED_AT")),
    }


def _serialize_ticket_event(ev: dict[str, Any]) -> dict[str, Any]:
    detail_raw = ev.get("DETAIL_JSON")
    detail_obj: Any = None
    if isinstance(detail_raw, str) and detail_raw.strip():
        try:
            detail_obj = json.loads(detail_raw)
        except Exception:
            detail_obj = detail_raw
    return {
        "id": int(ev["ID"]),
        "ticket_id": int(ev["TICKET_ID"]),
        "actor_username": str(ev["ACTOR_USERNAME"]),
        "event_code": str(ev["EVENT_CODE"]),
        "detail": detail_obj,
        "created_at": _iso(ev.get("CREATED_AT")),
    }


def _serialize_ticket(row: dict[str, Any], *, include_detail: bool = False) -> dict[str, Any]:
    status_val = str(row["STATUS"])
    due_raw = row.get("DUE_DATE")
    ref_today = today_vn()
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "ticket_code": str(row["TICKET_CODE"]),
        "source": str(row["SOURCE"]),
        "ticket_kind": str(row.get("TICKET_KIND") or "BUG"),
        "parent_ticket_id": int(row["PARENT_TICKET_ID"]) if row.get("PARENT_TICKET_ID") is not None else None,
        "linked_event_id": int(row["LINKED_EVENT_ID"]) if row.get("LINKED_EVENT_ID") is not None else None,
        "request_id": row.get("REQUEST_ID"),
        "page_path": row.get("PAGE_PATH"),
        "browser_info": row.get("BROWSER_INFO"),
        "team_code": row.get("TEAM_CODE"),
        "priority": str(row["PRIORITY"]),
        "status": status_val,
        "reporter_username": str(row["REPORTER_USERNAME"]),
        "assignee_user_id": int(row["ASSIGNEE_USER_ID"]) if row.get("ASSIGNEE_USER_ID") is not None else None,
        "assignee_username": row.get("assignee_username"),
        "assignee_full_name": row.get("assignee_full_name"),
        "approver_user_id": int(row["APPROVER_USER_ID"]) if row.get("APPROVER_USER_ID") is not None else None,
        "approver_username": row.get("approver_username"),
        "approver_full_name": row.get("approver_full_name"),
        "start_date": _iso(row.get("START_DATE")),
        "due_date": _iso(due_raw),
        "original_due_date": _iso(row.get("ORIGINAL_DUE_DATE")),
        "is_overdue": bool(is_overdue(due_raw, status_val, today=ref_today)),
        "is_due_soon": bool(is_due_soon(due_raw, status_val, today=ref_today)),
        "progress_pct": int(row.get("PROGRESS_PCT") or 0),
        "title": str(row["TITLE"]),
        "description": str(row["DESCRIPTION"] or ""),
        "root_cause": row.get("ROOT_CAUSE"),
        "fix_guide": row.get("FIX_GUIDE"),
        "blocked_reason": row.get("BLOCKED_REASON"),
        "reject_note": row.get("REJECT_NOTE"),
        "cancel_reason": row.get("CANCEL_REASON"),
        "completed_at": _iso(row.get("COMPLETED_AT")),
        "row_version": int(row.get("ROW_VERSION") or 1),
        "created_at": _iso(row.get("CREATED_AT")),
        "updated_at": _iso(row.get("UPDATED_AT")),
        "collaborators": list(row.get("collaborators") or []),
        "attachment_count": int(row.get("attachment_count") or len(row.get("attachments") or [])),
        "comment_count": int(row.get("comment_count") or len(row.get("comments") or [])),
        "checklist_total": int(row.get("checklist_total") or len(row.get("checklist") or [])),
        "checklist_done": int(row.get("checklist_done") or 0)
        if row.get("checklist_done") is not None
        else sum(1 for c in (row.get("checklist") or []) if str(c.get("IS_DONE") or "") == "Y"),
        "subtask_total": int(row.get("subtask_total") or len(row.get("subtasks") or [])),
        "subtask_done": int(row.get("subtask_done") or 0),
        "pending_extension_count": int(row.get("pending_extension_count") or 0),
        "tree_depth": int(row.get("tree_depth") or 0),
        "has_children": bool(row.get("has_children")),
    }
    if include_detail:
        pt = row.get("parent_ticket")
        out["parent_ticket"] = (
            {
                "id": int(pt["ID"]),
                "ticket_code": str(pt["TICKET_CODE"]),
                "title": str(pt["TITLE"]),
                "status": str(pt["STATUS"]),
                "ticket_kind": str(pt.get("TICKET_KIND") or "BUG"),
            }
            if isinstance(pt, dict)
            else None
        )
        out["subtasks"] = [
            {
                "id": int(st["ID"]),
                "ticket_code": str(st["TICKET_CODE"]),
                "title": str(st["TITLE"]),
                "status": str(st["STATUS"]),
                "priority": str(st["PRIORITY"]),
                "progress_pct": int(st.get("PROGRESS_PCT") or 0),
                "assignee_user_id": int(st["ASSIGNEE_USER_ID"]) if st.get("ASSIGNEE_USER_ID") is not None else None,
                "assignee_username": st.get("assignee_username"),
                "assignee_full_name": st.get("assignee_full_name"),
                "due_date": _iso(st.get("DUE_DATE")),
                "is_overdue": bool(is_overdue(st.get("DUE_DATE"), str(st["STATUS"]), today=ref_today)),
            }
            for st in (row.get("subtasks") or [])
        ]
        out["checklist"] = [_serialize_checklist_item(c) for c in (row.get("checklist") or [])]
        out["extension_requests"] = [
            _serialize_extension_request(er) for er in (row.get("extension_requests") or [])
        ]
        out["events"] = [_serialize_ticket_event(ev) for ev in (row.get("events") or [])]
        serialized_atts = [_serialize_attachment(a) for a in (row.get("attachments") or [])]
        att_map = {int(a["id"]): a for a in serialized_atts}
        out["attachments"] = serialized_atts
        out["comments"] = [_serialize_comment(c, att_map=att_map) for c in (row.get("comments") or [])]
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


def _collab_ids_set(ticket: dict[str, Any]) -> set[int]:
    return {int(c["user_id"]) for c in (ticket.get("collaborators") or []) if c.get("user_id") is not None}


def _is_ticket_participant(ctx: Ctx, ticket: dict[str, Any], *, collab_ids: set[int] | None = None) -> bool:
    if str(ticket.get("REPORTER_USERNAME") or "") == ctx.username:
        return True
    assignee_uid = ticket.get("ASSIGNEE_USER_ID")
    if assignee_uid is not None and int(assignee_uid) == ctx.user_id:
        return True
    approver_uid = ticket.get("APPROVER_USER_ID")
    if approver_uid is not None and int(approver_uid) == ctx.user_id:
        return True
    cids = collab_ids if collab_ids is not None else _collab_ids_set(ticket)
    return ctx.user_id in cids


def _check_ticket_access(ctx: Ctx, ticket: dict[str, Any], *, collab_ids: set[int] | None = None) -> None:
    is_part = _is_ticket_participant(ctx, ticket, collab_ids=collab_ids)
    kind = str(ticket.get("TICKET_KIND") or "BUG").upper()
    if kind == "TASK":
        if not is_part:
            raise ServiceError(ErrorCode.FORBIDDEN, "Công việc nội bộ chỉ cho phép thành viên tham gia xem và thao tác.")
        return
    if _is_admin(ctx) or is_part:
        return
    raise ServiceError(ErrorCode.FORBIDDEN, "Bạn không có quyền xem hoặc thao tác phiếu hỗ trợ này.")


def _check_ticket_mutable(ticket: dict[str, Any]) -> None:
    status_val = str(ticket.get("STATUS") or "").upper()
    if status_val in IMMUTABLE_STATUSES:
        raise ServiceError(
            ErrorCode.OPS_INVALID_TRANSITION,
            f"Phiếu đang ở trạng thái {status_val} nên đã khóa, không thể chỉnh sửa.",
        )


def _raise_rule(err: BugWorkflowRuleError) -> None:
    raise ServiceError(err.code, err.message)


def _validate_active_users(conn: Any, user_ids: list[int | None]) -> dict[int, dict[str, Any]]:
    clean_ids = [int(u) for u in user_ids if u is not None]
    if not clean_ids:
        return {}
    umap = get_users_summary_map(conn, clean_ids)
    for uid in clean_ids:
        u = umap.get(uid)
        if u is None or str(u.get("IS_ACTIVE") or "") != "Y":
            raise ServiceError(ErrorCode.NOT_FOUND, f"Người dùng #{uid} không tồn tại hoặc đang bị khóa.")
    return umap


def _validate_parent_for_ticket(conn: Any, *, ticket_id: int | None, parent_ticket_id: int | None) -> None:
    if parent_ticket_id is None:
        return
    if ticket_id is not None and int(parent_ticket_id) == int(ticket_id):
        raise ServiceError(ErrorCode.OPS_PARENT_CYCLE_DETECTED, "Không thể gắn phiếu làm công việc cha của chính nó.")
    parent = get_support_ticket(conn, int(parent_ticket_id))
    if parent is None:
        raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy công việc cha để gắn sub-task.")
    chain = get_parent_ancestor_chain(conn, int(parent_ticket_id), max_hops=10)
    try:
        detect_parent_cycle(ticket_id, chain, max_depth=5)
    except BugWorkflowRuleError as exc:
        _raise_rule(exc)


def _create_ticket_core(
    ctx: Ctx,
    dto: OpsSupportTicketCreateDTO,
    *,
    enforce_assignment_rules: bool,
) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    saved_paths: list[Path] = []
    staged_files: list[tuple[str, str, int, Path]] = []

    approver_id = dto.approver_user_id
    if enforce_assignment_rules and not _is_admin(ctx):
        if approver_id is None and dto.assignee_user_id is not None and int(dto.assignee_user_id) != ctx.user_id:
            approver_id = ctx.user_id
        if dto.assignee_user_id is not None and int(dto.assignee_user_id) == ctx.user_id and (
            approver_id is None or int(approver_id) == ctx.user_id
        ):
            raise ServiceError(
                ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN,
                "Không thể tự giao và tự duyệt phiếu của chính mình. Vui lòng chọn Người duyệt khác.",
            )
        try:
            validate_approver_assignee(dto.assignee_user_id, approver_id)
        except BugWorkflowRuleError as exc:
            _raise_rule(exc)
    elif enforce_assignment_rules and approver_id is None and dto.assignee_user_id is not None and int(dto.assignee_user_id) != ctx.user_id:
        approver_id = ctx.user_id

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
    notify_targets: list[tuple[str, str, str, str]] = []

    try:
        with eng.begin() as conn:
            umap = _validate_active_users(
                conn,
                [dto.assignee_user_id, approver_id, *dto.collaborator_ids],
            )
            _validate_parent_for_ticket(conn, ticket_id=None, parent_ticket_id=dto.parent_ticket_id)

            init_status = "TRIAGED" if (dto.assignee_user_id or dto.team_code) else "NEW"
            ticket_id, ticket_code = insert_support_ticket(
                conn,
                source="FROM_EVENT_LOG" if dto.linked_event_id else "USER_REPORT",
                ticket_kind=dto.ticket_kind,
                parent_ticket_id=dto.parent_ticket_id,
                linked_event_id=dto.linked_event_id,
                request_id=dto.request_id.strip() if dto.request_id else None,
                page_path=clean_page,
                browser_info=dto.browser_info,
                team_code=dto.team_code,
                priority=dto.priority,
                status=init_status,
                reporter_username=ctx.username,
                assignee_user_id=dto.assignee_user_id,
                approver_user_id=approver_id,
                start_date=dto.start_date,
                due_date=dto.due_date,
                original_due_date=dto.due_date,
                progress_pct=0,
                title=mask_sensitive_text(dto.title, max_len=200),
                description=mask_sensitive_text(dto.description, max_len=8000),
                now=now,
            )
            if dto.collaborator_ids:
                sync_ticket_collaborators(
                    conn,
                    ticket_id=ticket_id,
                    user_ids=dto.collaborator_ids,
                    added_by=ctx.username,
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
            insert_ticket_event(
                conn,
                ticket_id=ticket_id,
                actor_username=ctx.username,
                event_code="TICKET_CREATED",
                detail={
                    "ticket_kind": dto.ticket_kind,
                    "status": init_status,
                    "assignee_user_id": dto.assignee_user_id,
                    "approver_user_id": approver_id,
                    "due_date": _iso(dto.due_date),
                },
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
                    "ticket_kind": dto.ticket_kind,
                    "priority": dto.priority,
                    "page_path": clean_page,
                    "attachment_count": len(staged_files),
                    "assignee_user_id": dto.assignee_user_id,
                    "approver_user_id": approver_id,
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

    # DB-002: Gọi thông báo SAU khi transaction commit
    if dto.assignee_user_id is not None and int(dto.assignee_user_id) in umap:
        un = str(umap[int(dto.assignee_user_id)]["USERNAME"])
        if un != ctx.username:
            notify_targets.append(
                (
                    un,
                    "OPS_TICKET_ASSIGNED",
                    f"Công việc mới {ticket_code}",
                    f"{ctx.username} vừa giao bạn xử lý {ticket_code}: {created['TITLE']}",
                )
            )
    for cid in dto.collaborator_ids:
        if int(cid) in umap:
            un = str(umap[int(cid)]["USERNAME"])
            if un != ctx.username and un != (created.get("assignee_username") or ""):
                notify_targets.append(
                    (
                        un,
                        "OPS_TICKET_COLLAB_ADDED",
                        f"Tham gia phối hợp {ticket_code}",
                        f"{ctx.username} đã thêm bạn làm người phối hợp trên {ticket_code}.",
                    )
                )

    for target_un, ntype, ntitle, nbody in notify_targets:
        notify_user(
            eng,
            target_un,
            ntype,
            ntitle,
            nbody,
            link=f"/my-incidents?ticket_id={ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=ticket_id,
        )

    serialized = _serialize_ticket(created, include_detail=True)
    if dto.ticket_kind == "BUG":
        notify_ticket_reported_to_admins(serialized)
    return serialized


@service
def create_support_ticket(ctx: Ctx, dto: OpsSupportTicketCreateDTO) -> dict[str, Any]:
    """Cho phép mọi người dùng đã đăng nhập báo lỗi hoặc tạo phiếu từ mọi màn hình."""
    return _create_ticket_core(ctx, dto, enforce_assignment_rules=dto.assignee_user_id is not None)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def create_assigned_bug_or_task(ctx: Ctx, dto: OpsSupportTicketCreateDTO) -> dict[str, Any]:
    """Tạo Bug hoặc Task giao việc kèm Người duyệt, Người phối hợp, Sub-task & Deadline."""
    return _create_ticket_core(ctx, dto, enforce_assignment_rules=True)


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
    view_mode = f.view_mode
    if only_mine and not view_mode:
        view_mode = "reported"
    filter_kwargs: dict[str, Any] = {
        "only_reporter_username": ctx.username if scope_mine else None,
        "only_user_id": None if (is_adm or only_mine) else ctx.user_id,
        "viewer_user_id": None if (only_mine and not f.view_mode) else ctx.user_id,
        "viewer_username": None if (only_mine and not f.view_mode) else ctx.username,
        "is_admin": is_adm,
        "view_mode": view_mode,
        "team_code": f.team_code,
        "status": f.status,
        "source": f.source,
        "ticket_kind": f.ticket_kind,
        "approver_user_id": f.approver_user_id,
        "assignee_user_id": f.assignee_user_id,
        "parent_ticket_id": f.parent_ticket_id,
        "due_scope": f.due_scope,
        "today_vn_date": today_vn(),
        "search": f.search,
    }
    with eng.connect() as conn:
        if f.page is not None:
            pager_fn = repo_list_support_tickets_tree_paged if f.tree_mode else repo_list_support_tickets_paged
            rows, total = pager_fn(
                conn, page=f.page, page_size=f.page_size, **filter_kwargs
            )
            items = [_serialize_ticket(r) for r in rows]
            total_pages = max(1, (total + f.page_size - 1) // f.page_size)
            return {
                "items": items,
                "total": total,
                "page": f.page,
                "page_size": f.page_size,
                "total_pages": total_pages,
                "is_admin": is_adm,
            }
        rows = repo_list_support_tickets(conn, limit=f.limit, **filter_kwargs)
    items = [_serialize_ticket(r) for r in rows]
    return {
        "items": items,
        "total": len(items),
        "page": 1,
        "page_size": f.limit,
        "total_pages": 1,
        "is_admin": is_adm,
    }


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
        umap = _validate_active_users(
            conn,
            [dto.assignee_user_id, dto.approver_user_id, *(dto.collaborator_user_ids or [])],
        )
        if dto.assignee_user_id is not None and int(dto.assignee_user_id) in umap:
            assignee_username = str(umap[int(dto.assignee_user_id)]["USERNAME"])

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
            approver_user_id=dto.approver_user_id,
            start_date=dto.start_date,
            due_date=dto.due_date,
            original_due_date=dto.due_date,
            title=title[:200],
            description="\n".join(desc_parts),
            now=now,
        )
        if dto.collaborator_user_ids:
            sync_ticket_collaborators(
                conn,
                ticket_id=ticket_id,
                user_ids=dto.collaborator_user_ids,
                added_by=ctx.username,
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
        _check_ticket_mutable(current)

        umap = _validate_active_users(
            conn,
            [dto.assignee_user_id, dto.approver_user_id, *(dto.collaborator_user_ids or [])],
        )
        if dto.assignee_user_id is not None and int(dto.assignee_user_id) in umap:
            assignee_username = str(umap[int(dto.assignee_user_id)]["USERNAME"])

        reporter_username = str(current["REPORTER_USERNAME"])
        ticket_code = str(current["TICKET_CODE"])
        ticket_title = str(current["TITLE"])

        next_start = dto.start_date if dto.start_date is not None else parse_date_opt(current.get("START_DATE"))
        next_due = dto.due_date if dto.due_date is not None else parse_date_opt(current.get("DUE_DATE"))
        if next_start and next_due and next_due < next_start:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")
        orig_due = (
            dto.due_date
            if (dto.due_date is not None and current.get("ORIGINAL_DUE_DATE") is None)
            else None
        )

        ok = update_support_ticket_triage(
            conn,
            ticket_id=dto.ticket_id,
            team_code=dto.team_code,
            priority=dto.priority,
            status=dto.status,
            assignee_user_id=dto.assignee_user_id,
            approver_user_id=dto.approver_user_id,
            start_date=dto.start_date,
            due_date=dto.due_date,
            original_due_date=orig_due,
            root_cause=mask_sensitive_text(dto.root_cause, max_len=8000) if dto.root_cause else None,
            fix_guide=mask_sensitive_text(dto.fix_guide, max_len=8000) if dto.fix_guide else None,
            expected_row_version=dto.expected_row_version,
            now=now,
        )
        if not ok:
            raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị thay đổi đồng thời. Vui lòng thử lại.")

        if dto.collaborator_user_ids is not None:
            sync_ticket_collaborators(
                conn,
                ticket_id=dto.ticket_id,
                user_ids=dto.collaborator_user_ids,
                added_by=ctx.username,
                now=now,
            )

        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="TRIAGE_UPDATED",
            detail={"from_status": current.get("STATUS"), "to_status": dto.status, "team_code": dto.team_code},
            now=now,
        )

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
    saved_att_path: Path | None = None
    att_meta: tuple[str, str, int, Path] | None = None

    if dto.attachment_name and dto.attachment_b64:
        raw_bytes = _decode_attachment_bytes(dto.attachment_b64)
        if len(raw_bytes) > 10 * 1024 * 1024:
            raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Tệp đính kèm vượt quá 10 MB.")
        clean_name = Path(dto.attachment_name).name[:180] or "attachment"
        ext = Path(clean_name).suffix.lower()
        img_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
        doc_mimes = {
            ".pdf": "application/pdf",
            ".txt": "text/plain; charset=utf-8",
            ".log": "text/plain; charset=utf-8",
            ".csv": "text/csv; charset=utf-8",
            ".json": "application/json",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".zip": "application/zip",
        }
        if ext in img_exts:
            try:
                mime, safe_ext = validate_image_magic_bytes(clean_name, raw_bytes)
            except ValueError as exc:
                raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, str(exc)) from exc
        elif ext in doc_mimes:
            mime, safe_ext = doc_mimes[ext], ext
        else:
            raise ServiceError(
                ErrorCode.OPS_INVALID_ATTACHMENT,
                "Định dạng tệp hỗ trợ: ảnh (png/jpg/webp/gif), pdf, xlsx, docx, csv, txt, log, json, zip.",
            )
        root_dir = _resolve_storage_dir()
        month_dir = (root_dir / now.strftime("%Y%m")).resolve()
        if not month_dir.is_relative_to(root_dir):
            raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Đường dẫn lưu tệp không hợp lệ.")
        month_dir.mkdir(parents=True, exist_ok=True)
        fpath = (month_dir / f"{uuid.uuid4().hex}{safe_ext}").resolve()
        if not fpath.is_relative_to(root_dir):
            raise ServiceError(ErrorCode.OPS_INVALID_ATTACHMENT, "Đường dẫn lưu tệp không hợp lệ.")
        fpath.write_bytes(raw_bytes)
        saved_att_path = fpath
        att_meta = (clean_name, mime, len(raw_bytes), fpath)

    try:
        with eng.begin() as conn:
            current = get_support_ticket(conn, dto.ticket_id)
            if current is None:
                raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
            _check_ticket_access(ctx, current)
            _check_ticket_mutable(current)

            if dto.reply_to_comment_id is not None:
                parent_cmt = get_ticket_comment(conn, dto.reply_to_comment_id)
                if parent_cmt is None or int(parent_cmt["TICKET_ID"]) != dto.ticket_id:
                    raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy tin nhắn gốc để trả lời.")

            ticket_code = str(current["TICKET_CODE"])
            if not dto.silent:
                reporter = str(current["REPORTER_USERNAME"])
                assignee_un = current.get("assignee_username")
                if reporter != ctx.username:
                    notify_targets.append((reporter, f"/my-incidents?ticket_id={dto.ticket_id}"))
                if assignee_un and assignee_un != ctx.username and str(assignee_un) != reporter:
                    notify_targets.append((str(assignee_un), f"/ops-incidents?ticket_id={dto.ticket_id}"))

            att_id: int | None = None
            if att_meta is not None:
                fname, mime, fsize, fpath = att_meta
                att_id = insert_support_attachment(
                    conn,
                    ticket_id=dto.ticket_id,
                    file_name=fname,
                    mime_type=mime,
                    size_bytes=fsize,
                    storage_path=str(fpath),
                    uploaded_by=ctx.username,
                    now=now,
                )

            cmt_body = mask_sensitive_text(dto.body, max_len=4000) if dto.body.strip() else f"[Đính kèm: {att_meta[0] if att_meta else 'tệp'}]"
            cmt_id = insert_ticket_comment(
                conn,
                ticket_id=dto.ticket_id,
                author_username=ctx.username,
                body=cmt_body,
                reply_to_comment_id=dto.reply_to_comment_id,
                attachment_id=att_id,
                now=now,
            )
            write_audit_log(
                conn,
                entity="RECON_SUPPORT_TICKET",
                entity_id=dto.ticket_id,
                action="ADD_COMMENT",
                actor=ctx.username,
                new_data={"comment_id": cmt_id, "attachment_id": att_id, "reply_to": dto.reply_to_comment_id},
                now=now,
            )
            updated = get_support_ticket(conn, dto.ticket_id)
    except Exception:
        if saved_att_path is not None:
            saved_att_path.unlink(missing_ok=True)
        raise
    assert updated is not None

    if not dto.silent:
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
def soft_delete_ticket_comment(ctx: Ctx, *, comment_id: int) -> dict[str, Any]:
    """Thu hồi / xóa mềm một tin nhắn chat trong phiếu (chỉ tác giả hoặc Admin)."""
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        cmt = get_ticket_comment(conn, comment_id)
        if cmt is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy bình luận.")
        ticket_id = int(cmt["TICKET_ID"])
        current = get_support_ticket(conn, ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        if str(cmt.get("AUTHOR_USERNAME") or "") != ctx.username and not _is_admin(ctx):
            raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ tác giả hoặc Quản trị mới được thu hồi tin nhắn.")
        soft_delete_ticket_comment_row(conn, comment_id=comment_id)
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=ticket_id,
            action="DELETE_COMMENT",
            actor=ctx.username,
            new_data={"comment_id": comment_id},
            now=now,
        )
        updated = get_support_ticket(conn, ticket_id)
    assert updated is not None
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def edit_ticket_comment(
    ctx: Ctx,
    dto: OpsCommentUpdateDTO,
    *,
    edit_window_minutes: int = COMMENT_EDIT_WINDOW_MINUTES,
) -> dict[str, Any]:
    """Cho phép tác giả chỉnh sửa bình luận của chính mình trong cửa sổ cấu hình (mặc định 15 phút)."""
    eng = get_recon_engine()
    now = utc_now_naive()

    with eng.begin() as conn:
        cmt = get_ticket_comment(conn, dto.comment_id)
        if cmt is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy bình luận cần chỉnh sửa.")
        ticket_id = int(cmt["TICKET_ID"])
        current = get_support_ticket(conn, ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        if str(cmt.get("AUTHOR_USERNAME") or "") != ctx.username:
            raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ tác giả mới được sửa bình luận của chính mình.")
        created_at = cmt.get("CREATED_AT")
        if isinstance(created_at, datetime) and (now - created_at) > timedelta(minutes=max(1, int(edit_window_minutes))):
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                f"Đã quá giới hạn {edit_window_minutes} phút cho phép chỉnh sửa bình luận.",
            )
        update_ticket_comment_body(
            conn,
            comment_id=dto.comment_id,
            body=mask_sensitive_text(dto.body, max_len=4000),
        )
        insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor_username=ctx.username,
            event_code="COMMENT_EDITED",
            detail={"comment_id": dto.comment_id},
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=ticket_id,
            action="EDIT_COMMENT",
            actor=ctx.username,
            new_data={"comment_id": dto.comment_id},
            now=now,
        )
        updated = get_support_ticket(conn, ticket_id)
    assert updated is not None
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def update_support_ticket_details(ctx: Ctx, dto: OpsTicketUpdateDTO) -> dict[str, Any]:
    """Cập nhật thông tin / người tham gia / hạn xử lý (Assignee không tự sửa DUE_DATE; VOID khi PENDING_APPROVAL)."""
    eng = get_recon_engine()
    now = utc_now_naive()
    fields_set = set(dto.model_fields_set)
    notify_targets: list[tuple[str, str, str, str]] = []

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)

        if int(current["ROW_VERSION"]) != dto.expected_row_version:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Phiếu đã được người khác cập nhật trước đó. Vui lòng tải lại trước khi lưu.",
            )

        ticket_kind = str(current.get("TICKET_KIND") or "BUG").upper()
        is_creator = str(current.get("REPORTER_USERNAME") or "") == ctx.username
        is_approver = current.get("APPROVER_USER_ID") is not None and int(current["APPROVER_USER_ID"]) == ctx.user_id
        can_manage_scope = is_creator or is_approver or (_is_admin(ctx) and ticket_kind == "BUG")

        restricted_fields = {
            "due_date",
            "start_date",
            "approver_user_id",
            "assignee_user_id",
            "title",
            "description",
            "priority",
            "team_code",
            "parent_ticket_id",
            "collaborator_ids",
        }
        if not can_manage_scope and (fields_set & restricted_fields):
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                "Người xử lý không được tự sửa hạn xử lý hoặc phạm vi công việc. Vui lòng gửi yêu cầu gia hạn.",
            )

        new_assignee = (
            dto.assignee_user_id if "assignee_user_id" in fields_set else current.get("ASSIGNEE_USER_ID")
        )
        new_approver = (
            dto.approver_user_id if "approver_user_id" in fields_set else current.get("APPROVER_USER_ID")
        )
        try:
            validate_approver_assignee(new_assignee, new_approver)
        except BugWorkflowRuleError as exc:
            _raise_rule(exc)

        user_ids_to_check: list[int | None] = []
        if "assignee_user_id" in fields_set:
            user_ids_to_check.append(dto.assignee_user_id)
        if "approver_user_id" in fields_set:
            user_ids_to_check.append(dto.approver_user_id)
        if "collaborator_ids" in fields_set and dto.collaborator_ids is not None:
            user_ids_to_check.extend(dto.collaborator_ids)
        umap = _validate_active_users(conn, user_ids_to_check)

        if "parent_ticket_id" in fields_set:
            _validate_parent_for_ticket(conn, ticket_id=dto.ticket_id, parent_ticket_id=dto.parent_ticket_id)

        next_start = (
            dto.start_date if "start_date" in fields_set else parse_date_opt(current.get("START_DATE"))
        )
        next_due = dto.due_date if "due_date" in fields_set else parse_date_opt(current.get("DUE_DATE"))
        if next_start and next_due and next_due < next_start:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")

        upd: dict[str, Any] = {"UPDATED_AT": now}
        if "title" in fields_set and dto.title is not None:
            upd["TITLE"] = mask_sensitive_text(dto.title, max_len=200)
        if "description" in fields_set and dto.description is not None:
            upd["DESCRIPTION"] = mask_sensitive_text(dto.description, max_len=8000)
        if "priority" in fields_set and dto.priority is not None:
            upd["PRIORITY"] = dto.priority
        if "team_code" in fields_set:
            upd["TEAM_CODE"] = dto.team_code[:50] if dto.team_code else None
        if "parent_ticket_id" in fields_set:
            upd["PARENT_TICKET_ID"] = dto.parent_ticket_id
        if "assignee_user_id" in fields_set:
            upd["ASSIGNEE_USER_ID"] = dto.assignee_user_id
        if "approver_user_id" in fields_set:
            upd["APPROVER_USER_ID"] = dto.approver_user_id
        if "start_date" in fields_set:
            upd["START_DATE"] = dto.start_date
        if "due_date" in fields_set:
            upd["DUE_DATE"] = dto.due_date
            if current.get("ORIGINAL_DUE_DATE") is None and dto.due_date is not None:
                upd["ORIGINAL_DUE_DATE"] = dto.due_date
        if "root_cause" in fields_set:
            upd["ROOT_CAUSE"] = mask_sensitive_text(dto.root_cause, max_len=8000) if dto.root_cause else None
        if "fix_guide" in fields_set:
            upd["FIX_GUIDE"] = mask_sensitive_text(dto.fix_guide, max_len=8000) if dto.fix_guide else None
        if "progress_pct" in fields_set and dto.progress_pct is not None:
            upd["PROGRESS_PCT"] = int(dto.progress_pct)

        voided_approval = False
        if str(current.get("STATUS") or "") == "PENDING_APPROVAL" and (fields_set & restricted_fields):
            upd["STATUS"] = "IN_PROGRESS"
            voided_approval = True
            void_pending_extensions_for_ticket(conn, ticket_id=dto.ticket_id, actor_username=ctx.username, now=now)

        ok = update_support_ticket_fields(
            conn,
            ticket_id=dto.ticket_id,
            values=upd,
            expected_row_version=dto.expected_row_version,
        )
        if not ok:
            raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị thay đổi đồng thời. Vui lòng thử lại.")

        added_collabs: list[int] = []
        if "collaborator_ids" in fields_set and dto.collaborator_ids is not None:
            added_collabs, _ = sync_ticket_collaborators(
                conn,
                ticket_id=dto.ticket_id,
                user_ids=dto.collaborator_ids,
                added_by=ctx.username,
                now=now,
            )

        if "progress_pct" in fields_set and current.get("PARENT_TICKET_ID") is not None:
            recalculate_parent_progress_chain(conn, child_ticket_id=dto.ticket_id, now=now)

        if voided_approval:
            insert_ticket_event(
                conn,
                ticket_id=dto.ticket_id,
                actor_username=ctx.username,
                event_code="APPROVAL_VOIDED_ON_EDIT",
                detail={"changed_fields": sorted(fields_set)},
                now=now,
            )
            if current.get("approver_username") and current["approver_username"] != ctx.username:
                notify_targets.append(
                    (
                        str(current["approver_username"]),
                        "OPS_APPROVAL_VOIDED",
                        f"Hủy phiên duyệt {current['TICKET_CODE']}",
                        f"{ctx.username} vừa cập nhật phạm vi phiếu khi đang chờ duyệt; phiếu đã mở lại IN_PROGRESS.",
                    )
                )
        else:
            insert_ticket_event(
                conn,
                ticket_id=dto.ticket_id,
                actor_username=ctx.username,
                event_code="TICKET_UPDATED",
                detail={"changed_fields": sorted(fields_set)},
                now=now,
            )

        for cid in added_collabs:
            if cid in umap and str(umap[cid]["USERNAME"]) != ctx.username:
                notify_targets.append(
                    (
                        str(umap[cid]["USERNAME"]),
                        "OPS_TICKET_COLLAB_ADDED",
                        f"Tham gia phối hợp {current['TICKET_CODE']}",
                        f"{ctx.username} đã thêm bạn vào danh sách phối hợp.",
                    )
                )

        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="UPDATE_DETAILS",
            actor=ctx.username,
            new_data={"changed_fields": sorted(fields_set), "voided_approval": voided_approval},
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    for target_un, ntype, ntitle, nbody in notify_targets:
        notify_user(
            eng,
            target_un,
            ntype,
            ntitle,
            nbody,
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def transition_support_ticket(ctx: Ctx, dto: OpsTicketTransitionDTO) -> dict[str, Any]:
    """Chuyển trạng thái phiếu tuân thủ State Machine chặt, chống tự duyệt và khóa sau đóng."""
    eng = get_recon_engine()
    now = utc_now_naive()
    notify_targets: list[tuple[str, str, str, str]] = []

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)

        if int(current["ROW_VERSION"]) != dto.expected_row_version:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Phiếu đã được người khác cập nhật trước đó. Vui lòng tải lại trước khi lưu.",
            )

        from_status = str(current["STATUS"]).upper()
        to_status = str(dto.to_status).upper()
        ticket_kind = str(current.get("TICKET_KIND") or "BUG").upper()
        assignee_uid = int(current["ASSIGNEE_USER_ID"]) if current.get("ASSIGNEE_USER_ID") is not None else None
        approver_uid = int(current["APPROVER_USER_ID"]) if current.get("APPROVER_USER_ID") is not None else None
        is_creator = str(current.get("REPORTER_USERNAME") or "") == ctx.username
        is_approver = approver_uid is not None and approver_uid == ctx.user_id

        # Phân quyền theo hành động chuyển trạng thái
        if from_status == "PENDING_APPROVAL" and to_status in ("VERIFIED", "IN_PROGRESS"):
            if assignee_uid is not None and assignee_uid == ctx.user_id:
                raise ServiceError(
                    ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN,
                    "Người xử lý không được tự duyệt hoặc tự trả lại phiên nghiệm thu của mình.",
                )
            if not (is_approver or (_is_admin(ctx) and ticket_kind == "BUG")):
                raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ Người duyệt được chỉ định mới có quyền nghiệm thu phiếu.")
        elif from_status == "IN_PROGRESS" and to_status == "VERIFIED":
            if assignee_uid is None or approver_uid is None or assignee_uid != approver_uid or ctx.user_id != assignee_uid:
                raise ServiceError(
                    ErrorCode.FORBIDDEN,
                    "Chỉ Người xử lý kiêm Người duyệt của phiếu mới được tự hoàn tất trực tiếp.",
                )
        elif to_status == "CANCELLED":
            if not (is_creator or is_approver or (_is_admin(ctx) and ticket_kind == "BUG")):
                raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ Người tạo, Người duyệt hoặc Quản trị mới được hủy phiếu.")
        elif to_status == "CLOSED":
            if not (is_creator or is_approver or (_is_admin(ctx) and ticket_kind == "BUG")):
                raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ Người tạo, Người duyệt hoặc Quản trị mới được đóng phiếu.")

        try:
            validate_transition(
                from_status,
                to_status,
                assignee_user_id=assignee_uid,
                approver_user_id=approver_uid,
                blocked_reason=dto.blocked_reason,
                reject_note=dto.reject_note,
                cancel_reason=dto.cancel_reason,
            )
        except BugWorkflowRuleError as exc:
            _raise_rule(exc)

        upd: dict[str, Any] = {"STATUS": to_status, "UPDATED_AT": now}
        if dto.progress_pct is not None:
            upd["PROGRESS_PCT"] = int(dto.progress_pct)
        if to_status == "BLOCKED":
            upd["BLOCKED_REASON"] = mask_sensitive_text(str(dto.blocked_reason or ""), max_len=2000)
        elif from_status == "BLOCKED":
            upd["BLOCKED_REASON"] = None
        if from_status == "PENDING_APPROVAL" and to_status == "IN_PROGRESS":
            upd["REJECT_NOTE"] = mask_sensitive_text(str(dto.reject_note or ""), max_len=2000)
        if to_status == "CANCELLED":
            upd["CANCEL_REASON"] = mask_sensitive_text(str(dto.cancel_reason or ""), max_len=2000)
            void_pending_extensions_for_ticket(conn, ticket_id=dto.ticket_id, actor_username=ctx.username, now=now)
        if to_status == "VERIFIED":
            upd["PROGRESS_PCT"] = 100
            upd["COMPLETED_AT"] = now
        if dto.fix_guide is not None:
            upd["FIX_GUIDE"] = mask_sensitive_text(dto.fix_guide, max_len=8000)
        if dto.root_cause is not None:
            upd["ROOT_CAUSE"] = mask_sensitive_text(dto.root_cause, max_len=8000)

        ok = update_support_ticket_fields(
            conn,
            ticket_id=dto.ticket_id,
            values=upd,
            expected_row_version=dto.expected_row_version,
        )
        if not ok:
            raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị thay đổi đồng thời. Vui lòng thử lại.")

        if to_status == "CANCELLED":
            cancelled_kids = cascade_cancel_descendants(
                conn,
                root_ticket_id=dto.ticket_id,
                reason=str(upd["CANCEL_REASON"] or ""),
                actor_username=ctx.username,
                now=now,
            )
            for ck in cancelled_kids:
                ck_id = int(ck["ID"])
                insert_ticket_event(
                    conn,
                    ticket_id=ck_id,
                    actor_username=ctx.username,
                    event_code="STATUS_CHANGED",
                    detail={"from": ck.get("STATUS"), "to": "CANCELLED", "reason": "Hủy theo việc cha"},
                    now=now,
                )
                write_audit_log(
                    conn,
                    entity="RECON_SUPPORT_TICKET",
                    entity_id=ck_id,
                    action="CASCADE_CANCEL",
                    actor=ctx.username,
                    old_data={"status": ck.get("STATUS")},
                    new_data={"status": "CANCELLED", "parent_ticket_id": dto.ticket_id},
                    now=now,
                )

        if current.get("PARENT_TICKET_ID") is not None and (
            to_status in ("CANCELLED", "VERIFIED") or dto.progress_pct is not None
        ):
            recalculate_parent_progress_chain(conn, child_ticket_id=dto.ticket_id, now=now)

        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="STATUS_CHANGED",
            detail={
                "from": from_status,
                "to": to_status,
                "progress_pct": upd.get("PROGRESS_PCT", current.get("PROGRESS_PCT")),
                "reason": dto.blocked_reason or dto.reject_note or dto.cancel_reason,
            },
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="TRANSITION",
            actor=ctx.username,
            old_data={"status": from_status},
            new_data={"status": to_status, "progress_pct": upd.get("PROGRESS_PCT")},
            now=now,
        )

        tkt_code = str(current["TICKET_CODE"])
        tkt_title = str(current["TITLE"])
        assignee_un = current.get("assignee_username")
        approver_un = current.get("approver_username")
        reporter_un = str(current["REPORTER_USERNAME"])

        if to_status == "PENDING_APPROVAL" and approver_un and approver_un != ctx.username:
            notify_targets.append(
                (
                    str(approver_un),
                    "OPS_PENDING_APPROVAL",
                    f"Chờ duyệt nghiệm thu {tkt_code}",
                    f"{ctx.username} đã gửi nghiệm thu {tkt_code}: {tkt_title}",
                )
            )
        elif from_status == "PENDING_APPROVAL" and to_status == "IN_PROGRESS" and assignee_un and assignee_un != ctx.username:
            notify_targets.append(
                (
                    str(assignee_un),
                    "OPS_APPROVAL_REJECTED",
                    f"Trả lại phiếu {tkt_code}",
                    f"{ctx.username} trả lại để xử lý tiếp: {dto.reject_note}",
                )
            )
        elif to_status == "VERIFIED":
            for un in {assignee_un, reporter_un}:
                if un and str(un) != ctx.username:
                    notify_targets.append(
                        (
                            str(un),
                            "OPS_TICKET_VERIFIED",
                            f"Đã duyệt hoàn thành {tkt_code}",
                            f"{ctx.username} đã xác nhận hoàn thành {tkt_code}.",
                        )
                    )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    for target_un, ntype, ntitle, nbody in notify_targets:
        notify_user(
            eng,
            target_un,
            ntype,
            ntitle,
            nbody,
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def add_checklist_item(ctx: Ctx, dto: OpsChecklistItemDTO) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        item_id = insert_checklist_item(
            conn,
            ticket_id=dto.ticket_id,
            title=mask_sensitive_text(dto.title, max_len=300),
            is_done=dto.is_done,
            sort_order=dto.sort_order,
            done_by=ctx.username if dto.is_done else None,
            now=now,
        )
        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="CHECKLIST_ADDED",
            detail={"item_id": item_id, "title": dto.title[:100]},
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def toggle_checklist_item(ctx: Ctx, dto: OpsChecklistToggleDTO) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        item = get_checklist_item(conn, dto.item_id)
        if item is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy mục checklist.")
        ticket_id = int(item["TICKET_ID"])
        current = get_support_ticket(conn, ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        update_checklist_item_done(
            conn,
            item_id=dto.item_id,
            is_done=dto.is_done,
            done_by=ctx.username,
            now=now,
        )
        insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor_username=ctx.username,
            event_code="CHECKLIST_TOGGLED",
            detail={"item_id": dto.item_id, "is_done": dto.is_done},
            now=now,
        )
        updated = get_support_ticket(conn, ticket_id)
    assert updated is not None
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def delete_checklist_item(ctx: Ctx, item_id: int) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        item = get_checklist_item(conn, item_id)
        if item is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy mục checklist.")
        ticket_id = int(item["TICKET_ID"])
        current = get_support_ticket(conn, ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        repo_delete_checklist_item(conn, item_id)
        insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor_username=ctx.username,
            event_code="CHECKLIST_DELETED",
            detail={"item_id": item_id, "title": str(item.get("TITLE") or "")[:100]},
            now=now,
        )
        updated = get_support_ticket(conn, ticket_id)
    assert updated is not None
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def update_ticket_collaborators(ctx: Ctx, dto: OpsCollaboratorsUpdateDTO) -> dict[str, Any]:
    eng = get_recon_engine()
    now = utc_now_naive()
    notify_targets: list[str] = []
    ticket_code = ""

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)
        umap = _validate_active_users(conn, list(dto.collaborator_ids))
        added_ids, removed_ids = sync_ticket_collaborators(
            conn,
            ticket_id=dto.ticket_id,
            user_ids=dto.collaborator_ids,
            added_by=ctx.username,
            now=now,
        )
        ticket_code = str(current["TICKET_CODE"])
        for uid in added_ids:
            if uid in umap and str(umap[uid]["USERNAME"]) != ctx.username:
                notify_targets.append(str(umap[uid]["USERNAME"]))
        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="COLLABORATORS_UPDATED",
            detail={"added": added_ids, "removed": removed_ids},
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="UPDATE_COLLABS",
            actor=ctx.username,
            new_data={"added": added_ids, "removed": removed_ids},
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    for target_un in notify_targets:
        notify_user(
            eng,
            target_un,
            "OPS_TICKET_COLLAB_ADDED",
            f"Tham gia phối hợp {ticket_code}",
            f"{ctx.username} đã thêm bạn vào danh sách phối hợp của {ticket_code}.",
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    return _serialize_ticket(updated, include_detail=True)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def request_due_extension(ctx: Ctx, dto: OpsExtensionRequestDTO) -> dict[str, Any]:
    """Gửi yêu cầu xin gia hạn deadline lên Người duyệt (tối đa 1 yêu cầu PENDING/phiếu)."""
    eng = get_recon_engine()
    now = utc_now_naive()
    approver_un: str | None = None
    ticket_code = ""

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_access(ctx, current)
        _check_ticket_mutable(current)

        approver_uid = current.get("APPROVER_USER_ID")
        if approver_uid is None:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Phiếu chưa có Người duyệt để xử lý yêu cầu gia hạn.")
        if int(approver_uid) == ctx.user_id:
            raise ServiceError(
                ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN,
                "Bạn đang là Người duyệt của phiếu, không thể tự gửi và tự duyệt gia hạn.",
            )

        old_due = parse_date_opt(current.get("DUE_DATE"))
        try:
            validate_extension_dates(old_due, dto.requested_due_date)
        except BugWorkflowRuleError as exc:
            _raise_rule(exc)
        assert old_due is not None

        if get_pending_extension_for_ticket(conn, dto.ticket_id) is not None:
            raise ServiceError(
                ErrorCode.OPS_PENDING_EXTENSION_EXISTS,
                "Phiếu đã có một yêu cầu gia hạn đang chờ duyệt. Vui lòng đợi kết quả trước khi gửi mới.",
            )

        ext_id = insert_extension_request(
            conn,
            ticket_id=dto.ticket_id,
            requester_user_id=ctx.user_id,
            approver_user_id=int(approver_uid),
            old_due_date=old_due,
            requested_due_date=dto.requested_due_date,
            reason=mask_sensitive_text(dto.reason, max_len=2000),
            now=now,
        )
        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="EXTENSION_REQUESTED",
            detail={
                "ext_req_id": ext_id,
                "old_due_date": old_due.isoformat(),
                "requested_due_date": dto.requested_due_date.isoformat(),
            },
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="REQUEST_EXTENSION",
            actor=ctx.username,
            new_data={"ext_req_id": ext_id, "requested_due_date": dto.requested_due_date.isoformat()},
            now=now,
        )
        approver_un = str(current.get("approver_username") or "")
        ticket_code = str(current["TICKET_CODE"])
        created_ext = get_extension_request(conn, ext_id)
    assert created_ext is not None

    if approver_un and approver_un != ctx.username:
        notify_user(
            eng,
            approver_un,
            "OPS_EXTENSION_REQUESTED",
            f"Xin gia hạn deadline {ticket_code}",
            f"{ctx.username} xin gia hạn {ticket_code} đến {dto.requested_due_date.isoformat()}: {dto.reason[:120]}",
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    return _serialize_extension_request(created_ext)


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def review_due_extension(ctx: Ctx, dto: OpsExtensionReviewDTO) -> dict[str, Any]:
    """Người duyệt phê duyệt hoặc từ chối yêu cầu gia hạn (cấm tự duyệt; giữ ORIGINAL_DUE_DATE)."""
    eng = get_recon_engine()
    now = utc_now_naive()
    requester_un: str | None = None
    ticket_id = 0
    ticket_code = ""

    with eng.begin() as conn:
        er = get_extension_request(conn, dto.ext_req_id)
        if er is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy yêu cầu gia hạn.")
        ticket_id = int(er["TICKET_ID"])
        current = get_support_ticket(conn, ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_mutable(current)

        if str(er.get("STATUS") or "") != "PENDING":
            raise ServiceError(ErrorCode.OPS_INVALID_TRANSITION, "Yêu cầu gia hạn này đã được xử lý trước đó.")

        if int(er["REQUESTER_USER_ID"]) == ctx.user_id or (
            current.get("ASSIGNEE_USER_ID") is not None and int(current["ASSIGNEE_USER_ID"]) == ctx.user_id
        ):
            raise ServiceError(ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN, "Không thể tự duyệt yêu cầu gia hạn của chính mình.")

        ticket_kind = str(current.get("TICKET_KIND") or "BUG").upper()
        is_ext_approver = int(er["APPROVER_USER_ID"]) == ctx.user_id
        if not (is_ext_approver or (_is_admin(ctx) and ticket_kind == "BUG")):
            raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ Người duyệt được giao mới có quyền xử lý yêu cầu gia hạn.")

        if dto.decision == "REJECTED" and not str(dto.review_note or "").strip():
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng nhập lý do khi từ chối yêu cầu gia hạn.")

        clean_note = mask_sensitive_text(dto.review_note, max_len=2000) if dto.review_note else None
        ok_rev = update_extension_request_review(
            conn,
            ext_req_id=dto.ext_req_id,
            status=dto.decision,
            review_note=clean_note,
            reviewed_by=ctx.username,
            now=now,
        )
        if not ok_rev:
            raise ServiceError(ErrorCode.STALE_DATA, "Yêu cầu gia hạn vừa được xử lý đồng thời.")

        if dto.decision == "APPROVED":
            req_due = parse_date_opt(er.get("REQUESTED_DUE_DATE"))
            old_due = parse_date_opt(current.get("DUE_DATE"))
            orig_due = current.get("ORIGINAL_DUE_DATE") or old_due
            ok_tkt = update_support_ticket_fields(
                conn,
                ticket_id=ticket_id,
                values={
                    "DUE_DATE": req_due,
                    "ORIGINAL_DUE_DATE": orig_due,
                    "UPDATED_AT": now,
                },
                expected_row_version=int(current["ROW_VERSION"]),
            )
            if not ok_tkt:
                raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị cập nhật đồng thời. Vui lòng thử lại.")

        insert_ticket_event(
            conn,
            ticket_id=ticket_id,
            actor_username=ctx.username,
            event_code=f"EXTENSION_{dto.decision}",
            detail={
                "ext_req_id": dto.ext_req_id,
                "requested_due_date": _iso(er.get("REQUESTED_DUE_DATE")),
                "review_note": clean_note,
            },
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=ticket_id,
            action=f"EXT_{dto.decision}",
            actor=ctx.username,
            new_data={"ext_req_id": dto.ext_req_id, "decision": dto.decision},
            now=now,
        )
        req_u = get_user_summary(conn, int(er["REQUESTER_USER_ID"]))
        requester_un = str(req_u["USERNAME"]) if req_u else None
        ticket_code = str(current["TICKET_CODE"])
        updated_er = get_extension_request(conn, dto.ext_req_id)
    assert updated_er is not None

    if requester_un and requester_un != ctx.username:
        label = "được chấp thuận" if dto.decision == "APPROVED" else "bị từ chối"
        notify_user(
            eng,
            requester_un,
            f"OPS_EXTENSION_{dto.decision}",
            f"Gia hạn {ticket_code} {label}",
            f"{ctx.username} đã phản hồi yêu cầu gia hạn của {ticket_code}.",
            link=f"/my-incidents?ticket_id={ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=ticket_id,
        )
    return _serialize_extension_request(updated_er)


@service
@requires_menu("ops_incidents")
def transfer_ticket_approver(ctx: Ctx, dto: OpsApproverTransferDTO) -> dict[str, Any]:
    """Admin chuyển Người duyệt (khác Assignee) kèm Audit Log & thông báo người duyệt cũ/mới."""
    require_admin(ctx)
    eng = get_recon_engine()
    now = utc_now_naive()
    old_approver_un: str | None = None
    new_approver_un: str | None = None
    ticket_code = ""

    with eng.begin() as conn:
        current = get_support_ticket(conn, dto.ticket_id)
        if current is None:
            raise ServiceError(ErrorCode.OPS_INCIDENT_NOT_FOUND, "Không tìm thấy phiếu sự cố.")
        _check_ticket_mutable(current)
        assignee_uid = current.get("ASSIGNEE_USER_ID")
        try:
            validate_approver_assignee(
                int(assignee_uid) if assignee_uid is not None else None,
                dto.new_approver_user_id,
            )
        except BugWorkflowRuleError as exc:
            _raise_rule(exc)

        umap = _validate_active_users(conn, [dto.new_approver_user_id])
        new_approver_un = str(umap[dto.new_approver_user_id]["USERNAME"])
        old_approver_un = str(current.get("approver_username") or "") or None
        ticket_code = str(current["TICKET_CODE"])

        ok = update_support_ticket_fields(
            conn,
            ticket_id=dto.ticket_id,
            values={"APPROVER_USER_ID": dto.new_approver_user_id, "UPDATED_AT": now},
            expected_row_version=int(current["ROW_VERSION"]),
        )
        if not ok:
            raise ServiceError(ErrorCode.STALE_DATA, "Phiếu vừa bị thay đổi đồng thời. Vui lòng thử lại.")

        reassign_pending_extension_approver(
            conn, ticket_id=dto.ticket_id, new_approver_user_id=dto.new_approver_user_id
        )
        insert_ticket_event(
            conn,
            ticket_id=dto.ticket_id,
            actor_username=ctx.username,
            event_code="APPROVER_TRANSFERRED",
            detail={
                "old_approver_user_id": current.get("APPROVER_USER_ID"),
                "new_approver_user_id": dto.new_approver_user_id,
                "reason": dto.reason,
            },
            now=now,
        )
        write_audit_log(
            conn,
            entity="RECON_SUPPORT_TICKET",
            entity_id=dto.ticket_id,
            action="TRANSFER_APPROVER",
            actor=ctx.username,
            old_data={"approver_user_id": current.get("APPROVER_USER_ID")},
            new_data={"approver_user_id": dto.new_approver_user_id, "reason": dto.reason},
            now=now,
        )
        updated = get_support_ticket(conn, dto.ticket_id)
    assert updated is not None

    if new_approver_un and new_approver_un != ctx.username:
        notify_user(
            eng,
            new_approver_un,
            "OPS_APPROVER_ASSIGNED",
            f"Được giao duyệt {ticket_code}",
            f"{ctx.username} vừa chuyển quyền duyệt {ticket_code} sang bạn.",
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
            related_type="RECON_SUPPORT_TICKET",
            related_id=dto.ticket_id,
        )
    if old_approver_un and old_approver_un not in (ctx.username, new_approver_un):
        notify_user(
            eng,
            old_approver_un,
            "OPS_APPROVER_TRANSFERRED",
            f"Đã chuyển quyền duyệt {ticket_code}",
            f"{ctx.username} đã chuyển quyền duyệt {ticket_code} cho {new_approver_un}.",
            link=f"/my-incidents?ticket_id={dto.ticket_id}",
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
        collabs = get_ticket_collaborators_map(conn, [int(row["TICKET_ID"])]).get(int(row["TICKET_ID"]), [])
    collab_ids = {int(c["user_id"]) for c in collabs}
    _check_ticket_access(ctx, row, collab_ids=collab_ids)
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


# ---------------------------------------------------------------------------
# Task 1009 — Lịch tháng 7 cột (T2..CN) & Worker nhắc hạn SLA tự động
# ---------------------------------------------------------------------------


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def get_bug_calendar_month(
    ctx: Ctx,
    *,
    year: int | None = None,
    month: int | None = None,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    search: str | None = None,
    view_mode: str | None = None,
) -> dict[str, Any]:
    """Trả dữ liệu Lịch tháng 7 cột theo ACL người dùng, kèm card thống kê không đếm trùng."""
    ref_today = today_vn()
    y = int(year) if year is not None else ref_today.year
    m = int(month) if month is not None else ref_today.month
    if m < 1 or m > 12 or y < 2000 or y > 2100:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tháng hoặc năm lịch không hợp lệ.")

    adm = _is_admin(ctx)
    mode_norm = str(view_mode or "").strip().lower()
    if not adm and mode_norm == "all":
        mode_norm = "mine"

    eng = get_recon_engine()
    with eng.connect() as conn:
        rows = repo_list_support_tickets(
            conn,
            limit=1000,
            team_code=team_code or None,
            status=None,
            source=source if adm else None,
            search=search or None,
            only_user_id=None if adm else ctx.user_id,
            only_reporter_username=None if adm else ctx.username,
            viewer_user_id=ctx.user_id,
            viewer_username=ctx.username,
            is_admin=adm,
            view_mode=mode_norm or None,
        )

    serialized = [_serialize_ticket(r, include_detail=False) for r in rows]
    cal_data = summarize_month_calendar(serialized, y, m, today=ref_today)
    if status:
        filtered_events: dict[str, list[dict[str, Any]]] = {}
        for day_iso, ev_list in cal_data["events_by_date"].items():
            kept = [ev for ev in ev_list if ev.get("status") == status]
            if kept:
                filtered_events[day_iso] = kept
        cal_data["events_by_date"] = filtered_events
    return cal_data


def process_due_bug_slas(
    worker_id: str,
    *,
    engine: Any | None = None,
    as_of_date: date | None = None,
) -> dict[str, int]:
    """Quét phiếu còn mở có Hạn xử lý và gửi nhắc sắp đến hạn / cảnh báo quá hạn (idempotent theo ngày VN)."""
    eng = engine if engine is not None else get_recon_engine()
    ref_day = as_of_date or today_vn()
    rel_type = f"BUG_SLA:{ref_day.isoformat()}"

    with eng.connect() as conn:
        raw_days = get_app_setting(conn, REMINDER_SETTING_KEY)
        reminder_days = parse_reminder_days(raw_days)
        active_rows = list_active_tickets_with_due(conn, terminal_statuses=sorted(TERMINAL_STATUSES))
        already_sent = list_sent_bug_sla_notifications(conn, related_type=rel_type)

    evaluated = evaluate_bug_sla_candidates(
        active_rows,
        today=ref_day,
        reminder_days_before=reminder_days,
    )

    stats = {
        "scanned": len(active_rows),
        "reminded": 0,
        "overdue": 0,
    }

    for row in evaluated["due_soon"]:
        tid = int(row["ID"])
        tcode = str(row["TICKET_CODE"])
        title = str(row["TITLE"])
        aid = int(row["ASSIGNEE_USER_ID"]) if row.get("ASSIGNEE_USER_ID") is not None else None
        auser = str(row.get("assignee_username") or "").strip()
        if aid is not None and auser and (aid, "OPS_BUG_DUE_SOON", tid) not in already_sent:
            days_left = int(row["days_left"])
            due_msg = "Hôm nay là hạn chót" if days_left == 0 else f"Còn {days_left} ngày tới hạn ({row['due_date']})"
            sent = notify_user(
                eng,
                auser,
                "OPS_BUG_DUE_SOON",
                f"Nhắc hạn {tcode}",
                f"{due_msg} cho '{title}' [{worker_id}].",
                link=f"/ops-incidents?ticket_id={tid}",
                related_type=rel_type,
                related_id=tid,
            )
            if sent:
                already_sent.add((aid, "OPS_BUG_DUE_SOON", tid))
                stats["reminded"] += 1

    for row in evaluated["overdue"]:
        tid = int(row["ID"])
        tcode = str(row["TICKET_CODE"])
        title = str(row["TITLE"])
        days_over = int(row["days_overdue"])
        recipients: list[tuple[int, str]] = []
        if row.get("ASSIGNEE_USER_ID") is not None and row.get("assignee_username"):
            recipients.append((int(row["ASSIGNEE_USER_ID"]), str(row["assignee_username"])))
        if row.get("APPROVER_USER_ID") is not None and row.get("approver_username"):
            recipients.append((int(row["APPROVER_USER_ID"]), str(row["approver_username"])))
        for uid, uname in recipients:
            if (uid, "OPS_BUG_OVERDUE", tid) in already_sent:
                continue
            sent = notify_user(
                eng,
                uname,
                "OPS_BUG_OVERDUE",
                f"Quá hạn {tcode}",
                f"Phiếu '{title}' đã quá hạn {days_over} ngày (hạn {row['due_date']}).",
                link=f"/ops-incidents?ticket_id={tid}",
                related_type=rel_type,
                related_id=tid,
            )
            if sent:
                already_sent.add((uid, "OPS_BUG_OVERDUE", tid))
                stats["overdue"] += 1

    return stats


# ---------------------------------------------------------------------------
# Task 1010 — Báo cáo tiến độ & KPI luồng Bug + Xuất CSV/Excel an toàn
# ---------------------------------------------------------------------------


def _load_scoped_tickets_for_report(
    ctx: Ctx,
    *,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    view_mode: str | None = None,
    from_date: date | str | None = None,
    to_date: date | str | None = None,
    limit: int = 10000,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    adm = _is_admin(ctx)
    mode_norm = str(view_mode or "").strip().lower()
    if not adm and mode_norm == "all":
        mode_norm = "mine"

    d_from = parse_date_opt(from_date)
    d_to = parse_date_opt(to_date)
    if d_from and d_to and d_from > d_to:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Từ ngày phải nhỏ hơn hoặc bằng Đến ngày.")

    meta = get_support_metadata_options(ctx)
    teams = list(meta.data.get("teams") or []) if (meta.ok and isinstance(meta.data, dict)) else []
    eng = get_recon_engine()
    with eng.connect() as conn:
        raw_rows = repo_list_support_tickets(
            conn,
            limit=max(1, min(20000, int(limit))),
            team_code=team_code or None,
            status=status or None,
            source=source if adm else None,
            only_user_id=None if adm else ctx.user_id,
            only_reporter_username=None if adm else ctx.username,
            viewer_user_id=ctx.user_id,
            viewer_username=ctx.username,
            is_admin=adm,
            view_mode=mode_norm or None,
        )
    serialized = [_serialize_ticket(r, include_detail=False) for r in raw_rows]
    summary = compute_bug_report_summary(
        serialized,
        teams=teams,
        from_date=d_from,
        to_date=d_to,
    )
    return list(summary.get("filtered_items") or []), summary


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def get_bug_report_summary(
    ctx: Ctx,
    *,
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    view_mode: str | None = None,
    from_date: date | str | None = None,
    to_date: date | str | None = None,
) -> dict[str, Any]:
    """Lấy toàn bộ KPI, breakdown theo Trạng thái/Team/Ưu tiên và danh sách quá hạn theo ACL."""
    _items, summary = _load_scoped_tickets_for_report(
        ctx,
        team_code=team_code,
        status=status,
        source=source,
        view_mode=view_mode,
        from_date=from_date,
        to_date=to_date,
    )
    summary.pop("filtered_items", None)
    return summary


@service
@requires_menu("ops_incidents", "my_incidents", any_of=True)
def export_bug_report(
    ctx: Ctx,
    *,
    fmt: str = "xlsx",
    team_code: str | None = None,
    status: str | None = None,
    source: str | None = None,
    view_mode: str | None = None,
    from_date: date | str | None = None,
    to_date: date | str | None = None,
) -> dict[str, Any]:
    """Xuất báo cáo tiến độ Bug dạng CSV (UTF-8 BOM) hoặc Excel (.xlsx) chống formula injection."""
    fmt_norm = str(fmt or "xlsx").strip().lower()
    if fmt_norm not in ("csv", "xlsx"):
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Định dạng xuất chỉ hỗ trợ csv hoặc xlsx.")

    eng = get_recon_engine()
    with eng.connect() as conn:
        max_rows = parse_export_max_rows(get_app_setting(conn, EXPORT_MAX_ROWS_SETTING_KEY))

    items, _summary = _load_scoped_tickets_for_report(
        ctx,
        team_code=team_code,
        status=status,
        source=source,
        view_mode=view_mode,
        from_date=from_date,
        to_date=to_date,
        limit=max_rows,
    )

    stamp = today_vn().strftime("%Y%m%d")
    if fmt_norm == "csv":
        payload = build_bug_report_csv(items, max_rows=max_rows)
        return {
            "bytes": payload,
            "file_name": f"bao_cao_bug_{stamp}.csv",
            "media_type": "text/csv; charset=utf-8",
            "count": min(len(items), max_rows),
        }

    flt_parts: list[str] = []
    if from_date or to_date:
        flt_parts.append(f"Khoảng ngày: {from_date or '...'} → {to_date or '...'}")
    if team_code:
        flt_parts.append(f"Team: {team_code}")
    if status:
        flt_parts.append(f"Trạng thái: {status}")
    payload = build_bug_report_excel(
        items,
        exported_by=ctx.username,
        filters_info=" · ".join(flt_parts),
        max_rows=max_rows,
    )
    return {
        "bytes": payload,
        "file_name": f"bao_cao_bug_{stamp}.xlsx",
        "media_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "count": min(len(items), max_rows),
    }
