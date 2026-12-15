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
    assert plan.chart_spec.chart_type == "bar"
    assert len(plan.trace_steps) == 2
    assert "FACT_SALES" in plan.sql_explanation
    assert len(client.calls) == 1

    # Khi người dùng nêu rõ biểu đồ cột & LLM bỏ qua limit -> dùng limit=10000 và chart_type='bar'
    payload_no_limit = {
        "intent": {"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"},
        "chart_spec": {
            "chart_type": "bar",
            "title": "Biểu đồ cột",
            "x_field": "BRANCH_NAME",
            "y_fields": ["TOTAL_AMOUNT"],
        },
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
            max_corrections=1,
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


def test_sanitize_normalizes_llm_sort_field_id_and_display_chart_labels() -> None:
    payload = {
        "intent": {
            "dimensions": [{"field_id": 11, "date_part": "DAY"}, {"field_id": 12, "date_part": "DAY"}],
            "measures": [{"field_id": 14, "aggregation": "SUM"}],
            "filters": [
                {"field_id": 11, "operator": "IN", "value": "HN"},
                {"field_id": 12, "operator": "BETWEEN", "value": ["2026-10-10", "2026-10-10"]},
            ],
            "sorts": [{"field_id": 14, "direction": "DESC"}],
            "visual_type": "TABLE",
            "limit": 10,
        },
        "chart_spec": {
            "chart_type": "table",
            "title": "Top 10",
            "x_field": "Ngày giao dịch",
            "y_fields": ["Doanh thu"],
        },
        "summary": "Liệt kê 10 giao dịch cao nhất.",
    }
    client = _FakeOllamaClient([json.dumps(payload, ensure_ascii=False)])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="liệt kê 10 giao dịch cao nhất ngày 10/10/2026",
        bundle=_sample_bundle(),
    )
    assert plan.attempts == 1
    assert plan.intent["dimensions"][0]["date_part"] is None
    assert plan.intent["dimensions"][1]["date_part"] == "DAY"
    assert plan.intent["filters"][0]["value"] == ["HN"]
    assert plan.intent["sorts"] == [{"target_type": "MEASURE", "id": 14, "alias": None, "direction": "DESC"}]
    assert plan.chart_spec.x_field == "TX_DATE"
    assert plan.chart_spec.y_fields == ["AMOUNT"]


def test_sanitize_dedups_redundant_dim_and_disambiguates_aliases() -> None:
    # TC04: 2 ad-hoc measures trên cùng 1 field #14 + sort không có alias -> tự gán alias duy nhất & sort alias
    payload_multi_m = {
        "intent": {
            "dimensions": [],
            "measures": [
                {"field_id": 14, "aggregation": "AVG"},
                {"field_id": 14, "aggregation": "MAX"},
            ],
            "sorts": [{"target_type": "MEASURE", "id": 14, "direction": "DESC"}],
            "visual_type": "KPI",
        },
        "chart_spec": {"chart_type": "kpi", "title": "AVG vs MAX"},
        "summary": "AVG và MAX",
    }
    p1 = plan_question_with_ollama(
        _FakeOllamaClient([json.dumps(payload_multi_m)]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Giá trị trung bình và cao nhất?",
        bundle=_sample_bundle(),
    )
    assert p1.intent["measures"][0]["alias"] is None
    assert p1.intent["measures"][1]["alias"] == "MAX_AMOUNT"
    assert p1.intent["sorts"] == []

    # TC10/TC13: dim trùng field với measure hoặc đưa nhầm NUMBER vào dim -> tự xử lý không trùng tên cột
    payload_dup_dim = {
        "intent": {
            "dimensions": [{"field_id": 11}, {"field_id": 14}],
            "measures": [{"field_id": 14, "aggregation": "SUM"}],
            "visual_type": "TABLE",
        },
        "chart_spec": {"chart_type": "table", "title": "Doanh thu"},
        "summary": "Doanh thu",
    }
    p2 = plan_question_with_ollama(
        _FakeOllamaClient([json.dumps(payload_dup_dim)]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu theo chi nhánh?",
        bundle=_sample_bundle(),
    )
    assert [d["field_id"] for d in p2.intent["dimensions"]] == [11]

    # Same STRING field in both dim and COUNT(field) -> measure tự đổi alias COUNT_BRANCH_NAME
    payload_same_str = {
        "intent": {
            "dimensions": [{"field_id": 11}],
            "measures": [{"field_id": 11, "aggregation": "COUNT"}],
            "visual_type": "TABLE",
        },
        "chart_spec": {"chart_type": "table", "title": "Đếm"},
        "summary": "Đếm",
    }
    p3 = plan_question_with_ollama(
        _FakeOllamaClient([json.dumps(payload_same_str)]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Đếm theo chi nhánh?",
        bundle=_sample_bundle(),
    )
    assert p3.intent["measures"][0]["alias"] == "COUNT_BRANCH_NAME"


def test_semantic_sql_date_between_single_day_covers_full_day_timestamps() -> None:
    import sqlite3
    from datetime import datetime as dt

    from app.engine.semantic_planner import resolve_semantic_plan
    from app.engine.semantic_sql import compile_semantic_query
    from app.schemas.semantic_query import SemanticQueryIntent

    intent = SemanticQueryIntent(
        model_version_id=100,
        dimensions=[{"field_id": 11}],
        measures=[{"field_id": 14, "aggregation": "SUM"}],
        filters=[{"field_id": 12, "operator": "BETWEEN", "value": ["2026-10-08", "2026-10-08"]}],
        visual_type="TABLE",
    )
    resolved = resolve_semantic_plan(intent, _sample_bundle())
    plan_ora = compile_semantic_query(resolved, intent, username="admin", dialect="ORACLE")
    assert ">=" in plan_ora.sql and "<" in plan_ora.sql
    assert "BETWEEN" not in plan_ora.sql
    vals = list(plan_ora.binds.values())
    assert dt(2026, 10, 8, 0, 0) in vals
    assert dt(2026, 10, 9, 0, 0) in vals

    # Thực thi thật trên SQLite có dữ liệu kèm giờ 2026-10-08 14:35:00
    plan_sq = compile_semantic_query(resolved, intent, username="admin", dialect="SQLITE")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE FACT_SALES (BRANCH_NAME TEXT, TX_DATE TEXT, AMOUNT NUMBER)")
    con.execute("INSERT INTO FACT_SALES VALUES ('BDP', '2026-10-08 14:35:00', 500)")
    con.execute("INSERT INTO FACT_SALES VALUES ('BDP', '2026-10-09 00:00:00', 999)")
    from app.services.semantic_query import _prepare_binds

    rows = con.execute(plan_sq.sql, _prepare_binds("SQLITE", plan_sq.binds, plan_sq.bind_types)).fetchall()
    assert rows == [("BDP", 500)]


def test_sanitize_handles_sort_zero_id_and_single_list_scalar_filter() -> None:
    payload = {
        "intent": {
            "dimensions": [{"field_id": 11}],
            "measures": [{"field_id": 14, "aggregation": "COUNT"}],
            "filters": [{"field_id": 12, "operator": ">=", "value": ["2026-01-01"]}],
            "sorts": [{"target_type": "MEASURE", "id": 0, "direction": "DESC"}],
            "visual_type": "TABLE",
        },
        "chart_spec": {"chart_type": "table", "title": "TC32/TC34"},
        "summary": "Kiểm tra id=0 và >= list 1 phần tử.",
    }
    plan = plan_question_with_ollama(
        _FakeOllamaClient([json.dumps(payload)]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Đếm theo chi nhánh từ 01/01/2026 trở đi",
        bundle=_sample_bundle(),
    )
    assert plan.attempts == 1
    assert plan.intent["filters"][0]["value"] == "2026-01-01"
    assert plan.intent["sorts"] == [{"target_type": "MEASURE", "id": 14, "alias": None, "direction": "DESC"}]
    assert "phân trang 20 dòng/trang trên toàn bộ dữ liệu" in plan.sql_explanation

    # Với câu hỏi Top N (limit < 10000) -> giải thích rõ giới hạn Top N dòng
    payload_top5 = {
        "intent": {
            "dimensions": [{"field_id": 11}],
            "measures": [{"field_id": 14, "aggregation": "SUM"}],
            "limit": 5,
            "visual_type": "TABLE",
        },
        "chart_spec": {"chart_type": "table", "title": "Top 5"},
        "summary": "Top 5",
    }
    plan_top5 = plan_question_with_ollama(
        _FakeOllamaClient([json.dumps(payload_top5)]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Top 5 chi nhánh",
        bundle=_sample_bundle(),
    )
    assert "giới hạn Top 5 dòng" in plan_top5.sql_explanation


def _ready_payload(intent: dict[str, Any], chart_type: str = "bar") -> str:
    return json.dumps(
        {
            "intent_status": "READY",
            "intent": intent,
            "chart_spec": {
                "chart_type": chart_type,
                "title": "Doanh thu",
                "x_field": "BRANCH_NAME",
                "y_fields": ["TOTAL_AMOUNT"],
            },
            "summary": "Tổng doanh thu theo chi nhánh.",
        },
        ensure_ascii=False,
    )


def _system_prompt_of(client: _FakeOllamaClient) -> str:
    messages = client.calls[0]["messages"]
    return str(next(m["content"] for m in messages if m.get("role") == "system"))


def test_tc_fn_01_prompt_has_vn_today_and_all_16_relative_dates() -> None:
    """TC-FN-01: prompt chứa ngày hiện tại giờ VN + đủ 16 RELATIVE_DATE_VALUES."""
    from datetime import datetime, timezone

    from app.schemas.semantic_query import RELATIVE_DATE_VALUES

    assert len(RELATIVE_DATE_VALUES) == 16
    payload = _ready_payload({"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"})
    client = _FakeOllamaClient([payload])
    # 18:30 UTC ngày 15/12 = 01:30 giờ VN ngày 16/12 -> TODAY phải là 2026-12-16.
    plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu quý này theo chi nhánh?",
        bundle=_sample_bundle(),
        now=datetime(2026, 12, 15, 18, 30, tzinfo=timezone.utc),
    )
    prompt = _system_prompt_of(client)
    assert "Hôm nay là 2026-12-16" in prompt
    assert "Tháng 2026-12" in prompt
    assert "Quý 2026-Q4" in prompt
    assert "giờ Việt Nam" in prompt
    for value in RELATIVE_DATE_VALUES:
        assert value in prompt, value


def test_tc_fn_01_relative_date_ranges_are_half_open() -> None:
    """TC-FN-01: THIS_QUARTER/LAST_QUARTER/LAST_30_DAYS/MTD/YTD biên dịch khoảng nửa mở [start, end)."""
    import sqlite3
    from datetime import datetime, timedelta, timezone

    from app.engine.semantic_planner import resolve_semantic_plan
    from app.engine.semantic_sql import compile_semantic_query
    from app.schemas.semantic_query import SemanticQueryIntent
    from app.services.semantic_query import _prepare_binds

    now_vn = datetime(2026, 12, 15, 10, 0, tzinfo=timezone(timedelta(hours=7)))
    expected = {
        "THIS_QUARTER": (datetime(2026, 10, 1), datetime(2027, 1, 1)),
        "LAST_QUARTER": (datetime(2026, 7, 1), datetime(2026, 10, 1)),
        "LAST_30_DAYS": (datetime(2026, 11, 16), datetime(2026, 12, 16)),
        "MTD": (datetime(2026, 12, 1), datetime(2026, 12, 16)),
        "YTD": (datetime(2026, 1, 1), datetime(2026, 12, 16)),
    }
    for value, (start, end) in expected.items():
        intent = SemanticQueryIntent(
            model_version_id=100,
            dimensions=[{"field_id": 11}],
            measures=[{"measure_id": 21}],
            filters=[{"field_id": 12, "operator": "RELATIVE_DATE", "value": value}],
            visual_type="TABLE",
        )
        resolved = resolve_semantic_plan(intent, _sample_bundle())
        for dialect in ("SQLITE", "ORACLE"):
            plan = compile_semantic_query(resolved, intent, username="admin", dialect=dialect, now=now_vn)  # type: ignore[arg-type]
            assert sorted(v for v in plan.binds.values() if isinstance(v, datetime)) == [start, end], (value, dialect)
            assert ">=" in plan.sql and "<" in plan.sql

    # Thực thi thật: THIS_QUARTER gồm mốc đầu quý, loại mốc đầu quý sau và ngày trước quý.
    intent = SemanticQueryIntent(
        model_version_id=100,
        dimensions=[{"field_id": 11}],
        measures=[{"measure_id": 21}],
        filters=[{"field_id": 12, "operator": "RELATIVE_DATE", "value": "THIS_QUARTER"}],
        visual_type="TABLE",
    )
    plan_sq = compile_semantic_query(
        resolve_semantic_plan(intent, _sample_bundle()), intent, username="admin", dialect="SQLITE", now=now_vn
    )
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE FACT_SALES (BRANCH_NAME TEXT, TX_DATE TEXT, AMOUNT NUMBER)")
    con.executemany(
        "INSERT INTO FACT_SALES VALUES (?, ?, ?)",
        [
            ("HN", "2026-09-30 23:59:59", 1),
            ("HN", "2026-10-01 00:00:00", 100),
            ("HN", "2026-12-31 23:59:59", 200),
            ("HN", "2027-01-01 00:00:00", 999),
        ],
    )
    rows = con.execute(plan_sq.sql, _prepare_binds("SQLITE", plan_sq.binds, plan_sq.bind_types)).fetchall()
    assert rows == [("HN", 300)]


def test_tc_fn_02_previous_intent_in_prompt_and_followup_inherits() -> None:
    """TC-FN-02: previous_intent vào prompt; câu nối tiếp kế thừa dim/measure, thay filter."""
    previous = {
        "model_version_id": 100,
        "dimensions": [{"field_id": 11}],
        "measures": [{"measure_id": 21}],
        "filters": [{"field_id": 11, "operator": "=", "value": "HN"}],
        "visual_type": "BAR",
        "limit": 10000,
    }
    followup = _ready_payload(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filters": [{"field_id": 11, "operator": "=", "value": "GML"}],
            "visual_type": "BAR",
        }
    )
    client = _FakeOllamaClient([followup])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Còn đơn vị GML thì sao?",
        bundle=_sample_bundle(),
        previous_intent=previous,
    )
    prompt = _system_prompt_of(client)
    assert "previous_intent" in prompt
    assert '"HN"' in prompt  # trạng thái lượt trước được bơm nguyên vẹn cho LLM
    assert "KẾ THỪA previous_intent" in prompt
    assert plan.intent["dimensions"] == [{"field_id": 11, "date_part": None, "alias": None}]
    assert plan.intent["measures"][0]["measure_id"] == 21
    assert plan.intent["filters"] == [{"field_id": 11, "operator": "=", "value": "GML"}]

    # Không có previous_intent -> prompt không chứa khối trạng thái.
    client2 = _FakeOllamaClient([followup])
    plan_question_with_ollama(
        client2,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu theo chi nhánh?",
        bundle=_sample_bundle(),
    )
    assert "TRẠNG THÁI TRUY VẤN LIỀN TRƯỚC" not in _system_prompt_of(client2)


def test_tc_fn_03_sanitize_warnings_and_clarify_unsupported() -> None:
    """TC-FN-03: sanitize ghi warnings khi đổi toán tử/ép aggregation/bỏ date_part; CLARIFY/UNSUPPORTED."""
    payload = _ready_payload(
        {
            "dimensions": [{"field_id": 11, "date_part": "DAY"}],
            "measures": [{"field_id": 14, "aggregation": "MEDIAN"}],
            "filters": [
                {"field_id": 11, "operator": "STARTS_WITH", "value": "HN"},
                {"field_id": 11, "operator": "LIKE", "value": "N"},
            ],
            "visual_type": "TABLE",
        },
        chart_type="table",
    )
    plan = plan_question_with_ollama(
        _FakeOllamaClient([payload]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu chi nhánh bắt đầu bằng HN?",
        bundle=_sample_bundle(),
    )
    assert plan.intent["dimensions"][0]["date_part"] is None
    assert plan.intent["measures"][0]["aggregation"] == "SUM"
    assert [f["operator"] for f in plan.intent["filters"]] == ["LIKE_PREFIX", "CONTAINS"]
    joined = "\n".join(plan.warnings)
    assert "date_part='DAY'" in joined
    assert "mặc định hàm tổng hợp SUM" in joined
    assert "'STARTS_WITH'" in joined and "'LIKE_PREFIX'" in joined
    assert "'LIKE'" in joined and "'CONTAINS'" in joined

    for status, message in (
        ("CLARIFY", "Bạn muốn xem doanh thu theo tháng hay theo quý?"),
        ("UNSUPPORTED", "Mô hình hiện tại không có dữ liệu tồn kho để trả lời."),
    ):
        reply = json.dumps(
            {"intent_status": status, "clarify_message": message, "summary": message},
            ensure_ascii=False,
        )
        plan_status = plan_question_with_ollama(
            _FakeOllamaClient([reply]),  # type: ignore[arg-type]
            model_name="qwen2.5:7b",
            question="Doanh thu và tồn kho theo chi nhánh?",
            bundle=_sample_bundle(),
        )
        assert plan_status.intent_status == status
        assert plan_status.clarify_message == message
        assert plan_status.intent == {}
        assert plan_status.attempts == 1


def test_tc_fn_04_llm_chart_type_not_overridden_by_keywords() -> None:
    """TC-FN-04: chart_type hợp lệ của LLM được giữ nguyên dù câu hỏi chứa từ khóa biểu đồ khác."""
    intent = {"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "LINE"}
    plan = plan_question_with_ollama(
        _FakeOllamaClient([_ready_payload(intent, chart_type="line")]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Vẽ biểu đồ tròn tỉ trọng doanh thu theo chi nhánh",
        bundle=_sample_bundle(),
    )
    assert plan.chart_spec.chart_type == "line"

    intent2 = {"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"}
    plan2 = plan_question_with_ollama(
        _FakeOllamaClient([_ready_payload(intent2, chart_type="bar")]),  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Xem xu hướng biểu đồ đường doanh thu theo chi nhánh",
        bundle=_sample_bundle(),
    )
    assert plan2.chart_spec.chart_type == "bar"


def test_tc_fn_10_synonyms_ai_preferred_samples_and_verified_few_shot_in_prompt() -> None:
    """TC-FN-10 (+TC-FN-07 prompt): synonyms/ai_preferred/sample_values/verified queries vào summary+prompt."""
    bundle = _sample_bundle()
    bundle["tables"][0]["fields"][0]["ai_synonyms"] = "đơn vị, chi nhánh phụ"
    bundle["measures"][0]["ai_synonyms"] = "doanh số"

    summary = summarize_semantic_model_for_ai(bundle, sample_values_map={11: ["Hà Nội", "GML"]})
    branch_entry = next(f for f in summary["fields"] if f["code"] == "BRANCH_NAME")
    assert branch_entry["synonyms"] == "đơn vị, chi nhánh phụ"
    assert branch_entry["ai_preferred"] is True
    assert branch_entry["samples"] == ["Hà Nội", "GML"]
    assert summary["measures"][0]["synonyms"] == "doanh số"
    # Field không khai synonyms thì không bị gắn ai_preferred.
    date_entry = next(f for f in summary["fields"] if f["code"] == "TX_DATE")
    assert "ai_preferred" not in date_entry

    payload = _ready_payload({"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"})
    client = _FakeOllamaClient([payload])
    plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh số theo đơn vị?",
        bundle=bundle,
        sample_values_map={11: ["Hà Nội", "GML"]},
        verified_queries=[
            {
                "question_pattern": "Doanh thu theo đơn vị?",
                "intent_json": '{"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}]}',
            }
        ],
    )
    prompt = _system_prompt_of(client)
    assert "syn:đơn vị, chi nhánh phụ" in prompt
    assert "ai_preferred" in prompt
    assert "syn:doanh số" in prompt
    assert "samples:Hà Nội,GML" in prompt
    assert "VÍ DỤ MẪU ĐÃ KIỂM CHỨNG" in prompt
    assert "Doanh thu theo đơn vị?" in prompt
    assert '{"dimensions":[{"field_id":11}],"measures":[{"measure_id":21}]}' in prompt


def test_prompt_budget_22_fields_and_optional_blocks_are_capped() -> None:
    """Follow-up 1012: prompt 22 field phải gọn, sample/VQ/previous/history đều có ngân sách."""
    fields = []
    for i in range(22):
        fields.append(
            {
                "id": 100 + i,
                "field_code": f"FIELD_{i:02d}",
                "display_name": f"Trường dữ liệu {i:02d}",
                "data_type": "STRING" if i % 3 else "NUMBER",
                "field_role": "DIMENSION",
                "is_visible": True,
                "default_agg": "SUM" if i % 3 == 0 else None,
            }
        )
    bundle = {
        "model": {"name": "Doanh Thu"},
        "version": {"id": 1, "status": "ACTIVE"},
        "tables": [{"display_name": "Doanh thu hóa đơn", "fields": fields}],
        "measures": [],
    }
    samples = {100 + i: [f"giá-trị-{i}-{j}-rất-dài" for j in range(15)] for i in range(22)}
    summary = summarize_semantic_model_for_ai(
        bundle,
        allowed_field_codes=[f["field_code"] for f in fields],
        sample_values_map=samples,
    )
    from app.engine.ai_analyst_planner import _build_system_prompt

    prompt = _build_system_prompt(summary)
    assert len(prompt) < 3600
    assert prompt.count("Doanh thu hóa đơn") == 1
    assert "giá-trị-0-5" not in prompt  # tối đa 5 sample/field trong prompt
    for token in ("filter_group", "having", "calculations", "rank_spec", "RELATIVE_DATE", "CLARIFY"):
        assert token in prompt
    assert "limit mặc định 10000; chỉ đặt nhỏ hơn khi user hỏi rõ Top N hoặc giới hạn số dòng" in prompt

    previous = {
        "model_version_id": 1,
        "dimensions": [{"field_id": 101}],
        "measures": [{"field_id": 100, "aggregation": "SUM"}],
        "filters": [],
        "filter_group": None,
        "having": [],
        "calculations": [],
        "rank_spec": None,
        "sorts": [],
        "visual_type": "BAR",
        "limit": 10000,
    }
    vqs = [
        {
            "question_pattern": "Doanh thu tháng này theo đơn vị " + "x" * 200,
            "intent_json": json.dumps(previous, ensure_ascii=False),
        }
        for _ in range(5)
    ]
    prompt_optional = _build_system_prompt(summary, previous_intent=previous, verified_queries=vqs)
    assert len(prompt_optional) - len(prompt) < 1800
    assert '"model_version_id"' not in prompt_optional
    assert '"filter_group":null' not in prompt_optional

    payload = _ready_payload(
        {"dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}], "visual_type": "BAR"}
    )
    client = _FakeOllamaClient([payload])
    history = [
        {"role": "user", "content": "u" * 3000},
        {"role": "assistant", "content": "a" * 3000},
        {"role": "user", "content": "u2" * 1500},
        {"role": "assistant", "content": "a2" * 1500},
    ]
    plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu theo chi nhánh?",
        bundle=_sample_bundle(),
        history=history,
    )
    sent_history = client.calls[0]["messages"][1:-1]
    assert sum(len(m["content"]) for m in sent_history) <= 1800


def test_matrix_visual_type_prompt_and_llm_choice_preserved() -> None:
    """Follow-up 1012: LLM chọn MATRIX/matrix cho bảng chéo; intent cũ TABLE vẫn đọc được."""
    from app.schemas.semantic_query import SemanticQueryIntent

    old_intent = SemanticQueryIntent.model_validate(
        {"model_version_id": 100, "dimensions": [{"field_id": 11}], "measures": [{"measure_id": 21}]}
    )
    assert old_intent.visual_type == "TABLE"

    intent = {
        "dimensions": [{"field_id": 11}, {"field_id": 12, "date_part": "MONTH"}],
        "measures": [{"measure_id": 21}],
        "visual_type": "MATRIX",
    }
    client = _FakeOllamaClient([_ready_payload(intent, chart_type="matrix")])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu dạng ma trận theo chi nhánh và tháng",
        bundle=_sample_bundle(),
    )
    assert plan.intent["visual_type"] == "MATRIX"
    assert plan.chart_spec.chart_type == "matrix"
    prompt = _system_prompt_of(client)
    assert "TABLE|MATRIX|BAR|LINE|PIE|KPI" in prompt
    assert "table|matrix|bar|line|pie|kpi" in prompt
    assert "MATRIX/matrix khi hỏi ma trận/bảng chéo" in prompt


def test_vietnamese_aliases_normalized_and_references_remapped() -> None:
    """LLM đặt alias tiếng Việt có dấu: sanitize tự chuẩn hóa ASCII, remap mọi tham chiếu, không cần self-correction."""
    intent = {
        "dimensions": [
            {"field_id": 11, "alias": "chi nhánh"},
            {"field_id": 12, "date_part": "MONTH", "alias": "ngày giao dịch"},
        ],
        "measures": [
            {"field_id": 14, "aggregation": "SUM", "alias": "tổng doanh thu"},
            {"field_id": 14, "aggregation": "COUNT", "alias": "1số lượng"},
        ],
        "calculations": [
            {
                "calc_type": "PCT_OF_TOTAL",
                "measure_alias": "tổng doanh thu",
                "alias": "tỉ trọng %",
                "partition_by": ["chi nhánh"],
            }
        ],
        "rank_spec": {
            "partition_by": ["chi nhánh"],
            "order_by_alias": "tổng doanh thu",
            "direction": "DESC",
            "top_n": 3,
        },
        "sorts": [{"target_type": "MEASURE", "alias": "tổng doanh thu", "direction": "DESC"}],
        "visual_type": "TABLE",
    }
    client = _FakeOllamaClient([_ready_payload(intent)])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Bảng tổng hợp doanh thu theo chi nhánh và tháng",
        bundle=_sample_bundle(),
    )
    assert plan.attempts == 1
    assert len(client.calls) == 1
    assert [d["alias"] for d in plan.intent["dimensions"]] == ["chi_nhanh", "ngay_giao_dich"]
    assert [m["alias"] for m in plan.intent["measures"]] == ["tong_doanh_thu", "a_1so_luong"]
    calc = plan.intent["calculations"][0]
    assert calc["measure_alias"] == "tong_doanh_thu"
    assert calc["alias"] == "ti_trong"
    assert calc["partition_by"] == ["chi_nhanh"]
    assert plan.intent["rank_spec"]["partition_by"] == ["chi_nhanh"]
    assert plan.intent["rank_spec"]["order_by_alias"] == "tong_doanh_thu"
    assert plan.intent["sorts"][0]["alias"] == "tong_doanh_thu"
    assert any("chuẩn hóa bí danh" in w for w in plan.warnings)
    assert "alias ASCII không dấu" in _system_prompt_of(client)


def test_alias_collision_after_normalization_gets_suffix() -> None:
    """Hai alias khác nhau nhưng chuẩn hóa trùng nhau phải được dedupe hậu tố, tham chiếu trỏ về alias đầu."""
    intent = {
        "dimensions": [
            {"field_id": 11, "alias": "chi nhánh"},
            {"field_id": 12, "date_part": "MONTH", "alias": "chi nhanh"},
        ],
        "measures": [{"measure_id": 21, "alias": "chi nhánh"}],
        "sorts": [{"target_type": "FIELD", "alias": "chi nhánh", "direction": "ASC"}],
        "visual_type": "TABLE",
    }
    client = _FakeOllamaClient([_ready_payload(intent)])
    plan = plan_question_with_ollama(
        client,  # type: ignore[arg-type]
        model_name="qwen2.5:7b",
        question="Doanh thu theo chi nhánh và tháng",
        bundle=_sample_bundle(),
    )
    aliases = [d["alias"] for d in plan.intent["dimensions"]] + [plan.intent["measures"][0]["alias"]]
    assert aliases == ["chi_nhanh", "chi_nhanh_2", "chi_nhanh_3"]
    assert plan.intent["sorts"][0]["alias"] == "chi_nhanh"
