"""Repository SQLAlchemy Core cho Hệ thống Quy trình phê duyệt nhiều cấp (Task 132–133).

Hỗ trợ song song SQLite và Oracle (dùng ``pk_from_insert``, ``chunked_ints``,
``utc_now_naive()`` và truy vấn tập hợp chống N+1).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, and_, case, delete, func, or_, select

from app.core.time import to_iso, utc_now_naive
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_approval_delegation,
    recon_approval_instance,
    recon_approval_notif_log,
    recon_approval_policy,
    recon_approval_policy_step,
    recon_approval_step_task,
    recon_issue,
    recon_role,
    recon_user,
    recon_user_role,
)

# ---------------------------------------------------------------------------
# JSON Text helpers (tương thích cột Text trên SQLite & CLOB trên Oracle)
# ---------------------------------------------------------------------------


def _parse_json_list(raw: Any, *, default: list[str] | None = None) -> list[str]:
    if raw is None:
        return list(default) if default is not None else []
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x or "").strip()]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return list(default) if default is not None else []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x or "").strip()]
        except ValueError:
            return [p.strip() for p in text.split(",") if p.strip()]
    return list(default) if default is not None else []


def _dump_json_list(values: Sequence[str] | str | None) -> str | None:
    if values is None:
        return None
    if isinstance(values, str):
        return values
    cleaned = [str(x).strip() for x in values if str(x or "").strip()]
    return json.dumps(cleaned, ensure_ascii=False)


def _row_val(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except KeyError:
        return default


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def serialize_policy_step(row: Any) -> dict[str, Any]:
    sla_hours = _row_val(row, "SLA_HOURS")
    remind_before = _row_val(row, "REMIND_BEFORE_MINUTES")
    esc_type = _row_val(row, "ESCALATE_TO_TYPE")
    return {
        "id": int(row["ID"]),
        "policy_id": int(row["POLICY_ID"]),
        "step_no": int(row["STEP_NO"]),
        "step_name": str(row["STEP_NAME"]),
        "approver_type": str(row["APPROVER_TYPE"]),
        "approver_refs": list(row["APPROVER_REFS_JSON"] or []),
        "approval_mode": str(row["APPROVAL_MODE"]),
        "quorum_count": int(row["QUORUM_COUNT"]) if row["QUORUM_COUNT"] is not None else None,
        "skip_condition": row["SKIP_CONDITION_JSON"] if isinstance(row["SKIP_CONDITION_JSON"], dict) else None,
        "send_back_target": str(row["SEND_BACK_TARGET"]),
        "allow_bulk": str(_row_val(row, "ALLOW_BULK", "N") or "N").upper() == "Y",
        "sla_hours": int(sla_hours) if sla_hours is not None else None,
        "sla_calendar_mode": str(_row_val(row, "SLA_CALENDAR_MODE", "WALL_CLOCK") or "WALL_CLOCK"),
        "remind_before_minutes": int(remind_before) if remind_before is not None else None,
        "notify_channels": _parse_json_list(_row_val(row, "NOTIFY_CHANNELS_JSON"), default=["IN_APP"]),
        "escalation_action": str(_row_val(row, "ESCALATION_ACTION", "NONE") or "NONE"),
        "escalate_to_type": str(esc_type) if esc_type else None,
        "escalate_to_refs": _parse_json_list(_row_val(row, "ESCALATE_TO_REFS_JSON"), default=[]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
    }


def serialize_policy(
    row: Any,
    *,
    step_count: int | None = None,
    active_instance_count: int | None = None,
    total_instance_count: int | None = None,
    steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    scope = row["SCOPE_FILTER_JSON"] if isinstance(row["SCOPE_FILTER_JSON"], dict) else {}
    post_action = row["POST_ACTION_JSON"] if isinstance(row["POST_ACTION_JSON"], dict) else {}
    cond = row["CONDITION_RULES_JSON"] if isinstance(row["CONDITION_RULES_JSON"], dict) else None
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"] or "",
        "entity_type": str(row["ENTITY_TYPE"]),
        "scope_filter": {
            "doc_type_codes": list(scope.get("doc_type_codes") or []),
            "source_channels": list(scope.get("source_channels") or []),
        },
        "trigger_mode": str(row["TRIGGER_MODE"]),
        "condition_rules": cond,
        "priority": int(row["PRIORITY"]),
        "maker_checker_mode": str(row["MAKER_CHECKER_MODE"]),
        "require_comment_on_override": str(row["REQUIRE_COMMENT_ON_OVERRIDE"]).upper() == "Y",
        "post_action": {
            "emit_webhook": bool(post_action.get("emit_webhook", True)),
            "auto_push_dataset": bool(post_action.get("auto_push_dataset", False)),
        },
        "policy_version": int(row["POLICY_VERSION"]),
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"]),
    }
    if step_count is not None:
        out["step_count"] = int(step_count)
    elif steps is not None:
        out["step_count"] = len(steps)
    if active_instance_count is not None:
        out["active_instance_count"] = int(active_instance_count)
    if total_instance_count is not None:
        out["total_instance_count"] = int(total_instance_count)
    if steps is not None:
        out["steps"] = steps
    return out


def serialize_instance(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "entity_type": str(row["ENTITY_TYPE"]),
        "entity_id": int(row["ENTITY_ID"]),
        "policy_id": int(row["POLICY_ID"]),
        "policy_code": str(row["POLICY_CODE"]),
        "policy_version": int(row["POLICY_VERSION"]),
        "policy_snapshot": row["POLICY_SNAPSHOT_JSON"] if isinstance(row["POLICY_SNAPSHOT_JSON"], dict) else {},
        "round_no": int(row["ROUND_NO"]),
        "current_step_no": int(row["CURRENT_STEP_NO"]) if row["CURRENT_STEP_NO"] is not None else None,
        "status": str(row["STATUS"]),
        "snapshot_sha256": str(row["SNAPSHOT_SHA256"]),
        "submitted_by": str(row["SUBMITTED_BY"]),
        "submitted_at": to_iso(row["SUBMITTED_AT"]),
        "completed_by": row["COMPLETED_BY"] or "",
        "completed_at": to_iso(row["COMPLETED_AT"]),
        "final_note": row["FINAL_NOTE"] or "",
        "row_version": int(row["ROW_VERSION"]),
    }


def serialize_step_task(row: Any) -> dict[str, Any]:
    approvals = row["APPROVALS_JSON"] if isinstance(row["APPROVALS_JSON"], list) else []
    quorum_req = _row_val(row, "QUORUM_REQUIRED")
    del_from_uid = _row_val(row, "DELEGATED_FROM_USER_ID")
    return {
        "id": int(row["ID"]),
        "instance_id": int(row["INSTANCE_ID"]),
        "round_no": int(row["ROUND_NO"]),
        "step_no": int(row["STEP_NO"]),
        "step_name": str(row["STEP_NAME"]),
        "assigned_type": str(row["ASSIGNED_TYPE"]),
        "assigned_refs": list(row["ASSIGNED_REFS_JSON"] or []),
        "approval_mode": str(row["APPROVAL_MODE"]),
        "quorum_required": int(quorum_req) if quorum_req is not None else None,
        "allow_bulk": str(_row_val(row, "ALLOW_BULK", "N") or "N").upper() == "Y",
        "due_at": to_iso(_row_val(row, "DUE_AT")),
        "reminded_at": to_iso(_row_val(row, "REMINDED_AT")),
        "escalated_at": to_iso(_row_val(row, "ESCALATED_AT")),
        "escalated_to": _parse_json_list(_row_val(row, "ESCALATED_TO_JSON"), default=[]),
        "delegated_from_user_id": int(del_from_uid) if del_from_uid is not None else None,
        "status": str(row["STATUS"]),
        "skip_reason": row["SKIP_REASON"] or "",
        "approvals": approvals,
        "acted_by": row["ACTED_BY"] or "",
        "acted_at": to_iso(row["ACTED_AT"]),
        "comment_text": row["COMMENT_TEXT"] or "",
        "created_at": to_iso(row["CREATED_AT"]),
    }


# ---------------------------------------------------------------------------
# RECON_APPROVAL_POLICY & RECON_APPROVAL_POLICY_STEP
# ---------------------------------------------------------------------------


def list_policies(
    conn: Connection,
    *,
    entity_type: str | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê quy trình kèm số cấp và số hồ sơ đang chạy (3 query cố định, 0 N+1)."""
    stmt = select(recon_approval_policy).order_by(
        recon_approval_policy.c.IS_ACTIVE.desc(),
        recon_approval_policy.c.PRIORITY.asc(),
        recon_approval_policy.c.ID.asc(),
    )
    if entity_type and entity_type.strip().upper() != "ALL":
        stmt = stmt.where(recon_approval_policy.c.ENTITY_TYPE == entity_type.strip().upper())
    if is_active is not None:
        stmt = stmt.where(recon_approval_policy.c.IS_ACTIVE == ("Y" if is_active else "N"))
    if search and search.strip():
        pat = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(recon_approval_policy.c.CODE).like(pat),
                func.lower(recon_approval_policy.c.NAME).like(pat),
                func.lower(func.coalesce(recon_approval_policy.c.DESCRIPTION, "")).like(pat),
            )
        )
    rows = conn.execute(stmt).mappings().fetchall()
    if not rows:
        return []

    policy_ids = [int(r["ID"]) for r in rows]
    step_counts: dict[int, int] = {}
    active_inst_counts: dict[int, int] = {}
    total_inst_counts: dict[int, int] = {}
    for chunk in chunked_ints(policy_ids):
        for pid, cnt in conn.execute(
            select(recon_approval_policy_step.c.POLICY_ID, func.count(recon_approval_policy_step.c.ID))
            .where(recon_approval_policy_step.c.POLICY_ID.in_(chunk))
            .group_by(recon_approval_policy_step.c.POLICY_ID)
        ).fetchall():
            step_counts[int(pid)] = int(cnt or 0)
        inst_counts_rows = (
            conn.execute(
                select(
                    recon_approval_instance.c.POLICY_ID,
                    func.count(recon_approval_instance.c.ID).label("total_cnt"),
                    func.sum(
                        case((recon_approval_instance.c.STATUS == "IN_PROGRESS", 1), else_=0)
                    ).label("active_cnt"),
                )
                .where(recon_approval_instance.c.POLICY_ID.in_(chunk))
                .group_by(recon_approval_instance.c.POLICY_ID)
            )
            .mappings()
            .fetchall()
        )
        for ir in inst_counts_rows:
            pid = int(ir["POLICY_ID"])
            active_inst_counts[pid] = int(ir["active_cnt"] or 0)
            total_inst_counts[pid] = int(ir["total_cnt"] or 0)
    return [
        serialize_policy(
            r,
            step_count=step_counts.get(int(r["ID"]), 0),
            active_instance_count=active_inst_counts.get(int(r["ID"]), 0),
            total_instance_count=total_inst_counts.get(int(r["ID"]), 0),
        )
        for r in rows
    ]


def list_active_policies_with_steps(conn: Connection, *, entity_type: str) -> list[dict[str, Any]]:
    """Tải toàn bộ quy trình đang bật của 1 phân hệ kèm danh sách cấp (2 query, 0 N+1)."""
    pol_rows = (
        conn.execute(
            select(recon_approval_policy)
            .where(
                recon_approval_policy.c.ENTITY_TYPE == entity_type.strip().upper(),
                recon_approval_policy.c.IS_ACTIVE == "Y",
            )
            .order_by(recon_approval_policy.c.PRIORITY.asc(), recon_approval_policy.c.ID.asc())
        )
        .mappings()
        .fetchall()
    )
    if not pol_rows:
        return []
    pids = [int(r["ID"]) for r in pol_rows]
    steps_by_pid: dict[int, list[dict[str, Any]]] = {}
    for chunk in chunked_ints(pids):
        step_rows = (
            conn.execute(
                select(recon_approval_policy_step)
                .where(recon_approval_policy_step.c.POLICY_ID.in_(chunk))
                .order_by(recon_approval_policy_step.c.POLICY_ID.asc(), recon_approval_policy_step.c.STEP_NO.asc())
            )
            .mappings()
            .fetchall()
        )
        for sr in step_rows:
            steps_by_pid.setdefault(int(sr["POLICY_ID"]), []).append(serialize_policy_step(sr))
    return [serialize_policy(r, steps=steps_by_pid.get(int(r["ID"]), [])) for r in pol_rows]


def get_policy_steps(conn: Connection, policy_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(recon_approval_policy_step)
            .where(recon_approval_policy_step.c.POLICY_ID == int(policy_id))
            .order_by(recon_approval_policy_step.c.STEP_NO.asc(), recon_approval_policy_step.c.ID.asc())
        )
        .mappings()
        .fetchall()
    )
    return [serialize_policy_step(r) for r in rows]


def get_policy_by_id(
    conn: Connection,
    policy_id: int,
    *,
    include_steps: bool = True,
) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_approval_policy).where(recon_approval_policy.c.ID == int(policy_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    steps = get_policy_steps(conn, int(policy_id)) if include_steps else None
    total_cnt = count_policy_instances(conn, int(policy_id))
    active_cnt = count_active_policy_instances(conn, int(policy_id))
    return serialize_policy(
        row,
        steps=steps,
        total_instance_count=total_cnt,
        active_instance_count=active_cnt,
    )


def get_policy_by_code(conn: Connection, code: str) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_approval_policy).where(recon_approval_policy.c.CODE == code.strip().upper()))
        .mappings()
        .first()
    )
    return serialize_policy(row) if row is not None else None


def count_policy_instances(conn: Connection, policy_id: int) -> int:
    val = conn.execute(
        select(func.count(recon_approval_instance.c.ID)).where(
            recon_approval_instance.c.POLICY_ID == int(policy_id)
        )
    ).scalar_one()
    return int(val or 0)


def count_active_policy_instances(conn: Connection, policy_id: int) -> int:
    val = conn.execute(
        select(func.count(recon_approval_instance.c.ID)).where(
            recon_approval_instance.c.POLICY_ID == int(policy_id),
            recon_approval_instance.c.STATUS == "IN_PROGRESS",
        )
    ).scalar_one()
    return int(val or 0)


def create_policy(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_approval_policy.insert().values(**values))
    return pk_from_insert(res)


def update_policy(
    conn: Connection,
    policy_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
    bump_policy_version: bool = False,
) -> int:
    stmt = recon_approval_policy.update().where(recon_approval_policy.c.ID == int(policy_id))
    if expected_row_version is not None:
        stmt = stmt.where(recon_approval_policy.c.ROW_VERSION == int(expected_row_version))
    patch = dict(values)
    patch["ROW_VERSION"] = recon_approval_policy.c.ROW_VERSION + 1
    if bump_policy_version:
        patch["POLICY_VERSION"] = recon_approval_policy.c.POLICY_VERSION + 1
    res = conn.execute(stmt.values(**patch))
    return int(res.rowcount or 0)


def replace_policy_steps(
    conn: Connection,
    policy_id: int,
    steps_values: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> int:
    """Thay thế trọn vẹn các cấp duyệt của quy trình trong cùng transaction (chống mất dữ liệu khi F5)."""
    ts = now or utc_now_naive()
    conn.execute(delete(recon_approval_policy_step).where(recon_approval_policy_step.c.POLICY_ID == int(policy_id)))
    if not steps_values:
        return 0
    payloads: list[dict[str, Any]] = []
    for st in steps_values:
        raw_channels = st.get("notify_channels")
        eff_channels = list(raw_channels) if raw_channels is not None else ["IN_APP"]
        esc_type = str(st["escalate_to_type"]).strip().upper() if st.get("escalate_to_type") else None
        payloads.append(
            {
                "POLICY_ID": int(policy_id),
                "STEP_NO": int(st["step_no"]),
                "STEP_NAME": str(st["step_name"])[:160],
                "APPROVER_TYPE": str(st["approver_type"]),
                "APPROVER_REFS_JSON": list(st.get("approver_refs") or []),
                "APPROVAL_MODE": str(st["approval_mode"]),
                "QUORUM_COUNT": st.get("quorum_count"),
                "SKIP_CONDITION_JSON": st.get("skip_condition"),
                "SEND_BACK_TARGET": str(st["send_back_target"]),
                "ALLOW_BULK": "Y" if st.get("allow_bulk") else "N",
                "SLA_HOURS": int(st["sla_hours"]) if st.get("sla_hours") is not None else None,
                "SLA_CALENDAR_MODE": str(st.get("sla_calendar_mode") or "WALL_CLOCK"),
                "REMIND_BEFORE_MINUTES": (
                    int(st["remind_before_minutes"]) if st.get("remind_before_minutes") is not None else None
                ),
                "NOTIFY_CHANNELS_JSON": _dump_json_list(eff_channels),
                "ESCALATION_ACTION": str(st.get("escalation_action") or "NONE"),
                "ESCALATE_TO_TYPE": esc_type,
                "ESCALATE_TO_REFS_JSON": _dump_json_list(st.get("escalate_to_refs") or []),
                "CREATED_AT": ts,
                "UPDATED_AT": ts,
            }
        )
    conn.execute(recon_approval_policy_step.insert(), payloads)
    return len(payloads)


def delete_policy(conn: Connection, policy_id: int) -> int:
    conn.execute(delete(recon_approval_policy_step).where(recon_approval_policy_step.c.POLICY_ID == int(policy_id)))
    res = conn.execute(delete(recon_approval_policy).where(recon_approval_policy.c.ID == int(policy_id)))
    return int(res.rowcount or 0)


def seed_default_draft_policy_if_empty(conn: Connection, *, actor: str = "system") -> int | None:
    """Seed quy trình mẫu Nháp (IS_ACTIVE='N') 2 cấp cho INVOICE nếu bảng đang trống."""
    cnt = conn.execute(select(func.count(recon_approval_policy.c.ID))).scalar_one()
    if int(cnt or 0) > 0:
        return None
    now = utc_now_naive()
    pid = create_policy(
        conn,
        {
            "CODE": "WF_OCR_INVOICE_2STEP",
            "NAME": "Quy trình duyệt Hóa đơn 2 cấp (Mẫu tham khảo)",
            "DESCRIPTION": (
                "Cấp 1 Kiểm soát chứng từ; Cấp 2 Kế toán trưởng tự chạy với hóa đơn >= 50.000.000 "
                "hoặc có cảnh báo hậu kiểm."
            ),
            "ENTITY_TYPE": "OCR_DOC",
            "SCOPE_FILTER_JSON": {"doc_type_codes": ["INVOICE"], "source_channels": []},
            "TRIGGER_MODE": "MANUAL_SUBMIT",
            "CONDITION_RULES_JSON": {"logic": "ALL", "rules": []},
            "PRIORITY": 10,
            "MAKER_CHECKER_MODE": "NO_SELF_APPROVE",
            "REQUIRE_COMMENT_ON_OVERRIDE": "Y",
            "POST_ACTION_JSON": {"emit_webhook": True, "auto_push_dataset": False},
            "POLICY_VERSION": 1,
            "IS_ACTIVE": "N",
            "CREATED_BY": actor,
            "CREATED_AT": now,
            "UPDATED_BY": actor,
            "UPDATED_AT": now,
            "ROW_VERSION": 1,
        },
    )
    replace_policy_steps(
        conn,
        pid,
        [
            {
                "step_no": 1,
                "step_name": "Kiểm soát chứng từ",
                "approver_type": "ROLE",
                "approver_refs": ["TEMPLATE_OWNER"],
                "approval_mode": "ANY_ONE",
                "quorum_count": None,
                "skip_condition": None,
                "send_back_target": "SUBMITTER",
            },
            {
                "step_no": 2,
                "step_name": "Kế toán trưởng phê duyệt",
                "approver_type": "ROLE",
                "approver_refs": ["ADMIN"],
                "approval_mode": "ANY_ONE",
                "quorum_count": None,
                "skip_condition": {
                    "logic": "ALL",
                    "rules": [
                        {"field": "total_amount", "op": "LT", "value": "50000000"},
                        {"field": "has_validation_warning", "op": "EQ", "value": False},
                    ],
                },
                "send_back_target": "PREVIOUS_STEP",
            },
        ],
        now=now,
    )
    return pid


# ---------------------------------------------------------------------------
# RECON_APPROVAL_INSTANCE & RECON_APPROVAL_STEP_TASK
# ---------------------------------------------------------------------------


def create_instance(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_approval_instance.insert().values(**values))
    return pk_from_insert(res)


def get_instance_by_id(conn: Connection, instance_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_approval_instance).where(recon_approval_instance.c.ID == int(instance_id)))
        .mappings()
        .first()
    )
    return serialize_instance(row) if row is not None else None


def get_latest_instance_for_entity(
    conn: Connection,
    entity_type: str,
    entity_id: int,
) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_approval_instance)
            .where(
                recon_approval_instance.c.ENTITY_TYPE == entity_type.strip().upper(),
                recon_approval_instance.c.ENTITY_ID == int(entity_id),
            )
            .order_by(recon_approval_instance.c.ID.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    return serialize_instance(row) if row is not None else None


def update_instance(
    conn: Connection,
    instance_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    stmt = recon_approval_instance.update().where(recon_approval_instance.c.ID == int(instance_id))
    if expected_row_version is not None:
        stmt = stmt.where(recon_approval_instance.c.ROW_VERSION == int(expected_row_version))
    res = conn.execute(stmt.values(**values, ROW_VERSION=recon_approval_instance.c.ROW_VERSION + 1))
    return int(res.rowcount or 0)


def create_step_tasks(conn: Connection, tasks_values: list[dict[str, Any]]) -> int:
    if not tasks_values:
        return 0
    conn.execute(recon_approval_step_task.insert(), tasks_values)
    return len(tasks_values)


def list_step_tasks(
    conn: Connection,
    instance_id: int,
    *,
    round_no: int | None = None,
) -> list[dict[str, Any]]:
    stmt = (
        select(recon_approval_step_task)
        .where(recon_approval_step_task.c.INSTANCE_ID == int(instance_id))
        .order_by(
            recon_approval_step_task.c.ROUND_NO.asc(),
            recon_approval_step_task.c.STEP_NO.asc(),
            recon_approval_step_task.c.ID.asc(),
        )
    )
    if round_no is not None:
        stmt = stmt.where(recon_approval_step_task.c.ROUND_NO == int(round_no))
    return [serialize_step_task(r) for r in conn.execute(stmt).mappings().fetchall()]


def update_step_task(
    conn: Connection,
    task_id: int,
    values: dict[str, Any],
    *,
    expected_status: str | None = None,
) -> int:
    stmt = recon_approval_step_task.update().where(recon_approval_step_task.c.ID == int(task_id))
    if expected_status is not None:
        stmt = stmt.where(recon_approval_step_task.c.STATUS == expected_status)
    res = conn.execute(stmt.values(**values))
    return int(res.rowcount or 0)


def list_pending_tasks_with_instances(
    conn: Connection,
    *,
    entity_type: str | None = None,
) -> list[dict[str, Any]]:
    """Tải toàn bộ task PENDING của các phiên IN_PROGRESS trong 1 truy vấn JOIN (0 N+1)."""
    stmt = (
        select(
            recon_approval_step_task.c.ID.label("TASK_ID"),
            recon_approval_step_task.c.INSTANCE_ID,
            recon_approval_step_task.c.ROUND_NO,
            recon_approval_step_task.c.STEP_NO,
            recon_approval_step_task.c.STEP_NAME,
            recon_approval_step_task.c.ASSIGNED_TYPE,
            recon_approval_step_task.c.ASSIGNED_REFS_JSON,
            recon_approval_step_task.c.APPROVAL_MODE,
            recon_approval_step_task.c.QUORUM_REQUIRED,
            recon_approval_step_task.c.ALLOW_BULK,
            recon_approval_step_task.c.DUE_AT,
            recon_approval_step_task.c.REMINDED_AT,
            recon_approval_step_task.c.ESCALATED_AT,
            recon_approval_step_task.c.ESCALATED_TO_JSON,
            recon_approval_step_task.c.DELEGATED_FROM_USER_ID,
            recon_approval_step_task.c.APPROVALS_JSON,
            recon_approval_step_task.c.CREATED_AT.label("TASK_CREATED_AT"),
            recon_approval_instance.c.ENTITY_TYPE,
            recon_approval_instance.c.ENTITY_ID,
            recon_approval_instance.c.POLICY_ID,
            recon_approval_instance.c.POLICY_CODE,
            recon_approval_instance.c.POLICY_VERSION,
            recon_approval_instance.c.POLICY_SNAPSHOT_JSON,
            recon_approval_instance.c.SUBMITTED_BY,
            recon_approval_instance.c.SUBMITTED_AT,
        )
        .join(
            recon_approval_instance,
            recon_approval_instance.c.ID == recon_approval_step_task.c.INSTANCE_ID,
        )
        .where(
            recon_approval_step_task.c.STATUS == "PENDING",
            recon_approval_instance.c.STATUS == "IN_PROGRESS",
            recon_approval_step_task.c.ROUND_NO == recon_approval_instance.c.ROUND_NO,
        )
        .order_by(recon_approval_instance.c.SUBMITTED_AT.desc(), recon_approval_step_task.c.ID.desc())
    )
    if entity_type and entity_type.strip().upper() != "ALL":
        stmt = stmt.where(recon_approval_instance.c.ENTITY_TYPE == entity_type.strip().upper())

    out: list[dict[str, Any]] = []
    for r in conn.execute(stmt).mappings().fetchall():
        snap = r["POLICY_SNAPSHOT_JSON"] if isinstance(r["POLICY_SNAPSHOT_JSON"], dict) else {}
        out.append(
            {
                "task_id": int(r["TASK_ID"]),
                "instance_id": int(r["INSTANCE_ID"]),
                "entity_type": str(r["ENTITY_TYPE"]),
                "entity_id": int(r["ENTITY_ID"]),
                "policy_id": int(r["POLICY_ID"]),
                "policy_code": str(r["POLICY_CODE"]),
                "policy_version": int(r["POLICY_VERSION"]),
                "policy_snapshot": snap,
                "maker_checker_mode": str(snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                "round_no": int(r["ROUND_NO"]),
                "step_no": int(r["STEP_NO"]),
                "step_name": str(r["STEP_NAME"]),
                "assigned_type": str(r["ASSIGNED_TYPE"]),
                "assigned_refs": list(r["ASSIGNED_REFS_JSON"] or []),
                "approval_mode": str(r["APPROVAL_MODE"]),
                "quorum_required": int(r["QUORUM_REQUIRED"]) if r["QUORUM_REQUIRED"] is not None else None,
                "allow_bulk": str(r["ALLOW_BULK"] or "N").upper() == "Y",
                "due_at": to_iso(r["DUE_AT"]),
                "reminded_at": to_iso(r["REMINDED_AT"]),
                "escalated_at": to_iso(r["ESCALATED_AT"]),
                "escalated_to": _parse_json_list(r["ESCALATED_TO_JSON"], default=[]),
                "delegated_from_user_id": (
                    int(r["DELEGATED_FROM_USER_ID"]) if r["DELEGATED_FROM_USER_ID"] is not None else None
                ),
                "approvals": list(r["APPROVALS_JSON"] or []),
                "created_at": to_iso(r["TASK_CREATED_AT"]),
                "submitted_by": str(r["SUBMITTED_BY"]),
                "submitted_at": to_iso(r["SUBMITTED_AT"]),
            }
        )
    return out


def list_latest_instances_for_entities(
    conn: Connection,
    entity_type: str,
    entity_ids: Sequence[int],
) -> dict[int, dict[str, Any]]:
    """Tải phiên phê duyệt mới nhất của tập ``entity_ids`` theo lô an toàn Oracle (0 N+1)."""
    if not entity_ids:
        return {}
    eff_entity = entity_type.strip().upper()
    out: dict[int, dict[str, Any]] = {}
    for chunk in chunked_ints(entity_ids):
        rows = (
            conn.execute(
                select(recon_approval_instance)
                .where(
                    recon_approval_instance.c.ENTITY_TYPE == eff_entity,
                    recon_approval_instance.c.ENTITY_ID.in_(chunk),
                )
                .order_by(recon_approval_instance.c.ID.asc())
            )
            .mappings()
            .fetchall()
        )
        for r in rows:
            out[int(r["ENTITY_ID"])] = serialize_instance(r)
    return out


def list_tasks_for_instances(
    conn: Connection,
    instance_ids: Sequence[int],
) -> dict[int, list[dict[str, Any]]]:
    """Tải toàn bộ task của tập ``instance_ids`` theo lô an toàn Oracle (0 N+1)."""
    if not instance_ids:
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for chunk in chunked_ints(instance_ids):
        rows = (
            conn.execute(
                select(recon_approval_step_task)
                .where(recon_approval_step_task.c.INSTANCE_ID.in_(chunk))
                .order_by(
                    recon_approval_step_task.c.INSTANCE_ID.asc(),
                    recon_approval_step_task.c.ROUND_NO.asc(),
                    recon_approval_step_task.c.STEP_NO.asc(),
                    recon_approval_step_task.c.ID.asc(),
                )
            )
            .mappings()
            .fetchall()
        )
        for r in rows:
            out.setdefault(int(r["INSTANCE_ID"]), []).append(serialize_step_task(r))
    return out


def list_prior_approvers_for_instances(
    conn: Connection,
    instance_rounds: list[tuple[int, int]],
) -> dict[tuple[int, int], list[tuple[int, set[str]]]]:
    """Tải tập người đã duyệt theo từng (instance_id, round_no) kèm step_no theo lô an toàn Oracle (0 N+1)."""
    if not instance_rounds:
        return {}
    inst_ids = [int(iid) for iid, _ in instance_rounds]
    # Lấy bản ghi task mới nhất của từng (instance_id, round_no, step_no) theo lô <= 500 phần tử (Oracle ORA-01795)
    latest_by_step: dict[tuple[int, int, int], Any] = {}
    for chunk in chunked_ints(inst_ids):
        rows = (
            conn.execute(
                select(
                    recon_approval_step_task.c.INSTANCE_ID,
                    recon_approval_step_task.c.ROUND_NO,
                    recon_approval_step_task.c.STEP_NO,
                    recon_approval_step_task.c.ID,
                    recon_approval_step_task.c.STATUS,
                    recon_approval_step_task.c.ACTED_BY,
                    recon_approval_step_task.c.APPROVALS_JSON,
                )
                .where(recon_approval_step_task.c.INSTANCE_ID.in_(chunk))
                .order_by(recon_approval_step_task.c.ID.asc())
            )
            .mappings()
            .fetchall()
        )
        for r in rows:
            latest_by_step[(int(r["INSTANCE_ID"]), int(r["ROUND_NO"]), int(r["STEP_NO"]))] = r

    out: dict[tuple[int, int], list[tuple[int, set[str]]]] = {}
    for (iid, rno, sno), r in latest_by_step.items():
        if str(r["STATUS"]) != "APPROVED":
            continue
        actors: set[str] = set()
        if r["ACTED_BY"]:
            actors.add(str(r["ACTED_BY"]))
        for entry in r["APPROVALS_JSON"] or []:
            if isinstance(entry, dict) and entry.get("username"):
                actors.add(str(entry["username"]))
        out.setdefault((iid, rno), []).append((sno, actors))
    return out


# ---------------------------------------------------------------------------
# Danh mục Role / User phục vụ Linter, Dry-run, Rule Builder & Thông báo
# ---------------------------------------------------------------------------


def get_active_roles_and_users_map(
    conn: Connection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, list[str]]]:
    """Tải danh sách vai trò, người dùng hoạt động và ánh xạ role_code -> [username] (3 query cố định)."""
    roles_rows = (
        conn.execute(
            select(recon_role.c.CODE, recon_role.c.NAME)
            .where(recon_role.c.IS_ACTIVE == "Y")
            .order_by(recon_role.c.CODE.asc())
        )
        .mappings()
        .fetchall()
    )
    users_rows = (
        conn.execute(
            select(recon_user.c.ID, recon_user.c.USERNAME, recon_user.c.FULL_NAME)
            .where(recon_user.c.IS_ACTIVE == "Y")
            .order_by(recon_user.c.USERNAME.asc())
        )
        .mappings()
        .fetchall()
    )
    map_rows = (
        conn.execute(
            select(recon_role.c.CODE.label("ROLE_CODE"), recon_user.c.USERNAME)
            .join(recon_user_role, recon_user_role.c.ROLE_ID == recon_role.c.ID)
            .join(recon_user, recon_user.c.ID == recon_user_role.c.USER_ID)
            .where(recon_role.c.IS_ACTIVE == "Y", recon_user.c.IS_ACTIVE == "Y")
            .order_by(recon_role.c.CODE.asc(), recon_user.c.USERNAME.asc())
        )
        .mappings()
        .fetchall()
    )

    roles = [{"code": str(r["CODE"]), "name": str(r["NAME"])} for r in roles_rows]
    users = [
        {"id": int(u["ID"]), "username": str(u["USERNAME"]), "full_name": str(u["FULL_NAME"] or u["USERNAME"])}
        for u in users_rows
    ]
    role_members_map: dict[str, list[str]] = {r["code"]: [] for r in roles}
    for mr in map_rows:
        rc = str(mr["ROLE_CODE"])
        uname = str(mr["USERNAME"])
        lst = role_members_map.setdefault(rc, [])
        if uname not in lst:
            lst.append(uname)
    return roles, users, role_members_map


def get_active_users_contact_map(
    conn: Connection,
    usernames: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Ánh xạ ``username -> {id, username, full_name, email}`` cho gửi EMAIL/CHAT (0 N+1)."""
    stmt = select(
        recon_user.c.ID,
        recon_user.c.USERNAME,
        recon_user.c.FULL_NAME,
        recon_user.c.EMAIL,
    ).where(recon_user.c.IS_ACTIVE == "Y")
    if usernames is not None:
        cleaned = sorted({str(u).strip() for u in usernames if str(u or "").strip()})
        if not cleaned:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for idx in range(0, len(cleaned), 500):
            chunk = cleaned[idx : idx + 500]
            rows = conn.execute(stmt.where(recon_user.c.USERNAME.in_(chunk))).mappings().fetchall()
            for r in rows:
                uname = str(r["USERNAME"])
                out[uname] = {
                    "id": int(r["ID"]),
                    "username": uname,
                    "full_name": str(r["FULL_NAME"] or uname),
                    "email": str(r["EMAIL"]).strip() if r["EMAIL"] else None,
                }
        return out

    rows = conn.execute(stmt).mappings().fetchall()
    return {
        str(r["USERNAME"]): {
            "id": int(r["ID"]),
            "username": str(r["USERNAME"]),
            "full_name": str(r["FULL_NAME"] or r["USERNAME"]),
            "email": str(r["EMAIL"]).strip() if r["EMAIL"] else None,
        }
        for r in rows
    }


# ---------------------------------------------------------------------------
# RECON_APPROVAL_DELEGATION (Ủy quyền phê duyệt 1 tầng — Task 133)
# ---------------------------------------------------------------------------


def serialize_delegation(row: Any) -> dict[str, Any]:
    policy_id = _row_val(row, "POLICY_ID")
    return {
        "id": int(row["ID"]),
        "from_user_id": int(row["FROM_USER_ID"]),
        "from_username": str(_row_val(row, "FROM_USERNAME") or ""),
        "from_full_name": str(_row_val(row, "FROM_FULL_NAME") or _row_val(row, "FROM_USERNAME") or ""),
        "to_user_id": int(row["TO_USER_ID"]),
        "to_username": str(_row_val(row, "TO_USERNAME") or ""),
        "to_full_name": str(_row_val(row, "TO_FULL_NAME") or _row_val(row, "TO_USERNAME") or ""),
        "entity_type": str(row["ENTITY_TYPE"] or "*"),
        "policy_id": int(policy_id) if policy_id is not None else None,
        "policy_code": str(_row_val(row, "POLICY_CODE") or "") or None,
        "valid_from": to_iso(row["VALID_FROM"]),
        "valid_to": to_iso(row["VALID_TO"]),
        "reason": str(row["REASON"] or ""),
        "is_active": str(row["IS_ACTIVE"] or "N").upper() == "Y",
        "created_by": str(row["CREATED_BY"] or ""),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"] or "") or None,
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
    }


def _delegation_join_select() -> Any:
    u_from = recon_user.alias("u_from")
    u_to = recon_user.alias("u_to")
    return (
        select(
            recon_approval_delegation,
            u_from.c.USERNAME.label("FROM_USERNAME"),
            u_from.c.FULL_NAME.label("FROM_FULL_NAME"),
            u_to.c.USERNAME.label("TO_USERNAME"),
            u_to.c.FULL_NAME.label("TO_FULL_NAME"),
            recon_approval_policy.c.CODE.label("POLICY_CODE"),
        )
        .join(u_from, u_from.c.ID == recon_approval_delegation.c.FROM_USER_ID)
        .join(u_to, u_to.c.ID == recon_approval_delegation.c.TO_USER_ID)
        .outerjoin(recon_approval_policy, recon_approval_policy.c.ID == recon_approval_delegation.c.POLICY_ID)
    )


def list_delegations(
    conn: Connection,
    *,
    from_user_id: int | None = None,
    to_user_id: int | None = None,
    only_active: bool = False,
    active_at: datetime | None = None,
) -> list[dict[str, Any]]:
    """Liệt kê ủy quyền kèm tên người ủy quyền/nhận và mã quy trình trong 1 truy vấn (0 N+1)."""
    stmt = _delegation_join_select().order_by(
        recon_approval_delegation.c.IS_ACTIVE.desc(),
        recon_approval_delegation.c.VALID_TO.desc(),
        recon_approval_delegation.c.ID.desc(),
    )
    if from_user_id is not None:
        stmt = stmt.where(recon_approval_delegation.c.FROM_USER_ID == int(from_user_id))
    if to_user_id is not None:
        stmt = stmt.where(recon_approval_delegation.c.TO_USER_ID == int(to_user_id))
    if only_active:
        stmt = stmt.where(recon_approval_delegation.c.IS_ACTIVE == "Y")
    if active_at is not None:
        stmt = stmt.where(
            recon_approval_delegation.c.VALID_FROM <= active_at,
            recon_approval_delegation.c.VALID_TO >= active_at,
        )
    rows = conn.execute(stmt).mappings().fetchall()
    return [serialize_delegation(r) for r in rows]


def get_delegation_by_id(conn: Connection, delegation_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(_delegation_join_select().where(recon_approval_delegation.c.ID == int(delegation_id)))
        .mappings()
        .first()
    )
    return serialize_delegation(row) if row is not None else None


def insert_delegation(conn: Connection, values: dict[str, Any]) -> int:
    res = conn.execute(recon_approval_delegation.insert().values(**values))
    return pk_from_insert(res)


def update_delegation(
    conn: Connection,
    delegation_id: int,
    values: dict[str, Any],
    *,
    expected_row_version: int | None = None,
) -> int:
    stmt = recon_approval_delegation.update().where(recon_approval_delegation.c.ID == int(delegation_id))
    if expected_row_version is not None:
        stmt = stmt.where(recon_approval_delegation.c.ROW_VERSION == int(expected_row_version))
    patch = dict(values)
    patch["ROW_VERSION"] = recon_approval_delegation.c.ROW_VERSION + 1
    res = conn.execute(stmt.values(**patch))
    return int(res.rowcount or 0)


def revoke_delegation(
    conn: Connection,
    delegation_id: int,
    updated_by: str,
    now_utc: datetime,
) -> int:
    res = conn.execute(
        recon_approval_delegation.update()
        .where(recon_approval_delegation.c.ID == int(delegation_id))
        .values(
            IS_ACTIVE="N",
            UPDATED_BY=str(updated_by)[:60],
            UPDATED_AT=now_utc,
            ROW_VERSION=recon_approval_delegation.c.ROW_VERSION + 1,
        )
    )
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# SLA Worker Queries & Atomic Idempotency Markers (Task 133)
# ---------------------------------------------------------------------------


def list_pending_tasks_with_sla(
    conn: Connection,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Quét các nhiệm vụ PENDING có DUE_AT tận dụng index ``(STATUS, DUE_AT)`` (1 truy vấn JOIN)."""
    stmt = (
        select(
            recon_approval_step_task.c.ID.label("TASK_ID"),
            recon_approval_step_task.c.INSTANCE_ID,
            recon_approval_step_task.c.ROUND_NO,
            recon_approval_step_task.c.STEP_NO,
            recon_approval_step_task.c.STEP_NAME,
            recon_approval_step_task.c.ASSIGNED_TYPE,
            recon_approval_step_task.c.ASSIGNED_REFS_JSON,
            recon_approval_step_task.c.APPROVAL_MODE,
            recon_approval_step_task.c.QUORUM_REQUIRED,
            recon_approval_step_task.c.ALLOW_BULK,
            recon_approval_step_task.c.DUE_AT,
            recon_approval_step_task.c.REMINDED_AT,
            recon_approval_step_task.c.ESCALATED_AT,
            recon_approval_step_task.c.ESCALATED_TO_JSON,
            recon_approval_step_task.c.DELEGATED_FROM_USER_ID,
            recon_approval_step_task.c.APPROVALS_JSON,
            recon_approval_step_task.c.CREATED_AT.label("TASK_CREATED_AT"),
            recon_approval_instance.c.ENTITY_TYPE,
            recon_approval_instance.c.ENTITY_ID,
            recon_approval_instance.c.POLICY_ID,
            recon_approval_instance.c.POLICY_CODE,
            recon_approval_instance.c.POLICY_VERSION,
            recon_approval_instance.c.POLICY_SNAPSHOT_JSON,
            recon_approval_instance.c.SUBMITTED_BY,
            recon_approval_instance.c.SUBMITTED_AT,
            recon_approval_instance.c.ROW_VERSION.label("INSTANCE_ROW_VERSION"),
        )
        .join(
            recon_approval_instance,
            recon_approval_instance.c.ID == recon_approval_step_task.c.INSTANCE_ID,
        )
        .where(
            recon_approval_step_task.c.STATUS == "PENDING",
            recon_approval_step_task.c.DUE_AT.is_not(None),
            recon_approval_step_task.c.ESCALATED_AT.is_(None),
            recon_approval_instance.c.STATUS == "IN_PROGRESS",
            recon_approval_step_task.c.ROUND_NO == recon_approval_instance.c.ROUND_NO,
        )
        .order_by(recon_approval_step_task.c.DUE_AT.asc(), recon_approval_step_task.c.ID.asc())
        .limit(max(1, min(int(limit), 1000)))
    )
    out: list[dict[str, Any]] = []
    for r in conn.execute(stmt).mappings().fetchall():
        snap = r["POLICY_SNAPSHOT_JSON"] if isinstance(r["POLICY_SNAPSHOT_JSON"], dict) else {}
        out.append(
            {
                "task_id": int(r["TASK_ID"]),
                "instance_id": int(r["INSTANCE_ID"]),
                "instance_row_version": int(r["INSTANCE_ROW_VERSION"] or 1),
                "entity_type": str(r["ENTITY_TYPE"]),
                "entity_id": int(r["ENTITY_ID"]),
                "policy_id": int(r["POLICY_ID"]),
                "policy_code": str(r["POLICY_CODE"]),
                "policy_version": int(r["POLICY_VERSION"]),
                "policy_snapshot": snap,
                "round_no": int(r["ROUND_NO"]),
                "step_no": int(r["STEP_NO"]),
                "step_name": str(r["STEP_NAME"]),
                "assigned_type": str(r["ASSIGNED_TYPE"]),
                "assigned_refs": list(r["ASSIGNED_REFS_JSON"] or []),
                "approval_mode": str(r["APPROVAL_MODE"]),
                "quorum_required": int(r["QUORUM_REQUIRED"]) if r["QUORUM_REQUIRED"] is not None else None,
                "allow_bulk": str(r["ALLOW_BULK"] or "N").upper() == "Y",
                "due_at": to_iso(r["DUE_AT"]),
                "reminded_at": to_iso(r["REMINDED_AT"]),
                "escalated_at": to_iso(r["ESCALATED_AT"]),
                "escalated_to": _parse_json_list(r["ESCALATED_TO_JSON"], default=[]),
                "delegated_from_user_id": (
                    int(r["DELEGATED_FROM_USER_ID"]) if r["DELEGATED_FROM_USER_ID"] is not None else None
                ),
                "approvals": list(r["APPROVALS_JSON"] or []),
                "created_at": to_iso(r["TASK_CREATED_AT"]),
                "submitted_by": str(r["SUBMITTED_BY"]),
                "submitted_at": to_iso(r["SUBMITTED_AT"]),
            }
        )
    return out


def mark_task_reminded_if_null(conn: Connection, task_id: int, now_utc: datetime) -> bool:
    """Đánh dấu đã nhắc SLA nguyên tử (idempotent tuyệt đối khi nhiều worker cùng quét)."""
    res = conn.execute(
        recon_approval_step_task.update()
        .where(
            and_(
                recon_approval_step_task.c.ID == int(task_id),
                recon_approval_step_task.c.REMINDED_AT.is_(None),
                recon_approval_step_task.c.STATUS == "PENDING",
            )
        )
        .values(REMINDED_AT=now_utc)
    )
    return int(res.rowcount or 0) > 0


def mark_task_escalated_if_null(
    conn: Connection,
    task_id: int,
    now_utc: datetime,
    escalated_to_json: Sequence[str] | str | None = None,
) -> bool:
    """Đánh dấu đã xử lý quá hạn SLA nguyên tử (idempotent tuyệt đối)."""
    values: dict[str, Any] = {"ESCALATED_AT": now_utc}
    if escalated_to_json is not None:
        values["ESCALATED_TO_JSON"] = _dump_json_list(escalated_to_json)
    res = conn.execute(
        recon_approval_step_task.update()
        .where(
            and_(
                recon_approval_step_task.c.ID == int(task_id),
                recon_approval_step_task.c.ESCALATED_AT.is_(None),
                recon_approval_step_task.c.STATUS == "PENDING",
            )
        )
        .values(**values)
    )
    return int(res.rowcount or 0) > 0


# ---------------------------------------------------------------------------
# RECON_ISSUE Approval Link Helper
# ---------------------------------------------------------------------------


def update_issue_approval_link(
    conn: Connection,
    issue_id: int,
    instance_id: int | None,
    approval_state: str,
    *,
    status: str | None = None,
    updated_by: str | None = None,
    now: datetime | None = None,
) -> int:
    """Cập nhật liên kết phiên phê duyệt và trạng thái phê duyệt trên ``RECON_ISSUE``."""
    ts = now or utc_now_naive()
    values: dict[str, Any] = {
        "APPROVAL_STATE": str(approval_state).strip().upper(),
        "UPDATED_AT": ts,
        "ROW_VERSION": recon_issue.c.ROW_VERSION + 1,
    }
    if instance_id is not None:
        values["APPROVAL_INSTANCE_ID"] = int(instance_id)
    if status is not None:
        values["STATUS"] = str(status).strip().upper()
    if updated_by is not None:
        values["UPDATED_BY"] = str(updated_by)[:60]
    res = conn.execute(
        recon_issue.update()
        .where(recon_issue.c.ID == int(issue_id))
        .values(**values)
    )
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# Notification Log & Actor Instance Access Helpers (Task 1002)
# ---------------------------------------------------------------------------


def serialize_notif_log(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["ID"]),
        "instance_id": int(row["INSTANCE_ID"]),
        "round_no": int(row["ROUND_NO"] or 1),
        "step_no": int(row["STEP_NO"]) if row["STEP_NO"] is not None else None,
        "event_type": str(row["EVENT_TYPE"]),
        "channel": str(row["CHANNEL"]),
        "recipient": str(row["RECIPIENT"]),
        "status": str(row["STATUS"]),
        "error_detail": str(row["ERROR_DETAIL"]) if row["ERROR_DETAIL"] is not None else None,
        "sent_at": to_iso(row["SENT_AT"]),
    }


def insert_notif_logs(conn: Connection, rows: Sequence[dict[str, Any]]) -> int:
    """Ghi hàng loạt nhật ký gửi thông báo phê duyệt vào ``RECON_APPROVAL_NOTIF_LOG``."""
    if not rows:
        return 0
    now = utc_now_naive()
    payload: list[dict[str, Any]] = []
    for row in rows:
        err = row.get("error_detail")
        err_text = str(err)[:500] if err is not None and str(err).strip() else None
        step_val = row.get("step_no")
        payload.append(
            {
                "INSTANCE_ID": int(row["instance_id"]),
                "ROUND_NO": int(row.get("round_no") or 1),
                "STEP_NO": int(step_val) if step_val is not None else None,
                "EVENT_TYPE": str(row["event_type"])[:60],
                "CHANNEL": str(row["channel"]).strip().upper()[:20],
                "RECIPIENT": str(row["recipient"]).strip()[:120],
                "STATUS": str(row["status"]).strip().upper()[:20],
                "ERROR_DETAIL": err_text,
                "SENT_AT": row.get("sent_at") or now,
            }
        )
    res = conn.execute(recon_approval_notif_log.insert(), payload)
    return int(res.rowcount or len(payload))


def list_notif_logs_by_instance(conn: Connection, instance_id: int) -> list[dict[str, Any]]:
    """Liệt kê nhật ký gửi thông báo đa kênh theo ``instance_id`` theo thứ tự thời gian tăng dần."""
    stmt = (
        select(recon_approval_notif_log)
        .where(recon_approval_notif_log.c.INSTANCE_ID == int(instance_id))
        .order_by(recon_approval_notif_log.c.SENT_AT.asc(), recon_approval_notif_log.c.ID.asc())
    )
    rows = conn.execute(stmt).mappings().fetchall()
    return [serialize_notif_log(r) for r in rows]


def _filter_linked_instance_ids(
    conn: Connection,
    username: str,
    user_roles: Sequence[str],
    *,
    entity_type: str | None = None,
    instance_id: int | None = None,
) -> list[int]:
    """Lọc danh sách ``instance_id`` mà ``username`` có liên kết (trình, duyệt, được gán, leo thang hoặc ủy quyền)."""
    uname = str(username or "").strip()
    if not uname:
        return []
    roles_upper = {str(r).strip().upper() for r in (user_roles or []) if str(r or "").strip()}
    eff_entity = str(entity_type).strip().upper() if entity_type else None

    inst_stmt = select(
        recon_approval_instance.c.ID,
        recon_approval_instance.c.ENTITY_TYPE,
        recon_approval_instance.c.POLICY_ID,
        recon_approval_instance.c.SUBMITTED_BY,
    )
    if instance_id is not None:
        inst_stmt = inst_stmt.where(recon_approval_instance.c.ID == int(instance_id))
    if eff_entity is not None:
        inst_stmt = inst_stmt.where(recon_approval_instance.c.ENTITY_TYPE == eff_entity)
    inst_stmt = inst_stmt.order_by(recon_approval_instance.c.ID.asc())

    inst_rows = conn.execute(inst_stmt).mappings().fetchall()
    if not inst_rows:
        return []

    now = utc_now_naive()
    active_delegations = list_delegations(conn, only_active=True, active_at=now)
    my_delegations = [d for d in active_delegations if str(d.get("to_username") or "") == uname]
    user_roles_by_name: dict[str, set[str]] = {}
    if my_delegations:
        _, _, role_members_map = get_active_roles_and_users_map(conn)
        for rc, members in role_members_map.items():
            rc_up = str(rc).strip().upper()
            for member in members:
                user_roles_by_name.setdefault(str(member), set()).add(rc_up)

    tasks_by_inst: dict[int, list[Any]] = {}
    inst_ids = [int(r["ID"]) for r in inst_rows]
    for id_chunk in chunked_ints(inst_ids):
        t_stmt = select(
            recon_approval_step_task.c.INSTANCE_ID,
            recon_approval_step_task.c.ASSIGNED_TYPE,
            recon_approval_step_task.c.ASSIGNED_REFS_JSON,
            recon_approval_step_task.c.ESCALATED_TO_JSON,
            recon_approval_step_task.c.APPROVALS_JSON,
            recon_approval_step_task.c.ACTED_BY,
        ).where(recon_approval_step_task.c.INSTANCE_ID.in_(id_chunk))
        for tr in conn.execute(t_stmt).mappings().fetchall():
            tasks_by_inst.setdefault(int(tr["INSTANCE_ID"]), []).append(tr)

    matched_ids: list[int] = []
    for ir in inst_rows:
        iid = int(ir["ID"])
        if str(ir["SUBMITTED_BY"] or "").strip() == uname:
            matched_ids.append(iid)
            continue

        inst_entity = str(ir["ENTITY_TYPE"] or "").strip().upper()
        inst_policy_id = int(ir["POLICY_ID"])
        del_from_names: set[str] = set()
        del_from_roles: set[str] = set()
        for d in my_delegations:
            d_ent = str(d.get("entity_type") or "*").strip().upper()
            d_pol = d.get("policy_id")
            if d_ent in ("*", inst_entity) and (d_pol is None or int(d_pol) == inst_policy_id):
                from_u = str(d.get("from_username") or "").strip()
                if from_u:
                    del_from_names.add(from_u)
                    del_from_roles.update(user_roles_by_name.get(from_u, set()))

        linked = False
        for tr in tasks_by_inst.get(iid, []):
            if str(tr["ACTED_BY"] or "").strip() == uname:
                linked = True
                break
            approvals = tr["APPROVALS_JSON"] if isinstance(tr["APPROVALS_JSON"], list) else []
            if any(isinstance(a, dict) and str(a.get("username") or "").strip() == uname for a in approvals):
                linked = True
                break

            a_type = str(tr["ASSIGNED_TYPE"] or "").strip().upper()
            a_refs = [str(x).strip() for x in (tr["ASSIGNED_REFS_JSON"] or []) if str(x or "").strip()]
            a_refs_set = set(a_refs)
            a_refs_upper = {x.upper() for x in a_refs}
            if a_type == "USERS" and (uname in a_refs_set or bool(del_from_names & a_refs_set)):
                linked = True
                break
            if a_type == "ROLE" and (bool(roles_upper & a_refs_upper) or bool(del_from_roles & a_refs_upper)):
                linked = True
                break

            esc_refs = _parse_json_list(tr["ESCALATED_TO_JSON"], default=[])
            if esc_refs:
                esc_set = set(esc_refs)
                esc_upper = {x.upper() for x in esc_refs}
                if (
                    uname in esc_set
                    or bool(roles_upper & esc_upper)
                    or bool(del_from_names & esc_set)
                    or bool(del_from_roles & esc_upper)
                ):
                    linked = True
                    break

        if linked:
            matched_ids.append(iid)

    return matched_ids


def list_instance_ids_for_actor(
    conn: Connection,
    username: str,
    user_roles: Sequence[str],
    *,
    entity_type: str | None = None,
) -> list[int]:
    """Liệt kê danh sách ``instance_id`` mà người dùng có quyền xem/tham gia."""
    return _filter_linked_instance_ids(conn, username, user_roles, entity_type=entity_type)


def is_actor_linked_to_instance(
    conn: Connection,
    instance_id: int,
    username: str,
    user_roles: Sequence[str],
) -> bool:
    """Kiểm tra ``username`` có liên kết với phiên phê duyệt ``instance_id`` hay không."""
    return bool(_filter_linked_instance_ids(conn, username, user_roles, instance_id=int(instance_id)))


def list_all_instance_ids(conn: Connection, *, entity_type: str | None = None) -> list[int]:
    """Liệt kê toàn bộ ``instance_id`` (dành cho ADMIN)."""
    stmt = select(recon_approval_instance.c.ID).order_by(recon_approval_instance.c.ID.asc())
    if entity_type:
        stmt = stmt.where(recon_approval_instance.c.ENTITY_TYPE == str(entity_type).strip().upper())
    return [int(r["ID"]) for r in conn.execute(stmt).mappings().fetchall()]
