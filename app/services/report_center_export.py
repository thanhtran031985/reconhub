"""Export danh sách Model Center / Report Studio Center (task 110).

Mirror mẫu app/services/template_export_import.py: export Excel/Word/PDF
+ gửi email đính kèm, lọc lại ở server theo bộ lọc hiện tại (đồng bộ từ
Tabulator qua hidden input). Builders ở app/engine/report_center_export.py.

Lưu ý layering: hàm lọc + chuẩn hóa dòng được viết lại gọn ở đây thay vì
import từ page (page import service cho callback export — import ngược
sẽ tạo chu trình). Logic giữ đồng nhất với filter_models /
models_to_grid_rows ở app/ui/pages/report_models.py và filter_studio_reports /
studio_reports_to_grid_rows ở app/ui/pages/report_studio_center.py.
"""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Callable

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.db.engine import get_recon_engine
from app.engine.email_template import render_email_body, render_email_subject
from app.engine.mail_renderer import render_html_email, resolve_tokens
from app.engine.mailer import AttachmentSpec, send_smtp_email
from app.engine.report_center_export import (
    build_models_list_docx,
    build_models_list_excel,
    build_models_list_pdf,
    build_reports_list_docx,
    build_reports_list_excel,
    build_reports_list_pdf,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.services import service
from app.services.email_template import get_email_template_internal
from app.services.mail_template_studio import get_active_template_for_event
from app.services.perm import requires_menu
from app.services.report_studio import list_studio_reports
from app.services.semantic_model import list_models
from app.services.smtp_settings import build_app_url, get_smtp_config_internal

_MODEL_STATUS_LABELS: dict[str, str] = {
    "DRAFT": "Bản nháp",
    "VALIDATED": "Đã kiểm tra",
    "ACTIVE": "Đang phát hành",
    "ARCHIVED": "Đã lưu trữ",
}

_REPORT_STATUS_LABELS: dict[str, str] = {
    "DRAFT": "Bản nháp",
    "DRY_RUN_OK": "Đã kiểm tra",
    "ACTIVE": "Đang phát hành",
    "ARCHIVED": "Đã lưu trữ",
}


def _fmt_dt(val: Any) -> str:
    if not val:
        return "—"
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y %H:%M")
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", ""))
        return dt.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return str(val)


def _model_to_export_row(m: dict[str, Any]) -> dict[str, Any]:
    ds = m.get("data_source") or {}
    ds_name = str(ds.get("name") or f"DS #{m.get('data_source_id')}")
    ds_env = str(ds.get("env") or "")
    ds_label = f"{ds_name} ({ds_env})" if ds_env else ds_name
    fact_c = int(m.get("fact_count") or 0)
    dim_c = int(m.get("dimension_count") or 0)
    rel_c = int(m.get("relationship_count") or 0)
    act_no = m.get("active_version_no")
    draft_ver = m.get("draft_version") or {}
    draft_no = draft_ver.get("version_no")
    status = str(m.get("status") or "DRAFT").upper()
    ver_parts = []
    if act_no:
        ver_parts.append(f"v{act_no} (Active)")
    if draft_no:
        ver_parts.append(f"v{draft_no} (Draft)")
    return {
        "code": str(m.get("code") or ""),
        "name": str(m.get("name") or ""),
        "ds_label": ds_label,
        "counts_label": f"{fact_c}F / {dim_c}D / {rel_c}R",
        "version_label": " · ".join(ver_parts) if ver_parts else "—",
        "status_label": _MODEL_STATUS_LABELS.get(status, status),
        "updated_label": _fmt_dt(m.get("updated_at")),
    }


def _get_filtered_models(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Lấy và lọc danh sách mô hình theo từ khóa và trạng thái (như filter_models)."""
    res = list_models(ctx, include_archived=True)
    models: list[dict[str, Any]] = list(res.data or []) if res.ok else []

    q = (search_term or "").strip().lower()
    st = (status_filter or "").strip().upper()
    items: list[dict[str, Any]] = []
    for m in models:
        m_status = str(m.get("status") or "DRAFT").upper()
        if st and st != "ALL" and m_status != st:
            continue
        if q:
            ds_name = str((m.get("data_source") or {}).get("name") or "")
            hay = " ".join(
                str(x or "") for x in (m.get("code"), m.get("name"), m.get("description"), ds_name)
            ).lower()
            if q not in hay:
                continue
        items.append(m)

    filters_parts: list[str] = []
    if st and st != "ALL":
        filters_parts.append(f"Trạng thái: {_MODEL_STATUS_LABELS.get(st, st)}")
    if q:
        filters_parts.append(f"Từ khóa: '{search_term.strip()}'")
    filters_info = "Bộ lọc: " + ", ".join(filters_parts) if filters_parts else ""
    return [_model_to_export_row(m) for m in items], filters_info


def _report_to_export_row(r: dict[str, Any]) -> dict[str, Any]:
    status = str(r.get("version_status") or "DRAFT").upper()
    return {
        "code": str(r.get("code") or ""),
        "name": str(r.get("name") or ""),
        "model_code": str(r.get("model_code") or ""),
        "version_label": f"v{int(r.get('version_no') or 0)}",
        "visual_count": int(r.get("visual_count") or 0),
        "status_label": _REPORT_STATUS_LABELS.get(status, status),
    }


def _get_filtered_reports(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
    model_code: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Lấy và lọc danh sách báo cáo theo từ khóa, trạng thái, model (như filter_studio_reports)."""
    res = list_studio_reports(ctx)
    reports: list[dict[str, Any]] = list(res.data or []) if res.ok else []

    q = (search_term or "").strip().lower()
    st = (status_filter or "").strip().upper()
    mc = (model_code or "").strip()
    items: list[dict[str, Any]] = []
    for r in reports:
        if mc and mc != "ALL" and str(r.get("model_code") or "") != mc:
            continue
        r_status = str(r.get("version_status") or "DRAFT").upper()
        if st and st != "ALL" and r_status != st:
            continue
        if q:
            hay = " ".join(
                str(x or "")
                for x in (
                    r.get("code"),
                    r.get("name"),
                    r.get("category_code"),
                    r.get("model_code"),
                    r.get("description"),
                )
            ).lower()
            if q not in hay:
                continue
        items.append(r)

    filters_parts: list[str] = []
    if st and st != "ALL":
        filters_parts.append(f"Trạng thái: {_REPORT_STATUS_LABELS.get(st, st)}")
    if mc and mc != "ALL":
        filters_parts.append(f"Model: {mc}")
    if q:
        filters_parts.append(f"Từ khóa: '{search_term.strip()}'")
    filters_info = "Bộ lọc: " + ", ".join(filters_parts) if filters_parts else ""
    return [_report_to_export_row(r) for r in items], filters_info


def _send_list_email(
    ctx: Ctx,
    *,
    entity: str,
    action: str,
    list_title: str,
    list_url: str,
    module_name: str,
    items: list[dict[str, Any]],
    filters_info: str,
    to_emails: list[str],
    format_types: list[str],
    custom_subject: str = "",
    notes: str = "",
    build_excel: Callable[..., bytes],
    build_docx: Callable[..., bytes],
    build_pdf: Callable[..., bytes],
    file_prefix: str,
) -> dict[str, Any]:
    """Khung gửi email chung cho 2 trang (mirror send_templates_list_email)."""
    clean_to_emails = [e.strip() for e in to_emails if e and e.strip() and "@" in e]
    if not clean_to_emails:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR, "Danh sách người nhận không được để trống hoặc không hợp lệ."
        )
    valid_formats = [f.upper() for f in format_types if f and f.upper() in ("XLSX", "DOCX", "PDF")]
    if not valid_formats:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR, "Vui lòng chọn ít nhất một định dạng tệp đính kèm (XLSX, DOCX, PDF)."
        )
    smtp_cfg = get_smtp_config_internal()
    if not smtp_cfg.get("host"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            "Hệ thống chưa được cấu hình máy chủ SMTP. Vui lòng liên hệ Quản trị viên để cấu hình trong trang Cài đặt.",
        )

    now = datetime.now()
    now_tag = now.strftime("%Y%m%d_%H%M%S")
    now_str = now.strftime("%d/%m/%Y %H:%M")
    attachments: list[AttachmentSpec] = []
    if "XLSX" in valid_formats:
        attachments.append(
            AttachmentSpec(
                filename=f"{file_prefix}_{now_tag}.xlsx",
                content=build_excel(items, exported_by=ctx.username, filters_info=filters_info),
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        )
    if "DOCX" in valid_formats:
        attachments.append(
            AttachmentSpec(
                filename=f"{file_prefix}_{now_tag}.docx",
                content=build_docx(items, exported_by=ctx.username, filters_info=filters_info),
                mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        )
    if "PDF" in valid_formats:
        attachments.append(
            AttachmentSpec(
                filename=f"{file_prefix}_{now_tag}.pdf",
                content=build_pdf(items, exported_by=ctx.username, filters_info=filters_info),
                mimetype="application/pdf",
            )
        )

    sender_name = ctx.full_name or ctx.username
    filenames = [att.filename for att in attachments]
    notes_text = notes.strip() if notes and notes.strip() else ""
    escaped_notes = html.escape(notes_text).replace("\n", "<br>")
    safe_notes_html = (
        f"""
    <div style="background-color: #f8f9fa; border-left: 4px solid #1971c2; padding: 12px 16px; margin: 16px 0; border-radius: 4px;">
        <strong style="font-size: 13px;">Lời nhắn từ người gửi:</strong>
        <p style="margin: 4px 0 0 0; color: #495057; font-size: 13px;">{escaped_notes}</p>
    </div>
    """
        if notes_text
        else ""
    )
    context = {
        "actor.name": sender_name,
        "user_name": sender_name,
        "username": ctx.username,
        "module_name": module_name,
        "created_at": now_str,
        "items_count": len(items),
        "notes": safe_notes_html,
        "files_list": filenames,
        "filters_info": filters_info or "",
        "links.template": build_app_url(list_url),
        "links.login": build_app_url("/login"),
    }

    studio_tpl = get_active_template_for_event("TEMPLATE_LIST_EXPORT")
    if studio_tpl and studio_tpl.get("design_json"):
        if custom_subject and custom_subject.strip():
            subject = custom_subject.strip()
        else:
            subject = resolve_tokens(studio_tpl.get("subject_template", ""), context, escape_html=False)
            if not subject:
                subject = f"[ReconHub] {list_title} — {now_str}"
        html_body = render_html_email(
            studio_tpl["design_json"],
            context,
            preheader=studio_tpl.get("preheader_template", ""),
        )
    else:
        tmpl_data = get_email_template_internal("TEMPLATE_LIST_EXPORT")
        if custom_subject and custom_subject.strip():
            subject = custom_subject.strip()
        else:
            subject = render_email_subject(tmpl_data.get("subject_pattern") or "", context)
            if not subject:
                subject = f"[ReconHub] {list_title} — {now_str}"
        html_body = render_email_body(tmpl_data.get("body_html") or "", context)

    from_name = smtp_cfg.get("from_name", "").strip()
    from_email = smtp_cfg.get("from_email", "").strip() or "reconhub@noreply.com"
    from_header = f"{from_name} <{from_email}>" if from_name else from_email
    send_res = send_smtp_email(
        host=smtp_cfg["host"],
        port=smtp_cfg.get("port", 587),
        security=smtp_cfg.get("security", "STARTTLS"),
        username=smtp_cfg.get("username", ""),
        password=smtp_cfg.get("password", ""),
        from_addr=from_header,
        to_addrs=clean_to_emails,
        subject=subject,
        body_html=html_body,
        attachments=attachments,
    )
    if not send_res.get("ok"):
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Không thể gửi email: {send_res.get('message')}",
        )

    engine = get_recon_engine()
    with engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity=entity,
            entity_id=0,
            action=action,
            actor=ctx.username,
            new_data={
                "to_emails": clean_to_emails,
                "formats": valid_formats,
                "count": len(items),
                "subject": subject,
            },
        )

    return {
        "to_emails": clean_to_emails,
        "attachments_count": len(attachments),
        "subject": subject,
    }


# --- Models -----------------------------------------------------------------


@service
@requires_menu("report_model")
def export_models_list_excel(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
) -> dict[str, Any]:
    """Xuất danh sách mô hình báo cáo ra file Excel (.xlsx)."""
    items, filters_info = _get_filtered_models(ctx, search_term, status_filter)
    content = build_models_list_excel(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_model_{now_tag}.xlsx", "content": content}


@service
@requires_menu("report_model")
def export_models_list_docx(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
) -> dict[str, Any]:
    """Xuất danh sách mô hình báo cáo ra file Microsoft Word (.docx)."""
    items, filters_info = _get_filtered_models(ctx, search_term, status_filter)
    content = build_models_list_docx(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_model_{now_tag}.docx", "content": content}


@service
@requires_menu("report_model")
def export_models_list_pdf(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
) -> dict[str, Any]:
    """Xuất danh sách mô hình báo cáo ra file PDF (.pdf)."""
    items, filters_info = _get_filtered_models(ctx, search_term, status_filter)
    content = build_models_list_pdf(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_model_{now_tag}.pdf", "content": content}


@service
@requires_menu("report_model")
def send_models_list_email(
    ctx: Ctx,
    to_emails: list[str],
    format_types: list[str],
    search_term: str = "",
    status_filter: str = "",
    custom_subject: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Gửi email đính kèm danh sách mô hình báo cáo theo các định dạng được chọn."""
    items, filters_info = _get_filtered_models(ctx, search_term, status_filter)
    return _send_list_email(
        ctx,
        entity="MODEL_LIST",
        action="SEND_MODEL_LIST_EMAIL",
        list_title="Danh sách Mô hình báo cáo",
        list_url="/report-models",
        module_name="Mô hình báo cáo",
        items=items,
        filters_info=filters_info,
        to_emails=to_emails,
        format_types=format_types,
        custom_subject=custom_subject,
        notes=notes,
        build_excel=build_models_list_excel,
        build_docx=build_models_list_docx,
        build_pdf=build_models_list_pdf,
        file_prefix="danh_sach_model",
    )


# --- Reports ----------------------------------------------------------------


@service
@requires_menu("report_studio")
def export_reports_list_excel(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
    model_code: str = "",
) -> dict[str, Any]:
    """Xuất danh sách báo cáo Studio ra file Excel (.xlsx)."""
    items, filters_info = _get_filtered_reports(ctx, search_term, status_filter, model_code)
    content = build_reports_list_excel(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_bao_cao_{now_tag}.xlsx", "content": content}


@service
@requires_menu("report_studio")
def export_reports_list_docx(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
    model_code: str = "",
) -> dict[str, Any]:
    """Xuất danh sách báo cáo Studio ra file Microsoft Word (.docx)."""
    items, filters_info = _get_filtered_reports(ctx, search_term, status_filter, model_code)
    content = build_reports_list_docx(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_bao_cao_{now_tag}.docx", "content": content}


@service
@requires_menu("report_studio")
def export_reports_list_pdf(
    ctx: Ctx,
    search_term: str = "",
    status_filter: str = "",
    model_code: str = "",
) -> dict[str, Any]:
    """Xuất danh sách báo cáo Studio ra file PDF (.pdf)."""
    items, filters_info = _get_filtered_reports(ctx, search_term, status_filter, model_code)
    content = build_reports_list_pdf(items, exported_by=ctx.username, filters_info=filters_info)
    now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    return {"filename": f"danh_sach_bao_cao_{now_tag}.pdf", "content": content}


@service
@requires_menu("report_studio")
def send_reports_list_email(
    ctx: Ctx,
    to_emails: list[str],
    format_types: list[str],
    search_term: str = "",
    status_filter: str = "",
    model_code: str = "",
    custom_subject: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Gửi email đính kèm danh sách báo cáo Studio theo các định dạng được chọn."""
    items, filters_info = _get_filtered_reports(ctx, search_term, status_filter, model_code)
    return _send_list_email(
        ctx,
        entity="REPORT_LIST",
        action="SEND_REPORT_LIST_EMAIL",
        list_title="Danh sách Báo cáo Studio",
        list_url="/report-studio",
        module_name="Báo cáo Studio",
        items=items,
        filters_info=filters_info,
        to_emails=to_emails,
        format_types=format_types,
        custom_subject=custom_subject,
        notes=notes,
        build_excel=build_reports_list_excel,
        build_docx=build_reports_list_docx,
        build_pdf=build_reports_list_pdf,
        file_prefix="danh_sach_bao_cao",
    )
