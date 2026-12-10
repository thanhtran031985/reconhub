"""Service nghiệp vụ cho ứng dụng Chat nội bộ GĐ1 (Task 131).

Tuân thủ kiến trúc ReconHub:
- Mọi hàm public bọc ``@service`` + ``@requires_menu("chat")``, trả ``ServiceResult``.
- Chống IDOR tuyệt đối: mọi truy cập phòng/tin nhắn/tệp đính kèm đều kiểm tra
  thành viên đang hoạt động trong ``RECON_CHAT_MEMBER``.
- Quyền mặc định đã chốt:
  - Mọi người dùng có quyền menu ``chat`` được tạo phòng nhóm.
  - Chỉ ``OWNER`` của nhóm hoặc ``ADMIN`` (là thành viên phòng) được đổi tên,
    thêm/gỡ thành viên, lưu trữ nhóm và thu hồi tin nhắn của thành viên khác.
  - Người gửi được sửa và thu hồi tin nhắn của chính mình không giới hạn thời gian.
- Tệp đính kèm lưu trong ``storage/chat/room_<id>/``, KHÔNG tự xóa (Spec 04);
  chỉ xóa khi có yêu cầu tường minh qua ``purge_chat_attachment`` và ghi ``RECON_AUDIT_LOG``.
- Phát sự kiện realtime qua ``get_chat_bus()`` SAU KHI transaction DB đã commit thành công.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, and_, select
from sqlalchemy.exc import IntegrityError

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import get_recon_engine
from app.db.metadata import recon_chat_room, recon_role, recon_user, recon_user_role
from app.engine.chat_bus import get_chat_bus
from app.engine.chat_rules import (
    ChatRuleError,
    build_direct_key,
    clamp_page_limit,
    resolve_confined_chat_path,
    sanitize_chat_filename,
    validate_chat_attachment,
)
from app.repo import chat as chat_repo
from app.schemas.chat import (
    MAX_ATTACHMENTS_PER_MESSAGE,
    ChatDirectRoomCreateDTO,
    ChatGroupRoomCreateDTO,
    ChatGroupRoomUpdateDTO,
    ChatMarkReadDTO,
    ChatMessageEditDTO,
    ChatMessageSendDTO,
    ChatRoomMembersAddDTO,
)
from app.schemas.errors import ErrorCode, ServiceError, ServiceResult
from app.services import logger, service
from app.services.perm import is_admin, requires_menu


def _require_room_member(conn: Connection, room_id: int, ctx: Ctx) -> tuple[dict[str, Any], dict[str, Any]]:
    room = chat_repo.get_room_by_id(conn, room_id)
    if room is None:
        raise ServiceError(ErrorCode.CHAT_ROOM_NOT_FOUND, "Không tìm thấy phòng trò chuyện.")
    member = chat_repo.get_active_member(conn, room_id, ctx.user_id)
    if member is None:
        raise ServiceError(ErrorCode.CHAT_NOT_MEMBER, "Bạn không phải thành viên của phòng trò chuyện này.")
    return room, member


def _can_manage_room(ctx: Ctx, member: dict[str, Any]) -> bool:
    return str(member.get("MEMBER_ROLE")) == "OWNER" or is_admin(ctx)


def _publish_safely(user_ids: list[int], event_type: str, payload: dict[str, Any]) -> None:
    try:
        get_chat_bus().publish(user_ids, event_type, payload)
    except Exception as exc:  # pragma: no cover — phòng vệ để không bao giờ hỏng giao dịch đã commit
        logger.warning("chat_bus_publish_failed", event_type=event_type, error=str(exc))


def _find_room_summary(conn: Connection, user_id: int, room_id: int, *, include_archived: bool = True) -> dict[str, Any] | None:
    rooms = chat_repo.list_rooms_for_user(conn, user_id, include_archived=include_archived)
    for item in rooms:
        if int(item["id"]) == int(room_id):
            return item
    return None


def count_chat_unread_for_topbar(engine: Engine | None, user_id: int) -> int:
    """Helper nhẹ không raise cho badge Topbar trong ``shell.py``."""
    try:
        eng = engine or get_recon_engine()
        with eng.connect() as conn:
            return chat_repo.count_unread_messages_for_user(conn, user_id, exclude_muted=True)
    except Exception:
        return 0


def _resolve_system_chat_sender_id(
    conn: Connection,
    recipient_user_id: int,
    sender_username: str,
) -> int:
    """Tìm người gửi hợp lệ (user theo ``sender_username`` hoặc ADMIN khác người nhận; fallback tự ghi chú)."""
    cleaned = str(sender_username or "").strip()
    if cleaned:
        uid = conn.execute(
            select(recon_user.c.ID).where(
                recon_user.c.USERNAME == cleaned,
                recon_user.c.IS_ACTIVE == "Y",
            )
        ).scalar_one_or_none()
        if uid is not None and int(uid) != int(recipient_user_id):
            return int(uid)

    admin_uid = conn.execute(
        select(recon_user.c.ID)
        .join(recon_user_role, recon_user_role.c.USER_ID == recon_user.c.ID)
        .join(recon_role, recon_role.c.ID == recon_user_role.c.ROLE_ID)
        .where(
            recon_role.c.CODE == "ADMIN",
            recon_role.c.IS_ACTIVE == "Y",
            recon_user.c.IS_ACTIVE == "Y",
            recon_user.c.ID != int(recipient_user_id),
        )
        .order_by(recon_user.c.ID.asc())
        .limit(1)
    ).scalar_one_or_none()
    if admin_uid is not None:
        return int(admin_uid)

    return int(recipient_user_id)


def send_system_chat_notification(
    engine: Engine,
    recipient_user_id: int,
    title: str,
    body: str,
    *,
    link_url: str | None = None,
    sender_username: str = "system",
) -> bool:
    """Gửi tin nhắn thông báo hệ thống qua Chat nội bộ trong transaction độc lập; không bao giờ raise."""
    try:
        target_uid = int(recipient_user_id)
        parts: list[str] = []
        if title and title.strip():
            parts.append(f"[{title.strip()}]")
        if body and body.strip():
            parts.append(body.strip())
        if link_url and link_url.strip():
            parts.append(f"Liên kết: {link_url.strip()}")
        msg_body = "\n".join(parts).strip()
        if not msg_body:
            return False

        now = utc_now_naive()
        room_id: int | None = None
        detail: dict[str, Any] | None = None
        member_ids: list[int] = []

        with engine.begin() as conn:
            active_users = chat_repo.get_active_users_by_ids(conn, [target_uid])
            if target_uid not in active_users:
                return False

            sender_id = _resolve_system_chat_sender_id(conn, target_uid, sender_username)
            if sender_id != target_uid:
                direct_key = build_direct_key(sender_id, target_uid)
                existing_room = chat_repo.get_room_by_direct_key(conn, direct_key)
                if existing_room is not None:
                    room_id = int(existing_room["ID"])
                else:
                    room_id = chat_repo.create_room(
                        conn,
                        room_type="DIRECT",
                        direct_key=direct_key,
                        created_by=sender_username[:60] if sender_username else "system",
                        now=now,
                    )
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=sender_id, member_role="MEMBER", now=now)
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=target_uid, member_role="MEMBER", now=now)
            else:
                ctx_row = (
                    conn.execute(
                        select(recon_chat_room).where(
                            and_(
                                recon_chat_room.c.ROOM_TYPE == "CONTEXT",
                                recon_chat_room.c.CONTEXT_ENTITY == "SYSTEM_NOTIFY",
                                recon_chat_room.c.CONTEXT_ID == str(target_uid),
                            )
                        )
                    )
                    .mappings()
                    .first()
                )
                if ctx_row is not None:
                    room_id = int(ctx_row["ID"])
                else:
                    room_id = chat_repo.create_room(
                        conn,
                        room_type="CONTEXT",
                        name="Thông báo hệ thống",
                        context_entity="SYSTEM_NOTIFY",
                        context_id=str(target_uid),
                        created_by=sender_username[:60] if sender_username else "system",
                        now=now,
                    )
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=target_uid, member_role="OWNER", now=now)

            msg_id = chat_repo.create_message(
                conn,
                room_id=room_id,
                sender_id=sender_id,
                body_text=msg_body,
                now=now,
            )
            if sender_id != target_uid:
                chat_repo.advance_member_read_watermark(conn, room_id, sender_id, msg_id)
            detail = chat_repo.get_message_detail(conn, msg_id)
            member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

        if room_id is not None and detail is not None:
            _publish_safely(member_ids, "message.created", {"room_id": room_id, "message": detail})
        return True
    except Exception as exc:  # noqa: BLE001 — thông báo nền không bao giờ được làm hỏng luồng chính
        logger.warning(
            "system_chat_notification_failed",
            recipient_user_id=recipient_user_id,
            error=str(exc),
        )
        return False


@service
@requires_menu("chat")
def list_chat_users(ctx: Ctx, search: str | None = None) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    with engine.connect() as conn:
        users = chat_repo.list_active_chat_users(conn, search=search)
    return ServiceResult.success({"users": users, "current_user_id": ctx.user_id})


@service
@requires_menu("chat")
def get_total_unread_count(ctx: Ctx) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    with engine.connect() as conn:
        total = chat_repo.count_unread_messages_for_user(conn, ctx.user_id, exclude_muted=True)
    return ServiceResult.success({"unread_count": total})


@service
@requires_menu("chat")
def list_my_chat_rooms(
    ctx: Ctx,
    *,
    include_archived: bool = False,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    with engine.connect() as conn:
        rooms = chat_repo.list_rooms_for_user(conn, ctx.user_id, include_archived=include_archived)
        total_unread = sum(int(r["unread_count"]) for r in rooms if not r["muted"] and not r["is_archived"])
    return ServiceResult.success(
        {
            "rooms": rooms,
            "total_unread": total_unread,
            "current_user": {
                "id": ctx.user_id,
                "username": ctx.username,
                "full_name": ctx.full_name,
                "is_admin": is_admin(ctx),
            },
        }
    )


@service
@requires_menu("chat")
def open_or_create_direct_room(
    ctx: Ctx,
    dto: ChatDirectRoomCreateDTO,
) -> ServiceResult[dict[str, Any]]:
    try:
        direct_key = build_direct_key(ctx.user_id, dto.target_user_id)
    except ChatRuleError as exc:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, str(exc)) from exc

    engine = get_recon_engine()
    created_new = False
    room_id: int

    with engine.connect() as conn:
        active_map = chat_repo.get_active_users_by_ids(conn, [dto.target_user_id])
        if dto.target_user_id not in active_map:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng mục tiêu đang hoạt động.")

    try:
        with engine.begin() as conn:
            existing = chat_repo.get_room_by_direct_key(conn, direct_key)
            if existing is not None:
                room_id = int(existing["ID"])
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=ctx.user_id, member_role="MEMBER")
                chat_repo.upsert_room_member(
                    conn, room_id=room_id, user_id=dto.target_user_id, member_role="MEMBER"
                )
            else:
                room_id = chat_repo.create_room(
                    conn,
                    room_type="DIRECT",
                    direct_key=direct_key,
                    created_by=ctx.username,
                )
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=ctx.user_id, member_role="MEMBER")
                chat_repo.upsert_room_member(
                    conn, room_id=room_id, user_id=dto.target_user_id, member_role="MEMBER"
                )
                created_new = True
    except IntegrityError:
        with engine.connect() as conn:
            existing = chat_repo.get_room_by_direct_key(conn, direct_key)
            if existing is None:
                raise
            room_id = int(existing["ID"])

    with engine.connect() as conn:
        summary = _find_room_summary(conn, ctx.user_id, room_id, include_archived=True)

    if created_new:
        _publish_safely([ctx.user_id, dto.target_user_id], "room.created", {"room_id": room_id, "room_type": "DIRECT"})

    return ServiceResult.success({"room": summary, "created": created_new})


@service
@requires_menu("chat")
def create_group_room(
    ctx: Ctx,
    dto: ChatGroupRoomCreateDTO,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    candidate_ids = [uid for uid in dto.member_user_ids if uid != ctx.user_id]
    now = utc_now_naive()

    with engine.begin() as conn:
        valid_users = chat_repo.get_active_users_by_ids(conn, candidate_ids) if candidate_ids else {}
        room_id = chat_repo.create_room(
            conn,
            room_type="GROUP",
            name=dto.name,
            description=dto.description.strip() if dto.description else None,
            created_by=ctx.username,
            now=now,
        )
        chat_repo.upsert_room_member(conn, room_id=room_id, user_id=ctx.user_id, member_role="OWNER", now=now)
        added_ids = [ctx.user_id]
        for uid in candidate_ids:
            if uid in valid_users:
                chat_repo.upsert_room_member(conn, room_id=room_id, user_id=uid, member_role="MEMBER", now=now)
                added_ids.append(uid)

        write_audit_log(
            conn,
            entity="CHAT_ROOM",
            entity_id=room_id,
            action="CREATE",
            actor=ctx.username,
            new_data={"room_type": "GROUP", "name": dto.name, "member_user_ids": added_ids},
            now=now,
        )

    with engine.connect() as conn:
        summary = _find_room_summary(conn, ctx.user_id, room_id, include_archived=True)

    _publish_safely(added_ids, "room.created", {"room_id": room_id, "room_type": "GROUP", "name": dto.name})
    return ServiceResult.success({"room": summary}, message="Đã tạo nhóm trò chuyện mới.")


@service
@requires_menu("chat")
def update_group_room(
    ctx: Ctx,
    room_id: int,
    dto: ChatGroupRoomUpdateDTO,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()

    with engine.begin() as conn:
        room, member = _require_room_member(conn, room_id, ctx)
        if str(room["ROOM_TYPE"]) != "GROUP":
            raise ServiceError(ErrorCode.CHAT_FORBIDDEN_ACTION, "Chỉ có thể cập nhật thông tin phòng nhóm.")
        if not _can_manage_room(ctx, member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Chỉ trưởng nhóm hoặc quản trị viên mới có quyền đổi tên nhóm.",
            )

        updated = chat_repo.update_room(
            conn,
            room_id,
            updated_by=ctx.username,
            name=dto.name,
            description=dto.description.strip() if dto.description is not None else None,
            expected_row_version=dto.row_version,
            now=now,
        )
        if updated == 0:
            raise ServiceError(
                ErrorCode.STALE_DATA,
                "Thông tin nhóm vừa được người khác cập nhật. Vui lòng tải lại.",
            )

        write_audit_log(
            conn,
            entity="CHAT_ROOM",
            entity_id=room_id,
            action="UPDATE",
            actor=ctx.username,
            old_data={"name": room["NAME"], "description": room["DESCRIPTION"]},
            new_data={"name": dto.name if dto.name is not None else room["NAME"], "description": dto.description},
            now=now,
        )
        member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

    with engine.connect() as conn:
        summary = _find_room_summary(conn, ctx.user_id, room_id, include_archived=True)

    _publish_safely(member_ids, "room.updated", {"room_id": room_id})
    return ServiceResult.success({"room": summary}, message="Đã cập nhật thông tin nhóm.")


@service
@requires_menu("chat")
def add_room_members(
    ctx: Ctx,
    room_id: int,
    dto: ChatRoomMembersAddDTO,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()

    with engine.begin() as conn:
        room, member = _require_room_member(conn, room_id, ctx)
        if str(room["ROOM_TYPE"]) != "GROUP":
            raise ServiceError(ErrorCode.CHAT_FORBIDDEN_ACTION, "Không thể thêm thành viên vào phòng 1-1.")
        if str(room["IS_ARCHIVED"]) == "Y":
            raise ServiceError(ErrorCode.CHAT_ROOM_ARCHIVED, "Phòng nhóm đã lưu trữ, không thể thêm thành viên.")
        if not _can_manage_room(ctx, member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Chỉ trưởng nhóm hoặc quản trị viên mới có quyền thêm thành viên.",
            )

        valid_users = chat_repo.get_active_users_by_ids(conn, dto.user_ids)
        if not valid_users:
            raise ServiceError(ErrorCode.NOT_FOUND, "Không tìm thấy người dùng hợp lệ để thêm vào nhóm.")

        added_now: list[int] = []
        for uid in dto.user_ids:
            if uid in valid_users:
                changed = chat_repo.upsert_room_member(
                    conn, room_id=room_id, user_id=uid, member_role="MEMBER", now=now
                )
                if changed:
                    added_now.append(uid)

        if added_now:
            write_audit_log(
                conn,
                entity="CHAT_ROOM",
                entity_id=room_id,
                action="ADD_MEMBERS",
                actor=ctx.username,
                new_data={"added_user_ids": added_now},
                now=now,
            )

        members = chat_repo.list_room_members(conn, room_id)
        all_member_ids = [int(m["user_id"]) for m in members]

    _publish_safely(all_member_ids, "room.members_updated", {"room_id": room_id, "added_user_ids": added_now})
    return ServiceResult.success(
        {"room_id": room_id, "members": members, "added_user_ids": added_now},
        message="Đã cập nhật danh sách thành viên nhóm.",
    )


@service
@requires_menu("chat")
def remove_room_member(
    ctx: Ctx,
    room_id: int,
    target_user_id: int,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()
    target_uid = int(target_user_id)

    with engine.begin() as conn:
        room, actor_member = _require_room_member(conn, room_id, ctx)
        if str(room["ROOM_TYPE"]) != "GROUP":
            raise ServiceError(ErrorCode.CHAT_FORBIDDEN_ACTION, "Không thể gỡ thành viên khỏi phòng 1-1.")

        is_self = target_uid == ctx.user_id
        if not is_self and not _can_manage_room(ctx, actor_member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Chỉ trưởng nhóm hoặc quản trị viên mới có quyền gỡ thành viên khác.",
            )

        target_member = chat_repo.get_active_member(conn, room_id, target_uid)
        if target_member is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "Người dùng không còn là thành viên của nhóm.")

        chat_repo.mark_member_left(conn, room_id, target_uid, now=now)
        remaining = chat_repo.list_room_members(conn, room_id)

        # Nếu trưởng nhóm cuối cùng rời đi, tự động chuyển quyền OWNER cho thành viên lâu nhất còn lại
        if str(target_member["MEMBER_ROLE"]) == "OWNER" and remaining:
            has_owner = any(m["member_role"] == "OWNER" for m in remaining)
            if not has_owner:
                new_owner_uid = int(remaining[0]["user_id"])
                chat_repo.promote_member_role(conn, room_id, new_owner_uid, "OWNER")
                remaining = chat_repo.list_room_members(conn, room_id)

        write_audit_log(
            conn,
            entity="CHAT_ROOM",
            entity_id=room_id,
            action="LEAVE_ROOM" if is_self else "REMOVE_MEMBER",
            actor=ctx.username,
            new_data={"target_user_id": target_uid},
            now=now,
        )
        notify_ids = [int(m["user_id"]) for m in remaining] + [target_uid]

    _publish_safely(notify_ids, "room.members_updated", {"room_id": room_id, "removed_user_id": target_uid})
    return ServiceResult.success(
        {"room_id": room_id, "members": remaining, "removed_user_id": target_uid},
        message="Đã rời nhóm trò chuyện." if is_self else "Đã gỡ thành viên khỏi nhóm.",
    )


@service
@requires_menu("chat")
def archive_room(
    ctx: Ctx,
    room_id: int,
    *,
    archived: bool = True,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()

    with engine.begin() as conn:
        room, member = _require_room_member(conn, room_id, ctx)
        if str(room["ROOM_TYPE"]) != "GROUP":
            raise ServiceError(ErrorCode.CHAT_FORBIDDEN_ACTION, "Chỉ có thể lưu trữ phòng nhóm.")
        if not _can_manage_room(ctx, member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Chỉ trưởng nhóm hoặc quản trị viên mới có quyền lưu trữ nhóm.",
            )

        chat_repo.update_room(
            conn,
            room_id,
            updated_by=ctx.username,
            is_archived="Y" if archived else "N",
            now=now,
        )
        write_audit_log(
            conn,
            entity="CHAT_ROOM",
            entity_id=room_id,
            action="ARCHIVE" if archived else "UNARCHIVE",
            actor=ctx.username,
            old_data={"is_archived": str(room["IS_ARCHIVED"]) == "Y"},
            new_data={"is_archived": archived},
            now=now,
        )
        member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

    with engine.connect() as conn:
        summary = _find_room_summary(conn, ctx.user_id, room_id, include_archived=True)

    _publish_safely(member_ids, "room.updated", {"room_id": room_id, "is_archived": archived})
    return ServiceResult.success(
        {"room": summary},
        message="Đã lưu trữ nhóm trò chuyện." if archived else "Đã mở lại nhóm trò chuyện.",
    )


@service
@requires_menu("chat")
def toggle_room_mute(
    ctx: Ctx,
    room_id: int,
    *,
    muted: bool,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    with engine.begin() as conn:
        _require_room_member(conn, room_id, ctx)
        chat_repo.update_member_mute(conn, room_id, ctx.user_id, muted)
        total_unread = chat_repo.count_unread_messages_for_user(conn, ctx.user_id, exclude_muted=True)

    _publish_safely(
        [ctx.user_id],
        "room.updated",
        {"room_id": room_id, "muted": muted, "total_unread": total_unread},
    )
    return ServiceResult.success(
        {"room_id": room_id, "muted": muted, "total_unread": total_unread},
        message="Đã tắt thông báo phòng." if muted else "Đã bật thông báo phòng.",
    )


@service
@requires_menu("chat")
def list_room_messages(
    ctx: Ctx,
    room_id: int,
    *,
    before_id: int | None = None,
    after_id: int | None = None,
    search: str | None = None,
    limit: int | None = None,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    eff_limit = clamp_page_limit(limit)
    with engine.connect() as conn:
        _require_room_member(conn, room_id, ctx)
        page = chat_repo.list_messages_cursor(
            conn,
            room_id,
            before_id=before_id,
            after_id=after_id,
            search=search,
            limit=eff_limit,
        )
    return ServiceResult.success({"room_id": room_id, **page})


@service
@requires_menu("chat")
def send_chat_message(
    ctx: Ctx,
    room_id: int,
    dto: ChatMessageSendDTO,
    *,
    files: list[dict[str, Any]] | None = None,
) -> ServiceResult[dict[str, Any]]:
    file_items = list(files or [])
    body_text = (dto.body_text or "").strip()
    if not body_text and not file_items:
        raise ServiceError(ErrorCode.VALIDATION_ERROR, "Vui lòng nhập nội dung tin nhắn hoặc chọn tệp đính kèm.")
    if len(file_items) > MAX_ATTACHMENTS_PER_MESSAGE:
        raise ServiceError(
            ErrorCode.VALIDATION_ERROR,
            f"Mỗi tin nhắn chỉ hỗ trợ tối đa {MAX_ATTACHMENTS_PER_MESSAGE} tệp đính kèm.",
        )

    settings = get_settings()
    max_mb = max(1, int(settings.CHAT_MAX_ATTACHMENT_MB))

    # Bước 1: Kiểm duyệt toàn bộ tệp trước khi ghi đĩa hoặc mở transaction
    prepared_files: list[dict[str, Any]] = []
    for idx, fitem in enumerate(file_items, start=1):
        orig_name = str(fitem.get("filename") or "").strip()
        raw_bytes = fitem.get("data")
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raise ServiceError(ErrorCode.VALIDATION_ERROR, "Dữ liệu tệp đính kèm không hợp lệ.")
        data_bytes = bytes(raw_bytes)
        try:
            ext = validate_chat_attachment(orig_name, len(data_bytes), max_mb=max_mb)
        except ChatRuleError as exc:
            msg = str(exc)
            if "bị chặn" in msg:
                raise ServiceError(ErrorCode.CHAT_FILE_BLOCKED, msg) from exc
            if "vượt quá giới hạn" in msg:
                raise ServiceError(ErrorCode.FILE_TOO_LARGE, msg) from exc
            raise ServiceError(ErrorCode.VALIDATION_ERROR, msg) from exc
        safe_name = sanitize_chat_filename(orig_name, index=idx)
        target_path = resolve_confined_chat_path(settings.storage_dir, room_id, safe_name)
        prepared_files.append(
            {
                "file_name": Path(orig_name.replace("\\", "/")).name.strip(),
                "file_ext": ext,
                "file_size_bytes": len(data_bytes),
                "file_sha256": hashlib.sha256(data_bytes).hexdigest(),
                "target_path": target_path,
                "data": data_bytes,
            }
        )

    engine = get_recon_engine()
    now = utc_now_naive()

    # Bước 2: Kiểm tra quyền phòng & reply trước khi ghi file vật lý
    with engine.connect() as conn:
        room, _ = _require_room_member(conn, room_id, ctx)
        if str(room["IS_ARCHIVED"]) == "Y":
            raise ServiceError(ErrorCode.CHAT_ROOM_ARCHIVED, "Phòng nhóm đã lưu trữ, không thể gửi tin nhắn mới.")
        if dto.reply_to_msg_id is not None:
            reply_msg = chat_repo.get_message_raw(conn, dto.reply_to_msg_id)
            if reply_msg is None or int(reply_msg["ROOM_ID"]) != int(room_id):
                raise ServiceError(
                    ErrorCode.CHAT_MESSAGE_NOT_FOUND,
                    "Tin nhắn được trả lời không tồn tại trong phòng này.",
                )

    # Bước 3: Lưu tệp ra storage/chat/room_<id>/ (dọn dẹp nếu transaction DB thất bại)
    written_paths: list[Path] = []
    att_records: list[dict[str, Any]] = []
    try:
        for pf in prepared_files:
            target: Path = pf["target_path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(pf["data"])
            written_paths.append(target)
            att_records.append(
                {
                    "file_name": pf["file_name"],
                    "file_ext": pf["file_ext"],
                    "file_size_bytes": pf["file_size_bytes"],
                    "file_sha256": pf["file_sha256"],
                    "storage_path": str(target),
                }
            )

        with engine.begin() as conn:
            # Kiểm tra lại trạng thái thành viên & lưu trữ bên trong transaction chống race
            room, _ = _require_room_member(conn, room_id, ctx)
            if str(room["IS_ARCHIVED"]) == "Y":
                raise ServiceError(
                    ErrorCode.CHAT_ROOM_ARCHIVED, "Phòng nhóm đã lưu trữ, không thể gửi tin nhắn mới."
                )
            msg_id = chat_repo.create_message(
                conn,
                room_id=room_id,
                sender_id=ctx.user_id,
                body_text=body_text,
                reply_to_msg_id=dto.reply_to_msg_id,
                mentions=dto.mentions,
                context_refs=dto.context_refs,
                now=now,
            )
            if att_records:
                chat_repo.create_attachments(
                    conn,
                    message_id=msg_id,
                    room_id=room_id,
                    records=att_records,
                    created_by=ctx.username,
                    now=now,
                )
            chat_repo.advance_member_read_watermark(conn, room_id, ctx.user_id, msg_id)
            detail = chat_repo.get_message_detail(conn, msg_id)
            member_ids = chat_repo.list_active_member_user_ids(conn, room_id)
    except Exception:
        for path in written_paths:
            try:
                if path.exists():
                    path.unlink()
            except OSError:
                pass
        raise

    if detail is not None:
        _publish_safely(member_ids, "message.created", {"room_id": room_id, "message": detail})

    return ServiceResult.success({"message": detail})


@service
@requires_menu("chat")
def edit_chat_message(
    ctx: Ctx,
    message_id: int,
    dto: ChatMessageEditDTO,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()

    with engine.begin() as conn:
        raw = chat_repo.get_message_raw(conn, message_id)
        if raw is None:
            raise ServiceError(ErrorCode.CHAT_MESSAGE_NOT_FOUND, "Không tìm thấy tin nhắn.")
        room_id = int(raw["ROOM_ID"])
        room, _ = _require_room_member(conn, room_id, ctx)
        if str(room["IS_ARCHIVED"]) == "Y":
            raise ServiceError(ErrorCode.CHAT_ROOM_ARCHIVED, "Phòng nhóm đã lưu trữ, không thể sửa tin nhắn.")
        if int(raw["SENDER_ID"]) != ctx.user_id:
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Bạn chỉ có thể chỉnh sửa tin nhắn do chính mình gửi.",
            )
        if raw["DELETED_AT"] is not None:
            raise ServiceError(ErrorCode.CHAT_FORBIDDEN_ACTION, "Không thể sửa tin nhắn đã thu hồi.")

        chat_repo.update_message_body(conn, message_id, dto.body_text, now=now)
        detail = chat_repo.get_message_detail(conn, message_id)
        member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

    if detail is not None:
        _publish_safely(member_ids, "message.updated", {"room_id": room_id, "message": detail})

    return ServiceResult.success({"message": detail}, message="Đã cập nhật tin nhắn.")


@service
@requires_menu("chat")
def soft_delete_chat_message(
    ctx: Ctx,
    message_id: int,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    now = utc_now_naive()

    with engine.begin() as conn:
        raw = chat_repo.get_message_raw(conn, message_id)
        if raw is None:
            raise ServiceError(ErrorCode.CHAT_MESSAGE_NOT_FOUND, "Không tìm thấy tin nhắn.")
        room_id = int(raw["ROOM_ID"])
        _, member = _require_room_member(conn, room_id, ctx)

        is_sender = int(raw["SENDER_ID"]) == ctx.user_id
        if not is_sender and not _can_manage_room(ctx, member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Bạn chỉ có thể thu hồi tin nhắn của chính mình hoặc khi là trưởng nhóm.",
            )
        if raw["DELETED_AT"] is not None:
            detail = chat_repo.get_message_detail(conn, message_id)
            return ServiceResult.success({"message": detail})

        chat_repo.soft_delete_message(conn, message_id, now=now)
        write_audit_log(
            conn,
            entity="CHAT_MESSAGE",
            entity_id=message_id,
            action="RECALL",
            actor=ctx.username,
            new_data={"room_id": room_id, "sender_id": int(raw["SENDER_ID"])},
            now=now,
        )
        detail = chat_repo.get_message_detail(conn, message_id)
        member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

    if detail is not None:
        _publish_safely(member_ids, "message.deleted", {"room_id": room_id, "message": detail})

    return ServiceResult.success({"message": detail}, message="Đã thu hồi tin nhắn.")


@service
@requires_menu("chat")
def mark_room_read(
    ctx: Ctx,
    room_id: int,
    dto: ChatMarkReadDTO | None = None,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    advanced = 0
    peer_ids: list[int] = []
    with engine.begin() as conn:
        room, _ = _require_room_member(conn, room_id, ctx)
        target_msg_id = (
            dto.last_read_msg_id
            if (dto is not None and dto.last_read_msg_id is not None)
            else (int(room["LAST_MESSAGE_ID"]) if room["LAST_MESSAGE_ID"] is not None else None)
        )
        if target_msg_id is not None:
            advanced = chat_repo.advance_member_read_watermark(conn, room_id, ctx.user_id, target_msg_id)
        total_unread = chat_repo.count_unread_messages_for_user(conn, ctx.user_id, exclude_muted=True)
        if advanced > 0 and target_msg_id is not None:
            peer_ids = [uid for uid in chat_repo.list_active_member_user_ids(conn, room_id) if uid != ctx.user_id]

    _publish_safely(
        [ctx.user_id],
        "room.read",
        {"room_id": room_id, "last_read_msg_id": target_msg_id, "total_unread": total_unread},
    )
    if peer_ids and target_msg_id is not None:
        _publish_safely(
            peer_ids,
            "room.seen",
            {"room_id": room_id, "user_id": ctx.user_id, "last_read_msg_id": target_msg_id},
        )
    return ServiceResult.success(
        {"room_id": room_id, "last_read_msg_id": target_msg_id, "total_unread": total_unread}
    )


@service
@requires_menu("chat")
def get_chat_attachment_for_download(
    ctx: Ctx,
    attachment_id: int,
) -> ServiceResult[dict[str, Any]]:
    engine = get_recon_engine()
    with engine.connect() as conn:
        att = chat_repo.get_attachment_by_id(conn, attachment_id)
        if att is None:
            raise ServiceError(ErrorCode.CHAT_ATTACHMENT_NOT_FOUND, "Không tìm thấy tệp đính kèm.")
        _require_room_member(conn, int(att["ROOM_ID"]), ctx)
        if att["PURGED_AT"] is not None or not att["STORAGE_PATH"]:
            raise ServiceError(ErrorCode.CHAT_FILE_PURGED, "Tệp đính kèm này đã bị xóa theo yêu cầu.")

    return ServiceResult.success(
        {
            "id": int(att["ID"]),
            "room_id": int(att["ROOM_ID"]),
            "message_id": int(att["MESSAGE_ID"]),
            "file_name": str(att["FILE_NAME"]),
            "file_ext": str(att["FILE_EXT"]),
            "file_size_bytes": int(att["FILE_SIZE_BYTES"] or 0),
            "storage_path": str(att["STORAGE_PATH"]),
        }
    )


@service
@requires_menu("chat")
def purge_chat_attachment(
    ctx: Ctx,
    attachment_id: int,
) -> ServiceResult[dict[str, Any]]:
    """Chủ động xóa tệp đính kèm (Spec 04 — chỉ xóa khi user yêu cầu + ghi audit)."""
    engine = get_recon_engine()
    now = utc_now_naive()
    settings = get_settings()
    storage_path_to_remove: str | None = None

    with engine.begin() as conn:
        att = chat_repo.get_attachment_by_id(conn, attachment_id)
        if att is None:
            raise ServiceError(ErrorCode.CHAT_ATTACHMENT_NOT_FOUND, "Không tìm thấy tệp đính kèm.")
        room_id = int(att["ROOM_ID"])
        _, member = _require_room_member(conn, room_id, ctx)

        is_owner_file = str(att["CREATED_BY"]) == ctx.username
        if not is_owner_file and not _can_manage_room(ctx, member):
            raise ServiceError(
                ErrorCode.CHAT_FORBIDDEN_ACTION,
                "Chỉ người gửi tệp, trưởng nhóm hoặc quản trị viên mới được xóa tệp đính kèm.",
            )
        if att["PURGED_AT"] is not None:
            raise ServiceError(ErrorCode.CHAT_FILE_PURGED, "Tệp đính kèm này đã được xóa trước đó.")

        storage_path_to_remove = str(att["STORAGE_PATH"]) if att["STORAGE_PATH"] else None
        chat_repo.mark_attachment_purged(conn, attachment_id, purged_by=ctx.username, now=now)
        write_audit_log(
            conn,
            entity="CHAT_ATTACHMENT",
            entity_id=attachment_id,
            action="PURGE",
            actor=ctx.username,
            old_data={"file_name": str(att["FILE_NAME"]), "room_id": room_id},
            new_data={"purged_by": ctx.username},
            now=now,
        )
        member_ids = chat_repo.list_active_member_user_ids(conn, room_id)

    # Xóa file vật lý sau khi transaction đã commit (confine trong storage_dir)
    if storage_path_to_remove:
        try:
            resolved = Path(storage_path_to_remove).resolve()
            allowed_root = settings.storage_dir.resolve()
            if resolved.is_relative_to(allowed_root) and resolved.is_file():
                resolved.unlink()
        except OSError as exc:
            logger.warning("chat_attachment_unlink_failed", attachment_id=attachment_id, error=str(exc))

    _publish_safely(
        member_ids,
        "attachment.purged",
        {
            "room_id": room_id,
            "message_id": int(att["MESSAGE_ID"]),
            "attachment_id": attachment_id,
            "purged_by": ctx.username,
        },
    )
    return ServiceResult.success(
        {"attachment_id": attachment_id, "room_id": room_id, "purged_by": ctx.username},
        message="Đã xóa tệp đính kèm theo yêu cầu.",
    )
