"""Hàm thuần quy tắc nghiệp vụ & an toàn cho Chat nội bộ (Task 131).

Không import ``app/services`` hay ``app/db``:
- ``build_direct_key``: chuẩn hóa khóa phòng 1-1 bất biến theo thứ tự tăng dần.
- ``validate_chat_attachment``: kiểm duyệt dung lượng & chặn tuyệt đối đuôi thực thi/XSS.
- ``sanitize_chat_filename`` & ``resolve_confined_chat_path``: bảo vệ Path Traversal (Windows/Linux).
- ``format_sse_event``: đóng gói chuẩn Server-Sent Events (UTF-8 JSON).
"""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path
from typing import Any, Final

BLOCKED_CHAT_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".exe",
        ".bat",
        ".cmd",
        ".com",
        ".msi",
        ".msp",
        ".ps1",
        ".psm1",
        ".sh",
        ".bash",
        ".vbs",
        ".vbe",
        ".js",
        ".mjs",
        ".cjs",
        ".jse",
        ".html",
        ".htm",
        ".xhtml",
        ".svg",
        ".php",
        ".phtml",
        ".dll",
        ".scr",
        ".pif",
        ".jar",
        ".hta",
        ".reg",
        ".lnk",
    }
)

_SAFE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
DEFAULT_PAGE_LIMIT: Final[int] = 50
MAX_PAGE_LIMIT: Final[int] = 100


class ChatRuleError(ValueError):
    """Lỗi vi phạm quy tắc nghiệp vụ hoặc an toàn tệp trong Chat nội bộ."""


def build_direct_key(user_a: int, user_b: int) -> str:
    """Sinh khóa duy nhất ``min:max`` cho phòng chat 1-1, chặn tự chat với chính mình."""
    a, b = int(user_a), int(user_b)
    if a < 1 or b < 1:
        raise ChatRuleError("Mã người dùng không hợp lệ.")
    if a == b:
        raise ChatRuleError("Không thể tạo cuộc trò chuyện 1-1 với chính mình.")
    low, high = (a, b) if a < b else (b, a)
    return f"{low}:{high}"


def validate_chat_attachment(
    filename: str,
    size_bytes: int,
    *,
    max_mb: int = 20,
) -> str:
    """Kiểm tra tên tệp, kích thước và chặn đuôi thực thi nguy hiểm. Trả về đuôi ``.ext``."""
    raw_name = Path(str(filename or "").replace("\\", "/")).name.strip()
    if not raw_name or raw_name in {".", ".."}:
        raise ChatRuleError("Tên tệp đính kèm không hợp lệ.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_name):
        raise ChatRuleError("Tên tệp đính kèm chứa ký tự điều khiển không hợp lệ.")

    if size_bytes <= 0:
        raise ChatRuleError(f"Tệp '{raw_name}' đang rỗng.")
    max_bytes = max(1, int(max_mb)) * 1024 * 1024
    if size_bytes > max_bytes:
        raise ChatRuleError(f"Tệp '{raw_name}' vượt quá giới hạn tối đa {max_mb} MB.")

    ext = Path(raw_name).suffix.lower()
    if not ext or len(ext) > 20:
        raise ChatRuleError(f"Tệp '{raw_name}' thiếu phần mở rộng hợp lệ.")
    if ext in BLOCKED_CHAT_EXTENSIONS:
        raise ChatRuleError(f"Định dạng tệp '{ext}' bị chặn vì lý do bảo mật.")
    return ext


def sanitize_chat_filename(original_name: str, index: int = 1) -> str:
    """Tạo tên tệp lưu trữ an toàn không trùng và không chứa ký tự điều hướng đường dẫn."""
    base = Path(str(original_name or "file.bin").replace("\\", "/")).name.strip()
    stem = _SAFE_NAME_RE.sub("_", Path(base).stem).strip("._")[:80] or f"att_{index}"
    ext = _SAFE_NAME_RE.sub("", Path(base).suffix.lower())[:16]
    if not ext.startswith("."):
        ext = ".bin"
    return f"{index:02d}_{secrets.token_hex(6)}_{stem}{ext}"


def resolve_confined_chat_path(storage_root: Path | str, room_id: int, safe_filename: str) -> Path:
    """Dựng đường dẫn tệp đính kèm khóa chặt trong ``<storage_root>/chat/room_<room_id>/``."""
    rid = int(room_id)
    if rid < 1:
        raise ChatRuleError("Mã phòng chat không hợp lệ.")
    fname = Path(str(safe_filename or "").replace("\\", "/")).name
    if not fname or fname != safe_filename or ".." in fname:
        raise ChatRuleError("Tên tệp lưu trữ không hợp lệ.")

    chat_root = (Path(storage_root).resolve() / "chat").resolve()
    room_dir = (chat_root / f"room_{rid}").resolve()
    if not room_dir.is_relative_to(chat_root):
        raise ChatRuleError("Đường dẫn phòng chat vượt ngoài thư mục lưu trữ cho phép.")
    target = (room_dir / fname).resolve()
    if not target.is_relative_to(room_dir):
        raise ChatRuleError("Đường dẫn tệp đính kèm vượt ngoài thư mục phòng chat.")
    return target


def clamp_page_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_PAGE_LIMIT
    return max(1, min(int(limit), MAX_PAGE_LIMIT))


def format_sse_event(
    event_name: str,
    payload: dict[str, Any],
    *,
    event_id: str | None = None,
) -> str:
    """Định dạng chuỗi wire chuẩn Server-Sent Events (SSE)."""
    lines: list[str] = []
    if event_id:
        safe_id = str(event_id).replace("\r", "").replace("\n", "")
        lines.append(f"id: {safe_id}")
    safe_event = str(event_name or "message").replace("\r", "").replace("\n", "")
    lines.append(f"event: {safe_event}")
    data_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    lines.append(f"data: {data_str}")
    return "\n".join(lines) + "\n\n"
