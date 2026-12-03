"""Mã lỗi & ngoại lệ chuẩn cho Dynamic Form (Task 115)."""

from __future__ import annotations

from typing import Any


class DynamicFormError(Exception):
    """Lỗi nghiệp vụ hoặc cấu hình trong Dynamic Form."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
