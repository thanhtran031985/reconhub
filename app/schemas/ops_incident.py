"""Schemas Pydantic v2 cho Trung tâm Nhật ký chạy, Lỗi hệ thống & Báo lỗi Toàn cục (Task 1004)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

VALID_EVENT_TYPES: tuple[str, ...] = ("AI_RUN", "SERVICE_ERROR", "UI_CLIENT_ERROR", "WORKER_ERROR")
VALID_TICKET_SOURCES: tuple[str, ...] = ("USER_REPORT", "FROM_EVENT_LOG")
VALID_TICKET_PRIORITIES: tuple[str, ...] = ("P1", "P2", "P3", "P4")
VALID_TICKET_STATUSES: tuple[str, ...] = ("NEW", "TRIAGED", "IN_PROGRESS", "FIXED", "VERIFIED", "CLOSED")

EventTypeLit = Literal["AI_RUN", "SERVICE_ERROR", "UI_CLIENT_ERROR", "WORKER_ERROR"]
TicketSourceLit = Literal["USER_REPORT", "FROM_EVENT_LOG"]
TicketPriorityLit = Literal["P1", "P2", "P3", "P4"]
TicketStatusLit = Literal["NEW", "TRIAGED", "IN_PROGRESS", "FIXED", "VERIFIED", "CLOSED"]


class OpsAttachmentUploadDTO(BaseModel):
    """Ảnh chụp màn hình người dùng tải lên hoặc dán trực tiếp từ clipboard."""

    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=8)


class OpsSupportTicketCreateDTO(BaseModel):
    """Dữ liệu End-user tạo phiếu báo lỗi từ mọi màn hình."""

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=3, max_length=8000)
    priority: TicketPriorityLit = "P3"
    page_path: str | None = Field(default=None, max_length=200)
    browser_info: str | None = Field(default=None, max_length=300)
    request_id: str | None = Field(default=None, max_length=32)
    linked_event_id: int | None = Field(default=None, gt=0)
    team_code: str | None = Field(default=None, max_length=50)
    attachments: list[OpsAttachmentUploadDTO] = Field(default_factory=list, max_length=5)


class OpsTicketEscalateDTO(BaseModel):
    """Admin chuyển một dòng Nhật ký chạy / Lỗi hệ thống thành phiếu chia team."""

    event_id: int = Field(gt=0)
    title: str | None = Field(default=None, max_length=200)
    team_code: str | None = Field(default=None, max_length=50)
    priority: TicketPriorityLit = "P2"
    assignee_user_id: int | None = Field(default=None, gt=0)


class OpsTicketTriageDTO(BaseModel):
    """Cập nhật phân công Team, Assignee, Trạng thái, Root Cause & Hướng fix."""

    ticket_id: int = Field(gt=0)
    team_code: str | None = Field(default=None, max_length=50)
    priority: TicketPriorityLit | None = None
    status: TicketStatusLit
    assignee_user_id: int | None = Field(default=None, gt=0)
    root_cause: str | None = Field(default=None, max_length=8000)
    fix_guide: str | None = Field(default=None, max_length=8000)
    expected_row_version: int = Field(ge=1)


class OpsTicketCommentDTO(BaseModel):
    """Bình luận trao đổi trên phiếu báo lỗi."""

    ticket_id: int = Field(gt=0)
    body: str = Field(min_length=1, max_length=4000)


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
    """Bộ lọc Tab Phiếu báo lỗi & Chia team."""

    team_code: str | None = Field(default=None, max_length=50)
    status: str | None = Field(default=None, max_length=20)
    source: str | None = Field(default=None, max_length=20)
    search: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=100, ge=1, le=500)


def normalize_page_path(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()[:200]
    return s or None


def serialize_event_preview(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)
