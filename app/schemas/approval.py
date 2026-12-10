"""Pydantic v2 DTOs & hằng số nghiệp vụ cho Hệ thống Quy trình phê duyệt nhiều cấp (Task 132–133).

Thiết kế tham số hóa đa phân hệ theo ``ENTITY_TYPE`` (``OCR_DOC``, ``ISSUE``,
``TEMPLATE``, ``DATASET_BATCH``), hỗ trợ SLA, chuyển cấp quá hạn, ủy quyền tạm thời
và duyệt hàng loạt.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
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
SlaCalendarMode = Literal["WALL_CLOCK", "BUSINESS_HOURS"]
EscalationAction = Literal["NONE", "WARN_ONLY", "ESCALATE_TO", "AUTO_SKIP_IF_CLEAN"]
NotifyChannel = Literal["IN_APP", "EMAIL", "CHAT"]
DelegationEntityType = Literal["*", "OCR_DOC", "ISSUE"]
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

VALID_SLA_CALENDAR_MODES: tuple[str, ...] = ("WALL_CLOCK", "BUSINESS_HOURS")
VALID_ESCALATION_ACTIONS: tuple[str, ...] = ("NONE", "WARN_ONLY", "ESCALATE_TO", "AUTO_SKIP_IF_CLEAN")
VALID_NOTIFY_CHANNELS: tuple[str, ...] = ("IN_APP", "EMAIL", "CHAT")
VALID_DELEGATION_ENTITY_TYPES: tuple[str, ...] = ("*", "OCR_DOC", "ISSUE")

SLA_CALENDAR_MODE_LABELS: dict[str, str] = {
    "WALL_CLOCK": "Giờ thực tế liên tục",
    "BUSINESS_HOURS": "Giờ hành chính",
}

ESCALATION_ACTION_LABELS: dict[str, str] = {
    "NONE": "Không xử lý tự động",
    "WARN_ONLY": "Chỉ gửi cảnh báo quá hạn",
    "ESCALATE_TO": "Chuyển cấp cho người thay thế",
    "AUTO_SKIP_IF_CLEAN": "Tự bỏ qua nếu hồ sơ sạch lỗi",
}

NOTIFY_CHANNEL_LABELS: dict[str, str] = {
    "IN_APP": "Thông báo trên ứng dụng",
    "EMAIL": "Thư điện tử",
    "CHAT": "Chat nội bộ",
}

DELEGATION_ENTITY_TYPE_LABELS: dict[str, str] = {
    "*": "Tất cả phân hệ",
    "OCR_DOC": "OCR Chứng từ",
    "ISSUE": "Xử lý chênh lệch",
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

# Catalog biến hệ thống dùng chung cho Dynamic Rule Builder (phân hệ ISSUE)
ISSUE_SYSTEM_RULE_FIELDS: list[dict[str, Any]] = [
    {"key": "status", "label": "Trạng thái xử lý", "type": "str", "group": "Hệ thống"},
    {"key": "reason_code", "label": "Mã lý do chênh lệch", "type": "str", "group": "Hệ thống"},
    {"key": "template_code", "label": "Mã template đối soát", "type": "str", "group": "Hệ thống"},
    {"key": "profile_code", "label": "Mã profile đối soát", "type": "str", "group": "Hệ thống"},
    {"key": "abs_diff_amount", "label": "Giá trị lệch tuyệt đối", "type": "decimal", "group": "Hệ thống"},
    {"key": "diff_amount", "label": "Giá trị chênh lệch", "type": "decimal", "group": "Hệ thống"},
    {"key": "has_assignee", "label": "Đã gán người xử lý", "type": "bool", "group": "Hệ thống"},
    {"key": "note_length", "label": "Độ dài ghi chú xử lý", "type": "decimal", "group": "Hệ thống"},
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
    allow_bulk: bool = False
    sla_hours: int | None = Field(default=None, ge=1, le=720)
    sla_calendar_mode: SlaCalendarMode = "WALL_CLOCK"
    remind_before_minutes: int | None = Field(default=None, ge=5)
    notify_channels: list[str] = Field(default_factory=lambda: ["IN_APP"])
    escalation_action: EscalationAction = "NONE"
    escalate_to_type: ApproverType | None = None
    escalate_to_refs: list[str] = Field(default_factory=list)

    @field_validator("step_name")
    @classmethod
    def _clean_step_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Tên cấp duyệt không được để trống.")
        return s

    @field_validator("approver_refs", "escalate_to_refs")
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

    @field_validator("notify_channels")
    @classmethod
    def _clean_notify_channels(cls, v: list[str]) -> list[str]:
        allowed = set(VALID_NOTIFY_CHANNELS)
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            ch = str(item or "").strip().upper()
            if not ch:
                continue
            if ch not in allowed:
                raise ValueError(f"Kênh thông báo không hợp lệ: {ch}.")
            if ch not in seen:
                seen.add(ch)
                out.append(ch)
        return out

    @model_validator(mode="after")
    def _validate_sla_and_escalation(self) -> ApprovalPolicyStepDTO:
        if (
            self.remind_before_minutes is not None
            and self.sla_hours is not None
            and self.remind_before_minutes >= self.sla_hours * 60
        ):
            raise ValueError("Thời gian nhắc trước hạn phải nhỏ hơn tổng thời hạn SLA.")
        if self.escalation_action == "ESCALATE_TO" and (
            self.escalate_to_type is None or not self.escalate_to_refs
        ):
            raise ValueError("Khi chọn chuyển cấp quá hạn cần chỉ định loại và danh sách người nhận chuyển cấp.")
        return self


ApprovalStepDTO = ApprovalPolicyStepDTO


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


def _parse_iso_datetime(raw: str, label: str) -> datetime:
    s = str(raw or "").strip()
    if not s:
        raise ValueError(f"{label} không được để trống.")
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} không đúng định dạng ngày giờ hợp lệ.") from exc
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


class ApprovalDelegationSaveDTO(BaseModel):
    id: int | None = None
    from_user_id: int | None = Field(default=None, ge=1)
    to_user_id: int = Field(..., ge=1)
    entity_type: str = "*"
    policy_id: int | None = Field(default=None, ge=1)
    valid_from: str = Field(..., min_length=1)
    valid_to: str = Field(..., min_length=1)
    reason: str | None = Field(default=None, max_length=500)
    is_active: bool = True
    row_version: int | None = None

    @field_validator("entity_type")
    @classmethod
    def _validate_entity_type(cls, v: str) -> str:
        et = str(v or "").strip().upper()
        if et not in VALID_DELEGATION_ENTITY_TYPES:
            raise ValueError("Phạm vi phân hệ ủy quyền không hợp lệ.")
        return et

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None

    @model_validator(mode="after")
    def _validate_time_window(self) -> ApprovalDelegationSaveDTO:
        dt_from = _parse_iso_datetime(self.valid_from, "Thời điểm bắt đầu")
        dt_to = _parse_iso_datetime(self.valid_to, "Thời điểm kết thúc")
        if dt_to <= dt_from:
            raise ValueError("Thời điểm kết thúc ủy quyền phải lớn hơn thời điểm bắt đầu.")
        return self


class ApprovalBulkApproveDTO(BaseModel):
    entity_type: str = "OCR_DOC"
    entity_ids: list[int] = Field(..., min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("entity_type")
    @classmethod
    def _validate_entity_type(cls, v: str) -> str:
        et = str(v or "").strip().upper()
        if et not in ENTITY_TYPE_LABELS:
            raise ValueError("Loại đối tượng phê duyệt không hợp lệ.")
        return et

    @field_validator("entity_ids")
    @classmethod
    def _clean_entity_ids(cls, v: list[int]) -> list[int]:
        out: list[int] = []
        seen: set[int] = set()
        for item in v or []:
            val = int(item)
            if val <= 0:
                raise ValueError("Mã hồ sơ phê duyệt phải là số nguyên dương.")
            if val not in seen:
                seen.add(val)
                out.append(val)
        if not out or len(out) > 200:
            raise ValueError("Số lượng hồ sơ duyệt hàng loạt phải từ 1 đến 200.")
        return out

    @field_validator("comment")
    @classmethod
    def _clean_comment(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None


class ApprovalAdminReassignDTO(BaseModel):
    instance_id: int = Field(..., ge=1)
    step_no: int = Field(..., ge=1, le=50)
    target_type: ApproverType
    target_refs: list[str] = Field(..., min_length=1)
    reason: str = Field(..., min_length=3, max_length=1000)

    @field_validator("target_refs")
    @classmethod
    def _clean_target_refs(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v or []:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        if not out:
            raise ValueError("Danh sách người nhận chuyển giao không được để trống.")
        return out

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        s = v.strip()
        if len(s) < 3:
            raise ValueError("Lý do chuyển giao phải có ít nhất 3 ký tự.")
        return s
