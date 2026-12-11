"""Unit tests cho phân quyền dữ liệu cấp dòng (row-level authorization) OCR Document Studio (Task 1002 Bước 1)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import (
    metadata,
    recon_approval_delegation,
    recon_approval_instance,
    recon_approval_policy,
    recon_approval_step_task,
    recon_ocr_batch,
    recon_ocr_doc,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
)
from app.repo import ocr as ocr_repo
from app.routes.file_routes import file_bp
from app.schemas.errors import ErrorCode
from app.schemas.ocr import OcrDocReviewUpdateDTO, OcrLineDTO
from app.services.menu_sync import sync_from_code
from app.services.ocr_studio import (
    export_ocr_doc_excel,
    get_ocr_doc_detail,
    list_ocr_docs,
    update_ocr_doc_review,
)
from app.services.perm import clear_perm_cache


@pytest.fixture()
def ocr_row_auth_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_file = tmp_path / "ocr_row_auth.db"
    storage_dir = tmp_path / "storage"
    ocr_dir = storage_dir / "ocr"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()

    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    metadata.create_all(engine)
    sync_from_code(engine)

    now = utc_now_naive()
    file_owner_1 = ocr_dir / "owner1_inv.xml"
    file_owner_1.write_text("<HDon>1</HDon>", encoding="utf-8")
    file_owner_2 = ocr_dir / "owner2_inv.xml"
    file_owner_2.write_text("<HDon>2</HDon>", encoding="utf-8")

    with engine.begin() as conn:
        for rid, code, name, is_sys in [
            (1, "ADMIN", "Quản trị", "Y"),
            (2, "OPERATOR", "Vận hành", "N"),
        ]:
            conn.execute(
                recon_role.insert().values(
                    ID=rid,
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
        conn.execute(
            recon_role_menu.insert().values(
                ROLE_ID=2,
                MENU_CODE="ocr_documents",
                GRANTED_BY="system",
                GRANTED_AT=now,
            )
        )

        users = [
            (1, "admin_user", "Admin", 1),
            (2, "owner1", "Owner One", 2),
            (3, "stranger", "Stranger", 2),
            (4, "approver1", "Approver One", 2),
            (5, "delegate1", "Delegate One", 2),
        ]
        for uid, uname, fname, rid in users:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=f"{uname}@reconhub.local",
                    PASSWORD_HASH="hashed",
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
            conn.execute(
                recon_user_role.insert().values(
                    USER_ID=uid,
                    ROLE_ID=rid,
                    ASSIGNED_BY="system",
                    ASSIGNED_AT=now,
                    CREATED_AT=now,
                )
            )

        ocr_repo.seed_default_doc_types_if_empty(conn, actor="system")

        conn.execute(
            recon_approval_policy.insert().values(
                ID=10,
                CODE="OCR_POLICY_1",
                NAME="Quy trình OCR",
                ENTITY_TYPE="OCR_DOC",
                TRIGGER_MODE="MANUAL_SUBMIT",
                PRIORITY=100,
                MAKER_CHECKER_MODE="NO_SELF_APPROVE",
                REQUIRE_COMMENT_ON_OVERRIDE="Y",
                POLICY_VERSION=1,
                IS_ACTIVE="Y",
                CREATED_BY="admin_user",
                CREATED_AT=now,
                UPDATED_BY="admin_user",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

        conn.execute(
            recon_ocr_batch.insert().values(
                ID=100,
                BATCH_NO="B-AUTH-001",
                DOC_TYPE_CODE="INVOICE",
                SOURCE_CHANNEL="WEB_UI",
                STATUS="DONE",
                TOTAL_FILES=2,
                DONE_FILES=2,
                FAILED_FILES=0,
                CREATED_BY="owner1",
                CREATED_AT=now,
            )
        )

        # Doc 101: sở hữu bởi owner1, chưa trình duyệt
        conn.execute(
            recon_ocr_doc.insert().values(
                ID=101,
                BATCH_ID=100,
                FILE_NAME="owner1_inv.xml",
                FILE_EXT=".xml",
                FILE_SIZE_BYTES=18,
                STORAGE_PATH=str(file_owner_1),
                SOURCE_KIND="XML",
                DOC_TYPE_CODE="INVOICE",
                EXTRACTION_METHOD="DIRECT_PARSER",
                HEADER_JSON={"doc_no": "HD-101"},
                VALIDATION_JSON={"is_valid": True, "errors": [], "warnings": []},
                REVIEW_STATUS="AUTO_OK",
                APPROVAL_STATE="NONE",
                CREATED_BY="owner1",
                CREATED_AT=now,
                UPDATED_BY="owner1",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

        # Doc 102: sở hữu bởi owner1, đang trình duyệt ở instance 201 (gán cho approver1, ủy quyền cho delegate1)
        conn.execute(
            recon_approval_instance.insert().values(
                ID=201,
                ENTITY_TYPE="OCR_DOC",
                ENTITY_ID=102,
                POLICY_ID=10,
                POLICY_CODE="OCR_POLICY_1",
                POLICY_VERSION=1,
                ROUND_NO=1,
                CURRENT_STEP_NO=1,
                STATUS="IN_PROGRESS",
                SNAPSHOT_SHA256="a" * 64,
                SUBMITTED_BY="owner1",
                SUBMITTED_AT=now,
                ROW_VERSION=1,
            )
        )
        conn.execute(
            recon_approval_step_task.insert().values(
                ID=301,
                INSTANCE_ID=201,
                ROUND_NO=1,
                STEP_NO=1,
                STEP_NAME="Kế toán trưởng duyệt",
                ASSIGNED_TYPE="USERS",
                ASSIGNED_REFS_JSON=["approver1"],
                APPROVAL_MODE="ANY_ONE",
                STATUS="PENDING",
                CREATED_AT=now,
            )
        )
        conn.execute(
            recon_approval_delegation.insert().values(
                ID=401,
                FROM_USER_ID=4,
                TO_USER_ID=5,
                ENTITY_TYPE="OCR_DOC",
                POLICY_ID=None,
                VALID_FROM=now - timedelta(days=1),
                VALID_TO=now + timedelta(days=7),
                IS_ACTIVE="Y",
                CREATED_BY="approver1",
                CREATED_AT=now,
                ROW_VERSION=1,
            )
        )
        conn.execute(
            recon_ocr_doc.insert().values(
                ID=102,
                BATCH_ID=100,
                FILE_NAME="owner2_inv.xml",
                FILE_EXT=".xml",
                FILE_SIZE_BYTES=18,
                STORAGE_PATH=str(file_owner_2),
                SOURCE_KIND="XML",
                DOC_TYPE_CODE="INVOICE",
                EXTRACTION_METHOD="DIRECT_PARSER",
                HEADER_JSON={"doc_no": "HD-102"},
                VALIDATION_JSON={"is_valid": True, "errors": [], "warnings": []},
                REVIEW_STATUS="AUTO_OK",
                APPROVAL_INSTANCE_ID=201,
                APPROVAL_STATE="IN_PROGRESS",
                CREATED_BY="owner1",
                CREATED_AT=now,
                UPDATED_BY="owner1",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    app = Flask(__name__)
    app.secret_key = "test-ocr-row-auth-secret"
    app.register_blueprint(file_bp)

    def _make_client(ctx: Ctx):
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["user_id"] = ctx.user_id
            sess["username"] = ctx.username
            sess["full_name"] = ctx.full_name
            sess["roles"] = list(ctx.roles)
            sess["session_version"] = 1
        return client

    ctxs = {
        "admin": Ctx(user_id=1, username="admin_user", full_name="Admin", roles=("ADMIN",), is_admin=True),
        "owner": Ctx(user_id=2, username="owner1", full_name="Owner One", roles=("OPERATOR",), is_admin=False),
        "stranger": Ctx(user_id=3, username="stranger", full_name="Stranger", roles=("OPERATOR",), is_admin=False),
        "approver": Ctx(user_id=4, username="approver1", full_name="Approver One", roles=("OPERATOR",), is_admin=False),
        "delegate": Ctx(user_id=5, username="delegate1", full_name="Delegate One", roles=("OPERATOR",), is_admin=False),
    }

    try:
        yield {"engine": engine, "ctxs": ctxs, "make_client": _make_client}
    finally:
        engine.dispose()
        dispose_db_engines()
        clear_perm_cache()
        get_settings.cache_clear()


def test_repo_list_docs_chunking_and_empty_ids(ocr_row_auth_env: dict[str, Any]) -> None:
    """Kiểm tra DB-002: list_docs xử lý an toàn khi accessible_approval_instance_ids rỗng hoặc > 1000 phần tử."""
    engine = ocr_row_auth_env["engine"]
    with engine.connect() as conn:
        # Danh sách rỗng vẫn trả về chứng từ CREATED_BY của user mà không phát sinh IN ()
        docs_empty = ocr_repo.list_docs(
            conn,
            created_by_owner="owner1",
            accessible_approval_instance_ids=[],
        )
        assert {d["id"] for d in docs_empty} == {101, 102}

        # Danh sách > 1000 phần tử chia chunk an toàn, stranger vẫn thấy doc 102 nếu instance 201 nằm trong list
        big_ids = list(range(1000, 2205)) + [201]
        docs_big = ocr_repo.list_docs(
            conn,
            created_by_owner="stranger",
            accessible_approval_instance_ids=big_ids,
        )
        assert [d["id"] for d in docs_big] == [102]


def test_admin_can_access_all_ocr_docs_and_routes(ocr_row_auth_env: dict[str, Any]) -> None:
    engine = ocr_row_auth_env["engine"]
    admin_ctx = ocr_row_auth_env["ctxs"]["admin"]
    make_client = ocr_row_auth_env["make_client"]

    res_list = list_ocr_docs(admin_ctx, engine=engine)
    assert res_list.ok and {d["id"] for d in res_list.data} == {101, 102}

    res_detail = get_ocr_doc_detail(admin_ctx, 101, engine=engine)
    assert res_detail.ok and res_detail.data["id"] == 101

    res_upd = update_ocr_doc_review(
        admin_ctx,
        101,
        OcrDocReviewUpdateDTO(
            header={"doc_no": "HD-101-ADM"},
            lines=[OcrLineDTO(line_no=1, item_name="SP A")],
            review_note="Admin edit",
            row_version=1,
        ),
        engine=engine,
    )
    assert res_upd.ok and res_upd.data["header"]["doc_no"] == "HD-101-ADM"

    res_exp = export_ocr_doc_excel(admin_ctx, 101, engine=engine)
    assert res_exp.ok

    client = make_client(admin_ctx)
    assert client.get("/download/ocr-doc/101").status_code == 200
    assert client.get("/download/ocr-export/101").status_code == 200
    assert client.get("/download/ocr-doc/102").status_code == 200
    assert client.get("/download/ocr-export/102").status_code == 200


def test_owner_allowed_and_stranger_forbidden_across_services_and_routes(
    ocr_row_auth_env: dict[str, Any],
) -> None:
    engine = ocr_row_auth_env["engine"]
    owner_ctx = ocr_row_auth_env["ctxs"]["owner"]
    stranger_ctx = ocr_row_auth_env["ctxs"]["stranger"]
    make_client = ocr_row_auth_env["make_client"]

    # Chủ sở hữu xem, sửa, export, download được chứng từ của mình
    res_owner_list = list_ocr_docs(owner_ctx, engine=engine)
    assert res_owner_list.ok and {d["id"] for d in res_owner_list.data} == {101, 102}
    assert get_ocr_doc_detail(owner_ctx, 101, engine=engine).ok
    assert update_ocr_doc_review(
        owner_ctx,
        101,
        OcrDocReviewUpdateDTO(
            header={"doc_no": "HD-101-OWN"},
            lines=[OcrLineDTO(line_no=1, item_name="SP B")],
            row_version=1,
        ),
        engine=engine,
    ).ok
    assert export_ocr_doc_excel(owner_ctx, 101, engine=engine).ok

    owner_client = make_client(owner_ctx)
    assert owner_client.get("/download/ocr-doc/101").status_code == 200
    assert owner_client.get("/download/ocr-export/101").status_code == 200

    # Người lạ bị chặn ở cả 4 service và 2 Flask download routes
    res_stranger_list = list_ocr_docs(stranger_ctx, engine=engine)
    assert res_stranger_list.ok and res_stranger_list.data == []

    res_det = get_ocr_doc_detail(stranger_ctx, 101, engine=engine)
    assert not res_det.ok and res_det.code == ErrorCode.FORBIDDEN

    res_upd = update_ocr_doc_review(
        stranger_ctx,
        101,
        OcrDocReviewUpdateDTO(
            header={"doc_no": "HACK"},
            lines=[],
            row_version=2,
        ),
        engine=engine,
    )
    assert not res_upd.ok and res_upd.code == ErrorCode.FORBIDDEN

    res_exp = export_ocr_doc_excel(stranger_ctx, 101, engine=engine)
    assert not res_exp.ok and res_exp.code == ErrorCode.FORBIDDEN

    from app.services.ocr_studio import (
        purge_ocr_doc_file,
        push_ocr_doc_to_dataset,
        reprocess_ocr_doc,
    )

    res_reproc = reprocess_ocr_doc(stranger_ctx, 101, engine=engine)
    assert not res_reproc.ok and res_reproc.code == ErrorCode.FORBIDDEN

    res_push = push_ocr_doc_to_dataset(stranger_ctx, 101, 1, engine=engine)
    assert not res_push.ok and res_push.code == ErrorCode.FORBIDDEN

    res_purge = purge_ocr_doc_file(stranger_ctx, 101, engine=engine)
    assert not res_purge.ok and res_purge.code == ErrorCode.FORBIDDEN

    stranger_client = make_client(stranger_ctx)
    assert stranger_client.get("/download/ocr-doc/101").status_code == 403
    assert stranger_client.get("/download/ocr-export/101").status_code == 403
    assert stranger_client.get("/download/ocr-doc/102").status_code == 403
    assert stranger_client.get("/download/ocr-export/102").status_code == 403


def test_assigned_approver_and_active_delegate_can_view_and_download(
    ocr_row_auth_env: dict[str, Any],
) -> None:
    engine = ocr_row_auth_env["engine"]
    approver_ctx = ocr_row_auth_env["ctxs"]["approver"]
    delegate_ctx = ocr_row_auth_env["ctxs"]["delegate"]
    make_client = ocr_row_auth_env["make_client"]

    for ctx in (approver_ctx, delegate_ctx):
        res_list = list_ocr_docs(ctx, engine=engine)
        assert res_list.ok
        assert [d["id"] for d in res_list.data] == [102]

        res_detail = get_ocr_doc_detail(ctx, 102, engine=engine)
        assert res_detail.ok and res_detail.data["id"] == 102

        # Không có quyền với doc 101 (không phải người tạo, không có instance trình duyệt)
        res_101 = get_ocr_doc_detail(ctx, 101, engine=engine)
        assert not res_101.ok and res_101.code == ErrorCode.FORBIDDEN

        client = make_client(ctx)
        assert client.get("/download/ocr-doc/102").status_code == 200
        assert client.get("/download/ocr-export/102").status_code == 200
        assert client.get("/download/ocr-doc/101").status_code == 403
