"""Pydantic v2 DTOs cho Inbound Webhook Endpoint và Outbound Webhook Subscription."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.engine.webhook_events import (
    DOMAIN_EVENT_TYPES,
    MAX_EVENT_PATTERNS_PER_SUBSCRIPTION,
    validate_field_equals_map,
    validate_webhook_event_pattern,
)
from app.engine.webhook_payload import MAX_PAYLOAD_TEMPLATE_CHARS, validate_payload_template

WebhookAuthMode = Literal["HMAC_SHA256", "BEARER_TOKEN"]
WEBHOOK_AUTH_MODES: tuple[WebhookAuthMode, ...] = ("HMAC_SHA256", "BEARER_TOKEN")

OutboundDestAuthType = Literal["NONE", "API_KEY", "BEARER", "BASIC", "CONNECTOR"]
OUTBOUND_DEST_AUTH_TYPES: tuple[OutboundDestAuthType, ...] = (
    "NONE",
    "API_KEY",
    "BEARER",
    "BASIC",
    "CONNECTOR",
)

OutboundPayloadMode = Literal["STANDARD", "DATA_ONLY", "SLACK_CHAT", "TEAMS_CARD", "CUSTOM_JSON"]
OUTBOUND_PAYLOAD_MODES: tuple[OutboundPayloadMode, ...] = (
    "STANDARD",
    "DATA_ONLY",
    "SLACK_CHAT",
    "TEAMS_CARD",
    "CUSTOM_JSON",
)

WebhookEventType = str
WEBHOOK_EVENT_TYPES: tuple[str, ...] = DOMAIN_EVENT_TYPES

WebhookInboxStatus = Literal["PENDING", "PROCESSING", "PROCESSED", "FAILED", "DUPLICATE"]
WebhookOutboxStatus = Literal["PENDING", "SENDING", "DELIVERED", "DEAD_LETTER"]

DEFAULT_SIGNATURE_HEADER = "X-Webhook-Signature"
DEFAULT_TIMESTAMP_HEADER = "X-Webhook-Timestamp"
DEFAULT_MAX_PAYLOAD_BYTES = 5 * 1024 * 1024
MAX_ALLOWED_PAYLOAD_BYTES = 50 * 1024 * 1024

WEBHOOK_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,40}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_RESERVED_OUTBOUND_HEADERS_LOWER: frozenset[str] = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "x-reconhub-signature",
        "x-reconhub-timestamp",
        "x-reconhub-event",
        "x-reconhub-delivery-id",
        "webhook-id",
        "webhook-timestamp",
        "webhook-signature",
    }
)


def _validate_webhook_code(value: str) -> str:
    cleaned = value.strip()
    if not WEBHOOK_CODE_RE.match(cleaned):
        raise ValueError("Mã webhook phải bắt đầu bằng A-Z, chỉ gồm A-Z, 0-9, '_' hoặc '-', dài 2–41 ký tự")
    return cleaned


def _validate_non_empty_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Tên không được để trống")
    return cleaned


def _validate_optional_secret(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not value.strip():
        raise ValueError("Khóa bí mật không được chỉ chứa khoảng trắng")
    if len(value) < 8:
        raise ValueError("Khóa bí mật phải có độ dài tối thiểu 8 ký tự")
    return value


def _validate_http_header_name(value: str) -> str:
    cleaned = value.strip()
    if not _HEADER_NAME_RE.match(cleaned):
        raise ValueError("Tên HTTP header chỉ gồm chữ cái ASCII, chữ số, '.', '-' hoặc '_'")
    return cleaned


def _has_crlf_or_ctrl(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_outbound_custom_headers(headers: dict[str, str] | None) -> dict[str, str] | None:
    if headers is None:
        return None
    cleaned_map: dict[str, str] = {}
    for raw_k, raw_v in headers.items():
        k = _validate_http_header_name(str(raw_k))
        if k.lower() in _RESERVED_OUTBOUND_HEADERS_LOWER:
            raise ValueError(f"Header '{k}' là header chữ ký hệ thống dành riêng, không được ghi đè.")
        v = str(raw_v)
        if _has_crlf_or_ctrl(v):
            raise ValueError(f"Giá trị header '{k}' chứa ký tự điều khiển CRLF không hợp lệ.")
        cleaned_map[k] = v
    return cleaned_map


def _validate_http_target_url(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ValueError("URL đích không hợp lệ")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("URL đích chỉ chấp nhận giao thức http hoặc https")
    if not parsed.hostname:
        raise ValueError("URL đích thiếu tên miền hoặc địa chỉ máy chủ")
    if parsed.username or parsed.password:
        raise ValueError("URL đích không được nhúng thông tin xác thực trong URL")
    return cleaned


def _dedup_non_empty_events(events: list[str]) -> list[str]:
    if not events:
        raise ValueError("Phải chọn ít nhất 1 loại sự kiện webhook")
    validated = [validate_webhook_event_pattern(ev) for ev in events]
    deduped = list(dict.fromkeys(validated))
    if len(deduped) > MAX_EVENT_PATTERNS_PER_SUBSCRIPTION:
        raise ValueError(f"Mỗi đăng ký webhook chỉ hỗ trợ tối đa {MAX_EVENT_PATTERNS_PER_SUBSCRIPTION} mẫu sự kiện.")
    return deduped


class WebhookEndpointCreateDTO(BaseModel):
    """Dữ liệu tạo mới một cổng nhận Inbound Webhook (`RECON_WEBHOOK_ENDPOINT`)."""

    code: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=200)
    flow_id: int = Field(gt=0)
    auth_mode: WebhookAuthMode = "HMAC_SHA256"
    secret: str | None = Field(default=None, max_length=500)
    signature_header: str = Field(default=DEFAULT_SIGNATURE_HEADER, min_length=1, max_length=100)
    timestamp_header: str = Field(default=DEFAULT_TIMESTAMP_HEADER, min_length=1, max_length=100)
    max_payload_bytes: int = Field(default=DEFAULT_MAX_PAYLOAD_BYTES, ge=1024, le=MAX_ALLOWED_PAYLOAD_BYTES)
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        return _validate_webhook_code(v)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _validate_non_empty_name(v)

    @field_validator("secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("signature_header", "timestamp_header")
    @classmethod
    def _check_headers(cls, v: str) -> str:
        return _validate_http_header_name(v)


class WebhookEndpointUpdateDTO(BaseModel):
    """Dữ liệu cập nhật cổng nhận Inbound Webhook (các trường None = giữ nguyên)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    flow_id: int | None = Field(default=None, gt=0)
    auth_mode: WebhookAuthMode | None = None
    secret: str | None = Field(default=None, max_length=500)
    signature_header: str | None = Field(default=None, min_length=1, max_length=100)
    timestamp_header: str | None = Field(default=None, min_length=1, max_length=100)
    max_payload_bytes: int | None = Field(default=None, ge=1024, le=MAX_ALLOWED_PAYLOAD_BYTES)
    is_active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return _validate_non_empty_name(v) if v is not None else None

    @field_validator("secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("signature_header", "timestamp_header")
    @classmethod
    def _check_headers(cls, v: str | None) -> str | None:
        return _validate_http_header_name(v) if v is not None else None


class WebhookEndpointResponse(BaseModel):
    """Thông tin Inbound Webhook Endpoint trả về UI (không bao gồm secret gốc/mã hóa)."""

    id: int
    code: str
    name: str
    flow_id: int
    auth_mode: WebhookAuthMode
    has_secret: bool = True
    signature_header: str = DEFAULT_SIGNATURE_HEADER
    timestamp_header: str = DEFAULT_TIMESTAMP_HEADER
    max_payload_bytes: int = DEFAULT_MAX_PAYLOAD_BYTES
    is_active: bool = True
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime | None = None
    row_version: int = 1


class WebhookEventFilter(BaseModel):
    """Bộ lọc tùy chọn theo template_id / dataset_id / report_id / actor / field_equals cho Outbound Subscription."""

    model_config = ConfigDict(extra="forbid")

    template_id: int | None = Field(default=None, gt=0)
    dataset_id: int | None = Field(default=None, gt=0)
    template_ids: list[int] | None = None
    dataset_ids: list[int] | None = None
    report_id: int | None = Field(default=None, gt=0)
    report_ids: list[int] | None = None
    actor: str | None = Field(default=None, max_length=120)
    field_equals: dict[str, str] | None = None

    @field_validator("actor")
    @classmethod
    def _check_actor(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if _has_crlf_or_ctrl(cleaned):
            raise ValueError("Tên người thực hiện lọc không được chứa ký tự điều khiển.")
        return cleaned

    @field_validator("template_ids", "dataset_ids", "report_ids")
    @classmethod
    def _check_positive_ids(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return None
        cleaned = list(dict.fromkeys(v))
        if any(item <= 0 for item in cleaned):
            raise ValueError("Danh sách mã ID lọc phải gồm các số nguyên dương.")
        return cleaned if cleaned else None

    @field_validator("field_equals", mode="before")
    @classmethod
    def _check_field_equals(cls, v: Any) -> dict[str, str] | None:
        if v is None:
            return None
        return validate_field_equals_map(v)


class OutboundDestAuthConfig(BaseModel):
    """Thông tin xác thực đích của Outbound Webhook (lưu mã hóa Fernet tại DEST_AUTH_CONFIG_ENC)."""

    model_config = ConfigDict(extra="forbid")

    header_name: str | None = Field(default=None, max_length=100)
    api_key: str | None = Field(default=None, max_length=4000, repr=False)
    token: str | None = Field(default=None, max_length=4000, repr=False)
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=2000, repr=False)

    @model_validator(mode="after")
    def _sanitize_dest_auth(self) -> OutboundDestAuthConfig:
        for attr in ("header_name", "api_key", "token", "username", "password"):
            val = getattr(self, attr)
            if val is not None and _has_crlf_or_ctrl(val):
                raise ValueError(f"Trường xác thực đích '{attr}' chứa ký tự điều khiển không hợp lệ.")
        if self.header_name is not None:
            hn = self.header_name.strip()
            if hn:
                valid_hn = _validate_http_header_name(hn)
                if valid_hn.lower() in _RESERVED_OUTBOUND_HEADERS_LOWER:
                    raise ValueError(f"Header '{valid_hn}' là header hệ thống dành riêng.")
                self.header_name = valid_hn
            else:
                self.header_name = None
        if self.username is not None:
            u = self.username.strip()
            self.username = u if u else None
        for sec_attr in ("api_key", "token", "password"):
            sv = getattr(self, sec_attr)
            if sv is not None:
                sv_strip = sv.strip()
                setattr(self, sec_attr, sv_strip if sv_strip else None)
        return self

    def validate_for_dest_auth_type(
        self,
        auth_type: OutboundDestAuthType,
        *,
        require_secret: bool = True,
    ) -> OutboundDestAuthConfig:
        if auth_type == "API_KEY":
            if not self.header_name:
                self.header_name = "X-API-Key"
            if require_secret and not self.api_key:
                raise ValueError("Xác thực đích API_KEY yêu cầu nhập Khóa API (api_key) của hệ thống ngoài.")
        elif auth_type == "BEARER":
            if require_secret and not self.token:
                raise ValueError("Xác thực đích BEARER yêu cầu nhập Bearer Token của hệ thống ngoài.")
        elif auth_type == "BASIC":
            if not self.username:
                raise ValueError("Xác thực đích BASIC yêu cầu nhập Tên đăng nhập (username) của hệ thống ngoài.")
            if require_secret and not self.password:
                raise ValueError("Xác thực đích BASIC yêu cầu nhập Mật khẩu (password) của hệ thống ngoài.")
        return self


class WebhookSubscriptionCreateDTO(BaseModel):
    """Dữ liệu tạo mới đăng ký Outbound Webhook (`RECON_WEBHOOK_SUBSCRIPTION`)."""

    code: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=200)
    target_url: str = Field(min_length=1, max_length=1000)
    events: list[WebhookEventType] = Field(min_length=1)
    secret: str | None = Field(default=None, max_length=500, repr=False)
    dest_auth_type: OutboundDestAuthType = "NONE"
    api_connector_id: int | None = Field(default=None, gt=0)
    dest_auth_config: OutboundDestAuthConfig | None = Field(default=None, repr=False)
    custom_headers: dict[str, str] | None = Field(default=None, repr=False)
    payload_mode: OutboundPayloadMode = "STANDARD"
    payload_template: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)
    event_filter: WebhookEventFilter | None = Field(
        default=None,
        validation_alias=AliasChoices("event_filter", "filter_json", "filters"),
    )
    timeout_sec: int = Field(default=10, ge=1, le=120)
    max_retries: int = Field(default=5, ge=0, le=10)
    allow_private_net: bool = False
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        return _validate_webhook_code(v)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _validate_non_empty_name(v)

    @field_validator("target_url")
    @classmethod
    def _check_target_url(cls, v: str) -> str:
        return _validate_http_target_url(v)

    @field_validator("events")
    @classmethod
    def _check_events(cls, v: list[WebhookEventType]) -> list[WebhookEventType]:
        return _dedup_non_empty_events(v)

    @field_validator("secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("custom_headers")
    @classmethod
    def _check_custom_headers(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_outbound_custom_headers(v)

    @model_validator(mode="after")
    def _check_dest_auth_consistency(self) -> WebhookSubscriptionCreateDTO:
        if self.dest_auth_type == "NONE":
            self.api_connector_id = None
            self.dest_auth_config = None
        elif self.dest_auth_type == "CONNECTOR":
            if self.api_connector_id is None:
                raise ValueError("Chế độ xác thực đích CONNECTOR yêu cầu chọn Kết nối REST API (api_connector_id).")
            self.dest_auth_config = None
        else:
            self.api_connector_id = None
            if self.dest_auth_config is None:
                raise ValueError(f"Chế độ xác thực đích '{self.dest_auth_type}' yêu cầu cấu hình dest_auth_config.")
            self.dest_auth_config.validate_for_dest_auth_type(self.dest_auth_type, require_secret=True)

        if self.payload_mode == "CUSTOM_JSON":
            self.payload_template = validate_payload_template(self.payload_template or "")
        else:
            self.payload_template = None
        return self


class WebhookSubscriptionUpdateDTO(BaseModel):
    """Dữ liệu cập nhật Outbound Webhook Subscription (các trường None = giữ nguyên)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    target_url: str | None = Field(default=None, min_length=1, max_length=1000)
    events: list[WebhookEventType] | None = None
    secret: str | None = Field(default=None, max_length=500, repr=False)
    dest_auth_type: OutboundDestAuthType | None = None
    api_connector_id: int | None = Field(default=None, gt=0)
    dest_auth_config: OutboundDestAuthConfig | None = Field(default=None, repr=False)
    custom_headers: dict[str, str] | None = Field(default=None, repr=False)
    payload_mode: OutboundPayloadMode | None = None
    payload_template: str | None = Field(default=None, max_length=MAX_PAYLOAD_TEMPLATE_CHARS)
    event_filter: WebhookEventFilter | None = Field(
        default=None,
        validation_alias=AliasChoices("event_filter", "filter_json", "filters"),
    )
    timeout_sec: int | None = Field(default=None, ge=1, le=120)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    allow_private_net: bool | None = None
    is_active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return _validate_non_empty_name(v) if v is not None else None

    @field_validator("target_url")
    @classmethod
    def _check_target_url(cls, v: str | None) -> str | None:
        return _validate_http_target_url(v) if v is not None else None

    @field_validator("events")
    @classmethod
    def _check_events(cls, v: list[WebhookEventType] | None) -> list[WebhookEventType] | None:
        return _dedup_non_empty_events(v) if v is not None else None

    @field_validator("secret")
    @classmethod
    def _check_secret(cls, v: str | None) -> str | None:
        return _validate_optional_secret(v)

    @field_validator("custom_headers")
    @classmethod
    def _check_custom_headers(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_outbound_custom_headers(v)

    @field_validator("payload_template")
    @classmethod
    def _check_payload_template(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return validate_payload_template(v)


class WebhookSubscriptionResponse(BaseModel):
    """Thông tin Outbound Webhook Subscription trả về UI (không bao gồm secret gốc/mã hóa)."""

    id: int
    code: str
    name: str
    target_url: str
    events: list[WebhookEventType]
    has_secret: bool = True
    dest_auth_type: OutboundDestAuthType = "NONE"
    api_connector_id: int | None = None
    has_dest_auth_secret: bool = False
    dest_auth_meta: dict[str, Any] = Field(default_factory=dict)
    custom_header_names: list[str] = Field(default_factory=list)
    payload_mode: OutboundPayloadMode = "STANDARD"
    payload_template: str | None = None
    event_filter: WebhookEventFilter | None = None
    timeout_sec: int = 10
    max_retries: int = 5
    allow_private_net: bool = False
    is_active: bool = True
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime | None = None
    row_version: int = 1
