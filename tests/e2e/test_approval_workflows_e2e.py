"""Playwright E2E phủ 100% component có action cho Task 132:
- Trang /approval-workflows (Master–Detail, Dynamic Rule Builder, Visual Flow Canvas, Step Inspector, Dry-run Simulator, CRUD bền vững qua F5, Sáng/Tối, 1440×900 & 1366×768).
- Trang /ocr-documents (Nút Quy trình duyệt, lọc Chờ tôi duyệt & Bị trả về sửa, Thanh tiến độ ngang mode="tracker", Modal lịch sử vòng duyệt, khóa sửa khi IN_PROGRESS, Trình -> Thu hồi -> Trình -> Trả về sửa -> Trình lại Vòng 2 -> Duyệt Cấp 1 -> Duyệt Cấp 2 -> APPROVED + Outbound Webhook OCR_DOC_APPROVED).
- Đo phản hồi main thread (requestAnimationFrame < 1500 ms + hết .dash-spinner) sau mọi action.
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
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_role,
    recon_role_menu,
    recon_user,
    recon_user_role,
    recon_webhook_outbox,
    recon_webhook_subscription,
)
from app.repo import ocr as ocr_repo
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
    page.wait_for_timeout(220)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=12000)
    t0 = time.perf_counter()
    page.evaluate("() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))")
    raf_ms = (time.perf_counter() - t0) * 1000
    assert raf_ms < max_raf_ms, f"Main thread bị treo/chậm sau action '{label}': {raf_ms:.0f}ms"
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=12000)
    return raf_ms


def _login_as(page: Page, base_url: str, username: str, password: str = "Test@123456") -> None:
    page.goto("about:blank", wait_until="load")
    page.context.clear_cookies()
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill(password)
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)


def _select_dmc_option(page: Page, input_selector: str, option_text: str) -> None:
    inp = page.locator(input_selector).first
    inp.scroll_into_view_if_needed()
    inp.click()
    opt = page.locator(".mantine-Select-option:visible, .mantine-Combobox-option:visible", has_text=option_text).first
    opt.wait_for(state="visible", timeout=6000)
    opt.click()
    page.wait_for_timeout(120)


def _select_dmc_multi_option(page: Page, input_selector: str, option_text: str) -> None:
    inp = page.locator(input_selector).first
    inp.scroll_into_view_if_needed()
    inp.click()
    opt = page.locator(".mantine-MultiSelect-option:visible, .mantine-Combobox-option:visible", has_text=option_text).first
    opt.wait_for(state="visible", timeout=6000)
    opt.click()
    page.keyboard.press("Escape")
    page.wait_for_timeout(120)


@pytest.fixture
def live_approval_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    app_db = tmp_path / "e2e_approval.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{app_db.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-aw-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-aw-playwright-secret")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pw_hash = hash_password("Test@123456")

    with engine.begin() as conn:
        # Tạo thêm vai trò KTT
        ktt_role_id = pk_from_insert(
            conn.execute(
                recon_role.insert().values(
                    CODE="KTT",
                    NAME="Kế toán trưởng",
                    IS_SYSTEM="N",
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        )
        for m in ("dashboard", "ocr_documents", "notifications"):
            conn.execute(
                recon_role_menu.insert().values(
                    ROLE_ID=ktt_role_id,
                    MENU_CODE=m,
                    GRANTED_BY="system",
                    GRANTED_AT=now,
                )
            )

        # Tạo 4 user thật để test phân quyền & Maker-Checker nhiều cấp
        def _mk_user(uname: str, fname: str, roles: list[str]) -> int:
            uid = pk_from_insert(
                conn.execute(
                    recon_user.insert().values(
                        USERNAME=uname,
                        FULL_NAME=fname,
                        PASSWORD_HASH=pw_hash,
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
            std_roles = [r for r in roles if r != "KTT"]
            if std_roles:
                seed_perm_basics(engine, {uid: std_roles}, conn=conn)
            if "KTT" in roles:
                conn.execute(
                    recon_user_role.insert().values(
                        USER_ID=uid,
                        ROLE_ID=ktt_role_id,
                        ASSIGNED_BY="system",
                        ASSIGNED_AT=now,
                        CREATED_AT=now,
                    )
                )
            return uid

        _mk_user("aw_admin", "Quản trị Phê duyệt", ["ADMIN"])
        _mk_user("op_e2e", "Chuyên viên Vận hành", ["OPERATOR"])
        _mk_user("rev_e2e", "Kiểm soát Chứng từ", ["TEMPLATE_OWNER"])
        _mk_user("ktt_e2e", "Kế toán trưởng", ["KTT"])

        ocr_repo.seed_default_doc_types_if_empty(conn)

        # Tạo 1 chứng từ hóa đơn mẫu >= 60.000.000 để đi đủ 2 cấp
        bid = ocr_repo.create_batch(
            conn,
            {
                "BATCH_NO": "OCR-E2E-APPR-01",
                "DOC_TYPE_CODE": "INVOICE",
                "PROVIDER_ID": None,
                "CHANNEL_ID": None,
                "SOURCE_CHANNEL": "WEB_UI",
                "STATUS": "DONE",
                "TOTAL_FILES": 1,
                "DONE_FILES": 1,
                "FAILED_FILES": 0,
                "CREATED_BY": "op_e2e",
                "CREATED_AT": now,
                "FINISHED_AT": now,
            },
        )
        doc_id = ocr_repo.create_doc(
            conn,
            {
                "BATCH_ID": bid,
                "FILE_NAME": "hoa_don_e2e_60m.xml",
                "FILE_EXT": ".xml",
                "FILE_SIZE_BYTES": 1024,
                "FILE_SHA256": "sha-e2e-60m",
                "STORAGE_PATH": "",
                "SOURCE_KIND": "XML",
                "DOC_TYPE_CODE": "INVOICE",
                "EXTRACTION_METHOD": "XML_DIRECT",
                "HEADER_JSON": {
                    "doc_no": "HD-E2E-60M",
                    "doc_date": "2026-12-10",
                    "seller_name": "Cong ty TNHH Thiet bi E2E",
                    "seller_tax_code": "0100109106",
                    "subtotal_amount": "60000000",
                    "tax_amount": "0",
                    "total_amount": "60000000",
                },
                "VALIDATION_JSON": {"is_valid": True, "errors": [], "warnings": [], "flagged_line_nos": []},
                "CONFIDENCE_SCORE": "0.9900",
                "REVIEW_STATUS": "AUTO_OK",
                "APPROVAL_STATE": "NONE",
                "CREATED_BY": "op_e2e",
                "CREATED_AT": now,
                "UPDATED_BY": "op_e2e",
                "UPDATED_AT": now,
                "ROW_VERSION": 1,
            },
        )
        ocr_repo.replace_doc_lines(
            conn,
            doc_id,
            [
                {
                    "line_no": 1,
                    "item_code": "TB01",
                    "item_name": "He thong may chu",
                    "unit": "Bo",
                    "qty": "1",
                    "unit_price": "60000000",
                    "discount": "0",
                    "tax_rate": "0",
                    "line_amount": "60000000",
                    "needs_review": False,
                }
            ],
        )

        # Đăng ký Outbound Webhook cho OCR_DOC_APPROVED
        conn.execute(
            recon_webhook_subscription.insert().values(
                CODE="SUB_E2E_OCR_APPR",
                NAME="Webhook ERP E2E",
                TARGET_URL="https://erp.example.local/ocr-approved",
                EVENTS_JSON=["OCR_DOC_APPROVED"],
                PAYLOAD_MODE="STANDARD",
                DEST_AUTH_TYPE="NONE",
                SECRET_ENC="enc",
                ALLOW_PRIVATE_NET="Y",
                IS_ACTIVE="Y",
                TIMEOUT_SEC=10,
                MAX_RETRIES=3,
                CREATED_BY="aw_admin",
                CREATED_AT=now,
                UPDATED_BY="aw_admin",
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )

    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-aw-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-aw-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_aw_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [sys.executable, "-c", srv_code],
        env=srv_env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.3)
    else:
        proc.terminate()
        server_log_file.close()
        raise RuntimeError(f"Live server không khởi động kịp:\n{server_log_path.read_text(encoding='utf-8')}")

    try:
        yield {"base_url": base_url, "db_url": db_url, "doc_id": doc_id}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()
        dispose_db_engines()


def test_approval_workflows_and_ocr_multistep_e2e(live_approval_server: dict[str, Any]) -> None:
    base_url = live_approval_server["base_url"]
    db_url = live_approval_server["db_url"]
    doc_id = live_approval_server["doc_id"]

    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding"],
        )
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

        # =====================================================================
        # PHẦN 1: /approval-workflows — 100% component có action (ADMIN)
        # =====================================================================
        _login_as(page, base_url, "aw_admin")
        page.goto(f"{base_url}/approval-workflows?entity=OCR_DOC", wait_until="domcontentloaded")
        page.wait_for_selector(".aflow-node-trigger", timeout=15000)
        _assert_ui_responsive(page, "aw:initial-load")

        # Quy trình mẫu Nháp 2 cấp xuất hiện trong danh sách Master & Sơ đồ
        assert "WF_OCR_INVOICE_2STEP" in (page.locator("#aw-policy-list").text_content() or "")
        assert page.locator(".aflow-node-step").count() == 2

        # Hồi quy lỗi bấm Cấp 2 (có skip_condition) / Cấp 1 trên quy trình mẫu: KHÔNG xoay/lặp vô hạn!
        page.locator("[id*='aw-flow-select']").nth(1).click()
        page.wait_for_function(
            "() => (document.getElementById('aw-step-name')?.value || '').includes('Kế toán trưởng')",
            timeout=6000,
        )
        _assert_ui_responsive(page, "aw:select-seed-step2-with-skip")
        page.locator("[id*='aw-flow-select']").nth(0).click()
        page.wait_for_function(
            "() => (document.getElementById('aw-step-name')?.value || '').includes('Kiểm soát')",
            timeout=6000,
        )
        _assert_ui_responsive(page, "aw:select-seed-step1-back")

        # Kiểm thử bộ lọc Master (tìm kiếm + lọc trạng thái + làm mới)
        page.locator("#aw-search").fill("KHONG_TON_TAI_999")
        _assert_ui_responsive(page, "aw:search-empty")
        page.locator("#aw-search").fill("")
        _assert_ui_responsive(page, "aw:search-clear")
        _select_dmc_option(page, "#aw-filter-status", "Nháp")
        _assert_ui_responsive(page, "aw:filter-status-draft")
        _select_dmc_option(page, "#aw-filter-status", "Tất cả trạng thái")
        _assert_ui_responsive(page, "aw:filter-status-all")
        page.locator("#aw-btn-refresh").click()
        _assert_ui_responsive(page, "aw:refresh")

        # Tạo quy trình mới 2 cấp qua Visual Canvas + Step Inspector + Dynamic Rule Builder
        page.locator("#aw-btn-new").click()
        _assert_ui_responsive(page, "aw:btn-new")

        page.locator("#aw-input-code").fill("WF_E2E_2STEP")
        page.locator("#aw-input-name").fill("Quy trình E2E Hóa đơn 2 cấp")
        page.locator("#aw-input-priority").fill("1")
        _select_dmc_multi_option(page, "#aw-input-doc-types", "INVOICE")
        _assert_ui_responsive(page, "aw:select-doc-type")

        # Thêm rồi xóa 1 dòng điều kiện kích hoạt động
        page.locator("#aw-cond-add").click()
        _assert_ui_responsive(page, "aw:cond-add")
        page.locator("[id*='aw-cond-del']").first.click()
        _assert_ui_responsive(page, "aw:cond-del")

        # Sửa Cấp 1 trong Step Inspector
        page.locator("#aw-step-name").fill("Kiểm soát E2E")
        _select_dmc_multi_option(page, "#aw-step-approver-refs", "TEMPLATE_OWNER")
        _assert_ui_responsive(page, "aw:step1-edit")

        # Bấm nút [+] trên Canvas để chèn Cấp 2
        page.locator("[id*='aw-flow-insert']").last.click()
        page.wait_for_function("() => document.querySelectorAll('.aflow-node-step').length === 2", timeout=6000)
        _assert_ui_responsive(page, "aw:canvas-insert-step2")

        # Sửa Cấp 2: Vai trò KTT + Trả về Cấp liền trước + Điều kiện tự động SKIP khi total_amount < 50000000
        page.locator("#aw-step-name").fill("Kế toán trưởng E2E")
        _select_dmc_multi_option(page, "#aw-step-approver-refs", "KTT")
        _select_dmc_option(page, "#aw-step-sendback", "Cấp duyệt liền trước")
        page.locator("#aw-skip-add").click()
        _assert_ui_responsive(page, "aw:skip-add")
        _select_dmc_option(page, "[id*='aw-skip-field']", "(total_amount)")
        _select_dmc_option(page, "[id*='aw-skip-op']", "Nhỏ hơn (<)")
        page.locator("[id*='aw-skip-val']").first.fill("50000000")
        _assert_ui_responsive(page, "aw:skip-fill")

        # Chèn thử Cấp 3 -> Di chuyển lên -> Di chuyển xuống -> Xóa Cấp 3
        page.locator("[id*='aw-flow-insert']").last.click()
        page.wait_for_function("() => document.querySelectorAll('.aflow-node-step').length === 3", timeout=6000)
        _assert_ui_responsive(page, "aw:canvas-insert-step3")
        page.locator("[id*='aw-flow-move-up']").nth(2).click()
        _assert_ui_responsive(page, "aw:canvas-move-up")
        page.locator("[id*='aw-flow-move-down']").nth(1).click()
        _assert_ui_responsive(page, "aw:canvas-move-down")
        page.locator("[id*='aw-flow-delete']").nth(2).click()
        page.wait_for_function("() => document.querySelectorAll('.aflow-node-step').length === 2", timeout=6000)
        _assert_ui_responsive(page, "aw:canvas-delete-step3")

        # Chọn lại Cấp 1 trên Canvas để kiểm tra Inspector đồng bộ
        page.locator("[id*='aw-flow-select']").first.click()
        _assert_ui_responsive(page, "aw:canvas-select-step1")
        assert page.locator("#aw-step-name").input_value() == "Kiểm soát E2E"

        # Lưu quy trình -> F5 tải lại xác nhận bền vững (UI-011)
        page.locator("#aw-btn-save").click()
        page.wait_for_function(
            "() => ((document.getElementById('aw-feedback')?.textContent) || '').includes('Đã lưu')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "aw:save-policy")

        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".aflow-node-trigger", timeout=15000)
        assert "WF_E2E_2STEP" in (page.locator("#aw-policy-list").text_content() or "")
        page.locator("[id*='aw-policy-item']", has_text="WF_E2E_2STEP").first.click()
        page.wait_for_function(
            "() => document.getElementById('aw-input-code')?.value === 'WF_E2E_2STEP'",
            timeout=8000,
        )
        assert page.locator(".aflow-node-step").count() == 2
        _assert_ui_responsive(page, "aw:reload-verify-f5")

        # Mô phỏng thử (Dry-run) -> hóa đơn 20M sẽ SKIP Cấp 2 -> tô sáng trực tiếp Canvas
        page.locator("#aw-btn-open-dryrun").click()
        page.locator("#aw-dryrun-run").wait_for(state="visible", timeout=6000)
        _assert_ui_responsive(page, "aw:open-dryrun")
        page.locator("#aw-dryrun-amount").fill("20000000")
        page.locator("#aw-dryrun-run").click()
        _assert_ui_responsive(page, "aw:dryrun-run-wait")
        dryrun_txt = page.locator("#aw-dryrun-result").text_content() or ""
        canvas_txt = page.locator("#aw-flow-canvas").text_content() or ""
        assert page.locator(".aflow-node-step.sim-skipped").count() == 1, (
            f"Expected 1 sim-skipped. dryrun_result={dryrun_txt!r} | canvas={canvas_txt!r}"
        )
        assert page.locator(".aflow-node-step.sim-active").count() == 1
        _assert_ui_responsive(page, "aw:dryrun-run")
        page.locator("#aw-dryrun-clear").click()
        page.wait_for_function(
            "() => document.querySelectorAll('.aflow-node-step.sim-skipped').length === 0",
            timeout=6000,
        )
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)

        # Nhân bản -> Hủy xóa -> Xác nhận xóa bản sao
        page.locator("#aw-btn-clone").click()
        page.wait_for_function(
            "() => document.getElementById('aw-input-code')?.value === 'WF_E2E_2STEP_COPY'",
            timeout=8000,
        )
        _assert_ui_responsive(page, "aw:clone")
        page.locator("#aw-btn-delete-open").click()
        page.locator("#aw-delete-cancel").wait_for(state="visible", timeout=6000)
        page.locator("#aw-delete-cancel").click()
        _assert_ui_responsive(page, "aw:delete-cancel")
        page.locator("#aw-btn-delete-open").click()
        page.locator("#aw-delete-confirm").wait_for(state="visible", timeout=6000)
        page.locator("#aw-delete-confirm").click()
        page.wait_for_function(
            "() => !((document.getElementById('aw-policy-list')?.textContent) || '').includes('WF_E2E_2STEP_COPY')",
            timeout=8000,
        )
        _assert_ui_responsive(page, "aw:delete-confirm")

        # Chọn lại WF_E2E_2STEP và Bật quy trình -> kiểm chứng khóa sửa & xóa khi Đang bật!
        page.locator("[id*='aw-policy-item']", has_text="WF_E2E_2STEP").first.click()
        page.wait_for_function(
            "() => document.getElementById('aw-input-code')?.value === 'WF_E2E_2STEP'",
            timeout=8000,
        )
        page.locator("#aw-btn-toggle-active").click()
        page.wait_for_function(
            "() => ((document.getElementById('aw-btn-toggle-active')?.textContent) || '').includes('Tạm ngưng')",
            timeout=8000,
        )
        _assert_ui_responsive(page, "aw:toggle-active")
        assert "đã khóa chỉnh sửa và xóa" in (page.locator("#aw-active-lock-banner").text_content() or "")
        assert page.locator("#aw-btn-save").is_disabled()
        assert page.locator("#aw-btn-delete-open").is_disabled()
        assert page.locator("#aw-input-name").is_disabled()
        assert page.locator("[id*='aw-flow-insert']").count() == 0
        # Vẫn bấm chọn được Cấp 2 để xem chi tiết ở chế độ chỉ đọc
        page.locator("[id*='aw-flow-select']").nth(1).click()
        page.wait_for_function(
            "() => (document.getElementById('aw-step-name')?.value || '').includes('Kế toán trưởng E2E')",
            timeout=6000,
        )
        _assert_ui_responsive(page, "aw:active-select-step2-readonly")
        # Tạm ngưng -> mở khóa sửa & xóa -> Bật lại cho Phần 2
        page.locator("#aw-btn-toggle-active").click()
        page.wait_for_function(
            "() => !document.getElementById('aw-btn-save')?.disabled",
            timeout=8000,
        )
        assert not page.locator("#aw-btn-delete-open").is_disabled()
        _assert_ui_responsive(page, "aw:pause-unlocks")
        page.locator("#aw-btn-toggle-active").click()
        page.wait_for_function(
            "() => ((document.getElementById('aw-btn-toggle-active')?.textContent) || '').includes('Tạm ngưng')",
            timeout=8000,
        )
        _assert_ui_responsive(page, "aw:re-activate")

        # Kiểm tra layout 1440×900 (Light + Dark) & 1366×768 không tràn ngang
        for vw, vh, scheme in [(1440, 900, "light"), (1440, 900, "dark"), (1366, 768, "light")]:
            page.set_viewport_size({"width": vw, "height": vh})
            page.evaluate(f"() => document.documentElement.setAttribute('data-mantine-color-scheme', '{scheme}')")
            page.wait_for_timeout(150)
            overflow_x = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow_x, f"/approval-workflows tràn ngang ở {vw}x{vh} ({scheme})"
        page.set_viewport_size({"width": 1440, "height": 900})

        # =====================================================================
        # PHẦN 2: /ocr-documents — Luồng phê duyệt nhiều cấp đa người dùng
        # =====================================================================
        # Admin kiểm tra nút Quy trình duyệt trên /ocr-documents mở Modal 2 tab (không nút cấu hình, Tab 1 sơ đồ ngang không scroll)
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-btn-open-workflows").wait_for(state="visible", timeout=15000)
        page.locator("#ocr-btn-approval-submit").wait_for(state="visible", timeout=15000)
        page.locator("#ocr-btn-open-workflows").click()
        page.locator("#ocr-approval-history-content").wait_for(state="visible", timeout=8000)
        preview_modal_txt = page.locator("#ocr-approval-history-content").text_content() or ""
        assert "QUY TRÌNH DỰ KIẾN" in preview_modal_txt
        assert "WF_E2E_2STEP" in preview_modal_txt
        assert "Mở trang cấu hình quy trình" not in preview_modal_txt
        # Kiểm chứng Tab 1 sơ đồ ngang không bị cuộn dọc trong Modal
        preview_overflow_y = page.evaluate(
            """() => {
                const body = document.querySelector('#ocr-approval-history-modal .mantine-Modal-content');
                return body ? (body.scrollHeight > body.clientHeight + 2) : false;
            }"""
        )
        assert not preview_overflow_y, "Tab Sơ đồ luồng dự kiến trong Modal không được phát sinh scroll dọc"
        _assert_ui_responsive(page, "ocr:admin-workflow-preview-modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)

        # 1. Operator trình -> khóa sửa -> bấm Quy trình duyệt xem sơ đồ PENDING & Track Log -> Thu hồi -> Trình lại
        _login_as(page, base_url, "op_e2e")
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-btn-approval-submit").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "ocr:op-open")

        # Kiểm chứng không có diễn giải thừa 'Sẵn sàng trình theo quy trình' & nút Trình nằm cùng 1 hàng với Lưu nháp
        assert "Sẵn sàng trình theo quy trình" not in (page.locator("#ocr-doc-detail-panel").text_content() or "")
        save_box = page.locator("#ocr-btn-save-doc").bounding_box()
        submit_box = page.locator("#ocr-btn-approval-submit").bounding_box()
        assert save_box is not None and submit_box is not None
        assert abs(save_box["y"] - submit_box["y"]) < 10, (
            f"Nút Trình phê duyệt ({submit_box['y']}) không cùng hàng với Lưu nháp ({save_box['y']})"
        )

        page.locator("#ocr-btn-approval-submit").click()
        page.locator("#ocr-btn-approval-recall").wait_for(state="visible", timeout=10000)
        assert page.locator("#ocr-btn-save-doc").is_disabled()
        assert "đã khóa chỉnh sửa dữ liệu" not in (page.locator("#ocr-doc-detail-panel").text_content() or "")
        _assert_ui_responsive(page, "ocr:op-submit")

        # Mở Modal 2 tab xem sơ đồ luồng ngang không scroll + chuyển sang Tab Track Log
        page.locator("#ocr-btn-open-workflows").click()
        page.locator("#ocr-approval-history-content").wait_for(state="visible", timeout=8000)
        modal_txt = page.locator("#ocr-approval-history-content").text_content() or ""
        assert "WF_E2E_2STEP" in modal_txt
        assert "Đang chờ phê duyệt (PENDING) tại Cấp 1" in modal_txt
        assert "rev_e2e" in modal_txt
        assert "Mở trang cấu hình quy trình" not in modal_txt
        flow_overflow_y = page.evaluate(
            """() => {
                const body = document.querySelector('#ocr-approval-history-modal .mantine-Modal-content');
                return body ? (body.scrollHeight > body.clientHeight + 2) : false;
            }"""
        )
        assert not flow_overflow_y, "Tab Sơ đồ luồng phê duyệt trong Modal không được phát sinh scroll dọc"
        # Chuyển sang Tab 2: Nhật ký tiến trình từng bước (Track Log)
        page.locator("#ocr-approval-history-content [role='tab']", has_text="Track Log").click()
        page.locator("#ocr-approval-history-content .aflow-history-row").first.wait_for(state="visible", timeout=5000)
        _assert_ui_responsive(page, "ocr:open-workflow-tracklog-modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)

        # Cũng kiểm tra icon xem nhanh trên thanh tracker strip
        page.locator("#ocr-approval-open-modal").click()
        page.locator("#ocr-approval-history-content").wait_for(state="visible", timeout=8000)
        assert "WF_E2E_2STEP" in (page.locator("#ocr-approval-history-content").text_content() or "")
        _assert_ui_responsive(page, "ocr:open-history-modal")
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)

        # Thu hồi trình -> mở khóa -> Trình lại
        page.locator("#ocr-btn-approval-recall").click()
        page.locator("#ocr-approval-action-confirm").wait_for(state="visible", timeout=6000)
        page.locator("#ocr-approval-action-comment").fill("Bổ sung ghi chú trước khi trình")
        page.locator("#ocr-approval-action-confirm").click()
        page.locator("#ocr-btn-approval-submit").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "ocr:op-recall")

        page.locator("#ocr-btn-approval-submit").click()
        page.locator("#ocr-btn-approval-recall").wait_for(state="visible", timeout=10000)
        assert page.locator("#ocr-btn-save-doc").is_disabled()
        _assert_ui_responsive(page, "ocr:op-resubmit-1")

        # 2. Reviewer (TEMPLATE_OWNER) lọc Chờ tôi duyệt -> Trả về sửa
        _login_as(page, base_url, "rev_e2e")
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-pending-my-approval-badge").wait_for(state="visible", timeout=15000)
        page.wait_for_function(
            "() => ((document.getElementById('ocr-pending-my-approval-badge')?.textContent) || '').includes('(1)')",
            timeout=15000,
        )
        assert "(1)" in (page.locator("#ocr-pending-my-approval-badge").text_content() or "")
        page.locator("#ocr-pending-my-approval-badge").click()
        _assert_ui_responsive(page, "ocr:rev-filter-pending")

        page.locator("#ocr-btn-approval-sendback").wait_for(state="visible", timeout=10000)
        page.locator("#ocr-btn-approval-sendback").click()
        page.locator("#ocr-approval-action-comment").wait_for(state="visible", timeout=6000)
        page.locator("#ocr-approval-action-comment").fill("Đề nghị kiểm tra lại ngày hóa đơn")
        page.locator("#ocr-approval-action-confirm").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-approval-tracker-wrap')?.textContent) || '').includes('Trả về sửa')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "ocr:rev-sendback")

        # 3. Operator mở lại -> thấy Trình lại vòng 2 -> bấm Trình lại
        _login_as(page, base_url, "op_e2e")
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-btn-approval-submit").wait_for(state="visible", timeout=15000)
        assert "vòng 2" in (page.locator("#ocr-btn-approval-submit").text_content() or "").lower()
        page.locator("#ocr-btn-approval-submit").click()
        page.locator("#ocr-btn-approval-recall").wait_for(state="visible", timeout=10000)
        assert page.locator("#ocr-btn-save-doc").is_disabled()
        _assert_ui_responsive(page, "ocr:op-resubmit-round2")

        # 4. Reviewer duyệt Cấp 1 -> chuyển sang Cấp 2 (KTT)
        _login_as(page, base_url, "rev_e2e")
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-btn-approval-approve").wait_for(state="visible", timeout=15000)
        page.locator("#ocr-btn-approval-approve").click()
        page.locator("#ocr-approval-action-confirm").wait_for(state="visible", timeout=6000)
        page.locator("#ocr-approval-action-confirm").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-approval-tracker-wrap')?.textContent) || '').includes('Kế toán trưởng E2E')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "ocr:rev-approve-step1")

        # 5. KTT duyệt Cấp 2 -> hoàn tất APPROVED + bắn Webhook OCR_DOC_APPROVED
        _login_as(page, base_url, "ktt_e2e")
        page.goto(f"{base_url}/ocr-documents?doc_id={doc_id}", wait_until="domcontentloaded")
        page.locator("#ocr-btn-approval-approve").wait_for(state="visible", timeout=15000)
        page.locator("#ocr-btn-approval-approve").click()
        page.locator("#ocr-approval-action-comment").wait_for(state="visible", timeout=6000)
        page.locator("#ocr-approval-action-comment").fill("Đồng ý phê duyệt thanh toán")
        page.locator("#ocr-approval-action-confirm").click()
        page.wait_for_function(
            "() => ((document.getElementById('ocr-doc-badges-bar')?.textContent) || '').includes('Đã duyệt')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "ocr:ktt-approve-step2-final")

        browser.close()

    # Xác nhận Webhook OCR_DOC_APPROVED đã được phát đúng 1 lần khi Cấp 2 hoàn tất
    chk_eng = create_engine(db_url)
    try:
        with chk_eng.connect() as conn:
            wb_rows = conn.execute(select(recon_webhook_outbox)).mappings().fetchall()
            assert len(wb_rows) == 1
            assert wb_rows[0]["EVENT_TYPE"] == "OCR_DOC_APPROVED"
    finally:
        chk_eng.dispose()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert bad_responses == [], f"HTTP >= 400 responses: {bad_responses}"
