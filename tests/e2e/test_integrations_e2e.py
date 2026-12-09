"""Playwright E2E cho trang Luồng tích hợp (/integrations) — Tasks 121, 122, 123.

Kiểm thử trình duyệt Chromium thật với ThreadingHTTPServer nội bộ (giả lập cả REST API nguồn lẫn Outbound Webhook Receiver):
1. Đăng nhập tài khoản ADMIN -> tạo Dataset SALES_IG_E2E trên /datasets
2. Mở /integrations -> Tab Kết nối REST API: tạo Connector BEARER (ALLOW_PRIVATE_NET='Y'), Kiểm tra kết nối HTTP 200
3. Tab Luồng tích hợp:
   - Tạo Flow A (REST_API, WRITE_MODE='UPSERT') -> Dry-run 20 dòng -> Chạy ngay -> xác nhận nạp dữ liệu
   - Tạo Flow B (WEBHOOK, WRITE_MODE='APPEND') ghi vào cùng Dataset
4. Tab Inbound Webhooks:
   - Tạo Endpoint gắn với Flow B -> đọc khóa bí mật 1 lần -> gửi POST /api/v1/webhooks/<CODE> có chữ ký HMAC-SHA256 hợp lệ -> nhận HTTP 202
   - Bấm Xử lý hàng đợi Inbox -> xác nhận trạng thái ĐÃ XỬ LÝ
5. Tab Outbound Webhooks:
   - Tạo Subscription (ALLOW_PRIVATE_NET='Y') trỏ vào mock receiver -> đọc khóa bí mật 1 lần -> bấm Ping thử
   - Xác nhận HTTP 200 và kiểm chứng chữ ký X-ReconHub-Signature hợp lệ trên bản tin mock receiver nhận được
6. Mở lại /datasets -> Tab Dữ liệu mẫu xác nhận đủ 3 dòng từ cả REST API (UPSERT) và Inbound Webhook (APPEND)
7. Kiểm tra không tràn ngang/dọc (scrollWidth <= innerWidth, scrollHeight <= innerHeight) tại 1440×900 (Light & Dark) và 1366×768, 0 lỗi console/page/HTTP >= 400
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
from app.db.metadata import metadata, recon_ingest_batch, recon_integration_flow, recon_user
from app.engine.catalog import invalidate_catalog_cache
from app.engine.webhook_sig import sign_webhook_payload, verify_webhook_hmac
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


class _E2EMockPartnerServer(BaseHTTPRequestHandler):
    auth_headers_seen: list[str] = []
    tenant_headers_seen: list[str] = []
    outbound_events: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/orders"):
            self.__class__.auth_headers_seen.append(self.headers.get("Authorization", ""))
            body = json.dumps(
                {
                    "items": [
                        {"id": "API_01", "date": "2026-11-15", "amt": "180000"},
                        {"id": "API_02", "date": "2026-11-16", "amt": "320000"},
                    ]
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(length)
        if self.path.startswith("/api/TokenAuth/Authenticate"):
            self.__class__.tenant_headers_seen.append(self.headers.get("Abp.TenantId", ""))
            resp = json.dumps(
                {
                    "result": {
                        "accessToken": "eyJhbGciOiJIUzI1NiJ9.e2e_session_payload_12345.sig_demo",
                        "expireInSeconds": 3600,
                    },
                    "success": True,
                    "__abp": True,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return
        if self.path.startswith("/webhook/receiver"):
            self.__class__.outbound_events.append(
                {
                    "event": self.headers.get("X-ReconHub-Event"),
                    "signature": self.headers.get("X-ReconHub-Signature"),
                    "timestamp": self.headers.get("X-ReconHub-Timestamp"),
                    "external_key": self.headers.get("X-External-Key"),
                    "partner_tenant": self.headers.get("X-Partner-Tenant"),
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


def _assert_preview_btn_not_clipped(page: Page, ctx_label: str) -> None:
    """Kiểm chứng nút 'Xem thử JSON' hiển thị trọn vẹn, không bị cắt chữ (TC-UI-02)."""
    btn = page.locator("#ig-out-preview-payload-btn")
    btn.scroll_into_view_if_needed()
    metrics = page.evaluate(
        """() => {
            const btn = document.getElementById('ig-out-preview-payload-btn');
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
        }"""
    )
    assert metrics is not None, f"Missing preview button ({ctx_label})"
    assert metrics["text"] == "Xem thử JSON", f"Unexpected preview button text ({ctx_label}): {metrics}"
    assert metrics["btnSw"] <= metrics["btnCw"] + 1, f"Preview button clipped ({ctx_label}): {metrics}"
    assert metrics["lblSw"] <= metrics["lblCw"] + 1, f"Preview label clipped ({ctx_label}): {metrics}"
    assert metrics["lblFitsBtn"], f"Preview label overflows button box ({ctx_label}): {metrics}"


def _select_dmc_multiselect_option(page: Page, input_selector: str, search_text: str, option_text: str) -> None:
    inp = page.locator(input_selector)
    inp.scroll_into_view_if_needed()
    inp.click()
    inp.fill(search_text)
    opt = page.locator(".mantine-MultiSelect-option:visible").filter(has_text=option_text).first
    opt.wait_for(state="visible", timeout=5000)
    opt.click()
    inp.press("Escape")


@pytest.fixture
def live_integrations_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()
    _E2EMockPartnerServer.auth_headers_seen = []
    _E2EMockPartnerServer.tenant_headers_seen = []
    _E2EMockPartnerServer.outbound_events = []

    app_db = tmp_path / "e2e_integrations_app.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-integrations-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-integrations-playwright-secret")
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
                    USERNAME="ig_e2e_admin",
                    FULL_NAME="Integrations E2E Admin",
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

    # Khởi chạy mock partner HTTP server (REST API + Outbound Webhook Receiver)
    partner_httpd = ThreadingHTTPServer(("127.0.0.1", 0), _E2EMockPartnerServer)
    partner_port = partner_httpd.server_address[1]
    partner_thread = threading.Thread(target=partner_httpd.serve_forever, daemon=True)
    partner_thread.start()

    # Khởi chạy live ReconHub server
    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-integrations-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-integrations-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_integrations_server.log"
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
            partner_httpd.shutdown()
            partner_httpd.server_close()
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
        partner_httpd.shutdown()
        partner_httpd.server_close()
        raise RuntimeError("Live test server did not become ready within 90s")

    shot_dir_env = os.getenv("RECON_E2E_SCREENSHOT_DIR")
    shot_dir = Path(shot_dir_env) if shot_dir_env else (tmp_path / "screenshots")
    shot_dir.mkdir(parents=True, exist_ok=True)

    try:
        yield {
            "base_url": base_url,
            "db_url": db_url,
            "partner_url": f"http://127.0.0.1:{partner_port}",
            "shot_dir": shot_dir,
            "server_log_path": server_log_path,
            "auth_headers_seen": _E2EMockPartnerServer.auth_headers_seen,
            "tenant_headers_seen": _E2EMockPartnerServer.tenant_headers_seen,
            "outbound_events": _E2EMockPartnerServer.outbound_events,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        partner_httpd.shutdown()
        partner_httpd.server_close()
        invalidate_catalog_cache()
        clear_perm_cache()


def test_integrations_four_tabs_live_playwright_e2e(live_integrations_server: dict[str, Any]) -> None:
    base_url: str = live_integrations_server["base_url"]
    partner_url: str = live_integrations_server["partner_url"]
    shot_dir: Path = live_integrations_server["shot_dir"]
    server_log_path: Path = live_integrations_server["server_log_path"]
    auth_headers_seen: list[str] = live_integrations_server["auth_headers_seen"]
    outbound_events: list[dict[str, Any]] = live_integrations_server["outbound_events"]

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    mapping_str = json.dumps(
        [
            {"source": "$.id", "target": "TXN_ID"},
            {"source": "$.date", "target": "TXN_DATE"},
            {"source": "$.amt", "target": "AMOUNT"},
        ]
    )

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

        # 1. Đăng nhập tài khoản ADMIN và tạo Dataset SALES_IG_E2E
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("ig_e2e_admin")
        page.locator("#login-password").fill("Admin@123456")
        page.locator("#login-submit-btn").click()
        try:
            page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        except Exception as exc:
            srv_log = server_log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise AssertionError(
                f"Login redirect timed out. url={page.url}, console={console_errors}, http={http_errors}, log=\n{srv_log}"
            ) from exc

        page.goto(f"{base_url}/datasets", wait_until="networkidle")
        page.wait_for_selector("#ds-open-create-btn", timeout=15000)
        page.locator("#ds-open-create-btn").click()
        page.wait_for_selector("#ds-create-code:visible", timeout=10000)
        page.locator("#ds-create-code").fill("SALES_IG_E2E")
        page.locator("#ds-create-name").fill("Kho tích hợp đa nguồn E2E")
        _select_dmc_option(page, "#ds-create-write-mode", "UPSERT")
        page.locator("#ds-create-partition-col").fill("TXN_DATE")
        page.locator("#ds-create-bks-input").fill("TXN_ID")
        page.locator("#ds-create-submit-btn").click()
        page.wait_for_selector("#ds-detail-header:has-text('SALES_IG_E2E')", timeout=15000)

        # 2. Mở /integrations -> Tab Kết nối REST API -> thử tách cURL SESSION_TOKEN + Gọi thử & Xem JSON + kiểm tra không cuộn
        page.goto(f"{base_url}/integrations", wait_until="networkidle")
        page.wait_for_selector("#ig-page-root", timeout=15000)

        page.get_by_role("tab", name="Kết nối REST API").click()
        page.wait_for_selector("#ig-conn-code:visible", timeout=10000)

        abp_curl_sample = (
            f"curl --location '{partner_url}/api/TokenAuth/Authenticate' "
            "--header 'Abp.TenantId: 2' "
            "--header 'Content-Type: application/json' "
            '--data-raw \'{"userNameOrEmailAddress": "demo_user", "password": "synthetic_e2e_pw"}\''
        )
        page.locator("#ig-conn-curl-input").fill(abp_curl_sample)
        page.locator("#ig-conn-parse-curl-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('SESSION_TOKEN')", timeout=10000)
        page.wait_for_selector("#ig-conn-panel-session:visible", timeout=5000)
        _dismiss_toasts(page)

        # Kiểm chứng khung chi tiết Tab Kết nối REST API không bị thanh cuộn dọc ở cả 1440×900 và 1366×768
        conn_scroll_1440 = page.evaluate(
            """() => {
                const el = Array.from(document.querySelectorAll('.ig-detail-scroll')).find(n => n.offsetParent !== null);
                return {sh: el ? el.scrollHeight : 0, ch: el ? el.clientHeight : 0,
                        dsh: document.documentElement.scrollHeight, ih: window.innerHeight};
            }"""
        )
        assert conn_scroll_1440["sh"] <= conn_scroll_1440["ch"], f"Connector scroll 1440: {conn_scroll_1440}"
        assert conn_scroll_1440["dsh"] <= conn_scroll_1440["ih"], f"Doc scroll 1440: {conn_scroll_1440}"

        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(150)
        conn_scroll_1366 = page.evaluate(
            """() => {
                const el = Array.from(document.querySelectorAll('.ig-detail-scroll')).find(n => n.offsetParent !== null);
                return {sh: el ? el.scrollHeight : 0, ch: el ? el.clientHeight : 0,
                        dsh: document.documentElement.scrollHeight, ih: window.innerHeight};
            }"""
        )
        assert conn_scroll_1366["sh"] <= conn_scroll_1366["ch"], f"Connector scroll 1366: {conn_scroll_1366}"
        assert conn_scroll_1366["dsh"] <= conn_scroll_1366["ih"], f"Doc scroll 1366: {conn_scroll_1366}"
        page.set_viewport_size({"width": 1440, "height": 900})

        # Bấm "Gọi thử & Xem JSON" -> mở Modal JSON trực quan và chọn ứng viên $.result.accessToken
        _set_dmc_switch(page, "ig-conn-allow-private", True)
        page.locator("#ig-conn-inspect-json-btn").click()
        page.wait_for_selector("#ig-json-modal-pre:visible", timeout=10000)
        modal_json_txt = page.locator("#ig-json-modal-pre").inner_text()
        assert "expireInSeconds" in modal_json_txt
        assert "e2e_session_payload_12345" not in modal_json_txt  # đã che ký tự bí mật giữa chuỗi
        assert "2" in live_integrations_server["tenant_headers_seen"]
        page.locator("button:has-text('Dùng $.result.accessToken')").click()
        page.wait_for_selector("#ig-json-modal-pre", state="hidden", timeout=5000)
        assert page.locator("#ig-conn-token-path").input_value() == "$.result.accessToken"
        _dismiss_toasts(page)

        # Tạo mới Connector BEARER (ALLOW_PRIVATE_NET='Y') & Kiểm tra kết nối qua Toast Notification
        page.locator("#ig-conn-new-btn").click()
        page.wait_for_function("() => document.getElementById('ig-conn-code').value === ''", timeout=5000)
        page.locator("#ig-conn-code").fill("ERP_E2E_API")
        page.locator("#ig-conn-name").fill("Máy chủ ERP nội bộ E2E")
        page.locator("#ig-conn-base-url").fill(partner_url)
        _select_dmc_option(page, "#ig-conn-auth-type", "BEARER")
        page.locator("#ig-conn-auth-secret-val").fill("e2e-bearer-secret-999")
        page.locator("#ig-conn-test-path").fill("/api/orders")
        _set_dmc_switch(page, "ig-conn-allow-private", True)
        page.locator("#ig-conn-save-btn").click()

        page.wait_for_selector(".mantine-Notification-root:has-text('ERP_E2E_API')", timeout=15000)
        assert "đã cấu hình" in page.locator("#ig-conn-secret-status").inner_text().lower()
        _dismiss_toasts(page)

        page.locator("#ig-conn-test-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('HTTP 200')", timeout=15000)
        assert any("Bearer e2e-bearer-secret-999" in h for h in auth_headers_seen)
        _dismiss_toasts(page)

        # 3. Tab Luồng tích hợp: tạo Flow A (REST_API, UPSERT) -> Xem JSON gốc -> Dry-run -> Chạy ngay & tạo Flow B (WEBHOOK, APPEND)
        page.get_by_role("tab", name="Luồng tích hợp").click()
        page.wait_for_selector("#ig-flow-code:visible", timeout=10000)
        page.locator("#ig-flow-code").fill("FLOW_A_UPSERT")
        page.locator("#ig-flow-name").fill("Đồng bộ ERP theo UPSERT")
        _select_dmc_option(page, "#ig-flow-connector-id", "ERP_E2E_API")
        _select_dmc_option(page, "#ig-flow-dataset-id", "SALES_IG_E2E")
        _select_dmc_option(page, "#ig-flow-write-mode", "UPSERT")
        page.locator("#ig-flow-endpoint-path").fill("/api/orders")
        page.locator("#ig-flow-records-path").fill("AUTO")
        page.locator("#ig-flow-mapping-json").fill(mapping_str)

        # Bấm "Xem JSON gốc" -> mở Modal JSON dữ liệu (có nút Sao chép JSON) và áp dụng JSONPath $.items bằng 1 cú nhấp
        page.locator("#ig-flow-inspect-json-btn").click()
        page.wait_for_selector("#ig-json-modal-pre:visible", timeout=10000)
        assert "API_01" in page.locator("#ig-json-modal-pre").inner_text()
        assert page.locator("#ig-json-copy-btn").is_visible()
        page.locator("button:has-text('Áp dụng JSONPath $.items')").click()
        page.wait_for_selector("#ig-json-modal-pre", state="hidden", timeout=5000)
        assert page.locator("#ig-flow-records-path").input_value() == "$.items"
        _dismiss_toasts(page)

        page.locator("#ig-flow-save-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('FLOW_A_UPSERT')", timeout=15000)
        _dismiss_toasts(page)

        # Dry-run 20 dòng -> tự động chuyển ra sub-tab ngoài cùng "Dry-run" và dựng lưới Tabulator
        page.locator("#ig-flow-dryrun-btn").click()
        page.wait_for_selector("#ig-dryrun-tabulator .tabulator-cell:has-text('API_01')", timeout=15000)
        _dismiss_toasts(page)

        # Chạy ngay (bất đồng bộ kèm Progress Bar + Lịch sử thực thi trực tuyến + Nhật ký request con)
        page.locator("#ig-flow-run-now-btn").click()
        page.wait_for_selector("#ig-execs-tabulator .tabulator-cell:has-text('FLOW_A_UPSERT')", timeout=15000)
        page.wait_for_selector("#ig-execs-tabulator .tabulator-cell:has-text('Hoàn tất')", timeout=15000)
        page.wait_for_selector("#ig-reqlogs-tabulator .tabulator-cell:has-text('/api/orders')", timeout=15000)
        # Xác nhận đã bỏ cột nút "Xem chi tiết" và bỏ khối "Chi tiết lô #..." / hộp JSON Body dư thừa dưới bảng
        assert page.locator("#ig-execs-tabulator button:has-text('Xem chi tiết')").count() == 0
        detail_slot_txt = page.locator("#ig-exec-detail-slot").inner_text()
        assert "Chi tiết lô #" not in detail_slot_txt
        assert "Sao chép Body JSON" not in detail_slot_txt
        # Click trực tiếp vào dòng trên bảng Lịch sử thực thi vẫn chọn lô và hiển thị bảng request con
        page.locator("#ig-execs-tabulator .tabulator-row").first.click()
        page.wait_for_selector("#ig-reqlogs-tabulator .tabulator-cell:has-text('/api/orders')", timeout=5000)
        _dismiss_toasts(page)

        # Kiểm thử Tab "Tiến trình đang chạy" & nút "Dừng (Kill)" trên trình duyệt thật
        e2e_eng = create_engine(live_integrations_server["db_url"])
        stale_dt = datetime(2026, 3, 1, 1, 0, 0)
        with e2e_eng.begin() as e2e_conn:
            f_row_db = (
                e2e_conn.execute(
                    recon_integration_flow.select().where(recon_integration_flow.c.CODE == "FLOW_A_UPSERT")
                )
                .mappings()
                .one()
            )
            e2e_fid = int(f_row_db["ID"])
            e2e_dsid = int(f_row_db["TARGET_DATASET_ID"])
            e2e_conn.execute(
                recon_ingest_batch.insert().values(
                    DATASET_ID=e2e_dsid,
                    FLOW_ID=e2e_fid,
                    SOURCE_TYPE="REST_API",
                    SOURCE_REF="REST_API:FLOW_A_UPSERT",
                    WRITE_MODE="TRUNCATE_LOAD",
                    STATUS="PROCESSING",
                    PAGES_FETCHED=760,
                    TOTAL_PAGES_HINT=1301,
                    TOTAL_ROWS=0,
                    REJECTED_ROWS=0,
                    INSERTED_ROWS=0,
                    UPDATED_ROWS=0,
                    CREATED_BY="ig_e2e_admin",
                    CREATED_AT=stale_dt,
                    STARTED_AT=stale_dt,
                )
            )
            e2e_conn.execute(
                recon_integration_flow.update()
                .where(recon_integration_flow.c.ID == e2e_fid)
                .values(LOCKED_BY="manual:99999:ig_e2e_admin", LOCKED_AT=stale_dt)
            )
        e2e_eng.dispose()

        page.get_by_role("tab", name="Tiến trình đang chạy").click()
        page.wait_for_selector("#ig-jobs-tabulator .tabulator-cell:has-text('FLOW_A_UPSERT')", timeout=15000)
        assert "760 / 1.301" in page.locator("#ig-jobs-tabulator").inner_text()
        kill_btn = page.locator("#ig-jobs-tabulator button[data-ig-action='kill_job']").first
        assert kill_btn.is_visible()
        kill_btn.click()
        page.wait_for_selector(".mantine-Notification-root:has-text('Đã dừng tiến trình')", timeout=15000)
        page.wait_for_selector(
            "#ig-jobs-empty-wrap:visible:has-text('Hiện không có tiến trình tích hợp nào đang chạy')",
            timeout=10000,
        )
        _dismiss_toasts(page)
        jobs_overflow = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert jobs_overflow["sw"] <= jobs_overflow["iw"], f"Jobs tab overflow X: {jobs_overflow}"
        assert jobs_overflow["sh"] <= jobs_overflow["ih"], f"Jobs tab overflow Y: {jobs_overflow}"
        page.screenshot(path=str(shot_dir / "integrations_jobs_1440_light.png"))

        # Quay lại Tab "Luồng tích hợp" để kiểm tra tiếp sub-tab "Dữ liệu Dataset"
        page.get_by_role("tab", name="Luồng tích hợp").click()
        page.wait_for_selector("#ig-flow-subtabs:visible", timeout=10000)

        # Kiểm tra sub-tab "Dữ liệu Dataset" hiển thị trực tiếp lưới Tabulator 2 bản ghi vừa nạp
        page.get_by_role("tab", name="Dữ liệu Dataset").click()
        page.wait_for_selector("#ig-dataset-tabulator .tabulator-cell:has-text('API_01')", timeout=15000)
        assert "API_02" in page.locator("#ig-dataset-tabulator").inner_text()

        # Quay về sub-tab "Cấu hình luồng" kiểm tra không tràn ngang/dọc ở 1440×900
        page.get_by_role("tab", name="Cấu hình luồng").click()
        page.wait_for_selector("#ig-flow-code:visible", timeout=5000)
        _dismiss_toasts(page)
        overflow_1440_light = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1440_light["sw"] <= overflow_1440_light["iw"], f"Overflow X 1440: {overflow_1440_light}"
        assert overflow_1440_light["sh"] <= overflow_1440_light["ih"], f"Overflow Y 1440: {overflow_1440_light}"
        page.screenshot(path=str(shot_dir / "integrations_flows_1440_light.png"))

        # Tạo Flow B (nguồn WEBHOOK, chế độ APPEND vào cùng Dataset SALES_IG_E2E)
        page.locator("#ig-flow-new-btn").click()
        page.wait_for_function("() => !document.getElementById('ig-flow-code').disabled", timeout=5000)
        page.locator("#ig-flow-code").fill("FLOW_B_WEBHOOK")
        page.locator("#ig-flow-name").fill("Nhận sự kiện Webhook theo APPEND")
        _select_dmc_option(page, "#ig-flow-source-type", "WEBHOOK")
        _select_dmc_option(page, "#ig-flow-dataset-id", "SALES_IG_E2E")
        _select_dmc_option(page, "#ig-flow-write-mode", "APPEND")
        page.locator("#ig-flow-records-path").fill("$.records")
        page.locator("#ig-flow-mapping-json").fill(mapping_str)
        page.locator("#ig-flow-save-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('FLOW_B_WEBHOOK')", timeout=15000)
        _dismiss_toasts(page)

        # 4. Tab Inbound Webhooks: tạo Endpoint -> lấy plain_secret 1 lần -> gửi POST /api/v1/webhooks/HOOK_PARTNER_E2E -> 202 -> xử lý Inbox
        page.get_by_role("tab", name="Inbound Webhooks").click()
        page.wait_for_selector("#ig-in-code:visible", timeout=10000)
        page.locator("#ig-in-code").fill("HOOK_PARTNER_E2E")
        page.locator("#ig-in-name").fill("Cổng nhận đơn hàng đối tác")
        _select_dmc_option(page, "#ig-in-flow-id", "FLOW_B_WEBHOOK")
        page.locator("#ig-in-save-btn").click()

        page.wait_for_selector("#ig-in-plain-secret-code:visible", timeout=15000)
        in_secret = page.locator("#ig-in-plain-secret-code").inner_text().strip()
        assert len(in_secret) >= 16
        assert "/api/v1/webhooks/HOOK_PARTNER_E2E" in page.locator("#ig-in-url-display").inner_text()

        # Gửi HTTP POST ký HMAC-SHA256 thật vào live server
        wh_payload = json.dumps({"records": [{"id": "WH_01", "date": "2026-11-17", "amt": "550000"}]}).encode("utf-8")
        ts_now = int(time.time())
        wh_sig = sign_webhook_payload(in_secret, ts_now, wh_payload)
        wh_req = urllib.request.Request(
            f"{base_url}/api/v1/webhooks/HOOK_PARTNER_E2E",
            data=wh_payload,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": wh_sig,
                "X-Webhook-Timestamp": str(ts_now),
                "Idempotency-Key": "e2e-evt-001",
            },
            method="POST",
        )
        with urllib.request.urlopen(wh_req, timeout=5.0) as wh_resp:
            assert wh_resp.status == 202

        _dismiss_toasts(page)
        page.locator("#ig-in-process-now-btn").click()
        page.wait_for_selector("#ig-in-inbox-slot:has-text('e2e-evt-001')", timeout=15000)
        page.wait_for_selector("#ig-in-inbox-slot:has-text('Đã xử lý')", timeout=15000)
        _dismiss_toasts(page)
        page.screenshot(path=str(shot_dir / "integrations_inbound_1440_light.png"))

        # 5. Tab Outbound Webhooks: kiểm tra nút Xem thử JSON, Modal Xem trước JSON phổ quát,
        #    Subscription xác thực 2 lớp (API_KEY + HMAC), và Universal Audit Event Bus (AUDIT.*)
        page.get_by_role("tab", name="Outbound Webhooks").click()
        page.wait_for_selector("#ig-out-code:visible", timeout=10000)
        _assert_preview_btn_not_clipped(page, "1440x900 light")

        # Mở Modal Xem trước JSON -> chuyển qua lại REPORT_EXPORT_READY & AUDIT.USER.CREATE_USER
        page.locator("#ig-out-preview-payload-btn").click()
        page.wait_for_selector("#ig-out-preview-event-select:visible", timeout=10000)
        page.wait_for_selector("#ig-json-modal-pre:visible", timeout=10000)
        _select_dmc_option(page, "#ig-out-preview-event-select", "REPORT_EXPORT_READY")
        page.wait_for_selector("#ig-json-modal-pre:has-text('REPORT_EXPORT_READY')", timeout=10000)
        assert "download_path" in page.locator("#ig-json-modal-pre").inner_text()
        assert "{{data.export_id}}" in page.locator("#ig-out-preview-hints").inner_text()

        _select_dmc_option(page, "#ig-out-preview-event-select", "AUDIT.USER.CREATE_USER")
        page.wait_for_selector("#ig-json-modal-pre:has-text('AUDIT.USER.CREATE_USER')", timeout=10000)
        audit_modal_pre = page.locator("#ig-json-modal-pre").inner_text()
        assert "old_data" in audit_modal_pre and "new_data" in audit_modal_pre
        assert "{{data.entity}}" in page.locator("#ig-out-preview-hints").inner_text()
        page.keyboard.press("Escape")
        page.wait_for_selector("#ig-json-modal-pre", state="hidden", timeout=5000)

        page.locator("#ig-out-code").fill("SUB_E2E_NOTIFY")
        page.locator("#ig-out-name").fill("Thông báo kết quả đối soát sang ERP")
        page.locator("#ig-out-target-url").fill(f"{partner_url}/webhook/receiver")
        _select_dmc_option(page, "#ig-out-dest-auth-type", "API_KEY")
        page.wait_for_selector("#ig-out-dest-header-name:visible", timeout=5000)
        page.locator("#ig-out-dest-header-name").fill("X-External-Key")
        page.locator("#ig-out-dest-secret").fill("ext-e2e-gateway-key-777")
        page.locator("#ig-out-custom-headers").fill('{"X-Partner-Tenant": "VN01"}')
        _select_dmc_option(page, "#ig-out-payload-mode", "CUSTOM_JSON")
        page.wait_for_selector("#ig-out-payload-template:visible", timeout=5000)
        page.locator("#ig-out-payload-template").fill(
            '{"customEvent": "{{event_type}}", "subCode": "{{data.subscription_code | \'-\'}}", "rows": {{data.inserted_rows | 0}}}'
        )
        _set_dmc_switch(page, "ig-out-allow-private", True)
        page.locator("#ig-out-save-btn").click()

        page.wait_for_selector("#ig-out-plain-secret-code:visible", timeout=15000)
        out_secret = page.locator("#ig-out-plain-secret-code").inner_text().strip()
        assert len(out_secret) >= 16

        _dismiss_toasts(page)
        page.locator("#ig-out-ping-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('HTTP 200')", timeout=15000)
        assert len(outbound_events) >= 1
        last_ev = outbound_events[-1]
        assert last_ev["event"] == "WEBHOOK_PING"
        assert last_ev["external_key"] == "ext-e2e-gateway-key-777"
        assert last_ev["partner_tenant"] == "VN01"
        ping_json = json.loads(last_ev["raw_body"].decode("utf-8"))
        assert ping_json["customEvent"] == "WEBHOOK_PING"
        assert ping_json["subCode"] == "SUB_E2E_NOTIFY"
        assert isinstance(ping_json["rows"], int)
        ok_sig, sig_err = verify_webhook_hmac(
            out_secret,
            last_ev["raw_body"],
            last_ev["signature"],
            last_ev["timestamp"],
            now_ts=int(last_ev["timestamp"]),
        )
        assert ok_sig is True, f"Outbound HMAC verification failed: {sig_err}"

        # Tạo Subscription thứ 2 đăng ký AUDIT.* + lọc action=UPDATE -> kích hoạt hành động Audit thật trên UI
        # -> bấm Gửi Outbox ngay -> xác minh mock HTTP receiver nhận bản tin AUDIT.RECON_API_CONNECTOR.UPDATE
        _dismiss_toasts(page)
        page.locator("#ig-out-new-btn").click()
        page.wait_for_function("() => document.getElementById('ig-out-code').value === ''", timeout=5000)
        page.locator("#ig-out-code").fill("SUB_E2E_AUDIT")
        page.locator("#ig-out-name").fill("Theo dõi Audit tự động E2E")
        page.locator("#ig-out-target-url").fill(f"{partner_url}/webhook/receiver")
        _select_dmc_multiselect_option(
            page,
            "#ig-out-events",
            "AUDIT.*",
            "AUDIT.* — Tất cả sự kiện Audit toàn hệ thống",
        )
        page.locator("#ig-out-filter-field-equals").fill("action=UPDATE")
        _set_dmc_switch(page, "ig-out-allow-private", True)
        page.locator("#ig-out-save-btn").click()
        page.wait_for_selector("#ig-out-plain-secret-code:visible", timeout=15000)
        _dismiss_toasts(page)

        # Thực hiện 1 thao tác sửa Connector thật trên live server để sinh bản ghi Audit -> tự động vào Outbox
        page.get_by_role("tab", name="Kết nối REST API").click()
        page.wait_for_selector("#ig-conn-list button:has-text('ERP_E2E_API')", timeout=10000)
        page.locator("#ig-conn-list button:has-text('ERP_E2E_API')").first.click()
        page.wait_for_function(
            "() => document.getElementById('ig-conn-code').value === 'ERP_E2E_API'",
            timeout=5000,
        )
        page.locator("#ig-conn-name").fill("Máy chủ ERP nội bộ E2E (đã cập nhật)")
        page.locator("#ig-conn-save-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('ERP_E2E_API')", timeout=15000)
        _dismiss_toasts(page)

        # Quay lại Tab Outbound Webhooks -> bấm Gửi Outbox ngay -> xác nhận mock server nhận sự kiện AUDIT.*
        page.get_by_role("tab", name="Outbound Webhooks").click()
        page.wait_for_selector("#ig-out-deliver-now-btn:visible", timeout=10000)
        events_before_audit = len(outbound_events)
        page.locator("#ig-out-deliver-now-btn").click()
        page.wait_for_selector(".mantine-Notification-root:has-text('Gửi Outbox hoàn tất')", timeout=15000)
        _dismiss_toasts(page)
        audit_deliveries = [
            ev
            for ev in outbound_events[events_before_audit:]
            if str(ev.get("event") or "").startswith("AUDIT.")
        ]
        assert audit_deliveries, f"Expected AUDIT.* delivery, got: {outbound_events[events_before_audit:]}"
        audit_env = json.loads(audit_deliveries[-1]["raw_body"].decode("utf-8"))
        assert audit_env["event_type"] == "AUDIT.RECON_API_CONNECTOR.UPDATE"
        assert audit_env["data"]["entity"] == "RECON_API_CONNECTOR"
        assert audit_env["data"]["action"] == "UPDATE"
        assert audit_env["data"]["actor"] == "ig_e2e_admin"

        # Chọn lại SUB_E2E_NOTIFY (đang dùng CUSTOM_JSON + API_KEY) để kiểm tra cuộn nội bộ UI-010 & nút Xem thử JSON ở 1440×900 & 1366×768 (Sáng & Tối)
        page.locator("#ig-out-list button:has-text('SUB_E2E_NOTIFY')").first.click()
        page.wait_for_selector("#ig-out-payload-template:visible", timeout=5000)

        # Kiểm tra Dark mode tại 1440×900 không tràn ngang/dọc & nút Xem thử JSON trọn vẹn
        _dismiss_toasts(page)
        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=5000,
        )
        _assert_preview_btn_not_clipped(page, "1440x900 dark")
        overflow_1440_dark = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1440_dark["sw"] <= overflow_1440_dark["iw"]
        assert overflow_1440_dark["sh"] <= overflow_1440_dark["ih"]
        page.screenshot(path=str(shot_dir / "integrations_outbound_1440_dark.png"))

        # Kiểm tra 1366×768 Dark mode & Light mode: nút Xem thử JSON trọn vẹn + UI-010 cuộn dọc nội bộ
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(250)
        _assert_preview_btn_not_clipped(page, "1366x768 dark")
        overflow_1366_dark = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1366_dark["sw"] <= overflow_1366_dark["iw"], f"Overflow X 1366 dark: {overflow_1366_dark}"
        assert overflow_1366_dark["sh"] <= overflow_1366_dark["ih"], f"Overflow Y 1366 dark: {overflow_1366_dark}"

        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=5000,
        )
        page.wait_for_timeout(250)
        _assert_preview_btn_not_clipped(page, "1366x768 light")
        overflow_1366 = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1366["sw"] <= overflow_1366["iw"], f"Overflow X 1366: {overflow_1366}"
        assert overflow_1366["sh"] <= overflow_1366["ih"], f"Overflow Y 1366: {overflow_1366}"

        # UI-010: Kiểm chứng 4 điều kiện cuộn dọc thực tế trên khung chi tiết Outbound tại 1366×768
        out_scroll_info = page.evaluate(
            """() => {
                const el = document.getElementById('ig-out-detail-scroll');
                if (!el) return null;
                const rect = el.getBoundingClientRect();
                const cs = window.getComputedStyle(el);
                el.scrollTop = 90;
                return {
                    bottomOk: rect.bottom <= window.innerHeight + 2,
                    overflowY: cs.overflowY,
                    sh: Math.round(el.scrollHeight),
                    ch: Math.round(el.clientHeight),
                    scrolledTop: Math.round(el.scrollTop),
                };
            }"""
        )
        assert out_scroll_info is not None, "Missing #ig-out-detail-scroll"
        assert out_scroll_info["bottomOk"], f"Outbound detail overflows viewport at 1366x768: {out_scroll_info}"
        assert out_scroll_info["overflowY"] in ("auto", "scroll"), f"Bad overflowY: {out_scroll_info}"
        assert out_scroll_info["sh"] > out_scroll_info["ch"], f"Expected inner overflow at 1366x768: {out_scroll_info}"
        assert out_scroll_info["scrolledTop"] > 0, f"Inner scrollTop did not advance: {out_scroll_info}"
        page.screenshot(path=str(shot_dir / "integrations_outbound_1366_light.png"))
        page.set_viewport_size({"width": 1440, "height": 900})

        # 6. Quay lại /datasets xác nhận bảng RECON_DS_SALES_IG_E2E đã chứa cả 3 bản ghi từ Flow A (API) & Flow B (Webhook)
        page.goto(f"{base_url}/datasets", wait_until="networkidle")
        page.wait_for_selector("#ds-detail-header:has-text('3 dòng đang lưu')", timeout=15000)
        page.get_by_role("tab", name="Dữ liệu mẫu").click()
        page.wait_for_selector("#ds-sample-table-slot:has-text('WH_01')", timeout=10000)
        sample_txt = page.locator("#ds-sample-table-slot").inner_text()
        assert "API_01" in sample_txt
        assert "API_02" in sample_txt
        assert "550000" in sample_txt

        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not http_errors, f"HTTP errors >= 400: {http_errors}"
