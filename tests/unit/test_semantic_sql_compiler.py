"""Unit tests Task 1012 Đợt 2–3 — Semantic SQL Compiler thực thi thật trên SQLite.

Mỗi intent đi trọn đường ``resolve_semantic_plan`` -> ``compile_semantic_query``
(SQLITE để chạy thật + ORACLE để chứng minh biên dịch được) và kiểm kết quả
dòng dữ liệu, không chỉ kiểm chuỗi SQL. Mọi giá trị phải nằm trong binds.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

import pytest

from app.engine.semantic_planner import resolve_semantic_plan
from app.engine.semantic_sql import compile_semantic_query
from app.schemas.semantic_query import SemanticQueryIntent
from app.services.semantic_query import _prepare_binds

# field_id dùng chung cho bundle mẫu:
# 11 BRANCH_NAME, 12 TX_DATE, 14 AMOUNT, 15 STATUS, 16 REGION, 17 QTY,
# 18 NOTE, 19 PRODUCT; measure 21 TOTAL_AMOUNT = SUM(AMOUNT).
_COLUMNS = ("BRANCH_NAME", "TX_DATE", "AMOUNT", "STATUS", "REGION", "QTY", "NOTE", "PRODUCT")


def _bundle() -> dict[str, Any]:
    def field(fid: int, code: str, dtype: str, role: str = "DIMENSION", agg: str | None = None) -> dict[str, Any]:
        return {
            "id": fid,
            "table_id": 1,
            "field_code": code,
            "source_column": code,
            "display_name": code,
            "data_type": dtype,
            "field_role": role,
            "is_visible": True,
            "is_filterable": True,
            "default_agg": agg,
        }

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
                    field(11, "BRANCH_NAME", "STRING"),
                    field(12, "TX_DATE", "DATE"),
                    field(14, "AMOUNT", "NUMBER", "MEASURE_SOURCE", "SUM"),
                    field(15, "STATUS", "STRING"),
                    field(16, "REGION", "STRING"),
                    field(17, "QTY", "NUMBER", "MEASURE_SOURCE", "SUM"),
                    field(18, "NOTE", "STRING"),
                    field(19, "PRODUCT", "STRING"),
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


def _row(
    branch: str,
    amount: float,
    *,
    tx_date: str = "2026-01-15",
    status: str = "PAID",
    region: str = "NORTH",
    qty: float = 1,
    note: str | None = None,
    product: str = "Widget",
) -> tuple[Any, ...]:
    return (branch, tx_date, amount, status, region, qty, note, product)


def _compile(intent_dict: dict[str, Any], *, now: datetime | None = None) -> tuple[SemanticQueryIntent, Any, Any]:
    """Resolve + compile cả SQLITE lẫn ORACLE; trả (intent, plan_sqlite, plan_oracle)."""
    intent = SemanticQueryIntent.model_validate({"model_version_id": 100, **intent_dict})
    resolved = resolve_semantic_plan(intent, _bundle())
    plan_sqlite = compile_semantic_query(resolved, intent, username="admin", dialect="SQLITE", now=now)
    plan_oracle = compile_semantic_query(resolved, intent, username="admin", dialect="ORACLE", now=now)
    return intent, plan_sqlite, plan_oracle


def _run(
    intent_dict: dict[str, Any],
    rows: list[tuple[Any, ...]],
    *,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], Any, Any]:
    """Chạy SQL đã biên dịch trên SQLite in-memory; trả (rows dạng dict, plan_sqlite, plan_oracle)."""
    _intent, plan_sqlite, plan_oracle = _compile(intent_dict, now=now)
    con = sqlite3.connect(":memory:")
    try:
        con.execute(
            "CREATE TABLE FACT_SALES (BRANCH_NAME TEXT, TX_DATE TEXT, AMOUNT NUMBER, "
            "STATUS TEXT, REGION TEXT, QTY NUMBER, NOTE TEXT, PRODUCT TEXT)"
        )
        con.executemany(f"INSERT INTO FACT_SALES ({', '.join(_COLUMNS)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        cur = con.execute(plan_sqlite.sql, _prepare_binds("SQLITE", plan_sqlite.binds, plan_sqlite.bind_types))
        names = [str(d[0]) for d in (cur.description or [])]
        result = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
    finally:
        con.close()
    return result, plan_sqlite, plan_oracle


_BASE_ROWS = [
    _row("HN", 100, tx_date="2026-01-05", status="PAID", region="NORTH", qty=5, note="ghi chu A", product="Widget"),
    _row("SG", 200, tx_date="2026-01-06", status="PENDING", region="SOUTH", qty=15, note=None, product="Gadget Pro"),
    _row(
        "DN", 300, tx_date="2026-01-07", status="PAID", region="CENTRAL", qty=25, note="khac", product="Widget Pro Max"
    ),
    _row("HP", 400, tx_date="2026-01-08", status="CANCELLED", region="NORTH", qty=35, note=None, product="Gadget"),
]


def _branches(result: list[dict[str, Any]]) -> set[str]:
    return {str(r["BRANCH_NAME"]) for r in result}


def test_tc_fn_05_new_operators_execute_on_sqlite() -> None:
    """TC-FN-05: !=, >, <, NOT_IN, NOT_NULL, CONTAINS, NOT_CONTAINS, LIKE_SUFFIX qua bind param."""
    cases: list[tuple[dict[str, Any], set[str]]] = [
        ({"field_id": 15, "operator": "!=", "value": "PAID"}, {"SG", "HP"}),
        ({"field_id": 14, "operator": ">", "value": 200}, {"DN", "HP"}),
        ({"field_id": 17, "operator": "<", "value": 20}, {"HN", "SG"}),
        ({"field_id": 15, "operator": "NOT_IN", "value": ["PAID", "PENDING"]}, {"HP"}),
        ({"field_id": 18, "operator": "NOT_NULL", "value": None}, {"HN", "DN"}),
        ({"field_id": 19, "operator": "CONTAINS", "value": "Pro"}, {"SG", "DN"}),
        ({"field_id": 19, "operator": "NOT_CONTAINS", "value": "Widget"}, {"SG", "HP"}),
        ({"field_id": 19, "operator": "LIKE_SUFFIX", "value": "Pro"}, {"SG"}),
    ]
    for flt, expected in cases:
        result, plan_sqlite, plan_oracle = _run(
            {
                "dimensions": [{"field_id": 11}],
                "measures": [{"measure_id": 21}],
                "filters": [flt],
                "visual_type": "TABLE",
                "limit": 100,
            },
            _BASE_ROWS,
        )
        assert _branches(result) == expected, f"operator {flt['operator']}"
        # Giá trị lọc (nếu có) chỉ nằm trong binds, không nối vào SQL text.
        if isinstance(flt["value"], str):
            assert flt["value"] not in plan_sqlite.sql
            assert any(flt["value"] in str(v) for v in plan_sqlite.binds.values())
        assert "FETCH FIRST" in plan_oracle.sql


def test_tc_fn_05_filter_group_or_across_fields_and_nested_and() -> None:
    """TC-FN-05: FilterGroup OR giữa 2 trường khác nhau + OR lồng AND."""
    # REGION = NORTH (HN, HP) OR STATUS = PENDING (SG) -> loại DN.
    result, plan_sqlite, _oracle = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filter_group": {
                "logic": "OR",
                "conditions": [
                    {"field_id": 16, "operator": "=", "value": "NORTH"},
                    {"field_id": 15, "operator": "=", "value": "PENDING"},
                ],
            },
            "visual_type": "TABLE",
            "limit": 100,
        },
        _BASE_ROWS,
    )
    assert _branches(result) == {"HN", "SG", "HP"}
    assert " OR " in plan_sqlite.sql
    assert "NORTH" not in plan_sqlite.sql and "PENDING" not in plan_sqlite.sql

    # (REGION = NORTH AND STATUS = PAID) OR AMOUNT > 350 -> HN (vế trái) + HP (vế phải).
    result2, _plan2, _oracle2 = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filter_group": {
                "logic": "OR",
                "conditions": [
                    {
                        "logic": "AND",
                        "conditions": [
                            {"field_id": 16, "operator": "=", "value": "NORTH"},
                            {"field_id": 15, "operator": "=", "value": "PAID"},
                        ],
                    },
                    {"field_id": 14, "operator": ">", "value": 350},
                ],
            },
            "visual_type": "TABLE",
            "limit": 100,
        },
        _BASE_ROWS,
    )
    assert _branches(result2) == {"HN", "HP"}

    # filters phẳng kết hợp filter_group: AND giữa hai phần (HN bị loại bởi STATUS, còn HP).
    result3, _plan3, _oracle3 = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filters": [{"field_id": 15, "operator": "!=", "value": "PAID"}],
            "filter_group": {
                "logic": "OR",
                "conditions": [
                    {"field_id": 16, "operator": "=", "value": "NORTH"},
                    {"field_id": 16, "operator": "=", "value": "CENTRAL"},
                ],
            },
            "visual_type": "TABLE",
            "limit": 100,
        },
        _BASE_ROWS,
    )
    assert _branches(result3) == {"HP"}


def test_tc_fn_06_having_filters_after_aggregation() -> None:
    """TC-FN-06: HAVING SUM > 100 giữ HN (60+60) — lọc từng dòng > 100 sẽ loại HN."""
    rows = [
        _row("HN", 60),
        _row("HN", 60),
        _row("SG", 150),
        _row("DN", 40),
        _row("DN", 40),
    ]
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "having": [{"measure_id": 21, "operator": ">", "value": 100}],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    assert {str(r["BRANCH_NAME"]): r["TOTAL_AMOUNT"] for r in result} == {"HN": 120, "SG": 150}
    assert "HAVING" in plan_sqlite.sql
    assert 100 in plan_sqlite.binds.values()
    assert "HAVING" in plan_oracle.sql

    # HAVING dạng field_id + aggregation + BETWEEN.
    result2, _plan2, _oracle2 = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "having": [{"field_id": 14, "aggregation": "SUM", "operator": "BETWEEN", "value": [100, 130]}],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    assert _branches(result2) == {"HN"}


def test_tc_fn_06_filtered_measure_case_when() -> None:
    """TC-FN-06: filtered measure COUNT/SUM sinh CASE WHEN, đếm có điều kiện đúng."""
    rows = [
        _row("HN", 100, status="PAID"),
        _row("HN", 50, status="PENDING"),
        _row("HN", 30, status="PAID"),
        _row("SG", 70, status="PENDING"),
    ]
    paid_filter = {"field_id": 15, "operator": "=", "value": "PAID"}
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [
                {"field_id": 14, "aggregation": "SUM", "alias": "TOTAL_ALL"},
                {"field_id": 14, "aggregation": "COUNT", "alias": "PAID_COUNT", "filter": paid_filter},
                {"measure_id": 21, "alias": "PAID_AMOUNT", "filter": paid_filter},
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    by_branch = {str(r["BRANCH_NAME"]): r for r in result}
    assert by_branch["HN"]["TOTAL_ALL"] == 180
    assert by_branch["HN"]["PAID_COUNT"] == 2
    assert by_branch["HN"]["PAID_AMOUNT"] == 130
    # SG không có dòng PAID: COUNT có điều kiện = 0, SUM CASE WHEN = NULL.
    assert by_branch["SG"]["TOTAL_ALL"] == 70
    assert by_branch["SG"]["PAID_COUNT"] == 0
    assert by_branch["SG"]["PAID_AMOUNT"] is None
    assert plan_sqlite.sql.count("CASE WHEN") == 2
    assert "'PAID'" not in plan_sqlite.sql  # giá trị lọc không nối chuỗi (alias PAID_* là định danh)
    assert "CASE WHEN" in plan_oracle.sql


def test_tc_fn_08_pct_of_total_sums_to_100() -> None:
    """TC-FN-08: PCT_OF_TOTAL toàn cục và theo partition_by, tổng % = 100."""
    rows = [_row("HN", 300), _row("SG", 100), _row("DN", 100)]
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "calculations": [
                {"calc_type": "PCT_OF_TOTAL", "measure_alias": "TOTAL_AMOUNT", "alias": "PCT_SHARE"},
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    pct = {str(r["BRANCH_NAME"]): float(r["PCT_SHARE"]) for r in result}
    assert pct == {"HN": 60.0, "SG": 20.0, "DN": 20.0}
    assert sum(pct.values()) == pytest.approx(100.0)
    assert "OVER ()" in plan_sqlite.sql
    assert "OVER ()" in plan_oracle.sql

    # Theo từng REGION: mỗi vùng tự cộng đủ 100%.
    rows2 = [
        _row("HN", 300, region="NORTH"),
        _row("HP", 100, region="NORTH"),
        _row("SG", 100, region="SOUTH"),
        _row("DN", 300, region="SOUTH"),
    ]
    result2, plan2, _oracle2 = _run(
        {
            "dimensions": [{"field_id": 16}, {"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PCT_OF_TOTAL",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "PCT_SHARE",
                    "partition_by": ["REGION"],
                },
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows2,
    )
    pct2 = {str(r["BRANCH_NAME"]): float(r["PCT_SHARE"]) for r in result2}
    assert pct2 == {"HN": 75.0, "HP": 25.0, "SG": 25.0, "DN": 75.0}
    assert "PARTITION BY" in plan2.sql


def test_tc_fn_08_period_over_period_previous_and_same_period_last_year() -> None:
    """TC-FN-08: PERIOD_OVER_PERIOD kỳ trước (lag 1) và cùng kỳ năm trước theo tháng (lag 12)."""
    month_dim = [{"field_id": 12, "date_part": "MONTH", "alias": "TX_MONTH"}]
    rows = [
        _row("HN", 100, tx_date="2026-01-10"),
        _row("HN", 150, tx_date="2026-02-10"),
        _row("HN", 120, tx_date="2026-03-10"),
    ]
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": month_dim,
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PERIOD_OVER_PERIOD",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "PCT_CHANGE",
                    "compare_mode": "PREVIOUS_PERIOD",
                    "output_metric": "PCT_CHANGE",
                },
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    assert [(r["TX_MONTH"], r["PCT_CHANGE"]) for r in result] == [
        ("2026-01", None),
        ("2026-02", 50.0),
        ("2026-03", -20.0),
    ]
    assert "LAG(" in plan_sqlite.sql and "LAG(" in plan_oracle.sql

    # Cùng kỳ năm trước: 13 tháng liên tục, 2026-01 (150) so với 2025-01 (100) = +50%.
    rows_yoy = [_row("HN", 100, tx_date="2025-01-10")]
    rows_yoy += [_row("HN", 10, tx_date=f"2025-{m:02d}-10") for m in range(2, 13)]
    rows_yoy.append(_row("HN", 150, tx_date="2026-01-10"))
    result2, plan2, _oracle2 = _run(
        {
            "dimensions": month_dim,
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PERIOD_OVER_PERIOD",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "YOY_PCT",
                    "compare_mode": "SAME_PERIOD_LAST_YEAR",
                    "output_metric": "PCT_CHANGE",
                },
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows_yoy,
    )
    assert len(result2) == 13
    assert all(r["YOY_PCT"] is None for r in result2[:-1])
    assert result2[-1]["TX_MONTH"] == "2026-01"
    assert result2[-1]["YOY_PCT"] == 50.0
    assert ", 12)" in plan2.sql  # LAG(..., 12) cho MONTH

    # PoP theo từng chi nhánh (partition tự suy từ dimension còn lại).
    rows3 = [
        _row("HN", 100, tx_date="2026-01-10"),
        _row("HN", 200, tx_date="2026-02-10"),
        _row("SG", 50, tx_date="2026-01-10"),
        _row("SG", 25, tx_date="2026-02-10"),
    ]
    result3, _plan3, _oracle3 = _run(
        {
            "dimensions": [{"field_id": 11}, {"field_id": 12, "date_part": "MONTH", "alias": "TX_MONTH"}],
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PERIOD_OVER_PERIOD",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "PCT_CHANGE",
                    "compare_mode": "PREVIOUS_PERIOD",
                    "output_metric": "PCT_CHANGE",
                },
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows3,
    )
    feb = {str(r["BRANCH_NAME"]): r["PCT_CHANGE"] for r in result3 if r["TX_MONTH"] == "2026-02"}
    assert feb == {"HN": 100.0, "SG": -50.0}


def test_tc_fn_09_rank_spec_top_n_per_group() -> None:
    """TC-FN-09: rank_spec lấy Top-2 mỗi REGION thay vì cắt toàn cục."""
    rows = [
        _row("HN", 300, region="NORTH"),
        _row("HP", 200, region="NORTH"),
        _row("QN", 100, region="NORTH"),
        _row("SG", 400, region="SOUTH"),
        _row("CT", 150, region="SOUTH"),
        _row("DL", 50, region="SOUTH"),
    ]
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": [{"field_id": 16}, {"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "rank_spec": {
                "partition_by": ["REGION"],
                "order_by_alias": "TOTAL_AMOUNT",
                "direction": "DESC",
                "top_n": 2,
            },
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    assert _branches(result) == {"HN", "HP", "SG", "CT"}
    per_region: dict[str, int] = {}
    for r in result:
        per_region[str(r["REGION"])] = per_region.get(str(r["REGION"]), 0) + 1
    assert per_region == {"NORTH": 2, "SOUTH": 2}
    assert "ROW_NUMBER()" in plan_sqlite.sql
    assert 2 in plan_sqlite.binds.values()  # top_n qua bind param
    assert "ROW_NUMBER()" in plan_oracle.sql

    # rank_spec kết hợp calculations (CTE base_agg lồng trong subquery ranked) chạy thật.
    result2, _plan2, oracle2 = _run(
        {
            "dimensions": [{"field_id": 16}, {"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PCT_OF_TOTAL",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "PCT_SHARE",
                    "partition_by": ["REGION"],
                },
            ],
            "rank_spec": {"partition_by": ["REGION"], "order_by_alias": "PCT_SHARE", "direction": "DESC", "top_n": 1},
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    assert _branches(result2) == {"HN", "SG"}
    assert "ROW_NUMBER()" in oracle2.sql


def test_backward_compat_legacy_intent_json_without_new_keys() -> None:
    """Tương thích ngược: intent JSON cũ (filters phẳng, không having/calculations/rank_spec)."""
    legacy = {
        "model_version_id": 100,
        "dimensions": [{"field_id": 11}],
        "measures": [{"measure_id": 21}],
        "filters": [{"field_id": 15, "operator": "=", "value": "PAID"}],
        "sorts": [{"target_type": "MEASURE", "id": 21, "direction": "DESC"}],
        "visual_type": "BAR",
        "limit": 50,
    }
    intent = SemanticQueryIntent.model_validate(legacy)
    assert intent.filter_group is None
    assert intent.having == []
    assert intent.calculations == []
    assert intent.rank_spec is None

    result, _plan, _oracle = _run({k: v for k, v in legacy.items() if k != "model_version_id"}, _BASE_ROWS)
    assert [(r["BRANCH_NAME"], r["TOTAL_AMOUNT"]) for r in result] == [("DN", 300), ("HN", 100)]


def test_tc_sec_02_injection_value_stays_in_binds_and_oracle_compiles() -> None:
    """TC-SEC-02: giá trị chứa SQL injection chỉ nằm trong binds; ORACLE compile không lỗi."""
    payload = "HN' OR '1'='1"
    result, plan_sqlite, plan_oracle = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filters": [{"field_id": 11, "operator": "=", "value": payload}],
            "visual_type": "TABLE",
            "limit": 100,
        },
        _BASE_ROWS,
    )
    assert result == []  # không khớp dòng nào, không bị OR 1=1 mở toang
    assert payload not in plan_sqlite.sql
    assert payload not in plan_oracle.sql
    assert payload in plan_sqlite.binds.values()
    assert payload in plan_oracle.binds.values()

    drop_payload = "%_'; DROP TABLE FACT_SALES; --"
    result2, plan2, oracle2 = _run(
        {
            "dimensions": [{"field_id": 11}],
            "measures": [{"measure_id": 21}],
            "filters": [{"field_id": 19, "operator": "CONTAINS", "value": drop_payload}],
            "visual_type": "TABLE",
            "limit": 100,
        },
        _BASE_ROWS,
    )
    assert result2 == []
    assert "DROP TABLE" not in plan2.sql
    assert "DROP TABLE" not in oracle2.sql
    # Ký tự %/_ trong giá trị CONTAINS phải được escape, không thành wildcard.
    assert any(r"\%" in str(v) and r"\_" in str(v) for v in plan2.binds.values())

    # Intent gộp mọi IR mở rộng (OR + HAVING + filtered measure + calc + rank) compile ORACLE.
    _intent, combined_sqlite, combined_oracle = _compile(
        {
            "dimensions": [{"field_id": 16}, {"field_id": 11}],
            "measures": [
                {
                    "measure_id": 21,
                    "alias": "PAID_AMOUNT",
                    "filter": {"field_id": 15, "operator": "=", "value": payload},
                },
            ],
            "filter_group": {
                "logic": "OR",
                "conditions": [
                    {"field_id": 16, "operator": "=", "value": "NORTH"},
                    {"field_id": 19, "operator": "NOT_CONTAINS", "value": drop_payload},
                ],
            },
            "having": [{"field_id": 14, "aggregation": "SUM", "operator": ">", "value": 10}],
            "calculations": [
                {"calc_type": "PCT_OF_TOTAL", "measure_alias": "PAID_AMOUNT", "alias": "PCT_SHARE"},
            ],
            "rank_spec": {"partition_by": ["REGION"], "order_by_alias": "PCT_SHARE", "direction": "DESC", "top_n": 2},
            "visual_type": "TABLE",
            "limit": 100,
        }
    )
    for plan in (combined_sqlite, combined_oracle):
        assert payload not in plan.sql
        assert "DROP TABLE" not in plan.sql
        assert payload in plan.binds.values()
    assert "FETCH FIRST" in combined_oracle.sql
    assert "ROW_NUMBER()" in combined_oracle.sql


def test_fan_out_warning_when_sum_parent_over_one_to_many_join() -> None:
    """TC-FN-06: SUM trên bảng cha qua join 1:N phải có cảnh báo fan-out."""
    bundle = _bundle()
    bundle["tables"].append(
        {
            "id": 2,
            "alias": "lines",
            "source_object": "FACT_LINES",
            "table_role": "DIMENSION",
            "is_visible": True,
            "fields": [
                {
                    "id": 31,
                    "table_id": 2,
                    "field_code": "LINE_NAME",
                    "source_column": "LINE_NAME",
                    "display_name": "LINE_NAME",
                    "data_type": "STRING",
                    "field_role": "DIMENSION",
                    "is_visible": True,
                    "is_filterable": True,
                    "default_agg": None,
                },
                {
                    "id": 32,
                    "table_id": 2,
                    "field_code": "BRANCH_NAME",
                    "source_column": "BRANCH_NAME",
                    "display_name": "BRANCH_NAME",
                    "data_type": "STRING",
                    "field_role": "DIMENSION",
                    "is_visible": True,
                    "is_filterable": True,
                    "default_agg": None,
                },
            ],
        }
    )
    bundle["relationships"] = [
        {
            "id": 41,
            "name": "fact_lines",
            "from_table_id": 1,
            "from_column": "BRANCH_NAME",
            "to_table_id": 2,
            "to_column": "BRANCH_NAME",
            "cardinality": "ONE_TO_MANY",
            "join_type": "INNER",
            "cross_filter": "SINGLE",
            "is_active": True,
        }
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 31}],
            "measures": [{"measure_id": 21}],
        }
    )
    resolved = resolve_semantic_plan(intent, bundle)
    assert any("fan-out" in w for w in resolved.warnings)


def test_calculated_measure_with_local_filter_pushes_case_when() -> None:
    """Mục 6: filter cục bộ trên CALCULATED measure đẩy xuống từng phép tổng hợp lá, không nuốt filter."""
    bundle = _bundle()
    bundle["measures"].append(
        {
            "id": 22,
            "code": "AVG_TICKET",
            "name": "Giá trị TB",
            "measure_type": "CALCULATED",
            "table_id": 1,
            "base_field_id": None,
            "aggregation": None,
            "expr_json": {
                "op": "DIV",
                "left": {"op": "SUM", "arg": {"op": "FIELD", "field_id": 14}},
                "right": {"op": "SUM", "arg": {"op": "FIELD", "field_id": 17}},
            },
            "is_visible": True,
        }
    )
    rows = [
        _row("HN", 100, status="PAID", qty=2),
        _row("HN", 200, status="PAID", qty=3),
        _row("HN", 900, status="CANCELLED", qty=1),
    ]
    intent = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}],
            "measures": [
                {
                    "measure_id": 22,
                    "alias": "PAID_UNIT_PRICE",
                    "filter": {"field_id": 15, "operator": "=", "value": "PAID"},
                }
            ],
            "visual_type": "TABLE",
            "limit": 100,
        }
    )
    resolved = resolve_semantic_plan(intent, bundle)
    plan_sq = compile_semantic_query(resolved, intent, username="admin", dialect="SQLITE")
    con = sqlite3.connect(":memory:")
    try:
        con.execute(
            "CREATE TABLE FACT_SALES (BRANCH_NAME TEXT, TX_DATE TEXT, AMOUNT NUMBER, "
            "STATUS TEXT, REGION TEXT, QTY NUMBER, NOTE TEXT, PRODUCT TEXT)"
        )
        con.executemany(f"INSERT INTO FACT_SALES ({', '.join(_COLUMNS)}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        out = con.execute(plan_sq.sql, _prepare_binds("SQLITE", plan_sq.binds, plan_sq.bind_types)).fetchall()
    finally:
        con.close()
    # Chỉ tính 2 dòng PAID: (100+200) / (2+3) = 60.0 (không bị dòng CANCELLED 900 làm lệch).
    assert out == [("HN", 60.0)]


def test_fan_out_warning_with_schema_many_to_one_reverse_and_dim_sum() -> None:
    """Mục 7: cảnh báo fan-out hoạt động với CARDINALITY='MANY_TO_ONE' chuẩn schema DB."""
    bundle = _bundle()
    bundle["tables"].append(
        {
            "id": 2,
            "alias": "dim_branch",
            "source_object": "DIM_BRANCH",
            "table_role": "DIMENSION",
            "is_visible": True,
            "fields": [
                {
                    "id": 31,
                    "table_id": 2,
                    "field_code": "BRANCH_NAME",
                    "source_column": "BRANCH_NAME",
                    "display_name": "BRANCH_NAME",
                    "data_type": "STRING",
                    "field_role": "KEY",
                    "is_visible": True,
                    "is_filterable": True,
                    "default_agg": None,
                },
                {
                    "id": 32,
                    "table_id": 2,
                    "field_code": "CREDIT_LIMIT",
                    "source_column": "CREDIT_LIMIT",
                    "display_name": "CREDIT_LIMIT",
                    "data_type": "NUMBER",
                    "field_role": "MEASURE_CANDIDATE",
                    "is_visible": True,
                    "is_filterable": True,
                    "default_agg": "SUM",
                },
            ],
        }
    )
    # Quan hệ chuẩn DB: FACT_SALES (N) -> DIM_BRANCH (1)
    bundle["relationships"] = [
        {
            "id": 41,
            "name": "fact_to_branch",
            "from_table_id": 1,
            "from_column": "BRANCH_NAME",
            "to_table_id": 2,
            "to_column": "BRANCH_NAME",
            "cardinality": "MANY_TO_ONE",
            "join_type": "LEFT_OUTER",
            "cross_filter": "SINGLE",
            "is_active": True,
        }
    ]
    # Trường hợp A: Root là FACT, tính SUM trên cột của bảng DIMENSION đầu '1' -> bị nhân bản theo số dòng Fact.
    intent_dim_sum = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 15}],
            "measures": [{"field_id": 32, "aggregation": "SUM", "alias": "SUM_LIMIT"}],
        }
    )
    res_a = resolve_semantic_plan(intent_dim_sum, bundle)
    assert any("fan-out" in w for w in res_a.warnings)

    # Trường hợp B: Không chọn Fact, chỉ chọn DIM làm root và nối ngược sang FACT (không bảng FACT nào -> root là DIM)
    bundle_no_fact = _bundle()
    bundle_no_fact["tables"][0]["table_role"] = "DIMENSION"
    bundle_no_fact["tables"].append(bundle["tables"][1])
    bundle_no_fact["relationships"] = [
        {
            "id": 42,
            "name": "lines_to_dim",
            "from_table_id": 1,
            "from_column": "BRANCH_NAME",
            "to_table_id": 2,
            "to_column": "BRANCH_NAME",
            "cardinality": "MANY_TO_ONE",
            "join_type": "INNER",
            "cross_filter": "SINGLE",
            "is_active": True,
        }
    ]
    intent_rev = SemanticQueryIntent.model_validate(
        {
            "model_version_id": 100,
            "dimensions": [{"field_id": 11}],
            "measures": [{"field_id": 32, "aggregation": "SUM", "alias": "SUM_LIMIT"}],
        }
    )
    res_b = resolve_semantic_plan(intent_rev, bundle_no_fact)
    assert any("fan-out" in w for w in res_b.warnings)


def test_period_over_period_handles_sparse_missing_months() -> None:
    """Mục 8: dữ liệu khuyết tháng không làm LAG so nhầm sang tháng sai."""
    month_dim = [{"field_id": 12, "date_part": "MONTH", "alias": "TX_MONTH"}]
    # Khuyết 2025-02..2025-12 và khuyết 2026-02
    rows = [
        _row("HN", 999, tx_date="2024-12-10"),
        _row("HN", 100, tx_date="2025-01-10"),
        _row("HN", 150, tx_date="2026-01-10"),
        _row("HN", 200, tx_date="2026-03-10"),
    ]
    res_yoy, _sq, _ora = _run(
        {
            "dimensions": month_dim,
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PERIOD_OVER_PERIOD",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "YOY_PREV",
                    "compare_mode": "SAME_PERIOD_LAST_YEAR",
                    "output_metric": "PREVIOUS_VALUE",
                }
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    by_m_yoy = {r["TX_MONTH"]: r["YOY_PREV"] for r in res_yoy}
    # 2026-01 phải khớp 2025-01 (100), không lấy nhầm 2024-12 (999); 2026-03 thiếu 2025-03 -> None
    assert by_m_yoy["2026-01"] == 100
    assert by_m_yoy["2026-03"] is None

    res_pop, _sq2, _ora2 = _run(
        {
            "dimensions": month_dim,
            "measures": [{"measure_id": 21}],
            "calculations": [
                {
                    "calc_type": "PERIOD_OVER_PERIOD",
                    "measure_alias": "TOTAL_AMOUNT",
                    "alias": "PREV_VAL",
                    "compare_mode": "PREVIOUS_PERIOD",
                    "output_metric": "PREVIOUS_VALUE",
                }
            ],
            "visual_type": "TABLE",
            "limit": 100,
        },
        rows,
    )
    by_m_pop = {r["TX_MONTH"]: r["PREV_VAL"] for r in res_pop}
    # 2025-01 liền sau 2024-12 -> 999; 2026-03 thiếu 2026-02 -> None (không lấy nhầm 2026-01)
    assert by_m_pop["2025-01"] == 999
    assert by_m_pop["2026-03"] is None
