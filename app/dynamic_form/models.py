"""Models dữ liệu cho Dynamic Form & Form Designer (Task 115)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

DataType = Literal["TEXT", "TEXTAREA", "NUMBER", "DATE", "BOOL", "LOV", "MULTI_LOV", "CODE_SQL"]
StorageType = Literal["CORE", "EXT"]
FieldStatus = Literal["ACTIVE", "INACTIVE"]
LayoutStatus = Literal["DRAFT", "PUBLISHED", "ARCHIVED"]

VALID_DATA_TYPES: tuple[str, ...] = ("TEXT", "TEXTAREA", "NUMBER", "DATE", "BOOL", "LOV", "MULTI_LOV", "CODE_SQL")
VALID_STORAGE_TYPES: tuple[str, ...] = ("CORE", "EXT")


@dataclass
class EntityMeta:
    """Thông tin đăng ký một entity dùng Dynamic Form."""

    entity_code: str
    entity_name: str
    table_name: str
    pk_column: str
    ext_column: str = "EXT_ATTRS"
    list_title_field: str | None = None
    list_subtitle_field: str | None = None
    menu_code: str | None = None
    is_active: bool = True


@dataclass
class FieldMeta:
    """Metadata của một trường trong Dynamic Form."""

    entity_code: str
    field_code: str
    label: str
    data_type: DataType = "TEXT"
    storage: StorageType = "EXT"
    column_name: str | None = None
    help_text: str | None = None
    required: bool = False
    default_value: str | None = None
    lov_code: str | None = None
    lov_binds: dict[str, str] = field(default_factory=dict)
    format_json: dict[str, Any] = field(default_factory=dict)
    validation_json: dict[str, Any] = field(default_factory=dict)
    visible_when: dict[str, Any] | None = None
    readonly_when: dict[str, Any] | None = None
    readonly: bool = False
    immutable_on_edit: bool = False
    searchable: bool = False
    show_in_list: bool = False
    role_rules: dict[str, str] = field(default_factory=dict)
    status: FieldStatus = "ACTIVE"


@dataclass
class LayoutMeta:
    """Thông tin một phiên bản bố cục form."""

    entity_code: str
    version: int
    status: LayoutStatus
    layout_json: dict[str, Any]
    fields_json: list[dict[str, Any]] | None = None
    note: str | None = None
    published_by: str | None = None
    published_at: datetime | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


@dataclass
class SaveResult:
    """Kết quả lưu hoặc chạy thử (dry-run) của GenericSaveService."""

    ok: bool
    record_id: str | int | None = None
    errors: dict[str, str] = field(default_factory=dict)
    message: str = ""
    dry_run_payload: dict[str, Any] | None = None
