"""FastAPI Router cho Động cơ Inbound Data API Cấu hình hóa (Task 1015).

Endpoints:
- `POST   /api/v1/ingest/oauth/token` : Cấp phát Bearer JWT theo OAuth2 Client Credentials (RFC 6749).
- `POST   /api/v1/ingest/{api_code}`  : Tiếp nhận & ghi dữ liệu (SYNC 200/422 hoặc ASYNC 202).
- `PUT    /api/v1/ingest/{api_code}`  : Cập nhật/Upsert dữ liệu theo cấu hình API.
- `DELETE /api/v1/ingest/{api_code}`  : Xóa mềm/Xóa cứng theo khóa nghiệp vụ cấu hình.
"""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from app.schemas.errors import ErrorCode
from app.services.inbound_api import ingest_inbound_api_request_with_headers, issue_inbound_oauth2_token
from relay_api.http_utils import TRANSPORT_MAX_BODY_BYTES, read_bounded_body, resolve_engine

router = APIRouter(tags=["Inbound Data API"])

_OAUTH_TOKEN_MAX_BYTES = 16 * 1024  # 16 KB
_NO_STORE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
}


def _extract_basic_auth(auth_header: str | None) -> tuple[str | None, str | None]:
    if not auth_header:
        return None, None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "basic":
        return None, None
    try:
        decoded = base64.b64decode(parts[1].strip()).decode("utf-8")
    except Exception:
        return None, None
    if ":" not in decoded:
        return None, None
    cid, csec = decoded.split(":", 1)
    return cid, csec


def _parse_oauth_token_body(raw_body: bytes, content_type: str) -> dict[str, str]:
    ctype = (content_type or "").lower()
    text_body = raw_body.decode("utf-8", errors="replace").strip()
    if not text_body:
        return {}
    if "application/json" in ctype or text_body.startswith("{"):
        try:
            loaded = json.loads(text_body)
        except ValueError:
            return {}
        if isinstance(loaded, dict):
            return {str(k): str(v) for k, v in loaded.items() if v is not None}
        return {}
    parsed = parse_qs(text_body, keep_blank_values=False)
    return {k: vals[0] for k, vals in parsed.items() if vals}


@router.post("/api/v1/ingest/oauth/token")
async def inbound_oauth_token(request: Request) -> JSONResponse:
    """Cấp phát Bearer JWT ngắn hạn theo chuẩn OAuth2 Client Credentials (RFC 6749)."""
    raw_body = await read_bounded_body(
        request,
        _OAUTH_TOKEN_MAX_BYTES,
        error_code=ErrorCode.INGEST_API_PAYLOAD_TOO_LARGE,
    )
    params = _parse_oauth_token_body(raw_body, request.headers.get("content-type", ""))
    grant_type = params.get("grant_type", "").strip()
    if grant_type != "client_credentials":
        return JSONResponse(
            status_code=400,
            headers=_NO_STORE_HEADERS,
            content={
                "ok": False,
                "error": "unsupported_grant_type",
                "code": ErrorCode.INGEST_API_OAUTH_INVALID.value,
                "message": "Chỉ hỗ trợ grant_type='client_credentials'.",
            },
        )

    basic_id, basic_secret = _extract_basic_auth(request.headers.get("authorization"))
    client_id = params.get("client_id") or basic_id or ""
    client_secret = params.get("client_secret") or basic_secret or ""
    scope = params.get("scope")
    api_code = params.get("api_code")

    eng = resolve_engine(request)
    status_code, payload = await run_in_threadpool(
        issue_inbound_oauth2_token,
        eng,
        client_id=client_id,
        client_secret=client_secret,
        requested_scope=scope,
        api_code=api_code,
    )
    return JSONResponse(status_code=status_code, content=payload, headers=_NO_STORE_HEADERS)


async def _handle_ingest(api_code: str, http_method: str, request: Request) -> Response:
    raw_body = await read_bounded_body(
        request,
        TRANSPORT_MAX_BODY_BYTES,
        error_code=ErrorCode.INGEST_API_PAYLOAD_TOO_LARGE,
    )
    eng = resolve_engine(request)
    headers = dict(request.headers)
    client_ip: str | None = request.client.host if request.client is not None else None
    status_code, payload, custom_headers = await run_in_threadpool(
        ingest_inbound_api_request_with_headers,
        eng,
        api_code,
        http_method,
        raw_body,
        headers,
        client_ip=client_ip,
    )
    no_store_lower = {k.lower() for k in _NO_STORE_HEADERS}
    safe_custom = {k: v for k, v in custom_headers.items() if k.lower() not in no_store_lower}
    resp_headers = {**safe_custom, **_NO_STORE_HEADERS}
    if status_code in (204, 304):
        return Response(status_code=status_code, headers=resp_headers)
    return JSONResponse(status_code=status_code, content=payload, headers=resp_headers)


@router.post("/api/v1/ingest/{api_code}")
async def ingest_post(api_code: str, request: Request) -> Response:
    """Tiếp nhận dữ liệu Inbound Data API qua HTTP POST (SYNC 200/422 hoặc ASYNC 202)."""
    return await _handle_ingest(api_code, "POST", request)


@router.put("/api/v1/ingest/{api_code}")
async def ingest_put(api_code: str, request: Request) -> Response:
    """Cập nhật / Upsert dữ liệu Inbound Data API qua HTTP PUT."""
    return await _handle_ingest(api_code, "PUT", request)


@router.delete("/api/v1/ingest/{api_code}")
async def ingest_delete(api_code: str, request: Request) -> Response:
    """Xóa mềm / Xóa cứng bản ghi Inbound Data API theo khóa nghiệp vụ qua HTTP DELETE."""
    return await _handle_ingest(api_code, "DELETE", request)
