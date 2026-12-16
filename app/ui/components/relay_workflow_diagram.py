"""Component Sơ đồ luồng Workflow 4 chặng Trung chuyển API (Task 1014 — Bước 4A).

Kiến trúc Structured HTML Cards + CSS Design Tokens (`.mr-wf-*`) + Lucide Icons:
- Không phụ thuộc thư viện JS ngoài, render nhanh (< 5 ms), tương thích Sáng / Tối qua ``tokens.css``.
- Không bọc ``dcc.Loading`` quanh sơ đồ; mỗi thẻ chặng có pattern-matching ID để bấm chọn chặng
  và ngắn mạch ``no_update`` ở callback trang ``/message-relay`` (``UI-015``).

API công khai:
1. ``RELAY_STATUS_META`` — Bản đồ trạng thái -> ``(label_vi, tone, lucide_icon)``.
2. ``status_badge(status)`` — Badge DMC luôn kèm icon + chữ tiếng Việt + màu theo token.
3. ``render_relay_workflow_diagram(...)`` — Sơ đồ 4 chặng + nhánh song song 4a (Push) / 4b (Pull).
4. ``render_static_route_flow(route_detail)`` — Sơ đồ cấu hình tĩnh chỉ đọc cho Tab 2 Tuyến.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from app.ui.components.approval_flow_diagram import format_vn_datetime

# ---------------------------------------------------------------------------
# Bản đồ trạng thái chuẩn: status -> (label_vi, tone, lucide_icon)
# tone thuộc tập token DMC trong app/ui/theme.py: ok | info | warn | crit | off | purple
# ---------------------------------------------------------------------------

RELAY_STATUS_META: dict[str, tuple[str, str, str]] = {
    # Trạng thái từng chặng Workflow
    "DONE": ("Hoàn tất", "ok", "lucide:check-circle-2"),
    "ACTIVE": ("Đang xử lý", "info", "lucide:loader"),
    "PENDING": ("Chờ xử lý", "off", "lucide:clock"),
    "ERROR": ("Lỗi", "crit", "lucide:x-circle"),
    "TIMEOUT": ("Quá hạn chờ B", "warn", "lucide:timer-off"),
    "SKIPPED": ("Bỏ qua", "off", "lucide:fast-forward"),
    "LATE": ("Callback trễ", "purple", "lucide:history"),
    # Trạng thái tổng thể của thông điệp trung chuyển
    "ACCEPTED": ("Đã tiếp nhận", "info", "lucide:inbox"),
    "SENDING_TO_B": ("Đang gửi sang B", "info", "lucide:send"),
    "WAITING_B_RESULT": ("Chờ kết quả từ B", "purple", "lucide:hourglass"),
    "B_COMPLETED": ("B đã trả kết quả", "ok", "lucide:check-circle"),
    "DELIVERING_TO_A": ("Đang đẩy về A", "info", "lucide:arrow-up-right"),
    "COMPLETED": ("Hoàn tất", "ok", "lucide:check-circle-2"),
    "SEND_B_FAILED": ("Gửi B thất bại", "crit", "lucide:alert-octagon"),
    "TIMEOUT_WAITING_B": ("Quá hạn chờ B", "warn", "lucide:timer-off"),
    "B_ERROR": ("B báo lỗi nghiệp vụ", "crit", "lucide:x-circle"),
    "PUSH_A_FAILED": ("Đẩy về A thất bại", "warn", "lucide:alert-triangle"),
    "DLQ": ("Hàng đợi lỗi (DLQ)", "crit", "lucide:archive-x"),
    # Trạng thái Heartbeat & Circuit Breaker
    "UP": ("Hoạt động", "ok", "lucide:check-circle-2"),
    "DEGRADED": ("Chậm / Giảm hiệu năng", "warn", "lucide:alert-triangle"),
    "DOWN": ("Mất kết nối", "crit", "lucide:wifi-off"),
    "CLOSED": ("Mạch đóng (Bình thường)", "ok", "lucide:shield-check"),
    "OPEN": ("Mạch ngắt (OPEN)", "crit", "lucide:shield-alert"),
    "HALF_OPEN": ("Thăm dò lại (HALF_OPEN)", "warn", "lucide:shield-question"),
}

_CANONICAL_STEPS: tuple[tuple[str, str, str], ...] = (
    ("A_IN", "1", "A gửi vào Hub"),
    ("B_ACK", "2", "Gửi B & nhận ACK"),
    ("B_CALLBACK", "3", "B xử lý & Callback"),
    ("PUSH_A", "4a", "Đẩy kết quả về A (Push)"),
    ("PULL_A", "4b", "A chủ động tra cứu (Pull)"),
)

_A_AUTH_MODE_LABELS: dict[str, str] = {
    "HMAC_SHA256": "HMAC-SHA256",
    "BEARER_TOKEN": "Bearer Token",
}

_B_AUTH_TYPE_LABELS: dict[str, str] = {
    "NONE": "Không xác thực",
    "API_KEY": "API Key",
    "BEARER": "Bearer Token",
    "BASIC": "Basic Auth",
    "CONNECTOR": "REST API Connector",
}


def _clean_text(value: Any) -> str:
    """Chuẩn hóa chuỗi hiển thị gọn 1 dòng, loại bỏ dấu chấm than theo chuẩn UI."""
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("!", ".").strip()


def _resolve_status_meta(status: str | None) -> tuple[str, str, str]:
    raw = str(status or "").strip().upper()
    if not raw:
        return ("Không rõ", "off", "lucide:circle-dashed")
    return RELAY_STATUS_META.get(raw, (raw, "off", "lucide:circle"))


def _get_field(data: Mapping[str, Any], snake_key: str, default: Any = None) -> Any:
    """Đọc khóa snake_case (DTO) hoặc UPPER_CASE (DB row) một cách an toàn."""
    if snake_key in data and data[snake_key] is not None:
        return data[snake_key]
    upper_key = snake_key.upper()
    if upper_key in data and data[upper_key] is not None:
        return data[upper_key]
    return default


def _is_truthy(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    return str(value).strip().upper() in {"Y", "TRUE", "1", "YES"}


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def status_badge(status: str | None) -> dmc.Badge:
    """Dựng Badge trạng thái chuẩn luôn có icon Lucide + nhãn tiếng Việt + màu theo token."""
    label, tone, icon = _resolve_status_meta(status)
    return dmc.Badge(
        label,
        color=tone,
        variant="light",
        size="xs",
        leftSection=DashIconify(icon=icon, width=12),
        className="mr-status-badge",
    )


def _render_vertical_connector(tone: str = "off") -> html.Div:
    return html.Div(
        [
            html.Div(className="mr-wf-conn-stem"),
            html.Span(
                DashIconify(icon="lucide:chevron-down", width=13),
                className="mr-wf-conn-arrow",
            ),
        ],
        className=f"mr-wf-conn tone-{tone}",
        **{"aria-hidden": "true"},  # type: ignore[arg-type]
    )


def _render_fork_connector() -> html.Div:
    return html.Div(
        [
            html.Div(className="mr-wf-fork-stem"),
            html.Div(className="mr-wf-fork-bar"),
            html.Div(
                [
                    html.Div(
                        [
                            html.Div(className="mr-wf-fork-branch-stem"),
                            html.Span(
                                DashIconify(icon="lucide:chevron-down", width=13),
                                className="mr-wf-conn-arrow",
                            ),
                        ],
                        className="mr-wf-fork-branch",
                    ),
                    html.Div(
                        [
                            html.Div(className="mr-wf-fork-branch-stem"),
                            html.Span(
                                DashIconify(icon="lucide:chevron-down", width=13),
                                className="mr-wf-conn-arrow",
                            ),
                        ],
                        className="mr-wf-fork-branch",
                    ),
                ],
                className="mr-wf-fork-legs",
            ),
        ],
        className="mr-wf-fork-conn",
        **{"aria-hidden": "true"},  # type: ignore[arg-type]
    )


def _render_workflow_step_card(
    step_key: str,
    step_num: str,
    default_label: str,
    step_data: Mapping[str, Any] | None,
    *,
    selected_step_key: str | None,
    clickable: bool,
    id_prefix: str,
) -> html.Button | html.Div:
    data = step_data or {}
    label = _clean_text(data.get("label")) or default_label
    step_status = str(data.get("status") or "PENDING").strip().upper() or "PENDING"
    _, tone, _ = _resolve_status_meta(step_status)

    http_status = _safe_int(data.get("http_status"))
    latency_ms = _safe_int(data.get("latency_ms"))
    raw_ts = data.get("timestamp")
    ts_text = format_vn_datetime(raw_ts) if raw_ts else ""
    if ts_text == "—":
        ts_text = ""

    summary_text = _clean_text(data.get("summary"))
    error_text = _clean_text(data.get("error_message"))

    head_row = html.Div(
        [
            html.Div(
                [
                    html.Span(step_num, className="mr-wf-step-num"),
                    html.Span(label, className="mr-wf-step-label"),
                ],
                className="mr-wf-node-title",
            ),
            status_badge(step_status),
        ],
        className="mr-wf-node-head",
    )

    meta_chips: list[Any] = []
    if http_status is not None:
        meta_chips.append(
            html.Span(
                f"HTTP {http_status}",
                className="mr-wf-meta-chip mr-mono",
            )
        )
    if latency_ms is not None:
        meta_chips.append(
            html.Span(
                f"{latency_ms} ms",
                className="mr-wf-meta-chip mr-mono",
            )
        )
    if ts_text:
        meta_chips.append(
            html.Span(
                [
                    DashIconify(icon="lucide:clock", width=11),
                    html.Span(ts_text, className="mr-mono"),
                ],
                className="mr-wf-meta-time",
            )
        )

    card_children: list[Any] = [head_row]
    if meta_chips:
        card_children.append(html.Div(meta_chips, className="mr-wf-meta"))

    if error_text:
        card_children.append(
            html.Div(
                [
                    DashIconify(icon="lucide:alert-circle", width=12),
                    html.Span(error_text, className="mr-wf-line-text"),
                ],
                className="mr-wf-error",
                title=error_text,
            )
        )
    elif summary_text:
        card_children.append(
            html.Div(
                summary_text,
                className="mr-wf-summary",
                title=summary_text,
            )
        )

    is_selected = bool(
        selected_step_key is not None and str(selected_step_key).strip().upper() == step_key
    )

    if clickable:
        cls = f"mr-wf-node tone-{tone}{' is-selected' if is_selected else ''}"
        return html.Button(
            card_children,
            id={"type": f"{id_prefix}-btn", "step_key": step_key},
            n_clicks=0,
            type="button",
            className=cls,
            **{  # type: ignore[arg-type]
                "data-step-key": step_key,
                "aria-pressed": "true" if is_selected else "false",
            },
        )

    return html.Div(
        card_children,
        className=f"mr-wf-node is-static tone-{tone}",
        **{"data-step-key": step_key},  # type: ignore[arg-type]
    )


def render_relay_workflow_diagram(
    steps: Sequence[Mapping[str, Any]],
    *,
    selected_step_key: str | None = None,
    clickable: bool = True,
    id_prefix: str = "mr-wf-step",
) -> html.Div:
    """Dựng sơ đồ Workflow 4 chặng với nhánh song song 4a (Push) và 4b (Pull)."""
    by_key: dict[str, Mapping[str, Any]] = {}
    for item in steps or ():
        key = str(item.get("step_key") or "").strip().upper()
        if key:
            by_key[key] = item

    def _card(idx: int) -> html.Button | html.Div:
        s_key, s_num, s_label = _CANONICAL_STEPS[idx]
        return _render_workflow_step_card(
            s_key,
            s_num,
            s_label,
            by_key.get(s_key),
            selected_step_key=selected_step_key,
            clickable=clickable,
            id_prefix=id_prefix,
        )

    def _conn_tone(step_key: str) -> str:
        st = str((by_key.get(step_key) or {}).get("status") or "PENDING").strip().upper()
        _, tone, _ = _resolve_status_meta(st)
        return tone

    return html.Div(
        [
            _card(0),
            _render_vertical_connector(_conn_tone("A_IN")),
            _card(1),
            _render_vertical_connector(_conn_tone("B_ACK")),
            _card(2),
            _render_fork_connector(),
            html.Div(
                [_card(3), _card(4)],
                className="mr-wf-fork",
            ),
        ],
        className="mr-wf-canvas",
    )


def render_static_route_flow(route_detail: Mapping[str, Any] | None) -> html.Div:
    """Dựng sơ đồ luồng cấu hình tĩnh chỉ đọc cho Tab 2 Tuyến (TC-UI-07)."""
    if not route_detail:
        return html.Div(
            [
                DashIconify(icon="lucide:git-branch", width=18),
                html.Span("Chọn một tuyến trung chuyển để xem sơ đồ luồng cấu hình."),
            ],
            className="mr-wf-empty",
        )

    code = _clean_text(_get_field(route_detail, "code", "<route_code>")) or "<route_code>"
    is_active = _is_truthy(_get_field(route_detail, "is_active"), default=False)
    a_auth_raw = str(_get_field(route_detail, "a_auth_mode", "HMAC_SHA256")).strip().upper()
    a_auth_label = _A_AUTH_MODE_LABELS.get(a_auth_raw, a_auth_raw)

    b_method = str(_get_field(route_detail, "b_http_method", "POST")).strip().upper() or "POST"
    b_target_url = _clean_text(_get_field(route_detail, "b_target_url", "")) or "Chưa cấu hình URL đích B"
    b_auth_raw = str(_get_field(route_detail, "b_auth_type", "NONE")).strip().upper()
    b_auth_label = _B_AUTH_TYPE_LABELS.get(b_auth_raw, b_auth_raw)
    embed_raw = str(_get_field(route_detail, "b_callback_embed_mode", "JSON_BODY")).strip().upper()
    embed_label = "HTTP Header" if embed_raw == "HEADER" else "JSON Body"
    wait_timeout = _safe_int(_get_field(route_detail, "b_wait_timeout_sec", 300))
    wait_timeout_val = wait_timeout if wait_timeout is not None else 300

    a_push_enabled = _is_truthy(_get_field(route_detail, "a_push_enabled"), default=True)
    a_callback_url = _clean_text(_get_field(route_detail, "a_callback_url", ""))
    max_retries = _safe_int(_get_field(route_detail, "max_retries", 5))
    max_retries_val = max_retries if max_retries is not None else 5

    route_state_badge = dmc.Badge(
        "Đang bật" if is_active else "Đang tắt",
        color="ok" if is_active else "off",
        variant="light",
        size="xs",
        leftSection=DashIconify(
            icon="lucide:check-circle-2" if is_active else "lucide:pause-circle",
            width=12,
        ),
        className="mr-status-badge",
    )

    node_1 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("1", className="mr-wf-step-num"),
                            html.Span("Hệ thống A", className="mr-wf-step-label"),
                        ],
                        className="mr-wf-node-title",
                    ),
                    route_state_badge,
                ],
                className="mr-wf-node-head",
            ),
            html.Div(
                [
                    html.Span(f"Xác thực: {a_auth_label}", className="mr-wf-meta-chip"),
                    html.Span(
                        f"POST /api/v1/relay/{code}",
                        className="mr-wf-meta-chip mr-mono",
                        title=f"POST /api/v1/relay/{code}",
                    ),
                ],
                className="mr-wf-meta",
            ),
        ],
        className=f"mr-wf-node is-static tone-{'info' if is_active else 'off'}",
    )

    node_2 = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("2", className="mr-wf-step-num"),
                            html.Span("Gửi Hệ thống B", className="mr-wf-step-label"),
                        ],
                        className="mr-wf-node-title",
                    ),
                    dmc.Badge(
                        f"Nhúng {embed_label}",
                        color="purple",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:webhook", width=12),
                        className="mr-status-badge",
                    ),
                ],
                className="mr-wf-node-head",
            ),
            html.Div(
                f"{b_method} {b_target_url}",
                className="mr-wf-url mr-mono",
                title=f"{b_method} {b_target_url}",
            ),
            html.Div(
                [
                    html.Span(f"Xác thực B: {b_auth_label}", className="mr-wf-meta-chip"),
                    html.Span(f"Nhúng callback: {embed_label}", className="mr-wf-meta-chip"),
                    html.Span(
                        f"Timeout chờ B: {wait_timeout_val}s",
                        className="mr-wf-meta-chip mr-mono",
                    ),
                ],
                className="mr-wf-meta",
            ),
        ],
        className="mr-wf-node is-static tone-purple",
    )

    push_url_display = (
        a_callback_url
        if a_callback_url
        else ("Dùng reply_to_url theo thông điệp" if a_push_enabled else "Không đẩy chủ động (chỉ dùng Pull)")
    )
    node_3a = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("3a", className="mr-wf-step-num"),
                            html.Span("Push về A", className="mr-wf-step-label"),
                        ],
                        className="mr-wf-node-title",
                    ),
                    dmc.Badge(
                        "Đang bật" if a_push_enabled else "Đang tắt",
                        color="ok" if a_push_enabled else "off",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(
                            icon="lucide:send" if a_push_enabled else "lucide:fast-forward",
                            width=12,
                        ),
                        className="mr-status-badge",
                    ),
                ],
                className="mr-wf-node-head",
            ),
            html.Div(
                push_url_display,
                className="mr-wf-url mr-mono" if a_callback_url else "mr-wf-summary",
                title=push_url_display,
            ),
            html.Div(
                [
                    html.Span(
                        f"Thử lại tối đa: {max_retries_val} lần",
                        className="mr-wf-meta-chip mr-mono",
                    ),
                ],
                className="mr-wf-meta",
            ),
        ],
        className=f"mr-wf-node is-static tone-{'ok' if a_push_enabled else 'off'}",
    )

    pull_endpoint = "GET /api/v1/relay/messages/{correlation_id}"
    node_3b = html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("3b", className="mr-wf-step-num"),
                            html.Span("A Pull API", className="mr-wf-step-label"),
                        ],
                        className="mr-wf-node-title",
                    ),
                    dmc.Badge(
                        "Sẵn sàng",
                        color="info",
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:download", width=12),
                        className="mr-status-badge",
                    ),
                ],
                className="mr-wf-node-head",
            ),
            html.Div(
                pull_endpoint,
                className="mr-wf-url mr-mono",
                title=pull_endpoint,
            ),
            html.Div(
                "Hệ thống A chủ động tra cứu trạng thái và kết quả theo correlation_id",
                className="mr-wf-summary",
            ),
        ],
        className="mr-wf-node is-static tone-info",
    )

    return html.Div(
        [
            node_1,
            _render_vertical_connector("info" if is_active else "off"),
            node_2,
            _render_fork_connector(),
            html.Div([node_3a, node_3b], className="mr-wf-fork"),
        ],
        className="mr-wf-canvas mr-wf-canvas-static",
    )
