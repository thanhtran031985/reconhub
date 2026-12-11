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
    field_codes = {f["code"] for f in summary["fields"]}
    assert "BRANCH_NAME" in field_codes
    assert "TX_DATE" in field_codes
    assert "SECRET_COST" not in field_codes
    assert len(summary["measures"]) == 1
    assert summary["measures"][0]["code"] == "TOTAL_AMOUNT"

    # Phương án B: ghim field cụ thể (không bao gồm SECRET_COST kể cả nếu cố tình truyền)
    pinned = summarize_semantic_model_for_ai(_sample_bundle(), allowed_field_codes=["BRANCH_NAME", "SECRET_COST"])
    assert pinned["selection_mode"] == "pinned"
    assert [f["code"] for f in pinned["fields"]] == ["BRANCH_NAME"]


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
    assert plan.chart_spec.chart_type == "table"
    assert len(plan.trace_steps) == 2
    assert "FACT_SALES" in plan.sql_explanation
    assert len(client.calls) == 1

    # Khi người dùng nêu rõ biểu đồ cột & LLM bỏ qua limit -> dùng limit=10000 và chart_type='bar'
    payload_no_limit = {
        "intent": {"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"},
        "chart_spec": {"chart_type": "bar", "title": "Biểu đồ cột", "x_field": "BRANCH_NAME", "y_fields": ["TOTAL_AMOUNT"]},
        "summary": "Biểu đồ cột tổng doanh thu.",
    }
    client2 = _FakeOllamaClient([json.dumps(payload_no_limit, ensure_ascii=False)])
    plan2 = plan_question_with_ollama(
        client2,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Vẽ biểu đồ cột tổng doanh thu theo chi nhánh",
        bundle=_sample_bundle(),
    )
    assert plan2.chart_spec.chart_type == "bar"
    assert plan2.intent["limit"] == 10000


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
    assert any(st.get("status") == "RETRY" for st in plan.trace_steps)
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


def test_sanitize_preserves_and_maps_date_filter_never_drops_silently() -> None:
    payload = {
        "intent": {
            "dimensions": [{"field_id": 12, "date_part": "DAY"}],
            "measures": [{"field_id": 14, "aggregation": "SUM"}],
            "filters": [{"field_id": 12, "operator": "=DATE", "value": ["2026-12-01", "2026-12-01"]}],
            "visual_type": "KPI",
        },
        "chart_spec": {
            "chart_type": "kpi",
            "title": "Doanh thu 01/12/2026",
            "y_fields": [{"field_id": 14, "aggregation": "SUM"}],
        },
        "summary": "Tổng doanh thu ngày 01/12/2026.",
    }
    client = _FakeOllamaClient([json.dumps(payload)])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu ngày 1/12/2026?",
        bundle=_sample_bundle(),
    )
    assert len(plan.intent["filters"]) == 1
    assert plan.intent["filters"][0]["operator"] == "BETWEEN"
    assert plan.intent["filters"][0]["value"] == ["2026-12-01", "2026-12-01"]
    assert plan.chart_spec.y_fields == ["AMOUNT"]

    # Operator lạ không thể map -> KHÔNG âm thầm bỏ filter, phải báo lỗi/retry
    bad_op_payload = {
        "intent": {
            "dimensions": [],
            "measures": [{"field_id": 14, "aggregation": "SUM"}],
            "filters": [{"field_id": 12, "operator": "UNKNOWN_OP", "value": "x"}],
            "visual_type": "KPI",
        },
        "chart_spec": {"chart_type": "kpi", "title": "Bad op"},
        "summary": "Bad",
    }
    bad_client = _FakeOllamaClient([json.dumps(bad_op_payload)])
    with pytest.raises(ServiceError):
        plan_question_with_ollama(
            bad_client,  # type: ignore[arg-type]
            model_name="qwen2.5:7b",
            question="Test bad op",
            bundle=_sample_bundle(),
            max_corrections=0,
        )
