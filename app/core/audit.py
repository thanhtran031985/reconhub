from __future__ import annotations

import threading
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection

from app.core.logging import get_logger
from app.db.metadata import recon_audit_log

SENSITIVE_AUDIT_TOKENS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "_enc",
    "api_key",
    "private_key",
    "authorization",
    "cookie",
)
_SENSITIVE_AUDIT_TOKENS = SENSITIVE_AUDIT_TOKENS


@dataclass(frozen=True)
class AuditLogEvent:
    """Sự kiện kiểm toán chuẩn hóa phát cho các listener sau khi ghi RECON_AUDIT_LOG."""

    entity: str
    entity_id: str
    action: str
    actor: str
    old_data: Any
    new_data: Any
    created_at: datetime


AuditListener = Callable[[Connection, AuditLogEvent], None]
AuditListenerPrefilter = Callable[[Connection, AuditLogEvent], bool]

_AUDIT_LISTENERS: list[tuple[AuditListener, AuditListenerPrefilter | None]] = []
_AUDIT_LISTENERS_LOCK = threading.Lock()
_AUDIT_LISTENER_DEPTH: ContextVar[bool] = ContextVar("recon_audit_listener_active", default=False)


def register_audit_listener(
    listener: AuditListener,
    *,
    prefilter: AuditListenerPrefilter | None = None,
) -> None:
    """Đăng ký listener lắng nghe sự kiện ghi RECON_AUDIT_LOG (idempotent)."""
    with _AUDIT_LISTENERS_LOCK:
        for idx, (existing, _) in enumerate(_AUDIT_LISTENERS):
            if existing == listener:
                if prefilter is not None:
                    _AUDIT_LISTENERS[idx] = (existing, prefilter)
                return
        _AUDIT_LISTENERS.append((listener, prefilter))


def unregister_audit_listener(listener: AuditListener) -> None:
    """Hủy đăng ký listener nếu đang tồn tại (không ném lỗi nếu chưa đăng ký)."""
    with _AUDIT_LISTENERS_LOCK:
        _AUDIT_LISTENERS[:] = [(fn, pf) for fn, pf in _AUDIT_LISTENERS if fn != listener]


def get_audit_listeners() -> tuple[AuditListener, ...]:
    """Trả về bản chụp tuple các audit listener đang được đăng ký."""
    with _AUDIT_LISTENERS_LOCK:
        return tuple(fn for fn, _ in _AUDIT_LISTENERS)


def _get_audit_listener_entries() -> tuple[tuple[AuditListener, AuditListenerPrefilter | None], ...]:
    with _AUDIT_LISTENERS_LOCK:
        return tuple(_AUDIT_LISTENERS)


def _mask_sensitive(data: Any) -> Any:
    """Ẩn toàn bộ trường chứa mật khẩu hoặc khóa bí mật trước khi lưu audit."""
    if data is None:
        return None
    if isinstance(data, dict):
        masked: dict[str, Any] = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if any(s in k_lower for s in SENSITIVE_AUDIT_TOKENS):
                masked[k] = "***"
            elif isinstance(v, (dict, list)):
                masked[k] = _mask_sensitive(v)
            elif isinstance(v, datetime):
                masked[k] = v.isoformat()
            else:
                masked[k] = v
        return masked
    elif isinstance(data, list):
        return [_mask_sensitive(item) for item in data]
    elif isinstance(data, datetime):
        return data.isoformat()
    return data


def write_audit_log(
    conn: Connection,
    entity: str,
    entity_id: str | int,
    action: str,
    actor: str,
    old_data: dict[str, Any] | None = None,
    new_data: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    """Ghi nhật ký kiểm toán vào RECON_AUDIT_LOG trong cùng transaction."""
    if now is None:
        now = datetime.now(timezone.utc).replace(tzinfo=None)

    norm_entity = entity.upper()
    norm_entity_id = str(entity_id)
    norm_action = action.upper()
    masked_old = _mask_sensitive(old_data)
    masked_new = _mask_sensitive(new_data)

    conn.execute(
        recon_audit_log.insert().values(
            ENTITY=norm_entity,
            ENTITY_ID=norm_entity_id,
            ACTION=norm_action,
            OLD_JSON=masked_old,
            NEW_JSON=masked_new,
            ACTOR=actor,
            CREATED_AT=now,
        )
    )

    if _AUDIT_LISTENERS and not _AUDIT_LISTENER_DEPTH.get():
        entries = _get_audit_listener_entries()
        if not entries:
            return
        event = AuditLogEvent(
            entity=norm_entity,
            entity_id=norm_entity_id,
            action=norm_action,
            actor=actor,
            old_data=masked_old,
            new_data=masked_new,
            created_at=now,
        )
        token = _AUDIT_LISTENER_DEPTH.set(True)
        try:
            for listener, prefilter in entries:
                if prefilter is not None:
                    try:
                        if not prefilter(conn, event):
                            continue
                    except Exception as exc:
                        get_logger("audit").warning(
                            "audit_listener_prefilter_failed",
                            entity=norm_entity,
                            action=norm_action,
                            error=str(exc),
                        )
                        continue
                try:
                    if conn.in_transaction():
                        with conn.begin_nested():
                            listener(conn, event)
                    else:
                        listener(conn, event)
                except Exception as exc:
                    get_logger("audit").warning(
                        "audit_listener_failed",
                        entity=norm_entity,
                        action=norm_action,
                        error=str(exc),
                    )
        finally:
            _AUDIT_LISTENER_DEPTH.reset(token)
