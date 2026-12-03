"""Kiểm định deterministic toàn bộ kho Project Learning Memory V2 (`validate_lessons.py`)."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    CANDIDATE_ID_RE,
    DEFAULT_MEMORY_DIR,
    DEFAULT_REPO_ROOT,
    DOMAIN_ID_RE,
    INCIDENT_ID_RE,
    VALID_INCIDENT_STATUSES,
    VALID_LESSON_STATUSES,
    VALID_SEVERITIES,
    extract_sections,
    parse_markdown_frontmatter,
    scan_placeholders,
    scan_secrets,
)

MAX_README_LINES = 200
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#?\s]+)(?:#[^)]*)?\)")
REQUIRED_ACTIVE_SECTIONS = (
    "context",
    "symptoms",
    "root cause",
    "permanent fix",
    "prevention checklist",
    "verification",
    "regression guard",
    "applicability",
)
REQUIRED_V2_META_KEYS = (
    "id",
    "title",
    "status",
    "severity",
    "scope",
    "technologies",
    "error_signatures",
    "root_cause_categories",
    "provenance",
    "evidence",
    "validity",
    "usage",
    "automation",
    "lifecycle",
)


@dataclass
class ValidationReport:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _check_markdown_links(md_path: Path, text: str, errors: list[str]) -> None:
    for match in MARKDOWN_LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not target or "://" in target or target.startswith("mailto:"):
            continue
        resolved = (md_path.parent / target).resolve()
        if not resolved.exists():
            errors.append(f"{md_path.name}: liên kết nội bộ bị hỏng `{target}`")


def _extract_between_markers(text: str, start_marker: str, end_marker: str) -> str | None:
    s_idx = text.find(start_marker)
    e_idx = text.find(end_marker)
    if s_idx == -1 or e_idx == -1 or e_idx < s_idx:
        return None
    return text[s_idx + len(start_marker) : e_idx]


def _validate_lesson_file(
    lesson_file: Path,
    repo_root: Path,
    seen_ids: dict[str, str],
    active_ids: set[str],
    inactive_index_forbidden_ids: set[str],
    errors: list[str],
    warnings: list[str],
) -> None:
    text = lesson_file.read_text(encoding="utf-8")
    for sec_err in scan_secrets(text):
        errors.append(f"{lesson_file.name}: {sec_err}")
    _check_markdown_links(lesson_file, text, errors)

    try:
        meta, body = parse_markdown_frontmatter(text)
    except ValueError as exc:
        errors.append(f"{lesson_file.name}: lỗi YAML frontmatter — {exc}")
        return

    for key in REQUIRED_V2_META_KEYS:
        if key not in meta:
            errors.append(f"{lesson_file.name}: thiếu trường metadata V2 bắt buộc `{key}`")

    lesson_id = str(meta.get("id") or "").strip()
    if not DOMAIN_ID_RE.match(lesson_id):
        errors.append(f"{lesson_file.name}: ID không hợp lệ `{lesson_id}` (cần dạng DOMAIN-NNN)")
    else:
        if not (lesson_file.stem == lesson_id or lesson_file.stem.startswith(f"{lesson_id}-")):
            errors.append(f"{lesson_file.name}: tên file phải bắt đầu bằng `{lesson_id}`")
        if lesson_id in seen_ids:
            errors.append(
                f"{lesson_file.name}: trùng ID `{lesson_id}` với `{seen_ids[lesson_id]}` (duplicate ID)"
            )
        else:
            seen_ids[lesson_id] = lesson_file.name

    status = str(meta.get("status") or "").strip()
    if status not in VALID_LESSON_STATUSES:
        errors.append(f"{lesson_file.name}: status không hợp lệ `{status}`")

    severity = str(meta.get("severity") or "").strip()
    if severity not in VALID_SEVERITIES:
        errors.append(f"{lesson_file.name}: severity không hợp lệ `{severity}`")

    scope = meta.get("scope")
    if not isinstance(scope, dict) or not isinstance(scope.get("paths"), list) or not scope["paths"]:
        errors.append(f"{lesson_file.name}: `scope.paths` phải là danh sách khác rỗng")
    else:
        for pat in scope["paths"]:
            if str(pat).strip() in ("*", "**", "**/*"):
                warnings.append(f"{lesson_file.name}: `scope.paths` quá rộng (`{pat}`)")

    raw_lc = meta.get("lifecycle")
    lifecycle: dict[str, Any] = raw_lc if isinstance(raw_lc, dict) else {}
    if status == "superseded" and not lifecycle.get("superseded_by"):
        errors.append(f"{lesson_file.name}: lesson `superseded` bắt buộc có `lifecycle.superseded_by`")

    if status in ("superseded", "archived", "quarantined"):
        inactive_index_forbidden_ids.add(lesson_id)

    if status == "active":
        active_ids.add(lesson_id)
        for ph_err in scan_placeholders(text):
            errors.append(f"{lesson_file.name}: {ph_err}")

        evidence = meta.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            errors.append(f"{lesson_file.name}: lesson `active` bắt buộc có ít nhất 1 `evidence`")
        else:
            for item in evidence:
                if not isinstance(item, dict) or not item.get("ref"):
                    errors.append(f"{lesson_file.name}: mục `evidence` thiếu `ref`")
                    continue
                ev_type = str(item.get("type") or "")
                ref_str = str(item["ref"]).strip()
                if ev_type in ("test", "code", "doc", "file"):
                    clean_ref = ref_str.split("#", 1)[0].split(":", 1)[0]
                    if not (repo_root / clean_ref).exists():
                        errors.append(
                            f"{lesson_file.name}: file bằng chứng không tồn tại `{clean_ref}`"
                        )

        sections = extract_sections(body)
        for req_sec in REQUIRED_ACTIVE_SECTIONS:
            if not sections.get(req_sec):
                errors.append(f"{lesson_file.name}: thiếu nội dung mục bắt buộc `## {req_sec.title()}`")

        raw_auto = meta.get("automation")
        automation: dict[str, Any] = raw_auto if isinstance(raw_auto, dict) else {}
        guard_ref = str(automation.get("regression_guard") or "").strip()
        if guard_ref and "/" in guard_ref and not (repo_root / guard_ref).exists():
            errors.append(
                f"{lesson_file.name}: `automation.regression_guard` không tồn tại `{guard_ref}`"
            )
        if not guard_ref and not sections.get("regression guard"):
            errors.append(
                f"{lesson_file.name}: lesson `active` phải có `regression_guard` hoặc giải thích lý do"
            )


def _validate_candidate_file(
    cand_file: Path,
    seen_ids: dict[str, str],
    errors: list[str],
) -> None:
    text = cand_file.read_text(encoding="utf-8")
    for sec_err in scan_secrets(text):
        errors.append(f"{cand_file.name}: {sec_err}")
    _check_markdown_links(cand_file, text, errors)

    try:
        meta, _ = parse_markdown_frontmatter(text)
    except ValueError as exc:
        errors.append(f"{cand_file.name}: lỗi YAML frontmatter — {exc}")
        return

    cand_id = str(meta.get("id") or "").strip()
    if not (CANDIDATE_ID_RE.match(cand_id) or DOMAIN_ID_RE.match(cand_id)):
        errors.append(f"{cand_file.name}: ID candidate không hợp lệ `{cand_id}`")
    elif cand_id in seen_ids:
        errors.append(f"{cand_file.name}: trùng ID `{cand_id}` với `{seen_ids[cand_id]}`")
    else:
        seen_ids[cand_id] = cand_file.name

    status = str(meta.get("status") or "").strip()
    if status not in ("candidate", "draft"):
        errors.append(f"{cand_file.name}: file trong `candidates/` phải có status `candidate` hoặc `draft`")


def _validate_incident_file(
    inc_file: Path,
    seen_ids: dict[str, str],
    errors: list[str],
) -> None:
    text = inc_file.read_text(encoding="utf-8")
    for sec_err in scan_secrets(text):
        errors.append(f"{inc_file.name}: {sec_err}")
    _check_markdown_links(inc_file, text, errors)

    try:
        meta, _ = parse_markdown_frontmatter(text)
    except ValueError as exc:
        errors.append(f"{inc_file.name}: lỗi YAML frontmatter — {exc}")
        return

    inc_id = str(meta.get("incident_id") or "").strip()
    if not INCIDENT_ID_RE.match(inc_id):
        errors.append(f"{inc_file.name}: `incident_id` không hợp lệ `{inc_id}` (cần INC-YYYYMMDD-NNN)")
    elif inc_id in seen_ids:
        errors.append(f"{inc_file.name}: trùng `incident_id` `{inc_id}` với `{seen_ids[inc_id]}`")
    else:
        seen_ids[inc_id] = inc_file.name

    status = str(meta.get("status") or "").strip()
    if status not in VALID_INCIDENT_STATUSES:
        errors.append(f"{inc_file.name}: status incident không hợp lệ `{status}`")


def validate_memory(
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    repo_root: Path = DEFAULT_REPO_ROOT,
) -> ValidationReport:
    """Kiểm tra toàn diện kho `docs/ai-memory/`."""
    errors: list[str] = []
    warnings: list[str] = []

    if not memory_dir.is_dir():
        return ValidationReport(ok=False, errors=[f"Không tìm thấy thư mục {memory_dir}"])

    for sub in ("lessons", "incidents", "candidates", "by-source", "reports", "archive"):
        if not (memory_dir / sub).is_dir():
            errors.append(f"Thiếu thư mục con bắt buộc: `docs/ai-memory/{sub}`")

    readme_path = memory_dir / "README.md"
    active_index_block = ""
    if not readme_path.is_file():
        errors.append("Thiếu `docs/ai-memory/README.md`")
    else:
        readme_text = readme_path.read_text(encoding="utf-8")
        for sec_err in scan_secrets(readme_text):
            errors.append(f"README.md: {sec_err}")
        _check_markdown_links(readme_path, readme_text, errors)
        line_count = len(readme_text.splitlines())
        if line_count > MAX_README_LINES:
            errors.append(f"README.md vượt giới hạn {MAX_README_LINES} dòng (hiện tại: {line_count})")
        extracted = _extract_between_markers(
            readme_text, "<!-- LESSON_INDEX_START -->", "<!-- LESSON_INDEX_END -->"
        )
        if extracted is None:
            errors.append("README.md thiếu cặp marker `<!-- LESSON_INDEX_START -->` / `<!-- LESSON_INDEX_END -->`")
        else:
            active_index_block = extracted

    seen_ids: dict[str, str] = {}
    active_ids: set[str] = set()
    forbidden_in_active_index: set[str] = set()

    lessons_dir = memory_dir / "lessons"
    if lessons_dir.is_dir():
        for lesson_file in sorted(lessons_dir.glob("*.md")):
            _validate_lesson_file(
                lesson_file,
                repo_root,
                seen_ids,
                active_ids,
                forbidden_in_active_index,
                errors,
                warnings,
            )

    candidates_dir = memory_dir / "candidates"
    if candidates_dir.is_dir():
        for cand_file in sorted(candidates_dir.glob("*.md")):
            _validate_candidate_file(cand_file, seen_ids, errors)

    incidents_dir = memory_dir / "incidents"
    if incidents_dir.is_dir():
        for inc_file in sorted(incidents_dir.rglob("*.md")):
            _validate_incident_file(inc_file, seen_ids, errors)

    reports_dir = memory_dir / "reports"
    if reports_dir.is_dir():
        for rep_file in sorted(reports_dir.glob("*.md")):
            for sec_err in scan_secrets(rep_file.read_text(encoding="utf-8")):
                errors.append(f"reports/{rep_file.name}: {sec_err}")

    if active_index_block:
        for act_id in sorted(active_ids):
            if f"| {act_id} |" not in active_index_block and f"[{act_id}]" not in active_index_block:
                errors.append(
                    f"README.md index thiếu lesson active `{act_id}` (cần chạy `rebuild_index.py`)"
                )
        for bad_id in sorted(forbidden_in_active_index):
            if f"| {bad_id} |" in active_index_block or f"[{bad_id}]" in active_index_block:
                errors.append(
                    f"README.md bảng Active vẫn còn chứa bài không active `{bad_id}`"
                )

    return ValidationReport(ok=len(errors) == 0, errors=errors, warnings=warnings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kiểm định kho Project Learning Memory V2.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    args = parser.parse_args(argv)

    report = validate_memory(args.memory_dir, repo_root=args.repo_root)
    for warn in report.warnings:
        print(f"[WARN] {warn}")
    if not report.ok:
        for err in report.errors:
            print(f"[ERROR] {err}")
        print(f"Validation FAILED ({len(report.errors)} lỗi).")
        return 1

    print(f"Validation OK ({len(report.warnings)} cảnh báo).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
