"""User Export Service — Dịch vụ xuất file và gửi email danh sách Người dùng.

Bao bọc các hàm engine thuần trong Transaction và Context chuẩn ReconHub.
Ghi nhận đầy đủ Audit Log khi xuất hoặc gửi danh sách tài khoản.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.db.engine import get_recon_engine
from app.engine.mailer import AttachmentSpec, send_smtp_email
from app.engine.user_export import (
    build_users_list_docx,
    build_users_list_excel,
    build_users_list_pdf,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.mail_dispatcher import dispatch_event_mail
from app.services.perm import requires_menu
from app.services.smtp_settings import get_smtp_config_internal
from app.services.user import list_users


def _get_filtered_users_and_info(
    ctx: Ctx,
    q: str | None = None,
    role: str | None = None,
    status_filter: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Lấy danh sách người dùng đã lọc và chuỗi mô tả bộ lọc."""
    active_val: bool | None = None
    if status_filter == "ACTIVE":
        active_val = True
    elif status_filter == "DISABLED":
        active_val = False

    role_val = None if not role or role == "ALL" else role
    res = list_users(ctx, q=q if q else None, role=role_val, active=active_val)
    if not res.ok:
        raise ServiceError(ErrorCode.INTERNAL_ERROR, f"Không tải được danh sách người dùng: {res.message}")

    user_list = res.data or []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if status_filter == "LOCKED":
        user_list = [u for u in user_list if u.locked_until and u.locked_until > now]

    # Convert UserResponse to dict
    items: list[dict[str, Any]] = [u.model_dump() for u in user_list]

    filter_parts: list[str] = []
    if q and q.strip():
        filter_parts.append(f"Tìm kiếm: '{q.strip()}'")
    if role and role != "ALL":
        filter_parts.append(f"Vai trò: {role}")
    if status_filter and status_filter != "ALL":
        filter_parts.append(f"Trạng thái: {status_filter}")

    filters_info = " | ".join(filter_parts)
    return items, filters_info


@service
@requires_menu("user")
def export_users_list_excel(
    ctx: Ctx,
    q: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Kết xuất file Excel (.xlsx) danh sách người dùng."""
    items, filters_info = _get_filtered_users_and_info(ctx, q, role, status)
    content = build_users_list_excel(items, exported_by=ctx.username, filters_info=filters_info)

    # Ghi audit log
    engine = get_recon_engine()
    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=0,
            action="EXPORT_USERS_EXCEL",
            actor=ctx.username,
            new_data={"count": len(items), "filters": filters_info},
        )

    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"danh_sach_nguoi_dung_{now_tag}.xlsx",
        "content": content,
        "mimetype": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "count": len(items),
    }


@service
@requires_menu("user")
def export_users_list_docx(
    ctx: Ctx,
    q: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Kết xuất file Word (.docx) danh sách người dùng."""
    items, filters_info = _get_filtered_users_and_info(ctx, q, role, status)
    content = build_users_list_docx(items, exported_by=ctx.username, filters_info=filters_info)

    engine = get_recon_engine()
    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=0,
            action="EXPORT_USERS_DOCX",
            actor=ctx.username,
            new_data={"count": len(items), "filters": filters_info},
        )

    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"danh_sach_nguoi_dung_{now_tag}.docx",
        "content": content,
        "mimetype": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "count": len(items),
    }


@service
@requires_menu("user")
def export_users_list_pdf(
    ctx: Ctx,
    q: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Kết xuất file PDF (.pdf) danh sách người dùng."""
    items, filters_info = _get_filtered_users_and_info(ctx, q, role, status)
    content = build_users_list_pdf(items, exported_by=ctx.username, filters_info=filters_info)

    engine = get_recon_engine()
    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=0,
            action="EXPORT_USERS_PDF",
            actor=ctx.username,
            new_data={"count": len(items), "filters": filters_info},
        )

    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {
        "filename": f"danh_sach_nguoi_dung_{now_tag}.pdf",
        "content": content,
        "mimetype": "application/pdf",
        "count": len(items),
    }


@service
@requires_menu("user")
def send_users_list_email(
    ctx: Ctx,
    to_emails: list[str],
    format_types: list[str],
    q: str | None = None,
    role: str | None = None,
    status: str | None = None,
    custom_subject: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Gửi email đính kèm danh sách tài khoản người dùng theo các định dạng được chọn."""
    # 1. Validate người nhận
    clean_to_emails = [e.strip() for e in to_emails if e and e.strip() and "@" in e]
    if not clean_to_emails:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Danh sách người nhận không được để trống hoặc không hợp lệ.")

    # 2. Validate định dạng tệp đính kèm
    valid_formats = [f.upper() for f in format_types if f and f.upper() in ("XLSX", "DOCX", "PDF")]
    if not valid_formats:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR, "Vui lòng chọn ít nhất một định dạng tệp đính kèm (XLSX, DOCX, PDF)."
        )

    # 3. Lấy cấu hình SMTP
    smtp_cfg = get_smtp_config_internal()
    if not smtp_cfg.get("host"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Hệ thống chưa được cấu hình máy chủ SMTP. Vui lòng liên hệ Quản trị viên để cấu hình trong trang Cài đặt.",
        )

    # 4. Lấy dữ liệu và tạo attachments
    items, filters_info = _get_filtered_users_and_info(ctx, q, role, status)
    now = datetime.now()
    now_tag = now.strftime("%Y%m%d_%H%M%S")
    now_str = now.strftime("%d/%m/%Y %H:%M")

    attachments: list[AttachmentSpec] = []
    if "XLSX" in valid_formats:
        xlsx_bytes = build_users_list_excel(items, exported_by=ctx.username, filters_info=filters_info)
        attachments.append(
            AttachmentSpec(
                filename=f"danh_sach_nguoi_dung_{now_tag}.xlsx",
                content=xlsx_bytes,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        )
    if "DOCX" in valid_formats:
        docx_bytes = build_users_list_docx(items, exported_by=ctx.username, filters_info=filters_info)
        attachments.append(
            AttachmentSpec(
                filename=f"danh_sach_nguoi_dung_{now_tag}.docx",
                content=docx_bytes,
                mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        )
    if "PDF" in valid_formats:
        pdf_bytes = build_users_list_pdf(items, exported_by=ctx.username, filters_info=filters_info)
        attachments.append(
            AttachmentSpec(
                filename=f"danh_sach_nguoi_dung_{now_tag}.pdf",
                content=pdf_bytes,
                mimetype="application/pdf",
            )
        )

    # 5. Biên dịch và gửi email qua Unified Mail Dispatcher
    sender_name = ctx.full_name or ctx.username
    filenames = [att.filename for att in attachments]
    notes_text = notes.strip() if notes and notes.strip() else ""

    send_res = dispatch_event_mail(
        "USER_LIST_EXPORT",
        recipients=clean_to_emails,
        payload={
            "actor.name": sender_name,
            "actor.username": ctx.username,
            "module_name": "Danh sách người dùng",
            "created_at": now_str,
            "items_count": len(items),
            "notes": notes_text,
            "files_list": filenames,
            "filters_info": filters_info or "Tất cả",
            "links.page": "/users",
            "links.download": "/users",
            "links.login": "/login",
        },
        custom_subject=custom_subject,
        fallback_subject=f"[ReconHub] Danh sách tài khoản người dùng — {now_str}",
        fallback_event_code="GENERAL_EXPORT",
        attachments=attachments,
        smtp_cfg=smtp_cfg,
        send_fn=send_smtp_email,
    )
    if not send_res.get("ok"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Không thể gửi email: {send_res.get('message')}",
        )
    subject = str(send_res.get("subject") or "")

    # Ghi audit log
    engine = get_recon_engine()
    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id=0,
            action="SEND_USERS_LIST_EMAIL",
            actor=ctx.username,
            new_data={
                "recipients": clean_to_emails,
                "formats": valid_formats,
                "count": len(items),
                "subject": subject,
            },
        )

    return {
        "success": True,
        "recipients_count": len(clean_to_emails),
        "attachments_count": len(attachments),
    }
