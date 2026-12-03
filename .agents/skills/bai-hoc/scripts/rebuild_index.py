"""Tái tạo deterministic bảng index trong `README.md` và cây dẫn chiếu `by-source/` (`rebuild_index.py`)."""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    DEFAULT_MEMORY_DIR,
    DEFAULT_REPO_ROOT,
    atomic_write_text,
    ensure_within_allowed,
    id_sort_key,
    parse_markdown_frontmatter,
)

MAX_SUMMARY_CHARS = 240
MAX_ACTIVE_PER_SECTION = 30


@dataclass
class RebuildResult:
    ok: bool
    changed_files: list[Path] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def _truncate(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    clean = " ".join(text.replace("|", "\\|").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _replace_marker_section(text: str, start_marker: str, end_marker: str, body: str) -> str:
    s_idx = text.find(start_marker)
    e_idx = text.find(end_marker)
    if s_idx == -1 or e_idx == -1 or e_idx < s_idx:
        raise ValueError(f"Không tìm thấy cặp marker `{start_marker}` .. `{end_marker}` trong README.md")
    prefix = text[: s_idx + len(start_marker)]
    suffix = text[e_idx:]
    return f"{prefix}\n{body.strip()}\n{suffix}"


def _source_bucket_relpath(glob_pattern: str) -> Path:
    """Ánh xạ một glob trong `scope.paths` sang đường dẫn file dưới `by-source/`."""
    clean = glob_pattern.replace("\\", "/").strip("/")
    if not clean or clean in ("*", "**", "**/*"):
        return Path("_cross-cutting") / "general.md"
    for suffix in ("/**", "/*", "/*.py", "/*.css", "/*.js"):
        if clean.endswith(suffix):
            clean = clean[: -len(suffix)]
            break
    if clean.endswith(".py") or clean.endswith(".css") or clean.endswith(".js") or clean.endswith(".md"):
        clean = os.path.splitext(clean)[0]
    clean = clean.strip("/")
    if not clean or "*" in clean:
        return Path("_cross-cutting") / "general.md"
    return Path(f"{clean}.md")


def _build_readme_tables(
    lessons: list[tuple[Path, dict[str, Any]]],
    candidates: list[tuple[Path, dict[str, Any]]],
) -> tuple[str, str, str]:
    active_rows: list[str] = []
    cand_rows: list[str] = []
    archive_lines: list[str] = []

    for path, meta in lessons:
        lid = str(meta.get("id", path.stem))
        status = str(meta.get("status", "draft"))
        title = _truncate(str(meta.get("title", "")))
        severity = str(meta.get("severity", "medium")).capitalize()
        techs = meta.get("technologies") or []
        area = str(techs[0]).capitalize() if techs else lid.split("-", 1)[0]
        scope_paths = (meta.get("scope") or {}).get("paths") or []
        scope_str = ", ".join(f"`{p}`" for p in scope_paths[:2]) or "`*`"
        validity = meta.get("validity") or {}
        last_ver = str(validity.get("last_verified_date") or meta.get("last_verified") or "—")
        rel_link = f"lessons/{path.name}"

        if status == "active":
            active_rows.append(
                f"| [{lid}]({rel_link}) | {area} | {scope_str} | {title} | {severity} | {last_ver} |"
            )
        elif status in ("draft", "candidate", "needs-revalidation", "stale"):
            cand_rows.append(
                f"| [{lid}]({rel_link}) | {lid} | {scope_str} | {title} | `{status}` | {last_ver} |"
            )
        elif status == "superseded":
            sup_by = (meta.get("lifecycle") or {}).get("superseded_by") or "—"
            archive_lines.append(f"- [{lid}]({rel_link}) (`superseded` → `{sup_by}`): {title}")
        elif status == "archived":
            archive_lines.append(f"- [{lid}]({rel_link}) (`archived`): {title}")

    for path, meta in candidates:
        cid = str(meta.get("id", path.stem))
        target_id = str(meta.get("target_lesson_id") or "—")
        status = str(meta.get("status", "candidate"))
        title = _truncate(str(meta.get("title", "")))
        scope_paths = (meta.get("scope") or {}).get("paths") or []
        scope_str = ", ".join(f"`{p}`" for p in scope_paths[:2]) or "`*`"
        next_rev = str(meta.get("next_review_date") or "—")
        rel_link = f"candidates/{path.name}"
        cand_rows.append(
            f"| [{cid}]({rel_link}) | `{target_id}` | {scope_str} | {title} | `{status}` | {next_rev} |"
        )

    if active_rows:
        capped = active_rows[:MAX_ACTIVE_PER_SECTION]
        active_md = (
            "| ID | Area | Scope/Trigger | Summary | Severity | Last verified |\n"
            "|---|---|---|---|---|---|\n"
            + "\n".join(capped)
        )
    else:
        active_md = "_Chưa có bài học active._"

    if cand_rows:
        cand_md = (
            "| ID | Target | Scope | Summary | Status | Review / Verified |\n"
            "|---|---|---|---|---|---|\n"
            + "\n".join(cand_rows)
        )
    else:
        cand_md = "_Chưa có candidate hoặc draft._"

    if archive_lines:
        archive_md = "\n".join(archive_lines) + "\n- Thư mục lưu trữ: [archive/](archive/)."
    else:
        archive_md = "- Xem lịch sử lưu trữ tại [archive/](archive/). Hiện chưa có bài học `superseded` hoặc `archived`."

    return active_md, cand_md, archive_md


def _build_by_source_map(
    memory_dir: Path,
    lessons: list[tuple[Path, dict[str, Any]]],
) -> dict[Path, str]:
    by_source_root = memory_dir / "by-source"
    grouped: dict[Path, list[tuple[Path, dict[str, Any]]]] = {}

    for lesson_path, meta in lessons:
        status = str(meta.get("status", ""))
        if status not in ("active", "needs-revalidation", "stale"):
            continue
        scope = meta.get("scope") or {}
        paths = scope.get("paths") or ["**"]
        for pat in paths:
            bucket_rel = _source_bucket_relpath(str(pat))
            bucket_abs = by_source_root / bucket_rel
            grouped.setdefault(bucket_abs, [])
            if all(existing_p != lesson_path for existing_p, _ in grouped[bucket_abs]):
                grouped[bucket_abs].append((lesson_path, meta))

    rendered: dict[Path, str] = {}
    for bucket_abs, items in sorted(grouped.items()):
        rel_from_by_source = bucket_abs.relative_to(by_source_root).as_posix()
        lines = [
            f"# Source Index: `{rel_from_by_source.removesuffix('.md')}`",
            "",
            "_File sinh tự động bởi `rebuild_index.py` — không sửa tay._",
            "",
            "| Lesson | Status | Severity | Symbols | Title |",
            "|---|---|---|---|---|",
        ]
        for lesson_path, meta in items:
            lid = str(meta.get("id", lesson_path.stem))
            status = str(meta.get("status", "active"))
            severity = str(meta.get("severity", "medium"))
            title = _truncate(str(meta.get("title", "")), 140)
            symbols = (meta.get("scope") or {}).get("symbols") or []
            sym_str = ", ".join(f"`{s}`" for s in symbols) if symbols else "—"
            rel_link = Path(os.path.relpath(lesson_path, bucket_abs.parent)).as_posix()
            lines.append(f"| [{lid}]({rel_link}) | `{status}` | {severity} | {sym_str} | {title} |")
        lines.append("")
        rendered[bucket_abs] = "\n".join(lines)
    return rendered


def rebuild_all(
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    repo_root: Path = DEFAULT_REPO_ROOT,
    check_only: bool = False,
) -> RebuildResult:
    """Tái tạo (hoặc kiểm tra độ khớp) của `README.md` và `docs/ai-memory/by-source/`."""
    del repo_root  # Giữ chữ ký đồng nhất với các script khác
    lessons_dir = memory_dir / "lessons"
    candidates_dir = memory_dir / "candidates"
    readme_path = memory_dir / "README.md"
    by_source_root = memory_dir / "by-source"

    if not readme_path.is_file():
        return RebuildResult(ok=False, messages=[f"Không tìm thấy {readme_path}"])

    lessons: list[tuple[Path, dict[str, Any]]] = []
    if lessons_dir.is_dir():
        for p in lessons_dir.glob("*.md"):
            meta, _ = parse_markdown_frontmatter(p.read_text(encoding="utf-8"))
            lessons.append((p, meta))
    lessons.sort(key=lambda item: id_sort_key(str(item[1].get("id", item[0].stem))))

    candidates: list[tuple[Path, dict[str, Any]]] = []
    if candidates_dir.is_dir():
        for p in candidates_dir.glob("*.md"):
            meta, _ = parse_markdown_frontmatter(p.read_text(encoding="utf-8"))
            candidates.append((p, meta))
    candidates.sort(key=lambda item: id_sort_key(str(item[1].get("id", item[0].stem))))

    active_md, cand_md, archive_md = _build_readme_tables(lessons, candidates)
    current_readme = readme_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    updated_readme = _replace_marker_section(
        current_readme, "<!-- LESSON_INDEX_START -->", "<!-- LESSON_INDEX_END -->", active_md
    )
    if "<!-- CANDIDATE_INDEX_START -->" in updated_readme:
        updated_readme = _replace_marker_section(
            updated_readme,
            "<!-- CANDIDATE_INDEX_START -->",
            "<!-- CANDIDATE_INDEX_END -->",
            cand_md,
        )
    if "<!-- ARCHIVE_INDEX_START -->" in updated_readme:
        updated_readme = _replace_marker_section(
            updated_readme,
            "<!-- ARCHIVE_INDEX_START -->",
            "<!-- ARCHIVE_INDEX_END -->",
            archive_md,
        )

    expected_by_source = _build_by_source_map(memory_dir, lessons)
    existing_by_source = set(by_source_root.rglob("*.md")) if by_source_root.is_dir() else set()

    changed: list[Path] = []
    messages: list[str] = []

    if updated_readme != current_readme:
        changed.append(readme_path)
        messages.append("README.md cần cập nhật bảng index.")
        if not check_only:
            atomic_write_text(readme_path, updated_readme, memory_dir)

    for target_file, expected_content in expected_by_source.items():
        current_content = (
            target_file.read_text(encoding="utf-8").replace("\r\n", "\n")
            if target_file.is_file()
            else None
        )
        if current_content != expected_content:
            changed.append(target_file)
            messages.append(f"Cập nhật `{target_file.relative_to(memory_dir).as_posix()}`.")
            if not check_only:
                atomic_write_text(target_file, expected_content, memory_dir)

    stale_files = existing_by_source - set(expected_by_source.keys())
    for stale in sorted(stale_files):
        changed.append(stale)
        messages.append(f"Xóa index dẫn chiếu thừa `{stale.relative_to(memory_dir).as_posix()}`.")
        if not check_only:
            ensure_within_allowed(stale, memory_dir)
            stale.unlink()

    if check_only and changed:
        return RebuildResult(ok=False, changed_files=changed, messages=messages)
    return RebuildResult(ok=True, changed_files=changed, messages=messages)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tái tạo README index và by-source cho AI Memory.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    parser.add_argument("--check", action="store_true", help="Chỉ kiểm tra độ đồng bộ, không ghi file.")
    args = parser.parse_args(argv)

    res = rebuild_all(args.memory_dir, repo_root=args.repo_root, check_only=args.check)
    for msg in res.messages:
        print(msg)
    if not res.ok:
        print("Index/by-source chưa đồng bộ. Hãy chạy `uv run poe memory-reindex`.")
        return 1
    print(f"Rebuild index OK ({len(res.changed_files)} file thay đổi).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
