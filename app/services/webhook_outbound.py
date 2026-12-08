"""Service Outbound Webhook: CRUD đăng ký, Transactional Outbox, ký HMAC, chống SSRF & Exponential Backoff (Task 123)."""

from __future__ import annotations

import base64
import json
import secrets
import urllib.error
import urllib.parse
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
from app.db.metadata import recon_api_connector, recon_webhook_outbox, recon_webhook_subscription
from app.engine.ssrf_guard import (
    ResolverFn,
    SafeRedirectHandler,
    SSRFViolationError,
    validate_url,
)
from app.engine.webhook_payload import (
    build_sample_preview_envelope,
    transform_outbound_payload,
    validate_payload_template,
)
from app.engine.webhook_sig import (
    compute_outbox_backoff_seconds,
    sign_webhook_payload,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.webhook import (
    _RESERVED_OUTBOUND_HEADERS_LOWER,
    OUTBOUND_PAYLOAD_MODES,
    WEBHOOK_EVENT_TYPES,
    OutboundDestAuthConfig,
    OutboundDestAuthType,
    OutboundPayloadMode,
    WebhookSubscriptionCreateDTO,
    WebhookSubscriptionUpdateDTO,
    _validate_optional_secret,
)
from app.services import service
from app.services.api_connector import load_connector_or_404, resolve_connector_outbound_headers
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


_RETRYABLE_4XX_CODES: frozenset[int] = frozenset({408, 425, 429})


def _encrypt_dest_auth_config(cfg: OutboundDestAuthConfig | None) -> str | None:
    if cfg is None:
        return None
    dumped = cfg.model_dump(exclude_none=True)
    if not dumped:
        return None
    return encrypt_secret(json.dumps(dumped, ensure_ascii=False))


def _decrypt_dest_auth_config(enc: str | None) -> OutboundDestAuthConfig | None:
    if not enc:
        return None
    raw_json = decrypt_secret(enc)
    loaded = json.loads(raw_json)
    if not isinstance(loaded, dict):
        return None
    return OutboundDestAuthConfig.model_validate(loaded)


def _encrypt_custom_headers(headers: dict[str, str] | None) -> str | None:
    if not headers:
        return None
    return encrypt_secret(json.dumps(headers, ensure_ascii=False))


def _decrypt_custom_headers(enc: str | None) -> dict[str, str]:
    if not enc:
        return {}
    raw_json = decrypt_secret(enc)
    loaded = json.loads(raw_json)
    if not isinstance(loaded, dict):
        return {}
    return {str(k): str(v) for k, v in loaded.items() if str(k).strip().lower() not in _RESERVED_OUTBOUND_HEADERS_LOWER}


def _safe_extract_dest_auth_summary(
    dest_auth_type: str,
    dest_auth_enc: str | None,
    custom_headers_enc: str | None,
    connector_code: str | None = None,
) -> tuple[bool, dict[str, Any], list[str]]:
    """Trích xuất siêu dữ liệu KHÔNG nhạy cảm của cấu hình xác thực đích để hiển thị lên UI."""
    has_dest_secret = False
    meta: dict[str, Any] = {}
    hdr_names: list[str] = []
    t_up = str(dest_auth_type or "NONE").upper()
    if t_up == "CONNECTOR":
        has_dest_secret = True
        if connector_code:
            meta["connector_code"] = connector_code
    elif dest_auth_enc:
        try:
            cfg = _decrypt_dest_auth_config(dest_auth_enc)
            if cfg is not None:
                if t_up == "API_KEY":
                    meta["header_name"] = cfg.header_name or "X-API-Key"
                    has_dest_secret = bool(cfg.api_key)
                elif t_up == "BEARER":
                    has_dest_secret = bool(cfg.token)
                elif t_up == "BASIC":
                    if cfg.username:
                        meta["username"] = cfg.username
                    has_dest_secret = bool(cfg.password)
        except Exception:
            has_dest_secret = False

    if custom_headers_enc:
        try:
            ch = _decrypt_custom_headers(custom_headers_enc)
            hdr_names = sorted(ch.keys())
        except Exception:
            hdr_names = []
    return has_dest_secret, meta, hdr_names


def _merge_url_query_params(url: str, extra_query: Mapping[str, str]) -> str:
    if not extra_query:
        return url
    sp = urllib.parse.urlsplit(url)
    existing = urllib.parse.parse_qsl(sp.query, keep_blank_values=True)
    existing_keys = {k for k, _ in existing}
    for qk, qv in extra_query.items():
        if qk not in existing_keys:
            existing.append((str(qk), str(qv)))
    new_q = urllib.parse.urlencode(existing)
    return urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path, new_q, sp.fragment))


def _serialize_subscription_row(
    row: Any,
    *,
    plain_secret: str | None = None,
    connector_code: str | None = None,
) -> dict[str, Any]:
    events_raw = row["EVENTS_JSON"]
    filter_raw = row["FILTER_JSON"]
    has_sec = bool(row["SECRET_ENC"])
    row_get = row.get if hasattr(row, "get") else lambda k, d=None: row[k] if k in row else d
    dest_auth_type = str(row_get("DEST_AUTH_TYPE") or "NONE").upper()
    raw_conn_id = row_get("API_CONNECTOR_ID")
    conn_id = int(raw_conn_id) if raw_conn_id is not None else None
    eff_conn_code = connector_code if connector_code is not None else row_get("_CONN_CODE")
    has_dest_sec, dest_meta, custom_hdr_names = _safe_extract_dest_auth_summary(
        dest_auth_type,
        row_get("DEST_AUTH_CONFIG_ENC"),
        row_get("CUSTOM_HEADERS_ENC"),
        str(eff_conn_code) if eff_conn_code else None,
    )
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
        "dest_auth_type": dest_auth_type,
        "api_connector_id": conn_id,
        "api_connector_code": str(eff_conn_code) if eff_conn_code else None,
        "has_dest_auth_secret": has_dest_sec,
        "dest_auth_meta": dest_meta,
        "custom_header_names": custom_hdr_names,
        "payload_mode": str(row_get("PAYLOAD_MODE") or "STANDARD").upper(),
        "payload_template": row_get("PAYLOAD_TEMPLATE"),
        "timeout_sec": int(row["TIMEOUT_SEC"] or 10),
        "max_retries": int(row["MAX_RETRIES"] if row["MAX_RETRIES"] is not None else 5),
        "allow_private_net": str(row["ALLOW_PRIVATE_NET"]).upper() == "Y",
        "is_active": str(row["IS_ACTIVE"]).upper() == "Y",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_by": str(row["UPDATED_BY"]),
        "updated_at": to_iso(row["UPDATED_AT"]),
        "row_version": int(row["ROW_VERSION"] or 1),
        "ext_attrs": row_get("EXT_ATTRS"),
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
    extra_headers: Mapping[str, str] | None = None,
    allow_loopback_for_test: bool = False,
    opener: Any | None = None,
    resolver: ResolverFn | None = None,
) -> tuple[bool, int | None, str | None, str | None, bool]:
    """Thực thi HTTP POST 2 lớp (Xác thực đích External + Chữ ký Standard Webhooks HMAC) và chống SSRF.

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

    headers: dict[str, str] = {}
    if extra_headers:
        for hk, hv in extra_headers.items():
            if str(hk).strip().lower() not in _RESERVED_OUTBOUND_HEADERS_LOWER:
                headers[str(hk)] = str(hv)

    headers.update(
        {
            "Content-Type": "application/json; charset=utf-8",
            "X-ReconHub-Event": event_type,
            "X-ReconHub-Timestamp": str(ts_unix),
            "X-ReconHub-Delivery-Id": delivery_id,
            "Webhook-Id": delivery_id,
            "Webhook-Timestamp": str(ts_unix),
            "User-Agent": "ReconHub-Webhook/1.0",
        }
    )
    if secret_plain:
        sig_val = sign_webhook_payload(secret_plain, ts_unix, raw_body)
        headers["X-ReconHub-Signature"] = sig_val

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


def _deliver_for_subscription(
    *,
    sub: Mapping[str, Any],
    connector_row: Mapping[str, Any] | None,
    db_url_key: str,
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
    """Giải quyết xác thực đích Lớp 1 (kèm reactive 401 token refresh cho CONNECTOR) + ký HMAC Lớp 2."""
    dest_auth_type = str(sub.get("DEST_AUTH_TYPE") or "NONE").upper()
    custom_hdrs = _decrypt_custom_headers(sub.get("CUSTOM_HEADERS_ENC"))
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

    def _build_layer1_auth(*, force_refresh: bool = False) -> tuple[dict[str, str], dict[str, str], bool]:
        hdrs: dict[str, str] = dict(custom_hdrs)
        qry: dict[str, str] = {}
        is_refreshable = False
        if dest_auth_type == "NONE":
            return hdrs, qry, False
        if dest_auth_type == "CONNECTOR":
            if connector_row is None:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Kết nối REST API gắn với Outbound Webhook không còn tồn tại.",
                )
            c_hdrs, c_qry, is_refreshable = resolve_connector_outbound_headers(
                connector_row,
                db_url_key=db_url_key,
                opener=eff_opener,
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                allow_loopback_for_test=allow_loopback_for_test,
                resolver=resolver,
                force_refresh=force_refresh,
            )
            hdrs = {**c_hdrs, **custom_hdrs}
            qry = c_qry
            return hdrs, qry, is_refreshable

        cfg = _decrypt_dest_auth_config(sub.get("DEST_AUTH_CONFIG_ENC"))
        if cfg is None:
            raise ServiceError(
                ErrorCode.VALIDATION_ERROR,
                f"Thiếu thông tin xác thực đích ({dest_auth_type}) cho Outbound Webhook.",
            )
        if dest_auth_type == "API_KEY" and cfg.api_key:
            hdrs[cfg.header_name or "X-API-Key"] = cfg.api_key
        elif dest_auth_type == "BEARER" and cfg.token:
            hdrs["Authorization"] = f"Bearer {cfg.token}"
        elif dest_auth_type == "BASIC" and cfg.username and cfg.password is not None:
            b64 = base64.b64encode(f"{cfg.username}:{cfg.password}".encode("utf-8")).decode("ascii")
            hdrs["Authorization"] = f"Basic {b64}"
        return hdrs, qry, False

    try:
        auth_hdrs, auth_qry, can_refresh_401 = _build_layer1_auth(force_refresh=False)
    except ServiceError as exc:
        return False, None, None, exc.message, False
    except Exception as exc:
        return False, None, None, f"Lỗi giải mã xác thực đích: {exc}", False

    payload_mode = str(sub.get("PAYLOAD_MODE") or "STANDARD").upper()
    payload_tpl_raw = sub.get("PAYLOAD_TEMPLATE")
    effective_payload: Any = payload_obj
    if payload_mode != "STANDARD" and isinstance(payload_obj, Mapping):
        try:
            effective_payload = transform_outbound_payload(
                payload_obj,
                payload_mode=payload_mode,
                payload_template=str(payload_tpl_raw) if payload_tpl_raw is not None else None,
            )
        except Exception as exc:
            return False, None, None, f"Lỗi biến đổi mẫu JSON Payload: {exc}", False

    base_target_url = str(sub["TARGET_URL"])
    final_url = _merge_url_query_params(base_target_url, auth_qry)
    ok_2xx, http_st, snippet, err_msg, is_ssrf = _send_signed_http_post(
        target_url=final_url,
        secret_plain=secret_plain,
        event_type=event_type,
        delivery_id=delivery_id,
        payload_obj=effective_payload,
        now_utc=now_utc,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private_net,
        extra_headers=auth_hdrs,
        allow_loopback_for_test=allow_loopback_for_test,
        opener=eff_opener,
        resolver=resolver,
    )
    if not ok_2xx and can_refresh_401 and http_st == 401:
        try:
            refreshed_hdrs, refreshed_qry, _ = _build_layer1_auth(force_refresh=True)
            retry_url = _merge_url_query_params(base_target_url, refreshed_qry)
            return _send_signed_http_post(
                target_url=retry_url,
                secret_plain=secret_plain,
                event_type=event_type,
                delivery_id=delivery_id,
                payload_obj=effective_payload,
                now_utc=now_utc,
                timeout_sec=timeout_sec,
                allow_private_net=allow_private_net,
                extra_headers=refreshed_hdrs,
                allow_loopback_for_test=allow_loopback_for_test,
                opener=eff_opener,
                resolver=resolver,
            )
        except Exception:
            return ok_2xx, http_st, snippet, err_msg, is_ssrf
    return ok_2xx, http_st, snippet, err_msg, is_ssrf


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
    """Liệt kê danh sách đăng ký Outbound Webhook (0 N+1 query, không bao giờ trả về secret)."""
    _ = ctx
    engine = get_recon_engine()
    with engine.connect() as conn:
        stmt = (
            select(
                recon_webhook_subscription,
                recon_api_connector.c.CODE.label("_CONN_CODE"),
            )
            .outerjoin(
                recon_api_connector,
                recon_api_connector.c.ID == recon_webhook_subscription.c.API_CONNECTOR_ID,
            )
            .order_by(recon_webhook_subscription.c.CODE.asc())
        )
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
        conn_code: str | None = None
        if row.get("API_CONNECTOR_ID") is not None:
            c_row = conn.execute(
                select(recon_api_connector.c.CODE).where(recon_api_connector.c.ID == int(row["API_CONNECTOR_ID"]))
            ).first()
            if c_row is not None:
                conn_code = str(c_row[0])
        return _serialize_subscription_row(row, connector_code=conn_code)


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
    dest_auth_enc = _encrypt_dest_auth_config(dto.dest_auth_config)
    custom_hdrs_enc = _encrypt_custom_headers(dto.custom_headers)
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

        conn_code_str: str | None = None
        if dto.dest_auth_type == "CONNECTOR" and dto.api_connector_id is not None:
            conn_row = load_connector_or_404(conn, dto.api_connector_id)
            conn_code_str = str(conn_row["CODE"])

        try:
            res = conn.execute(
                recon_webhook_subscription.insert().values(
                    CODE=dto.code,
                    NAME=dto.name,
                    DESCRIPTION=None,
                    TARGET_URL=dto.target_url,
                    SECRET_ENC=secret_enc,
                    DEST_AUTH_TYPE=dto.dest_auth_type,
                    API_CONNECTOR_ID=dto.api_connector_id if dto.dest_auth_type == "CONNECTOR" else None,
                    DEST_AUTH_CONFIG_ENC=dest_auth_enc if dto.dest_auth_type not in ("NONE", "CONNECTOR") else None,
                    CUSTOM_HEADERS_ENC=custom_hdrs_enc,
                    PAYLOAD_MODE=dto.payload_mode,
                    PAYLOAD_TEMPLATE=dto.payload_template if dto.payload_mode == "CUSTOM_JSON" else None,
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
                "dest_auth_type": dto.dest_auth_type,
                "api_connector_id": dto.api_connector_id,
                "custom_header_names": sorted((dto.custom_headers or {}).keys()),
                "payload_mode": dto.payload_mode,
                "events": list(dto.events),
                "allow_private_net": dto.allow_private_net,
                "is_active": dto.is_active,
            },
            now=now,
        )
        row = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(row, plain_secret=plain_secret, connector_code=conn_code_str)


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

        prev_dest_type: OutboundDestAuthType = str(row.get("DEST_AUTH_TYPE") or "NONE").upper()  # type: ignore[assignment]
        new_dest_type: OutboundDestAuthType = dto.dest_auth_type if dto.dest_auth_type is not None else prev_dest_type
        new_conn_id: int | None
        new_dest_auth_enc: str | None
        conn_code_upd: str | None = None

        if new_dest_type == "NONE":
            new_conn_id = None
            new_dest_auth_enc = None
        elif new_dest_type == "CONNECTOR":
            cand_cid = dto.api_connector_id if dto.api_connector_id is not None else row.get("API_CONNECTOR_ID")
            if cand_cid is None:
                raise ServiceError(
                    ErrorCode.VALIDATION_ERROR,
                    "Chế độ xác thực đích CONNECTOR yêu cầu chọn Kết nối REST API.",
                )
            new_conn_id = int(cand_cid)
            conn_row_upd = load_connector_or_404(conn, new_conn_id)
            conn_code_upd = str(conn_row_upd["CODE"])
            new_dest_auth_enc = None
        else:
            new_conn_id = None
            old_dest_cfg = (
                _decrypt_dest_auth_config(row.get("DEST_AUTH_CONFIG_ENC")) if prev_dest_type == new_dest_type else None
            )
            in_cfg = dto.dest_auth_config
            merged_cfg = OutboundDestAuthConfig(
                header_name=(
                    in_cfg.header_name
                    if (in_cfg and in_cfg.header_name)
                    else (old_dest_cfg.header_name if old_dest_cfg else None)
                ),
                api_key=(
                    in_cfg.api_key if (in_cfg and in_cfg.api_key) else (old_dest_cfg.api_key if old_dest_cfg else None)
                ),
                token=(in_cfg.token if (in_cfg and in_cfg.token) else (old_dest_cfg.token if old_dest_cfg else None)),
                username=(
                    in_cfg.username
                    if (in_cfg and in_cfg.username)
                    else (old_dest_cfg.username if old_dest_cfg else None)
                ),
                password=(
                    in_cfg.password
                    if (in_cfg and in_cfg.password)
                    else (old_dest_cfg.password if old_dest_cfg else None)
                ),
            )
            try:
                merged_cfg.validate_for_dest_auth_type(new_dest_type, require_secret=True)
            except ValueError as exc:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
            new_dest_auth_enc = _encrypt_dest_auth_config(merged_cfg)

        if "custom_headers" in raw_fields:
            new_custom_hdrs_enc = _encrypt_custom_headers(dto.custom_headers)
        else:
            new_custom_hdrs_enc = row.get("CUSTOM_HEADERS_ENC")

        prev_payload_mode: OutboundPayloadMode = str(row.get("PAYLOAD_MODE") or "STANDARD").upper()  # type: ignore[assignment]
        new_payload_mode: OutboundPayloadMode = (
            dto.payload_mode if dto.payload_mode is not None else prev_payload_mode
        )
        if new_payload_mode == "CUSTOM_JSON":
            cand_tpl = (
                dto.payload_template
                if ("payload_template" in raw_fields and dto.payload_template is not None)
                else row.get("PAYLOAD_TEMPLATE")
            )
            try:
                new_payload_tpl: str | None = validate_payload_template(str(cand_tpl or ""))
            except ValueError as exc:
                raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc
        else:
            new_payload_tpl = None

        new_rv = current_rv + 1

        conn.execute(
            recon_webhook_subscription.update()
            .where(recon_webhook_subscription.c.ID == int(sub_id))
            .values(
                NAME=new_name,
                TARGET_URL=new_url,
                SECRET_ENC=new_secret_enc,
                DEST_AUTH_TYPE=new_dest_type,
                API_CONNECTOR_ID=new_conn_id,
                DEST_AUTH_CONFIG_ENC=new_dest_auth_enc,
                CUSTOM_HEADERS_ENC=new_custom_hdrs_enc,
                PAYLOAD_MODE=new_payload_mode,
                PAYLOAD_TEMPLATE=new_payload_tpl,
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
                "dest_auth_type": prev_dest_type,
                "api_connector_id": row.get("API_CONNECTOR_ID"),
                "payload_mode": prev_payload_mode,
                "events": list(row["EVENTS_JSON"] or []),
                "allow_private_net": str(row["ALLOW_PRIVATE_NET"]) == "Y",
                "is_active": str(row["IS_ACTIVE"]),
            },
            new_data={
                "name": new_name,
                "target_url": new_url,
                "dest_auth_type": new_dest_type,
                "api_connector_id": new_conn_id,
                "payload_mode": new_payload_mode,
                "events": new_events,
                "allow_private_net": new_priv,
                "is_active": new_active,
                "secret_updated": bool(dto.secret),
            },
            now=now,
        )
        updated = _load_subscription_or_404(conn, sub_id)
        return _serialize_subscription_row(updated, connector_code=conn_code_upd)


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
        conn_row_ping: Any = None
        if str(sub.get("DEST_AUTH_TYPE") or "NONE").upper() == "CONNECTOR" and sub.get("API_CONNECTOR_ID") is not None:
            conn_row_ping = (
                conn.execute(
                    select(recon_api_connector).where(recon_api_connector.c.ID == int(sub["API_CONNECTOR_ID"]))
                )
                .mappings()
                .first()
            )

    allow_priv = str(sub["ALLOW_PRIVATE_NET"]).upper() == "Y"
    secret_plain = decrypt_secret(str(sub["SECRET_ENC"])) if sub["SECRET_ENC"] else None
    ping_key = f"ping-{sub_id}-{int(now.replace(tzinfo=timezone.utc).timestamp())}"
    sub_payload_mode = str(sub.get("PAYLOAD_MODE") or "STANDARD").upper()
    ping_data: dict[str, Any] = {
        "ping": True,
        "subscription_code": str(sub["CODE"]),
        "triggered_by": ctx.username,
    }
    if sub_payload_mode != "STANDARD":
        ev_list = sub.get("EVENTS_JSON")
        first_ev = str(ev_list[0]) if isinstance(ev_list, list) and ev_list else "INGEST_COMPLETED"
        sample_data = build_sample_preview_envelope(first_ev).get("data", {})
        if isinstance(sample_data, Mapping):
            ping_data = {**dict(sample_data), **ping_data}
    envelope = {
        "event_type": "WEBHOOK_PING",
        "event_key": ping_key,
        "emitted_at": to_iso(now),
        "data": ping_data,
    }

    ok_2xx, http_status, snippet, err_msg, is_ssrf = _deliver_for_subscription(
        sub=sub,
        connector_row=conn_row_ping,
        db_url_key=str(engine.url),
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


@service
@requires_menu("integrations")
def preview_outbound_payload(
    ctx: Ctx,
    *,
    payload_mode: str = "STANDARD",
    payload_template: str | None = None,
    sample_event_type: str = "INGEST_COMPLETED",
) -> dict[str, Any]:
    """Xem trước JSON Payload Outbound sau biến đổi với sự kiện mẫu (không gọi mạng)."""
    _ = ctx
    norm_mode = str(payload_mode or "STANDARD").strip().upper()
    if norm_mode not in OUTBOUND_PAYLOAD_MODES:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Chế độ định dạng Payload '{payload_mode}' không hợp lệ.")

    sample_env = build_sample_preview_envelope(sample_event_type)
    try:
        rendered = transform_outbound_payload(
            sample_env,
            payload_mode=norm_mode,
            payload_template=payload_template,
        )
    except ValueError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    return {
        "payload_mode": norm_mode,
        "sample_event_type": str(sample_env.get("event_type") or "INGEST_COMPLETED"),
        "rendered": rendered,
        "json_text": json.dumps(rendered, ensure_ascii=False, indent=2, default=str),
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

    # Nạp hàng loạt Subscription và API Connector liên quan (0 N+1 query)
    sub_ids = {int(r["SUBSCRIPTION_ID"]) for r in claimed_rows}
    subs_by_id: dict[int, dict[str, Any]] = {}
    conns_by_id: dict[int, dict[str, Any]] = {}
    with eng.connect() as conn:
        for sid_chunk in chunked_ints(sub_ids):
            srows = (
                conn.execute(select(recon_webhook_subscription).where(recon_webhook_subscription.c.ID.in_(sid_chunk)))
                .mappings()
                .all()
            )
            for sr in srows:
                subs_by_id[int(sr["ID"])] = dict(sr)
        conn_ids = {
            int(s["API_CONNECTOR_ID"])
            for s in subs_by_id.values()
            if str(s.get("DEST_AUTH_TYPE") or "NONE").upper() == "CONNECTOR" and s.get("API_CONNECTOR_ID") is not None
        }
        if conn_ids:
            for cid_chunk in chunked_ints(conn_ids):
                crows = (
                    conn.execute(select(recon_api_connector).where(recon_api_connector.c.ID.in_(cid_chunk)))
                    .mappings()
                    .all()
                )
                for cr in crows:
                    conns_by_id[int(cr["ID"])] = dict(cr)

    delivered = 0
    retried = 0
    dead_letter = 0
    db_url_key = str(eng.url)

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

        conn_row_ob = conns_by_id.get(int(sub["API_CONNECTOR_ID"])) if sub.get("API_CONNECTOR_ID") is not None else None
        ok_2xx, http_status, snippet, err_msg, is_ssrf = _deliver_for_subscription(
            sub=sub,
            connector_row=conn_row_ob,
            db_url_key=db_url_key,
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
        is_permanent_4xx = bool(
            http_status is not None and 400 <= http_status < 500 and http_status not in _RETRYABLE_4XX_CODES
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
            elif is_ssrf or is_permanent_4xx or new_attempt >= max_retries:
                dl_reason = (
                    f"{err_msg} (lỗi cấu hình/xác thực 4xx không tự thử lại)"
                    if is_permanent_4xx and err_msg
                    else (err_msg or "Vượt quá số lần thử tối đa")
                )
                conn.execute(
                    recon_webhook_outbox.update()
                    .where(recon_webhook_outbox.c.ID == ob_id)
                    .values(
                        STATUS="DEAD_LETTER",
                        ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LAST_HTTP_STATUS=http_status,
                        LAST_RESPONSE_SNIPPET=snippet,
                        LAST_ERROR=dl_reason[:1000],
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
