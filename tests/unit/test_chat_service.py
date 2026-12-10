"""Unit tests cho Repository & Service Chat nội bộ GĐ1 (Task 131 — Bước 3)."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, select

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_audit_log, recon_role, recon_role_menu, recon_user, recon_user_role
from app.engine.chat_bus import get_chat_bus, reset_chat_bus
from app.schemas.chat import (
    ChatDirectRoomCreateDTO,
    ChatGroupRoomCreateDTO,
    ChatGroupRoomUpdateDTO,
    ChatMarkReadDTO,
    ChatMessageEditDTO,
    ChatMessageSendDTO,
    ChatRoomMembersAddDTO,
)
from app.schemas.errors import ErrorCode
from app.services import chat as chat_svc
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


@pytest.fixture()
def chat_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "chat_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("RECON_DB_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("CHAT_MAX_ATTACHMENT_MB", "1")
    get_settings.cache_clear()
    dispose_db_engines()
    clear_perm_cache()
    reset_chat_bus()

    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    metadata.create_all(engine)
    sync_from_code(engine)

    now = utc_now_naive()
    with engine.begin() as conn:
        for rid, code, name, is_sys in [
            (1, "ADMIN", "Quản trị", "Y"),
            (2, "OPERATOR", "Vận hành", "N"),
            (3, "VIEWER", "Xem", "N"),
            (4, "NO_CHAT", "Không có quyền chat", "N"),
        ]:
            conn.execute(
                recon_role.insert().values(
                    ID=rid,
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM=is_sys,
                    IS_ACTIVE="Y",
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_BY="system",
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        for rid in (2, 3):
            conn.execute(
                recon_role_menu.insert().values(
                    ROLE_ID=rid, MENU_CODE="chat", GRANTED_BY="system", GRANTED_AT=now
                )
            )

        for uid, uname, fname, active, role_id in [
            (1, "admin", "Quản trị viên", "Y", 1),
            (2, "operator", "Nhân viên Vận hành", "Y", 2),
            (3, "viewer", "Người xem", "Y", 3),
            (4, "inactive_u", "Đã khóa", "N", 3),
            (5, "restricted", "Không có menu chat", "Y", 4),
        ]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=f"{uname}@reconhub.local",
                    PASSWORD_HASH="hashed",
                    IS_ACTIVE=active,
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
            conn.execute(
                recon_user_role.insert().values(
                    USER_ID=uid, ROLE_ID=role_id, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now
                )
            )
    engine.dispose()

    ctxs = {
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=["ADMIN"]),
        "operator": Ctx(user_id=2, username="operator", full_name="Nhân viên Vận hành", roles=["OPERATOR"]),
        "viewer": Ctx(user_id=3, username="viewer", full_name="Người xem", roles=["VIEWER"]),
        "restricted": Ctx(user_id=5, username="restricted", full_name="Không có menu chat", roles=["NO_CHAT"]),
    }
    yield ctxs, storage_dir

    dispose_db_engines()
    clear_perm_cache()
    reset_chat_bus()
    get_settings.cache_clear()


def test_direct_room_dedup_and_validation(chat_env) -> None:
    ctxs, _ = chat_env
    admin, operator = ctxs["admin"], ctxs["operator"]

    # Không thể tự chat với chính mình
    bad = chat_svc.open_or_create_direct_room(admin, ChatDirectRoomCreateDTO(target_user_id=1))
    assert not bad.ok and bad.code == ErrorCode.VALIDATION_ERROR

    # Người dùng đã vô hiệu bị từ chối
    inactive = chat_svc.open_or_create_direct_room(admin, ChatDirectRoomCreateDTO(target_user_id=4))
    assert not inactive.ok and inactive.code == ErrorCode.NOT_FOUND

    # Người dùng không có quyền menu chat bị chặn FORBIDDEN
    denied_menu = chat_svc.list_my_chat_rooms(ctxs["restricted"])
    assert not denied_menu.ok and denied_menu.code == ErrorCode.FORBIDDEN

    # A mở phòng với B -> tạo mới; B mở phòng với A -> trả về đúng phòng đó
    r1 = chat_svc.open_or_create_direct_room(admin, ChatDirectRoomCreateDTO(target_user_id=2))
    assert r1.ok and r1.data is not None and r1.data["created"] is True
    room_id = r1.data["room"]["id"]
    assert r1.data["room"]["display_name"] == "Nhân viên Vận hành"

    r2 = chat_svc.open_or_create_direct_room(operator, ChatDirectRoomCreateDTO(target_user_id=1))
    assert r2.ok and r2.data is not None and r2.data["created"] is False
    assert r2.data["room"]["id"] == room_id
    assert r2.data["room"]["display_name"] == "Quản trị viên"


def test_messages_realtime_unread_edit_recall_and_anti_idor(chat_env) -> None:
    ctxs, _ = chat_env
    admin, operator, viewer = ctxs["admin"], ctxs["operator"], ctxs["viewer"]

    sub_op = get_chat_bus().subscribe(operator.user_id)
    r = chat_svc.open_or_create_direct_room(admin, ChatDirectRoomCreateDTO(target_user_id=operator.user_id))
    assert r.ok and r.data is not None
    room_id = int(r.data["room"]["id"])
    ev_room = sub_op.get_nowait()
    assert ev_room.event_type == "room.created"

    # Admin gửi 2 tin nhắn
    m1 = chat_svc.send_chat_message(admin, room_id, ChatMessageSendDTO(body_text="Xin chào vận hành"))
    assert m1.ok and m1.data is not None
    msg1_id = int(m1.data["message"]["id"])
    ev_msg1 = sub_op.get_nowait()
    assert ev_msg1.event_type == "message.created"
    assert ev_msg1.payload["message"]["body_text"] == "Xin chào vận hành"

    m2 = chat_svc.send_chat_message(
        admin,
        room_id,
        ChatMessageSendDTO(body_text="Kiểm tra giúp phiên #102", reply_to_msg_id=msg1_id),
    )
    assert m2.ok and m2.data is not None
    msg2_id = int(m2.data["message"]["id"])
    assert m2.data["message"]["reply_preview"]["id"] == msg1_id

    # Operator có 2 tin chưa đọc; Admin có 0 tin chưa đọc
    u_op = chat_svc.get_total_unread_count(operator)
    assert u_op.ok and u_op.data is not None and u_op.data["unread_count"] == 2
    u_ad = chat_svc.get_total_unread_count(admin)
    assert u_ad.ok and u_ad.data is not None and u_ad.data["unread_count"] == 0

    # Chống IDOR: Viewer không phải thành viên bị chặn hoàn toàn
    for denied in [
        chat_svc.list_room_messages(viewer, room_id),
        chat_svc.send_chat_message(viewer, room_id, ChatMessageSendDTO(body_text="xem trộm")),
        chat_svc.mark_room_read(viewer, room_id, ChatMarkReadDTO(last_read_msg_id=msg2_id)),
        chat_svc.edit_chat_message(viewer, msg1_id, ChatMessageEditDTO(body_text="sửa trộm")),
        chat_svc.soft_delete_chat_message(viewer, msg1_id),
    ]:
        assert not denied.ok and denied.code == ErrorCode.CHAT_NOT_MEMBER

    # Mute phòng -> badge tổng chưa đọc giảm về 0; unmute -> về lại 2
    assert chat_svc.toggle_room_mute(operator, room_id, muted=True).ok
    assert chat_svc.get_total_unread_count(operator).data["unread_count"] == 0
    assert chat_svc.toggle_room_mute(operator, room_id, muted=False).ok
    assert chat_svc.get_total_unread_count(operator).data["unread_count"] == 2

    # Đánh dấu đã đọc -> unread về 0, không lùi nếu truyền ID nhỏ hơn
    mr = chat_svc.mark_room_read(operator, room_id, ChatMarkReadDTO(last_read_msg_id=msg2_id))
    assert mr.ok and mr.data["total_unread"] == 0
    chat_svc.mark_room_read(operator, room_id, ChatMarkReadDTO(last_read_msg_id=msg1_id))
    assert chat_svc.get_total_unread_count(operator).data["unread_count"] == 0

    # Operator không được sửa tin nhắn của Admin
    bad_edit = chat_svc.edit_chat_message(operator, msg1_id, ChatMessageEditDTO(body_text="sửa hộ"))
    assert not bad_edit.ok and bad_edit.code == ErrorCode.CHAT_FORBIDDEN_ACTION

    # Admin sửa tin của mình thành công
    ok_edit = chat_svc.edit_chat_message(admin, msg1_id, ChatMessageEditDTO(body_text="Xin chào đội vận hành"))
    assert ok_edit.ok and ok_edit.data["message"]["is_edited"] is True
    assert ok_edit.data["message"]["body_text"] == "Xin chào đội vận hành"

    # Tìm kiếm & phân trang cursor before_id
    page_search = chat_svc.list_room_messages(operator, room_id, search="phiên #102")
    assert page_search.ok and len(page_search.data["messages"]) == 1
    page_older = chat_svc.list_room_messages(operator, room_id, before_id=msg2_id, limit=1)
    assert page_older.ok and len(page_older.data["messages"]) == 1
    assert page_older.data["messages"][0]["id"] == msg1_id

    # Admin thu hồi tin nhắn -> body rỗng & is_deleted=True, không sửa được nữa
    rec = chat_svc.soft_delete_chat_message(admin, msg1_id)
    assert rec.ok and rec.data["message"]["is_deleted"] is True and rec.data["message"]["body_text"] == ""
    after_rec_edit = chat_svc.edit_chat_message(admin, msg1_id, ChatMessageEditDTO(body_text="cố sửa"))
    assert not after_rec_edit.ok and after_rec_edit.code == ErrorCode.CHAT_FORBIDDEN_ACTION


def test_group_lifecycle_permissions_and_owner_promotion(chat_env) -> None:
    ctxs, _ = chat_env
    operator, viewer = ctxs["operator"], ctxs["viewer"]

    # Operator (không phải ADMIN, nhưng có quyền menu chat) được tạo nhóm và trở thành OWNER
    created = chat_svc.create_group_room(
        operator,
        ChatGroupRoomCreateDTO(name="Nhóm Đối Soát DTP", description="Trao đổi lệch hóa đơn", member_user_ids=[3]),
    )
    assert created.ok and created.data is not None
    room = created.data["room"]
    room_id = int(room["id"])
    assert room["member_role"] == "OWNER"
    assert room["member_count"] == 2

    # Viewer (MEMBER) bị chặn đổi tên, thêm người, lưu trữ
    assert chat_svc.update_group_room(viewer, room_id, ChatGroupRoomUpdateDTO(name="Đổi lậu")).code == ErrorCode.CHAT_FORBIDDEN_ACTION
    assert chat_svc.add_room_members(viewer, room_id, ChatRoomMembersAddDTO(user_ids=[1])).code == ErrorCode.CHAT_FORBIDDEN_ACTION
    assert chat_svc.archive_room(viewer, room_id, archived=True).code == ErrorCode.CHAT_FORBIDDEN_ACTION

    # Operator đổi tên thành công + optimistic lock STALE_DATA nếu gửi row_version cũ
    upd = chat_svc.update_group_room(
        operator, room_id, ChatGroupRoomUpdateDTO(name="Nhóm DTP Chính Thức", row_version=1)
    )
    assert upd.ok and upd.data["room"]["name"] == "Nhóm DTP Chính Thức"
    stale = chat_svc.update_group_room(
        operator, room_id, ChatGroupRoomUpdateDTO(name="Cũ", row_version=1)
    )
    assert not stale.ok and stale.code == ErrorCode.STALE_DATA

    # Operator thêm Admin vào nhóm
    added = chat_svc.add_room_members(operator, room_id, ChatRoomMembersAddDTO(user_ids=[1]))
    assert added.ok and len(added.data["members"]) == 3

    # Viewer gửi tin, Operator (OWNER) được quyền thu hồi tin của Viewer
    vm = chat_svc.send_chat_message(viewer, room_id, ChatMessageSendDTO(body_text="Tin cần thu hồi"))
    assert vm.ok
    rec_by_owner = chat_svc.soft_delete_chat_message(operator, int(vm.data["message"]["id"]))
    assert rec_by_owner.ok and rec_by_owner.data["message"]["is_deleted"] is True

    # Operator (OWNER duy nhất) rời nhóm -> Viewer (vào sớm nhất còn lại) tự động được thăng OWNER
    left = chat_svc.remove_room_member(operator, room_id, operator.user_id)
    assert left.ok
    roles_after = {m["user_id"]: m["member_role"] for m in left.data["members"]}
    assert roles_after[viewer.user_id] == "OWNER"

    # Viewer (nay là OWNER) lưu trữ nhóm -> không gửi tin mới được nữa
    arch = chat_svc.archive_room(viewer, room_id, archived=True)
    assert arch.ok and arch.data["room"]["is_archived"] is True
    blocked_send = chat_svc.send_chat_message(viewer, room_id, ChatMessageSendDTO(body_text="Sau khi lưu trữ"))
    assert not blocked_send.ok and blocked_send.code == ErrorCode.CHAT_ROOM_ARCHIVED


def test_attachment_upload_download_security_and_explicit_purge(chat_env) -> None:
    ctxs, storage_dir = chat_env
    admin, operator, viewer = ctxs["admin"], ctxs["operator"], ctxs["viewer"]

    r = chat_svc.open_or_create_direct_room(admin, ChatDirectRoomCreateDTO(target_user_id=operator.user_id))
    room_id = int(r.data["room"]["id"])

    # Chặn đuôi thực thi & SVG XSS
    blocked = chat_svc.send_chat_message(
        admin,
        room_id,
        ChatMessageSendDTO(body_text=""),
        files=[{"filename": "exploit.exe", "data": b"MZ1234"}],
    )
    assert not blocked.ok and blocked.code == ErrorCode.CHAT_FILE_BLOCKED

    # Chặn file vượt 1 MB (theo cấu hình fixture)
    oversized = chat_svc.send_chat_message(
        admin,
        room_id,
        ChatMessageSendDTO(body_text=""),
        files=[{"filename": "big.csv", "data": b"a" * (1024 * 1024 + 10)}],
    )
    assert not oversized.ok and oversized.code == ErrorCode.FILE_TOO_LARGE

    # Upload hợp lệ
    sent = chat_svc.send_chat_message(
        admin,
        room_id,
        ChatMessageSendDTO(body_text="Gửi bảng đối soát"),
        files=[{"filename": "doi_soat_t12.csv", "data": b"col1,col2\n1,2\n"}],
    )
    assert sent.ok and len(sent.data["message"]["attachments"]) == 1
    att_id = int(sent.data["message"]["attachments"][0]["id"])

    # Thành viên tải thành công; người ngoài (Viewer) bị chặn IDOR
    dl_ok = chat_svc.get_chat_attachment_for_download(operator, att_id)
    assert dl_ok.ok and Path(dl_ok.data["storage_path"]).exists()
    assert Path(dl_ok.data["storage_path"]).resolve().is_relative_to(storage_dir.resolve())

    dl_denied = chat_svc.get_chat_attachment_for_download(viewer, att_id)
    assert not dl_denied.ok and dl_denied.code == ErrorCode.CHAT_NOT_MEMBER

    # Chủ động xóa tệp (Spec 04) + kiểm tra file vật lý biến mất + có audit log
    purged = chat_svc.purge_chat_attachment(admin, att_id)
    assert purged.ok
    assert not Path(dl_ok.data["storage_path"]).exists()

    dl_after = chat_svc.get_chat_attachment_for_download(operator, att_id)
    assert not dl_after.ok and dl_after.code == ErrorCode.CHAT_FILE_PURGED

    from app.db.engine import get_recon_engine

    with get_recon_engine().connect() as conn:
        audits = (
            conn.execute(
                select(recon_audit_log.c.ACTION).where(
                    recon_audit_log.c.ENTITY == "CHAT_ATTACHMENT",
                    recon_audit_log.c.ENTITY_ID == str(att_id),
                )
            )
            .scalars()
            .all()
        )
    assert "PURGE" in audits
