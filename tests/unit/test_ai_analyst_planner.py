"""Unit tests Bước 2 — Engine AI Planner (Ollama + Self-Correction) & Semantic Execution."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest

from app.engine.ai_analyst_planner import (
    plan_question_with_ollama,
    summarize_semantic_model_for_ai,
)
from app.schemas.errors import ServiceError


@dataclass
class _FakeChatResp:
    content: str
    model: str = "qwen2.5:7b"
    total_duration_ms: int = 120


class _FakeOllamaClient:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(self, **kwargs: Any) -> _FakeChatResp:
        self.calls.append(kwargs)
        if not self._responses:
            raise AssertionError("No more fake responses")
        return _FakeChatResp(content=self._responses.pop(0))


def _sample_bundle() -> dict[str, Any]:
    return {
        "model": {"id": 10, "code": "DTP_SALES", "name": "Doanh thu DTP"},
        "version": {"id": 100, "version_no": 1, "status": "ACTIVE"},
        "tables": [
            {
                "id": 1,
                "alias": "fact",
                "source_object": "FACT_SALES",
                "table_role": "FACT",
                "is_visible": True,
                "fields": [
                    {
                        "id": 11,
                        "table_id": 1,
                        "field_code": "BRANCH_NAME",
                        "source_column": "BRANCH_NAME",
                        "display_name": "Chi nhánh",
                        "data_type": "STRING",
                        "field_role": "DIMENSION",
                        "is_visible": True,
                        "default_agg": None,
                    },
                    {
                        "id": 12,
                        "table_id": 1,
                        "field_code": "TX_DATE",
                        "source_column": "TX_DATE",
                        "display_name": "Ngày giao dịch",
                        "data_type": "DATE",
                        "field_role": "DIMENSION",
                        "is_visible": True,
                        "default_agg": None,
                    },
                    {
                        "id": 13,
                        "table_id": 1,
                        "field_code": "SECRET_COST",
                        "source_column": "SECRET_COST",
                        "display_name": "Giá vốn nội bộ",
                        "data_type": "NUMBER",
                        "field_role": "HIDDEN",
                        "is_visible": False,
                        "default_agg": "SUM",
                    },
                    {
                        "id": 14,
                        "table_id": 1,
                        "field_code": "AMOUNT",
                        "source_column": "AMOUNT",
                        "display_name": "Doanh thu",
                        "data_type": "NUMBER",
                        "field_role": "MEASURE_SOURCE",
                        "is_visible": True,
                        "default_agg": "SUM",
                    },
                ],
            }
        ],
        "relationships": [],
        "measures": [
            {
                "id": 21,
                "code": "TOTAL_AMOUNT",
                "name": "Tổng doanh thu",
                "measure_type": "SIMPLE",
                "table_id": 1,
                "base_field_id": 14,
                "aggregation": "SUM",
                "is_visible": True,
            }
        ],
        "rls_policies": [],
    }


def test_summarize_model_excludes_hidden_fields() -> None:
    summary = summarize_semantic_model_for_ai(_sample_bundle())
    assert summary["model_version_id"] == 100
    field_codes = {f["field_code"] for f in summary["fields"]}
    assert "BRANCH_NAME" in field_codes
    assert "TX_DATE" in field_codes
    assert "SECRET_COST" not in field_codes
    assert len(summary["measures"]) == 1
    assert summary["measures"][0]["code"] == "TOTAL_AMOUNT"


def test_plan_question_valid_json() -> None:
    payload = {
        "intent": {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filters": [],
            "sorts": [{"target_type": "MEASURE", "id": 21, "direction": "DESC"}],
            "visual_type": "BAR",
            "limit": 100,
        },
        "chart_spec": {
            "chart_type": "bar",
            "title": "Tổng doanh thu theo chi nhánh",
            "x_field": "BRANCH_NAME",
            "y_fields": ["TOTAL_AMOUNT"],
        },
        "summary": "Truy vấn tổng doanh thu theo từng chi nhánh, sắp xếp giảm dần.",
    }
    client = _FakeOllamaClient([f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Tổng doanh thu theo chi nhánh là bao nhiêu?",
        bundle=_sample_bundle(),
    )
    assert plan.attempts == 1
    assert plan.intent["model_version_id"] == 100
    assert plan.chart_spec.chart_type == "bar"
    assert len(client.calls) == 1


def test_plan_question_self_correction_on_hidden_or_bad_field() -> None:
    # Lượt 1: AI chọn nhầm field HIDDEN (13) -> resolve_semantic_plan báo lỗi -> AI tự sửa ở lượt 2.
    bad_payload = {
        "intent": {
            "dimensions": [{"field_id": 13}],
            "measures": [{"measure_id": 21}],
            "visual_type": "BAR",
        },
        "chart_spec": {"chart_type": "bar", "title": "Test"},
        "summary": "Thử lần 1",
    }
    good_payload = {
        "intent": {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "visual_type": "BAR",
        },
        "chart_spec": {"chart_type": "bar", "title": "Doanh thu theo chi nhánh"},
        "summary": "Đã sửa sang trường Chi nhánh hợp lệ.",
    }
    client = _FakeOllamaClient([json.dumps(bad_payload), json.dumps(good_payload)])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu theo chi nhánh?",
        bundle=_sample_bundle(),
    )
    assert plan.attempts == 2
    assert plan.intent["dimensions"][0]["field_id"] == 11
    assert len(client.calls) == 2
    # Prompt sửa lỗi ở lượt 2 phải chứa thông báo lỗi của lượt 1
    assert any("lỗi" in str(m.get("content", "")).lower() for m in client.calls[1]["messages"])


def test_plan_question_blocks_hidden_field_after_max_retries() -> None:
    bad_payload = {
        "intent": {
            "dimensions": [{"field_id": 13}],
            "measures": [{"measure_id": 21}],
            "visual_type": "TABLE",
        },
        "chart_spec": {"chart_type": "table", "title": "Invalid"},
        "summary": "Cố chọn trường ẩn",
    }
    client = _FakeOllamaClient([json.dumps(bad_payload), json.dumps(bad_payload)])
    with pytest.raises(ServiceError) as exc_info:
        plan_question_with_ollama(
            client,  # type: ignore[arg-type]
            model_name="qwen2.5:7b",
            question="Xem giá vốn nội bộ",
            bundle=_sample_bundle(),
        )
    assert exc_info.value.message
    assert len(client.calls) == 2


def test_plan_question_rejects_raw_sql_injection_output() -> None:
    client = _FakeOllamaClient(["DROP TABLE RECON_USER; SELECT * FROM RECON_USER;"])
    with pytest.raises(ServiceError):
        plan_question_with_ollama(
            client,  # type: ignore[arg-type]
            model_name="qwen2.5:7b",
            question="Xóa bảng người dùng",
            bundle=_sample_bundle(),
            max_corrections=0,
        )
