"""Playwright E2E full-action + 2D Scroll cho Task 1009 (Lịch tháng 7 cột, Popover +N, Card Filter & Detail Drawer)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_user
from app.engine.bug_workflow import today_vn
from app.schemas.ops_incident import OpsSupportTicketCreateDTO, OpsTicketTransitionDTO
from app.services.lookup import ensure_default_lookup_data
from app.services.menu_sync import sync_from_code
from app.services.ops_incident import create_assigned_bug_or_task, transition_support_ticket

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "ERR_CONNECTION_ABORTED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)


def _is_noise(msg: str) -> bool:
    return any(tok in msg for tok in _CONSOLE_NOISE)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _assert_ui_responsive(page: Page, label: str, max_raf_ms: float = 1500.0) -> None:
    page.wait_for_timeout(160)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
    t0 = time.perf_counter()
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    raf_ms = (time.perf_counter() - t0) * 1000
    assert raf_ms < max_raf_ms, f"Main thread chậm sau '{label}': {raf_ms:.0f}ms"


def _login_user(page: Page, base_url: str, username: str, password: str) -> None:
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").wait_for(state="visible", timeout=15000)
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill(password)
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)


@pytest.fixture(scope="module")
def cal_live_server(tmp_path_factory: Any) -> Iterator[dict[str, Any]]:
    tmp_dir: Path = tmp_path_factory.mktemp("e2e_bug_calendar")
    db_path = tmp_dir / "e2e_cal.db"
    storage_dir = tmp_dir / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_path.as_posix()}"

    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    sync_from_code(eng)

    from tests.conftest import seed_perm_basics

    now = utc_now_naive()
    with eng.begin() as conn:
        ensure_default_lookup_data(conn)
        for uid, uname, fname in (
            (1, "admin", "Admin Calendar E2E"),
            (2, "op1", "Operator Calendar E2E"),
        ):
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH=hash_password("Test@123456"),
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        seed_perm_basics(eng, {1: ["ADMIN"], 2: ["OPERATOR"]}, conn=conn)

    old_db = os.environ.get("RECON_DB_URL")
    old_storage = os.environ.get("RECON_STORAGE_DIR")
    os.environ["RECON_DB_URL"] = db_url
    os.environ["RECON_STORAGE_DIR"] = str(storage_dir)
    dispose_db_engines()
    try:
        adm_ctx = Ctx(user_id=1, username="admin", full_name="Admin Calendar E2E", roles=[Role.ADMIN])
        op_ctx = Ctx(user_id=2, username="op1", full_name="Operator Calendar E2E", roles=[Role.OPERATOR])
        cur = today_vn()
        d_same = date(cur.year, cur.month, 15)
        for i in range(5):
            r = create_assigned_bug_or_task(
                adm_ctx,
                OpsSupportTicketCreateDTO(
                    title=f"Lịch Bug Ngày 15 #{i + 1}",
                    description="Kiểm tra Popover +N mục khi > 3 sự kiện/ngày.",
                    ticket_kind="BUG",
                    priority="P2",
                    team_code="BACKEND",
                    assignee_user_id=2,
                    approver_user_id=1,
                    start_date=d_same,
                    due_date=d_same,
                ),
            )
            assert r.ok
            if i == 0:
                t_in = transition_support_ticket(
                    op_ctx,
                    OpsTicketTransitionDTO(
                        ticket_id=int(r.data["id"]),
                        to_status="IN_PROGRESS",
                        expected_row_version=1,
                    ),
                )
                assert t_in.ok

        r_span = create_assigned_bug_or_task(
            adm_ctx,
            OpsSupportTicketCreateDTO(
                title="Bug Kéo Dài Tháng",
                description="Start ngày 10, Due ngày 18 (chỉ đếm 1 lần ở card tháng).",
                ticket_kind="BUG",
                priority="P1",
                team_code="UI",
                assignee_user_id=2,
                approver_user_id=1,
                start_date=date(cur.year, cur.month, 10),
                due_date=date(cur.year, cur.month, 18),
            ),
        )
        assert r_span.ok
    finally:
        if old_db is None:
            os.environ.pop("RECON_DB_URL", None)
        else:
            os.environ["RECON_DB_URL"] = old_db
        if old_storage is None:
            os.environ.pop("RECON_STORAGE_DIR", None)
        else:
            os.environ["RECON_STORAGE_DIR"] = old_storage
        dispose_db_engines()

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["RECON_DB_URL"] = db_url
    env["RECON_STORAGE_DIR"] = str(storage_dir)
    env["RECON_SECRET_KEY"] = "e2e-cal-secret-1009"
    env["PYTHONUTF8"] = "1"

    server_log = (tmp_dir / "e2e_cal_server.log").open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "from werkzeug.serving import make_server; "
                "from app.ui.app import create_app; "
                f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
            ),
        ],
        env=env,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 45.0
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.4)
    else:
        proc.terminate()
        raise RuntimeError("Dash E2E server không khởi động kịp trong 45s.")

    try:
        yield {"base_url": base_url}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        server_log.close()


def test_bug_calendar_full_actions_and_2d_scroll_e2e(cal_live_server: dict[str, Any]) -> None:
    """Task 1009 E2E: Quick-link /my-incidents -> Lịch tháng 7 cột, Filter card, Popover +N, Drawer & 1366 Dark."""
    base_url = cal_live_server["base_url"]
    cur = today_vn()
    cur_label = f"Tháng {cur.month:02d}/{cur.year}"
    console_errs: list[str] = []
    page_errs: list[str] = []
    http_errs: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errs.append(str(e)))
        page.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        # 1. Operator mở /my-incidents rồi bấm nút mở nhanh Lịch tháng (#my-inc-cal-link-btn)
        _login_user(page, base_url, "op1", "Test@123456")
        page.goto(f"{base_url}/my-incidents", wait_until="domcontentloaded")
        page.locator("#my-inc-cal-link-btn").wait_for(state="visible", timeout=15000)
        page.locator("#my-inc-cal-link-btn").click()

        page.locator(".ops-cal-grid").wait_for(state="visible", timeout=15000)
        assert cur_label in page.locator(".ops-cal-header").inner_text()
        assert page.locator(".ops-cal-dow").count() == 7
        _assert_ui_responsive(page, "open_calendar_via_quick_link")

        # 2. Card thống kê tháng đếm đúng 6 phiếu (không đếm trùng start/due ngày 10 & 18)
        all_card = page.locator(".ops-cal-stat-card", has_text="Tất cả").first
        assert "6" in all_card.inner_text()
        assert "Bug Kéo Dài Tháng" in page.locator(".ops-cal-grid").inner_text()

        # 3. Click card trạng thái 'Đang xử lý' lọc lịch còn 1 bug IN_PROGRESS, rồi bấm lại 'Tất cả'
        page.locator(".ops-cal-stat-card", has_text="Đang xử lý").first.click()
        _assert_ui_responsive(page, "filter_calendar_by_status_card")
        assert "Lịch Bug Ngày 15 #1" in page.locator(".ops-cal-grid").inner_text()
        assert "Bug Kéo Dài Tháng" not in page.locator(".ops-cal-grid").inner_text()

        all_card.click()
        _assert_ui_responsive(page, "clear_calendar_status_filter")
        assert "Bug Kéo Dài Tháng" in page.locator(".ops-cal-grid").inner_text()

        # 4. Mở Popover +N mục trên ngày 15 (có 5 phiếu -> nút +2 mục) và click item mở Detail Drawer
        more_btn = page.locator(".ops-cal-more-btn").first
        more_btn.wait_for(state="visible", timeout=10000)
        more_btn.click()
        pop_drop = page.locator(".mantine-Popover-dropdown:visible").first
        pop_drop.wait_for(state="visible", timeout=10000)
        assert "Lịch Bug Ngày 15 #5" in pop_drop.inner_text()
        pop_drop.locator("button.ops-cal-badge", has_text="Lịch Bug Ngày 15 #5").first.click()
        page.locator("#ops-tkt-drawer-content").wait_for(state="visible", timeout=10000)
        assert "Lịch Bug Ngày 15 #5" in page.locator("#ops-tkt-drawer-content").inner_text()
        _assert_ui_responsive(page, "open_drawer_from_calendar_popover")
        page.keyboard.press("Escape")
        page.locator("#ops-tkt-drawer-content").wait_for(state="hidden", timeout=10000)

        # 5. Bấm Tháng sau -> Tháng trước -> Hôm nay
        page.locator("button[aria-label='Tháng sau']").click()
        _assert_ui_responsive(page, "calendar_next_month")
        assert cur_label not in page.locator(".ops-cal-header").inner_text()
        page.locator("button:has-text('Hôm nay')").click()
        _assert_ui_responsive(page, "calendar_today")
        assert cur_label in page.locator(".ops-cal-header").inner_text()

        # 6. Dark mode & 1366x768 2D Scroll check
        page.set_viewport_size({"width": 1366, "height": 768})
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        _assert_ui_responsive(page, "calendar_1366_dark")
        box = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, b: document.querySelector('.ops-page').getBoundingClientRect().bottom, ih: window.innerHeight})"
        )
        assert box["sw"] <= box["iw"] + 2, f"Calendar 1366 tràn ngang: {box}"
        assert box["b"] <= box["ih"] + 2, f"Calendar 1366 tràn dọc: {box}"

        assert console_errs == [], f"Console errors: {console_errs}"
        assert page_errs == [], f"Page errors: {page_errs}"
        assert http_errs == [], f"HTTP>=400 errors: {http_errs}"
        ctx.close()
        browser.close()
