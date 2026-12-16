from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """Cấu hình ứng dụng ReconHub đọc từ biến môi trường hoặc .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: Literal["dev", "test", "uat", "prod"] = "dev"

    # Database RECON_APP
    RECON_DB_URL: str = "sqlite:///data/recon_app.db"

    # Bí mật
    RECON_SECRET_KEY: str = "change_me"
    FLASK_SECRET_KEY: str = "change_me"

    # Đăng nhập & phiên
    SESSION_HOURS: int = 8
    LOGIN_MAX_FAILS: int = 5
    LOGIN_LOCK_MINUTES: int = 15

    # SSO nội bộ & Multi-SSO (OIDC)
    SSO_ENABLED: bool = False
    SSO_SERVER_URL: str = "http://localhost:9000"
    SSO_CLIENT_SECRET: str = "internal_sso_secret"
    SSO_CALLBACK_PATH: str = "/auth/sso/callback"
    PUBLIC_BASE_URL: str = ""

    # Thư mục lưu trữ
    RECON_STORAGE_DIR: str = "./storage"
    RECON_OCR_WATCH_ROOT: str = ""
    BACKUP_DIR: str = "./backup"
    MAX_UPLOAD_SIZE_MB: int = 100
    CHAT_MAX_ATTACHMENT_MB: int = 20

    # Ngưỡng cảnh báo dữ liệu tạm
    TEMP_WARN_GB: int = 5
    TEMP_WARN_DAYS: int = 30
    RESULT_RETENTION_DAYS: int = 0

    # Semantic Query Planner — preview / chart (Task 108)
    PREVIEW_MAX_ROWS: int = 500
    PREVIEW_TIMEOUT_SECONDS: int = 25
    CHART_MAX_POINTS: int = 50

    # Dash & Worker
    DASH_PORT: int = 8050
    DASH_DEBUG: bool = True
    WORKER_POLL_SECONDS: int = 2
    WORKER_STUCK_MINUTES: int = 15
    RUN_MAX_ROWS: int = 1000000
    RUN_DB_CALL_TIMEOUT_SECONDS: int = 600

    # Trung chuyển Message API bất đồng bộ (task 1014)
    RECON_RELAY_API_HOST: str = "127.0.0.1"
    RECON_RELAY_API_PORT: int = 8060
    RECON_RELAY_PUBLIC_BASE_URL: str = ""
    RECON_PUBLIC_BASE_URL: str = ""
    RECON_RELAY_ENABLE_MOCK_B: bool = False
    RECON_RELAY_RETENTION_WARN_DAYS: int = 30
    RECON_RELAY_POLL_SECONDS: float = 1.0
    RECON_RELAY_MAX_WORKERS: int = 8
    RECON_RELAY_STALE_LOCK_MINUTES: int = 10
    RECON_DEV_START_RELAY: bool = False

    # Oracle test (VPN)
    ORACLE_TEST_DSN: str = ""
    ORACLE_TEST_SRC_USER: str = ""
    ORACLE_TEST_SRC_PASSWORD: str = ""
    ORACLE_TEST_SRC_SCHEMA: str = ""
    ORACLE_TEST_APP_USER: str = ""
    ORACLE_TEST_APP_PASSWORD: str = ""
    ORACLE_TEST_HOST: str = ""
    ORACLE_TEST_PORT: int = 1521
    ORACLE_TEST_SERVICE: str = ""
    ORACLE_TEST_USER: str = ""
    ORACLE_TEST_PASSWORD: str = ""

    @model_validator(mode="after")
    def _sync_oracle_test_settings(self) -> Settings:
        # Neu co DSN nhung chua co host/service
        if self.ORACLE_TEST_DSN and not self.ORACLE_TEST_HOST:
            try:
                host_port, service = self.ORACLE_TEST_DSN.split("/", 1)
                if ":" in host_port:
                    host, port_str = host_port.split(":", 1)
                    self.ORACLE_TEST_HOST = host
                    self.ORACLE_TEST_PORT = int(port_str)
                else:
                    self.ORACLE_TEST_HOST = host_port
                self.ORACLE_TEST_SERVICE = service
            except Exception:
                pass

        # Neu co HOST va SERVICE nhung chua co DSN
        if self.ORACLE_TEST_HOST and self.ORACLE_TEST_SERVICE and not self.ORACLE_TEST_DSN:
            self.ORACLE_TEST_DSN = f"{self.ORACLE_TEST_HOST}:{self.ORACLE_TEST_PORT}/{self.ORACLE_TEST_SERVICE}"

        # Dong bo USER/PASSWORD qua lai
        if not self.ORACLE_TEST_USER and self.ORACLE_TEST_SRC_USER:
            self.ORACLE_TEST_USER = self.ORACLE_TEST_SRC_USER
            self.ORACLE_TEST_PASSWORD = self.ORACLE_TEST_SRC_PASSWORD
        elif not self.ORACLE_TEST_SRC_USER and self.ORACLE_TEST_USER:
            self.ORACLE_TEST_SRC_USER = self.ORACLE_TEST_USER
            self.ORACLE_TEST_SRC_PASSWORD = self.ORACLE_TEST_PASSWORD

        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def PROJECT_ROOT(self) -> Path:
        return PROJECT_ROOT

    @property
    def storage_dir(self) -> Path:
        p = Path(self.RECON_STORAGE_DIR)
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    @property
    def ocr_watch_root(self) -> Path:
        """Thư mục gốc an toàn cho kênh tự động quét chứng từ OCR (Windows & Linux)."""
        raw = (self.RECON_OCR_WATCH_ROOT or "").strip()
        if raw:
            p = Path(raw)
            return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
        return (self.storage_dir / "ocr_inbox").resolve()

    @property
    def backup_dir(self) -> Path:
        p = Path(self.BACKUP_DIR)
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    def get_sqlite_path(self) -> Path | None:
        prefix = "sqlite:///"
        if not self.RECON_DB_URL.startswith(prefix):
            return None
        rel_or_abs = self.RECON_DB_URL[len(prefix) :]
        p = Path(rel_or_abs)
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    @property
    def effective_db_url(self) -> str:
        """Trả về URL kết nối DB với đường dẫn SQLite đã chuẩn hóa tuyệt đối."""
        sqlite_path = self.get_sqlite_path()
        if sqlite_path is not None:
            # Dùng dạng chuẩn sqlite:////path hoặc sqlite:///path
            return f"sqlite:///{sqlite_path.as_posix()}"
        return self.RECON_DB_URL


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Singleton trả về cấu hình ứng dụng."""
    return Settings()


def get_public_base_url() -> str:
    """Trả về URL gốc công khai của ứng dụng (không kèm dấu '/' ở cuối).

    Thứ tự ưu tiên:
    1. Biến cấu hình ``PUBLIC_BASE_URL`` nếu được khai báo.
    2. ``flask.request.host_url`` nếu đang chạy trong HTTP request context.
    3. Fallback ``http://localhost:<DASH_PORT>`` cho background worker.
    """
    settings = get_settings()
    configured = (settings.PUBLIC_BASE_URL or "").strip().rstrip("/")
    if configured:
        return configured

    try:
        from flask import has_request_context, request

        if has_request_context() and request.host_url:
            host_url = str(request.host_url).strip().rstrip("/")
            if host_url:
                return host_url
    except Exception:  # noqa: BLE001
        pass

    return f"http://localhost:{int(settings.DASH_PORT)}"


def build_public_url(path: str) -> str:
    """Ghép đường dẫn tương đối thành URL đầy đủ theo ``get_public_base_url()``."""
    cleaned = str(path or "").strip()
    if cleaned.lower().startswith(("http://", "https://")):
        return cleaned
    return f"{get_public_base_url()}/{cleaned.lstrip('/')}"


def get_relay_public_base_url() -> str:
    """Trả về URL gốc công khai của dịch vụ FastAPI Relay (không kèm dấu '/' ở cuối).

    Thứ tự ưu tiên:
    1. ``RECON_RELAY_PUBLIC_BASE_URL`` nếu được khai báo.
    2. ``RECON_PUBLIC_BASE_URL`` nếu được khai báo.
    3. ``PUBLIC_BASE_URL`` nếu được khai báo.
    4. Fallback ``http://<RECON_RELAY_API_HOST>:<RECON_RELAY_API_PORT>``.
    """
    settings = get_settings()
    for raw in (
        settings.RECON_RELAY_PUBLIC_BASE_URL,
        settings.RECON_PUBLIC_BASE_URL,
        settings.PUBLIC_BASE_URL,
    ):
        cleaned = (raw or "").strip().rstrip("/")
        if cleaned:
            return cleaned
    host = (settings.RECON_RELAY_API_HOST or "").strip() or "127.0.0.1"
    return f"http://{host}:{int(settings.RECON_RELAY_API_PORT)}"
