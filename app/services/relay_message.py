"""Service lõi trung chuyển Message API bất đồng bộ 2 pha (Task 1014 Bước 2B).

Cài đặt toàn bộ vòng đời thông điệp Relay:
- Tiếp nhận từ Hệ thống A (`accept_inbound_message`): xác thực HMAC/Bearer, chống trùng lặp
  theo `(ROUTE_ID, IDEMPOTENCY_KEY)`, kiểm tra `reply_to_url` theo allowlist & SSRF, lưu
  payload (inline `<= 256 KB` hoặc tràn sang `storage/relay/<sha256>.json`), trả 202 Accepted.
- Gửi sang Hệ thống B (`deliver_message_to_b`): sinh 1-time `callback_token` (chỉ lưu SHA-256
  hash vào DB trước khi gọi HTTP B), nhúng `callback_url`/`callback_token`/`correlation_id`
  theo chế độ `JSON_BODY` hoặc `HEADER`, giữ nguyên payload khi `PASSTHROUGH` (`API-001`),
  gọi HTTP an toàn chống SSRF ngoài transaction DB, ghi Hop Log đã che secret/token.
- Nhận Callback từ Hệ thống B (`receive_b_callback`): xác thực 1-time token (401/409/401),
  tùy chọn HMAC `TOKEN_AND_HMAC`, xử lý Callback đến trễ theo chính sách
  `ACCEPT_AND_DELIVER` / `LOG_ONLY` / `REJECT`, lưu kết quả và đưa vào hàng đợi Push A.
- Đẩy kết quả về Hệ thống A (`deliver_push_to_a`): ký HMAC-SHA256 tùy chọn, tách bạch với
  trạng thái B để lỗi Push A không làm mất khả năng A chủ động Pull.
- Tra cứu Pull của Hệ thống A (`pull_message_status`): xác thực theo đúng tuyến của thông điệp
  chống IDOR, tăng `A_PULL_COUNT`, trả sơ đồ 5 chặng chuẩn & `result_payload`.
- Quét quá hạn chờ B (`scan_b_timeouts`), dựng sơ đồ chặng (`build_workflow_steps`), và các
  dịch vụ quản trị `@service @requires_menu("message_relay")` (danh sách 0 N+1, chi tiết,
  Replay chọn lọc `TO_B` / `TO_A`, Pull thử như A, xóa chủ động payload kèm `RECON_AUDIT_LOG`).
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import posixpath
import secrets
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
from sqlalchemy import Connection, Engine, case, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.audit import SENSITIVE_AUDIT_TOKENS, _mask_sensitive, write_audit_log
from app.core.config import get_relay_public_base_url, get_settings
from app.core.context import Ctx
from app.core.crypto import decrypt_secret
from app.core.time import normalize_utc_naive, to_iso, utc_now_naive
from app.db.engine import get_recon_engine
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_relay_hop_log,
    recon_relay_message,
    recon_relay_route,
)
from app.engine.ssrf_guard import (
    ResolverFn,
    SafeRedirectHandler,
    SSRFViolationError,
    validate_url,
)
from app.engine.webhook_payload import transform_outbound_payload
from app.engine.webhook_sig import (
    REDACTED_HEADER_VALUE,
    compute_outbox_backoff_seconds,
    redact_webhook_headers,
    sign_webhook_payload,
    verify_bearer_token,
    verify_webhook_hmac,
)
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.relay import (
    DEFAULT_A_SIGNATURE_HEADER,
    DEFAULT_A_TIMESTAMP_HEADER,
    DEFAULT_MAX_PAYLOAD_BYTES,
    INLINE_PAYLOAD_MAX_BYTES,
    MAX_ALLOWED_PAYLOAD_BYTES,
    RESERVED_HEADERS_LOWER,
    RelayMockRunIn,
    RelayPurgePayloadsIn,
)
from app.services import service
from app.services.api_connector import (
    load_connector_or_404,
    resolve_connector_outbound_headers,
)
from app.services.perm import has_role, require_admin, requires_menu
from app.services.relay_heartbeat import (
    RelayHttpResponse,
    is_mock_loopback_allowed,
    send_safe_http_request,
)
from app.services.relay_route import decrypt_json_dict, parse_str_list

_SNIPPET_MAX_CHARS = 1500
_MAX_UI_JSON_PREVIEW_BYTES = 32 * 1024
_RETRYABLE_4XX_CODES: frozenset[int] = frozenset({408, 425, 429})


# ---------------------------------------------------------------------------
# Pure Utility & Security Helpers
# ---------------------------------------------------------------------------


def _dt_to_epoch(dt: datetime) -> int:
    if dt.tzinfo is None:
        return int(dt.replace(tzinfo=timezone.utc).timestamp())
    return int(dt.astimezone(timezone.utc).timestamp())


def _parse_json_or_none(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, bytes):
        try:
            text_val = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None
    else:
        text_val = str(raw)
    if not text_val.strip():
        return None
    try:
        return json.loads(text_val)
    except Exception:
        return None


def _serialize_json_text(value: Any) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _persist_relay_payload(raw_bytes: bytes) -> tuple[str | None, str | None, str, int]:
    """Lưu payload Relay (inline UTF-8 nếu <= 256 KB, ngược lại ghi nguyên tử ra storage/relay/)."""
    byte_len = len(raw_bytes)
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    if byte_len <= INLINE_PAYLOAD_MAX_BYTES:
        try:
            text_val = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_val = raw_bytes.decode("utf-8", errors="replace")
        return text_val, None, sha256_hex, byte_len

    relay_dir = Path(get_settings().RECON_STORAGE_DIR) / "relay"
    relay_dir.mkdir(parents=True, exist_ok=True)
    target_file = relay_dir / f"{sha256_hex}.json"
    if not target_file.exists():
        tmp_file = relay_dir / f".tmp_{sha256_hex}_{secrets.token_hex(8)}"
        try:
            tmp_file.write_bytes(raw_bytes)
            try:
                os.replace(tmp_file, target_file)
            except PermissionError:
                if not (target_file.exists() and target_file.stat().st_size == byte_len):
                    raise
        finally:
            tmp_file.unlink(missing_ok=True)
    return None, str(target_file), sha256_hex, byte_len


def _load_relay_payload(payload_text: str | None, storage_path: str | None) -> bytes | None:
    """Đọc lại bytes payload từ cột inline hoặc tệp hợp lệ trong RECON_STORAGE_DIR."""
    if payload_text is not None:
        return payload_text.encode("utf-8")
    if not storage_path:
        return None
    storage_root = Path(get_settings().RECON_STORAGE_DIR).resolve()
    resolved = Path(str(storage_path)).resolve()
    if not resolved.is_relative_to(storage_root) or not resolved.is_file():
        return None
    return resolved.read_bytes()


def _safe_snippet(raw_bytes: bytes, *, redact_tokens: Sequence[str] = ()) -> str:
    """Tạo đoạn trích payload an toàn (che khóa nhạy cảm + xóa token động + cắt tối đa 1500 ký tự)."""
    if not raw_bytes:
        return ""
    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = raw_bytes.decode("utf-8", errors="replace")

    parsed = _parse_json_or_none(decoded)
    if parsed is not None:
        rendered = json.dumps(_mask_sensitive(parsed), ensure_ascii=False, default=str)
    else:
        rendered = decoded

    for tok in redact_tokens:
        if tok:
            rendered = rendered.replace(tok, REDACTED_HEADER_VALUE)

    if len(rendered) > _SNIPPET_MAX_CHARS:
        return rendered[:_SNIPPET_MAX_CHARS]
    return rendered


def _redact_url_query(url: str, extra_secret_params: Iterable[str] = ()) -> str:
    """Ẩn giá trị các query parameter nhạy cảm trong URL trước khi ghi vào RECON_RELAY_HOP_LOG."""
    raw = str(url or "").strip()
    if not raw or "?" not in raw:
        return raw
    parsed = urllib.parse.urlsplit(raw)
    if not parsed.query:
        return raw
    extra_lower = {str(p).strip().lower() for p in extra_secret_params if str(p or "").strip()}
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    changed = False
    redacted_pairs: list[tuple[str, str]] = []
    for k, v in pairs:
        k_lower = k.lower()
        if k_lower in extra_lower or any(tok in k_lower for tok in SENSITIVE_AUDIT_TOKENS):
            redacted_pairs.append((k, REDACTED_HEADER_VALUE))
            changed = True
        else:
            redacted_pairs.append((k, v))
    if not changed:
        return raw
    new_query = urllib.parse.urlencode(redacted_pairs, safe="*")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def _redact_relay_headers(
    headers: Mapping[str, str],
    *,
    extra_sensitive_names: Sequence[str] = (),
    redact_tokens: Sequence[str] = (),
) -> dict[str, str]:
    redacted = redact_webhook_headers(headers)
    extra_lower = {str(name).strip().lower() for name in extra_sensitive_names if str(name or "").strip()}
    for hk in list(redacted.keys()):
        if hk.lower() in extra_lower:
            redacted[hk] = REDACTED_HEADER_VALUE
            continue
        val = redacted[hk]
        for tok in redact_tokens:
            if tok and tok in val:
                val = val.replace(tok, REDACTED_HEADER_VALUE)
        redacted[hk] = val
    return redacted


def set_nested_path(target: dict[str, Any], dot_path: str, value: Any) -> None:
    """Gán giá trị vào dict lồng nhau theo đường dẫn dấu chấm (tự tạo dict trung gian)."""
    parts = [seg.strip() for seg in str(dot_path or "").strip().split(".") if seg.strip()]
    if not parts:
        return
    cur: dict[str, Any] = target
    for seg in parts[:-1]:
        existing = cur.get(seg)
        if not isinstance(existing, dict):
            existing = {}
            cur[seg] = existing
        cur = existing
    cur[parts[-1]] = value


def get_nested_path(source: Any, dot_path: str | None) -> Any:
    """Đọc giá trị từ dict lồng nhau theo đường dẫn dấu chấm (hỗ trợ tiền tố `$.` tùy chọn)."""
    if source is None or not dot_path:
        return None
    cleaned = str(dot_path).strip()
    if cleaned.startswith("$."):
        cleaned = cleaned[2:]
    elif cleaned.startswith("$"):
        cleaned = cleaned[1:].lstrip(".")
    parts = [seg.strip() for seg in cleaned.split(".") if seg.strip()]
    if not parts:
        return None
    cur: Any = source
    for seg in parts:
        if not isinstance(cur, Mapping) or seg not in cur:
            return None
        cur = cur[seg]
    return cur


def verify_route_a_auth(
    route_row: Mapping[Any, Any],
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    now_ts: int | None = None,
) -> tuple[bool, str | None]:
    """Xác thực request từ Hệ thống A theo cấu hình `A_AUTH_MODE` (`HMAC_SHA256` | `BEARER_TOKEN`)."""
    headers_ci = {str(k).lower(): str(v) for k, v in headers.items()}
    plain_secret = decrypt_secret(str(route_row.get("A_SECRET_ENC") or ""))
    auth_mode = str(route_row.get("A_AUTH_MODE") or "HMAC_SHA256").strip().upper()

    if auth_mode == "HMAC_SHA256":
        sig_header_name = str(route_row.get("A_SIGNATURE_HEADER") or DEFAULT_A_SIGNATURE_HEADER)
        ts_header_name = str(route_row.get("A_TIMESTAMP_HEADER") or DEFAULT_A_TIMESTAMP_HEADER)
        return verify_webhook_hmac(
            plain_secret,
            raw_body,
            headers_ci.get(sig_header_name.lower()),
            headers_ci.get(ts_header_name.lower()),
            now_ts=now_ts,
        )

    if auth_mode == "BEARER_TOKEN":
        if verify_bearer_token(plain_secret, headers_ci.get("authorization")):
            return True, None
        return False, "Bearer token Hệ thống A không hợp lệ."

    return False, f"Chế độ xác thực Hệ thống A '{auth_mode}' không được hỗ trợ."


def _has_dotdot_segment(path: str) -> bool:
    unquoted = urllib.parse.unquote(path or "")
    normalized_slashes = unquoted.replace("\\", "/")
    return any(seg == ".." for seg in normalized_slashes.split("/"))


def _url_matches_allowlist_entry(candidate_url: str, candidate_parsed: urllib.parse.SplitResult, entry: str) -> bool:
    clean_entry = entry.strip()
    if not clean_entry:
        return False
    raw_cand_path = candidate_parsed.path or "/"
    if _has_dotdot_segment(raw_cand_path):
        return False
    lower_entry = clean_entry.lower()
    if lower_entry.startswith(("http://", "https://")):
        entry_parsed = urllib.parse.urlsplit(clean_entry)
        if not entry_parsed.hostname:
            return False
        if (candidate_parsed.scheme.lower(), candidate_parsed.netloc.lower()) != (
            entry_parsed.scheme.lower(),
            entry_parsed.netloc.lower(),
        ):
            return False
        raw_entry_path = entry_parsed.path or ""
        if not raw_entry_path or raw_entry_path == "/":
            return True
        if _has_dotdot_segment(raw_entry_path):
            return False
        norm_entry = posixpath.normpath(raw_entry_path)
        norm_cand = posixpath.normpath(urllib.parse.unquote(raw_cand_path))
        if norm_cand == norm_entry:
            return True
        prefix = norm_entry if norm_entry.endswith("/") else f"{norm_entry}/"
        return norm_cand.startswith(prefix)

    # Khớp theo host hoặc host:port hoặc wildcard *.example.com
    cand_host = (candidate_parsed.hostname or "").lower()
    cand_netloc = (candidate_parsed.netloc or "").lower()
    if lower_entry.startswith("*."):
        suffix = lower_entry[1:]  # ".example.com"
        return cand_host.endswith(suffix) and len(cand_host) > len(suffix)
    return cand_host == lower_entry or cand_netloc == lower_entry


def _validate_reply_to_url(
    route_row: Mapping[Any, Any],
    reply_to_url: str,
    *,
    resolver: ResolverFn | None = None,
) -> str:
    """Kiểm tra `reply_to_url` ghi đè theo allowlist của tuyến và chính sách chống SSRF."""
    cleaned = str(reply_to_url or "").strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ServiceError(ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED, "URL reply_to_url không hợp lệ.")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ServiceError(
            ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED,
            "URL reply_to_url chỉ chấp nhận http/https hợp lệ và không nhúng thông tin xác thực.",
        )

    allowlist = parse_str_list(route_row.get("A_REPLY_URL_ALLOWLIST"))
    default_cb = str(route_row.get("A_CALLBACK_URL") or "").strip()

    if not allowlist:
        if not default_cb or cleaned != default_cb:
            raise ServiceError(
                ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED,
                "Tuyến chưa khai báo allowlist cho reply_to_url nên không được phép ghi đè URL khác mặc định.",
            )
    else:
        if not any(_url_matches_allowlist_entry(cleaned, parsed, entry) for entry in allowlist):
            raise ServiceError(
                ErrorCode.RELAY_REPLY_URL_NOT_ALLOWED,
                f"URL reply_to_url '{cleaned}' không thuộc danh sách allowlist của tuyến.",
            )

    allow_private = str(route_row.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y"
    is_mock = str(route_row.get("IS_MOCK_ROUTE") or "N").upper() == "Y"
    allow_loopback = is_mock_loopback_allowed(cleaned, is_mock_route=is_mock)

    try:
        validate_url(
            cleaned,
            allow_private_net=allow_private,
            allow_loopback_for_test=allow_loopback,
            resolver=resolver,
        )
    except SSRFViolationError as exc:
        raise ServiceError(
            ErrorCode.SSRF_BLOCKED,
            f"URL reply_to_url bị chặn bởi chính sách chống SSRF: {exc}",
        ) from exc

    return cleaned


def _build_static_auth_headers(auth_type: str, auth_config_enc: Any) -> dict[str, str]:
    """Sinh HTTP header xác thực tĩnh (`NONE` | `API_KEY` | `BEARER` | `BASIC`) từ cấu hình đã mã hóa."""
    mode = str(auth_type or "NONE").strip().upper()
    if mode in ("NONE", "CONNECTOR"):
        return {}
    cfg = decrypt_json_dict(auth_config_enc)
    headers: dict[str, str] = {}
    if mode == "API_KEY":
        hdr_name = str(
            cfg.get("header_name") or cfg.get("api_key_header") or cfg.get("header") or "X-API-Key"
        ).strip()
        api_key = str(cfg.get("api_key") or cfg.get("value") or cfg.get("token") or cfg.get("secret") or "")
        if hdr_name and api_key:
            headers[hdr_name] = api_key
    elif mode == "BEARER":
        token = str(cfg.get("token") or cfg.get("bearer_token") or cfg.get("access_token") or cfg.get("secret") or "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
    elif mode == "BASIC":
        username = str(cfg.get("username") or "")
        password = str(cfg.get("password") or "")
        if username or password:
            encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
    return headers


def _append_query_params(url: str, extra_query: Mapping[str, str]) -> str:
    if not extra_query:
        return url
    parsed = urllib.parse.urlsplit(url)
    existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    existing.extend((str(k), str(v)) for k, v in extra_query.items())
    new_query = urllib.parse.urlencode(existing)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def _insert_hop_log(
    conn: Connection,
    *,
    message_id: int,
    hop_type: str,
    hop_status: str,
    created_at: datetime,
    http_status: int | None = None,
    latency_ms: int | None = None,
    target_url: str | None = None,
    req_headers: Mapping[str, Any] | None = None,
    req_snippet: str | None = None,
    res_headers: Mapping[str, Any] | None = None,
    res_snippet: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    actor: str | None = None,
) -> None:
    conn.execute(
        recon_relay_hop_log.insert().values(
            MESSAGE_ID=int(message_id),
            HOP_TYPE=hop_type,
            HOP_STATUS=hop_status,
            HTTP_STATUS=http_status,
            LATENCY_MS=latency_ms,
            TARGET_URL=str(target_url)[:500] if target_url else None,
            REQ_HEADERS_JSON=_serialize_json_text(req_headers),
            REQ_SNIPPET=req_snippet[:_SNIPPET_MAX_CHARS] if req_snippet is not None else None,
            RES_HEADERS_JSON=_serialize_json_text(res_headers),
            RES_SNIPPET=res_snippet[:_SNIPPET_MAX_CHARS] if res_snippet is not None else None,
            ERROR_CODE=str(error_code)[:64] if error_code else None,
            ERROR_MESSAGE=str(error_message)[:1000] if error_message else None,
            ACTOR=str(actor)[:80] if actor else None,
            CREATED_AT=created_at,
        )
    )


def _extract_ack_ref(parsed_body: Any, ack_ref_path: str | None) -> str | None:
    if parsed_body is None:
        return None
    if ack_ref_path:
        val = get_nested_path(parsed_body, ack_ref_path)
        if val is not None and str(val).strip():
            return str(val).strip()[:128]
    if isinstance(parsed_body, Mapping):
        for key in ("b_ack_ref", "ack_ref", "reference_id"):
            val = parsed_body.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()[:128]
    return None


def _build_accept_response(
    msg_row: Mapping[Any, Any],
    *,
    route_code: str,
    duplicate: bool,
) -> dict[str, Any]:
    corr_id = str(msg_row["CORRELATION_ID"])
    return {
        "ok": True,
        "message_id": int(msg_row["ID"]),
        "correlation_id": corr_id,
        "route_code": route_code,
        "idempotency_key": str(msg_row["IDEMPOTENCY_KEY"]),
        "duplicate": duplicate,
        "overall_status": str(msg_row["OVERALL_STATUS"]),
        "status_url": f"{get_relay_public_base_url()}/api/v1/relay/messages/{corr_id}",
        "accepted_at": to_iso(msg_row["CREATED_AT"]),
    }


# ---------------------------------------------------------------------------
# Core Lifecycle Functions
# ---------------------------------------------------------------------------


def accept_inbound_message(
    engine: Engine,
    route_code: str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    idempotency_key: str | None = None,
    external_ref: str | None = None,
    reply_to_url: str | None = None,
    actor: str = "system-a",
    now: datetime | None = None,
    skip_auth: bool = False,
    resolver: ResolverFn | None = None,
) -> tuple[int, dict[str, Any]]:
    """Tiếp nhận thông điệp từ Hệ thống A, lưu bền vững và trả ngay 202 Accepted (hoặc 200 nếu trùng)."""
    eff_now = normalize_utc_naive(now)
    code = str(route_code or "").strip()

    with engine.connect() as conn:
        route = conn.execute(select(recon_relay_route).where(recon_relay_route.c.CODE == code)).mappings().first()

    if route is None:
        return 404, {
            "ok": False,
            "code": str(ErrorCode.RELAY_ROUTE_NOT_FOUND),
            "message": f"Không tìm thấy tuyến trung chuyển '{code}'.",
        }
    if str(route["IS_ACTIVE"]).upper() != "Y":
        return 403, {
            "ok": False,
            "code": str(ErrorCode.RELAY_ROUTE_INACTIVE),
            "message": f"Tuyến trung chuyển '{code}' đang tạm dừng hoạt động.",
        }

    max_bytes = min(int(route["MAX_PAYLOAD_BYTES"] or DEFAULT_MAX_PAYLOAD_BYTES), MAX_ALLOWED_PAYLOAD_BYTES)
    if len(raw_body) > max_bytes:
        return 413, {
            "ok": False,
            "code": str(ErrorCode.RELAY_PAYLOAD_TOO_LARGE),
            "message": f"Kích thước payload vượt quá giới hạn cho phép ({max_bytes} bytes).",
        }

    if not skip_auth:
        now_ts = _dt_to_epoch(eff_now) if now is not None else None
        ok_auth, auth_err = verify_route_a_auth(route, raw_body, headers, now_ts=now_ts)
        if not ok_auth:
            return 401, {
                "ok": False,
                "code": str(ErrorCode.RELAY_AUTH_INVALID),
                "message": auth_err or "Xác thực từ Hệ thống A không hợp lệ.",
            }

    headers_ci = {str(k).lower(): str(v) for k, v in headers.items()}

    # Xác thực reply_to_url (nếu ghi đè) hoặc lấy mặc định A_CALLBACK_URL của tuyến
    raw_reply = reply_to_url if reply_to_url is not None else headers_ci.get("x-reply-to-url")
    resolved_reply_url: str | None
    if raw_reply is not None and str(raw_reply).strip():
        try:
            resolved_reply_url = _validate_reply_to_url(route, str(raw_reply), resolver=resolver)
        except ServiceError as exc:
            return 400, {
                "ok": False,
                "code": exc.code,
                "message": exc.message,
            }
    else:
        default_cb = str(route.get("A_CALLBACK_URL") or "").strip()
        resolved_reply_url = default_cb if default_cb else None

    raw_idem = (
        idempotency_key
        if idempotency_key is not None and str(idempotency_key).strip()
        else (headers_ci.get("idempotency-key") or headers_ci.get("x-idempotency-key"))
    )
    if raw_idem is not None and str(raw_idem).strip():
        eff_idem = str(raw_idem).strip()
        if len(eff_idem) > 128:
            return 400, {
                "ok": False,
                "code": str(ErrorCode.VALIDATION_ERROR),
                "message": "Idempotency-Key vượt quá độ dài tối đa 128 ký tự.",
            }
    else:
        eff_idem = hashlib.sha256(raw_body).hexdigest()[:32]

    raw_ext_ref = external_ref if external_ref is not None else headers_ci.get("x-external-ref")
    eff_ext_ref = str(raw_ext_ref).strip()[:128] if raw_ext_ref and str(raw_ext_ref).strip() else None

    route_id = int(route["ID"])

    # Pre-check chống trùng (ROUTE_ID, IDEMPOTENCY_KEY)
    with engine.connect() as conn:
        existing = (
            conn.execute(
                select(recon_relay_message).where(
                    recon_relay_message.c.ROUTE_ID == route_id,
                    recon_relay_message.c.IDEMPOTENCY_KEY == eff_idem,
                )
            )
            .mappings()
            .first()
        )
    if existing is not None:
        return 200, _build_accept_response(existing, route_code=code, duplicate=True)

    correlation_id = f"rl_{uuid.uuid4().hex[:20]}"
    req_text, req_storage_path, req_sha256, req_bytes_len = _persist_relay_payload(raw_body)
    redacted_hdrs = _redact_relay_headers(
        headers,
        extra_sensitive_names=(str(route.get("A_SIGNATURE_HEADER") or DEFAULT_A_SIGNATURE_HEADER),),
    )
    a_push_status = "NOT_READY" if str(route["A_PUSH_ENABLED"]).upper() == "Y" else "SKIPPED"
    req_snippet = _safe_snippet(raw_body)

    try:
        with engine.begin() as conn:
            res = conn.execute(
                recon_relay_message.insert().values(
                    ROUTE_ID=route_id,
                    CORRELATION_ID=correlation_id,
                    IDEMPOTENCY_KEY=eff_idem,
                    EXTERNAL_REF=eff_ext_ref,
                    OVERALL_STATUS="ACCEPTED",
                    B_STATUS="PENDING_SEND",
                    A_PUSH_STATUS=a_push_status,
                    REPLY_TO_URL=resolved_reply_url,
                    REQ_PAYLOAD_TEXT=req_text,
                    REQ_STORAGE_PATH=req_storage_path,
                    REQ_PAYLOAD_SHA256=req_sha256,
                    REQ_PAYLOAD_BYTES=req_bytes_len,
                    REQ_HEADERS_JSON=_serialize_json_text(redacted_hdrs),
                    RES_PAYLOAD_BYTES=0,
                    B_ATTEMPT_COUNT=0,
                    A_PUSH_ATTEMPT_COUNT=0,
                    A_PULL_COUNT=0,
                    NEXT_RETRY_AT=eff_now,
                    ROW_VERSION=1,
                    CREATED_AT=eff_now,
                    UPDATED_AT=eff_now,
                )
            )
            msg_id = pk_from_insert(res)
            _insert_hop_log(
                conn,
                message_id=msg_id,
                hop_type="A_IN",
                hop_status="OK",
                http_status=202,
                req_headers=redacted_hdrs,
                req_snippet=req_snippet,
                actor=actor,
                created_at=eff_now,
            )
    except IntegrityError:
        with engine.connect() as conn:
            won = (
                conn.execute(
                    select(recon_relay_message).where(
                        recon_relay_message.c.ROUTE_ID == route_id,
                        recon_relay_message.c.IDEMPOTENCY_KEY == eff_idem,
                    )
                )
                .mappings()
                .first()
            )
        if won is not None:
            return 200, _build_accept_response(won, route_code=code, duplicate=True)
        raise

    return 202, {
        "ok": True,
        "message_id": msg_id,
        "correlation_id": correlation_id,
        "route_code": code,
        "idempotency_key": eff_idem,
        "duplicate": False,
        "overall_status": "ACCEPTED",
        "status_url": f"{get_relay_public_base_url()}/api/v1/relay/messages/{correlation_id}",
        "accepted_at": eff_now.isoformat(),
    }


def _build_outbound_b_payload_and_headers(
    *,
    msg_row: Mapping[Any, Any],
    route_row: Mapping[Any, Any],
    callback_url: str,
    callback_token: str,
    correlation_id: str,
    base_headers: dict[str, str],
) -> tuple[bytes, dict[str, str]]:
    """Chuẩn bị payload và header gửi sang Hệ thống B (giữ nguyên payload khi PASSTHROUGH — API-001)."""
    headers = dict(base_headers)
    req_bytes = _load_relay_payload(
        msg_row.get("REQ_PAYLOAD_TEXT"),
        msg_row.get("REQ_STORAGE_PATH"),
    )
    if req_bytes is None:
        req_bytes = b"{}"

    payload_mode = str(route_row.get("A_TO_B_PAYLOAD_MODE") or "PASSTHROUGH").strip().upper()
    embed_mode = str(route_row.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").strip().upper()
    parsed_req = _parse_json_or_none(req_bytes)

    if payload_mode == "CUSTOM_JSON" and route_row.get("A_TO_B_PAYLOAD_TPL"):
        envelope = {
            "correlation_id": correlation_id,
            "route_code": str(route_row["CODE"]),
            "external_ref": msg_row.get("EXTERNAL_REF"),
            "idempotency_key": msg_row.get("IDEMPOTENCY_KEY"),
            "data": parsed_req if isinstance(parsed_req, Mapping) else {"payload": parsed_req},
            "payload": parsed_req,
        }
        outbound_obj: Any = transform_outbound_payload(
            envelope,
            payload_mode="CUSTOM_JSON",
            payload_template=str(route_row["A_TO_B_PAYLOAD_TPL"]),
        )
        transformed = True
    else:
        outbound_obj = copy.deepcopy(parsed_req) if parsed_req is not None else None
        transformed = False

    if embed_mode == "HEADER":
        url_hdr = str(route_row.get("B_CALLBACK_URL_KEY") or "X-Callback-Url").strip() or "X-Callback-Url"
        tok_hdr = str(route_row.get("B_CALLBACK_TOKEN_KEY") or "X-Callback-Token").strip() or "X-Callback-Token"
        corr_hdr = str(route_row.get("B_CORRELATION_KEY") or "X-Correlation-Id").strip() or "X-Correlation-Id"
        headers[url_hdr] = callback_url
        headers[tok_hdr] = callback_token
        headers[corr_hdr] = correlation_id
        headers.setdefault("Content-Type", "application/json; charset=utf-8")
        if transformed:
            out_bytes = json.dumps(outbound_obj, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
            return out_bytes, headers
        # PASSTHROUGH + HEADER: giữ nguyên vẹn từng byte payload gốc từ A (API-001)
        return req_bytes, headers

    # Chế độ mặc định: JSON_BODY
    if isinstance(outbound_obj, dict):
        body_dict = outbound_obj
    elif outbound_obj is not None:
        body_dict = {"payload": outbound_obj}
    else:
        body_dict = {"raw": req_bytes.decode("utf-8", errors="replace")}

    set_nested_path(body_dict, str(route_row.get("B_CALLBACK_URL_KEY") or "callback.url"), callback_url)
    set_nested_path(body_dict, str(route_row.get("B_CALLBACK_TOKEN_KEY") or "callback.token"), callback_token)
    set_nested_path(body_dict, str(route_row.get("B_CORRELATION_KEY") or "callback.correlation_id"), correlation_id)

    headers.setdefault("Content-Type", "application/json; charset=utf-8")
    headers.setdefault("X-Correlation-Id", correlation_id)
    out_bytes = json.dumps(body_dict, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return out_bytes, headers


def deliver_message_to_b(
    engine: Engine,
    message_id: int,
    *,
    worker_id: str = "relay-worker",
    now: datetime | None = None,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
    allow_loopback_for_test: bool | None = None,
) -> dict[str, Any]:
    """Gửi thông điệp sang Hệ thống B với 1-time callback_token và chống SSRF ngoài transaction DB."""
    eff_now = normalize_utc_naive(now)

    # 1. Short read tx: tải message, route và connector (nếu B_AUTH_TYPE='CONNECTOR')
    connector_row: Mapping[str, Any] | None = None
    with engine.connect() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)))
            .mappings()
            .first()
        )
        if msg is None:
            raise ServiceError(ErrorCode.RELAY_MESSAGE_NOT_FOUND, f"Không tìm thấy thông điệp Relay id={message_id}.")
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"])))
            .mappings()
            .first()
        )
        if route is None:
            raise ServiceError(ErrorCode.RELAY_ROUTE_NOT_FOUND, f"Không tìm thấy tuyến id={msg['ROUTE_ID']}.")
        if str(route.get("B_AUTH_TYPE") or "NONE").upper() == "CONNECTOR" and route.get("B_CONNECTOR_ID"):
            connector_row = load_connector_or_404(conn, int(route["B_CONNECTOR_ID"]))

    correlation_id = str(msg["CORRELATION_ID"])
    target_url = str(route["B_TARGET_URL"]).strip()
    method = str(route.get("B_HTTP_METHOD") or "POST").strip().upper()
    wait_timeout = max(5, int(route.get("B_WAIT_TIMEOUT_SEC") or 300))
    timeout_sec = float(route.get("B_TIMEOUT_SEC") or 15)
    allow_private = str(route.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y"
    is_mock = str(route.get("IS_MOCK_ROUTE") or "N").upper() == "Y"
    eff_allow_loopback = (
        allow_loopback_for_test
        if allow_loopback_for_test is not None
        else is_mock_loopback_allowed(target_url, is_mock_route=is_mock)
    )

    # 2. Sinh 1-time callback_token và lưu SHA-256 hash vào DB TRƯỚC khi gọi HTTP B
    callback_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(callback_token.encode("utf-8")).hexdigest()
    token_exp_at = eff_now + timedelta(seconds=max(wait_timeout * 2, 3600))

    with engine.begin() as conn:
        conn.execute(
            update(recon_relay_message)
            .where(recon_relay_message.c.ID == int(message_id))
            .values(
                CALLBACK_TOKEN_HASH=token_hash,
                CALLBACK_TOKEN_USED_AT=None,
                CALLBACK_TOKEN_EXP_AT=token_exp_at,
                UPDATED_AT=eff_now,
            )
        )

    # 3. Chuẩn bị headers, payload & gọi HTTP B NGOÀI transaction DB
    callback_url = f"{get_relay_public_base_url()}/api/v1/relay/callbacks/{correlation_id}"
    base_headers: dict[str, str] = {}

    custom_hdrs = decrypt_json_dict(route.get("B_CUSTOM_HEADERS_ENC"))
    for k, v in custom_hdrs.items():
        if str(k).lower() not in RESERVED_HEADERS_LOWER:
            base_headers[str(k)] = str(v)

    b_auth_type = str(route.get("B_AUTH_TYPE") or "NONE").strip().upper()
    final_target_url = target_url
    auth_prep_resp: RelayHttpResponse | None = None
    extra_sens_hdrs: list[str] = []
    secret_query_params: list[str] = []

    if b_auth_type == "CONNECTOR":
        if connector_row is None:
            auth_prep_resp = RelayHttpResponse(
                status_code=0,
                headers={},
                body_bytes=b"",
                body_text="",
                latency_ms=0,
                final_url=target_url,
                error_code=str(ErrorCode.API_CONNECTOR_NOT_FOUND),
                error_message="Tuyến cấu hình B_AUTH_TYPE=CONNECTOR nhưng thiếu b_connector_id hợp lệ.",
                is_ssrf=False,
            )
        else:
            try:
                opener = urllib.request.build_opener(
                    SafeRedirectHandler(
                        allow_private_net=allow_private,
                        allow_loopback_for_test=eff_allow_loopback,
                        resolver=resolver,
                    )
                )
                conn_hdrs, conn_qry, _ = resolve_connector_outbound_headers(
                    connector_row,
                    db_url_key=str(engine.url),
                    opener=opener,
                    timeout_sec=max(1, int(timeout_sec)),
                    allow_private_net=allow_private,
                    allow_loopback_for_test=eff_allow_loopback,
                    resolver=resolver,
                )
                base_headers.update(conn_hdrs)
                extra_sens_hdrs.extend(str(hk) for hk in conn_hdrs.keys())
                if conn_qry:
                    secret_query_params.extend(str(qk) for qk in conn_qry.keys())
                    final_target_url = _append_query_params(target_url, conn_qry)
            except SSRFViolationError as exc:
                auth_prep_resp = RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=0,
                    final_url=target_url,
                    error_code=str(ErrorCode.SSRF_BLOCKED),
                    error_message=f"Chặn SSRF khi xác thực Connector: {exc}",
                    is_ssrf=True,
                )
            except ServiceError as exc:
                auth_prep_resp = RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=0,
                    final_url=target_url,
                    error_code=exc.code,
                    error_message=exc.message,
                    is_ssrf=(exc.code == str(ErrorCode.SSRF_BLOCKED)),
                )
            except Exception as exc:  # noqa: BLE001
                auth_prep_resp = RelayHttpResponse(
                    status_code=0,
                    headers={},
                    body_bytes=b"",
                    body_text="",
                    latency_ms=0,
                    final_url=target_url,
                    error_code="CONNECTOR_AUTH_ERROR",
                    error_message=f"Lỗi lấy thông tin xác thực Connector: {exc}",
                    is_ssrf=False,
                )
    else:
        static_auth_hdrs = _build_static_auth_headers(b_auth_type, route.get("B_AUTH_CONFIG_ENC"))
        base_headers.update(static_auth_hdrs)
        extra_sens_hdrs.extend(str(hk) for hk in static_auth_hdrs.keys())
        b_auth_cfg = decrypt_json_dict(route.get("B_AUTH_CONFIG_ENC"))
        for cfg_key in ("header_name", "api_key_header", "header"):
            if b_auth_cfg.get(cfg_key):
                extra_sens_hdrs.append(str(b_auth_cfg[cfg_key]))

    outbound_bytes, outbound_headers = _build_outbound_b_payload_and_headers(
        msg_row=msg,
        route_row=route,
        callback_url=callback_url,
        callback_token=callback_token,
        correlation_id=correlation_id,
        base_headers=base_headers,
    )

    if auth_prep_resp is not None:
        resp = auth_prep_resp
    else:
        resp = send_safe_http_request(
            method=method,
            url=final_target_url,
            headers=outbound_headers,
            content=outbound_bytes,
            timeout_sec=timeout_sec,
            allow_private_net=allow_private,
            allow_loopback_for_test=eff_allow_loopback,
            client=client,
            resolver=resolver,
        )

    # 4. Short write tx: cập nhật trạng thái và ghi Hop Log đã che secret/token
    done_at = normalize_utc_naive(now) if now is not None else utc_now_naive()
    new_attempt = int(msg["B_ATTEMPT_COUNT"] or 0) + 1
    max_retries = int(route["MAX_RETRIES"] if route.get("MAX_RETRIES") is not None else 5)
    http_status_val: int | None = resp.status_code if resp.status_code > 0 else None
    is_2xx = 200 <= resp.status_code < 300 and resp.error_code is None

    if str(route.get("B_CALLBACK_EMBED_MODE") or "").upper() == "HEADER":
        extra_sens_hdrs.append(str(route.get("B_CALLBACK_TOKEN_KEY") or "X-Callback-Token"))

    redacted_req_hdrs = _redact_relay_headers(
        outbound_headers,
        extra_sensitive_names=extra_sens_hdrs,
        redact_tokens=(callback_token,),
    )
    redacted_res_hdrs = _redact_relay_headers(resp.headers, redact_tokens=(callback_token,))
    req_snippet = _safe_snippet(outbound_bytes, redact_tokens=(callback_token,))
    res_snippet = _safe_snippet(resp.body_bytes, redact_tokens=(callback_token,))
    logged_url = _redact_url_query(resp.final_url or target_url, extra_secret_params=secret_query_params)

    b_ack_ref: str | None = None
    err_code: str | None = None
    err_msg: str | None = None
    final_b_status: str
    final_overall_status: str

    with engine.begin() as conn:
        if is_2xx:
            parsed_ack = _parse_json_or_none(resp.body_bytes)
            b_ack_ref = _extract_ack_ref(parsed_ack, route.get("B_ACK_REF_PATH"))

            # Kiểm tra tránh ghi đè ngược nếu B gửi Callback xong trước khi ACK kịp trả về
            cur_state = (
                conn.execute(
                    select(recon_relay_message.c.B_STATUS, recon_relay_message.c.OVERALL_STATUS).where(
                        recon_relay_message.c.ID == int(message_id)
                    )
                )
                .mappings()
                .first()
            )
            already_called_back = cur_state is not None and str(cur_state["B_STATUS"]) in (
                "CALLBACK_RECEIVED",
                "CALLBACK_ERROR",
            )

            if already_called_back and cur_state is not None:
                final_b_status = str(cur_state["B_STATUS"])
                final_overall_status = str(cur_state["OVERALL_STATUS"])
                conn.execute(
                    update(recon_relay_message)
                    .where(recon_relay_message.c.ID == int(message_id))
                    .values(
                        B_ACK_REF=b_ack_ref,
                        B_ACK_AT=done_at,
                        B_ATTEMPT_COUNT=new_attempt,
                        LOCKED_BY=case(
                            (recon_relay_message.c.LOCKED_BY == worker_id, None),
                            else_=recon_relay_message.c.LOCKED_BY,
                        ),
                        LOCKED_AT=case(
                            (recon_relay_message.c.LOCKED_BY == worker_id, None),
                            else_=recon_relay_message.c.LOCKED_AT,
                        ),
                        UPDATED_AT=done_at,
                        ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                    )
                )
            else:
                final_b_status = "WAITING_B_RESULT"
                final_overall_status = "WAITING_B_RESULT"
                conn.execute(
                    update(recon_relay_message)
                    .where(recon_relay_message.c.ID == int(message_id))
                    .values(
                        B_STATUS=final_b_status,
                        OVERALL_STATUS=final_overall_status,
                        B_ACK_REF=b_ack_ref,
                        B_ACK_AT=done_at,
                        B_DEADLINE_AT=done_at + timedelta(seconds=wait_timeout),
                        B_ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=None,
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                        LAST_ERROR_CODE=None,
                        LAST_ERROR_MSG=None,
                        UPDATED_AT=done_at,
                        ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                    )
                )

            _insert_hop_log(
                conn,
                message_id=int(message_id),
                hop_type="SEND_TO_B",
                hop_status="OK",
                http_status=http_status_val,
                latency_ms=resp.latency_ms,
                target_url=logged_url,
                req_headers=redacted_req_hdrs,
                req_snippet=req_snippet,
                res_headers=redacted_res_hdrs,
                res_snippet=res_snippet,
                actor=worker_id,
                created_at=done_at,
            )
            _insert_hop_log(
                conn,
                message_id=int(message_id),
                hop_type="B_ACK",
                hop_status="OK",
                http_status=http_status_val,
                latency_ms=resp.latency_ms,
                target_url=logged_url,
                res_headers=redacted_res_hdrs,
                res_snippet=res_snippet,
                actor=worker_id,
                created_at=done_at,
            )
        else:
            is_permanent_4xx = bool(
                400 <= resp.status_code < 500
                and resp.status_code not in _RETRYABLE_4XX_CODES
            )
            is_permanent = bool(resp.is_ssrf or is_permanent_4xx or new_attempt >= max_retries)
            err_code = (
                str(ErrorCode.SSRF_BLOCKED)
                if resp.is_ssrf
                else (
                    resp.error_code
                    or (f"HTTP_{http_status_val}" if http_status_val is not None else "SEND_B_ERROR")
                )
            )
            err_msg = (
                resp.error_message
                or (
                    f"Hệ thống B trả mã lỗi HTTP {http_status_val}."
                    if http_status_val is not None
                    else "Không thể kết nối tới Hệ thống B."
                )
            )[:1000]

            # Kiểm tra tránh ghi đè ngược nếu B đã gửi Callback thành công trước khi HTTP ACK bị timeout/lỗi
            cur_state = (
                conn.execute(
                    select(recon_relay_message.c.B_STATUS, recon_relay_message.c.OVERALL_STATUS).where(
                        recon_relay_message.c.ID == int(message_id)
                    )
                )
                .mappings()
                .first()
            )
            already_called_back = cur_state is not None and str(cur_state["B_STATUS"]) in (
                "CALLBACK_RECEIVED",
                "CALLBACK_ERROR",
            )
            if already_called_back and cur_state is not None:
                final_b_status = str(cur_state["B_STATUS"])
                final_overall_status = str(cur_state["OVERALL_STATUS"])
                conn.execute(
                    update(recon_relay_message)
                    .where(recon_relay_message.c.ID == int(message_id))
                    .values(
                        B_ATTEMPT_COUNT=new_attempt,
                        LOCKED_BY=case(
                            (recon_relay_message.c.LOCKED_BY == worker_id, None),
                            else_=recon_relay_message.c.LOCKED_BY,
                        ),
                        LOCKED_AT=case(
                            (recon_relay_message.c.LOCKED_BY == worker_id, None),
                            else_=recon_relay_message.c.LOCKED_AT,
                        ),
                        UPDATED_AT=done_at,
                        ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                    )
                )
            else:
                if is_permanent:
                    final_b_status = "DLQ"
                    final_overall_status = "DLQ"
                    next_retry_at: datetime | None = None
                else:
                    backoff_sec = compute_outbox_backoff_seconds(new_attempt)
                    final_b_status = "PENDING_SEND"
                    final_overall_status = "SEND_B_FAILED"
                    next_retry_at = done_at + timedelta(seconds=backoff_sec)

                conn.execute(
                    update(recon_relay_message)
                    .where(recon_relay_message.c.ID == int(message_id))
                    .values(
                        B_STATUS=final_b_status,
                        OVERALL_STATUS=final_overall_status,
                        B_ATTEMPT_COUNT=new_attempt,
                        NEXT_RETRY_AT=next_retry_at,
                        LOCKED_BY=None,
                        LOCKED_AT=None,
                        LAST_ERROR_CODE=err_code,
                        LAST_ERROR_MSG=err_msg,
                        UPDATED_AT=done_at,
                        ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                    )
                )
            _insert_hop_log(
                conn,
                message_id=int(message_id),
                hop_type="SEND_TO_B",
                hop_status="ERROR",
                http_status=http_status_val,
                latency_ms=resp.latency_ms,
                target_url=logged_url,
                req_headers=redacted_req_hdrs,
                req_snippet=req_snippet,
                res_headers=redacted_res_hdrs,
                res_snippet=res_snippet,
                error_code=err_code,
                error_message=err_msg,
                actor=worker_id,
                created_at=done_at,
            )

    return {
        "ok": is_2xx,
        "message_id": int(message_id),
        "correlation_id": correlation_id,
        "b_status": final_b_status,
        "overall_status": final_overall_status,
        "http_status": http_status_val,
        "b_ack_ref": b_ack_ref,
        "error_code": err_code,
        "error_message": err_msg,
    }


def _extract_callback_token(
    headers_ci: Mapping[str, str],
    parsed_body: Any,
    route_row: Mapping[Any, Any],
) -> str | None:
    # 1. Header chuẩn X-Callback-Token
    cand = headers_ci.get("x-callback-token")
    if cand and cand.strip():
        return cand.strip()

    # 2. Header cấu hình riêng khi B_CALLBACK_EMBED_MODE='HEADER'
    embed_mode = str(route_row.get("B_CALLBACK_EMBED_MODE") or "JSON_BODY").strip().upper()
    token_key = str(route_row.get("B_CALLBACK_TOKEN_KEY") or "").strip()
    if embed_mode == "HEADER" and token_key:
        cand = headers_ci.get(token_key.lower())
        if cand and cand.strip():
            return cand.strip()

    # 3. Authorization: Bearer <token>
    auth_hdr = headers_ci.get("authorization")
    if auth_hdr:
        parts = auth_hdr.strip().split()
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip()

    # 4. Trong JSON body
    if isinstance(parsed_body, Mapping):
        if token_key:
            val = get_nested_path(parsed_body, token_key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for path in ("callback_token", "callback.token"):
            val = get_nested_path(parsed_body, path)
            if isinstance(val, str) and val.strip():
                return val.strip()

    return None


def receive_b_callback(
    engine: Engine,
    correlation_id: str,
    raw_body: bytes,
    headers: Mapping[str, str],
    *,
    now: datetime | None = None,
) -> tuple[int, dict[str, Any]]:
    """Nhận kết quả Callback từ Hệ thống B, kiểm tra 1-time token/HMAC và xử lý Late Callback."""
    eff_now = normalize_utc_naive(now)
    corr = str(correlation_id or "").strip()

    with engine.connect() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.CORRELATION_ID == corr))
            .mappings()
            .first()
        )
        if msg is None:
            return 404, {
                "ok": False,
                "code": str(ErrorCode.RELAY_MESSAGE_NOT_FOUND),
                "message": f"Không tìm thấy thông điệp với correlation_id='{corr}'.",
            }
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"])))
            .mappings()
            .first()
        )
        if route is None:
            return 404, {
                "ok": False,
                "code": str(ErrorCode.RELAY_ROUTE_NOT_FOUND),
                "message": "Không tìm thấy tuyến trung chuyển của thông điệp.",
            }

    max_bytes = min(int(route["MAX_PAYLOAD_BYTES"] or DEFAULT_MAX_PAYLOAD_BYTES), MAX_ALLOWED_PAYLOAD_BYTES)
    if len(raw_body) > max_bytes:
        return 413, {
            "ok": False,
            "code": str(ErrorCode.RELAY_PAYLOAD_TOO_LARGE),
            "message": f"Kích thước payload callback vượt quá giới hạn cho phép ({max_bytes} bytes).",
        }

    headers_ci = {str(k).lower(): str(v) for k, v in headers.items()}
    parsed_body = _parse_json_or_none(raw_body)
    token = _extract_callback_token(headers_ci, parsed_body, route)
    stored_hash = str(msg.get("CALLBACK_TOKEN_HASH") or "").strip()

    # Kiểm tra mã thông báo 1 lần: thiếu/sai -> 401, đã dùng -> 409, hết hạn -> 401
    if not token or not stored_hash:
        return 401, {
            "ok": False,
            "code": ErrorCode.RELAY_CALLBACK_TOKEN_INVALID.value,
            "message": "Thiếu hoặc sai mã xác thực callback (callback_token).",
        }
    provided_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(provided_hash, stored_hash):
        return 401, {
            "ok": False,
            "code": ErrorCode.RELAY_CALLBACK_TOKEN_INVALID.value,
            "message": "Mã xác thực callback (callback_token) không khớp.",
        }
    if msg.get("CALLBACK_TOKEN_USED_AT") is not None:
        return 409, {
            "ok": False,
            "code": ErrorCode.RELAY_CALLBACK_TOKEN_USED.value,
            "message": "Mã xác thực callback một lần đã được sử dụng trước đó.",
        }
    exp_at = msg.get("CALLBACK_TOKEN_EXP_AT")
    if isinstance(exp_at, datetime) and eff_now > exp_at:
        return 401, {
            "ok": False,
            "code": ErrorCode.RELAY_CALLBACK_TOKEN_EXPIRED.value,
            "message": "Mã xác thực callback đã hết hiệu lực.",
        }

    # Xác thực lớp 2 HMAC nếu tuyến bật TOKEN_AND_HMAC
    cb_auth_mode = str(route.get("B_CALLBACK_AUTH_MODE") or "TOKEN_ONLY").strip().upper()
    if cb_auth_mode == "TOKEN_AND_HMAC":
        cb_secret = decrypt_secret(str(route.get("B_CALLBACK_SECRET_ENC") or ""))
        now_ts = _dt_to_epoch(eff_now) if now is not None else None
        sig_hdr = headers_ci.get("x-reconhub-signature") or headers_ci.get("x-callback-signature")
        ts_hdr = headers_ci.get("x-reconhub-timestamp") or headers_ci.get("x-callback-timestamp")
        ok_hmac, hmac_err = verify_webhook_hmac(cb_secret, raw_body, sig_hdr, ts_hdr, now_ts=now_ts)
        if not ok_hmac:
            return 401, {
                "ok": False,
                "code": ErrorCode.RELAY_AUTH_INVALID.value,
                "message": hmac_err or "Chữ ký HMAC callback từ Hệ thống B không hợp lệ.",
            }

    msg_id = int(msg["ID"])
    is_late = str(msg["B_STATUS"]).upper() == "TIMEOUT_WAITING_B"
    late_policy = str(route.get("B_LATE_CALLBACK_POLICY") or "ACCEPT_AND_DELIVER").strip().upper()

    extra_sens_hdrs: list[str] = ["x-callback-token"]
    if str(route.get("B_CALLBACK_EMBED_MODE") or "").upper() == "HEADER":
        extra_sens_hdrs.append(str(route.get("B_CALLBACK_TOKEN_KEY") or "X-Callback-Token"))
    redacted_hdrs = _redact_relay_headers(headers, extra_sensitive_names=extra_sens_hdrs, redact_tokens=(token,))
    cb_snippet = _safe_snippet(raw_body, redact_tokens=(token,))

    # Nhánh Late Callback — REJECT
    if is_late and late_policy == "REJECT":
        with engine.begin() as conn:
            _insert_hop_log(
                conn,
                message_id=msg_id,
                hop_type="LATE_CALLBACK",
                hop_status="ERROR",
                http_status=409,
                req_headers=redacted_hdrs,
                req_snippet=cb_snippet,
                error_code=ErrorCode.RELAY_CALLBACK_REJECTED.value,
                error_message="Callback đến trễ sau khi quá hạn chờ và bị từ chối theo chính sách REJECT.",
                actor="system-b",
                created_at=eff_now,
            )
        return 409, {
            "ok": False,
            "code": ErrorCode.RELAY_CALLBACK_REJECTED.value,
            "message": "Callback đến trễ sau khi quá hạn chờ và bị từ chối theo chính sách tuyến.",
        }

    # Nhánh Late Callback — LOG_ONLY
    if is_late and late_policy == "LOG_ONLY":
        with engine.begin() as conn:
            upd = conn.execute(
                update(recon_relay_message)
                .where(
                    recon_relay_message.c.ID == msg_id,
                    recon_relay_message.c.CALLBACK_TOKEN_USED_AT.is_(None),
                )
                .values(
                    CALLBACK_TOKEN_USED_AT=eff_now,
                    UPDATED_AT=eff_now,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )
            if upd.rowcount != 1:
                return 409, {
                    "ok": False,
                    "code": ErrorCode.RELAY_CALLBACK_TOKEN_USED.value,
                    "message": "Mã xác thực callback một lần đã được sử dụng trước đó.",
                }
            _insert_hop_log(
                conn,
                message_id=msg_id,
                hop_type="LATE_CALLBACK",
                hop_status="LATE",
                http_status=200,
                req_headers=redacted_hdrs,
                req_snippet=cb_snippet,
                actor="system-b",
                created_at=eff_now,
            )
        return 200, {
            "ok": True,
            "correlation_id": corr,
            "late_callback": True,
            "policy": "LOG_ONLY",
            "b_status": str(msg["B_STATUS"]),
            "a_push_status": str(msg["A_PUSH_STATUS"]),
            "overall_status": str(msg["OVERALL_STATUS"]),
        }

    # Nhánh Callback hợp lệ (đúng hạn hoặc Late Callback chính sách ACCEPT_AND_DELIVER)
    res_text, res_storage_path, res_sha256, res_bytes_len = _persist_relay_payload(raw_body)
    is_biz_error = isinstance(parsed_body, Mapping) and str(parsed_body.get("status", "")).strip().upper() == "ERROR"
    new_b_status = "CALLBACK_ERROR" if is_biz_error else "CALLBACK_RECEIVED"

    push_enabled = str(route.get("A_PUSH_ENABLED") or "N").upper() == "Y"
    effective_push_url = str(msg.get("REPLY_TO_URL") or route.get("A_CALLBACK_URL") or "").strip()

    if push_enabled and effective_push_url:
        new_a_push_status = "PENDING_PUSH"
        new_overall_status = "B_ERROR" if is_biz_error else "B_COMPLETED"
        next_retry_at: datetime | None = eff_now
        completed_at: datetime | None = None
    else:
        new_a_push_status = "SKIPPED"
        new_overall_status = "B_ERROR" if is_biz_error else "COMPLETED"
        next_retry_at = None
        completed_at = eff_now

    biz_err_code: str | None = None
    biz_err_msg: str | None = None
    if is_biz_error:
        raw_ec = parsed_body.get("error_code") if isinstance(parsed_body, Mapping) else None
        raw_em = parsed_body.get("error_message") if isinstance(parsed_body, Mapping) else None
        biz_err_code = str(raw_ec or "B_BUSINESS_ERROR").strip()[:64]
        biz_err_msg = str(raw_em or "Hệ thống B trả về kết quả lỗi nghiệp vụ.").strip()[:1000]

    with engine.begin() as conn:
        upd = conn.execute(
            update(recon_relay_message)
            .where(
                recon_relay_message.c.ID == msg_id,
                recon_relay_message.c.CALLBACK_TOKEN_USED_AT.is_(None),
            )
            .values(
                CALLBACK_TOKEN_USED_AT=eff_now,
                B_STATUS=new_b_status,
                A_PUSH_STATUS=new_a_push_status,
                OVERALL_STATUS=new_overall_status,
                B_CALLBACK_AT=eff_now,
                RES_PAYLOAD_TEXT=res_text,
                RES_STORAGE_PATH=res_storage_path,
                RES_PAYLOAD_SHA256=res_sha256,
                RES_PAYLOAD_BYTES=res_bytes_len,
                NEXT_RETRY_AT=next_retry_at,
                COMPLETED_AT=completed_at,
                LAST_ERROR_CODE=biz_err_code,
                LAST_ERROR_MSG=biz_err_msg,
                UPDATED_AT=eff_now,
                ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
            )
        )
        if upd.rowcount != 1:
            return 409, {
                "ok": False,
                "code": ErrorCode.RELAY_CALLBACK_TOKEN_USED.value,
                "message": "Mã xác thực callback một lần đã được sử dụng trước đó.",
            }
        _insert_hop_log(
            conn,
            message_id=msg_id,
            hop_type="LATE_CALLBACK" if is_late else "B_CALLBACK",
            hop_status="LATE" if is_late else ("ERROR" if is_biz_error else "OK"),
            http_status=200,
            req_headers=redacted_hdrs,
            req_snippet=cb_snippet,
            error_code=biz_err_code,
            error_message=biz_err_msg,
            actor="system-b",
            created_at=eff_now,
        )

    return 200, {
        "ok": True,
        "correlation_id": corr,
        "late_callback": is_late,
        "policy": late_policy if is_late else None,
        "b_status": new_b_status,
        "a_push_status": new_a_push_status,
        "overall_status": new_overall_status,
    }


def _build_outbound_a_payload(
    *,
    msg_row: Mapping[Any, Any],
    route_row: Mapping[Any, Any],
    res_bytes: bytes,
) -> bytes:
    mode = str(route_row.get("B_TO_A_PAYLOAD_MODE") or "PASSTHROUGH").strip().upper()
    if mode == "CUSTOM_JSON" and route_row.get("B_TO_A_PAYLOAD_TPL"):
        parsed_res = _parse_json_or_none(res_bytes)
        envelope = {
            "correlation_id": str(msg_row["CORRELATION_ID"]),
            "route_code": str(route_row["CODE"]),
            "external_ref": msg_row.get("EXTERNAL_REF"),
            "b_status": str(msg_row["B_STATUS"]),
            "b_ack_ref": msg_row.get("B_ACK_REF"),
            "data": parsed_res if isinstance(parsed_res, Mapping) else {"result": parsed_res},
            "result": parsed_res,
        }
        transformed = transform_outbound_payload(
            envelope,
            payload_mode="CUSTOM_JSON",
            payload_template=str(route_row["B_TO_A_PAYLOAD_TPL"]),
        )
        return json.dumps(transformed, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    return res_bytes


def deliver_push_to_a(
    engine: Engine,
    message_id: int,
    *,
    worker_id: str = "relay-worker",
    now: datetime | None = None,
    client: httpx.Client | None = None,
    resolver: ResolverFn | None = None,
    allow_loopback_for_test: bool | None = None,
) -> dict[str, Any]:
    """Đẩy kết quả từ Hệ thống B về Hệ thống A (tách bạch trạng thái B để Pull A luôn hoạt động)."""
    eff_now = normalize_utc_naive(now)

    with engine.connect() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)))
            .mappings()
            .first()
        )
        if msg is None:
            raise ServiceError(ErrorCode.RELAY_MESSAGE_NOT_FOUND, f"Không tìm thấy thông điệp Relay id={message_id}.")
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"])))
            .mappings()
            .first()
        )
        if route is None:
            raise ServiceError(ErrorCode.RELAY_ROUTE_NOT_FOUND, f"Không tìm thấy tuyến id={msg['ROUTE_ID']}.")

    correlation_id = str(msg["CORRELATION_ID"])
    route_code = str(route["CODE"])
    b_status = str(msg["B_STATUS"])
    is_biz_error = b_status.upper() == "CALLBACK_ERROR"
    target_url = str(msg.get("REPLY_TO_URL") or route.get("A_CALLBACK_URL") or "").strip()

    if not target_url:
        final_overall = "B_ERROR" if is_biz_error else "COMPLETED"
        with engine.begin() as conn:
            conn.execute(
                update(recon_relay_message)
                .where(recon_relay_message.c.ID == int(message_id))
                .values(
                    A_PUSH_STATUS="SKIPPED",
                    OVERALL_STATUS=final_overall,
                    COMPLETED_AT=eff_now,
                    NEXT_RETRY_AT=None,
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    UPDATED_AT=eff_now,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )
        return {
            "ok": True,
            "skipped": True,
            "message_id": int(message_id),
            "correlation_id": correlation_id,
            "a_push_status": "SKIPPED",
            "overall_status": final_overall,
        }

    res_bytes = _load_relay_payload(msg.get("RES_PAYLOAD_TEXT"), msg.get("RES_STORAGE_PATH"))
    if res_bytes is None:
        res_bytes = b"{}"
    push_bytes = _build_outbound_a_payload(msg_row=msg, route_row=route, res_bytes=res_bytes)

    push_headers: dict[str, str] = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Correlation-Id": correlation_id,
        "X-Relay-Route": route_code,
        "X-Relay-Status": b_status,
    }
    a_push_auth_hdrs = _build_static_auth_headers(
        str(route.get("A_PUSH_AUTH_TYPE") or "NONE"),
        route.get("A_PUSH_AUTH_CONFIG_ENC"),
    )
    push_headers.update(a_push_auth_hdrs)
    a_extra_sens_hdrs: list[str] = [str(hk) for hk in a_push_auth_hdrs.keys()]
    a_push_auth_cfg = decrypt_json_dict(route.get("A_PUSH_AUTH_CONFIG_ENC"))
    for cfg_key in ("header_name", "api_key_header", "header"):
        if a_push_auth_cfg.get(cfg_key):
            a_extra_sens_hdrs.append(str(a_push_auth_cfg[cfg_key]))
    push_secret = decrypt_secret(str(route.get("A_PUSH_SECRET_ENC") or ""))
    if push_secret:
        ts_unix = _dt_to_epoch(eff_now)
        push_headers["X-ReconHub-Signature"] = sign_webhook_payload(push_secret, ts_unix, push_bytes)
        push_headers["X-ReconHub-Timestamp"] = str(ts_unix)

    allow_private = str(route.get("ALLOW_PRIVATE_NET") or "N").upper() == "Y"
    is_mock = str(route.get("IS_MOCK_ROUTE") or "N").upper() == "Y"
    eff_allow_loopback = (
        allow_loopback_for_test
        if allow_loopback_for_test is not None
        else is_mock_loopback_allowed(target_url, is_mock_route=is_mock)
    )
    timeout_sec = float(route.get("A_PUSH_TIMEOUT_SEC") or 15)

    # Gọi HTTP Push A NGOÀI transaction DB
    resp = send_safe_http_request(
        method="POST",
        url=target_url,
        headers=push_headers,
        content=push_bytes,
        timeout_sec=timeout_sec,
        allow_private_net=allow_private,
        allow_loopback_for_test=eff_allow_loopback,
        client=client,
        resolver=resolver,
    )

    done_at = normalize_utc_naive(now) if now is not None else utc_now_naive()
    new_attempt = int(msg["A_PUSH_ATTEMPT_COUNT"] or 0) + 1
    max_retries = int(route["MAX_RETRIES"] if route.get("MAX_RETRIES") is not None else 5)
    http_status_val: int | None = resp.status_code if resp.status_code > 0 else None
    is_2xx = 200 <= resp.status_code < 300 and resp.error_code is None

    redacted_req_hdrs = _redact_relay_headers(push_headers, extra_sensitive_names=a_extra_sens_hdrs)
    redacted_res_hdrs = _redact_relay_headers(resp.headers)
    req_snippet = _safe_snippet(push_bytes)
    res_snippet = _safe_snippet(resp.body_bytes)
    logged_url = _redact_url_query(resp.final_url or target_url)

    err_code: str | None = None
    err_msg: str | None = None
    final_a_push_status: str
    final_overall_status: str

    with engine.begin() as conn:
        if is_2xx:
            final_a_push_status = "DELIVERED"
            final_overall_status = "B_ERROR" if is_biz_error else "COMPLETED"
            conn.execute(
                update(recon_relay_message)
                .where(recon_relay_message.c.ID == int(message_id))
                .values(
                    A_PUSH_STATUS=final_a_push_status,
                    OVERALL_STATUS=final_overall_status,
                    A_PUSH_ATTEMPT_COUNT=new_attempt,
                    COMPLETED_AT=done_at,
                    NEXT_RETRY_AT=None,
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    UPDATED_AT=done_at,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )
            _insert_hop_log(
                conn,
                message_id=int(message_id),
                hop_type="PUSH_TO_A",
                hop_status="OK",
                http_status=http_status_val,
                latency_ms=resp.latency_ms,
                target_url=logged_url,
                req_headers=redacted_req_hdrs,
                req_snippet=req_snippet,
                res_headers=redacted_res_hdrs,
                res_snippet=res_snippet,
                actor=worker_id,
                created_at=done_at,
            )
        else:
            is_permanent_4xx = bool(
                400 <= resp.status_code < 500
                and resp.status_code not in _RETRYABLE_4XX_CODES
            )
            is_permanent = bool(resp.is_ssrf or is_permanent_4xx or new_attempt >= max_retries)
            err_code = (
                str(ErrorCode.SSRF_BLOCKED)
                if resp.is_ssrf
                else (
                    resp.error_code
                    or (f"HTTP_{http_status_val}" if http_status_val is not None else "PUSH_A_ERROR")
                )
            )
            err_msg = (
                resp.error_message
                or (
                    f"Hệ thống A trả mã lỗi HTTP {http_status_val}."
                    if http_status_val is not None
                    else "Không thể đẩy kết quả về Hệ thống A."
                )
            )[:1000]

            if is_permanent:
                final_a_push_status = "DLQ"
                final_overall_status = "DLQ"
                next_retry_at: datetime | None = None
            else:
                backoff_sec = compute_outbox_backoff_seconds(new_attempt)
                final_a_push_status = "PENDING_PUSH"
                final_overall_status = "PUSH_A_FAILED"
                next_retry_at = done_at + timedelta(seconds=backoff_sec)

            # Giữ nguyên B_STATUS để Hệ thống A vẫn có thể Pull lấy result_payload!
            conn.execute(
                update(recon_relay_message)
                .where(recon_relay_message.c.ID == int(message_id))
                .values(
                    A_PUSH_STATUS=final_a_push_status,
                    OVERALL_STATUS=final_overall_status,
                    A_PUSH_ATTEMPT_COUNT=new_attempt,
                    NEXT_RETRY_AT=next_retry_at,
                    LOCKED_BY=None,
                    LOCKED_AT=None,
                    LAST_ERROR_CODE=err_code,
                    LAST_ERROR_MSG=err_msg,
                    UPDATED_AT=done_at,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )
            _insert_hop_log(
                conn,
                message_id=int(message_id),
                hop_type="PUSH_TO_A",
                hop_status="ERROR",
                http_status=http_status_val,
                latency_ms=resp.latency_ms,
                target_url=logged_url,
                req_headers=redacted_req_hdrs,
                req_snippet=req_snippet,
                res_headers=redacted_res_hdrs,
                res_snippet=res_snippet,
                error_code=err_code,
                error_message=err_msg,
                actor=worker_id,
                created_at=done_at,
            )

    return {
        "ok": is_2xx,
        "message_id": int(message_id),
        "correlation_id": correlation_id,
        "a_push_status": final_a_push_status,
        "overall_status": final_overall_status,
        "http_status": http_status_val,
        "error_code": err_code,
        "error_message": err_msg,
    }


def build_workflow_steps(
    msg_row: Mapping[Any, Any],
    hop_rows: Sequence[Mapping[Any, Any]],
) -> list[dict[str, Any]]:
    """Hàm thuần dựng 5 chặng Workflow chuẩn cho UI sơ đồ và API Pull trạng thái."""
    latest_by_type: dict[str, Mapping[str, Any]] = {}
    for hop in hop_rows:
        h_type = str(hop.get("HOP_TYPE") or "").upper()
        if h_type:
            latest_by_type[h_type] = hop

    b_status = str(msg_row.get("B_STATUS") or "PENDING_SEND").upper()
    a_push_status = str(msg_row.get("A_PUSH_STATUS") or "NOT_READY").upper()
    overall_status = str(msg_row.get("OVERALL_STATUS") or "ACCEPTED").upper()
    b_attempts = int(msg_row.get("B_ATTEMPT_COUNT") or 0)
    a_push_attempts = int(msg_row.get("A_PUSH_ATTEMPT_COUNT") or 0)
    a_pull_count = int(msg_row.get("A_PULL_COUNT") or 0)

    # Bước 1: A gửi vào Hub
    hop_a_in = latest_by_type.get("A_IN")
    step_1: dict[str, Any] = {
        "step_key": "A_IN",
        "step_no": 1,
        "label": "A gửi vào Hub",
        "status": "DONE",
        "hop_type": "A_IN",
        "timestamp": to_iso((hop_a_in or {}).get("CREATED_AT") or msg_row.get("CREATED_AT")),
        "http_status": int(hop_a_in["HTTP_STATUS"]) if hop_a_in and hop_a_in.get("HTTP_STATUS") is not None else 202,
        "latency_ms": hop_a_in.get("LATENCY_MS") if hop_a_in else None,
        "summary": f"Đã tiếp nhận ({int(msg_row.get('REQ_PAYLOAD_BYTES') or 0)} bytes)",
        "error_message": None,
    }

    # Bước 2: Gửi B & nhận ACK
    hop_b_ack = latest_by_type.get("B_ACK")
    hop_send_b = latest_by_type.get("SEND_TO_B")
    hop_s2 = hop_b_ack or hop_send_b
    if b_status in ("WAITING_B_RESULT", "CALLBACK_RECEIVED", "CALLBACK_ERROR", "TIMEOUT_WAITING_B"):
        s2_status = "DONE"
        s2_hop_type: str | None = "B_ACK" if hop_b_ack else "SEND_TO_B"
        ack_ref = msg_row.get("B_ACK_REF")
        s2_summary = f"Đã nhận ACK ({ack_ref})" if ack_ref else "Đã gửi B và nhận ACK"
        s2_err = None
    elif b_status == "SENDING":
        s2_status = "ACTIVE"
        s2_hop_type = "SEND_TO_B"
        s2_summary = "Đang gửi sang Hệ thống B"
        s2_err = None
    elif b_status in ("SEND_B_FAILED", "DLQ") or overall_status == "SEND_B_FAILED" or (
        b_status == "PENDING_SEND" and b_attempts > 0
    ):
        s2_status = "ERROR"
        s2_hop_type = "SEND_TO_B"
        s2_summary = f"Gửi B lỗi (lần {b_attempts})"
        s2_err = (hop_send_b or {}).get("ERROR_MESSAGE") or msg_row.get("LAST_ERROR_MSG")
    else:
        s2_status = "PENDING"
        s2_hop_type = None
        s2_summary = "Chờ Worker gửi sang B"
        s2_err = None

    step_2: dict[str, Any] = {
        "step_key": "B_ACK",
        "step_no": 2,
        "label": "Gửi B & nhận ACK",
        "status": s2_status,
        "hop_type": s2_hop_type,
        "timestamp": to_iso((hop_s2 or {}).get("CREATED_AT") or msg_row.get("B_ACK_AT")),
        "http_status": int(hop_s2["HTTP_STATUS"]) if hop_s2 and hop_s2.get("HTTP_STATUS") is not None else None,
        "latency_ms": hop_s2.get("LATENCY_MS") if hop_s2 else None,
        "summary": s2_summary,
        "error_message": str(s2_err) if s2_err else None,
    }

    # Bước 3: B xử lý & Callback
    hop_cb = latest_by_type.get("B_CALLBACK")
    hop_late = latest_by_type.get("LATE_CALLBACK")
    hop_timeout = latest_by_type.get("TIMEOUT")
    hop_s3 = hop_cb or hop_late or hop_timeout
    if b_status == "CALLBACK_RECEIVED":
        s3_status = "DONE"
        s3_hop_type: str | None = "LATE_CALLBACK" if (hop_late and not hop_cb) else "B_CALLBACK"
        s3_summary = "Đã nhận Callback thành công"
        s3_err = None
    elif b_status == "CALLBACK_ERROR":
        s3_status = "ERROR"
        s3_hop_type = "LATE_CALLBACK" if (hop_late and not hop_cb) else "B_CALLBACK"
        s3_summary = "B trả lỗi nghiệp vụ qua Callback"
        s3_err = (hop_s3 or {}).get("ERROR_MESSAGE") or msg_row.get("LAST_ERROR_MSG")
    elif b_status == "TIMEOUT_WAITING_B":
        s3_status = "TIMEOUT"
        s3_hop_type = "TIMEOUT"
        s3_summary = "Quá thời hạn chờ Callback từ B"
        s3_err = (hop_timeout or {}).get("ERROR_MESSAGE") or msg_row.get("LAST_ERROR_MSG")
    elif b_status == "WAITING_B_RESULT":
        s3_status = "ACTIVE"
        s3_hop_type = None
        s3_summary = "Đang chờ B xử lý và gửi Callback"
        s3_err = None
    else:
        s3_status = "PENDING"
        s3_hop_type = None
        s3_summary = "Chưa đến chặng chờ Callback"
        s3_err = None

    step_3: dict[str, Any] = {
        "step_key": "B_CALLBACK",
        "step_no": 3,
        "label": "B xử lý & Callback",
        "status": s3_status,
        "hop_type": s3_hop_type,
        "timestamp": to_iso((hop_s3 or {}).get("CREATED_AT") or msg_row.get("B_CALLBACK_AT")),
        "http_status": int(hop_s3["HTTP_STATUS"]) if hop_s3 and hop_s3.get("HTTP_STATUS") is not None else None,
        "latency_ms": hop_s3.get("LATENCY_MS") if hop_s3 else None,
        "summary": s3_summary,
        "error_message": str(s3_err) if s3_err else None,
    }

    # Bước 4a: Đẩy kết quả về A (Push)
    hop_push = latest_by_type.get("PUSH_TO_A")
    if a_push_status == "DELIVERED":
        s4_status = "DONE"
        s4_hop_type: str | None = "PUSH_TO_A"
        s4_summary = "Đã đẩy kết quả thành công về A"
        s4_err = None
    elif a_push_status == "SKIPPED":
        s4_status = "SKIPPED"
        s4_hop_type = None
        s4_summary = "Bỏ qua Push (A tự Pull)"
        s4_err = None
    elif a_push_status in ("PUSH_FAILED", "DLQ") or overall_status == "PUSH_A_FAILED" or (
        a_push_status == "PENDING_PUSH" and a_push_attempts > 0
    ):
        s4_status = "ERROR"
        s4_hop_type = "PUSH_TO_A"
        s4_summary = f"Đẩy Push về A lỗi (lần {a_push_attempts})"
        s4_err = (hop_push or {}).get("ERROR_MESSAGE") or msg_row.get("LAST_ERROR_MSG")
    elif a_push_status in ("SENDING", "PENDING_PUSH"):
        s4_status = "ACTIVE"
        s4_hop_type = "PUSH_TO_A" if hop_push else None
        s4_summary = "Đang chờ/thực hiện đẩy về A"
        s4_err = None
    else:
        s4_status = "PENDING"
        s4_hop_type = None
        s4_summary = "Chờ kết quả từ B"
        s4_err = None

    step_4: dict[str, Any] = {
        "step_key": "PUSH_A",
        "step_no": 4,
        "label": "Đẩy kết quả về A (Push)",
        "status": s4_status,
        "hop_type": s4_hop_type,
        "timestamp": to_iso((hop_push or {}).get("CREATED_AT")),
        "http_status": int(hop_push["HTTP_STATUS"]) if hop_push and hop_push.get("HTTP_STATUS") is not None else None,
        "latency_ms": hop_push.get("LATENCY_MS") if hop_push else None,
        "summary": s4_summary,
        "error_message": str(s4_err) if s4_err else None,
    }

    # Bước 4b: A chủ động tra cứu (Pull)
    hop_pull = latest_by_type.get("A_PULL")
    if a_pull_count > 0:
        s5_status = "DONE"
        s5_hop_type: str | None = "A_PULL"
        s5_summary = f"A đã tra cứu {a_pull_count} lần"
    else:
        s5_status = "PENDING"
        s5_hop_type = None
        s5_summary = "Chưa có lượt tra cứu Pull"

    step_5: dict[str, Any] = {
        "step_key": "PULL_A",
        "step_no": 5,
        "label": "A chủ động tra cứu (Pull)",
        "status": s5_status,
        "hop_type": s5_hop_type,
        "timestamp": to_iso(msg_row.get("A_LAST_PULL_AT") or (hop_pull or {}).get("CREATED_AT")),
        "http_status": int(hop_pull["HTTP_STATUS"]) if hop_pull and hop_pull.get("HTTP_STATUS") is not None else None,
        "latency_ms": hop_pull.get("LATENCY_MS") if hop_pull else None,
        "summary": s5_summary,
        "error_message": None,
    }

    return [step_1, step_2, step_3, step_4, step_5]


def pull_message_status(
    engine: Engine,
    correlation_id: str,
    headers: Mapping[str, str],
    *,
    now: datetime | None = None,
    skip_auth: bool = False,
    actor: str = "system-a",
) -> tuple[int, dict[str, Any]]:
    """Hệ thống A chủ động tra cứu trạng thái & kết quả thông điệp (chống IDOR chéo tuyến)."""
    eff_now = normalize_utc_naive(now)
    corr = str(correlation_id or "").strip()

    with engine.connect() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.CORRELATION_ID == corr))
            .mappings()
            .first()
        )
        if msg is None:
            return 404, {
                "ok": False,
                "code": str(ErrorCode.RELAY_MESSAGE_NOT_FOUND),
                "message": f"Không tìm thấy thông điệp với correlation_id='{corr}'.",
            }
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"])))
            .mappings()
            .first()
        )
        if route is None:
            return 404, {
                "ok": False,
                "code": str(ErrorCode.RELAY_ROUTE_NOT_FOUND),
                "message": "Không tìm thấy tuyến của thông điệp.",
            }

    if not skip_auth:
        now_ts = _dt_to_epoch(eff_now) if now is not None else None
        ok_auth, auth_err = verify_route_a_auth(route, b"", headers, now_ts=now_ts)
        if not ok_auth:
            return 401, {
                "ok": False,
                "code": str(ErrorCode.RELAY_AUTH_INVALID),
                "message": auth_err or "Xác thực Hệ thống A không hợp lệ cho tuyến này.",
            }

    msg_id = int(msg["ID"])
    redacted_hdrs = _redact_relay_headers(
        headers,
        extra_sensitive_names=(str(route.get("A_SIGNATURE_HEADER") or DEFAULT_A_SIGNATURE_HEADER),),
    )

    with engine.begin() as conn:
        conn.execute(
            update(recon_relay_message)
            .where(recon_relay_message.c.ID == msg_id)
            .values(
                A_PULL_COUNT=recon_relay_message.c.A_PULL_COUNT + 1,
                A_LAST_PULL_AT=eff_now,
                UPDATED_AT=eff_now,
            )
        )
        _insert_hop_log(
            conn,
            message_id=msg_id,
            hop_type="A_PULL",
            hop_status="OK",
            http_status=200,
            req_headers=redacted_hdrs,
            actor=actor,
            created_at=eff_now,
        )
        updated_msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == msg_id))
            .mappings()
            .one()
        )
        hops = (
            conn.execute(
                select(recon_relay_hop_log)
                .where(recon_relay_hop_log.c.MESSAGE_ID == msg_id)
                .order_by(recon_relay_hop_log.c.CREATED_AT.asc(), recon_relay_hop_log.c.ID.asc())
            )
            .mappings()
            .all()
        )

    b_status = str(updated_msg["B_STATUS"])
    purged_at = updated_msg.get("PAYLOAD_PURGED_AT")
    has_result_state = b_status in ("CALLBACK_RECEIVED", "CALLBACK_ERROR")
    result_available = has_result_state and purged_at is None
    result_payload: Any = None
    purged_msg: str | None = None

    if result_available:
        res_bytes = _load_relay_payload(
            updated_msg.get("RES_PAYLOAD_TEXT"),
            updated_msg.get("RES_STORAGE_PATH"),
        )
        if res_bytes is not None:
            parsed_res = _parse_json_or_none(res_bytes)
            result_payload = parsed_res if parsed_res is not None else res_bytes.decode("utf-8", errors="replace")
    elif purged_at is not None:
        purged_msg = f"Dữ liệu payload đã xóa lúc {to_iso(purged_at)}"
        if has_result_state:
            result_payload = {"purged": True, "message": purged_msg}

    retry_after_sec: int | None = (
        None if b_status in ("CALLBACK_RECEIVED", "CALLBACK_ERROR", "DLQ", "TIMEOUT_WAITING_B") else 5
    )
    steps = build_workflow_steps(updated_msg, hops)

    return 200, {
        "correlation_id": corr,
        "route_code": str(route["CODE"]),
        "external_ref": updated_msg.get("EXTERNAL_REF"),
        "overall_status": str(updated_msg["OVERALL_STATUS"]),
        "b_status": b_status,
        "a_push_status": str(updated_msg["A_PUSH_STATUS"]),
        "b_ack_ref": updated_msg.get("B_ACK_REF"),
        "a_pull_count": int(updated_msg["A_PULL_COUNT"] or 0),
        "result_available": result_available,
        "result_payload": result_payload,
        "payload_purged_message": purged_msg,
        "retry_after_sec": retry_after_sec,
        "steps": steps,
        "last_error_code": updated_msg.get("LAST_ERROR_CODE"),
        "last_error_message": updated_msg.get("LAST_ERROR_MSG"),
        "created_at": to_iso(updated_msg["CREATED_AT"]),
        "updated_at": to_iso(updated_msg.get("UPDATED_AT")),
        "completed_at": to_iso(updated_msg.get("COMPLETED_AT")),
    }


def scan_b_timeouts(engine: Engine, *, now: datetime | None = None) -> int:
    """Quét các thông điệp đang `WAITING_B_RESULT` quá hạn `B_DEADLINE_AT` và chuyển sang `TIMEOUT_WAITING_B`."""
    eff_now = normalize_utc_naive(now)
    timed_out_count = 0

    with engine.begin() as conn:
        expired_ids = [
            int(r[0])
            for r in conn.execute(
                select(recon_relay_message.c.ID)
                .where(
                    recon_relay_message.c.B_STATUS == "WAITING_B_RESULT",
                    recon_relay_message.c.B_DEADLINE_AT.is_not(None),
                    recon_relay_message.c.B_DEADLINE_AT < eff_now,
                )
                .order_by(recon_relay_message.c.B_DEADLINE_AT.asc(), recon_relay_message.c.ID.asc())
                .limit(200)
            ).all()
        ]
        for mid in expired_ids:
            upd = conn.execute(
                update(recon_relay_message)
                .where(
                    recon_relay_message.c.ID == mid,
                    recon_relay_message.c.B_STATUS == "WAITING_B_RESULT",
                )
                .values(
                    B_STATUS="TIMEOUT_WAITING_B",
                    OVERALL_STATUS="TIMEOUT_WAITING_B",
                    LAST_ERROR_CODE="B_WAIT_TIMEOUT",
                    LAST_ERROR_MSG="Quá thời hạn chờ Hệ thống B gửi Callback trả kết quả.",
                    UPDATED_AT=eff_now,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )
            if upd.rowcount == 1:
                timed_out_count += 1
                _insert_hop_log(
                    conn,
                    message_id=mid,
                    hop_type="TIMEOUT",
                    hop_status="TIMEOUT",
                    error_code="B_WAIT_TIMEOUT",
                    error_message="Quá thời hạn chờ Hệ thống B gửi Callback trả kết quả.",
                    actor="relay-worker",
                    created_at=eff_now,
                )

    return timed_out_count


# ---------------------------------------------------------------------------
# UI / Management Services (@service @requires_menu("message_relay"))
# ---------------------------------------------------------------------------


def _parse_filter_dt(raw: str | None, *, end_of_day: bool = False) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    try:
        norm = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
        if len(norm) == 10 and norm[4] == "-" and norm[7] == "-":
            dt = datetime.fromisoformat(norm)
            if end_of_day:
                return dt.replace(hour=23, minute=59, second=59, microsecond=999999)
            return dt
        dt = datetime.fromisoformat(norm)
        return normalize_utc_naive(dt)
    except ValueError:
        return None


def _serialize_hop_row(row: Mapping[Any, Any]) -> dict[str, Any]:
    req_hdrs = _parse_json_or_none(row.get("REQ_HEADERS_JSON"))
    res_hdrs = _parse_json_or_none(row.get("RES_HEADERS_JSON"))
    return {
        "id": int(row["ID"]),
        "message_id": int(row["MESSAGE_ID"]),
        "hop_type": str(row["HOP_TYPE"]),
        "hop_status": str(row["HOP_STATUS"]),
        "http_status": int(row["HTTP_STATUS"]) if row.get("HTTP_STATUS") is not None else None,
        "latency_ms": int(row["LATENCY_MS"]) if row.get("LATENCY_MS") is not None else None,
        "target_url": row.get("TARGET_URL"),
        "req_headers": req_hdrs if isinstance(req_hdrs, dict) else None,
        "req_snippet": row.get("REQ_SNIPPET"),
        "res_headers": res_hdrs if isinstance(res_hdrs, dict) else None,
        "res_snippet": row.get("RES_SNIPPET"),
        "error_code": row.get("ERROR_CODE"),
        "error_message": row.get("ERROR_MESSAGE"),
        "actor": row.get("ACTOR"),
        "created_at": to_iso(row["CREATED_AT"]),
    }


def _compute_retention_warning(
    msg_row: Mapping[Any, Any],
    *,
    warn_days: int,
    now: datetime,
) -> bool:
    if msg_row.get("PAYLOAD_PURGED_AT") is not None:
        return False
    created = msg_row.get("CREATED_AT")
    if not isinstance(created, datetime):
        return False
    age_days = (now - created).total_seconds() / 86400.0
    return age_days > float(max(1, warn_days))


def _serialize_message_summary(
    row: Mapping[Any, Any],
    *,
    route_meta: Mapping[Any, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    eff_now = normalize_utc_naive(now)
    default_warn = int(get_settings().RECON_RELAY_RETENTION_WARN_DAYS or 30)
    warn_days = int((route_meta or {}).get("RETENTION_WARN_DAYS") or default_warn)
    purged_at = row.get("PAYLOAD_PURGED_AT")
    return {
        "id": int(row["ID"]),
        "route_id": int(row["ROUTE_ID"]),
        "route_code": str(route_meta["CODE"]) if route_meta else None,
        "route_name": str(route_meta["NAME"]) if route_meta else None,
        "correlation_id": str(row["CORRELATION_ID"]),
        "idempotency_key": str(row["IDEMPOTENCY_KEY"]),
        "external_ref": row.get("EXTERNAL_REF"),
        "overall_status": str(row["OVERALL_STATUS"]),
        "b_status": str(row["B_STATUS"]),
        "a_push_status": str(row["A_PUSH_STATUS"]),
        "b_ack_ref": row.get("B_ACK_REF"),
        "b_ack_at": to_iso(row.get("B_ACK_AT")),
        "b_deadline_at": to_iso(row.get("B_DEADLINE_AT")),
        "b_callback_at": to_iso(row.get("B_CALLBACK_AT")),
        "reply_to_url": row.get("REPLY_TO_URL"),
        "req_payload_bytes": int(row.get("REQ_PAYLOAD_BYTES") or 0),
        "res_payload_bytes": int(row.get("RES_PAYLOAD_BYTES") or 0),
        "b_attempt_count": int(row.get("B_ATTEMPT_COUNT") or 0),
        "a_push_attempt_count": int(row.get("A_PUSH_ATTEMPT_COUNT") or 0),
        "a_pull_count": int(row.get("A_PULL_COUNT") or 0),
        "a_last_pull_at": to_iso(row.get("A_LAST_PULL_AT")),
        "next_retry_at": to_iso(row.get("NEXT_RETRY_AT")),
        "last_error_code": row.get("LAST_ERROR_CODE"),
        "last_error_message": row.get("LAST_ERROR_MSG"),
        "payload_purged": purged_at is not None,
        "payload_purged_at": to_iso(purged_at),
        "payload_purged_by": row.get("PAYLOAD_PURGED_BY"),
        "retention_warning": _compute_retention_warning(row, warn_days=warn_days, now=eff_now),
        "row_version": int(row.get("ROW_VERSION") or 1),
        "created_at": to_iso(row["CREATED_AT"]),
        "updated_at": to_iso(row.get("UPDATED_AT")),
        "completed_at": to_iso(row.get("COMPLETED_AT")),
    }


def _masked_payload_preview(
    payload_text: str | None,
    storage_path: str | None,
    *,
    purged_at: Any,
    purged_by: Any = None,
) -> Any:
    if purged_at is not None:
        return f"Dữ liệu payload đã xóa lúc {to_iso(purged_at)}" + (
            f" bởi {purged_by}" if purged_by else ""
        )
    raw = _load_relay_payload(payload_text, storage_path)
    if raw is None:
        return None
    parsed = _parse_json_or_none(raw)
    if parsed is not None:
        masked = _mask_sensitive(parsed)
        rendered = json.dumps(masked, ensure_ascii=False, default=str)
        if len(rendered.encode("utf-8")) > _MAX_UI_JSON_PREVIEW_BYTES:
            truncated = rendered.encode("utf-8")[:_MAX_UI_JSON_PREVIEW_BYTES].decode("utf-8", errors="ignore")
            return truncated + "\n... [đã rút gọn xem trước do vượt 32 KB]"
        return masked
    return _safe_snippet(raw)


def _require_relay_operator(ctx: Ctx, engine: Engine) -> None:
    if not has_role(ctx, "ADMIN", "TEMPLATE_OWNER", "OPERATOR", "AD", "TO", "OP", engine=engine):
        raise ServiceError(
            ErrorCode.FORBIDDEN,
            "Chỉ Quản trị viên, Chủ mẫu hoặc Vận hành viên mới được phép phát lại thông điệp Relay.",
        )


@service
@requires_menu("message_relay")
def list_relay_messages(
    ctx: Ctx,
    *,
    route_id: int | None = None,
    status: str | None = None,
    search: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
    engine: Engine | None = None,
) -> list[dict[str, Any]]:
    """Tra cứu danh sách thông điệp Relay (nạp lô thông tin tuyến bằng `chunked_ints`, 0 N+1)."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    eff_limit = max(1, min(int(limit), 500))
    now = utc_now_naive()

    stmt = (
        select(recon_relay_message)
        .order_by(recon_relay_message.c.CREATED_AT.desc(), recon_relay_message.c.ID.desc())
        .limit(eff_limit)
    )
    if route_id is not None:
        stmt = stmt.where(recon_relay_message.c.ROUTE_ID == int(route_id))
    if status is not None and str(status).strip():
        st = str(status).strip().upper()
        stmt = stmt.where(recon_relay_message.c.OVERALL_STATUS == st)
    if search and str(search).strip():
        pattern = f"%{str(search).strip()}%"
        stmt = stmt.where(
            or_(
                recon_relay_message.c.CORRELATION_ID.ilike(pattern),
                recon_relay_message.c.IDEMPOTENCY_KEY.ilike(pattern),
                recon_relay_message.c.EXTERNAL_REF.ilike(pattern),
                recon_relay_message.c.B_ACK_REF.ilike(pattern),
            )
        )
    dt_from = _parse_filter_dt(date_from, end_of_day=False)
    if dt_from is not None:
        stmt = stmt.where(recon_relay_message.c.CREATED_AT >= dt_from)
    dt_to = _parse_filter_dt(date_to, end_of_day=True)
    if dt_to is not None:
        stmt = stmt.where(recon_relay_message.c.CREATED_AT <= dt_to)

    with eng.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
        route_ids = [int(r["ROUTE_ID"]) for r in rows]
        routes_by_id: dict[int, Mapping[Any, Any]] = {}
        for chunk in chunked_ints(route_ids):
            r_rows = (
                conn.execute(
                    select(
                        recon_relay_route.c.ID,
                        recon_relay_route.c.CODE,
                        recon_relay_route.c.NAME,
                        recon_relay_route.c.RETENTION_WARN_DAYS,
                    ).where(recon_relay_route.c.ID.in_(chunk))
                )
                .mappings()
                .all()
            )
            for rr in r_rows:
                routes_by_id[int(rr["ID"])] = rr

    return [
        _serialize_message_summary(r, route_meta=routes_by_id.get(int(r["ROUTE_ID"])), now=now)
        for r in rows
    ]


@service
@requires_menu("message_relay")
def get_relay_message_detail(
    ctx: Ctx,
    message_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Lấy chi tiết 1 thông điệp Relay kèm sơ đồ 5 chặng, Hop Log và payload preview đã che secret."""
    _ = ctx
    eng = engine if engine is not None else get_recon_engine()
    now = utc_now_naive()

    with eng.connect() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)))
            .mappings()
            .first()
        )
        if msg is None:
            raise ServiceError(ErrorCode.RELAY_MESSAGE_NOT_FOUND, f"Không tìm thấy thông điệp Relay id={message_id}.")
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"])))
            .mappings()
            .first()
        )
        hops = (
            conn.execute(
                select(recon_relay_hop_log)
                .where(recon_relay_hop_log.c.MESSAGE_ID == int(message_id))
                .order_by(recon_relay_hop_log.c.CREATED_AT.asc(), recon_relay_hop_log.c.ID.asc())
            )
            .mappings()
            .all()
        )

    summary = _serialize_message_summary(msg, route_meta=route, now=now)
    steps = build_workflow_steps(msg, hops)
    purged_at = msg.get("PAYLOAD_PURGED_AT")
    purged_by = msg.get("PAYLOAD_PURGED_BY")

    route_summary: dict[str, Any] | None = None
    if route is not None:
        route_summary = {
            "id": int(route["ID"]),
            "code": str(route["CODE"]),
            "name": str(route["NAME"]),
            "is_active": str(route["IS_ACTIVE"]).upper() == "Y",
            "is_mock_route": str(route["IS_MOCK_ROUTE"]).upper() == "Y",
            "b_target_url": str(route["B_TARGET_URL"]),
            "b_callback_embed_mode": str(route["B_CALLBACK_EMBED_MODE"]),
            "b_wait_timeout_sec": int(route["B_WAIT_TIMEOUT_SEC"] or 300),
            "a_push_enabled": str(route["A_PUSH_ENABLED"]).upper() == "Y",
            "a_callback_url": route.get("A_CALLBACK_URL"),
            "retention_warn_days": int(route.get("RETENTION_WARN_DAYS") or 30),
        }

    req_hdrs = _parse_json_or_none(msg.get("REQ_HEADERS_JSON"))
    purged_notice = (
        f"Dữ liệu payload đã xóa lúc {to_iso(purged_at)}" + (f" bởi {purged_by}" if purged_by else "")
        if purged_at is not None
        else None
    )

    return {
        **summary,
        "route": route_summary,
        "req_headers": req_hdrs if isinstance(req_hdrs, dict) else {},
        "req_payload_preview": _masked_payload_preview(
            msg.get("REQ_PAYLOAD_TEXT"),
            msg.get("REQ_STORAGE_PATH"),
            purged_at=purged_at,
            purged_by=purged_by,
        ),
        "res_payload_preview": _masked_payload_preview(
            msg.get("RES_PAYLOAD_TEXT"),
            msg.get("RES_STORAGE_PATH"),
            purged_at=purged_at,
            purged_by=purged_by,
        ),
        "payload_purged_message": purged_notice,
        "steps": steps,
        "hops": [_serialize_hop_row(h) for h in hops],
    }


@service
@requires_menu("message_relay")
def replay_relay_message(
    ctx: Ctx,
    message_id: int,
    stage: Literal["TO_B", "TO_A"],
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Phát lại thông điệp chọn lọc theo chặng (`TO_B` hoặc `TO_A` không gọi lại B) kèm audit log."""
    eng = engine if engine is not None else get_recon_engine()
    _require_relay_operator(ctx, eng)

    eff_stage = str(stage or "").strip().upper()
    if eff_stage not in ("TO_B", "TO_A"):
        raise ServiceError(ErrorCode.VALIDATION_ERROR, f"Chặng phát lại không hợp lệ: {stage!r} (chỉ TO_B hoặc TO_A).")

    eff_now = utc_now_naive()

    with eng.begin() as conn:
        msg = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)))
            .mappings()
            .first()
        )
        if msg is None:
            raise ServiceError(ErrorCode.RELAY_MESSAGE_NOT_FOUND, f"Không tìm thấy thông điệp Relay id={message_id}.")
        if msg.get("PAYLOAD_PURGED_AT") is not None:
            raise ServiceError(
                ErrorCode.RELAY_INVALID_STATE,
                "Không thể phát lại thông điệp đã xóa dữ liệu payload.",
            )

        route = (
            conn.execute(
                select(
                    recon_relay_route.c.ID,
                    recon_relay_route.c.CODE,
                    recon_relay_route.c.NAME,
                    recon_relay_route.c.A_PUSH_ENABLED,
                    recon_relay_route.c.RETENTION_WARN_DAYS,
                ).where(recon_relay_route.c.ID == int(msg["ROUTE_ID"]))
            )
            .mappings()
            .first()
        )

        old_snapshot = {
            "overall_status": str(msg["OVERALL_STATUS"]),
            "b_status": str(msg["B_STATUS"]),
            "a_push_status": str(msg["A_PUSH_STATUS"]),
            "b_attempt_count": int(msg["B_ATTEMPT_COUNT"] or 0),
            "a_push_attempt_count": int(msg["A_PUSH_ATTEMPT_COUNT"] or 0),
        }

        if eff_stage == "TO_B":
            if str(msg["B_STATUS"]).upper() == "SENDING" or str(msg["A_PUSH_STATUS"]).upper() == "SENDING":
                raise ServiceError(
                    ErrorCode.RELAY_INVALID_STATE,
                    "Thông điệp đang trong quá trình gửi (SENDING), không thể phát lại lúc này.",
                )
            a_push_reset = (
                "NOT_READY"
                if (route is not None and str(route.get("A_PUSH_ENABLED") or "N").upper() == "Y")
                else "SKIPPED"
            )
            new_vals: dict[str, Any] = {
                "B_STATUS": "PENDING_SEND",
                "OVERALL_STATUS": "ACCEPTED",
                "A_PUSH_STATUS": a_push_reset,
                "B_ATTEMPT_COUNT": 0,
                "A_PUSH_ATTEMPT_COUNT": 0,
                "CALLBACK_TOKEN_HASH": None,
                "CALLBACK_TOKEN_USED_AT": None,
                "CALLBACK_TOKEN_EXP_AT": None,
                "B_ACK_REF": None,
                "B_ACK_AT": None,
                "B_DEADLINE_AT": None,
                "B_CALLBACK_AT": None,
                "NEXT_RETRY_AT": eff_now,
                "LOCKED_BY": None,
                "LOCKED_AT": None,
                "LAST_ERROR_CODE": None,
                "LAST_ERROR_MSG": None,
                "COMPLETED_AT": None,
                "UPDATED_AT": eff_now,
                "ROW_VERSION": recon_relay_message.c.ROW_VERSION + 1,
            }
            audit_new = {
                "stage": "TO_B",
                "b_status": "PENDING_SEND",
                "a_push_status": a_push_reset,
                "overall_status": "ACCEPTED",
            }
        else:
            if str(msg["A_PUSH_STATUS"]).upper() == "SENDING":
                raise ServiceError(
                    ErrorCode.RELAY_INVALID_STATE,
                    "Thông điệp đang trong quá trình đẩy về Hệ thống A (SENDING), không thể phát lại lúc này.",
                )
            b_st = str(msg["B_STATUS"]).upper()
            if b_st not in ("CALLBACK_RECEIVED", "CALLBACK_ERROR"):
                raise ServiceError(
                    ErrorCode.RELAY_INVALID_STATE,
                    "Chỉ cho phép phát lại chặng TO_A khi Hệ thống B đã trả kết quả Callback.",
                )
            target_overall = "B_ERROR" if b_st == "CALLBACK_ERROR" else "B_COMPLETED"
            new_vals = {
                "A_PUSH_STATUS": "PENDING_PUSH",
                "OVERALL_STATUS": target_overall,
                "A_PUSH_ATTEMPT_COUNT": 0,
                "NEXT_RETRY_AT": eff_now,
                "LOCKED_BY": None,
                "LOCKED_AT": None,
                "LAST_ERROR_CODE": None,
                "LAST_ERROR_MSG": None,
                "COMPLETED_AT": None,
                "UPDATED_AT": eff_now,
                "ROW_VERSION": recon_relay_message.c.ROW_VERSION + 1,
            }
            audit_new = {"stage": "TO_A", "a_push_status": "PENDING_PUSH", "overall_status": target_overall}

        conn.execute(
            update(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)).values(**new_vals)
        )
        _insert_hop_log(
            conn,
            message_id=int(message_id),
            hop_type="REPLAY",
            hop_status="OK",
            req_snippet=json.dumps({"stage": eff_stage}, ensure_ascii=False),
            actor=ctx.username,
            created_at=eff_now,
        )
        write_audit_log(
            conn,
            "RECON_RELAY_MESSAGE",
            int(message_id),
            f"REPLAY_{eff_stage}",
            ctx.username,
            old_data=old_snapshot,
            new_data=audit_new,
            now=eff_now,
        )
        refreshed = (
            conn.execute(select(recon_relay_message).where(recon_relay_message.c.ID == int(message_id)))
            .mappings()
            .one()
        )

    return _serialize_message_summary(refreshed, route_meta=route, now=eff_now)


@service
@requires_menu("message_relay")
def pull_relay_message_as_a(
    ctx: Ctx,
    message_id: int,
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Hành động UI 'Gọi thử Pull như A' cho một thông điệp Relay đã có (có kiểm quyền & ẩn secret)."""
    eng = engine if engine is not None else get_recon_engine()
    _require_relay_operator(ctx, eng)
    with eng.connect() as conn:
        corr = conn.execute(
            select(recon_relay_message.c.CORRELATION_ID).where(recon_relay_message.c.ID == int(message_id))
        ).scalar_one_or_none()
    if corr is None:
        raise ServiceError(ErrorCode.RELAY_MESSAGE_NOT_FOUND, f"Không tìm thấy thông điệp Relay id={message_id}.")
    status_code, body = pull_message_status(eng, str(corr), {}, skip_auth=True, actor=ctx.username)
    if status_code != 200:
        raise ServiceError(
            body.get("code") or ErrorCode.INTERNAL_ERROR,
            body.get("message") or "Không thể thực hiện Pull trạng thái thông điệp.",
        )
    raw_res = body.get("result_payload")
    if isinstance(raw_res, (dict, list)):
        body["result_payload"] = _mask_sensitive(raw_res)
    elif isinstance(raw_res, str):
        body["result_payload"] = _safe_snippet(raw_res.encode("utf-8"))
    return body


@service
@requires_menu("message_relay")
def submit_mock_relay_run(
    ctx: Ctx,
    payload: RelayMockRunIn | dict[str, Any],
    *,
    engine: Engine | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Kích hoạt chạy thử End-to-End trên tuyến Mock System B có kiểm quyền server-side."""
    eng = engine if engine is not None else get_recon_engine()
    _require_relay_operator(ctx, eng)

    if not bool(get_settings().RECON_RELAY_ENABLE_MOCK_B):
        raise ServiceError(
            ErrorCode.RELAY_MOCK_DISABLED,
            "Chế độ giả lập Mock System B đang tắt (RECON_RELAY_ENABLE_MOCK_B=false).",
        )

    dto = payload if isinstance(payload, RelayMockRunIn) else RelayMockRunIn.model_validate(dict(payload))

    with eng.connect() as conn:
        route = (
            conn.execute(select(recon_relay_route).where(recon_relay_route.c.ID == int(dto.route_id)))
            .mappings()
            .first()
        )
    if route is None:
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_NOT_FOUND,
            f"Không tìm thấy tuyến trung chuyển API với id={dto.route_id}.",
        )
    if str(route.get("IS_ACTIVE") or "N").upper() != "Y":
        raise ServiceError(
            ErrorCode.RELAY_ROUTE_INACTIVE,
            f"Tuyến trung chuyển '{route['CODE']}' đang tạm dừng hoạt động.",
        )
    if str(route.get("IS_MOCK_ROUTE") or "N").upper() != "Y":
        raise ServiceError(
            ErrorCode.RELAY_INVALID_STATE,
            "Chỉ cho phép chạy thử Mock trên tuyến Mock.",
        )

    from relay_api.mock_b import set_mock_a_fail_push

    set_mock_a_fail_push(dto.fail_a_push)
    relay_base = get_relay_public_base_url().strip().rstrip("/")
    fail_mode_url = f"{relay_base}/mock/system-a/fail-mode"
    if is_mock_loopback_allowed(fail_mode_url, is_mock_route=True):
        send_safe_http_request(
            method="POST",
            url=fail_mode_url,
            headers={"Content-Type": "application/json; charset=utf-8"},
            content=json.dumps({"fail_push": bool(dto.fail_a_push)}).encode("utf-8"),
            timeout_sec=3.0,
            allow_private_net=False,
            allow_loopback_for_test=True,
            client=client,
        )

    run_payload = copy.deepcopy(dto.payload)
    run_payload["scenario"] = dto.scenario
    run_payload["delay_ms"] = dto.delay_ms
    raw_body = json.dumps(run_payload, ensure_ascii=False, default=str).encode("utf-8")

    status_code, accepted = accept_inbound_message(
        eng,
        str(route["CODE"]),
        raw_body,
        {"Content-Type": "application/json"},
        idempotency_key=f"ui-mock-{uuid.uuid4().hex[:16]}",
        external_ref=dto.external_ref,
        actor=ctx.username,
        skip_auth=True,
    )
    if status_code not in (200, 202):
        raise ServiceError(
            accepted.get("code") or ErrorCode.INTERNAL_ERROR,
            accepted.get("message") or "Không thể tạo thông điệp chạy thử Mock.",
        )

    if accepted.get("message_id") is None and accepted.get("correlation_id"):
        with eng.connect() as conn:
            found_id = conn.execute(
                select(recon_relay_message.c.ID).where(
                    recon_relay_message.c.CORRELATION_ID == str(accepted["correlation_id"])
                )
            ).scalar_one_or_none()
            if found_id is not None:
                accepted["message_id"] = int(found_id)
    return accepted


@service
@requires_menu("message_relay")
def purge_relay_payloads(
    ctx: Ctx,
    payload: RelayPurgePayloadsIn | dict[str, Any],
    *,
    engine: Engine | None = None,
) -> dict[str, Any]:
    """Xóa chủ động payload quá hạn (bỏ qua thông điệp đang chạy, chỉ unlink tệp sau khi DB commit)."""
    eng = engine if engine is not None else get_recon_engine()
    require_admin(ctx, engine=eng)

    dto = (
        payload
        if isinstance(payload, RelayPurgePayloadsIn)
        else RelayPurgePayloadsIn.model_validate(dict(payload))
    )
    eff_now = utc_now_naive()
    cutoff = eff_now - timedelta(days=int(dto.older_than_days))

    candidate_paths: set[str] = set()
    matched_ids: list[int] = []
    paths_to_unlink: list[Path] = []

    with eng.begin() as conn:
        sel = select(
            recon_relay_message.c.ID,
            recon_relay_message.c.REQ_STORAGE_PATH,
            recon_relay_message.c.RES_STORAGE_PATH,
        ).where(
            recon_relay_message.c.PAYLOAD_PURGED_AT.is_(None),
            recon_relay_message.c.CREATED_AT <= cutoff,
            recon_relay_message.c.B_STATUS.notin_(("PENDING_SEND", "SENDING", "WAITING_B_RESULT")),
            recon_relay_message.c.A_PUSH_STATUS.notin_(("PENDING_PUSH", "SENDING")),
        )
        if dto.route_id is not None:
            sel = sel.where(recon_relay_message.c.ROUTE_ID == int(dto.route_id))

        rows = conn.execute(sel).mappings().all()
        for r in rows:
            matched_ids.append(int(r["ID"]))
            if r.get("REQ_STORAGE_PATH"):
                candidate_paths.add(str(r["REQ_STORAGE_PATH"]))
            if r.get("RES_STORAGE_PATH"):
                candidate_paths.add(str(r["RES_STORAGE_PATH"]))

        for chunk in chunked_ints(matched_ids):
            conn.execute(
                update(recon_relay_message)
                .where(recon_relay_message.c.ID.in_(chunk))
                .values(
                    REQ_PAYLOAD_TEXT=None,
                    REQ_STORAGE_PATH=None,
                    RES_PAYLOAD_TEXT=None,
                    RES_STORAGE_PATH=None,
                    PAYLOAD_PURGED_AT=eff_now,
                    PAYLOAD_PURGED_BY=ctx.username,
                    UPDATED_AT=eff_now,
                    ROW_VERSION=recon_relay_message.c.ROW_VERSION + 1,
                )
            )

        # Chỉ lên lịch xóa tệp vật lý khi không còn bản ghi Relay nào khác tham chiếu cùng tệp SHA-256
        still_referenced: set[str] = set()
        if candidate_paths:
            cand_list = sorted(candidate_paths)
            for idx in range(0, len(cand_list), 500):
                sub = cand_list[idx : idx + 500]
                ref_rows = conn.execute(
                    select(
                        recon_relay_message.c.REQ_STORAGE_PATH,
                        recon_relay_message.c.RES_STORAGE_PATH,
                    ).where(
                        or_(
                            recon_relay_message.c.REQ_STORAGE_PATH.in_(sub),
                            recon_relay_message.c.RES_STORAGE_PATH.in_(sub),
                        )
                    )
                ).all()
                for req_p, res_p in ref_rows:
                    if req_p:
                        still_referenced.add(str(req_p))
                    if res_p:
                        still_referenced.add(str(res_p))

        relay_root = (Path(get_settings().RECON_STORAGE_DIR) / "relay").resolve()
        for raw_p in sorted(candidate_paths - still_referenced):
            try:
                resolved = Path(raw_p).resolve()
                if resolved.is_relative_to(relay_root) and resolved.is_file():
                    paths_to_unlink.append(resolved)
            except OSError:
                continue

        write_audit_log(
            conn,
            "RECON_RELAY_MESSAGE",
            str(dto.route_id) if dto.route_id is not None else "ALL",
            "PURGE_PAYLOADS",
            ctx.username,
            new_data={
                "older_than_days": int(dto.older_than_days),
                "route_id": dto.route_id,
                "purged_count": len(matched_ids),
                "files_removed": len(paths_to_unlink),
            },
            now=eff_now,
        )

    # Chỉ xóa tệp vật lý sau khi transaction DB đã commit thành công
    files_removed = 0
    for target_path in paths_to_unlink:
        try:
            target_path.unlink(missing_ok=True)
            files_removed += 1
        except OSError:
            continue

    return {
        "purged_count": len(matched_ids),
        "files_removed": files_removed,
    }
