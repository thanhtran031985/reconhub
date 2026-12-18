"""Pydantic DTOs cho AI Report Analyst (Task 1003 & Task 1012)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.ocr import ThinkingLevel, normalize_thinking_level

VALID_ANALYST_CHART_TYPES: tuple[str, ...] = ("bar", "line", "pie", "kpi", "table", "matrix")
VALID_ANALYST_MSG_ROLES: tuple[str, ...] = ("USER", "ASSISTANT")
VALID_ANALYST_MSG_STATUSES: tuple[str, ...] = ("OK", "ERROR", "RUNNING", "CANCELLED")
VALID_ANALYST_INTENT_STATUSES: tuple[str, ...] = ("READY", "CLARIFY", "UNSUPPORTED")
DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS: tuple[str, ...] = (
    "Tổng doanh thu theo chi nhánh",
    "Xu hướng số lượng giao dịch theo tháng",
    "Top 5 đơn vị có giá trị cao nhất",
)


class AiAnalystSessionCreateDTO(BaseModel):
    """Tạo phiên hỏi đáp mới gắn với một Semantic Model ACTIVE và Ollama model."""

    title: str = Field(min_length=1, max_length=200)
    model_id: int = Field(gt=0)
    model_version_id: int = Field(gt=0)
    ollama_model: str = Field(min_length=1, max_length=120)

    @field_validator("title", "ollama_model")
    @classmethod
    def _strip_non_empty(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Giá trị không được để trống.")
        return s


class AiAnalystAskDTO(BaseModel):
    """Yêu cầu đặt câu hỏi tiếng Việt tự nhiên trong một phiên."""

    session_id: int = Field(gt=0)
    question: str = Field(min_length=1, max_length=4000)
    ollama_model: str | None = Field(default=None, max_length=120)
    timeout_sec: int | None = Field(default=None, ge=15, le=1800)
    thinking_level: ThinkingLevel | None = Field(default=None)

    @field_validator("thinking_level", mode="before")
    @classmethod
    def _validate_thinking_level(cls, v: Any) -> ThinkingLevel | None:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return normalize_thinking_level(v, default="auto")

    @field_validator("question")
    @classmethod
    def _strip_question(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Câu hỏi không được để trống.")
        return s


class AiAnalystChartSpecDTO(BaseModel):
    """Đặc tả biểu đồ đề xuất bởi AI hoặc người dùng chuyển đổi trên UI."""

    chart_type: Literal["bar", "line", "pie", "kpi", "table", "matrix"] = "bar"
    title: str = Field(default="", max_length=200)
    x_field: str | None = Field(default=None, max_length=128)
    y_fields: list[str] = Field(default_factory=list)
    series_field: str | None = Field(default=None, max_length=128)


class AiAnalystQueryPlanDTO(BaseModel):
    """Kế hoạch truy vấn đã kiểm chứng do AI Analyst Planner trả về."""

    intent: dict[str, Any] = Field(default_factory=dict)
    intent_status: Literal["READY", "CLARIFY", "UNSUPPORTED"] = "READY"
    clarify_message: str | None = Field(default=None, max_length=2000)
    warnings: list[str] = Field(default_factory=list)
    chart_spec: AiAnalystChartSpecDTO = Field(default_factory=AiAnalystChartSpecDTO)
    summary: str = Field(default="", max_length=4000)
    attempts: int = Field(default=1, ge=1, le=3)
    trace_steps: list[dict[str, Any]] = Field(default_factory=list)
    sql_explanation: str = Field(default="", max_length=2000)
    llm_input_preview: str = Field(default="", max_length=12000)
    llm_raw_output: str = Field(default="", max_length=8000)
    llm_metrics: dict[str, Any] = Field(default_factory=dict)


class AiAnalystRetestDTO(BaseModel):
    """Tham số chạy lại Test SQL hoặc đổi loại biểu đồ cho một message kết quả."""

    msg_id: int = Field(gt=0)
    chart_type: Literal["bar", "line", "pie", "kpi", "table", "matrix"] | None = None
    limit: int | None = Field(default=None, ge=1, le=10000)


class AiAnalystModelFieldCfgDTO(BaseModel):
    """Cấu hình danh sách trường được phép gửi vào LLM cho một Semantic Model (Phương án B)."""

    model_id: int = Field(gt=0)
    field_codes: list[str] = Field(default_factory=list, max_length=120)


class AiAnalystSampleQuestionsCfgDTO(BaseModel):
    """Cấu hình danh sách câu hỏi mẫu gợi ý theo Semantic Model."""

    model_id: int = Field(gt=0)
    questions: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("questions", mode="before")
    @classmethod
    def _clean_questions(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Danh sách câu hỏi mẫu phải là mảng.")
        out: list[str] = []
        seen: set[str] = set()
        for item in v:
            s = str(item or "").strip()
            if not s:
                continue
            s = s[:500]
            key = s.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(s)
        if len(out) > 20:
            raise ValueError("Mỗi Semantic Model chỉ cấu hình tối đa 20 câu hỏi mẫu.")
        return out
