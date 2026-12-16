"""Pydantic v2 schemas & identifier guards cho phân hệ Dataset Core (Task 120)."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.template_config import NAME_REGEX

DATASET_TABLE_PREFIX = "RECON_DS_"
DATASET_CODE_REGEX = r"^[A-Z][A-Z0-9_]{0,19}$"
DATASET_TABLE_REGEX = r"^RECON_DS_[A-Z][A-Z0-9_]{0,19}$"

_DATASET_CODE_RE = re.compile(DATASET_CODE_REGEX)
_DATASET_TABLE_RE = re.compile(DATASET_TABLE_REGEX)
_COL_NAME_RE = re.compile(NAME_REGEX)

RESERVED_DATASET_COLUMNS: frozenset[str] = frozenset(
    {
        "__ID",
        "__BATCH_ID",
        "__ROW_NO",
        "__INGESTED_AT",
        "__UPDATED_AT",
        "__IS_DELETED",
        "__DELETED_AT",
        "__EVENT_VERSION",
    }
)

MAX_DATASET_COLUMNS = 100
DEFAULT_STRING_MAX_LENGTH = 500
DEFAULT_NUMBER_PRECISION = 28
DEFAULT_NUMBER_SCALE = 6


class DatasetDataType(StrEnum):
    STRING = "STRING"
    NUMBER = "NUMBER"
    DATE = "DATE"
    DATETIME = "DATETIME"


DatasetDataTypeInput = DatasetDataType | Literal["STRING", "NUMBER", "DATE", "DATETIME"]


class WriteMode(StrEnum):
    APPEND = "APPEND"
    UPSERT = "UPSERT"
    REPLACE_RANGE = "REPLACE_RANGE"
    TRUNCATE_LOAD = "TRUNCATE_LOAD"
    DELETE = "DELETE"
    ACTION_DRIVEN = "ACTION_DRIVEN"
    REPLACE_BY_PARENT_KEY = "REPLACE_BY_PARENT_KEY"


WriteModeInput = (
    WriteMode
    | Literal[
        "APPEND",
        "UPSERT",
        "REPLACE_RANGE",
        "TRUNCATE_LOAD",
        "DELETE",
        "ACTION_DRIVEN",
        "REPLACE_BY_PARENT_KEY",
    ]
)


class DedupPolicy(StrEnum):
    LAST_WINS = "LAST_WINS"
    REJECT_DUPLICATE = "REJECT_DUPLICATE"


DedupPolicyInput = DedupPolicy | Literal["LAST_WINS", "REJECT_DUPLICATE"]


def dataset_table_name(code: str) -> str:
    """Sinh tên bảng vật lý RECON_DS_<CODE> từ mã Dataset hợp lệ (tối đa 29 ký tự)."""
    if not isinstance(code, str) or not _DATASET_CODE_RE.fullmatch(code):
        raise ValueError(
            f"Mã Dataset '{code}' không hợp lệ: bắt buộc bắt đầu bằng A-Z, chỉ gồm A-Z, 0-9, '_' và tối đa 20 ký tự."
        )
    return f"{DATASET_TABLE_PREFIX}{code}"


def validate_dataset_table_name(table_name: str) -> str:
    """Xác thực tên bảng vật lý bắt buộc khớp mẫu RECON_DS_<CODE>."""
    if not isinstance(table_name, str) or not _DATASET_TABLE_RE.fullmatch(table_name):
        raise ValueError(
            f"Tên bảng Dataset '{table_name}' không hợp lệ (bắt buộc theo mẫu RECON_DS_<CODE>, tối đa 29 ký tự)."
        )
    return table_name


def validate_dataset_col_name(col_name: str) -> str:
    """Xác thực tên cột nghiệp vụ hợp lệ và không trùng cột hệ thống dự trữ."""
    if not isinstance(col_name, str) or not col_name:
        raise ValueError("Tên cột Dataset không được để trống.")
    if col_name.strip().upper() in RESERVED_DATASET_COLUMNS or col_name.startswith("__"):
        raise ValueError(
            f"Tên cột '{col_name}' trùng với cột quản trị hệ thống dự trữ ({', '.join(sorted(RESERVED_DATASET_COLUMNS))})."
        )
    if not _COL_NAME_RE.fullmatch(col_name):
        raise ValueError(
            f"Tên cột '{col_name}' không hợp lệ: bắt buộc bắt đầu bằng A-Z, chỉ gồm A-Z, 0-9, '_' và tối đa 30 ký tự."
        )
    return col_name


class DatasetColSpec(BaseModel):
    """Đặc tả một cột nghiệp vụ của Dataset."""

    model_config = ConfigDict(extra="ignore")

    col_name: str
    label: str = Field(default="", max_length=200)
    data_type: DatasetDataTypeInput
    max_length: int | None = Field(default=None, ge=1, le=4000)
    precision: int | None = Field(default=None, ge=1, le=38)
    scale: int | None = Field(default=None, ge=0, le=18)
    is_required: bool = False
    is_business_key: bool = False
    format_hint: str | None = Field(default=None, max_length=60)
    norm_rules: list[str | dict[str, Any]] = Field(default_factory=list)
    source_header: str | None = Field(default=None, max_length=200)
    display_order: int = Field(default=10, ge=0)

    @field_validator("col_name")
    @classmethod
    def _check_col_name(cls, v: str) -> str:
        return validate_dataset_col_name(v)

    @model_validator(mode="after")
    def _normalize_and_validate(self) -> DatasetColSpec:
        self.data_type = DatasetDataType(str(self.data_type))
        clean_label = self.label.strip()
        self.label = clean_label if clean_label else self.col_name
        if self.is_business_key:
            self.is_required = True

        if self.data_type == DatasetDataType.NUMBER:
            eff_prec = self.precision if self.precision is not None else DEFAULT_NUMBER_PRECISION
            eff_scale = self.scale if self.scale is not None else DEFAULT_NUMBER_SCALE
            if eff_scale > eff_prec:
                raise ValueError(
                    f"Cột '{self.col_name}': scale ({eff_scale}) không được lớn hơn precision ({eff_prec})."
                )
        return self


class DatasetCreateDTO(BaseModel):
    """DTO khởi tạo Dataset mới kèm danh sách cột và quy tắc ghi mặc định."""

    model_config = ConfigDict(extra="ignore")

    code: str
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    columns: list[DatasetColSpec] = Field(min_length=1, max_length=MAX_DATASET_COLUMNS)
    business_keys: list[str] = Field(default_factory=list)
    partition_col: str | None = None
    org_col: str | None = None
    default_write_mode: WriteModeInput = WriteMode.APPEND

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        dataset_table_name(v)
        return v

    @property
    def table_name(self) -> str:
        return dataset_table_name(self.code)

    @model_validator(mode="after")
    def _validate_dataset_rules(self) -> DatasetCreateDTO:
        self.default_write_mode = WriteMode(str(self.default_write_mode))
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("Tên Dataset không được để trống.")

        seen_cols: set[str] = set()
        col_map: dict[str, DatasetColSpec] = {}
        for col in self.columns:
            if col.col_name in seen_cols:
                raise ValueError(f"Tên cột '{col.col_name}' bị khai báo trùng lặp trong Dataset.")
            seen_cols.add(col.col_name)
            col_map[col.col_name] = col

        resolved_bks: list[str] = []
        seen_bks: set[str] = set()
        for bk in self.business_keys:
            validate_dataset_col_name(bk)
            if bk not in col_map:
                raise ValueError(f"Cột khóa nghiệp vụ BUSINESS_KEYS '{bk}' không tồn tại trong danh sách cột.")
            if bk not in seen_bks:
                resolved_bks.append(bk)
                seen_bks.add(bk)
            col_map[bk].is_business_key = True
            col_map[bk].is_required = True

        for col in self.columns:
            if col.is_business_key and col.col_name not in seen_bks:
                resolved_bks.append(col.col_name)
                seen_bks.add(col.col_name)

        self.business_keys = resolved_bks

        if self.partition_col is not None:
            pcol = self.partition_col.strip()
            if not pcol:
                self.partition_col = None
            elif pcol not in col_map:
                raise ValueError(f"Cột phân vùng PARTITION_COL '{pcol}' không tồn tại trong danh sách cột.")
            else:
                self.partition_col = pcol

        if self.org_col is not None:
            ocol = self.org_col.strip()
            if not ocol:
                self.org_col = None
            elif ocol not in col_map:
                raise ValueError(f"Cột đơn vị ORG_COL '{ocol}' không tồn tại trong danh sách cột.")
            else:
                self.org_col = ocol

        if self.default_write_mode == WriteMode.UPSERT and not self.business_keys:
            raise ValueError("Chế độ ghi UPSERT bắt buộc khai báo ít nhất một cột khóa nghiệp vụ (BUSINESS_KEYS).")

        if self.default_write_mode == WriteMode.REPLACE_RANGE and not self.partition_col:
            raise ValueError("Chế độ ghi REPLACE_RANGE bắt buộc khai báo cột phân vùng ngày/kỳ (PARTITION_COL).")

        return self


class DatasetUpdateDTO(BaseModel):
    """DTO cập nhật thông tin cấu hình Dataset."""

    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    default_write_mode: WriteModeInput | None = None
    partition_col: str | None = None
    org_col: str | None = None
    is_active: bool | None = None
    expected_row_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _normalize_fields(self) -> DatasetUpdateDTO:
        if self.default_write_mode is not None:
            self.default_write_mode = WriteMode(str(self.default_write_mode))
        if self.name is not None:
            self.name = self.name.strip()
            if not self.name:
                raise ValueError("Tên Dataset không được để trống.")
        if self.partition_col is not None:
            pcol = self.partition_col.strip()
            self.partition_col = validate_dataset_col_name(pcol) if pcol else None
        if self.org_col is not None:
            ocol = self.org_col.strip()
            self.org_col = validate_dataset_col_name(ocol) if ocol else None
        return self


class DatasetAddColDTO(BaseModel):
    """DTO bổ sung thêm cột mới vào bảng Dataset vật lý đã tồn tại."""

    model_config = ConfigDict(extra="ignore")

    col_name: str
    label: str = Field(default="", max_length=200)
    data_type: DatasetDataTypeInput
    max_length: int | None = Field(default=None, ge=1, le=4000)
    precision: int | None = Field(default=None, ge=1, le=38)
    scale: int | None = Field(default=None, ge=0, le=18)
    is_required: bool = False
    is_business_key: bool = False
    format_hint: str | None = Field(default=None, max_length=60)
    norm_rules: list[str | dict[str, Any]] = Field(default_factory=list)
    source_header: str | None = Field(default=None, max_length=200)
    display_order: int = Field(default=10, ge=0)

    @field_validator("col_name")
    @classmethod
    def _check_col_name(cls, v: str) -> str:
        return validate_dataset_col_name(v)

    @model_validator(mode="after")
    def _validate_add_col(self) -> DatasetAddColDTO:
        self.data_type = DatasetDataType(str(self.data_type))
        clean_label = self.label.strip()
        self.label = clean_label if clean_label else self.col_name
        if self.is_business_key:
            raise ValueError("Không thể thêm cột khóa nghiệp vụ (BUSINESS_KEYS) mới sau khi bảng Dataset đã tạo.")
        if self.data_type == DatasetDataType.NUMBER:
            eff_prec = self.precision if self.precision is not None else DEFAULT_NUMBER_PRECISION
            eff_scale = self.scale if self.scale is not None else DEFAULT_NUMBER_SCALE
            if eff_scale > eff_prec:
                raise ValueError(
                    f"Cột '{self.col_name}': scale ({eff_scale}) không được lớn hơn precision ({eff_prec})."
                )
        return self

    def to_col_spec(self) -> DatasetColSpec:
        return DatasetColSpec(
            col_name=self.col_name,
            label=self.label,
            data_type=self.data_type,
            max_length=self.max_length,
            precision=self.precision,
            scale=self.scale,
            is_required=self.is_required,
            is_business_key=False,
            format_hint=self.format_hint,
            norm_rules=list(self.norm_rules),
            source_header=self.source_header,
            display_order=self.display_order,
        )


class IngestRowError(BaseModel):
    """Thông tin lỗi chuẩn hóa/kiểm kiểu ở mức dòng dữ liệu."""

    row_no: int
    col_name: str
    error_code: str
    message: str
    raw_value: str | None = None


class IngestPreviewResult(BaseModel):
    """Kết quả đọc và xem trước tối đa 50 dòng hợp lệ đầu tiên kèm danh sách lỗi dòng."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    columns: list[str]
    source_headers: list[str]
    missing_required_columns: list[str] = Field(default_factory=list)
    total_rows: int
    valid_rows: int
    rejected_rows: int
    preview_rows: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[IngestRowError] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class IngestWriteSummary(BaseModel):
    """Tổng hợp kết quả ghi lô dữ liệu vào bảng vật lý RECON_DS_<CODE>."""

    table_name: str
    batch_id: int
    write_mode: WriteMode
    total_rows: int
    inserted_rows: int = 0
    updated_rows: int = 0
    deleted_rows: int = 0
    rejected_rows: int = 0
    skipped_stale: int = 0
    range_from: str | None = None
    range_to: str | None = None
    errors: list[IngestRowError] = Field(default_factory=list)
