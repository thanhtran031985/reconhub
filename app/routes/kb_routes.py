"""Flask Download Routes cho AI Engineering Playbook & Starter Kit (Task 999).

Cung cấp 2 endpoint tải tệp an toàn có kiểm tra phiên đăng nhập & quyền menu ``ai_playbook``:
- ``GET|POST /download/ai-playbook-kit``: tải gói Starter Kit Hybrid Đa-AI (``.zip``).
- ``GET /download/ai-playbook-bundle``: tải tệp trao đổi liên dự án ``kb-bundle.json``.
"""

from __future__ import annotations

import io
import json
import re
from typing import Any

from flask import Blueprint, abort, jsonify, request, send_file
from pydantic import ValidationError

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.schemas.ai_playbook import KB_AI_TARGETS, KbBundleExportOptionsDTO
from app.schemas.errors import ErrorCode, ServiceError
from app.services.ai_playbook import (
    export_kb_bundle_json,
    export_starter_kit_zip,
    resolve_kb_screenshot_file,
)
from app.services.perm import effective_menus

kb_bp = Blueprint("kb_routes", __name__)

_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_\-]+")


def _require_kb_ctx() -> Ctx:
    ctx = get_current_ctx()
    if ctx is None:
        abort(401)
    if "ai_playbook" not in effective_menus(ctx):
        abort(403)
    return ctx


def _parse_bool(raw: Any, *, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "y", "on"}:
        return True
    if text in {"0", "false", "no", "n", "off"}:
        return False
    return default


def _parse_str_list(raw_values: list[str] | Any) -> list[str]:
    if raw_values is None:
        return []
    if isinstance(raw_values, str):
        return [part.strip() for part in raw_values.split(",") if part.strip()]
    out: list[str] = []
    if isinstance(raw_values, (list, tuple)):
        for entry in raw_values:
            for part in str(entry or "").split(","):
                cleaned = part.strip()
                if cleaned:
                    out.append(cleaned)
    return out


def _derive_project_code(project_name: str, explicit_code: str | None) -> str:
    if explicit_code and explicit_code.strip():
        return explicit_code.strip().upper()
    slug = _SAFE_SLUG_RE.sub("_", project_name.strip()).strip("_").upper()
    if len(slug) >= 2:
        return slug[:60]
    return "NEW_PROJECT"


def _safe_download_filename(raw_name: str, fallback: str) -> str:
    base = raw_name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._\-]+", "_", base).strip("._")
    return cleaned if cleaned else fallback


def _extract_export_options() -> KbBundleExportOptionsDTO:
    if request.method == "POST":
        body: dict[str, Any] = request.get_json(silent=True) or {}
        if not body and request.form:
            body = dict(request.form)
        project_name = str(body.get("project_name") or "NewProject").strip() or "NewProject"
        project_code = _derive_project_code(project_name, body.get("project_code"))

        raw_tiers = body.get("include_tiers") if "include_tiers" in body else body.get("tiers")
        include_tiers = _parse_str_list(raw_tiers) if raw_tiers is not None else ["UNIVERSAL", "STACK_PACK"]

        raw_packs = body.get("stack_packs")
        stack_packs = _parse_str_list(raw_packs) if raw_packs is not None else []

        raw_targets = body.get("ai_targets")
        ai_targets = _parse_str_list(raw_targets) if raw_targets is not None else list(KB_AI_TARGETS)

        raw_inc_bp = (
            body.get("include_screen_blueprints")
            if "include_screen_blueprints" in body
            else body.get("include_blueprints")
        )
        include_bp = _parse_bool(raw_inc_bp, default=True)

        raw_screens = (
            body.get("selected_screen_codes")
            if "selected_screen_codes" in body
            else body.get("screen_codes")
        )
        selected_screens = _parse_str_list(raw_screens) if raw_screens is not None else None

        raw_explorer = (
            body.get("include_explorer_html")
            if "include_explorer_html" in body
            else body.get("include_explorer")
        )
        include_explorer = _parse_bool(raw_explorer, default=True)
        raw_inc_tasks = (
            body.get("include_task_artifacts")
            if "include_task_artifacts" in body
            else body.get("include_tasks")
        )
        include_task_artifacts = _parse_bool(raw_inc_tasks, default=True)
        include_screenshots = _parse_bool(body.get("include_screenshots"), default=True)
        raw_mode = body.get("export_mode") if "export_mode" in body else body.get("mode")
        export_mode = str(raw_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"

        return KbBundleExportOptionsDTO(
            export_mode=export_mode,  # type: ignore[arg-type]
            project_name=project_name,
            project_code=project_code,
            target_stack=str(body.get("target_stack") or "python-dash-mantine").strip(),
            db_dialect=str(body.get("db_dialect") or "PostgreSQL").strip(),
            include_tiers=include_tiers,
            stack_packs=stack_packs,
            include_screen_blueprints=include_bp,
            selected_screen_codes=selected_screens,
            ai_targets=ai_targets,
            include_explorer_html=include_explorer,
            include_task_artifacts=include_task_artifacts,
            include_screenshots=include_screenshots,
        )

    # GET query parameters
    args = request.args
    project_name = str(args.get("project_name") or "NewProject").strip() or "NewProject"
    project_code = _derive_project_code(project_name, args.get("project_code"))
    target_stack = str(args.get("target_stack") or "python-dash-mantine").strip()
    db_dialect = str(args.get("db_dialect") or "PostgreSQL").strip()

    raw_tiers_list = args.getlist("tiers") or args.getlist("include_tiers")
    include_tiers = _parse_str_list(raw_tiers_list) if raw_tiers_list else ["UNIVERSAL", "STACK_PACK"]

    raw_packs_list = args.getlist("stack_packs")
    stack_packs = _parse_str_list(raw_packs_list) if raw_packs_list else []

    raw_targets_list = args.getlist("ai_targets")
    ai_targets = _parse_str_list(raw_targets_list) if raw_targets_list else list(KB_AI_TARGETS)

    raw_inc_bp = args.get("include_blueprints")
    if raw_inc_bp is None:
        raw_inc_bp = args.get("include_screen_blueprints")
    include_bp = _parse_bool(raw_inc_bp, default=True)

    raw_screens_list = args.getlist("screen_codes") or args.getlist("selected_screen_codes")
    selected_screens = _parse_str_list(raw_screens_list) if raw_screens_list else None

    raw_explorer = args.get("include_explorer")
    if raw_explorer is None:
        raw_explorer = args.get("include_explorer_html")
    include_explorer = _parse_bool(raw_explorer, default=True)
    raw_inc_tasks = args.get("include_task_artifacts")
    if raw_inc_tasks is None:
        raw_inc_tasks = args.get("include_tasks")
    include_task_artifacts = _parse_bool(raw_inc_tasks, default=True)
    include_screenshots = _parse_bool(args.get("include_screenshots"), default=True)
    raw_mode = args.get("export_mode") or args.get("mode")
    export_mode = str(raw_mode or "NEW_PROJECT").strip().upper() or "NEW_PROJECT"

    return KbBundleExportOptionsDTO(
        export_mode=export_mode,  # type: ignore[arg-type]
        project_name=project_name,
        project_code=project_code,
        target_stack=target_stack,
        db_dialect=db_dialect,
        include_tiers=include_tiers,
        stack_packs=stack_packs,
        include_screen_blueprints=include_bp,
        selected_screen_codes=selected_screens,
        ai_targets=ai_targets,
        include_explorer_html=include_explorer,
        include_task_artifacts=include_task_artifacts,
        include_screenshots=include_screenshots,
    )


@kb_bp.route("/download/ai-playbook-kit", methods=["GET", "POST"])
def download_ai_playbook_kit() -> Any:
    """Đóng gói và tải về gói Starter Kit Hybrid Đa-AI định dạng ``.zip``."""
    ctx = _require_kb_ctx()
    try:
        dto = _extract_export_options()
    except ValidationError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": ErrorCode.VALIDATION_ERROR,
                    "message": "Tham số đóng gói Starter Kit không hợp lệ.",
                    "details": exc.errors(include_context=False),
                }
            ),
            400,
        )
    except ValueError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": ErrorCode.VALIDATION_ERROR,
                    "message": str(exc) or "Tham số đóng gói Starter Kit không hợp lệ.",
                    "details": [],
                }
            ),
            400,
        )

    try:
        res = export_starter_kit_zip(ctx, dto)
    except ValueError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": ErrorCode.VALIDATION_ERROR,
                    "message": str(exc) or "Tham số đóng gói Starter Kit không hợp lệ.",
                    "details": [],
                }
            ),
            400,
        )
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.UNAUTHENTICATED:
            abort(401)
        if res.code in (ErrorCode.FORBIDDEN, ErrorCode.MENU_HIDDEN, ErrorCode.MENU_REMOVED):
            abort(403)
        if res.code == ErrorCode.VALIDATION_ERROR:
            return jsonify({"ok": False, "code": res.code, "message": res.message}), 400
        abort(500)

    zip_bytes: bytes = res.data["zip_bytes"]
    safe_filename = _safe_download_filename(
        str(res.data.get("filename") or "starter_kit.zip"),
        "starter_kit.zip",
    )
    resp = send_file(
        io.BytesIO(zip_bytes),
        mimetype="application/zip",
        as_attachment=True,
        download_name=safe_filename,
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@kb_bp.route("/download/ai-playbook-bundle", methods=["GET"])
def download_ai_playbook_bundle() -> Any:
    """Tải tệp trao đổi liên dự án ``kb-bundle.json`` đã lọc phạm vi và khử bí mật."""
    ctx = _require_kb_ctx()
    args = request.args
    project_code = args.get("project_code")
    export_mode = args.get("export_mode") or args.get("mode")
    raw_tiers = args.getlist("tiers") or args.getlist("include_tiers")
    include_tiers = _parse_str_list(raw_tiers) if raw_tiers else None
    raw_packs = args.getlist("stack_packs")
    stack_packs = _parse_str_list(raw_packs) if raw_packs else None
    target_stack = args.get("target_stack")

    raw_inc_bp = args.get("include_blueprints")
    if raw_inc_bp is None:
        raw_inc_bp = args.get("include_screen_blueprints")
    include_blueprints = _parse_bool(raw_inc_bp, default=True) if raw_inc_bp is not None else None

    raw_inc_tasks = args.get("include_task_artifacts")
    if raw_inc_tasks is None:
        raw_inc_tasks = args.get("include_tasks")
    include_tasks = _parse_bool(raw_inc_tasks, default=True) if raw_inc_tasks is not None else None

    try:
        res = export_kb_bundle_json(
            ctx,
            project_code=project_code,
            export_mode=export_mode,
            include_tiers=include_tiers,
            stack_packs=stack_packs,
            target_stack=target_stack,
            include_screen_blueprints=include_blueprints,
            include_task_artifacts=include_tasks,
        )
    except ValueError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "code": ErrorCode.VALIDATION_ERROR,
                    "message": str(exc) or "Tham số xuất gói kb-bundle.json không hợp lệ.",
                }
            ),
            400,
        )
    if not res.ok or not isinstance(res.data, dict):
        if res.code == ErrorCode.UNAUTHENTICATED:
            abort(401)
        if res.code in (ErrorCode.FORBIDDEN, ErrorCode.MENU_HIDDEN, ErrorCode.MENU_REMOVED):
            abort(403)
        if res.code == ErrorCode.VALIDATION_ERROR:
            return jsonify({"ok": False, "code": res.code, "message": res.message}), 400
        abort(500)

    json_bytes = (
        json.dumps(res.data["payload"], ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    safe_filename = _safe_download_filename(
        str(res.data.get("filename") or "kb-bundle.json"),
        "kb-bundle.json",
    )
    resp = send_file(
        io.BytesIO(json_bytes),
        mimetype="application/json",
        as_attachment=True,
        download_name=safe_filename,
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@kb_bp.route("/download/kb-screenshot/<screen_code>/<filename>", methods=["GET"])
def download_kb_screenshot(screen_code: str, filename: str) -> Any:
    """Phục vụ ảnh chụp màn hình PNG an toàn cho KB Explorer (chống path traversal)."""
    _require_kb_ctx()
    try:
        path = resolve_kb_screenshot_file(screen_code, filename)
    except ServiceError as exc:
        if exc.code == ErrorCode.VALIDATION_ERROR:
            return jsonify({"ok": False, "code": exc.code, "message": exc.message}), 400
        if exc.code == ErrorCode.NOT_FOUND:
            return jsonify({"ok": False, "code": exc.code, "message": exc.message}), 404
        abort(500)
    resp = send_file(path, mimetype="image/png", conditional=True)
    resp.headers["Cache-Control"] = "private, no-cache"
    return resp
