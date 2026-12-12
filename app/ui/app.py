from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import dash_mantine_components as dmc
from dash import Dash
from flask import redirect, request, session

from app.core.config import get_settings
from app.core.session import get_user_session_state
from app.db.engine import get_recon_engine
from app.dynamic_form import callbacks as _df_callbacks  # noqa: F401
from app.routes.auth_routes import auth_bp
from app.routes.chat_routes import chat_bp
from app.routes.file_routes import file_bp
from app.routes.health import health_bp
from app.routes.kb_routes import kb_bp
from app.routes.ocr_ingest_routes import ocr_ingest_bp
from app.routes.ops_routes import ops_bp
from app.routes.webhook_routes import webhook_bp
from app.services import webhook_outbound as _webhook_outbound_bus  # noqa: F401
from app.services.data_source import sync_current_metadata_source
from app.services.menu_sync import sync_menus_safely
from app.ui.http_cache import register_http_optimizations
from app.ui.layout import create_shell_layout
from app.ui.theme import THEME

UI_DIR = Path(__file__).resolve().parent
_LAZY_ASSETS_IGNORE = (
    r"^(mermaid\.min\.js|mermaid_init\.js|tabulator\.min\.js|tabulator\.min\.css|tabulator_fluent\.css)$"
)


def create_app() -> Dash:
    """Tạo và cấu hình ứng dụng Dash & Flask server."""
    settings = get_settings()

    import dash._pages as _pages

    _pages.PAGE_REGISTRY.clear()

    dash_app = Dash(
        __name__,
        use_pages=True,
        pages_folder=str(UI_DIR / "pages"),
        assets_folder=str(UI_DIR / "assets"),
        assets_ignore=_LAZY_ASSETS_IGNORE,
        assets_path_ignore=[r"^lazy$"],
        title="ReconHub",
        update_title="",
        suppress_callback_exceptions=True,
    )

    flask_server = dash_app.server
    register_http_optimizations(flask_server)
    flask_server.secret_key = settings.FLASK_SECRET_KEY
    flask_server.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=settings.SESSION_HOURS)
    flask_server.config["SESSION_COOKIE_HTTPONLY"] = True
    flask_server.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    flask_server.config["SESSION_COOKIE_SECURE"] = not (settings.APP_ENV == "dev" or settings.DASH_DEBUG)

    flask_server.register_blueprint(health_bp)
    flask_server.register_blueprint(auth_bp)
    flask_server.register_blueprint(file_bp)
    flask_server.register_blueprint(kb_bp)
    flask_server.register_blueprint(webhook_bp)
    flask_server.register_blueprint(ocr_ingest_bp)
    flask_server.register_blueprint(chat_bp)
    flask_server.register_blueprint(ops_bp)

    try:
        sync_current_metadata_source()
    except Exception:
        pass

    # Đồng bộ menu từ code vào DB (task 21 thêm 3 menu báo cáo nhưng chưa
    # có nơi nào gọi sync: chỉ test gọi sync_from_code). Không đồng bộ thì
    # thanh bên (đọc cây menu từ DB) không thấy menu mới dù code đã có.
    # sync_menus_safely đã tự nuốt lỗi DB, bọc thêm try để chắc chắn không
    # làm sập app khi khởi động.
    try:
        sync_menus_safely()
    except Exception:
        pass

    @flask_server.before_request  # type: ignore[untyped-decorator]
    def auth_and_security_guard() -> Any:
        path = request.path

        # 1. Kiểm tra Origin đối với AJAX / Dash component update & API Chat ghi dữ liệu
        if path == "/_dash-update-component" or (
            (path.startswith("/api/v1/chat/") or path.startswith("/api/ops-"))
            and request.method in ("POST", "PATCH", "PUT", "DELETE")
        ):
            origin = request.headers.get("Origin")
            if origin:
                parsed_origin = urlparse(origin)
                origin_host = parsed_origin.netloc or parsed_origin.path
                if origin_host and origin_host != request.host:
                    return "Origin không hợp lệ", 403

        # 2. Cổng Inbound Webhook POST /api/v1/webhooks/<code_don> tự xác thực bằng HMAC-SHA256 / Bearer Token
        if request.method == "POST" and path.startswith("/api/v1/webhooks/"):
            wh_slug = path.removeprefix("/api/v1/webhooks/")
            if wh_slug and "/" not in wh_slug and ".." not in wh_slug and "\\" not in wh_slug:
                return None

        # 2b. Cổng OCR Auto-Ingest API (/api/v1/ocr/ingest/<channel_code>[/docs/<doc_id>]) tự xác thực bằng API Key
        if path.startswith("/api/v1/ocr/ingest/") and ".." not in path and "\\" not in path:
            rest = path.removeprefix("/api/v1/ocr/ingest/")
            raw_parts = rest.split("/")
            if request.method == "POST" and len(raw_parts) == 1 and raw_parts[0]:
                return None
            if request.method == "GET" and len(raw_parts) == 3 and raw_parts[0] and raw_parts[1] == "docs" and raw_parts[2].isdigit():
                return None

        # 3. Danh sách đường dẫn mở công khai
        public_prefixes = (
            "/health",
            "/assets",
            "/_dash-component-suites",
            "/_dash-layout",
            "/_dash-dependencies",
            "/favicon.ico",
            "/auth/sso",
        )
        if path in ("/login", "/logout", "/forgot-password", "/reset-password") or path.startswith(public_prefixes):
            return None

        # 3. Với Dash component update khi chưa đăng nhập
        if "user_id" not in session:
            if path == "/_dash-update-component":
                # Cho phép callback trang login và layout gốc khi chưa đăng nhập
                referer = request.headers.get("Referer", "")
                if not referer or "/login" in referer or "/forgot-password" in referer or "/reset-password" in referer:
                    return None
                try:
                    payload = request.get_json(silent=True) or {}
                    output = str(payload.get("output", ""))
                    if (
                        "app-shell-container" in output
                        or "login-" in output
                        or "change-" in output
                        or "app-location" in output
                        or "forgot-" in output
                        or "reset-" in output
                    ):
                        return None
                except Exception:
                    pass
                return {"error": "UNAUTHENTICATED"}, 401
            if path.startswith("/api/v1/chat/") or path.startswith("/api/ops-"):
                return {"ok": False, "code": "UNAUTHENTICATED", "message": "Chưa đăng nhập."}, 401
            return redirect("/login")

        # 4. Người dùng đã đăng nhập: xác thực trạng thái phiên qua DB
        user_id = int(session["user_id"])
        engine = get_recon_engine()
        state = get_user_session_state(engine, user_id)

        # Mismatch session_version hoặc user bị vô hiệu hóa
        if state is None:
            session.clear()
            if path.startswith("/api/v1/chat/"):
                return {"ok": False, "code": "UNAUTHENTICATED", "message": "Phiên đăng nhập đã hết hạn."}, 401
            return redirect("/login")

        session_ver, is_active, must_change = state
        if is_active != "Y" or session_ver != int(session.get("session_version", -1)):
            session.clear()
            if path.startswith("/api/v1/chat/"):
                return {"ok": False, "code": "UNAUTHENTICATED", "message": "Phiên đăng nhập không còn hợp lệ."}, 401
            return redirect("/login")

        # Cập nhật cờ bắt buộc đổi mật khẩu
        must_change_pw = must_change == "Y"
        session["must_change_pw"] = must_change_pw

        # Nếu bắt buộc đổi mật khẩu, chỉ cho phép trang đổi mật khẩu, tài khoản cá nhân hoặc đăng xuất
        if must_change_pw:
            allowed_pw_paths = ("/login", "/account", "/logout")
            if not any(path.startswith(p) for p in allowed_pw_paths):
                if path == "/_dash-update-component":
                    allowed_output_prefixes = ("_pages_", "app-", "login-", "change-", "account-")
                    try:
                        payload = request.get_json(silent=True) or {}
                        raw_output = str(payload.get("output") or "").strip(".")
                        if raw_output:
                            target_ids = [part.split(".", 1)[0] for part in raw_output.split("...") if part]
                            if target_ids and all(tid.startswith(allowed_output_prefixes) for tid in target_ids):
                                return None
                    except Exception:
                        pass
                    return {"error": "MUST_CHANGE_PW"}, 403
                return redirect("/login?step=change")

        return None

    @flask_server.route("/report-models/<int:model_id>/edit")  # type: ignore[untyped-decorator]
    def _redirect_model_studio_edit(model_id: int) -> Any:
        return redirect(f"/report-models/{model_id}")

    @flask_server.route("/report-studio/<int:report_id>/edit")  # type: ignore[untyped-decorator]
    def _redirect_report_studio_edit(report_id: int) -> Any:
        return redirect(f"/report-studio/{report_id}")

    dash_app.layout = dmc.MantineProvider(
        children=create_shell_layout(),
        theme=THEME,
    )

    return dash_app


app = create_app()
server = app.server

if __name__ == "__main__":
    _settings = get_settings()
    app.run(port=_settings.DASH_PORT, debug=_settings.DASH_DEBUG, dev_tools_ui=False)
