"""Playwright E2E phủ 100% component có action cho Task 999 (/ai-playbook):
- Đăng nhập ADMIN -> /ai-playbook -> Tabulator #kb-master-grid nạp 58 mục seed & Detail Pane sạch lỗi.
- Chuyển phân khu (#kb-view-mode), tìm kiếm (#kb-search) & 3 bộ lọc (#kb-filter-tier, #kb-filter-category,
  #kb-filter-project), chọn dòng Tabulator SCR_APPROVAL_WORKFLOWS, kiểm chứng Cảnh báo Nghiệp vụ & Kỹ thuật.
- Tab 2 (Trình sinh Prompt Đa-Stack): đổi Tech Stack sang nextjs-ts-tailwind (giữ CẢNH BÁO LỖI NGHIỆP VỤ),
  đổi biến #kb-prompt-var-project, bật/tắt #kb-prompt-inc-tech, bấm Sao chép Prompt.
- Tab 3 (Xem trước Chuẩn Đa-AI & Lịch sử): duyệt đủ 5 hệ sinh thái AI (antigravity, claude, cursor, copilot,
  windsurf), kiểm chứng đường dẫn & nội dung cập nhật từng đích, bấm Sao chép nội dung.
- Full Admin CRUD + F5 persistence (UI-011) + Sửa (v2) + Thăng hạng UNIVERSAL (v3) + Khôi phục v1 (v4) + Xóa.
- Đồng bộ Repo (#kb-btn-sync-repo), Nhập gói dự án kb-bundle.json (#kb-btn-open-import, dự án WMS_E2E).
- Đóng gói Starter Kit (.zip) qua #kb-exp-download-link -> giải nén kiểm chứng đủ 5 chuẩn AI, kb-bundle.json
  và mở trực tiếp kb-explorer.html trong trang trình duyệt mới với 0 lỗi console/pageerror.
- Phân quyền RBAC cho TEMPLATE_OWNER (#kb-btn-open-export hiện, nút quản trị bị ẩn/khóa).
- Kiểm chứng bố cục 1440x900 (Light & Dark) và 1366x768 (Light): không tràn ngang, không cuộn dọc toàn trang.
- Đo phản hồi main thread (requestAnimationFrame < 1500 ms + hết .dash-spinner) sau mọi action.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile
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
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import metadata, recon_user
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
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=15000)
    t0 = time.perf_counter()
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    raf_ms = (time.perf_counter() - t0) * 1000
    assert raf_ms < max_raf_ms, f"Main thread bị treo/chậm sau action '{label}': {raf_ms:.0f}ms"
    page.wait_for_function("() => !document.querySelector('.dash-spinner')", timeout=15000)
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
    opt = page.locator(
        ".mantine-Select-option:visible, .mantine-Combobox-option:visible",
        has_text=option_text,
    ).first
    opt.wait_for(state="visible", timeout=6000)
    opt.click()
    page.wait_for_timeout(140)


def _click_segment(page: Page, container_id: str, label_text: str) -> None:
    seg = page.locator(f"#{container_id} label", has_text=label_text).first
    seg.scroll_into_view_if_needed()
    seg.click()


def _toggle_dmc_switch(page: Page, input_id: str) -> bool:
    chk = page.locator(f"#{input_id}")
    before = chk.is_checked()
    lbl = page.locator(f"label[for='{input_id}']").first
    if lbl.count() > 0 and lbl.is_visible():
        lbl.click()
    else:
        chk.click(force=True)
    page.wait_for_function(
        f"() => document.getElementById('{input_id}')?.checked === {str(not before).lower()}",
        timeout=6000,
    )
    return not before


@pytest.fixture
def live_ai_playbook_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    app_db = tmp_path / "e2e_ai_playbook.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{app_db.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "test-kb-e2e-fernet-secret")
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-kb-playwright-secret")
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

        _mk_user("kb_admin", "Quản trị Kho Tri thức", ["ADMIN"])
        _mk_user("kb_owner", "Chủ sở hữu Mẫu", ["TEMPLATE_OWNER"])

    engine.dispose()

    port = _find_free_port()
    srv_env = os.environ.copy()
    srv_env["RECON_DB_URL"] = db_url
    srv_env["RECON_STORAGE_DIR"] = str(storage_dir)
    srv_env["RECON_SECRET_KEY"] = "test-kb-e2e-fernet-secret"
    srv_env["FLASK_SECRET_KEY"] = "test-kb-playwright-secret"
    srv_code = (
        "from werkzeug.serving import make_server; "
        "from app.ui.app import create_app; "
        f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
    )
    server_log_path = tmp_path / "e2e_kb_server.log"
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
        raise RuntimeError(
            f"Live server không khởi động kịp:\n{server_log_path.read_text(encoding='utf-8')}"
        )

    try:
        yield {"base_url": base_url, "db_url": db_url, "tmp_path": tmp_path}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        server_log_file.close()
        dispose_db_engines()


def test_ai_playbook_full_actions_e2e(live_ai_playbook_server: dict[str, Any]) -> None:
    base_url: str = live_ai_playbook_server["base_url"]
    tmp_path: Path = live_ai_playbook_server["tmp_path"]

    console_errors: list[str] = []
    page_errors: list[str] = []
    bad_responses: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-background-timer-throttling", "--disable-renderer-backgrounding"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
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
        # 1. ADMIN mở /ai-playbook -> nạp 58 mục seed trong Tabulator + Detail
        # =====================================================================
        _login_as(page, base_url, "kb_admin")
        page.goto(f"{base_url}/ai-playbook", wait_until="domcontentloaded")
        page.wait_for_selector("#kb-master-grid .tabulator-row", timeout=20000)
        page.locator("#kb-detail-tabs-shell").wait_for(state="visible", timeout=15000)
        _assert_ui_responsive(page, "kb:initial-load")

        initial_count_text = (page.locator("#kb-master-count").text_content() or "").strip()
        assert initial_count_text == "58 mục", f"Kỳ vọng 58 mục seed, nhận được: {initial_count_text!r}"
        assert page.locator("#kb-master-grid .tabulator-row").count() > 0
        assert (page.locator("#kb-detail-header-info").text_content() or "").strip() != ""

        # =====================================================================
        # 2. Chuyển phân khu (#kb-view-mode): Hồ sơ màn hình -> Khung chuẩn -> Tất cả
        # =====================================================================
        _click_segment(page, "kb-view-mode", "Hồ sơ màn hình")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() !== '58 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:view-mode-blueprints")
        bp_count = int((page.locator("#kb-master-count").text_content() or "0").split()[0])
        assert bp_count >= 25, f"Kỳ vọng >= 25 Hồ sơ màn hình, nhận được: {bp_count}"

        _click_segment(page, "kb-view-mode", "Khung chuẩn")
        page.wait_for_function(
            f"() => (document.getElementById('kb-master-count')?.textContent || '').trim() !== '{bp_count} mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:view-mode-standards")
        std_count = int((page.locator("#kb-master-count").text_content() or "0").split()[0])
        assert std_count > 0 and bp_count + std_count == 58, (
            f"Tổng phân khu không khớp 58: blueprints={bp_count}, standards={std_count}"
        )

        _click_segment(page, "kb-view-mode", "Tất cả")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '58 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:view-mode-all")

        # =====================================================================
        # 3. Tìm kiếm (#kb-search) & 3 bộ lọc -> chọn SCR_APPROVAL_WORKFLOWS
        # =====================================================================
        # Kiểm chứng trạng thái Trống khi tìm chuỗi không tồn tại
        page.locator("#kb-search").fill("KHONG_TON_TAI_KB_999")
        page.locator("#kb-master-empty").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:search-empty")
        page.locator("#kb-search").fill("")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '58 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:search-clear")

        # Lọc theo Tầng, Danh mục, Dự án rồi nhắm vào SCR_APPROVAL_WORKFLOWS
        _select_dmc_option(page, "#kb-filter-tier", "Riêng dự án")
        _assert_ui_responsive(page, "kb:filter-tier-local")
        _select_dmc_option(page, "#kb-filter-category", "Hồ sơ Màn hình")
        _assert_ui_responsive(page, "kb:filter-category-blueprint")
        _select_dmc_option(page, "#kb-filter-project", "RECONHUB")
        _assert_ui_responsive(page, "kb:filter-project-reconhub")

        page.locator("#kb-search").fill("SCR_APPROVAL_WORKFLOWS")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-grid')?.textContent || '').includes('SCR_APPROVAL_WORKFLOWS')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:search-approval-blueprint")

        # Bấm trực tiếp dòng Tabulator để chọn SCR_APPROVAL_WORKFLOWS
        page.locator("#kb-master-grid .tabulator-row", has_text="SCR_APPROVAL_WORKFLOWS").first.click()
        page.wait_for_function(
            "() => (document.getElementById('kb-detail-header-info')?.textContent || '').includes('SCR_APPROVAL_WORKFLOWS')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:select-row-approval-blueprint")

        # Kiểm chứng 2 thẻ Cảnh báo Lỗi Nghiệp vụ & Kỹ thuật trong Tab 1 (overview)
        biz_card = page.locator("#kb-detail-pitfalls-panel .kb-pitfall-card.is-business")
        tech_card = page.locator("#kb-detail-pitfalls-panel .kb-pitfall-card.is-tech")
        biz_card.wait_for(state="visible", timeout=6000)
        tech_card.wait_for(state="visible", timeout=6000)
        assert biz_card.locator(".kb-pitfall-item").count() >= 1, "SCR_APPROVAL_WORKFLOWS phải có >= 1 bẫy nghiệp vụ"
        assert tech_card.locator(".kb-pitfall-item").count() >= 1, "SCR_APPROVAL_WORKFLOWS phải có >= 1 bẫy kỹ thuật"

        # Đặt lại các bộ lọc về mặc định (giữ nguyên mục đang chọn)
        page.locator("#kb-search").fill("")
        _select_dmc_option(page, "#kb-filter-tier", "Tất cả tầng")
        _select_dmc_option(page, "#kb-filter-category", "Tất cả danh mục")
        _select_dmc_option(page, "#kb-filter-project", "Tất cả dự án")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '58 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:reset-filters")

        # =====================================================================
        # 4. Tab 2: Trình sinh Prompt Đa-Stack
        # =====================================================================
        page.locator("#kb-detail-tabs [role='tab']", has_text="Trình sinh Prompt Đa-Stack").click()
        page.locator("#kb-prompt-output").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-tab-prompt")

        # Đổi Tech Stack từ python-dash-mantine sang nextjs-ts-tailwind
        _select_dmc_option(page, "#kb-prompt-stack", "Next.js")
        page.wait_for_function(
            "() => (document.getElementById('kb-prompt-output')?.textContent || '').includes('Next.js')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:prompt-switch-nextjs")
        prompt_nextjs = page.locator("#kb-prompt-output").text_content() or ""
        assert "Next.js" in prompt_nextjs
        assert "CẢNH BÁO LỖI NGHIỆP VỤ" in prompt_nextjs

        # Đổi biến dự án thành "DemoNextApp"
        page.locator("#kb-prompt-var-project").fill("DemoNextApp")
        page.wait_for_function(
            "() => (document.getElementById('kb-prompt-output')?.textContent || '').includes('DemoNextApp')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:prompt-var-project")

        # Bật/tắt công tắc Kèm bẫy kỹ thuật (#kb-prompt-inc-tech)
        checked_after_off = _toggle_dmc_switch(page, "kb-prompt-inc-tech")
        assert checked_after_off is False
        page.wait_for_function(
            "() => (document.getElementById('kb-prompt-stats')?.textContent || '').includes('0 bẫy kỹ thuật')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:prompt-toggle-tech-off")
        prompt_no_tech = page.locator("#kb-prompt-output").text_content() or ""
        assert "CẢNH BÁO LỖI NGHIỆP VỤ" in prompt_no_tech
        assert "CẢNH BÁO KỸ THUẬT & UI/UX" not in prompt_no_tech

        checked_after_on = _toggle_dmc_switch(page, "kb-prompt-inc-tech")
        assert checked_after_on is True
        page.wait_for_function(
            "() => !(document.getElementById('kb-prompt-stats')?.textContent || '').includes('0 bẫy kỹ thuật')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:prompt-toggle-tech-on")

        # Bấm nút Sao chép Prompt
        page.locator("#kb-btn-copy-prompt").click()
        page.wait_for_function(
            "() => ((document.getElementById('kb-copy-prompt-status')?.textContent) || '').trim().length > 0",
            timeout=6000,
        )
        _assert_ui_responsive(page, "kb:prompt-copy")

        # =====================================================================
        # 5. Tab 3: Xem trước Chuẩn Đa-AI (đủ 5 hệ sinh thái) & Sao chép
        # =====================================================================
        page.locator("#kb-detail-tabs [role='tab']", has_text="Xem trước Chuẩn Đa-AI").click()
        page.locator("#kb-ai-preview-path").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-tab-cross-ai")

        ai_targets_checks = [
            ("Claude Code", ("CLAUDE.md", ".claude/")),
            ("Cursor (.mdc)", (".cursor/rules/", ".mdc")),
            ("GitHub Copilot", (".github/",)),
            ("Windsurf / Cline", (".windsurf/",)),
            ("Antigravity / Codex", (".agents/", "AGENTS.md")),
        ]
        for seg_label, expected_tokens in ai_targets_checks:
            _click_segment(page, "kb-ai-preview-target", seg_label)
            tokens_js = json.dumps(list(expected_tokens))
            page.wait_for_function(
                f"""() => {{
                    const p = (document.getElementById('kb-ai-preview-path')?.textContent || '');
                    const toks = {tokens_js};
                    return toks.some((t) => p.includes(t));
                }}""",
                timeout=10000,
            )
            _assert_ui_responsive(page, f"kb:cross-ai-{seg_label}")
            path_txt = (page.locator("#kb-ai-preview-path").text_content() or "").strip()
            code_txt = (page.locator("#kb-ai-preview-code").text_content() or "").strip()
            assert any(tok in path_txt for tok in expected_tokens), (
                f"Đường dẫn preview cho '{seg_label}' không khớp {expected_tokens}: {path_txt!r}"
            )
            assert len(code_txt) > 30, f"Nội dung preview cho '{seg_label}' quá ngắn"

        page.locator("#kb-btn-copy-ai-preview").click()
        page.wait_for_function(
            "() => ((document.getElementById('kb-copy-ai-status')?.textContent) || '').trim().length > 0",
            timeout=6000,
        )
        _assert_ui_responsive(page, "kb:cross-ai-copy")

        # =====================================================================
        # 6. Full Admin CRUD + F5 Persistence + Sửa v2 + Thăng hạng v3 + Restore v1 (v4) + Xóa
        # =====================================================================
        # 6a. Mở Modal Thêm mục -> tạo SCR_E2E_DEMO (PROJECT_LOCAL)
        page.locator("#kb-btn-new-item").click()
        page.locator("#kb-ed-code").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-new-modal")

        _select_dmc_option(page, "#kb-ed-project", "RECONHUB")
        page.locator("#kb-ed-code").fill("SCR_E2E_DEMO")
        _select_dmc_option(page, "#kb-ed-category", "Hồ sơ Màn hình")
        page.locator("#kb-ed-title").fill("Màn hình E2E Demo V1")
        _select_dmc_option(page, "#kb-ed-tier", "Riêng dự án")
        page.locator("#kb-ed-archetype").fill("MASTER_DETAIL")
        page.locator("#kb-ed-summary").fill("Hồ sơ màn hình thử nghiệm vòng đời CRUD E2E")
        page.locator("#kb-ed-content-md").fill("## Tổng quan E2E\n\nNội dung phiên bản v1 của SCR_E2E_DEMO.")
        page.locator("#kb-ed-prompt-md").fill(
            "Triển khai màn hình {{entity_name}} cho dự án {{project_name}} trên {{db_dialect}}."
        )
        page.locator("#kb-ed-biz-pitfalls-json").fill(
            json.dumps(
                [
                    {
                        "title": "Khóa phiên bản khi lưu đồng thời",
                        "severity": "HIGH",
                        "detail": "Bắt buộc gửi row_version khi cập nhật.",
                        "guard": "Kiểm tra expected_row_version trong Service.",
                    }
                ],
                ensure_ascii=False,
            )
        )
        page.locator("#kb-ed-tech-pitfalls-json").fill(
            json.dumps(
                [
                    {
                        "title": "Không cuộn toàn trang",
                        "severity": "MEDIUM",
                        "detail": "Giữ vùng cuộn nội bộ độc lập trong mỗi pane.",
                        "guard": "Dùng CSS grid minmax(0, 1fr).",
                    }
                ],
                ensure_ascii=False,
            )
        )
        page.locator("#kb-ed-change-note").fill("Tạo mới mục SCR_E2E_DEMO từ E2E")
        page.locator("#kb-ed-save").click()
        page.locator("#kb-ed-code").wait_for(state="hidden", timeout=10000)
        page.wait_for_function(
            "() => (document.getElementById('kb-detail-header-info')?.textContent || '').includes('SCR_E2E_DEMO')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:create-scr-e2e-demo")

        # 6b. F5 reload kiểm chứng bền vững dưới DB (UI-011)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#kb-master-grid .tabulator-row", timeout=20000)
        _assert_ui_responsive(page, "kb:f5-reload")

        page.locator("#kb-search").fill("SCR_E2E_DEMO")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-grid')?.textContent || '').includes('SCR_E2E_DEMO')",
            timeout=10000,
        )
        page.locator("#kb-master-grid .tabulator-row", has_text="SCR_E2E_DEMO").first.click()
        page.wait_for_function(
            "() => (document.getElementById('kb-detail-header-info')?.textContent || '').includes('Màn hình E2E Demo V1')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:f5-select-scr-e2e-demo")

        # 6c. Chỉnh sửa -> v2
        page.locator("#kb-btn-edit-item").click()
        page.locator("#kb-ed-title").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-edit-modal")

        page.locator("#kb-ed-title").fill("Màn hình E2E Demo V2")
        page.locator("#kb-ed-change-note").fill("Cập nhật tiêu đề sang v2")
        page.locator("#kb-ed-save").click()
        page.locator("#kb-ed-title").wait_for(state="hidden", timeout=10000)
        page.wait_for_function(
            """() => {
                const h = document.getElementById('kb-detail-header-info')?.textContent || '';
                return h.includes('Màn hình E2E Demo V2') && h.includes('v2');
            }""",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:save-edit-v2")

        # 6d. Thăng hạng lên UNIVERSAL -> v3 (Tầng thành Chung)
        page.locator("#kb-btn-open-promote").wait_for(state="visible", timeout=8000)
        page.locator("#kb-btn-open-promote").click()
        page.locator("#kb-prom-confirm").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-promote-modal")

        page.locator("#kb-prom-note").fill("Thăng hạng lên chuẩn dùng chung toàn bộ dự án")
        page.locator("#kb-prom-confirm").click()
        page.locator("#kb-prom-confirm").wait_for(state="hidden", timeout=10000)
        page.wait_for_function(
            """() => {
                const h = document.getElementById('kb-detail-header-info')?.textContent || '';
                return h.includes('v3') && h.includes('Chung mọi dự án');
            }""",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:confirm-promote-v3")
        assert not page.locator("#kb-btn-open-promote").is_visible()

        # 6e. Mở Tab 3 -> Khôi phục phiên bản v1 -> v4 và phục hồi tiêu đề gốc V1
        page.locator("#kb-detail-tabs [role='tab']", has_text="Xem trước Chuẩn Đa-AI").click()
        page.locator("[id*='kb-btn-restore-rev']").first.wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "kb:tab3-revisions-visible")

        rev_v1_btn = (
            page.locator("#kb-revisions-panel .kb-rev-row")
            .filter(has=page.locator(".kb-mono", has_text="v1"))
            .locator("[id*='kb-btn-restore-rev']")
            .first
        )
        rev_v1_btn.scroll_into_view_if_needed()
        rev_v1_btn.click()
        page.wait_for_function(
            """() => {
                const h = document.getElementById('kb-detail-header-info')?.textContent || '';
                return h.includes('v4') && h.includes('Màn hình E2E Demo V1');
            }""",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:restore-rev-v1-to-v4")

        # 6f. Xóa: thử Hủy trước -> rồi Xác nhận xóa
        page.locator("#kb-btn-open-delete").click()
        page.locator("#kb-del-cancel").wait_for(state="visible", timeout=8000)
        page.locator("#kb-del-cancel").click()
        page.locator("#kb-del-cancel").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "kb:delete-cancel")

        page.locator("#kb-btn-open-delete").click()
        page.locator("#kb-del-confirm").wait_for(state="visible", timeout=8000)
        page.locator("#kb-del-confirm").click()
        page.locator("#kb-del-confirm").wait_for(state="hidden", timeout=10000)
        page.locator("#kb-master-empty").wait_for(state="visible", timeout=10000)
        _assert_ui_responsive(page, "kb:delete-confirm")

        # Xóa bộ lọc tìm kiếm trở về toàn bộ danh sách
        page.locator("#kb-search").fill("")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '58 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:clear-search-after-delete")

        # =====================================================================
        # 7. Đồng bộ Repo (#kb-btn-sync-repo) -> kiểm chứng toast thành công
        # =====================================================================
        page.locator("#kb-btn-sync-repo").click()
        page.wait_for_function(
            "() => (document.body.textContent || '').includes('Đã đồng bộ từ Repo ReconHub')",
            timeout=15000,
        )
        _assert_ui_responsive(page, "kb:sync-repo")

        # =====================================================================
        # 8. Nhập gói dự án (#kb-btn-open-import) cho dự án WMS_E2E
        # =====================================================================
        page.locator("#kb-btn-open-import").click()
        page.locator("#kb-import-json-text").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-import-modal")

        sample_bundle = {
            "schema_version": "1.0",
            "source_project": "WMS_E2E",
            "projects": [
                {
                    "code": "WMS_E2E",
                    "name": "Hệ thống Kho WMS E2E",
                    "tech_stack_summary": "Next.js + FastAPI + PostgreSQL",
                    "description": "Gói tri thức thử nghiệm nhập liên dự án",
                }
            ],
            "items": [
                {
                    "code": "WMS_INBOUND_RULE",
                    "project_code": "WMS_E2E",
                    "title": "Quy tắc Nhập kho WMS E2E",
                    "category": "ARCHITECTURE",
                    "scope_tier": "PROJECT_LOCAL",
                    "summary": "Chống trùng phiếu nhập kho khi quét mã vạch nhiều lần",
                    "content_md": "## Quy tắc WMS\n\nÁp dụng idempotency key trên từng phiếu nhập kho.",
                    "prompt_core_md": "Triển khai phiếu nhập kho cho {{project_name}} bảo đảm idempotent.",
                    "business_pitfalls": [
                        {
                            "title": "Quét đúp mã kiện hàng",
                            "severity": "HIGH",
                            "detail": "Thiết bị quét có thể gửi trùng request trong 500ms.",
                            "guard": "Khóa duy nhất (receipt_no, barcode) dưới CSDL.",
                        }
                    ],
                    "tech_pitfalls": [],
                }
            ],
        }
        page.locator("#kb-import-json-text").fill(json.dumps(sample_bundle, ensure_ascii=False, indent=2))
        page.locator("#kb-import-confirm").click()
        page.locator("#kb-import-json-text").wait_for(state="hidden", timeout=10000)
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '59 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:import-bundle-wms")

        # Xác nhận mục vừa nhập xuất hiện khi tìm kiếm
        page.locator("#kb-search").fill("WMS_INBOUND_RULE")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-grid')?.textContent || '').includes('WMS_INBOUND_RULE')",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:verify-imported-item")
        page.locator("#kb-search").fill("")
        page.wait_for_function(
            "() => (document.getElementById('kb-master-count')?.textContent || '').trim() === '59 mục'",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:clear-search-after-import")

        # =====================================================================
        # 9. Đóng gói Starter Kit (.zip) -> kiểm chứng cấu trúc ZIP & kb-explorer.html
        # =====================================================================
        page.locator("#kb-btn-open-export").click()
        page.locator("#kb-exp-project-name").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:open-export-modal")

        page.locator("#kb-exp-project-name").fill("StarterE2E")
        page.locator("#kb-exp-project-code").fill("STARTER_E2E")
        page.wait_for_function(
            """() => {
                const href = document.getElementById('kb-exp-download-link')?.getAttribute('href') || '';
                return href.includes('project_name=StarterE2E') && href.includes('project_code=STARTER_E2E');
            }""",
            timeout=10000,
        )
        _assert_ui_responsive(page, "kb:export-params-updated")

        # Kiểm chứng mặc định đã chọn đủ 5 hệ sinh thái AI trong URL tải
        export_href = page.locator("#kb-exp-download-link").get_attribute("href") or ""
        for ai_code in ("antigravity", "claude", "cursor", "copilot", "windsurf"):
            assert ai_code in export_href, f"Thiếu AI target {ai_code!r} trong href: {export_href!r}"

        # Kích hoạt tải file thực qua #kb-exp-download-link
        with page.expect_download(timeout=20000) as download_info:
            page.locator("#kb-exp-download-link").click()
        download = download_info.value
        zip_path = tmp_path / (download.suggested_filename or "starter_e2e.zip")
        download.save_as(str(zip_path))
        _assert_ui_responsive(page, "kb:export-download-zip")

        page.locator("#kb-exp-close").click()
        page.locator("#kb-exp-project-name").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "kb:close-export-modal")

        # Kiểm tra toàn bộ nội dung gói .zip
        assert zip_path.exists() and zip_path.stat().st_size > 1000
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            assert "AGENTS.md" in names, f"Thiếu AGENTS.md trong ZIP: {sorted(names)[:20]}"
            assert "CLAUDE.md" in names, "Thiếu CLAUDE.md trong ZIP"
            assert any(n.startswith(".cursor/rules/") and n.endswith(".mdc") for n in names), (
                "Thiếu tệp .cursor/rules/*.mdc trong ZIP"
            )
            assert ".github/copilot-instructions.md" in names, "Thiếu .github/copilot-instructions.md trong ZIP"
            assert any(n.startswith(".windsurf/rules/") for n in names), "Thiếu tệp .windsurf/rules/* trong ZIP"
            assert "kb-bundle.json" in names, "Thiếu kb-bundle.json trong ZIP"
            assert "kb-explorer.html" in names, "Thiếu kb-explorer.html trong ZIP"

            explorer_html_path = tmp_path / "extracted_kb_explorer.html"
            explorer_html_path.write_bytes(zf.read("kb-explorer.html"))

        # Mở kb-explorer.html trên 1 trang trình duyệt mới -> 0 console error, 0 pageerror
        explorer_console_errors: list[str] = []
        explorer_page_errors: list[str] = []
        explorer_page = context.new_page()
        explorer_page.on(
            "console",
            lambda msg: explorer_console_errors.append(msg.text)
            if msg.type == "error" and not _is_noise(msg.text)
            else None,
        )
        explorer_page.on("pageerror", lambda err: explorer_page_errors.append(str(err)))
        explorer_page.goto(explorer_html_path.as_uri(), wait_until="load")
        explorer_page.wait_for_timeout(300)
        explorer_body = (explorer_page.locator("body").text_content() or "").strip()
        assert "StarterE2E" in explorer_body and len(explorer_body) > 200
        explorer_page.close()
        assert explorer_console_errors == [], f"kb-explorer.html console errors: {explorer_console_errors}"
        assert explorer_page_errors == [], f"kb-explorer.html page errors: {explorer_page_errors}"

        # =====================================================================
        # 11a. Kiểm tra bố cục 1440x900 (Light & Dark) và 1366x768 (Light) với ADMIN
        # =====================================================================
        for vw, vh, scheme in [(1440, 900, "light"), (1440, 900, "dark"), (1366, 768, "light")]:
            page.set_viewport_size({"width": vw, "height": vh})
            page.evaluate(
                f"() => document.documentElement.setAttribute('data-mantine-color-scheme', '{scheme}')"
            )
            page.wait_for_timeout(180)
            metrics = page.evaluate(
                """() => ({
                    scrollWidth: document.documentElement.scrollWidth,
                    innerWidth: window.innerWidth,
                    scrollHeight: document.documentElement.scrollHeight,
                    innerHeight: window.innerHeight
                })"""
            )
            assert metrics["scrollWidth"] <= metrics["innerWidth"] + 2, (
                f"/ai-playbook tràn ngang ở {vw}x{vh} ({scheme}): {metrics}"
            )
            assert metrics["scrollHeight"] <= metrics["innerHeight"] + 4, (
                f"/ai-playbook phát sinh cuộn dọc toàn trang ở {vw}x{vh} ({scheme}): {metrics}"
            )
        page.set_viewport_size({"width": 1440, "height": 900})
        page.evaluate("() => document.documentElement.setAttribute('data-mantine-color-scheme', 'light')")

        # =====================================================================
        # 10. Kiểm chứng RBAC cho TEMPLATE_OWNER
        # =====================================================================
        _login_as(page, base_url, "kb_owner")
        page.goto(f"{base_url}/ai-playbook", wait_until="domcontentloaded")
        page.wait_for_selector("#kb-master-grid .tabulator-row", timeout=20000)
        _assert_ui_responsive(page, "kb:owner-initial-load")

        # TEMPLATE_OWNER được dùng Đóng gói Starter Kit, không thấy/không bật nút quản trị
        assert page.locator("#kb-btn-open-export").is_visible()
        assert not page.locator("#kb-btn-open-export").is_disabled()
        assert not page.locator("#kb-btn-new-item").is_visible()
        assert page.locator("#kb-btn-new-item").is_disabled()
        assert not page.locator("#kb-btn-sync-repo").is_visible()
        assert page.locator("#kb-btn-sync-repo").is_disabled()
        assert not page.locator("#kb-btn-open-import").is_visible()
        assert page.locator("#kb-btn-open-import").is_disabled()
        assert not page.locator("#kb-btn-edit-item").is_visible()
        assert not page.locator("#kb-btn-open-delete").is_visible()

        # TEMPLATE_OWNER vẫn mở được modal đóng gói bình thường
        page.locator("#kb-btn-open-export").click()
        page.locator("#kb-exp-close").wait_for(state="visible", timeout=8000)
        _assert_ui_responsive(page, "kb:owner-open-export")
        page.locator("#kb-exp-close").click()
        page.locator("#kb-exp-close").wait_for(state="hidden", timeout=8000)
        _assert_ui_responsive(page, "kb:owner-close-export")

        browser.close()

    assert console_errors == [], f"Console errors: {console_errors}"
    assert page_errors == [], f"Page errors: {page_errors}"
    assert bad_responses == [], f"HTTP >= 400 responses: {bad_responses}"
