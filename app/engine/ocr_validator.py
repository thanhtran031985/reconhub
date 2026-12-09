"""Bộ hậu kiểm toán học & nghiệp vụ bằng Decimal cho OCR Document Studio (Task 128).

Tuyệt đối không dùng float cho mọi phép tính số lượng, đơn giá, chiết khấu,
tiền trước thuế, thuế GTGT và tổng thanh toán.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from app.schemas.ocr import (
    DEFAULT_OCR_DOC_TYPES,
    OcrExtractionResult,
    OcrValidationRules,
    parse_decimal_opt,
)

_TAX_CODE_RE = re.compile(r"^\d{10}(?:-\d{3})?$")
_DEFAULT_RULES_BY_CODE: dict[str, OcrValidationRules] = {
    str(spec["code"]).upper(): OcrValidationRules.model_validate(spec.get("validation_rules", {}))
    for spec in DEFAULT_OCR_DOC_TYPES
}


@dataclass(frozen=True)
class OcrValidationReport:
    """Kết quả hậu kiểm chứng từ sau bước trích xuất."""

    is_valid: bool
    review_status: Literal["AUTO_OK", "NEEDS_REVIEW"]
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    flagged_line_nos: set[int] = field(default_factory=set)


def _resolve_rules(
    doc_type_code: str,
    rules: OcrValidationRules | dict[str, Any] | None,
) -> OcrValidationRules:
    if isinstance(rules, OcrValidationRules):
        return rules
    if isinstance(rules, dict):
        return OcrValidationRules.model_validate(rules)
    return _DEFAULT_RULES_BY_CODE.get(doc_type_code.strip().upper(), OcrValidationRules())


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _safe_decimal(value: Any) -> Decimal | None:
    try:
        return parse_decimal_opt(value)
    except ValueError:
        return None


def validate_ocr_extraction(
    result: OcrExtractionResult,
    rules: OcrValidationRules | dict[str, Any] | None = None,
) -> OcrValidationReport:
    """Hậu kiểm kết quả trích xuất OCR bằng số học Decimal thuần.

    Kiểm tra các trường bắt buộc, phương trình từng dòng hàng, tổng tiền hàng,
    tổng thanh toán (tiền hàng + thuế), tổng số lượng và định dạng MST.
    """
    resolved = _resolve_rules(result.doc_type_code, rules)
    errors: list[str] = []
    warnings: list[str] = []
    flagged_line_nos: set[int] = set()
    tolerance: Decimal = resolved.tolerance

    # 1. Kiểm tra trường bắt buộc trên Header
    for field_name in resolved.required_header_fields:
        if _is_missing(result.header.get(field_name)):
            errors.append(f"Thiếu trường bắt buộc trên header: {field_name}.")

    # 2. Kiểm tra trường bắt buộc trên từng dòng hàng hóa
    if resolved.required_line_fields and not result.lines:
        errors.append("Chứng từ không có dòng hàng hóa nào để kiểm tra.")
    else:
        for line in result.lines:
            for field_name in resolved.required_line_fields:
                value = getattr(line, field_name, None)
                if value is None and field_name in line.extra:
                    value = line.extra.get(field_name)
                if _is_missing(value):
                    errors.append(f"Dòng {line.line_no} thiếu trường bắt buộc: {field_name}.")
                    flagged_line_nos.add(line.line_no)

    # 3. Kiểm tra toán học từng dòng: qty * unit_price - discount == line_amount
    if resolved.check_line_math:
        for line in result.lines:
            if line.qty is not None and line.unit_price is not None and line.line_amount is not None:
                discount = line.discount if line.discount is not None else Decimal("0")
                expected = line.qty * line.unit_price - discount
                diff = abs(expected - line.line_amount)
                if diff > tolerance:
                    errors.append(
                        f"Dòng {line.line_no} lệch thành tiền: "
                        f"tính toán {expected} khác {line.line_amount} (chênh {diff})."
                    )
                    flagged_line_nos.add(line.line_no)

    # 4. Kiểm tra tổng thành tiền dòng == subtotal_amount
    if resolved.check_subtotal_sum:
        subtotal = _safe_decimal(result.header.get("subtotal_amount"))
        line_amounts = [ln.line_amount for ln in result.lines if ln.line_amount is not None]
        if subtotal is not None and line_amounts:
            sum_lines = sum(line_amounts, Decimal("0"))
            diff = abs(sum_lines - subtotal)
            if diff > tolerance:
                errors.append(
                    f"Tổng thành tiền các dòng ({sum_lines}) lệch tiền trước thuế ({subtotal}), chênh {diff}."
                )

    # 5. Kiểm tra subtotal_amount + tax_amount == total_amount
    if resolved.check_grand_total:
        subtotal = _safe_decimal(result.header.get("subtotal_amount"))
        tax_amount = _safe_decimal(result.header.get("tax_amount"))
        total_amount = _safe_decimal(result.header.get("total_amount"))
        if subtotal is not None and tax_amount is not None and total_amount is not None:
            expected_total = subtotal + tax_amount
            diff = abs(expected_total - total_amount)
            if diff > tolerance:
                errors.append(
                    f"Tổng tiền thanh toán ({total_amount}) lệch tiền hàng + thuế ({expected_total}), chênh {diff}."
                )

    # 6. Kiểm tra tổng số lượng các dòng == total_qty
    if resolved.check_qty_sum:
        total_qty = _safe_decimal(result.header.get("total_qty"))
        line_qtys = [ln.qty for ln in result.lines if ln.qty is not None]
        if total_qty is not None and line_qtys:
            sum_qty = sum(line_qtys, Decimal("0"))
            diff = abs(sum_qty - total_qty)
            if diff > tolerance:
                errors.append(f"Tổng số lượng các dòng ({sum_qty}) lệch tổng số lượng ({total_qty}), chênh {diff}.")

    # 7. Kiểm tra định dạng mã số thuế (10 chữ số hoặc 10 chữ số-3 chữ số)
    if resolved.check_tax_code_format:
        for key, raw_val in result.header.items():
            if not key.endswith("tax_code") or _is_missing(raw_val):
                continue
            tax_str = str(raw_val).strip()
            if not _TAX_CODE_RE.match(tax_str):
                errors.append(
                    f"Mã số thuế ({key}={tax_str!r}) sai định dạng (cần 10 chữ số hoặc dạng 10 chữ số-3 chữ số)."
                )

    is_valid = len(errors) == 0
    review_status: Literal["AUTO_OK", "NEEDS_REVIEW"] = "AUTO_OK" if is_valid else "NEEDS_REVIEW"
    return OcrValidationReport(
        is_valid=is_valid,
        review_status=review_status,
        errors=errors,
        warnings=warnings,
        flagged_line_nos=flagged_line_nos,
    )
