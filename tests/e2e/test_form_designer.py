"""E2E cho Form Designer & Kiểm tra Attach Form (Task 115 Bước 7 & Task 118 PK LOV)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect, sync_playwright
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
def fd_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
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
        ins_res = conn.execute(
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
        )
        assert ins_res.inserted_primary_key is not None
        user_id = int(ins_res.inserted_primary_key[0])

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


def test_form_designer_route_and_attach_save_flow(fd_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client, engine, user_id = fd_client
    resp = client.get("/form-designer")
    assert resp.status_code == 200

    # Kiểm tra render trực tiếp layout() + palette + canvas + prop panel
    import app.ui.pages.form_designer as fd_page

    ctx = Ctx(user_id=user_id, username="admin", full_name="Admin", roles=[Role.ADMIN])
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
    dash_app: Any = dash.get_app()  # type: ignore[no-untyped-call]
    for cb_spec in dash_app.callback_map.values():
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


_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_form_designer_entity_pk_lov_with_pk_badge_playwright(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Playwright E2E: Modal Đăng ký / Sửa Entity hiển thị LOV cột khóa chính kèm badge PK."""
    from tests.conftest import seed_perm_basics

    invalidate_user_session_cache()
    repo.clear_cache()

    db_file = tmp_path / "e2e_fd_pk_lov.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-e2e-fd-pk-lov-secret")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    seed_perm_basics(engine)
    with engine.begin() as conn:
        res = conn.execute(
            recon_user.insert().values(
                USERNAME="fd_pk_admin",
                FULL_NAME="FD PK Admin",
                PASSWORD_HASH=hash_password("Admin@123456"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        assert res.inserted_primary_key is not None
        adm_uid = int(res.inserted_primary_key[0])
        seed_perm_basics(engine, {adm_uid: ["ADMIN"]}, conn=conn)
    engine.dispose()

    shot_env = os.environ.get("RECON_FD_SHOT_PATH", "").strip()
    shot_path = Path(shot_env) if shot_env else (tmp_path / "form_designer_entity_pk_lov_badge.png")
    shot_path.parent.mkdir(parents=True, exist_ok=True)

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["FLASK_SECRET_KEY"] = "test-e2e-fd-pk-lov-secret"
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log = (tmp_path / "fd_pk_server.log").open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            server_log.close()
            raise RuntimeError("Live server exited prematurely")
        try:
            with urllib.request.urlopen(f"{base_url}/login", timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.15)
    else:
        proc.terminate()
        server_log.close()
        raise RuntimeError("Live server did not become ready within 25s")

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on(
                "console",
                lambda m: console_errors.append(m.text)
                if m.type == "error" and not any(tok in m.text for tok in _CONSOLE_NOISE)
                else None,
            )
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on(
                "response",
                lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None,
            )

            page.goto(f"{base_url}/login", wait_until="networkidle")
            page.locator("#login-username").fill("fd_pk_admin")
            page.locator("#login-password").fill("Admin@123456")
            page.locator("#login-submit-btn").click()
            page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

            page.goto(f"{base_url}/form-designer", wait_until="networkidle")
            page.locator("#fd-add-ent-btn").wait_for(state="visible", timeout=15000)
            page.locator("#fd-add-ent-btn").click()

            page.locator("#fd-ent-code-in").wait_for(state="visible", timeout=10000)

            # 1. Chọn bảng đơn khóa RECON_LOOKUP_TYPE -> tự điền LOOKUP_TYPE và hiện badge PK trong LOV
            table_in = page.locator("#fd-ent-table-in")
            table_in.click()
            table_in.fill("RECON_LOOKUP_TYPE")
            page.get_by_role("option", name="RECON_LOOKUP_TYPE", exact=True).click()

            pk_in = page.locator("#fd-ent-pk-in")
            expect(pk_in).to_have_value("LOOKUP_TYPE", timeout=10000)

            pk_in.click()
            pk_dropdown = page.locator("[role='listbox']:visible").last
            pk_dropdown.wait_for(state="visible", timeout=10000)
            expect(pk_dropdown).to_contain_text("LOOKUP_TYPE")
            expect(pk_dropdown).to_contain_text("TYPE_NAME")
            expect(pk_dropdown).to_contain_text("EXT_ATTRS")

            pk_badges_single = pk_dropdown.locator("[data-pk-badge='true']")
            expect(pk_badges_single).to_have_count(1, timeout=10000)
            expect(pk_badges_single.first).to_have_text("PK")
            expect(
                pk_dropdown.locator("[role='option']").filter(has_text="LOOKUP_TYPE").first.locator("[data-pk-badge='true']")
            ).to_be_visible()
            assert (
                pk_dropdown.locator("[role='option']").filter(has_text="TYPE_NAME").first.locator("[data-pk-badge='true']").count()
                == 0
            )
            page.screenshot(path=str(shot_path))

            # 2. Chuyển sang bảng khóa phức hợp RECON_LOOKUP_CODE -> tự điền 'LOOKUP_TYPE, LOOKUP_CODE' và hiện 3 badge PK
            page.keyboard.press("Escape")
            table_in.click()
            table_in.fill("RECON_LOOKUP_CODE")
            page.get_by_role("option", name="RECON_LOOKUP_CODE", exact=True).click()

            expect(pk_in).to_have_value("LOOKUP_TYPE, LOOKUP_CODE", timeout=10000)
            pk_in.click()
            pk_dropdown_comp = page.locator("[role='listbox']:visible").last
            pk_dropdown_comp.wait_for(state="visible", timeout=10000)
            expect(pk_dropdown_comp).to_contain_text("LOOKUP_TYPE, LOOKUP_CODE")
            expect(pk_dropdown_comp).to_contain_text("MEANING")
            expect(pk_dropdown_comp.locator("[data-pk-badge='true']")).to_have_count(3, timeout=10000)
            assert (
                pk_dropdown_comp.locator("[role='option']").filter(has_text="MEANING").first.locator("[data-pk-badge='true']").count()
                == 0
            )

            context.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert http_errors == [], f"HTTP 5xx errors: {http_errors}"

