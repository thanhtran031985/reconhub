"""Kiểm chứng bằng chứng tham chiếu và phát hiện thay đổi source sau commit xác minh (`verify_evidence.py`)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    DEFAULT_MEMORY_DIR,
    DEFAULT_REPO_ROOT,
    parse_markdown_frontmatter,
    path_matches_glob,
)


@dataclass
class EvidenceFinding:
    lesson_id: str
    status: str
    needs_revalidation: bool = False
    stale: bool = False
    missing_refs: list[str] = field(default_factory=list)
    changed_sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _git_commit_exists(repo_root: Path, rev: str) -> bool:
    if not rev or not (repo_root / ".git").exists():
        return False
    proc = subprocess.run(
        ["git", "cat-file", "-e", f"{rev}^{{commit}}"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _git_changed_files_since(repo_root: Path, rev: str) -> list[str]:
    proc = subprocess.run(
        ["git", "diff", "--name-only", f"{rev}..HEAD"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []
    return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]


def verify_all_evidence(
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    repo_root: Path = DEFAULT_REPO_ROOT,
) -> list[EvidenceFinding]:
    """Kiểm tra bằng chứng file/commit và hạn xác minh của tất cả bài học."""
    lessons_dir = memory_dir / "lessons"
    findings: list[EvidenceFinding] = []
    if not lessons_dir.is_dir():
        return findings

    today = datetime.now(UTC).date()

    for lesson_file in sorted(lessons_dir.glob("*.md")):
        meta, _ = parse_markdown_frontmatter(lesson_file.read_text(encoding="utf-8"))
        lid = str(meta.get("id") or lesson_file.stem)
        status = str(meta.get("status") or "draft")
        if status in ("archived", "superseded"):
            continue

        finding = EvidenceFinding(lesson_id=lid, status=status)

        for ev in meta.get("evidence") or []:
            if not isinstance(ev, dict):
                continue
            ev_type = str(ev.get("type") or "")
            ref = str(ev.get("ref") or "").strip()
            if not ref:
                continue
            if ev_type in ("test", "code", "doc", "file"):
                clean_ref = ref.split("#", 1)[0].split(":", 1)[0]
                if not (repo_root / clean_ref).exists():
                    finding.missing_refs.append(clean_ref)
                    finding.needs_revalidation = True
            elif ev_type == "commit" and (repo_root / ".git").exists():
                if not _git_commit_exists(repo_root, ref):
                    finding.missing_refs.append(f"commit:{ref}")
                    finding.needs_revalidation = True

        guard_ref = str((meta.get("automation") or {}).get("regression_guard") or "").strip()
        if guard_ref and "/" in guard_ref and not (repo_root / guard_ref).exists():
            finding.missing_refs.append(guard_ref)
            finding.needs_revalidation = True

        validity = meta.get("validity") or {}
        last_date_str = str(validity.get("last_verified_date") or "").strip()
        expires_days = int(validity.get("expires_after_days") or 180)
        if last_date_str:
            try:
                last_date = datetime.strptime(last_date_str, "%Y-%m-%d").date()
                age_days = (today - last_date).days
                if age_days > expires_days:
                    finding.stale = True
                    finding.notes.append(
                        f"Quá hạn xác minh ({age_days} ngày > {expires_days} ngày)."
                    )
            except ValueError:
                finding.notes.append(f"Định dạng ngày không hợp lệ: `{last_date_str}`.")

        last_commit = str(validity.get("last_verified_commit") or "").strip()
        revalidate_globs = [
            str(g)
            for g in (validity.get("revalidate_when") or [])
            if any(ch in str(g) for ch in ("/", "*", "."))
        ]
        if last_commit and revalidate_globs and _git_commit_exists(repo_root, last_commit):
            changed = _git_changed_files_since(repo_root, last_commit)
            matched_changes = [
                cf for cf in changed if any(path_matches_glob(cf, g) for g in revalidate_globs)
            ]
            if matched_changes:
                finding.changed_sources.extend(matched_changes[:10])
                finding.needs_revalidation = True
                finding.notes.append(
                    f"Source thuộc `revalidate_when` đã thay đổi sau `{last_commit}` ({len(matched_changes)} file)."
                )

        findings.append(finding)

    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm chứng bằng chứng & độ mới bài học AI Memory.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    parser.add_argument("--strict", action="store_true", help="Trả exit code 1 nếu có bài cần revalidation.")
    args = parser.parse_args(argv)

    findings = verify_all_evidence(args.memory_dir, repo_root=args.repo_root)
    if not findings:
        print("Không có bài học nào cần kiểm chứng.")
        return 0

    flagged = 0
    for f in findings:
        if f.needs_revalidation or f.stale:
            flagged += 1
            print(
                f"[REVALIDATE] {f.lesson_id} (status={f.status}): "
                f"missing={f.missing_refs}, changed={f.changed_sources}, notes={f.notes}"
            )
        else:
            print(f"[OK] {f.lesson_id} (status={f.status}) — bằng chứng và phạm vi còn hiệu lực.")

    if args.strict and flagged > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
