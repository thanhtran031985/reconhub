"""Dịch vụ FastAPI trung chuyển Message API bất đồng bộ 2 pha (Task 1014).

Cung cấp 4 endpoint công khai chính:
- `POST /api/v1/relay/{route_code}`: tiếp nhận message từ Hệ thống A, lưu bền vững và trả 202 Accepted.
- `POST /api/v1/relay/callbacks/{correlation_id}`: tiếp nhận Callback kết quả từ Hệ thống B.
- `GET  /api/v1/relay/messages/{correlation_id}`: Hệ thống A chủ động tra cứu trạng thái & kết quả (Pull).
- `GET  /api/v1/relay/health`: kiểm tra kết nối DB và nhịp tim Relay Worker.

Router Mock System B/A chỉ được gắn khi `RECON_RELAY_ENABLE_MOCK_B=true`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.db.engine import get_db_engine
from app.schemas.errors import ErrorCode
from app.schemas.relay import (
    MAX_ALLOWED_PAYLOAD_BYTES,
    RelayInboundAcceptOut,
    RelayMessageStatusOut,
)
from app.services.relay_message import (
    accept_inbound_message,
    pull_message_status,
    receive_b_callback,
)
from app.services.worker_health import get_relay_worker_heartbeat
from relay_api import mock_b

logger = get_logger(__name__)

_TRANSPORT_MAX_BODY_BYTES = MAX_ALLOWED_PAYLOAD_BYTES  # 50 MB


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    yield


def _resolve_engine(request: Request) -> Engine:
    eng = getattr(request.app.state, "engine", None)
    if eng is not None:
        return cast(Engine, eng)
    return get_db_engine()


def _payload_too_large_exception(limit: int) -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={
            "ok": False,
            "code": ErrorCode.RELAY_PAYLOAD_TOO_LARGE.value,
            "message": f"Kích thước payload vượt quá giới hạn tối đa ({limit} bytes).",
        },
    )


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    """Đọc thân HTTP dạng luồng có giới hạn dung lượng (chống OOM cho chunked stream)."""
    limit = min(max(0, int(max_bytes)), _TRANSPORT_MAX_BODY_BYTES)

    raw_cl = request.headers.get("content-length")
    if raw_cl is not None:
        try:
            declared_len = int(raw_cl.strip())
        except ValueError:
            declared_len = -1
        if declared_len > limit:
            raise _payload_too_large_exception(limit)

    buf = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(buf) + len(chunk) > limit:
            raise _payload_too_large_exception(limit)
        buf.extend(chunk)
    return bytes(buf)


def _check_health_sync(eng: Engine) -> tuple[bool, dict[str, Any] | None]:
    """Kiểm tra nhẹ kết nối DB và đọc nhịp tim Relay Worker (tương thích SQLite & Oracle)."""
    probe_sql = text("SELECT 1 FROM DUAL") if eng.dialect.name == "oracle" else text("SELECT 1")
    try:
        with eng.connect() as conn:
            conn.execute(probe_sql)
    except Exception as exc:  # noqa: BLE001
        logger.warning("relay_api_health_db_failed", error_type=type(exc).__name__)
        return False, None

    try:
        worker_hb = get_relay_worker_heartbeat(eng)
    except Exception as exc:  # noqa: BLE001
        logger.warning("relay_api_health_worker_hb_failed", error_type=type(exc).__name__)
        worker_hb = None
    return True, worker_hb


def create_relay_app(
    *,
    engine: Engine | None = None,
    enable_mock_b: bool | None = None,
) -> FastAPI:
    """Khởi tạo ứng dụng FastAPI cho ReconHub Relay API (hỗ trợ inject engine & mock flag cho test)."""
    mock_enabled = (
        bool(enable_mock_b)
        if enable_mock_b is not None
        else bool(get_settings().RECON_RELAY_ENABLE_MOCK_B)
    )

    relay_app = FastAPI(
        title="ReconHub Async Message Relay API",
        version="1.0.0",
        lifespan=_lifespan,
    )
    relay_app.state.engine = engine
    relay_app.state.mock_b_enabled = mock_enabled

    @relay_app.exception_handler(StarletteHTTPException)
    async def _structured_http_exc_handler(request: Request, exc: StarletteHTTPException) -> Response:
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return JSONResponse(status_code=exc.status_code, content=exc.detail)
        return await http_exception_handler(request, exc)

    @relay_app.exception_handler(Exception)
    async def _unhandled_exc_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("relay_api_unhandled_error", error_type=type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "code": ErrorCode.INTERNAL_ERROR.value,
                "message": "Lỗi hệ thống nội bộ khi xử lý yêu cầu trung chuyển.",
            },
        )

    @relay_app.get("/api/v1/relay/health", tags=["Health"])
    async def relay_health(request: Request) -> JSONResponse:
        """Kiểm tra tình trạng dịch vụ FastAPI Relay, kết nối CSDL và nhịp tim Worker."""
        eng = _resolve_engine(request)
        db_ok, worker_hb = await run_in_threadpool(_check_health_sync, eng)
        is_mock = bool(getattr(request.app.state, "mock_b_enabled", False))
        return JSONResponse(
            status_code=200 if db_ok else 503,
            content={
                "status": "ok" if db_ok else "error",
                "service": "reconhub-relay-api",
                "database": "ok" if db_ok else "error",
                "worker": worker_hb,
                "mock_b_enabled": is_mock,
            },
        )

    @relay_app.post("/api/v1/relay/callbacks/{correlation_id}", tags=["Relay"])
    async def relay_b_callback(correlation_id: str, request: Request) -> JSONResponse:
        """Tiếp nhận kết quả xử lý bất đồng bộ (Callback) từ Hệ thống B."""
        raw_body = await _read_bounded_body(request, _TRANSPORT_MAX_BODY_BYTES)
        eng = _resolve_engine(request)
        headers = dict(request.headers)
        status_code, payload = await run_in_threadpool(
            receive_b_callback,
            eng,
            correlation_id,
            raw_body,
            headers,
        )
        return JSONResponse(status_code=status_code, content=payload)

    @relay_app.get(
        "/api/v1/relay/messages/{correlation_id}",
        tags=["Relay"],
        responses={200: {"model": RelayMessageStatusOut}},
    )
    async def relay_pull_status(correlation_id: str, request: Request) -> JSONResponse:
        """Hệ thống A chủ động tra cứu trạng thái và kết quả xử lý theo correlation_id."""
        eng = _resolve_engine(request)
        headers = dict(request.headers)
        status_code, payload = await run_in_threadpool(
            pull_message_status,
            eng,
            correlation_id,
            headers,
        )
        resp_headers: dict[str, str] = {}
        if status_code == 200 and payload.get("retry_after_sec") is not None:
            resp_headers["Retry-After"] = str(payload["retry_after_sec"])
        return JSONResponse(status_code=status_code, content=payload, headers=resp_headers)

    @relay_app.post(
        "/api/v1/relay/{route_code}",
        tags=["Relay"],
        status_code=202,
        responses={
            202: {"model": RelayInboundAcceptOut},
            200: {"model": RelayInboundAcceptOut},
        },
    )
    async def relay_inbound_accept(route_code: str, request: Request) -> JSONResponse:
        """Tiếp nhận thông điệp từ Hệ thống A, lưu bền vững và trả ngay 202 Accepted."""
        raw_body = await _read_bounded_body(request, _TRANSPORT_MAX_BODY_BYTES)
        eng = _resolve_engine(request)
        headers = dict(request.headers)
        idempotency_key = request.headers.get("idempotency-key") or request.headers.get("x-idempotency-key")
        external_ref = request.headers.get("x-external-ref")
        reply_to_url = request.headers.get("x-reply-to-url")
        status_code, payload = await run_in_threadpool(
            accept_inbound_message,
            eng,
            route_code,
            raw_body,
            headers,
            idempotency_key=idempotency_key,
            external_ref=external_ref,
            reply_to_url=reply_to_url,
        )
        return JSONResponse(status_code=status_code, content=payload)

    if mock_enabled:
        relay_app.include_router(mock_b.router)

    return relay_app


app = create_relay_app()
