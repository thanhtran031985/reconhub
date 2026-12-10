"""Unit tests Worker SLA, Idempotency, Escalation & Multi-channel Notifications (Task 133)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine

from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_approval_step_task,
    recon_audit_log,
    recon_chat_message,
    recon_notification,
    recon_ocr_doc,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
    recon_webhook_outbox,
    recon_webhook_subscription,
)
from app.repo import ocr as ocr_repo
from app.schemas.approval import (
    ApprovalActionDTO,
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ApprovalScopeFilterDTO,
)
from app.services import approval_workflow as wf_svc
from app.services.menu_sync import sync_from_code
from worker.runner import ReconWorker


@pytest.fixture()
def sla_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "approval_sla.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)
    monkeypatch.setenv("RECON_OCR_STORAGE_DIR", str(tmp_path / "ocr_storage"))

    from app.core.config import get_settings

    get_settings.cache_clear()

    eng: Engine = create_engine(url)
    metadata.create_all(eng)
    sync_from_code(eng)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.approval_workflow.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.ocr_studio.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.chat.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        role_ids: dict[str, int] = {}
        for code, name, is_sys in [
            ("ADMIN", "Quản trị viên", "Y"),
            ("TEMPLATE_OWNER", "Kiểm soát viên", "N"),
            ("OPERATOR", "Vận hành", "N"),
            ("KTT", "Kế toán trưởng", "N"),
        ]:
            res = conn.execute(
                recon_role.insert().values(
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            role_ids[code] = int(res.lastrowid)

        for role_code, menus in [
            ("TEMPLATE_OWNER", ["ocr_documents", "approval_workflows", "notifications", "chat"]),
            ("OPERATOR", ["ocr_documents", "notifications", "chat"]),
            ("KTT", ["ocr_documents", "notifications", "chat"]),
        ]:
            for m in menus:
                conn.execute(
                    recon_role_menu.insert().values(
                        ROLE_ID=role_ids[role_code],
                        MENU_CODE=m,
                        GRANTED_BY="system",
                        GRANTED_AT=now,
                    )
                )

        users_meta = [
            ("admin", "Quản trị viên", "admin@reconhub.local", ["ADMIN"]),
            ("op1", "Vận hành 1", "op1@reconhub.local", ["OPERATOR"]),
            ("rev1", "Kiểm soát 1", "rev1@reconhub.local", ["TEMPLATE_OWNER"]),
            ("ktt1", "Kế toán trưởng 1", "ktt1@reconhub.local", ["KTT"]),
            ("director1", "Giám đốc 1", "director1@reconhub.local", ["ADMIN", "KTT"]),
        ]
        ctxs: dict[str, Ctx] = {}
        for uname, fname, email, rcodes in users_meta:
            ures = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=email,
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            uid = int(ures.lastrowid)
            for rc in rcodes:
                conn.execute(
                    recon_user_role.insert().values(
                        USER_ID=uid,
                        ROLE_ID=role_ids[rc],
                        ASSIGNED_BY="system",
                        ASSIGNED_AT=now,
                        CREATED_AT=now,
                    )
                )
            ctxs[uname] = Ctx(user_id=uid, username=uname, full_name=fname, roles=rcodes)

        ocr_repo.seed_default_doc_types_if_empty(conn)
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="SUB_SLA_APPROVED",
                NAME="Webhook nhận chứng từ duyệt tự động",
                TARGET_URL="https://erp.example.local/hook",
                EVENTS_JSON=["OCR_DOC_APPROVED"],
                PAYLOAD_MODE="STANDARD",
                DEST_AUTH_TYPE="NONE",
                SECRET_ENC="enc",
                ALLOW_PRIVATE_NET="Y",
                IS_ACTIVE="Y",
                TIMEOUT_SEC=10,
                MAX_RETRIES=3,
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    from app.services.webhook_outbound import invalidate_webhook_subscription_cache

    invalidate_webhook_subscription_cache()
    yield {"engine": eng, "ctxs": ctxs}
    invalidate_webhook_subscription_cache()
    eng.dispose()


def _create_invoice_doc(
    eng: Engine,
    *,
    doc_no: str,
    warnings: list[str] | None = None,
    created_by: str = "op1",
) -> int:
    now = utc_now_naive()
    with eng.begin() as conn:
        bid = ocr_repo.create_batch(
            conn,
            {
                "BATCH_NO": f"BSLA-{doc_no}",
                "DOC_TYPE_CODE": "INVOICE",
                "PROVIDER_ID": None,
                "CHANNEL_ID": None,
                "SOURCE_CHANNEL": "WEB_UI",
                "STATUS": "DONE",
                "TOTAL_FILES": 1,
                "DONE_FILES": 1,
                "FAILED_FILES": 0,
                "CREATED_BY": created_by,
                "CREATED_AT": now,
                "FINISHED_AT": now,
            },
        )
        doc_id = ocr_repo.create_doc(
            conn,
            {
                "BATCH_ID": bid,
                "FILE_NAME": f"{doc_no}.xml",
                "FILE_EXT": ".xml",
                "FILE_SIZE_BYTES": 1000,
                "FILE_SHA256": f"sha-{doc_no}",
                "STORAGE_PATH": "",
                "SOURCE_KIND": "XML",
                "DOC_TYPE_CODE": "INVOICE",
                "EXTRACTION_METHOD": "XML_DIRECT",
                "HEADER_JSON": {"doc_no": doc_no, "total_amount": "25000000"},
                "VALIDATION_JSON": {
                    "is_valid": not bool(warnings),
                    "errors": [],
                    "warnings": list(warnings or []),
                    "flagged_line_nos": [],
                },
                "CONFIDENCE_SCORE": "0.9900",
                "REVIEW_STATUS": "NEEDS_REVIEW" if warnings else "AUTO_OK",
                "APPROVAL_STATE": "NONE",
                "CREATED_BY": created_by,
                "CREATED_AT": now,
                "UPDATED_BY": created_by,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
    return doc_id


def test_sla_reminder_idempotency_and_multichannel_dispatch(
    sla_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]

    sent_mails: list[dict[str, Any]] = []

    def _fake_dispatch_mail(event_code: str, recipients: list[str], payload: Any, **kwargs: Any) -> dict[str, Any]:
        sent_mails.append({"event_code": event_code, "recipients": list(recipients), "subject": kwargs.get("custom_subject")})
        return {"ok": True, "message": "ok"}

    monkeypatch.setattr("app.services.approval_workflow.dispatch_event_mail", _fake_dispatch_mail)

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SLA_REMIND",
            name="Quy trình nhắc SLA đa kênh",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát SLA 2h",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=2,
                    sla_calendar_mode="WALL_CLOCK",
                    remind_before_minutes=30,
                    notify_channels=["IN_APP", "EMAIL", "CHAT"],
                    escalation_action="WARN_ONLY",
                )
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_id = _create_invoice_doc(eng, doc_no="HD-SLA-REM-01")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    task_id = sub.data["tasks"][0]["id"]
    due_at_iso = sub.data["tasks"][0]["due_at"]
    assert due_at_iso is not None
    due_dt = datetime.fromisoformat(due_at_iso)

    sent_mails.clear()

    # Chu kỳ 1: còn 15 phút trước hạn (< 30 phút remind_before_minutes) -> bắn nhắc 1 lần qua đủ 3 kênh
    st1 = wf_svc.process_due_approval_slas("worker-test", engine=eng, now_utc=due_dt - timedelta(minutes=15))
    assert st1["scanned"] == 1
    assert st1["reminded"] == 1
    assert st1["escalated"] == 0

    with eng.connect() as conn:
        rem_notifs = conn.execute(
            select(recon_notification).where(recon_notification.c.TYPE == "APPROVAL_SLA_REMINDER")
        ).fetchall()
        assert len(rem_notifs) == 1
        chat_msgs = conn.execute(select(recon_chat_message)).mappings().fetchall()
        assert any("Nhắc duyệt sắp quá hạn SLA" in str(m["BODY_TEXT"]) for m in chat_msgs)
    assert len(sent_mails) == 1
    assert sent_mails[0]["event_code"] == "APPROVAL_SLA_REMINDER"
    assert sent_mails[0]["recipients"] == ["rev1@reconhub.local"]

    # Chu kỳ 2: chạy lặp lại ở thời điểm sát hạn -> idempotent, KHÔNG gửi trùng!
    st2 = wf_svc.process_due_approval_slas("worker-test", engine=eng, now_utc=due_dt - timedelta(minutes=5))
    assert st2["reminded"] == 0
    assert len(sent_mails) == 1

    # Chu kỳ 3: quá hạn -> WARN_ONLY gửi cảnh báo cho rev1 + op1, kể cả khi SMTP lỗi cũng không sập worker
    def _broken_mail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("SMTP down")

    monkeypatch.setattr("app.services.approval_workflow.dispatch_event_mail", _broken_mail)
    st3 = wf_svc.process_due_approval_slas("worker-test", engine=eng, now_utc=due_dt + timedelta(minutes=5))
    assert st3["escalated"] == 1
    with eng.connect() as conn:
        esc_notifs = conn.execute(
            select(recon_notification).where(recon_notification.c.TYPE == "APPROVAL_SLA_ESCALATED")
        ).fetchall()
        assert len(esc_notifs) == 2  # rev1 và op1
        task_row = conn.execute(
            select(recon_approval_step_task).where(recon_approval_step_task.c.ID == task_id)
        ).mappings().first()
        assert task_row is not None and task_row["ESCALATED_AT"] is not None

    # Chu kỳ 4: chạy lại quá hạn -> idempotent = 0
    st4 = wf_svc.process_due_approval_slas("worker-test", engine=eng, now_utc=due_dt + timedelta(minutes=15))
    assert st4["escalated"] == 0


def test_sla_escalate_to_grants_approval_permission_to_escalated_user(sla_env: dict[str, Any]) -> None:
    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]
    director1 = sla_env["ctxs"]["director1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SLA_ESC",
            name="Quy trình chuyển cấp khi quá hạn",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát cấp 1",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=1,
                    escalation_action="ESCALATE_TO",
                    escalate_to_type="USERS",
                    escalate_to_refs=["director1"],
                )
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_id = _create_invoice_doc(eng, doc_no="HD-SLA-ESC-01")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]
    due_dt = datetime.fromisoformat(sub.data["tasks"][0]["due_at"])

    # Trước khi quá hạn: director1 chưa được phân công duyệt
    denied = wf_svc.act_on_approval_step(director1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not denied.ok

    # Worker chạy khi quá hạn -> lưu ESCALATED_TO_JSON = ["director1"]
    st = wf_svc.process_due_approval_slas("worker-esc", engine=eng, now_utc=due_dt + timedelta(minutes=2))
    assert st["escalated"] == 1

    # Sau khi chuyển cấp: director1 thấy trong danh sách chờ duyệt và phê duyệt thành công
    pending_dir = wf_svc.list_pending_for_user(director1, entity_type="OCR_DOC", engine=eng)
    assert pending_dir.ok and [r["entity_id"] for r in (pending_dir.data or [])] == [doc_id]

    approved = wf_svc.act_on_approval_step(
        director1, inst_id, ApprovalActionDTO(action="APPROVE", comment="Duyệt thay quá hạn SLA"), engine=eng
    )
    assert approved.ok and approved.data
    assert approved.data["instance"]["status"] == "APPROVED"


def test_sla_auto_skip_if_clean_and_dirty_fallback_warning(sla_env: dict[str, Any]) -> None:
    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SLA_AUTOSKIP",
            name="Quy trình tự bỏ qua nếu sạch lỗi",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Cấp 1 tự bỏ qua nếu sạch",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=1,
                    escalation_action="AUTO_SKIP_IF_CLEAN",
                ),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Cấp 2 chốt tự bỏ qua nếu sạch",
                    approver_type="USERS",
                    approver_refs=["ktt1"],
                    sla_hours=1,
                    escalation_action="AUTO_SKIP_IF_CLEAN",
                ),
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    # 1. Hồ sơ SẠCH lỗi: quá hạn Cấp 1 -> tự SKIP và mở Cấp 2; quá hạn Cấp 2 -> hoàn tất APPROVED + bắn Webhook
    clean_doc = _create_invoice_doc(eng, doc_no="HD-CLEAN-01", warnings=[])
    sub_clean = wf_svc.submit_for_approval(op1, "OCR_DOC", clean_doc, engine=eng)
    assert sub_clean.ok and sub_clean.data
    clean_inst_id = sub_clean.data["instance"]["id"]
    due_1 = datetime.fromisoformat(sub_clean.data["tasks"][0]["due_at"])

    st1 = wf_svc.process_due_approval_slas("worker-skip", engine=eng, now_utc=due_1 + timedelta(minutes=1))
    assert st1["auto_skipped"] == 1

    tl1 = wf_svc.get_entity_approval_timeline(op1, "OCR_DOC", clean_doc, engine=eng)
    assert tl1.ok and tl1.data
    assert tl1.data["instance"]["status"] == "IN_PROGRESS"
    assert tl1.data["instance"]["current_step_no"] == 2
    step2_task = next(t for t in tl1.data["current_round_tasks"] if t["step_no"] == 2)
    assert step2_task["status"] == "PENDING" and step2_task["due_at"] is not None

    due_2 = datetime.fromisoformat(step2_task["due_at"])
    st2 = wf_svc.process_due_approval_slas("worker-skip", engine=eng, now_utc=due_2 + timedelta(minutes=1))
    assert st2["auto_skipped"] == 1

    with eng.connect() as conn:
        doc_row = conn.execute(select(recon_ocr_doc).where(recon_ocr_doc.c.ID == clean_doc)).mappings().first()
        assert doc_row is not None
        assert doc_row["REVIEW_STATUS"] == "APPROVED"
        assert doc_row["APPROVAL_STATE"] == "APPROVED"
        wb = conn.execute(select(recon_webhook_outbox)).fetchall()
        assert len(wb) == 1

    # 2. Hồ sơ CÓ CẢNH BÁO hậu kiểm: quá hạn Cấp 1 -> KHÔNG tự bỏ qua, lùi về WARN_ONLY
    dirty_doc = _create_invoice_doc(eng, doc_no="HD-DIRTY-01", warnings=["Chênh lệch thuế VAT"])
    sub_dirty = wf_svc.submit_for_approval(op1, "OCR_DOC", dirty_doc, engine=eng)
    assert sub_dirty.ok and sub_dirty.data
    dirty_inst_id = sub_dirty.data["instance"]["id"]
    due_dirty = datetime.fromisoformat(sub_dirty.data["tasks"][0]["due_at"])

    st_dirty = wf_svc.process_due_approval_slas("worker-skip", engine=eng, now_utc=due_dirty + timedelta(minutes=1))
    assert st_dirty["auto_skipped"] == 0
    assert st_dirty["escalated"] == 1

    tl_dirty = wf_svc.get_entity_approval_timeline(op1, "OCR_DOC", dirty_doc, engine=eng)
    assert tl_dirty.ok and tl_dirty.data
    assert tl_dirty.data["instance"]["status"] == "IN_PROGRESS"
    assert tl_dirty.data["instance"]["current_step_no"] == 1
    with eng.connect() as conn:
        audits = conn.execute(
            select(recon_audit_log).where(
                recon_audit_log.c.ENTITY == "RECON_APPROVAL_INSTANCE",
                recon_audit_log.c.ENTITY_ID == str(dirty_inst_id),
                recon_audit_log.c.ACTION == "SLA_AUTO_SKIP_FALLBACK_WARN",
            )
        ).fetchall()
        assert len(audits) == 1

    # 3. Kiểm tra tích hợp ReconWorker.run_integration_cycle trả khóa approval_sla_*
    worker = ReconWorker(poll_interval=0.1, engine=eng)
    cycle_stats = worker.run_integration_cycle()
    assert "approval_sla_reminded" in cycle_stats
    assert "approval_sla_escalated" in cycle_stats
    assert clean_inst_id != dirty_inst_id


def test_sla_worker_none_action_and_escalated_tasks_leave_scan_window(sla_env: dict[str, Any]) -> None:
    """Finding #1: task quá hạn (kể cả escalation_action=NONE) sau khi xử lý phải có ESCALATED_AT và rời cửa sổ quét."""
    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SLA_NONE_ACTION",
            name="Quy trình SLA không leo thang",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát SLA NONE",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=1,
                    escalation_action="NONE",
                )
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_id = _create_invoice_doc(eng, doc_no="HD-SLA-NONE-01")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    task_id = sub.data["tasks"][0]["id"]
    due_dt = datetime.fromisoformat(sub.data["tasks"][0]["due_at"])

    # Lần quét 1 sau khi quá hạn: đánh dấu ESCALATED_AT để rời cửa sổ quét, không gửi thông báo, escalated == 0
    st1 = wf_svc.process_due_approval_slas("worker-none", engine=eng, now_utc=due_dt + timedelta(minutes=5))
    assert st1["scanned"] == 1
    assert st1["escalated"] == 0
    with eng.connect() as conn:
        t_row = conn.execute(
            select(recon_approval_step_task).where(recon_approval_step_task.c.ID == task_id)
        ).mappings().first()
        assert t_row is not None and t_row["ESCALATED_AT"] is not None
        esc_notifs = conn.execute(
            select(recon_notification).where(recon_notification.c.TYPE == "APPROVAL_SLA_ESCALATED")
        ).fetchall()
        assert len(esc_notifs) == 0

    # Lần quét 2: task đã có ESCALATED_AT KHÔNG còn nằm trong cửa sổ list_pending_tasks_with_sla (scanned == 0)
    st2 = wf_svc.process_due_approval_slas("worker-none", engine=eng, now_utc=due_dt + timedelta(minutes=10))
    assert st2["scanned"] == 0


def test_sla_auto_skip_concurrency_conflict_rolls_back_only_conflicted_task(
    sla_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #2: xung đột STALE_DATA trên 1 task AUTO_SKIP_IF_CLEAN chỉ rollback savepoint task đó, không làm hỏng cả lô."""
    from app.repo import approval_repo

    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SLA_RACE",
            name="Quy trình test xung đột auto-skip",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Cấp 1 auto-skip",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=1,
                    escalation_action="AUTO_SKIP_IF_CLEAN",
                ),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Cấp 2 tiếp theo",
                    approver_type="USERS",
                    approver_refs=["ktt1"],
                    sla_hours=4,
                    escalation_action="WARN_ONLY",
                ),
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_a = _create_invoice_doc(eng, doc_no="HD-RACE-A", warnings=[])
    doc_b = _create_invoice_doc(eng, doc_no="HD-RACE-B", warnings=[])
    sub_a = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_a, engine=eng)
    sub_b = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_b, engine=eng)
    assert sub_a.ok and sub_a.data and sub_b.ok and sub_b.data
    inst_a = sub_a.data["instance"]["id"]
    inst_b = sub_b.data["instance"]["id"]
    task_a1 = sub_a.data["tasks"][0]["id"]
    due_dt = datetime.fromisoformat(sub_b.data["tasks"][0]["due_at"])

    # Giả lập doc_a bị thay đổi đồng thời đúng lúc update_instance -> trả 0 cho inst_a, bình thường cho inst_b
    orig_update_inst = approval_repo.update_instance

    def _patched_update_instance(conn: Any, instance_id: int, values: dict[str, Any], **kwargs: Any) -> int:
        if int(instance_id) == int(inst_a):
            return 0
        return orig_update_inst(conn, instance_id, values, **kwargs)

    monkeypatch.setattr(approval_repo, "update_instance", _patched_update_instance)

    # Xóa thông báo lúc submit để kiểm tra chính xác thông báo phát sau worker
    with eng.begin() as conn:
        conn.execute(recon_notification.delete())

    stats = wf_svc.process_due_approval_slas("worker-race", engine=eng, now_utc=due_dt + timedelta(minutes=5))
    assert stats["scanned"] == 2
    assert stats["auto_skipped"] == 1
    assert stats["escalated"] == 1

    # doc_a phải được rollback nguyên vẹn trong savepoint (ESCALATED_AT vẫn None, Cấp 1 vẫn PENDING, không bắn thông báo)
    with eng.connect() as conn:
        t_a = conn.execute(
            select(recon_approval_step_task).where(recon_approval_step_task.c.ID == task_a1)
        ).mappings().first()
        assert t_a is not None
        assert t_a["STATUS"] == "PENDING"
        assert t_a["ESCALATED_AT"] is None

        notifs = conn.execute(select(recon_notification)).mappings().fetchall()
        assert len(notifs) == 1
        assert int(notifs[0]["RELATED_ID"]) == doc_b

    # doc_b phải chuyển sang Cấp 2 PENDING thành công
    tl_b = wf_svc.get_entity_approval_timeline(op1, "OCR_DOC", doc_b, engine=eng)
    assert tl_b.ok and tl_b.data
    assert tl_b.data["instance"]["id"] == inst_b
    assert tl_b.data["instance"]["current_step_no"] == 2


def test_step2_activation_resets_created_at_preventing_premature_sla_warning(sla_env: dict[str, Any]) -> None:
    """Finding #3: kích hoạt Cấp 2 (qua APPROVE hoặc AUTO_SKIP_IF_CLEAN) phải đặt CREATED_AT=now để không báo WARNING sớm."""
    from app.engine.approval_sla import classify_sla_urgency

    eng = sla_env["engine"]
    admin = sla_env["ctxs"]["admin"]
    op1 = sla_env["ctxs"]["op1"]
    rev1 = sla_env["ctxs"]["rev1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_STEP2_CREATED_AT",
            name="Quy trình 2 cấp kiểm tra CREATED_AT Cấp 2",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Cấp 1",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                    sla_hours=4,
                    remind_before_minutes=30,
                    escalation_action="AUTO_SKIP_IF_CLEAN",
                ),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Cấp 2",
                    approver_type="USERS",
                    approver_refs=["ktt1"],
                    sla_hours=4,
                    remind_before_minutes=30,
                    escalation_action="WARN_ONLY",
                ),
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    # 1. Nhánh duyệt thủ công Cấp 1 sau 12 giờ kể từ lúc tạo
    doc_manual = _create_invoice_doc(eng, doc_no="HD-S2-MAN-01")
    sub_m = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_manual, engine=eng)
    assert sub_m.ok and sub_m.data
    inst_m = sub_m.data["instance"]["id"]
    old_ts = utc_now_naive() - timedelta(hours=12)
    with eng.begin() as conn:
        conn.execute(
            recon_approval_step_task.update()
            .where(recon_approval_step_task.c.INSTANCE_ID == inst_m)
            .values(CREATED_AT=old_ts)
        )

    act_m = wf_svc.act_on_approval_step(rev1, inst_m, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert act_m.ok and act_m.data
    step2_m = next(t for t in act_m.data["tasks"] if t["step_no"] == 2)
    s2_m_created = datetime.fromisoformat(step2_m["created_at"])
    s2_m_due = datetime.fromisoformat(step2_m["due_at"])
    assert s2_m_created > old_ts + timedelta(hours=11)
    assert s2_m_due - s2_m_created == timedelta(hours=4)
    urg_m = classify_sla_urgency(
        s2_m_due, now_utc=s2_m_created + timedelta(minutes=1), started_at=s2_m_created, remind_before_minutes=30
    )
    assert urg_m["status"] == "ON_TRACK"

    # 2. Nhánh AUTO_SKIP_IF_CLEAN Cấp 1 sau khi quá hạn
    doc_auto = _create_invoice_doc(eng, doc_no="HD-S2-AUTO-01")
    sub_a = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_auto, engine=eng)
    assert sub_a.ok and sub_a.data
    due_a1 = datetime.fromisoformat(sub_a.data["tasks"][0]["due_at"])
    skip_now = due_a1 + timedelta(hours=8)

    st = wf_svc.process_due_approval_slas("worker-s2", engine=eng, now_utc=skip_now)
    assert st["auto_skipped"] == 1
    tl_a = wf_svc.get_entity_approval_timeline(op1, "OCR_DOC", doc_auto, engine=eng)
    assert tl_a.ok and tl_a.data
    step2_a = next(t for t in tl_a.data["current_round_tasks"] if t["step_no"] == 2)
    s2_a_created = datetime.fromisoformat(step2_a["created_at"])
    s2_a_due = datetime.fromisoformat(step2_a["due_at"])
    assert s2_a_created == skip_now
    assert s2_a_due - s2_a_created == timedelta(hours=4)
    urg_a = classify_sla_urgency(
        s2_a_due, now_utc=skip_now + timedelta(minutes=1), started_at=s2_a_created, remind_before_minutes=30
    )
    assert urg_a["status"] == "ON_TRACK"
