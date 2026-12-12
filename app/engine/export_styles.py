from __future__ import annotations

import html
import io
import zipfile
from datetime import datetime
from typing import Any

import xlsxwriter

# Ngoại lệ hex duy nhất theo Spec 04 mục 10 và AGENTS.md
COLOR_DIFF_BG = "#FDECEC"
COLOR_HEADER_BG = "#F1F3F5"
COLOR_BORDER = "#D0D5DD"
COLOR_TITLE_BG = "#E9ECEF"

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

DEFAULT_PDF_FOOTER_LEFT = "ReconHub · Hệ thống đối soát dữ liệu Excel và Oracle"

_SPREADSHEET_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Chặn CSV/Excel formula injection chuẩn OWASP bằng tiền tố `'` khi ô bắt đầu bằng `=,+,-,@,\\t,\\r`."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if text and text[0] in _SPREADSHEET_FORMULA_PREFIXES:
        return "'" + text
    return text


def get_export_formats(wb: xlsxwriter.Workbook) -> dict[str, Any]:
    """Tạo bộ định dạng chuẩn cho xuất file Excel qua XlsxWriter."""
    return {
        "title": wb.add_format(
            {
                "bold": True,
                "font_size": 14,
                "font_name": "Segoe UI",
                "valign": "vcenter",
            }
        ),
        "section_header": wb.add_format(
            {
                "bold": True,
                "font_size": 11,
                "font_name": "Segoe UI",
                "bg_color": COLOR_TITLE_BG,
                "border": 1,
                "border_color": COLOR_BORDER,
                "valign": "vcenter",
            }
        ),
        "table_header": wb.add_format(
            {
                "bold": True,
                "font_size": 10,
                "font_name": "Segoe UI",
                "bg_color": COLOR_HEADER_BG,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "center",
                "valign": "vcenter",
                "text_wrap": True,
            }
        ),
        "key_text": wb.add_format(
            {
                "num_format": "@",
                "font_name": "Segoe UI",
                "font_size": 10,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "left",
                "valign": "vcenter",
            }
        ),
        "text": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "left",
                "valign": "vcenter",
            }
        ),
        "text_center": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "center",
                "valign": "vcenter",
            }
        ),
        "number_integer": wb.add_format(
            {
                "num_format": "#,##0",
                "font_name": "Segoe UI",
                "font_size": 10,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "right",
                "valign": "vcenter",
            }
        ),
        "number_decimal": wb.add_format(
            {
                "num_format": "#,##0.00",
                "font_name": "Segoe UI",
                "font_size": 10,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "right",
                "valign": "vcenter",
            }
        ),
        "diff_number_integer": wb.add_format(
            {
                "num_format": "#,##0",
                "font_name": "Segoe UI",
                "font_size": 10,
                "bg_color": COLOR_DIFF_BG,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "right",
                "valign": "vcenter",
            }
        ),
        "diff_number_decimal": wb.add_format(
            {
                "num_format": "#,##0.00",
                "font_name": "Segoe UI",
                "font_size": 10,
                "bg_color": COLOR_DIFF_BG,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "right",
                "valign": "vcenter",
            }
        ),
        "diff_text": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "bg_color": COLOR_DIFF_BG,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "left",
                "valign": "vcenter",
            }
        ),
        "status_matched": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "bold": True,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "center",
                "font_color": "#087F5B",
            }
        ),
        "status_mismatch": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "bold": True,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "center",
                "font_color": "#C92A2A",
            }
        ),
        "status_missing": wb.add_format(
            {
                "font_name": "Segoe UI",
                "font_size": 10,
                "bold": True,
                "border": 1,
                "border_color": COLOR_BORDER,
                "align": "center",
                "font_color": "#E67700",
            }
        ),
    }


def build_list_excel(
    title: str,
    sheet_name: str,
    unit: str,
    headers: list[tuple[str, int, str]],
    rows: list[list[Any]],
    exported_by: str,
    filters_info: str,
    empty_text: str | None,
) -> bytes:
    """Khung Excel danh sách dùng chung: tiêu đề + metadata + bảng A4 landscape (freeze header)."""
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
        if empty_text is not None:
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
                if isinstance(value, int) and not isinstance(value, bool):
                    ws.write(row_idx, col_idx, value, fmt)
                else:
                    safe_val = sanitize_spreadsheet_cell(value)
                    ws.write(row_idx, col_idx, str(safe_val if safe_val is not None else ""), fmt)
            row_idx += 1

    wb.close()
    output.seek(0)
    return output.getvalue()


def build_list_docx(
    title: str,
    unit: str,
    headers: list[tuple[str, str, str]],
    rows: list[list[tuple[str, str, bool]]],
    exported_by: str,
    filters_info: str,
    empty_text: str,
) -> bytes:
    """Khung Word (.docx) danh sách dùng chung chuẩn OpenXML landscape."""

    def esc(s: Any) -> str:
        return "" if s is None else html.escape(str(s))

    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    rows_xml: list[str] = []

    th_cells = [
        f"""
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
        </w:tc>"""
        for h, width, align in headers
    ]
    rows_xml.append(f"<w:tr><w:trPr><w:tblHeader/></w:trPr>{''.join(th_cells)}</w:tr>")

    if not rows:
        rows_xml.append(
            f"""<w:tr>
        <w:tc>
          <w:tcPr>
            <w:gridSpan w:val="{len(headers)}"/>
            <w:tcMar><w:top w:w="140" w:type="dxa"/><w:bottom w:w="140" w:type="dxa"/><w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tcMar>
          </w:tcPr>
          <w:p>
            <w:pPr><w:jc w:val="center"/></w:pPr>
            <w:r><w:rPr><w:i/><w:color w:val="6B7280"/></w:rPr><w:t>{esc(empty_text)}</w:t></w:r>
          </w:p>
        </w:tc></w:tr>"""
        )
    else:
        for row_data in rows:
            td_cells = []
            for col_idx, (val, align, is_bold) in enumerate(row_data):
                w = headers[col_idx][1]
                bold_tag = "<w:b/>" if is_bold else ""
                td_cells.append(
                    f"""
                <w:tc>
                  <w:tcPr>
                    <w:tcW w:w="{w}" w:type="dxa"/>
                    <w:tcMar><w:top w:w="90" w:type="dxa"/><w:bottom w:w="90" w:type="dxa"/><w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tcMar>
                  </w:tcPr>
                  <w:p>
                    <w:pPr><w:jc w:val="{align}"/></w:pPr>
                    <w:r><w:rPr>{bold_tag}<w:sz w:val="17"/></w:rPr><w:t>{esc(val)}</w:t></w:r>
                  </w:p>
                </w:tc>"""
                )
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


def build_list_pdf(
    title: str,
    unit: str,
    headers: list[tuple[str, str, str]],
    rows_html: list[str],
    exported_by: str,
    filters_info: str,
    empty_text: str,
    *,
    footer_left: str = DEFAULT_PDF_FOOTER_LEFT,
    fallback_html_on_error: bool = False,
) -> bytes:
    """Khung PDF danh sách dùng chung chuẩn A4 landscape qua Playwright Chromium headless."""
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    meta_line = (
        f"Ngày xuất: {now_str} &middot; Người xuất: @{html.escape(exported_by)} "
        f"&middot; Tổng số: {len(rows_html)} {unit}"
    )
    if filters_info:
        meta_line += f" &middot; {html.escape(filters_info)}"

    body_rows = rows_html or [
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
            {"".join(body_rows)}
        </tbody>
    </table>
    <div class="footer">
        <span>{html.escape(footer_left)}</span>
        <span>Tài liệu nội bộ &middot; In ngày {now_str}</span>
    </div>
</body>
</html>"""

    try:
        from playwright.sync_api import sync_playwright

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
    except Exception:
        if fallback_html_on_error:
            return html_content.encode("utf-8")
        raise
