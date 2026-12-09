"""Prompt Engine đa chứng từ cho OCR Document Studio (Task 128).

Sinh JSON Schema động theo cấu hình ``RECON_OCR_DOC_TYPE``, dựng bộ prompt chuẩn
gồm 4 khối:
1. ``system_prompt`` — vai trò trích xuất chứng từ kế toán/thương mại chuẩn xác, không bịa số.
2. ``partner_hints_block`` — quy tắc riêng theo nhà cung cấp / khách hàng + few-shot JSON.
3. ``input_payload_block`` — text bảo toàn bố cục (layout-preserved) hoặc chỉ dẫn ảnh (VISION).
4. ``ollama_extension_block`` — cấu hình mở rộng sẵn sàng cho Ollama Local (Task 129:
   ``qwen2.5:7b`` / ``qwen2.5:3b`` làm text-layout primary, ``qwen2.5vl:7b`` làm vision fallback,
   chế độ ``local_privacy_mode``, ``temperature=0``, ``num_ctx``, ``keep_alive``).

Hàm thuần trong ``app/engine`` — không truy cập DB trực tiếp.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.schemas.ocr import OcrFieldSpec, OllamaExtensionConfig

_DATA_TYPE_TO_JSON_TYPE: dict[str, dict[str, Any]] = {
    "string": {"type": ["string", "null"]},
    "decimal": {"type": ["string", "number", "null"], "description": "Số thập phân dạng chuỗi chuẩn không có dấu phân cách hàng nghìn (vd: 1250000.50)."},
    "date": {"type": ["string", "null"], "description": "Ngày chuẩn ISO YYYY-MM-DD."},
    "integer": {"type": ["integer", "null"]},
    "boolean": {"type": ["boolean", "null"]},
}


@dataclass(frozen=True)
class BuiltOcrPrompt:
    """Bộ prompt đã lắp ráp hoàn chỉnh cho LLM hoặc hiển thị trên UI Prompt Preview."""

    doc_type_code: str
    doc_type_name: str
    exec_mode: str
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any]
    partner_hints_block: str
    ollama_extension: dict[str, Any]
    ollama_request_options: dict[str, Any]
    compact_system_prompt: str = ""


def strip_schema_descriptions(node: Any) -> Any:
    """Loại bỏ đệ quy ``description``/``title`` khỏi JSON Schema để Ollama/llama.cpp biên dịch grammar nhanh hơn."""
    if isinstance(node, dict):
        return {
            k: strip_schema_descriptions(v)
            for k, v in node.items()
            if k not in ("description", "title")
        }
    if isinstance(node, list):
        return [strip_schema_descriptions(item) for item in node]
    return node


def _normalize_field_specs(raw_fields: list[dict[str, Any]] | list[OcrFieldSpec]) -> list[OcrFieldSpec]:
    specs: list[OcrFieldSpec] = []
    for item in raw_fields:
        if isinstance(item, OcrFieldSpec):
            specs.append(item)
        elif isinstance(item, dict) and item.get("name"):
            specs.append(OcrFieldSpec.model_validate(item))
    return specs


def build_doc_type_json_schema(
    doc_type_code: str,
    header_schema: list[dict[str, Any]] | list[OcrFieldSpec],
    line_schema: list[dict[str, Any]] | list[OcrFieldSpec],
) -> dict[str, Any]:
    """Sinh JSON Schema (draft 2020-12 compatible) cho response có cấu trúc của LLM."""
    header_specs = _normalize_field_specs(header_schema)
    line_specs = _normalize_field_specs(line_schema)

    header_props: dict[str, Any] = {}
    header_required: list[str] = []
    for spec in header_specs:
        base = dict(_DATA_TYPE_TO_JSON_TYPE.get(spec.data_type, {"type": ["string", "null"]}))
        desc_parts = [spec.label]
        if spec.description:
            desc_parts.append(spec.description)
        if spec.aliases:
            desc_parts.append(f"Tên gọi khác: {', '.join(spec.aliases[:6])}")
        if base.get("description"):
            desc_parts.append(str(base["description"]))
        base["description"] = " — ".join(desc_parts)
        header_props[spec.name] = base
        if spec.required:
            header_required.append(spec.name)

    line_props: dict[str, Any] = {
        "line_no": {"type": ["integer", "null"], "description": "Số thứ tự dòng bắt đầu từ 1"},
    }
    line_required: list[str] = []
    for spec in line_specs:
        base = dict(_DATA_TYPE_TO_JSON_TYPE.get(spec.data_type, {"type": ["string", "null"]}))
        desc_parts = [spec.label]
        if spec.description:
            desc_parts.append(spec.description)
        if spec.aliases:
            desc_parts.append(f"Tên gọi khác: {', '.join(spec.aliases[:6])}")
        if base.get("description"):
            desc_parts.append(str(base["description"]))
        base["description"] = " — ".join(desc_parts)
        line_props[spec.name] = base
        if spec.required:
            line_required.append(spec.name)

    return {
        "title": f"ReconHubOcrExtraction_{doc_type_code.upper()}",
        "type": "object",
        "additionalProperties": False,
        "required": ["doc_type_code", "header", "lines"],
        "properties": {
            "doc_type_code": {
                "type": "string",
                "enum": [doc_type_code.upper()],
                "description": "Mã loại chứng từ đã cấu hình.",
            },
            "header": {
                "type": "object",
                "properties": header_props,
                "required": header_required,
                "additionalProperties": True,
            },
            "lines": {
                "type": "array",
                "description": "Danh sách đầy đủ tất cả dòng hàng hóa/dịch vụ theo thứ tự trên chứng từ.",
                "items": {
                    "type": "object",
                    "properties": line_props,
                    "required": line_required,
                    "additionalProperties": True,
                },
            },
            "confidence_score": {
                "type": ["number", "string", "null"],
                "description": "Điểm tự tin tổng thể từ 0.0 đến 1.0.",
            },
            "warnings": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Cảnh báo nếu có trường mờ, thiếu hoặc nghi ngờ sai số.",
            },
        },
    }


def build_partner_hints_block(partner_hints: list[dict[str, Any]] | None) -> str:
    """Biên dịch danh sách Partner Hint thành khối hướng dẫn ngắn gọn cho prompt."""
    if not partner_hints:
        return ""
    lines: list[str] = ["[QUY TẮC RIÊNG THEO ĐỐI TÁC / NHÀ CUNG CẤP]"]
    for idx, hint in enumerate(partner_hints, start=1):
        partner_key = str(hint.get("partner_key") or "").strip()
        partner_name = str(hint.get("partner_name") or "").strip()
        hint_text = str(hint.get("hint_text") or "").strip()
        if not hint_text:
            continue
        label = f"{partner_key} ({partner_name})" if partner_name else partner_key
        lines.append(f"{idx}. Đối tác {label}: {hint_text}")
        few_shot = hint.get("few_shot_json")
        if few_shot:
            snippet = json.dumps(few_shot, ensure_ascii=False)
            if len(snippet) > 1200:
                snippet = snippet[:1200] + "..."
            lines.append(f"   Ví dụ chuẩn hóa: {snippet}")
    return "\n".join(lines) if len(lines) > 1 else ""


def build_ollama_extension_payload(
    ollama_extension: dict[str, Any] | OllamaExtensionConfig | None,
    exec_mode: str = "TEXT_ONLY",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Chuẩn hóa khối cấu hình mở rộng Ollama Local (Task 129) và options mẫu."""
    cfg = (
        ollama_extension
        if isinstance(ollama_extension, OllamaExtensionConfig)
        else OllamaExtensionConfig.model_validate(ollama_extension or {})
    )
    normalized = cfg.model_dump(mode="json")
    selected_model = cfg.vision_fallback_model if exec_mode == "VISION" else cfg.primary_text_model
    request_options: dict[str, Any] = {
        "model": selected_model,
        "fallback_lightweight_model": cfg.lightweight_text_model,
        "vision_fallback_model": cfg.vision_fallback_model,
        "strategy": cfg.strategy,
        "local_privacy_mode": cfg.local_privacy_mode,
        "keep_alive": cfg.keep_alive,
        "stream": False,
        "format": "json_schema",
        "options": {
            "temperature": float(cfg.temperature),
            "num_ctx": cfg.num_ctx,
        },
        "max_self_correction_rounds": cfg.max_self_correction_rounds,
    }
    return normalized, request_options


def build_ocr_prompt(
    *,
    doc_type_code: str,
    doc_type_name: str,
    header_schema: list[dict[str, Any]] | list[OcrFieldSpec],
    line_schema: list[dict[str, Any]] | list[OcrFieldSpec],
    prompt_addendum: str | None = None,
    partner_hints: list[dict[str, Any]] | None = None,
    raw_text: str | None = None,
    exec_mode: str = "TEXT_ONLY",
    ollama_extension: dict[str, Any] | OllamaExtensionConfig | None = None,
) -> BuiltOcrPrompt:
    """Lắp ráp bộ prompt chuẩn đa chứng từ (dùng chung cho mọi LLM Provider & Ollama)."""
    code = doc_type_code.strip().upper()
    mode = "VISION" if str(exec_mode).upper() == "VISION" else "TEXT_ONLY"
    json_schema = build_doc_type_json_schema(code, header_schema, line_schema)
    hints_block = build_partner_hints_block(partner_hints)
    ollama_cfg, ollama_opts = build_ollama_extension_payload(ollama_extension, exec_mode=mode)

    system_lines = [
        "Bạn là hệ thống trích xuất dữ liệu chứng từ kế toán và thương mại (OCR Document Studio của ReconHub).",
        f"Loại chứng từ mục tiêu: {code} — {doc_type_name}.",
        "Quy tắc bắt buộc:",
        "- Trả về DUY NHẤT 1 đối tượng JSON hợp lệ khớp chính xác JSON Schema bên dưới, không thêm markdown fence hay lời giải thích ngoài JSON.",
        "- Không bao giờ bịa đặt hoặc tự suy diễn số liệu không có trên chứng từ; trường nào không thấy để null.",
        "- Mọi số lượng, đơn giá, chiết khấu, tiền thuế, thành tiền phải chuẩn hóa thành số thập phân thuần (dùng dấu chấm cho phần thập phân, không có dấu phân cách hàng nghìn hay ký hiệu tiền tệ).",
        "- Mọi ngày tháng chuẩn hóa sang định dạng ISO YYYY-MM-DD.",
        "- Giữ nguyên đầy đủ tiếng Việt có dấu (UTF-8 NFC) từ chứng từ gốc, tuyệt đối không bỏ dấu tiếng Việt.",
        "- Giữ nguyên các số 0 ở đầu của mã hàng, số hóa đơn, mã số thuế, số chứng từ.",
        "- Trích xuất ĐẦY ĐỦ tất cả các dòng hàng hóa trên mọi trang, giữ đúng thứ tự line_no từ 1.",
    ]
    if prompt_addendum and prompt_addendum.strip():
        system_lines.append("")
        system_lines.append("[HƯỚNG DẪN BỔ SUNG THEO LOẠI CHỨNG TỪ]")
        system_lines.append(prompt_addendum.strip())

    if hints_block:
        system_lines.append("")
        system_lines.append(hints_block)

    header_specs = _normalize_field_specs(header_schema)
    line_specs = _normalize_field_specs(line_schema)
    system_lines.append("")
    system_lines.append("[DANH SÁCH TRƯỜNG ĐỘNG THEO CẤU HÌNH LOẠI CHỨNG TỪ]")
    if header_specs:
        system_lines.append("Header:")
        for sp in header_specs:
            req_tag = "bắt buộc" if sp.required else "tùy chọn"
            alias_txt = f" | bí danh: {', '.join(sp.aliases[:6])}" if sp.aliases else ""
            system_lines.append(f"- {sp.name} ({sp.data_type}, {req_tag}): {sp.label}{alias_txt}")
    if line_specs:
        system_lines.append("Line Items:")
        for sp in line_specs:
            req_tag = "bắt buộc" if sp.required else "tùy chọn"
            alias_txt = f" | bí danh: {', '.join(sp.aliases[:6])}" if sp.aliases else ""
            system_lines.append(f"- {sp.name} ({sp.data_type}, {req_tag}): {sp.label}{alias_txt}")

    compact_lines = [
        f"Trích xuất chứng từ {code} ({doc_type_name}) thành DUY NHẤT 1 đối tượng JSON hợp lệ.",
        "Quy tắc: không bịa số liệu (thiếu để null); giữ nguyên đầy đủ dấu tiếng Việt có dấu (UTF-8); số tiền/số lượng dạng số thập phân thuần không dấu phân cách hàng nghìn; ngày YYYY-MM-DD; giữ số 0 đầu mã/MST/số chứng từ; đủ mọi dòng line_no từ 1.",
        f'Khung JSON: {{"doc_type_code":"{code}","header":{{...}},"lines":[{{"line_no":1,...}}],"confidence_score":0.95,"warnings":[]}}',
    ]
    if prompt_addendum and prompt_addendum.strip():
        compact_lines.append(f"Ghi chú loại chứng từ: {prompt_addendum.strip()}")
    if hints_block:
        compact_lines.append(hints_block)
    if header_specs:
        hdr_items = [
            f"{sp.name}({sp.data_type}{',*' if sp.required else ''}: {sp.label})"
            for sp in header_specs
        ]
        compact_lines.append("Header: " + "; ".join(hdr_items))
    if line_specs:
        ln_items = [
            f"{sp.name}({sp.data_type}{',*' if sp.required else ''}: {sp.label})"
            for sp in line_specs
        ]
        compact_lines.append("Lines: " + "; ".join(ln_items))
    compact_system_prompt = "\n".join(compact_lines)

    schema_str = json.dumps(json_schema, ensure_ascii=False, indent=2)
    system_lines.append("")
    system_lines.append("[JSON SCHEMA BẮT BUỘC]")
    system_lines.append(schema_str)

    system_prompt = "\n".join(system_lines)

    if mode == "VISION":
        user_parts = [
            f"Hãy đọc trực tiếp các trang ảnh chứng từ đính kèm và trích xuất dữ liệu cho loại chứng từ {code} ({doc_type_name}) theo đúng JSON Schema.",
        ]
        if raw_text and raw_text.strip():
            user_parts.append("")
            user_parts.append("[VĂN BẢN OCR THAM KHẢO BỔ TRỢ]")
            user_parts.append(raw_text.strip()[:24000])
        user_prompt = "\n".join(user_parts)
    else:
        payload_text = (raw_text or "").strip()
        if not payload_text:
            payload_text = "(Chưa có văn bản đầu vào — chế độ xem trước prompt)"
        user_prompt = (
            f"Hãy trích xuất dữ liệu chứng từ loại {code} ({doc_type_name}) từ nội dung bảo toàn bố cục bên dưới và trả về JSON khớp schema:\n\n"
            "[NỘI DUNG CHỨNG TỪ]\n"
            f"{payload_text[:32000]}"
        )

    return BuiltOcrPrompt(
        doc_type_code=code,
        doc_type_name=doc_type_name,
        exec_mode=mode,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        json_schema=json_schema,
        partner_hints_block=hints_block,
        ollama_extension=ollama_cfg,
        ollama_request_options=ollama_opts,
        compact_system_prompt=compact_system_prompt,
    )


def build_self_correction_prompt(
    *,
    previous_result: dict[str, Any],
    validation_errors: list[str],
    doc_type_code: str,
) -> str:
    """Dựng prompt vòng sửa sai (Self-Correction Loop — tối đa 1 vòng) khi hậu kiểm Decimal báo lỗi."""
    errors_bullet = "\n".join(f"- {err}" for err in validation_errors)
    prev_json = json.dumps(previous_result, ensure_ascii=False, indent=2)
    return (
        f"Kết quả JSON bạn vừa trích xuất cho chứng từ {doc_type_code.upper()} bị lỗi hậu kiểm toán học / nghiệp vụ sau:\n"
        f"{errors_bullet}\n\n"
        "Hãy rà soát lại dữ liệu gốc trên chứng từ, sửa chính xác các trường bị lệch hoặc thiếu "
        "(không bịa số nếu trên chứng từ thực sự không có) và trả về lại DUY NHẤT đối tượng JSON đầy đủ đã chỉnh sửa.\n\n"
        "[KẾT QUẢ JSON TRƯỚC ĐÓ]\n"
        f"{prev_json[:24000]}"
    )
