from __future__ import annotations

from pathlib import Path
from typing import Any

from flask import Blueprint, abort, send_file

from app.core.config import get_settings
from app.core.session import get_current_ctx
from app.schemas.errors import ErrorCode
from app.services.file_service import get_file
from app.services.report_export import download_export as download_report_export

file_bp = Blueprint("file_routes", __name__)


def _resolve_confined_storage_path(raw_path: str | Path) -> Path | None:
    """Chuẩn hóa đường dẫn thực tế và chỉ cho phép đọc file nằm trong RECON_STORAGE_DIR."""
    try:
        resolved = Path(raw_path).resolve()
        settings = get_settings()
        allowed_roots = (
            settings.storage_dir.resolve(),
            Path(settings.RECON_STORAGE_DIR).resolve(),
        )
        if any(resolved.is_relative_to(root) for root in allowed_roots):
            return resolved
    except Exception:
        return None
    return None


@file_bp.route("/download/report-export/<int:export_id>", methods=["GET"])
def download_report_export_file(export_id: int) -> Any:
    """Tải file export báo cáo — task 27 bước 2 (Q5).

    Quyền do service download_export quyết: owner scope + ADMIN bypass;
    không tìm thấy/file mất 404. Chưa đăng nhập: app guard chuyển về
    /login (302) trước khi route chạy; abort(401) ở đây là phòng thủ sâu.
    """
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    res = download_report_export(ctx, export_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.NOT_FOUND:
            abort(404)
        abort(403)

    export_path = _resolve_confined_storage_path(str(res.data["file_path"]))
    if export_path is None:
        abort(403)
    if not export_path.exists():
        abort(404)

    return send_file(
        export_path,
        as_attachment=True,
        download_name=str(res.data["file_name"]),
    )


@file_bp.route("/download/file/<int:file_id>", methods=["GET"])
def download_file(file_id: int) -> Any:
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    res = get_file(ctx, file_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.TEMP_DATA_PURGED:
            return "File Excel gốc đã bị xóa theo yêu cầu.", 410
        if res.code == ErrorCode.NOT_FOUND:
            abort(404)
        abort(403)

    f_info: dict[str, Any] = res.data
    storage_path = _resolve_confined_storage_path(str(f_info["storage_path"]))
    if storage_path is None:
        abort(403)
    if not storage_path.exists():
        return "File Excel gốc không còn trên máy chủ.", 410

    return send_file(
        storage_path,
        as_attachment=True,
        download_name=f_info["original_name"],
    )


@file_bp.route("/download/export/<int:run_id>", methods=["GET"])
def download_export(run_id: int) -> Any:
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.run_service import export_run

    res = export_run(ctx, run_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.NOT_FOUND:
            abort(404)
        abort(403)

    export_path = _resolve_confined_storage_path(str(res.data["export_path"]))
    if export_path is None:
        abort(403)
    if not export_path.exists():
        abort(404)

    return send_file(
        export_path,
        as_attachment=True,
        download_name=f"ReconHub_Run_{run_id}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@file_bp.route("/download/ocr-doc/<int:doc_id>", methods=["GET"])
def download_ocr_doc(doc_id: int) -> Any:
    """Phục vụ tệp chứng từ gốc an toàn cho khung xem Side-by-Side (Task 128)."""
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.ocr_studio import get_ocr_doc_detail

    res = get_ocr_doc_detail(ctx, doc_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.OCR_DOC_NOT_FOUND:
            abort(404)
        abort(403)

    doc_info: dict[str, Any] = res.data
    if doc_info.get("is_purged"):
        return "Tệp chứng từ gốc đã được xóa theo yêu cầu người dùng.", 410

    storage_path = _resolve_confined_storage_path(str(doc_info.get("storage_path") or ""))
    if storage_path is None:
        abort(403)
    if not storage_path.exists():
        return "Tệp chứng từ gốc không còn trên máy chủ.", 410

    ext = str(doc_info.get("file_ext") or "").lower()
    inline_exts = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".xml"}
    return send_file(
        storage_path,
        as_attachment=ext not in inline_exts,
        download_name=str(doc_info.get("file_name") or storage_path.name),
    )


@file_bp.route("/download/ocr-export/<int:doc_id>", methods=["GET"])
def download_ocr_export(doc_id: int) -> Any:
    """Xuất và tải file Excel (.xlsx) 2 sheet cho chứng từ OCR (Task 128)."""
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.ocr_studio import export_ocr_doc_excel

    res = export_ocr_doc_excel(ctx, doc_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.OCR_DOC_NOT_FOUND:
            abort(404)
        abort(403)

    export_path = _resolve_confined_storage_path(str(res.data.get("export_path") or ""))
    if export_path is None:
        abort(403)
    if not export_path.exists():
        abort(404)

    return send_file(
        export_path,
        as_attachment=True,
        download_name=str(res.data.get("file_name") or f"OCR_Doc_{doc_id}.xlsx"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@file_bp.route("/download/chat-attachment/<int:attachment_id>", methods=["GET"])
def download_chat_attachment(attachment_id: int) -> Any:
    """Tải tệp đính kèm Chat nội bộ an toàn (Task 131 — anti-IDOR, confined, as_attachment)."""
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.chat import get_chat_attachment_for_download

    res = get_chat_attachment_for_download(ctx, attachment_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.CHAT_FILE_PURGED:
            return "Tệp đính kèm đã được xóa theo yêu cầu người dùng.", 410
        if res.code == ErrorCode.CHAT_ATTACHMENT_NOT_FOUND:
            abort(404)
        abort(403)

    storage_path = _resolve_confined_storage_path(str(res.data.get("storage_path") or ""))
    if storage_path is None:
        abort(403)
    if not storage_path.exists():
        return "Tệp đính kèm không còn trên máy chủ.", 410

    resp = send_file(
        storage_path,
        as_attachment=True,
        download_name=str(res.data.get("file_name") or storage_path.name),
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@file_bp.route("/download/ai-analyst-export/<int:msg_id>", methods=["GET"])
def download_ai_analyst_export(msg_id: int) -> Any:
    """Tải file Excel/Word từ AI Report Analyst (Task 1003 — anti-IDOR, confined, as_attachment)."""
    from flask import request

    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    fmt = str(request.args.get("fmt") or "xlsx").strip().lower()
    if fmt not in ("xlsx", "docx"):
        abort(400)

    from app.services.ai_analyst import prepare_export_file

    res = prepare_export_file(ctx, msg_id, fmt)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.NOT_FOUND:
            abort(404)
        abort(403)

    export_path = _resolve_confined_storage_path(str(res.data.get("file_path") or ""))
    if export_path is None:
        abort(403)
    if not export_path.exists():
        abort(404)

    resp = send_file(
        export_path,
        as_attachment=True,
        download_name=str(res.data.get("file_name") or export_path.name),
        mimetype=str(res.data.get("media_type") or "application/octet-stream"),
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@file_bp.route("/download/support-attachment/<int:attachment_id>", methods=["GET"])
def download_support_attachment(attachment_id: int) -> Any:
    """Tải hoặc xem inline ảnh chụp phiếu sự cố (Task 1004 — anti-IDOR, confined, nosniff)."""
    from flask import request

    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.ops_incident import get_support_attachment_for_download

    res = get_support_attachment_for_download(ctx, attachment_id)
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.NOT_FOUND:
            abort(404)
        abort(403)

    att_path = _resolve_confined_storage_path(str(res.data.get("abs_path") or ""))
    if att_path is None:
        abort(403)
    if not att_path.exists():
        abort(404)

    inline_mode = str(request.args.get("inline") or "") == "1"
    resp = send_file(
        att_path,
        as_attachment=not inline_mode,
        download_name=str(res.data.get("file_name") or att_path.name),
        mimetype=str(res.data.get("mime_type") or "application/octet-stream"),
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@file_bp.route("/download/bug-report-export", methods=["GET"])
def download_bug_report_export() -> Any:
    """Tải báo cáo tiến độ xử lý Bug (CSV / Excel) — Task 1010 (ACL + Formula-safe + no-store)."""
    import io

    from flask import request

    ctx = get_current_ctx()
    if ctx is None:
        abort(401)

    from app.services.ops_incident import export_bug_report

    fmt = str(request.args.get("fmt") or "xlsx").strip().lower()
    team_code = (request.args.get("team") or "").strip() or None
    status = (request.args.get("status") or "").strip() or None
    source = (request.args.get("source") or "").strip() or None
    view_mode = (request.args.get("scope") or "").strip() or None
    from_date = (request.args.get("from_date") or "").strip() or None
    to_date = (request.args.get("to_date") or "").strip() or None

    res = export_bug_report(
        ctx,
        fmt=fmt,
        team_code=team_code,
        status=status,
        source=source,
        view_mode=view_mode,
        from_date=from_date,
        to_date=to_date,
    )
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.VALIDATION_ERROR:
            abort(400)
        abort(403)

    buf = io.BytesIO(bytes(res.data["bytes"]))
    resp = send_file(
        buf,
        as_attachment=True,
        download_name=str(res.data["file_name"]),
        mimetype=str(res.data["media_type"]),
    )
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
