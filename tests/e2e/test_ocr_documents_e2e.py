"""Playwright E2E phủ 100% component có action cho /ocr-documents — Task 128.

Kiểm thử trên Chromium thật với live Dash server:
1. Tab 1 — Quét & Duyệt chứng từ:
   - Upload tệp Hóa đơn XML TT78 thật -> tự mở Side-by-Side & xuất hiện trong Tabulator.
   - Bộ lọc tìm kiếm, loại chứng từ, trạng thái, Xóa bộ lọc, Làm mới.
   - Nút Zoom (-, 100%, +), sửa Header & Ghi chú duyệt, Thêm dòng / Xóa dòng Line Items,
     Lưu nháp, Duyệt -> F5 tải lại trang xác nhận dữ liệu & trạng thái APPROVED bền vững (UI-011).
   - Quét lại, Từ chối, Xuất Excel (HTTP 200 `.xlsx`), Đẩy Dataset, Xóa file gốc (Hủy & Xác nhận).
2. Tab 2 — Loại chứng từ & Quy tắc đối tác:
   - Chọn INVOICE, Xem trước Prompt (System Prompt, JSON Schema, Ollama Local Task 129),
     đổi mode VISION / TEXT_ONLY, đóng modal.
   - Tạo loại custom CUSTOM_E2E_DOC -> F5 xác nhận bền vững -> Xóa loại.
   - Thêm Partner Hint -> hiện trong Tabulator -> Chọn & Xóa.
3. Tab 3 — Cấu hình Multi-LLM Provider:
   - Thêm Provider OLLAMA_E2E (OLLAMA_LOCAL) -> Lưu -> Ping thử kết nối (thông báo Task 129) -> Xóa.
4. Giao diện & Layout:
   - 1440×900 & 1366×768, Light mode & Dark mode, không tràn ngang.
   - Đo phản hồi main thread (`requestAnimationFrame < 1500 ms` + hết `.dash-spinner`) sau mọi action.
   - 0 console error, 0 pageerror, 0 HTTP >= 400.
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
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user, recon_webhook_outbox, recon_webhook_subscription
from app.schemas.dataset import DatasetColSpec, DatasetCreateDTO
from app.services.dataset import create_dataset
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)

SAMPLE_TT78_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <KHHDon>1C26TAA</KHHDon>
      <SHDon>00001234</SHDon>
      <NLap>2026-12-09</NLap>
      <DVTTe>VND</DVTTe>
    </TTChung>
    <NDHDon>
      <NBan>
        <Ten>Cong ty TNHH Thiet bi ABC</Ten>
        <MST>0100109106</MST>
      </NBan>
      <NMua>
        <Ten>Cong ty Co phan XYZ</Ten>
        <MST>0301234567</MST>
      </NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <MHHDVu>00123</MHHDVu>
          <THHDVu>Giay in A4 Double A</THHDVu>
          <DVTinh>Ram</DVTinh>
          <SLuong>10</SLuong>
          <DGia>75000</DGia>
          <ThTien>750000</ThTien>
          <TSuat>10%</TSuat>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>750000</TgTCThue>
        <TgTThue>75000</TgTThue>
        <TgTTTBSo>825000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
"""


def _is_noise(msg: str) -> bool:
    return any(tok in msg for tok in _CONSOLE_NOISE)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def live_ocr_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    app_db = tmp_path / "e2e_ocr_documents.db"
    storage_dir = tmp_path / "storage"
    watch_root = tmp_path / "watch_root"
    storage_dir.mkdir(parents=True, exist_ok=True)
    watch_root.mkdir(parents=True, exist_ok=True)
    sample_xml_path = tmp_path / "hoa_don_tt78_e2e.xml"
    sample_xml_path.write_bytes(SAMPLE_TT78_XML)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_OCR_WATCH_ROOT", str(watch_root))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-ocr-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-ocr-playwright-secret")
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
                    USERNAME="ocr_e2e_admin",
                    FULL_NAME="OCR E2E Admin",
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
        seed_perm_basics(engine, {uid: ["ADMIN"]}, conn=conn)
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="E2E_OCR_ERP_HOOK",
                NAME="ERP Nhận Chứng Từ OCR Đã Duyệt",
                TARGET_URL="https://erp.example.com/webhooks/ocr",
                EVENTS_JSON=["OCR_DOC_APPROVED", "OCR_DOC_READY"],
                SECRET_ENC="e2e_dummy_secret_enc",
                TIMEOUT_SEC=10,
                MAX_RETRIES=3,
                ALLOW_PRIVATE_NET="N",
                IS_ACTIVE="Y",
                CREATED_BY="ocr_e2e_admin",
                CREATED_AT=now,
                UPDATED_BY="ocr_e2e_admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    # Tạo 1 Dataset đích đang hoạt động để kiểm thử nút Đẩy Dataset
    admin_ctx = Ctx(user_id=uid, username="ocr_e2e_admin", full_name="OCR E2E Admin", roles=("ADMIN",), is_admin=True)
    ds_res = create_dataset(
        admin_ctx,
        DatasetCreateDTO(
            code="OCR_E2E_TARGET",
            name="Dataset đích OCR E2E",
            description="Dataset kiểm thử E2E đẩy chứng từ OCR",
            columns=[
                DatasetColSpec(col_name="DOC_NO", label="Số chứng từ", data_type="STRING"),
                DatasetColSpec(col_name="ITEM_CODE", label="Mã hàng", data_type="STRING"),
                DatasetColSpec(col_name="ITEM_NAME", label="Tên hàng", data_type="STRING"),
                DatasetColSpec(col_name="LINE_AMOUNT", label="Thành tiền", data_type="NUMBER"),
            ],
        ),
    )
    assert ds_res.ok, f"Không thể tạo Dataset đích cho E2E: {ds_res.message}"

    engine.dispose()
    dispose_db_engines()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_OCR_WATCH_ROOT"] = str(watch_root)
    srv_env["RECON_SECRET_KEY"] = "test-ocr-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-ocr-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_ocr_server.log"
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
        yield {"base_url": base_url, "db_url": db_url, "sample_xml": sample_xml_path, "watch_root": watch_root}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()
        dispose_db_engines()
        get_settings.cache_clear()
        clear_perm_cache()


def _login_admin(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill("ocr_e2e_admin")
    page.locator("#login-password").fill("Admin@123456")
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)


def _select_dmc_option(page: Page, input_selector: str, option_text: str) -> None:
    inp = page.locator(input_selector)
    inp.scroll_into_view_if_needed()
    inp.click()
    opt = page.locator(".mantine-Select-option:visible", has_text=option_text).first
    opt.wait_for(state="visible", timeout=5000)
    opt.click()


def _assert_ui_responsive(page: Page, label: str, max_raf_ms: float = 1500.0) -> float:
    """Đo phản hồi main thread sau mọi action (`requestAnimationFrame < 1500ms` + hết `.dash-spinner`)."""
    page.wait_for_timeout(180)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=10000)
    t0 = time.perf_counter()
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    raf_ms = (time.perf_counter() - t0) * 1000
    assert raf_ms < max_raf_ms, f"Main thread bị treo/chậm sau action '{label}': {raf_ms:.0f}ms"
    assert not page.locator(".dash-spinner").is_visible(), f"Spinner bị kẹt sau action '{label}'"
    return raf_ms


def _assert_no_horizontal_overflow(page: Page, label: str) -> None:
    metrics = page.evaluate(
        """() => ({
            scrollWidth: document.documentElement.scrollWidth,
            clientWidth: document.documentElement.clientWidth,
            bodyScrollWidth: document.body.scrollWidth,
        })"""
    )
    assert metrics["scrollWidth"] <= metrics["clientWidth"] + 2, (
        f"Tràn ngang ở {label}: scrollWidth={metrics['scrollWidth']} > clientWidth={metrics['clientWidth']}"
    )


@pytest.fixture(scope="module")
def mock_ollama_server() -> Iterator[dict[str, Any]]:
    """Chạy Mock Ollama HTTP server trên loopback để E2E test thật 100% flow Task 129."""
    state: dict[str, Any] = {
        "running": [
            {
                "name": "qwen2.5:7b",
                "size": 5_100_000_000,
                "size_vram": 0,
                "expires_at": "2026-12-09T12:00:00Z",
                "context_length": 8192,
            }
        ],
        "chat_calls": 0,
    }

    class _OllamaHandler(BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: Any) -> None:
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/version":
                self._send_json(200, {"version": "0.6.5"})
                return
            if self.path == "/api/tags":
                self._send_json(
                    200,
                    {
                        "models": [
                            {
                                "name": "qwen2.5:7b",
                                "size": 4_683_087_332,
                                "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M", "family": "qwen2"},
                            },
                            {
                                "name": "qwen2.5vl:7b",
                                "size": 5_990_000_000,
                                "details": {"parameter_size": "8.3B", "quantization_level": "Q4_K_M", "family": "qwen25vl"},
                            },
                        ]
                    },
                )
                return
            if self.path == "/api/ps":
                self._send_json(200, {"models": list(state["running"])})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
            if self.path == "/api/show":
                model = str(body.get("model") or "")
                caps = ["completion", "vision"] if "vl" in model else ["completion"]
                self._send_json(200, {"capabilities": caps, "details": {"family": "qwen2"}})
                return
            if self.path == "/api/generate":
                if body.get("keep_alive") == 0:
                    target = str(body.get("model") or "")
                    state["running"] = [m for m in state["running"] if m["name"] != target]
                self._send_json(200, {"done": True})
                return
            if self.path == "/api/chat":
                state["chat_calls"] += 1
                model = str(body.get("model") or "qwen2.5:7b")
                extracted = {
                    "doc_type_code": "INVOICE",
                    "header": {
                        "doc_no": "00007788",
                        "doc_date": "2026-12-09",
                        "seller_name": "CONG TY OLLAMA E2E",
                        "seller_tax_code": "0100109106",
                        "subtotal_amount": "2000000",
                        "tax_amount": "200000",
                        "total_amount": "2200000",
                    },
                    "lines": [
                        {
                            "line_no": 1,
                            "item_code": "OL01",
                            "item_name": "Dich vu tri tue nhan tao noi bo",
                            "unit": "Goi",
                            "qty": "2",
                            "unit_price": "1000000",
                            "discount": "0",
                            "tax_rate": "10",
                            "line_amount": "2000000",
                        }
                    ],
                }
                self._send_json(
                    200,
                    {
                        "model": model,
                        "message": {"role": "assistant", "content": json.dumps(extracted, ensure_ascii=False)},
                        "done": True,
                        "total_duration": 1_800_000_000,
                        "prompt_eval_count": 250,
                        "eval_count": 95,
                    },
                )
                return
            self._send_json(404, {"error": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
    port = int(srv.server_address[1])
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield {"base_url": f"http://127.0.0.1:{port}", "state": state}
    finally:
        srv.shutdown()
        srv.server_close()


def test_ocr_documents_full_e2e(
    live_ocr_server: dict[str, Any],
    mock_ollama_server: dict[str, Any],
    tmp_path: Path,
) -> None:
    base_url = live_ocr_server["base_url"]
    sample_xml: Path = live_ocr_server["sample_xml"]
    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on(
            "console",
            lambda msg: console_errors.append(msg.text)
            if msg.type == "error" and not _is_noise(msg.text)
            else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "response",
            lambda resp: bad_responses.append(f"{resp.status} {resp.url}")
            if resp.status >= 400 and not _is_noise(resp.url)
            else None,
        )

        _login_admin(page, base_url)

        # ===================================================================
        # MỞ TRANG /ocr-documents
        # ===================================================================
        page.goto(f"{base_url}/ocr-documents", wait_until="domcontentloaded")
        page.locator("#ocr-main-tabs").wait_for(state="visible", timeout=15000)
        page.locator("#ocr-doc-list-grid.tabulator").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "page:initial-load")

        # ===================================================================
        # TAB 1 — QUÉT & DUYỆT CHỨNG TỪ
        # ===================================================================
        _select_dmc_option(page, "#ocr-upload-doctype", "INVOICE")
        _assert_ui_responsive(page, "tab1:select-upload-doctype")
        _select_dmc_option(page, "#ocr-upload-doctype", "AUTO")
        _select_dmc_option(page, "#ocr-upload-provider", "OFFLINE")
        _assert_ui_responsive(page, "tab1:select-upload-provider")

        # 1.1 Upload tệp Hóa đơn XML TT78 thật
        page.locator("#ocr-upload-files input[type='file']").set_input_files(str(sample_xml))
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length >= 1",
            timeout=15000,
        )
        page.locator("#ocr-doc-detail-panel").wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            "() => !document.getElementById('ocr-doc-detail-panel')?.classList.contains('ocr-hidden')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:upload-tt78-xml")

        # Kiểm tra nút Làm mới
        page.locator("#ocr-btn-refresh").click()
        _assert_ui_responsive(page, "tab1:btn-refresh")

        # 1.2 Thử bộ lọc: search, doctype, status và Xóa bộ lọc
        page.locator("#ocr-filter-search").fill("khong_ton_tai_xyz_999")
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 0",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:filter-search-empty")

        page.locator("#ocr-btn-clear-filter").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 1",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:btn-clear-filter-after-search")

        _select_dmc_option(page, "#ocr-filter-doctype", "INVOICE")
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 1",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:filter-doctype-INVOICE")

        _select_dmc_option(page, "#ocr-filter-status", "Từ chối")
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 0",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:filter-status-REJECTED")

        page.locator("#ocr-btn-clear-filter").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 1",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:btn-clear-filter-restore")

        # Click chọn hàng trong Tabulator mở Side-by-Side
        page.locator("#ocr-doc-list-grid .tabulator-row").first.click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-lines-grid .tabulator-row').length >= 1",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:select-doc-row")

        # Kiểm tra thanh tiến trình tự ẩn sạch sau khi quét xong (UI-013)
        page.wait_for_function(
            "() => document.getElementById('ocr-processing-bar')?.classList.contains('ocr-hidden')",
            timeout=8000,
        )

        # 1.3 Nút Expand mở Modal toàn màn hình chứng từ gốc (thay thế Zoom in/out)
        page.locator("#ocr-btn-expand-preview").click()
        page.locator("#ocr-preview-modal-content").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "tab1:open-expand-preview-modal")
        page.keyboard.press("Escape")
        page.locator("#ocr-preview-modal-content").wait_for(state="hidden", timeout=6000)
        _assert_ui_responsive(page, "tab1:close-expand-preview-modal")

        # 1.4 Sửa 1 trường Header + Ghi chú duyệt + Thêm dòng / Xóa dòng Line Items -> Lưu nháp -> Duyệt
        doc_no_input = page.locator("#ocr-header-form-fields input").first
        doc_no_input.wait_for(state="visible", timeout=5000)
        doc_no_input.fill("HD-E2E-00001234")
        page.locator("#ocr-review-note").fill("Đã kiểm tra khớp hóa đơn E2E")

        initial_line_count = page.locator("#ocr-lines-grid .tabulator-row").count()
        assert initial_line_count == 1, f"Mong đợi 1 dòng hàng hóa từ XML TT78, nhận {initial_line_count}"

        # Bấm Thêm dòng -> số dòng tăng lên 2
        page.locator("#ocr-btn-add-line").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-lines-grid .tabulator-row').length === 2",
            timeout=6000,
        )
        _assert_ui_responsive(page, "tab1:btn-add-line")

        # Bấm thêm dòng thứ 3 rồi chọn checkbox dòng thứ 3 và bấm Xóa dòng chọn -> quay về 2 dòng
        page.locator("#ocr-btn-add-line").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-lines-grid .tabulator-row').length === 3",
            timeout=6000,
        )
        page.locator("#ocr-lines-grid .tabulator-row").nth(2).locator("input[type='checkbox']").click()
        page.locator("#ocr-btn-del-line").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-lines-grid .tabulator-row').length === 2",
            timeout=6000,
        )
        _assert_ui_responsive(page, "tab1:btn-del-line")

        # Bấm Lưu nháp
        page.locator("#ocr-btn-save-doc").click()
        page.wait_for_timeout(400)
        _assert_ui_responsive(page, "tab1:btn-save-doc")

        # Bấm Duyệt (APPROVED)
        page.locator("#ocr-btn-approve-doc").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Đã duyệt')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:btn-approve-doc")

        # 1.5 F5 TẢI LẠI TRANG -> xác nhận Header, Review Note, 2 Line Items và trạng thái APPROVED bền vững (UI-011)
        page.reload(wait_until="domcontentloaded")
        page.locator("#ocr-doc-list-grid .tabulator-row").first.wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "tab1:f5-reload-verify")

        row_text_after_f5 = page.locator("#ocr-doc-list-grid .tabulator-row").first.inner_text()
        assert "Đã duyệt" in row_text_after_f5, f"Trạng thái APPROVED không bền vững sau F5: {row_text_after_f5}"

        page.locator("#ocr-doc-list-grid .tabulator-row").first.click()
        page.wait_for_function(
            "() => !document.getElementById('ocr-doc-detail-panel')?.classList.contains('ocr-hidden')",
            timeout=10000,
        )
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-lines-grid .tabulator-row').length === 2",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:f5-reopen-doc")

        assert page.locator("#ocr-header-form-fields input").first.input_value() == "HD-E2E-00001234"
        assert page.locator("#ocr-review-note").input_value() == "Đã kiểm tra khớp hóa đơn E2E"
        assert "đã duyệt" in page.locator("#ocr-doc-badges-bar").inner_text().lower()

        # 1.6 Kiểm tra Đẩy Dataset
        _select_dmc_option(page, "#ocr-push-dataset-select", "OCR_E2E_TARGET")
        page.locator("#ocr-btn-push-dataset").click()
        _assert_ui_responsive(page, "tab1:btn-push-dataset")

        # 1.7 Kiểm tra Xuất Excel (HTTP 200 `.xlsx`) và Tải tệp gốc (HTTP 200)
        export_href = page.locator("#ocr-export-excel-link").get_attribute("href")
        assert export_href and export_href.startswith("/download/ocr-export/"), f"Link xuất Excel sai: {export_href}"
        export_resp = page.request.get(f"{base_url}{export_href}")
        assert export_resp.status == 200, f"Xuất Excel thất bại HTTP {export_resp.status}"
        export_bytes = export_resp.body()
        assert export_bytes[:4] == b"PK\x03\x04", "File Xuất Excel không phải định dạng .xlsx hợp lệ"

        orig_href = page.locator("#ocr-download-orig-link").get_attribute("href")
        assert orig_href and orig_href.startswith("/download/ocr-doc/"), f"Link tải file gốc sai: {orig_href}"
        orig_resp = page.request.get(f"{base_url}{orig_href}")
        assert orig_resp.status == 200, f"Tải file gốc thất bại HTTP {orig_resp.status}"

        # 1.8 Kiểm tra Từ chối -> Quét lại
        page.locator("#ocr-btn-reject-doc").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Từ chối')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:btn-reject-doc")

        page.locator("#ocr-btn-reprocess-doc").click()
        page.wait_for_function(
            "() => !((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Từ chối')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:btn-reprocess-doc")

        # 1.9 Kiểm tra Xóa file gốc: mở modal -> Hủy -> mở lại -> Xác nhận xóa -> giữ dữ liệu trích xuất
        page.locator("#ocr-btn-open-purge").click()
        page.locator("#ocr-btn-cancel-purge").wait_for(state="visible", timeout=5000)
        _assert_ui_responsive(page, "tab1:open-purge-modal")

        page.locator("#ocr-btn-cancel-purge").click()
        page.locator("#ocr-btn-cancel-purge").wait_for(state="hidden", timeout=5000)
        _assert_ui_responsive(page, "tab1:cancel-purge-modal")

        page.locator("#ocr-btn-open-purge").click()
        page.locator("#ocr-btn-confirm-purge").wait_for(state="visible", timeout=5000)
        page.locator("#ocr-btn-confirm-purge").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-preview-body')?.textContent) || '').includes('Dữ liệu chứng từ gốc đã xóa lúc')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:confirm-purge-file")
        assert page.locator("#ocr-lines-grid .tabulator-row").count() >= 1
        assert page.locator("#ocr-header-form-fields input").count() >= 1

        # ===================================================================
        # TAB 2 — LOẠI CHỨNG TỪ & QUY TẮC ĐỐI TÁC
        # ===================================================================
        page.get_by_role("tab", name="Loại chứng từ & Quy tắc đối tác").click()
        page.locator("#ocr-doctype-list button", has_text="INVOICE").first.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "tab2:switch-tab")

        # 2.1 Chọn loại INVOICE -> Xem trước Prompt -> kiểm tra nội dung + đổi mode VISION / TEXT_ONLY
        page.locator("#ocr-doctype-list button", has_text="INVOICE").first.click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-dt-code')?.value || '') === 'INVOICE'",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab2:select-INVOICE")

        page.locator("#ocr-btn-preview-prompt").click()
        page.locator("#ocr-prompt-preview-body").wait_for(state="visible", timeout=8000)
        page.wait_for_function(
            "() => ((document.getElementById('ocr-prompt-preview-body')?.textContent) || '').includes('qwen2.5:7b')",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab2:open-prompt-preview")

        preview_text = page.locator("#ocr-prompt-preview-body").inner_text()
        assert "System Prompt" in preview_text
        assert "JSON Schema" in preview_text
        assert "Ollama Local (Task 129)" in preview_text
        assert "qwen2.5:7b" in preview_text
        assert "qwen2.5vl:7b" in preview_text

        page.locator("#ocr-prompt-preview-mode label", has_text="VISION").click()
        _assert_ui_responsive(page, "tab2:prompt-mode-VISION")
        page.locator("#ocr-prompt-preview-mode label", has_text="TEXT_ONLY").click()
        _assert_ui_responsive(page, "tab2:prompt-mode-TEXT_ONLY")

        page.keyboard.press("Escape")
        page.locator("#ocr-prompt-preview-body").wait_for(state="hidden", timeout=5000)
        _assert_ui_responsive(page, "tab2:close-prompt-preview")

        # 2.2 Thêm loại mới CUSTOM_E2E_DOC -> Lưu -> F5 kiểm tra bền vững -> Xóa
        page.locator("#ocr-btn-new-doctype").click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-dt-code')?.value || '') === ''",
            timeout=6000,
        )
        _assert_ui_responsive(page, "tab2:btn-new-doctype")

        page.locator("#ocr-dt-code").fill("CUSTOM_E2E_DOC")
        page.locator("#ocr-dt-name").fill("Chứng từ E2E tùy chỉnh")
        page.locator("#ocr-dt-desc").fill("Loại chứng từ phục vụ kiểm thử E2E")
        page.locator("#ocr-btn-save-doctype").click()
        page.locator("#ocr-doctype-list button", has_text="CUSTOM_E2E_DOC").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "tab2:btn-save-doctype")

        # 2.2b Mở rộng Modal chỉnh sửa Schema Header JSON & Schema Line Items JSON -> Định dạng -> Lưu vào DB
        page.locator("#ocr-doctype-list button", has_text="CUSTOM_E2E_DOC").click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-dt-code')?.value || '') === 'CUSTOM_E2E_DOC'",
            timeout=8000,
        )
        page.locator("#ocr-btn-expand-hdr-json").click()
        page.locator("#ocr-schema-editor-text").wait_for(state="visible", timeout=8000)
        page.locator("#ocr-schema-editor-text").fill(
            '[{"name":"custom_ref","label":"Số tham chiếu E2E","data_type":"string","required":false}]'
        )
        page.locator("#ocr-btn-schema-format").click()
        _assert_ui_responsive(page, "tab2:schema-editor-format")
        page.locator("#ocr-btn-schema-save").click()
        page.locator("#ocr-schema-editor-text").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "tab2:schema-editor-save-hdr")

        page.locator("#ocr-btn-expand-line-json").click()
        page.locator("#ocr-schema-editor-text").wait_for(state="visible", timeout=8000)
        page.locator("#ocr-btn-schema-cancel").click()
        page.locator("#ocr-schema-editor-text").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "tab2:schema-editor-cancel-line")

        # F5 xác nhận CUSTOM_E2E_DOC và custom_ref lưu bền vững trong DB
        page.reload(wait_until="domcontentloaded")
        page.locator("#ocr-main-tabs").wait_for(state="visible", timeout=15000)
        page.get_by_role("tab", name="Loại chứng từ & Quy tắc đối tác").click()
        custom_dt_btn = page.locator("#ocr-doctype-list button", has_text="CUSTOM_E2E_DOC")
        custom_dt_btn.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "tab2:f5-verify-custom-doctype")

        custom_dt_btn.click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-dt-code')?.value || '') === 'CUSTOM_E2E_DOC'",
            timeout=8000,
        )
        assert "custom_ref" in page.locator("#ocr-dt-header-schema-json").input_value()
        page.locator("#ocr-btn-del-doctype").click()
        custom_dt_btn.wait_for(state="hidden", timeout=10000)
        _assert_ui_responsive(page, "tab2:btn-del-doctype")

        # 2.3 Partner Hints: chọn INVOICE -> thêm hint -> hiện trong ocr-hints-grid -> chọn & xóa
        page.locator("#ocr-doctype-list button", has_text="INVOICE").first.click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-dt-code')?.value || '') === 'INVOICE'",
            timeout=8000,
        )
        page.locator("#ocr-btn-new-hint").click()
        _assert_ui_responsive(page, "tab2:btn-new-hint")

        page.locator("#ocr-hint-partner-key").fill("0100109106")
        page.locator("#ocr-hint-partner-name").fill("Cong ty ABC E2E")
        page.locator("#ocr-hint-text").fill("Ưu tiên đọc số hóa đơn ở góc phải trên cùng.")
        page.locator("#ocr-btn-save-hint").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-hints-grid')?.textContent) || '').includes('0100109106')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab2:btn-save-hint")

        page.locator("#ocr-hints-grid .tabulator-row", has_text="0100109106").first.click()
        page.wait_for_timeout(200)
        page.locator("#ocr-btn-del-hint").click()
        page.wait_for_function(
            "() => !((document.getElementById('ocr-hints-grid')?.textContent) || '').includes('0100109106')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab2:btn-del-hint")

        # ===================================================================
        # TAB 3 — CẤU HÌNH MULTI-LLM PROVIDER & OLLAMA LOCAL RUNTIME (Task 129)
        # ===================================================================
        ollama_url = str(mock_ollama_server["base_url"])
        page.get_by_role("tab", name="Cấu hình Multi-LLM Provider").click()
        page.locator("#ocr-btn-new-provider").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "tab3:switch-tab")

        page.locator("#ocr-btn-new-provider").click()
        _assert_ui_responsive(page, "tab3:btn-new-provider")

        page.locator("#ocr-pv-code").fill("OLLAMA_E2E")
        page.locator("#ocr-pv-name").fill("Ollama Local E2E")
        _select_dmc_option(page, "#ocr-pv-type", "OLLAMA_LOCAL")
        # Khối điều khiển Ollama Local tự mở và tự gợi ý Base URL mặc định
        page.locator("#ocr-btn-ollama-sync-models").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "tab3:toggle-ollama-panel")

        # Trỏ vào mock Ollama loopback server -> bấm Đồng bộ Model Ollama
        page.locator("#ocr-pv-base-url").fill(ollama_url)
        page.locator("#ocr-btn-ollama-sync-models").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-pv-ollama-status')?.textContent) || '').includes('Ollama v0.6.5')",
            timeout=10000,
        )
        page.wait_for_function(
            "() => document.getElementById('ocr-processing-bar')?.classList.contains('ocr-hidden') === true",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab3:btn-ollama-sync-models")

        # Chọn nhanh model từ dropdown động nạp từ /api/tags -> tự điền vào ocr-pv-model-name
        _select_dmc_option(page, "#ocr-pv-ollama-installed-select", "qwen2.5:7b")
        page.wait_for_function(
            "() => (document.getElementById('ocr-pv-model-name')?.value || '') === 'qwen2.5:7b'",
            timeout=6000,
        )
        _select_dmc_option(page, "#ocr-pv-ollama-keep-alive", "30 phút")
        _assert_ui_responsive(page, "tab3:select-ollama-model-and-keep-alive")

        # Nhập danh sách model fallback (TagsInput) qua phím Enter và kiểm tra badge hiển thị
        fb_input = page.locator("#ocr-pv-fallback-models")
        fb_input.fill("llama3.2:3b")
        fb_input.press("Enter")
        fb_input.fill("qwen2.5vl:7b")
        fb_input.press("Enter")

        page.locator("#ocr-btn-save-provider").click()
        pv_card = page.locator("#ocr-provider-list button", has_text="OLLAMA_E2E")
        pv_card.wait_for(state="visible", timeout=10000)
        assert "+2 fallback" in pv_card.inner_text().lower()
        _assert_ui_responsive(page, "tab3:btn-save-provider")

        # F5 tải lại trang xác nhận Provider Ollama + fallback_models + extra_config lưu bền vững trong DB
        page.reload(wait_until="domcontentloaded")
        page.locator("#ocr-main-tabs").wait_for(state="visible", timeout=15000)
        page.get_by_role("tab", name="Cấu hình Multi-LLM Provider").click()
        pv_card = page.locator("#ocr-provider-list button", has_text="OLLAMA_E2E")
        pv_card.wait_for(state="visible", timeout=10000)
        assert "+2 fallback" in pv_card.inner_text().lower()
        pv_card.click()
        page.wait_for_function(
            "() => (document.getElementById('ocr-pv-model-name')?.value || '') === 'qwen2.5:7b'",
            timeout=8000,
        )
        fb_wrap_text = page.locator("#ocr-pv-fallback-models").locator(
            "xpath=ancestor::*[contains(@class,'mantine-TagsInput-root')]"
        ).inner_text()
        assert "llama3.2:3b" in fb_wrap_text and "qwen2.5vl:7b" in fb_wrap_text
        _assert_ui_responsive(page, "tab3:reload-persist-ollama-provider")

        # Ping thử kết nối thật tới mock Ollama -> xác nhận Ping thành công v0.6.5
        page.locator("#ocr-btn-ping-provider").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-pv-ping-result')?.textContent) || '').includes('0.6.5')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab3:btn-ping-provider")
        ping_text = page.locator("#ocr-pv-ping-result").inner_text()
        assert "Ping thành công" in ping_text and "qwen2.5:7b" in ping_text, f"Ping Ollama không đạt: {ping_text}"

        # Giải phóng RAM (Unload) -> cập nhật trạng thái /api/ps sang chưa nạp model
        page.locator("#ocr-btn-ollama-unload").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-pv-ollama-status')?.textContent) || '').includes('Chưa nạp model vào RAM')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab3:btn-ollama-unload")

        # Quay sang Tab 1 -> Upload 1 file CSV hóa đơn chạy bằng Provider OLLAMA_E2E -> xác nhận badge Ollama telemetry
        page.get_by_role("tab", name="Quét & Duyệt chứng từ").click()
        page.locator("#ocr-upload-provider").wait_for(state="visible", timeout=8000)
        _select_dmc_option(page, "#ocr-upload-provider", "OLLAMA_E2E")
        ollama_csv_file = tmp_path / "hoa_don_ollama_e2e.csv"
        ollama_csv_file.write_text(
            "STT,Ma hang,Ten hang hoa,DVT,So luong,Don gia,Thanh tien\n1,OL01,Dich vu AI noi bo,Goi,2,1000000,2000000\n",
            encoding="utf-8",
        )
        page.locator("#ocr-upload-files input[type='file']").set_input_files(str(ollama_csv_file))
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Ollama: qwen2.5:7b')",
            timeout=20000,
        )
        page.wait_for_function(
            "() => document.getElementById('ocr-processing-bar')?.classList.contains('ocr-hidden') === true",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:upload-with-ollama-local")
        assert mock_ollama_server["state"]["chat_calls"] >= 1, "Mock Ollama /api/chat phải được gọi ít nhất 1 lần"

        # Kiểm tra chip tổng thời gian xử lý & bấm mở Modal hiển thị Step 1, Step 2...
        page.wait_for_function(
            "() => ((document.getElementById('ocr-btn-open-trace-modal')?.textContent) || '').includes('s')",
            timeout=8000,
        )
        page.locator("#ocr-btn-open-trace-modal").click()
        page.locator("#ocr-trace-modal-content").wait_for(state="visible", timeout=8000)
        page.wait_for_function(
            "() => { const t = (document.getElementById('ocr-trace-modal-content')?.textContent) || ''; return t.includes('Step 1') && t.includes('Step 2') && t.includes('Tổng thời gian:'); }",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:open-processing-trace-modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # Quay lại Tab 3 xóa Provider OLLAMA_E2E để kiểm chứng đủ vòng đời CRUD
        page.get_by_role("tab", name="Cấu hình Multi-LLM Provider").click()
        pv_card = page.locator("#ocr-provider-list button", has_text="OLLAMA_E2E")
        pv_card.wait_for(state="visible", timeout=10000)
        pv_card.click()
        page.wait_for_timeout(200)
        page.locator("#ocr-btn-del-provider").click()
        pv_card.wait_for(state="hidden", timeout=10000)
        _assert_ui_responsive(page, "tab3:btn-del-provider")

        # ===================================================================
        # TAB 4 — KÊNH NẠP TỰ ĐỘNG (WATCH FOLDER & WEB API) + DUYỆT -> WEBHOOK
        # ===================================================================
        watch_root: Path = live_ocr_server["watch_root"]
        db_url_str: str = live_ocr_server["db_url"]

        page.get_by_role("tab", name="Kênh nạp tự động").click()
        page.locator("#ocr-btn-new-channel").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "tab4:switch")

        # 1. Tạo kênh WATCH_FOLDER: WF_E2E_HCM -> Lưu
        page.locator("#ocr-btn-new-channel").click()
        page.locator("#ocr-ch-code").fill("WF_E2E_HCM")
        page.locator("#ocr-ch-name").fill("Thư mục hóa đơn HCM E2E")
        page.locator("#ocr-ch-subpath").fill("hcm_e2e")
        page.locator("#ocr-ch-description").fill("Kênh watch folder kiểm thử E2E")
        page.locator("#ocr-btn-save-channel").click()
        wf_card = page.locator("#ocr-channel-list-container button", has_text="WF_E2E_HCM")
        wf_card.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "tab4:create-watch-channel")

        # Thả tệp XML hóa đơn vào watch_root/hcm_e2e -> bấm Quét thư mục ngay
        wf_inbox = watch_root / "hcm_e2e"
        assert wf_inbox.exists()
        wf_xml_file = wf_inbox / "hd_watch_e2e.xml"
        wf_xml_file.write_bytes(SAMPLE_TT78_XML)

        page.locator("#ocr-btn-scan-channel-now").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-channel-scan-result')?.textContent) || '').includes('nạp mới 1')",
            timeout=15000,
        )
        page.wait_for_function(
            "() => document.getElementById('ocr-processing-bar')?.classList.contains('ocr-hidden') === true",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab4:scan-watch-folder-now")
        # Tệp nguồn đã được chuyển sang processed/ (tuyệt đối không xóa vĩnh viễn)
        assert not wf_xml_file.exists()
        assert len(list((wf_inbox / "processed").rglob("hd_watch_e2e.xml"))) == 1

        # 2. Chuyển sang Tab 1 -> lọc Kênh nguồn = Watch Folder -> mở chứng từ -> bấm Duyệt -> kiểm chứng Outbox OCR_DOC_APPROVED
        page.get_by_role("tab", name="Quét & Duyệt chứng từ").click()
        page.locator("#ocr-filter-source-channel").wait_for(state="visible", timeout=8000)
        _select_dmc_option(page, "#ocr-filter-source-channel", "Watch Folder")
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-list-grid')?.textContent) || '').includes('hd_watch_e2e.xml')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:filter-source-watch-folder")

        wf_row = page.locator("#ocr-doc-list-grid .tabulator-row", has_text="hd_watch_e2e.xml").first
        wf_row.click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('WF_E2E_HCM')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:select-watch-folder-doc")

        page.locator("#ocr-btn-approve-doc").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Đã duyệt')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab1:approve-watch-folder-doc")

        # Kiểm chứng trực tiếp trong SQLite: RECON_WEBHOOK_OUTBOX chứa sự kiện OCR_DOC_APPROVED đầy đủ header & lines
        chk_eng = create_engine(db_url_str)
        try:
            with chk_eng.connect() as conn:
                approved_events = conn.execute(
                    select(recon_webhook_outbox).where(recon_webhook_outbox.c.EVENT_TYPE == "OCR_DOC_APPROVED")
                ).mappings().all()
            assert len(approved_events) >= 1, "Phải phát ít nhất 1 sự kiện OCR_DOC_APPROVED vào Outbound Webhook Outbox"
            wf_outbox = next(
                (r for r in approved_events if (r["PAYLOAD_JSON"] or {}).get("data", {}).get("channel_code") == "WF_E2E_HCM"),
                None,
            )
            assert wf_outbox is not None, "Thiếu sự kiện OCR_DOC_APPROVED cho kênh WF_E2E_HCM"
            wf_data = wf_outbox["PAYLOAD_JSON"]["data"]
            assert wf_data["header"]["doc_no"] == "00001234"
            assert len(wf_data["lines"]) == 1
            assert wf_data["download_url"].startswith("http")
        finally:
            chk_eng.dispose()

        # Kiểm tra Switch Chạy nền qua Worker canh giữa thẳng hàng với Select (UI-008), Live Queue bar & bộ lọc ngày
        page.locator("#ocr-queue-status-bar").wait_for(state="visible", timeout=8000)
        align_delta = page.evaluate(
            """() => {
                const sel = document.getElementById('ocr-upload-doctype');
                const sw = document.querySelector('#ocr-upload-bg-worker')?.closest('.mantine-Switch-root');
                if (!sel || !sw) return 999;
                const r1 = sel.getBoundingClientRect();
                const r2 = sw.getBoundingClientRect();
                return Math.abs((r1.top + r1.height / 2) - (r2.top + r2.height / 2));
            }"""
        )
        assert align_delta <= 4.5, f"Switch Chạy nền qua Worker bị lệch tâm dọc so với Select: {align_delta:.1f}px"

        # Kiểm tra bộ lọc ngày Từ ngày / Đến ngày & ngày giờ chạy trên Danh sách chứng từ
        page.locator("#ocr-filter-date-from").fill("2020-01-01")
        page.locator("#ocr-filter-date-to").fill("2020-01-02")
        page.locator("#ocr-filter-date-to").press("Enter")
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length === 0",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:filter-date-range-empty")

        bg_switch = page.locator("#ocr-upload-bg-worker")
        bg_switch.click(force=True)
        page.wait_for_timeout(120)
        bg_switch.click(force=True)
        page.locator("#ocr-btn-clear-filter").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ocr-doc-list-grid .tabulator-row').length >= 1",
            timeout=8000,
        )
        _assert_ui_responsive(page, "tab1:bg-switch-and-clear-source-filter")

        # 3. Quay sang Tab 4 -> Tạo kênh HTTP_API: API_E2E_ERP -> Modal khóa 1 lần -> Xoay khóa -> Gọi API thật -> F5 -> Xóa
        page.get_by_role("tab", name="Kênh nạp tự động").click()
        page.locator("#ocr-btn-new-channel").wait_for(state="visible", timeout=8000)
        page.locator("#ocr-btn-new-channel").click()
        page.locator("#ocr-ch-code").fill("API_E2E_ERP")
        page.locator("#ocr-ch-name").fill("Cổng ERP API E2E")
        _select_dmc_option(page, "#ocr-ch-type", "HTTP_API")
        page.locator("#ocr-ch-api-box").wait_for(state="visible", timeout=6000)
        page.locator("#ocr-btn-save-channel").click()

        page.locator("#ocr-ch-plain-key-box").wait_for(state="visible", timeout=10000)
        first_api_key = page.locator("#ocr-ch-plain-key-box").inner_text().strip()
        assert first_api_key.startswith("ocrk_"), f"API key không đúng định dạng: {first_api_key}"
        _assert_ui_responsive(page, "tab4:create-http-api-channel-key-modal")
        page.locator("#ocr-btn-close-channel-key-modal").click()
        page.locator("#ocr-ch-plain-key-box").wait_for(state="hidden", timeout=8000)

        # Xoay khóa API Key -> nhận khóa mới khác khóa cũ
        page.locator("#ocr-btn-rotate-channel-key").click()
        page.locator("#ocr-ch-plain-key-box").wait_for(state="visible", timeout=10000)
        rotated_api_key = page.locator("#ocr-ch-plain-key-box").inner_text().strip()
        assert rotated_api_key.startswith("ocrk_") and rotated_api_key != first_api_key
        page.locator("#ocr-btn-close-channel-key-modal").click()
        page.locator("#ocr-ch-plain-key-box").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "tab4:rotate-http-api-key")

        # Gọi HTTP POST thật tới /api/v1/ocr/ingest/API_E2E_ERP (JSON base64) + GET tra cứu
        import base64

        api_payload = json.dumps(
            {
                "filename": "hd_api_e2e.xml",
                "content_base64": base64.b64encode(SAMPLE_TT78_XML).decode("ascii"),
                "external_ref_id": "E2E-API-REF-001",
            }
        ).encode("utf-8")
        req_post = urllib.request.Request(
            f"{base_url}/api/v1/ocr/ingest/API_E2E_ERP",
            data=api_payload,
            headers={"Content-Type": "application/json", "X-API-Key": rotated_api_key},
            method="POST",
        )
        with urllib.request.urlopen(req_post, timeout=10) as resp_post:
            assert resp_post.status == 202
            post_json = json.loads(resp_post.read().decode("utf-8"))
            assert post_json["ok"] is True
            api_doc_id = post_json["doc_ids"][0]

        req_get = urllib.request.Request(
            f"{base_url}/api/v1/ocr/ingest/API_E2E_ERP/docs/{api_doc_id}",
            headers={"X-API-Key": rotated_api_key},
            method="GET",
        )
        with urllib.request.urlopen(req_get, timeout=10) as resp_get:
            assert resp_get.status == 200
            get_json = json.loads(resp_get.read().decode("utf-8"))
            assert get_json["data"]["external_ref_id"] == "E2E-API-REF-001"
            assert get_json["data"]["review_status"] == "PENDING"

        # F5 tải lại xác nhận 2 kênh lưu bền vững trong DB -> sau đó xóa gọn cả 2 kênh
        page.reload(wait_until="domcontentloaded")
        page.locator("#ocr-main-tabs").wait_for(state="visible", timeout=15000)
        page.get_by_role("tab", name="Kênh nạp tự động").click()
        for ch_code in ("API_E2E_ERP", "WF_E2E_HCM"):
            ch_card = page.locator("#ocr-channel-list-container button", has_text=ch_code)
            ch_card.wait_for(state="visible", timeout=10000)
            ch_card.click()
            page.wait_for_timeout(200)
            page.locator("#ocr-btn-del-channel").click()
            ch_card.wait_for(state="hidden", timeout=10000)
            _assert_ui_responsive(page, f"tab4:del-channel-{ch_code}")

        # ===================================================================
        # KIỂM TRA LAYOUT & RESPONSIVE: 1440×900 & 1366×768, LIGHT & DARK MODE
        # ===================================================================
        page.get_by_role("tab", name="Quét & Duyệt chứng từ").click()
        page.wait_for_timeout(200)
        _assert_no_horizontal_overflow(page, "1440x900-light-tab1")

        # Dark mode ở 1440×900
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        page.wait_for_timeout(150)
        dark_bg = page.evaluate(
            "() => window.getComputedStyle(document.querySelector('.ocr-card')).backgroundColor"
        )
        assert dark_bg != "rgb(255, 255, 255)", f"Dark mode .ocr-card nền vẫn trắng: {dark_bg}"
        _assert_no_horizontal_overflow(page, "1440x900-dark-tab1")

        # 1366×768 Dark & Light
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(200)
        _assert_no_horizontal_overflow(page, "1366x768-dark-tab1")

        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")
        page.wait_for_timeout(150)
        _assert_no_horizontal_overflow(page, "1366x768-light-tab1")

        page.get_by_role("tab", name="Loại chứng từ & Quy tắc đối tác").click()
        page.wait_for_timeout(150)
        _assert_no_horizontal_overflow(page, "1366x768-light-tab2")

        page.get_by_role("tab", name="Cấu hình Multi-LLM Provider").click()
        page.wait_for_timeout(150)
        _assert_no_horizontal_overflow(page, "1366x768-light-tab3")

        page.get_by_role("tab", name="Kênh nạp tự động").click()
        page.wait_for_timeout(150)
        _assert_no_horizontal_overflow(page, "1366x768-light-tab4")

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert bad_responses == [], f"HTTP >= 400 responses: {bad_responses}"
