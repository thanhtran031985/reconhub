"""Playwright E2E kiểm chứng Floating Button + Icon Toolbar Template/View trên /report-runs.

Kiểm chứng trên Chromium thật ở 1440x900 (Sáng/Tối) và 1366x768:
- Bỏ subtitle "Admin thấy tất cả; người dùng thường chỉ thấy run của mình.".
- Nút nổi (FAB) góc phải bên dưới ẩn/hiện thanh toolbar dạng icon.
- Hover từng nút icon hiện đúng tên chức năng qua Tooltip.
- Nút chọn View dạng icon mở menu chọn View (tạo View mới, chuyển View, đặt mặc định,
  lưu vị trí cột, khôi phục gốc, xóa View).
- Nút Ẩn/hiện cột chỉ hiện 1 icon, tooltip hiển thị số cột (11/11 -> 10/11 -> 11/11).
- Không lỗi console, không lỗi HTTP 5xx, không tràn ngang/dọc, main thread phản hồi < 1500ms.
"""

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
from playwright.sync_api import Page, expect, sync_playwright
from sqlalchemy import create_engine

import app.db.engine as db_engine
from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_user
from app.services import lookup as lookup_mod
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from tests.conftest import seed_perm_basics

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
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


def _wait_health(base_url: str, timeout_s: float = 35.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            pass
        time.sleep(0.35)
    raise RuntimeError(f"Server không sẵn sàng sau {timeout_s}s tại {base_url}")


def _measure_raf_ms(page: Page) -> float:
    return float(
        page.evaluate(
            """() => new Promise((resolve) => {
                const t0 = performance.now();
                requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now() - t0)));
            })"""
        )
    )


def _expect_tooltip_on_hover(page: Page, selector: str, expected_text: str) -> None:
    loc = page.locator(selector)
    loc.wait_for(state="visible", timeout=5000)
    loc.hover()
    tooltip = page.locator(".mantine-Tooltip-tooltip").filter(has_text=expected_text).first
    tooltip.wait_for(state="visible", timeout=5000)


def test_report_runs_floating_toolbar_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_user_session_cache()
    clear_perm_cache()
    lookup_mod._clear_cache()

    db_path = tmp_path / "report_runs_floating_e2e.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_path.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-report-runs-floating-secret")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url, future=True)
    metadata.create_all(engine)
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: engine)
    monkeypatch.setattr(db_engine, "get_db_engine", lambda *_a, **_kw: engine)

    try:
        sync_from_code(engine)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        with engine.begin() as conn:
            res = conn.execute(
                recon_user.insert().values(
                    USERNAME="admin_e2e",
                    FULL_NAME="Quản trị E2E",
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
            pk = res.inserted_primary_key
            assert pk is not None
            admin_id = int(pk[0])
            seed_perm_basics(engine, {admin_id: ["ADMIN"]}, conn=conn)
            lookup_mod.ensure_default_lookup_data(conn)
    finally:
        engine.dispose()

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["RECON_DB_URL"] = db_url
    env["FLASK_SECRET_KEY"] = "test-report-runs-floating-secret"
    env["RECON_STORAGE_DIR"] = str(storage_dir)
    env["RECON_DEV_MODE"] = "false"
    env["PYTHONUNBUFFERED"] = "1"

    server_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", server_code],
        env=env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )

    console_errors: list[str] = []
    http_5xx: list[str] = []
    shot_dir = os.environ.get("RECON_E2E_SHOT_DIR", "")

    try:
        _wait_health(base_url)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            def _on_console(msg: Any) -> None:
                if msg.type == "error" and not _is_noise(msg.text):
                    console_errors.append(msg.text)

            def _on_pageerror(err: Any) -> None:
                if not _is_noise(str(err)):
                    console_errors.append(str(err))

            def _on_response(resp: Any) -> None:
                if resp.status >= 500:
                    http_5xx.append(f"{resp.status} {resp.url}")

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("response", _on_response)

            # Đăng nhập
            page.goto(f"{base_url}/login", wait_until="networkidle")
            page.locator("#login-username").fill("admin_e2e")
            page.locator("#login-password").fill("Admin@123456")
            page.locator("#login-submit-btn").click()
            page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

            # Mở /report-runs
            page.goto(f"{base_url}/report-runs", wait_until="networkidle")
            page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm").first.wait_for(
                state="visible", timeout=15000
            )

            # 1. Kiểm tra đã bỏ subtitle và kiểm tra không tràn trang
            expect(page.get_by_text("Admin thấy tất cả; người dùng thường chỉ thấy run của mình.")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")

            # 2. FAB góc phải dưới, toolbar mặc định ẩn
            fab = page.locator("#rruns-sv-fab")
            toolbar = page.locator("#rruns-sv-toolbar")
            fab.wait_for(state="visible", timeout=10000)
            expect(toolbar).to_be_hidden()
            fab_box = fab.bounding_box()
            assert fab_box is not None and fab_box["x"] > 1300 and fab_box["y"] > 800, f"FAB sai vị trí: {fab_box}"
            assert fab_box["width"] <= 40 and fab_box["height"] <= 40, f"FAB phải giữ kích thước 38px: {fab_box}"
            if shot_dir:
                page.screenshot(path=str(Path(shot_dir) / "report_runs_fab_closed.png"))

            # 3. Nhấn FAB -> hiện thanh toolbar đứng bo tròn 2 đầu ngay phía trên FAB
            fab.click()
            toolbar.wait_for(state="visible", timeout=5000)
            expect(fab).to_have_attribute("aria-expanded", "true")
            tb_box = toolbar.bounding_box()
            assert tb_box is not None and tb_box["height"] > tb_box["width"]
            assert tb_box["y"] + tb_box["height"] <= fab_box["y"] + 2
            tb_radius = toolbar.evaluate("el => parseFloat(getComputedStyle(el).borderTopLeftRadius)")
            assert tb_radius >= 20, f"Toolbar chưa bo tròn 2 đầu: borderRadius={tb_radius}"
            assert _measure_raf_ms(page) < 1500

            # 4. Hover toàn bộ 7 nút icon kiểm tra hiện đúng Tooltip tên chức năng
            _expect_tooltip_on_hover(page, "#rruns-view-select-picker", "Chọn Template/View")
            _expect_tooltip_on_hover(page, "#rruns-btn-save-view", "Lưu vị trí cột")
            _expect_tooltip_on_hover(page, "#rruns-btn-save-as-view", "Lưu thành View mới...")
            _expect_tooltip_on_hover(page, "#rruns-btn-set-default", "Đặt mặc định")
            _expect_tooltip_on_hover(page, "#rruns-btn-reset-default", "Khôi phục gốc")
            _expect_tooltip_on_hover(page, "#rruns-btn-delete-view", "Xóa View")
            _expect_tooltip_on_hover(page, "#rruns-ext-cols-btn", "Ẩn/hiện cột (11/11)")
            if shot_dir:
                page.screenshot(path=str(Path(shot_dir) / "report_runs_toolbar_open_hover.png"))

            # Nút Ẩn/hiện cột chỉ hiện 1 icon (không có chữ hiển thị)
            ext_btn = page.locator("#rruns-ext-cols-btn")
            expect(ext_btn).to_have_text("")

            # 5. Bấm Ẩn/hiện cột -> ẩn cột 'Nhóm' -> tooltip cập nhật 10/11
            ext_btn.click()
            col_menu = page.locator("#rh-dff-ext-col-picker-menu")
            col_menu.wait_for(state="visible", timeout=5000)
            col_box = col_menu.bounding_box()
            assert col_box is not None and 0 <= col_box["y"] and col_box["y"] + col_box["height"] <= 900
            page.locator("#rh-dff-ext-col-picker-menu input[data-col-field='category']").uncheck()
            expect(page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm")).to_have_count(
                0, timeout=10000
            )
            expect(ext_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (10/11)")
            page.keyboard.press("Escape")
            expect(col_menu).to_have_count(0)

            # 6. Lưu thành View mới -> 'View Gọn'
            page.locator("#rruns-btn-save-as-view").click()
            page.locator("#rruns-new-view-name").wait_for(state="visible", timeout=5000)
            page.locator("#rruns-new-view-name").fill("View Gọn")
            page.locator("#rruns-confirm-save-view-btn").click()
            expect(page.locator("#rruns-new-view-name")).to_be_hidden(timeout=5000)
            assert _measure_raf_ms(page) < 1500

            # 7. Mở menu chọn View bằng nút icon -> thấy 'View Gọn' đang active, chuyển về Mặc định
            page.locator("#rruns-view-select-picker").click()
            view_menu = page.locator("#rh-sv-view-picker-menu")
            view_menu.wait_for(state="visible", timeout=5000)
            vm_box = view_menu.bounding_box()
            assert vm_box is not None and 0 <= vm_box["y"] and vm_box["y"] + vm_box["height"] <= 900
            expect(view_menu.locator(".rh-sv-view-menu-item.is-active")).to_contain_text("View Gọn")
            if shot_dir:
                page.screenshot(path=str(Path(shot_dir) / "report_runs_view_menu_open.png"))

            view_menu.locator("button[data-sv-view-id='default']").click()
            expect(view_menu).to_have_count(0)
            page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm").first.wait_for(
                state="visible", timeout=10000
            )
            expect(ext_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (11/11)")

            # Chuyển lại 'View Gọn' từ menu icon -> cột 'Nhóm' ẩn lại
            page.locator("#rruns-view-select-picker").click()
            view_menu.wait_for(state="visible", timeout=5000)
            view_menu.locator(".rh-sv-view-menu-item").filter(has_text="View Gọn").click()
            expect(page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm")).to_have_count(
                0, timeout=10000
            )
            expect(ext_btn).to_have_attribute("aria-label", "Ẩn/hiện cột (10/11)")

            # 8. Đặt mặc định, Lưu vị trí cột, Khôi phục gốc, Xóa View
            page.locator("#rruns-btn-set-default").click()
            page.locator("#rruns-btn-save-view").click()
            page.locator("#rruns-btn-reset-default").click()
            page.locator("#report-runs-grid .tabulator-col-title").filter(has_text="Nhóm").first.wait_for(
                state="visible", timeout=10000
            )
            page.locator("#rruns-btn-delete-view").click()
            page.locator("#rruns-confirm-delete-view-btn").wait_for(state="visible", timeout=5000)
            page.locator("#rruns-confirm-delete-view-btn").click()
            expect(page.locator("#rruns-confirm-delete-view-btn")).to_be_hidden(timeout=5000)
            assert _measure_raf_ms(page) < 1500

            # 9. Kiểm tra Dark mode & 1366x768 không tràn ngang
            page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if shot_dir:
                page.screenshot(path=str(Path(shot_dir) / "report_runs_toolbar_dark.png"))
            page.evaluate("document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")

            # Nhấn ra ngoài toolbar (vùng bảng) -> tự động đóng toolbar
            page.locator("#report-runs-grid").click(position={"x": 200, "y": 200})
            expect(toolbar).to_be_hidden()
            expect(fab).to_have_attribute("aria-expanded", "false")

            # Mở lại rồi nhấn FAB -> đóng toolbar
            fab.click()
            toolbar.wait_for(state="visible", timeout=5000)
            fab.click()
            expect(toolbar).to_be_hidden()
            expect(fab).to_have_attribute("aria-expanded", "false")

            # Viewport 1366x768
            page.set_viewport_size({"width": 1366, "height": 768})
            fab.click()
            toolbar.wait_for(state="visible", timeout=5000)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")
            fab.click()
            expect(toolbar).to_be_hidden()

            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        server_log_file.close()

    assert not console_errors, f"Lỗi console JS: {console_errors}"
    assert not http_5xx, f"Lỗi HTTP 5xx: {http_5xx}"
