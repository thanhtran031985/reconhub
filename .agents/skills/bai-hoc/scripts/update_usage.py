"""Cập nhật nguyên tử usage telemetry của bài học (`update_usage.py`)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    DEFAULT_MEMORY_DIR,
    atomic_write_text,
    dump_markdown_frontmatter,
    parse_markdown_frontmatter,
    utc_today_iso,
)

VALID_USAGE_EVENTS = ("retrieved", "applied", "prevented", "failed")


def _find_lesson_file(memory_dir: Path, lesson_id: str) -> Path:
    lessons_dir = memory_dir / "lessons"
    if lessons_dir.is_dir():
        for p in sorted(lessons_dir.glob("*.md")):
            meta, _ = parse_markdown_frontmatter(p.read_text(encoding="utf-8"))
            if str(meta.get("id", "")) == lesson_id:
                return p
    raise FileNotFoundError(f"Không tìm thấy lesson có ID `{lesson_id}` trong `{lessons_dir}`.")


def record_usage(
    memory_dir: Path,
    lesson_id: str,
    *,
    event: str,
    evidence: str | None = None,
) -> Path:
    """Cập nhật bộ đếm telemetry đúng quy tắc V2 mục 7A.

    - `retrieved`: tăng `retrieved_count`, không tăng `applied_count`.
    - `applied` / `prevented`: bắt buộc có `evidence` (task report / test chứng minh).
    - `failed`: tăng `failed_application_count`.
    """
    if event not in VALID_USAGE_EVENTS:
        raise ValueError(f"Sự kiện usage không hợp lệ `{event}` (hợp lệ: {VALID_USAGE_EVENTS}).")

    if event in ("applied", "prevented") and not (evidence and evidence.strip()):
        raise ValueError(
            f"Sự kiện `{event}` bắt buộc truyền `--evidence` (báo cáo task hoặc bằng chứng kiểm chứng)."
        )

    lesson_path = _find_lesson_file(memory_dir, lesson_id)
    meta, body = parse_markdown_frontmatter(lesson_path.read_text(encoding="utf-8"))
    usage = meta.setdefault("usage", {})
    today = utc_today_iso()

    usage["retrieved_count"] = int(usage.get("retrieved_count") or 0)
    usage["applied_count"] = int(usage.get("applied_count") or 0)
    usage["prevented_issue_count"] = int(usage.get("prevented_issue_count") or 0)
    usage["failed_application_count"] = int(usage.get("failed_application_count") or 0)

    if event == "retrieved":
        usage["retrieved_count"] += 1
        usage["last_retrieved"] = today
    elif event == "applied":
        usage["applied_count"] += 1
        usage["last_applied"] = today
        usage["last_result"] = "applied"
    elif event == "prevented":
        usage["applied_count"] += 1
        usage["prevented_issue_count"] += 1
        usage["last_applied"] = today
        usage["last_result"] = "prevented_issue"
    elif event == "failed":
        usage["failed_application_count"] += 1
        usage["last_applied"] = today
        usage["last_result"] = "failed"

    updated_text = dump_markdown_frontmatter(meta, body)
    atomic_write_text(lesson_path, updated_text, memory_dir)
    return lesson_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cập nhật telemetry sử dụng bài học AI Memory.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--id", required=True, dest="lesson_id", help="ID bài học (VD: UI-001).")
    parser.add_argument("--event", required=True, choices=VALID_USAGE_EVENTS)
    parser.add_argument("--evidence", default=None, help="Bằng chứng task/test khi event là applied/prevented.")
    args = parser.parse_args(argv)

    try:
        updated = record_usage(
            args.memory_dir,
            args.lesson_id,
            event=args.event,
            evidence=args.evidence,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[ERROR] {exc}")
        return 1

    print(f"Đã cập nhật usage `{args.event}` cho `{args.lesson_id}` ({updated.name}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
