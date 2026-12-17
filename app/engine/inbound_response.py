"""Động cơ dựng phản hồi HTTP tùy biến cho Inbound Data API theo (API × Method × Outcome).

Hàm thuần (zero DB, zero eval):
- Khớp mẫu theo thứ tự ưu tiên: `{METHOD}:{OUTCOME}` -> `*:{OUTCOME}` -> mặc định của ReconHub.
- Hỗ trợ placeholder `{{...}}`:
  + Nếu toàn bộ chuỗi là 1 placeholder duy nhất (vd `"{{$master[0].__ID}}"` hoặc `"{{$result.inserted}}"`):
    giữ nguyên kiểu dữ liệu JSON gốc (int, bool, list, dict, None, str).
  + Nếu chuỗi kết hợp văn bản và placeholder (vd `"Đơn {{$request.order_no}} thành công"`):
    nội suy thành chuỗi an toàn.
- Chặn tuyệt đối truy cập dunder (trừ cột chuẩn `__ID`) và chặn CRLF header injection.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.schemas.inbound_api import (
    FORBIDDEN_RESPONSE_HEADERS,
    RESPONSE_HEADER_NAME_REGEX,
    ResponseTemplateSpec,
)

_EXACT_PLACEHOLDER_RE = re.compile(r"^\{\{\s*([^{}]+?)\s*\}\}$")
_INLINE_PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_PATH_TOKEN_RE = re.compile(r"([^\.\[\]]+)|\[(\d+)\]")
_ALLOWED_ROOTS = frozenset({"$result", "$master", "$targets", "$request", "$error", "$system"})


def _to_json_safe(value: Any) -> Any:
    """Chuẩn hóa giá trị về kiểu JSON-safe (Decimal -> str, datetime/date -> ISO)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _to_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_safe(item) for item in value]
    return str(value)


def _lookup_mapping_key(mapping: Mapping[Any, Any], key: str) -> Any:
    """Tra khóa trên dict (ưu tiên khớp chính xác, dự phòng khớp không phân biệt hoa thường cho cột DB)."""
    if key in mapping:
        return mapping[key]
    key_up = key.upper()
    if key_up in mapping:
        return mapping[key_up]
    for mk, mv in mapping.items():
        if str(mk).upper() == key_up:
            return mv
    return None


def resolve_template_expr(expr: str, context: Mapping[str, Any]) -> Any:
    """Giải đường dẫn biểu thức an toàn (vd `$master[0].__ID`, `$master.ORDER_UUID`, `$request.order_no`)."""
    raw = str(expr or "").strip()
    if not raw:
        return None

    # Phân tách token theo dấu chấm và chỉ số [0]
    tokens: list[str | int] = []
    for match in _PATH_TOKEN_RE.finditer(raw):
        prop, idx_s = match.group(1), match.group(2)
        if prop is not None:
            tokens.append(prop.strip())
        elif idx_s is not None:
            tokens.append(int(idx_s))

    if not tokens or not isinstance(tokens[0], str):
        return None
    root_name = tokens[0]
    if root_name not in _ALLOWED_ROOTS:
        return None

    cur: Any = context.get(root_name)
    for tok in tokens[1:]:
        if cur is None:
            return None
        if isinstance(tok, int):
            if isinstance(cur, (list, tuple)) and 0 <= tok < len(cur):
                cur = cur[tok]
            else:
                return None
        else:
            # Chặn mọi thuộc tính dunder trừ cột hệ thống __ID
            if tok.startswith("__") and tok != "__ID":
                return None
            # Shorthand tiện lợi: $master.ORDER_UUID hoặc $master.__ID tự lấy phần tử đầu tiên $master[0]
            if isinstance(cur, list) and cur and isinstance(cur[0], Mapping):
                cur = _lookup_mapping_key(cur[0], tok)
            elif isinstance(cur, Mapping):
                cur = _lookup_mapping_key(cur, tok)
            else:
                return None
    return _to_json_safe(cur)


def _render_node(node: Any, context: Mapping[str, Any]) -> Any:
    if isinstance(node, str):
        exact = _EXACT_PLACEHOLDER_RE.match(node)
        if exact:
            return resolve_template_expr(exact.group(1), context)
        if "{{" not in node:
            return node

        def _repl(m: re.Match[str]) -> str:
            val = resolve_template_expr(m.group(1), context)
            if val is None:
                return ""
            if isinstance(val, bool):
                return "true" if val else "false"
            return str(val)

        return _INLINE_PLACEHOLDER_RE.sub(_repl, node)

    if isinstance(node, dict):
        return {str(k): _render_node(v, context) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_node(item, context) for item in node]
    return node


def resolve_response_template(
    post_action_cfg: Mapping[str, Any] | None,
    *,
    http_method: str,
    outcome: str,
) -> tuple[str | None, ResponseTemplateSpec | None]:
    """Tìm mẫu phản hồi phù hợp theo ưu tiên `{METHOD}:{OUTCOME}` -> `*:{OUTCOME}`."""
    if not isinstance(post_action_cfg, Mapping):
        return None, None
    raw_templates = post_action_cfg.get("response_templates")
    if not isinstance(raw_templates, Mapping) or not raw_templates:
        return None, None

    method_up = (http_method or "POST").strip().upper()
    outcome_up = (outcome or "SUCCESS").strip().upper()
    normalized: dict[str, Any] = {str(k).strip().upper(): v for k, v in raw_templates.items()}

    for candidate in (f"{method_up}:{outcome_up}", f"*:{outcome_up}"):
        raw_spec = normalized.get(candidate)
        if raw_spec is None:
            continue
        if isinstance(raw_spec, ResponseTemplateSpec):
            return candidate, raw_spec
        if isinstance(raw_spec, Mapping):
            return candidate, ResponseTemplateSpec.model_validate(dict(raw_spec))
    return None, None


def render_inbound_response(
    post_action_cfg: Mapping[str, Any] | None,
    *,
    http_method: str,
    outcome: str,
    default_status: int,
    default_body: Any,
    context: Mapping[str, Any],
) -> tuple[int, Any, dict[str, str], str | None]:
    """Áp dụng mẫu phản hồi tùy biến (nếu có); trả `(http_status, body, custom_headers, matched_key)`."""
    matched_key, spec = resolve_response_template(
        post_action_cfg,
        http_method=http_method,
        outcome=outcome,
    )
    if spec is None:
        return default_status, default_body, {}, None

    eff_status = int(spec.http_status) if spec.http_status is not None else int(default_status)
    if eff_status in (204, 304):
        eff_body: Any = None
    else:
        eff_body = _render_node(spec.body_template, context) if spec.body_template is not None else default_body

    eff_headers: dict[str, str] = {}
    for hk, hv_tpl in spec.headers.items():
        hk_clean = str(hk).strip()
        if not RESPONSE_HEADER_NAME_REGEX.match(hk_clean) or hk_clean.lower() in FORBIDDEN_RESPONSE_HEADERS:
            continue
        rendered_val = _render_node(hv_tpl, context)
        hv_str = "" if rendered_val is None else str(rendered_val)
        hv_str = hv_str.replace("\r", "").replace("\n", "").replace("\x00", "")[:512]
        if hv_str:
            eff_headers[hk_clean] = hv_str

    return eff_status, eff_body, eff_headers, matched_key
