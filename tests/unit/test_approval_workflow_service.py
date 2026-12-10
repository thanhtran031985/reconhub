"""Unit tests Bước 3 — Repository & Service Quản trị + Vòng đời Phê duyệt nối OCR Studio."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine

from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_dataset,
    recon_notification,
    recon_ocr_doc,
    recon_ocr_doc_type,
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
            ("TEMPLATE_OWNER", ["ocr_documents", "approval_workflows", "notifications"]),
            ("OPERATOR", ["ocr_documents", "notifications"]),
            ("KTT", ["ocr_documents", "notifications"]),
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
        rev1,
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
    doc_direct = _create_sample_invoice_doc(eng, doc_no="HD-1STEP", total_amount="10000000")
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
