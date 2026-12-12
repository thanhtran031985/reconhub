"""Schemas Pydantic v2 cho Trung tâm Nhật ký chạy, Lỗi hệ thống & Luồng Bug/Giao việc (Task 1004–1005)."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

VALID_EVENT_TYPES: tuple[str, ...] = ("AI_RUN", "SERVICE_ERROR", "UI_CLIENT_ERROR", "WORKER_ERROR")
VALID_TICKET_SOURCES: tuple[str, ...] = ("USER_REPORT", "FROM_EVENT_LOG")
VALID_TICKET_KINDS: tuple[str, ...] = ("BUG", "TASK")
VALID_TICKET_PRIORITIES: tuple[str, ...] = ("P1", "P2", "P3", "P4")
VALID_TICKET_STATUSES: tuple[str, ...] = (
    "NEW",
    "TRIAGED",
    "IN_PROGRESS",
    "BLOCKED",
    "PENDING_APPROVAL",
    "FIXED",
    "VERIFIED",
    "CLOSED",
    "CANCELLED",
)
VALID_EXT_REQ_STATUSES: tuple[str, ...] = ("PENDING", "APPROVED", "REJECTED", "VOID")

EventTypeLit = Literal["AI_RUN", "SERVICE_ERROR", "UI_CLIENT_ERROR", "WORKER_ERROR"]
TicketSourceLit = Literal["USER_REPORT", "FROM_EVENT_LOG"]
TicketKindLit = Literal["BUG", "TASK"]
TicketPriorityLit = Literal["P1", "P2", "P3", "P4"]
TicketStatusLit = Literal[
    "NEW",
    "TRIAGED",
    "IN_PROGRESS",
    "BLOCKED",
    "PENDING_APPROVAL",
    "FIXED",
    "VERIFIED",
    "CLOSED",
    "CANCELLED",
]
ExtReqStatusLit = Literal["PENDING", "APPROVED", "REJECTED", "VOID"]


class OpsAttachmentUploadDTO(BaseModel):
    """Ảnh chụp màn hình người dùng tải lên hoặc dán trực tiếp từ clipboard."""

    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=8)


class OpsSupportTicketCreateDTO(BaseModel):
    """Dữ liệu End-user tạo phiếu báo lỗi hoặc tạo task giao việc."""

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=8000)
    priority: TicketPriorityLit = "P3"
    ticket_kind: TicketKindLit = "BUG"
    parent_ticket_id: int | None = Field(default=None, gt=0)
    page_path: str | None = Field(default=None, max_length=200)
    browser_info: str | None = Field(default=None, max_length=300)
    request_id: str | None = Field(default=None, max_length=32)
    linked_event_id: int | None = Field(default=None, gt=0)
    team_code: str | None = Field(default=None, max_length=50)
    assignee_user_id: int | None = Field(default=None, gt=0)
    approver_user_id: int | None = Field(default=None, gt=0)
    collaborator_ids: list[int] = Field(default_factory=list, max_length=30)
    start_date: date | None = None
    due_date: date | None = None
    attachments: list[OpsAttachmentUploadDTO] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _validate_dates_and_collaborators(self) -> OpsSupportTicketCreateDTO:
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValueError("Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")
        if self.collaborator_ids:
            deduped: list[int] = []
            seen: set[int] = set()
            for uid in self.collaborator_ids:
                if uid <= 0:
                    raise ValueError("Mã người phối hợp phải lớn hơn 0.")
                if uid not in seen:
                    seen.add(uid)
                    deduped.append(uid)
            self.collaborator_ids = deduped
        return self


class OpsTicketEscalateDTO(BaseModel):
    """Admin chuyển một dòng Nhật ký chạy / Lỗi hệ thống thành phiếu chia team."""

    event_id: int = Field(gt=0)
    title: str | None = Field(default=None, max_length=200)
    team_code: str | None = Field(default=None, max_length=50)
    priority: TicketPriorityLit = "P2"
    assignee_user_id: int | None = Field(default=None, gt=0)
    approver_user_id: int | None = Field(default=None, gt=0)
    collaborator_user_ids: list[int] | None = None
    start_date: date | None = None
    due_date: date | None = None

    @model_validator(mode="after")
    def _validate_dates(self) -> OpsTicketEscalateDTO:
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValueError("Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")
        return self


class OpsTicketTriageDTO(BaseModel):
    """Cập nhật phân công Team, Assignee, Approver, Collaborators, Ngày & Hướng fix."""

    ticket_id: int = Field(gt=0)
    team_code: str | None = Field(default=None, max_length=50)
    priority: TicketPriorityLit | None = None
    status: TicketStatusLit
    assignee_user_id: int | None = Field(default=None, gt=0)
    approver_user_id: int | None = Field(default=None, gt=0)
    collaborator_user_ids: list[int] | None = None
    start_date: date | None = None
    due_date: date | None = None
    root_cause: str | None = Field(default=None, max_length=8000)
    fix_guide: str | None = Field(default=None, max_length=8000)
    expected_row_version: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_dates(self) -> OpsTicketTriageDTO:
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValueError("Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")
        return self


class OpsTicketCommentDTO(BaseModel):
    """Bình luận trao đổi trên phiếu báo lỗi (hỗ trợ reply, đính kèm file/ảnh, gửi im lặng)."""

    ticket_id: int = Field(gt=0)
    body: str = Field(default="", max_length=4000)
    reply_to_comment_id: int | None = Field(default=None, gt=0)
    attachment_name: str | None = Field(default=None, max_length=255)
    attachment_b64: str | None = None
    silent: bool = False

    @model_validator(mode="after")
    def _validate_body_or_att(self) -> OpsTicketCommentDTO:
        if not self.body.strip() and not (self.attachment_name and self.attachment_b64):
            raise ValueError("Nội dung trao đổi hoặc tệp đính kèm không được để trống.")
        return self


class OpsClientErrorDTO(BaseModel):
    """Lỗi JavaScript / client runtime được shell báo nhẹ về server."""

    message: str = Field(min_length=1, max_length=500)
    stack: str | None = Field(default=None, max_length=8000)
    page_path: str | None = Field(default=None, max_length=200)
    browser_info: str | None = Field(default=None, max_length=300)


class OpsSysEventFilterDTO(BaseModel):
    """Bộ lọc Tab Nhật ký chạy & Lỗi hệ thống (Admin)."""

    event_type: str | None = Field(default=None, max_length=30)
    search: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=100, ge=1, le=500)


class OpsSupportTicketFilterDTO(BaseModel):
    """Bộ lọc Tab Phiếu báo lỗi, Chia team & Việc của tôi."""

    team_code: str | None = Field(default=None, max_length=50)
    status: str | None = Field(default=None, max_length=20)
    source: str | None = Field(default=None, max_length=20)
    ticket_kind: TicketKindLit | None = None
    view_mode: str | None = Field(default=None, max_length=20)
    approver_user_id: int | None = Field(default=None, gt=0)
    assignee_user_id: int | None = Field(default=None, gt=0)
    parent_ticket_id: int | None = Field(default=None, gt=0)
    due_scope: str | None = Field(default=None, max_length=20)
    search: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=100, ge=1, le=500)
    page: int | None = Field(default=None, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    tree_mode: bool = False


class OpsChecklistItemDTO(BaseModel):
    """Thêm hoặc cập nhật mục checklist trong phiếu / sub-task."""

    ticket_id: int = Field(gt=0)
    item_id: int | None = Field(default=None, gt=0)
    title: str = Field(min_length=1, max_length=300)
    is_done: bool = False
    sort_order: int = Field(default=0, ge=0, le=9999)


class OpsExtensionRequestDTO(BaseModel):
    """Yêu cầu xin gia hạn ngày hoàn thành phiếu gửi tới Người duyệt."""

    ticket_id: int = Field(gt=0)
    requested_due_date: date
    reason: str = Field(min_length=3, max_length=2000)


class OpsExtensionReviewDTO(BaseModel):
    """Phê duyệt hoặc từ chối yêu cầu xin gia hạn deadline."""

    ext_req_id: int = Field(gt=0)
    decision: Literal["APPROVED", "REJECTED"]
    review_note: str | None = Field(default=None, max_length=2000)


class OpsTicketTransitionDTO(BaseModel):
    """Chuyển trạng thái luồng Bug/Task kèm tiến độ và lý do bắt buộc theo trạng thái."""

    ticket_id: int = Field(gt=0)
    to_status: TicketStatusLit
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    blocked_reason: str | None = Field(default=None, max_length=2000)
    reject_note: str | None = Field(default=None, max_length=2000)
    cancel_reason: str | None = Field(default=None, max_length=2000)
    root_cause: str | None = Field(default=None, max_length=8000)
    fix_guide: str | None = Field(default=None, max_length=8000)
    expected_row_version: int = Field(ge=1)


class OpsApproverTransferDTO(BaseModel):
    """Chuyển Người duyệt (Approver) cho phiếu hoặc sub-task."""

    ticket_id: int = Field(gt=0)
    new_approver_user_id: int = Field(gt=0)
    reason: str | None = Field(default=None, max_length=2000)


class OpsTicketUpdateDTO(BaseModel):
    """Cập nhật nội dung / người tham gia / hạn xử lý (tuân thủ ACL và void khi PENDING_APPROVAL)."""

    ticket_id: int = Field(gt=0)
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, min_length=3, max_length=8000)
    priority: TicketPriorityLit | None = None
    team_code: str | None = Field(default=None, max_length=50)
    parent_ticket_id: int | None = Field(default=None, gt=0)
    assignee_user_id: int | None = Field(default=None, gt=0)
    approver_user_id: int | None = Field(default=None, gt=0)
    collaborator_ids: list[int] | None = Field(default=None, max_length=30)
    start_date: date | None = None
    due_date: date | None = None
    root_cause: str | None = Field(default=None, max_length=8000)
    fix_guide: str | None = Field(default=None, max_length=8000)
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    expected_row_version: int = Field(ge=1)

    @model_validator(mode="after")
    def _validate_dates_and_collabs(self) -> OpsTicketUpdateDTO:
        if self.start_date and self.due_date and self.due_date < self.start_date:
            raise ValueError("Ngày hạn xử lý không được nhỏ hơn ngày bắt đầu.")
        if self.collaborator_ids is not None:
            deduped: list[int] = []
            seen: set[int] = set()
            for uid in self.collaborator_ids:
                if uid <= 0:
                    raise ValueError("Mã người phối hợp phải lớn hơn 0.")
                if uid not in seen:
                    seen.add(uid)
                    deduped.append(uid)
            self.collaborator_ids = deduped
        return self


class OpsChecklistToggleDTO(BaseModel):
    """Đánh dấu hoàn thành hoặc bỏ đánh dấu mục checklist."""

    item_id: int = Field(gt=0)
    is_done: bool


class OpsCollaboratorsUpdateDTO(BaseModel):
    """Đồng bộ danh sách người phối hợp cho phiếu."""

    ticket_id: int = Field(gt=0)
    collaborator_ids: list[int] = Field(default_factory=list, max_length=30)


class OpsCommentUpdateDTO(BaseModel):
    """Chỉnh sửa bình luận của chính mình trong cửa sổ thời gian cho phép."""

    comment_id: int = Field(gt=0)
    body: str = Field(min_length=1, max_length=4000)


def normalize_page_path(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()[:200]
    return s or None


def serialize_event_preview(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)
