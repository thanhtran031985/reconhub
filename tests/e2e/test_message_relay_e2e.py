"""Playwright E2E phủ 100% component có action & luồng thật 3 tiến trình cho Task 1014 (/message-relay).

Kiểm chứng toàn diện:
- Cụm 3 tiến trình thật trên SQLite biệt lập (`tmp_path`):
  1. FastAPI Relay API + Mock System B/A (`uvicorn relay_api.main:app`)
  2. Relay Worker độc lập (`python -m worker.relay_main`)
  3. Dash UI server (`werkzeug.serving.make_server`)
- Phủ 100% TC-UI-01 .. TC-UI-09:
  + TC-UI-01: Chuyển 3 tab chính, nút Làm mới, mở/đóng Modal Chạy thử Mock B, mở/hủy Modal Xóa payload cũ.
  + TC-UI-02: Command bar lọc search, tuyến, trạng thái, từ ngày / đến ngày, xóa lọc.
  + TC-UI-03: Saved View toolbar, Ẩn/hiện cột (k/N), click chọn dòng Tabulator, context menu 3 chấm trong viewport.
  + TC-UI-04: Bấm đủ 5 thẻ bước Workflow (A_IN, B_ACK, B_CALLBACK, PUSH_A, PULL_A), chuyển 3 sub-tab inspector,
    Gọi thử Pull như A, Gửi lại sang B, Đẩy lại về A.
  + TC-UI-05: Chạy thử End-to-End thật qua Modal Mock B (SUCCESS) -> FastAPI + Worker + Mock B + Mock A -> COMPLETED trên UI.
  + TC-UI-06 & TC-UI-07: CRUD tuyến mới (E2E_TEST_RT), đổi 3 sub-tab form, khóa sửa/xóa khi bật (SEC-001),
    xoay khóa bí mật 1 lần, copy cURL mẫu A & B, kiểm tra sơ đồ tĩnh, xóa tuyến kèm Modal xác nhận.
  + TC-UI-08: Tab Heartbeat — lọc trạng thái, Ping tất cả, Ping từng dòng, bật/tắt giả lập Mock B DOWN/UP.
  + TC-UI-09: Kiểm tra cuộn 2D nội bộ & 0 tràn trang ở 1440x900 Light/Dark và 1366x768 (mở sidebar); xuất ảnh chụp.
- RBAC Viewer chỉ đọc & Data Model Explorer (/data-model) hiển thị đủ 4 bảng RECON_RELAY_* với 0 drift.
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
from app.db.metadata import (
    metadata,
    recon_relay_hop_log,
    recon_relay_message,
    recon_user,
)
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache
from app.services.relay_route import ensure_default_mock_route

_ARCHIVE_DIR = Path(__file__).resolve().parents[2] / "docs" / "tasks" / "1014-fastapi-async-message-relay" / "_archive"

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
    page.wait_for_timeout(220)
    try:
        page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
        t0 = time.perf_counter()
        page.evaluate(
            "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
        )
        raf_ms = (time.perf_counter() - t0) * 1000.0
        assert raf_ms < max_raf_ms, f"Main thread chậm/treo sau '{label}': {raf_ms:.0f}ms"
        page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
    except Exception as exc:
        spinner_html = page.evaluate(
            """() => {
                const s = document.querySelector('.dash-spinner');
                return s ? (s.parentElement ? s.parentElement.outerHTML.slice(0, 600) : s.outerHTML) : null;
            }"""
        )
        raise AssertionError(f"Action '{label}' kẹt spinner hoặc lỗi rAF: spinner={spinner_html!r}; err={exc}") from exc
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


def _open_message_relay(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/message-relay", wait_until="domcontentloaded")
    page.wait_for_selector(".mr-page-root", timeout=15000)
    page.wait_for_selector("#mr-msg-grid .tabulator-row", timeout=15000)
    _assert_settled(page, "open:/message-relay")


def _select_dmc_option(page: Page, input_selector: str, option_text: str) -> None:
    inp = page.locator(input_selector).first
    inp.scroll_into_view_if_needed()
    inp.click()
    opt = page.locator(
        ".mantine-Select-option:visible, .mantine-Combobox-option:visible",
        has_text=option_text,
    ).first
    opt.wait_for(state="visible", timeout=6000)
    opt.click()
    page.wait_for_timeout(150)


def _switch_main_tab(page: Page, label_text: str) -> None:
    tab = page.locator("#mr-main-tabs [role='tab']", has_text=label_text).first
    tab.click()
    _assert_settled(page, f"tab:{label_text}")


def _assert_2d_inner_scroll(page: Page, label: str) -> None:
    """Kiểm tra cuộn 2D nội bộ trên Tab 1 (#mr-msg-grid + #mr-detail-scroll) và 0 tràn viewport."""
    outer = page.evaluate(
        """() => {
            const root = document.querySelector('#mr-page-root, .mr-page-root');
            const rootRect = root ? root.getBoundingClientRect() : null;
            const detail = document.getElementById('mr-detail-scroll');
            const detailRect = detail ? detail.getBoundingClientRect() : null;
            return {
                scrollWidth: document.documentElement.scrollWidth,
                innerWidth: window.innerWidth,
                scrollHeight: document.documentElement.scrollHeight,
                innerHeight: window.innerHeight,
                rootBottom: rootRect ? rootRect.bottom : 0,
                rootRight: rootRect ? rootRect.right : 0,
                detailFound: !!detailRect,
                detailBottom: detailRect ? detailRect.bottom : 0,
                detailRight: detailRect ? detailRect.right : 0,
                detailScrollHeight: detail ? detail.scrollHeight : 0,
                detailClientHeight: detail ? detail.clientHeight : 0,
            };
        }"""
    )
    assert outer["scrollWidth"] <= outer["innerWidth"] + 2, f"[{label}] Tràn ngang trang: {outer}"
    assert outer["scrollHeight"] <= outer["innerHeight"] + 4, f"[{label}] Tràn dọc trang: {outer}"
    assert outer["rootBottom"] <= outer["innerHeight"] + 4, f"[{label}] .mr-page-root tràn đáy: {outer}"
    assert outer["detailFound"], f"[{label}] Không tìm thấy #mr-detail-scroll"
    assert outer["detailBottom"] <= outer["innerHeight"] + 4, f"[{label}] #mr-detail-scroll tràn đáy: {outer}"
    assert outer["detailRight"] <= outer["innerWidth"] + 2, f"[{label}] #mr-detail-scroll tràn phải: {outer}"

    # Cuộn #mr-detail-scroll nếu có overflow dọc
    if outer["detailScrollHeight"] > outer["detailClientHeight"] + 4:
        detail_scroll_top = page.evaluate(
            """() => {
                const el = document.getElementById('mr-detail-scroll');
                el.scrollTop = el.scrollHeight;
                const st = el.scrollTop;
                el.scrollTop = 0;
                return st;
            }"""
        )
        assert detail_scroll_top > 0, f"[{label}] #mr-detail-scroll không cuộn được xuống dưới"

    # Kiểm tra Tabulator #mr-msg-grid .tabulator-tableholder (cuộn dọc 2 nhịp + ngang)
    y_prep = page.evaluate(
        """() => {
            const holder = document.querySelector('#mr-msg-grid .tabulator-tableholder');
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
        }"""
    )
    assert y_prep["ok"], f"[{label}] Thiếu #mr-msg-grid .tabulator-tableholder: {y_prep}"
    assert y_prep["rectBottom"] <= y_prep["innerHeight"] + 2, f"[{label}] Tableholder bị cắt đáy: {y_prep}"
    assert y_prep["rectRight"] <= y_prep["innerWidth"] + 2, f"[{label}] Tableholder tràn phải: {y_prep}"
    assert y_prep["scrollHeight"] > y_prep["clientHeight"], (
        f"[{label}] #mr-msg-grid không tràn dọc dù đã seed 22 dòng: {y_prep}"
    )
    page.wait_for_timeout(160)

    hv_prep = page.evaluate(
        """() => {
            const holder = document.querySelector('#mr-msg-grid .tabulator-tableholder');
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
        }"""
    )
    page.wait_for_timeout(150)

    probe = page.evaluate(
        """() => {
            const holder = document.querySelector('#mr-msg-grid .tabulator-tableholder');
            if (!holder) return { ok: false };
            const rect = holder.getBoundingClientRect();
            const rows = Array.from(document.querySelectorAll('#mr-msg-grid .tabulator-row'));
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
        }"""
    )
    page.wait_for_timeout(100)
    assert probe["ok"] and probe["renderedRows"] > 0, f"[{label}] Không có dòng dựng được: {probe}"
    assert hv_prep["afterScrollTop"] > 0 and probe["atBottom"] and probe["lastRowVisible"], (
        f"[{label}] Cuộn dọc không chạm dòng cuối trong tableholder: prep={hv_prep}, probe={probe}"
    )
    if hv_prep["needH"]:
        assert hv_prep["afterScrollLeft"] > 0, f"[{label}] Có tràn ngang nhưng không kéo được scrollLeft: {hv_prep}"


def _seed_historical_messages(
    engine: Any,
    *,
    route_id: int,
    relay_base_url: str,
    now: datetime,
) -> dict[str, Any]:
    """Seed 22 bản tin lịch sử đa trạng thái + hop logs để bảng Tabulator tràn dọc thật."""
    statuses_cycle: list[tuple[str, str, str]] = [
        ("COMPLETED", "CALLBACK_RECEIVED", "DELIVERED"),
        ("WAITING_B_RESULT", "WAITING_B_RESULT", "NOT_READY"),
        ("DLQ", "DLQ", "NOT_READY"),
        ("TIMEOUT_WAITING_B", "TIMEOUT_WAITING_B", "NOT_READY"),
        ("SEND_B_FAILED", "SEND_B_FAILED", "NOT_READY"),
    ]
    seeded_ids: list[int] = []
    top_corr_id = ""
    dlq_corr_id = ""

    with engine.begin() as conn:
        for idx in range(1, 23):
            # Bảo đảm dòng mới nhất (idx=22) là COMPLETED để hiển thị đủ 5 chặng & mở sẵn nút Replay A/B
            if idx == 22:
                overall, b_st, a_st = ("COMPLETED", "CALLBACK_RECEIVED", "DELIVERED")
            else:
                overall, b_st, a_st = statuses_cycle[(idx - 1) % len(statuses_cycle)]

            created_ts = now - timedelta(minutes=(25 - idx))
            corr_id = f"CORR-E2E-{idx:03d}"
            idem_key = f"idem-e2e-{idx:03d}"
            ext_ref = f"EXT-ORD-{idx:03d}"
            req_obj = {"order_id": f"ORD-E2E-{idx:03d}", "amount": 100000 * idx, "idx": idx}
            req_text = json.dumps(req_obj, ensure_ascii=False)
            req_sha = hashlib.sha256(req_text.encode("utf-8")).hexdigest()

            res_text: str | None = None
            res_sha: str | None = None
            res_bytes = 0
            b_ack_ref: str | None = None
            b_ack_at: datetime | None = None
            b_cb_at: datetime | None = None
            b_deadline_at: datetime | None = None
            next_retry_at: datetime | None = None
            completed_at: datetime | None = None
            last_err_code: str | None = None
            last_err_msg: str | None = None
            a_pull_count = 0
            a_last_pull_at: datetime | None = None

            if overall == "COMPLETED":
                res_obj = {"status": "SUCCESS", "result": {"approved": True, "order_id": req_obj["order_id"]}}
                res_text = json.dumps(res_obj, ensure_ascii=False)
                res_sha = hashlib.sha256(res_text.encode("utf-8")).hexdigest()
                res_bytes = len(res_text.encode("utf-8"))
                b_ack_ref = f"ACK-E2E-{idx:03d}"
                b_ack_at = created_ts + timedelta(seconds=1)
                b_cb_at = created_ts + timedelta(seconds=2)
                completed_at = created_ts + timedelta(seconds=3)
                a_pull_count = 1 if idx == 22 else 0
                a_last_pull_at = created_ts + timedelta(seconds=4) if idx == 22 else None
            elif overall == "WAITING_B_RESULT":
                b_ack_ref = f"ACK-WAIT-{idx:03d}"
                b_ack_at = created_ts + timedelta(seconds=1)
                # Đặt hạn xa trong tương lai để RelayWorker không tự timeout bản ghi seed khi E2E đang chạy
                b_deadline_at = now + timedelta(hours=2)
            elif overall == "TIMEOUT_WAITING_B":
                b_ack_ref = f"ACK-TO-{idx:03d}"
                b_ack_at = created_ts + timedelta(seconds=1)
                b_deadline_at = created_ts + timedelta(seconds=30)
                last_err_code = "RELAY_TIMEOUT_WAITING_B"
                last_err_msg = "Hệ thống B không gọi Callback trước hạn SLA."
            elif overall == "SEND_B_FAILED":
                # Đặt next_retry_at xa để worker không đổi trạng thái ngoài ý muốn khi kiểm tra lọc
                next_retry_at = now + timedelta(hours=2)
                last_err_code = "RELAY_B_HTTP_500"
                last_err_msg = "Hệ thống B trả HTTP 500 ở pha ACK."
            elif overall == "DLQ":
                last_err_code = "RELAY_MAX_RETRIES_EXCEEDED"
                last_err_msg = "Vượt quá số lần thử lại tối đa, chuyển hàng đợi DLQ."
                if not dlq_corr_id:
                    dlq_corr_id = corr_id

            msg_id = pk_from_insert(
                conn.execute(
                    recon_relay_message.insert().values(
                        ROUTE_ID=route_id,
                        CORRELATION_ID=corr_id,
                        IDEMPOTENCY_KEY=idem_key,
                        EXTERNAL_REF=ext_ref,
                        OVERALL_STATUS=overall,
                        B_STATUS=b_st,
                        A_PUSH_STATUS=a_st,
                        B_ACK_REF=b_ack_ref,
                        B_ACK_AT=b_ack_at,
                        B_DEADLINE_AT=b_deadline_at,
                        B_CALLBACK_AT=b_cb_at,
                        REQ_PAYLOAD_TEXT=req_text,
                        REQ_PAYLOAD_SHA256=req_sha,
                        REQ_PAYLOAD_BYTES=len(req_text.encode("utf-8")),
                        REQ_HEADERS_JSON=json.dumps({"content-type": "application/json", "authorization": "[REDACTED]"}),
                        RES_PAYLOAD_TEXT=res_text,
                        RES_PAYLOAD_SHA256=res_sha,
                        RES_PAYLOAD_BYTES=res_bytes,
                        B_ATTEMPT_COUNT=1,
                        A_PUSH_ATTEMPT_COUNT=1 if overall == "COMPLETED" else 0,
                        A_PULL_COUNT=a_pull_count,
                        A_LAST_PULL_AT=a_last_pull_at,
                        NEXT_RETRY_AT=next_retry_at,
                        LAST_ERROR_CODE=last_err_code,
                        LAST_ERROR_MSG=last_err_msg,
                        ROW_VERSION=1,
                        CREATED_AT=created_ts,
                        UPDATED_AT=created_ts,
                        COMPLETED_AT=completed_at,
                    )
                )
            )
            seeded_ids.append(msg_id)
            if idx == 22:
                top_corr_id = corr_id

            # Hop 1: A_IN
            conn.execute(
                recon_relay_hop_log.insert().values(
                    MESSAGE_ID=msg_id,
                    HOP_TYPE="A_IN",
                    HOP_STATUS="OK",
                    HTTP_STATUS=202,
                    LATENCY_MS=12,
                    TARGET_URL=f"{relay_base_url}/api/v1/relay/MOCK_DEMO_B",
                    REQ_HEADERS_JSON=json.dumps({"content-type": "application/json", "authorization": "[REDACTED]"}),
                    REQ_SNIPPET=req_text,
                    RES_SNIPPET=json.dumps({"ok": True, "correlation_id": corr_id}),
                    ACTOR="system_a",
                    CREATED_AT=created_ts,
                )
            )

            # Hop 2: B_ACK (nếu không phải SEND_B_FAILED / DLQ)
            if overall in ("COMPLETED", "WAITING_B_RESULT", "TIMEOUT_WAITING_B"):
                conn.execute(
                    recon_relay_hop_log.insert().values(
                        MESSAGE_ID=msg_id,
                        HOP_TYPE="B_ACK",
                        HOP_STATUS="OK",
                        HTTP_STATUS=202,
                        LATENCY_MS=35,
                        TARGET_URL=f"{relay_base_url}/mock/system-b/receive",
                        REQ_HEADERS_JSON=json.dumps({"content-type": "application/json"}),
                        REQ_SNIPPET=req_text,
                        RES_HEADERS_JSON=json.dumps({"content-type": "application/json"}),
                        RES_SNIPPET=json.dumps({"accepted": True, "ack_ref": b_ack_ref}),
                        ACTOR="relay_worker",
                        CREATED_AT=created_ts + timedelta(seconds=1),
                    )
                )
            else:
                conn.execute(
                    recon_relay_hop_log.insert().values(
                        MESSAGE_ID=msg_id,
                        HOP_TYPE="SEND_TO_B",
                        HOP_STATUS="ERROR",
                        HTTP_STATUS=500,
                        LATENCY_MS=42,
                        TARGET_URL=f"{relay_base_url}/mock/system-b/receive",
                        REQ_SNIPPET=req_text,
                        RES_SNIPPET=json.dumps({"error": "Mock B rejected ACK"}),
                        ERROR_CODE=last_err_code,
                        ERROR_MESSAGE=last_err_msg,
                        ACTOR="relay_worker",
                        CREATED_AT=created_ts + timedelta(seconds=1),
                    )
                )

            # Hop 3, 4a, 4b cho bản ghi COMPLETED
            if overall == "COMPLETED":
                conn.execute(
                    recon_relay_hop_log.insert().values(
                        MESSAGE_ID=msg_id,
                        HOP_TYPE="B_CALLBACK",
                        HOP_STATUS="OK",
                        HTTP_STATUS=200,
                        LATENCY_MS=18,
                        TARGET_URL=f"{relay_base_url}/api/v1/relay/callbacks/{corr_id}",
                        REQ_HEADERS_JSON=json.dumps({"x-callback-token": "[REDACTED]"}),
                        REQ_SNIPPET=res_text,
                        RES_SNIPPET=json.dumps({"ok": True}),
                        ACTOR="system_b",
                        CREATED_AT=created_ts + timedelta(seconds=2),
                    )
                )
                conn.execute(
                    recon_relay_hop_log.insert().values(
                        MESSAGE_ID=msg_id,
                        HOP_TYPE="PUSH_TO_A",
                        HOP_STATUS="OK",
                        HTTP_STATUS=200,
                        LATENCY_MS=24,
                        TARGET_URL=f"{relay_base_url}/mock/system-a/callback",
                        REQ_SNIPPET=res_text,
                        RES_SNIPPET=json.dumps({"received": True}),
                        ACTOR="relay_worker",
                        CREATED_AT=created_ts + timedelta(seconds=3),
                    )
                )
                if idx == 22:
                    conn.execute(
                        recon_relay_hop_log.insert().values(
                            MESSAGE_ID=msg_id,
                            HOP_TYPE="A_PULL",
                            HOP_STATUS="OK",
                            HTTP_STATUS=200,
                            LATENCY_MS=9,
                            TARGET_URL=f"{relay_base_url}/api/v1/relay/messages/{corr_id}",
                            RES_SNIPPET=res_text,
                            ACTOR="system_a",
                            CREATED_AT=created_ts + timedelta(seconds=4),
                        )
                    )
            elif overall == "TIMEOUT_WAITING_B":
                conn.execute(
                    recon_relay_hop_log.insert().values(
                        MESSAGE_ID=msg_id,
                        HOP_TYPE="TIMEOUT",
                        HOP_STATUS="ERROR",
                        ERROR_CODE=last_err_code,
                        ERROR_MESSAGE=last_err_msg,
                        ACTOR="relay_worker",
                        CREATED_AT=created_ts + timedelta(seconds=30),
                    )
                )

    return {
        "count": len(seeded_ids),
        "top_corr_id": top_corr_id,
        "dlq_corr_id": dlq_corr_id,
    }


@pytest.fixture(scope="module")
def relay_e2e_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, Any]]:
    """Cụm 3 tiến trình thật (FastAPI Relay API/Mock B + Relay Worker + Dash UI) trên SQLite biệt lập."""
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    tmp_dir = tmp_path_factory.mktemp("relay_e2e")
    app_db = tmp_dir / "e2e_message_relay.db"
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
        "RECON_SECRET_KEY": "test-relay-e2e-fernet-secret",
        "FLASK_SECRET_KEY": "test-relay-e2e-flask-secret",
        "RECON_RELAY_ENABLE_MOCK_B": "true",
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

        admin_uid = _mk_user("admin_e2e", "Quản trị Relay E2E", ["ADMIN"])
        _mk_user("viewer_e2e", "Người xem Relay E2E", ["VIEWER"])

    admin_ctx = Ctx(user_id=admin_uid, username="admin_e2e", full_name="Quản trị Relay E2E", roles=["ADMIN"])
    mock_res = ensure_default_mock_route(admin_ctx, public_base_url=relay_base_url, engine=engine)
    assert mock_res.ok and isinstance(mock_res.data, dict), f"Không tạo được tuyến MOCK_DEMO_B: {mock_res}"
    mock_route_id = int(mock_res.data["id"])

    seeded_meta = _seed_historical_messages(
        engine,
        route_id=mock_route_id,
        relay_base_url=relay_base_url,
        now=now,
    )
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
        # 1. FastAPI Relay API + Mock B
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
                f"FastAPI Relay API không sẵn sàng sau 30s.\n--- relay_api.log ---\n{_tail_file(relay_log_path)}"
            )

        # 2. Relay Worker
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
            "mock_route_id": mock_route_id,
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
# TC-UI-01, TC-UI-02, TC-UI-03, TC-UI-04 + Purge Modal
# ---------------------------------------------------------------------------


def test_01_tabs_filters_saved_view_and_workflow_actions(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    top_corr_id = relay_e2e_env["seeded"]["top_corr_id"]
    dlq_corr_id = relay_e2e_env["seeded"]["dlq_corr_id"]

    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_message_relay(page, dash_url)

        # --- TC-UI-01: Chuyển qua lại 3 Tab + Làm mới + Mở/Đóng Modal Mock B + Mở/Hủy Purge Modal ---
        _switch_main_tab(page, "Tuyến kết nối")
        page.wait_for_selector("#mr-rt-grid .tabulator-row", timeout=10000)

        _switch_main_tab(page, "Giám sát Heartbeat")
        page.wait_for_selector("#mr-hlth-kpi-row", timeout=10000)

        _switch_main_tab(page, "Theo dõi & Workflow")
        page.wait_for_selector("#mr-msg-grid .tabulator-row", timeout=10000)

        page.locator("#mr-btn-refresh").click()
        _assert_settled(page, "tc-ui-01:refresh")

        page.locator("#mr-btn-open-mock").click()
        page.locator("#mr-mock-btn-submit").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-01:open-mock-modal")
        page.locator("#mr-mock-btn-close").click()
        page.locator("#mr-mock-btn-submit").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-01:close-mock-modal")

        page.locator("#mr-btn-open-purge").click()
        page.locator("#mr-purge-btn-cancel").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-01:open-purge-modal")
        page.locator("#mr-purge-btn-cancel").click()
        page.locator("#mr-purge-btn-cancel").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-01:cancel-purge-modal")

        # --- TC-UI-02: Command Bar filters ---
        page.locator("#mr-filter-search").fill(dlq_corr_id)
        page.wait_for_function(
            f"() => (document.getElementById('mr-msg-grid')?.textContent || '').includes('{dlq_corr_id}')",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-02:filter-search")

        _select_dmc_option(page, "#mr-filter-route", "MOCK_DEMO_B")
        _assert_settled(page, "tc-ui-02:filter-route")

        _select_dmc_option(page, "#mr-filter-status", "Hàng đợi lỗi (DLQ)")
        _assert_settled(page, "tc-ui-02:filter-status")

        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        page.locator("#mr-filter-from").fill(today_str)
        page.locator("#mr-filter-to").fill(today_str)
        _assert_settled(page, "tc-ui-02:filter-date-range")

        page.locator("#mr-btn-clear-filters").click()
        page.wait_for_function(
            f"() => (document.getElementById('mr-msg-grid')?.textContent || '').includes('{top_corr_id}')",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-02:clear-filters")
        assert (page.locator("#mr-filter-search").input_value() or "") == ""

        # --- TC-UI-03: Saved View Toolbar, Ẩn/hiện cột (k/N), click dòng & menu 3 chấm ---
        page.locator("#mr-msg-btn-save-as-view").click()
        page.locator("#mr-msg-new-view-name").wait_for(state="visible", timeout=6000)
        page.locator("#mr-msg-new-view-name").fill("View E2E Relay")
        page.locator("#mr-msg-confirm-save-view-btn").click()
        page.locator("#mr-msg-new-view-name").wait_for(state="hidden", timeout=6000)
        _assert_settled(page, "tc-ui-03:save-as-view")

        # Mở lại và hủy để phủ nút Hủy modal Saved View
        page.locator("#mr-msg-btn-save-as-view").click()
        page.locator("#mr-msg-cancel-save-view-btn").wait_for(state="visible", timeout=6000)
        page.locator("#mr-msg-cancel-save-view-btn").click()
        page.locator("#mr-msg-cancel-save-view-btn").wait_for(state="hidden", timeout=6000)
        _assert_settled(page, "tc-ui-03:cancel-save-as-view")

        # Nút Ẩn/hiện cột (k/N) trong #mr-msg-ext-cols-slot
        col_btn = page.locator("#mr-msg-ext-cols-slot button").first
        col_btn.wait_for(state="visible", timeout=8000)
        initial_col_label = (col_btn.text_content() or "").strip()
        assert "Ẩn/hiện cột" in initial_col_label
        col_btn.click()
        col_menu = page.locator("#rh-dff-ext-col-picker-menu")
        col_menu.wait_for(state="visible", timeout=6000)
        toggle_chk = col_menu.locator("input[type='checkbox']:not(:disabled)").first
        toggle_chk.click()
        page.wait_for_timeout(150)
        after_off_label = (col_btn.text_content() or "").strip()
        assert after_off_label != initial_col_label, "Tắt 1 cột phải cập nhật bộ đếm (k/N)"
        toggle_chk.click()
        page.wait_for_timeout(150)
        assert (col_btn.text_content() or "").strip() == initial_col_label
        # Đóng popup chọn cột
        page.locator(".mr-page-root").click(position={"x": 8, "y": 8})
        page.wait_for_timeout(120)

        page.locator("#mr-msg-btn-reset-default").click()
        _assert_settled(page, "tc-ui-03:reset-default-view")

        # Click dòng thứ 2 rồi quay lại dòng 1 trên #mr-msg-grid
        rows = page.locator("#mr-msg-grid .tabulator-row")
        assert rows.count() >= 2
        rows.nth(1).click()
        _assert_settled(page, "tc-ui-03:click-row-2")
        rows.nth(0).click()
        _assert_settled(page, "tc-ui-03:click-row-1")

        # Mở context menu 3 chấm và kiểm tra nằm gọn trong viewport
        first_menu_btn = page.locator("#mr-msg-grid [data-mr-msg-menu-btn]").first
        first_menu_btn.click()
        floating_menu = page.locator("#mr-msg-floating-menu")
        floating_menu.wait_for(state="visible", timeout=6000)
        menu_box = floating_menu.bounding_box()
        assert menu_box is not None
        assert menu_box["x"] >= 0 and menu_box["y"] >= 0
        assert menu_box["x"] + menu_box["width"] <= 1442
        assert menu_box["y"] + menu_box["height"] <= 902

        # Chọn 'Xem Workflow' từ menu 3 chấm
        floating_menu.locator("button", has_text="Xem Workflow").first.click()
        _assert_settled(page, "tc-ui-03:menu-view-workflow")

        # --- TC-UI-04: Bấm đủ 5 thẻ bước Workflow + 3 sub-tab inspector + Pull + Replay A/B ---
        for step_key in ("B_ACK", "B_CALLBACK", "PUSH_A", "PULL_A", "A_IN"):
            step_btn = page.locator(f"#mr-wf-diagram-slot button[data-step-key='{step_key}']").first
            step_btn.scroll_into_view_if_needed()
            step_btn.click()
            page.wait_for_function(
                f"() => document.querySelector(\"#mr-wf-diagram-slot button[data-step-key='{step_key}']\")?.getAttribute('aria-pressed') === 'true'",
                timeout=8000,
            )
            _assert_settled(page, f"tc-ui-04:step-{step_key}")

        for tab_label in ("Response", "Headers", "Payload"):
            page.locator("#mr-step-detail-tabs [role='tab']", has_text=tab_label).first.click()
            _assert_settled(page, f"tc-ui-04:inspector-tab-{tab_label}")

        # Gọi thử Pull như A -> kiểm tra #mr-pull-preview-slot dựng JSON Pull
        page.locator("#mr-btn-pull-as-a").click()
        page.wait_for_function(
            "() => (document.getElementById('mr-pull-preview-slot')?.textContent || '').includes('Kết quả gọi thử Pull API')",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-04:pull-as-a")

        # Mở menu 3 chấm trên dòng đầu tiên và thử 'Đẩy lại về A' (dòng 1 là COMPLETED -> B_STATUS=CALLBACK_RECEIVED)
        first_menu_btn = page.locator("#mr-msg-grid [data-mr-msg-menu-btn]").first
        first_menu_btn.click()
        floating_menu.wait_for(state="visible", timeout=6000)
        floating_menu.locator("button", has_text="Đẩy lại về A").first.click()
        _assert_settled(page, "tc-ui-03:menu-replay-a")

        # Chờ nút Replay A sẵn sàng rồi bấm trực tiếp trên panel chi tiết (và Replay B trên dòng 2)
        if page.locator("#mr-btn-replay-a").is_enabled():
            page.locator("#mr-btn-replay-a").click()
            _assert_settled(page, "tc-ui-04:btn-replay-a")

        page.locator("#mr-btn-replay-b").click()
        _assert_settled(page, "tc-ui-04:btn-replay-b")

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_01")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-05: Chạy thử End-to-End thật qua Modal Mock B (3 tiến trình thật!)
# ---------------------------------------------------------------------------


def test_02_live_mock_b_end_to_end_roundtrip(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_message_relay(page, dash_url)

        page.locator("#mr-btn-open-mock").click()
        page.locator("#mr-mock-btn-submit").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-05:open-mock")

        # Chọn tuyến MOCK_DEMO_B, kịch bản SUCCESS, delay 150ms, payload riêng biệt dễ nhận diện
        _select_dmc_option(page, "#mr-mock-route-select", "MOCK_DEMO_B")
        _select_dmc_option(page, "#mr-mock-scenario", "Thành công chuẩn")
        delay_inp = page.locator("#mr-mock-delay-ms")
        delay_inp.fill("150")
        payload_box = page.locator("#mr-mock-payload")
        payload_box.fill(
            json.dumps(
                {"order_id": "ORD-LIVE-E2E-999", "customer_code": "KH-LIVE", "amount": 2500000},
                ensure_ascii=False,
                indent=2,
            )
        )

        page.locator("#mr-mock-btn-submit").click()
        page.locator("#mr-mock-btn-submit").wait_for(state="hidden", timeout=10000)
        _assert_settled(page, "tc-ui-05:submit-mock")

        # Chờ vòng lặp 3 tiến trình (FastAPI -> Relay Worker -> Mock B -> Callback -> Push A) hoàn tất trên UI
        deadline = time.time() + 25
        reached_completed = False
        while time.time() < deadline:
            title_txt = page.locator("#mr-detail-title").text_content() or ""
            wf_txt = page.locator("#mr-wf-diagram-slot").text_content() or ""
            if "Hoàn tất" in title_txt and "Đẩy kết quả về A (Push)" in wf_txt:
                # Kiểm tra bước PUSH_A đã có badge Hoàn tất (tone-ok)
                push_ok = page.evaluate(
                    """() => {
                        const btn = document.querySelector("#mr-wf-diagram-slot button[data-step-key='PUSH_A']");
                        return !!btn && btn.classList.contains('tone-ok');
                    }"""
                )
                if push_ok:
                    reached_completed = True
                    break
            page.locator("#mr-btn-refresh").click()
            page.wait_for_timeout(500)

        assert reached_completed, (
            "Bản tin Mock B không hoàn tất 2 pha trên UI trong 25s! "
            f"title={page.locator('#mr-detail-title').text_content()!r}"
        )
        _assert_settled(page, "tc-ui-05:live-roundtrip-completed")

        # Xác nhận bước B_CALLBACK và PUSH_A đều hiển thị dữ liệu thật
        page.locator("#mr-wf-diagram-slot button[data-step-key='B_CALLBACK']").first.click()
        _assert_settled(page, "tc-ui-05:inspect-b-callback")
        inspector_txt = page.locator("#mr-step-inspector-slot").text_content() or ""
        assert "Chưa có dữ liệu" not in inspector_txt

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_02")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-06 & TC-UI-07: CRUD Tuyến, Khóa SEC-001, Xoay khóa, Copy cURL, Xóa tuyến
# ---------------------------------------------------------------------------


def test_03_routes_crud_lock_rotate_curl_and_delete(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_message_relay(page, dash_url)
        _switch_main_tab(page, "Tuyến kết nối")
        page.wait_for_selector("#mr-rt-grid .tabulator-row", timeout=10000)

        # Thêm tuyến mới
        page.locator("#mr-rt-btn-new").click()
        page.wait_for_function("() => !document.getElementById('mr-rt-code')?.disabled", timeout=8000)
        _assert_settled(page, "tc-ui-06:new-route")

        page.locator("#mr-rt-code").fill("E2E_TEST_RT")
        page.locator("#mr-rt-name").fill("Tuyến Kiểm thử E2E")
        # Dùng IP công cộng chuẩn (example.com) để không phụ thuộc DNS ngoài môi trường cô lập
        page.locator("#mr-rt-b-url").fill("https://93.184.216.34/b")

        # Chuyển đủ 3 sub-tab cấu hình tuyến (connect -> callback -> retry -> connect)
        page.locator("#mr-rt-subtabs [role='tab']", has_text="Callback & Mapping").first.click()
        _assert_settled(page, "tc-ui-06:subtab-callback")
        page.locator("#mr-rt-subtabs [role='tab']", has_text="Retry & Heartbeat").first.click()
        _assert_settled(page, "tc-ui-06:subtab-retry")
        page.locator("#mr-rt-subtabs [role='tab']", has_text="Kết nối A/B").first.click()
        _assert_settled(page, "tc-ui-06:subtab-connect")

        # Lưu tuyến -> mở Modal khóa bí mật khởi tạo 1 lần
        page.locator("#mr-rt-btn-save").click()
        page.locator("#mr-secret-btn-close").wait_for(state="visible", timeout=10000)
        secret_init_txt = (page.locator("#mr-secret-display").text_content() or "").strip()
        assert "A_SECRET=" in secret_init_txt, f"Thiếu khóa bí mật khởi tạo: {secret_init_txt!r}"
        page.locator("#mr-secret-btn-close").click()
        page.locator("#mr-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-06:save-new-route")

        # Xác nhận E2E_TEST_RT xuất hiện trên bảng #mr-rt-grid
        page.wait_for_function(
            "() => (document.getElementById('mr-rt-grid')?.textContent || '').includes('E2E_TEST_RT')",
            timeout=10000,
        )

        # Bật tuyến -> kiểm tra khóa SEC-001 khóa Lưu & Xóa tuyến
        page.locator("#mr-rt-btn-toggle-active").click()
        page.wait_for_function(
            """() => document.getElementById('mr-rt-btn-save')?.disabled === true
                 && document.getElementById('mr-rt-btn-delete')?.disabled === true""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-06:activate-route-sec001-lock")
        assert page.locator("#mr-rt-btn-save").is_disabled()
        assert page.locator("#mr-rt-btn-delete").is_disabled()
        assert "Khóa tuyến" in (page.locator("#mr-rt-btn-toggle-active").text_content() or "")

        # Khóa tuyến -> mở khóa lại Lưu & Xóa tuyến
        page.locator("#mr-rt-btn-toggle-active").click()
        page.wait_for_function(
            """() => document.getElementById('mr-rt-btn-save')?.disabled === false
                 && document.getElementById('mr-rt-btn-delete')?.disabled === false""",
            timeout=8000,
        )
        _assert_settled(page, "tc-ui-06:deactivate-route-unlock")
        assert page.locator("#mr-rt-btn-save").is_enabled()
        assert page.locator("#mr-rt-btn-delete").is_enabled()

        # Xoay khóa bí mật -> kiểm tra modal hiển thị 1 lần + Sao chép + Đóng
        page.locator("#mr-rt-btn-rotate-secret").click()
        page.locator("#mr-secret-btn-close").wait_for(state="visible", timeout=8000)
        rotated_txt = (page.locator("#mr-secret-display").text_content() or "").strip()
        assert "A_SECRET=" in rotated_txt and rotated_txt != secret_init_txt
        page.locator("#mr-secret-btn-copy").click()
        _assert_settled(page, "tc-ui-06:copy-rotated-secret")
        page.locator("#mr-secret-btn-close").click()
        page.locator("#mr-secret-btn-close").wait_for(state="hidden", timeout=8000)
        _assert_settled(page, "tc-ui-06:close-rotated-secret-modal")

        # TC-UI-07: Copy cURL mẫu cho A & B + kiểm tra sơ đồ tĩnh
        assert page.locator("#mr-rt-static-flow-slot .mr-wf-node").count() >= 3
        page.locator("#mr-rt-btn-copy-curl-a").click()
        _assert_settled(page, "tc-ui-07:copy-curl-a")
        assert "E2E_TEST_RT" in (page.locator("#mr-rt-curl-preview").text_content() or "")

        page.locator("#mr-rt-btn-copy-curl-b").click()
        _assert_settled(page, "tc-ui-07:copy-curl-b")
        assert "/api/v1/relay/callbacks/" in (page.locator("#mr-rt-curl-preview").text_content() or "")

        # Xóa tuyến E2E_TEST_RT kèm Modal xác nhận
        page.locator("#mr-rt-btn-delete").click()
        page.locator("#mr-rt-delete-confirm").wait_for(state="visible", timeout=8000)
        _assert_settled(page, "tc-ui-06:open-delete-modal")
        page.locator("#mr-rt-delete-confirm").click()
        page.locator("#mr-rt-delete-confirm").wait_for(state="hidden", timeout=8000)
        page.wait_for_function(
            "() => !(document.getElementById('mr-rt-grid')?.textContent || '').includes('E2E_TEST_RT')",
            timeout=10000,
        )
        _assert_settled(page, "tc-ui-06:confirm-delete-route")

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_03")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-08: Tab 3 Giám sát Heartbeat, Ping & Giả lập Mock B DOWN/UP
# ---------------------------------------------------------------------------


def test_04_heartbeat_ping_and_mock_down_circuit_breaker(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_message_relay(page, dash_url)
        _switch_main_tab(page, "Giám sát Heartbeat")
        page.wait_for_selector("#mr-hlth-grid .tabulator-row", timeout=10000)

        # Ping tất cả ngay
        page.locator("#mr-hlth-btn-ping-all").click()
        _assert_settled(page, "tc-ui-08:ping-all")
        page.wait_for_function(
            "() => (document.getElementById('mr-hlth-grid')?.textContent || '').includes('UP')",
            timeout=10000,
        )

        # Ping từng dòng bằng nút [data-mr-hlth-ping]
        page.locator("#mr-hlth-grid [data-mr-hlth-ping]").first.click()
        _assert_settled(page, "tc-ui-08:ping-single-row")

        # Lọc trạng thái sức khỏe (UP -> Tất cả trạng thái)
        _select_dmc_option(page, "#mr-hlth-filter-status", "Hoạt động (UP)")
        _assert_settled(page, "tc-ui-08:filter-health-up")
        _select_dmc_option(page, "#mr-hlth-filter-status", "Tất cả trạng thái")
        _assert_settled(page, "tc-ui-08:filter-health-all")

        # Chuyển Mock B sang DOWN -> kiểm tra badge & bảng hiện DOWN -> khôi phục về UP
        page.locator("#mr-hlth-btn-toggle-mock-down").click()
        page.wait_for_function(
            """() => (document.getElementById('mr-hlth-mock-badge')?.textContent || '').includes('DOWN')
                 && (document.getElementById('mr-hlth-grid')?.textContent || '').includes('DOWN')""",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-08:toggle-mock-down")

        # Khôi phục Mock B về UP
        page.locator("#mr-hlth-btn-toggle-mock-down").click()
        page.wait_for_function(
            """() => (document.getElementById('mr-hlth-mock-badge')?.textContent || '').includes('UP')""",
            timeout=12000,
        )
        _assert_settled(page, "tc-ui-08:toggle-mock-up")

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_04")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# TC-UI-09: Responsive 1440x900 Light/Dark & 1366x768 (Sidebar open) + 2D Scroll + Screenshots
# ---------------------------------------------------------------------------


def test_05_responsive_dark_mode_2d_scroll_and_screenshots(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    _ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        _open_message_relay(page, dash_url)

        # 1. 1440x900 Light Mode + kiểm tra cuộn 2D + chụp ảnh Monitor, Routes, Health
        page.set_viewport_size({"width": 1440, "height": 900})
        page.wait_for_timeout(200)
        _assert_2d_inner_scroll(page, "1440x900-light")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_monitor_1440_light.png"), full_page=False)

        _switch_main_tab(page, "Tuyến kết nối")
        page.wait_for_selector("#mr-rt-grid .tabulator-row", timeout=10000)
        page.wait_for_timeout(200)
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_routes_1440.png"), full_page=False)

        _switch_main_tab(page, "Giám sát Heartbeat")
        page.wait_for_selector("#mr-hlth-grid .tabulator-row", timeout=10000)
        page.wait_for_timeout(200)
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_health_1440.png"), full_page=False)

        _switch_main_tab(page, "Theo dõi & Workflow")
        page.wait_for_selector("#mr-msg-grid .tabulator-row", timeout=10000)

        # 2. 1440x900 Dark Mode (bấm nút chuyển giao diện trên header)
        theme_btn = page.locator("#app-color-scheme-toggle").first
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'dark'",
            timeout=6000,
        )
        _assert_settled(page, "tc-ui-09:toggle-dark-mode")
        _assert_2d_inner_scroll(page, "1440x900-dark")
        page.screenshot(path=str(_ARCHIVE_DIR / "e2e_monitor_1440_dark.png"), full_page=False)

        # Chuyển về Light Mode trước khi kiểm tra 1366x768
        theme_btn.click()
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-mantine-color-scheme') === 'light'",
            timeout=6000,
        )
        _assert_settled(page, "tc-ui-09:restore-light-mode")

        # 3. 1366x768 với sidebar trái đang mở
        page.set_viewport_size({"width": 1366, "height": 768})
        page.wait_for_timeout(250)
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
        _assert_2d_inner_scroll(page, "1366x768-sidebar-open")

        for shot in (
            "e2e_monitor_1440_light.png",
            "e2e_monitor_1440_dark.png",
            "e2e_routes_1440.png",
            "e2e_health_1440.png",
        ):
            p = _ARCHIVE_DIR / shot
            assert p.exists() and p.stat().st_size > 1000, f"Ảnh chụp {p} không hợp lệ"

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_05")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# RBAC Viewer: chỉ đọc (các nút ghi/phát lại/mock bị vô hiệu hóa)
# ---------------------------------------------------------------------------


def test_06_rbac_viewer_readonly(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "viewer_e2e")
    try:
        _open_message_relay(page, dash_url)

        assert page.locator("#mr-btn-open-mock").is_disabled()
        assert page.locator("#mr-btn-replay-b").is_disabled()
        assert page.locator("#mr-btn-replay-a").is_disabled()
        assert page.locator("#mr-btn-pull-as-a").is_disabled()
        assert page.locator("#mr-btn-open-purge").count() == 0

        # Chọn dòng khác trong bảng để xác nhận cb_load_msg_detail vẫn khóa nút Pull/Replay cho Viewer
        msg_rows = page.locator("#mr-msg-grid .tabulator-row")
        if msg_rows.count() >= 2:
            msg_rows.nth(1).click()
            _assert_settled(page, "test_06:viewer-select-row")
            assert page.locator("#mr-btn-replay-b").is_disabled()
            assert page.locator("#mr-btn-replay-a").is_disabled()
            assert page.locator("#mr-btn-pull-as-a").is_disabled()

        _switch_main_tab(page, "Tuyến kết nối")
        page.wait_for_selector("#mr-rt-grid .tabulator-row", timeout=10000)
        assert page.locator("#mr-rt-btn-new").is_disabled()
        assert page.locator("#mr-rt-btn-save").is_disabled()
        assert page.locator("#mr-rt-btn-delete").is_disabled()
        assert page.locator("#mr-rt-btn-toggle-active").is_disabled()
        assert page.locator("#mr-rt-btn-rotate-secret").is_disabled()

        _switch_main_tab(page, "Giám sát Heartbeat")
        page.wait_for_selector("#mr-hlth-kpi-row", timeout=10000)
        assert page.locator("#mr-hlth-btn-ping-all").is_disabled()
        assert page.locator("#mr-hlth-btn-toggle-mock-down").is_disabled()

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_06")
    finally:
        ctx.close()


# ---------------------------------------------------------------------------
# Data Model Explorer (/data-model): hiển thị đủ 4 bảng RECON_RELAY_* & 0 drift
# ---------------------------------------------------------------------------


def test_07_data_model_explorer_relay_tables_zero_drift(
    relay_e2e_env: dict[str, Any],
    pw_browser: Browser,
) -> None:
    dash_url = relay_e2e_env["dash_url"]
    ctx, page, console_errors, page_errors, http_5xx = _new_logged_in_context(pw_browser, dash_url, "admin_e2e")
    try:
        page.goto(f"{dash_url}/data-model", wait_until="domcontentloaded")
        page.wait_for_selector("#data-model-search", timeout=15000)
        _assert_settled(page, "data-model:initial-load")

        # Kiểm tra badge sức khỏe schema đồng bộ (0 drift)
        health_txt = (page.locator("#data-model-health-container").text_content() or "").strip()
        assert "Schema đồng bộ" in health_txt, f"Phát hiện schema drift trên /data-model: {health_txt!r}"

        # Lọc RECON_RELAY và xác nhận đủ 4 bảng mới xuất hiện trong Explorer
        page.locator("#data-model-search").fill("RECON_RELAY")
        page.wait_for_function(
            "() => (document.body.textContent || '').includes('RECON_RELAY_ROUTE')",
            timeout=10000,
        )
        _assert_settled(page, "data-model:search-recon-relay")

        body_txt = page.locator("body").text_content() or ""
        for tbl in (
            "RECON_RELAY_ROUTE",
            "RECON_RELAY_MESSAGE",
            "RECON_RELAY_HOP_LOG",
            "RECON_RELAY_HEALTH_LOG",
        ):
            assert tbl in body_txt, f"Thiếu bảng {tbl} trên /data-model"

        _assert_zero_errors(console_errors, page_errors, http_5xx, "test_07")
    finally:
        ctx.close()
