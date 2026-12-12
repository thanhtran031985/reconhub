"""Hàm thuần xử lý Telemetry: che secret, gom nhóm fingerprint lỗi và kiểm tra magic bytes ảnh (Task 1004)."""

from __future__ import annotations

import hashlib
import re
from typing import Any

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024

_SENSITIVE_KEY_WORDS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "fernet",
    "authorization",
    "api_key",
    "apikey",
    "private_key",
    "credential",
    "cookie",
    "dsn",
)

# Che chuỗi mật khẩu trong URL kết nối (vd oracle+oracledb://user:pass@host, sqlite/postgres URI)
_URI_CRED_RE = re.compile(r"(?i)([a-z][a-z0-9+.\-]*://[^:/\s@]+:)([^@\s/]+)(@)")
# Che header Bearer / Basic / Token và gán biến nhạy cảm trong log/stacktrace
_BEARER_RE = re.compile(r"(?i)\b(authorization\s*[:=]\s*(?:bearer|basic)\s+)([^\s,;\"']+)")
_BEARER_INLINE_RE = re.compile(r"(?i)\b(bearer\s+)([A-Za-z0-9._\-+/=]{8,})")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|fernet_key|api_key|apikey|dsn|secret_key)\b(\s*[:=]\s*['\"]?)([^'\",\s\n\r\)]+)"
)

# Chuẩn hóa giá trị biến thiên khi tạo fingerprint (hex >= 8, số nguyên dài, dòng code, timestamp)
_VOLATILE_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8,}\b")
_VOLATILE_ISO_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?\b")
_VOLATILE_TIME_RE = re.compile(r"\b\d{2}:\d{2}:\d{2}(?:\.\d+)?\b")
_VOLATILE_NUM_RE = re.compile(r"\b\d{2,}\b")

_ALLOWED_MIME_BY_MAGIC: tuple[tuple[bytes, str, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
)


def mask_sensitive_text(text: str | None, *, max_len: int = 16000) -> str:
    """Che toàn bộ thông tin nhạy cảm (mật khẩu URI, Bearer token, secret key) trong chuỗi."""
    if not text:
        return ""
    masked = str(text)
    masked = _URI_CRED_RE.sub(r"\1***\3", masked)
    masked = _BEARER_RE.sub(r"\1***", masked)
    masked = _BEARER_INLINE_RE.sub(r"\1***", masked)
    masked = _KV_SECRET_RE.sub(r"\1\2***", masked)
    if len(masked) > max_len:
        return masked[:max_len] + "\n...[truncated]"
    return masked


def mask_sensitive_payload(data: Any) -> Any:
    """Che đệ quy các trường nhạy cảm trong dict/list trước khi lưu TRACE_JSON."""
    if data is None:
        return None
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            key_str = str(k)
            lower_k = key_str.lower()
            if any(w in lower_k for w in _SENSITIVE_KEY_WORDS):
                out[key_str] = "***"
            else:
                out[key_str] = mask_sensitive_payload(v)
        return out
    if isinstance(data, list):
        return [mask_sensitive_payload(item) for item in data]
    if isinstance(data, tuple):
        return [mask_sensitive_payload(item) for item in data]
    if isinstance(data, str):
        return mask_sensitive_text(data)
    return data


def compute_error_fingerprint(event_type: str, summary_or_sig: str) -> str:
    """Sinh SHA-256 cố định cho cùng một nguyên nhân lỗi để gom nhóm OCCURRENCE_COUNT."""
    clean = mask_sensitive_text(summary_or_sig, max_len=1000)
    norm = _VOLATILE_ISO_RE.sub("<TS>", clean)
    norm = _VOLATILE_TIME_RE.sub("<TIME>", norm)
    norm = _VOLATILE_UUID_RE.sub("<HEX>", norm)
    norm = _VOLATILE_NUM_RE.sub("<NUM>", norm)
    norm = " ".join(norm.split()).lower()
    raw = f"{event_type.upper()}|{norm}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_image_magic_bytes(file_name: str, raw_bytes: bytes) -> tuple[str, str]:
    """Kiểm tra dung lượng (<= 5MB) và magic bytes thật cho PNG, JPEG, WEBP."""
    if not raw_bytes:
        raise ValueError("Tệp ảnh rỗng.")
    if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"Ảnh '{file_name}' vượt quá giới hạn tối đa 5 MB.")

    for prefix, mime, ext in _ALLOWED_MIME_BY_MAGIC:
        if raw_bytes.startswith(prefix):
            return mime, ext

    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp", ".webp"

    raise ValueError(
        f"Tệp '{file_name}' không đúng định dạng ảnh PNG, JPG hoặc WEBP (kiểm tra magic bytes thất bại)."
    )
