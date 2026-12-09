"""Engine quét thư mục tự động đa nền tảng (Windows & Linux) dùng chung (Task 130).

Hàm thuần (app/engine — không import app/services hay app/db), 100% dùng ``pathlib.Path``:
- ``resolve_confined_watch_dir``: chuẩn hóa & khóa đường dẫn bên trong ``watch_root``
  (chặn ``..``, đường dẫn tuyệt đối ngoài vùng và symlink thoát gốc).
- ``scan_ready_files``: bỏ qua ``processed/``, ``failed/``, tệp ẩn/tạm, tệp rỗng và
  tệp đang được ghi dở (chưa đủ thời gian ổn định ``stability_sec``).
- ``move_file_to_archive``: di chuyển tệp an toàn sang ``processed/YYYY-MM-DD/``
  hoặc ``failed/YYYY-MM-DD/`` (tự xử lý trùng tên, tuyệt đối không xóa vĩnh viễn tệp gốc).
"""

from __future__ import annotations

import os
import secrets
import shutil
import time
from collections.abc import Collection
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, Literal

from app.schemas.ocr import ALLOWED_OCR_EXTENSIONS

ARCHIVE_SUBDIRS: Final[frozenset[str]] = frozenset({"processed", "failed"})
TEMP_FILE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".tmp", ".part", ".crdownload", ".partial", ".download", ".swp", ".bak"}
)
TEMP_FILE_PREFIXES: Final[tuple[str, ...]] = (".", "~$")


class WatchFolderError(ValueError):
    """Lỗi cấu hình hoặc vi phạm giới hạn thư mục theo dõi (Watch Folder)."""


def resolve_confined_watch_dir(
    watch_root: Path | str,
    subpath: str | None = None,
    *,
    create_if_missing: bool = False,
) -> Path:
    """Trả về đường dẫn chuẩn hóa nằm chặt trong ``watch_root``, chặn traversal và symlink escape."""
    if not str(watch_root or "").strip():
        raise WatchFolderError("Thư mục gốc theo dõi (RECON_OCR_WATCH_ROOT) chưa được cấu hình.")

    root_path = Path(watch_root).resolve()
    if create_if_missing and not root_path.exists():
        root_path.mkdir(parents=True, exist_ok=True)
        root_path = root_path.resolve()

    raw_sub = (subpath or "").strip()
    if not raw_sub:
        return root_path

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_sub):
        raise WatchFolderError("Đường dẫn con chứa ký tự điều khiển không hợp lệ.")

    normalized = raw_sub.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized:
        raise WatchFolderError("Đường dẫn con phải là đường dẫn tương đối bên trong thư mục gốc.")

    parts = [seg for seg in normalized.split("/") if seg]
    if not parts:
        return root_path
    if any(seg in {".", ".."} for seg in parts):
        raise WatchFolderError("Đường dẫn con không được chứa thành phần '.' hoặc '..'.")
    if any(seg.lower() in ARCHIVE_SUBDIRS for seg in parts):
        raise WatchFolderError("Đường dẫn con không được trùng thư mục quy ước 'processed' hoặc 'failed'.")

    candidate = root_path
    for seg in parts:
        candidate = candidate / seg
        if candidate.is_symlink():
            target = candidate.resolve()
            if not target.is_relative_to(root_path):
                raise WatchFolderError("Phát hiện symlink thoát ra ngoài thư mục gốc cho phép.")

    if create_if_missing and not candidate.exists():
        candidate.mkdir(parents=True, exist_ok=True)

    resolved = candidate.resolve()
    if not resolved.is_relative_to(root_path):
        raise WatchFolderError("Đường dẫn thư mục theo dõi vượt ra ngoài phạm vi thư mục gốc cho phép.")
    return resolved


def is_ignored_watch_file(path: Path) -> bool:
    """Trả True nếu tệp là tệp tạm, tệp ẩn hoặc thuộc thư mục quy ước cần bỏ qua."""
    name = path.name
    if not name:
        return True
    lower_name = name.lower()
    if lower_name in ARCHIVE_SUBDIRS:
        return True
    if any(name.startswith(pref) for pref in TEMP_FILE_PREFIXES):
        return True
    if path.suffix.lower() in TEMP_FILE_SUFFIXES:
        return True
    return False


def scan_ready_files(
    watch_dir: Path | str,
    allowed_exts: Collection[str] | None = None,
    *,
    stability_sec: float = 2.0,
    now_ts: float | None = None,
    max_files: int = 50,
) -> list[Path]:
    """Quét danh sách tệp sẵn sàng xử lý trong ``watch_dir`` (không đệ quy vào ``processed/``, ``failed/``)."""
    root = Path(watch_dir).resolve()
    if not root.exists() or not root.is_dir():
        return []

    eff_exts: frozenset[str] = (
        frozenset(
            (e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}")
            for e in allowed_exts
            if str(e).strip()
        )
        if allowed_exts
        else ALLOWED_OCR_EXTENSIONS
    )
    eff_now = float(now_ts) if now_ts is not None else time.time()
    eff_stability = max(0.0, float(stability_sec))
    eff_limit = max(1, int(max_files))

    candidates: list[tuple[float, str, Path]] = []
    for entry in root.iterdir():
        if is_ignored_watch_file(entry):
            continue
        if entry.is_dir():
            continue
        # Chặn symlink trỏ ra ngoài thư mục watch
        try:
            resolved_entry = entry.resolve()
        except OSError:
            continue
        if not resolved_entry.is_relative_to(root):
            continue
        if not resolved_entry.is_file():
            continue

        ext = entry.suffix.lower()
        if ext not in eff_exts:
            continue

        try:
            st = entry.stat()
        except OSError:
            continue

        if st.st_size <= 0:
            continue
        if (eff_now - st.st_mtime) < eff_stability:
            continue

        candidates.append((st.st_mtime, entry.name.lower(), entry))

    candidates.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in candidates[:eff_limit]]


def move_file_to_archive(
    src_path: Path | str,
    watch_dir: Path | str,
    outcome: Literal["processed", "failed"],
    *,
    now_utc: datetime | None = None,
) -> Path:
    """Di chuyển tệp nguồn sang ``<watch_dir>/<outcome>/YYYY-MM-DD/`` (tuyệt đối không xóa vĩnh viễn)."""
    if outcome not in ARCHIVE_SUBDIRS:
        raise WatchFolderError(f"Trạng thái lưu trữ không hợp lệ: {outcome!r}")

    root = Path(watch_dir).resolve()
    src = Path(src_path)
    src_resolved = src.resolve()
    if not src_resolved.is_relative_to(root):
        raise WatchFolderError("Tệp nguồn nằm ngoài thư mục theo dõi cho phép.")
    if not src_resolved.exists() or not src_resolved.is_file():
        raise WatchFolderError(f"Không tìm thấy tệp nguồn để lưu trữ: {src.name}")

    dt = now_utc if now_utc is not None else datetime.now(timezone.utc)
    day_dir = root / outcome / dt.strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)

    dest = day_dir / src.name
    if dest.exists():
        ts_suffix = dt.strftime("%Y%m%d_%H%M%S")
        dest = day_dir / f"{src.stem}_{ts_suffix}_{secrets.token_hex(2)}{src.suffix}"

    shutil.move(os.fspath(src_resolved), os.fspath(dest))
    return dest
