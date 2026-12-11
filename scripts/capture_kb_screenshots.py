"""Chụp ảnh màn hình tự động (Playwright) cho AI Playbook & Knowledge Base.

Tạo ảnh PNG cho các màn hình chính, tab/tính năng nổi bật và modal/drawer,
đồng thời xuất ``manifest.json`` phục vụ nhúng vào KB Explorer & tài liệu.

Ví dụ:
    uv run poe kb-screenshots --screens SCR_AI_PLAYBOOK,SCR_DASHBOARD
    uv run poe kb-screenshots --viewport 1440x900 --output-dir docs/ai-playbook/screenshots
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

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

logger = logging.getLogger("kb_screenshots")

CaptureKind = Literal["SCREEN", "FEATURE", "MODAL"]


@dataclass(frozen=True, slots=True)
class CaptureStep:
    """Một bước chụp ảnh trong màn hình (màn hình chính, tab/feature, hoặc modal)."""

    id: str
    title: str
    kind: CaptureKind
    click_selector: str | None = None
    wait_selector: str | None = None
    close_selector: str | None = None
    close_with_escape: bool = False
    wait_ms: int = 350


@dataclass(frozen=True, slots=True)
class ScreenCaptureSpec:
    """Cấu hình chụp ảnh cho một màn hình ReconHub."""

    screen_code: str
    route: str
    title: str
    requires_auth: bool = True
    ready_selector: str | None = None
    captures: tuple[CaptureStep, ...] = field(default_factory=tuple)


SCREEN_CAPTURE_REGISTRY: tuple[ScreenCaptureSpec, ...] = (
    ScreenCaptureSpec(
        screen_code="SCR_DASHBOARD",
        route="/",
        title="Tổng quan hệ thống (Dashboard)",
        ready_selector="#dashboard-recent-card, #dashboard-retry-btn, #dashboard-content-container .mantine-Paper-root",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Dashboard tổng quan hệ thống",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_AI_PLAYBOOK",
        route="/ai-playbook",
        title="AI Playbook & Kho Tri thức",
        ready_selector="#kb-master-grid .tabulator-row",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Kho Tri thức & Master-Detail",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_prompt_gen",
                title="Trình sinh Prompt Đa-Stack",
                kind="FEATURE",
                click_selector="#kb-detail-tabs button[role='tab']:has-text('Trình sinh Prompt')",
                wait_selector="#kb-prompt-output",
            ),
            CaptureStep(
                id="feature_cross_ai",
                title="Xem trước Chuẩn Đa-AI & Lịch sử",
                kind="FEATURE",
                click_selector="#kb-detail-tabs button[role='tab']:has-text('Xem trước Chuẩn Đa-AI')",
                wait_selector="#kb-ai-preview-code",
            ),
            CaptureStep(
                id="modal_export",
                title="Modal Đóng gói Bộ Tri thức",
                kind="MODAL",
                click_selector="#kb-btn-open-export",
                wait_selector="[role='dialog']:visible, .mantine-Modal-content:visible",
                close_with_escape=True,
            ),
            CaptureStep(
                id="modal_new_item",
                title="Modal Tạo mới Bài học / Quy tắc",
                kind="MODAL",
                click_selector="#kb-btn-new-item",
                wait_selector="[role='dialog']:visible, .mantine-Modal-content:visible",
                close_with_escape=True,
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_APPROVAL_WORKFLOWS",
        route="/approval-workflows",
        title="Quy trình Phê duyệt (Approval Workflows)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách & cấu hình quy trình phê duyệt",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_new_workflow",
                title="Khởi tạo nháp quy trình mới",
                kind="FEATURE",
                click_selector="#aw-btn-new",
            ),
            CaptureStep(
                id="modal_dryrun",
                title="Modal Mô phỏng thử quy trình phê duyệt",
                kind="MODAL",
                click_selector="#aw-btn-open-dryrun",
                wait_selector="[role='dialog']:visible, .mantine-Modal-content:visible",
                close_with_escape=True,
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_OCR_DOCUMENT_STUDIO",
        route="/ocr-documents",
        title="OCR Document Studio",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Quét & Duyệt chứng từ OCR",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_doctypes",
                title="Loại chứng từ & Quy tắc đối tác",
                kind="FEATURE",
                click_selector="button[role='tab']:has-text('Loại chứng từ')",
            ),
            CaptureStep(
                id="feature_providers",
                title="Cấu hình Multi-LLM Provider",
                kind="FEATURE",
                click_selector="button[role='tab']:has-text('Multi-LLM')",
            ),
            CaptureStep(
                id="feature_channels",
                title="Kênh nạp tự động",
                kind="FEATURE",
                click_selector="button[role='tab']:has-text('Kênh nạp tự động')",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_DATA_MODEL_EXPLORER",
        route="/data-model",
        title="Data Model Explorer",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Khám phá mô hình dữ liệu & kiểm tra drift",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_TEMPLATES_CATALOG",
        route="/templates",
        title="Danh mục Template đối soát",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách Template đối soát",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_NEW_RUN",
        route="/runs/new",
        title="Tạo lượt đối soát mới",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Màn hình khởi tạo lượt đối soát",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_RUN_HISTORY",
        route="/history",
        title="Lịch sử lượt đối soát",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Lịch sử chạy đối soát & dữ liệu tạm",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_ISSUE_HANDLING",
        route="/issues",
        title="Xử lý sai lệch (Issues)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách & xử lý sai lệch",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_DATA_SOURCES_MIGRATION",
        route="/data-sources",
        title="Quản lý Data Sources",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Kết nối nguồn dữ liệu Oracle",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_USERS_ROLES_MENUS_SSO",
        route="/users",
        title="Quản lý Người dùng",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách tài khoản & phân quyền",
                kind="SCREEN",
            ),
        ),
    ),
    ScreenCaptureSpec(
        screen_code="SCR_AUTH_SESSION_FLOW",
        route="/login",
        title="Đăng nhập hệ thống",
        requires_auth=False,
        ready_selector="#login-submit-btn",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Màn hình đăng nhập ReconHub",
                kind="SCREEN",
            ),
        ),
    ),
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_viewport(raw: str) -> tuple[int, int]:
    parts = raw.lower().strip().split("x")
    if len(parts) != 2:
        raise ValueError(f"Viewport không hợp lệ '{raw}', cần dạng WIDTHxHEIGHT (ví dụ 1440x900)")
    w, h = int(parts[0]), int(parts[1])
    if w <= 0 or h <= 0:
        raise ValueError(f"Kích thước viewport phải > 0: {raw}")
    return w, h


def _wait_ui_stable(page: Page, *, extra_ms: int = 250, timeout_ms: int = 25000) -> None:
    page.wait_for_timeout(extra_ms)
    spinner_gone = "() => !document.querySelector('.dash-spinner') && !document.querySelector('.mantine-Loader-root')"
    page.wait_for_function(spinner_gone, polling=100, timeout=timeout_ms)
    page.evaluate(
        "() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))"
    )
    page.wait_for_function(spinner_gone, polling=100, timeout=timeout_ms)


def _login_as(page: Page, base_url: str, username: str, password: str) -> None:
    page.goto("about:blank", wait_until="load")
    page.context.clear_cookies()
    page.goto(f"{base_url}/login", wait_until="domcontentloaded")
    page.locator("#login-username").fill(username)
    page.locator("#login-password").fill(password)
    page.locator("#login-submit-btn").click()
    page.wait_for_url(lambda u: "/login" not in u, timeout=15000)
    _wait_ui_stable(page)


@contextmanager
def _ephemeral_dash_server(username: str, password: str) -> Iterator[str]:
    """Khởi động Dash server tạm với SQLite DB + tài khoản admin seed."""
    invalidate_user_session_cache()
    clear_perm_cache()
    dispose_db_engines()

    with tempfile.TemporaryDirectory(prefix="reconhub_kb_snap_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        app_db = tmp_dir / "kb_screenshots.db"
        storage_dir = tmp_dir / "storage"
        storage_dir.mkdir(parents=True, exist_ok=True)
        db_url = f"sqlite:///{app_db.as_posix()}"

        os.environ["RECON_DB_URL"] = db_url
        os.environ["RECON_STORAGE_DIR"] = str(storage_dir)
        os.environ["RECON_SECRET_KEY"] = "kb-screenshots-fernet-secret"
        os.environ["FLASK_SECRET_KEY"] = "kb-screenshots-flask-secret"
        get_settings.cache_clear()

        engine = create_engine(db_url)
        metadata.create_all(engine)
        sync_from_code(engine)

        from tests.conftest import seed_perm_basics

        seed_perm_basics(engine)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        pw_hash = hash_password(password)
        with engine.begin() as conn:
            uid = pk_from_insert(
                conn.execute(
                    recon_user.insert().values(
                        USERNAME=username,
                        FULL_NAME="Quản trị viên KB",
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
            seed_perm_basics(engine, {uid: ["ADMIN"]}, conn=conn)
        engine.dispose()

        port = _find_free_port()
        srv_env = os.environ.copy()
        srv_code = (
            "from werkzeug.serving import make_server; "
            "from app.ui.app import create_app; "
            f"app = create_app(); make_server('127.0.0.1', {port}, app.server, threaded=True).serve_forever()"
        )
        log_path = tmp_dir / "server.log"
        log_file = log_path.open("w", encoding="utf-8", buffering=1)
        proc = subprocess.Popen(
            [sys.executable, "-c", srv_code],
            env=srv_env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 30
        try:
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(f"{base_url}/health", timeout=2) as resp:
                        if resp.status == 200:
                            break
                except Exception:
                    time.sleep(0.3)
            else:
                raise RuntimeError(
                    f"Dash server không khởi động kịp:\n{log_path.read_text(encoding='utf-8', errors='replace')}"
                )
            yield base_url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            log_file.close()
            dispose_db_engines()


def _capture_step(
    page: Page,
    spec: ScreenCaptureSpec,
    step: CaptureStep,
    output_dir: Path,
    viewport_label: str,
) -> dict[str, Any] | None:
    """Thực hiện một bước chụp (SCREEN/FEATURE/MODAL), trả item manifest hoặc None nếu lỗi."""
    try:
        if step.click_selector:
            loc = page.locator(step.click_selector).first
            loc.wait_for(state="visible", timeout=8000)
            loc.scroll_into_view_if_needed()
            loc.click()
        if step.wait_selector:
            page.locator(step.wait_selector).first.wait_for(state="visible", timeout=8000)
        _wait_ui_stable(page, extra_ms=step.wait_ms)

        screen_dir = output_dir / spec.screen_code
        screen_dir.mkdir(parents=True, exist_ok=True)
        out_path = screen_dir / f"{step.id}.png"
        page.screenshot(path=str(out_path), full_page=False)

        rel_path = f"{spec.screen_code}/{step.id}.png"
        logger.info("Đã chụp [%s] %s -> %s", step.kind, spec.screen_code, rel_path)
        return {
            "screen_code": spec.screen_code,
            "id": step.id,
            "title": step.title,
            "kind": step.kind,
            "rel_path": rel_path,
            "viewport": viewport_label,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.warning("Bỏ qua bước chụp %s/%s (%s): %s", spec.screen_code, step.id, step.kind, exc)
        return None
    finally:
        if step.kind == "MODAL":
            try:
                if step.close_selector:
                    close_btn = page.locator(step.close_selector).first
                    if close_btn.is_visible():
                        close_btn.click()
                elif step.close_with_escape:
                    page.keyboard.press("Escape")
                page.wait_for_timeout(180)
            except Exception:
                pass


def capture_screens(
    *,
    specs: list[ScreenCaptureSpec],
    output_dir: Path,
    base_url: str,
    viewport: tuple[int, int],
    username: str,
    password: str,
) -> list[dict[str, Any]]:
    """Chạy Playwright chụp toàn bộ danh sách màn hình và trả items cho manifest."""
    width, height = viewport
    viewport_label = f"{width}x{height}"
    items: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            authed_ctx = browser.new_context(viewport={"width": width, "height": height})
            authed_page = authed_ctx.new_page()
            logged_in = False

            for spec in specs:
                if spec.requires_auth:
                    if not logged_in:
                        _login_as(authed_page, base_url, username, password)
                        logged_in = True
                    target_page = authed_page
                else:
                    anon_ctx = browser.new_context(viewport={"width": width, "height": height})
                    target_page = anon_ctx.new_page()

                try:
                    url = f"{base_url.rstrip('/')}{spec.route}"
                    logger.info("Điều hướng tới %s (%s)", spec.screen_code, url)
                    target_page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    if spec.ready_selector:
                        try:
                            target_page.locator(spec.ready_selector).first.wait_for(state="visible", timeout=25000)
                        except Exception as exc:
                            logger.warning("Selector sẵn sàng %s chưa hiển thị: %s", spec.ready_selector, exc)
                    _wait_ui_stable(target_page, extra_ms=350)

                    for step in spec.captures:
                        item = _capture_step(target_page, spec, step, output_dir, viewport_label)
                        if item is not None:
                            items.append(item)
                except Exception as exc:
                    logger.error("Lỗi chụp màn hình %s (%s): %s", spec.screen_code, spec.route, exc)
                finally:
                    if not spec.requires_auth:
                        target_page.context.close()
        finally:
            browser.close()

    return items


def _resolve_specs(screens_arg: str | None) -> list[ScreenCaptureSpec]:
    if not screens_arg:
        return list(SCREEN_CAPTURE_REGISTRY)
    wanted = [tok.strip().upper() for tok in screens_arg.split(",") if tok.strip()]
    by_code = {spec.screen_code: spec for spec in SCREEN_CAPTURE_REGISTRY}
    unknown = [code for code in wanted if code not in by_code]
    if unknown:
        available = ", ".join(by_code)
        raise SystemExit(f"Mã màn hình không tồn tại: {', '.join(unknown)}. Hợp lệ: {available}")
    return [by_code[code] for code in wanted]


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Chụp ảnh màn hình ReconHub cho AI Playbook.")
    parser.add_argument(
        "--screens",
        default=None,
        help="Danh sách screen_code cách nhau dấu phẩy (vd: SCR_AI_PLAYBOOK,SCR_DASHBOARD).",
    )
    parser.add_argument(
        "--output-dir",
        default="docs/ai-playbook/screenshots",
        help="Thư mục lưu ảnh PNG và manifest.json.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="URL server đang chạy (bỏ qua nếu muốn tự khởi động server tạm).",
    )
    parser.add_argument(
        "--viewport",
        default="1440x900",
        help="Kích thước viewport dạng WIDTHxHEIGHT (mặc định 1440x900).",
    )
    parser.add_argument("--username", default="kb_admin", help="Tài khoản admin để đăng nhập.")
    parser.add_argument("--password", default="Test@123456", help="Mật khẩu đăng nhập.")
    args = parser.parse_args(argv)

    viewport = _parse_viewport(args.viewport)
    specs = _resolve_specs(args.screens)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.base_url:
        items = capture_screens(
            specs=specs,
            output_dir=output_dir,
            base_url=args.base_url,
            viewport=viewport,
            username=args.username,
            password=args.password,
        )
    else:
        with _ephemeral_dash_server(args.username, args.password) as base_url:
            items = capture_screens(
                specs=specs,
                output_dir=output_dir,
                base_url=base_url,
                viewport=viewport,
                username=args.username,
                password=args.password,
            )

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "viewport": f"{viewport[0]}x{viewport[1]}",
        "items": items,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logger.info("Hoàn tất: %d ảnh, manifest tại %s", len(items), manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
