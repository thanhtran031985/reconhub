from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_issue,
    recon_result_row,
    recon_run,
    recon_template,
    recon_user,
)
from app.schemas.errors import ErrorCode
from app.services.issue import (
    bulk_update_issues_by_ids,
    bulk_upsert_issues,
    get_issue,
    get_issue_for_row,
    list_issues,
    list_reasons,
    update_issue_by_id,
    upsert_issue_for_row,
)


@pytest.fixture
def issue_env(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "issue_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-123456789")

    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    operator_ctx = Ctx(
        user_id=10,
        username="operator_tester",
        roles=[Role.OPERATOR],
        full_name="Operator Tester",
    )
    viewer_ctx = Ctx(
        user_id=20,
        username="viewer_tester",
        roles=[Role.VIEWER],
        full_name="Viewer Tester",
    )
    admin_ctx = Ctx(
        user_id=1,
        username="admin_tester",
        roles=[Role.ADMIN],
        full_name="Admin Tester",
    )

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Seed data: template, data source, run, user
    with engine.begin() as conn:
        ds_id = conn.execute(
            recon_data_source.insert().values(
                NAME="DS Test",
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
                CODE="TMPL_ISSUE_TEST",
                NAME="Template Issue Test",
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
                CREATED_BY="operator_tester",
                CREATED_AT=now,
            )
        ).inserted_primary_key[0]

        conn.execute(
            recon_user.insert().values(
                ID=10,
                USERNAME="operator_tester",
                FULL_NAME="Operator Tester",
                PASSWORD_HASH="hash",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )

        # Chèn 1 dòng kết quả lệch
        conn.execute(
            recon_result_row.insert().values(
                RUN_ID=run_id,
                ROW_NO=1,
                KEY_TEXT="INV_99999",
                KEY_HASH="hash_inv_99999",
                STATUS="DIFF",
                KEY_JSON={"invoice_no": "INV_99999"},
                EXCEL_JSON={"amount": 1000},
                DB_JSON={"amount": 950},
                DIFF_JSON={"amount": 50},
                ABS_DIFF_MAIN=50,
                ABS_DIFF_SORT=50.0,
            )
        )

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine, {10: ["OPERATOR"]})

    return engine, operator_ctx, viewer_ctx, admin_ctx, tmpl_id, run_id


def test_list_reasons(issue_env):
    _, _, viewer_ctx, _, _, _ = issue_env

    res = list_reasons(viewer_ctx)
    assert res.ok is True
    reasons = res.data
    assert len(reasons) >= 6
    codes = {r["CODE"] for r in reasons}
    assert "ROUNDING" in codes
    assert "TIMING" in codes
    assert "SYSTEM_BUG" in codes
    assert "POLICY_EXCEPTION" in codes


def test_permissions_viewer_cannot_update(issue_env):
    _, _, viewer_ctx, _, _, run_id = issue_env

    # Viewer không được phép cập nhật issue
    r1 = upsert_issue_for_row(
        viewer_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        status="IN_PROGRESS",
    )
    assert r1.ok is False
    assert r1.code == ErrorCode.FORBIDDEN

    r2 = bulk_upsert_issues(
        viewer_ctx,
        run_id=run_id,
        row_nos=[1],
        reason_code="ROUNDING",
        status="RESOLVED",
    )
    assert r2.ok is False
    assert r2.code == ErrorCode.FORBIDDEN


def test_upsert_issue_for_row(issue_env):
    engine, operator_ctx, _, _, tmpl_id, run_id = issue_env

    # 1. Tạo issue mới cho dòng kết quả số 1
    res = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        assignee_id=10,
        status="IN_PROGRESS",
        note="Đang kiểm tra lệch làm tròn tiền thuế",
    )
    assert res.ok is True
    issue_id = res.data["issue_id"]
    assert res.data["action"] == "CREATE_ISSUE"
    assert res.data["status"] == "IN_PROGRESS"

    # 2. Đọc lại thông tin issue
    iss = get_issue(operator_ctx, issue_id=issue_id)
    assert iss.ok is True
    assert iss.data["STATUS"] == "IN_PROGRESS"
    assert iss.data["REASON_CODE"] == "ROUNDING"
    assert iss.data["REASON_LABEL"] == "Lệch làm tròn số thập phân"
    assert iss.data["ASSIGNEE_USERNAME"] == "operator_tester"
    assert iss.data["KEY_TEXT"] == "INV_99999"

    # 3. Lấy issue theo dòng của run
    row_iss = get_issue_for_row(operator_ctx, run_id=run_id, row_no=1)
    assert row_iss.ok is True
    assert row_iss.data is not None
    assert row_iss.data["ID"] == issue_id

    # 4. Cập nhật issue sang ACCEPTED (chấp nhận lệch)
    res_upd = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="POLICY_EXCEPTION",
        assignee_id=10,
        status="ACCEPTED",
        note="Chấp nhận lệch theo công văn phê duyệt",
    )
    assert res_upd.ok is True
    assert res_upd.data["action"] == "UPDATE_ISSUE"
    assert res_upd.data["status"] == "ACCEPTED"

    # Kiểm tra audit log
    with engine.connect() as conn:
        audits = (
            conn.execute(
                select(recon_audit_log).where(
                    recon_audit_log.c.ENTITY == "ISSUE",
                    recon_audit_log.c.ENTITY_ID == str(issue_id),
                )
            )
            .mappings()
            .all()
        )
        assert len(audits) >= 2


def test_bulk_upsert_issues_performance(issue_env):
    """Kiểm tra xử lý hàng loạt 100 dòng thỏa tiêu chí nghiệm thu < 2 giây."""
    engine, operator_ctx, _, _, tmpl_id, run_id = issue_env

    # Tạo 100 dòng kết quả
    rows = []
    for i in range(10, 110):
        rows.append(
            {
                "RUN_ID": run_id,
                "ROW_NO": i,
                "KEY_TEXT": f"INV_BULK_{i}",
                "KEY_HASH": f"hash_bulk_{i}",
                "STATUS": "DIFF",
                "KEY_JSON": {"inv": f"INV_BULK_{i}"},
                "EXCEL_JSON": {"val": 100},
                "DB_JSON": {"val": 90},
                "DIFF_JSON": {"val": 10},
            }
        )

    with engine.begin() as conn:
        conn.execute(recon_result_row.insert(), rows)

    row_nos = list(range(10, 110))
    assert len(row_nos) == 100

    # Đo thời gian xử lý hàng loạt
    start_time = time.perf_counter()
    bulk_res = bulk_upsert_issues(
        operator_ctx,
        run_id=run_id,
        row_nos=row_nos,
        reason_code="TIMING",
        assignee_id=10,
        status="RESOLVED",
        note="Đã đối chiếu bù vào kỳ sau",
    )
    duration_s = time.perf_counter() - start_time

    assert bulk_res.ok is True
    assert bulk_res.data["count"] == 100
    # Tiêu chí chấp nhận: < 2 giây
    assert duration_s < 2.0, f"Xử lý hàng loạt 100 dòng mất {duration_s:.3f}s (vượt quá 2 giây)!"

    # Kiểm tra trong DB có đủ 100 issue
    with engine.connect() as conn:
        cnt = conn.execute(
            select(recon_issue).where(
                recon_issue.c.TEMPLATE_ID == tmpl_id,
                recon_issue.c.REASON_CODE == "TIMING",
            )
        ).fetchall()
        assert len(cnt) == 100


def test_list_issues_filters_and_kpis(issue_env):
    engine, operator_ctx, viewer_ctx, _, tmpl_id, run_id = issue_env

    # Tạo thêm 2 issue với các trạng thái khác nhau
    upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        status="OPEN",
        note="Lệch tiền lẻ",
    )

    # Chèn dòng thứ 2
    with engine.begin() as conn:
        conn.execute(
            recon_result_row.insert().values(
                RUN_ID=run_id,
                ROW_NO=2,
                KEY_TEXT="INV_CUSTOMER_X",
                KEY_HASH="hash_customer_x",
                STATUS="MISSING_DB",
                KEY_JSON={"inv": "INV_CUSTOMER_X"},
            )
        )

    upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=2,
        reason_code="SYSTEM_BUG",
        status="RESOLVED",
        note="Lỗi đồng bộ API",
    )

    # 1. List tất cả
    lst = list_issues(operator_ctx, template_id=tmpl_id)
    assert lst.ok is True
    assert lst.data["total"] >= 2
    assert lst.data["kpis"]["open"] >= 1
    assert lst.data["kpis"]["resolved"] >= 1

    # 2. Lọc theo trạng thái
    lst_open = list_issues(operator_ctx, status="OPEN")
    assert lst_open.ok is True
    assert all(it["STATUS"] == "OPEN" for it in lst_open.data["items"])

    # 3. Tìm kiếm theo từ khóa
    lst_search = list_issues(operator_ctx, search="CUSTOMER_X")
    assert lst_search.ok is True
    assert len(lst_search.data["items"]) == 1
    assert lst_search.data["items"][0]["KEY_TEXT"] == "INV_CUSTOMER_X"


def test_upsert_issue_for_row_accepts_lookup_status(issue_env):
    """Task 85 (D6): trạng thái mới thêm ở /lookups (ISSUE_STATUS) phải lưu
    được qua upsert_issue_for_row; trạng thái lạ không có trong lookup vẫn lỗi."""
    engine, operator_ctx, _, admin_ctx, _, run_id = issue_env

    from app.services.lookup import create_lookup_code, ensure_default_lookup_data

    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
    created = create_lookup_code(
        admin_ctx,
        lookup_type="ISSUE_STATUS",
        lookup_code="PENDING_REVIEW",
        meaning="Chờ duyệt lại",
        display_order=5,
    )
    assert created.ok, created.message

    res = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        status="PENDING_REVIEW",
        note="Trạng thái mới từ lookup",
    )
    assert res.ok, res.message
    assert res.data["status"] == "PENDING_REVIEW"

    bad = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        status="BOGUS_STATUS",
    )
    assert bad.ok is False
    assert bad.code == ErrorCode.VALIDATION_ERROR


def test_upsert_issue_for_row_accepts_lookup_only_reason(issue_env):
    """Task 85 (D6): mã lý do chỉ có trong lookup (không có trong bảng
    RECON_ISSUE_REASON) vẫn lưu được; nhãn hiển thị fallback bằng chính mã
    ở trang issues (REASON_LABEL or REASON_CODE)."""
    engine, operator_ctx, _, admin_ctx, _, run_id = issue_env

    from app.services.lookup import create_lookup_code, ensure_default_lookup_data

    with engine.begin() as conn:
        ensure_default_lookup_data(conn)
    created = create_lookup_code(
        admin_ctx,
        lookup_type="ISSUE_REASON",
        lookup_code="NEW_REASON",
        meaning="Nguyên nhân mới từ lookup",
        display_order=7,
    )
    assert created.ok, created.message

    res = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="NEW_REASON",
        status="OPEN",
    )
    assert res.ok, res.message
    iss = get_issue(operator_ctx, issue_id=res.data["issue_id"])
    assert iss.ok
    assert iss.data["REASON_CODE"] == "NEW_REASON"
    # Mã lookup được đồng bộ sang RECON_ISSUE_REASON nên nhãn hiển thị đúng.
    assert iss.data["REASON_LABEL"] == "Nguyên nhân mới từ lookup"


def _seed_issues_87(engine, tmpl_id, run_id):
    """Seed run2 + 3 issue cho task 87.

    A: run1, OPEN, đã giao (ASSIGNEE_ID=10); B: run1, OPEN, chưa giao;
    C: run2, RESOLVED, chưa giao. Trả (run2_id, id_a, id_b, id_c).
    """
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        ds_id = conn.execute(select(recon_run.c.DATA_SOURCE_ID).where(recon_run.c.ID == run_id)).scalar()
        run2_id = conn.execute(
            recon_run.insert().values(
                TEMPLATE_ID=tmpl_id,
                TEMPLATE_VERSION=1,
                PROFILE_CODE="DEFAULT",
                DATA_SOURCE_ID=ds_id,
                STATUS="DONE",
                P_FROM=now,
                P_TO=now,
                CREATED_BY="operator_tester",
                CREATED_AT=now,
            )
        ).inserted_primary_key[0]

        def _ins(first_run, status, assignee, key):
            return conn.execute(
                recon_issue.insert().values(
                    TEMPLATE_ID=tmpl_id,
                    PROFILE_CODE="DEFAULT",
                    KEY_TEXT=key,
                    KEY_HASH=f"hash_{key}",
                    FIRST_RUN_ID=first_run,
                    LAST_RUN_ID=first_run,
                    STATUS=status,
                    REASON_CODE="ROUNDING",
                    ASSIGNEE_ID=assignee,
                    NOTE=None,
                    UPDATED_AT=now,
                    UPDATED_BY="operator_tester",
                    ROW_VERSION=1,
                )
            ).inserted_primary_key[0]

        id_a = _ins(run_id, "OPEN", 10, "INV_87_A")
        id_b = _ins(run_id, "OPEN", None, "INV_87_B")
        id_c = _ins(run2_id, "RESOLVED", None, "INV_87_C")
    return run2_id, id_a, id_b, id_c


class TestListIssuesFilters87:
    def test_unassigned_only(self, issue_env):
        engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
        _, _, id_b, id_c = _seed_issues_87(engine, tmpl_id, run_id)
        res = list_issues(operator_ctx, unassigned_only=True)
        assert res.ok, res.message
        got = {it["ID"] for it in res.data["items"]}
        assert got == {id_b, id_c}
        assert res.data["total"] == len(res.data["items"]) == 2

    def test_run_id_filter(self, issue_env):
        engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
        run2_id, _, _, id_c = _seed_issues_87(engine, tmpl_id, run_id)
        res = list_issues(operator_ctx, run_id=run2_id)
        assert res.ok, res.message
        assert [it["ID"] for it in res.data["items"]] == [id_c]
        assert res.data["total"] == 1

    def test_combined_run_status_unassigned(self, issue_env):
        engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
        _, _, id_b, _ = _seed_issues_87(engine, tmpl_id, run_id)
        res = list_issues(operator_ctx, run_id=run_id, status="OPEN", unassigned_only=True)
        assert res.ok, res.message
        assert [it["ID"] for it in res.data["items"]] == [id_b]
        assert res.data["total"] == 1

    def test_no_new_params_unchanged(self, issue_env):
        engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
        _, id_a, id_b, id_c = _seed_issues_87(engine, tmpl_id, run_id)
        res = list_issues(operator_ctx)
        assert res.ok, res.message
        assert {it["ID"] for it in res.data["items"]} == {id_a, id_b, id_c}
        assert res.data["total"] == 3


class TestIssueStatusValidationLookup87:
    """Task 87 (D6): drawer/bulk ở /issues đọc trạng thái từ lookup nên
    trạng thái mới thêm ở /lookups cũng phải lưu được (như upsert ở task 85)."""

    def test_update_and_bulk_accept_lookup_status(self, issue_env):
        engine, operator_ctx, _, admin_ctx, tmpl_id, run_id = issue_env
        _, id_a, _, _ = _seed_issues_87(engine, tmpl_id, run_id)

        from app.services.lookup import create_lookup_code, ensure_default_lookup_data

        with engine.begin() as conn:
            ensure_default_lookup_data(conn)
        created = create_lookup_code(
            admin_ctx,
            lookup_type="ISSUE_STATUS",
            lookup_code="ON_HOLD",
            meaning="Tạm giữ",
            display_order=50,
        )
        assert created.ok, created.message

        res = update_issue_by_id(operator_ctx, issue_id=id_a, status="ON_HOLD")
        assert res.ok, res.message
        assert res.data["STATUS"] == "ON_HOLD"

        bulk = bulk_update_issues_by_ids(operator_ctx, issue_ids=[id_a], status="ON_HOLD")
        assert bulk.ok, bulk.message
        assert bulk.data["count"] == 1

        bulk2 = bulk_upsert_issues(operator_ctx, run_id=run_id, row_nos=[1], status="ON_HOLD")
        assert bulk2.ok, bulk2.message

    def test_invalid_status_still_rejected(self, issue_env):
        engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
        _, id_a, _, _ = _seed_issues_87(engine, tmpl_id, run_id)
        res = update_issue_by_id(operator_ctx, issue_id=id_a, status="BOGUS")
        assert res.ok is False
        assert res.code == ErrorCode.VALIDATION_ERROR


def test_issue_approval_lock_guards_approved_and_run_result_upserts(issue_env):
    """Finding #4: chặn sửa ISSUE đã APPROVED hoặc đang IN_PROGRESS qua cả update_by_id, upsert_issue_for_row và bulk_upsert_issues."""
    from app.db.metadata import recon_approval_policy, recon_approval_policy_step

    engine, operator_ctx, _, _, tmpl_id, run_id = issue_env
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Tạo issue cho dòng kết quả #1 của run_id
    created = upsert_issue_for_row(
        operator_ctx,
        run_id=run_id,
        row_no=1,
        reason_code="ROUNDING",
        status="OPEN",
        note="Khởi tạo issue",
    )
    assert created.ok and created.data
    issue_id = created.data["issue_id"]

    # 1. Khi APPROVAL_STATE == "IN_PROGRESS" -> chặn cả 4 đường ghi với APPROVAL_DOC_LOCKED
    with engine.begin() as conn:
        conn.execute(
            recon_issue.update().where(recon_issue.c.ID == issue_id).values(APPROVAL_STATE="IN_PROGRESS")
        )
    for res in (
        update_issue_by_id(operator_ctx, issue_id=issue_id, note="Sửa trực tiếp"),
        bulk_update_issues_by_ids(operator_ctx, issue_ids=[issue_id], note="Bulk sửa"),
        upsert_issue_for_row(operator_ctx, run_id=run_id, row_no=1, status="OPEN", note="Upsert từ kết quả run"),
        bulk_upsert_issues(operator_ctx, run_id=run_id, row_nos=[1], status="OPEN", note="Bulk upsert từ kết quả run"),
    ):
        assert not res.ok and res.code == ErrorCode.APPROVAL_DOC_LOCKED

    # 2. Khi APPROVAL_STATE == "APPROVED" -> khóa hoàn toàn, chặn cả 4 đường ghi với APPROVAL_DOC_LOCKED
    with engine.begin() as conn:
        conn.execute(
            recon_issue.update().where(recon_issue.c.ID == issue_id).values(APPROVAL_STATE="APPROVED", STATUS="RESOLVED")
        )
    for res in (
        update_issue_by_id(operator_ctx, issue_id=issue_id, status="OPEN", note="Mở lại sau khi đã duyệt"),
        bulk_update_issues_by_ids(operator_ctx, issue_ids=[issue_id], note="Bulk sửa sau khi đã duyệt"),
        upsert_issue_for_row(operator_ctx, run_id=run_id, row_no=1, status="OPEN", note="Upsert đè issue đã duyệt"),
        bulk_upsert_issues(operator_ctx, run_id=run_id, row_nos=[1], status="OPEN", note="Bulk upsert đè issue đã duyệt"),
    ):
        assert not res.ok and res.code == ErrorCode.APPROVAL_DOC_LOCKED

    # 3. Khi APPROVAL_STATE == "NONE" nhưng có quy trình ISSUE đang bật khớp -> chặn vượt rào RESOLVED qua upsert & bulk_upsert
    with engine.begin() as conn:
        conn.execute(
            recon_issue.update().where(recon_issue.c.ID == issue_id).values(APPROVAL_STATE="NONE", STATUS="OPEN")
        )
        pol_id = conn.execute(
            recon_approval_policy.insert().values(
                CODE="WF_ISSUE_LOCK4",
                NAME="Quy trình bắt buộc duyệt ISSUE",
                ENTITY_TYPE="ISSUE",
                SCOPE_FILTER_JSON={},
                TRIGGER_MODE="MANUAL_SUBMIT",
                CONDITION_RULES_JSON=None,
                PRIORITY=1,
                MAKER_CHECKER_MODE="NO_SELF_APPROVE",
                REQUIRE_COMMENT_ON_OVERRIDE="Y",
                POST_ACTION_JSON={},
                POLICY_VERSION=1,
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        ).inserted_primary_key[0]
        conn.execute(
            recon_approval_policy_step.insert().values(
                POLICY_ID=pol_id,
                STEP_NO=1,
                STEP_NAME="Kiểm soát",
                APPROVER_TYPE="ROLE",
                APPROVER_REFS_JSON=["ADMIN"],
                APPROVAL_MODE="ANY_ONE",
                SEND_BACK_TARGET="SUBMITTER",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )

    bypass_single = upsert_issue_for_row(operator_ctx, run_id=run_id, row_no=1, status="RESOLVED")
    assert not bypass_single.ok and bypass_single.code == ErrorCode.APPROVAL_INVALID_STATE
    bypass_bulk = bulk_upsert_issues(operator_ctx, run_id=run_id, row_nos=[1], status="ACCEPTED")
    assert not bypass_bulk.ok and bypass_bulk.code == ErrorCode.APPROVAL_INVALID_STATE
