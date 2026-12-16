"""Pydantic v2 DTOs cho Động cơ Inbound Data API Cấu hình hóa (Task 1015)."""

from __future__ import annotations

import re
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.dataset import (
    DedupPolicy,
    dataset_table_name,
    validate_dataset_col_name,
    validate_dataset_table_name,
)

API_CODE_REGEX = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
OAUTH_CLIENT_ID_REGEX = re.compile(r"^[A-Za-z0-9._-]{3,120}$")
ALLOWED_HTTP_METHODS = frozenset({"POST", "PUT", "DELETE"})
MAX_INBOUND_PAYLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
VALID_CONDITION_OPS = frozenset({"eq", "neq", "in", "empty", "not_empty", "gt", "gte", "lt", "lte"})
VALID_COMPARE_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte"})


class ExecutionMode(StrEnum):
    SYNC = "SYNC"
    ASYNC = "ASYNC"


class AuthType(StrEnum):
    HMAC_SHA256 = "HMAC_SHA256"
    BEARER_TOKEN = "BEARER_TOKEN"
    API_KEY = "API_KEY"
    OAUTH2_CLIENT_CREDENTIALS = "OAUTH2_CLIENT_CREDENTIALS"


class DeletePolicy(StrEnum):
    SOFT_DELETE = "SOFT_DELETE"
    HARD_DELETE = "HARD_DELETE"


class WriteAction(StrEnum):
    INSERT = "INSERT"
    UPDATE = "UPDATE"
    UPSERT = "UPSERT"
    DELETE = "DELETE"
    ACTION_DRIVEN = "ACTION_DRIVEN"
    REPLACE_BY_PARENT_KEY = "REPLACE_BY_PARENT_KEY"


class InboundLogStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    PROCESSING = "PROCESSING"
    VALIDATED = "VALIDATED"
    APPLIED = "APPLIED"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    FAILED = "FAILED"
    DLQ = "DLQ"


class FieldDataType(StrEnum):
    STRING = "STRING"
    NUMBER = "NUMBER"
    DECIMAL = "DECIMAL"
    INTEGER = "INTEGER"
    DATE = "DATE"
    DATETIME = "DATETIME"
    BOOLEAN = "BOOLEAN"


# ---------------------------------------------------------------------------
# Validation Rules DSL DTOs (không eval, fail-closed)
# ---------------------------------------------------------------------------


class LookupRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lookup_type: str = Field(min_length=1, max_length=50)
    message: str | None = Field(default=None, max_length=300)

    @field_validator("lookup_type")
    @classmethod
    def _norm_lookup_type(cls, v: str) -> str:
        s = v.strip().upper()
        if not s:
            raise ValueError("lookup_type không được rỗng")
        return s


class FieldValidationRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=160)
    records_path: str | None = Field(
        default=None,
        max_length=200,
        description="Bỏ trống = áp cho bản ghi gốc; ví dụ '$.lines[*]' cho mảng con",
    )
    required: bool = False
    data_type: FieldDataType | None = None
    min_value: Decimal | None = None
    max_value: Decimal | None = None
    min_length: int | None = Field(default=None, ge=0)
    max_length: int | None = Field(default=None, ge=0)
    regex: str | None = Field(default=None, max_length=300)
    enum: list[str] | None = None
    date_format: str | None = Field(default=None, max_length=60)
    lookup: LookupRule | None = None
    message: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _check_bounds(self) -> FieldValidationRule:
        if self.min_value is not None and self.max_value is not None and self.min_value > self.max_value:
            raise ValueError("min_value không được lớn hơn max_value")
        if self.min_length is not None and self.max_length is not None and self.min_length > self.max_length:
            raise ValueError("min_length không được lớn hơn max_length")
        if self.regex is not None:
            try:
                re.compile(self.regex)
            except re.error as exc:
                raise ValueError(f"Biểu thức regex không hợp lệ: {exc}") from exc
        return self


def _validate_condition_node(node: dict[str, Any], depth: int = 0) -> None:
    if depth > 10:
        raise ValueError("Điều kiện 'when' lồng sâu quá 10 cấp")
    if not isinstance(node, dict) or not node:
        raise ValueError("Điều kiện 'when' phải là object JSON không rỗng")
    if "and" in node or "or" in node:
        if len(node) != 1:
            raise ValueError("Nút logic 'and'/'or' chỉ được chứa duy nhất 1 khóa")
        key = "and" if "and" in node else "or"
        children = node[key]
        if not isinstance(children, list) or not children:
            raise ValueError(f"'{key}' phải là danh sách điều kiện không rỗng")
        for child in children:
            _validate_condition_node(child, depth + 1)
        return
    field = node.get("field")
    op = node.get("op")
    if not isinstance(field, str) or not field.strip():
        raise ValueError("Điều kiện lá phải có 'field' hợp lệ")
    if op not in VALID_CONDITION_OPS:
        raise ValueError(f"Toán tử điều kiện không hỗ trợ: {op!r}")
    extra_keys = set(node.keys()) - {"field", "op", "value"}
    if extra_keys:
        raise ValueError(f"Khóa không hợp lệ trong điều kiện 'when': {sorted(extra_keys)}")


class ConditionalRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    records_path: str | None = Field(default=None, max_length=200)
    when: dict[str, Any]
    then_required: list[str] = Field(default_factory=list)
    then_rules: list[FieldValidationRule] = Field(default_factory=list)
    message: str | None = Field(default=None, max_length=300)

    @field_validator("when")
    @classmethod
    def _check_when(cls, v: dict[str, Any]) -> dict[str, Any]:
        _validate_condition_node(v, 0)
        return v

    @model_validator(mode="after")
    def _check_then_present(self) -> ConditionalRule:
        if not self.then_required and not self.then_rules:
            raise ValueError("ConditionalRule phải khai báo ít nhất then_required hoặc then_rules")
        return self


class CrossFieldRule(BaseModel):
    """So sánh 2 trường cùng bản ghi hoặc đối chiếu trường với tổng dòng con (Decimal)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    records_path: str | None = Field(default=None, max_length=200)
    left: str = Field(min_length=1, max_length=200)
    op: Literal["eq", "neq", "gt", "gte", "lt", "lte"]
    right: str = Field(
        min_length=1,
        max_length=300,
        description="Tên trường, biểu thức số học whitelist hoặc sum(lines.qty * lines.unit_price)",
    )
    tolerance: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    compare_as: Literal["AUTO", "DECIMAL", "DATE", "DATETIME", "STRING"] = "AUTO"
    skip_if_null: bool = True
    message: str | None = Field(default=None, max_length=300)


class ReferentialCheckRule(BaseModel):
    """Kiểm tra tồn tại khóa cha trong một bảng Dataset RECON_DS_*."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=160)
    records_path: str | None = Field(default=None, max_length=200)
    dataset_code: str = Field(min_length=1, max_length=30)
    key_col: str = Field(min_length=1, max_length=30)
    exclude_deleted: bool = True
    skip_if_null: bool = True
    when: dict[str, Any] | None = None
    message: str | None = Field(default=None, max_length=300)

    @field_validator("dataset_code")
    @classmethod
    def _validate_dataset_code(cls, v: str) -> str:
        s = v.strip().upper()
        if s.startswith("RECON_DS_"):
            validate_dataset_table_name(s)
            return s[len("RECON_DS_") :]
        if s.startswith("RECON_"):
            raise ValueError("Chỉ cho phép đối chiếu bảng Dataset (RECON_DS_*), không cho phép bảng hệ thống")
        # Validate via dataset_table_name -> ensures RECON_DS_<CODE>
        dataset_table_name(s)
        return s

    @field_validator("key_col")
    @classmethod
    def _validate_key_col(cls, v: str) -> str:
        return validate_dataset_col_name(v)

    @field_validator("when")
    @classmethod
    def _validate_when(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            _validate_condition_node(v, 0)
        return v

    @property
    def target_table_name(self) -> str:
        return dataset_table_name(self.dataset_code)


class PayloadValidationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    records_path: str = Field(default="$", max_length=200)
    fields: list[FieldValidationRule] = Field(default_factory=list)
    conditional: list[ConditionalRule] = Field(default_factory=list)
    cross_field: list[CrossFieldRule] = Field(default_factory=list)
    referential: list[ReferentialCheckRule] = Field(default_factory=list)


class PayloadValidationError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    row_index: int
    field: str
    rule_code: str
    message: str


# ---------------------------------------------------------------------------
# Action Mode, Post-Action & Target Mapping DTOs
# ---------------------------------------------------------------------------


ActionLiteral = Literal["INSERT", "UPDATE", "UPSERT", "DELETE"]


def _default_method_map() -> dict[str, ActionLiteral]:
    return {
        "POST": "UPSERT",
        "PUT": "UPDATE",
        "DELETE": "DELETE",
    }


def _default_value_map() -> dict[str, ActionLiteral]:
    return {
        "INSERT": "INSERT",
        "CREATE": "INSERT",
        "I": "INSERT",
        "UPDATE": "UPDATE",
        "MODIFY": "UPDATE",
        "U": "UPDATE",
        "UPSERT": "UPSERT",
        "MERGE": "UPSERT",
        "DELETE": "DELETE",
        "REMOVE": "DELETE",
        "CANCEL": "DELETE",
        "D": "DELETE",
    }


class ActionModeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["PAYLOAD_FIELD", "HTTP_METHOD", "FIXED"] = "PAYLOAD_FIELD"
    action_field: str = Field(default="action", max_length=120)
    method_map: dict[str, ActionLiteral] = Field(default_factory=_default_method_map)
    default_action: ActionLiteral = "UPSERT"
    value_map: dict[str, ActionLiteral] = Field(default_factory=_default_value_map)


class PostActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emit_outbound_event: bool = True
    event_type: str = Field(default="INBOUND_API_APPLIED", max_length=60)


class InboundApiTargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_order: int = Field(ge=1, le=100)
    target_name: str = Field(min_length=1, max_length=120)
    target_dataset_id: int = Field(ge=1)
    records_path: str = Field(default="$", min_length=1, max_length=200)
    parent_key_inherit: dict[str, str] = Field(
        default_factory=dict,
        description="Ánh xạ {TARGET_CHILD_COL: parent_source_field_or_mapped_col}",
    )
    write_action_default: WriteAction = WriteAction.UPSERT
    delete_policy_override: DeletePolicy | None = None
    business_key_cols: list[str] = Field(default_factory=list)
    parent_key_cols: list[str] = Field(default_factory=list)
    field_mapping: dict[str, Any] = Field(min_length=1)
    event_version_source: str | None = Field(default=None, max_length=120)
    dedup_policy: DedupPolicy = DedupPolicy.LAST_WINS
    is_enabled: bool = True

    @field_validator("business_key_cols", "parent_key_cols")
    @classmethod
    def _validate_col_list(cls, cols: list[str]) -> list[str]:
        return [validate_dataset_col_name(c) for c in cols]

    @field_validator("parent_key_inherit")
    @classmethod
    def _validate_inherit_keys(cls, mapping: dict[str, str]) -> dict[str, str]:
        return {validate_dataset_col_name(k): str(v).strip() for k, v in mapping.items()}

    @field_validator("field_mapping")
    @classmethod
    def _validate_field_mapping(cls, mapping: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in mapping.items():
            out[validate_dataset_col_name(k)] = v
        return out

    @model_validator(mode="after")
    def _validate_required_keys_by_action(self) -> InboundApiTargetIn:
        if self.write_action_default in (
            WriteAction.UPDATE,
            WriteAction.DELETE,
            WriteAction.UPSERT,
            WriteAction.ACTION_DRIVEN,
        ):
            if not self.business_key_cols:
                raise ValueError(
                    f"Chế độ {self.write_action_default.value} bắt buộc khai báo business_key_cols"
                )
        if self.write_action_default == WriteAction.REPLACE_BY_PARENT_KEY:
            if not self.parent_key_cols:
                raise ValueError("Chế độ REPLACE_BY_PARENT_KEY bắt buộc khai báo parent_key_cols")
        return self


# ---------------------------------------------------------------------------
# Inbound API Config CRUD DTOs
# ---------------------------------------------------------------------------


def _normalize_methods(methods: list[str] | str) -> list[str]:
    if isinstance(methods, str):
        raw = [m.strip().upper() for m in methods.split(",") if m.strip()]
    else:
        raw = [m.strip().upper() for m in methods if m and m.strip()]
    if not raw:
        raise ValueError("Phải cho phép ít nhất 1 HTTP method (POST/PUT/DELETE)")
    invalid = [m for m in raw if m not in ALLOWED_HTTP_METHODS]
    if invalid:
        raise ValueError(f"HTTP method không hợp lệ: {invalid}. Chỉ hỗ trợ POST, PUT, DELETE")
    return list(dict.fromkeys(raw))


class InboundApiCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    execution_mode: ExecutionMode = ExecutionMode.SYNC
    allowed_methods: list[str] = Field(default_factory=lambda: ["POST", "PUT", "DELETE"])
    auth_type: AuthType = AuthType.HMAC_SHA256
    plain_secret: str | None = Field(default=None, min_length=8, max_length=512)
    signature_header: str = Field(default="X-ReconHub-Signature", min_length=1, max_length=80)
    timestamp_header: str = Field(default="X-ReconHub-Timestamp", min_length=1, max_length=80)
    api_key_header: str = Field(default="X-API-Key", min_length=1, max_length=80)
    oauth_client_id: str | None = Field(default=None, max_length=120)
    oauth_token_ttl_sec: int = Field(default=3600, ge=60, le=86400)
    oauth_scope: str | None = Field(default=None, max_length=200)
    max_payload_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=MAX_INBOUND_PAYLOAD_BYTES)
    action_mode_config: ActionModeConfig = Field(default_factory=ActionModeConfig)
    delete_policy: DeletePolicy = DeletePolicy.SOFT_DELETE
    event_version_col: str | None = Field(default=None, max_length=64)
    validation_rules: PayloadValidationConfig | None = None
    async_validate_on_ingest: bool = True
    post_action_config: PostActionConfig | None = None
    max_retries: int = Field(default=3, ge=0, le=20)
    retention_warn_days: int = Field(default=30, ge=1, le=3650)
    targets: list[InboundApiTargetIn] = Field(default_factory=list)

    @field_validator("code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        s = v.strip().upper()
        if not API_CODE_REGEX.match(s):
            raise ValueError("Mã API phải bắt đầu bằng chữ cái và chỉ gồm A-Z, 0-9, _ (2..64 ký tự)")
        return s

    @field_validator("allowed_methods", mode="before")
    @classmethod
    def _validate_methods(cls, v: Any) -> list[str]:
        return _normalize_methods(v)

    @model_validator(mode="after")
    def _check_oauth_and_targets(self) -> InboundApiCreate:
        if self.auth_type == AuthType.OAUTH2_CLIENT_CREDENTIALS:
            cid = (self.oauth_client_id or "").strip()
            if not cid or not OAUTH_CLIENT_ID_REGEX.match(cid):
                raise ValueError(
                    "OAUTH2_CLIENT_CREDENTIALS bắt buộc khai báo oauth_client_id hợp lệ (3..120 ký tự A-Za-z0-9._-)"
                )
            self.oauth_client_id = cid
        orders = [t.step_order for t in self.targets]
        if len(orders) != len(set(orders)):
            raise ValueError("STEP_ORDER giữa các Target không được trùng nhau")
        return self


class InboundApiUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    execution_mode: ExecutionMode | None = None
    allowed_methods: list[str] | None = None
    auth_type: AuthType | None = None
    signature_header: str | None = Field(default=None, min_length=1, max_length=80)
    timestamp_header: str | None = Field(default=None, min_length=1, max_length=80)
    api_key_header: str | None = Field(default=None, min_length=1, max_length=80)
    oauth_client_id: str | None = Field(default=None, max_length=120)
    oauth_token_ttl_sec: int | None = Field(default=None, ge=60, le=86400)
    oauth_scope: str | None = Field(default=None, max_length=200)
    max_payload_bytes: int | None = Field(default=None, ge=1024, le=MAX_INBOUND_PAYLOAD_BYTES)
    action_mode_config: ActionModeConfig | None = None
    delete_policy: DeletePolicy | None = None
    event_version_col: str | None = Field(default=None, max_length=64)
    validation_rules: PayloadValidationConfig | None = None
    async_validate_on_ingest: bool | None = None
    post_action_config: PostActionConfig | None = None
    max_retries: int | None = Field(default=None, ge=0, le=20)
    retention_warn_days: int | None = Field(default=None, ge=1, le=3650)
    targets: list[InboundApiTargetIn] | None = None
    expected_row_version: int | None = Field(default=None, ge=1)

    @field_validator("allowed_methods", mode="before")
    @classmethod
    def _validate_methods(cls, v: Any) -> list[str] | None:
        if v is None:
            return None
        return _normalize_methods(v)

    @field_validator("oauth_client_id")
    @classmethod
    def _validate_oauth_client_id(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cid = v.strip()
        if not cid:
            return ""
        if not OAUTH_CLIENT_ID_REGEX.match(cid):
            raise ValueError(
                "oauth_client_id phải gồm 3..120 ký tự A-Za-z0-9._-"
            )
        return cid

    @model_validator(mode="after")
    def _check_targets(self) -> InboundApiUpdate:
        if self.targets is not None:
            orders = [t.step_order for t in self.targets]
            if len(orders) != len(set(orders)):
                raise ValueError("STEP_ORDER giữa các Target không được trùng nhau")
        return self


class TargetDryRunPreview(BaseModel):
    step_order: int
    target_name: str
    table_name: str
    write_action: str
    rows_received: int = 0
    would_insert: int = 0
    would_update: int = 0
    would_delete: int = 0
    would_skip_stale: int = 0
    sample_rows: list[dict[str, Any]] = Field(default_factory=list)


class InboundDryRunResult(BaseModel):
    valid: bool
    validation_errors: list[PayloadValidationError] = Field(default_factory=list)
    targets: list[TargetDryRunPreview] = Field(default_factory=list)
    total_received: int = 0
    total_would_insert: int = 0
    total_would_update: int = 0
    total_would_delete: int = 0
    total_would_skip_stale: int = 0
