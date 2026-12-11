"""Service Quản trị & Vận hành Hệ thống Quy trình phê duyệt nhiều cấp (Task 132–133).

Trách nhiệm:
- CRUD Quy trình & Chuỗi cấp duyệt (``list_policies``, ``get_policy_detail``,
  ``get_rule_builder_catalog``, ``save_policy_with_steps``, ``toggle_policy_active``,
  ``clone_policy``, ``delete_policy``, ``dry_run_policy``).
- Tự động tăng ``POLICY_VERSION + 1`` khi sửa quy trình đã phát sinh hồ sơ, bảo toàn
  ``POLICY_SNAPSHOT_JSON`` cho các phiên đang chạy dở.
- Vòng đời phê duyệt đa phân hệ qua Entity Approval Adapter Registry (``OCR_DOC``,
  ``ISSUE``): ``submit_for_approval``, ``recall_submission``, ``act_on_approval_step``,
  ``get_entity_approval_timeline``, ``list_pending_for_user``.
- Ủy quyền 1 tầng (``list_approval_delegations``, ``save_approval_delegation``,
  ``revoke_approval_delegation``), Chuyển giao bởi Admin (``admin_reassign_step_task``),
  Duyệt hàng loạt an toàn (``bulk_approve_entities``).
- Bộ xử lý SLA & Leo thang quá hạn cho Worker (``process_due_approval_slas``) kèm
  phát thông báo đa kênh ``IN_APP`` / ``EMAIL`` / ``CHAT`` hoàn toàn SAU commit.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, desc, select

from app.core.audit import write_audit_log
from app.core.context import Ctx, Role
from app.core.logging import get_logger
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, get_app_setting
from app.db.metadata import (
    recon_issue,
    recon_ocr_line,
    recon_result_row,
    recon_run,
    recon_template,
    recon_user,
)
from app.engine.approval_rules import (
    build_issue_eval_context,
    build_ocr_eval_context,
    describe_condition_group,
    evaluate_condition_group,
    extract_dynamic_fields_for_entity,
    extract_dynamic_fields_from_doc_types,
    has_condition_rules,
    lint_policy_definition,
    match_active_policy,
    resolve_step_approver_details,
    simulate_policy_flow,
)
from app.engine.approval_sla import (
    BusinessHoursConfig,
    classify_sla_urgency,
    compute_sla_due_at,
    detect_delegation_cycle,
    parse_business_hours_config,
)
from app.repo import approval_repo
from app.repo import ocr as ocr_repo
from app.schemas.approval import (
    ENTITY_TYPE_LABELS,
    OPERATOR_LABELS,
    ApprovalActionDTO,
    ApprovalAdminReassignDTO,
    ApprovalBulkApproveDTO,
    ApprovalDelegationSaveDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.approval_adapters import (
    ApprovalEntityAdapter,
    EntityApprovalBundle,
    extract_issue_diff_amount_from_result_row,
    get_approval_entity_adapter,
    list_registered_approval_entity_types,
)
from app.services.chat import send_system_chat_notification
from app.services.mail_dispatcher import dispatch_event_mail
from app.services.notification import notify_user
from app.services.perm import check_owned, effective_menus, has_role, is_admin, requires_menu

logger = get_logger("approval_workflow")

_SOURCE_CHANNEL_OPTIONS: list[dict[str, str]] = [
    {"value": "WEB_UI", "label": "Tải lên Web UI"},
    {"value": "WATCH_FOLDER", "label": "Watch Folder máy chủ"},
    {"value": "WEB_API", "label": "Web API Push"},
]


# ---------------------------------------------------------------------------
# Helpers nội bộ (dùng chung cho Policy CRUD, Runtime, Delegation & SLA Worker)
# ---------------------------------------------------------------------------


def _require_admin(ctx: Ctx, action_label: str, *, engine: Engine | None = None) -> None:
    if not has_role(ctx, "ADMIN", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            f"Chỉ quản trị viên (ADMIN) mới có quyền {action_label}.",
        )


def _require_adapter_menu(ctx: Ctx, adapter: ApprovalEntityAdapter, *, engine: Engine) -> None:
    if not (is_admin(ctx, engine=engine) or adapter.required_menu in effective_menus(ctx, engine=engine)):
        raise ServiceError(ErrorCode.FORBIDDEN, "Bạn không có quyền truy cập phân hệ này.")


def _load_business_hours_config(conn: Connection) -> BusinessHoursConfig:
    """Đọc cấu hình khung giờ hành chính ``approval_business_hours_json`` từ ``RECON_APP_SETTING``."""
    raw = get_app_setting(conn, "approval_business_hours_json")
    if not raw:
        return BusinessHoursConfig()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, Mapping):
            return parse_business_hours_config(parsed)
    except (ValueError, TypeError):
        logger.warn("Cấu hình approval_business_hours_json không hợp lệ, áp dụng khung giờ mặc định")
    return BusinessHoursConfig()


def _parse_iso_to_naive_utc(raw: str, label: str) -> datetime:
    text = str(raw or "").strip()
    if not text:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"{label} không được để trống.")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"{label} không đúng định dạng ngày giờ hợp lệ.") from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _field_labels_for_entity(
    entity_type: str,
    *,
    doc_types: Sequence[Mapping[str, Any]] | None = None,
    doc_type_codes: Sequence[str] | None = None,
) -> dict[str, str]:
    fields = extract_dynamic_fields_for_entity(
        entity_type,
        doc_types=doc_types,
        doc_type_codes=doc_type_codes,
    )
    return {str(f["key"]): str(f["label"]) for f in fields}


def _field_labels_for_doc_types(
    doc_types: list[dict[str, Any]],
    *,
    doc_type_codes: list[str] | None = None,
) -> dict[str, str]:
    fields = extract_dynamic_fields_from_doc_types(doc_types, doc_type_codes=doc_type_codes)
    return {str(f["key"]): str(f["label"]) for f in fields}


def _policy_structural_signature(policy: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Chuẩn hóa phần cấu trúc nghiệp vụ của quy trình để phát hiện thay đổi cần tăng POLICY_VERSION."""
    norm_steps = [
        {
            "step_no": int(s["step_no"]),
            "step_name": str(s["step_name"]),
            "approver_type": str(s["approver_type"]),
            "approver_refs": list(s.get("approver_refs") or []),
            "approval_mode": str(s["approval_mode"]),
            "quorum_count": s.get("quorum_count"),
            "skip_condition": s.get("skip_condition"),
            "send_back_target": str(s["send_back_target"]),
            "allow_bulk": bool(s.get("allow_bulk", False)),
            "sla_hours": s.get("sla_hours"),
            "sla_calendar_mode": str(s.get("sla_calendar_mode") or "WALL_CLOCK"),
            "remind_before_minutes": s.get("remind_before_minutes"),
            "notify_channels": list(
                s["notify_channels"] if isinstance(s.get("notify_channels"), list) else ["IN_APP"]
            ),
            "escalation_action": str(s.get("escalation_action") or "NONE"),
            "escalate_to_type": s.get("escalate_to_type"),
            "escalate_to_refs": list(s.get("escalate_to_refs") or []),
        }
        for s in sorted(steps, key=lambda x: int(x["step_no"]))
    ]
    return {
        "entity_type": str(policy.get("entity_type") or "OCR_DOC"),
        "scope_filter": policy.get("scope_filter") or {"doc_type_codes": [], "source_channels": []},
        "trigger_mode": str(policy.get("trigger_mode") or "MANUAL_SUBMIT"),
        "condition_rules": policy.get("condition_rules"),
        "priority": int(policy.get("priority") or 100),
        "maker_checker_mode": str(policy.get("maker_checker_mode") or "NO_SELF_APPROVE"),
        "require_comment_on_override": bool(policy.get("require_comment_on_override", True)),
        "post_action": policy.get("post_action") or {"emit_webhook": True, "auto_push_dataset": False},
        "steps": norm_steps,
    }


def _policy_snapshot_payload(policy: dict[str, Any]) -> dict[str, Any]:
    """Tạo bản chụp bất biến của quy trình tại thời điểm khởi tạo phiên phê duyệt."""
    return {
        "id": int(policy["id"]),
        "code": str(policy["code"]),
        "name": str(policy["name"]),
        "entity_type": str(policy["entity_type"]),
        "policy_version": int(policy["policy_version"]),
        "trigger_mode": str(policy["trigger_mode"]),
        "maker_checker_mode": str(policy["maker_checker_mode"]),
        "require_comment_on_override": bool(policy.get("require_comment_on_override", True)),
        "post_action": copy.deepcopy(policy.get("post_action") or {"emit_webhook": True, "auto_push_dataset": False}),
        "scope_filter": copy.deepcopy(policy.get("scope_filter") or {"doc_type_codes": [], "source_channels": []}),
        "condition_rules": copy.deepcopy(policy.get("condition_rules")),
        "steps": [
            {
                "step_no": int(s["step_no"]),
                "step_name": str(s["step_name"]),
                "approver_type": str(s["approver_type"]),
                "approver_refs": list(s.get("approver_refs") or []),
                "approval_mode": str(s["approval_mode"]),
                "quorum_count": s.get("quorum_count"),
                "skip_condition": copy.deepcopy(s.get("skip_condition")),
                "send_back_target": str(s.get("send_back_target") or "SUBMITTER"),
                "allow_bulk": bool(s.get("allow_bulk", False)),
                "sla_hours": s.get("sla_hours"),
                "sla_calendar_mode": str(s.get("sla_calendar_mode") or "WALL_CLOCK"),
                "remind_before_minutes": s.get("remind_before_minutes"),
                "notify_channels": list(
                    s.get("notify_channels") if s.get("notify_channels") is not None else ["IN_APP"]
                ),
                "escalation_action": str(s.get("escalation_action") or "NONE"),
                "escalate_to_type": s.get("escalate_to_type"),
                "escalate_to_refs": list(s.get("escalate_to_refs") or []),
            }
            for s in sorted(policy.get("steps") or [], key=lambda x: int(x["step_no"]))
        ],
    }


def _dispatch_multi_channel_notifications(engine: Engine, items: list[dict[str, Any]]) -> None:
    """Phát thông báo đa kênh ``IN_APP`` / ``EMAIL`` / ``CHAT`` SAU KHI transaction chính đã commit (DB-002)."""
    if not items:
        return

    need_contacts = any(
        any(str(ch).upper() in ("EMAIL", "CHAT") for ch in (item.get("channels") or ["IN_APP"]))
        for item in items
    )
    contacts: dict[str, dict[str, Any]] = {}
    if need_contacts:
        all_recipients = sorted(
            {
                str(u).strip()
                for item in items
                for u in (item.get("recipients") or [])
                if u and str(u).strip() and str(u).strip() != "system"
            }
        )
        if all_recipients:
            try:
                with engine.connect() as conn:
                    contacts = approval_repo.get_active_users_contact_map(conn, all_recipients)
            except Exception as exc:  # noqa: BLE001 — không làm hỏng luồng sau commit
                logger.warn("Không nạp được danh bạ người nhận thông báo phê duyệt", error=str(exc))

    log_rows: list[dict[str, Any]] = []
    sent_ts = utc_now_naive()

    def _append_log(
        inst_id: int | None,
        round_no: int,
        step_no: int | None,
        ev_type: str,
        channel: str,
        recipient: str,
        status: str,
        error_detail: str | None = None,
    ) -> None:
        if inst_id is None:
            return
        log_rows.append(
            {
                "instance_id": int(inst_id),
                "round_no": int(round_no or 1),
                "step_no": int(step_no) if step_no is not None else None,
                "event_type": ev_type,
                "channel": channel,
                "recipient": recipient,
                "status": status,
                "error_detail": str(error_detail)[:500] if error_detail else None,
                "sent_at": sent_ts,
            }
        )

    for item in items:
        recipients = [
            str(u).strip()
            for u in (item.get("recipients") or [])
            if u and str(u).strip() and str(u).strip() != "system"
        ]
        if not recipients:
            continue
        channels = [str(ch).strip().upper() for ch in (item.get("channels") or ["IN_APP"]) if str(ch or "").strip()]
        if not channels:
            channels = ["IN_APP"]

        event_type = str(item["event_type"])
        title = str(item["title"])
        message = str(item["message"])
        link = item.get("link")
        related_type = item.get("related_type")
        related_id = item.get("related_id")
        raw_inst_id = item.get("instance_id")
        inst_id_val = int(raw_inst_id) if raw_inst_id is not None else None
        round_no_val = int(item.get("round_no") or 1)
        raw_step_no = item.get("step_no")
        step_no_val = int(raw_step_no) if raw_step_no is not None else None

        if "IN_APP" in channels:
            for username in recipients:
                try:
                    sent_ok = notify_user(
                        engine,
                        username,
                        event_type,
                        title,
                        message,
                        link=link,
                        related_type=related_type,
                        related_id=related_id,
                    )
                    if sent_ok is False:
                        _append_log(
                            inst_id_val,
                            round_no_val,
                            step_no_val,
                            event_type,
                            "IN_APP",
                            username,
                            "SKIPPED",
                            "Người dùng tắt thông báo hoặc không hoạt động",
                        )
                    else:
                        _append_log(inst_id_val, round_no_val, step_no_val, event_type, "IN_APP", username, "SENT")
                except Exception as exc:  # noqa: BLE001
                    logger.warn(
                        "Gửi thông báo In-App thất bại",
                        username=username,
                        event_type=event_type,
                        error=str(exc),
                    )
                    _append_log(
                        inst_id_val,
                        round_no_val,
                        step_no_val,
                        event_type,
                        "IN_APP",
                        username,
                        "FAILED",
                        str(exc),
                    )

        if "EMAIL" in channels:
            email_users: list[tuple[str, str]] = []
            for u in recipients:
                em = str((contacts.get(u) or {}).get("email") or "").strip()
                if em:
                    email_users.append((u, em))
                else:
                    _append_log(
                        inst_id_val,
                        round_no_val,
                        step_no_val,
                        event_type,
                        "EMAIL",
                        u,
                        "SKIPPED",
                        "Người nhận chưa cấu hình địa chỉ email",
                    )

            emails = sorted({em for _, em in email_users})
            if emails:
                email_status = "SENT"
                email_err: str | None = None
                try:
                    mail_payload = item.get("mail_payload") or {
                        "title": title,
                        "message": message,
                        "event_type": event_type,
                        "links": {"detail": str(link or "")},
                    }
                    mail_res = dispatch_event_mail(
                        event_type,
                        emails,
                        mail_payload,
                        custom_subject=title,
                        fallback_subject=title,
                    )
                    if isinstance(mail_res, dict) and not mail_res.get("ok"):
                        err_code = str(mail_res.get("code") or "").strip().upper()
                        email_err = str(mail_res.get("message") or err_code or "Gửi email thất bại")
                        email_status = "SKIPPED" if err_code == "SMTP_NOT_CONFIGURED" else "FAILED"
                except Exception as exc:  # noqa: BLE001 — SMTP chưa cấu hình không được làm sập luồng
                    logger.warn("Gửi email thông báo phê duyệt thất bại", event_type=event_type, error=str(exc))
                    email_status = "FAILED"
                    email_err = str(exc)

                for u, _em in email_users:
                    _append_log(
                        inst_id_val,
                        round_no_val,
                        step_no_val,
                        event_type,
                        "EMAIL",
                        u,
                        email_status,
                        email_err,
                    )

        if "CHAT" in channels:
            for username in recipients:
                info = contacts.get(username)
                if not info or not info.get("id"):
                    _append_log(
                        inst_id_val,
                        round_no_val,
                        step_no_val,
                        event_type,
                        "CHAT",
                        username,
                        "SKIPPED",
                        "Không tìm thấy tài khoản Chat của người nhận",
                    )
                    continue
                try:
                    chat_ok = send_system_chat_notification(
                        engine,
                        int(info["id"]),
                        title,
                        message,
                        link_url=str(link) if link else None,
                    )
                    if chat_ok is False:
                        _append_log(
                            inst_id_val,
                            round_no_val,
                            step_no_val,
                            event_type,
                            "CHAT",
                            username,
                            "FAILED",
                            "Không thể gửi tin nhắn Chat nội bộ",
                        )
                    else:
                        _append_log(inst_id_val, round_no_val, step_no_val, event_type, "CHAT", username, "SENT")
                except Exception as exc:  # noqa: BLE001
                    logger.warn(
                        "Gửi tin nhắn Chat thông báo phê duyệt thất bại",
                        username=username,
                        event_type=event_type,
                        error=str(exc),
                    )
                    _append_log(
                        inst_id_val,
                        round_no_val,
                        step_no_val,
                        event_type,
                        "CHAT",
                        username,
                        "FAILED",
                        str(exc),
                    )

    if log_rows:
        try:
            with engine.begin() as conn:
                approval_repo.insert_notif_logs(conn, log_rows)
        except Exception as exc:  # noqa: BLE001 — không làm sập luồng chính nếu lỗi ghi log phụ
            logger.warn("Không lưu được nhật ký gửi thông báo phê duyệt", error=str(exc))


def _fire_notifications(engine: Engine, items: list[dict[str, Any]]) -> None:
    """Wrapper tương thích ngược phát thông báo sau commit (gọi ``_dispatch_multi_channel_notifications``)."""
    _dispatch_multi_channel_notifications(engine, items)


def _build_tasks_for_steps(
    *,
    instance_id: int,
    round_no: int,
    steps: list[dict[str, Any]],
    eval_ctx: dict[str, Any],
    field_labels: dict[str, str],
    now: datetime,
    business_cfg: BusinessHoursConfig | None = None,
) -> tuple[list[dict[str, Any]], int | None, dict[str, Any] | None]:
    """Sinh danh sách task cho chuỗi cấp, tự đánh dấu SKIPPED ở đầu và tính ``DUE_AT`` cho cấp PENDING."""
    tasks: list[dict[str, Any]] = []
    first_pending_step_no: int | None = None
    first_pending_step_def: dict[str, Any] | None = None

    for st in sorted(steps, key=lambda x: int(x["step_no"])):
        skip_cond = st.get("skip_condition")
        is_skipped = has_condition_rules(skip_cond) and evaluate_condition_group(skip_cond, eval_ctx)
        skip_reason: str | None = None
        due_at: datetime | None = None

        if is_skipped:
            status = "SKIPPED"
            skip_reason = f"Tự động bỏ qua: {describe_condition_group(skip_cond, field_labels)}"[:500]
        elif first_pending_step_no is None:
            status = "PENDING"
            first_pending_step_no = int(st["step_no"])
            first_pending_step_def = st
            due_at = compute_sla_due_at(
                now,
                st.get("sla_hours"),
                str(st.get("sla_calendar_mode") or "WALL_CLOCK"),
                business_cfg=business_cfg,
            )
        else:
            status = "WAITING"

        approval_mode = str(st["approval_mode"]).upper()
        quorum_req = int(st["quorum_count"]) if approval_mode == "QUORUM" and st.get("quorum_count") else None
        tasks.append(
            {
                "INSTANCE_ID": int(instance_id),
                "ROUND_NO": int(round_no),
                "STEP_NO": int(st["step_no"]),
                "STEP_NAME": str(st["step_name"])[:160],
                "ASSIGNED_TYPE": str(st["approver_type"]),
                "ASSIGNED_REFS_JSON": list(st.get("approver_refs") or []),
                "APPROVAL_MODE": approval_mode,
                "QUORUM_REQUIRED": quorum_req,
                "ALLOW_BULK": "Y" if st.get("allow_bulk") else "N",
                "DUE_AT": due_at,
                "REMINDED_AT": None,
                "ESCALATED_AT": None,
                "ESCALATED_TO_JSON": None,
                "DELEGATED_FROM_USER_ID": None,
                "STATUS": status,
                "SKIP_REASON": skip_reason,
                "APPROVALS_JSON": [],
                "ACTED_BY": None,
                "ACTED_AT": None,
                "COMMENT_TEXT": None,
                "CREATED_AT": now,
            }
        )
    return tasks, first_pending_step_no, first_pending_step_def


def _latest_round_tasks_by_step(all_tasks: list[dict[str, Any]], round_no: int) -> list[dict[str, Any]]:
    """Lấy bản ghi task mới nhất của từng STEP_NO trong vòng ``round_no`` (hỗ trợ SEND_BACK về PREVIOUS_STEP)."""
    latest: dict[int, dict[str, Any]] = {}
    for t in all_tasks:
        if int(t["round_no"]) != int(round_no):
            continue
        latest[int(t["step_no"])] = t
    return [latest[k] for k in sorted(latest.keys())]


def _get_current_pending_task(
    all_tasks: list[dict[str, Any]],
    round_no: int,
    step_no: int | None,
) -> dict[str, Any] | None:
    if step_no is None:
        return None
    matches = [
        t
        for t in all_tasks
        if int(t["round_no"]) == int(round_no)
        and int(t["step_no"]) == int(step_no)
        and t["status"] == "PENDING"
    ]
    return matches[-1] if matches else None


def _prior_approvers_in_round(
    all_tasks: list[dict[str, Any]],
    round_no: int,
    *,
    before_step_no: int | None = None,
) -> set[str]:
    """Lấy tập người đã duyệt ở các cấp TRƯỚC ``before_step_no`` (theo trạng thái mới nhất mỗi cấp)."""
    latest = _latest_round_tasks_by_step(all_tasks, round_no)
    out: set[str] = set()
    for t in latest:
        if before_step_no is not None and int(t["step_no"]) >= int(before_step_no):
            continue
        if t["status"] == "APPROVED":
            if t.get("acted_by"):
                out.add(str(t["acted_by"]))
            for entry in t.get("approvals") or []:
                if isinstance(entry, dict) and entry.get("username"):
                    out.add(str(entry["username"]))
    return out


def _finalize_instance_approval_in_tx(
    conn: Connection,
    *,
    adapter: ApprovalEntityAdapter,
    bundle: EntityApprovalBundle,
    instance_id: int,
    post_action: Mapping[str, Any],
    actor: str,
    final_note: str | None,
    now: datetime,
    expected_instance_row_version: int | None = None,
    use_doc_optimistic_lock: bool = False,
) -> tuple[int, int | None]:
    """Hoàn tất phê duyệt phiên ở cấp cuối trong transaction: đổi instance APPROVED + gọi adapter."""
    inst_updated = approval_repo.update_instance(
        conn,
        int(instance_id),
        {
            "STATUS": "APPROVED",
            "CURRENT_STEP_NO": None,
            "COMPLETED_BY": actor[:60],
            "COMPLETED_AT": now,
            "FINAL_NOTE": (final_note or "").strip() or None,
        },
        expected_row_version=expected_instance_row_version,
    )
    if expected_instance_row_version is not None and inst_updated == 0:
        raise ServiceError(
            ErrorCode.STALE_DATA,
            "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
        )

    return adapter.on_final_approved(
        conn,
        bundle,
        int(instance_id),
        post_action,
        actor,
        final_note,
        now,
        use_doc_optimistic_lock=use_doc_optimistic_lock,
    )


# ---------------------------------------------------------------------------
# 1. Quản trị Quy trình phê duyệt (/approval-workflows)
# ---------------------------------------------------------------------------


@service
@requires_menu("approval_workflows")
def list_policies(
    ctx: Ctx,
    *,
    entity_type: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.begin() as conn:
        approval_repo.seed_default_draft_policy_if_empty(conn)
    with eng.connect() as conn:
        return approval_repo.list_policies(conn, entity_type=entity_type, is_active=is_active, search=search)


@service
@requires_menu("approval_workflows")
def get_policy_detail(
    ctx: Ctx,
    policy_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        policy = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=True)
        if policy is None:
            raise ServiceError(ErrorCode.APPROVAL_POLICY_NOT_FOUND, f"Không tìm thấy quy trình phê duyệt id={policy_id}.")
        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        doc_types = ocr_repo.list_doc_types(conn)

    active_roles = {r["code"] for r in roles}
    active_users = {u["username"] for u in users}
    scope_codes = (policy.get("scope_filter") or {}).get("doc_type_codes") or None
    field_labels = _field_labels_for_entity(
        str(policy.get("entity_type") or "OCR_DOC"),
        doc_types=doc_types,
        doc_type_codes=scope_codes,
    )
    lint_issues = lint_policy_definition(
        policy,
        policy.get("steps") or [],
        active_roles,
        active_users,
        role_members_map=role_members_map,
    )
    policy["lint_issues"] = lint_issues
    policy["condition_summary"] = describe_condition_group(policy.get("condition_rules"), field_labels)
    for st in policy.get("steps") or []:
        st["skip_summary"] = (
            describe_condition_group(st.get("skip_condition"), field_labels) if st.get("skip_condition") else ""
        )
    policy["can_edit"] = has_role(ctx, "ADMIN", engine=eng)
    return policy


@service
@requires_menu("approval_workflows")
def get_rule_builder_catalog(
    ctx: Ctx,
    *,
    entity_type: str = "OCR_DOC",
    doc_type_codes: list[str] | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Trả catalog trường điều kiện đọc động theo phân hệ (``OCR_DOC`` | ``ISSUE``) + vai trò/người dùng."""
    eng = engine if engine is not None else get_recon_engine()
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
    with eng.connect() as conn:
        doc_types = ocr_repo.list_doc_types(conn, only_active=True)
        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        recent_docs = ocr_repo.list_docs(conn, limit=50)
        recent_issues = (
            conn.execute(
                select(
                    recon_issue.c.ID,
                    recon_issue.c.KEY_TEXT,
                    recon_issue.c.STATUS,
                    recon_template.c.CODE.label("TEMPLATE_CODE"),
                )
                .outerjoin(recon_template, recon_issue.c.TEMPLATE_ID == recon_template.c.ID)
                .order_by(desc(recon_issue.c.UPDATED_AT), desc(recon_issue.c.ID))
                .limit(50)
            )
            .mappings()
            .fetchall()
        )
        templates: list[dict[str, str]] = []
        if eff_entity == "ISSUE":
            tmpl_rows = (
                conn.execute(
                    select(recon_template.c.CODE, recon_template.c.NAME)
                    .where(recon_template.c.STATUS == "ACTIVE")
                    .order_by(recon_template.c.CODE.asc())
                )
                .mappings()
                .fetchall()
            )
            templates = [
                {"code": str(r["CODE"]), "name": str(r["NAME"] or r["CODE"])}
                for r in tmpl_rows
            ]

    fields = extract_dynamic_fields_for_entity(
        eff_entity,
        doc_types=doc_types,
        doc_type_codes=doc_type_codes,
    )
    sample_issues = [
        {
            "id": int(r["ID"]),
            "label": f"#{r['ID']} · {r['TEMPLATE_CODE'] or 'ISSUE'} · {str(r['KEY_TEXT'] or '')[:60]}",
            "status": str(r["STATUS"] or "OPEN"),
            "template_code": str(r["TEMPLATE_CODE"] or ""),
        }
        for r in recent_issues
    ]
    sample_docs = [
        {
            "id": d["id"],
            "label": f"#{d['id']} · {d['doc_type_code']} · {d['file_name']}",
            "doc_type_code": d["doc_type_code"],
            "review_status": d["review_status"],
        }
        for d in recent_docs
    ]
    return {
        "entity_type": eff_entity,
        "entity_types": [{"value": k, "label": v} for k, v in ENTITY_TYPE_LABELS.items()],
        "registered_entity_types": list_registered_approval_entity_types(),
        "doc_types": [
            {"value": dt["code"], "label": f"{dt['code']} — {dt['name']}", "name": dt["name"]}
            for dt in doc_types
        ],
        "source_channels": list(_SOURCE_CHANNEL_OPTIONS),
        "fields": fields,
        "field_labels": {str(f["key"]): str(f["label"]) for f in fields},
        "operators": [{"value": k, "label": v} for k, v in OPERATOR_LABELS.items()],
        "roles": roles,
        "users": users,
        "role_members_map": role_members_map,
        "sample_docs": sample_issues if eff_entity == "ISSUE" else sample_docs,
        "sample_issues": sample_issues,
        "templates": templates,
        "can_edit": has_role(ctx, "ADMIN", engine=eng),
    }


@service
@requires_menu("approval_workflows")
def save_policy_with_steps(
    ctx: Ctx,
    dto: ApprovalPolicySaveDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Tạo mới hoặc cập nhật Quy trình phê duyệt cùng toàn bộ chuỗi cấp trong 1 transaction."""
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, "lưu cấu hình quy trình phê duyệt", engine=eng)
    now = utc_now_naive()

    steps_payload = [
        {
            "step_no": int(s.step_no),
            "step_name": s.step_name,
            "approver_type": s.approver_type,
            "approver_refs": list(s.approver_refs),
            "approval_mode": s.approval_mode,
            "quorum_count": s.quorum_count,
            "skip_condition": s.skip_condition.model_dump() if s.skip_condition is not None else None,
            "send_back_target": s.send_back_target,
            "allow_bulk": bool(s.allow_bulk),
            "sla_hours": s.sla_hours,
            "sla_calendar_mode": s.sla_calendar_mode,
            "remind_before_minutes": s.remind_before_minutes,
            "notify_channels": list(s.notify_channels),
            "escalation_action": s.escalation_action,
            "escalate_to_type": s.escalate_to_type,
            "escalate_to_refs": list(s.escalate_to_refs),
        }
        for s in sorted(dto.steps, key=lambda x: x.step_no)
    ]

    with eng.begin() as conn:
        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_roles = {r["code"] for r in roles}
        active_users = {u["username"] for u in users}
        lint_issues = lint_policy_definition(
            dto,
            dto.steps,
            active_roles,
            active_users,
            role_members_map=role_members_map,
        )
        lint_errors = [x for x in lint_issues if x.get("level") == "error"]
        if dto.is_active and lint_errors:
            raise ServiceError(
                ErrorCode.APPROVAL_POLICY_INVALID,
                f"Không thể kích hoạt quy trình vì còn {len(lint_errors)} lỗi cấu hình: {lint_errors[0]['message']}",
                details={"lint_issues": lint_issues},
            )

        existing_by_code = approval_repo.get_policy_by_code(conn, dto.code)
        if dto.id is None:
            if existing_by_code is not None:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_DUPLICATE,
                    f"Mã quy trình '{dto.code}' đã tồn tại.",
                )
            policy_id = approval_repo.create_policy(
                conn,
                {
                    "CODE": dto.code,
                    "NAME": dto.name,
                    "DESCRIPTION": (dto.description or "").strip() or None,
                    "ENTITY_TYPE": dto.entity_type,
                    "SCOPE_FILTER_JSON": dto.scope_filter.model_dump(),
                    "TRIGGER_MODE": dto.trigger_mode,
                    "CONDITION_RULES_JSON": (
                        dto.condition_rules.model_dump() if dto.condition_rules is not None else None
                    ),
                    "PRIORITY": int(dto.priority),
                    "MAKER_CHECKER_MODE": dto.maker_checker_mode,
                    "REQUIRE_COMMENT_ON_OVERRIDE": "Y" if dto.require_comment_on_override else "N",
                    "POST_ACTION_JSON": dto.post_action.model_dump(),
                    "POLICY_VERSION": 1,
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": 1,
                },
            )
            approval_repo.replace_policy_steps(conn, policy_id, steps_payload, now=now)
            write_audit_log(
                conn,
                "RECON_APPROVAL_POLICY",
                policy_id,
                "CREATE",
                ctx.username,
                new_data={
                    "code": dto.code,
                    "name": dto.name,
                    "entity_type": dto.entity_type,
                    "step_count": len(steps_payload),
                    "is_active": dto.is_active,
                },
                now=now,
            )
        else:
            policy_id = int(dto.id)
            existing = approval_repo.get_policy_by_id(conn, policy_id, include_steps=True)
            if existing is None:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_NOT_FOUND,
                    f"Không tìm thấy quy trình phê duyệt id={policy_id}.",
                )
            if existing["is_active"]:
                raise ServiceError(
                    ErrorCode.APPROVAL_INVALID_STATE,
                    f"Quy trình '{existing['code']}' đang bật nên đã khóa chỉnh sửa. Vui lòng bấm Tạm ngưng trước khi sửa.",
                )
            if existing_by_code is not None and int(existing_by_code["id"]) != policy_id:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_DUPLICATE,
                    f"Mã quy trình '{dto.code}' đã được dùng bởi quy trình khác.",
                )

            old_sig = _policy_structural_signature(existing, existing.get("steps") or [])
            new_candidate = {
                "entity_type": dto.entity_type,
                "scope_filter": dto.scope_filter.model_dump(),
                "trigger_mode": dto.trigger_mode,
                "condition_rules": dto.condition_rules.model_dump() if dto.condition_rules is not None else None,
                "priority": int(dto.priority),
                "maker_checker_mode": dto.maker_checker_mode,
                "require_comment_on_override": dto.require_comment_on_override,
                "post_action": dto.post_action.model_dump(),
            }
            new_sig = _policy_structural_signature(new_candidate, steps_payload)
            has_instances = approval_repo.count_policy_instances(conn, policy_id) > 0
            bump_ver = has_instances and (old_sig != new_sig)

            updated = approval_repo.update_policy(
                conn,
                policy_id,
                {
                    "CODE": dto.code,
                    "NAME": dto.name,
                    "DESCRIPTION": (dto.description or "").strip() or None,
                    "ENTITY_TYPE": dto.entity_type,
                    "SCOPE_FILTER_JSON": dto.scope_filter.model_dump(),
                    "TRIGGER_MODE": dto.trigger_mode,
                    "CONDITION_RULES_JSON": (
                        dto.condition_rules.model_dump() if dto.condition_rules is not None else None
                    ),
                    "PRIORITY": int(dto.priority),
                    "MAKER_CHECKER_MODE": dto.maker_checker_mode,
                    "REQUIRE_COMMENT_ON_OVERRIDE": "Y" if dto.require_comment_on_override else "N",
                    "POST_ACTION_JSON": dto.post_action.model_dump(),
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
                expected_row_version=dto.row_version,
                bump_policy_version=bump_ver,
            )
            if updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Quy trình đã được người khác cập nhật, vui lòng tải lại trước khi lưu.",
                )
            approval_repo.replace_policy_steps(conn, policy_id, steps_payload, now=now)
            write_audit_log(
                conn,
                "RECON_APPROVAL_POLICY",
                policy_id,
                "UPDATE",
                ctx.username,
                old_data={"policy_version": existing["policy_version"], "step_count": len(existing.get("steps") or [])},
                new_data={
                    "policy_version": existing["policy_version"] + (1 if bump_ver else 0),
                    "bumped_version": bump_ver,
                    "step_count": len(steps_payload),
                    "is_active": dto.is_active,
                },
                now=now,
            )

        saved = approval_repo.get_policy_by_id(conn, policy_id, include_steps=True)
        assert saved is not None
        doc_types = ocr_repo.list_doc_types(conn)

    scope_codes = (saved.get("scope_filter") or {}).get("doc_type_codes") or None
    field_labels = _field_labels_for_entity(
        str(saved.get("entity_type") or "OCR_DOC"),
        doc_types=doc_types,
        doc_type_codes=scope_codes,
    )
    saved["lint_issues"] = lint_issues
    saved["condition_summary"] = describe_condition_group(saved.get("condition_rules"), field_labels)
    for st in saved.get("steps") or []:
        st["skip_summary"] = (
            describe_condition_group(st.get("skip_condition"), field_labels) if st.get("skip_condition") else ""
        )
    saved["can_edit"] = True
    return saved


@service
@requires_menu("approval_workflows")
def toggle_policy_active(
    ctx: Ctx,
    policy_id: int,
    *,
    is_active: bool,
    row_version: int | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, "bật hoặc tạm ngưng quy trình phê duyệt", engine=eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=True)
        if existing is None:
            raise ServiceError(ErrorCode.APPROVAL_POLICY_NOT_FOUND, f"Không tìm thấy quy trình id={policy_id}.")
        if is_active:
            roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
            lint_issues = lint_policy_definition(
                existing,
                existing.get("steps") or [],
                {r["code"] for r in roles},
                {u["username"] for u in users},
                role_members_map=role_members_map,
            )
            lint_errors = [x for x in lint_issues if x.get("level") == "error"]
            if lint_errors:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_INVALID,
                    f"Không thể bật quy trình vì còn lỗi cấu hình: {lint_errors[0]['message']}",
                    details={"lint_issues": lint_issues},
                )
        updated = approval_repo.update_policy(
            conn,
            int(policy_id),
            {
                "IS_ACTIVE": "Y" if is_active else "N",
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
            },
            expected_row_version=row_version,
        )
        if updated == 0:
            raise ServiceError(ErrorCode.STALE_DATA, "Quy trình đã thay đổi, vui lòng tải lại.")
        write_audit_log(
            conn,
            "RECON_APPROVAL_POLICY",
            int(policy_id),
            "ENABLE" if is_active else "DISABLE",
            ctx.username,
            old_data={"is_active": existing["is_active"]},
            new_data={"is_active": is_active},
            now=now,
        )
        refreshed = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=True)
        assert refreshed is not None
        return refreshed


@service
@requires_menu("approval_workflows")
def clone_policy(
    ctx: Ctx,
    policy_id: int,
    *,
    new_code: str | None = None,
    new_name: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, "nhân bản quy trình phê duyệt", engine=eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        src = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=True)
        if src is None:
            raise ServiceError(ErrorCode.APPROVAL_POLICY_NOT_FOUND, f"Không tìm thấy quy trình id={policy_id}.")

        if new_code and new_code.strip():
            candidate_code = new_code.strip().upper()[:60]
            if approval_repo.get_policy_by_code(conn, candidate_code) is not None:
                raise ServiceError(ErrorCode.APPROVAL_POLICY_DUPLICATE, f"Mã quy trình '{candidate_code}' đã tồn tại.")
        else:
            base = src["code"][:50]
            candidate_code = f"{base}_COPY"
            suffix = 2
            while approval_repo.get_policy_by_code(conn, candidate_code) is not None:
                candidate_code = f"{base}_COPY{suffix}"
                suffix += 1

        cloned_name = (new_name or f"{src['name']} (Bản sao)").strip()[:200]
        new_pid = approval_repo.create_policy(
            conn,
            {
                "CODE": candidate_code,
                "NAME": cloned_name,
                "DESCRIPTION": src.get("description") or None,
                "ENTITY_TYPE": src["entity_type"],
                "SCOPE_FILTER_JSON": src.get("scope_filter") or {},
                "TRIGGER_MODE": src["trigger_mode"],
                "CONDITION_RULES_JSON": src.get("condition_rules"),
                "PRIORITY": int(src["priority"]) + 1,
                "MAKER_CHECKER_MODE": src["maker_checker_mode"],
                "REQUIRE_COMMENT_ON_OVERRIDE": "Y" if src.get("require_comment_on_override") else "N",
                "POST_ACTION_JSON": src.get("post_action") or {},
                "POLICY_VERSION": 1,
                "IS_ACTIVE": "N",
                "CREATED_BY": ctx.username,
                "CREATED_AT": now,
                "UPDATED_BY": ctx.username,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        approval_repo.replace_policy_steps(conn, new_pid, src.get("steps") or [], now=now)
        write_audit_log(
            conn,
            "RECON_APPROVAL_POLICY",
            new_pid,
            "CLONE",
            ctx.username,
            new_data={"source_policy_id": int(policy_id), "code": candidate_code},
            now=now,
        )
        cloned = approval_repo.get_policy_by_id(conn, new_pid, include_steps=True)
        assert cloned is not None
        return cloned


@service
@requires_menu("approval_workflows")
def delete_policy(
    ctx: Ctx,
    policy_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, "xóa quy trình phê duyệt", engine=eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=False)
        if existing is None:
            raise ServiceError(ErrorCode.APPROVAL_POLICY_NOT_FOUND, f"Không tìm thấy quy trình id={policy_id}.")
        if existing["is_active"]:
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                f"Quy trình '{existing['code']}' đang bật, không thể xóa. Vui lòng bấm Tạm ngưng trước khi xóa.",
            )
        inst_count = approval_repo.count_policy_instances(conn, int(policy_id))
        if inst_count > 0:
            raise ServiceError(
                ErrorCode.APPROVAL_POLICY_IN_USE,
                f"Quy trình '{existing['code']}' đã có {inst_count} phiên phê duyệt lịch sử, không thể xóa. Hãy tạm ngưng (Tắt) thay vì xóa.",
            )
        approval_repo.delete_policy(conn, int(policy_id))
        write_audit_log(
            conn,
            "RECON_APPROVAL_POLICY",
            int(policy_id),
            "DELETE",
            ctx.username,
            old_data={"code": existing["code"], "name": existing["name"]},
            now=now,
        )
    return {"deleted_id": int(policy_id), "code": existing["code"]}


@service
@requires_menu("approval_workflows")
def dry_run_policy(
    ctx: Ctx,
    policy_id: int | None,
    dto: ApprovalDryRunRequestDTO,
    *,
    draft_policy: dict[str, Any] | None = None,
    draft_steps: list[dict[str, Any]] | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Mô phỏng thử quy trình (Dry-run) theo hồ sơ thật hoặc dữ liệu giả lập (có tính SLA & ủy quyền)."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.connect() as conn:
        if draft_policy is not None:
            policy = dict(draft_policy)
            steps = list(draft_steps if draft_steps is not None else (draft_policy.get("steps") or []))
        elif policy_id is not None:
            loaded = approval_repo.get_policy_by_id(conn, int(policy_id), include_steps=True)
            if loaded is None:
                raise ServiceError(ErrorCode.APPROVAL_POLICY_NOT_FOUND, f"Không tìm thấy quy trình id={policy_id}.")
            policy = loaded
            steps = list(loaded.get("steps") or [])
        else:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Cần chỉ định quy trình hoặc bản nháp để mô phỏng.")

        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        doc_types = ocr_repo.list_doc_types(conn)
        active_users = {u["username"] for u in users}
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        biz_cfg = _load_business_hours_config(conn)

        eff_entity = str(policy.get("entity_type") or "OCR_DOC").strip().upper()
        doc_summary = ""
        if eff_entity == "ISSUE":
            if dto.doc_id is not None:
                adapter = get_approval_entity_adapter("ISSUE")
                bundle = adapter.load_bundle(conn, int(dto.doc_id))
                eval_ctx = bundle.eval_ctx
                field_labels = bundle.field_labels
                doc_summary = bundle.display_title
                submitter = (dto.submitter_username or str(bundle.raw.get("UPDATED_BY") or ctx.username)).strip()
            else:
                payload = dict(dto.sample_payload or {})
                eval_ctx = build_issue_eval_context(payload)
                field_labels = _field_labels_for_entity("ISSUE")
                doc_summary = "Dữ liệu giả lập · Xử lý chênh lệch"
                submitter = (dto.submitter_username or ctx.username).strip()
        else:
            if dto.doc_id is not None:
                adapter = get_approval_entity_adapter("OCR_DOC")
                bundle = adapter.load_bundle(conn, int(dto.doc_id))
                eval_ctx = bundle.eval_ctx
                field_labels = bundle.field_labels
                doc_summary = (
                    f"Chứng từ #{bundle.entity_id} · {bundle.extra['doc_type_code']} · {bundle.extra['file_name']}"
                )
                submitter = (dto.submitter_username or str(bundle.raw.get("created_by") or ctx.username)).strip()
            else:
                payload = dict(dto.sample_payload or {})
                eff_doc_type = (
                    dto.doc_type_code
                    or str(payload.get("doc_type_code") or "")
                    or ((policy.get("scope_filter") or {}).get("doc_type_codes") or ["INVOICE"])[0]
                ).strip().upper()
                doc_type = next((dt for dt in doc_types if dt["code"] == eff_doc_type), None)
                sys_keys = {
                    "doc_type_code",
                    "source_channel",
                    "confidence_score",
                    "has_validation_error",
                    "has_validation_warning",
                    "line_count",
                }
                header_part = {k: v for k, v in payload.items() if k not in sys_keys}
                has_err = bool(payload.get("has_validation_error", False))
                has_warn = bool(payload.get("has_validation_warning", False))
                fake_doc = {
                    "doc_type_code": eff_doc_type,
                    "source_channel": str(payload.get("source_channel") or "WEB_UI").upper(),
                    "confidence_score": payload.get("confidence_score", "0.95"),
                    "header": header_part,
                    "validation": {
                        "errors": ["Lỗi mô phỏng"] if has_err else [],
                        "warnings": ["Cảnh báo mô phỏng"] if has_warn else [],
                    },
                }
                line_count = int(payload.get("line_count") or 1)
                eval_ctx = build_ocr_eval_context(fake_doc, doc_type, line_count)
                field_labels = _field_labels_for_doc_types(doc_types, doc_type_codes=[eff_doc_type])
                doc_summary = f"Dữ liệu giả lập · {eff_doc_type}"
                submitter = (dto.submitter_username or ctx.username).strip()

    sim = simulate_policy_flow(
        policy,
        steps,
        eval_ctx,
        submitter_username=submitter,
        role_members_map=role_members_map,
        active_users=active_users,
        field_labels=field_labels,
        active_delegations=active_delegations,
        now_utc=now,
        business_cfg=biz_cfg,
    )
    sim["doc_summary"] = doc_summary
    sim["submitter_username"] = submitter
    sim["eval_context"] = {
        k: (str(v) if not isinstance(v, (bool, int, float, type(None))) else v)
        for k, v in eval_ctx.items()
    }
    return sim


# ---------------------------------------------------------------------------
# 2. Vòng đời Phê duyệt Đa phân hệ (Runtime Engine)
# ---------------------------------------------------------------------------


def maybe_auto_submit_clean_ocr_in_tx(
    conn: Connection,
    doc_id: int,
    *,
    actor: str,
) -> tuple[int | None, list[dict[str, Any]], int | None]:
    """Tự động khởi tạo phiên trình duyệt nếu chứng từ đạt AUTO_OK sạch lỗi và khớp quy trình AUTO_ON_CLEAN_OCR."""
    doc = ocr_repo.get_doc_by_id(conn, doc_id)
    if doc is None or doc["review_status"] != "AUTO_OK":
        return None, [], None
    if doc.get("approval_state") in ("IN_PROGRESS", "APPROVED", "REJECTED"):
        return None, [], None
    validation = doc.get("validation") or {}
    if validation.get("errors"):
        return None, [], None

    adapter = get_approval_entity_adapter("OCR_DOC")
    bundle = adapter.load_bundle(conn, doc_id, preloaded={"doc": doc})
    active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type="OCR_DOC")
    matched = match_active_policy(active_policies, "OCR_DOC", bundle.eval_ctx)
    if matched is None or matched.get("trigger_mode") != "AUTO_ON_CLEAN_OCR":
        return None, [], None

    submitter = actor if actor and not actor.startswith("worker:") else (doc.get("created_by") or "system")
    now = utc_now_naive()
    biz_cfg = _load_business_hours_config(conn)
    policy_snap = _policy_snapshot_payload(matched)
    inst_id = approval_repo.create_instance(
        conn,
        {
            "ENTITY_TYPE": "OCR_DOC",
            "ENTITY_ID": int(doc_id),
            "POLICY_ID": int(matched["id"]),
            "POLICY_CODE": str(matched["code"]),
            "POLICY_VERSION": int(matched["policy_version"]),
            "POLICY_SNAPSHOT_JSON": policy_snap,
            "ROUND_NO": 1,
            "CURRENT_STEP_NO": None,
            "STATUS": "IN_PROGRESS",
            "SNAPSHOT_SHA256": bundle.snapshot_sha256,
            "SUBMITTED_BY": submitter[:60],
            "SUBMITTED_AT": now,
            "COMPLETED_BY": None,
            "COMPLETED_AT": None,
            "FINAL_NOTE": "Tự động trình phê duyệt sau khi OCR sạch lỗi",
            "ROW_VERSION": 1,
        },
    )
    tasks, first_step_no, first_step_def = _build_tasks_for_steps(
        instance_id=inst_id,
        round_no=1,
        steps=policy_snap["steps"],
        eval_ctx=bundle.eval_ctx,
        field_labels=bundle.field_labels,
        now=now,
        business_cfg=biz_cfg,
    )
    approval_repo.create_step_tasks(conn, tasks)

    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    if first_step_no is None:
        _, auto_push_ds_id = _finalize_instance_approval_in_tx(
            conn,
            adapter=adapter,
            bundle=bundle,
            instance_id=inst_id,
            post_action=policy_snap["post_action"],
            actor="system",
            final_note="Tự động hoàn tất do tất cả các cấp duyệt đều thỏa điều kiện bỏ qua.",
            now=now,
            expected_instance_row_version=1,
            use_doc_optimistic_lock=True,
        )
    else:
        approval_repo.update_instance(
            conn,
            inst_id,
            {"CURRENT_STEP_NO": first_step_no},
            expected_row_version=1,
        )
        ocr_repo.update_doc_extraction(
            conn,
            doc_id,
            {
                "APPROVAL_INSTANCE_ID": inst_id,
                "APPROVAL_STATE": "IN_PROGRESS",
                "UPDATED_BY": submitter[:60],
                "UPDATED_AT": now,
            },
        )
        write_audit_log(
            conn,
            "RECON_APPROVAL_INSTANCE",
            inst_id,
            "AUTO_SUBMIT",
            submitter[:60],
            new_data={"entity_id": doc_id, "policy_code": matched["code"], "round_no": 1, "step_no": first_step_no},
            now=now,
        )
        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        if first_step_def is not None:
            details = resolve_step_approver_details(
                first_step_def,
                role_members_map,
                {u["username"] for u in users},
                maker_checker_mode=str(policy_snap["maker_checker_mode"]),
                submitter_username=submitter,
                active_delegations=active_delegations,
                now_utc=now,
                entity_type="OCR_DOC",
                policy_id=int(matched["id"]),
            )
            pending_notifs.append(
                {
                    "instance_id": inst_id,
                    "round_no": 1,
                    "step_no": first_step_no,
                    "recipients": details["eligible_approvers"],
                    "channels": list(first_step_def.get("notify_channels") or ["IN_APP"]),
                    "event_type": "APPROVAL_REQUESTED",
                    "title": f"Chứng từ #{doc_id} chờ duyệt Cấp {first_step_no}",
                    "message": (
                        f"{doc['file_name']} ({doc['doc_type_code']}) đã tự động trình theo quy trình {matched['name']}."
                    ),
                    "link": adapter.get_link(doc_id),
                    "related_type": "OCR_DOC",
                    "related_id": doc_id,
                }
            )
    return inst_id, pending_notifs, auto_push_ds_id


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def submit_for_approval(
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    note: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Trình phê duyệt (hoặc trình lại vòng mới sau khi bị SENT_BACK) cho mọi phân hệ đã đăng ký adapter."""
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    adapter = get_approval_entity_adapter(eff_entity)

    eng = engine if engine is not None else get_recon_engine()
    _require_adapter_menu(ctx, adapter, engine=eng)
    if not has_role(ctx, Role.OPERATOR, Role.TEMPLATE_OWNER, Role.ADMIN, engine=eng):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Người dùng chỉ xem (VIEWER) không có quyền trình phê duyệt.",
        )

    now = utc_now_naive()
    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    eid = int(entity_id)

    with eng.begin() as conn:
        bundle = adapter.load_bundle(conn, eid)
        if eff_entity == "ISSUE":
            first_run_id = bundle.raw.get("FIRST_RUN_ID")
            if first_run_id is not None:
                check_owned(conn, recon_run, "ID", int(first_run_id), ctx, engine=eng)
        adapter.validate_can_submit(bundle)
        biz_cfg = _load_business_hours_config(conn)

        existing_inst = (
            approval_repo.get_instance_by_id(conn, int(bundle.approval_instance_id))
            if bundle.approval_instance_id
            else None
        )

        if existing_inst is not None and existing_inst["status"] == "SENT_BACK":
            inst_id = int(existing_inst["id"])
            round_no = int(existing_inst["round_no"]) + 1
            policy_snap = existing_inst["policy_snapshot"]
            resubmit_updated = approval_repo.update_instance(
                conn,
                inst_id,
                {
                    "ROUND_NO": round_no,
                    "STATUS": "IN_PROGRESS",
                    "CURRENT_STEP_NO": None,
                    "SNAPSHOT_SHA256": bundle.snapshot_sha256,
                    "SUBMITTED_BY": ctx.username,
                    "SUBMITTED_AT": now,
                    "FINAL_NOTE": (note or "").strip() or None,
                },
                expected_row_version=int(existing_inst["row_version"]),
            )
            if resubmit_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Phiên phê duyệt đã được thao tác đồng thời, vui lòng tải lại.",
                )
            inst_row_version = int(existing_inst["row_version"]) + 1
            policy_id_for_del = int(existing_inst["policy_id"])
            audit_action = "RESUBMIT"
        else:
            active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type=eff_entity)
            matched = match_active_policy(active_policies, eff_entity, bundle.eval_ctx)
            if matched is None:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_NOT_FOUND,
                    "Không có quy trình phê duyệt đang bật nào khớp với hồ sơ này. Bạn có thể xử lý trực tiếp.",
                )
            policy_snap = _policy_snapshot_payload(matched)
            round_no = 1
            policy_id_for_del = int(matched["id"])
            inst_id = approval_repo.create_instance(
                conn,
                {
                    "ENTITY_TYPE": eff_entity,
                    "ENTITY_ID": eid,
                    "POLICY_ID": policy_id_for_del,
                    "POLICY_CODE": str(matched["code"]),
                    "POLICY_VERSION": int(matched["policy_version"]),
                    "POLICY_SNAPSHOT_JSON": policy_snap,
                    "ROUND_NO": round_no,
                    "CURRENT_STEP_NO": None,
                    "STATUS": "IN_PROGRESS",
                    "SNAPSHOT_SHA256": bundle.snapshot_sha256,
                    "SUBMITTED_BY": ctx.username,
                    "SUBMITTED_AT": now,
                    "COMPLETED_BY": None,
                    "COMPLETED_AT": None,
                    "FINAL_NOTE": (note or "").strip() or None,
                    "ROW_VERSION": 1,
                },
            )
            inst_row_version = 1
            audit_action = "SUBMIT"

        tasks, first_step_no, first_step_def = _build_tasks_for_steps(
            instance_id=inst_id,
            round_no=round_no,
            steps=policy_snap["steps"],
            eval_ctx=bundle.eval_ctx,
            field_labels=bundle.field_labels,
            now=now,
            business_cfg=biz_cfg,
        )
        approval_repo.create_step_tasks(conn, tasks)

        webhook_enqueued = 0
        if first_step_no is None:
            webhook_enqueued, auto_push_ds_id = _finalize_instance_approval_in_tx(
                conn,
                adapter=adapter,
                bundle=bundle,
                instance_id=inst_id,
                post_action=policy_snap["post_action"],
                actor=ctx.username,
                final_note="Hoàn tất tự động vì toàn bộ cấp duyệt thỏa điều kiện bỏ qua.",
                now=now,
                expected_instance_row_version=inst_row_version,
                use_doc_optimistic_lock=True,
            )
        else:
            step_inst_updated = approval_repo.update_instance(
                conn,
                inst_id,
                {"CURRENT_STEP_NO": first_step_no},
                expected_row_version=inst_row_version,
            )
            if step_inst_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Trạng thái phiên phê duyệt đã thay đổi đồng thời, vui lòng tải lại.",
                )
            adapter.on_submitted(conn, bundle, inst_id, ctx.username, now)
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                inst_id,
                audit_action,
                ctx.username,
                new_data={
                    "entity_type": eff_entity,
                    "entity_id": eid,
                    "policy_code": policy_snap["code"],
                    "policy_version": policy_snap["policy_version"],
                    "round_no": round_no,
                    "current_step_no": first_step_no,
                },
                now=now,
            )
            _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
            active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
            if first_step_def is not None:
                details = resolve_step_approver_details(
                    first_step_def,
                    role_members_map,
                    {u["username"] for u in users},
                    maker_checker_mode=str(policy_snap["maker_checker_mode"]),
                    submitter_username=ctx.username,
                    active_delegations=active_delegations,
                    now_utc=now,
                    entity_type=eff_entity,
                    policy_id=policy_id_for_del,
                )
                pending_notifs.append(
                    {
                        "instance_id": inst_id,
                        "round_no": round_no,
                        "step_no": first_step_no,
                        "recipients": details["eligible_approvers"],
                        "channels": list(first_step_def.get("notify_channels") or ["IN_APP"]),
                        "event_type": "APPROVAL_REQUESTED",
                        "title": f"{adapter.format_short_ref(eid)} chờ duyệt Cấp {first_step_no} (Vòng {round_no})",
                        "message": (
                            f"{ctx.username} đã trình {bundle.display_title} cần phê duyệt ở cấp {first_step_def['step_name']}."
                        ),
                        "link": bundle.link_url,
                        "related_type": eff_entity,
                        "related_id": eid,
                    }
                )

        inst_out = approval_repo.get_instance_by_id(conn, inst_id)
        all_tasks = approval_repo.list_step_tasks(conn, inst_id)

    _dispatch_multi_channel_notifications(eng, pending_notifs)
    auto_pushed_dataset_id, auto_push_error = adapter.post_commit_after_approved(ctx, eid, auto_push_ds_id, eng)

    assert inst_out is not None
    return {
        "instance": inst_out,
        "tasks": all_tasks,
        "webhook_enqueued_count": webhook_enqueued,
        "auto_pushed_dataset_id": auto_pushed_dataset_id,
        "auto_push_error": auto_push_error,
    }


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def recall_submission(
    ctx: Ctx,
    instance_id: int,
    *,
    note: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Thu hồi phiên trình duyệt khi chưa có cấp nào duyệt trong vòng hiện tại."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        if inst is None:
            raise ServiceError(ErrorCode.APPROVAL_INSTANCE_NOT_FOUND, f"Không tìm thấy phiên phê duyệt id={instance_id}.")
        if inst["status"] != "IN_PROGRESS":
            raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Chỉ có thể thu hồi phiên đang chờ phê duyệt.")
        if inst["submitted_by"] != ctx.username and not has_role(ctx, "ADMIN", engine=eng):
            raise ServiceError(ErrorCode.FORBIDDEN, "Chỉ người trình hoặc ADMIN mới được thu hồi phiên phê duyệt.")

        round_tasks = approval_repo.list_step_tasks(conn, int(instance_id), round_no=inst["round_no"])
        already_acted = any(
            t["status"] in ("APPROVED", "SENT_BACK", "REJECTED")
            or (t["status"] == "PENDING" and bool(t.get("approvals")))
            for t in round_tasks
        )
        if already_acted:
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Không thể thu hồi vì đã có cấp duyệt xử lý trong vòng hiện tại.",
            )

        inst_updated = approval_repo.update_instance(
            conn,
            int(instance_id),
            {
                "STATUS": "CANCELLED",
                "CURRENT_STEP_NO": None,
                "COMPLETED_BY": ctx.username,
                "COMPLETED_AT": now,
                "FINAL_NOTE": (note or "Người trình thu hồi").strip()[:1000],
            },
            expected_row_version=int(inst["row_version"]),
        )
        if inst_updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Trạng thái phiên phê duyệt đã thay đổi đồng thời, vui lòng tải lại.",
            )
        for t in round_tasks:
            if t["status"] in ("PENDING", "WAITING"):
                approval_repo.update_step_task(
                    conn,
                    t["id"],
                    {
                        "STATUS": "CANCELLED",
                        "ACTED_BY": ctx.username,
                        "ACTED_AT": now,
                        "COMMENT_TEXT": (note or "Người trình thu hồi").strip()[:1000],
                    },
                )
        adapter = get_approval_entity_adapter(inst["entity_type"])
        adapter.on_recalled(conn, int(inst["entity_id"]), ctx.username, now)
        write_audit_log(
            conn,
            "RECON_APPROVAL_INSTANCE",
            int(instance_id),
            "RECALL",
            ctx.username,
            new_data={
                "entity_type": inst["entity_type"],
                "entity_id": inst["entity_id"],
                "round_no": inst["round_no"],
                "note": note or "",
            },
            now=now,
        )
        updated_inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        assert updated_inst is not None
        return {"instance": updated_inst}


def _execute_step_action_in_tx(
    conn: Connection,
    *,
    ctx: Ctx,
    inst: dict[str, Any],
    all_tasks: list[dict[str, Any]],
    dto: ApprovalActionDTO,
    active_users: set[str],
    user_id_by_username: dict[str, int],
    role_members_map: dict[str, list[str]],
    active_delegations: list[dict[str, Any]],
    biz_cfg: BusinessHoursConfig,
    now: datetime,
    pending_notifs: list[dict[str, Any]],
    preloaded_bundle: EntityApprovalBundle | None = None,
) -> tuple[int, int | None, ApprovalEntityAdapter]:
    """Lõi thực thi APPROVE | SEND_BACK | REJECT trong 1 transaction (dùng chung cho single & bulk)."""
    instance_id = int(inst["id"])
    if inst["status"] != "IN_PROGRESS" or inst["current_step_no"] is None:
        raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Phiên phê duyệt không còn ở trạng thái chờ xử lý.")
    if dto.row_version is not None and int(dto.row_version) != int(inst["row_version"]):
        raise ServiceError(ErrorCode.STALE_DATA, "Trạng thái phê duyệt đã thay đổi, vui lòng tải lại.")

    eff_entity = str(inst["entity_type"]).strip().upper()
    eid = int(inst["entity_id"])
    adapter = get_approval_entity_adapter(eff_entity)
    bundle = preloaded_bundle if preloaded_bundle is not None else adapter.load_bundle(conn, eid)

    # Kiểm tra toàn vẹn dữ liệu SHA-256 (chỉ chặn APPROVE để SEND_BACK/REJECT vẫn giải phóng được hồ sơ)
    if dto.action == "APPROVE":
        if bundle.snapshot_sha256 != inst["snapshot_sha256"]:
            raise ServiceError(
                ErrorCode.APPROVAL_SNAPSHOT_MISMATCH,
                "Dữ liệu hồ sơ không khớp với bản chụp lúc trình duyệt. Vui lòng trả về sửa và trình lại.",
            )

    round_no = int(inst["round_no"])
    curr_step_no = int(inst["current_step_no"])
    curr_task = _get_current_pending_task(all_tasks, round_no, curr_step_no)
    if curr_task is None:
        raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Không tìm thấy nhiệm vụ duyệt đang mở ở cấp hiện tại.")

    policy_snap = inst["policy_snapshot"]
    snap_steps = sorted(policy_snap.get("steps") or [], key=lambda x: int(x["step_no"]))
    step_def = next((s for s in snap_steps if int(s["step_no"]) == curr_step_no), None)
    if step_def is None:
        raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Cấu hình cấp duyệt không tồn tại trong bản chụp quy trình.")

    prior_approvers = _prior_approvers_in_round(all_tasks, round_no, before_step_no=curr_step_no)
    mc_mode = str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE")
    task_step_like = {
        "approver_type": curr_task["assigned_type"],
        "approver_refs": curr_task["assigned_refs"],
    }
    esc_refs = list(curr_task.get("escalated_to") or [])
    esc_type = step_def.get("escalate_to_type")

    # 1. Phân công gốc + leo thang + ủy quyền (chưa lọc Maker–Checker) -> phân biệt NOT_ASSIGNED vs MC violation
    assigned_details = resolve_step_approver_details(
        task_step_like,
        role_members_map,
        active_users,
        maker_checker_mode="NONE",
        active_delegations=active_delegations,
        now_utc=now,
        entity_type=eff_entity,
        policy_id=int(inst["policy_id"]),
        escalated_refs=esc_refs or None,
        escalated_type=esc_type,
    )
    if ctx.username not in assigned_details["eligible_approvers"]:
        raise ServiceError(
            ErrorCode.APPROVAL_NOT_ASSIGNED,
            f"Bạn không thuộc danh sách người được phân công duyệt Cấp {curr_step_no} ({curr_task['step_name']}).",
        )

    # 2. Áp dụng Maker–Checker (chặn cả người trình, người đã duyệt cấp trước, và ủy quyền từ người bị chặn)
    mc_details = resolve_step_approver_details(
        task_step_like,
        role_members_map,
        active_users,
        maker_checker_mode=mc_mode,
        submitter_username=inst["submitted_by"],
        prior_approvers=prior_approvers,
        active_delegations=active_delegations,
        now_utc=now,
        entity_type=eff_entity,
        policy_id=int(inst["policy_id"]),
        escalated_refs=esc_refs or None,
        escalated_type=esc_type,
    )
    eligible_approvers: list[str] = list(mc_details["eligible_approvers"])
    blocked_approvers: list[str] = list(mc_details["blocked_approvers"])
    if ctx.username in blocked_approvers or ctx.username not in eligible_approvers:
        raw_del_from = assigned_details["delegated_from_map"].get(ctx.username)
        if ctx.username == inst["submitted_by"]:
            msg = "Vi phạm kiểm soát Maker-Checker: người trình duyệt không được tự phê duyệt hồ sơ của mình."
        elif raw_del_from:
            msg = (
                f"Vi phạm kiểm soát Maker-Checker: người ủy quyền ({raw_del_from}) bị chặn tự duyệt "
                f"trên hồ sơ này nên không thể duyệt thay."
            )
        elif mc_mode == "STRICT_FOUR_EYES":
            msg = "Vi phạm kiểm soát 4 mắt (Strict Four-Eyes): bạn đã phê duyệt ở một cấp trước trong cùng vòng duyệt này."
        else:
            msg = "Bạn không đủ điều kiện kiểm soát Maker-Checker cho cấp duyệt này."
        raise ServiceError(ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION, msg)

    delegated_from_username: str | None = mc_details["delegated_from_map"].get(ctx.username)
    delegated_from_user_id: int | None = (
        user_id_by_username.get(delegated_from_username) if delegated_from_username else None
    )
    actor_audit_detail = (
        f"Duyệt bởi {ctx.username} (theo ủy quyền từ {delegated_from_username})"
        if delegated_from_username
        else f"Duyệt bởi {ctx.username}"
    )

    # Kiểm tra bắt buộc nhập lý do / ghi chú
    require_override_comment = bool(policy_snap.get("require_comment_on_override", True))
    if dto.action in ("SEND_BACK", "REJECT") and not dto.comment:
        raise ServiceError(
            ErrorCode.APPROVAL_COMMENT_REQUIRED,
            "Vui lòng nhập lý do khi trả về sửa hoặc từ chối hồ sơ.",
        )
    if dto.action == "APPROVE" and bundle.has_override_warn and require_override_comment and not dto.comment:
        raise ServiceError(
            ErrorCode.APPROVAL_COMMENT_REQUIRED,
            "Hồ sơ đang có cảnh báo hậu kiểm, bắt buộc nhập ghi chú xác nhận trước khi phê duyệt.",
        )

    inst_row_version = int(inst["row_version"])
    webhook_enqueued = 0
    auto_push_ds_id: int | None = None

    if dto.action == "APPROVE":
        existing_approvals = list(curr_task.get("approvals") or [])
        already_signed = {str(a.get("username")) for a in existing_approvals if isinstance(a, dict)}
        if ctx.username in already_signed:
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Bạn đã ký phê duyệt ở cấp này rồi, đang chờ người duyệt đồng thuận còn lại.",
            )
        sign_entry: dict[str, Any] = {
            "username": ctx.username,
            "acted_at": to_iso(now),
            "comment": dto.comment or "",
        }
        if delegated_from_username:
            sign_entry["delegated_from"] = delegated_from_username
        existing_approvals.append(sign_entry)

        signed_set = {str(a.get("username")) for a in existing_approvals if isinstance(a, dict)}
        covered_seats = set(signed_set)
        for a in existing_approvals:
            if isinstance(a, dict) and a.get("delegated_from"):
                covered_seats.add(str(a["delegated_from"]))

        approval_mode = str(curr_task["approval_mode"]).upper()
        if approval_mode == "ALL":
            base_required = [u for u in mc_details["base_approvers"] if u not in blocked_approvers]
            required_targets = base_required or eligible_approvers
            required_count = len(required_targets)
            step_completed = set(required_targets).issubset(covered_seats)
        elif approval_mode == "QUORUM":
            required_count = max(
                1,
                int(curr_task.get("quorum_required") or step_def.get("quorum_count") or 1),
            )
            step_completed = len(signed_set) >= required_count
        else:
            required_count = 1
            step_completed = True

        if not step_completed:
            inst_updated = approval_repo.update_instance(
                conn,
                instance_id,
                {},
                expected_row_version=inst_row_version,
            )
            if inst_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                )
            task_patch: dict[str, Any] = {
                "APPROVALS_JSON": existing_approvals,
                "COMMENT_TEXT": dto.comment or curr_task.get("comment_text") or None,
            }
            if delegated_from_user_id is not None:
                task_patch["DELEGATED_FROM_USER_ID"] = delegated_from_user_id
            approval_repo.update_step_task(conn, curr_task["id"], task_patch)
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                instance_id,
                "APPROVE_PARTIAL",
                ctx.username,
                new_data={
                    "step_no": curr_step_no,
                    "signed_count": len(signed_set),
                    "required_count": required_count,
                    "delegated_from": delegated_from_username,
                    "detail": actor_audit_detail,
                },
                now=now,
            )
        else:
            # Tìm cấp WAITING tiếp theo trong vòng hiện tại
            remaining_waiting = [
                t
                for t in all_tasks
                if int(t["round_no"]) == round_no
                and int(t["step_no"]) > curr_step_no
                and t["status"] == "WAITING"
            ]
            remaining_waiting.sort(key=lambda x: (int(x["step_no"]), int(x["id"])))
            next_waiting_by_step: dict[int, dict[str, Any]] = {}
            for wt in remaining_waiting:
                next_waiting_by_step[int(wt["step_no"])] = wt
            ordered_next = [next_waiting_by_step[k] for k in sorted(next_waiting_by_step.keys())]

            next_pending_task: dict[str, Any] | None = None
            next_step_def: dict[str, Any] | None = None
            for wt in ordered_next:
                next_pending_task = wt
                next_step_def = next((s for s in snap_steps if int(s["step_no"]) == int(wt["step_no"])), None)
                break

            task_approve_patch: dict[str, Any] = {
                "STATUS": "APPROVED",
                "APPROVALS_JSON": existing_approvals,
                "ACTED_BY": ctx.username,
                "ACTED_AT": now,
                "COMMENT_TEXT": dto.comment,
            }
            if delegated_from_user_id is not None:
                task_approve_patch["DELEGATED_FROM_USER_ID"] = delegated_from_user_id

            if next_pending_task is not None and next_step_def is not None:
                next_no = int(next_pending_task["step_no"])
                inst_updated = approval_repo.update_instance(
                    conn,
                    instance_id,
                    {"CURRENT_STEP_NO": next_no},
                    expected_row_version=inst_row_version,
                )
                if inst_updated == 0:
                    raise ServiceError(
                        ErrorCode.STALE_DATA,
                        "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                    )
                approval_repo.update_step_task(conn, curr_task["id"], task_approve_patch)
                next_due_at = compute_sla_due_at(
                    now,
                    next_step_def.get("sla_hours"),
                    str(next_step_def.get("sla_calendar_mode") or "WALL_CLOCK"),
                    business_cfg=biz_cfg,
                )
                approval_repo.update_step_task(
                    conn,
                    next_pending_task["id"],
                    {"STATUS": "PENDING", "DUE_AT": next_due_at, "CREATED_AT": now},
                )
                write_audit_log(
                    conn,
                    "RECON_APPROVAL_INSTANCE",
                    instance_id,
                    "APPROVE_STEP",
                    ctx.username,
                    new_data={
                        "step_no": curr_step_no,
                        "next_step_no": next_no,
                        "round_no": round_no,
                        "delegated_from": delegated_from_username,
                        "detail": actor_audit_detail,
                    },
                    now=now,
                )
                new_prior = set(prior_approvers) | signed_set
                next_details = resolve_step_approver_details(
                    next_step_def,
                    role_members_map,
                    active_users,
                    maker_checker_mode=mc_mode,
                    submitter_username=inst["submitted_by"],
                    prior_approvers=new_prior,
                    active_delegations=active_delegations,
                    now_utc=now,
                    entity_type=eff_entity,
                    policy_id=int(inst["policy_id"]),
                )
                pending_notifs.append(
                    {
                        "instance_id": instance_id,
                        "round_no": round_no,
                        "step_no": next_no,
                        "recipients": next_details["eligible_approvers"],
                        "channels": list(next_step_def.get("notify_channels") or ["IN_APP"]),
                        "event_type": "APPROVAL_REQUESTED",
                        "title": f"{adapter.format_short_ref(eid)} chờ duyệt Cấp {next_no}",
                        "message": (
                            f"{actor_audit_detail} tại Cấp {curr_step_no}. "
                            f"{bundle.display_title} chuyển tới Cấp {next_no} ({next_step_def['step_name']})."
                        ),
                        "link": bundle.link_url,
                        "related_type": eff_entity,
                        "related_id": eid,
                    }
                )
            else:
                webhook_enqueued, auto_push_ds_id = _finalize_instance_approval_in_tx(
                    conn,
                    adapter=adapter,
                    bundle=bundle,
                    instance_id=instance_id,
                    post_action=policy_snap.get("post_action") or {},
                    actor=ctx.username,
                    final_note=dto.comment,
                    now=now,
                    expected_instance_row_version=inst_row_version,
                )
                approval_repo.update_step_task(conn, curr_task["id"], task_approve_patch)
                write_audit_log(
                    conn,
                    "RECON_APPROVAL_INSTANCE",
                    instance_id,
                    "COMPLETE",
                    ctx.username,
                    new_data={
                        "step_no": curr_step_no,
                        "round_no": round_no,
                        "webhook_enqueued": webhook_enqueued,
                        "delegated_from": delegated_from_username,
                        "detail": actor_audit_detail,
                    },
                    now=now,
                )
                pending_notifs.append(
                    {
                        "instance_id": instance_id,
                        "round_no": round_no,
                        "step_no": curr_step_no,
                        "recipients": [inst["submitted_by"]],
                        "channels": list(step_def.get("notify_channels") or ["IN_APP"]),
                        "event_type": "APPROVAL_COMPLETED",
                        "title": f"{adapter.format_short_ref(eid)} đã được phê duyệt hoàn tất",
                        "message": f"{bundle.display_title} đã vượt qua cấp duyệt cuối cùng ({actor_audit_detail}).",
                        "link": bundle.link_url,
                        "related_type": eff_entity,
                        "related_id": eid,
                    }
                )

    elif dto.action == "SEND_BACK":
        send_back_target = str(step_def.get("send_back_target") or "SUBMITTER")
        prev_approved_step_no: int | None = None
        if send_back_target == "PREVIOUS_STEP":
            prev_approved = [
                int(t["step_no"])
                for t in all_tasks
                if int(t["round_no"]) == round_no
                and int(t["step_no"]) < curr_step_no
                and t["status"] == "APPROVED"
            ]
            if prev_approved:
                prev_approved_step_no = max(prev_approved)

        if prev_approved_step_no is not None:
            inst_updated = approval_repo.update_instance(
                conn,
                instance_id,
                {"CURRENT_STEP_NO": prev_approved_step_no, "FINAL_NOTE": dto.comment},
                expected_row_version=inst_row_version,
            )
            if inst_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                )
            sb_patch: dict[str, Any] = {
                "STATUS": "SENT_BACK",
                "ACTED_BY": ctx.username,
                "ACTED_AT": now,
                "COMMENT_TEXT": dto.comment,
            }
            if delegated_from_user_id is not None:
                sb_patch["DELEGATED_FROM_USER_ID"] = delegated_from_user_id
            approval_repo.update_step_task(conn, curr_task["id"], sb_patch)
            for wt in all_tasks:
                if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                    approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})

            steps_to_reopen = [s for s in snap_steps if int(s["step_no"]) >= prev_approved_step_no]
            reopen_tasks, _, reopen_first_def = _build_tasks_for_steps(
                instance_id=instance_id,
                round_no=round_no,
                steps=steps_to_reopen,
                eval_ctx=bundle.eval_ctx,
                field_labels=bundle.field_labels,
                now=now,
                business_cfg=biz_cfg,
            )
            prev_step_def = next(
                (s for s in snap_steps if int(s["step_no"]) == prev_approved_step_no),
                reopen_first_def,
            )
            for rt in reopen_tasks:
                if int(rt["STEP_NO"]) == prev_approved_step_no:
                    rt["STATUS"] = "PENDING"
                    rt["SKIP_REASON"] = None
                    if prev_step_def is not None and rt.get("DUE_AT") is None:
                        rt["DUE_AT"] = compute_sla_due_at(
                            now,
                            prev_step_def.get("sla_hours"),
                            str(prev_step_def.get("sla_calendar_mode") or "WALL_CLOCK"),
                            business_cfg=biz_cfg,
                        )
            approval_repo.create_step_tasks(conn, reopen_tasks)
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                instance_id,
                "SEND_BACK_PREVIOUS_STEP",
                ctx.username,
                new_data={
                    "from_step_no": curr_step_no,
                    "to_step_no": prev_approved_step_no,
                    "round_no": round_no,
                    "comment": dto.comment,
                    "delegated_from": delegated_from_username,
                },
                now=now,
            )
            if prev_step_def is not None:
                prev_prior_approvers = _prior_approvers_in_round(
                    all_tasks, round_no, before_step_no=prev_approved_step_no
                )
                prev_details = resolve_step_approver_details(
                    prev_step_def,
                    role_members_map,
                    active_users,
                    maker_checker_mode=mc_mode,
                    submitter_username=inst["submitted_by"],
                    prior_approvers=prev_prior_approvers,
                    active_delegations=active_delegations,
                    now_utc=now,
                    entity_type=eff_entity,
                    policy_id=int(inst["policy_id"]),
                )
                pending_notifs.append(
                    {
                        "instance_id": instance_id,
                        "round_no": round_no,
                        "step_no": prev_approved_step_no,
                        "recipients": prev_details["eligible_approvers"],
                        "channels": list(prev_step_def.get("notify_channels") or ["IN_APP"]),
                        "event_type": "APPROVAL_SENT_BACK",
                        "title": f"{adapter.format_short_ref(eid)} được trả về Cấp {prev_approved_step_no}",
                        "message": f"{ctx.username} (Cấp {curr_step_no}) trả về kiểm tra lại: {dto.comment}",
                        "link": bundle.link_url,
                        "related_type": eff_entity,
                        "related_id": eid,
                    }
                )
        else:
            inst_updated = approval_repo.update_instance(
                conn,
                instance_id,
                {
                    "STATUS": "SENT_BACK",
                    "CURRENT_STEP_NO": None,
                    "FINAL_NOTE": dto.comment,
                },
                expected_row_version=inst_row_version,
            )
            if inst_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                )
            sb_patch = {
                "STATUS": "SENT_BACK",
                "ACTED_BY": ctx.username,
                "ACTED_AT": now,
                "COMMENT_TEXT": dto.comment,
            }
            if delegated_from_user_id is not None:
                sb_patch["DELEGATED_FROM_USER_ID"] = delegated_from_user_id
            approval_repo.update_step_task(conn, curr_task["id"], sb_patch)
            for wt in all_tasks:
                if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                    approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})
            adapter.on_sent_back_to_submitter(conn, bundle, instance_id, ctx.username, str(dto.comment or ""), now)
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                instance_id,
                "SEND_BACK_SUBMITTER",
                ctx.username,
                new_data={
                    "from_step_no": curr_step_no,
                    "round_no": round_no,
                    "comment": dto.comment,
                    "delegated_from": delegated_from_username,
                },
                now=now,
            )
            pending_notifs.append(
                {
                    "instance_id": instance_id,
                    "round_no": round_no,
                    "step_no": curr_step_no,
                    "recipients": [inst["submitted_by"]],
                    "channels": list(step_def.get("notify_channels") or ["IN_APP"]),
                    "event_type": "APPROVAL_SENT_BACK",
                    "title": f"{adapter.format_short_ref(eid)} bị trả về sửa",
                    "message": f"{ctx.username} (Cấp {curr_step_no}) yêu cầu bổ sung/sửa: {dto.comment}",
                    "link": bundle.link_url,
                    "related_type": eff_entity,
                    "related_id": eid,
                }
            )

    elif dto.action == "REJECT":
        inst_updated = approval_repo.update_instance(
            conn,
            instance_id,
            {
                "STATUS": "REJECTED",
                "CURRENT_STEP_NO": None,
                "COMPLETED_BY": ctx.username,
                "COMPLETED_AT": now,
                "FINAL_NOTE": dto.comment,
            },
            expected_row_version=inst_row_version,
        )
        if inst_updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
            )
        rej_patch: dict[str, Any] = {
            "STATUS": "REJECTED",
            "ACTED_BY": ctx.username,
            "ACTED_AT": now,
            "COMMENT_TEXT": dto.comment,
        }
        if delegated_from_user_id is not None:
            rej_patch["DELEGATED_FROM_USER_ID"] = delegated_from_user_id
        approval_repo.update_step_task(conn, curr_task["id"], rej_patch)
        for wt in all_tasks:
            if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})
        adapter.on_rejected(conn, bundle, instance_id, ctx.username, str(dto.comment or ""), now)
        write_audit_log(
            conn,
            "RECON_APPROVAL_INSTANCE",
            instance_id,
            "REJECT",
            ctx.username,
            new_data={
                "step_no": curr_step_no,
                "round_no": round_no,
                "comment": dto.comment,
                "delegated_from": delegated_from_username,
            },
            now=now,
        )
        pending_notifs.append(
            {
                "instance_id": instance_id,
                "round_no": round_no,
                "step_no": curr_step_no,
                "recipients": [inst["submitted_by"]],
                "channels": list(step_def.get("notify_channels") or ["IN_APP"]),
                "event_type": "APPROVAL_REJECTED",
                "title": f"{adapter.format_short_ref(eid)} bị từ chối phê duyệt",
                "message": f"{ctx.username} (Cấp {curr_step_no}) đã từ chối {bundle.display_title}: {dto.comment}",
                "link": bundle.link_url,
                "related_type": eff_entity,
                "related_id": eid,
            }
        )

    return webhook_enqueued, auto_push_ds_id, adapter


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def act_on_approval_step(
    ctx: Ctx,
    instance_id: int,
    dto: ApprovalActionDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Thực hiện quyết định ở cấp đang chờ: APPROVE | SEND_BACK | REJECT (hỗ trợ ủy quyền & leo thang)."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    webhook_enqueued = 0
    entity_id_for_post: int = 0
    used_adapter: ApprovalEntityAdapter | None = None

    with eng.begin() as conn:
        inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        if inst is None:
            raise ServiceError(ErrorCode.APPROVAL_INSTANCE_NOT_FOUND, f"Không tìm thấy phiên phê duyệt id={instance_id}.")
        entity_id_for_post = int(inst["entity_id"])
        all_tasks = approval_repo.list_step_tasks(conn, int(instance_id))
        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_users = {u["username"] for u in users}
        user_id_by_username = {u["username"]: int(u["id"]) for u in users}
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        biz_cfg = _load_business_hours_config(conn)

        webhook_enqueued, auto_push_ds_id, used_adapter = _execute_step_action_in_tx(
            conn,
            ctx=ctx,
            inst=inst,
            all_tasks=all_tasks,
            dto=dto,
            active_users=active_users,
            user_id_by_username=user_id_by_username,
            role_members_map=role_members_map,
            active_delegations=active_delegations,
            biz_cfg=biz_cfg,
            now=now,
            pending_notifs=pending_notifs,
        )

        updated_inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        updated_tasks = approval_repo.list_step_tasks(conn, int(instance_id))

    _dispatch_multi_channel_notifications(eng, pending_notifs)
    auto_pushed_dataset_id: int | None = None
    auto_push_error: str | None = None
    if used_adapter is not None and auto_push_ds_id is not None:
        auto_pushed_dataset_id, auto_push_error = used_adapter.post_commit_after_approved(
            ctx, entity_id_for_post, auto_push_ds_id, eng
        )

    assert updated_inst is not None
    return {
        "instance": updated_inst,
        "tasks": updated_tasks,
        "webhook_enqueued_count": webhook_enqueued,
        "auto_pushed_dataset_id": auto_pushed_dataset_id,
        "auto_push_error": auto_push_error,
    }


def can_user_access_approval_instance_in_conn(conn: Connection, ctx: Ctx, instance_id: int) -> bool:
    """Kiểm tra ``ctx`` có quyền truy cập phiên phê duyệt ``instance_id`` (ADMIN hoặc có liên kết)."""
    if is_admin(ctx, engine=conn.engine):
        return approval_repo.get_instance_by_id(conn, int(instance_id)) is not None
    return approval_repo.is_actor_linked_to_instance(conn, int(instance_id), ctx.username, ctx.roles)


def list_accessible_instance_ids_for_user_in_conn(
    conn: Connection,
    ctx: Ctx,
    *,
    entity_type: str | None = None,
) -> list[int]:
    """Liệt kê danh sách ``instance_id`` mà ``ctx`` được phép truy cập."""
    if is_admin(ctx, engine=conn.engine):
        return approval_repo.list_all_instance_ids(conn, entity_type=entity_type)
    return approval_repo.list_instance_ids_for_actor(conn, ctx.username, ctx.roles, entity_type=entity_type)


def build_entity_approval_timeline_in_conn(
    conn: Connection,
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    preloaded_doc: dict[str, Any] | None = None,
    preloaded_lines: list[dict[str, Any]] | None = None,
    preloaded_doc_type: dict[str, Any] | None = None,
    preloaded_issue: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dựng đầy đủ timeline, SLA, ủy quyền, bước hiện tại và cờ quyền thao tác trên 1 connection sẵn có."""
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    adapter = get_approval_entity_adapter(eff_entity)
    now = utc_now_naive()

    preloaded: dict[str, Any] = {}
    if preloaded_doc is not None:
        preloaded["doc"] = preloaded_doc
    if preloaded_lines is not None:
        preloaded["lines"] = preloaded_lines
    if preloaded_doc_type is not None:
        preloaded["doc_type"] = preloaded_doc_type
    if preloaded_issue is not None:
        preloaded["issue"] = preloaded_issue

    bundle = adapter.load_bundle(conn, int(entity_id), preloaded=preloaded or None)

    inst = (
        approval_repo.get_instance_by_id(conn, int(bundle.approval_instance_id))
        if bundle.approval_instance_id
        else approval_repo.get_latest_instance_for_entity(conn, eff_entity, int(entity_id))
    )
    all_tasks = approval_repo.list_step_tasks(conn, int(inst["id"])) if inst is not None else []
    notification_logs = approval_repo.list_notif_logs_by_instance(conn, int(inst["id"])) if inst is not None else []
    curr_round_tasks = _latest_round_tasks_by_step(all_tasks, int(inst["round_no"])) if inst is not None else []

    _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
    active_users = {u["username"] for u in users}
    user_id_to_username = {int(u["id"]): str(u["username"]) for u in users}
    active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
    biz_cfg = _load_business_hours_config(conn)

    # Tính quy trình khớp (khi chưa trình hoặc phiên cũ đã bị hủy)
    matched_policy: dict[str, Any] | None = None
    if inst is None or inst["status"] == "CANCELLED":
        active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type=eff_entity)
        matched_policy = match_active_policy(active_policies, eff_entity, bundle.eval_ctx)

    approval_state = bundle.approval_state
    is_locked_for_edit = approval_state in ("IN_PROGRESS", "APPROVED")
    can_submit = False
    submit_label = "Trình phê duyệt"
    can_recall = False
    can_act_current_step = False
    maker_checker_blocked_reason = ""
    current_step_no: int | None = None
    current_step_name = ""
    require_comment_on_approve = False
    current_task_sla: dict[str, Any] | None = None
    current_task_allow_bulk = False
    current_delegation_pairs: list[dict[str, str]] = []
    can_admin_reassign = bool(is_admin(ctx, engine=conn.engine) and inst is not None and inst["status"] == "IN_PROGRESS")

    # Bổ sung delegated_from_username cho mọi task
    for t in all_tasks:
        del_uid = t.get("delegated_from_user_id")
        t["delegated_from_username"] = user_id_to_username.get(int(del_uid)) if del_uid is not None else None
        if t["delegated_from_username"] is None:
            for entry in t.get("approvals") or []:
                if isinstance(entry, dict) and entry.get("delegated_from"):
                    t["delegated_from_username"] = str(entry["delegated_from"])
                    break

    if inst is not None and inst["status"] == "IN_PROGRESS":
        round_no = int(inst["round_no"])
        current_step_no = inst["current_step_no"]
        curr_task = _get_current_pending_task(all_tasks, round_no, current_step_no)
        policy_snap = inst["policy_snapshot"]
        snap_steps = policy_snap.get("steps") or []
        step_def = next((s for s in snap_steps if int(s["step_no"]) == current_step_no), None)
        mc_mode = str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE")
        if curr_task is not None:
            current_step_name = str(curr_task["step_name"])
            current_task_allow_bulk = bool(curr_task.get("allow_bulk"))
            current_task_sla = classify_sla_urgency(
                curr_task.get("due_at"),
                now_utc=now,
                started_at=curr_task.get("created_at"),
                remind_before_minutes=step_def.get("remind_before_minutes") if step_def else None,
            )

        round_tasks = [t for t in all_tasks if int(t["round_no"]) == round_no]
        already_acted = any(
            t["status"] in ("APPROVED", "SENT_BACK", "REJECTED")
            or (t["status"] == "PENDING" and bool(t.get("approvals")))
            for t in round_tasks
        )
        if not already_acted and (inst["submitted_by"] == ctx.username or has_role(ctx, "ADMIN", engine=conn.engine)):
            can_recall = True

        if curr_task is not None and step_def is not None:
            prior_approvers = _prior_approvers_in_round(all_tasks, round_no, before_step_no=current_step_no)
            task_step_like = {
                "approver_type": curr_task["assigned_type"],
                "approver_refs": curr_task["assigned_refs"],
            }
            esc_refs = list(curr_task.get("escalated_to") or [])
            esc_type = step_def.get("escalate_to_type")
            curr_details = resolve_step_approver_details(
                task_step_like,
                role_members_map,
                active_users,
                maker_checker_mode=mc_mode,
                submitter_username=inst["submitted_by"],
                prior_approvers=prior_approvers,
                active_delegations=active_delegations,
                now_utc=now,
                entity_type=eff_entity,
                policy_id=int(inst["policy_id"]),
                escalated_refs=esc_refs or None,
                escalated_type=esc_type,
            )
            eligible = list(curr_details["eligible_approvers"])
            blocked = list(curr_details["blocked_approvers"])
            current_delegation_pairs = list(curr_details["delegation_pairs"])
            signed_set = {
                str(a.get("username")) for a in (curr_task.get("approvals") or []) if isinstance(a, dict)
            }
            if ctx.username in eligible and ctx.username not in signed_set:
                can_act_current_step = True
            elif ctx.username in blocked:
                if ctx.username == inst["submitted_by"]:
                    maker_checker_blocked_reason = "Người trình không được tự duyệt hồ sơ của mình (Maker-Checker)."
                else:
                    maker_checker_blocked_reason = "Bạn đã duyệt ở cấp trước trong cùng vòng duyệt này (4-Eyes)."
            elif ctx.username in signed_set:
                maker_checker_blocked_reason = "Bạn đã xác nhận ở cấp này, đang chờ người duyệt đồng thuận còn lại."
            else:
                # Kiểm tra xem user có bị chặn do nhận ủy quyền từ người vi phạm Maker–Checker không
                raw_assigned = resolve_step_approver_details(
                    task_step_like,
                    role_members_map,
                    active_users,
                    maker_checker_mode="NONE",
                    active_delegations=active_delegations,
                    now_utc=now,
                    entity_type=eff_entity,
                    policy_id=int(inst["policy_id"]),
                    escalated_refs=esc_refs or None,
                    escalated_type=esc_type,
                )
                raw_del_from = raw_assigned["delegated_from_map"].get(ctx.username)
                if raw_del_from:
                    maker_checker_blocked_reason = (
                        f"Người ủy quyền ({raw_del_from}) vi phạm Maker-Checker trên hồ sơ này nên không thể duyệt thay."
                    )

            if bundle.has_override_warn and bool(policy_snap.get("require_comment_on_override", True)):
                require_comment_on_approve = True

            for ct in curr_round_tasks:
                st_d = next((s for s in snap_steps if int(s["step_no"]) == int(ct["step_no"])), None)
                if st_d is not None:
                    ct_prior = prior_approvers if int(ct["step_no"]) == current_step_no else set()
                    ct_step_like = {
                        "approver_type": ct["assigned_type"],
                        "approver_refs": ct["assigned_refs"],
                    }
                    ct_details = resolve_step_approver_details(
                        ct_step_like,
                        role_members_map,
                        active_users,
                        maker_checker_mode=mc_mode,
                        submitter_username=inst["submitted_by"],
                        prior_approvers=ct_prior,
                        active_delegations=active_delegations,
                        now_utc=now,
                        entity_type=eff_entity,
                        policy_id=int(inst["policy_id"]),
                        escalated_refs=list(ct.get("escalated_to") or []) or None,
                        escalated_type=st_d.get("escalate_to_type"),
                    )
                    st_elig = list(ct_details["eligible_approvers"])
                    ct_signed = {
                        str(a.get("username")) for a in (ct.get("approvals") or []) if isinstance(a, dict)
                    }
                    ct["eligible_approvers"] = st_elig
                    ct["pending_approvers"] = [u for u in st_elig if u not in ct_signed]
                    ct["delegation_pairs"] = list(ct_details["delegation_pairs"])
                    ct["sla_info"] = classify_sla_urgency(
                        ct.get("due_at"),
                        now_utc=now,
                        started_at=ct.get("created_at"),
                        remind_before_minutes=st_d.get("remind_before_minutes"),
                    )
                    ct_mode = str(ct.get("approval_mode") or "ANY_ONE").upper()
                    if ct_mode == "QUORUM":
                        ct["required_approvers_count"] = max(
                            1,
                            int(ct.get("quorum_required") or st_d.get("quorum_count") or 1),
                        )
                    else:
                        ct["required_approvers_count"] = len(st_elig)
    elif inst is not None and inst["status"] == "SENT_BACK":
        can_submit = bundle.can_resubmit_after_send_back
        submit_label = f"Trình lại vòng {int(inst['round_no']) + 1}"
    elif matched_policy is not None and bundle.can_submit_new:
        can_submit = True
        submit_label = "Trình phê duyệt"

    if inst is not None and inst["status"] != "IN_PROGRESS":
        policy_snap = inst["policy_snapshot"]
        snap_steps = policy_snap.get("steps") or []
        mc_mode = str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE")
        for ct in curr_round_tasks:
            st_d = next((s for s in snap_steps if int(s["step_no"]) == int(ct["step_no"])), None)
            if st_d is not None:
                ct_details = resolve_step_approver_details(
                    {"approver_type": ct["assigned_type"], "approver_refs": ct["assigned_refs"]},
                    role_members_map,
                    active_users,
                    maker_checker_mode=mc_mode,
                    submitter_username=inst["submitted_by"],
                    active_delegations=active_delegations,
                    now_utc=now,
                    entity_type=eff_entity,
                    policy_id=int(inst["policy_id"]),
                    escalated_refs=list(ct.get("escalated_to") or []) or None,
                    escalated_type=st_d.get("escalate_to_type"),
                )
                st_elig = list(ct_details["eligible_approvers"])
                ct["eligible_approvers"] = st_elig
                ct["delegation_pairs"] = list(ct_details["delegation_pairs"])
                ct["sla_info"] = classify_sla_urgency(
                    ct.get("due_at"),
                    now_utc=now,
                    started_at=ct.get("created_at"),
                    remind_before_minutes=st_d.get("remind_before_minutes"),
                )
                ct_mode = str(ct.get("approval_mode") or "ANY_ONE").upper()
                if ct_mode == "QUORUM":
                    ct["required_approvers_count"] = max(
                        1,
                        int(ct.get("quorum_required") or st_d.get("quorum_count") or 1),
                    )
                else:
                    ct["required_approvers_count"] = len(st_elig)

    # Dựng xem trước sơ đồ quy trình sẽ áp dụng nếu chưa có phiên duyệt đang chạy
    matched_policy_preview: dict[str, Any] | None = None
    if matched_policy is not None:
        sim_preview = simulate_policy_flow(
            matched_policy,
            list(matched_policy.get("steps") or []),
            bundle.eval_ctx,
            submitter_username=ctx.username,
            role_members_map=role_members_map,
            active_users=active_users,
            field_labels=bundle.field_labels,
            active_delegations=active_delegations,
            now_utc=now,
            business_cfg=biz_cfg,
        )
        sim_by_no = {int(s["step_no"]): s for s in (sim_preview.get("steps") or [])}
        preview_steps: list[dict[str, Any]] = []
        for st in sorted(matched_policy.get("steps") or [], key=lambda x: int(x["step_no"])):
            s_no = int(st["step_no"])
            sim_st = sim_by_no.get(s_no) or {}
            preview_steps.append(
                {
                    "step_no": s_no,
                    "step_name": str(st["step_name"]),
                    "approver_type": str(st["approver_type"]),
                    "approver_refs": list(st.get("approver_refs") or []),
                    "approval_mode": str(st["approval_mode"]),
                    "quorum_count": st.get("quorum_count"),
                    "send_back_target": str(st.get("send_back_target") or "SUBMITTER"),
                    "allow_bulk": bool(st.get("allow_bulk", False)),
                    "sla_hours": st.get("sla_hours"),
                    "sla_calendar_mode": str(st.get("sla_calendar_mode") or "WALL_CLOCK"),
                    "predicted_due_at": sim_st.get("predicted_due_at"),
                    "delegation_pairs": list(sim_st.get("delegation_pairs") or []),
                    "sim_status": str(sim_st.get("sim_status") or "WILL_RUN"),
                    "eligible_approvers": list(sim_st.get("eligible_approvers") or []),
                    "skip_summary": str(sim_st.get("skip_summary") or ""),
                    "reason": str(sim_st.get("reason") or ""),
                }
            )
        matched_policy_preview = {
            "id": matched_policy["id"],
            "code": matched_policy["code"],
            "name": matched_policy["name"],
            "policy_version": matched_policy["policy_version"],
            "maker_checker_mode": matched_policy["maker_checker_mode"],
            "step_count": len(preview_steps),
            "steps": preview_steps,
        }

    # Dựng nhật ký sự kiện chi tiết theo dòng thời gian (Track Log)
    track_log: list[dict[str, Any]] = []
    if inst is not None:
        if inst.get("submitted_at"):
            track_log.append(
                {
                    "timestamp": inst["submitted_at"],
                    "round_no": int(inst["round_no"]),
                    "event_type": "SUBMITTED",
                    "step_no": None,
                    "step_name": "Khởi tạo / Trình phê duyệt",
                    "actor": str(inst.get("submitted_by") or "—"),
                    "detail": (
                        f"Quy trình {inst['policy_code']} (v{inst['policy_version']})"
                        + (
                            f" · {inst['final_note']}"
                            if inst.get("final_note") and inst["status"] == "IN_PROGRESS"
                            else ""
                        )
                    ),
                }
            )
        for t in all_tasks:
            r_no = int(t["round_no"])
            s_no = int(t["step_no"])
            s_name = str(t["step_name"])
            t_status = str(t["status"]).upper()
            t_approvals = [a for a in (t.get("approvals") or []) if isinstance(a, dict)]
            t_del_from = t.get("delegated_from_username")

            def _fmt_actor(base_actor: str, del_from: str | None) -> str:
                if del_from:
                    return f"{base_actor} (theo ủy quyền từ {del_from})"
                return base_actor

            if t_status == "SKIPPED":
                track_log.append(
                    {
                        "timestamp": t.get("acted_at") or t.get("created_at") or inst.get("submitted_at") or "",
                        "round_no": r_no,
                        "event_type": "SKIPPED",
                        "step_no": s_no,
                        "step_name": s_name,
                        "actor": "Hệ thống",
                        "detail": str(t.get("skip_reason") or "Thỏa điều kiện tự động bỏ qua"),
                    }
                )
            elif t_status == "PENDING":
                for entry in t_approvals:
                    e_actor = str(entry.get("username") or "—")
                    e_del = str(entry.get("delegated_from") or "") or None
                    track_log.append(
                        {
                            "timestamp": str(entry.get("acted_at") or t.get("created_at") or ""),
                            "round_no": r_no,
                            "event_type": "APPROVED_PARTIAL",
                            "step_no": s_no,
                            "step_name": s_name,
                            "actor": _fmt_actor(e_actor, e_del),
                            "detail": str(entry.get("comment") or "Đã ký đồng thuận, đang chờ người duyệt còn lại"),
                        }
                    )
                pending_names = ", ".join(
                    t.get("pending_approvers") or t.get("eligible_approvers") or t.get("assigned_refs") or []
                )
                track_log.append(
                    {
                        "timestamp": t.get("created_at") or "",
                        "round_no": r_no,
                        "event_type": "PENDING",
                        "step_no": s_no,
                        "step_name": s_name,
                        "actor": f"Đang chờ: {pending_names}" if pending_names else "Đang chờ phân công",
                        "detail": "Bước hiện tại đang chờ người duyệt xử lý",
                    }
                )
            elif t_status == "APPROVED":
                if len(t_approvals) > 1:
                    for entry in t_approvals:
                        e_actor = str(entry.get("username") or t.get("acted_by") or "—")
                        e_del = str(entry.get("delegated_from") or "") or None
                        track_log.append(
                            {
                                "timestamp": str(entry.get("acted_at") or t.get("acted_at") or ""),
                                "round_no": r_no,
                                "event_type": "APPROVED",
                                "step_no": s_no,
                                "step_name": s_name,
                                "actor": _fmt_actor(e_actor, e_del),
                                "detail": str(entry.get("comment") or "Đã phê duyệt"),
                            }
                        )
                else:
                    base_actor = str(t.get("acted_by") or "—")
                    entry_del = (
                        str(t_approvals[0].get("delegated_from") or "")
                        if t_approvals and isinstance(t_approvals[0], dict)
                        else ""
                    ) or t_del_from
                    track_log.append(
                        {
                            "timestamp": t.get("acted_at") or t.get("created_at") or "",
                            "round_no": r_no,
                            "event_type": "APPROVED",
                            "step_no": s_no,
                            "step_name": s_name,
                            "actor": _fmt_actor(base_actor, entry_del),
                            "detail": str(t.get("comment_text") or "Đã phê duyệt"),
                        }
                    )
            elif t_status in ("SENT_BACK", "REJECTED", "CANCELLED"):
                if t_status == "CANCELLED" and not t.get("acted_by"):
                    continue
                track_log.append(
                    {
                        "timestamp": t.get("acted_at") or t.get("created_at") or "",
                        "round_no": r_no,
                        "event_type": t_status,
                        "step_no": s_no,
                        "step_name": s_name,
                        "actor": _fmt_actor(str(t.get("acted_by") or "—"), t_del_from),
                        "detail": str(t.get("comment_text") or "—"),
                    }
                )
        if inst["status"] == "APPROVED" and inst.get("completed_at"):
            track_log.append(
                {
                    "timestamp": inst["completed_at"],
                    "round_no": int(inst["round_no"]),
                    "event_type": "COMPLETED",
                    "step_no": None,
                    "step_name": "Hoàn tất phê duyệt",
                    "actor": str(inst.get("completed_by") or "—"),
                    "detail": str(inst.get("final_note") or "Hồ sơ đã vượt qua tất cả các cấp duyệt"),
                }
            )
        _notif_status_labels = {"SENT": "Đã gửi", "FAILED": "Lỗi gửi", "SKIPPED": "Bỏ qua"}
        for nlog in notification_logs:
            ch = str(nlog.get("channel") or "IN_APP").upper()
            rec = str(nlog.get("recipient") or "—")
            nst = str(nlog.get("status") or "SENT").upper()
            nst_label = _notif_status_labels.get(nst, nst)
            n_ev = str(nlog.get("event_type") or "")
            n_err = str(nlog.get("error_detail") or "").strip()
            detail_parts = [nst_label]
            if n_ev:
                detail_parts.append(n_ev)
            if n_err:
                detail_parts.append(n_err)
            track_log.append(
                {
                    "timestamp": nlog.get("sent_at") or "",
                    "round_no": int(nlog.get("round_no") or 1),
                    "event_type": "NOTIFICATION",
                    "step_no": nlog.get("step_no"),
                    "step_name": "Gửi thông báo đa kênh",
                    "channel": ch,
                    "recipient": rec,
                    "notif_status": nst,
                    "notif_event_type": n_ev,
                    "actor": f"[{ch}] {rec}",
                    "detail": " · ".join(detail_parts),
                }
            )

    return {
        "entity_type": eff_entity,
        "entity_id": int(entity_id),
        "approval_state": approval_state,
        "instance": inst if (inst is not None and inst["status"] != "CANCELLED") else None,
        "last_cancelled_instance": inst if (inst is not None and inst["status"] == "CANCELLED") else None,
        "current_round_tasks": curr_round_tasks if (inst is not None and inst["status"] != "CANCELLED") else [],
        "all_tasks": all_tasks,
        "notification_logs": notification_logs,
        "track_log": track_log,
        "matched_policy": matched_policy_preview,
        "has_matching_policy": matched_policy is not None or (inst is not None and inst["status"] != "CANCELLED"),
        "is_locked_for_edit": is_locked_for_edit,
        "can_submit": can_submit,
        "submit_label": submit_label,
        "can_recall": can_recall,
        "can_act_current_step": can_act_current_step,
        "can_admin_reassign": can_admin_reassign,
        "current_task_sla": current_task_sla,
        "current_task_allow_bulk": current_task_allow_bulk,
        "current_delegation_pairs": current_delegation_pairs,
        "maker_checker_blocked_reason": maker_checker_blocked_reason,
        "current_step_no": current_step_no,
        "current_step_name": current_step_name,
        "require_comment_on_approve": require_comment_on_approve,
        "direct_approve_allowed": (
            matched_policy is None
            and (inst is None or inst["status"] == "CANCELLED")
            and bundle.direct_approve_status_ok
        ),
    }


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def get_entity_approval_timeline(
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    adapter = get_approval_entity_adapter(eff_entity)
    eng = engine if engine is not None else get_recon_engine()
    _require_adapter_menu(ctx, adapter, engine=eng)
    eid = int(entity_id)
    with eng.connect() as conn:
        timeline = build_entity_approval_timeline_in_conn(conn, ctx, eff_entity, eid)
        if eff_entity == "ISSUE" and not is_admin(ctx, engine=eng):
            first_run_id = conn.execute(
                select(recon_issue.c.FIRST_RUN_ID).where(recon_issue.c.ID == eid)
            ).scalar_one_or_none()
            is_owner_ok = False
            if first_run_id is not None:
                try:
                    check_owned(conn, recon_run, "ID", int(first_run_id), ctx, engine=eng)
                    is_owner_ok = True
                except ServiceError:
                    is_owner_ok = False
            if not is_owner_ok:
                can_view_via_approval = bool(timeline.get("can_act_current_step"))
                if not can_view_via_approval:
                    for t in timeline.get("current_round_tasks") or []:
                        if ctx.username in (t.get("eligible_approvers") or []):
                            can_view_via_approval = True
                            break
                if not can_view_via_approval:
                    for t in timeline.get("all_tasks") or []:
                        if t.get("acted_by") == ctx.username:
                            can_view_via_approval = True
                            break
                        for entry in t.get("approvals") or []:
                            if isinstance(entry, dict) and entry.get("username") == ctx.username:
                                can_view_via_approval = True
                                break
                        if can_view_via_approval:
                            break
                if not can_view_via_approval:
                    raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy dữ liệu yêu cầu")
        return timeline


def list_pending_entity_ids_for_user_in_conn(
    conn: Connection,
    ctx: Ctx,
    *,
    entity_type: str = "OCR_DOC",
) -> list[dict[str, Any]]:
    """Lọc các nhiệm vụ PENDING thực sự hợp lệ cho ``ctx.username`` trong 4 query cố định (0 N+1, có ủy quyền & leo thang)."""
    rows = approval_repo.list_pending_tasks_with_instances(conn, entity_type=entity_type)
    if not rows:
        return []
    now = utc_now_naive()
    _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
    active_users = {u["username"] for u in users}
    active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
    inst_rounds = [(r["instance_id"], r["round_no"]) for r in rows]
    prior_map = approval_repo.list_prior_approvers_for_instances(conn, inst_rounds)

    matched: list[dict[str, Any]] = []
    for r in rows:
        step_like = {
            "approver_type": r["assigned_type"],
            "approver_refs": r["assigned_refs"],
        }
        snap = r.get("policy_snapshot") or {}
        snap_steps = snap.get("steps") or []
        step_def = next((s for s in snap_steps if int(s["step_no"]) == int(r["step_no"])), None) or {}
        prior_entries = prior_map.get((r["instance_id"], r["round_no"]), [])
        prior_set: set[str] = set()
        for sno, actors in prior_entries:
            if sno < int(r["step_no"]):
                prior_set.update(actors)

        details = resolve_step_approver_details(
            step_like,
            role_members_map,
            active_users,
            maker_checker_mode=r["maker_checker_mode"],
            submitter_username=r["submitted_by"],
            prior_approvers=prior_set,
            active_delegations=active_delegations,
            now_utc=now,
            entity_type=r["entity_type"],
            policy_id=int(r["policy_id"]),
            escalated_refs=list(r.get("escalated_to") or []) or None,
            escalated_type=step_def.get("escalate_to_type"),
        )
        signed_set = {str(a.get("username")) for a in (r.get("approvals") or []) if isinstance(a, dict)}
        if ctx.username in details["eligible_approvers"] and ctx.username not in signed_set:
            item = dict(r)
            item["delegated_from"] = details["delegated_from_map"].get(ctx.username)
            item["sla_info"] = classify_sla_urgency(
                r.get("due_at"),
                now_utc=now,
                started_at=r.get("created_at"),
                remind_before_minutes=step_def.get("remind_before_minutes"),
            )
            matched.append(item)
    return matched


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def list_pending_for_user(
    ctx: Ctx,
    *,
    entity_type: str | None = "OCR_DOC",
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Trả danh sách các hồ sơ đang chờ chính ``ctx.username`` phê duyệt (gồm cả ủy quyền & leo thang)."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return list_pending_entity_ids_for_user_in_conn(conn, ctx, entity_type=entity_type or "OCR_DOC")


# ---------------------------------------------------------------------------
# 3. Quản lý Ủy quyền 1 tầng (Delegation CRUD — Task 133)
# ---------------------------------------------------------------------------


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def get_delegation_form_options(
    ctx: Ctx,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Trả danh sách người dùng đang hoạt động và quy trình đang bật cho form ủy quyền (không lộ bản nháp)."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        _, users, _ = approval_repo.get_active_roles_and_users_map(conn)
        active_policies = approval_repo.list_policies(conn, is_active=True)
    return {
        "users": [
            {"value": str(u["id"]), "label": f"{u['full_name']} ({u['username']})"}
            for u in users
        ],
        "policies": [
            {"value": str(p["id"]), "label": f"{p['code']} — {p['name']}"}
            for p in active_policies
        ],
    }


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", "notifications", any_of=True)
def list_approval_delegations(
    ctx: Ctx,
    *,
    only_mine: bool = False,
    only_active: bool = False,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê bản ghi ủy quyền (non-Admin chỉ xem bản ghi liên quan chính mình)."""
    eng = engine if engine is not None else get_recon_engine()
    admin_flag = has_role(ctx, "ADMIN", engine=eng)
    now = utc_now_naive()
    with eng.connect() as conn:
        rows = approval_repo.list_delegations(
            conn,
            only_active=only_active,
            active_at=now if only_active else None,
        )
    if admin_flag and not only_mine:
        return rows
    uid = int(ctx.user_id)
    return [r for r in rows if int(r["from_user_id"]) == uid or int(r["to_user_id"]) == uid]


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", "notifications", any_of=True)
def save_approval_delegation(
    ctx: Ctx,
    dto: ApprovalDelegationSaveDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Tạo hoặc cập nhật bản ghi ủy quyền 1 tầng có kiểm tra vòng lặp/bắc cầu và RBAC."""
    eng = engine if engine is not None else get_recon_engine()
    admin_flag = has_role(ctx, "ADMIN", engine=eng)
    now = utc_now_naive()
    valid_from = _parse_iso_to_naive_utc(dto.valid_from, "Thời điểm bắt đầu")
    valid_to = _parse_iso_to_naive_utc(dto.valid_to, "Thời điểm kết thúc")
    if valid_to <= valid_from:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Thời điểm kết thúc ủy quyền phải lớn hơn thời điểm bắt đầu.")

    with eng.begin() as conn:
        existing: dict[str, Any] | None = None
        if dto.id is not None:
            existing = approval_repo.get_delegation_by_id(conn, int(dto.id))
            if existing is None:
                raise ServiceError(
                    ErrorCode.APPROVAL_DELEGATION_NOT_FOUND,
                    f"Không tìm thấy bản ghi ủy quyền id={dto.id}.",
                )
            if not admin_flag and int(existing["from_user_id"]) != int(ctx.user_id):
                raise ServiceError(
                    ErrorCode.FORBIDDEN,
                    "Bạn chỉ có thể chỉnh sửa bản ghi ủy quyền do chính mình tạo.",
                )

        if not admin_flag and dto.from_user_id is not None and int(dto.from_user_id) != int(ctx.user_id):
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                "Bạn chỉ được thiết lập ủy quyền cho chính tài khoản của mình.",
            )

        if admin_flag:
            if dto.from_user_id is not None:
                eff_from_user_id = int(dto.from_user_id)
            elif existing is not None:
                eff_from_user_id = int(existing["from_user_id"])
            else:
                eff_from_user_id = int(ctx.user_id)
        else:
            eff_from_user_id = int(ctx.user_id)
        eff_to_user_id = int(dto.to_user_id)

        _, users, _ = approval_repo.get_active_roles_and_users_map(conn)
        users_by_id = {int(u["id"]): u for u in users}
        if eff_from_user_id not in users_by_id:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người ủy quyền đang hoạt động.")
        if eff_to_user_id not in users_by_id:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người nhận ủy quyền đang hoạt động.")

        if dto.policy_id is not None:
            pol = approval_repo.get_policy_by_id(conn, int(dto.policy_id), include_steps=False)
            if pol is None:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_NOT_FOUND,
                    f"Không tìm thấy quy trình phê duyệt id={dto.policy_id}.",
                )

        from_username = str(users_by_id[eff_from_user_id]["username"])
        to_username = str(users_by_id[eff_to_user_id]["username"])

        # Kiểm tra tự ủy quyền, vòng lặp ngược A <-> B, hoặc bắc cầu A -> B -> C trên các ủy quyền chưa hết hạn
        if dto.is_active:
            all_active = approval_repo.list_delegations(conn, only_active=True)
            relevant_active = [
                d
                for d in all_active
                if (dto.id is None or int(d["id"]) != int(dto.id))
                and (_parse_iso_to_naive_utc(str(d["valid_to"]), "valid_to") >= now)
            ]
            conflict_msg = detect_delegation_cycle(from_username, to_username, relevant_active, now_utc=None)
            if conflict_msg is not None:
                raise ServiceError(ErrorCode.APPROVAL_DELEGATION_CONFLICT, conflict_msg)

        if dto.id is None:
            del_id = approval_repo.insert_delegation(
                conn,
                {
                    "FROM_USER_ID": eff_from_user_id,
                    "TO_USER_ID": eff_to_user_id,
                    "ENTITY_TYPE": dto.entity_type,
                    "POLICY_ID": dto.policy_id,
                    "VALID_FROM": valid_from,
                    "VALID_TO": valid_to,
                    "REASON": dto.reason,
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "CREATED_BY": ctx.username,
                    "CREATED_AT": now,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                    "ROW_VERSION": 1,
                },
            )
            write_audit_log(
                conn,
                "RECON_APPROVAL_DELEGATION",
                del_id,
                "CREATE",
                ctx.username,
                new_data={
                    "from_username": from_username,
                    "to_username": to_username,
                    "entity_type": dto.entity_type,
                    "policy_id": dto.policy_id,
                    "valid_from": to_iso(valid_from),
                    "valid_to": to_iso(valid_to),
                    "reason": dto.reason or "",
                },
                now=now,
            )
        else:
            del_id = int(dto.id)
            updated = approval_repo.update_delegation(
                conn,
                del_id,
                {
                    "FROM_USER_ID": eff_from_user_id,
                    "TO_USER_ID": eff_to_user_id,
                    "ENTITY_TYPE": dto.entity_type,
                    "POLICY_ID": dto.policy_id,
                    "VALID_FROM": valid_from,
                    "VALID_TO": valid_to,
                    "REASON": dto.reason,
                    "IS_ACTIVE": "Y" if dto.is_active else "N",
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
                expected_row_version=dto.row_version,
            )
            if updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Bản ghi ủy quyền đã thay đổi đồng thời, vui lòng tải lại trước khi lưu.",
                )
            write_audit_log(
                conn,
                "RECON_APPROVAL_DELEGATION",
                del_id,
                "UPDATE",
                ctx.username,
                old_data=existing,
                new_data={
                    "from_username": from_username,
                    "to_username": to_username,
                    "entity_type": dto.entity_type,
                    "policy_id": dto.policy_id,
                    "valid_from": to_iso(valid_from),
                    "valid_to": to_iso(valid_to),
                    "is_active": dto.is_active,
                    "reason": dto.reason or "",
                },
                now=now,
            )

        saved = approval_repo.get_delegation_by_id(conn, del_id)
        assert saved is not None
        return saved


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", "notifications", any_of=True)
def revoke_approval_delegation(
    ctx: Ctx,
    delegation_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Thu hồi bản ghi ủy quyền (chỉ chủ sở hữu hoặc ADMIN)."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    with eng.begin() as conn:
        existing = approval_repo.get_delegation_by_id(conn, int(delegation_id))
        if existing is None:
            raise ServiceError(
                ErrorCode.APPROVAL_DELEGATION_NOT_FOUND,
                f"Không tìm thấy bản ghi ủy quyền id={delegation_id}.",
            )
        if int(existing["from_user_id"]) != int(ctx.user_id) and not has_role(ctx, "ADMIN", engine=eng):
            raise ServiceError(
                ErrorCode.FORBIDDEN,
                "Chỉ người tạo ủy quyền hoặc quản trị viên (ADMIN) mới có quyền thu hồi.",
            )
        approval_repo.revoke_delegation(conn, int(delegation_id), ctx.username, now)
        write_audit_log(
            conn,
            "RECON_APPROVAL_DELEGATION",
            int(delegation_id),
            "REVOKE",
            ctx.username,
            old_data={"is_active": existing["is_active"]},
            new_data={"is_active": False, "from_username": existing["from_username"], "to_username": existing["to_username"]},
            now=now,
        )
        refreshed = approval_repo.get_delegation_by_id(conn, int(delegation_id))
        assert refreshed is not None
        return refreshed


# ---------------------------------------------------------------------------
# 4. Chuyển giao cấp duyệt bởi ADMIN (Admin Reassign — Task 133)
# ---------------------------------------------------------------------------


@service
@requires_menu("approval_workflows", "ocr_documents", "issue", any_of=True)
def admin_reassign_step_task(
    ctx: Ctx,
    dto: ApprovalAdminReassignDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Quản trị viên chuyển giao nhiệm vụ đang PENDING cho vai trò hoặc người dùng khác kèm lý do bắt buộc."""
    eng = engine if engine is not None else get_recon_engine()
    _require_admin(ctx, "chuyển giao cấp phê duyệt", engine=eng)
    now = utc_now_naive()
    pending_notifs: list[dict[str, Any]] = []

    with eng.begin() as conn:
        inst = approval_repo.get_instance_by_id(conn, int(dto.instance_id))
        if inst is None:
            raise ServiceError(
                ErrorCode.APPROVAL_INSTANCE_NOT_FOUND,
                f"Không tìm thấy phiên phê duyệt id={dto.instance_id}.",
            )
        if inst["status"] != "IN_PROGRESS":
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chỉ có thể chuyển giao phiên phê duyệt đang chờ xử lý.",
            )

        all_tasks = approval_repo.list_step_tasks(conn, int(dto.instance_id))
        curr_task = _get_current_pending_task(all_tasks, int(inst["round_no"]), int(dto.step_no))
        if curr_task is None:
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                f"Cấp {dto.step_no} không ở trạng thái đang chờ phê duyệt để chuyển giao.",
            )

        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_roles = {r["code"].upper() for r in roles}
        active_users = {u["username"] for u in users}

        if dto.target_type == "ROLE":
            invalid_refs = [ref for ref in dto.target_refs if ref.upper() not in active_roles]
            if invalid_refs:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Vai trò không tồn tại hoặc đã ngừng hoạt động: {', '.join(invalid_refs)}.",
                )
            valid_targets = list(dict.fromkeys(ref.upper() for ref in dto.target_refs))
        else:
            invalid_refs = [ref for ref in dto.target_refs if ref not in active_users]
            if invalid_refs:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    f"Người dùng không tồn tại hoặc đã ngừng hoạt động: {', '.join(invalid_refs)}.",
                )
            valid_targets = list(dict.fromkeys(dto.target_refs))

        old_assigned = {
            "step_no": int(dto.step_no),
            "assigned_type": curr_task["assigned_type"],
            "assigned_refs": list(curr_task["assigned_refs"]),
        }
        inst_updated = approval_repo.update_instance(
            conn,
            int(dto.instance_id),
            {},
            expected_row_version=int(inst["row_version"]),
        )
        if inst_updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Phiên phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi chuyển giao.",
            )
        task_updated = approval_repo.update_step_task(
            conn,
            int(curr_task["id"]),
            {
                "ASSIGNED_TYPE": dto.target_type,
                "ASSIGNED_REFS_JSON": valid_targets,
                "ESCALATED_AT": None,
                "ESCALATED_TO_JSON": None,
            },
            expected_status="PENDING",
        )
        if task_updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                f"Nhiệm vụ Cấp {dto.step_no} không còn ở trạng thái chờ duyệt, vui lòng tải lại.",
            )

        write_audit_log(
            conn,
            "RECON_APPROVAL_INSTANCE",
            int(dto.instance_id),
            "ADMIN_REASSIGN",
            ctx.username,
            old_data=old_assigned,
            new_data={
                "step_no": int(dto.step_no),
                "assigned_type": dto.target_type,
                "assigned_refs": valid_targets,
                "reason": dto.reason,
            },
            now=now,
        )

        adapter = get_approval_entity_adapter(inst["entity_type"])
        eid = int(inst["entity_id"])
        policy_snap = inst["policy_snapshot"] or {}
        snap_steps = policy_snap.get("steps") or []
        step_def = next((s for s in snap_steps if int(s["step_no"]) == int(dto.step_no)), None) or {}
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        mc_mode = str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE")
        prior_approvers = _prior_approvers_in_round(all_tasks, int(inst["round_no"]), before_step_no=int(dto.step_no))
        new_details = resolve_step_approver_details(
            {"approver_type": dto.target_type, "approver_refs": valid_targets},
            role_members_map,
            active_users,
            maker_checker_mode=mc_mode,
            submitter_username=inst["submitted_by"],
            prior_approvers=prior_approvers,
            active_delegations=active_delegations,
            now_utc=now,
            entity_type=inst["entity_type"],
            policy_id=int(inst["policy_id"]),
        )
        pending_notifs.append(
            {
                "instance_id": int(dto.instance_id),
                "round_no": int(inst["round_no"]),
                "step_no": int(dto.step_no),
                "recipients": new_details["eligible_approvers"],
                "channels": list(step_def.get("notify_channels") or ["IN_APP"]),
                "event_type": "APPROVAL_REASSIGNED",
                "title": f"{adapter.format_short_ref(eid)} được chuyển giao duyệt Cấp {dto.step_no}",
                "message": f"Quản trị viên {ctx.username} đã chuyển giao Cấp {dto.step_no} ({curr_task['step_name']}): {dto.reason}",
                "link": adapter.get_link(eid),
                "related_type": inst["entity_type"],
                "related_id": eid,
            }
        )

        updated_inst = approval_repo.get_instance_by_id(conn, int(dto.instance_id))
        updated_tasks = approval_repo.list_step_tasks(conn, int(dto.instance_id))
        updated_task = _get_current_pending_task(updated_tasks, int(inst["round_no"]), int(dto.step_no))

    _dispatch_multi_channel_notifications(eng, pending_notifs)
    assert updated_inst is not None
    return {"instance": updated_inst, "task": updated_task}


# ---------------------------------------------------------------------------
# 5. Duyệt hàng loạt an toàn (Bulk Approval — Task 133)
# ---------------------------------------------------------------------------


def _preload_bundles_for_bulk_in_conn(
    conn: Connection,
    adapter: ApprovalEntityAdapter,
    entity_type: str,
    entity_ids: Sequence[int],
) -> dict[int, EntityApprovalBundle]:
    """Nạp trước bundle theo lô bằng ``chunked_ints`` cho ``bulk_approve_entities`` (0 N+1)."""
    if not entity_ids:
        return {}
    eff_entity = str(entity_type or "").strip().upper()
    bundles: dict[int, EntityApprovalBundle] = {}

    if eff_entity == "OCR_DOC":
        docs_by_id: dict[int, dict[str, Any]] = {}
        for chunk in chunked_ints(entity_ids):
            for d in ocr_repo.list_docs(conn, doc_ids_filter=chunk, limit=len(chunk)):
                docs_by_id[int(d["id"])] = d
        if not docs_by_id:
            return {}
        lines_by_doc_id: dict[int, list[dict[str, Any]]] = {eid: [] for eid in docs_by_id}
        for chunk in chunked_ints(list(docs_by_id.keys())):
            line_rows = (
                conn.execute(
                    select(recon_ocr_line)
                    .where(recon_ocr_line.c.DOC_ID.in_(chunk))
                    .order_by(recon_ocr_line.c.DOC_ID.asc(), recon_ocr_line.c.LINE_NO.asc(), recon_ocr_line.c.ID.asc())
                )
                .mappings()
                .fetchall()
            )
            for lr in line_rows:
                lines_by_doc_id.setdefault(int(lr["DOC_ID"]), []).append(ocr_repo.serialize_line(lr))
        doc_types = ocr_repo.list_doc_types(conn)
        doc_type_by_code = {str(dt["code"]).upper(): dt for dt in doc_types}
        for eid, doc in docs_by_id.items():
            dt = doc_type_by_code.get(str(doc.get("doc_type_code") or "").upper())
            bundles[eid] = adapter.load_bundle(
                conn,
                eid,
                preloaded={"doc": doc, "lines": lines_by_doc_id.get(eid, []), "doc_type": dt},
            )
        return bundles

    if eff_entity == "ISSUE":
        issues_by_id: dict[int, dict[str, Any]] = {}
        for chunk in chunked_ints(entity_ids):
            rows = (
                conn.execute(
                    select(
                        recon_issue,
                        recon_template.c.CODE.label("TEMPLATE_CODE"),
                        recon_template.c.NAME.label("TEMPLATE_NAME"),
                        recon_user.c.USERNAME.label("ASSIGNEE_USERNAME"),
                    )
                    .outerjoin(recon_template, recon_issue.c.TEMPLATE_ID == recon_template.c.ID)
                    .outerjoin(recon_user, recon_issue.c.ASSIGNEE_ID == recon_user.c.ID)
                    .where(recon_issue.c.ID.in_(chunk))
                )
                .mappings()
                .fetchall()
            )
            for r in rows:
                issues_by_id[int(r["ID"])] = dict(r)
        if not issues_by_id:
            return {}

        needed_pairs: set[tuple[int, str]] = set()
        run_ids: list[int] = []
        key_hashes: list[str] = []
        for iss in issues_by_id.values():
            rid = iss.get("LAST_RUN_ID") or iss.get("FIRST_RUN_ID")
            kh = iss.get("KEY_HASH")
            if rid is not None and kh:
                needed_pairs.add((int(rid), str(kh)))
                run_ids.append(int(rid))
                key_hashes.append(str(kh))

        diff_by_pair: dict[tuple[int, str], Decimal | None] = {}
        if needed_pairs:
            unique_khs = sorted(set(key_hashes))
            for r_chunk in chunked_ints(run_ids):
                for idx in range(0, len(unique_khs), 500):
                    kh_chunk = unique_khs[idx : idx + 500]
                    rr_rows = (
                        conn.execute(
                            select(
                                recon_result_row.c.RUN_ID,
                                recon_result_row.c.KEY_HASH,
                                recon_result_row.c.ABS_DIFF_MAIN,
                                recon_result_row.c.DIFF_JSON,
                            ).where(
                                recon_result_row.c.RUN_ID.in_(r_chunk),
                                recon_result_row.c.KEY_HASH.in_(kh_chunk),
                            )
                        )
                        .mappings()
                        .fetchall()
                    )
                    for rr in rr_rows:
                        pair = (int(rr["RUN_ID"]), str(rr["KEY_HASH"]))
                        if pair in needed_pairs and pair not in diff_by_pair:
                            diff_by_pair[pair] = extract_issue_diff_amount_from_result_row(dict(rr))

        for eid, iss in issues_by_id.items():
            rid = iss.get("LAST_RUN_ID") or iss.get("FIRST_RUN_ID")
            kh = iss.get("KEY_HASH")
            diff_val = diff_by_pair.get((int(rid), str(kh))) if (rid is not None and kh) else None
            bundles[eid] = adapter.load_bundle(
                conn,
                eid,
                preloaded={"issue": iss, "diff_amount": diff_val},
            )
        return bundles

    return bundles


@service
@requires_menu("ocr_documents", "issue", "approval_workflows", any_of=True)
def bulk_approve_entities(
    ctx: Ctx,
    dto: ApprovalBulkApproveDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Phê duyệt hàng loạt nhiều hồ sơ; chỉ duyệt các cấp bật ``allow_bulk``, nạp trước theo lô 0 N+1."""
    eng = engine if engine is not None else get_recon_engine()
    adapter = get_approval_entity_adapter(dto.entity_type)
    _require_adapter_menu(ctx, adapter, engine=eng)
    now = utc_now_naive()

    entity_ids = list(dto.entity_ids)
    succeeded_ids: list[int] = []
    skipped: list[dict[str, Any]] = []
    pending_notifs: list[dict[str, Any]] = []
    pending_auto_pushes: list[tuple[int, int]] = []

    with eng.begin() as conn:
        instances_by_eid = approval_repo.list_latest_instances_for_entities(conn, dto.entity_type, entity_ids)
        active_inst_ids = [
            int(inst["id"]) for inst in instances_by_eid.values() if inst["status"] == "IN_PROGRESS"
        ]
        tasks_by_inst = approval_repo.list_tasks_for_instances(conn, active_inst_ids)
        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_users = {u["username"] for u in users}
        user_id_by_username = {u["username"]: int(u["id"]) for u in users}
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        biz_cfg = _load_business_hours_config(conn)

        candidate_eids: list[int] = []
        for eid in entity_ids:
            inst = instances_by_eid.get(eid)
            if inst is None or inst["status"] != "IN_PROGRESS" or inst["current_step_no"] is None:
                continue
            inst_tasks = tasks_by_inst.get(int(inst["id"]), [])
            curr_task = _get_current_pending_task(inst_tasks, int(inst["round_no"]), int(inst["current_step_no"]))
            if curr_task is not None and bool(curr_task.get("allow_bulk")):
                candidate_eids.append(eid)

        preloaded_bundles = _preload_bundles_for_bulk_in_conn(conn, adapter, dto.entity_type, candidate_eids)

        action_dto = ApprovalActionDTO(action="APPROVE", comment=dto.comment)

        for eid in entity_ids:
            inst = instances_by_eid.get(eid)
            if inst is None or inst["status"] != "IN_PROGRESS" or inst["current_step_no"] is None:
                skipped.append(
                    {
                        "entity_id": eid,
                        "code": str(ErrorCode.APPROVAL_INVALID_STATE),
                        "reason": "Hồ sơ không có phiên phê duyệt đang chờ xử lý.",
                    }
                )
                continue

            inst_tasks = tasks_by_inst.get(int(inst["id"]), [])
            curr_task = _get_current_pending_task(inst_tasks, int(inst["round_no"]), int(inst["current_step_no"]))
            if curr_task is None:
                skipped.append(
                    {
                        "entity_id": eid,
                        "code": str(ErrorCode.APPROVAL_INVALID_STATE),
                        "reason": "Không tìm thấy nhiệm vụ duyệt đang mở ở cấp hiện tại.",
                    }
                )
                continue

            if not bool(curr_task.get("allow_bulk")):
                skipped.append(
                    {
                        "entity_id": eid,
                        "code": str(ErrorCode.APPROVAL_BULK_NOT_ALLOWED),
                        "reason": "Cấp duyệt hiện tại không cho phép duyệt hàng loạt.",
                    }
                )
                continue

            item_notifs: list[dict[str, Any]] = []
            try:
                with conn.begin_nested():
                    _, auto_push_ds_id, _ = _execute_step_action_in_tx(
                        conn,
                        ctx=ctx,
                        inst=inst,
                        all_tasks=inst_tasks,
                        dto=action_dto,
                        active_users=active_users,
                        user_id_by_username=user_id_by_username,
                        role_members_map=role_members_map,
                        active_delegations=active_delegations,
                        biz_cfg=biz_cfg,
                        now=now,
                        pending_notifs=item_notifs,
                        preloaded_bundle=preloaded_bundles.get(eid),
                    )
            except ServiceError as exc:
                skipped.append(
                    {
                        "entity_id": eid,
                        "code": str(exc.code),
                        "reason": exc.message,
                    }
                )
                continue

            succeeded_ids.append(eid)
            pending_notifs.extend(item_notifs)
            if auto_push_ds_id is not None:
                pending_auto_pushes.append((eid, auto_push_ds_id))

        if succeeded_ids:
            write_audit_log(
                conn,
                "RECON_APPROVAL_BULK",
                f"{dto.entity_type}_{len(succeeded_ids)}",
                "BULK_APPROVE",
                ctx.username,
                new_data={
                    "entity_type": dto.entity_type,
                    "succeeded_ids": succeeded_ids,
                    "skipped_count": len(skipped),
                    "comment": dto.comment or "",
                },
                now=now,
            )

    _dispatch_multi_channel_notifications(eng, pending_notifs)
    for eid, ds_id in pending_auto_pushes:
        adapter.post_commit_after_approved(ctx, eid, ds_id, eng)

    return {
        "succeeded_ids": succeeded_ids,
        "skipped": skipped,
        "total": len(entity_ids),
    }


# ---------------------------------------------------------------------------
# 6. Worker SLA & Escalation Processor (Task 133)
# ---------------------------------------------------------------------------


def process_due_approval_slas(
    worker_id: str,
    *,
    engine: Engine | None = None,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Quét các nhiệm vụ PENDING có hạn SLA, nhắc trước hạn và xử lý quá hạn idempotent tuyệt đối.

    Mọi thông báo ``IN_APP`` / ``EMAIL`` / ``CHAT`` được gom trong transaction và phát SAU commit (DB-002).
    """
    eng = engine if engine is not None else get_recon_engine()
    now = now_utc if now_utc is not None else utc_now_naive()
    stats = {"scanned": 0, "reminded": 0, "escalated": 0, "auto_skipped": 0}
    pending_dispatches: list[dict[str, Any]] = []
    pending_auto_pushes: list[tuple[str, int, int]] = []

    with eng.begin() as conn:
        due_tasks = approval_repo.list_pending_tasks_with_sla(conn, limit=200)
        stats["scanned"] = len(due_tasks)
        if not due_tasks:
            return stats

        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_users = {u["username"] for u in users}
        active_delegations = approval_repo.list_delegations(conn, only_active=True, active_at=now)
        biz_cfg = _load_business_hours_config(conn)
        inst_rounds = [(t["instance_id"], t["round_no"]) for t in due_tasks]
        prior_map = approval_repo.list_prior_approvers_for_instances(conn, inst_rounds)

        for task in due_tasks:
            snap = task.get("policy_snapshot") or {}
            snap_steps = sorted(snap.get("steps") or [], key=lambda x: int(x["step_no"]))
            step_def = next((s for s in snap_steps if int(s["step_no"]) == int(task["step_no"])), None) or {}

            remind_before = step_def.get("remind_before_minutes")
            channels = list(step_def.get("notify_channels") or ["IN_APP"])
            escalation_action = str(step_def.get("escalation_action") or "NONE").strip().upper()
            mc_mode = str(snap.get("maker_checker_mode") or "NO_SELF_APPROVE")

            urgency = classify_sla_urgency(
                task.get("due_at"),
                now_utc=now,
                started_at=task.get("created_at"),
                remind_before_minutes=remind_before,
            )

            eff_entity = str(task["entity_type"]).strip().upper()
            eid = int(task["entity_id"])
            inst_id = int(task["instance_id"])
            adapter = get_approval_entity_adapter(eff_entity)
            link = adapter.get_link(eid)
            short_ref = adapter.format_short_ref(eid)

            prior_entries = prior_map.get((inst_id, int(task["round_no"])), [])
            prior_set: set[str] = set()
            for sno, actors in prior_entries:
                if sno < int(task["step_no"]):
                    prior_set.update(actors)

            step_like = {
                "approver_type": task["assigned_type"],
                "approver_refs": task["assigned_refs"],
            }
            details = resolve_step_approver_details(
                step_like,
                role_members_map,
                active_users,
                maker_checker_mode=mc_mode,
                submitter_username=task["submitted_by"],
                prior_approvers=prior_set,
                active_delegations=active_delegations,
                now_utc=now,
                entity_type=eff_entity,
                policy_id=int(task["policy_id"]),
                escalated_refs=list(task.get("escalated_to") or []) or None,
                escalated_type=step_def.get("escalate_to_type"),
            )
            signed_set = {str(a.get("username")) for a in (task.get("approvals") or []) if isinstance(a, dict)}
            pending_approvers = [u for u in details["eligible_approvers"] if u not in signed_set]

            # 1. Nhắc nhở trước hạn SLA (idempotent qua REMINDED_AT IS NULL)
            if task.get("reminded_at") is None and urgency["status"] == "WARNING":
                claimed_remind = approval_repo.mark_task_reminded_if_null(conn, int(task["task_id"]), now)
                if claimed_remind:
                    stats["reminded"] += 1
                    pending_dispatches.append(
                        {
                            "instance_id": inst_id,
                            "round_no": int(task["round_no"]),
                            "step_no": int(task["step_no"]),
                            "recipients": pending_approvers,
                            "channels": channels,
                            "event_type": "APPROVAL_SLA_REMINDER",
                            "title": f"Nhắc duyệt sắp quá hạn SLA — {short_ref} Cấp {task['step_no']}",
                            "message": (
                                f"Cấp {task['step_no']} ({task['step_name']}) của quy trình {task['policy_code']} "
                                f"đang ở trạng thái {urgency['label']}."
                            ),
                            "link": link,
                            "related_type": eff_entity,
                            "related_id": eid,
                        }
                    )

            # 2. Xử lý quá hạn SLA (idempotent qua ESCALATED_AT IS NULL)
            if task.get("escalated_at") is None and urgency["status"] == "BREACHED":
                if escalation_action == "NONE":
                    approval_repo.mark_task_escalated_if_null(conn, int(task["task_id"]), now)
                    continue

                if escalation_action == "WARN_ONLY":
                    claimed_esc = approval_repo.mark_task_escalated_if_null(conn, int(task["task_id"]), now)
                    if claimed_esc:
                        stats["escalated"] += 1
                        warn_recipients = sorted(set(pending_approvers) | {str(task["submitted_by"])})
                        write_audit_log(
                            conn,
                            "RECON_APPROVAL_INSTANCE",
                            inst_id,
                            "SLA_WARN_OVERDUE",
                            worker_id[:60],
                            new_data={
                                "task_id": int(task["task_id"]),
                                "step_no": int(task["step_no"]),
                                "recipients": warn_recipients,
                                "sla_label": urgency["label"],
                            },
                            now=now,
                        )
                        pending_dispatches.append(
                            {
                                "instance_id": inst_id,
                                "round_no": int(task["round_no"]),
                                "step_no": int(task["step_no"]),
                                "recipients": warn_recipients,
                                "channels": channels,
                                "event_type": "APPROVAL_SLA_ESCALATED",
                                "title": f"Quá hạn SLA phê duyệt — {short_ref} Cấp {task['step_no']}",
                                "message": (
                                    f"Cấp {task['step_no']} ({task['step_name']}) của {short_ref} "
                                    f"đã {urgency['label'].lower()}. Vui lòng xử lý sớm."
                                ),
                                "link": link,
                                "related_type": eff_entity,
                                "related_id": eid,
                            }
                        )

                elif escalation_action == "ESCALATE_TO":
                    esc_type = str(step_def.get("escalate_to_type") or "").strip().upper() or None
                    esc_refs = list(step_def.get("escalate_to_refs") or [])
                    esc_details = resolve_step_approver_details(
                        {"approver_type": esc_type or "USERS", "approver_refs": esc_refs},
                        role_members_map,
                        active_users,
                        maker_checker_mode=mc_mode,
                        submitter_username=task["submitted_by"],
                        prior_approvers=prior_set,
                        active_delegations=active_delegations,
                        now_utc=now,
                        entity_type=eff_entity,
                        policy_id=int(task["policy_id"]),
                    )
                    esc_eligible = list(esc_details["eligible_approvers"])
                    claimed_esc = approval_repo.mark_task_escalated_if_null(
                        conn,
                        int(task["task_id"]),
                        now,
                        escalated_to_json=esc_refs,
                    )
                    if claimed_esc:
                        stats["escalated"] += 1
                        write_audit_log(
                            conn,
                            "RECON_APPROVAL_INSTANCE",
                            inst_id,
                            "SLA_ESCALATE_TO",
                            worker_id[:60],
                            new_data={
                                "task_id": int(task["task_id"]),
                                "step_no": int(task["step_no"]),
                                "escalate_to_type": esc_type,
                                "escalate_to_refs": esc_refs,
                                "resolved_users": esc_eligible,
                            },
                            now=now,
                        )
                        notify_targets = sorted(set(esc_eligible) | set(pending_approvers))
                        pending_dispatches.append(
                            {
                                "instance_id": inst_id,
                                "round_no": int(task["round_no"]),
                                "step_no": int(task["step_no"]),
                                "recipients": notify_targets,
                                "channels": channels,
                                "event_type": "APPROVAL_SLA_ESCALATED",
                                "title": f"Chuyển cấp quá hạn SLA — {short_ref} Cấp {task['step_no']}",
                                "message": (
                                    f"Cấp {task['step_no']} ({task['step_name']}) của {short_ref} đã quá hạn SLA "
                                    f"và được mở quyền phê duyệt bổ sung cho {', '.join(esc_eligible or esc_refs)}."
                                ),
                                "link": link,
                                "related_type": eff_entity,
                                "related_id": eid,
                            }
                        )

                elif escalation_action == "AUTO_SKIP_IF_CLEAN":
                    task_dispatches: list[dict[str, Any]] = []
                    task_auto_pushes: list[tuple[str, int, int]] = []
                    task_escalated = 0
                    task_auto_skipped = 0
                    try:
                        with conn.begin_nested():
                            is_clean = adapter.is_clean_for_auto_skip(conn, eid)
                            claimed_esc = approval_repo.mark_task_escalated_if_null(conn, int(task["task_id"]), now)
                            if claimed_esc:
                                task_escalated = 1
                                if is_clean:
                                    skip_reason = "Tự động bỏ qua do quá hạn SLA và hồ sơ sạch lỗi hậu kiểm"
                                    approval_repo.update_step_task(
                                        conn,
                                        int(task["task_id"]),
                                        {
                                            "STATUS": "SKIPPED",
                                            "SKIP_REASON": skip_reason,
                                            "ACTED_BY": "system",
                                            "ACTED_AT": now,
                                        },
                                    )
                                    all_inst_tasks = approval_repo.list_step_tasks(conn, inst_id)
                                    round_no = int(task["round_no"])
                                    curr_step_no = int(task["step_no"])
                                    remaining_waiting = [
                                        t
                                        for t in all_inst_tasks
                                        if int(t["round_no"]) == round_no
                                        and int(t["step_no"]) > curr_step_no
                                        and t["status"] == "WAITING"
                                    ]
                                    remaining_waiting.sort(key=lambda x: (int(x["step_no"]), int(x["id"])))
                                    next_task = remaining_waiting[0] if remaining_waiting else None
                                    next_step_def = (
                                        next(
                                            (s for s in snap_steps if int(s["step_no"]) == int(next_task["step_no"])),
                                            None,
                                        )
                                        if next_task is not None
                                        else None
                                    )
                                    if next_task is not None and next_step_def is not None:
                                        next_no = int(next_task["step_no"])
                                        updated = approval_repo.update_instance(
                                            conn,
                                            inst_id,
                                            {"CURRENT_STEP_NO": next_no},
                                            expected_row_version=int(task["instance_row_version"]),
                                        )
                                        if updated == 0:
                                            raise ServiceError(
                                                ErrorCode.STALE_DATA,
                                                "Trạng thái phiên duyệt đã thay đổi đồng thời.",
                                            )
                                        next_due_at = compute_sla_due_at(
                                            now,
                                            next_step_def.get("sla_hours"),
                                            str(next_step_def.get("sla_calendar_mode") or "WALL_CLOCK"),
                                            business_cfg=biz_cfg,
                                        )
                                        approval_repo.update_step_task(
                                            conn,
                                            int(next_task["id"]),
                                            {"STATUS": "PENDING", "DUE_AT": next_due_at, "CREATED_AT": now},
                                        )
                                        next_details = resolve_step_approver_details(
                                            next_step_def,
                                            role_members_map,
                                            active_users,
                                            maker_checker_mode=mc_mode,
                                            submitter_username=task["submitted_by"],
                                            prior_approvers=prior_set,
                                            active_delegations=active_delegations,
                                            now_utc=now,
                                            entity_type=eff_entity,
                                            policy_id=int(task["policy_id"]),
                                        )
                                        task_dispatches.append(
                                            {
                                                "instance_id": inst_id,
                                                "round_no": round_no,
                                                "step_no": next_no,
                                                "recipients": next_details["eligible_approvers"],
                                                "channels": list(next_step_def.get("notify_channels") or ["IN_APP"]),
                                                "event_type": "APPROVAL_REQUESTED",
                                                "title": f"{short_ref} chờ duyệt Cấp {next_no}",
                                                "message": (
                                                    f"Cấp {curr_step_no} tự động bỏ qua do quá hạn SLA trên hồ sơ sạch lỗi. "
                                                    f"Hồ sơ chuyển tới Cấp {next_no} ({next_step_def['step_name']})."
                                                ),
                                                "link": link,
                                                "related_type": eff_entity,
                                                "related_id": eid,
                                            }
                                        )
                                    else:
                                        bundle = adapter.load_bundle(conn, eid)
                                        _, auto_push_ds_id = _finalize_instance_approval_in_tx(
                                            conn,
                                            adapter=adapter,
                                            bundle=bundle,
                                            instance_id=inst_id,
                                            post_action=snap.get("post_action") or {},
                                            actor="system",
                                            final_note=skip_reason,
                                            now=now,
                                            expected_instance_row_version=int(task["instance_row_version"]),
                                        )
                                        if auto_push_ds_id is not None:
                                            task_auto_pushes.append((eff_entity, eid, auto_push_ds_id))
                                        task_dispatches.append(
                                            {
                                                "instance_id": inst_id,
                                                "round_no": round_no,
                                                "step_no": curr_step_no,
                                                "recipients": [task["submitted_by"]],
                                                "channels": channels,
                                                "event_type": "APPROVAL_COMPLETED",
                                                "title": f"{short_ref} đã hoàn tất phê duyệt tự động",
                                                "message": f"{bundle.display_title} đã hoàn tất do {skip_reason.lower()}.",
                                                "link": link,
                                                "related_type": eff_entity,
                                                "related_id": eid,
                                            }
                                        )

                                    task_auto_skipped = 1
                                    write_audit_log(
                                        conn,
                                        "RECON_APPROVAL_INSTANCE",
                                        inst_id,
                                        "SLA_AUTO_SKIP",
                                        worker_id[:60],
                                        new_data={
                                            "task_id": int(task["task_id"]),
                                            "step_no": curr_step_no,
                                            "reason": skip_reason,
                                        },
                                        now=now,
                                    )
                                else:
                                    warn_recipients = sorted(set(pending_approvers) | {str(task["submitted_by"])})
                                    write_audit_log(
                                        conn,
                                        "RECON_APPROVAL_INSTANCE",
                                        inst_id,
                                        "SLA_AUTO_SKIP_FALLBACK_WARN",
                                        worker_id[:60],
                                        new_data={
                                            "task_id": int(task["task_id"]),
                                            "step_no": int(task["step_no"]),
                                            "recipients": warn_recipients,
                                            "reason": "Hồ sơ còn lỗi/cảnh báo hậu kiểm nên không thể tự bỏ qua.",
                                        },
                                        now=now,
                                    )
                                    task_dispatches.append(
                                        {
                                            "instance_id": inst_id,
                                            "round_no": int(task["round_no"]),
                                            "step_no": int(task["step_no"]),
                                            "recipients": warn_recipients,
                                            "channels": channels,
                                            "event_type": "APPROVAL_SLA_ESCALATED",
                                            "title": f"Quá hạn SLA phê duyệt — {short_ref} Cấp {task['step_no']}",
                                            "message": (
                                                f"Cấp {task['step_no']} ({task['step_name']}) của {short_ref} đã quá hạn SLA "
                                                f"và không thể tự bỏ qua vì hồ sơ còn cảnh báo/lỗi hậu kiểm."
                                            ),
                                            "link": link,
                                            "related_type": eff_entity,
                                            "related_id": eid,
                                        }
                                    )
                    except ServiceError as exc:
                        logger.warn(
                            "Bỏ qua auto-skip SLA do xung đột đồng thời",
                            instance_id=inst_id,
                            task_id=int(task["task_id"]),
                            code=str(exc.code),
                            error=exc.message,
                        )
                        continue

                    stats["escalated"] += task_escalated
                    stats["auto_skipped"] += task_auto_skipped
                    pending_dispatches.extend(task_dispatches)
                    pending_auto_pushes.extend(task_auto_pushes)

    _dispatch_multi_channel_notifications(eng, pending_dispatches)
    if pending_auto_pushes:
        sys_ctx = Ctx(user_id=0, username="system", full_name="Hệ thống", roles=["ADMIN"])
        for eff_entity, eid, ds_id in pending_auto_pushes:
            try:
                get_approval_entity_adapter(eff_entity).post_commit_after_approved(sys_ctx, eid, ds_id, eng)
            except Exception as exc:  # noqa: BLE001
                logger.warn("Auto-push sau SLA auto-skip thất bại", entity_type=eff_entity, entity_id=eid, error=str(exc))

    return stats
