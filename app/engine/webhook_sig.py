"""Hàm thuần ký/xác thực chữ ký Webhook, che header nhạy cảm và tính lịch retry Outbox."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from typing import Any

import jwt
from jwt import InvalidTokenError

SIGNATURE_PREFIX = "sha256="
REDACTED_HEADER_VALUE = "***"
DEFAULT_TOLERANCE_SEC = 300
OUTBOX_BACKOFF_SCHEDULE_SEC: tuple[int, ...] = (30, 120, 600, 3600, 14400)

_HEX_CHARS: frozenset[str] = frozenset("0123456789abcdefABCDEF")
_EXACT_SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-webhook-signature",
        "x-reconhub-signature",
        "x-hub-signature",
        "x-hub-signature-256",
    }
)
_SENSITIVE_HEADER_SUBSTRINGS: tuple[str, ...] = (
    "secret",
    "token",
    "key",
    "signature",
    "password",
)


def sign_webhook_payload(secret: str, timestamp: int, raw_body: bytes) -> str:
    """Ký HMAC-SHA256 trên chuỗi `<timestamp>.<raw_body>`, trả về `sha256=<hex>`."""
    if not secret:
        raise ValueError("Webhook secret không được để trống")
    if isinstance(timestamp, bool):
        raise ValueError("Timestamp không hợp lệ")
    signing_input = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return f"{SIGNATURE_PREFIX}{digest}"


def verify_webhook_hmac(
    secret: str,
    raw_body: bytes,
    signature_header: str | None,
    timestamp_header: str | None,
    *,
    now_ts: int | None = None,
    tolerance_sec: int = DEFAULT_TOLERANCE_SEC,
) -> tuple[bool, str | None]:
    """Xác thực chữ ký HMAC-SHA256 và độ lệch timestamp chống phát lại (timing-safe)."""
    if isinstance(tolerance_sec, bool) or tolerance_sec < 0:
        raise ValueError("tolerance_sec phải >= 0")
    if not secret:
        return (False, "Chưa cấu hình khóa bí mật webhook")

    if signature_header is None or not signature_header.strip():
        return (False, "Thiếu header chữ ký HMAC")
    sig_text = signature_header.strip()
    if not sig_text.startswith(SIGNATURE_PREFIX):
        return (False, "Định dạng chữ ký không hợp lệ (cần tiền tố sha256=)")
    provided_hex = sig_text[len(SIGNATURE_PREFIX) :]
    if len(provided_hex) != 64 or not all(ch in _HEX_CHARS for ch in provided_hex):
        return (False, "Giá trị hex chữ ký SHA-256 không hợp lệ")

    if timestamp_header is None or not timestamp_header.strip():
        return (False, "Thiếu header timestamp")
    ts_text = timestamp_header.strip()
    if not ts_text.isascii() or not ts_text.isdigit():
        return (False, "Header timestamp không hợp lệ")
    ts_val = int(ts_text)
    if ts_val <= 0:
        return (False, "Header timestamp không hợp lệ")

    effective_now = int(time.time()) if now_ts is None else now_ts
    if abs(effective_now - ts_val) > tolerance_sec:
        return (False, f"Timestamp vượt quá độ lệch cho phép (±{tolerance_sec}s)")

    expected_sig = sign_webhook_payload(secret, ts_val, raw_body)
    candidate_sig = f"{SIGNATURE_PREFIX}{provided_hex.lower()}"
    if not hmac.compare_digest(expected_sig.encode("ascii"), candidate_sig.encode("ascii")):
        return (False, "Chữ ký HMAC không khớp")
    return (True, None)


def verify_bearer_token(expected_token: str, auth_header: str | None) -> bool:
    """Xác thực header `Authorization: Bearer <token>` bằng so sánh hằng thời gian."""
    if not expected_token or not expected_token.strip():
        return False
    if auth_header is None:
        return False
    parts = auth_header.strip().split()
    if len(parts) != 2:
        return False
    scheme, provided_token = parts
    if scheme.lower() != "bearer" or not provided_token:
        return False
    return hmac.compare_digest(expected_token.encode("utf-8"), provided_token.encode("utf-8"))


def redact_webhook_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Che giá trị các header nhạy cảm trước khi lưu DB hoặc ghi log."""
    redacted: dict[str, str] = {}
    for raw_key, raw_val in headers.items():
        key_str = str(raw_key)
        key_lower = key_str.lower()
        if key_lower in _EXACT_SENSITIVE_HEADERS or any(sub in key_lower for sub in _SENSITIVE_HEADER_SUBSTRINGS):
            redacted[key_str] = REDACTED_HEADER_VALUE
        else:
            redacted[key_str] = str(raw_val)
    return redacted


def verify_api_key(expected_key: str, provided_key: str | None) -> bool:
    """Xác thực API Key (header X-API-Key hoặc tùy cấu hình) bằng so sánh hằng thời gian."""
    if not expected_key or not expected_key.strip():
        return False
    if provided_key is None:
        return False
    candidate = provided_key.strip()
    if not candidate:
        return False
    return hmac.compare_digest(expected_key.encode("utf-8"), candidate.encode("utf-8"))


def secret_fingerprint(secret: str, signing_key: str) -> str:
    """Băm HMAC-SHA256 ngắn (16 ký tự hex) có khóa signing_key để phát hiện xoay khóa (chống offline brute-force)."""
    return hmac.new(
        signing_key.encode("utf-8"),
        f"sfp:{secret}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]


def _derive_oauth_jwt_key(signing_key: str) -> str:
    return hashlib.sha256(f"reconhub-inbound-oauth2:{signing_key}".encode("utf-8")).hexdigest()


def issue_oauth2_access_token(
    *,
    signing_key: str,
    api_code: str,
    client_id: str,
    client_secret: str,
    ttl_seconds: int = 3600,
    scope: str | None = None,
    now_ts: int | None = None,
) -> tuple[str, int]:
    """Cấp JWT access_token HS256 cho OAuth2 Client Credentials (RFC 6749).

    Nhúng fingerprint `sfp` (HMAC keyed bởi `signing_key`) để tự động vô hiệu token cũ ngay khi xoay secret.
    """
    if not signing_key:
        raise ValueError("signing_key không được rỗng")
    iat = int(time.time()) if now_ts is None else int(now_ts)
    ttl = max(60, min(int(ttl_seconds), 86400))
    exp = iat + ttl
    claims: dict[str, Any] = {
        "iss": "reconhub-ingest-oauth2",
        "sub": client_id,
        "aud": f"inbound-api:{api_code}",
        "api_code": api_code,
        "client_id": client_id,
        "sfp": secret_fingerprint(client_secret, signing_key),
        "iat": iat,
        "exp": exp,
        "jti": secrets.token_hex(12),
    }
    if scope:
        claims["scope"] = scope
    token = jwt.encode(claims, _derive_oauth_jwt_key(signing_key), algorithm="HS256")
    return str(token), ttl


def verify_oauth2_access_token(
    *,
    signing_key: str,
    auth_header: str | None,
    expected_api_code: str,
    expected_client_id: str,
    expected_client_secret: str,
    required_scope: str | None = None,
    now_ts: int | None = None,
) -> tuple[bool, str | None, dict[str, Any] | None]:
    """Xác thực Bearer JWT cấp bởi OAuth2 Client Credentials."""
    if not signing_key or not expected_client_id or not expected_client_secret:
        return (False, "Cấu hình OAuth2 Client Credentials chưa đầy đủ", None)
    if auth_header is None:
        return (False, "Thiếu header Authorization Bearer", None)
    parts = auth_header.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1]:
        return (False, "Định dạng header Authorization phải là 'Bearer <token>'", None)

    token = parts[1]
    decode_kwargs: dict[str, Any] = {
        "algorithms": ["HS256"],
        "audience": f"inbound-api:{expected_api_code}",
        "issuer": "reconhub-ingest-oauth2",
        "options": {"require": ["exp", "iat", "sub", "aud", "iss", "sfp", "client_id"]},
    }
    if now_ts is not None:
        # Custom clock check for deterministic unit tests
        decode_kwargs["options"] = {
            "require": ["exp", "iat", "sub", "aud", "iss", "sfp", "client_id"],
            "verify_exp": False,
        }
    try:
        claims = jwt.decode(token, _derive_oauth_jwt_key(signing_key), **decode_kwargs)
    except InvalidTokenError:
        return (False, "Access token OAuth2 không hợp lệ hoặc đã hết hạn", None)

    if now_ts is not None:
        exp_val = claims.get("exp")
        if not isinstance(exp_val, (int, float)) or int(now_ts) >= int(exp_val):
            return (False, "Access token OAuth2 đã hết hạn", None)

    if str(claims.get("api_code") or "") != expected_api_code:
        return (False, "Access token không khớp endpoint API", None)
    if not hmac.compare_digest(str(claims.get("client_id") or ""), expected_client_id):
        return (False, "Access token không khớp client_id", None)
    if not hmac.compare_digest(
        str(claims.get("sfp") or ""),
        secret_fingerprint(expected_client_secret, signing_key),
    ):
        return (False, "Access token đã bị thu hồi do xoay client_secret", None)

    if required_scope and required_scope.strip():
        req_scopes = set(required_scope.strip().split())
        tok_scopes = set(str(claims.get("scope") or "").split())
        if not req_scopes.issubset(tok_scopes):
            return (False, "Access token thiếu scope yêu cầu", None)

    return (True, None, dict(claims))


def compute_outbox_backoff_seconds(attempt: int) -> int:
    """Trả về số giây chờ retry lũy tiến cố định (30, 120, 600, 3600, 14400) cho lần thử `attempt` (>= 1)."""
    if isinstance(attempt, bool) or attempt < 1:
        raise ValueError("Số lần thử (attempt) phải >= 1")
    idx = min(attempt - 1, len(OUTBOX_BACKOFF_SCHEDULE_SEC) - 1)
    return OUTBOX_BACKOFF_SCHEDULE_SEC[idx]
