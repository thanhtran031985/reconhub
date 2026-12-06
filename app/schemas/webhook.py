"""Pydantic v2 DTOs cho Inbound Webhook Endpoint và Outbound Webhook Subscription."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

WebhookAuthMode = Literal["HMAC_SHA256", "BEARER_TOKEN"]
WEBHOOK_AUTH_MODES: tuple[WebhookAuthMode, ...] = ("HMAC_SHA256", "BEARER_TOKEN")

WebhookEventType = Literal[
    "RECON_RUN_COMPLETED",
    "RECON_MISMATCH_DETECTED",
    "INGEST_COMPLETED",
    "INGEST_FAILED",
    "REPORT_EXPORT_READY",
]
WEBHOOK_EVENT_TYPES: tuple[WebhookEventType, ...] = (
    "RECON_RUN_COMPLETED",
    "RECON_MISMATCH_DETECTED",
    "INGEST_COMPLETED",
    "INGEST_FAILED",
    "REPORT_EXPORT_READY",
)

WebhookInboxStatus = Literal["PENDING", "PROCESSING", "PROCESSED", "FAILED", "DUPLICATE"]
WebhookOutboxStatus = Literal["PENDING", "SENDING", "DELIVERED", "DEAD_LETTER"]

DEFAULT_SIGNATURE_HEADER = "X-Webhook-Signature"
DEFAULT_TIMESTAMP_HEADER = "X-Webhook-Timestamp"
DEFAULT_MAX_PAYLOAD_BYTES = 5 * 1024 * 1024
MAX_ALLOWED_PAYLOAD_BYTES = 50 * 1024 * 1024

WEBHOOK_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{1,40}$")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$")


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
        raise ValueError("Tên HTTP header chỉ gồm chữ cái ASCII, chữ số, '-' hoặc '_'")
    return cleaned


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


def _dedup_non_empty_events(events: list[WebhookEventType]) -> list[WebhookEventType]:
    if not events:
        raise ValueError("Phải chọn ít nhất 1 loại sự kiện webhook")
    return list(dict.fromkeys(events))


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
    """Bộ lọc tùy chọn theo template_id / dataset_id cho Outbound Subscription."""

    model_config = ConfigDict(extra="forbid")

    template_id: int | None = Field(default=None, gt=0)
    dataset_id: int | None = Field(default=None, gt=0)
    template_ids: list[int] | None = None
    dataset_ids: list[int] | None = None


class WebhookSubscriptionCreateDTO(BaseModel):
    """Dữ liệu tạo mới đăng ký Outbound Webhook (`RECON_WEBHOOK_SUBSCRIPTION`)."""

    code: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=200)
    target_url: str = Field(min_length=1, max_length=1000)
    events: list[WebhookEventType] = Field(min_length=1)
    secret: str | None = Field(default=None, max_length=500)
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


class WebhookSubscriptionUpdateDTO(BaseModel):
    """Dữ liệu cập nhật Outbound Webhook Subscription (các trường None = giữ nguyên)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    target_url: str | None = Field(default=None, min_length=1, max_length=1000)
    events: list[WebhookEventType] | None = None
    secret: str | None = Field(default=None, max_length=500)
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


class WebhookSubscriptionResponse(BaseModel):
    """Thông tin Outbound Webhook Subscription trả về UI (không bao gồm secret gốc/mã hóa)."""

    id: int
    code: str
    name: str
    target_url: str
    events: list[WebhookEventType]
    has_secret: bool = True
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
