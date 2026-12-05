from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from app.engine.export_styles import build_list_docx, build_list_excel, build_list_pdf

_TEMPLATES_XLSX_HEADERS: list[tuple[str, int, str]] = [
    ("STT", 6, "text_center"),
    ("Mã template", 20, "key_text"),
    ("Tên template", 30, "text"),
    ("Nhận diện file", 25, "text"),
    ("Sheet", 15, "text"),
    ("Số trường", 12, "number_integer"),
    ("Profiles đối soát", 32, "text"),
    ("Phiên bản", 10, "text_center"),
    ("Chủ sở hữu", 14, "text"),
    ("Trạng thái", 14, "text_center"),
    ("Run gần nhất", 24, "text"),
    ("Ngày tạo", 18, "text_center"),
    ("Ngày cập nhật", 18, "text_center"),
]

_TEMPLATES_DOCX_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "500", "center"),
    ("Mã template", "2100", "left"),
    ("Tên template", "2600", "left"),
    ("Nhận diện file", "2100", "left"),
    ("Số trường", "900", "center"),
    ("Profiles", "2200", "left"),
    ("Phiên bản", "900", "center"),
    ("Chủ sở hữu", "1200", "left"),
    ("Trạng thái", "1200", "center"),
    ("Run gần nhất", "1900", "left"),
]

_TEMPLATES_PDF_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "35px", "center"),
    ("Mã template", "140px", "left"),
    ("Tên template", "180px", "left"),
    ("Nhận diện file", "140px", "left"),
    ("Số trường", "75px", "center"),
    ("Profiles", "150px", "left"),
    ("Phiên bản", "65px", "center"),
    ("Chủ sở hữu", "80px", "left"),
    ("Trạng thái", "90px", "center"),
    ("Run gần nhất", "130px", "left"),
]


def _format_dt(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y %H:%M:%S")
    return str(val)


def _format_profiles(profiles: list[dict[str, Any]] | None) -> str:
    if not profiles:
        return "—"
    parts: list[str] = []
    for p in profiles:
        name = p.get("name") or p.get("profile_id") or p.get("code") or ""
        is_def = bool(p.get("is_default", False))
        parts.append(f"{name} (mặc định)" if is_def else name)
    return ", ".join(parts)


def _format_last_run(last_run: dict[str, Any] | None) -> str:
    if not last_run:
        return "Chưa chạy"
    rid = last_run.get("id", "")
    st = last_run.get("status", "")
    f_at = last_run.get("finished_at", "")
    if f_at:
        return f"#{rid} · {st} ({f_at})"
    return f"#{rid} · {st}"


def build_templates_list_excel(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Excel (.xlsx) danh sách template bằng XlsxWriter."""
    rows = [
        [
            0,
            it.get("code") or it.get("template_id") or "",
            it.get("name") or "",
            it.get("file_pattern") or "—",
            it.get("sheet") or "—",
            int(it.get("field_count") or 0),
            _format_profiles(it.get("profiles")),
            f"v{it.get('current_version') or it.get('version', 1)}",
            f"@{it.get('owner') or it.get('created_by') or ''}",
            str(it.get("status") or ""),
            _format_last_run(it.get("last_run")),
            _format_dt(it.get("created_at")),
            _format_dt(it.get("updated_at")),
        ]
        for it in items
    ]
    return build_list_excel(
        "DANH SÁCH TEMPLATE ĐỐI SOÁT — RECONHUB",
        "Danh sách Template",
        "template",
        _TEMPLATES_XLSX_HEADERS,
        rows,
        exported_by,
        filters_info,
        "Chưa có template nào",
    )


def build_templates_list_docx(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Microsoft Word (.docx) chuẩn OpenXML landscape."""
    rows: list[list[tuple[str, str, bool]]] = [
        [
            (str(idx), "center", False),
            (str(it.get("code") or it.get("template_id") or ""), "left", True),
            (str(it.get("name") or ""), "left", False),
            (str(it.get("file_pattern") or "—"), "left", False),
            (str(it.get("field_count") or 0), "center", False),
            (_format_profiles(it.get("profiles")), "left", False),
            (f"v{it.get('current_version') or it.get('version', 1)}", "center", False),
            (f"@{it.get('owner') or it.get('created_by') or ''}", "left", False),
            (str(it.get("status") or ""), "center", False),
            (_format_last_run(it.get("last_run")), "left", False),
        ]
        for idx, it in enumerate(items, start=1)
    ]
    return build_list_docx(
        "DANH SÁCH TEMPLATE ĐỐI SOÁT — RECONHUB",
        "template",
        _TEMPLATES_DOCX_HEADERS,
        rows,
        exported_by,
        filters_info,
        "Không có template nào phù hợp",
    )


def build_templates_list_pdf(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file PDF chuẩn A4 landscape qua Playwright Chromium headless."""
    rows_html: list[str] = []
    for idx, it in enumerate(items, start=1):
        tid = html.escape(str(it.get("code") or it.get("template_id") or ""))
        tname = html.escape(str(it.get("name") or ""))
        fpattern = html.escape(str(it.get("file_pattern") or "—"))
        fcount = str(it.get("field_count") or 0)
        profiles_str = html.escape(_format_profiles(it.get("profiles")))
        version_str = f"v{it.get('current_version') or it.get('version', 1)}"
        owner_str = f"@{html.escape(str(it.get('owner') or it.get('created_by') or ''))}"
        status_val = str(it.get("status") or "")
        status_color = "#16A34A" if status_val == "ACTIVE" else "#D97706" if status_val == "DRAFT" else "#64748B"
        status_badge = (
            '<span style="display:inline-block; padding: 2px 8px; border-radius: 4px; '
            f'font-size: 11px; font-weight: 600; color: #fff; background-color: {status_color};">'
            f"{html.escape(status_val)}</span>"
        )
        last_run_str = html.escape(_format_last_run(it.get("last_run")))
        rows_html.append(
            f"""
            <tr>
              <td style="text-align: center;">{idx}</td>
              <td style="font-family: monospace; font-weight: 700; color: #1e293b;">{tid}</td>
              <td><strong>{tname}</strong></td>
              <td style="color: #475569; font-size: 11px;">{fpattern}</td>
              <td style="text-align: center;"><span style="background: #e0f2fe; color: #0369a1; padding: 2px 6px; border-radius: 4px; font-size: 11px;">{fcount} trường</span></td>
              <td style="font-size: 11px; color: #334155;">{profiles_str}</td>
              <td style="text-align: center; font-size: 11px; color: #64748b;">{version_str}</td>
              <td style="color: #64748b;">{owner_str}</td>
              <td style="text-align: center;">{status_badge}</td>
              <td style="font-size: 11px; color: #475569;">{last_run_str}</td>
            </tr>
            """
        )
    return build_list_pdf(
        "DANH SÁCH TEMPLATE ĐỐI SOÁT — RECONHUB",
        "template",
        _TEMPLATES_PDF_HEADERS,
        rows_html,
        exported_by,
        filters_info,
        "Không có template nào phù hợp",
    )
