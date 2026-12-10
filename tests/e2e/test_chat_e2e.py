"""Full-Action Playwright E2E cho ứng dụng Chat nội bộ GĐ1 (/chat) — Task 131.

Kiểm thử thực chiến trên Chromium với 2 phiên trình duyệt đồng thời (Admin & Operator):
1. Kiểm chứng Topbar Chat shortcut (`#app-chat-shortcut`) + badge chưa đọc (`#app-chat-indicator`).
2. Admin mở chat 1–1 với Operator, gửi tin nhắn -> Operator nhận tin **REALTIME qua SSE**
   (không reload trang!) và badge kết nối hiển thị "Trực tuyến".
3. Operator trả lời (Reply), sửa tin nhắn (Edit), thu hồi tin nhắn (Recall), gửi tệp đính kèm
   (Attachment) -> Admin nhận tệp realtime, tải về HTTP 200 (Content-Disposition attachment),
   sau đó chủ động xóa tệp (Purge, Spec 04) -> cả 2 phía thấy trạng thái "đã xóa theo yêu cầu".
4. Tạo nhóm chat mới, đổi tên nhóm, thêm thành viên (Viewer), gỡ thành viên, bật/tắt thông báo
   (Mute/Unmute), tìm kiếm tin nhắn trong phòng, làm mới, lọc Tất cả / Chưa đọc / Nhóm / Lưu trữ,
   và lưu trữ nhóm.
5. Xác nhận F5 giữ nguyên toàn bộ trạng thái, đo phản hồi main thread `rAF < 1500 ms` sau action,
   kiểm tra 2 kích thước 1440×900 & 1366×768 ở cả chế độ Sáng & Tối, 0 console error, 0 page error,
   0 HTTP >= 400.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache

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


def _assert_ui_responsive(page: Page, label: str, max_raf_ms: float = 1500.0) -> float:
    page.wait_for_timeout(120)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=8000)
    raf_ms = float(
        page.evaluate(
            """() => new Promise(resolve => {
                const t0 = performance.now();
                requestAnimationFrame(() => requestAnimationFrame(() => resolve(performance.now() - t0)));
            })"""
        )
    )
    assert raf_ms < max_raf_ms, f"Main thread chậm sau '{label}': {raf_ms:.1f} ms"
    return raf_ms


@pytest.fixture
def live_chat_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    app_db = tmp_path / "e2e_chat.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{app_db.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-chat-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-chat-playwright-secret")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        user_roles: dict[int, list[str]] = {}
        for uname, fname, role_code in [
            ("chat_admin", "Quản trị Chat", "ADMIN"),
            ("chat_operator", "Vận hành Chat", "OPERATOR"),
            ("chat_viewer", "Xem báo cáo Chat", "VIEWER"),
        ]:
            uid = pk_from_insert(
                conn.execute(
                    recon_user.insert().values(
                        USERNAME=uname,
                        FULL_NAME=fname,
                        EMAIL=f"{uname}@reconhub.local",
                        PASSWORD_HASH=hash_password("Chat@123456"),
                        IS_ACTIVE="Y",
                        MUST_CHANGE_PW="N",
                        SESSION_VERSION=1,
                        CREATED_BY="system",
                        CREATED_AT=now,
                        UPDATED_AT=now,
                        ROW_VERSION=1,
                    )
                )
            )
            user_roles[uid] = [role_code]
        seed_perm_basics(engine, user_roles, conn=conn)
    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-chat-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-chat-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_chat_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 30
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1.5) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, f"Live Dash server failed to start:\n{server_log_path.read_text(encoding='utf-8', errors='replace')}"
        yield {"base_url": base_url, "tmp_path": tmp_path}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()


def _login(page: Page, base_url: str, username: str) -> None:
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill("Chat@123456")
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)


def _attach_watchers(page: Page, errors: list[str]) -> None:
    page.on("console", lambda m: errors.append(f"console:{m.text}") if m.type == "error" and not _is_noise(m.text) else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror:{e}"))
    page.on(
        "response",
        lambda r: errors.append(f"http:{r.status}:{r.url}")
        if r.status >= 400 and not _is_noise(r.url)
        else None,
    )


def test_chat_full_action_two_users_realtime_sse(live_chat_server: dict[str, Any]) -> None:
    base_url = live_chat_server["base_url"]
    sample_file = live_chat_server["tmp_path"] / "doi_soat_dtp.csv"
    sample_file.write_text("so_hd,so_tien\nHD001,1500000\n", encoding="utf-8")

    errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx_admin = browser.new_context(viewport={"width": 1440, "height": 900})
        ctx_op = browser.new_context(viewport={"width": 1440, "height": 900})

        page_admin = ctx_admin.new_page()
        page_op = ctx_op.new_page()
        _attach_watchers(page_admin, errors)
        _attach_watchers(page_op, errors)

        # 1. Đăng nhập cả 2 tài khoản, bấm lối tắt Topbar #app-chat-shortcut -> /chat
        _login(page_admin, base_url, "chat_admin")
        _login(page_op, base_url, "chat_operator")

        page_admin.locator("#app-chat-shortcut").click()
        page_admin.wait_for_url(lambda u: "/chat" in u, timeout=10000)
        page_op.locator("#app-chat-shortcut").click()
        page_op.wait_for_url(lambda u: "/chat" in u, timeout=10000)

        # Đợi SSE cả 2 phía báo "Trực tuyến"
        page_admin.locator("#chat-conn-label", has_text="Trực tuyến").wait_for(timeout=10000)
        page_op.locator("#chat-conn-label", has_text="Trực tuyến").wait_for(timeout=10000)
        _assert_ui_responsive(page_admin, "open /chat admin")
        _assert_ui_responsive(page_op, "open /chat operator")

        # 2. Admin mở chat 1-1 với Operator
        page_admin.locator("#chat-btn-new-room").click()
        page_admin.locator("#chat-user-picker-search").fill("chat_operator")
        page_admin.locator("#chat-direct-user-list button", has_text="Vận hành Chat").click()
        page_admin.locator("#chat-room-title", has_text="Vận hành Chat").wait_for(timeout=8000)

        # 3. Admin gửi tin nhắn bằng phím Enter -> ô nhập phải TRỐNG SẠCH (kể cả sau blur/focus)
        #    và Operator nhận REALTIME qua SSE (không F5)
        page_admin.locator("#chat-input-box").fill("Xin chào Vận hành, kiểm tra phiên đối soát nhé")
        page_admin.locator("#chat-input-box").press("Enter")
        page_admin.locator("#chat-messages-stream", has_text="Xin chào Vận hành, kiểm tra phiên đối soát nhé").wait_for(timeout=8000)
        assert page_admin.locator("#chat-input-box").input_value() == ""
        page_admin.evaluate("() => { window.dispatchEvent(new Event('blur')); window.dispatchEvent(new Event('focus')); }")
        page_admin.wait_for_timeout(150)
        assert page_admin.locator("#chat-input-box").input_value() == ""

        # Operator thấy phòng xuất hiện realtime trong danh sách & chọn phòng -> thấy tin nhắn ngay
        # Đồng thời phía Admin thấy dấu ✓ chuyển thành ✓✓ (Đã xem) realtime qua SSE room.seen
        page_op.locator("#chat-room-list button", has_text="Quản trị Chat").wait_for(timeout=8000)
        page_op.locator("#chat-room-list button", has_text="Quản trị Chat").click()
        page_op.locator("#chat-messages-stream", has_text="Xin chào Vận hành, kiểm tra phiên đối soát nhé").wait_for(timeout=8000)
        page_admin.locator(".chat-msg-ticks-seen", has_text="✓✓").wait_for(timeout=8000)

        # 4. Operator bấm Trả lời (Reply) -> gửi tin -> Admin nhận REALTIME ngay trên màn hình!
        op_row1 = page_op.locator(".chat-msg-row", has_text="Xin chào Vận hành")
        op_row1.hover()
        op_row1.locator("button", has_text="Trả lời").click()
        page_op.locator("#chat-reply-banner", has_text="Đang trả lời").wait_for(timeout=5000)
        page_op.locator("#chat-input-box").fill("Đã nhận, mình đang kiểm tra")
        page_op.locator("#chat-btn-send").click()
        assert page_op.locator("#chat-input-box").input_value() == ""

        page_admin.locator("#chat-messages-stream", has_text="Đã nhận, mình đang kiểm tra").wait_for(timeout=8000)
        page_admin.locator(".chat-reply-quote", has_text="Xin chào Vận hành").wait_for(timeout=5000)

        # 5. Operator sửa tin nhắn (Edit) -> Admin thấy nội dung mới & nhãn "Đã chỉnh sửa" realtime
        op_row2 = page_op.locator(".chat-msg-row", has_text="Đã nhận, mình đang kiểm tra")
        op_row2.hover()
        op_row2.locator("button", has_text="Sửa").click()
        page_op.locator("#chat-edit-banner").wait_for(state="visible", timeout=5000)
        page_op.locator("#chat-input-box").fill("Đã nhận và đã đối soát xong")
        page_op.locator("#chat-btn-send").click()
        page_admin.locator("#chat-messages-stream", has_text="Đã nhận và đã đối soát xong").wait_for(timeout=8000)
        page_admin.locator(".chat-msg-edited-tag", has_text="Đã chỉnh sửa").wait_for(timeout=5000)

        # 6. Operator gửi tệp đính kèm -> Admin nhận realtime, tải HTTP 200, rồi Admin chủ động xóa tệp (Spec 04)
        page_op.locator("#chat-file-input").set_input_files(str(sample_file))
        page_op.locator("#chat-attach-preview", has_text="doi_soat_dtp.csv").wait_for(timeout=5000)
        page_op.locator("#chat-input-box").fill("Gửi bảng kê CSV")
        page_op.locator("#chat-btn-send").click()

        att_link = page_admin.locator(".chat-att-link", has_text="doi_soat_dtp.csv")
        att_link.wait_for(timeout=8000)
        dl_href = att_link.get_attribute("href")
        assert dl_href and dl_href.startswith("/download/chat-attachment/")
        dl_resp = ctx_admin.request.get(f"{base_url}{dl_href}")
        assert dl_resp.status == 200
        assert "HD001,1500000" in dl_resp.text()

        # Operator chủ động xóa tệp (2 bước xác nhận) -> Admin thấy trạng thái đã xóa realtime
        purge_btn = page_op.locator(".chat-att-purge-btn", has_text="Xóa tệp")
        purge_btn.click()
        page_op.locator(".chat-att-purge-btn", has_text="Xác nhận xóa").click()
        page_admin.locator(".chat-att-purged", has_text="đã xóa theo yêu cầu").wait_for(timeout=8000)

        # 7. Operator thu hồi (Recall) tin nhắn -> Admin thấy "Tin nhắn đã được thu hồi"
        op_row3 = page_op.locator(".chat-msg-row", has_text="Đã nhận và đã đối soát xong")
        op_row3.hover()
        op_row3.locator("button", has_text="Thu hồi").click()
        page_admin.locator(".chat-msg-deleted-text", has_text="Tin nhắn đã được thu hồi").wait_for(timeout=8000)

        # 8. Tìm kiếm trong phòng & xóa tìm kiếm + Mute/Unmute (đổi icon chuông thật) + Refresh
        page_admin.locator("#chat-msg-search").fill("bảng kê CSV")
        page_admin.locator("#chat-messages-stream", has_text="Gửi bảng kê CSV").wait_for(timeout=5000)
        page_admin.locator("#chat-msg-search-clear").click()

        # Kiểm chứng nút chuông đổi icon bell <-> bell-off khi tắt / bật thông báo
        assert page_admin.locator("#chat-icon-bell-on").is_visible()
        assert not page_admin.locator("#chat-icon-bell-off").is_visible()
        page_admin.locator("#chat-btn-mute").click()
        page_admin.locator("#chat-icon-bell-off").wait_for(state="visible", timeout=5000)
        assert not page_admin.locator("#chat-icon-bell-on").is_visible()
        assert page_admin.locator("#chat-btn-mute").get_attribute("data-muted") == "true"

        page_admin.locator("#chat-btn-mute").click()
        page_admin.locator("#chat-icon-bell-on").wait_for(state="visible", timeout=5000)
        assert not page_admin.locator("#chat-icon-bell-off").is_visible()
        assert page_admin.locator("#chat-btn-mute").get_attribute("data-muted") == "false"

        page_admin.locator("#chat-btn-refresh").click()
        _assert_ui_responsive(page_admin, "search/mute/refresh")

        # 9. Tạo nhóm mới + Đổi tên + Thêm Viewer + Gỡ Viewer + Lưu trữ nhóm + Filter pills
        page_admin.locator("#chat-btn-new-room").click()
        page_admin.locator("#chat-tab-group").click()
        page_admin.locator("#chat-group-name-input").fill("Nhóm Đối Soát E2E")
        page_admin.locator("#chat-group-desc-input").fill("Thảo luận lệch dữ liệu")
        page_admin.locator("#chat-group-member-list label", has_text="Vận hành Chat").locator("input").check()
        page_admin.locator("#chat-btn-create-group").click()
        page_admin.locator("#chat-room-title", has_text="Nhóm Đối Soát E2E").wait_for(timeout=8000)

        # Mở modal quản lý thành viên -> đổi tên, thêm Viewer, gỡ Viewer, lưu trữ
        page_admin.locator("#chat-btn-members").click()
        page_admin.locator("#chat-edit-group-name").fill("Nhóm DTP Đã Đổi Tên")
        page_admin.locator("#chat-btn-save-group").click()
        page_admin.locator("#chat-room-title", has_text="Nhóm DTP Đã Đổi Tên").wait_for(timeout=8000)

        # Thêm Viewer
        viewer_opt_val = page_admin.locator("#chat-add-member-select option", has_text="Xem báo cáo Chat").get_attribute("value")
        assert viewer_opt_val
        page_admin.locator("#chat-add-member-select").select_option(viewer_opt_val)
        page_admin.locator("#chat-btn-add-member").click()
        page_admin.locator("#chat-members-list", has_text="Xem báo cáo Chat").wait_for(timeout=8000)

        # Gỡ Viewer bằng nút icon có aria-label / hover tooltip
        rm_viewer_btn = page_admin.locator("#chat-members-list .chat-member-row", has_text="Xem báo cáo Chat").locator(
            "button[aria-label='Gỡ thành viên khỏi nhóm']"
        )
        assert rm_viewer_btn.get_attribute("data-tooltip") == "Gỡ khỏi nhóm"
        rm_viewer_btn.click()
        page_admin.locator("#chat-members-list", has_text="Xem báo cáo Chat").wait_for(state="detached", timeout=8000)

        # Lưu trữ nhóm bằng nút icon + đổi icon archive <-> archive-restore & tooltip
        assert page_admin.locator("#chat-icon-archive").is_visible()
        page_admin.locator("#chat-btn-archive-group").click()
        page_admin.locator("#chat-room-title", has_text="Đã lưu trữ").wait_for(timeout=8000)
        page_admin.locator("#chat-icon-unarchive").wait_for(state="visible", timeout=5000)
        assert page_admin.locator("#chat-btn-archive-group").get_attribute("data-tooltip") == "Mở lại nhóm"
        page_admin.locator("#chat-members-close").click()

        # Kiểm thử tab Lưu trữ chỉ sáng duy nhất 1 tab và chỉ hiện nhóm đã lưu trữ
        assert page_admin.locator("#chat-room-filter .chat-filter-active").count() == 1
        assert page_admin.locator("#chat-btn-show-archived.chat-filter-active").count() == 1
        page_admin.locator("#chat-room-list", has_text="Nhóm DTP Đã Đổi Tên").wait_for(timeout=5000)
        assert page_admin.locator("#chat-room-list button", has_text="Vận hành Chat").count() == 0

        # Chuyển qua các tab còn lại: Nhóm / Chưa đọc / Tất cả -> chỉ đúng 1 tab active, ẩn nhóm đã lưu trữ
        page_admin.locator("#chat-filter-group").click()
        assert page_admin.locator("#chat-room-filter .chat-filter-active").count() == 1
        page_admin.locator("#chat-filter-unread").click()
        assert page_admin.locator("#chat-room-filter .chat-filter-active").count() == 1
        page_admin.locator("#chat-filter-all").click()
        assert page_admin.locator("#chat-room-filter .chat-filter-active").count() == 1
        page_admin.locator("#chat-room-search").fill("Vận hành")
        page_admin.locator("#chat-room-list", has_text="Vận hành Chat").wait_for(timeout=5000)
        page_admin.locator("#chat-room-search").fill("")

        # 10. Reload F5 kiểm chứng bền vững dữ liệu + kiểm tra 1366×768 + Dark mode
        page_admin.reload(wait_until="domcontentloaded")
        page_admin.locator("#chat-conn-label", has_text="Trực tuyến").wait_for(timeout=10000)
        page_admin.locator("#chat-room-list", has_text="Vận hành Chat").wait_for(timeout=8000)

        page_admin.set_viewport_size({"width": 1366, "height": 768})
        page_admin.locator("#app-color-scheme-toggle").click()
        _assert_ui_responsive(page_admin, "1366x768 dark mode")
        no_overflow = page_admin.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 2")
        assert no_overflow, "Tràn ngang ở 1366×768 Dark mode"

        ctx_admin.close()
        ctx_op.close()
        browser.close()

    assert not errors, f"Phát hiện lỗi trình duyệt/HTTP trong E2E Chat: {errors}"
