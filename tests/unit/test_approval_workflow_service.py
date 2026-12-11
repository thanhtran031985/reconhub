"""Unit tests Bước 3 — Repository & Service Quản trị + Vòng đời Phê duyệt nối OCR Studio."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine

from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_approval_step_task,
    recon_audit_log,
    recon_data_source,
    recon_dataset,
    recon_issue,
    recon_notification,
    recon_ocr_doc,
    recon_ocr_doc_type,
    recon_result_row,
    recon_role,
    recon_role_menu,
    recon_run,
    recon_template,
    recon_user,
    recon_user_role,
    recon_webhook_outbox,
    recon_webhook_subscription,
)
from app.repo import ocr as ocr_repo
from app.schemas.approval import (
    ApprovalActionDTO,
    ApprovalAdminReassignDTO,
    ApprovalBulkApproveDTO,
    ApprovalDelegationSaveDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ApprovalPostActionDTO,
    ApprovalScopeFilterDTO,
    ConditionGroupDTO,
    ConditionLeafDTO,
)
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO
from app.schemas.errors import ErrorCode
from app.schemas.ocr import OcrDocReviewUpdateDTO, OcrLineDTO
from app.services import approval_workflow as wf_svc
from app.services import issue as issue_svc
from app.services import ocr_studio as ocr_svc
from app.services.dataset import create_dataset
from app.services.menu_sync import sync_from_code


@pytest.fixture()
def wf_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "approval_svc.db"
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
    monkeypatch.setattr("app.services.dataset.get_recon_engine", lambda: eng)
    monkeypatch.setattr("app.services.issue.get_recon_engine", lambda: eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        # Roles
        role_ids: dict[str, int] = {}
        for code, name, is_sys in [
            ("ADMIN", "Quản trị viên", "Y"),
            ("TEMPLATE_OWNER", "Chủ template", "N"),
            ("OPERATOR", "Chuyên viên vận hành", "N"),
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

        # Grant menus to roles
        for role_code, menus in [
            ("TEMPLATE_OWNER", ["ocr_documents", "approval_workflows", "notifications", "issue"]),
            ("OPERATOR", ["ocr_documents", "notifications", "issue"]),
            ("KTT", ["ocr_documents", "notifications", "issue"]),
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

        # Users
        users_meta = [
            ("admin", "Quản trị viên", ["ADMIN"]),
            ("op1", "Vận hành 1", ["OPERATOR"]),
            ("rev1", "Kiểm soát 1", ["TEMPLATE_OWNER"]),
            ("rev2", "Kiểm soát 2", ["TEMPLATE_OWNER"]),
            ("ktt1", "Kế toán trưởng 1", ["KTT"]),
            ("director1", "Giám đốc 1", ["ADMIN", "KTT"]),
        ]
        ctxs: dict[str, Ctx] = {}
        for uname, fname, rcodes in users_meta:
            ures = conn.execute(
                recon_user.insert().values(
                    USERNAME=uname,
                    FULL_NAME=fname,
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

        # Seed default OCR doc types
        ocr_repo.seed_default_doc_types_if_empty(conn)

        # Register Outbound Webhook subscription for OCR_DOC_APPROVED
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="SUB_OCR_APPROVED",
                NAME="ERP Nhận hóa đơn đã duyệt",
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


def _create_sample_invoice_doc(
    eng: Engine,
    *,
    doc_no: str = "HD-2026-001",
    total_amount: str = "25000000",
    review_status: str = "AUTO_OK",
    warnings: list[str] | None = None,
    created_by: str = "op1",
) -> int:
    now = utc_now_naive()
    with eng.begin() as conn:
        bid = ocr_repo.create_batch(
            conn,
            {
                "BATCH_NO": f"B-{doc_no}",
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
                "FILE_SIZE_BYTES": 1200,
                "FILE_SHA256": f"sha-{doc_no}",
                "STORAGE_PATH": "",
                "SOURCE_KIND": "XML",
                "DOC_TYPE_CODE": "INVOICE",
                "EXTRACTION_METHOD": "XML_DIRECT",
                "HEADER_JSON": {
                    "doc_no": doc_no,
                    "doc_date": "2026-12-10",
                    "seller_name": "Cong ty TNHH ABC",
                    "seller_tax_code": "0101234567",
                    "subtotal_amount": total_amount,
                    "tax_amount": "0",
                    "total_amount": total_amount,
                },
                "VALIDATION_JSON": {
                    "is_valid": not bool(warnings),
                    "errors": [],
                    "warnings": list(warnings or []),
                    "flagged_line_nos": [],
                },
                "CONFIDENCE_SCORE": "0.9800",
                "REVIEW_STATUS": review_status,
                "APPROVAL_STATE": "NONE",
                "CREATED_BY": created_by,
                "CREATED_AT": now,
                "UPDATED_BY": created_by,
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        ocr_repo.replace_doc_lines(
            conn,
            doc_id,
            [
                {
                    "line_no": 1,
                    "item_code": "SP01",
                    "item_name": "Dich vu phan mem",
                    "unit": "Goi",
                    "qty": "1",
                    "unit_price": total_amount,
                    "discount": "0",
                    "tax_rate": "0",
                    "line_amount": total_amount,
                    "needs_review": False,
                }
            ],
        )
    return doc_id


def test_policy_crud_rbac_clone_delete_and_dry_run(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    owner = wf_env["ctxs"]["rev1"]

    # Seed tự động quy trình mẫu nháp khi gọi list_policies
    listed = wf_svc.list_policies(owner, engine=eng)
    assert listed.ok and listed.data
    assert any(p["code"] == "WF_OCR_INVOICE_2STEP" and not p["is_active"] for p in listed.data)

    # Catalog trả trường động từ HEADER_SCHEMA_JSON + biến hệ thống
    cat = wf_svc.get_rule_builder_catalog(owner, doc_type_codes=["INVOICE"], engine=eng)
    assert cat.ok and cat.data
    field_keys = {f["key"] for f in cat.data["fields"]}
    assert {"total_amount", "seller_tax_code", "confidence_score", "has_validation_warning"}.issubset(field_keys)
    assert cat.data["can_edit"] is False

    # TEMPLATE_OWNER không được lưu quy trình (server-side RBAC)
    dto = ApprovalPolicySaveDTO(
        code="WF_TEST_CRUD",
        name="Quy trình test CRUD",
        entity_type="OCR_DOC",
        scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
        priority=5,
        is_active=True,
        steps=[
            ApprovalPolicyStepDTO(
                step_no=1,
                step_name="Kiểm soát",
                approver_type="ROLE",
                approver_refs=["TEMPLATE_OWNER"],
            )
        ],
    )
    denied = wf_svc.save_policy_with_steps(owner, dto, engine=eng)
    assert not denied.ok and denied.code == ErrorCode.FORBIDDEN

    # ADMIN tạo thành công
    created = wf_svc.save_policy_with_steps(admin, dto, engine=eng)
    assert created.ok and created.data
    pid = created.data["id"]

    # Trùng mã bị chặn
    dup = wf_svc.save_policy_with_steps(admin, dto, engine=eng)
    assert not dup.ok and dup.code == ErrorCode.APPROVAL_POLICY_DUPLICATE

    # Nhân bản & Dry-run (TEMPLATE_OWNER được chạy Dry-run)
    cloned = wf_svc.clone_policy(admin, pid, engine=eng)
    assert cloned.ok and cloned.data and cloned.data["code"] == "WF_TEST_CRUD_COPY"
    assert cloned.data["is_active"] is False

    sim = wf_svc.dry_run_policy(
        owner,
        pid,
        ApprovalDryRunRequestDTO(doc_type_code="INVOICE", submitter_username="op1", sample_payload={"total_amount": "80000000"}),
        engine=eng,
    )
    assert sim.ok and sim.data and sim.data["will_trigger"] is True
    assert sim.data["steps"][0]["sim_status"] == "WILL_RUN"

    # Xóa bản sao chưa phát sinh phiên -> thành công
    deleted = wf_svc.delete_policy(admin, cloned.data["id"], engine=eng)
    assert deleted.ok


def test_3step_chain_with_middle_skip_and_final_webhook_only(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    # Quy trình 3 cấp: Cấp 2 tự SKIP khi total_amount < 50M
    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_3STEP_SKIP",
            name="Duyệt 3 cấp có bỏ qua cấp giữa",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="STRICT_FOUR_EYES",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"]),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Phó phòng",
                    approver_type="USERS",
                    approver_refs=["admin"],
                    skip_condition=ConditionGroupDTO(
                        logic="ALL",
                        rules=[ConditionLeafDTO(field="total_amount", op="LT", value="50000000")],
                    ),
                ),
                ApprovalPolicyStepDTO(step_no=3, step_name="Kế toán trưởng", approver_type="ROLE", approver_refs=["KTT"]),
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-SKIP-01", total_amount="30000000")

    # Vượt rào duyệt 1 bước khi có quy trình khớp -> bị chặn
    direct_attempt = ocr_svc.update_ocr_doc_review(
        op1,
        doc_id,
        OcrDocReviewUpdateDTO(header={"doc_no": "HD-SKIP-01", "total_amount": "30000000"}, lines=[], review_status="APPROVED", row_version=1),
        engine=eng,
    )
    assert not direct_attempt.ok and direct_attempt.code == ErrorCode.APPROVAL_INVALID_STATE

    # Operator trình duyệt
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]
    assert sub.data["instance"]["current_step_no"] == 1
    tasks_by_no = {t["step_no"]: t for t in sub.data["tasks"]}
    assert tasks_by_no[1]["status"] == "PENDING"
    assert tasks_by_no[2]["status"] == "SKIPPED"
    assert tasks_by_no[3]["status"] == "WAITING"

    # Khóa chỉnh sửa OCR khi đang IN_PROGRESS
    locked = ocr_svc.update_ocr_doc_review(
        op1,
        doc_id,
        OcrDocReviewUpdateDTO(header={"doc_no": "HD-EDIT"}, lines=[], row_version=2),
        engine=eng,
    )
    assert not locked.ok and locked.code == ErrorCode.APPROVAL_DOC_LOCKED

    # Bộ lọc Chờ tôi duyệt: rev1 thấy doc_id, op1 & ktt1 chưa thấy
    pending_rev1 = ocr_svc.list_ocr_docs(rev1, approval_filter="PENDING_MY_APPROVAL", engine=eng)
    assert pending_rev1.ok and [d["id"] for d in (pending_rev1.data or [])] == [doc_id]
    pending_ktt = ocr_svc.list_ocr_docs(ktt1, approval_filter="PENDING_MY_APPROVAL", engine=eng)
    assert pending_ktt.ok and pending_ktt.data == []

    # Cấp 1 (rev1) phê duyệt -> nhảy thẳng sang Cấp 3 (bỏ qua Cấp 2 đã SKIPPED), CHƯA bắn Webhook
    act1 = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert act1.ok and act1.data
    assert act1.data["instance"]["status"] == "IN_PROGRESS"
    assert act1.data["instance"]["current_step_no"] == 3
    with eng.connect() as conn:
        wb_count_mid = conn.execute(select(recon_webhook_outbox)).fetchall()
        assert len(wb_count_mid) == 0

    # Không thể thu hồi sau khi Cấp 1 đã duyệt
    rec_denied = wf_svc.recall_submission(op1, inst_id, engine=eng)
    assert not rec_denied.ok and rec_denied.code == ErrorCode.APPROVAL_INVALID_STATE

    # Cấp 3 (ktt1) phê duyệt -> hoàn tất APPROVED + bắn đúng 1 sự kiện OCR_DOC_APPROVED
    act3 = wf_svc.act_on_approval_step(ktt1, inst_id, ApprovalActionDTO(action="APPROVE", comment="Hợp lệ"), engine=eng)
    assert act3.ok and act3.data
    assert act3.data["instance"]["status"] == "APPROVED"
    assert act3.data["webhook_enqueued_count"] == 1
    with eng.connect() as conn:
        wb_rows = conn.execute(select(recon_webhook_outbox)).mappings().fetchall()
        assert len(wb_rows) == 1
        assert wb_rows[0]["EVENT_TYPE"] == "OCR_DOC_APPROVED"
        # Thông báo chuông đã bắn cho rev1, ktt1 và op1
        notifs = conn.execute(select(recon_notification)).mappings().fetchall()
        assert len(notifs) >= 3


def test_all_mode_requires_two_approvers_and_maker_checker(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    rev2 = wf_env["ctxs"]["rev2"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ALL_MODE",
            name="Đồng thuận ALL 2 người",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="NO_SELF_APPROVE",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Đồng duyệt 2 kiểm soát viên",
                    approver_type="USERS",
                    approver_refs=["rev1", "rev2"],
                    approval_mode="ALL",
                )
            ],
        ),
        engine=eng,
    )
    assert saved.ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-ALL-01", total_amount="15000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # Người không được phân công bị chặn
    unassigned = wf_svc.act_on_approval_step(op1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not unassigned.ok and unassigned.code == ErrorCode.APPROVAL_NOT_ASSIGNED

    # rev1 ký trước -> vẫn IN_PROGRESS chờ rev2
    a1 = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a1.ok and a1.data
    assert a1.data["instance"]["status"] == "IN_PROGRESS"

    # rev1 ký lặp lần 2 -> bị chặn
    dup_sign = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not dup_sign.ok and dup_sign.code == ErrorCode.APPROVAL_INVALID_STATE

    # rev2 ký -> hoàn tất APPROVED
    a2 = wf_svc.act_on_approval_step(rev2, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a2.ok and a2.data
    assert a2.data["instance"]["status"] == "APPROVED"

    # Kiểm tra Maker-Checker NO_SELF_APPROVE khi rev1 tự trình
    doc2 = _create_sample_invoice_doc(eng, doc_no="HD-MC-02", total_amount="12000000", created_by="rev1")
    sub2 = wf_svc.submit_for_approval(rev1, "OCR_DOC", doc2, engine=eng)
    assert sub2.ok and sub2.data
    self_app = wf_svc.act_on_approval_step(rev1, sub2.data["instance"]["id"], ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not self_app.ok and self_app.code == ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION


def test_send_back_submitter_round2_and_previous_step_and_policy_version_isolation(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    saved = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SENDBACK",
            name="Quy trình 2 cấp test trả về",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="STRICT_FOUR_EYES",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    send_back_target="SUBMITTER",
                ),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Kế toán trưởng",
                    approver_type="ROLE",
                    approver_refs=["KTT"],
                    send_back_target="PREVIOUS_STEP",
                ),
            ],
        ),
        engine=eng,
    )
    assert saved.ok and saved.data
    pid = saved.data["id"]

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-SB-01", total_amount="60000000")
    sub1 = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub1.ok and sub1.data
    inst_id = sub1.data["instance"]["id"]
    assert sub1.data["instance"]["policy_version"] == 1

    # Quy trình ĐANG BẬT -> chặn sửa trực tiếp và chặn xóa ở tầng Service (phải Tạm ngưng trước)
    upd_blocked = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            id=pid,
            code="WF_SENDBACK",
            name="Cố sửa khi đang bật",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            row_version=saved.data["row_version"],
            steps=[ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"])],
        ),
        engine=eng,
    )
    assert not upd_blocked.ok and upd_blocked.code == ErrorCode.APPROVAL_INVALID_STATE

    del_active_blocked = wf_svc.delete_policy(admin, pid, engine=eng)
    assert not del_active_blocked.ok and del_active_blocked.code == ErrorCode.APPROVAL_INVALID_STATE

    # Admin bấm Tạm ngưng -> mở khóa sửa; sửa cấu trúc khi đã có instance -> POLICY_VERSION tăng lên 2, không làm hỏng phiên đang chạy!
    paused = wf_svc.toggle_policy_active(admin, pid, is_active=False, row_version=saved.data["row_version"], engine=eng)
    assert paused.ok and paused.data and paused.data["is_active"] is False

    # Sau khi Tạm ngưng, xóa quy trình đã có instance -> vẫn bị chặn bởi APPROVAL_POLICY_IN_USE
    del_blocked = wf_svc.delete_policy(admin, pid, engine=eng)
    assert not del_blocked.ok and del_blocked.code == ErrorCode.APPROVAL_POLICY_IN_USE

    upd = wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            id=pid,
            code="WF_SENDBACK",
            name="Quy trình 2 cấp test trả về (đã sửa)",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="STRICT_FOUR_EYES",
            is_active=True,
            row_version=paused.data["row_version"],
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát mới", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"]),
                ApprovalPolicyStepDTO(step_no=2, step_name="KTT mới", approver_type="ROLE", approver_refs=["KTT"]),
                ApprovalPolicyStepDTO(step_no=3, step_name="Giám đốc mới", approver_type="USERS", approver_refs=["director1"]),
            ],
        ),
        engine=eng,
    )
    assert upd.ok and upd.data and upd.data["policy_version"] == 2

    # SEND_BACK không có lý do -> bị chặn
    sb_no_comment = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="SEND_BACK"), engine=eng)
    assert not sb_no_comment.ok and sb_no_comment.code == ErrorCode.APPROVAL_COMMENT_REQUIRED

    # Cấp 1 trả về Người trình (SUBMITTER) -> mở khóa cho op1 sửa dữ liệu OCR
    sb1 = wf_svc.act_on_approval_step(
        rev1, inst_id, ApprovalActionDTO(action="SEND_BACK", comment="Sai số hóa đơn"), engine=eng
    )
    assert sb1.ok and sb1.data
    assert sb1.data["instance"]["status"] == "SENT_BACK"

    # Bộ lọc Bị trả về sửa trả về doc_id
    sb_docs = ocr_svc.list_ocr_docs(op1, approval_filter="SENT_BACK", engine=eng)
    assert sb_docs.ok and [d["id"] for d in (sb_docs.data or [])] == [doc_id]

    # op1 sửa chứng từ thành công sau khi được mở khóa
    det = ocr_svc.get_ocr_doc_detail(op1, doc_id, engine=eng)
    assert det.ok and det.data
    edited = ocr_svc.update_ocr_doc_review(
        op1,
        doc_id,
        OcrDocReviewUpdateDTO(
            header={**det.data["header"], "doc_no": "HD-SB-01-FIXED"},
            lines=[
                OcrLineDTO(
                    line_no=1,
                    item_code="SP01",
                    item_name="Dich vu phan mem",
                    unit="Goi",
                    qty="1",
                    unit_price="60000000",
                    discount="0",
                    tax_rate="0",
                    line_amount="60000000",
                )
            ],
            row_version=det.data["row_version"],
        ),
        engine=eng,
    )
    assert edited.ok

    # op1 trình lại -> ROUND_NO == 2, vẫn giữ snapshot v1 (2 cấp)!
    sub2 = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub2.ok and sub2.data
    assert sub2.data["instance"]["round_no"] == 2
    assert sub2.data["instance"]["policy_version"] == 1

    # Cấp 1 duyệt -> Cấp 2 trả về PREVIOUS_STEP (về Cấp 1 trong cùng vòng 2)
    assert wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng).ok
    sb_prev = wf_svc.act_on_approval_step(
        ktt1, inst_id, ApprovalActionDTO(action="SEND_BACK", comment="Kiểm tra lại MST"), engine=eng
    )
    assert sb_prev.ok and sb_prev.data
    assert sb_prev.data["instance"]["status"] == "IN_PROGRESS"
    assert sb_prev.data["instance"]["current_step_no"] == 1
    assert sb_prev.data["instance"]["round_no"] == 2

    # Cấp 1 duyệt lại -> Cấp 2 duyệt -> hoàn tất trên snapshot v1 (2 cấp, không cần cấp 3 của v2!)
    assert wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng).ok
    fin = wf_svc.act_on_approval_step(ktt1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert fin.ok and fin.data and fin.data["instance"]["status"] == "APPROVED"


def test_recall_auto_push_dataset_and_backward_compat_1step(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    # 1. Không có quy trình nào đang bật -> duyệt 1 bước trực tiếp vẫn hoạt động 100% tương thích ngược
    doc_direct = _create_sample_invoice_doc(eng, doc_no="HD-1STEP", total_amount="10000000", created_by="rev1")
    res_direct = ocr_svc.update_ocr_doc_review(
        rev1,
        doc_direct,
        OcrDocReviewUpdateDTO(
            header={"doc_no": "HD-1STEP", "total_amount": "10000000"},
            lines=[],
            review_status="APPROVED",
            row_version=1,
        ),
        engine=eng,
    )
    assert res_direct.ok and res_direct.data and res_direct.data["review_status"] == "APPROVED"

    # 2. Tạo Dataset đích gắn cho INVOICE + quy trình bật auto_push_dataset=True
    ds_res = create_dataset(
        admin,
        DatasetCreateDTO(
            code="OCR_INV_APPR",
            name="Dataset Hóa đơn đã duyệt",
            columns=[
                DatasetColSpec(col_name="OCR_DOC_ID", label="Doc ID", data_type="STRING"),
                DatasetColSpec(col_name="DOC_NO", label="Số HĐ", data_type="STRING"),
                DatasetColSpec(col_name="TOTAL_AMOUNT", label="Tổng tiền", data_type="STRING"),
            ],
        ),
    )
    assert ds_res.ok and ds_res.data
    ds_id = ds_res.data["id"]
    with eng.begin() as conn:
        conn.execute(
            recon_ocr_doc_type.update().where(recon_ocr_doc_type.c.CODE == "INVOICE").values(TARGET_DATASET_ID=ds_id)
        )

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_AUTO_PUSH",
            name="Duyệt 1 cấp tự đẩy Dataset",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            post_action=ApprovalPostActionDTO(emit_webhook=True, auto_push_dataset=True),
            is_active=True,
            steps=[ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"])],
        ),
        engine=eng,
    ).ok

    doc2 = _create_sample_invoice_doc(eng, doc_no="HD-PUSH-01", total_amount="22000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc2, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # Thu hồi trình khi Cấp 1 chưa xử lý -> mở khóa doc2
    rec = wf_svc.recall_submission(op1, inst_id, note="Cần bổ sung dòng hàng", engine=eng)
    assert rec.ok and rec.data and rec.data["instance"]["status"] == "CANCELLED"

    # Trình lại & duyệt -> tự đẩy dữ liệu vào Dataset đích
    sub_again = wf_svc.submit_for_approval(op1, "OCR_DOC", doc2, engine=eng)
    assert sub_again.ok and sub_again.data
    fin = wf_svc.act_on_approval_step(rev1, sub_again.data["instance"]["id"], ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert fin.ok and fin.data
    assert fin.data["auto_pushed_dataset_id"] == ds_id
    with eng.connect() as conn:
        tbl_name = conn.execute(select(recon_dataset.c.TABLE_NAME).where(recon_dataset.c.ID == ds_id)).scalar_one()
        pushed_cnt = conn.execute(text(f'SELECT COUNT(*) FROM "{tbl_name}"')).scalar_one()
        assert int(pushed_cnt) == 1


def test_auto_on_clean_ocr_and_reject_and_override_comment(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_AUTO_CLEAN",
            name="Tự động trình khi OCR sạch lỗi",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            trigger_mode="AUTO_ON_CLEAN_OCR",
            priority=1,
            require_comment_on_override=True,
            is_active=True,
            steps=[ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"])],
        ),
        engine=eng,
    ).ok

    # Tạo chứng từ AUTO_OK sạch lỗi rồi kích hoạt maybe_auto_submit_clean_ocr_in_tx
    doc_clean = _create_sample_invoice_doc(eng, doc_no="HD-AUTO-01", total_amount="18000000", review_status="AUTO_OK")
    with eng.begin() as conn:
        auto_inst_id, notifs, auto_push_ds_id = wf_svc.maybe_auto_submit_clean_ocr_in_tx(conn, doc_clean, actor="op1")
    assert auto_inst_id is not None
    assert auto_push_ds_id is None
    assert len(notifs) == 1
    wf_svc._fire_notifications(eng, notifs)

    # Từ chối bắt buộc có lý do
    rej_no_note = wf_svc.act_on_approval_step(rev1, auto_inst_id, ApprovalActionDTO(action="REJECT"), engine=eng)
    assert not rej_no_note.ok and rej_no_note.code == ErrorCode.APPROVAL_COMMENT_REQUIRED
    rej_ok = wf_svc.act_on_approval_step(
        rev1, auto_inst_id, ApprovalActionDTO(action="REJECT", comment="Hóa đơn trùng kỳ trước"), engine=eng
    )
    assert rej_ok.ok and rej_ok.data and rej_ok.data["instance"]["status"] == "REJECTED"

    # Chứng từ có cảnh báo hậu kiểm -> yêu cầu ghi chú khi APPROVE nếu require_comment_on_override=True
    doc_warn = _create_sample_invoice_doc(
        eng, doc_no="HD-WARN-01", total_amount="19000000", review_status="NEEDS_REVIEW", warnings=["Lệch VAT 1 đồng"]
    )
    sub_w = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_warn, engine=eng)
    assert sub_w.ok and sub_w.data
    w_inst_id = sub_w.data["instance"]["id"]

    app_no_note = wf_svc.act_on_approval_step(rev1, w_inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not app_no_note.ok and app_no_note.code == ErrorCode.APPROVAL_COMMENT_REQUIRED
    app_ok = wf_svc.act_on_approval_step(
        rev1, w_inst_id, ApprovalActionDTO(action="APPROVE", comment="Đã xác minh làm tròn VAT"), engine=eng
    )
    assert app_ok.ok and app_ok.data and app_ok.data["instance"]["status"] == "APPROVED"


def test_snapshot_mismatch_blocks_approve_but_allows_send_back_and_reject(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_SHA_CHECK",
            name="Quy trình kiểm tra SHA-256",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                )
            ],
        ),
        engine=eng,
    ).ok

    # Chứng từ 1: lệch SHA-256 -> chặn APPROVE, nhưng SEND_BACK vẫn thành công để giải phóng chứng từ
    doc1 = _create_sample_invoice_doc(eng, doc_no="HD-SHA-01", total_amount="20000000")
    sub1 = wf_svc.submit_for_approval(op1, "OCR_DOC", doc1, engine=eng)
    assert sub1.ok and sub1.data
    inst1_id = sub1.data["instance"]["id"]

    with eng.begin() as conn:
        conn.execute(
            recon_ocr_doc.update()
            .where(recon_ocr_doc.c.ID == doc1)
            .values(HEADER_JSON={"doc_no": "HD-SHA-01-TAMPERED", "total_amount": "99999999"})
        )

    app_mismatch = wf_svc.act_on_approval_step(rev1, inst1_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not app_mismatch.ok and app_mismatch.code == ErrorCode.APPROVAL_SNAPSHOT_MISMATCH

    sb_ok = wf_svc.act_on_approval_step(
        rev1,
        inst1_id,
        ApprovalActionDTO(action="SEND_BACK", comment="Dữ liệu lệch bản chụp, trả về trình lại"),
        engine=eng,
    )
    assert sb_ok.ok and sb_ok.data
    assert sb_ok.data["instance"]["status"] == "SENT_BACK"

    # Chứng từ 2: lệch SHA-256 -> chặn APPROVE, nhưng REJECT vẫn thành công để giải phóng chứng từ
    doc2 = _create_sample_invoice_doc(eng, doc_no="HD-SHA-02", total_amount="30000000")
    sub2 = wf_svc.submit_for_approval(op1, "OCR_DOC", doc2, engine=eng)
    assert sub2.ok and sub2.data
    inst2_id = sub2.data["instance"]["id"]

    with eng.begin() as conn:
        conn.execute(
            recon_ocr_doc.update()
            .where(recon_ocr_doc.c.ID == doc2)
            .values(HEADER_JSON={"doc_no": "HD-SHA-02-TAMPERED", "total_amount": "88888888"})
        )

    app_mismatch2 = wf_svc.act_on_approval_step(rev1, inst2_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not app_mismatch2.ok and app_mismatch2.code == ErrorCode.APPROVAL_SNAPSHOT_MISMATCH

    rej_ok = wf_svc.act_on_approval_step(
        rev1,
        inst2_id,
        ApprovalActionDTO(action="REJECT", comment="Hủy do sai lệch dữ liệu gốc"),
        engine=eng,
    )
    assert rej_ok.ok and rej_ok.data
    assert rej_ok.data["instance"]["status"] == "REJECTED"


def test_strict_four_eyes_blocks_same_approver_on_step2(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    director1 = wf_env["ctxs"]["director1"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_4EYES_STEP2",
            name="Quy trình 2 cấp Strict 4-Eyes",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="STRICT_FOUR_EYES",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát cấp 1",
                    approver_type="USERS",
                    approver_refs=["director1", "rev1"],
                ),
                ApprovalPolicyStepDTO(
                    step_no=2,
                    step_name="Kế toán trưởng cấp 2",
                    approver_type="ROLE",
                    approver_refs=["KTT"],
                ),
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-4E-01", total_amount="55000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # director1 (có cả role KTT) duyệt Cấp 1 thành công
    a1 = wf_svc.act_on_approval_step(director1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a1.ok and a1.data and a1.data["instance"]["current_step_no"] == 2

    # director1 cố duyệt tiếp Cấp 2 -> bị chặn bởi STRICT_FOUR_EYES
    a2_blocked = wf_svc.act_on_approval_step(director1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not a2_blocked.ok and a2_blocked.code == ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION

    # ktt1 (người khác thuộc role KTT) duyệt Cấp 2 thành công
    a2_ok = wf_svc.act_on_approval_step(ktt1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a2_ok.ok and a2_ok.data and a2_ok.data["instance"]["status"] == "APPROVED"


def test_optimistic_lock_stale_data_and_approve_partial_bumps_row_version(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    rev2 = wf_env["ctxs"]["rev2"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_STALE_LOCK",
            name="Đồng duyệt ALL kiểm tra optimistic lock",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Đồng duyệt",
                    approver_type="USERS",
                    approver_refs=["rev1", "rev2"],
                    approval_mode="ALL",
                )
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-LOCK-01", total_amount="15000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]
    rv_initial = sub.data["instance"]["row_version"]

    # rev1 ký một phần -> APPROVE_PARTIAL phải tăng instance.row_version
    a1 = wf_svc.act_on_approval_step(
        rev1, inst_id, ApprovalActionDTO(action="APPROVE", row_version=rv_initial), engine=eng
    )
    assert a1.ok and a1.data
    assert a1.data["instance"]["status"] == "IN_PROGRESS"
    rv_after_partial = a1.data["instance"]["row_version"]
    assert rv_after_partial == rv_initial + 1

    # rev2 gửi row_version cũ -> STALE_DATA
    stale = wf_svc.act_on_approval_step(
        rev2, inst_id, ApprovalActionDTO(action="APPROVE", row_version=rv_initial), engine=eng
    )
    assert not stale.ok and stale.code == ErrorCode.STALE_DATA

    # rev2 gửi row_version mới nhất -> hoàn tất APPROVED
    a2 = wf_svc.act_on_approval_step(
        rev2, inst_id, ApprovalActionDTO(action="APPROVE", row_version=rv_after_partial), engine=eng
    )
    assert a2.ok and a2.data and a2.data["instance"]["status"] == "APPROVED"
    assert a2.data["instance"]["row_version"] == rv_after_partial + 1


def test_doc_locks_in_progress_approved_and_sent_back_bypass_blocked(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_DOC_LOCKS",
            name="Quy trình kiểm tra khóa chứng từ",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    send_back_target="SUBMITTER",
                )
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-GUARD-01", total_amount="25000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # 1. Đang IN_PROGRESS -> khóa update, reprocess, purge
    det_inprog = ocr_svc.get_ocr_doc_detail(op1, doc_id, engine=eng)
    assert det_inprog.ok and det_inprog.data
    assert det_inprog.data["approval_timeline"]["is_locked_for_edit"] is True

    upd_inprog = ocr_svc.update_ocr_doc_review(
        op1,
        doc_id,
        OcrDocReviewUpdateDTO(header=det_inprog.data["header"], lines=[], row_version=det_inprog.data["row_version"]),
        engine=eng,
    )
    assert not upd_inprog.ok and upd_inprog.code == ErrorCode.APPROVAL_DOC_LOCKED

    reproc_inprog = ocr_svc.reprocess_ocr_doc(op1, doc_id, engine=eng)
    assert not reproc_inprog.ok and reproc_inprog.code == ErrorCode.APPROVAL_DOC_LOCKED

    purge_inprog = ocr_svc.purge_ocr_doc_file(op1, doc_id, engine=eng)
    assert not purge_inprog.ok and purge_inprog.code == ErrorCode.APPROVAL_DOC_LOCKED

    # 2. Bị trả về SENT_BACK -> cho phép lưu nháp, nhưng CHẶN duyệt/từ chối trực tiếp
    sb = wf_svc.act_on_approval_step(
        rev1, inst_id, ApprovalActionDTO(action="SEND_BACK", comment="Sửa lại số hóa đơn"), engine=eng
    )
    assert sb.ok and sb.data and sb.data["instance"]["status"] == "SENT_BACK"

    det_sb = ocr_svc.get_ocr_doc_detail(op1, doc_id, engine=eng)
    assert det_sb.ok and det_sb.data
    bypass_approve = ocr_svc.update_ocr_doc_review(
        rev1,
        doc_id,
        OcrDocReviewUpdateDTO(
            header=det_sb.data["header"],
            lines=[],
            review_status="APPROVED",
            row_version=det_sb.data["row_version"],
        ),
        engine=eng,
    )
    assert not bypass_approve.ok and bypass_approve.code == ErrorCode.APPROVAL_INVALID_STATE

    bypass_reject = ocr_svc.update_ocr_doc_review(
        rev1,
        doc_id,
        OcrDocReviewUpdateDTO(
            header=det_sb.data["header"],
            lines=[],
            review_status="REJECTED",
            row_version=det_sb.data["row_version"],
        ),
        engine=eng,
    )
    assert not bypass_reject.ok and bypass_reject.code == ErrorCode.APPROVAL_INVALID_STATE

    # Trình lại vòng 2 và phê duyệt hoàn tất -> approval_state == APPROVED
    sub2 = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub2.ok
    app = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert app.ok and app.data and app.data["instance"]["status"] == "APPROVED"

    # 3. Đã APPROVED nhiều cấp -> khóa vĩnh viễn update, reprocess, purge
    det_done = ocr_svc.get_ocr_doc_detail(op1, doc_id, engine=eng)
    assert det_done.ok and det_done.data
    assert det_done.data["approval_timeline"]["is_locked_for_edit"] is True

    upd_done = ocr_svc.update_ocr_doc_review(
        op1,
        doc_id,
        OcrDocReviewUpdateDTO(header=det_done.data["header"], lines=[], row_version=det_done.data["row_version"]),
        engine=eng,
    )
    assert not upd_done.ok and upd_done.code == ErrorCode.APPROVAL_DOC_LOCKED

    reproc_done = ocr_svc.reprocess_ocr_doc(op1, doc_id, engine=eng)
    assert not reproc_done.ok and reproc_done.code == ErrorCode.APPROVAL_DOC_LOCKED

    purge_done = ocr_svc.purge_ocr_doc_file(op1, doc_id, engine=eng)
    assert not purge_done.ok and purge_done.code == ErrorCode.APPROVAL_DOC_LOCKED


def test_quorum_mode_requires_k_approvers(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    rev2 = wf_env["ctxs"]["rev2"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_QUORUM_2OF3",
            name="Quy trình đồng thuận QUORUM 2/3",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Hội đồng 2/3 người duyệt",
                    approver_type="USERS",
                    approver_refs=["rev1", "rev2", "ktt1"],
                    approval_mode="QUORUM",
                    quorum_count=2,
                )
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-QUORUM-01", total_amount="40000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # Người thứ 1 (rev1) duyệt -> mới 1/2, chưa hoàn tất
    a1 = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a1.ok and a1.data
    assert a1.data["instance"]["status"] == "IN_PROGRESS"

    # rev1 ký lại lần 2 -> bị chặn
    dup = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not dup.ok and dup.code == ErrorCode.APPROVAL_INVALID_STATE

    # Người thứ 2 (rev2) duyệt -> đủ quorum 2/3 -> hoàn tất APPROVED (không cần ktt1)
    a2 = wf_svc.act_on_approval_step(rev2, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a2.ok and a2.data
    assert a2.data["instance"]["status"] == "APPROVED"


def test_delegation_crud_rbac_cycle_and_approve_on_behalf_with_maker_checker(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    rev2 = wf_env["ctxs"]["rev2"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    now = utc_now_naive()
    vf = (now - timedelta(hours=1)).isoformat()
    vt = (now + timedelta(days=3)).isoformat()

    # 1. Self-delegation bị chặn với APPROVAL_DELEGATION_CONFLICT
    self_del = wf_svc.save_approval_delegation(
        rev1,
        ApprovalDelegationSaveDTO(to_user_id=rev1.user_id, valid_from=vf, valid_to=vt, reason="Tự ủy quyền"),
        engine=eng,
    )
    assert not self_del.ok and self_del.code == ErrorCode.APPROVAL_DELEGATION_CONFLICT

    # 2a. Non-Admin (rev1) giả mạo from_user_id của người khác -> bị chặn FORBIDDEN (Finding #5)
    spoof_del = wf_svc.save_approval_delegation(
        rev1,
        ApprovalDelegationSaveDTO(
            from_user_id=ktt1.user_id,
            to_user_id=rev2.user_id,
            entity_type="OCR_DOC",
            valid_from=vf,
            valid_to=vt,
            reason="Cố giả mạo người ủy quyền",
        ),
        engine=eng,
    )
    assert not spoof_del.ok and spoof_del.code == ErrorCode.FORBIDDEN

    # 2b. Non-Admin (rev1) tạo ủy quyền cho chính mình (from_user_id=None) -> thành công
    del1 = wf_svc.save_approval_delegation(
        rev1,
        ApprovalDelegationSaveDTO(
            to_user_id=rev2.user_id,
            entity_type="OCR_DOC",
            valid_from=vf,
            valid_to=vt,
            reason="Đi công tác 3 ngày",
        ),
        engine=eng,
    )
    assert del1.ok and del1.data
    del1_id = del1.data["id"]
    assert del1.data["from_user_id"] == rev1.user_id
    assert del1.data["to_user_id"] == rev2.user_id

    # 2c. Admin sửa bản ghi ủy quyền của rev1 với from_user_id=None -> PHẢI giữ nguyên from_user_id = rev1
    admin_edit = wf_svc.save_approval_delegation(
        admin,
        ApprovalDelegationSaveDTO(
            id=del1_id,
            from_user_id=None,
            to_user_id=rev2.user_id,
            entity_type="OCR_DOC",
            valid_from=vf,
            valid_to=vt,
            reason="Admin cập nhật lý do",
            row_version=del1.data["row_version"],
        ),
        engine=eng,
    )
    assert admin_edit.ok and admin_edit.data
    assert admin_edit.data["from_user_id"] == rev1.user_id
    assert admin_edit.data["reason"] == "Admin cập nhật lý do"

    # 3. Vòng lặp ngược (rev2 -> rev1) bị chặn
    rev_cycle = wf_svc.save_approval_delegation(
        rev2,
        ApprovalDelegationSaveDTO(to_user_id=rev1.user_id, valid_from=vf, valid_to=vt),
        engine=eng,
    )
    assert not rev_cycle.ok and rev_cycle.code == ErrorCode.APPROVAL_DELEGATION_CONFLICT

    # 4. Bắc cầu nhiều tầng (rev2 -> ktt1 khi rev1 -> rev2 đang bật) bị chặn
    chain = wf_svc.save_approval_delegation(
        rev2,
        ApprovalDelegationSaveDTO(to_user_id=ktt1.user_id, valid_from=vf, valid_to=vt),
        engine=eng,
    )
    assert not chain.ok and chain.code == ErrorCode.APPROVAL_DELEGATION_CONFLICT

    # 5. RBAC: ktt1 không được thấy hoặc thu hồi ủy quyền của rev1
    ktt_list = wf_svc.list_approval_delegations(ktt1, engine=eng)
    assert ktt_list.ok and ktt_list.data == []
    deny_revoke = wf_svc.revoke_approval_delegation(ktt1, del1_id, engine=eng)
    assert not deny_revoke.ok and deny_revoke.code == ErrorCode.FORBIDDEN

    # Admin thấy toàn bộ ủy quyền
    admin_list = wf_svc.list_approval_delegations(admin, engine=eng)
    assert admin_list.ok and len(admin_list.data or []) == 1

    # 6. Quy trình chỉ gán USERS=["rev1"] -> rev2 duyệt thay rev1 thành công + audit & timeline ghi cả 2 user
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_DELEGATE_TEST",
            name="Quy trình test ủy quyền",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            maker_checker_mode="NO_SELF_APPROVE",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát chuyên trách",
                    approver_type="USERS",
                    approver_refs=["rev1"],
                )
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-DEL-01", total_amount="15000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    pending_rev2 = wf_svc.list_pending_for_user(rev2, entity_type="OCR_DOC", engine=eng)
    assert pending_rev2.ok and len(pending_rev2.data or []) == 1
    assert pending_rev2.data[0]["delegated_from"] == "rev1"

    app = wf_svc.act_on_approval_step(rev2, inst_id, ApprovalActionDTO(action="APPROVE", comment="Duyệt thay"), engine=eng)
    assert app.ok and app.data and app.data["instance"]["status"] == "APPROVED"

    with eng.connect() as conn:
        t_row = conn.execute(
            select(recon_approval_step_task).where(recon_approval_step_task.c.INSTANCE_ID == inst_id)
        ).mappings().first()
        assert t_row is not None
        assert int(t_row["DELEGATED_FROM_USER_ID"]) == rev1.user_id
        assert t_row["APPROVALS_JSON"][0]["delegated_from"] == "rev1"

        audit_row = conn.execute(
            select(recon_audit_log).where(
                recon_audit_log.c.ENTITY == "RECON_APPROVAL_INSTANCE",
                recon_audit_log.c.ENTITY_ID == str(inst_id),
                recon_audit_log.c.ACTION == "COMPLETE",
            )
        ).mappings().first()
        assert audit_row is not None
        assert "rev2" in str(audit_row["NEW_JSON"]) and "rev1" in str(audit_row["NEW_JSON"])

    tl = wf_svc.get_entity_approval_timeline(op1, "OCR_DOC", doc_id, engine=eng)
    assert tl.ok and tl.data
    assert tl.data["current_round_tasks"][0]["delegated_from_username"] == "rev1"
    assert any("rev2 (theo ủy quyền từ rev1)" in str(ev["actor"]) for ev in tl.data["track_log"])

    # 7. Maker–Checker chặn khi chính người ủy quyền (rev1) là người trình duyệt hồ sơ
    doc_self = _create_sample_invoice_doc(eng, doc_no="HD-DEL-MC-02", total_amount="15000000", created_by="rev1")
    sub_self = wf_svc.submit_for_approval(rev1, "OCR_DOC", doc_self, engine=eng)
    assert sub_self.ok and sub_self.data
    mc_blocked = wf_svc.act_on_approval_step(
        rev2, sub_self.data["instance"]["id"], ApprovalActionDTO(action="APPROVE"), engine=eng
    )
    assert not mc_blocked.ok and mc_blocked.code == ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION

    # 8. Thu hồi ủy quyền thành công
    revoked = wf_svc.revoke_approval_delegation(rev1, del1_id, engine=eng)
    assert revoked.ok and revoked.data and revoked.data["is_active"] is False


def test_admin_reassign_step_task_rbac_and_audit(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_REASSIGN",
            name="Quy trình test chuyển giao",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="USERS", approver_refs=["rev1"]),
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-REAS-01", total_amount="10000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    dto = ApprovalAdminReassignDTO(
        instance_id=inst_id,
        step_no=1,
        target_type="USERS",
        target_refs=["ktt1"],
        reason="rev1 nghỉ phép đột xuất",
    )
    # Non-Admin bị chặn
    denied = wf_svc.admin_reassign_step_task(rev1, dto, engine=eng)
    assert not denied.ok and denied.code == ErrorCode.FORBIDDEN

    # Admin chuyển giao thành công -> audit + thông báo APPROVAL_REASSIGNED + ktt1 duyệt được, rev1 bị chặn
    ok_res = wf_svc.admin_reassign_step_task(admin, dto, engine=eng)
    assert ok_res.ok and ok_res.data
    assert ok_res.data["task"]["assigned_refs"] == ["ktt1"]

    with eng.connect() as conn:
        aud = conn.execute(
            select(recon_audit_log).where(
                recon_audit_log.c.ENTITY == "RECON_APPROVAL_INSTANCE",
                recon_audit_log.c.ENTITY_ID == str(inst_id),
                recon_audit_log.c.ACTION == "ADMIN_REASSIGN",
            )
        ).mappings().first()
        assert aud is not None and "rev1 nghỉ phép đột xuất" in str(aud["NEW_JSON"])
        notifs = conn.execute(
            select(recon_notification).where(recon_notification.c.TYPE == "APPROVAL_REASSIGNED")
        ).fetchall()
        assert len(notifs) == 1

    old_user_try = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert not old_user_try.ok and old_user_try.code == ErrorCode.APPROVAL_NOT_ASSIGNED

    new_user_ok = wf_svc.act_on_approval_step(ktt1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert new_user_ok.ok and new_user_ok.data and new_user_ok.data["instance"]["status"] == "APPROVED"


def test_bulk_approve_entities_respects_allow_bulk_and_maker_checker(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    # Policy 1 (priority 1): giá trị >= 50M -> Cấp 1 allow_bulk=False
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_HIGH_NO_BULK",
            name="Hóa đơn lớn không duyệt hàng loạt",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            condition_rules=ConditionGroupDTO(
                logic="ALL",
                rules=[ConditionLeafDTO(field="total_amount", op="GTE", value="50000000")],
            ),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát hóa đơn lớn",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    allow_bulk=False,
                )
            ],
        ),
        engine=eng,
    ).ok

    # Policy 2 (priority 2): hóa đơn thường -> Cấp 1 allow_bulk=True
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_LOW_ALLOW_BULK",
            name="Hóa đơn thường cho duyệt hàng loạt",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=2,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát nhanh",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    allow_bulk=True,
                )
            ],
        ),
        engine=eng,
    ).ok

    doc_ok = _create_sample_invoice_doc(eng, doc_no="HD-BULK-OK", total_amount="10000000", created_by="op1")
    doc_no_bulk = _create_sample_invoice_doc(eng, doc_no="HD-BULK-NO", total_amount="80000000", created_by="op1")
    doc_mc_self = _create_sample_invoice_doc(eng, doc_no="HD-BULK-MC", total_amount="12000000", created_by="rev1")

    assert wf_svc.submit_for_approval(op1, "OCR_DOC", doc_ok, engine=eng).ok
    assert wf_svc.submit_for_approval(op1, "OCR_DOC", doc_no_bulk, engine=eng).ok
    assert wf_svc.submit_for_approval(rev1, "OCR_DOC", doc_mc_self, engine=eng).ok

    bulk_res = wf_svc.bulk_approve_entities(
        rev1,
        ApprovalBulkApproveDTO(entity_type="OCR_DOC", entity_ids=[doc_ok, doc_no_bulk, doc_mc_self], comment="Duyệt lô"),
        engine=eng,
    )
    assert bulk_res.ok and bulk_res.data
    assert bulk_res.data["total"] == 3
    assert bulk_res.data["succeeded_ids"] == [doc_ok]

    skipped_map = {item["entity_id"]: item["code"] for item in bulk_res.data["skipped"]}
    assert skipped_map[doc_no_bulk] == ErrorCode.APPROVAL_BULK_NOT_ALLOWED
    assert skipped_map[doc_mc_self] == ErrorCode.APPROVAL_MAKER_CHECKER_VIOLATION


def _seed_sample_issue(eng: Engine, *, key_suffix: str, diff_amount: int, created_by: str = "op1") -> int:
    now = utc_now_naive()
    with eng.begin() as conn:
        ds_id = conn.execute(
            recon_data_source.insert().values(
                NAME=f"DS_{key_suffix}",
                ENV="TEST",
                PURPOSE="SOURCE",
                DB_TYPE="ORACLE",
                HOST="localhost",
                PORT=1521,
                SERVICE_NAME="XEPDB1",
                USERNAME="test",
                PASSWORD_ENC="dummy",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]
        tmpl_id = conn.execute(
            recon_template.insert().values(
                CODE=f"TMPL_{key_suffix}",
                NAME=f"Template {key_suffix}",
                DESCRIPTION="Test",
                OWNER="admin",
                STATUS="ACTIVE",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]
        run_id = conn.execute(
            recon_run.insert().values(
                TEMPLATE_ID=tmpl_id,
                TEMPLATE_VERSION=1,
                PROFILE_CODE="DEFAULT",
                DATA_SOURCE_ID=ds_id,
                STATUS="DONE",
                P_FROM=now,
                P_TO=now,
                CREATED_BY=created_by,
                CREATED_AT=now,
            )
        ).inserted_primary_key[0]
        key_hash = f"kh_{key_suffix}"
        conn.execute(
            recon_result_row.insert().values(
                RUN_ID=run_id,
                ROW_NO=1,
                KEY_TEXT=f"INV_{key_suffix}",
                KEY_HASH=key_hash,
                STATUS="DIFF",
                KEY_JSON={"inv": key_suffix},
                EXCEL_JSON={"amount": diff_amount},
                DB_JSON={"amount": 0},
                DIFF_JSON={"amount": diff_amount},
                ABS_DIFF_MAIN=diff_amount,
                ABS_DIFF_SORT=float(diff_amount),
            )
        )
        issue_id = conn.execute(
            recon_issue.insert().values(
                TEMPLATE_ID=tmpl_id,
                PROFILE_CODE="DEFAULT",
                KEY_TEXT=f"INV_{key_suffix}",
                KEY_HASH=key_hash,
                FIRST_RUN_ID=run_id,
                LAST_RUN_ID=run_id,
                STATUS="OPEN",
                NOTE="Lệch số liệu cần phê duyệt",
                UPDATED_BY=created_by,
                UPDATED_AT=now,
                ROW_VERSION=1,
                APPROVAL_STATE="NONE",
            )
        ).inserted_primary_key[0]
    return int(issue_id)


def test_issue_approval_workflow_2step_and_backward_compat(wf_env: dict[str, Any]) -> None:
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    ktt1 = wf_env["ctxs"]["ktt1"]

    # 1. Catalog hỗ trợ entity_type="ISSUE"
    cat = wf_svc.get_rule_builder_catalog(admin, entity_type="ISSUE", engine=eng)
    assert cat.ok and cat.data
    keys = {f["key"] for f in cat.data["fields"]}
    assert {"abs_diff_amount", "template_code", "reason_code", "status"}.issubset(keys)

    # 2. Tương thích ngược: khi CHƯA có quy trình ISSUE nào bật -> update_issue_by_id chốt RESOLVED trực tiếp OK
    issue_legacy = _seed_sample_issue(eng, key_suffix="LEGACY", diff_amount=500000, created_by="op1")
    direct_ok = issue_svc.update_issue_by_id(op1, issue_id=issue_legacy, status="RESOLVED", note="Chốt trực tiếp")
    assert direct_ok.ok and direct_ok.data and direct_ok.data["STATUS"] == "RESOLVED"

    # 3. Tạo quy trình ISSUE 2 cấp cho chênh lệch >= 1.000.000
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ISSUE_2STEP",
            name="Duyệt xử lý chênh lệch lớn 2 cấp",
            entity_type="ISSUE",
            condition_rules=ConditionGroupDTO(
                logic="ALL",
                rules=[ConditionLeafDTO(field="abs_diff_amount", op="GTE", value="1000000")],
            ),
            priority=1,
            maker_checker_mode="STRICT_FOUR_EYES",
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát chênh lệch", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"]),
                ApprovalPolicyStepDTO(step_no=2, step_name="Kế toán trưởng duyệt", approver_type="ROLE", approver_refs=["KTT"]),
            ],
        ),
        engine=eng,
    ).ok

    issue_big = _seed_sample_issue(eng, key_suffix="BIG", diff_amount=5000000, created_by="op1")

    # Vượt rào chốt RESOLVED trực tiếp khi khớp quy trình -> bị chặn APPROVAL_INVALID_STATE
    bypass = issue_svc.update_issue_by_id(op1, issue_id=issue_big, status="RESOLVED")
    assert not bypass.ok and bypass.code == ErrorCode.APPROVAL_INVALID_STATE

    # Trình phê duyệt ISSUE
    sub = wf_svc.submit_for_approval(op1, "ISSUE", issue_big, note="Xin duyệt xử lý chênh lệch", engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]
    assert sub.data["instance"]["entity_type"] == "ISSUE"

    # Đang IN_PROGRESS -> chặn sửa trực tiếp & bulk update với APPROVAL_DOC_LOCKED
    locked_upd = issue_svc.update_issue_by_id(op1, issue_id=issue_big, note="Sửa trộm khi đang trình")
    assert not locked_upd.ok and locked_upd.code == ErrorCode.APPROVAL_DOC_LOCKED
    locked_bulk = issue_svc.bulk_update_issues_by_ids(op1, issue_ids=[issue_big], note="Bulk sửa trộm")
    assert not locked_bulk.ok and locked_bulk.code == ErrorCode.APPROVAL_DOC_LOCKED

    # list_issues & get_issue trả về approval_state, approval_instance_id và approval_timeline
    listed = issue_svc.list_issues(op1)
    assert listed.ok and listed.data
    found_item = next(it for it in listed.data["items"] if it["ID"] == issue_big)
    assert found_item["approval_state"] == "IN_PROGRESS"
    assert found_item["approval_instance_id"] == inst_id

    detail = issue_svc.get_issue(rev1, issue_id=issue_big)
    assert detail.ok and detail.data
    assert detail.data["approval_timeline"] is not None
    assert detail.data["approval_timeline"]["can_act_current_step"] is True

    # Duyệt Cấp 1 (rev1) -> chuyển Cấp 2; Duyệt Cấp 2 (ktt1) -> RECON_ISSUE.STATUS tự chuyển sang RESOLVED!
    a1 = wf_svc.act_on_approval_step(rev1, inst_id, ApprovalActionDTO(action="APPROVE"), engine=eng)
    assert a1.ok and a1.data and a1.data["instance"]["current_step_no"] == 2

    a2 = wf_svc.act_on_approval_step(ktt1, inst_id, ApprovalActionDTO(action="APPROVE", comment="Đồng ý chốt"), engine=eng)
    assert a2.ok and a2.data and a2.data["instance"]["status"] == "APPROVED"

    with eng.connect() as conn:
        iss_row = conn.execute(select(recon_issue).where(recon_issue.c.ID == issue_big)).mappings().first()
        assert iss_row is not None
        assert iss_row["STATUS"] == "RESOLVED"
        assert iss_row["APPROVAL_STATE"] == "APPROVED"

    # Kiểm tra REJECT trên ISSUE -> giữ STATUS='OPEN' và APPROVAL_STATE='REJECTED'
    issue_rej = _seed_sample_issue(eng, key_suffix="REJ", diff_amount=2500000, created_by="op1")
    sub_rej = wf_svc.submit_for_approval(op1, "ISSUE", issue_rej, engine=eng)
    assert sub_rej.ok and sub_rej.data
    rej_res = wf_svc.act_on_approval_step(
        rev1,
        sub_rej.data["instance"]["id"],
        ApprovalActionDTO(action="REJECT", comment="Chưa đủ chứng từ chứng minh"),
        engine=eng,
    )
    assert rej_res.ok and rej_res.data and rej_res.data["instance"]["status"] == "REJECTED"
    with eng.connect() as conn:
        rej_row = conn.execute(select(recon_issue).where(recon_issue.c.ID == issue_rej)).mappings().first()
        assert rej_row is not None
        assert rej_row["STATUS"] == "OPEN"
        assert rej_row["APPROVAL_STATE"] == "REJECTED"


def test_entity_menu_viewer_role_and_issue_ownership_guards(wf_env: dict[str, Any]) -> None:
    """Finding #6: kiểm tra quyền menu phân hệ, chặn VIEWER submit, và kiểm quyền chủ sở hữu ISSUE."""
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]
    now = utc_now_naive()

    # Tạo thêm: VIEWER (có menu ocr_documents & issue), OCR_ONLY_OP (chỉ có ocr_documents), OP2 (có issue nhưng không sở hữu run của op1)
    with eng.begin() as conn:
        viewer_role_id = int(
            conn.execute(
                recon_role.insert().values(
                    CODE="VIEWER",
                    NAME="Chỉ xem",
                    IS_SYSTEM="N",
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).lastrowid
        )
        for m in ("ocr_documents", "issue"):
            conn.execute(
                recon_role_menu.insert().values(
                    ROLE_ID=viewer_role_id, MENU_CODE=m, GRANTED_BY="system", GRANTED_AT=now
                )
            )
        ocr_only_role_id = int(
            conn.execute(
                recon_role.insert().values(
                    CODE="OCR_ONLY",
                    NAME="Chỉ OCR",
                    IS_SYSTEM="N",
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            ).lastrowid
        )
        conn.execute(
            recon_role_menu.insert().values(
                ROLE_ID=ocr_only_role_id, MENU_CODE="ocr_documents", GRANTED_BY="system", GRANTED_AT=now
            )
        )
        op_role_id = int(
            conn.execute(select(recon_role.c.ID).where(recon_role.c.CODE == "OPERATOR")).scalar_one()
        )

        def _mk_user(uname: str, fname: str, rids: list[int], rcodes: list[str]) -> Ctx:
            uid = int(
                conn.execute(
                    recon_user.insert().values(
                        USERNAME=uname,
                        FULL_NAME=fname,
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
                ).lastrowid
            )
            for rid in rids:
                conn.execute(
                    recon_user_role.insert().values(
                        USER_ID=uid, ROLE_ID=rid, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now
                    )
                )
            return Ctx(user_id=uid, username=uname, full_name=fname, roles=rcodes)

        viewer_ctx = _mk_user("viewer1", "Người xem", [viewer_role_id], ["VIEWER"])
        ocr_only_ctx = _mk_user("ocr_only1", "Chỉ OCR", [ocr_only_role_id], ["OCR_ONLY"])
        op2_ctx = _mk_user("op2", "Vận hành 2", [op_role_id], ["OPERATOR"])

    from app.services.perm import clear_perm_cache

    clear_perm_cache()

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ISSUE_GUARD6",
            name="Quy trình ISSUE kiểm tra quyền",
            entity_type="ISSUE",
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    allow_bulk=True,
                )
            ],
        ),
        engine=eng,
    ).ok

    issue_id = _seed_sample_issue(eng, key_suffix="GUARD6", diff_amount=2000000, created_by="op1")
    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-GUARD6-01", total_amount="15000000")

    # 1. VIEWER bị chặn submit_for_approval
    v_sub = wf_svc.submit_for_approval(viewer_ctx, "OCR_DOC", doc_id, engine=eng)
    assert not v_sub.ok and v_sub.code == ErrorCode.FORBIDDEN

    # 2. User chỉ có menu ocr_documents bị chặn truy cập phân hệ ISSUE ở cả 3 API
    r_sub_cross = wf_svc.submit_for_approval(ocr_only_ctx, "ISSUE", issue_id, engine=eng)
    assert not r_sub_cross.ok and r_sub_cross.code == ErrorCode.FORBIDDEN
    r_tl_cross = wf_svc.get_entity_approval_timeline(ocr_only_ctx, "ISSUE", issue_id, engine=eng)
    assert not r_tl_cross.ok and r_tl_cross.code == ErrorCode.FORBIDDEN
    r_bulk_cross = wf_svc.bulk_approve_entities(
        ocr_only_ctx, ApprovalBulkApproveDTO(entity_type="ISSUE", entity_ids=[issue_id]), engine=eng
    )
    assert not r_bulk_cross.ok and r_bulk_cross.code == ErrorCode.FORBIDDEN

    # 3. op2 (không sở hữu issue của op1) bị chặn submit & xem timeline ISSUE
    r_op2_sub = wf_svc.submit_for_approval(op2_ctx, "ISSUE", issue_id, engine=eng)
    assert not r_op2_sub.ok and r_op2_sub.code == ErrorCode.NOT_FOUND
    r_op2_tl = wf_svc.get_entity_approval_timeline(op2_ctx, "ISSUE", issue_id, engine=eng)
    assert not r_op2_tl.ok and r_op2_tl.code == ErrorCode.NOT_FOUND

    # 4. op1 (chủ sở hữu) submit thành công -> rev1 (người duyệt hợp lệ) xem timeline thành công, op2 vẫn bị chặn
    assert wf_svc.submit_for_approval(op1, "ISSUE", issue_id, engine=eng).ok
    r_rev1_tl = wf_svc.get_entity_approval_timeline(rev1, "ISSUE", issue_id, engine=eng)
    assert r_rev1_tl.ok and r_rev1_tl.data and r_rev1_tl.data["can_act_current_step"] is True
    r_op2_tl2 = wf_svc.get_entity_approval_timeline(op2_ctx, "ISSUE", issue_id, engine=eng)
    assert not r_op2_tl2.ok and r_op2_tl2.code == ErrorCode.NOT_FOUND


def test_admin_reassign_validates_all_targets_normalizes_and_checks_optimistic_lock(
    wf_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #8: từ chối mọi ref không tồn tại/bị khóa, chuẩn hóa ROLE viết hoa, và kiểm tra optimistic lock."""
    from app.repo import approval_repo

    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_REASSIGN_F8",
            name="Quy trình test Finding 8",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="USERS", approver_refs=["rev1"]),
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-REAS-F8", total_amount="10000000")
    sub = wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng)
    assert sub.ok and sub.data
    inst_id = sub.data["instance"]["id"]

    # 1. Trộn 1 user hợp lệ + 1 user không tồn tại -> phải từ chối VALIDATION_ERROR nêu tên ref lỗi
    bad_user = wf_svc.admin_reassign_step_task(
        admin,
        ApprovalAdminReassignDTO(
            instance_id=inst_id,
            step_no=1,
            target_type="USERS",
            target_refs=["ktt1", "ghost_user"],
            reason="Thử trộn user không tồn tại",
        ),
        engine=eng,
    )
    assert not bad_user.ok and bad_user.code == ErrorCode.VALIDATION_ERROR
    assert "ghost_user" in bad_user.message

    # 2. Trộn 1 role hợp lệ + 1 role không tồn tại -> từ chối
    bad_role = wf_svc.admin_reassign_step_task(
        admin,
        ApprovalAdminReassignDTO(
            instance_id=inst_id,
            step_no=1,
            target_type="ROLE",
            target_refs=["ktt", "UNKNOWN_ROLE"],
            reason="Thử trộn role lạ",
        ),
        engine=eng,
    )
    assert not bad_role.ok and bad_role.code == ErrorCode.VALIDATION_ERROR
    assert "UNKNOWN_ROLE" in bad_role.message

    # 3. Optimistic lock: update_instance trả 0 -> STALE_DATA và KHÔNG sửa step_task
    orig_upd_inst = approval_repo.update_instance
    monkeypatch.setattr(approval_repo, "update_instance", lambda *a, **kw: 0)
    stale_res = wf_svc.admin_reassign_step_task(
        admin,
        ApprovalAdminReassignDTO(
            instance_id=inst_id,
            step_no=1,
            target_type="ROLE",
            target_refs=["ktt"],
            reason="Thử xung đột đồng thời",
        ),
        engine=eng,
    )
    assert not stale_res.ok and stale_res.code == ErrorCode.STALE_DATA
    monkeypatch.setattr(approval_repo, "update_instance", orig_upd_inst)

    # 4. Chuyển giao ROLE viết thường ["ktt", "KTT"] -> lưu chuẩn hóa viết hoa không trùng ["KTT"]
    ok_role = wf_svc.admin_reassign_step_task(
        admin,
        ApprovalAdminReassignDTO(
            instance_id=inst_id,
            step_no=1,
            target_type="ROLE",
            target_refs=["ktt", "KTT"],
            reason="Chuyển cho phòng KTT",
        ),
        engine=eng,
    )
    assert ok_role.ok and ok_role.data
    assert ok_role.data["task"]["assigned_refs"] == ["KTT"]


def test_bulk_approve_issue_entities_preloads_in_batch(
    wf_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #9: bulk_approve_entities nạp trước ISSUE + diff_amount theo lô, không gọi load_bundle trống trong vòng lặp."""
    from app.services.approval_adapters import IssueApprovalAdapter, get_approval_entity_adapter

    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    rev1 = wf_env["ctxs"]["rev1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ISSUE_BULK9",
            name="Duyệt hàng loạt ISSUE",
            entity_type="ISSUE",
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(
                    step_no=1,
                    step_name="Kiểm soát nhanh",
                    approver_type="ROLE",
                    approver_refs=["TEMPLATE_OWNER"],
                    allow_bulk=True,
                )
            ],
        ),
        engine=eng,
    ).ok

    i1 = _seed_sample_issue(eng, key_suffix="BULK9_1", diff_amount=1500000, created_by="op1")
    i2 = _seed_sample_issue(eng, key_suffix="BULK9_2", diff_amount=2500000, created_by="op1")
    assert wf_svc.submit_for_approval(op1, "ISSUE", i1, engine=eng).ok
    assert wf_svc.submit_for_approval(op1, "ISSUE", i2, engine=eng).ok

    adapter = get_approval_entity_adapter("ISSUE")
    assert isinstance(adapter, IssueApprovalAdapter)
    load_calls: list[dict[str, Any]] = []
    orig_load = adapter.load_bundle

    def _spy_load(conn: Any, entity_id: int, *, preloaded: Any = None) -> Any:
        load_calls.append({"entity_id": entity_id, "preloaded": preloaded})
        return orig_load(conn, entity_id, preloaded=preloaded)

    monkeypatch.setattr(adapter, "load_bundle", _spy_load)

    res = wf_svc.bulk_approve_entities(
        rev1,
        ApprovalBulkApproveDTO(entity_type="ISSUE", entity_ids=[i1, i2], comment="Duyệt lô chênh lệch"),
        engine=eng,
    )
    assert res.ok and res.data
    assert res.data["succeeded_ids"] == [i1, i2]
    assert res.data["skipped"] == []
    # Mọi lệnh load_bundle trong bulk phải có preloaded={"issue": ..., "diff_amount": ...} (0 fallback N+1)
    assert len(load_calls) == 2
    assert all(
        c["preloaded"] is not None and "issue" in c["preloaded"] and "diff_amount" in c["preloaded"]
        for c in load_calls
    )


def test_timeline_uses_connection_engine_for_admin_flags(
    wf_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #10: build_entity_approval_timeline_in_conn truyền engine=conn.engine thay vì gọi global get_recon_engine."""
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]

    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ENG10",
            name="Quy trình test engine conn",
            entity_type="OCR_DOC",
            scope_filter=ApprovalScopeFilterDTO(doc_type_codes=["INVOICE"]),
            priority=1,
            is_active=True,
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Kiểm soát", approver_type="ROLE", approver_refs=["TEMPLATE_OWNER"]),
            ],
        ),
        engine=eng,
    ).ok

    doc_id = _create_sample_invoice_doc(eng, doc_no="HD-ENG10-01", total_amount="15000000")
    assert wf_svc.submit_for_approval(op1, "OCR_DOC", doc_id, engine=eng).ok

    def _boom() -> Engine:
        raise RuntimeError("Không được gọi global get_recon_engine khi đã có conn.engine")

    monkeypatch.setattr("app.services.perm.get_recon_engine", _boom)
    with eng.connect() as conn:
        tl = wf_svc.build_entity_approval_timeline_in_conn(conn, admin, "OCR_DOC", doc_id)
    assert tl["can_admin_reassign"] is True
    assert tl["can_recall"] is True


def test_rule_builder_catalog_issue_templates_and_delegation_form_options(wf_env: dict[str, Any]) -> None:
    """Finding #11 & #13: catalog ISSUE trả danh sách template ACTIVE; get_delegation_form_options chỉ trả user/policy đang bật."""
    eng = wf_env["engine"]
    admin = wf_env["ctxs"]["admin"]
    op1 = wf_env["ctxs"]["op1"]
    now = utc_now_naive()

    with eng.begin() as conn:
        conn.execute(
            recon_template.insert().values(
                CODE="TMPL_ACTIVE_11",
                NAME="Mẫu đối soát đang bật",
                DESCRIPTION="Active",
                OWNER="admin",
                STATUS="ACTIVE",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_template.insert().values(
                CODE="TMPL_DRAFT_11",
                NAME="Mẫu nháp chưa bật",
                DESCRIPTION="Draft",
                OWNER="admin",
                STATUS="DRAFT",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_user.insert().values(
                USERNAME="inactive_u13",
                FULL_NAME="Tài khoản bị khóa",
                PASSWORD_HASH="x",
                IS_ACTIVE="N",
                MUST_CHANGE_PW="N",
                FAILED_COUNT=0,
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    # Tạo 1 quy trình đang bật và 1 quy trình nháp
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_ACT_13",
            name="Quy trình đang bật",
            entity_type="OCR_DOC",
            priority=1,
            is_active=True,
            steps=[ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", approver_type="USERS", approver_refs=["rev1"])],
        ),
        engine=eng,
    ).ok
    assert wf_svc.save_policy_with_steps(
        admin,
        ApprovalPolicySaveDTO(
            code="WF_DRAFT_13",
            name="Quy trình nháp bí mật",
            entity_type="OCR_DOC",
            priority=2,
            is_active=False,
            steps=[ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", approver_type="USERS", approver_refs=["rev1"])],
        ),
        engine=eng,
    ).ok

    # Finding #11: catalog ISSUE chứa templates ACTIVE, không chứa DRAFT
    cat = wf_svc.get_rule_builder_catalog(admin, entity_type="ISSUE", engine=eng)
    assert cat.ok and cat.data
    tmpl_codes = {t["code"] for t in cat.data["templates"]}
    assert "TMPL_ACTIVE_11" in tmpl_codes
    assert "TMPL_DRAFT_11" not in tmpl_codes

    # Finding #13: get_delegation_form_options mở cho Operator (menu ocr_documents/issue), chỉ trả user/policy đang bật
    opts = wf_svc.get_delegation_form_options(op1, engine=eng)
    assert opts.ok and opts.data
    user_labels = [u["label"] for u in opts.data["users"]]
    assert any("(op1)" in lbl for lbl in user_labels)
    assert not any("inactive_u13" in lbl for lbl in user_labels)

    pol_labels = [p["label"] for p in opts.data["policies"]]
    assert any("WF_ACT_13 — Quy trình đang bật" == lbl for lbl in pol_labels)
    assert not any("WF_DRAFT_13" in lbl for lbl in pol_labels)
