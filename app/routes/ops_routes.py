"""Flask endpoints thu thập lỗi Client JS & telemetry nhẹ cho App Shell (Task 1004)."""

from __future__ import annotations

import threading
import time
from typing import Any

from flask import Blueprint, jsonify, request
from pydantic import ValidationError

from app.core.session import get_current_ctx
from app.schemas.ops_incident import OpsClientErrorDTO
from app.services.ops_incident import record_client_error

ops_bp = Blueprint("ops_routes", __name__)

_RATE_LOCK = threading.Lock()
_CLIENT_ERROR_RATE_MAP: dict[str, list[float]] = {}
_RATE_WINDOW_SEC = 60.0
_RATE_MAX_HITS = 15


def _allow_rate_limit(key: str) -> bool:
    now = time.monotonic()
    cutoff = now - _RATE_WINDOW_SEC
    with _RATE_LOCK:
        hits = [ts for ts in _CLIENT_ERROR_RATE_MAP.get(key, []) if ts >= cutoff]
        if len(hits) >= _RATE_MAX_HITS:
            _CLIENT_ERROR_RATE_MAP[key] = hits
            return False
        hits.append(now)
        _CLIENT_ERROR_RATE_MAP[key] = hits
        return True


@ops_bp.route("/api/ops-client-error", methods=["POST"])
def ingest_client_error() -> Any:
    """Nhận lỗi JavaScript từ trình duyệt (chỉ cho phép phiên đã đăng nhập, có rate-limit)."""
    ctx = get_current_ctx()
    if ctx is None:
        return jsonify({"ok": False, "code": "UNAUTHENTICATED", "message": "Chưa đăng nhập."}), 401

    rate_key = f"u:{ctx.user_id}"
    if not _allow_rate_limit(rate_key):
        return (
            jsonify({"ok": False, "code": "RATE_LIMITED", "message": "Gửi quá nhiều báo cáo lỗi liên tiếp."}),
            429,
        )

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": "Payload không hợp lệ."}), 400

    try:
        dto = OpsClientErrorDTO.model_validate(payload)
    except ValidationError as exc:
        return jsonify({"ok": False, "code": "VALIDATION_ERROR", "message": str(exc)}), 400

    res = record_client_error(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return jsonify({"ok": False, "code": res.code, "message": res.message}), 400

    return jsonify({"ok": True, "id": res.data.get("id"), "request_id": res.data.get("request_id")}), 200
