"""Mock System B & Mock System A router cho kiểm thử End-to-End Relay (Task 1014).

Router này CHỈ được gắn vào FastAPI khi biến môi trường `RECON_RELAY_ENABLE_MOCK_B=true`.
Tuyệt đối không bật ở môi trường UAT/PROD.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import deque
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator

from app.core.audit import _mask_sensitive
from app.core.logging import get_logger
from app.schemas.errors import ErrorCode
from app.schemas.relay import RELAY_MOCK_SCENARIOS
from app.services.relay_heartbeat import is_mock_loopback_allowed, normalize_safe_mock_path

logger = get_logger(__name__)

MockHealthMode = Literal["UP", "DEGRADED", "DOWN"]

_VALID_SCENARIOS: frozenset[str] = frozenset(RELAY_MOCK_SCENARIOS)
_MAX_RECEIVED_ITEMS = 200
_MAX_CALLBACK_CACHE = 200
_MIN_DELAY_MS = 0
_MAX_DELAY_MS = 15000
_DEFAULT_DELAY_MS = 200
_DEFAULT_SLOW_DELAY_MS = 1500

_STATE_LOCK = threading.Lock()
_MOCK_B_HEALTH_MODE: MockHealthMode = "UP"
_MOCK_A_HEALTH_MODE: MockHealthMode = "UP"
_MOCK_A_FAIL_PUSH: bool = False
_MOCK_A_RECEIVED: deque[dict[str, Any]] = deque(maxlen=_MAX_RECEIVED_ITEMS)
_MOCK_B_CALLBACK_INFO: dict[str, dict[str, str]] = {}
_LAST_MOCK_B_CORRELATION_ID: str | None = None

router = APIRouter(tags=["Mock System B & A (Test Only)"])


# ---------------------------------------------------------------------------
# Thread-safe State Accessors
# ---------------------------------------------------------------------------


def _normalize_health_mode(mode: str) -> MockHealthMode:
    cleaned = str(mode or "").strip().upper()
    if cleaned == "UP":
        return "UP"
    if cleaned == "DEGRADED":
        return "DEGRADED"
    if cleaned == "DOWN":
        return "DOWN"
    raise ValueError(f"Chế độ sức khỏe không hợp lệ: {mode!r} (chỉ chấp nhận UP, DEGRADED, DOWN).")


def get_mock_b_health_mode() -> MockHealthMode:
    with _STATE_LOCK:
        return _MOCK_B_HEALTH_MODE


def set_mock_b_health_mode(mode: MockHealthMode) -> MockHealthMode:
    normalized = _normalize_health_mode(mode)
    with _STATE_LOCK:
        global _MOCK_B_HEALTH_MODE
        _MOCK_B_HEALTH_MODE = normalized
        return _MOCK_B_HEALTH_MODE


def get_mock_a_health_mode() -> MockHealthMode:
    with _STATE_LOCK:
        return _MOCK_A_HEALTH_MODE


def set_mock_a_health_mode(mode: MockHealthMode) -> MockHealthMode:
    normalized = _normalize_health_mode(mode)
    with _STATE_LOCK:
        global _MOCK_A_HEALTH_MODE
        _MOCK_A_HEALTH_MODE = normalized
        return _MOCK_A_HEALTH_MODE


def get_mock_a_fail_push() -> bool:
    with _STATE_LOCK:
        return _MOCK_A_FAIL_PUSH


def set_mock_a_fail_push(flag: bool) -> bool:
    with _STATE_LOCK:
        global _MOCK_A_FAIL_PUSH
        _MOCK_A_FAIL_PUSH = bool(flag)
        return _MOCK_A_FAIL_PUSH


def get_mock_a_received() -> list[dict[str, Any]]:
    with _STATE_LOCK:
        return list(_MOCK_A_RECEIVED)


def _record_mock_b_callback_info(
    *,
    correlation_id: str,
    callback_url: str,
    callback_token: str,
    b_ack_ref: str,
    scenario: str,
) -> None:
    if not correlation_id:
        return
    with _STATE_LOCK:
        global _LAST_MOCK_B_CORRELATION_ID
        if correlation_id not in _MOCK_B_CALLBACK_INFO and len(_MOCK_B_CALLBACK_INFO) >= _MAX_CALLBACK_CACHE:
            oldest_key = next(iter(_MOCK_B_CALLBACK_INFO))
            _MOCK_B_CALLBACK_INFO.pop(oldest_key, None)
        _MOCK_B_CALLBACK_INFO[correlation_id] = {
            "correlation_id": correlation_id,
            "callback_url": callback_url,
            "callback_token": callback_token,
            "b_ack_ref": b_ack_ref,
            "scenario": scenario,
        }
        _LAST_MOCK_B_CORRELATION_ID = correlation_id


def get_last_mock_b_callback_info(correlation_id: str | None = None) -> dict[str, str] | None:
    """Lấy thông tin callback gần nhất của Mock B (dùng cho test kích hoạt Late Callback)."""
    with _STATE_LOCK:
        key = str(correlation_id).strip() if correlation_id is not None else (_LAST_MOCK_B_CORRELATION_ID or "")
        if not key:
            return None
        info = _MOCK_B_CALLBACK_INFO.get(key)
        return dict(info) if info is not None else None


def reset_mock_state() -> None:
    """Đưa toàn bộ trạng thái Mock System B & A về mặc định ban đầu."""
    with _STATE_LOCK:
        global _MOCK_B_HEALTH_MODE, _MOCK_A_HEALTH_MODE, _MOCK_A_FAIL_PUSH, _LAST_MOCK_B_CORRELATION_ID
        _MOCK_B_HEALTH_MODE = "UP"
        _MOCK_A_HEALTH_MODE = "UP"
        _MOCK_A_FAIL_PUSH = False
        _MOCK_A_RECEIVED.clear()
        _MOCK_B_CALLBACK_INFO.clear()
        _LAST_MOCK_B_CORRELATION_ID = None


# ---------------------------------------------------------------------------
# Payload & Callback Helpers
# ---------------------------------------------------------------------------


def _parse_json_body(raw_body: bytes) -> Any:
    if not raw_body:
        return {}
    try:
        decoded = raw_body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}
    if not decoded.strip():
        return {}
    try:
        return json.loads(decoded)
    except ValueError:
        return {}


def _first_non_empty_str(*candidates: Any) -> str:
    for val in candidates:
        if val is None:
            continue
        cleaned = str(val).strip()
        if cleaned:
            return cleaned
    return ""


def _parse_delay_ms(scenario: str, *candidates: Any) -> int:
    default_ms = _DEFAULT_SLOW_DELAY_MS if scenario == "SLOW_SUCCESS" else _DEFAULT_DELAY_MS
    for val in candidates:
        if val is None:
            continue
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            return max(_MIN_DELAY_MS, min(_MAX_DELAY_MS, int(val)))
        text_val = str(val).strip()
        if not text_val:
            continue
        try:
            parsed = int(float(text_val))
        except ValueError:
            continue
        return max(_MIN_DELAY_MS, min(_MAX_DELAY_MS, parsed))
    return default_ms


def _sanitize_value(value: Any, *, drop_callback_block: bool = False) -> Any:
    if isinstance(value, Mapping):
        if drop_callback_block:
            filtered = {
                str(raw_k): raw_v
                for raw_k, raw_v in value.items()
                if str(raw_k).lower() not in ("callback", "callback_token")
            }
            return _mask_sensitive(filtered)
        return _mask_sensitive(dict(value))
    return _mask_sensitive(value)


def _is_safe_mock_callback_url(callback_url: str) -> bool:
    """Chặn blind SSRF: Mock System B chỉ được phép gọi callback về loopback `/api/v1/relay/callbacks/`."""
    if not callback_url:
        return False
    if not is_mock_loopback_allowed(callback_url, is_mock_route=True):
        return False
    try:
        parsed = urlparse(callback_url)
    except ValueError:
        return False
    norm_path = normalize_safe_mock_path(parsed.path or "")
    if norm_path is None:
        return False
    return norm_path.startswith("/api/v1/relay/callbacks/")


def _dispatch_callback_in_thread(
    *,
    callback_url: str,
    callback_token: str,
    correlation_id: str,
    delay_ms: int,
    payload: dict[str, Any],
) -> None:
    if not _is_safe_mock_callback_url(callback_url):
        return

    def _runner() -> None:
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)
        cb_headers: dict[str, str] = {"Content-Type": "application/json; charset=utf-8"}
        if callback_token:
            cb_headers["X-Callback-Token"] = callback_token
        if correlation_id:
            cb_headers["X-Correlation-Id"] = correlation_id
        try:
            with httpx.Client(timeout=10.0) as client:
                client.post(callback_url, json=payload, headers=cb_headers)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "mock_b_callback_post_failed",
                correlation_id=correlation_id,
                error_type=type(exc).__name__,
            )

    thread = threading.Thread(
        target=_runner,
        name=f"mock-b-cb-{correlation_id[:16] or 'anon'}",
        daemon=True,
    )
    thread.start()


# ---------------------------------------------------------------------------
# Request DTOs
# ---------------------------------------------------------------------------


class MockHealthModeIn(BaseModel):
    mode: MockHealthMode

    @field_validator("mode", mode="before")
    @classmethod
    def _upper_mode(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v


class MockAFailModeIn(BaseModel):
    fail_push: bool


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/mock/system-b/receive")
async def mock_system_b_receive(request: Request) -> JSONResponse:
    """Tiếp nhận message từ Relay Worker và phản hồi/gọi ngược Callback theo 5 kịch bản."""
    raw_body = await request.body()
    parsed = _parse_json_body(raw_body)
    body_dict: dict[str, Any] = dict(parsed) if isinstance(parsed, Mapping) else {}
    nested_cb = body_dict.get("callback")
    cb_block: Mapping[str, Any] = nested_cb if isinstance(nested_cb, Mapping) else {}
    headers_ci = {k.lower(): v for k, v in request.headers.items()}

    callback_url = _first_non_empty_str(
        headers_ci.get("x-callback-url"),
        cb_block.get("url"),
        body_dict.get("callback_url"),
    )
    callback_token = _first_non_empty_str(
        headers_ci.get("x-callback-token"),
        cb_block.get("token"),
        body_dict.get("callback_token"),
    )
    correlation_id = _first_non_empty_str(
        headers_ci.get("x-correlation-id"),
        cb_block.get("correlation_id"),
        body_dict.get("correlation_id"),
    )

    raw_scenario = _first_non_empty_str(
        headers_ci.get("x-mock-scenario"),
        body_dict.get("scenario"),
        body_dict.get("_mock_scenario"),
        "SUCCESS",
    ).upper()
    scenario = raw_scenario if raw_scenario in _VALID_SCENARIOS else "SUCCESS"

    delay_ms = _parse_delay_ms(
        scenario,
        headers_ci.get("x-mock-delay-ms"),
        body_dict.get("delay_ms"),
        body_dict.get("_mock_delay_ms"),
    )

    if callback_url and not _is_safe_mock_callback_url(callback_url):
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "code": ErrorCode.SSRF_BLOCKED.value,
                "message": "URL callback của Mock System B chỉ cho phép gọi về loopback /api/v1/relay/callbacks/.",
            },
        )

    ack_ref = f"B-ACK-{uuid.uuid4().hex[:10].upper()}"
    _record_mock_b_callback_info(
        correlation_id=correlation_id,
        callback_url=callback_url,
        callback_token=callback_token,
        b_ack_ref=ack_ref,
        scenario=scenario,
    )

    if scenario == "REJECT_ACK_500":
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": "Mock System B từ chối tiếp nhận (HTTP 500)"},
        )

    if scenario == "TIMEOUT_NO_CALLBACK":
        return JSONResponse(
            status_code=202,
            content={
                "ok": True,
                "b_ack_ref": ack_ref,
                "status": "ACCEPTED",
                "scenario": scenario,
            },
        )

    sanitized_echo = _sanitize_value(body_dict, drop_callback_block=True)
    if scenario == "CALLBACK_BUSINESS_ERROR":
        cb_payload: dict[str, Any] = {
            "status": "ERROR",
            "correlation_id": correlation_id,
            "b_ack_ref": ack_ref,
            "error_code": "B_BUSINESS_RULE_FAILED",
            "error_message": "Hệ thống B từ chối nghiệp vụ theo kịch bản kiểm thử",
            "result": {
                "processed_by": "mock-system-b",
                "scenario": scenario,
            },
        }
    else:
        cb_payload = {
            "status": "SUCCESS",
            "correlation_id": correlation_id,
            "b_ack_ref": ack_ref,
            "result": {
                "processed_by": "mock-system-b",
                "scenario": scenario,
                "echo": sanitized_echo,
            },
        }

    _dispatch_callback_in_thread(
        callback_url=callback_url,
        callback_token=callback_token,
        correlation_id=correlation_id,
        delay_ms=delay_ms,
        payload=cb_payload,
    )

    return JSONResponse(
        status_code=202,
        content={
            "ok": True,
            "b_ack_ref": ack_ref,
            "status": "ACCEPTED",
            "scenario": scenario,
        },
    )


@router.get("/mock/system-b/health")
def mock_system_b_health() -> JSONResponse:
    """Endpoint giả lập Heartbeat của Hệ thống B (UP/DEGRADED -> 200, DOWN -> 503)."""
    mode = get_mock_b_health_mode()
    status_code = 503 if mode == "DOWN" else 200
    return JSONResponse(
        status_code=status_code,
        content={"status": mode, "service": "mock-system-b"},
    )


@router.post("/mock/system-b/health-mode")
def mock_system_b_set_health_mode(body: MockHealthModeIn) -> JSONResponse:
    """Chuyển trạng thái giả lập sức khỏe của Mock System B (UP/DEGRADED/DOWN)."""
    updated = set_mock_b_health_mode(body.mode)
    return JSONResponse(status_code=200, content={"ok": True, "mode": updated})


@router.post("/mock/system-a/callback")
async def mock_system_a_callback(request: Request) -> JSONResponse:
    """Nhận kết quả Push từ Relay Worker về Mock System A (có hỗ trợ giả lập lỗi 500)."""
    raw_body = await request.body()
    parsed = _parse_json_body(raw_body)
    body_dict: dict[str, Any] = dict(parsed) if isinstance(parsed, Mapping) else {}
    headers_ci = {k.lower(): v for k, v in request.headers.items()}

    if get_mock_a_fail_push():
        return JSONResponse(
            status_code=500,
            content={"ok": False, "error": "Mock System A giả lập lỗi nhận Push (500)"},
        )

    correlation_id = _first_non_empty_str(
        headers_ci.get("x-correlation-id"),
        body_dict.get("correlation_id"),
    ) or None
    relay_status = _first_non_empty_str(
        headers_ci.get("x-relay-status"),
        body_dict.get("status"),
    ) or None
    relay_route = _first_non_empty_str(headers_ci.get("x-relay-route")) or None

    summary: dict[str, Any] = {
        "correlation_id": correlation_id,
        "relay_status": relay_status,
        "relay_route": relay_route,
        "payload": _sanitize_value(parsed),
        "received_at": datetime.now(timezone.utc).isoformat(),
    }
    with _STATE_LOCK:
        _MOCK_A_RECEIVED.append(summary)

    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "received": True,
            "correlation_id": correlation_id,
        },
    )


@router.post("/mock/system-a/fail-mode")
def mock_system_a_set_fail_mode(body: MockAFailModeIn) -> JSONResponse:
    """Bật/tắt chế độ giả lập lỗi 500 khi Relay đẩy kết quả Push về Mock System A."""
    updated = set_mock_a_fail_push(body.fail_push)
    return JSONResponse(status_code=200, content={"ok": True, "fail_push": updated})


@router.get("/mock/system-a/health")
def mock_system_a_health() -> JSONResponse:
    """Endpoint giả lập Heartbeat của Hệ thống A (UP/DEGRADED -> 200, DOWN -> 503)."""
    mode = get_mock_a_health_mode()
    status_code = 503 if mode == "DOWN" else 200
    return JSONResponse(
        status_code=status_code,
        content={"status": mode, "service": "mock-system-a"},
    )


@router.get("/mock/system-a/received")
def mock_system_a_received() -> JSONResponse:
    """Trả danh sách các bản tin Push gần nhất mà Mock System A đã tiếp nhận (tối đa 200 mục)."""
    return JSONResponse(status_code=200, content={"ok": True, "items": get_mock_a_received()})
