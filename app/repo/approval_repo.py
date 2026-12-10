"""Repository SQLAlchemy Core cho Hệ thống Quy trình phê duyệt nhiều cấp (Task 132).

Hỗ trợ song song SQLite và Oracle (dùng ``pk_from_insert``, ``utc_now_naive()`` và
truy vấn tập hợp chống N+1).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, case, delete, func, or_, select

from app.core.time import to_iso, utc_now_naive
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_approval_instance,
    recon_approval_policy,
    recon_approval_policy_step,
    recon_approval_step_task,
    recon_role,
    recon_user,
    recon_user_role,
)

# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


def serialize_policy_step(row: Any) -> dict[str, Any]:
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
    return {
        "id": int(row["ID"]),
        "instance_id": int(row["INSTANCE_ID"]),
        "round_no": int(row["ROUND_NO"]),
        "step_no": int(row["STEP_NO"]),
        "step_name": str(row["STEP_NAME"]),
        "assigned_type": str(row["ASSIGNED_TYPE"]),
        "assigned_refs": list(row["ASSIGNED_REFS_JSON"] or []),
        "approval_mode": str(row["APPROVAL_MODE"]),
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
    step_counts = {
        int(pid): int(cnt or 0)
        for pid, cnt in conn.execute(
            select(recon_approval_policy_step.c.POLICY_ID, func.count(recon_approval_policy_step.c.ID))
            .where(recon_approval_policy_step.c.POLICY_ID.in_(policy_ids))
            .group_by(recon_approval_policy_step.c.POLICY_ID)
        ).fetchall()
    }
    inst_counts_rows = (
        conn.execute(
            select(
                recon_approval_instance.c.POLICY_ID,
                func.count(recon_approval_instance.c.ID).label("total_cnt"),
                func.sum(
                    case((recon_approval_instance.c.STATUS == "IN_PROGRESS", 1), else_=0)
                ).label("active_cnt"),
            )
            .where(recon_approval_instance.c.POLICY_ID.in_(policy_ids))
            .group_by(recon_approval_instance.c.POLICY_ID)
        )
        .mappings()
        .fetchall()
    )
    active_inst_counts = {int(r["POLICY_ID"]): int(r["active_cnt"] or 0) for r in inst_counts_rows}
    total_inst_counts = {int(r["POLICY_ID"]): int(r["total_cnt"] or 0) for r in inst_counts_rows}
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
    step_rows = (
        conn.execute(
            select(recon_approval_policy_step)
            .where(recon_approval_policy_step.c.POLICY_ID.in_(pids))
            .order_by(recon_approval_policy_step.c.POLICY_ID.asc(), recon_approval_policy_step.c.STEP_NO.asc())
        )
        .mappings()
        .fetchall()
    )
    steps_by_pid: dict[int, list[dict[str, Any]]] = {}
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


def update_step_task(conn: Connection, task_id: int, values: dict[str, Any]) -> int:
    res = conn.execute(
        recon_approval_step_task.update()
        .where(recon_approval_step_task.c.ID == int(task_id))
        .values(**values)
    )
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
            recon_approval_step_task.c.APPROVALS_JSON,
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
                "maker_checker_mode": str(snap.get("maker_checker_mode") or "NO_SELF_APPROVE"),
                "round_no": int(r["ROUND_NO"]),
                "step_no": int(r["STEP_NO"]),
                "step_name": str(r["STEP_NAME"]),
                "assigned_type": str(r["ASSIGNED_TYPE"]),
                "assigned_refs": list(r["ASSIGNED_REFS_JSON"] or []),
                "approval_mode": str(r["APPROVAL_MODE"]),
                "approvals": list(r["APPROVALS_JSON"] or []),
                "submitted_by": str(r["SUBMITTED_BY"]),
                "submitted_at": to_iso(r["SUBMITTED_AT"]),
            }
        )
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
