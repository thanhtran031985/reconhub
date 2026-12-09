"""Playwright E2E cho Trình thiết kế Mapping kéo thả Field -> JSON (Task 126).

Kiểm thử trên trình duyệt Chromium thật với live Dash server và mock HTTP receiver nội bộ:
1. Mở /integrations -> Tab Outbound Webhooks -> chuyển Định dạng nội dung gửi sang CUSTOM_JSON
2. Xác nhận nút Thiết kế kéo thả JSON (#ig-out-open-mapper-btn) không bị cắt chữ, mở Modal (#wpm-modal)
3. Đổi Sự kiện mẫu (REPORT_EXPORT_READY <-> AUDIT.USER.CREATE_USER) & lọc tìm kiếm Cột trái (#wpm-source-search)
4. Bấm Preset 1-click (MS Teams Adaptive Card & ERP JSON phẳng) + Kéo thả thật (.drag_to) vào node string & raw_expr
5. Nhập JSON mẫu đối tác lồng sâu + mảng & kiểm chứng đồng bộ 2 chiều Trực quan <-> Mã JSON (API-001)
6. Kiểm chứng 3 cột cuộn dọc độc lập (UI-010) & không tràn viewport ở 1440×900 và 1366×768 (Sáng & Tối)
7. Áp dụng vào mẫu JSON -> Lưu đăng ký SUB_MAPPER_E2E -> Ping thử thật tới mock HTTP receiver & kiểm chứng 0 lỗi
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
from app.engine.catalog import invalidate_catalog_cache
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


class _MapperMockWebhookReceiver(BaseHTTPRequestHandler):
    received_events: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length)
        if self.path.startswith("/webhook/receiver"):
            self.__class__.received_events.append(
                {
                    "event": self.headers.get("X-ReconHub-Event"),
                    "signature": self.headers.get("X-ReconHub-Signature"),
                    "timestamp": self.headers.get("X-ReconHub-Timestamp"),
                    "raw_body": raw_body,
                }
            )
            resp = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        self.send_response(404)
        self.end_headers()


def _select_dmc_option(page: Page, input_selector: str, option_text: str) -> None:
    inp = page.locator(input_selector)
    if option_text in (inp.input_value() or ""):
        return
    inp.scroll_into_view_if_needed()
    inp.click()
    opts = page.locator(".mantine-Select-option:visible")
    if opts.count() == 0:
        page.wait_for_timeout(150)
        inp.press("ArrowDown")
    opt = page.locator(".mantine-Select-option:visible").filter(has_text=option_text).first
    opt.wait_for(state="visible", timeout=5000)
    opt.click()


def _set_dmc_switch(page: Page, switch_id: str, checked: bool = True) -> None:
    inp = page.locator(f"#{switch_id}")
    if inp.is_checked() == checked:
        return
    lbl = page.locator(f"label[for='{switch_id}']")
    if lbl.count() > 0:
        lbl.first.scroll_into_view_if_needed()
        lbl.first.click()
    else:
        inp.click(force=True)
    page.wait_for_function(
        f"() => document.getElementById('{switch_id}').checked === {'true' if checked else 'false'}",
        timeout=5000,
    )


def _dismiss_toasts(page: Page) -> None:
    for btn in page.locator(".mantine-Notification-closeButton:visible").all():
        try:
            btn.click(timeout=800)
        except Exception:
            pass
    page.wait_for_timeout(150)


def _assert_button_not_clipped(page: Page, button_id: str, expected_text: str, ctx_label: str) -> None:
    btn = page.locator(f"#{button_id}")
    btn.wait_for(state="visible", timeout=10000)
    btn.scroll_into_view_if_needed()
    metrics = page.evaluate(
        """(bid) => {
            const btn = document.getElementById(bid);
            if (!btn) return null;
            const lbl = btn.querySelector('.mantine-Button-label') || btn;
            const btnRect = btn.getBoundingClientRect();
            const lblRect = lbl.getBoundingClientRect();
            return {
                text: (lbl.textContent || '').trim(),
                btnSw: Math.round(btn.scrollWidth),
                btnCw: Math.round(btn.clientWidth),
                lblSw: Math.round(lbl.scrollWidth),
                lblCw: Math.round(lbl.clientWidth),
                lblFitsBtn: lblRect.right <= btnRect.right + 1 && lblRect.left >= btnRect.left - 1,
                btnWidth: Math.round(btnRect.width),
            };
        }""",
        button_id,
    )
    assert metrics is not None, f"Missing button #{button_id} ({ctx_label})"
    assert metrics["text"] == expected_text, f"Unexpected text on #{button_id} ({ctx_label}): {metrics}"
    assert metrics["btnSw"] <= metrics["btnCw"] + 1, f"Button clipped ({ctx_label}): {metrics}"
    assert metrics["lblSw"] <= metrics["lblCw"] + 1, f"Button label clipped ({ctx_label}): {metrics}"
    assert metrics["lblFitsBtn"], f"Button label overflows box ({ctx_label}): {metrics}"


def _assert_modal_and_three_col_scroll(page: Page, ctx_label: str) -> None:
    """Kiểm chứng Modal không tràn viewport và 3 cột cuộn dọc độc lập (UI-010)."""
    metrics = page.evaluate(
        """() => {
            const root = document.getElementById('wpm-modal-root');
            if (!root) return {error: 'missing #wpm-modal-root'};
            const modalContent = root.closest('.mantine-Modal-content') || root;
            const mRect = modalContent.getBoundingClientRect();
            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const colIds = ['wpm-source-tree-host', 'wpm-tree-editor-host', 'wpm-col-right-scroll'];
            const els = colIds.map((id) => document.getElementById(id));
            if (els.some((el) => !el)) {
                return {error: 'missing one of scroll columns', colIds};
            }
            for (const el of els) el.scrollTop = 0;
            const cols = {};
            for (let i = 0; i < colIds.length; i += 1) {
                const el = els[i];
                const cs = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                el.scrollTop = 120;
                const scrolled = Math.round(el.scrollTop);
                const othersZero = els.every((other, idx) => idx === i || Math.round(other.scrollTop) === 0);
                el.scrollTop = 0;
                cols[colIds[i]] = {
                    overflowY: cs.overflowY,
                    sh: Math.round(el.scrollHeight),
                    ch: Math.round(el.clientHeight),
                    scrolledTop: scrolled,
                    othersZero: othersZero,
                    bottomOk: rect.bottom <= vh + 2,
                    rightOk: rect.right <= vw + 2,
                };
            }
            return {
                vw,
                vh,
                modalRect: {
                    top: Math.round(mRect.top),
                    left: Math.round(mRect.left),
                    right: Math.round(mRect.right),
                    bottom: Math.round(mRect.bottom),
                },
                cols,
            };
        }"""
    )
    assert "error" not in metrics, f"Modal layout probe failed ({ctx_label}): {metrics}"
    m_rect = metrics["modalRect"]
    assert m_rect["bottom"] <= metrics["vh"] + 2, f"Modal overflows bottom ({ctx_label}): {metrics}"
    assert m_rect["right"] <= metrics["vw"] + 2, f"Modal overflows right ({ctx_label}): {metrics}"
    assert m_rect["top"] >= -2, f"Modal overflows top ({ctx_label}): {metrics}"
    assert m_rect["left"] >= -2, f"Modal overflows left ({ctx_label}): {metrics}"

    for col_id in ("wpm-source-tree-host", "wpm-tree-editor-host", "wpm-col-right-scroll"):
        info = metrics["cols"][col_id]
        assert info["overflowY"] in ("auto", "scroll"), f"{col_id} bad overflowY ({ctx_label}): {info}"
        assert info["sh"] > info["ch"], f"{col_id} expected inner overflow ({ctx_label}): {info}"
        assert info["scrolledTop"] > 0, f"{col_id} scrollTop did not advance ({ctx_label}): {info}"
        assert info["othersZero"], f"{col_id} scroll affected sibling columns ({ctx_label}): {info}"
        assert info["bottomOk"], f"{col_id} extends below viewport ({ctx_label}): {info}"
        assert info["rightOk"], f"{col_id} extends past right viewport ({ctx_label}): {info}"


def _read_preview_json(page: Page) -> Any:
    raw = page.locator("#wpm-live-preview-pre").inner_text()
    return json.loads(raw)


@pytest.fixture
def live_mapper_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()
    _MapperMockWebhookReceiver.received_events = []

    app_db = tmp_path / "e2e_mapper_app.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-mapper-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-mapper-playwright-secret")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        uid = pk_from_insert(
            conn.execute(
                recon_user.insert().values(
                    USERNAME="wpm_e2e_admin",
                    FULL_NAME="Webhook Mapper E2E Admin",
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
        )
        seed_perm_basics(engine, {uid: ["ADMIN", "TEMPLATE_OWNER"]}, conn=conn)
    engine.dispose()

    receiver_httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MapperMockWebhookReceiver)
    receiver_port = receiver_httpd.server_address[1]
    receiver_thread = threading.Thread(target=receiver_httpd.serve_forever, daemon=True)
    receiver_thread.start()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-mapper-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-mapper-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_mapper_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 90.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            server_log_file.flush()
            err_out = server_log_path.read_text(encoding="utf-8", errors="replace")
            server_log_file.close()
            receiver_httpd.shutdown()
            receiver_httpd.server_close()
            raise RuntimeError(f"Live test server exited prematurely ({proc.returncode}): {err_out}")
        try:
            with urllib.request.urlopen(f"{base_url}/login", timeout=1.0) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.15)
    else:
        proc.terminate()
        server_log_file.close()
        receiver_httpd.shutdown()
        receiver_httpd.server_close()
        raise RuntimeError("Live test server did not become ready within 90s")

    shot_dir_env = os.getenv("RECON_E2E_SCREENSHOT_DIR")
    shot_dir = Path(shot_dir_env) if shot_dir_env else (tmp_path / "screenshots")
    shot_dir.mkdir(parents=True, exist_ok=True)

    try:
        yield {
            "base_url": base_url,
            "receiver_url": f"http://127.0.0.1:{receiver_port}",
            "shot_dir": shot_dir,
            "server_log_path": server_log_path,
            "received_events": _MapperMockWebhookReceiver.received_events,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        receiver_httpd.shutdown()
        receiver_httpd.server_close()
        invalidate_catalog_cache()
        clear_perm_cache()


def test_webhook_payload_mapper_drag_drop_live_e2e(live_mapper_server: dict[str, Any]) -> None:
    base_url: str = live_mapper_server["base_url"]
    receiver_url: str = live_mapper_server["receiver_url"]
    shot_dir: Path = live_mapper_server["shot_dir"]
    server_log_path: Path = live_mapper_server["server_log_path"]
    received_events: list[dict[str, Any]] = live_mapper_server["received_events"]

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if (msg.type == "error" and not _is_noise(msg.text)) else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "response",
            lambda res: (
                http_errors.append(f"{res.status} {res.url}")
                if (res.status >= 400 and not _is_noise(res.url))
                else None
            ),
        )

        # ── 1. Đăng nhập Admin -> mở /integrations -> Tab Outbound Webhooks -> CUSTOM_JSON ──
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("wpm_e2e_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        try:
            page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        except Exception as exc:
            srv_log = server_log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise AssertionError(
                f"Login redirect timed out. url={page.url}, console={console_errors}, http={http_errors}, log=\n{srv_log}"
            ) from exc

        page.goto(f"{base_url}/integrations", wait_until="networkidle")
        page.wait_for_selector("#ig-page-root", timeout=15000)
        page.get_by_role("tab", name="Outbound Webhooks").click()
        page.wait_for_selector("#ig-out-code:visible", timeout=10000)

        _select_dmc_option(page, "#ig-out-payload-mode", "CUSTOM_JSON")
        page.wait_for_selector("#ig-out-payload-template:visible", timeout=5000)

        # ── 2. Kiểm tra nhãn & nút "Thiết kế kéo thả JSON" cùng 1 hàng, không cắt chữ & mở Modal ──
        _assert_button_not_clipped(page, "ig-out-open-mapper-btn", "Thiết kế kéo thả JSON", "1440x900 light")
        same_row_check = page.evaluate(
            """() => {
                const lbl = document.querySelector("#ig-out-row-payload-tpl label[for='ig-out-payload-template']");
                const btn = document.getElementById("ig-out-open-mapper-btn");
                if (!lbl || !btn) return { ok: false, reason: "missing label or button" };
                const lr = lbl.getBoundingClientRect();
                const br = btn.getBoundingClientRect();
                const midDiff = Math.abs((lr.top + lr.height / 2) - (br.top + br.height / 2));
                return { ok: midDiff <= 10 && br.left >= lr.right, midDiff };
            }"""
        )
        assert same_row_check["ok"], f"Nhãn và nút Thiết kế kéo thả JSON phải cùng 1 hàng: {same_row_check}"
        page.locator("#ig-out-open-mapper-btn").click()
        page.wait_for_selector("#wpm-modal-root:visible", timeout=10000)
        page.wait_for_selector("#wpm-source-tree-host .wpm-src-row", timeout=10000)
        page.wait_for_selector("#wpm-tree-editor-host .wpm-node-card--root", timeout=10000)

        # ── 3. Đổi Sự kiện mẫu & Tìm kiếm Cột trái ──
        _select_dmc_option(page, "#wpm-event-select", "REPORT_EXPORT_READY")
        page.wait_for_selector(
            "#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.report_code']",
            timeout=10000,
        )
        assert page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.row_count']").count() == 1
        assert (
            page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.download_path']").count() == 1
        )

        _select_dmc_option(page, "#wpm-event-select", "AUDIT.USER.CREATE_USER")
        page.wait_for_selector(
            "#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.entity']",
            timeout=10000,
        )
        assert page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.action']").count() == 1
        assert page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.actor']").count() == 1

        # Quay lại REPORT_EXPORT_READY -> tìm kiếm report_code -> xóa tìm kiếm
        _select_dmc_option(page, "#wpm-event-select", "REPORT_EXPORT_READY")
        page.wait_for_selector(
            "#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.download_path']",
            timeout=10000,
        )
        search_input = page.locator("#wpm-source-search")
        search_input.fill("report_code")
        page.wait_for_function(
            """() => {
                const host = document.getElementById('wpm-source-tree-host');
                if (!host) return false;
                const hasMatch = !!host.querySelector(".wpm-src-row[data-wpm-source-path='data.report_code']");
                const hasUnrelated = !!host.querySelector(".wpm-src-row[data-wpm-source-path='data.download_path']");
                return hasMatch && !hasUnrelated;
            }""",
            timeout=5000,
        )
        search_input.fill("")
        page.wait_for_selector(
            "#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.download_path']",
            timeout=5000,
        )

        # ── 4. Preset 1-click & Drag & Drop thật từ Cột trái vào Cột giữa ──
        page.locator("#wpm-preset-teams-btn").click()
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                const txt = pre.textContent || '';
                return txt.includes('"AdaptiveCard"') && txt.includes('RPT_DOANH_THU_THANG');
            }""",
            timeout=10000,
        )
        teams_preview = _read_preview_json(page)
        assert teams_preview["type"] == "message"
        assert teams_preview["attachments"][0]["content"]["type"] == "AdaptiveCard"
        assert page.locator("#wpm-tree-editor-host .wpm-node-key-input").evaluate_all(
            "els => els.some(e => e.value === 'attachments')"
        )
        assert page.locator("#wpm-tree-editor-host .wpm-node-val-input").evaluate_all(
            "els => els.some(e => e.value === 'AdaptiveCard')"
        )

        # Thêm 1 khóa mới ở Gốc JSON (kiểu string) -> kéo thả thật data.download_path vào ô giá trị
        root_add_btn = page.locator("#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-row .wpm-node-btn--add")
        root_add_btn.scroll_into_view_if_needed()
        root_add_btn.click()

        new_key_input = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        ).last.locator("> .wpm-node-row .wpm-node-key-input")
        new_key_input.scroll_into_view_if_needed()
        new_key_input.fill("downloadUrl")

        str_drop_target = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        ).last.locator("[data-wpm-drop-target='true'][data-wpm-node-kind='string']")
        str_drop_target.scroll_into_view_if_needed()

        src_download_row = page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.download_path']")
        src_download_row.scroll_into_view_if_needed()
        src_download_row.drag_to(str_drop_target)

        assert str_drop_target.input_value() == "{{data.download_path}}"
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return (
                        typeof obj.downloadUrl === 'string' &&
                        /^https?:\\/\\//.test(obj.downloadUrl) &&
                        obj.downloadUrl.endsWith('/download/report-export/88')
                    );
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )

        # Kiểm chứng node raw_expr: thêm khóa mới -> chuyển sang raw_expr -> kéo thả data.row_count
        root_add_btn.scroll_into_view_if_needed()
        root_add_btn.click()
        raw_card = page.locator("#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card").last
        raw_card.locator("> .wpm-node-row .wpm-node-key-input").fill("exportedRows")
        raw_card.locator("> .wpm-node-row .wpm-node-type-select").select_option("raw_expr")

        raw_drop_target = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        ).last.locator("[data-wpm-drop-target='true'][data-wpm-node-kind='raw_expr']")
        raw_drop_target.scroll_into_view_if_needed()

        src_row_count = page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.row_count']")
        src_row_count.scroll_into_view_if_needed()
        src_row_count.drag_to(raw_drop_target)

        assert raw_drop_target.input_value() == "data.row_count"
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return obj.exportedRows === 4820 && typeof obj.exportedRows === 'number';
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )
        preview_after_raw_drop = _read_preview_json(page)
        assert preview_after_raw_drop["exportedRows"] == 4820
        assert type(preview_after_raw_drop["exportedRows"]) is int

        # Kiểm chứng Preset ERP JSON phẳng có rowCount = 4820 là số nguyên (không bọc ngoặc kép)
        page.locator("#wpm-preset-erp-btn").click()
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return obj.rowCount === 4820 && typeof obj.rowCount === 'number' && obj.source === 'ReconHub';
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )
        erp_preview = _read_preview_json(page)
        assert erp_preview["rowCount"] == 4820
        assert type(erp_preview["rowCount"]) is int

        # Kiểm chứng kéo thả đổi vị trí khóa (kéo khóa thứ 3 'eventKey' lên trước khóa đầu 'source')
        root_child_cards = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        )
        keys_before_reorder = root_child_cards.locator("> .wpm-node-row .wpm-node-key-input").evaluate_all(
            "els => els.map(e => e.value)"
        )
        assert keys_before_reorder[:3] == ["source", "event", "eventKey"]
        assert keys_before_reorder[-1] == "payload"

        third_handle = root_child_cards.nth(2).locator("> .wpm-node-row .wpm-node-drag-handle")
        first_card = root_child_cards.first
        first_card.scroll_into_view_if_needed()
        third_handle.drag_to(first_card, target_position={"x": 40, "y": 4})

        keys_after_reorder = root_child_cards.locator("> .wpm-node-row .wpm-node-key-input").evaluate_all(
            "els => els.map(e => e.value)"
        )
        assert keys_after_reorder[:3] == ["eventKey", "source", "event"], (
            f"Kéo thả đổi vị trí key thất bại: {keys_after_reorder}"
        )

        # Bấm "Bung đối tượng" trên khóa 'payload' (đang là Biến giữ kiểu = data) -> tự bung đủ trường con
        payload_card = root_child_cards.last
        expand_btn = payload_card.locator("> .wpm-node-row .wpm-node-btn--expand")
        expand_btn.scroll_into_view_if_needed()
        expand_btn.click()

        payload_child_keys = payload_card.locator(
            "> .wpm-node-children > .wpm-node-card > .wpm-node-row .wpm-node-key-input"
        ).evaluate_all("els => els.map(e => e.value)")
        assert "export_id" in payload_child_keys
        assert "report_code" in payload_child_keys

        # Kiểm chứng nút Icon SVG + Tooltip (title & data-tooltip) + Thu gọn / Mở rộng nhánh đối tượng
        add_nested_obj_btn = payload_card.locator("> .wpm-node-row .wpm-node-btn--add-obj")
        assert add_nested_obj_btn.locator("svg.wpm-svg-icon").count() == 1
        assert add_nested_obj_btn.get_attribute("data-tooltip")
        assert add_nested_obj_btn.get_attribute("title")

        toggle_payload_btn = payload_card.locator("> .wpm-node-row .wpm-node-toggle-btn")
        assert toggle_payload_btn.locator("svg.wpm-svg-icon").count() == 1
        assert toggle_payload_btn.get_attribute("data-tooltip") == "Thu gọn đối tượng"
        toggle_payload_btn.scroll_into_view_if_needed()
        toggle_payload_btn.click()
        assert payload_card.locator("> .wpm-node-row .wpm-node-collapsed-badge").is_visible()
        assert payload_card.locator("> .wpm-node-children").count() == 0

        # Nhấn nút "+ Đối tượng" khi nhánh đang thu gọn -> tự động bung lại nhánh và thêm đối tượng con bên trong 'payload'
        add_nested_obj_btn.scroll_into_view_if_needed()
        add_nested_obj_btn.click()
        assert payload_card.locator("> .wpm-node-children").count() == 1

        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return (
                        obj.payload &&
                        typeof obj.payload === 'object' &&
                        obj.payload.export_id === 88 &&
                        obj.payload.doi_tuong_1 &&
                        typeof obj.payload.doi_tuong_1 === 'object'
                    );
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )

        # ── 5. Nhập từ JSON mẫu đối tác & Đồng bộ 2 chiều (API-001) ──
        partner_sample = json.dumps(
            {
                "partner": "ERP_CORE",
                "meta": {"env": "UAT"},
                "items": [{"code": "A1", "qty": 5}],
            },
            indent=2,
        )
        page.locator("#wpm-import-toggle-btn").click()
        page.wait_for_selector("#wpm-import-input:visible", timeout=5000)
        page.locator("#wpm-import-input").fill(partner_sample)
        page.locator("#wpm-import-apply-btn").click()
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return (
                        obj.partner === 'ERP_CORE' &&
                        obj.meta && obj.meta.env === 'UAT' &&
                        Array.isArray(obj.items) && obj.items[0].code === 'A1' && obj.items[0].qty === 5
                    );
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )
        _dismiss_toasts(page)
        tree_keys = page.locator("#wpm-tree-editor-host .wpm-node-key-input").evaluate_all(
            "els => els.map(e => e.value)"
        )
        for expected_key in ("partner", "meta", "env", "items", "code", "qty"):
            assert expected_key in tree_keys, f"Missing imported key {expected_key!r} in {tree_keys}"

        # Chuyển sang tab Mã JSON -> xác nhận #wpm-raw-json-input giữ nguyên chính xác JSON vừa nhập (API-001)
        page.locator("#wpm-mode-segmented").get_by_text("Mã JSON", exact=True).click()
        page.wait_for_selector("#wpm-raw-json-input:visible", timeout=5000)
        raw_after_import = page.locator("#wpm-raw-json-input").input_value()
        assert raw_after_import.strip() == partner_sample.strip()
        assert json.loads(raw_after_import) == {
            "partner": "ERP_CORE",
            "meta": {"env": "UAT"},
            "items": [{"code": "A1", "qty": 5}],
        }

        # Thêm khóa tùy chỉnh "customTag": "{{data.report_code}}" trên tab Mã JSON -> quay lại Trực quan
        updated_raw = json.dumps(
            {
                "partner": "ERP_CORE",
                "meta": {"env": "UAT"},
                "items": [{"code": "A1", "qty": 5}],
                "customTag": "{{data.report_code}}",
            },
            indent=2,
        )
        page.locator("#wpm-raw-json-input").fill(updated_raw)
        page.locator("#wpm-mode-segmented").get_by_text("Trực quan", exact=True).click()
        page.wait_for_selector("#wpm-tree-editor-host:visible", timeout=5000)
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                try {
                    const obj = JSON.parse(pre.textContent || '{}');
                    return obj.customTag === 'RPT_DOANH_THU_THANG';
                } catch (_e) {
                    return false;
                }
            }""",
            timeout=10000,
        )
        keys_after_code_edit = page.locator("#wpm-tree-editor-host .wpm-node-key-input").evaluate_all(
            "els => els.map(e => e.value)"
        )
        assert "customTag" in keys_after_code_edit

        # ── 6. Kiểm chứng 3 cột cuộn dọc độc lập (UI-010) ở 1440×900 & 1366×768 (Sáng & Tối) ──
        page.locator("#wpm-preset-teams-btn").click()
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                if (!pre) return false;
                const txt = pre.textContent || '';
                return txt.includes('"AdaptiveCard"') && txt.includes('RPT_DOANH_THU_THANG');
            }""",
            timeout=10000,
        )

        # 1440×900 Light
        _assert_modal_and_three_col_scroll(page, "1440x900 light")
        page.screenshot(path=str(shot_dir / "wpm_modal_1440_light.png"))

        # 1366×768 Light
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(200)
        _assert_modal_and_three_col_scroll(page, "1366x768 light")
        page.screenshot(path=str(shot_dir / "wpm_modal_1366_light.png"))

        # ── 7a. Kiểm chứng chặn Apply khi key rỗng + Immediate Apply (< 250ms debounce) sau kéo thả ──
        root_add_btn = page.locator("#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-row .wpm-node-btn--add")
        root_add_btn.scroll_into_view_if_needed()
        root_add_btn.click()
        new_child_card = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        ).last
        new_key_input = new_child_card.locator("> .wpm-node-row .wpm-node-key-input")
        new_val_input = new_child_card.locator("[data-wpm-drop-target='true'][data-wpm-node-kind='string']")
        new_key_input.scroll_into_view_if_needed()

        # Xóa trắng tên khóa -> bấm Áp dụng phải bị chặn (Modal giữ mở + báo Lỗi cú pháp)
        new_key_input.fill("")
        page.wait_for_function(
            "() => (document.getElementById('wpm-preview-status-badge')?.textContent || '').includes('Lỗi cú pháp')",
            timeout=5000,
        )
        page.locator("#wpm-apply-btn").click()
        page.wait_for_timeout(250)
        assert page.locator("#wpm-modal-root").is_visible(), "Modal phải giữ mở khi cây Trực quan đang có lỗi key rỗng"

        # Sửa tên khóa hợp lệ + kéo thả thật + bấm Áp dụng NGAY LẬP TỨC (0ms wait, trước debounce 250ms)
        new_key_input.fill("immediateKey")
        src_report_code = page.locator("#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.report_code']")
        src_report_code.scroll_into_view_if_needed()
        new_val_input.scroll_into_view_if_needed()
        src_report_code.drag_to(new_val_input)
        page.locator("#wpm-apply-btn").click()
        page.wait_for_selector("#wpm-modal-root", state="hidden", timeout=10000)
        _dismiss_toasts(page)
        applied_tpl = page.locator("#ig-out-payload-template").input_value()
        assert '"AdaptiveCard"' in applied_tpl
        assert '"attachments"' in applied_tpl
        assert '"type": "message"' in applied_tpl
        assert '"immediateKey"' in applied_tpl
        assert "{{data.report_code}}" in applied_tpl

        # Kiểm chứng tiếp 1366×768 Dark & 1440×900 Dark bằng nút chuyển chế độ màu thật trên giao diện
        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=5000,
        )
        _assert_button_not_clipped(page, "ig-out-open-mapper-btn", "Thiết kế kéo thả JSON", "1366x768 dark")
        page.locator("#ig-out-open-mapper-btn").click()
        page.wait_for_selector("#wpm-modal-root:visible", timeout=10000)
        _select_dmc_option(page, "#wpm-event-select", "REPORT_EXPORT_READY")
        page.wait_for_selector(
            "#wpm-source-tree-host .wpm-src-row[data-wpm-source-path='data.download_path']",
            timeout=10000,
        )
        page.wait_for_function(
            """() => {
                const pre = document.getElementById('wpm-live-preview-pre');
                return !!(pre && (pre.textContent || '').includes('"AdaptiveCard"'));
            }""",
            timeout=10000,
        )
        page.wait_for_timeout(150)
        _assert_modal_and_three_col_scroll(page, "1366x768 dark")
        page.screenshot(path=str(shot_dir / "wpm_modal_1366_dark.png"))

        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(200)
        _assert_modal_and_three_col_scroll(page, "1440x900 dark")
        page.screenshot(path=str(shot_dir / "wpm_modal_1440_dark.png"))

        page.locator("#wpm-cancel-btn").click()
        page.wait_for_selector("#wpm-modal-root", state="hidden", timeout=10000)
        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=5000,
        )

        # ── 7b. Điền thông tin Subscription SUB_MAPPER_E2E -> Lưu đăng ký -> Ping thử thật ──
        page.locator("#ig-out-code").fill("SUB_MAPPER_E2E")
        page.locator("#ig-out-name").fill("Thông báo MS Teams Adaptive Card E2E")
        page.locator("#ig-out-target-url").fill(f"{receiver_url}/webhook/receiver")
        _set_dmc_switch(page, "ig-out-allow-private", True)
        page.locator("#ig-out-save-btn").click()

        page.wait_for_selector("#ig-out-plain-secret-code:visible", timeout=15000)
        _dismiss_toasts(page)

        events_before_ping = len(received_events)
        page.locator("#ig-out-ping-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('HTTP 200')", timeout=15000)
        assert len(received_events) == events_before_ping + 1
        last_ev = received_events[-1]
        assert last_ev["event"] == "WEBHOOK_PING"
        ping_body = json.loads(last_ev["raw_body"].decode("utf-8"))
        assert ping_body["type"] == "message"
        assert isinstance(ping_body.get("attachments"), list) and len(ping_body["attachments"]) == 1
        assert ping_body["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"
        assert ping_body["attachments"][0]["content"]["type"] == "AdaptiveCard"

        # ── 8. Kiểm chứng vòng đời Persistence DB thật trên bản ghi ĐÃ TỒN TẠI (UPDATE + DELETE qua page.reload) ──
        _dismiss_toasts(page)
        page.locator("#ig-out-open-mapper-btn").scroll_into_view_if_needed()
        page.locator("#ig-out-open-mapper-btn").click()
        page.wait_for_selector("#wpm-modal-root:visible", timeout=10000)
        page.wait_for_selector("#wpm-tree-editor-host .wpm-node-card--root", timeout=10000)

        # 8a. Thêm đối tượng con 'extraMeta' với khóa con 'envTag' = 'UAT' -> bấm "Áp dụng & Lưu" (tự UPDATE xuống DB)
        add_obj_root = page.locator("#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-row .wpm-node-btn--add-obj")
        add_obj_root.scroll_into_view_if_needed()
        add_obj_root.click()
        extra_card = page.locator(
            "#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card"
        ).last
        extra_card.locator("> .wpm-node-row .wpm-node-key-input").scroll_into_view_if_needed()
        extra_card.locator("> .wpm-node-row .wpm-node-key-input").fill("extraMeta")
        extra_child = extra_card.locator("> .wpm-node-children > .wpm-node-card").first
        extra_child.locator("> .wpm-node-row .wpm-node-key-input").fill("envTag")
        extra_child.locator("[data-wpm-drop-target='true'][data-wpm-node-kind='string']").fill("UAT")

        page.locator("#wpm-apply-btn").click()
        page.wait_for_selector("#wpm-modal-root", state="hidden", timeout=10000)
        page.wait_for_selector(".mantine-Notification-root:has-text('cơ sở dữ liệu')", timeout=10000)

        # F5 tải lại trang -> mở lại SUB_MAPPER_E2E -> xác nhận 'extraMeta' & 'envTag' đã lưu thật trong DB
        page.reload(wait_until="networkidle")
        page.wait_for_selector("#ig-page-root", timeout=15000)
        page.get_by_role("tab", name="Outbound Webhooks").click()
        page.wait_for_selector("#ig-out-list", timeout=10000)
        page.locator("#ig-out-list").get_by_text("SUB_MAPPER_E2E").click()
        page.wait_for_function(
            "() => (document.getElementById('ig-out-payload-template')?.value || '').includes('extraMeta')",
            timeout=10000,
        )
        reloaded_tpl_after_add = page.locator("#ig-out-payload-template").input_value()
        assert '"extraMeta"' in reloaded_tpl_after_add
        assert '"envTag": "UAT"' in reloaded_tpl_after_add

        # 8b. Xóa đối tượng 'extraMeta' trong Modal -> bấm "Áp dụng & Lưu" -> F5 xác nhận đã DELETE thật khỏi DB
        page.locator("#ig-out-open-mapper-btn").scroll_into_view_if_needed()
        page.locator("#ig-out-open-mapper-btn").click()
        page.wait_for_selector("#wpm-modal-root:visible", timeout=10000)
        del_extra_btn = (
            page.locator("#wpm-tree-editor-host .wpm-node-card--root > .wpm-node-children > .wpm-node-card")
            .last.locator("> .wpm-node-row .wpm-node-btn--danger")
        )
        del_extra_btn.scroll_into_view_if_needed()
        del_extra_btn.click()
        page.locator("#wpm-apply-btn").click()
        page.wait_for_selector("#wpm-modal-root", state="hidden", timeout=10000)

        page.reload(wait_until="networkidle")
        page.wait_for_selector("#ig-page-root", timeout=15000)
        page.get_by_role("tab", name="Outbound Webhooks").click()
        page.wait_for_selector("#ig-out-list", timeout=10000)
        page.locator("#ig-out-list").get_by_text("SUB_MAPPER_E2E").click()
        page.wait_for_function(
            "() => (document.getElementById('ig-out-payload-template')?.value || '').includes('AdaptiveCard')",
            timeout=10000,
        )
        reloaded_tpl_after_del = page.locator("#ig-out-payload-template").input_value()
        assert '"extraMeta"' not in reloaded_tpl_after_del

        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not http_errors, f"HTTP errors >= 400: {http_errors}"
