"""Service for Mail Template Studio V2 (No-Code Email Builder, Rule Binding & Multi-Version Engine).

Cung cấp các API nghiệp vụ:
- Danh sách và chi tiết mẫu email (kèm trạng thái gắn quy tắc sự kiện)
- Quản lý đa phiên bản (Draft, Active, Archived) với EVENT_CODE bất biến
- Quản lý bảng điều phối sự kiện RECON_MAIL_RULE_BINDING
- Kiểm tra tính hợp lệ (Validation) & Kích hoạt phiên bản nguyên tử (Atomic Transaction)
- Gửi thử nghiệm an toàn (Test Send multipart HTML + Plain Text với mock payload)
- Cung cấp mẫu Active cho Unified Mail Dispatcher và các phân hệ nghiệp vụ
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, func, select, update

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.db.engine import get_recon_engine
from app.db.metadata import (
    recon_mail_rule_binding,
    recon_mail_template,
    recon_mail_tpl_version,
    recon_user,
)
from app.engine.mail_event_registry import (
    get_event_definition,
    get_sample_payload,
    list_event_definitions,
)
from app.engine.mail_renderer import (
    RENDERER_VERSION,
    compute_design_hash,
    render_html_email,
    render_plain_text,
    resolve_tokens,
    validate_design,
)
from app.engine.mail_token_inspector import get_mock_payload_for_page
from app.engine.mailer import send_smtp_email
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.perm import is_admin, requires_menu, user_role_codes
from app.services.smtp_settings import get_smtp_config_internal

_DEFAULT_FOOTER_TEXT = "Email tự động từ hệ thống ReconHub. Vui lòng không trả lời trực tiếp thư này."

_FALLBACK_EVENT_LABELS: dict[str, str] = {
    "PASSWORD_RESET": "Đặt lại mật khẩu",
}


def _require_mail_studio_write_role(ctx: Ctx, engine: Any) -> None:
    """Chặn vai trò chỉ xem (VIEWER) thay đổi, kích hoạt mẫu hoặc gắn quy tắc email."""
    if is_admin(ctx, engine=engine):
        return
    roles = {str(r).upper() for r in user_role_codes(ctx, engine=engine)}
    if not (roles - {"VIEWER"}):
        raise ServiceError(ErrorCode.FORBIDDEN, "Vai trò chỉ xem không có quyền chỉnh sửa mẫu email.")


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _format_dt(dt: datetime | None) -> str | None:
    return dt.strftime("%d/%m/%Y %H:%M:%S") if dt else None


def _parse_tpl_ext_attrs(raw_val: Any) -> dict[str, Any]:
    from app.dynamic_form.dff_service import parse_ext_json

    return parse_ext_json(raw_val)


def _resolve_event_label(event_code: str) -> str:
    event = get_event_definition(event_code)
    if event:
        return event.label
    return _FALLBACK_EVENT_LABELS.get(event_code, event_code or "Thông báo")


def _default_subject_for_event(event_code: str) -> str:
    if event_code == "TEMPLATE_LIST_EXPORT":
        return "[ReconHub] Danh sách Template đối soát [{{items_count}} template] — {{created_at}}"
    if event_code == "USER_CREATED":
        return "[ReconHub] Thông tin tài khoản người dùng {{user.username}}"
    if event_code == "PASSWORD_RESET":
        return "[ReconHub] Yêu cầu đặt lại mật khẩu"
    if event_code == "USER_LIST_EXPORT":
        return "[ReconHub] Danh sách tài khoản người dùng — {{created_at}}"
    label = _resolve_event_label(event_code)
    return f"[ReconHub] {label}"


def _make_default_design_for_event(event_code: str) -> dict[str, Any]:
    """Tạo cấu hình Design JSON V2 chuẩn (brandShell + semantic blocks, không nhúng HTML thô)."""
    label = _resolve_event_label(event_code)
    blocks: list[dict[str, Any]]

    if event_code == "BATCH_RUN_COMPLETED":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Xin chào **{{actor.name}}**,\n\n"
                    "Hệ thống ReconHub thông báo phiên chạy bộ đối soát **{{batch.name}}** "
                    "đã hoàn tất xử lý lúc {{created_at}}."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "callout",
                "tone": "warning",
                "title": "Cần kiểm tra trước khi chốt kỳ",
                "text": "Phát hiện **{{summary.failed}}** mẫu đối soát phát sinh lỗi hoặc chênh lệch cần rà soát.",
                "color": "#b54708",
                "bg": "#fff4e5",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "errors",
            },
            {
                "id": 3,
                "type": "kpi",
                "text": "Kết quả tổng hợp",
                "metrics": [
                    {"label": "Tổng số", "value": "{{summary.total}}", "tone": "neutral"},
                    {"label": "Thành công", "value": "{{summary.success}}", "tone": "success"},
                    {"label": "Có lỗi", "value": "{{summary.failed}}", "tone": "danger"},
                ],
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 4,
                "type": "info",
                "text": "Thông tin phiên chạy",
                "items": [
                    {"key": "Kỳ đối soát", "value": "{{batch.period}}"},
                    {"key": "Mã phiên", "value": "{{batch.run_code}}", "mono": True},
                    {"key": "Người thực hiện", "value": "{{actor.name}}"},
                ],
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 5,
                "type": "table",
                "text": "Các template cần kiểm tra",
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "limit": 5,
                "columns": ["name", "status", "detail"],
                "condition": "errors",
            },
            {
                "id": 6,
                "type": "button",
                "text": "Mở kết quả lần chạy bộ",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.result",
                "condition": "always",
            },
        ]
    elif event_code == "USER_CREATED":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Xin chào **{{user.full_name}}**,\n\n"
                    "Tài khoản người dùng của bạn trên hệ thống ReconHub đã được khởi tạo "
                    "bởi Quản trị viên **{{actor.name}}**."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "info",
                "text": "Thông tin tài khoản đăng nhập",
                "items": [
                    {"key": "Tên đăng nhập", "value": "{{user.username}}", "mono": True},
                    {"key": "Họ và tên", "value": "{{user.full_name}}"},
                    {"key": "Vai trò", "value": "{{user.roles}}"},
                    {"key": "Mật khẩu khởi tạo", "value": "{{user.temp_password}}", "mono": True},
                    {"key": "Đổi mật khẩu lần đầu", "value": "{{user.must_change_pw}}"},
                ],
                "color": "#26354a",
                "bg": "#f8fafc",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Đăng nhập ReconHub",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.login",
                "condition": "always",
            },
        ]
    elif event_code == "PASSWORD_RESET":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Xin chào **{{user.full_name}}**,\n\n"
                    "Hệ thống ReconHub nhận được yêu cầu đặt lại mật khẩu cho tài khoản của bạn. "
                    "Vui lòng bấm vào nút bên dưới để thiết lập mật khẩu mới."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "callout",
                "tone": "warning",
                "title": "Lưu ý bảo mật",
                "text": (
                    "Liên kết đặt lại mật khẩu có hiệu lực trong **{{reset_ttl_minutes}}** phút "
                    "và chỉ sử dụng được một lần duy nhất. Nếu bạn không thực hiện yêu cầu này, "
                    "vui lòng bỏ qua email."
                ),
                "color": "#b54708",
                "bg": "#fff4e5",
                "size": 13,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Đặt lại mật khẩu",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.reset",
                "condition": "always",
            },
        ]
    elif event_code == "REPORT_EXPORT_COMPLETED":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Xin chào **{{actor.name}}**,\n\n"
                    "Tệp báo cáo **{{report.name}}** đã được hệ thống kết xuất hoàn tất."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "info",
                "text": "Chi tiết tệp báo cáo",
                "items": [
                    {"key": "Tên báo cáo", "value": "{{report.name}}"},
                    {"key": "Tệp kết xuất", "value": "{{export.filename}}", "mono": True},
                    {"key": "Định dạng", "value": "{{export.format}}", "mono": True},
                    {"key": "Số dòng dữ liệu", "value": "{{export.rows}}"},
                    {"key": "Thời gian kết xuất", "value": "{{created_at}}"},
                ],
                "color": "#26354a",
                "bg": "#f8fafc",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Tải tệp báo cáo về máy",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.download",
                "condition": "always",
            },
        ]
    elif event_code == "TEMPLATE_LIST_EXPORT":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Kính gửi anh/chị,\n\n"
                    "Danh sách gồm **{{items_count}}** mẫu đối soát theo yêu cầu của **{{actor.name}}** "
                    "đã được trích xuất kèm theo thư này."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "info",
                "text": "Thông tin bản kết xuất",
                "items": [
                    {"key": "Người gửi", "value": "{{actor.name}}"},
                    {"key": "Số lượng mẫu", "value": "{{items_count}}"},
                    {"key": "Tệp đính kèm", "value": "{{files_list}}", "mono": True},
                    {"key": "Bộ lọc áp dụng", "value": "{{filters_info}}"},
                    {"key": "Ghi chú", "value": "{{notes}}"},
                ],
                "color": "#26354a",
                "bg": "#f8fafc",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Truy cập Quản lý Template",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.template",
                "condition": "always",
            },
        ]
    elif event_code == "USER_LIST_EXPORT":
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Kính gửi anh/chị,\n\n"
                    "Danh sách gồm **{{items_count}}** tài khoản người dùng theo yêu cầu của **{{actor.name}}** "
                    "đã được kết xuất kèm theo thư này."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "info",
                "text": "Thông tin bản kết xuất",
                "items": [
                    {"key": "Người gửi", "value": "{{actor.name}}"},
                    {"key": "Số lượng tài khoản", "value": "{{items_count}}"},
                    {"key": "Tệp đính kèm", "value": "{{files_list}}", "mono": True},
                    {"key": "Bộ lọc áp dụng", "value": "{{filters_info}}"},
                    {"key": "Ghi chú", "value": "{{notes}}"},
                ],
                "color": "#26354a",
                "bg": "#f8fafc",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Mở trang Người dùng",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.page",
                "condition": "always",
            },
        ]
    else:
        blocks = [
            {
                "id": 1,
                "type": "text",
                "text": (
                    "Kính gửi anh/chị,\n\n"
                    "Dữ liệu phân hệ **{{module_name}}** gồm **{{items_count}}** bản ghi "
                    "theo yêu cầu của **{{actor.name}}** đã được xử lý hoàn tất."
                ),
                "color": "#26354a",
                "bg": "#ffffff",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 2,
                "type": "info",
                "text": "Chi tiết kết xuất",
                "items": [
                    {"key": "Phân hệ", "value": "{{module_name}}"},
                    {"key": "Người thực hiện", "value": "{{actor.name}}"},
                    {"key": "Số lượng bản ghi", "value": "{{items_count}}"},
                    {"key": "Tệp đính kèm", "value": "{{files_list}}", "mono": True},
                    {"key": "Ghi chú", "value": "{{notes}}"},
                ],
                "color": "#26354a",
                "bg": "#f8fafc",
                "size": 14,
                "pad": 16,
                "align": "left",
                "condition": "always",
            },
            {
                "id": 3,
                "type": "button",
                "text": "Mở liên kết kết xuất",
                "color": "#ffffff",
                "bg": "#2563eb",
                "size": 13,
                "pad": 14,
                "align": "center",
                "url": "links.download",
                "condition": "always",
            },
        ]

    return {
        "schemaVersion": 2,
        "brandShell": {
            "enabled": True,
            "subtitle": label,
            "footerText": _DEFAULT_FOOTER_TEXT,
        },
        "canvasSettings": {
            "maxWidth": 600,
            "bgColor": "#f3f5f9",
        },
        "blocks": blocks,
    }


@service
@requires_menu("mail_template_studio")
def list_mail_templates(
    ctx: Ctx,
    search: str = "",
    event_code: str = "",
) -> list[dict[str, Any]]:
    """Lấy danh sách tất cả các email template trong hệ thống kèm thông tin Rule Binding."""
    engine = get_recon_engine()
    t = recon_mail_template
    v = recon_mail_tpl_version
    rb = recon_mail_rule_binding

    with engine.connect() as conn:
        stmt = (
            select(
                t.c.ID,
                t.c.CODE,
                t.c.NAME,
                t.c.DESCRIPTION,
                t.c.MENU_CODE,
                t.c.EVENT_CODE,
                t.c.CURRENT_ACTIVE_VERSION_ID,
                t.c.IS_ACTIVE,
                t.c.EXT_ATTRS,
                t.c.UPDATED_BY,
                t.c.UPDATED_AT,
                v.c.VERSION_NO.label("ACTIVE_VERSION_NO"),
                v.c.STATUS.label("ACTIVE_STATUS"),
            )
            .outerjoin(v, t.c.CURRENT_ACTIVE_VERSION_ID == v.c.ID)
            .order_by(t.c.UPDATED_AT.desc())
        )

        if search:
            kw = f"%{search.strip().lower()}%"
            stmt = stmt.where(
                (func.lower(t.c.NAME).like(kw))
                | (func.lower(t.c.CODE).like(kw))
                | (func.lower(t.c.DESCRIPTION).like(kw))
            )

        if event_code:
            stmt = stmt.where(t.c.EVENT_CODE == event_code)

        rows = conn.execute(stmt).fetchall()

        # Đếm tổng số version của mỗi template (0 N+1)
        v_count_stmt = select(v.c.TEMPLATE_ID, func.count(v.c.ID).label("cnt")).group_by(v.c.TEMPLATE_ID)
        counts = {int(r.TEMPLATE_ID): int(r.cnt) for r in conn.execute(v_count_stmt)}

        # Đọc toàn bộ Rule Binding trong 1 câu SELECT gọn (0 N+1)
        bound_by_tpl: dict[int, list[str]] = {}
        for rb_row in conn.execute(select(rb.c.RULE_ID, rb.c.TEMPLATE_ID)).fetchall():
            bound_by_tpl.setdefault(int(rb_row.TEMPLATE_ID), []).append(str(rb_row.RULE_ID))

    result = []
    for r in rows:
        tpl_id = int(r.ID)
        bound_events = sorted(bound_by_tpl.get(tpl_id, []))
        result.append(
            {
                "id": tpl_id,
                "code": r.CODE,
                "name": r.NAME,
                "description": r.DESCRIPTION,
                "menu_code": r.MENU_CODE,
                "event_code": r.EVENT_CODE,
                "event_label": _resolve_event_label(r.EVENT_CODE),
                "current_active_version_id": r.CURRENT_ACTIVE_VERSION_ID,
                "active_version_no": r.ACTIVE_VERSION_NO,
                "active_status": r.ACTIVE_STATUS or "NO_ACTIVE",
                "is_active": r.IS_ACTIVE,
                "bound_events": bound_events,
                "is_bound_rule": bool(bound_events),
                "ext_attrs": _parse_tpl_ext_attrs(r.EXT_ATTRS),
                "versions_count": counts.get(tpl_id, 0),
                "updated_by": r.UPDATED_BY,
                "updated_at": _format_dt(r.UPDATED_AT),
            }
        )
    return result


def _get_mail_template_detail(
    ctx: Ctx,
    template_id: int,
    version_id: int | None = None,
) -> dict[str, Any]:
    """Lấy chi tiết một template bao gồm danh sách version, rule bindings và dữ liệu của version đang chọn."""
    engine = get_recon_engine()
    t = recon_mail_template
    v = recon_mail_tpl_version
    rb = recon_mail_rule_binding

    with engine.connect() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == template_id)).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        v_rows = conn.execute(
            select(
                v.c.ID,
                v.c.VERSION_NO,
                v.c.STATUS,
                v.c.CREATED_BY,
                v.c.CREATED_AT,
                v.c.ACTIVATED_BY,
                v.c.ACTIVATED_AT,
                v.c.ARCHIVED_AT,
            )
            .where(v.c.TEMPLATE_ID == template_id)
            .order_by(v.c.VERSION_NO.desc())
        ).fetchall()

        bound_events = sorted(
            str(r.RULE_ID)
            for r in conn.execute(select(rb.c.RULE_ID).where(rb.c.TEMPLATE_ID == template_id)).fetchall()
        )

        target_v_id = version_id
        if not target_v_id:
            target_v_id = t_row.CURRENT_ACTIVE_VERSION_ID
            if not target_v_id and v_rows:
                target_v_id = v_rows[0].ID

        cur_v_row = None
        if target_v_id:
            cur_v_row = conn.execute(select(v).where(v.c.ID == target_v_id)).fetchone()

    event = get_event_definition(t_row.EVENT_CODE)

    versions_summary = []
    for vr in v_rows:
        versions_summary.append(
            {
                "id": vr.ID,
                "version_no": vr.VERSION_NO,
                "status": vr.STATUS,
                "created_by": vr.CREATED_BY,
                "created_at": _format_dt(vr.CREATED_AT),
                "activated_by": vr.ACTIVATED_BY,
                "activated_at": _format_dt(vr.ACTIVATED_AT),
                "is_current_active": (vr.ID == t_row.CURRENT_ACTIVE_VERSION_ID),
            }
        )

    current_version_dict = None
    if cur_v_row:
        design = cur_v_row.DESIGN_JSON
        if isinstance(design, str):
            try:
                design = json.loads(design)
            except Exception:
                design = _make_default_design_for_event(t_row.EVENT_CODE)

        val_json = cur_v_row.VALIDATION_JSON
        if isinstance(val_json, str):
            try:
                val_json = json.loads(val_json)
            except Exception:
                val_json = []

        current_version_dict = {
            "id": cur_v_row.ID,
            "template_id": cur_v_row.TEMPLATE_ID,
            "version_no": cur_v_row.VERSION_NO,
            "status": cur_v_row.STATUS,
            "subject_template": cur_v_row.SUBJECT_TEMPLATE,
            "preheader_template": cur_v_row.PREHEADER_TEMPLATE or "",
            "design_json": design,
            "rendered_html": cur_v_row.RENDERED_HTML or "",
            "plain_text": cur_v_row.PLAIN_TEXT or "",
            "design_hash": cur_v_row.DESIGN_HASH,
            "validation_errors": val_json or [],
            "created_by": cur_v_row.CREATED_BY,
            "created_at": _format_dt(cur_v_row.CREATED_AT),
            "activated_by": cur_v_row.ACTIVATED_BY,
            "activated_at": _format_dt(cur_v_row.ACTIVATED_AT),
        }

    return {
        "template": {
            "id": t_row.ID,
            "code": t_row.CODE,
            "name": t_row.NAME,
            "description": t_row.DESCRIPTION or "",
            "menu_code": t_row.MENU_CODE,
            "event_code": t_row.EVENT_CODE,
            "event_label": _resolve_event_label(t_row.EVENT_CODE),
            "current_active_version_id": t_row.CURRENT_ACTIVE_VERSION_ID,
            "is_active": t_row.IS_ACTIVE,
            "bound_events": bound_events,
            "is_bound_rule": bool(bound_events),
            "ext_attrs": _parse_tpl_ext_attrs(getattr(t_row, "EXT_ATTRS", None)),
            "updated_by": t_row.UPDATED_BY,
            "updated_at": _format_dt(t_row.UPDATED_AT),
        },
        "versions": versions_summary,
        "current_version": current_version_dict,
        "event_meta": {
            "code": event.code if event else t_row.EVENT_CODE,
            "label": _resolve_event_label(t_row.EVENT_CODE),
            "description": event.description if event else "",
            "variables": [
                {
                    "key": var.key,
                    "label": var.label,
                    "data_type": var.data_type,
                    "category": var.category,
                    "description": var.description,
                }
                for var in (event.variables if event else [])
            ],
            "scenarios": list(event.scenarios.keys()) if event else ["success"],
        },
    }


@service
@requires_menu("mail_template_studio")
def get_mail_template_detail(
    ctx: Ctx,
    template_id: int,
    version_id: int | None = None,
) -> dict[str, Any]:
    """Lấy chi tiết một template bao gồm danh sách version và dữ liệu của version đang chọn."""
    return _get_mail_template_detail(ctx, template_id, version_id)


@service
@requires_menu("mail_template_studio")
def create_mail_template(
    ctx: Ctx,
    code: str,
    name: str,
    event_code: str,
    description: str = "",
    menu_code: str | None = None,
) -> dict[str, Any]:
    """Tạo mới một template và khởi tạo phiên bản v1 (DRAFT) theo chuẩn thiết kế V2."""
    c = (code or "").strip().upper()
    if not c or not re.match(r"^[A-Z0-9_]{3,64}$", c):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Mã template phải từ 3 đến 64 ký tự chữ hoa, chữ số hoặc gạch dưới (vd: TMPL_DAILY_ALERT).",
        )

    n = (name or "").strip()
    if not n:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Tên mẫu email không được để trống.")

    event = get_event_definition(event_code)
    if not event and event_code not in _FALLBACK_EVENT_LABELS:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Mã sự kiện '{event_code}' không tồn tại trong hệ thống.")

    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    t = recon_mail_template
    v = recon_mail_tpl_version
    now = _now()

    with engine.begin() as conn:
        dup = conn.execute(select(t.c.ID).where(t.c.CODE == c)).scalar_one_or_none()
        if dup:
            raise ServiceError(ErrorCode.TEMPLATE_CODE_EXISTS, f"Mã template '{c}' đã tồn tại trong hệ thống.")

        default_menu = event.menu_code if event else "user"
        target_menu = menu_code.strip() if menu_code and menu_code.strip() else default_menu
        res = conn.execute(
            t.insert().values(
                CODE=c,
                NAME=n,
                DESCRIPTION=description.strip() or None,
                MENU_CODE=target_menu,
                EVENT_CODE=event_code,
                CURRENT_ACTIVE_VERSION_ID=None,
                IS_ACTIVE="Y",
                CREATED_BY=ctx.username,
                CREATED_AT=now,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        template_id = res.lastrowid
        if not template_id:
            template_id = conn.execute(select(t.c.ID).where(t.c.CODE == c)).scalar_one()

        default_design = _make_default_design_for_event(event_code)
        subject = _default_subject_for_event(event_code)
        sample_ctx = get_sample_payload(event_code, "success")
        rendered_html = render_html_email(default_design, sample_ctx)
        plain_text = render_plain_text(default_design, sample_ctx)
        d_hash = compute_design_hash(default_design)

        v_res = conn.execute(
            v.insert().values(
                TEMPLATE_ID=template_id,
                VERSION_NO=1,
                STATUS="DRAFT",
                EVENT_SCHEMA_VERSION=int(default_design.get("schemaVersion", 2)),
                SUBJECT_TEMPLATE=subject,
                PREHEADER_TEMPLATE="",
                DESIGN_JSON=json.dumps(default_design, ensure_ascii=False),
                RENDERED_HTML=rendered_html,
                PLAIN_TEXT=plain_text,
                DESIGN_HASH=d_hash,
                RENDERER_VERSION=RENDERER_VERSION,
                VALIDATION_JSON="[]",
                CREATED_BY=ctx.username,
                CREATED_AT=now,
            )
        )
        version_id = v_res.lastrowid
        if not version_id:
            version_id = conn.execute(
                select(v.c.ID).where(v.c.TEMPLATE_ID == template_id, v.c.VERSION_NO == 1)
            ).scalar_one()

        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=c,
            action="CREATE_MAIL_TEMPLATE",
            actor=ctx.username,
            new_data={"template_id": template_id, "name": n, "event_code": event_code},
        )

    return _get_mail_template_detail(ctx, int(template_id), int(version_id))


@service
@requires_menu("mail_template_studio")
def save_draft_version(
    ctx: Ctx,
    template_id: int,
    version_id: int | None,
    subject: str,
    preheader: str,
    design_json: dict[str, Any],
    page_code: str | None = None,
    ext_attrs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Lưu bản nháp thiết kế (kèm EXT_ATTRS trên template master nếu được truyền vào).

    - Nếu version đang chọn là ACTIVE: tự động nhân bản thành DRAFT v(N+1).
    - Nếu version đang chọn là DRAFT: ghi đè cập nhật trực tiếp.
    - Khóa bất biến EVENT_CODE và MENU_CODE của template đã tồn tại (tham số page_code chỉ giữ
      tương thích chữ ký cho caller cũ, tuyệt đối không ghi đè sự kiện của mẫu).
    """
    _ = page_code
    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    t = recon_mail_template
    v = recon_mail_tpl_version
    now = _now()

    subj = (subject or "").strip()
    pre = (preheader or "").strip()

    with engine.begin() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == template_id)).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        event_code = t_row.EVENT_CODE
        menu_code = t_row.MENU_CODE

        merged_ext: dict[str, Any] | None = None
        if ext_attrs is not None:
            from app.dynamic_form.dff_service import (
                parse_ext_json,
                validate_and_coerce_ext_payload,
            )

            core_ctx = {
                "CODE": t_row.CODE,
                "NAME": t_row.NAME,
                "MENU_CODE": menu_code,
                "EVENT_CODE": event_code,
                "IS_ACTIVE": t_row.IS_ACTIVE,
                "DESCRIPTION": t_row.DESCRIPTION or "",
            }
            ok_ext, coerced_ext, ext_errors, _ext_ver = validate_and_coerce_ext_payload(
                ctx,
                "MAIL_TEMPLATE",
                ext_attrs,
                core_context=core_ctx,
                existing_ext=parse_ext_json(getattr(t_row, "EXT_ATTRS", None)),
                mode="edit",
            )
            if not ok_ext:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Dữ liệu mở rộng chưa hợp lệ. Vui lòng kiểm tra lại.",
                    details={"field_errors": ext_errors},
                )
            merged_ext = coerced_ext

        val_errors = validate_design(design_json, event_code, subject=subj, name=t_row.NAME, menu_code=menu_code)
        val_json = json.dumps(val_errors, ensure_ascii=False)

        sample_ctx = get_sample_payload(event_code, "success")
        rendered_html = render_html_email(design_json, sample_ctx, preheader=pre)
        plain_text = render_plain_text(design_json, sample_ctx)
        d_hash = compute_design_hash(design_json)
        schema_ver = int(design_json.get("schemaVersion", 2)) if isinstance(design_json, dict) else 2

        target_v = None
        if version_id:
            target_v = conn.execute(select(v).where(v.c.ID == version_id, v.c.TEMPLATE_ID == template_id)).fetchone()

        if target_v and target_v.STATUS == "DRAFT":
            conn.execute(
                update(v)
                .where(v.c.ID == version_id)
                .values(
                    EVENT_SCHEMA_VERSION=schema_ver,
                    SUBJECT_TEMPLATE=subj,
                    PREHEADER_TEMPLATE=pre or None,
                    DESIGN_JSON=json.dumps(design_json, ensure_ascii=False),
                    RENDERED_HTML=rendered_html,
                    PLAIN_TEXT=plain_text,
                    DESIGN_HASH=d_hash,
                    RENDERER_VERSION=RENDERER_VERSION,
                    VALIDATION_JSON=val_json,
                )
            )
            saved_version_id = int(version_id)  # type: ignore[arg-type]
            action_name = "SAVE_MAIL_TEMPLATE_DRAFT"
        else:
            max_v = conn.execute(
                select(func.coalesce(func.max(v.c.VERSION_NO), 0)).where(v.c.TEMPLATE_ID == template_id)
            ).scalar_one()
            new_v_no = int(max_v) + 1

            ins_res = conn.execute(
                v.insert().values(
                    TEMPLATE_ID=template_id,
                    VERSION_NO=new_v_no,
                    STATUS="DRAFT",
                    EVENT_SCHEMA_VERSION=schema_ver,
                    SUBJECT_TEMPLATE=subj,
                    PREHEADER_TEMPLATE=pre or None,
                    DESIGN_JSON=json.dumps(design_json, ensure_ascii=False),
                    RENDERED_HTML=rendered_html,
                    PLAIN_TEXT=plain_text,
                    DESIGN_HASH=d_hash,
                    RENDERER_VERSION=RENDERER_VERSION,
                    VALIDATION_JSON=val_json,
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                )
            )
            raw_new_id = ins_res.lastrowid
            if not raw_new_id:
                raw_new_id = conn.execute(
                    select(v.c.ID).where(v.c.TEMPLATE_ID == template_id, v.c.VERSION_NO == new_v_no)
                ).scalar_one()
            saved_version_id = int(raw_new_id)
            action_name = "CLONE_MAIL_TEMPLATE_VERSION"

        master_upd: dict[str, Any] = {"UPDATED_BY": ctx.username, "UPDATED_AT": now}
        if merged_ext is not None:
            master_upd["EXT_ATTRS"] = json.dumps(merged_ext, ensure_ascii=False)
        conn.execute(update(t).where(t.c.ID == template_id).values(**master_upd))

        audit_new_data: dict[str, Any] = {
            "template_id": template_id,
            "version_id": saved_version_id,
            "validation_errors_count": len(val_errors),
        }
        if merged_ext is not None:
            audit_new_data["ext_attrs"] = merged_ext

        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=t_row.CODE,
            action=action_name,
            actor=ctx.username,
            new_data=audit_new_data,
        )

    return _get_mail_template_detail(ctx, template_id, saved_version_id)


@service
@requires_menu("mail_template_studio")
def activate_version(
    ctx: Ctx,
    template_id: int,
    version_id: int,
) -> dict[str, Any]:
    """Kích hoạt một phiên bản làm ACTIVE trong 1 Transaction SQLAlchemy duy nhất.

    - Kiểm tra validation: chỉ cho phép kích hoạt khi không có lỗi.
    - Chuyển version ACTIVE hiện tại sang ARCHIVED.
    - Đặt version này thành ACTIVE và cập nhật CURRENT_ACTIVE_VERSION_ID trên template master.
    - Tự động gắn RECON_MAIL_RULE_BINDING nếu sự kiện chưa được gắn mẫu nào trước đó.
    - Ghi audit log.
    """
    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    t = recon_mail_template
    v = recon_mail_tpl_version
    rb = recon_mail_rule_binding
    now = _now()

    with engine.begin() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == template_id)).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        v_row = conn.execute(select(v).where(v.c.ID == version_id, v.c.TEMPLATE_ID == template_id)).fetchone()
        if not v_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy phiên bản có ID {version_id}.")

        design = v_row.DESIGN_JSON
        if isinstance(design, str):
            design = json.loads(design)

        errors = validate_design(
            design,
            t_row.EVENT_CODE,
            subject=v_row.SUBJECT_TEMPLATE,
            name=t_row.NAME,
            menu_code=t_row.MENU_CODE,
        )
        if errors:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Chưa thể kích hoạt mẫu do còn {len(errors)} lỗi: " + "; ".join(errors),
            )

        # 1. Archive version ACTIVE hiện tại của template (nếu có)
        conn.execute(
            update(v)
            .where(
                v.c.TEMPLATE_ID == template_id,
                v.c.STATUS == "ACTIVE",
                v.c.ID != version_id,
            )
            .values(STATUS="ARCHIVED", ARCHIVED_AT=now)
        )

        # 2. Đặt version mục tiêu thành ACTIVE
        conn.execute(
            update(v)
            .where(v.c.ID == version_id)
            .values(
                STATUS="ACTIVE",
                ACTIVATED_BY=ctx.username,
                ACTIVATED_AT=now,
                VALIDATION_JSON="[]",
            )
        )

        # 3. Cập nhật master template trỏ tới version mới
        conn.execute(
            update(t)
            .where(t.c.ID == template_id)
            .values(
                CURRENT_ACTIVE_VERSION_ID=version_id,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
            )
        )

        # 4. Tự động gắn Rule Binding nếu sự kiện chưa có binding nào
        existing_binding = conn.execute(
            select(rb.c.TEMPLATE_ID).where(rb.c.RULE_ID == t_row.EVENT_CODE)
        ).scalar_one_or_none()
        auto_bound = False
        if existing_binding is None:
            conn.execute(
                rb.insert().values(
                    RULE_ID=t_row.EVENT_CODE,
                    TEMPLATE_ID=template_id,
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                )
            )
            auto_bound = True

        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=t_row.CODE,
            action="ACTIVATE_MAIL_TEMPLATE_VERSION",
            actor=ctx.username,
            new_data={
                "template_id": template_id,
                "version_id": version_id,
                "version_no": v_row.VERSION_NO,
                "auto_bound_rule": t_row.EVENT_CODE if auto_bound else None,
            },
        )

    return _get_mail_template_detail(ctx, template_id, version_id)


@service
@requires_menu("mail_template_studio")
def clone_version(
    ctx: Ctx,
    template_id: int,
    source_version_id: int,
) -> dict[str, Any]:
    """Nhân bản một version sẵn có thành version DRAFT mới."""
    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    t = recon_mail_template
    v = recon_mail_tpl_version
    now = _now()

    with engine.begin() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == template_id)).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        src = conn.execute(select(v).where(v.c.ID == source_version_id, v.c.TEMPLATE_ID == template_id)).fetchone()
        if not src:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy version nguồn có ID {source_version_id}.")

        max_v = conn.execute(
            select(func.coalesce(func.max(v.c.VERSION_NO), 0)).where(v.c.TEMPLATE_ID == template_id)
        ).scalar_one()
        new_v_no = int(max_v) + 1

        ins_res = conn.execute(
            v.insert().values(
                TEMPLATE_ID=template_id,
                VERSION_NO=new_v_no,
                STATUS="DRAFT",
                EVENT_SCHEMA_VERSION=src.EVENT_SCHEMA_VERSION,
                SUBJECT_TEMPLATE=src.SUBJECT_TEMPLATE,
                PREHEADER_TEMPLATE=src.PREHEADER_TEMPLATE,
                DESIGN_JSON=src.DESIGN_JSON,
                RENDERED_HTML=src.RENDERED_HTML,
                PLAIN_TEXT=src.PLAIN_TEXT,
                DESIGN_HASH=src.DESIGN_HASH,
                RENDERER_VERSION=src.RENDERER_VERSION,
                VALIDATION_JSON=src.VALIDATION_JSON,
                CREATED_BY=ctx.username,
                CREATED_AT=now,
            )
        )
        new_id = ins_res.lastrowid
        if not new_id:
            new_id = conn.execute(
                select(v.c.ID).where(v.c.TEMPLATE_ID == template_id, v.c.VERSION_NO == new_v_no)
            ).scalar_one()

        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=t_row.CODE,
            action="CLONE_MAIL_TEMPLATE_VERSION",
            actor=ctx.username,
            new_data={
                "template_id": template_id,
                "source_version_id": source_version_id,
                "new_version_id": new_id,
                "new_version_no": new_v_no,
            },
        )

    return _get_mail_template_detail(ctx, template_id, int(new_id))


@service
@requires_menu("mail_template_studio")
def list_rule_bindings(ctx: Ctx) -> list[dict[str, Any]]:
    """Danh sách toàn bộ sự kiện hệ thống kèm trạng thái gắn quy tắc mẫu gửi thư hiện hành."""
    _ = ctx
    engine = get_recon_engine()
    rb = recon_mail_rule_binding
    t = recon_mail_template
    v = recon_mail_tpl_version

    with engine.connect() as conn:
        rb_rows = conn.execute(
            select(
                rb.c.RULE_ID,
                t.c.ID.label("TEMPLATE_ID"),
                t.c.CODE,
                t.c.NAME,
                t.c.IS_ACTIVE,
                v.c.VERSION_NO,
                v.c.STATUS,
            )
            .join(t, rb.c.TEMPLATE_ID == t.c.ID)
            .outerjoin(v, t.c.CURRENT_ACTIVE_VERSION_ID == v.c.ID)
        ).fetchall()

        active_tpl_rows = conn.execute(
            select(
                t.c.ID.label("TEMPLATE_ID"),
                t.c.CODE,
                t.c.NAME,
                t.c.EVENT_CODE,
                v.c.VERSION_NO,
            )
            .join(v, t.c.CURRENT_ACTIVE_VERSION_ID == v.c.ID)
            .where(t.c.IS_ACTIVE == "Y", v.c.STATUS == "ACTIVE")
            .order_by(t.c.UPDATED_AT.desc(), t.c.ID.desc())
        ).fetchall()

    valid_binding_by_rule: dict[str, Any] = {}
    for rb_row in rb_rows:
        if rb_row.IS_ACTIVE == "Y" and rb_row.STATUS == "ACTIVE":
            valid_binding_by_rule[str(rb_row.RULE_ID)] = rb_row

    fallback_by_event: dict[str, Any] = {}
    for act_row in active_tpl_rows:
        fallback_by_event.setdefault(str(act_row.EVENT_CODE), act_row)

    out: list[dict[str, Any]] = []
    for ev in list_event_definitions():
        bound = valid_binding_by_rule.get(ev.code)
        if bound is not None:
            out.append(
                {
                    "event_code": ev.code,
                    "event_label": ev.label,
                    "menu_code": ev.menu_code,
                    "bound_template_id": int(bound.TEMPLATE_ID),
                    "bound_template_code": str(bound.CODE),
                    "bound_template_name": str(bound.NAME),
                    "active_version_no": int(bound.VERSION_NO),
                    "resolution_mode": "RULE_BINDING",
                }
            )
        elif ev.code in fallback_by_event:
            fb = fallback_by_event[ev.code]
            out.append(
                {
                    "event_code": ev.code,
                    "event_label": ev.label,
                    "menu_code": ev.menu_code,
                    "bound_template_id": int(fb.TEMPLATE_ID),
                    "bound_template_code": str(fb.CODE),
                    "bound_template_name": str(fb.NAME),
                    "active_version_no": int(fb.VERSION_NO),
                    "resolution_mode": "EVENT_FALLBACK",
                }
            )
        else:
            out.append(
                {
                    "event_code": ev.code,
                    "event_label": ev.label,
                    "menu_code": ev.menu_code,
                    "bound_template_id": None,
                    "bound_template_code": None,
                    "bound_template_name": None,
                    "active_version_no": None,
                    "resolution_mode": "SYSTEM_DEFAULT",
                }
            )
    return out


@service
@requires_menu("mail_template_studio")
def bind_event_template(
    ctx: Ctx,
    event_code: str,
    template_id: int | None,
) -> dict[str, Any]:
    """Gắn hoặc gỡ quy tắc ánh xạ từ sự kiện nghiệp vụ sang một mẫu email đã Kích hoạt."""
    ev_code = (event_code or "").strip().upper()
    event = get_event_definition(ev_code)
    if not event and ev_code not in _FALLBACK_EVENT_LABELS:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Mã sự kiện '{event_code}' không tồn tại trong hệ thống.")

    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    rb = recon_mail_rule_binding
    t = recon_mail_template
    v = recon_mail_tpl_version
    now = _now()

    with engine.begin() as conn:
        old_row = conn.execute(select(rb).where(rb.c.RULE_ID == ev_code)).fetchone()
        old_tpl_id = int(old_row.TEMPLATE_ID) if old_row is not None else None

        if template_id is None:
            conn.execute(delete(rb).where(rb.c.RULE_ID == ev_code))
            write_audit_log(
                conn=conn,
                entity="RECON_MAIL_RULE_BINDING",
                entity_id=ev_code,
                action="UNBIND_MAIL_RULE",
                actor=ctx.username,
                old_data={"template_id": old_tpl_id} if old_tpl_id is not None else None,
                new_data={"event_code": ev_code, "template_id": None},
            )
            return {
                "event_code": ev_code,
                "bound_template_id": None,
                "bound_template_code": None,
                "bound_template_name": None,
                "active_version_no": None,
                "resolution_mode": "SYSTEM_DEFAULT",
            }

        t_row = conn.execute(select(t).where(t.c.ID == int(template_id))).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        if t_row.IS_ACTIVE != "Y":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Chỉ có thể gắn quy tắc gửi cho mẫu đang ở trạng thái hoạt động.",
            )

        active_ver = None
        if t_row.CURRENT_ACTIVE_VERSION_ID:
            active_ver = conn.execute(
                select(v.c.ID, v.c.VERSION_NO, v.c.STATUS).where(
                    v.c.ID == t_row.CURRENT_ACTIVE_VERSION_ID,
                    v.c.STATUS == "ACTIVE",
                )
            ).fetchone()
        if not active_ver:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                "Chỉ có thể gắn quy tắc gửi cho mẫu đã có phiên bản Kích hoạt (ACTIVE).",
            )

        if old_row is not None:
            conn.execute(
                update(rb)
                .where(rb.c.RULE_ID == ev_code)
                .values(
                    TEMPLATE_ID=int(t_row.ID),
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                )
            )
        else:
            conn.execute(
                rb.insert().values(
                    RULE_ID=ev_code,
                    TEMPLATE_ID=int(t_row.ID),
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                )
            )

        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_RULE_BINDING",
            entity_id=ev_code,
            action="BIND_MAIL_RULE",
            actor=ctx.username,
            old_data={"template_id": old_tpl_id} if old_tpl_id is not None else None,
            new_data={
                "event_code": ev_code,
                "template_id": int(t_row.ID),
                "template_code": t_row.CODE,
                "active_version_no": int(active_ver.VERSION_NO),
            },
        )

    return {
        "event_code": ev_code,
        "bound_template_id": int(t_row.ID),
        "bound_template_code": str(t_row.CODE),
        "bound_template_name": str(t_row.NAME),
        "active_version_no": int(active_ver.VERSION_NO),
        "resolution_mode": "RULE_BINDING",
    }


@service
@requires_menu("mail_template_studio")
def toggle_mail_template_active(
    ctx: Ctx,
    template_id: int,
    is_active: bool,
) -> dict[str, Any]:
    """Bật/tắt trạng thái hoạt động (IS_ACTIVE = 'Y' / 'N') của mẫu email."""
    engine = get_recon_engine()
    _require_mail_studio_write_role(ctx, engine)
    t = recon_mail_template
    now = _now()
    new_flag = "Y" if is_active else "N"

    with engine.begin() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == int(template_id))).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        conn.execute(
            update(t)
            .where(t.c.ID == int(template_id))
            .values(
                IS_ACTIVE=new_flag,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
            )
        )
        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=t_row.CODE,
            action="TOGGLE_MAIL_TEMPLATE_ACTIVE",
            actor=ctx.username,
            old_data={"is_active": t_row.IS_ACTIVE},
            new_data={"template_id": int(template_id), "is_active": new_flag},
        )

    detail = _get_mail_template_detail(ctx, int(template_id))
    detail["id"] = int(template_id)
    detail["is_active"] = new_flag
    return detail


@service
@requires_menu("mail_template_studio")
def test_send_template(
    ctx: Ctx,
    template_id: int,
    version_id: int,
    recipient_email: str | None = None,
    scenario: str = "success",
) -> dict[str, Any]:
    """Gửi email thử nghiệm sử dụng dữ liệu mẫu (mock scenario payload).

    - Địa chỉ nhận: Người thiết kế hoặc người nhận do Admin chỉ định.
    - Tiêu đề gắn tiền tố: [TEST]
    - Gửi đủ multipart HTML + Plain Text.
    """
    engine = get_recon_engine()
    t = recon_mail_template
    v = recon_mail_tpl_version

    with engine.connect() as conn:
        t_row = conn.execute(select(t).where(t.c.ID == template_id)).fetchone()
        if not t_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy template có ID {template_id}.")

        v_row = conn.execute(select(v).where(v.c.ID == version_id, v.c.TEMPLATE_ID == template_id)).fetchone()
        if not v_row:
            raise ServiceError(ErrorCode.NOT_FOUND, f"Không tìm thấy phiên bản có ID {version_id}.")

        user_email = None
        u_row = conn.execute(select(recon_user.c.EMAIL).where(recon_user.c.USERNAME == ctx.username)).fetchone()
        if u_row and u_row.EMAIL:
            user_email = u_row.EMAIL

    target_email = (recipient_email or "").strip()
    if not target_email or not is_admin(ctx, engine):
        target_email = user_email or "designer@reconhub.local"

    if "@" not in target_email or "." not in target_email:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Địa chỉ email nhận thử nghiệm '{target_email}' không hợp lệ.",
        )

    design = v_row.DESIGN_JSON
    if isinstance(design, str):
        design = json.loads(design)

    errors = validate_design(
        design,
        t_row.EVENT_CODE,
        subject=v_row.SUBJECT_TEMPLATE,
        name=t_row.NAME,
        menu_code=t_row.MENU_CODE,
    )
    if errors:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Cần khắc phục các lỗi sau trước khi gửi thử: " + "; ".join(errors),
        )

    mock_payload = get_sample_payload(t_row.EVENT_CODE, scenario)
    page_mock = get_mock_payload_for_page(t_row.MENU_CODE or "user", scenario)
    merged_payload = {**page_mock, **mock_payload}

    from app.services.smtp_settings import build_app_url

    for l_key in list(merged_payload.keys()):
        if (
            l_key.startswith("links.")
            and isinstance(merged_payload[l_key], str)
            and merged_payload[l_key].startswith("/")
        ):
            merged_payload[l_key] = build_app_url(merged_payload[l_key])

    resolved_subject = resolve_tokens(v_row.SUBJECT_TEMPLATE, merged_payload, escape_html=False)
    test_subject = f"[TEST] {resolved_subject}"

    body_html = render_html_email(design, merged_payload, preheader=v_row.PREHEADER_TEMPLATE or "")
    plain_text = render_plain_text(design, merged_payload)

    smtp_cfg = get_smtp_config_internal()
    if not smtp_cfg.get("host"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Chưa cấu hình máy chủ SMTP trong hệ thống. Vui lòng vào Cài đặt hệ thống > Máy chủ Email (SMTP) để cấu hình.",
        )

    sender_name = smtp_cfg.get("from_name") or "ReconHub Studio"
    sender_email = smtp_cfg.get("from_email") or smtp_cfg.get("username") or "no-reply@reconhub.local"
    from_full = f"{sender_name} <{sender_email}>"

    res = send_smtp_email(
        host=smtp_cfg["host"],
        port=smtp_cfg["port"],
        security=smtp_cfg["security"],
        username=smtp_cfg["username"],
        password=smtp_cfg["password"],
        from_addr=from_full,
        to_addrs=[target_email],
        subject=test_subject,
        body_html=body_html,
        body_text=plain_text,
        timeout=10,
    )

    if not res.get("ok"):
        err_detail = res.get("message") or res.get("error") or "Lỗi kết nối SMTP"
        raise ServiceError(
            ErrorCode.INTERNAL_ERROR,
            f"Không thể gửi email thử nghiệm: {err_detail}",
        )

    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="RECON_MAIL_TEMPLATE",
            entity_id=t_row.CODE,
            action="TEST_SEND_MAIL_TEMPLATE",
            actor=ctx.username,
            new_data={
                "template_id": template_id,
                "version_id": version_id,
                "recipient": target_email,
                "scenario": scenario,
            },
        )

    return {
        "ok": True,
        "recipient": target_email,
        "subject": test_subject,
        "message": f"Đã gửi email thử nghiệm thành công tới {target_email}.",
    }


def _row_to_active_template_dict(row: Any, *, resolution_mode: str) -> dict[str, Any]:
    design = row.DESIGN_JSON
    if isinstance(design, str):
        design = json.loads(design)
    return {
        "template_id": row.TEMPLATE_ID,
        "code": row.CODE,
        "name": row.NAME,
        "event_code": row.EVENT_CODE,
        "version_id": row.VERSION_ID,
        "version_no": row.VERSION_NO,
        "subject_template": row.SUBJECT_TEMPLATE,
        "preheader_template": row.PREHEADER_TEMPLATE or "",
        "design_json": design,
        "rendered_html": row.RENDERED_HTML or "",
        "is_fallback": False,
        "resolution_mode": resolution_mode,
    }


def get_active_template_for_event(
    event_code: str,
    include_fallback: bool = True,
) -> dict[str, Any] | None:
    """Đọc template ACTIVE cho sự kiện theo thứ tự ưu tiên:
    1. RECON_MAIL_RULE_BINDING (RULE_ID == event_code) -> RECON_MAIL_TEMPLATE (IS_ACTIVE='Y') -> VERSION (STATUS='ACTIVE')
    2. RECON_MAIL_TEMPLATE (EVENT_CODE == event_code, IS_ACTIVE='Y') -> VERSION (STATUS='ACTIVE') mới nhất
    3. Nếu không có trong DB: trả None (nếu include_fallback=False) hoặc mẫu V2 mặc định kèm is_fallback=True.
    """
    engine = get_recon_engine()
    rb = recon_mail_rule_binding
    t = recon_mail_template
    v = recon_mail_tpl_version

    cols = (
        t.c.ID.label("TEMPLATE_ID"),
        t.c.CODE,
        t.c.NAME,
        t.c.EVENT_CODE,
        v.c.ID.label("VERSION_ID"),
        v.c.VERSION_NO,
        v.c.SUBJECT_TEMPLATE,
        v.c.PREHEADER_TEMPLATE,
        v.c.DESIGN_JSON,
        v.c.RENDERED_HTML,
    )

    try:
        with engine.connect() as conn:
            # Ưu tiên 1: Tìm qua RECON_MAIL_RULE_BINDING
            rb_stmt = (
                select(*cols)
                .select_from(
                    rb.join(t, rb.c.TEMPLATE_ID == t.c.ID).join(v, t.c.CURRENT_ACTIVE_VERSION_ID == v.c.ID)
                )
                .where(rb.c.RULE_ID == event_code, t.c.IS_ACTIVE == "Y", v.c.STATUS == "ACTIVE")
                .limit(1)
            )
            rb_row = conn.execute(rb_stmt).fetchone()
            if rb_row:
                return _row_to_active_template_dict(rb_row, resolution_mode="RULE_BINDING")

            # Ưu tiên 2: Tìm mẫu ACTIVE trực tiếp theo EVENT_CODE
            ev_stmt = (
                select(*cols)
                .select_from(t.join(v, t.c.CURRENT_ACTIVE_VERSION_ID == v.c.ID))
                .where(t.c.EVENT_CODE == event_code, t.c.IS_ACTIVE == "Y", v.c.STATUS == "ACTIVE")
                .order_by(t.c.UPDATED_AT.desc(), t.c.ID.desc())
                .limit(1)
            )
            ev_row = conn.execute(ev_stmt).fetchone()
            if ev_row:
                return _row_to_active_template_dict(ev_row, resolution_mode="EVENT_FALLBACK")
    except Exception:
        pass

    if not include_fallback:
        return None

    default_design = _make_default_design_for_event(event_code)
    label = _resolve_event_label(event_code)
    return {
        "template_id": None,
        "code": f"TMPL_{event_code}_FALLBACK",
        "name": f"Mẫu dự phòng {label}",
        "event_code": event_code,
        "version_id": None,
        "version_no": 1,
        "subject_template": _default_subject_for_event(event_code),
        "preheader_template": "",
        "design_json": default_design,
        "rendered_html": "",
        "is_fallback": True,
        "resolution_mode": "SYSTEM_DEFAULT",
    }
