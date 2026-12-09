"""Bộ phân tích trực tiếp chứng từ có cấu trúc/văn bản cho OCR Document Studio (Task 128).

Hỗ trợ:
- XML (chặn XXE/DTD bằng ``defusedxml``, bóc chuẩn Hóa đơn điện tử VN TT78/TT32).
- Excel/CSV (đọc mọi ô dạng chuỗi trước để bảo toàn số 0 ở đầu).
- DOCX (giữ đúng thứ tự đoạn văn và bảng biểu).
- PDF_TEXT (``pymupdf`` + ``pdfplumber`` bảo toàn bố cục & bảng).
"""

from __future__ import annotations

import csv
import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as DefusedET
import docx
import openpyxl
import pdfplumber
import pymupdf
from defusedxml import (
    DTDForbidden,
    EntitiesForbidden,
    ExternalReferenceForbidden,
)
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.schemas.ocr import (
    OcrExtractionResult,
    OcrLineDTO,
    OcrSourceKind,
    parse_decimal_opt,
)

_MAX_EXCEL_ROWS_TEXT = 2000

_TABLE_COL_ALIASES: dict[str, tuple[str, ...]] = {
    "item_code": ("ma hang", "ma sp", "sku", "part no", "item code", "ma hh", "code"),
    "item_name": ("ten hang", "ten hang hoa", "dien giai", "san pham", "description", "item name", "hang hoa"),
    "unit": ("dvt", "don vi tinh", "don vi", "uom", "unit"),
    "qty": ("so luong", "sl", "qty", "quantity"),
    "unit_price": ("don gia", "unit price", "price", "gia"),
    "discount": ("chiet khau", "discount", "ck"),
    "tax_rate": ("thue suat", "vat", "tax rate", "thue %"),
    "line_amount": ("thanh tien", "line total", "line amount", "amount", "tong tien"),
}


@dataclass(frozen=True)
class DirectExtractOutput:
    """Đầu ra của tầng đọc trực tiếp không cần Vision OCR."""

    raw_text: str
    structured_result: OcrExtractionResult | None
    page_count: int
    warnings: list[str] = field(default_factory=list)


def _strip_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").lower().strip()


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_child(elem: Element | None, name: str) -> Element | None:
    if elem is None:
        return None
    for child in elem:
        if _local_name(child.tag) == name:
            return child
    return None


def _find_children(elem: Element | None, name: str) -> list[Element]:
    if elem is None:
        return []
    return [child for child in elem if _local_name(child.tag) == name]


def _child_text(elem: Element | None, name: str) -> str | None:
    node = _find_child(elem, name)
    if node is None or node.text is None:
        return None
    val = node.text.strip()
    return val if val else None


def _normalize_date_str(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        return f"{m_iso.group(1)}-{int(m_iso.group(2)):02d}-{int(m_iso.group(3)):02d}"
    m_dmy = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
    if m_dmy:
        return f"{m_dmy.group(3)}-{int(m_dmy.group(2)):02d}-{int(m_dmy.group(1)):02d}"
    return s


def _safe_dec(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.upper() in {"KCT", "KKKNT", "KHAC", "N/A"}:
        return None
    try:
        return parse_decimal_opt(cleaned)
    except ValueError:
        return None


def extract_direct_content(
    file_path: Path,
    source_kind: OcrSourceKind,
    doc_type_code: str | None = None,
) -> DirectExtractOutput:
    """Trích xuất nội dung trực tiếp cho XML, EXCEL, DOCX và PDF_TEXT."""
    if source_kind == "XML":
        return _extract_xml(file_path)
    if source_kind == "EXCEL":
        return _extract_excel_or_csv(file_path, doc_type_code=doc_type_code)
    if source_kind == "DOCX":
        return _extract_docx(file_path)
    if source_kind == "PDF_TEXT":
        return _extract_pdf_text(file_path)
    raise ValueError(f"OCR_FILE_UNSUPPORTED: extract_direct_content không hỗ trợ nguồn {source_kind}.")


# --- XML (TT78/TT32 + Generic XML with strict XXE protection) ------------


def _extract_xml(file_path: Path) -> DirectExtractOutput:
    xml_bytes = file_path.read_bytes()
    try:
        root = DefusedET.fromstring(
            xml_bytes,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except (DTDForbidden, EntitiesForbidden, ExternalReferenceForbidden) as exc:
        raise ValueError(f"OCR_XXE_BLOCKED: Tệp XML chứa DTD hoặc Entity bị chặn bảo mật: {exc}") from exc
    except DefusedET.ParseError as exc:
        raise ValueError(f"OCR_PARSE_FAILED: Không phân tích được cấu trúc XML: {exc}") from exc

    dl_hdon: Element | None = None
    root_name = _local_name(root.tag)
    if root_name == "HDon":
        dl_hdon = _find_child(root, "DLHDon")
    elif root_name == "DLHDon":
        dl_hdon = root
    else:
        for node in root.iter():
            if _local_name(node.tag) == "DLHDon":
                dl_hdon = node
                break

    if dl_hdon is not None:
        return _parse_tt78_invoice(dl_hdon)

    # Generic XML (PO/SO/DO hoặc XML thương mại khác)
    lines: list[str] = []
    _flatten_xml_node(root, lines, prefix="")
    return DirectExtractOutput(
        raw_text="\n".join(lines),
        structured_result=None,
        page_count=1,
        warnings=[],
    )


def _parse_tt78_invoice(dl_hdon: Element) -> DirectExtractOutput:
    warnings: list[str] = []
    tt_chung = _find_child(dl_hdon, "TTChung")
    nd_hdon = _find_child(dl_hdon, "NDHDon")
    n_ban = _find_child(nd_hdon, "NBan")
    n_mua = _find_child(nd_hdon, "NMua")
    ds_hh = _find_child(nd_hdon, "DSHHDVu")
    t_toan = _find_child(nd_hdon, "TToan")

    khmshdon = _child_text(tt_chung, "KHMSHDon") or ""
    khhdon = _child_text(tt_chung, "KHHDon") or ""
    if khmshdon and khhdon and not khhdon.startswith(khmshdon):
        doc_series: str | None = f"{khmshdon}{khhdon}"
    else:
        doc_series = khhdon or khmshdon or None

    doc_date = _normalize_date_str(_child_text(tt_chung, "NLap") or _child_text(tt_chung, "TDLap"))
    currency = _child_text(tt_chung, "DVTTe") or "VND"

    subtotal = _safe_dec(_child_text(t_toan, "TgTCThue"))
    tax_amount = _safe_dec(_child_text(t_toan, "TgTThue"))
    total_amount = _safe_dec(_child_text(t_toan, "TgTTTBSo"))

    header: dict[str, Any] = {
        "doc_no": _child_text(tt_chung, "SHDon"),
        "doc_series": doc_series,
        "doc_date": doc_date,
        "seller_name": _child_text(n_ban, "Ten"),
        "seller_tax_code": _child_text(n_ban, "MST"),
        "buyer_name": _child_text(n_mua, "Ten") or _child_text(n_mua, "HVTNMHang"),
        "buyer_tax_code": _child_text(n_mua, "MST"),
        "currency": currency,
        "subtotal_amount": subtotal,
        "tax_amount": tax_amount,
        "total_amount": total_amount,
    }

    # Tìm PO tham chiếu trong TTKhac nếu có
    tt_khac = _find_child(tt_chung, "TTKhac")
    for ttin in _find_children(tt_khac, "TTin"):
        field_label = _strip_accents(_child_text(ttin, "TTruong") or "")
        field_val = _child_text(ttin, "DLieu")
        if field_val and any(kw in field_label for kw in ("po", "don dat hang", "so don")):
            header["po_no"] = field_val
            break

    lines: list[OcrLineDTO] = []
    for idx, hh in enumerate(_find_children(ds_hh, "HHDVu"), start=1):
        stt_raw = _child_text(hh, "STT")
        try:
            line_no = int(stt_raw) if stt_raw else idx
        except ValueError:
            line_no = idx
        if line_no < 1:
            line_no = idx

        discount = _safe_dec(_child_text(hh, "STCKhau"))
        lines.append(
            OcrLineDTO(
                line_no=line_no,
                item_code=_child_text(hh, "MHHDVu"),
                item_name=_child_text(hh, "THHDVu"),
                unit=_child_text(hh, "DVTinh"),
                qty=_safe_dec(_child_text(hh, "SLuong")),
                unit_price=_safe_dec(_child_text(hh, "DGia")),
                discount=discount if discount is not None else Decimal("0"),
                tax_rate=_safe_dec(_child_text(hh, "TSuat")),
                line_amount=_safe_dec(_child_text(hh, "ThTien")),
                confidence_score=Decimal("1.00"),
            )
        )

    # Dựng raw_text sạch để hiển thị & đối chiếu
    text_lines: list[str] = [
        "HÓA ĐƠN ĐIỆN TỬ (XML TT78/TT32)",
        f"Ký hiệu: {header.get('doc_series') or ''}",
        f"Số hóa đơn: {header.get('doc_no') or ''}",
        f"Ngày hóa đơn: {header.get('doc_date') or ''}",
        f"Đơn vị bán hàng: {header.get('seller_name') or ''}",
        f"MST người bán: {header.get('seller_tax_code') or ''}",
        f"Đơn vị mua hàng: {header.get('buyer_name') or ''}",
        f"MST người mua: {header.get('buyer_tax_code') or ''}",
        f"Loại tiền: {currency}",
        "",
        "STT | Mã hàng | Tên hàng hóa | ĐVT | Số lượng | Đơn giá | Chiết khấu | Thuế suất | Thành tiền",
    ]
    for ln in lines:
        text_lines.append(
            " | ".join(
                [
                    str(ln.line_no),
                    ln.item_code or "",
                    ln.item_name or "",
                    ln.unit or "",
                    str(ln.qty) if ln.qty is not None else "",
                    str(ln.unit_price) if ln.unit_price is not None else "",
                    str(ln.discount) if ln.discount is not None else "0",
                    str(ln.tax_rate) if ln.tax_rate is not None else "",
                    str(ln.line_amount) if ln.line_amount is not None else "",
                ]
            )
        )
    text_lines.extend(
        [
            "",
            f"Cộng tiền hàng: {subtotal if subtotal is not None else ''}",
            f"Tiền thuế GTGT: {tax_amount if tax_amount is not None else ''}",
            f"Tổng cộng tiền thanh toán: {total_amount if total_amount is not None else ''}",
        ]
    )

    structured = OcrExtractionResult(
        doc_type_code="INVOICE",
        header=header,
        lines=lines,
        confidence_score=Decimal("1.00"),
        extraction_method="XML_DIRECT",
        warnings=warnings,
    )
    return DirectExtractOutput(
        raw_text="\n".join(text_lines),
        structured_result=structured,
        page_count=1,
        warnings=warnings,
    )


def _flatten_xml_node(node: Element, out: list[str], prefix: str) -> None:
    name = _local_name(node.tag)
    children = list(node)
    text = (node.text or "").strip()
    if not children:
        if text:
            label = f"{prefix}.{name}" if prefix else name
            out.append(f"{label}: {text}")
        return
    if text:
        label = f"{prefix}.{name}" if prefix else name
        out.append(f"{label}: {text}")
    next_prefix = f"{prefix}.{name}" if prefix else name
    for child in children:
        _flatten_xml_node(child, out, next_prefix)


# --- EXCEL / CSV (bảo toàn số 0 ở đầu) ----------------------------------


def _cell_to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, dt.datetime):
        return val.date().isoformat()
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        try:
            d = Decimal(str(val))
            if d == d.to_integral_value():
                return str(int(d))
            return format(d.normalize(), "f")
        except InvalidOperation:
            return str(val)
    return str(val).strip()


def _read_csv_rows(file_path: Path) -> list[list[str]]:
    raw_bytes = file_path.read_bytes()
    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp1258", "latin-1"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw_bytes.decode("utf-8", errors="replace")
    reader = csv.reader(text.splitlines())
    return [[cell.strip() for cell in row] for row in reader if any(cell.strip() for cell in row)]


def _read_xlsx_sheets(file_path: Path) -> list[tuple[str, list[list[str]]]]:
    sheets: list[tuple[str, list[list[str]]]] = []
    wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                str_row = [_cell_to_str(c) for c in row]
                if any(str_row):
                    rows.append(str_row)
                if len(rows) >= _MAX_EXCEL_ROWS_TEXT:
                    break
            sheets.append((sheet_name, rows))
    finally:
        wb.close()
    return sheets


def _read_xls_sheets(file_path: Path) -> list[tuple[str, list[list[str]]]]:
    import fastexcel

    excel_reader = fastexcel.read_excel(file_path)
    sheets: list[tuple[str, list[list[str]]]] = []
    for name in excel_reader.sheet_names:
        sheet = excel_reader.load_sheet_by_name(name, dtypes="string")
        df = sheet.to_polars()
        rows: list[list[str]] = [[str(col) for col in df.columns]]
        for tup in df.iter_rows():
            str_row = [_cell_to_str(v) for v in tup]
            if any(str_row):
                rows.append(str_row)
            if len(rows) >= _MAX_EXCEL_ROWS_TEXT:
                break
        sheets.append((name, rows))
    return sheets


def _match_table_header_row(row: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(row):
        norm = _strip_accents(cell)
        if not norm:
            continue
        for canonical, aliases in _TABLE_COL_ALIASES.items():
            if canonical in mapping:
                continue
            if any(norm == alias or alias in norm for alias in aliases):
                mapping[canonical] = idx
                break
    return mapping


def _extract_excel_or_csv(file_path: Path, doc_type_code: str | None = None) -> DirectExtractOutput:
    warnings: list[str] = []
    suffix = file_path.suffix.lower()

    if suffix == ".csv":
        sheets = [("CSV", _read_csv_rows(file_path))]
    elif suffix == ".xlsx":
        sheets = _read_xlsx_sheets(file_path)
    elif suffix == ".xls":
        sheets = _read_xls_sheets(file_path)
    else:
        raise ValueError(f"OCR_FILE_UNSUPPORTED: Không hỗ trợ bảng tính đuôi {suffix}.")

    text_blocks: list[str] = []
    extracted_lines: list[OcrLineDTO] = []

    for sheet_name, rows in sheets:
        if len(sheets) > 1:
            text_blocks.append(f"=== Sheet: {sheet_name} ===")
        for row in rows:
            # Cắt ô trống ở cuối dòng cho gọn
            trimmed = list(row)
            while trimmed and not trimmed[-1]:
                trimmed.pop()
            if trimmed:
                text_blocks.append(" | ".join(trimmed))

        if not extracted_lines:
            extracted_lines = _try_extract_table_lines(rows)

    raw_text = "\n".join(text_blocks)
    structured: OcrExtractionResult | None = None
    if extracted_lines:
        resolved_type = (
            doc_type_code.strip().upper()
            if doc_type_code and doc_type_code.strip().upper() != "AUTO"
            else "INVOICE"
        )
        structured = OcrExtractionResult(
            doc_type_code=resolved_type,
            header={},
            lines=extracted_lines,
            confidence_score=Decimal("0.92"),
            extraction_method="EXCEL_DIRECT",
            warnings=warnings,
        )

    return DirectExtractOutput(
        raw_text=raw_text,
        structured_result=structured,
        page_count=max(len(sheets), 1),
        warnings=warnings,
    )


def _try_extract_table_lines(rows: list[list[str]]) -> list[OcrLineDTO]:
    header_idx = -1
    col_map: dict[str, int] = {}
    for idx, row in enumerate(rows):
        candidate = _match_table_header_row(row)
        has_item = "item_name" in candidate or "item_code" in candidate
        has_measure = any(k in candidate for k in ("qty", "unit_price", "line_amount"))
        if has_item and has_measure and len(candidate) >= 2:
            header_idx = idx
            col_map = candidate
            break

    if header_idx < 0:
        return []

    lines: list[OcrLineDTO] = []
    for row in rows[header_idx + 1 :]:
        first_norm = _strip_accents(" ".join(row[:2]))
        if any(kw in first_norm for kw in ("tong cong", "cong tien", "subtotal", "grand total", "thue gtgt")):
            break

        def _get(col: str, current_row: list[str] = row) -> str | None:
            pos = col_map.get(col)
            if pos is None or pos >= len(current_row):
                return None
            val = current_row[pos].strip()
            return val if val else None

        item_code = _get("item_code")
        item_name = _get("item_name")
        qty = _safe_dec(_get("qty"))
        unit_price = _safe_dec(_get("unit_price"))
        line_amount = _safe_dec(_get("line_amount"))
        if not item_name and not item_code:
            continue
        if qty is None and unit_price is None and line_amount is None:
            continue

        discount = _safe_dec(_get("discount"))
        lines.append(
            OcrLineDTO(
                line_no=len(lines) + 1,
                item_code=item_code,
                item_name=item_name,
                unit=_get("unit"),
                qty=qty,
                unit_price=unit_price,
                discount=discount if discount is not None else Decimal("0"),
                tax_rate=_safe_dec(_get("tax_rate")),
                line_amount=line_amount,
                confidence_score=Decimal("0.95"),
            )
        )
    return lines


# --- DOCX ----------------------------------------------------------------


def _extract_docx(file_path: Path) -> DirectExtractOutput:
    document = docx.Document(str(file_path))
    blocks: list[str] = []

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, document)
            text = para.text.strip()
            if text:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, document)
            for row in tbl.rows:
                cells = [" ".join(cell.text.split()) for cell in row.cells]
                if any(cells):
                    blocks.append(" | ".join(cells))

    return DirectExtractOutput(
        raw_text="\n".join(blocks),
        structured_result=None,
        page_count=1,
        warnings=[],
    )


# --- PDF_TEXT ------------------------------------------------------------


def _extract_pdf_text(file_path: Path) -> DirectExtractOutput:
    warnings: list[str] = []
    page_texts: list[str] = []

    with pymupdf.open(file_path) as mupdf_doc:  # type: ignore[no-untyped-call]
        page_count = len(mupdf_doc)
        for idx in range(page_count):
            raw = mupdf_doc[idx].get_text("text")
            page_texts.append(raw.strip() if isinstance(raw, str) else "")

    # Dùng pdfplumber để trích bảng rõ ràng hơn nếu có
    try:
        with pdfplumber.open(file_path) as plumber_pdf:
            for idx, page in enumerate(plumber_pdf.pages):
                if idx >= len(page_texts):
                    break
                tables = page.extract_tables() or []
                table_lines: list[str] = []
                for tbl in tables:
                    for row in tbl:
                        if not row:
                            continue
                        cleaned = [" ".join((cell or "").split()) for cell in row]
                        if any(cleaned):
                            table_lines.append(" | ".join(cleaned))
                if table_lines:
                    page_texts[idx] = f"{page_texts[idx]}\n\n" + "\n".join(table_lines)
    except Exception as exc:
        warnings.append(f"Không trích được bảng phụ từ pdfplumber: {exc}")

    combined = "\n\n".join(t for t in page_texts if t)
    return DirectExtractOutput(
        raw_text=combined,
        structured_result=None,
        page_count=page_count,
        warnings=warnings,
    )
