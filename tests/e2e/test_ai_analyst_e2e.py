"""Playwright E2E full-action + 2D Scroll (E2E-001) cho Task 1003 (/ai-analyst)."""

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from playwright.sync_api import Page, sync_playwright
from sqlalchemy import create_engine

from app.core.auth import hash_password
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_user,
)
from app.services.menu_sync import sync_from_code

_CONSOLE_NOISE = (
    "ERR_TUNNEL_CONNECTION_FAILED",
    "ERR_CONNECTION_ABORTED",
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


def _assert_ui_responsive(page: Page, label: str, max_raf_ms: float = 1500.0) -> None:
    page.wait_for_timeout(200)
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", polling=100, timeout=15000)
    t0 = time.perf_counter()
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    raf_ms = (time.perf_counter() - t0) * 1000
    assert raf_ms < max_raf_ms, f"Main thread chậm sau '{label}': {raf_ms:.0f}ms"


class _MockOllamaHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path.startswith("/api/tags"):
            body = json.dumps(
                {
                    "models": [
                        {
                            "name": "qwen2.5:7b",
                            "size": 4_000_000_000,
                            "details": {"parameter_size": "7B", "quantization_level": "Q4_K_M", "family": "qwen2"},
                        }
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

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        _ = self.rfile.read(length)
        if self.path.startswith("/api/chat"):
            reply = {
                "intent": {
                    "dimensions": [{"field_id": 11}],
                    "measures": [{"measure_id": 21}],
                    "filters": [],
                    "sorts": [{"target_type": "MEASURE", "id": 21, "direction": "DESC"}],
                    "visual_type": "TABLE",
                    "limit": 100,
                },
                "chart_spec": {
                    "chart_type": "table",
                    "title": "Tổng doanh thu theo chi nhánh",
                    "x_field": "BRANCH_NAME",
                    "y_fields": ["TOTAL_AMOUNT"],
                },
                "summary": "Tổng doanh thu được tổng hợp theo từng chi nhánh.",
            }
            body = json.dumps(
                {
                    "model": "qwen2.5:7b",
                    "message": {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)},
                    "done": True,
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


@pytest.fixture(scope="module")
def e2e_analyst_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, str]]:
    tmp_dir = tmp_path_factory.mktemp("ai_analyst_e2e")
    db_path = tmp_dir / "e2e_analyst.db"
    storage_dir = tmp_dir / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_path.as_posix()}"

    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    sync_from_code(eng)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(eng)

    now = utc_now_naive()
    with eng.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE FACT_SALES_E2E (ID INTEGER PRIMARY KEY, BRANCH_NAME TEXT, AMOUNT INTEGER)"
        )
        for i in range(1, 26):
            conn.exec_driver_sql(
                f"INSERT INTO FACT_SALES_E2E (ID, BRANCH_NAME, AMOUNT) VALUES ({i}, 'Chi nhánh {i:02d}', {i * 1000})"
            )
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin",
                FULL_NAME="Admin E2E",
                PASSWORD_HASH=hash_password("Test@123456"),
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        seed_perm_basics(eng, {1: ["ADMIN"]}, conn=conn)
        conn.execute(
            recon_data_source.insert().values(
                ID=1,
                NAME="SQLite E2E",
                ENV="DEV",
                DB_TYPE="SQLITE",
                FILE_PATH=str(db_path),
                PURPOSE="SOURCE",
                IS_ACTIVE="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model.insert().values(
                ID=10,
                CODE="E2E_SALES",
                NAME="Doanh thu E2E",
                DATA_SOURCE_ID=1,
                ACTIVE_VERSION_ID=100,
                IS_ARCHIVED="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model_ver.insert().values(
                ID=100,
                MODEL_ID=10,
                VERSION_NO=1,
                STATUS="ACTIVE",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_BY="admin",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_rpt_model_table.insert().values(
                ID=1,
                MODEL_VERSION_ID=100,
                SOURCE_OWNER="",
                SOURCE_OBJECT="FACT_SALES_E2E",
                DISPLAY_NAME="Doanh thu E2E",
                ALIAS="fact",
                TABLE_ROLE="FACT",
                GRAIN_DESC="1 dòng = 1 giao dịch",
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                ID=11,
                TABLE_ID=1,
                FIELD_CODE="BRANCH_NAME",
                SOURCE_COLUMN="BRANCH_NAME",
                DISPLAY_NAME="Chi nhánh",
                DATA_TYPE="STRING",
                FIELD_ROLE="DIMENSION",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=1,
            )
        )
        conn.execute(
            recon_rpt_model_field.insert().values(
                ID=12,
                TABLE_ID=1,
                FIELD_CODE="AMOUNT",
                SOURCE_COLUMN="AMOUNT",
                DISPLAY_NAME="Doanh thu",
                DATA_TYPE="NUMBER",
                FIELD_ROLE="MEASURE_CANDIDATE",
                DEFAULT_AGG="SUM",
                IS_VISIBLE="Y",
                DISPLAY_ORDER=2,
            )
        )
        conn.execute(
            recon_rpt_model_measure.insert().values(
                ID=21,
                MODEL_VERSION_ID=100,
                CODE="TOTAL_AMOUNT",
                NAME="Tổng doanh thu",
                MEASURE_TYPE="SIMPLE",
                TABLE_ID=1,
                BASE_FIELD_ID=12,
                AGGREGATION="SUM",
            )
        )
    eng.dispose()
    dispose_db_engines()

    mock_ollama = ThreadingHTTPServer(("127.0.0.1", 0), _MockOllamaHandler)
    ollama_port = int(mock_ollama.server_address[1])
    ollama_thread = threading.Thread(target=mock_ollama.serve_forever, daemon=True)
    ollama_thread.start()

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env["RECON_DB_URL"] = db_url
    env["RECON_STORAGE_DIR"] = str(storage_dir)
    env["OLLAMA_BASE_URL"] = f"http://127.0.0.1:{ollama_port}"
    env["RECON_SECRET_KEY"] = "e2e-test-secret-key-1003"
    env["PYTHONUTF8"] = "1"

    server_log_path = tmp_dir / "e2e_ai_analyst_server.log"
    server_log_file = server_log_path.open("w", encoding="utf-8", buffering=1)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "from werkzeug.serving import make_server; "
                "from app.ui.app import create_app; "
                f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
            ),
        ],
        env=env,
        stdout=server_log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )

    deadline = time.time() + 30
    ready = False
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as resp:
                if resp.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.3)

    if not ready:
        proc.terminate()
        server_log_file.close()
        out = server_log_path.read_text(encoding="utf-8", errors="replace") if server_log_path.exists() else ""
        mock_ollama.shutdown()
        raise RuntimeError(f"Dash server không khởi động kịp cho E2E: {out}")

    try:
        yield {"base_url": base_url}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()
        mock_ollama.shutdown()


def test_ai_analyst_full_e2e_and_2d_scroll(e2e_analyst_env: dict[str, str]) -> None:
    base_url = e2e_analyst_env["base_url"]
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True)
        page = context.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and not _is_noise(m.text) else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))

        # 1. Đăng nhập ADMIN
        page.goto(f"{base_url}/login", wait_until="domcontentloaded")
        page.locator("#login-username").fill("admin")
        page.locator("#login-password").fill("Test@123456")
        page.locator("#login-submit-btn").click()
        page.wait_for_url(lambda u: "/login" not in u, timeout=15000)

        # 2. Mở /ai-analyst
        page.goto(f"{base_url}/ai-analyst", wait_until="domcontentloaded")
        page.locator("#ai-analyst-page-root").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "initial_load")
        # Nút gửi tròn phải canh giữa theo chiều dọc với ô nhập câu hỏi (không lệch xuống dưới)
        align_diff = page.evaluate("""() => {
            const inp = document.getElementById('ai-analyst-question-input');
            const btn = document.getElementById('ai-analyst-btn-send');
            if (!inp || !btn) return 999;
            const ri = inp.getBoundingClientRect();
            const rb = btn.getBoundingClientRect();
            return Math.abs((ri.top + ri.height / 2) - (rb.top + rb.height / 2));
        }""")
        assert align_diff <= 2.5, f"Nút gửi lệch tâm dọc so với ô chat: {align_diff}px"
        # Slider Kiểm chứng & SQL mặc định ẩn
        assert page.locator("#ai-analyst-sql-slider.ai-analyst-slider-closed").count() == 1

        # 2b. Phương án B: mở modal Tree Chọn trường gửi LLM, kiểm tra bộ đếm realtime & lưu
        page.locator("#ai-analyst-btn-open-fields").click()
        page.locator("#ai-analyst-btn-fields-save").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "open_fields_modal")
        assert "Đã chọn: 0 / 2 trường" in (page.locator("#ai-analyst-fields-count-badge").text_content() or "")
        page.locator('[id*="ai-analyst-tree-toggle-tbl"]').first.click()
        _assert_ui_responsive(page, "toggle_table_tree")
        assert "Đã chọn: 2 / 2 trường" in (page.locator("#ai-analyst-fields-count-badge").text_content() or "")
        page.locator("#ai-analyst-btn-fields-save").click()
        _assert_ui_responsive(page, "save_fields_cfg")
        assert "Trường LLM (2/2)" in page.locator("#ai-analyst-btn-open-fields").inner_text()

        # 2c. Phương án A: mở modal Câu hỏi mẫu, thêm câu hỏi tùy chỉnh, lưu -> hiển thị chip mới trên màn chào
        page.locator("#ai-analyst-btn-open-samples").click()
        page.locator("#ai-analyst-btn-samples-save").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "open_samples_modal")
        page.locator("#ai-analyst-sample-new-input").fill("Doanh thu tùy chỉnh E2E")
        page.locator("#ai-analyst-btn-sample-add").click()
        _assert_ui_responsive(page, "add_custom_sample")
        assert "4 / 20 câu hỏi" in (page.locator("#ai-analyst-samples-count-badge").text_content() or "")
        page.locator("#ai-analyst-btn-samples-save").click()
        _assert_ui_responsive(page, "save_samples_cfg")
        assert "Câu hỏi mẫu (4)" in page.locator("#ai-analyst-btn-open-samples").inner_text()
        assert "Doanh thu tùy chỉnh E2E" in page.locator("#ai-analyst-messages-pane").inner_text()

        # 3. Bấm Cuộc trò chuyện mới (Gemini/Claude style) -> KHÔNG tạo phiên rỗng 'Phân tích dữ liệu mới'
        page.locator("#ai-analyst-btn-new-session").click()
        _assert_ui_responsive(page, "new_session_1")
        page.locator("#ai-analyst-btn-new-session").click()
        _assert_ui_responsive(page, "new_session_2")
        sidebar_text = page.locator("#ai-analyst-session-list-wrap").inner_text()
        assert "Phân tích dữ liệu mới" not in sidebar_text
        pane_empty_text = page.locator("#ai-analyst-messages-pane").inner_text()
        assert "Xin chào Admin E2E" in pane_empty_text
        assert "Tôi là Trợ lý AI Dữ liệu, tôi có thể giúp gì cho bạn?" in pane_empty_text
        assert "Sẵn sàng hỏi đáp dữ liệu" not in pane_empty_text

        # Bấm được ngay các icon chế độ xem ngay cả khi ở màn hình nháp (không bị khóa disabled)
        page.locator("#ai-analyst-tb-view-bar").click()
        _assert_ui_responsive(page, "draft_switch_bar")
        assert "ai-analyst-rail-btn-active" in (page.locator("#ai-analyst-tb-view-bar").get_attribute("class") or "")
        page.locator("#ai-analyst-tb-view-table").click()
        _assert_ui_responsive(page, "draft_switch_table")
        assert "ai-analyst-rail-btn-active" in (page.locator("#ai-analyst-tb-view-table").get_attribute("class") or "")

        # 4. Bấm chip câu hỏi mẫu & bấm Enter trực tiếp -> không khựng màn hình, tự tạo phiên, mặc định hiển thị dmc.Table (20 dòng/trang)
        page.locator('[id*="ai-analyst-sample-chip"]').first.click()
        _assert_ui_responsive(page, "sample_chip")
        q_chip = page.locator("#ai-analyst-question-input").input_value()
        assert q_chip != ""
        page.locator("#ai-analyst-question-input").press("Enter")
        _assert_ui_responsive(page, "send_question_enter")

        page.locator(".ai-analyst-chat-table-wrap table").first.wait_for(state="visible", timeout=15000)
        assert page.locator(".ag-root").count() == 0
        # Tiêu đề cột bảng phải dùng display_name tiếng Việt
        tbl_head_text = page.locator(".ai-analyst-chat-table-wrap thead").first.inner_text()
        assert "Chi nhánh" in tbl_head_text
        assert "Tổng doanh thu" in tbl_head_text
        # Trang 1 hiển thị đúng 20 dòng trên tổng 25 dòng
        assert page.locator(".ai-analyst-chat-table-wrap tbody tr").count() == 20
        assert "Trang 1/2" in page.locator(".ai-analyst-table-pager").first.inner_text()
        # Chuyển sang Trang 2 thấy 5 dòng còn lại
        page.locator('.ai-analyst-table-pager button:has-text("Sau")').first.click()
        page.locator(".ai-analyst-table-pager", has_text="Trang 2/2").first.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "table_page_2")
        assert "Trang 2/2" in page.locator(".ai-analyst-table-pager").first.inner_text()
        assert page.locator(".ai-analyst-chat-table-wrap tbody tr").count() == 5

        msg_pane_text = page.locator("#ai-analyst-messages-pane").inner_text()
        assert "Tổng doanh thu được tổng hợp" in msg_pane_text
        assert "Quá trình xử lý" in msg_pane_text
        assert "SELECT" in page.locator(".ai-analyst-sql-compiled").first.inner_text().upper()
        # Phiên mới tạo trong sidebar mang tên câu hỏi chứ không phải 'Phân tích dữ liệu mới'
        assert q_chip[:30] in page.locator("#ai-analyst-session-list-wrap").inner_text()
        # Icon Xuất Excel & Xuất Word khác biệt rõ ràng và toolbar rail có padding nổi khối
        xlsx_icon = page.locator("#ai-analyst-btn-export-xlsx svg, #ai-analyst-btn-export-xlsx span").first.get_attribute("data-icon") or ""
        docx_icon = page.locator("#ai-analyst-btn-export-docx svg, #ai-analyst-btn-export-docx span").first.get_attribute("data-icon") or ""
        if xlsx_icon and docx_icon:
            assert xlsx_icon != docx_icon
        rail_margin = page.evaluate(
            """() => {
                const r = document.querySelector('#ai-analyst-top-toolbar-host');
                const p = r.parentElement;
                const rr = r.getBoundingClientRect();
                const pr = p.getBoundingClientRect();
                return { topGap: rr.top - pr.top, leftGap: rr.left - pr.left, bottomGap: pr.bottom - rr.bottom, rad: getComputedStyle(r).borderRadius };
            }"""
        )
        assert rail_margin["topGap"] >= 10 and rail_margin["leftGap"] >= 10 and rail_margin["bottomGap"] >= 10
        assert "18px" in rail_margin["rad"]
        # Mở xem Dữ liệu gửi vào LLM
        page.locator(".ai-analyst-sub-summary", has_text="Dữ liệu gửi vào LLM").first.click()
        assert "Doanh thu E2E" in page.locator(".ai-analyst-sub-details pre").first.inner_text()

        # 5. Đổi dạng xem từ thanh Toolbar icon dọc bên trái (Cột -> KPI -> Bảng) & kiểm tra tooltip hover
        page.locator("#ai-analyst-tb-view-bar").hover()
        page.locator("#ai-analyst-tb-view-bar").click()
        _assert_ui_responsive(page, "rail_switch_bar")
        page.locator(".ai-analyst-result-card .js-plotly-plot").first.wait_for(state="visible", timeout=15000)

        page.locator("#ai-analyst-tb-view-kpi").click()
        _assert_ui_responsive(page, "rail_switch_kpi")
        page.locator("#ai-analyst-tb-view-table").click()
        _assert_ui_responsive(page, "rail_switch_table")
        page.locator(".ai-analyst-chat-table-wrap table").first.wait_for(state="visible", timeout=10000)

        # 6. Mở Slider Kiểm chứng & SQL từ nút trên thanh icon rail trái -> bấm Chạy lại Test -> đóng Slider
        page.locator("#ai-analyst-btn-toggle-sql-slider").click()
        page.locator("#ai-analyst-sql-slider:not(.ai-analyst-slider-closed)").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "open_sql_slider")
        assert page.locator("#ai-analyst-sql-slider.ai-analyst-slider-closed").count() == 0
        assert "SELECT" in page.locator("#ai-analyst-panel-sql").inner_text().upper()
        page.locator("#ai-analyst-btn-retest").click()
        _assert_ui_responsive(page, "retest_sql")
        page.locator("#ai-analyst-btn-close-sql-slider").click()
        page.locator("#ai-analyst-sql-slider.ai-analyst-slider-closed").wait_for(state="attached", timeout=10000)
        _assert_ui_responsive(page, "close_sql_slider")
        assert page.locator("#ai-analyst-sql-slider.ai-analyst-slider-closed").count() == 1

        # 7. Kiểm tra tải Excel & Word từ thanh icon rail trái
        xlsx_href = page.locator("#ai-analyst-link-export-xlsx").get_attribute("href") or ""
        docx_href = page.locator("#ai-analyst-link-export-docx").get_attribute("href") or ""
        assert "/download/ai-analyst-export/" in xlsx_href
        assert "/download/ai-analyst-export/" in docx_href
        resp_xlsx = page.request.get(f"{base_url}{xlsx_href}")
        assert resp_xlsx.status == 200
        assert len(resp_xlsx.body()) > 500
        resp_docx = page.request.get(f"{base_url}{docx_href}")
        assert resp_docx.status == 200
        assert len(resp_docx.body()) > 500

        # 8. F5 Reload xác nhận dữ liệu bền vững & hiện ngay dmc.Table (UI-011)
        page.reload(wait_until="domcontentloaded")
        page.locator("#ai-analyst-page-root").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "reload_persist")
        page.locator(".ai-analyst-chat-table-wrap table").first.wait_for(state="visible", timeout=10000)
        assert "Tổng doanh thu" in page.locator("#ai-analyst-messages-pane").inner_text()

        # 9. Kiểm tra thu gọn/mở rộng Sidebar trái + E2E-001 viewport 1366x768 & 1440x900
        page.locator("#ai-analyst-btn-toggle-sidebar").click()
        _assert_ui_responsive(page, "collapse_sidebar")
        assert page.locator("#ai-analyst-sidebar.ai-analyst-sidebar-closed").count() == 1
        page.locator("#ai-analyst-btn-toggle-sidebar").click()
        _assert_ui_responsive(page, "expand_sidebar")

        for vw, vh in ((1440, 900), (1366, 768)):
            page.set_viewport_size({"width": vw, "height": vh})
            page.wait_for_timeout(150)
            box = page.evaluate(
                """() => {
                    const root = document.querySelector('#ai-analyst-page-root');
                    const r = root.getBoundingClientRect();
                    return { bottom: r.bottom, ih: window.innerHeight, sw: document.documentElement.scrollWidth, iw: window.innerWidth };
                }"""
            )
            assert box["bottom"] <= box["ih"] + 2, f"Tràn dọc ở {vw}x{vh}: {box}"
            assert box["sw"] <= box["iw"] + 2, f"Tràn ngang ở {vw}x{vh}: {box}"

        # 10. Xóa phiên trên Sidebar trái
        page.locator('[id*="ai-analyst-del-session"]').first.click()
        _assert_ui_responsive(page, "delete_session")

        assert console_errors == [], f"Console errors: {console_errors}"
        assert page_errors == [], f"Page errors: {page_errors}"
        browser.close()
