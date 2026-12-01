"""Builders xuất danh sách Model Center / Report Studio Center (task 110).

Mirror mẫu build_templates_list_* trong app/engine/template_export.py:
cùng khung (tiêu đề + metadata + bảng + freeze header), khác cột theo
từng trang. Items là dict dòng đã chuẩn hóa ở service.
"""

from __future__ import annotations

import html
import io
import zipfile
from datetime import datetime
from typing import Any

import xlsxwriter

from app.engine.export_styles import get_export_formats

_DOCX_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

_DOCX_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOCX_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_DOCX_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Segoe UI" w:hAnsi="Segoe UI" w:cs="Segoe UI"/>
        <w:sz w:val="18"/>
        <w:color w:val="2D3748"/>
      </w:rPr>
    </w:rPrDefault>
  </w:docDefaults>
</w:styles>"""


def _status_color(status_label: str) -> str:
    label = (status_label or "").strip().lower()
    if "phát hành" in label or "hoạt động" in label:
        return "#16A34A"
    if "kiểm tra" in label:
        return "#0284C7"
    if "nháp" in label:
        return "#D97706"
    return "#64748B"


# --- Excel (chung) ----------------------------------------------------------


def _build_list_excel(
    title: str,
    sheet_name: str,
    unit: str,
    headers: list[tuple[str, int, str]],
    rows: list[list[Any]],
    exported_by: str,
    filters_info: str,
    empty_text: str,
) -> bytes:
    """Khung Excel chung: tiêu đề + metadata + bảng (freeze header)."""
    output = io.BytesIO()
    wb = xlsxwriter.Workbook(output, {"in_memory": True})
    ws = wb.add_worksheet(sheet_name)

    ws.set_landscape()
    ws.set_paper(9)  # A4
    ws.fit_to_pages(1, 0)
    ws.hide_gridlines(False)

    formats = get_export_formats(wb)
    fmt_by_key = {
        "title": formats["title"],
        "text": formats["text"],
        "key_text": formats["key_text"],
        "text_center": formats["text_center"],
        "number_integer": formats["number_integer"],
        "table_header": formats["table_header"],
    }

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    ws.write(0, 0, title, fmt_by_key["title"])
    ws.set_row(0, 24)

    meta_text = f"Ngày xuất: {now_str} | Người xuất: @{exported_by} | Tổng số: {len(rows)} {unit}"
    if filters_info:
        meta_text += f" | {filters_info}"
    ws.write(1, 0, meta_text, fmt_by_key["text"])
    ws.set_row(1, 18)

    header_row = 3
    ws.set_row(header_row, 24)
    for col_idx, (col_name, col_width, _) in enumerate(headers):
        ws.write(header_row, col_idx, col_name, fmt_by_key["table_header"])
        ws.set_column(col_idx, col_idx, col_width)

    ws.freeze_panes(header_row + 1, 0)

    row_idx = header_row + 1
    if not rows:
        ws.write(row_idx, 0, 1, fmt_by_key["text_center"])
        ws.write(row_idx, 1, "—", fmt_by_key["text"])
        ws.write(row_idx, 2, empty_text, fmt_by_key["text"])
        for c in range(3, len(headers)):
            ws.write(row_idx, c, "—", fmt_by_key["text_center"])
    else:
        for idx, row in enumerate(rows, start=1):
            ws.set_row(row_idx, 20)
            for col_idx, (value, (_, _, fmt_key)) in enumerate(zip(row, headers, strict=False)):
                if col_idx == 0:
                    ws.write(row_idx, col_idx, idx, fmt_by_key["text_center"])
                    continue
                fmt = fmt_by_key.get(fmt_key, fmt_by_key["text"])
                if isinstance(value, int):
                    ws.write(row_idx, col_idx, value, fmt)
                else:
                    ws.write(row_idx, col_idx, str(value or ""), fmt)
            row_idx += 1

    wb.close()
    output.seek(0)
    return output.getvalue()


# --- Word (chung, OpenXML tự viết như mẫu template) -------------------------


def _build_list_docx(
    title: str,
    unit: str,
    headers: list[tuple[str, str, str]],
    rows: list[list[tuple[str, str, bool]]],
    exported_by: str,
    filters_info: str,
    empty_text: str,
) -> bytes:
    """Khung Word chung: tiêu đề + metadata + bảng landscape."""

    def esc(s: Any) -> str:
        if s is None:
            return ""
        return html.escape(str(s))

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    rows_xml: list[str] = []

    th_cells: list[str] = []
    for h, width, align in headers:
        th_cells.append(f"""
        <w:tc>
          <w:tcPr>
            <w:tcW w:w="{width}" w:type="dxa"/>
            <w:shd w:val="clear" w:color="auto" w:fill="F1F3F5"/>
            <w:tcMar><w:top w:w="120" w:type="dxa"/><w:bottom w:w="120" w:type="dxa"/><w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tcMar>
          </w:tcPr>
          <w:p>
            <w:pPr><w:jc w:val="{align}"/></w:pPr>
            <w:r><w:rPr><w:b/><w:sz w:val="17"/><w:color w:val="1F2937"/></w:rPr><w:t>{esc(h)}</w:t></w:r>
          </w:p>
        </w:tc>""")
    rows_xml.append(f"<w:tr><w:trPr><w:tblHeader/></w:trPr>{''.join(th_cells)}</w:tr>")

    if not rows:
        empty_cells = f"""
        <w:tc>
          <w:tcPr>
            <w:gridSpan w:val="{len(headers)}"/>
            <w:tcMar><w:top w:w="140" w:type="dxa"/><w:bottom w:w="140" w:type="dxa"/><w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tcMar>
          </w:tcPr>
          <w:p>
            <w:pPr><w:jc w:val="center"/></w:pPr>
            <w:r><w:rPr><w:i/><w:color w:val="6B7280"/></w:rPr><w:t>{esc(empty_text)}</w:t></w:r>
          </w:p>
        </w:tc>"""
        rows_xml.append(f"<w:tr>{empty_cells}</w:tr>")
    else:
        for row_data in rows:
            td_cells: list[str] = []
            for col_idx, (val, align, is_bold) in enumerate(row_data):
                w = headers[col_idx][1]
                bold_tag = "<w:b/>" if is_bold else ""
                td_cells.append(f"""
                <w:tc>
                  <w:tcPr>
                    <w:tcW w:w="{w}" w:type="dxa"/>
                    <w:tcMar><w:top w:w="90" w:type="dxa"/><w:bottom w:w="90" w:type="dxa"/><w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tcMar>
                  </w:tcPr>
                  <w:p>
                    <w:pPr><w:jc w:val="{align}"/></w:pPr>
                    <w:r><w:rPr>{bold_tag}<w:sz w:val="17"/></w:rPr><w:t>{esc(val)}</w:t></w:r>
                  </w:p>
                </w:tc>""")
            rows_xml.append(f"<w:tr>{''.join(td_cells)}</w:tr>")

    meta_line = f"Ngày xuất: {now_str} · Người xuất: @{exported_by} · Tổng số: {len(rows)} {unit}"
    if filters_info:
        meta_line += f" · {filters_info}"

    doc_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p>
      <w:pPr><w:spacing w:after="120"/></w:pPr>
      <w:r><w:rPr><w:b/><w:sz w:val="30"/><w:color w:val="0F172A"/></w:rPr><w:t>{esc(title)}</w:t></w:r>
    </w:p>
    <w:p>
      <w:pPr><w:spacing w:after="220"/></w:pPr>
      <w:r><w:rPr><w:sz w:val="18"/><w:color w:val="64748B"/></w:rPr><w:t>{esc(meta_line)}</w:t></w:r>
    </w:p>
    <w:tbl>
      <w:tblPr>
        <w:tblW w:w="0" w:type="auto"/>
        <w:tblBorders>
          <w:top w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>
          <w:left w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>
          <w:bottom w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>
          <w:right w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>
          <w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>
          <w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>
        </w:tblBorders>
      </w:tblPr>
      {"".join(rows_xml)}
    </w:tbl>
    <w:sectPr>
      <w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>
      <w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="720" w:footer="720" w:gutter="0"/>
    </w:sectPr>
  </w:body>
</w:document>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _DOCX_CONTENT_TYPES)
        z.writestr("_rels/.rels", _DOCX_RELS)
        z.writestr("word/_rels/document.xml.rels", _DOCX_DOC_RELS)
        z.writestr("word/styles.xml", _DOCX_STYLES)
        z.writestr("word/document.xml", doc_xml)

    buf.seek(0)
    return buf.getvalue()


# --- PDF (chung, qua Playwright Chromium headless như mẫu template) ---------


def _build_list_pdf(
    title: str,
    unit: str,
    headers: list[tuple[str, str, str]],
    rows_html: list[str],
    exported_by: str,
    filters_info: str,
    empty_text: str,
) -> bytes:
    from playwright.sync_api import sync_playwright

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    meta_line = (
        f"Ngày xuất: {now_str} &middot; Người xuất: @{html.escape(exported_by)} "
        f"&middot; Tổng số: {len(rows_html)} {unit}"
    )
    if filters_info:
        meta_line += f" &middot; {html.escape(filters_info)}"

    if not rows_html:
        rows_html = [
            f'<tr><td colspan="{len(headers)}" style="text-align: center; padding: 20px; color: #64748b;">'
            f"{html.escape(empty_text)}</td></tr>"
        ]

    th_html = "".join(
        f'<th style="width: {w}; text-align: {a};">{html.escape(h)}</th>' for h, w, a in headers
    )
    html_content = f"""<!DOCTYPE html>
<html lang="vi">
<head>
    <meta charset="utf-8">
    <title>{html.escape(title)} — ReconHub</title>
    <style>
        @page {{
            size: A4 landscape;
            margin: 10mm 12mm 12mm 12mm;
        }}
        body {{
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            margin: 0;
            padding: 0;
            color: #1e293b;
            font-size: 12px;
            background: #ffffff;
        }}
        .header {{
            margin-bottom: 16px;
            border-bottom: 2px solid #0284c7;
            padding-bottom: 8px;
        }}
        .header h1 {{
            margin: 0 0 4px 0;
            font-size: 18px;
            color: #0f172a;
            font-weight: 700;
        }}
        .header .meta {{
            font-size: 11px;
            color: #64748b;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 11px;
            page-break-inside: auto;
        }}
        tr {{
            page-break-inside: avoid;
            page-break-after: auto;
        }}
        th {{
            background-color: #f1f5f9;
            color: #334155;
            font-weight: 600;
            text-align: left;
            padding: 7px 8px;
            border: 1px solid #cbd5e1;
            font-size: 11px;
        }}
        td {{
            padding: 6px 8px;
            border: 1px solid #e2e8f0;
            vertical-align: middle;
        }}
        tr:nth-child(even) {{
            background-color: #f8fafc;
        }}
        .footer {{
            margin-top: 16px;
            font-size: 10px;
            color: #94a3b8;
            display: flex;
            justify-content: space-between;
        }}
    </style>
</head>
<body>
    <div class="header">
        <h1>{html.escape(title)}</h1>
        <div class="meta">{meta_line}</div>
    </div>
    <table>
        <thead>
            <tr>{th_html}</tr>
        </thead>
        <tbody>
            {"".join(rows_html)}
        </tbody>
    </table>
    <div class="footer">
        <span>ReconHub &middot; Hệ thống đối soát dữ liệu Excel và Oracle</span>
        <span>Tài liệu nội bộ &middot; In ngày {now_str}</span>
    </div>
</body>
</html>"""

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(html_content, wait_until="load")
        pdf_bytes = page.pdf(
            format="A4",
            landscape=True,
            print_background=True,
            margin={"top": "10mm", "bottom": "10mm", "left": "10mm", "right": "10mm"},
        )
        browser.close()
        return pdf_bytes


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
    return _build_list_excel(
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
    rows: list[list[tuple[str, str, bool]]] = []
    for idx, it in enumerate(items, start=1):
        rows.append(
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
        )
    return _build_list_docx(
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
        rows_html.append(f"""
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
            """)
    return _build_list_pdf(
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
    return _build_list_excel(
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
    rows: list[list[tuple[str, str, bool]]] = []
    for idx, it in enumerate(items, start=1):
        rows.append(
            [
                (str(idx), "center", False),
                (str(it.get("code") or ""), "left", True),
                (str(it.get("name") or ""), "left", False),
                (str(it.get("model_code") or "—"), "left", False),
                (str(it.get("version_label") or "—"), "center", False),
                (str(int(it.get("visual_count") or 0)), "center", False),
                (str(it.get("status_label") or ""), "center", False),
            ]
        )
    return _build_list_docx(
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
        rows_html.append(f"""
            <tr>
              <td style="text-align: center;">{idx}</td>
              <td style="font-family: monospace; font-weight: 700; color: #1e293b;">{code}</td>
              <td><strong>{name}</strong></td>
              <td style="font-family: monospace; color: #475569;">{model_code}</td>
              <td style="text-align: center; color: #64748b;">{version}</td>
              <td style="text-align: center;">{visual_count}</td>
              <td style="text-align: center;">{_status_badge(str(it.get('status_label') or ''))}</td>
            </tr>
            """)
    return _build_list_pdf(
        "DANH SÁCH BÁO CÁO STUDIO — RECONHUB",
        "báo cáo",
        _REPORTS_PDF_HEADERS,
        rows_html,
        exported_by,
        filters_info,
        "Không có báo cáo nào phù hợp",
    )
