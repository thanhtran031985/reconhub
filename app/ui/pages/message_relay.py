"""Trang Trung chuyển API bất đồng bộ 2 pha (/message-relay) — Task 1014 Bước 4.

Giao diện 3 Tab Master–Detail chuẩn Fluent Compact:
1. Theo dõi & Workflow: Lọc message, bảng Tabulator + Saved View + Ẩn/hiện cột,
   sơ đồ Workflow 4 chặng có thể bấm chọn từng chặng, kiểm tra Payload / Response / Headers
   đã che secret, phát lại chọn lọc (TO_B / TO_A) và gọi thử Pull như Hệ thống A.
2. Tuyến kết nối & Luồng mẫu: Quản trị CRUD tuyến (RECON_RELAY_ROUTE), khóa sửa/xóa khi
   tuyến đang bật (SEC-001), xoay khóa bí mật hiển thị 1 lần, sơ đồ luồng cấu hình tĩnh
   và công cụ Copy cURL mẫu cho Hệ thống A & Callback Hệ thống B.
3. Giám sát Heartbeat: 5 thẻ KPI trạng thái Worker & đối tác, lọc trạng thái sức khỏe,
   Ping ngay từng đầu cuối hoặc toàn bộ, và công tắc giả lập Mock B DOWN/UP (khi bật cờ test).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash_iconify import DashIconify

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.schemas.relay import (
    RELAY_A_AUTH_MODES,
    RELAY_B_AUTH_TYPES,
    RELAY_CALLBACK_EMBED_MODES,
    RELAY_LATE_CALLBACK_POLICIES,
    RELAY_OVERALL_STATUSES,
    RELAY_PAYLOAD_MODES,
)
from app.services.perm import has_role, is_admin, page_gate
from app.services.relay_heartbeat import (
    get_relay_health_overview,
    ping_all_relay_routes_now,
    ping_relay_route_now,
    set_mock_b_health_mode_service,
)
from app.services.relay_message import (
    get_relay_message_detail,
    list_relay_messages,
    pull_relay_message_as_a,
    purge_relay_payloads,
    replay_relay_message,
    submit_mock_relay_run,
)
from app.services.relay_route import (
    create_relay_route,
    delete_relay_route,
    ensure_default_mock_route,
    get_relay_route,
    list_relay_routes,
    rotate_relay_route_secret,
    set_relay_route_active,
    update_relay_route,
)
from app.ui.components.alert_box import alert_box
from app.ui.components.approval_flow_diagram import format_vn_datetime
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import toast_error, toast_success, toast_warning
from app.ui.components.page_header import page_header
from app.ui.components.relay_workflow_diagram import (
    RELAY_STATUS_META,
    render_relay_workflow_diagram,
    render_static_route_flow,
    status_badge,
)
from app.ui.components.saved_view_toolbar import (
    register_saved_view_callbacks,
    saved_view_modals,
    saved_view_toolbar,
)

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/message-relay",
        title="Trung chuyển API – ReconHub",
        name="Trung chuyển API",
    )
except Exception:
    pass

MENU_CODE = "message_relay"

# Đăng ký clientside callbacks dùng chung cho thanh Saved View + Ẩn/hiện cột Tab 1 (UI-006)
register_saved_view_callbacks("mr-msg", "window.messageRelayMessagesCtrl")

# ---------------------------------------------------------------------------
# Hằng số lựa chọn UI
# ---------------------------------------------------------------------------

_TERMINAL_OVERALL_STATUSES: frozenset[str] = frozenset(
    {
        "COMPLETED",
        "B_ERROR",
        "TIMEOUT_WAITING_B",
        "DLQ",
        "SEND_B_FAILED",
        "PUSH_A_FAILED",
    }
)

_STEP_HOP_TYPES: dict[str, tuple[str, ...]] = {
    "A_IN": ("A_IN",),
    "B_ACK": ("B_ACK", "SEND_TO_B"),
    "B_CALLBACK": ("B_CALLBACK", "LATE_CALLBACK", "TIMEOUT"),
    "PUSH_A": ("PUSH_TO_A",),
    "PULL_A": ("A_PULL",),
}

STATUS_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "", "label": "Tất cả trạng thái"},
    *[
        {
            "value": st,
            "label": RELAY_STATUS_META.get(st, (st, "off", "lucide:circle"))[0],
        }
        for st in RELAY_OVERALL_STATUSES
    ],
]

HEALTH_STATUS_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "", "label": "Tất cả trạng thái"},
    {"value": "UP", "label": "Hoạt động (UP)"},
    {"value": "DEGRADED", "label": "Chậm (DEGRADED)"},
    {"value": "DOWN", "label": "Mất kết nối (DOWN)"},
]

A_AUTH_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": m, "label": "HMAC-SHA256 kèm Timestamp" if m == "HMAC_SHA256" else "Bearer Token"}
    for m in RELAY_A_AUTH_MODES
]

B_METHOD_OPTIONS: list[dict[str, str]] = [
    {"value": "POST", "label": "POST"},
    {"value": "PUT", "label": "PUT"},
]

_B_AUTH_LABELS: dict[str, str] = {
    "NONE": "Không xác thực",
    "API_KEY": "Khóa API",
    "BEARER": "Bearer Token",
    "BASIC": "Basic Auth",
    "CONNECTOR": "REST API Connector",
}

B_AUTH_TYPE_OPTIONS: list[dict[str, str]] = [
    {"value": t, "label": _B_AUTH_LABELS.get(t, t)} for t in RELAY_B_AUTH_TYPES
]

EMBED_MODE_OPTIONS: list[dict[str, str]] = [
    {
        "value": m,
        "label": "Trong JSON Body (mặc định)" if m == "JSON_BODY" else "Trong HTTP Header",
    }
    for m in RELAY_CALLBACK_EMBED_MODES
]

_LATE_POLICY_LABELS: dict[str, str] = {
    "ACCEPT_AND_DELIVER": "Chấp nhận và tiếp tục đẩy về A",
    "LOG_ONLY": "Chỉ ghi nhật ký, không đẩy lại",
    "REJECT": "Từ chối Callback trễ",
}

LATE_POLICY_OPTIONS: list[dict[str, str]] = [
    {"value": p, "label": _LATE_POLICY_LABELS.get(p, p)} for p in RELAY_LATE_CALLBACK_POLICIES
]

PAYLOAD_MODE_OPTIONS: list[dict[str, str]] = [
    {
        "value": m,
        "label": "Giữ nguyên dữ liệu gốc" if m == "PASSTHROUGH" else "Ánh xạ theo mẫu JSON tùy chỉnh",
    }
    for m in RELAY_PAYLOAD_MODES
]

MOCK_SCENARIO_OPTIONS: list[dict[str, str]] = [
    {"value": "SUCCESS", "label": "Thành công chuẩn (ACK 202 và Callback thành công)"},
    {"value": "SLOW_SUCCESS", "label": "Xử lý chậm (Callback trễ theo độ trễ cấu hình)"},
    {"value": "REJECT_ACK_500", "label": "Hệ thống B từ chối tiếp nhận (HTTP 500 pha ACK)"},
    {"value": "TIMEOUT_NO_CALLBACK", "label": "Hệ thống B nhận ACK nhưng không gọi Callback"},
    {"value": "CALLBACK_BUSINESS_ERROR", "label": "Hệ thống B trả Callback báo lỗi nghiệp vụ"},
]

DEFAULT_MOCK_PAYLOAD_JSON: str = json.dumps(
    {
        "order_id": "ORD-2026-0001",
        "customer_code": "KH001",
        "amount": 1500000,
        "currency": "VND",
    },
    ensure_ascii=False,
    indent=2,
)

# Số lượng trường cấu hình trên form tuyến (dùng cho khóa trạng thái SEC-001)
_ROUTE_FORM_FIELD_IDS: tuple[str, ...] = (
    "mr-rt-code",
    "mr-rt-name",
    "mr-rt-desc",
    "mr-rt-a-auth-mode",
    "mr-rt-b-method",
    "mr-rt-b-url",
    "mr-rt-b-auth-type",
    "mr-rt-b-timeout",
    "mr-rt-a-callback-url",
    "mr-rt-a-push-enabled",
    "mr-rt-allow-private",
    "mr-rt-embed-mode",
    "mr-rt-cb-url-key",
    "mr-rt-cb-token-key",
    "mr-rt-corr-key",
    "mr-rt-ack-path",
    "mr-rt-late-policy",
    "mr-rt-a2b-mode",
    "mr-rt-a2b-tpl",
    "mr-rt-b2a-mode",
    "mr-rt-b2a-tpl",
    "mr-rt-wait-timeout",
    "mr-rt-max-retries",
    "mr-rt-a-health-url",
    "mr-rt-b-health-url",
    "mr-rt-hb-interval",
    "mr-rt-cb-threshold",
    "mr-rt-cb-open-sec",
    "mr-rt-retention-days",
)


# ---------------------------------------------------------------------------
# Pure Helpers — Quyền, Khử secret, Định dạng & Dựng UI phụ trợ
# ---------------------------------------------------------------------------


def _clean_msg(text: Any, fallback: str = "Đã xảy ra lỗi khi xử lý yêu cầu.") -> str:
    raw = str(text or "").strip()
    if not raw:
        return fallback
    return raw.replace("!", ".").strip()


def _format_service_error(res: Any, fallback: str) -> str:
    base = _clean_msg(getattr(res, "message", None), fallback)
    details = getattr(res, "details", None)
    if isinstance(details, dict):
        errs = details.get("errors")
        if isinstance(errs, list) and errs:
            parts: list[str] = []
            for item in errs[:3]:
                if isinstance(item, dict):
                    fld = str(item.get("field") or "").strip()
                    emsg = _clean_msg(str(item.get("message") or "").replace("Value error, ", ""), "")
                    if emsg:
                        parts.append(f"{fld}: {emsg}" if fld else emsg)
            if parts:
                return f"{base} ({'; '.join(parts)})"
    return base


def _compute_permissions(ctx: Ctx | None) -> dict[str, bool]:
    if ctx is None:
        return {
            "can_edit": False,
            "can_operate": False,
            "can_purge": False,
            "mock_b_enabled": False,
        }
    return {
        "can_edit": bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER")),
        "can_operate": bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR")),
        "can_purge": bool(is_admin(ctx)),
        "mock_b_enabled": bool(get_settings().RECON_RELAY_ENABLE_MOCK_B),
    }


def _strip_route_secrets(data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Loại bỏ tuyệt đối mọi trường mã hóa (*_ENC) và khóa bí mật dạng rõ khỏi dict trước khi đưa vào Store."""
    if not isinstance(data, Mapping):
        return None
    cleaned: dict[str, Any] = {}
    for raw_k, val in data.items():
        k = str(raw_k)
        k_lower = k.lower()
        if k_lower.endswith("_enc"):
            continue
        if k_lower.startswith("plain_"):
            continue
        if ("secret" in k_lower or "password" in k_lower or "token" in k_lower) and not (
            k_lower.startswith("has_")
            or k_lower.endswith("_key")
            or k_lower.endswith("_mode")
            or k_lower.endswith("_type")
            or k_lower.endswith("_header")
        ):
            continue
        cleaned[k] = val
    return cleaned


def _format_json_pretty(value: Any) -> str:
    if value is None:
        return "Chưa có dữ liệu cho mục này."
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    text = str(value).strip()
    if not text:
        return "Chưa có dữ liệu cho mục này."
    try:
        parsed = json.loads(text)
        return json.dumps(parsed, ensure_ascii=False, indent=2, default=str)
    except Exception:
        return text


def _normalize_msg_grid_rows(items: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items or ():
        rows.append(
            {
                "id": int(item["id"]),
                "correlation_id": str(item.get("correlation_id") or ""),
                "route_code": str(item.get("route_code") or ""),
                "overall_status": str(item.get("overall_status") or ""),
                "b_status": str(item.get("b_status") or ""),
                "a_push_status": str(item.get("a_push_status") or ""),
                "a_pull_count": int(item.get("a_pull_count") or 0),
                "b_ack_ref": str(item.get("b_ack_ref") or ""),
                "external_ref": str(item.get("external_ref") or ""),
                "created_at": format_vn_datetime(item.get("created_at")),
            }
        )
    return rows


def _normalize_route_grid_rows(items: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items or ():
        rows.append(
            {
                "id": int(item["id"]),
                "code": str(item.get("code") or ""),
                "name": str(item.get("name") or ""),
                "is_active": bool(item.get("is_active")),
                "is_mock_route": bool(item.get("is_mock_route")),
                "b_callback_embed_mode": str(item.get("b_callback_embed_mode") or "JSON_BODY"),
                "a_push_enabled": bool(item.get("a_push_enabled", True)),
                "b_target_url": str(item.get("b_target_url") or ""),
                "updated_at": format_vn_datetime(item.get("updated_at") or item.get("created_at")),
            }
        )
    return rows


def _build_route_filter_options(routes: Sequence[Mapping[str, Any]] | None) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = [{"value": "", "label": "Tất cả tuyến"}]
    for r in routes or ():
        rid = str(r["id"])
        code = str(r.get("code") or "")
        name = str(r.get("name") or "")
        opts.append({"value": rid, "label": f"{code} — {name}" if name else code})
    return opts


def _build_mock_route_options(routes: Sequence[Mapping[str, Any]] | None) -> tuple[list[dict[str, str]], str | None]:
    opts: list[dict[str, str]] = []
    default_id: str | None = None
    for r in routes or ():
        if not bool(r.get("is_mock_route")):
            continue
        rid = str(r["id"])
        code = str(r.get("code") or "")
        name = str(r.get("name") or "")
        label = f"[Mock] {code} — {name}" if name else f"[Mock] {code}"
        opts.append({"value": rid, "label": label})
        if code == "MOCK_DEMO_B" or default_id is None:
            default_id = rid
    return opts, default_id


def _flatten_health_rows(
    overview: Mapping[str, Any] | None,
    *,
    status_filter: str = "",
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    want = str(status_filter or "").strip().upper()
    endpoints = (overview or {}).get("endpoints") or []
    for ep in endpoints:
        rid = int(ep["route_id"])
        rcode = str(ep.get("route_code") or "")
        side_a = ep.get("side_a") or {}
        side_b = ep.get("side_b") or {}
        pairs: list[tuple[str, Mapping[str, Any]]] = []
        if side_b.get("configured") or side_b.get("checked_at"):
            pairs.append(("B", side_b))
        if side_a.get("configured") or side_a.get("checked_at"):
            pairs.append(("A", side_a))
        if not pairs:
            pairs.append(("B", side_b))

        for side_label, s_obj in pairs:
            h_status = str(s_obj.get("health_status") or "UNKNOWN").upper()
            if want and h_status != want:
                continue
            rows.append(
                {
                    "id": f"{rid}_{side_label}",
                    "route_id": rid,
                    "route_code": rcode,
                    "target_side": side_label,
                    "health_status": h_status,
                    "cb_state": str(s_obj.get("cb_state") or "CLOSED").upper(),
                    "http_status": s_obj.get("http_status"),
                    "latency_ms": s_obj.get("latency_ms"),
                    "consecutive_fails": int(s_obj.get("consecutive_fails") or 0),
                    "health_url": str(s_obj.get("health_url") or ""),
                    "checked_at": format_vn_datetime(s_obj.get("checked_at")),
                }
            )
    return rows


def _can_replay_to_a(detail: Mapping[str, Any] | None) -> bool:
    if not isinstance(detail, Mapping):
        return False
    return str(detail.get("b_status") or "").upper() in ("CALLBACK_RECEIVED", "CALLBACK_ERROR")


def _blank_route_detail() -> dict[str, Any]:
    return {
        "id": None,
        "code": "",
        "name": "",
        "description": "",
        "is_active": False,
        "is_mock_route": False,
        "a_auth_mode": "HMAC_SHA256",
        "b_http_method": "POST",
        "b_target_url": "",
        "b_auth_type": "NONE",
        "b_timeout_sec": 15,
        "a_callback_url": "",
        "a_push_enabled": True,
        "allow_private_net": False,
        "b_callback_embed_mode": "JSON_BODY",
        "b_callback_url_key": "callback.url",
        "b_callback_token_key": "callback.token",
        "b_correlation_key": "callback.correlation_id",
        "b_ack_ref_path": "",
        "b_late_callback_policy": "ACCEPT_AND_DELIVER",
        "a_to_b_payload_mode": "PASSTHROUGH",
        "a_to_b_payload_tpl": "",
        "b_to_a_payload_mode": "PASSTHROUGH",
        "b_to_a_payload_tpl": "",
        "b_wait_timeout_sec": 300,
        "max_retries": 5,
        "a_health_url": "",
        "b_health_url": "",
        "hb_interval_sec": 60,
        "cb_fail_threshold": 3,
        "cb_open_seconds": 60,
        "retention_warn_days": 30,
        "row_version": 1,
        "curl_samples": {},
    }


def compute_route_lock_flags(
    detail: Mapping[str, Any] | None,
    *,
    can_edit: bool,
) -> dict[str, Any]:
    """Tính toán tập trạng thái khóa form và nút theo SEC-001.

    - Khi tuyến đang bật (IS_ACTIVE='Y') hoặc người dùng không có quyền sửa:
      khóa toàn bộ input cấu hình, nút Lưu và nút Xóa tuyến.
    - Nút Khóa tuyến vẫn giữ mở cho người dùng có quyền sửa để mở khóa trước khi chỉnh.
    """
    d = detail if isinstance(detail, Mapping) else {}
    is_persisted = d.get("id") is not None
    is_active = bool(d.get("is_active", False)) and is_persisted
    form_locked = (not can_edit) or is_active
    code_disabled = form_locked or is_persisted
    return {
        "is_persisted": is_persisted,
        "is_active": is_active,
        "form_locked": form_locked,
        "code_disabled": code_disabled,
        "save_disabled": form_locked,
        "toggle_disabled": (not can_edit) or (not is_persisted),
        "toggle_label": "Khóa tuyến" if is_active else "Bật tuyến",
        "toggle_color": "warn" if is_active else "ok",
        "rotate_disabled": (not can_edit) or (not is_persisted),
        "delete_disabled": (not can_edit) or (not is_persisted) or is_active,
    }


def _extract_route_form_values(detail: Mapping[str, Any] | None) -> list[Any]:
    d = detail if isinstance(detail, Mapping) else _blank_route_detail()
    return [
        str(d.get("code") or ""),
        str(d.get("name") or ""),
        str(d.get("description") or ""),
        str(d.get("a_auth_mode") or "HMAC_SHA256"),
        str(d.get("b_http_method") or "POST"),
        str(d.get("b_target_url") or ""),
        str(d.get("b_auth_type") or "NONE"),
        int(d.get("b_timeout_sec") or 15),
        str(d.get("a_callback_url") or ""),
        bool(d.get("a_push_enabled", True)),
        bool(d.get("allow_private_net", False)),
        str(d.get("b_callback_embed_mode") or "JSON_BODY"),
        str(d.get("b_callback_url_key") or "callback.url"),
        str(d.get("b_callback_token_key") or "callback.token"),
        str(d.get("b_correlation_key") or "callback.correlation_id"),
        str(d.get("b_ack_ref_path") or ""),
        str(d.get("b_late_callback_policy") or "ACCEPT_AND_DELIVER"),
        str(d.get("a_to_b_payload_mode") or "PASSTHROUGH"),
        str(d.get("a_to_b_payload_tpl") or ""),
        str(d.get("b_to_a_payload_mode") or "PASSTHROUGH"),
        str(d.get("b_to_a_payload_tpl") or ""),
        _int_or_default(d.get("b_wait_timeout_sec"), 300),
        _int_or_default(d.get("max_retries"), 5),
        str(d.get("a_health_url") or ""),
        str(d.get("b_health_url") or ""),
        _int_or_default(d.get("hb_interval_sec"), 60),
        _int_or_default(d.get("cb_fail_threshold"), 3),
        _int_or_default(d.get("cb_open_seconds"), 60),
        _int_or_default(d.get("retention_warn_days"), 30),
    ]


def _render_msg_detail_header(detail: Mapping[str, Any] | None) -> Any:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return dmc.Group(
            [
                DashIconify(icon="lucide:git-branch", width=15),
                dmc.Text("Chưa chọn message", size="xs", fw=600, c="dimmed"),
            ],
            gap="xs",
            align="center",
        )
    corr = str(detail.get("correlation_id") or "")
    route_code = str(detail.get("route_code") or "")
    overall = str(detail.get("overall_status") or "")
    items: list[Any] = [
        dmc.Text(corr, size="xs", fw=600, className="mr-mono"),
        status_badge(overall),
    ]
    if route_code:
        items.append(dmc.Badge(route_code, variant="outline", color="gray", size="xs", className="mr-mono"))
    if detail.get("retention_warning"):
        items.append(
            dmc.Badge(
                "Quá hạn lưu giữ",
                color="warn",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:clock-alert", width=11),
            )
        )
    return dmc.Group(items, gap="xs", align="center", wrap="wrap")


def _render_route_detail_header(detail: Mapping[str, Any] | None) -> Any:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return dmc.Group(
            [
                DashIconify(icon="lucide:plus-circle", width=15),
                dmc.Text("Tuyến kết nối mới", size="xs", fw=600),
                dmc.Badge("Bản nháp", color="off", variant="light", size="xs"),
            ],
            gap="xs",
            align="center",
        )
    code = str(detail.get("code") or "")
    is_active = bool(detail.get("is_active", False))
    items: list[Any] = [
        dmc.Text(code, size="xs", fw=600, className="mr-mono"),
        dmc.Badge(
            "Đang bật" if is_active else "Đang khóa",
            color="ok" if is_active else "off",
            variant="light",
            size="xs",
            leftSection=DashIconify(
                icon="lucide:lock" if is_active else "lucide:unlock",
                width=11,
            ),
        ),
    ]
    if detail.get("is_mock_route"):
        items.append(dmc.Badge("Mock", color="purple", variant="light", size="xs"))
    return dmc.Group(items, gap="xs", align="center", wrap="wrap")


def _render_wf_slot(detail: Mapping[str, Any] | None, selected_step_key: str) -> Any:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return empty_state(
            title="Chưa chọn thông điệp trung chuyển",
            description="Chọn một dòng ở bảng bên trái hoặc chạy thử Mock System B để theo dõi sơ đồ Workflow 4 chặng.",
            icon="lucide:arrow-left-right",
        )
    steps = detail.get("steps") or []
    return render_relay_workflow_diagram(
        steps,
        selected_step_key=selected_step_key,
        clickable=True,
        id_prefix="mr-wf-step",
    )


def _find_latest_hop_for_step(hops: Sequence[Mapping[str, Any]], step_key: str) -> dict[str, Any] | None:
    wanted = _STEP_HOP_TYPES.get(step_key, ())
    if not wanted:
        return None
    for hop_type in wanted:
        for h in reversed(hops):
            if str(h.get("hop_type") or "").upper() == hop_type:
                return dict(h)
    return None


def _render_step_inspector(
    detail: Mapping[str, Any] | None,
    step_key: str | None,
    tab_value: str | None,
) -> Any:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return dmc.Text("Chọn một thông điệp để kiểm tra chi tiết Payload, Response và Headers.", size="xs", c="dimmed")

    norm_step = str(step_key or "A_IN").strip().upper() or "A_IN"
    norm_tab = str(tab_value or "payload").strip().lower()
    steps = detail.get("steps") or []
    hops = detail.get("hops") or []

    step_obj: Mapping[str, Any] = next(
        (s for s in steps if str(s.get("step_key") or "").upper() == norm_step),
        {},
    )
    hop_obj = _find_latest_hop_for_step(hops, norm_step) or {}

    step_label = str(step_obj.get("label") or norm_step)
    step_status = str(step_obj.get("status") or "PENDING")
    http_status = step_obj.get("http_status") if step_obj.get("http_status") is not None else hop_obj.get("http_status")
    latency_ms = step_obj.get("latency_ms") if step_obj.get("latency_ms") is not None else hop_obj.get("latency_ms")
    ts_str = format_vn_datetime(step_obj.get("timestamp") or hop_obj.get("created_at"))
    err_msg = step_obj.get("error_message") or hop_obj.get("error_message")
    target_url = hop_obj.get("target_url")

    meta_items: list[Any] = [
        dmc.Text(step_label, size="xs", fw=600),
        status_badge(step_status),
    ]
    if http_status is not None:
        meta_items.append(dmc.Badge(f"HTTP {http_status}", variant="outline", color="gray", size="xs", className="mr-mono"))
    if latency_ms is not None:
        meta_items.append(dmc.Badge(f"{latency_ms} ms", variant="light", color="info", size="xs", className="mr-mono"))
    if ts_str and ts_str != "—":
        meta_items.append(dmc.Text(ts_str, size="xs", c="dimmed", className="mr-mono"))

    content_text: str
    if norm_tab == "headers":
        hdr_payload = {
            "request_headers": hop_obj.get("req_headers") or (detail.get("req_headers") if norm_step == "A_IN" else None),
            "response_headers": hop_obj.get("res_headers"),
        }
        if hdr_payload["request_headers"] is None and hdr_payload["response_headers"] is None:
            content_text = "Chưa có dữ liệu HTTP Headers cho chặng này."
        else:
            content_text = _format_json_pretty(hdr_payload)
    elif norm_tab == "response":
        res_data = hop_obj.get("res_snippet")
        if res_data is None and norm_step == "B_CALLBACK":
            res_data = detail.get("res_payload_preview")
        elif res_data is None and norm_step == "PULL_A":
            res_data = {
                "a_pull_count": int(detail.get("a_pull_count") or 0),
                "a_last_pull_at": detail.get("a_last_pull_at"),
                "overall_status": detail.get("overall_status"),
            }
        content_text = _format_json_pretty(res_data)
    else:
        if detail.get("payload_purged") and norm_step in ("A_IN", "B_CALLBACK"):
            content_text = str(detail.get("payload_purged_message") or "Dữ liệu payload đã được xóa chủ động.")
        else:
            req_data: Any = hop_obj.get("req_snippet")
            if norm_step == "A_IN" and detail.get("req_payload_preview") is not None:
                req_data = detail.get("req_payload_preview")
            elif norm_step == "B_CALLBACK" and detail.get("res_payload_preview") is not None:
                req_data = detail.get("res_payload_preview")
            elif norm_step == "PULL_A":
                req_data = {
                    "endpoint": f"GET /api/v1/relay/messages/{detail.get('correlation_id', '')}",
                    "a_pull_count": int(detail.get("a_pull_count") or 0),
                }
            content_text = _format_json_pretty(req_data)

    children: list[Any] = [dmc.Group(meta_items, gap="xs", align="center", wrap="wrap", mb="xs")]
    if target_url:
        children.append(dmc.Text(str(target_url), size="xs", c="dimmed", className="mr-mono", mb="xs"))
    if err_msg:
        children.append(
            dmc.Text(
                f"Lỗi: {_clean_msg(err_msg, '')}",
                size="xs",
                c="crit",
                fw=500,
                mb="xs",
            )
        )
    children.append(html.Pre(content_text, className="mr-code-box"))
    return html.Div(children)


def _render_pull_preview_card(pull_data: Mapping[str, Any] | None) -> Any:
    if not isinstance(pull_data, Mapping):
        return None
    return dmc.Paper(
        [
            dmc.Group(
                [
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:download", width=14),
                            dmc.Text("Kết quả gọi thử Pull API như Hệ thống A", size="xs", fw=600),
                        ],
                        gap="xs",
                    ),
                    dmc.Badge(
                        f"Lượt Pull: {int(pull_data.get('a_pull_count') or 0)}",
                        color="info",
                        variant="light",
                        size="xs",
                        className="mr-mono",
                    ),
                ],
                justify="space-between",
                align="center",
                mb="xs",
            ),
            html.Pre(_format_json_pretty(pull_data), className="mr-code-box"),
        ],
        withBorder=True,
        radius="sm",
        p="xs",
        mt="sm",
    )


def _build_curl_preview_text(detail: Mapping[str, Any] | None, *, kind: Literal["a", "b"] = "a") -> str:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return "# Chọn hoặc lưu tuyến để sinh lệnh cURL mẫu an toàn (không nhúng khóa bí mật)."
    samples = detail.get("curl_samples")
    if isinstance(samples, Mapping):
        if kind == "b":
            return str(samples.get("curl_b_callback") or "")
        send_cmd = str(samples.get("curl_a_send") or "")
        pull_cmd = str(samples.get("curl_a_pull") or "")
        if send_cmd and pull_cmd:
            return f"# 1. Gửi bản tin từ Hệ thống A\n{send_cmd}\n\n# 2. Hệ thống A tra cứu Pull\n{pull_cmd}"
        return send_cmd or pull_cmd
    return "# Chọn một tuyến đã lưu để xem lệnh cURL mẫu."


def _render_kpi_cards(overview: Mapping[str, Any] | None) -> list[Any]:
    ov = overview if isinstance(overview, Mapping) else {}
    worker_hb = ov.get("worker_heartbeat") or {}
    kpi = ov.get("kpi") or {}

    worker_alive = bool(worker_hb.get("alive", False))
    worker_age = worker_hb.get("age_seconds")
    worker_sub = (
        f"Cập nhật {int(round(float(worker_age)))}s trước"
        if worker_alive and worker_age is not None
        else "Chưa ghi nhận nhịp tim"
    )

    cards_spec = [
        (
            "Relay Worker",
            status_badge("UP" if worker_alive else "DOWN"),
            worker_sub,
            "lucide:cpu",
        ),
        (
            "Đầu cuối UP",
            dmc.Text(str(int(kpi.get("endpoints_up") or 0)), size="lg", fw=700, c="ok", className="mr-mono"),
            f"Tổng tuyến đang bật: {int(kpi.get('routes_active') or 0)}",
            "lucide:check-circle-2",
        ),
        (
            "Đầu cuối DOWN",
            dmc.Text(str(int(kpi.get("endpoints_down") or 0)), size="lg", fw=700, c="crit", className="mr-mono"),
            f"Circuit OPEN: {int(kpi.get('circuits_open') or 0)}",
            "lucide:wifi-off",
        ),
        (
            "Đang chờ B",
            dmc.Text(str(int(kpi.get("waiting_b") or 0)), size="lg", fw=700, c="purple", className="mr-mono"),
            "Thông điệp chờ Callback",
            "lucide:hourglass",
        ),
        (
            "Hàng đợi DLQ",
            dmc.Text(str(int(kpi.get("dlq_count") or 0)), size="lg", fw=700, c="warn", className="mr-mono"),
            "Cần kiểm tra và phát lại",
            "lucide:archive-x",
        ),
    ]

    cards: list[Any] = []
    for title, value_node, sub_txt, icon in cards_spec:
        cards.append(
            html.Div(
                className="mr-kpi-card",
                children=[
                    dmc.Group(
                        [
                            dmc.Text(title, size="xs", c="dimmed", fw=600),
                            DashIconify(icon=icon, width=14),
                        ],
                        justify="space-between",
                        align="center",
                    ),
                    value_node,
                    dmc.Text(sub_txt, size="xs", c="dimmed"),
                ],
            )
        )
    return cards


def _render_mock_b_badge(mode: str, enabled: bool) -> Any:
    if not enabled:
        return dmc.Badge(
            "Mock B đang tắt",
            color="off",
            variant="light",
            size="xs",
            leftSection=DashIconify(icon="lucide:power-off", width=11),
        )
    norm = str(mode or "UP").strip().upper()
    is_down = norm == "DOWN"
    return dmc.Badge(
        f"Mock B: {norm}",
        color="crit" if is_down else "ok",
        variant="light",
        size="xs",
        leftSection=DashIconify(icon="lucide:wifi-off" if is_down else "lucide:wifi", width=11),
    )


def _read_current_mock_b_mode(mock_b_enabled: bool) -> str:
    if not mock_b_enabled:
        return "UP"
    try:
        from relay_api.mock_b import get_mock_b_health_mode

        return str(get_mock_b_health_mode())
    except Exception:
        return "UP"


def _int_or_default(val: Any, default: int) -> int:
    if val is None or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Page Layout
# ---------------------------------------------------------------------------


def layout(**_: Any) -> Any:
    """Layout chính trang Trung chuyển API (/message-relay)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ds-gate-wrap",
            children=[
                dcc.Location(id="mr-gate-redirect", href=gate),
                alert_box(message="Bạn không có quyền truy cập trang Trung chuyển API.", tone="crit"),
            ],
        )

    assert ctx is not None
    perms = _compute_permissions(ctx)
    can_edit = perms["can_edit"]
    can_operate = perms["can_operate"]
    can_purge = perms["can_purge"]
    mock_b_enabled = perms["mock_b_enabled"]

    # Tải dữ liệu khởi tạo cho cả 3 tab (không làm rơi exception ra UI)
    routes_res = list_relay_routes(ctx)
    routes_raw = list(routes_res.data or []) if routes_res.ok and isinstance(routes_res.data, list) else []
    route_rows = _normalize_route_grid_rows(routes_raw)
    route_filter_opts = _build_route_filter_options(routes_raw)
    mock_route_opts, mock_route_default = _build_mock_route_options(routes_raw)

    initial_route_id: int | None = int(routes_raw[0]["id"]) if routes_raw else None
    initial_route_detail: dict[str, Any] = _blank_route_detail()
    if initial_route_id is not None:
        r_det_res = get_relay_route(ctx, initial_route_id)
        if r_det_res.ok and isinstance(r_det_res.data, Mapping):
            sanitized_rt = _strip_route_secrets(r_det_res.data)
            if sanitized_rt is not None:
                initial_route_detail = sanitized_rt

    msgs_res = list_relay_messages(ctx, limit=200)
    msgs_raw = list(msgs_res.data or []) if msgs_res.ok and isinstance(msgs_res.data, list) else []
    msg_rows = _normalize_msg_grid_rows(msgs_raw)
    initial_msg_id: int | None = int(msgs_raw[0]["id"]) if msgs_raw else None
    initial_msg_detail: dict[str, Any] | None = None
    if initial_msg_id is not None:
        m_det_res = get_relay_message_detail(ctx, initial_msg_id)
        if m_det_res.ok and isinstance(m_det_res.data, Mapping):
            initial_msg_detail = dict(m_det_res.data)

    health_res = get_relay_health_overview(ctx)
    health_overview: dict[str, Any] = (
        dict(health_res.data) if health_res.ok and isinstance(health_res.data, Mapping) else {}
    )
    health_rows = _flatten_health_rows(health_overview)
    mock_b_mode = _read_current_mock_b_mode(mock_b_enabled)

    rt_lock = compute_route_lock_flags(initial_route_detail, can_edit=can_edit)
    rt_vals = _extract_route_form_values(initial_route_detail)

    # Header 1 hàng chuẩn Fluent Compact
    header_actions: list[Any] = [
        dmc.Button(
            "Làm mới",
            id="mr-btn-refresh",
            size="xs",
            variant="default",
            leftSection=DashIconify(icon="lucide:refresh-cw", width=14),
        ),
        dmc.Button(
            "Chạy thử End-to-End (Mock B)",
            id="mr-btn-open-mock",
            size="xs",
            color="primary",
            variant="filled",
            leftSection=DashIconify(icon="lucide:flask-conical", width=14),
            disabled=not (can_operate and mock_b_enabled),
        ),
    ]
    if can_purge:
        header_actions.append(
            dmc.Button(
                "Xóa payload cũ",
                id="mr-btn-open-purge",
                size="xs",
                color="crit",
                variant="light",
                leftSection=DashIconify(icon="lucide:trash-2", width=14),
            )
        )

    header = page_header(
        title="Trung chuyển API",
        subtitle="Trung chuyển message RESTful bất đồng bộ 2 pha",
        actions=header_actions,
        mb=0,
    )

    # --- Tab 1: Theo dõi & Workflow ---
    tab1_panel = dmc.TabsPanel(
        value="monitor",
        className="mr-tab-panel",
        children=[
            html.Div(
                className="mr-command-bar",
                children=[
                    dmc.Group(
                        [
                            dmc.TextInput(
                                id="mr-filter-search",
                                label="Tìm kiếm",
                                placeholder="Mã đối chiếu, khóa trùng lặp, ACK...",
                                value="",
                                size="xs",
                                w=220,
                                leftSection=DashIconify(icon="lucide:search", width=13),
                            ),
                            dmc.Select(
                                id="mr-filter-route",
                                label="Tuyến",
                                placeholder="Tất cả tuyến",
                                data=route_filter_opts,
                                value="",
                                clearable=True,
                                searchable=True,
                                size="xs",
                                w=190,
                            ),
                            dmc.Select(
                                id="mr-filter-status",
                                label="Trạng thái",
                                placeholder="Tất cả trạng thái",
                                data=STATUS_FILTER_OPTIONS,
                                value="",
                                clearable=True,
                                size="xs",
                                w=175,
                            ),
                            dmc.TextInput(
                                id="mr-filter-from",
                                label="Từ ngày",
                                placeholder="YYYY-MM-DD",
                                value="",
                                size="xs",
                                w=125,
                            ),
                            dmc.TextInput(
                                id="mr-filter-to",
                                label="Đến ngày",
                                placeholder="YYYY-MM-DD",
                                value="",
                                size="xs",
                                w=125,
                            ),
                            dmc.Button(
                                "Xóa lọc",
                                id="mr-btn-clear-filters",
                                size="xs",
                                variant="subtle",
                                color="gray",
                                leftSection=DashIconify(icon="lucide:filter-x", width=13),
                            ),
                        ],
                        gap="xs",
                        align="end",
                        wrap="wrap",
                    )
                ],
            ),
            html.Div(
                className="mr-split",
                children=[
                    html.Div(
                        className="mr-pane",
                        children=[
                            saved_view_toolbar("mr-msg", mb="xs", variant="inline"),
                            html.Div(
                                className="mr-grid-wrap",
                                children=[html.Div(id="mr-msg-grid", className="mr-grid-host")],
                            ),
                        ],
                    ),
                    html.Div(
                        className="mr-pane",
                        children=[
                            html.Div(
                                className="mr-pane-header",
                                children=[
                                    html.Div(
                                        id="mr-detail-title",
                                        children=_render_msg_detail_header(initial_msg_detail),
                                    ),
                                    dmc.Group(
                                        [
                                            dmc.Button(
                                                "Gửi lại sang B",
                                                id="mr-btn-replay-b",
                                                size="xs",
                                                variant="light",
                                                color="primary",
                                                leftSection=DashIconify(icon="lucide:rotate-cw", width=13),
                                                disabled=(not can_operate) or (initial_msg_id is None),
                                            ),
                                            dmc.Button(
                                                "Đẩy lại về A",
                                                id="mr-btn-replay-a",
                                                size="xs",
                                                variant="light",
                                                color="info",
                                                leftSection=DashIconify(icon="lucide:send", width=13),
                                                disabled=(not can_operate) or (not _can_replay_to_a(initial_msg_detail)),
                                            ),
                                            dmc.Button(
                                                "Gọi thử Pull như A",
                                                id="mr-btn-pull-as-a",
                                                size="xs",
                                                variant="default",
                                                leftSection=DashIconify(icon="lucide:download", width=13),
                                                disabled=(not can_operate) or (initial_msg_id is None),
                                            ),
                                        ],
                                        gap="xs",
                                        wrap="wrap",
                                    ),
                                ],
                            ),
                            html.Div(
                                id="mr-detail-scroll",
                                className="mr-pane-scroll",
                                children=[
                                    html.Div(
                                        id="mr-wf-diagram-slot",
                                        children=_render_wf_slot(initial_msg_detail, "A_IN"),
                                    ),
                                    dmc.Tabs(
                                        id="mr-step-detail-tabs",
                                        value="payload",
                                        mt="sm",
                                        mb="xs",
                                        children=[
                                            dmc.TabsList(
                                                [
                                                    dmc.TabsTab(
                                                        "Payload",
                                                        value="payload",
                                                        leftSection=DashIconify(icon="lucide:braces", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Response",
                                                        value="response",
                                                        leftSection=DashIconify(icon="lucide:file-code", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Headers",
                                                        value="headers",
                                                        leftSection=DashIconify(icon="lucide:list-tree", width=13),
                                                    ),
                                                ]
                                            )
                                        ],
                                    ),
                                    html.Div(
                                        id="mr-step-inspector-slot",
                                        children=_render_step_inspector(initial_msg_detail, "A_IN", "payload"),
                                    ),
                                    html.Div(id="mr-pull-preview-slot", children=None),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    # --- Tab 2: Tuyến kết nối & Luồng mẫu ---
    tab2_panel = dmc.TabsPanel(
        value="routes",
        className="mr-tab-panel",
        children=[
            html.Div(
                className="mr-split-routes",
                children=[
                    html.Div(
                        className="mr-pane",
                        children=[
                            html.Div(
                                className="mr-pane-header",
                                children=[
                                    dmc.Text("Danh sách tuyến kết nối", size="xs", fw=600),
                                    dmc.Button(
                                        "Thêm tuyến",
                                        id="mr-rt-btn-new",
                                        size="xs",
                                        color="primary",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                        disabled=not can_edit,
                                    ),
                                ],
                            ),
                            html.Div(
                                className="mr-grid-wrap",
                                children=[html.Div(id="mr-rt-grid", className="mr-grid-host")],
                            ),
                        ],
                    ),
                    html.Div(
                        className="mr-pane",
                        children=[
                            html.Div(
                                className="mr-pane-header",
                                children=[
                                    html.Div(
                                        id="mr-rt-detail-title",
                                        children=_render_route_detail_header(initial_route_detail),
                                    ),
                                    dmc.Group(
                                        [
                                            dmc.Button(
                                                "Lưu",
                                                id="mr-rt-btn-save",
                                                size="xs",
                                                color="primary",
                                                variant="filled",
                                                leftSection=DashIconify(icon="lucide:save", width=13),
                                                disabled=rt_lock["save_disabled"],
                                            ),
                                            dmc.Button(
                                                rt_lock["toggle_label"],
                                                id="mr-rt-btn-toggle-active",
                                                size="xs",
                                                color=rt_lock["toggle_color"],
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:power", width=13),
                                                disabled=rt_lock["toggle_disabled"],
                                            ),
                                            dmc.Button(
                                                "Xoay khóa bí mật",
                                                id="mr-rt-btn-rotate-secret",
                                                size="xs",
                                                variant="default",
                                                leftSection=DashIconify(icon="lucide:key-round", width=13),
                                                disabled=rt_lock["rotate_disabled"],
                                            ),
                                            dmc.Button(
                                                "Xóa tuyến",
                                                id="mr-rt-btn-delete",
                                                size="xs",
                                                color="crit",
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:trash-2", width=13),
                                                disabled=rt_lock["delete_disabled"],
                                            ),
                                        ],
                                        gap="xs",
                                        wrap="wrap",
                                    ),
                                ],
                            ),
                            html.Div(
                                id="mr-rt-detail-scroll",
                                className="mr-pane-scroll",
                                children=[
                                    dmc.Tabs(
                                        id="mr-rt-subtabs",
                                        value="connect",
                                        children=[
                                            dmc.TabsList(
                                                [
                                                    dmc.TabsTab(
                                                        "Kết nối A/B",
                                                        value="connect",
                                                        leftSection=DashIconify(icon="lucide:plug", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Callback & Mapping",
                                                        value="callback",
                                                        leftSection=DashIconify(icon="lucide:webhook", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Retry & Heartbeat",
                                                        value="retry",
                                                        leftSection=DashIconify(icon="lucide:heart-pulse", width=13),
                                                    ),
                                                ]
                                            ),
                                            dmc.TabsPanel(
                                                value="connect",
                                                pt="xs",
                                                children=dmc.Stack(
                                                    [
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.TextInput(
                                                                    id="mr-rt-code",
                                                                    label="Mã tuyến",
                                                                    placeholder="VD: ERP_INVOICE_SYNC",
                                                                    value=rt_vals[0],
                                                                    withAsterisk=True,
                                                                    size="xs",
                                                                    disabled=rt_lock["code_disabled"],
                                                                ),
                                                                dmc.TextInput(
                                                                    id="mr-rt-name",
                                                                    label="Tên tuyến",
                                                                    placeholder="Nhập tên nghiệp vụ của tuyến",
                                                                    value=rt_vals[1],
                                                                    withAsterisk=True,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.TextInput(
                                                            id="mr-rt-desc",
                                                            label="Mô tả",
                                                            placeholder="Mô tả ngắn luồng nghiệp vụ",
                                                            value=rt_vals[2],
                                                            size="xs",
                                                            disabled=rt_lock["form_locked"],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=3,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.Select(
                                                                    id="mr-rt-a-auth-mode",
                                                                    label="Xác thực từ Hệ thống A",
                                                                    data=A_AUTH_MODE_OPTIONS,
                                                                    value=rt_vals[3],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.Select(
                                                                    id="mr-rt-b-method",
                                                                    label="Phương thức gọi B",
                                                                    data=B_METHOD_OPTIONS,
                                                                    value=rt_vals[4],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.Select(
                                                                    id="mr-rt-b-auth-type",
                                                                    label="Xác thực sang Hệ thống B",
                                                                    data=B_AUTH_TYPE_OPTIONS,
                                                                    value=rt_vals[6],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.Grid(
                                                            gutter="xs",
                                                            align="flex-start",
                                                            children=[
                                                                dmc.GridCol(
                                                                    span=9,
                                                                    children=dmc.TextInput(
                                                                        id="mr-rt-b-url",
                                                                        label="URL đích Hệ thống B",
                                                                        placeholder="https://partner-b.example.com/api/tasks",
                                                                        value=rt_vals[5],
                                                                        withAsterisk=True,
                                                                        size="xs",
                                                                        disabled=rt_lock["form_locked"],
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=3,
                                                                    children=dmc.NumberInput(
                                                                        id="mr-rt-b-timeout",
                                                                        label="Timeout gọi B (giây)",
                                                                        value=rt_vals[7],
                                                                        min=1,
                                                                        max=120,
                                                                        size="xs",
                                                                        disabled=rt_lock["form_locked"],
                                                                    ),
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.Grid(
                                                            gutter="xs",
                                                            align="flex-start",
                                                            children=[
                                                                dmc.GridCol(
                                                                    span=6,
                                                                    children=dmc.TextInput(
                                                                        id="mr-rt-a-callback-url",
                                                                        label="URL Push kết quả về A",
                                                                        placeholder="https://system-a.example.com/callbacks/relay",
                                                                        value=rt_vals[8],
                                                                        size="xs",
                                                                        disabled=rt_lock["form_locked"],
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=3,
                                                                    children=html.Div(
                                                                        className="rh-inline-switch-cell",
                                                                        children=[
                                                                            dmc.Switch(
                                                                                id="mr-rt-a-push-enabled",
                                                                                label="Bật Push về A",
                                                                                checked=rt_vals[9],
                                                                                size="xs",
                                                                                disabled=rt_lock["form_locked"],
                                                                            )
                                                                        ],
                                                                    ),
                                                                ),
                                                                dmc.GridCol(
                                                                    span=3,
                                                                    children=html.Div(
                                                                        className="rh-inline-switch-cell",
                                                                        children=[
                                                                            dmc.Switch(
                                                                                id="mr-rt-allow-private",
                                                                                label="Cho phép mạng nội bộ",
                                                                                checked=rt_vals[10],
                                                                                size="xs",
                                                                                disabled=rt_lock["form_locked"],
                                                                            )
                                                                        ],
                                                                    ),
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                    gap="xs",
                                                ),
                                            ),
                                            dmc.TabsPanel(
                                                value="callback",
                                                pt="xs",
                                                children=dmc.Stack(
                                                    [
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.Select(
                                                                    id="mr-rt-embed-mode",
                                                                    label="Vị trí nhúng thông tin Callback",
                                                                    data=EMBED_MODE_OPTIONS,
                                                                    value=rt_vals[11],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.Select(
                                                                    id="mr-rt-late-policy",
                                                                    label="Xử lý Callback đến trễ",
                                                                    data=LATE_POLICY_OPTIONS,
                                                                    value=rt_vals[16],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=3,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.TextInput(
                                                                    id="mr-rt-cb-url-key",
                                                                    label="Khóa URL Callback",
                                                                    placeholder="callback.url",
                                                                    value=rt_vals[12],
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.TextInput(
                                                                    id="mr-rt-cb-token-key",
                                                                    label="Khóa Token Callback",
                                                                    placeholder="callback.token",
                                                                    value=rt_vals[13],
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.TextInput(
                                                                    id="mr-rt-corr-key",
                                                                    label="Khóa mã đối chiếu",
                                                                    placeholder="callback.correlation_id",
                                                                    value=rt_vals[14],
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.TextInput(
                                                            id="mr-rt-ack-path",
                                                            label="Đường dẫn mã ACK phản hồi",
                                                            placeholder="VD: data.ack_id",
                                                            value=rt_vals[15],
                                                            size="xs",
                                                            disabled=rt_lock["form_locked"],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.Select(
                                                                    id="mr-rt-a2b-mode",
                                                                    label="Chế độ ánh xạ dữ liệu A sang B",
                                                                    data=PAYLOAD_MODE_OPTIONS,
                                                                    value=rt_vals[17],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.Select(
                                                                    id="mr-rt-b2a-mode",
                                                                    label="Chế độ ánh xạ dữ liệu B về A",
                                                                    data=PAYLOAD_MODE_OPTIONS,
                                                                    value=rt_vals[19],
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.Textarea(
                                                                    id="mr-rt-a2b-tpl",
                                                                    label="Mẫu JSON chuyển đổi A sang B",
                                                                    placeholder='{"order": "{{ data.order_id }}"}',
                                                                    value=rt_vals[18],
                                                                    minRows=3,
                                                                    maxRows=6,
                                                                    size="xs",
                                                                    className="mr-mono",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.Textarea(
                                                                    id="mr-rt-b2a-tpl",
                                                                    label="Mẫu JSON chuyển đổi B về A",
                                                                    placeholder='{"result": "{{ data }}"}',
                                                                    value=rt_vals[20],
                                                                    minRows=3,
                                                                    maxRows=6,
                                                                    size="xs",
                                                                    className="mr-mono",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                    gap="xs",
                                                ),
                                            ),
                                            dmc.TabsPanel(
                                                value="retry",
                                                pt="xs",
                                                children=dmc.Stack(
                                                    [
                                                        dmc.SimpleGrid(
                                                            cols=3,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.NumberInput(
                                                                    id="mr-rt-wait-timeout",
                                                                    label="Hạn chờ Callback từ B (giây)",
                                                                    value=rt_vals[21],
                                                                    min=5,
                                                                    max=86400,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.NumberInput(
                                                                    id="mr-rt-max-retries",
                                                                    label="Số lần thử lại tối đa",
                                                                    value=rt_vals[22],
                                                                    min=0,
                                                                    max=15,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.NumberInput(
                                                                    id="mr-rt-retention-days",
                                                                    label="Cảnh báo lưu payload (ngày)",
                                                                    value=rt_vals[28],
                                                                    min=1,
                                                                    max=3650,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.TextInput(
                                                                    id="mr-rt-a-health-url",
                                                                    label="URL kiểm tra sức khỏe Hệ thống A",
                                                                    placeholder="https://system-a.example.com/health",
                                                                    value=rt_vals[23],
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.TextInput(
                                                                    id="mr-rt-b-health-url",
                                                                    label="URL kiểm tra sức khỏe Hệ thống B",
                                                                    placeholder="https://partner-b.example.com/health",
                                                                    value=rt_vals[24],
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                        dmc.SimpleGrid(
                                                            cols=3,
                                                            spacing="xs",
                                                            children=[
                                                                dmc.NumberInput(
                                                                    id="mr-rt-hb-interval",
                                                                    label="Chu kỳ Heartbeat (giây)",
                                                                    value=rt_vals[25],
                                                                    min=10,
                                                                    max=3600,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.NumberInput(
                                                                    id="mr-rt-cb-threshold",
                                                                    label="Ngưỡng lỗi mở Circuit Breaker",
                                                                    value=rt_vals[26],
                                                                    min=1,
                                                                    max=20,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                                dmc.NumberInput(
                                                                    id="mr-rt-cb-open-sec",
                                                                    label="Thời gian ngắt mạch (giây)",
                                                                    value=rt_vals[27],
                                                                    min=5,
                                                                    max=3600,
                                                                    size="xs",
                                                                    disabled=rt_lock["form_locked"],
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                    gap="xs",
                                                ),
                                            ),
                                        ],
                                    ),
                                    dmc.Divider(my="sm"),
                                    dmc.Group(
                                        [
                                            dmc.Text("Sơ đồ luồng mẫu & Công cụ tích hợp", size="xs", fw=600),
                                            dmc.Group(
                                                [
                                                    dmc.Button(
                                                        "Copy cURL mẫu cho A",
                                                        id="mr-rt-btn-copy-curl-a",
                                                        size="xs",
                                                        variant="default",
                                                        leftSection=DashIconify(icon="lucide:copy", width=13),
                                                    ),
                                                    dmc.Button(
                                                        "Copy mẫu Callback cho B",
                                                        id="mr-rt-btn-copy-curl-b",
                                                        size="xs",
                                                        variant="default",
                                                        leftSection=DashIconify(icon="lucide:copy", width=13),
                                                    ),
                                                ],
                                                gap="xs",
                                            ),
                                        ],
                                        justify="space-between",
                                        align="center",
                                        mb="xs",
                                    ),
                                    html.Div(
                                        id="mr-rt-static-flow-slot",
                                        children=render_static_route_flow(
                                            initial_route_detail if initial_route_detail.get("id") else None
                                        ),
                                    ),
                                    html.Pre(
                                        id="mr-rt-curl-preview",
                                        className="mr-code-box",
                                        children=_build_curl_preview_text(initial_route_detail, kind="a"),
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    # --- Tab 3: Giám sát Heartbeat ---
    mock_toggle_is_down = mock_b_mode == "DOWN"
    tab3_panel = dmc.TabsPanel(
        value="health",
        className="mr-tab-panel",
        children=[
            html.Div(
                id="mr-hlth-kpi-row",
                className="mr-kpi-row",
                children=_render_kpi_cards(health_overview),
            ),
            html.Div(
                className="mr-command-bar",
                children=[
                    dmc.Group(
                        [
                            dmc.Select(
                                id="mr-hlth-filter-status",
                                label="Trạng thái sức khỏe",
                                placeholder="Tất cả trạng thái",
                                data=HEALTH_STATUS_FILTER_OPTIONS,
                                value="",
                                clearable=True,
                                size="xs",
                                w=190,
                            ),
                            dmc.Group(
                                [
                                    html.Span(
                                        id="mr-hlth-mock-badge",
                                        children=_render_mock_b_badge(mock_b_mode, mock_b_enabled),
                                    ),
                                    dmc.Button(
                                        "Ping tất cả ngay",
                                        id="mr-hlth-btn-ping-all",
                                        size="xs",
                                        color="primary",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:activity", width=13),
                                        disabled=not can_operate,
                                    ),
                                    dmc.Button(
                                        "Khôi phục Mock B UP" if mock_toggle_is_down else "Giả lập Mock B DOWN",
                                        id="mr-hlth-btn-toggle-mock-down",
                                        size="xs",
                                        color="ok" if mock_toggle_is_down else "warn",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:wifi-off", width=13),
                                        disabled=not (can_operate and mock_b_enabled),
                                    ),
                                ],
                                gap="xs",
                                align="center",
                            ),
                        ],
                        justify="space-between",
                        align="end",
                        wrap="wrap",
                        gap="xs",
                    )
                ],
            ),
            html.Div(
                className="mr-pane",
                children=[
                    html.Div(
                        className="mr-grid-wrap",
                        children=[html.Div(id="mr-hlth-grid", className="mr-grid-host")],
                    )
                ],
            ),
        ],
    )

    # --- Modals (CAND-UI-004: tuyệt đối không dùng ID kết thúc bằng -body) ---
    mock_modal = dmc.Modal(
        id="mr-mock-modal",
        title="Chạy thử End-to-End (Mock System B)",
        opened=False,
        centered=True,
        size="lg",
        children=dmc.Stack(
            [
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.Select(
                            id="mr-mock-route-select",
                            label="Tuyến kiểm thử",
                            placeholder="Chọn tuyến trung chuyển",
                            data=mock_route_opts,
                            value=mock_route_default,
                            searchable=True,
                            allowDeselect=False,
                            size="xs",
                        ),
                        dmc.Select(
                            id="mr-mock-scenario",
                            label="Kịch bản Mock B",
                            data=MOCK_SCENARIO_OPTIONS,
                            value="SUCCESS",
                            allowDeselect=False,
                            size="xs",
                        ),
                    ],
                ),
                dmc.Grid(
                    gutter="xs",
                    align="flex-start",
                    children=[
                        dmc.GridCol(
                            span=6,
                            children=dmc.NumberInput(
                                id="mr-mock-delay-ms",
                                label="Độ trễ Callback (ms)",
                                value=300,
                                min=0,
                                max=15000,
                                step=100,
                                size="xs",
                            ),
                        ),
                        dmc.GridCol(
                            span=6,
                            children=html.Div(
                                className="rh-inline-switch-cell",
                                children=[
                                    dmc.Switch(
                                        id="mr-mock-fail-a",
                                        label="Giả lập Push A lỗi 500",
                                        checked=False,
                                        size="xs",
                                    )
                                ],
                            ),
                        ),
                    ],
                ),
                dmc.Textarea(
                    id="mr-mock-payload",
                    label="Dữ liệu JSON gửi từ A",
                    value=DEFAULT_MOCK_PAYLOAD_JSON,
                    minRows=5,
                    maxRows=10,
                    size="xs",
                    className="mr-mono",
                ),
                html.Div(id="mr-mock-feedback"),
                dmc.Group(
                    [
                        dmc.Button("Đóng", id="mr-mock-btn-close", size="xs", variant="subtle", color="gray"),
                        dmc.Button(
                            "Gửi thử",
                            id="mr-mock-btn-submit",
                            size="xs",
                            color="primary",
                            leftSection=DashIconify(icon="lucide:send", width=13),
                            disabled=not (can_operate and mock_b_enabled),
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                ),
            ],
            gap="sm",
        ),
    )

    delete_route_modal = dmc.Modal(
        id="mr-rt-delete-modal",
        title="Xác nhận xóa tuyến kết nối",
        opened=False,
        centered=True,
        size="sm",
        children=dmc.Stack(
            [
                dmc.Text(id="mr-rt-delete-summary", size="sm"),
                dmc.Group(
                    [
                        dmc.Button("Hủy", id="mr-rt-delete-cancel", size="xs", variant="subtle", color="gray"),
                        dmc.Button("Xóa tuyến", id="mr-rt-delete-confirm", size="xs", color="crit"),
                    ],
                    justify="flex-end",
                    gap="xs",
                ),
            ],
            gap="md",
        ),
    )

    secret_modal = dmc.Modal(
        id="mr-secret-modal",
        title="Khóa bí mật hiển thị một lần",
        opened=False,
        centered=True,
        size="md",
        withCloseButton=False,
        closeOnEscape=False,
        closeOnClickOutside=False,
        children=dmc.Stack(
            [
                dmc.Text(
                    id="mr-secret-desc",
                    size="xs",
                    c="dimmed",
                    children="Hãy sao chép và lưu khóa này ngay. Hệ thống chỉ hiển thị duy nhất một lần.",
                ),
                html.Pre(id="mr-secret-display", className="mr-code-box", children=""),
                dmc.Group(
                    [
                        dmc.Button(
                            "Sao chép khóa",
                            id="mr-secret-btn-copy",
                            size="xs",
                            variant="default",
                            leftSection=DashIconify(icon="lucide:copy", width=13),
                        ),
                        dmc.Button(
                            "Đã lưu và đóng",
                            id="mr-secret-btn-close",
                            size="xs",
                            color="primary",
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                ),
            ],
            gap="sm",
        ),
    )

    modals_list: list[Any] = [
        mock_modal,
        delete_route_modal,
        secret_modal,
        *saved_view_modals("mr-msg", noun="View"),
    ]
    if can_purge:
        modals_list.append(
            dmc.Modal(
                id="mr-purge-modal",
                title="Xóa chủ động dữ liệu payload cũ",
                opened=False,
                centered=True,
                size="sm",
                children=dmc.Stack(
                    [
                        dmc.Text(
                            "Dữ liệu payload vượt số ngày chỉ định sẽ bị xóa khỏi CSDL và thư mục lưu trữ tạm. "
                            "Mọi lần xóa được ghi nhận vào nhật ký kiểm toán.",
                            size="xs",
                            c="dimmed",
                        ),
                        dmc.NumberInput(
                            id="mr-purge-days",
                            label="Xóa payload cũ hơn (ngày)",
                            value=30,
                            min=0,
                            max=3650,
                            size="xs",
                        ),
                        dmc.TextInput(
                            id="mr-purge-confirm-text",
                            label="Xác nhận thao tác",
                            placeholder="Nhập XOA PAYLOAD để xác nhận",
                            value="",
                            size="xs",
                        ),
                        html.Div(id="mr-purge-feedback"),
                        dmc.Group(
                            [
                                dmc.Button("Hủy", id="mr-purge-btn-cancel", size="xs", variant="subtle", color="gray"),
                                dmc.Button("Xóa payload", id="mr-purge-btn-confirm", size="xs", color="crit"),
                            ],
                            justify="flex-end",
                            gap="xs",
                        ),
                    ],
                    gap="sm",
                ),
            )
        )

    return html.Div(
        className="mr-page-root",
        children=[
            dmc.NotificationContainer(id="mr-toast-slot", position="top-right", zIndex=9999),
            dcc.Store(id="mr-perms-store", data=perms),
            dcc.Store(
                id="mr-msg-grid-store",
                data={"rows": msg_rows, "can_operate": can_operate, "selected_id": initial_msg_id},
            ),
            dcc.Store(id="mr-msg-row-action-trigger", data=None),
            dcc.Store(id="mr-selected-msg-store", data=initial_msg_id),
            dcc.Store(id="mr-msg-detail-store", data=initial_msg_detail),
            dcc.Store(id="mr-selected-step-store", data="A_IN"),
            dcc.Store(
                id="mr-rt-grid-store",
                data={"rows": route_rows, "can_edit": can_edit, "selected_id": initial_route_id},
            ),
            dcc.Store(id="mr-rt-row-action-trigger", data=None),
            dcc.Store(id="mr-selected-rt-store", data=initial_route_id),
            dcc.Store(id="mr-rt-detail-store", data=initial_route_detail),
            dcc.Store(
                id="mr-rt-lock-state-store",
                data={
                    "is_persisted": rt_lock["is_persisted"],
                    "is_active": rt_lock["is_active"],
                    "can_edit": can_edit,
                },
            ),
            dcc.Store(id="mr-rt-delete-target-store", data=None),
            dcc.Store(
                id="mr-hlth-grid-store",
                data={"rows": health_rows, "can_operate": can_operate},
            ),
            dcc.Store(id="mr-hlth-row-action-trigger", data=None),
            dcc.Store(id="mr-mock-b-mode-store", data=mock_b_mode),
            dcc.Store(id="mr-refresh-tick-store", data=0),
            dcc.Store(id="mr-copy-payload-store", data=None),
            dcc.Interval(
                id="mr-auto-poll",
                interval=1500,
                n_intervals=0,
                max_intervals=12,
                disabled=True,
            ),
            html.Div(id="mr-clientside-sink", style={"display": "none"}),
            html.Div(id="mr-copy-sink", style={"display": "none"}),
            header,
            dmc.Tabs(
                id="mr-main-tabs",
                value="monitor",
                className="mr-tabs-root",
                children=[
                    dmc.TabsList(
                        className="mr-tabs-list",
                        children=[
                            dmc.TabsTab(
                                "Theo dõi & Workflow",
                                value="monitor",
                                leftSection=DashIconify(icon="lucide:workflow", width=14),
                            ),
                            dmc.TabsTab(
                                "Tuyến kết nối & Luồng mẫu",
                                value="routes",
                                leftSection=DashIconify(icon="lucide:git-branch", width=14),
                            ),
                            dmc.TabsTab(
                                "Giám sát Heartbeat",
                                value="health",
                                leftSection=DashIconify(icon="lucide:heart-pulse", width=14),
                            ),
                        ],
                    ),
                    tab1_panel,
                    tab2_panel,
                    tab3_panel,
                ],
            ),
            *modals_list,
        ],
    )


# ---------------------------------------------------------------------------
# Clientside Callbacks: Tabulator Mount / Redraw & Clipboard Copy
# ---------------------------------------------------------------------------

clientside_callback(
    """
    function(msgPayload, rtPayload, hlthPayload, activeTab) {
        function syncAll() {
            if (window.messageRelayMessagesCtrl && msgPayload && Array.isArray(msgPayload.rows)) {
                window.messageRelayMessagesCtrl.mountOrUpdate(msgPayload);
            }
            if (window.messageRelayRoutesCtrl && rtPayload && Array.isArray(rtPayload.rows)) {
                window.messageRelayRoutesCtrl.mountOrUpdate(rtPayload);
            }
            if (window.messageRelayHealthCtrl && hlthPayload && Array.isArray(hlthPayload.rows)) {
                window.messageRelayHealthCtrl.mountOrUpdate(hlthPayload);
            }
            setTimeout(function() {
                if (activeTab === "monitor" && window.messageRelayMessagesCtrl) {
                    window.messageRelayMessagesCtrl.redraw();
                } else if (activeTab === "routes" && window.messageRelayRoutesCtrl) {
                    window.messageRelayRoutesCtrl.redraw();
                } else if (activeTab === "health" && window.messageRelayHealthCtrl) {
                    window.messageRelayHealthCtrl.redraw();
                }
            }, 60);
        }
        if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
            window.reconLazy.ensureTabulator().then(syncAll).catch(function() { syncAll(); });
        } else {
            setTimeout(syncAll, 20);
        }
        return "";
    }
    """,
    Output("mr-clientside-sink", "children"),
    Input("mr-msg-grid-store", "data"),
    Input("mr-rt-grid-store", "data"),
    Input("mr-hlth-grid-store", "data"),
    Input("mr-main-tabs", "value"),
)

clientside_callback(
    """
    function(payload) {
        if (payload && typeof payload.text === "string" && payload.text.length > 0) {
            if (typeof window.reconRelayCopyText === "function") {
                window.reconRelayCopyText(payload.text);
            }
        }
        return "";
    }
    """,
    Output("mr-copy-sink", "children"),
    Input("mr-copy-payload-store", "data"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) {
            return window.dash_clientside.no_update;
        }
        var el = document.getElementById("mr-secret-display");
        var secretText = (el && el.textContent ? el.textContent : "").trim();
        if (!secretText) {
            return window.dash_clientside.no_update;
        }
        if (typeof window.reconRelayCopyText === "function") {
            window.reconRelayCopyText(secretText);
        }
        return [{
            id: "notif-secret-copy-" + Date.now(),
            title: "Đã sao chép",
            message: "Đã sao chép khóa bí mật vào bộ nhớ tạm.",
            color: "teal",
            icon: {
                namespace: "dash_iconify",
                type: "DashIconify",
                props: { icon: "lucide:check", width: 18 }
            },
            action: "show",
            autoClose: 4000
        }];
    }
    """,
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-secret-btn-copy", "n_clicks"),
    prevent_initial_call=True,
)


# ---------------------------------------------------------------------------
# Tab 1 Callbacks: Lọc, Danh sách, Workflow, Step Inspector & Replay / Pull
# ---------------------------------------------------------------------------


@callback(
    Output("mr-filter-search", "value"),
    Output("mr-filter-route", "value"),
    Output("mr-filter-status", "value"),
    Output("mr-filter-from", "value"),
    Output("mr-filter-to", "value"),
    Input("mr-btn-clear-filters", "n_clicks"),
    prevent_initial_call=True,
)
def cb_clear_msg_filters(n_clicks: int | None) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 5
    return "", "", "", "", ""


@callback(
    Output("mr-msg-grid-store", "data"),
    Output("mr-selected-msg-store", "data", allow_duplicate=True),
    Output("mr-auto-poll", "disabled", allow_duplicate=True),
    Input("mr-filter-search", "value"),
    Input("mr-filter-route", "value"),
    Input("mr-filter-status", "value"),
    Input("mr-filter-from", "value"),
    Input("mr-filter-to", "value"),
    Input("mr-btn-refresh", "n_clicks"),
    Input("mr-refresh-tick-store", "data"),
    Input("mr-auto-poll", "n_intervals"),
    State("mr-selected-msg-store", "data"),
    State("mr-perms-store", "data"),
    State("mr-auto-poll", "disabled"),
    prevent_initial_call=True,
)
def cb_load_messages(
    search: str | None,
    route_id_raw: str | None,
    status: str | None,
    date_from: str | None,
    date_to: str | None,
    _refresh_clicks: int | None,
    _tick: int | None,
    poll_intervals: int | None,
    selected_msg_id: int | None,
    perms: Mapping[str, Any] | None,
    poll_disabled: bool | None,
) -> tuple[Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update

    route_id: int | None = None
    if route_id_raw and str(route_id_raw).strip().isdigit():
        route_id = int(str(route_id_raw).strip())

    res = list_relay_messages(
        ctx,
        route_id=route_id,
        status=str(status or "").strip() or None,
        search=str(search or ""),
        date_from=str(date_from or "").strip() or None,
        date_to=str(date_to or "").strip() or None,
        limit=200,
    )
    if not res.ok:
        return no_update, no_update, no_update

    items = list(res.data or []) if isinstance(res.data, list) else []
    rows = _normalize_msg_grid_rows(items)
    row_ids = [r["id"] for r in rows]

    next_selected = selected_msg_id if selected_msg_id in row_ids else (row_ids[0] if row_ids else None)
    sel_out: Any = no_update if next_selected == selected_msg_id else next_selected

    can_operate = bool((perms or {}).get("can_operate", False))
    grid_payload = {"rows": rows, "can_operate": can_operate, "selected_id": next_selected}

    next_poll_disabled: Any = no_update
    if dash_ctx.triggered_id == "mr-auto-poll" and not poll_disabled:
        selected_row = next((r for r in rows if r["id"] == next_selected), None)
        sel_status = str((selected_row or {}).get("overall_status") or "").upper()
        if (poll_intervals or 0) >= 10 or sel_status in _TERMINAL_OVERALL_STATUSES:
            next_poll_disabled = True

    return grid_payload, sel_out, next_poll_disabled


@callback(
    Output("mr-selected-msg-store", "data", allow_duplicate=True),
    Output("mr-refresh-tick-store", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-msg-row-action-trigger", "data"),
    State("mr-selected-msg-store", "data"),
    State("mr-refresh-tick-store", "data"),
    prevent_initial_call=True,
)
def cb_msg_row_action(
    trigger: Mapping[str, Any] | None,
    current_selected_id: int | None,
    current_tick: int | None,
) -> tuple[Any, Any, Any]:
    if not isinstance(trigger, Mapping):
        return no_update, no_update, no_update
    action = str(trigger.get("action") or "").strip().lower()
    raw_id = trigger.get("id")
    if raw_id is None or raw_id == "":
        return no_update, no_update, no_update
    try:
        msg_id = int(raw_id)
    except (TypeError, ValueError):
        return no_update, no_update, no_update

    if action == "select_row":
        if current_selected_id == msg_id:
            return no_update, no_update, no_update
        return msg_id, no_update, no_update

    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update

    if action in ("replay_b", "replay_a"):
        stage: Literal["TO_B", "TO_A"] = "TO_B" if action == "replay_b" else "TO_A"
        res = replay_relay_message(ctx, msg_id, stage)
        if not res.ok:
            return no_update, no_update, [toast_error(_format_service_error(res, "Không thể phát lại thông điệp."))]
        label = "Gửi lại sang Hệ thống B" if stage == "TO_B" else "Đẩy lại kết quả về Hệ thống A"
        return (
            msg_id if current_selected_id != msg_id else no_update,
            int(current_tick or 0) + 1,
            [toast_success(f"Đã đưa thông điệp vào hàng đợi: {label}.", title="Đã phát lại")],
        )

    return no_update, no_update, no_update


@callback(
    Output("mr-msg-detail-store", "data"),
    Output("mr-detail-title", "children"),
    Output("mr-wf-diagram-slot", "children"),
    Output("mr-step-inspector-slot", "children"),
    Output("mr-pull-preview-slot", "children"),
    Output("mr-btn-replay-b", "disabled"),
    Output("mr-btn-replay-a", "disabled"),
    Output("mr-btn-pull-as-a", "disabled"),
    Input("mr-selected-msg-store", "data"),
    Input("mr-refresh-tick-store", "data"),
    Input("mr-auto-poll", "n_intervals"),
    State("mr-selected-step-store", "data"),
    State("mr-step-detail-tabs", "value"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_load_msg_detail(
    selected_msg_id: int | None,
    _tick: int | None,
    _poll: int | None,
    selected_step: str | None,
    inspector_tab: str | None,
    _perms: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    clear_pull = trig == "mr-selected-msg-store"

    if selected_msg_id is None:
        return (
            None,
            _render_msg_detail_header(None),
            _render_wf_slot(None, "A_IN"),
            _render_step_inspector(None, "A_IN", inspector_tab),
            None,
            True,
            True,
            True,
        )

    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 8

    can_operate = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"))
    res = get_relay_message_detail(ctx, int(selected_msg_id))
    if not res.ok or not isinstance(res.data, Mapping):
        return (
            None,
            _render_msg_detail_header(None),
            alert_box(message=_format_service_error(res, "Không tải được chi tiết thông điệp."), tone="crit"),
            _render_step_inspector(None, "A_IN", inspector_tab),
            None if clear_pull else no_update,
            True,
            True,
            True,
        )

    detail = dict(res.data)
    step_key = str(selected_step or "A_IN").strip().upper() or "A_IN"
    return (
        detail,
        _render_msg_detail_header(detail),
        _render_wf_slot(detail, step_key),
        _render_step_inspector(detail, step_key, inspector_tab),
        None if clear_pull else no_update,
        not can_operate,
        (not can_operate) or (not _can_replay_to_a(detail)),
        not can_operate,
    )


@callback(
    Output("mr-selected-step-store", "data"),
    Output("mr-wf-diagram-slot", "children", allow_duplicate=True),
    Output("mr-step-inspector-slot", "children", allow_duplicate=True),
    Input({"type": "mr-wf-step-btn", "step_key": ALL}, "n_clicks"),
    State("mr-selected-step-store", "data"),
    State("mr-msg-detail-store", "data"),
    State("mr-step-detail-tabs", "value"),
    prevent_initial_call=True,
)
def cb_select_wf_step(
    _step_clicks: list[int | None] | None,
    current_step: str | None,
    detail: Mapping[str, Any] | None,
    inspector_tab: str | None,
) -> tuple[Any, Any, Any]:
    """Chọn một chặng trên sơ đồ Workflow (tuân thủ nghiêm ngặt UI-015)."""
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict):
        return no_update, no_update, no_update
    trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
    if not trig_val:
        return no_update, no_update, no_update

    new_step = str(trig.get("step_key") or "").strip().upper()
    if not new_step:
        return no_update, no_update, no_update

    cur_step = str(current_step or "").strip().upper()
    if new_step == cur_step:
        return no_update, no_update, no_update

    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return new_step, no_update, _render_step_inspector(None, new_step, inspector_tab)

    return (
        new_step,
        _render_wf_slot(detail, new_step),
        _render_step_inspector(detail, new_step, inspector_tab),
    )


@callback(
    Output("mr-step-inspector-slot", "children", allow_duplicate=True),
    Input("mr-step-detail-tabs", "value"),
    State("mr-msg-detail-store", "data"),
    State("mr-selected-step-store", "data"),
    prevent_initial_call=True,
)
def cb_switch_step_detail_tab(
    tab_val: str | None,
    detail: Mapping[str, Any] | None,
    selected_step: str | None,
) -> Any:
    return _render_step_inspector(detail, selected_step, tab_val)


@callback(
    Output("mr-pull-preview-slot", "children", allow_duplicate=True),
    Output("mr-refresh-tick-store", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-btn-replay-b", "n_clicks"),
    Input("mr-btn-replay-a", "n_clicks"),
    Input("mr-btn-pull-as-a", "n_clicks"),
    State("mr-selected-msg-store", "data"),
    State("mr-refresh-tick-store", "data"),
    prevent_initial_call=True,
)
def cb_msg_detail_actions(
    replay_b_clicks: int | None,
    replay_a_clicks: int | None,
    pull_clicks: int | None,
    selected_msg_id: int | None,
    current_tick: int | None,
) -> tuple[Any, Any, Any]:
    trig = dash_ctx.triggered_id
    if selected_msg_id is None or not trig:
        return no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update

    msg_id = int(selected_msg_id)
    next_tick = int(current_tick or 0) + 1

    if trig == "mr-btn-replay-b" and replay_b_clicks:
        res = replay_relay_message(ctx, msg_id, "TO_B")
        if not res.ok:
            return no_update, no_update, [toast_error(_format_service_error(res, "Không thể gửi lại sang B."))]
        return no_update, next_tick, [toast_success("Đã đưa thông điệp vào hàng đợi gửi lại sang B.", title="Đã phát lại")]

    if trig == "mr-btn-replay-a" and replay_a_clicks:
        res = replay_relay_message(ctx, msg_id, "TO_A")
        if not res.ok:
            return no_update, no_update, [toast_error(_format_service_error(res, "Không thể đẩy lại về A."))]
        return no_update, next_tick, [toast_success("Đã đưa thông điệp vào hàng đợi đẩy lại về A.", title="Đã phát lại")]

    if trig == "mr-btn-pull-as-a" and pull_clicks:
        res = pull_relay_message_as_a(ctx, msg_id)
        if not res.ok or not isinstance(res.data, Mapping):
            return no_update, no_update, [toast_error(_format_service_error(res, "Không thể gọi Pull như A."))]
        return (
            _render_pull_preview_card(res.data),
            next_tick,
            [toast_success("Đã gọi thử API Pull thành công và tăng bộ đếm tra cứu.", title="Pull như A")],
        )

    return no_update, no_update, no_update


# ---------------------------------------------------------------------------
# Tab 2 Callbacks: Quản trị Tuyến kết nối, Khóa SEC-001, Xoay khóa, Copy cURL
# ---------------------------------------------------------------------------


@callback(
    Output("mr-selected-rt-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-title", "children", allow_duplicate=True),
    Output("mr-rt-static-flow-slot", "children", allow_duplicate=True),
    Output("mr-rt-curl-preview", "children", allow_duplicate=True),
    Output("mr-rt-grid-store", "data", allow_duplicate=True),
    Output("mr-rt-delete-modal", "opened", allow_duplicate=True),
    Output("mr-rt-delete-summary", "children", allow_duplicate=True),
    Output("mr-rt-delete-target-store", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    *[
        Output(fid, "checked" if fid in ("mr-rt-a-push-enabled", "mr-rt-allow-private") else "value", allow_duplicate=True)
        for fid in _ROUTE_FORM_FIELD_IDS
    ],
    Input("mr-rt-btn-new", "n_clicks"),
    Input("mr-rt-row-action-trigger", "data"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_route_select_or_row_action(
    new_clicks: int | None,
    row_trigger: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    total_out = 10 + len(_ROUTE_FORM_FIELD_IDS)
    trig = dash_ctx.triggered_id
    can_edit = bool((perms or {}).get("can_edit", False))

    if trig == "mr-rt-btn-new":
        if not new_clicks or not can_edit:
            return (no_update,) * total_out
        blank = _blank_route_detail()
        return (
            None,
            blank,
            _render_route_detail_header(blank),
            render_static_route_flow(None),
            _build_curl_preview_text(blank),
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            *_extract_route_form_values(blank),
        )

    if trig != "mr-rt-row-action-trigger" or not isinstance(row_trigger, Mapping):
        return (no_update,) * total_out

    action = str(row_trigger.get("action") or "").strip().lower()
    raw_id = row_trigger.get("id")
    if raw_id is None or raw_id == "":
        return (no_update,) * total_out
    try:
        route_id = int(raw_id)
    except (TypeError, ValueError):
        return (no_update,) * total_out

    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * total_out

    if action == "select_route":
        res = get_relay_route(ctx, route_id)
        if not res.ok or not isinstance(res.data, Mapping):
            out: list[Any] = [no_update] * total_out
            out[9] = [toast_error(_format_service_error(res, "Không tải được chi tiết tuyến."))]
            return tuple(out)
        detail = _strip_route_secrets(res.data) or _blank_route_detail()
        return (
            route_id,
            detail,
            _render_route_detail_header(detail),
            render_static_route_flow(detail),
            _build_curl_preview_text(detail, kind="a"),
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            *_extract_route_form_values(detail),
        )

    if action == "toggle_active":
        cur_res = get_relay_route(ctx, route_id)
        if not cur_res.ok or not isinstance(cur_res.data, Mapping):
            out = [no_update] * total_out
            out[9] = [toast_error(_format_service_error(cur_res, "Không tải được thông tin tuyến."))]
            return tuple(out)
        cur_active = bool(cur_res.data.get("is_active", False))
        cur_ver = int(cur_res.data.get("row_version") or 1)
        tog_res = set_relay_route_active(ctx, route_id, not cur_active, expected_row_version=cur_ver)
        if not tog_res.ok or not isinstance(tog_res.data, Mapping):
            out = [no_update] * total_out
            out[9] = [toast_error(_format_service_error(tog_res, "Không thể đổi trạng thái tuyến."))]
            return tuple(out)
        detail = _strip_route_secrets(tog_res.data) or _blank_route_detail()
        list_res = list_relay_routes(ctx)
        r_rows = _normalize_route_grid_rows(list_res.data if list_res.ok and isinstance(list_res.data, list) else [])
        verb = "Đã bật tuyến" if detail.get("is_active") else "Đã khóa tuyến"
        return (
            route_id,
            detail,
            _render_route_detail_header(detail),
            render_static_route_flow(detail),
            _build_curl_preview_text(detail, kind="a"),
            {"rows": r_rows, "can_edit": can_edit, "selected_id": route_id},
            no_update,
            no_update,
            no_update,
            [toast_success(f"{verb} {detail.get('code', '')}.")],
            *_extract_route_form_values(detail),
        )

    if action == "delete_route":
        cur_res = get_relay_route(ctx, route_id)
        if not cur_res.ok or not isinstance(cur_res.data, Mapping):
            out = [no_update] * total_out
            out[9] = [toast_error(_format_service_error(cur_res, "Không tải được thông tin tuyến."))]
            return tuple(out)
        if bool(cur_res.data.get("is_active", False)):
            out = [no_update] * total_out
            out[9] = [toast_warning("Tuyến đang bật, vui lòng khóa tuyến trước khi xóa.")]
            return tuple(out)
        code = str(cur_res.data.get("code") or "")
        name = str(cur_res.data.get("name") or "")
        out = [no_update] * total_out
        out[6] = True
        out[7] = f"Xác nhận xóa tuyến {code} — {name}. Thao tác này không thể hoàn tác."
        out[8] = route_id
        return tuple(out)

    return (no_update,) * total_out


@callback(
    Output("mr-rt-lock-state-store", "data"),
    Output("mr-rt-btn-save", "disabled"),
    Output("mr-rt-btn-toggle-active", "disabled"),
    Output("mr-rt-btn-toggle-active", "children"),
    Output("mr-rt-btn-toggle-active", "color"),
    Output("mr-rt-btn-rotate-secret", "disabled"),
    Output("mr-rt-btn-delete", "disabled"),
    *[Output(fid, "disabled") for fid in _ROUTE_FORM_FIELD_IDS],
    Input("mr-rt-detail-store", "data"),
    State("mr-perms-store", "data"),
    State("mr-rt-lock-state-store", "data"),
    prevent_initial_call=True,
)
def cb_sync_route_lock_states(
    detail: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    prev_lock_state: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    """Đồng bộ trạng thái khóa SEC-001 cho form tuyến và nút toolbar (có ngắn mạch prev_locked theo UI-015)."""
    total_out = 7 + len(_ROUTE_FORM_FIELD_IDS)
    can_edit = bool((perms or {}).get("can_edit", False))
    flags = compute_route_lock_flags(detail, can_edit=can_edit)
    next_state = {
        "is_persisted": flags["is_persisted"],
        "is_active": flags["is_active"],
        "can_edit": can_edit,
    }
    if isinstance(prev_lock_state, Mapping) and dict(prev_lock_state) == next_state:
        return (no_update,) * total_out

    field_disabled = [
        flags["code_disabled"] if fid == "mr-rt-code" else flags["form_locked"]
        for fid in _ROUTE_FORM_FIELD_IDS
    ]
    return (
        next_state,
        flags["save_disabled"],
        flags["toggle_disabled"],
        flags["toggle_label"],
        flags["toggle_color"],
        flags["rotate_disabled"],
        flags["delete_disabled"],
        *field_disabled,
    )


@callback(
    Output("mr-selected-rt-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-title", "children", allow_duplicate=True),
    Output("mr-rt-static-flow-slot", "children", allow_duplicate=True),
    Output("mr-rt-curl-preview", "children", allow_duplicate=True),
    Output("mr-rt-grid-store", "data", allow_duplicate=True),
    Output("mr-filter-route", "data", allow_duplicate=True),
    Output("mr-secret-modal", "opened", allow_duplicate=True),
    Output("mr-secret-display", "children", allow_duplicate=True),
    Output("mr-secret-desc", "children", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-rt-btn-save", "n_clicks"),
    Input("mr-rt-btn-toggle-active", "n_clicks"),
    Input("mr-rt-btn-rotate-secret", "n_clicks"),
    State("mr-selected-rt-store", "data"),
    State("mr-rt-detail-store", "data"),
    State("mr-perms-store", "data"),
    *[
        State(fid, "checked" if fid in ("mr-rt-a-push-enabled", "mr-rt-allow-private") else "value")
        for fid in _ROUTE_FORM_FIELD_IDS
    ],
    prevent_initial_call=True,
)
def cb_route_save_and_lifecycle(
    save_clicks: int | None,
    toggle_clicks: int | None,
    rotate_clicks: int | None,
    selected_rt_id: int | None,
    current_detail: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    *form_vals: Any,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * 11

    can_edit = bool((perms or {}).get("can_edit", False))

    if trig == "mr-rt-btn-save" and save_clicks:
        (
            code,
            name,
            desc,
            a_auth_mode,
            b_method,
            b_url,
            b_auth_type,
            b_timeout,
            a_cb_url,
            a_push_en,
            allow_priv,
            embed_mode,
            cb_url_key,
            cb_tok_key,
            corr_key,
            ack_path,
            late_policy,
            a2b_mode,
            a2b_tpl,
            b2a_mode,
            b2a_tpl,
            wait_timeout,
            max_retries,
            a_health_url,
            b_health_url,
            hb_interval,
            cb_thresh,
            cb_open_sec,
            retention_days,
        ) = form_vals

        common_payload: dict[str, Any] = {
            "name": str(name or "").strip(),
            "description": str(desc or "").strip() or None,
            "a_auth_mode": str(a_auth_mode or "HMAC_SHA256"),
            "b_http_method": str(b_method or "POST"),
            "b_target_url": str(b_url or "").strip(),
            "b_auth_type": str(b_auth_type or "NONE"),
            "b_timeout_sec": _int_or_default(b_timeout, 15),
            "a_callback_url": str(a_cb_url or "").strip() or None,
            "a_push_enabled": bool(a_push_en),
            "allow_private_net": bool(allow_priv),
            "b_callback_embed_mode": str(embed_mode or "JSON_BODY"),
            "b_callback_url_key": str(cb_url_key or "callback.url").strip(),
            "b_callback_token_key": str(cb_tok_key or "callback.token").strip(),
            "b_correlation_key": str(corr_key or "callback.correlation_id").strip(),
            "b_ack_ref_path": str(ack_path or "").strip() or None,
            "b_late_callback_policy": str(late_policy or "ACCEPT_AND_DELIVER"),
            "a_to_b_payload_mode": str(a2b_mode or "PASSTHROUGH"),
            "a_to_b_payload_tpl": str(a2b_tpl or "").strip() or None,
            "b_to_a_payload_mode": str(b2a_mode or "PASSTHROUGH"),
            "b_to_a_payload_tpl": str(b2a_tpl or "").strip() or None,
            "b_wait_timeout_sec": _int_or_default(wait_timeout, 300),
            "max_retries": _int_or_default(max_retries, 5),
            "a_health_url": str(a_health_url or "").strip() or None,
            "b_health_url": str(b_health_url or "").strip() or None,
            "hb_interval_sec": _int_or_default(hb_interval, 60),
            "cb_fail_threshold": _int_or_default(cb_thresh, 3),
            "cb_open_seconds": _int_or_default(cb_open_sec, 60),
            "retention_warn_days": _int_or_default(retention_days, 30),
        }

        secret_opened: Any = no_update
        secret_text: Any = no_update
        secret_desc: Any = no_update

        if selected_rt_id is None:
            create_payload = {
                "code": str(code or "").strip(),
                "is_active": False,
                **common_payload,
            }
            res = create_relay_route(ctx, create_payload)
            if not res.ok or not isinstance(res.data, Mapping):
                out_err: list[Any] = [no_update] * 11
                out_err[10] = [toast_error(_format_service_error(res, "Không thể tạo tuyến mới."))]
                return tuple(out_err)
            raw_created = dict(res.data)
            plain_a = raw_created.get("plain_a_secret")
            plain_cb = raw_created.get("plain_b_callback_secret")
            if plain_a or plain_cb:
                lines: list[str] = []
                if plain_a:
                    lines.append(f"A_SECRET={plain_a}")
                if plain_cb:
                    lines.append(f"B_CALLBACK_SECRET={plain_cb}")
                secret_opened = True
                secret_text = "\n".join(lines)
                secret_desc = (
                    f"Khóa bí mật vừa khởi tạo cho tuyến {raw_created.get('code', '')}. "
                    "Vui lòng lưu lại ngay trước khi đóng hộp thoại."
                )
            detail = _strip_route_secrets(raw_created) or _blank_route_detail()
            saved_id = int(detail["id"])
            toast_msg = f"Đã tạo tuyến {detail.get('code', '')} thành công."
        else:
            upd_payload = {
                "expected_row_version": int((current_detail or {}).get("row_version") or 1),
                **common_payload,
            }
            res = update_relay_route(ctx, int(selected_rt_id), upd_payload)
            if not res.ok or not isinstance(res.data, Mapping):
                out_err = [no_update] * 11
                out_err[10] = [toast_error(_format_service_error(res, "Không thể lưu cấu hình tuyến."))]
                return tuple(out_err)
            detail = _strip_route_secrets(res.data) or _blank_route_detail()
            saved_id = int(detail["id"])
            toast_msg = f"Đã lưu cấu hình tuyến {detail.get('code', '')}."

        list_res = list_relay_routes(ctx)
        routes_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        return (
            saved_id,
            detail,
            _render_route_detail_header(detail),
            render_static_route_flow(detail),
            _build_curl_preview_text(detail, kind="a"),
            {"rows": _normalize_route_grid_rows(routes_raw), "can_edit": can_edit, "selected_id": saved_id},
            _build_route_filter_options(routes_raw),
            secret_opened,
            secret_text,
            secret_desc,
            [toast_success(toast_msg)],
        )

    if trig == "mr-rt-btn-toggle-active" and toggle_clicks and selected_rt_id is not None:
        cur_active = bool((current_detail or {}).get("is_active", False))
        cur_ver = int((current_detail or {}).get("row_version") or 1)
        res = set_relay_route_active(ctx, int(selected_rt_id), not cur_active, expected_row_version=cur_ver)
        if not res.ok or not isinstance(res.data, Mapping):
            out_err = [no_update] * 11
            out_err[10] = [toast_error(_format_service_error(res, "Không thể đổi trạng thái tuyến."))]
            return tuple(out_err)
        detail = _strip_route_secrets(res.data) or _blank_route_detail()
        list_res = list_relay_routes(ctx)
        routes_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        verb = "Đã bật tuyến" if detail.get("is_active") else "Đã khóa tuyến"
        return (
            int(selected_rt_id),
            detail,
            _render_route_detail_header(detail),
            render_static_route_flow(detail),
            _build_curl_preview_text(detail, kind="a"),
            {"rows": _normalize_route_grid_rows(routes_raw), "can_edit": can_edit, "selected_id": int(selected_rt_id)},
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_success(f"{verb} {detail.get('code', '')}.")],
        )

    if trig == "mr-rt-btn-rotate-secret" and rotate_clicks and selected_rt_id is not None:
        res = rotate_relay_route_secret(ctx, int(selected_rt_id), "A_IN")
        if not res.ok or not isinstance(res.data, Mapping):
            out_err = [no_update] * 11
            out_err[10] = [toast_error(_format_service_error(res, "Không thể xoay khóa bí mật."))]
            return tuple(out_err)
        plain_secret = str(res.data.get("plain_secret") or "")
        r_code = str(res.data.get("code") or "")
        refreshed_res = get_relay_route(ctx, int(selected_rt_id))
        refreshed_detail: Any = (
            _strip_route_secrets(refreshed_res.data)
            if refreshed_res.ok and isinstance(refreshed_res.data, Mapping)
            else no_update
        )
        return (
            no_update,
            refreshed_detail,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            True,
            f"A_SECRET={plain_secret}",
            f"Khóa bí mật đầu vào A mới cho tuyến {r_code}. Khóa cũ không còn hiệu lực.",
            [toast_success(f"Đã xoay khóa bí mật tuyến {r_code}.", title="Xoay khóa thành công")],
        )

    return (no_update,) * 11


@callback(
    Output("mr-rt-delete-modal", "opened", allow_duplicate=True),
    Output("mr-rt-delete-summary", "children", allow_duplicate=True),
    Output("mr-rt-delete-target-store", "data", allow_duplicate=True),
    Output("mr-selected-rt-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-store", "data", allow_duplicate=True),
    Output("mr-rt-detail-title", "children", allow_duplicate=True),
    Output("mr-rt-static-flow-slot", "children", allow_duplicate=True),
    Output("mr-rt-curl-preview", "children", allow_duplicate=True),
    Output("mr-rt-grid-store", "data", allow_duplicate=True),
    Output("mr-filter-route", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    *[
        Output(fid, "checked" if fid in ("mr-rt-a-push-enabled", "mr-rt-allow-private") else "value", allow_duplicate=True)
        for fid in _ROUTE_FORM_FIELD_IDS
    ],
    Input("mr-rt-btn-delete", "n_clicks"),
    Input("mr-rt-delete-cancel", "n_clicks"),
    Input("mr-rt-delete-confirm", "n_clicks"),
    State("mr-selected-rt-store", "data"),
    State("mr-rt-detail-store", "data"),
    State("mr-rt-delete-target-store", "data"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_route_delete_modal(
    open_clicks: int | None,
    cancel_clicks: int | None,
    confirm_clicks: int | None,
    selected_rt_id: int | None,
    current_detail: Mapping[str, Any] | None,
    target_id: int | None,
    perms: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    total_out = 11 + len(_ROUTE_FORM_FIELD_IDS)
    trig = dash_ctx.triggered_id
    can_edit = bool((perms or {}).get("can_edit", False))

    if trig == "mr-rt-delete-cancel" and cancel_clicks:
        out: list[Any] = [no_update] * total_out
        out[0] = False
        out[2] = None
        return tuple(out)

    if trig == "mr-rt-btn-delete" and open_clicks:
        if selected_rt_id is None or not can_edit:
            return (no_update,) * total_out
        if bool((current_detail or {}).get("is_active", False)):
            out = [no_update] * total_out
            out[10] = [toast_warning("Tuyến đang bật, vui lòng khóa tuyến trước khi xóa.")]
            return tuple(out)
        code = str((current_detail or {}).get("code") or "")
        name = str((current_detail or {}).get("name") or "")
        out = [no_update] * total_out
        out[0] = True
        out[1] = f"Xác nhận xóa tuyến {code} — {name}. Thao tác này không thể hoàn tác."
        out[2] = int(selected_rt_id)
        return tuple(out)

    if trig == "mr-rt-delete-confirm" and confirm_clicks and target_id is not None:
        ctx = get_current_ctx()
        if ctx is None:
            return (no_update,) * total_out
        res = delete_relay_route(ctx, int(target_id))
        if not res.ok:
            out = [no_update] * total_out
            out[0] = False
            out[2] = None
            out[10] = [toast_error(_format_service_error(res, "Không thể xóa tuyến."))]
            return tuple(out)

        list_res = list_relay_routes(ctx)
        routes_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        next_id: int | None = int(routes_raw[0]["id"]) if routes_raw else None
        next_detail = _blank_route_detail()
        if next_id is not None:
            nd_res = get_relay_route(ctx, next_id)
            if nd_res.ok and isinstance(nd_res.data, Mapping):
                next_detail = _strip_route_secrets(nd_res.data) or _blank_route_detail()
        return (
            False,
            "",
            None,
            next_id,
            next_detail,
            _render_route_detail_header(next_detail),
            render_static_route_flow(next_detail if next_detail.get("id") else None),
            _build_curl_preview_text(next_detail, kind="a"),
            {"rows": _normalize_route_grid_rows(routes_raw), "can_edit": can_edit, "selected_id": next_id},
            _build_route_filter_options(routes_raw),
            [toast_success("Đã xóa tuyến trung chuyển thành công.")],
            *_extract_route_form_values(next_detail),
        )

    return (no_update,) * total_out


@callback(
    Output("mr-rt-grid-store", "data", allow_duplicate=True),
    Output("mr-filter-route", "data", allow_duplicate=True),
    Input("mr-btn-refresh", "n_clicks"),
    State("mr-selected-rt-store", "data"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_refresh_routes_grid(
    n_clicks: int | None,
    selected_rt_id: int | None,
    perms: Mapping[str, Any] | None,
) -> tuple[Any, Any]:
    if not n_clicks:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update
    list_res = list_relay_routes(ctx)
    if not list_res.ok or not isinstance(list_res.data, list):
        return no_update, no_update
    can_edit = bool((perms or {}).get("can_edit", False))
    return (
        {"rows": _normalize_route_grid_rows(list_res.data), "can_edit": can_edit, "selected_id": selected_rt_id},
        _build_route_filter_options(list_res.data),
    )


@callback(
    Output("mr-rt-static-flow-slot", "children", allow_duplicate=True),
    Input("mr-rt-code", "value"),
    Input("mr-rt-a-auth-mode", "value"),
    Input("mr-rt-b-method", "value"),
    Input("mr-rt-b-url", "value"),
    Input("mr-rt-b-auth-type", "value"),
    Input("mr-rt-embed-mode", "value"),
    Input("mr-rt-a-push-enabled", "checked"),
    Input("mr-rt-a-callback-url", "value"),
    Input("mr-rt-wait-timeout", "value"),
    Input("mr-rt-max-retries", "value"),
    State("mr-rt-detail-store", "data"),
    prevent_initial_call=True,
)
def cb_sync_static_route_flow(
    code: str | None,
    a_auth_mode: str | None,
    b_method: str | None,
    b_url: str | None,
    b_auth_type: str | None,
    embed_mode: str | None,
    a_push_enabled: bool | None,
    a_callback_url: str | None,
    wait_timeout: Any,
    max_retries: Any,
    detail: Mapping[str, Any] | None,
) -> Any:
    """Cập nhật tức thời sơ đồ luồng cấu hình tĩnh theo dữ liệu đang nhập trên form tuyến (TC-UI-07)."""
    if not str(code or "").strip() and not str(b_url or "").strip():
        return render_static_route_flow(None)
    preview = {
        "code": str(code or "<route_code>").strip() or "<route_code>",
        "is_active": bool((detail or {}).get("is_active", False)),
        "a_auth_mode": str(a_auth_mode or "HMAC_SHA256"),
        "b_http_method": str(b_method or "POST"),
        "b_target_url": str(b_url or "").strip(),
        "b_auth_type": str(b_auth_type or "NONE"),
        "b_callback_embed_mode": str(embed_mode or "JSON_BODY"),
        "b_wait_timeout_sec": _int_or_default(wait_timeout, 300),
        "a_push_enabled": bool(a_push_enabled),
        "a_callback_url": str(a_callback_url or "").strip() or None,
        "max_retries": _int_or_default(max_retries, 5),
    }
    return render_static_route_flow(preview)


@callback(
    Output("mr-copy-payload-store", "data", allow_duplicate=True),
    Output("mr-rt-curl-preview", "children", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-rt-btn-copy-curl-a", "n_clicks"),
    Input("mr-rt-btn-copy-curl-b", "n_clicks"),
    State("mr-rt-detail-store", "data"),
    prevent_initial_call=True,
)
def cb_copy_route_curl(
    clicks_a: int | None,
    clicks_b: int | None,
    detail: Mapping[str, Any] | None,
) -> tuple[Any, Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "mr-rt-btn-copy-curl-a" and clicks_a:
        text = _build_curl_preview_text(detail, kind="a")
        return (
            {"text": text, "ts": uuid.uuid4().hex},
            text,
            [toast_success("Đã sao chép lệnh cURL mẫu cho Hệ thống A.", title="Đã sao chép")],
        )
    if trig == "mr-rt-btn-copy-curl-b" and clicks_b:
        text = _build_curl_preview_text(detail, kind="b")
        return (
            {"text": text, "ts": uuid.uuid4().hex},
            text,
            [toast_success("Đã sao chép mẫu Callback cho Hệ thống B.", title="Đã sao chép")],
        )
    return no_update, no_update, no_update


@callback(
    Output("mr-secret-modal", "opened", allow_duplicate=True),
    Output("mr-secret-display", "children", allow_duplicate=True),
    Input("mr-secret-btn-close", "n_clicks"),
    prevent_initial_call=True,
)
def cb_secret_modal_actions(
    close_clicks: int | None,
) -> tuple[Any, Any]:
    if not close_clicks:
        return no_update, no_update
    return False, ""


# ---------------------------------------------------------------------------
# Tab 3 Callbacks: Giám sát Heartbeat, Ping & Giả lập Mock B DOWN/UP
# ---------------------------------------------------------------------------


@callback(
    Output("mr-hlth-kpi-row", "children"),
    Output("mr-hlth-grid-store", "data"),
    Output("mr-mock-b-mode-store", "data"),
    Output("mr-hlth-mock-badge", "children"),
    Output("mr-hlth-btn-toggle-mock-down", "children"),
    Output("mr-hlth-btn-toggle-mock-down", "color"),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-hlth-filter-status", "value"),
    Input("mr-hlth-btn-ping-all", "n_clicks"),
    Input("mr-hlth-row-action-trigger", "data"),
    Input("mr-hlth-btn-toggle-mock-down", "n_clicks"),
    Input("mr-btn-refresh", "n_clicks"),
    Input("mr-refresh-tick-store", "data"),
    State("mr-mock-b-mode-store", "data"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_health_tab(
    status_filter: str | None,
    ping_all_clicks: int | None,
    row_trigger: Mapping[str, Any] | None,
    toggle_mock_clicks: int | None,
    _refresh_clicks: int | None,
    _tick: int | None,
    current_mock_mode: str | None,
    perms: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 7

    trig = dash_ctx.triggered_id
    can_operate = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"))
    mock_b_enabled = bool(get_settings().RECON_RELAY_ENABLE_MOCK_B)
    next_mode = str(current_mock_mode or "UP").upper()
    toast_out: Any = no_update

    if trig == "mr-hlth-row-action-trigger" and isinstance(row_trigger, Mapping):
        if str(row_trigger.get("action") or "").lower() == "ping":
            payload = row_trigger.get("id")
            if isinstance(payload, Mapping) and payload.get("route_id") is not None:
                side_raw = str(payload.get("target_side") or "B").upper()
                side: Literal["A", "B"] = "A" if side_raw == "A" else "B"
                p_res = ping_relay_route_now(ctx, int(payload["route_id"]), side)
                if not p_res.ok:
                    toast_out = [toast_error(_format_service_error(p_res, "Không thể kiểm tra Heartbeat."))]
                else:
                    st_lbl = str((p_res.data or {}).get("health_status") or "UNKNOWN")
                    lat = (p_res.data or {}).get("latency_ms")
                    lat_txt = f" ({lat} ms)" if lat is not None else ""
                    toast_out = [toast_success(f"Kết quả Ping đầu {side}: {st_lbl}{lat_txt}.", title="Heartbeat")]

    elif trig == "mr-hlth-btn-ping-all" and ping_all_clicks:
        res_all = ping_all_relay_routes_now(ctx)
        if not res_all.ok:
            toast_out = [
                toast_error(_format_service_error(res_all, "Không thể kiểm tra Heartbeat cho toàn bộ tuyến."))
            ]
        else:
            probed_cnt = int((res_all.data or {}).get("probed") or 0)
            toast_out = [
                toast_success(f"Đã thực hiện kiểm tra Heartbeat cho {probed_cnt} đầu cuối.", title="Ping tất cả")
            ]

    elif trig == "mr-hlth-btn-toggle-mock-down" and toggle_mock_clicks:
        target_mode: Literal["UP", "DOWN"] = "UP" if next_mode == "DOWN" else "DOWN"
        res_mode = set_mock_b_health_mode_service(ctx, target_mode)
        if res_mode.ok:
            applied_mode = str((res_mode.data or {}).get("mode") or target_mode).upper()
            next_mode = applied_mode if applied_mode in ("UP", "DEGRADED", "DOWN") else target_mode
            # Chủ động ping tuyến Mock (nếu có) để cập nhật ngay bảng sức khỏe và Circuit Breaker
            r_list = list_relay_routes(ctx)
            if r_list.ok and isinstance(r_list.data, list):
                for r in r_list.data:
                    if bool(r.get("is_mock_route")) or str(r.get("code") or "") == "MOCK_DEMO_B":
                        ping_relay_route_now(ctx, int(r["id"]), "B")
            toast_out = [
                toast_success(
                    f"Đã chuyển Mock System B sang trạng thái {next_mode}.",
                    title="Mock System B",
                )
            ]
        else:
            toast_out = [
                toast_error(_format_service_error(res_mode, "Không thể chuyển trạng thái Mock System B."))
            ]

    ov_res = get_relay_health_overview(ctx)
    overview = dict(ov_res.data) if ov_res.ok and isinstance(ov_res.data, Mapping) else {}
    rows = _flatten_health_rows(overview, status_filter=str(status_filter or ""))
    is_down = next_mode == "DOWN"

    return (
        _render_kpi_cards(overview),
        {"rows": rows, "can_operate": can_operate},
        next_mode,
        _render_mock_b_badge(next_mode, mock_b_enabled),
        "Khôi phục Mock B UP" if is_down else "Giả lập Mock B DOWN",
        "ok" if is_down else "warn",
        toast_out,
    )


# ---------------------------------------------------------------------------
# Modal Callbacks: Chạy thử Mock System B & Xóa chủ động Payload cũ
# ---------------------------------------------------------------------------


@callback(
    Output("mr-mock-modal", "opened"),
    Output("mr-mock-route-select", "data"),
    Output("mr-mock-route-select", "value"),
    Output("mr-mock-feedback", "children"),
    Output("mr-selected-msg-store", "data", allow_duplicate=True),
    Output("mr-main-tabs", "value", allow_duplicate=True),
    Output("mr-auto-poll", "disabled", allow_duplicate=True),
    Output("mr-auto-poll", "n_intervals", allow_duplicate=True),
    Output("mr-refresh-tick-store", "data", allow_duplicate=True),
    Output("mr-rt-grid-store", "data", allow_duplicate=True),
    Output("mr-filter-route", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-btn-open-mock", "n_clicks"),
    Input("mr-mock-btn-close", "n_clicks"),
    Input("mr-mock-btn-submit", "n_clicks"),
    State("mr-mock-route-select", "value"),
    State("mr-mock-scenario", "value"),
    State("mr-mock-delay-ms", "value"),
    State("mr-mock-fail-a", "checked"),
    State("mr-mock-payload", "value"),
    State("mr-refresh-tick-store", "data"),
    State("mr-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_mock_modal_actions(
    open_clicks: int | None,
    close_clicks: int | None,
    submit_clicks: int | None,
    route_id_raw: str | int | None,
    scenario: str | None,
    delay_ms: Any,
    fail_a: bool | None,
    raw_payload_text: str | None,
    current_tick: int | None,
    _perms: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * 12

    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))
    can_operate = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"))
    mock_b_enabled = bool(get_settings().RECON_RELAY_ENABLE_MOCK_B)

    if trig == "mr-mock-btn-close" and close_clicks:
        out_close: list[Any] = [no_update] * 12
        out_close[0] = False
        out_close[3] = None
        return tuple(out_close)

    if trig == "mr-btn-open-mock" and open_clicks:
        if not (can_operate and mock_b_enabled):
            out_denied: list[Any] = [no_update] * 12
            out_denied[11] = [toast_warning("Chế độ chạy thử Mock System B đang tắt hoặc bạn không đủ quyền.")]
            return tuple(out_denied)

        r_res = list_relay_routes(ctx)
        routes_raw = list(r_res.data or []) if r_res.ok and isinstance(r_res.data, list) else []
        has_mock = any(bool(r.get("is_mock_route")) or str(r.get("code") or "") == "MOCK_DEMO_B" for r in routes_raw)
        rt_grid_out: Any = no_update
        rt_filter_out: Any = no_update
        if not has_mock:
            ens_res = ensure_default_mock_route(ctx)
            if ens_res.ok:
                r_res = list_relay_routes(ctx)
                routes_raw = list(r_res.data or []) if r_res.ok and isinstance(r_res.data, list) else []
                rt_grid_out = {
                    "rows": _normalize_route_grid_rows(routes_raw),
                    "can_edit": can_edit,
                    "selected_id": int(ens_res.data["id"]) if isinstance(ens_res.data, Mapping) else None,
                }
                rt_filter_out = _build_route_filter_options(routes_raw)
        opts, default_val = _build_mock_route_options(routes_raw)
        return (
            True,
            opts,
            default_val,
            None,
            no_update,
            no_update,
            no_update,
            no_update,
            no_update,
            rt_grid_out,
            rt_filter_out,
            no_update,
        )

    if trig == "mr-mock-btn-submit" and submit_clicks:
        raw_rid = str(route_id_raw or "").strip()
        if not raw_rid:
            out_err: list[Any] = [no_update] * 12
            out_err[3] = alert_box(message="Vui lòng chọn tuyến kiểm thử.", tone="warn")
            return tuple(out_err)
        try:
            route_id = int(raw_rid)
        except (TypeError, ValueError):
            out_err = [no_update] * 12
            out_err[3] = alert_box(message="Tuyến kiểm thử không hợp lệ.", tone="warn")
            return tuple(out_err)

        try:
            parsed = json.loads(str(raw_payload_text or "{}"))
            if not isinstance(parsed, dict):
                raise ValueError("Payload phải là một đối tượng JSON hợp lệ.")
        except Exception as exc:
            out_err = [no_update] * 12
            out_err[3] = alert_box(message=f"JSON không hợp lệ: {_clean_msg(exc, 'Lỗi cú pháp')}", tone="crit")
            return tuple(out_err)

        eff_scenario = str(scenario or "SUCCESS").strip().upper()
        eff_delay = max(0, min(15000, _int_or_default(delay_ms, 300)))

        res = submit_mock_relay_run(
            ctx,
            {
                "route_id": route_id,
                "payload": parsed,
                "scenario": eff_scenario,
                "delay_ms": eff_delay,
                "fail_a_push": bool(fail_a),
            },
        )
        if not res.ok or not isinstance(res.data, Mapping):
            err_msg = _format_service_error(res, "Không thể tiếp nhận thông điệp chạy thử.")
            out_fail: list[Any] = [no_update] * 12
            out_fail[3] = alert_box(message=err_msg, tone="crit")
            out_fail[11] = [toast_error(err_msg)]
            return tuple(out_fail)

        msg_id = int(res.data["message_id"])
        corr_id = str(res.data.get("correlation_id") or "")
        return (
            False,
            no_update,
            no_update,
            None,
            msg_id,
            "monitor",
            False,
            0,
            int(current_tick or 0) + 1,
            no_update,
            no_update,
            [toast_success(f"Đã tiếp nhận bản tin chạy thử {corr_id} (kịch bản {eff_scenario}).", title="Chạy thử Mock B")],
        )

    return (no_update,) * 12


@callback(
    Output("mr-purge-modal", "opened"),
    Output("mr-purge-confirm-text", "value"),
    Output("mr-purge-feedback", "children"),
    Output("mr-refresh-tick-store", "data", allow_duplicate=True),
    Output("mr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("mr-btn-open-purge", "n_clicks"),
    Input("mr-purge-btn-cancel", "n_clicks"),
    Input("mr-purge-btn-confirm", "n_clicks"),
    State("mr-purge-days", "value"),
    State("mr-purge-confirm-text", "value"),
    State("mr-refresh-tick-store", "data"),
    prevent_initial_call=True,
)
def cb_purge_modal_actions(
    open_clicks: int | None,
    cancel_clicks: int | None,
    confirm_clicks: int | None,
    days_val: Any,
    confirm_text: str | None,
    current_tick: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * 5

    if trig == "mr-purge-btn-cancel" and cancel_clicks:
        return False, "", None, no_update, no_update

    if trig == "mr-btn-open-purge" and open_clicks:
        if not is_admin(ctx):
            return no_update, no_update, no_update, no_update, [toast_error("Chỉ Quản trị viên mới được xóa payload cũ.")]
        return True, "", None, no_update, no_update

    if trig == "mr-purge-btn-confirm" and confirm_clicks:
        if not is_admin(ctx):
            return (
                False,
                "",
                None,
                no_update,
                [toast_error("Chỉ Quản trị viên mới được xóa payload cũ.")],
            )
        cleaned_confirm = str(confirm_text or "").strip().upper()
        if cleaned_confirm != "XOA PAYLOAD":
            return (
                True,
                no_update,
                alert_box(message="Vui lòng nhập chính xác XOA PAYLOAD để xác nhận.", tone="warn"),
                no_update,
                no_update,
            )
        days_int = max(0, min(3650, _int_or_default(days_val, 30)))
        res = purge_relay_payloads(ctx, {"older_than_days": days_int, "confirm_text": cleaned_confirm})
        if not res.ok or not isinstance(res.data, Mapping):
            return (
                True,
                no_update,
                alert_box(message=_format_service_error(res, "Không thể xóa dữ liệu payload cũ."), tone="crit"),
                no_update,
                no_update,
            )
        purged_cnt = int(res.data.get("purged_count") or 0)
        files_rm = int(res.data.get("files_removed") or 0)
        return (
            False,
            "",
            None,
            int(current_tick or 0) + 1,
            [toast_success(f"Đã xóa payload của {purged_cnt} thông điệp ({files_rm} tệp tạm).", title="Đã xóa payload")],
        )

    return (no_update,) * 5
