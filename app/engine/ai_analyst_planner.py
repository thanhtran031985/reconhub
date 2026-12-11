"""AI Analyst Planner (Task 1003 Bước 2).

Chuyển câu hỏi tiếng Việt tự nhiên thành ``SemanticQueryIntent`` +
``AiAnalystChartSpecDTO`` thông qua ``OllamaRuntimeClient`` (Local-First),
tuyệt đối không sinh hoặc chạy Raw SQL từ LLM. Mọi kế hoạch đều đi qua
``resolve_semantic_plan`` (và tối đa 1 lượt self-correction khi sai tên
trường/toán tử).
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import ValidationError

from app.engine.ollama_client import OllamaClientError, OllamaRuntimeClient
from app.engine.semantic_planner import resolve_semantic_plan
from app.schemas.ai_analyst import VALID_ANALYST_CHART_TYPES, AiAnalystChartSpecDTO, AiAnalystQueryPlanDTO
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_query import (
    AGGREGATIONS,
    DATE_PARTS,
    FILTER_OPERATORS,
    RELATIVE_DATE_VALUES,
    SemanticQueryIntent,
)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_MAX_HISTORY_TURNS = 6


def summarize_semantic_model_for_ai(bundle: dict[str, Any]) -> dict[str, Any]:
    """Rút gọn metadata Semantic Model ACTIVE cho prompt LLM, loại bỏ hoàn toàn trường HIDDEN."""
    model = bundle.get("model") or {}
    version = bundle.get("version") or {}
    fields_out: list[dict[str, Any]] = []
    for table in bundle.get("tables") or []:
        if table.get("is_visible") is False:
            continue
        table_label = str(table.get("display_name") or table.get("alias") or table.get("source_object") or "")
        for f in table.get("fields") or []:
            role = str(f.get("field_role") or "").upper()
            if role == "HIDDEN" or f.get("is_visible") is False:
                continue
            fields_out.append(
                {
                    "field_id": int(f["id"]),
                    "field_code": str(f.get("field_code") or ""),
                    "label": str(f.get("display_name") or f.get("field_code") or ""),
                    "table": table_label,
                    "data_type": str(f.get("data_type") or "STRING").upper(),
                    "role": role,
                    "default_agg": f.get("default_agg"),
                }
            )

    measures_out: list[dict[str, Any]] = []
    for m in bundle.get("measures") or []:
        if m.get("is_visible") is False:
            continue
        measures_out.append(
            {
                "measure_id": int(m["id"]),
                "code": str(m.get("code") or ""),
                "label": str(m.get("name") or m.get("code") or ""),
                "aggregation": m.get("aggregation"),
            }
        )

    return {
        "model_name": str(model.get("name") or model.get("code") or ""),
        "model_version_id": int(version.get("id") or 0),
        "fields": fields_out,
        "measures": measures_out,
        "allowed_operators": list(FILTER_OPERATORS),
        "allowed_date_parts": list(DATE_PARTS),
        "allowed_aggregations": list(AGGREGATIONS),
        "allowed_relative_dates": list(RELATIVE_DATE_VALUES),
        "allowed_chart_types": list(VALID_ANALYST_CHART_TYPES),
    }


def _parse_ollama_json(raw_text: str) -> dict[str, Any]:
    """Trích xuất JSON object từ phản hồi của Ollama (hỗ trợ bỏ code fence)."""
    text = (raw_text or "").strip()
    if not text:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Ollama trả về nội dung rỗng.")

    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Phản hồi của AI không đúng định dạng JSON SemanticQueryIntent.",
            ) from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Không thể phân tích JSON từ AI: {exc}",
            ) from exc

    if not isinstance(parsed, dict) or not isinstance(parsed.get("intent"), dict):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "JSON trả về thiếu khối 'intent' hợp lệ.",
        )
    return parsed


def _build_system_prompt(model_summary: dict[str, Any]) -> str:
    """Dựng system prompt hướng dẫn Ollama sinh SemanticQueryIntent JSON chuẩn."""
    schema_hint = {
        "intent": {
            "dimensions": [{"field_id": 1, "date_part": "MONTH (tùy chọn cho DATE/DATETIME)"}],
            "measures": [{"measure_id": 1}, {"field_id": 2, "aggregation": "SUM"}],
            "filters": [{"field_id": 1, "operator": "=", "value": "HN"}],
            "sorts": [{"target_type": "MEASURE", "id": 1, "direction": "DESC"}],
            "visual_type": "BAR | LINE | PIE | KPI | TABLE",
            "limit": 500,
        },
        "chart_spec": {
            "chart_type": "bar | line | pie | kpi | table",
            "title": "Tiêu đề ngắn tiếng Việt",
            "x_field": "field_code của dimension đầu tiên",
            "y_fields": ["code của measure"],
        },
        "summary": "Giải thích ngắn gọn bằng tiếng Việt (1-2 câu) truy vấn đang làm gì.",
    }
    return (
        "Bạn là Trợ lý AI Phân tích Dữ liệu (AI Report Analyst) cho ReconHub.\n"
        "NHIỆM VỤ: Chuyển câu hỏi tiếng Việt thành JSON gồm 3 khóa: 'intent', 'chart_spec', 'summary'.\n"
        "QUY TẮC BẮT BUỘC:\n"
        "1. TUYỆT ĐỐI KHÔNG sinh câu lệnh SQL thô. Chỉ dùng field_id và measure_id có trong Metadata bên dưới.\n"
        "2. Nếu câu hỏi hỏi về chỉ số/tổng hợp, chọn ít nhất 1 measure hoặc 1 dimension.\n"
        "3. Nếu có lọc thời gian tương đối, dùng operator 'RELATIVE_DATE' với value thuộc allowed_relative_dates.\n"
        "4. Chỉ trả về đúng 1 JSON object hợp lệ, không giải thích ngoài JSON.\n\n"
        f"Metadata Semantic Model:\n{json.dumps(model_summary, ensure_ascii=False)}\n\n"
        f"Khuôn JSON đầu ra:\n{json.dumps(schema_hint, ensure_ascii=False)}"
    )


def _normalize_chart_spec(raw_spec: Any, intent: SemanticQueryIntent) -> AiAnalystChartSpecDTO:
    spec_dict = dict(raw_spec) if isinstance(raw_spec, dict) else {}
    ctype = str(spec_dict.get("chart_type") or intent.visual_type or "table").strip().lower()
    if ctype not in VALID_ANALYST_CHART_TYPES:
        ctype = "table"
    y_fields = spec_dict.get("y_fields")
    if not isinstance(y_fields, list):
        y_fields = []
    return AiAnalystChartSpecDTO(
        chart_type=ctype,  # type: ignore[arg-type]
        title=str(spec_dict.get("title") or "")[:200],
        x_field=str(spec_dict["x_field"])[:128] if spec_dict.get("x_field") else None,
        y_fields=[str(y)[:128] for y in y_fields if y],
        series_field=str(spec_dict["series_field"])[:128] if spec_dict.get("series_field") else None,
    )


def plan_question_with_ollama(
    client: OllamaRuntimeClient,
    *,
    model_name: str,
    question: str,
    bundle: dict[str, Any],
    history: list[dict[str, str]] | None = None,
    max_corrections: int = 1,
) -> AiAnalystQueryPlanDTO:
    """Sinh SemanticQueryIntent từ câu hỏi tiếng Việt qua Ollama, kèm tối đa 1 lượt tự sửa."""
    clean_question = (question or "").strip()
    if not clean_question:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Câu hỏi không được để trống.")

    version = bundle.get("version") or {}
    version_id = int(version.get("id") or 0)
    if version_id <= 0 or str(version.get("status") or "").upper() != "ACTIVE":
        raise ServiceError(
            ErrorCode.MODEL_VERSION_LOCKED,
            "Chỉ Semantic Model ở trạng thái ACTIVE mới dùng được với AI Analyst.",
        )

    model_summary = summarize_semantic_model_for_ai(bundle)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _build_system_prompt(model_summary)},
    ]
    for item in (history or [])[-_MAX_HISTORY_TURNS:]:
        role = str(item.get("role") or "user").lower()
        if role not in ("user", "assistant"):
            role = "user"
        content = str(item.get("content") or "").strip()
        if content:
            messages.append({"role": role, "content": content[:1500]})
    messages.append({"role": "user", "content": clean_question})

    last_err: ServiceError | None = None
    total_attempts = max(1, 1 + max(0, int(max_corrections)))
    for attempt in range(1, total_attempts + 1):
        try:
            resp = client.chat(
                model=model_name,
                messages=messages,
                format_schema="json",
                options={"temperature": 0.1},
            )
        except OllamaClientError as exc:
            raise ServiceError(exc.code, exc.message, exc.details) from exc

        raw_content = resp.content
        try:
            parsed = _parse_ollama_json(raw_content)
            intent_raw = dict(parsed["intent"])
            # Ép buộc model_version_id theo đúng bundle đang chọn ở server
            intent_raw["model_version_id"] = version_id
            intent = SemanticQueryIntent.model_validate(intent_raw)
            resolve_semantic_plan(intent, bundle)
            chart_spec = _normalize_chart_spec(parsed.get("chart_spec"), intent)
            summary = str(parsed.get("summary") or "").strip()[:4000]
            return AiAnalystQueryPlanDTO(
                intent=intent.model_dump(mode="json"),
                chart_spec=chart_spec,
                summary=summary,
                attempts=attempt,
            )
        except ValidationError as exc:
            err_msg = f"Lỗi cấu trúc SemanticQueryIntent: {exc.errors()[0].get('msg', str(exc))}"
            last_err = ServiceError(ErrorCode.VALIDATION_ERROR, err_msg)
        except ServiceError as exc:
            last_err = exc

        if attempt < total_attempts:
            messages.append({"role": "assistant", "content": raw_content[:2000]})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"JSON vừa tạo bị lỗi kiểm chứng: {last_err.message}. "
                        "Hãy sửa lại đúng field_id / measure_id / operator có trong Metadata và trả về JSON hợp lệ."
                    ),
                }
            )

    assert last_err is not None
    raise last_err
