"""Pydantic v2 DTOs & hằng số nghiệp vụ cho Hệ thống Quy trình phê duyệt nhiều cấp (Task 132).

Thiết kế tham số hóa đa phân hệ theo ``ENTITY_TYPE`` (GĐ1 áp dụng ``OCR_DOC``,
sẵn sàng mở rộng ``ISSUE``, ``TEMPLATE``, ``DATASET_BATCH`` ở Task 133).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Hằng số máy trạng thái hữu hạn & toán tử an toàn (chặn eval/injection)
# ---------------------------------------------------------------------------

EntityType = Literal["OCR_DOC", "ISSUE", "TEMPLATE", "DATASET_BATCH"]
TriggerMode = Literal["MANUAL_SUBMIT", "AUTO_ON_CLEAN_OCR"]
MakerCheckerMode = Literal["NONE", "NO_SELF_APPROVE", "STRICT_FOUR_EYES"]
ApproverType = Literal["ROLE", "USERS"]
ApprovalMode = Literal["ANY_ONE", "ALL", "QUORUM"]
SendBackTarget = Literal["SUBMITTER", "PREVIOUS_STEP"]
ApprovalInstanceStatus = Literal["IN_PROGRESS", "SENT_BACK", "APPROVED", "REJECTED", "CANCELLED"]
ApprovalStepTaskStatus = Literal["WAITING", "PENDING", "APPROVED", "SKIPPED", "SENT_BACK", "REJECTED", "CANCELLED"]
OcrApprovalState = Literal["NONE", "IN_PROGRESS", "SENT_BACK", "APPROVED", "REJECTED"]
ApprovalActionType = Literal["APPROVE", "SEND_BACK", "REJECT"]
ConditionLogic = Literal["ALL", "ANY"]
ConditionOperator = Literal[
    "EQ",
    "NEQ",
    "GT",
    "GTE",
    "LT",
    "LTE",
    "IN",
    "NOT_IN",
    "CONTAINS",
    "IS_EMPTY",
    "NOT_EMPTY",
]

ALLOWED_CONDITION_OPERATORS: frozenset[str] = frozenset(
    {"EQ", "NEQ", "GT", "GTE", "LT", "LTE", "IN", "NOT_IN", "CONTAINS", "IS_EMPTY", "NOT_EMPTY"}
)

UNARY_OPERATORS: frozenset[str] = frozenset({"IS_EMPTY", "NOT_EMPTY"})

OPERATOR_LABELS: dict[str, str] = {
    "EQ": "Bằng (=)",
    "NEQ": "Khác (!=)",
    "GT": "Lớn hơn (>)",
    "GTE": "Lớn hơn hoặc bằng (>=)",
    "LT": "Nhỏ hơn (<)",
    "LTE": "Nhỏ hơn hoặc bằng (<=)",
    "IN": "Thuộc danh sách",
    "NOT_IN": "Không thuộc danh sách",
    "CONTAINS": "Chứa chuỗi",
    "IS_EMPTY": "Đang trống",
    "NOT_EMPTY": "Có giá trị",
}

ENTITY_TYPE_LABELS: dict[str, str] = {
    "OCR_DOC": "OCR Chứng từ",
    "ISSUE": "Xử lý chênh lệch",
    "TEMPLATE": "Template đối soát",
    "DATASET_BATCH": "Đợt nạp Kho dữ liệu",
}

TRIGGER_MODE_LABELS: dict[str, str] = {
    "MANUAL_SUBMIT": "Trình duyệt thủ công",
    "AUTO_ON_CLEAN_OCR": "Tự động trình khi OCR sạch lỗi",
}

MAKER_CHECKER_LABELS: dict[str, str] = {
    "NONE": "Không chặn tự duyệt",
    "NO_SELF_APPROVE": "Chặn người trình tự duyệt",
    "STRICT_FOUR_EYES": "Kiểm soát 4 mắt (chặn duyệt lặp cấp)",
}

APPROVAL_MODE_LABELS: dict[str, str] = {
    "ANY_ONE": "1 người duyệt",
    "ALL": "Tất cả cùng duyệt",
    "QUORUM": "Đủ số lượng (Quorum)",
}

SEND_BACK_TARGET_LABELS: dict[str, str] = {
    "SUBMITTER": "Người trình ban đầu",
    "PREVIOUS_STEP": "Cấp duyệt liền trước",
}

# Catalog biến hệ thống dùng chung cho Dynamic Rule Builder (phân hệ OCR_DOC)
OCR_SYSTEM_RULE_FIELDS: list[dict[str, Any]] = [
    {"key": "doc_type_code", "label": "Mã loại chứng từ", "type": "str", "group": "Hệ thống"},
    {"key": "source_channel", "label": "Kênh tiếp nhận", "type": "str", "group": "Hệ thống"},
    {"key": "confidence_score", "label": "Độ tin cậy OCR (0-1)", "type": "decimal", "group": "Hệ thống"},
    {"key": "has_validation_error", "label": "Có lỗi hậu kiểm", "type": "bool", "group": "Hệ thống"},
    {"key": "has_validation_warning", "label": "Có cảnh báo hậu kiểm", "type": "bool", "group": "Hệ thống"},
    {"key": "line_count", "label": "Số dòng hàng hóa", "type": "decimal", "group": "Hệ thống"},
]

_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_\-]{1,59}$")


# ---------------------------------------------------------------------------
# DTOs Điều kiện động (AND/OR lồng cấp)
# ---------------------------------------------------------------------------


class ConditionLeafDTO(BaseModel):
    field: str = Field(..., min_length=1, max_length=120)
    op: ConditionOperator
    value: Any = None

    @field_validator("field")
    @classmethod
    def _clean_field(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tên trường điều kiện không được để trống.")
        return s


class ConditionGroupDTO(BaseModel):
    logic: ConditionLogic = "ALL"
    rules: list[ConditionLeafDTO | ConditionGroupDTO] = Field(default_factory=list)


ConditionGroupDTO.model_rebuild()


class ApprovalScopeFilterDTO(BaseModel):
    doc_type_codes: list[str] = Field(default_factory=list)
    source_channels: list[str] = Field(default_factory=list)

    @field_validator("doc_type_codes", "source_channels")
    @classmethod
    def _normalize_upper_list(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            code = str(item or "").strip().upper()
            if code and code not in seen:
                seen.add(code)
                out.append(code)
        return out


class ApprovalPostActionDTO(BaseModel):
    emit_webhook: bool = True
    auto_push_dataset: bool = False


class ApprovalPolicyStepDTO(BaseModel):
    id: int | None = None
    step_no: int = Field(..., ge=1, le=50)
    step_name: str = Field(..., min_length=1, max_length=160)
    approver_type: ApproverType = "ROLE"
    approver_refs: list[str] = Field(default_factory=list)
    approval_mode: ApprovalMode = "ANY_ONE"
    quorum_count: int | None = Field(default=None, ge=1, le=50)
    skip_condition: ConditionGroupDTO | None = None
    send_back_target: SendBackTarget = "SUBMITTER"

    @field_validator("step_name")
    @classmethod
    def _clean_step_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tên cấp duyệt không được để trống.")
        return s

    @field_validator("approver_refs")
    @classmethod
    def _clean_refs(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out


class ApprovalPolicySaveDTO(BaseModel):
    id: int | None = None
    code: str = Field(..., min_length=2, max_length=60)
    name: str = Field(..., min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    entity_type: EntityType = "OCR_DOC"
    scope_filter: ApprovalScopeFilterDTO = Field(default_factory=ApprovalScopeFilterDTO)
    trigger_mode: TriggerMode = "MANUAL_SUBMIT"
    condition_rules: ConditionGroupDTO | None = None
    priority: int = Field(default=100, ge=1, le=9999)
    maker_checker_mode: MakerCheckerMode = "NO_SELF_APPROVE"
    require_comment_on_override: bool = True
    post_action: ApprovalPostActionDTO = Field(default_factory=ApprovalPostActionDTO)
    is_active: bool = False
    row_version: int | None = None
    steps: list[ApprovalPolicyStepDTO] = Field(default_factory=list)

    @field_validator("code")
    @classmethod
    def _normalize_code(cls, v: str) -> str:
        code = v.strip().upper()
        if not _CODE_RE.match(code):
            raise ValueError("Mã quy trình chỉ gồm chữ hoa, số, dấu gạch dưới hoặc gạch ngang (2–60 ký tự).")
        return code

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        s = v.strip()
        if len(s) < 2:
            raise ValueError("Tên quy trình phải có ít nhất 2 ký tự.")
        return s

    @model_validator(mode="after")
    def _validate_steps_unique(self) -> ApprovalPolicySaveDTO:
        step_nos = [s.step_no for s in self.steps]
        if len(step_nos) != len(set(step_nos)):
            raise ValueError("Thứ tự cấp duyệt (step_no) không được trùng lặp.")
        if self.is_active and not self.steps:
            raise ValueError("Quy trình đang bật phải có ít nhất 1 cấp duyệt.")
        return self


class ApprovalDryRunRequestDTO(BaseModel):
    doc_id: int | None = None
    doc_type_code: str | None = None
    submitter_username: str | None = None
    sample_payload: dict[str, Any] = Field(default_factory=dict)


class ApprovalActionDTO(BaseModel):
    action: ApprovalActionType
    comment: str | None = Field(default=None, max_length=1000)
    row_version: int | None = None

    @field_validator("comment")
    @classmethod
    def _clean_comment(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None
