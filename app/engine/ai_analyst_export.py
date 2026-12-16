"""Engine xuất báo cáo AI Report Analyst sang Excel (.xlsx) và Word (.docx) — Task 1003."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import xlsxwriter
from docx import Document
from docx.shared import Pt

_MAX_DOCX_ROWS = 500
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_excel_cell_str(text: str) -> str:
    """Chặn Formula Injection khi mở file Excel bằng cách thêm tiền tố nháy đơn."""
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def _fmt_cell_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, Decimal):
        return f"{val:,}"
    if isinstance(val, bool):
        return "Có" if val else "Không"
    if isinstance(val, int):
        return f"{val:,}"
    if isinstance(val, float):
        if val.is_integer():
            return f"{int(val):,}"
        return f"{val:,.2f}".rstrip("0").rstrip(".")
    return str(val)


def export_ai_analyst_xlsx(
    out_path: Path,
    *,
    title: str,
    question: str,
    summary: str,
    model_name: str,
    compiled_sql: str,
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    generated_at: datetime | None = None,
) -> Path:
    """Xuất file Excel 2 sheet: 'Du lieu ket qua' và 'Ngu canh & SQL'."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ts = (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S UTC")

    wb = xlsxwriter.Workbook(str(out_path))
    try:
        hdr_fmt = wb.add_format({"bold": True, "bg_color": "#0F6CBD", "font_color": "#FFFFFF", "border": 1})
        text_fmt = wb.add_format({"border": 1, "valign": "top"})
        num_fmt = wb.add_format({"border": 1, "num_format": "#,##0.##", "valign": "top"})
        total_text_fmt = wb.add_format({"bold": True, "bg_color": "#F3F2F1", "border": 1, "valign": "top"})
        total_num_fmt = wb.add_format({"bold": True, "bg_color": "#F3F2F1", "border": 1, "num_format": "#,##0.##", "valign": "top"})
        key_fmt = wb.add_format({"bold": True, "bg_color": "#F3F2F1", "border": 1, "valign": "top"})
        wrap_fmt = wb.add_format({"border": 1, "text_wrap": True, "valign": "top"})

        ws_data = wb.add_worksheet("Du lieu ket qua")
        ws_data.freeze_panes(1, 0)

        col_keys = [str(c.get("key") or c.get("name") or "") for c in columns]
        col_labels = [str(c.get("label") or c.get("display_name") or k) for c, k in zip(columns, col_keys, strict=False)]
        col_types = [str(c.get("data_type") or "STRING").upper() for c in columns]
        col_is_total = [bool(c.get("is_total")) for c in columns]

        for c_idx, label in enumerate(col_labels):
            ws_data.write(0, c_idx, label, hdr_fmt)
            ws_data.set_column(c_idx, c_idx, max(14, min(42, len(label) + 6)))

        for r_idx, row in enumerate(rows, start=1):
            row_is_total = bool(row.get("__is_total_row"))
            for c_idx, key in enumerate(col_keys):
                val = row.get(key)
                dtype = col_types[c_idx]
                is_bold_cell = row_is_total or col_is_total[c_idx]
                if isinstance(val, (int, float, Decimal)) and not isinstance(val, bool) and dtype in ("NUMBER", "DECIMAL", "INT", "FLOAT", "INTEGER"):
                    ws_data.write_number(r_idx, c_idx, float(val), total_num_fmt if is_bold_cell else num_fmt)
                else:
                    ws_data.write_string(
                        r_idx,
                        c_idx,
                        "" if val is None else _safe_excel_cell_str(str(val)),
                        total_text_fmt if is_bold_cell else text_fmt,
                    )

        ws_ctx = wb.add_worksheet("Ngu canh & SQL")
        ws_ctx.set_column(0, 0, 24)
        ws_ctx.set_column(1, 1, 90)
        ctx_rows = [
            ("Tiêu đề", _safe_excel_cell_str(title or "Báo cáo AI Analyst")),
            ("Câu hỏi người dùng", _safe_excel_cell_str(question)),
            ("Tóm tắt AI", _safe_excel_cell_str(summary or "—")),
            ("Semantic Model", _safe_excel_cell_str(model_name)),
            ("Số dòng kết quả", str(len(rows))),
            ("Thời điểm trích xuất", ts),
            ("SQL biên dịch (An toàn)", compiled_sql),
        ]
        for idx, (k, v) in enumerate(ctx_rows):
            ws_ctx.write_string(idx, 0, k, key_fmt)
            ws_ctx.write_string(idx, 1, v, wrap_fmt)
    finally:
        wb.close()
    return out_path


def export_ai_analyst_docx(
    out_path: Path,
    *,
    title: str,
    question: str,
    summary: str,
    model_name: str,
    compiled_sql: str,
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    generated_at: datetime | None = None,
) -> Path:
    """Xuất file Word (.docx) gồm Tiêu đề, Câu hỏi, Tóm tắt, Bảng số liệu và Phụ lục SQL."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ts = (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S UTC")

    doc = Document()
    doc.add_heading(title or "Báo cáo Phân tích Dữ liệu AI", level=1)

    meta_p = doc.add_paragraph()
    meta_p.add_run(f"Semantic Model: {model_name}  |  Thời điểm trích xuất: {ts}  |  Tổng dòng: {len(rows)}")

    doc.add_heading("1. Câu hỏi phân tích", level=2)
    doc.add_paragraph(question)

    doc.add_heading("2. Nhận xét & Tóm tắt", level=2)
    doc.add_paragraph(summary or "Không có tóm tắt.")

    doc.add_heading("3. Bảng dữ liệu kết quả", level=2)
    if columns and rows:
        display_rows = rows[:_MAX_DOCX_ROWS]
        tbl = doc.add_table(rows=1 + len(display_rows), cols=len(columns))
        tbl.style = "Table Grid"
        col_keys = [str(c.get("key") or c.get("name") or "") for c in columns]
        for c_idx, col in enumerate(columns):
            cell = tbl.cell(0, c_idx)
            cell.text = str(col.get("label") or col.get("display_name") or col_keys[c_idx])
            for run in cell.paragraphs[0].runs:
                run.bold = True

        col_is_total = [bool(col.get("is_total")) for col in columns]
        for r_idx, row in enumerate(display_rows, start=1):
            row_is_total = bool(row.get("__is_total_row"))
            for c_idx, key in enumerate(col_keys):
                cell = tbl.cell(r_idx, c_idx)
                cell.text = _fmt_cell_text(row.get(key))
                if row_is_total or col_is_total[c_idx]:
                    for run in cell.paragraphs[0].runs:
                        run.bold = True

        if len(rows) > _MAX_DOCX_ROWS:
            doc.add_paragraph(f"Lưu ý: Bảng Word hiển thị {_MAX_DOCX_ROWS}/{len(rows)} dòng đầu; dùng file Excel để xem toàn bộ.")
    else:
        doc.add_paragraph("Không có dữ liệu kết quả.")

    doc.add_heading("4. Phụ lục SQL biên dịch", level=2)
    sql_p = doc.add_paragraph()
    sql_run = sql_p.add_run(compiled_sql or "—")
    sql_run.font.name = "Consolas"
    sql_run.font.size = Pt(9)

    doc.save(str(out_path))
    return out_path
