"""Pydantic v2 DTOs cho module Chat nội bộ GĐ1 (Task 131)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

ChatRoomType = Literal["DIRECT", "GROUP", "CONTEXT"]
ChatMemberRole = Literal["OWNER", "MEMBER"]
ChatContextEntity = Literal["RUN", "ISSUE", "OCR_DOC", "BATCH_RUN"]

MAX_CHAT_BODY_LEN = 8000
MAX_GROUP_NAME_LEN = 120
MAX_GROUP_DESC_LEN = 500
MAX_MEMBERS_PER_REQUEST = 100
MAX_ATTACHMENTS_PER_MESSAGE = 10


class ChatDirectRoomCreateDTO(BaseModel):
    """Mở hoặc tạo phòng chat 1-1 với một người dùng nội bộ."""

    target_user_id: int = Field(..., ge=1)


class ChatGroupRoomCreateDTO(BaseModel):
    """Tạo phòng chat nhóm mới kèm danh sách thành viên ban đầu."""

    name: str = Field(..., min_length=1, max_length=MAX_GROUP_NAME_LEN)
    description: str | None = Field(default=None, max_length=MAX_GROUP_DESC_LEN)
    member_user_ids: list[int] = Field(default_factory=list, max_length=MAX_MEMBERS_PER_REQUEST)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Tên nhóm chat không được để trống.")
        return cleaned

    @field_validator("member_user_ids")
    @classmethod
    def _clean_ids(cls, v: list[int]) -> list[int]:
        out: list[int] = []
        seen: set[int] = set()
        for uid in v:
            iv = int(uid)
            if iv >= 1 and iv not in seen:
                seen.add(iv)
                out.append(iv)
        return out


class ChatGroupRoomUpdateDTO(BaseModel):
    """Cập nhật tên hoặc mô tả nhóm chat (optimistic locking tùy chọn)."""

    name: str | None = Field(default=None, min_length=1, max_length=MAX_GROUP_NAME_LEN)
    description: str | None = Field(default=None, max_length=MAX_GROUP_DESC_LEN)
    row_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _strip_opt_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Tên nhóm chat không được để trống.")
        return cleaned


class ChatRoomMembersAddDTO(BaseModel):
    """Thêm 1 hoặc nhiều người dùng vào phòng nhóm."""

    user_ids: list[int] = Field(..., min_length=1, max_length=MAX_MEMBERS_PER_REQUEST)

    @field_validator("user_ids")
    @classmethod
    def _dedup_ids(cls, v: list[int]) -> list[int]:
        out: list[int] = []
        seen: set[int] = set()
        for uid in v:
            iv = int(uid)
            if iv >= 1 and iv not in seen:
                seen.add(iv)
                out.append(iv)
        if not out:
            raise ValueError("Danh sách người dùng cần thêm không hợp lệ.")
        return out


class ChatMessageSendDTO(BaseModel):
    """Gửi tin nhắn mới vào phòng chat (có thể kèm Reply và tệp đính kèm)."""

    body_text: str = Field(default="", max_length=MAX_CHAT_BODY_LEN)
    reply_to_msg_id: int | None = Field(default=None, ge=1)
    mentions: list[int] | None = None
    context_refs: list[dict[str, Any]] | None = None


class ChatMessageEditDTO(BaseModel):
    """Sửa nội dung tin nhắn đã gửi."""

    body_text: str = Field(..., min_length=1, max_length=MAX_CHAT_BODY_LEN)

    @field_validator("body_text")
    @classmethod
    def _strip_body(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Nội dung tin nhắn không được để trống.")
        return cleaned


class ChatMarkReadDTO(BaseModel):
    """Đánh dấu đã đọc tới tin nhắn mới nhất."""

    last_read_msg_id: int | None = Field(default=None, ge=1)
