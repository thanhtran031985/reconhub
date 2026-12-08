"""Unit tests for Unified Mail Dispatcher (compile_event_mail & dispatch_event_mail)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel
from sqlalchemy import create_engine

from app.core.context import Ctx
from app.db.metadata import metadata
from app.engine.mailer import AttachmentSpec
from app.services.mail_dispatcher import (
    CompiledMail,
    compile_event_mail,
    dispatch_event_mail,
    normalize_mail_context,
)
from app.services.mail_template_studio import (
    activate_version,
    bind_event_template,
    create_mail_template,
    save_draft_version,
    toggle_mail_template_active,
)
from app.services.password_reset import send_password_reset_email
from tests.conftest import seed_perm_basics


class _NestedUserPayload(BaseModel):
    username: str
    full_name: str


class _SampleEventModel(BaseModel):
    user: _NestedUserPayload
    links: dict[str, str]
    reset_ttl_minutes: int = 20


@pytest.fixture(autouse=True)
def isolated_dispatcher_db(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Cách ly SQLite DB trên tmp_path cho toàn bộ test dispatcher."""
    db_file = tmp_path / "mail_dispatcher_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine, assignments={1: ["ADMIN"]})

    monkeypatch.setattr("app.services.mail_template_studio.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.smtp_settings.get_recon_engine", lambda: engine)
    yield engine
    engine.dispose()


@pytest.fixture
def admin_ctx() -> Ctx:
    return Ctx(user_id=1, username="admin", full_name="Admin System", roles=["ADMIN"])


def _activate_custom_template(
    ctx: Ctx,
    *,
    code: str,
    event_code: str,
    subject: str,
    marker_text: str,
) -> int:
    created = create_mail_template(
        ctx,
        code=code,
        name=f"Mẫu {code}",
        event_code=event_code,
    ).data
    assert created is not None
    tpl_id = int(created["template"]["id"])
    ver_id = int(created["current_version"]["id"])
    design = dict(created["current_version"]["design_json"])
    design["blocks"] = [
        {
            "id": 1,
            "type": "text",
            "text": marker_text,
            "color": "#26354a",
            "bg": "#ffffff",
            "size": 14,
            "pad": 16,
            "align": "left",
            "condition": "always",
        }
    ]
    saved = save_draft_version(
        ctx,
        template_id=tpl_id,
        version_id=ver_id,
        subject=subject,
        preheader="Tóm tắt thông báo",
        design_json=design,
    )
    assert saved.ok, saved.message
    act = activate_version(ctx, tpl_id, ver_id)
    assert act.ok, act.message
    return tpl_id


def test_normalize_mail_context_supports_pydantic_and_mapping_and_normalizes_links() -> None:
    model_payload = _SampleEventModel(
        user=_NestedUserPayload(username="nguyenvana", full_name="Nguyễn Văn A"),
        links={"login": "/login", "external": "https://reconhub.vn/docs"},
    )
    ctx_from_model = normalize_mail_context("USER_CREATED", model_payload)
    assert ctx_from_model["user.username"] == "nguyenvana"
    assert ctx_from_model["username"] == "nguyenvana"
    assert ctx_from_model["user.full_name"] == "Nguyễn Văn A"
    assert ctx_from_model["full_name"] == "Nguyễn Văn A"
    assert ctx_from_model["links.login"].startswith("http")
    assert ctx_from_model["links.login"].endswith("/login")
    assert ctx_from_model["links.external"] == "https://reconhub.vn/docs"

    ctx_from_dict = normalize_mail_context(
        "PASSWORD_RESET",
        {
            "user.full_name": "Trần Thị B",
            "links.reset": "/reset-password?token=abc",
            "reset_ttl_minutes": 20,
        },
    )
    assert ctx_from_dict["user.full_name"] == "Trần Thị B"
    assert ctx_from_dict["full_name"] == "Trần Thị B"
    assert ctx_from_dict["links.reset"].startswith("http")
    assert ctx_from_dict["links.reset"].endswith("/reset-password?token=abc")


def test_dispatch_priority_rule_binding_then_event_active_then_fallback_event_then_default(
    admin_ctx: Ctx,
) -> None:
    smtp_cfg = {
        "host": "smtp.test.local",
        "port": 587,
        "security": "STARTTLS",
        "username": "mailer",
        "password": "secret",
        "from_name": "ReconHub Mailer",
        "from_email": "noreply@reconhub.local",
    }
    payload = {
        "actor.name": "Quản trị viên",
        "module_name": "Danh sách người dùng",
        "items_count": 15,
        "files_list": ["users.xlsx"],
        "filters_info": "Tất cả",
        "notes": "Kiểm tra định kỳ",
        "links.page": "/users",
        "links.download": "/users",
    }

    # 1. Chưa có mẫu nào trong DB -> dùng mẫu mặc định V2 (SYSTEM_DEFAULT, is_fallback=True)
    sent_calls: list[dict[str, Any]] = []

    def fake_send(**kwargs: Any) -> dict[str, Any]:
        sent_calls.append(kwargs)
        return {"ok": True, "message": "Sent OK"}

    res_default = dispatch_event_mail(
        "USER_LIST_EXPORT",
        recipients=["audit@reconhub.local"],
        payload=payload,
        fallback_event_code="GENERAL_EXPORT",
        smtp_cfg=smtp_cfg,
        send_fn=fake_send,
    )
    assert res_default["ok"] is True
    assert res_default["is_fallback"] is True
    assert res_default["template_code"] == "TMPL_USER_LIST_EXPORT_FALLBACK"
    assert "<table" in sent_calls[-1]["body_html"].lower()
    assert "<table" not in sent_calls[-1]["body_text"].lower()
    assert "<tr" not in sent_calls[-1]["body_text"].lower()

    # 2. Kích hoạt mẫu GENERAL_EXPORT trong DB -> USER_LIST_EXPORT chưa có mẫu riêng sẽ dùng fallback_event_code
    _activate_custom_template(
        admin_ctx,
        code="TMPL_GEN_DB",
        event_code="GENERAL_EXPORT",
        subject="[GenDB] {{module_name}} ({{items_count}})",
        marker_text="Nội dung từ mẫu GENERAL_EXPORT trong DB cho {{actor.name}}",
    )
    compiled_fb_ev = compile_event_mail(
        "USER_LIST_EXPORT",
        payload,
        fallback_event_code="GENERAL_EXPORT",
    )
    assert isinstance(compiled_fb_ev, CompiledMail)
    assert compiled_fb_ev.is_fallback is False
    assert compiled_fb_ev.template_code == "TMPL_GEN_DB"
    assert compiled_fb_ev.subject == "[GenDB] Danh sách người dùng (15)"

    # 3. Kích hoạt 2 mẫu cho USER_LIST_EXPORT và gắn Rule Binding tường minh sang mẫu #1
    tpl_u1 = _activate_custom_template(
        admin_ctx,
        code="TMPL_USER_EXP_A",
        event_code="USER_LIST_EXPORT",
        subject="[Mẫu A] {{items_count}} tài khoản",
        marker_text="Mẫu A ưu tiên qua Rule Binding ({{items_count}})",
    )
    tpl_u2 = _activate_custom_template(
        admin_ctx,
        code="TMPL_USER_EXP_B",
        event_code="USER_LIST_EXPORT",
        subject="[Mẫu B] {{items_count}} tài khoản",
        marker_text="Mẫu B mới cập nhật hơn ({{items_count}})",
    )
    bind_res = bind_event_template(admin_ctx, "USER_LIST_EXPORT", tpl_u1)
    assert bind_res.ok

    # Dù Mẫu B mới cập nhật hơn, Rule Binding đang trỏ Mẫu A nên phải chọn Mẫu A
    res_bound = dispatch_event_mail(
        "USER_LIST_EXPORT",
        recipients=["lead@reconhub.local"],
        payload=payload,
        fallback_event_code="GENERAL_EXPORT",
        smtp_cfg=smtp_cfg,
        send_fn=fake_send,
    )
    assert res_bound["ok"] is True
    assert res_bound["is_fallback"] is False
    assert res_bound["template_code"] == "TMPL_USER_EXP_A"
    assert res_bound["subject"] == "[Mẫu A] 15 tài khoản"
    assert "Mẫu A ưu tiên qua Rule Binding" in sent_calls[-1]["body_html"]
    assert "Mẫu A ưu tiên qua Rule Binding" in sent_calls[-1]["body_text"]
    assert "<table" not in sent_calls[-1]["body_text"].lower()

    # 4. Tắt hoạt động Mẫu A (IS_ACTIVE='N') -> tự động rơi về Mẫu B (ACTIVE theo EVENT_CODE)
    toggle_res = toggle_mail_template_active(admin_ctx, tpl_u1, False)
    assert toggle_res.ok
    compiled_after_disable = compile_event_mail(
        "USER_LIST_EXPORT",
        payload,
        fallback_event_code="GENERAL_EXPORT",
    )
    assert compiled_after_disable.template_code == "TMPL_USER_EXP_B"
    assert tpl_u2 > 0


def test_dispatch_event_mail_unconfigured_smtp_and_custom_subject_and_attachments() -> None:
    res_no_smtp = dispatch_event_mail(
        "GENERAL_EXPORT",
        recipients=["user@reconhub.local"],
        payload={"actor.name": "Tester", "module_name": "Báo cáo", "items_count": 3},
        smtp_cfg={"host": ""},
    )
    assert res_no_smtp["ok"] is False
    assert res_no_smtp["code"] == "SMTP_NOT_CONFIGURED"

    mock_send = MagicMock(return_value={"ok": True, "message": "Đã gửi"})
    att = AttachmentSpec(filename="report.xlsx", content=b"xlsx-data")
    res_ok = dispatch_event_mail(
        "GENERAL_EXPORT",
        recipients=["user@reconhub.local"],
        payload={
            "actor.name": "Tester",
            "module_name": "Báo cáo",
            "items_count": 3,
            "files_list": ["report.xlsx"],
            "notes": "Đính kèm",
            "links.download": "/reports",
        },
        custom_subject="Tiêu đề nhập tay",
        subject_prefix="[URGENT] ",
        attachments=[att],
        smtp_cfg={"host": "smtp.local", "port": 2525, "from_name": "ReconHub", "from_email": "no-reply@local"},
        send_fn=mock_send,
    )
    assert res_ok["ok"] is True
    assert res_ok["subject"] == "[URGENT] Tiêu đề nhập tay"
    mock_send.assert_called_once()
    call_kw = mock_send.call_args.kwargs
    assert call_kw["subject"] == "[URGENT] Tiêu đề nhập tay"
    assert call_kw["attachments"] == [att]
    assert call_kw["body_text"]
    assert "<table" not in call_kw["body_text"].lower()


def test_password_reset_caller_uses_unified_dispatcher(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    monkeypatch.setattr(
        "app.services.password_reset.get_smtp_config_internal",
        lambda: {"host": "smtp.sec.local", "port": 587, "security": "STARTTLS", "from_email": "sec@local"},
    )

    def fake_smtp(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"ok": True, "message": "Sent"}

    monkeypatch.setattr("app.services.password_reset.send_smtp_email", fake_smtp)

    ok = send_password_reset_email(
        to_email="user@reconhub.local",
        full_name="Nguyễn Bảo Mật",
        reset_url="https://reconhub.local/reset-password?token=xyz987",
    )
    assert ok is True
    assert captured["to_addrs"] == ["user@reconhub.local"]
    assert "ReconHub" in captured["subject"]
    assert "Nguyễn Bảo Mật" in captured["body_html"]
    assert "https://reconhub.local/reset-password?token=xyz987" in captured["body_html"]
    assert "20" in captured["body_text"]
    assert "<table" not in captured["body_text"].lower()
