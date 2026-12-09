"""Playwright E2E cho trang Mô hình dữ liệu (/data-model) — Task 127.

Kiểm thử trên Chromium thật với live Dash server:
1. Đo tốc độ mở /data-model lần đầu (cold) và tải lại (warm) đến khi 75 entity hiển thị.
2. Xác nhận Lazy Drawers không dựng timeline ẩn lúc mới mở trang, và dựng đầy đủ khi bấm mở.
3. Kiểm chứng chọn bảng Explorer <-> highlight Canvas <-> Detail Panel, tìm kiếm, chuyển mode, zoom, thu/mở panel.
4. Kiểm chứng cuộn độc lập 3 panel (UI-010) & giao diện Sáng / Tối ở 1440×900 và 1366×768.
5. Xác nhận 0 console error, 0 page error, 0 HTTP >= 400.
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
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
from app.services.data_model import invalidate_data_model_cache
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


@pytest.fixture
def live_dm_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    invalidate_data_model_cache()
    clear_perm_cache()

    app_db = tmp_path / "e2e_data_model.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    db_url = f"sqlite:///{app_db.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-dm-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-dm-playwright-secret")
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
                    USERNAME="dm_e2e_admin",
                    FULL_NAME="Data Model E2E Admin",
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
    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-dm-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-dm-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_dm_server.log"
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
        yield {"base_url": base_url}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()


def _login_admin(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill("dm_e2e_admin")
    page.locator("#login-password").fill("Admin@123456")
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=15000)


def _assert_panels_fit_viewport(page: Page, label: str) -> None:
    metrics = page.evaluate(
        """() => {
            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const ids = ['data-model-explorer-container', 'data-model-canvas-container', 'data-model-detail-container'];
            const out = { vw, vh, panels: {} };
            for (const id of ids) {
                const el = document.getElementById(id);
                if (!el) return { error: 'missing ' + id };
                const rect = el.getBoundingClientRect();
                const cs = window.getComputedStyle(el);
                out.panels[id] = {
                    overflowY: cs.overflowY,
                    sh: Math.round(el.scrollHeight),
                    ch: Math.round(el.clientHeight),
                    bottomOk: rect.bottom <= vh + 2,
                    rightOk: rect.right <= vw + 2,
                };
            }
            return out;
        }"""
    )
    assert "error" not in metrics, f"Layout probe failed ({label}): {metrics}"
    for pid, info in metrics["panels"].items():
        assert info["overflowY"] in ("auto", "scroll"), f"{pid} bad overflowY ({label}): {info}"
        assert info["bottomOk"], f"{pid} overflows bottom ({label}): {info}"
        assert info["rightOk"], f"{pid} overflows right ({label}): {info}"
    assert metrics["panels"]["data-model-canvas-container"]["sh"] > metrics["panels"]["data-model-canvas-container"]["ch"]


def test_data_model_perf_and_interactions_e2e(live_dm_server: dict[str, Any]) -> None:
    base_url = live_dm_server["base_url"]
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

        # 1. Cold load /data-model: đo thời gian đến khi 75 entity cards hiển thị.
        t0 = time.perf_counter()
        page.goto(f"{base_url}/data-model", wait_until="domcontentloaded")
        page.wait_for_function(
            "() => document.querySelectorAll('.dm-entity').length === 75",
            timeout=15000,
        )
        cold_ms = (time.perf_counter() - t0) * 1000
        print(f"\n[E2E /data-model] cold_load_ms={cold_ms:.0f}ms")
        assert cold_ms < 8000, f"Cold load quá chậm: {cold_ms:.0f}ms"

        # 2. Lazy Drawers: timeline ẩn KHÔNG dựng sẵn khi Drawer đang đóng.
        hist_children = page.evaluate(
            "() => (document.getElementById('data-model-history-timeline') || {}).innerHTML || ''"
        )
        assert hist_children.strip() == "", "History timeline không được render khi Drawer đang đóng"

        # 3. Warm reload: đo tốc độ tải lại trong TTL cache.
        t1 = time.perf_counter()
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function(
            "() => document.querySelectorAll('.dm-entity').length === 75",
            timeout=15000,
        )
        warm_ms = (time.perf_counter() - t1) * 1000
        print(f"[E2E /data-model] warm_reload_ms={warm_ms:.0f}ms")
        assert warm_ms < 6000, f"Warm reload quá chậm: {warm_ms:.0f}ms"

        # 4. Native title tooltip + Chọn bảng RECON_RUN -> highlight Canvas + Detail Panel.
        run_btn = page.locator(".dm-table-item[data-table='RECON_RUN']")
        assert run_btn.get_attribute("title") == "Lần chạy đối soát"
        run_btn.click()
        page.wait_for_function(
            "() => document.querySelector('.dm-entity[data-table=\"RECON_RUN\"]')?.classList.contains('selected')",
            timeout=5000,
        )
        page.wait_for_function(
            "() => ((document.getElementById('data-model-detail-container')?.textContent) || '').includes('RECON_RUN')",
            timeout=8000,
        )

        # 4b. Bấm các action trong menu 3 chấm (Xem columns, Center, Xem relationships,
        #     Xem lịch sử thay đổi, Copy table name) — xác nhận phản hồi nhanh, không treo loading.
        page.locator("button[aria-label='Thao tác RECON_APP_SETTING']").click()
        menu_cols = page.get_by_text("Xem columns", exact=True)
        menu_cols.wait_for(state="visible", timeout=5000)
        t_act = time.perf_counter()
        menu_cols.click()
        page.wait_for_function(
            "() => ((document.getElementById('data-model-detail-container')?.textContent) || '').includes('RECON_APP_SETTING')",
            timeout=6000,
        )
        act_ms = (time.perf_counter() - t_act) * 1000
        print(f"[E2E /data-model] action_view_columns_ms={act_ms:.0f}ms")
        assert act_ms < 6000, f"Action Xem columns quá chậm/treo: {act_ms:.0f}ms"
        assert not page.locator(".dash-spinner").is_visible(), "Spinner không được treo sau khi bấm Xem columns"

        page.locator("button[aria-label='Thao tác RECON_RUN']").click()
        page.get_by_text("Center trong ER Diagram", exact=True).click()
        page.wait_for_function(
            "() => document.querySelector('.dm-entity[data-table=\"RECON_RUN\"]')?.classList.contains('selected')",
            timeout=5000,
        )

        page.locator("button[aria-label='Thao tác RECON_APP_SETTING']").click()
        page.get_by_text("Xem lịch sử thay đổi", exact=True).click()
        page.wait_for_function(
            "() => ((document.getElementById('data-model-history-timeline')?.textContent) || '').includes('RECON_APP_SETTING')",
            timeout=6000,
        )
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # 4c. Bấm Đồng bộ schema trên toàn bộ 75 bảng — phải hoàn tất nhanh, không "Page Unresponsive".
        t_sync = time.perf_counter()
        page.locator("#data-model-sync-btn").click()
        page.wait_for_function(
            "() => !document.getElementById('data-model-sync-btn')?.disabled && ((document.getElementById('data-model-notification-area')?.textContent) || '').length > 0",
            timeout=10000,
        )
        # Chờ một nhịp để update_workspace_runtime + clientside render xong và xác nhận main thread không bị treo.
        page.wait_for_timeout(400)
        t_ping = time.perf_counter()
        assert page.evaluate("() => document.querySelectorAll('.dm-entity').length") == 75
        ping_ms = (time.perf_counter() - t_ping) * 1000
        sync_ms = (time.perf_counter() - t_sync) * 1000
        print(f"[E2E /data-model] sync_schema_75_tables_ms={sync_ms:.0f}ms main_thread_ping_ms={ping_ms:.0f}ms")
        assert sync_ms < 8000, f"Đồng bộ schema quá chậm: {sync_ms:.0f}ms"
        assert ping_ms < 1000, f"Main thread bị đóng băng sau khi Đồng bộ schema: {ping_ms:.0f}ms"
        assert not page.locator(".dash-spinner").is_visible(), "Spinner không được treo sau Đồng bộ schema"

        # 4d. Đóng/mở nhóm phân hệ Core ngay trên clientside (0ms).
        core_hdr = page.locator(".dm-group-header[data-domain='core']")
        core_hdr.click()
        assert core_hdr.get_attribute("aria-expanded") == "false"
        core_hdr.click()
        assert core_hdr.get_attribute("aria-expanded") == "true"

        # 5. Tìm kiếm GRID_SPAN -> còn 2 bảng -> xóa tìm kiếm trở lại 75 bảng.
        search_box = page.locator("#data-model-search")
        search_box.fill("GRID_SPAN")
        page.wait_for_function(
            "() => document.querySelectorAll('.dm-entity').length === 2",
            timeout=8000,
        )
        t_clr = time.perf_counter()
        search_box.click()
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.wait_for_function(
            "() => document.querySelectorAll('.dm-entity').length === 75",
            timeout=10000,
        )
        clr_ms = (time.perf_counter() - t_clr) * 1000
        print(f"[E2E /data-model] clear_search_ms={clr_ms:.0f}ms")
        assert clr_ms < 6000, f"Xóa tìm kiếm quá chậm: {clr_ms:.0f}ms"

        # 6. Đường SVG Cubic Bezier (94 đường), Auto Layout / Undo vị trí, Zoom In / Fit clientside.
        svg_info = page.evaluate(
            """() => {
                const paths = document.querySelectorAll('#dm-rel-svg-layer .dm-svg-path');
                const dots = document.querySelectorAll('#dm-rel-svg-layer .dm-svg-dot');
                const sampleD = paths.length ? paths[0].getAttribute('d') : '';
                return { paths: paths.length, dots: dots.length, hasCurve: sampleD.includes(' C ') };
            }"""
        )
        assert svg_info["paths"] == 94, f"Thiếu đường SVG FK: {svg_info}"
        assert svg_info["dots"] == 188, f"Thiếu chấm kết nối đầu/cuối SVG: {svg_info}"
        assert svg_info["hasCurve"], f"Đường nối không phải Cubic Bezier: {svg_info}"

        before_left = page.evaluate(
            "() => parseFloat(document.querySelector('.dm-entity[data-table=\"RECON_RUN\"]')?.style.left || '0')"
        )
        page.locator("#data-model-auto-layout-btn").click()
        page.wait_for_timeout(120)
        after_auto_left = page.evaluate(
            "() => parseFloat(document.querySelector('.dm-entity[data-table=\"RECON_RUN\"]')?.style.left || '0')"
        )
        assert after_auto_left != before_left, "Auto Layout phải cập nhật lại bố cục tọa độ"

        page.locator("#data-model-undo-layout-btn").click()
        page.wait_for_timeout(120)
        after_undo_left = page.evaluate(
            "() => parseFloat(document.querySelector('.dm-entity[data-table=\"RECON_RUN\"]')?.style.left || '0')"
        )
        assert after_undo_left == before_left, "Undo vị trí phải khôi phục lại tọa độ trước Auto Layout"

        page.locator("#data-model-zoom-in-btn").click()
        page.wait_for_function(
            "() => (document.getElementById('data-model-zoom-label')?.textContent || '').trim() === '110%'",
            timeout=5000,
        )
        page.locator("#data-model-fit-btn").click()
        page.wait_for_function(
            "() => (document.getElementById('data-model-zoom-label')?.textContent || '').trim() !== '110%'",
            timeout=5000,
        )

        # 7. Thu nhỏ / mở lại panel Explorer & kiểm chứng nút thu nhỏ Chi tiết căn sát mép phải cân đối.
        detail_align = page.evaluate(
            """() => {
                const hdr = document.getElementById('data-model-detail-header');
                const btn = document.getElementById('data-model-detail-collapse-btn');
                const expHdr = document.getElementById('data-model-explorer-header');
                const expBtn = document.getElementById('data-model-explorer-collapse-btn');
                if (!hdr || !btn || !expHdr || !expBtn) return null;
                const hr = hdr.getBoundingClientRect();
                const br = btn.getBoundingClientRect();
                const ehr = expHdr.getBoundingClientRect();
                const ebr = expBtn.getBoundingClientRect();
                return {
                    detailRightGap: Math.round(hr.right - br.right),
                    explorerRightGap: Math.round(ehr.right - ebr.right),
                    hasPkBadge: document.querySelectorAll('.dm-badge-pk').length > 0,
                    hasDomainPill: document.querySelectorAll('.dm-domain-pill').length === 75,
                };
            }"""
        )
        assert detail_align is not None
        assert abs(detail_align["detailRightGap"] - detail_align["explorerRightGap"]) <= 4, (
            f"Nút thu nhỏ Chi tiết không cân đối với Explorer: {detail_align}"
        )
        assert detail_align["detailRightGap"] <= 20, f"Nút thu nhỏ Chi tiết bị đẩy khỏi mép phải: {detail_align}"
        assert detail_align["hasPkBadge"], "Card ER Diagram thiếu badge PK"
        assert detail_align["hasDomainPill"], "Card ER Diagram thiếu domain pill"

        page.locator("#data-model-explorer-collapse-btn").click()
        page.locator("#data-model-explorer-expand-btn").wait_for(state="visible", timeout=5000)
        page.locator("#data-model-explorer-expand-btn").click()
        page.locator("#data-model-explorer-collapse-btn").wait_for(state="visible", timeout=5000)

        page.locator("#data-model-detail-collapse-btn").click()
        page.locator("#data-model-detail-expand-btn").wait_for(state="visible", timeout=5000)
        page.locator("#data-model-detail-expand-btn").click()
        page.locator("#data-model-detail-collapse-btn").wait_for(state="visible", timeout=5000)

        # 8. Mở History Drawer -> lazy callback chạy và hiển thị timeline.
        page.locator("#data-model-history-btn").click()
        page.wait_for_function(
            "() => ((document.getElementById('data-model-history-timeline')?.textContent) || '').includes('RECON_RUN')",
            timeout=8000,
        )
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)

        # 9. Kiểm tra layout & scroll ở 1440×900 Light + Dark và 1366×768 Light.
        _assert_panels_fit_viewport(page, "1440x900-light")

        # Chuyển sang Dark Mode và kiểm tra token CSS áp dụng trên .dm-entity.
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'dark')")
        page.wait_for_timeout(150)
        dark_bg = page.evaluate(
            "() => window.getComputedStyle(document.querySelector('.dm-entity')).backgroundColor"
        )
        assert dark_bg != "rgb(255, 255, 255)", f"Dark mode .dm-entity nền vẫn trắng: {dark_bg}"
        _assert_panels_fit_viewport(page, "1440x900-dark")

        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(200)
        _assert_panels_fit_viewport(page, "1366x768-light")

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert bad_responses == [], f"HTTP >= 400 responses: {bad_responses}"
