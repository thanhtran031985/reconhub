"""Flask Blueprint cổng Web API nạp chứng từ OCR & tra cứu trạng thái (Task 130).

- ``POST /api/v1/ocr/ingest/<channel_code>``:
  - Xác thực ``Authorization: Bearer <token>`` hoặc ``X-API-Key: <token>`` hằng thời gian.
  - Hỗ trợ ``multipart/form-data`` (trường ``files``/``file``) và ``application/json``
    (base64 1 tệp hoặc mảng ``files``).
  - Kiểm tra giới hạn dung lượng chống tràn RAM (HTTP 413), kiểm tra đuôi file (HTTP 400),
    chống trùng SHA-256 / ``external_ref_id`` (HTTP 409 nếu toàn bộ trùng).
  - Trả ``202 Accepted`` + ``Cache-Control: no-store``.
- ``GET /api/v1/ocr/ingest/<channel_code>/docs/<int:doc_id>``:
  - Cùng xác thực API Key, chống IDOR (chỉ trả chứng từ thuộc đúng kênh đó).
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any

from flask import Blueprint, Response, jsonify, request

from app.db.engine import get_recon_engine
from app.schemas.errors import ErrorCode, ServiceError
from app.services.ocr_ingest import (
    authenticate_http_ingest_channel,
    get_http_api_doc_status,
    ingest_files_for_channel,
)

ocr_ingest_bp = Blueprint("ocr_ingest_routes", __name__)


def _json_no_store(body: dict[str, Any], status_code: int) -> Response:
    resp = jsonify(body)
    resp.status_code = status_code
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _extract_api_key() -> str:
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return (request.headers.get("X-API-Key") or "").strip()


def _parse_json_ingest_body(max_file_mb: int) -> tuple[list[dict[str, Any]], str | None, str | None, int]:
    """Đọc thân JSON có giới hạn byte chống tràn RAM. Trả ``(items, doc_type_override, err_msg, status)``."""
    # Base64 nở ~1.37 lần + overhead metadata
    max_body_bytes = int(max_file_mb * 1024 * 1024 * 1.45) + 1024 * 1024
    if request.content_length is not None and request.content_length > max_body_bytes:
        return [], None, f"Dữ liệu gửi lên vượt quá giới hạn tối đa ({max_file_mb} MB).", 413

    raw_bytes = request.stream.read(max_body_bytes + 1)
    if len(raw_bytes) > max_body_bytes:
        return [], None, f"Dữ liệu gửi lên vượt quá giới hạn tối đa ({max_file_mb} MB).", 413

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return [], None, "Nội dung JSON không hợp lệ.", 400

    if not isinstance(payload, dict):
        return [], None, "Nội dung JSON phải là đối tượng (object).", 400

    doc_type_override = str(payload.get("doc_type_code") or "").strip().upper() or None
    top_ext_ref = str(payload.get("external_ref_id") or "").strip() or None

    raw_list: list[Any]
    if isinstance(payload.get("files"), list):
        raw_list = payload["files"]
    elif payload.get("filename") and payload.get("content_base64"):
        raw_list = [payload]
    else:
        return [], None, "Thiếu trường 'filename' và 'content_base64' (hoặc mảng 'files').", 400

    items: list[dict[str, Any]] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            return [], None, "Mỗi phần tử trong mảng 'files' phải là đối tượng JSON.", 400
        fname = str(entry.get("filename") or entry.get("file_name") or "").strip()
        b64_raw = str(entry.get("content_base64") or "").strip()
        if not fname or not b64_raw:
            return [], None, "Mỗi tệp cần có đủ 'filename' và 'content_base64'.", 400
        if "," in b64_raw and b64_raw.lower().startswith("data:"):
            b64_raw = b64_raw.split(",", 1)[1]
        try:
            decoded = base64.b64decode(b64_raw, validate=True)
        except (binascii.Error, ValueError):
            return [], None, f"Nội dung base64 của tệp '{fname}' không hợp lệ.", 400
        items.append(
            {
                "file_name": fname,
                "content": decoded,
                "external_ref_id": str(entry.get("external_ref_id") or top_ext_ref or "").strip() or None,
                "source_original_path": None,
            }
        )
    return items, doc_type_override, None, 200


def _parse_multipart_ingest_body(max_file_mb: int) -> tuple[list[dict[str, Any]], str | None, str | None, int]:
    max_file_bytes = max_file_mb * 1024 * 1024
    # Cho phép tổng request đến tối đa 5x kích thước 1 file (lô nhiều tệp) nhưng kiểm chặt từng file
    max_total_bytes = max_file_bytes * 5 + 2 * 1024 * 1024
    if request.content_length is not None and request.content_length > max_total_bytes:
        return [], None, f"Tổng dung lượng tải lên vượt quá giới hạn cho phép ({max_file_mb} MB/tệp).", 413

    uploaded = request.files.getlist("files") or request.files.getlist("file")
    if not uploaded:
        return [], None, "Thiếu tệp tải lên trong trường 'files' (hoặc 'file').", 400
    if len(uploaded) > 50:
        return [], None, "Mỗi lượt nạp chỉ nhận tối đa 50 tệp.", 400

    doc_type_override = (request.form.get("doc_type_code") or "").strip().upper() or None
    ext_ref = (request.form.get("external_ref_id") or "").strip() or None

    items: list[dict[str, Any]] = []
    for storage in uploaded:
        fname = (storage.filename or "").strip()
        if not fname:
            return [], None, "Tên tệp tải lên không được để trống.", 400
        chunk = storage.stream.read(max_file_bytes + 1)
        if len(chunk) > max_file_bytes:
            return [], None, f"Tệp '{fname}' vượt quá giới hạn {max_file_mb} MB.", 413
        items.append(
            {
                "file_name": fname,
                "content": chunk,
                "external_ref_id": ext_ref,
                "source_original_path": None,
            }
        )
    return items, doc_type_override, None, 200


@ocr_ingest_bp.route("/api/v1/ocr/ingest/<string:channel_code>", methods=["POST"])
def ingest_ocr_via_http_api(channel_code: str) -> Response:
    """Tiếp nhận tệp chứng từ từ hệ thống ngoài, xếp hàng OCR nền và trả ``202 Accepted``."""
    provided_key = _extract_api_key()
    eng = get_recon_engine()
    channel, auth_err, auth_status = authenticate_http_ingest_channel(channel_code, provided_key, engine=eng)
    if channel is None:
        return _json_no_store({"ok": False, "code": ErrorCode.OCR_CHANNEL_AUTH_FAILED, "message": auth_err}, auth_status)

    max_file_mb = int(channel.get("max_file_mb") or 25)
    content_type = (request.content_type or "").lower()
    if "multipart/form-data" in content_type:
        items, doc_type_override, parse_err, parse_status = _parse_multipart_ingest_body(max_file_mb)
    elif "application/json" in content_type:
        items, doc_type_override, parse_err, parse_status = _parse_json_ingest_body(max_file_mb)
    else:
        return _json_no_store(
            {
                "ok": False,
                "code": ErrorCode.VALIDATION_ERROR,
                "message": "Chỉ hỗ trợ Content-Type 'multipart/form-data' hoặc 'application/json'.",
            },
            415,
        )

    if parse_err is not None:
        err_code = ErrorCode.FILE_TOO_LARGE if parse_status == 413 else ErrorCode.VALIDATION_ERROR
        return _json_no_store({"ok": False, "code": err_code, "message": parse_err}, parse_status)

    actor = f"api:{channel['code']}"
    try:
        summary = ingest_files_for_channel(
            eng,
            channel,
            items,
            actor=actor,
            doc_type_override=doc_type_override,
        )
    except ServiceError as exc:
        return _json_no_store({"ok": False, "code": exc.code, "message": exc.message}, 400)

    created_ids = summary["created_doc_ids"]
    duplicates = summary["duplicates"]
    rejected = summary["rejected"]

    if not created_ids:
        if duplicates and not rejected:
            return _json_no_store(
                {
                    "ok": False,
                    "code": ErrorCode.OCR_DOC_DUPLICATE,
                    "message": "Chứng từ đã được nạp trước đó (trùng khóa chống nạp lặp).",
                    "duplicates": duplicates,
                },
                409,
            )
        first_rej = rejected[0] if rejected else {}
        rej_code = first_rej.get("code") or ErrorCode.VALIDATION_ERROR
        status_code = 413 if rej_code == ErrorCode.FILE_TOO_LARGE else 400
        return _json_no_store(
            {
                "ok": False,
                "code": rej_code,
                "message": first_rej.get("reason") or "Không có tệp hợp lệ để nạp.",
                "rejected": rejected,
                "duplicates": duplicates,
            },
            status_code,
        )

    return _json_no_store(
        {
            "ok": True,
            "status": "QUEUED",
            "channel_code": channel["code"],
            "batch_id": summary["batch_id"],
            "doc_ids": created_ids,
            "duplicates": duplicates,
            "rejected": rejected,
        },
        202,
    )


@ocr_ingest_bp.route("/api/v1/ocr/ingest/<string:channel_code>/docs/<int:doc_id>", methods=["GET"])
def get_ocr_ingested_doc_status(channel_code: str, doc_id: int) -> Response:
    """Tra cứu trạng thái và kết quả trích xuất OCR của chứng từ thuộc đúng kênh API (chống IDOR)."""
    provided_key = _extract_api_key()
    eng = get_recon_engine()
    channel, auth_err, auth_status = authenticate_http_ingest_channel(channel_code, provided_key, engine=eng)
    if channel is None:
        return _json_no_store({"ok": False, "code": ErrorCode.OCR_CHANNEL_AUTH_FAILED, "message": auth_err}, auth_status)

    data = get_http_api_doc_status(channel, doc_id, engine=eng)
    if data is None:
        return _json_no_store(
            {
                "ok": False,
                "code": ErrorCode.OCR_DOC_NOT_FOUND,
                "message": f"Không tìm thấy chứng từ id={doc_id} thuộc kênh '{channel['code']}'.",
            },
            404,
        )

    return _json_no_store({"ok": True, "data": data}, 200)
