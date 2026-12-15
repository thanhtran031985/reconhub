"""Schemas Pydantic cho Semantic Query Planner (Task 108 & Task 1012).

Đầu vào duy nhất của Planner là ``SemanticQueryIntent`` — tuyệt đối không
nhận raw SQL từ browser. Mọi tên field/measure đều được phân giải theo
metadata whitelist của version ACTIVE trước khi biên dịch SQL.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.schemas.semantic_model import FIELD_CODE_RE

FILTER_OPERATORS = (
    "=",
    "!=",
    ">",
    "<",
    ">=",
    "<=",
    "BETWEEN",
    "IN",
    "NOT_IN",
    "LIKE_PREFIX",
    "LIKE_SUFFIX",
    "CONTAINS",
    "NOT_CONTAINS",
    "IS_NULL",
    "NOT_NULL",
    "RELATIVE_DATE",
)
DATE_PARTS = ("DAY", "MONTH", "QUARTER", "YEAR")
AGGREGATIONS = ("SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT")
VISUAL_TYPES = ("TABLE", "MATRIX", "BAR", "LINE", "KPI", "PIE", "DONUT", "TREEMAP", "AREA", "COMBO")
RELATIVE_DATE_VALUES = (
    "TODAY",
    "YESTERDAY",
    "THIS_WEEK",
    "LAST_WEEK",
    "THIS_MONTH",
    "LAST_MONTH",
    "THIS_QUARTER",
    "LAST_QUARTER",
    "THIS_YEAR",
    "LAST_YEAR",
    "LAST_7_DAYS",
    "LAST_30_DAYS",
    "LAST_90_DAYS",
    "MTD",
    "QTD",
    "YTD",
)


class QueryFieldSelection(BaseModel):
    """Một chiều (dimension) được chọn: field + phần ngày ảo tùy chọn."""

    field_id: int = Field(gt=0)
    date_part: Literal["DAY", "MONTH", "QUARTER", "YEAR"] | None = None
    alias: str | None = Field(default=None, max_length=128, pattern=FIELD_CODE_RE)


class QueryFilter(BaseModel):
    """Một bộ lọc trên field: operator whitelist + giá trị qua bind param."""

    field_id: int = Field(gt=0)
    operator: Literal[
        "=",
        "!=",
        ">",
        "<",
        ">=",
        "<=",
        "BETWEEN",
        "IN",
        "NOT_IN",
        "LIKE_PREFIX",
        "LIKE_SUFFIX",
        "CONTAINS",
        "NOT_CONTAINS",
        "IS_NULL",
        "NOT_NULL",
        "RELATIVE_DATE",
    ]
    value: Any = None

    @model_validator(mode="after")
    def _check_value_shape(self) -> QueryFilter:
        op = self.operator
        val = self.value
        if op in ("IS_NULL", "NOT_NULL"):
            return self
        if op == "BETWEEN":
            if not isinstance(val, list) or len(val) != 2:
                raise ValueError("BETWEEN cần value là danh sách đúng 2 phần tử.")
            return self
        if op in ("IN", "NOT_IN"):
            if not isinstance(val, list) or not val:
                raise ValueError(f"{op} cần value là danh sách không rỗng.")
            return self
        if op == "RELATIVE_DATE":
            if not isinstance(val, str) or val not in RELATIVE_DATE_VALUES:
                raise ValueError(f"RELATIVE_DATE cần value thuộc {RELATIVE_DATE_VALUES}.")
            return self
        if val is None:
            raise ValueError(f"Toán tử {op} cần có value.")
        return self


class FilterGroup(BaseModel):
    """Cây điều kiện AND / OR lồng nhau (A4)."""

    logic: Literal["AND", "OR"] = "AND"
    conditions: list[QueryFilter | FilterGroup] = Field(default_factory=list)


FilterGroup.model_rebuild()


class QueryMeasureSelection(BaseModel):
    """Một measure: có sẵn, ad-hoc field + aggregation, hoặc có filter cục bộ CASE WHEN (A8)."""

    measure_id: int | None = Field(default=None, gt=0)
    field_id: int | None = Field(default=None, gt=0)
    aggregation: Literal["SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"] | None = None
    alias: str | None = Field(default=None, max_length=128, pattern=FIELD_CODE_RE)
    filter: QueryFilter | FilterGroup | None = None

    @model_validator(mode="after")
    def _exactly_one_source(self) -> QueryMeasureSelection:
        if self.measure_id is not None and (self.field_id is not None or self.aggregation is not None):
            raise ValueError("Measure chỉ dùng measure_id hoặc field_id + aggregation, không dùng cả hai.")
        if self.measure_id is None:
            if self.field_id is None or self.aggregation is None:
                raise ValueError("Measure ad-hoc cần đủ field_id và aggregation.")
        return self


class QueryHavingCondition(BaseModel):
    """Điều kiện lọc trên measure sau tổng hợp GROUP BY (HAVING — A3)."""

    measure_id: int | None = Field(default=None, gt=0)
    field_id: int | None = Field(default=None, gt=0)
    aggregation: Literal["SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"] | None = None
    operator: Literal["=", "!=", ">", "<", ">=", "<=", "BETWEEN"]
    value: Any

    @model_validator(mode="after")
    def _validate_target(self) -> QueryHavingCondition:
        if self.measure_id is None and (self.field_id is None or self.aggregation is None):
            raise ValueError("HAVING cần measure_id hoặc đủ field_id + aggregation.")
        if self.operator == "BETWEEN":
            if not isinstance(self.value, list) or len(self.value) != 2:
                raise ValueError("HAVING BETWEEN cần value là danh sách 2 phần tử.")
        elif self.value is None or isinstance(self.value, (list, dict)):
            raise ValueError(f"HAVING {self.operator} cần giá trị số đơn.")
        return self


class QueryCalculation(BaseModel):
    """Phép tính hậu tổng hợp trên kết quả đã GROUP BY: tỉ trọng % hoặc so sánh kỳ (A1)."""

    calc_type: Literal["PCT_OF_TOTAL", "PERIOD_OVER_PERIOD"]
    measure_alias: str = Field(max_length=128, pattern=FIELD_CODE_RE)
    alias: str = Field(max_length=128, pattern=FIELD_CODE_RE)
    partition_by: list[str] = Field(default_factory=list)
    compare_mode: Literal["PREVIOUS_PERIOD", "SAME_PERIOD_LAST_YEAR"] | None = None
    output_metric: Literal["PREVIOUS_VALUE", "DIFF", "PCT_CHANGE"] = "PCT_CHANGE"


class QueryRankSpec(BaseModel):
    """Lấy Top-N trong từng nhóm theo ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...) (A2)."""

    partition_by: list[str] = Field(default_factory=list)
    order_by_alias: str = Field(max_length=128, pattern=FIELD_CODE_RE)
    direction: Literal["ASC", "DESC"] = "DESC"
    top_n: int = Field(ge=1, le=500)


class QuerySort(BaseModel):
    """Sắp xếp theo field hoặc measure đã chọn (theo id hoặc alias)."""

    target_type: Literal["FIELD", "MEASURE"]
    id: int | None = Field(default=None, gt=0)
    alias: str | None = Field(default=None, max_length=128, pattern=FIELD_CODE_RE)
    direction: Literal["ASC", "DESC"] = "ASC"

    @model_validator(mode="after")
    def _needs_target(self) -> QuerySort:
        if self.id is None and not self.alias:
            raise ValueError("Sort cần ít nhất 'id' hoặc 'alias'.")
        return self


class SemanticQueryIntent(BaseModel):
    """Ý định báo cáo: toàn bộ đầu vào của Query Planner."""

    model_version_id: int = Field(gt=0)
    dimensions: list[QueryFieldSelection] = Field(default_factory=list)
    measures: list[QueryMeasureSelection] = Field(default_factory=list)
    filters: list[QueryFilter] = Field(default_factory=list)
    filter_group: FilterGroup | None = None
    having: list[QueryHavingCondition] = Field(default_factory=list)
    calculations: list[QueryCalculation] = Field(default_factory=list)
    rank_spec: QueryRankSpec | None = None
    sorts: list[QuerySort] = Field(default_factory=list)
    visual_type: Literal["TABLE", "MATRIX", "BAR", "LINE", "KPI", "PIE", "DONUT", "TREEMAP", "AREA", "COMBO"] = "TABLE"
    limit: int = Field(default=500, ge=1, le=10000)
    offset: int = Field(default=0, ge=0)
    request_seq: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _needs_selection(self) -> SemanticQueryIntent:
        if not self.dimensions and not self.measures:
            raise ValueError("Intent cần ít nhất một dimension hoặc measure.")
        return self


class SemanticQueryPlan(BaseModel):
    """Kết quả biên dịch: SQL read-only + binds + metadata kế hoạch."""

    sql: str
    binds: dict[str, Any] = Field(default_factory=dict)
    dialect: Literal["ORACLE", "SQLITE"]
    primary_fact_table_id: int | None = None
    tables_used: list[int] = Field(default_factory=list)
    output_columns: list[dict[str, Any]] = Field(default_factory=list)
    rls_applied: bool = False
    warnings: list[str] = Field(default_factory=list)
    row_limit: int = 500
    fetch_extra_row: bool = False
    base_sql: str = ""
    bind_types: dict[str, str] = Field(default_factory=dict)


class SemanticQueryResult(BaseModel):
    """Kết quả thực thi preview: dữ liệu + metadata cột + cờ cắt ngắn."""

    columns: list[dict[str, Any]] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    warning_message: str | None = None
    request_seq: int | None = None
    elapsed_ms: int = 0
