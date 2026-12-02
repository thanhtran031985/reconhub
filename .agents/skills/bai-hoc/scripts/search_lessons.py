"""Tra cứu bài học liên quan theo progressive loading (`search_lessons.py`)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    DEFAULT_MEMORY_DIR,
    extract_bullets,
    extract_sections,
    id_sort_key,
    parse_markdown_frontmatter,
    path_matches_glob,
    tokenize,
)


@dataclass
class SearchMatch:
    lesson_id: str
    title: str
    status: str
    severity: str
    score: float
    file_path: Path
    matched_reasons: list[str] = field(default_factory=list)
    prevention_checks: list[str] = field(default_factory=list)
    regression_guard: str = ""
    validity_note: str = ""


def _load_lessons_by_id(
    memory_dir: Path,
) -> dict[str, tuple[Path, dict[str, Any], dict[str, str]]]:
    lessons_dir = memory_dir / "lessons"
    out: dict[str, tuple[Path, dict[str, Any], dict[str, str]]] = {}
    if not lessons_dir.is_dir():
        return out
    for p in sorted(lessons_dir.glob("*.md")):
        meta, body = parse_markdown_frontmatter(p.read_text(encoding="utf-8"))
        lid = str(meta.get("id") or p.stem)
        out[lid] = (p, meta, extract_sections(body))
    return out


def _resolve_superseded_target(
    lesson_id: str,
    catalog: dict[str, tuple[Path, dict[str, Any], dict[str, str]]],
) -> tuple[str, str | None]:
    visited: set[str] = set()
    cur = lesson_id
    redirected_from: str | None = None
    while cur in catalog and cur not in visited:
        visited.add(cur)
        _, meta, _ = catalog[cur]
        if str(meta.get("status", "")) != "superseded":
            break
        nxt = str((meta.get("lifecycle") or {}).get("superseded_by") or "").strip()
        if not nxt or nxt not in catalog:
            break
        redirected_from = lesson_id
        cur = nxt
    return cur, redirected_from


def search_lessons(
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    *,
    query: str = "",
    file_paths: Sequence[str] | None = None,
    technologies: Sequence[str] | None = None,
    error_signatures: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    status_filter: str | None = None,
    include_archived: bool = False,
) -> list[SearchMatch]:
    """Lọc deterministic các bài học phù hợp với scope của task."""
    catalog = _load_lessons_by_id(memory_dir)
    q_tokens = tokenize(query)
    req_paths = [p.replace("\\", "/").strip("/") for p in (file_paths or []) if p]
    req_techs = {t.strip().lower() for t in (technologies or []) if t}
    req_errs = [e.strip().lower() for e in (error_signatures or []) if e]
    req_cats = {c.strip().lower() for c in (categories or []) if c}

    has_any_filter = bool(q_tokens or req_paths or req_techs or req_errs or req_cats or status_filter)
    merged_matches: dict[str, SearchMatch] = {}

    for raw_id, (_p, raw_meta, raw_sec) in catalog.items():
        raw_status = str(raw_meta.get("status", "draft"))
        if raw_status == "quarantined":
            continue
        if raw_status == "archived" and not include_archived:
            continue

        reasons: list[str] = []
        score = 0.0

        scope = raw_meta.get("scope") or {}
        scope_paths = [str(sp) for sp in (scope.get("paths") or [])]
        excluded_paths = [str(ep) for ep in (scope.get("excluded_paths") or [])]

        if req_paths:
            non_excluded = [
                rp for rp in req_paths if not any(path_matches_glob(rp, ex) for ex in excluded_paths)
            ]
            if any(path_matches_glob(rp, sp) for rp in non_excluded for sp in scope_paths):
                score += 4.0
                reasons.append("khớp scope.paths")

        lesson_techs = {str(t).strip().lower() for t in (raw_meta.get("technologies") or [])}
        if req_techs and (req_techs & lesson_techs):
            score += 2.0
            reasons.append(f"khớp công nghệ ({', '.join(sorted(req_techs & lesson_techs))})")

        lesson_errs = [str(e).lower() for e in (raw_meta.get("error_signatures") or [])]
        if req_errs and any(re_item in le or le in re_item for re_item in req_errs for le in lesson_errs):
            score += 5.0
            reasons.append("khớp error_signatures")

        lesson_cats = {str(c).strip().lower() for c in (raw_meta.get("root_cause_categories") or [])}
        if req_cats and (req_cats & lesson_cats):
            score += 3.0
            reasons.append("khớp root_cause_categories")

        if q_tokens:
            haystack = (
                tokenize(str(raw_meta.get("title", "")))
                | tokenize(lesson_errs)
                | tokenize(list(lesson_cats))
                | tokenize(raw_sec.get("symptoms", ""))
            )
            overlap = q_tokens & haystack
            if overlap:
                score += 1.5 * (len(overlap) / len(q_tokens))
                reasons.append(f"khớp từ khóa ({', '.join(sorted(overlap)[:4])})")

        if has_any_filter and score <= 0.0 and not status_filter:
            continue

        target_id, redirected_from = _resolve_superseded_target(raw_id, catalog)
        target_path, target_meta, target_sec = catalog[target_id]
        target_status = str(target_meta.get("status", "draft"))

        if target_status == "archived" and not include_archived:
            continue
        if status_filter and target_status != status_filter:
            continue
        if not status_filter and target_status not in ("active", "needs-revalidation", "stale"):
            continue

        # Ưu tiên nhẹ theo số lần áp dụng thành công trong thực tế
        applied_cnt = int((target_meta.get("usage") or {}).get("applied_count") or 0)
        final_score = round(score + min(applied_cnt * 0.1, 1.0), 3)

        if redirected_from:
            reasons.append(f"chuyển hướng từ bài đã superseded `{redirected_from}`")

        validity_note = ""
        if target_status in ("needs-revalidation", "stale"):
            validity_note = (
                f"{target_id} đang ở trạng thái `{target_status}` — cần kiểm chứng lại, không áp dụng mù quáng."
            )

        prev_checks = extract_bullets(target_sec.get("prevention checklist", ""))
        reg_guard = str((target_meta.get("automation") or {}).get("regression_guard") or "").strip()

        existing = merged_matches.get(target_id)
        if existing is None or final_score > existing.score:
            merged_matches[target_id] = SearchMatch(
                lesson_id=target_id,
                title=str(target_meta.get("title", "")),
                status=target_status,
                severity=str(target_meta.get("severity", "medium")),
                score=final_score,
                file_path=target_path,
                matched_reasons=reasons,
                prevention_checks=prev_checks,
                regression_guard=reg_guard,
                validity_note=validity_note,
            )

    results = list(merged_matches.values())
    results.sort(key=lambda m: (-m.score, id_sort_key(m.lesson_id)))
    return results


def format_search_output(matches: Sequence[SearchMatch]) -> str:
    if not matches:
        return "Không tìm thấy lesson đã xác minh phù hợp với scope hiện tại."

    lines: list[str] = ["Applicable lessons:"]
    checks: list[str] = []
    guards: list[str] = []
    warnings: list[str] = []

    for m in matches:
        lines.append(f"- {m.lesson_id} ({m.status}, {m.severity}): {m.title}")
        for chk in m.prevention_checks:
            checks.append(f"- [{m.lesson_id}] {chk}")
        if m.regression_guard:
            guards.append(f"- [{m.lesson_id}] {m.regression_guard}")
        if m.validity_note:
            warnings.append(f"- {m.validity_note}")

    lines.append("\nRequired prevention checks:")
    lines.extend(checks or ["- (Xem chi tiết trong file bài học)"])

    lines.append("\nRequired regression tests:")
    lines.extend(guards or ["- (Chưa khai báo regression guard tự động)"])

    lines.append("\nPotential conflicts or outdated lessons:")
    lines.extend(warnings or ["- Không có."])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tra cứu bài học trong Project Learning Memory.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--query", default="", help="Từ khóa mô tả task hoặc triệu chứng.")
    parser.add_argument("--path", action="append", default=[], help="Đường dẫn file dự kiến sửa (lặp được).")
    parser.add_argument("--tech", action="append", default=[], help="Công nghệ liên quan (lặp được).")
    parser.add_argument("--error", action="append", default=[], help="Chuỗi lỗi (lặp được).")
    parser.add_argument("--category", action="append", default=[], help="Nhóm nguyên nhân gốc (lặp được).")
    parser.add_argument("--status", default=None, help="Lọc theo status cụ thể.")
    parser.add_argument("--include-archived", action="store_true")
    args = parser.parse_args(argv)

    matches = search_lessons(
        args.memory_dir,
        query=args.query,
        file_paths=args.path,
        technologies=args.tech,
        error_signatures=args.error,
        categories=args.category,
        status_filter=args.status,
        include_archived=args.include_archived,
    )
    print(format_search_output(matches))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
