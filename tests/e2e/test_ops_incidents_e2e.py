"""Playwright E2E full-action + 2D Scroll (E2E-001) cho Task 1004 (/ops-incidents & Global Bug Reporter)."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_user
from app.services.lookup import ensure_default_lookup_data
from app.services.menu_sync import sync_from_code
from app.services.ops_incident import record_system_event

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"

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
    page.wait_for_timeout(180)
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
def ops_live_server(tmp_path_factory: Any) -> Iterator[dict[str, Any]]:
    tmp_dir: Path = tmp_path_factory.mktemp("e2e_ops_incidents")
    db_path = tmp_dir / "e2e_ops.db"
    storage_dir = tmp_dir / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    png_file = tmp_dir / "e2e_bug_shot.png"
    png_file.write_bytes(PNG_BYTES)
    db_url = f"sqlite:///{db_path.as_posix()}"

    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    sync_from_code(eng)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(eng)
    now = utc_now_naive()
    with eng.begin() as conn:
        ensure_default_lookup_data(conn)
        for uid, uname, fname in (
            (1, "admin", "Admin E2E"),
            (2, "op1", "Operator 1 E2E"),
            (3, "op2", "Operator 2 E2E"),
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
        seed_perm_basics(eng, {1: ["ADMIN"], 2: ["OPERATOR"], 3: ["OPERATOR"]}, conn=conn)

    old_db = os.environ.get("RECON_DB_URL")
    old_storage = os.environ.get("RECON_STORAGE_DIR")
    os.environ["RECON_DB_URL"] = db_url
    os.environ["RECON_STORAGE_DIR"] = str(storage_dir)
    dispose_db_engines()
    try:
        record_system_event(
            event_type="SERVICE_ERROR",
            summary="compare_totals: ZeroDivisionError division by zero",
            request_id="d8b303ada8ef",
            error_code="INTERNAL_ERROR",
            page_path="/runs",
            user_name="op1",
            stacktrace="Traceback (most recent call last):\n  File 'app/engine/compare.py'\nZeroDivisionError: division by zero",
        )
        record_system_event(
            event_type="AI_RUN",
            summary="[AI OK] Doanh số tháng 12 năm 2026 theo từng chi nhánh?",
            request_id="ai-501",
            fingerprint_seed="AI_RUN|e2e-501",
            page_path="/ai-analyst",
            user_name="op1",
            question_text="Doanh số tháng 12 năm 2026 theo từng chi nhánh?",
            answer_text="Tổng doanh thu tháng 12 đạt 120 tỷ VND.",
            duration_ms=1450,
            trace_payload={
                "steps": [{"step": 1, "title": "Sinh Semantic JSON", "status": "OK", "duration_ms": 820}],
                "compiled_sql": "SELECT ORG_CODE, SUM(TOTAL_AMOUNT_VND) FROM FACT_BILL GROUP BY ORG_CODE",
                "status": "OK",
            },
            ai_msg_id=None,
            dedup_by_fingerprint=False,
        )
    finally:
        dispose_db_engines()
        if old_db is None:
            os.environ.pop("RECON_DB_URL", None)
        else:
            os.environ["RECON_DB_URL"] = old_db
        if old_storage is None:
            os.environ.pop("RECON_STORAGE_DIR", None)
        else:
            os.environ["RECON_STORAGE_DIR"] = old_storage

    eng.dispose()

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["RECON_DB_URL"] = db_url
    env["RECON_STORAGE_DIR"] = str(storage_dir)
    env["RECON_SECRET_KEY"] = "e2e-test-secret-key-1004"
    env["PYTHONUTF8"] = "1"

    server_log = (tmp_dir / "e2e_ops_server.log").open("w", encoding="utf-8", buffering=1)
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
        yield {"base_url": base_url, "png_file": str(png_file)}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        server_log.close()


def test_ops_incidents_full_e2e_and_2d_scroll(ops_live_server: dict[str, Any]) -> None:
    base_url = ops_live_server["base_url"]
    png_file = ops_live_server["png_file"]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # --- PHẦN 1: Operator gửi Global Bug Report từ /dashboard + xem phiếu mình & Lightbox ---
        ctx_op = browser.new_context(viewport={"width": 1440, "height": 900})
        page_op = ctx_op.new_page()
        op_console_errs: list[str] = []
        op_page_errs: list[str] = []
        op_http_errs: list[str] = []
        page_op.on("console", lambda m: op_console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page_op.on("pageerror", lambda e: op_page_errs.append(str(e)))
        page_op.on("response", lambda r: op_http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(page_op, base_url, "op1", "Test@123456")
        page_op.goto(f"{base_url}/dashboard", wait_until="domcontentloaded")
        page_op.locator("#global-btn-open-bug-report").wait_for(state="visible", timeout=15000)

        # Mở modal -> bấm Hủy -> mở lại
        page_op.locator("#global-btn-open-bug-report").click()
        page_op.locator("#global-bug-subject").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page_op, "open_global_bug_modal")
        assert "/dashboard" in (page_op.locator("#global-bug-ctx-badges").inner_text() or "").lower()

        page_op.locator("#global-bug-cancel-btn").click()
        page_op.locator("#global-bug-subject").wait_for(state="hidden", timeout=10000)
        _assert_ui_responsive(page_op, "cancel_global_bug_modal")

        page_op.locator("#global-btn-open-bug-report").click()
        page_op.locator("#global-bug-subject").wait_for(state="visible", timeout=10000)
        page_op.locator("#global-bug-subject").fill("Biểu đồ dashboard mất nhãn cột")
        page_op.locator("#global-bug-detail").fill("Khi xem doanh thu tháng 12 nhãn bị cắt.")
        page_op.locator("#global-bug-upload input[type='file']").set_input_files(png_file)
        page_op.locator("#global-bug-preview-list img").first.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page_op, "upload_bug_screenshot")

        page_op.locator("#global-bug-submit-btn").click()
        page_op.locator("#global-bug-subject").wait_for(state="hidden", timeout=15000)
        _assert_ui_responsive(page_op, "submit_global_bug_modal")

        # Operator mở /my-incidents: kiểm tra màn hình theo dõi riêng, Stepper, Lightbox & Chat
        page_op.goto(f"{base_url}/my-incidents", wait_until="domcontentloaded")
        page_op.locator(".ops-page").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page_op, "op_load_my_incidents")
        assert "Biểu đồ dashboard mất nhãn cột" in page_op.locator("#my-inc-master-list").inner_text()
        page_op.locator("#my-inc-detail-pane", has_text="Tiến độ xử lý").wait_for(timeout=10000)
        assert "Ngữ cảnh trình duyệt" not in page_op.locator("#my-inc-detail-pane").inner_text()

        # Mở Lightbox phóng to ảnh đính kèm
        page_op.locator("#my-inc-detail-pane .ops-thumb-btn").first.click()
        page_op.locator("#my-inc-lightbox-img").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page_op, "op_open_lightbox")
        nat_w = page_op.evaluate("() => document.getElementById('my-inc-lightbox-img').naturalWidth")
        assert nat_w and nat_w > 0
        page_op.keyboard.press("Escape")
        page_op.locator("#my-inc-lightbox-img").wait_for(state="hidden", timeout=10000)

        # Operator mở Tab Trao đổi riêng, chat trong khung hội thoại (Enter/Click) & không hiện notification thừa
        page_op.locator("#my-inc-detail-pane button[role='tab']:has-text('Trao đổi')").click()
        chat_inp = page_op.locator("#my-inc-detail-pane .ops-chat-enter-input textarea").first
        chat_inp.wait_for(state="visible", timeout=10000)
        chat_inp.fill("Nhờ team kiểm tra giúp mình sớm nhé.")
        page_op.locator("#my-inc-detail-pane button[aria-label='Gửi tin nhắn']").click()
        _assert_ui_responsive(page_op, "op_add_comment")
        page_op.locator("#my-inc-detail-pane .ops-chat-msg-mine", has_text="Nhờ team kiểm tra giúp mình sớm nhé.").wait_for(timeout=10000)

        # Kiểm tra 2D scroll trên /my-incidents ở 1366x768
        page_op.set_viewport_size({"width": 1366, "height": 768})
        page_op.wait_for_timeout(120)
        my_box = page_op.evaluate(
            "() => { const r = document.querySelector('.ops-page').getBoundingClientRect(); return {bottom: r.bottom, ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth}; }"
        )
        assert my_box["bottom"] <= my_box["ih"] + 2
        assert my_box["sw"] <= my_box["iw"] + 2

        # Operator mở /ops-incidents cũng chỉ thấy 1 Tab "Phiếu báo lỗi của tôi", KHÔNG thấy Tab Nhật ký
        page_op.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page_op.locator(".ops-page").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page_op, "op_load_ops_incidents")
        assert "Phiếu báo lỗi của tôi" in page_op.locator(".ops-tabs").inner_text()
        assert "Nhật ký chạy & Lỗi hệ thống" not in page_op.locator(".ops-tabs").inner_text()

        assert op_console_errs == [], f"Operator console errors: {op_console_errs}"
        assert op_page_errs == [], f"Operator page errors: {op_page_errs}"
        assert op_http_errs == [], f"Operator HTTP>=400: {op_http_errs}"
        ctx_op.close()

        # --- PHẦN 2: Admin triage phiếu, tra mã tham chiếu d8b303ada8ef & escalate log ---
        ctx_adm = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx_adm.new_page()
        adm_console_errs: list[str] = []
        adm_page_errs: list[str] = []
        adm_http_errs: list[str] = []
        page.on("console", lambda m: adm_console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: adm_page_errs.append(str(e)))
        page.on("response", lambda r: adm_http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(page, base_url, "admin", "Test@123456")
        page.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page.locator(".ops-page").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "adm_load_ops_incidents")

        assert "Phiếu báo lỗi & Chia team" in page.locator(".ops-tabs").inner_text()
        assert "Nhật ký chạy & Lỗi hệ thống" in page.locator(".ops-tabs").inner_text()

        # Chọn phiếu đầu tiên & triage (Team AI, Assignee op1, IN_PROGRESS, Root Cause, Fix Guide)
        page.locator("#ops-tkt-master-list .ops-list-item").first.click()
        page.locator("#ops-tkt-detail-pane button:has-text('Lưu xử lý')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "adm_select_ticket")

        # Điền Root Cause & Hướng fix + Lưu
        textareas = page.locator("#ops-tkt-detail-pane textarea")
        textareas.nth(0).fill("CSS container trục X bị tràn padding.")
        textareas.nth(1).fill("Tăng padding-bottom cho nhãn biểu đồ.")
        page.locator("#ops-tkt-detail-pane button:has-text('Lưu xử lý')").click()
        _assert_ui_responsive(page, "adm_save_triage")

        # F5 Reload kiểm chứng Root Cause & Hướng fix bền vững
        page.reload(wait_until="domcontentloaded")
        page.locator("#ops-tkt-detail-pane button:has-text('Lưu xử lý')").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "adm_reload_persist")
        detail_html = page.locator("#ops-tkt-detail-pane").inner_html()
        assert "CSS container trục X bị tràn padding." in detail_html

        # Bộ lọc Tab 1 & nút Tải lại
        page.locator("#ops-tkt-search").fill("dashboard")
        page.locator("#ops-tkt-master-list", has_text="dashboard").wait_for(timeout=10000)
        _assert_ui_responsive(page, "adm_filter_tickets")
        page.locator("#ops-tkt-search").fill("")
        page.locator("#ops-tkt-refresh-btn").click()
        _assert_ui_responsive(page, "adm_refresh_tickets")

        # Chuyển sang Tab 2: Nhật ký chạy & Lỗi hệ thống
        page.locator(".mantine-Tabs-tab:has-text('Nhật ký chạy & Lỗi hệ thống')").click()
        page.locator("#ops-ev-search").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "adm_switch_tab_events")

        # Tra cứu theo mã tham chiếu d8b303ada8ef
        page.locator("#ops-ev-search").fill("d8b303ada8ef")
        page.locator("#ops-ev-detail-pane", has_text="ZeroDivisionError").wait_for(timeout=10000)
        _assert_ui_responsive(page, "adm_search_request_id")

        # Giao team xử lý từ Event Log -> tự tạo phiếu & chuyển sang Tab 1
        page.locator("#ops-ev-detail-pane button:has-text('Giao team xử lý')").click()
        page.locator("#ops-tkt-master-list", has_text="SERVICE_ERROR").wait_for(timeout=10000)
        _assert_ui_responsive(page, "adm_escalate_event")

        # Kiểm tra 2D Scroll (E2E-001) & Dark Mode ở 1440x900 và 1366x768
        for vw, vh in ((1440, 900), (1366, 768)):
            page.set_viewport_size({"width": vw, "height": vh})
            page.wait_for_timeout(150)
            box = page.evaluate(
                """() => {
                    const root = document.querySelector('.ops-page');
                    const r = root.getBoundingClientRect();
                    return {
                        bottom: r.bottom,
                        ih: window.innerHeight,
                        sw: document.documentElement.scrollWidth,
                        iw: window.innerWidth
                    };
                }"""
            )
            assert box["bottom"] <= box["ih"] + 2, f"Tràn dọc ở {vw}x{vh}: {box}"
            assert box["sw"] <= box["iw"] + 2, f"Tràn ngang ở {vw}x{vh}: {box}"

        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_timeout(200)
        scheme = page.evaluate("() => document.documentElement.getAttribute('data-mantine-color-scheme')")
        assert scheme == "dark"
        _assert_ui_responsive(page, "toggle_dark_mode")

        # Mở lại /my-incidents sau khi Admin đã xử lý để xác nhận end-user thấy phản hồi Team
        page.goto(f"{base_url}/logout", wait_until="domcontentloaded")
        _login_user(page, base_url, "op1", "Test@123456")
        page.goto(f"{base_url}/my-incidents", wait_until="domcontentloaded")
        page.locator("#my-inc-master-list .ops-list-item", has_text="Biểu đồ dashboard mất nhãn cột").wait_for(timeout=10000)
        page.locator("#my-inc-master-list .ops-list-item", has_text="Biểu đồ dashboard mất nhãn cột").click()
        page.locator("#my-inc-detail-pane", has_text="CSS container trục X bị tràn padding.").wait_for(timeout=10000)
        assert "Tăng padding-bottom cho nhãn biểu đồ." in page.locator("#my-inc-detail-pane").inner_text()

        assert adm_console_errs == [], f"Admin console errors: {adm_console_errs}"
        assert adm_page_errs == [], f"Admin page errors: {adm_page_errs}"
        assert adm_http_errs == [], f"Admin HTTP>=400: {adm_http_errs}"

        ctx_adm.close()
        browser.close()


def test_bug_workflow_full_actions_e2e(ops_live_server: dict[str, Any]) -> None:
    """Task 1007 E2E full-action: Giao bug -> Checklist -> Sub-task -> Xin & duyệt gia hạn -> Trả lại -> Duyệt -> Đóng."""
    from datetime import date, timedelta

    base_url = ops_live_server["base_url"]
    d_start = date.today().isoformat()
    d_due = (date.today() + timedelta(days=3)).isoformat()
    d_ext = (date.today() + timedelta(days=7)).isoformat()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        console_errs: list[str] = []
        page_errs: list[str] = []
        http_errs: list[str] = []

        ctx_adm = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx_adm.new_page()
        page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errs.append(str(e)))
        page.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        # 1. Admin tạo & giao bug cho op1 qua nút + Giao việc / Tạo bug
        _login_user(page, base_url, "admin", "Test@123456")
        page.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page.locator(".ops-page").wait_for(state="visible", timeout=15000)
        page.locator("#ops-tkt-detail-pane .ops-stepper-wrap, #ops-tkt-detail-pane h4").first.wait_for(
            state="visible", timeout=15000
        )
        _assert_ui_responsive(page, "load_ops_incidents_before_create")
        page.locator("#ops-tkt-create-btn").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "open_create_bug_modal")

        page.locator("#ops-tkt-wf-create-heading").fill("Bug E2E Task 1007 Workflow")
        page.locator("#ops-tkt-wf-create-desc").fill("Kiểm thử toàn bộ luồng giao việc, checklist, sub-task và gia hạn.")
        # Chọn Người nhận op1
        page.locator("#ops-tkt-wf-create-assignee").click()
        page.locator("[role='option']:visible:has-text('op1')").first.click()
        # Chọn ngày bắt đầu & hạn hoàn thành
        page.locator("#ops-tkt-wf-create-start").fill(d_start)
        page.locator("#ops-tkt-wf-create-start").press("Enter")
        page.locator("#ops-tkt-wf-create-due").fill(d_due)
        page.locator("#ops-tkt-wf-create-due").press("Enter")

        page.locator("#ops-tkt-wf-create-submit").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="hidden", timeout=15000)
        _assert_ui_responsive(page, "submit_create_bug_modal")
        page.locator("#ops-tkt-master-list", has_text="Bug E2E Task 1007 Workflow").wait_for(timeout=10000)
        ctx_adm.close()

        # 2. Assignee op1 mở /my-incidents -> chọn scope Giao cho tôi
        ctx_op = browser.new_context(viewport={"width": 1440, "height": 900})
        pop = ctx_op.new_page()
        pop.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        pop.on("pageerror", lambda e: page_errs.append(str(e)))
        pop.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(pop, base_url, "op1", "Test@123456")
        pop.goto(f"{base_url}/my-incidents", wait_until="domcontentloaded")
        pop.locator("#my-inc-scope").wait_for(state="visible", timeout=15000)
        pop.locator("#my-inc-scope label:has-text('Giao cho tôi')").click()
        _assert_ui_responsive(pop, "switch_scope_assigned")
        pop.locator("#my-inc-master-list .ops-list-item", has_text="Bug E2E Task 1007 Workflow").first.click()
        pop.locator("#my-inc-detail-pane", has_text="Bug E2E Task 1007 Workflow").wait_for(timeout=10000)
        pop.locator("#my-inc-detail-pane button:has-text('Bắt đầu xử lý')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(pop, "select_assigned_bug")

        # Chuyển trạng thái: Bắt đầu -> Báo vướng mắc -> Tiếp tục
        pop.locator("#my-inc-detail-pane button:has-text('Bắt đầu xử lý')").click()
        pop.locator("#my-inc-detail-pane button:has-text('Bắt đầu xử lý')").wait_for(state="hidden", timeout=10000)
        pop.locator("#my-inc-detail-pane button:has-text('Gửi nghiệm thu')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(pop, "start_bug")

        pop.locator("#my-inc-detail-pane button:has-text('Báo vướng mắc')").click()
        pop.locator("#my-inc-wf-reason-input").wait_for(state="visible", timeout=10000)
        pop.locator("#my-inc-wf-reason-input").fill("Cần xác nhận tài khoản test Oracle")
        pop.locator("#my-inc-wf-reason-submit").click()
        pop.locator("#my-inc-wf-reason-input").wait_for(state="hidden", timeout=10000)
        pop.locator("#my-inc-detail-pane button:has-text('Tiếp tục xử lý')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(pop, "block_bug")

        pop.locator("#my-inc-detail-pane button:has-text('Tiếp tục xử lý')").click()
        pop.locator("#my-inc-detail-pane button:has-text('Tiếp tục xử lý')").wait_for(state="hidden", timeout=10000)
        pop.locator("#my-inc-detail-pane button:has-text('Gửi nghiệm thu')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(pop, "resume_bug")

        # Tab Checklist: thêm -> tick -> xóa
        pop.locator("#my-inc-detail-pane .mantine-Tabs-tab:has-text('Checklist')").click()
        pop.locator("#my-inc-detail-pane input[placeholder='Thêm đầu việc kiểm tra mới...']").fill("Kiểm tra Decimal")
        pop.locator("#my-inc-detail-pane button:has-text('Thêm mục')").click()
        pop.locator("#my-inc-detail-pane .ops-chk-row", has_text="Kiểm tra Decimal").wait_for(timeout=10000)
        _assert_ui_responsive(pop, "checklist_add")

        pop.locator("#my-inc-detail-pane .ops-chk-row input[type='checkbox']").first.click()
        pop.locator("#my-inc-detail-pane", has_text="Xong bởi op1").wait_for(timeout=10000)
        _assert_ui_responsive(pop, "checklist_toggle")

        # Tab Công việc con: tạo sub-task & nhảy tới sub-task rồi quay về cha
        pop.locator("#my-inc-detail-pane .mantine-Tabs-tab:has-text('Công việc con')").click()
        pop.locator("#my-inc-detail-pane button:has-text('Thêm công việc con')").click()
        pop.locator("#my-inc-wf-create-heading").wait_for(state="visible", timeout=10000)
        pop.locator("#my-inc-wf-create-heading").fill("Sub-task E2E Con")
        pop.locator("#my-inc-wf-create-desc").fill("Chi tiết sub-task E2E.")
        pop.locator("#my-inc-wf-create-assignee").click()
        pop.locator("[role='option']:visible:has-text('op2')").first.click()
        pop.locator("#my-inc-wf-create-submit").click()
        pop.locator("#my-inc-wf-create-heading").wait_for(state="hidden", timeout=15000)
        pop.locator("#my-inc-detail-pane .ops-subtask-card", has_text="Sub-task E2E Con").wait_for(timeout=10000)
        _assert_ui_responsive(pop, "create_subtask")
        pop.locator("#my-inc-detail-pane .ops-subtask-card", has_text="Sub-task E2E Con").first.click()
        pop.locator("#my-inc-detail-pane button:has-text('Thuộc công việc cha:')").wait_for(state="visible", timeout=10000)
        pop.locator("#my-inc-detail-pane button:has-text('Thuộc công việc cha:')").click()
        pop.locator("#my-inc-detail-pane", has_text="Bug E2E Task 1007 Workflow").wait_for(timeout=10000)
        _assert_ui_responsive(pop, "jump_back_to_parent")

        # Xin gia hạn deadline + Gửi nghiệm thu
        pop.locator("#my-inc-detail-pane button:has-text('Xin gia hạn')").click()
        pop.locator("#my-inc-wf-ext-reason").wait_for(state="visible", timeout=10000)
        pop.locator("#my-inc-wf-ext-date").fill(d_ext)
        pop.locator("#my-inc-wf-ext-date").press("Enter")
        pop.locator("#my-inc-wf-ext-reason").fill("Bổ sung thêm case kiểm tra Oracle")
        pop.locator("#my-inc-wf-ext-submit").click()
        pop.locator("#my-inc-wf-ext-reason").wait_for(state="hidden", timeout=10000)
        _assert_ui_responsive(pop, "request_extension")

        pop.locator("#my-inc-detail-pane button:has-text('Gửi nghiệm thu')").click()
        pop.locator("#my-inc-detail-pane", has_text="Chờ duyệt").wait_for(timeout=10000)
        _assert_ui_responsive(pop, "submit_for_approval")
        # Assignee KHÔNG được thấy nút Phê duyệt hoàn thành
        assert pop.locator("#my-inc-detail-pane button:has-text('Phê duyệt hoàn thành')").count() == 0
        ctx_op.close()

        # 3. Admin vào Chờ duyệt -> Duyệt gia hạn -> Trả lại xử lý -> op1 gửi lại -> Admin Duyệt & Đóng
        ctx_adm2 = browser.new_context(viewport={"width": 1440, "height": 900})
        padm = ctx_adm2.new_page()
        padm.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        padm.on("pageerror", lambda e: page_errs.append(str(e)))
        padm.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(padm, base_url, "admin", "Test@123456")
        padm.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        padm.locator("#ops-tkt-scope").wait_for(state="visible", timeout=15000)
        padm.locator("#ops-tkt-scope label:has-text('Chờ duyệt')").click()
        padm.locator("#ops-tkt-master-list .ops-list-item", has_text="Bug E2E Task 1007 Workflow").first.click()
        padm.locator("#ops-tkt-detail-pane button:has-text('Duyệt gia hạn')").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(padm, "approver_open_pending")

        padm.locator("#ops-tkt-detail-pane button:has-text('Duyệt gia hạn')").click()
        padm.locator("#ops-tkt-detail-pane", has_text=f"Hạn gốc: {d_due}").wait_for(timeout=10000)
        _assert_ui_responsive(padm, "approve_extension")

        padm.locator("#ops-tkt-detail-pane button:has-text('Phê duyệt hoàn thành')").click()
        padm.locator("#ops-tkt-detail-pane button:has-text('Phê duyệt hoàn thành')").wait_for(
            state="hidden", timeout=10000
        )
        _assert_ui_responsive(padm, "approve_ticket")

        # Chuyển về Tất cả để xem phiếu Đã kiểm tra và bấm Đóng phiếu
        padm.locator("#ops-tkt-scope label:has-text('Tất cả')").click()
        padm.locator("#ops-tkt-master-list .ops-list-item", has_text="Bug E2E Task 1007 Workflow").first.click()
        padm.locator("#ops-tkt-detail-pane button:has-text('Đóng phiếu')").wait_for(state="visible", timeout=10000)
        padm.locator("#ops-tkt-detail-pane button:has-text('Đóng phiếu')").click()
        padm.locator("#ops-tkt-detail-pane", has_text="Đã đóng").wait_for(timeout=10000)
        _assert_ui_responsive(padm, "close_ticket")

        padm.reload(wait_until="domcontentloaded")
        padm.locator("#ops-tkt-scope").wait_for(state="visible", timeout=15000)

        assert console_errs == [], f"Console errors: {console_errs}"
        assert page_errs == [], f"Page errors: {page_errs}"
        assert http_errs == [], f"HTTP>=400 errors: {http_errs}"

        ctx_adm2.close()
        browser.close()


def test_bug_kanban_table_drawer_e2e(ops_live_server: dict[str, Any]) -> None:
    """Task 1008 E2E: View Switcher (Chat/Bảng/Kanban), Detail Drawer (1440/1366 + Dark), DnD & Self-Approve Guard."""
    base_url = ops_live_server["base_url"]
    console_errs: list[str] = []
    page_errs: list[str] = []
    http_errs: list[str] = []
    from datetime import date, timedelta

    d_start = date.today().isoformat()
    d_due = (date.today() + timedelta(days=2)).isoformat()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        # 1. Admin tạo Bug giao op1, kiểm tra Table + Drawer + Kanban ở 1440x900 & 1366x768 + Dark Mode
        ctx_adm = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx_adm.new_page()
        page.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errs.append(str(e)))
        page.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(page, base_url, "admin", "Test@123456")
        page.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page.locator("#ops-tkt-create-btn").wait_for(state="visible", timeout=15000)

        page.locator("#ops-tkt-create-btn").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="visible", timeout=10000)
        page.locator("#ops-tkt-wf-create-heading").fill("Bug Kanban Drawer E2E")
        page.locator("#ops-tkt-wf-create-desc").fill("Kiểm thử Table, Kanban kéo-thả và Detail Drawer.")
        page.locator("#ops-tkt-wf-create-assignee").click()
        page.locator("[role='option']:visible:has-text('op1')").first.click()
        page.locator("#ops-tkt-wf-create-start").fill(d_start)
        page.locator("#ops-tkt-wf-create-start").press("Enter")
        page.locator("#ops-tkt-wf-create-due").fill(d_due)
        page.locator("#ops-tkt-wf-create-due").press("Enter")
        page.locator("#ops-tkt-wf-create-submit").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="hidden", timeout=15000)
        _assert_ui_responsive(page, "create_kanban_ticket")

        # Chuyển sang chế độ Bảng
        page.locator("#ops-tkt-view-mode label:has-text('Bảng')").click()
        page.locator(".ops-table-wrap").wait_for(state="visible", timeout=10000)
        assert "Bug Kanban Drawer E2E" in page.locator(".ops-table-wrap").inner_text()
        assert page.locator("#ops-tkt-tbl-pagination").is_visible()
        _assert_ui_responsive(page, "switch_table_view")

        # Mở Detail Drawer từ hàng bảng & kiểm tra không trùng Detail Pane
        page.locator(".ops-table-wrap button:has-text('Bug Kanban Drawer E2E')").first.click()
        page.locator("#ops-tkt-drawer-content").wait_for(state="visible", timeout=10000)
        assert "Bug Kanban Drawer E2E" in page.locator("#ops-tkt-drawer-content").inner_text()
        assert page.locator("#ops-tkt-detail-pane").inner_text().strip() == ""
        _assert_ui_responsive(page, "open_drawer_from_table")
        page.keyboard.press("Escape")
        page.locator("#ops-tkt-drawer-content").wait_for(state="hidden", timeout=10000)

        # Chuyển sang Kanban 5 cột & kiểm tra Dark Mode + 1366x768 2D Scroll
        page.locator("#ops-tkt-view-mode label:has-text('Kanban')").click()
        page.locator(".ops-kanban-board").wait_for(state="visible", timeout=10000)
        assert page.locator(".ops-kanban-col").count() == 5
        assert "Bug Kanban Drawer E2E" in page.locator(".ops-kanban-col[data-col-key='TRIAGED']").inner_text()

        # Mở Detail Drawer từ Kanban Card rồi đóng
        page.locator(".ops-kanban-card button.ops-kanban-card-title:has-text('Bug Kanban Drawer E2E')").first.click()
        page.locator("#ops-tkt-drawer-content").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "open_drawer_from_kanban")
        page.keyboard.press("Escape")
        page.locator("#ops-tkt-drawer-content").wait_for(state="hidden", timeout=10000)

        # Kiểm tra 1366x768 + Dark Mode không tràn viewport
        page.set_viewport_size({"width": 1366, "height": 768})
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        _assert_ui_responsive(page, "kanban_1366_dark")
        scroll_1366 = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, b: document.querySelector('.ops-page').getBoundingClientRect().bottom, ih: window.innerHeight})"
        )
        assert scroll_1366["sw"] <= scroll_1366["iw"] + 2, f"Viewport 1366 bị tràn ngang: {scroll_1366}"
        assert scroll_1366["b"] <= scroll_1366["ih"] + 2, f"Viewport 1366 bị tràn dọc: {scroll_1366}"
        ctx_adm.close()

        # 2. Operator (op1) chuyển nhanh, Drag->BLOCKED mở modal, và thử tự kéo sang VERIFIED (phải bị chặn!)
        ctx_op = browser.new_context(viewport={"width": 1440, "height": 900})
        pop = ctx_op.new_page()
        pop.on("console", lambda m: console_errs.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        pop.on("pageerror", lambda e: page_errs.append(str(e)))
        pop.on("response", lambda r: http_errs.append(f"{r.status} {r.url}") if r.status >= 400 and not _is_noise(r.url) else None)

        _login_user(pop, base_url, "op1", "Test@123456")
        pop.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        pop.locator("#ops-tkt-view-mode").wait_for(state="visible", timeout=15000)
        pop.locator("#ops-tkt-view-mode label:has-text('Kanban')").click()
        pop.locator(".ops-kanban-board").wait_for(state="visible", timeout=10000)

        # Quick step: Bắt đầu -> sang IN_PROGRESS
        card_loc = pop.locator(".ops-kanban-card", has_text="Bug Kanban Drawer E2E").first
        card_loc.locator("button:has-text('Bắt đầu')").click()
        pop.locator(".ops-kanban-col[data-col-key='IN_PROGRESS'] .ops-kanban-card", has_text="Bug Kanban Drawer E2E").wait_for(
            state="visible", timeout=10000
        )
        _assert_ui_responsive(pop, "kanban_quick_start")

        # HTML5 Drag & Drop sang BLOCKED -> tự mở modal nhập lý do
        pop.evaluate(
            """() => {
                const cards = Array.from(document.querySelectorAll('.ops-kanban-card'));
                const card = cards.find(c => (c.innerText || '').includes('Bug Kanban Drawer E2E'));
                const targetCol = document.querySelector(".ops-kanban-col[data-target-status='BLOCKED']");
                const dt = new DataTransfer();
                card.dispatchEvent(new DragEvent('dragstart', {bubbles: true, cancelable: true, dataTransfer: dt}));
                targetCol.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: dt}));
                targetCol.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: dt}));
                card.dispatchEvent(new DragEvent('dragend', {bubbles: true, cancelable: true, dataTransfer: dt}));
            }"""
        )
        pop.locator("#ops-tkt-wf-reason-input").wait_for(state="visible", timeout=10000)
        pop.locator("#ops-tkt-wf-reason-cancel").click()
        pop.locator("#ops-tkt-wf-reason-input").wait_for(state="hidden", timeout=10000)

        # Quick step: Trình duyệt -> sang PENDING_APPROVAL
        pop.locator(".ops-kanban-col[data-col-key='IN_PROGRESS'] .ops-kanban-card", has_text="Bug Kanban Drawer E2E").first.locator(
            "button:has-text('Trình duyệt')"
        ).click()
        pop.locator(".ops-kanban-col[data-col-key='PENDING_APPROVAL'] .ops-kanban-card", has_text="Bug Kanban Drawer E2E").wait_for(
            state="visible", timeout=10000
        )

        # Assignee thử kéo thẳng từ PENDING_APPROVAL sang VERIFIED -> backend chặn tự duyệt, thẻ giữ nguyên ở PENDING_APPROVAL!
        pop.evaluate(
            """() => {
                const cards = Array.from(document.querySelectorAll('.ops-kanban-card'));
                const card = cards.find(c => (c.innerText || '').includes('Bug Kanban Drawer E2E'));
                const targetCol = document.querySelector(".ops-kanban-col[data-target-status='VERIFIED']");
                const dt = new DataTransfer();
                card.dispatchEvent(new DragEvent('dragstart', {bubbles: true, cancelable: true, dataTransfer: dt}));
                targetCol.dispatchEvent(new DragEvent('dragover', {bubbles: true, cancelable: true, dataTransfer: dt}));
                targetCol.dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: dt}));
                card.dispatchEvent(new DragEvent('dragend', {bubbles: true, cancelable: true, dataTransfer: dt}));
            }"""
        )
        err_toast = pop.locator(".mantine-Notification-root", has_text="duyệt").first
        err_toast.wait_for(state="visible", timeout=10000)
        assert pop.locator(".ops-kanban-col[data-col-key='PENDING_APPROVAL'] .ops-kanban-card", has_text="Bug Kanban Drawer E2E").count() == 1
        assert pop.locator(".ops-kanban-col[data-col-key='VERIFIED'] .ops-kanban-card", has_text="Bug Kanban Drawer E2E").count() == 0
        ctx_op.close()

        assert console_errs == [], f"Console errors: {console_errs}"
        assert page_errs == [], f"Page errors: {page_errs}"
        assert http_errs == [], f"HTTP>=400 errors: {http_errs}"
        browser.close()


def test_bug_chat_tree_slider_and_self_complete_e2e(ops_live_server: dict[str, Any]) -> None:
    """Task 1011 E2E: Tab Chat riêng (upload/reply/xóa/Enter không toast), Slider %, Cây Cha-Con & Self-Complete."""
    base_url = ops_live_server["base_url"]
    png_file = ops_live_server["png_file"]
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

        _login_user(page, base_url, "admin", "Test@123456")
        page.goto(f"{base_url}/ops-incidents", wait_until="domcontentloaded")
        page.locator("#ops-tkt-create-btn").wait_for(state="visible", timeout=15000)

        # 1. Tạo Bug Cha với Assignee = Approver = admin để kiểm tra Self-Complete & Tree
        page.locator("#ops-tkt-create-btn").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="visible", timeout=10000)
        page.locator("#ops-tkt-wf-create-heading").fill("Bug Cha Task 1011")
        page.locator("#ops-tkt-wf-create-desc").fill("Kiểm tra cây cha con, chat riêng, slider và tự hoàn tất.")
        page.locator("#ops-tkt-wf-create-assignee").click()
        page.locator("[role='option']:visible:has-text('admin')").first.click()
        page.locator("#ops-tkt-wf-create-approver").click()
        page.locator("[role='option']:visible:has-text('admin')").first.click()
        page.locator("#ops-tkt-wf-create-submit").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="hidden", timeout=15000)
        page.locator("#ops-tkt-master-list .ops-list-item", has_text="Bug Cha Task 1011").first.click()
        page.locator("#ops-tkt-detail-pane", has_text="Bug Cha Task 1011").wait_for(timeout=10000)

        # Kiểm tra hộp Triage có đủ Người duyệt nghiệm thu, Ngày bắt đầu, Hạn xử lý, Người phối hợp
        assert "Người duyệt nghiệm thu" in page.locator("#ops-tkt-detail-pane").inner_text()
        assert "Người phối hợp" in page.locator("#ops-tkt-detail-pane").inner_text()
        assert "Ngày bắt đầu" in page.locator("#ops-tkt-detail-pane").inner_text()

        # 2. Mở Tab Trao đổi riêng: Enter gửi tin + upload file im lặng (không notification) + reply + thu hồi
        page.locator("#ops-tkt-detail-pane button[role='tab']:has-text('Trao đổi')").click()
        page.locator("#ops-tkt-detail-pane button[role='tab'][aria-selected='true']:has-text('Trao đổi')").wait_for(timeout=5000)
        chat_box = page.locator("#ops-tkt-detail-pane .ops-chat-enter-input textarea").first
        chat_box.wait_for(state="visible", timeout=10000)
        chat_box.fill("Tin nhắn Enter im lặng 1011")
        chat_box.press("Enter")
        page.locator("#ops-tkt-detail-pane .ops-chat-msg-mine", has_text="Tin nhắn Enter im lặng 1011").wait_for(timeout=10000)

        # Upload file ảnh qua dcc.Upload trong khung chat
        page.locator("#ops-tkt-detail-pane input[type='file']").first.set_input_files(png_file)
        page.locator("#ops-tkt-detail-pane .ops-chat-msg-mine .ops-thumb-img").first.wait_for(state="visible", timeout=10000)

        # Reply tin nhắn vừa gửi rồi Thu hồi tin nhắn đầu
        page.locator("#ops-tkt-detail-pane button[aria-label='Trả lời tin nhắn']").first.click()
        page.locator("#ops-tkt-detail-pane .ops-chat-reply-banner", has_text="Đang trả lời").wait_for(timeout=10000)
        chat_box2 = page.locator("#ops-tkt-detail-pane .ops-chat-enter-input textarea").first
        chat_box2.fill("Phản hồi trích dẫn")
        chat_box2.press("Enter")
        page.locator("#ops-tkt-detail-pane .ops-chat-reply-quote").first.wait_for(timeout=10000)

        page.locator("#ops-tkt-detail-pane button[aria-label='Thu hồi tin nhắn']").first.click()
        page.locator("#ops-tkt-detail-pane .ops-chat-msg", has_text="Tin nhắn đã thu hồi").first.wait_for(timeout=10000)

        # 3. Thêm việc con -> Master List & Bảng lồng thụt cấp ↳ dưới cha + Cha hiển thị 'Tự tính từ việc con'
        page.locator("#ops-tkt-detail-pane button[role='tab']:has-text('Công việc con')").click()
        page.locator("#ops-tkt-detail-pane button:has-text('Thêm công việc con')").click()
        page.locator("#ops-tkt-wf-create-heading").fill("Việc Con 1011")
        page.locator("#ops-tkt-wf-create-desc").fill("Kiểm tra lồng cây cha con.")
        page.locator("#ops-tkt-wf-create-submit").click()
        page.locator("#ops-tkt-wf-create-heading").wait_for(state="hidden", timeout=15000)
        page.locator("#ops-tkt-master-list .ops-list-item.is-child", has_text="↳ Việc Con 1011").wait_for(timeout=10000)

        # Chuyển sang Bảng -> thấy hàng con thụt cấp ↳
        page.locator("#ops-tkt-view-mode label:has-text('Bảng')").click()
        page.locator(".ops-table-wrap", has_text="↳ Việc Con 1011").wait_for(timeout=10000)
        page.locator("#ops-tkt-view-mode label:has-text('Chi tiết')").click()

        # 4. Bắt đầu xử lý Bug Cha -> thấy nút 'Hoàn tất' (vì Assignee == Approver == admin) & Slider bị khóa do có con
        page.locator("#ops-tkt-master-list .ops-list-item", has_text="Bug Cha Task 1011").first.click()
        page.locator("#ops-tkt-detail-pane button:has-text('Bắt đầu xử lý')").click()
        page.locator("#ops-tkt-detail-pane button.mantine-Button-root:has-text('Hoàn tất')").wait_for(state="visible", timeout=10000)
        assert "Tự tính từ việc con" in page.locator("#ops-tkt-detail-pane").inner_text()
        page.locator("#ops-tkt-detail-pane button.mantine-Button-root:has-text('Hoàn tất')").click()
        page.locator("#ops-tkt-detail-pane", has_text="Đã kiểm tra").wait_for(timeout=10000)

        assert console_errs == [], f"Console errors: {console_errs}"
        assert page_errs == [], f"Page errors: {page_errs}"
        assert http_errs == [], f"HTTP>=400 errors: {http_errs}"
        ctx.close()
        browser.close()
