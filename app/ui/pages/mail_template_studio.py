"""Page Mail Template Studio V2: Trình thiết kế email tài liệu, xem trước Iframe cô lập & gắn quy tắc sự kiện.

Tuân thủ phong cách Fluent Compact + Document-First Email Studio (chuẩn Stripo / Linear / Knock):
1. Khung cố định không cuộn toàn trang (1440×900 & 1366×768), 3 vùng cuộn độc lập (3 - 6 - 3).
2. Thanh Header & Command Bar gọn 1 dòng: Danh mục & Quy tắc (Drawer), Chọn nhanh mẫu,
   Badge Sự kiện khóa cố định, Chọn Phiên bản (vN · DRAFT/ACTIVE), Trạng thái • Chưa lưu.
3. Panel Trái: Master Brand Shell switch, Thư viện khối 2 nhóm, Cây cấu trúc thư (Outline Tree),
   và Biến sự kiện (Tokens) hỗ trợ tìm nhanh tức thì & chèn trực tiếp tại vị trí con trỏ.
4. Panel Giữa: Tờ thư liền mạch có Floating Action Pill khi hover/chọn, Xem trước HTML thực tế
   trong <iframe srcDoc> cô lập hoàn toàn CSS/Dark Mode, và chế độ Plain Text.
5. Panel Phải: Inspector thuộc tính theo ngữ cảnh (Văn bản, Callout, Key-Value động, KPI động,
   Bảng dữ liệu, Nút liên kết, Định dạng & Điều kiện hiển thị).
"""

from __future__ import annotations

import copy
import html as std_html
import json
import re
import time
from typing import Any, NamedTuple

import dash
import dash_mantine_components as dmc
from dash import (
    ALL,
    Input,
    Output,
    State,
    callback,
    clientside_callback,
    dcc,
    html,
    no_update,
)
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.dynamic_form.dff_service import (
    can_write_dff_entity,
    get_published_ext_fields,
    has_published_ext_fields,
    load_dff_record_for_modal,
)
from app.dynamic_form.ids import df_save_btn_id, df_saved_signal_id
from app.dynamic_form.renderer import build_ext_form
from app.engine.mail_event_registry import (
    get_event_definition,
    get_sample_payload,
    list_event_definitions,
)
from app.engine.mail_renderer import (
    CALLOUT_TONES as CALLOUT_TONE_PALETTE,
)
from app.engine.mail_renderer import (
    evaluate_condition,
    render_block_fragment_html,
    render_brand_shell_fragments_html,
    render_html_email,
    render_plain_text,
    resolve_tokens,
    validate_design,
)
from app.engine.mail_token_inspector import (
    get_available_pages,
    get_mock_payload_for_page,
    get_table_columns_options_for_page,
    introspect_tokens_for_page,
)
from app.schemas.errors import ErrorCode, ServiceResult
from app.services.mail_template_studio import (
    activate_version,
    clone_version,
    create_mail_template,
    get_mail_template_detail,
    list_mail_templates,
    save_draft_version,
)
from app.services.mail_template_studio import (
    test_send_template as exec_test_send_template,
)
from app.services.perm import is_admin, page_gate
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary
from app.ui.components.dff_tab import dff_designer_button, extract_df_inputs_to_dict
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import notify_error, notify_success, toast_success

_engine_introspect_event: Any = None
try:
    from app.engine.mail_token_inspector import (
        introspect_tokens_for_event as _imported_introspect_event,
    )

    _engine_introspect_event = _imported_introspect_event
except ImportError:
    pass

_svc_bind_event_template: Any = None
_svc_list_rule_bindings: Any = None
_svc_toggle_template_active: Any = None
try:
    from app.services.mail_template_studio import (
        bind_event_template as _imported_bind_event_template,
    )
    from app.services.mail_template_studio import (
        list_rule_bindings as _imported_list_rule_bindings,
    )
    from app.services.mail_template_studio import (
        toggle_mail_template_active as _imported_toggle_template_active,
    )

    _svc_bind_event_template = _imported_bind_event_template
    _svc_list_rule_bindings = _imported_list_rule_bindings
    _svc_toggle_template_active = _imported_toggle_template_active
except ImportError:
    pass

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/mail-template-studio",
        title="Mail Template Studio — ReconHub",
    )
except Exception:
    pass

MENU_CODE = "mail_template_studio"
MAIL_TPL_FORM_KEY = "MAIL_TPL_DF"

# Phân nhóm thư viện khối V2
LAYOUT_BLOCKS: list[tuple[str, str, str]] = [
    ("header", "lucide:heading", "Tiêu đề mục"),
    ("text", "lucide:type", "Đoạn văn"),
    ("indicator", "lucide:disc", "Chỉ báo"),
    ("callout", "lucide:message-square-warning", "Thông báo"),
    ("button", "lucide:external-link", "Nút liên kết"),
    ("divider", "lucide:minus", "Đường kẻ"),
    ("spacer", "lucide:move-vertical", "Khoảng cách"),
]

DATA_BLOCKS: list[tuple[str, str, str]] = [
    ("info", "lucide:layout-list", "Danh sách thuộc tính"),
    ("kpi", "lucide:bar-chart-2", "Thẻ chỉ số"),
    ("table", "lucide:table", "Bảng dữ liệu"),
]

COMPONENT_TYPES: list[tuple[str, str, str]] = LAYOUT_BLOCKS + DATA_BLOCKS

TYPE_LABEL_MAP: dict[str, str] = {
    **{c[0]: c[2] for c in COMPONENT_TYPES},
    "alert": "Cảnh báo",
    "indicator": "Chỉ báo",
    "footer": "Chân trang",
}

CONDITION_LABELS: dict[str, str] = {
    "errors": "Khi có lỗi",
    "noerrors": "Khi thành công",
    "target_only": "Đích danh người nhận",
    "single_user": "Đích danh người nhận",
    "all_users": "Danh sách nhiều mục",
    "batch_users": "Danh sách nhiều mục",
}

STANDARD_EVENT_ORDER: list[str] = [
    "BATCH_RUN_COMPLETED",
    "USER_CREATED",
    "PASSWORD_RESET",
    "REPORT_EXPORT_COMPLETED",
    "TEMPLATE_LIST_EXPORT",
    "USER_LIST_EXPORT",
    "GENERAL_EXPORT",
]


class _EventMetaItem(NamedTuple):
    code: str
    menu_code: str
    label: str
    description: str


_CLEAN_LABEL_SUFFIX_RE = re.compile(r"\s*\(\{\{.*?\}\}\)\s*$")


# ---------------------------------------------------------------------------
# Helpers dữ liệu & chuẩn hóa khối V2
# ---------------------------------------------------------------------------


def _list_all_event_metas() -> list[_EventMetaItem]:
    """Lấy danh sách đầy đủ các sự kiện chuẩn (kể cả PASSWORD_RESET khi chạy song song)."""
    raw_defs = list_event_definitions()
    by_code: dict[str, _EventMetaItem] = {
        e.code: _EventMetaItem(
            code=e.code,
            menu_code=e.menu_code,
            label=e.label,
            description=e.description,
        )
        for e in raw_defs
    }
    if "PASSWORD_RESET" not in by_code:
        by_code["PASSWORD_RESET"] = _EventMetaItem(
            code="PASSWORD_RESET",
            menu_code="user",
            label="Đặt lại mật khẩu",
            description="Sự kiện gửi liên kết hoặc mật khẩu khôi phục tài khoản người dùng",
        )
    ordered: list[_EventMetaItem] = []
    for code in STANDARD_EVENT_ORDER:
        if code in by_code:
            ordered.append(by_code.pop(code))
    for remaining in by_code.values():
        ordered.append(remaining)
    return ordered


def _resolve_event_label(event_code: str | None) -> str:
    if not event_code:
        return "Sự kiện chung"
    ev = get_event_definition(event_code)
    if ev:
        return ev.label
    for item in _list_all_event_metas():
        if item.code == event_code:
            return item.label
    return event_code


def parse_kv_items_text(raw: str | None) -> list[dict[str, Any]]:
    """Parse các dòng `Nhãn | Giá trị | mono` sang danh sách `block['items']` cho khối `info`."""
    if not raw:
        return []
    items: list[dict[str, Any]] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "|" in line:
            parts = [p.strip() for p in line.split("|", 2)]
            key = parts[0]
            value = parts[1] if len(parts) > 1 else ""
            mono_flag = len(parts) > 2 and parts[2].lower() in ("mono", "code", "true", "1", "yes")
        elif ":" in line and not line.startswith("{{"):
            k_part, v_part = line.split(":", 1)
            key = k_part.strip()
            value = v_part.strip()
            mono_flag = False
        else:
            key = line
            value = ""
            mono_flag = False
        if key or value:
            items.append({"key": key, "value": value, "mono": mono_flag})
    return items


def format_kv_items_text(items: list[dict[str, Any]] | None) -> str:
    """Chuyển `block['items']` ngược lại thành văn bản nhiều dòng cho Inspector."""
    if not isinstance(items, list) or not items:
        return ""
    lines: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        key = str(it.get("key", "")).strip()
        val = str(it.get("value", "")).strip()
        if it.get("mono"):
            lines.append(f"{key} | {val} | mono")
        else:
            lines.append(f"{key} | {val}")
    return "\n".join(lines)


def parse_kpi_metrics_text(raw: str | None) -> list[dict[str, Any]]:
    """Parse tối đa 4 dòng `Nhãn | {{token}} | tone` sang `block['metrics']` cho khối `kpi`."""
    if not raw:
        return []
    metrics: list[dict[str, Any]] = []
    valid_tones = {"neutral", "success", "warning", "danger"}
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|", 2)]
        label = parts[0]
        value = parts[1] if len(parts) > 1 else "0"
        tone = parts[2].lower() if len(parts) > 2 else "neutral"
        if tone not in valid_tones:
            tone = "neutral"
        metrics.append({"label": label, "value": value, "tone": tone})
        if len(metrics) >= 4:
            break
    return metrics


def format_kpi_metrics_text(block: dict[str, Any]) -> str:
    """Đồng bộ `block['metrics']` (hoặc trường KPI V1 cũ) sang văn bản nhiều dòng."""
    raw_metrics = block.get("metrics")
    if isinstance(raw_metrics, list) and raw_metrics:
        lines: list[str] = []
        for m in raw_metrics[:4]:
            if isinstance(m, dict):
                lbl = str(m.get("label", "")).strip()
                val = str(m.get("value", "")).strip()
                tone = str(m.get("tone", "neutral")).strip().lower()
                lines.append(f"{lbl} | {val} | {tone}")
        if lines:
            return "\n".join(lines)

    lbl1 = str(block.get("kpi1_label") or "Tổng số")
    lbl2 = str(block.get("kpi2_label") or "Thành công")
    lbl3 = str(block.get("kpi3_label") or "Có lỗi")
    return (
        f"{lbl1} | {{{{summary.total}}}} | neutral\n"
        f"{lbl2} | {{{{summary.success}}}} | success\n"
        f"{lbl3} | {{{{summary.failed}}}} | danger"
    )


def insert_token_at_caret(
    current_text: str | None,
    token: str,
    selection_start: int | None = None,
    selection_end: int | None = None,
) -> tuple[str, int]:
    """Hàm thuần hỗ trợ chèn `{{token}}` đúng vị trí con trỏ văn bản."""
    base = current_text or ""
    clean_tok = token.strip()
    expr = clean_tok if clean_tok.startswith("{{") else f"{{{{{clean_tok}}}}}"
    start = len(base) if selection_start is None else max(0, min(selection_start, len(base)))
    end = start if selection_end is None else max(start, min(selection_end, len(base)))
    updated = f"{base[:start]}{expr}{base[end:]}"
    return updated, start + len(expr)


def _format_status_badge_text(version_no: Any, status: Any, dirty: bool = False) -> str:
    v_no = version_no or 1
    st_str = str(status or "DRAFT")
    suffix = " • Chưa lưu" if dirty else ""
    return f"v{v_no} · {st_str}{suffix}"


def _resolve_status_badge_color(status: Any, dirty: bool = False) -> str:
    if dirty:
        return "orange"
    st_str = str(status or "DRAFT").upper()
    if st_str == "ACTIVE":
        return "green"
    if st_str == "ARCHIVED":
        return "gray"
    return "orange"


def _build_version_select_options(versions: list[dict[str, Any]] | None, fallback_state: dict[str, Any] | None = None) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = []
    for v in versions or []:
        vid = v.get("id")
        if vid is None:
            continue
        v_no = v.get("version_no", 1)
        st = v.get("status", "DRAFT")
        opts.append({"value": str(vid), "label": f"v{v_no} · {st}"})
    if not opts and fallback_state and fallback_state.get("version_id") is not None:
        vid = fallback_state["version_id"]
        v_no = fallback_state.get("version_no", 1)
        st = fallback_state.get("status", "DRAFT")
        opts.append({"value": str(vid), "label": f"v{v_no} · {st}"})
    return opts


def _build_template_select_data(templates: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {
            "value": str(t["id"]),
            "label": f"{t['name']} [v{t.get('active_version_no') or 1} · {t.get('active_status', 'DRAFT')}]",
        }
        for t in templates
    ]


def _make_block(block_type: str, next_id: int) -> dict[str, Any]:
    """Khởi tạo một block mới theo chuẩn V2."""
    text_defaults = {
        "header": "Thông báo xử lý nghiệp vụ",
        "text": "Xin chào **{{actor.name}}**,\nHệ thống ReconHub gửi thông báo kết quả thực hiện nghiệp vụ.",
        "callout": "Vui lòng kiểm tra kỹ các mục phát sinh sai lệch trước khi chốt kỳ.",
        "alert": "Cảnh báo: Có {{summary.failed}} mục phát sinh lỗi cần lưu ý.",
        "indicator": "Hoàn tất xử lý {{items_count}} bản ghi",
        "info": "Thông tin chi tiết",
        "kpi": "Tổng hợp chỉ số",
        "table": "Danh sách chi tiết",
        "button": "Mở trang nghiệp vụ",
        "footer": "Email tự động từ hệ thống ReconHub. Vui lòng không trả lời thư này.",
        "divider": "",
        "spacer": "",
    }
    is_callout = block_type in ("callout", "alert")
    tone = "warning" if is_callout else "info"
    pal = CALLOUT_TONE_PALETTE[tone]

    block: dict[str, Any] = {
        "id": next_id,
        "type": block_type,
        "text": text_defaults.get(block_type, ""),
        "color": (
            "#1e3a5f"
            if block_type == "header"
            else pal["color"]
            if is_callout
            else "#047857"
            if block_type == "indicator"
            else "#ffffff"
            if block_type == "button"
            else "#26354a"
        ),
        "bg": (
            pal["bg"]
            if is_callout
            else "#ecfdf5"
            if block_type == "indicator"
            else "#0f6cbd"
            if block_type == "button"
            else "#ffffff"
        ),
        "size": 19 if block_type == "header" else 13 if block_type in ("button", "indicator") else 14,
        "pad_top": 12 if block_type == "spacer" else 12,
        "pad_bottom": 12 if block_type == "spacer" else 12,
        "pad_left": 24,
        "pad_right": 24,
        "align": "center" if block_type == "button" else "left",
        "condition": "errors" if block_type == "alert" else "always",
        "limit": 5,
        "url": "links.page",
        "columns": ["name", "status", "detail"],
        "table_scope": "all",
    }

    if is_callout:
        block["tone"] = tone
        block["title"] = "Lưu ý nghiệp vụ"
        block["border_color"] = pal["border"]
    elif block_type == "info":
        block["items"] = [
            {"key": "Người thực hiện", "value": "{{actor.name}}", "mono": False},
            {"key": "Thời điểm phát sinh", "value": "{{created_at}}", "mono": True},
        ]
    elif block_type == "kpi":
        block["metrics"] = [
            {"label": "Tổng số", "value": "{{summary.total}}", "tone": "neutral"},
            {"label": "Thành công", "value": "{{summary.success}}", "tone": "success"},
            {"label": "Có lỗi", "value": "{{summary.failed}}", "tone": "danger"},
        ]
    elif block_type == "button":
        block["button_shape"] = "rounded"
        block["button_width"] = "auto"
    elif block_type == "indicator":
        block["indicator_type"] = "dot"
        block["indicator_shape"] = "round"
        block["indicator_color"] = "#047857"
        block["border_color"] = "#a7f3d0"

    return block


# ---------------------------------------------------------------------------
# Safe wrappers cho các API Luồng A & B
# ---------------------------------------------------------------------------


def _introspect_tokens_for_studio(event_code: str | None, menu_code: str | None) -> dict[str, list[dict[str, Any]]]:
    """Lấy danh mục biến theo Event Contract (ưu tiên Luồng A) kèm fallback an toàn."""
    ev_code = event_code or "GENERAL_EXPORT"
    m_code = menu_code or "common"

    if callable(_engine_introspect_event):
        try:
            res = _engine_introspect_event(ev_code, m_code)
            if isinstance(res, dict) and ("table_fields" in res or "system_fields" in res or "event_fields" in res):
                ev_fields = list(res.get("event_fields") or []) + list(res.get("table_fields") or [])
                sys_fields = list(res.get("system_fields") or [])
                return {"table_fields": ev_fields, "system_fields": sys_fields}
        except TypeError:
            try:
                res = _engine_introspect_event(ev_code)
                if isinstance(res, dict):
                    return {
                        "table_fields": list(res.get("event_fields") or res.get("table_fields") or []),
                        "system_fields": list(res.get("system_fields") or []),
                    }
            except Exception:
                pass
        except Exception:
            pass

    page_grouped = introspect_tokens_for_page(m_code)
    table_fields = list(page_grouped.get("table_fields", []))
    system_fields = list(page_grouped.get("system_fields", []))
    seen_keys = {str(item.get("key", "")) for item in table_fields + system_fields}

    ev_def = get_event_definition(ev_code)
    if ev_def:
        for var in ev_def.variables:
            if var.key in seen_keys:
                continue
            seen_keys.add(var.key)
            entry = {
                "key": var.key,
                "label": var.label,
                "data_type": var.data_type,
                "category": var.category,
                "description": var.description,
                "example_value": var.example_value,
            }
            if var.category in ("system", "links", "actor"):
                system_fields.insert(0, entry)
            else:
                table_fields.insert(0, entry)

    if ev_code == "PASSWORD_RESET" and "links.reset" not in seen_keys:
        system_fields.insert(
            0,
            {
                "key": "links.reset",
                "label": "Liên kết đặt lại mật khẩu",
                "data_type": "link_token",
                "category": "links",
                "description": "Đường dẫn đặt lại mật khẩu người dùng",
                "example_value": "/reset-password",
            },
        )

    return {"table_fields": table_fields, "system_fields": system_fields}


def _safe_list_rule_bindings(ctx: Any, templates: list[dict[str, Any]]) -> dict[str, int | None]:
    """Đọc cấu hình gắn mẫu theo sự kiện (tương thích khi chạy độc lập hoặc có service Luồng B)."""
    bound_map: dict[str, int | None] = {}
    if callable(_svc_list_rule_bindings):
        try:
            res = _svc_list_rule_bindings(ctx)
            if res.ok and isinstance(res.data, list):
                for row in res.data:
                    if isinstance(row, dict) and row.get("event_code"):
                        tid = (
                            row.get("bound_template_id")
                            or row.get("template_id")
                            or row.get("active_template_id")
                        )
                        bound_map[str(row["event_code"])] = int(tid) if tid is not None else None
                return bound_map
        except Exception:
            pass

    for t in templates:
        ev = str(t.get("event_code") or "")
        if (
            ev
            and ev not in bound_map
            and t.get("is_active") == "Y"
            and t.get("current_active_version_id") is not None
        ):
            bound_map[ev] = int(t["id"])
    return bound_map


def _safe_bind_event_template(ctx: Any, event_code: str, template_id: int | None) -> ServiceResult[Any]:
    if callable(_svc_bind_event_template):
        res: ServiceResult[Any] = _svc_bind_event_template(ctx, event_code=event_code, template_id=template_id)
        return res
    return ServiceResult.fail(
        ErrorCode.INTERNAL_ERROR,
        "Chức năng lưu gắn quy tắc sự kiện chưa sẵn sàng trên môi trường hiện tại.",
    )


def _safe_toggle_template_active(ctx: Any, template_id: int, is_active: bool) -> ServiceResult[Any]:
    if callable(_svc_toggle_template_active):
        res: ServiceResult[Any] = _svc_toggle_template_active(ctx, template_id=template_id, is_active=is_active)
        return res
    return ServiceResult.fail(
        ErrorCode.INTERNAL_ERROR,
        "Chức năng bật/tắt trạng thái mẫu chưa sẵn sàng trên môi trường hiện tại.",
    )


# ---------------------------------------------------------------------------
# Renderers: Outline Tree, Token Cards, Catalog Drawer, Canvas V2
# ---------------------------------------------------------------------------


def _render_outline_tree(blocks: list[dict[str, Any]], selected_id: int | None) -> Any:
    """Render cây cấu trúc thứ tự các khối trong thư ở Panel Trái."""
    if not blocks:
        return dmc.Text(
            "Chưa có khối nội dung nào. Bấm chọn một loại khối phía trên để thêm vào thư.",
            size="xs",
            c="dimmed",
        )

    rows: list[Any] = []
    for idx, b in enumerate(blocks, start=1):
        b_id = b.get("id")
        b_type = str(b.get("type", "text"))
        label = TYPE_LABEL_MAP.get(b_type, b_type)
        cond = str(b.get("condition", "always"))
        is_sel = b_id == selected_id
        cond_tag = f" · [{CONDITION_LABELS.get(cond, cond)}]" if cond != "always" else ""

        cls = "mail-outline-item mail-outline-item--active" if is_sel else "mail-outline-item"
        rows.append(
            html.Div(
                [
                    dmc.Text(
                        f"{idx}. {label}{cond_tag}",
                        size="xs",
                         style={"overflow": "hidden", "textOverflow": "ellipsis", "whiteSpace": "nowrap"},
                    ),
                    DashIconify(
                        icon="lucide:chevron-right",
                        width=12,
                        color="var(--primary)" if is_sel else "var(--ink-soft)",
                    ),
                ],
                id={"type": "mail-outline-select", "index": b_id},
                n_clicks=0,
                className=cls,
            )
        )
    return html.Div(rows, className="mail-outline-list")


def _render_tokens_badges(variables: Any) -> Any:
    """Render danh sách thẻ Token tiếng Việt + mã {{token}} mono hỗ trợ lọc JS & chèn tại con trỏ."""

    def _make_card(var: dict[str, Any]) -> Any:
        key = str(var.get("key", "")).strip()
        raw_lbl = str(var.get("label") or key).strip()
        clean_lbl = _CLEAN_LABEL_SUFFIX_RE.sub("", raw_lbl).strip() or key
        example = var.get("example_value")
        if example is None:
            example = var.get("example", "")
        ex_str = ", ".join(str(x) for x in example) if isinstance(example, (list, tuple)) else str(example or "")
        desc = str(var.get("description") or "")
        tooltip_parts = [clean_lbl]
        if ex_str:
            tooltip_parts.append(f"Ví dụ: {ex_str}")
        if desc:
            tooltip_parts.append(desc)
        is_link = "link" in key.lower() or var.get("data_type") == "link_token"

        return html.Div(
            [
                dmc.Group(
                    [
                        dmc.Text(clean_lbl, size="xs", fw=600, style={"lineHeight": "1.25"}),
                        dmc.Badge(
                            "Liên kết" if is_link else str(var.get("data_type", "text")),
                            size="xs",
                            variant="light",
                            color="blue" if is_link else "gray",
                            tt="none",
                        ),
                    ],
                    justify="space-between",
                    align="center",
                    gap=4,
                ),
                dmc.Group(
                    [
                        html.Span(f"{{{{{key}}}}}", className="mail-token-code"),
                        dmc.Text(
                            ex_str[:28] + ("…" if len(ex_str) > 28 else ""),
                            size="xs",
                            c="dimmed",
                            style={"fontSize": "11px"},
                        )
                        if ex_str
                        else None,
                    ],
                    justify="space-between",
                    align="center",
                    gap=4,
                ),
            ],
            className="mail-token-card",
            title=" — ".join(tooltip_parts),
            **{  # type: ignore[arg-type]
                "data-token": key,
                "data-search": f"{clean_lbl} {key} {ex_str} {desc}".lower(),
            },
        )

    if isinstance(variables, dict) and ("table_fields" in variables or "system_fields" in variables):
        t_fields = variables.get("table_fields", [])
        s_fields = variables.get("system_fields", [])
        t_cards = [_make_card(v) for v in t_fields if v.get("key")]
        s_cards = [_make_card(v) for v in s_fields if v.get("key")]

        sections: list[Any] = []
        if t_cards:
            sections.append(
                dmc.Text(
                    f"Biến nghiệp vụ ({len(t_cards)})",
                    size="xs",
                    fw=600,
                    c="dimmed",
                    mb=4,
                )
            )
            sections.append(html.Div(t_cards, className="mail-tokens-list"))
        if s_cards:
            sections.append(
                dmc.Text(
                    f"Biến hệ thống & Liên kết ({len(s_cards)})",
                    size="xs",
                    fw=600,
                    c="dimmed",
                    mt="xs" if t_cards else 0,
                    mb=4,
                )
            )
            sections.append(html.Div(s_cards, className="mail-tokens-list"))

        if not sections:
            return dmc.Text("Không có biến dữ liệu cho sự kiện này.", size="xs", c="dimmed")
        return html.Div(sections)

    flat_cards = [_make_card(v) for v in (variables or []) if isinstance(v, dict) and v.get("key")]
    if not flat_cards:
        return dmc.Text("Không có biến dữ liệu cho sự kiện này.", size="xs", c="dimmed")
    return html.Div(flat_cards, className="mail-tokens-list")


def _render_catalog_table(
    templates: list[dict[str, Any]],
    bound_map: dict[str, int | None],
    current_template_id: int | None = None,
) -> Any:
    """Render bảng danh sách mẫu email trong Drawer Danh mục & Quy tắc."""
    if not templates:
        return empty_state(
            title="Không tìm thấy mẫu email phù hợp",
            description="Thử thay đổi từ khóa tìm kiếm, bộ lọc sự kiện hoặc tạo mẫu email mới.",
            icon="lucide:mail-search",
        )

    bound_ids = {tid for tid in bound_map.values() if tid is not None}
    rows: list[Any] = []
    for t in templates:
        tid = int(t["id"])
        is_enabled = str(t.get("is_active", "Y")).upper() == "Y"
        act_v_no = t.get("active_version_no")
        act_status = t.get("active_status", "NO_ACTIVE")
        is_bound = tid in bound_ids
        is_current = current_template_id is not None and tid == int(current_template_id)

        ver_badge = (
            dmc.Badge(f"v{act_v_no} · ACTIVE", size="xs", color="green", variant="light", tt="none", style={"whiteSpace": "nowrap"})
            if act_v_no and act_status == "ACTIVE"
            else dmc.Badge("Chưa kích hoạt", size="xs", color="gray", variant="light", tt="none", style={"whiteSpace": "nowrap"})
        )
        rule_badge = (
            dmc.Badge("Đang gắn quy tắc", size="xs", color="blue", variant="light", tt="none", style={"whiteSpace": "nowrap"})
            if is_bound or bool(t.get("is_bound_rule"))
            else dmc.Badge("Chưa gắn", size="xs", color="gray", variant="outline", tt="none", style={"whiteSpace": "nowrap"})
        )
        active_badge = (
            dmc.Badge("Đang bật", size="xs", color="teal", variant="light", tt="none", style={"whiteSpace": "nowrap"})
            if is_enabled
            else dmc.Badge("Tạm tắt", size="xs", color="red", variant="light", tt="none", style={"whiteSpace": "nowrap"})
        )

        rows.append(
            dmc.TableTr(
                [
                    dmc.TableTd(
                        dmc.Text(str(t.get("code", "")), size="xs", ff="monospace", fw=600),
                    ),
                    dmc.TableTd(
                        dmc.Group(
                            [
                                dmc.Text(str(t.get("name", "")), size="xs", fw=600 if is_current else 400),
                                dmc.Badge("Đang mở", size="xs", color="primary", variant="filled", tt="none")
                                if is_current
                                else None,
                            ],
                            gap=6,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Text(str(t.get("event_label") or t.get("event_code", "")), size="xs"),
                    ),
                    dmc.TableTd(ver_badge),
                    dmc.TableTd(rule_badge),
                    dmc.TableTd(active_badge),
                    dmc.TableTd(
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Mở thiết kế",
                                    id={"type": "mail-catalog-open-btn", "id": tid},
                                    size="compact-xs",
                                    variant="light",
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Tắt" if is_enabled else "Bật",
                                    id={"type": "mail-catalog-toggle-btn", "id": tid},
                                    size="compact-xs",
                                    variant="subtle",
                                    color="gray" if is_enabled else "teal",
                                    n_clicks=0,
                                ),
                            ],
                            gap=4,
                            justify="center",
                            wrap="nowrap",
                        )
                    ),
                ]
            )
        )

    return dmc.TableScrollContainer(
        dmc.Table(
            [
                dmc.TableThead(
                    dmc.TableTr(
                        [
                            dmc.TableTh("Mã mẫu"),
                            dmc.TableTh("Tên mẫu"),
                            dmc.TableTh("Sự kiện"),
                            dmc.TableTh("Phiên bản Active"),
                            dmc.TableTh("Gắn quy tắc"),
                            dmc.TableTh("Trạng thái"),
                            dmc.TableTh("Thao tác"),
                        ]
                    )
                ),
                dmc.TableTbody(rows),
            ],
            striped=True,
            highlightOnHover=True,
            withTableBorder=True,
            verticalSpacing="xs",
        ),
        minWidth=720,
    )


def _render_rules_binding_panel(
    all_templates: list[dict[str, Any]],
    bound_map: dict[str, int | None],
) -> Any:
    """Render danh sách quy tắc gắn sự kiện nghiệp vụ với mẫu ACTIVE."""
    event_metas = _list_all_event_metas()
    rows: list[Any] = []

    for ev in event_metas:
        matching_active = [
            {
                "value": str(t["id"]),
                "label": f"{t['name']} ({t['code']} · v{t.get('active_version_no') or 1})",
            }
            for t in all_templates
            if t.get("event_code") == ev.code
            and str(t.get("is_active", "Y")).upper() == "Y"
            and t.get("current_active_version_id") is not None
        ]
        # Nếu mẫu đang gắn thuộc nhóm khác hoặc dự phòng, vẫn hiển thị để không mất giá trị
        cur_tid = bound_map.get(ev.code)
        known_vals = {opt["value"] for opt in matching_active}
        if cur_tid is not None and str(cur_tid) not in known_vals:
            found = next((t for t in all_templates if int(t["id"]) == int(cur_tid)), None)
            if found:
                matching_active.append(
                    {
                        "value": str(found["id"]),
                        "label": f"{found['name']} ({found['code']})",
                    }
                )

        rows.append(
            dmc.Paper(
                dmc.Group(
                    [
                        dmc.Stack(
                            [
                                dmc.Group(
                                    [
                                        dmc.Text(ev.label, size="xs", fw=600),
                                        dmc.Badge(ev.code, size="xs", variant="outline", color="gray", tt="none"),
                                    ],
                                    gap=6,
                                ),
                                dmc.Text(ev.description, size="xs", c="dimmed"),
                            ],
                            gap=2,
                            style={"flex": 1, "minWidth": "240px"},
                        ),
                        dmc.Group(
                            [
                                dmc.Select(
                                    id={"type": "mail-rule-select", "event": ev.code},
                                    data=matching_active,
                                    value=str(cur_tid) if cur_tid is not None else None,
                                    placeholder="Mặc định hệ thống (Tự động)",
                                    clearable=True,
                                    size="xs",
                                    w=280,
                                ),
                                dmc.Button(
                                    "Lưu gắn quy tắc",
                                    id={"type": "mail-rule-save-btn", "event": ev.code},
                                    size="xs",
                                    variant="light",
                                    leftSection=DashIconify(icon="lucide:check", width=13),
                                    n_clicks=0,
                                ),
                            ],
                            gap="xs",
                            wrap="nowrap",
                        ),
                    ],
                    justify="space-between",
                    align="center",
                    gap="sm",
                ),
                p="xs",
                withBorder=True,
                radius="sm",
            )
        )

    return dmc.Stack(
        [
            dmc.Alert(
                "Mỗi sự kiện nghiệp vụ sử dụng một mẫu ở trạng thái Đang bật và đã có phiên bản ACTIVE. Nếu để trống, hệ thống tự động dùng mẫu dự phòng chuẩn.",
                color="blue",
                variant="light",
            ),
            *rows,
        ],
        gap="xs",
    )


def _render_edit_canvas_sheet(
    design: dict[str, Any],
    selected_id: int | None,
    scenario_data: dict[str, Any],
    event_label: str = "",
) -> list[Any]:
    """Dựng tờ thư liền mạch (Single Source of Truth từ mail_renderer) kèm Floating Action Pill."""
    _ = event_label
    safe_design = design if isinstance(design, dict) else {"blocks": []}
    blocks = safe_design.get("blocks", [])
    header_frag, footer_frag = render_brand_shell_fragments_html(safe_design, scenario_data)

    sheet_nodes: list[Any] = []

    if header_frag is not None:
        sheet_nodes.append(
            html.Div(
                dcc.Markdown(
                    header_frag,
                    dangerously_allow_html=True,
                    className="mail-canvas-html-fragment",
                ),
                className="mail-brand-shell-header",
            )
        )

    if not blocks:
        sheet_nodes.append(
            html.Div(
                "Tờ thư đang trống. Chọn một khối ở cột bên trái để thêm nội dung.",
                style={"padding": "36px 24px", "textAlign": "center", "color": "#64748b", "fontSize": "13px"},
            )
        )

    for idx, b in enumerate(blocks):
        b_id = b.get("id")
        b_type = str(b.get("type", "text"))
        cond = str(b.get("condition", "always"))
        is_visible = evaluate_condition(cond, scenario_data)
        is_selected = b_id == selected_id

        floating_pill = html.Div(
            [
                html.Span(
                    DashIconify(icon="lucide:grip-vertical", width=13),
                    className="mail-drag-handle",
                    title="Kéo để đổi vị trí khối",
                ),
                html.Span(TYPE_LABEL_MAP.get(b_type, b_type), className="mail-block-floating-label"),
                dmc.ActionIcon(
                    DashIconify(icon="lucide:arrow-up", width=12),
                    id={"type": "mail-block-btn", "action": "up", "index": b_id},
                    size="xs",
                    variant="subtle",
                    disabled=(idx == 0),
                    n_clicks=0,
                    **{"aria-label": "Đưa khối lên trên"},
                ),
                dmc.ActionIcon(
                    DashIconify(icon="lucide:arrow-down", width=12),
                    id={"type": "mail-block-btn", "action": "down", "index": b_id},
                    size="xs",
                    variant="subtle",
                    disabled=(idx == len(blocks) - 1),
                    n_clicks=0,
                    **{"aria-label": "Đưa khối xuống dưới"},
                ),
                dmc.ActionIcon(
                    DashIconify(icon="lucide:copy", width=12),
                    id={"type": "mail-block-btn", "action": "copy", "index": b_id},
                    size="xs",
                    variant="subtle",
                    n_clicks=0,
                    **{"aria-label": "Nhân bản khối"},
                ),
                dmc.ActionIcon(
                    DashIconify(icon="lucide:trash-2", width=12),
                    id={"type": "mail-block-btn", "action": "del", "index": b_id},
                    size="xs",
                    variant="subtle",
                    color="red",
                    n_clicks=0,
                    **{"aria-label": "Xóa khối"},
                ),
            ],
            className="mail-block-floating-bar",
        )

        cond_chip = (
            html.Span(
                CONDITION_LABELS.get(cond, cond),
                className="mail-block-cond-chip",
            )
            if cond != "always"
            else None
        )

        hidden_note = (
            html.Div(
                "Ẩn trong kịch bản dữ liệu thử đang chọn",
                style={"fontSize": "10px", "color": "#b45309", "padding": "2px 24px 6px 24px"},
            )
            if not is_visible
            else None
        )

        cls_parts = ["mail-drag-item", "mail-canvas-block"]
        if is_selected:
            cls_parts.append("mail-canvas-block--selected")
        if not is_visible:
            cls_parts.append("mail-canvas-block--dimmed")

        block_fragment_html = render_block_fragment_html(b, scenario_data)
        sheet_nodes.append(
            html.Div(
                [
                    cond_chip,
                    floating_pill,
                    html.Div(
                        [
                            dcc.Markdown(
                                block_fragment_html,
                                dangerously_allow_html=True,
                                className="mail-canvas-html-fragment",
                            ),
                            hidden_note,
                        ],
                        id={"type": "mail-block-select", "index": b_id},
                        n_clicks=0,
                        className="mail-canvas-block-hit",
                    ),
                ],
                className=" ".join(cls_parts),
                **{  # type: ignore[arg-type]
                    "data-block-id": str(b_id),
                    "data-block-idx": str(idx),
                },
            )
        )

    if footer_frag is not None:
        sheet_nodes.append(
            html.Div(
                dcc.Markdown(
                    footer_frag,
                    dangerously_allow_html=True,
                    className="mail-canvas-html-fragment",
                ),
                className="mail-brand-shell-footer",
            )
        )

    return sheet_nodes


def _render_preview_envelope_box(subject: str, preheader: str, scenario_data: dict[str, Any]) -> Any:
    """Khung mô phỏng thông tin đầu thư hộp thư đến cho chế độ Preview & Plain Text."""
    resolved_subj = resolve_tokens(subject or "(Chưa nhập tiêu đề thư)", scenario_data, escape_html=False)
    resolved_pre = resolve_tokens(preheader or "", scenario_data, escape_html=False)

    rows: list[Any] = [
        dmc.Group(
            [
                dmc.Text("Từ:", size="xs", c="dimmed", w=76),
                dmc.Text("ReconHub <no-reply@reconhub.local>", size="xs", ff="monospace"),
            ],
            gap="xs",
        ),
        dmc.Group(
            [
                dmc.Text("Tiêu đề:", size="xs", c="dimmed", w=76),
                dmc.Text(resolved_subj, size="xs", fw=600),
            ],
            gap="xs",
        ),
    ]
    if resolved_pre:
        rows.append(
            dmc.Group(
                [
                    dmc.Text("Xem trước:", size="xs", c="dimmed", w=76),
                    dmc.Text(resolved_pre, size="xs", c="dimmed"),
                ],
                gap="xs",
            )
        )
    return html.Div(dmc.Stack(rows, gap=2), className="mail-preview-envelope")


# ---------------------------------------------------------------------------
# Tích hợp Dynamic Form Framework (DFF MAIL_TEMPLATE) — Giữ nguyên hợp đồng
# ---------------------------------------------------------------------------


def render_mail_dff_workspace(
    ctx: Any,
    template_id: int | None,
) -> tuple[list[Any], dict[str, str], Any]:
    """Dựng danh sách Tab và nội dung Tab Thông tin mở rộng cho MAIL_TEMPLATE."""
    tabs_list: list[Any] = [
        dmc.TabsTab(
            "Thiết kế mẫu email",
            value="designer",
            leftSection=DashIconify(icon="lucide:layout-template", width=14),
        )
    ]
    pub_ext = get_published_ext_fields("MAIL_TEMPLATE")
    if pub_ext is None:
        return tabs_list, {"display": "none"}, html.Div()

    placed_ext, _, _ = pub_ext
    is_adm = bool(ctx and is_admin(ctx))

    if not template_id:
        tabs_list.append(
            dmc.TabsTab(
                "Thông tin mở rộng",
                value="ext",
                leftSection=DashIconify(icon="lucide:puzzle", width=14),
            )
        )
        return (
            tabs_list,
            {},
            dmc.Paper(
                empty_state(
                    title="Chưa chọn mẫu email",
                    description="Tạo hoặc chọn một mẫu email ở thanh công cụ phía trên để nhập thông tin mở rộng.",
                    icon="lucide:mail",
                ),
                withBorder=True,
                radius="sm",
                p="md",
            ),
        )

    loaded = load_dff_record_for_modal("MAIL_TEMPLATE", int(template_id))
    if loaded is None:
        tabs_list.append(
            dmc.TabsTab(
                "Thông tin mở rộng",
                value="ext",
                leftSection=DashIconify(icon="lucide:puzzle", width=14),
            )
        )
        return (
            tabs_list,
            {},
            dmc.Paper(
                empty_state(
                    title="Không tìm thấy mẫu email",
                    description="Vui lòng chọn lại mẫu email từ danh sách.",
                    icon="lucide:alert-circle",
                ),
                withBorder=True,
                radius="sm",
                p="md",
            ),
        )

    core_ctx, ext_dict, rec_title = loaded
    filled_cnt = sum(1 for f in placed_ext if ext_dict.get(f.field_code) not in (None, "", []))
    ext_badge = (
        dmc.Badge(str(filled_cnt), size="xs", color="teal", variant="light", tt="none")
        if filled_cnt > 0
        else None
    )
    tabs_list.append(
        dmc.TabsTab(
            "Thông tin mở rộng",
            value="ext",
            leftSection=DashIconify(icon="lucide:puzzle", width=14),
            rightSection=ext_badge,
        )
    )
    built = build_ext_form(
        "MAIL_TEMPLATE",
        "edit",
        ext_dict,
        ctx,
        form_key=MAIL_TPL_FORM_KEY,
        record_id=int(template_id),
        context_values=core_ctx,
        ext_only=True,
    )
    can_write = can_write_dff_entity(ctx, "MAIL_TEMPLATE")
    header_actions: list[Any] = []
    designer_btn = dff_designer_button("MAIL_TEMPLATE", is_adm)
    if designer_btn is not None:
        header_actions.append(designer_btn)
    header_actions.append(
        button_primary(
            "Lưu thông tin mở rộng",
            id=df_save_btn_id(MAIL_TPL_FORM_KEY),
            icon="lucide:save",
            size="xs",
            disabled=not can_write,
        )
    )
    panel_ui = dmc.Paper(
        dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Text(f"Thông tin mở rộng — {rec_title}", fw=600, size="sm"),
                        dmc.Group(header_actions, gap="xs", align="center"),
                    ],
                    justify="space-between",
                    align="center",
                ),
                built[0] if built else html.Div(),
            ],
            gap="sm",
        ),
        withBorder=True,
        radius="sm",
        p="md",
    )
    return tabs_list, {}, panel_ui


# ---------------------------------------------------------------------------
# Page Layout
# ---------------------------------------------------------------------------


def _render_block_tile(c_type: str, icon: str, label: str) -> Any:
    return html.Div(
        [
            DashIconify(icon=icon, width=14, color="var(--primary)"),
            html.Span(label),
        ],
        id={"type": "mail-tile-add", "block_type": c_type},
        n_clicks=0,
        className="mail-block-tile",
    )


def layout(**kwargs: Any) -> Any:
    """Giao diện 3 Panel không cuộn toàn trang của Mail Template Studio V2."""
    ctx = get_current_ctx()
    if ctx is None:
        return alert_box("Bạn cần đăng nhập để truy cập Mail Template Studio.", tone="crit")

    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            [
                dcc.Location(id="mail-studio-forbidden-loc", href=gate),
                alert_box("Bạn không có quyền truy cập màn hình này.", tone="crit"),
            ]
        )

    tpl_list_res = list_mail_templates(ctx)
    templates: list[dict[str, Any]] = (
        tpl_list_res.data
        if tpl_list_res.ok and isinstance(tpl_list_res.data, list)
        else []
    )

    selected_tmpl_id = templates[0]["id"] if templates else None
    init_detail: dict[str, Any] | None = None
    if selected_tmpl_id:
        det_res = get_mail_template_detail(ctx, selected_tmpl_id)
        if det_res.ok and isinstance(det_res.data, dict):
            init_detail = det_res.data

    init_cur_v = init_detail.get("current_version") if init_detail else None
    init_versions = init_detail.get("versions", []) if init_detail else []
    init_design = init_cur_v.get("design_json") if isinstance(init_cur_v, dict) else {"blocks": []}
    if not isinstance(init_design, dict):
        init_design = {"blocks": []}
    init_blocks = init_design.get("blocks", []) if isinstance(init_design.get("blocks"), list) else []
    init_subject = init_cur_v.get("subject_template", "") if isinstance(init_cur_v, dict) else ""
    init_preheader = init_cur_v.get("preheader_template", "") if isinstance(init_cur_v, dict) else ""
    init_v_id = init_cur_v.get("id") if isinstance(init_cur_v, dict) else None
    init_v_no = init_cur_v.get("version_no", 1) if isinstance(init_cur_v, dict) else 1
    init_status = init_cur_v.get("status", "DRAFT") if isinstance(init_cur_v, dict) else "DRAFT"

    tpl_meta = init_detail.get("template", {}) if init_detail else {}
    init_event_code = tpl_meta.get("event_code", "BATCH_RUN_COMPLETED") if tpl_meta else "BATCH_RUN_COMPLETED"
    init_event_label = tpl_meta.get("event_label") or _resolve_event_label(init_event_code)
    init_menu_code = tpl_meta.get("menu_code", "batch_run") if tpl_meta else "batch_run"

    init_brand_enabled = bool(
        isinstance(init_design.get("brandShell"), dict) and init_design["brandShell"].get("enabled")
    )
    init_selected_block_id = init_blocks[0].get("id") if init_blocks else None

    init_state: dict[str, Any] = {
        "template_id": selected_tmpl_id,
        "event_code": init_event_code,
        "event_label": init_event_label,
        "menu_code": init_menu_code,
        "version_id": init_v_id,
        "version_no": init_v_no,
        "status": init_status,
        "selected_block_id": init_selected_block_id,
        "scenario": "success",
        "device_mode": "desktop",
        "view_mode": "edit",
        "subject": init_subject,
        "preheader": init_preheader,
        "design_json": init_design,
        "dirty": False,
        "seq": max([int(b.get("id", 0) or 0) for b in init_blocks] + [10]),
    }

    init_tokens_data = _introspect_tokens_for_studio(init_event_code, init_menu_code)
    initial_tokens_ui = _render_tokens_badges(init_tokens_data)
    initial_outline_ui = _render_outline_tree(init_blocks, init_selected_block_id)

    all_events = _list_all_event_metas()
    event_options = [{"value": e.code, "label": f"{e.label} · {e.code}"} for e in all_events]
    template_select_data = _build_template_select_data(templates)
    version_select_data = _build_version_select_options(init_versions, init_state)

    bound_map = _safe_list_rule_bindings(ctx, templates)
    init_catalog_table = _render_catalog_table(templates, bound_map, selected_tmpl_id)
    init_rules_panel = _render_rules_binding_panel(templates, bound_map)

    is_adm = is_admin(ctx)
    tabs_list_init, tabs_style_init, ext_panel_init = render_mail_dff_workspace(ctx, selected_tmpl_id)
    init_canvas_bg = (
        init_design.get("canvasSettings", {}).get("bgColor", "#f3f5f9")
        if isinstance(init_design.get("canvasSettings"), dict)
        else "#f3f5f9"
    )

    return dmc.Box(
        [
            # 1. Stores & Notifications (giữ ở cấp con trực tiếp của root Box)
            dcc.Store(id="mail-studio-state", data=init_state),
            dcc.Store(id="mail-studio-sync-trigger", data=1),
            dcc.Store(id="mail-studio-reorder-store"),
            dcc.Store(id="mail-studio-test-trigger", data=0),
            dcc.Store(id=df_saved_signal_id(MAIL_TPL_FORM_KEY), data=None),
            dcc.Download(id="mail-studio-download"),
            html.Div(id="mail-studio-notifications"),
            dmc.NotificationContainer(id="mail-studio-dff-notif", position="top-right", zIndex=9999),

            # 2. Header & Command Bar gọn 1 dòng chuẩn Fluent Compact
            html.Div(
                dmc.Group(
                    [
                        dmc.Group(
                            [
                                DashIconify(icon="lucide:mail", width=18, color="var(--primary)"),
                                dmc.Title("Mail Template Studio", order=4),
                                dmc.Button(
                                    "Danh mục & Quy tắc",
                                    id="mail-studio-btn-open-catalog",
                                    variant="default",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:folder-kanban", width=14),
                                    n_clicks=0,
                                ),
                                dmc.Select(
                                    id="mail-studio-template-select",
                                    data=template_select_data,
                                    value=str(selected_tmpl_id) if selected_tmpl_id else None,
                                    w=240,
                                    size="xs",
                                    placeholder="Chọn mẫu email...",
                                    allowDeselect=False,
                                    searchable=True,
                                ),
                                dmc.Badge(
                                    init_event_label,
                                    id="mail-studio-event-badge",
                                    variant="light",
                                    color="blue",
                                    size="sm",
                                    tt="none",
                                    leftSection=DashIconify(icon="lucide:lock", width=11),
                                ),
                                dmc.Select(
                                    id="mail-studio-version-select",
                                    data=version_select_data,
                                    value=str(init_v_id) if init_v_id else None,
                                    w=145,
                                    size="xs",
                                    placeholder="Phiên bản",
                                    allowDeselect=False,
                                ),
                                dmc.Badge(
                                    _format_status_badge_text(init_v_no, init_status, False),
                                    id="mail-studio-badge-status",
                                    color=_resolve_status_badge_color(init_status, False),
                                    size="sm",
                                    variant="filled",
                                    tt="none",
                                ),
                            ],
                            gap="xs",
                            align="center",
                            wrap="wrap",
                        ),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Tạo mẫu mới",
                                    id="mail-studio-btn-open-create",
                                    variant="light",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:plus", width=14),
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Kiểm tra",
                                    id="mail-studio-btn-validate",
                                    variant="default",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:check-circle", width=14),
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Gửi thử",
                                    id="mail-studio-btn-open-test",
                                    variant="default",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:send", width=14),
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Lưu nháp",
                                    id="mail-studio-btn-save-draft",
                                    variant="default",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:save", width=14),
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Kích hoạt",
                                    id="mail-studio-btn-activate",
                                    variant="filled",
                                    color="primary",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:shield-check", width=14),
                                    n_clicks=0,
                                ),
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:download", width=15),
                                    id="mail-studio-btn-export-json",
                                    variant="default",
                                    size="sm",
                                    n_clicks=0,
                                    **{"aria-label": "Tải JSON thiết kế"},
                                ),
                                dff_designer_button("MAIL_TEMPLATE", is_adm),
                            ],
                            gap=6,
                            align="center",
                            wrap="wrap",
                        ),
                    ],
                    justify="space-between",
                    align="center",
                    gap="xs",
                ),
                className="mail-studio-cmdbar",
            ),

            # 3. Workspace Tabs (Thiết kế mẫu email & Thông tin mở rộng DFF)
            dmc.Tabs(
                id="mail-studio-workspace-tabs",
                value="designer",
                className="mail-studio-tabs",
                children=[
                    dmc.TabsList(
                        tabs_list_init,
                        id="mail-studio-workspace-tabs-list",
                        mb="xs",
                        style=tabs_style_init,
                    ),
                    dmc.TabsPanel(
                        value="designer",
                        id="mail-studio-designer-panel",
                        children=html.Div(
                            [
                                # ---------------- PANEL TRÁI (3 cột) ----------------
                                html.Div(
                                    dmc.Tabs(
                                        id="mail-studio-left-tabs",
                                        value="blocks",
                                        className="mail-studio-subtabs",
                                        children=[
                                            dmc.TabsList(
                                                [
                                                    dmc.TabsTab(
                                                        "Khối & Cấu trúc",
                                                        value="blocks",
                                                        leftSection=DashIconify(icon="lucide:layers", width=13),
                                                    ),
                                                    dmc.TabsTab(
                                                        "Biến sự kiện",
                                                        value="tokens",
                                                        leftSection=DashIconify(icon="lucide:braces", width=13),
                                                    ),
                                                ],
                                                grow=True,
                                            ),
                                            # Sub-tab 1: Master Brand Shell + Thư viện khối + Outline Tree
                                            dmc.TabsPanel(
                                                value="blocks",
                                                id="mail-studio-left-blocks-panel",
                                                children=dmc.Stack(
                                                    [
                                                        dmc.Paper(
                                                            dmc.Stack(
                                                                [
                                                                    dmc.Switch(
                                                                        id="mail-studio-brand-shell-switch",
                                                                        label="Dùng Header & Footer chuẩn",
                                                                        checked=init_brand_enabled,
                                                                        size="xs",
                                                                    ),
                                                                    dmc.Text(
                                                                        "Khung thương hiệu ReconHub thống nhất cho mọi thư nghiệp vụ.",
                                                                        size="xs",
                                                                        c="dimmed",
                                                                        style={"fontSize": "11px"},
                                                                    ),
                                                                ],
                                                                gap=4,
                                                            ),
                                                            p="xs",
                                                            withBorder=True,
                                                            radius="sm",
                                                        ),
                                                        dmc.Text("Bố cục & Văn bản", size="xs", fw=600, c="dimmed", mt=2),
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                _render_block_tile(c_type, icon, lbl)
                                                                for c_type, icon, lbl in LAYOUT_BLOCKS
                                                            ],
                                                        ),
                                                        dmc.Text("Dữ liệu cấu trúc", size="xs", fw=600, c="dimmed", mt=4),
                                                        dmc.SimpleGrid(
                                                            cols=2,
                                                            spacing="xs",
                                                            children=[
                                                                _render_block_tile(c_type, icon, lbl)
                                                                for c_type, icon, lbl in DATA_BLOCKS
                                                            ],
                                                        ),
                                                        dmc.Divider(my=6),
                                                        dmc.Group(
                                                            [
                                                                DashIconify(icon="lucide:list-tree", width=14, color="var(--primary)"),
                                                                dmc.Text("Cây cấu trúc thư", size="xs", fw=600),
                                                            ],
                                                            gap=6,
                                                        ),
                                                        html.Div(
                                                            initial_outline_ui,
                                                            id="mail-studio-outline-list",
                                                        ),
                                                    ],
                                                    gap="sm",
                                                ),
                                            ),
                                            # Sub-tab 2: Biến sự kiện (Tokens) + Tìm nhanh JS + Caret Insert
                                            dmc.TabsPanel(
                                                value="tokens",
                                                children=dmc.Stack(
                                                    [
                                                        dmc.Paper(
                                                            html.Div(
                                                                [
                                                                    dmc.Text(
                                                                        "Sự kiện cố định của mẫu",
                                                                        size="xs",
                                                                        c="dimmed",
                                                                        style={"fontSize": "11px"},
                                                                    ),
                                                                    dmc.Text(
                                                                        f"{init_event_label} ({init_event_code})",
                                                                        size="xs",
                                                                        fw=600,
                                                                    ),
                                                                ],
                                                                id="mail-studio-event-info-box",
                                                            ),
                                                            p="xs",
                                                            withBorder=True,
                                                            radius="sm",
                                                        ),
                                                        # Giữ Select ẩn để tương thích 100% chữ ký callback handle_save_draft
                                                        html.Div(
                                                            dmc.Select(
                                                                id="mail-studio-page-select",
                                                                data=get_available_pages(),
                                                                value=init_menu_code,
                                                                size="xs",
                                                            ),
                                                            style={"display": "none"},
                                                        ),
                                                        dmc.TextInput(
                                                            id="mail-studio-token-search",
                                                            placeholder="Tìm nhanh biến theo nhãn hoặc mã...",
                                                            leftSection=DashIconify(icon="lucide:search", width=14),
                                                            size="xs",
                                                        ),
                                                        dmc.Text(
                                                            "Đặt con trỏ vào ô nhập rồi bấm thẻ biến để chèn trực tiếp:",
                                                            size="xs",
                                                            c="dimmed",
                                                            style={"fontSize": "11px"},
                                                        ),
                                                        html.Div(
                                                            initial_tokens_ui,
                                                            id="mail-studio-tokens-container",
                                                        ),
                                                    ],
                                                    gap="sm",
                                                ),
                                            ),
                                        ],
                                    ),
                                    className="mail-studio-panel",
                                ),

                                # ---------------- PANEL GIỮA (6 cột) ----------------
                                html.Div(
                                    [
                                        html.Div(
                                            dmc.Group(
                                                [
                                                    dmc.SegmentedControl(
                                                        id="mail-studio-mode-toggle",
                                                        value="edit",
                                                        data=[
                                                            {"value": "edit", "label": "Soạn thảo"},
                                                            {"value": "preview", "label": "Xem trước HTML"},
                                                            {"value": "plaintext", "label": "Plain Text"},
                                                        ],
                                                        size="xs",
                                                    ),
                                                    dmc.SegmentedControl(
                                                        id="mail-studio-scenario-toggle",
                                                        value="success",
                                                        data=[
                                                            {"value": "success", "label": "Thành công"},
                                                            {"value": "error", "label": "Có lỗi"},
                                                            {"value": "empty", "label": "Rỗng"},
                                                        ],
                                                        size="xs",
                                                    ),
                                                    dmc.Group(
                                                        [
                                                            dmc.SegmentedControl(
                                                                id="mail-studio-device-toggle",
                                                                value="desktop",
                                                                data=[
                                                                    {"value": "desktop", "label": "600px"},
                                                                    {"value": "mobile", "label": "375px"},
                                                                ],
                                                                size="xs",
                                                            ),
                                                            dmc.SegmentedControl(
                                                                id="mail-studio-canvas-bg-toggle",
                                                                value=init_canvas_bg,
                                                                data=[
                                                                    {"value": "#f3f5f9", "label": "Nền xám"},
                                                                    {"value": "#ffffff", "label": "Nền trắng"},
                                                                ],
                                                                size="xs",
                                                            ),
                                                        ],
                                                        gap=6,
                                                    ),
                                                ],
                                                justify="space-between",
                                                align="center",
                                                gap="xs",
                                                wrap="wrap",
                                            ),
                                            className="mail-canvas-toolbar",
                                        ),
                                        html.Div(
                                            dmc.SimpleGrid(
                                                cols=2,
                                                spacing="md",
                                                children=[
                                                    dmc.TextInput(
                                                        id="mail-studio-subject-input",
                                                        label="Tiêu đề thư",
                                                        placeholder="Ví dụ: [ReconHub] Thông báo {{actor.name}}",
                                                        value=init_subject,
                                                        size="xs",
                                                    ),
                                                    dmc.TextInput(
                                                        id="mail-studio-preheader-input",
                                                        label="Văn bản xem trước",
                                                        placeholder="Hiển thị tóm tắt cạnh tiêu đề trong hộp thư đến",
                                                        value=init_preheader,
                                                        size="xs",
                                                    ),
                                                ],
                                            ),
                                            className="mail-canvas-envelope-inputs",
                                        ),
                                        dmc.Box(
                                            dmc.Box(
                                                id="mail-studio-canvas-content",
                                                className="mail-canvas-sheet",
                                                style={"maxWidth": "600px"},
                                            ),
                                            id="mail-studio-canvas-wrapper",
                                            className="mail-canvas-viewport",
                                            style={"backgroundColor": init_canvas_bg},
                                        ),
                                    ],
                                    className="mail-studio-panel",
                                ),

                                # ---------------- PANEL PHẢI (3 cột) ----------------
                                html.Div(
                                    [
                                        html.Div(
                                            dmc.Group(
                                                [
                                                    DashIconify(icon="lucide:sliders-horizontal", width=15, color="var(--primary)"),
                                                    dmc.Text(
                                                        "Thuộc tính khối",
                                                        id="mail-studio-prop-title",
                                                        fw=600,
                                                        size="xs",
                                                    ),
                                                ],
                                                gap=6,
                                            ),
                                            className="mail-studio-panel-header",
                                        ),
                                        html.Div(
                                            [
                                                html.Div(
                                                    empty_state(
                                                        title="Chưa chọn khối",
                                                        description="Bấm vào một khối trên tờ thư hoặc trong Cây cấu trúc thư để chỉnh sửa thuộc tính.",
                                                    ),
                                                    id="mail-studio-prop-empty-alert",
                                                    style={"display": "none"},
                                                ),
                                                dmc.Stack(
                                                    [
                                                        # 1. Nhóm Nội dung văn bản
                                                        html.Div(
                                                            dmc.Textarea(
                                                                id="mail-studio-prop-text",
                                                                label="Nội dung văn bản",
                                                                description="Hỗ trợ **in đậm**, `mã mono` và chèn {{token}}",
                                                                placeholder="Nhập nội dung hoặc bấm thẻ biến để chèn...",
                                                                value="",
                                                                autosize=True,
                                                                minRows=3,
                                                                size="xs",
                                                            ),
                                                            id="mail-studio-prop-text-wrap",
                                                        ),
                                                        # 1b. Nhóm Chỉ báo nhấn mạnh (Indicator cho Đoạn văn & khối Chỉ báo)
                                                        html.Div(
                                                            dmc.Paper(
                                                                dmc.Stack(
                                                                    [
                                                                        dmc.Group(
                                                                            [
                                                                                dmc.Group(
                                                                                    [
                                                                                        DashIconify(icon="lucide:disc", width=14, color="var(--primary)"),
                                                                                        dmc.Text("Chỉ báo nhấn mạnh", size="xs", fw=600),
                                                                                    ],
                                                                                    gap=6,
                                                                                ),
                                                                                html.Div(
                                                                                    dmc.Switch(
                                                                                        id="mail-studio-prop-ind-enabled",
                                                                                        label="Bật",
                                                                                        checked=False,
                                                                                        size="xs",
                                                                                    ),
                                                                                    id="mail-studio-prop-ind-switch-wrap",
                                                                                ),
                                                                            ],
                                                                            justify="space-between",
                                                                            align="center",
                                                                        ),
                                                                        html.Div(
                                                                            dmc.Stack(
                                                                                [
                                                                                    dmc.Box(
                                                                                        [
                                                                                            dmc.Text("Kiểu hiển thị chỉ báo", size="xs", c="dimmed", mb=4),
                                                                                            dmc.SegmentedControl(
                                                                                                id="mail-studio-prop-ind-type",
                                                                                                data=[
                                                                                                    {"value": "dot", "label": "Chấm tròn"},
                                                                                                    {"value": "bar", "label": "Thanh đứng"},
                                                                                                    {"value": "badge", "label": "Huy hiệu"},
                                                                                                ],
                                                                                                value="dot",
                                                                                                fullWidth=True,
                                                                                                size="xs",
                                                                                            ),
                                                                                        ]
                                                                                    ),
                                                                                    dmc.SimpleGrid(
                                                                                        cols=2,
                                                                                        spacing="xs",
                                                                                        children=[
                                                                                            dmc.ColorInput(
                                                                                                id="mail-studio-prop-ind-color",
                                                                                                label="Màu chỉ báo",
                                                                                                value="#2563eb",
                                                                                                withEyeDropper=False,
                                                                                                popoverProps={"withinPortal": True},
                                                                                                size="xs",
                                                                                                swatches=[
                                                                                                    "#2563eb",
                                                                                                    "#059669",
                                                                                                    "#d97706",
                                                                                                    "#dc2626",
                                                                                                    "#7c3aed",
                                                                                                    "#475569",
                                                                                                ],
                                                                                                format="hex",
                                                                                            ),
                                                                                            dmc.Select(
                                                                                                id="mail-studio-prop-ind-shape",
                                                                                                label="Độ bo góc",
                                                                                                data=[
                                                                                                    {"value": "round", "label": "Tròn"},
                                                                                                    {"value": "rounded", "label": "Bo nhẹ"},
                                                                                                    {"value": "square", "label": "Vuông"},
                                                                                                ],
                                                                                                value="round",
                                                                                                size="xs",
                                                                                            ),
                                                                                        ],
                                                                                    ),
                                                                                    html.Div(
                                                                                        dmc.TextInput(
                                                                                            id="mail-studio-prop-ind-text",
                                                                                            label="Nhãn huy hiệu",
                                                                                            placeholder="Ví dụ: QUAN TRỌNG, THÔNG BÁO",
                                                                                            value="",
                                                                                            size="xs",
                                                                                        ),
                                                                                        id="mail-studio-prop-ind-text-wrap",
                                                                                        style={"display": "none"},
                                                                                    ),
                                                                                ],
                                                                                gap="xs",
                                                                            ),
                                                                            id="mail-studio-prop-ind-options",
                                                                            style={"display": "none"},
                                                                        ),
                                                                    ],
                                                                    gap="xs",
                                                                ),
                                                                p="sm",
                                                                withBorder=True,
                                                                radius="sm",
                                                            ),
                                                            id="mail-studio-prop-ind-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 2. Nhóm Callout / Cảnh báo
                                                        html.Div(
                                                            dmc.Stack(
                                                                [
                                                                    dmc.Box(
                                                                        [
                                                                            dmc.Text("Sắc thái thông báo", size="xs", fw=600, mb=4),
                                                                            dmc.SegmentedControl(
                                                                                id="mail-studio-prop-callout-tone",
                                                                                data=[
                                                                                    {"value": "info", "label": "Thông tin"},
                                                                                    {"value": "success", "label": "Thành công"},
                                                                                    {"value": "warning", "label": "Cảnh báo"},
                                                                                    {"value": "danger", "label": "Lỗi"},
                                                                                ],
                                                                                value="info",
                                                                                fullWidth=True,
                                                                                size="xs",
                                                                            ),
                                                                        ]
                                                                    ),
                                                                    dmc.TextInput(
                                                                        id="mail-studio-prop-callout-title",
                                                                        label="Tiêu đề hộp thông báo",
                                                                        placeholder="Ví dụ: Lưu ý kiểm tra đối soát",
                                                                        value="",
                                                                        size="xs",
                                                                    ),
                                                                ],
                                                                gap=6,
                                                            ),
                                                            id="mail-studio-prop-callout-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 3. Nhóm Danh sách thuộc tính Key-Value động (info)
                                                        html.Div(
                                                            dmc.Textarea(
                                                                id="mail-studio-prop-kv-text",
                                                                label="Các dòng thuộc tính",
                                                                description="Mỗi dòng theo mẫu: Tên nhãn | Giá trị hoặc {{token}} | mono (tùy chọn)",
                                                                placeholder=(
                                                                    "Tên đăng nhập | {{user.username}} | mono\n"
                                                                    "Họ và tên | {{user.full_name}}\n"
                                                                    "Vai trò | {{user.roles}}"
                                                                ),
                                                                value="",
                                                                autosize=True,
                                                                minRows=4,
                                                                size="xs",
                                                            ),
                                                            id="mail-studio-prop-kv-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 4. Nhóm Thẻ chỉ số KPI động (kpi)
                                                        html.Div(
                                                            dmc.Textarea(
                                                                id="mail-studio-prop-kpi-text",
                                                                label="Danh sách thẻ chỉ số",
                                                                description="Mỗi dòng 1 thẻ (tối đa 4): Nhãn | {{token}} | neutral/success/warning/danger",
                                                                placeholder=(
                                                                    "Tổng số | {{summary.total}} | neutral\n"
                                                                    "Thành công | {{summary.success}} | success\n"
                                                                    "Có lỗi | {{summary.failed}} | danger"
                                                                ),
                                                                value="",
                                                                autosize=True,
                                                                minRows=3,
                                                                size="xs",
                                                            ),
                                                            id="mail-studio-prop-kpi-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 5. Nhóm Bảng dữ liệu (table)
                                                        html.Div(
                                                            dmc.Stack(
                                                                [
                                                                    dmc.Box(
                                                                        [
                                                                            dmc.Text("Phạm vi dữ liệu", size="xs", fw=600, mb=4),
                                                                            dmc.SegmentedControl(
                                                                                id="mail-studio-prop-table-scope",
                                                                                data=[
                                                                                    {"value": "all", "label": "Tất cả danh sách"},
                                                                                    {"value": "target_only", "label": "Chỉ người nhận"},
                                                                                ],
                                                                                value="all",
                                                                                fullWidth=True,
                                                                                size="xs",
                                                                            ),
                                                                        ]
                                                                    ),
                                                                    dmc.NumberInput(
                                                                        id="mail-studio-prop-limit",
                                                                        label="Số dòng tối đa",
                                                                        description="Giới hạn từ 1 đến 20 dòng",
                                                                        min=1,
                                                                        max=20,
                                                                        value=5,
                                                                        size="xs",
                                                                    ),
                                                                    dmc.Text("Cột hiển thị", size="xs", fw=600),
                                                                    dmc.CheckboxGroup(
                                                                        id="mail-studio-prop-columns",
                                                                        value=["name", "status", "detail"],
                                                                        children=dmc.Stack(
                                                                            id="mail-studio-prop-columns-stack",
                                                                            children=[
                                                                                dmc.Checkbox(label="Tên mục", value="name", size="xs"),
                                                                                dmc.Checkbox(label="Trạng thái", value="status", size="xs"),
                                                                                dmc.Checkbox(label="Chi tiết", value="detail", size="xs"),
                                                                            ],
                                                                            gap=4,
                                                                        ),
                                                                    ),
                                                                ],
                                                                gap=6,
                                                            ),
                                                            id="mail-studio-prop-table-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 6. Nhóm Nút liên kết (button)
                                                        html.Div(
                                                            dmc.Stack(
                                                                [
                                                                    dmc.Select(
                                                                        id="mail-studio-prop-url",
                                                                        label="Đích đến hệ thống",
                                                                        description="Chỉ cho phép liên kết nội bộ an toàn",
                                                                        data=[
                                                                            {"value": "links.login", "label": "Trang đăng nhập (/login)"},
                                                                            {"value": "links.reset", "label": "Đặt lại mật khẩu (/reset-password)"},
                                                                            {"value": "links.page", "label": "Màn hình nghiệp vụ gốc"},
                                                                            {"value": "links.result", "label": "Kết quả phiên chạy đối soát"},
                                                                            {"value": "links.download", "label": "Tải tệp kết xuất"},
                                                                            {"value": "links.template", "label": "Quản lý mẫu đối soát"},
                                                                        ],
                                                                        value="links.page",
                                                                        size="xs",
                                                                    ),
                                                                    dmc.Select(
                                                                        id="mail-studio-prop-btn-shape",
                                                                        label="Hình dạng nút",
                                                                        data=[
                                                                            {"value": "rounded", "label": "Bo góc nhẹ"},
                                                                            {"value": "round", "label": "Bo tròn viên thuốc"},
                                                                            {"value": "square", "label": "Vuông góc"},
                                                                        ],
                                                                        value="rounded",
                                                                        size="xs",
                                                                    ),
                                                                    dmc.Box(
                                                                        [
                                                                            dmc.Text("Độ rộng nút", size="xs", fw=600, mb=4),
                                                                            dmc.SegmentedControl(
                                                                                id="mail-studio-prop-btn-width",
                                                                                data=[
                                                                                    {"value": "auto", "label": "Tự co giãn"},
                                                                                    {"value": "full", "label": "Toàn chiều ngang"},
                                                                                ],
                                                                                value="auto",
                                                                                fullWidth=True,
                                                                                size="xs",
                                                                            ),
                                                                        ]
                                                                    ),
                                                                ],
                                                                gap=6,
                                                            ),
                                                            id="mail-studio-prop-btn-options-wrap",
                                                            style={"display": "none"},
                                                        ),
                                                        # 7. Nhóm Định dạng & Khoảng đệm (Accordion gọn)
                                                        dmc.Accordion(
                                                            id="mail-studio-prop-style-accordion",
                                                            value="formatting",
                                                            variant="contained",
                                                            radius="sm",
                                                            children=[
                                                                dmc.AccordionItem(
                                                                    value="formatting",
                                                                    children=[
                                                                        dmc.AccordionControl(
                                                                            dmc.Text("Định dạng & Khoảng đệm", size="xs", fw=600)
                                                                        ),
                                                                        dmc.AccordionPanel(
                                                                            dmc.Stack(
                                                                                [
                                                                                    dmc.SimpleGrid(
                                                                                        cols=2,
                                                                                        spacing="xs",
                                                                                        children=[
                                                                                            dmc.NumberInput(
                                                                                                id="mail-studio-prop-size",
                                                                                                label="Cỡ chữ",
                                                                                                min=10,
                                                                                                max=36,
                                                                                                value=14,
                                                                                                size="xs",
                                                                                            ),
                                                                                            dmc.Select(
                                                                                                id="mail-studio-prop-align",
                                                                                                label="Căn lề",
                                                                                                data=[
                                                                                                    {"value": "left", "label": "Căn trái"},
                                                                                                    {"value": "center", "label": "Căn giữa"},
                                                                                                    {"value": "right", "label": "Căn phải"},
                                                                                                ],
                                                                                                value="left",
                                                                                                size="xs",
                                                                                            ),
                                                                                        ],
                                                                                    ),
                                                                                    dmc.SimpleGrid(
                                                                                        cols=4,
                                                                                        spacing="xs",
                                                                                        children=[
                                                                                            dmc.NumberInput(
                                                                                                id="mail-studio-prop-pad-top",
                                                                                                label="Đệm trên",
                                                                                                min=0,
                                                                                                max=60,
                                                                                                value=12,
                                                                                                size="xs",
                                                                                            ),
                                                                                            dmc.NumberInput(
                                                                                                id="mail-studio-prop-pad-bottom",
                                                                                                label="Đệm dưới",
                                                                                                min=0,
                                                                                                max=60,
                                                                                                value=12,
                                                                                                size="xs",
                                                                                            ),
                                                                                            dmc.NumberInput(
                                                                                                id="mail-studio-prop-pad-left",
                                                                                                label="Đệm trái",
                                                                                                min=0,
                                                                                                max=60,
                                                                                                value=24,
                                                                                                size="xs",
                                                                                            ),
                                                                                            dmc.NumberInput(
                                                                                                id="mail-studio-prop-pad-right",
                                                                                                label="Đệm phải",
                                                                                                min=0,
                                                                                                max=60,
                                                                                                value=24,
                                                                                                size="xs",
                                                                                            ),
                                                                                        ],
                                                                                    ),
                                                                                    dmc.SimpleGrid(
                                                                                        cols=2,
                                                                                        spacing="xs",
                                                                                        children=[
                                                                                            dmc.ColorInput(
                                                                                                id="mail-studio-prop-color",
                                                                                                label="Màu chữ",
                                                                                                value="#26354a",
                                                                                                withEyeDropper=False,
                                                                                                popoverProps={"withinPortal": True},
                                                                                                size="xs",
                                                                                                swatches=[
                                                                                                    "#1e3a5f",
                                                                                                    "#0f6cbd",
                                                                                                    "#065f46",
                                                                                                    "#92400e",
                                                                                                    "#991b1b",
                                                                                                    "#475569",
                                                                                                    "#000000",
                                                                                                    "#ffffff",
                                                                                                ],
                                                                                                format="hex",
                                                                                            ),
                                                                                            dmc.ColorInput(
                                                                                                id="mail-studio-prop-bg",
                                                                                                label="Màu nền",
                                                                                                value="#ffffff",
                                                                                                withEyeDropper=False,
                                                                                                popoverProps={"withinPortal": True},
                                                                                                size="xs",
                                                                                                swatches=[
                                                                                                    "#ffffff",
                                                                                                    "#f8fafc",
                                                                                                    "#eff6ff",
                                                                                                    "#ecfdf5",
                                                                                                    "#fffbeb",
                                                                                                    "#fef2f2",
                                                                                                    "#e2e8f0",
                                                                                                    "#0f6cbd",
                                                                                                ],
                                                                                                format="hex",
                                                                                            ),
                                                                                        ],
                                                                                    ),
                                                                                ],
                                                                                gap="sm",
                                                                            )
                                                                        ),
                                                                    ],
                                                                )
                                                            ],
                                                        ),
                                                        # 8. Nhóm Điều kiện hiển thị
                                                        dmc.Select(
                                                            id="mail-studio-prop-cond",
                                                            label="Điều kiện hiển thị",
                                                            description="Tự động ẩn hoặc hiện khối theo dữ liệu thực tế",
                                                            data=[
                                                                {"value": "always", "label": "Luôn hiển thị"},
                                                                {"value": "errors", "label": "Chỉ hiển thị khi có lỗi"},
                                                                {"value": "noerrors", "label": "Chỉ hiển thị khi thành công"},
                                                                {"value": "target_only", "label": "Chỉ khi gửi đích danh người nhận"},
                                                                {"value": "all_users", "label": "Chỉ khi gửi danh sách nhiều mục"},
                                                            ],
                                                            value="always",
                                                            size="xs",
                                                        ),
                                                    ],
                                                    id="mail-studio-prop-form",
                                                    gap="sm",
                                                ),
                                            ],
                                            className="mail-studio-panel-scroll",
                                        ),
                                    ],
                                    className="mail-studio-panel",
                                ),
                            ],
                            className="mail-studio-grid-3col",
                        ),
                    ),
                    dmc.TabsPanel(
                        value="ext",
                        id="mail-studio-dff-panel",
                        children=ext_panel_init,
                    ),
                ],
            ),

            # 4. Drawer "Danh mục Mẫu & Quy tắc gắn sự kiện"
            dmc.Drawer(
                id="mail-studio-drawer-catalog",
                title="Danh mục mẫu email & Quy tắc gắn sự kiện",
                size="860px",
                zIndex=1200,
                position="left",
                opened=False,
                children=dmc.Tabs(
                    id="mail-studio-catalog-tabs",
                    value="catalog",
                    children=[
                        dmc.TabsList(
                            [
                                dmc.TabsTab(
                                    "Danh mục mẫu",
                                    value="catalog",
                                    leftSection=DashIconify(icon="lucide:list", width=14),
                                ),
                                dmc.TabsTab(
                                    "Quy tắc gửi theo sự kiện",
                                    value="rules",
                                    leftSection=DashIconify(icon="lucide:git-branch", width=14),
                                ),
                            ],
                            mb="sm",
                        ),
                        dmc.TabsPanel(
                            value="catalog",
                            children=dmc.Stack(
                                [
                                    dmc.Group(
                                        [
                                            dmc.TextInput(
                                                id="mail-studio-catalog-search",
                                                placeholder="Tìm theo mã, tên hoặc mô tả mẫu...",
                                                leftSection=DashIconify(icon="lucide:search", width=14),
                                                size="xs",
                                                style={"flex": 1},
                                            ),
                                            dmc.Select(
                                                id="mail-studio-catalog-event-filter",
                                                placeholder="Tất cả sự kiện",
                                                data=event_options,
                                                value=None,
                                                clearable=True,
                                                size="xs",
                                                w=240,
                                            ),
                                        ],
                                        gap="xs",
                                    ),
                                    html.Div(
                                        init_catalog_table,
                                        id="mail-studio-catalog-table-wrap",
                                    ),
                                ],
                                gap="sm",
                            ),
                        ),
                        dmc.TabsPanel(
                            value="rules",
                            children=html.Div(
                                init_rules_panel,
                                id="mail-studio-rules-panel-wrap",
                            ),
                        ),
                    ],
                ),
            ),

            # 5. Modal Tạo mẫu mới (tuân thủ UI-007 & CAND-UI-004)
            dmc.Modal(
                id="mail-studio-modal-create",
                title="Tạo mẫu email nghiệp vụ mới",
                opened=False,
                children=dmc.Stack(
                    [
                        dmc.TextInput(
                            id="mail-studio-new-code",
                            label="Mã mẫu email",
                            placeholder="Ví dụ: TMPL_BATCH_RUN_ERROR",
                            required=True,
                            size="xs",
                        ),
                        dmc.TextInput(
                            id="mail-studio-new-name",
                            label="Tên hiển thị mẫu",
                            placeholder="Ví dụ: Thông báo kết quả phiên chạy bộ đối soát",
                            required=True,
                            size="xs",
                        ),
                        dmc.Select(
                            id="mail-studio-new-event",
                            label="Sự kiện nghiệp vụ",
                            data=event_options,
                            value=event_options[0]["value"] if event_options else None,
                            required=True,
                            size="xs",
                        ),
                        dmc.Select(
                            id="mail-studio-new-page",
                            label="Phân hệ dữ liệu",
                            data=get_available_pages(),
                            value="batch_run",
                            required=True,
                            size="xs",
                        ),
                        dmc.Textarea(
                            id="mail-studio-new-desc",
                            label="Mô tả mục đích",
                            placeholder="Ghi chú ngắn gọn phạm vi áp dụng của mẫu...",
                            minRows=2,
                            size="xs",
                        ),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Hủy",
                                    id="mail-studio-new-cancel",
                                    variant="default",
                                    size="xs",
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Khởi tạo mẫu",
                                    id="mail-studio-new-submit",
                                    color="primary",
                                    size="xs",
                                    n_clicks=0,
                                ),
                            ],
                            justify="flex-end",
                            mt="xs",
                        ),
                    ],
                    gap="xs",
                ),
            ),

            # 6. Modal Kiểm tra tính hợp lệ
            dmc.Modal(
                id="mail-studio-modal-validate",
                title="Kết quả kiểm tra mẫu email",
                children=html.Div(id="mail-studio-validate-content"),
                opened=False,
            ),

            # 7. Modal Gửi thử nghiệm
            dmc.Modal(
                id="mail-studio-modal-test",
                title="Gửi email thử nghiệm",
                opened=False,
                children=dmc.Stack(
                    [
                        dmc.Alert(
                            "Email thử nghiệm chỉ sử dụng dữ liệu kịch bản mẫu, không truy xuất dữ liệu Oracle thật. Tiêu đề thư tự động gắn tiền tố [TEST].",
                            color="blue",
                            variant="light",
                        ),
                        dmc.TextInput(
                            id="mail-studio-test-email",
                            label="Địa chỉ email nhận thử",
                            placeholder="Ví dụ: designer@reconhub.local",
                            value=getattr(ctx, "email", None) or "designer@reconhub.local",
                            required=True,
                            size="xs",
                        ),
                        dmc.Select(
                            id="mail-studio-test-scenario",
                            label="Kịch bản dữ liệu thử",
                            data=[
                                {"value": "success", "label": "Thành công"},
                                {"value": "error", "label": "Có lỗi phát sinh"},
                                {"value": "empty", "label": "Không có dữ liệu"},
                            ],
                            value="success",
                            size="xs",
                        ),
                        html.Div(
                            dmc.Paper(
                                dmc.Stack(
                                    [
                                        dmc.Group(
                                            [
                                                DashIconify(icon="lucide:send", width=14, color="var(--primary)"),
                                                dmc.Text(
                                                    "Đang kết nối máy chủ SMTP và gửi thư thử nghiệm...",
                                                    size="xs",
                                                    fw=600,
                                                ),
                                            ],
                                            gap=6,
                                        ),
                                        dmc.Progress(
                                            id="mail-studio-test-progress",
                                            value=100,
                                            striped=True,
                                            animated=True,
                                            size="md",
                                            radius="sm",
                                            color="primary",
                                        ),
                                    ],
                                    gap=6,
                                ),
                                p="xs",
                                withBorder=True,
                                radius="sm",
                            ),
                            id="mail-studio-test-progress-wrap",
                            style={"display": "none"},
                        ),
                        html.Div(id="mail-studio-test-alert"),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Hủy",
                                    id="mail-studio-test-cancel",
                                    variant="default",
                                    size="xs",
                                    n_clicks=0,
                                ),
                                dmc.Button(
                                    "Gửi ngay",
                                    id="mail-studio-test-submit",
                                    color="primary",
                                    size="xs",
                                    leftSection=DashIconify(icon="lucide:send", width=14),
                                    n_clicks=0,
                                ),
                            ],
                            justify="flex-end",
                            mt="xs",
                        ),
                    ],
                    gap="xs",
                ),
            ),
        ],
        className="mail-studio-root",
    )


# ---------------------------------------------------------------------------
# Callbacks
# ---------------------------------------------------------------------------


@callback(
    Output("mail-studio-tokens-container", "children"),
    Input("mail-studio-state", "data"),
    Input("mail-studio-page-select", "value"),
)
def update_tokens_container(
    state: dict[str, Any] | None,
    page_code: str | None = None,
) -> Any:
    """Hiển thị danh mục thẻ Token theo đúng sự kiện cố định của mẫu đang mở."""
    ctx = get_current_ctx()
    event_code = (state or {}).get("event_code")
    menu_code = (state or {}).get("menu_code") or page_code or "user"
    tmpl_id = (state or {}).get("template_id")

    if tmpl_id and not event_code and ctx:
        det_res = get_mail_template_detail(ctx, int(tmpl_id))
        if det_res.ok and isinstance(det_res.data, dict):
            tpl = det_res.data.get("template", {})
            event_code = tpl.get("event_code")
            menu_code = tpl.get("menu_code") or menu_code

    grouped = _introspect_tokens_for_studio(event_code, menu_code)
    return _render_tokens_badges(grouped)


@callback(
    Output("mail-studio-outline-list", "children"),
    Output("mail-studio-badge-status", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "color", allow_duplicate=True),
    Output("mail-studio-event-badge", "children"),
    Output("mail-studio-event-info-box", "children"),
    Output("mail-studio-brand-shell-switch", "checked"),
    Input("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def sync_chrome_and_outline(
    state: dict[str, Any] | None,
) -> tuple[Any, str, str, str, Any, bool]:
    """Đồng bộ Cây cấu trúc thư, chỉ báo • Chưa lưu, Badge Sự kiện và trạng thái Brand Shell."""
    if not state:
        raise PreventUpdate

    design = state.get("design_json") or {}
    blocks = design.get("blocks", []) if isinstance(design, dict) else []
    selected_id = state.get("selected_block_id")
    outline_ui = _render_outline_tree(blocks, selected_id)

    v_no = state.get("version_no", 1)
    status = state.get("status", "DRAFT")
    dirty = bool(state.get("dirty", False))
    badge_txt = _format_status_badge_text(v_no, status, dirty)
    badge_col = _resolve_status_badge_color(status, dirty)

    ev_code = str(state.get("event_code") or "GENERAL_EXPORT")
    ev_label = str(state.get("event_label") or _resolve_event_label(ev_code))
    info_children = [
        dmc.Text("Sự kiện cố định của mẫu", size="xs", c="dimmed", style={"fontSize": "11px"}),
        dmc.Text(f"{ev_label} ({ev_code})", size="xs", fw=600),
    ]
    brand_enabled = bool(
        isinstance(design, dict)
        and isinstance(design.get("brandShell"), dict)
        and design["brandShell"].get("enabled")
    )
    return outline_ui, badge_txt, badge_col, ev_label, info_children, brand_enabled


@callback(
    Output("mail-studio-canvas-content", "children"),
    Output("mail-studio-canvas-content", "style"),
    Output("mail-studio-canvas-wrapper", "style"),
    Input("mail-studio-state", "data"),
    Input("mail-studio-page-select", "value"),
)
def render_canvas(
    state: dict[str, Any] | None,
    page_select_val: str | None = None,
) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """Render vùng Canvas chính theo 3 chế độ: edit (Document-First), preview (<iframe srcDoc>), plaintext."""
    if not state:
        return html.Div(), {}, {}

    ctx = get_current_ctx()
    if not ctx:
        return html.Div(), {}, {}

    tmpl_id = state.get("template_id")
    event_code = state.get("event_code")
    menu_code = state.get("menu_code") or page_select_val or "user"
    if tmpl_id and not event_code:
        det_res = get_mail_template_detail(ctx, int(tmpl_id))
        if det_res.ok and isinstance(det_res.data, dict):
            tpl = det_res.data.get("template", {})
            event_code = tpl.get("event_code", "GENERAL_EXPORT")
            menu_code = tpl.get("menu_code") or menu_code
    event_code = event_code or "GENERAL_EXPORT"
    event_label = state.get("event_label") or _resolve_event_label(event_code)

    scenario_name = str(state.get("scenario") or "success")
    scenario_data = get_sample_payload(event_code, scenario_name)
    page_mock = get_mock_payload_for_page(menu_code, scenario_name)
    merged_scenario = {**page_mock, **scenario_data}

    raw_design = state.get("design_json")
    design: dict[str, Any] = raw_design if isinstance(raw_design, dict) else {"blocks": []}
    selected_id = state.get("selected_block_id")
    view_mode = str(state.get("view_mode") or "edit")
    device_mode = str(state.get("device_mode") or "desktop")
    subject = str(state.get("subject") or "")
    preheader = str(state.get("preheader") or "")

    canvas_settings = design.get("canvasSettings", {}) if isinstance(design.get("canvasSettings"), dict) else {}
    canvas_bg = str(canvas_settings.get("bgColor") or "#f3f5f9")
    max_w_num = 375 if device_mode == "mobile" else int(canvas_settings.get("maxWidth") or 600)
    max_w = f"{max_w_num}px"
    wrapper_style = {"backgroundColor": canvas_bg}

    if view_mode == "preview":
        preview_design = {
            **design,
            "canvasSettings": {**canvas_settings, "maxWidth": max_w_num, "bgColor": canvas_bg},
        }
        compiled_html = render_html_email(
            preview_design,
            merged_scenario,
            preheader=preheader,
            embed_preview=True,
        )
        preview_style = {
            "maxWidth": max_w,
            "width": "100%",
            "margin": "0 auto",
            "backgroundColor": "transparent",
            "border": "none",
            "boxShadow": "none",
        }
        envelope = _render_preview_envelope_box(subject, preheader, merged_scenario)
        iframe = html.Iframe(
            id="mail-studio-preview-iframe",
            srcDoc=compiled_html,
            className="mail-preview-iframe",
            title="Xem trước HTML email",
            sandbox="allow-same-origin",
            style={"width": "100%", "maxWidth": max_w},
        )
        return [envelope, iframe], preview_style, wrapper_style

    if view_mode == "plaintext":
        compiled_text = render_plain_text(design, merged_scenario)
        plain_style = {
            "maxWidth": max_w,
            "width": "100%",
            "margin": "0 auto",
            "backgroundColor": "transparent",
            "border": "none",
            "boxShadow": "none",
        }
        envelope = _render_preview_envelope_box(subject, preheader, merged_scenario)
        pre_box = html.Pre(
            compiled_text or "(Không có nội dung văn bản thuần trong kịch bản hiện tại)",
            id="mail-studio-plaintext-pre",
            className="mail-plaintext-box",
        )
        return [envelope, pre_box], plain_style, wrapper_style

    raw_shell = design.get("brandShell")
    brand_enabled = bool(
        isinstance(raw_shell, dict)
        and raw_shell.get("enabled", design.get("useBrandShell", False))
    )
    sheet_style: dict[str, Any] = {
        "maxWidth": max_w,
        "width": "100%",
        "margin": "0 auto",
        "backgroundColor": "#ffffff",
    }
    if brand_enabled:
        sheet_style["borderTop"] = "4px solid #0F6CBD"
    sheet_children = _render_edit_canvas_sheet(design, selected_id, merged_scenario, event_label)
    return sheet_children, sheet_style, wrapper_style


@callback(
    Output("mail-studio-prop-title", "children"),
    Output("mail-studio-prop-text", "value"),
    Output("mail-studio-prop-callout-tone", "value"),
    Output("mail-studio-prop-callout-title", "value"),
    Output("mail-studio-prop-kv-text", "value"),
    Output("mail-studio-prop-kpi-text", "value"),
    Output("mail-studio-prop-url", "value"),
    Output("mail-studio-prop-limit", "value"),
    Output("mail-studio-prop-columns", "value"),
    Output("mail-studio-prop-columns-stack", "children"),
    Output("mail-studio-prop-table-scope", "value"),
    Output("mail-studio-prop-size", "value"),
    Output("mail-studio-prop-pad-top", "value"),
    Output("mail-studio-prop-pad-bottom", "value"),
    Output("mail-studio-prop-pad-left", "value"),
    Output("mail-studio-prop-pad-right", "value"),
    Output("mail-studio-prop-color", "value"),
    Output("mail-studio-prop-bg", "value"),
    Output("mail-studio-prop-align", "value"),
    Output("mail-studio-prop-cond", "value"),
    Output("mail-studio-prop-btn-shape", "value"),
    Output("mail-studio-prop-btn-width", "value"),
    Output("mail-studio-prop-text-wrap", "style"),
    Output("mail-studio-prop-callout-wrap", "style"),
    Output("mail-studio-prop-kv-wrap", "style"),
    Output("mail-studio-prop-kpi-wrap", "style"),
    Output("mail-studio-prop-table-wrap", "style"),
    Output("mail-studio-prop-btn-options-wrap", "style"),
    Output("mail-studio-prop-empty-alert", "style"),
    Output("mail-studio-prop-form", "style"),
    Output("mail-studio-prop-color", "label"),
    Output("mail-studio-prop-bg", "label"),
    Output("mail-studio-prop-ind-wrap", "style"),
    Output("mail-studio-prop-ind-switch-wrap", "style"),
    Output("mail-studio-prop-ind-options", "style", allow_duplicate=True),
    Output("mail-studio-prop-ind-enabled", "checked"),
    Output("mail-studio-prop-ind-type", "value"),
    Output("mail-studio-prop-ind-color", "value"),
    Output("mail-studio-prop-ind-shape", "value"),
    Output("mail-studio-prop-ind-text", "value"),
    Output("mail-studio-prop-ind-text-wrap", "style", allow_duplicate=True),
    Input("mail-studio-sync-trigger", "data"),
    State("mail-studio-state", "data"),
    prevent_initial_call="initial_duplicate",
)
def sync_properties_panel(
    trigger_cnt: int | None,
    state: dict[str, Any] | None,
) -> tuple[Any, ...]:
    """Đồng bộ giá trị từ khối đang chọn sang Inspector thuộc tính theo ngữ cảnh."""
    if not state:
        raise PreventUpdate

    blocks = state.get("design_json", {}).get("blocks", [])
    selected_id = state.get("selected_block_id")
    block = next((b for b in blocks if b.get("id") == selected_id), None)

    default_checkboxes = [
        dmc.Checkbox(label="Tên mục", value="name", size="xs"),
        dmc.Checkbox(label="Trạng thái", value="status", size="xs"),
        dmc.Checkbox(label="Chi tiết", value="detail", size="xs"),
    ]
    hide = {"display": "none"}
    show = {"display": "block"}

    if not block:
        return (
            "Thuộc tính khối",
            "",
            "info",
            "",
            "",
            "",
            "links.page",
            5,
            ["name", "status", "detail"],
            default_checkboxes,
            "all",
            14,
            12,
            12,
            24,
            24,
            "#26354a",
            "#ffffff",
            "left",
            "always",
            "rounded",
            "auto",
            hide,
            hide,
            hide,
            hide,
            hide,
            hide,
            show,
            hide,
            "Màu chữ",
            "Màu nền",
            hide,
            hide,
            hide,
            False,
            "dot",
            "#2563eb",
            "round",
            "",
            hide,
        )

    b_type = str(block.get("type", "text"))
    type_name = TYPE_LABEL_MAP.get(b_type, b_type)
    title = f"Thuộc tính: {type_name}"

    is_callout = b_type in ("callout", "alert")
    callout_tone = str(
        block.get("tone")
        or ("warning" if b_type == "alert" else "info")
    )
    if callout_tone not in CALLOUT_TONE_PALETTE:
        callout_tone = "info"
    callout_title = str(block.get("title") or "")

    # Đồng bộ thiết lập Chỉ báo (Indicator) cho cả khối 'indicator' độc lập và khối 'text'
    if b_type == "indicator":
        ind_wrap_style = show
        ind_switch_style = hide
        ind_enabled = True
        ind_options_style = show
        ind_type = str(block.get("indicator_type") or "dot")
        ind_color = str(block.get("indicator_color") or block.get("color") or "#047857")
        ind_shape = str(block.get("indicator_shape") or "round")
        ind_text = str(block.get("indicator_text") or "")
        ind_text_wrap_style = hide
    elif b_type == "text":
        ind_wrap_style = show
        ind_switch_style = show
        ind_enabled = bool(block.get("has_indicator", False))
        ind_options_style = show if ind_enabled else hide
        ind_type = str(block.get("indicator_type") or "dot")
        ind_color = str(block.get("indicator_color") or "#2563eb")
        ind_shape = str(block.get("indicator_shape") or "round")
        ind_text = str(block.get("indicator_text") or "")
        ind_text_wrap_style = show if (ind_enabled and ind_type == "badge") else hide
    else:
        ind_wrap_style = hide
        ind_switch_style = hide
        ind_enabled = False
        ind_options_style = hide
        ind_type = "dot"
        ind_color = "#2563eb"
        ind_shape = "round"
        ind_text = ""
        ind_text_wrap_style = hide

    kv_text = format_kv_items_text(block.get("items")) if b_type == "info" else ""
    kpi_text = format_kpi_metrics_text(block) if b_type == "kpi" else ""

    menu_code = str(state.get("menu_code") or "user")
    col_opts = get_table_columns_options_for_page(menu_code)
    col_checkboxes = [
        dmc.Checkbox(label=_CLEAN_LABEL_SUFFIX_RE.sub("", lbl), value=val, size="xs")
        for val, lbl in col_opts
    ]
    valid_col_keys = {val for val, _ in col_opts}
    cur_cols = list(block.get("columns") or [])
    if not cur_cols or not any(c in valid_col_keys for c in cur_cols):
        cur_cols = [val for val, _ in col_opts[:4]]

    pad_default = int(block.get("pad", 16) or 16)
    p_top = int(block.get("pad_top", pad_default) or 0)
    p_bot = int(block.get("pad_bottom", pad_default) or 0)
    p_left = int(block.get("pad_left", 24) or 0)
    p_right = int(block.get("pad_right", 24) or 0)

    text_wrap_style = hide if b_type in ("divider", "spacer") else show
    callout_wrap_style = show if is_callout else hide
    kv_wrap_style = show if b_type == "info" else hide
    kpi_wrap_style = show if b_type == "kpi" else hide
    table_wrap_style = show if b_type == "table" else hide
    btn_wrap_style = show if b_type == "button" else hide

    color_lbl = "Màu chữ nút" if b_type == "button" else "Màu chữ"
    bg_lbl = "Màu nền nút" if b_type == "button" else "Màu nền"

    return (
        title,
        str(block.get("text", "")),
        callout_tone,
        callout_title,
        kv_text,
        kpi_text,
        str(block.get("url", "links.page")),
        int(block.get("limit", 5) or 5),
        cur_cols,
        col_checkboxes,
        str(block.get("table_scope", "all")),
        int(block.get("size", 14) or 14),
        p_top,
        p_bot,
        p_left,
        p_right,
        str(block.get("color", "#26354a")),
        str(block.get("bg", "#ffffff")),
        str(block.get("align", "left")),
        str(block.get("condition", "always")),
        str(block.get("button_shape", "rounded")),
        str(block.get("button_width", "auto")),
        text_wrap_style,
        callout_wrap_style,
        kv_wrap_style,
        kpi_wrap_style,
        table_wrap_style,
        btn_wrap_style,
        hide,
        show,
        color_lbl,
        bg_lbl,
        ind_wrap_style,
        ind_switch_style,
        ind_options_style,
        ind_enabled,
        ind_type,
        ind_color,
        ind_shape,
        ind_text,
        ind_text_wrap_style,
    )


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Input("mail-studio-prop-text", "value"),
    Input("mail-studio-prop-callout-tone", "value"),
    Input("mail-studio-prop-callout-title", "value"),
    Input("mail-studio-prop-kv-text", "value"),
    Input("mail-studio-prop-kpi-text", "value"),
    Input("mail-studio-prop-url", "value"),
    Input("mail-studio-prop-limit", "value"),
    Input("mail-studio-prop-columns", "value"),
    Input("mail-studio-prop-table-scope", "value"),
    Input("mail-studio-prop-size", "value"),
    Input("mail-studio-prop-pad-top", "value"),
    Input("mail-studio-prop-pad-bottom", "value"),
    Input("mail-studio-prop-pad-left", "value"),
    Input("mail-studio-prop-pad-right", "value"),
    Input("mail-studio-prop-color", "value"),
    Input("mail-studio-prop-bg", "value"),
    Input("mail-studio-prop-align", "value"),
    Input("mail-studio-prop-cond", "value"),
    Input("mail-studio-prop-btn-shape", "value"),
    Input("mail-studio-prop-btn-width", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_property_change(
    text_val: str | None,
    callout_tone: str | None,
    callout_title: str | None,
    kv_text: str | None,
    kpi_text: str | None,
    url_val: str | None,
    limit_val: int | None,
    columns_val: list[str] | None,
    table_scope_val: str | None,
    size_val: int | None,
    pad_top_val: int | None,
    pad_bottom_val: int | None,
    pad_left_val: int | None,
    pad_right_val: int | None,
    color_val: str | None,
    bg_val: str | None,
    align_val: str | None,
    cond_val: str | None,
    btn_shape_val: str | None,
    btn_width_val: str | None,
    state: dict[str, Any] | None,
) -> Any:
    """Cập nhật thuộc tính của khối đang chọn khi người dùng thao tác trên Inspector."""
    if not state or not state.get("selected_block_id"):
        raise PreventUpdate

    st = copy.deepcopy(state)
    sel_id = st["selected_block_id"]
    blocks = st.get("design_json", {}).get("blocks", [])
    block = next((b for b in blocks if b.get("id") == sel_id), None)
    if not block:
        raise PreventUpdate

    before = copy.deepcopy(block)
    b_type = str(block.get("type", "text"))

    try:
        trig = dash.ctx.triggered_id
    except Exception:
        trig = None

    if text_val is not None and b_type not in ("divider", "spacer"):
        block["text"] = text_val

    if b_type in ("callout", "alert"):
        prev_tone = block.get("tone")
        if callout_tone is not None and callout_tone in CALLOUT_TONE_PALETTE:
            block["tone"] = callout_tone
            if trig == "mail-studio-prop-callout-tone" or (prev_tone and prev_tone != callout_tone):
                pal = CALLOUT_TONE_PALETTE[callout_tone]
                block["bg"] = pal["bg"]
                block["color"] = pal["color"]
                block["border_color"] = pal["border"]
        if callout_title is not None:
            block["title"] = callout_title

    if b_type == "info" and kv_text is not None:
        block["items"] = parse_kv_items_text(kv_text)

    if b_type == "kpi" and kpi_text is not None:
        block["metrics"] = parse_kpi_metrics_text(kpi_text)

    if url_val is not None and b_type == "button":
        block["url"] = url_val
    if btn_shape_val is not None and b_type == "button":
        block["button_shape"] = btn_shape_val
    if btn_width_val is not None and b_type == "button":
        block["button_width"] = btn_width_val

    if b_type == "table":
        if limit_val is not None:
            block["limit"] = max(1, min(20, int(limit_val)))
        if columns_val is not None:
            block["columns"] = columns_val
        if table_scope_val is not None:
            block["table_scope"] = table_scope_val

    if size_val is not None:
        block["size"] = max(10, min(36, int(size_val)))
    if pad_top_val is not None:
        block["pad_top"] = max(0, min(60, int(pad_top_val)))
        block["pad"] = block["pad_top"]
    if pad_bottom_val is not None:
        block["pad_bottom"] = max(0, min(60, int(pad_bottom_val)))
    if pad_left_val is not None:
        block["pad_left"] = max(0, min(60, int(pad_left_val)))
    if pad_right_val is not None:
        block["pad_right"] = max(0, min(60, int(pad_right_val)))
    if color_val is not None and trig != "mail-studio-prop-callout-tone":
        block["color"] = color_val
    if bg_val is not None and trig != "mail-studio-prop-callout-tone":
        block["bg"] = bg_val
    if align_val is not None:
        block["align"] = align_val
    if cond_val is not None:
        block["condition"] = cond_val

    if block == before:
        raise PreventUpdate

    st["dirty"] = True
    return st


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Input("mail-studio-prop-ind-enabled", "checked"),
    Input("mail-studio-prop-ind-type", "value"),
    Input("mail-studio-prop-ind-color", "value"),
    Input("mail-studio-prop-ind-shape", "value"),
    Input("mail-studio-prop-ind-text", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_indicator_property_change(
    ind_enabled: bool | None,
    ind_type: str | None,
    ind_color: str | None,
    ind_shape: str | None,
    ind_text: str | None,
    state: dict[str, Any] | None,
) -> Any:
    """Cập nhật cấu hình Chỉ báo nhấn mạnh (Indicator) cho khối Đoạn văn hoặc khối Chỉ báo."""
    if not state or not state.get("selected_block_id"):
        raise PreventUpdate

    st = copy.deepcopy(state)
    sel_id = st["selected_block_id"]
    blocks = st.get("design_json", {}).get("blocks", [])
    block = next((b for b in blocks if b.get("id") == sel_id), None)
    if not block or str(block.get("type", "text")) not in ("text", "indicator"):
        raise PreventUpdate

    before = copy.deepcopy(block)
    b_type = str(block.get("type", "text"))

    if b_type == "text" and ind_enabled is not None:
        block["has_indicator"] = bool(ind_enabled)
    if ind_type in ("dot", "bar", "badge"):
        block["indicator_type"] = ind_type
    if ind_color:
        block["indicator_color"] = ind_color
        if b_type == "indicator":
            block["color"] = ind_color
            block["border_color"] = ind_color
    if ind_shape in ("round", "rounded", "square"):
        block["indicator_shape"] = ind_shape
    if ind_text is not None and b_type == "text":
        block["indicator_text"] = ind_text

    if block == before:
        raise PreventUpdate

    st["dirty"] = True
    return st


clientside_callback(
    """
    function(isChecked, indType, switchStyle) {
        const isStandalone = switchStyle && switchStyle.display === 'none';
        const showOpts = isStandalone || Boolean(isChecked);
        const showBadgeTxt = (!isStandalone) && showOpts && indType === 'badge';
        return [
            showOpts ? {'display': 'block'} : {'display': 'none'},
            showBadgeTxt ? {'display': 'block'} : {'display': 'none'}
        ];
    }
    """,
    Output("mail-studio-prop-ind-options", "style", allow_duplicate=True),
    Output("mail-studio-prop-ind-text-wrap", "style", allow_duplicate=True),
    Input("mail-studio-prop-ind-enabled", "checked"),
    Input("mail-studio-prop-ind-type", "value"),
    State("mail-studio-prop-ind-switch-wrap", "style"),
    prevent_initial_call=True,
)


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Input("mail-studio-brand-shell-switch", "checked"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_brand_shell_toggle(
    checked: bool | None,
    state: dict[str, Any] | None,
) -> Any:
    """Bật hoặc tắt khung thương hiệu ReconHub (design_json['brandShell']['enabled'])."""
    if not state or checked is None:
        raise PreventUpdate

    st = copy.deepcopy(state)
    design = st.setdefault("design_json", {})
    brand = design.setdefault("brandShell", {})
    new_val = bool(checked)
    if bool(brand.get("enabled")) == new_val:
        raise PreventUpdate

    brand["enabled"] = new_val
    brand.setdefault("title", "ReconHub")
    brand.setdefault("subtitle", st.get("event_label") or "Thông báo nghiệp vụ")
    brand.setdefault(
        "footerText",
        "Email tự động từ hệ thống ReconHub. Vui lòng không trả lời trực tiếp thư này.",
    )
    st["dirty"] = True
    return st


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Input({"type": "mail-tile-add", "block_type": ALL}, "n_clicks"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_add_block(
    n_clicks_list: list[int | None],
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int]:
    """Thêm khối mới vào ngay sau khối đang chọn trên tờ thư."""
    if not state or not any(n_clicks_list):
        raise PreventUpdate

    trig_id = dash.ctx.triggered_id
    if not isinstance(trig_id, dict):
        raise PreventUpdate

    block_type = str(trig_id.get("block_type", "text"))
    st = copy.deepcopy(state)
    design = st.setdefault("design_json", {})
    blocks = design.setdefault("blocks", [])

    next_seq = int(st.get("seq", 10) or 10) + 1
    new_block = _make_block(block_type, next_seq)

    sel_id = st.get("selected_block_id")
    insert_idx = len(blocks)
    if sel_id is not None:
        for idx, b in enumerate(blocks):
            if b.get("id") == sel_id:
                insert_idx = idx + 1
                break

    blocks.insert(insert_idx, new_block)
    st["selected_block_id"] = new_block["id"]
    st["seq"] = next_seq
    st["dirty"] = True
    return st, (sync_cnt or 0) + 1


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Input({"type": "mail-block-select", "index": ALL}, "n_clicks"),
    Input({"type": "mail-outline-select", "index": ALL}, "n_clicks"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_select_block(
    canvas_clicks: list[int | None],
    outline_clicks: list[int | None],
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int]:
    """Chọn khối khi bấm trên Canvas hoặc bấm trong Cây cấu trúc thư (Outline Tree)."""
    if not state or (not any(canvas_clicks) and not any(outline_clicks)):
        raise PreventUpdate

    trig_id = dash.ctx.triggered_id
    if not isinstance(trig_id, dict):
        raise PreventUpdate

    sel_id = trig_id.get("index")
    if sel_id == state.get("selected_block_id"):
        raise PreventUpdate

    st = copy.deepcopy(state)
    st["selected_block_id"] = sel_id
    return st, (sync_cnt or 0) + 1


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Input({"type": "mail-block-btn", "action": ALL, "index": ALL}, "n_clicks"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_block_action(
    n_clicks_list: list[int | None],
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int]:
    """Xử lý Lên, Xuống, Nhân bản, Xóa từ Floating Action Pill của từng khối."""
    if not state or not any(n_clicks_list):
        raise PreventUpdate

    trig_id = dash.ctx.triggered_id
    if not isinstance(trig_id, dict):
        raise PreventUpdate

    action = trig_id.get("action")
    target_id = trig_id.get("index")

    st = copy.deepcopy(state)
    blocks = st.get("design_json", {}).get("blocks", [])
    idx = next((i for i, b in enumerate(blocks) if b.get("id") == target_id), -1)
    if idx < 0:
        raise PreventUpdate

    if action == "del":
        blocks.pop(idx)
        st["selected_block_id"] = blocks[min(idx, len(blocks) - 1)]["id"] if blocks else None
        st["dirty"] = True
    elif action == "copy":
        next_seq = int(st.get("seq", 10) or 10) + 1
        cloned = copy.deepcopy(blocks[idx])
        cloned["id"] = next_seq
        blocks.insert(idx + 1, cloned)
        st["selected_block_id"] = next_seq
        st["seq"] = next_seq
        st["dirty"] = True
    elif action == "up" and idx > 0:
        blocks[idx], blocks[idx - 1] = blocks[idx - 1], blocks[idx]
        st["selected_block_id"] = target_id
        st["dirty"] = True
    elif action == "down" and idx < len(blocks) - 1:
        blocks[idx], blocks[idx + 1] = blocks[idx + 1], blocks[idx]
        st["selected_block_id"] = target_id
        st["dirty"] = True

    return st, (sync_cnt or 0) + 1


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Input("mail-studio-canvas-bg-toggle", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_canvas_bg_change(bg_color: str | None, state: dict[str, Any] | None) -> Any:
    """Đổi màu nền ngoài của bức thư."""
    if not state or not bg_color:
        raise PreventUpdate
    st = copy.deepcopy(state)
    design = st.setdefault("design_json", {})
    canvas_settings = design.setdefault("canvasSettings", {})
    if canvas_settings.get("bgColor") == bg_color:
        raise PreventUpdate
    canvas_settings["bgColor"] = bg_color
    st["dirty"] = True
    return st


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Input("mail-studio-reorder-store", "data"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_drag_reorder(
    reorder_data: dict[str, Any] | None,
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int]:
    """Sắp xếp lại thứ tự khối khi kéo thả trên Canvas."""
    if not reorder_data or not state:
        raise PreventUpdate

    from_id = reorder_data.get("from_id")
    to_id = reorder_data.get("to_id")
    if from_id is None or to_id is None or from_id == to_id:
        raise PreventUpdate

    st = copy.deepcopy(state)
    blocks = st.get("design_json", {}).get("blocks", [])
    from_idx = next((i for i, b in enumerate(blocks) if b.get("id") == from_id), -1)
    to_idx = next((i for i, b in enumerate(blocks) if b.get("id") == to_id), -1)
    if from_idx < 0 or to_idx < 0:
        raise PreventUpdate

    moved_block = blocks.pop(from_idx)
    blocks.insert(to_idx, moved_block)
    st["selected_block_id"] = from_id
    st["dirty"] = True
    return st, (sync_cnt or 0) + 1


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Input("mail-studio-device-toggle", "value"),
    Input("mail-studio-mode-toggle", "value"),
    Input("mail-studio-scenario-toggle", "value"),
    Input("mail-studio-subject-input", "value"),
    Input("mail-studio-preheader-input", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_top_bar_changes(
    device_mode: str | None,
    view_mode: str | None,
    scenario_mode: str | None,
    subject: str | None,
    preheader: str | None,
    state: dict[str, Any] | None,
) -> Any:
    """Cập nhật chế độ xem, kịch bản dữ liệu thử, kích thước thiết bị và Envelope."""
    if not state:
        raise PreventUpdate

    st = copy.deepcopy(state)
    new_subj = subject if subject is not None else st.get("subject", "")
    new_pre = preheader if preheader is not None else st.get("preheader", "")
    envelope_changed = (new_subj != st.get("subject", "")) or (new_pre != st.get("preheader", ""))

    st["device_mode"] = device_mode or "desktop"
    st["view_mode"] = view_mode or "edit"
    st["scenario"] = scenario_mode or "success"
    st["subject"] = new_subj
    st["preheader"] = new_pre
    if envelope_changed:
        st["dirty"] = True
    return st


@callback(
    Output("mail-studio-modal-validate", "opened"),
    Output("mail-studio-validate-content", "children"),
    Input("mail-studio-btn-validate", "n_clicks"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_validate(n_clicks: int | None, state: dict[str, Any] | None) -> tuple[bool, Any]:
    """Kiểm tra toàn diện tính hợp lệ của mẫu email theo schema sự kiện."""
    if not state or not n_clicks:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        return False, None

    tmpl_id = state.get("template_id")
    event_code = str(state.get("event_code") or "GENERAL_EXPORT")
    tmpl_name = "Mẫu email"
    menu_code = str(state.get("menu_code") or "user")
    if tmpl_id:
        det_res = get_mail_template_detail(ctx, int(tmpl_id))
        if det_res.ok and isinstance(det_res.data, dict):
            tpl = det_res.data.get("template", {})
            event_code = tpl.get("event_code", event_code)
            tmpl_name = tpl.get("name", tmpl_name)
            menu_code = tpl.get("menu_code") or menu_code

    design = state.get("design_json", {})
    subject = str(state.get("subject", ""))
    errors = validate_design(design, event_code, subject=subject, name=tmpl_name, menu_code=menu_code)

    if errors:
        err_list = dmc.List(children=[dmc.ListItem(std_html.unescape(str(err))) for err in errors], size="sm", c="red")
        content = dmc.Alert(
            title=f"Phát hiện {len(errors)} điểm cần điều chỉnh",
            children=err_list,
            color="red",
            variant="light",
        )
    else:
        content = dmc.Alert(
            title="Mẫu email hợp lệ hoàn toàn",
            children="Toàn bộ biến dữ liệu khớp với sự kiện nghiệp vụ, liên kết an toàn và cấu trúc bảng HTML tương thích với Outlook cùng Gmail.",
            color="green",
            variant="light",
            icon=DashIconify(icon="lucide:check-circle-2", width=20),
        )

    return True, content


@callback(
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "color", allow_duplicate=True),
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output({"type": "df-error", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "children", allow_duplicate=True),
    Output("mail-studio-workspace-tabs", "value", allow_duplicate=True),
    Output(df_saved_signal_id(MAIL_TPL_FORM_KEY), "data", allow_duplicate=True),
    Input("mail-studio-btn-save-draft", "n_clicks"),
    State("mail-studio-state", "data"),
    State("mail-studio-page-select", "value"),
    State({"type": "df-input", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "value"),
    State({"type": "df-input", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "id"),
    State({"type": "df-bool", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "checked"),
    State({"type": "df-bool", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "id"),
    State({"type": "df-error", "form": MAIL_TPL_FORM_KEY, "field": ALL}, "id"),
    prevent_initial_call=True,
)
def handle_save_draft(
    n_clicks: int | None,
    state: dict[str, Any] | None,
    page_select: str | None = None,
    df_input_values: list[Any] | None = None,
    df_input_ids: list[dict[str, str]] | None = None,
    df_bool_values: list[Any] | None = None,
    df_bool_ids: list[dict[str, str]] | None = None,
    df_error_ids: list[dict[str, str]] | None = None,
) -> Any:
    """Lưu bản nháp phiên bản hiện tại kèm EXT_ATTRS (giữ nguyên hợp đồng 7 phần tử cho DFF)."""
    if not state or not n_clicks:
        raise PreventUpdate

    err_ids_list = list(df_error_ids or [])
    clear_errs = ["" for _ in err_ids_list]

    ctx = get_current_ctx()
    if not ctx:
        return notify_error("Chưa đăng nhập."), no_update, no_update, no_update, clear_errs, no_update, no_update

    tmpl_id = state.get("template_id")
    if not tmpl_id:
        return notify_error("Chưa chọn mẫu email để lưu."), no_update, no_update, no_update, clear_errs, no_update, no_update

    v_id = state.get("version_id")
    subject = state.get("subject", "")
    preheader = state.get("preheader", "")
    design = state.get("design_json", {})
    # Ưu tiên menu_code gốc của template để không ghi đè ngầm EVENT_CODE
    page_code = state.get("menu_code") or page_select

    ext_payload: dict[str, Any] | None = None
    if has_published_ext_fields("MAIL_TEMPLATE"):
        ext_payload = extract_df_inputs_to_dict(
            df_input_ids,
            df_input_values,
            df_bool_ids,
            df_bool_values,
        )

    save_res = save_draft_version(
        ctx,
        template_id=int(tmpl_id),
        version_id=v_id,
        subject=subject,
        preheader=preheader,
        design_json=design,
        page_code=page_code,
        ext_attrs=ext_payload,
    )

    if not save_res.ok:
        f_errs = (save_res.details or {}).get("field_errors") if isinstance(save_res.details, dict) else {}
        if isinstance(f_errs, dict) and f_errs:
            err_children = [
                f_errs.get(eid["field"], "") if isinstance(eid, dict) else ""
                for eid in err_ids_list
            ]
            return (
                notify_error(save_res.message or "Dữ liệu mở rộng chưa hợp lệ."),
                no_update,
                no_update,
                no_update,
                err_children,
                "ext",
                no_update,
            )
        return (
            notify_error(save_res.message or "Lưu bản nháp thất bại."),
            no_update,
            no_update,
            no_update,
            clear_errs,
            no_update,
            no_update,
        )

    save_data = save_res.data if isinstance(save_res.data, dict) else {}
    cur_v = save_data.get("current_version", {})
    new_v_no = cur_v.get("version_no", state.get("version_no", 1))
    new_status = cur_v.get("status", "DRAFT")

    st = copy.deepcopy(state)
    st["version_id"] = cur_v.get("id")
    st["version_no"] = new_v_no
    st["status"] = new_status
    st["dirty"] = False
    if page_code:
        st["menu_code"] = page_code

    badge_text = _format_status_badge_text(new_v_no, new_status, False)
    badge_color = _resolve_status_badge_color(new_status, False)
    signal: Any = (
        {
            "entity_code": "MAIL_TEMPLATE",
            "record_id": tmpl_id,
            "mode": "edit",
            "source": "draft",
            "ts": time.time(),
        }
        if ext_payload is not None
        else no_update
    )

    return (
        notify_success(f"Đã lưu bản nháp v{new_v_no} ({new_status})."),
        badge_text,
        badge_color,
        st,
        clear_errs,
        no_update,
        signal,
    )


@callback(
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "color", allow_duplicate=True),
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-template-select", "data", allow_duplicate=True),
    Input("mail-studio-btn-activate", "n_clicks"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_activate(n_clicks: int | None, state: dict[str, Any] | None) -> Any:
    """Kích hoạt phiên bản đang mở làm ACTIVE."""
    if not state or not n_clicks:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        return notify_error("Chưa đăng nhập."), no_update, no_update, no_update, no_update

    tmpl_id = state.get("template_id")
    v_id = state.get("version_id")
    if not tmpl_id or not v_id:
        return notify_error("Chưa có phiên bản để kích hoạt."), no_update, no_update, no_update, no_update

    act_res = activate_version(ctx, template_id=int(tmpl_id), version_id=int(v_id))
    if not act_res.ok:
        return (
            notify_error(act_res.message or "Không thể kích hoạt phiên bản."),
            no_update,
            no_update,
            no_update,
            no_update,
        )

    act_data = act_res.data if isinstance(act_res.data, dict) else {}
    cur_v = act_data.get("current_version", {})
    v_no = cur_v.get("version_no", state.get("version_no", 1))

    st = copy.deepcopy(state)
    st["status"] = "ACTIVE"
    st["dirty"] = False

    tpl_res = list_mail_templates(ctx)
    tpl_opts = (
        _build_template_select_data(tpl_res.data)
        if tpl_res.ok and isinstance(tpl_res.data, list)
        else no_update
    )

    return (
        notify_success(f"Đã kích hoạt phiên bản v{v_no} sang trạng thái ACTIVE."),
        _format_status_badge_text(v_no, "ACTIVE", False),
        "green",
        st,
        tpl_opts,
    )


@callback(
    Output("mail-studio-version-select", "data"),
    Output("mail-studio-version-select", "value"),
    Input("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def sync_version_dropdown(state: dict[str, Any] | None) -> tuple[Any, Any]:
    """Đồng bộ danh sách phiên bản trên thanh công cụ mỗi khi đổi mẫu, lưu nháp mới hoặc kích hoạt."""
    if not state or not state.get("template_id"):
        return [], None
    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate
    det_res = get_mail_template_detail(ctx, int(state["template_id"]), state.get("version_id"))
    if not det_res.ok or not isinstance(det_res.data, dict):
        opts = _build_version_select_options([], state)
        val = str(state["version_id"]) if state.get("version_id") is not None else None
        return opts, val
    versions = det_res.data.get("versions", [])
    opts = _build_version_select_options(versions, state)
    val = str(state["version_id"]) if state.get("version_id") is not None else None
    return opts, val


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Output("mail-studio-subject-input", "value", allow_duplicate=True),
    Output("mail-studio-preheader-input", "value", allow_duplicate=True),
    Input("mail-studio-version-select", "value"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_switch_version(
    ver_id_str: str | None,
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int, str, str]:
    """Nạp nội dung một phiên bản khác (DRAFT / ACTIVE / ARCHIVED) của mẫu đang mở."""
    if not state or not ver_id_str or not state.get("template_id"):
        raise PreventUpdate

    target_vid = int(ver_id_str)
    if state.get("version_id") == target_vid:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate

    det_res = get_mail_template_detail(ctx, int(state["template_id"]), version_id=target_vid)
    if not det_res.ok or not isinstance(det_res.data, dict):
        raise PreventUpdate

    cur_v = det_res.data.get("current_version") or {}
    design = cur_v.get("design_json") or {"blocks": []}
    blocks = design.get("blocks", []) if isinstance(design, dict) else []
    subject = str(cur_v.get("subject_template") or "")
    preheader = str(cur_v.get("preheader_template") or "")

    st = copy.deepcopy(state)
    st["version_id"] = cur_v.get("id")
    st["version_no"] = cur_v.get("version_no", 1)
    st["status"] = cur_v.get("status", "DRAFT")
    st["subject"] = subject
    st["preheader"] = preheader
    st["design_json"] = design
    st["selected_block_id"] = blocks[0].get("id") if blocks else None
    st["dirty"] = False
    st["seq"] = max([int(b.get("id", 0) or 0) for b in blocks] + [10])

    return st, (sync_cnt or 0) + 1, subject, preheader


@callback(
    Output("mail-studio-state", "data", allow_duplicate=True),
    Output("mail-studio-sync-trigger", "data", allow_duplicate=True),
    Output("mail-studio-subject-input", "value", allow_duplicate=True),
    Output("mail-studio-preheader-input", "value", allow_duplicate=True),
    Output("mail-studio-badge-status", "children", allow_duplicate=True),
    Output("mail-studio-badge-status", "color", allow_duplicate=True),
    Output("mail-studio-page-select", "value", allow_duplicate=True),
    Input("mail-studio-template-select", "value"),
    State("mail-studio-state", "data"),
    State("mail-studio-sync-trigger", "data"),
    prevent_initial_call=True,
)
def handle_switch_template(
    tmpl_id_str: str | None,
    state: dict[str, Any] | None,
    sync_cnt: int | None,
) -> tuple[Any, int, Any, Any, Any, Any, Any]:
    """Chuyển đổi mẫu email đang chỉnh sửa từ thanh công cụ."""
    if not tmpl_id_str:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate

    tmpl_id = int(tmpl_id_str)
    det_res = get_mail_template_detail(ctx, tmpl_id)
    if not det_res.ok or not isinstance(det_res.data, dict):
        raise PreventUpdate

    detail = det_res.data
    tpl = detail.get("template", {})
    cur_v = detail.get("current_version") or {}
    design = cur_v.get("design_json") or {"blocks": []}
    blocks = design.get("blocks", []) if isinstance(design, dict) else []
    v_no = cur_v.get("version_no", 1)
    status = cur_v.get("status", "DRAFT")
    subject = cur_v.get("subject_template", "")
    preheader = cur_v.get("preheader_template", "")
    menu_code = tpl.get("menu_code", "user")
    event_code = tpl.get("event_code", "GENERAL_EXPORT")
    event_label = tpl.get("event_label") or _resolve_event_label(event_code)

    st = copy.deepcopy(state or {})
    st["template_id"] = tmpl_id
    st["event_code"] = event_code
    st["event_label"] = event_label
    st["menu_code"] = menu_code
    st["version_id"] = cur_v.get("id")
    st["version_no"] = v_no
    st["status"] = status
    st["selected_block_id"] = blocks[0].get("id") if blocks else None
    st["subject"] = subject
    st["preheader"] = preheader
    st["design_json"] = design
    st["dirty"] = False
    st["seq"] = max([int(b.get("id", 0) or 0) for b in blocks] + [10])

    badge_text = _format_status_badge_text(v_no, status, False)
    badge_color = _resolve_status_badge_color(status, False)
    return st, (sync_cnt or 0) + 1, subject, preheader, badge_text, badge_color, menu_code


# --- Drawer Danh mục Mẫu & Quy tắc gắn sự kiện ---


@callback(
    Output("mail-studio-drawer-catalog", "opened"),
    Output("mail-studio-catalog-table-wrap", "children", allow_duplicate=True),
    Output("mail-studio-rules-panel-wrap", "children", allow_duplicate=True),
    Input("mail-studio-btn-open-catalog", "n_clicks"),
    State("mail-studio-catalog-search", "value"),
    State("mail-studio-catalog-event-filter", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_open_catalog_drawer(
    n_clicks: int | None,
    search_val: str | None,
    event_filter: str | None,
    state: dict[str, Any] | None,
) -> tuple[bool, Any, Any]:
    """Mở Drawer Danh mục & Quy tắc và nạp dữ liệu mới nhất."""
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate

    all_res = list_mail_templates(ctx)
    all_tpls = all_res.data if all_res.ok and isinstance(all_res.data, list) else []
    filtered_res = list_mail_templates(ctx, search=search_val or "", event_code=event_filter or "")
    filtered_tpls = filtered_res.data if filtered_res.ok and isinstance(filtered_res.data, list) else []
    bound_map = _safe_list_rule_bindings(ctx, all_tpls)
    cur_tid = (state or {}).get("template_id")

    return (
        True,
        _render_catalog_table(filtered_tpls, bound_map, cur_tid),
        _render_rules_binding_panel(all_tpls, bound_map),
    )


@callback(
    Output("mail-studio-catalog-table-wrap", "children", allow_duplicate=True),
    Input("mail-studio-catalog-search", "value"),
    Input("mail-studio-catalog-event-filter", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_filter_catalog_table(
    search_val: str | None,
    event_filter: str | None,
    state: dict[str, Any] | None,
) -> Any:
    """Lọc danh sách mẫu email theo từ khóa và sự kiện trong Drawer."""
    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate
    all_res = list_mail_templates(ctx)
    all_tpls = all_res.data if all_res.ok and isinstance(all_res.data, list) else []
    filtered_res = list_mail_templates(ctx, search=search_val or "", event_code=event_filter or "")
    filtered_tpls = filtered_res.data if filtered_res.ok and isinstance(filtered_res.data, list) else []
    bound_map = _safe_list_rule_bindings(ctx, all_tpls)
    return _render_catalog_table(filtered_tpls, bound_map, (state or {}).get("template_id"))


@callback(
    Output("mail-studio-template-select", "value", allow_duplicate=True),
    Output("mail-studio-drawer-catalog", "opened", allow_duplicate=True),
    Input({"type": "mail-catalog-open-btn", "id": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_catalog_open_template(n_clicks_list: list[int | None]) -> tuple[Any, bool]:
    """Bấm Mở thiết kế trong Drawer -> chuyển sang mẫu đó và đóng Drawer."""
    if not any(n_clicks_list):
        raise PreventUpdate
    trig = dash.ctx.triggered_id
    if not isinstance(trig, dict) or trig.get("id") is None:
        raise PreventUpdate
    return str(trig["id"]), False


@callback(
    Output("mail-studio-catalog-table-wrap", "children", allow_duplicate=True),
    Output("mail-studio-rules-panel-wrap", "children", allow_duplicate=True),
    Output("mail-studio-template-select", "data", allow_duplicate=True),
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Input({"type": "mail-catalog-toggle-btn", "id": ALL}, "n_clicks"),
    State("mail-studio-catalog-search", "value"),
    State("mail-studio-catalog-event-filter", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_catalog_toggle_active(
    n_clicks_list: list[int | None],
    search_val: str | None,
    event_filter: str | None,
    state: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any]:
    """Bật hoặc tắt trạng thái hoạt động của một mẫu email từ Drawer."""
    if not any(n_clicks_list):
        raise PreventUpdate
    trig = dash.ctx.triggered_id
    if not isinstance(trig, dict) or trig.get("id") is None:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate

    target_id = int(trig["id"])
    all_res = list_mail_templates(ctx)
    all_tpls = all_res.data if all_res.ok and isinstance(all_res.data, list) else []
    cur_item = next((t for t in all_tpls if int(t["id"]) == target_id), None)
    if not cur_item:
        raise PreventUpdate

    next_active = str(cur_item.get("is_active", "Y")).upper() != "Y"
    tog_res = _safe_toggle_template_active(ctx, target_id, next_active)
    if not tog_res.ok:
        return no_update, no_update, no_update, notify_error(tog_res.message or "Không thể đổi trạng thái mẫu.")

    refreshed_all_res = list_mail_templates(ctx)
    refreshed_all = refreshed_all_res.data if refreshed_all_res.ok and isinstance(refreshed_all_res.data, list) else []
    filtered_res = list_mail_templates(ctx, search=search_val or "", event_code=event_filter or "")
    filtered_tpls = filtered_res.data if filtered_res.ok and isinstance(filtered_res.data, list) else []
    bound_map = _safe_list_rule_bindings(ctx, refreshed_all)
    state_label = "Đang bật" if next_active else "Tạm tắt"

    return (
        _render_catalog_table(filtered_tpls, bound_map, (state or {}).get("template_id")),
        _render_rules_binding_panel(refreshed_all, bound_map),
        _build_template_select_data(refreshed_all),
        notify_success(f"Đã chuyển mẫu '{cur_item.get('name')}' sang trạng thái {state_label}."),
    )


@callback(
    Output("mail-studio-rules-panel-wrap", "children", allow_duplicate=True),
    Output("mail-studio-catalog-table-wrap", "children", allow_duplicate=True),
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Input({"type": "mail-rule-save-btn", "event": ALL}, "n_clicks"),
    State({"type": "mail-rule-select", "event": ALL}, "value"),
    State({"type": "mail-rule-select", "event": ALL}, "id"),
    State("mail-studio-catalog-search", "value"),
    State("mail-studio-catalog-event-filter", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_save_rule_binding(
    n_clicks_list: list[int | None],
    select_values: list[str | None],
    select_ids: list[dict[str, str]],
    search_val: str | None,
    event_filter: str | None,
    state: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    """Lưu gắn mẫu ACTIVE cho sự kiện nghiệp vụ (Rule Binding)."""
    if not any(n_clicks_list):
        raise PreventUpdate
    trig = dash.ctx.triggered_id
    if not isinstance(trig, dict) or not trig.get("event"):
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        raise PreventUpdate

    event_code = str(trig["event"])
    selected_tid: int | None = None
    for val, sid in zip(select_values or [], select_ids or [], strict=False):
        if isinstance(sid, dict) and sid.get("event") == event_code:
            selected_tid = int(val) if val and str(val).isdigit() else None
            break

    bind_res = _safe_bind_event_template(ctx, event_code, selected_tid)
    if not bind_res.ok:
        return no_update, no_update, notify_error(bind_res.message or "Lưu quy tắc gắn sự kiện thất bại.")

    all_res = list_mail_templates(ctx)
    all_tpls = all_res.data if all_res.ok and isinstance(all_res.data, list) else []
    filtered_res = list_mail_templates(ctx, search=search_val or "", event_code=event_filter or "")
    filtered_tpls = filtered_res.data if filtered_res.ok and isinstance(filtered_res.data, list) else []
    bound_map = _safe_list_rule_bindings(ctx, all_tpls)

    return (
        _render_rules_binding_panel(all_tpls, bound_map),
        _render_catalog_table(filtered_tpls, bound_map, (state or {}).get("template_id")),
        notify_success(f"Đã cập nhật quy tắc gửi thư cho sự kiện {_resolve_event_label(event_code)}."),
    )


# --- Xuất JSON, Gửi thử, Tạo mẫu mới & DFF Sync ---


@callback(
    Output("mail-studio-download", "data"),
    Input("mail-studio-btn-export-json", "n_clicks"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_export_json(n_clicks: int | None, state: dict[str, Any] | None) -> Any:
    """Tải tệp JSON thiết kế mẫu email về máy."""
    if not state or not n_clicks:
        raise PreventUpdate

    export_payload = {
        "schemaVersion": 2,
        "templateId": state.get("template_id"),
        "eventCode": state.get("event_code"),
        "versionNo": state.get("version_no"),
        "status": state.get("status"),
        "subject": state.get("subject"),
        "preheader": state.get("preheader"),
        "design": state.get("design_json"),
    }
    raw_json = json.dumps(export_payload, indent=2, ensure_ascii=False)
    return dcc.send_string(raw_json, filename=f"mail-template-v{state.get('version_no', 1)}.json")  # type: ignore[attr-defined,no-untyped-call]


@callback(
    Output("mail-studio-modal-test", "opened"),
    Output("mail-studio-test-progress-wrap", "style", allow_duplicate=True),
    Output("mail-studio-test-alert", "children", allow_duplicate=True),
    Output("mail-studio-test-submit", "loading", allow_duplicate=True),
    Output("mail-studio-test-submit", "disabled", allow_duplicate=True),
    Output("mail-studio-test-cancel", "disabled", allow_duplicate=True),
    Input("mail-studio-btn-open-test", "n_clicks"),
    Input("mail-studio-test-cancel", "n_clicks"),
    State("mail-studio-modal-test", "opened"),
    prevent_initial_call=True,
)
def toggle_test_modal(
    n_open: int | None,
    n_cancel: int | None,
    is_open: bool,
) -> tuple[bool, dict[str, str], Any, bool, bool, bool]:
    """Đóng hoặc mở hộp thoại gửi thử email và đặt lại trạng thái tiến trình."""
    next_open = not is_open
    return next_open, {"display": "none"}, None, False, False, False


clientside_callback(
    """
    function(nClicks, curTrigger) {
        if (!nClicks) {
            return window.dash_clientside.no_update;
        }
        const nextTrig = (Number(curTrigger) || 0) + 1;
        return [
            {'display': 'block'},
            null,
            true,
            true,
            true,
            nextTrig
        ];
    }
    """,
    Output("mail-studio-test-progress-wrap", "style", allow_duplicate=True),
    Output("mail-studio-test-alert", "children", allow_duplicate=True),
    Output("mail-studio-test-submit", "loading", allow_duplicate=True),
    Output("mail-studio-test-submit", "disabled", allow_duplicate=True),
    Output("mail-studio-test-cancel", "disabled", allow_duplicate=True),
    Output("mail-studio-test-trigger", "data"),
    Input("mail-studio-test-submit", "n_clicks"),
    State("mail-studio-test-trigger", "data"),
    prevent_initial_call=True,
)


@callback(
    Output("mail-studio-test-alert", "children", allow_duplicate=True),
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Output("mail-studio-test-progress-wrap", "style", allow_duplicate=True),
    Output("mail-studio-test-submit", "loading", allow_duplicate=True),
    Output("mail-studio-test-submit", "disabled", allow_duplicate=True),
    Output("mail-studio-test-cancel", "disabled", allow_duplicate=True),
    Input("mail-studio-test-trigger", "data"),
    State("mail-studio-test-email", "value"),
    State("mail-studio-test-scenario", "value"),
    State("mail-studio-state", "data"),
    prevent_initial_call=True,
)
def handle_test_send(
    trigger_val: int | None,
    recipient: str | None,
    scenario: str | None,
    state: dict[str, Any] | None,
) -> tuple[Any, Any, dict[str, str], bool, bool, bool]:
    """Thực hiện gửi email thử nghiệm an toàn với dữ liệu mẫu và tắt thanh tiến trình khi xong."""
    if not state or not trigger_val:
        raise PreventUpdate

    done_hide = {"display": "none"}
    ctx = get_current_ctx()
    if not ctx:
        return dmc.Alert("Chưa đăng nhập.", color="red"), no_update, done_hide, False, False, False

    tmpl_id = state.get("template_id")
    v_id = state.get("version_id")
    if not tmpl_id or not v_id:
        return dmc.Alert("Chưa có phiên bản để gửi thử.", color="red"), no_update, done_hide, False, False, False

    res = exec_test_send_template(
        ctx,
        template_id=int(tmpl_id),
        version_id=int(v_id),
        recipient_email=recipient,
        scenario=scenario or "success",
    )

    if not res.ok:
        return (
            dmc.Alert(res.message or "Lỗi gửi thử nghiệm.", color="red", variant="light"),
            notify_error(res.message or "Gửi thử nghiệm thất bại."),
            done_hide,
            False,
            False,
            False,
        )

    test_data = res.data if isinstance(res.data, dict) else {}
    msg = f"Đã gửi email thử nghiệm thành công tới {test_data.get('recipient')}."
    return (
        dmc.Alert(msg, color="green", variant="light"),
        notify_success(msg),
        done_hide,
        False,
        False,
        False,
    )


@callback(
    Output("mail-studio-modal-create", "opened"),
    Input("mail-studio-btn-open-create", "n_clicks"),
    Input("mail-studio-new-cancel", "n_clicks"),
    State("mail-studio-modal-create", "opened"),
    prevent_initial_call=True,
)
def toggle_create_modal(n_open: int | None, n_cancel: int | None, is_open: bool) -> bool:
    """Đóng hoặc mở hộp thoại tạo mẫu email mới."""
    return not is_open


@callback(
    Output("mail-studio-new-page", "value"),
    Input("mail-studio-new-event", "value"),
    prevent_initial_call=True,
)
def sync_create_modal_default_page(event_code: str | None) -> Any:
    """Tự động gợi ý phân hệ dữ liệu khớp với sự kiện khi tạo mẫu mới."""
    if not event_code:
        raise PreventUpdate
    for item in _list_all_event_metas():
        if item.code == event_code:
            avail = {p["value"] for p in get_available_pages()}
            return item.menu_code if item.menu_code in avail else "common"
    return no_update


@callback(
    Output("mail-studio-template-select", "data", allow_duplicate=True),
    Output("mail-studio-template-select", "value", allow_duplicate=True),
    Output("mail-studio-modal-create", "opened", allow_duplicate=True),
    Output("mail-studio-notifications", "children", allow_duplicate=True),
    Input("mail-studio-new-submit", "n_clicks"),
    State("mail-studio-new-code", "value"),
    State("mail-studio-new-name", "value"),
    State("mail-studio-new-page", "value"),
    State("mail-studio-new-event", "value"),
    State("mail-studio-new-desc", "value"),
    prevent_initial_call=True,
)
def handle_create_template(
    n_clicks: int | None,
    code: str | None,
    name: str | None,
    page_code: str | None,
    event_code: str | None,
    desc: str | None,
) -> tuple[Any, Any, bool, Any]:
    """Tạo mới một mẫu email và mở ngay trên Studio."""
    if not n_clicks:
        raise PreventUpdate

    ctx = get_current_ctx()
    if not ctx:
        return no_update, no_update, False, notify_error("Chưa đăng nhập.")

    res = create_mail_template(
        ctx,
        code=code or "",
        name=name or "",
        event_code=event_code or "BATCH_RUN_COMPLETED",
        description=desc or "",
        menu_code=page_code or "batch_run",
    )

    if not res.ok:
        return no_update, no_update, True, notify_error(res.message or "Tạo mẫu email thất bại.")

    list_res = list_mail_templates(ctx)
    templates = list_res.data if list_res.ok and isinstance(list_res.data, list) else []
    select_data = _build_template_select_data(templates)

    created_data = res.data if isinstance(res.data, dict) else {}
    new_id = str(created_data.get("template", {}).get("id"))
    return select_data, new_id, False, notify_success(f"Đã tạo thành công mẫu email '{name}'.")


@callback(
    Output("mail-studio-workspace-tabs-list", "children"),
    Output("mail-studio-workspace-tabs-list", "style"),
    Output("mail-studio-dff-panel", "children"),
    Output("mail-studio-workspace-tabs", "value", allow_duplicate=True),
    Output("mail-studio-dff-notif", "sendNotifications", allow_duplicate=True),
    Input("mail-studio-template-select", "value"),
    Input(df_saved_signal_id(MAIL_TPL_FORM_KEY), "data"),
    State("mail-studio-workspace-tabs", "value"),
    prevent_initial_call=True,
)
def cb_sync_mail_dff_tab(
    tmpl_id_str: str | None,
    saved_signal: dict[str, Any] | None,
    current_tab: str | None,
) -> tuple[list[Any], dict[str, str], Any, Any, Any]:
    """Đồng bộ Tab Thông tin mở rộng khi đổi mẫu email hoặc lưu DFF."""
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    trig = dash.ctx.triggered_id
    if trig == df_saved_signal_id(MAIL_TPL_FORM_KEY) and not saved_signal:
        raise PreventUpdate

    tmpl_id = int(tmpl_id_str) if tmpl_id_str and str(tmpl_id_str).isdigit() else None
    tabs_list, tabs_style, panel_ui = render_mail_dff_workspace(ctx, tmpl_id)
    has_ext_tab = len(tabs_list) > 1
    next_tab: Any = "designer" if (current_tab == "ext" and not has_ext_tab) else no_update
    toast_out: Any = (
        [toast_success("Đã lưu thông tin mở rộng mẫu email")]
        if (
            trig == df_saved_signal_id(MAIL_TPL_FORM_KEY)
            and isinstance(saved_signal, dict)
            and saved_signal.get("source") != "draft"
        )
        else no_update
    )
    return tabs_list, tabs_style, panel_ui, next_tab, toast_out


__all__ = [
    "MAIL_TPL_FORM_KEY",
    "MENU_CODE",
    "cb_sync_mail_dff_tab",
    "clone_version",
    "format_kpi_metrics_text",
    "format_kv_items_text",
    "handle_brand_shell_toggle",
    "handle_canvas_bg_change",
    "handle_drag_reorder",
    "handle_property_change",
    "handle_save_draft",
    "handle_switch_template",
    "handle_switch_version",
    "handle_top_bar_changes",
    "handle_validate",
    "insert_token_at_caret",
    "layout",
    "parse_kpi_metrics_text",
    "parse_kv_items_text",
    "render_canvas",
    "render_mail_dff_workspace",
    "sync_chrome_and_outline",
    "sync_properties_panel",
    "update_tokens_container",
]
