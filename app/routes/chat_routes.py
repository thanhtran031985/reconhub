"""Flask Blueprint cho REST API và SSE Realtime Stream của Chat nội bộ GĐ1 (Task 131).

Bảo mật:
- Mọi endpoint đều yêu cầu phiên đăng nhập hợp lệ (``get_current_ctx()``) và đi qua
  ``auth_and_security_guard`` (KHÔNG bypass session).
- Kiểm tra ``Origin`` (và ``Referer`` fallback) chống CSRF trên mọi phương thức ghi.
- Giới hạn kích thước đọc stream khi upload tệp đính kèm theo ``CHAT_MAX_ATTACHMENT_MB``.
- Mọi phản hồi đều mang ``Cache-Control: no-store``; SSE mang thêm ``X-Accel-Buffering: no``.
"""

from __future__ import annotations

import queue
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse

from flask import Blueprint, Response, jsonify, request, stream_with_context
from pydantic import ValidationError

from app.core.config import get_settings
from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.db.engine import get_recon_engine
from app.engine.chat_bus import get_chat_bus
from app.engine.chat_rules import format_sse_event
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
from app.schemas.errors import ErrorCode, ServiceResult
from app.services import chat as chat_svc
from app.services.perm import effective_menus

chat_bp = Blueprint("chat_routes", __name__)

_ERROR_HTTP_MAP: dict[str, int] = {
    str(ErrorCode.UNAUTHENTICATED): 401,
    str(ErrorCode.FORBIDDEN): 403,
    str(ErrorCode.CHAT_NOT_MEMBER): 403,
    str(ErrorCode.CHAT_FORBIDDEN_ACTION): 403,
    str(ErrorCode.NOT_FOUND): 404,
    str(ErrorCode.CHAT_ROOM_NOT_FOUND): 404,
    str(ErrorCode.CHAT_MESSAGE_NOT_FOUND): 404,
    str(ErrorCode.CHAT_ATTACHMENT_NOT_FOUND): 404,
    str(ErrorCode.CHAT_ROOM_ARCHIVED): 409,
    str(ErrorCode.STALE_DATA): 409,
    str(ErrorCode.CONFLICT): 409,
    str(ErrorCode.CHAT_FILE_PURGED): 410,
    str(ErrorCode.FILE_TOO_LARGE): 413,
    str(ErrorCode.VALIDATION_ERROR): 400,
    str(ErrorCode.CHAT_FILE_BLOCKED): 400,
    str(ErrorCode.FILE_TYPE_NOT_ALLOWED): 400,
}

_MUTATING_METHODS = frozenset({"POST", "PATCH", "PUT", "DELETE"})
_SSE_HEARTBEAT_SECONDS = 15.0


@chat_bp.after_request
def _set_no_store_headers(resp: Response) -> Response:
    if resp.mimetype == "text/event-stream":
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["X-Accel-Buffering"] = "no"
    else:
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _fail_json(code: str, message: str, status: int, details: dict[str, Any] | None = None) -> tuple[Response, int]:
    return jsonify({"ok": False, "code": code, "message": message, "details": details or {}}), status


def _check_csrf_origin() -> tuple[Response, int] | None:
    if request.method not in _MUTATING_METHODS:
        return None
    origin = request.headers.get("Origin")
    if origin:
        parsed = urlparse(origin)
        origin_host = parsed.netloc or parsed.path
        if origin_host and origin_host != request.host:
            return _fail_json(str(ErrorCode.FORBIDDEN), "Origin yêu cầu không hợp lệ.", 403)
        return None
    referer = request.headers.get("Referer")
    if referer:
        parsed_ref = urlparse(referer)
        if parsed_ref.netloc and parsed_ref.netloc != request.host:
            return _fail_json(str(ErrorCode.FORBIDDEN), "Referer yêu cầu không hợp lệ.", 403)
    return None


def _require_ctx() -> tuple[Ctx | None, tuple[Response, int] | None]:
    origin_err = _check_csrf_origin()
    if origin_err is not None:
        return None, origin_err
    ctx = get_current_ctx()
    if ctx is None:
        return None, _fail_json(str(ErrorCode.UNAUTHENTICATED), "Chưa đăng nhập, vui lòng đăng nhập lại.", 401)
    return ctx, None


def _from_service(res: ServiceResult[Any], *, ok_status: int = 200) -> tuple[Response, int]:
    if res.ok:
        return jsonify({"ok": True, "data": res.data, "message": res.message}), ok_status
    code = str(res.code or ErrorCode.VALIDATION_ERROR)
    status = _ERROR_HTTP_MAP.get(code, 400)
    return _fail_json(code, res.message or "Yêu cầu không thành công.", status, res.details)


def _parse_int_arg(name: str) -> int | None:
    raw = request.args.get(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def _validation_error_response(exc: ValidationError) -> tuple[Response, int]:
    errors = exc.errors()
    msg = str(errors[0].get("msg") or "Dữ liệu đầu vào không hợp lệ.") if errors else "Dữ liệu đầu vào không hợp lệ."
    msg = msg.removeprefix("Value error, ").strip()
    return _fail_json(str(ErrorCode.VALIDATION_ERROR), msg, 400)


@chat_bp.route("/api/v1/chat/users", methods=["GET"])
def api_chat_users() -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    search = request.args.get("search")
    return _from_service(chat_svc.list_chat_users(ctx, search=search))


@chat_bp.route("/api/v1/chat/unread-count", methods=["GET"])
def api_chat_unread_count() -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    return _from_service(chat_svc.get_total_unread_count(ctx))


@chat_bp.route("/api/v1/chat/rooms", methods=["GET"])
def api_chat_rooms() -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    include_archived = str(request.args.get("include_archived", "")).lower() in ("1", "true", "y", "yes")
    return _from_service(chat_svc.list_my_chat_rooms(ctx, include_archived=include_archived))


@chat_bp.route("/api/v1/chat/rooms/direct", methods=["POST"])
def api_chat_open_direct() -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatDirectRoomCreateDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.open_or_create_direct_room(ctx, dto))


@chat_bp.route("/api/v1/chat/rooms/group", methods=["POST"])
def api_chat_create_group() -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatGroupRoomCreateDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.create_group_room(ctx, dto), ok_status=201)


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>", methods=["PATCH"])
def api_chat_update_group(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatGroupRoomUpdateDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.update_group_room(ctx, room_id, dto))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/members", methods=["POST"])
def api_chat_add_members(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatRoomMembersAddDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.add_room_members(ctx, room_id, dto))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/members/<int:target_user_id>", methods=["DELETE"])
def api_chat_remove_member(room_id: int, target_user_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    return _from_service(chat_svc.remove_room_member(ctx, room_id, target_user_id))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/archive", methods=["POST"])
def api_chat_archive_room(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    archived = bool(payload.get("archived", True))
    return _from_service(chat_svc.archive_room(ctx, room_id, archived=archived))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/mute", methods=["POST"])
def api_chat_mute_room(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    muted = bool(payload.get("muted", True))
    return _from_service(chat_svc.toggle_room_mute(ctx, room_id, muted=muted))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/messages", methods=["GET"])
def api_chat_list_messages(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    return _from_service(
        chat_svc.list_room_messages(
            ctx,
            room_id,
            before_id=_parse_int_arg("before_id"),
            after_id=_parse_int_arg("after_id"),
            search=request.args.get("search"),
            limit=_parse_int_arg("limit"),
        )
    )


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/messages", methods=["POST"])
def api_chat_send_message(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err

    files_list: list[dict[str, Any]] = []
    if request.mimetype == "multipart/form-data":
        max_mb = max(1, int(get_settings().CHAT_MAX_ATTACHMENT_MB))
        max_bytes = max_mb * 1024 * 1024
        max_total_body = (MAX_ATTACHMENTS_PER_MESSAGE * max_bytes) + (2 * 1024 * 1024)
        if request.content_length is not None and request.content_length > max_total_body:
            return _fail_json(
                str(ErrorCode.FILE_TOO_LARGE),
                f"Tổng dung lượng tệp gửi lên vượt quá giới hạn cho phép ({MAX_ATTACHMENTS_PER_MESSAGE} × {max_mb} MB).",
                413,
            )
        raw_reply = request.form.get("reply_to_msg_id")
        reply_id: int | None = None
        if raw_reply and str(raw_reply).strip():
            try:
                reply_id = int(str(raw_reply).strip())
            except ValueError:
                return _fail_json(str(ErrorCode.VALIDATION_ERROR), "Mã tin nhắn trả lời không hợp lệ.", 400)
        payload: dict[str, Any] = {
            "body_text": request.form.get("body_text", ""),
            "reply_to_msg_id": reply_id,
        }
        uploaded = request.files.getlist("files") or request.files.getlist("file")
        if len(uploaded) > MAX_ATTACHMENTS_PER_MESSAGE:
            return _fail_json(
                str(ErrorCode.VALIDATION_ERROR),
                f"Mỗi tin nhắn chỉ hỗ trợ tối đa {MAX_ATTACHMENTS_PER_MESSAGE} tệp đính kèm.",
                400,
            )
        for storage in uploaded:
            if not storage or not storage.filename:
                continue
            chunk = storage.stream.read(max_bytes + 1)
            if len(chunk) > max_bytes:
                return _fail_json(
                    str(ErrorCode.FILE_TOO_LARGE),
                    f"Tệp '{storage.filename}' vượt quá giới hạn tối đa {max_mb} MB.",
                    413,
                )
            files_list.append({"filename": storage.filename, "data": chunk})
    else:
        payload = request.get_json(silent=True) or {}

    try:
        dto = ChatMessageSendDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)

    return _from_service(chat_svc.send_chat_message(ctx, room_id, dto, files=files_list), ok_status=201)


@chat_bp.route("/api/v1/chat/messages/<int:message_id>", methods=["PATCH"])
def api_chat_edit_message(message_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatMessageEditDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.edit_chat_message(ctx, message_id, dto))


@chat_bp.route("/api/v1/chat/messages/<int:message_id>", methods=["DELETE"])
def api_chat_delete_message(message_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    return _from_service(chat_svc.soft_delete_chat_message(ctx, message_id))


@chat_bp.route("/api/v1/chat/rooms/<int:room_id>/read", methods=["POST"])
def api_chat_mark_read(room_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    payload = request.get_json(silent=True) or {}
    try:
        dto = ChatMarkReadDTO.model_validate(payload)
    except ValidationError as exc:
        return _validation_error_response(exc)
    return _from_service(chat_svc.mark_room_read(ctx, room_id, dto))


@chat_bp.route("/api/v1/chat/attachments/<int:attachment_id>/purge", methods=["POST"])
def api_chat_purge_attachment(attachment_id: int) -> Any:
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    return _from_service(chat_svc.purge_chat_attachment(ctx, attachment_id))


@chat_bp.route("/api/v1/chat/stream", methods=["GET"])
def api_chat_stream() -> Any:
    """Luồng Server-Sent Events (SSE) đẩy tin nhắn và cập nhật phòng realtime."""
    ctx, err = _require_ctx()
    if err is not None or ctx is None:
        return err
    if "chat" not in effective_menus(ctx):
        return _fail_json(str(ErrorCode.FORBIDDEN), "Bạn không có quyền truy cập chức năng Chat nội bộ.", 403)

    user_id = ctx.user_id
    once = str(request.args.get("once", "")).lower() in ("1", "true", "y")
    unread_now = chat_svc.count_chat_unread_for_topbar(get_recon_engine(), user_id)

    def _event_stream() -> Iterator[str]:
        bus = get_chat_bus()
        sub_q = bus.subscribe(user_id)
        try:
            yield format_sse_event("connected", {"user_id": user_id, "unread_count": unread_now})
            if once:
                while True:
                    try:
                        ev = sub_q.get_nowait()
                    except queue.Empty:
                        break
                    yield format_sse_event(ev.event_type, ev.payload, event_id=ev.event_id)
                return

            while True:
                try:
                    ev = sub_q.get(timeout=_SSE_HEARTBEAT_SECONDS)
                    yield format_sse_event(ev.event_type, ev.payload, event_id=ev.event_id)
                except queue.Empty:
                    yield ": heartbeat\n\n"
        except GeneratorExit:
            return
        finally:
            bus.unsubscribe(user_id, sub_q)

    return Response(
        stream_with_context(_event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "X-Accel-Buffering": "no",
        },
    )
