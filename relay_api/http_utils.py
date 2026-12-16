"""Tiện ích HTTP dùng chung cho các router FastAPI trên cổng Relay/Ingest (:8060)."""

from __future__ import annotations

from typing import cast

from fastapi import HTTPException, Request
from sqlalchemy import Engine

from app.db.engine import get_db_engine
from app.schemas.errors import ErrorCode
from app.schemas.relay import MAX_ALLOWED_PAYLOAD_BYTES

TRANSPORT_MAX_BODY_BYTES = MAX_ALLOWED_PAYLOAD_BYTES  # 50 MB


def resolve_engine(request: Request) -> Engine:
    """Lấy SQLAlchemy Engine từ app.state (test inject) hoặc engine mặc định của ứng dụng."""
    eng = getattr(request.app.state, "engine", None)
    if eng is not None:
        return cast(Engine, eng)
    return get_db_engine()


def payload_too_large_exception(
    limit: int,
    *,
    error_code: ErrorCode = ErrorCode.RELAY_PAYLOAD_TOO_LARGE,
) -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={
            "ok": False,
            "code": error_code.value,
            "message": f"Kích thước payload vượt quá giới hạn tối đa ({limit} bytes).",
        },
    )


async def read_bounded_body(
    request: Request,
    max_bytes: int,
    *,
    error_code: ErrorCode = ErrorCode.RELAY_PAYLOAD_TOO_LARGE,
) -> bytes:
    """Đọc thân HTTP dạng luồng có giới hạn dung lượng (chống OOM kể cả chunked stream)."""
    limit = min(max(0, int(max_bytes)), TRANSPORT_MAX_BODY_BYTES)

    raw_cl = request.headers.get("content-length")
    if raw_cl is not None:
        try:
            declared_len = int(raw_cl.strip())
        except ValueError:
            declared_len = -1
        if declared_len > limit:
            raise payload_too_large_exception(limit, error_code=error_code)

    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > limit:
            raise payload_too_large_exception(limit, error_code=error_code)
        buf.extend(chunk)
    return bytes(buf)
