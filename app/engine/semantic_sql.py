"""SQL Compiler cho Semantic Query Planner (Task 108 & Task 1012).

Biên dịch ``ResolvedSemanticPlan`` thành SQL read-only cho Oracle hoặc SQLite.
Nguyên tắc bảo mật:
- Mọi tên bảng/cột/alias chỉ lấy từ whitelist metadata trong ``plan``
  và đi qua ``quote_identifier``.
- Mọi giá trị chỉ đi qua bind param ``:b0``, ``:b1``, ... — không nối chuỗi.
- SQL cuối luôn qua ``sql_guard.check_report_sql`` (fail-closed).
- RLS đọc quyền từ snapshot server-side do service truyền vào.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, NoReturn

from app.engine.semantic_planner import (
    ResolvedCalculation,
    ResolvedFilter,
    ResolvedFilterGroup,
    ResolvedHaving,
    ResolvedMeasure,
    ResolvedSemanticPlan,
)
from app.engine.sql_dialect import (
    Dialect,
    date_part_expr,
    paged_sql,
    quote_identifier,
    safe_divide,
    top_limit_sql,
)
from app.engine.sql_guard import check_report_sql
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_model import AST_ALL_OPS
from app.schemas.semantic_query import SemanticQueryIntent, SemanticQueryPlan

_VN_TZ = timezone(timedelta(hours=7))
_MAX_AST_DEPTH = 8
_PURE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_pure_date(value: Any) -> date | None:
    """Trả về date nếu giá trị là ngày thuần YYYY-MM-DD (không kèm giờ), dùng mở biên đến cuối ngày."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        s = value.strip()
        if _PURE_DATE_RE.match(s):
            try:
                return date.fromisoformat(s)
            except ValueError:
                return None
    return None


def _fail(code: ErrorCode, message: str) -> NoReturn:
    raise ServiceError(code, message)


def _merge_filter_groups(
    a: ResolvedFilterGroup | None, b: ResolvedFilterGroup | None
) -> ResolvedFilterGroup | None:
    if a is None:
        return b
    if b is None:
        return a
    return ResolvedFilterGroup(logic="AND", conditions=[a, b])


class _Binder:
    """Cấp bind param ``:b0``, ``:b1``, ... theo thứ tự xuất hiện kèm kiểu nguồn tùy chọn."""

    def __init__(self) -> None:
        self.binds: dict[str, Any] = {}
        self.bind_types: dict[str, str] = {}
        self._counter = 0

    def add(self, value: Any, data_type: str | None = None) -> str:
        name = f"b{self._counter}"
        self._counter += 1
        self.binds[name] = value
        if data_type:
            self.bind_types[name] = str(data_type).upper()
        return f":{name}"


class _Compiler:
    def __init__(
        self,
        resolved: ResolvedSemanticPlan,
        intent: SemanticQueryIntent,
        *,
        username: str,
        roles: list[str],
        is_admin: bool,
        org_scopes: dict[str, str | None],
        dialect: Dialect,
        preview_max_rows: int,
        chart_max_points: int,
        now: datetime | None,
        export_max_rows: int | None = None,
    ) -> None:
        self.plan = resolved
        self.intent = intent
        self.username = username
        self.roles = roles
        self.is_admin = is_admin
        self.org_scopes = org_scopes
        self.dialect = dialect
        self.preview_max_rows = preview_max_rows
        self.chart_max_points = chart_max_points
        self.now = now
        self.export_max_rows = export_max_rows
        self.binder = _Binder()
        self.warnings: list[str] = list(resolved.warnings)
        self.alias_by_table: dict[int, str] = {tid: f"t{i}" for i, tid in enumerate(resolved.tables_used)}

    # -- định danh ---------------------------------------------------------
    def _table_sql(self, table_id: int) -> str:
        table = self.plan.table_index.get(table_id)
        if table is None:
            _fail(ErrorCode.MODEL_INVALID, f"Bảng #{table_id} không có trong mô hình đã duyệt.")
        obj = quote_identifier(table.source_object, self.dialect)
        if self.dialect == "ORACLE" and table.source_owner:
            return f"{quote_identifier(table.source_owner, self.dialect)}.{obj}"
        return obj

    def _col(self, table_id: int, column: str) -> str:
        alias = self.alias_by_table.get(table_id)
        if alias is None:
            _fail(ErrorCode.MODEL_INVALID, f"Bảng #{table_id} không có trong cây join.")
        return f"{alias}.{quote_identifier(column, self.dialect)}"

    def _field_col(self, field_id: int) -> str:
        field = self.plan.field_index.get(int(field_id))
        if field is None:
            _fail(ErrorCode.MODEL_INVALID, f"Trường #{field_id} không có trong mô hình đã duyệt.")
        return self._col(field.table_id, field.source_column)

    # -- SELECT -----------------------------------------------------------
    def _dim_expr(self, dim: Any) -> str:
        col = self._col(dim.table_id, dim.source_column)
        if dim.date_part is not None:
            return date_part_expr(col, str(dim.date_part), self.dialect)
        return col

    def _measure_sql(
        self,
        measure: ResolvedMeasure,
        visiting: frozenset[int],
        active_filter: ResolvedFilterGroup | None = None,
    ) -> str:
        eff_filter = _merge_filter_groups(active_filter, measure.filter_group)
        if measure.measure_id is not None and measure.expr is not None:
            return self._compile_ast(measure.expr, visiting, depth=0, active_filter=eff_filter)
        if measure.measure_id is not None and measure.base_field_id is None:
            _fail(ErrorCode.MODEL_INVALID, f"Measure '{measure.code}' thiếu trường gốc.")
        base_id = measure.base_field_id
        if base_id is None:
            _fail(ErrorCode.MODEL_INVALID, f"Measure '{measure.code}' thiếu trường gốc.")
        col = self._field_col(int(base_id))
        agg = str(measure.aggregation or "NONE").upper()

        if eff_filter is not None:
            cond_sql = self._filter_group_predicate(eff_filter)
            if agg == "COUNT":
                return f"SUM(CASE WHEN ({cond_sql}) THEN 1 ELSE 0 END)"
            if agg == "COUNT_DISTINCT":
                return f"COUNT(DISTINCT CASE WHEN ({cond_sql}) THEN {col} END)"
            if agg in ("SUM", "AVG", "MIN", "MAX"):
                return f"{agg}(CASE WHEN ({cond_sql}) THEN {col} END)"
            _fail(ErrorCode.SQL_NOT_ALLOWED, f"Hàm tổng hợp '{agg}' không hỗ trợ bộ lọc cục bộ.")

        if agg in ("NONE", ""):
            return col
        if agg == "COUNT_DISTINCT":
            return f"COUNT(DISTINCT {col})"
        if agg in ("SUM", "COUNT", "AVG", "MIN", "MAX"):
            return f"{agg}({col})"
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Hàm tổng hợp '{agg}' không nằm trong danh sách cho phép.")

    def _having_expr(self, h: ResolvedHaving) -> str:
        if h.measure_id is not None:
            ref = self.plan.measure_index.get(int(h.measure_id))
            if ref is None:
                _fail(ErrorCode.MODEL_INVALID, f"Measure #{h.measure_id} trong HAVING không có trong mô hình.")
            return self._measure_sql(ref, frozenset({int(h.measure_id)}))
        if h.field_id is None:
            _fail(ErrorCode.MODEL_INVALID, "HAVING thiếu field_id.")
        col = self._field_col(int(h.field_id))
        agg = str(h.aggregation or "").upper()
        if agg == "COUNT_DISTINCT":
            return f"COUNT(DISTINCT {col})"
        if agg in ("SUM", "COUNT", "AVG", "MIN", "MAX"):
            return f"{agg}({col})"
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Hàm '{agg}' trong HAVING không hợp lệ.")

    def _having_predicate(self, h: ResolvedHaving) -> str:
        lhs = self._having_expr(h)
        op = str(h.operator).upper()
        val = h.value
        if op == "BETWEEN":
            if not isinstance(val, list) or len(val) != 2:
                _fail(ErrorCode.VALIDATION_ERROR, "HAVING BETWEEN cần 2 giá trị.")
            return f"{lhs} BETWEEN {self.binder.add(val[0])} AND {self.binder.add(val[1])}"
        if op in ("=", "!=", ">", "<", ">=", "<="):
            if val is None or isinstance(val, (list, dict)):
                _fail(ErrorCode.VALIDATION_ERROR, f"HAVING {op} cần 1 giá trị đơn.")
            return f"{lhs} {op} {self.binder.add(val)}"
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử HAVING '{op}' không hợp lệ.")

    def _compile_ast(
        self,
        expr: Any,
        visiting: frozenset[int],
        depth: int,
        active_filter: ResolvedFilterGroup | None = None,
    ) -> str:
        if depth > _MAX_AST_DEPTH:
            _fail(ErrorCode.VALIDATION_ERROR, "Biểu thức Measure vượt quá độ sâu cho phép (tối đa 8 cấp).")
        if not isinstance(expr, dict):
            _fail(ErrorCode.SQL_NOT_ALLOWED, "Biểu thức Measure phải là cấu trúc JSON AST hợp lệ.")
        op = str(expr.get("op") or "").upper()
        if op not in AST_ALL_OPS:
            _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử '{op}' không nằm trong danh sách cho phép.")
        if op == "FIELD":
            fid = expr.get("field_id")
            if not isinstance(fid, int):
                _fail(ErrorCode.VALIDATION_ERROR, "FIELD trong biểu thức thiếu field_id.")
            return self._field_col(int(fid))
        if op == "MEASURE":
            mid = expr.get("measure_id")
            if not isinstance(mid, int):
                _fail(ErrorCode.VALIDATION_ERROR, "MEASURE trong biểu thức thiếu measure_id.")
            if int(mid) in visiting:
                _fail(ErrorCode.MODEL_INVALID, "Measure tham chiếu vòng nhau.")
            ref = self.plan.measure_index.get(int(mid))
            if ref is None:
                _fail(ErrorCode.MODEL_INVALID, f"MEASURE #{mid} không có trong mô hình đã duyệt.")
            return self._measure_sql(ref, visiting | {int(mid)}, active_filter=active_filter)
        if op == "CONST":
            value = expr.get("value")
            if value is None:
                return "NULL"
            if not isinstance(value, (int, float, str, bool)):
                _fail(ErrorCode.VALIDATION_ERROR, "Hằng số CONST trong biểu thức không hợp lệ.")
            if isinstance(value, bool):
                return self.binder.add(1 if value else 0)
            return self.binder.add(value)
        if op in ("SUM", "COUNT", "COUNT_DISTINCT", "AVG", "MIN", "MAX"):
            arg = expr.get("arg")
            if arg is None:
                _fail(ErrorCode.VALIDATION_ERROR, f"Hàm {op} thiếu tham số 'arg'.")
            inner = self._compile_ast(arg, visiting, depth + 1, active_filter=None)
            if active_filter is not None:
                cond_sql = self._filter_group_predicate(active_filter)
                if op == "COUNT":
                    return f"SUM(CASE WHEN ({cond_sql}) AND ({inner}) IS NOT NULL THEN 1 ELSE 0 END)"
                if op == "COUNT_DISTINCT":
                    return f"COUNT(DISTINCT CASE WHEN ({cond_sql}) THEN {inner} END)"
                return f"{op}(CASE WHEN ({cond_sql}) THEN {inner} END)"
            if op == "COUNT_DISTINCT":
                return f"COUNT(DISTINCT {inner})"
            return f"{op}({inner})"
        if op in ("ADD", "SUB", "MUL", "DIV", "DIVIDE"):
            parts: list[Any] = []
            if "left" in expr and "right" in expr:
                parts = [expr["left"], expr["right"]]
            elif isinstance(expr.get("args"), list):
                parts = list(expr["args"])
            else:
                _fail(ErrorCode.VALIDATION_ERROR, f"Phép toán {op} cần đủ 'left'/'right' hoặc 'args'.")
            if len(parts) < 2:
                _fail(ErrorCode.VALIDATION_ERROR, f"Phép toán {op} cần ít nhất 2 toán hạng.")
            compiled = [self._compile_ast(p, visiting, depth + 1, active_filter=active_filter) for p in parts]
            if op in ("DIV", "DIVIDE"):
                result = compiled[0]
                for nxt in compiled[1:]:
                    result = safe_divide(result, nxt)
                return result
            symbol = {"ADD": "+", "SUB": "-", "MUL": "*"}[op]
            return "(" + f" {symbol} ".join(compiled) + ")"
        if op == "ROUND":
            digits = expr.get("digits", 0)
            if not isinstance(digits, int) or isinstance(digits, bool) or not 0 <= digits <= 6:
                _fail(ErrorCode.VALIDATION_ERROR, "ROUND.digits phải là số nguyên từ 0 đến 6.")
            value = self._compile_ast(expr.get("value"), visiting, depth + 1, active_filter=active_filter)
            return f"ROUND({value}, {digits})"
        if op == "COALESCE":
            args = expr.get("args")
            if not isinstance(args, list) or len(args) < 2:
                _fail(ErrorCode.VALIDATION_ERROR, "COALESCE cần ít nhất 2 tham số.")
            compiled = [self._compile_ast(a, visiting, depth + 1, active_filter=active_filter) for a in args]
            return f"COALESCE({', '.join(compiled)})"
        if op == "CASE":
            branches = expr.get("branches")
            if not isinstance(branches, list) or not branches:
                _fail(ErrorCode.VALIDATION_ERROR, "CASE cần ít nhất một nhánh when/then.")
            parts = ["CASE"]
            for branch in branches:
                if not isinstance(branch, dict) or "when" not in branch or "then" not in branch:
                    _fail(ErrorCode.VALIDATION_ERROR, "Mỗi nhánh CASE cần đủ 'when' và 'then'.")
                when = self._compile_ast(branch["when"], visiting, depth + 1, active_filter=active_filter)
                then = self._compile_ast(branch["then"], visiting, depth + 1, active_filter=active_filter)
                parts.append(f"WHEN ({when} <> 0) THEN {then}")
            if expr.get("else") is not None:
                parts.append(
                    f"ELSE {self._compile_ast(expr['else'], visiting, depth + 1, active_filter=active_filter)}"
                )
            parts.append("END")
            return " ".join(parts)
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử '{op}' không nằm trong danh sách cho phép.")

    # -- RELATIVE_DATE ----------------------------------------------------
    def _relative_range(self, value: str) -> tuple[datetime, datetime]:
        ref = self.now if self.now is not None else datetime.now(_VN_TZ)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=_VN_TZ)
        else:
            ref = ref.astimezone(_VN_TZ)
        today = ref.date()

        def at_midnight(d: date) -> datetime:
            return datetime.combine(d, time(0, 0))

        if value == "TODAY":
            return at_midnight(today), at_midnight(today + timedelta(days=1))
        if value == "YESTERDAY":
            return at_midnight(today - timedelta(days=1)), at_midnight(today)
        if value == "THIS_WEEK":
            start = today - timedelta(days=today.weekday())
            return at_midnight(start), at_midnight(start + timedelta(days=7))
        if value == "LAST_WEEK":
            this_mon = today - timedelta(days=today.weekday())
            return at_midnight(this_mon - timedelta(days=7)), at_midnight(this_mon)
        if value == "LAST_7_DAYS":
            return at_midnight(today - timedelta(days=6)), at_midnight(today + timedelta(days=1))
        if value == "LAST_30_DAYS":
            return at_midnight(today - timedelta(days=29)), at_midnight(today + timedelta(days=1))
        if value == "LAST_90_DAYS":
            return at_midnight(today - timedelta(days=89)), at_midnight(today + timedelta(days=1))
        if value == "THIS_MONTH":
            start = date(today.year, today.month, 1)
            end = date(today.year + 1, 1, 1) if today.month == 12 else date(today.year, today.month + 1, 1)
            return at_midnight(start), at_midnight(end)
        if value == "LAST_MONTH":
            start = date(today.year, today.month, 1)
            prev = date(today.year - 1, 12, 1) if today.month == 1 else date(today.year, today.month - 1, 1)
            return at_midnight(prev), at_midnight(start)
        if value == "MTD":
            return at_midnight(date(today.year, today.month, 1)), at_midnight(today + timedelta(days=1))
        if value == "THIS_QUARTER":
            q_start_m = ((today.month - 1) // 3) * 3 + 1
            start = date(today.year, q_start_m, 1)
            end = date(today.year + 1, 1, 1) if q_start_m == 10 else date(today.year, q_start_m + 3, 1)
            return at_midnight(start), at_midnight(end)
        if value == "LAST_QUARTER":
            q_start_m = ((today.month - 1) // 3) * 3 + 1
            cur_q = date(today.year, q_start_m, 1)
            prev_q = date(today.year - 1, 10, 1) if q_start_m == 1 else date(today.year, q_start_m - 3, 1)
            return at_midnight(prev_q), at_midnight(cur_q)
        if value == "QTD":
            q_start_m = ((today.month - 1) // 3) * 3 + 1
            return at_midnight(date(today.year, q_start_m, 1)), at_midnight(today + timedelta(days=1))
        if value == "THIS_YEAR":
            return at_midnight(date(today.year, 1, 1)), at_midnight(date(today.year + 1, 1, 1))
        if value == "LAST_YEAR":
            return at_midnight(date(today.year - 1, 1, 1)), at_midnight(date(today.year, 1, 1))
        if value == "YTD":
            return at_midnight(date(today.year, 1, 1)), at_midnight(today + timedelta(days=1))
        _fail(ErrorCode.VALIDATION_ERROR, f"Giá trị RELATIVE_DATE '{value}' không hỗ trợ.")

    # -- WHERE: RLS + filter ----------------------------------------------
    def _rls_predicates(self) -> list[str]:
        predicates: list[str] = []
        for policy in self.plan.resolved_rls:
            if self.is_admin and policy.admin_bypass:
                self.warnings.append(f"Chính sách RLS trên bảng #{policy.table_id} bỏ qua cho ADMIN (admin_bypass).")
                continue
            col = self._col(policy.table_id, policy.column_name)
            ptype = str(policy.policy_type).upper()
            if ptype == "OWNER_USERNAME":
                if not self.username:
                    _fail(
                        ErrorCode.RLS_SCOPE_MISSING,
                        "Không xác định được username để áp chính sách RLS OWNER_USERNAME.",
                    )
                predicates.append(f"{col} = {self.binder.add(self.username)}")
            elif ptype == "ROLE_LIST":
                if not self.roles:
                    predicates.append("1 = 0")
                    self.warnings.append(
                        f"Người dùng không có role nào nên không thấy dòng nào của bảng #{policy.table_id} (RLS ROLE_LIST)."
                    )
                else:
                    binds = ", ".join(self.binder.add(r) for r in self.roles)
                    predicates.append(f"{col} IN ({binds})")
            elif ptype == "ORG_SCOPE_HOOK":
                attr = (policy.scope_attr or "").strip()
                if not attr:
                    _fail(
                        ErrorCode.RLS_SCOPE_MISSING,
                        f"Chính sách RLS ORG_SCOPE_HOOK trên bảng #{policy.table_id} chưa gán scope (scope_attr trống).",
                    )
                scope = self.org_scopes.get(attr)
                if scope is None:
                    _fail(
                        ErrorCode.RLS_SCOPE_MISSING,
                        f"Chưa gán phạm vi tổ chức '{attr}' cho người dùng hiện tại.",
                    )
                if scope == "":
                    predicates.append("1 = 0")
                    self.warnings.append(
                        f"Phạm vi tổ chức '{attr}' rỗng nên truy vấn không trả dòng nào của bảng #{policy.table_id}."
                    )
                else:
                    predicates.append(f"{col} = {self.binder.add(scope)}")
            else:
                _fail(ErrorCode.MODEL_INVALID, f"Loại chính sách RLS '{policy.policy_type}' không hỗ trợ.")
        return predicates

    @staticmethod
    def _escape_like(text: str) -> str:
        return text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")

    def _filter_predicate(self, flt: ResolvedFilter) -> str:
        col = self._col(flt.table_id, flt.source_column)
        op = str(flt.operator).upper()
        dtype = str(flt.data_type).upper()
        bind_dtype = dtype if dtype in ("DATE", "DATETIME") else None
        value = flt.value
        if op == "IS_NULL":
            return f"{col} IS NULL"
        if op == "NOT_NULL":
            return f"{col} IS NOT NULL"
        if op == "RELATIVE_DATE":
            start, end = self._relative_range(str(value))
            return f"{col} >= {self.binder.add(start, dtype)} AND {col} < {self.binder.add(end, dtype)}"
        if op == "BETWEEN":
            if not isinstance(value, list) or len(value) != 2:
                _fail(ErrorCode.VALIDATION_ERROR, "BETWEEN cần value là danh sách đúng 2 phần tử.")
            if value[0] is None or value[1] is None:
                _fail(ErrorCode.VALIDATION_ERROR, "BETWEEN không chấp nhận đầu mút NULL.")
            if dtype in ("DATE", "DATETIME"):
                d_start = _parse_pure_date(value[0])
                d_end = _parse_pure_date(value[1])
                if d_start is not None and d_end is not None:
                    start_dt = datetime.combine(d_start, time(0, 0))
                    end_next_dt = datetime.combine(d_end + timedelta(days=1), time(0, 0))
                    return f"{col} >= {self.binder.add(start_dt, bind_dtype)} AND {col} < {self.binder.add(end_next_dt, bind_dtype)}"
            return f"{col} BETWEEN {self.binder.add(value[0], bind_dtype)} AND {self.binder.add(value[1], bind_dtype)}"
        if op in ("IN", "NOT_IN"):
            if not isinstance(value, list) or not value:
                _fail(ErrorCode.VALIDATION_ERROR, f"{op} cần value là danh sách không rỗng.")
            for item in value:
                if item is None or isinstance(item, (list, dict)):
                    _fail(ErrorCode.VALIDATION_ERROR, f"{op} chỉ chấp nhận danh sách giá trị đơn.")
            binds = ", ".join(self.binder.add(v, bind_dtype) for v in value)
            sql_op = "IN" if op == "IN" else "NOT IN"
            return f"{col} {sql_op} ({binds})"
        if op == "LIKE_PREFIX":
            if not isinstance(value, str):
                _fail(ErrorCode.VALIDATION_ERROR, "LIKE_PREFIX cần value là chuỗi.")
            escaped = self._escape_like(value) + "%"
            return f"{col} LIKE {self.binder.add(escaped)} ESCAPE '\\'"
        if op == "LIKE_SUFFIX":
            if not isinstance(value, str):
                _fail(ErrorCode.VALIDATION_ERROR, "LIKE_SUFFIX cần value là chuỗi.")
            escaped = "%" + self._escape_like(value)
            return f"{col} LIKE {self.binder.add(escaped)} ESCAPE '\\'"
        if op == "CONTAINS":
            if not isinstance(value, str):
                _fail(ErrorCode.VALIDATION_ERROR, "CONTAINS cần value là chuỗi.")
            escaped = "%" + self._escape_like(value) + "%"
            return f"{col} LIKE {self.binder.add(escaped)} ESCAPE '\\'"
        if op == "NOT_CONTAINS":
            if not isinstance(value, str):
                _fail(ErrorCode.VALIDATION_ERROR, "NOT_CONTAINS cần value là chuỗi.")
            escaped = "%" + self._escape_like(value) + "%"
            return f"{col} NOT LIKE {self.binder.add(escaped)} ESCAPE '\\'"
        if op in ("=", "!=", ">", "<", ">=", "<="):
            if value is None or isinstance(value, (list, dict)):
                _fail(ErrorCode.VALIDATION_ERROR, f"Toán tử {op} cần value là giá trị đơn.")
            if dtype in ("DATE", "DATETIME"):
                d_val = _parse_pure_date(value)
                if d_val is not None:
                    if op == "=":
                        start_dt = datetime.combine(d_val, time(0, 0))
                        end_next_dt = datetime.combine(d_val + timedelta(days=1), time(0, 0))
                        return f"{col} >= {self.binder.add(start_dt, bind_dtype)} AND {col} < {self.binder.add(end_next_dt, bind_dtype)}"
                    if op == "!=":
                        start_dt = datetime.combine(d_val, time(0, 0))
                        end_next_dt = datetime.combine(d_val + timedelta(days=1), time(0, 0))
                        return f"({col} < {self.binder.add(start_dt, bind_dtype)} OR {col} >= {self.binder.add(end_next_dt, bind_dtype)})"
                    if op == "<=":
                        end_next_dt = datetime.combine(d_val + timedelta(days=1), time(0, 0))
                        return f"{col} < {self.binder.add(end_next_dt, bind_dtype)}"
                    if op == ">":
                        end_next_dt = datetime.combine(d_val + timedelta(days=1), time(0, 0))
                        return f"{col} >= {self.binder.add(end_next_dt, bind_dtype)}"
            return f"{col} {op} {self.binder.add(value, bind_dtype)}"
        _fail(ErrorCode.SQL_NOT_ALLOWED, f"Toán tử lọc '{op}' không nằm trong danh sách cho phép.")

    def _filter_group_predicate(self, group: ResolvedFilterGroup) -> str:
        parts: list[str] = []
        for item in group.conditions:
            if isinstance(item, ResolvedFilter):
                parts.append(f"({self._filter_predicate(item)})")
            else:
                sub = self._filter_group_predicate(item)
                if sub:
                    parts.append(f"({sub})")
        if not parts:
            return "1 = 1"
        joiner = " OR " if str(group.logic).upper() == "OR" else " AND "
        return joiner.join(parts)

    # -- CTE Calculations & RankSpec (A1, A2) -----------------------------
    def _calc_select_expr(self, calc: ResolvedCalculation, src_alias: str) -> str:
        def q(name: str) -> str:
            return f"{src_alias}.{quote_identifier(name, self.dialect)}"

        m_col = q(calc.measure_alias)
        part_clause = ""
        if calc.partition_by:
            part_list = ", ".join(q(p) for p in calc.partition_by)
            part_clause = f"PARTITION BY {part_list}"

        if calc.calc_type == "PCT_OF_TOTAL":
            over_sql = f"OVER ({part_clause})" if part_clause else "OVER ()"
            denom = f"SUM({m_col}) {over_sql}"
            return f"ROUND({safe_divide(f'({m_col} * 100.0)', denom)}, 2)"

        time_col = q(str(calc.time_dim_alias))
        dp = str(calc.time_date_part or "").upper()
        period_idx_expr: str | None = None
        if dp == "YEAR":
            period_idx_expr = f"CAST({time_col} AS INTEGER)"
        elif dp == "MONTH":
            period_idx_expr = f"(CAST(SUBSTR({time_col}, 1, 4) AS INTEGER) * 12 + CAST(SUBSTR({time_col}, 6, 2) AS INTEGER))"
        elif dp == "QUARTER":
            period_idx_expr = f"(CAST(SUBSTR({time_col}, 1, 4) AS INTEGER) * 4 + CAST(SUBSTR({time_col}, 7, 1) AS INTEGER))"
        elif dp == "DAY":
            if self.dialect == "ORACLE":
                period_idx_expr = f"CAST((TO_DATE({time_col}, 'YYYY-MM-DD') - DATE '1970-01-01') AS INTEGER)"
            else:
                period_idx_expr = f"CAST(ROUND(JULIANDAY({time_col})) AS INTEGER)"

        if period_idx_expr is not None:
            offset = int(calc.lag_offset)
            idx_order = f"{part_clause} ORDER BY {period_idx_expr} ASC" if part_clause else f"ORDER BY {period_idx_expr} ASC"
            prev_expr = (
                f"(CASE WHEN LAG({period_idx_expr}, {offset}) OVER ({idx_order}) = ({period_idx_expr} - {offset}) "
                f"THEN LAG({m_col}, {offset}) OVER ({idx_order}) "
                f"ELSE MAX({m_col}) OVER ({idx_order} RANGE BETWEEN {offset} PRECEDING AND {offset} PRECEDING) END)"
            )
        else:
            order_part = f"{part_clause} ORDER BY {time_col} ASC" if part_clause else f"ORDER BY {time_col} ASC"
            prev_expr = f"LAG({m_col}, {int(calc.lag_offset)}) OVER ({order_part})"
        if calc.output_metric == "PREVIOUS_VALUE":
            return prev_expr
        if calc.output_metric == "DIFF":
            return f"({m_col} - {prev_expr})"
        return f"ROUND({safe_divide(f'(({m_col} - {prev_expr}) * 100.0)', f'ABS({prev_expr})')}, 2)"

    # -- biên dịch chính ----------------------------------------------------
    def compile(self) -> SemanticQueryPlan:
        plan = self.plan
        select_items: list[str] = []
        output_columns: list[dict[str, Any]] = []
        group_by: list[str] = []
        for dim in plan.selected_dims:
            expr = self._dim_expr(dim)
            select_items.append(f"{expr} AS {quote_identifier(dim.output_alias, self.dialect)}")
            output_columns.append(
                {
                    "name": dim.output_alias,
                    "label": dim.output_alias,
                    "data_type": "STRING" if dim.date_part is not None else dim.data_type,
                }
            )
            group_by.append(expr)
        for measure in plan.selected_measures:
            visiting: frozenset[int] = frozenset()
            if measure.measure_id is not None:
                visiting = frozenset({int(measure.measure_id)})
            expr = self._measure_sql(measure, visiting)
            select_items.append(f"{expr} AS {quote_identifier(measure.output_alias, self.dialect)}")
            output_columns.append(
                {
                    "name": measure.output_alias,
                    "label": measure.output_alias,
                    "data_type": self._measure_data_type(measure),
                }
            )

        root_id = plan.tables_used[0]
        sql_parts = [
            f"SELECT {', '.join(select_items)}",
            f"FROM {self._table_sql(root_id)} {self.alias_by_table[root_id]}",
        ]
        for step in plan.join_steps:
            keyword = "LEFT OUTER JOIN" if str(step.join_type).upper() == "LEFT_OUTER" else None
            if keyword is None:
                if str(step.join_type).upper() == "INNER":
                    keyword = "INNER JOIN"
                else:
                    _fail(ErrorCode.MODEL_INVALID, f"Kiểu join '{step.join_type}' không hỗ trợ.")
            child_alias = self.alias_by_table[step.child_table_id]
            parent_alias = self.alias_by_table[step.parent_table_id]
            sql_parts.append(
                f"{keyword} {self._table_sql(step.child_table_id)} {child_alias} "
                f"ON {parent_alias}.{quote_identifier(step.parent_column, self.dialect)} = "
                f"{child_alias}.{quote_identifier(step.child_column, self.dialect)}"
            )

        rls = self._rls_predicates()
        where: list[str] = list(rls)
        if plan.resolved_filter_group is not None:
            where.append(f"({self._filter_group_predicate(plan.resolved_filter_group)})")
        else:
            where.extend(self._filter_predicate(f) for f in plan.resolved_filters)
        if where:
            sql_parts.append("WHERE " + " AND ".join(where))
        if group_by:
            sql_parts.append("GROUP BY " + ", ".join(group_by))
        if plan.resolved_having:
            having_preds = [self._having_predicate(h) for h in plan.resolved_having]
            sql_parts.append("HAVING " + " AND ".join(having_preds))
        base_sql = " ".join(sql_parts)

        query_core = base_sql
        if plan.resolved_calculations:
            calc_cols = [f"b.{quote_identifier(str(c['name']), self.dialect)}" for c in output_columns]
            for calc in plan.resolved_calculations:
                c_expr = self._calc_select_expr(calc, "b")
                calc_cols.append(f"{c_expr} AS {quote_identifier(calc.output_alias, self.dialect)}")
                output_columns.append(
                    {
                        "name": calc.output_alias,
                        "label": calc.output_alias,
                        "data_type": "NUMBER",
                    }
                )
            query_core = f"SELECT {', '.join(calc_cols)} FROM ({base_sql}) b"

        if plan.resolved_rank_spec is not None:
            rk = plan.resolved_rank_spec
            rk_cols = ", ".join(f"r.{quote_identifier(str(c['name']), self.dialect)}" for c in output_columns)
            part_sql = ""
            if rk.partition_by:
                p_list = ", ".join(f"r.{quote_identifier(p, self.dialect)}" for p in rk.partition_by)
                part_sql = f"PARTITION BY {p_list} "
            ord_col = f"r.{quote_identifier(rk.order_by_alias, self.dialect)}"
            rn_expr = f"ROW_NUMBER() OVER ({part_sql}ORDER BY {ord_col} {rk.direction})"
            top_bind = self.binder.add(int(rk.top_n))
            outer_cols = ", ".join(f"ranked.{quote_identifier(str(c['name']), self.dialect)}" for c in output_columns)
            query_core = (
                f'SELECT {outer_cols} FROM (SELECT {rk_cols}, {rn_expr} AS "_RN" FROM ({query_core}) r) ranked '
                f'WHERE ranked."_RN" <= {top_bind}'
            )
        base_sql = query_core

        order_aliases_upper = {s.output_alias.upper() for s in plan.resolved_sorts}
        order_items = [
            f"{quote_identifier(s.output_alias, self.dialect)} {str(s.direction).upper()}" for s in plan.resolved_sorts
        ]
        for col in output_columns:
            if str(col["name"]).upper() not in order_aliases_upper:
                order_items.append(f"{quote_identifier(str(col['name']), self.dialect)} ASC")
                break
        final_select = query_core + (f" ORDER BY {', '.join(order_items)}" if order_items else "")

        fetch_extra_row = False
        if self.export_max_rows is not None:
            row_limit = max(1, int(self.export_max_rows))
            sql = top_limit_sql(final_select, row_limit, self.dialect)
        else:
            if str(self.intent.visual_type).upper() in (
                "BAR",
                "LINE",
                "PIE",
                "DONUT",
                "TREEMAP",
                "AREA",
                "COMBO",
            ):
                row_limit = min(int(self.intent.limit), int(self.chart_max_points) + 1)
                fetch_extra_row = row_limit == int(self.chart_max_points) + 1
            else:
                row_limit = min(int(self.intent.limit), int(self.preview_max_rows))
            if int(self.intent.offset) > 0:
                sql = paged_sql(final_select, row_limit, int(self.intent.offset), self.dialect)
            else:
                sql = top_limit_sql(final_select, row_limit, self.dialect)

        ok, reason, discovered = check_report_sql(sql)
        if not ok:
            _fail(ErrorCode.SQL_NOT_ALLOWED, reason or "SQL sinh ra không được phép.")
        if set(discovered) != set(self.binder.binds):
            _fail(
                ErrorCode.SQL_NOT_ALLOWED,
                "SQL sinh ra chứa bind param không khớp với danh sách bind đã đăng ký.",
            )

        return SemanticQueryPlan(
            sql=sql,
            binds=dict(self.binder.binds),
            dialect=self.dialect,
            primary_fact_table_id=plan.primary_fact_table_id,
            tables_used=list(plan.tables_used),
            output_columns=output_columns,
            rls_applied=len(rls) > 0,
            warnings=self.warnings,
            row_limit=row_limit,
            fetch_extra_row=fetch_extra_row,
            base_sql=base_sql,
            bind_types=dict(self.binder.bind_types),
        )

    def _measure_data_type(self, measure: ResolvedMeasure) -> str:
        if measure.measure_id is not None and measure.expr is not None:
            return "NUMBER"
        agg = str(measure.aggregation or "NONE").upper()
        if agg in ("SUM", "AVG", "COUNT", "COUNT_DISTINCT"):
            return "NUMBER"
        if measure.base_field_id is not None:
            field = self.plan.field_index.get(int(measure.base_field_id))
            if field is not None:
                return field.data_type
        return "NUMBER"


def compile_semantic_query(
    resolved: ResolvedSemanticPlan,
    intent: SemanticQueryIntent,
    *,
    username: str,
    roles: list[str] | None = None,
    is_admin: bool = False,
    org_scopes: dict[str, str | None] | None = None,
    dialect: Dialect = "ORACLE",
    preview_max_rows: int = 500,
    chart_max_points: int = 50,
    now: datetime | None = None,
    export_max_rows: int | None = None,
) -> SemanticQueryPlan:
    """Biên dịch kế hoạch đã duyệt thành SQL read-only + binds."""
    compiler = _Compiler(
        resolved,
        intent,
        username=username,
        roles=list(roles or []),
        is_admin=is_admin,
        org_scopes=dict(org_scopes or {}),
        dialect=dialect,
        preview_max_rows=preview_max_rows,
        chart_max_points=chart_max_points,
        now=now,
        export_max_rows=export_max_rows,
    )
    return compiler.compile()
