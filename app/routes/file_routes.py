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
