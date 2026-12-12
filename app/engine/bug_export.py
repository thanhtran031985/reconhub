"""Pure Bug Report Export Engine (Task 1010) — CSV UTF-8 BOM & Excel an toàn Formula Injection."""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from typing import Any

from app.engine.export_styles import build_list_excel, sanitize_spreadsheet_cell

EXPORT_MAX_ROWS_SETTING_KEY = "ops_bug_export_max_rows"
DEFAULT_BUG_EXPORT_MAX_ROWS = 10000

_CSV_HEADERS: tuple[str, ...] = (
    "STT",
    "Mã phiếu",
    "Loại",
    "Tiêu đề",
    "Mô tả",
    "Team",
    "Ưu tiên",
    "Trạng thái",
    "Nguồn",
    "Người gửi",
    "Người xử lý",
    "Người duyệt",
    "Ngày bắt đầu",
    "Hạn xử lý",
    "Quá hạn",
    "Tiến độ (%)",
)

_XLSX_HEADERS: list[tuple[str, int, str]] = [
    ("STT", 6, "text_center"),
    ("Mã phiếu", 14, "key_text"),
    ("Loại", 10, "text_center"),
    ("Tiêu đề", 36, "text"),
    ("Mô tả", 42, "text"),
    ("Team", 14, "text_center"),
    ("Ưu tiên", 10, "text_center"),
    ("Trạng thái", 16, "text_center"),
    ("Nguồn", 18, "text_center"),
    ("Người gửi", 16, "text"),
    ("Người xử lý", 16, "text"),
    ("Người duyệt", 16, "text"),
    ("Ngày bắt đầu", 14, "text_center"),
    ("Hạn xử lý", 14, "text_center"),
    ("Quá hạn", 10, "text_center"),
    ("Tiến độ (%)", 12, "number_integer"),
]


def parse_export_max_rows(raw: Any) -> int:
    """Đọc giới hạn dòng xuất tối đa từ cấu hình (mặc định 10.000)."""
    if raw is None or isinstance(raw, bool):
        return DEFAULT_BUG_EXPORT_MAX_ROWS
    try:
        val = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_BUG_EXPORT_MAX_ROWS
    return max(1, min(50000, val))


def _row_cells(idx: int, item: Mapping[str, Any]) -> list[Any]:
    return [
        idx,
        sanitize_spreadsheet_cell(str(item.get("ticket_code") or f"INC-{item.get('id')}")),
        sanitize_spreadsheet_cell(str(item.get("ticket_kind") or "BUG")),
        sanitize_spreadsheet_cell(str(item.get("title") or "")),
        sanitize_spreadsheet_cell(str(item.get("description") or "")),
        sanitize_spreadsheet_cell(str(item.get("team_code") or "")),
        sanitize_spreadsheet_cell(str(item.get("priority") or "")),
        sanitize_spreadsheet_cell(str(item.get("status") or "")),
        sanitize_spreadsheet_cell(str(item.get("source_type") or "")),
        sanitize_spreadsheet_cell(str(item.get("reporter_username") or "")),
        sanitize_spreadsheet_cell(str(item.get("assignee_username") or "")),
        sanitize_spreadsheet_cell(str(item.get("approver_username") or "")),
        sanitize_spreadsheet_cell(str(item.get("start_date") or "")),
        sanitize_spreadsheet_cell(str(item.get("due_date") or "")),
        "Có" if item.get("is_overdue") else "Không",
        int(item.get("progress_pct") or 0),
    ]


def build_bug_report_csv(
    items: Sequence[Mapping[str, Any]],
    *,
    max_rows: int = DEFAULT_BUG_EXPORT_MAX_ROWS,
) -> bytes:
    """Sinh file CSV UTF-8 BOM (\\ufeff) có escape chống formula injection."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(_CSV_HEADERS)
    for idx, item in enumerate(items[:max_rows], start=1):
        writer.writerow(_row_cells(idx, item))
    return buf.getvalue().encode("utf-8-sig")


def build_bug_report_excel(
    items: Sequence[Mapping[str, Any]],
    *,
    exported_by: str,
    filters_info: str = "",
    max_rows: int = DEFAULT_BUG_EXPORT_MAX_ROWS,
) -> bytes:
    """Sinh file Excel (.xlsx) theo chuẩn Export Styles ReconHub, escape công thức nguy hiểm."""
    rows = [_row_cells(idx, item) for idx, item in enumerate(items[:max_rows], start=1)]
    return build_list_excel(
        title="BÁO CÁO TIẾN ĐỘ XỬ LÝ BUG & CÔNG VIỆC",
        sheet_name="BaoCaoBug",
        unit="phiếu",
        headers=_XLSX_HEADERS,
        rows=rows,
        exported_by=exported_by,
        filters_info=filters_info,
        empty_text="Không có phiếu nào phù hợp điều kiện lọc.",
    )
