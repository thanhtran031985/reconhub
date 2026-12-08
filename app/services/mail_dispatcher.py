"""Unified Mail Dispatcher — Cổng biên dịch và gửi email sự kiện 1 dòng lệnh cho ReconHub.

Thay thế toàn bộ việc lắp ghép HTML thủ công ở các service nghiệp vụ bằng luồng thống nhất:
1. Chuẩn hóa context từ Pydantic BaseModel hoặc Mapping (trải phẳng 1 cấp + chuẩn hóa links.*).
2. Chọn mẫu email theo thứ tự ưu tiên:
   RECON_MAIL_RULE_BINDING -> Mẫu ACTIVE theo EVENT_CODE -> fallback_event_code -> Mẫu V2 mặc định.
3. Biên dịch đồng thời HTML (Table-based tương thích Outlook/Gmail) và Plain Text sạch.
4. Gửi qua SMTP multipart/alternative (kèm tệp đính kèm nếu có).
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.engine import mailer as _mailer_mod
from app.engine.mail_renderer import render_html_email, render_plain_text, resolve_tokens
from app.engine.mailer import AttachmentSpec, send_smtp_email
from app.services import smtp_settings as _smtp_settings_mod
from app.services.mail_template_studio import get_active_template_for_event
from app.services.smtp_settings import build_app_url, get_smtp_config_internal

_ORIG_SEND_SMTP = send_smtp_email
_ORIG_GET_SMTP_CFG = get_smtp_config_internal


@dataclass(frozen=True)
class CompiledMail:
    """Kết quả biên dịch hoàn chỉnh của một email sự kiện trước khi gửi qua SMTP."""

    event_code: str
    template_code: str
    version_no: int
    is_fallback: bool
    subject: str
    preheader: str
    html_body: str
    plain_text: str
    context: dict[str, Any]


def _flatten_payload_dict(raw_dict: Mapping[str, Any], target: dict[str, Any]) -> None:
    """Trải phẳng dict con 1 cấp (prefix.field + alias ngắn field) vào target."""
    for raw_key, val in raw_dict.items():
        key = str(raw_key)
        if isinstance(val, BaseModel):
            sub_map: Mapping[str, Any] | None = val.model_dump()
        elif isinstance(val, Mapping):
            sub_map = val
        else:
            sub_map = None

        if sub_map is not None:
            target[key] = dict(sub_map)
            for sub_raw_k, sub_v in sub_map.items():
                sub_k = str(sub_raw_k)
                target[f"{key}.{sub_k}"] = sub_v
                if key != "links" and sub_k not in raw_dict:
                    target.setdefault(sub_k, sub_v)
        else:
            target[key] = val
            if "." in key and not key.startswith("links."):
                short_k = key.split(".", 1)[1]
                if short_k not in raw_dict:
                    target.setdefault(short_k, val)


def normalize_mail_context(event_code: str, payload: Any) -> dict[str, Any]:
    """Chuẩn hóa payload sự kiện thành từ điển token phẳng và chuyển đường dẫn links.* thành URL tuyệt đối."""
    if payload is None:
        raw_dict: dict[str, Any] = {}
    elif isinstance(payload, BaseModel):
        raw_dict = payload.model_dump()
    elif isinstance(payload, Mapping):
        raw_dict = dict(payload)
    else:
        raise TypeError(f"Payload của sự kiện '{event_code}' phải là BaseModel hoặc Mapping.")

    ctx: dict[str, Any] = {}

    # Tích hợp hợp đồng schema từ app.schemas.mail_events (nếu có)
    try:
        events_mod = importlib.import_module("app.schemas.mail_events")
        build_fn = getattr(events_mod, "build_mail_context", None)
        if callable(build_fn):
            built = build_fn(event_code, payload)
            if isinstance(built, Mapping):
                ctx.update(built)
    except Exception:
        pass

    _flatten_payload_dict(raw_dict, ctx)

    ctx.setdefault("system.app_name", "ReconHub")
    ctx.setdefault("created_at", datetime.now().strftime("%d/%m/%Y %H:%M"))

    # Tự động chuyển mọi đường dẫn tương đối bắt đầu bằng "/" trong nhóm links.* thành URL đầy đủ
    for key, val in list(ctx.items()):
        if key.startswith("links.") and isinstance(val, str) and val.startswith("/"):
            ctx[key] = build_app_url(val)

    links_sub = ctx.get("links")
    if isinstance(links_sub, dict):
        for sub_k, sub_v in list(links_sub.items()):
            if isinstance(sub_v, str) and sub_v.startswith("/"):
                full_url = build_app_url(sub_v)
                links_sub[sub_k] = full_url
                ctx[f"links.{sub_k}"] = full_url

    return ctx


def compile_event_mail(
    event_code: str,
    payload: Any,
    *,
    custom_subject: str | None = None,
    fallback_subject: str = "",
    fallback_event_code: str | None = None,
) -> CompiledMail:
    """Biên dịch sự kiện nghiệp vụ thành CompiledMail (subject, preheader, HTML và Plain Text)."""
    tpl = get_active_template_for_event(event_code, include_fallback=False)
    if tpl is None and fallback_event_code:
        tpl = get_active_template_for_event(fallback_event_code, include_fallback=False)
    if tpl is None:
        tpl = get_active_template_for_event(event_code, include_fallback=True)
    if tpl is None:  # pragma: no cover - defensive guard cho mypy
        raise RuntimeError(f"Không thể khởi tạo mẫu email cho sự kiện '{event_code}'.")

    ctx = normalize_mail_context(event_code, payload)

    if custom_subject and custom_subject.strip():
        subject = custom_subject.strip()
    else:
        raw_subj_tpl = str(tpl.get("subject_template") or "")
        resolved_subj = resolve_tokens(raw_subj_tpl, ctx, escape_html=False).strip()
        subject = resolved_subj or fallback_subject.strip() or f"[ReconHub] {event_code}"

    raw_preheader = str(tpl.get("preheader_template") or "")
    resolved_preheader = resolve_tokens(raw_preheader, ctx, escape_html=False).strip() if raw_preheader else ""

    design = tpl.get("design_json") or {}
    html_body = render_html_email(design, ctx, preheader=raw_preheader)
    plain_text = render_plain_text(design, ctx)

    return CompiledMail(
        event_code=event_code,
        template_code=str(tpl.get("code") or f"TMPL_{event_code}_FALLBACK"),
        version_no=int(tpl.get("version_no") or 1),
        is_fallback=bool(tpl.get("is_fallback", False)),
        subject=subject,
        preheader=resolved_preheader,
        html_body=html_body,
        plain_text=plain_text,
        context=ctx,
    )


def dispatch_event_mail(
    event_code: str,
    recipients: list[str],
    payload: Any,
    *,
    custom_subject: str | None = None,
    fallback_subject: str = "",
    fallback_event_code: str | None = None,
    attachments: list[AttachmentSpec] | None = None,
    subject_prefix: str = "",
    smtp_cfg: dict[str, Any] | None = None,
    send_fn: Any = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Biên dịch và gửi email sự kiện qua SMTP chỉ với 1 lệnh gọi thống nhất."""
    clean_recipients = [r.strip() for r in recipients if r and r.strip()]
    if not clean_recipients:
        return {
            "ok": False,
            "code": "INVALID_RECIPIENTS",
            "message": "Danh sách người nhận không được để trống.",
        }

    if smtp_cfg is not None:
        cfg = smtp_cfg
    else:
        cfg_getter = (
            get_smtp_config_internal
            if get_smtp_config_internal is not _ORIG_GET_SMTP_CFG
            else _smtp_settings_mod.get_smtp_config_internal
        )
        cfg = cfg_getter()

    if not cfg or not str(cfg.get("host") or "").strip():
        return {
            "ok": False,
            "code": "SMTP_NOT_CONFIGURED",
            "message": "Hệ thống chưa được cấu hình máy chủ SMTP.",
        }

    compiled = compile_event_mail(
        event_code,
        payload,
        custom_subject=custom_subject,
        fallback_subject=fallback_subject,
        fallback_event_code=fallback_event_code,
    )
    final_subject = f"{subject_prefix}{compiled.subject}" if subject_prefix else compiled.subject

    from_name = str(cfg.get("from_name") or "").strip()
    from_email = (
        str(cfg.get("from_email") or "").strip()
        or str(cfg.get("username") or "").strip()
        or "reconhub@noreply.com"
    )
    from_header = f"{from_name} <{from_email}>" if from_name else from_email

    if send_fn is not None:
        actual_send_fn = send_fn
    else:
        actual_send_fn = (
            send_smtp_email if send_smtp_email is not _ORIG_SEND_SMTP else _mailer_mod.send_smtp_email
        )

    send_res = actual_send_fn(
        host=str(cfg["host"]),
        port=int(cfg.get("port", 587)),
        security=str(cfg.get("security", "STARTTLS")),
        username=str(cfg.get("username", "")),
        password=str(cfg.get("password", "")),
        from_addr=from_header,
        to_addrs=clean_recipients,
        subject=final_subject,
        body_html=compiled.html_body,
        body_text=compiled.plain_text,
        attachments=attachments,
        timeout=timeout,
    )

    ok_val = bool(send_res.get("ok")) if hasattr(send_res, "get") else False
    raw_msg = send_res.get("message") if hasattr(send_res, "get") else None
    msg_val = (
        raw_msg
        if isinstance(raw_msg, str) and raw_msg
        else ("Đã gửi email thành công." if ok_val else "Không thể gửi email qua máy chủ SMTP.")
    )

    return {
        "ok": ok_val,
        "message": msg_val,
        "subject": final_subject,
        "template_code": compiled.template_code,
        "is_fallback": compiled.is_fallback,
    }
