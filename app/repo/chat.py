"""Repository SQLAlchemy Core cho Chat nội bộ GĐ1 (Task 131).

Tuân thủ:
- 100% SQLAlchemy Core, tương thích SQLite & Oracle (không dùng tính năng riêng dialect).
- 0 N+1 query:
  - ``list_rooms_for_user`` chỉ chạy tối đa 3 truy vấn cố định bất kể số phòng.
  - ``list_messages_cursor`` chỉ chạy tối đa 2 truy vấn cố định bất kể số tin nhắn.
  - ``count_unread_messages_for_user`` chỉ chạy 1 câu truy vấn tổng hợp cho badge Topbar.
- Sử dụng ``pk_from_insert`` & ``chunked_ints`` dùng chung từ ``app.db.helpers``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, and_, desc, func, or_, select, update

from app.core.time import to_iso, utc_now_naive
from app.db.helpers import chunked_ints, pk_from_insert
from app.db.metadata import (
    recon_chat_attachment,
    recon_chat_member,
    recon_chat_message,
    recon_chat_room,
    recon_user,
)


def list_active_chat_users(
    conn: Connection,
    *,
    search: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Danh sách người dùng đang hoạt động để chọn mở chat 1-1 hoặc thêm vào nhóm (không lộ bí mật)."""
    stmt = (
        select(
            recon_user.c.ID,
            recon_user.c.USERNAME,
            recon_user.c.FULL_NAME,
            recon_user.c.EMAIL,
        )
        .where(recon_user.c.IS_ACTIVE == "Y")
        .order_by(recon_user.c.FULL_NAME.asc(), recon_user.c.USERNAME.asc())
        .limit(max(1, min(int(limit), 500)))
    )
    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(recon_user.c.USERNAME).like(pattern),
                func.lower(recon_user.c.FULL_NAME).like(pattern),
                func.lower(func.coalesce(recon_user.c.EMAIL, "")).like(pattern),
            )
        )
    rows = conn.execute(stmt).mappings().all()
    return [
        {
            "id": int(r["ID"]),
            "username": str(r["USERNAME"]),
            "full_name": str(r["FULL_NAME"] or r["USERNAME"]),
            "email": str(r["EMAIL"]) if r["EMAIL"] else None,
        }
        for r in rows
    ]


def get_active_users_by_ids(conn: Connection, user_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Nạp thông tin cơ bản của tập user_id đang hoạt động theo lô an toàn Oracle IN."""
    result: dict[int, dict[str, Any]] = {}
    for chunk in chunked_ints(user_ids):
        rows = (
            conn.execute(
                select(
                    recon_user.c.ID,
                    recon_user.c.USERNAME,
                    recon_user.c.FULL_NAME,
                    recon_user.c.IS_ACTIVE,
                ).where(recon_user.c.ID.in_(chunk))
            )
            .mappings()
            .all()
        )
        for r in rows:
            if str(r["IS_ACTIVE"]) == "Y":
                uid = int(r["ID"])
                result[uid] = {
                    "id": uid,
                    "username": str(r["USERNAME"]),
                    "full_name": str(r["FULL_NAME"] or r["USERNAME"]),
                }
    return result


def get_room_by_id(conn: Connection, room_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        select(recon_chat_room).where(recon_chat_room.c.ID == int(room_id))
    ).mappings().first()
    return dict(row) if row is not None else None


def get_room_by_direct_key(conn: Connection, direct_key: str) -> dict[str, Any] | None:
    row = conn.execute(
        select(recon_chat_room).where(recon_chat_room.c.DIRECT_KEY == direct_key)
    ).mappings().first()
    return dict(row) if row is not None else None


def create_room(
    conn: Connection,
    *,
    room_type: str,
    created_by: str,
    direct_key: str | None = None,
    name: str | None = None,
    description: str | None = None,
    context_entity: str | None = None,
    context_id: str | None = None,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        recon_chat_room.insert().values(
            ROOM_TYPE=room_type,
            DIRECT_KEY=direct_key,
            NAME=name,
            DESCRIPTION=description,
            CONTEXT_ENTITY=context_entity,
            CONTEXT_ID=context_id,
            LAST_MESSAGE_ID=None,
            LAST_MESSAGE_AT=None,
            IS_ARCHIVED="N",
            CREATED_BY=created_by,
            CREATED_AT=ts,
            UPDATED_BY=created_by,
            UPDATED_AT=ts,
            ROW_VERSION=1,
        )
    )
    return pk_from_insert(res)


def update_room(
    conn: Connection,
    room_id: int,
    *,
    updated_by: str,
    name: str | None = None,
    description: str | None = None,
    is_archived: str | None = None,
    expected_row_version: int | None = None,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    values: dict[str, Any] = {
        "UPDATED_BY": updated_by,
        "UPDATED_AT": ts,
        "ROW_VERSION": recon_chat_room.c.ROW_VERSION + 1,
    }
    if name is not None:
        values["NAME"] = name
    if description is not None:
        values["DESCRIPTION"] = description
    if is_archived is not None:
        values["IS_ARCHIVED"] = is_archived

    conds = [recon_chat_room.c.ID == int(room_id)]
    if expected_row_version is not None:
        conds.append(recon_chat_room.c.ROW_VERSION == int(expected_row_version))
    res = conn.execute(update(recon_chat_room).where(and_(*conds)).values(**values))
    return int(res.rowcount or 0)


def get_active_member(conn: Connection, room_id: int, user_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_chat_member).where(
                and_(
                    recon_chat_member.c.ROOM_ID == int(room_id),
                    recon_chat_member.c.USER_ID == int(user_id),
                    recon_chat_member.c.LEFT_AT.is_(None),
                )
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def upsert_room_member(
    conn: Connection,
    *,
    room_id: int,
    user_id: int,
    member_role: str = "MEMBER",
    now: datetime | None = None,
) -> bool:
    """Thêm thành viên mới hoặc kích hoạt lại thành viên từng rời phòng. Trả True nếu có thay đổi."""
    ts = now or utc_now_naive()
    existing = (
        conn.execute(
            select(recon_chat_member).where(
                and_(
                    recon_chat_member.c.ROOM_ID == int(room_id),
                    recon_chat_member.c.USER_ID == int(user_id),
                )
            )
        )
        .mappings()
        .first()
    )
    if existing is None:
        conn.execute(
            recon_chat_member.insert().values(
                ROOM_ID=int(room_id),
                USER_ID=int(user_id),
                MEMBER_ROLE=member_role,
                LAST_READ_MSG_ID=None,
                MUTED_YN="N",
                JOINED_AT=ts,
                LEFT_AT=None,
            )
        )
        return True
    if existing["LEFT_AT"] is not None:
        conn.execute(
            update(recon_chat_member)
            .where(recon_chat_member.c.ID == int(existing["ID"]))
            .values(MEMBER_ROLE=member_role, JOINED_AT=ts, LEFT_AT=None)
        )
        return True
    return False


def mark_member_left(
    conn: Connection,
    room_id: int,
    user_id: int,
    *,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        update(recon_chat_member)
        .where(
            and_(
                recon_chat_member.c.ROOM_ID == int(room_id),
                recon_chat_member.c.USER_ID == int(user_id),
                recon_chat_member.c.LEFT_AT.is_(None),
            )
        )
        .values(LEFT_AT=ts)
    )
    return int(res.rowcount or 0)


def promote_member_role(conn: Connection, room_id: int, user_id: int, member_role: str) -> None:
    conn.execute(
        update(recon_chat_member)
        .where(
            and_(
                recon_chat_member.c.ROOM_ID == int(room_id),
                recon_chat_member.c.USER_ID == int(user_id),
                recon_chat_member.c.LEFT_AT.is_(None),
            )
        )
        .values(MEMBER_ROLE=member_role)
    )


def list_room_members(conn: Connection, room_id: int) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            select(
                recon_chat_member.c.USER_ID,
                recon_chat_member.c.MEMBER_ROLE,
                recon_chat_member.c.LAST_READ_MSG_ID,
                recon_chat_member.c.MUTED_YN,
                recon_chat_member.c.JOINED_AT,
                recon_user.c.USERNAME,
                recon_user.c.FULL_NAME,
            )
            .select_from(
                recon_chat_member.join(recon_user, recon_user.c.ID == recon_chat_member.c.USER_ID)
            )
            .where(
                and_(
                    recon_chat_member.c.ROOM_ID == int(room_id),
                    recon_chat_member.c.LEFT_AT.is_(None),
                )
            )
            .order_by(recon_chat_member.c.JOINED_AT.asc(), recon_chat_member.c.ID.asc())
        )
        .mappings()
        .all()
    )
    return [
        {
            "user_id": int(r["USER_ID"]),
            "username": str(r["USERNAME"]),
            "full_name": str(r["FULL_NAME"] or r["USERNAME"]),
            "member_role": str(r["MEMBER_ROLE"]),
            "last_read_msg_id": int(r["LAST_READ_MSG_ID"]) if r["LAST_READ_MSG_ID"] is not None else None,
            "muted": str(r["MUTED_YN"]) == "Y",
            "joined_at": to_iso(r["JOINED_AT"]),
        }
        for r in rows
    ]


def list_active_member_user_ids(conn: Connection, room_id: int) -> list[int]:
    rows = conn.execute(
        select(recon_chat_member.c.USER_ID).where(
            and_(
                recon_chat_member.c.ROOM_ID == int(room_id),
                recon_chat_member.c.LEFT_AT.is_(None),
            )
        )
    ).scalars().all()
    return [int(uid) for uid in rows]


def update_member_mute(conn: Connection, room_id: int, user_id: int, muted: bool) -> int:
    res = conn.execute(
        update(recon_chat_member)
        .where(
            and_(
                recon_chat_member.c.ROOM_ID == int(room_id),
                recon_chat_member.c.USER_ID == int(user_id),
                recon_chat_member.c.LEFT_AT.is_(None),
            )
        )
        .values(MUTED_YN="Y" if muted else "N")
    )
    return int(res.rowcount or 0)


def advance_member_read_watermark(
    conn: Connection,
    room_id: int,
    user_id: int,
    msg_id: int,
) -> int:
    """Đẩy ``LAST_READ_MSG_ID`` tăng đơn điệu (không bao giờ lùi watermark cũ)."""
    target_id = int(msg_id)
    res = conn.execute(
        update(recon_chat_member)
        .where(
            and_(
                recon_chat_member.c.ROOM_ID == int(room_id),
                recon_chat_member.c.USER_ID == int(user_id),
                recon_chat_member.c.LEFT_AT.is_(None),
                or_(
                    recon_chat_member.c.LAST_READ_MSG_ID.is_(None),
                    recon_chat_member.c.LAST_READ_MSG_ID < target_id,
                ),
            )
        )
        .values(LAST_READ_MSG_ID=target_id)
    )
    return int(res.rowcount or 0)


def _serialize_attachment(row: Any) -> dict[str, Any]:
    att_id = int(row["ID"])
    purged_at = row["PURGED_AT"]
    return {
        "id": att_id,
        "message_id": int(row["MESSAGE_ID"]),
        "room_id": int(row["ROOM_ID"]),
        "file_name": str(row["FILE_NAME"]),
        "file_ext": str(row["FILE_EXT"]),
        "file_size_bytes": int(row["FILE_SIZE_BYTES"] or 0),
        "is_purged": purged_at is not None,
        "purged_at": to_iso(purged_at),
        "purged_by": str(row["PURGED_BY"]) if row["PURGED_BY"] else None,
        "download_url": None if purged_at is not None else f"/download/chat-attachment/{att_id}",
        "created_by": str(row["CREATED_BY"]),
        "created_at": to_iso(row["CREATED_AT"]),
    }


def list_rooms_for_user(
    conn: Connection,
    user_id: int,
    *,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    """Tải toàn bộ phòng chat của user trong đúng 3 truy vấn cố định (0 N+1)."""
    uid = int(user_id)
    last_msg = recon_chat_message.alias("last_msg")
    last_sender = recon_user.alias("last_sender")

    conds = [
        recon_chat_member.c.USER_ID == uid,
        recon_chat_member.c.LEFT_AT.is_(None),
    ]
    if not include_archived:
        conds.append(recon_chat_room.c.IS_ARCHIVED == "N")

    sort_ts = func.coalesce(recon_chat_room.c.LAST_MESSAGE_AT, recon_chat_room.c.CREATED_AT)
    stmt = (
        select(
            recon_chat_room.c.ID.label("room_id"),
            recon_chat_room.c.ROOM_TYPE,
            recon_chat_room.c.DIRECT_KEY,
            recon_chat_room.c.NAME,
            recon_chat_room.c.DESCRIPTION,
            recon_chat_room.c.CONTEXT_ENTITY,
            recon_chat_room.c.CONTEXT_ID,
            recon_chat_room.c.LAST_MESSAGE_ID,
            recon_chat_room.c.LAST_MESSAGE_AT,
            recon_chat_room.c.IS_ARCHIVED,
            recon_chat_room.c.CREATED_BY,
            recon_chat_room.c.CREATED_AT,
            recon_chat_room.c.ROW_VERSION,
            recon_chat_member.c.MEMBER_ROLE,
            recon_chat_member.c.LAST_READ_MSG_ID,
            recon_chat_member.c.MUTED_YN,
            last_msg.c.BODY_TEXT.label("last_body"),
            last_msg.c.DELETED_AT.label("last_deleted_at"),
            last_msg.c.SENDER_ID.label("last_sender_id"),
            last_sender.c.USERNAME.label("last_sender_username"),
            last_sender.c.FULL_NAME.label("last_sender_name"),
        )
        .select_from(
            recon_chat_member.join(recon_chat_room, recon_chat_room.c.ID == recon_chat_member.c.ROOM_ID)
            .outerjoin(last_msg, last_msg.c.ID == recon_chat_room.c.LAST_MESSAGE_ID)
            .outerjoin(last_sender, last_sender.c.ID == last_msg.c.SENDER_ID)
        )
        .where(and_(*conds))
        .order_by(desc(sort_ts), desc(recon_chat_room.c.ID))
    )
    room_rows = conn.execute(stmt).mappings().all()
    if not room_rows:
        return []

    room_ids = [int(r["room_id"]) for r in room_rows]

    # Query 2: Đếm tin chưa đọc theo lô GROUP BY ROOM_ID
    unread_by_room: dict[int, int] = {}
    for chunk in chunked_ints(room_ids):
        unread_rows = (
            conn.execute(
                select(
                    recon_chat_message.c.ROOM_ID,
                    func.count(recon_chat_message.c.ID).label("cnt"),
                )
                .select_from(
                    recon_chat_message.join(
                        recon_chat_member,
                        and_(
                            recon_chat_member.c.ROOM_ID == recon_chat_message.c.ROOM_ID,
                            recon_chat_member.c.USER_ID == uid,
                            recon_chat_member.c.LEFT_AT.is_(None),
                        ),
                    )
                )
                .where(
                    and_(
                        recon_chat_message.c.ROOM_ID.in_(chunk),
                        recon_chat_message.c.DELETED_AT.is_(None),
                        recon_chat_message.c.SENDER_ID != uid,
                        recon_chat_message.c.ID > func.coalesce(recon_chat_member.c.LAST_READ_MSG_ID, 0),
                    )
                )
                .group_by(recon_chat_message.c.ROOM_ID)
            )
            .all()
        )
        for rid, cnt in unread_rows:
            unread_by_room[int(rid)] = int(cnt or 0)

    # Query 3: Nạp thành viên hoạt động của toàn bộ phòng theo lô IN(...)
    members_by_room: dict[int, list[dict[str, Any]]] = {rid: [] for rid in room_ids}
    for chunk in chunked_ints(room_ids):
        mem_rows = (
            conn.execute(
                select(
                    recon_chat_member.c.ROOM_ID,
                    recon_chat_member.c.USER_ID,
                    recon_chat_member.c.MEMBER_ROLE,
                    recon_chat_member.c.LAST_READ_MSG_ID,
                    recon_chat_member.c.JOINED_AT,
                    recon_user.c.USERNAME,
                    recon_user.c.FULL_NAME,
                )
                .select_from(
                    recon_chat_member.join(recon_user, recon_user.c.ID == recon_chat_member.c.USER_ID)
                )
                .where(
                    and_(
                        recon_chat_member.c.ROOM_ID.in_(chunk),
                        recon_chat_member.c.LEFT_AT.is_(None),
                    )
                )
                .order_by(recon_chat_member.c.JOINED_AT.asc(), recon_chat_member.c.ID.asc())
            )
            .mappings()
            .all()
        )
        for mr in mem_rows:
            rid = int(mr["ROOM_ID"])
            members_by_room.setdefault(rid, []).append(
                {
                    "user_id": int(mr["USER_ID"]),
                    "username": str(mr["USERNAME"]),
                    "full_name": str(mr["FULL_NAME"] or mr["USERNAME"]),
                    "member_role": str(mr["MEMBER_ROLE"]),
                    "last_read_msg_id": int(mr["LAST_READ_MSG_ID"]) if mr["LAST_READ_MSG_ID"] is not None else None,
                    "joined_at": to_iso(mr["JOINED_AT"]),
                }
            )

    items: list[dict[str, Any]] = []
    for r in room_rows:
        rid = int(r["room_id"])
        room_type = str(r["ROOM_TYPE"])
        members = members_by_room.get(rid, [])
        display_name = str(r["NAME"] or "")
        peer: dict[str, Any] | None = None
        if room_type == "DIRECT":
            other = next((m for m in members if m["user_id"] != uid), None)
            if other is not None:
                peer = other
                display_name = other["full_name"] or other["username"]
            elif not display_name:
                display_name = "Cuộc trò chuyện trực tiếp"
        elif not display_name:
            display_name = f"Nhóm #{rid}"

        last_preview = ""
        if r["LAST_MESSAGE_ID"] is not None:
            if r["last_deleted_at"] is not None:
                last_preview = "Tin nhắn đã được thu hồi"
            else:
                body = str(r["last_body"] or "").strip()
                last_preview = body if body else "[Tệp đính kèm]"

        items.append(
            {
                "id": rid,
                "room_type": room_type,
                "name": str(r["NAME"]) if r["NAME"] is not None else None,
                "display_name": display_name,
                "description": str(r["DESCRIPTION"]) if r["DESCRIPTION"] is not None else None,
                "context_entity": str(r["CONTEXT_ENTITY"]) if r["CONTEXT_ENTITY"] else None,
                "context_id": str(r["CONTEXT_ID"]) if r["CONTEXT_ID"] else None,
                "is_archived": str(r["IS_ARCHIVED"]) == "Y",
                "member_role": str(r["MEMBER_ROLE"]),
                "muted": str(r["MUTED_YN"]) == "Y",
                "last_read_msg_id": int(r["LAST_READ_MSG_ID"]) if r["LAST_READ_MSG_ID"] is not None else None,
                "last_message_id": int(r["LAST_MESSAGE_ID"]) if r["LAST_MESSAGE_ID"] is not None else None,
                "last_message_at": to_iso(r["LAST_MESSAGE_AT"]),
                "last_message_preview": last_preview,
                "last_sender_id": int(r["last_sender_id"]) if r["last_sender_id"] is not None else None,
                "last_sender_name": str(r["last_sender_name"] or r["last_sender_username"] or "")
                if r["last_sender_id"] is not None
                else None,
                "unread_count": unread_by_room.get(rid, 0),
                "member_count": len(members),
                "members": members,
                "peer": peer,
                "row_version": int(r["ROW_VERSION"] or 1),
                "created_by": str(r["CREATED_BY"]),
                "created_at": to_iso(r["CREATED_AT"]),
            }
        )
    return items


def count_unread_messages_for_user(
    conn: Connection,
    user_id: int,
    *,
    exclude_muted: bool = True,
) -> int:
    """Đếm tổng tin chưa đọc trên tất cả phòng đang mở của user trong đúng 1 truy vấn."""
    uid = int(user_id)
    conds = [
        recon_chat_member.c.USER_ID == uid,
        recon_chat_member.c.LEFT_AT.is_(None),
        recon_chat_room.c.IS_ARCHIVED == "N",
        recon_chat_message.c.DELETED_AT.is_(None),
        recon_chat_message.c.SENDER_ID != uid,
        recon_chat_message.c.ID > func.coalesce(recon_chat_member.c.LAST_READ_MSG_ID, 0),
    ]
    if exclude_muted:
        conds.append(recon_chat_member.c.MUTED_YN == "N")

    cnt = conn.execute(
        select(func.count(recon_chat_message.c.ID))
        .select_from(
            recon_chat_member.join(recon_chat_room, recon_chat_room.c.ID == recon_chat_member.c.ROOM_ID).join(
                recon_chat_message, recon_chat_message.c.ROOM_ID == recon_chat_room.c.ID
            )
        )
        .where(and_(*conds))
    ).scalar()
    return int(cnt or 0)


def create_message(
    conn: Connection,
    *,
    room_id: int,
    sender_id: int,
    body_text: str,
    reply_to_msg_id: int | None = None,
    mentions: list[int] | None = None,
    context_refs: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        recon_chat_message.insert().values(
            ROOM_ID=int(room_id),
            SENDER_ID=int(sender_id),
            BODY_TEXT=body_text,
            REPLY_TO_MSG_ID=int(reply_to_msg_id) if reply_to_msg_id is not None else None,
            MENTIONS_JSON=mentions,
            CONTEXT_REFS_JSON=context_refs,
            EDITED_AT=None,
            DELETED_AT=None,
            CREATED_AT=ts,
        )
    )
    msg_id = pk_from_insert(res)
    conn.execute(
        update(recon_chat_room)
        .where(recon_chat_room.c.ID == int(room_id))
        .values(LAST_MESSAGE_ID=msg_id, LAST_MESSAGE_AT=ts, UPDATED_AT=ts)
    )
    return msg_id


def create_attachments(
    conn: Connection,
    *,
    message_id: int,
    room_id: int,
    records: list[dict[str, Any]],
    created_by: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    ts = now or utc_now_naive()
    created: list[dict[str, Any]] = []
    for rec in records:
        res = conn.execute(
            recon_chat_attachment.insert().values(
                MESSAGE_ID=int(message_id),
                ROOM_ID=int(room_id),
                FILE_NAME=str(rec["file_name"]),
                FILE_EXT=str(rec["file_ext"]),
                FILE_SIZE_BYTES=int(rec["file_size_bytes"]),
                FILE_SHA256=rec.get("file_sha256"),
                STORAGE_PATH=str(rec["storage_path"]),
                PURGED_AT=None,
                PURGED_BY=None,
                CREATED_BY=created_by,
                CREATED_AT=ts,
            )
        )
        att_id = pk_from_insert(res)
        created.append(
            {
                "id": att_id,
                "message_id": int(message_id),
                "room_id": int(room_id),
                "file_name": str(rec["file_name"]),
                "file_ext": str(rec["file_ext"]),
                "file_size_bytes": int(rec["file_size_bytes"]),
                "is_purged": False,
                "purged_at": None,
                "purged_by": None,
                "download_url": f"/download/chat-attachment/{att_id}",
                "created_by": created_by,
                "created_at": to_iso(ts),
            }
        )
    return created


def get_message_raw(conn: Connection, message_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(select(recon_chat_message).where(recon_chat_message.c.ID == int(message_id)))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _build_message_select() -> Any:
    sender = recon_user.alias("msg_sender")
    reply = recon_chat_message.alias("reply_msg")
    reply_sender = recon_user.alias("reply_sender")
    stmt = select(
        recon_chat_message.c.ID,
        recon_chat_message.c.ROOM_ID,
        recon_chat_message.c.SENDER_ID,
        recon_chat_message.c.BODY_TEXT,
        recon_chat_message.c.REPLY_TO_MSG_ID,
        recon_chat_message.c.MENTIONS_JSON,
        recon_chat_message.c.CONTEXT_REFS_JSON,
        recon_chat_message.c.EDITED_AT,
        recon_chat_message.c.DELETED_AT,
        recon_chat_message.c.CREATED_AT,
        sender.c.USERNAME.label("sender_username"),
        sender.c.FULL_NAME.label("sender_full_name"),
        reply.c.BODY_TEXT.label("reply_body"),
        reply.c.DELETED_AT.label("reply_deleted_at"),
        reply.c.SENDER_ID.label("reply_sender_id"),
        reply_sender.c.USERNAME.label("reply_sender_username"),
        reply_sender.c.FULL_NAME.label("reply_sender_full_name"),
    ).select_from(
        recon_chat_message.join(sender, sender.c.ID == recon_chat_message.c.SENDER_ID)
        .outerjoin(reply, reply.c.ID == recon_chat_message.c.REPLY_TO_MSG_ID)
        .outerjoin(reply_sender, reply_sender.c.ID == reply.c.SENDER_ID)
    )
    return stmt


def _serialize_message_row(row: Any, attachments: list[dict[str, Any]]) -> dict[str, Any]:
    deleted_at = row["DELETED_AT"]
    is_deleted = deleted_at is not None
    reply_preview: dict[str, Any] | None = None
    if row["REPLY_TO_MSG_ID"] is not None:
        r_deleted = row["reply_deleted_at"] is not None
        reply_preview = {
            "id": int(row["REPLY_TO_MSG_ID"]),
            "sender_id": int(row["reply_sender_id"]) if row["reply_sender_id"] is not None else None,
            "sender_name": str(row["reply_sender_full_name"] or row["reply_sender_username"] or ""),
            "body_text": "Tin nhắn đã được thu hồi" if r_deleted else str(row["reply_body"] or ""),
            "is_deleted": r_deleted,
        }
    return {
        "id": int(row["ID"]),
        "room_id": int(row["ROOM_ID"]),
        "sender_id": int(row["SENDER_ID"]),
        "sender_username": str(row["sender_username"]),
        "sender_name": str(row["sender_full_name"] or row["sender_username"]),
        "body_text": "" if is_deleted else str(row["BODY_TEXT"] or ""),
        "reply_to_msg_id": int(row["REPLY_TO_MSG_ID"]) if row["REPLY_TO_MSG_ID"] is not None else None,
        "reply_preview": reply_preview,
        "mentions": row["MENTIONS_JSON"] if not is_deleted else None,
        "context_refs": row["CONTEXT_REFS_JSON"] if not is_deleted else None,
        "attachments": [] if is_deleted else attachments,
        "is_edited": row["EDITED_AT"] is not None and not is_deleted,
        "edited_at": to_iso(row["EDITED_AT"]),
        "is_deleted": is_deleted,
        "deleted_at": to_iso(deleted_at),
        "created_at": to_iso(row["CREATED_AT"]),
    }


def _fetch_attachments_by_msg_ids(conn: Connection, msg_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    by_msg: dict[int, list[dict[str, Any]]] = {mid: [] for mid in msg_ids}
    for chunk in chunked_ints(msg_ids):
        rows = (
            conn.execute(
                select(recon_chat_attachment)
                .where(recon_chat_attachment.c.MESSAGE_ID.in_(chunk))
                .order_by(recon_chat_attachment.c.ID.asc())
            )
            .mappings()
            .all()
        )
        for r in rows:
            mid = int(r["MESSAGE_ID"])
            by_msg.setdefault(mid, []).append(_serialize_attachment(r))
    return by_msg


def get_message_detail(conn: Connection, message_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(_build_message_select().where(recon_chat_message.c.ID == int(message_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    atts = _fetch_attachments_by_msg_ids(conn, [int(row["ID"])]).get(int(row["ID"]), [])
    return _serialize_message_row(row, atts)


def list_messages_cursor(
    conn: Connection,
    room_id: int,
    *,
    before_id: int | None = None,
    after_id: int | None = None,
    search: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Lấy trang tin nhắn theo cursor ``before_id``/``after_id`` trong đúng 2 truy vấn cố định."""
    stmt = _build_message_select().where(recon_chat_message.c.ROOM_ID == int(room_id))
    if search and search.strip():
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            and_(
                recon_chat_message.c.DELETED_AT.is_(None),
                func.lower(recon_chat_message.c.BODY_TEXT).like(pattern),
            )
        )

    fetch_limit = max(1, int(limit)) + 1
    reverse_after = False
    if after_id is not None:
        stmt = stmt.where(recon_chat_message.c.ID > int(after_id)).order_by(recon_chat_message.c.ID.asc())
    else:
        if before_id is not None:
            stmt = stmt.where(recon_chat_message.c.ID < int(before_id))
        stmt = stmt.order_by(recon_chat_message.c.ID.desc())
        reverse_after = True

    rows = list(conn.execute(stmt.limit(fetch_limit)).mappings().all())
    has_more = len(rows) > int(limit)
    if has_more:
        rows = rows[: int(limit)]
    if reverse_after:
        rows.reverse()

    msg_ids = [int(r["ID"]) for r in rows]
    atts_by_msg = _fetch_attachments_by_msg_ids(conn, msg_ids) if msg_ids else {}
    messages = [_serialize_message_row(r, atts_by_msg.get(int(r["ID"]), [])) for r in rows]

    return {
        "messages": messages,
        "has_more": has_more,
        "oldest_id": messages[0]["id"] if messages else None,
        "newest_id": messages[-1]["id"] if messages else None,
    }


def update_message_body(
    conn: Connection,
    message_id: int,
    body_text: str,
    *,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        update(recon_chat_message)
        .where(
            and_(
                recon_chat_message.c.ID == int(message_id),
                recon_chat_message.c.DELETED_AT.is_(None),
            )
        )
        .values(BODY_TEXT=body_text, EDITED_AT=ts)
    )
    return int(res.rowcount or 0)


def soft_delete_message(
    conn: Connection,
    message_id: int,
    *,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        update(recon_chat_message)
        .where(
            and_(
                recon_chat_message.c.ID == int(message_id),
                recon_chat_message.c.DELETED_AT.is_(None),
            )
        )
        .values(DELETED_AT=ts)
    )
    return int(res.rowcount or 0)


def get_attachment_by_id(conn: Connection, attachment_id: int) -> dict[str, Any] | None:
    row = (
        conn.execute(
            select(recon_chat_attachment).where(recon_chat_attachment.c.ID == int(attachment_id))
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def mark_attachment_purged(
    conn: Connection,
    attachment_id: int,
    *,
    purged_by: str,
    now: datetime | None = None,
) -> int:
    ts = now or utc_now_naive()
    res = conn.execute(
        update(recon_chat_attachment)
        .where(
            and_(
                recon_chat_attachment.c.ID == int(attachment_id),
                recon_chat_attachment.c.PURGED_AT.is_(None),
            )
        )
        .values(PURGED_AT=ts, PURGED_BY=purged_by, STORAGE_PATH=None)
    )
    return int(res.rowcount or 0)
