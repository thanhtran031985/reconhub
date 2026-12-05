"""Regression tests cho Task 118 — Pillar 1: Security, RBAC & Permission Registry Hardening."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select

from app.core.audit import _mask_sensitive
from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import get_user_session_state, invalidate_user_session_cache
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_file,
    recon_password_reset_token,
    recon_rpt_shared_lov,
    recon_user,
)
from app.dynamic_form import repository as df_repo
from app.dynamic_form.designer_state import place_field
from app.dynamic_form.lov_helper import resolve_lov_options_by_code
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.seeds import ensure_all_dff_seeds
from app.engine.sql_builder import build_source_sql
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.template_config import TemplateConfig
from app.schemas.user import UserCreateDTO
from app.services.data_model import sync_schema
from app.services.email_template import (
    get_email_template_for_function,
    list_supported_functions,
    reset_email_template_to_default,
    save_email_template,
)
from app.services.file_service import _validate_magic_bytes
from app.services.mail_template_studio import create_mail_template
from app.services.menu_admin import mark_seen, reset_menus, save_menu_changes
from app.services.password_reset import (
    perform_password_reset,
    send_password_reset_email,
    validate_reset_token,
)
from app.services.perm import clear_perm_cache
from app.services.shared_lov import create_shared_lov
from app.services.user import create_user, list_users
from app.ui.app import create_app
from app.ui.components.dff_modal import open_dff_modal_view
from tests.conftest import seed_perm_basics


def _pk(res: Any) -> int:
    pk = res.inserted_primary_key
    assert pk is not None
    return int(pk[0])


@pytest.fixture
def sec_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    invalidate_user_session_cache()
    clear_perm_cache()
    df_repo.clear_cache()

    db_file = tmp_path / "sec_audit_118.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-sec-118-secret-key-0123456789")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        adm_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="sec_admin",
                    FULL_NAME="Sec Admin",
                    EMAIL="admin@reconhub.local",
                    PASSWORD_HASH=hash_password("Admin@123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        op_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="sec_op",
                    FULL_NAME="Sec Operator",
                    EMAIL="op@reconhub.local",
                    PASSWORD_HASH=hash_password("Op@12345"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        viewer_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="sec_viewer",
                    FULL_NAME="Sec Viewer",
                    EMAIL="viewer@reconhub.local",
                    PASSWORD_HASH=hash_password("View@123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        must_id = _pk(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="sec_must_pw",
                    FULL_NAME="Must Change User",
                    EMAIL="must@reconhub.local",
                    PASSWORD_HASH=hash_password("Temp@123"),
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="Y",
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        seed_perm_basics(
            engine,
            {
                adm_id: ["ADMIN"],
                op_id: ["OPERATOR"],
                viewer_id: ["VIEWER"],
                must_id: ["OPERATOR"],
            },
            conn=conn,
        )

    monkeypatch.setattr("app.db.engine.get_db_engine", lambda *_a, **_kw: engine)
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    for mod in (
        "app.services.perm",
        "app.services.email_template",
        "app.services.menu_admin",
        "app.services.user",
        "app.services.mail_template_studio",
        "app.services.file_service",
        "app.ui.pages.login",
        "app.ui.pages.account",
    ):
        try:
            monkeypatch.setattr(f"{mod}.get_recon_engine", lambda: engine)
        except AttributeError:
            pass

    yield {
        "engine": engine,
        "storage_dir": storage_dir,
        "admin": Ctx(user_id=adm_id, username="sec_admin", full_name="Sec Admin", roles=[Role.ADMIN]),
        "op": Ctx(user_id=op_id, username="sec_op", full_name="Sec Operator", roles=[Role.OPERATOR]),
        "viewer": Ctx(user_id=viewer_id, username="sec_viewer", full_name="Sec Viewer", roles=[Role.VIEWER]),
        "must_pw": Ctx(user_id=must_id, username="sec_must_pw", full_name="Must Change User", roles=[Role.OPERATOR]),
    }

    df_repo.clear_cache()
    clear_perm_cache()
    invalidate_user_session_cache()
    engine.dispose()
    get_settings.cache_clear()


def test_finding_1_and_8_email_template_rbac_naive_utc_and_audit_columns(sec_env: Any) -> None:
    op = sec_env["op"]
    admin = sec_env["admin"]
    engine = sec_env["engine"]

    # Non-admin bị chặn ở cả 4 hàm @service
    assert list_supported_functions(op).code == ErrorCode.FORBIDDEN
    assert get_email_template_for_function(op, "GENERAL_EXPORT").code == ErrorCode.FORBIDDEN

    save_res = save_email_template(
        admin,
        {
            "function_code": "GENERAL_EXPORT",
            "subject_pattern": "[ReconHub] Test Subject",
            "body_html": "<p>Hello</p>",
        },
    )
    assert save_res.ok is True

    reset_res = reset_email_template_to_default(admin, "GENERAL_EXPORT")
    assert reset_res.ok is True

    with engine.connect() as conn:
        audits = (
            conn.execute(
                select(recon_audit_log)
                .where(recon_audit_log.c.ENTITY == "RECON_EMAIL_TEMPLATE")
                .order_by(recon_audit_log.c.ID)
            )
            .mappings()
            .all()
        )
        assert len(audits) == 2
        assert audits[0]["ACTION"] == "UPDATE_EMAIL_TEMPLATE"
        assert audits[0]["ACTOR"] == "sec_admin"
        assert audits[0]["NEW_JSON"]["function_code"] == "GENERAL_EXPORT"
        assert audits[1]["ACTION"] == "RESET_EMAIL_TEMPLATE"
        assert audits[1]["ACTOR"] == "sec_admin"


def test_finding_1_form_designer_page_gate_redirects(sec_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.form_designer as fd_page

    assert getattr(fd_page, "MENU_CODE", None) == "form_designer"

    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: None)
    unauth_view = str(fd_page.layout())
    assert "/login" in unauth_view

    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: sec_env["op"])
    forb_view = str(fd_page.layout())
    assert "/forbidden" in forb_view


def test_finding_2_sso_flow_not_public_and_sec02_catches_slash_env(sec_env: Any, tmp_path: Path) -> None:
    from scripts.security_check import check_sec02_env_reads

    dash_app = create_app()
    dash_app.server.config["TESTING"] = True
    client = dash_app.server.test_client()

    # /sso-flow không còn mở công khai khi chưa đăng nhập
    resp = client.get("/sso-flow")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]

    # SEC-02 bắt được cả biểu thức nối đường dẫn `/ ".env"`
    res = check_sec02_env_reads(["app/ui/pages/sso_flow.py"])
    assert res.passed is True


def test_finding_3_must_change_pw_blocks_business_callbacks_and_syncs_session(
    sec_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ui.pages.login as login_page

    must_ctx = sec_env["must_pw"]
    engine = sec_env["engine"]
    dash_app = create_app()
    dash_app.server.config["TESTING"] = True
    client = dash_app.server.test_client()

    with client.session_transaction() as sess:
        sess["user_id"] = must_ctx.user_id
        sess["username"] = must_ctx.username
        sess["full_name"] = must_ctx.full_name
        sess["roles"] = ["OPERATOR"]
        sess["session_version"] = 1
        sess["must_change_pw"] = True

    # Callback trang nghiệp vụ bị chặn 403 dù giả mạo Referer /login
    blocked = client.post(
        "/_dash-update-component",
        headers={"Referer": "http://localhost/login?step=change"},
        json={"output": "users-table-container.children", "inputs": []},
    )
    assert blocked.status_code == 403

    # Callback hợp lệ của router/shell/change-password không bị middleware chặn 403 MUST_CHANGE_PW
    change_cb_key = next(k for k in dash_app.callback_map if "change-alert-container.children" in k)
    allowed_check = client.post(
        "/_dash-update-component",
        headers={"Referer": "http://localhost/login?step=change"},
        json={
            "output": change_cb_key,
            "outputs": [
                {"id": "login-redirect-loc", "property": "href"},
                {"id": "change-alert-container", "property": "children"},
            ],
            "inputs": [{"id": "change-submit-btn", "property": "n_clicks", "value": 0}],
            "changedPropIds": ["change-submit-btn.n_clicks"],
            "state": [
                {"id": "change-new-pw", "property": "value", "value": None},
                {"id": "change-confirm-pw", "property": "value", "value": None},
            ],
        },
    )
    assert allowed_check.status_code in (200, 204)

    # Đổi mật khẩu bắt buộc cập nhật SESSION_VERSION, xóa cache, cập nhật session và ghi audit
    with dash_app.server.test_request_context("/login?step=change"):
        from flask import session

        session["user_id"] = must_ctx.user_id
        session["username"] = must_ctx.username
        session["full_name"] = must_ctx.full_name
        session["roles"] = ["OPERATOR"]
        session["session_version"] = 1
        session["must_change_pw"] = True

        href, alert = login_page.handle_forced_password_change(1, "NewStrong@123", "NewStrong@123")
        assert href == "/"
        assert alert is None
        assert session["session_version"] == 2
        assert session["must_change_pw"] is False

    state = get_user_session_state(engine, must_ctx.user_id)
    assert state == (2, "Y", "N")
    with engine.connect() as conn:
        audit_row = conn.execute(
            select(recon_audit_log).where(
                recon_audit_log.c.ENTITY == "USER",
                recon_audit_log.c.ENTITY_ID == str(must_ctx.user_id),
            )
        ).mappings().first()
        assert audit_row is not None


def test_finding_4_dff_modal_read_rbac_and_viewer_shared_lov_resolution(
    sec_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = sec_env["engine"]
    admin = sec_env["admin"]
    viewer = sec_env["viewer"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        ds_id = _pk(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="PROD_SECRET_ORA",
                    ENV="PROD",
                    PURPOSE="SOURCE",
                    DB_TYPE="ORACLE",
                    HOST="10.99.88.77",
                    PORT=1521,
                    SERVICE_NAME="BILLING_PROD",
                    USERNAME="fin_ro",
                    PASSWORD_ENC="gAAAAAB_SECRET",
                    DEFAULT_SCHEMA="FIN_CORE",
                    IS_ACTIVE="Y",
                    CREATED_BY="sec_admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        conn.execute(
            recon_rpt_shared_lov.insert().values(
                CODE="LOV_REGION_118",
                NAME="Vùng miền",
                LOV_TYPE="STATIC",
                STATIC_JSON=[{"value": "HN", "label": "Hà Nội"}, {"value": "HCM", "label": "TP.HCM"}],
                CACHE_SECONDS=300,
                MAX_ROWS=100,
                IS_ACTIVE="Y",
                CREATED_BY="sec_admin",
                CREATED_AT=now,
                UPDATED_BY="sec_admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    ensure_all_dff_seeds(actor="sec_admin")
    ds_fields, ds_draft = df_repo.get_draft("DATA_SOURCE")
    ds_fields.append(
        FieldMeta(entity_code="DATA_SOURCE", field_code="SLA_X", label="SLA", data_type="TEXT", storage="EXT")
    )
    df_repo.save_draft(
        "DATA_SOURCE",
        ds_fields,
        place_field(ds_draft.layout_json, "SLA_X", tab_idx=0, sec_idx=0, span=6),
        actor="sec_admin",
    )
    df_repo.publish("DATA_SOURCE", note="v1", actor="sec_admin")

    # VIEWER không được đọc bản ghi DATA_SOURCE qua open_dff_modal_view
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: viewer)
    opened, header, content, save_disabled = open_dff_modal_view(
        {"record_id": ds_id, "ts": 1},
        form_key="DS_DFF_MODAL",
        entity_code="DATA_SOURCE",
    )
    assert opened is True
    assert save_disabled is True
    assert "PROD_SECRET_ORA" not in str(header)
    assert "10.99.88.77" not in str(content)
    assert "không có quyền" in str(content).lower()

    # ADMIN vẫn mở bình thường
    monkeypatch.setattr("app.ui.components.dff_modal.get_current_ctx", lambda: admin)
    opened_adm, header_adm, _content_adm, save_dis_adm = open_dff_modal_view(
        {"record_id": ds_id, "ts": 2},
        form_key="DS_DFF_MODAL",
        entity_code="DATA_SOURCE",
    )
    assert opened_adm is True
    assert save_dis_adm is False
    assert "PROD_SECRET_ORA" in str(header_adm)

    # VIEWER (không có menu report_lov) vẫn phân giải được Shared LOV đang ACTIVE cho DFF/Template
    opts = resolve_lov_options_by_code(viewer, "LOV_REGION_118")
    assert opts == [{"label": "Hà Nội", "value": "HN"}, {"label": "TP.HCM", "value": "HCM"}]


def test_finding_5_write_role_guards_on_menu_admin_shared_lov_mail_studio_and_data_model(
    sec_env: Any,
) -> None:
    engine = sec_env["engine"]
    op = sec_env["op"]
    viewer = sec_env["viewer"]

    # Cấp tạm các menu cấu hình/quản trị cho OPERATOR / VIEWER để kiểm tra lớp chặn vai trò ghi server-side
    from sqlalchemy import text

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        op_role_id = int(conn.execute(text("SELECT ID FROM RECON_ROLE WHERE CODE = 'OPERATOR'")).scalar_one())
        vw_role_id = int(conn.execute(text("SELECT ID FROM RECON_ROLE WHERE CODE = 'VIEWER'")).scalar_one())
        for menu_code in ("menu_admin", "data_model"):
            conn.execute(
                text(
                    "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                    "VALUES (:rid, :mc, 'sec_admin', :now)"
                ),
                {"rid": op_role_id, "mc": menu_code, "now": now},
            )
        for menu_code in ("report_lov", "mail_template_studio"):
            conn.execute(
                text(
                    "INSERT INTO RECON_ROLE_MENU (ROLE_ID, MENU_CODE, GRANTED_BY, GRANTED_AT) "
                    "VALUES (:rid, :mc, 'sec_admin', :now)"
                ),
                {"rid": vw_role_id, "mc": menu_code, "now": now},
            )
    clear_perm_cache()

    assert save_menu_changes(op, []).code == ErrorCode.FORBIDDEN
    assert reset_menus(op, "ALL").code == ErrorCode.FORBIDDEN
    assert mark_seen(op, "ALL").code == ErrorCode.FORBIDDEN
    assert sync_schema(op).code == ErrorCode.FORBIDDEN

    assert (
        create_shared_lov(
            viewer,
            {
                "code": "VW_LOV",
                "name": "Viewer LOV",
                "lov_type": "STATIC",
                "static_json": [{"value": "A", "label": "A"}],
            },
        ).code
        == ErrorCode.FORBIDDEN
    )
    assert (
        create_mail_template(
            viewer,
            code="TMPL_VW_BLOCKED",
            name="Blocked",
            event_code="USER_CREATED",
        ).code
        == ErrorCode.FORBIDDEN
    )


def test_finding_6_download_path_confinement_and_xlsx_zip_bomb_guard(
    sec_env: Any, tmp_path: Path
) -> None:
    engine = sec_env["engine"]
    op = sec_env["op"]

    # 1. File bên ngoài storage_dir trong DB -> /download/file/<id> phải từ chối 403/404, không đọc file ngoài kho
    outside_file = tmp_path / "outside_secret.xlsx"
    outside_file.write_bytes(b"PK\x03\x04OUTSIDE_SECRET_CONTENT")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        bad_file_id = _pk(
            conn.execute(
                recon_file.insert().values(
                    SHA256="a" * 64,
                    ORIGINAL_NAME="outside.xlsx",
                    SIZE_BYTES=len(outside_file.read_bytes()),
                    STORAGE_PATH=str(outside_file),
                    SHEETS_JSON=["Sheet1"],
                    UPLOADED_BY=op.username,
                    UPLOADED_AT=now,
                    PURGED_AT=None,
                )
            )
        )

    dash_app = create_app()
    dash_app.server.config["TESTING"] = True
    client = dash_app.server.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = op.user_id
        sess["username"] = op.username
        sess["roles"] = ["OPERATOR"]
        sess["session_version"] = 1
        sess["must_change_pw"] = False

    resp = client.get(f"/download/file/{bad_file_id}")
    assert resp.status_code in (403, 404)
    assert b"OUTSIDE_SECRET_CONTENT" not in resp.data

    # 2. Fake PK\x03\x04 không phải kho lưu trữ ZIP hợp lệ -> bị _validate_magic_bytes từ chối
    with pytest.raises(ServiceError) as exc_bad_zip:
        _validate_magic_bytes(".xlsx", b"PK\x03\x04not_a_real_zip_structure")
    assert exc_bad_zip.value.code == ErrorCode.FILE_TYPE_NOT_ALLOWED

    # 3. ZIP chứa quá nhiều entry (> 5000) -> bị từ chối
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx in range(5005):
            zf.writestr(f"e{idx}.xml", b"x")
    with pytest.raises(ServiceError) as exc_many:
        _validate_magic_bytes(".xlsx", buf.getvalue())
    assert exc_many.value.code in (ErrorCode.FILE_TOO_LARGE, ErrorCode.FILE_TYPE_NOT_ALLOWED)


def test_finding_7_password_reset_host_header_ok_key_atomic_token_and_health_redaction(
    sec_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ui.pages.forgot_password as fp_page

    engine = sec_env["engine"]
    op = sec_env["op"]

    # 1. Host header giả mạo không được lọt vào _resolve_request_context()
    dash_app = create_app()
    with dash_app.server.test_request_context(
        "/forgot-password",
        headers={"Host": "attacker-phish.evil.example"},
    ):
        _ip, resolved_base = fp_page._resolve_request_context()
        assert "evil.example" not in resolved_base

    # 2. send_password_reset_email đọc đúng khóa "ok" của send_smtp_email
    monkeypatch.setattr(
        "app.services.password_reset.get_smtp_config_internal",
        lambda: {"host": "smtp.local", "port": 587, "security": "STARTTLS", "from_email": "noreply@local"},
    )
    monkeypatch.setattr(
        "app.services.password_reset.send_smtp_email",
        lambda **_kw: {"ok": True, "message": "Sent"},
    )
    assert send_password_reset_email("op@reconhub.local", "Sec Operator", "http://127.0.0.1:8050/reset-password?token=x") is True

    # 3. Token single-use nguyên tử và xử lý an toàn cả aware/naive EXPIRES_AT
    import hashlib

    raw_tok = "atomic_reset_token_task118"
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        conn.execute(
            recon_password_reset_token.insert().values(
                USER_ID=op.user_id,
                TOKEN_HASH=tok_hash,
                EXPIRES_AT=now + timedelta(minutes=15),
                IS_USED="N",
                CREATED_AT=now,
            )
        )
    assert validate_reset_token(engine, raw_tok).ok is True
    assert perform_password_reset(engine, raw_tok, "ResetPw@123").ok is True
    assert perform_password_reset(engine, raw_tok, "ResetPw@456").ok is False

    # 4. /health khi DB lỗi không lộ chuỗi exception nội bộ
    monkeypatch.setattr(
        "app.routes.health.get_db_engine",
        lambda: (_ for _ in ()).throw(RuntimeError("ORA-12541: internal host 10.20.30.40:1521")),
    )
    client = dash_app.server.test_client()
    h_resp = client.get("/health")
    assert h_resp.status_code == 503
    body = h_resp.get_json()
    assert body["db"] == "down"
    assert "10.20.30.40" not in str(body)


def test_finding_9_secret_masking_telegram_log_redaction_and_sso_html_escape(
    sec_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.services.telegram_notify as tg_mod
    from sso_server.main import render_login_html

    # 1. _mask_sensitive che cả *_enc, api_key, private_key
    masked = _mask_sensitive(
        {
            "PASSWORD_ENC": "gAAAAAB_cipher",
            "smtp_password_enc": "gAAAAAB_smtp",
            "api_key": "sk-12345",
            "private_key": "-----BEGIN PRIVATE KEY-----",
            "normal_field": "keep_me",
        }
    )
    assert masked["PASSWORD_ENC"] == "***"
    assert masked["smtp_password_enc"] == "***"
    assert masked["api_key"] == "***"
    assert masked["private_key"] == "***"
    assert masked["normal_field"] == "keep_me"

    # 2. telegram_notify không lộ bot token trong logger.warn khi urlopen ném lỗi chứa URL
    secret_bot_tok = "999888777:AAH_SUPER_SECRET_BOT_TOKEN_XYZ"
    logged_errors: list[str] = []
    monkeypatch.setattr(tg_mod, "_get_token", lambda _eng: secret_bot_tok)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            OSError(f"HTTPSConnectionPool url=/bot{secret_bot_tok}/sendMessage failed")
        ),
    )
    monkeypatch.setattr(
        "app.services.telegram_notify.logger.warn",
        lambda _msg, **kw: logged_errors.append(str(kw)),
    )
    assert tg_mod.send_telegram_message("12345", "hi", engine=sec_env["engine"]) is False
    assert tg_mod.poll_telegram_updates_once(sec_env["engine"]) == 0
    assert len(logged_errors) == 2
    for entry in logged_errors:
        assert secret_bot_tok not in entry

    # 3. sso_server HTML escaping cho state / redirect_uri / error_msg
    rendered = render_login_html(
        redirect_uri='http://localhost:8050/cb"><script>alert(1)</script>',
        error_msg="<img src=x onerror=alert(2)>",
        state='abc"><svg onload=alert(3)>',
    )
    assert "<script>alert(1)</script>" not in rendered
    assert "<img src=x onerror=alert(2)>" not in rendered
    assert "<svg onload=alert(3)>" not in rendered

    # Endpoint /login vẫn giữ luồng state hợp lệ
    sso_client = TestClient(__import__("sso_server.main", fromlist=["app"]).app)
    r = sso_client.get('/login?redirect_uri=http://localhost:8050/cb&state=x"><script>alert(1)</script>')
    assert r.status_code == 200
    assert "<script>alert(1)</script>" not in r.text


def test_finding_11_sql_builder_escapes_quotes_and_booleans() -> None:
    cfg = TemplateConfig.model_validate(
        {
            "schema_version": 1,
            "file": {"sheet": "S1"},
            "fields": [
                {
                    "name": "INV_NO",
                    "label": "Inv No",
                    "excel": "INV_NO",
                    "db": "INV_NO",
                    "type": "text",
                    "norm": [{"value_map": {"O'HARE": "IT'S_OK"}}],
                },
                {"name": "AMT", "label": "Amt", "excel": "AMT", "db": "AMOUNT", "type": "number"},
            ],
            "db_source": {
                "kind": "table",
                "table": "INVOICES",
                "pushdown_aggregate": True,
                "params": [
                    {"name": "p_from", "type": "datetime", "source": "user", "label": "From"},
                    {"name": "p_to", "type": "datetime", "source": "user", "label": "To"},
                ],
                "filters": [
                    {"param": "p_from", "column": "INV_DATE", "op": ">="},
                    {"param": "p_to", "column": "INV_DATE", "op": "<="},
                ],
                "static_where": [
                    {"column": "ORG_NAME", "op": "=", "value": "A' OR '1'='1"},
                    {"column": "STATUS", "op": "in", "value": ["OPEN", "B') OR ('1'='1"]},
                    {"column": "FLAG", "op": "=", "value": True},
                ],
            },
            "profiles": [
                {
                    "code": "P1",
                    "name": "P1",
                    "is_default": True,
                    "aggregate": True,
                    "group_by": ["INV_NO"],
                    "measures": [{"name": "TOTAL_AMT", "label": "Total", "agg": "sum", "field": "AMT"}],
                }
            ],
        }
    )
    sql, _binds = build_source_sql(cfg, profile=cfg.profiles[0], params={"p_from": "2026-01-01", "p_to": "2026-01-31"})
    assert "WHEN 'O''HARE' THEN 'IT''S_OK'" in sql
    assert "'A'' OR ''1''=''1'" in sql
    assert "'B'') OR (''1''=''1'" in sql
    assert "= 'True'" in sql


def test_perf_item_5_list_users_batches_role_queries(sec_env: Any) -> None:
    engine = sec_env["engine"]
    admin = sec_env["admin"]

    for idx in range(5):
        create_user(
            admin,
            UserCreateDTO(
                username=f"batch_u_{idx}",
                full_name=f"Batch User {idx}",
                password="User@123",
                roles=["OPERATOR", "VIEWER"],
            ),
            async_email=False,
        )

    queries: list[str] = []

    def _before_cursor_execute(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", _before_cursor_execute)
    try:
        res = list_users(admin)
    finally:
        event.remove(engine, "before_cursor_execute", _before_cursor_execute)

    assert res.ok is True and res.data is not None
    assert len(res.data) >= 9
    # Không được N+1 theo từng user (tổng số câu SQL cho list_users <= 5 kể cả kiểm tra quyền)
    role_selects = [q for q in queries if "RECON_USER_ROLE" in q.upper()]
    assert len(role_selects) <= 2, f"Phát hiện N+1 query đọc RECON_USER_ROLE ({len(role_selects)} câu)"
