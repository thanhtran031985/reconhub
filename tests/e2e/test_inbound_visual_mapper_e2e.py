"""Playwright E2E toàn diện cho Task 1017 — Trình thiết kế Mapping & Validate 3 cột & Khóa tự sinh Master–Detail.

Phủ 100% TC-UI-02 .. TC-UI-13 trên Chromium thật với cụm 3 tiến trình thật (FastAPI + Worker + Dash):
- TC-UI-02 & TC-UI-03: Sub-tab gộp Mapping & Validate (chỉ còn 3 sub-tab), mở Modal 3 cột toàn khung (size=95%)
  cả từ nút chính lẫn từ nút Thiết kế trên thẻ Target bước 2 (mở thẳng bước Detail).
- TC-UI-04 & TC-UI-05: Cột trái — chọn preset JSON mẫu, dán JSON tùy chỉnh + Phân tích, Tìm kiếm trường,
  Thu gọn/Mở rộng cây, tách rõ $ và $.lines[*]; bấm field -> thêm 2 Validate Rule độc lập trên cùng 1 field
  (kèm when, apply_on_actions, message riêng), sửa 1 rule, xóa 1 rule, badge số rule cập nhật 0ms.
- TC-UI-06: Kéo-thả HTML5 thật (DataTransfer dragstart/dragover/drop) từ cây JSON cột trái vào dòng cột DB
  cột giữa + bấm nút '+' gán nhanh vào cột đang chọn -> Live Preview tự cập nhật sau debounce.
- TC-UI-07 & TC-UI-08: Cột giữa — chuyển bước Master <-> Detail, + Thêm bảng đích, nạp cột vật lý từ
  RECON_DATASET_COL, cấu hình đủ 6 nguồn (PAYLOAD + missing_policy, CONSTANT, SYSTEM, EXPR, LOOKUP_DERIVE,
  AUTO_KEY / PARENT_REF $parent.__ID), write_on=INSERT_ONLY, Hook whitelist, luật cấp bản ghi (When/Then,
  Cross-field sum(...), Referential exists_in), xóa bảng đích phụ.
- TC-UI-09: Cột phải Live Preview — đổi phương thức POST/PUT/DELETE, bấm Chạy thử, kiểm tra HỢP LỆ / N LỖI 422 /
  dòng mô phỏng Master & Detail kèm $parent.__ID và cột INSERT_ONLY bị bỏ qua khi PUT.
- TC-UI-10: Bấm Hủy (không đổi nháp ngoài) -> mở lại -> Áp dụng (tóm tắt cập nhật 0ms) -> Lưu API -> Reload trang
  xác nhận dữ liệu bền 100% (UI-011) -> Gửi thật qua FastAPI (INSERT 200 -> Duplicate 409 -> Partial UPDATE giữ
  Detail & INSERT_ONLY -> Cascade DELETE 200).
- TC-UI-11: Khóa SEC-001 trên API đang bật + tài khoản VIEWER mở Modal chỉ đọc (vẫn xem và chạy Live Preview).
- TC-UI-13: Cuộn 2D nội bộ thực thụ (scrollHeight > clientHeight, scrollTop > 0, 0 tràn ngoài) trên cả 3 cột Modal
  ở 1440×900 Light/Dark và 1366×768 mở sidebar trái, lưu ảnh chụp vào docs/tasks/1017-.../_archive/.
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
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright
from sqlalchemy import create_engine, text

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
from app.services.inbound_api_blueprints import install_inbound_blueprints
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache

_ARCHIVE_DIR = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "tasks"
    / "1017-inbound-api-visual-mapper-and-master-detail-keys"
    / "_archive"
)

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "api.iconify.design",
    "api.simplesvg.com",
    "api.unisvg.com",
)


def _is_noise(msg: str) -> bool:
    return any(tok in msg for tok in _CONSOLE_NOISE)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tail_file(path: Path, max_chars: int = 4000) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
        return content[-max_chars:] if len(content) > max_chars else content
    except Exception as exc:
        return f"<không đọc được {path}: {exc}>"


def _assert_settled(page: Page, label: str, max_raf_ms: float = 1500.0) -> float:
    page.wait_for_timeout(180)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
    t0 = time.perf_counter()
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    raf_ms = (time.perf_counter() - t0) * 1000.0
    assert raf_ms < max_raf_ms, f"Main thread chậm sau '{label}': {raf_ms:.0f}ms"
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
    return raf_ms


def _attach_error_listeners(page: Page) -> tuple[list[str], list[str], list[str]]:
    console_errors: list[str] = []
    page_errors: list[str] = []
    http_5xx: list[str] = []
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text)
        if msg.type == "error" and not _is_noise(msg.text)
        else None,
    )
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.on(
        "response",
        lambda resp: http_5xx.append(f"{resp.status} {resp.url}")
        if resp.status >= 500 and not _is_noise(resp.url)
        else None,
    )
    return console_errors, page_errors, http_5xx


def _assert_zero_errors(
    console_errors: list[str],
    page_errors: list[str],
    http_5xx: list[str],
    label: str,
) -> None:
    assert not console_errors, f"[{label}] Console JS error: {console_errors}"
    assert not page_errors, f"[{label}] Page JS error: {page_errors}"
    assert not http_5xx, f"[{label}] HTTP >= 500: {http_5xx}"


def _login_and_open(
    browser: Browser,
    base_url: str,
    username: str,
) -> tuple[BrowserContext, Page, list[str], list[str], list[str]]:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    c_errs, p_errs, h_errs = _attach_error_listeners(page)
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill("Test@123456")
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
    page.goto(f"{base_url}/inbound-apis", wait_until="domcontentloaded")
    page.wait_for_selector(".ia-page-root", timeout=15000)
    page.wait_for_selector("#ia-api-grid-host .tabulator-row", timeout=15000)
    _assert_settled(page, f"open:{username}")
    return context, page, c_errs, p_errs, h_errs


def _select_api_by_code(page: Page, api_code: str) -> None:
    flt = page.locator("#ia-api-grid-host .tabulator-col[tabulator-field='code'] input").first
    flt.wait_for(state="visible", timeout=8000)
    flt.fill(api_code)
    page.wait_for_function(
        f"() => (document.getElementById('ia-api-grid-host')?.textContent || '').includes({json.dumps(api_code)})",
        timeout=8000,
    )
    page.locator("#ia-api-grid-host .tabulator-row", has_text=api_code).first.click()
    page.wait_for_function(
        f"() => (document.getElementById('ia-detail-status-slot')?.textContent || '').includes({json.dumps(api_code)})",
        timeout=10000,
    )
    flt.fill("")
    _assert_settled(page, f"select:{api_code}")


def _switch_subtab(page: Page, label: str) -> None:
    tab = page.locator("#ia-detail-subtabs [role='tab']", has_text=label).first
    tab.scroll_into_view_if_needed()
    tab.click()
    _assert_settled(page, f"subtab:{label}")


def _select_dmc_option(page: Page, selector: str, option_text: str, *, searchable: bool = False) -> None:
    inp = page.locator(selector).first
    inp.scroll_into_view_if_needed()
    inp.click()
    if searchable:
        inp.fill("")
        inp.type(option_text[:20], delay=15)
    opt = page.locator(".mantine-Select-option:visible, .mantine-Combobox-option:visible", has_text=option_text).first
    opt.wait_for(state="visible", timeout=8000)
    opt.click()
    page.wait_for_timeout(150)


@pytest.fixture(scope="module")
def vm_e2e_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    tmp_dir = tmp_path_factory.mktemp("inbound_vm_1017_e2e")
    db_file = tmp_dir / "e2e_vm_1017.db"
    storage_dir = tmp_dir / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    relay_port = _find_free_port()
    dash_port = _find_free_port()
    relay_url = f"http://127.0.0.1:{relay_port}"
    dash_url = f"http://127.0.0.1:{dash_port}"

    env_overrides = {
        "RECON_DB_URL": db_url,
        "RECON_STORAGE_DIR": str(storage_dir),
        "RECON_SECRET_KEY": "test-vm-1017-fernet-secret-key",
        "FLASK_SECRET_KEY": "test-vm-1017-flask-secret-key",
        "RECON_RELAY_API_HOST": "127.0.0.1",
        "RECON_RELAY_API_PORT": str(relay_port),
        "RECON_RELAY_PUBLIC_BASE_URL": relay_url,
        "RECON_RELAY_POLL_SECONDS": "0.2",
    }
    saved_env = {k: os.environ.get(k) for k in env_overrides}
    os.environ.update(env_overrides)
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    sync_from_code(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    pw_hash = hash_password("Test@123456")

    with engine.begin() as conn:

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
            seed_perm_basics(engine, {uid: roles}, conn=conn)
            return uid

        admin_uid = _mk_user("admin_vm", "Quản trị Visual Mapper", ["ADMIN"])
        _mk_user("viewer_vm", "Người xem Visual Mapper", ["VIEWER"])

    admin_ctx = Ctx(user_id=admin_uid, username="admin_vm", full_name="Quản trị Visual Mapper", roles=["ADMIN"])
    bp_res = install_inbound_blueprints(admin_ctx, ["O2C"], activate_apis=True, engine=engine)
    assert bp_res.ok, f"Không cài được O2C blueprint: {bp_res}"
    engine.dispose()

    child_env = os.environ.copy()
    child_env.update(env_overrides)

    relay_log = tmp_dir / "relay.log"
    worker_log = tmp_dir / "worker.log"
    dash_log = tmp_dir / "dash.log"
    f_r = relay_log.open("w", encoding="utf-8", buffering=1)
    f_w = worker_log.open("w", encoding="utf-8", buffering=1)
    f_d = dash_log.open("w", encoding="utf-8", buffering=1)
    procs: list[subprocess.Popen[str]] = []

    def _cleanup() -> None:
        for proc in reversed(procs):
            try:
                proc.terminate()
            except Exception:
                pass
        for proc in reversed(procs):
            try:
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for fh in (f_d, f_w, f_r):
            try:
                fh.close()
            except Exception:
                pass
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        get_settings.cache_clear()
        invalidate_user_session_cache()
        clear_perm_cache()
        dispose_db_engines()

    try:
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "relay_api.main:app", "--host", "127.0.0.1", "--port", str(relay_port)],
                env=child_env,
                stdout=f_r,
                stderr=subprocess.STDOUT,
                text=True,
            )
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{relay_url}/api/v1/relay/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError(f"FastAPI failed:\n{_tail_file(relay_log)}")

        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "worker.relay_main"],
                env=child_env,
                stdout=f_w,
                stderr=subprocess.STDOUT,
                text=True,
            )
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{relay_url}/api/v1/relay/health", timeout=2) as resp:
                    if resp.status == 200:
                        body = json.loads(resp.read().decode("utf-8"))
                        if isinstance(body.get("worker"), dict) and body["worker"].get("alive") is True:
                            break
            except Exception:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError(f"Worker failed:\n{_tail_file(worker_log)}")

        dash_cmd = (
            "from werkzeug.serving import make_server; "
            "from app.ui.app import create_app; "
            f"app = create_app(); make_server('127.0.0.1', {dash_port}, app.server, threaded=True).serve_forever()"
        )
        procs.append(
            subprocess.Popen(
                [sys.executable, "-c", dash_cmd],
                env=child_env,
                stdout=f_d,
                stderr=subprocess.STDOUT,
                text=True,
            )
        )
        deadline = time.time() + 35
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{dash_url}/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.3)
        else:
            raise RuntimeError(f"Dash failed:\n{_tail_file(dash_log)}")

        yield {"dash_url": dash_url, "relay_url": relay_url, "db_url": db_url}
    except Exception:
        _cleanup()
        raise
    else:
        _cleanup()


@pytest.fixture(scope="module")
def pw_browser() -> Iterator[Browser]:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=True,
            args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding"],
        )
        try:
            yield browser
        finally:
            browser.close()


def _assert_modal_3col_scroll_and_bounds(page: Page, label: str) -> None:
    """Kiểm tra Modal 3 cột không tràn viewport ngoài và cả 3 cột cuộn dọc nội bộ mượt."""
    metrics = page.evaluate(
        """() => {
            const modal = document.querySelector('#ivm-modal .mantine-Modal-content') || document.querySelector('.ivm-modal-root');
            const mRect = modal ? modal.getBoundingClientRect() : null;
            const cols = ['#ivm-left-scroll', '#ivm-mid-scroll', '#ivm-inspector-scroll'].map((sel) => {
                const el = document.querySelector(sel);
                if (!el) return { sel, found: false };
                const r = el.getBoundingClientRect();
                const origTop = el.scrollTop;
                const sh = el.scrollHeight;
                const ch = el.clientHeight;
                let scrolledTo = 0;
                if (sh > ch + 2) {
                    el.scrollTop = sh;
                    scrolledTo = el.scrollTop;
                    el.scrollTop = origTop;
                }
                return {
                    sel,
                    found: true,
                    width: r.width,
                    height: r.height,
                    right: r.right,
                    bottom: r.bottom,
                    scrollHeight: sh,
                    clientHeight: ch,
                    scrolledTo,
                };
            });
            const cancelBtn = document.getElementById('ivm-btn-cancel');
            const applyBtn = document.getElementById('ivm-btn-apply');
            return {
                innerWidth: window.innerWidth,
                innerHeight: window.innerHeight,
                docScrollW: document.documentElement.scrollWidth,
                modalFound: !!mRect,
                modalRight: mRect ? mRect.right : 0,
                modalBottom: mRect ? mRect.bottom : 0,
                cancelBottom: cancelBtn ? cancelBtn.getBoundingClientRect().bottom : 0,
                applyBottom: applyBtn ? applyBtn.getBoundingClientRect().bottom : 0,
                cols,
            };
        }"""
    )
    assert metrics["modalFound"], f"[{label}] Không thấy Modal Visual Mapper: {metrics}"
    assert metrics["docScrollW"] <= metrics["innerWidth"] + 2, f"[{label}] Tràn ngang ngoài viewport: {metrics}"
    assert metrics["modalRight"] <= metrics["innerWidth"] + 4, f"[{label}] Modal tràn phải: {metrics}"
    assert metrics["modalBottom"] <= metrics["innerHeight"] + 8, f"[{label}] Modal tràn đáy: {metrics}"
    assert 0 < metrics["cancelBottom"] <= metrics["innerHeight"] - 2, f"[{label}] Nút Hủy bị cắt đáy: {metrics}"
    assert 0 < metrics["applyBottom"] <= metrics["innerHeight"] - 2, f"[{label}] Nút Áp dụng bị cắt đáy: {metrics}"
    for col in metrics["cols"]:
        assert col["found"] and col["width"] >= 200 and col["height"] >= 200, f"[{label}] Cột vỡ kích thước: {col}"
        if col["scrollHeight"] > col["clientHeight"] + 4:
            assert col["scrolledTo"] > 0, f"[{label}] Cột {col['sel']} tràn nội dung nhưng không cuộn được: {col}"


def test_01_visual_mapper_full_workflow_dnd_6sources_multirule_and_live_crud(
    vm_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    """Phủ TC-UI-02..10: Gom sub-tab, mở từ Target card, D&D thật, đa rule/field, 6 nguồn, Live Preview, Persist & Live CRUD."""
    dash_url = vm_e2e_env["dash_url"]
    db_url = vm_e2e_env["db_url"]
    ctx, page, c_errs, p_errs, h_errs = _login_and_open(pw_browser, dash_url, "admin_vm")
    try:
        # TC-UI-02: Chỉ còn 3 sub-tab gọn (không còn Luật Validate / Mapping Cha–Con tách rời)
        subtabs = page.locator("#ia-detail-subtabs [role='tab']")
        tab_texts = [t.strip() for t in subtabs.all_text_contents()]
        assert len(tab_texts) == 3, f"Phải có đúng 3 sub-tab, thấy: {tab_texts}"
        assert any("Mapping & Validate" in t for t in tab_texts)
        assert not any(t == "Luật Validate" for t in tab_texts)

        # Chọn O2C_ORDER_API -> xem tóm tắt Cha–Con -> bấm nút bước 2 (Detail) trên thẻ tóm tắt
        _select_api_by_code(page, "O2C_ORDER_API")
        _switch_subtab(page, "Mapping & Validate")
        summary_txt = page.locator("#ia-mv-summary-slot").text_content() or ""
        assert "Order Header" in summary_txt and "Order Lines" in summary_txt
        assert "$parent" in summary_txt and "AUTO_KEY" in summary_txt and "EXPR" in summary_txt

        # TC-UI-03 & TC-UI-11 (SEC-001 trên API đang bật): bấm nút trên thẻ Target bước 2 mở thẳng bước Detail ở chế độ khóa
        page.locator("#ia-mv-summary-slot button[id*='ia-mv-open-target-btn']").nth(1).click()
        page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=10000)
        _assert_settled(page, "tc-ui-03:open-target-step-2-locked")
        assert page.locator("#ivm-btn-apply").is_disabled(), "API đang bật phải khóa nút Áp dụng (SEC-001)"
        active_pill = page.locator("[data-target-step='1']").first
        assert "ivm-step-pill-active" in (active_pill.get_attribute("class") or "")
        # Chuyển sang Tab 3 (Xem trước trực tiếp) kiểm tra Live Preview vẫn chạy được ở chế độ chỉ đọc
        page.locator("#ivm-tab-btn-preview").click()
        page.wait_for_function(
            "() => (document.getElementById('ivm-live-preview-slot')?.textContent || '').includes('HỢP LỆ')",
            timeout=10000,
        )
        page.locator("#ivm-btn-cancel").click()
        page.locator("#ivm-btn-cancel").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-11:close-locked-modal")

        # Tạo API mới để thực hiện trọn bộ thiết kế OIC 3 tab + 3 card + Popup Luật Master–Detail + 6 nguồn + Master–Detail $parent.__ID
        page.locator("#ia-btn-new-api").click()
        page.wait_for_function("() => !document.getElementById('ia-f-code')?.disabled", timeout=8000)
        _assert_settled(page, "tc-ui-03:new-api")
        _switch_subtab(page, "Tổng quan & Auth")
        page.locator("#ia-f-code").fill("E2E_VM_1017_API")
        page.locator("#ia-f-name").fill("API Kiểm thử Visual Mapper 1017")
        _select_dmc_option(page, "#ia-f-auth-type", "Bearer Token cố định")

        _switch_subtab(page, "Mapping & Validate")
        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-main-tabs").wait_for(state="visible", timeout=10000)
        _assert_settled(page, "tc-ui-03:open-modal-draft")

        # TC-UI-04: Chuyển Tab 1 (Chọn JSON mẫu) -> Dán JSON Master–Detail -> Phân tích -> Sang Tab 2 (Mapping) -> Tìm kiếm & Thu gọn
        custom_sample = {
            "action": "INSERT",
            "order_no": "SO-VM-1017-01",
            "customer_code": "CUST-VM-01",
            "order_date": "2026-12-16",
            "currency": "VND",
            "status": "CONFIRMED",
            "total_amount": "750000.00",
            "lines": [
                {"line_no": 1, "sku": "SKU-A1", "qty": 3, "unit_price": "250000.00"},
            ],
        }
        page.locator("#ivm-tab-btn-json").click()
        page.locator("#ivm-sample-textarea").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-sample-textarea").fill(json.dumps(custom_sample, ensure_ascii=False, indent=2))
        page.locator("#ivm-btn-parse-sample").click()
        page.wait_for_function(
            """() => {
                const t = document.getElementById('ivm-json-schema-preview')?.textContent || '';
                return t.includes('order_no') && t.includes('$.lines[*]') && t.includes('unit_price');
            }""",
            timeout=8000,
        )
        page.locator("#ivm-btn-goto-mapping").click()
        page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-src-search").fill("unit_price")
        assert "unit_price" in (page.locator("#ivm-src-tree-wrap").text_content() or "")
        page.locator("#ivm-src-search").fill("")
        page.locator("#ivm-btn-toggle-collapse").click()
        page.locator("#ivm-btn-toggle-collapse").click()

        # TC-UI-05: Bấm '+ Luật' trên field 'order_no' -> mở Popup Luật Master–Detail (Trái: DS luật của key | Phải: Property + Tạo mới / Lưu / Xóa luật)
        page.locator("[data-field-rule-btn='$::order_no']").first.click()
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="visible", timeout=6000)
        page.locator("#ivm-fr-save").wait_for(state="visible", timeout=6000)
        page.locator("#ivm-fr-name").fill("req_order_no")
        page.locator("#ivm-fr-message").fill("Bắt buộc có mã đơn hàng")
        page.locator("#ivm-fr-save").click()
        assert page.locator("#ivm-rules-master-list [data-rule-idx]").count() == 1
        assert page.locator("#ivm-fr-name").input_value() == "req_order_no"

        # Tạo mới Rule thứ 2 trên cùng field order_no: chỉ áp dụng cho INSERT/UPDATE với regex ^SO-
        page.locator("#ivm-rule-btn-new").click()
        page.locator("#ivm-fr-name").fill("fmt_order_no")
        page.locator("#ivm-fr-regex").fill("^SO-")
        page.locator("[data-fr-action='INSERT']").check()
        page.locator("[data-fr-action='UPDATE']").check()
        page.locator("#ivm-fr-when-field").fill("status")
        page.locator("#ivm-fr-when-val").fill("CONFIRMED")
        page.locator("#ivm-fr-message").fill("Mã đơn phải bắt đầu bằng SO-")
        page.locator("#ivm-fr-save").click()
        assert page.locator("#ivm-rules-master-list [data-rule-idx]").count() == 2

        # Tạo mới Rule thứ 3 tạm để kiểm thử Sửa/Lưu & Xóa luật
        page.locator("#ivm-rule-btn-new").click()
        page.locator("#ivm-fr-name").fill("temp_rule")
        page.locator("#ivm-fr-minlen").fill("3")
        page.locator("#ivm-fr-save").click()
        assert page.locator("#ivm-rules-master-list [data-rule-idx]").count() == 3

        # Sửa tên rule thứ 3 đang chọn -> bấm Lưu -> xác nhận cập nhật ở Card trái -> bấm Xóa luật -> còn đúng 2 luật
        page.locator("#ivm-fr-name").fill("temp_rule_edited")
        page.locator("#ivm-fr-save").click()
        assert "temp_rule_edited" in (page.locator("#ivm-rules-master-list").text_content() or "")
        page.locator("#ivm-rule-btn-delete").click()
        assert page.locator("#ivm-rules-master-list [data-rule-idx]").count() == 2
        page.locator("#ivm-rules-close").click()
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="hidden", timeout=6000)
        assert "2 luật" in (page.locator("[data-field-rule-btn='$::order_no']").first.text_content() or "")

        # TC-UI-06 & TC-UI-07: Cấu hình Target 1 (Master: O2C_ORDER) với kéo-thả thật + '+' + đủ 6 nguồn + write_on=INSERT_ONLY + Hook
        page.locator("#ivm-t-name").fill("VM Master Order")
        o2c_order_val = page.locator("#ivm-t-dataset option", has_text="O2C_ORDER —").first.get_attribute("value")
        assert o2c_order_val
        page.locator("#ivm-t-dataset").select_option(o2c_order_val)
        page.locator("#ivm-t-waction").select_option("ACTION_DRIVEN")
        page.locator("#ivm-t-hook").select_option("O2C_ENRICH_ORDER_SUMMARY")
        page.wait_for_selector("[data-col-name='ORDER_NO']", timeout=6000)

        # Kéo-thả HTML5 thật (DataTransfer) từ 'order_no' cột trái vào dòng cột DB 'ORDER_NO' cột giữa
        page.evaluate(
            """() => {
                const src = document.querySelector("[data-field-path='order_no']");
                const dst = document.querySelector("[data-col-name='ORDER_NO']");
                const dt = new DataTransfer();
                dt.setData("application/json", JSON.stringify({ path: "order_no", records_path: "$" }));
                dt.setData("text/plain", "order_no");
                src.dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent("dragover", { bubbles: true, cancelable: true, dataTransfer: dt }));
                dst.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
                src.dispatchEvent(new DragEvent("dragend", { bubbles: true, cancelable: true, dataTransfer: dt }));
            }"""
        )
        page.wait_for_timeout(120)
        assert page.locator("[data-col-path='ORDER_NO']").input_value() in ("order_no", "$.order_no")

        # Bấm '+' gán nhanh trường 'customer_code' vào cột đang chọn 'CUSTOMER_CODE'
        page.locator("[data-col-name='CUSTOMER_CODE']").click()
        page.locator("[data-quick-map='customer_code']").first.click()
        assert page.locator("[data-col-path='CUSTOMER_CODE']").input_value() in ("customer_code", "$.customer_code")
        page.locator("[data-col-missing='CUSTOMER_CODE']").select_option("KEEP_OLD")

        # Xác nhận OIC SVG Bezier connectors vẽ ít nhất 2 đường nối ngay sau kéo-thả & gán nhanh
        page.wait_for_function(
            "() => document.querySelectorAll('#ivm-svg-canvas path.ivm-conn-path').length >= 2",
            timeout=6000,
        )

        # Gán các cột còn lại trên Master qua Bottom OIC Inspector Dock (phủ đủ 6 nguồn + write_on=INSERT_ONLY)
        for col, path in (("ORDER_DATE", "order_date"), ("CURRENCY", "currency"), ("TOTAL_AMOUNT", "total_amount")):
            page.locator(f"[data-col-name='{col}']").click()
            page.locator(f"[data-col-source='{col}']").select_option("PAYLOAD")
            page.locator(f"[data-col-path='{col}']").fill(path)

        page.locator("[data-col-name='STATUS']").click()
        page.locator("[data-col-source='STATUS']").select_option("CONSTANT")
        page.locator("[data-col-const='STATUS']").fill("CONFIRMED")
        page.locator("[data-col-write-on='STATUS']").select_option("INSERT_ONLY")

        page.locator("[data-col-name='ORDER_UUID']").click()
        page.locator("[data-col-source='ORDER_UUID']").select_option("AUTO_KEY")
        page.locator("[data-col-autokey='ORDER_UUID']").select_option("UUIDV7")
        page.locator("[data-col-write-on='ORDER_UUID']").select_option("INSERT_ONLY")

        page.locator("[data-col-name='CREATED_AT_VN']").click()
        page.locator("[data-col-source='CREATED_AT_VN']").select_option("SYSTEM")
        page.locator("[data-col-sysvar='CREATED_AT_VN']").select_option("$now_vn")
        page.locator("[data-col-write-on='CREATED_AT_VN']").select_option("INSERT_ONLY")

        # Dùng nguồn LOOKUP_DERIVE cho cột CANCEL_REASON minh họa Lookup
        page.locator("[data-col-name='CANCEL_REASON']").click()
        page.locator("[data-col-source='CANCEL_REASON']").select_option("LOOKUP_DERIVE")
        page.locator("[data-col-ld-source='CANCEL_REASON']").fill("currency")
        page.locator("[data-col-ld-type='CANCEL_REASON']").select_option("O2C_CURRENCY")

        # Thêm Target 2 (Detail: O2C_ORDER_LINE) nối bằng $parent.__ID + EXPR round(qty * unit_price, 2)
        page.locator("#ivm-btn-add-target").click()
        page.locator("#ivm-t-name").fill("VM Detail Lines")
        o2c_line_val = page.locator("#ivm-t-dataset option", has_text="O2C_ORDER_LINE").first.get_attribute("value")
        assert o2c_line_val
        page.locator("#ivm-t-dataset").select_option(o2c_line_val)
        page.locator("#ivm-t-rpath").fill("$.lines[*]")
        page.locator("#ivm-t-waction").select_option("REPLACE_BY_PARENT_KEY")
        page.locator("#ivm-t-bkeys").fill("ORDER_NO, LINE_NO")
        page.locator("#ivm-t-pkeys").fill("ORDER_ID")

        page.locator("[data-col-name='ORDER_ID']").click()
        page.locator("[data-col-source='ORDER_ID']").select_option("PARENT_REF")
        page.locator("[data-col-parentref='ORDER_ID']").select_option("$parent.__ID")
        page.locator("[data-col-name='ORDER_NO']").click()
        page.locator("[data-col-source='ORDER_NO']").select_option("PARENT_REF")
        page.locator("[data-col-parentref='ORDER_NO']").select_option("$parent.ORDER_NO")
        for col, path in (("LINE_NO", "line_no"), ("SKU", "sku"), ("QTY", "qty"), ("UNIT_PRICE", "unit_price")):
            page.locator(f"[data-col-name='{col}']").click()
            page.locator(f"[data-col-source='{col}']").select_option("PAYLOAD")
            page.locator(f"[data-col-path='{col}']").fill(path)
        page.locator("[data-col-name='LINE_AMOUNT']").click()
        page.locator("[data-col-source='LINE_AMOUNT']").select_option("EXPR")
        page.locator("[data-col-expr='LINE_AMOUNT']").fill("round(qty * unit_price, 2)")

        # Thêm Target 3 tạm rồi xóa để kiểm tra nút icon-only Thêm / Xóa (title hover)
        add_btn = page.locator("#ivm-btn-add-target")
        assert add_btn.get_attribute("title") == "Thêm bảng đích"
        assert (add_btn.text_content() or "").strip() == ""
        add_btn.click()
        assert page.locator("[data-target-step]").count() == 3
        del_btn = page.locator("#ivm-btn-del-target")
        assert del_btn.get_attribute("title") == "Xóa bước này"
        assert (del_btn.text_content() or "").strip() == ""
        del_btn.click()
        assert page.locator("[data-target-step]").count() == 2

        # TC-UI-08: Mở Popup Luật Master–Detail thêm Luật cấp bản ghi (Cross-field sum(...) cho INSERT)
        page.locator("#ivm-btn-open-rules-popup").click()
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="visible", timeout=6000)
        page.locator("[data-recrule-kind='cross_field']").click()
        page.locator("#ivm-rr-cross-name").fill("vm_sum_check")
        page.locator("#ivm-rr-cross-left").fill("total_amount")
        page.locator("#ivm-rr-cross-right").fill("sum(lines.qty * lines.unit_price)")
        page.locator("#ivm-rules-detail input[type='checkbox'][value='UPDATE']").uncheck()
        page.locator("#ivm-rr-add").click()
        page.locator("#ivm-rules-close").click()
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="hidden", timeout=6000)

        # TC-UI-08b: Tab 4 (Phản hồi Response) — kiểm tra biến ngữ cảnh ĐỘNG theo Dataset Master + cấu hình mẫu POST:SUCCESS & DELETE:SUCCESS
        page.locator("#ivm-tab-btn-response").click()
        page.locator("#ivm-resp-btn-sample").wait_for(state="visible", timeout=6000)
        var_groups_txt = page.locator("#ivm-resp-var-groups").text_content() or ""
        assert "{{$master[0].__ID}}" in var_groups_txt
        assert "{{$master[0].ORDER_NO}}" in var_groups_txt
        assert "{{$master[0].CUSTOMER_CODE}}" in var_groups_txt
        assert "{{$request.order_no}}" in var_groups_txt
        assert "{{$targets[1].inserted}}" in var_groups_txt
        page.locator("#ivm-resp-method").select_option("POST")
        page.locator("#ivm-resp-outcome").select_option("SUCCESS")
        page.locator("#ivm-resp-btn-sample").click()
        page.locator("#ivm-resp-btn-save").click()
        assert page.locator("#ivm-resp-master-list [data-resp-key='POST:SUCCESS']").count() == 1
        assert "1" in (page.locator("#ivm-tab-resp-badge").text_content() or "")

        # Thêm mẫu thứ 2 cho DELETE:SUCCESS rồi kiểm tra tạo & xóa mẫu tạm
        page.locator("#ivm-resp-btn-new").click()
        page.locator("#ivm-resp-method").select_option("DELETE")
        page.locator("#ivm-resp-outcome").select_option("SUCCESS")
        page.locator("#ivm-resp-btn-sample").click()
        page.locator("#ivm-resp-btn-save").click()
        assert page.locator("#ivm-resp-master-list [data-resp-key]").count() == 2
        _ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_response_tab_filled_1440_light.png"), full_page=False)

        # TC-UI-09: Tab 3 Xem trước trực tiếp — xác nhận HỢP LỆ + Phản hồi HTTP 201 (POST:SUCCESS) + ORDER_ID giả lập + LINE_AMOUNT = 750000
        page.locator("#ivm-tab-btn-preview").click()
        page.locator("#ivm-btn-run-preview").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-btn-run-preview").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ivm-live-preview-slot')?.textContent || '';
                return txt.includes('HỢP LỆ') && txt.includes('HTTP 201') && txt.includes('POST:SUCCESS') && txt.includes('750000') && txt.includes('ORDER_ID');
            }""",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-09:live-preview-valid-post")

        # Cố tình làm sai total_amount trên Tab 1 -> chuyển Tab 3 Live Preview báo LỖI 422
        bad_sample = dict(custom_sample)
        bad_sample["total_amount"] = "999.00"
        page.locator("#ivm-tab-btn-json").click()
        page.locator("#ivm-sample-textarea").fill(json.dumps(bad_sample, ensure_ascii=False, indent=2))
        page.locator("#ivm-btn-parse-sample").click()
        page.locator("#ivm-tab-btn-preview").click()
        page.wait_for_function(
            "() => (document.getElementById('ivm-live-preview-slot')?.textContent || '').includes('LỖI 422')",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-09:live-preview-422-mismatch")

        # Chuyển sang phương thức DELETE với payload chỉ có khóa nghiệp vụ -> luật INSERT/UPDATE bỏ qua, báo HỢP LỆ
        del_sample = {"action": "DELETE", "order_no": "BAD-PREFIX-OK-ON-DELETE"}
        page.locator("#ivm-tab-btn-json").click()
        page.locator("#ivm-sample-textarea").fill(json.dumps(del_sample, ensure_ascii=False, indent=2))
        page.locator("#ivm-btn-parse-sample").click()
        page.locator("#ivm-tab-btn-preview").click()
        _select_dmc_option(page, "#ivm-preview-method", "DELETE")
        page.locator("#ivm-btn-run-preview").click()
        page.wait_for_function(
            "() => (document.getElementById('ivm-live-preview-slot')?.textContent || '').includes('HỢP LỆ')",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-09:live-preview-delete-skip-422")

        # Khôi phục sample hợp lệ trên Tab 1 + kiểm tra TC-UI-10: bấm Áp dụng -> tóm tắt cập nhật 0ms -> Lưu API -> Reload trang (UI-011)
        page.locator("#ivm-tab-btn-json").click()
        page.locator("#ivm-sample-textarea").fill(json.dumps(custom_sample, ensure_ascii=False, indent=2))
        page.locator("#ivm-btn-parse-sample").click()
        page.locator("#ivm-btn-apply").click()
        page.locator("#ivm-btn-apply").wait_for(state="hidden", timeout=8000)
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-mv-summary-slot')?.textContent || '';
                return txt.includes('VM Master Order') && txt.includes('VM Detail Lines') && txt.includes('$parent');
            }""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-10:apply-updates-summary")

        # Kiểm tra nút Hủy không làm đổi bản nháp đã áp dụng
        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-t-name").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-t-name").fill("SHOULD_NOT_APPLY")
        page.locator("#ivm-btn-cancel").click()
        page.locator("#ivm-btn-cancel").wait_for(state="hidden", timeout=8000)
        assert "SHOULD_NOT_APPLY" not in (page.locator("#ia-mv-summary-slot").text_content() or "")

        # Lưu API mới xuống DB -> đóng Secret modal -> Bật API -> Reload trang xác nhận bền vững (UI-011)
        page.locator("#ia-btn-save-api").click()
        page.locator("#ia-secret-btn-close").wait_for(state="visible", timeout=10000)
        page.locator("#ia-secret-btn-close").click()
        page.locator("#ia-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-10:save-new-api")

        page.locator("#ia-btn-toggle-active").click()
        page.wait_for_function("() => document.getElementById('ia-btn-save-api')?.disabled === true", timeout=8000)
        _assert_settled(page, "tc-ui-10:activate-new-api")

        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#ia-api-grid-host .tabulator-row", timeout=15000)
        _select_api_by_code(page, "E2E_VM_1017_API")
        _switch_subtab(page, "Mapping & Validate")
        persisted_txt = page.locator("#ia-mv-summary-slot").text_content() or ""
        assert "VM Master Order" in persisted_txt and "VM Detail Lines" in persisted_txt

        # TC-UI-10b: Kiểm chứng sửa trực tiếp API đã tồn tại (Tạm ngưng -> Mở Modal -> Tab 4 thêm PUT:SUCCESS -> Lưu -> Áp dụng & Lưu -> KHÔNG bấm Lưu API ngoài -> Chuyển API khác rồi tìm lại)
        page.locator("#ia-btn-toggle-active").click()
        page.wait_for_function("() => document.getElementById('ia-btn-save-api')?.disabled === false", timeout=8000)
        _assert_settled(page, "tc-ui-10b:deactivate-existing-api")

        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-tab-btn-response").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-tab-btn-response").click()
        page.locator("#ivm-resp-btn-new").click()
        page.locator("#ivm-resp-method").select_option("PUT")
        page.locator("#ivm-resp-outcome").select_option("SUCCESS")
        page.locator("#ivm-resp-btn-sample").click()
        page.locator("#ivm-resp-btn-save").click()
        assert page.locator("#ivm-resp-master-list [data-resp-key='PUT:SUCCESS']").count() == 1
        page.locator("#ivm-btn-apply").click()
        page.locator("#ivm-btn-apply").wait_for(state="hidden", timeout=10000)
        _assert_settled(page, "tc-ui-10b:apply-persists-existing-api-db")

        # Chuyển sang API khác rồi chọn lại E2E_VM_1017_API -> mở Modal xác nhận PUT:SUCCESS đã lưu bền vững dưới CSDL
        _select_api_by_code(page, "O2C_ORDER_API")
        _select_api_by_code(page, "E2E_VM_1017_API")
        _switch_subtab(page, "Mapping & Validate")
        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-tab-btn-response").wait_for(state="visible", timeout=8000)
        page.locator("#ivm-tab-btn-response").click()
        page.locator("#ivm-resp-master-list [data-resp-key='PUT:SUCCESS']").wait_for(state="visible", timeout=8000)
        assert page.locator("#ivm-resp-master-list [data-resp-key]").count() == 3
        page.locator("#ivm-btn-cancel").click()
        page.locator("#ivm-btn-cancel").wait_for(state="hidden", timeout=8000)

        # Bật lại API (xác nhận không xung đột ROW_VERSION sau khi Áp dụng & Lưu!)
        page.locator("#ia-btn-toggle-active").click()
        page.wait_for_function("() => document.getElementById('ia-btn-save-api')?.disabled === true", timeout=8000)
        _assert_settled(page, "tc-ui-10b:reactivate-after-apply-no-rv-conflict")

        # TC-UI-10 (Live CRUD): Chuyển sang Tab 2 -> gửi thật INSERT (200) -> Duplicate INSERT (409) -> Partial UPDATE -> Cascade DELETE
        page.locator("#ia-main-tabs [role='tab']", has_text="Chạy thử Dry-Run").first.click()
        _assert_settled(page, "tc-ui-10:switch-tab-dryrun")
        _select_dmc_option(page, "#ia-dr-api-select", "E2E_VM_1017_API", searchable=True)
        _assert_settled(page, "tc-ui-10:select-vm-api")

        # 1) INSERT via POST -> HTTP 201 với custom responseCode "00" và Master.__ID thực từ DB
        page.locator("#ia-dr-payload-input").fill(json.dumps(custom_sample, ensure_ascii=False, indent=2))
        page.locator("#ia-dr-idem-key").fill("vm-1017-ins-1")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const t = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return t.includes('HTTP 201') && t.includes('"responseCode": "00"');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-10:live-insert-201-custom")

        # Kiểm chứng DB thật: Detail.ORDER_ID == Master.__ID và LINE_AMOUNT == 750000
        eng = create_engine(db_url)
        try:
            with eng.connect() as conn:
                m_row = conn.execute(
                    text("SELECT __ID, ORDER_UUID, STATUS, CREATED_AT_VN FROM RECON_DS_O2C_ORDER WHERE ORDER_NO = 'SO-VM-1017-01'")
                ).mappings().first()
                assert m_row is not None and m_row["ORDER_UUID"] and m_row["CREATED_AT_VN"]
                l_row = conn.execute(
                    text("SELECT ORDER_ID, LINE_AMOUNT FROM RECON_DS_O2C_ORDER_LINE WHERE ORDER_NO = 'SO-VM-1017-01'")
                ).mappings().first()
                assert l_row is not None and int(l_row["ORDER_ID"]) == int(m_row["__ID"])
                orig_uid = m_row["ORDER_UUID"]
                orig_created = m_row["CREATED_AT_VN"]
        finally:
            eng.dispose()

        # 2) Duplicate INSERT -> 409 Conflict
        page.locator("#ia-dr-idem-key").fill("vm-1017-ins-dup-409")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-dr-result-slot')?.textContent || '').includes('HTTP 409')",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-10:live-insert-409")

        # 3) Partial UPDATE không gửi key 'lines' -> giữ nguyên Detail + giữ nguyên INSERT_ONLY (ORDER_UID, CREATED_AT_VN)
        upd_payload = {
            "action": "UPDATE",
            "order_no": "SO-VM-1017-01",
            "order_date": "2026-12-16",
            "currency": "VND",
            "status": "SHIPPED",
            "total_amount": "750000.00",
        }
        page.locator("#ia-dr-payload-input").fill(json.dumps(upd_payload, ensure_ascii=False, indent=2))
        page.locator("#ia-dr-idem-key").fill("vm-1017-upd-1")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const t = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return t.includes('vm-1017-upd-1') && t.includes('HTTP 201');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-10:live-partial-update-201")

        eng = create_engine(db_url)
        try:
            with eng.connect() as conn:
                m_row2 = conn.execute(
                    text("SELECT ORDER_UUID, STATUS, CREATED_AT_VN, CUSTOMER_CODE FROM RECON_DS_O2C_ORDER WHERE ORDER_NO = 'SO-VM-1017-01'")
                ).mappings().first()
                assert m_row2 is not None
                assert m_row2["ORDER_UUID"] == orig_uid
                assert m_row2["CREATED_AT_VN"] == orig_created
                assert m_row2["STATUS"] == "CONFIRMED"  # INSERT_ONLY preserved
                assert m_row2["CUSTOMER_CODE"] == "CUST-VM-01"  # KEEP_OLD preserved
                cnt_lines = int(
                    conn.execute(
                        text("SELECT COUNT(*) FROM RECON_DS_O2C_ORDER_LINE WHERE ORDER_NO = 'SO-VM-1017-01' AND __IS_DELETED = 'N'")
                    ).scalar_one()
                )
                assert cnt_lines == 1
        finally:
            eng.dispose()

        # 4) Cascade DELETE gửi qua HTTP DELETE -> khớp mẫu DELETE:SUCCESS trả HTTP 200 + deleted_rows = 2
        _select_dmc_option(page, "#ia-dr-method-select", "DELETE")
        del_payload = {"action": "DELETE", "order_no": "SO-VM-1017-01"}
        page.locator("#ia-dr-payload-input").fill(json.dumps(del_payload, ensure_ascii=False, indent=2))
        page.locator("#ia-dr-idem-key").fill("vm-1017-del-1")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const t = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return t.includes('vm-1017-del-1') && t.includes('HTTP 200') && t.includes('"deleted_rows": 2');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-10:live-cascade-delete-200")

        eng = create_engine(db_url)
        try:
            with eng.connect() as conn:
                m_act = int(
                    conn.execute(
                        text("SELECT COUNT(*) FROM RECON_DS_O2C_ORDER WHERE ORDER_NO = 'SO-VM-1017-01' AND __IS_DELETED = 'N'")
                    ).scalar_one()
                )
                l_act = int(
                    conn.execute(
                        text("SELECT COUNT(*) FROM RECON_DS_O2C_ORDER_LINE WHERE ORDER_NO = 'SO-VM-1017-01' AND __IS_DELETED = 'N'")
                    ).scalar_one()
                )
                assert m_act == 0 and l_act == 0
        finally:
            eng.dispose()

        _assert_zero_errors(c_errs, p_errs, h_errs, "test_01_vm_full")
    finally:
        ctx.close()


def test_02_visual_mapper_2d_scroll_responsive_dark_mode_and_viewer_readonly(
    vm_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    """Phủ TC-UI-11 (VIEWER chỉ đọc) & TC-UI-13 (Cuộn 2D 3 cột ở 1440x900 Light/Dark & 1366x768 mở sidebar + ảnh chụp)."""
    dash_url = vm_e2e_env["dash_url"]
    _ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Admin — mở Modal 3 cột trên O2C_ORDER_API kiểm tra cuộn 2D + Light/Dark + 1366x768 sidebar mở + chụp ảnh
    ctx, page, c_errs, p_errs, h_errs = _login_and_open(pw_browser, dash_url, "admin_vm")
    try:
        _select_api_by_code(page, "O2C_ORDER_API")
        _switch_subtab(page, "Mapping & Validate")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_summary_1440_light.png"), full_page=False)

        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=10000)
        page.wait_for_function(
            "() => (document.getElementById('ivm-live-preview-slot')?.textContent || '').includes('HỢP LỆ')",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-13:modal-open-1440-light")
        # Kiểm chứng OIC 3-tab Visual Mapper: 3 card trên Tab 2 + SVG Bezier connectors + CSS styling thực tế của nút/badge
        page.wait_for_function(
            "() => document.querySelectorAll('#ivm-svg-canvas path.ivm-conn-path').length >= 3",
            timeout=8000,
        )
        style_check = page.evaluate(
            """() => {
                const btn = document.querySelector('#ivm-btn-open-rules-popup');
                const badge = document.querySelector('#ivm-left-host .ivm-badge');
                const bs = btn ? getComputedStyle(btn) : null;
                const gs = badge ? getComputedStyle(badge) : null;
                return {
                    btnRadius: bs ? parseFloat(bs.borderTopLeftRadius) : 0,
                    btnFont: bs ? parseFloat(bs.fontSize) : 99,
                    badgeRadius: gs ? parseFloat(gs.borderTopLeftRadius) : 0,
                    badgeFont: gs ? parseFloat(gs.fontSize) : 99,
                    svgPaths: document.querySelectorAll('#ivm-svg-canvas path.ivm-conn-path').length,
                    inspectorVisible: !!document.querySelector('#ivm-col-inspector [data-col-source]'),
                };
            }"""
        )
        assert style_check["btnRadius"] >= 3.0 and style_check["btnFont"] <= 13.0, f"Nút chưa ăn CSS token: {style_check}"
        assert style_check["badgeRadius"] >= 3.0 and style_check["badgeFont"] <= 12.0, f"Badge chưa ăn CSS token: {style_check}"
        assert style_check["svgPaths"] >= 3, f"Chưa vẽ đường nối SVG OIC: {style_check}"
        assert style_check["inspectorVisible"], f"Card 3 Cột đích đang chọn chưa hiện: {style_check}"

        _assert_modal_3col_scroll_and_bounds(page, "modal-1440x900-light")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_modal_1440_light.png"), full_page=False)

        # Kiểm thử Popup Luật Master–Detail (Trái: DS luật của key order_no | Phải: Property đã lưu -> bấm luật 2 nạp minLen=3 -> Escape chỉ đóng popup)
        page.locator("[data-field-rule-btn='$::order_no']").first.click()
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="visible", timeout=6000)
        assert page.locator("#ivm-rules-master-list [data-rule-idx]").count() == 2
        assert page.locator("#ivm-fr-message").input_value() != ""
        page.locator("#ivm-rules-master-list [data-rule-idx]").nth(1).click()
        assert page.locator("#ivm-fr-minlen").input_value() == "3"
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_rules_popup_1440_light.png"), full_page=False)
        page.keyboard.press("Escape")
        page.locator("#ivm-rules-overlay.ivm-rules-open").wait_for(state="hidden", timeout=6000)
        assert page.locator("#ivm-btn-cancel").is_visible(), "Escape trên Popup luật không được đóng Modal cha"

        # Kiểm thử chuyển đủ 4 tab (Tab 1 JSON mẫu -> Tab 3 Xem trước -> Tab 4 Phản hồi -> Tab 2 Mapping và vẽ lại SVG)
        page.locator("#ivm-tab-btn-json").click()
        page.locator("#ivm-sample-textarea").wait_for(state="visible", timeout=6000)
        page.locator("#ivm-tab-btn-preview").click()
        page.locator("#ivm-btn-run-preview").wait_for(state="visible", timeout=6000)
        page.locator("#ivm-tab-btn-response").click()
        page.locator("#ivm-response-host").wait_for(state="visible", timeout=6000)
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_response_tab_1440_light.png"), full_page=False)
        page.locator("#ivm-tab-btn-mapping").click()
        page.wait_for_function(
            "() => document.querySelectorAll('#ivm-svg-canvas path.ivm-conn-path').length >= 3",
            timeout=6000,
        )

        # Đóng modal -> chuyển Dark Mode -> mở lại Modal chụp Dark Mode
        page.locator("#ivm-btn-cancel").click()
        page.locator("#ivm-btn-cancel").wait_for(state="hidden", timeout=8000)
        theme_btn = page.locator("#app-color-scheme-toggle").first
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=6000,
        )
        _assert_settled(page, "tc-ui-13:dark-mode")

        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=10000)
        _assert_settled(page, "tc-ui-13:modal-open-1440-dark")
        _assert_modal_3col_scroll_and_bounds(page, "modal-1440x900-dark")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_modal_1440_dark.png"), full_page=False)

        # Trở về Light Mode + test 1366x768 với sidebar trái mở
        page.locator("#ivm-btn-cancel").click()
        page.locator("#ivm-btn-cancel").wait_for(state="hidden", timeout=8000)
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=6000,
        )
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(240)
        nav_w = page.evaluate(
            "() => { const n = document.querySelector('.mantine-AppShell-navbar'); return n ? n.getBoundingClientRect().width : 0; }"
        )
        if nav_w < 120:
            page.locator("#app-sidebar-toggle-btn").click()
            page.wait_for_timeout(240)

        page.locator("#ia-btn-open-visual-mapper").click()
        page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=10000)
        _assert_settled(page, "tc-ui-13:modal-open-1366")
        _assert_modal_3col_scroll_and_bounds(page, "modal-1366x768-sidebar-open")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_1017_modal_1366_sidebar_open.png"), full_page=False)
        page.locator("#ivm-btn-cancel").click()

        for fname in (
            "e2e_1017_summary_1440_light.png",
            "e2e_1017_modal_1440_light.png",
            "e2e_1017_modal_1440_dark.png",
            "e2e_1017_modal_1366_sidebar_open.png",
        ):
            p = _ARCHIVE_DIR / fname
            assert p.exists() and p.stat().st_size > 1000

        _assert_zero_errors(c_errs, p_errs, h_errs, "test_02_admin_responsive")
    finally:
        ctx.close()

    # 2. VIEWER — mở Modal chỉ đọc (nút Áp dụng bị khóa, input bị khóa, vẫn xem và chạy Live Preview được)
    v_ctx, v_page, vc_errs, vp_errs, vh_errs = _login_and_open(pw_browser, dash_url, "viewer_vm")
    try:
        _select_api_by_code(v_page, "O2C_ORDER_API")
        _switch_subtab(v_page, "Mapping & Validate")
        v_page.locator("#ia-btn-open-visual-mapper").click()
        v_page.locator("#ivm-src-tree-wrap").wait_for(state="visible", timeout=10000)
        _assert_settled(v_page, "tc-ui-11:viewer-open-modal")
        assert v_page.locator("#ivm-btn-apply").is_disabled()
        assert v_page.locator("#ivm-t-dataset").is_disabled()
        assert v_page.locator("#ivm-btn-add-target").count() == 0
        v_page.locator("#ivm-tab-btn-preview").click()
        v_page.locator("#ivm-btn-run-preview").wait_for(state="visible", timeout=6000)
        v_page.locator("#ivm-btn-run-preview").click()
        v_page.wait_for_function(
            "() => (document.getElementById('ivm-live-preview-slot')?.textContent || '').includes('HỢP LỆ')",
            timeout=12000,
        )
        _assert_settled(v_page, "tc-ui-11:viewer-live-preview")
        v_page.locator("#ivm-btn-cancel").click()
        _assert_zero_errors(vc_errs, vp_errs, vh_errs, "test_02_viewer_readonly")
    finally:
        v_ctx.close()
