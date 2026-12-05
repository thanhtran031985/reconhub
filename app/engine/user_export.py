"""User Export Engine — Sinh file Excel, Word, PDF cho danh sách Người dùng.

Tuân thủ Design System ReconHub, an toàn dữ liệu (không xuất thông tin mật khẩu).
Dùng khung dùng chung trong app/engine/export_styles.py cho .xlsx, .docx và .pdf.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from app.engine.export_styles import build_list_docx, build_list_excel, build_list_pdf

_USERS_XLSX_HEADERS: list[tuple[str, int, str]] = [
    ("STT", 6, "text_center"),
    ("Username", 20, "key_text"),
    ("Họ và tên", 28, "text"),
    ("Email", 28, "text"),
    ("Vai trò", 22, "text"),
    ("Trạng thái", 16, "text_center"),
    ("Đăng nhập cuối", 20, "text_center"),
    ("Ngày tạo", 20, "text_center"),
]

_USERS_DOCX_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "600", "center"),
    ("Username", "2200", "left"),
    ("Họ và tên", "2800", "left"),
    ("Email", "2800", "left"),
    ("Vai trò", "2200", "left"),
    ("Trạng thái", "1500", "center"),
    ("Đăng nhập cuối", "1900", "center"),
    ("Ngày tạo", "1900", "center"),
]

_USERS_PDF_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "40px", "center"),
    ("Username", "140px", "left"),
    ("Họ và tên", "180px", "left"),
    ("Email", "180px", "left"),
    ("Vai trò", "160px", "left"),
    ("Trạng thái", "100px", "center"),
    ("Đăng nhập cuối", "130px", "center"),
    ("Ngày tạo", "130px", "center"),
]


def _format_dt(val: Any) -> str:
    if val is None:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y %H:%M")
    return str(val)


def _format_roles(roles: list[str] | None) -> str:
    if not roles:
        return "VIEWER"
    return ", ".join(roles)


def _format_status(u: dict[str, Any]) -> str:
    now = datetime.now()
    locked_until = u.get("locked_until")
    if locked_until and isinstance(locked_until, datetime) and locked_until > now:
        return "Tạm khóa"
    is_active = u.get("is_active")
    if is_active in ("Y", True, 1, "true"):
        return "Hoạt động"
    return "Đã tắt"


def build_users_list_excel(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Excel (.xlsx) danh sách người dùng bằng XlsxWriter."""
    rows = [
        [
            0,
            str(it.get("username") or ""),
            str(it.get("full_name") or ""),
            str(it.get("email") or "—"),
            _format_roles(it.get("roles")),
            _format_status(it),
            _format_dt(it.get("last_login_at")),
            _format_dt(it.get("created_at")),
        ]
        for it in items
    ]
    return build_list_excel(
        "DANH SÁCH TÀI KHOẢN NGƯỜI DÙNG — RECONHUB",
        "Danh sách người dùng",
        "tài khoản",
        _USERS_XLSX_HEADERS,
        rows,
        exported_by,
        filters_info,
        None,
    )


def build_users_list_docx(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Word (.docx) danh sách người dùng chuẩn OpenXML package."""
    rows: list[list[tuple[str, str, bool]]] = [
        [
            (str(idx), "center", False),
            (str(it.get("username") or ""), "left", True),
            (str(it.get("full_name") or ""), "left", False),
            (str(it.get("email") or "—"), "left", False),
            (_format_roles(it.get("roles")), "left", False),
            (_format_status(it), "center", False),
            (_format_dt(it.get("last_login_at")), "center", False),
            (_format_dt(it.get("created_at")), "center", False),
        ]
        for idx, it in enumerate(items, start=1)
    ]
    return build_list_docx(
        "DANH SÁCH TÀI KHOẢN NGƯỜI DÙNG — RECONHUB",
        "tài khoản",
        _USERS_DOCX_HEADERS,
        rows,
        exported_by,
        filters_info,
        "Không có tài khoản nào phù hợp bộ lọc",
    )


def build_users_list_pdf(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file PDF danh sách người dùng chuẩn A4 landscape qua Playwright (kèm fallback)."""
    rows_html: list[str] = []
    for idx, it in enumerate(items, start=1):
        username = html.escape(str(it.get("username") or ""))
        full_name = html.escape(str(it.get("full_name") or ""))
        email_val = html.escape(str(it.get("email") or "—"))
        roles_val = html.escape(_format_roles(it.get("roles")))
        status_val = _format_status(it)
        status_color = "#16A34A" if status_val == "Hoạt động" else "#D97706" if status_val == "Tạm khóa" else "#64748B"
        status_badge = (
            '<span style="display:inline-block; padding: 2px 8px; border-radius: 4px; '
            f'font-size: 11px; font-weight: 600; color: #fff; background-color: {status_color};">'
            f"{html.escape(status_val)}</span>"
        )
        last_login = html.escape(_format_dt(it.get("last_login_at")))
        created_at = html.escape(_format_dt(it.get("created_at")))
        rows_html.append(
            f"""
            <tr>
              <td style="text-align: center;">{idx}</td>
              <td style="font-family: monospace; font-weight: 700; color: #1e293b;">{username}</td>
              <td><strong>{full_name}</strong></td>
              <td style="color: #475569;">{email_val}</td>
              <td><span style="background: #e0f2fe; color: #0369a1; padding: 2px 6px; border-radius: 4px; font-size: 11px;">{roles_val}</span></td>
              <td style="text-align: center;">{status_badge}</td>
              <td style="text-align: center; font-size: 11px; color: #64748b;">{last_login}</td>
              <td style="text-align: center; font-size: 11px; color: #64748b;">{created_at}</td>
            </tr>
            """
        )
    return build_list_pdf(
        "DANH SÁCH TÀI KHOẢN NGƯỜI DÙNG — RECONHUB",
        "tài khoản",
        _USERS_PDF_HEADERS,
        rows_html,
        exported_by,
        filters_info,
        "Không có tài khoản nào phù hợp bộ lọc",
        footer_left="ReconHub · Quản lý tài khoản và phân quyền hệ thống",
        fallback_html_on_error=True,
    )
