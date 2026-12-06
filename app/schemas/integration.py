"""Pydantic v2 DTOs cho REST API Connector & Luồng Tích Hợp (Task 121, Spec 09 §4.2)."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.engine.cron import parse_cron
from app.engine.json_extract import extract_json_path
from app.schemas.dataset import (
    DedupPolicy,
    DedupPolicyInput,
    WriteMode,
    WriteModeInput,
    validate_dataset_col_name,
)

INTEGRATION_CODE_REGEX = r"^[A-Z][A-Z0-9_]{1,40}$"
_INTEGRATION_CODE_RE = re.compile(INTEGRATION_CODE_REGEX)
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_PARAM_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,60}$")

_SENSITIVE_HEADER_EXACT = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
    }
)
_SENSITIVE_HEADER_SUBSTRINGS = ("secret", "token", "password", "api-key", "apikey")


class ApiAuthType(StrEnum):
    NONE = "NONE"
    API_KEY = "API_KEY"
    BEARER = "BEARER"
    BASIC = "BASIC"
    OAUTH2_CLIENT_CREDENTIALS = "OAUTH2_CLIENT_CREDENTIALS"
    SESSION_TOKEN = "SESSION_TOKEN"


ApiAuthTypeInput = (
    ApiAuthType | Literal["NONE", "API_KEY", "BEARER", "BASIC", "OAUTH2_CLIENT_CREDENTIALS", "SESSION_TOKEN"]
)


class FlowSourceType(StrEnum):
    REST_API = "REST_API"
    FILE_DROP = "FILE_DROP"
    WEBHOOK = "WEBHOOK"


FlowSourceTypeInput = FlowSourceType | Literal["REST_API", "FILE_DROP", "WEBHOOK"]


class PaginationMode(StrEnum):
    NONE = "NONE"
    PAGE = "PAGE"
    OFFSET = "OFFSET"
    CURSOR = "CURSOR"


PaginationModeInput = PaginationMode | Literal["NONE", "PAGE", "OFFSET", "CURSOR"]


class RangeMode(StrEnum):
    PAYLOAD_MIN_MAX = "PAYLOAD_MIN_MAX"
    FLOW_WINDOW = "FLOW_WINDOW"


RangeModeInput = RangeMode | Literal["PAYLOAD_MIN_MAX", "FLOW_WINDOW"]


class PostActionType(StrEnum):
    NONE = "NONE"
    TRIGGER_TEMPLATE_RUN = "TRIGGER_TEMPLATE_RUN"
    TRIGGER_BATCH_RUN = "TRIGGER_BATCH_RUN"


PostActionTypeInput = PostActionType | Literal["NONE", "TRIGGER_TEMPLATE_RUN", "TRIGGER_BATCH_RUN"]
PostActionRangeSource = Literal["PAYLOAD_MIN_MAX", "FLOW_WINDOW", "TODAY", "YESTERDAY"]


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_integration_code(value: str) -> str:
    cleaned = value.strip()
    if not _INTEGRATION_CODE_RE.fullmatch(cleaned):
        raise ValueError(
            f"Mã '{value}' không hợp lệ: bắt buộc bắt đầu bằng A-Z, chỉ gồm A-Z, 0-9, '_' và dài 2–41 ký tự."
        )
    return cleaned


def _validate_non_empty_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or _has_control_chars(cleaned):
        raise ValueError("Tên không được để trống hoặc chứa ký tự điều khiển.")
    return cleaned


def _validate_http_url(value: str, field_label: str = "URL") -> str:
    cleaned = value.strip()
    if not cleaned or _has_control_chars(cleaned) or any(ch.isspace() for ch in cleaned) or "\\" in cleaned:
        raise ValueError(f"{field_label} không hợp lệ.")

    try:
        parsed = urlsplit(cleaned)
    except ValueError as exc:
        raise ValueError(f"{field_label} sai cú pháp: {exc}") from exc

    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"{field_label} chỉ chấp nhận giao thức http hoặc https.")
    if not parsed.hostname:
        raise ValueError(f"{field_label} thiếu tên miền hoặc địa chỉ máy chủ.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{field_label} không được nhúng thông tin xác thực trong URL.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Cổng kết nối trong {field_label} không hợp lệ: {exc}") from exc
    if port is not None and (port <= 0 or port > 65535):
        raise ValueError(f"Cổng kết nối trong {field_label} nằm ngoài phạm vi 1..65535.")

    return cleaned


def _validate_default_headers(headers: dict[str, str]) -> dict[str, str]:
    cleaned_map: dict[str, str] = {}
    for raw_k, raw_v in headers.items():
        key = str(raw_k).strip()
        if not _HEADER_NAME_RE.fullmatch(key):
            raise ValueError(
                f"Tên HTTP header '{raw_k}' không hợp lệ (chỉ chấp nhận chữ cái ASCII, chữ số, '.', '-', '_')."
            )
        low_key = key.lower()
        if low_key in _SENSITIVE_HEADER_EXACT or any(sub in low_key for sub in _SENSITIVE_HEADER_SUBSTRINGS):
            raise ValueError(
                f"Không đặt header xác thực nhạy cảm '{key}' trong default_headers; "
                "vui lòng cấu hình trong auth_config để mã hóa Fernet."
            )
        val = str(raw_v)
        if _has_control_chars(val):
            raise ValueError(f"Giá trị HTTP header '{key}' chứa ký tự điều khiển CRLF không hợp lệ.")
        cleaned_map[key] = val
    return cleaned_map


class ApiAuthSecretConfig(BaseModel):
    """Cấu hình bí mật xác thực của REST API Connector (lưu mã hóa Fernet tại AUTH_CONFIG_ENC)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    location: Literal["HEADER", "QUERY"] = "HEADER"
    header_name: str | None = Field(default=None, max_length=100)
    key_name: str | None = Field(default=None, max_length=100)
    api_key: str | None = Field(default=None, max_length=2000, repr=False)
    token: str | None = Field(default=None, max_length=4000, repr=False)
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=1000, repr=False)
    token_url: str | None = Field(default=None, max_length=1000)
    client_id: str | None = Field(default=None, max_length=200)
    client_secret: str | None = Field(default=None, max_length=2000, repr=False)
    scope: str | None = Field(default=None, max_length=500)
    client_auth_method: Literal["AUTO", "BASIC", "POST"] = "AUTO"
    # Cấu hình 3 bước cho SESSION_TOKEN (Custom Login Endpoint -> Token Extractor -> Injector)
    login_url: str | None = Field(default=None, max_length=1000)
    login_method: Literal["POST", "GET"] = "POST"
    login_content_type: Literal["JSON", "FORM"] = "JSON"
    login_body: str | None = Field(default=None, max_length=8000, repr=False)
    token_extract_path: str = Field(default="AUTO", max_length=300)
    token_prefix: str = Field(default="Bearer ", max_length=60)
    token_expires_path: str | None = Field(default=None, max_length=300)
    token_ttl_sec: int | None = Field(default=None, ge=0, le=864000)

    @model_validator(mode="after")
    def _sanitize_fields(self) -> ApiAuthSecretConfig:
        for attr in (
            "header_name",
            "key_name",
            "api_key",
            "token",
            "username",
            "password",
            "token_url",
            "client_id",
            "client_secret",
            "scope",
            "login_url",
            "token_extract_path",
            "token_prefix",
            "token_expires_path",
        ):
            val = getattr(self, attr)
            if val is not None and _has_control_chars(val):
                raise ValueError(f"Trường xác thực '{attr}' chứa ký tự điều khiển không hợp lệ.")

        if self.login_body is not None:
            if any((ord(ch) < 32 and ch not in ("\n", "\r", "\t")) or ord(ch) == 127 for ch in self.login_body):
                raise ValueError("Trường 'login_body' chứa ký tự điều khiển nhị phân không hợp lệ.")
            lb_strip = self.login_body.strip()
            self.login_body = lb_strip if lb_strip else None

        raw_key = self.header_name if self.header_name is not None else self.key_name
        clean_key = raw_key.strip() if raw_key is not None and raw_key.strip() else None
        self.header_name = clean_key
        self.key_name = clean_key
        if self.username is not None:
            u = self.username.strip()
            self.username = u if u else None
        if self.client_id is not None:
            cid = self.client_id.strip()
            self.client_id = cid if cid else None
        if self.scope is not None:
            sc = self.scope.strip()
            self.scope = sc if sc else None
        if self.token_url is not None:
            t_url = self.token_url.strip()
            self.token_url = _validate_http_url(t_url, "token_url") if t_url else None
        if self.login_url is not None:
            l_url = self.login_url.strip()
            self.login_url = _validate_http_url(l_url, "login_url") if l_url else None

        ext_clean = (self.token_extract_path or "AUTO").strip()
        if not ext_clean or ext_clean.upper() in ("AUTO", "$AUTO"):
            self.token_extract_path = "AUTO"
        elif ext_clean.lower().startswith("header:"):
            hdr_part = ext_clean[7:].strip()
            if not hdr_part or not _HEADER_NAME_RE.fullmatch(hdr_part):
                raise ValueError(f"Tên header trích xuất token '{ext_clean}' không hợp lệ.")
            self.token_extract_path = f"header:{hdr_part}"
        else:
            extract_json_path({}, ext_clean)
            self.token_extract_path = ext_clean

        if self.token_expires_path is not None:
            exp_clean = self.token_expires_path.strip()
            if exp_clean:
                extract_json_path({}, exp_clean)
                self.token_expires_path = exp_clean
            else:
                self.token_expires_path = None
        return self

    def validate_for_auth_type(self, auth_type: ApiAuthType) -> ApiAuthSecretConfig:
        """Kiểm tra đủ trường bắt buộc tương ứng với phương thức xác thực ``auth_type``."""
        if auth_type == ApiAuthType.API_KEY:
            if not self.key_name:
                raise ValueError("Xác thực API_KEY yêu cầu khai báo tên header/tham số (header_name / key_name).")
            if self.location == "HEADER" and not _HEADER_NAME_RE.fullmatch(self.key_name):
                raise ValueError(f"Tên header API_KEY '{self.key_name}' không hợp lệ.")
            if self.location == "QUERY" and not _PARAM_NAME_RE.fullmatch(self.key_name):
                raise ValueError(f"Tên tham số query API_KEY '{self.key_name}' không hợp lệ.")
            if not self.api_key or not self.api_key.strip():
                raise ValueError("Xác thực API_KEY yêu cầu khai báo giá trị api_key.")

        elif auth_type == ApiAuthType.BEARER:
            if not self.token or not self.token.strip():
                raise ValueError("Xác thực BEARER yêu cầu khai báo giá trị token.")

        elif auth_type == ApiAuthType.BASIC:
            if not self.username:
                raise ValueError("Xác thực BASIC yêu cầu khai báo username.")
            if not self.password:
                raise ValueError("Xác thực BASIC yêu cầu khai báo password.")

        elif auth_type == ApiAuthType.OAUTH2_CLIENT_CREDENTIALS:
            if not self.token_url:
                raise ValueError("Xác thực OAUTH2_CLIENT_CREDENTIALS yêu cầu khai báo token_url.")
            if not self.client_id:
                raise ValueError("Xác thực OAUTH2_CLIENT_CREDENTIALS yêu cầu khai báo client_id.")
            if not self.client_secret or not self.client_secret.strip():
                raise ValueError("Xác thực OAUTH2_CLIENT_CREDENTIALS yêu cầu khai báo client_secret.")

        elif auth_type == ApiAuthType.SESSION_TOKEN:
            if not self.login_url:
                raise ValueError("Xác thực SESSION_TOKEN yêu cầu khai báo địa chỉ đăng nhập (login_url).")
            if not self.key_name:
                default_target = "Authorization" if self.location == "HEADER" else "token"
                self.key_name = default_target
                self.header_name = default_target
            if self.location == "HEADER" and not _HEADER_NAME_RE.fullmatch(self.key_name):
                raise ValueError(f"Tên header truyền token '{self.key_name}' không hợp lệ.")
            if self.location == "QUERY" and not _PARAM_NAME_RE.fullmatch(self.key_name):
                raise ValueError(f"Tên tham số query truyền token '{self.key_name}' không hợp lệ.")

        return self


class ApiConnectorCreateDTO(BaseModel):
    """DTO khởi tạo mới kết nối REST API (`RECON_API_CONNECTOR`)."""

    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=1000)
    auth_type: ApiAuthTypeInput = ApiAuthType.NONE
    auth_config: ApiAuthSecretConfig | None = Field(default=None, repr=False)
    default_headers: dict[str, str] = Field(default_factory=dict)
    timeout_sec: int = Field(default=30, ge=1, le=120)
    verify_ssl: bool = True
    allow_private_net: bool = False
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        return _validate_integration_code(v)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _validate_non_empty_name(v)

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: str) -> str:
        return _validate_http_url(v, "base_url")

    @field_validator("default_headers")
    @classmethod
    def _check_default_headers(cls, v: dict[str, str]) -> dict[str, str]:
        return _validate_default_headers(v)

    @model_validator(mode="after")
    def _validate_auth_consistency(self) -> ApiConnectorCreateDTO:
        resolved_auth = ApiAuthType(str(self.auth_type))
        self.auth_type = resolved_auth
        if resolved_auth == ApiAuthType.NONE:
            self.auth_config = None
        else:
            if self.auth_config is None:
                raise ValueError(f"Phương thức xác thực '{resolved_auth}' yêu cầu cung cấp cấu hình auth_config.")
            self.auth_config.validate_for_auth_type(resolved_auth)
        return self


class ApiConnectorUpdateDTO(BaseModel):
    """DTO cập nhật kết nối REST API (các trường None = giữ nguyên)."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, min_length=1, max_length=1000)
    auth_type: ApiAuthTypeInput | None = None
    auth_config: ApiAuthSecretConfig | None = Field(default=None, repr=False)
    default_headers: dict[str, str] | None = None
    timeout_sec: int | None = Field(default=None, ge=1, le=120)
    verify_ssl: bool | None = None
    allow_private_net: bool | None = None
    is_active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)
    expected_row_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return _validate_non_empty_name(v) if v is not None else None

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, v: str | None) -> str | None:
        return _validate_http_url(v, "base_url") if v is not None else None

    @field_validator("default_headers")
    @classmethod
    def _check_default_headers(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_default_headers(v) if v is not None else None

    @model_validator(mode="after")
    def _validate_partial_auth(self) -> ApiConnectorUpdateDTO:
        ver = self.expected_row_version if self.expected_row_version is not None else self.row_version
        self.expected_row_version = ver
        self.row_version = ver
        if self.auth_type is not None:
            resolved_auth = ApiAuthType(str(self.auth_type))
            self.auth_type = resolved_auth
            if resolved_auth == ApiAuthType.NONE:
                self.auth_config = None
            elif self.auth_config is not None:
                has_new_secret = any(
                    bool(v and v.strip())
                    for v in (
                        self.auth_config.api_key,
                        self.auth_config.token,
                        self.auth_config.password,
                        self.auth_config.client_secret,
                        self.auth_config.login_body,
                    )
                )
                if has_new_secret:
                    self.auth_config.validate_for_auth_type(resolved_auth)
        return self


class ApiConnectorResponse(BaseModel):
    """Thông tin REST API Connector trả ra UI/service (tuyệt đối không chứa secret gốc/mã hóa)."""

    model_config = ConfigDict(extra="forbid")

    id: int
    code: str
    name: str
    description: str | None = None
    base_url: str
    auth_type: ApiAuthTypeInput
    has_auth_secret: bool = False
    auth_meta: dict[str, Any] = Field(default_factory=dict)
    default_headers: dict[str, str] = Field(default_factory=dict)
    timeout_sec: int = 30
    verify_ssl: bool = True
    allow_private_net: bool = False
    is_active: bool = True
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime | None = None
    row_version: int = 1

    @model_validator(mode="after")
    def _normalize_enum_fields(self) -> ApiConnectorResponse:
        self.auth_type = ApiAuthType(str(self.auth_type))
        return self


class RestApiSourceConfigDTO(BaseModel):
    """Cấu hình chi tiết endpoint, JSONPath & phân trang cho nguồn REST_API."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    endpoint_path: str = Field(default="/", min_length=1, max_length=500)
    method: Literal["GET", "POST"] = "GET"
    query_params: dict[str, str] = Field(default_factory=dict)
    body_template: str | dict[str, Any] | None = None
    records_json_path: str = Field(default="$", min_length=1, max_length=300)
    pagination_mode: PaginationModeInput = PaginationMode.NONE
    pagination_location: Literal["AUTO", "QUERY", "BODY"] = "AUTO"
    page_param: str = Field(default="page", min_length=1, max_length=60)
    size_param: str = Field(
        default="page_size",
        min_length=1,
        max_length=60,
        validation_alias=AliasChoices("size_param", "page_size_param", "limit_param"),
    )
    offset_param: str = Field(default="offset", min_length=1, max_length=60)
    page_size: int = Field(default=100, ge=1, le=5000)
    cursor_param: str = Field(default="cursor", min_length=1, max_length=60)
    next_cursor_json_path: str | None = Field(default=None, max_length=300)
    max_pages: int = Field(default=100_000, ge=1, le=100_000)
    max_rows: int = Field(default=500_000, ge=1, le=500_000)
    max_retries: int = Field(default=5, ge=0, le=10)
    concurrency: int = Field(default=5, ge=1, le=20)

    @field_validator("method", mode="before")
    @classmethod
    def _upper_method(cls, v: Any) -> Any:
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("endpoint_path")
    @classmethod
    def _check_endpoint_path(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or _has_control_chars(cleaned) or any(ch.isspace() for ch in cleaned) or "\\" in cleaned:
            raise ValueError("endpoint_path không hợp lệ.")
        lower = cleaned.lower()
        if lower.startswith(("http://", "https://", "//")):
            raise ValueError("endpoint_path chỉ nhận đường dẫn tương đối trên connector (không ghi đè máy chủ đích).")
        return cleaned if cleaned.startswith("/") else f"/{cleaned}"

    @field_validator("page_param", "size_param", "offset_param", "cursor_param")
    @classmethod
    def _check_param_names(cls, v: str) -> str:
        cleaned = v.strip()
        if not _PARAM_NAME_RE.fullmatch(cleaned):
            raise ValueError(f"Tên tham số phân trang '{v}' không hợp lệ.")
        return cleaned

    @field_validator("records_json_path")
    @classmethod
    def _check_records_json_path(cls, v: str) -> str:
        cleaned = v.strip()
        if cleaned.upper() in ("AUTO", "$AUTO"):
            return "AUTO"
        extract_json_path({}, cleaned)
        return cleaned

    @model_validator(mode="after")
    def _validate_pagination_rules(self) -> RestApiSourceConfigDTO:
        resolved_mode = PaginationMode(str(self.pagination_mode))
        self.pagination_mode = resolved_mode

        for k, val in list(self.query_params.items()):
            clean_k = str(k).strip()
            if not clean_k or _has_control_chars(clean_k) or _has_control_chars(str(val)):
                raise ValueError(f"query_params chứa khóa hoặc giá trị không hợp lệ: '{k}'.")

        if self.next_cursor_json_path is not None:
            nc = self.next_cursor_json_path.strip()
            if nc:
                extract_json_path({}, nc)
                self.next_cursor_json_path = nc
            else:
                self.next_cursor_json_path = None

        if resolved_mode == PaginationMode.CURSOR and not self.next_cursor_json_path:
            raise ValueError("Chế độ phân trang CURSOR bắt buộc khai báo next_cursor_json_path.")

        return self


class FieldMappingItemDTO(BaseModel):
    """Quy tắc ánh xạ một trường nguồn sang cột đích ``COL_NAME`` của Dataset."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    source: str = Field(
        min_length=1,
        max_length=200,
        validation_alias=AliasChoices("source", "source_path"),
    )
    target: str = Field(
        validation_alias=AliasChoices("target", "col_name", "target_col"),
    )
    default: Any = None
    norm: list[str | dict[str, Any]] = Field(default_factory=list)

    @field_validator("source")
    @classmethod
    def _check_source(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or _has_control_chars(cleaned):
            raise ValueError("Đường dẫn trường nguồn (source) không được để trống.")
        if cleaned.startswith("$"):
            extract_json_path({}, cleaned)
        return cleaned

    @field_validator("target")
    @classmethod
    def _check_target(cls, v: str) -> str:
        return validate_dataset_col_name(v.strip())


class PostActionConfigDTO(BaseModel):
    """Cấu hình kích hoạt đối soát tự động ngay sau khi luồng tích hợp nạp thành công."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    template_id: int | None = Field(default=None, gt=0)
    batch_def_id: int | None = Field(
        default=None,
        gt=0,
        validation_alias=AliasChoices("batch_def_id", "batch_id"),
    )
    data_source_id: int | None = Field(default=None, gt=0)
    window_days: int = Field(default=1, ge=0, le=366)
    range_source: PostActionRangeSource = "PAYLOAD_MIN_MAX"

    def validate_for_action(self, action_type: PostActionType) -> PostActionConfigDTO:
        if action_type == PostActionType.TRIGGER_TEMPLATE_RUN and self.template_id is None:
            raise ValueError("Hành động TRIGGER_TEMPLATE_RUN bắt buộc khai báo template_id.")
        if action_type == PostActionType.TRIGGER_BATCH_RUN and self.batch_def_id is None:
            raise ValueError("Hành động TRIGGER_BATCH_RUN bắt buộc khai báo batch_def_id.")
        return self


def _validate_unique_field_mappings(items: list[FieldMappingItemDTO]) -> list[FieldMappingItemDTO]:
    seen_targets: set[str] = set()
    for item in items:
        if item.target in seen_targets:
            raise ValueError(f"Cột đích Dataset '{item.target}' bị ánh xạ trùng lặp trong field_mapping.")
        seen_targets.add(item.target)
    return items


class IntegrationFlowCreateDTO(BaseModel):
    """DTO khởi tạo mới Luồng tích hợp (`RECON_INTEGRATION_FLOW`) kèm WRITE_MODE riêng theo nguồn."""

    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=2, max_length=41)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    source_type: FlowSourceTypeInput = FlowSourceType.REST_API
    api_connector_id: int | None = Field(default=None, gt=0)
    source_config: RestApiSourceConfigDTO | dict[str, Any] = Field(default_factory=RestApiSourceConfigDTO)
    target_dataset_id: int = Field(gt=0)
    write_mode: WriteModeInput = WriteMode.APPEND
    dedup_policy: DedupPolicyInput = DedupPolicy.LAST_WINS
    range_mode: RangeModeInput = RangeMode.PAYLOAD_MIN_MAX
    field_mapping: list[FieldMappingItemDTO] = Field(default_factory=list)
    schedule_enabled: bool = False
    cron_expr: str | None = Field(default=None, max_length=100)
    post_action_type: PostActionTypeInput = PostActionType.NONE
    post_action_config: PostActionConfigDTO | None = None
    is_active: bool = True

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        return _validate_integration_code(v)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return _validate_non_empty_name(v)

    @field_validator("field_mapping")
    @classmethod
    def _check_field_mapping(cls, v: list[FieldMappingItemDTO]) -> list[FieldMappingItemDTO]:
        return _validate_unique_field_mappings(v)

    @model_validator(mode="after")
    def _validate_flow_rules(self) -> IntegrationFlowCreateDTO:
        resolved_source = FlowSourceType(str(self.source_type))
        self.source_type = resolved_source
        self.write_mode = WriteMode(str(self.write_mode))
        self.dedup_policy = DedupPolicy(str(self.dedup_policy))
        self.range_mode = RangeMode(str(self.range_mode))
        resolved_post = PostActionType(str(self.post_action_type))
        self.post_action_type = resolved_post

        if resolved_source == FlowSourceType.REST_API:
            if self.api_connector_id is None:
                raise ValueError("Luồng nguồn REST_API bắt buộc chọn api_connector_id.")
            if isinstance(self.source_config, dict):
                self.source_config = RestApiSourceConfigDTO.model_validate(self.source_config)

        if self.cron_expr is not None:
            clean_cron = self.cron_expr.strip()
            self.cron_expr = parse_cron(clean_cron).expr if clean_cron else None

        if self.schedule_enabled and not self.cron_expr:
            raise ValueError("Khi bật lịch chạy tự động (schedule_enabled=True), bắt buộc nhập cron_expr hợp lệ.")

        if resolved_post == PostActionType.NONE:
            self.post_action_config = None
        else:
            if self.post_action_config is None:
                raise ValueError(f"Hành động sau nạp '{resolved_post}' yêu cầu cấu hình post_action_config.")
            self.post_action_config.validate_for_action(resolved_post)

        return self


class IntegrationFlowUpdateDTO(BaseModel):
    """DTO cập nhật Luồng tích hợp (các trường None = giữ nguyên)."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    source_type: FlowSourceTypeInput | None = None
    api_connector_id: int | None = Field(default=None, gt=0)
    source_config: RestApiSourceConfigDTO | dict[str, Any] | None = None
    target_dataset_id: int | None = Field(default=None, gt=0)
    write_mode: WriteModeInput | None = None
    dedup_policy: DedupPolicyInput | None = None
    range_mode: RangeModeInput | None = None
    field_mapping: list[FieldMappingItemDTO] | None = None
    schedule_enabled: bool | None = None
    cron_expr: str | None = Field(default=None, max_length=100)
    post_action_type: PostActionTypeInput | None = None
    post_action_config: PostActionConfigDTO | None = None
    is_active: bool | None = None
    row_version: int | None = Field(default=None, ge=1)
    expected_row_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str | None) -> str | None:
        return _validate_non_empty_name(v) if v is not None else None

    @field_validator("field_mapping")
    @classmethod
    def _check_field_mapping(cls, v: list[FieldMappingItemDTO] | None) -> list[FieldMappingItemDTO] | None:
        return _validate_unique_field_mappings(v) if v is not None else None

    @model_validator(mode="after")
    def _validate_partial_flow_rules(self) -> IntegrationFlowUpdateDTO:
        ver = self.expected_row_version if self.expected_row_version is not None else self.row_version
        self.expected_row_version = ver
        self.row_version = ver
        if self.source_type is not None:
            self.source_type = FlowSourceType(str(self.source_type))
            if self.source_type == FlowSourceType.REST_API and isinstance(self.source_config, dict):
                self.source_config = RestApiSourceConfigDTO.model_validate(self.source_config)

        if self.write_mode is not None:
            self.write_mode = WriteMode(str(self.write_mode))
        if self.dedup_policy is not None:
            self.dedup_policy = DedupPolicy(str(self.dedup_policy))
        if self.range_mode is not None:
            self.range_mode = RangeMode(str(self.range_mode))

        if self.cron_expr is not None:
            clean_cron = self.cron_expr.strip()
            if clean_cron:
                self.cron_expr = parse_cron(clean_cron).expr
            elif self.schedule_enabled is True:
                raise ValueError("Không thể bật schedule_enabled=True với cron_expr rỗng.")
            else:
                self.cron_expr = None

        if self.post_action_type is not None:
            resolved_post = PostActionType(str(self.post_action_type))
            self.post_action_type = resolved_post
            if resolved_post == PostActionType.NONE:
                self.post_action_config = None
            elif self.post_action_config is not None:
                self.post_action_config.validate_for_action(resolved_post)

        return self


class IntegrationFlowResponse(BaseModel):
    """Thông tin Luồng tích hợp trả về UI/service."""

    model_config = ConfigDict(extra="forbid")

    id: int
    code: str
    name: str
    description: str | None = None
    source_type: FlowSourceTypeInput
    api_connector_id: int | None = None
    source_config: RestApiSourceConfigDTO | dict[str, Any] = Field(default_factory=dict)
    target_dataset_id: int
    write_mode: WriteModeInput
    dedup_policy: DedupPolicyInput = DedupPolicy.LAST_WINS
    range_mode: RangeModeInput = RangeMode.PAYLOAD_MIN_MAX
    field_mapping: list[FieldMappingItemDTO] = Field(default_factory=list)
    schedule_enabled: bool = False
    cron_expr: str | None = None
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    post_action_type: PostActionTypeInput = PostActionType.NONE
    post_action_config: PostActionConfigDTO | None = None
    is_active: bool = True
    created_by: str
    created_at: datetime
    updated_by: str | None = None
    updated_at: datetime | None = None
    row_version: int = 1

    @model_validator(mode="after")
    def _normalize_enum_fields(self) -> IntegrationFlowResponse:
        self.source_type = FlowSourceType(str(self.source_type))
        self.write_mode = WriteMode(str(self.write_mode))
        self.dedup_policy = DedupPolicy(str(self.dedup_policy))
        self.range_mode = RangeMode(str(self.range_mode))
        self.post_action_type = PostActionType(str(self.post_action_type))
        return self
