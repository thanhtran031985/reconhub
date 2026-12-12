"""Playwright E2E full-action + Download + 2D Scroll cho Task 1010 (Tab Báo cáo tiến độ & Safe Export)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_user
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
def analytics_live_server(tmp_path_factory: Any) -> Iterator[dict[str, Any]]:
    tmp_dir: Path = tmp_path_factory.mktemp("e2e_bug_analytics")
    db_path = tmp_dir / "e2e_rpt.db"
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
            (1, "admin", "Admin Analytics E2E"),
            (2, "op1", "Operator Analytics E2E"),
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
        adm_ctx = Ctx(user_id=1, username="admin", full_name="Admin Analytics E2E", roles=[Role.ADMIN])
        op_ctx = Ctx(user_id=2, username="op1", full_name="Operator Analytics E2E", roles=[Role.OPERATOR])
        today = date.today()
        # Bug 1 quá hạn với tiêu đề formula injection để test escape qua /download/bug-report-export
        r1 = create_assigned_bug_or_task(
            adm_ctx,
            OpsSupportTicketCreateDTO(
                title="=1+1 Bug Quá Hạn E2E",
                description="Kiểm tra hiển thị quá hạn và escape CSV/XLSX.",
                ticket_kind="BUG",
                priority="P1",
                team_code="BACKEND",
                assignee_user_id=2,
                approver_user_id=1,
                start_date=today - timedelta(days=5),
                due_date=today - timedelta(days=1),
            ),
        )
        # Bug 2 đã nghiệm thu
        r2 = create_assigned_bug_or_task(
            adm_ctx,
            OpsSupportTicketCreateDTO(
                title="Bug Hoàn Thành E2E",
                description="Kiểm tra tỷ lệ 50% và MTTR.",
                ticket_kind="TASK",
                priority="P2",
                team_code="UI",
                assignee_user_id=2,
                approver_user_id=1,
                start_date=today - timedelta(days=2),
                due_date=today + timedelta(days=2),
            ),
        )
        assert r1.ok and r2.ok
        t2 = int(r2.data["id"])
        assert transition_support_ticket(
            op_ctx, OpsTicketTransitionDTO(ticket_id=t2, to_status="IN_PROGRESS", expected_row_version=1)
        ).ok
        assert transition_support_ticket(
            op_ctx, OpsTicketTransitionDTO(ticket_id=t2, to_status="PENDING_APPROVAL", expected_row_version=2)
        ).ok
        assert transition_support_ticket(
            adm_ctx, OpsTicketTransitionDTO(ticket_id=t2, to_status="VERIFIED", expected_row_version=3)
        ).ok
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
    env["RECON_SECRET_KEY"] = "e2e-rpt-secret-1010"
    env["PYTHONUTF8"] = "1"

    server_log = (tmp_dir / "e2e_rpt_server.log").open("w", encoding="utf-8", buffering=1)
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


def test_bug_analytics_dashboard_safe_export_and_2d_scroll_e2e(analytics_live_server: dict[str, Any]) -> None:
    """Task 1010 E2E: Tab Báo cáo tiến độ, KPI, Charts, Export CSV/XLSX thật, Drilldown & 1366 Dark."""
    base_url = analytics_live_server["base_url"]
    console_errs: list[str] = []
    page_errs: list[str] = []
    http_errs: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errs.append(str(e)))
        page.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(page, base_url, "admin", "Test@123456")
        page.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page.locator(".ops-tabs").wait_for(state="visible", timeout=15000)

        # 1. Mở Tab Báo cáo tiến độ
        page.locator(".ops-tabs button[role='tab']:has-text('Báo cáo tiến độ')").click()
        page.locator(".ops-rpt-kpi-grid").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "open_analytics_tab")

        rpt_txt = page.locator("#ops-rpt-body").inner_text()
        assert "50.0%" in rpt_txt
        assert "=1+1 Bug Quá Hạn E2E" in rpt_txt
        page.locator("#ops-rpt-body .js-plotly-plot").nth(1).wait_for(state="visible", timeout=15000)
        assert page.locator("#ops-rpt-body .js-plotly-plot").count() >= 2

        # 2. Lọc theo Team UI -> còn 1 phiếu UI, 0 quá hạn
        page.locator("#ops-rpt-team").click()
        page.locator("[role='option']:visible:has-text('UI')").first.click()
        _assert_ui_responsive(page, "filter_analytics_team_ui")
        assert "100.0%" in page.locator("#ops-rpt-body").inner_text()
        # Clear filter team
        page.locator("#ops-rpt-team").locator("..").locator("button").first.click()
        _assert_ui_responsive(page, "clear_analytics_team_filter")

        # 3. Kiểm tra tải file thật CSV & Excel qua /download/bug-report-export
        csv_href = page.locator("#ops-rpt-csv-link").get_attribute("href") or ""
        assert "/download/bug-report-export?fmt=csv" in csv_href
        r_csv = page.request.get(f"{base_url}{csv_href}")
        assert r_csv.status == 200
        assert r_csv.body().startswith(b"\xef\xbb\xbf")
        assert b"'=1+1 Bug" in r_csv.body()

        xlsx_href = page.locator("#ops-rpt-xlsx-link").get_attribute("href") or ""
        r_xlsx = page.request.get(f"{base_url}{xlsx_href}")
        assert r_xlsx.status == 200
        wb = openpyxl.load_workbook(filename=Path_bytes_io(r_xlsx.body()))
        assert wb.active is not None

        # 4. Kiểm tra Light/Dark & 1366x768 2D Scroll trước khi bấm drilldown
        page.set_viewport_size({"width": 1366, "height": 768})
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        page.locator("#ops-rpt-refresh-btn").click()
        _assert_ui_responsive(page, "analytics_1366_dark")
        box = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, b: document.querySelector('.ops-page').getBoundingClientRect().bottom, ih: window.innerHeight})"
        )
        assert box["sw"] <= box["iw"] + 2, f"Analytics 1366 tràn ngang: {box}"
        assert box["b"] <= box["ih"] + 2, f"Analytics 1366 tràn dọc: {box}"

        # 5. Click bug quá hạn từ danh sách để mở thẳng chi tiết phiếu ở Tab 1
        page.locator("#ops-rpt-body button:has-text('=1+1 Bug Quá Hạn E2E')").first.click()
        page.locator("#ops-tkt-detail-pane", has_text="=1+1 Bug Quá Hạn E2E").wait_for(timeout=15000)
        _assert_ui_responsive(page, "drilldown_overdue_from_analytics")

        assert console_errs == [], f"Console errors: {console_errs}"
        assert page_errs == [], f"Page errors: {page_errs}"
        assert http_errs == [], f"HTTP>=400 errors: {http_errs}"
        ctx.close()
        browser.close()


def Path_bytes_io(data: bytes) -> Any:
    import io

    return io.BytesIO(data)
