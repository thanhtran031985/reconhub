"""Graph Resolver cho Semantic Query Planner (Task 108 & Task 1012).

Hàm thuần: nhận ``SemanticQueryIntent`` + bundle metadata (dạng trả về của
``load_version_bundle``) và trả ``ResolvedSemanticPlan``. Không đụng DB trực
tiếp, không sinh SQL (việc đó thuộc ``semantic_sql.py``).

Quy tắc đồ thị áp dụng ở đây (ghi rõ trong decisions.md D7):
- Chỉ version ``ACTIVE`` được chạy báo cáo; mọi trạng thái khác đều chặn bằng
  ``MODEL_VERSION_LOCKED`` (kể cả ``VALIDATED``).
- Field ``HIDDEN`` (``field_role == "HIDDEN"`` hoặc ``is_visible == False``)
  không được chọn/lọc/sắp xếp.
- ``RELATIONSHIP_LOOP``: quan hệ tự trỏ vào chính bảng đó, hoặc chu trình
  có hướng (đi theo chiều many -> one rồi quay lại bảng xuất phát).
- ``AMBIGUOUS_PATH``: >= 2 quan hệ active giữa cùng một cặp bảng, hoặc có
  2 đường join khác nhau từ root tới cùng một bảng (diamond).
"""

from __future__ import annotations

from collections import deque
from typing import Any, Literal, NoReturn

from pydantic import BaseModel, Field

from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_model import AST_ALL_OPS, allowed_aggregations_for
from app.schemas.semantic_query import FilterGroup, QueryFilter, SemanticQueryIntent

_MAX_AST_DEPTH = 8
_MAX_FILTER_GROUP_DEPTH = 4


class ResolvedJoinStep(BaseModel):
    """Một bước join trong cây join: parent (đã có trong cây) -> child (mới)."""

    rel_id: int
    rel_name: str
    parent_table_id: int
    child_table_id: int
    parent_column: str
    child_column: str
    cardinality: str
    join_type: str


class ResolvedDim(BaseModel):
    field_id: int
    table_id: int
    source_column: str
    data_type: str
    date_part: str | None = None
    output_alias: str


class ResolvedFilter(BaseModel):
    field_id: int
    table_id: int
    source_column: str
    data_type: str
    operator: str
    value: Any = None


class ResolvedFilterGroup(BaseModel):
    """Cây điều kiện AND/OR đã kiểm chứng whitelist."""

    logic: Literal["AND", "OR"] = "AND"
    conditions: list[ResolvedFilter | ResolvedFilterGroup] = Field(default_factory=list)


ResolvedFilterGroup.model_rebuild()


class ResolvedMeasure(BaseModel):
    measure_id: int | None = None
    code: str
    table_id: int
    base_field_id: int | None = None
    aggregation: str | None = None
    expr: dict[str, Any] | None = None
    output_alias: str
    filter_group: ResolvedFilterGroup | None = None


class ResolvedHaving(BaseModel):
    measure_id: int | None = None
    field_id: int | None = None
    table_id: int
    aggregation: str | None = None
    expr: dict[str, Any] | None = None
    operator: str
    value: Any


class ResolvedCalculation(BaseModel):
    calc_type: Literal["PCT_OF_TOTAL", "PERIOD_OVER_PERIOD"]
    measure_alias: str
    output_alias: str
    partition_by: list[str] = Field(default_factory=list)
    time_dim_alias: str | None = None
    time_date_part: str | None = None
    compare_mode: Literal["PREVIOUS_PERIOD", "SAME_PERIOD_LAST_YEAR"] = "PREVIOUS_PERIOD"
    output_metric: Literal["PREVIOUS_VALUE", "DIFF", "PCT_CHANGE"] = "PCT_CHANGE"
    lag_offset: int = 1


class ResolvedRankSpec(BaseModel):
    partition_by: list[str] = Field(default_factory=list)
    order_by_alias: str
    direction: Literal["ASC", "DESC"] = "DESC"
    top_n: int


class ResolvedRls(BaseModel):
    table_id: int
    column_name: str
    policy_type: str
    scope_attr: str | None = None
    admin_bypass: bool = True


class ResolvedSort(BaseModel):
    target_type: str
    ref_id: int
    direction: str
    output_alias: str


class ResolvedTable(BaseModel):
    """Metadata tối thiểu của một bảng để compiler đủ dữ kiện qualify tên."""

    table_id: int
    source_owner: str = ""
    source_object: str
    alias: str
    table_role: str


class ResolvedField(BaseModel):
    """Metadata tối thiểu của một field để compiler dịch AST FIELD."""

    field_id: int
    table_id: int
    source_column: str
    data_type: str


class ResolvedSemanticPlan(BaseModel):
    """Kế hoạch logic đã duyệt: cây join + các lựa chọn đã phân giải."""

    root_table: dict[str, Any]
    primary_fact_table_id: int | None = None
    tables_used: list[int] = Field(default_factory=list)
    join_steps: list[ResolvedJoinStep] = Field(default_factory=list)
    selected_dims: list[ResolvedDim] = Field(default_factory=list)
    selected_measures: list[ResolvedMeasure] = Field(default_factory=list)
    resolved_filters: list[ResolvedFilter] = Field(default_factory=list)
    resolved_filter_group: ResolvedFilterGroup | None = None
    resolved_having: list[ResolvedHaving] = Field(default_factory=list)
    resolved_calculations: list[ResolvedCalculation] = Field(default_factory=list)
    resolved_rank_spec: ResolvedRankSpec | None = None
    resolved_rls: list[ResolvedRls] = Field(default_factory=list)
    resolved_sorts: list[ResolvedSort] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # Index whitelist để compiler (Bước 3) tự chứa đủ metadata mà không cần
    # bundle gốc: mọi tên bảng/cột/measure nó chạm tới đều phải có trong này.
    table_index: dict[int, ResolvedTable] = Field(default_factory=dict)
    field_index: dict[int, ResolvedField] = Field(default_factory=dict)
    measure_index: dict[int, ResolvedMeasure] = Field(default_factory=dict)


def _fail(code: ErrorCode, message: str) -> NoReturn:
    raise ServiceError(code, message)


def _walk_ast_refs(
    expr: Any,
    fields_by_id: dict[int, dict[str, Any]],
    measures_by_id: dict[int, dict[str, Any]],
    depth: int = 0,
) -> tuple[set[int], set[int]]:
    """Duyệt AST Calculated Measure: trả (field_ids, measure_ids) và kiểm tra whitelist."""
    if depth > _MAX_AST_DEPTH:
        _fail(ErrorCode.VALIDATION_ERROR, "Biểu thức Measure vượt quá độ sâu cho phép (tối đa 8 cấp).")
    if not isinstance(expr, dict):
        _fail(ErrorCode.SQL_NOT_ALLOWED, "Biểu thức Measure phải là cấu trúc JSON AST hợp lệ.")
    op = str(expr.get("op") or "").upper()
    if op not in AST_ALL_OPS:
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử '{op}' không nằm trong danh sách cho phép.")
    if op == "FIELD":
        fid = expr.get("field_id")
        if not isinstance(fid, int) or fid not in fields_by_id:
            _fail(ErrorCode.MODEL_INVALID, "FIELD trong biểu thức không tồn tại trong mô hình.")
        return {int(fid)}, set()
    if op == "MEASURE":
        mid = expr.get("measure_id")
        if not isinstance(mid, int) or mid not in measures_by_id:
            _fail(ErrorCode.MODEL_INVALID, "MEASURE tham chiếu không tồn tại trong mô hình.")
        return set(), {int(mid)}
    if op == "CONST":
        return set(), set()
    if op in ("SUM", "COUNT", "COUNT_DISTINCT", "AVG", "MIN", "MAX"):
        arg = expr.get("arg")
        if arg is None:
            _fail(ErrorCode.VALIDATION_ERROR, f"Hàm {op} thiếu tham số 'arg'.")
        refs = _walk_ast_refs(arg, fields_by_id, measures_by_id, depth + 1)
        if op in ("SUM", "AVG") and isinstance(arg, dict) and str(arg.get("op") or "").upper() == "FIELD":
            f_meta = fields_by_id.get(int(arg["field_id"]))
            if f_meta and str(f_meta["data_type"]).upper() != "NUMBER":
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    f"Hàm {op} chỉ áp dụng cho trường kiểu NUMBER (trường '{f_meta['source_column']}' kiểu {f_meta['data_type']}).",
                )
        return refs
    if op in ("ADD", "SUB", "MUL", "DIV", "DIVIDE"):
        parts: list[Any] = []
        if "left" in expr and "right" in expr:
            parts = [expr["left"], expr["right"]]
        elif isinstance(expr.get("args"), list):
            parts = list(expr["args"])
        else:
            _fail(ErrorCode.VALIDATION_ERROR, f"Phép toán {op} cần đủ 'left'/'right' hoặc 'args'.")
        f_all: set[int] = set()
        m_all: set[int] = set()
        for part in parts:
            f_sub, m_sub = _walk_ast_refs(part, fields_by_id, measures_by_id, depth + 1)
            f_all |= f_sub
            m_all |= m_sub
        return f_all, m_all
    if op == "ROUND":
        digits = expr.get("digits", 0)
        if not isinstance(digits, int) or not 0 <= digits <= 6:
            _fail(ErrorCode.VALIDATION_ERROR, "ROUND.digits phải là số nguyên từ 0 đến 6.")
        return _walk_ast_refs(expr.get("value"), fields_by_id, measures_by_id, depth + 1)
    if op == "COALESCE":
        args = expr.get("args")
        if not isinstance(args, list) or len(args) < 2:
            _fail(ErrorCode.VALIDATION_ERROR, "COALESCE cần ít nhất 2 tham số.")
        f_all = set()
        m_all = set()
        for arg in args:
            f_sub, m_sub = _walk_ast_refs(arg, fields_by_id, measures_by_id, depth + 1)
            f_all |= f_sub
            m_all |= m_sub
        return f_all, m_all
    if op == "CASE":
        branches = expr.get("branches")
        if not isinstance(branches, list) or not branches:
            _fail(ErrorCode.VALIDATION_ERROR, "CASE cần ít nhất một nhánh when/then.")
        f_all = set()
        m_all = set()
        for branch in branches:
            if not isinstance(branch, dict) or "when" not in branch or "then" not in branch:
                _fail(ErrorCode.VALIDATION_ERROR, "Mỗi nhánh CASE cần đủ 'when' và 'then'.")
            for key in ("when", "then"):
                f_sub, m_sub = _walk_ast_refs(branch[key], fields_by_id, measures_by_id, depth + 1)
                f_all |= f_sub
                m_all |= m_sub
        if expr.get("else") is not None:
            f_sub, m_sub = _walk_ast_refs(expr["else"], fields_by_id, measures_by_id, depth + 1)
            f_all |= f_sub
            m_all |= m_sub
        return f_all, m_all
    _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử '{op}' không nằm trong danh sách cho phép.")


def _measure_tables(
    measure: dict[str, Any],
    fields_by_id: dict[int, dict[str, Any]],
    measures_by_id: dict[int, dict[str, Any]],
    stack: tuple[int, ...] = (),
) -> set[int]:
    """Trả tập bảng mà một measure chạm tới; phát hiện vòng tham chiếu MEASURE."""
    mid = int(measure["id"])
    if mid in stack:
        names = " -> ".join(str(measures_by_id[m]["code"]) for m in (*stack, mid))
        _fail(ErrorCode.MODEL_INVALID, f"Measure tham chiếu vòng nhau: {names}.")
    if str(measure["measure_type"]).upper() == "SIMPLE":
        base_id = measure.get("base_field_id")
        if base_id is None or int(base_id) not in fields_by_id:
            _fail(
                ErrorCode.MODEL_INVALID,
                f"Measure '{measure['code']}' thiếu trường gốc hợp lệ.",
            )
        return {int(fields_by_id[int(base_id)]["table_id"])}
    field_ids, measure_ids = _walk_ast_refs(measure.get("expr_json"), fields_by_id, measures_by_id)
    tables = {int(fields_by_id[fid]["table_id"]) for fid in field_ids}
    for ref_id in sorted(measure_ids):
        tables |= _measure_tables(measures_by_id[ref_id], fields_by_id, measures_by_id, (*stack, mid))
    return tables


def _resolve_measure_entry(
    measure: dict[str, Any],
    fields_by_id: dict[int, dict[str, Any]],
    measures_by_id: dict[int, dict[str, Any]],
    output_alias: str,
    filter_group: ResolvedFilterGroup | None = None,
) -> ResolvedMeasure:
    """Dựng ResolvedMeasure cho một measure đã lưu."""
    m_tables = _measure_tables(measure, fields_by_id, measures_by_id)
    anchor_table_id: int
    if measure.get("table_id") is not None:
        anchor_table_id = int(measure["table_id"])
    elif m_tables:
        anchor_table_id = sorted(m_tables)[0]
    else:
        _fail(
            ErrorCode.MODEL_INVALID,
            f"Measure '{measure['code']}' không gắn với bảng nào trong mô hình.",
        )
    return ResolvedMeasure(
        measure_id=int(measure["id"]),
        code=str(measure["code"]),
        table_id=anchor_table_id,
        base_field_id=measure.get("base_field_id"),
        aggregation=measure.get("aggregation"),
        expr=measure.get("expr_json"),
        output_alias=output_alias,
        filter_group=filter_group,
    )


def _collect_referenced_measure_ids(
    expr: Any,
    measures_by_id: dict[int, dict[str, Any]],
    seen: frozenset[int] = frozenset(),
) -> set[int]:
    """Thu thập mọi measure_id được tham chiếu (đệ quy) từ một AST expr."""
    if not isinstance(expr, dict):
        return set()
    found: set[int] = set()
    if str(expr.get("op") or "").upper() == "MEASURE" and isinstance(expr.get("measure_id"), int):
        mid = int(expr["measure_id"])
        if mid in seen:
            return set()
        found.add(mid)
        ref = measures_by_id.get(mid)
        if ref is not None and str(ref["measure_type"]).upper() == "CALCULATED":
            found |= _collect_referenced_measure_ids(ref.get("expr_json"), measures_by_id, seen | {mid})
    for value in expr.values():
        if isinstance(value, dict):
            found |= _collect_referenced_measure_ids(value, measures_by_id, seen)
        elif isinstance(value, list):
            for item in value:
                found |= _collect_referenced_measure_ids(item, measures_by_id, seen)
    return found


def _ast_has_agg_or_measure(expr: Any) -> bool:
    """Kiểm tra AST Calculated Measure có chứa hàm tổng hợp hoặc tham chiếu measure khác không."""
    if not isinstance(expr, dict):
        return False
    op = str(expr.get("op") or "").upper()
    if op in ("SUM", "COUNT", "COUNT_DISTINCT", "AVG", "MIN", "MAX", "MEASURE"):
        return True
    for value in expr.values():
        if isinstance(value, dict) and _ast_has_agg_or_measure(value):
            return True
        if isinstance(value, list) and any(_ast_has_agg_or_measure(item) for item in value):
            return True
    return False


def _ast_has_sum_avg_on_table(
    expr: Any,
    target_tid: int,
    fields_by_id: dict[int, dict[str, Any]],
    measures_by_id: dict[int, dict[str, Any]],
    seen_mids: frozenset[int] = frozenset(),
    *,
    in_sum_avg: bool = False,
) -> bool:
    if not isinstance(expr, dict):
        return False
    op = str(expr.get("op") or "").upper()
    if op in ("SUM", "AVG"):
        return _ast_has_sum_avg_on_table(
            expr.get("arg"), target_tid, fields_by_id, measures_by_id, seen_mids, in_sum_avg=True
        )
    if op == "FIELD":
        if not in_sum_avg:
            return False
        fid = expr.get("field_id")
        fld = fields_by_id.get(int(fid)) if isinstance(fid, int) else None
        return fld is not None and int(fld["table_id"]) == target_tid
    if op == "MEASURE":
        mid = expr.get("measure_id")
        if not isinstance(mid, int) or int(mid) in seen_mids:
            return False
        m = measures_by_id.get(int(mid))
        if m is None:
            return False
        if str(m.get("measure_type") or "").upper() == "SIMPLE":
            bfid = m.get("base_field_id")
            if bfid is None or int(bfid) not in fields_by_id:
                return False
            m_tid = int(fields_by_id[int(bfid)]["table_id"])
            m_agg = str(m.get("aggregation") or "").upper()
            return m_tid == target_tid and (in_sum_avg or m_agg in ("SUM", "AVG"))
        return _ast_has_sum_avg_on_table(
            m.get("expr_json"),
            target_tid,
            fields_by_id,
            measures_by_id,
            seen_mids | {int(mid)},
            in_sum_avg=in_sum_avg,
        )
    for value in expr.values():
        if isinstance(value, dict) and _ast_has_sum_avg_on_table(
            value, target_tid, fields_by_id, measures_by_id, seen_mids, in_sum_avg=in_sum_avg
        ):
            return True
        if isinstance(value, list) and any(
            _ast_has_sum_avg_on_table(item, target_tid, fields_by_id, measures_by_id, seen_mids, in_sum_avg=in_sum_avg)
            for item in value
        ):
            return True
    return False


def _measure_has_sum_avg_on_table(
    res_m: ResolvedMeasure,
    target_tid: int,
    fields_by_id: dict[int, dict[str, Any]],
    measures_by_id: dict[int, dict[str, Any]],
) -> bool:
    if res_m.expr is None:
        return res_m.table_id == target_tid and str(res_m.aggregation or "").upper() in ("SUM", "AVG")
    return _ast_has_sum_avg_on_table(res_m.expr, target_tid, fields_by_id, measures_by_id)


def _check_agg_allowed(agg: str, field: dict[str, Any]) -> None:
    """Khóa aggregation không hợp lệ theo DATA_TYPE (vd SUM trên STRING)."""
    allowed = allowed_aggregations_for(str(field["data_type"]))
    if str(agg).upper() not in allowed:
        _fail(
            ErrorCode.VALIDATION_ERROR,
            f"Hàm {str(agg).upper()} không áp dụng cho trường '{field['source_column']}' kiểu {field['data_type']} "
            f"(chỉ cho phép: {', '.join(allowed)}).",
        )


def _check_visible(field: dict[str, Any], table: dict[str, Any] | None = None) -> None:
    """Khóa field HIDDEN (field_role/is_visible) và bảng đang bị ẩn (is_hidden)."""
    if table is not None and table.get("is_hidden"):
        _fail(
            ErrorCode.VALIDATION_ERROR,
            f"Bảng '{table['alias']}' đã ẩn trong mô hình, không thể chọn/lọc trực tiếp trường '{field['source_column']}'.",
        )
    if str(field["field_role"]).upper() == "HIDDEN" or not field.get("is_visible", True):
        _fail(
            ErrorCode.VALIDATION_ERROR,
            f"Trường '{field['source_column']}' đã ẩn trong mô hình, không thể chọn/lọc/sắp xếp.",
        )


def _validate_filter_value(value: Any) -> None:
    """Giá trị lọc chỉ được là scalar hoặc danh sách scalar (chặn dict lồng nhau)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return
    if isinstance(value, list):
        for item in value:
            if item is None or isinstance(item, (bool, int, float, str)):
                continue
            _fail(ErrorCode.VALIDATION_ERROR, "Giá trị lọc phải là số, chuỗi, hoặc danh sách các giá trị đơn giản.")
        return
    _fail(ErrorCode.VALIDATION_ERROR, "Giá trị lọc phải là số, chuỗi, hoặc danh sách các giá trị đơn giản.")


def _resolve_single_filter(
    flt: QueryFilter,
    fields_by_id: dict[int, dict[str, Any]],
    tables_by_id: dict[int, dict[str, Any]],
    flat_collector: list[ResolvedFilter],
) -> ResolvedFilter:
    field = fields_by_id.get(int(flt.field_id))
    if field is None:
        _fail(ErrorCode.MODEL_INVALID, f"Trường #{flt.field_id} không tồn tại trong mô hình.")
    tbl = tables_by_id.get(int(field["table_id"]))
    _check_visible(field, tbl)
    _validate_filter_value(flt.value)
    if flt.operator == "RELATIVE_DATE" and str(field["data_type"]).upper() not in ("DATE", "DATETIME"):
        _fail(
            ErrorCode.VALIDATION_ERROR,
            f"RELATIVE_DATE chỉ áp dụng cho trường kiểu DATE/DATETIME (trường '{field['source_column']}' kiểu {field['data_type']}).",
        )
    rflt = ResolvedFilter(
        field_id=int(flt.field_id),
        table_id=int(field["table_id"]),
        source_column=str(field["source_column"]),
        data_type=str(field["data_type"]),
        operator=str(flt.operator),
        value=flt.value,
    )
    flat_collector.append(rflt)
    return rflt


def _resolve_filter_node(
    node: QueryFilter | FilterGroup,
    fields_by_id: dict[int, dict[str, Any]],
    tables_by_id: dict[int, dict[str, Any]],
    flat_collector: list[ResolvedFilter],
    depth: int = 0,
) -> ResolvedFilterGroup:
    if depth > _MAX_FILTER_GROUP_DEPTH:
        _fail(ErrorCode.VALIDATION_ERROR, "Cây điều kiện lọc (AND/OR) vượt quá 4 cấp lồng nhau.")
    if isinstance(node, QueryFilter):
        rflt = _resolve_single_filter(node, fields_by_id, tables_by_id, flat_collector)
        return ResolvedFilterGroup(logic="AND", conditions=[rflt])
    resolved_children: list[ResolvedFilter | ResolvedFilterGroup] = []
    for child in node.conditions:
        if isinstance(child, QueryFilter):
            resolved_children.append(_resolve_single_filter(child, fields_by_id, tables_by_id, flat_collector))
        else:
            resolved_children.append(_resolve_filter_node(child, fields_by_id, tables_by_id, flat_collector, depth + 1))
    return ResolvedFilterGroup(logic=node.logic, conditions=resolved_children)


def resolve_semantic_plan(intent: SemanticQueryIntent, bundle: dict[str, Any]) -> ResolvedSemanticPlan:
    """Phân giải SemanticQueryIntent trên bundle metadata thành kế hoạch logic.

    Ném ServiceError với mã lỗi tiếng Việt khi intent vi phạm quy tắc ngữ nghĩa.
    """
    version = bundle.get("version") or {}
    if str(version.get("status") or "").upper() != "ACTIVE":
        _fail(
            ErrorCode.MODEL_VERSION_LOCKED,
            "Chỉ phiên bản mô hình đã phát hành (ACTIVE) mới được dùng để chạy báo cáo.",
        )

    tables: list[dict[str, Any]] = list(bundle.get("tables") or [])
    tables_by_id = {int(t["id"]): t for t in tables}
    fields_by_id: dict[int, dict[str, Any]] = {}
    for table in tables:
        for f in table.get("fields") or []:
            fields_by_id[int(f["id"])] = f
    measures_by_id = {int(m["id"]): m for m in (bundle.get("measures") or [])}

    # --- Phân giải dimensions ---
    selected_dims: list[ResolvedDim] = []
    for dim in intent.dimensions:
        field = fields_by_id.get(int(dim.field_id))
        if field is None:
            _fail(ErrorCode.MODEL_INVALID, f"Trường #{dim.field_id} không tồn tại trong mô hình.")
        tbl = tables_by_id.get(int(field["table_id"]))
        _check_visible(field, tbl)
        if dim.date_part is not None and str(field["data_type"]).upper() not in ("DATE", "DATETIME"):
            _fail(
                ErrorCode.VALIDATION_ERROR,
                f"Cắt phần ngày ({dim.date_part}) chỉ áp dụng cho trường kiểu DATE/DATETIME "
                f"(trường '{field['source_column']}' kiểu {field['data_type']}).",
            )
        selected_dims.append(
            ResolvedDim(
                field_id=int(dim.field_id),
                table_id=int(field["table_id"]),
                source_column=str(field["source_column"]),
                data_type=str(field["data_type"]),
                date_part=dim.date_part,
                output_alias=dim.alias or str(field["field_code"]),
            )
        )

    # --- Phân giải measures (hỗ trợ filtered measure CASE WHEN) ---
    selected_measures: list[ResolvedMeasure] = []
    measure_tables: dict[int, set[int]] = {}
    measure_filter_tables: set[int] = set()
    for sel in intent.measures:
        m_flt_group: ResolvedFilterGroup | None = None
        if sel.filter is not None:
            m_flat: list[ResolvedFilter] = []
            m_flt_group = _resolve_filter_node(sel.filter, fields_by_id, tables_by_id, m_flat)
            measure_filter_tables |= {f.table_id for f in m_flat}
        if sel.measure_id is not None:
            measure = measures_by_id.get(int(sel.measure_id))
            if measure is None:
                _fail(ErrorCode.MODEL_INVALID, f"Measure #{sel.measure_id} không tồn tại trong mô hình.")
            if m_flt_group is not None and str(measure.get("measure_type") or "").upper() == "CALCULATED":
                if not _ast_has_agg_or_measure(measure.get("expr_json")):
                    _fail(
                        ErrorCode.VALIDATION_ERROR,
                        f"Measure tính toán '{measure['code']}' không chứa hàm tổng hợp nên không thể gắn bộ lọc cục bộ.",
                    )
            m_tables = _measure_tables(measure, fields_by_id, measures_by_id)
            measure_tables[int(sel.measure_id)] = m_tables
            selected_measures.append(
                _resolve_measure_entry(
                    measure,
                    fields_by_id,
                    measures_by_id,
                    sel.alias or str(measure["code"]),
                    filter_group=m_flt_group,
                )
            )
        else:
            field = fields_by_id.get(int(sel.field_id or 0))
            if field is None:
                _fail(ErrorCode.MODEL_INVALID, f"Trường #{sel.field_id} không tồn tại trong mô hình.")
            tbl = tables_by_id.get(int(field["table_id"]))
            _check_visible(field, tbl)
            _check_agg_allowed(str(sel.aggregation), field)
            selected_measures.append(
                ResolvedMeasure(
                    measure_id=None,
                    code=str(field["field_code"]),
                    table_id=int(field["table_id"]),
                    base_field_id=int(field["id"]),
                    aggregation=str(sel.aggregation),
                    expr=None,
                    output_alias=sel.alias or str(field["field_code"]),
                    filter_group=m_flt_group,
                )
            )

    for res in selected_measures:
        if res.measure_id is not None:
            measure = measures_by_id[int(res.measure_id)]
            if str(measure["measure_type"]).upper() == "SIMPLE" and measure.get("base_field_id") is not None:
                base = fields_by_id.get(int(measure["base_field_id"]))
                if base is not None and measure.get("aggregation"):
                    _check_agg_allowed(str(measure["aggregation"]), base)

    # --- Phân giải filters & filter_group (AND/OR) ---
    resolved_filters: list[ResolvedFilter] = []
    flat_items: list[ResolvedFilter] = []
    for flt in intent.filters:
        _resolve_single_filter(flt, fields_by_id, tables_by_id, flat_items)

    resolved_filter_group: ResolvedFilterGroup | None = None
    if intent.filter_group is not None and intent.filter_group.conditions:
        grp = _resolve_filter_node(intent.filter_group, fields_by_id, tables_by_id, resolved_filters)
        if flat_items:
            resolved_filter_group = ResolvedFilterGroup(logic="AND", conditions=[*flat_items, grp])
            resolved_filters = [*flat_items, *resolved_filters]
        else:
            resolved_filter_group = grp
    else:
        resolved_filters = flat_items

    # --- Phân giải HAVING ---
    resolved_having: list[ResolvedHaving] = []
    having_tables: set[int] = set()
    referenced_having_measures: set[int] = set()
    for h in intent.having:
        if h.operator == "BETWEEN":
            if h.value[0] is None or h.value[1] is None or isinstance(h.value[0], (list, dict)) or isinstance(h.value[1], (list, dict)):
                _fail(ErrorCode.VALIDATION_ERROR, "HAVING BETWEEN cần 2 giá trị số hợp lệ.")
        if h.measure_id is not None:
            measure = measures_by_id.get(int(h.measure_id))
            if measure is None:
                _fail(ErrorCode.MODEL_INVALID, f"Measure #{h.measure_id} trong HAVING không tồn tại trong mô hình.")
            m_tables = _measure_tables(measure, fields_by_id, measures_by_id)
            having_tables |= m_tables
            referenced_having_measures.add(int(h.measure_id))
            if str(measure["measure_type"]).upper() == "CALCULATED":
                referenced_having_measures |= _collect_referenced_measure_ids(measure.get("expr_json"), measures_by_id)
            resolved_having.append(
                ResolvedHaving(
                    measure_id=int(h.measure_id),
                    table_id=int(measure["table_id"]) if measure.get("table_id") is not None else sorted(m_tables)[0],
                    aggregation=measure.get("aggregation"),
                    expr=measure.get("expr_json"),
                    operator=str(h.operator),
                    value=h.value,
                )
            )
        else:
            field = fields_by_id.get(int(h.field_id or 0))
            if field is None:
                _fail(ErrorCode.MODEL_INVALID, f"Trường #{h.field_id} trong HAVING không tồn tại trong mô hình.")
            tbl = tables_by_id.get(int(field["table_id"]))
            _check_visible(field, tbl)
            _check_agg_allowed(str(h.aggregation), field)
            having_tables.add(int(field["table_id"]))
            resolved_having.append(
                ResolvedHaving(
                    field_id=int(field["id"]),
                    table_id=int(field["table_id"]),
                    aggregation=str(h.aggregation),
                    operator=str(h.operator),
                    value=h.value,
                )
            )

    # --- Alias đầu ra không được trùng (không phân biệt hoa/thường) ---
    base_aliases = [d.output_alias for d in selected_dims] + [m.output_alias for m in selected_measures]
    seen_upper: set[str] = set()
    for alias in base_aliases:
        upper = alias.upper()
        if upper in seen_upper:
            _fail(ErrorCode.VALIDATION_ERROR, f"Tên cột đầu ra '{alias}' bị trùng, hãy đặt alias khác nhau.")
        seen_upper.add(upper)

    dim_alias_map = {d.output_alias.upper(): d for d in selected_dims}
    measure_alias_map = {m.output_alias.upper(): m for m in selected_measures}

    # --- Phân giải calculations (PCT_OF_TOTAL & PERIOD_OVER_PERIOD) ---
    resolved_calculations: list[ResolvedCalculation] = []
    for calc in intent.calculations:
        c_upper = calc.alias.upper()
        if c_upper in seen_upper:
            _fail(ErrorCode.VALIDATION_ERROR, f"Alias phép tính '{calc.alias}' bị trùng với cột khác.")
        seen_upper.add(c_upper)
        m_ref = measure_alias_map.get(calc.measure_alias.upper())
        if m_ref is None:
            _fail(
                ErrorCode.VALIDATION_ERROR,
                f"Phép tính '{calc.alias}' tham chiếu measure_alias '{calc.measure_alias}' chưa có trong measures.",
            )
        part_cols: list[str] = []
        for p in calc.partition_by:
            d_ref = dim_alias_map.get(p.upper())
            if d_ref is None:
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    f"partition_by '{p}' trong '{calc.alias}' phải là alias của dimension đã chọn.",
                )
            part_cols.append(d_ref.output_alias)

        time_dim_alias: str | None = None
        time_date_part: str | None = None
        if calc.calc_type == "PERIOD_OVER_PERIOD":
            date_dims = [
                d
                for d in selected_dims
                if d.date_part is not None or str(d.data_type).upper() in ("DATE", "DATETIME")
            ]
            if not date_dims:
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    "So sánh kỳ (PERIOD_OVER_PERIOD) yêu cầu có ít nhất một dimension ngày/tháng/quý/năm.",
                )
            target_time_dim = date_dims[-1]
            time_dim_alias = target_time_dim.output_alias
            time_date_part = target_time_dim.date_part
            if not part_cols:
                part_cols = [d.output_alias for d in selected_dims if d.output_alias != time_dim_alias]
            if (calc.compare_mode or "PREVIOUS_PERIOD") == "SAME_PERIOD_LAST_YEAR":
                lag_by_part = {"MONTH": 12, "QUARTER": 4, "YEAR": 1}
                date_part = str(target_time_dim.date_part or "").upper()
                if date_part not in lag_by_part:
                    _fail(
                        ErrorCode.VALIDATION_ERROR,
                        "So sánh cùng kỳ năm trước cần dimension thời gian theo tháng/quý/năm.",
                    )
                lag_offset = lag_by_part[date_part]
            else:
                lag_offset = 1
        else:
            lag_offset = 1

        resolved_calculations.append(
            ResolvedCalculation(
                calc_type=calc.calc_type,
                measure_alias=m_ref.output_alias,
                output_alias=calc.alias,
                partition_by=part_cols,
                time_dim_alias=time_dim_alias,
                time_date_part=time_date_part,
                compare_mode=calc.compare_mode or "PREVIOUS_PERIOD",
                output_metric=calc.output_metric,
                lag_offset=lag_offset,
            )
        )

    # --- Phân giải rank_spec (Top-N mỗi nhóm) ---
    canonical_alias_map: dict[str, str] = {
        **{d.output_alias.upper(): d.output_alias for d in selected_dims},
        **{m.output_alias.upper(): m.output_alias for m in selected_measures},
        **{c.output_alias.upper(): c.output_alias for c in resolved_calculations},
    }
    resolved_rank_spec: ResolvedRankSpec | None = None
    if intent.rank_spec is not None:
        rk = intent.rank_spec
        canonical_order_alias = canonical_alias_map.get(rk.order_by_alias.upper())
        if canonical_order_alias is None:
            _fail(
                ErrorCode.VALIDATION_ERROR,
                f"rank_spec.order_by_alias '{rk.order_by_alias}' phải thuộc các cột/chỉ số đầu ra đã chọn.",
            )
        rk_parts: list[str] = []
        for p in rk.partition_by:
            d_ref = dim_alias_map.get(p.upper())
            if d_ref is None:
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    f"rank_spec.partition_by '{p}' phải thuộc dimensions đã chọn.",
                )
            rk_parts.append(d_ref.output_alias)
        resolved_rank_spec = ResolvedRankSpec(
            partition_by=rk_parts,
            order_by_alias=canonical_order_alias,
            direction=rk.direction,
            top_n=int(rk.top_n),
        )
    # --- Phân giải sorts (chỉ được sắp xếp theo trường/measure/calculation đã chọn) ---
    dim_alias_by_field = {d.field_id: d.output_alias for d in selected_dims}
    dim_alias_by_name = {d.output_alias.upper(): d.output_alias for d in selected_dims}
    measure_alias_by_id = {m.measure_id: m.output_alias for m in selected_measures if m.measure_id is not None}
    adhoc_by_field: dict[int, list[str]] = {}
    for m in selected_measures:
        if m.measure_id is None and m.base_field_id is not None:
            adhoc_by_field.setdefault(int(m.base_field_id), []).append(m.output_alias)
    measure_alias_by_name = {m.output_alias.upper(): m.output_alias for m in selected_measures}
    calc_alias_by_name = {c.output_alias.upper(): c.output_alias for c in resolved_calculations}
    resolved_sorts: list[ResolvedSort] = []
    for sort in intent.sorts:
        sort_alias: str | None = None
        if sort.target_type == "FIELD":
            if sort.alias:
                sort_alias = dim_alias_by_name.get(sort.alias.upper())
            elif sort.id is not None:
                sort_alias = dim_alias_by_field.get(int(sort.id))
            if sort_alias is None:
                ref_label = f"'{sort.alias}'" if sort.alias else f"#{sort.id}"
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    f"Sắp xếp theo trường {ref_label} chưa được chọn làm dimension.",
                )
        else:
            if sort.alias:
                sort_alias = measure_alias_by_name.get(sort.alias.upper()) or calc_alias_by_name.get(sort.alias.upper())
            elif sort.id is not None:
                sort_alias = measure_alias_by_id.get(int(sort.id))
                if sort_alias is None:
                    matches = adhoc_by_field.get(int(sort.id), [])
                    if len(matches) == 1:
                        sort_alias = matches[0]
                    elif len(matches) > 1:
                        _fail(
                            ErrorCode.VALIDATION_ERROR,
                            f"Có nhiều measure ad-hoc trên trường #{sort.id}; hãy chỉ định 'alias' khi sắp xếp.",
                        )
            if sort_alias is None:
                ref_label = f"'{sort.alias}'" if sort.alias else f"#{sort.id}"
                _fail(
                    ErrorCode.VALIDATION_ERROR,
                    f"Sắp xếp theo measure {ref_label} chưa được chọn.",
                )
        resolved_sorts.append(
            ResolvedSort(
                target_type=str(sort.target_type),
                ref_id=int(sort.id or 0),
                direction=str(sort.direction),
                output_alias=str(sort_alias),
            )
        )

    # --- Tập bảng tham gia ---
    involved: set[int] = set()
    involved |= {d.table_id for d in selected_dims}
    for res in selected_measures:
        if res.measure_id is not None:
            involved |= measure_tables[int(res.measure_id)]
        else:
            involved.add(res.table_id)
    involved |= {f.table_id for f in resolved_filters}
    involved |= measure_filter_tables
    involved |= having_tables

    fact_tables = sorted(tid for tid in involved if str(tables_by_id[tid]["table_role"]).upper() == "FACT")
    primary_fact_table_id: int | None = None
    if len(fact_tables) >= 2:
        by_fact: dict[int, list[str]] = {}
        for res in selected_measures:
            m_tables = measure_tables[int(res.measure_id)] if res.measure_id is not None else {res.table_id}
            for tid in m_tables:
                if tid in fact_tables:
                    by_fact.setdefault(tid, []).append(res.output_alias)
        for rdim in selected_dims:
            if rdim.table_id in fact_tables:
                by_fact.setdefault(rdim.table_id, []).append(rdim.output_alias)
        parts = []
        for tid in fact_tables:
            table = tables_by_id[tid]
            grain = str(table.get("grain_desc") or ", ".join(table.get("grain_keys") or []) or "?")
            names = ", ".join(sorted(set(by_fact.get(tid, []))))
            parts.append(f"'{names}' thuộc Fact '{table['alias']}' (grain: {grain})")
        _fail(
            ErrorCode.MULTI_FACT_NOT_ALLOWED,
            "Không thể dùng 2 bảng Fact trong cùng một visual: "
            + "; ".join(parts)
            + ". V1 chỉ cho 1 Fact chính mỗi visual.",
        )
    if len(fact_tables) == 1:
        primary_fact_table_id = fact_tables[0]

    # --- Chọn root (anchor) ---
    if primary_fact_table_id is not None:
        root_table_id = primary_fact_table_id
    elif selected_measures:
        first = selected_measures[0]
        root_table_id = first.table_id
    else:
        root_table_id = selected_dims[0].table_id
    root_table = tables_by_id[root_table_id]

    # --- Mở rộng bảng trung gian (Snowflake / Bridge theo hướng *:1 từ root -> involved) ---
    rels = [r for r in (bundle.get("relationships") or []) if r.get("is_active")]
    for rel in rels:
        from_id = int(rel["from_table_id"])
        to_id = int(rel["to_table_id"])
        if from_id == to_id and from_id in involved:
            _fail(
                ErrorCode.RELATIONSHIP_LOOP,
                f"Quan hệ '{rel['name']}' tự trỏ vào cùng một bảng '{tables_by_id[from_id]['alias']}'.",
            )

    fwd_non_fact: dict[int, list[int]] = {}
    for rel in rels:
        from_id = int(rel["from_table_id"])
        to_id = int(rel["to_table_id"])
        if from_id == to_id or to_id not in tables_by_id or from_id not in tables_by_id:
            continue
        if to_id != root_table_id and str(tables_by_id[to_id]["table_role"]).upper() == "FACT" and to_id not in involved:
            continue
        fwd_non_fact.setdefault(from_id, []).append(to_id)

    reachable_fwd: set[int] = {root_table_id}
    q_fwd: deque[int] = deque([root_table_id])
    while q_fwd:
        cur = q_fwd.popleft()
        for nxt in fwd_non_fact.get(cur, []):
            if nxt not in reachable_fwd:
                reachable_fwd.add(nxt)
                q_fwd.append(nxt)

    rev_in_reach: dict[int, list[int]] = {}
    for src, targets in fwd_non_fact.items():
        if src not in reachable_fwd:
            continue
        for tgt in targets:
            if tgt in reachable_fwd:
                rev_in_reach.setdefault(tgt, []).append(src)

    ancestors: set[int] = set()
    q_rev: deque[int] = deque(tid for tid in involved if tid in reachable_fwd)
    while q_rev:
        cur = q_rev.popleft()
        if cur in ancestors:
            continue
        ancestors.add(cur)
        for prev in rev_in_reach.get(cur, []):
            if prev not in ancestors:
                q_rev.append(prev)
    subgraph_tables = involved | ancestors

    # --- Đồ thị quan hệ active giữa các bảng tham gia (kể cả trung gian) ---
    fields_by_table_col: dict[tuple[int, str], dict[str, Any]] = {
        (int(t["id"]), str(f["source_column"]).upper()): f for t in tables for f in (t.get("fields") or [])
    }
    edges: list[dict[str, Any]] = []
    for rel in rels:
        from_id = int(rel["from_table_id"])
        to_id = int(rel["to_table_id"])
        if from_id not in subgraph_tables or to_id not in subgraph_tables:
            continue
        if from_id == to_id:
            _fail(
                ErrorCode.RELATIONSHIP_LOOP,
                f"Quan hệ '{rel['name']}' tự trỏ vào cùng một bảng '{tables_by_id[from_id]['alias']}'.",
            )
        if (from_id, str(rel["from_column"]).upper()) not in fields_by_table_col:
            _fail(
                ErrorCode.MODEL_INVALID,
                f"Quan hệ '{rel['name']}' trỏ tới cột không tồn tại: {tables_by_id[from_id]['alias']}.{rel['from_column']}.",
            )
        if (to_id, str(rel["to_column"]).upper()) not in fields_by_table_col:
            _fail(
                ErrorCode.MODEL_INVALID,
                f"Quan hệ '{rel['name']}' trỏ tới cột không tồn tại: {tables_by_id[to_id]['alias']}.{rel['to_column']}.",
            )
        edges.append(rel)

    pair_rels: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for rel in edges:
        a, b = int(rel["from_table_id"]), int(rel["to_table_id"])
        pair: tuple[int, int] = (a, b) if a <= b else (b, a)
        pair_rels.setdefault(pair, []).append(rel)
    for (t1, t2), dup_rels in pair_rels.items():
        if len(dup_rels) > 1:
            names = ", ".join(f"'{r['name']}'" for r in dup_rels)
            _fail(
                ErrorCode.AMBIGUOUS_PATH,
                f"Có {len(dup_rels)} quan hệ cùng kích hoạt giữa '{tables_by_id[t1]['alias']}' và "
                f"'{tables_by_id[t2]['alias']}' ({names}); hãy chỉ giữ 1 quan hệ active.",
            )

    directed_adj: dict[int, list[tuple[int, dict[str, Any]]]] = {tid: [] for tid in subgraph_tables}
    for rel in edges:
        directed_adj[int(rel["from_table_id"])].append((int(rel["to_table_id"]), rel))
    color: dict[int, int] = {tid: 0 for tid in subgraph_tables}
    cycle_rel: dict[str, Any] = {}

    def _dfs_directed(node: int) -> bool:
        color[node] = 1
        for nxt, rel in directed_adj.get(node, []):
            if color[nxt] == 1:
                cycle_rel.update(rel)
                return True
            if color[nxt] == 0 and _dfs_directed(nxt):
                return True
        color[node] = 2
        return False

    for tid in sorted(subgraph_tables):
        if color[tid] == 0 and _dfs_directed(tid):
            _fail(
                ErrorCode.RELATIONSHIP_LOOP,
                f"Phát hiện vòng lặp quan hệ (loop) đi qua '{cycle_rel.get('name')}'.",
            )

    # --- BFS xây cây join từ root ---
    adjacency: dict[int, list[tuple[int, dict[str, Any]]]] = {tid: [] for tid in subgraph_tables}
    for rel in edges:
        a, b = int(rel["from_table_id"]), int(rel["to_table_id"])
        adjacency[a].append((b, rel))
        adjacency[b].append((a, rel))
    visited: dict[int, int | None] = {root_table_id: None}
    parent_edge: dict[int, dict[str, Any] | None] = {root_table_id: None}
    order: list[int] = [root_table_id]
    queue: deque[int] = deque([root_table_id])
    join_steps: list[ResolvedJoinStep] = []
    while queue:
        node = queue.popleft()
        for neighbor, rel in adjacency.get(node, []):
            if neighbor not in visited:
                visited[neighbor] = node
                parent_edge[neighbor] = rel
                order.append(neighbor)
                queue.append(neighbor)
                raw_card = str(rel["cardinality"] or "").upper()
                if raw_card == "ONE_TO_ONE":
                    effective_card = "ONE_TO_ONE"
                elif int(rel["from_table_id"]) == node:
                    effective_card = raw_card
                elif raw_card == "MANY_TO_ONE":
                    effective_card = "ONE_TO_MANY"
                elif raw_card == "ONE_TO_MANY":
                    effective_card = "MANY_TO_ONE"
                else:
                    effective_card = raw_card
                if int(rel["from_table_id"]) == node:
                    parent_col, child_col = str(rel["from_column"]), str(rel["to_column"])
                else:
                    parent_col, child_col = str(rel["to_column"]), str(rel["from_column"])
                join_steps.append(
                    ResolvedJoinStep(
                        rel_id=int(rel["id"]),
                        rel_name=str(rel["name"]),
                        parent_table_id=node,
                        child_table_id=neighbor,
                        parent_column=parent_col,
                        child_column=child_col,
                        cardinality=effective_card,
                        join_type=str(rel["join_type"]),
                    )
                )
            elif parent_edge.get(node) is rel or parent_edge.get(neighbor) is rel:
                continue
            else:
                other = parent_edge.get(neighbor)
                names = f"'{rel['name']}'"
                if other is not None:
                    names += f" và '{other['name']}'"
                _fail(
                    ErrorCode.AMBIGUOUS_PATH,
                    f"Có 2 đường join khác nhau từ '{root_table['alias']}' tới "
                    f"'{tables_by_id[neighbor]['alias']}' ({names}); hãy chỉ giữ 1 đường active.",
                )
    missing = sorted(involved - set(visited))
    if missing:
        names = ", ".join(f"'{tables_by_id[tid]['alias']}'" for tid in missing)
        _fail(
            ErrorCode.MODEL_INVALID,
            f"Không thể nối bảng {names} vào cây join từ '{root_table['alias']}': thiếu quan hệ active.",
        )

    # --- RLS áp dụng cho TẤT CẢ bảng tham gia truy vấn (kể cả bảng nối trung gian) ---
    used_set = set(order)
    resolved_rls: list[ResolvedRls] = []
    for policy in bundle.get("rls_policies") or []:
        if not policy.get("is_active"):
            continue
        if int(policy["table_id"]) not in used_set:
            continue
        resolved_rls.append(
            ResolvedRls(
                table_id=int(policy["table_id"]),
                column_name=str(policy["column_name"]),
                policy_type=str(policy["policy_type"]),
                scope_attr=policy.get("scope_attr"),
                admin_bypass=bool(policy.get("admin_bypass", True)),
            )
        )

    # --- Cảnh báo (bao gồm phát hiện fan-out 1:N) ---
    warnings: list[str] = []
    for tid in sorted(used_set):
        if str(tables_by_id[tid]["table_role"]).upper() == "UNCLASSIFIED":
            warnings.append(f"Bảng '{tables_by_id[tid]['alias']}' chưa phân loại Role (UNCLASSIFIED).")
    for rflt in resolved_filters:
        field = fields_by_id[int(rflt.field_id)]
        if not field.get("is_filterable", True):
            warnings.append(f"Trường '{field['source_column']}' không đánh dấu Filterable nhưng vẫn dùng làm bộ lọc.")

    for calc_r in resolved_calculations:
        if calc_r.calc_type == "PERIOD_OVER_PERIOD" and calc_r.time_date_part is None:
            warnings.append(
                "So sánh kỳ (PERIOD_OVER_PERIOD) trên cột ngày chưa gộp theo DAY/MONTH/QUARTER/YEAR "
                "sẽ so với dòng liền trước có dữ liệu."
            )

    for step in join_steps:
        card = str(step.cardinality or "").upper()
        p_alias = tables_by_id[step.parent_table_id]["alias"]
        c_alias = tables_by_id[step.child_table_id]["alias"]
        if card == "ONE_TO_MANY":
            parent_sum_avg = [
                m.output_alias
                for m in selected_measures
                if _measure_has_sum_avg_on_table(m, step.parent_table_id, fields_by_id, measures_by_id)
            ]
            if parent_sum_avg:
                warnings.append(
                    f"Cảnh báo fan-out 1:N giữa '{p_alias}' và '{c_alias}': chỉ số {', '.join(parent_sum_avg)} có thể bị nhân bản dòng khi JOIN."
                )
        elif card == "MANY_TO_ONE":
            child_sum_avg = [
                m.output_alias
                for m in selected_measures
                if _measure_has_sum_avg_on_table(m, step.child_table_id, fields_by_id, measures_by_id)
            ]
            if child_sum_avg:
                warnings.append(
                    f"Cảnh báo fan-out N:1 giữa '{p_alias}' và '{c_alias}': chỉ số {', '.join(child_sum_avg)} trên bảng đầu '1' có thể bị nhân bản theo số dòng của '{p_alias}'."
                )

    # --- Index whitelist cho compiler (Bước 3) ---
    referenced_measure_ids: set[int] = set(referenced_having_measures)
    for res in selected_measures:
        if res.measure_id is not None:
            referenced_measure_ids.add(int(res.measure_id))
            src = measures_by_id[int(res.measure_id)]
            if str(src["measure_type"]).upper() == "CALCULATED":
                referenced_measure_ids |= _collect_referenced_measure_ids(src.get("expr_json"), measures_by_id)
    measure_index: dict[int, ResolvedMeasure] = {}
    for mid in sorted(referenced_measure_ids):
        src = measures_by_id[mid]
        measure_index[mid] = _resolve_measure_entry(src, fields_by_id, measures_by_id, str(src["code"]))
    table_index = {
        int(t["id"]): ResolvedTable(
            table_id=int(t["id"]),
            source_owner=str(t.get("source_owner") or ""),
            source_object=str(t["source_object"]),
            alias=str(t["alias"]),
            table_role=str(t["table_role"]),
        )
        for t in tables
    }
    field_index = {
        int(f["id"]): ResolvedField(
            field_id=int(f["id"]),
            table_id=int(f["table_id"]),
            source_column=str(f["source_column"]),
            data_type=str(f["data_type"]),
        )
        for f in fields_by_id.values()
    }

    return ResolvedSemanticPlan(
        root_table=root_table,
        primary_fact_table_id=primary_fact_table_id,
        tables_used=order,
        join_steps=join_steps,
        selected_dims=selected_dims,
        selected_measures=selected_measures,
        resolved_filters=resolved_filters,
        resolved_filter_group=resolved_filter_group,
        resolved_having=resolved_having,
        resolved_calculations=resolved_calculations,
        resolved_rank_spec=resolved_rank_spec,
        resolved_rls=resolved_rls,
        resolved_sorts=resolved_sorts,
        warnings=warnings,
        table_index=table_index,
        field_index=field_index,
        measure_index=measure_index,
    )
