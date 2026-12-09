"""Bộ định tuyến nguồn tệp đầu vào cho OCR Document Studio (Task 128).

Nhận diện loại nguồn (XML, EXCEL, DOCX, IMAGE, PDF_TEXT, PDF_SCAN) và kiểm tra
phần mở rộng hợp lệ trước khi đưa vào parser trực tiếp hoặc pipeline RapidOCR.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from app.schemas.ocr import ALLOWED_OCR_EXTENSIONS, OcrSourceKind

_EXCEL_EXTENSIONS: frozenset[str] = frozenset({".xlsx", ".xls", ".csv"})
_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".tiff", ".tif", ".webp"})
_PDF_TEXT_MIN_CHARS = 40
_PDF_PROBE_MAX_PAGES = 3


def validate_file_extension(filename: str) -> str:
    """Kiểm tra phần mở rộng tệp có nằm trong danh sách cho phép hay không.

    Trả về hậu tố viết thường (ví dụ ``".pdf"``). Ném ``ValueError`` với mã
    ``OCR_FILE_UNSUPPORTED`` nếu không hợp lệ.
    """
    suffix = Path(filename).suffix.lower().strip()
    if not suffix or suffix not in ALLOWED_OCR_EXTENSIONS:
        allowed_display = ", ".join(sorted(ALLOWED_OCR_EXTENSIONS))
        raise ValueError(
            f"OCR_FILE_UNSUPPORTED: Định dạng tệp {suffix or '(không có đuôi)'} không được hỗ trợ. "
            f"Chấp nhận: {allowed_display}."
        )
    return suffix


def detect_source_kind(file_path: Path) -> OcrSourceKind:
    """Xác định loại nguồn dữ liệu của tệp chứng từ.

    Với tệp PDF, kiểm tra lớp text của tối đa 3 trang đầu bằng ``pymupdf``:
    nếu có từ 40 ký tự thực trở lên thì phân loại ``PDF_TEXT``, ngược lại ``PDF_SCAN``.
    """
    suffix = validate_file_extension(file_path.name)

    if suffix == ".xml":
        return "XML"
    if suffix in _EXCEL_EXTENSIONS:
        return "EXCEL"
    if suffix == ".docx":
        return "DOCX"
    if suffix in _IMAGE_EXTENSIONS:
        return "IMAGE"
    if suffix == ".pdf":
        return _detect_pdf_kind(file_path)

    raise ValueError(f"OCR_FILE_UNSUPPORTED: Định dạng tệp {suffix} không được hỗ trợ.")


def _detect_pdf_kind(file_path: Path) -> OcrSourceKind:
    """Phân biệt PDF có lớp văn bản (PDF_TEXT) và PDF ảnh quét (PDF_SCAN)."""
    text_chars = 0
    with pymupdf.open(file_path) as doc:  # type: ignore[no-untyped-call]
        pages_to_check = min(len(doc), _PDF_PROBE_MAX_PAGES)
        for idx in range(pages_to_check):
            raw = doc[idx].get_text("text")
            if isinstance(raw, str):
                text_chars += len("".join(raw.split()))
            if text_chars >= _PDF_TEXT_MIN_CHARS:
                return "PDF_TEXT"
    return "PDF_SCAN"
