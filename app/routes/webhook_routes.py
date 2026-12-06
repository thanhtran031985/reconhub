"""Flask route nhận Inbound Webhook (`POST /api/v1/webhooks/<endpoint_code>`)."""

from __future__ import annotations

from typing import Any

from flask import Blueprint, jsonify, request

from app.schemas.errors import ErrorCode
from app.schemas.webhook import DEFAULT_MAX_PAYLOAD_BYTES, MAX_ALLOWED_PAYLOAD_BYTES
from app.services.webhook_inbound import (
    load_active_endpoint_by_code,
    receive_inbound_webhook,
)

webhook_bp = Blueprint("webhook_inbound", __name__)


@webhook_bp.route("/api/v1/webhooks/<string:endpoint_code>", methods=["POST"])
def post_inbound_webhook(endpoint_code: str) -> Any:
    """Cổng HTTP nhận sự kiện/dữ liệu đẩy từ hệ thống ngoài (xác thực HMAC-SHA256 / Bearer Token)."""
    ep = load_active_endpoint_by_code(endpoint_code)
    if ep is None:
        resp = jsonify(
            {
                "ok": False,
                "code": str(ErrorCode.WEBHOOK_NOT_FOUND),
                "message": "Không tìm thấy cổng nhận Webhook hoặc cổng đang tạm khóa.",
            }
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp, 404

    max_bytes = min(max(int(ep["MAX_PAYLOAD_BYTES"] or DEFAULT_MAX_PAYLOAD_BYTES), 1), MAX_ALLOWED_PAYLOAD_BYTES)
    content_len = request.content_length
    if content_len is not None and content_len > max_bytes:
        resp = jsonify(
            {
                "ok": False,
                "code": str(ErrorCode.WEBHOOK_PAYLOAD_TOO_LARGE),
                "message": f"Kích thước payload vượt quá giới hạn cho phép ({max_bytes} bytes).",
            }
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp, 413

    # Đọc tối đa max_bytes + 1 từ stream để chống tràn bộ nhớ khi không có Content-Length (chunked)
    raw_body = request.stream.read(max_bytes + 1)
    headers_map = {str(k): str(v) for k, v in request.headers.items()}
    status_code, body_dict = receive_inbound_webhook(
        endpoint_code,
        raw_body,
        headers_map,
        source_ip=request.remote_addr,
        content_length=content_len,
        preloaded_endpoint=ep,
    )
    resp = jsonify(body_dict)
    resp.headers["Cache-Control"] = "no-store"
    return resp, status_code
