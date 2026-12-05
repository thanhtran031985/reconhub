"""Builders xuất danh sách Model Center / Report Studio Center (task 110).

Dùng khung dùng chung trong app/engine/export_styles.py (tiêu đề + metadata + bảng + freeze header).
"""

from __future__ import annotations

import html
from typing import Any

from app.engine.export_styles import build_list_docx, build_list_excel, build_list_pdf

_build_list_excel = build_list_excel
_build_list_docx = build_list_docx
_build_list_pdf = build_list_pdf


def _status_color(status_label: str) -> str:
    label = (status_label or "").strip().lower()
    if "phát hành" in label or "hoạt động" in label:
        return "#16A34A"
    if "kiểm tra" in label:
        return "#0284C7"
    if "nháp" in label:
        return "#D97706"
    return "#64748B"


def _status_badge(status_label: str) -> str:
    color = _status_color(status_label)
    label = html.escape(str(status_label or ""))
    return (
        '<span style="display:inline-block; padding: 2px 8px; border-radius: 4px; '
        f'font-size: 11px; font-weight: 600; color: #fff; background-color: {color};">{label}</span>'
    )


# --- Models -----------------------------------------------------------------

_MODELS_XLSX_HEADERS: list[tuple[str, int, str]] = [
    ("STT", 6, "text_center"),
    ("Mã mô hình", 20, "key_text"),
    ("Tên mô hình", 32, "text"),
    ("Data Source", 26, "text"),
    ("Fact / Dim / Rel", 16, "text_center"),
    ("Phiên bản", 20, "text"),
    ("Trạng thái", 16, "text_center"),
    ("Cập nhật", 18, "text_center"),
]

_MODELS_DOCX_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "500", "center"),
    ("Mã mô hình", "2100", "left"),
    ("Tên mô hình", "2800", "left"),
    ("Data Source", "2200", "left"),
    ("Fact / Dim / Rel", "1400", "center"),
    ("Phiên bản", "1800", "left"),
    ("Trạng thái", "1400", "center"),
    ("Cập nhật", "1500", "center"),
]

_MODELS_PDF_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "35px", "center"),
    ("Mã mô hình", "140px", "left"),
    ("Tên mô hình", "200px", "left"),
    ("Data Source", "160px", "left"),
    ("Fact / Dim / Rel", "90px", "center"),
    ("Phiên bản", "130px", "left"),
    ("Trạng thái", "100px", "center"),
    ("Cập nhật", "110px", "center"),
]


def _models_rows(items: list[dict[str, Any]]) -> list[list[Any]]:
    return [
        [
            0,
            it.get("code") or "",
            it.get("name") or "",
            it.get("ds_label") or "—",
            it.get("counts_label") or "—",
            it.get("version_label") or "—",
            it.get("status_label") or "",
            it.get("updated_label") or "—",
        ]
        for it in items
    ]


def build_models_list_excel(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Excel (.xlsx) danh sách mô hình báo cáo bằng XlsxWriter."""
    return build_list_excel(
        "DANH SÁCH MÔ HÌNH BÁO CÁO — RECONHUB",
        "Danh sách Mô hình",
        "mô hình",
        _MODELS_XLSX_HEADERS,
        _models_rows(items),
        exported_by,
        filters_info,
        "Chưa có mô hình nào",
    )


def build_models_list_docx(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Microsoft Word (.docx) danh sách mô hình báo cáo."""
    rows: list[list[tuple[str, str, bool]]] = [
        [
            (str(idx), "center", False),
            (str(it.get("code") or ""), "left", True),
            (str(it.get("name") or ""), "left", False),
            (str(it.get("ds_label") or "—"), "left", False),
            (str(it.get("counts_label") or "—"), "center", False),
            (str(it.get("version_label") or "—"), "left", False),
            (str(it.get("status_label") or ""), "center", False),
            (str(it.get("updated_label") or "—"), "center", False),
        ]
        for idx, it in enumerate(items, start=1)
    ]
    return build_list_docx(
        "DANH SÁCH MÔ HÌNH BÁO CÁO — RECONHUB",
        "mô hình",
        _MODELS_DOCX_HEADERS,
        rows,
        exported_by,
        filters_info,
        "Không có mô hình nào phù hợp",
    )


def build_models_list_pdf(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file PDF danh sách mô hình báo cáo qua Playwright Chromium headless."""
    rows_html: list[str] = []
    for idx, it in enumerate(items, start=1):
        code = html.escape(str(it.get("code") or ""))
        name = html.escape(str(it.get("name") or ""))
        ds_label = html.escape(str(it.get("ds_label") or "—"))
        counts = html.escape(str(it.get("counts_label") or "—"))
        version = html.escape(str(it.get("version_label") or "—"))
        updated = html.escape(str(it.get("updated_label") or "—"))
        rows_html.append(
            f"""
            <tr>
              <td style="text-align: center;">{idx}</td>
              <td style="font-family: monospace; font-weight: 700; color: #1e293b;">{code}</td>
              <td><strong>{name}</strong></td>
              <td style="font-size: 11px; color: #475569;">{ds_label}</td>
              <td style="text-align: center;">{counts}</td>
              <td style="font-size: 11px; color: #64748b;">{version}</td>
              <td style="text-align: center;">{_status_badge(str(it.get('status_label') or ''))}</td>
              <td style="text-align: center; color: #64748b;">{updated}</td>
            </tr>
            """
        )
    return build_list_pdf(
        "DANH SÁCH MÔ HÌNH BÁO CÁO — RECONHUB",
        "mô hình",
        _MODELS_PDF_HEADERS,
        rows_html,
        exported_by,
        filters_info,
        "Không có mô hình nào phù hợp",
    )


# --- Reports ----------------------------------------------------------------

_REPORTS_XLSX_HEADERS: list[tuple[str, int, str]] = [
    ("STT", 6, "text_center"),
    ("Mã báo cáo", 20, "key_text"),
    ("Tên báo cáo", 34, "text"),
    ("Semantic Model", 18, "key_text"),
    ("Phiên bản", 10, "text_center"),
    ("Visual", 10, "number_integer"),
    ("Trạng thái", 16, "text_center"),
]

_REPORTS_DOCX_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "500", "center"),
    ("Mã báo cáo", "2100", "left"),
    ("Tên báo cáo", "3000", "left"),
    ("Semantic Model", "1800", "left"),
    ("Phiên bản", "900", "center"),
    ("Visual", "800", "center"),
    ("Trạng thái", "1400", "center"),
]

_REPORTS_PDF_HEADERS: list[tuple[str, str, str]] = [
    ("STT", "35px", "center"),
    ("Mã báo cáo", "140px", "left"),
    ("Tên báo cáo", "220px", "left"),
    ("Semantic Model", "130px", "left"),
    ("Phiên bản", "70px", "center"),
    ("Visual", "60px", "center"),
    ("Trạng thái", "110px", "center"),
]


def _reports_rows(items: list[dict[str, Any]]) -> list[list[Any]]:
    return [
        [
            0,
            it.get("code") or "",
            it.get("name") or "",
            it.get("model_code") or "—",
            it.get("version_label") or "—",
            int(it.get("visual_count") or 0),
            it.get("status_label") or "",
        ]
        for it in items
    ]


def build_reports_list_excel(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Excel (.xlsx) danh sách báo cáo Studio bằng XlsxWriter."""
    return build_list_excel(
        "DANH SÁCH BÁO CÁO STUDIO — RECONHUB",
        "Danh sách Báo cáo",
        "báo cáo",
        _REPORTS_XLSX_HEADERS,
        _reports_rows(items),
        exported_by,
        filters_info,
        "Chưa có báo cáo nào",
    )


def build_reports_list_docx(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file Microsoft Word (.docx) danh sách báo cáo Studio."""
    rows: list[list[tuple[str, str, bool]]] = [
        [
            (str(idx), "center", False),
            (str(it.get("code") or ""), "left", True),
            (str(it.get("name") or ""), "left", False),
            (str(it.get("model_code") or "—"), "left", False),
            (str(it.get("version_label") or "—"), "center", False),
            (str(int(it.get("visual_count") or 0)), "center", False),
            (str(it.get("status_label") or ""), "center", False),
        ]
        for idx, it in enumerate(items, start=1)
    ]
    return build_list_docx(
        "DANH SÁCH BÁO CÁO STUDIO — RECONHUB",
        "báo cáo",
        _REPORTS_DOCX_HEADERS,
        rows,
        exported_by,
        filters_info,
        "Không có báo cáo nào phù hợp",
    )


def build_reports_list_pdf(
    items: list[dict[str, Any]],
    exported_by: str = "admin",
    filters_info: str = "",
) -> bytes:
    """Tạo file PDF danh sách báo cáo Studio qua Playwright Chromium headless."""
    rows_html: list[str] = []
    for idx, it in enumerate(items, start=1):
        code = html.escape(str(it.get("code") or ""))
        name = html.escape(str(it.get("name") or ""))
        model_code = html.escape(str(it.get("model_code") or "—"))
        version = html.escape(str(it.get("version_label") or "—"))
        visual_count = int(it.get("visual_count") or 0)
        rows_html.append(
            f"""
            <tr>
              <td style="text-align: center;">{idx}</td>
              <td style="font-family: monospace; font-weight: 700; color: #1e293b;">{code}</td>
              <td><strong>{name}</strong></td>
              <td style="font-family: monospace; color: #475569;">{model_code}</td>
              <td style="text-align: center; color: #64748b;">{version}</td>
              <td style="text-align: center;">{visual_count}</td>
              <td style="text-align: center;">{_status_badge(str(it.get('status_label') or ''))}</td>
            </tr>
            """
        )
    return build_list_pdf(
        "DANH SÁCH BÁO CÁO STUDIO — RECONHUB",
        "báo cáo",
        _REPORTS_PDF_HEADERS,
        rows_html,
        exported_by,
        filters_info,
        "Không có báo cáo nào phù hợp",
    )
