"""Pydantic v2 DTOs cho Động cơ Inbound Data API Cấu hình hóa (Task 1015)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.dataset import (
    DedupPolicy,
    dataset_table_name,
    validate_dataset_col_name,
    validate_dataset_table_name,
)

API_CODE_REGEX = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
HOOK_CODE_REGEX = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
OAUTH_CLIENT_ID_REGEX = re.compile(r"^[A-Za-z0-9._-]{3,120}$")
ALLOWED_HTTP_METHODS = frozenset({"POST", "PUT", "DELETE"})
MAX_INBOUND_PAYLOAD_BYTES = 50 * 1024 * 1024  # 50 MB
VALID_CONDITION_OPS = frozenset({"eq", "neq", "in", "empty", "not_empty", "gt", "gte", "lt", "lte"})
VALID_COMPARE_OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte"})
ActionLiteral = Literal["INSERT", "UPDATE", "UPSERT", "DELETE"]
ALLOWED_ACTIONS = frozenset({"INSERT", "UPDATE", "UPSERT", "DELETE"})
ALLOWED_SYSTEM_VARS = frozenset(
    {
        "$now_vn",
        "$now_utc",
        "$today_vn",
        "$uuid4",
        "$ulid",
        "$api_code",
        "$idempotency_key",
        "$batch_id",
        "$http_method",
    }
)


def _normalize_apply_on_actions(v: Any) -> list[ActionLiteral] | None:
    """Chuẩn hóa danh sách hành động áp dụng rule (None/rỗng = áp dụng cho mọi hành động)."""
    if v is None:
        return None
    if isinstance(v, str):
        raw_items = [part.strip().upper() for part in v.split(",") if part.strip()]
    elif isinstance(v, (list, tuple, set)):
        raw_items = [str(item).strip().upper() for item in v if item is not None and str(item).strip()]
    else:
        raise ValueError("apply_on_actions phải là danh sách hành động hợp lệ (INSERT/UPDATE/UPSERT/DELETE)")
    if not raw_items:
        return None
    invalid = [a for a in raw_items if a not in ALLOWED_ACTIONS]
    if invalid:
        raise ValueError(f"Hành động không hợp lệ trong apply_on_actions: {invalid}")
    deduped = list(dict.fromkeys(raw_items))
    return cast(list[ActionLiteral], deduped)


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

    rule_id: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=120)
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
    when: dict[str, Any] | None = None
    apply_on_actions: list[ActionLiteral] | None = None
    message: str | None = Field(default=None, max_length=300)

    @field_validator("when")
    @classmethod
    def _validate_when(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            _validate_condition_node(v, 0)
        return v

    @field_validator("apply_on_actions", mode="before")
    @classmethod
    def _validate_apply_on_actions(cls, v: Any) -> list[ActionLiteral] | None:
        return _normalize_apply_on_actions(v)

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
    apply_on_actions: list[ActionLiteral] | None = None
    message: str | None = Field(default=None, max_length=300)

    @field_validator("when")
    @classmethod
    def _check_when(cls, v: dict[str, Any]) -> dict[str, Any]:
        _validate_condition_node(v, 0)
        return v

    @field_validator("apply_on_actions", mode="before")
    @classmethod
    def _validate_apply_on_actions(cls, v: Any) -> list[ActionLiteral] | None:
        return _normalize_apply_on_actions(v)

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
    apply_on_actions: list[ActionLiteral] | None = None
    message: str | None = Field(default=None, max_length=300)

    @field_validator("apply_on_actions", mode="before")
    @classmethod
    def _validate_apply_on_actions(cls, v: Any) -> list[ActionLiteral] | None:
        return _normalize_apply_on_actions(v)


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
    apply_on_actions: list[ActionLiteral] | None = None
    message: str | None = Field(default=None, max_length=300)

    @field_validator("apply_on_actions", mode="before")
    @classmethod
    def _validate_apply_on_actions(cls, v: Any) -> list[ActionLiteral] | None:
        return _normalize_apply_on_actions(v)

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
# Action Mode, Field Mapping (6 nguồn an toàn), Post-Action & Target DTOs
# ---------------------------------------------------------------------------


class MappingSourceType(StrEnum):
    PAYLOAD = "PAYLOAD"
    CONSTANT = "CONSTANT"
    SYSTEM = "SYSTEM"
    EXPR = "EXPR"
    LOOKUP_DERIVE = "LOOKUP_DERIVE"
    AUTO_KEY = "AUTO_KEY"
    PARENT_REF = "PARENT_REF"


class WriteOnPolicy(StrEnum):
    ALWAYS = "ALWAYS"
    INSERT_ONLY = "INSERT_ONLY"
    UPDATE_ONLY = "UPDATE_ONLY"
    IGNORE = "IGNORE"


class MissingPolicy(StrEnum):
    KEEP_OLD = "KEEP_OLD"
    SET_NULL = "SET_NULL"
    USE_DEFAULT = "USE_DEFAULT"


class AutoKeyKind(StrEnum):
    UUIDV7 = "UUIDV7"
    ULID = "ULID"
    DB_IDENTITY = "DB_IDENTITY"


class LookupDeriveConfig(BaseModel):
    """Cấu hình tra cứu bổ sung theo lô (<= 500) từ RECON_LOOKUP_CODE hoặc RECON_DS_*."""

    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["LOOKUP_CODE", "DATASET"] = "LOOKUP_CODE"
    source_field: str = Field(min_length=1, max_length=200)
    lookup_type: str | None = Field(default=None, max_length=50)
    match_by: Literal["CODE", "LABEL"] = "CODE"
    return_field: Literal["LABEL", "CODE", "DESCRIPTION", "EXTRA_JSON"] = "LABEL"
    dataset_code: str | None = Field(default=None, max_length=30)
    key_col: str | None = Field(default=None, max_length=30)
    return_col: str | None = Field(default=None, max_length=30)
    exclude_deleted: bool = True
    default: Any = None

    @model_validator(mode="after")
    def _validate_by_kind(self) -> LookupDeriveConfig:
        if self.source_kind == "LOOKUP_CODE":
            lt = (self.lookup_type or "").strip().upper()
            if not lt:
                raise ValueError("LOOKUP_DERIVE kiểu LOOKUP_CODE bắt buộc khai báo lookup_type")
            self.lookup_type = lt
        else:
            ds_raw = (self.dataset_code or "").strip().upper()
            if not ds_raw:
                raise ValueError("LOOKUP_DERIVE kiểu DATASET bắt buộc khai báo dataset_code")
            if ds_raw.startswith("RECON_DS_"):
                validate_dataset_table_name(ds_raw)
                self.dataset_code = ds_raw[len("RECON_DS_") :]
            elif ds_raw.startswith("RECON_"):
                raise ValueError("Chỉ cho phép tra cứu bảng Dataset (RECON_DS_*), không cho phép bảng hệ thống")
            else:
                dataset_table_name(ds_raw)
                self.dataset_code = ds_raw
            if not self.key_col or not self.key_col.strip():
                raise ValueError("LOOKUP_DERIVE kiểu DATASET bắt buộc khai báo key_col")
            if not self.return_col or not self.return_col.strip():
                raise ValueError("LOOKUP_DERIVE kiểu DATASET bắt buộc khai báo return_col")
            self.key_col = validate_dataset_col_name(self.key_col)
            self.return_col = validate_dataset_col_name(self.return_col)
        return self

    @property
    def target_table_name(self) -> str:
        if not self.dataset_code:
            raise ValueError("dataset_code chưa được khai báo")
        return dataset_table_name(self.dataset_code)


class FieldMappingSpec(BaseModel):
    """Đặc tả ánh xạ chuẩn hóa cho 1 cột DB (hỗ trợ 6 nguồn an toàn, write_on & missing_policy)."""

    model_config = ConfigDict(extra="forbid")

    source: MappingSourceType = MappingSourceType.PAYLOAD
    path: str | None = Field(default=None, max_length=200)
    norm: list[str | dict[str, Any]] = Field(default_factory=list)
    default: Any = None
    missing_policy: MissingPolicy | None = None
    value: Any = None
    system_var: str | None = Field(default=None, max_length=60)
    expr: str | None = Field(default=None, max_length=500)
    lookup_derive: LookupDeriveConfig | None = None
    auto_key_kind: AutoKeyKind | None = None
    parent_ref: str | None = Field(default=None, max_length=160)
    write_on: WriteOnPolicy = WriteOnPolicy.ALWAYS

    @model_validator(mode="after")
    def _validate_by_source(self) -> FieldMappingSpec:
        if self.source == MappingSourceType.PAYLOAD:
            p = (self.path or "").strip()
            if not p:
                raise ValueError("Nguồn PAYLOAD bắt buộc khai báo path")
            self.path = p
        elif self.source == MappingSourceType.SYSTEM:
            sv = (self.system_var or "").strip()
            if sv not in ALLOWED_SYSTEM_VARS:
                raise ValueError(
                    f"Biến hệ thống không hợp lệ: {sv!r}. Chỉ hỗ trợ {sorted(ALLOWED_SYSTEM_VARS)}"
                )
            self.system_var = sv
        elif self.source == MappingSourceType.EXPR:
            ex = (self.expr or "").strip()
            if not ex:
                raise ValueError("Nguồn EXPR bắt buộc khai báo biểu thức expr")
            self.expr = ex
        elif self.source == MappingSourceType.LOOKUP_DERIVE:
            if self.lookup_derive is None:
                raise ValueError("Nguồn LOOKUP_DERIVE bắt buộc khai báo lookup_derive")
        elif self.source == MappingSourceType.AUTO_KEY:
            if self.auto_key_kind is None:
                raise ValueError("Nguồn AUTO_KEY bắt buộc khai báo auto_key_kind (UUIDV7/ULID/DB_IDENTITY)")
        elif self.source == MappingSourceType.PARENT_REF:
            pr = (self.parent_ref or "").strip()
            if not pr.startswith("$parent."):
                raise ValueError("Nguồn PARENT_REF phải có dạng '$parent.__ID' hoặc '$parent.<COL>'")
            suffix = pr[len("$parent.") :].strip()
            if not suffix:
                raise ValueError("Nguồn PARENT_REF thiếu tên cột tham chiếu sau '$parent.'")
            if suffix.upper() == "__ID":
                self.parent_ref = "$parent.__ID"
            else:
                self.parent_ref = f"$parent.{validate_dataset_col_name(suffix)}"
        return self


def parse_field_mapping_spec(raw: Any) -> FieldMappingSpec:
    """Chuẩn hóa định nghĩa ánh xạ cột (tương thích ngược dạng chuỗi & dict cũ của Task 1015/1016)."""
    if isinstance(raw, FieldMappingSpec):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            raise ValueError("Đường dẫn ánh xạ không được rỗng")
        if s.startswith("$parent."):
            return FieldMappingSpec(source=MappingSourceType.PARENT_REF, parent_ref=s)
        if s in ALLOWED_SYSTEM_VARS:
            return FieldMappingSpec(source=MappingSourceType.SYSTEM, system_var=s)
        return FieldMappingSpec(source=MappingSourceType.PAYLOAD, path=s)
    if isinstance(raw, Mapping):
        if "source" in raw:
            return FieldMappingSpec.model_validate(dict(raw))
        # Tương thích ngược dạng dict cũ: {"path"|"source_path": ..., "default": ..., "norm"|"norm_rules": ...}
        path_val = raw.get("path") if raw.get("path") is not None else raw.get("source_path")
        norm_val = raw.get("norm") if raw.get("norm") is not None else raw.get("norm_rules")
        legacy_payload: dict[str, Any] = {
            "source": MappingSourceType.PAYLOAD,
            "path": str(path_val).strip() if path_val is not None else "",
            "default": raw.get("default"),
            "norm": list(norm_val) if isinstance(norm_val, list) else [],
        }
        if raw.get("write_on") is not None:
            legacy_payload["write_on"] = raw["write_on"]
        if raw.get("missing_policy") is not None:
            legacy_payload["missing_policy"] = raw["missing_policy"]
        return FieldMappingSpec.model_validate(legacy_payload)
    raise ValueError(f"Định dạng ánh xạ cột không hợp lệ: {type(raw).__name__}")


def _validate_optional_hook_code(v: str | None) -> str | None:
    if v is None:
        return None
    s = v.strip().upper()
    if not s:
        return None
    if not HOOK_CODE_REGEX.match(s):
        raise ValueError("Mã hook phải bắt đầu bằng chữ cái và chỉ gồm A-Z, 0-9, _ (2..64 ký tự)")
    return s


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


RESPONSE_TEMPLATE_METHODS = frozenset({"*", "POST", "PUT", "PATCH", "DELETE"})
RESPONSE_TEMPLATE_OUTCOMES = frozenset(
    {"SUCCESS", "ASYNC_ACCEPTED", "VALIDATION_FAILED", "CONFLICT", "DUPLICATE"}
)
RESPONSE_HEADER_NAME_REGEX = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,63}$")
FORBIDDEN_RESPONSE_HEADERS = frozenset(
    {
        "access-control-allow-credentials",
        "access-control-allow-headers",
        "access-control-allow-methods",
        "access-control-allow-origin",
        "access-control-expose-headers",
        "authorization",
        "cache-control",
        "connection",
        "content-length",
        "content-security-policy",
        "content-type",
        "host",
        "keep-alive",
        "location",
        "pragma",
        "proxy-authenticate",
        "refresh",
        "set-cookie",
        "strict-transport-security",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "www-authenticate",
        "x-content-type-options",
        "x-frame-options",
    }
)
_RESPONSE_TEMPLATE_MAX_DEPTH = 10
_RESPONSE_TEMPLATE_MAX_NODES = 200


def _validate_template_tree(node: Any, *, depth: int = 0, counter: list[int] | None = None) -> None:
    if counter is None:
        counter = [0]
    if depth > _RESPONSE_TEMPLATE_MAX_DEPTH:
        raise ValueError(f"Mẫu body_template lồng sâu vượt quá {_RESPONSE_TEMPLATE_MAX_DEPTH} cấp.")
    counter[0] += 1
    if counter[0] > _RESPONSE_TEMPLATE_MAX_NODES:
        raise ValueError(f"Mẫu body_template vượt quá {_RESPONSE_TEMPLATE_MAX_NODES} phần tử.")
    if isinstance(node, dict):
        for k, v in node.items():
            if not isinstance(k, str):
                raise ValueError("Khóa JSON trong body_template phải là chuỗi.")
            _validate_template_tree(v, depth=depth + 1, counter=counter)
    elif isinstance(node, list):
        for item in node:
            _validate_template_tree(item, depth=depth + 1, counter=counter)
    elif node is not None and not isinstance(node, (str, int, float, bool)):
        raise ValueError(f"Kiểu giá trị không hợp lệ trong body_template: {type(node).__name__}")


def normalize_response_template_key(raw_key: str) -> str:
    cleaned = str(raw_key or "").strip().upper()
    if ":" not in cleaned:
        raise ValueError(f"Khóa response_templates phải có dạng 'METHOD:OUTCOME' (vd 'POST:SUCCESS'), nhận: {raw_key!r}")
    method_part, outcome_part = cleaned.split(":", 1)
    method_part = method_part.strip()
    outcome_part = outcome_part.strip()
    if method_part not in RESPONSE_TEMPLATE_METHODS:
        raise ValueError(f"Phương thức '{method_part}' không hợp lệ trong response_templates (chỉ hỗ trợ *, POST, PUT, PATCH, DELETE).")
    if outcome_part not in RESPONSE_TEMPLATE_OUTCOMES:
        raise ValueError(
            f"Trạng thái '{outcome_part}' không hợp lệ trong response_templates "
            f"(chỉ hỗ trợ {', '.join(sorted(RESPONSE_TEMPLATE_OUTCOMES))})."
        )
    return f"{method_part}:{outcome_part}"


class ResponseTemplateSpec(BaseModel):
    """Cấu hình tùy biến phản hồi HTTP theo (Method × Outcome) của từng Inbound API."""

    model_config = ConfigDict(extra="forbid")

    http_status: int | None = Field(default=None, ge=200, le=599)
    headers: dict[str, str] = Field(default_factory=dict)
    body_template: dict[str, Any] | list[Any] | None = None

    @field_validator("headers")
    @classmethod
    def _validate_headers(cls, hdrs: dict[str, str]) -> dict[str, str]:
        if len(hdrs) > 20:
            raise ValueError("Tối đa 20 HTTP response header tùy biến cho mỗi mẫu phản hồi.")
        out: dict[str, str] = {}
        for k, v in hdrs.items():
            hk = str(k).strip()
            hv = str(v)
            if not RESPONSE_HEADER_NAME_REGEX.match(hk):
                raise ValueError(f"Tên response header không hợp lệ: {hk!r}")
            if hk.lower() in FORBIDDEN_RESPONSE_HEADERS:
                raise ValueError(f"Không được ghi đè header hệ thống '{hk}'.")
            if "\r" in hv or "\n" in hv or "\x00" in hv:
                raise ValueError(f"Giá trị header '{hk}' chứa ký tự xuống dòng không hợp lệ.")
            if len(hv) > 512:
                raise ValueError(f"Giá trị header '{hk}' vượt quá 512 ký tự.")
            out[hk] = hv
        return out

    @field_validator("body_template")
    @classmethod
    def _validate_body_template(cls, val: dict[str, Any] | list[Any] | None) -> dict[str, Any] | list[Any] | None:
        if val is not None:
            _validate_template_tree(val)
        return val


class PostActionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emit_outbound_event: bool = True
    event_type: str = Field(default="INBOUND_API_APPLIED", max_length=60)
    pre_write_hook_code: str | None = Field(default=None, max_length=64)
    post_write_hook_code: str | None = Field(default=None, max_length=64)
    target_hooks: dict[str, str] = Field(default_factory=dict)
    response_templates: dict[str, ResponseTemplateSpec] = Field(default_factory=dict)

    @field_validator("pre_write_hook_code", "post_write_hook_code")
    @classmethod
    def _validate_hook_code(cls, v: str | None) -> str | None:
        return _validate_optional_hook_code(v)

    @field_validator("target_hooks")
    @classmethod
    def _validate_target_hooks(cls, hooks: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for step_k, hook_v in hooks.items():
            step_str = str(step_k).strip()
            if not step_str.isdigit() or int(step_str) < 1:
                raise ValueError(f"Khóa step_order trong target_hooks không hợp lệ: {step_k!r}")
            norm_hook = _validate_optional_hook_code(hook_v)
            if norm_hook is not None:
                out[step_str] = norm_hook
        return out

    @field_validator("response_templates")
    @classmethod
    def _validate_response_templates(cls, raw_map: dict[str, ResponseTemplateSpec]) -> dict[str, ResponseTemplateSpec]:
        if len(raw_map) > 30:
            raise ValueError("Tối đa 30 mẫu phản hồi (response_templates) trên mỗi Inbound API.")
        out: dict[str, ResponseTemplateSpec] = {}
        for k, spec in raw_map.items():
            norm_k = normalize_response_template_key(k)
            out[norm_k] = spec
        return out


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
            col_name = validate_dataset_col_name(k)
            parse_field_mapping_spec(v)
            out[col_name] = v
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
    would_conflict: int = 0
    conflicts: list[str] = Field(default_factory=list)
    row_notes: list[dict[str, Any]] = Field(default_factory=list)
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
    total_would_conflict: int = 0
    simulated_response: dict[str, Any] | None = None
