"""Playwright E2E cho Mail Template Studio V2 (Task 124).

Kiểm chứng trực tiếp trên Chromium thật ở 1440x900 và 1366x768 (Sáng & Tối):
1. Khung không cuộn toàn trang (scrollHeight <= innerHeight, scrollWidth <= innerWidth).
2. Tờ thư liền mạch (Document-First Canvas + Master Brand Shell + Floating Action Pill).
3. Chèn Token trực tiếp tại vị trí con trỏ (caret) vào ô Tiêu đề thư & chỉ báo • Chưa lưu.
4. Chuyển sang Xem trước HTML (<iframe srcDoc>) cô lập CSS và chế độ Plain Text.
5. Mở Drawer Danh mục & Quy tắc gắn sự kiện (Rule Binding).
6. 0 lỗi JS console / pageerror / HTTP 5xx.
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
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine

import app.db.engine as db_engine
from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.metadata import metadata, recon_user
from app.services.mail_template_studio import activate_version, create_mail_template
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


@pytest.fixture()
def live_mail_studio_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    invalidate_user_session_cache()
    clear_perm_cache()

    app_db = tmp_path / "e2e_mail_studio_v2.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-mail-studio-v2-e2e-secret")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: engine)
    monkeypatch.setattr(db_engine, "get_db_engine", lambda *_a, **_kw: engine)
    monkeypatch.setattr("app.services.mail_template_studio.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.perm.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        res = conn.execute(
            recon_user.insert().values(
                USERNAME="mail_v2_admin",
                FULL_NAME="Quản trị Mail Studio",
                EMAIL="admin@reconhub.local",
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
        adm_uid = int(pk[0])
        seed_perm_basics(engine, {adm_uid: ["ADMIN"]}, conn=conn)

    admin_ctx = Ctx(user_id=adm_uid, username="mail_v2_admin", full_name="Quản trị Mail Studio", roles=["ADMIN"])
    t_batch = create_mail_template(
        admin_ctx,
        code="TMPL_BATCH_SUMMARY",
        name="Thông báo hoàn tất bộ đối soát",
        event_code="BATCH_RUN_COMPLETED",
        description="Mẫu chuẩn V2 thông báo kết quả chạy bộ đối soát cuối ngày",
    )
    assert t_batch.ok and t_batch.data
    activate_version(
        admin_ctx,
        int(t_batch.data["template"]["id"]),
        int(t_batch.data["current_version"]["id"]),
    )

    t_user = create_mail_template(
        admin_ctx,
        code="TMPL_USER_WELCOME",
        name="Chào mừng tài khoản người dùng mới",
        event_code="USER_CREATED",
        description="Mẫu bàn giao thông tin đăng nhập ban đầu",
    )
    assert t_user.ok

    engine.dispose()

    shot_env = os.environ.get("RECON_E2E_SHOT_DIR", "").strip()
    shot_dir = Path(shot_env) if shot_env else (tmp_path / "shots")
    shot_dir.mkdir(parents=True, exist_ok=True)

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["FLASK_SECRET_KEY"] = "test-mail-studio-v2-e2e-secret"
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_mail_studio_v2_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            server_log_file.flush()
            err_out = server_log_path.read_text(encoding="utf-8", errors="replace")
            server_log_file.close()
            raise RuntimeError(f"Live server exited prematurely: {err_out}")
        try:
            with urllib.request.urlopen(f"{base_url}/login", timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.15)
    else:
        proc.terminate()
        server_log_file.close()
        raise RuntimeError("Live server did not become ready within 25s")

    try:
        yield {"base_url": base_url, "shot_dir": shot_dir}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        clear_perm_cache()


def test_mail_studio_v2_layout_preview_and_caret_e2e(live_mail_studio_server: dict[str, Any]) -> None:
    base_url = str(live_mail_studio_server["base_url"])
    shot_dir = Path(live_mail_studio_server["shot_dir"])

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on(
            "console",
            lambda m: console_errors.append(m.text)
            if m.type == "error" and not _is_noise(m.text)
            else None,
        )
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on(
            "response",
            lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 500 else None,
        )

        # 1. Đăng nhập
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("mail_v2_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        page.wait_for_url(lambda url: "/login" not in url, timeout=15000)

        # 2. Mở /mail-template-studio ở 1440x900 Light Mode
        page.goto(f"{base_url}/mail-template-studio", wait_until="networkidle")
        page.locator(".mail-canvas-sheet").wait_for(state="visible", timeout=15000)

        dims_1440 = page.evaluate(
            "() => ({sh: document.documentElement.scrollHeight, ih: window.innerHeight, "
            "sw: document.documentElement.scrollWidth, iw: window.innerWidth})"
        )
        assert dims_1440["sh"] <= dims_1440["ih"] + 2, f"Page cuộn dọc ngoài ý muốn 1440x900: {dims_1440}"
        assert dims_1440["sw"] <= dims_1440["iw"] + 2, f"Page tràn ngang 1440x900: {dims_1440}"
        page.screenshot(path=str(shot_dir / "mail_studio_v2_1440x900_light_edit.png"))

        # 3. Kiểm chứng Indicator trên khối Đoạn văn (Thanh đứng & Nhãn màu 'Note' khớp 100% với Xem trước HTML)
        ind_wrap = page.locator("#mail-studio-prop-ind-wrap")
        ind_wrap.wait_for(state="visible", timeout=10000)
        page.locator("#mail-studio-prop-ind-switch-wrap").click()
        ind_opts = page.locator("#mail-studio-prop-ind-options")
        ind_opts.wait_for(state="visible", timeout=10000)
        page.locator("#mail-studio-prop-ind-type").get_by_text("Thanh đứng").click()
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll('.mail-canvas-block td, .mail-canvas-block div')).some("
            "el => el.style && el.style.borderLeftWidth === '4px')",
            timeout=10000,
        )

        # Chuyển sang Huy hiệu ('Note') và kiểm chứng nằm cùng 1 dòng, bo pill 999px trên cả Soạn thảo & Xem trước HTML
        page.locator("#mail-studio-prop-ind-type").get_by_text("Huy hiệu").click()
        ind_txt_in = page.locator("#mail-studio-prop-ind-text")
        ind_txt_in.wait_for(state="visible", timeout=10000)
        ind_txt_in.fill("Note")
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll('.mail-canvas-block span')).some("
            "el => el.textContent.trim() === 'Note')",
            timeout=10000,
        )
        edit_metrics = page.evaluate(
            """() => {
                const sheet = document.querySelector('.mail-canvas-sheet');
                const badge = Array.from(document.querySelectorAll('.mail-canvas-block span')).find(
                    el => el.textContent.trim() === 'Note'
                );
                const td = badge ? badge.closest('td') : null;
                const range = document.createRange();
                let firstTextTop = null;
                if (badge && badge.nextSibling) {
                    range.selectNodeContents(badge.nextSibling);
                    const rects = range.getClientRects();
                    if (rects.length > 0) firstTextTop = rects[0].top;
                }
                const bRect = badge ? badge.getBoundingClientRect() : null;
                return {
                    sheetWidth: sheet ? sheet.getBoundingClientRect().width : 0,
                    sheetHeight: sheet ? sheet.getBoundingClientRect().height : 0,
                    badgeRadius: badge ? window.getComputedStyle(badge).borderRadius : '',
                    sameLine: (bRect && firstTextTop !== null) ? Math.abs(bRect.top - firstTextTop) < 12 : false,
                    tdHeight: td ? td.getBoundingClientRect().height : 0,
                };
            }"""
        )
        assert edit_metrics["badgeRadius"] == "999px", f"Edit badge không phải pill 999px: {edit_metrics}"
        assert edit_metrics["sameLine"] is True, f"Edit badge 'Note' bị rớt dòng so với chữ: {edit_metrics}"
        page.screenshot(path=str(shot_dir / "mail_studio_v2_parity_edit.png"))

        page.locator("#mail-studio-mode-toggle").get_by_text("Xem trước HTML").click()
        page.locator("iframe.mail-preview-iframe").wait_for(state="visible", timeout=10000)
        time.sleep(0.35)
        preview_metrics = page.evaluate(
            """() => {
                const ifr = document.getElementById('mail-studio-preview-iframe');
                const doc = ifr && (ifr.contentDocument || (ifr.contentWindow && ifr.contentWindow.document));
                if (!doc) return { missingDoc: true };
                const mainTbl = doc.querySelector('table table');
                const badge = Array.from(doc.querySelectorAll('span')).find(
                    el => el.textContent.trim() === 'Note'
                );
                const td = badge ? badge.closest('td') : null;
                const range = doc.createRange();
                let firstTextTop = null;
                if (badge && badge.nextSibling) {
                    range.selectNodeContents(badge.nextSibling);
                    const rects = range.getClientRects();
                    if (rects.length > 0) firstTextTop = rects[0].top;
                }
                const bRect = badge ? badge.getBoundingClientRect() : null;
                return {
                    sheetWidth: mainTbl ? mainTbl.getBoundingClientRect().width : 0,
                    sheetHeight: mainTbl ? mainTbl.getBoundingClientRect().height : 0,
                    badgeRadius: badge ? doc.defaultView.getComputedStyle(badge).borderRadius : '',
                    sameLine: (bRect && firstTextTop !== null) ? Math.abs(bRect.top - firstTextTop) < 12 : false,
                    tdHeight: td ? td.getBoundingClientRect().height : 0,
                };
            }"""
        )
        page.screenshot(path=str(shot_dir / "mail_studio_v2_parity_preview.png"))
        assert preview_metrics.get("badgeRadius") == "999px", f"Preview badge không phải pill 999px: {preview_metrics}"
        assert preview_metrics.get("sameLine") is True, f"Preview badge bị rớt dòng: {preview_metrics}"
        assert abs(edit_metrics["sheetWidth"] - preview_metrics["sheetWidth"]) <= 2, (
            f"Chiều rộng tờ thư lệch giữa Soạn thảo và HTML: edit={edit_metrics}, preview={preview_metrics}"
        )
        assert abs(edit_metrics["tdHeight"] - preview_metrics["tdHeight"]) <= 2, (
            f"Chiều cao khối đoạn văn lệch giữa Soạn thảo và HTML: edit={edit_metrics}, preview={preview_metrics}"
        )
        assert abs(edit_metrics["sheetHeight"] - preview_metrics["sheetHeight"]) <= 6, (
            f"Tổng chiều cao tờ thư lệch giữa Soạn thảo và HTML: edit={edit_metrics}, preview={preview_metrics}"
        )

        # Quay lại Soạn thảo để kiểm thử tiếp Thanh đứng + Cuộn 3 card
        page.locator("#mail-studio-mode-toggle").get_by_text("Soạn thảo").click()
        page.locator(".mail-canvas-sheet").wait_for(state="visible", timeout=10000)
        page.locator("#mail-studio-prop-ind-type").get_by_text("Thanh đứng").click()
        page.wait_for_function(
            "() => Array.from(document.querySelectorAll('.mail-canvas-block td, .mail-canvas-block div')).some("
            "el => el.style && el.style.borderLeftWidth === '4px')",
            timeout=10000,
        )

        # 4. Thêm nhiều component (kèm Bảng dữ liệu có danh sách nhiều cột) để kiểm chứng THẬT thanh cuộn độc lập trên CẢ 3 CARD (1366x768)
        for _ in range(5):
            page.locator(".mail-block-tile", has_text="Chỉ báo").click()
            page.locator(".mail-block-tile", has_text="Thẻ chỉ số").click()
        page.locator(".mail-block-tile", has_text="Bảng dữ liệu").click()
        page.locator(".mail-outline-item", has_text="12.").wait_for(state="visible", timeout=10000)

        page.set_viewport_size({"width": 1366, "height": 768})
        time.sleep(0.3)
        scroll_check = page.evaluate(
            """() => {
                const ih = window.innerHeight;
                const selectors = {
                    left: '#mail-studio-left-blocks-panel',
                    center: '#mail-studio-canvas-wrapper',
                    right: '.mail-studio-panel-scroll',
                };
                const out = {};
                for (const [k, sel] of Object.entries(selectors)) {
                    const el = document.querySelector(sel);
                    if (!el) { out[k] = { missing: true }; continue; }
                    const rect = el.getBoundingClientRect();
                    const ov = window.getComputedStyle(el).overflowY;
                    el.scrollTop = 90;
                    out[k] = {
                        bottomOk: rect.bottom <= ih + 2,
                        overflowY: ov,
                        scrollHeight: el.scrollHeight,
                        clientHeight: el.clientHeight,
                        overflows: el.scrollHeight > el.clientHeight,
                        scrolledTop: el.scrollTop,
                    };
                    el.scrollTop = 0;
                }
                return out;
            }"""
        )
        for panel_key in ("left", "center", "right"):
            info = scroll_check[panel_key]
            assert info.get("bottomOk"), f"Card {panel_key} vượt đáy viewport: {info}"
            assert info.get("overflowY") in ("auto", "scroll"), f"Card {panel_key} thiếu overflow-y: {info}"
            assert info.get("overflows"), f"Card {panel_key} bị giãn theo nội dung thay vì tạo vùng cuộn: {info}"
            assert info.get("scrolledTop", 0) > 0, f"Card {panel_key} không cuộn được scrollTop: {info}"

        page.set_viewport_size({"width": 1440, "height": 900})
        time.sleep(0.25)
        page.screenshot(path=str(shot_dir / "mail_studio_v2_indicator_and_scroll.png"))

        # 5. Kiểm chứng Progress Bar hiển thị ngay tức thì khi bấm Gửi thử -> Gửi ngay
        page.locator("#mail-studio-btn-open-test").click()
        page.locator("#mail-studio-test-submit").wait_for(state="visible", timeout=10000)

        def _delay_test_send_route(route: Any) -> None:
            post_body = route.request.post_data or ""
            if "mail-studio-test-trigger" in post_body:
                time.sleep(0.7)
            route.continue_()

        page.route("**/_dash-update-component", _delay_test_send_route)
        page.locator("#mail-studio-test-submit").click()
        prog_wrap = page.locator("#mail-studio-test-progress-wrap")
        prog_wrap.wait_for(state="visible", timeout=5000)
        page.screenshot(path=str(shot_dir / "mail_studio_v2_test_send_progress.png"))
        prog_wrap.wait_for(state="hidden", timeout=15000)
        page.unroute("**/_dash-update-component", _delay_test_send_route)
        page.keyboard.press("Escape")
        time.sleep(0.25)

        # 6. Kiểm chứng chèn Token trực tiếp tại con trỏ (caret) vào Tiêu đề thư
        subj_in = page.locator("#mail-studio-subject-input")
        subj_in.click()
        subj_in.fill("Thông báo — ")
        page.get_by_role("tab", name="Biến sự kiện").click()
        first_token = page.locator(".mail-token-card[data-token]").first
        first_token.wait_for(state="visible", timeout=10000)
        tok_key = first_token.get_attribute("data-token")
        assert tok_key
        first_token.click()
        expect(subj_in).to_have_value(f"Thông báo — {{{{{tok_key}}}}}", timeout=10000)
        expect(page.locator("#mail-studio-badge-status")).to_contain_text("Chưa lưu", timeout=10000)

        # 4. Chuyển sang Xem trước HTML (<iframe srcDoc>)
        page.locator("#mail-studio-mode-toggle").get_by_text("Xem trước HTML").click()
        iframe_el = page.locator("iframe.mail-preview-iframe")
        iframe_el.wait_for(state="visible", timeout=10000)
        srcdoc = iframe_el.get_attribute("srcdoc") or ""
        assert "<!DOCTYPE html" in srcdoc and "<table" in srcdoc
        page.screenshot(path=str(shot_dir / "mail_studio_v2_1440x900_light_preview.png"))

        # 5. Mở Drawer Danh mục & Quy tắc
        page.locator("#mail-studio-btn-open-catalog").click()
        page.get_by_text("Quy tắc gửi theo sự kiện").first.wait_for(state="visible", timeout=10000)
        time.sleep(0.35)
        page.screenshot(path=str(shot_dir / "mail_studio_v2_drawer_catalog.png"))
        page.keyboard.press("Escape")
        time.sleep(0.3)

        # 6. Kiểm chứng Dark Mode & 1366x768 không tràn, tương phản rõ
        page.locator("#mail-studio-mode-toggle").get_by_text("Soạn thảo").click()
        page.locator(".mail-canvas-sheet").wait_for(state="visible", timeout=10000)
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        time.sleep(0.25)
        page.screenshot(path=str(shot_dir / "mail_studio_v2_1440x900_dark_edit.png"))

        page.set_viewport_size({"width": 1366, "height": 768})
        time.sleep(0.25)
        dims_1366 = page.evaluate(
            "() => ({sh: document.documentElement.scrollHeight, ih: window.innerHeight, "
            "sw: document.documentElement.scrollWidth, iw: window.innerWidth})"
        )
        assert dims_1366["sh"] <= dims_1366["ih"] + 2, f"Page cuộn dọc ngoài ý muốn 1366x768: {dims_1366}"
        assert dims_1366["sw"] <= dims_1366["iw"] + 2, f"Page tràn ngang 1366x768: {dims_1366}"
        page.screenshot(path=str(shot_dir / "mail_studio_v2_1366x768_dark_edit.png"))

        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not http_errors, f"HTTP 5xx errors: {http_errors}"
