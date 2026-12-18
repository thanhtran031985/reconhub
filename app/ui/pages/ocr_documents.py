"""Trang OCR Chứng từ (/ocr-documents) — OCR Document Studio đa chứng từ (Task 128).

Giao diện 3 Tab chuẩn Fluent Compact + Master–Detail:
1. Quét & Duyệt chứng từ: upload lô tệp (XML/PDF/Ảnh/Excel/DOCX), lọc & chọn trên bảng
   Tabulator, duyệt Side-by-Side (tệp gốc có zoom bên trái, form Header động + bảng
   Line Items editable đồng bộ 0ms bên phải), xuất Excel, đẩy sang Dataset và xóa file gốc chủ động.
2. Loại chứng từ & Quy tắc đối tác: cấu hình schema Header/Line, quy tắc hậu kiểm Decimal,
   khối mở rộng Ollama Local (Task 129), xem trước Prompt và bảng Partner Hints.
3. Cấu hình Multi-LLM Provider: quản trị API Key mã hóa Fernet, kiểm tra Ping kết nối.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import parse_qs

import dash
import dash_mantine_components as dmc
from dash import (
    ALL,
    ClientsideFunction,
    Input,
    Output,
    State,
    callback,
    clientside_callback,
    dcc,
    html,
    no_update,
)
from dash import ctx as dash_ctx
from dash_iconify import DashIconify
from pydantic import ValidationError

from app.core.config import build_public_url, get_settings
from app.core.session import get_current_ctx
from app.engine.ollama_client import DEFAULT_OLLAMA_BASE_URL
from app.schemas.approval import (
    ApprovalActionDTO,
    ApprovalAdminReassignDTO,
    ApprovalBulkApproveDTO,
    ApprovalDelegationSaveDTO,
)
from app.schemas.ocr import (
    ALLOWED_OCR_EXTENSIONS,
    MAX_FALLBACK_MODELS,
    OcrDocReviewUpdateDTO,
    OcrDocTypeCreateDTO,
    OcrDocTypeUpdateDTO,
    OcrFieldSpec,
    OcrIngestChannelCreateDTO,
    OcrIngestChannelUpdateDTO,
    OcrLineDTO,
    OcrPartnerHintDTO,
    OcrProviderCreateDTO,
    OcrProviderUpdateDTO,
    OcrValidationRules,
    OllamaExtensionConfig,
    normalize_fallback_models,
)
from app.services.approval_workflow import (
    act_on_approval_step,
    admin_reassign_step_task,
    bulk_approve_entities,
    get_delegation_form_options,
    get_entity_approval_timeline,
    get_rule_builder_catalog,
    list_approval_delegations,
    list_pending_for_user,
    recall_submission,
    revoke_approval_delegation,
    save_approval_delegation,
    submit_for_approval,
)
from app.services.dataset import list_active_dataset_options
from app.services.ocr_ingest import (
    create_ocr_ingest_channel,
    delete_ocr_ingest_channel,
    get_ocr_ingest_channel,
    list_ocr_ingest_channels,
    rotate_ocr_channel_api_key,
    trigger_watch_folder_scan,
    update_ocr_ingest_channel,
)
from app.services.ocr_studio import (
    create_ocr_doc_type,
    create_ocr_partner_hint,
    create_ocr_provider,
    create_ocr_upload_batch,
    delete_ocr_doc_type,
    delete_ocr_partner_hint,
    delete_ocr_provider,
    get_ocr_doc_detail,
    get_ocr_queue_monitor,
    inspect_ollama_runtime,
    list_ocr_doc_types,
    list_ocr_docs,
    list_ocr_partner_hints,
    list_ocr_providers,
    ping_ocr_provider,
    preview_ocr_prompt,
    purge_ocr_doc_file,
    push_ocr_doc_to_dataset,
    reprocess_ocr_doc,
    unload_ollama_model,
    update_ocr_doc_review,
    update_ocr_doc_type,
    update_ocr_partner_hint,
    update_ocr_provider,
)
from app.services.perm import effective_menus, has_role, page_gate
from app.ui.components.approval_delegation_drawer import (
    default_delegation_window_vn,
    render_delegation_drawer,
    render_delegation_list,
    vn_datetime_local_to_utc_iso,
)
from app.ui.components.approval_flow_diagram import (
    render_approval_flow_tracker,
    render_approval_history_modal_content,
)
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import toast_error, toast_success, toast_warning
from app.ui.components.page_header import page_header

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/ocr-documents",
        name="OCR Chứng từ",
        title="OCR Chứng từ — ReconHub",
    )
except Exception:
    pass

MENU_CODE = "ocr_documents"

OCR_ACCEPT_EXTENSIONS = ".xml,.pdf,.jpg,.jpeg,.png,.tiff,.tif,.webp,.xlsx,.xls,.csv,.docx"

REVIEW_STATUS_OPTIONS: list[dict[str, str]] = [
    {"label": "Chờ quét", "value": "PENDING"},
    {"label": "Tự động khớp", "value": "AUTO_OK"},
    {"label": "Cần duyệt", "value": "NEEDS_REVIEW"},
    {"label": "Đã duyệt", "value": "APPROVED"},
    {"label": "Từ chối", "value": "REJECTED"},
    {"label": "Lỗi quét", "value": "FAILED"},
]

_APPROVAL_FILTER_VALUES: frozenset[str] = frozenset({"PENDING_MY_APPROVAL", "IN_PROGRESS", "SENT_BACK"})

_APPROVAL_STATE_BADGE_MAP: dict[str, tuple[str, str, str]] = {
    "IN_PROGRESS": ("Đang trình duyệt", "blue", "lucide:clock"),
    "SENT_BACK": ("Bị trả về sửa", "orange", "lucide:corner-up-left"),
    "APPROVED": ("Đã phê duyệt", "teal", "lucide:check-circle-2"),
    "REJECTED": ("Từ chối duyệt", "red", "lucide:x-circle"),
}


def _build_status_filter_options(pending_count: int = 0) -> list[dict[str, str]]:
    pending_label = f"Chờ tôi duyệt ({pending_count})" if pending_count > 0 else "Chờ tôi duyệt"
    return [
        {"label": pending_label, "value": "PENDING_MY_APPROVAL"},
        {"label": "Đang trình phê duyệt", "value": "IN_PROGRESS"},
        {"label": "Bị trả về sửa", "value": "SENT_BACK"},
        *REVIEW_STATUS_OPTIONS,
    ]


def _parse_doc_id_param(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = int(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_doc_id_from_search(search: str | None) -> int | None:
    if not search:
        return None
    qs = parse_qs(search.lstrip("?"))
    raw_vals = qs.get("doc_id")
    if not raw_vals:
        return None
    return _parse_doc_id_param(raw_vals[0])

SOURCE_CHANNEL_OPTIONS: list[dict[str, str]] = [
    {"label": "Web UI", "value": "WEB_UI"},
    {"label": "Watch Folder", "value": "WATCH_FOLDER"},
    {"label": "Web API", "value": "HTTP_API"},
]

INGEST_CHANNEL_TYPE_OPTIONS: list[dict[str, str]] = [
    {"label": "WATCH_FOLDER — Thư mục theo dõi trên máy chủ (Windows / Linux)", "value": "WATCH_FOLDER"},
    {"label": "HTTP_API — Cổng Web API nhận tệp (Bearer / X-API-Key)", "value": "HTTP_API"},
]

DEDUP_MODE_OPTIONS: list[dict[str, str]] = [
    {"label": "SHA256 — Chống trùng theo nội dung tệp", "value": "SHA256"},
    {"label": "EXTERNAL_REF — Chống trùng theo mã tham chiếu ngoài", "value": "EXTERNAL_REF"},
    {"label": "NONE — Không kiểm tra trùng lặp", "value": "NONE"},
]

ALLOWED_EXT_OPTIONS: list[dict[str, str]] = [
    {"label": ext.upper(), "value": ext} for ext in sorted(ALLOWED_OCR_EXTENSIONS)
]

_SOURCE_CHANNEL_BADGE_MAP: dict[str, tuple[str, str, str]] = {
    "WEB_UI": ("Web UI", "gray", "lucide:upload"),
    "WATCH_FOLDER": ("Watch Folder", "indigo", "lucide:folder-sync"),
    "HTTP_API": ("Web API", "cyan", "lucide:webhook"),
}

PROVIDER_TYPE_OPTIONS: list[dict[str, str]] = [
    {"label": "OFFLINE_RULE — Nội bộ (Rule + RapidOCR)", "value": "OFFLINE_RULE"},
    {"label": "OPENAI_COMPATIBLE — OpenAI / vLLM / Azure", "value": "OPENAI_COMPATIBLE"},
    {"label": "GEMINI — Google Gemini API", "value": "GEMINI"},
    {"label": "ANTHROPIC — Anthropic Claude API", "value": "ANTHROPIC"},
    {"label": "OLLAMA_LOCAL — Ollama nội bộ", "value": "OLLAMA_LOCAL"},
]

OLLAMA_STRATEGY_OPTIONS: list[dict[str, str]] = [
    {"label": "Đọc văn bản trước, Vision dự phòng", "value": "text_layout_primary"},
    {"label": "Ưu tiên đọc trực tiếp ảnh", "value": "vision_first"},
]

OLLAMA_KEEP_ALIVE_OPTIONS: list[dict[str, str]] = [
    {"label": "5 phút", "value": "5m"},
    {"label": "10 phút", "value": "10m"},
    {"label": "30 phút", "value": "30m"},
    {"label": "Giải phóng ngay", "value": "0"},
    {"label": "Giữ cố định trong RAM", "value": "-1"},
]

EXEC_MODE_OPTIONS: list[dict[str, str]] = [
    {"label": "TEXT_ONLY — Văn bản chuẩn hóa", "value": "TEXT_ONLY"},
    {"label": "VISION — Đọc trực tiếp ảnh trang", "value": "VISION"},
]

THINKING_LEVEL_OPTIONS: list[dict[str, str]] = [
    {"label": "Auto — Tự động theo model", "value": "auto"},
    {"label": "Off — Tắt suy luận", "value": "off"},
    {"label": "Low — Suy luận nhẹ", "value": "low"},
    {"label": "Medium — Suy luận cân bằng", "value": "medium"},
    {"label": "High — Suy luận sâu", "value": "high"},
]

_STATUS_BADGE_MAP: dict[str, tuple[str, str, str]] = {
    "AUTO_OK": ("Tự động khớp", "teal", "lucide:check-circle-2"),
    "APPROVED": ("Đã duyệt", "teal", "lucide:badge-check"),
    "NEEDS_REVIEW": ("Cần duyệt", "orange", "lucide:alert-triangle"),
    "PENDING": ("Chờ quét", "blue", "lucide:clock"),
    "REJECTED": ("Từ chối", "red", "lucide:x-circle"),
    "FAILED": ("Lỗi quét", "red", "lucide:alert-octagon"),
}


# ---------------------------------------------------------------------------
# Helpers trình bày & chuẩn hóa
# ---------------------------------------------------------------------------


def _clean_msg(text: str) -> str:
    return text.replace("!", ".").strip()


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:3]:
        loc = ".".join(str(x) for x in err.get("loc", []))
        msg = _clean_msg(str(err.get("msg") or "Dữ liệu không hợp lệ").replace("Value error, ", ""))
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) if parts else "Dữ liệu nhập chưa hợp lệ."


def _inline_switch(switch_el: Any) -> html.Div:
    return html.Div(className="rh-inline-switch-cell", children=[switch_el])


def _status_badge(status: str) -> dmc.Badge:
    label, color, icon = _STATUS_BADGE_MAP.get(
        str(status or "PENDING").upper(),
        (str(status or "PENDING"), "gray", "lucide:help-circle"),
    )
    return dmc.Badge(
        label,
        color=color,
        variant="light",
        size="sm",
        leftSection=DashIconify(icon=icon, width=13),
    )


def _decode_upload_contents(
    contents: str | list[str] | None,
    filenames: str | list[str] | None,
) -> list[tuple[str, bytes]]:
    if not contents or not filenames:
        return []
    c_list = contents if isinstance(contents, list) else [contents]
    f_list = filenames if isinstance(filenames, list) else [filenames]
    out: list[tuple[str, bytes]] = []
    for fname, raw_b64 in zip(f_list, c_list, strict=False):
        if not raw_b64 or "," not in raw_b64:
            continue
        _, encoded = raw_b64.split(",", 1)
        out.append((str(fname), base64.b64decode(encoded)))
    return out


def _format_vn_datetime(iso_val: str | None) -> str:
    """Chuyển chuỗi thời gian UTC naive ISO sang giờ Việt Nam (DD/MM/YYYY HH:mm)."""
    if not iso_val:
        return "—"
    raw = str(iso_val).strip()
    if not raw:
        return "—"
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt_vn = dt + timedelta(hours=7)
        else:
            dt_vn = dt.astimezone().replace(tzinfo=None)
        return dt_vn.strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return raw[:16]


def _parse_checked_doc_ids(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    seen: set[int] = set()
    for item in raw:
        try:
            val = int(item)
        except (TypeError, ValueError):
            continue
        if val > 0 and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def _load_delegation_dropdown_options(ctx: Any) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Tải danh sách người dùng và quy trình phục vụ Drawer Ủy quyền qua service dùng chung."""
    res = get_delegation_form_options(ctx)
    if not res.ok or not isinstance(res.data, dict):
        return [], []
    user_options = [
        {"value": str(item["value"]), "label": str(item["label"])}
        for item in (res.data.get("users") or [])
        if isinstance(item, dict) and item.get("value") is not None
    ]
    policy_options = [
        {"value": str(item["value"]), "label": str(item["label"])}
        for item in (res.data.get("policies") or [])
        if isinstance(item, dict) and item.get("value") is not None
    ]
    return user_options, policy_options


def _normalize_doc_row(doc: dict[str, Any]) -> dict[str, Any]:
    header = doc.get("header") or {}
    approval_state = str(doc.get("approval_state") or "NONE").upper()
    created_vn = _format_vn_datetime(doc.get("created_at"))
    approval_label = ""
    if approval_state == "IN_PROGRESS":
        approval_label = "Đang trình duyệt"
    elif approval_state == "SENT_BACK":
        approval_label = "Bị trả về sửa"
    created_display = f"{created_vn} · {approval_label}" if approval_label else created_vn
    return {
        "id": doc["id"],
        "file_name": doc.get("file_name") or "",
        "doc_type_code": doc.get("doc_type_code") or "INVOICE",
        "source_kind": doc.get("source_kind") or "",
        "source_channel": doc.get("source_channel") or "WEB_UI",
        "channel_code": doc.get("channel_code") or "",
        "external_ref_id": doc.get("external_ref_id") or "",
        "review_status": doc.get("review_status") or "PENDING",
        "approval_state": approval_state,
        "approval_state_label": approval_label,
        "is_processing": bool(doc.get("is_processing")),
        "created_at": doc.get("created_at") or "",
        "created_at_vn": created_display,
        "confidence_score": doc.get("confidence_score"),
        "doc_no": str(header.get("doc_no") or ""),
        "is_purged": bool(doc.get("is_purged")),
    }


def _render_doc_preview(doc: dict[str, Any], *, fullscreen: bool = False) -> Any:
    if doc.get("is_purged"):
        purged_at = str(doc.get("purged_at") or "—")
        purged_by = str(doc.get("purged_by") or "—")
        return dmc.Alert(
            f"Dữ liệu chứng từ gốc đã xóa lúc {purged_at} bởi {purged_by}. Dữ liệu trích xuất JSON và các dòng hàng hóa vẫn được lưu giữ.",
            title="Tệp chứng từ gốc đã xóa",
            color="orange",
            icon=DashIconify(icon="lucide:trash-2", width=18),
            w="100%",
        )

    doc_id = doc["id"]
    source_kind = str(doc.get("source_kind") or "").upper()
    file_ext = str(doc.get("file_ext") or "").lower()
    raw_ocr = doc.get("raw_ocr") or {}
    raw_text = str(raw_ocr.get("raw_text") or "")

    if source_kind == "IMAGE" or file_ext in {".jpg", ".jpeg", ".png", ".tiff", ".tif", ".webp"}:
        return html.Img(
            id="ocr-preview-image-full" if fullscreen else "ocr-preview-image",
            src=f"/download/ocr-doc/{doc_id}",
            alt=str(doc.get("file_name") or "Chứng từ"),
            className="ocr-preview-img-full" if fullscreen else "ocr-preview-img",
        )
    if source_kind in {"PDF_TEXT", "PDF_SCAN"} or file_ext == ".pdf":
        return html.Iframe(
            src=f"/download/ocr-doc/{doc_id}",
            title=str(doc.get("file_name") or "Tệp PDF"),
            className="ocr-preview-frame-full" if fullscreen else "ocr-preview-frame",
        )

    preview_text = raw_text.strip() or "Chưa có nội dung văn bản trích xuất cho tệp này."
    return html.Pre(
        preview_text,
        className="rh-code ocr-code-block-full" if fullscreen else "rh-code ocr-code-block",
    )


def _render_validation_alert(doc: dict[str, Any]) -> Any:
    val = doc.get("validation") or {}
    errors = list(val.get("errors") or [])
    warnings = list(val.get("warnings") or [])
    err_msg = doc.get("error_message")
    if err_msg:
        errors = [str(err_msg), *errors]

    if errors:
        return dmc.Alert(
            dmc.Stack(
                [dmc.Text(_clean_msg(str(e)), size="xs") for e in errors[:6]],
                gap=2,
            ),
            title="Phát hiện sai lệch hậu kiểm Decimal",
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
    if warnings:
        return dmc.Alert(
            dmc.Stack(
                [dmc.Text(_clean_msg(str(w)), size="xs") for w in warnings[:6]],
                gap=2,
            ),
            title="Cảnh báo hậu kiểm cần rà soát",
            color="orange",
            icon=DashIconify(icon="lucide:alert-triangle", width=16),
            p="xs",
        )
    return dmc.Group(
        [
            dmc.Badge(
                "Khớp toán học",
                color="teal",
                variant="light",
                size="sm",
                leftSection=DashIconify(icon="lucide:check-circle-2", width=13),
            ),
            dmc.Text("Hậu kiểm số học Decimal đạt yêu cầu.", size="xs", c="dimmed"),
        ],
        gap="xs",
    )


def _render_header_form_fields(doc: dict[str, Any], *, locked: bool = False) -> list[Any]:
    header: dict[str, Any] = doc.get("header") or {}
    dt_schema = doc.get("doc_type_schema") or {}
    schema_fields: list[dict[str, Any]] = list(dt_schema.get("header_schema") or [])
    seen: set[str] = set()
    inputs: list[Any] = []

    for f in schema_fields:
        fname = str(f.get("name") or "").strip()
        if not fname:
            continue
        seen.add(fname)
        label = str(f.get("label") or fname)
        raw_val = header.get(fname)
        val_str = "" if raw_val is None else str(raw_val)
        is_mono = str(f.get("data_type") or "") in {"decimal", "integer", "date"} or "code" in fname or "no" in fname
        inputs.append(
            dmc.TextInput(
                id={"type": "ocr-hdr-input", "field": fname},
                label=label,
                value=val_str,
                size="xs",
                withAsterisk=bool(f.get("required")),
                disabled=locked,
                readOnly=locked,
                className="ocr-mono-input" if is_mono else None,
            )
        )

    for k, v in header.items():
        if k in seen:
            continue
        inputs.append(
            dmc.TextInput(
                id={"type": "ocr-hdr-input", "field": str(k)},
                label=str(k),
                value="" if v is None else str(v),
                size="xs",
                disabled=locked,
                readOnly=locked,
            )
        )

    if not inputs:
        return [dmc.Text("Chưa có trường thông tin đầu trang.", size="xs", c="dimmed")]
    return inputs


def _render_doctype_list_cards(doc_types: list[dict[str, Any]], selected_id: int | None) -> list[Any]:
    if not doc_types:
        return [dmc.Text("Chưa có loại chứng từ.", size="xs", c="dimmed")]
    cards: list[Any] = []
    for dt in doc_types:
        is_active = selected_id is not None and int(dt["id"]) == int(selected_id)
        badges: list[Any] = [
            dmc.Badge(str(dt["code"]), size="xs", variant="light", color="blue"),
        ]
        if dt.get("is_system"):
            badges.append(dmc.Badge("Hệ thống", size="xs", variant="outline", color="gray"))
        if not dt.get("is_active", True):
            badges.append(dmc.Badge("Đã tắt", size="xs", variant="light", color="red"))
        cards.append(
            html.Button(
                id={"type": "ocr-dt-card", "id": int(dt["id"])},
                type="button",
                className="ocr-list-item is-active" if is_active else "ocr-list-item",
                children=[
                    dmc.Group(badges, gap="xs"),
                    dmc.Text(str(dt.get("name") or dt["code"]), size="xs", fw=600, lineClamp=1),
                ],
            )
        )
    return cards


def _render_provider_list_cards(providers: list[dict[str, Any]], selected_id: int | None) -> list[Any]:
    if not providers:
        return [
            dmc.Text(
                "Chưa cấu hình Provider ngoài. Hệ thống đang dùng chế độ Offline Rule + RapidOCR mặc định.",
                size="xs",
                c="dimmed",
            )
        ]
    cards: list[Any] = []
    for pv in providers:
        is_active = selected_id is not None and int(pv["id"]) == int(selected_id)
        badges: list[Any] = [
            dmc.Badge(str(pv["provider_type"]), size="xs", variant="light", color="blue"),
        ]
        if pv.get("is_default"):
            badges.append(dmc.Badge("Mặc định", size="xs", variant="light", color="teal"))
        if pv.get("enable_sql_reviewer"):
            badges.append(dmc.Badge("SQL Reviewer", size="xs", variant="light", color="violet"))
        fb_list = pv.get("fallback_models") or []
        if fb_list:
            badges.append(dmc.Badge(f"+{len(fb_list)} fallback", size="xs", variant="light", color="indigo"))
        if not pv.get("is_active", True):
            badges.append(dmc.Badge("Đã tắt", size="xs", variant="light", color="gray"))
        cards.append(
            html.Button(
                id={"type": "ocr-pv-card", "id": int(pv["id"])},
                type="button",
                className="ocr-list-item is-active" if is_active else "ocr-list-item",
                children=[
                    dmc.Group(badges, gap="xs"),
                    dmc.Text(f"{pv['code']} — {pv['name']}", size="xs", fw=600, lineClamp=1),
                    dmc.Text(str(pv.get("model_name") or "Mặc định"), size="xs", c="dimmed", lineClamp=1),
                ],
            )
        )
    return cards


# ---------------------------------------------------------------------------
# Builders từng Tab
# ---------------------------------------------------------------------------


def _build_scan_tab(
    doctype_options: list[dict[str, str]],
    provider_options: list[dict[str, str]],
    dataset_options: list[dict[str, str]],
    *,
    can_open_workflows: bool = False,
) -> html.Div:
    upload_dt_options = [{"label": "AUTO — Tự nhận diện", "value": "AUTO"}, *doctype_options]
    upload_pv_options = [{"label": "OFFLINE — Offline Rule + RapidOCR", "value": "OFFLINE"}, *provider_options]

    toolbar_children: list[Any] = [
        dcc.Upload(
            id="ocr-upload-files",
            multiple=True,
            accept=OCR_ACCEPT_EXTENSIONS,
            children=dmc.Button(
                "Tải tệp chứng từ",
                leftSection=DashIconify(icon="lucide:upload", width=15),
                size="xs",
            ),
        ),
        dmc.Select(
            id="ocr-upload-doctype",
            data=upload_dt_options,
            value="AUTO",
            size="xs",
            w=210,
            allowDeselect=False,
            **{"aria-label": "Loại chứng từ khi tải lên"},
        ),
        dmc.Select(
            id="ocr-upload-provider",
            data=upload_pv_options,
            value="OFFLINE",
            size="xs",
            w=240,
            allowDeselect=False,
            **{"aria-label": "Provider xử lý OCR"},
        ),
        html.Div(
            className="ocr-toolbar-switch",
            children=[
                dmc.Switch(
                    id="ocr-upload-bg-worker",
                    label="Chạy nền qua Worker",
                    size="xs",
                    checked=False,
                )
            ],
        ),
        dmc.Button(
            "Làm mới",
            id="ocr-btn-refresh",
            variant="default",
            size="xs",
            leftSection=DashIconify(icon="lucide:refresh-cw", width=14),
        ),
        dmc.Button(
            "Quy trình duyệt",
            id="ocr-btn-open-workflows",
            variant="light",
            color="indigo",
            size="xs",
            leftSection=DashIconify(icon="lucide:git-pull-request-arrow", width=14),
        ),
        dmc.Button(
            "Ủy quyền của tôi",
            id="ocr-btn-open-my-delegation",
            variant="default",
            size="xs",
            leftSection=DashIconify(icon="lucide:arrow-left-right", width=14),
        ),
    ]
    _ = can_open_workflows

    toolbar = html.Div(
        className="ocr-toolbar-card",
        children=toolbar_children,
    )

    queue_bar = html.Div(
        id="ocr-queue-status-bar",
        className="ocr-queue-bar",
    )

    filter_bar = html.Div(
        className="ocr-filter-bar",
        children=[
            dmc.TextInput(
                id="ocr-filter-search",
                placeholder="Tìm theo tên tệp hoặc số chứng từ...",
                size="xs",
                w=220,
                leftSection=DashIconify(icon="lucide:search", width=14),
            ),
            dmc.Select(
                id="ocr-filter-doctype",
                data=doctype_options,
                placeholder="Loại chứng từ",
                clearable=True,
                size="xs",
                w=165,
            ),
            dmc.Select(
                id="ocr-filter-status",
                data=_build_status_filter_options(0),
                placeholder="Trạng thái duyệt",
                clearable=True,
                size="xs",
                w=175,
            ),
            dmc.Button(
                "Chờ tôi duyệt (0)",
                id="ocr-pending-my-approval-badge",
                size="compact-xs",
                variant="light",
                color="gray",
                radius="xl",
                leftSection=DashIconify(icon="lucide:user-check", width=13),
            ),
            dmc.Button(
                "Duyệt hàng loạt",
                id="ocr-btn-bulk-approve-open",
                size="xs",
                variant="light",
                color="teal",
                leftSection=DashIconify(icon="lucide:layers", width=14),
            ),
            dmc.Select(
                id="ocr-filter-source-channel",
                data=SOURCE_CHANNEL_OPTIONS,
                placeholder="Kênh nguồn",
                clearable=True,
                size="xs",
                w=135,
            ),
            dmc.DateInput(
                id="ocr-filter-date-from",
                placeholder="Từ ngày",
                value="",
                valueFormat="YYYY-MM-DD",
                clearable=True,
                size="xs",
                w=130,
            ),
            dmc.DateInput(
                id="ocr-filter-date-to",
                placeholder="Đến ngày",
                value="",
                valueFormat="YYYY-MM-DD",
                clearable=True,
                size="xs",
                w=130,
            ),
            dmc.Button(
                "Xóa bộ lọc",
                id="ocr-btn-clear-filter",
                variant="subtle",
                size="xs",
                leftSection=DashIconify(icon="lucide:x", width=14),
            ),
        ],
    )

    master_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:files", width=15),
                            dmc.Text("Danh sách chứng từ", size="xs", fw=600),
                        ],
                        gap="xs",
                    ),
                    dmc.Badge("0", id="ocr-doc-count-badge", size="xs", variant="light", color="blue"),
                ],
            ),
            html.Div(id="ocr-doc-list-grid", className="ocr-tabulator-host"),
        ],
    )

    detail_empty = html.Div(
        id="ocr-doc-empty-state",
        className="ocr-pane-scroll",
        children=[
            empty_state(
                title="Chưa chọn chứng từ",
                description="Tải lên tệp chứng từ mới hoặc chọn một dòng ở danh sách bên trái để xem tệp gốc và duyệt dữ liệu trích xuất.",
                icon="lucide:scan-text",
            )
        ],
    )

    detail_panel = html.Div(
        id="ocr-doc-detail-panel",
        className="ocr-detail-panel ocr-hidden",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Group(
                        [
                            html.Div(id="ocr-doc-badges-bar"),
                            dmc.Tooltip(
                                label="Bấm để xem chi tiết từng bước xử lý và thời gian",
                                withArrow=True,
                                children=dmc.Button(
                                    "Tổng: —",
                                    id="ocr-btn-open-trace-modal",
                                    size="compact-xs",
                                    variant="light",
                                    color="cyan",
                                    radius="xl",
                                    leftSection=DashIconify(icon="lucide:timer", width=13),
                                ),
                            ),
                        ],
                        gap="xs",
                        wrap="wrap",
                        align="center",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Lưu nháp",
                                id="ocr-btn-save-doc",
                                size="xs",
                                variant="default",
                                leftSection=DashIconify(icon="lucide:save", width=14),
                            ),
                            dmc.Button(
                                "Duyệt",
                                id="ocr-btn-approve-doc",
                                size="xs",
                                color="teal",
                                leftSection=DashIconify(icon="lucide:check", width=14),
                            ),
                            dmc.Button(
                                "Từ chối",
                                id="ocr-btn-reject-doc",
                                size="xs",
                                color="red",
                                variant="light",
                                leftSection=DashIconify(icon="lucide:x", width=14),
                            ),
                            html.Div(
                                id="ocr-approval-action-bar",
                                className="ocr-hidden",
                                children=[
                                    dmc.Group(
                                        [
                                            html.Span("|", className="ocr-toolbar-sep", role="separator"),
                                            dmc.Button(
                                                "Trình phê duyệt",
                                                id="ocr-btn-approval-submit",
                                                size="xs",
                                                leftSection=DashIconify(icon="lucide:send", width=14),
                                                className="ocr-hidden",
                                            ),
                                            dmc.Button(
                                                "Thu hồi trình",
                                                id="ocr-btn-approval-recall",
                                                size="xs",
                                                variant="default",
                                                leftSection=DashIconify(icon="lucide:undo-2", width=14),
                                                className="ocr-hidden",
                                            ),
                                            dmc.Button(
                                                "Phê duyệt",
                                                id="ocr-btn-approval-approve",
                                                size="xs",
                                                color="teal",
                                                leftSection=DashIconify(icon="lucide:check-circle-2", width=14),
                                                className="ocr-hidden",
                                            ),
                                            dmc.Button(
                                                "Trả về sửa",
                                                id="ocr-btn-approval-sendback",
                                                size="xs",
                                                color="orange",
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:corner-up-left", width=14),
                                                className="ocr-hidden",
                                            ),
                                            dmc.Button(
                                                "Từ chối",
                                                id="ocr-btn-approval-reject",
                                                size="xs",
                                                color="red",
                                                variant="light",
                                                leftSection=DashIconify(icon="lucide:x-circle", width=14),
                                                className="ocr-hidden",
                                            ),
                                            html.Div(id="ocr-approval-mc-notice"),
                                        ],
                                        gap="xs",
                                        wrap="wrap",
                                        align="center",
                                    )
                                ],
                            ),
                            html.Span("|", className="ocr-toolbar-sep", role="separator"),
                            dmc.Button(
                                "Quét lại",
                                id="ocr-btn-reprocess-doc",
                                size="xs",
                                variant="default",
                                leftSection=DashIconify(icon="lucide:rotate-cw", width=14),
                            ),
                            html.A(
                                dmc.Button(
                                    "Xuất Excel",
                                    id="ocr-btn-export-excel",
                                    size="xs",
                                    variant="default",
                                    leftSection=DashIconify(icon="lucide:file-spreadsheet", width=14),
                                ),
                                id="ocr-export-excel-link",
                                href="#",
                                target="_blank",
                            ),
                            dmc.Select(
                                id="ocr-push-dataset-select",
                                data=dataset_options,
                                placeholder="Chọn Dataset đích",
                                clearable=True,
                                searchable=True,
                                size="xs",
                                w=180,
                            ),
                            dmc.Button(
                                "Đẩy Dataset",
                                id="ocr-btn-push-dataset",
                                size="xs",
                                variant="light",
                                color="blue",
                                leftSection=DashIconify(icon="lucide:database-zap", width=14),
                            ),
                            dmc.Button(
                                "Xóa file gốc",
                                id="ocr-btn-open-purge",
                                size="xs",
                                variant="subtle",
                                color="red",
                                leftSection=DashIconify(icon="lucide:trash-2", width=14),
                            ),
                        ],
                        gap="xs",
                        wrap="wrap",
                        align="center",
                    ),
                ],
            ),
            html.Div(
                id="ocr-approval-strip",
                className="ocr-approval-strip",
                children=[
                    html.Div(id="ocr-approval-tracker-wrap"),
                ],
            ),
            html.Div(
                className="ocr-side-by-side",
                children=[
                    # Cột trái: Tệp chứng từ gốc + Zoom
                    html.Div(
                        className="ocr-pane",
                        children=[
                            html.Div(
                                className="ocr-pane-header",
                                children=[
                                    dmc.Group(
                                        [
                                            DashIconify(icon="lucide:file-search", width=14),
                                            dmc.Text("Tệp chứng từ gốc", size="xs", fw=600),
                                        ],
                                        gap="xs",
                                    ),
                                    dmc.Group(
                                        [
                                            dmc.Tooltip(
                                                label="Xem toàn màn hình chứng từ",
                                                withArrow=True,
                                                children=dmc.ActionIcon(
                                                    DashIconify(icon="lucide:maximize-2", width=14),
                                                    id="ocr-btn-expand-preview",
                                                    size="sm",
                                                    variant="default",
                                                    **{"aria-label": "Xem toàn màn hình chứng từ"},
                                                ),
                                            ),
                                            dmc.Anchor(
                                                dmc.Group(
                                                    [
                                                        DashIconify(icon="lucide:download", width=13),
                                                        dmc.Text("Tải tệp", size="xs"),
                                                    ],
                                                    gap=4,
                                                ),
                                                id="ocr-download-orig-link",
                                                href="#",
                                                target="_blank",
                                                underline="hover",
                                            ),
                                        ],
                                        gap="xs",
                                    ),
                                ],
                            ),
                            html.Div(id="ocr-doc-preview-body", className="ocr-preview-stage"),
                        ],
                    ),
                    # Cột phải: Dữ liệu trích xuất & Duyệt
                    html.Div(
                        className="ocr-pane",
                        children=[
                            html.Div(
                                className="ocr-pane-header",
                                children=[
                                    dmc.Group(
                                        [
                                            DashIconify(icon="lucide:clipboard-check", width=14),
                                            dmc.Text("Dữ liệu trích xuất & Duyệt", size="xs", fw=600),
                                        ],
                                        gap="xs",
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ocr-pane-scroll",
                                children=[
                                    dmc.Stack(
                                        [
                                            html.Div(id="ocr-validation-alert-slot"),
                                            dmc.Text("Thông tin chung (Header)", size="xs", fw=600),
                                            html.Div(id="ocr-header-form-fields", className="ocr-header-grid"),
                                            dmc.TextInput(
                                                id="ocr-review-note",
                                                label="Ghi chú duyệt",
                                                placeholder="Nhập ghi chú đối chiếu hoặc lý do từ chối...",
                                                size="xs",
                                            ),
                                            dmc.Divider(my=4),
                                            dmc.Group(
                                                [
                                                    dmc.Text("Chi tiết dòng hàng hóa (Line Items)", size="xs", fw=600),
                                                    dmc.Group(
                                                        [
                                                            dmc.Button(
                                                                "Thêm dòng",
                                                                id="ocr-btn-add-line",
                                                                size="compact-xs",
                                                                variant="light",
                                                                leftSection=DashIconify(icon="lucide:plus", width=13),
                                                            ),
                                                            dmc.Button(
                                                                "Xóa dòng chọn",
                                                                id="ocr-btn-del-line",
                                                                size="compact-xs",
                                                                variant="subtle",
                                                                color="red",
                                                                leftSection=DashIconify(icon="lucide:trash", width=13),
                                                            ),
                                                        ],
                                                        gap="xs",
                                                    ),
                                                ],
                                                justify="space-between",
                                            ),
                                            html.Div(id="ocr-lines-grid", className="ocr-tabulator-host-sm"),
                                        ],
                                        gap="xs",
                                    )
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    detail_card = html.Div(
        id="ocr-doc-detail-shell",
        className="ocr-card ocr-detail-shell",
        children=[detail_empty, detail_panel],
    )

    purge_modal = dmc.Modal(
        id="ocr-purge-modal",
        title="Xác nhận xóa tệp chứng từ gốc",
        opened=False,
        centered=True,
        children=[
            dmc.Stack(
                [
                    dmc.Alert(
                        "Tệp vật lý gốc trên máy chủ sẽ bị xóa vĩnh viễn theo yêu cầu của bạn. Toàn bộ dữ liệu JSON đầu trang và bảng dòng hàng hóa đã trích xuất vẫn được giữ nguyên để phục vụ đối soát.",
                        color="orange",
                        icon=DashIconify(icon="lucide:alert-triangle", width=18),
                    ),
                    dmc.Group(
                        [
                            dmc.Button("Hủy", id="ocr-btn-cancel-purge", variant="default", size="xs"),
                            dmc.Button(
                                "Xác nhận xóa file gốc",
                                id="ocr-btn-confirm-purge",
                                color="red",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:trash-2", width=14),
                            ),
                        ],
                        justify="flex-end",
                        gap="xs",
                    ),
                ],
                gap="md",
            )
        ],
    )

    preview_modal = dmc.Modal(
        id="ocr-preview-modal",
        title="Xem toàn màn hình tệp chứng từ gốc",
        opened=False,
        size="95%",
        centered=True,
        children=[
            html.Div(id="ocr-preview-modal-content", className="ocr-preview-modal-stage"),
        ],
    )

    trace_modal = dmc.Modal(
        id="ocr-trace-modal",
        title="Chi tiết thời gian xử lý chứng từ",
        opened=False,
        size="lg",
        centered=True,
        children=[
            html.Div(id="ocr-trace-modal-content"),
        ],
    )

    approval_history_modal = dmc.Modal(
        id="ocr-approval-history-modal",
        title="Sơ đồ luồng phê duyệt và lịch sử vòng duyệt",
        opened=False,
        size="min(1120px, 92vw)",
        centered=True,
        children=[
            html.Div(id="ocr-approval-history-content"),
        ],
    )

    approval_action_modal = dmc.Modal(
        id="ocr-approval-action-modal",
        title="Xác nhận thao tác phê duyệt",
        opened=False,
        size="md",
        centered=True,
        children=[
            dmc.Stack(
                [
                    html.Div(id="ocr-approval-action-content"),
                    dmc.Textarea(
                        id="ocr-approval-action-comment",
                        label="Ghi chú / Lý do",
                        placeholder="Nhập ghi chú hoặc lý do xử lý...",
                        minRows=3,
                        autosize=True,
                        size="xs",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Hủy",
                                id="ocr-approval-action-cancel",
                                variant="default",
                                size="xs",
                            ),
                            dmc.Button(
                                "Xác nhận",
                                id="ocr-approval-action-confirm",
                                size="xs",
                                color="teal",
                                leftSection=DashIconify(icon="lucide:check", width=14),
                            ),
                        ],
                        justify="flex-end",
                        gap="xs",
                    ),
                ],
                gap="sm",
            )
        ],
    )

    bulk_approve_modal = dmc.Modal(
        id="ocr-bulk-approve-modal",
        title="Duyệt hàng loạt chứng từ",
        opened=False,
        size="md",
        centered=True,
        children=[
            dmc.Stack(
                [
                    html.Div(id="ocr-bulk-approve-summary"),
                    dmc.Textarea(
                        id="ocr-bulk-approve-comment",
                        label="Ghi chú phê duyệt chung",
                        placeholder="Nhập ghi chú áp dụng cho tất cả chứng từ được duyệt...",
                        minRows=2,
                        autosize=True,
                        size="xs",
                    ),
                    dmc.Progress(
                        id="ocr-bulk-approve-progress",
                        value=100,
                        animated=True,
                        striped=True,
                        size="sm",
                        color="teal",
                        className="ocr-hidden",
                    ),
                    html.Div(id="ocr-bulk-approve-result"),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Đóng",
                                id="ocr-bulk-approve-cancel",
                                variant="default",
                                size="xs",
                            ),
                            dmc.Button(
                                "Xác nhận duyệt hàng loạt",
                                id="ocr-bulk-approve-confirm",
                                size="xs",
                                color="teal",
                                leftSection=DashIconify(icon="lucide:layers", width=14),
                            ),
                        ],
                        justify="flex-end",
                        gap="xs",
                    ),
                ],
                gap="sm",
            )
        ],
    )

    reassign_modal = dmc.Modal(
        id="ocr-reassign-modal",
        title="Điều phối lại bước phê duyệt",
        opened=False,
        size="md",
        centered=True,
        children=[
            dmc.Stack(
                [
                    html.Div(id="ocr-reassign-info"),
                    dmc.Select(
                        id="ocr-reassign-target-type",
                        label="Đối tượng nhận điều phối",
                        data=[
                            {"value": "ROLE", "label": "Theo vai trò"},
                            {"value": "USERS", "label": "Theo người dùng"},
                        ],
                        value="ROLE",
                        allowDeselect=False,
                        size="xs",
                    ),
                    dmc.MultiSelect(
                        id="ocr-reassign-target-refs",
                        label="Danh sách vai trò / người dùng nhận điều phối",
                        placeholder="Chọn ít nhất một vai trò hoặc người dùng",
                        data=[],
                        value=[],
                        searchable=True,
                        clearable=True,
                        size="xs",
                    ),
                    dmc.Textarea(
                        id="ocr-reassign-reason",
                        label="Lý do điều phối lại",
                        placeholder="Nhập lý do chuyển giao cấp phê duyệt (tối thiểu 3 ký tự)...",
                        withAsterisk=True,
                        minRows=3,
                        autosize=True,
                        size="xs",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Hủy",
                                id="ocr-reassign-cancel",
                                variant="default",
                                size="xs",
                            ),
                            dmc.Button(
                                "Xác nhận điều phối",
                                id="ocr-reassign-confirm",
                                size="xs",
                                color="orange",
                                leftSection=DashIconify(icon="lucide:user-cog", width=14),
                            ),
                        ],
                        justify="flex-end",
                        gap="xs",
                    ),
                ],
                gap="sm",
            )
        ],
    )

    return html.Div(
        className="ocr-tab-inner",
        children=[
            toolbar,
            queue_bar,
            filter_bar,
            html.Div(className="ocr-workspace-grid", children=[master_card, detail_card]),
            purge_modal,
            preview_modal,
            trace_modal,
            approval_history_modal,
            approval_action_modal,
            bulk_approve_modal,
            reassign_modal,
        ],
    )


def _build_doctypes_tab(is_admin_user: bool) -> html.Div:
    disabled_edit = not is_admin_user
    left_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Text("Loại chứng từ", size="xs", fw=600),
                    dmc.Button(
                        "Thêm loại mới",
                        id="ocr-btn-new-doctype",
                        size="compact-xs",
                        variant="light",
                        disabled=disabled_edit,
                        leftSection=DashIconify(icon="lucide:plus", width=13),
                    ),
                ],
            ),
            html.Div(id="ocr-doctype-list", className="ocr-pane-scroll"),
        ],
    )

    right_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Text("Cấu hình Loại chứng từ & Quy tắc đối tác", size="xs", fw=600),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Xem trước Prompt",
                                id="ocr-btn-preview-prompt",
                                size="xs",
                                variant="default",
                                leftSection=DashIconify(icon="lucide:eye", width=14),
                            ),
                            dmc.Button(
                                "Lưu loại chứng từ",
                                id="ocr-btn-save-doctype",
                                size="xs",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:save", width=14),
                            ),
                            dmc.Button(
                                "Xóa loại chứng từ",
                                id="ocr-btn-del-doctype",
                                size="xs",
                                color="red",
                                variant="light",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:trash-2", width=14),
                            ),
                        ],
                        gap="xs",
                    ),
                ],
            ),
            html.Div(
                className="ocr-pane-scroll",
                children=[
                    dmc.Stack(
                        [
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ocr-dt-code",
                                        label="Mã loại chứng từ",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-dt-name",
                                        label="Tên loại chứng từ",
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            dmc.TextInput(
                                id="ocr-dt-desc",
                                label="Mô tả nghiệp vụ",
                                size="xs",
                                disabled=disabled_edit,
                            ),
                            dmc.Textarea(
                                id="ocr-dt-prompt-addendum",
                                label="Hướng dẫn bổ sung cho Prompt",
                                minRows=2,
                                autosize=True,
                                size="xs",
                                disabled=disabled_edit,
                            ),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.Stack(
                                        [
                                            dmc.Group(
                                                [
                                                    dmc.Text("Schema Header (JSON)", size="xs", fw=500),
                                                    dmc.Tooltip(
                                                        label="Mở rộng xem và chỉnh sửa toàn bộ JSON",
                                                        withArrow=True,
                                                        children=dmc.ActionIcon(
                                                            DashIconify(icon="lucide:maximize-2", width=13),
                                                            id="ocr-btn-expand-hdr-json",
                                                            size="xs",
                                                            variant="subtle",
                                                            **{"aria-label": "Mở rộng Schema Header JSON"},
                                                        ),
                                                    ),
                                                ],
                                                justify="space-between",
                                                align="center",
                                            ),
                                            dmc.Textarea(
                                                id="ocr-dt-header-schema-json",
                                                minRows=5,
                                                maxRows=10,
                                                size="xs",
                                                disabled=disabled_edit,
                                                className="ocr-mono-input",
                                                **{"aria-label": "Schema Header JSON"},
                                            ),
                                        ],
                                        gap=4,
                                    ),
                                    dmc.Stack(
                                        [
                                            dmc.Group(
                                                [
                                                    dmc.Text("Schema Line Items (JSON)", size="xs", fw=500),
                                                    dmc.Tooltip(
                                                        label="Mở rộng xem và chỉnh sửa toàn bộ JSON",
                                                        withArrow=True,
                                                        children=dmc.ActionIcon(
                                                            DashIconify(icon="lucide:maximize-2", width=13),
                                                            id="ocr-btn-expand-line-json",
                                                            size="xs",
                                                            variant="subtle",
                                                            **{"aria-label": "Mở rộng Schema Line Items JSON"},
                                                        ),
                                                    ),
                                                ],
                                                justify="space-between",
                                                align="center",
                                            ),
                                            dmc.Textarea(
                                                id="ocr-dt-line-schema-json",
                                                minRows=5,
                                                maxRows=10,
                                                size="xs",
                                                disabled=disabled_edit,
                                                className="ocr-mono-input",
                                                **{"aria-label": "Schema Line Items JSON"},
                                            ),
                                        ],
                                        gap=4,
                                    ),
                                ],
                            ),
                            dmc.Text("Quy tắc hậu kiểm Decimal", size="xs", fw=600),
                            dmc.Group(
                                [
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-chk-line-math",
                                            label="SL x Đơn giá = Thành tiền",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-chk-subtotal",
                                            label="Tổng dòng = Tiền hàng",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-chk-grand-total",
                                            label="Tiền hàng + Thuế = Tổng tiền",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-chk-qty-sum",
                                            label="Kiểm tổng số lượng",
                                            size="xs",
                                            checked=False,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-chk-tax-code",
                                            label="Kiểm định dạng MST",
                                            size="xs",
                                            checked=False,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    dmc.NumberInput(
                                        id="ocr-dt-tolerance",
                                        label="Sai số cho phép",
                                        value=1,
                                        min=0,
                                        size="xs",
                                        w=130,
                                        disabled=disabled_edit,
                                    ),
                                ],
                                gap="sm",
                                align="flex-end",
                                wrap="wrap",
                            ),
                            dmc.Divider(my=4),
                            dmc.Text("Cấu hình thực thi Ollama Local", size="xs", fw=600),
                            dmc.SimpleGrid(
                                cols=3,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ocr-dt-ollama-text-model",
                                        label="Model Text chính",
                                        value="qwen2.5:7b",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-dt-ollama-light-model",
                                        label="Model Text nhẹ dự phòng",
                                        value="qwen2.5:3b",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-dt-ollama-vision-model",
                                        label="Model Vision dự phòng",
                                        value="qwen2.5vl:7b",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                ],
                            ),
                            dmc.SimpleGrid(
                                cols=4,
                                spacing="xs",
                                children=[
                                    dmc.Select(
                                        id="ocr-dt-ollama-strategy",
                                        label="Chiến lược trích xuất",
                                        data=OLLAMA_STRATEGY_OPTIONS,
                                        value="text_layout_primary",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.NumberInput(
                                        id="ocr-dt-ollama-num-ctx",
                                        label="Cửa sổ ngữ cảnh",
                                        value=8192,
                                        min=2048,
                                        max=65536,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-dt-ollama-keep-alive",
                                        label="Thời gian giữ RAM",
                                        data=OLLAMA_KEEP_ALIVE_OPTIONS,
                                        value="10m",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-dt-ollama-privacy",
                                            label="Chỉ dùng mạng nội bộ",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                ],
                            ),
                            dmc.Divider(my=4),
                            dmc.Group(
                                [
                                    dmc.Text("Quy tắc đối tác (Partner Hints)", size="xs", fw=600),
                                    dmc.Button(
                                        "Tạo quy tắc mới",
                                        id="ocr-btn-new-hint",
                                        size="compact-xs",
                                        variant="subtle",
                                        disabled=disabled_edit,
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                    ),
                                ],
                                justify="space-between",
                            ),
                            html.Div(id="ocr-hints-grid", className="ocr-tabulator-host-sm"),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ocr-hint-partner-key",
                                        label="Mã hoặc MST đối tác",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-hint-partner-name",
                                        label="Tên đối tác",
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            dmc.Textarea(
                                id="ocr-hint-text",
                                label="Nội dung quy tắc trích xuất riêng",
                                minRows=2,
                                autosize=True,
                                size="xs",
                                disabled=disabled_edit,
                            ),
                            dmc.Group(
                                [
                                    dmc.Button(
                                        "Lưu quy tắc",
                                        id="ocr-btn-save-hint",
                                        size="xs",
                                        disabled=disabled_edit,
                                        leftSection=DashIconify(icon="lucide:save", width=14),
                                    ),
                                    dmc.Button(
                                        "Xóa quy tắc",
                                        id="ocr-btn-del-hint",
                                        size="xs",
                                        color="red",
                                        variant="light",
                                        disabled=disabled_edit,
                                        leftSection=DashIconify(icon="lucide:trash-2", width=14),
                                    ),
                                ],
                                gap="xs",
                            ),
                        ],
                        gap="xs",
                    )
                ],
            ),
        ],
    )

    prompt_modal = dmc.Modal(
        id="ocr-prompt-preview-modal",
        title="Xem trước Prompt trích xuất đa chứng từ",
        opened=False,
        size="xl",
        centered=True,
        children=[
            dmc.Stack(
                [
                    dmc.SegmentedControl(
                        id="ocr-prompt-preview-mode",
                        data=[
                            {"label": "TEXT_ONLY", "value": "TEXT_ONLY"},
                            {"label": "VISION", "value": "VISION"},
                        ],
                        value="TEXT_ONLY",
                        size="xs",
                    ),
                    html.Div(id="ocr-prompt-preview-body"),
                ],
                gap="sm",
            )
        ],
    )

    schema_editor_modal = dmc.Modal(
        id="ocr-schema-editor-modal",
        title="Chỉnh sửa Schema JSON",
        opened=False,
        size="lg",
        centered=True,
        children=[
            dmc.Stack(
                [
                    html.Div(id="ocr-schema-editor-alert"),
                    dmc.Textarea(
                        id="ocr-schema-editor-text",
                        size="xs",
                        disabled=disabled_edit,
                        className="ocr-mono-input ocr-schema-editor-textarea",
                        **{"aria-label": "Nội dung Schema JSON đầy đủ"},
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Định dạng JSON",
                                id="ocr-btn-schema-format",
                                size="xs",
                                variant="default",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:braces", width=14),
                            ),
                            dmc.Group(
                                [
                                    dmc.Button(
                                        "Hủy",
                                        id="ocr-btn-schema-cancel",
                                        size="xs",
                                        variant="default",
                                    ),
                                    dmc.Button(
                                        "Áp dụng và Lưu",
                                        id="ocr-btn-schema-save",
                                        size="xs",
                                        disabled=disabled_edit,
                                        leftSection=DashIconify(icon="lucide:save", width=14),
                                    ),
                                ],
                                gap="xs",
                            ),
                        ],
                        justify="space-between",
                        gap="xs",
                    ),
                ],
                gap="sm",
            )
        ],
    )

    return html.Div(
        className="ocr-tab-inner",
        children=[
            html.Div(className="ocr-config-grid", children=[left_card, right_card]),
            prompt_modal,
            schema_editor_modal,
        ],
    )


def _build_providers_tab(is_admin_user: bool) -> html.Div:
    disabled_edit = not is_admin_user
    left_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Text("Danh sách Provider", size="xs", fw=600),
                    dmc.Button(
                        "Thêm Provider",
                        id="ocr-btn-new-provider",
                        size="compact-xs",
                        variant="light",
                        disabled=disabled_edit,
                        leftSection=DashIconify(icon="lucide:plus", width=13),
                    ),
                ],
            ),
            html.Div(id="ocr-provider-list", className="ocr-pane-scroll"),
        ],
    )

    right_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Text("Cấu hình Multi-LLM Provider", size="xs", fw=600),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Ping thử kết nối",
                                id="ocr-btn-ping-provider",
                                size="xs",
                                variant="default",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:activity", width=14),
                            ),
                            dmc.Button(
                                "Lưu Provider",
                                id="ocr-btn-save-provider",
                                size="xs",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:save", width=14),
                            ),
                            dmc.Button(
                                "Xóa Provider",
                                id="ocr-btn-del-provider",
                                size="xs",
                                color="red",
                                variant="light",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:trash-2", width=14),
                            ),
                        ],
                        gap="xs",
                    ),
                ],
            ),
            html.Div(
                className="ocr-pane-scroll",
                children=[
                    dmc.Stack(
                        [
                            html.Div(id="ocr-pv-ping-result"),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.TextInput(
                                        id="ocr-pv-code",
                                        label="Mã Provider",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-pv-name",
                                        label="Tên hiển thị",
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-pv-type",
                                        label="Loại Provider",
                                        data=PROVIDER_TYPE_OPTIONS,
                                        value="OPENAI_COMPATIBLE",
                                        size="xs",
                                        allowDeselect=False,
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-pv-exec-mode",
                                        label="Chế độ thực thi",
                                        data=EXEC_MODE_OPTIONS,
                                        value="TEXT_ONLY",
                                        size="xs",
                                        allowDeselect=False,
                                        disabled=disabled_edit,
                                    ),
                                    dmc.TextInput(
                                        id="ocr-pv-base-url",
                                        label="Base URL API",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.TextInput(
                                        id="ocr-pv-model-name",
                                        label="Tên Model",
                                        size="xs",
                                        disabled=disabled_edit,
                                        className="ocr-mono-input",
                                    ),
                                    dmc.Select(
                                        id="ocr-pv-thinking-level",
                                        label="Mức suy luận (Thinking)",
                                        data=THINKING_LEVEL_OPTIONS,
                                        value="auto",
                                        size="xs",
                                        allowDeselect=False,
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            dmc.TagsInput(
                                id="ocr-pv-fallback-models",
                                label="Model fallback (khi hết limit)",
                                description=f"Nhập danh sách theo thứ tự ưu tiên, nhấn Enter hoặc dấu phẩy để tách (tối đa {MAX_FALLBACK_MODELS} model).",
                                placeholder="Nhập tên model rồi nhấn Enter...",
                                value=[],
                                splitChars=[",", ";", "\n"],
                                acceptValueOnBlur=True,
                                allowDuplicates=False,
                                maxTags=MAX_FALLBACK_MODELS,
                                clearable=True,
                                size="xs",
                                disabled=disabled_edit,
                                className="ocr-mono-input",
                            ),
                            dmc.PasswordInput(
                                id="ocr-pv-api-key",
                                label="API Key (mã hóa Fernet khi lưu)",
                                placeholder="Nhập API Key mới (để trống nếu giữ nguyên)",
                                size="xs",
                                disabled=disabled_edit,
                            ),
                            dmc.Textarea(
                                id="ocr-pv-headers-json",
                                label="Headers tùy chỉnh (JSON)",
                                minRows=2,
                                autosize=True,
                                size="xs",
                                disabled=disabled_edit,
                                className="ocr-mono-input",
                            ),
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.NumberInput(
                                        id="ocr-pv-timeout",
                                        label="Timeout (giây)",
                                        value=60,
                                        min=5,
                                        max=600,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.NumberInput(
                                        id="ocr-pv-priority",
                                        label="Độ ưu tiên",
                                        value=10,
                                        min=1,
                                        max=1000,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            dmc.Group(
                                [
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-pv-allow-private",
                                            label="Cho phép mạng nội bộ",
                                            size="xs",
                                            checked=False,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-pv-is-default",
                                            label="Provider mặc định",
                                            size="xs",
                                            checked=False,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-pv-is-active",
                                            label="Đang kích hoạt",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-pv-enable-sql-reviewer",
                                            label="Planner + Chuyên gia SQL Reviewer",
                                            size="xs",
                                            checked=False,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                ],
                                gap="md",
                                wrap="wrap",
                            ),
                            html.Div(
                                id="ocr-pv-ollama-panel",
                                className="ocr-ollama-panel ocr-hidden",
                                children=[
                                    dmc.Group(
                                        [
                                            dmc.Group(
                                                [
                                                    DashIconify(icon="lucide:cpu", width=15),
                                                    dmc.Text("Điều khiển Ollama Local", size="xs", fw=600),
                                                ],
                                                gap="xs",
                                            ),
                                            dmc.Group(
                                                [
                                                    dmc.Button(
                                                        "Đồng bộ Model Ollama",
                                                        id="ocr-btn-ollama-sync-models",
                                                        size="compact-xs",
                                                        variant="light",
                                                        color="blue",
                                                        disabled=disabled_edit,
                                                        leftSection=DashIconify(icon="lucide:refresh-cw", width=13),
                                                    ),
                                                    dmc.Button(
                                                        "Giải phóng RAM",
                                                        id="ocr-btn-ollama-unload",
                                                        size="compact-xs",
                                                        variant="light",
                                                        color="orange",
                                                        disabled=disabled_edit,
                                                        leftSection=DashIconify(icon="lucide:trash", width=13),
                                                    ),
                                                ],
                                                gap="xs",
                                            ),
                                        ],
                                        justify="space-between",
                                        align="center",
                                        wrap="wrap",
                                    ),
                                    html.Div(id="ocr-pv-ollama-status"),
                                    dmc.SimpleGrid(
                                        cols=2,
                                        spacing="xs",
                                        children=[
                                            dmc.Select(
                                                id="ocr-pv-ollama-installed-select",
                                                label="Chọn nhanh model đã cài",
                                                placeholder="Bấm Đồng bộ Model để tải danh sách",
                                                data=[],
                                                searchable=True,
                                                clearable=True,
                                                size="xs",
                                                disabled=disabled_edit,
                                            ),
                                            dmc.Select(
                                                id="ocr-pv-ollama-keep-alive",
                                                label="Thời gian giữ RAM",
                                                data=OLLAMA_KEEP_ALIVE_OPTIONS,
                                                value="10m",
                                                allowDeselect=False,
                                                size="xs",
                                                disabled=disabled_edit,
                                            ),
                                        ],
                                    ),
                                    dmc.Group(
                                        [
                                            _inline_switch(
                                                dmc.Switch(
                                                    id="ocr-pv-ollama-privacy",
                                                    label="Chỉ dùng mạng nội bộ",
                                                    size="xs",
                                                    checked=True,
                                                    disabled=disabled_edit,
                                                )
                                            ),
                                            _inline_switch(
                                                dmc.Switch(
                                                    id="ocr-pv-ollama-vision-fallback",
                                                    label="Tự đối chiếu Vision khi lệch",
                                                    size="xs",
                                                    checked=True,
                                                    disabled=disabled_edit,
                                                )
                                            ),
                                            _inline_switch(
                                                dmc.Switch(
                                                    id="ocr-pv-ollama-lightweight-fallback",
                                                    label="Tự chuyển model nhẹ khi thiếu",
                                                    size="xs",
                                                    checked=True,
                                                    disabled=disabled_edit,
                                                )
                                            ),
                                        ],
                                        gap="md",
                                        wrap="wrap",
                                    ),
                                ],
                            ),
                        ],
                        gap="xs",
                    )
                ],
            ),
        ],
    )

    return html.Div(
        className="ocr-tab-inner",
        children=[html.Div(className="ocr-config-grid", children=[left_card, right_card])],
    )


# ---------------------------------------------------------------------------
# Tab 4 — Kênh nạp tự động (Watch Folder Server & Web API) (Task 130)
# ---------------------------------------------------------------------------


def _build_curl_example(channel_code: str) -> str:
    safe_code = (channel_code or "KENH_API").strip().upper()
    ingest_url = build_public_url(f"/api/v1/ocr/ingest/{safe_code}")
    status_url = build_public_url(f"/api/v1/ocr/ingest/{safe_code}/docs/<DOC_ID>")
    return (
        f'# 1. Đẩy tệp chứng từ (trả 202 Accepted và xếp hàng OCR nền)\n'
        f'curl -X POST "{ingest_url}" \\\n'
        f'  -H "X-API-Key: <API_KEY_CUA_KENH>" \\\n'
        f'  -F "files=@hoa_don.pdf" \\\n'
        f'  -F "external_ref_id=ERP-AP-2026-0001"\n\n'
        f'# 2. Tra cứu trạng thái & dữ liệu OCR theo doc_id\n'
        f'curl -X GET "{status_url}" \\\n'
        f'  -H "X-API-Key: <API_KEY_CUA_KENH>"'
    )


def _render_channel_list_cards(channels: list[dict[str, Any]], selected_id: int | None) -> list[Any]:
    if not channels:
        return [
            empty_state(
                title="Chưa có kênh nạp tự động",
                description="Bấm Thêm kênh để tạo thư mục theo dõi Watch Folder trên máy chủ hoặc cổng Web API nhận tệp chứng từ.",
                icon="lucide:folder-sync",
            )
        ]
    cards: list[Any] = []
    for ch in channels:
        ch_id = int(ch["id"])
        is_sel = selected_id is not None and int(selected_id) == ch_id
        ch_type = str(ch.get("channel_type") or "WATCH_FOLDER").upper()
        type_label = "Watch Folder" if ch_type == "WATCH_FOLDER" else "Web API"
        type_color = "indigo" if ch_type == "WATCH_FOLDER" else "cyan"
        is_act = bool(ch.get("is_active", True))
        last_status = str(ch.get("last_scan_status") or "").upper()
        sub_detail = (
            f"Thư mục con: {ch.get('watch_subpath') or '(gốc)'}"
            if ch_type == "WATCH_FOLDER"
            else str(ch.get("api_ingest_path") or "")
        )
        badges: list[Any] = [
            dmc.Badge(type_label, size="xs", variant="light", color=type_color),
            dmc.Badge(str(ch.get("doc_type_code") or "AUTO"), size="xs", variant="outline", color="blue"),
            dmc.Badge(
                "Hoạt động" if is_act else "Tạm ngưng",
                size="xs",
                variant="light",
                color="teal" if is_act else "gray",
            ),
        ]
        if last_status:
            st_col = "teal" if last_status == "OK" else ("orange" if last_status == "PARTIAL" else "red")
            badges.append(dmc.Badge(f"Quét: {last_status}", size="xs", variant="outline", color=st_col))

        cards.append(
            html.Button(
                id={"type": "ocr-ch-card", "id": ch_id},
                type="button",
                className=f"ocr-list-card{' is-selected' if is_sel else ''}",
                children=[
                    dmc.Group(
                        [
                            dmc.Text(str(ch["code"]), size="xs", fw=700, className="rh-code"),
                            dmc.Badge(str(ch.get("dedup_mode") or "SHA256"), size="xs", variant="outline", color="gray"),
                        ],
                        justify="space-between",
                        gap="xs",
                    ),
                    dmc.Text(str(ch["name"]), size="xs", fw=500, lineClamp=1),
                    dmc.Text(sub_detail, size="xs", c="dimmed", className="rh-code", lineClamp=1),
                    dmc.Group(badges, gap=4, wrap="wrap"),
                ],
            )
        )
    return cards


def _build_channels_tab(
    is_admin_user: bool,
    doctype_options: list[dict[str, str]],
    provider_options: list[dict[str, str]],
) -> html.Div:
    disabled_edit = not is_admin_user
    watch_root_display = str(get_settings().ocr_watch_root)
    ch_doctype_opts = [{"label": "AUTO — Tự nhận diện loại chứng từ", "value": "AUTO"}, *doctype_options]
    ch_provider_opts = [{"label": "OFFLINE — Offline Rule + RapidOCR", "value": "OFFLINE"}, *provider_options]

    left_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:folder-sync", width=15),
                            dmc.Text("Kênh nạp tự động", size="xs", fw=600),
                        ],
                        gap="xs",
                    ),
                    dmc.Button(
                        "Thêm kênh",
                        id="ocr-btn-new-channel",
                        size="compact-xs",
                        variant="light",
                        disabled=disabled_edit,
                        leftSection=DashIconify(icon="lucide:plus", width=13),
                    ),
                ],
            ),
            html.Div(id="ocr-channel-list-container", className="ocr-pane-scroll"),
        ],
    )

    right_card = html.Div(
        className="ocr-card",
        children=[
            html.Div(
                className="ocr-card-header",
                children=[
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:sliders-horizontal", width=15),
                            dmc.Text("Cấu hình kênh nạp chứng từ", id="ocr-channel-form-title", size="xs", fw=600),
                        ],
                        gap="xs",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Quét thư mục ngay",
                                id="ocr-btn-scan-channel-now",
                                size="xs",
                                variant="light",
                                color="indigo",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:folder-search", width=14),
                            ),
                            dmc.Button(
                                "Xoay khóa API",
                                id="ocr-btn-rotate-channel-key",
                                size="xs",
                                variant="default",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:key-round", width=14),
                            ),
                            dmc.Button(
                                "Lưu kênh",
                                id="ocr-btn-save-channel",
                                size="xs",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:save", width=14),
                            ),
                            dmc.Button(
                                "Xóa",
                                id="ocr-btn-del-channel",
                                size="xs",
                                color="red",
                                variant="subtle",
                                disabled=disabled_edit,
                                leftSection=DashIconify(icon="lucide:trash-2", width=14),
                            ),
                        ],
                        gap="xs",
                        wrap="wrap",
                    ),
                ],
            ),
            html.Div(
                className="ocr-pane-scroll",
                children=[
                    dmc.Stack(
                        [
                            html.Div(id="ocr-channel-scan-result"),
                            dmc.Alert(
                                dmc.Group(
                                    [
                                        dmc.Text(
                                            "Mọi chứng từ từ Watch Folder hoặc Web API sẽ tự động chạy OCR nền và dừng ở bản nháp chờ duyệt thủ công. Khi bấm Duyệt trên Tab 1, hệ thống tự động phát sự kiện OCR_DOC_APPROVED sang Outbound Webhook.",
                                            size="xs",
                                        ),
                                        dmc.Anchor(
                                            "Cấu hình Outbound Webhook",
                                            href="/integrations",
                                            size="xs",
                                            fw=600,
                                        ),
                                    ],
                                    justify="space-between",
                                    gap="xs",
                                    wrap="wrap",
                                ),
                                color="blue",
                                icon=DashIconify(icon="lucide:shield-check", width=16),
                                p="xs",
                            ),
                            html.Div(
                                className="ocr-form-grid-3",
                                children=[
                                    dmc.TextInput(
                                        id="ocr-ch-code",
                                        label="Mã kênh nạp",
                                        placeholder="VD: WF_HD_HCM hoặc API_ERP_IN",
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.TextInput(
                                        id="ocr-ch-name",
                                        label="Tên kênh nạp",
                                        placeholder="Thư mục hóa đơn HCM",
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-ch-type",
                                        label="Loại kênh",
                                        data=INGEST_CHANNEL_TYPE_OPTIONS,
                                        value="WATCH_FOLDER",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ocr-form-grid-3",
                                children=[
                                    dmc.Select(
                                        id="ocr-ch-doctype",
                                        label="Loại chứng từ mặc định",
                                        data=ch_doctype_opts,
                                        value="AUTO",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-ch-provider",
                                        label="OCR / LLM Provider",
                                        data=ch_provider_opts,
                                        value="OFFLINE",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                    dmc.Select(
                                        id="ocr-ch-dedup",
                                        label="Chế độ chống nạp trùng",
                                        data=DEDUP_MODE_OPTIONS,
                                        value="SHA256",
                                        allowDeselect=False,
                                        size="xs",
                                        disabled=disabled_edit,
                                    ),
                                ],
                            ),
                            # Khối cấu hình Watch Folder
                            html.Div(
                                id="ocr-ch-watch-box",
                                className="ocr-ollama-panel",
                                children=[
                                    dmc.Group(
                                        [
                                            DashIconify(icon="lucide:folder-lock", width=15),
                                            dmc.Text("Cấu hình Watch Folder máy chủ (Windows & Linux)", size="xs", fw=600),
                                        ],
                                        gap="xs",
                                    ),
                                    dmc.Text(
                                        f"Thư mục gốc an toàn (RECON_OCR_WATCH_ROOT): {watch_root_display}",
                                        size="xs",
                                        c="dimmed",
                                        className="rh-code",
                                    ),
                                    html.Div(
                                        className="ocr-form-grid-3",
                                        children=[
                                            dmc.TextInput(
                                                id="ocr-ch-subpath",
                                                label="Đường dẫn con trong thư mục gốc",
                                                placeholder="VD: hcm/hoa_don (không chứa ..)",
                                                size="xs",
                                                disabled=disabled_edit,
                                            ),
                                            dmc.NumberInput(
                                                id="ocr-ch-poll-interval",
                                                label="Chu kỳ Worker quét (giây)",
                                                value=30,
                                                min=5,
                                                max=86400,
                                                size="xs",
                                                disabled=disabled_edit,
                                            ),
                                            dmc.NumberInput(
                                                id="ocr-ch-max-mb",
                                                label="Giới hạn dung lượng tệp (MB)",
                                                value=25,
                                                min=1,
                                                max=100,
                                                size="xs",
                                                disabled=disabled_edit,
                                            ),
                                        ],
                                    ),
                                    dmc.Text(
                                        "Sau khi nạp, tệp gốc được chuyển sang thư mục con processed/YYYY-MM-DD/ hoặc failed/YYYY-MM-DD/ và không bị tự xóa vĩnh viễn.",
                                        size="xs",
                                        c="dimmed",
                                    ),
                                ],
                            ),
                            # Khối cấu hình Web API
                            html.Div(
                                id="ocr-ch-api-box",
                                className="ocr-ollama-panel ocr-hidden",
                                children=[
                                    dmc.Group(
                                        [
                                            dmc.Group(
                                                [
                                                    DashIconify(icon="lucide:webhook", width=15),
                                                    dmc.Text("Cổng Web API nhận chứng từ", size="xs", fw=600),
                                                ],
                                                gap="xs",
                                            ),
                                            html.Div(id="ocr-ch-api-key-status"),
                                        ],
                                        justify="space-between",
                                        gap="xs",
                                        wrap="wrap",
                                    ),
                                    html.Pre(
                                        _build_curl_example("KENH_API"),
                                        id="ocr-ch-curl-preview",
                                        className="rh-code ocr-code-block",
                                    ),
                                ],
                            ),
                            dmc.MultiSelect(
                                id="ocr-ch-allowed-exts",
                                label="Lọc đuôi tệp cho phép (để trống = cho phép toàn bộ định dạng OCR)",
                                data=ALLOWED_EXT_OPTIONS,
                                value=[],
                                placeholder="Chọn đuôi tệp (VD: .PDF, .XML, .PNG)...",
                                clearable=True,
                                searchable=True,
                                size="xs",
                                disabled=disabled_edit,
                            ),
                            dmc.Group(
                                [
                                    dmc.TextInput(
                                        id="ocr-ch-description",
                                        label="Mô tả kênh nạp",
                                        placeholder="Ghi chú nguồn máy scan hoặc hệ thống ERP gửi tệp...",
                                        size="xs",
                                        style={"flex": 1},
                                        disabled=disabled_edit,
                                    ),
                                    _inline_switch(
                                        dmc.Switch(
                                            id="ocr-ch-is-active",
                                            label="Đang hoạt động",
                                            size="xs",
                                            checked=True,
                                            disabled=disabled_edit,
                                        )
                                    ),
                                ],
                                align="flex-end",
                                gap="md",
                                wrap="wrap",
                            ),
                        ],
                        gap="xs",
                    )
                ],
            ),
        ],
    )

    key_modal = dmc.Modal(
        id="ocr-channel-key-modal",
        title="Khóa API kênh nạp chứng từ (chỉ hiển thị một lần)",
        opened=False,
        centered=True,
        size="lg",
        children=[
            dmc.Stack(
                [
                    html.Div(id="ocr-channel-key-modal-content"),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Đã lưu khóa API",
                                id="ocr-btn-close-channel-key-modal",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:check", width=14),
                            )
                        ],
                        justify="flex-end",
                    ),
                ],
                gap="md",
            )
        ],
    )

    return html.Div(
        className="ocr-tab-inner",
        children=[
            html.Div(className="ocr-config-grid", children=[left_card, right_card]),
            key_modal,
        ],
    )


# ---------------------------------------------------------------------------
# Layout chính
# ---------------------------------------------------------------------------


def layout(doc_id: str | int | None = None, **_kwargs: Any) -> Any:
    """Layout chính của màn hình OCR Chứng từ (/ocr-documents)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            children=[
                dcc.Location(id="ocr-gate-redirect", href=gate),
                dmc.Text("Đang chuyển hướng...", size="xs", c="dimmed"),
            ]
        )

    initial_doc_id = _parse_doc_id_param(doc_id)
    is_admin_user = bool(ctx is not None and has_role(ctx, "ADMIN", "AD"))
    can_open_workflows = False
    if ctx is not None:
        try:
            can_open_workflows = "approval_workflows" in effective_menus(ctx)
        except Exception:
            can_open_workflows = False

    doctype_options: list[dict[str, str]] = []
    provider_options: list[dict[str, str]] = []
    dataset_options: list[dict[str, str]] = []

    if ctx is not None:
        dt_res = list_ocr_doc_types(ctx, only_active=True)
        if dt_res.ok and isinstance(dt_res.data, list):
            doctype_options = [
                {"label": f"{d['code']} — {d['name']}", "value": str(d["code"])}
                for d in dt_res.data
            ]
        pv_res = list_ocr_providers(ctx, only_active=True)
        if pv_res.ok and isinstance(pv_res.data, list):
            provider_options = [
                {"label": f"{p['code']} — {p['name']}", "value": str(p["id"])}
                for p in pv_res.data
            ]
        ds_res = list_active_dataset_options(ctx)
        if ds_res.ok and isinstance(ds_res.data, list):
            dataset_options = [
                {"label": f"{ds['code']} — {ds['name']}", "value": str(ds["id"])}
                for ds in ds_res.data
            ]

    return html.Div(
        className="ocr-page-root",
        children=[
            dmc.NotificationContainer(id="ocr-toast-slot", position="top-right", zIndex=9999),
            dcc.Store(id="ocr-refresh-seq", data=0),
            dcc.Store(id="ocr-docs-store", data=[]),
            dcc.Store(id="ocr-selected-doc-id", data=initial_doc_id),
            dcc.Store(id="ocr-checked-doc-ids", data=[]),
            dcc.Store(id="ocr-active-doc-meta", data=None),
            dcc.Store(id="ocr-approval-pending-action", data=None),
            dcc.Store(id="ocr-reassign-catalog-store", data=None),
            dcc.Store(id="ocr-lines-initial-store", data=[]),
            dcc.Store(id="ocr-lines-schema-store", data=[]),
            dcc.Store(id="ocr-lines-draft-store", data=[]),
            dcc.Store(id="ocr-schema-editor-target", data="header"),
            dcc.Store(id="ocr-doctypes-store", data=[]),
            dcc.Store(id="ocr-selected-doctype-id", data=None),
            dcc.Store(id="ocr-hints-store", data=[]),
            dcc.Store(id="ocr-selected-hint-id", data=None),
            dcc.Store(id="ocr-providers-store", data=[]),
            dcc.Store(id="ocr-selected-provider-id", data=None),
            dcc.Store(id="ocr-channels-store", data=[]),
            dcc.Store(id="ocr-selected-channel-id", data=None),
            dcc.Interval(id="ocr-queue-poll-interval", interval=3000, disabled=True),
            html.Div(id="ocr-js-sink-docs", className="ocr-hidden"),
            html.Div(id="ocr-js-sink-checked", className="ocr-hidden"),
            html.Div(id="ocr-js-sink-lines", className="ocr-hidden"),
            html.Div(id="ocr-js-sink-line-act", className="ocr-hidden"),
            html.Div(id="ocr-js-sink-hints", className="ocr-hidden"),
            html.Div(id="ocr-js-sink-progress", className="ocr-hidden"),
            page_header(
                title="OCR Chứng từ",
                subtitle="Quét bóc tách đa chứng từ, hậu kiểm Decimal, duyệt Side-by-Side, kênh nạp tự động và Outbound Webhook",
            ),
            html.Div(
                id="ocr-processing-bar",
                className="ocr-processing-bar ocr-hidden",
                children=[
                    dmc.Group(
                        [
                            dmc.Loader(size="xs", type="oval"),
                            dmc.Text(
                                "Đang đọc tệp và trích xuất dữ liệu chứng từ...",
                                id="ocr-processing-label",
                                size="xs",
                                fw=500,
                            ),
                        ],
                        gap="xs",
                    ),
                    dmc.Progress(value=100, animated=True, striped=True, size="xs", radius="xs"),
                ],
            ),
            dmc.Tabs(
                id="ocr-main-tabs",
                value="scan",
                className="ocr-tabs-root",
                children=[
                    dmc.TabsList(
                        [
                            dmc.TabsTab(
                                "Quét & Duyệt chứng từ",
                                value="scan",
                                leftSection=DashIconify(icon="lucide:scan-text", width=15),
                            ),
                            dmc.TabsTab(
                                "Loại chứng từ & Quy tắc đối tác",
                                value="doctypes",
                                leftSection=DashIconify(icon="lucide:file-cog", width=15),
                            ),
                            dmc.TabsTab(
                                "Cấu hình Multi-LLM Provider",
                                value="providers",
                                leftSection=DashIconify(icon="lucide:cpu", width=15),
                            ),
                            dmc.TabsTab(
                                "Kênh nạp tự động",
                                value="channels",
                                leftSection=DashIconify(icon="lucide:folder-sync", width=15),
                            ),
                        ]
                    ),
                    dmc.TabsPanel(
                        value="scan",
                        className="ocr-tab-panel",
                        children=_build_scan_tab(
                            doctype_options,
                            provider_options,
                            dataset_options,
                            can_open_workflows=can_open_workflows,
                        ),
                    ),
                    dmc.TabsPanel(
                        value="doctypes",
                        className="ocr-tab-panel",
                        children=_build_doctypes_tab(is_admin_user),
                    ),
                    dmc.TabsPanel(
                        value="providers",
                        className="ocr-tab-panel",
                        children=_build_providers_tab(is_admin_user),
                    ),
                    dmc.TabsPanel(
                        value="channels",
                        className="ocr-tab-panel",
                        children=_build_channels_tab(is_admin_user, doctype_options, provider_options),
                    ),
                ],
            ),
            render_delegation_drawer(
                "ocr",
                is_admin=is_admin_user,
                user_options=[],
                policy_options=[],
                current_user_id=int(ctx.user_id) if ctx is not None else None,
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Clientside Callbacks (Tabulator & Zoom)
# ---------------------------------------------------------------------------

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="renderDocList"),
    Output("ocr-js-sink-docs", "children"),
    Input("ocr-docs-store", "data"),
    Input("ocr-selected-doc-id", "data"),
)

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="syncCheckedDocCheckboxes"),
    Output("ocr-js-sink-checked", "children"),
    Input("ocr-checked-doc-ids", "data"),
    prevent_initial_call=True,
)

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="renderLinesGrid"),
    Output("ocr-js-sink-lines", "children"),
    Input("ocr-lines-initial-store", "data"),
    Input("ocr-lines-schema-store", "data"),
    State("ocr-selected-doc-id", "data"),
)

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="handleLineButtons"),
    Output("ocr-js-sink-line-act", "children"),
    Input("ocr-btn-add-line", "n_clicks"),
    Input("ocr-btn-del-line", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="renderHintsGrid"),
    Output("ocr-js-sink-hints", "children"),
    Input("ocr-hints-store", "data"),
    Input("ocr-selected-hint-id", "data"),
    Input("ocr-main-tabs", "value"),
)

clientside_callback(
    ClientsideFunction(namespace="ocr_studio", function_name="syncProcessingBar"),
    Output("ocr-js-sink-progress", "children"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-toast-slot", "sendNotifications"),
)


# ---------------------------------------------------------------------------
# Server Callbacks — Tab 1: Quét & Duyệt chứng từ
# ---------------------------------------------------------------------------


@callback(
    Output("ocr-filter-search", "value"),
    Output("ocr-filter-doctype", "value"),
    Output("ocr-filter-status", "value", allow_duplicate=True),
    Output("ocr-filter-source-channel", "value"),
    Output("ocr-filter-date-from", "value"),
    Output("ocr-filter-date-to", "value"),
    Input("ocr-btn-clear-filter", "n_clicks"),
    prevent_initial_call=True,
)
def clear_doc_filters(_n_clicks: int | None) -> tuple[str, None, None, None, str, str]:
    return "", None, None, None, "", ""


@callback(
    Output("ocr-filter-status", "value", allow_duplicate=True),
    Input("ocr-pending-my-approval-badge", "n_clicks"),
    State("ocr-filter-status", "value"),
    prevent_initial_call=True,
)
def toggle_pending_my_approval_filter(
    n_clicks: int | None,
    current_status: str | None,
) -> Any:
    if not n_clicks:
        return no_update
    if current_status == "PENDING_MY_APPROVAL":
        return None
    return "PENDING_MY_APPROVAL"


@callback(
    Output("ocr-selected-doc-id", "data", allow_duplicate=True),
    Input("app-location", "search"),
    State("app-location", "pathname"),
    State("ocr-selected-doc-id", "data"),
    prevent_initial_call=True,
)
def sync_selected_doc_from_url(
    search: str | None,
    pathname: str | None,
    current_doc_id: int | None,
) -> Any:
    if pathname and pathname.rstrip("/") != "/ocr-documents":
        return no_update
    parsed = _parse_doc_id_from_search(search)
    if parsed is None or parsed == current_doc_id:
        return no_update
    return parsed


@callback(
    Output("ocr-queue-status-bar", "children"),
    Output("ocr-queue-poll-interval", "disabled"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-btn-refresh", "n_clicks"),
    Input("ocr-queue-poll-interval", "n_intervals"),
    Input("ocr-main-tabs", "value"),
)
def refresh_ocr_queue_monitor(
    _seq: int | None,
    _refresh_clicks: int | None,
    _poll_ticks: int | None,
    _active_tab: str | None,
) -> tuple[Any, bool]:
    ctx = get_current_ctx()
    if ctx is None:
        return [], True
    res = get_ocr_queue_monitor(ctx)
    if not res.ok or not isinstance(res.data, dict):
        return [], True

    st = res.data
    worker_alive = bool(st.get("worker_alive"))
    processing = int(st.get("processing") or 0)
    pending = int(st.get("pending") or 0)
    needs_review = int(st.get("needs_review") or 0)
    auto_ok = int(st.get("auto_ok") or 0)
    approved = int(st.get("approved") or 0)
    failed = int(st.get("failed") or 0)
    has_active = bool(st.get("has_active_work"))

    left_items: list[Any] = [
        dmc.Badge(
            "Worker đang chạy" if worker_alive else "Worker ngoại tuyến",
            color="teal" if worker_alive else "orange",
            variant="light",
            size="sm",
            leftSection=DashIconify(
                icon="lucide:activity" if worker_alive else "lucide:pause-circle",
                width=12,
            ),
        ),
    ]
    if processing > 0:
        left_items.append(
            dmc.Badge(
                f"Đang quét OCR: {processing}",
                color="blue",
                variant="filled",
                size="sm",
                leftSection=dmc.Loader(size=10, color="white", type="oval"),
            )
        )
    if pending > 0:
        left_items.append(
            dmc.Badge(
                f"Chờ quét: {pending}",
                color="indigo",
                variant="light",
                size="sm",
                leftSection=DashIconify(icon="lucide:clock", width=12),
            )
        )
    left_items.extend(
        [
            dmc.Badge(f"Cần duyệt: {needs_review}", color="orange" if needs_review > 0 else "gray", variant="light", size="sm"),
            dmc.Badge(f"Tự động khớp: {auto_ok}", color="teal" if auto_ok > 0 else "gray", variant="light", size="sm"),
            dmc.Badge(f"Đã duyệt: {approved}", color="green" if approved > 0 else "gray", variant="outline", size="sm"),
        ]
    )
    if failed > 0:
        left_items.append(dmc.Badge(f"Lỗi quét: {failed}", color="red", variant="light", size="sm"))

    right_note: Any = (
        dmc.Group(
            [
                dmc.Loader(size=11, type="oval"),
                dmc.Text("Đang tự cập nhật mỗi 3 giây...", size="xs", c="dimmed"),
            ],
            gap=6,
        )
        if has_active
        else dmc.Text("Hàng đợi OCR đã xử lý xong.", size="xs", c="dimmed")
    )

    content = [
        dmc.Group(left_items, gap="xs", wrap="wrap", align="center"),
        right_note,
    ]
    return content, (not has_active)


@callback(
    Output("ocr-docs-store", "data"),
    Output("ocr-doc-count-badge", "children"),
    Output("ocr-pending-my-approval-badge", "children"),
    Output("ocr-pending-my-approval-badge", "color"),
    Output("ocr-filter-status", "data"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-btn-refresh", "n_clicks"),
    Input("ocr-queue-poll-interval", "n_intervals"),
    Input("ocr-filter-search", "value"),
    Input("ocr-filter-doctype", "value"),
    Input("ocr-filter-status", "value"),
    Input("ocr-filter-source-channel", "value"),
    Input("ocr-filter-date-from", "value"),
    Input("ocr-filter-date-to", "value"),
)
def load_ocr_docs_list(
    _seq: int | None,
    _refresh_clicks: int | None,
    _poll_ticks: int | None,
    search: str | None,
    doctype: str | None,
    status: str | None,
    source_channel: str | None,
    date_from: str | None,
    date_to: str | None,
) -> tuple[list[dict[str, Any]], str, str, str, list[dict[str, str]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return [], "0", "Chờ tôi duyệt (0)", "gray", _build_status_filter_options(0)

    pend_res = list_pending_for_user(ctx, entity_type="OCR_DOC")
    pending_count = len(pend_res.data) if (pend_res.ok and isinstance(pend_res.data, list)) else 0
    badge_label = f"Chờ tôi duyệt ({pending_count})"
    badge_color = "orange" if pending_count > 0 else "gray"
    status_options = _build_status_filter_options(pending_count)

    eff_status = (status or "").strip().upper()
    if eff_status in _APPROVAL_FILTER_VALUES:
        res = list_ocr_docs(
            ctx,
            doc_type_code=doctype or None,
            review_status="ALL",
            approval_filter=eff_status,
            source_channel=source_channel or None,
            date_from=date_from or None,
            date_to=date_to or None,
            search=(search or "").strip() or None,
        )
    else:
        res = list_ocr_docs(
            ctx,
            doc_type_code=doctype or None,
            review_status=eff_status or None,
            source_channel=source_channel or None,
            date_from=date_from or None,
            date_to=date_to or None,
            search=(search or "").strip() or None,
        )
    if not res.ok or not isinstance(res.data, list):
        return [], "0", badge_label, badge_color, status_options
    rows = [_normalize_doc_row(d) for d in res.data]
    return rows, str(len(rows)), badge_label, badge_color, status_options


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-selected-doc-id", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-upload-files", "contents"),
    State("ocr-upload-files", "filename"),
    State("ocr-upload-doctype", "value"),
    State("ocr-upload-provider", "value"),
    State("ocr-upload-bg-worker", "checked"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_upload_ocr_files(
    contents: str | list[str] | None,
    filenames: str | list[str] | None,
    doctype_code: str | None,
    provider_val: str | None,
    bg_worker: bool | None,
    seq: int | None,
) -> tuple[Any, Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    files = _decode_upload_contents(contents, filenames)
    if not files:
        return no_update, no_update, [toast_warning("Không đọc được nội dung tệp tải lên.")]

    provider_id: int | None = None
    if provider_val and provider_val != "OFFLINE":
        try:
            provider_id = int(provider_val)
        except ValueError:
            provider_id = None

    run_bg = bool(bg_worker)
    res = create_ocr_upload_batch(
        ctx,
        files=files,
        doc_type_code=doctype_code or "AUTO",
        provider_id=provider_id,
        process_immediately=not run_bg,
    )
    if not res.ok or not isinstance(res.data, dict):
        return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể tải lên chứng từ."))]

    docs = list(res.data.get("docs") or [])
    first_id = docs[0]["id"] if docs else no_update
    ok_msg = (
        f"Đã đưa {len(docs)} tệp chứng từ vào hàng đợi OCR chạy nền qua Worker."
        if run_bg
        else f"Đã quét thành công {len(docs)} tệp chứng từ."
    )
    return (
        int(seq or 0) + 1,
        first_id,
        [toast_success(ok_msg)],
    )


def _format_duration_sec(ms: int | float | None) -> str:
    if ms is None:
        return "—"
    sec = max(0.0, float(ms) / 1000.0)
    if sec < 10.0:
        return f"{sec:.2f}s"
    return f"{sec:.1f}s"


@callback(
    Output("ocr-doc-empty-state", "className"),
    Output("ocr-doc-detail-panel", "className"),
    Output("ocr-active-doc-meta", "data"),
    Output("ocr-doc-badges-bar", "children"),
    Output("ocr-btn-open-trace-modal", "children"),
    Output("ocr-doc-preview-body", "children"),
    Output("ocr-validation-alert-slot", "children"),
    Output("ocr-header-form-fields", "children"),
    Output("ocr-review-note", "value"),
    Output("ocr-lines-initial-store", "data"),
    Output("ocr-lines-schema-store", "data"),
    Output("ocr-export-excel-link", "href"),
    Output("ocr-download-orig-link", "href"),
    Output("ocr-approval-tracker-wrap", "children"),
    Output("ocr-approval-action-bar", "className"),
    Output("ocr-btn-approval-submit", "className"),
    Output("ocr-btn-approval-submit", "children"),
    Output("ocr-btn-approval-recall", "className"),
    Output("ocr-btn-approval-approve", "className"),
    Output("ocr-btn-approval-approve", "children"),
    Output("ocr-btn-approval-sendback", "className"),
    Output("ocr-btn-approval-reject", "className"),
    Output("ocr-approval-mc-notice", "children"),
    Output("ocr-btn-approve-doc", "className"),
    Output("ocr-btn-approve-doc", "disabled"),
    Output("ocr-btn-reject-doc", "className"),
    Output("ocr-btn-reject-doc", "disabled"),
    Output("ocr-btn-save-doc", "disabled"),
    Output("ocr-btn-reprocess-doc", "disabled"),
    Output("ocr-btn-open-purge", "disabled"),
    Output("ocr-review-note", "disabled"),
    Output("ocr-btn-add-line", "disabled"),
    Output("ocr-btn-del-line", "disabled"),
    Input("ocr-selected-doc-id", "data"),
    Input("ocr-refresh-seq", "data"),
)
def load_ocr_doc_detail_view(
    selected_doc_id: int | None,
    _seq: int | None,
) -> tuple[Any, ...]:
    empty_ret: tuple[Any, ...] = (
        "ocr-pane-scroll",
        "ocr-detail-panel ocr-hidden",
        None,
        [],
        "Tổng: —",
        [],
        [],
        [],
        "",
        [],
        [],
        "#",
        "#",
        [],
        "ocr-hidden",
        "ocr-hidden",
        "Trình phê duyệt",
        "ocr-hidden",
        "ocr-hidden",
        "Phê duyệt",
        "ocr-hidden",
        "ocr-hidden",
        [],
        "",
        False,
        "",
        False,
        False,
        False,
        False,
        False,
        False,
        False,
    )
    if not selected_doc_id:
        return empty_ret
    ctx = get_current_ctx()
    if ctx is None:
        return empty_ret

    res = get_ocr_doc_detail(ctx, int(selected_doc_id))
    if not res.ok or not isinstance(res.data, dict):
        return empty_ret

    doc = res.data
    conf = doc.get("confidence_score")
    conf_label = f"{round(float(conf) * 100)}%" if conf is not None else "—"

    raw_ocr = doc.get("raw_ocr") if isinstance(doc.get("raw_ocr"), dict) else {}
    src_ch = str(doc.get("source_channel") or "WEB_UI").upper()
    ch_code = str(doc.get("channel_code") or "").strip()
    sc_label, sc_color, sc_icon = _SOURCE_CHANNEL_BADGE_MAP.get(src_ch, (src_ch, "gray", "lucide:file"))
    if ch_code:
        sc_label = f"{sc_label} · {ch_code}"

    status_badge_el = (
        dmc.Badge(
            "Đang quét OCR",
            color="blue",
            variant="filled",
            size="sm",
            leftSection=dmc.Loader(size=10, color="white", type="oval"),
        )
        if doc.get("is_processing")
        else _status_badge(str(doc.get("review_status") or "PENDING"))
    )

    badge_items: list[Any] = [
        dmc.Text(str(doc.get("file_name") or ""), size="xs", fw=600, lineClamp=1),
        dmc.Badge(str(doc.get("doc_type_code") or "INVOICE"), size="sm", variant="light", color="blue"),
        status_badge_el,
    ]
    approval_state = str(doc.get("approval_state") or "NONE").upper()
    if approval_state in ("IN_PROGRESS", "SENT_BACK"):
        ap_label, ap_color, ap_icon = _APPROVAL_STATE_BADGE_MAP[approval_state]
        badge_items.append(
            dmc.Badge(
                ap_label,
                size="sm",
                variant="light",
                color=ap_color,
                leftSection=DashIconify(icon=ap_icon, width=12),
            )
        )
    badge_items.extend(
        [
            dmc.Badge(
                sc_label,
                size="sm",
                variant="light",
                color=sc_color,
                leftSection=DashIconify(icon=sc_icon, width=12),
            ),
            dmc.Badge(
                f"Tin cậy: {conf_label}",
                size="sm",
                variant="outline",
                color="gray",
                leftSection=DashIconify(icon="lucide:gauge", width=12),
            ),
        ]
    )
    if str(doc.get("review_status") or "").upper() == "APPROVED":
        badge_items.append(
            dmc.Anchor(
                dmc.Badge(
                    "Outbound Webhook",
                    size="sm",
                    variant="outline",
                    color="teal",
                    leftSection=DashIconify(icon="lucide:send", width=11),
                ),
                href="/integrations",
                underline="never",
            )
        )
    ollama_metrics = raw_ocr.get("ollama_metrics") if isinstance(raw_ocr, dict) else None
    if isinstance(ollama_metrics, dict) and ollama_metrics.get("model_used"):
        ol_model = str(ollama_metrics.get("model_used") or "")
        dur_ms = int(ollama_metrics.get("duration_ms") or 0)
        dur_txt = f" · {dur_ms / 1000:.1f}s" if dur_ms > 0 else ""
        vis_tag = " · Vision" if ollama_metrics.get("used_vision_fallback") else ""
        badge_items.append(
            dmc.Badge(
                f"Ollama: {ol_model}{vis_tag}{dur_txt}",
                size="sm",
                variant="light",
                color="violet",
                leftSection=DashIconify(icon="lucide:cpu", width=12),
            )
        )

    badges = dmc.Group(
        badge_items,
        gap="xs",
        wrap="wrap",
    )

    trace = raw_ocr.get("processing_trace") if isinstance(raw_ocr, dict) else None
    total_ms: int | None = None
    if isinstance(trace, dict) and trace.get("total_duration_ms") is not None:
        total_ms = int(trace["total_duration_ms"])
    elif isinstance(ollama_metrics, dict) and ollama_metrics.get("duration_ms"):
        total_ms = int(ollama_metrics["duration_ms"])
    trace_chip_label = f"Tổng: {_format_duration_sec(total_ms)}"

    raw_tl = doc.get("approval_timeline")
    timeline: dict[str, Any] = raw_tl if isinstance(raw_tl, dict) else {}
    is_locked = bool(timeline.get("is_locked_for_edit")) or approval_state in ("IN_PROGRESS", "APPROVED")
    has_policy = bool(timeline.get("has_matching_policy"))
    direct_allowed = bool(timeline.get("direct_approve_allowed"))
    can_submit = bool(timeline.get("can_submit"))
    submit_label = str(timeline.get("submit_label") or "Trình phê duyệt")
    can_recall = bool(timeline.get("can_recall"))
    can_act = bool(timeline.get("can_act_current_step"))
    curr_step_no = timeline.get("current_step_no")
    approve_step_label = f"Phê duyệt Cấp {curr_step_no}" if curr_step_no is not None else "Phê duyệt"
    mc_reason = str(timeline.get("maker_checker_blocked_reason") or "").strip()

    has_instance = isinstance(timeline.get("instance"), dict) and bool(timeline.get("instance"))
    tracker_ui: Any = (
        render_approval_flow_tracker(
            timeline,
            open_modal_btn_id="ocr-approval-open-modal",
        )
        if has_instance
        else []
    )
    mc_notice_ui: Any = (
        dmc.Badge(
            mc_reason,
            color="orange",
            variant="light",
            size="sm",
            leftSection=DashIconify(icon="lucide:shield-alert", width=13),
        )
        if mc_reason
        else []
    )

    hide_direct_approve = has_policy and not direct_allowed
    show_approval_bar = can_submit or can_recall or can_act or bool(mc_reason)

    meta = {
        "id": int(doc["id"]),
        "row_version": int(doc.get("row_version") or 1),
        "doc_type_code": str(doc.get("doc_type_code") or "INVOICE"),
        "is_purged": bool(doc.get("is_purged")),
        "file_name": str(doc.get("file_name") or ""),
        "source_kind": str(doc.get("source_kind") or ""),
        "extraction_method": str(doc.get("extraction_method") or ""),
        "processing_trace": trace if isinstance(trace, dict) else None,
        "ollama_metrics": ollama_metrics if isinstance(ollama_metrics, dict) else None,
        "approval_timeline": timeline,
    }
    doc_id = int(doc["id"])
    dt_schema = doc.get("doc_type_schema") or {}
    line_schema = list(dt_schema.get("line_schema") or [])
    return (
        "ocr-pane-scroll ocr-hidden",
        "ocr-detail-panel",
        meta,
        badges,
        trace_chip_label,
        _render_doc_preview(doc),
        _render_validation_alert(doc),
        _render_header_form_fields(doc, locked=is_locked),
        str(doc.get("review_note") or ""),
        list(doc.get("lines") or []),
        line_schema,
        f"/download/ocr-export/{doc_id}",
        f"/download/ocr-doc/{doc_id}",
        tracker_ui,
        "ocr-approval-inline-group" if show_approval_bar else "ocr-hidden",
        "" if can_submit else "ocr-hidden",
        submit_label,
        "" if can_recall else "ocr-hidden",
        "" if can_act else "ocr-hidden",
        approve_step_label,
        "" if can_act else "ocr-hidden",
        "" if can_act else "ocr-hidden",
        mc_notice_ui,
        "ocr-hidden" if hide_direct_approve else "",
        hide_direct_approve or is_locked,
        "ocr-hidden" if hide_direct_approve else "",
        hide_direct_approve or is_locked,
        is_locked,
        is_locked,
        is_locked,
        is_locked,
        is_locked,
        is_locked,
    )


def _build_approval_history_modal_response(
    meta: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return False, "Sơ đồ luồng phê duyệt và nhật ký tiến trình", []
    if not isinstance(meta, dict) or not meta.get("id"):
        return (
            True,
            "Quy trình phê duyệt chứng từ",
            dmc.Alert(
                "Vui lòng chọn một chứng từ trong danh sách bên trái để xem sơ đồ luồng phê duyệt và nhật ký tiến trình từng bước.",
                color="blue",
                icon=DashIconify(icon="lucide:info", width=16),
                p="xs",
            ),
        )
    doc_id = int(meta["id"])
    res = get_entity_approval_timeline(ctx, "OCR_DOC", doc_id)
    timeline = res.data if (res.ok and isinstance(res.data, dict)) else (meta.get("approval_timeline") or {})
    fname = str(meta.get("file_name") or f"Chứng từ #{doc_id}")
    return (
        True,
        f"Quy trình phê duyệt & Track Log — {fname}",
        render_approval_history_modal_content(
            timeline,
            reassign_btn_id="ocr-btn-open-reassign",
        ),
    )


@callback(
    Output("ocr-approval-history-modal", "opened"),
    Output("ocr-approval-history-modal", "title"),
    Output("ocr-approval-history-content", "children"),
    Input("ocr-approval-open-modal", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_approval_history_modal(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update
    return _build_approval_history_modal_response(meta)


@callback(
    Output("ocr-approval-history-modal", "opened", allow_duplicate=True),
    Output("ocr-approval-history-modal", "title", allow_duplicate=True),
    Output("ocr-approval-history-content", "children", allow_duplicate=True),
    Input("ocr-btn-open-workflows", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_approval_history_modal_from_toolbar(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update
    return _build_approval_history_modal_response(meta)


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-approval-submit", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    State("ocr-review-note", "value"),
    State("ocr-refresh-seq", "data"),
    running=[(Output("ocr-btn-approval-submit", "loading"), True, False)],
    prevent_initial_call=True,
)
def handle_approval_submit(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
    review_note: str | None,
    seq: int | None,
) -> tuple[Any, Any]:
    if not n_clicks:
        return no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    if not isinstance(meta, dict) or not meta.get("id"):
        return no_update, [toast_warning("Vui lòng chọn chứng từ trước khi trình phê duyệt.")]

    doc_id = int(meta["id"])
    res = submit_for_approval(
        ctx,
        "OCR_DOC",
        doc_id,
        note=(review_note or "").strip() or None,
    )
    if not res.ok or not isinstance(res.data, dict):
        return no_update, [toast_error(_clean_msg(res.message or "Không thể trình phê duyệt chứng từ."))]

    inst = res.data.get("instance") or {}
    if str(inst.get("status") or "").upper() == "APPROVED":
        msg = "Đã trình và hoàn tất phê duyệt tự động (toàn bộ cấp duyệt thỏa điều kiện bỏ qua)."
    else:
        round_no = inst.get("round_no", 1)
        step_no = inst.get("current_step_no", 1)
        msg = f"Đã trình phê duyệt thành công (Vòng {round_no}, chờ duyệt Cấp {step_no})."
    return int(seq or 0) + 1, [toast_success(msg)]


@callback(
    Output("ocr-approval-action-modal", "opened", allow_duplicate=True),
    Output("ocr-approval-action-modal", "title"),
    Output("ocr-approval-action-content", "children", allow_duplicate=True),
    Output("ocr-approval-action-comment", "value"),
    Output("ocr-approval-action-comment", "label"),
    Output("ocr-approval-action-comment", "withAsterisk"),
    Output("ocr-approval-action-comment", "placeholder"),
    Output("ocr-approval-action-confirm", "children"),
    Output("ocr-approval-action-confirm", "color"),
    Output("ocr-approval-pending-action", "data"),
    Input("ocr-btn-approval-approve", "n_clicks"),
    Input("ocr-btn-approval-sendback", "n_clicks"),
    Input("ocr-btn-approval-reject", "n_clicks"),
    Input("ocr-btn-approval-recall", "n_clicks"),
    Input("ocr-approval-action-cancel", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_or_cancel_approval_action_modal(
    _approve_clicks: int | None,
    _sendback_clicks: int | None,
    _reject_clicks: int | None,
    _recall_clicks: int | None,
    _cancel_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[Any, ...]:
    if not dash_ctx.triggered or not dash_ctx.triggered[0].get("value"):
        return (no_update,) * 10
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-approval-action-cancel":
        return (False, no_update, [], "", no_update, no_update, no_update, no_update, no_update, None)

    if not isinstance(meta, dict) or not meta.get("id"):
        return (False, no_update, [], "", no_update, no_update, no_update, no_update, no_update, None)

    raw_tl = meta.get("approval_timeline")
    timeline: dict[str, Any] = raw_tl if isinstance(raw_tl, dict) else {}
    raw_inst = timeline.get("instance")
    inst: dict[str, Any] | None = raw_inst if isinstance(raw_inst, dict) else None
    if not inst or not inst.get("id"):
        return (False, no_update, [], "", no_update, no_update, no_update, no_update, no_update, None)

    fname = str(meta.get("file_name") or f"Chứng từ #{meta['id']}")
    step_no = timeline.get("current_step_no")
    step_name = str(timeline.get("current_step_name") or "")
    req_override = bool(timeline.get("require_comment_on_approve"))
    step_suffix = f"Cấp {step_no}" if step_no is not None else "cấp hiện tại"
    step_full = f"{step_suffix}: {step_name}" if step_name else step_suffix

    action_code = ""
    title = "Xác nhận thao tác phê duyệt"
    content: Any = []
    label = "Ghi chú / Lý do"
    required = False
    placeholder = "Nhập ghi chú xử lý..."
    confirm_label = "Xác nhận"
    confirm_color = "teal"

    if trig == "ocr-btn-approval-approve":
        action_code = "APPROVE"
        title = f"Xác nhận phê duyệt — {step_suffix}"
        required = req_override
        label = "Ghi chú phê duyệt"
        if req_override:
            content = dmc.Alert(
                "Chứng từ đang có cảnh báo hoặc lỗi hậu kiểm Decimal. Bắt buộc nhập ghi chú xác nhận trước khi phê duyệt.",
                color="orange",
                icon=DashIconify(icon="lucide:alert-triangle", width=16),
                p="xs",
            )
            placeholder = "Nhập ghi chú xác nhận chấp nhận sai lệch hậu kiểm..."
        else:
            content = dmc.Alert(
                f"Xác nhận phê duyệt chứng từ {fname} tại {step_full}.",
                color="teal",
                icon=DashIconify(icon="lucide:check-circle-2", width=16),
                p="xs",
            )
            placeholder = "Nhập ghi chú phê duyệt (tùy chọn)..."
        confirm_label = f"Phê duyệt {step_suffix}"
        confirm_color = "teal"
    elif trig == "ocr-btn-approval-sendback":
        action_code = "SEND_BACK"
        title = f"Trả về sửa — {step_suffix}"
        required = True
        label = "Lý do trả về sửa"
        content = dmc.Alert(
            f"Trả chứng từ {fname} về để kiểm tra và chỉnh sửa lại trước khi trình duyệt tiếp.",
            color="orange",
            icon=DashIconify(icon="lucide:corner-up-left", width=16),
            p="xs",
        )
        placeholder = "Nhập rõ nội dung cần chỉnh sửa hoặc bổ sung..."
        confirm_label = "Xác nhận trả về sửa"
        confirm_color = "orange"
    elif trig == "ocr-btn-approval-reject":
        action_code = "REJECT"
        title = f"Từ chối phê duyệt — {step_suffix}"
        required = True
        label = "Lý do từ chối"
        content = dmc.Alert(
            f"Từ chối chứng từ {fname} sẽ kết thúc phiên phê duyệt hiện tại và chuyển trạng thái chứng từ sang Từ chối.",
            color="red",
            icon=DashIconify(icon="lucide:x-circle", width=16),
            p="xs",
        )
        placeholder = "Nhập lý do từ chối chứng từ..."
        confirm_label = "Xác nhận từ chối"
        confirm_color = "red"
    elif trig == "ocr-btn-approval-recall":
        action_code = "RECALL"
        title = "Thu hồi phiên trình phê duyệt"
        required = False
        label = "Lý do thu hồi"
        content = dmc.Alert(
            f"Thu hồi phiên trình phê duyệt hiện tại của chứng từ {fname}. Sau khi thu hồi, chứng từ sẽ được mở khóa chỉnh sửa.",
            color="blue",
            icon=DashIconify(icon="lucide:undo-2", width=16),
            p="xs",
        )
        placeholder = "Nhập lý do thu hồi (tùy chọn)..."
        confirm_label = "Xác nhận thu hồi"
        confirm_color = "blue"
    else:
        return (no_update,) * 10

    pending_payload = {
        "action": action_code,
        "instance_id": int(inst["id"]),
        "row_version": int(inst.get("row_version") or 1),
        "step_no": step_no,
        "require_comment": required,
    }
    return (
        True,
        title,
        content,
        "",
        label,
        required,
        placeholder,
        confirm_label,
        confirm_color,
        pending_payload,
    )


@callback(
    Output("ocr-approval-action-modal", "opened", allow_duplicate=True),
    Output("ocr-approval-action-content", "children", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-approval-action-confirm", "n_clicks"),
    State("ocr-approval-pending-action", "data"),
    State("ocr-approval-action-comment", "value"),
    State("ocr-refresh-seq", "data"),
    running=[(Output("ocr-approval-action-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_approval_action_modal(
    n_clicks: int | None,
    pending: dict[str, Any] | None,
    comment: str | None,
    seq: int | None,
) -> tuple[Any, Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return False, [], no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    if not isinstance(pending, dict) or not pending.get("instance_id") or not pending.get("action"):
        return False, [], no_update, [toast_warning("Không xác định được thao tác phê duyệt cần thực hiện.")]

    action_code = str(pending["action"]).upper()
    instance_id = int(pending["instance_id"])
    comment_clean = (comment or "").strip() or None
    require_comment = bool(pending.get("require_comment"))

    if require_comment and not comment_clean:
        warn_alert = dmc.Alert(
            "Vui lòng nhập lý do hoặc ghi chú bắt buộc trước khi xác nhận.",
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
        return True, warn_alert, no_update, [toast_warning("Vui lòng nhập lý do hoặc ghi chú bắt buộc.")]

    if action_code == "RECALL":
        res = recall_submission(ctx, instance_id, note=comment_clean)
        if not res.ok:
            err_msg = _clean_msg(res.message or "Không thể thu hồi phiên trình phê duyệt.")
            err_alert = dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs")
            return True, err_alert, no_update, [toast_error(err_msg)]
        return (
            False,
            [],
            int(seq or 0) + 1,
            [toast_success("Đã thu hồi phiên trình phê duyệt và mở khóa chỉnh sửa chứng từ.")],
        )

    eff_action: Literal["APPROVE", "SEND_BACK", "REJECT"]
    if action_code == "APPROVE":
        eff_action = "APPROVE"
    elif action_code == "SEND_BACK":
        eff_action = "SEND_BACK"
    elif action_code == "REJECT":
        eff_action = "REJECT"
    else:
        return False, [], no_update, [toast_error("Hành động phê duyệt không hợp lệ.")]

    try:
        dto = ApprovalActionDTO(
            action=eff_action,
            comment=comment_clean,
            row_version=int(pending["row_version"]) if pending.get("row_version") is not None else None,
        )
    except ValidationError as exc:
        err_msg = _format_validation_error(exc)
        err_alert = dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs")
        return True, err_alert, no_update, [toast_error(err_msg)]

    res = act_on_approval_step(ctx, instance_id, dto)
    if not res.ok or not isinstance(res.data, dict):
        err_msg = _clean_msg(res.message or "Không thể thực hiện thao tác phê duyệt.")
        err_alert = dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs")
        return True, err_alert, no_update, [toast_error(err_msg)]

    inst = res.data.get("instance") or {}
    inst_status = str(inst.get("status") or "").upper()
    step_no = pending.get("step_no")
    next_step_no = inst.get("current_step_no")

    if eff_action == "APPROVE":
        if inst_status == "APPROVED":
            enq = int(res.data.get("webhook_enqueued_count") or 0)
            if enq > 0:
                ok_msg = f"Đã hoàn tất phê duyệt chứng từ và đẩy sự kiện OCR_DOC_APPROVED vào {enq} hàng đợi Outbound Webhook."
            else:
                ok_msg = "Đã hoàn tất phê duyệt chứng từ ở cấp cuối cùng."
        elif step_no is not None and next_step_no == step_no:
            ok_msg = f"Đã ghi nhận xác nhận Cấp {step_no}, đang chờ người duyệt đồng thuận còn lại."
        else:
            ok_msg = f"Đã phê duyệt Cấp {step_no}, hồ sơ đã chuyển sang Cấp {next_step_no}."
    elif eff_action == "SEND_BACK":
        if inst_status == "SENT_BACK":
            ok_msg = "Đã trả chứng từ về cho người trình để chỉnh sửa."
        else:
            ok_msg = f"Đã trả chứng từ về Cấp {next_step_no} để kiểm tra lại."
    else:
        ok_msg = "Đã từ chối phê duyệt chứng từ."

    return False, [], int(seq or 0) + 1, [toast_success(ok_msg)]


# ---------------------------------------------------------------------------
# Duyệt hàng loạt (Bulk Approval), Ủy quyền của tôi & Điều phối lại (Task 133)
# ---------------------------------------------------------------------------


@callback(
    Output("ocr-btn-bulk-approve-open", "children"),
    Input("ocr-checked-doc-ids", "data"),
)
def sync_bulk_approve_button_label(checked_ids: list[Any] | None) -> str:
    ids = _parse_checked_doc_ids(checked_ids)
    return f"Duyệt hàng loạt ({len(ids)})" if ids else "Duyệt hàng loạt"


@callback(
    Output("ocr-bulk-approve-modal", "opened"),
    Output("ocr-bulk-approve-summary", "children"),
    Output("ocr-bulk-approve-comment", "value"),
    Output("ocr-bulk-approve-result", "children", allow_duplicate=True),
    Output("ocr-bulk-approve-confirm", "disabled"),
    Input("ocr-btn-bulk-approve-open", "n_clicks"),
    Input("ocr-bulk-approve-cancel", "n_clicks"),
    State("ocr-checked-doc-ids", "data"),
    State("ocr-docs-store", "data"),
    prevent_initial_call=True,
)
def open_or_cancel_bulk_approve_modal(
    _open_clicks: int | None,
    _cancel_clicks: int | None,
    checked_ids: list[Any] | None,
    docs_rows: list[dict[str, Any]] | None,
) -> tuple[Any, Any, Any, Any, Any]:
    if not dash_ctx.triggered or not dash_ctx.triggered[0].get("value"):
        return (no_update,) * 5
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-bulk-approve-cancel":
        return False, no_update, no_update, [], no_update

    ids = _parse_checked_doc_ids(checked_ids)
    if not ids:
        empty_alert = dmc.Alert(
            "Vui lòng tích chọn ít nhất 1 chứng từ trong danh sách bên trái.",
            color="blue",
            icon=DashIconify(icon="lucide:info", width=16),
            p="xs",
        )
        return True, empty_alert, "", [], True

    docs_map = {
        int(r["id"]): str(r.get("file_name") or f"Chứng từ {r['id']}")
        for r in (docs_rows or [])
        if isinstance(r, dict) and r.get("id") is not None
    }
    preview_badges = [
        dmc.Badge(
            docs_map.get(doc_id, f"ID {doc_id}"),
            size="xs",
            variant="light",
            color="blue",
        )
        for doc_id in ids[:6]
    ]
    if len(ids) > 6:
        preview_badges.append(
            dmc.Badge(
                f"và {len(ids) - 6} chứng từ khác",
                size="xs",
                variant="outline",
                color="gray",
            )
        )
    summary_ui = dmc.Stack(
        [
            dmc.Alert(
                f"Đã chọn {len(ids)} chứng từ để phê duyệt hàng loạt. Chỉ các chứng từ đang ở cấp cho phép duyệt hàng loạt và hợp lệ Maker–Checker mới được duyệt.",
                color="teal",
                icon=DashIconify(icon="lucide:layers", width=16),
                p="xs",
            ),
            dmc.Group(preview_badges, gap=4, wrap="wrap"),
        ],
        gap="xs",
    )
    return True, summary_ui, "", [], False


@callback(
    Output("ocr-bulk-approve-result", "children", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-checked-doc-ids", "data"),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-bulk-approve-confirm", "n_clicks"),
    State("ocr-checked-doc-ids", "data"),
    State("ocr-bulk-approve-comment", "value"),
    State("ocr-refresh-seq", "data"),
    State("ocr-docs-store", "data"),
    running=[
        (Output("ocr-bulk-approve-confirm", "loading"), True, False),
        (Output("ocr-bulk-approve-progress", "className"), "", "ocr-hidden"),
    ],
    prevent_initial_call=True,
)
def confirm_bulk_approve_modal(
    n_clicks: int | None,
    checked_ids: list[Any] | None,
    comment: str | None,
    seq: int | None,
    docs_rows: list[dict[str, Any]] | None,
) -> tuple[Any, Any, Any, Any]:
    if not n_clicks:
        return no_update, no_update, no_update, no_update
    ctx = get_current_ctx()
    if ctx is None:
        return (
            dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error("Phiên đăng nhập đã hết hạn.")],
        )

    ids = _parse_checked_doc_ids(checked_ids)
    if not ids:
        warn_msg = "Vui lòng tích chọn ít nhất 1 chứng từ trong danh sách bên trái."
        return (
            dmc.Alert(warn_msg, color="blue", icon=DashIconify(icon="lucide:info", width=16), p="xs"),
            no_update,
            no_update,
            [toast_warning(warn_msg)],
        )

    try:
        dto = ApprovalBulkApproveDTO(
            entity_type="OCR_DOC",
            entity_ids=ids,
            comment=(comment or "").strip() or None,
        )
    except ValidationError as exc:
        err_msg = _format_validation_error(exc)
        return (
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    res = bulk_approve_entities(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        err_msg = _clean_msg(res.message or "Không thể thực hiện phê duyệt hàng loạt.")
        return (
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    succeeded_ids = list(res.data.get("succeeded_ids") or [])
    skipped_items = list(res.data.get("skipped") or [])
    docs_map = {
        int(r["id"]): str(r.get("file_name") or f"ID {r['id']}")
        for r in (docs_rows or [])
        if isinstance(r, dict) and r.get("id") is not None
    }

    summary_line = f"Thành công: {len(succeeded_ids)} · Bỏ qua: {len(skipped_items)}"
    result_blocks: list[Any] = [
        dmc.Alert(
            summary_line,
            color="teal" if succeeded_ids and not skipped_items else ("orange" if succeeded_ids else "red"),
            icon=DashIconify(
                icon="lucide:check-circle-2" if succeeded_ids and not skipped_items else "lucide:alert-triangle",
                width=16,
            ),
            p="xs",
        )
    ]
    if skipped_items:
        skip_rows: list[Any] = []
        for item in skipped_items[:15]:
            if not isinstance(item, dict):
                continue
            eid = item.get("entity_id")
            doc_label = docs_map.get(int(eid), f"ID {eid}") if eid is not None else "Chứng từ"
            reason = _clean_msg(str(item.get("reason") or "Không đủ điều kiện duyệt hàng loạt."))
            skip_rows.append(
                dmc.Text(f"{doc_label}: {reason}", size="xs", c="dimmed")
            )
        if len(skipped_items) > 15:
            skip_rows.append(
                dmc.Text(f"Và {len(skipped_items) - 15} chứng từ bỏ qua khác.", size="xs", c="dimmed")
            )
        result_blocks.append(dmc.Stack(skip_rows, gap=2))

    result_ui = dmc.Stack(result_blocks, gap="xs")
    if succeeded_ids:
        toast_item = (
            toast_success(f"Đã duyệt hàng loạt {len(succeeded_ids)} chứng từ.")
            if not skipped_items
            else toast_warning(f"Đã duyệt {len(succeeded_ids)} chứng từ, bỏ qua {len(skipped_items)} chứng từ.")
        )
        return result_ui, int(seq or 0) + 1, [], [toast_item]
    return result_ui, no_update, no_update, [toast_warning(f"Không có chứng từ nào được duyệt ({summary_line}).")]


def _render_ocr_delegation_list_for_ctx(ctx: Any, *, is_admin_user: bool) -> Any:
    res = list_approval_delegations(ctx)
    if not res.ok or not isinstance(res.data, list):
        return dmc.Alert(
            _clean_msg(res.message or "Không tải được danh sách ủy quyền phê duyệt."),
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
    return render_delegation_list(
        res.data,
        prefix="ocr",
        current_user_id=int(ctx.user_id),
        is_admin=is_admin_user,
        can_revoke_all=is_admin_user,
    )


@callback(
    Output("ocr-delegation-drawer", "opened"),
    Output("ocr-del-from-user", "data"),
    Output("ocr-del-from-user", "value", allow_duplicate=True),
    Output("ocr-del-to-user", "data"),
    Output("ocr-del-to-user", "value", allow_duplicate=True),
    Output("ocr-del-entity", "value", allow_duplicate=True),
    Output("ocr-del-policy", "data"),
    Output("ocr-del-policy", "value", allow_duplicate=True),
    Output("ocr-del-valid-from", "value", allow_duplicate=True),
    Output("ocr-del-valid-to", "value", allow_duplicate=True),
    Output("ocr-del-reason", "value", allow_duplicate=True),
    Output("ocr-del-feedback", "children", allow_duplicate=True),
    Output("ocr-del-list-wrap", "children", allow_duplicate=True),
    Input("ocr-btn-open-my-delegation", "n_clicks"),
    prevent_initial_call=True,
)
def open_ocr_delegation_drawer(n_clicks: int | None) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 13
    ctx = get_current_ctx()
    if ctx is None:
        return (False, [], None, [], None, "*", [], None, "", "", "", [], [])

    is_admin_user = bool(has_role(ctx, "ADMIN", "AD"))
    user_options, policy_options = _load_delegation_dropdown_options(ctx)
    vf_default, vt_default = default_delegation_window_vn()
    list_ui = _render_ocr_delegation_list_for_ctx(ctx, is_admin_user=is_admin_user)
    return (
        True,
        user_options,
        str(ctx.user_id),
        user_options,
        None,
        "OCR_DOC",
        policy_options,
        None,
        vf_default,
        vt_default,
        "",
        [],
        list_ui,
    )


@callback(
    Output("ocr-del-from-user", "value", allow_duplicate=True),
    Output("ocr-del-to-user", "value", allow_duplicate=True),
    Output("ocr-del-entity", "value", allow_duplicate=True),
    Output("ocr-del-policy", "value", allow_duplicate=True),
    Output("ocr-del-valid-from", "value", allow_duplicate=True),
    Output("ocr-del-valid-to", "value", allow_duplicate=True),
    Output("ocr-del-reason", "value", allow_duplicate=True),
    Output("ocr-del-feedback", "children", allow_duplicate=True),
    Input("ocr-del-reset-btn", "n_clicks"),
    prevent_initial_call=True,
)
def reset_ocr_delegation_form(n_clicks: int | None) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 8
    ctx = get_current_ctx()
    vf_default, vt_default = default_delegation_window_vn()
    from_val = str(ctx.user_id) if ctx is not None else None
    return from_val, None, "OCR_DOC", None, vf_default, vt_default, "", []


@callback(
    Output("ocr-del-feedback", "children", allow_duplicate=True),
    Output("ocr-del-list-wrap", "children", allow_duplicate=True),
    Output("ocr-del-to-user", "value", allow_duplicate=True),
    Output("ocr-del-reason", "value", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-del-save-btn", "n_clicks"),
    State("ocr-del-from-user", "value"),
    State("ocr-del-to-user", "value"),
    State("ocr-del-entity", "value"),
    State("ocr-del-policy", "value"),
    State("ocr-del-valid-from", "value"),
    State("ocr-del-valid-to", "value"),
    State("ocr-del-reason", "value"),
    State("ocr-refresh-seq", "data"),
    running=[(Output("ocr-del-save-btn", "loading"), True, False)],
    prevent_initial_call=True,
)
def save_ocr_delegation(
    n_clicks: int | None,
    from_user_val: str | None,
    to_user_val: str | None,
    entity_val: str | None,
    policy_val: str | None,
    valid_from_val: str | None,
    valid_to_val: str | None,
    reason_val: str | None,
    seq: int | None,
) -> tuple[Any, ...]:
    if not n_clicks:
        return (no_update,) * 6
    ctx = get_current_ctx()
    if ctx is None:
        return (
            dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error("Phiên đăng nhập đã hết hạn.")],
        )

    if not to_user_val:
        msg = "Vui lòng chọn người nhận ủy quyền phê duyệt."
        return (
            dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_warning(msg)],
        )

    vf_iso = vn_datetime_local_to_utc_iso(valid_from_val)
    vt_iso = vn_datetime_local_to_utc_iso(valid_to_val)
    if not vf_iso or not vt_iso:
        msg = "Vui lòng nhập đầy đủ thời điểm bắt đầu và kết thúc ủy quyền."
        return (
            dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_warning(msg)],
        )

    is_admin_user = bool(has_role(ctx, "ADMIN", "AD"))
    try:
        dto = ApprovalDelegationSaveDTO(
            from_user_id=int(from_user_val) if (is_admin_user and from_user_val) else int(ctx.user_id),
            to_user_id=int(to_user_val),
            entity_type=(entity_val or "*").strip().upper(),
            policy_id=int(policy_val) if policy_val else None,
            valid_from=vf_iso,
            valid_to=vt_iso,
            reason=(reason_val or "").strip() or None,
        )
    except (ValidationError, ValueError) as exc:
        err_msg = _format_validation_error(exc) if isinstance(exc, ValidationError) else _clean_msg(str(exc))
        return (
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    res = save_approval_delegation(ctx, dto)
    if not res.ok:
        err_msg = _clean_msg(res.message or "Không thể lưu lịch ủy quyền phê duyệt.")
        return (
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    list_ui = _render_ocr_delegation_list_for_ctx(ctx, is_admin_user=is_admin_user)
    ok_msg = "Đã lưu lịch ủy quyền phê duyệt thành công."
    return (
        dmc.Alert(ok_msg, color="teal", icon=DashIconify(icon="lucide:check-circle-2", width=16), p="xs"),
        list_ui,
        None,
        "",
        int(seq or 0) + 1,
        [toast_success(ok_msg)],
    )


@callback(
    Output("ocr-del-feedback", "children", allow_duplicate=True),
    Output("ocr-del-list-wrap", "children", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "ocr-del-revoke", "id": ALL}, "n_clicks"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def revoke_ocr_delegation(
    _revoke_clicks: list[int | None],
    seq: int | None,
) -> tuple[Any, Any, Any, Any]:
    if not dash_ctx.triggered or not dash_ctx.triggered[0].get("value"):
        return no_update, no_update, no_update, no_update
    trig_id = dash_ctx.triggered_id
    if not isinstance(trig_id, dict) or trig_id.get("id") is None:
        return no_update, no_update, no_update, no_update

    ctx = get_current_ctx()
    if ctx is None:
        return (
            dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error("Phiên đăng nhập đã hết hạn.")],
        )

    res = revoke_approval_delegation(ctx, int(trig_id["id"]))
    if not res.ok:
        err_msg = _clean_msg(res.message or "Không thể thu hồi lịch ủy quyền.")
        return (
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    is_admin_user = bool(has_role(ctx, "ADMIN", "AD"))
    list_ui = _render_ocr_delegation_list_for_ctx(ctx, is_admin_user=is_admin_user)
    ok_msg = "Đã thu hồi lịch ủy quyền phê duyệt."
    return (
        dmc.Alert(ok_msg, color="teal", icon=DashIconify(icon="lucide:check-circle-2", width=16), p="xs"),
        list_ui,
        int(seq or 0) + 1,
        [toast_success(ok_msg)],
    )


@callback(
    Output("ocr-reassign-modal", "opened", allow_duplicate=True),
    Output("ocr-reassign-info", "children", allow_duplicate=True),
    Output("ocr-reassign-target-type", "value"),
    Output("ocr-reassign-target-refs", "data", allow_duplicate=True),
    Output("ocr-reassign-target-refs", "value", allow_duplicate=True),
    Output("ocr-reassign-reason", "value"),
    Output("ocr-reassign-catalog-store", "data"),
    Input("ocr-btn-open-reassign", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_ocr_reassign_modal(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[Any, ...]:
    """Mở Modal Điều phối lại từ nút động trong Modal Quy trình (callback riêng chuẩn CAND-UI-005)."""
    if not n_clicks:
        return (no_update,) * 7
    ctx = get_current_ctx()
    if ctx is None or not isinstance(meta, dict) or not meta.get("id"):
        return (no_update,) * 7

    doc_id = int(meta["id"])
    tl_res = get_entity_approval_timeline(ctx, "OCR_DOC", doc_id)
    timeline = tl_res.data if (tl_res.ok and isinstance(tl_res.data, dict)) else (meta.get("approval_timeline") or {})
    inst = timeline.get("instance") if isinstance(timeline, dict) else None
    if not isinstance(inst, dict) or not inst.get("id") or str(inst.get("status") or "").upper() != "IN_PROGRESS":
        return (no_update,) * 7

    step_no = timeline.get("current_step_no") or inst.get("current_step_no")
    if step_no is None:
        return (no_update,) * 7
    step_name = str(timeline.get("current_step_name") or f"Cấp {step_no}")
    fname = str(meta.get("file_name") or f"Chứng từ {doc_id}")

    curr_tasks = list(timeline.get("current_round_tasks") or [])
    pending_task = next(
        (t for t in curr_tasks if isinstance(t, dict) and str(t.get("status") or "").upper() == "PENDING"),
        None,
    )
    default_type = (
        str(pending_task.get("assigned_type") or "ROLE").upper()
        if isinstance(pending_task, dict)
        else "ROLE"
    )
    if default_type not in ("ROLE", "USERS"):
        default_type = "ROLE"

    role_opts: list[dict[str, str]] = []
    user_opts: list[dict[str, str]] = []
    cat_res = get_rule_builder_catalog(ctx, entity_type="OCR_DOC")
    if cat_res.ok and isinstance(cat_res.data, dict):
        role_opts = [
            {"value": str(r["code"]), "label": f"{r['code']} — {r.get('name') or r['code']}"}
            for r in (cat_res.data.get("roles") or [])
            if isinstance(r, dict) and r.get("code")
        ]
        user_opts = [
            {"value": str(u["username"]), "label": f"{u['username']} — {u.get('full_name') or u['username']}"}
            for u in (cat_res.data.get("users") or [])
            if isinstance(u, dict) and u.get("username")
        ]

    active_opts = role_opts if default_type == "ROLE" else user_opts
    info_alert = dmc.Alert(
        f"Điều phối lại Cấp {step_no}: {step_name} cho chứng từ {fname}. Mọi thay đổi được ghi vết kiểm toán đầy đủ.",
        color="orange",
        icon=DashIconify(icon="lucide:user-cog", width=16),
        p="xs",
    )
    catalog_payload = {
        "instance_id": int(inst["id"]),
        "step_no": int(step_no),
        "step_name": step_name,
        "role_opts": role_opts,
        "user_opts": user_opts,
    }
    return True, info_alert, default_type, active_opts, [], "", catalog_payload


@callback(
    Output("ocr-reassign-modal", "opened", allow_duplicate=True),
    Input("ocr-reassign-cancel", "n_clicks"),
    prevent_initial_call=True,
)
def cancel_ocr_reassign_modal(n_clicks: int | None) -> Any:
    if not n_clicks:
        return no_update
    return False


@callback(
    Output("ocr-reassign-target-refs", "data", allow_duplicate=True),
    Output("ocr-reassign-target-refs", "value", allow_duplicate=True),
    Input("ocr-reassign-target-type", "value"),
    State("ocr-reassign-catalog-store", "data"),
    prevent_initial_call=True,
)
def sync_ocr_reassign_target_options(
    target_type: str | None,
    catalog: dict[str, Any] | None,
) -> tuple[Any, Any]:
    if not isinstance(catalog, dict):
        return no_update, no_update
    eff_type = str(target_type or "ROLE").upper()
    opts = list(catalog.get("user_opts") or []) if eff_type == "USERS" else list(catalog.get("role_opts") or [])
    return opts, []


@callback(
    Output("ocr-reassign-modal", "opened", allow_duplicate=True),
    Output("ocr-reassign-info", "children", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-approval-history-content", "children", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-reassign-confirm", "n_clicks"),
    State("ocr-reassign-target-type", "value"),
    State("ocr-reassign-target-refs", "value"),
    State("ocr-reassign-reason", "value"),
    State("ocr-reassign-catalog-store", "data"),
    State("ocr-active-doc-meta", "data"),
    State("ocr-refresh-seq", "data"),
    running=[(Output("ocr-reassign-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_ocr_reassign_modal(
    n_clicks: int | None,
    target_type: str | None,
    target_refs: list[str] | None,
    reason: str | None,
    catalog: dict[str, Any] | None,
    meta: dict[str, Any] | None,
    seq: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    if not n_clicks:
        return (no_update,) * 5
    ctx = get_current_ctx()
    if ctx is None:
        return (
            False,
            [],
            no_update,
            no_update,
            [toast_error("Phiên đăng nhập đã hết hạn.")],
        )
    if not isinstance(catalog, dict) or not catalog.get("instance_id") or not catalog.get("step_no"):
        msg = "Không xác định được bước phê duyệt đang chờ để điều phối lại."
        return (
            True,
            dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_warning(msg)],
        )

    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        msg = "Vui lòng nhập lý do điều phối lại (tối thiểu 3 ký tự)."
        return (
            True,
            dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_warning(msg)],
        )

    clean_refs = [str(x).strip() for x in (target_refs or []) if str(x or "").strip()]
    if not clean_refs:
        msg = "Vui lòng chọn ít nhất một vai trò hoặc người dùng nhận điều phối."
        return (
            True,
            dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_warning(msg)],
        )

    eff_target_type: Literal["ROLE", "USERS"] = "USERS" if str(target_type or "").upper() == "USERS" else "ROLE"
    try:
        dto = ApprovalAdminReassignDTO(
            instance_id=int(catalog["instance_id"]),
            step_no=int(catalog["step_no"]),
            target_type=eff_target_type,
            target_refs=clean_refs,
            reason=clean_reason,
        )
    except ValidationError as exc:
        err_msg = _format_validation_error(exc)
        return (
            True,
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    res = admin_reassign_step_task(ctx, dto)
    if not res.ok:
        err_msg = _clean_msg(res.message or "Không thể điều phối lại bước phê duyệt.")
        return (
            True,
            dmc.Alert(err_msg, color="red", icon=DashIconify(icon="lucide:alert-circle", width=16), p="xs"),
            no_update,
            no_update,
            [toast_error(err_msg)],
        )

    _, _, refreshed_history_ui = _build_approval_history_modal_response(meta)
    return (
        False,
        [],
        int(seq or 0) + 1,
        refreshed_history_ui,
        [toast_success(f"Đã điều phối lại Cấp {dto.step_no} thành công.")],
    )


@callback(
    Output("ocr-trace-modal", "opened"),
    Output("ocr-trace-modal", "title"),
    Output("ocr-trace-modal-content", "children"),
    Input("ocr-btn-open-trace-modal", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_processing_trace_modal(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[bool, str, Any]:
    if not n_clicks or not isinstance(meta, dict):
        return False, "Chi tiết thời gian xử lý chứng từ", []

    fname = str(meta.get("file_name") or f"Chứng từ #{meta.get('id', '')}")
    method = str(meta.get("extraction_method") or "OFFLINE_RULE")
    source_kind = str(meta.get("source_kind") or "")
    trace = meta.get("processing_trace")
    steps: list[dict[str, Any]] = list(trace.get("steps") or []) if isinstance(trace, dict) else []
    total_ms = int(trace.get("total_duration_ms") or 0) if isinstance(trace, dict) else 0

    if not steps:
        fallback_body = dmc.Alert(
            "Chứng từ này được quét trước khi bật ghi nhận chi tiết từng bước. Hãy bấm Quét lại để xem thời gian chi tiết Step 1, Step 2...",
            title="Chưa có dữ liệu từng bước",
            color="blue",
            icon=DashIconify(icon="lucide:info", width=16),
        )
        return True, f"Chi tiết thời gian xử lý — {fname}", fallback_body

    denom_ms = max(1, total_ms, sum(int(s.get("duration_ms") or 0) for s in steps))
    step_cards: list[Any] = []
    for idx, st in enumerate(steps, start=1):
        step_no = int(st.get("step_no") or idx)
        st_ms = int(st.get("duration_ms") or 0)
        st_status = str(st.get("status") or "ok")
        badge_color = "teal" if st_status == "ok" else ("orange" if st_status == "fallback" else "gray")
        pct = min(100, max(1 if st_ms > 0 else 0, round((st_ms / denom_ms) * 100)))
        detail_txt = str(st.get("detail") or "")
        step_cards.append(
            html.Div(
                className="ocr-trace-step-card",
                children=[
                    dmc.Group(
                        [
                            dmc.Group(
                                [
                                    dmc.Badge(f"Step {step_no}", size="xs", variant="filled", color=badge_color),
                                    dmc.Text(str(st.get("label") or f"Bước {step_no}"), size="xs", fw=600),
                                ],
                                gap="xs",
                            ),
                            dmc.Group(
                                [
                                    dmc.Text(_format_duration_sec(st_ms), size="xs", fw=700, className="ocr-mono-text"),
                                    dmc.Badge(f"{pct}%", size="xs", variant="outline", color="gray"),
                                ],
                                gap=6,
                            ),
                        ],
                        justify="space-between",
                        align="center",
                        wrap="wrap",
                    ),
                    dmc.Text(detail_txt, size="xs", c="dimmed") if detail_txt else None,
                    dmc.Progress(value=pct, size="xs", color=badge_color, radius="xl"),
                ],
            )
        )

    summary = dmc.Group(
        [
            dmc.Badge(f"Tổng thời gian: {_format_duration_sec(total_ms)}", size="sm", variant="light", color="cyan", leftSection=DashIconify(icon="lucide:timer", width=13)),
            dmc.Badge(f"Số bước: {len(steps)}", size="sm", variant="light", color="blue"),
            dmc.Badge(f"Nguồn: {source_kind or '—'}", size="sm", variant="outline", color="gray"),
            dmc.Badge(f"Phương thức: {method}", size="sm", variant="outline", color="violet"),
        ],
        gap="xs",
        wrap="wrap",
    )

    content = dmc.Stack([summary, dmc.Stack(step_cards, gap="xs")], gap="sm")
    return True, f"Chi tiết thời gian xử lý — {fname}", content


@callback(
    Output("ocr-preview-modal", "opened"),
    Output("ocr-preview-modal", "title"),
    Output("ocr-preview-modal-content", "children"),
    Input("ocr-btn-expand-preview", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    prevent_initial_call=True,
)
def open_fullscreen_preview_modal(
    n_clicks: int | None,
    meta: dict[str, Any] | None,
) -> tuple[bool, str, Any]:
    if not n_clicks or not meta or not meta.get("id"):
        return False, "Xem toàn màn hình tệp chứng từ gốc", []
    ctx = get_current_ctx()
    if ctx is None:
        return False, "Xem toàn màn hình tệp chứng từ gốc", []
    res = get_ocr_doc_detail(ctx, int(meta["id"]))
    if not res.ok or not isinstance(res.data, dict):
        return False, "Xem toàn màn hình tệp chứng từ gốc", []
    doc = res.data
    title = f"Tệp chứng từ gốc — {doc.get('file_name') or ('#' + str(doc['id']))}"
    return True, title, _render_doc_preview(doc, fullscreen=True)


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-save-doc", "n_clicks"),
    Input("ocr-btn-approve-doc", "n_clicks"),
    Input("ocr-btn-reject-doc", "n_clicks"),
    Input("ocr-btn-reprocess-doc", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    State({"type": "ocr-hdr-input", "field": ALL}, "value"),
    State({"type": "ocr-hdr-input", "field": ALL}, "id"),
    State("ocr-review-note", "value"),
    State("ocr-lines-draft-store", "data"),
    State("ocr-upload-provider", "value"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_doc_review_actions(
    _save_clicks: int | None,
    _approve_clicks: int | None,
    _reject_clicks: int | None,
    _reprocess_clicks: int | None,
    meta: dict[str, Any] | None,
    hdr_values: list[Any],
    hdr_ids: list[dict[str, Any]],
    review_note: str | None,
    lines_draft: list[dict[str, Any]] | None,
    provider_val: str | None,
    seq: int | None,
) -> tuple[Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    if not meta or not meta.get("id"):
        return no_update, [toast_warning("Vui lòng chọn chứng từ trước khi thao tác.")]

    trig = str(dash_ctx.triggered_id or "")
    doc_id = int(meta["id"])

    if trig == "ocr-btn-reprocess-doc":
        provider_id: int | None = None
        if provider_val and provider_val != "OFFLINE":
            try:
                provider_id = int(provider_val)
            except ValueError:
                provider_id = None
        res = reprocess_ocr_doc(ctx, doc_id, provider_id=provider_id)
        if not res.ok:
            return no_update, [toast_error(_clean_msg(res.message or "Không thể quét lại chứng từ."))]
        return int(seq or 0) + 1, [toast_success("Đã quét lại chứng từ thành công.")]

    header_dict: dict[str, Any] = {}
    for cid, val in zip(hdr_ids or [], hdr_values or [], strict=False):
        fname = str(cid.get("field") or "").strip()
        if fname:
            header_dict[fname] = val if (val is not None and str(val).strip() != "") else None

    target_status: Literal["AUTO_OK", "NEEDS_REVIEW", "APPROVED", "REJECTED"] | None = None
    success_msg = "Đã lưu nháp dữ liệu chứng từ."
    if trig == "ocr-btn-approve-doc":
        target_status = "APPROVED"
        success_msg = "Đã duyệt chứng từ."
    elif trig == "ocr-btn-reject-doc":
        target_status = "REJECTED"
        success_msg = "Đã đánh dấu từ chối chứng từ."

    try:
        line_dtos = [
            OcrLineDTO.model_validate({**ln, "line_no": int(ln.get("line_no") or idx)})
            for idx, ln in enumerate(lines_draft or [], start=1)
        ]
        dto = OcrDocReviewUpdateDTO(
            doc_type_code=str(meta.get("doc_type_code") or "INVOICE"),
            header=header_dict,
            lines=line_dtos,
            review_status=target_status,
            review_note=(review_note or "").strip() or None,
            row_version=int(meta.get("row_version") or 1),
        )
    except ValidationError as exc:
        return no_update, [toast_error(_format_validation_error(exc))]

    res = update_ocr_doc_review(ctx, doc_id, dto)
    if not res.ok:
        return no_update, [toast_error(_clean_msg(res.message or "Không thể lưu chứng từ."))]
    if trig == "ocr-btn-approve-doc" and isinstance(res.data, dict):
        enq = int(res.data.get("webhook_enqueued_count") or 0)
        if enq > 0:
            success_msg = f"Đã duyệt chứng từ và đẩy sự kiện OCR_DOC_APPROVED vào {enq} hàng đợi Outbound Webhook."
        else:
            success_msg = "Đã duyệt chứng từ (chưa có Outbound Webhook nào đăng ký nhận OCR_DOC_APPROVED)."
    return int(seq or 0) + 1, [toast_success(success_msg)]


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-push-dataset", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    State("ocr-push-dataset-select", "value"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_push_to_dataset(
    _clicks: int | None,
    meta: dict[str, Any] | None,
    dataset_val: str | None,
    seq: int | None,
) -> tuple[Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]
    if not meta or not meta.get("id"):
        return no_update, [toast_warning("Vui lòng chọn chứng từ trước.")]
    if not dataset_val:
        return no_update, [toast_warning("Vui lòng chọn Dataset đích trước khi đẩy dữ liệu.")]

    res = push_ocr_doc_to_dataset(ctx, int(meta["id"]), int(dataset_val))
    if not res.ok or not isinstance(res.data, dict):
        return no_update, [toast_error(_clean_msg(res.message or "Không thể đẩy dữ liệu sang Dataset."))]
    pushed = int(res.data.get("pushed_rows") or 0)
    return int(seq or 0) + 1, [toast_success(f"Đã đẩy {pushed} dòng dữ liệu sang Dataset thành công.")]


@callback(
    Output("ocr-purge-modal", "opened"),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-open-purge", "n_clicks"),
    Input("ocr-btn-cancel-purge", "n_clicks"),
    Input("ocr-btn-confirm-purge", "n_clicks"),
    State("ocr-active-doc-meta", "data"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_purge_modal(
    _open_clicks: int | None,
    _cancel_clicks: int | None,
    _confirm_clicks: int | None,
    meta: dict[str, Any] | None,
    seq: int | None,
) -> tuple[bool, Any, Any]:
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-btn-open-purge":
        if not meta or not meta.get("id"):
            return False, no_update, [toast_warning("Vui lòng chọn chứng từ trước.")]
        if meta.get("is_purged"):
            return False, no_update, [toast_warning("Tệp gốc của chứng từ này đã được xóa trước đó.")]
        return True, no_update, no_update
    if trig == "ocr-btn-cancel-purge":
        return False, no_update, no_update
    if trig == "ocr-btn-confirm-purge":
        ctx = get_current_ctx()
        if ctx is None or not meta or not meta.get("id"):
            return False, no_update, [toast_error("Không xác định được chứng từ cần xóa tệp gốc.")]
        res = purge_ocr_doc_file(ctx, int(meta["id"]))
        if not res.ok:
            return False, no_update, [toast_error(_clean_msg(res.message or "Không thể xóa tệp gốc."))]
        return False, int(seq or 0) + 1, [toast_success("Đã xóa tệp chứng từ gốc và ghi nhật ký kiểm toán.")]
    return False, no_update, no_update


# ---------------------------------------------------------------------------
# Server Callbacks — Tab 2: Loại chứng từ & Quy tắc đối tác
# ---------------------------------------------------------------------------


@callback(
    Output("ocr-doctypes-store", "data"),
    Output("ocr-doctype-list", "children"),
    Output("ocr-upload-doctype", "data"),
    Output("ocr-filter-doctype", "data"),
    Input("ocr-main-tabs", "value"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-selected-doctype-id", "data"),
)
def load_doctypes_list(
    _tab: str | None,
    _seq: int | None,
    selected_id: int | None,
) -> tuple[list[dict[str, Any]], list[Any], list[dict[str, str]], list[dict[str, str]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return [], [], [{"label": "AUTO — Tự nhận diện", "value": "AUTO"}], []
    res = list_ocr_doc_types(ctx, only_active=False)
    items = res.data if (res.ok and isinstance(res.data, list)) else []
    active_opts = [{"label": f"{d['code']} — {d['name']}", "value": str(d["code"])} for d in items if d.get("is_active", True)]
    upload_opts = [{"label": "AUTO — Tự nhận diện", "value": "AUTO"}, *active_opts]
    return items, _render_doctype_list_cards(items, selected_id), upload_opts, active_opts


@callback(
    Output("ocr-selected-doctype-id", "data"),
    Input({"type": "ocr-dt-card", "id": ALL}, "n_clicks"),
    Input("ocr-btn-new-doctype", "n_clicks"),
    State("ocr-selected-doctype-id", "data"),
    prevent_initial_call=True,
)
def select_doctype_card(
    _card_clicks: list[int | None],
    _new_clicks: int | None,
    current_id: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if trig == "ocr-btn-new-doctype":
        return None
    if isinstance(trig, dict) and trig.get("type") == "ocr-dt-card":
        trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not trig_val:
            return no_update
        return int(trig["id"])
    return current_id


@callback(
    Output("ocr-dt-code", "value"),
    Output("ocr-dt-name", "value"),
    Output("ocr-dt-desc", "value"),
    Output("ocr-dt-prompt-addendum", "value"),
    Output("ocr-dt-header-schema-json", "value"),
    Output("ocr-dt-line-schema-json", "value"),
    Output("ocr-dt-chk-line-math", "checked"),
    Output("ocr-dt-chk-subtotal", "checked"),
    Output("ocr-dt-chk-grand-total", "checked"),
    Output("ocr-dt-chk-qty-sum", "checked"),
    Output("ocr-dt-chk-tax-code", "checked"),
    Output("ocr-dt-tolerance", "value"),
    Output("ocr-dt-ollama-text-model", "value"),
    Output("ocr-dt-ollama-light-model", "value"),
    Output("ocr-dt-ollama-vision-model", "value"),
    Output("ocr-dt-ollama-strategy", "value"),
    Output("ocr-dt-ollama-num-ctx", "value"),
    Output("ocr-dt-ollama-keep-alive", "value"),
    Output("ocr-dt-ollama-privacy", "checked"),
    Output("ocr-hints-store", "data"),
    Input("ocr-selected-doctype-id", "data"),
    Input("ocr-doctypes-store", "data"),
    Input("ocr-refresh-seq", "data"),
)
def populate_doctype_form(
    selected_id: int | None,
    doctypes: list[dict[str, Any]] | None,
    _seq: int | None,
) -> tuple[Any, ...]:
    target = next((d for d in (doctypes or []) if selected_id is not None and int(d["id"]) == int(selected_id)), None)
    if target is None:
        return (
            "",
            "",
            "",
            "",
            "[]",
            "[]",
            True,
            True,
            True,
            False,
            False,
            1,
            "qwen2.5:7b",
            "qwen2.5:3b",
            "qwen2.5vl:7b",
            "text_layout_primary",
            8192,
            "10m",
            True,
            [],
        )

    vr = target.get("validation_rules") or {}
    ol = target.get("ollama_extension") or {}
    ctx = get_current_ctx()
    hints: list[dict[str, Any]] = []
    if ctx is not None:
        h_res = list_ocr_partner_hints(ctx, doc_type_code=str(target["code"]))
        if h_res.ok and isinstance(h_res.data, list):
            hints = h_res.data

    tol_val = vr.get("tolerance", 1)
    try:
        tol_num = float(tol_val)
    except (TypeError, ValueError):
        tol_num = 1.0

    ol_strategy = str(ol.get("strategy") or "text_layout_primary")
    if ol_strategy not in ("text_layout_primary", "vision_first"):
        ol_strategy = "text_layout_primary"
    ol_keep_alive = str(ol.get("keep_alive") or "10m")
    if ol_keep_alive not in {"5m", "10m", "30m", "0", "-1"}:
        ol_keep_alive = "10m"

    return (
        str(target.get("code") or ""),
        str(target.get("name") or ""),
        str(target.get("description") or ""),
        str(target.get("prompt_addendum") or ""),
        json.dumps(target.get("header_schema") or [], ensure_ascii=False, indent=2),
        json.dumps(target.get("line_schema") or [], ensure_ascii=False, indent=2),
        bool(vr.get("check_line_math", True)),
        bool(vr.get("check_subtotal_sum", True)),
        bool(vr.get("check_grand_total", True)),
        bool(vr.get("check_qty_sum", False)),
        bool(vr.get("check_tax_code_format", False)),
        tol_num,
        str(ol.get("primary_text_model") or "qwen2.5:7b"),
        str(ol.get("lightweight_text_model") or "qwen2.5:3b"),
        str(ol.get("vision_fallback_model") or "qwen2.5vl:7b"),
        ol_strategy,
        int(ol.get("num_ctx") or 8192),
        ol_keep_alive,
        bool(ol.get("local_privacy_mode", True)),
        hints,
    )


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-selected-doctype-id", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-save-doctype", "n_clicks"),
    Input("ocr-btn-del-doctype", "n_clicks"),
    State("ocr-selected-doctype-id", "data"),
    State("ocr-doctypes-store", "data"),
    State("ocr-dt-code", "value"),
    State("ocr-dt-name", "value"),
    State("ocr-dt-desc", "value"),
    State("ocr-dt-prompt-addendum", "value"),
    State("ocr-dt-header-schema-json", "value"),
    State("ocr-dt-line-schema-json", "value"),
    State("ocr-dt-chk-line-math", "checked"),
    State("ocr-dt-chk-subtotal", "checked"),
    State("ocr-dt-chk-grand-total", "checked"),
    State("ocr-dt-chk-qty-sum", "checked"),
    State("ocr-dt-chk-tax-code", "checked"),
    State("ocr-dt-tolerance", "value"),
    State("ocr-dt-ollama-text-model", "value"),
    State("ocr-dt-ollama-light-model", "value"),
    State("ocr-dt-ollama-vision-model", "value"),
    State("ocr-dt-ollama-strategy", "value"),
    State("ocr-dt-ollama-num-ctx", "value"),
    State("ocr-dt-ollama-keep-alive", "value"),
    State("ocr-dt-ollama-privacy", "checked"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_doctype_crud(
    _save_clicks: int | None,
    _del_clicks: int | None,
    selected_id: int | None,
    doctypes: list[dict[str, Any]] | None,
    code: str | None,
    name: str | None,
    desc: str | None,
    prompt_addendum: str | None,
    header_json_str: str | None,
    line_json_str: str | None,
    chk_line_math: bool | None,
    chk_subtotal: bool | None,
    chk_grand_total: bool | None,
    chk_qty_sum: bool | None,
    chk_tax_code: bool | None,
    tolerance: Any,
    ollama_text_model: str | None,
    ollama_light_model: str | None,
    ollama_vision_model: str | None,
    ollama_strategy: str | None,
    ollama_num_ctx: Any,
    ollama_keep_alive: str | None,
    ollama_privacy: bool | None,
    seq: int | None,
) -> tuple[Any, Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-btn-del-doctype":
        if not selected_id:
            return no_update, no_update, [toast_warning("Vui lòng chọn loại chứng từ cần xóa.")]
        res = delete_ocr_doc_type(ctx, int(selected_id))
        if not res.ok:
            return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể xóa loại chứng từ."))]
        return int(seq or 0) + 1, None, [toast_success("Đã xóa loại chứng từ.")]

    try:
        header_raw = json.loads(header_json_str or "[]")
        line_raw = json.loads(line_json_str or "[]")
        if not isinstance(header_raw, list) or not isinstance(line_raw, list):
            return no_update, no_update, [toast_error("Schema Header và Line phải là mảng JSON hợp lệ.")]
        header_schema = [OcrFieldSpec.model_validate(item) for item in header_raw]
        line_schema = [OcrFieldSpec.model_validate(item) for item in line_raw]
        val_rules = OcrValidationRules(
            check_line_math=bool(chk_line_math),
            check_subtotal_sum=bool(chk_subtotal),
            check_grand_total=bool(chk_grand_total),
            check_qty_sum=bool(chk_qty_sum),
            check_tax_code_format=bool(chk_tax_code),
            tolerance=Decimal(str(tolerance)) if tolerance is not None and str(tolerance).strip() != "" else Decimal("1"),
        )
        eff_strategy: Literal["text_layout_primary", "vision_first"] = (
            "vision_first" if ollama_strategy == "vision_first" else "text_layout_primary"
        )
        ollama_ext = OllamaExtensionConfig(
            primary_text_model=(ollama_text_model or "qwen2.5:7b").strip(),
            lightweight_text_model=(ollama_light_model or "qwen2.5:3b").strip(),
            vision_fallback_model=(ollama_vision_model or "qwen2.5vl:7b").strip(),
            strategy=eff_strategy,
            num_ctx=int(ollama_num_ctx or 8192),
            keep_alive=(ollama_keep_alive or "10m").strip(),
            local_privacy_mode=bool(ollama_privacy),
        )
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        msg = _format_validation_error(exc) if isinstance(exc, ValidationError) else f"Lỗi JSON cấu hình: {exc}"
        return no_update, no_update, [toast_error(_clean_msg(msg))]

    if selected_id:
        existing = next((d for d in (doctypes or []) if int(d["id"]) == int(selected_id)), None)
        dto_upd = OcrDocTypeUpdateDTO(
            name=(name or "").strip() or None,
            description=desc,
            header_schema=header_schema,
            line_schema=line_schema,
            validation_rules=val_rules,
            prompt_addendum=prompt_addendum,
            ollama_extension=ollama_ext,
            row_version=int(existing["row_version"]) if existing and existing.get("row_version") else None,
        )
        res = update_ocr_doc_type(ctx, int(selected_id), dto_upd)
        if not res.ok:
            return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể cập nhật loại chứng từ."))]
        return int(seq or 0) + 1, int(selected_id), [toast_success("Đã cập nhật loại chứng từ.")]

    try:
        dto_new = OcrDocTypeCreateDTO(
            code=(code or "").strip(),
            name=(name or "").strip(),
            description=desc,
            header_schema=header_schema,
            line_schema=line_schema,
            validation_rules=val_rules,
            prompt_addendum=prompt_addendum,
            ollama_extension=ollama_ext,
        )
    except ValidationError as exc:
        return no_update, no_update, [toast_error(_format_validation_error(exc))]

    res = create_ocr_doc_type(ctx, dto_new)
    if not res.ok or not isinstance(res.data, dict):
        return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể tạo loại chứng từ."))]
    return int(seq or 0) + 1, int(res.data["id"]), [toast_success("Đã tạo loại chứng từ mới.")]


@callback(
    Output("ocr-schema-editor-modal", "opened"),
    Output("ocr-schema-editor-modal", "title"),
    Output("ocr-schema-editor-target", "data"),
    Output("ocr-schema-editor-text", "value"),
    Output("ocr-schema-editor-alert", "children"),
    Output("ocr-dt-header-schema-json", "value", allow_duplicate=True),
    Output("ocr-dt-line-schema-json", "value", allow_duplicate=True),
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-expand-hdr-json", "n_clicks"),
    Input("ocr-btn-expand-line-json", "n_clicks"),
    Input("ocr-btn-schema-format", "n_clicks"),
    Input("ocr-btn-schema-cancel", "n_clicks"),
    Input("ocr-btn-schema-save", "n_clicks"),
    State("ocr-schema-editor-target", "data"),
    State("ocr-schema-editor-text", "value"),
    State("ocr-dt-header-schema-json", "value"),
    State("ocr-dt-line-schema-json", "value"),
    State("ocr-selected-doctype-id", "data"),
    State("ocr-doctypes-store", "data"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_schema_editor_modal(
    _open_hdr: int | None,
    _open_line: int | None,
    _fmt_clicks: int | None,
    _cancel_clicks: int | None,
    _save_clicks: int | None,
    target: str | None,
    editor_text: str | None,
    hdr_json_str: str | None,
    line_json_str: str | None,
    selected_id: int | None,
    doctypes: list[dict[str, Any]] | None,
    seq: int | None,
) -> tuple[Any, ...]:
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-btn-expand-hdr-json":
        return (
            True,
            "Chỉnh sửa toàn bộ Schema Header (JSON)",
            "header",
            hdr_json_str or "[]",
            [],
            no_update,
            no_update,
            no_update,
            no_update,
        )
    if trig == "ocr-btn-expand-line-json":
        return (
            True,
            "Chỉnh sửa toàn bộ Schema Line Items (JSON)",
            "line",
            line_json_str or "[]",
            [],
            no_update,
            no_update,
            no_update,
            no_update,
        )
    if trig == "ocr-btn-schema-cancel":
        return (False, no_update, no_update, no_update, [], no_update, no_update, no_update, no_update)

    try:
        parsed = json.loads(editor_text or "[]")
        if not isinstance(parsed, list):
            raise ValueError("Schema phải là một mảng JSON (danh sách các đối tượng trường).")
        specs = [OcrFieldSpec.model_validate(item) for item in parsed]
        pretty = json.dumps([s.model_dump(mode="json") for s in specs], ensure_ascii=False, indent=2)
    except (json.JSONDecodeError, ValidationError, ValueError) as exc:
        err_msg = _format_validation_error(exc) if isinstance(exc, ValidationError) else f"JSON không hợp lệ: {exc}"
        alert = dmc.Alert(
            _clean_msg(err_msg),
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
        return (True, no_update, no_update, no_update, alert, no_update, no_update, no_update, no_update)

    if trig == "ocr-btn-schema-format":
        ok_alert = dmc.Alert(
            f"JSON hợp lệ ({len(specs)} trường đã chuẩn hóa).",
            color="teal",
            icon=DashIconify(icon="lucide:check-circle-2", width=16),
            p="xs",
        )
        return (True, no_update, no_update, pretty, ok_alert, no_update, no_update, no_update, no_update)

    if trig == "ocr-btn-schema-save":
        eff_target = (target or "header").lower()
        out_hdr = pretty if eff_target == "header" else no_update
        out_line = pretty if eff_target == "line" else no_update

        # Nếu đang sửa loại chứng từ đã có trong DB -> lưu thẳng xuống DB ngay (UI-011)
        if selected_id:
            ctx = get_current_ctx()
            if ctx is None:
                return (
                    True,
                    no_update,
                    no_update,
                    pretty,
                    dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red", p="xs"),
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                )
            existing = next((d for d in (doctypes or []) if int(d["id"]) == int(selected_id)), None)
            dto_upd = OcrDocTypeUpdateDTO(
                header_schema=specs if eff_target == "header" else None,
                line_schema=specs if eff_target == "line" else None,
                row_version=int(existing["row_version"]) if existing and existing.get("row_version") else None,
            )
            res = update_ocr_doc_type(ctx, int(selected_id), dto_upd)
            if not res.ok:
                err_alert = dmc.Alert(
                    _clean_msg(res.message or "Không thể lưu Schema vào cơ sở dữ liệu."),
                    color="red",
                    p="xs",
                )
                return (True, no_update, no_update, pretty, err_alert, no_update, no_update, no_update, no_update)
            label_vn = "Schema Header" if eff_target == "header" else "Schema Line Items"
            return (
                False,
                no_update,
                no_update,
                pretty,
                [],
                out_hdr,
                out_line,
                int(seq or 0) + 1,
                [toast_success(f"Đã lưu {label_vn} ({len(specs)} trường) vào cơ sở dữ liệu.")],
            )

        return (
            False,
            no_update,
            no_update,
            pretty,
            [],
            out_hdr,
            out_line,
            no_update,
            [toast_success("Đã áp dụng Schema JSON vào biểu mẫu. Bấm Lưu loại chứng từ để tạo mới.")],
        )

    return (no_update,) * 9


@callback(
    Output("ocr-prompt-preview-modal", "opened"),
    Output("ocr-prompt-preview-body", "children"),
    Input("ocr-btn-preview-prompt", "n_clicks"),
    Input("ocr-prompt-preview-mode", "value"),
    State("ocr-dt-code", "value"),
    State("ocr-prompt-preview-modal", "opened"),
    prevent_initial_call=True,
)
def handle_prompt_preview(
    _btn_clicks: int | None,
    exec_mode: str | None,
    dt_code: str | None,
    is_opened: bool | None,
) -> tuple[bool, Any]:
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-prompt-preview-mode" and not is_opened:
        return False, no_update

    ctx = get_current_ctx()
    code = (dt_code or "INVOICE").strip().upper() or "INVOICE"
    if ctx is None:
        return True, dmc.Alert("Phiên đăng nhập đã hết hạn.", color="red")

    res = preview_ocr_prompt(ctx, doc_type_code=code, exec_mode=exec_mode or "TEXT_ONLY")
    if not res.ok or not isinstance(res.data, dict):
        return True, dmc.Alert(_clean_msg(res.message or "Không thể tạo bản xem trước Prompt."), color="red")

    data = res.data
    body = dmc.Stack(
        [
            dmc.Text("System Prompt", size="xs", fw=600),
            html.Pre(str(data.get("system_prompt") or ""), className="rh-code ocr-code-block"),
            dmc.Text("User Prompt", size="xs", fw=600),
            html.Pre(str(data.get("user_prompt") or ""), className="rh-code ocr-code-block"),
            dmc.Text("JSON Schema", size="xs", fw=600),
            html.Pre(
                json.dumps(data.get("json_schema") or {}, ensure_ascii=False, indent=2),
                className="rh-code ocr-code-block",
            ),
            dmc.Text("Cấu hình mở rộng Ollama Local (Task 129)", size="xs", fw=600),
            html.Pre(
                json.dumps(
                    {
                        "ollama_extension": data.get("ollama_extension") or {},
                        "ollama_request_options": data.get("ollama_request_options") or {},
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                className="rh-code ocr-code-block",
            ),
        ],
        gap="xs",
    )
    return True, body


@callback(
    Output("ocr-hint-partner-key", "value"),
    Output("ocr-hint-partner-name", "value"),
    Output("ocr-hint-text", "value"),
    Output("ocr-selected-hint-id", "data", allow_duplicate=True),
    Input("ocr-selected-hint-id", "data"),
    Input("ocr-btn-new-hint", "n_clicks"),
    State("ocr-hints-store", "data"),
    prevent_initial_call=True,
)
def populate_hint_form(
    selected_hint_id: int | None,
    _new_clicks: int | None,
    hints: list[dict[str, Any]] | None,
) -> tuple[str, str, str, Any]:
    if str(dash_ctx.triggered_id or "") == "ocr-btn-new-hint":
        return "", "", "", None
    target = next((h for h in (hints or []) if selected_hint_id is not None and int(h["id"]) == int(selected_hint_id)), None)
    if target is None:
        return "", "", "", no_update
    return (
        str(target.get("partner_key") or ""),
        str(target.get("partner_name") or ""),
        str(target.get("hint_text") or ""),
        no_update,
    )


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-selected-hint-id", "data", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-save-hint", "n_clicks"),
    Input("ocr-btn-del-hint", "n_clicks"),
    State("ocr-selected-hint-id", "data"),
    State("ocr-dt-code", "value"),
    State("ocr-hint-partner-key", "value"),
    State("ocr-hint-partner-name", "value"),
    State("ocr-hint-text", "value"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_hint_crud(
    _save_clicks: int | None,
    _del_clicks: int | None,
    selected_hint_id: int | None,
    dt_code: str | None,
    partner_key: str | None,
    partner_name: str | None,
    hint_text: str | None,
    seq: int | None,
) -> tuple[Any, Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-btn-del-hint":
        if not selected_hint_id:
            return no_update, no_update, [toast_warning("Vui lòng chọn quy tắc đối tác cần xóa.")]
        res = delete_ocr_partner_hint(ctx, int(selected_hint_id))
        if not res.ok:
            return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể xóa quy tắc đối tác."))]
        return int(seq or 0) + 1, None, [toast_success("Đã xóa quy tắc đối tác.")]

    if not dt_code or not dt_code.strip():
        return no_update, no_update, [toast_warning("Vui lòng chọn loại chứng từ trước khi lưu quy tắc đối tác.")]

    try:
        dto = OcrPartnerHintDTO(
            doc_type_code=dt_code.strip(),
            partner_key=(partner_key or "").strip(),
            partner_name=(partner_name or "").strip() or None,
            hint_text=(hint_text or "").strip(),
            is_active=True,
        )
    except ValidationError as exc:
        return no_update, no_update, [toast_error(_format_validation_error(exc))]

    if selected_hint_id:
        res = update_ocr_partner_hint(ctx, int(selected_hint_id), dto)
        if not res.ok:
            return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể cập nhật quy tắc."))]
        return int(seq or 0) + 1, int(selected_hint_id), [toast_success("Đã cập nhật quy tắc đối tác.")]

    res = create_ocr_partner_hint(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể thêm quy tắc đối tác."))]
    return int(seq or 0) + 1, int(res.data["id"]), [toast_success("Đã thêm quy tắc đối tác mới.")]


# ---------------------------------------------------------------------------
# Server Callbacks — Tab 3: Cấu hình Multi-LLM Provider
# ---------------------------------------------------------------------------


@callback(
    Output("ocr-providers-store", "data"),
    Output("ocr-provider-list", "children"),
    Output("ocr-upload-provider", "data"),
    Input("ocr-main-tabs", "value"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-selected-provider-id", "data"),
)
def load_providers_list(
    _tab: str | None,
    _seq: int | None,
    selected_id: int | None,
) -> tuple[list[dict[str, Any]], list[Any], list[dict[str, str]]]:
    ctx = get_current_ctx()
    default_opt = [{"label": "OFFLINE — Offline Rule + RapidOCR", "value": "OFFLINE"}]
    if ctx is None:
        return [], [], default_opt
    res = list_ocr_providers(ctx, only_active=False)
    items = res.data if (res.ok and isinstance(res.data, list)) else []
    active_opts = [
        {"label": f"{p['code']} — {p['name']}", "value": str(p["id"])}
        for p in items
        if p.get("is_active", True)
    ]
    return items, _render_provider_list_cards(items, selected_id), [*default_opt, *active_opts]


@callback(
    Output("ocr-selected-provider-id", "data"),
    Input({"type": "ocr-pv-card", "id": ALL}, "n_clicks"),
    Input("ocr-btn-new-provider", "n_clicks"),
    State("ocr-selected-provider-id", "data"),
    prevent_initial_call=True,
)
def select_provider_card(
    _card_clicks: list[int | None],
    _new_clicks: int | None,
    current_id: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if trig == "ocr-btn-new-provider":
        return None
    if isinstance(trig, dict) and trig.get("type") == "ocr-pv-card":
        trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not trig_val:
            return no_update
        return int(trig["id"])
    return current_id


@callback(
    Output("ocr-pv-code", "value"),
    Output("ocr-pv-name", "value"),
    Output("ocr-pv-type", "value"),
    Output("ocr-pv-exec-mode", "value"),
    Output("ocr-pv-base-url", "value"),
    Output("ocr-pv-model-name", "value"),
    Output("ocr-pv-fallback-models", "value"),
    Output("ocr-pv-thinking-level", "value"),
    Output("ocr-pv-api-key", "value"),
    Output("ocr-pv-api-key", "placeholder"),
    Output("ocr-pv-headers-json", "value"),
    Output("ocr-pv-timeout", "value"),
    Output("ocr-pv-priority", "value"),
    Output("ocr-pv-allow-private", "checked"),
    Output("ocr-pv-is-default", "checked"),
    Output("ocr-pv-is-active", "checked"),
    Output("ocr-pv-enable-sql-reviewer", "checked"),
    Output("ocr-pv-ollama-keep-alive", "value"),
    Output("ocr-pv-ollama-privacy", "checked"),
    Output("ocr-pv-ollama-vision-fallback", "checked"),
    Output("ocr-pv-ollama-lightweight-fallback", "checked"),
    Output("ocr-pv-ollama-status", "children", allow_duplicate=True),
    Output("ocr-pv-ping-result", "children", allow_duplicate=True),
    Input("ocr-selected-provider-id", "data"),
    State("ocr-providers-store", "data"),
    prevent_initial_call=True,
)
def populate_provider_form(
    selected_id: int | None,
    providers: list[dict[str, Any]] | None,
) -> tuple[Any, ...]:
    target = next((p for p in (providers or []) if selected_id is not None and int(p["id"]) == int(selected_id)), None)
    if target is None:
        return (
            "",
            "",
            "OPENAI_COMPATIBLE",
            "TEXT_ONLY",
            "",
            "",
            [],
            "auto",
            "",
            "Nhập API Key mới",
            "",
            60,
            10,
            False,
            False,
            True,
            False,
            "10m",
            True,
            True,
            True,
            [],
            [],
        )
    key_placeholder = (
        "Đã lưu API Key mã hóa (để trống nếu giữ nguyên)"
        if target.get("has_api_key")
        else "Nhập API Key mới"
    )
    raw_extra = target.get("extra_config")
    extra: dict[str, Any] = raw_extra if isinstance(raw_extra, dict) else {}
    keep_alive_val = str(extra.get("keep_alive") or "10m")
    if keep_alive_val not in {"5m", "10m", "30m", "0", "-1"}:
        keep_alive_val = "10m"
    return (
        str(target.get("code") or ""),
        str(target.get("name") or ""),
        str(target.get("provider_type") or "OPENAI_COMPATIBLE"),
        str(target.get("exec_mode") or "TEXT_ONLY"),
        str(target.get("base_url") or ""),
        str(target.get("model_name") or ""),
        normalize_fallback_models(
            target.get("fallback_models") or extra.get("fallback_models"),
            primary_model=str(target.get("model_name") or ""),
        ),
        str(target.get("thinking_level") or "auto"),
        "",
        key_placeholder,
        "",
        int(target.get("timeout_sec") or 60),
        int(target.get("priority") or 10),
        bool(target.get("allow_private_net")),
        bool(target.get("is_default")),
        bool(target.get("is_active", True)),
        bool(target.get("enable_sql_reviewer", extra.get("enable_sql_reviewer", False))),
        keep_alive_val,
        bool(extra.get("local_privacy_mode", True)),
        bool(extra.get("enable_vision_fallback", True)),
        bool(extra.get("auto_lightweight_fallback", True)),
        [],
        [],
    )


@callback(
    Output("ocr-pv-ollama-panel", "className"),
    Output("ocr-pv-base-url", "value", allow_duplicate=True),
    Output("ocr-pv-timeout", "value", allow_duplicate=True),
    Input("ocr-pv-type", "value"),
    State("ocr-pv-base-url", "value"),
    State("ocr-pv-timeout", "value"),
    prevent_initial_call=True,
)
def toggle_ollama_panel_visibility(
    provider_type: str | None,
    current_base_url: str | None,
    current_timeout: Any,
) -> tuple[str, Any, Any]:
    if provider_type == "OLLAMA_LOCAL":
        suggested_url = DEFAULT_OLLAMA_BASE_URL if not (current_base_url or "").strip() else no_update
        try:
            cur_to = int(current_timeout) if current_timeout is not None else 0
        except (TypeError, ValueError):
            cur_to = 0
        suggested_timeout = 300 if cur_to <= 60 else no_update
        return "ocr-ollama-panel", suggested_url, suggested_timeout
    return "ocr-ollama-panel ocr-hidden", no_update, no_update


@callback(
    Output("ocr-pv-model-name", "value", allow_duplicate=True),
    Input("ocr-pv-ollama-installed-select", "value"),
    prevent_initial_call=True,
)
def apply_selected_ollama_model(selected_model: str | None) -> Any:
    if selected_model and str(selected_model).strip():
        return str(selected_model).strip()
    return no_update


def _render_ollama_status_badges(data: dict[str, Any]) -> Any:
    version = str(data.get("version") or "unknown")
    installed = data.get("installed_models") or []
    running = data.get("running_models") or []
    total_gb = data.get("total_running_gb", 0.0)
    latency_ms = data.get("latency_ms")

    chips: list[Any] = [
        dmc.Badge(f"Ollama v{version}", size="xs", variant="light", color="teal"),
        dmc.Badge(f"{len(installed)} model đã cài", size="xs", variant="light", color="blue"),
    ]
    if running:
        names_txt = ", ".join(str(r.get("name") or "") for r in running[:3])
        chips.append(
            dmc.Badge(
                f"Đang nạp RAM: {names_txt} ({total_gb} GB)",
                size="xs",
                variant="light",
                color="orange",
            )
        )
    else:
        chips.append(dmc.Badge("Chưa nạp model vào RAM", size="xs", variant="outline", color="gray"))
    if latency_ms is not None:
        chips.append(dmc.Badge(f"{latency_ms} ms", size="xs", variant="outline", color="gray"))
    return dmc.Group(chips, gap="xs", wrap="wrap")


@callback(
    Output("ocr-pv-ollama-installed-select", "data"),
    Output("ocr-pv-ollama-status", "children", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-ollama-sync-models", "n_clicks"),
    Input("ocr-btn-ollama-unload", "n_clicks"),
    State("ocr-selected-provider-id", "data"),
    State("ocr-pv-base-url", "value"),
    State("ocr-pv-allow-private", "checked"),
    State("ocr-pv-ollama-privacy", "checked"),
    prevent_initial_call=True,
)
def handle_ollama_runtime_actions(
    _sync_clicks: int | None,
    _unload_clicks: int | None,
    selected_id: int | None,
    base_url: str | None,
    allow_private: bool | None,
    local_privacy: bool | None,
) -> tuple[Any, Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    trig = str(dash_ctx.triggered_id or "")
    eff_url = (base_url or "").strip() or DEFAULT_OLLAMA_BASE_URL
    eff_private = bool(allow_private)
    eff_privacy = True if local_privacy is None else bool(local_privacy)

    if trig == "ocr-btn-ollama-unload":
        res_un = unload_ollama_model(
            ctx,
            model_name="__ALL__",
            provider_id=int(selected_id) if selected_id else None,
            base_url=eff_url,
            allow_private_net=eff_private,
            local_privacy_mode=eff_privacy,
        )
        if not res_un.ok or not isinstance(res_un.data, dict):
            msg = _clean_msg(res_un.message or "Không thể giải phóng RAM Ollama.")
            err_alert = dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:wifi-off", width=15))
            return no_update, err_alert, [toast_error(msg)]
        res_insp = inspect_ollama_runtime(
            ctx,
            provider_id=int(selected_id) if selected_id else None,
            base_url=eff_url,
            allow_private_net=eff_private,
            local_privacy_mode=eff_privacy,
        )
        status_ui = _render_ollama_status_badges(res_insp.data) if (res_insp.ok and isinstance(res_insp.data, dict)) else []
        return no_update, status_ui, [toast_success(_clean_msg(str(res_un.data.get("message") or "Đã giải phóng RAM.")))]

    res = inspect_ollama_runtime(
        ctx,
        provider_id=int(selected_id) if selected_id else None,
        base_url=eff_url,
        allow_private_net=eff_private,
        local_privacy_mode=eff_privacy,
    )
    if not res.ok or not isinstance(res.data, dict):
        msg = _clean_msg(res.message or "Không kết nối được tới Ollama Local.")
        err_alert = dmc.Alert(msg, color="red", icon=DashIconify(icon="lucide:wifi-off", width=15))
        return [], err_alert, [toast_error(msg)]

    installed = res.data.get("installed_models") or []
    select_data = [
        {
            "label": (
                f"{m['name']} ({m.get('parameter_size') or ''} {m.get('quantization_level') or ''} · {m.get('size_gb', 0)} GB)"
                .replace("  ", " ")
                .replace("( · ", "(")
            ),
            "value": str(m["name"]),
        }
        for m in installed
        if isinstance(m, dict) and m.get("name")
    ]
    return (
        select_data,
        _render_ollama_status_badges(res.data),
        [toast_success(_clean_msg(str(res.data.get("message") or "Đã đồng bộ danh sách model Ollama.")))],
    )


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-selected-provider-id", "data", allow_duplicate=True),
    Output("ocr-pv-ping-result", "children", allow_duplicate=True),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-save-provider", "n_clicks"),
    Input("ocr-btn-del-provider", "n_clicks"),
    Input("ocr-btn-ping-provider", "n_clicks"),
    State("ocr-selected-provider-id", "data"),
    State("ocr-providers-store", "data"),
    State("ocr-pv-code", "value"),
    State("ocr-pv-name", "value"),
    State("ocr-pv-type", "value"),
    State("ocr-pv-exec-mode", "value"),
    State("ocr-pv-base-url", "value"),
    State("ocr-pv-model-name", "value"),
    State("ocr-pv-fallback-models", "value"),
    State("ocr-pv-thinking-level", "value"),
    State("ocr-pv-api-key", "value"),
    State("ocr-pv-headers-json", "value"),
    State("ocr-pv-timeout", "value"),
    State("ocr-pv-priority", "value"),
    State("ocr-pv-allow-private", "checked"),
    State("ocr-pv-is-default", "checked"),
    State("ocr-pv-is-active", "checked"),
    State("ocr-pv-enable-sql-reviewer", "checked"),
    State("ocr-pv-ollama-keep-alive", "value"),
    State("ocr-pv-ollama-privacy", "checked"),
    State("ocr-pv-ollama-vision-fallback", "checked"),
    State("ocr-pv-ollama-lightweight-fallback", "checked"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_provider_crud(
    _save_clicks: int | None,
    _del_clicks: int | None,
    _ping_clicks: int | None,
    selected_id: int | None,
    providers: list[dict[str, Any]] | None,
    code: str | None,
    name: str | None,
    provider_type: str | None,
    exec_mode: str | None,
    base_url: str | None,
    model_name: str | None,
    fallback_models: list[str] | str | None,
    thinking_level: str | None,
    api_key: str | None,
    headers_json_str: str | None,
    timeout_sec: Any,
    priority: Any,
    allow_private: bool | None,
    is_default: bool | None,
    is_active: bool | None,
    enable_sql_reviewer: bool | None,
    ollama_keep_alive: str | None,
    ollama_privacy: bool | None,
    ollama_vision_fallback: bool | None,
    ollama_lightweight_fallback: bool | None,
    seq: int | None,
) -> tuple[Any, Any, Any, list[dict[str, Any]]]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    trig = str(dash_ctx.triggered_id or "")
    p_type: Literal["OFFLINE_RULE", "OPENAI_COMPATIBLE", "GEMINI", "ANTHROPIC", "OLLAMA_LOCAL"] = (
        provider_type  # type: ignore[assignment]
        if provider_type in {"OFFLINE_RULE", "OPENAI_COMPATIBLE", "GEMINI", "ANTHROPIC", "OLLAMA_LOCAL"}
        else "OPENAI_COMPATIBLE"
    )
    e_mode: Literal["TEXT_ONLY", "VISION"] = "VISION" if exec_mode == "VISION" else "TEXT_ONLY"
    t_level: Literal["auto", "off", "low", "medium", "high"] = (
        thinking_level  # type: ignore[assignment]
        if thinking_level in {"auto", "off", "low", "medium", "high"}
        else "auto"
    )

    clean_fallbacks = normalize_fallback_models(fallback_models, primary_model=model_name)
    extra_cfg: dict[str, Any] = {
        "thinking_level": t_level,
        "enable_sql_reviewer": bool(enable_sql_reviewer),
        "fallback_models": clean_fallbacks,
    }
    if p_type == "OLLAMA_LOCAL":
        extra_cfg = {
            **extra_cfg,
            "local_privacy_mode": True if ollama_privacy is None else bool(ollama_privacy),
            "enable_vision_fallback": True if ollama_vision_fallback is None else bool(ollama_vision_fallback),
            "auto_lightweight_fallback": True if ollama_lightweight_fallback is None else bool(ollama_lightweight_fallback),
            "keep_alive": (ollama_keep_alive or "10m").strip(),
        }

    if trig == "ocr-btn-ping-provider":
        if not selected_id:
            return no_update, no_update, no_update, [toast_warning("Vui lòng lưu hoặc chọn Provider trước khi Ping.")]
        res = ping_ocr_provider(
            ctx,
            int(selected_id),
            override_base_url=(base_url or "").strip() or None,
            override_model_name=(model_name or "").strip(),
            override_exec_mode=e_mode,
            override_allow_private_net=bool(allow_private),
            override_extra_config=extra_cfg if p_type == "OLLAMA_LOCAL" else None,
        )
        if not res.ok or not isinstance(res.data, dict):
            msg = _clean_msg(res.message or "Ping kết nối thất bại.")
            alert = dmc.Alert(msg, title="Kết nối thất bại", color="red", icon=DashIconify(icon="lucide:wifi-off", width=16))
            return no_update, no_update, alert, [toast_error(msg)]
        latency = res.data.get("latency_ms", 0)
        msg = _clean_msg(str(res.data.get("message") or "Kết nối thành công."))
        if not res.data.get("ok"):
            alert = dmc.Alert(
                f"{msg} (Độ trễ: {latency} ms)",
                title="Kiểm tra kết nối chưa đạt",
                color="orange",
                icon=DashIconify(icon="lucide:alert-triangle", width=16),
            )
            return no_update, no_update, alert, [toast_warning(msg)]
        alert = dmc.Alert(
            f"{msg} (Độ trễ: {latency} ms)",
            title="Ping thành công",
            color="teal",
            icon=DashIconify(icon="lucide:wifi", width=16),
        )
        return no_update, no_update, alert, [toast_success("Ping Provider thành công.")]

    if trig == "ocr-btn-del-provider":
        if not selected_id:
            return no_update, no_update, no_update, [toast_warning("Vui lòng chọn Provider cần xóa.")]
        res = delete_ocr_provider(ctx, int(selected_id))
        if not res.ok:
            return no_update, no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể xóa Provider."))]
        return int(seq or 0) + 1, None, [], [toast_success("Đã xóa Provider.")]

    headers_dict: dict[str, str] | None = None
    if headers_json_str and headers_json_str.strip():
        try:
            parsed_h = json.loads(headers_json_str)
            if not isinstance(parsed_h, dict):
                return no_update, no_update, no_update, [toast_error("Headers tùy chỉnh phải là JSON object.")]
            headers_dict = {str(k): str(v) for k, v in parsed_h.items()}
        except json.JSONDecodeError as exc:
            return no_update, no_update, no_update, [toast_error(f"Headers JSON không hợp lệ: {exc}")]

    if selected_id:
        existing = next((p for p in (providers or []) if int(p["id"]) == int(selected_id)), None)
        merged_extra = dict(existing.get("extra_config") or {}) if (existing and isinstance(existing.get("extra_config"), dict)) else {}
        if p_type == "OLLAMA_LOCAL":
            merged_extra.update(extra_cfg)
        try:
            dto_upd = OcrProviderUpdateDTO(
                name=(name or "").strip() or None,
                provider_type=p_type,
                exec_mode=e_mode,
                base_url=base_url,
                model_name=model_name,
                api_key=api_key if (api_key and api_key.strip()) else None,
                headers=headers_dict,
                timeout_sec=int(timeout_sec or 60),
                priority=int(priority or 10),
                allow_private_net=bool(allow_private),
                thinking_level=t_level,
                enable_sql_reviewer=bool(enable_sql_reviewer),
                fallback_models=clean_fallbacks,
                extra_config=merged_extra,
                is_default=bool(is_default),
                is_active=bool(is_active),
                row_version=int(existing["row_version"]) if existing and existing.get("row_version") else None,
            )
        except ValidationError as exc:
            return no_update, no_update, no_update, [toast_error(_format_validation_error(exc))]

        res = update_ocr_provider(ctx, int(selected_id), dto_upd)
        if not res.ok:
            return no_update, no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể cập nhật Provider."))]
        return int(seq or 0) + 1, int(selected_id), no_update, [toast_success("Đã cập nhật cấu hình Provider.")]

    try:
        dto_new = OcrProviderCreateDTO(
            code=(code or "").strip(),
            name=(name or "").strip(),
            provider_type=p_type,
            exec_mode=e_mode,
            base_url=base_url or (DEFAULT_OLLAMA_BASE_URL if p_type == "OLLAMA_LOCAL" else None),
            model_name=model_name,
            api_key=api_key if (api_key and api_key.strip()) else None,
            headers=headers_dict,
            timeout_sec=int(timeout_sec or 60),
            priority=int(priority or 10),
            allow_private_net=bool(allow_private),
            thinking_level=t_level,
            enable_sql_reviewer=bool(enable_sql_reviewer),
            fallback_models=clean_fallbacks,
            extra_config=extra_cfg,
            is_default=bool(is_default),
            is_active=bool(is_active),
        )
    except ValidationError as exc:
        return no_update, no_update, no_update, [toast_error(_format_validation_error(exc))]

    res = create_ocr_provider(ctx, dto_new)
    if not res.ok or not isinstance(res.data, dict):
        return no_update, no_update, no_update, [toast_error(_clean_msg(res.message or "Không thể tạo Provider."))]
    return int(seq or 0) + 1, int(res.data["id"]), [], [toast_success("Đã thêm Provider mới.")]


# ---------------------------------------------------------------------------
# Server Callbacks — Tab 4: Kênh nạp tự động (Watch Folder & Web API)
# ---------------------------------------------------------------------------


@callback(
    Output("ocr-channels-store", "data"),
    Output("ocr-channel-list-container", "children"),
    Output("ocr-ch-doctype", "data"),
    Output("ocr-ch-provider", "data"),
    Input("ocr-refresh-seq", "data"),
    Input("ocr-main-tabs", "value"),
    State("ocr-selected-channel-id", "data"),
)
def load_channels_list(
    _seq: int | None,
    _active_tab: str | None,
    selected_id: int | None,
) -> tuple[list[dict[str, Any]], list[Any], list[dict[str, str]], list[dict[str, str]]]:
    default_dt = [{"label": "AUTO — Tự nhận diện loại chứng từ", "value": "AUTO"}]
    default_pv = [{"label": "OFFLINE — Offline Rule + RapidOCR", "value": "OFFLINE"}]
    ctx = get_current_ctx()
    if ctx is None:
        return [], [], default_dt, default_pv
    res = list_ocr_ingest_channels(ctx, only_active=False)
    items = res.data if (res.ok and isinstance(res.data, list)) else []
    dt_res = list_ocr_doc_types(ctx, only_active=True)
    dt_opts = [
        {"label": f"{d['code']} — {d['name']}", "value": str(d["code"])}
        for d in (dt_res.data if dt_res.ok and isinstance(dt_res.data, list) else [])
    ]
    pv_res = list_ocr_providers(ctx, only_active=True)
    pv_opts = [
        {"label": f"{p['code']} — {p['name']}", "value": str(p["id"])}
        for p in (pv_res.data if pv_res.ok and isinstance(pv_res.data, list) else [])
    ]
    return items, _render_channel_list_cards(items, selected_id), [*default_dt, *dt_opts], [*default_pv, *pv_opts]


@callback(
    Output("ocr-selected-channel-id", "data"),
    Input({"type": "ocr-ch-card", "id": ALL}, "n_clicks"),
    Input("ocr-btn-new-channel", "n_clicks"),
    State("ocr-selected-channel-id", "data"),
    prevent_initial_call=True,
)
def select_channel_card(
    _card_clicks: list[int | None],
    _new_clicks: int | None,
    current_id: int | None,
) -> Any:
    trig = dash_ctx.triggered_id
    if trig == "ocr-btn-new-channel":
        return None
    if isinstance(trig, dict) and trig.get("type") == "ocr-ch-card":
        trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
        if not trig_val:
            return no_update
        return int(trig["id"])
    return current_id


@callback(
    Output("ocr-channel-form-title", "children"),
    Output("ocr-ch-code", "value"),
    Output("ocr-ch-code", "disabled"),
    Output("ocr-ch-name", "value"),
    Output("ocr-ch-type", "value"),
    Output("ocr-ch-doctype", "value"),
    Output("ocr-ch-provider", "value"),
    Output("ocr-ch-dedup", "value"),
    Output("ocr-ch-subpath", "value"),
    Output("ocr-ch-poll-interval", "value"),
    Output("ocr-ch-max-mb", "value"),
    Output("ocr-ch-allowed-exts", "value"),
    Output("ocr-ch-description", "value"),
    Output("ocr-ch-is-active", "checked"),
    Output("ocr-ch-api-key-status", "children"),
    Output("ocr-channel-scan-result", "children", allow_duplicate=True),
    Input("ocr-selected-channel-id", "data"),
    State("ocr-channels-store", "data"),
    prevent_initial_call=True,
)
def populate_channel_form(
    selected_id: int | None,
    channels: list[dict[str, Any]] | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    is_admin_user = bool(ctx is not None and has_role(ctx, "ADMIN", "AD"))
    target = next(
        (c for c in (channels or []) if selected_id is not None and int(c["id"]) == int(selected_id)),
        None,
    )
    if target is None and selected_id is not None and ctx is not None:
        fresh = get_ocr_ingest_channel(ctx, int(selected_id))
        if fresh.ok and isinstance(fresh.data, dict):
            target = fresh.data
    if target is None:
        return (
            "Thêm kênh nạp chứng từ mới",
            "",
            not is_admin_user,
            "",
            "WATCH_FOLDER",
            "AUTO",
            "OFFLINE",
            "SHA256",
            "",
            30,
            25,
            [],
            "",
            True,
            dmc.Badge("Khóa API sẽ tự sinh khi lưu", size="xs", variant="light", color="blue"),
            [],
        )

    pv_val = str(target["provider_id"]) if target.get("provider_id") is not None else "OFFLINE"
    has_key = bool(target.get("has_api_key"))
    key_badge = (
        dmc.Badge(
            "Đã cấp khóa API (mã hóa Fernet)",
            size="xs",
            variant="light",
            color="teal",
            leftSection=DashIconify(icon="lucide:lock", width=11),
        )
        if has_key
        else dmc.Badge("Chưa cấp khóa API", size="xs", variant="light", color="orange")
    )
    scan_banner: Any = []
    if target.get("last_scan_at"):
        st = str(target.get("last_scan_status") or "OK").upper()
        err_txt = f" — Lỗi: {target.get('last_error')}" if target.get("last_error") else ""
        scan_banner = dmc.Alert(
            f"Lần quét gần nhất lúc {target['last_scan_at']} · Trạng thái: {st}{err_txt}",
            color="teal" if st == "OK" else ("orange" if st == "PARTIAL" else "red"),
            icon=DashIconify(icon="lucide:clock", width=15),
            p="xs",
        )

    return (
        f"Kênh nạp: {target['code']}",
        str(target.get("code") or ""),
        True,
        str(target.get("name") or ""),
        str(target.get("channel_type") or "WATCH_FOLDER"),
        str(target.get("doc_type_code") or "AUTO"),
        pv_val,
        str(target.get("dedup_mode") or "SHA256"),
        str(target.get("watch_subpath") or ""),
        int(target.get("poll_interval_sec") or 30),
        int(target.get("max_file_mb") or 25),
        list(target.get("allowed_exts") or []),
        str(target.get("description") or ""),
        bool(target.get("is_active", True)),
        key_badge,
        scan_banner,
    )


@callback(
    Output("ocr-ch-watch-box", "className"),
    Output("ocr-ch-api-box", "className"),
    Output("ocr-ch-curl-preview", "children"),
    Output("ocr-btn-scan-channel-now", "className"),
    Output("ocr-btn-rotate-channel-key", "className"),
    Input("ocr-ch-type", "value"),
    Input("ocr-ch-code", "value"),
)
def toggle_channel_type_sections(
    channel_type: str | None,
    channel_code: str | None,
) -> tuple[str, str, str, str, str]:
    is_api = str(channel_type or "").upper() == "HTTP_API"
    watch_cls = "ocr-ollama-panel ocr-hidden" if is_api else "ocr-ollama-panel"
    api_cls = "ocr-ollama-panel" if is_api else "ocr-ollama-panel ocr-hidden"
    scan_btn_cls = "ocr-hidden" if is_api else ""
    rot_btn_cls = "" if is_api else "ocr-hidden"
    return watch_cls, api_cls, _build_curl_example(channel_code or "KENH_API"), scan_btn_cls, rot_btn_cls


def _render_channel_key_modal_content(channel_code: str, plain_key: str) -> Any:
    ingest_url = build_public_url(f"/api/v1/ocr/ingest/{channel_code}")
    curl_cmd = (
        f'curl -X POST "{ingest_url}" \\\n'
        f'  -H "X-API-Key: {plain_key}" \\\n'
        f'  -F "files=@hoa_don.pdf"'
    )
    return dmc.Stack(
        [
            dmc.Alert(
                "Hãy sao chép và lưu trữ khóa API này ở nơi an toàn ngay bây giờ. Vì lý do bảo mật, hệ thống sẽ không hiển thị lại khóa này sau khi bạn đóng hộp thoại.",
                title="Chỉ hiển thị một lần",
                color="orange",
                icon=DashIconify(icon="lucide:shield-alert", width=18),
            ),
            dmc.Text("Khóa API (X-API-Key / Bearer Token)", size="xs", fw=600),
            html.Pre(
                plain_key,
                id="ocr-ch-plain-key-box",
                className="rh-code ocr-code-block",
            ),
            dmc.Text("Lệnh cURL mẫu để kiểm tra nhanh", size="xs", fw=600),
            html.Pre(curl_cmd, className="rh-code ocr-code-block"),
        ],
        gap="xs",
    )


@callback(
    Output("ocr-refresh-seq", "data", allow_duplicate=True),
    Output("ocr-selected-channel-id", "data", allow_duplicate=True),
    Output("ocr-channel-scan-result", "children", allow_duplicate=True),
    Output("ocr-channel-key-modal", "opened"),
    Output("ocr-channel-key-modal-content", "children"),
    Output("ocr-toast-slot", "sendNotifications", allow_duplicate=True),
    Input("ocr-btn-save-channel", "n_clicks"),
    Input("ocr-btn-del-channel", "n_clicks"),
    Input("ocr-btn-scan-channel-now", "n_clicks"),
    Input("ocr-btn-rotate-channel-key", "n_clicks"),
    Input("ocr-btn-close-channel-key-modal", "n_clicks"),
    State("ocr-selected-channel-id", "data"),
    State("ocr-channels-store", "data"),
    State("ocr-ch-code", "value"),
    State("ocr-ch-name", "value"),
    State("ocr-ch-type", "value"),
    State("ocr-ch-doctype", "value"),
    State("ocr-ch-provider", "value"),
    State("ocr-ch-dedup", "value"),
    State("ocr-ch-subpath", "value"),
    State("ocr-ch-poll-interval", "value"),
    State("ocr-ch-max-mb", "value"),
    State("ocr-ch-allowed-exts", "value"),
    State("ocr-ch-description", "value"),
    State("ocr-ch-is-active", "checked"),
    State("ocr-refresh-seq", "data"),
    prevent_initial_call=True,
)
def handle_channel_crud(
    _save_clicks: int | None,
    _del_clicks: int | None,
    _scan_clicks: int | None,
    _rotate_clicks: int | None,
    _close_modal_clicks: int | None,
    selected_id: int | None,
    channels: list[dict[str, Any]] | None,
    code: str | None,
    name: str | None,
    channel_type: str | None,
    doc_type_code: str | None,
    provider_val: str | None,
    dedup_mode: str | None,
    watch_subpath: str | None,
    poll_interval_sec: Any,
    max_file_mb: Any,
    allowed_exts: list[str] | None,
    description: str | None,
    is_active: bool | None,
    seq: int | None,
) -> tuple[Any, Any, Any, Any, Any, Any]:
    trig = str(dash_ctx.triggered_id or "")
    if trig == "ocr-btn-close-channel-key-modal":
        return no_update, no_update, no_update, False, [], no_update

    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update, no_update, no_update, [toast_error("Phiên đăng nhập đã hết hạn.")]

    if trig == "ocr-btn-del-channel":
        if not selected_id:
            return no_update, no_update, no_update, no_update, no_update, [toast_warning("Vui lòng chọn kênh nạp cần xóa.")]
        res_del = delete_ocr_ingest_channel(ctx, int(selected_id))
        if not res_del.ok:
            return no_update, no_update, no_update, no_update, no_update, [toast_error(_clean_msg(res_del.message or "Không thể xóa kênh nạp."))]
        return int(seq or 0) + 1, None, [], False, [], [toast_success("Đã xóa kênh nạp tự động.")]

    if trig == "ocr-btn-rotate-channel-key":
        if not selected_id:
            return no_update, no_update, no_update, no_update, no_update, [toast_warning("Vui lòng lưu hoặc chọn kênh Web API trước khi xoay khóa.")]
        res_rot = rotate_ocr_channel_api_key(ctx, int(selected_id))
        if not res_rot.ok or not isinstance(res_rot.data, dict):
            return no_update, no_update, no_update, no_update, no_update, [toast_error(_clean_msg(res_rot.message or "Không thể xoay khóa API."))]
        new_key = str(res_rot.data.get("plain_api_key") or "")
        ch_code = str(res_rot.data.get("code") or "")
        return (
            int(seq or 0) + 1,
            int(selected_id),
            no_update,
            True,
            _render_channel_key_modal_content(ch_code, new_key),
            [toast_success("Đã tạo khóa API mới cho kênh nạp.")],
        )

    if trig == "ocr-btn-scan-channel-now":
        if not selected_id:
            return no_update, no_update, no_update, no_update, no_update, [toast_warning("Vui lòng lưu hoặc chọn kênh Watch Folder trước khi quét.")]
        res_scan = trigger_watch_folder_scan(ctx, int(selected_id), process_immediately=True, stability_sec=0.0)
        if not res_scan.ok or not isinstance(res_scan.data, dict):
            msg = _clean_msg(res_scan.message or "Không thể quét thư mục.")
            alert = dmc.Alert(msg, title="Quét thư mục thất bại", color="red", icon=DashIconify(icon="lucide:alert-circle", width=16))
            return no_update, no_update, alert, no_update, no_update, [toast_error(msg)]
        sdata = res_scan.data
        scanned = int(sdata.get("scanned_files") or 0)
        queued = int(sdata.get("queued_count") or 0)
        dups = int(sdata.get("duplicate_count") or 0)
        failed = int(sdata.get("failed_count") or 0)
        summary_msg = f"Đã quét {scanned} tệp trong {sdata.get('watch_dir')}: nạp mới {queued}, trùng bỏ qua {dups}, lỗi {failed}."
        alert = dmc.Alert(
            summary_msg,
            title="Hoàn tất quét thư mục Watch Folder",
            color="teal" if failed == 0 else "orange",
            icon=DashIconify(icon="lucide:folder-check", width=16),
            p="xs",
        )
        return int(seq or 0) + 1, int(selected_id), alert, no_update, no_update, [toast_success(f"Đã quét xong thư mục: nạp mới {queued} chứng từ.")]

    # Lưu (Create / Update)
    ch_type: Literal["WATCH_FOLDER", "HTTP_API"] = "HTTP_API" if channel_type == "HTTP_API" else "WATCH_FOLDER"
    d_mode: Literal["SHA256", "EXTERNAL_REF", "NONE"] = (
        dedup_mode  # type: ignore[assignment]
        if dedup_mode in {"SHA256", "EXTERNAL_REF", "NONE"}
        else "SHA256"
    )
    pv_id: int | None = None
    if provider_val and provider_val != "OFFLINE":
        try:
            pv_id = int(provider_val)
        except ValueError:
            pv_id = None

    exts_clean = [str(e) for e in (allowed_exts or []) if str(e).strip()] or None

    if selected_id:
        existing = next((c for c in (channels or []) if int(c["id"]) == int(selected_id)), None)
        try:
            dto_upd = OcrIngestChannelUpdateDTO(
                name=(name or "").strip() or None,
                description=(description or "").strip() or None,
                channel_type=ch_type,
                doc_type_code=(doc_type_code or "AUTO").strip().upper(),
                provider_id=pv_id,
                watch_subpath=(watch_subpath or "").strip() or None,
                poll_interval_sec=int(poll_interval_sec or 30),
                allowed_exts=exts_clean,
                max_file_mb=int(max_file_mb or 25),
                dedup_mode=d_mode,
                is_active=bool(is_active),
                row_version=int(existing["row_version"]) if existing and existing.get("row_version") else None,
            )
        except ValidationError as exc:
            return no_update, no_update, no_update, no_update, no_update, [toast_error(_format_validation_error(exc))]

        res_upd = update_ocr_ingest_channel(ctx, int(selected_id), dto_upd)
        if not res_upd.ok or not isinstance(res_upd.data, dict):
            return no_update, no_update, no_update, no_update, no_update, [toast_error(_clean_msg(res_upd.message or "Không thể cập nhật kênh nạp."))]
        plain_key = res_upd.data.get("plain_api_key")
        if plain_key:
            return (
                int(seq or 0) + 1,
                int(selected_id),
                no_update,
                True,
                _render_channel_key_modal_content(str(res_upd.data["code"]), str(plain_key)),
                [toast_success("Đã cập nhật kênh và cấp khóa API mới.")],
            )
        return int(seq or 0) + 1, int(selected_id), no_update, no_update, no_update, [toast_success("Đã cập nhật cấu hình kênh nạp.")]

    try:
        dto_new = OcrIngestChannelCreateDTO(
            code=(code or "").strip(),
            name=(name or "").strip(),
            description=(description or "").strip() or None,
            channel_type=ch_type,
            doc_type_code=(doc_type_code or "AUTO").strip().upper(),
            provider_id=pv_id,
            watch_subpath=(watch_subpath or "").strip() or None,
            poll_interval_sec=int(poll_interval_sec or 30),
            allowed_exts=exts_clean,
            max_file_mb=int(max_file_mb or 25),
            dedup_mode=d_mode,
            is_active=bool(is_active),
        )
    except ValidationError as exc:
        return no_update, no_update, no_update, no_update, no_update, [toast_error(_format_validation_error(exc))]

    res_new = create_ocr_ingest_channel(ctx, dto_new)
    if not res_new.ok or not isinstance(res_new.data, dict):
        return no_update, no_update, no_update, no_update, no_update, [toast_error(_clean_msg(res_new.message or "Không thể tạo kênh nạp."))]

    new_id = int(res_new.data["id"])
    plain_key = res_new.data.get("plain_api_key")
    if plain_key:
        return (
            int(seq or 0) + 1,
            new_id,
            [],
            True,
            _render_channel_key_modal_content(str(res_new.data["code"]), str(plain_key)),
            [toast_success("Đã tạo kênh Web API và cấp khóa xác thực.")],
        )
    return int(seq or 0) + 1, new_id, [], False, [], [toast_success("Đã tạo kênh Watch Folder mới.")]
