"""Unit test cho Pydantic OCR schemas (Decimal, DTO) và Prompt Engine đa chứng từ (Task 128)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.engine.ocr_prompt import (
    build_doc_type_json_schema,
    build_ocr_prompt,
    build_self_correction_prompt,
    strip_schema_descriptions,
)
from app.schemas.ocr import (
    DEFAULT_OCR_DOC_TYPES,
    OcrDocTypeCreateDTO,
    OcrLineDTO,
    OcrProviderCreateDTO,
    OllamaExtensionConfig,
    parse_decimal_opt,
)


class TestDecimalParsingAndSchemas:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("1.234.567,89", Decimal("1234567.89")),
            ("1,234,567.89", Decimal("1234567.89")),
            ("1.234.567", Decimal("1234567")),
            ("250,000 VND", Decimal("250000")),
            ("10%", Decimal("10")),
            ("—", None),
            ("", None),
            (None, None),
        ],
    )
    def test_parse_decimal_opt_vn_en_formats(self, raw: object, expected: Decimal | None) -> None:
        assert parse_decimal_opt(raw) == expected

    def test_line_dto_uses_decimal_and_preserves_leading_zero_code(self) -> None:
        line = OcrLineDTO.model_validate(
            {
                "line_no": 1,
                "item_code": "00123",
                "item_name": "Giấy A4",
                "qty": "10",
                "unit_price": "75.000",
                "line_amount": "750.000",
            }
        )
        assert line.item_code == "00123"
        assert isinstance(line.qty, Decimal) and line.qty == Decimal("10")
        assert isinstance(line.unit_price, Decimal) and line.unit_price == Decimal("75.000")

    def test_doc_type_code_validation(self) -> None:
        dto = OcrDocTypeCreateDTO(code="contract_vn", name="Hợp đồng mua bán")
        assert dto.code == "CONTRACT_VN"
        with pytest.raises(ValidationError):
            OcrDocTypeCreateDTO(code="123-bad!", name="Invalid")

    def test_provider_create_dto_supports_ollama_local(self) -> None:
        dto = OcrProviderCreateDTO(
            code="ollama_qwen",
            name="Ollama Qwen 2.5 Local",
            provider_type="OLLAMA_LOCAL",
            base_url="http://127.0.0.1:11434",
            model_name="qwen2.5:7b",
            allow_private_net=True,
        )
        assert dto.code == "OLLAMA_QWEN"
        assert dto.provider_type == "OLLAMA_LOCAL"

    def test_default_doc_types_seed_complete(self) -> None:
        codes = {item["code"] for item in DEFAULT_OCR_DOC_TYPES}
        assert codes == {"INVOICE", "PO", "SO", "DO"}


class TestOcrPromptEngine:
    def test_build_json_schema_from_doc_type(self) -> None:
        inv = next(d for d in DEFAULT_OCR_DOC_TYPES if d["code"] == "INVOICE")
        schema = build_doc_type_json_schema("INVOICE", inv["header_schema"], inv["line_schema"])
        assert schema["properties"]["doc_type_code"]["enum"] == ["INVOICE"]
        assert "doc_no" in schema["properties"]["header"]["properties"]
        assert "total_amount" in schema["properties"]["header"]["required"]
        assert "item_name" in schema["properties"]["lines"]["items"]["properties"]

    def test_build_ocr_prompt_includes_partner_hints_and_ollama_extension(self) -> None:
        po = next(d for d in DEFAULT_OCR_DOC_TYPES if d["code"] == "PO")
        built = build_ocr_prompt(
            doc_type_code="PO",
            doc_type_name=po["name"],
            header_schema=po["header_schema"],
            line_schema=po["line_schema"],
            prompt_addendum=po["prompt_addendum"],
            partner_hints=[
                {
                    "partner_key": "0100109106",
                    "partner_name": "Công ty ABC",
                    "hint_text": "Số PO nằm ở góc trên bên phải sau chữ Order#",
                    "few_shot_json": {"doc_no": "PO-2026-001"},
                }
            ],
            raw_text="PURCHASE ORDER\nOrder#: PO-2026-001\nTotal: 1500000",
            exec_mode="TEXT_ONLY",
            ollama_extension=OllamaExtensionConfig(primary_text_model="qwen2.5:7b", num_ctx=16384),
        )
        assert "0100109106" in built.system_prompt
        assert "[DANH SÁCH TRƯỜNG ĐỘNG THEO CẤU HÌNH LOẠI CHỨNG TỪ]" in built.system_prompt
        assert "PO-2026-001" in built.user_prompt
        assert built.ollama_request_options["model"] == "qwen2.5:7b"
        assert built.ollama_request_options["options"]["num_ctx"] == 16384
        assert built.ollama_request_options["local_privacy_mode"] is True

    def test_build_ocr_prompt_vision_mode_selects_qwen_vl(self) -> None:
        do = next(d for d in DEFAULT_OCR_DOC_TYPES if d["code"] == "DO")
        built = build_ocr_prompt(
            doc_type_code="DO",
            doc_type_name=do["name"],
            header_schema=do["header_schema"],
            line_schema=do["line_schema"],
            exec_mode="VISION",
        )
        assert built.exec_mode == "VISION"
        assert built.ollama_request_options["model"] == "qwen2.5vl:7b"
        assert "trang ảnh chứng từ" in built.user_prompt

    def test_build_self_correction_prompt_lists_errors(self) -> None:
        prompt = build_self_correction_prompt(
            previous_result={"doc_type_code": "INVOICE", "header": {"total_amount": "100"}, "lines": []},
            validation_errors=["Tổng tiền thanh toán lệch 50 so với tiền hàng + thuế"],
            doc_type_code="INVOICE",
        )
        assert "INVOICE" in prompt
        assert "lệch 50" in prompt

    def test_compact_prompt_and_strip_schema_descriptions_reduce_ollama_payload(self) -> None:
        inv = next(d for d in DEFAULT_OCR_DOC_TYPES if d["code"] == "INVOICE")
        extra_hdr = [*inv["header_schema"], {"name": "custom_contract_no", "label": "Số hợp đồng", "data_type": "string"}]
        built = build_ocr_prompt(
            doc_type_code="INVOICE",
            doc_type_name=inv["name"],
            header_schema=extra_hdr,
            line_schema=inv["line_schema"],
            prompt_addendum=inv["prompt_addendum"],
            raw_text="HOA DON GTGT So: 00001589",
        )
        assert built.compact_system_prompt
        assert len(built.compact_system_prompt) < len(built.system_prompt) * 0.4
        assert "custom_contract_no" in built.compact_system_prompt
        assert "doc_no" in built.compact_system_prompt

        stripped = strip_schema_descriptions(built.json_schema)
        assert "description" not in str(stripped)
        assert "custom_contract_no" in stripped["properties"]["header"]["properties"]
        assert stripped["properties"]["doc_type_code"]["enum"] == ["INVOICE"]
