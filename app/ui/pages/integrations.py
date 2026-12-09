"""Trang Luồng tích hợp (/integrations) — Hợp nhất Bước 4 Tasks 121, 122, 123.

Giao diện 4 Tab Master–Detail chuẩn Fluent Compact:
1. Luồng tích hợp (RECON_INTEGRATION_FLOW): 4 sub-tabs không cuộn dọc trang
   (Cấu hình luồng, Dữ liệu Dataset, Lịch sử thực thi, Dry-run), tiến trình chạy nền
   có thanh Progress trực tuyến, cấu hình số lần thử lại và số luồng song song.
2. Kết nối REST API (RECON_API_CONNECTOR): cấu hình xác thực NONE / API_KEY / BEARER / BASIC / OAUTH2 / SESSION_TOKEN
   mã hóa Fernet, cờ mạng nội bộ (chỉ ADMIN) và kiểm tra kết nối.
3. Inbound Webhooks (RECON_WEBHOOK_ENDPOINT & RECON_WEBHOOK_INBOX): quản lý cổng /api/v1/webhooks/<CODE>,
   hiển thị khóa bí mật 1 lần khi khởi tạo / xoay khóa, nhật ký Inbox Tabulator và nút Phát lại.
4. Outbound Webhooks (RECON_WEBHOOK_SUBSCRIPTION & RECON_WEBHOOK_OUTBOX): chỉ ADMIN quản trị,
   đăng ký sự kiện ký HMAC-SHA256 và bảng Outbox Tabulator kèm mã HTTP và nút Gửi lại.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any, Literal

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, dcc, html
from dash_iconify import DashIconify

import app.services.integration_flow as ig_flow_mod
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.engine.curl_parser import parse_curl_for_connector, parse_curl_for_flow
from app.engine.webhook_events import (
    AUDIT_DOMAIN_GROUPS,
    DOMAIN_EVENT_CATALOG,
    build_grouped_event_catalog,
    format_field_equals_text,
    get_event_variable_hints,
    parse_field_equals_text,
)
from app.engine.webhook_payload import DEFAULT_CUSTOM_PAYLOAD_TEMPLATE
from app.schemas.webhook import WEBHOOK_EVENT_TYPES
from app.services.api_connector import (
    create_api_connector,
    get_api_connector,
    inspect_api_connector_json,
    list_api_connectors,
    test_api_connector,
    update_api_connector,
)
from app.services.dataset import list_active_dataset_options, query_dataset_sample
from app.services.integration_flow import (
    create_integration_flow,
    discover_and_prepare_rest_flow,
    discover_and_prepare_webhook_flow,
    dry_run_integration_flow,
    fetch_flow_raw_json_preview,
    get_integration_flow,
    list_flow_executions,
    list_integration_flows,
    run_integration_flow_now,
    update_integration_flow,
)
from app.services.perm import has_role, is_admin, page_gate
from app.services.report import list_reports
from app.services.webhook_inbound import (
    create_webhook_endpoint,
    get_webhook_endpoint,
    list_webhook_endpoints,
    list_webhook_inbox,
    process_pending_webhook_inbox,
    replay_webhook_inbox_item,
    rotate_webhook_secret,
    update_webhook_endpoint,
)
from app.services.webhook_outbound import (
    create_webhook_subscription,
    delete_webhook_subscription,
    deliver_pending_outbox,
    get_webhook_subscription,
    list_available_webhook_events,
    list_webhook_outbox,
    list_webhook_subscriptions,
    ping_webhook_subscription,
    preview_outbound_payload,
    retry_outbox_item,
    rotate_subscription_secret,
    update_webhook_subscription,
)
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.page_header import page_header
from app.ui.components.skeleton_grid import skeleton_grid
from app.ui.components.status_chip import status_chip
from app.ui.components.webhook_payload_mapper import render_webhook_payload_mapper_modal

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/integrations",
        title="Luồng tích hợp – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "integrations"

SOURCE_TYPE_OPTIONS = [
    {"label": "REST_API — Kéo dữ liệu từ dịch vụ RESTful", "value": "REST_API"},
    {"label": "WEBHOOK — Nhận sự kiện đẩy qua Inbound Webhook", "value": "WEBHOOK"},
    {"label": "FILE_DROP — Nguồn tệp tự động", "value": "FILE_DROP"},
]

WRITE_MODE_OPTIONS = [
    {"label": "APPEND — Chèn nối tiếp", "value": "APPEND"},
    {"label": "UPSERT — Cập nhật theo khóa nghiệp vụ", "value": "UPSERT"},
    {"label": "REPLACE_RANGE — Thay thế theo khoảng ngày/kỳ", "value": "REPLACE_RANGE"},
    {"label": "TRUNCATE_LOAD — Làm mới toàn bộ bảng", "value": "TRUNCATE_LOAD"},
]

DEDUP_POLICY_OPTIONS = [
    {"label": "LAST_WINS — Giữ dòng cuối trong lô", "value": "LAST_WINS"},
    {"label": "REJECT_DUPLICATE — Từ chối nếu trùng trong lô", "value": "REJECT_DUPLICATE"},
]

RANGE_MODE_OPTIONS = [
    {"label": "PAYLOAD_MIN_MAX — Theo min/max ngày trong dữ liệu", "value": "PAYLOAD_MIN_MAX"},
    {"label": "FLOW_WINDOW — Theo cửa sổ ngày của luồng", "value": "FLOW_WINDOW"},
]

PAGINATION_MODE_OPTIONS = [
    {"label": "NONE — Một trang duy nhất", "value": "NONE"},
    {"label": "PAGE — Theo số trang (page / page_number)", "value": "PAGE"},
    {"label": "OFFSET — Theo vị trí dòng (offset / limit)", "value": "OFFSET"},
    {"label": "CURSOR — Theo con trỏ (cursor)", "value": "CURSOR"},
]

PAGINATION_LOC_OPTIONS = [
    {"label": "AUTO — Tự động (GET->Query, POST->Body)", "value": "AUTO"},
    {"label": "QUERY — Gửi trên URL Query String", "value": "QUERY"},
    {"label": "BODY — Gửi trong JSON Body (POST)", "value": "BODY"},
]

OAUTH_CLIENT_AUTH_OPTIONS = [
    {"label": "AUTO — Tự động (Basic trước -> Body)", "value": "AUTO"},
    {"label": "BASIC — HTTP Basic Header (ORDS / Keycloak / Kong)", "value": "BASIC"},
    {"label": "POST — Form Body (Entra ID / Custom IDP)", "value": "POST"},
]

HTTP_METHOD_OPTIONS = [
    {"label": "GET", "value": "GET"},
    {"label": "POST", "value": "POST"},
]

POST_ACTION_OPTIONS = [
    {"label": "NONE — Chỉ nạp vào Dataset", "value": "NONE"},
    {"label": "TRIGGER_TEMPLATE_RUN — Tự chạy đối soát Template", "value": "TRIGGER_TEMPLATE_RUN"},
    {"label": "TRIGGER_BATCH_RUN — Tự chạy Bộ đối soát", "value": "TRIGGER_BATCH_RUN"},
]

AUTH_TYPE_OPTIONS = [
    {"label": "NONE — Không xác thực", "value": "NONE"},
    {"label": "API_KEY — Khóa API qua Header hoặc Query", "value": "API_KEY"},
    {"label": "BEARER — Bearer Token (Authorization)", "value": "BEARER"},
    {"label": "BASIC — HTTP Basic Auth (Username/Password)", "value": "BASIC"},
    {"label": "OAUTH2_CLIENT_CREDENTIALS — OAuth2 Client Credentials", "value": "OAUTH2_CLIENT_CREDENTIALS"},
    {"label": "SESSION_TOKEN — Đăng nhập API tùy chỉnh (JSON/Form -> Token)", "value": "SESSION_TOKEN"},
]

SESSION_CONTENT_TYPE_OPTIONS = [
    {"label": "JSON (application/json)", "value": "JSON"},
    {"label": "FORM (x-www-form-urlencoded)", "value": "FORM"},
]

AUTH_LOCATION_OPTIONS = [
    {"label": "HEADER — Gửi trên HTTP Header", "value": "HEADER"},
    {"label": "QUERY — Gửi trên Query String", "value": "QUERY"},
]

WEBHOOK_AUTH_MODE_OPTIONS = [
    {"label": "HMAC_SHA256 — Ký chữ ký số HMAC-SHA256 + Timestamp", "value": "HMAC_SHA256"},
    {"label": "BEARER_TOKEN — Xác thực Bearer Token", "value": "BEARER_TOKEN"},
]

OUTBOUND_DEST_AUTH_OPTIONS = [
    {"label": "NONE — Chỉ ký chữ ký HMAC", "value": "NONE"},
    {"label": "API_KEY — Gửi khóa API trên Header", "value": "API_KEY"},
    {"label": "BEARER — Gửi Bearer Token", "value": "BEARER"},
    {"label": "BASIC — Tài khoản và mật khẩu", "value": "BASIC"},
    {"label": "CONNECTOR — Dùng Kết nối REST API (OAuth2 / Session)", "value": "CONNECTOR"},
]

OUTBOUND_PAYLOAD_MODE_OPTIONS = [
    {"label": "STANDARD — Gói chuẩn ReconHub", "value": "STANDARD"},
    {"label": "DATA_ONLY — Đối tượng dữ liệu phẳng", "value": "DATA_ONLY"},
    {"label": "SLACK_CHAT — Tin nhắn Slack / Google Chat", "value": "SLACK_CHAT"},
    {"label": "TEAMS_CARD — Thẻ thông báo Microsoft Teams", "value": "TEAMS_CARD"},
    {"label": "CUSTOM_JSON — Mẫu JSON tùy chỉnh", "value": "CUSTOM_JSON"},
]

OUTBOUND_PREVIEW_DEFAULT_EVENTS: tuple[str, ...] = (
    "REPORT_EXPORT_READY",
    "REPORT_EXPORT_FAILED",
    "BATCH_RUN_COMPLETED",
    "RECON_RUN_COMPLETED",
    "INGEST_COMPLETED",
    "AUDIT.USER.CREATE_USER",
    "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT",
    "AUDIT.*",
)

_OUTBOUND_PREVIEW_LABEL_MAP: dict[str, str] = {
    **{item["value"]: item["label"] for item in DOMAIN_EVENT_CATALOG},
    **{
        str(item["value"]): str(item["label"])
        for grp in AUDIT_DOMAIN_GROUPS
        for item in grp.get("items", [])
    },
    "AUDIT.USER.CREATE_USER": "AUDIT.USER.CREATE_USER — Audit: Tạo người dùng",
    "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT": "AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT — Audit: Xuất file báo cáo",
}

WRITE_MODE_COLORS: dict[str, str] = {
    "APPEND": "teal",
    "UPSERT": "blue",
    "REPLACE_RANGE": "orange",
    "TRUNCATE_LOAD": "violet",
}


def _toast_info(message: str, title: str = "Thông tin") -> dict[str, Any]:
    return {
        "id": f"notif-{uuid.uuid4().hex[:8]}",
        "title": title,
        "message": message,
        "color": "blue",
        "icon": {"namespace": "dash_iconify", "type": "DashIconify", "props": {"icon": "lucide:info", "width": 18}},
        "action": "show",
        "autoClose": 4000,
    }


def _can_edit_integrations(ctx: Ctx | None) -> bool:
    return bool(ctx is not None and has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "AD", "TO"))


def _format_int_vn(val: Any) -> str:
    try:
        return f"{int(val or 0):,}".replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def _opt_positive_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    s = str(raw).strip()
    if not s:
        return None
    return int(s)


def _clean_dt_str(raw: Any) -> str:
    if not raw:
        return "—"
    s = str(raw).strip().replace("T", " ")
    return s[:19] if len(s) >= 19 else (s or "—")


def _format_service_error(res: Any, default_msg: str) -> str:
    """Ghép thông báo chi tiết từng trường từ ValidationError để không trả câu mơ hồ."""
    base = str(getattr(res, "message", None) or default_msg).replace(chr(33), ".")
    details = getattr(res, "details", None)
    if isinstance(details, dict):
        errs = details.get("errors")
        if isinstance(errs, list) and errs:
            parts: list[str] = []
            for item in errs[:3]:
                if isinstance(item, dict):
                    fld = str(item.get("field") or "").strip()
                    emsg = str(item.get("message") or "").replace("Value error, ", "").replace(chr(33), ".").strip()
                    parts.append(f"{fld}: {emsg}" if fld else emsg)
            if parts:
                return f"{base} ({'; '.join(parts)})"
    return base


# ─── Tabulator Payload Normalizers ───────────────────────────────────────────


def _normalize_exec_grid_rows(execs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for ex in execs or []:
        bid = int(ex["id"])
        started_lbl = ex.get("started_label") or _clean_dt_str(ex.get("started_at") or ex.get("created_at"))
        finished_lbl = ex.get("finished_label") or _clean_dt_str(ex.get("finished_at"))
        dur_lbl = ex.get("duration_label")
        if not dur_lbl:
            dms = ex.get("duration_ms")
            if dms is not None:
                try:
                    ms_i = int(dms)
                    dur_lbl = f"{ms_i} ms" if ms_i < 1000 else f"{ms_i / 1000:.1f}s"
                except (TypeError, ValueError):
                    dur_lbl = "—"
            else:
                dur_lbl = "—"

        pf = ex.get("pages_fetched")
        tp = ex.get("total_pages_hint") if ex.get("total_pages_hint") is not None else ex.get("total_pages")
        pages_lbl = ex.get("pages_label")
        if not pages_lbl:
            if pf is not None and tp:
                pages_lbl = f"{_format_int_vn(pf)} / {_format_int_vn(tp)}"
            elif pf is not None and int(pf or 0) > 0:
                pages_lbl = _format_int_vn(pf)
            else:
                pages_lbl = "—"

        ins = int(ex.get("inserted_rows") or 0)
        upd = int(ex.get("updated_rows") or 0)
        tot = int(ex.get("total_rows") or 0)
        written = ins + upd
        rows_lbl = ex.get("rows_label") or f"{_format_int_vn(written)} / {_format_int_vn(tot)}"
        req_sum = str(ex.get("request_body_summary") or "").strip()
        err_msg = str(ex.get("error_message") or "").strip()

        rows.append(
            {
                "id": bid,
                "flow_id": ex.get("flow_id"),
                "flow_code": str(ex.get("flow_code") or ex.get("source_ref") or "—"),
                "dataset_code": str(ex.get("dataset_code") or "—"),
                "write_mode": str(ex.get("write_mode") or "APPEND").upper(),
                "status": str(ex.get("status") or "").upper(),
                "started_label": started_lbl,
                "finished_label": finished_lbl,
                "duration_label": dur_lbl,
                "pages_label": pages_lbl,
                "rows_label": rows_lbl,
                "request_body_summary": req_sum,
                "error_message": err_msg,
                "total_rows": tot,
                "inserted_rows": ins,
                "updated_rows": upd,
                "rejected_rows": int(ex.get("rejected_rows") or 0),
            }
        )
    return rows


def _normalize_reqlog_grid_rows(logs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, lg in enumerate(logs or [], start=1):
        seq = int(lg.get("seq_no") or idx)
        raw_body = lg.get("request_body_json")
        if isinstance(raw_body, (dict, list)):
            body_str = json.dumps(raw_body, ensure_ascii=False)
        else:
            body_str = str(raw_body or "").strip()

        att_cnt = int(lg.get("attempt_count") or lg.get("attempts") or 1)
        max_att = lg.get("max_attempts")
        att_lbl = str(lg.get("attempt_label") or (f"{att_cnt}/{max_att}" if max_att else str(att_cnt)))
        err_str = str(lg.get("error_message") or lg.get("last_error") or lg.get("error") or "").strip()

        rows.append(
            {
                "seq_no": seq,
                "page_label": str(lg.get("page_label") or f"Trang {seq}"),
                "http_method": str(lg.get("http_method") or lg.get("method") or "GET").upper(),
                "request_url": str(lg.get("request_url") or lg.get("endpoint_path") or "/"),
                "request_body_json": body_str,
                "http_status": lg.get("http_status"),
                "attempt_count": att_cnt,
                "attempt_label": att_lbl,
                "rows_returned": int(lg.get("rows_returned") or 0),
                "elapsed_ms": int(lg.get("elapsed_ms") or 0),
                "stop_reason": str(lg.get("stop_reason") or "").strip(),
                "error_message": err_str,
            }
        )
    return rows


def _normalize_running_job_rows(jobs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for jb in jobs or []:
        bid = jb.get("batch_id")
        pf = jb.get("pages_fetched")
        tp = jb.get("total_pages_hint")
        if pf is not None and tp:
            pages_lbl = f"{_format_int_vn(pf)} / {_format_int_vn(tp)}"
        elif pf is not None and int(pf or 0) > 0:
            pages_lbl = _format_int_vn(pf)
        else:
            pages_lbl = "0"

        rf = int(jb.get("rows_fetched") or 0)
        tr = jb.get("total_records_hint")
        rows_lbl = f"{_format_int_vn(rf)} / {_format_int_vn(tr)}" if tr else _format_int_vn(rf)

        jkey = str(jb.get("job_key") or (f"batch:{bid}" if bid else f"flow:{jb.get('flow_id')}"))
        rows.append(
            {
                "id": jkey,
                "job_key": jkey,
                "batch_id": bid,
                "batch_label": f"#{bid}" if bid else "—",
                "flow_id": jb.get("flow_id"),
                "flow_code": str(jb.get("flow_code") or "—"),
                "flow_name": str(jb.get("flow_name") or "—"),
                "dataset_code": str(jb.get("dataset_code") or "—"),
                "write_mode": str(jb.get("write_mode") or "APPEND").upper(),
                "status": str(jb.get("status") or "PROCESSING").upper(),
                "job_state": str(jb.get("job_state") or "RUNNING").upper(),
                "job_state_label": str(jb.get("job_state_label") or "Đang chạy thực tế"),
                "locked_by": str(jb.get("locked_by") or jb.get("created_by") or "—"),
                "started_label": _clean_dt_str(jb.get("started_at")),
                "duration_label": str(jb.get("duration_label") or "—"),
                "pages_label": pages_lbl,
                "rows_label": rows_lbl,
            }
        )
    return rows


def render_running_jobs_empty_or_error(
    *,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng trạng thái đang tải / lỗi / trống cho tab Tiến trình đang chạy."""
    if loading:
        return skeleton_grid(rows=4)
    if error:
        return error_state(
            title="Không thể tải danh sách tiến trình đang chạy",
            message=error,
            retry_id="ig-retry-btn",
            banner_only=True,
        )
    return empty_state(
        title="Hiện không có tiến trình tích hợp nào đang chạy",
        description="Khi có luồng REST API đang chạy nền hoặc lịch Cron đang thực thi, tiến trình sẽ hiển thị tại đây để theo dõi và chủ động dừng (Kill) khi cần.",
        icon="lucide:activity",
    )


def render_running_jobs_section(
    jobs: list[dict[str, Any]] | None,
    *,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng vùng lưới Tabulator theo dõi Tiến trình đang chạy & treo (4 trạng thái)."""
    has_data = bool(jobs) and not loading and not error
    return html.Div(
        className="ig-tabulator-fill",
        children=[
            html.Div(
                id="ig-jobs-empty-wrap",
                style={"display": "none"} if has_data else {"display": "block"},
                children=render_running_jobs_empty_or_error(loading=loading, error=error),
            ),
            html.Div(
                id="ig-jobs-main-wrap",
                className="ig-tabulator-fill",
                style={"display": "flex"} if has_data else {"display": "none"},
                children=[html.Div(id="ig-jobs-tabulator", className="ig-tabulator-host")],
            ),
        ],
    )


def _render_jobs_tab_badge(count: int, orphan_count: int = 0) -> Any:
    if count <= 0:
        return None
    return dmc.Badge(
        str(count),
        size="xs",
        variant="filled",
        color="red" if orphan_count > 0 else "blue",
    )


def _normalize_inbox_grid_rows(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for it in items or []:
        bid = it.get("batch_id")
        rows.append(
            {
                "id": int(it["id"]),
                "endpoint_code": str(it.get("endpoint_code") or "—"),
                "event_uid": str(it.get("event_uid") or "—"),
                "status": str(it.get("status") or "").upper(),
                "batch_id": bid,
                "batch_label": f"#{bid}" if bid else "—",
                "error_message": str(it.get("error_message") or "").strip(),
                "received_label": _clean_dt_str(it.get("received_at")),
            }
        )
    return rows


def _normalize_outbox_grid_rows(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for it in items or []:
        rows.append(
            {
                "id": int(it["id"]),
                "subscription_code": str(it.get("subscription_code") or "—"),
                "event_type": str(it.get("event_type") or ""),
                "status": str(it.get("status") or "").upper(),
                "last_http_status": it.get("last_http_status"),
                "attempt_count": int(it.get("attempt_count") or 0),
                "last_error": str(it.get("last_error") or "").strip(),
            }
        )
    return rows


def _build_dataset_grid_payload(sample: dict[str, Any] | None) -> dict[str, Any]:
    if not sample:
        return {"gridType": "dynamic_rows", "columns": [], "rows": []}
    biz_cols = sample.get("columns") or []
    sys_defs = [
        {"col_name": "__ID", "label": "ID", "data_type": "INTEGER", "is_code": True},
        {"col_name": "__BATCH_ID", "label": "Lô nạp", "data_type": "INTEGER", "is_code": True},
        {"col_name": "__ROW_NO", "label": "Dòng", "data_type": "INTEGER"},
    ]
    col_defs = sys_defs + [
        {
            "col_name": str(c.get("col_name") or ""),
            "label": str(c.get("label") or c.get("col_name") or ""),
            "data_type": str(c.get("data_type") or "STRING"),
            "is_business_key": bool(c.get("is_business_key")),
        }
        for c in biz_cols
        if c.get("col_name")
    ]
    col_defs.append({"col_name": "__INGESTED_AT", "label": "Thời gian nạp", "data_type": "DATETIME"})
    return {
        "gridType": "dynamic_rows",
        "columns": col_defs,
        "rows": list(sample.get("rows") or []),
    }


def _load_execution_detail_safe(
    ctx: Ctx, batch_id: int | None, fallback_execs: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    if not batch_id:
        return None
    detail_fn = getattr(ig_flow_mod, "get_flow_execution_detail", None)
    if callable(detail_fn):
        res = detail_fn(ctx, int(batch_id))
        if res.ok and isinstance(res.data, dict):
            return res.data
    for ex in fallback_execs or []:
        if int(ex.get("id") or 0) == int(batch_id):
            return {
                **ex,
                "request_meta": {},
                "request_body_pretty": str(ex.get("request_body_summary") or ""),
                "request_logs": [],
            }
    return None


def render_one_time_secret_banner(plain_secret: str | None, *, code_id: str, label: str) -> Any:
    """Dựng hộp cảnh báo hiển thị khóa bí mật duy nhất 1 lần (không lưu vào dcc.Store)."""
    if not plain_secret:
        return None
    return dmc.Paper(
        withBorder=True,
        p="xs",
        radius="sm",
        className="ig-section-box",
        children=dmc.Stack(
            gap=4,
            children=[
                alert_box(
                    f"{label}: Sao chép ngay khóa bí mật dưới đây. Hệ thống mã hóa một chiều Fernet và sẽ không hiển thị lại sau khi đóng hoặc chuyển mục.",
                    tone="warn",
                ),
                dmc.Group(
                    gap="xs",
                    align="center",
                    children=[
                        dmc.Text("Khóa bí mật (1 lần):", size="xs", fw=600),
                        html.Code(plain_secret, id=code_id, className="ig-mono"),
                    ],
                ),
            ],
        ),
    )


# ─── Pure Render Helpers (4 trạng thái: loading, empty, error, data) ─────────


def render_flow_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
    has_filter: bool = False,
) -> Any:
    """Dựng danh sách Luồng tích hợp ở cột trái Tab 1 (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=5)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải danh sách luồng tích hợp",
                message=error,
                retry_id="ig-retry-btn",
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Không tìm thấy luồng tích hợp" if has_filter else "Chưa có luồng tích hợp nào",
            description="Bấm Tạo luồng mới để cấu hình nguồn dữ liệu và chế độ ghi riêng cho Dataset.",
            icon="lucide:workflow",
        )

    for item in items:
        fid = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        src_type = str(item.get("source_type") or "REST_API")
        wmode = str(item.get("write_mode") or "APPEND")
        ds_code = str(item.get("dataset_code") or f"DS#{item.get('target_dataset_id')}")
        sched = bool(item.get("schedule_enabled"))
        cls = (
            "ig-item-card ig-item-selected" if (selected_id is not None and int(selected_id) == fid) else "ig-item-card"
        )

        nodes.append(
            html.Button(
                id={"type": "ig-flow-item-btn", "id": fid},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            html.Span(code, className="ig-mono ig-truncate"),
                            dmc.Badge(
                                wmode,
                                size="xs",
                                variant="light",
                                color=WRITE_MODE_COLORS.get(wmode, "gray"),
                            ),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ig-truncate"),
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            dmc.Badge(src_type, size="xs", variant="outline", color="indigo"),
                            dmc.Text(
                                f"Đích: {ds_code}" + (" · Lịch tự động" if sched else ""),
                                size="xs",
                                c="dimmed",
                                className="ig-mono ig-truncate",
                            ),
                        ],
                    ),
                ],
            )
        )
    return nodes


def render_flow_dryrun_box(
    dry_data: dict[str, Any] | None = None,
    *,
    run_result: dict[str, Any] | None = None,
    error: str | None = None,
) -> Any:
    """Dựng vùng kết quả Dry-run 20 dòng với lưới Tabulator (4 trạng thái)."""
    if error:
        return alert_box(error, tone="crit")

    if run_result:
        batch = run_result.get("batch") or {}
        summ = run_result.get("summary") or {}
        post_res = run_result.get("post_action_result") or {}
        post_note = ""
        if post_res and post_res.get("action_type") and post_res.get("action_type") != "NONE":
            post_note = f" Đã kích hoạt hành động sau nạp: {post_res.get('action_type')}."
        return alert_box(
            f"Đã chạy luồng thành công (lô #{batch.get('id')}, chế độ {batch.get('write_mode')}): "
            f"thêm {_format_int_vn(summ.get('inserted_rows'))}, "
            f"cập nhật {_format_int_vn(summ.get('updated_rows'))}, "
            f"xóa {_format_int_vn(summ.get('deleted_rows'))}.{post_note}",
            tone="ok",
        )

    if not dry_data:
        return empty_state(
            title="Chưa có dữ liệu kiểm thử Dry-run",
            description="Lưu luồng hoặc nhập cấu hình rồi bấm Dry-run 20 dòng / Khám phá & Tự tạo Dataset để xem trước dữ liệu trích xuất (không ghi DB).",
            icon="lucide:eye",
        )

    total_r = _format_int_vn(dry_data.get("total_rows"))
    valid_r = _format_int_vn(dry_data.get("valid_rows"))
    rej_r = int(dry_data.get("rejected_rows") or 0)
    cols = list(dry_data.get("columns") or [])
    preview_rows = list(dry_data.get("preview_rows") or [])
    errors = list(dry_data.get("errors") or [])

    blocks: list[Any] = [
        dmc.Group(
            gap="xs",
            children=[
                dmc.Badge(f"Dry-run đọc: {total_r} dòng", color="gray", variant="outline", size="xs"),
                dmc.Badge(f"Hợp lệ: {valid_r} dòng", color="teal", variant="light", size="xs"),
                dmc.Badge(
                    f"Lỗi dòng: {_format_int_vn(rej_r)}",
                    color="red" if rej_r > 0 else "gray",
                    variant="light",
                    size="xs",
                ),
            ],
        )
    ]

    if errors:
        err_trs = [
            dmc.TableTr(
                [
                    dmc.TableTd(html.Span(str(e.get("row_no", "")), className="ig-mono"), className="ig-nowrap"),
                    dmc.TableTd(html.Span(str(e.get("col_name", "")), className="ig-mono"), className="ig-nowrap"),
                    dmc.TableTd(
                        dmc.Badge(
                            str(e.get("error_code") or e.get("reason_code") or ""),
                            color="red",
                            variant="light",
                            size="xs",
                        ),
                        className="ig-nowrap",
                    ),
                    dmc.TableTd(str(e.get("message") or "")),
                ]
            )
            for e in errors[:20]
        ]
        blocks.append(
            html.Div(
                className="ig-table-wrap",
                children=dmc.Table(
                    striped=True,
                    withTableBorder=True,
                    withColumnBorders=True,
                    children=[
                        dmc.TableThead(
                            dmc.TableTr(
                                [
                                    dmc.TableTh("Dòng", className="ig-nowrap"),
                                    dmc.TableTh("Cột", className="ig-nowrap"),
                                    dmc.TableTh("Mã lỗi", className="ig-nowrap"),
                                    dmc.TableTh("Chi tiết"),
                                ]
                            )
                        ),
                        dmc.TableTbody(err_trs),
                    ],
                ),
            )
        )

    blocks.append(
        html.Div(
            className="ig-tabulator-fill",
            children=[
                html.Div(id="ig-dryrun-tabulator", className="ig-tabulator-host"),
                dcc.Store(
                    id="ig-dryrun-inline-snapshot",
                    data={"gridType": "dynamic_rows", "columns": cols, "rows": preview_rows},
                ),
            ],
        )
    )
    return html.Div(className="ig-tabulator-fill", children=blocks)


def render_dataset_preview_section(
    sample: dict[str, Any] | None = None,
    *,
    dataset_selected: bool = False,
    loading: bool = False,
    error: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Dựng thanh thông tin và khung lưới Tabulator cho Sub-tab Dữ liệu Dataset."""
    empty_payload = {"gridType": "dynamic_rows", "columns": [], "rows": []}
    if loading:
        return skeleton_grid(rows=5), empty_payload
    if error:
        return (
            error_state(
                title="Không thể tải dữ liệu Dataset",
                message=error,
                retry_id="ig-retry-btn",
                banner_only=True,
            ),
            empty_payload,
        )
    if not dataset_selected or not sample:
        return (
            empty_state(
                title="Chưa chọn Dataset đích",
                description="Chọn một luồng tích hợp hoặc chọn Dataset đích để xem dữ liệu hiện có trong bảng vật lý.",
                icon="lucide:database",
            ),
            empty_payload,
        )

    tname = str(sample.get("table_name") or "—")
    tot = _format_int_vn(sample.get("total_rows", 0))
    rows = list(sample.get("rows") or [])
    shown = _format_int_vn(len(rows))
    col_cnt = _format_int_vn(len(sample.get("columns") or []))

    info_bar = dmc.Group(
        gap="xs",
        wrap="wrap",
        children=[
            dmc.Badge(f"Bảng vật lý: {tname}", color="indigo", variant="light", size="sm", className="ig-mono"),
            dmc.Badge(f"Tổng số dòng hiện có: {tot}", color="teal", variant="light", size="sm"),
            dmc.Badge(
                f"Đang nạp xem: {shown} dòng ({col_cnt} cột nghiệp vụ)", color="gray", variant="outline", size="sm"
            ),
        ],
    )

    if not rows:
        view = dmc.Stack(
            gap="xs",
            children=[
                info_bar,
                empty_state(
                    title=f"Bảng {tname} đang trống",
                    description="Bấm Chạy ngay trên luồng tích hợp để nạp dữ liệu từ nguồn vào Dataset này.",
                    icon="lucide:table-2",
                ),
            ],
        )
        return view, _build_dataset_grid_payload(sample)

    view = html.Div(
        className="ig-tabulator-fill",
        children=[
            info_bar,
            html.Div(id="ig-dataset-tabulator", className="ig-tabulator-host"),
        ],
    )
    return view, _build_dataset_grid_payload(sample)


def render_flow_executions_table(
    execs: list[dict[str, Any]] | None,
    *,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng vùng lưới Tabulator lịch sử thực thi luồng tích hợp (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=3)
    if error:
        return error_state(
            title="Không thể tải lịch sử thực thi",
            message=error,
            retry_id="ig-retry-btn",
            banner_only=True,
        )
    if not execs:
        return empty_state(
            title="Chưa có lịch sử thực thi",
            description="Lịch sử chạy tự động theo lịch, Chạy ngay hoặc nhận Webhook của luồng sẽ hiển thị tại đây.",
            icon="lucide:history",
        )
    return html.Div(
        className="ig-tabulator-fill",
        children=[html.Div(id="ig-execs-tabulator", className="ig-tabulator-host")],
    )


def render_connector_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng danh sách Kết nối REST API ở cột trái Tab 2 (4 trạng thái, che giấu hoàn toàn secret)."""
    if loading:
        return skeleton_grid(rows=4)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải danh sách kết nối API",
                message=error,
                retry_id="ig-retry-btn",
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Chưa có kết nối REST API nào",
            description="Bấm Tạo kết nối API để khai báo máy chủ đích và thông tin xác thực mã hóa Fernet.",
            icon="lucide:plug",
        )

    for item in items:
        cid = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        auth_t = str(item.get("auth_type") or "NONE")
        has_sec = bool(item.get("has_auth_secret"))
        priv = bool(item.get("allow_private_net"))
        cls = (
            "ig-item-card ig-item-selected" if (selected_id is not None and int(selected_id) == cid) else "ig-item-card"
        )

        sub_badges: list[Any] = []
        if has_sec:
            sub_badges.append(dmc.Badge("Đã cấu hình", size="xs", variant="light", color="teal"))
        if priv:
            sub_badges.append(dmc.Badge("Mạng nội bộ", size="xs", variant="outline", color="orange"))

        nodes.append(
            html.Button(
                id={"type": "ig-conn-item-btn", "id": cid},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            html.Span(code, className="ig-mono ig-truncate"),
                            dmc.Badge(auth_t, size="xs", variant="light", color="blue"),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ig-truncate"),
                    dmc.Text(str(item.get("base_url") or ""), size="xs", c="dimmed", className="ig-mono ig-truncate"),
                    *([dmc.Group(sub_badges, gap=4, wrap="wrap")] if sub_badges else []),
                ],
            )
        )
    return nodes


def render_inbound_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng danh sách cổng nhận Inbound Webhook ở cột trái Tab 3 (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=4)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải cổng Inbound Webhook",
                message=error,
                retry_id="ig-retry-btn",
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Chưa có cổng Inbound Webhook",
            description="Bấm Tạo cổng nhận để mở đường dẫn /api/v1/webhooks/<CODE> có xác thực chữ ký HMAC-SHA256.",
            icon="lucide:webhook",
        )

    for item in items:
        eid = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        auth_m = str(item.get("auth_mode") or "HMAC_SHA256")
        wpath = str(item.get("webhook_path") or f"/api/v1/webhooks/{code}")
        tot_cnt = _format_int_vn(item.get("total_inbox_count", 0))
        cls = (
            "ig-item-card ig-item-selected" if (selected_id is not None and int(selected_id) == eid) else "ig-item-card"
        )

        nodes.append(
            html.Button(
                id={"type": "ig-in-item-btn", "id": eid},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            html.Span(code, className="ig-mono ig-truncate"),
                            dmc.Badge(auth_m, size="xs", variant="light", color="indigo"),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ig-truncate"),
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            dmc.Text(wpath, size="xs", c="dimmed", className="ig-mono ig-truncate"),
                            dmc.Badge(f"{tot_cnt} tin", size="xs", variant="outline", color="gray"),
                        ],
                    ),
                ],
            )
        )
    return nodes


def render_inbound_inbox_table(
    items: list[dict[str, Any]] | None,
    *,
    can_replay: bool = False,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng vùng lưới Tabulator RECON_WEBHOOK_INBOX (4 trạng thái)."""
    _ = can_replay
    if loading:
        return skeleton_grid(rows=4)
    if error:
        return error_state(
            title="Không thể tải nhật ký Inbox",
            message=error,
            retry_id="ig-retry-btn",
            banner_only=True,
        )
    if not items:
        return empty_state(
            title="Hàng đợi Inbox đang trống",
            description="Các bản tin đẩy tới /api/v1/webhooks/<CODE> sẽ được ghi nhận tức thì tại đây.",
            icon="lucide:inbox",
        )
    return html.Div(
        className="ig-tabulator-fill",
        children=[html.Div(id="ig-inbox-tabulator", className="ig-tabulator-host")],
    )


def render_outbound_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng danh sách đăng ký Outbound Webhook ở cột trái Tab 4 (4 trạng thái)."""
    if loading:
        return skeleton_grid(rows=4)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải đăng ký Outbound Webhook",
                message=error,
                retry_id="ig-retry-btn",
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Chưa có đăng ký Outbound Webhook",
            description="Quản trị viên (ADMIN) có thể đăng ký địa chỉ nhận thông báo sự kiện đối soát và nạp dữ liệu.",
            icon="lucide:send",
        )

    for item in items:
        sid = int(item["id"])
        code = str(item["code"])
        name = str(item["name"])
        ev_cnt = len(item.get("events") or [])
        dest_t = str(item.get("dest_auth_type") or "NONE").upper()
        p_mode = str(item.get("payload_mode") or "STANDARD").upper()
        auth_badge_lbl = "HMAC" if dest_t == "NONE" else f"{dest_t} + HMAC"
        auth_badge_col = "gray" if dest_t == "NONE" else "indigo"
        badge_items: list[Any] = [
            dmc.Badge(auth_badge_lbl, size="xs", variant="light", color=auth_badge_col),
        ]
        if p_mode != "STANDARD":
            badge_items.append(dmc.Badge(p_mode, size="xs", variant="light", color="teal"))
        badge_items.append(dmc.Badge(f"{ev_cnt} sự kiện", size="xs", variant="outline", color="blue"))
        active = bool(item.get("is_active", True))
        cls = (
            "ig-item-card ig-item-selected" if (selected_id is not None and int(selected_id) == sid) else "ig-item-card"
        )

        nodes.append(
            html.Button(
                id={"type": "ig-out-item-btn", "id": sid},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            html.Span(code, className="ig-mono ig-truncate"),
                            status_chip("ACTIVE" if active else "DISABLED", size="xs"),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ig-truncate"),
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap="xs",
                        children=[
                            dmc.Text(
                                str(item.get("target_url") or ""),
                                size="xs",
                                c="dimmed",
                                className="ig-mono ig-truncate",
                            ),
                            dmc.Group(
                                gap=4,
                                wrap="nowrap",
                                children=badge_items,
                            ),
                        ],
                    ),
                ],
            )
        )
    return nodes


def render_outbound_outbox_table(
    items: list[dict[str, Any]] | None,
    *,
    can_retry: bool = False,
    loading: bool = False,
    error: str | None = None,
) -> Any:
    """Dựng vùng lưới Tabulator hàng đợi gửi Outbox (4 trạng thái)."""
    _ = can_retry
    if loading:
        return skeleton_grid(rows=4)
    if error:
        return error_state(
            title="Không thể tải hàng đợi Outbox",
            message=error,
            retry_id="ig-retry-btn",
            banner_only=True,
        )
    if not items:
        return empty_state(
            title="Hàng đợi Outbox đang trống",
            description="Các sự kiện phát ra từ tiến trình đối soát, nạp Dataset và xuất báo cáo sẽ hiển thị tại đây.",
            icon="lucide:mail-check",
        )
    return html.Div(
        className="ig-tabulator-fill",
        children=[html.Div(id="ig-outbox-tabulator", className="ig-tabulator-host")],
    )


# ─── Service Form Action Helpers (dùng chung cho Callback & Unit Test) ───────


def _build_rest_source_config_from_inputs(
    *,
    base_cfg: dict[str, Any] | None = None,
    endpoint_path: str | None = "/",
    http_method: str | None = "GET",
    records_json_path: str | None = "AUTO",
    pagination_mode: str | None = "NONE",
    pagination_location: str | None = None,
    page_param: str | None = None,
    page_size: Any = None,
    max_retries: Any = None,
    concurrency: Any = None,
    next_cursor_path: str | None = None,
    query_params_text: str | None = None,
    body_json_text: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Chuẩn hóa cấu hình nguồn REST_API từ các ô nhập trên giao diện."""
    pag_m = str(pagination_mode or "NONE").strip().upper()
    src_cfg: dict[str, Any] = {
        **(base_cfg or {}),
        "endpoint_path": str(endpoint_path or "/").strip() or "/",
        "method": str(http_method or "GET").strip().upper(),
        "records_json_path": str(records_json_path or "AUTO").strip() or "AUTO",
        "pagination_mode": pag_m,
    }
    if src_cfg.get("max_pages") in (50, 2000):
        src_cfg["max_pages"] = 100_000
    if src_cfg.get("max_rows") == 50_000:
        src_cfg["max_rows"] = 500_000
    if pagination_location is not None and str(pagination_location).strip():
        src_cfg["pagination_location"] = str(pagination_location).strip().upper()

    if page_param is not None and str(page_param).strip():
        clean_pp = str(page_param).strip()
        if pag_m == "OFFSET":
            src_cfg["offset_param"] = clean_pp
        elif pag_m == "CURSOR":
            src_cfg["cursor_param"] = clean_pp
        else:
            src_cfg["page_param"] = clean_pp

    if page_size is not None and str(page_size).strip():
        try:
            ps_int = int(str(page_size).strip())
        except ValueError:
            return None, "Cỡ trang phải là số nguyên từ 1 đến 5000."
        if ps_int < 1 or ps_int > 5000:
            return None, "Cỡ trang phải nằm trong khoảng từ 1 đến 5000."
        src_cfg["page_size"] = ps_int

    if max_retries is not None and str(max_retries).strip():
        try:
            mr_int = int(str(max_retries).strip())
        except ValueError:
            return None, "Số lần thử lại khi lỗi phải là số nguyên từ 0 đến 10."
        if mr_int < 0 or mr_int > 10:
            return None, "Số lần thử lại khi lỗi phải nằm trong khoảng từ 0 đến 10."
        src_cfg["max_retries"] = mr_int
    elif "max_retries" not in src_cfg:
        src_cfg["max_retries"] = 5

    if concurrency is not None and str(concurrency).strip():
        try:
            cc_int = int(str(concurrency).strip())
        except ValueError:
            return None, "Số luồng song song phải là số nguyên từ 1 đến 20."
        if cc_int < 1 or cc_int > 20:
            return None, "Số luồng song song phải nằm trong khoảng từ 1 đến 20."
        src_cfg["concurrency"] = cc_int
    elif "concurrency" not in src_cfg:
        src_cfg["concurrency"] = 5

    if next_cursor_path is not None:
        clean_nc = str(next_cursor_path).strip()
        src_cfg["next_cursor_json_path"] = clean_nc if clean_nc else None

    if query_params_text is not None:
        clean_qp = query_params_text.strip()
        if clean_qp:
            try:
                parsed_qp = json.loads(clean_qp)
            except Exception as exc:
                return None, f"Cú pháp tham số truy vấn bổ sung không hợp lệ: {exc}".replace(chr(33), ".")
            if not isinstance(parsed_qp, dict):
                return None, 'Tham số truy vấn bổ sung phải là đối tượng JSON dạng {"key": "value"}.'
            src_cfg["query_params"] = {str(k): str(v) for k, v in parsed_qp.items() if v is not None}
        else:
            src_cfg["query_params"] = {}

    if body_json_text is not None:
        clean_body = body_json_text.strip()
        if clean_body:
            try:
                parsed_body = json.loads(clean_body)
                src_cfg["body_template"] = parsed_body
            except Exception as exc:
                return None, f"Cú pháp nội dung JSON gửi lên không hợp lệ: {exc}".replace(chr(33), ".")
        else:
            src_cfg["body_template"] = None

    return src_cfg, None


def submit_flow_form(
    ctx: Ctx | None,
    *,
    flow_id: int | None,
    code: str | None,
    name: str | None,
    source_type: str | None,
    api_connector_id: Any,
    target_dataset_id: Any,
    write_mode: str | None,
    dedup_policy: str | None,
    range_mode: str | None,
    endpoint_path: str | None,
    http_method: str | None,
    records_json_path: str | None,
    pagination_mode: str | None,
    mapping_json_text: str | None,
    schedule_enabled: bool,
    cron_expr: str | None,
    post_action_type: str | None,
    post_template_id: Any,
    post_batch_id: Any,
    is_active: bool = True,
    row_version: int | None = None,
    query_params_text: str | None = None,
    body_json_text: str | None = None,
    pagination_location: str | None = None,
    page_param: str | None = None,
    page_size: Any = None,
    max_retries: Any = None,
    concurrency: Any = None,
    next_cursor_path: str | None = None,
) -> tuple[int | None, str | None, dict[str, Any] | None]:
    """Xác thực dữ liệu biểu mẫu Luồng tích hợp và gọi create_integration_flow / update_integration_flow."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None

    try:
        ds_int = _opt_positive_int(target_dataset_id)
        conn_int = _opt_positive_int(api_connector_id)
        tpl_int = _opt_positive_int(post_template_id)
        bat_int = _opt_positive_int(post_batch_id)
    except ValueError:
        return None, "Định danh Dataset, kết nối API hoặc mẫu đối soát phải là số nguyên dương.", None

    src_t = str(source_type or "REST_API").strip().upper()

    field_mapping: list[dict[str, Any]] = []
    if mapping_json_text and mapping_json_text.strip():
        try:
            parsed_map = json.loads(mapping_json_text.strip())
            if not isinstance(parsed_map, list):
                return (
                    None,
                    "Ánh xạ trường dữ liệu phải là mảng JSON các đối tượng {source, target}.",
                    None,
                )
            field_mapping = parsed_map
        except Exception as exc:
            return None, f"Cú pháp JSON ánh xạ trường không hợp lệ: {exc}".replace(chr(33), "."), None

    if not ds_int and src_t == "WEBHOOK" and field_mapping:
        wh_prep = discover_and_prepare_webhook_flow(
            ctx,
            target_dataset_id=None,
            flow_code_hint=code,
            flow_name_hint=name,
            write_mode=str(write_mode or "APPEND"),
            records_json_path=records_json_path or "AUTO",
            field_mapping=field_mapping,
            auto_create_dataset=True,
        )
        if not wh_prep.ok or not wh_prep.data:
            return None, _format_service_error(wh_prep, "Không thể tự động khởi tạo Dataset cho Webhook."), None
        ds_int = int(wh_prep.data["dataset_id"])

    if not ds_int:
        return (
            None,
            "Vui lòng chọn Dataset đích (hoặc bấm 'Khám phá & Tự tạo Dataset' để hệ thống tự sinh bảng đích).",
            None,
        )

    existing_src_cfg: dict[str, Any] = {}
    existing_post_cfg: dict[str, Any] = {}
    if flow_id:
        existing_res = get_integration_flow(ctx, int(flow_id))
        if not existing_res.ok or not existing_res.data:
            return None, (existing_res.message or "Không tìm thấy luồng tích hợp.").replace(chr(33), "."), None
        raw_src = existing_res.data.get("source_config")
        if isinstance(raw_src, dict):
            existing_src_cfg = dict(raw_src)
        raw_post = existing_res.data.get("post_action_config")
        if isinstance(raw_post, dict):
            existing_post_cfg = dict(raw_post)

    built_src_cfg, src_err = _build_rest_source_config_from_inputs(
        base_cfg=existing_src_cfg,
        endpoint_path=endpoint_path,
        http_method=http_method,
        records_json_path=records_json_path or "$",
        pagination_mode=pagination_mode,
        pagination_location=pagination_location,
        page_param=page_param,
        page_size=page_size,
        max_retries=max_retries,
        concurrency=concurrency,
        next_cursor_path=next_cursor_path,
        query_params_text=query_params_text,
        body_json_text=body_json_text,
    )
    if src_err or built_src_cfg is None:
        return None, src_err or "Cấu hình nguồn REST API không hợp lệ.", None
    src_cfg = built_src_cfg

    post_t = str(post_action_type or "NONE").strip().upper()
    post_cfg: dict[str, Any] | None = None
    if post_t == "TRIGGER_TEMPLATE_RUN":
        merged_post = dict(existing_post_cfg)
        merged_post.pop("batch_def_id", None)
        merged_post["template_id"] = tpl_int
        post_cfg = merged_post
    elif post_t == "TRIGGER_BATCH_RUN":
        merged_post = dict(existing_post_cfg)
        merged_post.pop("template_id", None)
        merged_post["batch_def_id"] = bat_int
        post_cfg = merged_post

    common_payload: dict[str, Any] = {
        "name": str(name or "").strip(),
        "source_type": src_t,
        "api_connector_id": conn_int if src_t == "REST_API" else None,
        "source_config": src_cfg,
        "target_dataset_id": ds_int,
        "write_mode": str(write_mode or "APPEND").strip().upper(),
        "dedup_policy": str(dedup_policy or "LAST_WINS").strip().upper(),
        "range_mode": str(range_mode or "PAYLOAD_MIN_MAX").strip().upper(),
        "field_mapping": field_mapping,
        "schedule_enabled": bool(schedule_enabled),
        "cron_expr": str(cron_expr).strip() if cron_expr and str(cron_expr).strip() else None,
        "post_action_type": post_t,
        "post_action_config": post_cfg,
        "is_active": bool(is_active),
    }

    if flow_id:
        upd_payload = {**common_payload, "row_version": row_version}
        res = update_integration_flow(ctx, int(flow_id), upd_payload)
    else:
        create_payload = {"code": str(code or "").strip().upper(), **common_payload}
        res = create_integration_flow(ctx, create_payload)

    if not res.ok or not res.data:
        return None, _format_service_error(res, "Không thể lưu luồng tích hợp."), None
    return int(res.data["id"]), None, res.data


def run_flow_dryrun_action(ctx: Ctx | None, flow_id: int | None) -> tuple[Any, str | None]:
    """Thực thi Dry-run trên luồng tích hợp đang chọn (truyền nguyên vẹn payload cấu hình, không ghi DB)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not flow_id:
        return render_flow_dryrun_box(
            error="Vui lòng lưu hoặc chọn luồng tích hợp trước khi chạy Dry-run."
        ), "Chưa chọn luồng."
    res = dry_run_integration_flow(ctx, int(flow_id), preview_limit=5000)
    if not res.ok or not res.data:
        err = (res.message or "Dry-run thất bại.").replace(chr(33), ".")
        return render_flow_dryrun_box(error=err), err
    return render_flow_dryrun_box(dry_data=res.data), None


def run_flow_now_action(ctx: Ctx | None, flow_id: int | None) -> tuple[dict[str, Any] | None, str | None]:
    """Thực thi đồng bộ (Chạy ngay) một luồng nguồn REST_API (giữ tương thích cho unit test)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not flow_id:
        return None, "Vui lòng chọn luồng tích hợp trước khi chạy."
    res = run_integration_flow_now(ctx, int(flow_id))
    if not res.ok or not res.data:
        return None, (res.message or "Thực thi luồng thất bại.").replace(chr(33), ".")
    return res.data, None


def start_flow_async_action(ctx: Ctx | None, flow_id: int | None) -> tuple[dict[str, Any] | None, str | None]:
    """Khởi chạy nền một luồng nguồn REST_API để theo dõi tiến trình trực tuyến."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not flow_id:
        return None, "Vui lòng lưu hoặc chọn luồng tích hợp trước khi chạy."
    async_fn = getattr(ig_flow_mod, "start_integration_flow_async", None)
    if callable(async_fn):
        res = async_fn(ctx, int(flow_id))
        if not res.ok or not res.data:
            return None, _format_service_error(res, "Không thể khởi chạy luồng tích hợp.")
        return dict(res.data), None
    sync_data, sync_err = run_flow_now_action(ctx, int(flow_id))
    if sync_err or sync_data is None:
        return None, sync_err or "Thực thi luồng thất bại."
    batch = sync_data.get("batch") or {}
    return {
        "batch_id": int(batch.get("id") or 0),
        "flow_id": int(flow_id),
        "flow_code": str(batch.get("flow_code") or ""),
        "status": "DONE",
        "sync_completed": True,
    }, None


def run_flow_discover_action(
    ctx: Ctx | None,
    *,
    source_type: str | None = "REST_API",
    api_connector_id: Any,
    target_dataset_id: Any,
    flow_code: str | None,
    flow_name: str | None,
    write_mode: str | None,
    endpoint_path: str | None,
    http_method: str | None,
    records_json_path: str | None,
    pagination_mode: str | None,
    pagination_location: str | None = None,
    page_param: str | None = None,
    page_size: Any = None,
    max_retries: Any = None,
    concurrency: Any = None,
    next_cursor_path: str | None = None,
    query_params_text: str | None = None,
    body_json_text: str | None = None,
    mapping_json_text: str | None = None,
) -> tuple[dict[str, Any] | None, Any, str | None]:
    """Gọi thử API (với REST_API) hoặc suy luận từ Ánh xạ trường (với WEBHOOK) để tự sinh bảng Dataset đích nếu chưa chọn."""
    if ctx is None:
        return None, None, "Phiên đăng nhập đã hết hạn."
    try:
        conn_int = _opt_positive_int(api_connector_id)
        ds_int = _opt_positive_int(target_dataset_id)
    except ValueError:
        err = "Định danh kết nối API hoặc Dataset không hợp lệ."
        return None, render_flow_dryrun_box(error=err), err

    fmap: list[dict[str, Any]] | None = None
    if mapping_json_text and mapping_json_text.strip():
        try:
            parsed_m = json.loads(mapping_json_text.strip())
            if isinstance(parsed_m, list):
                fmap = parsed_m
            else:
                err = 'Ánh xạ trường dữ liệu phải là mảng JSON [{"source":..., "target":...}].'
                return None, render_flow_dryrun_box(error=err), err
        except Exception as exc:
            err = f"Cú pháp JSON ánh xạ trường không hợp lệ: {exc}".replace(chr(33), ".")
            return None, render_flow_dryrun_box(error=err), err

    src_t = str(source_type or "REST_API").strip().upper()
    if src_t == "WEBHOOK":
        wh_res = discover_and_prepare_webhook_flow(
            ctx,
            target_dataset_id=ds_int,
            flow_code_hint=flow_code,
            flow_name_hint=flow_name,
            write_mode=str(write_mode or "APPEND"),
            records_json_path=records_json_path or "AUTO",
            field_mapping=fmap,
            auto_create_dataset=True,
        )
        if not wh_res.ok or not wh_res.data:
            err = _format_service_error(wh_res, "Không thể khởi tạo Dataset cho luồng Webhook.")
            return None, render_flow_dryrun_box(error=err), err
        return wh_res.data, render_flow_dryrun_box(dry_data=wh_res.data), None

    if not conn_int:
        err = "Vui lòng chọn Kết nối REST API trước khi khám phá dữ liệu."
        return None, render_flow_dryrun_box(error=err), err

    src_cfg, src_err = _build_rest_source_config_from_inputs(
        endpoint_path=endpoint_path,
        http_method=http_method,
        records_json_path=records_json_path or "AUTO",
        pagination_mode=pagination_mode,
        pagination_location=pagination_location,
        page_param=page_param,
        page_size=page_size,
        max_retries=max_retries,
        concurrency=concurrency,
        next_cursor_path=next_cursor_path,
        query_params_text=query_params_text,
        body_json_text=body_json_text,
    )
    if src_err or src_cfg is None:
        err = src_err or "Cấu hình nguồn REST API không hợp lệ."
        return None, render_flow_dryrun_box(error=err), err

    res = discover_and_prepare_rest_flow(
        ctx,
        api_connector_id=conn_int,
        source_config=src_cfg,
        target_dataset_id=ds_int,
        flow_code_hint=flow_code,
        flow_name_hint=flow_name,
        write_mode=str(write_mode or "APPEND"),
        field_mapping=fmap,
        auto_create_dataset=True,
        preview_limit=5000,
    )
    if not res.ok or not res.data:
        err = _format_service_error(res, "Khám phá dữ liệu REST API thất bại.")
        return None, render_flow_dryrun_box(error=err), err
    return res.data, render_flow_dryrun_box(dry_data=res.data), None


def _build_connector_auth_cfg_dict(
    *,
    connector_id: int | None,
    auth_t: str,
    auth_location: str | None,
    auth_key_name: str | None,
    sec_str: str | None,
    auth_username: str | None,
    auth_token_url: str | None,
    auth_client_id: str | None,
    auth_scope: str | None,
    oauth_client_auth_method: str | None,
    login_url: str | None = None,
    login_method: str | None = None,
    login_content_type: str | None = None,
    login_body: str | None = None,
    token_extract_path: str | None = None,
    session_location: str | None = None,
    session_header_name: str | None = None,
    token_prefix: str | None = None,
) -> dict[str, Any] | None:
    if auth_t == "API_KEY":
        k_clean = str(auth_key_name or "").strip()
        if sec_str or k_clean or not connector_id:
            return {
                "location": str(auth_location or "HEADER").strip().upper(),
                "key_name": k_clean,
                "api_key": sec_str,
            }
    elif auth_t == "BEARER":
        if sec_str or not connector_id:
            return {"token": sec_str}
    elif auth_t == "BASIC":
        u_clean = str(auth_username or "").strip()
        if sec_str or u_clean or not connector_id:
            return {
                "username": u_clean,
                "password": sec_str,
            }
    elif auth_t == "OAUTH2_CLIENT_CREDENTIALS":
        tok_clean = str(auth_token_url or "").strip()
        cid_clean = str(auth_client_id or "").strip()
        sc_clean = str(auth_scope).strip() if auth_scope and str(auth_scope).strip() else None
        cm_clean = str(oauth_client_auth_method or "AUTO").strip().upper()
        if sec_str or tok_clean or cid_clean or not connector_id:
            return {
                "token_url": tok_clean or None,
                "client_id": cid_clean or None,
                "client_secret": sec_str,
                "scope": sc_clean,
                "client_auth_method": cm_clean if cm_clean in ("AUTO", "BASIC", "POST") else "AUTO",
            }
    elif auth_t == "SESSION_TOKEN":
        l_url = str(login_url or "").strip()
        l_body = str(login_body).strip() if login_body and str(login_body).strip() else None
        s_loc = str(session_location or "HEADER").strip().upper()
        s_hdr = str(session_header_name or "").strip() or ("Authorization" if s_loc == "HEADER" else "token")
        t_path = str(token_extract_path or "AUTO").strip() or "AUTO"
        t_pfx = "Bearer " if token_prefix is None else str(token_prefix)
        if l_url or l_body or not connector_id:
            return {
                "location": s_loc if s_loc in ("HEADER", "QUERY") else "HEADER",
                "key_name": s_hdr,
                "login_url": l_url or None,
                "login_method": str(login_method or "POST").strip().upper(),
                "login_content_type": str(login_content_type or "JSON").strip().upper(),
                "login_body": l_body,
                "token_extract_path": t_path,
                "token_prefix": t_pfx,
            }
    return None


def submit_connector_form(
    ctx: Ctx | None,
    *,
    connector_id: int | None,
    code: str | None,
    name: str | None,
    base_url: str | None,
    auth_type: str | None,
    auth_location: str | None,
    auth_key_name: str | None,
    auth_secret_val: str | None,
    auth_username: str | None,
    auth_token_url: str | None,
    auth_client_id: str | None,
    timeout_sec: Any,
    verify_ssl: bool = True,
    allow_private_net: bool = False,
    is_active: bool = True,
    row_version: int | None = None,
    auth_scope: str | None = None,
    oauth_client_auth_method: str | None = None,
    default_headers_text: str | None = None,
    login_url: str | None = None,
    login_method: str | None = None,
    login_content_type: str | None = None,
    login_body: str | None = None,
    token_extract_path: str | None = None,
    session_location: str | None = None,
    session_header_name: str | None = None,
    token_prefix: str | None = None,
) -> tuple[int | None, str | None, dict[str, Any] | None]:
    """Xác thực biểu mẫu Kết nối REST API và gọi create_api_connector / update_api_connector."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None

    auth_t = str(auth_type or "NONE").strip().upper()
    sec_str = str(auth_secret_val).strip() if auth_secret_val and str(auth_secret_val).strip() else None

    auth_cfg = _build_connector_auth_cfg_dict(
        connector_id=connector_id,
        auth_t=auth_t,
        auth_location=auth_location,
        auth_key_name=auth_key_name,
        sec_str=sec_str,
        auth_username=auth_username,
        auth_token_url=auth_token_url,
        auth_client_id=auth_client_id,
        auth_scope=auth_scope,
        oauth_client_auth_method=oauth_client_auth_method,
        login_url=login_url,
        login_method=login_method,
        login_content_type=login_content_type,
        login_body=login_body,
        token_extract_path=token_extract_path,
        session_location=session_location,
        session_header_name=session_header_name,
        token_prefix=token_prefix,
    )

    try:
        t_sec = int(timeout_sec) if timeout_sec is not None and str(timeout_sec).strip() else 30
    except ValueError:
        return None, "Thời gian chờ phải là số nguyên.", None

    parsed_headers: dict[str, str] | None = None
    if default_headers_text is not None:
        clean_dh = default_headers_text.strip()
        if clean_dh:
            try:
                loaded_dh = json.loads(clean_dh)
            except Exception as exc:
                return None, f"Cú pháp Headers mặc định không hợp lệ: {exc}".replace(chr(33), "."), None
            if not isinstance(loaded_dh, dict):
                return None, 'Headers mặc định phải là đối tượng JSON dạng {"Header-Name": "Value"}.', None
            parsed_headers = {str(k): str(v) for k, v in loaded_dh.items() if v is not None}
        else:
            parsed_headers = {}

    common: dict[str, Any] = {
        "name": str(name or "").strip(),
        "base_url": str(base_url or "").strip(),
        "auth_type": auth_t,
        "timeout_sec": t_sec,
        "verify_ssl": bool(verify_ssl),
        "allow_private_net": bool(allow_private_net),
        "is_active": bool(is_active),
    }
    if parsed_headers is not None:
        common["default_headers"] = parsed_headers
    if auth_cfg is not None:
        common["auth_config"] = auth_cfg

    if connector_id:
        res = update_api_connector(ctx, int(connector_id), {**common, "row_version": row_version})
    else:
        res = create_api_connector(ctx, {"code": str(code or "").strip().upper(), **common})

    if not res.ok or not res.data:
        return None, _format_service_error(res, "Không thể lưu kết nối REST API."), None
    return int(res.data["id"]), None, res.data


def run_connector_test_action(
    ctx: Ctx | None,
    connector_id: int | None,
    endpoint_path: str | None = "/",
) -> tuple[Any, str | None]:
    """Kiểm tra kết nối trực tiếp tới REST API Connector đang chọn."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not connector_id:
        msg = "Vui lòng lưu hoặc chọn kết nối API trước khi kiểm tra (hoặc bấm 'Gọi thử & Xem JSON' để thử ngay)."
        return alert_box(msg, tone="crit"), msg
    path_clean = str(endpoint_path or "/").strip() or "/"
    res = test_api_connector(ctx, int(connector_id), endpoint_path=path_clean)
    if not res.ok or not res.data:
        err = _format_service_error(res, "Kiểm tra kết nối thất bại.")
        return alert_box(err, tone="crit"), err
    st_code = res.data.get("status_code")
    ms = res.data.get("elapsed_ms")
    tok_p = res.data.get("resolved_token_path")
    if res.data.get("oauth_token_verified"):
        p_note = f" (Token tại {tok_p})" if tok_p else ""
        ok_msg = f"Kết nối thành công: đã lấy Token xác thực hợp lệ{p_note} (HTTP {st_code}) sau {ms} ms."
        return alert_box(ok_msg, tone="ok"), None
    return alert_box(f"Kết nối thành công: máy chủ phản hồi HTTP {st_code} sau {ms} ms.", tone="ok"), None


def render_json_inspector_modal_content(
    info: dict[str, Any],
    *,
    mode: Literal["connector", "flow"],
) -> Any:
    """Dựng nội dung Modal xem JSON kết quả trả về kèm nút Sao chép JSON và chọn nhanh JSONPath."""
    st_code = info.get("status_code", 200)
    ms = info.get("elapsed_ms", 0)
    url_str = str(info.get("target_url") or "")
    json_txt = str(info.get("json_text") or "{}")

    badges: list[Any] = [
        dmc.Badge(
            f"HTTP {st_code}",
            color="teal" if (isinstance(st_code, int) and 200 <= st_code < 300) else "red",
            variant="light",
            size="sm",
        ),
        dmc.Badge(f"{ms} ms", color="blue", variant="outline", size="sm"),
    ]
    if mode == "connector" and info.get("resolved_token_path"):
        badges.append(
            dmc.Badge(
                f"Token nhận diện tại: {info['resolved_token_path']}",
                color="indigo",
                variant="light",
                size="sm",
            )
        )
    if mode == "flow" and info.get("discovered_records_path"):
        badges.append(
            dmc.Badge(
                f"Mảng bản ghi: {info['discovered_records_path']} ({info.get('record_count', 0)} dòng)",
                color="indigo",
                variant="light",
                size="sm",
            )
        )

    picker_row: Any = None
    if mode == "connector":
        cands = info.get("token_candidates") or []
        if cands:
            btns = [
                button_subtle(
                    f"Dùng {c['path']} ({c['preview']})",
                    id={"type": "ig-apply-token-path-btn", "path": str(c["path"])},
                    icon="lucide:check",
                    size="xs",
                )
                for c in cands[:6]
            ]
            picker_row = dmc.Stack(
                gap=4,
                children=[
                    dmc.Text(
                        "Bấm chọn trường chứa Token bên dưới để gán tự động vào ô Đường dẫn lấy Token:",
                        size="xs",
                        c="dimmed",
                    ),
                    dmc.Group(gap=6, wrap="wrap", children=btns),
                ],
            )
    elif mode == "flow":
        disc_p = info.get("discovered_records_path")
        if disc_p:
            picker_row = dmc.Group(
                gap=8,
                align="center",
                children=[
                    dmc.Text("Đường dẫn mảng bản ghi phát hiện được:", size="xs", c="dimmed"),
                    button_subtle(
                        f"Áp dụng JSONPath {disc_p}",
                        id={"type": "ig-apply-records-path-btn", "path": str(disc_p)},
                        icon="lucide:check",
                        size="xs",
                    ),
                ],
            )

    top_bar = dmc.Group(
        justify="space-between",
        align="center",
        wrap="wrap",
        gap="xs",
        children=[
            dmc.Group(gap=8, wrap="wrap", align="center", children=badges),
            button_subtle(
                "Sao chép JSON",
                id="ig-json-copy-btn",
                icon="lucide:copy",
                size="xs",
            ),
        ],
    )

    children_nodes: list[Any] = [
        top_bar,
        dmc.Text(url_str, size="xs", c="dimmed", className="ig-mono"),
    ]
    if picker_row is not None:
        children_nodes.append(picker_row)
    children_nodes.append(
        html.Pre(
            json_txt,
            id="ig-json-modal-pre",
            className="ig-json-modal-pre",
        )
    )
    return dmc.Stack(gap="xs", children=children_nodes)


def submit_inbound_endpoint_form(
    ctx: Ctx | None,
    *,
    endpoint_id: int | None,
    code: str | None,
    name: str | None,
    flow_id: Any,
    auth_mode: str | None,
    signature_header: str | None,
    timestamp_header: str | None,
    max_payload_bytes: Any,
    custom_secret: str | None,
    is_active: bool = True,
    row_version: int | None = None,
) -> tuple[int | None, str | None, dict[str, Any] | None, str | None]:
    """Xác thực biểu mẫu Inbound Webhook và trả (id, err, data, plain_secret_once)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None, None

    try:
        fid = _opt_positive_int(flow_id)
        max_b = (
            int(max_payload_bytes) if max_payload_bytes is not None and str(max_payload_bytes).strip() else 5_242_880
        )
    except ValueError:
        return None, "Luồng đích và giới hạn dung lượng phải là số hợp lệ.", None, None

    if not fid:
        return None, "Vui lòng chọn Luồng tích hợp xử lý dữ liệu cho cổng Webhook.", None, None

    sec_clean = str(custom_secret).strip() if custom_secret and str(custom_secret).strip() else None
    common: dict[str, Any] = {
        "name": str(name or "").strip(),
        "flow_id": fid,
        "auth_mode": str(auth_mode or "HMAC_SHA256").strip().upper(),
        "signature_header": str(signature_header or "X-Webhook-Signature").strip() or "X-Webhook-Signature",
        "timestamp_header": str(timestamp_header or "X-Webhook-Timestamp").strip() or "X-Webhook-Timestamp",
        "max_payload_bytes": max_b,
        "is_active": bool(is_active),
    }
    if sec_clean:
        common["secret"] = sec_clean

    if endpoint_id:
        res = update_webhook_endpoint(ctx, int(endpoint_id), {**common, "row_version": row_version})
    else:
        res = create_webhook_endpoint(ctx, {"code": str(code or "").strip().upper(), **common})

    if not res.ok or not res.data:
        return None, (res.message or "Không thể lưu cổng Inbound Webhook.").replace(chr(33), "."), None, None
    data = dict(res.data)
    plain_once = data.pop("plain_secret", None)
    return int(data["id"]), None, data, (str(plain_once) if plain_once else None)


def rotate_inbound_secret_action(ctx: Ctx | None, endpoint_id: int | None) -> tuple[str | None, str | None]:
    """Xoay khóa bí mật cổng Inbound Webhook và trả khóa mới 1 lần."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not endpoint_id:
        return None, "Vui lòng chọn cổng Webhook cần xoay khóa."
    res = rotate_webhook_secret(ctx, int(endpoint_id))
    if not res.ok or not res.data:
        return None, (res.message or "Không thể xoay khóa bí mật.").replace(chr(33), ".")
    return str(res.data.get("plain_secret") or ""), None


def replay_inbox_action(ctx: Ctx | None, inbox_id: int | None) -> tuple[bool, str]:
    """Đưa bản ghi Inbox FAILED về trạng thái PENDING để phát lại."""
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not inbox_id:
        return False, "Thiếu mã sự kiện Inbox."
    res = replay_webhook_inbox_item(ctx, int(inbox_id))
    if not res.ok or not res.data:
        return False, (res.message or "Không thể phát lại sự kiện Inbox.").replace(chr(33), ".")
    return True, f"Đã chuyển sự kiện Inbox #{inbox_id} về trạng thái PENDING để xử lý lại."


def submit_outbound_sub_form(
    ctx: Ctx | None,
    *,
    sub_id: int | None,
    code: str | None,
    name: str | None,
    target_url: str | None,
    events: list[str] | None,
    timeout_sec: Any,
    max_retries: Any,
    filter_template_id: Any,
    filter_dataset_id: Any,
    custom_secret: str | None,
    allow_private_net: bool = False,
    is_active: bool = True,
    row_version: int | None = None,
    dest_auth_type: str | None = "NONE",
    api_connector_id: Any = None,
    dest_header_name: str | None = None,
    dest_username: str | None = None,
    dest_secret: str | None = None,
    custom_headers_text: str | None = None,
    payload_mode: str | None = "STANDARD",
    payload_template: str | None = None,
    filter_report_id: Any = None,
    filter_field_equals_text: str | None = None,
) -> tuple[int | None, str | None, dict[str, Any] | None, str | None]:
    """Xác thực biểu mẫu Outbound Subscription (chỉ ADMIN) và trả (id, err, data, plain_secret_once)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn.", None, None

    try:
        t_sec = int(timeout_sec) if timeout_sec is not None and str(timeout_sec).strip() else 10
        m_ret = int(max_retries) if max_retries is not None and str(max_retries).strip() else 5
        f_tid = _opt_positive_int(filter_template_id)
        f_did = _opt_positive_int(filter_dataset_id)
        f_rid = _opt_positive_int(filter_report_id)
        conn_int = _opt_positive_int(api_connector_id)
    except ValueError:
        return None, "Tham số thời gian chờ, số lần thử, kết nối API hoặc bộ lọc phải là số nguyên hợp lệ.", None, None

    ev_list = [str(e).strip().upper() for e in (events or []) if str(e).strip()]
    if not ev_list:
        return None, "Vui lòng chọn ít nhất một sự kiện Outbound Webhook.", None, None

    parsed_field_equals: dict[str, str] | None = None
    if filter_field_equals_text is not None and str(filter_field_equals_text).strip():
        try:
            parsed_field_equals = parse_field_equals_text(str(filter_field_equals_text))
        except ValueError as exc:
            return None, str(exc).replace(chr(33), "."), None, None

    ev_filter: dict[str, Any] | None = None
    if f_tid or f_did or f_rid or parsed_field_equals:
        ev_filter = {}
        if f_tid:
            ev_filter["template_id"] = f_tid
        if f_did:
            ev_filter["dataset_id"] = f_did
        if f_rid:
            ev_filter["report_id"] = f_rid
        if parsed_field_equals:
            ev_filter["field_equals"] = parsed_field_equals

    d_auth_t = str(dest_auth_type or "NONE").strip().upper()
    d_sec_clean = str(dest_secret).strip() if dest_secret and str(dest_secret).strip() else None
    d_hdr_clean = str(dest_header_name or "").strip() or "X-API-Key"
    d_usr_clean = str(dest_username or "").strip() or None

    dest_cfg: dict[str, Any] | None = None
    if d_auth_t == "API_KEY":
        dest_cfg = {"header_name": d_hdr_clean}
        if d_sec_clean:
            dest_cfg["api_key"] = d_sec_clean
    elif d_auth_t == "BEARER":
        dest_cfg = {}
        if d_sec_clean:
            dest_cfg["token"] = d_sec_clean
    elif d_auth_t == "BASIC":
        dest_cfg = {"username": d_usr_clean}
        if d_sec_clean:
            dest_cfg["password"] = d_sec_clean

    parsed_custom_hdrs: dict[str, str] | None = None
    if custom_headers_text is not None and custom_headers_text.strip():
        try:
            loaded_ch = json.loads(custom_headers_text.strip())
        except Exception as exc:
            return None, f"Cú pháp Headers bổ sung không hợp lệ: {exc}".replace(chr(33), "."), None, None
        if not isinstance(loaded_ch, dict):
            return None, 'Headers bổ sung phải là đối tượng JSON dạng {"Header-Name": "Value"}.', None, None
        parsed_custom_hdrs = {str(k): str(v) for k, v in loaded_ch.items() if v is not None}

    p_mode_clean = str(payload_mode or "STANDARD").strip().upper()
    p_tpl_clean = (
        str(payload_template).strip()
        if (p_mode_clean == "CUSTOM_JSON" and payload_template is not None and str(payload_template).strip())
        else None
    )
    sec_clean = str(custom_secret).strip() if custom_secret and str(custom_secret).strip() else None
    common: dict[str, Any] = {
        "name": str(name or "").strip(),
        "target_url": str(target_url or "").strip(),
        "events": ev_list,
        "dest_auth_type": d_auth_t,
        "api_connector_id": conn_int if d_auth_t == "CONNECTOR" else None,
        "payload_mode": p_mode_clean,
        "payload_template": p_tpl_clean,
        "event_filter": ev_filter,
        "timeout_sec": t_sec,
        "max_retries": m_ret,
        "allow_private_net": bool(allow_private_net),
        "is_active": bool(is_active),
    }
    if dest_cfg is not None:
        common["dest_auth_config"] = dest_cfg
    if parsed_custom_hdrs is not None:
        common["custom_headers"] = parsed_custom_hdrs
    if sec_clean:
        common["secret"] = sec_clean

    if sub_id:
        res = update_webhook_subscription(ctx, int(sub_id), {**common, "row_version": row_version})
    else:
        res = create_webhook_subscription(ctx, {"code": str(code or "").strip().upper(), **common})

    if not res.ok or not res.data:
        return None, _format_service_error(res, "Không thể lưu đăng ký Outbound Webhook."), None, None
    data = dict(res.data)
    plain_once = data.pop("plain_secret", None)
    return int(data["id"]), None, data, (str(plain_once) if plain_once else None)


def rotate_outbound_secret_action(ctx: Ctx | None, sub_id: int | None) -> tuple[str | None, str | None]:
    """Xoay khóa bí mật Outbound Webhook (chỉ ADMIN)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not sub_id:
        return None, "Vui lòng chọn đăng ký Outbound cần xoay khóa."
    res = rotate_subscription_secret(ctx, int(sub_id))
    if not res.ok or not res.data:
        return None, (res.message or "Không thể xoay khóa bí mật.").replace(chr(33), ".")
    return str(res.data.get("plain_secret") or ""), None


def delete_outbound_sub_action(ctx: Ctx | None, sub_id: int | None) -> tuple[bool, str]:
    """Xóa đăng ký Outbound Webhook (chỉ ADMIN)."""
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not sub_id:
        return False, "Vui lòng chọn đăng ký Outbound cần xóa."
    res = delete_webhook_subscription(ctx, int(sub_id))
    if not res.ok:
        return False, (res.message or "Không thể xóa đăng ký Outbound.").replace(chr(33), ".")
    return True, "Đã xóa đăng ký Outbound Webhook và dọn hàng đợi Outbox liên quan."


def ping_outbound_sub_action(ctx: Ctx | None, sub_id: int | None) -> tuple[Any, str | None]:
    """Gửi bản tin thử WEBHOOK_PING có ký HMAC tới địa chỉ đăng ký (chỉ ADMIN)."""
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not sub_id:
        msg = "Vui lòng lưu hoặc chọn đăng ký Outbound trước khi Ping thử."
        return alert_box(msg, tone="crit"), msg
    res = ping_webhook_subscription(ctx, int(sub_id))
    if not res.ok or not res.data:
        err = (res.message or "Ping thử thất bại.").replace(chr(33), ".")
        return alert_box(err, tone="crit"), err
    ok_2xx = bool(res.data.get("ok_delivery"))
    http_st = res.data.get("http_status")
    err_txt = str(res.data.get("error") or "").replace(chr(33), ".")
    if ok_2xx:
        return alert_box(
            f"Ping thành công: đích nhận đã xác nhận HTTP {http_st} (có chữ ký X-ReconHub-Signature).", tone="ok"
        ), None
    fail_msg = f"Ping không thành công (HTTP {http_st or 'N/A'}): {err_txt or 'Đích từ chối bản tin.'}"
    return alert_box(fail_msg, tone="crit"), fail_msg


def retry_outbox_action(ctx: Ctx | None, outbox_id: int | None) -> tuple[bool, str]:
    """Đặt lại bản tin Outbox về trạng thái PENDING để worker gửi lại ngay (chỉ ADMIN)."""
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not outbox_id:
        return False, "Thiếu mã bản tin Outbox."
    res = retry_outbox_item(ctx, int(outbox_id))
    if not res.ok:
        return False, (res.message or "Không thể gửi lại bản tin Outbox.").replace(chr(33), ".")
    return True, f"Đã đặt lại bản tin Outbox #{outbox_id} về trạng thái PENDING."


# ─── Option Helpers ──────────────────────────────────────────────────────────


def _load_select_options(ctx: Ctx) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    ds_res = list_active_dataset_options(ctx)
    ds_opts = [
        {"label": f"{d['code']} — {d['name']} ({d['table_name']})", "value": str(d["id"])}
        for d in (ds_res.data or [] if ds_res.ok else [])
    ]
    conn_res = list_api_connectors(ctx, include_inactive=True)
    conn_opts = [
        {"label": f"{c['code']} — {c['name']}", "value": str(c["id"])}
        for c in (conn_res.data or [] if conn_res.ok else [])
    ]
    fl_res = list_integration_flows(ctx, include_inactive=True)
    flow_opts = [
        {"label": f"{f['code']} — {f['name']} ({f['write_mode']})", "value": str(f["id"])}
        for f in (fl_res.data or [] if fl_res.ok else [])
    ]
    return ds_opts, conn_opts, flow_opts


def _load_report_options(ctx: Ctx) -> list[dict[str, str]]:
    """Nạp danh sách báo cáo từ service hiện có cho bộ lọc Outbound Webhook."""
    rpt_res = list_reports(ctx)
    if not rpt_res.ok or not rpt_res.data:
        return []
    return [
        {"label": f"{r['code']} — {r['name']}", "value": str(r["id"])}
        for r in rpt_res.data
    ]


def _load_outbound_event_catalog(
    ctx: Ctx | None,
    *,
    extra_events: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Nạp danh mục sự kiện Outbound gom nhóm từ service (fallback về catalog tĩnh, bổ sung sự kiện đã lưu nếu thiếu)."""
    raw_groups: list[dict[str, Any]] | None = None
    if ctx is not None:
        ev_res = list_available_webhook_events(ctx)
        if ev_res.ok and ev_res.data:
            raw_groups = ev_res.data
    if not raw_groups:
        raw_groups = build_grouped_event_catalog()

    groups: list[dict[str, Any]] = []
    seen: set[str] = set()
    for grp in raw_groups:
        grp_name = str(grp.get("group") or "")
        grp_items: list[dict[str, str]] = []
        for it in grp.get("items") or []:
            val = str(it.get("value") or "").strip().upper()
            if not val or val in seen:
                continue
            seen.add(val)
            grp_items.append({"value": val, "label": str(it.get("label") or val)})
        if grp_items:
            groups.append({"group": grp_name, "items": grp_items})

    if extra_events:
        custom_items: list[dict[str, str]] = []
        for raw_ev in extra_events:
            ev = str(raw_ev or "").strip().upper()
            if not ev or ev in seen:
                continue
            seen.add(ev)
            custom_items.append({"value": ev, "label": _OUTBOUND_PREVIEW_LABEL_MAP.get(ev, ev)})
        if custom_items:
            groups.append({"group": "Sự kiện đã lưu khác", "items": custom_items})

    return groups


def build_outbound_preview_event_options(selected_events: Sequence[str] | None = None) -> list[dict[str, str]]:
    """Dựng danh sách sự kiện mẫu cho hộp thoại Xem trước JSON (gồm sự kiện đang chọn và các sự kiện phổ biến)."""
    ordered_codes: list[str] = []
    seen: set[str] = set()
    for raw_ev in list(selected_events or []) + list(OUTBOUND_PREVIEW_DEFAULT_EVENTS):
        ev = str(raw_ev or "").strip().upper()
        if not ev or ev in seen:
            continue
        seen.add(ev)
        ordered_codes.append(ev)
    return [{"value": code, "label": _OUTBOUND_PREVIEW_LABEL_MAP.get(code, code)} for code in ordered_codes]


def render_outbound_preview_body(data: dict[str, Any]) -> Any:
    """Dựng nội dung động trong Modal Xem trước JSON Outbound (badge, gợi ý biến và khối JSON)."""
    resolved_ev = str(data.get("sample_event_type") or "INGEST_COMPLETED")
    hints = list(data.get("variable_hints") or get_event_variable_hints(resolved_ev))
    hint_note = (
        f"Các biến khả dụng: {', '.join(hints)} "
        "(hỗ trợ giá trị mặc định sau dấu |, ví dụ {{data.row_count | 0}})."
    )
    return dmc.Stack(
        gap="xs",
        children=[
            dmc.Group(
                gap=8,
                wrap="wrap",
                children=[
                    dmc.Badge(f"Chế độ: {data['payload_mode']}", color="indigo", variant="light", size="sm"),
                    dmc.Badge(f"Sự kiện mẫu: {resolved_ev}", color="teal", variant="light", size="sm"),
                ],
            ),
            dmc.Text(hint_note, id="ig-out-preview-hints", size="xs", c="dimmed", className="ig-mono"),
            html.Pre(
                str(data.get("json_text") or "{}"),
                id="ig-json-modal-pre",
                className="ig-json-modal-pre",
            ),
        ],
    )


def render_outbound_preview_modal_content(
    data: dict[str, Any],
    *,
    selected_events: Sequence[str] | None = None,
    active_event: str | None = None,
) -> Any:
    """Dựng toàn bộ hộp thoại Xem trước JSON Outbound kèm bộ chọn sự kiện mẫu."""
    eff_event = str(active_event or data.get("sample_event_type") or "INGEST_COMPLETED").strip().upper()
    preview_opts = build_outbound_preview_event_options([eff_event, *(selected_events or [])])
    return dmc.Stack(
        gap="xs",
        children=[
            dmc.Grid(
                gutter="xs",
                align="flex-end",
                children=[
                    dmc.GridCol(
                        span=9,
                        children=dmc.Select(
                            id="ig-out-preview-event-select",
                            label="Sự kiện mẫu",
                            data=preview_opts,
                            value=eff_event,
                            searchable=True,
                            clearable=False,
                            size="xs",
                        ),
                    ),
                    dmc.GridCol(
                        span=3,
                        children=dmc.Group(
                            justify="flex-end",
                            children=button_subtle(
                                "Sao chép JSON",
                                id="ig-json-copy-btn",
                                icon="lucide:copy",
                                size="xs",
                                style={"whiteSpace": "nowrap"},
                            ),
                        ),
                    ),
                ],
            ),
            html.Div(
                id="ig-out-preview-body",
                children=render_outbound_preview_body(data),
            ),
        ],
    )


# ─── Page Layout ─────────────────────────────────────────────────────────────


def layout() -> Any:
    """Layout chính của màn hình Luồng tích hợp (/integrations)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ig-gate-wrap",
            children=[
                dcc.Location(id="ig-gate-redirect", href=gate),
                alert_box("Bạn không có quyền truy cập trang Luồng tích hợp.", tone="crit"),
            ],
        )

    assert ctx is not None
    can_edit = _can_edit_integrations(ctx)
    admin_flag = is_admin(ctx)

    ds_opts, conn_opts, flow_opts = _load_select_options(ctx)
    report_opts = _load_report_options(ctx)
    out_event_catalog = _load_outbound_event_catalog(ctx)

    flows_res = list_integration_flows(ctx)
    flows = flows_res.data if (flows_res.ok and flows_res.data is not None) else []
    flows_err = None if flows_res.ok else flows_res.message

    conns_res = list_api_connectors(ctx)
    conns = conns_res.data if (conns_res.ok and conns_res.data is not None) else []
    conns_err = None if conns_res.ok else conns_res.message

    in_res = list_webhook_endpoints(ctx)
    in_eps = in_res.data if (in_res.ok and in_res.data is not None) else []
    in_err = None if in_res.ok else in_res.message

    inbox_res = list_webhook_inbox(ctx, limit=50)
    inbox_rows = inbox_res.data if (inbox_res.ok and inbox_res.data is not None) else []
    inbox_err = None if inbox_res.ok else inbox_res.message

    out_res = list_webhook_subscriptions(ctx)
    out_subs = out_res.data if (out_res.ok and out_res.data is not None) else []
    out_err = None if out_res.ok else out_res.message

    outbox_res = list_webhook_outbox(ctx, limit=50)
    outbox_rows = outbox_res.data if (outbox_res.ok and outbox_res.data is not None) else []
    outbox_err = None if outbox_res.ok else outbox_res.message

    exec_res = list_flow_executions(ctx, limit=50)
    exec_rows = exec_res.data if (exec_res.ok and exec_res.data is not None) else []
    exec_err = None if exec_res.ok else exec_res.message

    init_selected_batch_id = int(exec_rows[0]["id"]) if exec_rows else None
    init_exec_detail = (
        _load_execution_detail_safe(ctx, init_selected_batch_id, exec_rows) if init_selected_batch_id else None
    )
    init_reqlogs = _normalize_reqlog_grid_rows((init_exec_detail or {}).get("request_logs"))

    init_ds_view, init_ds_payload = render_dataset_preview_section(dataset_selected=False)

    jobs_fn = getattr(ig_flow_mod, "list_running_flow_jobs", None)
    jobs_res = jobs_fn(ctx) if callable(jobs_fn) else None
    init_jobs = jobs_res.data if (jobs_res is not None and jobs_res.ok and jobs_res.data is not None) else []
    init_jobs_err = None if (jobs_res is None or jobs_res.ok) else jobs_res.message
    init_orphan_cnt = sum(1 for j in init_jobs if j.get("job_state") == "ORPHANED")

    return html.Div(
        id="ig-page-root",
        className="ig-page-root",
        children=[
            # Stores chỉ lưu ID, bộ đếm làm mới và payload lưới — tuyệt đối không lưu secret
            dcc.Store(id="ig-flow-selected-id", data=None),
            dcc.Store(id="ig-flow-row-version", data=None),
            dcc.Store(id="ig-conn-selected-id", data=None),
            dcc.Store(id="ig-conn-row-version", data=None),
            dcc.Store(id="ig-in-selected-id", data=None),
            dcc.Store(id="ig-in-row-version", data=None),
            dcc.Store(id="ig-out-selected-id", data=None),
            dcc.Store(id="ig-out-row-version", data=None),
            dcc.Store(id="ig-refresh-seq", data=0),
            dcc.Store(id="ig-active-run-batch-id", data=None),
            dcc.Store(id="ig-selected-batch-id", data=init_selected_batch_id),
            dcc.Store(id="ig-grid-action-store", data=None),
            dcc.Store(id="ig-json-copy-done", data=None),
            dcc.Store(
                id="ig-dryrun-grid-store",
                data={"gridType": "dynamic_rows", "columns": [], "rows": []},
            ),
            dcc.Store(
                id="ig-dataset-grid-store",
                data=init_ds_payload,
            ),
            dcc.Store(
                id="ig-execs-grid-store",
                data={
                    "gridType": "executions",
                    "rows": _normalize_exec_grid_rows(exec_rows),
                    "selectedBatchId": init_selected_batch_id,
                },
            ),
            dcc.Store(
                id="ig-reqlogs-grid-store",
                data={
                    "gridType": "request_logs",
                    "rows": init_reqlogs,
                },
            ),
            dcc.Store(
                id="ig-inbox-grid-store",
                data={
                    "gridType": "inbound_inbox",
                    "rows": _normalize_inbox_grid_rows(inbox_rows),
                    "canAction": can_edit,
                },
            ),
            dcc.Store(
                id="ig-outbox-grid-store",
                data={
                    "gridType": "outbound_outbox",
                    "rows": _normalize_outbox_grid_rows(outbox_rows),
                    "canAction": admin_flag,
                },
            ),
            dcc.Store(
                id="ig-jobs-grid-store",
                data={
                    "gridType": "running_jobs",
                    "rows": _normalize_running_job_rows(init_jobs),
                    "canAction": can_edit,
                },
            ),
            dcc.Interval(id="ig-run-poll-interval", interval=1000, disabled=True),
            dcc.Interval(id="ig-jobs-poll-interval", interval=2000, disabled=True),
            html.Div(id="ig-tabulator-mount-sink", className="ig-hidden"),
            dmc.NotificationContainer(id="ig-toast-slot", position="top-right", **{"aria-live": "polite"}),
            page_header(
                title="Luồng tích hợp",
                subtitle="Quản trị kết nối REST API, chế độ ghi riêng theo từng nguồn vào Dataset, cổng Inbound và Outbound Webhook",
                actions=[
                    button_subtle(
                        "Làm mới toàn trang",
                        id="ig-global-refresh-btn",
                        icon="lucide:refresh-cw",
                        size="xs",
                    ),
                ],
                mb=0,
            ),
            dmc.Tabs(
                id="ig-main-tabs",
                value="flows",
                className="ig-tabs-root",
                children=[
                    dmc.TabsList(
                        className="ig-tabs-list",
                        children=[
                            dmc.TabsTab(
                                "Luồng tích hợp",
                                value="flows",
                                leftSection=DashIconify(icon="lucide:workflow", width=14),
                            ),
                            dmc.TabsTab(
                                "Tiến trình đang chạy",
                                value="jobs",
                                leftSection=DashIconify(icon="lucide:activity", width=14),
                                rightSection=html.Span(
                                    id="ig-jobs-count-badge",
                                    children=_render_jobs_tab_badge(len(init_jobs), init_orphan_cnt),
                                ),
                            ),
                            dmc.TabsTab(
                                "Kết nối REST API",
                                value="connectors",
                                leftSection=DashIconify(icon="lucide:plug", width=14),
                            ),
                            dmc.TabsTab(
                                "Inbound Webhooks",
                                value="inbound",
                                leftSection=DashIconify(icon="lucide:webhook", width=14),
                            ),
                            dmc.TabsTab(
                                "Outbound Webhooks",
                                value="outbound",
                                leftSection=DashIconify(icon="lucide:send", width=14),
                            ),
                        ],
                    ),
                    # ─── TAB 1: LUỒNG TÍCH HỢP ──────────────────────────────
                    dmc.TabsPanel(
                        value="flows",
                        className="ig-tab-panel",
                        children=html.Div(
                            className="ig-split",
                            children=[
                                html.Div(
                                    className="ig-master",
                                    children=[
                                        html.Div(
                                            className="ig-master-toolbar",
                                            children=dmc.Stack(
                                                gap=6,
                                                children=[
                                                    button_primary(
                                                        "Tạo luồng mới",
                                                        id="ig-flow-new-btn",
                                                        icon="lucide:plus",
                                                        size="xs",
                                                        fullWidth=True,
                                                        disabled=not can_edit,
                                                    ),
                                                    dmc.TextInput(
                                                        id="ig-flow-search",
                                                        placeholder="Lọc theo mã hoặc tên luồng...",
                                                        leftSection=DashIconify(icon="lucide:search", width=14),
                                                        size="xs",
                                                        **{"aria-label": "Tìm kiếm luồng tích hợp"},
                                                    ),
                                                ],
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-flow-list",
                                            className="ig-master-scroll",
                                            children=render_flow_master_list(flows, error=flows_err),
                                        ),
                                    ],
                                ),
                                html.Div(
                                    className="ig-detail",
                                    children=[
                                        html.Div(
                                            className="ig-detail-bar",
                                            children=dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                wrap="wrap",
                                                gap="xs",
                                                children=[
                                                    dmc.Text(
                                                        "",
                                                        id="ig-flow-form-title",
                                                        size="sm",
                                                        fw=700,
                                                        className="ig-mono",
                                                    ),
                                                    dmc.Group(
                                                        gap=6,
                                                        children=[
                                                            button_subtle(
                                                                "Xem JSON gốc",
                                                                id="ig-flow-inspect-json-btn",
                                                                icon="lucide:braces",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Khám phá & Tự tạo Dataset",
                                                                id="ig-flow-discover-btn",
                                                                icon="lucide:wand-sparkles",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Dry-run 20 dòng",
                                                                id="ig-flow-dryrun-btn",
                                                                icon="lucide:eye",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Chạy ngay",
                                                                id="ig-flow-run-now-btn",
                                                                icon="lucide:play",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_primary(
                                                                "Lưu luồng",
                                                                id="ig-flow-save-btn",
                                                                icon="lucide:save",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-flow-progress-wrap",
                                            className="ig-progress-wrap",
                                            style={"display": "none"},
                                            **{"aria-live": "polite"},  # type: ignore[arg-type]
                                            children=dmc.Stack(
                                                gap=4,
                                                children=[
                                                    dmc.Group(
                                                        justify="space-between",
                                                        align="center",
                                                        gap="xs",
                                                        children=[
                                                            dmc.Group(
                                                                gap=6,
                                                                align="center",
                                                                children=[
                                                                    DashIconify(icon="lucide:loader", width=14),
                                                                    dmc.Text(
                                                                        "Đang khởi tạo tiến trình...",
                                                                        id="ig-flow-progress-text",
                                                                        size="xs",
                                                                        fw=600,
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Badge(
                                                                "Đang chạy nền",
                                                                id="ig-flow-progress-badge",
                                                                size="xs",
                                                                color="blue",
                                                                variant="light",
                                                            ),
                                                        ],
                                                    ),
                                                    dmc.Progress(
                                                        id="ig-flow-progress-bar",
                                                        value=0,
                                                        animated=True,
                                                        striped=True,
                                                        size="md",
                                                    ),
                                                ],
                                            ),
                                        ),
                                        dmc.Tabs(
                                            id="ig-flow-subtabs",
                                            value="config",
                                            className="ig-subtabs-root",
                                            children=[
                                                dmc.TabsList(
                                                    className="ig-subtabs-list",
                                                    children=[
                                                        dmc.TabsTab(
                                                            "Cấu hình luồng",
                                                            value="config",
                                                            leftSection=DashIconify(
                                                                icon="lucide:sliders-horizontal", width=13
                                                            ),
                                                        ),
                                                        dmc.TabsTab(
                                                            "Dữ liệu Dataset",
                                                            value="dataset",
                                                            leftSection=DashIconify(icon="lucide:database", width=13),
                                                        ),
                                                        dmc.TabsTab(
                                                            "Lịch sử thực thi",
                                                            value="history",
                                                            leftSection=DashIconify(icon="lucide:history", width=13),
                                                        ),
                                                        dmc.TabsTab(
                                                            "Dry-run",
                                                            value="dryrun",
                                                            leftSection=DashIconify(icon="lucide:eye", width=13),
                                                        ),
                                                    ],
                                                ),
                                                # Sub-tab 1: Cấu hình luồng
                                                dmc.TabsPanel(
                                                    value="config",
                                                    className="ig-subtab-panel ig-subtab-config",
                                                    children=html.Div(
                                                        className="ig-section-box",
                                                        children=dmc.Stack(
                                                            gap=6,
                                                            children=[
                                                                dmc.Grid(
                                                                    columns=24,
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=6,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-code",
                                                                                label="Mã luồng *",
                                                                                placeholder="VD: FLOW_SALES_API",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=10,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-name",
                                                                                label="Tên luồng tích hợp *",
                                                                                placeholder="VD: Đồng bộ đơn hàng từ ERP",
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=8,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-source-type",
                                                                                label="Loại nguồn dữ liệu *",
                                                                                data=SOURCE_TYPE_OPTIONS,
                                                                                value="REST_API",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                                dmc.Grid(
                                                                    columns=24,
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=8,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-connector-id",
                                                                                label="Kết nối REST API",
                                                                                placeholder="Chọn API Connector...",
                                                                                data=conn_opts,
                                                                                searchable=True,
                                                                                clearable=True,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=8,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-dataset-id",
                                                                                label="Dataset đích",
                                                                                placeholder="Chọn hoặc để trống rồi bấm Khám phá & Tự tạo Dataset...",
                                                                                data=ds_opts,
                                                                                searchable=True,
                                                                                clearable=True,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=8,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-write-mode",
                                                                                label="Chế độ ghi nguồn dữ liệu *",
                                                                                data=WRITE_MODE_OPTIONS,
                                                                                value="APPEND",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                                dmc.Grid(
                                                                    columns=24,
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=5,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-dedup-policy",
                                                                                label="Khử trùng trong lô",
                                                                                data=DEDUP_POLICY_OPTIONS,
                                                                                value="LAST_WINS",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=6,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-range-mode",
                                                                                label="Chế độ khoảng kỳ",
                                                                                data=RANGE_MODE_OPTIONS,
                                                                                value="PAYLOAD_MIN_MAX",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=6,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-records-path",
                                                                                label="Đường dẫn mảng bản ghi",
                                                                                value="AUTO",
                                                                                placeholder="AUTO hoặc $.data / $.items",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=7,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-mapping-json",
                                                                                label="Ánh xạ trường dữ liệu",
                                                                                placeholder='Để trống tự khớp tên cột hoặc [{"source":"$.id","target":"TXN_ID"}]',
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                                html.Div(
                                                                    id="ig-flow-rest-advanced",
                                                                    children=dmc.Stack(
                                                                        gap=6,
                                                                        children=[
                                                                            dmc.Grid(
                                                                                columns=24,
                                                                                gutter="xs",
                                                                                children=[
                                                                                    dmc.GridCol(
                                                                                        span=4,
                                                                                        children=dmc.Select(
                                                                                            id="ig-flow-http-method",
                                                                                            label="Phương thức HTTP",
                                                                                            data=HTTP_METHOD_OPTIONS,
                                                                                            value="GET",
                                                                                            clearable=False,
                                                                                            size="xs",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=6,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-endpoint-path",
                                                                                            label="Đường dẫn API tương đối",
                                                                                            value="/",
                                                                                            placeholder="/v1/orders",
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=5,
                                                                                        children=dmc.Select(
                                                                                            id="ig-flow-pagination-mode",
                                                                                            label="Phân trang tự động",
                                                                                            data=PAGINATION_MODE_OPTIONS,
                                                                                            value="NONE",
                                                                                            clearable=False,
                                                                                            size="xs",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=5,
                                                                                        children=dmc.Select(
                                                                                            id="ig-flow-pagination-loc",
                                                                                            label="Vị trí tham số phân trang",
                                                                                            data=PAGINATION_LOC_OPTIONS,
                                                                                            value="AUTO",
                                                                                            clearable=False,
                                                                                            size="xs",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=4,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-page-param",
                                                                                            label="Tham số trang",
                                                                                            value="page",
                                                                                            placeholder="page_number",
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                ],
                                                                            ),
                                                                            dmc.Grid(
                                                                                columns=24,
                                                                                gutter="xs",
                                                                                children=[
                                                                                    dmc.GridCol(
                                                                                        span=4,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-max-retries",
                                                                                            label="Số lần thử lại khi lỗi",
                                                                                            value="5",
                                                                                            placeholder="0..10",
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=4,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-concurrency",
                                                                                            label="Số luồng song song",
                                                                                            value="5",
                                                                                            placeholder="1..20",
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=5,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-next-cursor-path",
                                                                                            label="Đường dẫn điều kiện phân trang",
                                                                                            placeholder="$.pagination.has_next hoặc $.meta.next_cursor",
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=4,
                                                                                        children=dmc.TextInput(
                                                                                            id="ig-flow-query-params",
                                                                                            label="Tham số truy vấn bổ sung",
                                                                                            placeholder='{"org":"VN01","from":"{{from_date}}"}',
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=7,
                                                                                        children=dmc.Textarea(
                                                                                            id="ig-flow-body-json",
                                                                                            label="Nội dung gửi lên",
                                                                                            placeholder='Gửi nguyên vẹn JSON cấu hình — VD: {"operating_unit": "NDV", "page_number": 1, "page_size": 200}',
                                                                                            autosize=True,
                                                                                            minRows=1,
                                                                                            maxRows=2,
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                ],
                                                                            ),
                                                                        ],
                                                                    ),
                                                                ),
                                                                dmc.Grid(
                                                                    columns=24,
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=4,
                                                                            children=html.Div(
                                                                                className="rh-inline-switch-cell",
                                                                                children=dmc.Switch(
                                                                                    id="ig-flow-schedule-enabled",
                                                                                    label="Bật lịch chạy",
                                                                                    checked=False,
                                                                                    size="xs",
                                                                                ),
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=4,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-cron-expr",
                                                                                label="Biểu thức lịch chạy",
                                                                                placeholder="*/30 * * * * (giờ VN)",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=6,
                                                                            children=dmc.Select(
                                                                                id="ig-flow-post-action-type",
                                                                                label="Hành động tự động sau nạp",
                                                                                data=POST_ACTION_OPTIONS,
                                                                                value="NONE",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=3,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-post-template-id",
                                                                                label="Mã mẫu đối soát",
                                                                                placeholder="ID mẫu",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=3,
                                                                            children=dmc.TextInput(
                                                                                id="ig-flow-post-batch-id",
                                                                                label="Mã bộ đối soát",
                                                                                placeholder="ID bộ",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=4,
                                                                            children=html.Div(
                                                                                className="rh-inline-switch-cell",
                                                                                children=dmc.Switch(
                                                                                    id="ig-flow-is-active",
                                                                                    label="Đang hoạt động",
                                                                                    checked=True,
                                                                                    size="xs",
                                                                                ),
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                                html.Div(
                                                                    id="ig-flow-curl-box",
                                                                    children=dmc.Stack(
                                                                        gap=4,
                                                                        children=[
                                                                            dmc.Divider(
                                                                                label="Nhập nhanh từ lệnh cURL",
                                                                                labelPosition="left",
                                                                            ),
                                                                            dmc.Grid(
                                                                                gutter="xs",
                                                                                align="center",
                                                                                children=[
                                                                                    dmc.GridCol(
                                                                                        span=10,
                                                                                        children=dmc.Textarea(
                                                                                            id="ig-flow-curl-input",
                                                                                            placeholder="Dán lệnh curl --location '...' --data '{...}' rồi bấm Tách từ cURL để tự điền cấu hình và khớp kết nối",
                                                                                            autosize=True,
                                                                                            minRows=3,
                                                                                            maxRows=3,
                                                                                            size="xs",
                                                                                            className="ig-mono",
                                                                                        ),
                                                                                    ),
                                                                                    dmc.GridCol(
                                                                                        span=2,
                                                                                        children=button_subtle(
                                                                                            "Tách từ cURL",
                                                                                            id="ig-flow-parse-curl-btn",
                                                                                            icon="lucide:terminal",
                                                                                            size="xs",
                                                                                            fullWidth=True,
                                                                                            disabled=not can_edit,
                                                                                        ),
                                                                                    ),
                                                                                ],
                                                                            ),
                                                                        ],
                                                                    ),
                                                                ),
                                                            ],
                                                        ),
                                                    ),
                                                ),
                                                # Sub-tab 2: Dữ liệu Dataset
                                                dmc.TabsPanel(
                                                    value="dataset",
                                                    className="ig-subtab-panel",
                                                    children=[
                                                        dmc.Group(
                                                            justify="space-between",
                                                            align="center",
                                                            gap="xs",
                                                            children=[
                                                                dmc.Text(
                                                                    "Dữ liệu thực tế trong bảng Dataset đích",
                                                                    size="xs",
                                                                    fw=600,
                                                                ),
                                                                button_subtle(
                                                                    "Làm mới dữ liệu Dataset",
                                                                    id="ig-ds-data-refresh-btn",
                                                                    icon="lucide:refresh-cw",
                                                                    size="xs",
                                                                ),
                                                            ],
                                                        ),
                                                        html.Div(
                                                            id="ig-dataset-preview-slot",
                                                            className="ig-tabulator-fill",
                                                            children=init_ds_view,
                                                        ),
                                                    ],
                                                ),
                                                # Sub-tab 3: Lịch sử thực thi (2 nửa trên–dưới cân đối)
                                                dmc.TabsPanel(
                                                    value="history",
                                                    className="ig-subtab-panel",
                                                    children=[
                                                        html.Div(
                                                            className="ig-history-top",
                                                            children=[
                                                                html.Div(
                                                                    id="ig-flow-execs-slot",
                                                                    className="ig-tabulator-fill",
                                                                    children=render_flow_executions_table(
                                                                        exec_rows, error=exec_err
                                                                    ),
                                                                ),
                                                            ],
                                                        ),
                                                        html.Div(
                                                            id="ig-exec-detail-slot",
                                                            className="ig-history-bottom",
                                                            children=[
                                                                html.Div(
                                                                    id="ig-exec-detail-empty",
                                                                    style={"display": "none"}
                                                                    if init_selected_batch_id
                                                                    else {"display": "block"},
                                                                    children=empty_state(
                                                                        title="Chọn một đợt thực thi để xem chi tiết request",
                                                                        description="Bấm vào bất kỳ dòng nào ở bảng trên để xem nội dung JSON gửi đi và danh sách từng trang API.",
                                                                        icon="lucide:list-tree",
                                                                    ),
                                                                ),
                                                                html.Div(
                                                                    id="ig-exec-detail-main",
                                                                    className="ig-tabulator-fill",
                                                                    style={"display": "flex"}
                                                                    if init_selected_batch_id
                                                                    else {"display": "none"},
                                                                    children=[
                                                                        html.Div(
                                                                            id="ig-reqlogs-tabulator",
                                                                            className="ig-tabulator-host",
                                                                        )
                                                                    ],
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                ),
                                                # Sub-tab 4 (ngoài cùng bên phải): Dry-run
                                                dmc.TabsPanel(
                                                    value="dryrun",
                                                    className="ig-subtab-panel",
                                                    children=[
                                                        html.Div(
                                                            id="ig-flow-dryrun-slot",
                                                            className="ig-tabulator-fill",
                                                            children=render_flow_dryrun_box(),
                                                        ),
                                                    ],
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # ─── TAB TIẾN TRÌNH ĐANG CHẠY ───────────────────────────
                    dmc.TabsPanel(
                        value="jobs",
                        className="ig-tab-panel",
                        children=html.Div(
                            className="ig-jobs-panel",
                            children=[
                                dmc.Group(
                                    justify="space-between",
                                    align="center",
                                    wrap="wrap",
                                    gap="xs",
                                    children=[
                                        dmc.Text(
                                            f"Đang ghi nhận {len(init_jobs)} tiến trình ({init_orphan_cnt} tiến trình treo)."
                                            if init_jobs
                                            else "Không có tiến trình nào đang hoạt động.",
                                            id="ig-jobs-summary-text",
                                            size="xs",
                                            fw=600,
                                        ),
                                        dmc.Group(
                                            gap=6,
                                            children=[
                                                button_subtle(
                                                    "Dọn tiến trình treo",
                                                    id="ig-jobs-kill-orphans-btn",
                                                    icon="lucide:octagon-x",
                                                    size="xs",
                                                    disabled=not can_edit,
                                                ),
                                                button_subtle(
                                                    "Làm mới tiến trình",
                                                    id="ig-jobs-refresh-btn",
                                                    icon="lucide:refresh-cw",
                                                    size="xs",
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                                html.Div(
                                    id="ig-jobs-slot",
                                    className="ig-tabulator-fill",
                                    children=render_running_jobs_section(init_jobs, error=init_jobs_err),
                                ),
                            ],
                        ),
                    ),
                    # ─── TAB 2: KẾT NỐI REST API ────────────────────────────
                    dmc.TabsPanel(
                        value="connectors",
                        className="ig-tab-panel",
                        children=html.Div(
                            className="ig-split",
                            children=[
                                html.Div(
                                    className="ig-master",
                                    children=[
                                        html.Div(
                                            className="ig-master-toolbar",
                                            children=button_primary(
                                                "Tạo kết nối API",
                                                id="ig-conn-new-btn",
                                                icon="lucide:plus",
                                                size="xs",
                                                fullWidth=True,
                                                disabled=not can_edit,
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-conn-list",
                                            className="ig-master-scroll",
                                            children=render_connector_master_list(conns, error=conns_err),
                                        ),
                                    ],
                                ),
                                html.Div(
                                    className="ig-detail",
                                    children=[
                                        html.Div(
                                            className="ig-detail-bar",
                                            children=dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                children=[
                                                    dmc.Group(
                                                        gap="xs",
                                                        children=[
                                                            dmc.Text(
                                                                "Khai báo kết nối REST API mới",
                                                                id="ig-conn-form-title",
                                                                size="sm",
                                                                fw=700,
                                                            ),
                                                            html.Span(id="ig-conn-secret-status"),
                                                        ],
                                                    ),
                                                    dmc.Group(
                                                        gap=6,
                                                        children=[
                                                            button_subtle(
                                                                "Gọi thử & Xem JSON",
                                                                id="ig-conn-inspect-json-btn",
                                                                icon="lucide:braces",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Kiểm tra kết nối",
                                                                id="ig-conn-test-btn",
                                                                icon="lucide:zap",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_primary(
                                                                "Lưu kết nối",
                                                                id="ig-conn-save-btn",
                                                                icon="lucide:save",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                        ),
                                        html.Div(
                                            className="ig-detail-scroll",
                                            children=[
                                                html.Div(
                                                    className="ig-section-box",
                                                    children=dmc.Stack(
                                                        gap=6,
                                                        children=[
                                                            dmc.Grid(
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-code",
                                                                            label="Mã kết nối *",
                                                                            placeholder="VD: ERP_REST",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-name",
                                                                            label="Tên hiển thị *",
                                                                            placeholder="VD: Cổng API ERP nội bộ",
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-base-url",
                                                                            label="Địa chỉ máy chủ gốc *",
                                                                            placeholder="https://api.partner.vn",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.Select(
                                                                            id="ig-conn-auth-type",
                                                                            label="Phương thức xác thực *",
                                                                            data=AUTH_TYPE_OPTIONS,
                                                                            value="NONE",
                                                                            clearable=False,
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=7,
                                                                        id="ig-conn-secret-col",
                                                                        children=dmc.PasswordInput(
                                                                            id="ig-conn-auth-secret-val",
                                                                            label="Khóa bí mật xác thực",
                                                                            placeholder="Mã hóa Fernet — để trống nếu giữ nguyên khóa cũ",
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Text(
                                                                "Chọn phương thức xác thực phù hợp hoặc dán lệnh cURL ở khung dưới cùng.",
                                                                id="ig-conn-auth-guide",
                                                                size="xs",
                                                                c="dimmed",
                                                            ),
                                                            html.Div(
                                                                id="ig-conn-panel-apikey",
                                                                style={"display": "none"},
                                                                children=dmc.Grid(
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=5,
                                                                            children=dmc.Select(
                                                                                id="ig-conn-auth-location",
                                                                                label="Vị trí gửi khóa",
                                                                                data=AUTH_LOCATION_OPTIONS,
                                                                                value="HEADER",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=7,
                                                                            children=dmc.TextInput(
                                                                                id="ig-conn-auth-key-name",
                                                                                label="Tên trường khóa xác thực *",
                                                                                placeholder="X-API-Key hoặc api_key",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                            html.Div(
                                                                id="ig-conn-panel-basic",
                                                                style={"display": "none"},
                                                                children=dmc.Grid(
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=6,
                                                                            children=dmc.TextInput(
                                                                                id="ig-conn-auth-username",
                                                                                label="Tên đăng nhập *",
                                                                                placeholder="api_user",
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                            html.Div(
                                                                id="ig-conn-panel-oauth2",
                                                                style={"display": "none"},
                                                                children=dmc.Grid(
                                                                    gutter="xs",
                                                                    children=[
                                                                        dmc.GridCol(
                                                                            span=4,
                                                                            children=dmc.TextInput(
                                                                                id="ig-conn-auth-token-url",
                                                                                label="Địa chỉ cấp Token *",
                                                                                placeholder="https://idp.partner.vn/oauth/token",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=3,
                                                                            children=dmc.TextInput(
                                                                                id="ig-conn-auth-client-id",
                                                                                label="Mã định danh ứng dụng *",
                                                                                placeholder="client_id",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=2,
                                                                            children=dmc.TextInput(
                                                                                id="ig-conn-auth-scope",
                                                                                label="Phạm vi quyền",
                                                                                placeholder="read:data",
                                                                                size="xs",
                                                                                className="ig-mono",
                                                                            ),
                                                                        ),
                                                                        dmc.GridCol(
                                                                            span=3,
                                                                            children=dmc.Select(
                                                                                id="ig-conn-oauth-client-auth",
                                                                                label="Phương thức gửi thông tin",
                                                                                data=OAUTH_CLIENT_AUTH_OPTIONS,
                                                                                value="AUTO",
                                                                                clearable=False,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                            html.Div(
                                                                id="ig-conn-panel-session",
                                                                style={"display": "none"},
                                                                children=dmc.Stack(
                                                                    gap=6,
                                                                    children=[
                                                                        dmc.Grid(
                                                                            columns=24,
                                                                            gutter="xs",
                                                                            children=[
                                                                                dmc.GridCol(
                                                                                    span=9,
                                                                                    children=dmc.TextInput(
                                                                                        id="ig-conn-login-url",
                                                                                        label="Địa chỉ đăng nhập *",
                                                                                        placeholder="https://api.partner.vn/api/TokenAuth/Authenticate",
                                                                                        size="xs",
                                                                                        className="ig-mono",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=4,
                                                                                    children=dmc.Select(
                                                                                        id="ig-conn-login-method",
                                                                                        label="Phương thức HTTP",
                                                                                        data=HTTP_METHOD_OPTIONS,
                                                                                        value="POST",
                                                                                        clearable=False,
                                                                                        size="xs",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=5,
                                                                                    children=dmc.Select(
                                                                                        id="ig-conn-login-ct",
                                                                                        label="Định dạng nội dung",
                                                                                        data=SESSION_CONTENT_TYPE_OPTIONS,
                                                                                        value="JSON",
                                                                                        clearable=False,
                                                                                        size="xs",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=6,
                                                                                    children=dmc.TextInput(
                                                                                        id="ig-conn-token-path",
                                                                                        label="Đường dẫn lấy Token",
                                                                                        value="AUTO",
                                                                                        placeholder="AUTO, $.result.accessToken hoặc header:X-Token",
                                                                                        size="xs",
                                                                                        className="ig-mono",
                                                                                    ),
                                                                                ),
                                                                            ],
                                                                        ),
                                                                        dmc.Grid(
                                                                            columns=24,
                                                                            gutter="xs",
                                                                            align="flex-start",
                                                                            children=[
                                                                                dmc.GridCol(
                                                                                    span=11,
                                                                                    children=dmc.Textarea(
                                                                                        id="ig-conn-login-body",
                                                                                        label="Nội dung đăng nhập",
                                                                                        placeholder='Mã hóa Fernet khi lưu (để trống nếu giữ nguyên) — VD: {"userNameOrEmailAddress": "admin", "password": "***"}',
                                                                                        autosize=True,
                                                                                        minRows=2,
                                                                                        maxRows=2,
                                                                                        size="xs",
                                                                                        className="ig-mono",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=4,
                                                                                    children=dmc.Select(
                                                                                        id="ig-conn-session-loc",
                                                                                        label="Vị trí truyền Token",
                                                                                        data=AUTH_LOCATION_OPTIONS,
                                                                                        value="HEADER",
                                                                                        clearable=False,
                                                                                        size="xs",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=5,
                                                                                    children=dmc.TextInput(
                                                                                        id="ig-conn-session-hdr",
                                                                                        label="Tên trường truyền Token",
                                                                                        value="Authorization",
                                                                                        size="xs",
                                                                                        className="ig-mono",
                                                                                    ),
                                                                                ),
                                                                                dmc.GridCol(
                                                                                    span=4,
                                                                                    children=dmc.TextInput(
                                                                                        id="ig-conn-token-prefix",
                                                                                        label="Tiền tố Token",
                                                                                        value="Bearer ",
                                                                                        placeholder="Bearer ",
                                                                                        size="xs",
                                                                                        className="ig-mono",
                                                                                    ),
                                                                                ),
                                                                            ],
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=6,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-default-headers",
                                                                            label="Headers mặc định",
                                                                            placeholder='{"Abp.TenantId": "2"}',
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-timeout",
                                                                            label="Thời gian chờ (giây)",
                                                                            value="30",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-conn-test-path",
                                                                            label="Đường dẫn kiểm tra",
                                                                            value="/",
                                                                            placeholder="/",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-conn-verify-ssl",
                                                                                label="Kiểm tra chứng chỉ SSL",
                                                                                checked=True,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-conn-allow-private",
                                                                                label="Cho phép mạng nội bộ",
                                                                                checked=False,
                                                                                disabled=not admin_flag,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-conn-is-active",
                                                                                label="Đang hoạt động",
                                                                                checked=True,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Divider(
                                                                label="Nhập nhanh từ lệnh cURL",
                                                                labelPosition="left",
                                                            ),
                                                            dmc.Grid(
                                                                gutter="xs",
                                                                align="center",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=10,
                                                                        children=dmc.Textarea(
                                                                            id="ig-conn-curl-input",
                                                                            placeholder="Dán lệnh curl --location '...' --header '...' --data-raw '{...}' rồi bấm Tách từ cURL",
                                                                            autosize=True,
                                                                            minRows=4,
                                                                            maxRows=4,
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=2,
                                                                        children=button_subtle(
                                                                            "Tách từ cURL",
                                                                            id="ig-conn-parse-curl-btn",
                                                                            icon="lucide:terminal",
                                                                            size="xs",
                                                                            fullWidth=True,
                                                                            disabled=not can_edit,
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                        ],
                                                    ),
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # ─── TAB 3: INBOUND WEBHOOKS ────────────────────────────
                    dmc.TabsPanel(
                        value="inbound",
                        className="ig-tab-panel",
                        children=html.Div(
                            className="ig-split",
                            children=[
                                html.Div(
                                    className="ig-master",
                                    children=[
                                        html.Div(
                                            className="ig-master-toolbar",
                                            children=button_primary(
                                                "Tạo cổng nhận",
                                                id="ig-in-new-btn",
                                                icon="lucide:plus",
                                                size="xs",
                                                fullWidth=True,
                                                disabled=not can_edit,
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-in-list",
                                            className="ig-master-scroll",
                                            children=render_inbound_master_list(in_eps, error=in_err),
                                        ),
                                    ],
                                ),
                                html.Div(
                                    className="ig-detail",
                                    children=[
                                        html.Div(
                                            className="ig-detail-bar",
                                            children=dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                wrap="wrap",
                                                gap="xs",
                                                children=[
                                                    dmc.Group(
                                                        gap="xs",
                                                        children=[
                                                            dmc.Text(
                                                                "Cấu hình cổng Inbound Webhook",
                                                                id="ig-in-form-title",
                                                                size="sm",
                                                                fw=700,
                                                            ),
                                                            html.Span(id="ig-in-url-display"),
                                                        ],
                                                    ),
                                                    dmc.Group(
                                                        gap=6,
                                                        children=[
                                                            button_subtle(
                                                                "Xoay khóa Secret",
                                                                id="ig-in-rotate-btn",
                                                                icon="lucide:key-round",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Xử lý hàng đợi Inbox",
                                                                id="ig-in-process-now-btn",
                                                                icon="lucide:play",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                            button_subtle(
                                                                "Làm mới Inbox",
                                                                id="ig-in-inbox-refresh-btn",
                                                                icon="lucide:refresh-cw",
                                                                size="xs",
                                                            ),
                                                            button_primary(
                                                                "Lưu cổng Webhook",
                                                                id="ig-in-save-btn",
                                                                icon="lucide:save",
                                                                size="xs",
                                                                disabled=not can_edit,
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                        ),
                                        html.Div(
                                            className="ig-detail-flex",
                                            children=[
                                                html.Div(id="ig-in-secret-banner"),
                                                html.Div(
                                                    className="ig-section-box",
                                                    children=dmc.Stack(
                                                        gap=6,
                                                        children=[
                                                            dmc.Grid(
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=dmc.TextInput(
                                                                            id="ig-in-code",
                                                                            label="Mã cổng nhận *",
                                                                            placeholder="VD: PARTNER_HOOK",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-in-name",
                                                                            label="Tên cổng nhận *",
                                                                            placeholder="VD: Nhận giao dịch đối tác",
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.Select(
                                                                            id="ig-in-flow-id",
                                                                            label="Luồng tích hợp xử lý *",
                                                                            placeholder="Chọn luồng xử lý dữ liệu...",
                                                                            data=flow_opts,
                                                                            searchable=True,
                                                                            clearable=False,
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.Select(
                                                                            id="ig-in-auth-mode",
                                                                            label="Cơ chế xác thực *",
                                                                            data=WEBHOOK_AUTH_MODE_OPTIONS,
                                                                            value="HMAC_SHA256",
                                                                            clearable=False,
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-in-sig-header",
                                                                            label="Tên Header chữ ký",
                                                                            value="X-Webhook-Signature",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-in-ts-header",
                                                                            label="Tên Header thời gian",
                                                                            value="X-Webhook-Timestamp",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-in-max-bytes",
                                                                            label="Dung lượng tối đa (byte)",
                                                                            value="5242880",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.PasswordInput(
                                                                            id="ig-in-custom-secret",
                                                                            label="Khóa bí mật tùy chỉnh",
                                                                            placeholder="Để trống để hệ thống tự sinh",
                                                                            size="xs",
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-in-is-active",
                                                                                label="Đang hoạt động",
                                                                                checked=True,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                        ],
                                                    ),
                                                ),
                                                dmc.Divider(
                                                    label="Nhật ký sự kiện nhận được",
                                                    labelPosition="left",
                                                ),
                                                html.Div(
                                                    id="ig-in-inbox-slot",
                                                    className="ig-tabulator-fill",
                                                    children=render_inbound_inbox_table(
                                                        inbox_rows,
                                                        can_replay=can_edit,
                                                        error=inbox_err,
                                                    ),
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                    # ─── TAB 4: OUTBOUND WEBHOOKS ───────────────────────────
                    dmc.TabsPanel(
                        value="outbound",
                        className="ig-tab-panel",
                        children=html.Div(
                            className="ig-split",
                            children=[
                                html.Div(
                                    className="ig-master",
                                    children=[
                                        html.Div(
                                            className="ig-master-toolbar",
                                            children=button_primary(
                                                "Tạo đăng ký mới",
                                                id="ig-out-new-btn",
                                                icon="lucide:plus",
                                                size="xs",
                                                fullWidth=True,
                                                disabled=not admin_flag,
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-out-list",
                                            className="ig-master-scroll",
                                            children=render_outbound_master_list(out_subs, error=out_err),
                                        ),
                                    ],
                                ),
                                html.Div(
                                    className="ig-detail",
                                    children=[
                                        html.Div(
                                            className="ig-detail-bar",
                                            children=dmc.Group(
                                                justify="space-between",
                                                align="center",
                                                wrap="wrap",
                                                gap="xs",
                                                children=[
                                                    dmc.Text(
                                                        "Đăng ký Outbound Webhook (chỉ ADMIN quản trị)",
                                                        id="ig-out-form-title",
                                                        size="sm",
                                                        fw=700,
                                                    ),
                                                    dmc.Group(
                                                        gap=6,
                                                        children=[
                                                            button_subtle(
                                                                "Ping thử",
                                                                id="ig-out-ping-btn",
                                                                icon="lucide:radio",
                                                                size="xs",
                                                                disabled=not admin_flag,
                                                            ),
                                                            button_subtle(
                                                                "Xoay khóa Secret",
                                                                id="ig-out-rotate-btn",
                                                                icon="lucide:key-round",
                                                                size="xs",
                                                                disabled=not admin_flag,
                                                            ),
                                                            button_subtle(
                                                                "Xóa đăng ký",
                                                                id="ig-out-delete-btn",
                                                                icon="lucide:trash-2",
                                                                size="xs",
                                                                disabled=not admin_flag,
                                                            ),
                                                            button_subtle(
                                                                "Gửi Outbox ngay",
                                                                id="ig-out-deliver-now-btn",
                                                                icon="lucide:send",
                                                                size="xs",
                                                                disabled=not admin_flag,
                                                            ),
                                                            button_subtle(
                                                                "Làm mới Outbox",
                                                                id="ig-out-outbox-refresh-btn",
                                                                icon="lucide:refresh-cw",
                                                                size="xs",
                                                            ),
                                                            button_primary(
                                                                "Lưu đăng ký",
                                                                id="ig-out-save-btn",
                                                                icon="lucide:save",
                                                                size="xs",
                                                                disabled=not admin_flag,
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                        ),
                                        html.Div(
                                            id="ig-out-detail-scroll",
                                            className="ig-detail-flex",
                                            children=[
                                                html.Div(id="ig-out-secret-banner"),
                                                html.Div(
                                                    className="ig-section-box",
                                                    children=dmc.Stack(
                                                        gap=6,
                                                        children=[
                                                            dmc.Grid(
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=3,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-code",
                                                                            label="Mã đăng ký *",
                                                                            placeholder="VD: NOTIFY_ERP",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-name",
                                                                            label="Tên đăng ký *",
                                                                            placeholder="VD: Báo kết quả đối soát sang ERP",
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-target-url",
                                                                            label="Địa chỉ nhận sự kiện *",
                                                                            placeholder="https://erp.partner.vn/webhooks/recon",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=24,
                                                                        children=dmc.MultiSelect(
                                                                            id="ig-out-events",
                                                                            label="Sự kiện đăng ký nhận *",
                                                                            placeholder="Tìm theo tên phân hệ hoặc mã sự kiện...",
                                                                            data=out_event_catalog,
                                                                            value=[
                                                                                "RECON_RUN_COMPLETED",
                                                                                "INGEST_COMPLETED",
                                                                            ],
                                                                            searchable=True,
                                                                            clearable=True,
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-filter-template-id",
                                                                            label="Lọc theo mẫu đối soát",
                                                                            placeholder="Tất cả nếu trống",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-filter-dataset-id",
                                                                            label="Lọc theo Dataset",
                                                                            placeholder="Tất cả nếu trống",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=6,
                                                                        children=dmc.Select(
                                                                            id="ig-out-filter-report",
                                                                            label="Lọc theo báo cáo",
                                                                            placeholder="Tất cả nếu trống",
                                                                            data=report_opts,
                                                                            searchable=True,
                                                                            clearable=True,
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=8,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-filter-field-equals",
                                                                            label="Điều kiện lọc dữ liệu",
                                                                            placeholder="new_data.status=DONE, action=CREATE_USER",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=6,
                                                                        children=dmc.Select(
                                                                            id="ig-out-dest-auth-type",
                                                                            label="Xác thực hệ thống đích",
                                                                            data=OUTBOUND_DEST_AUTH_OPTIONS,
                                                                            value="NONE",
                                                                            clearable=False,
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        id="ig-out-col-connector",
                                                                        span=10,
                                                                        style={"display": "none"},
                                                                        children=dmc.Select(
                                                                            id="ig-out-connector-id",
                                                                            label="Kết nối REST API đích",
                                                                            placeholder="Chọn kết nối OAuth2 / Session / API Key...",
                                                                            data=conn_opts,
                                                                            searchable=True,
                                                                            clearable=True,
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        id="ig-out-col-header-name",
                                                                        span=5,
                                                                        style={"display": "none"},
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-dest-header-name",
                                                                            label="Tên Header khóa API",
                                                                            value="X-API-Key",
                                                                            placeholder="X-API-Key",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        id="ig-out-col-username",
                                                                        span=5,
                                                                        style={"display": "none"},
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-dest-username",
                                                                            label="Tài khoản hệ thống đích",
                                                                            placeholder="Nhập tài khoản...",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        id="ig-out-col-dest-secret",
                                                                        span=7,
                                                                        style={"display": "none"},
                                                                        children=dmc.PasswordInput(
                                                                            id="ig-out-dest-secret",
                                                                            label="Khóa xác thực hệ thống đích",
                                                                            placeholder="Nhập khóa hoặc token của hệ thống ngoài...",
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=6,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-custom-headers",
                                                                            label="Headers bổ sung hệ thống đích",
                                                                            placeholder='VD: {"X-Tenant-Id": "VN01"}',
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=9,
                                                                        children=dmc.Select(
                                                                            id="ig-out-payload-mode",
                                                                            label="Định dạng nội dung gửi",
                                                                            data=OUTBOUND_PAYLOAD_MODE_OPTIONS,
                                                                            value="STANDARD",
                                                                            clearable=False,
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=5,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-timeout",
                                                                            label="Thời gian chờ (giây)",
                                                                            value="10",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=4,
                                                                        children=dmc.TextInput(
                                                                            id="ig-out-max-retries",
                                                                            label="Số lần thử lại",
                                                                            value="5",
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=6,
                                                                        children=html.Div(
                                                                            className="rh-inline-action-cell",
                                                                            children=button_subtle(
                                                                                "Xem thử JSON",
                                                                                id="ig-out-preview-payload-btn",
                                                                                icon="lucide:eye",
                                                                                size="xs",
                                                                                style={"whiteSpace": "nowrap"},
                                                                            ),
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            dmc.Grid(
                                                                columns=24,
                                                                gutter="xs",
                                                                children=[
                                                                    dmc.GridCol(
                                                                        span=8,
                                                                        children=dmc.PasswordInput(
                                                                            id="ig-out-custom-secret",
                                                                            label="Khóa ký chữ ký tùy chỉnh",
                                                                            placeholder="Tự sinh nếu trống",
                                                                            size="xs",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=8,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-out-allow-private",
                                                                                label="Cho phép mạng nội bộ",
                                                                                checked=False,
                                                                                disabled=not admin_flag,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                    dmc.GridCol(
                                                                        span=8,
                                                                        children=html.Div(
                                                                            className="rh-inline-switch-cell",
                                                                            children=dmc.Switch(
                                                                                id="ig-out-is-active",
                                                                                label="Đang hoạt động",
                                                                                checked=True,
                                                                                disabled=not admin_flag,
                                                                                size="xs",
                                                                            ),
                                                                        ),
                                                                    ),
                                                                ],
                                                            ),
                                                            html.Div(
                                                                id="ig-out-row-payload-tpl",
                                                                style={"display": "none"},
                                                                children=dmc.Stack(
                                                                    gap=4,
                                                                    children=[
                                                                        dmc.Group(
                                                                            justify="space-between",
                                                                            align="center",
                                                                            gap="xs",
                                                                            wrap="nowrap",
                                                                            children=[
                                                                                html.Label(
                                                                                    "Mẫu nội dung JSON tùy chỉnh",
                                                                                    htmlFor="ig-out-payload-template",
                                                                                    className="mantine-InputWrapper-label",
                                                                                    style={
                                                                                        "fontSize": "var(--mantine-font-size-xs)",
                                                                                        "fontWeight": 500,
                                                                                        "lineHeight": 1.4,
                                                                                    },
                                                                                ),
                                                                                dmc.Button(
                                                                                    "Thiết kế kéo thả JSON",
                                                                                    id="ig-out-open-mapper-btn",
                                                                                    leftSection=DashIconify(
                                                                                        icon="lucide:workflow",
                                                                                        width=14,
                                                                                    ),
                                                                                    variant="light",
                                                                                    color="primary",
                                                                                    size="xs",
                                                                                    radius="md",
                                                                                    disabled=not admin_flag,
                                                                                    style={"whiteSpace": "nowrap"},
                                                                                ),
                                                                            ],
                                                                        ),
                                                                        dmc.Textarea(
                                                                            id="ig-out-payload-template",
                                                                            placeholder="Nhập mẫu JSON có biến đặt trong cặp ngoặc nhọn kép...",
                                                                            autosize=False,
                                                                            minRows=2,
                                                                            maxRows=3,
                                                                            size="xs",
                                                                            className="ig-mono",
                                                                            disabled=not admin_flag,
                                                                        ),
                                                                    ],
                                                                ),
                                                            ),
                                                        ],
                                                    ),
                                                ),
                                                dmc.Divider(
                                                    label="Hàng đợi phát sự kiện",
                                                    labelPosition="left",
                                                ),
                                                html.Div(
                                                    id="ig-out-outbox-slot",
                                                    className="ig-tabulator-fill",
                                                    children=render_outbound_outbox_table(
                                                        outbox_rows,
                                                        can_retry=admin_flag,
                                                        error=outbox_err,
                                                    ),
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ),
                ],
            ),
            dmc.Modal(
                id="ig-json-modal",
                title="Kết quả JSON từ API",
                opened=False,
                size="xl",
                centered=True,
                children=html.Div(
                    id="ig-json-modal-content",
                    children=render_json_inspector_modal_content(
                        {"status_code": 200, "elapsed_ms": 0, "json_text": "{}"},
                        mode="flow",
                    ),
                ),
            ),
            render_webhook_payload_mapper_modal(),
            html.Button(id="ig-retry-btn", n_clicks=0, className="ig-hidden"),
        ],
    )


# ─── Clientside Callbacks: Mount Tabulator, Redraw Tabs & Clipboard Copy ─────


clientside_callback(
    """
    function(dryPayload, dsPayload, execsPayload, reqlogsPayload, inboxPayload, outboxPayload, jobsPayload, mainTab, subTab) {
        function syncGrids() {
            if (!window.integrationsTabulator || typeof window.integrationsTabulator.mount !== "function") {
                setTimeout(syncGrids, 80);
                return;
            }
            if (dryPayload && Array.isArray(dryPayload.rows) && document.getElementById("ig-dryrun-tabulator")) {
                window.integrationsTabulator.mount("ig-dryrun-tabulator", dryPayload);
            }
            if (dsPayload && Array.isArray(dsPayload.rows) && document.getElementById("ig-dataset-tabulator")) {
                window.integrationsTabulator.mount("ig-dataset-tabulator", dsPayload);
            }
            if (execsPayload && Array.isArray(execsPayload.rows) && document.getElementById("ig-execs-tabulator")) {
                window.integrationsTabulator.mount("ig-execs-tabulator", execsPayload);
            }
            if (reqlogsPayload && Array.isArray(reqlogsPayload.rows) && document.getElementById("ig-reqlogs-tabulator")) {
                window.integrationsTabulator.mount("ig-reqlogs-tabulator", reqlogsPayload);
            }
            if (inboxPayload && Array.isArray(inboxPayload.rows) && document.getElementById("ig-inbox-tabulator")) {
                window.integrationsTabulator.mount("ig-inbox-tabulator", inboxPayload);
            }
            if (outboxPayload && Array.isArray(outboxPayload.rows) && document.getElementById("ig-outbox-tabulator")) {
                window.integrationsTabulator.mount("ig-outbox-tabulator", outboxPayload);
            }
            if (jobsPayload && Array.isArray(jobsPayload.rows) && document.getElementById("ig-jobs-tabulator")) {
                window.integrationsTabulator.mount("ig-jobs-tabulator", jobsPayload);
            }
            setTimeout(function() {
                if (window.integrationsTabulator && typeof window.integrationsTabulator.redrawAllVisible === "function") {
                    window.integrationsTabulator.redrawAllVisible();
                }
            }, 60);
        }
        setTimeout(syncGrids, 20);
        return "";
    }
    """,
    Output("ig-tabulator-mount-sink", "children"),
    Input("ig-dryrun-grid-store", "data"),
    Input("ig-dataset-grid-store", "data"),
    Input("ig-execs-grid-store", "data"),
    Input("ig-reqlogs-grid-store", "data"),
    Input("ig-inbox-grid-store", "data"),
    Input("ig-outbox-grid-store", "data"),
    Input("ig-jobs-grid-store", "data"),
    Input("ig-main-tabs", "value"),
    Input("ig-flow-subtabs", "value"),
)

clientside_callback(
    """
    function(nClicks) {
        if (!nClicks) return window.dash_clientside.no_update;
        var preEl = document.getElementById("ig-json-modal-pre");
        var text = preEl ? (preEl.textContent || "") : "";
        function fallbackCopy(val) {
            var ta = document.createElement("textarea");
            ta.value = val;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.select();
            try { document.execCommand("copy"); } catch (e) {}
            document.body.removeChild(ta);
        }
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            navigator.clipboard.writeText(text).catch(function() { fallbackCopy(text); });
        } else {
            fallbackCopy(text);
        }
        return {"ts": Date.now(), "ok": true};
    }
    """,
    Output("ig-json-copy-done", "data"),
    Input("ig-json-copy-btn", "n_clicks"),
    prevent_initial_call=True,
)


@callback(
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-json-copy-done", "data"),
    prevent_initial_call=True,
)
def handle_copy_clipboard_toast(
    json_done: dict[str, Any] | None,
) -> Any:
    if json_done:
        return [toast_success("Đã sao chép nội dung JSON vào bộ nhớ tạm.", title="Đã sao chép")]
    return dash.no_update


# --- Clientside Callbacks: Ẩn/hiện tức thời cấu hình theo Loại nguồn & Phương thức xác thực ---

clientside_callback(
    """
    function(sourceType) {
        var isRest = String(sourceType || "REST_API").toUpperCase() === "REST_API";
        var showStyle = isRest ? {"display": "block"} : {"display": "none"};
        return [showStyle, showStyle, !isRest];
    }
    """,
    Output("ig-flow-curl-box", "style"),
    Output("ig-flow-rest-advanced", "style"),
    Output("ig-flow-connector-id", "disabled"),
    Input("ig-flow-source-type", "value"),
)

clientside_callback(
    """
    function(authType) {
        var t = String(authType || "NONE").toUpperCase();
        var hide = {"display": "none"};
        var show = {"display": "block"};
        var apiKeyStyle = (t === "API_KEY") ? show : hide;
        var basicStyle = (t === "BASIC") ? show : hide;
        var oauthStyle = (t === "OAUTH2_CLIENT_CREDENTIALS") ? show : hide;
        var sessionStyle = (t === "SESSION_TOKEN") ? show : hide;
        var secretColStyle = (t === "SESSION_TOKEN" || t === "NONE") ? hide : show;

        var secretLabel = "Khóa bí mật xác thực";
        var guide = "Kết nối mở: không gửi thông tin xác thực.";
        if (t === "API_KEY") {
            secretLabel = "Khóa API *";
            guide = "Nhập tên trường Header hoặc Query và giá trị khóa vào ô bên phải.";
        } else if (t === "BEARER") {
            secretLabel = "Mã thông báo truy cập *";
            guide = "Gửi tĩnh Authorization Bearer Token. Nếu Token ngắn hạn nên dùng OAuth2 hoặc Session Token.";
        } else if (t === "BASIC") {
            secretLabel = "Mật khẩu xác thực *";
            guide = "Nhập tên đăng nhập bên dưới và mật khẩu vào ô khóa bí mật (tự mã hóa Base64 khi gọi API).";
        } else if (t === "OAUTH2_CLIENT_CREDENTIALS") {
            secretLabel = "Khóa bí mật ứng dụng *";
            guide = "Tự động gọi địa chỉ cấp Token trước mỗi phiên chạy (hỗ trợ cả HTTP Basic lẫn Form Body).";
        } else if (t === "SESSION_TOKEN") {
            secretLabel = "Khóa bí mật xác thực";
            guide = "Gọi địa chỉ đăng nhập với nội dung mã hóa Fernet, tự dò trường Token rồi truyền sang các yêu cầu kế tiếp.";
        }
        return [apiKeyStyle, basicStyle, oauthStyle, sessionStyle, secretColStyle, secretLabel, guide];
    }
    """,
    Output("ig-conn-panel-apikey", "style"),
    Output("ig-conn-panel-basic", "style"),
    Output("ig-conn-panel-oauth2", "style"),
    Output("ig-conn-panel-session", "style"),
    Output("ig-conn-secret-col", "style"),
    Output("ig-conn-auth-secret-val", "label"),
    Output("ig-conn-auth-guide", "children"),
    Input("ig-conn-auth-type", "value"),
)

clientside_callback(
    """
    function(destAuthType) {
        var t = String(destAuthType || "NONE").toUpperCase();
        var hide = {"display": "none"};
        var show = {"display": "block"};
        var connStyle = (t === "CONNECTOR") ? show : hide;
        var hdrStyle = (t === "API_KEY") ? show : hide;
        var usrStyle = (t === "BASIC") ? show : hide;
        var secStyle = (t === "API_KEY" || t === "BEARER" || t === "BASIC") ? show : hide;
        var secLabel = "Khóa xác thực hệ thống đích";
        if (t === "API_KEY") {
            secLabel = "Khóa API hệ thống đích *";
        } else if (t === "BEARER") {
            secLabel = "Bearer Token hệ thống đích *";
        } else if (t === "BASIC") {
            secLabel = "Mật khẩu hệ thống đích *";
        }
        return [connStyle, hdrStyle, usrStyle, secStyle, secLabel];
    }
    """,
    Output("ig-out-col-connector", "style"),
    Output("ig-out-col-header-name", "style"),
    Output("ig-out-col-username", "style"),
    Output("ig-out-col-dest-secret", "style"),
    Output("ig-out-dest-secret", "label"),
    Input("ig-out-dest-auth-type", "value"),
)

clientside_callback(
    f"""
    function(payloadMode, currentTpl) {{
        var m = String(payloadMode || "STANDARD").toUpperCase();
        if (m === "CUSTOM_JSON") {{
            var nextVal = (currentTpl && String(currentTpl).trim().length > 0)
                ? window.dash_clientside.no_update
                : {json.dumps(DEFAULT_CUSTOM_PAYLOAD_TEMPLATE)};
            return [{{"display": "block"}}, nextVal];
        }}
        return [{{"display": "none"}}, window.dash_clientside.no_update];
    }}
    """,
    Output("ig-out-row-payload-tpl", "style"),
    Output("ig-out-payload-template", "value", allow_duplicate=True),
    Input("ig-out-payload-mode", "value"),
    State("ig-out-payload-template", "value"),
    prevent_initial_call="initial_duplicate",
)


# ─── Dash Callbacks ──────────────────────────────────────────────────────────


@callback(
    Output("ig-flow-list", "children"),
    Output("ig-conn-list", "children"),
    Output("ig-in-list", "children"),
    Output("ig-out-list", "children"),
    Output("ig-flow-execs-slot", "children"),
    Output("ig-execs-grid-store", "data", allow_duplicate=True),
    Output("ig-selected-batch-id", "data", allow_duplicate=True),
    Output("ig-in-inbox-slot", "children"),
    Output("ig-inbox-grid-store", "data"),
    Output("ig-out-outbox-slot", "children"),
    Output("ig-outbox-grid-store", "data"),
    Output("ig-flow-connector-id", "data"),
    Output("ig-out-connector-id", "data"),
    Output("ig-flow-dataset-id", "data", allow_duplicate=True),
    Output("ig-in-flow-id", "data"),
    Output("ig-out-filter-report", "data"),
    Output("ig-out-events", "data", allow_duplicate=True),
    Input("ig-refresh-seq", "data"),
    Input("ig-global-refresh-btn", "n_clicks"),
    Input("ig-retry-btn", "n_clicks"),
    Input("ig-flow-search", "value"),
    Input("ig-in-inbox-refresh-btn", "n_clicks"),
    Input("ig-out-outbox-refresh-btn", "n_clicks"),
    State("ig-flow-selected-id", "data"),
    State("ig-conn-selected-id", "data"),
    State("ig-in-selected-id", "data"),
    State("ig-out-selected-id", "data"),
    State("ig-selected-batch-id", "data"),
    State("ig-out-events", "value"),
    prevent_initial_call=True,
)
def refresh_all_integration_lists(
    _seq: int | None,
    _glob_clicks: int | None,
    _retry_clicks: int | None,
    flow_q: str | None,
    _in_ref: int | None,
    _out_ref: int | None,
    sel_flow_id: int | None,
    sel_conn_id: int | None,
    sel_in_id: int | None,
    sel_out_id: int | None,
    cur_batch_id: int | None,
    cur_out_events: list[str] | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 17

    try:
        trig = dash.callback_context.triggered_id
    except Exception:
        trig = None

    can_edit = _can_edit_integrations(ctx)
    admin_flag = is_admin(ctx)
    ds_opts, conn_opts, flow_opts = _load_select_options(ctx)
    if trig in (None, "ig-global-refresh-btn", "ig-retry-btn"):
        report_opts: Any = _load_report_options(ctx)
        out_event_catalog: Any = _load_outbound_event_catalog(ctx, extra_events=cur_out_events)
    else:
        report_opts = dash.no_update
        out_event_catalog = dash.no_update

    fl_res = list_integration_flows(ctx)
    flows = fl_res.data if (fl_res.ok and fl_res.data is not None) else []
    q_norm = str(flow_q or "").strip().lower()
    if q_norm:
        flows = [
            f for f in flows if q_norm in str(f.get("code", "")).lower() or q_norm in str(f.get("name", "")).lower()
        ]

    cn_res = list_api_connectors(ctx)
    conns = cn_res.data if (cn_res.ok and cn_res.data is not None) else []

    in_res = list_webhook_endpoints(ctx)
    in_eps = in_res.data if (in_res.ok and in_res.data is not None) else []

    out_res = list_webhook_subscriptions(ctx)
    out_subs = out_res.data if (out_res.ok and out_res.data is not None) else []

    ex_res = list_flow_executions(ctx, flow_id=int(sel_flow_id) if sel_flow_id else None, limit=50)
    execs = ex_res.data if (ex_res.ok and ex_res.data is not None) else []
    exec_ids = {int(e["id"]) for e in execs}
    next_batch_id: int | None
    if cur_batch_id and int(cur_batch_id) in exec_ids:
        next_batch_id = int(cur_batch_id)
    else:
        next_batch_id = int(execs[0]["id"]) if execs else None

    ib_res = list_webhook_inbox(ctx, endpoint_id=int(sel_in_id) if sel_in_id else None, limit=50)
    inbox_rows = ib_res.data if (ib_res.ok and ib_res.data is not None) else []

    ob_res = list_webhook_outbox(ctx, subscription_id=int(sel_out_id) if sel_out_id else None, limit=50)
    outbox_rows = ob_res.data if (ob_res.ok and ob_res.data is not None) else []

    return (
        render_flow_master_list(
            flows, selected_id=sel_flow_id, error=None if fl_res.ok else fl_res.message, has_filter=bool(q_norm)
        ),
        render_connector_master_list(conns, selected_id=sel_conn_id, error=None if cn_res.ok else cn_res.message),
        render_inbound_master_list(in_eps, selected_id=sel_in_id, error=None if in_res.ok else in_res.message),
        render_outbound_master_list(out_subs, selected_id=sel_out_id, error=None if out_res.ok else out_res.message),
        render_flow_executions_table(execs, error=None if ex_res.ok else ex_res.message),
        {
            "gridType": "executions",
            "rows": _normalize_exec_grid_rows(execs),
            "selectedBatchId": next_batch_id,
        },
        next_batch_id,
        render_inbound_inbox_table(inbox_rows, can_replay=can_edit, error=None if ib_res.ok else ib_res.message),
        {
            "gridType": "inbound_inbox",
            "rows": _normalize_inbox_grid_rows(inbox_rows),
            "canAction": can_edit,
        },
        render_outbound_outbox_table(outbox_rows, can_retry=admin_flag, error=None if ob_res.ok else ob_res.message),
        {
            "gridType": "outbound_outbox",
            "rows": _normalize_outbox_grid_rows(outbox_rows),
            "canAction": admin_flag,
        },
        conn_opts,
        conn_opts,
        ds_opts,
        flow_opts,
        report_opts,
        out_event_catalog,
    )


# --- Sub-tab Dữ liệu Dataset: tự nạp khi đổi Dataset đích / bấm Làm mới / xong chạy nền ---


@callback(
    Output("ig-dataset-preview-slot", "children"),
    Output("ig-dataset-grid-store", "data"),
    Input("ig-flow-dataset-id", "value"),
    Input("ig-ds-data-refresh-btn", "n_clicks"),
    Input("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def refresh_dataset_preview_tab(
    ds_id_val: str | None,
    _ref_clicks: int | None,
    _seq: int | None,
) -> tuple[Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, dash.no_update
    try:
        ds_int = _opt_positive_int(ds_id_val)
    except ValueError:
        ds_int = None
    if not ds_int:
        return render_dataset_preview_section(dataset_selected=False)

    res = query_dataset_sample(ctx, ds_int, limit=2000)
    if not res.ok or not res.data:
        return render_dataset_preview_section(
            dataset_selected=True,
            error=(res.message or "Không thể đọc dữ liệu Dataset đích.").replace(chr(33), "."),
        )
    return render_dataset_preview_section(res.data, dataset_selected=True)


# --- Sub-tab Lịch sử thực thi: chọn lô chạy & hiển thị request con ---


@callback(
    Output("ig-exec-detail-empty", "style"),
    Output("ig-exec-detail-main", "style"),
    Output("ig-reqlogs-grid-store", "data", allow_duplicate=True),
    Input("ig-selected-batch-id", "data"),
    State("ig-flow-selected-id", "data"),
    prevent_initial_call=True,
)
def refresh_selected_batch_detail(
    batch_id: int | None,
    sel_flow_id: int | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 3
    if not batch_id:
        return (
            {"display": "block"},
            {"display": "none"},
            {"gridType": "request_logs", "rows": []},
        )
    ex_res = list_flow_executions(ctx, flow_id=int(sel_flow_id) if sel_flow_id else None, limit=50)
    execs = ex_res.data if (ex_res.ok and ex_res.data) else []
    detail = _load_execution_detail_safe(ctx, int(batch_id), execs)
    if not detail:
        return (
            {"display": "block"},
            {"display": "none"},
            {"gridType": "request_logs", "rows": []},
        )
    req_rows = _normalize_reqlog_grid_rows(detail.get("request_logs"))
    return (
        {"display": "none"},
        {"display": "flex"},
        {"gridType": "request_logs", "rows": req_rows},
    )


# --- Tab Tiến trình đang chạy: theo dõi trực tuyến & dọn tiến trình treo ---


@callback(
    Output("ig-jobs-poll-interval", "disabled"),
    Output("ig-jobs-count-badge", "children"),
    Output("ig-jobs-summary-text", "children"),
    Output("ig-jobs-empty-wrap", "style"),
    Output("ig-jobs-empty-wrap", "children"),
    Output("ig-jobs-main-wrap", "style"),
    Output("ig-jobs-grid-store", "data"),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-main-tabs", "value"),
    Input("ig-jobs-poll-interval", "n_intervals"),
    Input("ig-jobs-refresh-btn", "n_clicks"),
    Input("ig-jobs-kill-orphans-btn", "n_clicks"),
    Input("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def refresh_running_jobs_panel(
    main_tab: str | None,
    _poll_n: int | None,
    _ref_clicks: int | None,
    _kill_orphans_clicks: int | None,
    seq: int | None,
) -> tuple[Any, ...]:
    no = dash.no_update
    ctx = get_current_ctx()
    if ctx is None:
        return True, no, no, no, no, no, no, no, no

    trig = dash.callback_context.triggered_id
    toast_out: Any = no
    seq_out: Any = no

    if trig == "ig-jobs-kill-orphans-btn" and _kill_orphans_clicks:
        clean_fn = getattr(ig_flow_mod, "kill_all_orphaned_flow_jobs", None)
        if callable(clean_fn):
            c_res = clean_fn(ctx)
            if c_res.ok and isinstance(c_res.data, dict):
                k_cnt = int(c_res.data.get("killed_count") or 0)
                if k_cnt > 0:
                    toast_out = [
                        toast_success(
                            f"Đã dọn sạch {k_cnt} tiến trình bị treo và giải phóng khóa luồng.",
                            title="Đã dọn tiến trình treo",
                        )
                    ]
                    seq_out = int(seq or 0) + 1
                else:
                    toast_out = [_toast_info("Không có tiến trình nào đang bị treo.", title="Trạng thái ổn định")]
            else:
                toast_out = [toast_error((c_res.message or "Không thể dọn tiến trình treo.").replace(chr(33), "."))]

    jobs_fn = getattr(ig_flow_mod, "list_running_flow_jobs", None)
    jobs_res = jobs_fn(ctx) if callable(jobs_fn) else None
    jobs = jobs_res.data if (jobs_res is not None and jobs_res.ok and jobs_res.data is not None) else []
    jobs_err = None if (jobs_res is None or jobs_res.ok) else (jobs_res.message or "").replace(chr(33), ".")
    orphan_cnt = sum(1 for j in jobs if j.get("job_state") == "ORPHANED")
    summary_txt = (
        f"Đang ghi nhận {len(jobs)} tiến trình ({orphan_cnt} tiến trình treo)."
        if jobs
        else "Không có tiến trình nào đang hoạt động."
    )
    poll_disabled = str(main_tab or "") != "jobs"
    can_edit = _can_edit_integrations(ctx)
    has_data = bool(jobs) and not jobs_err
    empty_children = no if has_data else render_running_jobs_empty_or_error(error=jobs_err)

    return (
        poll_disabled,
        _render_jobs_tab_badge(len(jobs), orphan_cnt),
        summary_txt,
        {"display": "none"} if has_data else {"display": "block"},
        empty_children,
        {"display": "flex"} if has_data else {"display": "none"},
        {"gridType": "running_jobs", "rows": _normalize_running_job_rows(jobs), "canAction": can_edit},
        seq_out,
        toast_out,
    )


# --- Xử lý hành động từ nút trong Tabulator (ig-grid-action-store) ---


@callback(
    Output("ig-selected-batch-id", "data", allow_duplicate=True),
    Output("ig-execs-grid-store", "data", allow_duplicate=True),
    Output("ig-active-run-batch-id", "data", allow_duplicate=True),
    Output("ig-run-poll-interval", "disabled", allow_duplicate=True),
    Output("ig-flow-progress-wrap", "style", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-grid-action-store", "data"),
    State("ig-execs-grid-store", "data"),
    State("ig-active-run-batch-id", "data"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_tabulator_row_actions(
    action_data: dict[str, Any] | None,
    cur_execs_store: dict[str, Any] | None,
    active_batch_id: int | None,
    seq: int | None,
) -> tuple[Any, ...]:
    no = dash.no_update
    if not isinstance(action_data, dict):
        return (no,) * 7
    act = str(action_data.get("action") or "")
    raw_id = action_data.get("id")
    if not act or raw_id is None:
        return (no,) * 7

    ctx = get_current_ctx()
    if ctx is None:
        return no, no, no, no, no, no, [toast_error("Phiên đăng nhập đã hết hạn.")]

    if act == "kill_job":
        kill_fn = getattr(ig_flow_mod, "kill_flow_job", None)
        if not callable(kill_fn):
            return no, no, no, no, no, no, [toast_error("Chức năng dừng tiến trình chưa sẵn sàng.")]
        key_str = str(raw_id)
        k_bid: int | None = None
        k_fid: int | None = None
        if key_str.startswith("batch:") and key_str[6:].isdigit():
            k_bid = int(key_str[6:])
        elif key_str.startswith("flow:") and key_str[5:].isdigit():
            k_fid = int(key_str[5:])
        elif str(raw_id).isdigit():
            k_bid = int(raw_id)

        k_res = kill_fn(ctx, batch_id=k_bid, flow_id=k_fid)
        if not k_res.ok or not isinstance(k_res.data, dict):
            err_k = (k_res.message or "Không thể dừng tiến trình.").replace(chr(33), ".")
            return no, no, no, no, no, no, [toast_error(err_k)]
        fcode = str(k_res.data.get("flow_code") or "")
        killed_b = k_res.data.get("killed_batches") or []
        stop_active = bool(active_batch_id and int(active_batch_id) in [int(x) for x in killed_b])
        msg_k = f"Đã dừng tiến trình {fcode or key_str} và giải phóng khóa luồng."
        return (
            no,
            no,
            None if stop_active else no,
            True if stop_active else no,
            {"display": "none"} if stop_active else no,
            int(seq or 0) + 1,
            [toast_success(msg_k, title="Đã dừng tiến trình")],
        )

    row_id = int(raw_id)
    if act == "select_batch":
        updated_store = dict(cur_execs_store or {"gridType": "executions", "rows": []})
        updated_store["selectedBatchId"] = row_id
        return row_id, updated_store, no, no, no, no, no

    if act == "replay_inbox":
        ok, msg = replay_inbox_action(ctx, row_id)
        if not ok:
            return no, no, no, no, no, no, [toast_error(msg)]
        return no, no, no, no, no, int(seq or 0) + 1, [toast_success(msg, title="Đã xếp hàng phát lại")]

    if act == "retry_outbox":
        ok, msg = retry_outbox_action(ctx, row_id)
        if not ok:
            return no, no, no, no, no, no, [toast_error(msg)]
        return no, no, no, no, no, int(seq or 0) + 1, [toast_success(msg, title="Đã đặt lịch gửi lại")]

    return (no,) * 7


# --- Tab 1 Callbacks: Select / New / cURL Import / Discover / Save / Dry-run / Run Now / Live Poll ---


@callback(
    Output("ig-flow-selected-id", "data"),
    Output("ig-flow-row-version", "data"),
    Output("ig-flow-form-title", "children"),
    Output("ig-flow-code", "value"),
    Output("ig-flow-code", "disabled"),
    Output("ig-flow-name", "value"),
    Output("ig-flow-source-type", "value"),
    Output("ig-flow-connector-id", "value", allow_duplicate=True),
    Output("ig-flow-dataset-id", "value", allow_duplicate=True),
    Output("ig-flow-write-mode", "value"),
    Output("ig-flow-dedup-policy", "value"),
    Output("ig-flow-range-mode", "value"),
    Output("ig-flow-http-method", "value", allow_duplicate=True),
    Output("ig-flow-endpoint-path", "value", allow_duplicate=True),
    Output("ig-flow-records-path", "value", allow_duplicate=True),
    Output("ig-flow-pagination-mode", "value"),
    Output("ig-flow-mapping-json", "value", allow_duplicate=True),
    Output("ig-flow-schedule-enabled", "checked"),
    Output("ig-flow-cron-expr", "value"),
    Output("ig-flow-post-action-type", "value"),
    Output("ig-flow-post-template-id", "value"),
    Output("ig-flow-post-batch-id", "value"),
    Output("ig-flow-is-active", "checked"),
    Output("ig-flow-query-params", "value", allow_duplicate=True),
    Output("ig-flow-body-json", "value", allow_duplicate=True),
    Output("ig-flow-pagination-loc", "value"),
    Output("ig-flow-page-param", "value", allow_duplicate=True),
    Output("ig-flow-max-retries", "value"),
    Output("ig-flow-concurrency", "value"),
    Output("ig-flow-next-cursor-path", "value"),
    Output("ig-flow-subtabs", "value", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Input("ig-flow-new-btn", "n_clicks"),
    Input({"type": "ig-flow-item-btn", "id": ALL}, "n_clicks"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_flow_select_or_new(
    new_clicks: int | None,
    item_clicks: list[int | None],
    seq: int | None,
) -> tuple[Any, ...]:
    _ = new_clicks, item_clicks
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return (dash.no_update,) * 32
    trig = ctx_dash.triggered_id
    trig_val = ctx_dash.triggered[0].get("value")
    if not trig_val:
        return (dash.no_update,) * 32

    if trig == "ig-flow-new-btn":
        return (
            None,
            None,
            "",
            "",
            False,
            "",
            "REST_API",
            None,
            None,
            "APPEND",
            "LAST_WINS",
            "PAYLOAD_MIN_MAX",
            "GET",
            "/",
            "AUTO",
            "NONE",
            "",
            False,
            "",
            "NONE",
            "",
            "",
            True,
            "",
            "",
            "AUTO",
            "page",
            "5",
            "5",
            "",
            "config",
            int(seq or 0) + 1,
        )

    if isinstance(trig, dict) and trig.get("type") == "ig-flow-item-btn":
        ctx = get_current_ctx()
        if ctx is None:
            return (dash.no_update,) * 32
        fid = int(trig["id"])
        res = get_integration_flow(ctx, fid)
        if not res.ok or not res.data:
            return (dash.no_update,) * 32
        d = res.data
        src_cfg = d.get("source_config") or {}
        post_cfg = d.get("post_action_config") or {}
        fmap = d.get("field_mapping") or []
        pag_m = str(src_cfg.get("pagination_mode") or "NONE").upper()
        if pag_m == "OFFSET":
            eff_pp = str(src_cfg.get("offset_param") or "offset")
        elif pag_m == "CURSOR":
            eff_pp = str(src_cfg.get("cursor_param") or "cursor")
        else:
            eff_pp = str(src_cfg.get("page_param") or "page")

        raw_qp = src_cfg.get("query_params")
        qp_str = json.dumps(raw_qp, ensure_ascii=False) if isinstance(raw_qp, dict) and raw_qp else ""
        raw_bt = src_cfg.get("body_template")
        bt_str = (
            ""
            if raw_bt is None
            else (raw_bt if isinstance(raw_bt, str) else json.dumps(raw_bt, ensure_ascii=False, indent=2))
        )
        mr_val = src_cfg.get("max_retries")
        cc_val = src_cfg.get("concurrency")
        return (
            fid,
            int(d.get("row_version") or 1),
            str(d["code"]),
            str(d["code"]),
            True,
            str(d["name"]),
            str(d.get("source_type") or "REST_API"),
            str(d["api_connector_id"]) if d.get("api_connector_id") else None,
            str(d["target_dataset_id"]),
            str(d.get("write_mode") or "APPEND"),
            str(d.get("dedup_policy") or "LAST_WINS"),
            str(d.get("range_mode") or "PAYLOAD_MIN_MAX"),
            str(src_cfg.get("method") or "GET"),
            str(src_cfg.get("endpoint_path") or "/"),
            str(src_cfg.get("records_json_path") or "$"),
            pag_m,
            json.dumps(fmap, ensure_ascii=False) if fmap else "",
            bool(d.get("schedule_enabled")),
            str(d.get("cron_expr") or ""),
            str(d.get("post_action_type") or "NONE"),
            str(post_cfg.get("template_id") or ""),
            str(post_cfg.get("batch_def_id") or ""),
            bool(d.get("is_active", True)),
            qp_str,
            bt_str,
            str(src_cfg.get("pagination_location") or "AUTO"),
            eff_pp,
            str(5 if mr_val is None else mr_val),
            str(5 if cc_val is None else cc_val),
            str(src_cfg.get("next_cursor_json_path") or ""),
            dash.no_update,
            int(seq or 0) + 1,
        )

    return (dash.no_update,) * 32


@callback(
    Output("ig-flow-connector-id", "value", allow_duplicate=True),
    Output("ig-flow-http-method", "value", allow_duplicate=True),
    Output("ig-flow-endpoint-path", "value", allow_duplicate=True),
    Output("ig-flow-records-path", "value", allow_duplicate=True),
    Output("ig-flow-query-params", "value", allow_duplicate=True),
    Output("ig-flow-body-json", "value", allow_duplicate=True),
    Output("ig-flow-page-param", "value", allow_duplicate=True),
    Output("ig-flow-curl-input", "value"),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-flow-parse-curl-btn", "n_clicks"),
    State("ig-flow-curl-input", "value"),
    State("ig-flow-connector-id", "value"),
    prevent_initial_call=True,
)
def handle_flow_parse_curl(
    n_clicks: int | None,
    curl_text: str | None,
    current_conn_id: str | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return (dash.no_update,) * 9
    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 8 + ([toast_error("Phiên đăng nhập đã hết hạn.")],)
    conns_res = list_api_connectors(ctx, include_inactive=False)
    conns = conns_res.data if (conns_res.ok and conns_res.data) else []
    sel_cid = int(current_conn_id) if current_conn_id and str(current_conn_id).isdigit() else None
    try:
        sug = parse_curl_for_flow(
            str(curl_text or ""),
            connectors=conns,
            selected_connector_id=sel_cid,
        )
    except ValueError as exc:
        err = str(exc).replace(chr(33), ".")
        return (dash.no_update,) * 8 + ([toast_error(err, title="Không thể tách cURL")],)

    next_conn_val = str(sug.matched_connector_id) if sug.matched_connector_id is not None else dash.no_update
    qp_str = json.dumps(sug.query_params, ensure_ascii=False) if sug.query_params else ""
    msg_parts = [f"Đã tách {sug.method} {sug.endpoint_path}"]
    if sug.matched_connector_code:
        msg_parts.append(f"tự khớp kết nối {sug.matched_connector_code}")
    else:
        msg_parts.append(f"chưa có kết nối khớp {sug.inferred_base_url}")
    msg_parts.extend(str(n).replace(chr(33), ".") for n in sug.notes)
    summary_msg = " · ".join(msg_parts)

    return (
        next_conn_val,
        sug.method,
        sug.endpoint_path,
        "AUTO",
        qp_str,
        sug.body_json_text,
        sug.detected_page_param,
        "",
        [toast_success(summary_msg, title="Tách cURL thành công")],
    )


@callback(
    Output("ig-flow-selected-id", "data", allow_duplicate=True),
    Output("ig-flow-row-version", "data", allow_duplicate=True),
    Output("ig-flow-form-title", "children", allow_duplicate=True),
    Output("ig-flow-code", "disabled", allow_duplicate=True),
    Output("ig-flow-dataset-id", "data", allow_duplicate=True),
    Output("ig-flow-dataset-id", "value", allow_duplicate=True),
    Output("ig-flow-records-path", "value", allow_duplicate=True),
    Output("ig-flow-mapping-json", "value", allow_duplicate=True),
    Output("ig-flow-dryrun-slot", "children"),
    Output("ig-dryrun-grid-store", "data"),
    Output("ig-flow-subtabs", "value", allow_duplicate=True),
    Output("ig-active-run-batch-id", "data", allow_duplicate=True),
    Output("ig-selected-batch-id", "data", allow_duplicate=True),
    Output("ig-run-poll-interval", "disabled", allow_duplicate=True),
    Output("ig-flow-progress-wrap", "style", allow_duplicate=True),
    Output("ig-flow-progress-text", "children", allow_duplicate=True),
    Output("ig-flow-progress-bar", "value", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-flow-save-btn", "n_clicks"),
    Input("ig-flow-discover-btn", "n_clicks"),
    Input("ig-flow-dryrun-btn", "n_clicks"),
    Input("ig-flow-run-now-btn", "n_clicks"),
    State("ig-flow-selected-id", "data"),
    State("ig-flow-row-version", "data"),
    State("ig-flow-code", "value"),
    State("ig-flow-name", "value"),
    State("ig-flow-source-type", "value"),
    State("ig-flow-connector-id", "value"),
    State("ig-flow-dataset-id", "value"),
    State("ig-flow-write-mode", "value"),
    State("ig-flow-dedup-policy", "value"),
    State("ig-flow-range-mode", "value"),
    State("ig-flow-endpoint-path", "value"),
    State("ig-flow-http-method", "value"),
    State("ig-flow-records-path", "value"),
    State("ig-flow-pagination-mode", "value"),
    State("ig-flow-pagination-loc", "value"),
    State("ig-flow-page-param", "value"),
    State("ig-flow-max-retries", "value"),
    State("ig-flow-concurrency", "value"),
    State("ig-flow-next-cursor-path", "value"),
    State("ig-flow-query-params", "value"),
    State("ig-flow-body-json", "value"),
    State("ig-flow-mapping-json", "value"),
    State("ig-flow-schedule-enabled", "checked"),
    State("ig-flow-cron-expr", "value"),
    State("ig-flow-post-action-type", "value"),
    State("ig-flow-post-template-id", "value"),
    State("ig-flow-post-batch-id", "value"),
    State("ig-flow-is-active", "checked"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_flow_actions(
    save_clicks: int | None,
    discover_clicks: int | None,
    dry_clicks: int | None,
    run_clicks: int | None,
    flow_id: int | None,
    row_ver: int | None,
    code: str | None,
    name: str | None,
    source_type: str | None,
    conn_id: str | None,
    ds_id: str | None,
    write_mode: str | None,
    dedup_policy: str | None,
    range_mode: str | None,
    endpoint_path: str | None,
    http_method: str | None,
    records_path: str | None,
    pagination_mode: str | None,
    pagination_loc: str | None,
    page_param: str | None,
    max_retries: str | None,
    concurrency: str | None,
    next_cursor_path: str | None,
    query_params_json: str | None,
    body_json: str | None,
    mapping_json: str | None,
    sched_enabled: bool | None,
    cron_expr: str | None,
    post_type: str | None,
    post_tpl_id: str | None,
    post_bat_id: str | None,
    is_active: bool | None,
    seq: int | None,
) -> tuple[Any, ...]:
    no = dash.no_update
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return (no,) * 19
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()

    if trig == "ig-flow-discover-btn" and discover_clicks:
        is_wh_src = str(source_type or "REST_API").strip().upper() == "WEBHOOK"
        disc_data, disc_ui, err = run_flow_discover_action(
            ctx,
            source_type=source_type,
            api_connector_id=conn_id,
            target_dataset_id=ds_id,
            flow_code=code,
            flow_name=name,
            write_mode=write_mode,
            endpoint_path=endpoint_path,
            http_method=http_method,
            records_json_path=records_path,
            pagination_mode=pagination_mode,
            pagination_location=pagination_loc,
            page_param=page_param,
            max_retries=max_retries,
            concurrency=concurrency,
            next_cursor_path=next_cursor_path,
            query_params_text=query_params_json,
            body_json_text=body_json,
            mapping_json_text=mapping_json,
        )
        if err or disc_data is None:
            return (
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                disc_ui,
                {"gridType": "dynamic_rows", "columns": [], "rows": []},
                "config" if is_wh_src else "dryrun",
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                [toast_error(err or "Khởi tạo Dataset thất bại.", title="Không thể tạo Dataset")],
            )
        assert ctx is not None
        new_ds_opts, _, _ = _load_select_options(ctx)
        disc_ds_id = str(disc_data["dataset_id"])
        disc_path = str(disc_data.get("discovered_records_path") or records_path or "$")
        inf_map = disc_data.get("inferred_field_mapping") or []
        next_map_str = (
            mapping_json
            if (mapping_json and mapping_json.strip())
            else (json.dumps(inf_map, ensure_ascii=False) if inf_map else "")
        )
        created_flag = bool(disc_data.get("created_new_dataset"))
        ds_code = disc_data.get("dataset_code")
        cols = list(disc_data.get("columns") or [])
        preview_rows = list(disc_data.get("preview_rows") or [])
        if is_wh_src:
            banner_txt = (
                f"Đã tự động khởi tạo Dataset {ds_code} ({len(cols)} cột: {', '.join(cols)}) cho luồng Webhook. Bấm Lưu luồng để hoàn tất."
                if created_flag
                else f"Đã kiểm tra Dataset {ds_code} ({len(cols)} cột) sẵn sàng nhận gói tin Webhook."
            )
            toast_title = "Khởi tạo Dataset hoàn tất"
            target_subtab = "config"
        else:
            banner_txt = (
                f"Đã tự động khởi tạo Dataset {ds_code} ({len(cols)} cột, đường dẫn: {disc_path}) và xem trước {disc_data.get('valid_rows', 0)} dòng hợp lệ."
                if created_flag
                else f"Đã kết nối API thành công (đường dẫn: {disc_path}) và đối chiếu {disc_data.get('valid_rows', 0)} dòng hợp lệ với Dataset {ds_code}."
            )
            toast_title = "Khám phá API hoàn tất"
            target_subtab = "dryrun"
        return (
            no,
            no,
            no,
            no,
            new_ds_opts,
            disc_ds_id,
            disc_path,
            next_map_str,
            disc_ui,
            {"gridType": "dynamic_rows", "columns": cols, "rows": preview_rows},
            target_subtab,
            no,
            no,
            no,
            no,
            no,
            no,
            int(seq or 0) + 1,
            [toast_success(banner_txt, title=toast_title)],
        )

    if trig == "ig-flow-save-btn" and save_clicks:
        saved_id, err, saved = submit_flow_form(
            ctx,
            flow_id=flow_id,
            code=code,
            name=name,
            source_type=source_type,
            api_connector_id=conn_id,
            target_dataset_id=ds_id,
            write_mode=write_mode,
            dedup_policy=dedup_policy,
            range_mode=range_mode,
            endpoint_path=endpoint_path,
            http_method=http_method,
            records_json_path=records_path,
            pagination_mode=pagination_mode,
            mapping_json_text=mapping_json,
            schedule_enabled=bool(sched_enabled),
            cron_expr=cron_expr,
            post_action_type=post_type,
            post_template_id=post_tpl_id,
            post_batch_id=post_bat_id,
            is_active=bool(is_active),
            row_version=row_ver,
            query_params_text=query_params_json,
            body_json_text=body_json,
            pagination_location=pagination_loc,
            page_param=page_param,
            max_retries=max_retries,
            concurrency=concurrency,
            next_cursor_path=next_cursor_path,
        )
        if err or saved_id is None or saved is None:
            return (no,) * 18 + ([toast_error(err or "Lỗi lưu luồng.", title="Không thể lưu luồng")],)
        assert ctx is not None
        saved_ds_opts, _, _ = _load_select_options(ctx)
        saved_ds_val = str(saved["target_dataset_id"])
        return (
            saved_id,
            int(saved.get("row_version") or 1),
            str(saved["code"]),
            True,
            saved_ds_opts,
            saved_ds_val,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            int(seq or 0) + 1,
            [
                toast_success(
                    f"Đã lưu luồng {saved['code']} (chế độ ghi: {saved['write_mode']}).", title="Lưu thành công"
                )
            ],
        )

    if trig == "ig-flow-dryrun-btn" and dry_clicks:
        if ctx is None:
            return (no,) * 18 + ([toast_error("Phiên đăng nhập đã hết hạn.")],)
        if not flow_id:
            err_msg = "Vui lòng lưu hoặc chọn luồng tích hợp trước khi chạy Dry-run."
            return (
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                render_flow_dryrun_box(error=err_msg),
                {"gridType": "dynamic_rows", "columns": [], "rows": []},
                "dryrun",
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                [toast_error(err_msg, title="Dry-run thất bại")],
            )

        next_row_ver_dry: Any = no
        if _can_edit_integrations(ctx) and code and str(code).strip() and name and str(name).strip():
            _, auto_save_err, auto_saved = submit_flow_form(
                ctx,
                flow_id=flow_id,
                code=code,
                name=name,
                source_type=source_type,
                api_connector_id=conn_id,
                target_dataset_id=ds_id,
                write_mode=write_mode,
                dedup_policy=dedup_policy,
                range_mode=range_mode,
                endpoint_path=endpoint_path,
                http_method=http_method,
                records_json_path=records_path,
                pagination_mode=pagination_mode,
                mapping_json_text=mapping_json,
                schedule_enabled=bool(sched_enabled),
                cron_expr=cron_expr,
                post_action_type=post_type,
                post_template_id=post_tpl_id,
                post_batch_id=post_bat_id,
                is_active=bool(is_active),
                row_version=row_ver,
                query_params_text=query_params_json,
                body_json_text=body_json,
                pagination_location=pagination_loc,
                page_param=page_param,
                max_retries=max_retries,
                concurrency=concurrency,
                next_cursor_path=next_cursor_path,
            )
            if auto_save_err:
                return (
                    no,
                    no,
                    no,
                    no,
                    no,
                    no,
                    no,
                    no,
                    render_flow_dryrun_box(error=auto_save_err),
                    {"gridType": "dynamic_rows", "columns": [], "rows": []},
                    "dryrun",
                    no,
                    no,
                    no,
                    no,
                    no,
                    no,
                    no,
                    [toast_error(auto_save_err, title="Dry-run thất bại")],
                )
            if auto_saved is not None:
                next_row_ver_dry = int(auto_saved.get("row_version") or 1)

        res_dry = dry_run_integration_flow(ctx, int(flow_id), preview_limit=5000)
        if not res_dry.ok or not res_dry.data:
            err_d = (res_dry.message or "Dry-run thất bại.").replace(chr(33), ".")
            return (
                no,
                next_row_ver_dry,
                no,
                no,
                no,
                no,
                no,
                no,
                render_flow_dryrun_box(error=err_d),
                {"gridType": "dynamic_rows", "columns": [], "rows": []},
                "dryrun",
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                [toast_error(err_d, title="Dry-run thất bại")],
            )
        d_data = res_dry.data
        dry_ok_msg = (
            f"Đã nhận {_format_int_vn(d_data.get('total_rows', 0))} dòng từ API "
            f"({_format_int_vn(d_data.get('valid_rows', 0))} dòng hợp lệ, không ghi DB)."
        )
        return (
            no,
            next_row_ver_dry,
            no,
            no,
            no,
            no,
            no,
            no,
            render_flow_dryrun_box(dry_data=d_data),
            {
                "gridType": "dynamic_rows",
                "columns": list(d_data.get("columns") or []),
                "rows": list(d_data.get("preview_rows") or []),
            },
            "dryrun",
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            [toast_success(dry_ok_msg, title="Dry-run hoàn tất")],
        )

    if trig == "ig-flow-run-now-btn" and run_clicks:
        next_row_ver_run: Any = no
        if (
            ctx is not None
            and flow_id
            and _can_edit_integrations(ctx)
            and code
            and str(code).strip()
            and name
            and str(name).strip()
        ):
            _, auto_save_err, auto_saved = submit_flow_form(
                ctx,
                flow_id=flow_id,
                code=code,
                name=name,
                source_type=source_type,
                api_connector_id=conn_id,
                target_dataset_id=ds_id,
                write_mode=write_mode,
                dedup_policy=dedup_policy,
                range_mode=range_mode,
                endpoint_path=endpoint_path,
                http_method=http_method,
                records_json_path=records_path,
                pagination_mode=pagination_mode,
                mapping_json_text=mapping_json,
                schedule_enabled=bool(sched_enabled),
                cron_expr=cron_expr,
                post_action_type=post_type,
                post_template_id=post_tpl_id,
                post_batch_id=post_bat_id,
                is_active=bool(is_active),
                row_version=row_ver,
                query_params_text=query_params_json,
                body_json_text=body_json,
                pagination_location=pagination_loc,
                page_param=page_param,
                max_retries=max_retries,
                concurrency=concurrency,
                next_cursor_path=next_cursor_path,
            )
            if auto_save_err:
                return (no,) * 18 + ([toast_error(auto_save_err, title="Không thể chạy luồng")],)
            if auto_saved is not None:
                next_row_ver_run = int(auto_saved.get("row_version") or 1)

        start_data, start_err = start_flow_async_action(ctx, flow_id)
        if start_err or start_data is None:
            return (
                no,
                next_row_ver_run,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                [toast_error(start_err or "Không thể chạy luồng.")],
            )

        batch_id = int(start_data.get("batch_id") or 0)
        fcode = str(start_data.get("flow_code") or code or f"#{flow_id}")
        if start_data.get("sync_completed"):
            return (
                no,
                next_row_ver_run,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                no,
                "history",
                None,
                batch_id or no,
                True,
                {"display": "none"},
                no,
                0,
                int(seq or 0) + 1,
                [toast_success(f"Đã thực thi hoàn tất luồng {fcode} (Lô #{batch_id}).", title="Chạy luồng thành công")],
            )

        init_prog_txt = f"Đang thực thi luồng {fcode} (Lô #{batch_id}) — Đang khởi tạo kết nối và tải trang đầu tiên..."
        return (
            no,
            next_row_ver_run,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            no,
            "history",
            batch_id,
            batch_id,
            False,
            {"display": "block"},
            init_prog_txt,
            5,
            int(seq or 0) + 1,
            [_toast_info(f"Đã bắt đầu chạy luồng {fcode} ở nền (Lô #{batch_id}).", title="Đang chạy nền")],
        )

    return (no,) * 19


@callback(
    Output("ig-flow-progress-wrap", "style", allow_duplicate=True),
    Output("ig-flow-progress-text", "children", allow_duplicate=True),
    Output("ig-flow-progress-bar", "value", allow_duplicate=True),
    Output("ig-run-poll-interval", "disabled", allow_duplicate=True),
    Output("ig-active-run-batch-id", "data", allow_duplicate=True),
    Output("ig-selected-batch-id", "data", allow_duplicate=True),
    Output("ig-flow-subtabs", "value", allow_duplicate=True),
    Output("ig-execs-grid-store", "data", allow_duplicate=True),
    Output("ig-exec-detail-empty", "style", allow_duplicate=True),
    Output("ig-exec-detail-main", "style", allow_duplicate=True),
    Output("ig-reqlogs-grid-store", "data", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-run-poll-interval", "n_intervals"),
    State("ig-active-run-batch-id", "data"),
    State("ig-flow-selected-id", "data"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def poll_active_flow_execution(
    _n_intervals: int | None,
    active_batch_id: int | None,
    sel_flow_id: int | None,
    seq: int | None,
) -> tuple[Any, ...]:
    no = dash.no_update
    if not active_batch_id:
        return ({"display": "none"}, no, 0, True, None, no, no, no, no, no, no, no, no)

    ctx = get_current_ctx()
    if ctx is None:
        return ({"display": "none"}, no, 0, True, None, no, no, no, no, no, no, no, no)

    prog_fn = getattr(ig_flow_mod, "get_flow_run_progress", None)
    if not callable(prog_fn):
        return ({"display": "none"}, no, 0, True, None, no, no, no, no, no, no, int(seq or 0) + 1, no)

    res = prog_fn(ctx, int(active_batch_id))
    if not res.ok or not isinstance(res.data, dict):
        err_m = (res.message or "Không đọc được tiến độ chạy luồng.").replace(chr(33), ".")
        return (
            {"display": "none"},
            no,
            0,
            True,
            None,
            no,
            no,
            no,
            no,
            no,
            no,
            int(seq or 0) + 1,
            [toast_error(err_m)],
        )

    p = res.data
    st = str(p.get("status") or "PROCESSING").upper()
    fcode = str(p.get("flow_code") or f"#{p.get('flow_id') or sel_flow_id or ''}")
    pf = int(p.get("pages_fetched") or 0)
    tp = p.get("total_pages")
    rf = int(p.get("rows_fetched") or 0)
    tr = p.get("total_records")
    ins = int(p.get("inserted_rows") or 0)
    upd = int(p.get("updated_rows") or 0)
    el_s = float(p.get("elapsed_sec") or 0.0)
    pct = p.get("percent")
    err_msg = str(p.get("error_message") or "").replace(chr(33), ".").strip()

    # Đọc trực tuyến danh sách đợt chạy và danh sách request con để nhảy online trên Tabulator
    eff_fid = int(sel_flow_id) if sel_flow_id else (int(p["flow_id"]) if p.get("flow_id") else None)
    ex_res = list_flow_executions(ctx, flow_id=eff_fid, limit=50)
    execs = ex_res.data if (ex_res.ok and ex_res.data) else []
    execs_payload = {
        "gridType": "executions",
        "rows": _normalize_exec_grid_rows(execs),
        "selectedBatchId": int(active_batch_id),
    }
    detail = _load_execution_detail_safe(ctx, int(active_batch_id), execs)
    req_rows = _normalize_reqlog_grid_rows((detail or {}).get("request_logs"))
    req_payload = {"gridType": "request_logs", "rows": req_rows}

    if st == "PROCESSING":
        page_part = f"Trang {_format_int_vn(pf)} / {_format_int_vn(tp)}" if tp else f"Trang {_format_int_vn(pf)}"
        row_part = f"{_format_int_vn(rf)} / {_format_int_vn(tr)} dòng" if tr else f"Đã tải {_format_int_vn(rf)} dòng"
        live_txt = f"Đang thực thi luồng {fcode} — {page_part} ({row_part} · {el_s:.1f}s)"
        bar_val = max(4.0, min(99.0, float(pct))) if pct is not None else 100.0
        return (
            {"display": "block"},
            live_txt,
            bar_val,
            False,
            int(active_batch_id),
            int(active_batch_id),
            no,
            execs_payload,
            {"display": "none"},
            {"display": "flex"},
            req_payload,
            no,
            no,
        )

    if st == "DONE":
        written = ins + upd if (ins + upd) > 0 else rf
        ok_msg = (
            f"Hoàn tất luồng {fcode} (Lô #{active_batch_id}): "
            f"{_format_int_vn(pf)} trang, đã nạp {_format_int_vn(written)} dòng trong {el_s:.1f}s."
        )
        return (
            {"display": "none"},
            "",
            100,
            True,
            None,
            int(active_batch_id),
            "history",
            execs_payload,
            {"display": "none"},
            {"display": "flex"},
            req_payload,
            int(seq or 0) + 1,
            [toast_success(ok_msg, title="Thực thi luồng hoàn tất")],
        )

    fail_txt = err_msg or f"Thực thi luồng {fcode} (Lô #{active_batch_id}) thất bại."
    return (
        {"display": "none"},
        "",
        0,
        True,
        None,
        int(active_batch_id),
        "history",
        execs_payload,
        {"display": "none"},
        {"display": "flex"},
        req_payload,
        int(seq or 0) + 1,
        [toast_error(fail_txt, title="Chạy luồng thất bại")],
    )


# --- Tab 2 Callbacks: REST API Connectors ---


@callback(
    Output("ig-conn-selected-id", "data"),
    Output("ig-conn-row-version", "data"),
    Output("ig-conn-form-title", "children"),
    Output("ig-conn-secret-status", "children"),
    Output("ig-conn-code", "value", allow_duplicate=True),
    Output("ig-conn-code", "disabled"),
    Output("ig-conn-name", "value", allow_duplicate=True),
    Output("ig-conn-base-url", "value", allow_duplicate=True),
    Output("ig-conn-auth-type", "value", allow_duplicate=True),
    Output("ig-conn-auth-location", "value", allow_duplicate=True),
    Output("ig-conn-auth-key-name", "value", allow_duplicate=True),
    Output("ig-conn-auth-username", "value", allow_duplicate=True),
    Output("ig-conn-auth-token-url", "value", allow_duplicate=True),
    Output("ig-conn-auth-client-id", "value", allow_duplicate=True),
    Output("ig-conn-auth-scope", "value", allow_duplicate=True),
    Output("ig-conn-oauth-client-auth", "value", allow_duplicate=True),
    Output("ig-conn-login-url", "value", allow_duplicate=True),
    Output("ig-conn-login-method", "value", allow_duplicate=True),
    Output("ig-conn-login-ct", "value", allow_duplicate=True),
    Output("ig-conn-login-body", "value", allow_duplicate=True),
    Output("ig-conn-token-path", "value", allow_duplicate=True),
    Output("ig-conn-session-loc", "value", allow_duplicate=True),
    Output("ig-conn-session-hdr", "value", allow_duplicate=True),
    Output("ig-conn-token-prefix", "value", allow_duplicate=True),
    Output("ig-conn-default-headers", "value", allow_duplicate=True),
    Output("ig-conn-timeout", "value"),
    Output("ig-conn-verify-ssl", "checked", allow_duplicate=True),
    Output("ig-conn-allow-private", "checked"),
    Output("ig-conn-is-active", "checked"),
    Output("ig-conn-auth-secret-val", "value", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Input("ig-conn-new-btn", "n_clicks"),
    Input({"type": "ig-conn-item-btn", "id": ALL}, "n_clicks"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_connector_select_or_new(
    new_clicks: int | None,
    item_clicks: list[int | None],
    seq: int | None,
) -> tuple[Any, ...]:
    _ = new_clicks, item_clicks
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return (dash.no_update,) * 31
    trig = ctx_dash.triggered_id
    if not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 31

    if trig == "ig-conn-new-btn":
        return (
            None,
            None,
            "Khai báo kết nối REST API mới",
            None,
            "",
            False,
            "",
            "",
            "NONE",
            "HEADER",
            "",
            "",
            "",
            "",
            "",
            "AUTO",
            "",
            "POST",
            "JSON",
            "",
            "AUTO",
            "HEADER",
            "Authorization",
            "Bearer ",
            "",
            "30",
            True,
            False,
            True,
            "",
            int(seq or 0) + 1,
        )

    if isinstance(trig, dict) and trig.get("type") == "ig-conn-item-btn":
        ctx = get_current_ctx()
        if ctx is None:
            return (dash.no_update,) * 31
        cid = int(trig["id"])
        res = get_api_connector(ctx, cid)
        if not res.ok or not res.data:
            return (dash.no_update,) * 31
        d = res.data
        sec_badge = (
            dmc.Badge("Khóa bí mật: Đã cấu hình (Fernet)", size="xs", color="teal", variant="light")
            if d.get("has_auth_secret")
            else dmc.Badge("Không lưu khóa bí mật", size="xs", color="gray", variant="outline")
        )
        ameta = d.get("auth_meta") if isinstance(d.get("auth_meta"), dict) else {}
        dh_raw = d.get("default_headers")
        dh_str = json.dumps(dh_raw, ensure_ascii=False) if isinstance(dh_raw, dict) and dh_raw else ""
        loc_val = str(ameta.get("location") or "HEADER")
        key_val = str(ameta.get("key_name") or "")
        return (
            cid,
            int(d.get("row_version") or 1),
            f"Chỉnh sửa kết nối: {d['code']}",
            sec_badge,
            str(d["code"]),
            True,
            str(d["name"]),
            str(d["base_url"]),
            str(d.get("auth_type") or "NONE"),
            loc_val,
            key_val,
            str(ameta.get("username") or ""),
            str(ameta.get("token_url") or ""),
            str(ameta.get("client_id") or ""),
            str(ameta.get("scope") or ""),
            str(ameta.get("client_auth_method") or "AUTO"),
            str(ameta.get("login_url") or ""),
            str(ameta.get("login_method") or "POST"),
            str(ameta.get("login_content_type") or "JSON"),
            "",
            str(ameta.get("token_extract_path") or "AUTO"),
            loc_val,
            key_val or "Authorization",
            "Bearer " if ameta.get("token_prefix") is None else str(ameta.get("token_prefix")),
            dh_str,
            str(d.get("timeout_sec") or 30),
            bool(d.get("verify_ssl", True)),
            bool(d.get("allow_private_net", False)),
            bool(d.get("is_active", True)),
            "",
            int(seq or 0) + 1,
        )

    return (dash.no_update,) * 31


@callback(
    Output("ig-conn-code", "value", allow_duplicate=True),
    Output("ig-conn-name", "value", allow_duplicate=True),
    Output("ig-conn-base-url", "value", allow_duplicate=True),
    Output("ig-conn-auth-type", "value", allow_duplicate=True),
    Output("ig-conn-auth-location", "value", allow_duplicate=True),
    Output("ig-conn-auth-key-name", "value", allow_duplicate=True),
    Output("ig-conn-auth-username", "value", allow_duplicate=True),
    Output("ig-conn-auth-token-url", "value", allow_duplicate=True),
    Output("ig-conn-auth-client-id", "value", allow_duplicate=True),
    Output("ig-conn-auth-scope", "value", allow_duplicate=True),
    Output("ig-conn-oauth-client-auth", "value", allow_duplicate=True),
    Output("ig-conn-login-url", "value", allow_duplicate=True),
    Output("ig-conn-login-method", "value", allow_duplicate=True),
    Output("ig-conn-login-ct", "value", allow_duplicate=True),
    Output("ig-conn-login-body", "value", allow_duplicate=True),
    Output("ig-conn-token-path", "value", allow_duplicate=True),
    Output("ig-conn-session-loc", "value", allow_duplicate=True),
    Output("ig-conn-session-hdr", "value", allow_duplicate=True),
    Output("ig-conn-token-prefix", "value", allow_duplicate=True),
    Output("ig-conn-auth-secret-val", "value", allow_duplicate=True),
    Output("ig-conn-default-headers", "value", allow_duplicate=True),
    Output("ig-conn-verify-ssl", "checked", allow_duplicate=True),
    Output("ig-conn-curl-input", "value"),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-conn-parse-curl-btn", "n_clicks"),
    State("ig-conn-curl-input", "value"),
    State("ig-conn-code", "value"),
    State("ig-conn-code", "disabled"),
    State("ig-conn-name", "value"),
    prevent_initial_call=True,
)
def handle_conn_parse_curl(
    n_clicks: int | None,
    curl_text: str | None,
    cur_code: str | None,
    code_disabled: bool | None,
    cur_name: str | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return (dash.no_update,) * 24
    try:
        sug = parse_curl_for_connector(str(curl_text or ""))
    except ValueError as exc:
        err = str(exc).replace(chr(33), ".")
        return (dash.no_update,) * 23 + ([toast_error(err, title="Không thể tách cURL")],)

    next_code = sug.suggested_code if (not code_disabled and not (cur_code and cur_code.strip())) else dash.no_update
    next_name = sug.suggested_name if not (cur_name and cur_name.strip()) else dash.no_update
    dh_str = json.dumps(sug.default_headers, ensure_ascii=False) if sug.default_headers else ""
    msg_parts = [f"Đã tự tách kết nối {sug.auth_type} ({sug.base_url})."]
    msg_parts.extend(str(n).replace(chr(33), ".") for n in sug.notes)
    msg_parts.append("Bấm 'Gọi thử & Xem JSON' hoặc 'Lưu kết nối'.")
    msg = " ".join(msg_parts)

    return (
        next_code,
        next_name,
        sug.base_url,
        sug.auth_type,
        sug.auth_location,
        sug.auth_key_name,
        sug.auth_username,
        sug.auth_token_url,
        sug.auth_client_id,
        sug.auth_scope,
        sug.oauth_client_auth_method,
        sug.login_url,
        sug.login_method,
        sug.login_content_type,
        sug.login_body,
        sug.token_extract_path,
        sug.auth_location,
        sug.auth_key_name or "Authorization",
        sug.token_prefix,
        sug.secret_value,
        dh_str,
        sug.verify_ssl,
        "",
        [toast_success(msg, title="Tách cURL thành công")],
    )


@callback(
    Output("ig-conn-selected-id", "data", allow_duplicate=True),
    Output("ig-conn-row-version", "data", allow_duplicate=True),
    Output("ig-conn-form-title", "children", allow_duplicate=True),
    Output("ig-conn-secret-status", "children", allow_duplicate=True),
    Output("ig-conn-code", "disabled", allow_duplicate=True),
    Output("ig-conn-auth-secret-val", "value", allow_duplicate=True),
    Output("ig-conn-login-body", "value", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-conn-save-btn", "n_clicks"),
    Input("ig-conn-test-btn", "n_clicks"),
    State("ig-conn-selected-id", "data"),
    State("ig-conn-row-version", "data"),
    State("ig-conn-code", "value"),
    State("ig-conn-name", "value"),
    State("ig-conn-base-url", "value"),
    State("ig-conn-auth-type", "value"),
    State("ig-conn-auth-location", "value"),
    State("ig-conn-auth-key-name", "value"),
    State("ig-conn-auth-secret-val", "value"),
    State("ig-conn-auth-username", "value"),
    State("ig-conn-auth-token-url", "value"),
    State("ig-conn-auth-client-id", "value"),
    State("ig-conn-auth-scope", "value"),
    State("ig-conn-oauth-client-auth", "value"),
    State("ig-conn-login-url", "value"),
    State("ig-conn-login-method", "value"),
    State("ig-conn-login-ct", "value"),
    State("ig-conn-login-body", "value"),
    State("ig-conn-token-path", "value"),
    State("ig-conn-session-loc", "value"),
    State("ig-conn-session-hdr", "value"),
    State("ig-conn-token-prefix", "value"),
    State("ig-conn-default-headers", "value"),
    State("ig-conn-timeout", "value"),
    State("ig-conn-verify-ssl", "checked"),
    State("ig-conn-allow-private", "checked"),
    State("ig-conn-is-active", "checked"),
    State("ig-conn-test-path", "value"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_connector_actions(
    save_clicks: int | None,
    test_clicks: int | None,
    conn_id: int | None,
    row_ver: int | None,
    code: str | None,
    name: str | None,
    base_url: str | None,
    auth_type: str | None,
    auth_loc: str | None,
    auth_key: str | None,
    auth_sec: str | None,
    auth_user: str | None,
    auth_tok_url: str | None,
    auth_cid: str | None,
    auth_scope: str | None,
    oauth_client_auth: str | None,
    login_url: str | None,
    login_method: str | None,
    login_ct: str | None,
    login_body: str | None,
    token_path: str | None,
    session_loc: str | None,
    session_hdr: str | None,
    token_prefix: str | None,
    default_hdrs: str | None,
    timeout_s: str | None,
    verify_ssl: bool | None,
    allow_priv: bool | None,
    is_active: bool | None,
    test_path: str | None,
    seq: int | None,
) -> tuple[Any, ...]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return (dash.no_update,) * 9
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()

    if trig == "ig-conn-save-btn" and save_clicks:
        saved_id, err, saved = submit_connector_form(
            ctx,
            connector_id=conn_id,
            code=code,
            name=name,
            base_url=base_url,
            auth_type=auth_type,
            auth_location=auth_loc,
            auth_key_name=auth_key,
            auth_secret_val=auth_sec,
            auth_username=auth_user,
            auth_token_url=auth_tok_url,
            auth_client_id=auth_cid,
            timeout_sec=timeout_s,
            verify_ssl=bool(verify_ssl),
            allow_private_net=bool(allow_priv),
            is_active=bool(is_active),
            row_version=row_ver,
            auth_scope=auth_scope,
            oauth_client_auth_method=oauth_client_auth,
            default_headers_text=default_hdrs,
            login_url=login_url,
            login_method=login_method,
            login_content_type=login_ct,
            login_body=login_body,
            token_extract_path=token_path,
            session_location=session_loc,
            session_header_name=session_hdr,
            token_prefix=token_prefix,
        )
        if err or saved_id is None or saved is None:
            return (dash.no_update,) * 8 + ([toast_error(err or "Lỗi lưu kết nối.", title="Không thể lưu kết nối")],)
        sec_badge = (
            dmc.Badge("Khóa bí mật: Đã cấu hình (Fernet)", size="xs", color="teal", variant="light")
            if saved.get("has_auth_secret")
            else dmc.Badge("Không lưu khóa bí mật", size="xs", color="gray", variant="outline")
        )
        return (
            saved_id,
            int(saved.get("row_version") or 1),
            f"Chỉnh sửa kết nối: {saved['code']}",
            sec_badge,
            True,
            "",
            "",
            int(seq or 0) + 1,
            [toast_success(f"Đã lưu kết nối API {saved['code']} (khóa đã mã hóa Fernet).", title="Lưu thành công")],
        )

    if trig == "ig-conn-test-btn" and test_clicks:
        if ctx is None:
            return (dash.no_update,) * 8 + ([toast_error("Phiên đăng nhập đã hết hạn.")],)
        if not conn_id:
            return (dash.no_update,) * 8 + (
                [
                    toast_error(
                        "Vui lòng lưu kết nối trước hoặc bấm 'Gọi thử & Xem JSON' để thử trực tiếp.",
                        title="Chưa lưu kết nối",
                    )
                ],
            )
        path_clean = str(test_path or "/").strip() or "/"
        res_probe = test_api_connector(ctx, int(conn_id), endpoint_path=path_clean)
        if not res_probe.ok or not res_probe.data:
            err = _format_service_error(res_probe, "Kiểm tra kết nối thất bại.")
            return (dash.no_update,) * 8 + ([toast_error(err, title="Lỗi kết nối")],)
        st_c = res_probe.data.get("status_code")
        ms_c = res_probe.data.get("elapsed_ms")
        tok_p = res_probe.data.get("resolved_token_path")
        ok_txt = (
            f"Đã xác thực lấy Token thành công ({tok_p or 'OAuth2/Session'}) — HTTP {st_c} ({ms_c} ms)."
            if res_probe.data.get("oauth_token_verified")
            else f"Máy chủ phản hồi HTTP {st_c} sau {ms_c} ms."
        )
        return (dash.no_update,) * 8 + ([toast_success(ok_txt, title="Kết nối thông suốt")],)

    return (dash.no_update,) * 9


# --- Modal Xem JSON kết quả (Tab 1 & Tab 2) + Chọn nhanh JSONPath ---


@callback(
    Output("ig-json-modal", "opened"),
    Output("ig-json-modal", "title"),
    Output("ig-json-modal-content", "children"),
    Output("ig-conn-token-path", "value", allow_duplicate=True),
    Output("ig-flow-records-path", "value", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-conn-inspect-json-btn", "n_clicks"),
    Input("ig-flow-inspect-json-btn", "n_clicks"),
    Input({"type": "ig-apply-token-path-btn", "path": ALL}, "n_clicks"),
    Input({"type": "ig-apply-records-path-btn", "path": ALL}, "n_clicks"),
    State("ig-conn-selected-id", "data"),
    State("ig-conn-base-url", "value"),
    State("ig-conn-auth-type", "value"),
    State("ig-conn-auth-location", "value"),
    State("ig-conn-auth-key-name", "value"),
    State("ig-conn-auth-secret-val", "value"),
    State("ig-conn-auth-username", "value"),
    State("ig-conn-auth-token-url", "value"),
    State("ig-conn-auth-client-id", "value"),
    State("ig-conn-auth-scope", "value"),
    State("ig-conn-oauth-client-auth", "value"),
    State("ig-conn-login-url", "value"),
    State("ig-conn-login-method", "value"),
    State("ig-conn-login-ct", "value"),
    State("ig-conn-login-body", "value"),
    State("ig-conn-token-path", "value"),
    State("ig-conn-session-loc", "value"),
    State("ig-conn-session-hdr", "value"),
    State("ig-conn-token-prefix", "value"),
    State("ig-conn-default-headers", "value"),
    State("ig-conn-timeout", "value"),
    State("ig-conn-verify-ssl", "checked"),
    State("ig-conn-allow-private", "checked"),
    State("ig-conn-test-path", "value"),
    State("ig-flow-connector-id", "value"),
    State("ig-flow-endpoint-path", "value"),
    State("ig-flow-http-method", "value"),
    State("ig-flow-records-path", "value"),
    State("ig-flow-pagination-mode", "value"),
    State("ig-flow-pagination-loc", "value"),
    State("ig-flow-page-param", "value"),
    State("ig-flow-max-retries", "value"),
    State("ig-flow-concurrency", "value"),
    State("ig-flow-next-cursor-path", "value"),
    State("ig-flow-query-params", "value"),
    State("ig-flow-body-json", "value"),
    prevent_initial_call=True,
)
def handle_json_inspector_modal(
    conn_inspect_clicks: int | None,
    flow_inspect_clicks: int | None,
    apply_tok_clicks: list[int | None],
    apply_rec_clicks: list[int | None],
    conn_id: int | None,
    base_url: str | None,
    auth_type: str | None,
    auth_loc: str | None,
    auth_key: str | None,
    auth_sec: str | None,
    auth_user: str | None,
    auth_tok_url: str | None,
    auth_cid: str | None,
    auth_scope: str | None,
    oauth_client_auth: str | None,
    login_url: str | None,
    login_method: str | None,
    login_ct: str | None,
    login_body: str | None,
    token_path: str | None,
    session_loc: str | None,
    session_hdr: str | None,
    token_prefix: str | None,
    default_hdrs: str | None,
    timeout_s: str | None,
    verify_ssl: bool | None,
    allow_priv: bool | None,
    test_path: str | None,
    flow_conn_id: str | None,
    flow_ep: str | None,
    flow_method: str | None,
    flow_rec_path: str | None,
    flow_pag_mode: str | None,
    flow_pag_loc: str | None,
    flow_page_param: str | None,
    flow_max_retries: str | None,
    flow_concurrency: str | None,
    flow_cursor_path: str | None,
    flow_qp_text: str | None,
    flow_body_text: str | None,
) -> tuple[Any, ...]:
    _ = apply_tok_clicks, apply_rec_clicks
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 6
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 5 + ([toast_error("Phiên đăng nhập đã hết hạn.")],)

    if isinstance(trig, dict) and trig.get("type") == "ig-apply-token-path-btn":
        chosen_p = str(trig["path"])
        return (
            False,
            dash.no_update,
            dash.no_update,
            chosen_p,
            dash.no_update,
            [toast_success(f"Đã gán đường dẫn lấy Token: {chosen_p}", title="Đã chọn trường Token")],
        )

    if isinstance(trig, dict) and trig.get("type") == "ig-apply-records-path-btn":
        chosen_rp = str(trig["path"])
        return (
            False,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            chosen_rp,
            [toast_success(f"Đã gán đường dẫn mảng bản ghi: {chosen_rp}", title="Đã chọn đường dẫn")],
        )

    if trig == "ig-conn-inspect-json-btn" and conn_inspect_clicks:
        auth_t = str(auth_type or "NONE").strip().upper()
        sec_str = str(auth_sec).strip() if auth_sec and str(auth_sec).strip() else None
        parsed_dh: dict[str, str] | None = None
        if default_hdrs and default_hdrs.strip():
            try:
                loaded = json.loads(default_hdrs.strip())
                if not isinstance(loaded, dict):
                    return (dash.no_update,) * 5 + ([toast_error("Headers mặc định phải là đối tượng JSON {...}.")],)
                parsed_dh = {str(k): str(v) for k, v in loaded.items() if v is not None}
            except Exception as exc:
                return (dash.no_update,) * 5 + (
                    [toast_error(f"Cú pháp Headers mặc định không hợp lệ: {exc}".replace(chr(33), "."))],
                )
        try:
            t_int = int(timeout_s) if timeout_s and str(timeout_s).strip() else 30
        except ValueError:
            t_int = 30

        auth_cfg = _build_connector_auth_cfg_dict(
            connector_id=conn_id,
            auth_t=auth_t,
            auth_location=auth_loc,
            auth_key_name=auth_key,
            sec_str=sec_str,
            auth_username=auth_user,
            auth_token_url=auth_tok_url,
            auth_client_id=auth_cid,
            auth_scope=auth_scope,
            oauth_client_auth_method=oauth_client_auth,
            login_url=login_url,
            login_method=login_method,
            login_content_type=login_ct,
            login_body=login_body,
            token_extract_path=token_path,
            session_location=session_loc,
            session_header_name=session_hdr,
            token_prefix=token_prefix,
        )
        draft: dict[str, Any] = {
            "base_url": str(base_url or "").strip(),
            "auth_type": auth_t,
            "timeout_sec": t_int,
            "verify_ssl": bool(verify_ssl),
            "allow_private_net": bool(allow_priv),
        }
        if parsed_dh is not None:
            draft["default_headers"] = parsed_dh
        if auth_cfg is not None:
            draft["auth_config"] = auth_cfg

        res = inspect_api_connector_json(
            ctx,
            connector_id=conn_id,
            draft_payload=draft,
            endpoint_path=str(test_path or "/").strip() or "/",
        )
        if not res.ok or not res.data:
            err = _format_service_error(res, "Không thể lấy JSON phản hồi từ kết nối API.")
            return (dash.no_update,) * 5 + ([toast_error(err, title="Lỗi gọi thử API")],)

        modal_ui = render_json_inspector_modal_content(res.data, mode="connector")
        return (
            True,
            "JSON phản hồi xác thực / thử kết nối REST API",
            modal_ui,
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    if trig == "ig-flow-inspect-json-btn" and flow_inspect_clicks:
        try:
            fcid = _opt_positive_int(flow_conn_id)
        except ValueError:
            fcid = None
        if not fcid:
            return (dash.no_update,) * 5 + ([toast_error("Vui lòng chọn Kết nối REST API trước khi xem JSON gốc.")],)

        src_cfg, src_err = _build_rest_source_config_from_inputs(
            endpoint_path=flow_ep,
            http_method=flow_method,
            records_json_path=flow_rec_path or "AUTO",
            pagination_mode=flow_pag_mode,
            pagination_location=flow_pag_loc,
            page_param=flow_page_param,
            max_retries=flow_max_retries,
            concurrency=flow_concurrency,
            next_cursor_path=flow_cursor_path,
            query_params_text=flow_qp_text,
            body_json_text=flow_body_text,
        )
        if src_err or src_cfg is None:
            return (dash.no_update,) * 5 + ([toast_error(src_err or "Cấu hình nguồn không hợp lệ.")],)

        res_fl = fetch_flow_raw_json_preview(ctx, api_connector_id=fcid, source_config=src_cfg)
        if not res_fl.ok or not res_fl.data:
            err = _format_service_error(res_fl, "Không thể lấy JSON gốc từ endpoint nguồn.")
            return (dash.no_update,) * 5 + ([toast_error(err, title="Lỗi lấy JSON gốc")],)

        modal_ui = render_json_inspector_modal_content(res_fl.data, mode="flow")
        return (
            True,
            "JSON kết quả gốc từ API nguồn dữ liệu",
            modal_ui,
            dash.no_update,
            dash.no_update,
            dash.no_update,
        )

    return (dash.no_update,) * 6


# --- Tab 3 Callbacks: Inbound Webhooks ---


@callback(
    Output("ig-in-selected-id", "data"),
    Output("ig-in-row-version", "data"),
    Output("ig-in-form-title", "children"),
    Output("ig-in-url-display", "children"),
    Output("ig-in-code", "value"),
    Output("ig-in-code", "disabled"),
    Output("ig-in-name", "value"),
    Output("ig-in-flow-id", "value"),
    Output("ig-in-auth-mode", "value"),
    Output("ig-in-sig-header", "value"),
    Output("ig-in-ts-header", "value"),
    Output("ig-in-max-bytes", "value"),
    Output("ig-in-is-active", "checked"),
    Output("ig-in-custom-secret", "value"),
    Output("ig-in-secret-banner", "children", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Input("ig-in-new-btn", "n_clicks"),
    Input({"type": "ig-in-item-btn", "id": ALL}, "n_clicks"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_inbound_select_or_new(
    new_clicks: int | None,
    item_clicks: list[int | None],
    seq: int | None,
) -> tuple[Any, ...]:
    _ = new_clicks, item_clicks
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 16
    trig = ctx_dash.triggered_id

    if trig == "ig-in-new-btn":
        return (
            None,
            None,
            "Cấu hình cổng Inbound Webhook mới",
            None,
            "",
            False,
            "",
            None,
            "HMAC_SHA256",
            "X-Webhook-Signature",
            "X-Webhook-Timestamp",
            "5242880",
            True,
            "",
            None,
            int(seq or 0) + 1,
        )

    if isinstance(trig, dict) and trig.get("type") == "ig-in-item-btn":
        ctx = get_current_ctx()
        if ctx is None:
            return (dash.no_update,) * 16
        eid = int(trig["id"])
        res = get_webhook_endpoint(ctx, eid)
        if not res.ok or not res.data:
            return (dash.no_update,) * 16
        d = res.data
        url_badges = dmc.Group(
            gap=6,
            children=[
                html.Code(f"POST {d['webhook_path']}", className="ig-mono"),
                dmc.Badge("Khóa bí mật: Đã cấu hình", size="xs", variant="light", color="teal"),
            ],
        )
        return (
            eid,
            int(d.get("row_version") or 1),
            f"Cổng nhận: {d['code']}",
            url_badges,
            str(d["code"]),
            True,
            str(d["name"]),
            str(d["flow_id"]),
            str(d.get("auth_mode") or "HMAC_SHA256"),
            str(d.get("signature_header") or "X-Webhook-Signature"),
            str(d.get("timestamp_header") or "X-Webhook-Timestamp"),
            str(d.get("max_payload_bytes") or 5_242_880),
            bool(d.get("is_active", True)),
            "",
            None,
            int(seq or 0) + 1,
        )

    return (dash.no_update,) * 16


@callback(
    Output("ig-in-selected-id", "data", allow_duplicate=True),
    Output("ig-in-row-version", "data", allow_duplicate=True),
    Output("ig-in-form-title", "children", allow_duplicate=True),
    Output("ig-in-url-display", "children", allow_duplicate=True),
    Output("ig-in-code", "disabled", allow_duplicate=True),
    Output("ig-in-custom-secret", "value", allow_duplicate=True),
    Output("ig-in-secret-banner", "children", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-in-save-btn", "n_clicks"),
    Input("ig-in-rotate-btn", "n_clicks"),
    Input("ig-in-process-now-btn", "n_clicks"),
    State("ig-in-selected-id", "data"),
    State("ig-in-row-version", "data"),
    State("ig-in-code", "value"),
    State("ig-in-name", "value"),
    State("ig-in-flow-id", "value"),
    State("ig-in-auth-mode", "value"),
    State("ig-in-sig-header", "value"),
    State("ig-in-ts-header", "value"),
    State("ig-in-max-bytes", "value"),
    State("ig-in-custom-secret", "value"),
    State("ig-in-is-active", "checked"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_inbound_actions(
    save_clicks: int | None,
    rotate_clicks: int | None,
    proc_clicks: int | None,
    ep_id: int | None,
    row_ver: int | None,
    code: str | None,
    name: str | None,
    flow_id: str | None,
    auth_mode: str | None,
    sig_hdr: str | None,
    ts_hdr: str | None,
    max_bytes: str | None,
    custom_sec: str | None,
    is_active: bool | None,
    seq: int | None,
) -> tuple[Any, ...]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 9
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()

    if trig == "ig-in-save-btn" and save_clicks:
        saved_id, err, saved, plain_once = submit_inbound_endpoint_form(
            ctx,
            endpoint_id=ep_id,
            code=code,
            name=name,
            flow_id=flow_id,
            auth_mode=auth_mode,
            signature_header=sig_hdr,
            timestamp_header=ts_hdr,
            max_payload_bytes=max_bytes,
            custom_secret=custom_sec,
            is_active=bool(is_active),
            row_version=row_ver,
        )
        if err or saved_id is None or saved is None:
            return (dash.no_update,) * 8 + ([toast_error(err or "Lỗi lưu cổng Webhook.")],)
        url_badges = dmc.Group(
            gap=6,
            children=[
                html.Code(f"POST {saved['webhook_path']}", className="ig-mono"),
                dmc.Badge("Khóa bí mật: Đã cấu hình", size="xs", variant="light", color="teal"),
            ],
        )
        banner = render_one_time_secret_banner(
            plain_once,
            code_id="ig-in-plain-secret-code",
            label=f"Khóa bí mật của cổng {saved['code']}",
        )
        return (
            saved_id,
            int(saved.get("row_version") or 1),
            f"Cổng nhận: {saved['code']}",
            url_badges,
            True,
            "",
            banner,
            int(seq or 0) + 1,
            [toast_success(f"Đã lưu cổng nhận POST {saved['webhook_path']}.", title="Lưu thành công")],
        )

    if trig == "ig-in-rotate-btn" and rotate_clicks:
        new_sec, err = rotate_inbound_secret_action(ctx, ep_id)
        if err or not new_sec:
            return (dash.no_update,) * 8 + ([toast_error(err or "Lỗi xoay khóa.")],)
        banner = render_one_time_secret_banner(
            new_sec,
            code_id="ig-in-plain-secret-code",
            label="Đã xoay khóa bí mật Inbound Webhook mới",
        )
        return (dash.no_update,) * 6 + (
            banner,
            int(seq or 0) + 1,
            [toast_success("Đã sinh khóa bí mật mới (chỉ hiển thị 1 lần).", title="Xoay khóa thành công")],
        )

    if trig == "ig-in-process-now-btn" and proc_clicks:
        if ctx is None or not _can_edit_integrations(ctx):
            return (dash.no_update,) * 8 + ([toast_error("Không đủ quyền thực hiện.")],)
        cnt = process_pending_webhook_inbox(limit=20)
        return (dash.no_update,) * 7 + (
            int(seq or 0) + 1,
            [toast_success(f"Đã xử lý {cnt} sự kiện đang chờ trong Inbox.", title="Xử lý Inbox hoàn tất")],
        )

    return (dash.no_update,) * 9


# --- Tab 4 Callbacks: Outbound Webhooks ---


@callback(
    Output("ig-out-selected-id", "data"),
    Output("ig-out-row-version", "data"),
    Output("ig-out-form-title", "children"),
    Output("ig-out-code", "value"),
    Output("ig-out-code", "disabled"),
    Output("ig-out-name", "value"),
    Output("ig-out-target-url", "value"),
    Output("ig-out-events", "data", allow_duplicate=True),
    Output("ig-out-events", "value"),
    Output("ig-out-filter-template-id", "value"),
    Output("ig-out-filter-dataset-id", "value"),
    Output("ig-out-filter-report", "value"),
    Output("ig-out-filter-field-equals", "value"),
    Output("ig-out-dest-auth-type", "value"),
    Output("ig-out-connector-id", "value"),
    Output("ig-out-dest-header-name", "value"),
    Output("ig-out-dest-username", "value"),
    Output("ig-out-dest-secret", "value"),
    Output("ig-out-dest-secret", "placeholder"),
    Output("ig-out-custom-headers", "value"),
    Output("ig-out-custom-headers", "placeholder"),
    Output("ig-out-payload-mode", "value"),
    Output("ig-out-payload-template", "value"),
    Output("ig-out-timeout", "value"),
    Output("ig-out-max-retries", "value"),
    Output("ig-out-allow-private", "checked"),
    Output("ig-out-is-active", "checked"),
    Output("ig-out-custom-secret", "value"),
    Output("ig-out-secret-banner", "children", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Input("ig-out-new-btn", "n_clicks"),
    Input({"type": "ig-out-item-btn", "id": ALL}, "n_clicks"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_outbound_select_or_new(
    new_clicks: int | None,
    item_clicks: list[int | None],
    seq: int | None,
) -> tuple[Any, ...]:
    _ = new_clicks, item_clicks
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 30
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()
    admin_flag = is_admin(ctx) if ctx else False

    if trig == "ig-out-new-btn":
        return (
            None,
            None,
            "Đăng ký Outbound Webhook mới (chỉ ADMIN quản trị)",
            "",
            not admin_flag,
            "",
            "",
            _load_outbound_event_catalog(ctx),
            ["RECON_RUN_COMPLETED", "INGEST_COMPLETED"],
            "",
            "",
            None,
            "",
            "NONE",
            None,
            "X-API-Key",
            "",
            "",
            "Nhập khóa hoặc token của hệ thống ngoài...",
            "",
            'VD: {"X-Tenant-Id": "VN01"}',
            "STANDARD",
            "",
            "10",
            "5",
            False,
            True,
            "",
            None,
            int(seq or 0) + 1,
        )

    if isinstance(trig, dict) and trig.get("type") == "ig-out-item-btn":
        if ctx is None:
            return (dash.no_update,) * 30
        sid = int(trig["id"])
        res = get_webhook_subscription(ctx, sid)
        if not res.ok or not res.data:
            return (dash.no_update,) * 30
        d = res.data
        ef = d.get("event_filter") or {}
        d_meta = d.get("dest_auth_meta") or {}
        has_d_sec = bool(d.get("has_dest_auth_secret"))
        saved_hdr_names = list(d.get("custom_header_names") or [])
        saved_events = list(d.get("events") or list(WEBHOOK_EVENT_TYPES[:1]))
        sec_ph = (
            "Đã mã hóa (••••) — để trống nếu giữ nguyên" if has_d_sec else "Nhập khóa hoặc token của hệ thống ngoài..."
        )
        ch_ph = (
            f"Đã mã hóa ({', '.join(saved_hdr_names)}) — nhập JSON mới nếu thay đổi"
            if saved_hdr_names
            else 'VD: {"X-Tenant-Id": "VN01"}'
        )
        return (
            sid,
            int(d.get("row_version") or 1),
            f"Đăng ký Outbound: {d['code']}",
            str(d["code"]),
            True,
            str(d["name"]),
            str(d["target_url"]),
            _load_outbound_event_catalog(ctx, extra_events=saved_events),
            saved_events,
            str(ef.get("template_id") or ""),
            str(ef.get("dataset_id") or ""),
            str(ef["report_id"]) if ef.get("report_id") is not None else None,
            format_field_equals_text(ef.get("field_equals")),
            str(d.get("dest_auth_type") or "NONE").upper(),
            str(d["api_connector_id"]) if d.get("api_connector_id") else None,
            str(d_meta.get("header_name") or "X-API-Key"),
            str(d_meta.get("username") or ""),
            "",
            sec_ph,
            "",
            ch_ph,
            str(d.get("payload_mode") or "STANDARD").upper(),
            str(d.get("payload_template") or ""),
            str(d.get("timeout_sec") or 10),
            str(d.get("max_retries") or 5),
            bool(d.get("allow_private_net", False)),
            bool(d.get("is_active", True)),
            "",
            None,
            int(seq or 0) + 1,
        )

    return (dash.no_update,) * 30


@callback(
    Output("ig-out-selected-id", "data", allow_duplicate=True),
    Output("ig-out-row-version", "data", allow_duplicate=True),
    Output("ig-out-form-title", "children", allow_duplicate=True),
    Output("ig-out-code", "disabled", allow_duplicate=True),
    Output("ig-out-custom-secret", "value", allow_duplicate=True),
    Output("ig-out-dest-secret", "value", allow_duplicate=True),
    Output("ig-out-custom-headers", "value", allow_duplicate=True),
    Output("ig-out-secret-banner", "children", allow_duplicate=True),
    Output("ig-refresh-seq", "data", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-out-save-btn", "n_clicks"),
    Input("ig-out-ping-btn", "n_clicks"),
    Input("ig-out-rotate-btn", "n_clicks"),
    Input("ig-out-delete-btn", "n_clicks"),
    Input("ig-out-deliver-now-btn", "n_clicks"),
    State("ig-out-selected-id", "data"),
    State("ig-out-row-version", "data"),
    State("ig-out-code", "value"),
    State("ig-out-name", "value"),
    State("ig-out-target-url", "value"),
    State("ig-out-events", "value"),
    State("ig-out-timeout", "value"),
    State("ig-out-max-retries", "value"),
    State("ig-out-filter-template-id", "value"),
    State("ig-out-filter-dataset-id", "value"),
    State("ig-out-filter-report", "value"),
    State("ig-out-filter-field-equals", "value"),
    State("ig-out-custom-secret", "value"),
    State("ig-out-dest-auth-type", "value"),
    State("ig-out-connector-id", "value"),
    State("ig-out-dest-header-name", "value"),
    State("ig-out-dest-username", "value"),
    State("ig-out-dest-secret", "value"),
    State("ig-out-custom-headers", "value"),
    State("ig-out-payload-mode", "value"),
    State("ig-out-payload-template", "value"),
    State("ig-out-allow-private", "checked"),
    State("ig-out-is-active", "checked"),
    State("ig-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_outbound_actions(
    save_clicks: int | None,
    ping_clicks: int | None,
    rotate_clicks: int | None,
    del_clicks: int | None,
    deliver_clicks: int | None,
    sub_id: int | None,
    row_ver: int | None,
    code: str | None,
    name: str | None,
    target_url: str | None,
    events: list[str] | None,
    timeout_s: str | None,
    max_retries: str | None,
    f_tid: str | None,
    f_did: str | None,
    f_rid: str | None,
    f_field_eq: str | None,
    custom_sec: str | None,
    dest_auth_type: str | None,
    dest_conn_id: str | None,
    dest_hdr_name: str | None,
    dest_username: str | None,
    dest_secret: str | None,
    custom_hdrs_txt: str | None,
    payload_mode: str | None,
    payload_tpl_txt: str | None,
    allow_priv: bool | None,
    is_active: bool | None,
    seq: int | None,
) -> tuple[Any, ...]:
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 10
    trig = ctx_dash.triggered_id
    ctx = get_current_ctx()

    if trig == "ig-out-save-btn" and save_clicks:
        saved_id, err, saved, plain_once = submit_outbound_sub_form(
            ctx,
            sub_id=sub_id,
            code=code,
            name=name,
            target_url=target_url,
            events=events,
            timeout_sec=timeout_s,
            max_retries=max_retries,
            filter_template_id=f_tid,
            filter_dataset_id=f_did,
            filter_report_id=f_rid,
            filter_field_equals_text=f_field_eq,
            custom_secret=custom_sec,
            allow_private_net=bool(allow_priv),
            is_active=bool(is_active),
            row_version=row_ver,
            dest_auth_type=dest_auth_type,
            api_connector_id=dest_conn_id,
            dest_header_name=dest_hdr_name,
            dest_username=dest_username,
            dest_secret=dest_secret,
            custom_headers_text=custom_hdrs_txt,
            payload_mode=payload_mode,
            payload_template=payload_tpl_txt,
        )
        if err or saved_id is None or saved is None:
            return (dash.no_update,) * 9 + ([toast_error(err or "Lỗi lưu đăng ký Outbound.")],)
        banner = render_one_time_secret_banner(
            plain_once,
            code_id="ig-out-plain-secret-code",
            label=f"Khóa ký HMAC của đăng ký {saved['code']}",
        )
        return (
            saved_id,
            int(saved.get("row_version") or 1),
            f"Đăng ký Outbound: {saved['code']}",
            True,
            "",
            "",
            "",
            banner,
            int(seq or 0) + 1,
            [toast_success(f"Đã lưu đăng ký Outbound Webhook {saved['code']}.", title="Lưu thành công")],
        )

    if trig == "ig-out-ping-btn" and ping_clicks:
        _, err = ping_outbound_sub_action(ctx, sub_id)
        if err:
            return (dash.no_update,) * 8 + (
                int(seq or 0) + 1,
                [toast_error(err, title="Ping thất bại")],
            )
        return (dash.no_update,) * 8 + (
            int(seq or 0) + 1,
            [
                toast_success(
                    "Đích nhận đã phản hồi HTTP 200 cho bản tin WEBHOOK_PING ký HMAC.", title="Ping thành công"
                )
            ],
        )

    if trig == "ig-out-rotate-btn" and rotate_clicks:
        new_sec, err = rotate_outbound_secret_action(ctx, sub_id)
        if err or not new_sec:
            return (dash.no_update,) * 9 + ([toast_error(err or "Lỗi xoay khóa.")],)
        banner = render_one_time_secret_banner(
            new_sec,
            code_id="ig-out-plain-secret-code",
            label="Đã xoay khóa ký HMAC Outbound mới",
        )
        return (dash.no_update,) * 7 + (
            banner,
            int(seq or 0) + 1,
            [toast_success("Đã xoay khóa ký HMAC mới (hiển thị 1 lần).", title="Xoay khóa thành công")],
        )

    if trig == "ig-out-delete-btn" and del_clicks:
        ok, msg = delete_outbound_sub_action(ctx, sub_id)
        if not ok:
            return (dash.no_update,) * 9 + ([toast_error(msg)],)
        return (
            None,
            None,
            "Đăng ký Outbound Webhook mới (chỉ ADMIN quản trị)",
            False,
            "",
            "",
            "",
            None,
            int(seq or 0) + 1,
            [toast_success(msg, title="Đã xóa đăng ký")],
        )

    if trig == "ig-out-deliver-now-btn" and deliver_clicks:
        if ctx is None or not is_admin(ctx):
            return (dash.no_update,) * 9 + ([toast_error("Chỉ ADMIN mới được gửi hàng đợi Outbox.")],)
        stats = deliver_pending_outbox(limit=20)
        return (dash.no_update,) * 8 + (
            int(seq or 0) + 1,
            [
                toast_success(
                    f"Đã gửi thành công {stats.get('delivered', 0)} bản tin Outbox.",
                    title="Gửi Outbox hoàn tất",
                )
            ],
        )

    return (dash.no_update,) * 10


@callback(
    Output("ig-json-modal", "opened", allow_duplicate=True),
    Output("ig-json-modal", "title", allow_duplicate=True),
    Output("ig-json-modal-content", "children", allow_duplicate=True),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-out-preview-payload-btn", "n_clicks"),
    State("ig-out-payload-mode", "value"),
    State("ig-out-payload-template", "value"),
    State("ig-out-events", "value"),
    prevent_initial_call=True,
)
def handle_outbound_payload_preview(
    preview_clicks: int | None,
    payload_mode: str | None,
    payload_tpl_txt: str | None,
    events: list[str] | None,
) -> tuple[Any, ...]:
    if not preview_clicks:
        return (dash.no_update,) * 4
    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 3 + ([toast_error("Phiên đăng nhập đã hết hạn.")],)

    sample_ev = str(events[0]).strip().upper() if events else "INGEST_COMPLETED"
    res = preview_outbound_payload(
        ctx,
        payload_mode=str(payload_mode or "STANDARD"),
        payload_template=payload_tpl_txt,
        sample_event_type=sample_ev,
    )
    if not res.ok or not res.data:
        err = _format_service_error(res, "Mẫu JSON Payload không hợp lệ.")
        return (dash.no_update,) * 3 + ([toast_error(err, title="Lỗi cú pháp mẫu Payload")],)

    modal_ui = render_outbound_preview_modal_content(
        res.data,
        selected_events=events,
        active_event=sample_ev,
    )
    return (
        True,
        "Xem trước nội dung JSON Outbound Webhook",
        modal_ui,
        dash.no_update,
    )


@callback(
    Output("ig-out-preview-body", "children"),
    Output("ig-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ig-out-preview-event-select", "value"),
    State("ig-out-payload-mode", "value"),
    State("ig-out-payload-template", "value"),
    prevent_initial_call=True,
)
def handle_outbound_preview_event_change(
    sample_event_type: str | None,
    payload_mode: str | None,
    payload_tpl_txt: str | None,
) -> tuple[Any, Any]:
    if not sample_event_type or not str(sample_event_type).strip():
        return dash.no_update, dash.no_update
    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    res = preview_outbound_payload(
        ctx,
        payload_mode=str(payload_mode or "STANDARD"),
        payload_template=payload_tpl_txt,
        sample_event_type=str(sample_event_type).strip().upper(),
    )
    if not res.ok or not res.data:
        err = _format_service_error(res, "Mẫu JSON Payload không hợp lệ.")
        return dash.no_update, [toast_error(err, title="Lỗi cú pháp mẫu Payload")]

    return render_outbound_preview_body(res.data), dash.no_update
