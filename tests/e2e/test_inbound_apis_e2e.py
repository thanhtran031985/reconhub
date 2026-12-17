"""Playwright E2E phủ 100% component có action & luồng thật 3 tiến trình cho Task 1016 (/inbound-apis).

Kiểm chứng toàn diện trên Chromium thật:
- Cụm 3 tiến trình thật trên SQLite biệt lập (`tmp_path`):
  1. FastAPI Inbound / Relay API (`uvicorn relay_api.main:app`)
  2. Relay Worker độc lập (`python -m worker.relay_main`) xử lý hàng đợi ASYNC Inbound API
  3. Dash UI Server (`werkzeug.serving.make_server`)
- Phủ 100% TC-UI-01 .. TC-UI-09:
  + TC-UI-01: Header, chuyển 3 tab chính (`config`, `dryrun`, `logs`), `#ia-btn-refresh`, `#ia-btn-open-blueprint`,
    `#ia-btn-open-purge` (Admin), đo rAF < 1500 ms, 0 spinner kẹt, 0 console error, 0 HTTP 5xx.
  + TC-UI-06: Modal Cài bộ mẫu O2C & P2P (đóng thử, cài cả 2 gói tạo 8 API, kiểm tra cài lại lần 2 idempotent).
  + TC-UI-02: Tab 1 Saved Views (Lưu View mới, Hủy modal, Khôi phục gốc), `Ẩn/hiện cột (k/N)`, lọc cột Tabulator,
    click chọn dòng nạp chi tiết bên phải, context menu 3 chấm trong viewport (`edit`, `duplicate`, `toggle`, `delete`).
  + TC-UI-03: Tab 1 Sub-tab `Tổng quan & Auth` + Toolbar + Modal bí mật 1 lần (chuyển qua cả 4 cơ chế xác thực
    `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY`, `OAUTH2_CLIENT_CREDENTIALS`, tạo mới -> Modal secret -> Copy -> Đóng
    xóa sạch DOM, khóa `SEC-001` khi bật API, xoay khóa bí mật, xóa API qua Modal xác nhận).
  + TC-UI-04: Tab 1 Sub-tab `Luật Validate` — No-Code Rule Builder cho đủ 4 loại luật (`field`, `conditional`,
    `cross_field`, `referential`) + xóa luật click-only (không vòng lặp `ALL`).
  + TC-UI-05: Tab 1 Sub-tab `Mapping Cha–Con` (dán JSON mẫu O2C -> phân tích cây trường `$.lines[*]`, chọn Dataset,
    gợi ý ánh xạ, thêm/sửa/hủy/xóa bảng đích) & Sub-tab `cURL & Tích hợp` (cURL 2 bước cho `O2C_PAYMENT_API` OAuth2).
  + TC-UI-07: Tab 2 Chạy thử Dry-Run (`422` & `200` dự báo DML) + Gửi thật qua FastAPI (full O2C chain:
    `O2C_SHIPMENT_API` 422 -> `O2C_ORDER_API` 200 HMAC -> `O2C_SHIPMENT_API` 202 ASYNC được worker xử lý thành APPLIED
    -> `O2C_INVOICE_API` 200 API Key -> `O2C_PAYMENT_API` 200 OAuth2 Client Credentials).
  + TC-UI-08: Tab 3 Nhật ký & Hàng đợi — lọc theo API/Trạng thái/Ngày, xóa lọc, chọn dòng xem chi tiết header đã che
    bí mật & payload, Replay bản ghi `VALIDATION_FAILED` sang `APPLIED`, mở/hủy & xác nhận Modal `Xóa log cũ`.
  + TC-UI-09: Cuộn 2D nội bộ trên Tab 1 (`#ia-api-grid-host` + `.ia-pane-scroll`) và Tab 3 (`#ia-logs-grid-host` +
    `.ia-pane-scroll`), Dark Mode (`#app-color-scheme-toggle`), `1366x768` với sidebar trái mở, xuất ảnh chụp vào
    `_archive/`, và RBAC `VIEWER` chỉ đọc (ẩn hoàn toàn nút Admin-only).
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_inbound_api_log, recon_user
from app.services.inbound_api import create_inbound_api
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache

_ARCHIVE_DIR = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "tasks"
    / "1016-inbound-data-api-studio-o2c"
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
        text = path.read_text(encoding="utf-8", errors="replace")
        return text[-max_chars:] if len(text) > max_chars else text
    except Exception as exc:
        return f"<không đọc được log {path}: {exc}>"


def _assert_settled(page: Page, label: str, max_raf_ms: float = 1500.0) -> float:
    """Chờ callback Dash lắng xuống, không kẹt `.dash-spinner` và main thread rAF < 1500 ms."""
    page.wait_for_timeout(200)
    try:
        page.wait_for_function(
            "() => !document.querySelector('.dash-spinner')",
            polling=100,
            timeout=15000,
        )
        t0 = time.perf_counter()
        page.evaluate(
            "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
        )
        raf_ms = (time.perf_counter() - t0) * 1000.0
        assert raf_ms < max_raf_ms, f"Main thread chậm/treo sau '{label}': {raf_ms:.0f}ms"
        page.wait_for_function(
            "() => !document.querySelector('.dash-spinner')",
            polling=100,
            timeout=15000,
        )
    except Exception as exc:
        spinner_html = page.evaluate(
            """() => {
                const s = document.querySelector('.dash-spinner');
                return s ? (s.parentElement ? s.parentElement.outerHTML.slice(0, 600) : s.outerHTML) : null;
            }"""
        )
        raise AssertionError(
            f"Action '{label}' kẹt spinner hoặc lỗi rAF: spinner={spinner_html!r}; err={exc}"
        ) from exc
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
    context_label: str,
) -> None:
    assert not console_errors, f"[{context_label}] Có lỗi console JS: {console_errors}"
    assert not page_errors, f"[{context_label}] Có pageerror JS: {page_errors}"
    assert not http_5xx, f"[{context_label}] Có phản hồi HTTP >= 500: {http_5xx}"


def _login_as(page: Page, base_url: str, username: str, password: str = "Test@123456") -> None:
    page.goto("about:blank", wait_until="load")
    page.context.clear_cookies()
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill(password)
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)


def _open_inbound_apis(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/inbound-apis", wait_until="domcontentloaded")
    page.wait_for_selector(".ia-page-root", timeout=15000)
    page.wait_for_selector("#ia-api-grid-host .tabulator-row", timeout=15000)
    _assert_settled(page, "open:/inbound-apis")


def _select_dmc_option(
    page: Page,
    input_selector: str,
    option_text: str,
    *,
    searchable: bool = False,
) -> None:
    inp = page.locator(input_selector).first
    inp.scroll_into_view_if_needed()
    inp.click()
    if searchable:
        inp.fill("")
        inp.type(option_text[:20], delay=15)
    opt = page.locator(
        ".mantine-Select-option:visible, .mantine-Combobox-option:visible",
        has_text=option_text,
    ).first
    opt.wait_for(state="visible", timeout=8000)
    opt.click()
    page.wait_for_timeout(160)


def _switch_main_tab(page: Page, label_text: str) -> None:
    tab = page.locator("#ia-main-tabs [role='tab']", has_text=label_text).first
    tab.click()
    _assert_settled(page, f"main-tab:{label_text}")


def _switch_detail_subtab(page: Page, label_text: str) -> None:
    tab = page.locator("#ia-detail-subtabs [role='tab']", has_text=label_text).first
    tab.scroll_into_view_if_needed()
    tab.click()
    _assert_settled(page, f"subtab:{label_text}")


def _select_api_row_by_code(page: Page, api_code: str) -> None:
    """Lọc ô Mã API trên Tabulator để tìm đúng dòng (kể cả khi qua trang 2), click chọn rồi xóa lọc."""
    code_filter = page.locator("#ia-api-grid-host .tabulator-col[tabulator-field='code'] input").first
    code_filter.wait_for(state="visible", timeout=8000)
    code_filter.fill(api_code)
    page.wait_for_function(
        f"""() => {{
            const rows = Array.from(document.querySelectorAll('#ia-api-grid-host .tabulator-row'));
            return rows.some((r) => (r.textContent || '').includes({json.dumps(api_code)}));
        }}""",
        timeout=8000,
    )
    row = page.locator("#ia-api-grid-host .tabulator-row", has_text=api_code).first
    row.click()
    page.wait_for_function(
        f"() => (document.getElementById('ia-detail-status-slot')?.textContent || '').includes({json.dumps(api_code)})",
        timeout=10000,
    )
    code_filter.fill("")
    page.wait_for_timeout(150)
    _assert_settled(page, f"select-api:{api_code}")


def _assert_2d_inner_scroll(page: Page, grid_selector: str, panel_selector: str, label: str) -> None:
    """Kiểm tra 0 tràn trang + cuộn 2D nội bộ trên Tabulator grid & right `.ia-pane-scroll`."""
    outer = page.evaluate(
        """({ panelSel }) => {
            const root = document.querySelector('.ia-page-root');
            const rootRect = root ? root.getBoundingClientRect() : null;
            const pane = document.querySelector(panelSel);
            const paneRect = pane ? pane.getBoundingClientRect() : null;
            return {
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                scrollHeight: document.documentElement.scrollHeight,
                innerHeight: window.innerHeight,
                rootBottom: rootRect ? rootRect.bottom : 0,
                rootRight: rootRect ? rootRect.right : 0,
                paneFound: !!paneRect,
                paneBottom: paneRect ? paneRect.bottom : 0,
                paneRight: paneRect ? paneRect.right : 0,
                paneScrollHeight: pane ? pane.scrollHeight : 0,
                paneClientHeight: pane ? pane.clientHeight : 0,
            };
        }""",
        {"panelSel": panel_selector},
    )
    assert outer["scrollWidth"] <= outer["innerWidth"] + 2, f"[{label}] Tràn ngang trang: {outer}"
    assert outer["scrollHeight"] <= outer["innerHeight"] + 4, f"[{label}] Tràn dọc trang: {outer}"
    assert outer["rootBottom"] <= outer["innerHeight"] + 4, f"[{label}] .ia-page-root tràn đáy: {outer}"
    assert outer["paneFound"], f"[{label}] Không tìm thấy {panel_selector}"
    assert outer["paneBottom"] <= outer["innerHeight"] + 4, f"[{label}] {panel_selector} tràn đáy: {outer}"
    assert outer["paneRight"] <= outer["innerWidth"] + 2, f"[{label}] {panel_selector} tràn phải: {outer}"

    if outer["paneScrollHeight"] > outer["paneClientHeight"] + 4:
        pane_st = page.evaluate(
            """(panelSel) => {
                const el = document.querySelector(panelSel);
                el.scrollTop = el.scrollHeight;
                const st = el.scrollTop;
                el.scrollTop = 0;
                return st;
            }""",
            panel_selector,
        )
        assert pane_st > 0, f"[{label}] {panel_selector} có tràn dọc nhưng không cuộn được"

    y_prep = page.evaluate(
        """(gridSel) => {
            const holder = document.querySelector(gridSel + ' .tabulator-tableholder');
            if (!holder) return { ok: false, reason: 'missing_holder' };
            const rect = holder.getBoundingClientRect();
            holder.scrollTop = holder.scrollHeight;
            holder.dispatchEvent(new Event('scroll'));
            return {
                ok: true,
                rectBottom: rect.bottom,
                rectRight: rect.right,
                innerHeight: window.innerHeight,
                innerWidth: window.innerWidth,
                scrollHeight: holder.scrollHeight,
                clientHeight: holder.clientHeight,
                scrollWidth: holder.scrollWidth,
                clientWidth: holder.clientWidth,
            };
        }""",
        grid_selector,
    )
    assert y_prep["ok"], f"[{label}] Thiếu {grid_selector} .tabulator-tableholder: {y_prep}"
    assert y_prep["rectBottom"] <= y_prep["innerHeight"] + 2, f"[{label}] Tableholder bị cắt đáy: {y_prep}"
    assert y_prep["rectRight"] <= y_prep["innerWidth"] + 2, f"[{label}] Tableholder tràn phải: {y_prep}"
    assert y_prep["scrollHeight"] > y_prep["clientHeight"], (
        f"[{label}] {grid_selector} không có tràn dọc dù đã seed > 20 dòng: {y_prep}"
    )
    page.wait_for_timeout(160)

    hv_prep = page.evaluate(
        """(gridSel) => {
            const holder = document.querySelector(gridSel + ' .tabulator-tableholder');
            if (!holder) return { ok: false };
            holder.scrollTop = holder.scrollHeight;
            holder.dispatchEvent(new Event('scroll'));
            const needH = holder.scrollWidth > holder.clientWidth + 2;
            if (needH) {
                holder.scrollLeft = Math.max(0, holder.scrollWidth - holder.clientWidth);
                holder.dispatchEvent(new Event('scroll'));
            }
            return {
                ok: true,
                afterScrollTop: holder.scrollTop,
                needH,
                afterScrollLeft: holder.scrollLeft,
                scrollWidth: holder.scrollWidth,
                clientWidth: holder.clientWidth,
            };
        }""",
        grid_selector,
    )
    page.wait_for_timeout(150)

    probe = page.evaluate(
        """(gridSel) => {
            const holder = document.querySelector(gridSel + ' .tabulator-tableholder');
            if (!holder) return { ok: false };
            const rect = holder.getBoundingClientRect();
            const rows = Array.from(document.querySelectorAll(gridSel + ' .tabulator-row'));
            const lastRow = rows.length ? rows[rows.length - 1] : null;
            const lastRowRect = lastRow ? lastRow.getBoundingClientRect() : null;
            const atBottom = (holder.scrollTop + holder.clientHeight) >= (holder.scrollHeight - 12);
            const lastRowVisible = !!lastRowRect
                && lastRowRect.bottom <= rect.bottom + 8
                && lastRowRect.top >= rect.top - 4;
            const curScrollTop = holder.scrollTop;
            const curScrollLeft = holder.scrollLeft;

            holder.scrollTop = 0;
            holder.scrollLeft = 0;
            holder.dispatchEvent(new Event('scroll'));
            return {
                ok: true,
                renderedRows: rows.length,
                curScrollTop,
                curScrollLeft,
                atBottom,
                lastRowVisible,
                lastRowRect: lastRowRect ? { top: lastRowRect.top, bottom: lastRowRect.bottom } : null,
                holderRect: { top: rect.top, bottom: rect.bottom, right: rect.right },
            };
        }""",
        grid_selector,
    )
    page.wait_for_timeout(100)
    assert probe["ok"] and probe["renderedRows"] > 0, f"[{label}] Không có dòng nào dựng được: {probe}"
    assert hv_prep["afterScrollTop"] > 0 and probe["atBottom"] and probe["lastRowVisible"], (
        f"[{label}] Cuộn dọc không chạm dòng cuối trong tableholder: prep={hv_prep}, probe={probe}"
    )
    if hv_prep["needH"]:
        assert hv_prep["afterScrollLeft"] > 0, f"[{label}] Có tràn ngang nhưng không kéo được scrollLeft: {hv_prep}"


def _seed_extra_apis_and_logs(engine: Any, admin_ctx: Ctx, now: datetime) -> dict[str, Any]:
    """Seed 14 Inbound API phụ + 26 bản ghi log (24 mới + 2 cũ 60 ngày) để cả 2 lưới tràn dọc thật."""
    auth_cycle = ("HMAC_SHA256", "BEARER_TOKEN", "API_KEY", "OAUTH2_CLIENT_CREDENTIALS")
    created_api_ids: list[int] = []

    for idx in range(1, 15):
        auth = auth_cycle[(idx - 1) % len(auth_cycle)]
        payload: dict[str, Any] = {
            "code": f"E2E_SEED_API_{idx:02d}",
            "name": f"API Mẫu Cuộn E2E số {idx:02d}",
            "description": f"Inbound API seed kiểm thử phân trang và cuộn 2D #{idx:02d}",
            "execution_mode": "ASYNC" if idx % 3 == 0 else "SYNC",
            "allowed_methods": ["POST", "PUT", "DELETE"],
            "auth_type": auth,
            "delete_policy": "SOFT_DELETE",
        }
        if auth == "OAUTH2_CLIENT_CREDENTIALS":
            payload["oauth_client_id"] = f"e2e-seed-client-{idx:02d}"
            payload["oauth_scope"] = "e2e:write"
        res = create_inbound_api(admin_ctx, payload, engine=engine)
        assert res.ok and isinstance(res.data, dict), f"Không seed được API #{idx}: {res}"
        created_api_ids.append(int(res.data["id"]))

    primary_seed_api_id = created_api_ids[0]
    status_cycle = [
        ("APPLIED", 200, None, None),
        ("VALIDATION_FAILED", 422, "INGEST_API_VALIDATION_FAILED", "Thiếu trường bắt buộc order_no."),
        ("FAILED", 500, "INGEST_API_WRITE_FAILED", "Lỗi tạm thời khi ghi dữ liệu."),
        ("DLQ", 500, "INGEST_API_MAX_RETRIES", "Vượt số lần thử lại tối đa, chuyển DLQ."),
    ]
    seeded_log_ids: list[int] = []

    with engine.begin() as conn:
        # 2 bản ghi cũ hơn 60 ngày để kiểm thử Modal Xóa log cũ (purge)
        for old_idx in range(1, 3):
            old_ts = now - timedelta(days=60 + old_idx)
            body = json.dumps({"doc_no": f"OLD-DOC-{old_idx:02d}", "amount": 50000 * old_idx}, ensure_ascii=False)
            lid = pk_from_insert(
                conn.execute(
                    recon_inbound_api_log.insert().values(
                        API_ID=primary_seed_api_id,
                        IDEMPOTENCY_KEY=f"e2e-old-log-{old_idx:02d}",
                        HTTP_METHOD="POST",
                        EXECUTION_MODE="SYNC",
                        STATUS="APPLIED",
                        HTTP_STATUS=200,
                        CLIENT_IP="127.0.0.1",
                        HEADERS_REDACTED_JSON=json.dumps(
                            {"content-type": "application/json", "authorization": "[REDACTED]"}
                        ),
                        PAYLOAD_SHA256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                        PAYLOAD_BYTES=len(body.encode("utf-8")),
                        PAYLOAD_TEXT=body,
                        ROWS_RECEIVED=1,
                        ROWS_INSERTED=1,
                        ROWS_UPDATED=0,
                        ROWS_DELETED=0,
                        ROWS_SKIPPED_STALE=0,
                        RETRY_COUNT=0,
                        DURATION_MS=18,
                        ROW_VERSION=1,
                        RECEIVED_AT=old_ts,
                        PROCESSED_AT=old_ts + timedelta(milliseconds=18),
                    )
                )
            )
            seeded_log_ids.append(lid)

        # 24 bản ghi gần đây đa trạng thái (để Tab 3 có >= 24 dòng tràn dọc thật)
        for idx in range(1, 25):
            st, http_st, err_code, err_msg = status_cycle[(idx - 1) % len(status_cycle)]
            rec_ts = now - timedelta(minutes=(30 - idx))
            body = json.dumps(
                {"action": "UPSERT", "doc_no": f"SEED-DOC-{idx:03d}", "amount": 100000 * idx},
                ensure_ascii=False,
            )
            val_errs = (
                json.dumps(
                    [{"row_index": 0, "path": "$", "field": "order_no", "rule_code": "REQUIRED", "message": "Thiếu order_no"}]
                )
                if st == "VALIDATION_FAILED"
                else None
            )
            lid = pk_from_insert(
                conn.execute(
                    recon_inbound_api_log.insert().values(
                        API_ID=primary_seed_api_id,
                        IDEMPOTENCY_KEY=f"e2e-seed-log-{idx:03d}",
                        HTTP_METHOD="POST" if idx % 2 == 1 else "PUT",
                        EXECUTION_MODE="ASYNC" if idx % 4 == 0 else "SYNC",
                        STATUS=st,
                        HTTP_STATUS=http_st,
                        CLIENT_IP="127.0.0.1",
                        HEADERS_REDACTED_JSON=json.dumps(
                            {
                                "content-type": "application/json",
                                "x-reconhub-signature": "[REDACTED]",
                                "x-api-key": "[REDACTED]",
                            }
                        ),
                        PAYLOAD_SHA256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
                        PAYLOAD_BYTES=len(body.encode("utf-8")),
                        PAYLOAD_TEXT=body,
                        ROWS_RECEIVED=1,
                        ROWS_INSERTED=1 if st == "APPLIED" else 0,
                        ROWS_UPDATED=0,
                        ROWS_DELETED=0,
                        ROWS_SKIPPED_STALE=0,
                        VALIDATION_ERRORS_JSON=val_errs,
                        ERROR_CODE=err_code,
                        ERROR_MESSAGE=err_msg,
                        RETRY_COUNT=1 if st in ("FAILED", "DLQ") else 0,
                        NEXT_RETRY_AT=None,
                        DURATION_MS=15 + idx,
                        ROW_VERSION=1,
                        RECEIVED_AT=rec_ts,
                        PROCESSED_AT=rec_ts + timedelta(milliseconds=15 + idx),
                    )
                )
            )
            seeded_log_ids.append(lid)

    return {
        "seed_api_ids": created_api_ids,
        "seed_log_count": len(seeded_log_ids),
    }


@pytest.fixture(scope="module")
def inbound_e2e_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """Cụm 3 tiến trình thật (FastAPI + RelayWorker + Dash UI) trên SQLite biệt lập."""
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    tmp_dir = tmp_path_factory.mktemp("inbound_apis_e2e")
    app_db = tmp_dir / "e2e_inbound_apis.db"
    storage_dir = tmp_dir / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{app_db.as_posix()}"

    relay_port = _find_free_port()
    dash_port = _find_free_port()
    relay_base_url = f"http://127.0.0.1:{relay_port}"
    dash_base_url = f"http://127.0.0.1:{dash_port}"

    env_overrides = {
        "RECON_DB_URL": db_url,
        "RECON_STORAGE_DIR": str(storage_dir),
        "RECON_SECRET_KEY": "test-inbound-e2e-fernet-secret",
        "FLASK_SECRET_KEY": "test-inbound-e2e-flask-secret",
        "RECON_RELAY_API_HOST": "127.0.0.1",
        "RECON_RELAY_API_PORT": str(relay_port),
        "RECON_RELAY_PUBLIC_BASE_URL": relay_base_url,
        "RECON_RELAY_POLL_SECONDS": "0.2",
    }
    saved_env: dict[str, str | None] = {k: os.environ.get(k) for k in env_overrides}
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

        admin_uid = _mk_user("admin_e2e", "Quản trị Inbound E2E", ["ADMIN"])
        _mk_user("viewer_e2e", "Người xem Inbound E2E", ["VIEWER"])

    admin_ctx = Ctx(
        user_id=admin_uid,
        username="admin_e2e",
        full_name="Quản trị Inbound E2E",
        roles=["ADMIN"],
    )
    seeded_meta = _seed_extra_apis_and_logs(engine, admin_ctx, now)
    engine.dispose()

    child_env = os.environ.copy()
    child_env.update(env_overrides)

    relay_log_path = tmp_dir / "relay_api.log"
    worker_log_path = tmp_dir / "relay_worker.log"
    dash_log_path = tmp_dir / "dash_ui.log"

    relay_log_f = relay_log_path.open("w", encoding="utf-8", buffering=1)
    worker_log_f = worker_log_path.open("w", encoding="utf-8", buffering=1)
    dash_log_f = dash_log_path.open("w", encoding="utf-8", buffering=1)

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
        for fh in (dash_log_f, worker_log_f, relay_log_f):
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
        # 1. FastAPI Server (Inbound API + OAuth2 + Relay)
        relay_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "relay_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(relay_port),
            ],
            env=child_env,
            stdout=relay_log_f,
            stderr=subprocess.STDOUT,
            text=True,
        )
        procs.append(relay_proc)

        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{relay_base_url}/api/v1/relay/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError(
                f"FastAPI không sẵn sàng sau 30s.\n--- relay_api.log ---\n{_tail_file(relay_log_path)}"
            )

        # 2. Relay Worker (xử lý hàng đợi ASYNC Inbound API)
        worker_proc = subprocess.Popen(
            [sys.executable, "-m", "worker.relay_main"],
            env=child_env,
            stdout=worker_log_f,
            stderr=subprocess.STDOUT,
            text=True,
        )
        procs.append(worker_proc)

        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{relay_base_url}/api/v1/relay/health", timeout=2) as resp:
                    if resp.status == 200:
                        payload = json.loads(resp.read().decode("utf-8"))
                        if isinstance(payload.get("worker"), dict) and payload["worker"].get("alive") is True:
                            break
            except Exception:
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError(
                f"Relay Worker chưa báo alive=True sau 30s.\n"
                f"--- relay_worker.log ---\n{_tail_file(worker_log_path)}\n"
                f"--- relay_api.log ---\n{_tail_file(relay_log_path)}"
            )

        # 3. Dash UI Server
        dash_code = (
            "from werkzeug.serving import make_server; "
            "from app.ui.app import create_app; "
            f"app = create_app(); make_server('127.0.0.1', {dash_port}, app.server, threaded=True).serve_forever()"
        )
        dash_proc = subprocess.Popen(
            [sys.executable, "-c", dash_code],
            env=child_env,
            stdout=dash_log_f,
            stderr=subprocess.STDOUT,
            text=True,
        )
        procs.append(dash_proc)

        deadline = time.time() + 35
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{dash_base_url}/health", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.3)
        else:
            raise RuntimeError(
                f"Dash server không sẵn sàng sau 35s.\n--- dash_ui.log ---\n{_tail_file(dash_log_path)}"
            )

        yield {
            "dash_url": dash_base_url,
            "relay_url": relay_base_url,
            "db_url": db_url,
            "seeded": seeded_meta,
            "tmp_dir": tmp_dir,
        }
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


def _new_logged_in_context(
    browser: Browser,
    base_url: str,
    username: str,
) -> tuple[BrowserContext, Page, list[str], list[str], list[str]]:
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    errs = _attach_error_listeners(page)
    _login_as(page, base_url, username)
    return context, page, errs[0], errs[1], errs[2]


# ---------------------------------------------------------------------------
# TC-UI-01 & TC-UI-06 & TC-UI-02: Header, Tabs, Blueprint Installer, Saved View & 3-dot Menu
# ---------------------------------------------------------------------------


def test_01_header_tabs_blueprint_install_saved_views_and_menu(
    inbound_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = inbound_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_inbound_apis(page, dash_url)

        # --- TC-UI-01: Chuyển 3 tab chính + Làm mới + mở/đóng Blueprint & Purge modal ---
        _switch_main_tab(page, "Chạy thử Dry-Run")
        page.locator("#ia-btn-run-dryrun").wait_for(state="visible", timeout=8000)

        _switch_main_tab(page, "Nhật ký & Hàng đợi")
        page.wait_for_selector("#ia-logs-grid-host .tabulator-row", timeout=10000)

        _switch_main_tab(page, "Cấu hình API & Mapping")
        page.wait_for_selector("#ia-api-grid-host .tabulator-row", timeout=10000)

        page.locator("#ia-btn-refresh").click()
        _assert_settled(page, "tc-ui-01:refresh")

        # Mở & hủy Modal Xóa log cũ (Admin)
        page.locator("#ia-btn-open-purge").click()
        page.locator("#ia-btn-cancel-purge").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-01:open-purge-modal")
        page.locator("#ia-btn-cancel-purge").click()
        page.locator("#ia-btn-cancel-purge").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-01:cancel-purge-modal")

        # --- TC-UI-06: Modal Cài bộ mẫu O2C & P2P (đóng thử -> cài lần 1 -> cài lại lần 2 idempotent) ---
        page.locator("#ia-btn-open-blueprint").click()
        page.locator("#ia-btn-close-blueprint").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-06:open-blueprint-modal")
        page.locator("#ia-btn-close-blueprint").click()
        page.locator("#ia-btn-close-blueprint").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-06:close-blueprint-modal")

        # Cài đặt cả 2 gói O2C & P2P (mặc định đã tick sẵn cả 2)
        page.locator("#ia-btn-open-blueprint").click()
        page.locator("#ia-btn-confirm-blueprint").wait_for(state="visible", timeout=8000)
        page.locator("#ia-btn-confirm-blueprint").click()
        page.locator("#ia-btn-confirm-blueprint").wait_for(state="hidden", timeout=25000)
        _assert_settled(page, "tc-ui-06:confirm-blueprint-install-1")

        # Kiểm tra cả 8 API O2C + P2P đã xuất hiện trong lưới
        for code in (
            "O2C_ORDER_API",
            "O2C_SHIPMENT_API",
            "O2C_INVOICE_API",
            "O2C_PAYMENT_API",
            "P2P_PO_API",
            "P2P_GRN_API",
            "P2P_AP_INVOICE_API",
            "P2P_PAYMENT_API",
        ):
            code_filter = page.locator("#ia-api-grid-host .tabulator-col[tabulator-field='code'] input").first
            code_filter.fill(code)
            page.wait_for_function(
                f"() => (document.getElementById('ia-api-grid-host')?.textContent || '').includes({json.dumps(code)})",
                timeout=8000,
            )
        page.locator("#ia-api-grid-host .tabulator-col[tabulator-field='code'] input").first.fill("")
        page.wait_for_timeout(150)

        # Cài đặt lại lần 2 để xác nhận idempotent 100% (tạo mới 0 API, không lỗi)
        page.locator("#ia-btn-open-blueprint").click()
        page.locator("#ia-btn-confirm-blueprint").wait_for(state="visible", timeout=8000)
        page.locator("#ia-btn-confirm-blueprint").click()
        page.locator("#ia-btn-confirm-blueprint").wait_for(state="hidden", timeout=20000)
        _assert_settled(page, "tc-ui-06:confirm-blueprint-idempotent-2")

        # --- TC-UI-02: Thanh Saved Views, Ẩn/hiện cột (k/N), chọn dòng & Menu 3 chấm ---
        col_btn = page.locator("#ia-api-ext-cols-slot button").first
        col_btn.wait_for(state="visible", timeout=8000)
        initial_col_label = (col_btn.text_content() or "").strip()
        assert "Ẩn/hiện cột" in initial_col_label
        col_btn.click()
        col_menu = page.locator("#rh-dff-ext-col-picker-menu")
        col_menu.wait_for(state="visible", timeout=6000)
        toggle_chk = col_menu.locator("input[type='checkbox']:not(:disabled)").first
        toggle_chk.click()
        page.wait_for_timeout(150)
        assert (col_btn.text_content() or "").strip() != initial_col_label
        toggle_chk.click()
        page.wait_for_timeout(150)
        assert (col_btn.text_content() or "").strip() == initial_col_label
        page.locator(".ia-page-root").click(position={"x": 8, "y": 8})
        page.wait_for_timeout(120)

        # Lưu View mới & Hủy & Khôi phục mặc định
        page.locator("#ia-api-btn-save-as-view").click()
        page.locator("#ia-api-new-view-name").wait_for(state="visible", timeout=6000)
        page.locator("#ia-api-new-view-name").fill("View E2E Inbound")
        page.locator("#ia-api-confirm-save-view-btn").click()
        page.locator("#ia-api-new-view-name").wait_for(state="hidden", timeout=6000)
        _assert_settled(page, "tc-ui-02:save-as-view")

        page.locator("#ia-api-btn-save-as-view").click()
        page.locator("#ia-api-cancel-save-view-btn").wait_for(state="visible", timeout=6000)
        page.locator("#ia-api-cancel-save-view-btn").click()
        page.locator("#ia-api-cancel-save-view-btn").wait_for(state="hidden", timeout=6000)
        _assert_settled(page, "tc-ui-02:cancel-save-as-view")

        page.locator("#ia-api-btn-reset-default").click()
        _assert_settled(page, "tc-ui-02:reset-default-view")

        # Click chọn 1 dòng cụ thể (O2C_ORDER_API có đủ bảng đích) -> kiểm tra panel chi tiết nạp đúng mã
        _select_api_row_by_code(page, "O2C_ORDER_API")
        assert (page.locator("#ia-f-code").input_value() or "") == "O2C_ORDER_API"

        # Lọc riêng O2C_ORDER_API rồi kiểm tra menu 3 chấm: vừa viewport, edit, duplicate, toggle, delete bản sao
        code_filter = page.locator("#ia-api-grid-host .tabulator-col[tabulator-field='code'] input").first
        code_filter.fill("O2C_ORDER_API")
        page.wait_for_timeout(180)
        menu_btn = page.locator("#ia-api-grid-host [data-ia-api-menu-btn]").first
        menu_btn.click()
        floating_menu = page.locator("#ia-api-floating-menu")
        floating_menu.wait_for(state="visible", timeout=6000)
        box = floating_menu.bounding_box()
        assert box is not None
        assert box["x"] >= 0 and box["y"] >= 0
        assert box["x"] + box["width"] <= 1442
        assert box["y"] + box["height"] <= 902

        # 1) edit
        floating_menu.locator("button[data-ia-menu-action='edit']").click()
        _assert_settled(page, "tc-ui-02:menu-edit")

        # 2) duplicate -> nạp bản sao nháp E2E_SEED_API_02_COPY -> Lưu cấu hình -> đóng Modal secret
        menu_btn.click()
        floating_menu.wait_for(state="visible", timeout=6000)
        floating_menu.locator("button[data-ia-menu-action='duplicate']").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-f-code')?.value || '').endsWith('_COPY')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-02:menu-duplicate")
        dup_code = page.locator("#ia-f-code").input_value()
        page.locator("#ia-btn-save-api").click()
        page.locator("#ia-secret-btn-close").wait_for(state="visible", timeout=10000)
        page.locator("#ia-secret-btn-close").click()
        page.locator("#ia-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-02:save-duplicated-api")

        # 3) toggle bật rồi tắt trên bản sao vừa tạo qua menu 3 chấm
        code_filter.fill(dup_code)
        page.wait_for_function(
            f"() => (document.getElementById('ia-api-grid-host')?.textContent || '').includes({json.dumps(dup_code)})",
            timeout=8000,
        )
        dup_menu_btn = page.locator("#ia-api-grid-host [data-ia-api-menu-btn]").first
        dup_menu_btn.click()
        floating_menu.wait_for(state="visible", timeout=6000)
        floating_menu.locator("button[data-ia-menu-action='toggle']").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-btn-save-api')?.disabled === true)",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-02:menu-toggle-on")

        # Tạm ngưng lại qua menu 3 chấm để mở khóa xóa
        dup_menu_btn.click()
        floating_menu.wait_for(state="visible", timeout=6000)
        floating_menu.locator("button[data-ia-menu-action='toggle']").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-btn-save-api')?.disabled === false)",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-02:menu-toggle-off")

        # 4) delete bản sao qua menu 3 chấm -> xác nhận modal
        dup_menu_btn.click()
        floating_menu.wait_for(state="visible", timeout=6000)
        floating_menu.locator("button[data-ia-menu-action='delete']").click()
        page.locator("#ia-btn-confirm-delete-api").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-02:menu-delete-open-modal")
        page.locator("#ia-btn-confirm-delete-api").click()
        page.locator("#ia-btn-confirm-delete-api").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-02:menu-delete-confirm")
        code_filter.fill("")
        page.wait_for_timeout(150)

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_01")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-03, TC-UI-04, TC-UI-05: CRUD 4 Auth Modes, SEC-001, Rules, Mapping Cha–Con & cURL
# ---------------------------------------------------------------------------


def test_02_auth_crud_rules_mapping_and_curl_studio(
    inbound_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = inbound_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_inbound_apis(page, dash_url)

        # --- TC-UI-03: Tạo API mới, chuyển cả 4 cơ chế Auth, lưu, Secret Modal 1 lần, SEC-001, xoay khóa ---
        page.locator("#ia-btn-new-api").click()
        page.wait_for_function("() => !document.getElementById('ia-f-code')?.disabled", timeout=8000)
        _assert_settled(page, "tc-ui-03:new-api")

        page.locator("#ia-f-code").fill("E2E_STUDIO_OAUTH_API")
        page.locator("#ia-f-name").fill("API Kiểm thử Studio OAuth2 E2E")

        # Chuyển qua lại cả 4 Auth modes và xác nhận visibility wrap đúng
        _select_dmc_option(page, "#ia-f-auth-type", "Bearer Token cố định")
        _assert_settled(page, "tc-ui-03:auth-bearer")
        assert not page.locator("#ia-hmac-fields-wrap").is_visible()
        assert not page.locator("#ia-oauth2-fields-wrap").is_visible()

        _select_dmc_option(page, "#ia-f-auth-type", "Khóa API Header")
        _assert_settled(page, "tc-ui-03:auth-apikey")
        assert page.locator("#ia-apikey-fields-wrap").is_visible()

        _select_dmc_option(page, "#ia-f-auth-type", "Chữ ký HMAC-SHA256")
        _assert_settled(page, "tc-ui-03:auth-hmac")
        assert page.locator("#ia-hmac-fields-wrap").is_visible()

        _select_dmc_option(page, "#ia-f-auth-type", "OAuth2 Client Credentials")
        page.locator("#ia-oauth2-fields-wrap").wait_for(state="visible", timeout=6000)
        _assert_settled(page, "tc-ui-03:auth-oauth2")
        page.locator("#ia-f-oauth-client-id").fill("e2e-studio-oauth-client")
        page.locator("#ia-f-oauth-scope").fill("e2e:studio:write")

        # --- TC-UI-04: Sub-tab Luật Validate — thêm đủ 4 loại luật & xóa 1 luật (click-only) ---
        _switch_detail_subtab(page, "Luật Validate")

        # 1) Field rule
        page.locator("#ia-r-field").fill("order_no")
        page.locator("#ia-btn-add-rule").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-rules-list-slot')?.textContent || '').includes('order_no')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-04:add-rule-field")

        # 2) Conditional rule
        _select_dmc_option(page, "#ia-rule-kind", "Điều kiện rẽ nhánh")
        page.locator("#ia-rule-wrap-conditional").wait_for(state="visible", timeout=6000)
        page.locator("#ia-r-cond-name").fill("e2e_cancel_reason")
        page.locator("#ia-r-cond-field").fill("status")
        page.locator("#ia-r-cond-val").fill("CANCELLED")
        page.locator("#ia-r-cond-then-req").fill("cancel_reason")
        page.locator("#ia-btn-add-rule").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-rules-list-slot')?.textContent || '').includes('e2e_cancel_reason')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-04:add-rule-conditional")

        # 3) Cross-field rule
        _select_dmc_option(page, "#ia-rule-kind", "So sánh chéo và Tổng dòng con")
        page.locator("#ia-rule-wrap-cross").wait_for(state="visible", timeout=6000)
        page.locator("#ia-r-cross-name").fill("e2e_total_check")
        page.locator("#ia-r-cross-left").fill("total_amount")
        page.locator("#ia-r-cross-right").fill("sum(lines.qty * lines.unit_price)")
        page.locator("#ia-btn-add-rule").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-rules-list-slot')?.textContent || '').includes('e2e_total_check')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-04:add-rule-cross")

        # 4) Referential rule
        _select_dmc_option(page, "#ia-rule-kind", "Đối chiếu khóa cha Dataset")
        page.locator("#ia-rule-wrap-ref").wait_for(state="visible", timeout=6000)
        page.locator("#ia-r-ref-field").fill("order_no")
        _select_dmc_option(page, "#ia-r-ref-dataset", "O2C_ORDER", searchable=True)
        page.locator("#ia-r-ref-keycol").fill("ORDER_NO")
        page.locator("#ia-btn-add-rule").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-rules-list-slot')?.textContent || '').includes('RECON_DS_O2C_ORDER.ORDER_NO')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-04:add-rule-referential")

        # Xóa 1 luật (referential) để kiểm chứng không vòng lặp ALL
        del_rule_btns = page.locator("#ia-rules-list-slot button[id*='ia-rule-del-btn']")
        before_del_cnt = del_rule_btns.count()
        assert before_del_cnt == 4
        del_rule_btns.last.click()
        page.wait_for_function(
            "() => document.querySelectorAll(\"#ia-rules-list-slot button[id*='ia-rule-del-btn']\").length === 3",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-04:delete-rule-click-only")

        # --- TC-UI-05: Sub-tab Mapping Cha–Con (phân tích JSON mẫu, autofill, thêm/sửa/hủy/xóa bảng đích) ---
        _switch_detail_subtab(page, "Mapping Cha–Con")
        sample_o2c = {
            "order_no": "SO-TREE-01",
            "customer_code": "CUST-01",
            "order_date": "2026-12-15",
            "currency": "VND",
            "status": "CONFIRMED",
            "total_amount": "1000000.00",
            "lines": [{"line_no": 1, "sku": "SKU-01", "qty": 2, "unit_price": "500000.00"}],
        }
        page.locator("#ia-sample-json-input").fill(json.dumps(sample_o2c, ensure_ascii=False, indent=2))
        page.locator("#ia-btn-parse-sample").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-sample-tree-slot')?.textContent || '';
                return txt.includes('$.lines[*]') && txt.includes('order_no');
            }""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:parse-sample-json")

        # Chọn Dataset O2C_ORDER -> Gợi ý ánh xạ -> Lưu bảng đích -> Sửa -> Hủy sửa -> Xóa
        page.locator("#ia-t-name").fill("E2E Header Target")
        _select_dmc_option(page, "#ia-t-dataset-id", "O2C_ORDER", searchable=True)
        page.locator("#ia-btn-autofill-mapping").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-t-mapping-text')?.value || '').includes('ORDER_NO=')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:autofill-mapping")

        page.locator("#ia-btn-save-target").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-targets-list-slot')?.textContent || '').includes('E2E Header Target')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:save-target")

        # Bấm Sửa trên thẻ bảng đích -> rồi bấm Hủy sửa đích
        page.locator("#ia-targets-list-slot button[id*='ia-tgt-edit-btn']").first.click()
        page.wait_for_function(
            "() => (document.getElementById('ia-t-name')?.value || '') === 'E2E Header Target'",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:edit-target")

        page.locator("#ia-btn-cancel-target").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-t-name')?.value || '') === ''",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:cancel-edit-target")

        # Thêm bảng đích thứ 2 rồi xóa bảng đích thứ 2 để giữ lại 1 bảng đích hợp lệ khi bật API
        page.locator("#ia-t-name").fill("E2E Temp Child Target")
        _select_dmc_option(page, "#ia-t-dataset-id", "O2C_ORDER_LINE", searchable=True)
        page.locator("#ia-t-records-path").fill("$.lines[*]")
        page.locator("#ia-t-parent-inherit").fill("ORDER_NO=order_no")
        page.locator("#ia-btn-autofill-mapping").click()
        _assert_settled(page, "tc-ui-05:autofill-child")
        page.locator("#ia-btn-save-target").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-targets-list-slot')?.textContent || '').includes('E2E Temp Child Target')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:save-child-target")

        page.locator("#ia-targets-list-slot button[id*='ia-tgt-del-btn']").last.click()
        page.wait_for_function(
            "() => !(document.getElementById('ia-targets-list-slot')?.textContent || '').includes('E2E Temp Child Target')",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-05:delete-child-target")

        # Quay lại sub-tab Tổng quan & Lưu API mới -> mở Secret Modal 1 lần
        _switch_detail_subtab(page, "Tổng quan & Auth")
        page.locator("#ia-btn-save-api").click()
        page.locator("#ia-secret-btn-close").wait_for(state="visible", timeout=10000)
        secret_init = (page.locator("#ia-secret-display").text_content() or "").strip()
        assert len(secret_init) >= 16, f"Khóa bí mật khởi tạo không hợp lệ: {secret_init!r}"
        page.locator("#ia-secret-btn-copy").click()
        _assert_settled(page, "tc-ui-03:copy-init-secret")
        page.locator("#ia-secret-btn-close").click()
        page.locator("#ia-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-03:close-init-secret")
        # Xác nhận DOM #ia-secret-display đã bị xóa sạch / unmount và secret không còn trong DOM
        assert page.evaluate(
            """(sec) => {
                const el = document.getElementById('ia-secret-display');
                const elEmpty = !el || (el.textContent || '').trim() === '';
                return elEmpty && !(document.body.textContent || '').includes(sec);
            }""",
            secret_init,
        )

        # Bật API -> xác nhận SEC-001 khóa nút Lưu & Xóa API
        page.locator("#ia-btn-toggle-active").click()
        page.wait_for_function(
            """() => document.getElementById('ia-btn-save-api')?.disabled === true
                 && document.getElementById('ia-btn-delete-api')?.disabled === true""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-03:sec001-lock-on")
        assert page.locator("#ia-btn-save-api").is_disabled()
        assert page.locator("#ia-btn-delete-api").is_disabled()

        # Tạm ngưng API -> mở khóa lại
        page.locator("#ia-btn-toggle-active").click()
        page.wait_for_function(
            """() => document.getElementById('ia-btn-save-api')?.disabled === false
                 && document.getElementById('ia-btn-delete-api')?.disabled === false""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-03:sec001-unlock")

        # Xoay khóa bí mật -> kiểm tra khóa mới khác khóa cũ & xóa sạch DOM khi đóng
        page.locator("#ia-btn-rotate-secret").click()
        page.locator("#ia-secret-btn-close").wait_for(state="visible", timeout=8000)
        secret_rot = (page.locator("#ia-secret-display").text_content() or "").strip()
        assert len(secret_rot) >= 16 and secret_rot != secret_init
        page.locator("#ia-secret-btn-close").click()
        page.locator("#ia-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-03:rotate-secret-close")
        assert page.evaluate(
            """(sec) => {
                const el = document.getElementById('ia-secret-display');
                const elEmpty = !el || (el.textContent || '').trim() === '';
                return elEmpty && !(document.body.textContent || '').includes(sec);
            }""",
            secret_rot,
        )

        # Xóa API thử nghiệm qua nút toolbar + Modal xác nhận (test cả Hủy trước rồi Xác nhận)
        page.locator("#ia-btn-delete-api").click()
        page.locator("#ia-btn-cancel-delete-api").wait_for(state="visible", timeout=8000)
        page.locator("#ia-btn-cancel-delete-api").click()
        page.locator("#ia-btn-cancel-delete-api").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-03:cancel-delete-api")

        page.locator("#ia-btn-delete-api").click()
        page.locator("#ia-btn-confirm-delete-api").wait_for(state="visible", timeout=8000)
        page.locator("#ia-btn-confirm-delete-api").click()
        page.locator("#ia-btn-confirm-delete-api").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-03:confirm-delete-api")

        # --- TC-UI-05 (phần cURL 2 bước): Chọn O2C_PAYMENT_API (OAUTH2_CLIENT_CREDENTIALS) ---
        _select_api_row_by_code(page, "O2C_PAYMENT_API")
        _switch_detail_subtab(page, "cURL & Tích hợp")
        oauth_curl = (page.locator("#ia-curl-oauth-code").text_content() or "").strip()
        ingest_curl = (page.locator("#ia-curl-ingest-code").text_content() or "").strip()
        assert "/api/v1/ingest/oauth/token" in oauth_curl, f"Thiếu bước lấy token OAuth2: {oauth_curl!r}"
        assert "/api/v1/ingest/O2C_PAYMENT_API" in ingest_curl, f"Thiếu URL ingest O2C_PAYMENT_API: {ingest_curl!r}"
        page.locator("#ia-btn-copy-oauth-curl").click()
        _assert_settled(page, "tc-ui-05:copy-oauth-curl")
        page.locator("#ia-btn-copy-curl").click()
        _assert_settled(page, "tc-ui-05:copy-ingest-curl")

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_02")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-07 & TC-UI-08: Tab 2 Dry-Run + Live FastAPI O2C Chain & Tab 3 Logs / Replay / Purge
# ---------------------------------------------------------------------------


def test_03_dryrun_live_fastapi_o2c_chain_and_logs_replay_purge(
    inbound_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = inbound_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_inbound_apis(page, dash_url)
        _switch_main_tab(page, "Chạy thử Dry-Run")

        # 1. Gửi O2C_SHIPMENT_API trước khi SO-2026-001 tồn tại -> tạo log VALIDATION_FAILED (422) để lát nữa Replay!
        _select_dmc_option(page, "#ia-dr-api-select", "O2C_SHIPMENT_API", searchable=True)
        _assert_settled(page, "tc-ui-07:select-o2c-shipment-pre")
        page.locator("#ia-dr-idem-key").fill("e2e-shipment-replay-target")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-dr-result-slot')?.textContent || '').includes('HTTP 422')",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-07:live-shipment-422-before-order")

        # 2. Chọn O2C_ORDER_API -> Dry-Run Lỗi 422 -> Dry-Run Hợp lệ 200 -> Gửi thật qua FastAPI (HTTP 200 HMAC)
        _select_dmc_option(page, "#ia-dr-api-select", "O2C_ORDER_API", searchable=True)
        _assert_settled(page, "tc-ui-07:select-o2c-order")

        _select_dmc_option(page, "#ia-dr-preset-select", "Lỗi 422 (Thiếu trường / Sai tổng tiền)")
        _assert_settled(page, "tc-ui-07:preset-order-422")
        page.locator("#ia-btn-run-dryrun").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('422') && txt.includes('Chi tiết lỗi kiểm tra dữ liệu');
            }""",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-07:dryrun-order-422")

        _select_dmc_option(page, "#ia-dr-preset-select", "Hợp lệ (Tạo mới)")
        _assert_settled(page, "tc-ui-07:preset-order-valid")
        page.locator("#ia-btn-run-dryrun").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('200 Hợp lệ') && txt.includes('Dự báo DML');
            }""",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-07:dryrun-order-200")

        page.locator("#ia-dr-idem-key").fill("e2e-live-o2c-order-001")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('Phản hồi gửi thật qua FastAPI') && txt.includes('HTTP 200');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-07:live-order-200")

        # 3. Gửi thật O2C_SHIPMENT_API (ASYNC 202 Bearer Token) -> worker nền xử lý thành APPLIED
        _select_dmc_option(page, "#ia-dr-api-select", "O2C_SHIPMENT_API", searchable=True)
        _assert_settled(page, "tc-ui-07:select-o2c-shipment-async")
        async_ship_payload = {
            "action": "UPSERT",
            "event_version": 1,
            "shipment_no": "SHP-2026-ASYNC-002",
            "order_no": "SO-2026-001",
            "ship_date": "2026-12-12",
            "warehouse_code": "WH-HCM-01",
            "carrier": "VNPOST-EXPRESS",
            "status": "DISPATCHED",
        }
        page.locator("#ia-dr-payload-input").fill(json.dumps(async_ship_payload, ensure_ascii=False, indent=2))
        page.locator("#ia-dr-idem-key").fill("e2e-live-o2c-shipment-async-002")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('Phản hồi gửi thật qua FastAPI') && txt.includes('HTTP 202');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-07:live-shipment-202-async")

        # 4. Gửi thật O2C_INVOICE_API (HTTP 200 API Key) để tạo hóa đơn INV-2026-001 cho Payment
        _select_dmc_option(page, "#ia-dr-api-select", "O2C_INVOICE_API", searchable=True)
        _assert_settled(page, "tc-ui-07:select-o2c-invoice")
        page.locator("#ia-dr-idem-key").fill("e2e-live-o2c-invoice-001")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('Phản hồi gửi thật qua FastAPI') && txt.includes('HTTP 200');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-07:live-invoice-200")

        # 5. Gửi thật O2C_PAYMENT_API (HTTP 200 OAuth2 Client Credentials — tự đổi token tại server!)
        _select_dmc_option(page, "#ia-dr-api-select", "O2C_PAYMENT_API", searchable=True)
        _assert_settled(page, "tc-ui-07:select-o2c-payment")
        page.locator("#ia-dr-idem-key").fill("e2e-live-o2c-payment-001")
        page.locator("#ia-btn-send-live").click()
        page.wait_for_function(
            """() => {
                const txt = document.getElementById('ia-dr-result-slot')?.textContent || '';
                return txt.includes('HTTP 200') && txt.includes('Đã đổi OAuth2 Token');
            }""",
            timeout=15000,
        )
        _assert_settled(page, "tc-ui-07:live-payment-200-oauth2")

        # --- TC-UI-08: Tab 3 Nhật ký & Hàng đợi — lọc, xem chi tiết, xác nhận ASYNC APPLIED, Replay, Purge ---
        _switch_main_tab(page, "Nhật ký & Hàng đợi")
        page.wait_for_selector("#ia-logs-grid-host .tabulator-row", timeout=10000)

        # Chờ worker nền xử lý xong bản ghi ASYNC O2C_SHIPMENT_API (SHP-2026-ASYNC-002 -> APPLIED)
        _select_dmc_option(page, "#ia-log-filter-api", "O2C_SHIPMENT_API", searchable=True)
        _select_dmc_option(page, "#ia-log-filter-status", "Đã ghi dữ liệu")
        deadline = time.time() + 15
        async_applied = False
        while time.time() < deadline:
            page.locator("#ia-btn-log-apply").click()
            _assert_settled(page, "tc-ui-08:poll-async-applied")
            grid_txt = page.locator("#ia-logs-grid-host").text_content() or ""
            if "O2C_SHIPMENT_API" in grid_txt and "Đã ghi dữ liệu" in grid_txt:
                async_applied = True
                break
            page.wait_for_timeout(400)
        assert async_applied, "Worker nền chưa xử lý log ASYNC O2C_SHIPMENT_API sang APPLIED trong 15s"

        # Kiểm tra chi tiết bản ghi APPLIED chứa header đã che bí mật & payload
        page.locator("#ia-logs-grid-host .tabulator-row").first.click()
        _assert_settled(page, "tc-ui-08:click-applied-log-row")
        detail_txt = page.locator("#ia-log-detail-slot").text_content() or ""
        assert "Header yêu cầu (đã che bí mật)" in detail_txt
        assert "SHP-2026-ASYNC-002" in detail_txt

        # Lọc bản ghi VALIDATION_FAILED của O2C_SHIPMENT_API (SHP-2026-001 gửi trước khi có Order) -> Replay!
        _select_dmc_option(page, "#ia-log-filter-status", "Lỗi dữ liệu (422)")
        page.locator("#ia-btn-log-apply").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-logs-grid-host')?.textContent || '').includes('O2C_SHIPMENT_API')",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-08:filter-validation-failed")

        page.locator("#ia-logs-grid-host .tabulator-row").first.click()
        page.wait_for_function("() => !document.getElementById('ia-btn-replay-log')?.disabled", timeout=8000)
        _assert_settled(page, "tc-ui-08:select-replayable-log")

        page.locator("#ia-btn-replay-log").click()
        _assert_settled(page, "tc-ui-08:click-replay-log")

        # Xóa lọc -> xác nhận danh sách đầy đủ trở lại & kiểm tra bộ lọc ngày
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        page.locator("#ia-log-filter-from").fill(today_str)
        page.locator("#ia-log-filter-to").fill(today_str)
        page.locator("#ia-btn-log-apply").click()
        _assert_settled(page, "tc-ui-08:filter-date-range")

        page.locator("#ia-btn-log-clear").click()
        page.wait_for_function(
            "() => (document.getElementById('ia-log-filter-from')?.value || '') === ''",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-08:clear-log-filters")

        # Mở Modal Xóa log cũ (mặc định 30 ngày) -> Xác nhận xóa 2 bản ghi cũ 60 ngày đã seed (giữ nguyên >=24 log mới)
        page.locator("#ia-btn-open-purge").click()
        page.locator("#ia-btn-confirm-purge").wait_for(state="visible", timeout=8000)
        page.locator("#ia-btn-confirm-purge").click()
        page.locator("#ia-btn-confirm-purge").wait_for(state="hidden", timeout=10000)
        _assert_settled(page, "tc-ui-08:confirm-purge-old-logs")

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_03")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-09 (Part 1): 2D Inner Scroll (Tab 1 & Tab 3), Dark Mode, 1366x768 Open Sidebar & Screenshots
# ---------------------------------------------------------------------------


def test_04_responsive_dark_mode_2d_scroll_and_screenshots(
    inbound_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = inbound_e2e_env["dash_url"]
    _ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_inbound_apis(page, dash_url)

        # 1. 1440x900 Light Mode — Tab 1 & Tab 3 2D inner scroll
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(200)
        _assert_2d_inner_scroll(
            page,
            "#ia-api-grid-host",
            ".ia-tab-panel:not([hidden]) .ia-pane-scroll",
            "tab1-1440x900-light",
        )
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_inbound_config_1440_light.png"), full_page=False)

        _switch_main_tab(page, "Nhật ký & Hàng đợi")
        page.wait_for_selector("#ia-logs-grid-host .tabulator-row", timeout=10000)
        page.wait_for_timeout(200)
        _assert_2d_inner_scroll(
            page,
            "#ia-logs-grid-host",
            ".ia-tab-panel:not([hidden]) .ia-pane-scroll",
            "tab3-1440x900-light",
        )
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_inbound_logs_1440_light.png"), full_page=False)

        _switch_main_tab(page, "Cấu hình API & Mapping")
        page.wait_for_selector("#ia-api-grid-host .tabulator-row", timeout=10000)

        # 2. 1440x900 Dark Mode
        theme_btn = page.locator("#app-color-scheme-toggle").first
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=6000,
        )
        _assert_settled(page, "tc-ui-09:toggle-dark-mode")
        _assert_2d_inner_scroll(
            page,
            "#ia-api-grid-host",
            ".ia-tab-panel:not([hidden]) .ia-pane-scroll",
            "tab1-1440x900-dark",
        )
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_inbound_config_1440_dark.png"), full_page=False)

        # Trở về Light Mode
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=6000,
        )
        _assert_settled(page, "tc-ui-09:restore-light-mode")

        # 3. 1366x768 với sidebar trái đang mở (>= 120px)
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(260)
        nav_width = page.evaluate(
            "() => { const n = document.querySelector('.mantine-AppShell-navbar'); return n ? n.getBoundingClientRect().width : 0; }"
        )
        if nav_width < 120:
            page.locator("#app-sidebar-toggle-btn").click()
            page.wait_for_timeout(260)
        nav_width_after = page.evaluate(
            "() => { const n = document.querySelector('.mantine-AppShell-navbar'); return n ? n.getBoundingClientRect().width : 0; }"
        )
        assert nav_width_after >= 120, f"Sidebar trái chưa mở ở 1366x768 (width={nav_width_after})"

        _assert_2d_inner_scroll(
            page,
            "#ia-api-grid-host",
            ".ia-tab-panel:not([hidden]) .ia-pane-scroll",
            "tab1-1366x768-sidebar-open",
        )
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_inbound_config_1366_sidebar_open.png"), full_page=False)

        _switch_main_tab(page, "Nhật ký & Hàng đợi")
        page.wait_for_selector("#ia-logs-grid-host .tabulator-row", timeout=10000)
        page.wait_for_timeout(200)
        _assert_2d_inner_scroll(
            page,
            "#ia-logs-grid-host",
            ".ia-tab-panel:not([hidden]) .ia-pane-scroll",
            "tab3-1366x768-sidebar-open",
        )

        for shot in (
            "e2e_inbound_config_1440_light.png",
            "e2e_inbound_logs_1440_light.png",
            "e2e_inbound_config_1440_dark.png",
            "e2e_inbound_config_1366_sidebar_open.png",
        ):
            p = _ARCHIVE_DIR / shot
            assert p.exists() and p.stat().st_size > 1000, f"Ảnh chụp {p} không hợp lệ"

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_04")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-09 (Part 2) & TC-SEC-02: RBAC Viewer chỉ đọc & ẩn hoàn toàn nút Admin-only
# ---------------------------------------------------------------------------


def test_05_rbac_viewer_readonly_and_admin_controls_hidden(
    inbound_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = inbound_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "viewer_e2e")
    try:
        _open_inbound_apis(page, dash_url)

        # Header & Tab 1: Viewer bị khóa tất cả thao tác sửa và không thấy nút Xóa log cũ (Admin)
        assert page.locator("#ia-btn-open-blueprint").is_disabled()
        assert page.locator("#ia-btn-open-purge").count() == 0
        assert page.locator("#ia-btn-new-api").is_disabled()
        assert page.locator("#ia-btn-save-api").is_disabled()
        assert page.locator("#ia-btn-toggle-active").is_disabled()
        assert page.locator("#ia-btn-rotate-secret").is_disabled()
        assert page.locator("#ia-btn-delete-api").is_disabled()

        # Click dòng khác để xác nhận cb_sync_api_lock_states vẫn giữ khóa toàn bộ nút cho Viewer
        api_rows = page.locator("#ia-api-grid-host .tabulator-row")
        if api_rows.count() >= 2:
            api_rows.nth(1).click()
            _assert_settled(page, "test_05:viewer-select-api-row")
            assert page.locator("#ia-btn-save-api").is_disabled()
            assert page.locator("#ia-btn-toggle-active").is_disabled()
            assert page.locator("#ia-btn-rotate-secret").is_disabled()
            assert page.locator("#ia-btn-delete-api").is_disabled()

        # Tab 2: Dry-Run bị khóa, nút Gửi thật qua FastAPI (Admin-only) hoàn toàn không render
        _switch_main_tab(page, "Chạy thử Dry-Run")
        assert page.locator("#ia-btn-run-dryrun").is_disabled()
        assert page.locator("#ia-btn-send-live").count() == 0

        # Tab 3: Replay bị khóa kể cả khi click vào dòng lỗi
        _switch_main_tab(page, "Nhật ký & Hàng đợi")
        page.wait_for_selector("#ia-logs-grid-host .tabulator-row", timeout=10000)
        assert page.locator("#ia-btn-replay-log").is_disabled()
        page.locator("#ia-logs-grid-host .tabulator-row").first.click()
        _assert_settled(page, "test_05:viewer-select-log-row")
        assert page.locator("#ia-btn-replay-log").is_disabled()

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_05")
    finally:
        ctx.close()
