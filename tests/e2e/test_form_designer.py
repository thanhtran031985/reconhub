"""E2E cho Form Designer & Kiểm tra Attach Form (Task 115 Bước 7)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_rpt_shared_lov, recon_user
from app.dynamic_form import repository as repo
from app.dynamic_form.renderer import build_form
from app.dynamic_form.save_service import save_record
from app.ui.app import create_app


@pytest.fixture
def fd_client(tmp_path, monkeypatch):
    invalidate_user_session_cache()
    repo.clear_cache()
    db_file = tmp_path / "e2e_form_designer.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-e2e-fd-secret-123")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        user_id = conn.execute(
            recon_user.insert().values(
                USERNAME="admin",
                FULL_NAME="Quản trị viên",
                PASSWORD_HASH=hash_password("Admin@123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]

    app = create_app()
    client = app.server.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = "admin"
        sess["session_version"] = 1
        sess["roles"] = ["ADMIN"]
        sess["must_change_pw"] = False
    yield client, engine, user_id
    repo.clear_cache()
    engine.dispose()


def test_form_designer_route_and_attach_save_flow(fd_client, monkeypatch) -> None:
    client, engine, user_id = fd_client
    resp = client.get("/form-designer")
    assert resp.status_code == 200

    # Kiểm tra render trực tiếp layout() + palette + canvas + prop panel
    import app.ui.pages.form_designer as fd_page

    ctx = Ctx(user_id=user_id, username="admin", full_name="Admin", roles={Role.ADMIN})
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: ctx)
    monkeypatch.setattr(fd_page, "is_admin", lambda _ctx: True)
    layout_tree = fd_page.layout()
    assert "fd-toggle-master-btn" in str(layout_tree)

    # Seed default LOV entity giống trang /form-designer và publish
    entities = fd_page._ensure_default_entity("admin")
    assert any(e.entity_code == "LOV" for e in entities)
    fields, draft_layout = repo.get_draft("LOV")
    raw_fields = fd_page._fields_to_state(fields)
    pal, can, bar = fd_page._render_designer_views(
        raw_fields,
        draft_layout.layout_json,
        0,
        {"kind": "field", "field": "CODE"},
        "",
        "all",
        False,
        "LOV",
    )
    assert pal is not None and can is not None and bar is not None
    prop_field = fd_page._render_prop_panel({"kind": "field", "field": "CODE"}, 0, False, raw_fields, draft_layout.layout_json, "LOV")
    assert prop_field is not None
    prop_tab = fd_page._render_prop_panel({"kind": "tab", "tab": 0}, 0, False, raw_fields, draft_layout.layout_json, "LOV")
    assert "Thuộc tính Tab" in str(prop_tab)
    prop_sec = fd_page._render_prop_panel({"kind": "section", "tab": 0, "sec": 0}, 0, False, raw_fields, draft_layout.layout_json, "LOV")
    assert "Thuộc tính Section" in str(prop_sec)

    # Regression guard (CAND-UI-005): mọi static string Input trong callback của form_designer phải có mặt trong layout()
    import dash

    layout_str = str(layout_tree)
    for cb_spec in dash.get_app().callback_map.values():
        for inp in cb_spec.get("inputs", []):
            cid = inp.get("id")
            if isinstance(cid, str) and cid.startswith("fd-"):
                assert cid in layout_str, f"Static Input ID '{cid}' không có trong layout() ban đầu!"

    ver = repo.publish("LOV", note="E2E v1", actor="admin")
    assert ver == 1

    # Kiểm tra attach form bằng build_form + save_record
    comp = build_form("LOV", "new", None, ctx, form_key="DF_ATTACH_TEST")
    assert "df-input" in str(comp)

    res = save_record(
        "LOV",
        "new",
        None,
        {
            "CODE": "LOV_ATTACH_E2E",
            "NAME": "LOV tạo từ Attach Modal",
            "LOV_TYPE": "STATIC",
            "CACHE_SECONDS": 300,
            "MAX_ROWS": 500,
            "DESCRIPTION": "Kiểm tra E2E",
            "IS_ACTIVE": "Y",
        },
        ctx,
    )
    assert res.ok is True
    with engine.connect() as conn:
        row = conn.execute(select(recon_rpt_shared_lov).where(recon_rpt_shared_lov.c.CODE == "LOV_ATTACH_E2E")).first()
    assert row is not None
    assert row.NAME == "LOV tạo từ Attach Modal"
