from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator


def _has_dataset_input(
    dataset_id: int | None,
    input_dataset_id: int | None,
    dataset_code: str | None,
    dataset_table: str | None,
    extra_params: dict[str, Any] | None,
) -> bool:
    if dataset_id is not None or input_dataset_id is not None:
        return True
    if dataset_code is not None and dataset_code.strip():
        return True
    if dataset_table is not None and dataset_table.strip():
        return True
    if isinstance(extra_params, dict):
        for k in ("dataset_id", "input_dataset_id", "dataset_code", "dataset_table"):
            val = extra_params.get(k)
            if val is not None and str(val).strip() != "":
                return True
    return False


class PrecheckParams(BaseModel):
    """Tham số kiểm tra sơ bộ trước khi tạo run."""

    template_id: int
    template_version: int | None = None
    data_source_id: int | None = None
    p_from: datetime
    p_to: datetime
    confirm_prod: bool = False
    file_id: int | None = None
    dataset_id: int | None = None
    input_dataset_id: int | None = None
    dataset_code: str | None = None
    dataset_table: str | None = None


class PrecheckResult(BaseModel):
    """Kết quả kiểm tra sơ bộ."""

    valid: bool = True
    warnings: list[str] = Field(default_factory=list)
    data_source_env: str = ""
    est_excel_rows: int | None = None


class CreateRunParams(BaseModel):
    """Tham số tạo run đối soát mới (từ file upload hoặc từ bảng Dataset RECON_DS_*)."""

    template_id: int
    template_version: int | None = None
    profile_code: str | None = None
    profile_override: dict[str, Any] | None = None
    file_id: int | None = None
    dataset_id: int | None = None
    input_dataset_id: int | None = None
    dataset_code: str | None = None
    dataset_table: str | None = None
    sheet_name: str | None = None
    data_source_id: int | None = None
    p_from: datetime
    p_to: datetime
    params: dict[str, Any] | None = None
    apply_range_excel: bool = False
    confirm_prod: bool = False

    @model_validator(mode="after")
    def _validate_input_source(self) -> CreateRunParams:
        if self.dataset_id is None and self.input_dataset_id is not None:
            self.dataset_id = self.input_dataset_id
        has_ds = _has_dataset_input(
            self.dataset_id,
            self.input_dataset_id,
            self.dataset_code,
            self.dataset_table,
            self.params,
        )
        if self.file_id is None and not has_ds:
            raise ValueError("Cần chỉ định file_id hoặc nguồn Dataset (dataset_id / dataset_code / dataset_table).")
        if self.file_id is not None and has_ds:
            raise ValueError("Chỉ được chọn một nguồn đầu vào: file upload hoặc Dataset, không chọn cả hai.")
        if has_ds and "apply_range_excel" not in self.model_fields_set:
            self.apply_range_excel = True
        return self


class CreateMultiRunParams(BaseModel):
    """Tham số tạo nhiều run đối soát cùng lúc từ danh sách profiles."""

    template_id: int
    template_version: int | None = None
    profile_codes: list[str] = Field(min_length=1)
    file_id: int | None = None
    dataset_id: int | None = None
    input_dataset_id: int | None = None
    dataset_code: str | None = None
    dataset_table: str | None = None
    sheet_name: str | None = None
    data_source_id: int | None = None
    p_from: datetime
    p_to: datetime
    params: dict[str, Any] | None = None
    apply_range_excel: bool = False
    confirm_prod: bool = False

    @model_validator(mode="after")
    def _validate_input_source(self) -> CreateMultiRunParams:
        if self.dataset_id is None and self.input_dataset_id is not None:
            self.dataset_id = self.input_dataset_id
        has_ds = _has_dataset_input(
            self.dataset_id,
            self.input_dataset_id,
            self.dataset_code,
            self.dataset_table,
            self.params,
        )
        if self.file_id is None and not has_ds:
            raise ValueError("Cần chỉ định file_id hoặc nguồn Dataset (dataset_id / dataset_code / dataset_table).")
        if self.file_id is not None and has_ds:
            raise ValueError("Chỉ được chọn một nguồn đầu vào: file upload hoặc Dataset, không chọn cả hai.")
        if has_ds and "apply_range_excel" not in self.model_fields_set:
            self.apply_range_excel = True
        return self


class MultiRunResponse(BaseModel):
    """Kết quả trả về khi tạo nhiều run cùng lúc."""

    run_ids: list[int]
    count: int
    status: str = "QUEUED"
    created_at: datetime


class RunResponse(BaseModel):
    """Thông tin cơ bản về run đã tạo."""

    run_id: int
    status: str
    created_at: datetime


class RunListFilter(BaseModel):
    """Bộ lọc danh sách run."""

    template_id: int | None = None
    profile_code: str | None = None
    status: str | None = None
    from_date: datetime | None = None
    to_date: datetime | None = None
    created_by: str | None = None
    is_checked: bool | None = None
    is_temp_purged: bool | None = None
    filename: str | None = None
    batch_only: bool | None = None
    """Lọc theo lần chạy bộ (task 18 bước 9): True chỉ run thuộc bộ,
    False chỉ run đơn lẻ, None tất cả."""
    page: int = 1
    page_size: int = 20


class RunRowsFilter(BaseModel):
    """Bộ lọc phân trang danh sách dòng kết quả."""

    status: str | None = None
    issue_status: str | None = None
    search: str | None = None
    sort_by: str = "row_no"
    sort_dir: str = "asc"
    page: int = 1
    page_size: int = 50


class PurgeFilter(BaseModel):
    """Bộ lọc xóa dữ liệu tạm theo điều kiện."""

    template_id: int | None = None
    before_date: datetime | None = None
    only_checked: bool = True
    created_by: str | None = None
