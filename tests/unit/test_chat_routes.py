"""Unit tests cho Flask REST API, SSE Stream & Download Attachment của Chat nội bộ (Task 131 — Bước 4)."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from flask import Flask
from sqlalchemy import create_engine

from app.core.config import get_settings
from app.core.time import utc_now_naive
from app.db.engine import dispose_db_engines
from app.db.metadata import metadata, recon_role, recon_role_menu, recon_user, recon_user_role
from app.engine.chat_bus import get_chat_bus, reset_chat_bus
from app.routes.chat_routes import chat_bp
from app.routes.file_routes import file_bp
from app.services.menu_sync import sync_from_code
from app.services.perm import clear_perm_cache


@pytest.fixture()
def chat_flask_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "chat_routes.db"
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
        for uid, uname, fname, role_id in [
            (1, "admin", "Quản trị viên", 1),
            (2, "operator", "Nhân viên Vận hành", 2),
            (3, "viewer", "Người xem", 3),
        ]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    EMAIL=f"{uname}@reconhub.local",
                    PASSWORD_HASH="hashed",
                    IS_ACTIVE="Y",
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

    app = Flask(__name__)
    app.secret_key = "test-chat-routes-secret"
    app.register_blueprint(chat_bp)
    app.register_blueprint(file_bp)

    def _make_client(user: tuple[int, str, str, list[str]] | None):
        client = app.test_client()
        if user is not None:
            uid, uname, fname, roles = user
            with client.session_transaction() as sess:
                sess["user_id"] = uid
                sess["username"] = uname
                sess["full_name"] = fname
                sess["roles"] = roles
                sess["session_version"] = 1
        return client

    yield _make_client

    dispose_db_engines()
    clear_perm_cache()
    reset_chat_bus()
    get_settings.cache_clear()


def test_unauthenticated_and_csrf_origin_blocked(chat_flask_client) -> None:
    anon = chat_flask_client(None)
    assert anon.get("/api/v1/chat/rooms").status_code == 401
    assert anon.get("/api/v1/chat/stream?once=1").status_code == 401
    assert anon.get("/download/chat-attachment/1").status_code == 401

    admin = chat_flask_client((1, "admin", "Quản trị viên", ["ADMIN"]))
    bad_origin = admin.post(
        "/api/v1/chat/rooms/direct",
        json={"target_user_id": 2},
        headers={"Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403


def test_rest_multipart_download_purge_and_sse_stream(chat_flask_client) -> None:
    admin = chat_flask_client((1, "admin", "Quản trị viên", ["ADMIN"]))
    operator = chat_flask_client((2, "operator", "Nhân viên Vận hành", ["OPERATOR"]))
    viewer = chat_flask_client((3, "viewer", "Người xem", ["VIEWER"]))

    # Danh sách users & mở phòng 1-1
    r_users = admin.get("/api/v1/chat/users")
    assert r_users.status_code == 200
    assert r_users.headers.get("Cache-Control") == "no-store"
    assert len(r_users.get_json()["data"]["users"]) == 3

    r_room = admin.post("/api/v1/chat/rooms/direct", json={"target_user_id": 2})
    assert r_room.status_code == 200
    room_id = r_room.get_json()["data"]["room"]["id"]

    # Gửi tin kèm tệp đính kèm qua multipart/form-data
    r_send = admin.post(
        f"/api/v1/chat/rooms/{room_id}/messages",
        data={
            "body_text": "Đính kèm bảng kê",
            "files": (io.BytesIO(b"id,amount\n1,50000\n"), "bang_ke.csv"),
        },
        content_type="multipart/form-data",
    )
    assert r_send.status_code == 201
    msg = r_send.get_json()["data"]["message"]
    msg_id = msg["id"]
    att_id = msg["attachments"][0]["id"]

    # Operator tải tệp thành công (as_attachment + no-store); Viewer bị chặn 403 IDOR
    dl_op = operator.get(f"/download/chat-attachment/{att_id}")
    assert dl_op.status_code == 200
    assert "attachment" in (dl_op.headers.get("Content-Disposition") or "")
    assert dl_op.headers.get("Cache-Control") == "no-store"
    assert b"50000" in dl_op.data

    assert viewer.get(f"/download/chat-attachment/{att_id}").status_code == 403
    assert viewer.get(f"/api/v1/chat/rooms/{room_id}/messages").status_code == 403

    # Sửa tin nhắn, đánh dấu đọc, kiểm tra unread-count
    r_edit = admin.patch(f"/api/v1/chat/messages/{msg_id}", json={"body_text": "Đính kèm bảng kê T12"})
    assert r_edit.status_code == 200
    assert r_edit.get_json()["data"]["message"]["is_edited"] is True

    assert operator.get("/api/v1/chat/unread-count").get_json()["data"]["unread_count"] == 1
    r_read = operator.post(f"/api/v1/chat/rooms/{room_id}/read", json={"last_read_msg_id": msg_id})
    assert r_read.status_code == 200
    assert r_read.get_json()["data"]["total_unread"] == 0

    # Chủ động xóa tệp đính kèm -> download trả 410
    r_purge = admin.post(f"/api/v1/chat/attachments/{att_id}/purge")
    assert r_purge.status_code == 200
    assert operator.get(f"/download/chat-attachment/{att_id}").status_code == 410

    # Thu hồi tin nhắn
    r_del = admin.delete(f"/api/v1/chat/messages/{msg_id}")
    assert r_del.status_code == 200
    assert r_del.get_json()["data"]["message"]["is_deleted"] is True

    # SSE stream: trả event connected + X-Accel-Buffering: no + tự giải phóng subscriber khi đóng
    sse_resp = operator.get("/api/v1/chat/stream?once=1")
    assert sse_resp.status_code == 200
    assert sse_resp.mimetype == "text/event-stream"
    assert sse_resp.headers.get("X-Accel-Buffering") == "no"
    body = sse_resp.get_data(as_text=True)
    assert "event: connected" in body
    assert get_chat_bus().subscriber_count(2) == 0


def test_http_cache_never_buffers_or_gzips_sse_stream() -> None:
    """Hồi quy: after_request gzip trong http_cache.py không được buffer/nén text/event-stream."""
    from flask import Response

    from app.ui.http_cache import _is_compressible_mimetype, register_http_optimizations

    assert _is_compressible_mimetype("text/event-stream") is False
    app = Flask(__name__)
    register_http_optimizations(app)

    @app.route("/sse-test")
    def _sse():
        def _gen():
            yield "event: connected\ndata: {}\n\n"
            yield "event: ping\ndata: " + ("x" * 1024) + "\n\n"

        return Response(_gen(), mimetype="text/event-stream")

    resp = app.test_client().get("/sse-test", headers={"Accept-Encoding": "gzip"})
    assert resp.status_code == 200
    assert resp.is_streamed is True
    assert "Content-Encoding" not in resp.headers
    assert "event: connected" in resp.get_data(as_text=True)
