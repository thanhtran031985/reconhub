"""Phát hiện bài học gần trùng bằng công thức trọng số deterministic (`detect_duplicates.py`)."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _common import (  # noqa: E402
    DEFAULT_MEMORY_DIR,
    extract_sections,
    jaccard_similarity,
    parse_markdown_frontmatter,
    scope_patterns_overlap,
    tokenize,
)


@dataclass(frozen=True)
class DuplicateMatch:
    lesson_id: str
    file_path: Path
    score: float
    decision: str
    breakdown: dict[str, float]


def _extract_feature_bag(path: Path) -> tuple[str, dict[str, Any], dict[str, str]]:
    text = path.read_text(encoding="utf-8")
    meta, body = parse_markdown_frontmatter(text)
    sections = extract_sections(body)
    item_id = str(meta.get("id") or meta.get("incident_id") or path.stem)
    return item_id, meta, sections


def compute_duplicate_score(
    cand_meta: dict[str, Any],
    cand_sections: dict[str, str],
    target_meta: dict[str, Any],
    target_sections: dict[str, str],
) -> tuple[float, dict[str, float]]:
    """Công thức V2 mục 10A:
    0.30 * error_signature_similarity
    + 0.25 * root_cause_similarity
    + 0.20 * scope_overlap
    + 0.15 * technology_overlap
    + 0.10 * prevention_similarity
    """
    err_a = tokenize(cand_meta.get("error_signatures") or []) | tokenize(
        cand_sections.get("error signatures", "")
    )
    err_b = tokenize(target_meta.get("error_signatures") or []) | tokenize(
        target_sections.get("error signatures", "")
    )
    err_sim = jaccard_similarity(err_a, err_b)

    rc_a = tokenize(cand_meta.get("root_cause_categories") or []) | tokenize(
        cand_sections.get("root cause", "") + " " + cand_sections.get("root cause hypothesis", "")
    )
    rc_b = tokenize(target_meta.get("root_cause_categories") or []) | tokenize(
        target_sections.get("root cause", "") + " " + target_sections.get("root cause hypothesis", "")
    )
    rc_sim = jaccard_similarity(rc_a, rc_b)

    paths_a = (cand_meta.get("scope") or {}).get("paths") or []
    paths_b = (target_meta.get("scope") or {}).get("paths") or []
    scope_sim = scope_patterns_overlap([str(p) for p in paths_a], [str(p) for p in paths_b])

    tech_a = {str(t).strip().lower() for t in (cand_meta.get("technologies") or []) if t}
    tech_b = {str(t).strip().lower() for t in (target_meta.get("technologies") or []) if t}
    tech_sim = jaccard_similarity(tech_a, tech_b)

    prev_a = tokenize(
        cand_sections.get("prevention checklist", "")
        + " "
        + cand_sections.get("proposed prevention checklist", "")
    )
    prev_b = tokenize(
        target_sections.get("prevention checklist", "")
        + " "
        + target_sections.get("proposed prevention checklist", "")
    )
    prev_sim = jaccard_similarity(prev_a, prev_b)

    total = round(
        0.30 * err_sim
        + 0.25 * rc_sim
        + 0.20 * scope_sim
        + 0.15 * tech_sim
        + 0.10 * prev_sim,
        4,
    )
    return total, {
        "error_signature": round(err_sim, 3),
        "root_cause": round(rc_sim, 3),
        "scope": round(scope_sim, 3),
        "technology": round(tech_sim, 3),
        "prevention": round(prev_sim, 3),
    }


def classify_score(score: float) -> str:
    if score >= 0.80:
        return "update_existing"
    if score >= 0.60:
        return "review_required"
    return "allow_new"


def find_duplicates_for_file(
    candidate_file: Path,
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    min_score: float = 0.0,
) -> list[DuplicateMatch]:
    """So sánh một file ứng viên với toàn bộ `lessons/` và `candidates/` hiện có."""
    _, cand_meta, cand_sections = _extract_feature_bag(candidate_file)
    resolved_cand = candidate_file.resolve()

    pool: list[Path] = []
    for sub in ("lessons", "candidates"):
        d = memory_dir / sub
        if d.is_dir():
            pool.extend(sorted(d.glob("*.md")))

    matches: list[DuplicateMatch] = []
    for other_file in pool:
        if other_file.resolve() == resolved_cand:
            continue
        other_id, other_meta, other_sections = _extract_feature_bag(other_file)
        if str(other_meta.get("status", "")) in ("archived", "quarantined"):
            continue
        score, breakdown = compute_duplicate_score(
            cand_meta, cand_sections, other_meta, other_sections
        )
        if score >= min_score:
            matches.append(
                DuplicateMatch(
                    lesson_id=other_id,
                    file_path=other_file,
                    score=score,
                    decision=classify_score(score),
                    breakdown=breakdown,
                )
            )

    matches.sort(key=lambda m: (-m.score, m.lesson_id))
    return matches


def scan_all_pairwise_duplicates(
    memory_dir: Path = DEFAULT_MEMORY_DIR,
    threshold: float = 0.60,
) -> list[tuple[str, str, float, str]]:
    """Quét toàn bộ cặp lesson/candidate tìm các cặp có `score >= threshold`."""
    files: list[Path] = []
    for sub in ("lessons", "candidates"):
        d = memory_dir / sub
        if d.is_dir():
            files.extend(sorted(d.glob("*.md")))

    bags = [_extract_feature_bag(f) for f in files]
    pairs: list[tuple[str, str, float, str]] = []
    for i in range(len(bags)):
        id_a, meta_a, sec_a = bags[i]
        if str(meta_a.get("status", "")) in ("archived", "quarantined"):
            continue
        for j in range(i + 1, len(bags)):
            id_b, meta_b, sec_b = bags[j]
            if str(meta_b.get("status", "")) in ("archived", "quarantined"):
                continue
            score, _ = compute_duplicate_score(meta_a, sec_a, meta_b, sec_b)
            if score >= threshold:
                pairs.append((id_a, id_b, score, classify_score(score)))
    pairs.sort(key=lambda item: -item[2])
    return pairs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phát hiện trùng lặp bài học trong AI Memory.")
    parser.add_argument("--memory-dir", type=Path, default=DEFAULT_MEMORY_DIR)
    parser.add_argument("--candidate", type=Path, default=None, help="Đường dẫn file ứng viên cần so sánh.")
    parser.add_argument("--threshold", type=float, default=0.60)
    args = parser.parse_args(argv)

    if args.candidate is not None:
        results = find_duplicates_for_file(args.candidate, args.memory_dir, min_score=0.0)
        if not results:
            print("Không có lesson/candidate nào để so sánh.")
            return 0
        for r in results[:5]:
            print(
                f"{r.lesson_id} | score={r.score:.2f} | decision={r.decision} | breakdown={r.breakdown}"
            )
        return 0

    pairs = scan_all_pairwise_duplicates(args.memory_dir, threshold=args.threshold)
    if not pairs:
        print(f"Không phát hiện cặp trùng lặp nào >= {args.threshold:.2f}.")
        return 0
    for id_a, id_b, score, decision in pairs:
        print(f"{id_a} <-> {id_b}: score={score:.2f} ({decision})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
