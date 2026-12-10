"""Service Quản trị & Vận hành Hệ thống Quy trình phê duyệt nhiều cấp GĐ1 (Task 132).

Trách nhiệm:
- CRUD Quy trình & Chuỗi cấp duyệt (``list_policies``, ``get_policy_detail``,
  ``get_rule_builder_catalog``, ``save_policy_with_steps``, ``toggle_policy_active``,
  ``clone_policy``, ``delete_policy``, ``dry_run_policy``).
- Tự động tăng ``POLICY_VERSION + 1`` khi sửa quy trình đã phát sinh hồ sơ, bảo toàn
  ``POLICY_SNAPSHOT_JSON`` cho các phiên đang chạy dở.
- Vòng đời phê duyệt đa phân hệ (``submit_for_approval``, ``recall_submission``,
  ``act_on_approval_step``, ``get_entity_approval_timeline``, ``list_pending_for_user``).
- Kiểm soát quyền, toàn vẹn ``SNAPSHOT_SHA256`` và Maker–Checker / 4-Eyes tại tầng Service.
- Thông báo Chuông Topbar (``RECON_NOTIFICATION``) sau commit để tránh khóa SQLite;
  ghi ``RECON_AUDIT_LOG`` và phát Outbound Webhook ``OCR_DOC_APPROVED`` trong cùng transaction.
"""

from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, Engine

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.logging import get_logger
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.engine.approval_rules import (
    build_ocr_eval_context,
    compute_ocr_snapshot_sha256,
    describe_condition_group,
    evaluate_condition_group,
    extract_dynamic_fields_from_doc_types,
    has_condition_rules,
    lint_policy_definition,
    match_active_policy,
    resolve_step_eligible_approvers,
    simulate_policy_flow,
)
from app.repo import approval_repo
from app.repo import ocr as ocr_repo
from app.schemas.approval import (
    ENTITY_TYPE_LABELS,
    OPERATOR_LABELS,
    ApprovalActionDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.notification import notify_user
from app.services.perm import has_role, requires_menu

logger = get_logger("approval_workflow")

_SOURCE_CHANNEL_OPTIONS: list[dict[str, str]] = [
    {"value": "WEB_UI", "label": "Tải lên Web UI"},
    {"value": "WATCH_FOLDER", "label": "Watch Folder máy chủ"},
    {"value": "WEB_API", "label": "Web API Push"},
]


# ---------------------------------------------------------------------------
# Helpers nội bộ (dùng chung cho Policy CRUD & Runtime)
# ---------------------------------------------------------------------------


def _require_admin(ctx: Ctx, action_label: str) -> None:
    if not has_role(ctx, "ADMIN"):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            f"Chỉ quản trị viên (ADMIN) mới có quyền {action_label}.",
        )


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
            }
            for s in sorted(policy.get("steps") or [], key=lambda x: int(x["step_no"]))
        ],
    }


def _fire_notifications(engine: Engine, items: list[dict[str, Any]]) -> None:
    """Gửi thông báo Chuông Topbar sau khi transaction chính đã commit (tránh khóa SQLite)."""
    for item in items:
        for username in item.get("recipients") or []:
            if not username or username == "system":
                continue
            notify_user(
                engine,
                username,
                str(item["event_type"]),
                str(item["title"]),
                str(item["message"]),
                link=item.get("link"),
                related_type=item.get("related_type"),
                related_id=item.get("related_id"),
            )


def _load_ocr_entity_bundle(
    conn: Connection,
    doc_id: int,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None, dict[str, Any], dict[str, str]]:
    doc = ocr_repo.get_doc_by_id(conn, doc_id)
    if doc is None:
        raise ServiceError(ErrorCode.OCR_DOC_NOT_FOUND, f"Không tìm thấy chứng từ id={doc_id}.")
    lines = ocr_repo.get_doc_lines(conn, doc_id)
    doc_types = ocr_repo.list_doc_types(conn)
    doc_type = next((dt for dt in doc_types if dt["code"] == doc["doc_type_code"]), None)
    eval_ctx = build_ocr_eval_context(doc, doc_type, len(lines))
    field_labels = _field_labels_for_doc_types(doc_types, doc_type_codes=[doc["doc_type_code"]])
    return doc, lines, doc_type, eval_ctx, field_labels


def _try_auto_push_ocr_dataset(
    ctx: Ctx,
    doc_id: int,
    dataset_id: int | None,
    engine: Engine,
) -> tuple[int | None, str | None]:
    """Đẩy chứng từ OCR sang Dataset sau khi commit; ghi log warn nếu lỗi và trả ``(pushed_id, error_msg)``."""
    if dataset_id is None:
        return None, None
    from app.services.ocr_studio import push_ocr_doc_to_dataset

    push_res = push_ocr_doc_to_dataset(ctx, doc_id, dataset_id, engine=engine)
    if not push_res.ok:
        logger.warn(
            "Tự động đẩy chứng từ OCR sang Dataset thất bại",
            doc_id=doc_id,
            dataset_id=dataset_id,
            code=push_res.code,
            error=push_res.message,
        )
        return None, push_res.message
    return dataset_id, None


def _finalize_ocr_approval_in_tx(
    conn: Connection,
    *,
    instance_id: int,
    doc: dict[str, Any],
    lines: list[dict[str, Any]],
    doc_type: dict[str, Any] | None,
    post_action: dict[str, Any],
    actor: str,
    final_note: str | None,
    now: datetime,
    expected_instance_row_version: int | None = None,
    expected_doc_row_version: int | None = None,
) -> tuple[int, int | None]:
    """Hoàn tất duyệt ở cấp cuối trong cùng transaction: đổi APPROVED + audit + webhook.

    Trả ``(webhook_enqueued, auto_push_dataset_id_or_None)``.
    """
    doc_id = int(doc["id"])
    inst_updated = approval_repo.update_instance(
        conn,
        instance_id,
        {
            "STATUS": "APPROVED",
            "CURRENT_STEP_NO": None,
            "COMPLETED_BY": actor,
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

    doc_patch: dict[str, Any] = {
        "REVIEW_STATUS": "APPROVED",
        "APPROVAL_STATE": "APPROVED",
        "APPROVAL_INSTANCE_ID": instance_id,
        "REVIEW_NOTE": (final_note or "").strip() or doc.get("review_note") or None,
        "UPDATED_BY": actor,
        "UPDATED_AT": now,
    }
    if expected_doc_row_version is not None:
        doc_updated = ocr_repo.update_doc_review(
            conn,
            doc_id,
            doc_patch,
            expected_row_version=expected_doc_row_version,
        )
        if doc_updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Chứng từ đã được cập nhật hoặc trình duyệt đồng thời, vui lòng tải lại.",
            )
    else:
        ocr_repo.update_doc_extraction(conn, doc_id, doc_patch)
    ocr_repo.refresh_batch_counters(conn, int(doc["batch_id"]), now=now)

    refreshed = ocr_repo.get_doc_by_id(conn, doc_id)
    assert refreshed is not None
    write_audit_log(
        conn,
        "RECON_OCR_DOC",
        doc_id,
        "APPROVED",
        actor,
        old_data={"review_status": doc["review_status"], "approval_state": doc.get("approval_state")},
        new_data={"review_status": "APPROVED", "approval_state": "APPROVED", "instance_id": instance_id},
        now=now,
    )

    webhook_enqueued = 0
    if bool(post_action.get("emit_webhook", True)):
        from app.services.ocr_studio import emit_ocr_doc_approved_webhook

        webhook_enqueued = emit_ocr_doc_approved_webhook(conn, refreshed, lines, actor=actor, now=now)

    auto_push_ds_id: int | None = None
    if bool(post_action.get("auto_push_dataset", False)) and doc_type and doc_type.get("target_dataset_id"):
        auto_push_ds_id = int(doc_type["target_dataset_id"])
    return webhook_enqueued, auto_push_ds_id


def _build_tasks_for_steps(
    *,
    instance_id: int,
    round_no: int,
    steps: list[dict[str, Any]],
    eval_ctx: dict[str, Any],
    field_labels: dict[str, str],
    now: datetime,
) -> tuple[list[dict[str, Any]], int | None, dict[str, Any] | None]:
    """Sinh danh sách task cho chuỗi cấp, tự đánh dấu SKIPPED ở đầu và chọn cấp PENDING đầu tiên."""
    tasks: list[dict[str, Any]] = []
    first_pending_step_no: int | None = None
    first_pending_step_def: dict[str, Any] | None = None

    for st in sorted(steps, key=lambda x: int(x["step_no"])):
        skip_cond = st.get("skip_condition")
        is_skipped = has_condition_rules(skip_cond) and evaluate_condition_group(skip_cond, eval_ctx)
        skip_reason: str | None = None

        if is_skipped:
            status = "SKIPPED"
            skip_reason = f"Tự động bỏ qua: {describe_condition_group(skip_cond, field_labels)}"[:500]
        elif first_pending_step_no is None:
            status = "PENDING"
            first_pending_step_no = int(st["step_no"])
            first_pending_step_def = st
        else:
            status = "WAITING"

        tasks.append(
            {
                "INSTANCE_ID": int(instance_id),
                "ROUND_NO": int(round_no),
                "STEP_NO": int(st["step_no"]),
                "STEP_NAME": str(st["step_name"])[:160],
                "ASSIGNED_TYPE": str(st["approver_type"]),
                "ASSIGNED_REFS_JSON": list(st.get("approver_refs") or []),
                "APPROVAL_MODE": str(st["approval_mode"]),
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


def _get_current_pending_task(all_tasks: list[dict[str, Any]], round_no: int, step_no: int | None) -> dict[str, Any] | None:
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
    field_labels = _field_labels_for_doc_types(doc_types, doc_type_codes=scope_codes)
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
    policy["can_edit"] = has_role(ctx, "ADMIN")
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
    """Trả catalog trường điều kiện đọc động từ HEADER_SCHEMA_JSON + biến hệ thống + vai trò/người dùng."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.begin() as conn:
        ocr_repo.seed_default_doc_types_if_empty(conn)
    with eng.connect() as conn:
        doc_types = ocr_repo.list_doc_types(conn, only_active=True)
        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        recent_docs = ocr_repo.list_docs(conn, limit=50)

    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    fields = extract_dynamic_fields_from_doc_types(doc_types, doc_type_codes=doc_type_codes)
    return {
        "entity_type": eff_entity,
        "entity_types": [{"value": k, "label": v} for k, v in ENTITY_TYPE_LABELS.items()],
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
        "sample_docs": [
            {
                "id": d["id"],
                "label": f"#{d['id']} · {d['doc_type_code']} · {d['file_name']}",
                "doc_type_code": d["doc_type_code"],
                "review_status": d["review_status"],
            }
            for d in recent_docs
        ],
        "can_edit": has_role(ctx, "ADMIN"),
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
    _require_admin(ctx, "lưu cấu hình quy trình phê duyệt")
    eng = engine if engine is not None else get_recon_engine()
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
                new_data={"code": dto.code, "name": dto.name, "step_count": len(steps_payload), "is_active": dto.is_active},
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
    field_labels = _field_labels_for_doc_types(doc_types, doc_type_codes=scope_codes)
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
    _require_admin(ctx, "bật hoặc tạm ngưng quy trình phê duyệt")
    eng = engine if engine is not None else get_recon_engine()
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
    _require_admin(ctx, "nhân bản quy trình phê duyệt")
    eng = engine if engine is not None else get_recon_engine()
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
    _require_admin(ctx, "xóa quy trình phê duyệt")
    eng = engine if engine is not None else get_recon_engine()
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
    """Mô phỏng thử quy trình (Dry-run) theo chứng từ OCR thật hoặc dữ liệu giả lập."""
    eng = engine if engine is not None else get_recon_engine()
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

        roles, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        doc_types = ocr_repo.list_doc_types(conn)
        active_users = {u["username"] for u in users}

        doc_summary = ""
        if dto.doc_id is not None:
            doc, lines, doc_type, eval_ctx, field_labels = _load_ocr_entity_bundle(conn, int(dto.doc_id))
            doc_summary = f"Chứng từ #{doc['id']} · {doc['doc_type_code']} · {doc['file_name']}"
            submitter = (dto.submitter_username or doc.get("created_by") or ctx.username).strip()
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
    )
    sim["doc_summary"] = doc_summary
    sim["submitter_username"] = submitter
    sim["eval_context"] = {k: (str(v) if not isinstance(v, (bool, int, float, type(None))) else v) for k, v in eval_ctx.items()}
    return sim


# ---------------------------------------------------------------------------
# 2. Vòng đời Phê duyệt Chứng từ OCR (Runtime Engine)
# ---------------------------------------------------------------------------


def maybe_auto_submit_clean_ocr_in_tx(
    conn: Connection,
    doc_id: int,
    *,
    actor: str,
) -> tuple[int | None, list[dict[str, Any]], int | None]:
    """Tự động khởi tạo phiên trình duyệt nếu chứng từ đạt AUTO_OK sạch lỗi và khớp quy trình AUTO_ON_CLEAN_OCR.

    Chạy trong transaction sẵn có của pipeline OCR; trả ``(instance_id, pending_notifications, auto_push_ds_id)``
    để caller bắn thông báo và tự đẩy Dataset sau khi commit.
    """
    doc = ocr_repo.get_doc_by_id(conn, doc_id)
    if doc is None or doc["review_status"] != "AUTO_OK":
        return None, [], None
    if doc.get("approval_state") in ("IN_PROGRESS", "APPROVED", "REJECTED"):
        return None, [], None
    validation = doc.get("validation") or {}
    if validation.get("errors"):
        return None, [], None

    lines = ocr_repo.get_doc_lines(conn, doc_id)
    doc_types = ocr_repo.list_doc_types(conn)
    doc_type = next((dt for dt in doc_types if dt["code"] == doc["doc_type_code"]), None)
    eval_ctx = build_ocr_eval_context(doc, doc_type, len(lines))
    active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type="OCR_DOC")
    matched = match_active_policy(active_policies, "OCR_DOC", eval_ctx)
    if matched is None or matched.get("trigger_mode") != "AUTO_ON_CLEAN_OCR":
        return None, [], None

    field_labels = _field_labels_for_doc_types(doc_types, doc_type_codes=[doc["doc_type_code"]])
    submitter = actor if actor and not actor.startswith("worker:") else (doc.get("created_by") or "system")
    now = utc_now_naive()
    snapshot_sha = compute_ocr_snapshot_sha256(doc, lines)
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
            "SNAPSHOT_SHA256": snapshot_sha,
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
        eval_ctx=eval_ctx,
        field_labels=field_labels,
        now=now,
    )
    approval_repo.create_step_tasks(conn, tasks)

    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    if first_step_no is None:
        _, auto_push_ds_id = _finalize_ocr_approval_in_tx(
            conn,
            instance_id=inst_id,
            doc=doc,
            lines=lines,
            doc_type=doc_type,
            post_action=policy_snap["post_action"],
            actor="system",
            final_note="Tự động hoàn tất do tất cả các cấp duyệt đều thỏa điều kiện bỏ qua.",
            now=now,
            expected_instance_row_version=1,
            expected_doc_row_version=int(doc["row_version"]),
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
        if first_step_def is not None:
            eligible, _ = resolve_step_eligible_approvers(
                first_step_def,
                role_members_map,
                {u["username"] for u in users},
                maker_checker_mode=str(policy_snap["maker_checker_mode"]),
                submitter_username=submitter,
            )
            pending_notifs.append(
                {
                    "recipients": eligible,
                    "event_type": "APPROVAL_REQUESTED",
                    "title": f"Chứng từ #{doc_id} chờ duyệt Cấp {first_step_no}",
                    "message": f"{doc['file_name']} ({doc['doc_type_code']}) đã tự động trình theo quy trình {matched['name']}.",
                    "link": f"/ocr-documents?doc_id={doc_id}",
                    "related_type": "OCR_DOC",
                    "related_id": doc_id,
                }
            )
    return inst_id, pending_notifs, auto_push_ds_id


@service
@requires_menu("ocr_documents")
def submit_for_approval(
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    note: str | None = None,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Trình phê duyệt (hoặc trình lại vòng mới sau khi bị SENT_BACK)."""
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    if eff_entity != "OCR_DOC":
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Phân hệ '{eff_entity}' chưa hỗ trợ trình phê duyệt trong GĐ1.")

    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    doc_id = int(entity_id)

    with eng.begin() as conn:
        doc, lines, doc_type, eval_ctx, field_labels = _load_ocr_entity_bundle(conn, doc_id)
        if doc.get("approval_state") == "IN_PROGRESS":
            raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Chứng từ đang trong quy trình phê duyệt.")
        if doc["review_status"] in ("PENDING", "FAILED"):
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chỉ có thể trình phê duyệt chứng từ đã trích xuất xong.",
            )
        if doc["review_status"] in ("APPROVED", "REJECTED") and doc.get("approval_state") != "SENT_BACK":
            raise ServiceError(
                ErrorCode.APPROVAL_INVALID_STATE,
                "Chứng từ đã kết thúc duyệt, không thể trình lại.",
            )

        snapshot_sha = compute_ocr_snapshot_sha256(doc, lines)
        existing_inst = (
            approval_repo.get_instance_by_id(conn, int(doc["approval_instance_id"]))
            if doc.get("approval_instance_id")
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
                    "SNAPSHOT_SHA256": snapshot_sha,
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
            audit_action = "RESUBMIT"
        else:
            active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type=eff_entity)
            matched = match_active_policy(active_policies, eff_entity, eval_ctx)
            if matched is None:
                raise ServiceError(
                    ErrorCode.APPROVAL_POLICY_NOT_FOUND,
                    "Không có quy trình phê duyệt đang bật nào khớp với chứng từ này. Bạn có thể duyệt trực tiếp 1 bước.",
                )
            policy_snap = _policy_snapshot_payload(matched)
            round_no = 1
            inst_id = approval_repo.create_instance(
                conn,
                {
                    "ENTITY_TYPE": eff_entity,
                    "ENTITY_ID": doc_id,
                    "POLICY_ID": int(matched["id"]),
                    "POLICY_CODE": str(matched["code"]),
                    "POLICY_VERSION": int(matched["policy_version"]),
                    "POLICY_SNAPSHOT_JSON": policy_snap,
                    "ROUND_NO": round_no,
                    "CURRENT_STEP_NO": None,
                    "STATUS": "IN_PROGRESS",
                    "SNAPSHOT_SHA256": snapshot_sha,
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
            eval_ctx=eval_ctx,
            field_labels=field_labels,
            now=now,
        )
        approval_repo.create_step_tasks(conn, tasks)

        webhook_enqueued = 0
        if first_step_no is None:
            webhook_enqueued, auto_push_ds_id = _finalize_ocr_approval_in_tx(
                conn,
                instance_id=inst_id,
                doc=doc,
                lines=lines,
                doc_type=doc_type,
                post_action=policy_snap["post_action"],
                actor=ctx.username,
                final_note="Hoàn tất tự động vì toàn bộ cấp duyệt thỏa điều kiện bỏ qua.",
                now=now,
                expected_instance_row_version=inst_row_version,
                expected_doc_row_version=int(doc["row_version"]),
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
            doc_updated = ocr_repo.update_doc_review(
                conn,
                doc_id,
                {
                    "APPROVAL_INSTANCE_ID": inst_id,
                    "APPROVAL_STATE": "IN_PROGRESS",
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
                expected_row_version=int(doc["row_version"]),
            )
            if doc_updated == 0:
                raise ServiceError(
                    ErrorCode.STALE_DATA,
                    "Chứng từ đã được cập nhật hoặc trình duyệt bởi thao tác khác, vui lòng tải lại.",
                )
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                inst_id,
                audit_action,
                ctx.username,
                new_data={
                    "entity_type": eff_entity,
                    "entity_id": doc_id,
                    "policy_code": policy_snap["code"],
                    "policy_version": policy_snap["policy_version"],
                    "round_no": round_no,
                    "current_step_no": first_step_no,
                },
                now=now,
            )
            _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
            if first_step_def is not None:
                eligible, _ = resolve_step_eligible_approvers(
                    first_step_def,
                    role_members_map,
                    {u["username"] for u in users},
                    maker_checker_mode=str(policy_snap["maker_checker_mode"]),
                    submitter_username=ctx.username,
                )
                pending_notifs.append(
                    {
                        "recipients": eligible,
                        "event_type": "APPROVAL_REQUESTED",
                        "title": f"Chứng từ #{doc_id} chờ duyệt Cấp {first_step_no} (Vòng {round_no})",
                        "message": f"{ctx.username} đã trình {doc['file_name']} ({doc['doc_type_code']}) cần phê duyệt ở cấp {first_step_def['step_name']}.",
                        "link": f"/ocr-documents?doc_id={doc_id}",
                        "related_type": "OCR_DOC",
                        "related_id": doc_id,
                    }
                )

        inst_out = approval_repo.get_instance_by_id(conn, inst_id)
        all_tasks = approval_repo.list_step_tasks(conn, inst_id)

    _fire_notifications(eng, pending_notifs)
    auto_pushed_dataset_id, auto_push_error = _try_auto_push_ocr_dataset(ctx, doc_id, auto_push_ds_id, eng)

    assert inst_out is not None
    return {
        "instance": inst_out,
        "tasks": all_tasks,
        "webhook_enqueued_count": webhook_enqueued,
        "auto_pushed_dataset_id": auto_pushed_dataset_id,
        "auto_push_error": auto_push_error,
    }


@service
@requires_menu("ocr_documents")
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
        if inst["submitted_by"] != ctx.username and not has_role(ctx, "ADMIN"):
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
        if inst["entity_type"] == "OCR_DOC":
            ocr_repo.update_doc_extraction(
                conn,
                int(inst["entity_id"]),
                {
                    "APPROVAL_STATE": "NONE",
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
            )
        write_audit_log(
            conn,
            "RECON_APPROVAL_INSTANCE",
            int(instance_id),
            "RECALL",
            ctx.username,
            new_data={"entity_id": inst["entity_id"], "round_no": inst["round_no"], "note": note or ""},
            now=now,
        )
        updated_inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        assert updated_inst is not None
        return {"instance": updated_inst}


@service
@requires_menu("ocr_documents")
def act_on_approval_step(
    ctx: Ctx,
    instance_id: int,
    dto: ApprovalActionDTO,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Thực hiện quyết định ở cấp đang chờ: APPROVE | SEND_BACK | REJECT."""
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    pending_notifs: list[dict[str, Any]] = []
    auto_push_ds_id: int | None = None
    webhook_enqueued = 0

    with eng.begin() as conn:
        inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        if inst is None:
            raise ServiceError(ErrorCode.APPROVAL_INSTANCE_NOT_FOUND, f"Không tìm thấy phiên phê duyệt id={instance_id}.")
        if inst["status"] != "IN_PROGRESS" or inst["current_step_no"] is None:
            raise ServiceError(ErrorCode.APPROVAL_INVALID_STATE, "Phiên phê duyệt không còn ở trạng thái chờ xử lý.")
        if dto.row_version is not None and int(dto.row_version) != int(inst["row_version"]):
            raise ServiceError(ErrorCode.STALE_DATA, "Trạng thái phê duyệt đã thay đổi, vui lòng tải lại.")

        doc_id = int(inst["entity_id"])
        doc, lines, doc_type, eval_ctx, field_labels = _load_ocr_entity_bundle(conn, doc_id)

        # Kiểm tra toàn vẹn dữ liệu SHA-256 (chỉ chặn APPROVE để SEND_BACK/REJECT vẫn giải phóng được chứng từ)
        if dto.action == "APPROVE":
            live_sha = compute_ocr_snapshot_sha256(doc, lines)
            if live_sha != inst["snapshot_sha256"]:
                raise ServiceError(
                    ErrorCode.APPROVAL_SNAPSHOT_MISMATCH,
                    "Dữ liệu chứng từ không khớp với bản chụp lúc trình duyệt. Vui lòng trả về sửa và trình lại.",
                )

        all_tasks = approval_repo.list_step_tasks(conn, int(instance_id))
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

        _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
        active_users = {u["username"] for u in users}
        prior_approvers = _prior_approvers_in_round(all_tasks, round_no, before_step_no=curr_step_no)

        # Kiểm tra phân công gốc (trước Maker-Checker) để phân biệt NOT_ASSIGNED vs MAKER_CHECKER_VIOLATION
        assigned_pool, _ = resolve_step_eligible_approvers(
            step_def,
            role_members_map,
            active_users,
            maker_checker_mode="NONE",
        )
        if ctx.username not in assigned_pool:
            raise ServiceError(
                ErrorCode.APPROVAL_NOT_ASSIGNED,
                f"Bạn không thuộc danh sách người được phân công duyệt Cấp {curr_step_no} ({curr_task['step_name']}).",
            )

        eligible_approvers, blocked_approvers = resolve_step_eligible_approvers(
            step_def,
            role_members_map,
            active_users,
            maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
            submitter_username=inst["submitted_by"],
            prior_approvers=prior_approvers,
        )
        if ctx.username in blocked_approvers or ctx.username not in eligible_approvers:
            mode = str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE")
            if ctx.username == inst["submitted_by"]:
                msg = "Vi phạm kiểm soát Maker-Checker: người trình duyệt không được tự phê duyệt chứng từ của mình."
            elif mode == "STRICT_FOUR_EYES":
                msg = "Vi phạm kiểm soát 4 mắt (Strict Four-Eyes): bạn đã phê duyệt ở một cấp trước trong cùng vòng duyệt này."
            else:
                msg = "Bạn không đủ điều kiện kiểm soát Maker-Checker cho cấp duyệt này."
            raise ServiceError(ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION, msg)

        # Kiểm tra bắt buộc nhập lý do / ghi chú
        validation = doc.get("validation") or {}
        has_override_warn = bool(validation.get("errors") or validation.get("warnings"))
        require_override_comment = bool(policy_snap.get("require_comment_on_override", True))
        if dto.action in ("SEND_BACK", "REJECT") and not dto.comment:
            raise ServiceError(
                ErrorCode.APPROVAL_COMMENT_REQUIRED,
                "Vui lòng nhập lý do khi trả về sửa hoặc từ chối chứng từ.",
            )
        if dto.action == "APPROVE" and has_override_warn and require_override_comment and not dto.comment:
            raise ServiceError(
                ErrorCode.APPROVAL_COMMENT_REQUIRED,
                "Chứng từ đang có cảnh báo hậu kiểm, bắt buộc nhập ghi chú xác nhận trước khi phê duyệt.",
            )

        inst_row_version = int(inst["row_version"])

        # Thực thi theo hành động
        if dto.action == "APPROVE":
            existing_approvals = list(curr_task.get("approvals") or [])
            already_signed = {str(a.get("username")) for a in existing_approvals if isinstance(a, dict)}
            if ctx.username in already_signed:
                raise ServiceError(
                    ErrorCode.APPROVAL_INVALID_STATE,
                    "Bạn đã ký phê duyệt ở cấp này rồi, đang chờ người duyệt đồng thuận còn lại.",
                )
            existing_approvals.append(
                {
                    "username": ctx.username,
                    "acted_at": to_iso(now),
                    "comment": dto.comment or "",
                }
            )
            signed_set = {str(a.get("username")) for a in existing_approvals if isinstance(a, dict)}
            approval_mode = str(curr_task["approval_mode"]).upper()
            if approval_mode == "ALL":
                required_count = len(eligible_approvers)
                step_completed = set(eligible_approvers).issubset(signed_set)
            elif approval_mode == "QUORUM":
                required_count = max(1, int(step_def.get("quorum_count") or 1))
                step_completed = len(signed_set) >= required_count
            else:
                required_count = 1
                step_completed = True

            if not step_completed:
                inst_updated = approval_repo.update_instance(
                    conn,
                    int(instance_id),
                    {},
                    expected_row_version=inst_row_version,
                )
                if inst_updated == 0:
                    raise ServiceError(
                        ErrorCode.STALE_DATA,
                        "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                    )
                approval_repo.update_step_task(
                    conn,
                    curr_task["id"],
                    {
                        "APPROVALS_JSON": existing_approvals,
                        "COMMENT_TEXT": dto.comment or curr_task.get("comment_text") or None,
                    },
                )
                write_audit_log(
                    conn,
                    "RECON_APPROVAL_INSTANCE",
                    int(instance_id),
                    "APPROVE_PARTIAL",
                    ctx.username,
                    new_data={
                        "step_no": curr_step_no,
                        "signed_count": len(signed_set),
                        "required_count": required_count,
                    },
                    now=now,
                )
            else:
                # Tìm cấp WAITING tiếp theo trong vòng hiện tại (bỏ qua các cấp đã SKIPPED)
                remaining_waiting = [
                    t
                    for t in all_tasks
                    if int(t["round_no"]) == round_no
                    and int(t["step_no"]) > curr_step_no
                    and t["status"] == "WAITING"
                ]
                remaining_waiting.sort(key=lambda x: (int(x["step_no"]), int(x["id"])))
                # Lấy bản ghi WAITING mới nhất cho mỗi step_no > curr_step_no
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

                if next_pending_task is not None and next_step_def is not None:
                    next_no = int(next_pending_task["step_no"])
                    inst_updated = approval_repo.update_instance(
                        conn,
                        int(instance_id),
                        {"CURRENT_STEP_NO": next_no},
                        expected_row_version=inst_row_version,
                    )
                    if inst_updated == 0:
                        raise ServiceError(
                            ErrorCode.STALE_DATA,
                            "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                        )
                    approval_repo.update_step_task(
                        conn,
                        curr_task["id"],
                        {
                            "STATUS": "APPROVED",
                            "APPROVALS_JSON": existing_approvals,
                            "ACTED_BY": ctx.username,
                            "ACTED_AT": now,
                            "COMMENT_TEXT": dto.comment,
                        },
                    )
                    approval_repo.update_step_task(conn, next_pending_task["id"], {"STATUS": "PENDING"})
                    write_audit_log(
                        conn,
                        "RECON_APPROVAL_INSTANCE",
                        int(instance_id),
                        "APPROVE_STEP",
                        ctx.username,
                        new_data={"step_no": curr_step_no, "next_step_no": next_no, "round_no": round_no},
                        now=now,
                    )
                    new_prior = set(prior_approvers) | signed_set
                    next_eligible, _ = resolve_step_eligible_approvers(
                        next_step_def,
                        role_members_map,
                        active_users,
                        maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                        submitter_username=inst["submitted_by"],
                        prior_approvers=new_prior,
                    )
                    pending_notifs.append(
                        {
                            "recipients": next_eligible,
                            "event_type": "APPROVAL_REQUESTED",
                            "title": f"Chứng từ #{doc_id} chờ duyệt Cấp {next_no}",
                            "message": f"{ctx.username} đã duyệt Cấp {curr_step_no}. Hồ sơ {doc['file_name']} chuyển tới Cấp {next_no} ({next_step_def['step_name']}).",
                            "link": f"/ocr-documents?doc_id={doc_id}",
                            "related_type": "OCR_DOC",
                            "related_id": doc_id,
                        }
                    )
                else:
                    # Cấp cần duyệt cuối cùng đã hoàn tất! Cập nhật instance với optimistic lock trước để rollback nếu xung đột
                    webhook_enqueued, auto_push_ds_id = _finalize_ocr_approval_in_tx(
                        conn,
                        instance_id=int(instance_id),
                        doc=doc,
                        lines=lines,
                        doc_type=doc_type,
                        post_action=policy_snap.get("post_action") or {},
                        actor=ctx.username,
                        final_note=dto.comment,
                        now=now,
                        expected_instance_row_version=inst_row_version,
                    )
                    approval_repo.update_step_task(
                        conn,
                        curr_task["id"],
                        {
                            "STATUS": "APPROVED",
                            "APPROVALS_JSON": existing_approvals,
                            "ACTED_BY": ctx.username,
                            "ACTED_AT": now,
                            "COMMENT_TEXT": dto.comment,
                        },
                    )
                    write_audit_log(
                        conn,
                        "RECON_APPROVAL_INSTANCE",
                        int(instance_id),
                        "COMPLETE",
                        ctx.username,
                        new_data={"step_no": curr_step_no, "round_no": round_no, "webhook_enqueued": webhook_enqueued},
                        now=now,
                    )
                    pending_notifs.append(
                        {
                            "recipients": [inst["submitted_by"]],
                            "event_type": "APPROVAL_COMPLETED",
                            "title": f"Chứng từ #{doc_id} đã được phê duyệt hoàn tất",
                            "message": f"Chứng từ {doc['file_name']} đã vượt qua cấp duyệt cuối cùng bởi {ctx.username}.",
                            "link": f"/ocr-documents?doc_id={doc_id}",
                            "related_type": "OCR_DOC",
                            "related_id": doc_id,
                        }
                    )

        elif dto.action == "SEND_BACK":
            send_back_target = str(step_def.get("send_back_target") or "SUBMITTER")
            # Tìm cấp APPROVED liền trước trong cùng vòng nếu target == PREVIOUS_STEP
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
                    int(instance_id),
                    {"CURRENT_STEP_NO": prev_approved_step_no, "FINAL_NOTE": dto.comment},
                    expected_row_version=inst_row_version,
                )
                if inst_updated == 0:
                    raise ServiceError(
                        ErrorCode.STALE_DATA,
                        "Trạng thái phê duyệt đã thay đổi đồng thời, vui lòng tải lại trước khi thao tác.",
                    )
                approval_repo.update_step_task(
                    conn,
                    curr_task["id"],
                    {
                        "STATUS": "SENT_BACK",
                        "ACTED_BY": ctx.username,
                        "ACTED_AT": now,
                        "COMMENT_TEXT": dto.comment,
                    },
                )
                for wt in all_tasks:
                    if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                        approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})

                # Lùi về cấp liền trước trong cùng vòng (tạo lại chuỗi task từ prev_approved_step_no..N)
                steps_to_reopen = [s for s in snap_steps if int(s["step_no"]) >= prev_approved_step_no]
                reopen_tasks, reopen_first_no, reopen_first_def = _build_tasks_for_steps(
                    instance_id=int(instance_id),
                    round_no=round_no,
                    steps=steps_to_reopen,
                    eval_ctx=eval_ctx,
                    field_labels=field_labels,
                    now=now,
                )
                # Đảm bảo prev_approved_step_no luôn mở PENDING
                for rt in reopen_tasks:
                    if int(rt["STEP_NO"]) == prev_approved_step_no:
                        rt["STATUS"] = "PENDING"
                        rt["SKIP_REASON"] = None
                approval_repo.create_step_tasks(conn, reopen_tasks)
                write_audit_log(
                    conn,
                    "RECON_APPROVAL_INSTANCE",
                    int(instance_id),
                    "SEND_BACK_PREVIOUS_STEP",
                    ctx.username,
                    new_data={
                        "from_step_no": curr_step_no,
                        "to_step_no": prev_approved_step_no,
                        "round_no": round_no,
                        "comment": dto.comment,
                    },
                    now=now,
                )
                prev_step_def = next(
                    (s for s in snap_steps if int(s["step_no"]) == prev_approved_step_no),
                    reopen_first_def,
                )
                if prev_step_def is not None:
                    prev_prior_approvers = _prior_approvers_in_round(
                        all_tasks, round_no, before_step_no=prev_approved_step_no
                    )
                    prev_eligible, _ = resolve_step_eligible_approvers(
                        prev_step_def,
                        role_members_map,
                        active_users,
                        maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                        submitter_username=inst["submitted_by"],
                        prior_approvers=prev_prior_approvers,
                    )
                    pending_notifs.append(
                        {
                            "recipients": prev_eligible,
                            "event_type": "APPROVAL_SENT_BACK",
                            "title": f"Chứng từ #{doc_id} được trả về Cấp {prev_approved_step_no}",
                            "message": f"{ctx.username} (Cấp {curr_step_no}) trả về kiểm tra lại: {dto.comment}",
                            "link": f"/ocr-documents?doc_id={doc_id}",
                            "related_type": "OCR_DOC",
                            "related_id": doc_id,
                        }
                    )
            else:
                # Trả về Người trình ban đầu -> mở khóa chứng từ để sửa OCR rồi trình lại vòng N+1
                inst_updated = approval_repo.update_instance(
                    conn,
                    int(instance_id),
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
                approval_repo.update_step_task(
                    conn,
                    curr_task["id"],
                    {
                        "STATUS": "SENT_BACK",
                        "ACTED_BY": ctx.username,
                        "ACTED_AT": now,
                        "COMMENT_TEXT": dto.comment,
                    },
                )
                for wt in all_tasks:
                    if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                        approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})
                ocr_repo.update_doc_extraction(
                    conn,
                    doc_id,
                    {
                        "APPROVAL_STATE": "SENT_BACK",
                        "REVIEW_STATUS": "NEEDS_REVIEW",
                        "REVIEW_NOTE": dto.comment,
                        "UPDATED_BY": ctx.username,
                        "UPDATED_AT": now,
                    },
                )
                ocr_repo.refresh_batch_counters(conn, int(doc["batch_id"]), now=now)
                write_audit_log(
                    conn,
                    "RECON_APPROVAL_INSTANCE",
                    int(instance_id),
                    "SEND_BACK_SUBMITTER",
                    ctx.username,
                    new_data={"from_step_no": curr_step_no, "round_no": round_no, "comment": dto.comment},
                    now=now,
                )
                pending_notifs.append(
                    {
                        "recipients": [inst["submitted_by"]],
                        "event_type": "APPROVAL_SENT_BACK",
                        "title": f"Chứng từ #{doc_id} bị trả về sửa",
                        "message": f"{ctx.username} (Cấp {curr_step_no}) yêu cầu bổ sung/sửa: {dto.comment}",
                        "link": f"/ocr-documents?doc_id={doc_id}",
                        "related_type": "OCR_DOC",
                        "related_id": doc_id,
                    }
                )

        elif dto.action == "REJECT":
            inst_updated = approval_repo.update_instance(
                conn,
                int(instance_id),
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
            approval_repo.update_step_task(
                conn,
                curr_task["id"],
                {
                    "STATUS": "REJECTED",
                    "ACTED_BY": ctx.username,
                    "ACTED_AT": now,
                    "COMMENT_TEXT": dto.comment,
                },
            )
            for wt in all_tasks:
                if int(wt["round_no"]) == round_no and int(wt["step_no"]) > curr_step_no and wt["status"] == "WAITING":
                    approval_repo.update_step_task(conn, wt["id"], {"STATUS": "CANCELLED"})
            ocr_repo.update_doc_extraction(
                conn,
                doc_id,
                {
                    "REVIEW_STATUS": "REJECTED",
                    "APPROVAL_STATE": "REJECTED",
                    "REVIEW_NOTE": dto.comment,
                    "UPDATED_BY": ctx.username,
                    "UPDATED_AT": now,
                },
            )
            ocr_repo.refresh_batch_counters(conn, int(doc["batch_id"]), now=now)
            write_audit_log(
                conn,
                "RECON_OCR_DOC",
                doc_id,
                "REJECTED",
                ctx.username,
                old_data={"review_status": doc["review_status"]},
                new_data={"review_status": "REJECTED", "instance_id": int(instance_id), "comment": dto.comment},
                now=now,
            )
            write_audit_log(
                conn,
                "RECON_APPROVAL_INSTANCE",
                int(instance_id),
                "REJECT",
                ctx.username,
                new_data={"step_no": curr_step_no, "round_no": round_no, "comment": dto.comment},
                now=now,
            )
            pending_notifs.append(
                {
                    "recipients": [inst["submitted_by"]],
                    "event_type": "APPROVAL_REJECTED",
                    "title": f"Chứng từ #{doc_id} bị từ chối phê duyệt",
                    "message": f"{ctx.username} (Cấp {curr_step_no}) đã từ chối {doc['file_name']}: {dto.comment}",
                    "link": f"/ocr-documents?doc_id={doc_id}",
                    "related_type": "OCR_DOC",
                    "related_id": doc_id,
                }
            )

        updated_inst = approval_repo.get_instance_by_id(conn, int(instance_id))
        updated_tasks = approval_repo.list_step_tasks(conn, int(instance_id))

    _fire_notifications(eng, pending_notifs)
    auto_pushed_dataset_id, auto_push_error = _try_auto_push_ocr_dataset(ctx, doc_id, auto_push_ds_id, eng)

    assert updated_inst is not None
    return {
        "instance": updated_inst,
        "tasks": updated_tasks,
        "webhook_enqueued_count": webhook_enqueued,
        "auto_pushed_dataset_id": auto_pushed_dataset_id,
        "auto_push_error": auto_push_error,
    }


def build_entity_approval_timeline_in_conn(
    conn: Connection,
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    preloaded_doc: dict[str, Any] | None = None,
    preloaded_lines: list[dict[str, Any]] | None = None,
    preloaded_doc_type: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dựng đầy đủ timeline, bước hiện tại và cờ quyền thao tác của ``ctx`` trên 1 connection sẵn có."""
    eff_entity = (entity_type or "OCR_DOC").strip().upper()
    if preloaded_doc is not None:
        doc = preloaded_doc
        lines = preloaded_lines if preloaded_lines is not None else ocr_repo.get_doc_lines(conn, int(entity_id))
        doc_type = (
            preloaded_doc_type
            if preloaded_doc_type is not None
            else ocr_repo.get_doc_type_by_code(conn, doc["doc_type_code"])
        )
        eval_ctx = build_ocr_eval_context(doc, doc_type, len(lines))
        field_labels = _field_labels_for_doc_types(
            [doc_type] if doc_type is not None else [],
            doc_type_codes=[str(doc.get("doc_type_code") or "")],
        )
    else:
        doc, lines, doc_type, eval_ctx, field_labels = _load_ocr_entity_bundle(conn, int(entity_id))

    inst = (
        approval_repo.get_instance_by_id(conn, int(doc["approval_instance_id"]))
        if doc.get("approval_instance_id")
        else approval_repo.get_latest_instance_for_entity(conn, eff_entity, int(entity_id))
    )
    all_tasks = approval_repo.list_step_tasks(conn, int(inst["id"])) if inst is not None else []
    curr_round_tasks = _latest_round_tasks_by_step(all_tasks, int(inst["round_no"])) if inst is not None else []

    _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
    active_users = {u["username"] for u in users}

    # Tính quy trình khớp (khi chưa trình hoặc phiên cũ đã bị hủy)
    matched_policy: dict[str, Any] | None = None
    if inst is None or inst["status"] == "CANCELLED":
        active_policies = approval_repo.list_active_policies_with_steps(conn, entity_type=eff_entity)
        matched_policy = match_active_policy(active_policies, eff_entity, eval_ctx)

    # Xác định quyền thao tác theo trạng thái hiện tại
    approval_state = str(doc.get("approval_state") or "NONE")
    is_locked_for_edit = approval_state in ("IN_PROGRESS", "APPROVED")
    can_submit = False
    submit_label = "Trình phê duyệt"
    can_recall = False
    can_act_current_step = False
    maker_checker_blocked_reason = ""
    current_step_no: int | None = None
    current_step_name = ""
    require_comment_on_approve = False

    validation = doc.get("validation") or {}
    has_override_warn = bool(validation.get("errors") or validation.get("warnings"))

    if inst is not None and inst["status"] == "IN_PROGRESS":
        round_no = int(inst["round_no"])
        current_step_no = inst["current_step_no"]
        curr_task = _get_current_pending_task(all_tasks, round_no, current_step_no)
        policy_snap = inst["policy_snapshot"]
        snap_steps = policy_snap.get("steps") or []
        step_def = next((s for s in snap_steps if int(s["step_no"]) == current_step_no), None)
        if curr_task is not None:
            current_step_name = str(curr_task["step_name"])

        # Kiểm tra có thể thu hồi hay không
        round_tasks = [t for t in all_tasks if int(t["round_no"]) == round_no]
        already_acted = any(
            t["status"] in ("APPROVED", "SENT_BACK", "REJECTED")
            or (t["status"] == "PENDING" and bool(t.get("approvals")))
            for t in round_tasks
        )
        if not already_acted and (inst["submitted_by"] == ctx.username or has_role(ctx, "ADMIN")):
            can_recall = True

        # Kiểm tra quyền duyệt cấp hiện tại
        if curr_task is not None and step_def is not None:
            prior_approvers = _prior_approvers_in_round(all_tasks, round_no, before_step_no=current_step_no)
            eligible, blocked = resolve_step_eligible_approvers(
                step_def,
                role_members_map,
                active_users,
                maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                submitter_username=inst["submitted_by"],
                prior_approvers=prior_approvers,
            )
            signed_set = {
                str(a.get("username")) for a in (curr_task.get("approvals") or []) if isinstance(a, dict)
            }
            if ctx.username in eligible and ctx.username not in signed_set:
                can_act_current_step = True
            elif ctx.username in blocked:
                if ctx.username == inst["submitted_by"]:
                    maker_checker_blocked_reason = "Người trình không được tự duyệt chứng từ của mình (Maker-Checker)."
                else:
                    maker_checker_blocked_reason = "Bạn đã duyệt ở cấp trước trong cùng vòng duyệt này (4-Eyes)."
            elif ctx.username in signed_set:
                maker_checker_blocked_reason = "Bạn đã xác nhận ở cấp này, đang chờ người duyệt đồng thuận còn lại."

            if has_override_warn and bool(policy_snap.get("require_comment_on_override", True)):
                require_comment_on_approve = True

            # Đính kèm required_count và danh sách người đang chờ duyệt cho từng task vòng hiện tại
            for ct in curr_round_tasks:
                st_d = next((s for s in snap_steps if int(s["step_no"]) == int(ct["step_no"])), None)
                if st_d is not None:
                    st_elig, _ = resolve_step_eligible_approvers(
                        st_d,
                        role_members_map,
                        active_users,
                        maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                        submitter_username=inst["submitted_by"],
                        prior_approvers=prior_approvers if int(ct["step_no"]) == current_step_no else set(),
                    )
                    ct_signed = {
                        str(a.get("username")) for a in (ct.get("approvals") or []) if isinstance(a, dict)
                    }
                    ct["eligible_approvers"] = st_elig
                    ct["pending_approvers"] = [u for u in st_elig if u not in ct_signed]
                    ct_mode = str(ct.get("approval_mode") or "ANY_ONE").upper()
                    if ct_mode == "QUORUM":
                        ct["required_approvers_count"] = max(1, int(st_d.get("quorum_count") or 1))
                    else:
                        ct["required_approvers_count"] = len(st_elig)
    elif inst is not None and inst["status"] == "SENT_BACK":
        can_submit = doc["review_status"] not in ("PENDING", "FAILED")
        submit_label = f"Trình lại vòng {int(inst['round_no']) + 1}"
    elif matched_policy is not None and doc["review_status"] in ("AUTO_OK", "NEEDS_REVIEW"):
        can_submit = True
        submit_label = "Trình phê duyệt"

    # Danh sách tổng hợp số người yêu cầu khi chế độ ALL / QUORUM cho các task trong vòng hiện tại
    if inst is not None and inst["status"] != "IN_PROGRESS":
        policy_snap = inst["policy_snapshot"]
        snap_steps = policy_snap.get("steps") or []
        for ct in curr_round_tasks:
            st_d = next((s for s in snap_steps if int(s["step_no"]) == int(ct["step_no"])), None)
            if st_d is not None:
                st_elig, _ = resolve_step_eligible_approvers(
                    st_d,
                    role_members_map,
                    active_users,
                    maker_checker_mode=str(policy_snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                    submitter_username=inst["submitted_by"],
                )
                ct["eligible_approvers"] = st_elig
                ct_mode = str(ct.get("approval_mode") or "ANY_ONE").upper()
                if ct_mode == "QUORUM":
                    ct["required_approvers_count"] = max(1, int(st_d.get("quorum_count") or 1))
                else:
                    ct["required_approvers_count"] = len(st_elig)

    # Dựng xem trước sơ đồ quy trình sẽ áp dụng nếu chứng từ chưa có phiên duyệt đang chạy
    matched_policy_preview: dict[str, Any] | None = None
    if matched_policy is not None:
        sim_preview = simulate_policy_flow(
            matched_policy,
            list(matched_policy.get("steps") or []),
            eval_ctx,
            submitter_username=ctx.username,
            role_members_map=role_members_map,
            active_users=active_users,
            field_labels=field_labels,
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
                        + (f" · {inst['final_note']}" if inst.get("final_note") and inst["status"] == "IN_PROGRESS" else "")
                    ),
                }
            )
        for t in all_tasks:
            r_no = int(t["round_no"])
            s_no = int(t["step_no"])
            s_name = str(t["step_name"])
            t_status = str(t["status"]).upper()
            t_approvals = [a for a in (t.get("approvals") or []) if isinstance(a, dict)]

            if t_status == "SKIPPED":
                track_log.append(
                    {
                        "timestamp": t.get("created_at") or inst.get("submitted_at") or "",
                        "round_no": r_no,
                        "event_type": "SKIPPED",
                        "step_no": s_no,
                        "step_name": s_name,
                        "actor": "Hệ thống",
                        "detail": str(t.get("skip_reason") or "Thỏa điều kiện tự động bỏ qua"),
                    }
                )
            elif t_status == "PENDING":
                # Ghi từng chữ ký lẻ đã có trong chế độ ALL/QUORUM
                for entry in t_approvals:
                    track_log.append(
                        {
                            "timestamp": str(entry.get("acted_at") or t.get("created_at") or ""),
                            "round_no": r_no,
                            "event_type": "APPROVED_PARTIAL",
                            "step_no": s_no,
                            "step_name": s_name,
                            "actor": str(entry.get("username") or "—"),
                            "detail": str(entry.get("comment") or "Đã ký đồng thuận, đang chờ người duyệt còn lại"),
                        }
                    )
                pending_names = ", ".join(t.get("pending_approvers") or t.get("eligible_approvers") or t.get("assigned_refs") or [])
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
                        track_log.append(
                            {
                                "timestamp": str(entry.get("acted_at") or t.get("acted_at") or ""),
                                "round_no": r_no,
                                "event_type": "APPROVED",
                                "step_no": s_no,
                                "step_name": s_name,
                                "actor": str(entry.get("username") or t.get("acted_by") or "—"),
                                "detail": str(entry.get("comment") or "Đã phê duyệt"),
                            }
                        )
                else:
                    track_log.append(
                        {
                            "timestamp": t.get("acted_at") or t.get("created_at") or "",
                            "round_no": r_no,
                            "event_type": "APPROVED",
                            "step_no": s_no,
                            "step_name": s_name,
                            "actor": str(t.get("acted_by") or "—"),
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
                        "actor": str(t.get("acted_by") or "—"),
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
                    "detail": str(inst.get("final_note") or "Chứng từ đã vượt qua tất cả các cấp duyệt"),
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
        "track_log": track_log,
        "matched_policy": matched_policy_preview,
        "has_matching_policy": matched_policy is not None or (inst is not None and inst["status"] != "CANCELLED"),
        "is_locked_for_edit": is_locked_for_edit,
        "can_submit": can_submit,
        "submit_label": submit_label,
        "can_recall": can_recall,
        "can_act_current_step": can_act_current_step,
        "maker_checker_blocked_reason": maker_checker_blocked_reason,
        "current_step_no": current_step_no,
        "current_step_name": current_step_name,
        "require_comment_on_approve": require_comment_on_approve,
        "direct_approve_allowed": (
            matched_policy is None
            and (inst is None or inst["status"] == "CANCELLED")
            and doc["review_status"] in ("AUTO_OK", "NEEDS_REVIEW")
        ),
    }


@service
@requires_menu("ocr_documents")
def get_entity_approval_timeline(
    ctx: Ctx,
    entity_type: str,
    entity_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return build_entity_approval_timeline_in_conn(conn, ctx, entity_type, int(entity_id))


def list_pending_entity_ids_for_user_in_conn(
    conn: Connection,
    ctx: Ctx,
    *,
    entity_type: str = "OCR_DOC",
) -> list[dict[str, Any]]:
    """Lọc các nhiệm vụ PENDING thực sự hợp lệ cho ``ctx.username`` trong 3 query cố định (0 N+1)."""
    rows = approval_repo.list_pending_tasks_with_instances(conn, entity_type=entity_type)
    if not rows:
        return []
    _, users, role_members_map = approval_repo.get_active_roles_and_users_map(conn)
    active_users = {u["username"] for u in users}
    inst_rounds = [(r["instance_id"], r["round_no"]) for r in rows]
    prior_map = approval_repo.list_prior_approvers_for_instances(conn, inst_rounds)

    matched: list[dict[str, Any]] = []
    for r in rows:
        step_like = {
            "approver_type": r["assigned_type"],
            "approver_refs": r["assigned_refs"],
        }
        prior_entries = prior_map.get((r["instance_id"], r["round_no"]), [])
        prior_set: set[str] = set()
        for sno, actors in prior_entries:
            if sno < int(r["step_no"]):
                prior_set.update(actors)
        eligible, _ = resolve_step_eligible_approvers(
            step_like,
            role_members_map,
            active_users,
            maker_checker_mode=r["maker_checker_mode"],
            submitter_username=r["submitted_by"],
            prior_approvers=prior_set,
        )
        signed_set = {str(a.get("username")) for a in (r.get("approvals") or []) if isinstance(a, dict)}
        if ctx.username in eligible and ctx.username not in signed_set:
            matched.append(r)
    return matched


@service
@requires_menu("ocr_documents")
def list_pending_for_user(
    ctx: Ctx,
    *,
    entity_type: str | None = "OCR_DOC",
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Trả danh sách các hồ sơ đang chờ chính ``ctx.username`` phê duyệt (đã áp dụng Maker-Checker)."""
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        return list_pending_entity_ids_for_user_in_conn(conn, ctx, entity_type=entity_type or "OCR_DOC")
