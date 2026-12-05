from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from dash.exceptions import PreventUpdate
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.db.metadata import metadata, recon_app_setting, recon_audit_log, recon_user
from app.services.perm import clear_perm_cache
from app.ui.pages.sso_flow import _render_provider_modal, handle_toggle_sso, layout
from tests.conftest import seed_perm_basics


def test_sso_flow_page_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mock current context as admin
    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=["ADMIN"])
    monkeypatch.setattr("app.ui.pages.sso_flow.get_current_ctx", lambda: admin_ctx)

    container = layout()
    assert container is not None


def test_sso_flow_provider_modal_uses_non_colliding_heading_id() -> None:
    modal = _render_provider_modal()
    modal_str = str(modal)
    assert "sso-provider-modal-heading" in modal_str
    assert "sso-provider-modal-title" not in modal_str


def test_sso_flow_toggle_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "sso_toggle.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()
    clear_perm_cache()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        adm_res = conn.execute(
            recon_user.insert().values(
                USERNAME="adm_sso",
                FULL_NAME="Admin SSO",
                PASSWORD_HASH=hash_password("pass123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert adm_res.inserted_primary_key is not None
        adm_id = int(adm_res.inserted_primary_key[0])
        op_res = conn.execute(
            recon_user.insert().values(
                USERNAME="op_sso",
                FULL_NAME="Operator SSO",
                PASSWORD_HASH=hash_password("pass123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert op_res.inserted_primary_key is not None
        op_id = int(op_res.inserted_primary_key[0])
        seed_perm_basics(engine, {adm_id: ["ADMIN"], op_id: ["OPERATOR"]}, conn=conn)

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)

    # Chưa đăng nhập hoặc không phải ADMIN -> chặn PreventUpdate
    monkeypatch.setattr("app.ui.pages.sso_flow.get_current_ctx", lambda: None)
    with pytest.raises(PreventUpdate):
        handle_toggle_sso(True)

    op_ctx = Ctx(user_id=op_id, username="op_sso", full_name="Operator SSO", roles=["OPERATOR"])
    monkeypatch.setattr("app.ui.pages.sso_flow.get_current_ctx", lambda: op_ctx)
    with pytest.raises(PreventUpdate):
        handle_toggle_sso(True)

    # ADMIN bật/tắt thành công, lưu RECON_APP_SETTING + RECON_AUDIT_LOG (không ghi .env)
    admin_ctx = Ctx(user_id=adm_id, username="adm_sso", full_name="Admin SSO", roles=["ADMIN"])
    monkeypatch.setattr("app.ui.pages.sso_flow.get_current_ctx", lambda: admin_ctx)

    badge_on, notif_on = handle_toggle_sso(True)
    assert badge_on is not None
    assert notif_on is not None

    badge_off, notif_off = handle_toggle_sso(False)
    assert badge_off is not None
    assert notif_off is not None

    with engine.connect() as conn:
        val = conn.execute(
            select(recon_app_setting.c.VALUE).where(recon_app_setting.c.KEY == "SSO_ENABLED")
        ).scalar_one_or_none()
        assert val == "false"
        audits = conn.execute(
            select(recon_audit_log).where(recon_audit_log.c.ACTION == "TOGGLE_SSO_ENABLED")
        ).mappings().all()
        assert len(audits) == 2

    engine.dispose()
    get_settings.cache_clear()
