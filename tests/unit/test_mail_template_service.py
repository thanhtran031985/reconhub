"""Unit tests for Mail Template Studio Service V2 (Versioning, Rule Binding & RBAC)."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx
from app.db.metadata import metadata, recon_audit_log, recon_role_menu, recon_user
from app.schemas.errors import ErrorCode
from app.services.mail_template_studio import (
    _make_default_design_for_event,
    activate_version,
    bind_event_template,
    clone_version,
    create_mail_template,
    get_active_template_for_event,
    get_mail_template_detail,
    list_mail_templates,
    list_rule_bindings,
    save_draft_version,
    toggle_mail_template_active,
)
from app.services.mail_template_studio import (
    test_send_template as exec_test_send_template,
)
from app.services.perm import clear_perm_cache
from tests.conftest import seed_perm_basics


@pytest.fixture(autouse=True)
def isolated_studio_db(tmp_path, monkeypatch):
    """Cách ly database hoàn toàn trên tmp_path."""
    db_file = tmp_path / "studio_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    engine = create_engine(db_url)
    metadata.create_all(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.title(),
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="seed",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
    seed_perm_basics(engine, assignments={1: ["ADMIN"], 2: ["VIEWER"]})
    clear_perm_cache()

    # Mock get_recon_engine cho các modules liên quan
    monkeypatch.setattr("app.services.mail_template_studio.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.smtp_settings.get_recon_engine", lambda: engine)
    yield engine
    clear_perm_cache()
    engine.dispose()


@pytest.fixture
def admin_ctx() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin", roles=["ADMIN"])


@pytest.fixture
def viewer_ctx() -> Ctx:
    return Ctx(user_id=2, username="viewer", full_name="Viewer", roles=["VIEWER"])


def test_default_design_v2_uses_brand_shell_without_raw_html():
    for ev_code in (
        "BATCH_RUN_COMPLETED",
        "USER_CREATED",
        "PASSWORD_RESET",
        "REPORT_EXPORT_COMPLETED",
        "TEMPLATE_LIST_EXPORT",
        "USER_LIST_EXPORT",
        "GENERAL_EXPORT",
    ):
        design = _make_default_design_for_event(ev_code)
        assert design["schemaVersion"] == 2
        assert design["brandShell"]["enabled"] is True
        assert design["brandShell"]["subtitle"]
        assert design["brandShell"]["footerText"]
        block_types = [b["type"] for b in design["blocks"]]
        assert "header" not in block_types
        assert "footer" not in block_types
        for blk in design["blocks"]:
            txt = str(blk.get("text") or "")
            assert "<strong>" not in txt
            assert "<br>" not in txt
            assert "<code>" not in txt


def test_create_and_get_mail_template(admin_ctx):
    # Tạo mới template
    res = create_mail_template(
        admin_ctx,
        code="TMPL_TEST_BATCH",
        name="Mẫu chạy bộ thử nghiệm",
        event_code="BATCH_RUN_COMPLETED",
        description="Mô tả mẫu",
    )
    assert res.ok
    data = res.data
    assert data["template"]["code"] == "TMPL_TEST_BATCH"
    assert data["template"]["event_code"] == "BATCH_RUN_COMPLETED"
    assert data["template"]["bound_events"] == []
    assert data["template"]["is_bound_rule"] is False
    assert len(data["versions"]) == 1
    assert data["versions"][0]["version_no"] == 1
    assert data["versions"][0]["status"] == "DRAFT"
    assert data["current_version"]["version_no"] == 1
    assert data["current_version"]["design_json"]["schemaVersion"] == 2

    # Thử tạo trùng mã CODE -> Báo lỗi DUPLICATE
    res_dup = create_mail_template(
        admin_ctx,
        code="TMPL_TEST_BATCH",
        name="Trùng mã",
        event_code="BATCH_RUN_COMPLETED",
    )
    assert not res_dup.ok
    assert res_dup.code == ErrorCode.TEMPLATE_CODE_EXISTS


def test_list_and_search_templates(admin_ctx):
    create_mail_template(admin_ctx, "TMPL_ONE", "Báo cáo doanh thu", "REPORT_EXPORT_COMPLETED")
    create_mail_template(admin_ctx, "TMPL_TWO", "Bộ chạy cuối tháng", "BATCH_RUN_COMPLETED")

    # List all
    res = list_mail_templates(admin_ctx)
    assert res.ok
    assert len(res.data) >= 2
    assert "bound_events" in res.data[0]
    assert "is_bound_rule" in res.data[0]

    # Search keyword
    res_search = list_mail_templates(admin_ctx, search="doanh thu")
    assert res_search.ok
    assert len(res_search.data) == 1
    assert res_search.data[0]["code"] == "TMPL_ONE"

    # Filter by event
    res_event = list_mail_templates(admin_ctx, event_code="BATCH_RUN_COMPLETED")
    assert res_event.ok
    assert any(t["code"] == "TMPL_TWO" for t in res_event.data)


def test_save_draft_preserves_immutable_event_code(admin_ctx):
    created = create_mail_template(
        admin_ctx,
        code="TMPL_IMMUTABLE_EV",
        name="Mẫu giữ cố định sự kiện",
        event_code="GENERAL_EXPORT",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    # Truyền page_code="user" hoặc "template" cũng KHÔNG được tự ý ghi đè EVENT_CODE hay MENU_CODE
    save_res = save_draft_version(
        admin_ctx,
        template_id=tmpl_id,
        version_id=v1_id,
        subject="[ReconHub] Kết xuất chung",
        preheader="",
        design_json=created["current_version"]["design_json"],
        page_code="user",
    )
    assert save_res.ok
    assert save_res.data["template"]["event_code"] == "GENERAL_EXPORT"
    assert save_res.data["template"]["menu_code"] == "common"


def test_save_draft_and_auto_clone_on_active(admin_ctx):
    created = create_mail_template(
        admin_ctx,
        code="TMPL_EDIT_FLOW",
        name="Mẫu kiểm tra sửa đổi",
        event_code="BATCH_RUN_COMPLETED",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    # 1. Sửa version DRAFT: ghi đè trực tiếp
    design_v1 = dict(created["current_version"]["design_json"])
    design_v1["blocks"][0]["text"] = "Tiêu đề đã sửa v1"
    save_res = save_draft_version(
        admin_ctx,
        template_id=tmpl_id,
        version_id=v1_id,
        subject="Tiêu đề email v1 mới",
        preheader="Preheader v1",
        design_json=design_v1,
    )
    assert save_res.ok
    assert save_res.data["current_version"]["id"] == v1_id
    assert save_res.data["current_version"]["version_no"] == 1
    assert save_res.data["current_version"]["status"] == "DRAFT"

    # 2. Kích hoạt v1 thành ACTIVE -> tự động gắn rule cho BATCH_RUN_COMPLETED vì chưa có rule
    act_res = activate_version(admin_ctx, template_id=tmpl_id, version_id=v1_id)
    assert act_res.ok
    assert act_res.data["current_version"]["status"] == "ACTIVE"
    assert act_res.data["template"]["current_active_version_id"] == v1_id
    assert act_res.data["template"]["bound_events"] == ["BATCH_RUN_COMPLETED"]
    assert act_res.data["template"]["is_bound_rule"] is True

    # 3. Sửa version đang ACTIVE: tự động clone thành v2 DRAFT!
    design_v2 = dict(design_v1)
    design_v2["blocks"][0]["text"] = "Tiêu đề chuẩn bị cho v2"
    clone_draft_res = save_draft_version(
        admin_ctx,
        template_id=tmpl_id,
        version_id=v1_id,  # Lưu trên bản Active
        subject="Tiêu đề dự thảo v2",
        preheader="Preheader v2",
        design_json=design_v2,
    )
    assert clone_draft_res.ok
    v2_data = clone_draft_res.data
    assert v2_data["current_version"]["version_no"] == 2
    assert v2_data["current_version"]["status"] == "DRAFT"
    # Bản v1 vẫn giữ trạng thái ACTIVE
    v1_check = [v for v in v2_data["versions"] if v["version_no"] == 1][0]
    assert v1_check["status"] == "ACTIVE"
    assert v2_data["template"]["current_active_version_id"] == v1_id


def test_activate_version_archives_previous(admin_ctx):
    created = create_mail_template(
        admin_ctx,
        code="TMPL_ARCHIVE_FLOW",
        name="Mẫu test archive",
        event_code="BATCH_RUN_COMPLETED",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    # Kích hoạt v1
    activate_version(admin_ctx, tmpl_id, v1_id)

    # Nhân bản thành v2
    v2_data = clone_version(admin_ctx, tmpl_id, v1_id).data
    v2_id = v2_data["current_version"]["id"]

    # Kích hoạt v2
    act_v2_res = activate_version(admin_ctx, tmpl_id, v2_id)
    assert act_v2_res.ok
    detail = act_v2_res.data

    # v2 là ACTIVE, v1 chuyển sang ARCHIVED
    v_map = {v["version_no"]: v["status"] for v in detail["versions"]}
    assert v_map[2] == "ACTIVE"
    assert v_map[1] == "ARCHIVED"
    assert detail["template"]["current_active_version_id"] == v2_id


def test_activate_version_fails_on_validation_errors(admin_ctx):
    created = create_mail_template(
        admin_ctx,
        code="TMPL_INVALID",
        name="Mẫu lỗi",
        event_code="BATCH_RUN_COMPLETED",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    # Tạo thiết kế lỗi (không có block nào)
    save_res = save_draft_version(
        admin_ctx,
        template_id=tmpl_id,
        version_id=v1_id,
        subject="",  # Tiêu đề rỗng
        preheader="",
        design_json={"blocks": []},
    )
    assert save_res.ok
    assert len(save_res.data["current_version"]["validation_errors"]) > 0

    # Kích hoạt phải bị từ chối
    act_res = activate_version(admin_ctx, tmpl_id, v1_id)
    assert not act_res.ok
    assert act_res.code == ErrorCode.VALIDATION_ERROR


def test_test_send_template_safe_mock(admin_ctx):
    created = create_mail_template(
        admin_ctx,
        code="TMPL_TEST_SEND",
        name="Mẫu gửi thử",
        event_code="BATCH_RUN_COMPLETED",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]

    with (
        patch("app.services.mail_template_studio.get_smtp_config_internal") as mock_smtp,
        patch("app.services.mail_template_studio.send_smtp_email") as mock_send,
    ):
        mock_smtp.return_value = {
            "host": "smtp.test.local",
            "port": 587,
            "security": "STARTTLS",
            "username": "user",
            "password": "pw",
            "from_email": "noreply@test.local",
            "from_name": "ReconHub",
        }
        mock_send.return_value = {"ok": True}

        res = exec_test_send_template(
            admin_ctx,
            template_id=tmpl_id,
            version_id=v1_id,
            recipient_email="tester@test.local",
            scenario="error",
        )
        assert res.ok
        assert res.data["recipient"] == "tester@test.local"
        assert res.data["subject"].startswith("[TEST] ")
        mock_send.assert_called_once()
        send_kw = mock_send.call_args.kwargs
        assert send_kw["body_text"]
        assert "<table" not in send_kw["body_text"].lower()


def test_get_active_template_for_event_and_fallback(admin_ctx):
    # Sự kiện chưa có template trong DB -> include_fallback=False trả None, True trả V2 default
    assert get_active_template_for_event("GENERAL_EXPORT", include_fallback=False) is None
    fallback = get_active_template_for_event("GENERAL_EXPORT")
    assert fallback is not None
    assert fallback["code"] == "TMPL_GENERAL_EXPORT_FALLBACK"
    assert fallback["is_fallback"] is True
    assert fallback["design_json"] is not None

    # Tạo và kích hoạt template mới cho GENERAL_EXPORT
    created = create_mail_template(
        admin_ctx,
        code="TMPL_MY_GEN",
        name="Mẫu chung tùy biến",
        event_code="GENERAL_EXPORT",
    ).data
    tmpl_id = created["template"]["id"]
    v1_id = created["current_version"]["id"]
    activate_version(admin_ctx, tmpl_id, v1_id)

    # Lấy lại -> trả về chính template vừa kích hoạt
    active = get_active_template_for_event("GENERAL_EXPORT")
    assert active is not None
    assert active["code"] == "TMPL_MY_GEN"
    assert active["version_id"] == v1_id
    assert active["is_fallback"] is False


def test_rule_binding_lifecycle_validation_and_audit(admin_ctx, isolated_studio_db):
    # 1. Ban đầu tất cả sự kiện đều ở chế độ SYSTEM_DEFAULT
    init_rules = list_rule_bindings(admin_ctx)
    assert init_rules.ok
    by_ev = {r["event_code"]: r for r in init_rules.data}
    assert by_ev["USER_CREATED"]["resolution_mode"] == "SYSTEM_DEFAULT"
    assert by_ev["USER_CREATED"]["bound_template_id"] is None

    # 2. Mẫu mới tạo ở trạng thái DRAFT (chưa Active) -> chặn bind_event_template
    draft_tpl = create_mail_template(
        admin_ctx,
        code="TMPL_WELCOME_DRAFT",
        name="Mẫu chào mừng nháp",
        event_code="USER_CREATED",
    ).data
    draft_id = int(draft_tpl["template"]["id"])
    draft_v1 = int(draft_tpl["current_version"]["id"])

    reject_draft = bind_event_template(admin_ctx, "USER_CREATED", draft_id)
    assert not reject_draft.ok
    assert reject_draft.code == ErrorCode.VALIDATION_ERROR
    assert "Kích hoạt (ACTIVE)" in (reject_draft.message or "")

    # 3. Kích hoạt mẫu #1 -> auto-bind cho USER_CREATED
    activate_version(admin_ctx, draft_id, draft_v1)

    # Tạo và kích hoạt mẫu #2 cho USER_CREATED -> không ghi đè binding đã có của mẫu #1
    second_tpl = create_mail_template(
        admin_ctx,
        code="TMPL_WELCOME_V2",
        name="Mẫu chào mừng số 2",
        event_code="USER_CREATED",
    ).data
    second_id = int(second_tpl["template"]["id"])
    second_v1 = int(second_tpl["current_version"]["id"])
    activate_version(admin_ctx, second_id, second_v1)

    cur_active = get_active_template_for_event("USER_CREATED")
    assert cur_active is not None and cur_active["code"] == "TMPL_WELCOME_DRAFT"

    # 4. Đổi Rule Binding tường minh sang mẫu #2 + kiểm tra list_rule_bindings & audit log
    rebind_res = bind_event_template(admin_ctx, "USER_CREATED", second_id)
    assert rebind_res.ok
    assert rebind_res.data["bound_template_code"] == "TMPL_WELCOME_V2"
    assert rebind_res.data["resolution_mode"] == "RULE_BINDING"

    rules_after = {r["event_code"]: r for r in list_rule_bindings(admin_ctx).data}
    assert rules_after["USER_CREATED"]["bound_template_id"] == second_id
    assert rules_after["USER_CREATED"]["bound_template_code"] == "TMPL_WELCOME_V2"

    det_second = get_mail_template_detail(admin_ctx, second_id).data
    assert det_second["template"]["bound_events"] == ["USER_CREATED"]
    assert det_second["template"]["is_bound_rule"] is True

    # 5. Gỡ Rule Binding (template_id=None) -> rơi về EVENT_FALLBACK (mẫu ACTIVE mới nhất theo EVENT_CODE)
    unbind_res = bind_event_template(admin_ctx, "USER_CREATED", None)
    assert unbind_res.ok
    rules_unbound = {r["event_code"]: r for r in list_rule_bindings(admin_ctx).data}
    assert rules_unbound["USER_CREATED"]["resolution_mode"] == "EVENT_FALLBACK"
    assert rules_unbound["USER_CREATED"]["bound_template_code"] == "TMPL_WELCOME_V2"

    # 6. Tắt hoạt động mẫu #2 -> chặn gắn lại mẫu đang ngừng hoạt động
    toggle_off = toggle_mail_template_active(admin_ctx, second_id, False)
    assert toggle_off.ok
    assert toggle_off.data["is_active"] == "N"
    reject_inactive = bind_event_template(admin_ctx, "USER_CREATED", second_id)
    assert not reject_inactive.ok
    assert reject_inactive.code == ErrorCode.VALIDATION_ERROR

    # 7. Kiểm tra RECON_AUDIT_LOG ghi đầy đủ BIND_MAIL_RULE, UNBIND_MAIL_RULE, TOGGLE_MAIL_TEMPLATE_ACTIVE
    with isolated_studio_db.connect() as conn:
        actions = {
            str(r[0])
            for r in conn.execute(select(recon_audit_log.c.ACTION)).fetchall()
        }
    assert "BIND_MAIL_RULE" in actions
    assert "UNBIND_MAIL_RULE" in actions
    assert "TOGGLE_MAIL_TEMPLATE_ACTIVE" in actions


def test_unauthorized_and_viewer_write_blocked(admin_ctx, viewer_ctx, isolated_studio_db):
    # 1. Mặc định Viewer không có quyền menu mail_template_studio -> FORBIDDEN
    res = list_mail_templates(viewer_ctx)
    assert not res.ok
    assert res.code == ErrorCode.FORBIDDEN

    # 2. Kể cả khi Admin cấp quyền xem menu mail_template_studio cho VIEWER,
    #    VIEWER vẫn chỉ được xem (list/detail), bị chặn mọi thao tác ghi/kích hoạt/bind!
    created = create_mail_template(
        admin_ctx,
        code="TMPL_RBAC_GUARD",
        name="Mẫu kiểm quyền",
        event_code="GENERAL_EXPORT",
    ).data
    tpl_id = int(created["template"]["id"])
    ver_id = int(created["current_version"]["id"])
    activate_version(admin_ctx, tpl_id, ver_id)

    with isolated_studio_db.begin() as conn:
        from app.db.metadata import recon_role

        viewer_role_id = conn.execute(
            select(recon_role.c.ID).where(recon_role.c.CODE == "VIEWER")
        ).scalar_one()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        conn.execute(
            recon_role_menu.insert().values(
                ROLE_ID=viewer_role_id,
                MENU_CODE="mail_template_studio",
                GRANTED_BY="admin",
                GRANTED_AT=now,
            )
        )
    clear_perm_cache()

    # Xem được danh sách và rule bindings
    assert list_mail_templates(viewer_ctx).ok
    assert list_rule_bindings(viewer_ctx).ok

    # Nhưng bị chặn ghi / kích hoạt / bind / toggle
    assert create_mail_template(viewer_ctx, "TMPL_V_FAIL", "Viewer tạo", "GENERAL_EXPORT").code == ErrorCode.FORBIDDEN
    assert bind_event_template(viewer_ctx, "GENERAL_EXPORT", tpl_id).code == ErrorCode.FORBIDDEN
    assert toggle_mail_template_active(viewer_ctx, tpl_id, False).code == ErrorCode.FORBIDDEN
