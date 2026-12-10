"""Pure Rule Engine, Linter & Flow Simulator cho Hệ thống Quy trình phê duyệt nhiều cấp (Task 132).

Toàn bộ hàm trong module này là hàm thuần 100%:
- Không import SQLAlchemy, không truy cập DB hay I/O.
- Tuyệt đối không dùng ``eval()`` / ``exec()`` — chỉ đánh giá trên whitelist 11 toán tử an toàn.
- Mọi phép so sánh tiền tệ / số lượng bắt buộc dùng ``Decimal`` (không dùng ``float``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from app.core.time import utc_now_naive
from app.engine.approval_sla import (
    BusinessHoursConfig,
    compute_sla_due_at,
    resolve_delegated_approvers,
)
from app.schemas.approval import (
    ALLOWED_CONDITION_OPERATORS,
    OCR_SYSTEM_RULE_FIELDS,
    UNARY_OPERATORS,
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ConditionGroupDTO,
)
from app.schemas.ocr import parse_decimal_opt

_NUMERIC_SCHEMA_TYPES: frozenset[str] = frozenset({"decimal", "number", "currency", "int", "integer"})
_BOOL_SCHEMA_TYPES: frozenset[str] = frozenset({"bool", "boolean"})
_NUMERIC_ONLY_OPS: frozenset[str] = frozenset({"GT", "GTE", "LT", "LTE"})
_KNOWN_BOOL_FIELDS: frozenset[str] = frozenset(
    {"has_validation_error", "has_validation_warning", "has_assignee"}
)

ISSUE_DYNAMIC_FIELDS: list[dict[str, Any]] = [
    {"key": "status", "label": "Trạng thái chênh lệch", "type": "str", "group": "Xử lý chênh lệch"},
    {"key": "reason_code", "label": "Mã nguyên nhân", "type": "str", "group": "Xử lý chênh lệch"},
    {"key": "template_code", "label": "Mã Template đối soát", "type": "str", "group": "Xử lý chênh lệch"},
    {"key": "profile_code", "label": "Mã Profile", "type": "str", "group": "Xử lý chênh lệch"},
    {"key": "abs_diff_amount", "label": "Giá trị chênh lệch tuyệt đối", "type": "decimal", "group": "Xử lý chênh lệch"},
    {"key": "diff_amount", "label": "Giá trị chênh lệch", "type": "decimal", "group": "Xử lý chênh lệch"},
    {"key": "has_assignee", "label": "Đã phân công xử lý", "type": "bool", "group": "Xử lý chênh lệch"},
    {"key": "key_text", "label": "Khóa đối soát", "type": "str", "group": "Xử lý chênh lệch"},
]

_LINE_SNAPSHOT_TEXT_FIELDS: tuple[str, ...] = ("item_code", "item_name", "unit")
_LINE_SNAPSHOT_DEC_FIELDS: tuple[str, ...] = ("qty", "unit_price", "discount", "tax_rate", "line_amount")

_SYSTEM_FIELD_LABELS: dict[str, str] = {
    **{str(item["key"]): str(item["label"]) for item in OCR_SYSTEM_RULE_FIELDS},
    **{str(item["key"]): str(item["label"]) for item in ISSUE_DYNAMIC_FIELDS},
}

_OP_DISPLAY_VI: dict[str, str] = {
    "EQ": "=",
    "NEQ": "!=",
    "GT": ">",
    "GTE": ">=",
    "LT": "<",
    "LTE": "<=",
    "IN": "thuộc",
    "NOT_IN": "không thuộc",
    "CONTAINS": "chứa",
    "IS_EMPTY": "đang trống",
    "NOT_EMPTY": "có giá trị",
}


# ---------------------------------------------------------------------------
# Internal pure helpers
# ---------------------------------------------------------------------------


def _to_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    if isinstance(obj, Mapping):
        return dict(obj)
    return {}


def _get_ci(data: Mapping[str, Any], lower_key: str, upper_key: str | None = None, default: Any = None) -> Any:
    if lower_key in data:
        return data[lower_key]
    if upper_key and upper_key in data:
        return data[upper_key]
    return default


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def _try_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = parse_decimal_opt(value)
    except ValueError:
        return None
    if dec is not None and not dec.is_finite():
        return None
    return dec


def _try_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    if isinstance(value, Decimal):
        if value == Decimal("1"):
            return True
        if value == Decimal("0"):
            return False
        return None
    if isinstance(value, str):
        token = value.strip().casefold()
        if token in {"true", "y", "yes", "1"}:
            return True
        if token in {"false", "n", "no", "0"}:
            return False
    return None


def _canonical_decimal_str(dec: Decimal) -> str:
    if dec == Decimal("0"):
        return "0"
    text = format(dec.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _format_decimal_vi(dec: Decimal) -> str:
    canon = _canonical_decimal_str(dec)
    sign = "-" if canon.startswith("-") else ""
    body = canon[1:] if sign else canon
    if "." in body:
        int_part, frac_part = body.split(".", 1)
        int_fmt = f"{int(int_part):,}".replace(",", ".")
        return f"{sign}{int_fmt},{frac_part}"
    int_fmt = f"{int(body):,}".replace(",", ".")
    return f"{sign}{int_fmt}"


def _canonicalize_json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        return _canonical_decimal_str(value)
    if isinstance(value, int):
        return _canonical_decimal_str(Decimal(value))
    if isinstance(value, float):
        return _canonical_decimal_str(Decimal(str(value)))
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        return {
            str(k): _canonicalize_json_value(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonicalize_json_value(item) for item in value]
    return str(value)


def _normalize_schema_type(raw_type: str) -> str:
    lowered = raw_type.strip().lower()
    if lowered in _NUMERIC_SCHEMA_TYPES:
        return "decimal"
    if lowered in _BOOL_SCHEMA_TYPES:
        return "bool"
    if lowered in {"date", "datetime"}:
        return "date"
    return "str"


def _is_truthy_active(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        return value.strip().upper() in {"Y", "TRUE", "1", "YES"}
    return False


def _values_equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, bool) or isinstance(expected, bool):
        b_act = _try_bool(actual)
        b_exp = _try_bool(expected)
        return b_act is not None and b_exp is not None and b_act == b_exp
    if actual is None or expected is None:
        return actual is None and expected is None
    d_act = _try_decimal(actual)
    d_exp = _try_decimal(expected)
    if d_act is not None and d_exp is not None:
        return d_act == d_exp
    return str(actual).strip().casefold() == str(expected).strip().casefold()


def _extract_in_candidates(expected: Any) -> list[Any]:
    if expected is None:
        return []
    if isinstance(expected, (list, tuple, set)):
        return list(expected)
    if isinstance(expected, str):
        return [part.strip() for part in expected.split(",") if part.strip()]
    return [expected]


def has_condition_rules(rules_json: Mapping[str, Any] | ConditionGroupDTO | None) -> bool:
    """Kiểm tra đệ quy cây điều kiện có chứa ít nhất 1 leaf rule hợp lệ hay không."""
    if rules_json is None:
        return False
    node = _to_dict(rules_json)
    if not node:
        return False
    if "rules" in node:
        raw_rules = node.get("rules")
        if not isinstance(raw_rules, list) or not raw_rules:
            return False
        return any(has_condition_rules(_to_dict(child)) for child in raw_rules)
    return bool(str(node.get("field") or "").strip())


def _lookup_role_members(
    role_members_map: Mapping[str, Sequence[str]],
    role_code: str,
) -> Sequence[str]:
    if role_code in role_members_map:
        return role_members_map[role_code]
    upper = role_code.strip().upper()
    if upper in role_members_map:
        return role_members_map[upper]
    for k, v in role_members_map.items():
        if str(k).strip().upper() == upper:
            return v
    return ()


# ---------------------------------------------------------------------------
# 1. Dynamic Field Extraction
# ---------------------------------------------------------------------------


def extract_dynamic_fields_from_doc_types(
    doc_types: Sequence[Mapping[str, Any]],
    *,
    doc_type_codes: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Đọc động ``header_schema`` của các loại chứng từ và nối biến hệ thống OCR."""
    filter_codes = {
        str(c).strip().upper() for c in (doc_type_codes or ()) if str(c or "").strip()
    }
    fields: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for doc_type in doc_types:
        dt = _to_dict(doc_type)
        code = str(_get_ci(dt, "code", "CODE", "") or "").strip().upper()
        if filter_codes and code not in filter_codes:
            continue

        group_label = f"Header ({code})" if code else "Header chứng từ"
        header_schema = _get_ci(dt, "header_schema", "HEADER_SCHEMA_JSON", []) or []
        if not isinstance(header_schema, Sequence) or isinstance(header_schema, (str, bytes)):
            continue

        for raw_spec in header_schema:
            spec = _to_dict(raw_spec)
            key = str(spec.get("name") or spec.get("key") or "").strip()
            if not key or key in seen_keys:
                continue
            label = str(spec.get("label") or key).strip()
            raw_type = str(spec.get("data_type") or spec.get("type") or "string")
            seen_keys.add(key)
            fields.append(
                {
                    "key": key,
                    "label": label,
                    "type": _normalize_schema_type(raw_type),
                    "group": group_label,
                }
            )

    for sys_field in OCR_SYSTEM_RULE_FIELDS:
        sys_key = str(sys_field["key"])
        if sys_key in seen_keys:
            continue
        seen_keys.add(sys_key)
        fields.append(dict(sys_field))

    return fields


def extract_dynamic_fields_for_entity(
    entity_type: str,
    doc_types: Sequence[Mapping[str, Any]] | None = None,
    doc_type_codes: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Trả danh sách trường điều kiện động theo phân hệ ``entity_type`` (``OCR_DOC`` | ``ISSUE``)."""
    norm_entity = str(entity_type or "OCR_DOC").strip().upper()
    if norm_entity == "OCR_DOC":
        return extract_dynamic_fields_from_doc_types(doc_types or (), doc_type_codes=doc_type_codes)
    if norm_entity == "ISSUE":
        return [dict(item) for item in ISSUE_DYNAMIC_FIELDS]
    return []


# ---------------------------------------------------------------------------
# 2. Build OCR Evaluation Context
# ---------------------------------------------------------------------------


def build_ocr_eval_context(
    doc_row: Mapping[str, Any],
    doc_type_row: Mapping[str, Any] | None,
    line_count: int,
) -> dict[str, Any]:
    """Hợp nhất Header chứng từ (ép kiểu theo ``header_schema``) với biến hệ thống."""
    schema_types: dict[str, str] = {}
    if doc_type_row is not None:
        dt = _to_dict(doc_type_row)
        raw_schema = _get_ci(dt, "header_schema", "HEADER_SCHEMA_JSON", []) or []
        if isinstance(raw_schema, Sequence) and not isinstance(raw_schema, (str, bytes)):
            for raw_spec in raw_schema:
                spec = _to_dict(raw_spec)
                name = str(spec.get("name") or spec.get("key") or "").strip()
                if name:
                    raw_type = str(spec.get("data_type") or spec.get("type") or "string")
                    schema_types[name] = raw_type.strip().lower()

    raw_header = _get_ci(doc_row, "header", "HEADER_JSON", {})
    header: Mapping[str, Any] = raw_header if isinstance(raw_header, Mapping) else {}

    ctx: dict[str, Any] = {}
    for key, val in header.items():
        field_key = str(key).strip()
        if not field_key:
            continue
        declared_type = schema_types.get(field_key)
        if declared_type in _NUMERIC_SCHEMA_TYPES:
            if _is_empty(val):
                ctx[field_key] = None
            else:
                dec = _try_decimal(val)
                ctx[field_key] = dec if dec is not None else val
        elif declared_type in _BOOL_SCHEMA_TYPES:
            if _is_empty(val):
                ctx[field_key] = None
            else:
                parsed_bool = _try_bool(val)
                ctx[field_key] = parsed_bool if parsed_bool is not None else bool(val)
        elif declared_type is not None:
            ctx[field_key] = None if val is None else str(val).strip()
        else:
            # Trường động chưa khai báo sẵn trong header_schema: giữ nguyên (đổi float -> Decimal)
            if isinstance(val, float):
                ctx[field_key] = Decimal(str(val))
            else:
                ctx[field_key] = val

    raw_doc_type = _get_ci(doc_row, "doc_type_code", "DOC_TYPE_CODE")
    if not raw_doc_type and doc_type_row is not None:
        raw_doc_type = _get_ci(doc_type_row, "code", "CODE")
    doc_type_code = str(raw_doc_type or "").strip().upper()

    raw_channel = _get_ci(doc_row, "source_channel", "SOURCE_CHANNEL")
    source_channel = str(raw_channel or "WEB_UI").strip().upper() or "WEB_UI"

    raw_conf = _get_ci(doc_row, "confidence_score", "CONFIDENCE_SCORE")
    confidence_score = _try_decimal(raw_conf)

    raw_validation = _get_ci(doc_row, "validation", "VALIDATION_JSON", {})
    validation: Mapping[str, Any] = raw_validation if isinstance(raw_validation, Mapping) else {}
    raw_errors = validation.get("errors")
    raw_warnings = validation.get("warnings")

    ctx["doc_type_code"] = doc_type_code
    ctx["source_channel"] = source_channel
    ctx["confidence_score"] = confidence_score
    ctx["has_validation_error"] = bool(raw_errors)
    ctx["has_validation_warning"] = bool(raw_warnings)
    ctx["line_count"] = Decimal(int(line_count))

    return ctx


def build_issue_eval_context(
    issue: Mapping[str, Any],
    *,
    template_code: str = "",
    diff_amount: Decimal | str | int | float | None = None,
) -> dict[str, Any]:
    """Dựng ngữ cảnh đánh giá điều kiện cho phân hệ ``ISSUE`` (dùng ``Decimal`` thuần)."""
    issue_dict = _to_dict(issue)
    status = str(_get_ci(issue_dict, "status", "STATUS", "") or "").strip().upper()
    reason_code = str(_get_ci(issue_dict, "reason_code", "REASON_CODE", "") or "").strip().upper()

    raw_template = template_code or _get_ci(issue_dict, "template_code", "TEMPLATE_CODE", "")
    norm_template = str(raw_template or "").strip().upper()
    profile_code = str(_get_ci(issue_dict, "profile_code", "PROFILE_CODE", "") or "").strip().upper()
    key_text = str(_get_ci(issue_dict, "key_text", "KEY_TEXT", "") or "").strip()

    raw_diff: Any = diff_amount
    if raw_diff is None:
        raw_diff = _get_ci(issue_dict, "diff_amount", "DIFF_AMOUNT")
    diff_dec = _try_decimal(raw_diff)
    abs_diff_dec = abs(diff_dec) if diff_dec is not None else None

    assignee_id = _get_ci(issue_dict, "assignee_id", "ASSIGNEE_ID")
    assignee_username = _get_ci(issue_dict, "assignee_username", "ASSIGNEE_USERNAME")
    has_assignee = (not _is_empty(assignee_id)) or (not _is_empty(assignee_username))

    return {
        "status": status,
        "reason_code": reason_code,
        "template_code": norm_template,
        "profile_code": profile_code,
        "diff_amount": diff_dec,
        "abs_diff_amount": abs_diff_dec,
        "has_assignee": has_assignee,
        "key_text": key_text,
    }


# ---------------------------------------------------------------------------
# 3. Canonical Snapshot Hash (Integrity Lock)
# ---------------------------------------------------------------------------


def compute_ocr_snapshot_sha256(
    doc_row: Mapping[str, Any],
    lines: Sequence[Mapping[str, Any]],
) -> str:
    """Tính SHA-256 (64 hex) từ canonical JSON của chứng từ & các dòng hàng cốt lõi."""
    doc_type_code = str(_get_ci(doc_row, "doc_type_code", "DOC_TYPE_CODE", "") or "").strip().upper()
    raw_header = _get_ci(doc_row, "header", "HEADER_JSON", {})
    header: Mapping[str, Any] = raw_header if isinstance(raw_header, Mapping) else {}

    canonical_lines: list[dict[str, Any]] = []
    for raw_line in lines:
        line = _to_dict(raw_line)
        line_no = _safe_int(_get_ci(line, "line_no", "LINE_NO", 0)) or 0

        entry: dict[str, Any] = {"line_no": line_no}
        for txt_field in _LINE_SNAPSHOT_TEXT_FIELDS:
            val = _get_ci(line, txt_field, txt_field.upper())
            entry[txt_field] = "" if val is None else str(val).strip()

        for dec_field in _LINE_SNAPSHOT_DEC_FIELDS:
            val = _get_ci(line, dec_field, f"{dec_field.upper()}_DEC")
            if val is None:
                val = _get_ci(line, dec_field, dec_field.upper())
            if _is_empty(val):
                entry[dec_field] = None
            else:
                dec = _try_decimal(val)
                entry[dec_field] = _canonical_decimal_str(dec) if dec is not None else str(val).strip()

        canonical_lines.append(entry)

    canonical_lines.sort(
        key=lambda item: (
            int(item["line_no"]),
            str(item["item_code"]),
            str(item["item_name"]),
        )
    )

    payload = {
        "doc_type_code": doc_type_code,
        "header": _canonicalize_json_value(header),
        "lines": canonical_lines,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_issue_snapshot_sha256(issue: Mapping[str, Any]) -> str:
    """Tính SHA-256 (64 hex) canonical trên các trường nghiệp vụ chính của ``RECON_ISSUE``."""
    issue_dict = _to_dict(issue)
    payload = {
        "id": _safe_int(_get_ci(issue_dict, "id", "ID")),
        "status": str(_get_ci(issue_dict, "status", "STATUS", "") or "").strip().upper(),
        "reason_code": str(_get_ci(issue_dict, "reason_code", "REASON_CODE", "") or "").strip().upper(),
        "assignee_id": _safe_int(_get_ci(issue_dict, "assignee_id", "ASSIGNEE_ID")),
        "note": str(_get_ci(issue_dict, "note", "NOTE", "") or "").strip(),
        "profile_code": str(_get_ci(issue_dict, "profile_code", "PROFILE_CODE", "") or "").strip().upper(),
        "key_hash": str(_get_ci(issue_dict, "key_hash", "KEY_HASH", "") or "").strip(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# 4. Condition Evaluation Engine (Decimal + Safe Whitelist)
# ---------------------------------------------------------------------------


def _eval_leaf(leaf: Mapping[str, Any], context: Mapping[str, Any]) -> bool:
    field = str(leaf.get("field") or "").strip()
    op = str(leaf.get("op") or "").strip().upper()
    expected = leaf.get("value")

    if not field or op not in ALLOWED_CONDITION_OPERATORS:
        return False

    actual = context.get(field)

    if op == "IS_EMPTY":
        return _is_empty(actual)
    if op == "NOT_EMPTY":
        return not _is_empty(actual)

    if op in _NUMERIC_ONLY_OPS:
        if _is_empty(actual) or _is_empty(expected):
            return False
        d_act = _try_decimal(actual)
        d_exp = _try_decimal(expected)
        if d_act is None or d_exp is None:
            return False
        if op == "GT":
            return d_act > d_exp
        if op == "GTE":
            return d_act >= d_exp
        if op == "LT":
            return d_act < d_exp
        return d_act <= d_exp

    if op == "EQ":
        return _values_equal(actual, expected)
    if op == "NEQ":
        return not _values_equal(actual, expected)

    if op in {"IN", "NOT_IN"}:
        candidates = _extract_in_candidates(expected)
        matched = (not _is_empty(actual)) and any(_values_equal(actual, item) for item in candidates)
        return matched if op == "IN" else not matched

    if op == "CONTAINS":
        if actual is None or expected is None:
            return False
        if isinstance(actual, (list, tuple, set)):
            return any(_values_equal(item, expected) for item in actual)
        needle = str(expected).strip().casefold()
        if not needle:
            return False
        return needle in str(actual).strip().casefold()

    return False


def _eval_node(node: Any, context: Mapping[str, Any]) -> bool:
    data = _to_dict(node)
    if not data:
        return True
    if "rules" in data or "logic" in data:
        rules = data.get("rules")
        if not isinstance(rules, list) or not rules:
            return True
        logic = str(data.get("logic") or "ALL").strip().upper()
        if logic == "ANY":
            return any(_eval_node(child, context) for child in rules)
        return all(_eval_node(child, context) for child in rules)
    return _eval_leaf(data, context)


def evaluate_condition_group(
    rules_json: Mapping[str, Any] | ConditionGroupDTO | None,
    context: Mapping[str, Any],
) -> bool:
    """Đánh giá cây điều kiện ``ALL`` / ``ANY`` lồng cấp trên ``context`` bằng ``Decimal``."""
    if rules_json is None:
        return True
    return _eval_node(rules_json, context)


# ---------------------------------------------------------------------------
# 5 & 6. Policy Scope & Active Policy Matching
# ---------------------------------------------------------------------------


def matches_policy_scope(
    policy: Mapping[str, Any] | ApprovalPolicySaveDTO,
    entity_type: str,
    context: Mapping[str, Any],
) -> bool:
    """Kiểm tra ``entity_type``, ``doc_type_codes`` và ``source_channels`` của quy trình."""
    pol = _to_dict(policy)
    pol_entity = str(_get_ci(pol, "entity_type", "ENTITY_TYPE", "") or "").strip().upper()
    if pol_entity != entity_type.strip().upper():
        return False

    raw_scope = _get_ci(pol, "scope_filter", "SCOPE_FILTER_JSON", {})
    scope = _to_dict(raw_scope)

    raw_doc_types = scope.get("doc_type_codes") or []
    allowed_doc_types = {
        str(c).strip().upper() for c in raw_doc_types if str(c or "").strip()
    }
    if allowed_doc_types:
        ctx_doc_type = str(context.get("doc_type_code") or "").strip().upper()
        if ctx_doc_type not in allowed_doc_types:
            return False

    raw_channels = scope.get("source_channels") or []
    allowed_channels = {
        str(c).strip().upper() for c in raw_channels if str(c or "").strip()
    }
    if allowed_channels:
        ctx_channel = str(context.get("source_channel") or "WEB_UI").strip().upper()
        if ctx_channel not in allowed_channels:
            return False

    return True


def match_active_policy(
    policies: Sequence[dict[str, Any]],
    entity_type: str,
    context: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Chọn quy trình đang hoạt động khớp scope + condition có ``(priority, id)`` nhỏ nhất."""
    matched: list[dict[str, Any]] = []
    for policy in policies:
        if not _is_truthy_active(_get_ci(policy, "is_active", "IS_ACTIVE", False)):
            continue
        if not matches_policy_scope(policy, entity_type, context):
            continue
        cond = _get_ci(policy, "condition_rules", "CONDITION_RULES_JSON")
        if not evaluate_condition_group(cond, context):
            continue
        matched.append(policy)

    if not matched:
        return None

    matched.sort(
        key=lambda p: (
            _safe_int(_get_ci(p, "priority", "PRIORITY", 100)) if _safe_int(_get_ci(p, "priority", "PRIORITY", 100)) is not None else 100,
            _safe_int(_get_ci(p, "id", "ID", 0)) or 0,
        )
    )
    return matched[0]


# ---------------------------------------------------------------------------
# 7. Human-readable Vietnamese Condition Description
# ---------------------------------------------------------------------------


def _format_condition_value(field: str, op: str, value: Any) -> str:
    if isinstance(value, bool):
        return "Có" if value else "Không"
    if field in _KNOWN_BOOL_FIELDS:
        parsed_bool = _try_bool(value)
        if parsed_bool is not None:
            return "Có" if parsed_bool else "Không"
    if op in {"IN", "NOT_IN"}:
        items = _extract_in_candidates(value)
        return ", ".join(str(item) for item in items)
    if isinstance(value, (Decimal, int)):
        return _format_decimal_vi(Decimal(value))
    if op in _NUMERIC_ONLY_OPS:
        dec = _try_decimal(value)
        if dec is not None:
            return _format_decimal_vi(dec)
    if value is None:
        return ""
    return str(value).strip()


def _describe_node(node: Any, labels: Mapping[str, str], *, is_root: bool) -> str:
    data = _to_dict(node)
    if not data:
        return ""
    if "rules" in data or "logic" in data:
        rules = data.get("rules")
        if not isinstance(rules, list) or not rules:
            return ""
        logic = str(data.get("logic") or "ALL").strip().upper()
        joiner = " HOẶC " if logic == "ANY" else " VÀ "
        parts = [
            text
            for child in rules
            if (text := _describe_node(child, labels, is_root=False))
        ]
        if not parts:
            return ""
        joined = joiner.join(parts)
        if not is_root and len(parts) > 1:
            return f"({joined})"
        return joined

    field = str(data.get("field") or "").strip()
    op = str(data.get("op") or "").strip().upper()
    if not field or not op:
        return ""
    label = labels.get(field, field)
    op_text = _OP_DISPLAY_VI.get(op, op)
    if op in UNARY_OPERATORS:
        return f"{label} {op_text}"
    val_text = _format_condition_value(field, op, data.get("value"))
    return f"{label} {op_text} {val_text}".strip()


def describe_condition_group(
    rules_json: Mapping[str, Any] | ConditionGroupDTO | None,
    field_labels: Mapping[str, str] | None = None,
) -> str:
    """Sinh mô tả tiếng Việt ngắn gọn, dễ đọc cho Card Sơ đồ và ``SKIP_REASON``."""
    if rules_json is None:
        return ""
    labels = dict(_SYSTEM_FIELD_LABELS)
    if field_labels:
        labels.update(field_labels)
    return _describe_node(rules_json, labels, is_root=True)


# ---------------------------------------------------------------------------
# 8. Eligible Approver Resolution & Maker–Checker Enforcement
# ---------------------------------------------------------------------------


def _append_candidate_user(
    uname: str,
    *,
    seen: set[str],
    candidates: list[str],
    active_users: set[str] | None,
) -> None:
    cleaned = str(uname or "").strip()
    if not cleaned or cleaned in seen:
        return
    if active_users is not None and cleaned not in active_users:
        return
    seen.add(cleaned)
    candidates.append(cleaned)


def resolve_step_approver_details(
    step: Mapping[str, Any] | ApprovalPolicyStepDTO,
    role_members_map: Mapping[str, Sequence[str]],
    active_users: set[str] | None = None,
    *,
    maker_checker_mode: str = "NO_SELF_APPROVE",
    submitter_username: str | None = None,
    prior_approvers: set[str] | None = None,
    active_delegations: Sequence[Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
    entity_type: str | None = None,
    policy_id: int | None = None,
    escalated_refs: Sequence[str] | None = None,
    escalated_type: str | None = None,
) -> dict[str, Any]:
    """Giải quyết đầy đủ người duyệt hợp lệ (Vai trò/User + Leo thang + Ủy quyền 1 tầng + Maker–Checker)."""
    step_dict = _to_dict(step)
    approver_type = str(_get_ci(step_dict, "approver_type", "APPROVER_TYPE", "ROLE") or "ROLE").strip().upper()
    raw_refs = _get_ci(step_dict, "approver_refs", "APPROVER_REFS_JSON", []) or []

    base_approvers: list[str] = []
    seen: set[str] = set()

    if approver_type == "ROLE":
        for role_ref in raw_refs:
            role_code = str(role_ref or "").strip()
            if not role_code:
                continue
            for member in _lookup_role_members(role_members_map, role_code):
                _append_candidate_user(
                    member, seen=seen, candidates=base_approvers, active_users=active_users
                )
    else:
        for user_ref in raw_refs:
            _append_candidate_user(
                str(user_ref or ""), seen=seen, candidates=base_approvers, active_users=active_users
            )

    # Bổ sung người/vai trò được leo thang (ESCALATE_TO) nếu có
    if escalated_refs:
        eff_esc_type = str(escalated_type or "").strip().upper()
        for esc_ref in escalated_refs:
            ref = str(esc_ref or "").strip()
            if not ref:
                continue
            if eff_esc_type == "ROLE":
                for member in _lookup_role_members(role_members_map, ref):
                    _append_candidate_user(
                        member, seen=seen, candidates=base_approvers, active_users=active_users
                    )
            elif eff_esc_type == "USERS":
                _append_candidate_user(
                    ref, seen=seen, candidates=base_approvers, active_users=active_users
                )
            else:
                role_members = _lookup_role_members(role_members_map, ref)
                if role_members:
                    for member in role_members:
                        _append_candidate_user(
                            member, seen=seen, candidates=base_approvers, active_users=active_users
                        )
                else:
                    _append_candidate_user(
                        ref, seen=seen, candidates=base_approvers, active_users=active_users
                    )

    mode = str(maker_checker_mode or "NO_SELF_APPROVE").strip().upper()
    blocked_folded: set[str] = set()
    if mode in {"NO_SELF_APPROVE", "STRICT_FOUR_EYES"} and submitter_username:
        sub = submitter_username.strip()
        if sub:
            blocked_folded.add(sub.casefold())
    if mode == "STRICT_FOUR_EYES" and prior_approvers:
        for prior in prior_approvers:
            p = str(prior or "").strip()
            if p:
                blocked_folded.add(p.casefold())

    base_eligible: list[str] = []
    blocked: list[str] = []
    for uname in base_approvers:
        if uname.casefold() in blocked_folded:
            blocked.append(uname)
        else:
            base_eligible.append(uname)

    delegated_from_map: dict[str, str] = {}
    delegation_pairs: list[dict[str, str]] = []
    blocked_delegations: list[dict[str, str]] = []
    eligible = list(base_eligible)

    if active_delegations:
        eff_now = now_utc if now_utc is not None else utc_now_naive()
        if active_users is not None:
            eff_active_users = active_users
        else:
            inferred_active = set(base_approvers)
            for item in active_delegations:
                to_u = str(_get_ci(item, "to_username", "TO_USERNAME", "") or "").strip()
                if to_u:
                    inferred_active.add(to_u)
            eff_active_users = inferred_active

        del_res = resolve_delegated_approvers(
            base_approvers,
            active_delegations,
            active_users=eff_active_users,
            now_utc=eff_now,
            entity_type=entity_type,
            policy_id=policy_id,
            blocked_users=blocked_folded,
        )
        delegated_from_map = dict(del_res["delegated_from_map"])
        delegation_pairs = list(del_res["delegation_pairs"])
        blocked_delegations = list(del_res["blocked_delegations"])

        eligible_seen = set(eligible)
        for uname in del_res["effective_approvers"]:
            if uname not in eligible_seen:
                eligible_seen.add(uname)
                eligible.append(uname)

    reason_parts: list[str] = []
    if blocked:
        reason_parts.append(f"Đã chặn theo Maker–Checker ({mode}): {', '.join(blocked)}.")
    if blocked_delegations:
        blk_names = ", ".join(item["to_username"] for item in blocked_delegations)
        reason_parts.append(f"Đã chặn ủy quyền vi phạm Maker–Checker: {blk_names}.")
    maker_checker_reason = " ".join(reason_parts)

    return {
        "eligible_approvers": eligible,
        "blocked_approvers": blocked,
        "base_approvers": base_approvers,
        "delegated_from_map": delegated_from_map,
        "delegation_pairs": delegation_pairs,
        "blocked_delegations": blocked_delegations,
        "maker_checker_reason": maker_checker_reason,
    }


def resolve_step_eligible_approvers(
    step: Mapping[str, Any] | ApprovalPolicyStepDTO,
    role_members_map: Mapping[str, Sequence[str]],
    active_users: set[str] | None = None,
    *,
    maker_checker_mode: str = "NO_SELF_APPROVE",
    submitter_username: str | None = None,
    prior_approvers: set[str] | None = None,
    active_delegations: Sequence[Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
    entity_type: str | None = None,
    policy_id: int | None = None,
    escalated_refs: Sequence[str] | None = None,
    escalated_type: str | None = None,
) -> tuple[list[str], list[str]]:
    """Tính ``(eligible_usernames, blocked_usernames)`` theo Vai trò/User, Leo thang, Ủy quyền và Maker–Checker."""
    details = resolve_step_approver_details(
        step,
        role_members_map,
        active_users,
        maker_checker_mode=maker_checker_mode,
        submitter_username=submitter_username,
        prior_approvers=prior_approvers,
        active_delegations=active_delegations,
        now_utc=now_utc,
        entity_type=entity_type,
        policy_id=policy_id,
        escalated_refs=escalated_refs,
        escalated_type=escalated_type,
    )
    return list(details["eligible_approvers"]), list(details["blocked_approvers"])


# ---------------------------------------------------------------------------
# 9. Policy Definition Linter
# ---------------------------------------------------------------------------


def _lint_condition_node(
    node: Any,
    *,
    step_no: int | None,
    issues: list[dict[str, Any]],
) -> None:
    if node is None:
        return
    data = _to_dict(node)
    if not data:
        return
    if "rules" in data or "logic" in data:
        logic = str(data.get("logic") or "ALL").strip().upper()
        if logic not in {"ALL", "ANY"}:
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "INVALID_CONDITION",
                    "message": f"Toán tử nhóm điều kiện '{logic}' không hợp lệ (chỉ hỗ trợ ALL hoặc ANY).",
                }
            )
        rules = data.get("rules")
        if rules is None:
            return
        if not isinstance(rules, list):
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "INVALID_CONDITION",
                    "message": "Danh sách điều kiện (rules) phải là một mảng hợp lệ.",
                }
            )
            return
        for child in rules:
            _lint_condition_node(child, step_no=step_no, issues=issues)
        return

    field = str(data.get("field") or "").strip()
    op = str(data.get("op") or "").strip().upper()
    value = data.get("value")

    if not field:
        issues.append(
            {
                "level": "error",
                "step_no": step_no,
                "code": "INVALID_CONDITION",
                "message": "Điều kiện thiếu tên trường dữ liệu.",
            }
        )
        return

    if op not in ALLOWED_CONDITION_OPERATORS:
        issues.append(
            {
                "level": "error",
                "step_no": step_no,
                "code": "INVALID_CONDITION",
                "message": f"Toán tử '{op}' trên trường '{field}' không hợp lệ.",
            }
        )
        return

    if op not in UNARY_OPERATORS:
        if _is_empty(value):
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "INVALID_CONDITION",
                    "message": f"Điều kiện trên trường '{field}' thiếu giá trị so sánh.",
                }
            )
        elif op in _NUMERIC_ONLY_OPS and _try_decimal(value) is None:
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "INVALID_CONDITION",
                    "message": f"Giá trị so sánh số cho trường '{field}' không hợp lệ: {value!r}.",
                }
            )


def lint_policy_definition(
    policy: Mapping[str, Any] | ApprovalPolicySaveDTO,
    steps: Sequence[Mapping[str, Any] | ApprovalPolicyStepDTO],
    active_roles: set[str],
    active_users: set[str],
    role_members_map: Mapping[str, Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Kiểm lỗi cấu hình trực tiếp cho Canvas thiết kế quy trình phê duyệt."""
    issues: list[dict[str, Any]] = []
    pol = _to_dict(policy)

    # Kiểm tra biểu thức điều kiện mức quy trình
    _lint_condition_node(
        _get_ci(pol, "condition_rules", "CONDITION_RULES_JSON"),
        step_no=None,
        issues=issues,
    )

    if not steps:
        issues.append(
            {
                "level": "error",
                "step_no": None,
                "code": "NO_STEPS",
                "message": "Quy trình chưa có cấp duyệt nào.",
            }
        )
        return issues

    step_dicts = [_to_dict(s) for s in steps]
    step_nos: list[int] = [
        parsed if (parsed := _safe_int(_get_ci(s, "step_no", "STEP_NO"))) is not None else -1
        for s in step_dicts
    ]

    expected_seq = list(range(1, len(step_dicts) + 1))
    if len(set(step_nos)) != len(step_nos) or sorted(step_nos) != expected_seq:
        issues.append(
            {
                "level": "error",
                "step_no": None,
                "code": "NON_CONTIGUOUS_STEPS",
                "message": "Thứ tự cấp duyệt (step_no) phải liên tục từ 1 đến N và không trùng lặp.",
            }
        )

    active_roles_upper = {r.strip().upper() for r in active_roles if r and r.strip()}

    for s in sorted(step_dicts, key=lambda item: _safe_int(_get_ci(item, "step_no", "STEP_NO", 0)) or 0):
        step_no = _safe_int(_get_ci(s, "step_no", "STEP_NO"))
        approver_type = str(_get_ci(s, "approver_type", "APPROVER_TYPE", "ROLE") or "ROLE").strip().upper()
        raw_refs = _get_ci(s, "approver_refs", "APPROVER_REFS_JSON", []) or []
        refs = [str(ref).strip() for ref in raw_refs if str(ref or "").strip()]
        approval_mode = str(_get_ci(s, "approval_mode", "APPROVAL_MODE", "ANY_ONE") or "ANY_ONE").strip().upper()
        send_back_target = str(
            _get_ci(s, "send_back_target", "SEND_BACK_TARGET", "SUBMITTER") or "SUBMITTER"
        ).strip().upper()

        if not refs:
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "STEP_NO_APPROVERS",
                    "message": f"Cấp {step_no} chưa được gán người duyệt hoặc vai trò nào.",
                }
            )
        elif approver_type == "ROLE":
            for role_code in refs:
                if role_code.upper() not in active_roles_upper:
                    issues.append(
                        {
                            "level": "error",
                            "step_no": step_no,
                            "code": "ROLE_EMPTY_OR_UNKNOWN",
                            "message": f"Vai trò '{role_code}' không tồn tại hoặc đã ngừng hoạt động.",
                        }
                    )
                elif role_members_map is not None:
                    active_members = [
                        u for u in _lookup_role_members(role_members_map, role_code) if u in active_users
                    ]
                    if not active_members:
                        issues.append(
                            {
                                "level": "warning",
                                "step_no": step_no,
                                "code": "ROLE_EMPTY_OR_UNKNOWN",
                                "message": f"Vai trò '{role_code}' hiện chưa có người dùng đang hoạt động.",
                            }
                        )
        else:
            active_in_step = [u for u in refs if u in active_users]
            missing_users = [u for u in refs if u not in active_users]
            missing_level = "error" if not active_in_step else "warning"
            for uname in missing_users:
                issues.append(
                    {
                        "level": missing_level,
                        "step_no": step_no,
                        "code": "USER_INACTIVE_OR_UNKNOWN",
                        "message": f"Người dùng '{uname}' không tồn tại hoặc đã bị khóa.",
                    }
                )

        # Kiểm tra điều kiện skip của cấp
        _lint_condition_node(
            _get_ci(s, "skip_condition", "SKIP_CONDITION_JSON"),
            step_no=step_no,
            issues=issues,
        )

        # Chế độ ALL nhưng số người duyệt hợp lệ < 2
        if approval_mode == "ALL" and refs:
            can_count = approver_type != "ROLE" or role_members_map is not None
            if can_count:
                eligible_active, _ = resolve_step_eligible_approvers(
                    s,
                    role_members_map or {},
                    active_users,
                    maker_checker_mode="NONE",
                )
                if len(eligible_active) < 2:
                    issues.append(
                        {
                            "level": "warning",
                            "step_no": step_no,
                            "code": "ALL_MODE_SINGLE_APPROVER",
                            "message": f"Cấp {step_no} chọn chế độ Tất cả cùng duyệt nhưng hiện có ít hơn 2 người duyệt hợp lệ.",
                        }
                    )

        # Chế độ QUORUM: kiểm tra quorum_count >= 1 và <= số người duyệt hợp lệ
        if approval_mode == "QUORUM":
            quorum_count = _safe_int(_get_ci(s, "quorum_count", "QUORUM_COUNT"))
            if quorum_count is None or quorum_count < 1:
                issues.append(
                    {
                        "level": "error",
                        "step_no": step_no,
                        "code": "INVALID_QUORUM",
                        "message": f"Cấp {step_no} chọn chế độ Quorum nhưng số người duyệt tối thiểu phải từ 1 trở lên.",
                    }
                )
            elif refs:
                can_count = approver_type != "ROLE" or role_members_map is not None
                if can_count:
                    eligible_active, _ = resolve_step_eligible_approvers(
                        s,
                        role_members_map or {},
                        active_users,
                        maker_checker_mode="NONE",
                    )
                    if quorum_count > len(eligible_active):
                        issues.append(
                            {
                                "level": "error",
                                "step_no": step_no,
                                "code": "QUORUM_EXCEEDS_APPROVERS",
                                "message": (
                                    f"Cấp {step_no} yêu cầu tối thiểu {quorum_count} người duyệt (Quorum) "
                                    f"nhưng chỉ có {len(eligible_active)} người duyệt hợp lệ."
                                ),
                            }
                        )

        # Kiểm tra SLA & Leo thang quá hạn (Task 133)
        sla_hours = _safe_int(_get_ci(s, "sla_hours", "SLA_HOURS"))
        remind_before_minutes = _safe_int(_get_ci(s, "remind_before_minutes", "REMIND_BEFORE_MINUTES"))
        escalation_action = str(
            _get_ci(s, "escalation_action", "ESCALATION_ACTION", "NONE") or "NONE"
        ).strip().upper()
        raw_esc_type = _get_ci(s, "escalate_to_type", "ESCALATE_TO_TYPE")
        escalate_to_type = str(raw_esc_type or "").strip().upper()
        raw_esc_refs = _get_ci(s, "escalate_to_refs", "ESCALATE_TO_REFS_JSON", []) or []
        esc_refs = [str(ref).strip() for ref in raw_esc_refs if str(ref or "").strip()]

        if escalation_action != "NONE" and (sla_hours is None or sla_hours <= 0):
            issues.append(
                {
                    "level": "error",
                    "step_no": step_no,
                    "code": "ESCALATION_WITHOUT_SLA",
                    "message": (
                        f"Cấp {step_no} cấu hình hành động quá hạn ({escalation_action}) "
                        f"nhưng chưa thiết lập thời hạn SLA (giờ)."
                    ),
                }
            )

        if escalation_action == "ESCALATE_TO":
            if not esc_refs:
                issues.append(
                    {
                        "level": "error",
                        "step_no": step_no,
                        "code": "ESCALATE_TARGET_EMPTY",
                        "message": f"Cấp {step_no} chọn leo thang (ESCALATE_TO) nhưng chưa chọn người hoặc vai trò nhận.",
                    }
                )
            else:
                has_active_target = False
                if escalate_to_type == "ROLE":
                    for role_code in esc_refs:
                        if role_code.upper() not in active_roles_upper:
                            continue
                        if role_members_map is None:
                            has_active_target = True
                            break
                        if any(u in active_users for u in _lookup_role_members(role_members_map, role_code)):
                            has_active_target = True
                            break
                elif escalate_to_type == "USERS":
                    has_active_target = any(u in active_users for u in esc_refs)
                else:
                    for ref in esc_refs:
                        if ref in active_users:
                            has_active_target = True
                            break
                        if ref.upper() in active_roles_upper:
                            if role_members_map is None or any(
                                u in active_users for u in _lookup_role_members(role_members_map, ref)
                            ):
                                has_active_target = True
                                break

                if not has_active_target:
                    issues.append(
                        {
                            "level": "error",
                            "step_no": step_no,
                            "code": "ESCALATE_TARGET_EMPTY",
                            "message": (
                                f"Cấp {step_no} chọn leo thang (ESCALATE_TO) nhưng không có người dùng "
                                f"đang hoạt động nào trong danh sách nhận leo thang."
                            ),
                        }
                    )

        if (
            remind_before_minutes is not None
            and remind_before_minutes > 0
            and sla_hours is not None
            and sla_hours > 0
            and remind_before_minutes >= sla_hours * 60
        ):
            issues.append(
                {
                    "level": "warning",
                    "step_no": step_no,
                    "code": "SLA_REMIND_EXCEEDS_SLA",
                    "message": (
                        f"Cấp {step_no} có mốc nhắc trước hạn ({remind_before_minutes} phút) "
                        f"lớn hơn hoặc bằng thời hạn SLA ({sla_hours} giờ)."
                    ),
                }
            )

        # Cấp 1 có send_back_target == PREVIOUS_STEP
        if step_no == 1 and send_back_target == "PREVIOUS_STEP":
            issues.append(
                {
                    "level": "warning",
                    "step_no": 1,
                    "code": "STEP1_SENDBACK_PREVIOUS",
                    "message": "Cấp 1 không có cấp liền trước; trả về sửa sẽ chuyển về người trình ban đầu.",
                }
            )

    return issues


# ---------------------------------------------------------------------------
# 10. Policy Dry-run Flow Simulator
# ---------------------------------------------------------------------------


def simulate_policy_flow(
    policy: Mapping[str, Any] | ApprovalPolicySaveDTO,
    steps: Sequence[Mapping[str, Any] | ApprovalPolicyStepDTO],
    context: Mapping[str, Any],
    *,
    submitter_username: str | None,
    role_members_map: Mapping[str, Sequence[str]],
    active_users: set[str] | None = None,
    field_labels: Mapping[str, str] | None = None,
    active_delegations: Sequence[Mapping[str, Any]] | None = None,
    now_utc: datetime | None = None,
    business_cfg: BusinessHoursConfig | None = None,
) -> dict[str, Any]:
    """Mô phỏng luồng duyệt dự kiến (``WILL_RUN`` / ``WILL_SKIP`` / ``MAKER_CHECKER_CONFLICT``)."""
    pol = _to_dict(policy)
    policy_id = _safe_int(_get_ci(pol, "id", "ID"))
    entity_type = str(_get_ci(pol, "entity_type", "ENTITY_TYPE", "OCR_DOC") or "OCR_DOC").strip().upper()
    maker_checker_mode = str(
        _get_ci(pol, "maker_checker_mode", "MAKER_CHECKER_MODE", "NO_SELF_APPROVE") or "NO_SELF_APPROVE"
    ).strip().upper()
    sim_now = now_utc if now_utc is not None else utc_now_naive()

    matched_scope = matches_policy_scope(pol, entity_type, context)
    matched_condition = evaluate_condition_group(
        _get_ci(pol, "condition_rules", "CONDITION_RULES_JSON"),
        context,
    )
    will_trigger = matched_scope and matched_condition

    sorted_steps = sorted(
        (_to_dict(s) for s in steps),
        key=lambda item: _safe_int(_get_ci(item, "step_no", "STEP_NO", 0)) or 0,
    )

    prior_approvers: set[str] = set()
    step_results: list[dict[str, Any]] = []
    run_count = 0
    skip_count = 0
    conflict_count = 0

    for step in sorted_steps:
        step_no = _safe_int(_get_ci(step, "step_no", "STEP_NO", 0)) or 0
        step_name = str(_get_ci(step, "step_name", "STEP_NAME", f"Cấp {step_no}") or f"Cấp {step_no}")
        approval_mode = str(_get_ci(step, "approval_mode", "APPROVAL_MODE", "ANY_ONE") or "ANY_ONE").strip().upper()
        quorum_count = _safe_int(_get_ci(step, "quorum_count", "QUORUM_COUNT"))
        skip_cond = _get_ci(step, "skip_condition", "SKIP_CONDITION_JSON")

        sla_hours = _safe_int(_get_ci(step, "sla_hours", "SLA_HOURS"))
        sla_calendar_mode = str(
            _get_ci(step, "sla_calendar_mode", "SLA_CALENDAR_MODE", "WALL_CLOCK") or "WALL_CLOCK"
        ).strip().upper()
        escalation_action = str(
            _get_ci(step, "escalation_action", "ESCALATION_ACTION", "NONE") or "NONE"
        ).strip().upper()
        raw_esc_refs = _get_ci(step, "escalate_to_refs", "ESCALATE_TO_REFS_JSON", []) or []
        escalate_to_refs = [str(ref).strip() for ref in raw_esc_refs if str(ref or "").strip()]
        allow_bulk = _is_truthy_active(_get_ci(step, "allow_bulk", "ALLOW_BULK", False))

        predicted_due_dt = (
            compute_sla_due_at(sim_now, sla_hours, sla_calendar_mode, business_cfg=business_cfg)
            if sla_hours is not None and sla_hours > 0
            else None
        )
        predicted_due_at = predicted_due_dt.isoformat() if predicted_due_dt is not None else None

        details = resolve_step_approver_details(
            step,
            role_members_map,
            active_users,
            maker_checker_mode=maker_checker_mode,
            submitter_username=submitter_username,
            prior_approvers=prior_approvers,
            active_delegations=active_delegations,
            now_utc=sim_now,
            entity_type=entity_type,
            policy_id=policy_id,
        )
        eligible: list[str] = list(details["eligible_approvers"])
        blocked: list[str] = list(details["blocked_approvers"])
        delegation_pairs: list[dict[str, str]] = list(details["delegation_pairs"])
        blocked_delegations: list[dict[str, str]] = list(details["blocked_delegations"])

        if has_condition_rules(skip_cond) and evaluate_condition_group(skip_cond, context):
            skip_summary = describe_condition_group(skip_cond, field_labels)
            sim_status = "WILL_SKIP"
            reason = f"Tự động bỏ qua vì thỏa điều kiện: {skip_summary}" if skip_summary else "Tự động bỏ qua."
            skip_count += 1
        elif not eligible:
            skip_summary = ""
            sim_status = "MAKER_CHECKER_CONFLICT"
            if blocked:
                reason = (
                    f"Không còn người duyệt hợp lệ sau kiểm soát Maker–Checker "
                    f"(đã chặn: {', '.join(blocked)})."
                )
            else:
                reason = "Không có người duyệt đang hoạt động nào được phân công."
            conflict_count += 1
        elif approval_mode == "ALL" and blocked:
            skip_summary = ""
            sim_status = "MAKER_CHECKER_CONFLICT"
            reason = (
                f"Chế độ tất cả cùng duyệt (ALL) xung đột Maker–Checker vì "
                f"{', '.join(blocked)} bị chặn duyệt."
            )
            conflict_count += 1
        elif approval_mode == "QUORUM" and quorum_count is not None and len(eligible) < int(quorum_count):
            skip_summary = ""
            sim_status = "MAKER_CHECKER_CONFLICT"
            reason = (
                f"Không đủ số người duyệt tối thiểu ({int(quorum_count)}) "
                f"sau kiểm soát Maker–Checker (còn {len(eligible)})."
            )
            conflict_count += 1
        else:
            skip_summary = ""
            sim_status = "WILL_RUN"
            reason = f"Sẽ chạy với {len(eligible)} người duyệt hợp lệ."
            run_count += 1
            if maker_checker_mode == "STRICT_FOUR_EYES":
                if len(eligible) == 1:
                    prior_approvers.add(eligible[0])
                elif approval_mode == "ALL":
                    prior_approvers.update(eligible)
                elif approval_mode == "QUORUM" and quorum_count is not None and len(eligible) == int(quorum_count):
                    prior_approvers.update(eligible)

        step_results.append(
            {
                "step_no": step_no,
                "step_name": step_name,
                "sim_status": sim_status,
                "eligible_approvers": eligible,
                "blocked_approvers": blocked,
                "reason": reason,
                "skip_summary": skip_summary,
                "sla_hours": sla_hours,
                "sla_calendar_mode": sla_calendar_mode,
                "predicted_due_at": predicted_due_at,
                "escalation_action": escalation_action,
                "escalate_to_refs": escalate_to_refs,
                "allow_bulk": allow_bulk,
                "quorum_count": quorum_count,
                "delegation_pairs": delegation_pairs,
                "blocked_delegations": blocked_delegations,
            }
        )

    if not matched_scope:
        summary = "Chứng từ không thuộc phạm vi áp dụng của quy trình."
    elif not matched_condition:
        summary = "Chứng từ thuộc phạm vi nhưng không thỏa điều kiện kích hoạt quy trình."
    elif conflict_count > 0:
        summary = (
            f"Quy trình sẽ kích hoạt nhưng có {conflict_count} cấp gặp xung đột người duyệt / Maker–Checker "
            f"({run_count} cấp chạy, {skip_count} cấp bỏ qua)."
        )
    else:
        summary = f"Quy trình sẽ kích hoạt: {run_count} cấp cần duyệt, {skip_count} cấp tự động bỏ qua."

    return {
        "matched_scope": matched_scope,
        "matched_condition": matched_condition,
        "will_trigger": will_trigger,
        "steps": step_results,
        "summary": summary,
    }
