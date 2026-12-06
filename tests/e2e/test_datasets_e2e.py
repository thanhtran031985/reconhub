"""Playwright E2E cho trang Kho dữ liệu (/datasets), tích hợp Report Studio và /runs/new (Bước 4 Task 120).

Kiểm thử trình duyệt Chromium thật tại 1440×900 (Light & Dark) và 1366×768:
- Đăng nhập với tài khoản ADMIN + TEMPLATE_OWNER -> mở /datasets
- Tạo Dataset mới (SALES_E2E -> RECON_DS_SALES_E2E) qua Modal và thêm cột động (NOTE_TXT)
- Tab Nạp Excel / CSV: tải file CSV xem trước 50 dòng & xác nhận nạp APPEND; tải file Excel (.xlsx) nạp UPSERT
- Tab Dữ liệu mẫu & Lịch sử đợt nạp: kiểm chứng dữ liệu đã cập nhật, trạng thái đợt nạp Đã xong và nút Hoàn tác
- Đồng bộ nguồn Report Studio -> mở /report-models tạo mô hình trên RECON_APP_DATASET -> xác nhận thấy RECON_DS_SALES_E2E và KHÔNG lộ RECON_USER
- Mở /runs/new -> bật Kho dữ liệu (Dataset) -> chọn SALES_E2E và kiểm chứng thẻ tóm tắt bảng vật lý
- Kiểm tra không tràn ngang/dọc (scrollWidth <= innerWidth, scrollHeight <= innerHeight) tại 1440×900 (Light & Dark) và 1366×768, 0 lỗi console/page/HTTP >= 400
"""

from __future__ import annotations

import json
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
import xlsxwriter
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine, text

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_template,
    recon_template_version,
    recon_user,
)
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


def _seed_external_src_db(src_path: Path) -> None:
    eng = create_engine(f"sqlite:///{src_path.as_posix()}")
    with eng.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE EXT_SALES ("
                "TXN_ID TEXT PRIMARY KEY, "
                "TXN_DATE TEXT NOT NULL, "
                "AMOUNT NUMERIC NOT NULL)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO EXT_SALES VALUES "
                "('INV001', '2026-11-01', 150000), "
                "('INV002', '2026-11-02', 280000)"
            )
        )
    eng.dispose()


def _write_xlsx_file(path: Path, headers: list[str], rows: list[list[Any]]) -> None:
    wb = xlsxwriter.Workbook(str(path))
    ws = wb.add_worksheet("Sheet1")
    for c_idx, h in enumerate(headers):
        ws.write(0, c_idx, h)
    for r_idx, row in enumerate(rows, start=1):
        for c_idx, val in enumerate(row):
            ws.write(r_idx, c_idx, val)
    wb.close()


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


@pytest.fixture
def live_datasets_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_catalog_cache()
    clear_perm_cache()

    app_db = tmp_path / "e2e_datasets_app.db"
    src_db = tmp_path / "e2e_datasets_src.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    _seed_external_src_db(src_db)

    csv_append_path = tmp_path / "batch_append.csv"
    csv_append_path.write_text(
        "TXN_ID,TXN_DATE,AMOUNT,NOTE_TXT\n"
        "INV001,2026-11-01,150000,Don hang 1\n"
        "INV002,2026-11-02,250000,Don hang 2\n"
        "INV003,2026-11-03,300000,Don hang 3\n",
        encoding="utf-8",
    )

    xlsx_upsert_path = tmp_path / "batch_upsert.xlsx"
    _write_xlsx_file(
        xlsx_upsert_path,
        ["TXN_ID", "TXN_DATE", "AMOUNT", "NOTE_TXT"],
        [
            ["INV002", "2026-11-02", 280000, "Cap nhat gia"],
            ["INV004", "2026-11-04", 420000, "Don hang moi"],
        ],
    )

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-datasets-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-datasets-playwright-secret")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    tmpl_cfg = json.loads(Path("samples/templates/DTP_HOA_DON_TAC_NGHIEP.json").read_text(encoding="utf-8"))

    with engine.begin() as conn:
        res_u = conn.execute(
            recon_user.insert().values(
                USERNAME="ds_e2e_owner",
                FULL_NAME="Dataset E2E Owner",
                PASSWORD_HASH=hash_password("Owner@123456"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        uid = int(res_u.inserted_primary_key[0])  # type: ignore[index]
        seed_perm_basics(engine, {uid: ["ADMIN", "TEMPLATE_OWNER"]}, conn=conn)

        ds_ext_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="SRC_E2E_SQLITE",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(src_db),
                    DEFAULT_SCHEMA="main",
                    CALL_TIMEOUT_S=60,
                    MAX_ROWS=10000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="ds_e2e_owner",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )

        tmpl_id = int(
            conn.execute(
                recon_template.insert().values(
                    CODE="TMPL_E2E_SALES",
                    NAME="Đối soát doanh thu E2E",
                    OWNER="ds_e2e_owner",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]  # type: ignore[index]
        )
        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tmpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                CONFIG_JSON=tmpl_cfg,
                DATA_SOURCE_ID=ds_ext_id,
                DRY_RUN_OK="Y",
                CREATED_BY="ds_e2e_owner",
                CREATED_AT=now,
                ACTIVATED_AT=now,
            )
        )
    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-datasets-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-datasets-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_datasets_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            server_log_file.flush()
            err_out = server_log_path.read_text(encoding="utf-8", errors="replace")
            server_log_file.close()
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
        raise RuntimeError("Live test server did not become ready within 20s")

    shot_dir_env = os.getenv("RECON_E2E_SCREENSHOT_DIR")
    shot_dir = Path(shot_dir_env) if shot_dir_env else (tmp_path / "screenshots")
    shot_dir.mkdir(parents=True, exist_ok=True)

    try:
        yield {
            "base_url": base_url,
            "shot_dir": shot_dir,
            "server_log_path": server_log_path,
            "csv_append_path": csv_append_path,
            "xlsx_upsert_path": xlsx_upsert_path,
        }
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        server_log_file.close()
        invalidate_catalog_cache()
        clear_perm_cache()


def test_datasets_master_detail_and_integrations_e2e(live_datasets_server: dict[str, Any]) -> None:
    base_url: str = live_datasets_server["base_url"]
    shot_dir: Path = live_datasets_server["shot_dir"]
    server_log_path: Path = live_datasets_server["server_log_path"]
    csv_append_path: Path = live_datasets_server["csv_append_path"]
    xlsx_upsert_path: Path = live_datasets_server["xlsx_upsert_path"]

    console_errors: list[str] = []
    page_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on(
            "console",
            lambda msg: console_errors.append(msg.text)
            if (msg.type == "error" and not _is_noise(msg.text))
            else None,
        )
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "response",
            lambda res: http_errors.append(f"{res.status} {res.url}")
            if (res.status >= 400 and not _is_noise(res.url))
            else None,
        )

        # 1. Đăng nhập và mở /datasets
        page.goto(f"{base_url}/login", wait_until="networkidle")
        page.locator("#login-username").fill("ds_e2e_owner")
        page.locator("#login-password").fill("Owner@123456")
        page.locator("#login-submit-btn").click()
        try:
            page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        except Exception as exc:
            srv_log = server_log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
            raise AssertionError(
                f"Login redirect timed out. url={page.url}, console={console_errors}, http={http_errors}, log=\n{srv_log}"
            ) from exc

        page.goto(f"{base_url}/datasets", wait_until="networkidle")
        page.wait_for_selector("#ds-page-root", timeout=15000)
        page.wait_for_selector("#ds-master-list:has-text('Chưa có Dataset nào')", timeout=10000)

        # 2. Tạo Dataset mới qua Modal (SALES_E2E -> RECON_DS_SALES_E2E)
        page.locator("#ds-open-create-btn").click()
        page.wait_for_selector("#ds-create-code:visible", timeout=10000)
        page.locator("#ds-create-code").fill("SALES_E2E")
        page.locator("#ds-create-name").fill("Doanh thu bán hàng E2E")
        _select_dmc_option(page, "#ds-create-write-mode", "UPSERT")
        page.locator("#ds-create-partition-col").fill("TXN_DATE")
        page.locator("#ds-create-bks-input").fill("TXN_ID")
        page.locator("#ds-create-submit-btn").click()

        page.wait_for_selector("#ds-detail-header:has-text('SALES_E2E')", timeout=15000)
        page.wait_for_selector("#ds-detail-header:has-text('RECON_DS_SALES_E2E')", timeout=10000)
        page.wait_for_selector("#ds-master-list:has-text('SALES_E2E')", timeout=10000)

        # Bổ sung cột động NOTE_TXT ngay tại Tab Cấu trúc cột
        page.locator("#ds-add-col-name").fill("NOTE_TXT")
        page.locator("#ds-add-col-label").fill("Ghi chú đơn hàng")
        page.locator("#ds-add-col-submit-btn").click()
        page.wait_for_selector("#ds-schema-table-slot:has-text('NOTE_TXT')", timeout=10000)

        # 3. Tab Nạp Excel / CSV: Xem trước & Nạp CSV ở chế độ APPEND, sau đó Nạp XLSX ở chế độ UPSERT
        page.get_by_role("tab", name="Nạp Excel / CSV").click()
        page.wait_for_selector("#ds-upload-file", timeout=5000)

        page.locator("#ds-upload-file input[type='file']").set_input_files(str(csv_append_path))
        page.wait_for_selector("#ds-preview-result-slot:has-text('Tổng đọc: 3 dòng')", timeout=15000)
        page.wait_for_selector("#ds-preview-result-slot:has-text('INV001')", timeout=10000)

        _select_dmc_option(page, "#ds-ingest-write-mode", "APPEND")
        page.locator("#ds-ingest-btn").click()
        page.wait_for_selector("#ds-preview-result-slot:has-text('Đã nạp thành công lô')", timeout=15000)
        page.wait_for_selector("#ds-detail-header:has-text('3 dòng đang lưu')", timeout=10000)

        # Tải tiếp file XLSX ở chế độ UPSERT (cập nhật INV002 từ 250000 -> 280000 và chèn mới INV004)
        page.locator("#ds-upload-file input[type='file']").set_input_files(str(xlsx_upsert_path))
        page.wait_for_selector("#ds-preview-result-slot:has-text('INV004')", timeout=15000)
        _select_dmc_option(page, "#ds-ingest-write-mode", "UPSERT")
        page.locator("#ds-ingest-btn").click()
        page.wait_for_selector("#ds-preview-result-slot:has-text('thêm 1, cập nhật 1')", timeout=15000)
        page.wait_for_selector("#ds-detail-header:has-text('4 dòng đang lưu')", timeout=10000)

        # 4. Kiểm tra Tab Dữ liệu mẫu & Lịch sử đợt nạp + chụp ảnh 1440×900 Light/Dark & 1366×768
        page.get_by_role("tab", name="Dữ liệu mẫu").click()
        page.wait_for_selector("#ds-sample-table-slot:has-text('INV004')", timeout=10000)
        sample_txt = page.locator("#ds-sample-table-slot").inner_text()
        assert "280000" in sample_txt
        assert "420000" in sample_txt

        # Đóng các toast thông báo đang hiển thị để chụp ảnh bảng dữ liệu mẫu rõ nét toàn bộ cột
        for close_btn in page.locator(".mantine-Notification-closeButton:visible").all():
            try:
                close_btn.click(timeout=1000)
            except Exception:
                pass
        page.wait_for_timeout(200)

        overflow_1440_light = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1440_light["sw"] <= overflow_1440_light["iw"], f"Overflow X 1440: {overflow_1440_light}"
        assert overflow_1440_light["sh"] <= overflow_1440_light["ih"], f"Overflow Y 1440: {overflow_1440_light}"
        page.screenshot(path=str(shot_dir / "datasets_master_detail_1440_light.png"))

        page.get_by_role("tab", name="Lịch sử đợt nạp").click()
        page.wait_for_selector("#ds-batches-table-slot:has-text('UPSERT')", timeout=10000)
        batches_txt = page.locator("#ds-batches-table-slot").inner_text()
        assert "APPEND" in batches_txt
        assert "đã xong" in batches_txt.lower()
        assert "Hoàn tác" in batches_txt

        # Kiểm chứng nút Hoàn tác mở Modal xác nhận chuẩn xác rồi đóng lại để giữ dữ liệu kiểm tra bước sau
        page.locator("#ds-batches-table-slot button", has_text="Hoàn tác").first.click()
        page.wait_for_selector("#ds-rollback-modal-confirm:visible", timeout=5000)
        page.locator("#ds-rollback-modal-cancel").click()
        page.wait_for_selector("#ds-rollback-modal-confirm", state="hidden", timeout=5000)

        # Kiểm tra Dark mode tại 1440×900
        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=5000,
        )
        overflow_1440_dark = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1440_dark["sw"] <= overflow_1440_dark["iw"]
        assert overflow_1440_dark["sh"] <= overflow_1440_dark["ih"]
        page.screenshot(path=str(shot_dir / "datasets_master_detail_1440_dark.png"))

        # Chuyển về Light mode & kiểm tra 1366×768
        page.locator("#app-color-scheme-toggle").click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=5000,
        )
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(250)
        overflow_1366 = page.evaluate(
            "() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, "
            "sh: document.documentElement.scrollHeight, ih: window.innerHeight})"
        )
        assert overflow_1366["sw"] <= overflow_1366["iw"], f"Overflow X 1366: {overflow_1366}"
        assert overflow_1366["sh"] <= overflow_1366["ih"], f"Overflow Y 1366: {overflow_1366}"
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(200)

        # 5. Đồng bộ nguồn Report Studio và xác nhận RECON_DS_SALES_E2E xuất hiện trên /report-models
        page.locator("#ds-sync-source-btn").click()
        page.wait_for_timeout(400)

        page.goto(f"{base_url}/report-models", wait_until="networkidle")
        page.wait_for_selector("#rm-center-create-btn", timeout=15000)
        page.locator("#rm-center-create-btn").click()
        page.wait_for_selector("#rm-center-create-code:visible", timeout=10000)
        page.locator("#rm-center-create-code").fill("MODEL_DS_SALES")
        page.locator("#rm-center-create-name").fill("Mô hình Doanh thu từ Kho dữ liệu")
        _select_dmc_option(page, "#rm-center-create-ds", "RECON_APP_DATASET")
        page.locator("#rm-center-create-submit").click()

        page.wait_for_selector("#rms-page", timeout=15000)
        page.wait_for_selector("#rms-add-table-btn", timeout=10000)
        page.locator("#rms-add-table-btn").click()
        page.wait_for_selector("button[aria-label='Thêm bảng RECON_DS_SALES_E2E vào mô hình']", timeout=15000)
        assert page.locator("button[aria-label='Thêm bảng RECON_USER vào mô hình']").count() == 0
        page.screenshot(path=str(shot_dir / "datasets_report_models_picker.png"))

        # 6. Mở /runs/new và xác nhận bộ chọn Kho dữ liệu (Dataset) hoạt động chuẩn
        page.goto(f"{base_url}/runs/new", wait_until="networkidle")
        page.wait_for_selector("#new-run-input-mode", timeout=15000)
        page.locator("#new-run-input-mode label", has_text="Kho dữ liệu (Dataset)").click()
        page.wait_for_selector("#new-run-dataset-select:visible", timeout=10000)
        _select_dmc_option(page, "#new-run-dataset-select", "SALES_E2E")
        page.wait_for_selector("#new-run-file-col:has-text('RECON_DS_SALES_E2E')", timeout=10000)
        page.wait_for_selector("#new-run-file-col:has-text('4 dòng')", timeout=10000)
        page.screenshot(path=str(shot_dir / "datasets_new_run_selector.png"))

        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not http_errors, f"HTTP errors >= 400: {http_errors}"
