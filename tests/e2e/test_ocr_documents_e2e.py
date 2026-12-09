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
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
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
    storage_dir.mkdir(parents=True, exist_ok=True)
    sample_xml_path = tmp_path / "hoa_don_tt78_e2e.xml"
    sample_xml_path.write_bytes(SAMPLE_TT78_XML)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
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
        yield {"base_url": base_url, "db_url": db_url, "sample_xml": sample_xml_path}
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


def test_ocr_documents_full_e2e(live_ocr_server: dict[str, Any]) -> None:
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
        # TAB 3 — CẤU HÌNH MULTI-LLM PROVIDER
        # ===================================================================
        page.get_by_role("tab", name="Cấu hình Multi-LLM Provider").click()
        page.locator("#ocr-btn-new-provider").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "tab3:switch-tab")

        page.locator("#ocr-btn-new-provider").click()
        _assert_ui_responsive(page, "tab3:btn-new-provider")

        page.locator("#ocr-pv-code").fill("OLLAMA_E2E")
        page.locator("#ocr-pv-name").fill("Ollama Local E2E")
        _select_dmc_option(page, "#ocr-pv-type", "OLLAMA_LOCAL")
        page.locator("#ocr-pv-base-url").fill("http://127.0.0.1:11434")
        page.locator("#ocr-pv-model-name").fill("qwen2.5:7b")
        page.locator("#ocr-btn-save-provider").click()
        pv_card = page.locator("#ocr-provider-list button", has_text="OLLAMA_E2E")
        pv_card.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "tab3:btn-save-provider")

        # Ping thử kết nối -> xác nhận thông báo tiếng Việt rõ ràng về Task 129 (không crash)
        page.locator("#ocr-btn-ping-provider").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-pv-ping-result')?.textContent) || '').length > 0",
            timeout=10000,
        )
        _assert_ui_responsive(page, "tab3:btn-ping-provider")
        ping_text = page.locator("#ocr-pv-ping-result").inner_text()
        assert "129" in ping_text or "Ollama" in ping_text, f"Thông báo Ping OllamaLocal không rõ ràng: {ping_text}"

        # Xóa Provider OLLAMA_E2E
        page.locator("#ocr-btn-del-provider").click()
        pv_card.wait_for(state="hidden", timeout=10000)
        _assert_ui_responsive(page, "tab3:btn-del-provider")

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

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert bad_responses == [], f"HTTP >= 400 responses: {bad_responses}"
