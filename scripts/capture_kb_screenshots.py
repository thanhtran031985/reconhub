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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from playwright.sync_api import Page, sync_playwright
from sqlalchemy import Engine, create_engine

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.session import invalidate_user_session_cache
from app.db.engine import dispose_db_engines
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_ai_analyst_msg,
    recon_ai_analyst_session,
    recon_batch_def,
    recon_batch_def_item,
    recon_batch_run,
    recon_batch_run_item,
    recon_data_source,
    recon_dataset,
    recon_dataset_col,
    recon_ingest_batch,
    recon_issue,
    recon_issue_reason,
    recon_report,
    recon_report_template,
    recon_result_row,
    recon_rpt_model,
    recon_rpt_model_field,
    recon_rpt_model_measure,
    recon_rpt_model_table,
    recon_rpt_model_ver,
    recon_rpt_tpl_ver,
    recon_run,
    recon_run_summary,
    recon_support_comment,
    recon_support_ticket,
    recon_sys_event_log,
    recon_template,
    recon_template_version,
    recon_user,
)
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
    navigate_path: str | None = None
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
    # 1. SCR_DASHBOARD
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
    # 2. SCR_TEMPLATES_CATALOG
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
            CaptureStep(
                id="modal_import",
                title="Modal Nhập cấu hình Template từ JSON",
                kind="MODAL",
                click_selector="#tmpl-import-btn",
                wait_selector="[role='dialog']:visible, .mantine-Modal-content:visible",
                close_with_escape=True,
            ),
            CaptureStep(
                id="feature_diagram",
                title="Sơ đồ diễn giải luồng dữ liệu Template",
                kind="FEATURE",
                navigate_path="/templates/1/diagram",
            ),
        ),
    ),
    # 3. SCR_TEMPLATE_WIZARD
    ScreenCaptureSpec(
        screen_code="SCR_TEMPLATE_WIZARD",
        route="/templates/new",
        title="Trình Wizard cấu hình Template đối soát",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Đăng ký mới Template đối soát (Wizard)",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_edit_template",
                title="Chỉnh sửa phiên bản Template hiện có",
                kind="FEATURE",
                navigate_path="/templates/1/edit",
            ),
        ),
    ),
    # 4. SCR_NEW_RUN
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
    # 5. SCR_RUN_RESULT
    ScreenCaptureSpec(
        screen_code="SCR_RUN_RESULT",
        route="/runs/1",
        title="Kết quả lượt đối soát & chi tiết chênh lệch",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Tổng quan KPI & bảng chi tiết kết quả đối soát",
                kind="SCREEN",
            ),
        ),
    ),
    # 6. SCR_RUN_HISTORY
    ScreenCaptureSpec(
        screen_code="SCR_RUN_HISTORY",
        route="/history",
        title="Lịch sử lượt đối soát",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Lịch sử chạy đối soát & quản lý dữ liệu tạm",
                kind="SCREEN",
            ),
        ),
    ),
    # 7. SCR_BATCH_DEFINITIONS
    ScreenCaptureSpec(
        screen_code="SCR_BATCH_DEFINITIONS",
        route="/batches",
        title="Quản lý Bộ đối soát (Batch Definitions)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách Bộ đối soát nhiều Template",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_batch_detail",
                title="Biên tập danh sách Template trong Bộ đối soát",
                kind="FEATURE",
                navigate_path="/batches/1",
            ),
        ),
    ),
    # 8. SCR_BATCH_RUN_STUDIO
    ScreenCaptureSpec(
        screen_code="SCR_BATCH_RUN_STUDIO",
        route="/batch-runs",
        title="Chạy Bộ đối soát hàng loạt",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Khởi tạo & theo dõi phiên chạy Bộ đối soát",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_batch_result",
                title="Tổng hợp kết quả phiên chạy Bộ đối soát",
                kind="FEATURE",
                navigate_path="/batch-runs/1/result",
            ),
        ),
    ),
    # 9. SCR_ISSUE_HANDLING
    ScreenCaptureSpec(
        screen_code="SCR_ISSUE_HANDLING",
        route="/issues",
        title="Xử lý sai lệch (Issues)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách & giải trình sai lệch đối soát",
                kind="SCREEN",
            ),
        ),
    ),
    # 10. SCR_DATA_SOURCES_MIGRATION
    ScreenCaptureSpec(
        screen_code="SCR_DATA_SOURCES_MIGRATION",
        route="/data-sources",
        title="Quản lý Data Sources & Chuyển Metadata",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Kết nối nguồn dữ liệu & quản trị Metadata",
                kind="SCREEN",
            ),
        ),
    ),
    # 11. SCR_DATASET_CORE
    ScreenCaptureSpec(
        screen_code="SCR_DATASET_CORE",
        route="/datasets",
        title="Kho dữ liệu nội bộ (Dataset Core)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Quản lý cấu trúc bảng Dataset & lịch sử nạp",
                kind="SCREEN",
            ),
        ),
    ),
    # 12. SCR_INTEGRATIONS_WEBHOOKS
    ScreenCaptureSpec(
        screen_code="SCR_INTEGRATIONS_WEBHOOKS",
        route="/integrations",
        title="Luồng tích hợp REST API & Webhooks",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Quản lý REST API Connector, Luồng tích hợp & Webhook",
                kind="SCREEN",
            ),
        ),
    ),
    # 13. SCR_APPROVAL_WORKFLOWS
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
    # 14. SCR_OCR_DOCUMENT_STUDIO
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
    # 15. SCR_MAIL_TEMPLATE_STUDIO
    ScreenCaptureSpec(
        screen_code="SCR_MAIL_TEMPLATE_STUDIO",
        route="/mail-template-studio",
        title="Mail Template Studio",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Thiết kế mẫu email đa phiên bản & biến động",
                kind="SCREEN",
            ),
        ),
    ),
    # 16. SCR_INTERNAL_CHAT
    ScreenCaptureSpec(
        screen_code="SCR_INTERNAL_CHAT",
        route="/chat",
        title="Chat nội bộ theo ngữ cảnh nghiệp vụ",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Không gian trao đổi nội bộ & đính kèm chứng từ",
                kind="SCREEN",
            ),
        ),
    ),
    # 17. SCR_SEMANTIC_MODEL_STUDIO
    ScreenCaptureSpec(
        screen_code="SCR_SEMANTIC_MODEL_STUDIO",
        route="/report-models",
        title="Semantic Model Studio",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh mục Semantic Model báo cáo",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_model_designer",
                title="Canvas thiết kế bảng, quan hệ, Measure & RLS",
                kind="FEATURE",
                navigate_path="/report-models/1",
            ),
        ),
    ),
    # 18. SCR_REPORT_STUDIO
    ScreenCaptureSpec(
        screen_code="SCR_REPORT_STUDIO",
        route="/report-studio",
        title="Report Studio",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Trung tâm quản lý báo cáo Semantic Model",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_report_designer",
                title="Không gian thiết kế biểu đồ, bảng & tham số báo cáo",
                kind="FEATURE",
                navigate_path="/report-studio/1",
            ),
        ),
    ),
    # 19. SCR_REPORT_CENTER_VIEWER
    ScreenCaptureSpec(
        screen_code="SCR_REPORT_CENTER_VIEWER",
        route="/reports",
        title="Trung tâm Báo cáo & Lịch sử xuất",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh mục báo cáo nghiệp vụ cho người dùng",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_report_viewer",
                title="Trình xem báo cáo & bộ lọc tham số động",
                kind="FEATURE",
                navigate_path="/reports/1",
            ),
            CaptureStep(
                id="feature_report_runs",
                title="Lịch sử chạy báo cáo & tải file xuất",
                kind="FEATURE",
                navigate_path="/report-runs",
            ),
        ),
    ),
    # 20. SCR_REPORT_ADMIN_LOV
    ScreenCaptureSpec(
        screen_code="SCR_REPORT_ADMIN_LOV",
        route="/report-admin",
        title="Quản trị Báo cáo & Thư viện LOV",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Quản trị mẫu báo cáo SQL & phân quyền hiển thị",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_shared_lovs",
                title="Thư viện danh mục tham số dùng chung (Shared LOV)",
                kind="FEATURE",
                navigate_path="/report-lovs",
            ),
        ),
    ),
    # 21. SCR_LOOKUPS_CATALOG
    ScreenCaptureSpec(
        screen_code="SCR_LOOKUPS_CATALOG",
        route="/lookups",
        title="Danh mục hệ thống (Shared Lookups)",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Quản trị danh mục dùng chung hai cấp Type & Code",
                kind="SCREEN",
            ),
        ),
    ),
    # 22. SCR_DYNAMIC_FORM_DESIGNER
    ScreenCaptureSpec(
        screen_code="SCR_DYNAMIC_FORM_DESIGNER",
        route="/form-designer",
        title="Dynamic Form Designer",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Thiết kế trường mở rộng CORE + EXT & bố cục biểu mẫu",
                kind="SCREEN",
            ),
        ),
    ),
    # 23. SCR_DATA_MODEL_EXPLORER
    ScreenCaptureSpec(
        screen_code="SCR_DATA_MODEL_EXPLORER",
        route="/data-model",
        title="Data Model Explorer",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Khám phá mô hình dữ liệu & sơ đồ quan hệ ER",
                kind="SCREEN",
            ),
            CaptureStep(
                id="modal_schema_history",
                title="Drawer Lịch sử thay đổi phiên bản Schema",
                kind="MODAL",
                click_selector="#data-model-history-btn",
                wait_selector=".mantine-Drawer-content:visible, [role='dialog']:visible",
                close_with_escape=True,
            ),
        ),
    ),
    # 24. SCR_USERS_ROLES_MENUS_SSO
    ScreenCaptureSpec(
        screen_code="SCR_USERS_ROLES_MENUS_SSO",
        route="/users",
        title="Quản trị Người dùng, Vai trò, Menu & SSO",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Danh sách tài khoản người dùng & trạng thái",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_roles",
                title="Ma trận vai trò & phân quyền RBAC",
                kind="FEATURE",
                navigate_path="/roles",
            ),
            CaptureStep(
                id="feature_menus",
                title="Quản trị cấu trúc nhóm & menu điều hướng",
                kind="FEATURE",
                navigate_path="/menus",
            ),
            CaptureStep(
                id="feature_sso_flow",
                title="Kiến trúc xác thực tập trung Multi-SSO (OIDC)",
                kind="FEATURE",
                navigate_path="/sso-flow",
            ),
            CaptureStep(
                id="feature_account",
                title="Hồ sơ tài khoản cá nhân & bảo mật phiên",
                kind="FEATURE",
                navigate_path="/account",
            ),
        ),
    ),
    # 25. SCR_SYSTEM_SETTINGS_NOTIF_QUEUE
    ScreenCaptureSpec(
        screen_code="SCR_SYSTEM_SETTINGS_NOTIF_QUEUE",
        route="/settings",
        title="Cài đặt Hệ thống, Thông báo & Sức khỏe Worker",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Cấu hình tham số vận hành hệ thống & SMTP/Telegram",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_notifications",
                title="Trung tâm thông báo trong ứng dụng",
                kind="FEATURE",
                navigate_path="/notifications",
            ),
            CaptureStep(
                id="feature_queue_health",
                title="Giám sát hàng đợi bất đồng bộ & sức khỏe Worker",
                kind="FEATURE",
                navigate_path="/queue-health",
            ),
        ),
    ),
    # 26. SCR_AUTH_SESSION_FLOW
    ScreenCaptureSpec(
        screen_code="SCR_AUTH_SESSION_FLOW",
        route="/login",
        title="Đăng nhập & Khôi phục mật khẩu",
        requires_auth=False,
        ready_selector="#login-submit-btn",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Màn hình đăng nhập ReconHub",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_forgot_password",
                title="Màn hình yêu cầu đặt lại mật khẩu an toàn",
                kind="FEATURE",
                navigate_path="/forgot-password",
            ),
        ),
    ),
    # 27. SCR_AI_PLAYBOOK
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
    # 28. SCR_AI_ANALYST
    ScreenCaptureSpec(
        screen_code="SCR_AI_ANALYST",
        route="/ai-analyst",
        title="Trợ lý AI Phân tích Dữ liệu (AI Report Analyst)",
        ready_selector="#ai-analyst-page-root",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Không gian hỏi đáp dữ liệu tự nhiên trên Semantic Model",
                kind="SCREEN",
            ),
            CaptureStep(
                id="modal_llm_fields",
                title="Modal cấu hình cây trường dữ liệu cho phép gửi LLM",
                kind="MODAL",
                click_selector="#ai-analyst-btn-open-fields",
                wait_selector="[role='dialog']:visible, .mantine-Modal-content:visible",
                close_with_escape=True,
            ),
            CaptureStep(
                id="feature_sql_slider",
                title="Thanh Kiểm chứng & SQL biên dịch an toàn",
                kind="MODAL",
                click_selector="#ai-analyst-btn-toggle-sql-slider",
                wait_selector="#ai-analyst-panel-sql:visible",
                close_selector="#ai-analyst-btn-close-sql-slider",
            ),
        ),
    ),
    # 29. SCR_OPS_INCIDENTS_WORKFLOW
    ScreenCaptureSpec(
        screen_code="SCR_OPS_INCIDENTS_WORKFLOW",
        route="/ops-incidents",
        title="Nhật ký Vận hành, Giám sát Lỗi & Quy trình Xử lý Phiếu",
        captures=(
            CaptureStep(
                id="screen_main",
                title="Phiếu báo lỗi, điều phối chia team & trao đổi xử lý",
                kind="SCREEN",
            ),
            CaptureStep(
                id="feature_sys_events",
                title="Nhật ký chạy AI Analyst & giám sát lỗi hệ thống",
                kind="FEATURE",
                click_selector="#ops-tabs button[role='tab']:has-text('Nhật ký chạy')",
            ),
            CaptureStep(
                id="feature_bug_analytics",
                title="Báo cáo tiến độ xử lý Bug & SLA theo nhóm",
                kind="FEATURE",
                click_selector="#ops-tabs button[role='tab']:has-text('Báo cáo tiến độ')",
            ),
            CaptureStep(
                id="feature_my_incidents",
                title="Màn hình theo dõi lỗi đã gửi dành cho người dùng",
                kind="FEATURE",
                navigate_path="/my-incidents",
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
    spinner_gone = (
        "() => !Array.from(document.querySelectorAll('.dash-spinner, .mantine-Loader-root')).some("
        "(el) => el.offsetParent !== null "
        "&& window.getComputedStyle(el).display !== 'none' "
        "&& window.getComputedStyle(el).visibility !== 'hidden' "
        "&& Number(window.getComputedStyle(el).opacity || '1') > 0)"
    )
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


def _load_sample_template_config() -> dict[str, Any]:
    """Đọc cấu hình template mẫu từ samples/ hoặc trả cấu hình hợp lệ tối thiểu."""
    sample_path = Path(__file__).resolve().parents[1] / "samples" / "templates" / "DTP_HOA_DON_TAC_NGHIEP.json"
    if sample_path.is_file():
        try:
            loaded = json.loads(sample_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {
        "schema_version": 1,
        "file": {
            "sheet": "BÁO CÁO DTP",
            "sheet_pattern": None,
            "header_row": 1,
            "data_start_row": 2,
            "skip_footer_rows": 0,
            "detect_by_headers": ["Số hóa đơn", "Ngày lập hóa đơn", "Thành tiền"],
            "row_filters": {"drop_if": [], "keep_if": []},
            "thousand_sep": ",",
            "decimal_sep": ".",
        },
        "fields": [
            {"name": "INVOICE_NO", "label": "Số hóa đơn", "excel": "Số hóa đơn", "db": "INVOICE_NO", "type": "text", "required": True},
            {"name": "INV_DATETIME", "label": "Ngày lập hóa đơn", "excel": "Ngày lập hóa đơn", "db": "INVOICE_DATE", "type": "datetime", "format": "dd/MM/yyyy HH:mm:ss", "required": True},
            {"name": "AMOUNT", "label": "Thành tiền", "excel": "Thành tiền", "db": "AMOUNT", "type": "number"},
        ],
        "derived": [],
        "db_source": {
            "kind": "table",
            "table": "RECON_RUN",
            "filters": [],
            "static_where": [],
            "sql": None,
            "params": [
                {"name": "p_from", "type": "datetime", "source": "user", "label": "Từ ngày giờ", "required": True},
                {"name": "p_to", "type": "datetime", "source": "user", "label": "Đến ngày giờ", "required": True},
            ],
            "pushdown_aggregate": True,
        },
        "time_filter": {"excel_field": "INV_DATETIME", "db_column": "INVOICE_DATE", "granularity": "datetime", "max_range_days": 93},
        "profiles": [
            {
                "code": "BY_INVOICE",
                "name": "Theo số hóa đơn",
                "is_default": True,
                "aggregate": True,
                "group_by": ["INVOICE_NO"],
                "filters": [],
                "main_measure": "TOTAL_AMOUNT",
                "measures": [
                    {"name": "TOTAL_AMOUNT", "label": "Tổng tiền", "agg": "sum", "field": "AMOUNT", "compare": "abs_tol", "tolerance": 1, "round": 0},
                ],
            }
        ],
    }


def _seed_demo_data_for_screenshots(
    engine: Engine,
    *,
    app_db: Path,
    uid: int,
    username: str,
    now: datetime,
) -> None:
    """Chèn dữ liệu mẫu tối thiểu an toàn vào SQLite tạm để các route có dữ liệu hiển thị."""
    p_from = now - timedelta(days=1)
    p_to = now

    # 1. Data Source + Template + Run (ID=1) + Summary + Issue
    try:
        tpl_cfg = _load_sample_template_config()
        with engine.begin() as conn:
            conn.execute(
                recon_data_source.insert().values(
                    ID=1,
                    NAME="LOCAL_SQLITE_DEMO",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=app_db.as_posix(),
                    CALL_TIMEOUT_S=600,
                    MAX_ROWS=1000000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    LAST_TEST_AT=now,
                    LAST_TEST_OK="Y",
                    LAST_TEST_MSG="Kết nối SQLite mẫu thành công",
                    LAST_TEST_MS=4,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            conn.execute(
                recon_template.insert().values(
                    ID=1,
                    CODE="DTP_HOA_DON_TAC_NGHIEP",
                    NAME="Đối soát Hóa đơn Tác nghiệp DTP",
                    DESCRIPTION="Template đối soát doanh thu hóa đơn theo điểm thu và kỳ hạch toán",
                    OWNER=username,
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_template_version.insert().values(
                    TEMPLATE_ID=1,
                    VERSION=1,
                    STATUS="ACTIVE",
                    CONFIG_JSON=tpl_cfg,
                    DATA_SOURCE_ID=1,
                    DRY_RUN_OK="Y",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    ACTIVATED_AT=now,
                )
            )
            conn.execute(
                recon_run.insert().values(
                    ID=1,
                    TEMPLATE_ID=1,
                    TEMPLATE_VERSION=1,
                    PROFILE_CODE="BY_INVOICE",
                    SHEET_NAME="BÁO CÁO DTP",
                    DATA_SOURCE_ID=1,
                    P_FROM=p_from,
                    P_TO=p_to,
                    PARAMS_JSON={"p_org": "BDP"},
                    APPLY_RANGE_EXCEL="Y",
                    STATUS="DONE",
                    STAGE="DONE",
                    PROGRESS_PCT=100,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    STARTED_AT=now,
                    FINISHED_AT=now,
                )
            )
            conn.execute(
                recon_run_summary.insert().values(
                    RUN_ID=1,
                    EXCEL_ROWS_READ=125,
                    EXCEL_ROWS_OUT_OF_RANGE=2,
                    EXCEL_ROWS_INVALID=0,
                    EXCEL_GROUPS=123,
                    DB_ROWS=123,
                    DB_GROUPS=123,
                    CNT_MATCHED=120,
                    CNT_MISMATCH=2,
                    CNT_MISSING_IN_DB=1,
                    CNT_MISSING_IN_EXCEL=0,
                    CNT_INCONSISTENT=0,
                    CNT_DUPLICATE=0,
                    SOURCE_SQL='SELECT "INVOICE_NO", SUM("AMOUNT") AS "TOTAL_AMOUNT" FROM "SRC_FACT_INVOICE_DTP" GROUP BY "INVOICE_NO"',
                    DURATION_MS=680,
                )
            )
            conn.execute(
                recon_result_row.insert(),
                [
                    {
                        "RUN_ID": 1,
                        "ROW_NO": 1,
                        "KEY_TEXT": "INV-2026-0001",
                        "KEY_HASH": "a" * 64,
                        "STATUS": "MISMATCH",
                        "KEY_JSON": {"INVOICE_NO": "INV-2026-0001"},
                        "EXCEL_JSON": {"TOTAL_AMOUNT": "1550000"},
                        "DB_JSON": {"TOTAL_AMOUNT": "1500000"},
                        "DIFF_JSON": {"TOTAL_AMOUNT": "50000"},
                        "EXCEL_ROW_NOS": "12",
                        "ABS_DIFF_SORT": 50000.0,
                    },
                    {
                        "RUN_ID": 1,
                        "ROW_NO": 2,
                        "KEY_TEXT": "INV-2026-0002",
                        "KEY_HASH": "b" * 64,
                        "STATUS": "MATCHED",
                        "KEY_JSON": {"INVOICE_NO": "INV-2026-0002"},
                        "EXCEL_JSON": {"TOTAL_AMOUNT": "2400000"},
                        "DB_JSON": {"TOTAL_AMOUNT": "2400000"},
                        "DIFF_JSON": {"TOTAL_AMOUNT": "0"},
                        "EXCEL_ROW_NOS": "13",
                        "ABS_DIFF_SORT": 0.0,
                    },
                ],
            )
            conn.execute(
                recon_issue_reason.insert().values(
                    CODE="TIMING_DIFF",
                    LABEL="Chênh lệch thời điểm ghi nhận",
                    IS_ACTIVE="Y",
                )
            )
            conn.execute(
                recon_issue.insert().values(
                    ID=1,
                    TEMPLATE_ID=1,
                    PROFILE_CODE="BY_INVOICE",
                    KEY_TEXT="INV-2026-0001",
                    KEY_HASH="a" * 64,
                    FIRST_RUN_ID=1,
                    LAST_RUN_ID=1,
                    STATUS="OPEN",
                    REASON_CODE="TIMING_DIFF",
                    ASSIGNEE_ID=uid,
                    NOTE="Đang đối chiếu chứng từ điều chỉnh thuế GTGT tại chi nhánh BDP.",
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                    APPROVAL_STATE="NONE",
                )
            )
    except Exception as exc:
        logger.warning("Bỏ qua seed nhóm Template/Run/Issue: %s", exc)

    # 2. Batch Definition (ID=1) + Batch Run (ID=1)
    try:
        with engine.begin() as conn:
            conn.execute(
                recon_batch_def.insert().values(
                    ID=1,
                    CODE="BATCH_DOANH_THU_NGAY",
                    NAME="Bộ đối soát doanh thu hóa đơn cuối ngày",
                    DESCRIPTION="Tổng hợp đối soát đồng loạt các mẫu hóa đơn tác nghiệp cuối ngày",
                    STATUS="ACTIVE",
                    MAX_PARALLEL_PER_DS=2,
                    OWNER_ID=uid,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_batch_def_item.insert().values(
                    ID=1,
                    BATCH_DEF_ID=1,
                    TEMPLATE_ID=1,
                    SEQ_NO=1,
                    PRIORITY=100,
                    PROFILE_CODE="BY_INVOICE",
                    DATA_SOURCE_ID=1,
                    FILE_PATTERN="*dtp*.xlsx",
                    MULTI_FILE="N",
                    IS_REQUIRED="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_batch_run.insert().values(
                    ID=1,
                    BATCH_DEF_ID=1,
                    NAME="Phiên đối soát bộ cuối ngày kỳ 12/2026",
                    PERIOD="2026-12",
                    PERIOD_FROM=p_from,
                    PERIOD_TO=p_to,
                    STATUS="DONE",
                    INCLUDE_WARN="Y",
                    CNT_ITEMS=1,
                    CNT_DONE=1,
                    CNT_FAILED=0,
                    CNT_SKIPPED=0,
                    CNT_NOT_RUN=0,
                    STARTED_AT=now,
                    FINISHED_AT=now,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_batch_run_item.insert().values(
                    ID=1,
                    BATCH_RUN_ID=1,
                    BATCH_DEF_ITEM_ID=1,
                    TEMPLATE_ID=1,
                    TEMPLATE_VERSION=1,
                    PROFILE_CODE="BY_INVOICE",
                    DATA_SOURCE_ID=1,
                    SEQ_NO=1,
                    PRIORITY=100,
                    MULTI_FILE="N",
                    IS_REQUIRED="Y",
                    STATUS="DONE",
                    CURRENT_RUN_ID=1,
                    ATTEMPT_NO=1,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
    except Exception as exc:
        logger.warning("Bỏ qua seed nhóm Batch Definition/Run: %s", exc)

    # 3. Dataset Core mẫu
    try:
        with engine.begin() as conn:
            conn.execute(
                recon_dataset.insert().values(
                    ID=1,
                    CODE="DS_HOA_DON_DTP",
                    NAME="Kho dữ liệu Hóa đơn Tác nghiệp",
                    DESCRIPTION="Lưu trữ chứng từ hóa đơn chuẩn hóa từ file Excel và kênh OCR",
                    TABLE_NAME="DS_DATA_HOA_DON_DTP",
                    BUSINESS_KEYS_JSON=["INVOICE_NO"],
                    PARTITION_COL="INVOICE_DATE",
                    ORG_COL="ORG_CODE",
                    DEFAULT_WRITE_MODE="UPSERT",
                    ROW_COUNT_CACHED=240,
                    LAST_INGESTED_AT=now,
                    IS_ACTIVE="Y",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_dataset_col.insert(),
                [
                    {
                        "DATASET_ID": 1,
                        "COL_NAME": "INVOICE_NO",
                        "LABEL": "Số hóa đơn",
                        "DATA_TYPE": "STRING",
                        "MAX_LENGTH": 60,
                        "PRECISION": None,
                        "SCALE": None,
                        "IS_REQUIRED": "Y",
                        "IS_BUSINESS_KEY": "Y",
                        "DISPLAY_ORDER": 10,
                    },
                    {
                        "DATASET_ID": 1,
                        "COL_NAME": "INVOICE_DATE",
                        "LABEL": "Ngày hóa đơn",
                        "DATA_TYPE": "DATE",
                        "MAX_LENGTH": None,
                        "PRECISION": None,
                        "SCALE": None,
                        "IS_REQUIRED": "Y",
                        "IS_BUSINESS_KEY": "N",
                        "DISPLAY_ORDER": 20,
                    },
                    {
                        "DATASET_ID": 1,
                        "COL_NAME": "AMOUNT",
                        "LABEL": "Thành tiền",
                        "DATA_TYPE": "NUMBER",
                        "MAX_LENGTH": None,
                        "PRECISION": 18,
                        "SCALE": 2,
                        "IS_REQUIRED": "Y",
                        "IS_BUSINESS_KEY": "N",
                        "DISPLAY_ORDER": 30,
                    },
                ],
            )
            conn.execute(
                recon_ingest_batch.insert().values(
                    ID=1,
                    DATASET_ID=1,
                    SOURCE_TYPE="FILE_UPLOAD",
                    SOURCE_REF="dtp_sample_200.xlsx",
                    WRITE_MODE="UPSERT",
                    STATUS="DONE",
                    TOTAL_ROWS=240,
                    INSERTED_ROWS=240,
                    UPDATED_ROWS=0,
                    DELETED_ROWS=0,
                    REJECTED_ROWS=0,
                    STARTED_AT=now,
                    FINISHED_AT=now,
                    CREATED_BY=username,
                    CREATED_AT=now,
                )
            )
    except Exception as exc:
        logger.warning("Bỏ qua seed nhóm Dataset: %s", exc)

    # 4. Semantic Model (ID=1, ACTIVE) + Report (ID=1) + Template + Version
    try:
        with engine.begin() as conn:
            conn.execute(
                recon_rpt_model.insert().values(
                    ID=1,
                    CODE="MDL_DOI_SOAT_VAN_HANH",
                    NAME="Mô hình Phân tích Vận hành Đối soát",
                    DESCRIPTION="Semantic Model phân tích lượt chạy, trạng thái khớp và hiệu năng đối soát",
                    DATA_SOURCE_ID=1,
                    ACTIVE_VERSION_ID=None,
                    IS_ARCHIVED="N",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_rpt_model_ver.insert().values(
                    ID=1,
                    MODEL_ID=1,
                    VERSION_NO=1,
                    STATUS="ACTIVE",
                    CHANGE_NOTE="Phát hành phiên bản mẫu v1",
                    PUBLISHED_BY=username,
                    PUBLISHED_AT=now,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_rpt_model.update().where(recon_rpt_model.c.ID == 1).values(ACTIVE_VERSION_ID=1)
            )
            conn.execute(
                recon_rpt_model_table.insert().values(
                    ID=1,
                    MODEL_VERSION_ID=1,
                    SOURCE_OBJECT="RECON_RUN",
                    OBJECT_TYPE="TABLE",
                    ALIAS="runs",
                    DISPLAY_NAME="Lượt chạy đối soát",
                    TABLE_ROLE="FACT",
                    DEFAULT_DATE_FIELD="CREATED_AT",
                    IS_HIDDEN="N",
                    POS_X=120,
                    POS_Y=90,
                    ROW_ESTIMATE=125,
                    DESCRIPTION="Bảng sự kiện ghi nhận các phiên chạy đối soát",
                )
            )
            conn.execute(
                recon_rpt_model_field.insert(),
                [
                    {
                        "ID": 1,
                        "TABLE_ID": 1,
                        "SOURCE_COLUMN": "ID",
                        "FIELD_CODE": "RUN_ID",
                        "DISPLAY_NAME": "Mã lượt chạy",
                        "DATA_TYPE": "INTEGER",
                        "FIELD_ROLE": "KEY",
                        "DEFAULT_AGG": "COUNT",
                        "IS_VISIBLE": "Y",
                        "IS_FILTERABLE": "Y",
                        "IS_PK": "Y",
                        "IS_FK": "N",
                        "ENABLE_DATE_HIERARCHY": "N",
                        "SENSITIVITY": "NORMAL",
                        "DISPLAY_ORDER": 10,
                    },
                    {
                        "ID": 2,
                        "TABLE_ID": 1,
                        "SOURCE_COLUMN": "PROFILE_CODE",
                        "FIELD_CODE": "PROFILE_CODE",
                        "DISPLAY_NAME": "Mã Profile đối soát",
                        "DATA_TYPE": "STRING",
                        "FIELD_ROLE": "DIMENSION",
                        "DEFAULT_AGG": "NONE",
                        "IS_VISIBLE": "Y",
                        "IS_FILTERABLE": "Y",
                        "IS_PK": "N",
                        "IS_FK": "N",
                        "ENABLE_DATE_HIERARCHY": "N",
                        "SENSITIVITY": "NORMAL",
                        "DISPLAY_ORDER": 20,
                    },
                    {
                        "ID": 3,
                        "TABLE_ID": 1,
                        "SOURCE_COLUMN": "STATUS",
                        "FIELD_CODE": "RUN_STATUS",
                        "DISPLAY_NAME": "Trạng thái lượt chạy",
                        "DATA_TYPE": "STRING",
                        "FIELD_ROLE": "DIMENSION",
                        "DEFAULT_AGG": "NONE",
                        "IS_VISIBLE": "Y",
                        "IS_FILTERABLE": "Y",
                        "IS_PK": "N",
                        "IS_FK": "N",
                        "ENABLE_DATE_HIERARCHY": "N",
                        "SENSITIVITY": "NORMAL",
                        "DISPLAY_ORDER": 30,
                    },
                ],
            )
            conn.execute(
                recon_rpt_model_measure.insert().values(
                    ID=1,
                    MODEL_VERSION_ID=1,
                    TABLE_ID=1,
                    CODE="TOTAL_RUNS",
                    NAME="Tổng số lượt chạy",
                    MEASURE_TYPE="SIMPLE",
                    BASE_FIELD_ID=1,
                    AGGREGATION="COUNT",
                    DESCRIPTION="Tổng số phiên đối soát đã ghi nhận",
                )
            )
            conn.execute(
                recon_report.insert().values(
                    ID=1,
                    CODE="RPT_TONG_HOP_DOI_SOAT",
                    NAME="Báo cáo Tổng hợp Vận hành Đối soát",
                    CATEGORY_CODE="RECON",
                    OWNER=username,
                    DESCRIPTION="Thống kê lượt chạy đối soát theo Profile và trạng thái xử lý",
                    DEFAULT_FAVORITE="Y",
                    IS_VISIBLE="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_report_template.insert().values(
                    ID=1,
                    REPORT_ID=1,
                    CODE="DEFAULT",
                    NAME="Mẫu tổng hợp tiêu chuẩn",
                    DISPLAY_ORDER=10,
                    ACTIVE_VERSION_ID=None,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_rpt_tpl_ver.insert().values(
                    ID=1,
                    TEMPLATE_ID=1,
                    VERSION_NO=1,
                    STATUS="DRAFT",
                    DATA_SOURCE_ID=1,
                    MODEL_VERSION_ID=1,
                    SOURCE_TYPE="SEMANTIC_MODEL",
                    TIMEOUT_SEC=300,
                    PREVIEW_MAX_ROWS=100,
                    EXPORT_MAX_ROWS=100000,
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_BY=username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_report_template.update()
                .where(recon_report_template.c.ID == 1)
                .values(ACTIVE_VERSION_ID=1)
            )
    except Exception as exc:
        logger.warning("Bỏ qua seed nhóm Semantic Model/Report: %s", exc)

    # 5. AI Analyst Session/Messages + Sys Event Log + Support Ticket
    try:
        sample_intent = {
            "dimensions": ["PROFILE_CODE", "RUN_STATUS"],
            "measures": ["TOTAL_RUNS"],
            "filters": [],
            "limit": 100,
        }
        sample_trace = {
            "steps": [
                {
                    "step": 1,
                    "title": "Ánh xạ trường Semantic Model",
                    "status": "OK",
                    "duration_ms": 180,
                    "detail": "Chọn 2 chiều (PROFILE_CODE, RUN_STATUS) và 1 chỉ số (TOTAL_RUNS)",
                },
                {
                    "step": 2,
                    "title": "Biên dịch & thực thi SQL chỉ đọc",
                    "status": "OK",
                    "duration_ms": 28,
                    "detail": "Thực thi thành công với bind parameter an toàn, trả về 2 dòng",
                },
            ],
            "sql_explanation": "Nhóm lượt chạy đối soát theo Profile và Trạng thái, đếm tổng số phiên.",
            "llm_metrics": {"prompt_tokens": 412, "eval_tokens": 96, "thinking_level": "auto"},
            "preview_data": {
                "columns": [
                    {"key": "PROFILE_CODE", "label": "Mã Profile đối soát", "data_type": "STRING"},
                    {"key": "RUN_STATUS", "label": "Trạng thái lượt chạy", "data_type": "STRING"},
                    {"key": "TOTAL_RUNS", "label": "Tổng số lượt chạy", "data_type": "INTEGER"},
                ],
                "rows": [
                    {"PROFILE_CODE": "BY_INVOICE", "RUN_STATUS": "DONE", "TOTAL_RUNS": 18},
                    {"PROFILE_CODE": "BY_DAY_POINT", "RUN_STATUS": "DONE", "TOTAL_RUNS": 6},
                ],
            },
        }
        compiled_sql = (
            'SELECT "runs"."PROFILE_CODE" AS "PROFILE_CODE", '
            '"runs"."STATUS" AS "RUN_STATUS", '
            'COUNT("runs"."ID") AS "TOTAL_RUNS" '
            'FROM "RECON_RUN" "runs" '
            'GROUP BY "runs"."PROFILE_CODE", "runs"."STATUS" '
            "LIMIT 100"
        )
        with engine.begin() as conn:
            conn.execute(
                recon_ai_analyst_session.insert().values(
                    ID=1,
                    TITLE="Thống kê lượt chạy đối soát theo Profile",
                    MODEL_ID=1,
                    MODEL_VERSION_ID=1,
                    OLLAMA_MODEL="qwen2.5:7b",
                    CREATED_BY=username,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            conn.execute(
                recon_ai_analyst_msg.insert().values(
                    ID=1,
                    SESSION_ID=1,
                    ROLE="USER",
                    CONTENT="Thống kê tổng số lượt chạy đối soát theo Profile và trạng thái xử lý",
                    STATUS="OK",
                    CREATED_BY=username,
                    CREATED_AT=now - timedelta(seconds=5),
                )
            )
            conn.execute(
                recon_ai_analyst_msg.insert().values(
                    ID=2,
                    SESSION_ID=1,
                    ROLE="ASSISTANT",
                    CONTENT="Dưới đây là bảng tổng hợp số lượt chạy đối soát theo từng mã Profile và trạng thái hoàn tất.",
                    INTENT_JSON=json.dumps(sample_intent, ensure_ascii=False),
                    CHART_SPEC_JSON=json.dumps({"chart_type": "table"}, ensure_ascii=False),
                    COMPILED_SQL=compiled_sql,
                    BINDS_JSON="{}",
                    TRACE_JSON=json.dumps(sample_trace, ensure_ascii=False),
                    ROW_COUNT=2,
                    DURATION_MS=208,
                    STATUS="OK",
                    CREATED_BY=username,
                    CREATED_AT=now,
                )
            )
            conn.execute(
                recon_sys_event_log.insert().values(
                    ID=1,
                    EVENT_TYPE="AI_RUN",
                    REQUEST_ID="req-kb-demo-01",
                    ERROR_FINGERPRINT="fp_ai_run_kb_demo_01",
                    OCCURRENCE_COUNT=1,
                    PAGE_PATH="/ai-analyst",
                    USER_NAME=username,
                    SUMMARY="AI Analyst hoàn tất truy vấn thống kê lượt chạy theo Profile",
                    QUESTION_TEXT="Thống kê tổng số lượt chạy đối soát theo Profile và trạng thái xử lý",
                    ANSWER_TEXT="Đã tổng hợp 2 nhóm dữ liệu trong 0.21s.",
                    DURATION_MS=208,
                    AI_MSG_ID=2,
                    FIRST_SEEN_AT=now,
                    LAST_SEEN_AT=now,
                )
            )
            conn.execute(
                recon_support_ticket.insert().values(
                    ID=1,
                    TICKET_CODE="INC-2026-0001",
                    SOURCE="USER_REPORT",
                    TICKET_KIND="BUG",
                    LINKED_EVENT_ID=1,
                    REQUEST_ID="req-kb-demo-01",
                    PAGE_PATH="/runs/1",
                    BROWSER_INFO="Chromium Headless 1440x900",
                    TEAM_CODE="RECON_CORE",
                    PRIORITY="P2",
                    STATUS="IN_PROGRESS",
                    REPORTER_USERNAME=username,
                    ASSIGNEE_USER_ID=uid,
                    APPROVER_USER_ID=uid,
                    START_DATE=now.date(),
                    DUE_DATE=(now + timedelta(days=3)).date(),
                    ORIGINAL_DUE_DATE=(now + timedelta(days=3)).date(),
                    PROGRESS_PCT=60,
                    TITLE="Kiểm tra sai số làm tròn cột Thành tiền trên mẫu hóa đơn DTP",
                    DESCRIPTION="Phát hiện hóa đơn INV-2026-0001 lệch giá trị cần rà soát quy tắc tolerance của Profile BY_INVOICE.",
                    ROOT_CAUSE="Khác biệt quy tắc làm tròn thuế GTGT ở nguồn đối tác",
                    ROW_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
            conn.execute(
                recon_support_comment.insert().values(
                    ID=1,
                    TICKET_ID=1,
                    AUTHOR_USERNAME=username,
                    BODY="Đã tiếp nhận phiếu và đối chiếu với cấu hình tolerance của Profile BY_INVOICE.",
                    IS_DELETED="N",
                    CREATED_AT=now,
                )
            )
    except Exception as exc:
        logger.warning("Bỏ qua seed nhóm AI Analyst/Ops Incidents: %s", exc)


@contextmanager
def _ephemeral_dash_server(username: str, password: str) -> Iterator[str]:
    """Khởi động Dash server tạm với SQLite DB + tài khoản admin & dữ liệu mẫu seed."""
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

        _seed_demo_data_for_screenshots(
            engine,
            app_db=app_db,
            uid=uid,
            username=username,
            now=now,
        )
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
    base_url: str,
    active_path: str,
) -> tuple[dict[str, Any] | None, str]:
    """Thực hiện một bước chụp (SCREEN/FEATURE/MODAL), trả (item manifest | None, active_path)."""
    desired_path = step.navigate_path or spec.route
    current_path = active_path
    try:
        if desired_path != current_path:
            sub_url = f"{base_url.rstrip('/')}{desired_path}"
            logger.info("Điều hướng bước con %s/%s -> %s", spec.screen_code, step.id, sub_url)
            page.goto(sub_url, wait_until="domcontentloaded", timeout=20000)
            current_path = desired_path
            _wait_ui_stable(page, extra_ms=250)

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
        return (
            {
                "screen_code": spec.screen_code,
                "id": step.id,
                "title": step.title,
                "kind": step.kind,
                "rel_path": rel_path,
                "viewport": viewport_label,
                "captured_at": datetime.now(timezone.utc).isoformat(),
            },
            current_path,
        )
    except Exception as exc:
        logger.warning("Bỏ qua bước chụp %s/%s (%s): %s", spec.screen_code, step.id, step.kind, exc)
        return None, current_path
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

                    active_path = spec.route
                    for step in spec.captures:
                        item, active_path = _capture_step(
                            target_page,
                            spec,
                            step,
                            output_dir,
                            viewport_label,
                            base_url,
                            active_path,
                        )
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


def _merge_and_sort_manifest_items(
    *,
    new_items: list[dict[str, Any]],
    captured_screen_codes: set[str],
    manifest_path: Path,
    output_dir: Path,
    preserve_unselected: bool,
) -> list[dict[str, Any]]:
    """Gộp kết quả mới với manifest cũ (khi dùng --screens) và sắp xếp ổn định theo (screen_code, order, id)."""
    preserved: list[dict[str, Any]] = []
    if preserve_unselected and manifest_path.is_file():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            raw_old_items = existing.get("items") if isinstance(existing, dict) else None
            if isinstance(raw_old_items, list):
                for old_item in raw_old_items:
                    if not isinstance(old_item, dict):
                        continue
                    sc = str(old_item.get("screen_code") or "").strip()
                    rel = str(old_item.get("rel_path") or "").strip()
                    if not sc or sc in captured_screen_codes or not rel:
                        continue
                    if (output_dir / rel).is_file():
                        preserved.append(old_item)
        except Exception as exc:
            logger.warning("Không đọc được manifest.json cũ để gộp: %s", exc)

    step_order_map: dict[tuple[str, str], int] = {}
    for spec in SCREEN_CAPTURE_REGISTRY:
        for idx, step in enumerate(spec.captures):
            step_order_map[(spec.screen_code, step.id)] = idx

    combined = preserved + list(new_items)
    combined.sort(
        key=lambda it: (
            str(it.get("screen_code") or ""),
            step_order_map.get((str(it.get("screen_code") or ""), str(it.get("id") or "")), 9999),
            str(it.get("id") or ""),
        )
    )
    return combined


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
        new_items = capture_screens(
            specs=specs,
            output_dir=output_dir,
            base_url=args.base_url,
            viewport=viewport,
            username=args.username,
            password=args.password,
        )
    else:
        with _ephemeral_dash_server(args.username, args.password) as base_url:
            new_items = capture_screens(
                specs=specs,
                output_dir=output_dir,
                base_url=base_url,
                viewport=viewport,
                username=args.username,
                password=args.password,
            )

    manifest_path = output_dir / "manifest.json"
    final_items = _merge_and_sort_manifest_items(
        new_items=new_items,
        captured_screen_codes={s.screen_code for s in specs},
        manifest_path=manifest_path,
        output_dir=output_dir,
        preserve_unselected=bool(args.screens),
    )

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "viewport": f"{viewport[0]}x{viewport[1]}",
        "items": final_items,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    logger.info(
        "Hoàn tất: %d ảnh vừa chụp (%d ảnh trong manifest), lưu tại %s",
        len(new_items),
        len(final_items),
        manifest_path,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
