"""Unit tests cho toàn bộ tầng OCR Engine Offline (Task 128).

Bao phủ:
- ocr_router: nhận diện 6 nguồn (XML, PDF_TEXT, PDF_SCAN, IMAGE, EXCEL, DOCX) và chặn đuôi lạ.
- ocr_parsers: XML TT78/TT32, chặn XXE, Excel/CSV giữ số 0 ở đầu, DOCX có bảng, PDF_TEXT.
- ocr_vision: RapidOCR ONNX chạy CPU thật trên ảnh PNG tổng hợp và PDF scan.
- ocr_rule_extractor: nhận diện & trích xuất 4 loại mặc định (INVOICE, PO, SO, DO) + loại custom.
- ocr_validator: hậu kiểm Decimal (AUTO_OK vs NEEDS_REVIEW + flagged_line_nos).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import cv2
import docx
import numpy as np
import openpyxl
import pymupdf
import pytest

from app.engine.ocr_parsers import extract_direct_content
from app.engine.ocr_router import detect_source_kind, validate_file_extension
from app.engine.ocr_rule_extractor import detect_doc_type_from_text, extract_by_rules
from app.engine.ocr_validator import validate_ocr_extraction
from app.engine.ocr_vision import run_vision_ocr
from app.schemas.ocr import OcrExtractionResult, OcrLineDTO, OcrValidationRules

_SAMPLE_TT78_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HDon>
  <DLHDon>
    <TTChung>
      <KHMSHDon>1</KHMSHDon>
      <KHHDon>C25TAA</KHHDon>
      <SHDon>00001234</SHDon>
      <NLap>2025-03-15</NLap>
      <DVTTe>VND</DVTTe>
      <TTKhac>
        <TTin>
          <TTruong>Số PO</TTruong>
          <DLieu>PO-2025-0088</DLieu>
        </TTin>
      </TTKhac>
    </TTChung>
    <NDHDon>
      <NBan>
        <Ten>CÔNG TY TNHH THIẾT BỊ ALPHA</Ten>
        <MST>0100109106</MST>
      </NBan>
      <NMua>
        <Ten>CÔNG TY CỔ PHẦN BETA</Ten>
        <MST>0312345678-001</MST>
      </NMua>
      <DSHHDVu>
        <HHDVu>
          <STT>1</STT>
          <MHHDVu>00123</MHHDVu>
          <THHDVu>Máy in mã vạch công nghiệp</THHDVu>
          <DVTinh>Cái</DVTinh>
          <SLuong>2</SLuong>
          <DGia>5000000</DGia>
          <STCKhau>0</STCKhau>
          <TSuat>10%</TSuat>
          <ThTien>10000000</ThTien>
        </HHDVu>
        <HHDVu>
          <STT>2</STT>
          <MHHDVu>00456</MHHDVu>
          <THHDVu>Cuộn tem nhiệt 100x150</THHDVu>
          <DVTinh>Cuộn</DVTinh>
          <SLuong>10</SLuong>
          <DGia>120000</DGia>
          <STCKhau>200000</STCKhau>
          <TSuat>10%</TSuat>
          <ThTien>1000000</ThTien>
        </HHDVu>
      </DSHHDVu>
      <TToan>
        <TgTCThue>11000000</TgTCThue>
        <TgTThue>1100000</TgTThue>
        <TgTTTBSo>12100000</TgTTTBSo>
      </TToan>
    </NDHDon>
  </DLHDon>
</HDon>
"""


def _make_synthetic_png(path: Path, lines: list[str]) -> Path:
    """Vẽ ảnh PNG chữ đen sắc nét trên nền trắng bằng OpenCV."""
    height = max(240, 80 + len(lines) * 55)
    width = 1100
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    y = 65
    for text in lines:
        cv2.putText(
            img,
            text,
            (40, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.05,
            (0, 0, 0),
            2,
            cv2.LINE_AA,
        )
        y += 55
    ok, buf = cv2.imencode(".png", img)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _make_text_pdf(path: Path, text: str) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text, fontsize=11)
    doc.save(path)
    doc.close()
    return path


def _make_scan_pdf(path: Path, png_path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=400)
    page.insert_image(pymupdf.Rect(20, 20, 575, 280), filename=str(png_path))
    doc.save(path)
    doc.close()
    return path


# --- 1. Router tests -----------------------------------------------------


def test_router_detects_all_six_source_kinds_and_rejects_unsupported(tmp_path: Path) -> None:
    xml_file = tmp_path / "invoice.xml"
    xml_file.write_text(_SAMPLE_TT78_XML, encoding="utf-8")

    csv_file = tmp_path / "sheet.csv"
    csv_file.write_text("col1,col2\n00123,10\n", encoding="utf-8")

    docx_file = tmp_path / "po.docx"
    d = docx.Document()
    d.add_paragraph("ĐƠN MUA HÀNG")
    d.save(str(docx_file))

    png_file = _make_synthetic_png(tmp_path / "scan.png", ["INVOICE NO: INV-001"])

    pdf_text_file = _make_text_pdf(
        tmp_path / "text.pdf",
        "HOA DON GIA TRI GIA TANG\nSo hoa don: 00012345\nNgay lap: 15/03/2025\nTong cong: 12.100.000 VND",
    )
    pdf_scan_file = _make_scan_pdf(tmp_path / "scan.pdf", png_file)

    assert detect_source_kind(xml_file) == "XML"
    assert detect_source_kind(csv_file) == "EXCEL"
    assert detect_source_kind(docx_file) == "DOCX"
    assert detect_source_kind(png_file) == "IMAGE"
    assert detect_source_kind(pdf_text_file) == "PDF_TEXT"
    assert detect_source_kind(pdf_scan_file) == "PDF_SCAN"

    assert validate_file_extension("REPORT.XLSX") == ".xlsx"
    with pytest.raises(ValueError, match="OCR_FILE_UNSUPPORTED"):
        validate_file_extension("payload.exe")
    with pytest.raises(ValueError, match="OCR_FILE_UNSUPPORTED"):
        detect_source_kind(tmp_path / "notes.txt")


# --- 2. XML TT78/TT32 & XXE protection tests -----------------------------


def test_xml_tt78_extracts_header_and_decimal_lines(tmp_path: Path) -> None:
    xml_file = tmp_path / "hd_tt78.xml"
    xml_file.write_text(_SAMPLE_TT78_XML, encoding="utf-8")

    out = extract_direct_content(xml_file, "XML")
    assert out.page_count == 1
    assert out.structured_result is not None

    res = out.structured_result
    assert res.doc_type_code == "INVOICE"
    assert res.extraction_method == "XML_DIRECT"
    assert res.confidence_score == Decimal("1.00")
    assert res.header["doc_no"] == "00001234"
    assert res.header["doc_series"] == "1C25TAA"
    assert res.header["doc_date"] == "2025-03-15"
    assert res.header["seller_tax_code"] == "0100109106"
    assert res.header["buyer_tax_code"] == "0312345678-001"
    assert res.header["po_no"] == "PO-2025-0088"
    assert res.header["subtotal_amount"] == Decimal("11000000")
    assert res.header["tax_amount"] == Decimal("1100000")
    assert res.header["total_amount"] == Decimal("12100000")

    assert len(res.lines) == 2
    assert res.lines[0].item_code == "00123"
    assert res.lines[0].qty == Decimal("2")
    assert res.lines[0].unit_price == Decimal("5000000")
    assert res.lines[0].line_amount == Decimal("10000000")
    assert res.lines[1].discount == Decimal("200000")
    assert res.lines[1].line_amount == Decimal("1000000")

    # Hậu kiểm XML TT78 chuẩn phải đạt AUTO_OK
    report = validate_ocr_extraction(res)
    assert report.is_valid is True
    assert report.review_status == "AUTO_OK"


def test_xml_xxe_payload_is_blocked(tmp_path: Path) -> None:
    xxe_payload = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        "<HDon><DLHDon><TTChung><SHDon>&xxe;</SHDon></TTChung></DLHDon></HDon>"
    )
    xml_file = tmp_path / "xxe.xml"
    xml_file.write_text(xxe_payload, encoding="utf-8")

    with pytest.raises(ValueError, match="OCR_XXE_BLOCKED"):
        extract_direct_content(xml_file, "XML")


# --- 3. Excel / CSV leading-zero preservation ----------------------------


def test_excel_and_csv_preserve_leading_zeros(tmp_path: Path) -> None:
    xlsx_file = tmp_path / "items.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["MST người bán", "0100109106"])
    ws.append(["Mã hàng", "Tên hàng", "ĐVT", "Số lượng", "Đơn giá", "Thành tiền"])
    ws.append(["00123", "Van công nghiệp", "Cái", 5, 200000, 1000000])
    wb.save(xlsx_file)
    wb.close()

    out_xlsx = extract_direct_content(xlsx_file, "EXCEL", doc_type_code="PO")
    assert "0100109106" in out_xlsx.raw_text
    assert "00123" in out_xlsx.raw_text
    assert out_xlsx.structured_result is not None
    assert out_xlsx.structured_result.lines[0].item_code == "00123"
    assert out_xlsx.structured_result.lines[0].qty == Decimal("5")
    assert out_xlsx.structured_result.lines[0].line_amount == Decimal("1000000")

    csv_file = tmp_path / "items.csv"
    csv_file.write_text(
        "MST người bán,0100109106\nMã hàng,Tên hàng,Số lượng,Đơn giá,Thành tiền\n00123,Bơm nước,3,500000,1500000\n",
        encoding="utf-8",
    )
    out_csv = extract_direct_content(csv_file, "EXCEL")
    assert "0100109106" in out_csv.raw_text
    assert "00123" in out_csv.raw_text
    assert out_csv.structured_result is not None
    assert out_csv.structured_result.lines[0].item_code == "00123"
    assert out_csv.structured_result.lines[0].line_amount == Decimal("1500000")


# --- 4. DOCX & PDF_TEXT parsers ------------------------------------------


def test_docx_po_table_extraction(tmp_path: Path) -> None:
    docx_file = tmp_path / "po_sample.docx"
    doc = docx.Document()
    doc.add_paragraph("ĐƠN MUA HÀNG (PURCHASE ORDER)")
    doc.add_paragraph("Số PO: PO-2025-0099")
    doc.add_paragraph("Ngày lập PO: 20/03/2025")
    doc.add_paragraph("Nhà cung cấp: Công ty TNHH Cơ Khí Minh Quang")
    doc.add_paragraph("Kho nhận hàng: Kho Bình Dương")

    tbl = doc.add_table(rows=3, cols=6)
    headers = ["STT", "Mã hàng", "Tên hàng", "ĐVT", "Số lượng", "Thành tiền"]
    for i, h in enumerate(headers):
        tbl.rows[0].cells[i].text = h
    row1 = ["1", "00911", "Thép tấm 5mm", "Tấm", "10", "5000000"]
    row2 = ["2", "00912", "Que hàn 3.2mm", "Hộp", "20", "1000000"]
    for i, val in enumerate(row1):
        tbl.rows[1].cells[i].text = val
    for i, val in enumerate(row2):
        tbl.rows[2].cells[i].text = val

    doc.add_paragraph("Tổng giá trị PO: 6.000.000")
    doc.save(str(docx_file))

    out = extract_direct_content(docx_file, "DOCX")
    assert "PO-2025-0099" in out.raw_text
    assert "00911" in out.raw_text

    parsed = extract_by_rules(out.raw_text, doc_type_code="AUTO")
    assert parsed.doc_type_code == "PO"
    assert parsed.header["doc_no"] == "PO-2025-0099"
    assert parsed.header["doc_date"] == "2025-03-20"
    assert parsed.header["vendor_name"] == "Công ty TNHH Cơ Khí Minh Quang"
    assert parsed.header["warehouse"] == "Kho Bình Dương"
    assert parsed.header["total_amount"] == Decimal("6000000")
    assert len(parsed.lines) == 2
    assert parsed.lines[0].item_code == "00911"
    assert parsed.lines[1].qty == Decimal("20")


def test_pdf_text_extraction(tmp_path: Path) -> None:
    pdf_file = _make_text_pdf(
        tmp_path / "invoice_text.pdf",
        "HOA DON GIA TRI GIA TANG\nSo hoa don: 00009876\nNgay hoa don: 10/04/2025\nTong cong tien thanh toan: 5.500.000",
    )
    out = extract_direct_content(pdf_file, "PDF_TEXT")
    assert out.page_count == 1
    assert "00009876" in out.raw_text
    assert "5.500.000" in out.raw_text


# --- 5. RapidOCR CPU ONNX real test --------------------------------------


def test_vision_ocr_runs_rapidocr_cpu_on_synthetic_png_and_scan_pdf(tmp_path: Path) -> None:
    png_file = _make_synthetic_png(
        tmp_path / "synthetic_invoice.png",
        [
            "INVOICE NO: INV-2025-0077",
            "DATE: 2025-03-18",
            "TOTAL AMOUNT: 1500000",
        ],
    )

    out = run_vision_ocr(png_file, "IMAGE", include_images_b64=True)
    assert out.page_count == 1
    assert out.raw_text.strip() != ""
    assert out.avg_confidence > Decimal("0")
    assert len(out.page_images_b64) == 1
    upper_text = out.raw_text.upper()
    assert "INV" in upper_text or "2025" in upper_text
    assert "1500000" in upper_text.replace(" ", "")

    pdf_scan = _make_scan_pdf(tmp_path / "synthetic_scan.pdf", png_file)
    out_pdf = run_vision_ocr(pdf_scan, "PDF_SCAN", include_images_b64=False)
    assert out_pdf.page_count == 1
    assert out_pdf.raw_text.strip() != ""
    assert out_pdf.page_images_b64 == []


# --- 6. Rule Extractor for 4 default doc types + 1 custom doc type -------


def test_rule_extractor_handles_invoice_po_so_do_and_custom() -> None:
    # 1. INVOICE
    inv_text = (
        "HÓA ĐƠN GIÁ TRỊ GIA TĂNG\n"
        "Ký hiệu: 1C25TAA | Số hóa đơn: 00005555\n"
        "Ngày 12 tháng 03 năm 2025\n"
        "Đơn vị bán hàng: Công ty TNHH Thương Mại Sao Mai\n"
        "MST người bán: 0100109106\n"
        "Đơn vị mua hàng: Công ty CP Đại Phát\n"
        "MST người mua: 0312345678\n"
        "STT | Mã hàng | Tên hàng hóa | ĐVT | Số lượng | Đơn giá | Thành tiền\n"
        "1 | SP01 | Giấy in A4 | Ram | 10 | 80000 | 800000\n"
        "Cộng tiền hàng: 800.000\n"
        "Tiền thuế GTGT: 80.000\n"
        "Tổng cộng tiền thanh toán: 880.000\n"
    )
    assert detect_doc_type_from_text(inv_text) == "INVOICE"
    res_inv = extract_by_rules(inv_text, "AUTO")
    assert res_inv.doc_type_code == "INVOICE"
    assert res_inv.header["doc_no"] == "00005555"
    assert res_inv.header["doc_series"] == "1C25TAA"
    assert res_inv.header["doc_date"] == "2025-03-12"
    assert res_inv.header["seller_tax_code"] == "0100109106"
    assert res_inv.header["subtotal_amount"] == Decimal("800000")
    assert res_inv.header["tax_amount"] == Decimal("80000")
    assert res_inv.header["total_amount"] == Decimal("880000")
    assert len(res_inv.lines) == 1
    assert validate_ocr_extraction(res_inv).review_status == "AUTO_OK"

    # 2. PO
    po_text = (
        "PURCHASE ORDER\n"
        "PO No: PO-2025-1001\n"
        "PO Date: 05/04/2025\n"
        "Vendor: ABC Industrial Co.\n"
        "Item Code | Description | Qty | Unit Price | Amount\n"
        "M001 | Steel Bolt | 100 | 5000 | 500000\n"
        "Total Amount: 500,000\n"
    )
    res_po = extract_by_rules(po_text, "AUTO")
    assert res_po.doc_type_code == "PO"
    assert res_po.header["doc_no"] == "PO-2025-1001"
    assert res_po.header["doc_date"] == "2025-04-05"
    assert res_po.header["vendor_name"] == "ABC Industrial Co."
    assert res_po.header["total_amount"] == Decimal("500000")
    assert len(res_po.lines) == 1

    # 3. SO
    so_text = (
        "ĐƠN BÁN HÀNG (SALES ORDER)\n"
        "Số SO: SO-2025-2002\n"
        "Ngày đơn hàng: 06/04/2025\n"
        "Khách hàng: Công ty TNHH Hải Âu\n"
        "PO khách hàng: CUST-PO-88\n"
        "Mã hàng | Tên hàng | Số lượng | Đơn giá | Thành tiền\n"
        "FG01 | Hộp carton 40x30 | 50 | 12000 | 600000\n"
        "Tổng thanh toán: 600.000\n"
    )
    res_so = extract_by_rules(so_text, "AUTO")
    assert res_so.doc_type_code == "SO"
    assert res_so.header["doc_no"] == "SO-2025-2002"
    assert res_so.header["customer_name"] == "Công ty TNHH Hải Âu"
    assert res_so.header["po_ref_no"] == "CUST-PO-88"
    assert res_so.header["total_amount"] == Decimal("600000")

    # 4. DO
    do_text = (
        "PHIẾU GIAO HÀNG\n"
        "Số phiếu: DO-2025-3003\n"
        "Ngày giao: 07/04/2025\n"
        "Số PO: PO-2025-1001\n"
        "Đơn vị nhận: Công ty TNHH Hải Âu\n"
        "Kho: Kho Tân Bình\n"
        "Biển số xe: 51C-123.45\n"
        "Mã hàng | Tên hàng | ĐVT | Số lượng | Số lô\n"
        "FG01 | Hộp carton 40x30 | Cái | 30 | LOT-A1\n"
        "FG02 | Băng keo trong | Cuộn | 20 | LOT-A2\n"
        "Tổng số lượng: 50\n"
    )
    res_do = extract_by_rules(do_text, "AUTO")
    assert res_do.doc_type_code == "DO"
    assert res_do.header["doc_no"] == "DO-2025-3003"
    assert res_do.header["ref_po_so_no"] == "PO-2025-1001"
    assert res_do.header["warehouse"] == "Kho Tân Bình"
    assert res_do.header["total_qty"] == Decimal("50")
    assert len(res_do.lines) == 2
    assert res_do.lines[0].extra.get("lot_no") == "LOT-A1"
    assert validate_ocr_extraction(res_do).review_status == "AUTO_OK"

    # 5. Custom doc type via doc_type_specs
    custom_specs: dict[str, dict[str, Any]] = {
        "CUSTOMS_DEC": {
            "code": "CUSTOMS_DEC",
            "header_schema": [
                {"name": "declaration_no", "label": "Số tờ khai", "data_type": "string", "aliases": ["so to khai"]},
                {"name": "declaration_date", "label": "Ngày đăng ký", "data_type": "date", "aliases": ["ngay dang ky"]},
                {"name": "customs_office", "label": "Chi cục hải quan", "data_type": "string", "aliases": ["chi cuc hai quan"]},
                {"name": "total_amount", "label": "Tổng trị giá", "data_type": "decimal", "aliases": ["tong tri gia"]},
            ],
            "line_schema": [
                {"name": "item_name", "label": "Mô tả hàng hóa", "data_type": "string", "aliases": ["mo ta hang hoa"]},
                {"name": "hs_code", "label": "Mã HS", "data_type": "string", "aliases": ["ma hs"]},
                {"name": "qty", "label": "Số lượng", "data_type": "decimal", "aliases": ["so luong"]},
                {"name": "line_amount", "label": "Trị giá", "data_type": "decimal", "aliases": ["tri gia"]},
            ],
        }
    }
    custom_text = (
        "TỜ KHAI HẢI QUAN NHẬP KHẨU\n"
        "Số tờ khai: 105432198760\n"
        "Ngày đăng ký: 18/04/2025\n"
        "Chi cục hải quan: Chi cục HQ Cửa khẩu Cảng Sài Gòn KV1\n"
        "Mô tả hàng hóa | Mã HS | Số lượng | Trị giá\n"
        "Cảm biến áp suất | 90262030 | 15 | 45000000\n"
        "Tổng trị giá: 45.000.000\n"
    )
    res_custom = extract_by_rules(custom_text, "CUSTOMS_DEC", doc_type_specs=custom_specs)
    assert res_custom.doc_type_code == "CUSTOMS_DEC"
    assert res_custom.header["declaration_no"] == "105432198760"
    assert res_custom.header["declaration_date"] == "2025-04-18"
    assert res_custom.header["customs_office"] == "Chi cục HQ Cửa khẩu Cảng Sài Gòn KV1"
    assert res_custom.header["total_amount"] == Decimal("45000000")
    assert len(res_custom.lines) == 1
    assert res_custom.lines[0].extra.get("hs_code") == "90262030"
    assert res_custom.lines[0].line_amount == Decimal("45000000")


# --- 7. Decimal Validator tests ------------------------------------------


def test_validator_auto_ok_and_needs_review_flags() -> None:
    good = OcrExtractionResult(
        doc_type_code="INVOICE",
        header={
            "doc_no": "0001234",
            "doc_date": "2025-03-15",
            "seller_tax_code": "0100109106",
            "subtotal_amount": Decimal("1000000"),
            "tax_amount": Decimal("100000"),
            "total_amount": Decimal("1100000"),
        },
        lines=[
            OcrLineDTO(
                line_no=1,
                item_name="Hàng A",
                qty=Decimal("2"),
                unit_price=Decimal("500000"),
                discount=Decimal("0"),
                line_amount=Decimal("1000000"),
            )
        ],
    )
    ok_report = validate_ocr_extraction(good)
    assert ok_report.is_valid is True
    assert ok_report.review_status == "AUTO_OK"
    assert ok_report.errors == []
    assert ok_report.flagged_line_nos == set()

    # Lệch toán học dòng 2, sai MST, thiếu doc_date, lệch grand total
    bad = OcrExtractionResult(
        doc_type_code="INVOICE",
        header={
            "doc_no": "0001235",
            "doc_date": "",
            "seller_tax_code": "12345",
            "subtotal_amount": Decimal("1500000"),
            "tax_amount": Decimal("150000"),
            "total_amount": Decimal("1700000"),
        },
        lines=[
            OcrLineDTO(
                line_no=1,
                item_name="Hàng A",
                qty=Decimal("2"),
                unit_price=Decimal("500000"),
                line_amount=Decimal("1000000"),
            ),
            OcrLineDTO(
                line_no=2,
                item_name="Hàng B",
                qty=Decimal("3"),
                unit_price=Decimal("200000"),
                line_amount=Decimal("500000"),  # lẽ ra 600000
            ),
        ],
    )
    bad_report = validate_ocr_extraction(bad)
    assert bad_report.is_valid is False
    assert bad_report.review_status == "NEEDS_REVIEW"
    assert 2 in bad_report.flagged_line_nos
    assert 1 not in bad_report.flagged_line_nos
    assert any("doc_date" in e for e in bad_report.errors)
    assert any("Mã số thuế" in e for e in bad_report.errors)
    assert any("Tổng tiền thanh toán" in e for e in bad_report.errors)

    # Kiểm tra check_qty_sum với sai số Decimal
    do_bad = OcrExtractionResult(
        doc_type_code="DO",
        header={
            "doc_no": "DO-01",
            "doc_date": "2025-03-15",
            "partner_name": "Kho A",
            "total_qty": Decimal("10.000"),
        },
        lines=[
            OcrLineDTO(line_no=1, item_name="Hàng X", qty=Decimal("4.500")),
            OcrLineDTO(line_no=2, item_name="Hàng Y", qty=Decimal("5.000")),
        ],
    )
    do_rules = OcrValidationRules(
        check_line_math=False,
        check_subtotal_sum=False,
        check_grand_total=False,
        check_qty_sum=True,
        tolerance=Decimal("0.001"),
        required_header_fields=["doc_no", "doc_date", "partner_name"],
        required_line_fields=["item_name", "qty"],
    )
    do_report = validate_ocr_extraction(do_bad, rules=do_rules)
    assert do_report.is_valid is False
    assert do_report.review_status == "NEEDS_REVIEW"
    assert any("Tổng số lượng" in e for e in do_report.errors)


def test_rule_extractor_prefers_pipe_table_skips_col_index_and_matches_spaceless() -> None:
    """Hóa đơn PDF có text rời của pymupdf phía trên, bảng có dấu '|' của pdfplumber phía dưới,
    dòng đánh số cột (1)|(2)|(3)|(7)=(5)x(6) và nhãn bị dính chữ không dấu."""
    pdf_like_text = (
        "HOA DON GIA TRI GIA TANG\n"
        "Kyhieu: 1C26TAA | Sohoadon: 00007788\n"
        "Ngaylap: 09/12/2026\n"
        "Donvibanhang: Cong ty TNHH Minh Phat\n"
        "Masothue: 0100109106\n"
        "Ten hang hoa, dich vu\n"
        "So luong\n"
        "Don gia\n"
        "Thanh tien\n"
        "\n"
        "STT | MaHang | TenHangHoa,DichVu | DVT | SoLuong | DonGia | ThanhTien\n"
        "(1) | (2) | (3) | (4) | (5) | (6) | (7) = (5) x (6)\n"
        "1 | 00101 | Giay in A4 Double A | Ram | 10 | 75.000 | 750.000\n"
        "2 | 00202 | Muc in laser HP 85A | Hop | 2 | 450.000 | 900.000\n"
        "Congtienhang: 1.650.000\n"
        "TienthueGTGT: 165.000\n"
        "Tongcongtienthanhtoan: 1.815.000\n"
    )
    res = extract_by_rules(pdf_like_text, "AUTO")
    assert res.doc_type_code == "INVOICE"
    assert res.header["doc_series"] == "1C26TAA"
    assert res.header["doc_no"] == "00007788"
    assert res.header["doc_date"] == "2026-12-09"
    assert res.header["seller_tax_code"] == "0100109106"
    assert res.header["subtotal_amount"] == Decimal("1650000")
    assert res.header["tax_amount"] == Decimal("165000")
    assert res.header["total_amount"] == Decimal("1815000")
    assert len(res.lines) == 2
    assert res.lines[0].item_code == "00101"
    assert res.lines[0].qty == Decimal("10")
    assert res.lines[0].line_amount == Decimal("750000")
    assert res.lines[1].item_code == "00202"
    assert res.lines[1].qty == Decimal("2")
    assert res.lines[1].line_amount == Decimal("900000")
    rep = validate_ocr_extraction(res)
    assert rep.is_valid and rep.review_status == "AUTO_OK"


def test_rule_extractor_fuzzy_matches_ocr_diacritic_noise_without_hardcoding() -> None:
    """Fuzzy matching tổng quát (SequenceMatcher) khớp nhãn bị nhiễu 1-2 ký tự do OCR tiếng Việt."""
    noisy_ocr_text = (
        "HOA DON GIA TRI GIA TANG | Kyhieu:1C26TAB\n"
        "(VAT INVOICE - BAN THE HIEN) | So h6a don:00001602\n"
        "Ngay lap: 09/12/2026\n"
        "Don vi ban hang: CONG TY CP SAO MAI\n"
        "Ma so thue: 0309876543\n"
        "Don vi mua hang: CONG TY CP RECONHUB\n"
        "MSTnguroimua: 0301234567\n"
        "STT | Ma hang | Ten hang hoa, dich vu | DVT | S6 luong | Don gia | Thanh tien\n"
        "1 | 00201 | Cap mang CAT6 | Soi | 15 | 80.000 | 1.200.000\n"
        "2 | 00305 | Switch 8 Port | Chiec | 2 | 650.000 | 1.300.000\n"
        "Cong tien hang: 2.500.000\n"
        "Tien thue GTGT (10%): 250.000\n"
        "Tong cong tien thanh toan: 2.750.000\n"
    )
    res = extract_by_rules(noisy_ocr_text, "AUTO")
    assert res.header["doc_no"] == "00001602"
    assert res.header["buyer_tax_code"] == "0301234567"
    assert len(res.lines) == 2
    assert res.lines[0].qty == Decimal("15")
    assert res.lines[1].qty == Decimal("2")
    assert validate_ocr_extraction(res).review_status == "AUTO_OK"


def test_vi_onnx_ctc_decode_preserves_vietnamese_nfc_and_auto_polarity() -> None:
    import numpy as np

    from app.engine.ocr_vision import _auto_polarity_rgb, _ctc_greedy_decode

    vocab = ["<blank>", "H", "ó", "a", " ", "đ", "ơ", "n"]
    # Chuỗi CTC lặp + blank: H, H, blank, ó, a, space, đ, ơ, ơ, n
    seq = [1, 1, 0, 2, 3, 4, 5, 6, 6, 7]
    lp = np.full((len(seq), len(vocab)), -10.0, dtype=np.float32)
    for t, idx in enumerate(seq):
        lp[t, idx] = -0.05
    text, score = _ctc_greedy_decode(lp, vocab)
    assert text == "Hóa đơn"
    assert score > 0.90

    # Chữ sáng trên nền tối -> auto-polarity đảo thành chữ tối nền sáng
    dark_bg = np.full((32, 80, 3), 20, dtype=np.uint8)
    dark_bg[10:22, 20:60, :] = 240
    inverted = _auto_polarity_rgb(dark_bg)
    assert int(inverted[0, 0, 0]) > 200
    assert int(inverted[16, 40, 0]) < 50


def test_rule_extractor_preserves_vietnamese_diacritics_with_merged_price_header() -> None:
    vi_text = (
        "HÓA ĐƠN GIÁ TRỊ GIA TĂNG | Ký hiệu: 1C26TAA\n"
        "Số hóa đơn: 00001589\n"
        "Ngày lập: 09/12/2026\n"
        "Đơn vị bán hàng: CÔNG TY TNHH THIẾT BỊ VĂN PHÒNG MINH PHÁT\n"
        "Mã số thuế: 0100109106\n"
        "STT Mã hàng | Tên hàng hóa, dịch vụ | ĐVT | Số lượng Đơn giá | Thành tiền\n"
        "1 | 00123 | Giấy in A4 Double A 80gsm | Ram | 20 | 75.000 | 1.500.000\n"
        "2 00456 | Mực in laser HP 85A chính hãng | Hộp | 3 | 450.000 | 1.350.000\n"
        "Cộng tiền hàng: 2.850.000\n"
        "Tiền thuế GTGT (10%): 285.000\n"
        "Tổng cộng tiền thanh toán: 3.135.000\n"
    )
    res = extract_by_rules(vi_text, "INVOICE")
    assert res.header["seller_name"] == "CÔNG TY TNHH THIẾT BỊ VĂN PHÒNG MINH PHÁT"
    assert len(res.lines) == 2
    assert res.lines[0].line_no == 1
    assert res.lines[0].item_code == "00123"
    assert res.lines[0].item_name == "Giấy in A4 Double A 80gsm"
    assert res.lines[0].unit == "Ram"
    assert res.lines[1].line_no == 2
    assert res.lines[1].item_code == "00456"
    assert res.lines[1].item_name == "Mực in laser HP 85A chính hãng"
    assert res.lines[1].unit == "Hộp"
    assert res.lines[1].qty == Decimal("3")
    assert res.lines[1].unit_price == Decimal("450000")
    assert res.lines[1].line_amount == Decimal("1350000")
    assert validate_ocr_extraction(res).review_status == "AUTO_OK"

    # Trường hợp dòng thiếu STT và bắt đầu thẳng bằng mã hàng có số 0 đầu ('00201') -> không nhầm là STT
    no_stt_text = (
        "HÓA ĐƠN GIÁ TRỊ GIA TĂNG | Số hóa đơn: 00001602 | Ngày lập: 09/12/2026 | MST: 0309876543\n"
        "STT Mã hàng | Tên hàng hóa, dịch vụ | ĐVT | Số lượng Đơn giá | Thành tiền\n"
        "00201 | Cáp mạng CAT6 AMP bấm sẵn 5m | Sợi | 15 | 80.000 | 1.200.000\n"
        "Cộng tiền hàng: 1.200.000\n"
        "Tiền thuế GTGT: 120.000\n"
        "Tổng cộng tiền thanh toán: 1.320.000\n"
    )
    res_no_stt = extract_by_rules(no_stt_text, "INVOICE")
    assert len(res_no_stt.lines) == 1
    assert res_no_stt.lines[0].item_code == "00201"
    assert res_no_stt.lines[0].item_name == "Cáp mạng CAT6 AMP bấm sẵn 5m"
    assert res_no_stt.lines[0].unit == "Sợi"
    assert res_no_stt.lines[0].qty == Decimal("15")
    assert res_no_stt.lines[0].unit_price == Decimal("80000")
    assert res_no_stt.lines[0].line_amount == Decimal("1200000")
