"""Validate dữ liệu field & cấu hình Form Designer (Task 115)."""

from __future__ import annotations

import re
from typing import Any

from app.dynamic_form.coercion import CoercionError, coerce_value
from app.dynamic_form.lov_helper import SYSTEM_LOV_CODES
from app.dynamic_form.models import EntityMeta, FieldMeta
from app.dynamic_form.rules import detect_rule_cycles, extract_rule_dependencies

MAX_REGEX_LEN = 200
MAX_REGEX_INPUT_LEN = 10_000
_FIELD_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,49}$")
_COL_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*$")


def validate_field_value(
    field: FieldMeta,
    value: Any,
    *,
    lov_values: set[str] | None = None,
) -> str | None:
    """Kiểm tra giá trị đã coerce theo ràng buộc của FieldMeta. Trả thông báo lỗi hoặc None."""
    is_empty = value is None or value == "" or value == []
    if field.required and is_empty:
        return f"Trường '{field.label}' là bắt buộc."

    if is_empty:
        return None

    val_cfg = field.validation_json or {}
    if field.data_type in ("TEXT", "TEXTAREA", "CODE_SQL"):
        text_val = str(value)
        max_len = val_cfg.get("max_len")
        if max_len is not None:
            try:
                if len(text_val) > int(max_len):
                    return f"Trường '{field.label}' vượt quá {int(max_len)} ký tự."
            except (TypeError, ValueError):
                pass
        pattern = val_cfg.get("regex")
        if pattern:
            if len(str(pattern)) > MAX_REGEX_LEN:
                return f"Biểu thức kiểm tra của '{field.label}' vượt quá giới hạn."
            if len(text_val) > MAX_REGEX_INPUT_LEN:
                return f"Giá trị '{field.label}' quá dài để kiểm tra."
            try:
                if re.search(str(pattern), text_val) is None:
                    return f"Trường '{field.label}' không đúng định dạng yêu cầu."
            except re.error:
                return f"Biểu thức kiểm tra của '{field.label}' không hợp lệ."

    if field.data_type == "NUMBER":
        num_val = float(value)
        min_v = val_cfg.get("min")
        max_v = val_cfg.get("max")
        if min_v is not None and num_val < float(min_v):
            return f"Trường '{field.label}' phải >= {min_v}."
        if max_v is not None and num_val > float(max_v):
            return f"Trường '{field.label}' phải <= {max_v}."

    if field.data_type == "LOV" and lov_values is not None:
        if str(value) not in lov_values:
            return f"Giá trị của '{field.label}' không nằm trong danh sách hợp lệ."

    if field.data_type == "MULTI_LOV" and lov_values is not None:
        invalid = [str(v) for v in (value or []) if str(v) not in lov_values]
        if invalid:
            return f"Giá trị {', '.join(invalid)} của '{field.label}' không nằm trong danh sách hợp lệ."

    return None


def validate_config(
    entity: EntityMeta,
    fields: list[FieldMeta],
    layout_json: dict[str, Any],
    *,
    table_columns: set[str] | None = None,
    active_lov_codes: set[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Kiểm tra toàn bộ cấu hình form trước khi lưu/publish. Trả {errors: [...], warnings: [...]}."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def _err(code: str, msg: str, field_code: str | None = None) -> None:
        errors.append({"code": code, "message": msg, "field_code": field_code})

    def _warn(code: str, msg: str, field_code: str | None = None) -> None:
        warnings.append({"code": code, "message": msg, "field_code": field_code})

    by_code: dict[str, FieldMeta] = {}
    used_core_cols: dict[str, str] = {}
    upper_table_cols = {c.upper() for c in table_columns} if table_columns is not None else None

    for f in fields:
        if not _FIELD_CODE_RE.match(f.field_code):
            _err("INVALID_FIELD_CODE", f"Mã field '{f.field_code}' sai định dạng (^[A-Z][A-Z0-9_]{{1,49}}$).", f.field_code)
        if f.field_code in by_code:
            _err("DUPLICATE_FIELD_CODE", f"Trùng mã field '{f.field_code}'.", f.field_code)
        by_code[f.field_code] = f

        if f.storage == "CORE":
            if not f.column_name or not _COL_NAME_RE.match(f.column_name):
                _err("CORE_COLUMN_INVALID", f"Field CORE '{f.field_code}' thiếu hoặc sai tên cột.", f.field_code)
            else:
                col_up = f.column_name.upper()
                if col_up in used_core_cols:
                    _err("CORE_COLUMN_DUPLICATE", f"Cột '{f.column_name}' bị dùng trùng bởi {used_core_cols[col_up]} và {f.field_code}.", f.field_code)
                used_core_cols[col_up] = f.field_code
                if upper_table_cols is not None and col_up not in upper_table_cols:
                    _err("CORE_COLUMN_MISSING", f"Cột '{f.column_name}' không tồn tại trong bảng {entity.table_name}.", f.field_code)
        elif f.storage == "EXT":
            if upper_table_cols is not None and f.field_code.upper() in upper_table_cols:
                _err(
                    "EXT_COLUMN_COLLISION",
                    f"Mã field EXT '{f.field_code}' trùng với cột vật lý của bảng {entity.table_name}.",
                    f.field_code,
                )
            if f.column_name and f.column_name.strip():
                _err(
                    "EXT_HAS_COLUMN_NAME",
                    f"Field EXT '{f.field_code}' không được gán tên cột vật lý (column_name).",
                    f.field_code,
                )

        if f.data_type in ("LOV", "MULTI_LOV"):
            if not f.lov_code:
                _err("LOV_REQUIRED", f"Field '{f.field_code}' kiểu {f.data_type} chưa chọn LOV.", f.field_code)
            elif (
                active_lov_codes is not None
                and f.lov_code not in SYSTEM_LOV_CODES
                and f.lov_code not in active_lov_codes
            ):
                _err("LOV_INACTIVE", f"LOV '{f.lov_code}' của '{f.field_code}' không tồn tại hoặc đã ngừng hoạt động.", f.field_code)

        val_cfg = f.validation_json or {}
        if val_cfg.get("regex"):
            pat = str(val_cfg["regex"])
            if len(pat) > MAX_REGEX_LEN:
                _err("REGEX_TOO_LONG", f"Regex của '{f.field_code}' vượt quá {MAX_REGEX_LEN} ký tự.", f.field_code)
            try:
                re.compile(pat)
            except re.error as exc:
                _err("INVALID_REGEX", f"Regex của '{f.field_code}' không hợp lệ: {exc}", f.field_code)

        if val_cfg.get("min") is not None and val_cfg.get("max") is not None:
            try:
                if float(val_cfg["min"]) > float(val_cfg["max"]):
                    _err("MIN_GT_MAX", f"Giá trị min > max ở field '{f.field_code}'.", f.field_code)
            except (TypeError, ValueError):
                _err("INVALID_MIN_MAX", f"Min/Max không hợp lệ ở field '{f.field_code}'.", f.field_code)

        if f.default_value not in (None, ""):
            try:
                coerced = coerce_value(f.data_type, f.default_value, f.format_json)
                msg = validate_field_value(f, coerced)
                if msg:
                    _err("INVALID_DEFAULT", f"Giá trị mặc định của '{f.field_code}' không đạt ràng buộc: {msg}", f.field_code)
            except CoercionError as exc:
                _err("INVALID_DEFAULT", f"Giá trị mặc định của '{f.field_code}' sai kiểu: {exc}", f.field_code)

    # Kiểm tra rules & vòng lặp
    for f in fields:
        for rule_attr in (f.visible_when, f.readonly_when):
            for dep in extract_rule_dependencies(rule_attr):
                if dep == f.field_code:
                    _err("SELF_RULE", f"Rule của '{f.field_code}' tự tham chiếu chính nó.", f.field_code)
                elif dep not in by_code or by_code[dep].status != "ACTIVE":
                    _err("RULE_TARGET_INVALID", f"Rule của '{f.field_code}' tham chiếu field '{dep}' không tồn tại hoặc INACTIVE.", f.field_code)

    for cyc in detect_rule_cycles(fields):
        _err("RULE_CYCLE", f"Phát hiện vòng lặp điều kiện liên quan đến '{cyc}'.", cyc)

    # Kiểm tra layout 12 cột
    placed: list[str] = []
    tabs = layout_json.get("tabs") or []
    tab_codes: set[str] = set()
    for tab in tabs:
        t_code = str(tab.get("code") or "")
        if t_code in tab_codes:
            _err("DUPLICATE_TAB", f"Trùng mã tab '{t_code}'.")
        tab_codes.add(t_code)
        tab_has_field = False
        sec_codes: set[str] = set()
        for sec in tab.get("sections") or []:
            s_code = str(sec.get("code") or "")
            if s_code in sec_codes:
                _err("DUPLICATE_SECTION", f"Trùng mã section '{s_code}' trong tab '{t_code}'.")
            sec_codes.add(s_code)
            rows = sec.get("rows") or []
            if not rows:
                _warn("EMPTY_SECTION", f"Section '{sec.get('label', s_code)}' đang rỗng.")
            for r_idx, row in enumerate(rows, start=1):
                if not row:
                    _err("EMPTY_ROW", f"Có dòng rỗng trong section '{s_code}'.")
                    continue
                total_span = 0
                for cell in row:
                    fc = cell.get("f")
                    span = int(cell.get("span") or 6)
                    if span < 1 or span > 12:
                        _err("INVALID_SPAN", f"Độ rộng của '{fc}' phải trong [1, 12].", fc)
                    total_span += span
                    if fc not in by_code:
                        _err("UNKNOWN_LAYOUT_FIELD", f"Layout tham chiếu field không tồn tại '{fc}'.", fc)
                    else:
                        tab_has_field = True
                        if fc in placed:
                            _err("DUPLICATE_PLACED_FIELD", f"Field '{fc}' xuất hiện nhiều hơn 1 lần trên form.", fc)
                        placed.append(fc)
                if total_span > 12:
                    _err("SPAN_OVERFLOW", f"Dòng {r_idx} của section '{s_code}' có tổng độ rộng {total_span} > 12.")
        if not tab_has_field:
            _warn("EMPTY_TAB", f"Tab '{tab.get('label', t_code)}' chưa có field nào.")

    placed_set = set(placed)
    for f in fields:
        if f.status == "ACTIVE" and f.field_code not in placed_set:
            if f.required:
                _err("REQUIRED_UNPLACED", f"Field bắt buộc '{f.field_code}' chưa được đặt lên form.", f.field_code)
            else:
                _warn("UNPLACED_ACTIVE_FIELD", f"Field '{f.field_code}' đang ACTIVE nhưng chưa đặt lên form.", f.field_code)

    return {"errors": errors, "warnings": warnings}
