"""Pydantic v2 DTOs và hằng số dùng chung cho Trung chuyển Message API bất đồng bộ (task 1014)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.engine.webhook_payload import MAX_PAYLOAD_TEMPLATE_CHARS, validate_payload_template

RelayAAuthMode = Literal["HMAC_SHA256", "BEARER_TOKEN"]
RELAY_A_AUTH_MODES: tuple[RelayAAuthMode, ...] = ("HMAC_SHA256", "BEARER_TOKEN")

RelayBAuthType = Literal["NONE", "API_KEY", "BEARER", "BASIC", "CONNECTOR"]
RELAY_B_AUTH_TYPES: tuple[RelayBAuthType, ...] = ("NONE", "API_KEY", "BEARER", "BASIC", "CONNECTOR")

RelayCallbackEmbedMode = Literal["JSON_BODY", "HEADER"]
RELAY_CALLBACK_EMBED_MODES: tuple[RelayCallbackEmbedMode, ...] = ("JSON_BODY", "HEADER")

RelayCallbackAuthMode = Literal["TOKEN_ONLY", "TOKEN_AND_HMAC"]
RELAY_CALLBACK_AUTH_MODES: tuple[RelayCallbackAuthMode, ...] = ("TOKEN_ONLY", "TOKEN_AND_HMAC")

RelayLateCallbackPolicy = Literal["ACCEPT_AND_DELIVER", "LOG_ONLY", "REJECT"]
RELAY_LATE_CALLBACK_POLICIES: tuple[RelayLateCallbackPolicy, ...] = (
    "ACCEPT_AND_DELIVER",
    "LOG_ONLY",
    "REJECT",
)

RelayPayloadMode = Literal["PASSTHROUGH", "CUSTOM_JSON"]
RELAY_PAYLOAD_MODES: tuple[RelayPayloadMode, ...] = ("PASSTHROUGH", "CUSTOM_JSON")

RelayPushAuthType = Literal["NONE", "API_KEY", "BEARER", "BASIC"]
RELAY_PUSH_AUTH_TYPES: tuple[RelayPushAuthType, ...] = ("NONE", "API_KEY", "BEARER", "BASIC")

RelayOverallStatus = Literal[
    "ACCEPTED",
    "SENDING_TO_B",
    "WAITING_B_RESULT",
    "B_COMPLETED",
    "DELIVERING_TO_A",
    "COMPLETED",
    "SEND_B_FAILED",
    "TIMEOUT_WAITING_B",
    "B_ERROR",
    "PUSH_A_FAILED",
    "DLQ",
]
RELAY_OVERALL_STATUSES: tuple[RelayOverallStatus, ...] = (
    "ACCEPTED",
    "SENDING_TO_B",
    "WAITING_B_RESULT",
    "B_COMPLETED",
    "DELIVERING_TO_A",
    "COMPLETED",
    "SEND_B_FAILED",
    "TIMEOUT_WAITING_B",
    "B_ERROR",
    "PUSH_A_FAILED",
    "DLQ",
)

RelayBStatus = Literal[
    "PENDING_SEND",
    "SENDING",
    "WAITING_B_RESULT",
    "CALLBACK_RECEIVED",
    "CALLBACK_ERROR",
    "TIMEOUT_WAITING_B",
    "SEND_B_FAILED",
    "DLQ",
]
RELAY_B_STATUSES: tuple[RelayBStatus, ...] = (
    "PENDING_SEND",
    "SENDING",
    "WAITING_B_RESULT",
    "CALLBACK_RECEIVED",
    "CALLBACK_ERROR",
    "TIMEOUT_WAITING_B",
    "SEND_B_FAILED",
    "DLQ",
)

RelayAPushStatus = Literal[
    "NOT_READY",
    "SKIPPED",
    "PENDING_PUSH",
    "SENDING",
    "DELIVERED",
    "PUSH_FAILED",
    "DLQ",
]
RELAY_A_PUSH_STATUSES: tuple[RelayAPushStatus, ...] = (
    "NOT_READY",
    "SKIPPED",
    "PENDING_PUSH",
    "SENDING",
    "DELIVERED",
    "PUSH_FAILED",
    "DLQ",
)

RelayHopType = Literal[
    "A_IN",
    "SEND_TO_B",
    "B_ACK",
    "B_CALLBACK",
    "PUSH_TO_A",
    "A_PULL",
    "LATE_CALLBACK",
    "REPLAY",
    "TIMEOUT",
]
RELAY_HOP_TYPES: tuple[RelayHopType, ...] = (
    "A_IN",
    "SEND_TO_B",
    "B_ACK",
    "B_CALLBACK",
    "PUSH_TO_A",
    "A_PULL",
    "LATE_CALLBACK",
    "REPLAY",
    "TIMEOUT",
)

RelayHealthStatus = Literal["UP", "DEGRADED", "DOWN"]
RELAY_HEALTH_STATUSES: tuple[RelayHealthStatus, ...] = ("UP", "DEGRADED", "DOWN")

RelayCbState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
RELAY_CB_STATES: tuple[RelayCbState, ...] = ("CLOSED", "OPEN", "HALF_OPEN")

RelayMockScenario = Literal[
    "SUCCESS",
    "SLOW_SUCCESS",
    "REJECT_ACK_500",
    "TIMEOUT_NO_CALLBACK",
    "CALLBACK_BUSINESS_ERROR",
]
RELAY_MOCK_SCENARIOS: tuple[RelayMockScenario, ...] = (
    "SUCCESS",
    "SLOW_SUCCESS",
    "REJECT_ACK_500",
    "TIMEOUT_NO_CALLBACK",
    "CALLBACK_BUSINESS_ERROR",
)

RelayReplayStage = Literal["TO_B", "TO_A"]
RELAY_REPLAY_STAGES: tuple[RelayReplayStage, ...] = ("TO_B", "TO_A")

INLINE_PAYLOAD_MAX_BYTES = 256 * 1024
DEFAULT_MAX_PAYLOAD_BYTES = 5 * 1024 * 1024
MAX_ALLOWED_PAYLOAD_BYTES = 50 * 1024 * 1024
DEFAULT_A_SIGNATURE_HEADER = "X-ReconHub-Signature"
DEFAULT_A_TIMESTAMP_HEADER = "X-ReconHub-Timestamp"

RELAY_ROUTE_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
RESERVED_HEADERS_LOWER: frozenset[str] = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
    }
)


def _has_crlf_or_ctrl(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_route_code(value: str) -> str:
    cleaned = value.strip()
    if not RELAY_ROUTE_CODE_RE.match(cleaned):
        raise ValueError("Mã tuyến chỉ gồm chữ cái, chữ số, '_' hoặc '-', bắt đầu bằng chữ/số, dài 2–64 ký tự.")
    return cleaned


def _validate_non_empty_text(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{label} không được để trống.")
    if _has_crlf_or_ctrl(cleaned):
        raise ValueError(f"{label} chứa ký tự điều khiển không hợp lệ.")
    return cleaned


def _validate_optional_text(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if _has_crlf_or_ctrl(cleaned):
        raise ValueError(f"{label} chứa ký tự điều khiển không hợp lệ.")
    return cleaned


def _validate_optional_secret(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not value.strip():
        raise ValueError("Khóa bí mật không được chỉ chứa khoảng trắng.")
    if len(value) < 8:
        raise ValueError("Khóa bí mật phải có độ dài tối thiểu 8 ký tự.")
    return value


def validate_http_header_name(value: str) -> str:
    cleaned = value.strip()
    if not _HEADER_NAME_RE.match(cleaned):
        raise ValueError("Tên HTTP header chỉ gồm chữ cái ASCII, chữ số, '.', '-' hoặc '_'.")
    return cleaned


def _validate_http_url(value: str, label: str = "URL đích") -> str:
    cleaned = value.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError(f"{label} không hợp lệ.")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"{label} chỉ chấp nhận giao thức http hoặc https.")
    if not parsed.hostname:
        raise ValueError(f"{label} thiếu tên miền hoặc địa chỉ máy chủ.")
    if parsed.username or parsed.password:
        raise ValueError(f"{label} không được nhúng thông tin xác thực trong URL.")
    return cleaned


def _validate_optional_http_url(value: str | None, label: str = "URL") -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return _validate_http_url(cleaned, label=label)


def _validate_custom_headers(headers: dict[str, str] | None) -> dict[str, str] | None:
    if headers is None:
        return None
    cleaned_map: dict[str, str] = {}
    for raw_k, raw_v in headers.items():
        k = validate_http_header_name(str(raw_k))
        if k.lower() in RESERVED_HEADERS_LOWER:
            raise ValueError(f"Header '{k}' là header hệ thống dành riêng, không được ghi đè.")
        v = str(raw_v)
        if _has_crlf_or_ctrl(v):
            raise ValueError(f"Giá trị header '{k}' chứa ký tự điều khiển CRLF không hợp lệ.")
        cleaned_map[k] = v
    return cleaned_map


def _validate_reply_url_allowlist(items: list[str] | None) -> list[str] | None:
    if items is None:
        return None
    cleaned: list[str] = []
    for raw in items:
        item = str(raw or "").strip()
        if not item:
            continue
        if _has_crlf_or_ctrl(item):
            raise ValueError("Danh sách allowlist reply_to_url chứa ký tự điều khiển không hợp lệ.")
        cleaned.append(item)
    return list(dict.fromkeys(cleaned))


class RelayRouteCreate(BaseModel):
    """Dữ liệu tạo mới một tuyến trung chuyển Message API (`RECON_RELAY_ROUTE`)."""

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool = False
    is_mock_route: bool = False

    # Đầu vào từ Hệ thống A
    a_auth_mode: RelayAAuthMode = "HMAC_SHA256"
    a_secret: str | None = Field(default=None, max_length=500, repr=False)
    a_signature_header: str = Field(default=DEFAULT_A_SIGNATURE_HEADER, min_length=1, max_length=80)
    a_timestamp_header: str = Field(default=DEFAULT_A_TIMESTAMP_HEADER, min_length=1, max_length=80)
    max_payload_bytes: int = Field(default=DEFAULT_MAX_PAYLOAD_BYTES, ge=1024, le=MAX_ALLOWED_PAYLOAD_BYTES)

    # Đầu ra sang Hệ thống B & cơ chế Callback 2 pha
    b_connector_id: int | None = Field(default=None, gt=0)
    b_target_url: str = Field(min_length=1, max_length=500)
    b_http_method: Literal["POST", "PUT"] = "POST"
    b_auth_type: RelayBAuthType = "NONE"
    b_auth_config: dict[str, Any] | None = Field(default=None, repr=False)
    b_custom_headers: dict[str, str] | None = Field(default=None, repr=False)
    b_timeout_sec: int = Field(default=15, ge=1, le=120)
    b_ack_ref_path: str | None = Field(default=None, max_length=120)

    b_callback_embed_mode: RelayCallbackEmbedMode = "JSON_BODY"
    b_callback_url_key: str = Field(default="callback.url", min_length=1, max_length=120)
    b_callback_token_key: str = Field(default="callback.token", min_length=1, max_length=120)
    b_correlation_key: str = Field(default="callback.correlation_id", min_length=1, max_length=120)
    b_callback_auth_mode: RelayCallbackAuthMode = "TOKEN_ONLY"
    b_callback_secret: str | None = Field(default=None, max_length=500, repr=False)
    b_wait_timeout_sec: int = Field(default=300, ge=5, le=86400)
    b_late_callback_policy: RelayLateCallbackPolicy = "ACCEPT_AND_DELIVER"

    # Ánh xạ payload A→B & B→A
    a_to_b_payload_mode: RelayPayloadMode = "PASSTHROUGH"
    a_to_b_payload_tpl: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)
    b_to_a_payload_mode: RelayPayloadMode = "PASSTHROUGH"
    b_to_a_payload_tpl: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)

    # Đẩy kết quả (Push) về Hệ thống A
    a_push_enabled: bool = True
    a_callback_url: str | None = Field(default=None, max_length=500)
    a_reply_url_allowlist: list[str] | None = None
    a_push_auth_type: RelayPushAuthType = "NONE"
    a_push_auth_config: dict[str, Any] | None = Field(default=None, repr=False)
    a_push_secret: str | None = Field(default=None, max_length=500, repr=False)
    a_push_timeout_sec: int = Field(default=15, ge=1, le=120)

    # Retry, mạng, lưu giữ & Heartbeat
    allow_private_net: bool = False
    max_retries: int = Field(default=5, ge=0, le=15)
    a_health_url: str | None = Field(default=None, max_length=500)
    b_health_url: str | None = Field(default=None, max_length=500)
    hb_interval_sec: int = Field(default=60, ge=10, le=3600)
    cb_fail_threshold: int = Field(default=3, ge=1, le=20)
    cb_open_seconds: int = Field(default=60, ge=5, le=3600)
    retention_warn_days: int = Field(default=30, ge=1, le=3650)

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        return _validate_route_code(v)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _validate_non_empty_text(v, "Tên tuyến")

    @field_validator("description")
    @classmethod
    def _check_description(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None

    @field_validator("a_secret", "b_callback_secret", "a_push_secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("a_signature_header", "a_timestamp_header")
    @classmethod
    def _check_sig_headers(cls, v: str) -> str:
        return validate_http_header_name(v)

    @field_validator("b_target_url")
    @classmethod
    def _check_b_target_url(cls, v: str) -> str:
        return _validate_http_url(v, label="URL đích Hệ thống B")

    @field_validator("b_ack_ref_path")
    @classmethod
    def _check_ack_ref_path(cls, v: str | None) -> str | None:
        return _validate_optional_text(v, "Đường dẫn mã ACK")

    @field_validator("a_callback_url")
    @classmethod
    def _check_a_callback_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Push về Hệ thống A")

    @field_validator("a_health_url")
    @classmethod
    def _check_a_health_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Heartbeat Hệ thống A")

    @field_validator("b_health_url")
    @classmethod
    def _check_b_health_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Heartbeat Hệ thống B")

    @field_validator("b_custom_headers")
    @classmethod
    def _check_custom_headers(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_custom_headers(v)

    @field_validator("a_reply_url_allowlist")
    @classmethod
    def _check_allowlist(cls, v: list[str] | None) -> list[str] | None:
        return _validate_reply_url_allowlist(v)

    @field_validator("b_callback_url_key", "b_callback_token_key", "b_correlation_key")
    @classmethod
    def _check_callback_keys(cls, v: str) -> str:
        return _validate_non_empty_text(v, "Khóa nhúng callback")

    @model_validator(mode="after")
    def _check_consistency(self) -> RelayRouteCreate:
        if self.b_auth_type == "CONNECTOR" and self.b_connector_id is None:
            raise ValueError("Chế độ xác thực B dạng CONNECTOR yêu cầu chọn Kết nối REST API (b_connector_id).")
        if self.b_auth_type != "CONNECTOR":
            self.b_connector_id = None
        if self.b_auth_type == "NONE":
            self.b_auth_config = None

        if self.b_callback_embed_mode == "HEADER":
            self.b_callback_url_key = validate_http_header_name(self.b_callback_url_key)
            self.b_callback_token_key = validate_http_header_name(self.b_callback_token_key)
            self.b_correlation_key = validate_http_header_name(self.b_correlation_key)

        if self.a_to_b_payload_mode == "CUSTOM_JSON":
            self.a_to_b_payload_tpl = validate_payload_template(self.a_to_b_payload_tpl or "")
        else:
            self.a_to_b_payload_tpl = None

        if self.b_to_a_payload_mode == "CUSTOM_JSON":
            self.b_to_a_payload_tpl = validate_payload_template(self.b_to_a_payload_tpl or "")
        else:
            self.b_to_a_payload_tpl = None

        return self


class RelayRouteUpdate(BaseModel):
    """Dữ liệu cập nhật tuyến trung chuyển Message API (các trường None = giữ nguyên)."""

    expected_row_version: int | None = Field(default=None, ge=1)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None
    is_mock_route: bool | None = None

    a_auth_mode: RelayAAuthMode | None = None
    a_secret: str | None = Field(default=None, max_length=500, repr=False)
    a_signature_header: str | None = Field(default=None, min_length=1, max_length=80)
    a_timestamp_header: str | None = Field(default=None, min_length=1, max_length=80)
    max_payload_bytes: int | None = Field(default=None, ge=1024, le=MAX_ALLOWED_PAYLOAD_BYTES)

    b_connector_id: int | None = Field(default=None, gt=0)
    b_target_url: str | None = Field(default=None, min_length=1, max_length=500)
    b_http_method: Literal["POST", "PUT"] | None = None
    b_auth_type: RelayBAuthType | None = None
    b_auth_config: dict[str, Any] | None = Field(default=None, repr=False)
    b_custom_headers: dict[str, str] | None = Field(default=None, repr=False)
    b_timeout_sec: int | None = Field(default=None, ge=1, le=120)
    b_ack_ref_path: str | None = Field(default=None, max_length=120)

    b_callback_embed_mode: RelayCallbackEmbedMode | None = None
    b_callback_url_key: str | None = Field(default=None, min_length=1, max_length=120)
    b_callback_token_key: str | None = Field(default=None, min_length=1, max_length=120)
    b_correlation_key: str | None = Field(default=None, min_length=1, max_length=120)
    b_callback_auth_mode: RelayCallbackAuthMode | None = None
    b_callback_secret: str | None = Field(default=None, max_length=500, repr=False)
    b_wait_timeout_sec: int | None = Field(default=None, ge=5, le=86400)
    b_late_callback_policy: RelayLateCallbackPolicy | None = None

    a_to_b_payload_mode: RelayPayloadMode | None = None
    a_to_b_payload_tpl: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)
    b_to_a_payload_mode: RelayPayloadMode | None = None
    b_to_a_payload_tpl: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)

    a_push_enabled: bool | None = None
    a_callback_url: str | None = Field(default=None, max_length=500)
    a_reply_url_allowlist: list[str] | None = None
    a_push_auth_type: RelayPushAuthType | None = None
    a_push_auth_config: dict[str, Any] | None = Field(default=None, repr=False)
    a_push_secret: str | None = Field(default=None, max_length=500, repr=False)
    a_push_timeout_sec: int | None = Field(default=None, ge=1, le=120)

    allow_private_net: bool | None = None
    max_retries: int | None = Field(default=None, ge=0, le=15)
    a_health_url: str | None = Field(default=None, max_length=500)
    b_health_url: str | None = Field(default=None, max_length=500)
    hb_interval_sec: int | None = Field(default=None, ge=10, le=3600)
    cb_fail_threshold: int | None = Field(default=None, ge=1, le=20)
    cb_open_seconds: int | None = Field(default=None, ge=5, le=3600)
    retention_warn_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return _validate_non_empty_text(v, "Tên tuyến") if v is not None else None

    @field_validator("description")
    @classmethod
    def _check_description(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned if cleaned else None

    @field_validator("a_secret", "b_callback_secret", "a_push_secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("a_signature_header", "a_timestamp_header")
    @classmethod
    def _check_sig_headers(cls, v: str | None) -> str | None:
        return validate_http_header_name(v) if v is not None else None

    @field_validator("b_target_url")
    @classmethod
    def _check_b_target_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v, label="URL đích Hệ thống B") if v is not None else None

    @field_validator("b_ack_ref_path")
    @classmethod
    def _check_ack_ref_path(cls, v: str | None) -> str | None:
        return _validate_optional_text(v, "Đường dẫn mã ACK")

    @field_validator("a_callback_url")
    @classmethod
    def _check_a_callback_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Push về Hệ thống A")

    @field_validator("a_health_url")
    @classmethod
    def _check_a_health_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Heartbeat Hệ thống A")

    @field_validator("b_health_url")
    @classmethod
    def _check_b_health_url(cls, v: str | None) -> str | None:
        return _validate_optional_http_url(v, label="URL Heartbeat Hệ thống B")

    @field_validator("b_custom_headers")
    @classmethod
    def _check_custom_headers(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_custom_headers(v)

    @field_validator("a_reply_url_allowlist")
    @classmethod
    def _check_allowlist(cls, v: list[str] | None) -> list[str] | None:
        return _validate_reply_url_allowlist(v)

    @field_validator("b_callback_url_key", "b_callback_token_key", "b_correlation_key")
    @classmethod
    def _check_callback_keys(cls, v: str | None) -> str | None:
        return _validate_non_empty_text(v, "Khóa nhúng callback") if v is not None else None

    @field_validator("a_to_b_payload_tpl", "b_to_a_payload_tpl")
    @classmethod
    def _check_payload_templates(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return validate_payload_template(v)


class RelayRouteSummary(BaseModel):
    """Tóm tắt tuyến trung chuyển trả về bảng danh sách (không chứa secret)."""

    id: int
    code: str
    name: str
    description: str | None = None
    is_active: bool = False
    is_mock_route: bool = False
    a_auth_mode: RelayAAuthMode = "HMAC_SHA256"
    b_target_url: str
    b_auth_type: RelayBAuthType = "NONE"
    b_callback_embed_mode: RelayCallbackEmbedMode = "JSON_BODY"
    b_wait_timeout_sec: int = 300
    a_push_enabled: bool = True
    a_callback_url: str | None = None
    has_a_secret: bool = False
    has_b_auth_secret: bool = False
    has_b_callback_secret: bool = False
    has_a_push_secret: bool = False
    row_version: int = 1
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime | None = None


class RelayRouteDetail(RelayRouteSummary):
    """Chi tiết đầy đủ một tuyến trung chuyển (chỉ trả plain secret 1 lần khi tạo mới/xoay khóa)."""

    a_signature_header: str = DEFAULT_A_SIGNATURE_HEADER
    a_timestamp_header: str = DEFAULT_A_TIMESTAMP_HEADER
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES

    b_connector_id: int | None = None
    b_http_method: Literal["POST", "PUT"] = "POST"
    b_auth_meta: dict[str, Any] = Field(default_factory=dict)
    b_custom_header_names: list[str] = Field(default_factory=list)
    b_timeout_sec: int = 15
    b_ack_ref_path: str | None = None

    b_callback_url_key: str = "callback.url"
    b_callback_token_key: str = "callback.token"
    b_correlation_key: str = "callback.correlation_id"
    b_callback_auth_mode: RelayCallbackAuthMode = "TOKEN_ONLY"
    b_late_callback_policy: RelayLateCallbackPolicy = "ACCEPT_AND_DELIVER"

    a_to_b_payload_mode: RelayPayloadMode = "PASSTHROUGH"
    a_to_b_payload_tpl: str | None = None
    b_to_a_payload_mode: RelayPayloadMode = "PASSTHROUGH"
    b_to_a_payload_tpl: str | None = None

    a_reply_url_allowlist: list[str] = Field(default_factory=list)
    a_push_auth_type: RelayPushAuthType = "NONE"
    a_push_auth_meta: dict[str, Any] = Field(default_factory=dict)
    a_push_timeout_sec: int = 15

    allow_private_net: bool = False
    max_retries: int = 5
    a_health_url: str | None = None
    b_health_url: str | None = None
    hb_interval_sec: int = 60
    cb_fail_threshold: int = 3
    cb_open_seconds: int = 60
    retention_warn_days: int = 30

    # Chỉ trả ra đúng 1 lần ngay sau thao tác tạo tuyến hoặc xoay khóa bí mật
    plain_a_secret: str | None = Field(default=None, repr=False)
    plain_b_callback_secret: str | None = Field(default=None, repr=False)


class RelayInboundAcceptOut(BaseModel):
    """Phản hồi 202 Accepted ngay lập tức trả về cho Hệ thống A."""

    ok: bool = True
    message_id: int
    correlation_id: str
    route_code: str
    idempotency_key: str
    duplicate: bool = False
    overall_status: RelayOverallStatus
    status_url: str
    accepted_at: datetime


class RelayCallbackIn(BaseModel):
    """Payload kết quả Hệ thống B gửi ngược lại callback_url của ReconHub (cho phép trường mở rộng)."""

    model_config = ConfigDict(extra="allow")

    status: Literal["SUCCESS", "ERROR"] = "SUCCESS"
    result: Any = None
    error_code: str | None = Field(default=None, max_length=120)
    error_message: str | None = Field(default=None, max_length=2000)
    metadata: dict[str, Any] | None = None

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v


class RelayWorkflowStepOut(BaseModel):
    """Một chặng trong sơ đồ Workflow 4 bước của message trung chuyển."""

    step_key: str
    step_no: int
    label: str
    status: str
    hop_type: RelayHopType | None = None
    timestamp: datetime | None = None
    http_status: int | None = None
    latency_ms: int | None = None
    summary: str | None = None
    error_message: str | None = None


class RelayMessageStatusOut(BaseModel):
    """Phản hồi chuẩn cho Hệ thống A khi Pull trạng thái & kết quả theo correlation_id."""

    correlation_id: str
    route_code: str
    external_ref: str | None = None
    overall_status: RelayOverallStatus
    b_status: RelayBStatus
    a_push_status: RelayAPushStatus
    b_ack_ref: str | None = None
    a_pull_count: int = 0
    result_available: bool = False
    result_payload: Any = None
    retry_after_sec: int | None = None
    steps: list[RelayWorkflowStepOut] = Field(default_factory=list)
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_at: datetime
    updated_at: datetime | None = None
    completed_at: datetime | None = None


class RelayMockRunIn(BaseModel):
    """Tham số kích hoạt chạy thử End-to-End với Mock System B từ giao diện `/message-relay`."""

    route_id: int = Field(gt=0)
    payload: dict[str, Any] = Field(default_factory=dict)
    scenario: RelayMockScenario = "SUCCESS"
    delay_ms: int = Field(default=800, ge=0, le=30000)
    external_ref: str | None = Field(default=None, max_length=120)
    fail_a_push: bool = False

    @field_validator("external_ref")
    @classmethod
    def _check_external_ref(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if _has_crlf_or_ctrl(cleaned):
            raise ValueError("Mã tham chiếu ngoài chứa ký tự điều khiển không hợp lệ.")
        return cleaned


class RelayPurgePayloadsIn(BaseModel):
    """Tham số xóa chủ động dữ liệu payload test quá hạn (có ghi RECON_AUDIT_LOG)."""

    older_than_days: int = Field(default=30, ge=0, le=3650)
    route_id: int | None = Field(default=None, gt=0)
    confirm_text: str = ""
