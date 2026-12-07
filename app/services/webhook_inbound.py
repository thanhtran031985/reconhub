"""Service quản trị Inbound Webhook Endpoint, cổng nhận sự kiện và xử lý hàng đợi Inbox (Task 122)."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, case, func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    recon_integration_flow,
    recon_webhook_endpoint,
    recon_webhook_inbox,
)
from app.engine.json_extract import (
    discover_records_json_path,
    extract_records,
    parse_json_safe,
)
from app.engine.webhook_sig import (
    REDACTED_HEADER_VALUE,
    redact_webhook_headers,
    verify_bearer_token,
    verify_webhook_hmac,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.webhook import (
    DEFAULT_MAX_PAYLOAD_BYTES,
    DEFAULT_SIGNATURE_HEADER,
    DEFAULT_TIMESTAMP_HEADER,
    MAX_ALLOWED_PAYLOAD_BYTES,
    WEBHOOK_CODE_RE,
    WebhookEndpointCreateDTO,
    WebhookEndpointUpdateDTO,
)
from app.services import service
from app.services.integration_flow import execute_flow_with_records
from app.services.perm import has_role, requires_menu

_INLINE_PAYLOAD_MAX_BYTES = 256 * 1024
_STALE_INBOX_LOCK_MINUTES = 15


def generate_webhook_secret() -> str:
    """Sinh khóa bí mật ngẫu nhiên chuẩn mật mã cho Inbound/Outbound Webhook."""
    return f"whsec_{secrets.token_urlsafe(32)}"


def _require_webhook_editor(ctx: Ctx, engine: Engine) -> None:
    """Chỉ ADMIN và TEMPLATE_OWNER được phép tạo/sửa/xoay khóa/phát lại Inbound Webhook."""
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "AD", "TO", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên (ADMIN) hoặc Chủ mẫu (TEMPLATE_OWNER) mới được cấu hình Inbound Webhook.",
        )


def _serialize_endpoint_row(
    row: Mapping[Any, Any],
    *,
    flow_code: str | None = None,
    flow_name: str | None = None,
    inbox_stats: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    code = str(row["CODE"])
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": code,
        "name": str(row["NAME"]),
        "description": row.get("DESCRIPTION"),
        "flow_id": int(row["FLOW_ID"]),
        "auth_mode": str(row["AUTH_MODE"]),
        "has_secret": bool(row.get("SECRET_ENC")),
        "signature_header": str(row["SIGNATURE_HEADER"] or DEFAULT_SIGNATURE_HEADER),
        "timestamp_header": str(row["TIMESTAMP_HEADER"] or DEFAULT_TIMESTAMP_HEADER),
        "max_payload_bytes": int(row["MAX_PAYLOAD_BYTES"] or DEFAULT_MAX_PAYLOAD_BYTES),
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "webhook_path": f"/api/v1/webhooks/{code}",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]) if row.get("UPDATED_BY") is not None else None,
        "updated_at": to_iso(row.get("UPDATED_AT")),
        "row_version": int(row.get("ROW_VERSION") or 1),
    }
    if flow_code is not None:
        out["flow_code"] = flow_code
    if flow_name is not None:
        out["flow_name"] = flow_name
    if inbox_stats is not None:
        out["total_inbox_count"] = int(inbox_stats.get("total", 0))
        out["pending_inbox_count"] = int(inbox_stats.get("pending", 0))
        out["failed_inbox_count"] = int(inbox_stats.get("failed", 0))
    return out


def _serialize_inbox_row(row: Mapping[Any, Any]) -> dict[str, Any]:
    raw_text = row.get("PAYLOAD_TEXT")
    preview = str(raw_text)[:500] if raw_text is not None else None
    hdrs = row.get("HEADERS_REDACTED_JSON")
    if isinstance(hdrs, str):
        try:
            hdrs = json.loads(hdrs)
        except Exception:
            hdrs = {}
    return {
        "id": int(row["ID"]),
        "endpoint_id": int(row["ENDPOINT_ID"]),
        "endpoint_code": str(row["ENDPOINT_CODE"]) if row.get("ENDPOINT_CODE") is not None else None,
        "flow_id": int(row["FLOW_ID"]) if row.get("FLOW_ID") is not None else None,
        "event_uid": row.get("EVENT_UID"),
        "headers_redacted": hdrs if isinstance(hdrs, dict) else {},
        "payload_preview": preview,
        "has_storage_file": bool(row.get("STORAGE_PATH")),
        "source_ip": row.get("SOURCE_IP"),
        "status": str(row["STATUS"]),
        "batch_id": int(row["BATCH_ID"]) if row.get("BATCH_ID") is not None else None,
        "error_message": row.get("ERROR_MESSAGE"),
        "received_at": to_iso(row.get("RECEIVED_AT")),
        "processed_at": to_iso(row.get("PROCESSED_AT")),
        "retry_count": int(row.get("RETRY_COUNT") or 0),
    }


def _load_endpoint_or_404(conn: Connection, endpoint_id: int) -> Mapping[Any, Any]:
    row = (
        conn.execute(select(recon_webhook_endpoint).where(recon_webhook_endpoint.c.ID == int(endpoint_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(ErrorCode.WEBHOOK_NOT_FOUND, f"Không tìm thấy cổng Webhook với id={endpoint_id}.")
    return row


def _verify_flow_exists(conn: Connection, flow_id: int) -> Mapping[Any, Any]:
    flow = (
        conn.execute(select(recon_integration_flow).where(recon_integration_flow.c.ID == int(flow_id)))
        .mappings()
        .first()
    )
    if flow is None:
        raise ServiceError(ErrorCode.FLOW_NOT_FOUND, f"Không tìm thấy Luồng tích hợp với id={flow_id}.")
    return flow


# ---------------------------------------------------------------------------
# Public CRUD & Admin Service API
# ---------------------------------------------------------------------------


@service
@requires_menu("integrations")
def list_webhook_endpoints(
    ctx: Ctx,
    *,
    flow_id: int | None = None,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    """Danh sách các cổng nhận Inbound Webhook kèm thống kê Inbox (0 N+1 queries)."""
    _ = ctx
    engine = get_recon_engine()

    inbox_agg = (
        select(
            recon_webhook_inbox.c.ENDPOINT_ID.label("EP_ID"),
            func.count().label("TOTAL_CNT"),
            func.sum(case((recon_webhook_inbox.c.STATUS == "PENDING", 1), else_=0)).label("PENDING_CNT"),
            func.sum(case((recon_webhook_inbox.c.STATUS == "FAILED", 1), else_=0)).label("FAILED_CNT"),
        )
        .group_by(recon_webhook_inbox.c.ENDPOINT_ID)
        .subquery("wh_inbox_agg")
    )

    stmt = (
        select(
            recon_webhook_endpoint,
            recon_integration_flow.c.CODE.label("FLOW_CODE"),
            recon_integration_flow.c.NAME.label("FLOW_NAME"),
            inbox_agg.c.TOTAL_CNT,
            inbox_agg.c.PENDING_CNT,
            inbox_agg.c.FAILED_CNT,
        )
        .select_from(
            recon_webhook_endpoint.outerjoin(
                recon_integration_flow,
                recon_integration_flow.c.ID == recon_webhook_endpoint.c.FLOW_ID,
            ).outerjoin(
                inbox_agg,
                inbox_agg.c.EP_ID == recon_webhook_endpoint.c.ID,
            )
        )
        .order_by(recon_webhook_endpoint.c.CODE.asc(), recon_webhook_endpoint.c.ID.asc())
    )
    if flow_id is not None:
        stmt = stmt.where(recon_webhook_endpoint.c.FLOW_ID == int(flow_id))
    if not include_inactive:
        stmt = stmt.where(recon_webhook_endpoint.c.IS_ACTIVE == "Y")

    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return [
        _serialize_endpoint_row(
            r,
            flow_code=str(r["FLOW_CODE"]) if r.get("FLOW_CODE") is not None else None,
            flow_name=str(r["FLOW_NAME"]) if r.get("FLOW_NAME") is not None else None,
            inbox_stats={
                "total": int(r["TOTAL_CNT"] or 0),
                "pending": int(r["PENDING_CNT"] or 0),
                "failed": int(r["FAILED_CNT"] or 0),
            },
        )
        for r in rows
    ]


@service
@requires_menu("integrations")
def get_webhook_endpoint(ctx: Ctx, endpoint_id: int) -> dict[str, Any]:
    """Lấy thông tin chi tiết 1 cổng Inbound Webhook (không lộ secret)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        ep = _load_endpoint_or_404(conn, endpoint_id)
        flow = (
            conn.execute(
                select(recon_integration_flow.c.CODE, recon_integration_flow.c.NAME).where(
                    recon_integration_flow.c.ID == int(ep["FLOW_ID"])
                )
            )
            .mappings()
            .first()
        )
    return _serialize_endpoint_row(
        ep,
        flow_code=str(flow["CODE"]) if flow else None,
        flow_name=str(flow["NAME"]) if flow else None,
    )


@service
@requires_menu("integrations")
def create_webhook_endpoint(
    ctx: Ctx,
    payload: WebhookEndpointCreateDTO | Mapping[str, Any],
) -> dict[str, Any]:
    """Tạo mới cổng Inbound Webhook, mã hóa Fernet secret và trả `plain_secret` duy nhất 1 lần."""
    engine = get_recon_engine()
    _require_webhook_editor(ctx, engine)

    dto = (
        payload
        if isinstance(payload, WebhookEndpointCreateDTO)
        else WebhookEndpointCreateDTO.model_validate(dict(payload))
    )
    plain_secret = dto.secret if dto.secret is not None else generate_webhook_secret()
    secret_enc = encrypt_secret(plain_secret)
    now = utc_now_naive()

    try:
        with engine.begin() as conn:
            flow = _verify_flow_exists(conn, dto.flow_id)
            dup = conn.execute(
                select(recon_webhook_endpoint.c.ID).where(recon_webhook_endpoint.c.CODE == dto.code)
            ).first()
            if dup is not None:
                raise ServiceError(
                    ErrorCode.WEBHOOK_CODE_EXISTS,
                    f"Mã cổng Webhook '{dto.code}' đã tồn tại.",
                )

            res = conn.execute(
                recon_webhook_endpoint.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    FLOW_ID=dto.flow_id,
                    AUTH_MODE=dto.auth_mode,
                    SECRET_ENC=secret_enc,
                    SIGNATURE_HEADER=dto.signature_header,
                    TIMESTAMP_HEADER=dto.timestamp_header,
                    MAX_PAYLOAD_BYTES=dto.max_payload_bytes,
                    IS_ACTIVE="Y" if dto.is_active else "N",
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            ep_id = pk_from_insert(res)

            write_audit_log(
                conn,
                "RECON_WEBHOOK_ENDPOINT",
                ep_id,
                "CREATE",
                ctx.username,
                new_data={
                    "code": dto.code,
                    "name": dto.name,
                    "flow_id": dto.flow_id,
                    "auth_mode": dto.auth_mode,
                    "signature_header": dto.signature_header,
                    "timestamp_header": dto.timestamp_header,
                    "max_payload_bytes": dto.max_payload_bytes,
                    "is_active": dto.is_active,
                    "has_secret": True,
                },
                now=now,
            )
            created_row = _load_endpoint_or_404(conn, ep_id)
    except IntegrityError as exc:
        raise ServiceError(
            ErrorCode.WEBHOOK_CODE_EXISTS,
            f"Mã cổng Webhook '{dto.code}' đã tồn tại.",
        ) from exc

    result = _serialize_endpoint_row(
        created_row,
        flow_code=str(flow["CODE"]),
        flow_name=str(flow["NAME"]),
    )
    result["plain_secret"] = plain_secret
    return result


@service
@requires_menu("integrations")
def update_webhook_endpoint(
    ctx: Ctx,
    endpoint_id: int,
    payload: WebhookEndpointUpdateDTO | Mapping[str, Any],
) -> dict[str, Any]:
    """Cập nhật cấu hình cổng Inbound Webhook (kiểm tra ROW_VERSION, không lộ secret)."""
    engine = get_recon_engine()
    _require_webhook_editor(ctx, engine)

    dto = (
        payload
        if isinstance(payload, WebhookEndpointUpdateDTO)
        else WebhookEndpointUpdateDTO.model_validate(dict(payload))
    )
    now = utc_now_naive()

    with engine.begin() as conn:
        existing = _load_endpoint_or_404(conn, endpoint_id)
        curr_ver = int(existing["ROW_VERSION"] or 1)
        if dto.row_version is not None and dto.row_version != curr_ver:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu cổng Webhook đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi lưu.",
            )

        target_flow_id = dto.flow_id if dto.flow_id is not None else int(existing["FLOW_ID"])
        flow = _verify_flow_exists(conn, target_flow_id)

        new_ver = curr_ver + 1
        updates: dict[str, Any] = {
            "UPDATED_BY": ctx.username,
            "UPDATED_AT": now,
            "ROW_VERSION": new_ver,
        }
        if dto.name is not None:
            updates["NAME"] = dto.name
        if dto.flow_id is not None:
            updates["FLOW_ID"] = dto.flow_id
        if dto.auth_mode is not None:
            updates["AUTH_MODE"] = dto.auth_mode
        if dto.secret is not None:
            updates["SECRET_ENC"] = encrypt_secret(dto.secret)
        if dto.signature_header is not None:
            updates["SIGNATURE_HEADER"] = dto.signature_header
        if dto.timestamp_header is not None:
            updates["TIMESTAMP_HEADER"] = dto.timestamp_header
        if dto.max_payload_bytes is not None:
            updates["MAX_PAYLOAD_BYTES"] = dto.max_payload_bytes
        if dto.is_active is not None:
            updates["IS_ACTIVE"] = "Y" if dto.is_active else "N"

        upd_res = conn.execute(
            recon_webhook_endpoint.update()
            .where(
                recon_webhook_endpoint.c.ID == int(endpoint_id),
                recon_webhook_endpoint.c.ROW_VERSION == curr_ver,
            )
            .values(**updates)
        )
        if upd_res.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Dữ liệu cổng Webhook đã được thay đổi bởi phiên khác. Vui lòng tải lại trước khi lưu.",
            )

        old_audit = {
            "name": str(existing["NAME"]),
            "flow_id": int(existing["FLOW_ID"]),
            "auth_mode": str(existing["AUTH_MODE"]),
            "signature_header": str(existing["SIGNATURE_HEADER"]),
            "timestamp_header": str(existing["TIMESTAMP_HEADER"]),
            "max_payload_bytes": int(existing["MAX_PAYLOAD_BYTES"]),
            "is_active": str(existing["IS_ACTIVE"]).upper() == "Y",
            "row_version": curr_ver,
        }
        updated_row = _load_endpoint_or_404(conn, endpoint_id)
        new_audit = {
            "name": str(updated_row["NAME"]),
            "flow_id": int(updated_row["FLOW_ID"]),
            "auth_mode": str(updated_row["AUTH_MODE"]),
            "signature_header": str(updated_row["SIGNATURE_HEADER"]),
            "timestamp_header": str(updated_row["TIMESTAMP_HEADER"]),
            "max_payload_bytes": int(updated_row["MAX_PAYLOAD_BYTES"]),
            "is_active": str(updated_row["IS_ACTIVE"]).upper() == "Y",
            "secret_updated": dto.secret is not None,
            "row_version": new_ver,
        }
        write_audit_log(
            conn,
            "RECON_WEBHOOK_ENDPOINT",
            int(endpoint_id),
            "UPDATE",
            ctx.username,
            old_data=old_audit,
            new_data=new_audit,
            now=now,
        )

    return _serialize_endpoint_row(
        updated_row,
        flow_code=str(flow["CODE"]),
        flow_name=str(flow["NAME"]),
    )


@service
@requires_menu("integrations")
def rotate_webhook_secret(
    ctx: Ctx,
    endpoint_id: int,
    *,
    new_secret: str | None = None,
) -> dict[str, Any]:
    """Xoay khóa bí mật Inbound Webhook, ghi audit và trả khóa mới duy nhất 1 lần."""
    engine = get_recon_engine()
    _require_webhook_editor(ctx, engine)

    if new_secret is not None and new_secret != "":
        if not new_secret.strip() or len(new_secret) < 8:
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Khóa bí mật mới phải dài tối thiểu 8 ký tự.")
        plain_secret = new_secret
    else:
        plain_secret = generate_webhook_secret()

    secret_enc = encrypt_secret(plain_secret)
    now = utc_now_naive()

    with engine.begin() as conn:
        existing = _load_endpoint_or_404(conn, endpoint_id)
        new_ver = int(existing["ROW_VERSION"] or 1) + 1
        conn.execute(
            recon_webhook_endpoint.update()
            .where(recon_webhook_endpoint.c.ID == int(endpoint_id))
            .values(
                SECRET_ENC=secret_enc,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_ver,
            )
        )
        write_audit_log(
            conn,
            "RECON_WEBHOOK_ENDPOINT",
            int(endpoint_id),
            "ROTATE_SECRET",
            ctx.username,
            old_data={"code": str(existing["CODE"]), "row_version": int(existing["ROW_VERSION"] or 1)},
            new_data={"code": str(existing["CODE"]), "rotated": True, "row_version": new_ver},
            now=now,
        )
        updated_row = _load_endpoint_or_404(conn, endpoint_id)
        flow = _verify_flow_exists(conn, int(updated_row["FLOW_ID"]))

    result = _serialize_endpoint_row(
        updated_row,
        flow_code=str(flow["CODE"]),
        flow_name=str(flow["NAME"]),
    )
    result["plain_secret"] = plain_secret
    return result


@service
@requires_menu("integrations")
def list_webhook_inbox(
    ctx: Ctx,
    *,
    endpoint_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Tra cứu nhật ký sự kiện nhận được trong `RECON_WEBHOOK_INBOX` (header đã che)."""
    _ = ctx
    eff_limit = max(1, min(int(limit), 500))
    engine = get_recon_engine()

    stmt = (
        select(
            recon_webhook_inbox,
            recon_webhook_endpoint.c.CODE.label("ENDPOINT_CODE"),
            recon_webhook_endpoint.c.FLOW_ID.label("FLOW_ID"),
        )
        .select_from(
            recon_webhook_inbox.join(
                recon_webhook_endpoint,
                recon_webhook_endpoint.c.ID == recon_webhook_inbox.c.ENDPOINT_ID,
            )
        )
        .order_by(recon_webhook_inbox.c.RECEIVED_AT.desc(), recon_webhook_inbox.c.ID.desc())
        .limit(eff_limit)
    )
    if endpoint_id is not None:
        stmt = stmt.where(recon_webhook_inbox.c.ENDPOINT_ID == int(endpoint_id))
    if status is not None and status.strip():
        stmt = stmt.where(recon_webhook_inbox.c.STATUS == status.strip().upper())

    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()

    return [_serialize_inbox_row(r) for r in rows]


@service
@requires_menu("integrations")
def replay_webhook_inbox_item(
    ctx: Ctx,
    inbox_id: int,
    *,
    process_now: bool = False,
) -> dict[str, Any]:
    """Đưa bản ghi Inbox ở trạng thái `FAILED` về `PENDING` để phát lại kèm `RECON_AUDIT_LOG`."""
    engine = get_recon_engine()
    _require_webhook_editor(ctx, engine)
    now = utc_now_naive()

    with engine.begin() as conn:
        row = (
            conn.execute(
                select(
                    recon_webhook_inbox,
                    recon_webhook_endpoint.c.CODE.label("ENDPOINT_CODE"),
                    recon_webhook_endpoint.c.FLOW_ID.label("FLOW_ID"),
                )
                .select_from(
                    recon_webhook_inbox.join(
                        recon_webhook_endpoint,
                        recon_webhook_endpoint.c.ID == recon_webhook_inbox.c.ENDPOINT_ID,
                    )
                )
                .where(recon_webhook_inbox.c.ID == int(inbox_id))
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ServiceError(ErrorCode.WEBHOOK_NOT_FOUND, f"Không tìm thấy bản ghi Inbox id={inbox_id}.")

        curr_status = str(row["STATUS"]).upper()
        if curr_status != "FAILED":
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Chỉ cho phép phát lại bản ghi Inbox ở trạng thái FAILED (hiện tại: {curr_status}).",
            )

        new_retry_count = int(row["RETRY_COUNT"] or 0) + 1
        upd_replay = conn.execute(
            recon_webhook_inbox.update()
            .where(
                recon_webhook_inbox.c.ID == int(inbox_id),
                recon_webhook_inbox.c.STATUS == "FAILED",
            )
            .values(
                STATUS="PENDING",
                ERROR_MESSAGE=None,
                PROCESSED_AT=None,
                LOCKED_BY=None,
                LOCKED_AT=None,
                RETRY_COUNT=new_retry_count,
            )
        )
        if upd_replay.rowcount != 1:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Trạng thái bản ghi Inbox đã thay đổi đồng thời, không thể phát lại.",
            )
        write_audit_log(
            conn,
            "RECON_WEBHOOK_INBOX",
            int(inbox_id),
            "REPLAY",
            ctx.username,
            old_data={"status": curr_status, "error_message": row.get("ERROR_MESSAGE")},
            new_data={"status": "PENDING", "retry_count": new_retry_count},
            now=now,
        )

    if process_now:
        process_pending_webhook_inbox(limit=1, engine=engine)

    with engine.connect() as conn:
        refreshed = (
            conn.execute(
                select(
                    recon_webhook_inbox,
                    recon_webhook_endpoint.c.CODE.label("ENDPOINT_CODE"),
                    recon_webhook_endpoint.c.FLOW_ID.label("FLOW_ID"),
                )
                .select_from(
                    recon_webhook_inbox.join(
                        recon_webhook_endpoint,
                        recon_webhook_endpoint.c.ID == recon_webhook_inbox.c.ENDPOINT_ID,
                    )
                )
                .where(recon_webhook_inbox.c.ID == int(inbox_id))
            )
            .mappings()
            .one()
        )
    return _serialize_inbox_row(refreshed)


# ---------------------------------------------------------------------------
# HTTP Receiver & Asynchronous Worker Processor
# ---------------------------------------------------------------------------


def load_active_endpoint_by_code(
    endpoint_code: str,
    *,
    engine: Engine | None = None,
) -> Mapping[Any, Any] | None:
    """Tra nhanh bản ghi endpoint đang hoạt động theo `CODE` (trả None nếu sai mã, 404 hoặc tạm khóa)."""
    code = str(endpoint_code or "").strip()
    if not WEBHOOK_CODE_RE.match(code):
        return None
    eng = engine if engine is not None else get_recon_engine()
    with eng.connect() as conn:
        row = (
            conn.execute(select(recon_webhook_endpoint).where(recon_webhook_endpoint.c.CODE == code)).mappings().first()
        )
    if row is None or str(row["IS_ACTIVE"]).upper() != "Y":
        return None
    return row


def receive_inbound_webhook(
    endpoint_code: str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    source_ip: str | None = None,
    content_length: int | None = None,
    now_ts: int | None = None,
    engine: Engine | None = None,
    preloaded_endpoint: Mapping[Any, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Xác thực chữ ký/token, kiểm tra kích thước & Idempotency-Key rồi ghi nhanh vào `RECON_WEBHOOK_INBOX`."""
    eng = engine if engine is not None else get_recon_engine()
    ep = (
        preloaded_endpoint
        if preloaded_endpoint is not None
        else load_active_endpoint_by_code(endpoint_code, engine=eng)
    )
    if ep is None or str(ep["IS_ACTIVE"]).upper() != "Y":
        return 404, {
            "ok": False,
            "code": str(ErrorCode.WEBHOOK_NOT_FOUND),
            "message": "Không tìm thấy cổng nhận Webhook hoặc cổng đang tạm khóa.",
        }

    max_bytes = min(int(ep["MAX_PAYLOAD_BYTES"] or DEFAULT_MAX_PAYLOAD_BYTES), MAX_ALLOWED_PAYLOAD_BYTES)
    if (content_length is not None and content_length > max_bytes) or len(raw_body) > max_bytes:
        return 413, {
            "ok": False,
            "code": str(ErrorCode.WEBHOOK_PAYLOAD_TOO_LARGE),
            "message": f"Kích thước payload vượt quá giới hạn cho phép ({max_bytes} bytes).",
        }

    headers_ci = {str(k).lower(): str(v) for k, v in headers.items()}
    plain_secret = decrypt_secret(str(ep["SECRET_ENC"] or ""))
    auth_mode = str(ep["AUTH_MODE"]).upper()
    sig_header_name = str(ep["SIGNATURE_HEADER"] or DEFAULT_SIGNATURE_HEADER)
    ts_header_name = str(ep["TIMESTAMP_HEADER"] or DEFAULT_TIMESTAMP_HEADER)

    if auth_mode == "HMAC_SHA256":
        sig_val = headers_ci.get(sig_header_name.lower())
        ts_val = headers_ci.get(ts_header_name.lower())
        ok, err_reason = verify_webhook_hmac(
            plain_secret,
            raw_body,
            sig_val,
            ts_val,
            now_ts=now_ts,
        )
        if not ok:
            return 401, {
                "ok": False,
                "code": str(ErrorCode.WEBHOOK_SIGNATURE_INVALID),
                "message": err_reason or "Chữ ký HMAC không hợp lệ.",
            }
    elif auth_mode == "BEARER_TOKEN":
        auth_val = headers_ci.get("authorization")
        if not verify_bearer_token(plain_secret, auth_val):
            return 401, {
                "ok": False,
                "code": str(ErrorCode.WEBHOOK_SIGNATURE_INVALID),
                "message": "Bearer token không hợp lệ.",
            }
    else:
        return 401, {
            "ok": False,
            "code": str(ErrorCode.WEBHOOK_SIGNATURE_INVALID),
            "message": "Phương thức xác thực cổng Webhook không được hỗ trợ.",
        }

    try:
        decoded_text = raw_body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return 400, {
            "ok": False,
            "code": str(ErrorCode.VALIDATION_ERROR),
            "message": "Payload Webhook phải được mã hóa UTF-8 hợp lệ.",
        }

    raw_uid = headers_ci.get("idempotency-key") or headers_ci.get("x-event-id")
    event_uid = raw_uid.strip() if raw_uid and raw_uid.strip() else None
    if event_uid is not None and len(event_uid) > 128:
        return 400, {
            "ok": False,
            "code": str(ErrorCode.VALIDATION_ERROR),
            "message": "Idempotency-Key vượt quá độ dài tối đa 128 ký tự.",
        }

    ep_id = int(ep["ID"])
    if event_uid is not None:
        with eng.connect() as conn:
            existing_inbox = (
                conn.execute(
                    select(recon_webhook_inbox.c.ID, recon_webhook_inbox.c.STATUS).where(
                        recon_webhook_inbox.c.ENDPOINT_ID == ep_id,
                        recon_webhook_inbox.c.EVENT_UID == event_uid,
                    )
                )
                .mappings()
                .first()
            )
        if existing_inbox is not None:
            return 200, {
                "ok": True,
                "duplicate": True,
                "inbox_id": int(existing_inbox["ID"]),
                "status": str(existing_inbox["STATUS"]),
            }

    redacted_headers = redact_webhook_headers(headers)
    sig_lower = sig_header_name.lower()
    for hk in list(redacted_headers.keys()):
        if hk.lower() == sig_lower:
            redacted_headers[hk] = REDACTED_HEADER_VALUE

    payload_text: str | None = decoded_text
    storage_path_str: str | None = None
    if len(raw_body) > _INLINE_PAYLOAD_MAX_BYTES:
        settings = get_settings()
        wh_dir = Path(settings.RECON_STORAGE_DIR) / "webhooks"
        wh_dir.mkdir(parents=True, exist_ok=True)
        sha = hashlib.sha256(raw_body).hexdigest()
        target_file = wh_dir / f"{sha}.json"
        if not target_file.exists():
            tmp_file = wh_dir / f".tmp_{sha}_{secrets.token_hex(8)}"
            try:
                tmp_file.write_bytes(raw_body)
                try:
                    os.replace(tmp_file, target_file)
                except PermissionError:
                    if not (target_file.exists() and target_file.stat().st_size == len(raw_body)):
                        raise
            finally:
                tmp_file.unlink(missing_ok=True)
        payload_text = None
        storage_path_str = str(target_file)

    now = utc_now_naive()
    clean_ip = source_ip.strip()[:64] if source_ip and source_ip.strip() else None

    try:
        with eng.begin() as conn:
            res = conn.execute(
                recon_webhook_inbox.insert().values(
                    ENDPOINT_ID=ep_id,
                    EVENT_UID=event_uid,
                    HEADERS_REDACTED_JSON=redacted_headers,
                    PAYLOAD_TEXT=payload_text,
                    STORAGE_PATH=storage_path_str,
                    SOURCE_IP=clean_ip,
                    STATUS="PENDING",
                    RECEIVED_AT=now,
                    RETRY_COUNT=0,
                )
            )
            inbox_id = pk_from_insert(res)
    except IntegrityError:
        if event_uid is not None:
            with eng.connect() as conn:
                won = (
                    conn.execute(
                        select(recon_webhook_inbox.c.ID, recon_webhook_inbox.c.STATUS).where(
                            recon_webhook_inbox.c.ENDPOINT_ID == ep_id,
                            recon_webhook_inbox.c.EVENT_UID == event_uid,
                        )
                    )
                    .mappings()
                    .first()
                )
            if won is not None:
                return 200, {
                    "ok": True,
                    "duplicate": True,
                    "inbox_id": int(won["ID"]),
                    "status": str(won["STATUS"]),
                }
        raise

    return 202, {
        "ok": True,
        "duplicate": False,
        "inbox_id": inbox_id,
        "status": "PENDING",
    }


def _read_inbox_raw_payload(inbox_row: Mapping[Any, Any]) -> str | bytes:
    if inbox_row.get("PAYLOAD_TEXT") is not None:
        return str(inbox_row["PAYLOAD_TEXT"])
    raw_storage = inbox_row.get("STORAGE_PATH")
    if not raw_storage:
        raise ValueError("Bản ghi Webhook Inbox không có dữ liệu payload.")
    storage_root = Path(get_settings().RECON_STORAGE_DIR).resolve()
    resolved = Path(str(raw_storage)).resolve()
    if not resolved.is_relative_to(storage_root) or not resolved.is_file():
        raise ValueError("Đường dẫn tệp payload Webhook không hợp lệ hoặc không tồn tại.")
    return resolved.read_bytes()


def _extract_webhook_records(parsed_json: Any, source_config: Any) -> list[dict[str, Any]]:
    cfg_dict: dict[str, Any] = {}
    if isinstance(source_config, str):
        try:
            loaded = json.loads(source_config)
            if isinstance(loaded, dict):
                cfg_dict = loaded
        except Exception:
            cfg_dict = {}
    elif isinstance(source_config, Mapping):
        cfg_dict = dict(source_config)

    records_path = str(cfg_dict.get("records_json_path") or "$").strip() or "$"
    max_rows_raw = cfg_dict.get("max_rows")
    max_rows = int(max_rows_raw) if isinstance(max_rows_raw, int) and max_rows_raw > 0 else None

    if records_path.upper() in ("AUTO", "$AUTO"):
        try:
            _, auto_recs = discover_records_json_path(parsed_json)
            return auto_recs[:max_rows] if max_rows is not None else auto_recs
        except ValueError:
            if isinstance(parsed_json, Mapping):
                return [dict(parsed_json)]
            raise
    if records_path == "$" and isinstance(parsed_json, Mapping):
        return [dict(parsed_json)]
    return extract_records(parsed_json, records_path, max_rows=max_rows)


def process_pending_webhook_inbox(
    *,
    limit: int = 20,
    worker_id: str = "webhook-worker",
    engine: Engine | None = None,
) -> int:
    """Quét và xử lý bất đồng bộ các bản ghi `PENDING` trong `RECON_WEBHOOK_INBOX` qua `execute_flow_with_records`."""
    eff_limit = max(1, min(int(limit), 200))
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()
    stale_cutoff = now - timedelta(minutes=_STALE_INBOX_LOCK_MINUTES)

    claimed_ids: list[int] = []
    with eng.begin() as conn:
        # Phục hồi các bản ghi bị kẹt PROCESSING do worker cũ dừng đột ngột
        conn.execute(
            recon_webhook_inbox.update()
            .where(
                recon_webhook_inbox.c.STATUS == "PROCESSING",
                recon_webhook_inbox.c.LOCKED_AT < stale_cutoff,
            )
            .values(STATUS="PENDING", LOCKED_BY=None, LOCKED_AT=None)
        )

        candidates = [
            int(r[0])
            for r in conn.execute(
                select(recon_webhook_inbox.c.ID)
                .where(recon_webhook_inbox.c.STATUS == "PENDING")
                .order_by(recon_webhook_inbox.c.RECEIVED_AT.asc(), recon_webhook_inbox.c.ID.asc())
                .limit(eff_limit)
            ).all()
        ]
        for cand_id in candidates:
            upd = conn.execute(
                recon_webhook_inbox.update()
                .where(
                    recon_webhook_inbox.c.ID == cand_id,
                    recon_webhook_inbox.c.STATUS == "PENDING",
                )
                .values(
                    STATUS="PROCESSING",
                    LOCKED_BY=worker_id,
                    LOCKED_AT=now,
                )
            )
            if upd.rowcount == 1:
                claimed_ids.append(cand_id)

    if not claimed_ids:
        return 0

    with eng.connect() as conn:
        joined_rows = (
            conn.execute(
                select(
                    recon_webhook_inbox,
                    recon_webhook_endpoint.c.CODE.label("EP_CODE"),
                    recon_integration_flow.c.ID.label("FLOW_ROW_ID"),
                    recon_integration_flow.c.SOURCE_CONFIG_JSON.label("FLOW_SOURCE_CONFIG"),
                    recon_integration_flow.c.IS_ACTIVE.label("FLOW_IS_ACTIVE"),
                    recon_integration_flow.c.CREATED_BY.label("FLOW_CREATED_BY"),
                )
                .select_from(
                    recon_webhook_inbox.join(
                        recon_webhook_endpoint,
                        recon_webhook_endpoint.c.ID == recon_webhook_inbox.c.ENDPOINT_ID,
                    ).outerjoin(
                        recon_integration_flow,
                        recon_integration_flow.c.ID == recon_webhook_endpoint.c.FLOW_ID,
                    )
                )
                .where(recon_webhook_inbox.c.ID.in_(claimed_ids))
            )
            .mappings()
            .all()
        )
    by_id = {int(r["ID"]): r for r in joined_rows}

    handled_count = 0
    for inbox_id in claimed_ids:
        item = by_id.get(inbox_id)
        if item is None:
            continue
        handled_count += 1
        failed_batch_id: int | None = None

        try:
            if item.get("FLOW_ROW_ID") is None or str(item.get("FLOW_IS_ACTIVE") or "N").upper() != "Y":
                raise ValueError("Luồng tích hợp liên kết với Webhook không tồn tại hoặc đang bị vô hiệu hóa.")

            raw_payload = _read_inbox_raw_payload(item)
            parsed_json = parse_json_safe(raw_payload)
            records = _extract_webhook_records(parsed_json, item.get("FLOW_SOURCE_CONFIG"))

            ep_code = str(item["EP_CODE"])
            flow_id = int(item["FLOW_ROW_ID"])
            actor = str(item.get("FLOW_CREATED_BY") or f"webhook:{ep_code}")[:60]
            source_ref = f"webhook:{ep_code}:{item.get('EVENT_UID') or inbox_id}"[:200]

            flow_res = execute_flow_with_records(
                flow_id,
                records,
                actor=actor,
                source_type_override="WEBHOOK",
                source_ref=source_ref,
                engine=eng,
            )
            batch_id = int(flow_res["batch"]["id"])
            done_at = utc_now_naive()

            with eng.begin() as conn:
                conn.execute(
                    recon_webhook_inbox.update()
                    .where(recon_webhook_inbox.c.ID == inbox_id)
                    .values(
                        STATUS="PROCESSED",
                        BATCH_ID=batch_id,
                        ERROR_MESSAGE=None,
                        PROCESSED_AT=done_at,
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )

        except ServiceError as exc:
            if isinstance(exc.details, dict) and exc.details.get("batch_id") is not None:
                failed_batch_id = int(exc.details["batch_id"])
            with eng.begin() as conn_err:
                conn_err.execute(
                    recon_webhook_inbox.update()
                    .where(recon_webhook_inbox.c.ID == inbox_id)
                    .values(
                        STATUS="FAILED",
                        BATCH_ID=failed_batch_id,
                        ERROR_MESSAGE=str(exc.message)[:1000],
                        PROCESSED_AT=utc_now_naive(),
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
        except Exception as exc:
            with eng.begin() as conn_err:
                conn_err.execute(
                    recon_webhook_inbox.update()
                    .where(recon_webhook_inbox.c.ID == inbox_id)
                    .values(
                        STATUS="FAILED",
                        ERROR_MESSAGE=str(exc)[:1000],
                        PROCESSED_AT=utc_now_naive(),
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )

    return handled_count
