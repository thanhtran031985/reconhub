"""Trang Inbound Data API Studio (/inbound-apis) — Task 1016 Bước 3.

Giao diện 3 Tab Master–Detail chuẩn Fluent Compact:
1. Cấu hình API & Mapping: Danh sách Inbound API (Tabulator + Saved Views + Ẩn/hiện cột + 3-dot Menu),
   Sơ đồ Pipeline 4 chặng tĩnh và 4 sub-tab (Tổng quan & Auth, Luật Validate, Mapping Cha–Con, cURL & Tích hợp).
   Áp dụng khóa SEC-001 khi API đang bật, khóa bí mật hiển thị 1 lần và cài bộ mẫu chuẩn O2C / P2P.
2. Chạy thử Dry-Run & Mô phỏng: Chọn API, chọn preset payload mẫu, chỉnh JSON và chạy thử Dry-Run
   (hiển thị lỗi 422 / dự báo DML từng bảng Cha–Con) hoặc gửi thật qua FastAPI nội bộ (chỉ ADMIN).
3. Nhật ký & Hàng đợi: Lọc nhật ký tiếp nhận (Tabulator), xem chi tiết payload/header đã che bí mật,
   phát lại (Replay) bản ghi lỗi và xóa log cũ theo yêu cầu (chỉ ADMIN).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, clientside_callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash_iconify import DashIconify
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.core.time import utc_now_naive
from app.engine.json_extract import extract_sample_field_tree, parse_json_safe
from app.schemas.inbound_api import (
    AuthType,
    ConditionalRule,
    CrossFieldRule,
    DeletePolicy,
    ExecutionMode,
    FieldDataType,
    FieldValidationRule,
    InboundLogStatus,
    ReferentialCheckRule,
    WriteAction,
)
from app.services.inbound_api import (
    create_inbound_api,
    delete_inbound_api,
    dry_run_inbound_api,
    get_inbound_api,
    get_inbound_log_detail,
    list_inbound_apis,
    list_inbound_logs,
    list_inbound_studio_metadata,
    purge_inbound_logs,
    replay_inbound_log,
    rotate_inbound_api_secret,
    send_live_inbound_api_test,
    toggle_inbound_api_active,
    update_inbound_api,
)
from app.services.inbound_api_blueprints import (
    get_sample_payloads_for_api,
    install_inbound_blueprints,
    list_inbound_blueprints,
)
from app.services.perm import has_role, is_admin, page_gate
from app.ui.components.alert_box import alert_box
from app.ui.components.approval_flow_diagram import format_vn_datetime
from app.ui.components.inbound_api_builders import (
    AUTH_TYPE_LABELS,
    INBOUND_STATUS_META,
    WRITE_ACTION_LABELS,
    build_inbound_curl_snippets,
    inbound_status_badge,
    render_dry_run_result_panel,
    render_inbound_pipeline_card,
    render_log_detail_panel,
    render_sample_field_tree,
    render_targets_list,
    render_validation_rules_list,
)
from app.ui.components.notification import toast_error, toast_success, toast_warning
from app.ui.components.page_header import page_header
from app.ui.components.saved_view_toolbar import (
    register_saved_view_callbacks,
    saved_view_modals,
    saved_view_toolbar,
)

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/inbound-apis",
        title="API Dữ liệu vào",
        name="API Dữ liệu vào",
    )
except Exception:
    pass

MENU_CODE = "inbound_apis"

# Đăng ký clientside callbacks dùng chung cho thanh Saved View + Ẩn/hiện cột Tab 1 (UI-006)
register_saved_view_callbacks("ia-api", "window.inboundApiListCtrl")

_VN_TZ = timezone(timedelta(hours=7))

_REPLAYABLE_LOG_STATUSES: frozenset[str] = frozenset(
    {
        InboundLogStatus.FAILED.value,
        InboundLogStatus.DLQ.value,
        InboundLogStatus.VALIDATION_FAILED.value,
    }
)

# ---------------------------------------------------------------------------
# Hằng số lựa chọn UI (nhãn tiếng Việt sạch theo UI-007)
# ---------------------------------------------------------------------------

EXEC_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": ExecutionMode.SYNC.value, "label": "Đồng bộ (SYNC)"},
    {"value": ExecutionMode.ASYNC.value, "label": "Bất đồng bộ qua hàng đợi (ASYNC)"},
]

HTTP_METHOD_OPTIONS: list[dict[str, str]] = [
    {"value": "POST", "label": "POST"},
    {"value": "PUT", "label": "PUT"},
    {"value": "DELETE", "label": "DELETE"},
]

DELETE_POLICY_OPTIONS: list[dict[str, str]] = [
    {"value": DeletePolicy.SOFT_DELETE.value, "label": "Xóa mềm đánh dấu bản ghi"},
    {"value": DeletePolicy.HARD_DELETE.value, "label": "Xóa cứng khỏi bảng dữ liệu"},
]

AUTH_TYPE_OPTIONS: list[dict[str, str]] = [
    {"value": at.value, "label": AUTH_TYPE_LABELS.get(at.value, at.value)} for at in AuthType
]

ACTION_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": "PAYLOAD_FIELD", "label": "Đọc từ trường trong Payload"},
    {"value": "HTTP_METHOD", "label": "Xác định theo HTTP Method"},
    {"value": "FIXED", "label": "Cố định một hành động"},
]

DEFAULT_ACTION_OPTIONS: list[dict[str, str]] = [
    {"value": "INSERT", "label": "Thêm mới"},
    {"value": "UPDATE", "label": "Cập nhật"},
    {"value": "UPSERT", "label": "Thêm hoặc cập nhật"},
    {"value": "DELETE", "label": "Xóa bản ghi"},
]

WRITE_ACTION_OPTIONS: list[dict[str, str]] = [
    {"value": wa.value, "label": WRITE_ACTION_LABELS.get(wa.value, wa.value)} for wa in WriteAction
]

RULE_KIND_OPTIONS: list[dict[str, str]] = [
    {"value": "field", "label": "Theo trường và Danh mục"},
    {"value": "conditional", "label": "Điều kiện rẽ nhánh"},
    {"value": "cross_field", "label": "So sánh chéo và Tổng dòng con"},
    {"value": "referential", "label": "Đối chiếu khóa cha Dataset"},
]

FIELD_DTYPE_OPTIONS: list[dict[str, str]] = [
    {"value": "", "label": "Không ép kiểu"},
    *[{"value": dt.value, "label": dt.value} for dt in FieldDataType],
]

COND_OP_OPTIONS: list[dict[str, str]] = [
    {"value": "eq", "label": "Bằng (=)"},
    {"value": "neq", "label": "Khác (≠)"},
    {"value": "in", "label": "Thuộc danh sách"},
    {"value": "empty", "label": "Rỗng"},
    {"value": "not_empty", "label": "Có giá trị"},
    {"value": "gt", "label": "Lớn hơn (>)"},
    {"value": "gte", "label": "Lớn hơn hoặc bằng (≥)"},
    {"value": "lt", "label": "Nhỏ hơn (<)"},
    {"value": "lte", "label": "Nhỏ hơn hoặc bằng (≤)"},
]

CROSS_OP_OPTIONS: list[dict[str, str]] = [
    {"value": "eq", "label": "Bằng (=)"},
    {"value": "neq", "label": "Khác (≠)"},
    {"value": "gt", "label": "Lớn hơn (>)"},
    {"value": "gte", "label": "Lớn hơn hoặc bằng (≥)"},
    {"value": "lt", "label": "Nhỏ hơn (<)"},
    {"value": "lte", "label": "Nhỏ hơn hoặc bằng (≤)"},
]

LOG_STATUS_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "", "label": "Tất cả trạng thái"},
    *[
        {
            "value": st.value,
            "label": INBOUND_STATUS_META.get(st.value, (st.value, "off", "lucide:circle"))[0],
        }
        for st in InboundLogStatus
    ],
]

# Danh sách input form cấu hình API để đồng bộ giá trị và trạng thái khóa SEC-001
_API_FORM_FIELD_IDS: tuple[str, ...] = (
    "ia-f-code",
    "ia-f-name",
    "ia-f-description",
    "ia-f-execution-mode",
    "ia-f-allowed-methods",
    "ia-f-delete-policy",
    "ia-f-auth-type",
    "ia-f-sig-header",
    "ia-f-ts-header",
    "ia-f-apikey-header",
    "ia-f-oauth-client-id",
    "ia-f-oauth-ttl",
    "ia-f-oauth-scope",
    "ia-f-action-mode",
    "ia-f-action-field",
    "ia-f-default-action",
    "ia-f-event-version-col",
    "ia-f-max-payload-mb",
    "ia-f-max-retries",
    "ia-f-retention-days",
    "ia-f-async-validate",
    "ia-f-emit-event",
)

_API_SWITCH_FIELD_IDS: frozenset[str] = frozenset({"ia-f-async-validate", "ia-f-emit-event"})


# ---------------------------------------------------------------------------
# Pure Helpers — Quyền, Khử secret, Định dạng & Chuẩn hóa
# ---------------------------------------------------------------------------


def _clean_msg(text: Any, fallback: str = "Đã xảy ra lỗi khi xử lý yêu cầu.") -> str:
    raw = str(text or "").strip()
    if not raw:
        return fallback
    return raw.replace("!", ".").strip()


def _format_service_error(res: Any, fallback: str) -> str:
    base = _clean_msg(getattr(res, "message", None), fallback)
    details = getattr(res, "details", None)
    if isinstance(details, Mapping):
        errs = details.get("errors")
        if isinstance(errs, list) and errs:
            parts: list[str] = []
            for item in errs[:3]:
                if isinstance(item, Mapping):
                    fld = str(item.get("field") or "").strip()
                    emsg = _clean_msg(str(item.get("message") or "").replace("Value error, ", ""), "")
                    if emsg:
                        parts.append(f"{fld}: {emsg}" if fld else emsg)
            if parts:
                return f"{base} ({'; '.join(parts)})"
    return base


def _format_pydantic_error(exc: ValidationError, fallback: str = "Cấu hình luật không hợp lệ.") -> str:
    parts: list[str] = []
    for err in exc.errors()[:2]:
        loc = ".".join(str(x) for x in (err.get("loc") or ()) if str(x))
        msg = _clean_msg(str(err.get("msg") or "").replace("Value error, ", ""), "")
        if msg:
            parts.append(f"{loc}: {msg}" if loc else msg)
    if parts:
        return f"Luật không hợp lệ: {'; '.join(parts)}"
    return fallback


def _int_or_default(val: Any, default: int) -> int:
    if val is None or val == "" or isinstance(val, bool):
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _compute_permissions(ctx: Ctx | None) -> dict[str, bool]:
    if ctx is None:
        return {
            "can_edit": False,
            "can_operate": False,
            "is_admin": False,
        }
    return {
        "can_edit": bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER")),
        "can_operate": bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR")),
        "is_admin": bool(is_admin(ctx)),
    }


def _strip_api_secrets(data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Loại bỏ tuyệt đối mọi trường mã hóa (*_ENC) và khóa bí mật dạng rõ khỏi dict trước khi ghi Store."""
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
        if k_lower in {"secret", "client_secret", "api_secret", "password", "access_token", "token"}:
            continue
        if ("secret" in k_lower or "password" in k_lower) and not k_lower.startswith("has_"):
            continue
        if isinstance(val, Mapping):
            cleaned[k] = _strip_api_secrets(val)
        elif isinstance(val, list):
            cleaned[k] = [_strip_api_secrets(item) if isinstance(item, Mapping) else item for item in val]
        else:
            cleaned[k] = val
    return cleaned


def _resolve_ingest_base_url() -> str:
    settings = get_settings()
    raw_host = (settings.RECON_RELAY_API_HOST or "127.0.0.1").strip()
    host = "127.0.0.1" if raw_host in ("", "0.0.0.0", "::") else raw_host
    port = int(settings.RECON_RELAY_API_PORT)
    return f"http://{host}:{port}"


def _empty_rules_dict() -> dict[str, Any]:
    return {
        "records_path": "$",
        "fields": [],
        "conditional": [],
        "cross_field": [],
        "referential": [],
    }


def _normalize_rules_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        return _empty_rules_dict()
    return {
        "records_path": str(raw.get("records_path") or "$").strip() or "$",
        "fields": [dict(x) for x in (raw.get("fields") or []) if isinstance(x, Mapping)],
        "conditional": [dict(x) for x in (raw.get("conditional") or []) if isinstance(x, Mapping)],
        "cross_field": [dict(x) for x in (raw.get("cross_field") or []) if isinstance(x, Mapping)],
        "referential": [dict(x) for x in (raw.get("referential") or []) if isinstance(x, Mapping)],
    }


def _blank_api_detail() -> dict[str, Any]:
    return {
        "id": None,
        "code": "",
        "name": "",
        "description": "",
        "is_active": False,
        "execution_mode": ExecutionMode.SYNC.value,
        "allowed_methods": ["POST", "PUT", "DELETE"],
        "auth_type": AuthType.HMAC_SHA256.value,
        "has_secret": False,
        "signature_header": "X-ReconHub-Signature",
        "timestamp_header": "X-ReconHub-Timestamp",
        "api_key_header": "X-API-Key",
        "oauth_client_id": "",
        "oauth_token_ttl_sec": 3600,
        "oauth_scope": "",
        "max_payload_bytes": 5 * 1024 * 1024,
        "action_mode_config": {
            "mode": "PAYLOAD_FIELD",
            "action_field": "action",
            "default_action": "UPSERT",
        },
        "delete_policy": DeletePolicy.SOFT_DELETE.value,
        "event_version_col": "",
        "validation_rules": _empty_rules_dict(),
        "async_validate_on_ingest": True,
        "post_action_config": {"emit_outbound_event": True, "event_type": "INBOUND_API_APPLIED"},
        "max_retries": 3,
        "retention_warn_days": 30,
        "row_version": 1,
        "targets": [],
    }


def compute_api_lock_flags(
    detail: Mapping[str, Any] | None,
    *,
    can_edit: bool,
) -> dict[str, Any]:
    """Tính tập cờ khóa giao diện theo SEC-001.

    - Khi API đang bật (`is_active == True`) hoặc người dùng không có quyền sửa:
      khóa toàn bộ input cấu hình, nút Lưu, nút Xóa, nút Thêm luật, nút Lưu bảng đích.
    - Nút Tạm ngưng / Bật API giữ mở cho người có quyền sửa trên API đã lưu.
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
        "toggle_label": "Tạm ngưng" if is_active else "Bật API",
        "toggle_color": "warn" if is_active else "ok",
        "rotate_disabled": (not can_edit) or (not is_persisted),
        "delete_disabled": (not can_edit) or (not is_persisted) or is_active,
    }


def _extract_api_form_values(detail: Mapping[str, Any] | None) -> list[Any]:
    d = detail if isinstance(detail, Mapping) else _blank_api_detail()
    raw_methods = d.get("allowed_methods") or ["POST", "PUT", "DELETE"]
    if isinstance(raw_methods, str):
        methods = [m.strip().upper() for m in raw_methods.split(",") if m.strip()]
    else:
        methods = [str(m).strip().upper() for m in raw_methods if str(m).strip()]
    if not methods:
        methods = ["POST"]

    action_cfg = d.get("action_mode_config")
    act_map: Mapping[str, Any] = action_cfg if isinstance(action_cfg, Mapping) else {}
    post_cfg = d.get("post_action_config")
    post_map: Mapping[str, Any] = post_cfg if isinstance(post_cfg, Mapping) else {}

    max_bytes = _int_or_default(d.get("max_payload_bytes"), 5 * 1024 * 1024)
    max_mb = max(1, min(50, round(max_bytes / (1024 * 1024))))

    return [
        str(d.get("code") or ""),
        str(d.get("name") or ""),
        str(d.get("description") or ""),
        str(d.get("execution_mode") or ExecutionMode.SYNC.value),
        methods,
        str(d.get("delete_policy") or DeletePolicy.SOFT_DELETE.value),
        str(d.get("auth_type") or AuthType.HMAC_SHA256.value),
        str(d.get("signature_header") or "X-ReconHub-Signature"),
        str(d.get("timestamp_header") or "X-ReconHub-Timestamp"),
        str(d.get("api_key_header") or "X-API-Key"),
        str(d.get("oauth_client_id") or ""),
        _int_or_default(d.get("oauth_token_ttl_sec"), 3600),
        str(d.get("oauth_scope") or ""),
        str(act_map.get("mode") or "PAYLOAD_FIELD"),
        str(act_map.get("action_field") or "action"),
        str(act_map.get("default_action") or "UPSERT"),
        str(d.get("event_version_col") or ""),
        max_mb,
        _int_or_default(d.get("max_retries"), 3),
        _int_or_default(d.get("retention_warn_days"), 30),
        bool(d.get("async_validate_on_ingest", True)),
        bool(post_map.get("emit_outbound_event", True)),
    ]


def _normalize_api_grid_rows(items: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items or ():
        t_cnt = item.get("target_count")
        if t_cnt is None and isinstance(item.get("targets"), Sequence):
            t_cnt = len(item["targets"])
        rows.append(
            {
                "id": int(item["id"]),
                "code": str(item.get("code") or ""),
                "name": str(item.get("name") or ""),
                "auth_type": str(item.get("auth_type") or AuthType.HMAC_SHA256.value),
                "execution_mode": str(item.get("execution_mode") or ExecutionMode.SYNC.value),
                "is_active": bool(item.get("is_active", False)),
                "targets_count": int(t_cnt or 0),
                "updated_at": format_vn_datetime(item.get("updated_at") or item.get("created_at")),
            }
        )
    return rows


def _normalize_log_grid_rows(items: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items or ():
        ins = int(item.get("rows_inserted") or 0)
        upd = int(item.get("rows_updated") or 0)
        dlt = int(item.get("rows_deleted") or 0)
        rows.append(
            {
                "id": int(item["id"]),
                "api_id": int(item.get("api_id") or 0),
                "api_code": str(item.get("api_code") or ""),
                "http_method": str(item.get("http_method") or "POST"),
                "execution_mode": str(item.get("execution_mode") or "SYNC"),
                "status": str(item.get("status") or ""),
                "http_status": item.get("http_status"),
                "rows_inserted": ins,
                "rows_updated": upd,
                "rows_deleted": dlt,
                "rows_summary": f"+{ins} / ~{upd} / -{dlt}",
                "retry_count": int(item.get("retry_count") or 0),
                "received_at": format_vn_datetime(item.get("received_at")),
            }
        )
    return rows


def _build_api_select_options(
    apis: Sequence[Mapping[str, Any]] | None,
    *,
    include_all: bool = False,
) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = []
    if include_all:
        opts.append({"value": "", "label": "Tất cả API"})
    for item in apis or ():
        aid = str(item["id"])
        code = str(item.get("code") or "")
        name = str(item.get("name") or "")
        active_tag = "" if item.get("is_active") else " [Tạm ngưng]"
        opts.append({"value": aid, "label": f"{code} — {name}{active_tag}" if name else f"{code}{active_tag}"})
    return opts


def _build_dataset_options(meta: Mapping[str, Any] | None) -> list[dict[str, str]]:
    datasets = (meta or {}).get("datasets") or []
    return [
        {
            "value": str(ds["id"]),
            "label": f"{ds['code']} — {ds.get('name') or ds.get('table_name') or ''}".strip(" —"),
        }
        for ds in datasets
        if isinstance(ds, Mapping) and ds.get("id") is not None
    ]


def _build_dataset_code_options(meta: Mapping[str, Any] | None) -> list[dict[str, str]]:
    datasets = (meta or {}).get("datasets") or []
    return [
        {
            "value": str(ds["code"]),
            "label": f"{ds['code']} ({ds.get('table_name') or ''})",
        }
        for ds in datasets
        if isinstance(ds, Mapping) and ds.get("code")
    ]


def _build_lookup_options(meta: Mapping[str, Any] | None) -> list[dict[str, str]]:
    lts = (meta or {}).get("lookup_types") or []
    opts = [{"value": "", "label": "Không đối chiếu danh mục"}]
    for lt in lts:
        if isinstance(lt, Mapping) and lt.get("lookup_type"):
            code = str(lt["lookup_type"])
            name = str(lt.get("type_name") or "")
            opts.append({"value": code, "label": f"{code} — {name}" if name else code})
    return opts


def _dataset_map_from_meta(meta: Mapping[str, Any] | None) -> dict[int, Mapping[str, Any]]:
    datasets = (meta or {}).get("datasets") or []
    out: dict[int, Mapping[str, Any]] = {}
    for ds in datasets:
        if isinstance(ds, Mapping) and ds.get("id") is not None:
            out[int(ds["id"])] = ds
    return out


def _render_detail_status_header(detail: Mapping[str, Any] | None) -> Any:
    if not isinstance(detail, Mapping) or detail.get("id") is None:
        return dmc.Group(
            [
                DashIconify(icon="lucide:plus-circle", width=15),
                dmc.Text("Inbound API mới", size="xs", fw=600),
                dmc.Badge("Bản nháp", color="off", variant="light", size="xs"),
            ],
            gap="xs",
            align="center",
        )
    code = str(detail.get("code") or "")
    is_active = bool(detail.get("is_active", False))
    exec_mode = str(detail.get("execution_mode") or "SYNC")
    return dmc.Group(
        [
            dmc.Text(code, size="xs", fw=600, className="ia-mono"),
            inbound_status_badge("ACTIVE" if is_active else "INACTIVE"),
            inbound_status_badge(exec_mode),
        ],
        gap="xs",
        align="center",
        wrap="wrap",
    )


def _format_kv_lines(mapping: Mapping[str, Any] | None) -> str:
    if not isinstance(mapping, Mapping) or not mapping:
        return ""
    lines: list[str] = []
    for k, v in mapping.items():
        if isinstance(v, Mapping):
            src = str(v.get("source") or v.get("path") or "").strip()
            lines.append(f"{str(k).upper()}={src}")
        else:
            lines.append(f"{str(k).upper()}={str(v).strip()}")
    return "\n".join(lines)


def _parse_kv_lines(raw: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in str(raw or "").splitlines():
        cleaned = line.strip()
        if not cleaned or cleaned.startswith("#") or "=" not in cleaned:
            continue
        left, right = cleaned.split("=", 1)
        k = left.strip().upper()
        v = right.strip()
        if k and v:
            out[k] = v
    return out


def _parse_csv_cols(raw: str | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in str(raw or "").replace("\n", ",").split(","):
        col = part.strip().upper()
        if col and col not in seen:
            seen.add(col)
            out.append(col)
    return out


def _parse_csv_fields(raw: str | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for part in str(raw or "").replace("\n", ",").split(","):
        fld = part.strip()
        if fld and fld not in seen:
            seen.add(fld)
            out.append(fld)
    return out


def _parse_vn_date_bound(raw: str | None, *, end_of_day: bool = False) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if len(s) <= 10:
        if end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        else:
            dt = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_VN_TZ)
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def _auth_visibility_styles(auth_type: str | None) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    norm = str(auth_type or AuthType.HMAC_SHA256.value).strip().upper()
    show = {"display": "block"}
    hide = {"display": "none"}
    return (
        show if norm == AuthType.HMAC_SHA256.value else hide,
        show if norm == AuthType.API_KEY.value else hide,
        show if norm == AuthType.OAUTH2_CLIENT_CREDENTIALS.value else hide,
    )


def _rule_kind_styles(kind: str | None) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    norm = str(kind or "field").strip().lower()
    show = {"display": "block"}
    hide = {"display": "none"}
    return (
        show if norm == "field" else hide,
        show if norm == "conditional" else hide,
        show if norm == "cross_field" else hide,
        show if norm == "referential" else hide,
    )


def _build_curl_view_outputs(detail: Mapping[str, Any] | None) -> tuple[str, str, dict[str, str], dict[str, str], str, str]:
    """Trả về (endpoint_url, token_url, token_url_wrap_style, oauth_wrap_style, oauth_curl, ingest_curl)."""
    base_url = _resolve_ingest_base_url()
    code = str((detail or {}).get("code") or "").strip().upper()
    sample_payload: Any = None
    if code:
        presets = get_sample_payloads_for_api(code)
        if presets:
            sample_payload = presets[0].get("payload")
    snips = build_inbound_curl_snippets(detail, base_url=base_url, sample_payload=sample_payload)
    is_oauth = str((detail or {}).get("auth_type") or "").upper() == AuthType.OAUTH2_CLIENT_CREDENTIALS.value
    oauth_style = {"display": "block"} if is_oauth else {"display": "none"}
    return (
        snips["endpoint_url"],
        snips["token_url"],
        oauth_style,
        oauth_style,
        snips["oauth_token_curl"],
        snips["ingest_curl"],
    )


def _prepare_target_dto_list(targets: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, t in enumerate(targets or (), start=1):
        if not isinstance(t, Mapping):
            continue
        item: dict[str, Any] = {
            "step_order": _int_or_default(t.get("step_order"), idx),
            "target_name": str(t.get("target_name") or f"Bảng đích {idx}").strip(),
            "target_dataset_id": _int_or_default(t.get("target_dataset_id"), 0),
            "records_path": str(t.get("records_path") or "$").strip() or "$",
            "parent_key_inherit": dict(t.get("parent_key_inherit") or {}),
            "write_action_default": str(t.get("write_action_default") or WriteAction.UPSERT.value).upper(),
            "business_key_cols": list(t.get("business_key_cols") or []),
            "parent_key_cols": list(t.get("parent_key_cols") or []),
            "field_mapping": dict(t.get("field_mapping") or {}),
            "event_version_source": str(t.get("event_version_source") or "").strip() or None,
            "dedup_policy": str(t.get("dedup_policy") or "LAST_WINS").upper(),
            "is_enabled": bool(t.get("is_enabled", True)),
        }
        if t.get("delete_policy_override"):
            item["delete_policy_override"] = str(t["delete_policy_override"]).upper()
        out.append(item)
    return out


def _can_replay_log_detail(log_detail: Mapping[str, Any] | None, *, can_operate: bool) -> bool:
    if not can_operate or not isinstance(log_detail, Mapping) or log_detail.get("id") is None:
        return False
    return str(log_detail.get("status") or "").strip().upper() in _REPLAYABLE_LOG_STATUSES


def _preset_select_options(api_code: str | None) -> tuple[list[dict[str, str]], str | None, str, str]:
    presets = get_sample_payloads_for_api(str(api_code or ""))
    opts = [{"value": str(p["key"]), "label": str(p["label"])} for p in presets]
    if not presets:
        return opts, None, "POST", "{}"
    first = presets[0]
    payload_text = json.dumps(first.get("payload") or {}, ensure_ascii=False, indent=2)
    return opts, str(first["key"]), str(first.get("http_method") or "POST"), payload_text


# ---------------------------------------------------------------------------
# Page Layout
# ---------------------------------------------------------------------------


def layout(**_: Any) -> Any:
    """Layout chính trang API Dữ liệu vào (/inbound-apis)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ds-gate-wrap",
            children=[
                dcc.Location(id="ia-gate-redirect", href=gate),
                alert_box(message="Bạn không có quyền truy cập trang API Dữ liệu vào.", tone="crit"),
            ],
        )

    assert ctx is not None
    perms = _compute_permissions(ctx)
    can_edit = perms["can_edit"]
    can_operate = perms["can_operate"]
    is_admin_user = perms["is_admin"]

    # Tải dữ liệu khởi tạo an toàn
    meta_res = list_inbound_studio_metadata(ctx)
    meta_data: dict[str, Any] = (
        dict(meta_res.data)
        if meta_res.ok and isinstance(meta_res.data, Mapping)
        else {"datasets": [], "lookup_types": []}
    )
    dataset_map = _dataset_map_from_meta(meta_data)
    dataset_opts = _build_dataset_options(meta_data)
    dataset_code_opts = _build_dataset_code_options(meta_data)
    lookup_opts = _build_lookup_options(meta_data)

    apis_res = list_inbound_apis(ctx)
    apis_raw = list(apis_res.data or []) if apis_res.ok and isinstance(apis_res.data, list) else []
    api_rows = _normalize_api_grid_rows(apis_raw)
    api_select_opts = _build_api_select_options(apis_raw, include_all=False)
    api_filter_opts = _build_api_select_options(apis_raw, include_all=True)

    initial_api_id: int | None = int(apis_raw[0]["id"]) if apis_raw else None
    initial_api_detail: dict[str, Any] = _blank_api_detail()
    if initial_api_id is not None:
        det_res = get_inbound_api(ctx, initial_api_id)
        if det_res.ok and isinstance(det_res.data, Mapping):
            sanitized = _strip_api_secrets(det_res.data)
            if sanitized is not None:
                initial_api_detail = sanitized

    initial_rules = _normalize_rules_dict(initial_api_detail.get("validation_rules"))
    initial_targets = list(initial_api_detail.get("targets") or [])
    lock = compute_api_lock_flags(initial_api_detail, can_edit=can_edit)
    fvals = _extract_api_form_values(initial_api_detail)
    hmac_style, apikey_style, oauth_style = _auth_visibility_styles(fvals[6])
    rk_field_st, rk_cond_st, rk_cross_st, rk_ref_st = _rule_kind_styles("field")
    (
        curl_endpoint_url,
        curl_token_url,
        curl_token_wrap_style,
        curl_oauth_wrap_style,
        curl_oauth_code,
        curl_ingest_code,
    ) = _build_curl_view_outputs(initial_api_detail)

    # Tab 2 khởi tạo
    initial_dr_api_val = str(initial_api_id) if initial_api_id is not None else None
    initial_dr_api_code = str(initial_api_detail.get("code") or "")
    dr_preset_opts, dr_preset_val, dr_method_val, dr_payload_val = _preset_select_options(initial_dr_api_code)
    initial_dr_active = bool(initial_api_detail.get("is_active", False)) and initial_api_id is not None

    # Tab 3 khởi tạo
    logs_res = list_inbound_logs(ctx, limit=100)
    logs_raw = list(logs_res.data or []) if logs_res.ok and isinstance(logs_res.data, list) else []
    log_rows = _normalize_log_grid_rows(logs_raw)
    initial_log_id: int | None = int(logs_raw[0]["id"]) if logs_raw else None
    initial_log_detail: dict[str, Any] | None = None
    if initial_log_id is not None:
        ld_res = get_inbound_log_detail(ctx, initial_log_id)
        if ld_res.ok and isinstance(ld_res.data, Mapping):
            initial_log_detail = dict(ld_res.data)

    # Header 1 hàng gọn chuẩn Fluent Compact
    header_actions: list[Any] = [
        dmc.Button(
            "Làm mới",
            id="ia-btn-refresh",
            size="xs",
            variant="default",
            leftSection=DashIconify(icon="lucide:refresh-cw", width=14),
        ),
        dmc.Button(
            "Cài bộ mẫu",
            id="ia-btn-open-blueprint",
            size="xs",
            color="primary",
            variant="filled",
            leftSection=DashIconify(icon="lucide:package-plus", width=14),
            disabled=not can_edit,
        ),
    ]
    if is_admin_user:
        header_actions.append(
            dmc.Button(
                "Xóa log cũ",
                id="ia-btn-open-purge",
                size="xs",
                color="crit",
                variant="light",
                leftSection=DashIconify(icon="lucide:trash-2", width=14),
            )
        )

    header = page_header(
        title="API Dữ liệu vào",
        subtitle="Cấu hình endpoint nhận dữ liệu, luật kiểm tra động và ánh xạ đa bảng Cha–Con",
        actions=header_actions,
        mb=0,
    )

    # -----------------------------------------------------------------------
    # Tab 1: Cấu hình API & Mapping
    # -----------------------------------------------------------------------
    subtab_general = dmc.TabsPanel(
        value="general",
        className="ia-subtab-panel",
        children=dmc.Stack(
            [
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="ia-f-code",
                            label="Mã API",
                            placeholder="O2C_ORDER_API",
                            value=fvals[0],
                            withAsterisk=True,
                            size="xs",
                            className="ia-mono",
                            disabled=lock["code_disabled"],
                        ),
                        dmc.TextInput(
                            id="ia-f-name",
                            label="Tên API",
                            placeholder="Nhập tên nghiệp vụ của API",
                            value=fvals[1],
                            withAsterisk=True,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                    ],
                ),
                dmc.TextInput(
                    id="ia-f-description",
                    label="Mô tả",
                    placeholder="Mô tả nguồn gửi và mục đích tiếp nhận dữ liệu",
                    value=fvals[2],
                    size="xs",
                    disabled=lock["form_locked"],
                ),
                dmc.SimpleGrid(
                    cols=3,
                    spacing="xs",
                    children=[
                        dmc.Select(
                            id="ia-f-execution-mode",
                            label="Chế độ thực thi",
                            data=EXEC_MODE_OPTIONS,
                            value=fvals[3],
                            allowDeselect=False,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                        dmc.MultiSelect(
                            id="ia-f-allowed-methods",
                            label="Phương thức cho phép",
                            data=HTTP_METHOD_OPTIONS,
                            value=fvals[4],
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                        dmc.Select(
                            id="ia-f-delete-policy",
                            label="Chính sách xóa",
                            data=DELETE_POLICY_OPTIONS,
                            value=fvals[5],
                            allowDeselect=False,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                    ],
                ),
                dmc.Select(
                    id="ia-f-auth-type",
                    label="Cơ chế xác thực",
                    data=AUTH_TYPE_OPTIONS,
                    value=fvals[6],
                    allowDeselect=False,
                    size="xs",
                    disabled=lock["form_locked"],
                ),
                html.Div(
                    id="ia-hmac-fields-wrap",
                    style=hmac_style,
                    children=dmc.SimpleGrid(
                        cols=2,
                        spacing="xs",
                        children=[
                            dmc.TextInput(
                                id="ia-f-sig-header",
                                label="Header chữ ký",
                                placeholder="X-ReconHub-Signature",
                                value=fvals[7],
                                size="xs",
                                className="ia-mono",
                                disabled=lock["form_locked"],
                            ),
                            dmc.TextInput(
                                id="ia-f-ts-header",
                                label="Header dấu thời gian",
                                placeholder="X-ReconHub-Timestamp",
                                value=fvals[8],
                                size="xs",
                                className="ia-mono",
                                disabled=lock["form_locked"],
                            ),
                        ],
                    ),
                ),
                html.Div(
                    id="ia-apikey-fields-wrap",
                    style=apikey_style,
                    children=dmc.TextInput(
                        id="ia-f-apikey-header",
                        label="Header khóa API",
                        placeholder="X-API-Key",
                        value=fvals[9],
                        size="xs",
                        className="ia-mono",
                        disabled=lock["form_locked"],
                    ),
                ),
                html.Div(
                    id="ia-oauth2-fields-wrap",
                    style=oauth_style,
                    children=dmc.SimpleGrid(
                        cols=3,
                        spacing="xs",
                        children=[
                            dmc.TextInput(
                                id="ia-f-oauth-client-id",
                                label="Mã ứng dụng khách OAuth2",
                                placeholder="o2c-erp-payment",
                                value=fvals[10],
                                size="xs",
                                className="ia-mono",
                                disabled=lock["form_locked"],
                            ),
                            dmc.NumberInput(
                                id="ia-f-oauth-ttl",
                                label="Thời hạn Token (giây)",
                                value=fvals[11],
                                min=60,
                                max=86400,
                                size="xs",
                                disabled=lock["form_locked"],
                            ),
                            dmc.TextInput(
                                id="ia-f-oauth-scope",
                                label="Phạm vi quyền OAuth2",
                                placeholder="o2c:payment:write",
                                value=fvals[12],
                                size="xs",
                                className="ia-mono",
                                disabled=lock["form_locked"],
                            ),
                        ],
                    ),
                ),
                dmc.Divider(),
                dmc.SimpleGrid(
                    cols=3,
                    spacing="xs",
                    children=[
                        dmc.Select(
                            id="ia-f-action-mode",
                            label="Chế độ xác định hành động",
                            data=ACTION_MODE_OPTIONS,
                            value=fvals[13],
                            allowDeselect=False,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                        dmc.TextInput(
                            id="ia-f-action-field",
                            label="Trường chứa hành động",
                            placeholder="action",
                            value=fvals[14],
                            size="xs",
                            className="ia-mono",
                            disabled=lock["form_locked"],
                        ),
                        dmc.Select(
                            id="ia-f-default-action",
                            label="Hành động mặc định",
                            data=DEFAULT_ACTION_OPTIONS,
                            value=fvals[15],
                            allowDeselect=False,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=4,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="ia-f-event-version-col",
                            label="Cột phiên bản sự kiện",
                            placeholder="event_version",
                            value=fvals[16],
                            size="xs",
                            className="ia-mono",
                            disabled=lock["form_locked"],
                        ),
                        dmc.NumberInput(
                            id="ia-f-max-payload-mb",
                            label="Giới hạn dung lượng (MB)",
                            value=fvals[17],
                            min=1,
                            max=50,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                        dmc.NumberInput(
                            id="ia-f-max-retries",
                            label="Số lần thử lại tối đa",
                            value=fvals[18],
                            min=0,
                            max=20,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                        dmc.NumberInput(
                            id="ia-f-retention-days",
                            label="Cảnh báo lưu giữ (ngày)",
                            value=fvals[19],
                            min=1,
                            max=3650,
                            size="xs",
                            disabled=lock["form_locked"],
                        ),
                    ],
                ),
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        html.Div(
                            className="rh-inline-switch-cell",
                            children=[
                                dmc.Switch(
                                    id="ia-f-async-validate",
                                    label="Kiểm tra ngay khi tiếp nhận",
                                    checked=fvals[20],
                                    size="xs",
                                    disabled=lock["form_locked"],
                                )
                            ],
                        ),
                        html.Div(
                            className="rh-inline-switch-cell",
                            children=[
                                dmc.Switch(
                                    id="ia-f-emit-event",
                                    label="Phát sự kiện Outbound",
                                    checked=fvals[21],
                                    size="xs",
                                    disabled=lock["form_locked"],
                                )
                            ],
                        ),
                    ],
                ),
            ],
            gap="xs",
        ),
    )

    subtab_rules = dmc.TabsPanel(
        value="rules",
        className="ia-subtab-panel",
        children=dmc.Stack(
            [
                dmc.SimpleGrid(
                    cols=2,
                    spacing="xs",
                    children=[
                        dmc.TextInput(
                            id="ia-rule-records-path",
                            label="Đường dẫn bản ghi gốc",
                            placeholder="$",
                            value=initial_rules["records_path"],
                            size="xs",
                            className="ia-mono",
                            disabled=lock["form_locked"],
                        ),
                        dmc.Select(
                            id="ia-rule-kind",
                            label="Loại luật kiểm tra",
                            data=RULE_KIND_OPTIONS,
                            value="field",
                            allowDeselect=False,
                            size="xs",
                        ),
                    ],
                ),
                dmc.Paper(
                    withBorder=True,
                    radius="sm",
                    p="xs",
                    children=dmc.Stack(
                        [
                            html.Div(
                                id="ia-rule-wrap-field",
                                style=rk_field_st,
                                children=dmc.Stack(
                                    [
                                        dmc.SimpleGrid(
                                            cols=4,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-field",
                                                    label="Tên trường",
                                                    placeholder="order_no",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-path",
                                                    label="Đường dẫn mảng con",
                                                    placeholder="Để trống nếu ở gốc hoặc $.lines[*]",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.Select(
                                                    id="ia-r-dtype",
                                                    label="Kiểu dữ liệu",
                                                    data=FIELD_DTYPE_OPTIONS,
                                                    value="",
                                                    clearable=True,
                                                    size="xs",
                                                ),
                                                html.Div(
                                                    className="rh-inline-switch-cell",
                                                    children=[
                                                        dmc.Switch(
                                                            id="ia-r-required",
                                                            label="Bắt buộc nhập",
                                                            checked=True,
                                                            size="xs",
                                                        )
                                                    ],
                                                ),
                                            ],
                                        ),
                                        dmc.SimpleGrid(
                                            cols=4,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-min",
                                                    label="Giá trị nhỏ nhất",
                                                    placeholder="0",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-max",
                                                    label="Giá trị lớn nhất",
                                                    placeholder="999999999",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-regex",
                                                    label="Biểu thức chính quy",
                                                    placeholder="^[A-Z0-9-]+$",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-enum",
                                                    label="Danh sách giá trị hợp lệ",
                                                    placeholder="NEW, CONFIRMED, CANCELLED",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                            ],
                                        ),
                                        dmc.Select(
                                            id="ia-r-lookup-type",
                                            label="Danh mục đối chiếu",
                                            data=lookup_opts,
                                            value="",
                                            searchable=True,
                                            clearable=True,
                                            size="xs",
                                        ),
                                    ],
                                    gap="xs",
                                ),
                            ),
                            html.Div(
                                id="ia-rule-wrap-conditional",
                                style=rk_cond_st,
                                children=dmc.Stack(
                                    [
                                        dmc.SimpleGrid(
                                            cols=2,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-cond-name",
                                                    label="Tên luật điều kiện",
                                                    placeholder="cancel_reason_required",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-cond-then-req",
                                                    label="Trường bắt buộc khi đúng",
                                                    placeholder="cancel_reason, cancelled_by",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                            ],
                                        ),
                                        dmc.SimpleGrid(
                                            cols=3,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-cond-field",
                                                    label="Trường điều kiện",
                                                    placeholder="status",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.Select(
                                                    id="ia-r-cond-op",
                                                    label="Toán tử so sánh",
                                                    data=COND_OP_OPTIONS,
                                                    value="eq",
                                                    allowDeselect=False,
                                                    size="xs",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-cond-val",
                                                    label="Giá trị điều kiện",
                                                    placeholder="CANCELLED",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                            ],
                                        ),
                                    ],
                                    gap="xs",
                                ),
                            ),
                            html.Div(
                                id="ia-rule-wrap-cross",
                                style=rk_cross_st,
                                children=dmc.Stack(
                                    [
                                        dmc.SimpleGrid(
                                            cols=2,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-cross-name",
                                                    label="Tên luật đối chiếu",
                                                    placeholder="order_total_matches_lines",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-cross-tol",
                                                    label="Sai số cho phép",
                                                    placeholder="0",
                                                    value="0",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                            ],
                                        ),
                                        dmc.SimpleGrid(
                                            cols=3,
                                            spacing="xs",
                                            children=[
                                                dmc.TextInput(
                                                    id="ia-r-cross-left",
                                                    label="Vế trái",
                                                    placeholder="total_amount",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                                dmc.Select(
                                                    id="ia-r-cross-op",
                                                    label="Toán tử",
                                                    data=CROSS_OP_OPTIONS,
                                                    value="eq",
                                                    allowDeselect=False,
                                                    size="xs",
                                                ),
                                                dmc.TextInput(
                                                    id="ia-r-cross-right",
                                                    label="Vế phải",
                                                    placeholder="sum(lines.qty * lines.unit_price)",
                                                    value="",
                                                    size="xs",
                                                    className="ia-mono",
                                                ),
                                            ],
                                        ),
                                    ],
                                    gap="xs",
                                ),
                            ),
                            html.Div(
                                id="ia-rule-wrap-ref",
                                style=rk_ref_st,
                                children=dmc.SimpleGrid(
                                    cols=3,
                                    spacing="xs",
                                    children=[
                                        dmc.TextInput(
                                            id="ia-r-ref-field",
                                            label="Trường khóa ngoại",
                                            placeholder="order_no",
                                            value="",
                                            size="xs",
                                            className="ia-mono",
                                        ),
                                        dmc.Select(
                                            id="ia-r-ref-dataset",
                                            label="Dataset cha",
                                            data=dataset_code_opts,
                                            value=None,
                                            searchable=True,
                                            clearable=True,
                                            size="xs",
                                        ),
                                        dmc.TextInput(
                                            id="ia-r-ref-keycol",
                                            label="Cột khóa cha",
                                            placeholder="ORDER_NO",
                                            value="",
                                            size="xs",
                                            className="ia-mono",
                                        ),
                                    ],
                                ),
                            ),
                            dmc.Grid(
                                gutter="xs",
                                align="flex-end",
                                children=[
                                    dmc.GridCol(
                                        span=9,
                                        children=dmc.TextInput(
                                            id="ia-r-message",
                                            label="Thông báo lỗi tùy chỉnh",
                                            placeholder="Thông báo trả về khi dữ liệu không đạt luật",
                                            value="",
                                            size="xs",
                                        ),
                                    ),
                                    dmc.GridCol(
                                        span=3,
                                        children=dmc.Button(
                                            "Thêm luật",
                                            id="ia-btn-add-rule",
                                            size="xs",
                                            color="primary",
                                            variant="light",
                                            fullWidth=True,
                                            leftSection=DashIconify(icon="lucide:plus", width=13),
                                            disabled=lock["form_locked"],
                                        ),
                                    ),
                                ],
                            ),
                        ],
                        gap="xs",
                    ),
                ),
                html.Div(
                    id="ia-rules-list-slot",
                    children=render_validation_rules_list(initial_rules, disabled=lock["form_locked"]),
                ),
            ],
            gap="xs",
        ),
    )

    subtab_mapping = dmc.TabsPanel(
        value="mapping",
        className="ia-subtab-panel",
        children=dmc.Stack(
            [
                dmc.Paper(
                    withBorder=True,
                    radius="sm",
                    p="xs",
                    children=dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Phân tích cây trường từ JSON mẫu", size="xs", fw=600),
                                    dmc.Button(
                                        "Phân tích JSON mẫu",
                                        id="ia-btn-parse-sample",
                                        size="xs",
                                        variant="default",
                                        leftSection=DashIconify(icon="lucide:braces", width=13),
                                    ),
                                ],
                                justify="space-between",
                                align="center",
                            ),
                            dmc.Textarea(
                                id="ia-sample-json-input",
                                label="JSON mẫu đầu vào",
                                placeholder='{"order_no": "SO-001", "lines": [{"line_no": 1, "sku": "ITEM-1"}]}',
                                value="",
                                minRows=3,
                                maxRows=6,
                                size="xs",
                                className="ia-mono",
                            ),
                            html.Div(
                                id="ia-sample-tree-slot",
                                children=render_sample_field_tree(None),
                            ),
                        ],
                        gap="xs",
                    ),
                ),
                dmc.Paper(
                    withBorder=True,
                    radius="sm",
                    p="xs",
                    children=dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Biểu mẫu bảng đích Dataset", size="xs", fw=600),
                                    dmc.Button(
                                        "Gợi ý ánh xạ từ Dataset",
                                        id="ia-btn-autofill-mapping",
                                        size="xs",
                                        variant="default",
                                        leftSection=DashIconify(icon="lucide:sparkles", width=13),
                                        disabled=lock["form_locked"],
                                    ),
                                ],
                                justify="space-between",
                                align="center",
                            ),
                            dmc.SimpleGrid(
                                cols=3,
                                spacing="xs",
                                children=[
                                    dmc.NumberInput(
                                        id="ia-t-step-order",
                                        label="Thứ tự bước",
                                        value=len(initial_targets) + 1,
                                        min=1,
                                        max=100,
                                        size="xs",
                                    ),
                                    dmc.TextInput(
                                        id="ia-t-name",
                                        label="Tên bảng đích",
                                        placeholder="Order Header hoặc Order Lines",
                                        value="",
                                        size="xs",
                                    ),
                                    dmc.Select(
                                        id="ia-t-dataset-id",
                                        label="Dataset đích",
                                        data=dataset_opts,
                                        value=None,
                                        searchable=True,
                                        clearable=True,
                                        size="xs",
                                    ),
                                ],
                            ),
                            dmc.SimpleGrid(
                                cols=3,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ia-t-records-path",
                                        label="Đường dẫn mảng bản ghi",
                                        placeholder="$ hoặc $.lines[*]",
                                        value="$",
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                    dmc.Select(
                                        id="ia-t-write-action",
                                        label="Chế độ ghi",
                                        data=WRITE_ACTION_OPTIONS,
                                        value=WriteAction.UPSERT.value,
                                        allowDeselect=False,
                                        size="xs",
                                    ),
                                    dmc.TextInput(
                                        id="ia-t-event-ver",
                                        label="Nguồn phiên bản sự kiện",
                                        placeholder="event_version",
                                        value="",
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                ],
                            ),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ia-t-biz-keys",
                                        label="Khóa nghiệp vụ",
                                        placeholder="ORDER_NO, LINE_NO",
                                        value="",
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                    dmc.TextInput(
                                        id="ia-t-parent-keys",
                                        label="Khóa cha",
                                        placeholder="ORDER_NO",
                                        value="",
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                ],
                            ),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.Textarea(
                                        id="ia-t-mapping-text",
                                        label="Ánh xạ cột đích và nguồn",
                                        placeholder="ORDER_NO=order_no\nCUSTOMER_CODE=customer_code",
                                        value="",
                                        minRows=4,
                                        maxRows=8,
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                    dmc.Textarea(
                                        id="ia-t-parent-inherit",
                                        label="Kế thừa khóa cha",
                                        placeholder="ORDER_NO=order_no",
                                        value="",
                                        minRows=4,
                                        maxRows=8,
                                        size="xs",
                                        className="ia-mono",
                                    ),
                                ],
                            ),
                            dmc.Group(
                                [
                                    dmc.Button(
                                        "Thêm bảng đích",
                                        id="ia-btn-save-target",
                                        size="xs",
                                        color="primary",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                        disabled=lock["form_locked"],
                                    ),
                                    dmc.Button(
                                        "Hủy sửa đích",
                                        id="ia-btn-cancel-target",
                                        size="xs",
                                        variant="subtle",
                                        color="gray",
                                    ),
                                ],
                                gap="xs",
                            ),
                        ],
                        gap="xs",
                    ),
                ),
                html.Div(
                    id="ia-targets-list-slot",
                    children=render_targets_list(
                        initial_targets,
                        dataset_map=dataset_map,
                        disabled=lock["form_locked"],
                    ),
                ),
            ],
            gap="xs",
        ),
    )

    subtab_curl = dmc.TabsPanel(
        value="curl",
        className="ia-subtab-panel",
        children=dmc.Stack(
            [
                dmc.Paper(
                    withBorder=True,
                    radius="sm",
                    p="xs",
                    children=dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Endpoint tiếp nhận:", size="xs", fw=600),
                                    html.Span(id="ia-curl-endpoint-url", className="ia-chip-mono", children=curl_endpoint_url),
                                ],
                                gap="xs",
                                wrap="wrap",
                            ),
                            html.Div(
                                id="ia-curl-token-url-wrap",
                                style=curl_token_wrap_style,
                                children=dmc.Group(
                                    [
                                        dmc.Text("Endpoint cấp Token OAuth2:", size="xs", fw=600),
                                        html.Span(id="ia-curl-token-url", className="ia-chip-mono", children=curl_token_url),
                                    ],
                                    gap="xs",
                                    wrap="wrap",
                                ),
                            ),
                        ],
                        gap="xs",
                    ),
                ),
                html.Div(
                    id="ia-curl-oauth-wrap",
                    style=curl_oauth_wrap_style,
                    children=dmc.Stack(
                        [
                            dmc.Group(
                                [
                                    dmc.Text("Bước 1 — Lấy Access Token OAuth2", size="xs", fw=600),
                                    dmc.Button(
                                        "Copy cURL lấy Token",
                                        id="ia-btn-copy-oauth-curl",
                                        size="xs",
                                        variant="default",
                                        leftSection=DashIconify(icon="lucide:copy", width=13),
                                    ),
                                ],
                                justify="space-between",
                                align="center",
                            ),
                            html.Pre(
                                id="ia-curl-oauth-code",
                                className="ia-code-box",
                                children=curl_oauth_code,
                            ),
                        ],
                        gap="xs",
                    ),
                ),
                dmc.Group(
                    [
                        dmc.Text("Lệnh cURL gửi dữ liệu mẫu (không chứa bí mật thật)", size="xs", fw=600),
                        dmc.Button(
                            "Copy cURL mẫu",
                            id="ia-btn-copy-curl",
                            size="xs",
                            variant="default",
                            leftSection=DashIconify(icon="lucide:copy", width=13),
                        ),
                    ],
                    justify="space-between",
                    align="center",
                ),
                html.Pre(
                    id="ia-curl-ingest-code",
                    className="ia-code-box",
                    children=curl_ingest_code,
                ),
            ],
            gap="xs",
        ),
    )

    tab1_panel = dmc.TabsPanel(
        value="config",
        className="ia-tab-panel",
        children=[
            html.Div(
                className="ia-split",
                children=[
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-pane-header",
                                children=[
                                    dmc.Text("Danh sách Inbound API", size="xs", fw=600),
                                    dmc.Button(
                                        "Thêm API",
                                        id="ia-btn-new-api",
                                        size="xs",
                                        color="primary",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                        disabled=not can_edit,
                                    ),
                                ],
                            ),
                            saved_view_toolbar("ia-api", mb="xs", variant="inline"),
                            html.Div(
                                className="ia-grid-wrap",
                                children=[html.Div(id="ia-api-grid-host", className="ia-grid-host")],
                            ),
                        ],
                    ),
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-pane-header",
                                children=[
                                    html.Div(
                                        id="ia-detail-status-slot",
                                        children=_render_detail_status_header(initial_api_detail),
                                    ),
                                    dmc.Group(
                                        [
                                            dmc.Button(
                                                "Lưu cấu hình",
                                                id="ia-btn-save-api",
                                                size="xs",
                                                color="primary",
                                                variant="filled",
                                                leftSection=DashIconify(icon="lucide:save", width=13),
                                                disabled=lock["save_disabled"],
                                            ),
                                            dmc.Button(
                                                lock["toggle_label"],
                                                id="ia-btn-toggle-active",
                                                size="xs",
                                                color=lock["toggle_color"],
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:power", width=13),
                                                disabled=lock["toggle_disabled"],
                                            ),
                                            dmc.Button(
                                                "Xoay khóa bí mật",
                                                id="ia-btn-rotate-secret",
                                                size="xs",
                                                variant="default",
                                                leftSection=DashIconify(icon="lucide:key-round", width=13),
                                                disabled=lock["rotate_disabled"],
                                            ),
                                            dmc.Button(
                                                "Xóa API",
                                                id="ia-btn-delete-api",
                                                size="xs",
                                                color="crit",
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:trash-2", width=13),
                                                disabled=lock["delete_disabled"],
                                            ),
                                        ],
                                        gap="xs",
                                        wrap="wrap",
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ia-pane-scroll",
                                children=[
                                    html.Div(
                                        id="ia-pipeline-card-slot",
                                        children=render_inbound_pipeline_card(
                                            initial_api_detail if initial_api_detail.get("id") else None
                                        ),
                                    ),
                                    dmc.Tabs(
                                        id="ia-detail-subtabs",
                                        value="general",
                                        className="ia-subtabs-root",
                                        mt="xs",
                                        children=[
                                            dmc.TabsList(
                                                className="ia-subtabs-list",
                                                children=[
                                                    dmc.TabsTab(
                                                        "Tổng quan & Auth",
                                                        value="general",
                                                        leftSection=DashIconify(icon="lucide:sliders-horizontal", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Luật Validate",
                                                        value="rules",
                                                        leftSection=DashIconify(icon="lucide:shield-check", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Mapping Cha–Con",
                                                        value="mapping",
                                                        leftSection=DashIconify(icon="lucide:table-properties", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "cURL & Tích hợp",
                                                        value="curl",
                                                        leftSection=DashIconify(icon="lucide:terminal", width=13),
                                                    ),
                                                ],
                                            ),
                                            subtab_general,
                                            subtab_rules,
                                            subtab_mapping,
                                            subtab_curl,
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            )
        ],
    )

    # -----------------------------------------------------------------------
    # Tab 2: Chạy thử Dry-Run & Mô phỏng
    # -----------------------------------------------------------------------
    dr_actions: list[Any] = [
        dmc.Button(
            "Chạy thử Dry-Run",
            id="ia-btn-run-dryrun",
            size="xs",
            color="primary",
            variant="filled",
            leftSection=DashIconify(icon="lucide:flask-conical", width=13),
            disabled=not can_operate,
        ),
    ]
    if is_admin_user:
        dr_actions.append(
            dmc.Button(
                "Gửi thật qua FastAPI",
                id="ia-btn-send-live",
                size="xs",
                color="warn",
                variant="light",
                leftSection=DashIconify(icon="lucide:send", width=13),
                disabled=not initial_dr_active,
            )
        )

    tab2_panel = dmc.TabsPanel(
        value="dryrun",
        className="ia-tab-panel",
        children=[
            html.Div(
                className="ia-command-bar",
                children=dmc.Group(
                    [
                        dmc.Select(
                            id="ia-dr-api-select",
                            label="Chọn API",
                            placeholder="Chọn Inbound API",
                            data=api_select_opts,
                            value=initial_dr_api_val,
                            searchable=True,
                            size="xs",
                            w=240,
                        ),
                        dmc.Select(
                            id="ia-dr-preset-select",
                            label="Bộ dữ liệu mẫu",
                            placeholder="Chọn kịch bản payload mẫu",
                            data=dr_preset_opts,
                            value=dr_preset_val,
                            size="xs",
                            w=240,
                        ),
                        dmc.Select(
                            id="ia-dr-method-select",
                            label="Phương thức",
                            data=HTTP_METHOD_OPTIONS,
                            value=dr_method_val,
                            allowDeselect=False,
                            size="xs",
                            w=110,
                        ),
                        dmc.Group(dr_actions, gap="xs", align="end"),
                    ],
                    gap="xs",
                    align="end",
                    wrap="wrap",
                ),
            ),
            html.Div(
                className="ia-split",
                children=[
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-pane-header",
                                children=[
                                    dmc.Text("Payload JSON kiểm thử", size="xs", fw=600),
                                    dmc.TextInput(
                                        id="ia-dr-idem-key",
                                        placeholder="Khóa chống trùng tùy chọn",
                                        value="",
                                        size="xs",
                                        w=220,
                                        className="ia-mono",
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ia-pane-scroll",
                                children=[
                                    dmc.Textarea(
                                        id="ia-dr-payload-input",
                                        label="Nội dung JSON",
                                        value=dr_payload_val,
                                        minRows=18,
                                        autosize=True,
                                        size="xs",
                                        className="ia-mono",
                                    )
                                ],
                            ),
                        ],
                    ),
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-pane-header",
                                children=[
                                    dmc.Text("Kết quả Dry-Run và Phản hồi FastAPI", size="xs", fw=600),
                                ],
                            ),
                            html.Div(
                                className="ia-pane-scroll",
                                children=[
                                    dcc.Loading(
                                        type="dot",
                                        delay_show=250,
                                        children=html.Div(
                                            id="ia-dr-result-slot",
                                            children=render_dry_run_result_panel(None),
                                        ),
                                    )
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    # -----------------------------------------------------------------------
    # Tab 3: Nhật ký & Hàng đợi
    # -----------------------------------------------------------------------
    tab3_panel = dmc.TabsPanel(
        value="logs",
        className="ia-tab-panel",
        children=[
            html.Div(
                className="ia-command-bar",
                children=dmc.Group(
                    [
                        dmc.Select(
                            id="ia-log-filter-api",
                            label="API",
                            data=api_filter_opts,
                            value="",
                            searchable=True,
                            clearable=True,
                            size="xs",
                            w=220,
                        ),
                        dmc.Select(
                            id="ia-log-filter-status",
                            label="Trạng thái",
                            data=LOG_STATUS_FILTER_OPTIONS,
                            value="",
                            clearable=True,
                            size="xs",
                            w=185,
                        ),
                        dmc.TextInput(
                            id="ia-log-filter-from",
                            label="Từ ngày",
                            placeholder="YYYY-MM-DD",
                            value="",
                            size="xs",
                            w=125,
                        ),
                        dmc.TextInput(
                            id="ia-log-filter-to",
                            label="Đến ngày",
                            placeholder="YYYY-MM-DD",
                            value="",
                            size="xs",
                            w=125,
                        ),
                        dmc.Button(
                            "Lọc",
                            id="ia-btn-log-apply",
                            size="xs",
                            color="primary",
                            variant="light",
                            leftSection=DashIconify(icon="lucide:filter", width=13),
                        ),
                        dmc.Button(
                            "Xóa lọc",
                            id="ia-btn-log-clear",
                            size="xs",
                            variant="subtle",
                            color="gray",
                            leftSection=DashIconify(icon="lucide:filter-x", width=13),
                        ),
                    ],
                    gap="xs",
                    align="end",
                    wrap="wrap",
                ),
            ),
            html.Div(
                className="ia-split ia-split-logs",
                children=[
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-grid-wrap",
                                children=[html.Div(id="ia-logs-grid-host", className="ia-grid-host")],
                            )
                        ],
                    ),
                    html.Div(
                        className="ia-pane",
                        children=[
                            html.Div(
                                className="ia-pane-header",
                                children=[
                                    dmc.Text("Chi tiết tiếp nhận", size="xs", fw=600),
                                    dmc.Button(
                                        "Phát lại (Replay)",
                                        id="ia-btn-replay-log",
                                        size="xs",
                                        color="primary",
                                        variant="light",
                                        leftSection=DashIconify(icon="lucide:rotate-cw", width=13),
                                        disabled=not _can_replay_log_detail(initial_log_detail, can_operate=can_operate),
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ia-pane-scroll",
                                children=[
                                    html.Div(
                                        id="ia-log-detail-slot",
                                        children=render_log_detail_panel(initial_log_detail),
                                    )
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    # -----------------------------------------------------------------------
    # Modals (CAND-UI-004: tuyệt đối không có ID kết thúc bằng -body)
    # -----------------------------------------------------------------------
    bp_cards: list[Any] = []
    for bp in list_inbound_blueprints():
        bp_cards.append(
            dmc.Paper(
                withBorder=True,
                radius="sm",
                p="xs",
                children=dmc.Stack(
                    [
                        dmc.Checkbox(
                            value=str(bp["code"]),
                            label=f"{bp['name']} — {bp['datasets_count']} bảng Dataset, {bp['apis_count']} Inbound API",
                            size="xs",
                        ),
                        dmc.Text(str(bp["description"]), size="xs", c="dimmed"),
                    ],
                    gap=4,
                ),
            )
        )

    blueprint_modal = dmc.Modal(
        id="ia-blueprint-modal",
        title="Cài đặt bộ mẫu Inbound Data API (O2C / P2P)",
        opened=False,
        centered=True,
        size="lg",
        children=dmc.Stack(
            [
                dmc.Text(
                    "Cài đặt an toàn theo chế độ idempotent: chỉ tạo mới Danh mục, Dataset và Inbound API chưa tồn tại, "
                    "không ghi đè cấu hình hiện hữu.",
                    size="xs",
                    c="dimmed",
                ),
                dmc.CheckboxGroup(
                    id="ia-bp-select-group",
                    value=["O2C", "P2P"],
                    children=dmc.Stack(bp_cards, gap="xs"),
                ),
                html.Div(
                    className="rh-inline-switch-cell",
                    children=[
                        dmc.Switch(
                            id="ia-bp-activate-switch",
                            label="Kích hoạt ngay các Inbound API sau khi cài",
                            checked=True,
                            size="xs",
                        )
                    ],
                ),
                dcc.Loading(
                    type="dot",
                    delay_show=200,
                    children=html.Div(id="ia-bp-feedback"),
                ),
                dmc.Group(
                    [
                        dmc.Button("Đóng", id="ia-btn-close-blueprint", size="xs", variant="subtle", color="gray"),
                        dmc.Button(
                            "Cài đặt ngay",
                            id="ia-btn-confirm-blueprint",
                            size="xs",
                            color="primary",
                            leftSection=DashIconify(icon="lucide:package-check", width=13),
                            disabled=not can_edit,
                        ),
                    ],
                    justify="flex-end",
                    gap="xs",
                ),
            ],
            gap="sm",
        ),
    )

    secret_modal = dmc.Modal(
        id="ia-secret-modal",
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
                    id="ia-secret-desc",
                    size="xs",
                    c="dimmed",
                    children="Hãy sao chép và lưu khóa bí mật này ngay. Hệ thống chỉ hiển thị duy nhất một lần.",
                ),
                html.Pre(id="ia-secret-display", className="ia-code-box", children=""),
                dmc.Group(
                    [
                        dmc.Button(
                            "Sao chép khóa",
                            id="ia-secret-btn-copy",
                            size="xs",
                            variant="default",
                            leftSection=DashIconify(icon="lucide:copy", width=13),
                        ),
                        dmc.Button(
                            "Đã lưu và đóng",
                            id="ia-secret-btn-close",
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

    delete_api_modal = dmc.Modal(
        id="ia-delete-api-modal",
        title="Xác nhận xóa Inbound Data API",
        opened=False,
        centered=True,
        size="sm",
        children=dmc.Stack(
            [
                dmc.Text(id="ia-delete-api-summary", size="sm"),
                dmc.Group(
                    [
                        dmc.Button("Hủy", id="ia-btn-cancel-delete-api", size="xs", variant="subtle", color="gray"),
                        dmc.Button("Xóa API", id="ia-btn-confirm-delete-api", size="xs", color="crit"),
                    ],
                    justify="flex-end",
                    gap="xs",
                ),
            ],
            gap="md",
        ),
    )

    modals_list: list[Any] = [
        blueprint_modal,
        secret_modal,
        delete_api_modal,
        *saved_view_modals("ia-api", noun="View"),
    ]
    if is_admin_user:
        modals_list.append(
            dmc.Modal(
                id="ia-purge-logs-modal",
                title="Xóa chủ động nhật ký Inbound API cũ",
                opened=False,
                centered=True,
                size="sm",
                children=dmc.Stack(
                    [
                        dmc.Text(
                            "Nhật ký tiếp nhận và tệp payload tràn ổ đĩa cũ hơn số ngày chỉ định sẽ bị xóa chủ động. "
                            "Dữ liệu đã ghi vào bảng Dataset vẫn được giữ nguyên và thao tác được ghi Audit Log.",
                            size="xs",
                            c="dimmed",
                        ),
                        dmc.Select(
                            id="ia-purge-api-select",
                            label="Lọc theo API",
                            data=api_filter_opts,
                            value="",
                            searchable=True,
                            clearable=True,
                            size="xs",
                        ),
                        dmc.NumberInput(
                            id="ia-purge-days",
                            label="Xóa nhật ký cũ hơn (ngày)",
                            value=30,
                            min=0,
                            max=3650,
                            size="xs",
                        ),
                        html.Div(id="ia-purge-feedback"),
                        dmc.Group(
                            [
                                dmc.Button("Hủy", id="ia-btn-cancel-purge", size="xs", variant="subtle", color="gray"),
                                dmc.Button("Xóa log cũ", id="ia-btn-confirm-purge", size="xs", color="crit"),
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
        className="ia-page-root",
        children=[
            dmc.NotificationContainer(id="ia-toast-slot", position="top-right", zIndex=9999),
            dcc.Store(id="ia-perms-store", data=perms),
            dcc.Store(id="ia-meta-store", data=meta_data),
            dcc.Store(
                id="ia-apis-grid-store",
                data={"rows": api_rows, "can_edit": can_edit, "selected_id": initial_api_id},
            ),
            dcc.Store(
                id="ia-logs-grid-store",
                data={"rows": log_rows, "selected_id": initial_log_id},
            ),
            dcc.Store(id="ia-api-row-action-trigger", data=None),
            dcc.Store(id="ia-log-row-action-trigger", data=None),
            dcc.Store(id="ia-selected-api-store", data=initial_api_detail),
            dcc.Store(id="ia-rules-store", data=initial_rules),
            dcc.Store(id="ia-targets-store", data=initial_targets),
            dcc.Store(id="ia-target-edit-idx-store", data=None),
            dcc.Store(id="ia-sample-tree-store", data=None),
            dcc.Store(
                id="ia-lock-state-store",
                data={
                    "is_persisted": lock["is_persisted"],
                    "is_active": lock["is_active"],
                    "can_edit": can_edit,
                },
            ),
            dcc.Store(id="ia-selected-log-id-store", data=initial_log_id),
            dcc.Store(id="ia-refresh-nonce", data=0),
            dcc.Store(id="ia-delete-target-store", data=None),
            dcc.Store(id="ia-copy-payload-store", data=None),
            html.Div(id="ia-clientside-sink", style={"display": "none"}),
            html.Div(id="ia-copy-sink", style={"display": "none"}),
            header,
            dmc.Tabs(
                id="ia-main-tabs",
                value="config",
                className="ia-tabs-root",
                children=[
                    dmc.TabsList(
                        className="ia-tabs-list",
                        children=[
                            dmc.TabsTab(
                                "Cấu hình API & Mapping",
                                value="config",
                                leftSection=DashIconify(icon="lucide:webhook", width=14),
                            ),
                            dmc.TabsTab(
                                "Chạy thử Dry-Run & Mô phỏng",
                                value="dryrun",
                                leftSection=DashIconify(icon="lucide:flask-conical", width=14),
                            ),
                            dmc.TabsTab(
                                "Nhật ký & Hàng đợi",
                                value="logs",
                                leftSection=DashIconify(icon="lucide:scroll-text", width=14),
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
    function(apisPayload, logsPayload, activeTab) {
        function syncAll() {
            if (window.inboundApiListCtrl && apisPayload && Array.isArray(apisPayload.rows)) {
                window.inboundApiListCtrl.mountOrUpdate(apisPayload);
            }
            if (window.inboundApiLogsCtrl && logsPayload && Array.isArray(logsPayload.rows)) {
                window.inboundApiLogsCtrl.mountOrUpdate(logsPayload);
            }
            if (typeof window.reconInboundRedrawActive === "function") {
                window.reconInboundRedrawActive(activeTab || "config");
            }
        }
        if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
            window.reconLazy.ensureTabulator().then(syncAll).catch(function() { syncAll(); });
        } else {
            setTimeout(syncAll, 20);
        }
        return "";
    }
    """,
    Output("ia-clientside-sink", "children"),
    Input("ia-apis-grid-store", "data"),
    Input("ia-logs-grid-store", "data"),
    Input("ia-main-tabs", "value"),
)

clientside_callback(
    """
    function(payload) {
        if (payload && typeof payload.text === "string" && payload.text.length > 0) {
            if (typeof window.reconInboundCopyText === "function") {
                window.reconInboundCopyText(payload.text);
            }
        }
        return "";
    }
    """,
    Output("ia-copy-sink", "children"),
    Input("ia-copy-payload-store", "data"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) {
            return window.dash_clientside.no_update;
        }
        var el = document.getElementById("ia-secret-display");
        var secretText = (el && el.textContent ? el.textContent : "").trim();
        if (!secretText) {
            return window.dash_clientside.no_update;
        }
        if (typeof window.reconInboundCopyText === "function") {
            window.reconInboundCopyText(secretText);
        }
        return [{
            id: "notif-ia-secret-copy-" + Date.now(),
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
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-secret-btn-copy", "n_clicks"),
    prevent_initial_call=True,
)


# ---------------------------------------------------------------------------
# Tab 1 Callbacks: Dynamic Visibility, SEC-001 Lock Sync, Pipeline & cURL
# ---------------------------------------------------------------------------


@callback(
    Output("ia-hmac-fields-wrap", "style"),
    Output("ia-apikey-fields-wrap", "style"),
    Output("ia-oauth2-fields-wrap", "style"),
    Input("ia-f-auth-type", "value"),
    prevent_initial_call=True,
)
def cb_toggle_auth_fields(auth_type: str | None) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    return _auth_visibility_styles(auth_type)


@callback(
    Output("ia-rule-wrap-field", "style"),
    Output("ia-rule-wrap-conditional", "style"),
    Output("ia-rule-wrap-cross", "style"),
    Output("ia-rule-wrap-ref", "style"),
    Input("ia-rule-kind", "value"),
    prevent_initial_call=True,
)
def cb_toggle_rule_kind_fields(
    rule_kind: str | None,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    return _rule_kind_styles(rule_kind)


@callback(
    Output("ia-lock-state-store", "data"),
    Output("ia-btn-save-api", "disabled"),
    Output("ia-btn-toggle-active", "disabled"),
    Output("ia-btn-toggle-active", "children"),
    Output("ia-btn-toggle-active", "color"),
    Output("ia-btn-rotate-secret", "disabled"),
    Output("ia-btn-delete-api", "disabled"),
    Output("ia-rule-records-path", "disabled"),
    Output("ia-btn-add-rule", "disabled"),
    Output("ia-btn-save-target", "disabled"),
    Output("ia-btn-autofill-mapping", "disabled"),
    *[Output(fid, "disabled") for fid in _API_FORM_FIELD_IDS],
    Input("ia-selected-api-store", "data"),
    State("ia-perms-store", "data"),
    State("ia-lock-state-store", "data"),
    prevent_initial_call=True,
)
def cb_sync_api_lock_states(
    detail: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
    prev_lock_state: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    """Đồng bộ trạng thái khóa SEC-001 với ngắn mạch prev == next theo UI-015."""
    total_out = 11 + len(_API_FORM_FIELD_IDS)
    can_edit = bool((perms or {}).get("can_edit", False))
    flags = compute_api_lock_flags(detail, can_edit=can_edit)
    next_state = {
        "is_persisted": flags["is_persisted"],
        "is_active": flags["is_active"],
        "can_edit": can_edit,
    }
    if isinstance(prev_lock_state, Mapping) and dict(prev_lock_state) == next_state:
        return (no_update,) * total_out

    field_disabled = [
        flags["code_disabled"] if fid == "ia-f-code" else flags["form_locked"]
        for fid in _API_FORM_FIELD_IDS
    ]
    return (
        next_state,
        flags["save_disabled"],
        flags["toggle_disabled"],
        flags["toggle_label"],
        flags["toggle_color"],
        flags["rotate_disabled"],
        flags["delete_disabled"],
        flags["form_locked"],
        flags["form_locked"],
        flags["form_locked"],
        flags["form_locked"],
        *field_disabled,
    )


@callback(
    Output("ia-pipeline-card-slot", "children"),
    Output("ia-curl-endpoint-url", "children"),
    Output("ia-curl-token-url", "children"),
    Output("ia-curl-token-url-wrap", "style"),
    Output("ia-curl-oauth-wrap", "style"),
    Output("ia-curl-oauth-code", "children"),
    Output("ia-curl-ingest-code", "children"),
    Input("ia-selected-api-store", "data"),
    Input("ia-rules-store", "data"),
    Input("ia-targets-store", "data"),
    Input("ia-f-code", "value"),
    Input("ia-f-name", "value"),
    Input("ia-f-execution-mode", "value"),
    Input("ia-f-allowed-methods", "value"),
    Input("ia-f-auth-type", "value"),
    Input("ia-f-delete-policy", "value"),
    Input("ia-f-oauth-client-id", "value"),
    Input("ia-f-oauth-scope", "value"),
    Input("ia-f-sig-header", "value"),
    Input("ia-f-ts-header", "value"),
    Input("ia-f-apikey-header", "value"),
    prevent_initial_call=True,
)
def cb_sync_pipeline_and_curl(
    detail: Mapping[str, Any] | None,
    rules: Mapping[str, Any] | None,
    targets: Sequence[Mapping[str, Any]] | None,
    code: str | None,
    name: str | None,
    exec_mode: str | None,
    allowed_methods: list[str] | None,
    auth_type: str | None,
    delete_policy: str | None,
    oauth_client_id: str | None,
    oauth_scope: str | None,
    sig_header: str | None,
    ts_header: str | None,
    apikey_header: str | None,
) -> tuple[Any, ...]:
    base = dict(detail) if isinstance(detail, Mapping) else {}
    clean_code = str(code or base.get("code") or "").strip().upper()
    preview: dict[str, Any] = {
        **base,
        "code": clean_code or "MY_INBOUND_API",
        "name": str(name or base.get("name") or clean_code or "API mới").strip(),
        "execution_mode": str(exec_mode or base.get("execution_mode") or "SYNC"),
        "allowed_methods": allowed_methods or base.get("allowed_methods") or ["POST"],
        "auth_type": str(auth_type or base.get("auth_type") or "HMAC_SHA256"),
        "delete_policy": str(delete_policy or base.get("delete_policy") or "SOFT_DELETE"),
        "oauth_client_id": str(oauth_client_id or "").strip(),
        "oauth_scope": str(oauth_scope or "").strip(),
        "signature_header": str(sig_header or "X-ReconHub-Signature").strip(),
        "timestamp_header": str(ts_header or "X-ReconHub-Timestamp").strip(),
        "api_key_header": str(apikey_header or "X-API-Key").strip(),
        "validation_rules": rules if isinstance(rules, Mapping) else _empty_rules_dict(),
        "targets": list(targets or []),
    }
    card = render_inbound_pipeline_card(preview if clean_code or base.get("id") else None)
    curl_outs = _build_curl_view_outputs(preview)
    return (card, *curl_outs)


@callback(
    Output("ia-copy-payload-store", "data"),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-copy-curl", "n_clicks"),
    Input("ia-btn-copy-oauth-curl", "n_clicks"),
    State("ia-curl-ingest-code", "children"),
    State("ia-curl-oauth-code", "children"),
    prevent_initial_call=True,
)
def cb_copy_curl_snippets(
    copy_ingest_clicks: int | None,
    copy_oauth_clicks: int | None,
    ingest_code: str | None,
    oauth_code: str | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "ia-btn-copy-curl" and copy_ingest_clicks and ingest_code:
        return (
            {"text": str(ingest_code), "ts": uuid.uuid4().hex},
            [toast_success("Đã sao chép lệnh cURL gọi Inbound API.", title="Đã sao chép")],
        )
    if trig == "ia-btn-copy-oauth-curl" and copy_oauth_clicks and oauth_code:
        return (
            {"text": str(oauth_code), "ts": uuid.uuid4().hex},
            [toast_success("Đã sao chép lệnh cURL lấy Access Token OAuth2.", title="Đã sao chép")],
        )
    return no_update, no_update


# ---------------------------------------------------------------------------
# Tab 1 Callbacks: Select / New / Row Actions (select, edit, toggle, duplicate, delete)
# ---------------------------------------------------------------------------


def _apply_detail_to_outputs(
    detail: Mapping[str, Any],
    *,
    grid_out: Any = no_update,
    del_modal_open: Any = no_update,
    del_summary: Any = no_update,
    del_target: Any = no_update,
    toast_out: Any = no_update,
    dr_api_opts: Any = no_update,
    log_api_opts: Any = no_update,
    refresh_nonce: Any = no_update,
) -> tuple[Any, ...]:
    rules = _normalize_rules_dict(detail.get("validation_rules"))
    targets = list(detail.get("targets") or [])
    return (
        dict(detail),
        _render_detail_status_header(detail),
        rules,
        rules["records_path"],
        targets,
        None,
        grid_out,
        del_modal_open,
        del_summary,
        del_target,
        toast_out,
        dr_api_opts,
        log_api_opts,
        refresh_nonce,
        *_extract_api_form_values(detail),
    )


@callback(
    Output("ia-selected-api-store", "data", allow_duplicate=True),
    Output("ia-detail-status-slot", "children", allow_duplicate=True),
    Output("ia-rules-store", "data", allow_duplicate=True),
    Output("ia-rule-records-path", "value", allow_duplicate=True),
    Output("ia-targets-store", "data", allow_duplicate=True),
    Output("ia-target-edit-idx-store", "data", allow_duplicate=True),
    Output("ia-apis-grid-store", "data", allow_duplicate=True),
    Output("ia-delete-api-modal", "opened", allow_duplicate=True),
    Output("ia-delete-api-summary", "children", allow_duplicate=True),
    Output("ia-delete-target-store", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("ia-dr-api-select", "data", allow_duplicate=True),
    Output("ia-log-filter-api", "data", allow_duplicate=True),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    *[
        Output(fid, "checked" if fid in _API_SWITCH_FIELD_IDS else "value", allow_duplicate=True)
        for fid in _API_FORM_FIELD_IDS
    ],
    Input("ia-btn-new-api", "n_clicks"),
    Input("ia-api-row-action-trigger", "data"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_api_select_or_row_action(
    new_clicks: int | None,
    row_trigger: Mapping[str, Any] | None,
    nonce: int | None = None,
) -> tuple[Any, ...]:
    total_out = 14 + len(_API_FORM_FIELD_IDS)
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * total_out
    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))

    if trig == "ia-btn-new-api":
        if not new_clicks or not can_edit:
            return (no_update,) * total_out
        return _apply_detail_to_outputs(_blank_api_detail())

    if trig != "ia-api-row-action-trigger" or not isinstance(row_trigger, Mapping):
        return (no_update,) * total_out

    action = str(row_trigger.get("action") or "").strip().lower()
    raw_id = row_trigger.get("id")
    if raw_id is None or raw_id == "":
        return (no_update,) * total_out
    try:
        api_id = int(raw_id)
    except (TypeError, ValueError):
        return (no_update,) * total_out

    def _err_tuple(toast: dict[str, Any]) -> tuple[Any, ...]:
        arr: list[Any] = [no_update] * total_out
        arr[10] = [toast]
        return tuple(arr)

    if action in ("select", "edit"):
        res = get_inbound_api(ctx, api_id)
        if not res.ok or not isinstance(res.data, Mapping):
            return _err_tuple(toast_error(_format_service_error(res, "Không tải được chi tiết Inbound API.")))
        detail = _strip_api_secrets(res.data) or _blank_api_detail()
        return _apply_detail_to_outputs(detail)

    if action == "toggle":
        if not can_edit:
            return _err_tuple(toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được thay đổi trạng thái API."))
        cur_res = get_inbound_api(ctx, api_id)
        if not cur_res.ok or not isinstance(cur_res.data, Mapping):
            return _err_tuple(toast_error(_format_service_error(cur_res, "Không tải được thông tin API.")))
        cur_active = bool(cur_res.data.get("is_active", False))
        cur_rv = int(cur_res.data.get("row_version") or 1)
        tog_res = toggle_inbound_api_active(ctx, api_id, not cur_active, expected_row_version=cur_rv)
        if not tog_res.ok or not isinstance(tog_res.data, Mapping):
            return _err_tuple(toast_error(_format_service_error(tog_res, "Không thể đổi trạng thái API.")))
        detail = _strip_api_secrets(tog_res.data) or _blank_api_detail()
        list_res = list_inbound_apis(ctx)
        apis_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        rows = _normalize_api_grid_rows(apis_raw)
        verb = "Đã bật Inbound API" if detail.get("is_active") else "Đã tạm ngưng Inbound API"
        return _apply_detail_to_outputs(
            detail,
            grid_out={"rows": rows, "can_edit": can_edit, "selected_id": api_id},
            toast_out=[toast_success(f"{verb} {detail.get('code', '')}.")],
            dr_api_opts=_build_api_select_options(apis_raw, include_all=False),
            log_api_opts=_build_api_select_options(apis_raw, include_all=True),
            refresh_nonce=int(nonce or 0) + 1,
        )

    if action == "duplicate":
        if not can_edit:
            return _err_tuple(toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được nhân bản API."))
        cur_res = get_inbound_api(ctx, api_id)
        if not cur_res.ok or not isinstance(cur_res.data, Mapping):
            return _err_tuple(toast_error(_format_service_error(cur_res, "Không tải được thông tin API để nhân bản.")))
        orig = _strip_api_secrets(cur_res.data) or _blank_api_detail()
        orig_code = str(orig.get("code") or "API")
        orig_name = str(orig.get("name") or orig_code)
        copy_code = f"{orig_code[:58]}_COPY"
        orig_cid = str(orig.get("oauth_client_id") or "").strip()
        draft: dict[str, Any] = {
            **orig,
            "id": None,
            "code": copy_code,
            "name": f"{orig_name[:190]} (Bản sao)",
            "is_active": False,
            "has_secret": False,
            "row_version": 1,
            "oauth_client_id": f"{orig_cid[:110]}-copy" if orig_cid else "",
        }
        return _apply_detail_to_outputs(
            draft,
            toast_out=[toast_success(f"Đã tải bản sao nháp từ {orig_code}. Chỉnh mã và bấm Lưu cấu hình.")],
        )

    if action == "delete":
        if not can_edit:
            return _err_tuple(toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được xóa API."))
        cur_res = get_inbound_api(ctx, api_id)
        if not cur_res.ok or not isinstance(cur_res.data, Mapping):
            return _err_tuple(toast_error(_format_service_error(cur_res, "Không tải được thông tin API.")))
        if bool(cur_res.data.get("is_active", False)):
            return _err_tuple(toast_warning("Inbound API đang bật, vui lòng tạm ngưng trước khi xóa."))
        code = str(cur_res.data.get("code") or "")
        name = str(cur_res.data.get("name") or "")
        arr: list[Any] = [no_update] * total_out
        arr[7] = True
        arr[8] = (
            f"Xác nhận xóa Inbound API {code} — {name}. Cấu hình API, bảng ánh xạ đích và lịch sử log sẽ bị xóa; "
            "dữ liệu đã ghi trong các bảng Dataset vẫn được giữ nguyên."
        )
        arr[9] = {"id": api_id, "code": code, "name": name}
        return tuple(arr)

    return (no_update,) * total_out


# ---------------------------------------------------------------------------
# Tab 1 Callbacks: Save, Toggle Active, Rotate Secret & Delete API
# ---------------------------------------------------------------------------


@callback(
    Output("ia-selected-api-store", "data", allow_duplicate=True),
    Output("ia-detail-status-slot", "children", allow_duplicate=True),
    Output("ia-apis-grid-store", "data", allow_duplicate=True),
    Output("ia-dr-api-select", "data", allow_duplicate=True),
    Output("ia-log-filter-api", "data", allow_duplicate=True),
    Output("ia-secret-modal", "opened", allow_duplicate=True),
    Output("ia-secret-display", "children", allow_duplicate=True),
    Output("ia-secret-desc", "children", allow_duplicate=True),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-save-api", "n_clicks"),
    Input("ia-btn-toggle-active", "n_clicks"),
    Input("ia-btn-rotate-secret", "n_clicks"),
    State("ia-selected-api-store", "data"),
    State("ia-rules-store", "data"),
    State("ia-rule-records-path", "value"),
    State("ia-targets-store", "data"),
    State("ia-refresh-nonce", "data"),
    *[
        State(fid, "checked" if fid in _API_SWITCH_FIELD_IDS else "value")
        for fid in _API_FORM_FIELD_IDS
    ],
    prevent_initial_call=True,
)
def cb_api_save_and_lifecycle(
    save_clicks: int | None,
    toggle_clicks: int | None,
    rotate_clicks: int | None,
    current_detail: Mapping[str, Any] | None,
    rules_store: Mapping[str, Any] | None,
    rules_root_path: str | None,
    targets_store: Sequence[Mapping[str, Any]] | None,
    nonce: int | None,
    *form_vals: Any,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * 10
    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))
    if not can_edit:
        out_deny: list[Any] = [no_update] * 10
        out_deny[9] = [toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được quản trị Inbound API.")]
        return tuple(out_deny)

    detail_id = current_detail.get("id") if isinstance(current_detail, Mapping) else None
    next_nonce = int(nonce or 0) + 1

    if trig == "ia-btn-save-api" and save_clicks:
        (
            code,
            name,
            desc,
            exec_mode,
            allowed_methods,
            delete_policy,
            auth_type,
            sig_hdr,
            ts_hdr,
            apikey_hdr,
            oauth_cid,
            oauth_ttl,
            oauth_scope,
            action_mode,
            action_field,
            default_action,
            event_ver_col,
            max_payload_mb,
            max_retries,
            retention_days,
            async_validate,
            emit_event,
        ) = form_vals

        rules_payload = _normalize_rules_dict(rules_store)
        rules_payload["records_path"] = str(rules_root_path or "$").strip() or "$"
        targets_payload = _prepare_target_dto_list(targets_store)
        max_bytes = max(1, min(50, _int_or_default(max_payload_mb, 5))) * 1024 * 1024

        common_payload: dict[str, Any] = {
            "name": str(name or "").strip(),
            "description": str(desc or "").strip() or None,
            "execution_mode": str(exec_mode or ExecutionMode.SYNC.value),
            "allowed_methods": list(allowed_methods or ["POST"]),
            "delete_policy": str(delete_policy or DeletePolicy.SOFT_DELETE.value),
            "auth_type": str(auth_type or AuthType.HMAC_SHA256.value),
            "signature_header": str(sig_hdr or "X-ReconHub-Signature").strip() or "X-ReconHub-Signature",
            "timestamp_header": str(ts_hdr or "X-ReconHub-Timestamp").strip() or "X-ReconHub-Timestamp",
            "api_key_header": str(apikey_hdr or "X-API-Key").strip() or "X-API-Key",
            "oauth_client_id": str(oauth_cid or "").strip() or None,
            "oauth_token_ttl_sec": max(60, min(86400, _int_or_default(oauth_ttl, 3600))),
            "oauth_scope": str(oauth_scope or "").strip() or None,
            "max_payload_bytes": max_bytes,
            "action_mode_config": {
                "mode": str(action_mode or "PAYLOAD_FIELD"),
                "action_field": str(action_field or "action").strip() or "action",
                "default_action": str(default_action or "UPSERT"),
            },
            "event_version_col": str(event_ver_col or "").strip() or None,
            "validation_rules": rules_payload,
            "async_validate_on_ingest": bool(async_validate),
            "post_action_config": {
                "emit_outbound_event": bool(emit_event),
                "event_type": "INBOUND_API_APPLIED",
            },
            "max_retries": max(0, min(20, _int_or_default(max_retries, 3))),
            "retention_warn_days": max(1, min(3650, _int_or_default(retention_days, 30))),
            "targets": targets_payload,
        }

        secret_opened: Any = no_update
        secret_display: Any = no_update
        secret_desc: Any = no_update

        if detail_id is None:
            create_payload = {"code": str(code or "").strip(), **common_payload}
            res = create_inbound_api(ctx, create_payload)
            if not res.ok or not isinstance(res.data, Mapping):
                out_err: list[Any] = [no_update] * 10
                out_err[9] = [toast_error(_format_service_error(res, "Không thể tạo mới Inbound API."))]
                return tuple(out_err)
            raw_created = dict(res.data)
            plain_secret = str(raw_created.get("plain_secret") or "")
            if plain_secret:
                secret_opened = True
                secret_display = plain_secret
                cid_note = (
                    f" (client_id: {raw_created['oauth_client_id']})"
                    if raw_created.get("oauth_client_id")
                    else ""
                )
                secret_desc = (
                    f"Khóa bí mật vừa tạo cho Inbound API {raw_created.get('code', '')}{cid_note}. "
                    "Vui lòng sao chép và lưu lại ngay trước khi đóng hộp thoại."
                )
            detail = _strip_api_secrets(raw_created) or _blank_api_detail()
            saved_id = int(detail["id"])
            toast_msg = f"Đã tạo Inbound API {detail.get('code', '')} thành công."
        else:
            upd_payload = {
                **common_payload,
                "description": str(desc or "").strip(),
                "oauth_client_id": str(oauth_cid or "").strip(),
                "oauth_scope": str(oauth_scope or "").strip(),
                "event_version_col": str(event_ver_col or "").strip(),
                "expected_row_version": int((current_detail or {}).get("row_version") or 1),
            }
            res = update_inbound_api(ctx, int(detail_id), upd_payload)
            if not res.ok or not isinstance(res.data, Mapping):
                out_err = [no_update] * 10
                out_err[9] = [toast_error(_format_service_error(res, "Không thể lưu cấu hình Inbound API."))]
                return tuple(out_err)
            detail = _strip_api_secrets(res.data) or _blank_api_detail()
            saved_id = int(detail["id"])
            toast_msg = f"Đã lưu cấu hình Inbound API {detail.get('code', '')}."

        list_res = list_inbound_apis(ctx)
        apis_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        return (
            detail,
            _render_detail_status_header(detail),
            {"rows": _normalize_api_grid_rows(apis_raw), "can_edit": can_edit, "selected_id": saved_id},
            _build_api_select_options(apis_raw, include_all=False),
            _build_api_select_options(apis_raw, include_all=True),
            secret_opened,
            secret_display,
            secret_desc,
            next_nonce,
            [toast_success(toast_msg)],
        )

    if trig == "ia-btn-toggle-active" and toggle_clicks and detail_id is not None:
        cur_active = bool((current_detail or {}).get("is_active", False))
        cur_rv = int((current_detail or {}).get("row_version") or 1)
        res = toggle_inbound_api_active(ctx, int(detail_id), not cur_active, expected_row_version=cur_rv)
        if not res.ok or not isinstance(res.data, Mapping):
            out_err = [no_update] * 10
            out_err[9] = [toast_error(_format_service_error(res, "Không thể đổi trạng thái Inbound API."))]
            return tuple(out_err)
        detail = _strip_api_secrets(res.data) or _blank_api_detail()
        list_res = list_inbound_apis(ctx)
        apis_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        verb = "Đã bật Inbound API" if detail.get("is_active") else "Đã tạm ngưng Inbound API"
        return (
            detail,
            _render_detail_status_header(detail),
            {"rows": _normalize_api_grid_rows(apis_raw), "can_edit": can_edit, "selected_id": int(detail_id)},
            _build_api_select_options(apis_raw, include_all=False),
            _build_api_select_options(apis_raw, include_all=True),
            no_update,
            no_update,
            no_update,
            next_nonce,
            [toast_success(f"{verb} {detail.get('code', '')}.")],
        )

    if trig == "ia-btn-rotate-secret" and rotate_clicks and detail_id is not None:
        cur_rv = int((current_detail or {}).get("row_version") or 1)
        res = rotate_inbound_api_secret(ctx, int(detail_id), expected_row_version=cur_rv)
        if not res.ok or not isinstance(res.data, Mapping):
            out_err = [no_update] * 10
            out_err[9] = [toast_error(_format_service_error(res, "Không thể xoay khóa bí mật."))]
            return tuple(out_err)
        plain_secret = str(res.data.get("plain_secret") or "")
        api_code = str(res.data.get("code") or "")
        ref_res = get_inbound_api(ctx, int(detail_id))
        ref_detail: Any = (
            _strip_api_secrets(ref_res.data)
            if ref_res.ok and isinstance(ref_res.data, Mapping)
            else no_update
        )
        return (
            ref_detail,
            no_update,
            no_update,
            no_update,
            no_update,
            True,
            plain_secret,
            f"Khóa bí mật mới cho Inbound API {api_code}. Khóa cũ và các Access Token cũ đã mất hiệu lực.",
            no_update,
            [toast_success(f"Đã xoay khóa bí mật cho API {api_code}.", title="Xoay khóa thành công")],
        )

    return (no_update,) * 10


@callback(
    Output("ia-secret-modal", "opened", allow_duplicate=True),
    Output("ia-secret-display", "children", allow_duplicate=True),
    Input("ia-secret-btn-close", "n_clicks"),
    prevent_initial_call=True,
)
def cb_close_secret_modal(close_clicks: int | None) -> tuple[Any, Any]:
    if not close_clicks:
        return no_update, no_update
    return False, ""


@callback(
    Output("ia-delete-api-modal", "opened", allow_duplicate=True),
    Output("ia-delete-api-summary", "children", allow_duplicate=True),
    Output("ia-delete-target-store", "data", allow_duplicate=True),
    Output("ia-selected-api-store", "data", allow_duplicate=True),
    Output("ia-detail-status-slot", "children", allow_duplicate=True),
    Output("ia-rules-store", "data", allow_duplicate=True),
    Output("ia-rule-records-path", "value", allow_duplicate=True),
    Output("ia-targets-store", "data", allow_duplicate=True),
    Output("ia-apis-grid-store", "data", allow_duplicate=True),
    Output("ia-dr-api-select", "data", allow_duplicate=True),
    Output("ia-log-filter-api", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    *[
        Output(fid, "checked" if fid in _API_SWITCH_FIELD_IDS else "value", allow_duplicate=True)
        for fid in _API_FORM_FIELD_IDS
    ],
    Input("ia-btn-delete-api", "n_clicks"),
    Input("ia-btn-cancel-delete-api", "n_clicks"),
    Input("ia-btn-confirm-delete-api", "n_clicks"),
    State("ia-selected-api-store", "data"),
    State("ia-delete-target-store", "data"),
    prevent_initial_call=True,
)
def cb_delete_api_modal(
    open_clicks: int | None,
    cancel_clicks: int | None,
    confirm_clicks: int | None,
    current_detail: Mapping[str, Any] | None,
    delete_target: Mapping[str, Any] | None,
) -> tuple[Any, ...]:
    total_out = 12 + len(_API_FORM_FIELD_IDS)
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * total_out
    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))

    if trig == "ia-btn-cancel-delete-api" and cancel_clicks:
        arr: list[Any] = [no_update] * total_out
        arr[0] = False
        arr[2] = None
        return tuple(arr)

    if trig == "ia-btn-delete-api" and open_clicks:
        if not can_edit or not isinstance(current_detail, Mapping) or current_detail.get("id") is None:
            return (no_update,) * total_out
        if bool(current_detail.get("is_active", False)):
            arr = [no_update] * total_out
            arr[11] = [toast_warning("Inbound API đang bật, vui lòng tạm ngưng trước khi xóa.")]
            return tuple(arr)
        code = str(current_detail.get("code") or "")
        name = str(current_detail.get("name") or "")
        arr = [no_update] * total_out
        arr[0] = True
        arr[1] = (
            f"Xác nhận xóa Inbound API {code} — {name}. Cấu hình API, bảng ánh xạ đích và lịch sử log sẽ bị xóa; "
            "dữ liệu đã ghi trong các bảng Dataset vẫn được giữ nguyên."
        )
        arr[2] = {"id": int(current_detail["id"]), "code": code, "name": name}
        return tuple(arr)

    if trig == "ia-btn-confirm-delete-api" and confirm_clicks and isinstance(delete_target, Mapping):
        if not can_edit:
            arr = [no_update] * total_out
            arr[0] = False
            arr[11] = [toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được xóa API.")]
            return tuple(arr)
        target_id = int(delete_target["id"])
        res = delete_inbound_api(ctx, target_id)
        if not res.ok:
            arr = [no_update] * total_out
            arr[0] = False
            arr[2] = None
            arr[11] = [toast_error(_format_service_error(res, "Không thể xóa Inbound API."))]
            return tuple(arr)

        list_res = list_inbound_apis(ctx)
        apis_raw = list(list_res.data or []) if list_res.ok and isinstance(list_res.data, list) else []
        next_id: int | None = int(apis_raw[0]["id"]) if apis_raw else None
        next_detail = _blank_api_detail()
        if next_id is not None:
            nd_res = get_inbound_api(ctx, next_id)
            if nd_res.ok and isinstance(nd_res.data, Mapping):
                next_detail = _strip_api_secrets(nd_res.data) or _blank_api_detail()
        next_rules = _normalize_rules_dict(next_detail.get("validation_rules"))
        return (
            False,
            "",
            None,
            next_detail,
            _render_detail_status_header(next_detail),
            next_rules,
            next_rules["records_path"],
            list(next_detail.get("targets") or []),
            {"rows": _normalize_api_grid_rows(apis_raw), "can_edit": can_edit, "selected_id": next_id},
            _build_api_select_options(apis_raw, include_all=False),
            _build_api_select_options(apis_raw, include_all=True),
            [toast_success(f"Đã xóa Inbound API {delete_target.get('code', '')}.")],
            *_extract_api_form_values(next_detail),
        )

    return (no_update,) * total_out


# ---------------------------------------------------------------------------
# Tab 1 Sub-tab 2 Callbacks: Validation Rules CRUD (UI-015 click-only delete)
# ---------------------------------------------------------------------------


@callback(
    Output("ia-rules-store", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-add-rule", "n_clicks"),
    Input({"type": "ia-rule-del-btn", "group": ALL, "idx": ALL}, "n_clicks"),
    State("ia-rules-store", "data"),
    State("ia-selected-api-store", "data"),
    State("ia-rule-kind", "value"),
    State("ia-r-field", "value"),
    State("ia-r-path", "value"),
    State("ia-r-dtype", "value"),
    State("ia-r-required", "checked"),
    State("ia-r-min", "value"),
    State("ia-r-max", "value"),
    State("ia-r-regex", "value"),
    State("ia-r-enum", "value"),
    State("ia-r-lookup-type", "value"),
    State("ia-r-cond-name", "value"),
    State("ia-r-cond-field", "value"),
    State("ia-r-cond-op", "value"),
    State("ia-r-cond-val", "value"),
    State("ia-r-cond-then-req", "value"),
    State("ia-r-cross-name", "value"),
    State("ia-r-cross-left", "value"),
    State("ia-r-cross-op", "value"),
    State("ia-r-cross-right", "value"),
    State("ia-r-cross-tol", "value"),
    State("ia-r-ref-field", "value"),
    State("ia-r-ref-dataset", "value"),
    State("ia-r-ref-keycol", "value"),
    State("ia-r-message", "value"),
    prevent_initial_call=True,
)
def cb_manage_validation_rules(
    add_clicks: int | None,
    _del_clicks: list[int | None] | None,
    current_rules: Mapping[str, Any] | None,
    current_detail: Mapping[str, Any] | None,
    rule_kind: str | None,
    r_field: str | None,
    r_path: str | None,
    r_dtype: str | None,
    r_required: bool | None,
    r_min: str | None,
    r_max: str | None,
    r_regex: str | None,
    r_enum: str | None,
    r_lookup_type: str | None,
    cond_name: str | None,
    cond_field: str | None,
    cond_op: str | None,
    cond_val: str | None,
    cond_then_req: str | None,
    cross_name: str | None,
    cross_left: str | None,
    cross_op: str | None,
    cross_right: str | None,
    cross_tol: str | None,
    ref_field: str | None,
    ref_dataset: str | None,
    ref_keycol: str | None,
    r_message: str | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if not trig:
        return no_update, no_update
    if isinstance(trig, dict):
        if trig.get("type") != "ia-rule-del-btn":
            return no_update, no_update
        trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not trig_val:
            return no_update, no_update
    elif trig == "ia-btn-add-rule":
        if not add_clicks:
            return no_update, no_update
    else:
        return no_update, no_update

    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update
    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))
    flags = compute_api_lock_flags(current_detail, can_edit=can_edit)
    if flags["form_locked"]:
        return no_update, [toast_warning("Cấu hình đang bị khóa hoặc bạn không có quyền chỉnh sửa luật.")]

    rules = _normalize_rules_dict(current_rules)

    if isinstance(trig, dict) and trig.get("type") == "ia-rule-del-btn":
        group = str(trig.get("group") or "")
        idx = _int_or_default(trig.get("idx"), -1)
        if group in ("fields", "conditional", "cross_field", "referential") and 0 <= idx < len(rules[group]):
            rules[group].pop(idx)
            return rules, [toast_success("Đã xóa luật khỏi bản nháp. Bấm Lưu cấu hình để áp dụng.")]
        return no_update, no_update

    kind = str(rule_kind or "field").strip().lower()
    msg = str(r_message or "").strip() or None

    if kind == "field":
        fld = str(r_field or "").strip()
        if not fld:
            return no_update, [toast_warning("Vui lòng nhập tên trường cần kiểm tra.")]
        rule_obj: dict[str, Any] = {"field": fld, "required": bool(r_required)}
        if str(r_path or "").strip():
            rule_obj["records_path"] = str(r_path).strip()
        if str(r_dtype or "").strip():
            rule_obj["data_type"] = str(r_dtype).strip().upper()
        if str(r_min or "").strip():
            rule_obj["min_value"] = str(r_min).strip()
        if str(r_max or "").strip():
            rule_obj["max_value"] = str(r_max).strip()
        if str(r_regex or "").strip():
            rule_obj["regex"] = str(r_regex).strip()
        enum_list = _parse_csv_fields(r_enum)
        if enum_list:
            rule_obj["enum"] = enum_list
        if str(r_lookup_type or "").strip():
            rule_obj["lookup"] = {"lookup_type": str(r_lookup_type).strip().upper()}
        if msg:
            rule_obj["message"] = msg
        try:
            validated_field = FieldValidationRule.model_validate(rule_obj)
        except ValidationError as exc:
            return no_update, [toast_warning(_format_pydantic_error(exc, "Luật theo trường không hợp lệ."))]
        rules["fields"].append(validated_field.model_dump(mode="json", exclude_none=True))
        return rules, [toast_success(f"Đã thêm luật trường {fld}.")]

    if kind == "conditional":
        name_c = str(cond_name or "").strip()
        cfld = str(cond_field or "").strip()
        then_req = _parse_csv_fields(cond_then_req)
        if not name_c or not cfld or not then_req:
            return no_update, [toast_warning("Vui lòng nhập tên luật, trường điều kiện và trường bắt buộc khi đúng.")]
        op_c = str(cond_op or "eq").strip().lower()
        when_node: dict[str, Any] = {"field": cfld, "op": op_c}
        if op_c not in ("empty", "not_empty"):
            raw_v = str(cond_val or "").strip()
            when_node["value"] = _parse_csv_fields(raw_v) if op_c == "in" else raw_v
        cond_obj: dict[str, Any] = {
            "name": name_c,
            "when": when_node,
            "then_required": then_req,
        }
        if msg:
            cond_obj["message"] = msg
        try:
            validated_cond = ConditionalRule.model_validate(cond_obj)
        except ValidationError as exc:
            return no_update, [toast_warning(_format_pydantic_error(exc, "Luật điều kiện không hợp lệ."))]
        rules["conditional"].append(validated_cond.model_dump(mode="json", exclude_none=True))
        return rules, [toast_success(f"Đã thêm luật điều kiện {name_c}.")]

    if kind == "cross_field":
        name_x = str(cross_name or "").strip()
        left_x = str(cross_left or "").strip()
        right_x = str(cross_right or "").strip()
        if not name_x or not left_x or not right_x:
            return no_update, [toast_warning("Vui lòng nhập đầy đủ tên luật, vế trái và vế phải.")]
        cross_obj: dict[str, Any] = {
            "name": name_x,
            "left": left_x,
            "op": str(cross_op or "eq").strip().lower(),
            "right": right_x,
            "tolerance": str(cross_tol or "0").strip() or "0",
            "compare_as": "AUTO",
        }
        if msg:
            cross_obj["message"] = msg
        try:
            validated_cross = CrossFieldRule.model_validate(cross_obj)
        except ValidationError as exc:
            return no_update, [toast_warning(_format_pydantic_error(exc, "Luật đối chiếu chéo không hợp lệ."))]
        rules["cross_field"].append(validated_cross.model_dump(mode="json", exclude_none=True))
        return rules, [toast_success(f"Đã thêm luật đối chiếu {name_x}.")]

    if kind == "referential":
        rfld = str(ref_field or "").strip()
        rds = str(ref_dataset or "").strip().upper()
        rcol = str(ref_keycol or "").strip().upper()
        if not rfld or not rds or not rcol:
            return no_update, [toast_warning("Vui lòng nhập trường khóa ngoại, Dataset cha và cột khóa cha.")]
        ref_obj: dict[str, Any] = {
            "field": rfld,
            "dataset_code": rds,
            "key_col": rcol,
            "exclude_deleted": True,
        }
        if msg:
            ref_obj["message"] = msg
        try:
            validated_ref = ReferentialCheckRule.model_validate(ref_obj)
        except ValidationError as exc:
            return no_update, [toast_warning(_format_pydantic_error(exc, "Luật đối chiếu khóa cha không hợp lệ."))]
        rules["referential"].append(validated_ref.model_dump(mode="json", exclude_none=True))
        return rules, [toast_success(f"Đã thêm luật khóa cha tới {rds}.{rcol}.")]

    return no_update, no_update


@callback(
    Output("ia-rules-list-slot", "children"),
    Input("ia-rules-store", "data"),
    Input("ia-selected-api-store", "data"),
    State("ia-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_render_rules_list(
    rules: Mapping[str, Any] | None,
    detail: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
) -> Any:
    can_edit = bool((perms or {}).get("can_edit", False))
    flags = compute_api_lock_flags(detail, can_edit=can_edit)
    return render_validation_rules_list(rules, disabled=flags["form_locked"])


# ---------------------------------------------------------------------------
# Tab 1 Sub-tab 3 Callbacks: Sample JSON Tree & Multi-Target Cha–Con CRUD
# ---------------------------------------------------------------------------


@callback(
    Output("ia-sample-tree-store", "data", allow_duplicate=True),
    Output("ia-sample-tree-slot", "children", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-parse-sample", "n_clicks"),
    State("ia-sample-json-input", "value"),
    prevent_initial_call=True,
)
def cb_parse_sample_json(
    n_clicks: int | None,
    raw_text: str | None,
) -> tuple[Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update
    text_in = str(raw_text or "").strip()
    if not text_in:
        return no_update, no_update, [toast_warning("Vui lòng dán JSON mẫu trước khi phân tích.")]
    try:
        tree = extract_sample_field_tree(text_in)
    except ValueError as exc:
        return no_update, no_update, [toast_error(_clean_msg(exc, "JSON mẫu không hợp lệ."))]
    return (
        tree,
        render_sample_field_tree(tree),
        [toast_success(f"Đã phân tích {len(tree.get('root_fields') or [])} trường gốc và {len(tree.get('array_targets') or [])} mảng con.")],
    )


@callback(
    Output("ia-t-mapping-text", "value", allow_duplicate=True),
    Output("ia-t-biz-keys", "value", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-autofill-mapping", "n_clicks"),
    State("ia-t-dataset-id", "value"),
    State("ia-t-records-path", "value"),
    State("ia-t-biz-keys", "value"),
    State("ia-meta-store", "data"),
    State("ia-sample-tree-store", "data"),
    prevent_initial_call=True,
)
def cb_autofill_target_mapping(
    n_clicks: int | None,
    dataset_id_raw: str | int | None,
    records_path: str | None,
    current_biz_keys: str | None,
    meta: Mapping[str, Any] | None,
    sample_tree: Mapping[str, Any] | None,
) -> tuple[Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update
    if not dataset_id_raw:
        return no_update, no_update, [toast_warning("Vui lòng chọn Dataset đích trước khi gợi ý ánh xạ.")]

    ds_map = _dataset_map_from_meta(meta)
    ds = ds_map.get(_int_or_default(dataset_id_raw, 0))
    if ds is None:
        return no_update, no_update, [toast_warning("Không tìm thấy thông tin cột cho Dataset đã chọn.")]

    # Thu thập danh sách đường dẫn ứng viên từ cây JSON mẫu theo records_path
    rec_path = str(records_path or "$").strip() or "$"
    candidate_fields: list[str] = []
    if isinstance(sample_tree, Mapping):
        if rec_path in ("$", "$[*]"):
            candidate_fields = [
                str(f.get("path") or "")
                for f in (sample_tree.get("root_fields") or [])
                if isinstance(f, Mapping) and f.get("path")
            ]
        else:
            for arr in sample_tree.get("array_targets") or []:
                if isinstance(arr, Mapping) and str(arr.get("records_path") or "") == rec_path:
                    candidate_fields = [
                        str(f.get("path") or "")
                        for f in (arr.get("fields") or [])
                        if isinstance(f, Mapping) and f.get("path")
                    ]
                    break
            if not candidate_fields:
                candidate_fields = [
                    str(f.get("path") or "")
                    for f in (sample_tree.get("root_fields") or [])
                    if isinstance(f, Mapping) and f.get("path")
                ]

    by_leaf_lower: dict[str, str] = {}
    for path_str in candidate_fields:
        leaf = path_str.split(".")[-1].lower()
        by_leaf_lower.setdefault(leaf, path_str)

    lines: list[str] = []
    for col in ds.get("columns") or []:
        if not isinstance(col, Mapping):
            continue
        cname = str(col.get("col_name") or "").strip().upper()
        if not cname:
            continue
        src = by_leaf_lower.get(cname.lower(), cname.lower())
        lines.append(f"{cname}={src}")

    next_bkeys: Any = no_update
    if not str(current_biz_keys or "").strip():
        bks = [str(k).upper() for k in (ds.get("business_keys") or []) if str(k).strip()]
        if bks:
            next_bkeys = ", ".join(bks)

    return (
        "\n".join(lines),
        next_bkeys,
        [toast_success(f"Đã gợi ý ánh xạ cho {len(lines)} cột của Dataset {ds.get('code', '')}.")],
    )


@callback(
    Output("ia-targets-store", "data", allow_duplicate=True),
    Output("ia-target-edit-idx-store", "data", allow_duplicate=True),
    Output("ia-t-step-order", "value", allow_duplicate=True),
    Output("ia-t-name", "value", allow_duplicate=True),
    Output("ia-t-dataset-id", "value", allow_duplicate=True),
    Output("ia-t-records-path", "value", allow_duplicate=True),
    Output("ia-t-write-action", "value", allow_duplicate=True),
    Output("ia-t-biz-keys", "value", allow_duplicate=True),
    Output("ia-t-parent-keys", "value", allow_duplicate=True),
    Output("ia-t-parent-inherit", "value", allow_duplicate=True),
    Output("ia-t-event-ver", "value", allow_duplicate=True),
    Output("ia-t-mapping-text", "value", allow_duplicate=True),
    Output("ia-btn-save-target", "children", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-save-target", "n_clicks"),
    Input("ia-btn-cancel-target", "n_clicks"),
    Input({"type": "ia-tgt-edit-btn", "idx": ALL}, "n_clicks"),
    Input({"type": "ia-tgt-del-btn", "idx": ALL}, "n_clicks"),
    State("ia-targets-store", "data"),
    State("ia-target-edit-idx-store", "data"),
    State("ia-selected-api-store", "data"),
    State("ia-meta-store", "data"),
    State("ia-t-step-order", "value"),
    State("ia-t-name", "value"),
    State("ia-t-dataset-id", "value"),
    State("ia-t-records-path", "value"),
    State("ia-t-write-action", "value"),
    State("ia-t-biz-keys", "value"),
    State("ia-t-parent-keys", "value"),
    State("ia-t-parent-inherit", "value"),
    State("ia-t-event-ver", "value"),
    State("ia-t-mapping-text", "value"),
    prevent_initial_call=True,
)
def cb_manage_targets(
    save_clicks: int | None,
    cancel_clicks: int | None,
    _edit_clicks: list[int | None] | None,
    _del_clicks: list[int | None] | None,
    current_targets: Sequence[Mapping[str, Any]] | None,
    edit_idx: int | None,
    current_detail: Mapping[str, Any] | None,
    meta: Mapping[str, Any] | None,
    step_order: Any,
    t_name: str | None,
    t_dataset_id: str | int | None,
    t_records_path: str | None,
    t_write_action: str | None,
    t_biz_keys: str | None,
    t_parent_keys: str | None,
    t_parent_inherit: str | None,
    t_event_ver: str | None,
    t_mapping_text: str | None,
) -> tuple[Any, ...]:
    total_out = 14
    trig = dash_ctx.triggered_id
    if not trig:
        return (no_update,) * total_out
    if isinstance(trig, dict):
        if trig.get("type") not in ("ia-tgt-edit-btn", "ia-tgt-del-btn"):
            return (no_update,) * total_out
        trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not trig_val:
            return (no_update,) * total_out
    elif trig == "ia-btn-save-target":
        if not save_clicks:
            return (no_update,) * total_out
    elif trig == "ia-btn-cancel-target":
        if not cancel_clicks:
            return (no_update,) * total_out
    else:
        return (no_update,) * total_out

    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * total_out

    targets = [dict(t) for t in (current_targets or ()) if isinstance(t, Mapping)]

    if trig == "ia-btn-cancel-target":
        return (
            no_update,
            None,
            len(targets) + 1,
            "",
            None,
            "$",
            WriteAction.UPSERT.value,
            "",
            "",
            "",
            "",
            "",
            "Thêm bảng đích",
            no_update,
        )

    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))
    flags = compute_api_lock_flags(current_detail, can_edit=can_edit)
    if flags["form_locked"]:
        arr: list[Any] = [no_update] * total_out
        arr[13] = [toast_warning("Cấu hình đang bị khóa hoặc bạn không có quyền chỉnh sửa bảng đích.")]
        return tuple(arr)

    if isinstance(trig, dict):
        idx = _int_or_default(trig.get("idx"), -1)
        if not (0 <= idx < len(targets)):
            return (no_update,) * total_out

        if trig.get("type") == "ia-tgt-edit-btn":
            tgt = targets[idx]
            return (
                no_update,
                idx,
                _int_or_default(tgt.get("step_order"), idx + 1),
                str(tgt.get("target_name") or ""),
                str(tgt.get("target_dataset_id")) if tgt.get("target_dataset_id") else None,
                str(tgt.get("records_path") or "$"),
                str(tgt.get("write_action_default") or WriteAction.UPSERT.value),
                ", ".join(str(c) for c in (tgt.get("business_key_cols") or [])),
                ", ".join(str(c) for c in (tgt.get("parent_key_cols") or [])),
                _format_kv_lines(tgt.get("parent_key_inherit")),
                str(tgt.get("event_version_source") or ""),
                _format_kv_lines(tgt.get("field_mapping")),
                "Cập nhật bảng đích",
                no_update,
            )

        if trig.get("type") == "ia-tgt-del-btn":
            removed = targets.pop(idx)
            next_edit = None if edit_idx == idx else (edit_idx - 1 if edit_idx is not None and edit_idx > idx else edit_idx)
            return (
                targets,
                next_edit,
                len(targets) + 1 if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                None if next_edit is None else no_update,
                "$" if next_edit is None else no_update,
                WriteAction.UPSERT.value if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                "" if next_edit is None else no_update,
                "Thêm bảng đích" if next_edit is None else no_update,
                [toast_success(f"Đã xóa bảng đích {removed.get('target_name', '')}.")],
            )

    if trig == "ia-btn-save-target":
        name_clean = str(t_name or "").strip()
        ds_id = _int_or_default(t_dataset_id, 0)
        fmap = _parse_kv_lines(t_mapping_text)
        if not name_clean or ds_id <= 0 or not fmap:
            arr = [no_update] * total_out
            arr[13] = [toast_warning("Vui lòng nhập tên bảng đích, chọn Dataset và khai báo ít nhất 1 dòng ánh xạ cột.")]
            return tuple(arr)

        ds_map = _dataset_map_from_meta(meta)
        ds_meta = ds_map.get(ds_id)
        existing_tgt: Mapping[str, Any] | None = (
            targets[edit_idx] if edit_idx is not None and 0 <= edit_idx < len(targets) else None
        )
        new_tgt: dict[str, Any] = {
            "step_order": max(1, _int_or_default(step_order, len(targets) + 1)),
            "target_name": name_clean,
            "target_dataset_id": ds_id,
            "dataset_code": str(ds_meta["code"]) if ds_meta else None,
            "table_name": str(ds_meta["table_name"]) if ds_meta else None,
            "records_path": str(t_records_path or "$").strip() or "$",
            "write_action_default": str(t_write_action or WriteAction.UPSERT.value).upper(),
            "business_key_cols": _parse_csv_cols(t_biz_keys),
            "parent_key_cols": _parse_csv_cols(t_parent_keys),
            "parent_key_inherit": _parse_kv_lines(t_parent_inherit),
            "event_version_source": str(t_event_ver or "").strip() or None,
            "field_mapping": fmap,
            "dedup_policy": (
                str(existing_tgt.get("dedup_policy") or "LAST_WINS").upper()
                if existing_tgt is not None
                else "LAST_WINS"
            ),
            "is_enabled": (
                bool(existing_tgt.get("is_enabled", True))
                if existing_tgt is not None
                else True
            ),
        }
        if existing_tgt is not None and existing_tgt.get("delete_policy_override"):
            new_tgt["delete_policy_override"] = str(existing_tgt["delete_policy_override"]).upper()

        if existing_tgt is not None and edit_idx is not None:
            targets[edit_idx] = new_tgt
            msg = f"Đã cập nhật bảng đích {name_clean}."
        else:
            targets.append(new_tgt)
            msg = f"Đã thêm bảng đích {name_clean}."

        return (
            targets,
            None,
            len(targets) + 1,
            "",
            None,
            "$",
            WriteAction.UPSERT.value,
            "",
            "",
            "",
            "",
            "",
            "Thêm bảng đích",
            [toast_success(msg)],
        )

    return (no_update,) * total_out


@callback(
    Output("ia-target-edit-idx-store", "data", allow_duplicate=True),
    Output("ia-t-step-order", "value", allow_duplicate=True),
    Output("ia-t-name", "value", allow_duplicate=True),
    Output("ia-t-dataset-id", "value", allow_duplicate=True),
    Output("ia-t-records-path", "value", allow_duplicate=True),
    Output("ia-t-write-action", "value", allow_duplicate=True),
    Output("ia-t-biz-keys", "value", allow_duplicate=True),
    Output("ia-t-parent-keys", "value", allow_duplicate=True),
    Output("ia-t-parent-inherit", "value", allow_duplicate=True),
    Output("ia-t-event-ver", "value", allow_duplicate=True),
    Output("ia-t-mapping-text", "value", allow_duplicate=True),
    Output("ia-btn-save-target", "children", allow_duplicate=True),
    Output("ia-sample-json-input", "value"),
    Output("ia-sample-tree-store", "data", allow_duplicate=True),
    Output("ia-sample-tree-slot", "children", allow_duplicate=True),
    Input("ia-selected-api-store", "data"),
    prevent_initial_call=True,
)
def cb_reset_target_editor_on_api_change(detail: Mapping[str, Any] | None) -> tuple[Any, ...]:
    """Đặt lại biểu mẫu bảng đích và cây JSON mẫu mỗi khi đổi Inbound API đang chọn."""
    targets = list((detail or {}).get("targets") or []) if isinstance(detail, Mapping) else []
    return (
        None,
        len(targets) + 1,
        "",
        None,
        "$",
        WriteAction.UPSERT.value,
        "",
        "",
        "",
        "",
        "",
        "Thêm bảng đích",
        "",
        None,
        render_sample_field_tree(None),
    )


@callback(
    Output("ia-targets-list-slot", "children"),
    Input("ia-targets-store", "data"),
    Input("ia-selected-api-store", "data"),
    State("ia-meta-store", "data"),
    State("ia-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_render_targets_list(
    targets: Sequence[Mapping[str, Any]] | None,
    detail: Mapping[str, Any] | None,
    meta: Mapping[str, Any] | None,
    perms: Mapping[str, Any] | None,
) -> Any:
    can_edit = bool((perms or {}).get("can_edit", False))
    flags = compute_api_lock_flags(detail, can_edit=can_edit)
    return render_targets_list(
        list(targets or []),
        dataset_map=_dataset_map_from_meta(meta),
        disabled=flags["form_locked"],
    )


# ---------------------------------------------------------------------------
# Blueprint Installer Modal & Global Refresh
# ---------------------------------------------------------------------------


@callback(
    Output("ia-blueprint-modal", "opened"),
    Output("ia-bp-feedback", "children"),
    Output("ia-meta-store", "data", allow_duplicate=True),
    Output("ia-t-dataset-id", "data", allow_duplicate=True),
    Output("ia-r-ref-dataset", "data", allow_duplicate=True),
    Output("ia-r-lookup-type", "data", allow_duplicate=True),
    Output("ia-apis-grid-store", "data", allow_duplicate=True),
    Output("ia-dr-api-select", "data", allow_duplicate=True),
    Output("ia-dr-api-select", "value", allow_duplicate=True),
    Output("ia-log-filter-api", "data", allow_duplicate=True),
    Output("ia-selected-api-store", "data", allow_duplicate=True),
    Output("ia-detail-status-slot", "children", allow_duplicate=True),
    Output("ia-rules-store", "data", allow_duplicate=True),
    Output("ia-rule-records-path", "value", allow_duplicate=True),
    Output("ia-targets-store", "data", allow_duplicate=True),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    *[
        Output(fid, "checked" if fid in _API_SWITCH_FIELD_IDS else "value", allow_duplicate=True)
        for fid in _API_FORM_FIELD_IDS
    ],
    Input("ia-btn-open-blueprint", "n_clicks"),
    Input("ia-btn-close-blueprint", "n_clicks"),
    Input("ia-btn-confirm-blueprint", "n_clicks"),
    State("ia-bp-select-group", "value"),
    State("ia-bp-activate-switch", "checked"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_blueprint_modal_actions(
    open_clicks: int | None,
    close_clicks: int | None,
    confirm_clicks: int | None,
    selected_bps: list[str] | None,
    activate_apis: bool | None,
    nonce: int | None,
) -> tuple[Any, ...]:
    total_out = 17 + len(_API_FORM_FIELD_IDS)
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return (no_update,) * total_out

    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))

    if trig == "ia-btn-close-blueprint" and close_clicks:
        arr: list[Any] = [no_update] * total_out
        arr[0] = False
        arr[1] = None
        return tuple(arr)

    if trig == "ia-btn-open-blueprint" and open_clicks:
        if not can_edit:
            arr = [no_update] * total_out
            arr[16] = [toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được cài bộ mẫu Blueprint.")]
            return tuple(arr)
        arr = [no_update] * total_out
        arr[0] = True
        arr[1] = None
        return tuple(arr)

    if trig == "ia-btn-confirm-blueprint" and confirm_clicks:
        if not can_edit:
            arr = [no_update] * total_out
            arr[16] = [toast_error("Chỉ Quản trị viên hoặc Chủ mẫu mới được cài bộ mẫu Blueprint.")]
            return tuple(arr)
        codes = list(selected_bps or [])
        if not codes:
            arr = [no_update] * total_out
            arr[1] = alert_box(message="Vui lòng chọn ít nhất một bộ mẫu (O2C hoặc P2P).", tone="warn")
            return tuple(arr)

        res = install_inbound_blueprints(ctx, codes, activate_apis=bool(activate_apis))
        if not res.ok or not isinstance(res.data, Mapping):
            msg = _format_service_error(res, "Không thể cài đặt bộ mẫu Blueprint.")
            arr = [no_update] * total_out
            arr[1] = alert_box(message=msg, tone="crit")
            arr[16] = [toast_error(msg)]
            return tuple(arr)

        counts = res.data.get("counts") or {}
        meta_res = list_inbound_studio_metadata(ctx)
        meta_data = (
            dict(meta_res.data)
            if meta_res.ok and isinstance(meta_res.data, Mapping)
            else {"datasets": [], "lookup_types": []}
        )
        apis_res = list_inbound_apis(ctx)
        apis_raw = list(apis_res.data or []) if apis_res.ok and isinstance(apis_res.data, list) else []
        first_id: int | None = int(apis_raw[0]["id"]) if apis_raw else None
        first_detail = _blank_api_detail()
        if first_id is not None:
            fd_res = get_inbound_api(ctx, first_id)
            if fd_res.ok and isinstance(fd_res.data, Mapping):
                first_detail = _strip_api_secrets(fd_res.data) or _blank_api_detail()
        first_rules = _normalize_rules_dict(first_detail.get("validation_rules"))
        summary_msg = (
            f"Đã cài {', '.join(codes)}: tạo mới {int(counts.get('datasets_created') or 0)} Dataset, "
            f"{int(counts.get('apis_created') or 0)} API và {int(counts.get('lookups_created') or 0)} danh mục."
        )
        return (
            False,
            None,
            meta_data,
            _build_dataset_options(meta_data),
            _build_dataset_code_options(meta_data),
            _build_lookup_options(meta_data),
            {"rows": _normalize_api_grid_rows(apis_raw), "can_edit": can_edit, "selected_id": first_id},
            _build_api_select_options(apis_raw, include_all=False),
            str(first_id) if first_id is not None else None,
            _build_api_select_options(apis_raw, include_all=True),
            first_detail,
            _render_detail_status_header(first_detail),
            first_rules,
            first_rules["records_path"],
            list(first_detail.get("targets") or []),
            int(nonce or 0) + 1,
            [toast_success(summary_msg, title="Cài bộ mẫu thành công")],
            *_extract_api_form_values(first_detail),
        )

    return (no_update,) * total_out


@callback(
    Output("ia-meta-store", "data", allow_duplicate=True),
    Output("ia-t-dataset-id", "data", allow_duplicate=True),
    Output("ia-r-ref-dataset", "data", allow_duplicate=True),
    Output("ia-r-lookup-type", "data", allow_duplicate=True),
    Output("ia-apis-grid-store", "data", allow_duplicate=True),
    Output("ia-dr-api-select", "data", allow_duplicate=True),
    Output("ia-log-filter-api", "data", allow_duplicate=True),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Input("ia-btn-refresh", "n_clicks"),
    State("ia-selected-api-store", "data"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_global_refresh(
    n_clicks: int | None,
    selected_detail: Mapping[str, Any] | None,
    nonce: int | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 8
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 8
    can_edit = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER"))

    meta_res = list_inbound_studio_metadata(ctx)
    meta_data = (
        dict(meta_res.data)
        if meta_res.ok and isinstance(meta_res.data, Mapping)
        else {"datasets": [], "lookup_types": []}
    )
    apis_res = list_inbound_apis(ctx)
    apis_raw = list(apis_res.data or []) if apis_res.ok and isinstance(apis_res.data, list) else []
    sel_id = selected_detail.get("id") if isinstance(selected_detail, Mapping) else None
    return (
        meta_data,
        _build_dataset_options(meta_data),
        _build_dataset_code_options(meta_data),
        _build_lookup_options(meta_data),
        {"rows": _normalize_api_grid_rows(apis_raw), "can_edit": can_edit, "selected_id": sel_id},
        _build_api_select_options(apis_raw, include_all=False),
        _build_api_select_options(apis_raw, include_all=True),
        int(nonce or 0) + 1,
    )


# ---------------------------------------------------------------------------
# Tab 2 Callbacks: Dry-Run Simulator & Live FastAPI Send (Admin only)
# ---------------------------------------------------------------------------


@callback(
    Output("ia-dr-preset-select", "data"),
    Output("ia-dr-preset-select", "value"),
    Output("ia-dr-method-select", "value", allow_duplicate=True),
    Output("ia-dr-payload-input", "value", allow_duplicate=True),
    Input("ia-dr-api-select", "value"),
    prevent_initial_call=True,
)
def cb_dr_select_api(api_id_raw: str | int | None) -> tuple[Any, Any, Any, Any]:
    if not api_id_raw:
        return [], None, "POST", "{}"
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update, no_update
    res = get_inbound_api(ctx, _int_or_default(api_id_raw, 0))
    api_code = str(res.data.get("code") or "") if res.ok and isinstance(res.data, Mapping) else ""
    return _preset_select_options(api_code)


@callback(
    Output("ia-btn-send-live", "disabled"),
    Input("ia-dr-api-select", "value"),
    Input("ia-refresh-nonce", "data"),
    State("ia-perms-store", "data"),
    prevent_initial_call=True,
)
def cb_sync_live_send_btn_state(
    api_id_raw: str | int | None,
    _nonce: int | None,
    perms: Mapping[str, Any] | None,
) -> Any:
    if not bool((perms or {}).get("is_admin", False)):
        return no_update
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        return no_update
    if not api_id_raw:
        return True
    res = get_inbound_api(ctx, _int_or_default(api_id_raw, 0))
    if not res.ok or not isinstance(res.data, Mapping):
        return True
    return not bool(res.data.get("is_active", False))


@callback(
    Output("ia-dr-method-select", "value", allow_duplicate=True),
    Output("ia-dr-payload-input", "value", allow_duplicate=True),
    Input("ia-dr-preset-select", "value"),
    State("ia-dr-api-select", "value"),
    prevent_initial_call=True,
)
def cb_dr_select_preset(
    preset_key: str | None,
    api_id_raw: str | int | None,
) -> tuple[Any, Any]:
    if not preset_key:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update
    api_code = ""
    if api_id_raw:
        res = get_inbound_api(ctx, _int_or_default(api_id_raw, 0))
        if res.ok and isinstance(res.data, Mapping):
            api_code = str(res.data.get("code") or "")
    presets = get_sample_payloads_for_api(api_code)
    chosen = next((p for p in presets if str(p.get("key")) == str(preset_key)), None)
    if chosen is None:
        return no_update, no_update
    return (
        str(chosen.get("http_method") or "POST"),
        json.dumps(chosen.get("payload") or {}, ensure_ascii=False, indent=2),
    )


@callback(
    Output("ia-dr-result-slot", "children"),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-run-dryrun", "n_clicks"),
    State("ia-dr-api-select", "value"),
    State("ia-dr-method-select", "value"),
    State("ia-dr-payload-input", "value"),
    prevent_initial_call=True,
)
def cb_run_dryrun(
    n_clicks: int | None,
    api_id_raw: str | int | None,
    http_method: str | None,
    raw_payload: str | None,
) -> tuple[Any, Any]:
    if not n_clicks:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"):
        return no_update, [toast_error("Bạn không có quyền chạy thử Dry-Run.")]
    if not api_id_raw:
        return no_update, [toast_warning("Vui lòng chọn Inbound API cần chạy thử.")]

    try:
        parsed = parse_json_safe(str(raw_payload or ""))
    except ValueError as exc:
        err_msg = _clean_msg(exc, "Nội dung JSON không hợp lệ.")
        return alert_box(message=err_msg, tone="crit"), [toast_error(err_msg)]

    res = dry_run_inbound_api(
        ctx,
        _int_or_default(api_id_raw, 0),
        parsed,
        http_method=str(http_method or "POST"),
    )
    if not res.ok or not isinstance(res.data, Mapping):
        err_msg = _format_service_error(res, "Không thể chạy thử Dry-Run.")
        return alert_box(message=err_msg, tone="crit"), [toast_error(err_msg)]

    valid = bool(res.data.get("valid", False))
    toast = (
        toast_success("Dry-Run hợp lệ (HTTP 200). Không có dữ liệu nào bị ghi vào CSDL.", title="Dry-Run 200")
        if valid
        else toast_warning(
            f"Dry-Run phát hiện {len(res.data.get('validation_errors') or [])} lỗi dữ liệu (HTTP 422).",
            title="Dry-Run 422",
        )
    )
    return render_dry_run_result_panel(res.data), [toast]


@callback(
    Output("ia-dr-result-slot", "children", allow_duplicate=True),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-send-live", "n_clicks"),
    State("ia-dr-api-select", "value"),
    State("ia-dr-method-select", "value"),
    State("ia-dr-payload-input", "value"),
    State("ia-dr-idem-key", "value"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_send_live_fastapi(
    n_clicks: int | None,
    api_id_raw: str | int | None,
    http_method: str | None,
    raw_payload: str | None,
    idem_key: str | None,
    nonce: int | None,
) -> tuple[Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update
    if not is_admin(ctx):
        return no_update, no_update, [toast_error("Chỉ Quản trị viên (ADMIN) mới được gửi thật qua FastAPI.")]
    if not api_id_raw:
        return no_update, no_update, [toast_warning("Vui lòng chọn Inbound API cần gửi thử.")]

    try:
        parsed = parse_json_safe(str(raw_payload or ""))
    except ValueError as exc:
        err_msg = _clean_msg(exc, "Nội dung JSON không hợp lệ.")
        return alert_box(message=err_msg, tone="crit"), no_update, [toast_error(err_msg)]

    res = send_live_inbound_api_test(
        ctx,
        _int_or_default(api_id_raw, 0),
        parsed,
        http_method=str(http_method or "POST"),
        idempotency_key=str(idem_key or "").strip() or None,
    )
    if not res.ok or not isinstance(res.data, Mapping):
        err_msg = _format_service_error(res, "Không thể gửi yêu cầu tới FastAPI nội bộ.")
        return alert_box(message=err_msg, tone="crit"), no_update, [toast_error(err_msg)]

    http_st = int(res.data.get("http_status") or 0)
    toast = (
        toast_success(f"Đã gửi thành công tới FastAPI (HTTP {http_st}).", title="Gửi thật FastAPI")
        if 200 <= http_st < 300
        else toast_warning(f"FastAPI trả về HTTP {http_st}.", title="Phản hồi FastAPI")
    )
    return (
        render_dry_run_result_panel(None, live_result=res.data),
        int(nonce or 0) + 1,
        [toast],
    )


# ---------------------------------------------------------------------------
# Tab 3 Callbacks: Nhật ký, Lọc, Chi tiết, Replay & Xóa log cũ (Admin)
# ---------------------------------------------------------------------------


@callback(
    Output("ia-log-filter-api", "value"),
    Output("ia-log-filter-status", "value"),
    Output("ia-log-filter-from", "value"),
    Output("ia-log-filter-to", "value"),
    Input("ia-btn-log-clear", "n_clicks"),
    prevent_initial_call=True,
)
def cb_clear_log_filters(n_clicks: int | None) -> tuple[Any, Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update, no_update
    return "", "", "", ""


@callback(
    Output("ia-logs-grid-store", "data"),
    Output("ia-selected-log-id-store", "data", allow_duplicate=True),
    Input("ia-btn-log-apply", "n_clicks"),
    Input("ia-btn-log-clear", "n_clicks"),
    Input("ia-refresh-nonce", "data"),
    State("ia-log-filter-api", "value"),
    State("ia-log-filter-status", "value"),
    State("ia-log-filter-from", "value"),
    State("ia-log-filter-to", "value"),
    State("ia-selected-log-id-store", "data"),
    prevent_initial_call=True,
)
def cb_load_logs_grid(
    _apply_clicks: int | None,
    _clear_clicks: int | None,
    _nonce: int | None,
    api_id_raw: str | None,
    status_raw: str | None,
    date_from: str | None,
    date_to: str | None,
    selected_log_id: int | None,
) -> tuple[Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update

    is_clear = dash_ctx.triggered_id == "ia-btn-log-clear"
    eff_api_id: int | None = None
    if not is_clear and api_id_raw and str(api_id_raw).strip().isdigit():
        eff_api_id = int(str(api_id_raw).strip())
    eff_status = None if is_clear else (str(status_raw or "").strip() or None)
    from_dt = None if is_clear else _parse_vn_date_bound(date_from, end_of_day=False)
    to_dt = None if is_clear else _parse_vn_date_bound(date_to, end_of_day=True)

    res = list_inbound_logs(
        ctx,
        api_id=eff_api_id,
        status=eff_status,
        from_dt=from_dt,
        to_dt=to_dt,
        limit=200,
    )
    if not res.ok:
        return no_update, no_update

    rows = _normalize_log_grid_rows(res.data if isinstance(res.data, list) else [])
    row_ids = [r["id"] for r in rows]
    next_sel = selected_log_id if selected_log_id in row_ids else (row_ids[0] if row_ids else None)
    sel_out: Any = no_update if next_sel == selected_log_id else next_sel
    return {"rows": rows, "selected_id": next_sel}, sel_out


@callback(
    Output("ia-selected-log-id-store", "data", allow_duplicate=True),
    Input("ia-log-row-action-trigger", "data"),
    State("ia-selected-log-id-store", "data"),
    prevent_initial_call=True,
)
def cb_log_row_select(
    trigger: Mapping[str, Any] | None,
    current_id: int | None,
) -> Any:
    if not isinstance(trigger, Mapping):
        return no_update
    raw_id = trigger.get("id")
    if raw_id is None or raw_id == "":
        return no_update
    try:
        log_id = int(raw_id)
    except (TypeError, ValueError):
        return no_update
    if log_id == current_id:
        return no_update
    return log_id


@callback(
    Output("ia-log-detail-slot", "children"),
    Output("ia-btn-replay-log", "disabled"),
    Input("ia-selected-log-id-store", "data"),
    Input("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_load_log_detail(
    selected_log_id: int | None,
    _nonce: int | None,
) -> tuple[Any, Any]:
    if selected_log_id is None:
        return render_log_detail_panel(None), True
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update

    can_operate = bool(has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"))
    res = get_inbound_log_detail(ctx, int(selected_log_id))
    if not res.ok or not isinstance(res.data, Mapping):
        return alert_box(message=_format_service_error(res, "Không tải được chi tiết nhật ký."), tone="crit"), True
    return (
        render_log_detail_panel(res.data),
        not _can_replay_log_detail(res.data, can_operate=can_operate),
    )


@callback(
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ia-btn-replay-log", "n_clicks"),
    State("ia-selected-log-id-store", "data"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_replay_log(
    n_clicks: int | None,
    selected_log_id: int | None,
    nonce: int | None,
) -> tuple[Any, Any]:
    if not n_clicks or selected_log_id is None:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR"):
        return no_update, [toast_error("Bạn không có quyền phát lại bản ghi nhật ký.")]

    res = replay_inbound_log(ctx, int(selected_log_id), process_now=True)
    if not res.ok or not isinstance(res.data, Mapping):
        return no_update, [toast_error(_format_service_error(res, "Không thể phát lại bản ghi."))]

    proc = res.data.get("processed")
    proc_status = str(proc.get("status") or "") if isinstance(proc, Mapping) else str(res.data.get("status") or "")
    return (
        int(nonce or 0) + 1,
        [toast_success(f"Đã phát lại bản ghi #{selected_log_id} (trạng thái: {proc_status or 'ACCEPTED'}).", title="Phát lại thành công")],
    )


@callback(
    Output("ia-purge-logs-modal", "opened"),
    Output("ia-purge-feedback", "children"),
    Output("ia-refresh-nonce", "data", allow_duplicate=True),
    Output("ia-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("ia-purge-api-select", "data"),
    Input("ia-btn-open-purge", "n_clicks"),
    Input("ia-btn-cancel-purge", "n_clicks"),
    Input("ia-btn-confirm-purge", "n_clicks"),
    State("ia-purge-api-select", "value"),
    State("ia-purge-days", "value"),
    State("ia-refresh-nonce", "data"),
    prevent_initial_call=True,
)
def cb_purge_logs_modal(
    open_clicks: int | None,
    cancel_clicks: int | None,
    confirm_clicks: int | None,
    purge_api_raw: str | None,
    days_val: Any,
    nonce: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    trig = dash_ctx.triggered_id
    ctx = get_current_ctx()
    if ctx is None or not trig:
        return no_update, no_update, no_update, no_update, no_update

    if trig == "ia-btn-cancel-purge" and cancel_clicks:
        return False, None, no_update, no_update, no_update

    if trig == "ia-btn-open-purge" and open_clicks:
        if not is_admin(ctx):
            return no_update, no_update, no_update, [toast_error("Chỉ Quản trị viên mới được xóa nhật ký cũ.")], no_update
        apis_res = list_inbound_apis(ctx)
        apis_raw = list(apis_res.data or []) if apis_res.ok and isinstance(apis_res.data, list) else []
        purge_opts = _build_api_select_options(apis_raw, include_all=True)
        return True, None, no_update, no_update, purge_opts

    if trig == "ia-btn-confirm-purge" and confirm_clicks:
        if not is_admin(ctx):
            return False, None, no_update, [toast_error("Chỉ Quản trị viên mới được xóa nhật ký cũ.")], no_update
        days_int = max(0, min(3650, _int_or_default(days_val, 30)))
        before_dt = utc_now_naive() - timedelta(days=days_int)
        api_id: int | None = None
        if purge_api_raw and str(purge_api_raw).strip().isdigit():
            api_id = int(str(purge_api_raw).strip())

        res = purge_inbound_logs(ctx, api_id=api_id, before_dt=before_dt)
        if not res.ok or not isinstance(res.data, Mapping):
            err_msg = _format_service_error(res, "Không thể xóa nhật ký cũ.")
            return True, alert_box(message=err_msg, tone="crit"), no_update, [toast_error(err_msg)], no_update

        del_cnt = int(res.data.get("deleted_count") or 0)
        rm_files = int(res.data.get("removed_files") or 0)
        return (
            False,
            None,
            int(nonce or 0) + 1,
            [toast_success(f"Đã xóa {del_cnt} bản ghi nhật ký ({rm_files} tệp payload tạm).", title="Đã xóa log cũ")],
            no_update,
        )

    return no_update, no_update, no_update, no_update, no_update
