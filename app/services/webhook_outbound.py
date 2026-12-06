"""Service Outbound Webhook: CRUD đăng ký, Transactional Outbox, ký HMAC, chống SSRF & Exponential Backoff (Task 123)."""

from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, delete, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.logging import get_logger
from app.core.time import to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import recon_webhook_outbox, recon_webhook_subscription
from app.engine.ssrf_guard import (
    ResolverFn,
    SafeRedirectHandler,
    SSRFViolationError,
    validate_url,
)
from app.engine.webhook_sig import (
    compute_outbox_backoff_seconds,
    sign_webhook_payload,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.webhook import (
    WEBHOOK_EVENT_TYPES,
    WebhookSubscriptionCreateDTO,
    WebhookSubscriptionUpdateDTO,
    _validate_optional_secret,
)
from app.services import service
from app.services.perm import require_admin, requires_menu

logger = get_logger("webhook_outbound")

_MAX_SNIPPET_CHARS = 500
_MAX_RESPONSE_READ_BYTES = 4096
_STALE_SENDING_LOCK_MINUTES = 15
_SENSITIVE_PAYLOAD_SUBSTRINGS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "_enc",
    "api_key",
    "private_key",
    "authorization",
    "cookie",
)


def _is_sensitive_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(tok in lowered for tok in _SENSITIVE_PAYLOAD_SUBSTRINGS)


def _coerce_opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _sanitize_payload_value(value: Any) -> Any:
    """Loại bỏ trường nhạy cảm và chuẩn hóa kiểu JSON-safe trước khi ghi vào Outbox."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        text_val = format(value, "f")
        if "." in text_val:
            text_val = text_val.rstrip("0").rstrip(".")
        return text_val or "0"
    if isinstance(value, (datetime, date)):
        return to_iso(value)
    if isinstance(value, Mapping):
        clean_dict: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            if _is_sensitive_key(k_str):
                continue
            clean_dict[k_str] = _sanitize_payload_value(v)
        return clean_dict
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_payload_value(item) for item in value]
    return str(value)


def _serialize_subscription_row(row: Any, *, plain_secret: str | None = None) -> dict[str, Any]:
    events_raw = row["EVENTS_JSON"]
    filter_raw = row["FILTER_JSON"]
    has_sec = bool(row["SECRET_ENC"])
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "code": str(row["CODE"]),
        "name": str(row["NAME"]),
        "description": row["DESCRIPTION"],
        "target_url": str(row["TARGET_URL"]),
        "events": list(events_raw) if isinstance(events_raw, list) else [],
        "event_filter": dict(filter_raw) if isinstance(filter_raw, dict) else None,
        "has_secret": has_sec,
        "secret_status": "Đã cấu hình (••••)" if has_sec else "Chưa cấu hình",
        "timeout_sec": int(row["TIMEOUT_SEC"] or 10),
        "max_retries": int(row["MAX_RETRIES"] if row["MAX_RETRIES"] is not None else 5),
        "allow_private_net": str(row["ALLOW_PRIVATE_NET"]).upper() == "Y",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
        "ext_attrs": row.get("EXT_ATTRS") if hasattr(row, "get") else row["EXT_ATTRS"],
    }
    if plain_secret is not None:
        out["plain_secret"] = plain_secret
    return out


def _serialize_outbox_row(row: Any, sub_info: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": int(row["ID"]),
        "subscription_id": int(row["SUBSCRIPTION_ID"]),
        "event_type": str(row["EVENT_TYPE"]),
        "event_key": row["EVENT_KEY"],
        "payload": row["PAYLOAD_JSON"],
        "status": str(row["STATUS"]),
        "attempt_count": int(row["ATTEMPT_COUNT"] or 0),
        "next_retry_at": to_iso(row["NEXT_RETRY_AT"]),
        "last_http_status": int(row["LAST_HTTP_STATUS"]) if row["LAST_HTTP_STATUS"] is not None else None,
        "last_response_snippet": row["LAST_RESPONSE_SNIPPET"],
        "last_error": row["LAST_ERROR"],
        "created_at": to_iso(row["CREATED_AT"]),
        "delivered_at": to_iso(row["DELIVERED_AT"]),
    }
    if sub_info is not None:
        out["subscription_code"] = sub_info.get("code")
        out["subscription_name"] = sub_info.get("name")
        out["target_url"] = sub_info.get("target_url")
    return out


def _load_subscription_or_404(conn: Connection, sub_id: int) -> Any:
    row = (
        conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == int(sub_id)))
        .mappings()
        .first()
    )
    if row is None:
        raise ServiceError(
            ErrorCode.WEBHOOK_NOT_FOUND,
            f"Không tìm thấy đăng ký Outbound Webhook với id={sub_id}.",
        )
    return row


def _enforce_ssrf_guard(
    url: str,
    *,
    allow_private_net: bool,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
) -> None:
    try:
        validate_url(
            url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, f"URL đích bị chặn bởi chính sách chống SSRF: {exc}") from exc


def _matches_subscription_filter(
    filter_obj: Any,
    *,
    template_id: int | None,
    dataset_id: int | None,
) -> bool:
    if not isinstance(filter_obj, Mapping) or not filter_obj:
        return True

    allowed_tids: set[int] = set()
    if filter_obj.get("template_id") is not None:
        allowed_tids.add(int(filter_obj["template_id"]))
    if isinstance(filter_obj.get("template_ids"), list):
        for tid in filter_obj["template_ids"]:
            if tid is not None:
                allowed_tids.add(int(tid))
    if allowed_tids and (template_id is None or int(template_id) not in allowed_tids):
        return False

    allowed_dids: set[int] = set()
    if filter_obj.get("dataset_id") is not None:
        allowed_dids.add(int(filter_obj["dataset_id"]))
    if isinstance(filter_obj.get("dataset_ids"), list):
        for did in filter_obj["dataset_ids"]:
            if did is not None:
                allowed_dids.add(int(did))
    if allowed_dids and (dataset_id is None or int(dataset_id) not in allowed_dids):
        return False

    return True


def _send_signed_http_post(
    *,
    target_url: str,
    secret_plain: str | None,
    event_type: str,
    delivery_id: str,
    payload_obj: Any,
    now_utc: datetime,
    timeout_sec: int,
    allow_private_net: bool,
    allow_loopback_for_test: bool = False,
    opener: Any | None = None,
    resolver: ResolverFn | None = None,
) -> tuple[bool, int | None, str | None, str | None, bool]:
    """Thực thi HTTP POST có ký HMAC và kiểm tra chống SSRF.

    Trả về: (ok_2xx, http_status, response_snippet_500, error_msg, is_ssrf_blocked).
    """
    try:
        validate_url(
            target_url,
            allow_private_net=allow_private_net,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        return False, None, None, f"SSRF_BLOCKED: {exc}", True

    raw_body = json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ts_unix = int(now_utc.replace(tzinfo=timezone.utc).timestamp())

    headers: dict[str, str] = {
        "Content-Type": "application/json; charset=utf-8",
        "X-ReconHub-Event": event_type,
        "X-ReconHub-Timestamp": str(ts_unix),
        "X-ReconHub-Delivery-Id": delivery_id,
        "User-Agent": "ReconHub-Webhook/1.0",
    }
    if secret_plain:
        headers["X-ReconHub-Signature"] = sign_webhook_payload(secret_plain, ts_unix, raw_body)

    req = urllib.request.Request(target_url, data=raw_body, headers=headers, method="POST")
    eff_opener = (
        opener
        if opener is not None
        else urllib.request.build_opener(
            SafeRedirectHandler(
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
            )
        )
    )

    try:
        with eff_opener.open(req, timeout=max(1, int(timeout_sec))) as resp:
            status_code = int(getattr(resp, "status", None) or resp.getcode())
            resp_bytes = resp.read(_MAX_RESPONSE_READ_BYTES)
            snippet = resp_bytes.decode("utf-8", errors="replace")[:_MAX_SNIPPET_CHARS]
            if 200 <= status_code <= 299:
                return True, status_code, snippet, None, False
            return False, status_code, snippet, f"HTTP {status_code}", False
    except SSRFViolationError as exc:
        return False, None, None, f"SSRF_BLOCKED: {exc}", True
    except urllib.error.HTTPError as exc:
        status_code = int(exc.code)
        snippet_err: str | None = None
        try:
            err_bytes = exc.read(_MAX_RESPONSE_READ_BYTES)
            snippet_err = err_bytes.decode("utf-8", errors="replace")[:_MAX_SNIPPET_CHARS]
        except Exception:
            snippet_err = None
        return False, status_code, snippet_err, f"HTTP {status_code}: {exc.reason}", False
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, SSRFViolationError):
            return False, None, None, f"SSRF_BLOCKED: {exc.reason}", True
        return False, None, None, f"Lỗi kết nối mạng: {exc.reason}", False
    except Exception as exc:
        return False, None, None, f"Lỗi gửi HTTP: {exc}", False


# ---------------------------------------------------------------------------
# Public @service Endpoints (RBAC: integrations menu to view, ADMIN to mutate)
# ---------------------------------------------------------------------------


@service
@requires_menu("integrations")
def list_webhook_subscriptions(
    ctx: Ctx,
    *,
    include_inactive: bool = True,
) -> list[dict[str, Any]]:
    """Liệt kê danh sách đăng ký Outbound Webhook (không bao giờ trả về secret)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        stmt = select(recon_webhook_subscription).order_by(recon_webhook_subscription.c.CODE.asc())
        if not include_inactive:
            stmt = stmt.where(recon_webhook_subscription.c.IS_ACTIVE == "Y")
        rows = conn.execute(stmt).mappings().all()
        return [_serialize_subscription_row(r) for r in rows]


@service
@requires_menu("integrations")
def get_webhook_subscription(ctx: Ctx, sub_id: int) -> dict[str, Any]:
    """Xem chi tiết một đăng ký Outbound Webhook (ẩn hoàn toàn secret)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        row = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(row)


@service
@requires_menu("integrations")
def list_webhook_outbox(
    ctx: Ctx,
    *,
    subscription_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Liệt kê lịch sử hàng đợi Outbox kèm thông tin Subscription (0 N+1 query)."""
    _ = ctx
    eff_limit = max(1, min(int(limit), 500))
    engine = get_recon_engine()

    with engine.connect() as conn:
        stmt = (
            select(
                recon_webhook_outbox,
                recon_webhook_subscription.c.CODE.label("_SUB_CODE"),
                recon_webhook_subscription.c.NAME.label("_SUB_NAME"),
                recon_webhook_subscription.c.TARGET_URL.label("_SUB_URL"),
            )
            .join(
                recon_webhook_subscription,
                recon_webhook_subscription.c.ID == recon_webhook_outbox.c.SUBSCRIPTION_ID,
            )
            .order_by(recon_webhook_outbox.c.ID.desc())
            .limit(eff_limit)
        )
        if subscription_id is not None:
            stmt = stmt.where(recon_webhook_outbox.c.SUBSCRIPTION_ID == int(subscription_id))
        if status and status.strip():
            stmt = stmt.where(recon_webhook_outbox.c.STATUS == status.strip().upper())

        rows = conn.execute(stmt).mappings().all()
        return [
            _serialize_outbox_row(
                r,
                sub_info={
                    "code": r["_SUB_CODE"],
                    "name": r["_SUB_NAME"],
                    "target_url": r["_SUB_URL"],
                },
            )
            for r in rows
        ]


@service
@requires_menu("integrations")
def create_webhook_subscription(
    ctx: Ctx,
    payload: dict[str, Any] | WebhookSubscriptionCreateDTO,
    *,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Tạo đăng ký Outbound Webhook mới (chỉ ADMIN; kiểm tra chống SSRF; trả plain_secret duy nhất 1 lần)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    dto = payload if isinstance(payload, WebhookSubscriptionCreateDTO) else WebhookSubscriptionCreateDTO(**payload)

    _enforce_ssrf_guard(
        dto.target_url,
        allow_private_net=dto.allow_private_net,
        allow_loopback_for_test=allow_loopback_for_test,
        resolver=resolver,
    )

    plain_secret = dto.secret if dto.secret else secrets.token_hex(24)
    secret_enc = encrypt_secret(plain_secret)
    filter_dict = dto.event_filter.model_dump(exclude_none=True) if dto.event_filter is not None else None
    now = utc_now_naive()

    with engine.begin() as conn:
        dup = conn.execute(
            select(recon_webhook_subscription.c.ID).where(recon_webhook_subscription.c.CODE == dto.code)
        ).first()
        if dup is not None:
            raise ServiceError(
                ErrorCode.WEBHOOK_CODE_EXISTS,
                f"Mã Outbound Webhook '{dto.code}' đã tồn tại.",
            )

        try:
            res = conn.execute(
                recon_webhook_subscription.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    DESCRIPTION=None,
                    TARGET_URL=dto.target_url,
                    SECRET_ENC=secret_enc,
                    EVENTS_JSON=list(dto.events),
                    FILTER_JSON=filter_dict if filter_dict else None,
                    TIMEOUT_SEC=dto.timeout_sec,
                    MAX_RETRIES=dto.max_retries,
                    ALLOW_PRIVATE_NET="Y" if dto.allow_private_net else "N",
                    IS_ACTIVE="Y" if dto.is_active else "N",
                    CREATED_BY=ctx.username,
                    CREATED_AT=now,
                    UPDATED_BY=ctx.username,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        except IntegrityError as exc:
            raise ServiceError(
                ErrorCode.WEBHOOK_CODE_EXISTS,
                f"Mã Outbound Webhook '{dto.code}' đã tồn tại.",
            ) from exc

        sub_id = pk_from_insert(res)
        write_audit_log(
            conn,
            "RECON_WEBHOOK_SUBSCRIPTION",
            sub_id,
            "CREATE",
            ctx.username,
            new_data={
                "code": dto.code,
                "name": dto.name,
                "target_url": dto.target_url,
                "events": list(dto.events),
                "allow_private_net": dto.allow_private_net,
                "is_active": dto.is_active,
            },
            now=now,
        )
        row = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(row, plain_secret=plain_secret)


@service
@requires_menu("integrations")
def update_webhook_subscription(
    ctx: Ctx,
    sub_id: int,
    payload: dict[str, Any] | WebhookSubscriptionUpdateDTO,
    *,
    allow_loopback_for_test: bool = False,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Cập nhật đăng ký Outbound Webhook (chỉ ADMIN; kiểm tra lại SSRF và ROW_VERSION)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    raw_fields = set(payload.keys()) if isinstance(payload, dict) else set(payload.model_fields_set)
    dto = payload if isinstance(payload, WebhookSubscriptionUpdateDTO) else WebhookSubscriptionUpdateDTO(**payload)
    now = utc_now_naive()

    with engine.begin() as conn:
        row = _load_subscription_or_404(conn, sub_id)
        current_rv = int(row["ROW_VERSION"] or 1)
        if dto.row_version is not None and dto.row_version != current_rv:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Đăng ký Webhook đã được chỉnh sửa bởi người khác. Vui lòng tải lại trang.",
            )

        new_name = dto.name if dto.name is not None else str(row["NAME"])
        new_url = dto.target_url if dto.target_url is not None else str(row["TARGET_URL"])
        new_events = list(dto.events) if dto.events is not None else list(row["EVENTS_JSON"] or [])
        new_priv = (
            dto.allow_private_net
            if dto.allow_private_net is not None
            else (str(row["ALLOW_PRIVATE_NET"]).upper() == "Y")
        )
        new_timeout = dto.timeout_sec if dto.timeout_sec is not None else int(row["TIMEOUT_SEC"] or 10)
        new_retries = (
            dto.max_retries
            if dto.max_retries is not None
            else int(row["MAX_RETRIES"] if row["MAX_RETRIES"] is not None else 5)
        )
        new_active = ("Y" if dto.is_active else "N") if dto.is_active is not None else str(row["IS_ACTIVE"])

        if any(k in raw_fields for k in ("event_filter", "filter_json", "filters")):
            new_filter = dto.event_filter.model_dump(exclude_none=True) if dto.event_filter is not None else None
        else:
            new_filter = row["FILTER_JSON"]

        _enforce_ssrf_guard(
            new_url,
            allow_private_net=new_priv,
            allow_loopback_for_test=allow_loopback_for_test,
            resolver=resolver,
        )

        new_secret_enc = encrypt_secret(dto.secret) if dto.secret else row["SECRET_ENC"]
        new_rv = current_rv + 1

        conn.execute(
            recon_webhook_subscription.update()
            .where(recon_webhook_subscription.c.ID == int(sub_id))
            .values(
                NAME=new_name,
                TARGET_URL=new_url,
                SECRET_ENC=new_secret_enc,
                EVENTS_JSON=new_events,
                FILTER_JSON=new_filter if new_filter else None,
                TIMEOUT_SEC=new_timeout,
                MAX_RETRIES=new_retries,
                ALLOW_PRIVATE_NET="Y" if new_priv else "N",
                IS_ACTIVE=new_active,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_rv,
            )
        )

        write_audit_log(
            conn,
            "RECON_WEBHOOK_SUBSCRIPTION",
            sub_id,
            "UPDATE",
            ctx.username,
            old_data={
                "name": str(row["NAME"]),
                "target_url": str(row["TARGET_URL"]),
                "events": list(row["EVENTS_JSON"] or []),
                "allow_private_net": str(row["ALLOW_PRIVATE_NET"]) == "Y",
                "is_active": str(row["IS_ACTIVE"]),
            },
            new_data={
                "name": new_name,
                "target_url": new_url,
                "events": new_events,
                "allow_private_net": new_priv,
                "is_active": new_active,
                "secret_updated": bool(dto.secret),
            },
            now=now,
        )
        updated = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(updated)


@service
@requires_menu("integrations")
def delete_webhook_subscription(ctx: Ctx, sub_id: int) -> dict[str, Any]:
    """Xóa đăng ký Outbound Webhook và dọn hàng đợi Outbox liên quan (chỉ ADMIN)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = utc_now_naive()

    with engine.begin() as conn:
        row = _load_subscription_or_404(conn, sub_id)
        conn.execute(delete(recon_webhook_outbox).where(recon_webhook_outbox.c.SUBSCRIPTION_ID == int(sub_id)))
        conn.execute(delete(recon_webhook_subscription).where(recon_webhook_subscription.c.ID == int(sub_id)))
        write_audit_log(
            conn,
            "RECON_WEBHOOK_SUBSCRIPTION",
            sub_id,
            "DELETE",
            ctx.username,
            old_data={
                "code": str(row["CODE"]),
                "target_url": str(row["TARGET_URL"]),
            },
            now=now,
        )
    return {"deleted_id": int(sub_id), "code": str(row["CODE"])}


@service
@requires_menu("integrations")
def rotate_subscription_secret(
    ctx: Ctx,
    sub_id: int,
    *,
    new_secret: str | None = None,
) -> dict[str, Any]:
    """Xoay khóa bí mật ký HMAC cho Outbound Webhook (chỉ ADMIN; trả plain_secret duy nhất 1 lần)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    validated_custom = _validate_optional_secret(new_secret)
    plain_secret = validated_custom if validated_custom else secrets.token_hex(24)
    secret_enc = encrypt_secret(plain_secret)
    now = utc_now_naive()

    with engine.begin() as conn:
        row = _load_subscription_or_404(conn, sub_id)
        new_rv = int(row["ROW_VERSION"] or 1) + 1
        conn.execute(
            recon_webhook_subscription.update()
            .where(recon_webhook_subscription.c.ID == int(sub_id))
            .values(
                SECRET_ENC=secret_enc,
                UPDATED_BY=ctx.username,
                UPDATED_AT=now,
                ROW_VERSION=new_rv,
            )
        )
        write_audit_log(
            conn,
            "RECON_WEBHOOK_SUBSCRIPTION",
            sub_id,
            "ROTATE_SECRET",
            ctx.username,
            new_data={"code": str(row["CODE"]), "row_version": new_rv},
            now=now,
        )
        updated = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(updated, plain_secret=plain_secret)


@service
@requires_menu("integrations")
def retry_outbox_item(ctx: Ctx, outbox_id: int) -> dict[str, Any]:
    """Đặt lại một bản tin Outbox (DEAD_LETTER / PENDING) để gửi lại ngay lập tức (chỉ ADMIN)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = utc_now_naive()

    with engine.begin() as conn:
        ob = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.ID == int(outbox_id)))
            .mappings()
            .first()
        )
        if ob is None:
            raise ServiceError(ErrorCode.WEBHOOK_NOT_FOUND, f"Không tìm thấy bản tin Outbox id={outbox_id}.")
        prev_status = str(ob["STATUS"]).upper()
        if prev_status == "SENDING":
            raise ServiceError(ErrorCode.CONFLICT, f"Bản tin Outbox #{outbox_id} đang được worker gửi.")

        conn.execute(
            recon_webhook_outbox.update()
            .where(recon_webhook_outbox.c.ID == int(outbox_id))
            .values(
                STATUS="PENDING",
                ATTEMPT_COUNT=0,
                NEXT_RETRY_AT=None,
                LAST_ERROR=None,
                DELIVERED_AT=None,
                LOCKED_BY=None,
                LOCKED_AT=None,
            )
        )
        write_audit_log(
            conn,
            "RECON_WEBHOOK_OUTBOX",
            outbox_id,
            "RETRY",
            ctx.username,
            old_data={"status": prev_status, "attempt_count": int(ob["ATTEMPT_COUNT"] or 0)},
            new_data={"status": "PENDING", "attempt_count": 0},
            now=now,
        )
        updated = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.ID == int(outbox_id)))
            .mappings()
            .one()
        )
        return _serialize_outbox_row(updated)


@service
@requires_menu("integrations")
def ping_webhook_subscription(
    ctx: Ctx,
    sub_id: int,
    *,
    allow_loopback_for_test: bool = False,
    opener: Any | None = None,
    resolver: ResolverFn | None = None,
) -> dict[str, Any]:
    """Gửi bản tin thử nghiệm WEBHOOK_PING có ký HMAC tới đích đã đăng ký (chỉ ADMIN)."""
    engine = get_recon_engine()
    require_admin(ctx, engine)
    now = utc_now_naive()

    with engine.connect() as conn:
        sub = _load_subscription_or_404(conn, sub_id)

    target_url = str(sub["TARGET_URL"])
    allow_priv = str(sub["ALLOW_PRIVATE_NET"]).upper() == "Y"
    secret_plain = decrypt_secret(str(sub["SECRET_ENC"])) if sub["SECRET_ENC"] else None
    ping_key = f"ping-{sub_id}-{int(now.replace(tzinfo=timezone.utc).timestamp())}"
    envelope = {
        "event_type": "WEBHOOK_PING",
        "event_key": ping_key,
        "emitted_at": to_iso(now),
        "data": {
            "ping": True,
            "subscription_code": str(sub["CODE"]),
            "triggered_by": ctx.username,
        },
    }

    ok_2xx, http_status, snippet, err_msg, is_ssrf = _send_signed_http_post(
        target_url=target_url,
        secret_plain=secret_plain,
        event_type="WEBHOOK_PING",
        delivery_id=ping_key,
        payload_obj=envelope,
        now_utc=now,
        timeout_sec=int(sub["TIMEOUT_SEC"] or 10),
        allow_private_net=allow_priv,
        allow_loopback_for_test=allow_loopback_for_test,
        opener=opener,
        resolver=resolver,
    )
    if is_ssrf:
        raise ServiceError(ErrorCode.SSRF_BLOCKED, err_msg or "URL đích vi phạm chính sách chống SSRF.")

    with engine.begin() as conn:
        write_audit_log(
            conn,
            "RECON_WEBHOOK_SUBSCRIPTION",
            sub_id,
            "PING",
            ctx.username,
            new_data={
                "code": str(sub["CODE"]),
                "ok_delivery": ok_2xx,
                "http_status": http_status,
            },
            now=now,
        )

    return {
        "subscription_id": int(sub_id),
        "ok_delivery": ok_2xx,
        "http_status": http_status,
        "response_snippet": snippet,
        "error": err_msg,
    }


# ---------------------------------------------------------------------------
# Transactional Event Emitter & Background Worker Delivery Engine
# ---------------------------------------------------------------------------


def _emit_on_conn(
    conn: Connection,
    norm_event: str,
    event_key: str | None,
    payload: Mapping[str, Any],
    *,
    template_id: int | None,
    dataset_id: int | None,
    now: datetime,
) -> int:
    subs = (
        conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.IS_ACTIVE == "Y"))
        .mappings()
        .all()
    )
    if not subs:
        return 0

    eff_tid = template_id if template_id is not None else payload.get("template_id")
    eff_did = dataset_id if dataset_id is not None else payload.get("dataset_id")
    tid_int = _coerce_opt_int(eff_tid)
    did_int = _coerce_opt_int(eff_did)

    matching_sub_ids: list[int] = []
    for sub in subs:
        ev_list = sub["EVENTS_JSON"]
        if not isinstance(ev_list, list) or norm_event not in {str(e).upper() for e in ev_list}:
            continue
        if not _matches_subscription_filter(sub["FILTER_JSON"], template_id=tid_int, dataset_id=did_int):
            continue
        matching_sub_ids.append(int(sub["ID"]))

    if not matching_sub_ids:
        return 0

    sanitized_data = _sanitize_payload_value(payload)
    envelope = {
        "event_type": norm_event,
        "event_key": str(event_key)[:120] if event_key is not None else None,
        "emitted_at": to_iso(now),
        "data": sanitized_data,
    }

    rows_to_insert = [
        {
            "SUBSCRIPTION_ID": sid,
            "EVENT_TYPE": norm_event,
            "EVENT_KEY": str(event_key)[:120] if event_key is not None else None,
            "PAYLOAD_JSON": envelope,
            "STATUS": "PENDING",
            "ATTEMPT_COUNT": 0,
            "NEXT_RETRY_AT": None,
            "CREATED_AT": now,
        }
        for sid in matching_sub_ids
    ]
    conn.execute(recon_webhook_outbox.insert(), rows_to_insert)
    return len(rows_to_insert)


def emit_outbound_event(
    event_type: str,
    event_key: str | None,
    payload: Mapping[str, Any],
    *,
    template_id: int | None = None,
    dataset_id: int | None = None,
    conn: Connection | None = None,
    engine: Engine | None = None,
) -> int:
    """Phát sự kiện không ném ngoại lệ vào hàng đợi RECON_WEBHOOK_OUTBOX cho các Subscription khớp điều kiện."""
    try:
        norm_event = str(event_type or "").strip().upper()
        if norm_event not in WEBHOOK_EVENT_TYPES:
            logger.warning("webhook_unknown_event_type", event_type=event_type)
            return 0

        now = utc_now_naive()
        if conn is not None:
            if conn.in_transaction():
                with conn.begin_nested():
                    return _emit_on_conn(
                        conn,
                        norm_event,
                        event_key,
                        payload,
                        template_id=template_id,
                        dataset_id=dataset_id,
                        now=now,
                    )
            with conn.begin():
                return _emit_on_conn(
                    conn,
                    norm_event,
                    event_key,
                    payload,
                    template_id=template_id,
                    dataset_id=dataset_id,
                    now=now,
                )

        eng = engine if engine is not None else get_recon_engine()
        with eng.begin() as own_conn:
            return _emit_on_conn(
                own_conn,
                norm_event,
                event_key,
                payload,
                template_id=template_id,
                dataset_id=dataset_id,
                now=now,
            )
    except Exception as exc:
        logger.warning("webhook_emit_failed", event_type=event_type, event_key=event_key, error=str(exc))
        return 0


def deliver_pending_outbox(
    *,
    limit: int = 20,
    now_utc: datetime | None = None,
    allow_loopback_for_test: bool = False,
    opener: Any | None = None,
    resolver: ResolverFn | None = None,
    engine: Engine | None = None,
) -> dict[str, int]:
    """Worker quét và gửi các bản tin Outbox đến hạn, ký HMAC-SHA256 và áp lịch retry lũy tiến."""
    eng = engine if engine is not None else get_recon_engine()
    eff_now = now_utc if now_utc is not None else utc_now_naive()
    eff_limit = max(1, min(int(limit), 200))
    worker_id = f"outbox-{uuid.uuid4().hex[:8]}"

    claimed_rows: list[dict[str, Any]] = []
    stale_cutoff = eff_now - timedelta(minutes=_STALE_SENDING_LOCK_MINUTES)

    with eng.begin() as conn:
        # Phục hồi các dòng SENDING bị treo quá 15 phút
        conn.execute(
            recon_webhook_outbox.update()
            .where(recon_webhook_outbox.c.STATUS == "SENDING")
            .where(
                or_(
                    recon_webhook_outbox.c.LOCKED_AT.is_(None),
                    recon_webhook_outbox.c.LOCKED_AT < stale_cutoff,
                )
            )
            .values(STATUS="PENDING", LOCKED_BY=None, LOCKED_AT=None)
        )

        cand_ids = [
            int(r[0])
            for r in conn.execute(
                select(recon_webhook_outbox.c.ID)
                .where(recon_webhook_outbox.c.STATUS == "PENDING")
                .where(
                    or_(
                        recon_webhook_outbox.c.NEXT_RETRY_AT.is_(None),
                        recon_webhook_outbox.c.NEXT_RETRY_AT <= eff_now,
                    )
                )
                .order_by(recon_webhook_outbox.c.CREATED_AT.asc(), recon_webhook_outbox.c.ID.asc())
                .limit(eff_limit)
            ).all()
        ]

        claimed_ids: list[int] = []
        for cid in cand_ids:
            upd = conn.execute(
                recon_webhook_outbox.update()
                .where(recon_webhook_outbox.c.ID == cid)
                .where(recon_webhook_outbox.c.STATUS == "PENDING")
                .values(STATUS="SENDING", LOCKED_BY=worker_id, LOCKED_AT=eff_now)
            )
            if (upd.rowcount or 0) == 1:
                claimed_ids.append(cid)

        if claimed_ids:
            for id_chunk in chunked_ints(claimed_ids):
                rows = (
                    conn.execute(
                        select(recon_webhook_outbox)
                        .where(recon_webhook_outbox.c.ID.in_(id_chunk))
                        .order_by(recon_webhook_outbox.c.CREATED_AT.asc(), recon_webhook_outbox.c.ID.asc())
                    )
                    .mappings()
                    .all()
                )
                claimed_rows.extend(dict(r) for r in rows)

    if not claimed_rows:
        return {"claimed": 0, "delivered": 0, "retried": 0, "dead_letter": 0}

    # Nạp hàng loạt Subscription liên quan (0 N+1 query)
    sub_ids = {int(r["SUBSCRIPTION_ID"]) for r in claimed_rows}
    subs_by_id: dict[int, dict[str, Any]] = {}
    with eng.connect() as conn:
        for sid_chunk in chunked_ints(sub_ids):
            srows = (
                conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID.in_(sid_chunk)))
                .mappings()
                .all()
            )
            for sr in srows:
                subs_by_id[int(sr["ID"])] = dict(sr)

    delivered = 0
    retried = 0
    dead_letter = 0

    for ob in claimed_rows:
        ob_id = int(ob["ID"])
        sub = subs_by_id.get(int(ob["SUBSCRIPTION_ID"]))
        prev_attempts = int(ob["ATTEMPT_COUNT"] or 0)
        new_attempt = prev_attempts + 1

        if sub is None or str(sub["IS_ACTIVE"]).upper() != "Y":
            with eng.begin() as conn:
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="DEAD_LETTER",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LAST_ERROR="Subscription không tồn tại hoặc đã bị vô hiệu hóa.",
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
            dead_letter += 1
            continue

        try:
            secret_plain = decrypt_secret(str(sub["SECRET_ENC"])) if sub.get("SECRET_ENC") else None
        except Exception:
            with eng.begin() as conn:
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="DEAD_LETTER",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LAST_ERROR="Không thể giải mã khóa bí mật Subscription (vui lòng xoay lại secret).",
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
            dead_letter += 1
            continue
        allow_priv = str(sub["ALLOW_PRIVATE_NET"]).upper() == "Y"
        max_retries = int(sub["MAX_RETRIES"] if sub["MAX_RETRIES"] is not None else 5)
        timeout_sec = int(sub["TIMEOUT_SEC"] or 10)

        ok_2xx, http_status, snippet, err_msg, is_ssrf = _send_signed_http_post(
            target_url=str(sub["TARGET_URL"]),
            secret_plain=secret_plain,
            event_type=str(ob["EVENT_TYPE"]),
            delivery_id=str(ob_id),
            payload_obj=ob["PAYLOAD_JSON"],
            now_utc=eff_now,
            timeout_sec=timeout_sec,
            allow_private_net=allow_priv,
            allow_loopback_for_test=allow_loopback_for_test,
            opener=opener,
            resolver=resolver,
        )

        with eng.begin() as conn:
            if ok_2xx:
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="DELIVERED",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LAST_HTTP_STATUS=http_status,
                        LAST_RESPONSE_SNIPPET=snippet,
                        LAST_ERROR=None,
                        DELIVERED_AT=eff_now,
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
                delivered += 1
            elif is_ssrf or new_attempt >= max_retries:
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="DEAD_LETTER",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LAST_HTTP_STATUS=http_status,
                        LAST_RESPONSE_SNIPPET=snippet,
                        LAST_ERROR=(err_msg or "Vượt quá số lần thử tối đa")[:1000],
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
                dead_letter += 1
            else:
                backoff_sec = compute_outbox_backoff_seconds(new_attempt)
                next_retry = eff_now + timedelta(seconds=backoff_sec)
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="PENDING",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=next_retry,
                        LAST_HTTP_STATUS=http_status,
                        LAST_RESPONSE_SNIPPET=snippet,
                        LAST_ERROR=(err_msg or "Lỗi gửi webhook")[:1000],
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                    )
                )
                retried += 1

    return {
        "claimed": len(claimed_rows),
        "delivered": delivered,
        "retried": retried,
        "dead_letter": dead_letter,
    }
