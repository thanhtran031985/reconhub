"""Reusable Dash Mantine UI builders cho Inbound Data API Studio (Task 1016 — Bước 2).

Quy ước bắt buộc:
- Thuần Dash Mantine Components 2.x (Mantine v8) + HTML cấu trúc + Lucide Icons.
- Không import chéo từ ``app.ui.pages.*`` (``UI-001``).
- Không hardcode mã màu hex hay kích thước px inline (dùng token DMC và class ``.ia-*``).
- Nhãn tiếng Việt sạch, không dấu chấm than, không emoji (``UI-007``).
- Mọi nút hành động trên thẻ danh sách là click-only (không tạo vòng lặp ``ALL`` theo ``UI-015``).
- Không đặt bất kỳ ``id`` nào kết thúc bằng ``-body`` (``CAND-UI-004``).
"""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from app.ui.components.approval_flow_diagram import format_vn_datetime

# ---------------------------------------------------------------------------
# Bản đồ trạng thái & nhãn tiếng Việt chuẩn
# tone thuộc tập token DMC: ok | info | warn | crit | off | purple
# ---------------------------------------------------------------------------

INBOUND_STATUS_META: dict[str, tuple[str, str, str]] = {
    "ACCEPTED": ("Đã tiếp nhận", "info", "lucide:inbox"),
    "PROCESSING": ("Đang xử lý", "info", "lucide:loader"),
    "VALIDATED": ("Đã kiểm tra", "purple", "lucide:check-check"),
    "APPLIED": ("Đã ghi dữ liệu", "ok", "lucide:check-circle-2"),
    "VALIDATION_FAILED": ("Lỗi dữ liệu (422)", "warn", "lucide:alert-triangle"),
    "FAILED": ("Thất bại", "crit", "lucide:x-circle"),
    "DLQ": ("Hàng đợi lỗi (DLQ)", "crit", "lucide:archive-x"),
    "ACTIVE": ("Đang bật", "ok", "lucide:check-circle-2"),
    "INACTIVE": ("Tạm ngưng", "off", "lucide:pause-circle"),
    "SYNC": ("Đồng bộ (SYNC)", "info", "lucide:zap"),
    "ASYNC": ("Bất đồng bộ (ASYNC)", "purple", "lucide:clock"),
}

AUTH_TYPE_LABELS: dict[str, str] = {
    "HMAC_SHA256": "Chữ ký HMAC-SHA256",
    "BEARER_TOKEN": "Bearer Token cố định",
    "API_KEY": "Khóa API Header",
    "OAUTH2_CLIENT_CREDENTIALS": "OAuth2 Client Credentials",
}

WRITE_ACTION_LABELS: dict[str, str] = {
    "INSERT": "Thêm mới (INSERT)",
    "UPDATE": "Cập nhật (UPDATE)",
    "UPSERT": "Thêm hoặc cập nhật (UPSERT)",
    "DELETE": "Xóa bản ghi (DELETE)",
    "ACTION_DRIVEN": "Theo hành động Payload",
    "REPLACE_BY_PARENT_KEY": "Thay thế theo khóa cha",
}

_DELETE_POLICY_LABELS: dict[str, str] = {
    "SOFT_DELETE": "Xóa mềm (SOFT_DELETE)",
    "HARD_DELETE": "Xóa cứng (HARD_DELETE)",
}

_WRITE_ACTION_TONES: dict[str, str] = {
    "INSERT": "ok",
    "UPDATE": "warn",
    "UPSERT": "info",
    "DELETE": "crit",
    "ACTION_DRIVEN": "info",
    "REPLACE_BY_PARENT_KEY": "purple",
}

_COMPARE_OP_LABELS: dict[str, str] = {
    "eq": "=",
    "neq": "≠",
    "gt": ">",
    "gte": "≥",
    "lt": "<",
    "lte": "≤",
    "in": "thuộc",
    "empty": "rỗng",
    "not_empty": "có giá trị",
}

_RULE_GROUP_SPECS: tuple[tuple[str, str, str], ...] = (
    ("fields", "Luật theo trường & Danh mục (Field / Lookup)", "lucide:list-checks"),
    ("conditional", "Luật điều kiện (When / Then)", "lucide:git-branch"),
    ("cross_field", "Luật chéo & Tổng dòng con (Cross-field / Sum)", "lucide:calculator"),
    ("referential", "Kiểm tra khóa cha (Referential exists_in)", "lucide:link-2"),
)


# ---------------------------------------------------------------------------
# Helpers nội bộ thuần túy
# ---------------------------------------------------------------------------


def _clean_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("!", ".").strip()


def _is_truthy(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    return str(value).strip().upper() in {"Y", "TRUE", "1", "YES"}


def _safe_int(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _format_json_block(value: Any, *, empty_text: str = "{}") -> str:
    if value is None:
        return empty_text
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return empty_text
        try:
            parsed = json.loads(stripped)
            return json.dumps(parsed, ensure_ascii=False, indent=2, default=_json_default)
        except ValueError:
            return stripped
    try:
        return json.dumps(value, ensure_ascii=False, indent=2, default=_json_default)
    except (TypeError, ValueError):
        return str(value)


def _format_http_status_badge(http_status: Any) -> Any:
    if http_status is None or http_status == "":
        return dmc.Badge("HTTP —", color="off", variant="light", size="xs", className="ia-status-badge")
    code = _safe_int(http_status, default=0)
    if 200 <= code < 300:
        tone = "ok"
    elif code >= 500:
        tone = "crit"
    elif code >= 400:
        tone = "warn"
    elif code > 0:
        tone = "info"
    else:
        tone = "off"
    label = f"HTTP {code}" if code > 0 else f"HTTP {http_status}"
    return dmc.Badge(
        label,
        color=tone,
        variant="light",
        size="xs",
        className="ia-status-badge ia-mono",
    )


def _summarize_condition_node(node: Any, depth: int = 0) -> str:
    if depth > 6 or not isinstance(node, Mapping):
        return ""
    if "and" in node and isinstance(node["and"], Sequence):
        parts = [_summarize_condition_node(child, depth + 1) for child in node["and"]]
        return " VÀ ".join(p for p in parts if p)
    if "or" in node and isinstance(node["or"], Sequence):
        parts = [_summarize_condition_node(child, depth + 1) for child in node["or"]]
        return " HOẶC ".join(p for p in parts if p)
    field = _clean_text(node.get("field"))
    op_raw = str(node.get("op") or "").strip().lower()
    op_lbl = _COMPARE_OP_LABELS.get(op_raw, op_raw)
    if op_raw in {"empty", "not_empty"}:
        return f"{field} {op_lbl}".strip()
    val = node.get("value")
    if isinstance(val, list):
        val_txt = "[" + ", ".join(str(v) for v in val[:6]) + ("]" if len(val) <= 6 else ", ...]")
    else:
        val_txt = str(val) if val is not None else ""
    return f"{field} {op_lbl} {val_txt}".strip()


def _format_mapping_source(raw_spec: Any) -> str:
    if isinstance(raw_spec, Mapping):
        src = _clean_text(raw_spec.get("source") or raw_spec.get("path") or raw_spec.get("field"))
        default_val = raw_spec.get("default")
        if src and default_val is not None:
            return f"{src} (mặc định: {default_val})"
        if src:
            return src
        if default_val is not None:
            return f"mặc định: {default_val}"
        return "biểu thức"
    return _clean_text(raw_spec) or "—"


def _resolve_status_meta(status: str | None) -> tuple[str, str, str]:
    raw = str(status or "").strip().upper()
    if not raw:
        return ("Không rõ", "off", "lucide:circle-dashed")
    return INBOUND_STATUS_META.get(raw, (raw, "off", "lucide:circle"))


def _render_validation_error_rows(errors: Sequence[Any]) -> html.Div:
    rows: list[Any] = []
    for err in errors:
        if not isinstance(err, Mapping):
            rows.append(
                html.Div(
                    [
                        DashIconify(icon="lucide:alert-circle", width=13),
                        html.Span(_clean_text(err)),
                    ],
                    className="ia-error-row",
                )
            )
            continue
        row_idx = err.get("row_index")
        path = _clean_text(err.get("path") or "$")
        field = _clean_text(err.get("field"))
        rule_code = _clean_text(err.get("rule_code") or "INVALID")
        message = _clean_text(err.get("message") or "Giá trị không hợp lệ")
        rows.append(
            html.Div(
                [
                    html.Div(
                        [
                            dmc.Badge(
                                f"Dòng {row_idx}" if row_idx is not None else "Payload",
                                color="off",
                                variant="light",
                                size="xs",
                                className="ia-mono",
                            ),
                            dmc.Badge(
                                rule_code,
                                color="crit",
                                variant="light",
                                size="xs",
                                className="ia-mono",
                            ),
                            html.Span(path, className="ia-chip-mono"),
                            html.Span(field, className="ia-chip-mono") if field else None,
                        ],
                        className="ia-chip-row",
                    ),
                    html.Div(message, className="ia-error-msg"),
                ],
                className="ia-error-row",
            )
        )
    return html.Div(rows, className="ia-error-list")


def _render_kpi_strip(items: Sequence[tuple[str, int, str]]) -> html.Div:
    pills: list[Any] = []
    for label, value, tone in items:
        pills.append(
            html.Div(
                [
                    html.Span(label, className="ia-kpi-pill-label"),
                    html.Span(str(value), className="ia-kpi-pill-value ia-mono"),
                ],
                className=f"ia-kpi-pill tone-{tone}",
            )
        )
    return html.Div(pills, className="ia-kpi-strip")


# ---------------------------------------------------------------------------
# 1. Status Badge
# ---------------------------------------------------------------------------


def inbound_status_badge(status: str | None) -> Any:
    """Dựng Badge trạng thái Inbound API luôn kèm icon Lucide, nhãn tiếng Việt và màu token."""
    label, tone, icon = _resolve_status_meta(status)
    return dmc.Badge(
        label,
        color=tone,
        variant="light",
        size="xs",
        leftSection=DashIconify(icon=icon, width=12),
        className="ia-status-badge",
    )


# ---------------------------------------------------------------------------
# 2. Structured 4-Stage Pipeline Card
# ---------------------------------------------------------------------------


def render_inbound_pipeline_card(api_detail: Mapping[str, Any] | None) -> Any:
    """Dựng thẻ Sơ đồ Pipeline 4 chặng tĩnh cho cấu hình Inbound Data API."""
    if not api_detail:
        return html.Div(
            [
                DashIconify(icon="lucide:workflow", width=18),
                html.Span("Chọn một Inbound API để xem sơ đồ luồng tiếp nhận."),
            ],
            className="ia-wf-empty",
        )

    code = _clean_text(api_detail.get("code")) or "API"
    name = _clean_text(api_detail.get("name")) or code
    is_active = _is_truthy(api_detail.get("is_active"), default=False)
    exec_mode = str(api_detail.get("execution_mode") or "SYNC").strip().upper()
    raw_methods = api_detail.get("allowed_methods") or ["POST"]
    if isinstance(raw_methods, str):
        methods = [m.strip().upper() for m in raw_methods.split(",") if m.strip()]
    else:
        methods = [str(m).strip().upper() for m in raw_methods if str(m).strip()]
    if not methods:
        methods = ["POST"]

    auth_type = str(api_detail.get("auth_type") or "HMAC_SHA256").strip().upper()
    auth_label = AUTH_TYPE_LABELS.get(auth_type, auth_type)
    oauth_client_id = _clean_text(api_detail.get("oauth_client_id"))
    api_key_header = _clean_text(api_detail.get("api_key_header") or "X-API-Key")

    rules_raw = api_detail.get("validation_rules")
    rules_map: Mapping[str, Any] = rules_raw if isinstance(rules_raw, Mapping) else {}
    n_fields = len(rules_map.get("fields") or []) if isinstance(rules_map.get("fields"), Sequence) else 0
    n_cond = len(rules_map.get("conditional") or []) if isinstance(rules_map.get("conditional"), Sequence) else 0
    n_cross = len(rules_map.get("cross_field") or []) if isinstance(rules_map.get("cross_field"), Sequence) else 0
    n_ref = len(rules_map.get("referential") or []) if isinstance(rules_map.get("referential"), Sequence) else 0
    total_rules = n_fields + n_cond + n_cross + n_ref

    raw_targets = api_detail.get("targets")
    targets_list: list[Mapping[str, Any]] = (
        [t for t in raw_targets if isinstance(t, Mapping)] if isinstance(raw_targets, Sequence) else []
    )
    sorted_targets = sorted(targets_list, key=lambda t: _safe_int(t.get("step_order"), 0))
    delete_policy = str(api_detail.get("delete_policy") or "SOFT_DELETE").strip().upper()
    delete_label = _DELETE_POLICY_LABELS.get(delete_policy, delete_policy)

    # Stage 1: Bên thứ 3 gửi vào
    stage_1 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("1", className="ia-wf-step-num"),
                            html.Span("Bên thứ 3 gửi vào", className="ia-wf-step-label"),
                        ],
                        className="ia-wf-stage-title",
                    ),
                    inbound_status_badge(exec_mode),
                ],
                className="ia-wf-stage-head",
            ),
            html.Div(
                [
                    *[html.Span(m, className="ia-wf-meta-chip ia-mono") for m in methods],
                    html.Span(f"/api/v1/ingest/{code}", className="ia-wf-meta-chip ia-mono"),
                ],
                className="ia-wf-meta",
            ),
        ],
        className=f"ia-wf-stage tone-{'info' if is_active else 'off'}",
    )

    # Stage 2: Xác thực & Chống trùng
    auth_chips: list[Any] = [
        html.Span("Idempotency-Key", className="ia-wf-meta-chip ia-mono"),
    ]
    if auth_type == "OAUTH2_CLIENT_CREDENTIALS" and oauth_client_id:
        auth_chips.append(
            html.Span(f"Client: {oauth_client_id}", className="ia-wf-meta-chip ia-mono"),
        )
    elif auth_type == "API_KEY":
        auth_chips.append(
            html.Span(f"Header: {api_key_header}", className="ia-wf-meta-chip ia-mono"),
        )

    stage_2 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("2", className="ia-wf-step-num"),
                            html.Span("Xác thực & Chống trùng", className="ia-wf-step-label"),
                        ],
                        className="ia-wf-stage-title",
                    ),
                    dmc.Badge(
                        auth_label,
                        color="purple" if auth_type == "OAUTH2_CLIENT_CREDENTIALS" else "info",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:shield-check", width=11),
                        className="ia-status-badge",
                    ),
                ],
                className="ia-wf-stage-head",
            ),
            html.Div(auth_chips, className="ia-wf-meta"),
        ],
        className="ia-wf-stage tone-purple",
    )

    # Stage 3: Kiểm tra Payload động
    stage_3 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("3", className="ia-wf-step-num"),
                            html.Span("Kiểm tra Payload động", className="ia-wf-step-label"),
                        ],
                        className="ia-wf-stage-title",
                    ),
                    dmc.Badge(
                        f"{total_rules} luật" if total_rules > 0 else "Chưa có luật",
                        color="ok" if total_rules > 0 else "off",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:list-checks", width=11),
                        className="ia-status-badge",
                    ),
                ],
                className="ia-wf-stage-head",
            ),
            html.Div(
                [
                    html.Span(f"Trường/Danh mục: {n_fields}", className="ia-wf-meta-chip"),
                    html.Span(f"Điều kiện: {n_cond}", className="ia-wf-meta-chip"),
                    html.Span(f"Chéo/Tổng con: {n_cross}", className="ia-wf-meta-chip"),
                    html.Span(f"Khóa cha: {n_ref}", className="ia-wf-meta-chip"),
                ],
                className="ia-wf-meta",
            ),
        ],
        className=f"ia-wf-stage tone-{'ok' if total_rules > 0 else 'off'}",
    )

    # Stage 4: Ghi Cha–Con nguyên tử
    target_chips: list[Any] = []
    for tgt in sorted_targets:
        tbl = _clean_text(tgt.get("table_name") or tgt.get("dataset_code") or tgt.get("target_name")) or "RECON_DS"
        act = str(tgt.get("write_action_default") or "UPSERT").strip().upper()
        act_lbl = WRITE_ACTION_LABELS.get(act, act)
        target_chips.append(
            html.Span(f"{tbl} · {act_lbl}", className="ia-wf-meta-chip ia-mono"),
        )
    if not target_chips:
        target_chips.append(html.Span("Chưa cấu hình bảng đích", className="ia-wf-meta-chip"))
    target_chips.append(html.Span(f"Chính sách xóa: {delete_label}", className="ia-wf-meta-chip"))

    stage_4 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("4", className="ia-wf-step-num"),
                            html.Span("Ghi Cha–Con nguyên tử", className="ia-wf-step-label"),
                        ],
                        className="ia-wf-stage-title",
                    ),
                    dmc.Badge(
                        f"{len(sorted_targets)} bảng đích",
                        color="ok" if sorted_targets else "warn",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:database", width=11),
                        className="ia-status-badge",
                    ),
                ],
                className="ia-wf-stage-head",
            ),
            html.Div(target_chips, className="ia-wf-meta"),
        ],
        className=f"ia-wf-stage tone-{'ok' if sorted_targets else 'warn'}",
    )

    header = html.Div(
        [
            html.Div(
                [
                    DashIconify(icon="lucide:workflow", width=14),
                    html.Span(code, className="ia-chip-mono"),
                    html.Span(name, className="ia-wf-card-title"),
                ],
                className="ia-wf-head-left",
            ),
            html.Div(
                [
                    inbound_status_badge("ACTIVE" if is_active else "INACTIVE"),
                    inbound_status_badge(exec_mode),
                ],
                className="ia-chip-row",
            ),
        ],
        className="ia-wf-head",
    )

    return html.Div(
        [
            header,
            html.Div([stage_1, stage_2, stage_3, stage_4], className="ia-wf-grid"),
        ],
        className="ia-wf-card",
    )


# ---------------------------------------------------------------------------
# 3. Validation Rules List (4 nhóm, click-only delete buttons)
# ---------------------------------------------------------------------------


def _describe_field_rule(rule: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    path = _clean_text(rule.get("records_path") or "$")
    field = _clean_text(rule.get("field")) or "—"
    badges: list[str] = []
    if _is_truthy(rule.get("required")):
        badges.append("Bắt buộc")
    if rule.get("data_type"):
        badges.append(f"Kiểu: {rule['data_type']}")
    if rule.get("min_value") is not None or rule.get("max_value") is not None:
        lo = rule.get("min_value")
        hi = rule.get("max_value")
        badges.append(f"Khoảng: {lo if lo is not None else '-∞'} .. {hi if hi is not None else '+∞'}")
    if rule.get("min_length") is not None or rule.get("max_length") is not None:
        lo_l = rule.get("min_length")
        hi_l = rule.get("max_length")
        badges.append(f"Độ dài: {lo_l if lo_l is not None else 0} .. {hi_l if hi_l is not None else '∞'}")
    if rule.get("regex"):
        badges.append(f"Regex: {rule['regex']}")
    if isinstance(rule.get("enum"), Sequence) and not isinstance(rule.get("enum"), str) and rule["enum"]:
        enum_vals = ", ".join(str(x) for x in rule["enum"][:6])
        badges.append(f"Tập giá trị: {enum_vals}")
    if rule.get("date_format"):
        badges.append(f"Định dạng ngày: {rule['date_format']}")
    lookup = rule.get("lookup")
    if isinstance(lookup, Mapping) and lookup.get("lookup_type"):
        badges.append(f"Danh mục: {lookup['lookup_type']}")
    msg = _clean_text(rule.get("message"))
    if msg:
        badges.append(msg)
    return path, field, badges


def _describe_conditional_rule(rule: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    path = _clean_text(rule.get("records_path") or "$")
    name = _clean_text(rule.get("name")) or "Luật điều kiện"
    details: list[str] = []
    when_txt = _summarize_condition_node(rule.get("when"))
    if when_txt:
        details.append(f"Khi: {when_txt}")
    then_req = rule.get("then_required")
    if isinstance(then_req, Sequence) and not isinstance(then_req, str) and then_req:
        details.append("Bắt buộc: " + ", ".join(str(x) for x in then_req))
    then_rules = rule.get("then_rules")
    if isinstance(then_rules, Sequence) and then_rules:
        details.append(f"Kèm {len(then_rules)} luật con")
    msg = _clean_text(rule.get("message"))
    if msg:
        details.append(msg)
    return path, name, details


def _describe_cross_field_rule(rule: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    path = _clean_text(rule.get("records_path") or "$")
    name = _clean_text(rule.get("name")) or "Luật đối chiếu chéo"
    left = _clean_text(rule.get("left"))
    op_raw = str(rule.get("op") or "eq").strip().lower()
    op_lbl = _COMPARE_OP_LABELS.get(op_raw, op_raw)
    right = _clean_text(rule.get("right"))
    details: list[str] = [f"{left} {op_lbl} {right}".strip()]
    tol = rule.get("tolerance")
    if tol is not None and str(tol) not in {"0", "0.0", "0.00"}:
        details.append(f"Sai số: ±{tol}")
    cmp_as = _clean_text(rule.get("compare_as"))
    if cmp_as and cmp_as != "AUTO":
        details.append(f"Kiểu so: {cmp_as}")
    msg = _clean_text(rule.get("message"))
    if msg:
        details.append(msg)
    return path, name, details


def _describe_referential_rule(rule: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    path = _clean_text(rule.get("records_path") or "$")
    field = _clean_text(rule.get("field")) or "—"
    ds_code = _clean_text(rule.get("dataset_code")).upper()
    table_lbl = ds_code if ds_code.startswith("RECON_DS_") else f"RECON_DS_{ds_code}" if ds_code else "RECON_DS"
    key_col = _clean_text(rule.get("key_col")).upper()
    details: list[str] = [f"Tồn tại trong {table_lbl}.{key_col}" if key_col else f"Tồn tại trong {table_lbl}"]
    if _is_truthy(rule.get("exclude_deleted"), default=True):
        details.append("Bỏ qua bản ghi đã xóa mềm")
    if rule.get("when"):
        when_txt = _summarize_condition_node(rule.get("when"))
        if when_txt:
            details.append(f"Khi: {when_txt}")
    msg = _clean_text(rule.get("message"))
    if msg:
        details.append(msg)
    return path, field, details


def render_validation_rules_list(
    rules_dict: Mapping[str, Any] | None,
    *,
    disabled: bool = False,
) -> Any:
    """Dựng danh sách luật kiểm tra Payload phân theo 4 nhóm chuẩn, nút xóa click-only (UI-015)."""
    rules_map: Mapping[str, Any] = rules_dict if isinstance(rules_dict, Mapping) else {}
    group_items: dict[str, list[Mapping[str, Any]]] = {}
    total_count = 0
    for group_key, _, _ in _RULE_GROUP_SPECS:
        raw_list = rules_map.get(group_key)
        clean_list = [r for r in raw_list if isinstance(r, Mapping)] if isinstance(raw_list, Sequence) else []
        group_items[group_key] = clean_list
        total_count += len(clean_list)

    if total_count == 0:
        return html.Div(
            [
                DashIconify(icon="lucide:shield-check", width=15),
                html.Span("Chưa có luật kiểm tra payload nào. Thêm luật ở biểu mẫu phía trên hoặc cài bộ mẫu chuẩn."),
            ],
            className="ia-empty-inline",
        )

    sections: list[Any] = []
    badge_meta: dict[str, tuple[str, str]] = {
        "fields": ("Trường", "info"),
        "conditional": ("Điều kiện", "purple"),
        "cross_field": ("Chéo / Tổng", "warn"),
        "referential": ("Khóa cha", "ok"),
    }

    for group_key, group_title, group_icon in _RULE_GROUP_SPECS:
        items = group_items[group_key]
        tag_label, tag_color = badge_meta[group_key]
        cards: list[Any] = []
        for idx, rule in enumerate(items):
            if group_key == "fields":
                target_path, target_name, details = _describe_field_rule(rule)
            elif group_key == "conditional":
                target_path, target_name, details = _describe_conditional_rule(rule)
            elif group_key == "cross_field":
                target_path, target_name, details = _describe_cross_field_rule(rule)
            else:
                target_path, target_name, details = _describe_referential_rule(rule)

            cards.append(
                html.Div(
                    [
                        html.Div(
                            [
                                html.Div(
                                    [
                                        dmc.Badge(tag_label, color=tag_color, variant="light", size="xs"),
                                        html.Span(target_path, className="ia-chip-mono"),
                                        html.Span(target_name, className="ia-rule-target"),
                                    ],
                                    className="ia-chip-row",
                                ),
                                html.Div(
                                    " · ".join(details) if details else "Áp dụng chuẩn mặc định",
                                    className="ia-rule-card-meta",
                                ),
                            ],
                            className="ia-rule-card-main",
                        ),
                        dmc.ActionIcon(
                            DashIconify(icon="lucide:trash-2", width=13),
                            id={"type": "ia-rule-del-btn", "group": group_key, "idx": idx},
                            variant="subtle",
                            color="crit",
                            size="xs",
                            disabled=disabled,
                            **{"aria-label": f"Xóa luật {tag_label} thứ {idx + 1}"},
                        ),
                    ],
                    className="ia-rule-card",
                )
            )

        section_content: Any = (
            html.Div(cards, className="ia-rule-list")
            if cards
            else html.Div("Không có luật nào trong nhóm này.", className="ia-empty-inline")
        )
        sections.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Div(
                                [
                                    DashIconify(icon=group_icon, width=13),
                                    html.Span(group_title, className="ia-rule-group-title"),
                                ],
                                className="ia-chip-row",
                            ),
                            dmc.Badge(
                                str(len(items)),
                                color=tag_color if items else "off",
                                variant="light",
                                size="xs",
                            ),
                        ],
                        className="ia-rule-group-head",
                    ),
                    section_content,
                ],
                className="ia-rule-group",
            )
        )

    return html.Div(sections, className="ia-rule-groups-wrap")


# ---------------------------------------------------------------------------
# 4. Multi-Target Parent -> Child List
# ---------------------------------------------------------------------------


def render_targets_list(
    targets: Sequence[Mapping[str, Any]],
    *,
    dataset_map: Mapping[int, Mapping[str, Any]],
    disabled: bool = False,
) -> Any:
    """Dựng danh sách thẻ bảng đích Cha–Con theo thứ tự step_order với nút Sửa/Xóa click-only."""
    if not targets:
        return html.Div(
            [
                DashIconify(icon="lucide:database", width=15),
                html.Span("Chưa cấu hình bảng đích Dataset nào. Thêm ít nhất một bảng đích trước khi bật API."),
            ],
            className="ia-empty-inline",
        )

    indexed = sorted(
        enumerate(targets),
        key=lambda pair: (_safe_int(pair[1].get("step_order"), 0), pair[0]),
    )
    cards: list[Any] = []

    for orig_idx, tgt in indexed:
        step_order = _safe_int(tgt.get("step_order"), orig_idx + 1)
        target_name = _clean_text(tgt.get("target_name")) or f"Bảng đích {step_order}"
        ds_id = _safe_int(tgt.get("target_dataset_id"), 0)
        ds_meta = dataset_map.get(ds_id) if ds_id else None
        table_name = (
            _clean_text(tgt.get("table_name"))
            or (_clean_text(ds_meta.get("table_name") or ds_meta.get("TABLE_NAME")) if ds_meta else "")
            or _clean_text(tgt.get("dataset_code"))
            or f"DATASET_{ds_id}"
        )
        records_path = _clean_text(tgt.get("records_path") or "$")
        write_action = str(tgt.get("write_action_default") or "UPSERT").strip().upper()
        write_label = WRITE_ACTION_LABELS.get(write_action, write_action)
        write_tone = _WRITE_ACTION_TONES.get(write_action, "info")
        is_enabled = _is_truthy(tgt.get("is_enabled"), default=True)

        bkeys = [str(c).strip().upper() for c in (tgt.get("business_key_cols") or []) if str(c).strip()]
        pkeys = [str(c).strip().upper() for c in (tgt.get("parent_key_cols") or []) if str(c).strip()]
        inherit_raw = tgt.get("parent_key_inherit")
        inherit_map: Mapping[str, Any] = inherit_raw if isinstance(inherit_raw, Mapping) else {}
        mapping_raw = tgt.get("field_mapping")
        field_map: Mapping[str, Any] = mapping_raw if isinstance(mapping_raw, Mapping) else {}

        head_badges: list[Any] = [
            dmc.Badge(write_label, color=write_tone, variant="light", size="xs"),
        ]
        if not is_enabled:
            head_badges.append(dmc.Badge("Đang tắt", color="off", variant="light", size="xs"))

        meta_rows: list[Any] = [
            html.Div(
                [
                    html.Span("Bảng đích:", className="ia-meta-label"),
                    html.Span(table_name, className="ia-chip-mono"),
                    html.Span("Đường dẫn mảng:", className="ia-meta-label"),
                    html.Span(records_path, className="ia-chip-mono"),
                ],
                className="ia-chip-row",
            )
        ]

        key_chips: list[Any] = []
        if bkeys:
            key_chips.append(html.Span("Khóa nghiệp vụ:", className="ia-meta-label"))
            key_chips.extend(html.Span(col, className="ia-chip-mono") for col in bkeys)
        if pkeys:
            key_chips.append(html.Span("Khóa cha:", className="ia-meta-label"))
            key_chips.extend(html.Span(col, className="ia-chip-mono") for col in pkeys)
        if key_chips:
            meta_rows.append(html.Div(key_chips, className="ia-chip-row"))

        if inherit_map:
            inherit_chips: list[Any] = [html.Span("Kế thừa khóa cha:", className="ia-meta-label")]
            for child_col, parent_src in inherit_map.items():
                inherit_chips.append(
                    html.Span(f"{child_col} ← {parent_src}", className="ia-chip-mono"),
                )
            meta_rows.append(html.Div(inherit_chips, className="ia-chip-row"))

        if field_map:
            map_chips: list[Any] = [html.Span("Ánh xạ cột:", className="ia-meta-label")]
            for dst_col, src_spec in field_map.items():
                map_chips.append(
                    html.Span(f"{dst_col} ← {_format_mapping_source(src_spec)}", className="ia-chip-mono"),
                )
            meta_rows.append(html.Div(map_chips, className="ia-chip-row"))

        cards.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Span(f"Bước {step_order}", className="ia-wf-step-num"),
                                    html.Span(target_name, className="ia-target-title"),
                                    *head_badges,
                                ],
                                className="ia-chip-row",
                            ),
                            html.Div(
                                [
                                    dmc.Button(
                                        "Sửa",
                                        id={"type": "ia-tgt-edit-btn", "idx": orig_idx},
                                        size="xs",
                                        variant="light",
                                        color="primary",
                                        leftSection=DashIconify(icon="lucide:pencil", width=12),
                                        disabled=disabled,
                                    ),
                                    dmc.Button(
                                        "Xóa",
                                        id={"type": "ia-tgt-del-btn", "idx": orig_idx},
                                        size="xs",
                                        variant="subtle",
                                        color="crit",
                                        leftSection=DashIconify(icon="lucide:trash-2", width=12),
                                        disabled=disabled,
                                    ),
                                ],
                                className="ia-target-actions",
                            ),
                        ],
                        className="ia-target-card-head",
                    ),
                    html.Div(meta_rows, className="ia-target-card-meta"),
                ],
                className="ia-target-card",
            )
        )

    return html.Div(cards, className="ia-target-list")


# ---------------------------------------------------------------------------
# 5. Sample JSON Field Tree
# ---------------------------------------------------------------------------


def _format_sample_field_chip(item: Any) -> str:
    if isinstance(item, Mapping):
        path = _clean_text(item.get("path") or item.get("field") or item.get("name"))
        dtype = _clean_text(item.get("value_type") or item.get("type") or item.get("data_type"))
        return f"{path} ({dtype})" if path and dtype else (path or "—")
    return _clean_text(item) or "—"


def render_sample_field_tree(sample_tree: Mapping[str, Any] | None) -> Any:
    """Hiển thị cây trường JSON mẫu (trường gốc và mảng con kiểu $.lines[*]) dưới dạng chip mono gọn."""
    if not sample_tree or not isinstance(sample_tree, Mapping):
        return html.Div(
            [
                DashIconify(icon="lucide:braces", width=15),
                html.Span("Dán JSON mẫu rồi bấm Phân tích cây trường để xem danh sách đường dẫn gốc và mảng con."),
            ],
            className="ia-empty-inline",
        )

    raw_roots = sample_tree.get("root_fields") or sample_tree.get("fields") or []
    root_fields = list(raw_roots) if isinstance(raw_roots, Sequence) and not isinstance(raw_roots, str) else []

    raw_arrays = sample_tree.get("array_targets") or sample_tree.get("arrays") or []
    array_entries: list[tuple[str, list[Any]]] = []
    if isinstance(raw_arrays, Mapping):
        for arr_path, child_list in raw_arrays.items():
            children = list(child_list) if isinstance(child_list, Sequence) and not isinstance(child_list, str) else []
            array_entries.append((str(arr_path), children))
    elif isinstance(raw_arrays, Sequence) and not isinstance(raw_arrays, str):
        for entry in raw_arrays:
            if isinstance(entry, Mapping):
                arr_path = _clean_text(entry.get("records_path") or entry.get("path") or entry.get("name"))
                raw_children = (
                    entry.get("fields")
                    or entry.get("item_fields")
                    or entry.get("child_fields")
                    or []
                )
                children = (
                    list(raw_children)
                    if isinstance(raw_children, Sequence) and not isinstance(raw_children, str)
                    else []
                )
                if arr_path:
                    array_entries.append((arr_path, children))
            elif isinstance(entry, str) and entry.strip():
                array_entries.append((entry.strip(), []))

    if not root_fields and not array_entries:
        return html.Div(
            [
                DashIconify(icon="lucide:braces", width=15),
                html.Span("Không phát hiện trường dữ liệu nào trong JSON mẫu."),
            ],
            className="ia-empty-inline",
        )

    blocks: list[Any] = []
    if root_fields:
        blocks.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("Trường gốc ($)", className="ia-rule-group-title"),
                            dmc.Badge(str(len(root_fields)), color="info", variant="light", size="xs"),
                        ],
                        className="ia-rule-group-head",
                    ),
                    html.Div(
                        [html.Span(_format_sample_field_chip(f), className="ia-chip-mono") for f in root_fields],
                        className="ia-chip-row",
                    ),
                ],
                className="ia-sample-group",
            )
        )

    if array_entries:
        arr_blocks: list[Any] = []
        for arr_path, children in array_entries:
            arr_blocks.append(
                html.Div(
                    [
                        html.Div(
                            [
                                dmc.Badge("Mảng con", color="purple", variant="light", size="xs"),
                                html.Span(arr_path, className="ia-chip-mono"),
                                dmc.Badge(f"{len(children)} trường", color="off", variant="light", size="xs"),
                            ],
                            className="ia-chip-row",
                        ),
                        html.Div(
                            [html.Span(_format_sample_field_chip(c), className="ia-chip-mono") for c in children],
                            className="ia-chip-row",
                        )
                        if children
                        else html.Div("Mảng rỗng hoặc phần tử nguyên thủy.", className="ia-empty-inline"),
                    ],
                    className="ia-sample-group",
                )
            )
        blocks.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("Mảng dòng con phát hiện", className="ia-rule-group-title"),
                            dmc.Badge(str(len(array_entries)), color="purple", variant="light", size="xs"),
                        ],
                        className="ia-rule-group-head",
                    ),
                    *arr_blocks,
                ],
                className="ia-sample-section",
            )
        )

    return html.Div(blocks, className="ia-sample-section")


# ---------------------------------------------------------------------------
# 6. cURL Snippet Generator (4 cơ chế Auth, zero secret leak)
# ---------------------------------------------------------------------------


def build_inbound_curl_snippets(
    api_detail: Mapping[str, Any] | None,
    *,
    base_url: str,
    sample_payload: Any | None = None,
) -> dict[str, str]:
    """Sinh câu lệnh cURL mẫu an toàn cho đủ 4 cơ chế xác thực (không bao giờ nhúng secret thật)."""
    detail = api_detail or {}
    clean_base = (base_url or "http://127.0.0.1:8060").strip().rstrip("/")
    code = _clean_text(detail.get("code")).upper() or "MY_INBOUND_API"
    auth_type = str(detail.get("auth_type") or "HMAC_SHA256").strip().upper()

    raw_methods = detail.get("allowed_methods") or ["POST"]
    if isinstance(raw_methods, str):
        methods = [m.strip().upper() for m in raw_methods.split(",") if m.strip()]
    else:
        methods = [str(m).strip().upper() for m in raw_methods if str(m).strip()]
    method = methods[0] if methods else "POST"

    endpoint_url = f"{clean_base}/api/v1/ingest/{code}"
    token_url = f"{clean_base}/api/v1/ingest/oauth/token"

    if sample_payload is None:
        payload_str = json.dumps({"id": "SAMPLE_001"}, ensure_ascii=False)
    elif isinstance(sample_payload, str):
        stripped = sample_payload.strip()
        payload_str = stripped if stripped else json.dumps({"id": "SAMPLE_001"}, ensure_ascii=False)
    else:
        payload_str = json.dumps(sample_payload, ensure_ascii=False, default=_json_default)
    safe_payload = payload_str.replace("'", "'\"'\"'")

    oauth_token_curl = ""
    if auth_type == "HMAC_SHA256":
        sig_hdr = _clean_text(detail.get("signature_header")) or "X-ReconHub-Signature"
        ts_hdr = _clean_text(detail.get("timestamp_header")) or "X-ReconHub-Timestamp"
        ingest_curl = (
            "# Tính HMAC_HEX = HMAC-SHA256(<YOUR_SECRET>, \"<UNIX_TIMESTAMP>.<BODY>\")\n"
            f'curl -X {method} "{endpoint_url}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "Idempotency-Key: req-001" \\\n'
            f'  -H "{ts_hdr}: <UNIX_TIMESTAMP>" \\\n'
            f'  -H "{sig_hdr}: sha256=<HMAC_HEX>" \\\n'
            f"  -d '{safe_payload}'"
        )
        combined_curl = ingest_curl
    elif auth_type == "BEARER_TOKEN":
        ingest_curl = (
            f'curl -X {method} "{endpoint_url}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "Idempotency-Key: req-001" \\\n'
            '  -H "Authorization: Bearer <YOUR_TOKEN>" \\\n'
            f"  -d '{safe_payload}'"
        )
        combined_curl = ingest_curl
    elif auth_type == "API_KEY":
        key_hdr = _clean_text(detail.get("api_key_header")) or "X-API-Key"
        ingest_curl = (
            f'curl -X {method} "{endpoint_url}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "Idempotency-Key: req-001" \\\n'
            f'  -H "{key_hdr}: <YOUR_KEY>" \\\n'
            f"  -d '{safe_payload}'"
        )
        combined_curl = ingest_curl
    elif auth_type == "OAUTH2_CLIENT_CREDENTIALS":
        client_id = _clean_text(detail.get("oauth_client_id")) or "<YOUR_CLIENT_ID>"
        scope = _clean_text(detail.get("oauth_scope"))
        form_data = f"grant_type=client_credentials&client_id={client_id}&client_secret=<YOUR_CLIENT_SECRET>"
        if scope:
            form_data += f"&scope={urllib.parse.quote_plus(scope)}"
        oauth_token_curl = (
            f'curl -X POST "{token_url}" \\\n'
            '  -H "Content-Type: application/x-www-form-urlencoded" \\\n'
            f'  -d "{form_data}"'
        )
        ingest_curl = (
            f'curl -X {method} "{endpoint_url}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "Idempotency-Key: req-001" \\\n'
            '  -H "Authorization: Bearer <ACCESS_TOKEN>" \\\n'
            f"  -d '{safe_payload}'"
        )
        combined_curl = (
            "# Bước 1: Lấy Access Token (OAuth2 Client Credentials)\n"
            f"{oauth_token_curl}\n\n"
            "# Bước 2: Gọi Inbound API với Access Token vừa nhận\n"
            f"{ingest_curl}"
        )
    else:
        ingest_curl = (
            f'curl -X {method} "{endpoint_url}" \\\n'
            '  -H "Content-Type: application/json" \\\n'
            '  -H "Idempotency-Key: req-001" \\\n'
            f"  -d '{safe_payload}'"
        )
        combined_curl = ingest_curl

    return {
        "endpoint_url": endpoint_url,
        "token_url": token_url,
        "oauth_token_curl": oauth_token_curl,
        "ingest_curl": ingest_curl,
        "combined_curl": combined_curl,
    }


# ---------------------------------------------------------------------------
# 7. Dry-Run & Live FastAPI Result Panel
# ---------------------------------------------------------------------------


def _render_live_result_card(live_result: Mapping[str, Any]) -> html.Div:
    http_status = live_result.get("http_status")
    elapsed_ms = live_result.get("elapsed_ms")
    idem_key = _clean_text(live_result.get("idempotency_key"))
    oauth_exchanged = _is_truthy(live_result.get("oauth_token_exchanged"), default=False)
    resp_body = live_result.get("response_body")
    if resp_body is None:
        resp_body = live_result.get("response")
    if resp_body is None:
        resp_body = live_result.get("body")

    meta_chips: list[Any] = [_format_http_status_badge(http_status)]
    if elapsed_ms is not None:
        meta_chips.append(html.Span(f"{elapsed_ms} ms", className="ia-chip-mono"))
    if idem_key:
        meta_chips.append(html.Span(f"Idempotency-Key: {idem_key}", className="ia-chip-mono"))
    if oauth_exchanged:
        meta_chips.append(
            dmc.Badge(
                "Đã đổi OAuth2 Token",
                color="purple",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:key-round", width=11),
            )
        )

    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            DashIconify(icon="lucide:send", width=14),
                            html.Span("Phản hồi gửi thật qua FastAPI", className="ia-rule-group-title"),
                        ],
                        className="ia-chip-row",
                    ),
                    html.Div(meta_chips, className="ia-chip-row"),
                ],
                className="ia-rule-group-head",
            ),
            html.Pre(
                _format_json_block(resp_body if resp_body is not None else dict(live_result)),
                className="ia-code-box",
            ),
        ],
        className="ia-live-card",
    )


def render_dry_run_result_panel(
    result: Mapping[str, Any] | None,
    *,
    live_result: Mapping[str, Any] | None = None,
) -> Any:
    """Dựng bảng kết quả Chạy thử Dry-Run (200/422, dự báo DML từng bảng) và kết quả Gửi thật FastAPI."""
    if not result and not live_result:
        return html.Div(
            [
                DashIconify(icon="lucide:flask-conical", width=16),
                html.Span("Chọn API, nhập payload JSON mẫu và bấm Chạy thử Dry-Run để xem kết quả kiểm tra."),
            ],
            className="ia-empty-inline",
        )

    sections: list[Any] = []

    if result:
        is_valid = _is_truthy(result.get("valid"), default=False)
        val_errs_top = list(result.get("validation_errors") or [])
        tot_conflicts = _safe_int(result.get("total_would_conflict"), 0)
        if is_valid:
            outcome_badge = dmc.Badge(
                "200 Hợp lệ",
                color="ok",
                variant="light",
                size="sm",
                leftSection=DashIconify(icon="lucide:check-circle-2", width=13),
                className="ia-status-badge",
            )
        elif not val_errs_top and tot_conflicts > 0:
            outcome_badge = dmc.Badge(
                f"409 Xung đột ({tot_conflicts})",
                color="warn",
                variant="light",
                size="sm",
                leftSection=DashIconify(icon="lucide:shield-alert", width=13),
                className="ia-status-badge",
            )
        else:
            outcome_badge = dmc.Badge(
                "422 Lỗi dữ liệu",
                color="crit",
                variant="light",
                size="sm",
                leftSection=DashIconify(icon="lucide:alert-octagon", width=13),
                className="ia-status-badge",
            )

        sections.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("Kết quả mô phỏng Dry-Run", className="ia-rule-group-title"),
                            outcome_badge,
                        ],
                        className="ia-rule-group-head",
                    ),
                    _render_kpi_strip(
                        [
                            ("Tổng nhận", _safe_int(result.get("total_received")), "info"),
                            ("Sẽ thêm", _safe_int(result.get("total_would_insert")), "ok"),
                            ("Sẽ cập nhật", _safe_int(result.get("total_would_update")), "info"),
                            ("Sẽ xóa", _safe_int(result.get("total_would_delete")), "warn"),
                            ("Bỏ qua cũ", _safe_int(result.get("total_would_skip_stale")), "off"),
                        ]
                    ),
                ],
                className="ia-log-section",
            )
        )

        val_errors = result.get("validation_errors")
        if isinstance(val_errors, Sequence) and val_errors:
            sections.append(
                html.Div(
                    [
                        html.Div(
                            [
                                html.Span("Chi tiết lỗi kiểm tra dữ liệu", className="ia-rule-group-title"),
                                dmc.Badge(f"{len(val_errors)} lỗi", color="crit", variant="light", size="xs"),
                            ],
                            className="ia-rule-group-head",
                        ),
                        _render_validation_error_rows(val_errors),
                    ],
                    className="ia-log-section",
                )
            )

        raw_targets = result.get("targets")
        target_previews = (
            [t for t in raw_targets if isinstance(t, Mapping)] if isinstance(raw_targets, Sequence) else []
        )
        if target_previews:
            t_cards: list[Any] = []
            for tp in sorted(target_previews, key=lambda x: _safe_int(x.get("step_order"), 0)):
                step_order = _safe_int(tp.get("step_order"), 1)
                table_name = _clean_text(tp.get("table_name")) or "RECON_DS"
                target_name = _clean_text(tp.get("target_name")) or table_name
                w_act = str(tp.get("write_action") or "UPSERT").strip().upper()
                w_lbl = WRITE_ACTION_LABELS.get(w_act, w_act)
                w_tone = _WRITE_ACTION_TONES.get(w_act, "info")

                raw_samples = tp.get("sample_rows")
                sample_rows = list(raw_samples) if isinstance(raw_samples, Sequence) else []
                preview_rows = sample_rows[:3]
                sample_caption = (
                    f"Hiển thị {len(preview_rows)} / {len(sample_rows)} dòng mẫu"
                    if sample_rows
                    else "Không có dòng dữ liệu nào cho bảng đích này."
                )

                t_cards.append(
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Div(
                                        [
                                            html.Span(f"Bước {step_order}", className="ia-wf-step-num"),
                                            html.Span(target_name, className="ia-target-title"),
                                            html.Span(table_name, className="ia-chip-mono"),
                                        ],
                                        className="ia-chip-row",
                                    ),
                                    dmc.Badge(w_lbl, color=w_tone, variant="light", size="xs"),
                                ],
                                className="ia-target-card-head",
                            ),
                            _render_kpi_strip(
                                [
                                    ("Nhận", _safe_int(tp.get("rows_received")), "info"),
                                    ("Thêm", _safe_int(tp.get("would_insert")), "ok"),
                                    ("Cập nhật", _safe_int(tp.get("would_update")), "info"),
                                    ("Xóa", _safe_int(tp.get("would_delete")), "warn"),
                                    ("Bỏ qua cũ", _safe_int(tp.get("would_skip_stale")), "off"),
                                ]
                            ),
                            html.Div(sample_caption, className="ia-rule-card-meta"),
                            html.Pre(
                                _format_json_block(preview_rows, empty_text="[]"),
                                className="ia-code-box",
                            )
                            if preview_rows
                            else None,
                        ],
                        className="ia-target-card",
                    )
                )

            sections.append(
                html.Div(
                    [
                        html.Div(
                            [
                                html.Span("Dự báo DML theo bảng đích Cha–Con", className="ia-rule-group-title"),
                                dmc.Badge(f"{len(t_cards)} bảng", color="info", variant="light", size="xs"),
                            ],
                            className="ia-rule-group-head",
                        ),
                        html.Div(t_cards, className="ia-target-list"),
                    ],
                    className="ia-log-section",
                )
            )

    if live_result:
        sections.append(_render_live_result_card(live_result))

    return html.Div(sections, className="ia-dry-run-wrap")


# ---------------------------------------------------------------------------
# 8. Log Detail Panel (Tab 3)
# ---------------------------------------------------------------------------


def render_log_detail_panel(log_detail: Mapping[str, Any] | None) -> Any:
    """Dựng bảng chi tiết bản ghi Nhật ký & Hàng đợi cho Tab 3."""
    if not log_detail:
        return html.Div(
            [
                DashIconify(icon="lucide:file-search", width=18),
                html.Span("Chọn một dòng nhật ký bên trái để xem chi tiết payload, header và lỗi xử lý."),
            ],
            className="ia-wf-empty",
        )

    log_id = log_detail.get("id")
    api_code = _clean_text(log_detail.get("api_code"))
    http_method = _clean_text(log_detail.get("http_method") or "POST").upper()
    exec_mode = _clean_text(log_detail.get("execution_mode") or "SYNC").upper()
    status = _clean_text(log_detail.get("status") or "ACCEPTED").upper()
    http_status = log_detail.get("http_status")
    idem_key = _clean_text(log_detail.get("idempotency_key")) or "—"
    received_vn = format_vn_datetime(log_detail.get("received_at"))
    processed_vn = format_vn_datetime(log_detail.get("processed_at"))
    retry_count = _safe_int(log_detail.get("retry_count"), 0)
    duration_ms = log_detail.get("duration_ms")
    payload_bytes = log_detail.get("payload_bytes")

    error_code = _clean_text(log_detail.get("error_code"))
    error_message = _clean_text(log_detail.get("error_message"))
    val_errors = log_detail.get("validation_errors")
    headers_redacted = log_detail.get("request_headers")
    if headers_redacted is None:
        headers_redacted = log_detail.get("headers_redacted")
    if headers_redacted is None:
        headers_redacted = log_detail.get("headers")

    payload_preview = log_detail.get("payload_preview")
    if payload_preview is None:
        payload_preview = log_detail.get("payload_text")
    if payload_preview is None:
        payload_preview = log_detail.get("payload")
    payload_truncated = _is_truthy(
        log_detail.get("payload_truncated")
        if log_detail.get("payload_truncated") is not None
        else log_detail.get("truncated"),
        default=False,
    )

    response_body = log_detail.get("response_body")
    if response_body is None:
        response_body = log_detail.get("response")

    sections: list[Any] = [
        html.Div(
            [
                html.Div(
                    [
                        html.Span(f"#{log_id}" if log_id is not None else "Nhật ký", className="ia-chip-mono"),
                        html.Span(api_code, className="ia-chip-mono") if api_code else None,
                        dmc.Badge(http_method, color="info", variant="light", size="xs", className="ia-mono"),
                        inbound_status_badge(exec_mode),
                        inbound_status_badge(status),
                        _format_http_status_badge(http_status),
                    ],
                    className="ia-chip-row",
                ),
            ],
            className="ia-rule-group-head",
        ),
        html.Div(
            [
                html.Div(
                    [
                        html.Span("Khóa chống trùng", className="ia-meta-label"),
                        html.Span(idem_key, className="ia-chip-mono"),
                    ],
                    className="ia-log-meta-item",
                ),
                html.Div(
                    [
                        html.Span("Thời điểm nhận", className="ia-meta-label"),
                        html.Span(received_vn, className="ia-mono"),
                    ],
                    className="ia-log-meta-item",
                ),
                html.Div(
                    [
                        html.Span("Thời điểm xử lý", className="ia-meta-label"),
                        html.Span(processed_vn, className="ia-mono"),
                    ],
                    className="ia-log-meta-item",
                ),
                html.Div(
                    [
                        html.Span("Số lần thử lại", className="ia-meta-label"),
                        html.Span(str(retry_count), className="ia-mono"),
                    ],
                    className="ia-log-meta-item",
                ),
                html.Div(
                    [
                        html.Span("Thời lượng / Dung lượng", className="ia-meta-label"),
                        html.Span(
                            f"{duration_ms if duration_ms is not None else '—'} ms · "
                            f"{payload_bytes if payload_bytes is not None else '—'} B",
                            className="ia-mono",
                        ),
                    ],
                    className="ia-log-meta-item",
                ),
            ],
            className="ia-log-meta-grid",
        ),
        _render_kpi_strip(
            [
                ("Nhận", _safe_int(log_detail.get("rows_received")), "info"),
                ("Thêm", _safe_int(log_detail.get("rows_inserted")), "ok"),
                ("Cập nhật", _safe_int(log_detail.get("rows_updated")), "info"),
                ("Xóa", _safe_int(log_detail.get("rows_deleted")), "warn"),
                ("Bỏ qua cũ", _safe_int(log_detail.get("rows_skipped_stale")), "off"),
            ]
        ),
    ]

    if error_code or error_message:
        sections.append(
            html.Div(
                [
                    html.Div(
                        [
                            dmc.Badge(
                                error_code or "ERROR",
                                color="crit",
                                variant="light",
                                size="xs",
                                className="ia-mono",
                            ),
                            html.Span(error_message or "Đã xảy ra lỗi khi xử lý bản ghi.", className="ia-error-msg"),
                        ],
                        className="ia-error-row",
                    )
                ],
                className="ia-log-section",
            )
        )

    if isinstance(val_errors, Sequence) and val_errors:
        sections.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("Lỗi kiểm tra Payload", className="ia-rule-group-title"),
                            dmc.Badge(f"{len(val_errors)} lỗi", color="warn", variant="light", size="xs"),
                        ],
                        className="ia-rule-group-head",
                    ),
                    _render_validation_error_rows(val_errors),
                ],
                className="ia-log-section",
            )
        )

    sections.append(
        html.Div(
            [
                html.Div(
                    html.Span("Header yêu cầu (đã che bí mật)", className="ia-rule-group-title"),
                    className="ia-rule-group-head",
                ),
                html.Pre(
                    _format_json_block(headers_redacted, empty_text="{}"),
                    className="ia-code-box",
                ),
            ],
            className="ia-log-section",
        )
    )

    payload_header_items: list[Any] = [html.Span("Payload gửi vào", className="ia-rule-group-title")]
    if payload_truncated:
        payload_header_items.append(
            dmc.Badge(
                "Đã rút gọn hiển thị",
                color="warn",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:scissors", width=11),
            )
        )

    sections.append(
        html.Div(
            [
                html.Div(payload_header_items, className="ia-rule-group-head"),
                html.Div(
                    "Payload vượt kích thước xem nhanh nên đã được rút gọn khi hiển thị trên giao diện.",
                    className="ia-rule-card-meta",
                )
                if payload_truncated
                else None,
                html.Pre(
                    _format_json_block(payload_preview, empty_text="Không có nội dung payload."),
                    className="ia-code-box",
                ),
            ],
            className="ia-log-section",
        )
    )

    sections.append(
        html.Div(
            [
                html.Div(
                    html.Span("Phản hồi trả về", className="ia-rule-group-title"),
                    className="ia-rule-group-head",
                ),
                html.Pre(
                    _format_json_block(response_body, empty_text="{}"),
                    className="ia-code-box",
                ),
            ],
            className="ia-log-section",
        )
    )

    return html.Div(sections, className="ia-log-detail-wrap")


# ---------------------------------------------------------------------------
# 10. Tóm tắt gọn cho Sub-tab hợp nhất "Mapping & Validate" (Task 1017)
# ---------------------------------------------------------------------------


def _count_validation_rules(rules: Mapping[str, Any] | None) -> tuple[int, int, int, int, int]:
    r = rules if isinstance(rules, Mapping) else {}
    n_fields = len(list(r.get("fields") or []))
    n_cond = len(list(r.get("conditional") or []))
    n_cross = len(list(r.get("cross_field") or []))
    n_ref = len(list(r.get("referential") or []))
    return n_fields + n_cond + n_cross + n_ref, n_fields, n_cond, n_cross, n_ref


def render_mapping_validate_summary(
    rules: Mapping[str, Any] | None,
    targets: Sequence[Mapping[str, Any]] | None,
    post_action: Mapping[str, Any] | None = None,
    *,
    dataset_map: Mapping[Any, Mapping[str, Any]] | None = None,
    disabled: bool = False,
) -> html.Div:
    """Hiển thị tóm tắt sơ đồ Master–Detail, số cột ánh xạ/tổng cột DB, Hook và số luật Validate."""
    tot_rules, n_fields, n_cond, n_cross, n_ref = _count_validation_rules(rules)
    t_list = sorted(
        [t for t in (targets or []) if isinstance(t, Mapping)],
        key=lambda x: _safe_int(x.get("step_order"), 1),
    )
    pa: Mapping[str, Any] = post_action if isinstance(post_action, Mapping) else {}
    raw_th = pa.get("target_hooks")
    target_hooks: Mapping[str, Any] = raw_th if isinstance(raw_th, Mapping) else {}
    pre_hook = _clean_text(pa.get("pre_write_hook_code"))

    total_mapped_cols = 0
    total_db_cols = 0
    flow_nodes: list[Any] = []
    ds_lookup: Mapping[Any, Mapping[str, Any]] = dataset_map or {}

    for idx, tgt in enumerate(t_list):
        step_order = _safe_int(tgt.get("step_order"), idx + 1)
        t_name = _clean_text(tgt.get("target_name") or f"Target {step_order}")
        ds_id = tgt.get("target_dataset_id")
        ds_info: Mapping[str, Any] = (
            ds_lookup.get(ds_id) or ds_lookup.get(str(ds_id)) or {}
            if isinstance(ds_id, (int, str))
            else {}
        )
        ds_code = _clean_text(ds_info.get("code") or tgt.get("dataset_code") or "")
        ds_cols = list(ds_info.get("columns") or [])
        raw_fm = tgt.get("field_mapping")
        fm: Mapping[str, Any] = raw_fm if isinstance(raw_fm, Mapping) else {}
        mapped_cnt = len(fm)
        db_cnt = len(ds_cols)
        total_mapped_cols += mapped_cnt
        total_db_cols += db_cnt

        wa = str(tgt.get("write_action_default") or "UPSERT").upper()
        wa_tone = _WRITE_ACTION_TONES.get(wa, "info")
        role_lbl = "Master" if idx == 0 else "Detail"
        rpath = _clean_text(tgt.get("records_path") or "$")
        step_hook = _clean_text(target_hooks.get(str(step_order)))

        src_tags: set[str] = set()
        for raw_sp in fm.values():
            if isinstance(raw_sp, Mapping) and raw_sp.get("source"):
                src_tags.add(str(raw_sp["source"]).upper())
            elif isinstance(raw_sp, str) and raw_sp.strip().startswith("$parent."):
                src_tags.add("PARENT_REF")
            else:
                src_tags.add("PAYLOAD")

        chips: list[Any] = [
            dmc.Badge(role_lbl, color="primary" if idx == 0 else "purple", variant="light", size="xs"),
            dmc.Badge(wa, color=wa_tone, variant="outline", size="xs", className="ia-mono"),
            dmc.Badge(
                f"{mapped_cnt}/{db_cnt} cột" if db_cnt > 0 else f"{mapped_cnt} cột",
                color="ok" if mapped_cnt > 0 else "off",
                variant="light",
                size="xs",
            ),
        ]
        if "PARENT_REF" in src_tags:
            chips.append(dmc.Badge("$parent", color="purple", variant="light", size="xs", className="ia-mono"))
        if "AUTO_KEY" in src_tags:
            chips.append(dmc.Badge("AUTO_KEY", color="info", variant="light", size="xs", className="ia-mono"))
        if "EXPR" in src_tags:
            chips.append(dmc.Badge("EXPR", color="warn", variant="light", size="xs", className="ia-mono"))
        if step_hook:
            chips.append(dmc.Badge(f"Hook: {step_hook}", color="info", variant="outline", size="xs", className="ia-mono"))

        if idx > 0:
            flow_nodes.append(DashIconify(icon="lucide:arrow-right", width=16))

        flow_nodes.append(
            html.Div(
                className="ia-mv-target-box",
                children=[
                    dmc.Group(
                        [
                            dmc.Text(f"Bước {step_order}: {t_name}", size="xs", fw=600),
                            dmc.Button(
                                "Xem" if disabled else "Thiết kế",
                                id={"type": "ia-mv-open-target-btn", "idx": idx},
                                size="compact-xs",
                                variant="subtle",
                                color="primary",
                                leftSection=DashIconify(
                                    icon="lucide:eye" if disabled else "lucide:sliders-horizontal",
                                    width=12,
                                ),
                            ),
                        ],
                        justify="space-between",
                        gap="xs",
                    ),
                    dmc.Text(
                        f"{ds_code or 'Chưa chọn Dataset'} · {rpath}",
                        size="xs",
                        c="dimmed",
                        className="ia-mono",
                    ),
                    dmc.Group(chips, gap="xs", wrap="wrap"),
                ],
            )
        )

    raw_rt = pa.get("response_templates")
    n_resp_tpls = len(raw_rt) if isinstance(raw_rt, Mapping) else 0

    kpi_strip = _render_kpi_strip(
        [
            ("Bảng đích", len(t_list), "primary"),
            ("Cột ánh xạ", total_mapped_cols, "ok" if total_mapped_cols > 0 else "off"),
            ("Tổng cột DB", total_db_cols, "info"),
            ("Luật trường", n_fields, "info"),
            ("When/Then", n_cond, "purple"),
            ("Chéo / Tổng", n_cross, "warn"),
            ("Khóa cha", n_ref, "ok"),
            ("Mẫu Response", n_resp_tpls, "primary" if n_resp_tpls > 0 else "off"),
        ]
    )

    body_children: list[Any] = [kpi_strip]
    if pre_hook:
        body_children.append(
            dmc.Group(
                [
                    dmc.Text("Hook tiền xử lý cấp API:", size="xs", c="dimmed"),
                    dmc.Badge(pre_hook, color="info", variant="light", size="xs", className="ia-mono"),
                ],
                gap="xs",
            )
        )

    if flow_nodes:
        body_children.append(
            html.Div(
                [
                    dmc.Text("Sơ đồ ghi Cha–Con nguyên tử", size="xs", fw=600, mb="xs"),
                    html.Div(flow_nodes, className="ia-mv-flow-strip"),
                ]
            )
        )
    else:
        body_children.append(
            dmc.Text(
                "Chưa cấu hình bảng đích Dataset. Nhấn Mở Trình thiết kế Mapping & Validate để kéo-thả ánh xạ và khai báo luật kiểm tra.",
                size="xs",
                c="dimmed",
            )
        )

    if tot_rules > 0:
        body_children.append(
            dmc.Text(
                f"Đang áp dụng {tot_rules} luật Validate ({n_fields} luật trường, {n_cond} điều kiện, {n_cross} chéo/tổng, {n_ref} khóa cha). "
                + ("Mở Trình thiết kế để xem ở chế độ chỉ đọc." if disabled else "Mở Trình thiết kế để thêm/sửa nhiều luật trên từng trường JSON."),
                size="xs",
                c="dimmed",
            )
        )

    return html.Div(className="ia-mv-summary-card", children=body_children)
