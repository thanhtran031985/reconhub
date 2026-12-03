"""Unit tests cho Project Learning Memory V2 (task 112-ai-project-learning-memory).

Kiểm chứng cấu trúc kho bài học, skill `/bai-hoc`, 6 script deterministic,
cơ chế chống trùng `duplicate_score`, quét secret, cập nhật telemetry nguyên tử,
và safe backup/rollback khi validator thất bại.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "bai-hoc"
SCRIPTS_DIR = SKILL_DIR / "scripts"
REFS_DIR = SKILL_DIR / "references"
MEMORY_DIR = REPO_ROOT / "docs" / "ai-memory"


def _load_script(name: str) -> ModuleType:
    script_path = SCRIPTS_DIR / f"{name}.py"
    assert script_path.is_file(), f"Thiếu script {script_path}"
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(f"bai_hoc_{name}", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sample_active_lesson(
    lesson_id: str = "UI-001",
    title: str = "Avoid duplicate Dash page registration",
    status: str = "active",
    extra_body: str = "",
    verified_ref: str = "tests/unit/test_page_registry_guard.py",
) -> str:
    return f"""---
id: {lesson_id}
title: {title}
status: {status}
severity: high

scope:
  paths:
    - app/ui/pages/**
  symbols:
    - dash.register_page
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - dash
  - dash-mantine-components

error_signatures:
  - duplicate page registration
  - duplicate paths

root_cause_categories:
  - circular-import
  - page-imported-from-another-page

provenance:
  source_type: incident
  source_ref: INC-20261202-001
  discovered_in_branch: feat/66-queue-health-tab
  discovered_in_commit: ef2c38e
  created_by: ai-proposed-human-approved

evidence:
  - type: test
    ref: {verified_ref}
  - type: code
    ref: app/ui/pages/queue_health.py

validity:
  last_verified_date: "2026-12-02"
  last_verified_branch: feat/112-ai-project-learning-memory
  last_verified_commit: 3de9909
  expires_after_days: 180
  revalidate_when:
    - app/ui/pages/**

usage:
  retrieved_count: 0
  applied_count: 0
  prevented_issue_count: 0
  failed_application_count: 0
  last_retrieved: null
  last_applied: null
  last_result: null

automation:
  regression_guard: {verified_ref}
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons: []
  quarantine_reason: null
---

# {lesson_id}: {title}

## Context
Các trang Dash trong `app/ui/pages/` được nạp tự động qua cơ chế discovery của Dash.

## Symptoms
- Ứng dụng trả lỗi 500 hoặc báo trùng đường dẫn (`duplicate paths`) khi nạp trang.

## Error signatures
- `duplicate page registration`
- `duplicate paths`

## Root cause
Một file page import trực tiếp hàm/hằng từ một file page khác (`from app.ui.pages.x import ...`), khiến cùng một file được nạp dưới hai tên module và gọi `dash.register_page()` hai lần.

## Why the previous approach failed
Tái sử dụng trực tiếp hàm định dạng giữa các file trong `app/ui/pages/` thay vì tách ra `app/ui/components/`.

## Immediate workaround
Sao chép cục bộ hàm nhỏ trong page nếu chưa tách kịp (như ghi chú ở `queue_health.py`).

## Permanent fix
Tách toàn bộ hàm, hằng số và helper dùng chung sang `app/ui/components/` hoặc `app/services/`, tuyệt đối không import chéo giữa `app/ui/pages/*`.

## Prevention checklist
- Không viết `from app.ui.pages...` hoặc `from pages...` bên trong bất kỳ file nào thuộc `app/ui/pages/`.
- Đặt helper UI dùng chung vào `app/ui/components/`.

## Verification
- Chạy `uv run pytest {verified_ref} -v`.

## Regression guard
- `{verified_ref}` kiểm tra AST mọi file trong `app/ui/pages/`.

## Applicability
- Áp dụng cho mọi module trong `app/ui/pages/**`. Không áp dụng cho unit test import trực tiếp page để kiểm thử hàm nội bộ.

## Related tasks and incidents
- `INC-20261202-001`

## Change history
- 2026-12-02: Khởi tạo bài học từ bằng chứng thực tế trong repository.
{extra_body}
"""


def _init_temp_memory(tmp_path: Path) -> Path:
    mem = tmp_path / "docs" / "ai-memory"
    for sub in ("lessons", "incidents/2026", "candidates", "by-source", "reports", "archive"):
        (mem / sub).mkdir(parents=True, exist_ok=True)
    # Tạo các file tham chiếu giả lập trong repo tạm
    (tmp_path / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (tmp_path / "tests" / "unit" / "test_page_registry_guard.py").write_text("# test\n", encoding="utf-8")
    (tmp_path / "app" / "ui" / "pages").mkdir(parents=True, exist_ok=True)
    (tmp_path / "app" / "ui" / "pages" / "queue_health.py").write_text("# page\n", encoding="utf-8")
    (mem / "incidents" / "2026" / "INC-20261202-001.md").write_text(
        """---
incident_id: INC-20261202-001
task_id: "66-queue-health-tab"
status: promoted-to-lesson
severity: high
technologies: [python, dash]
affected_files: [app/ui/pages/queue_health.py]
related_lessons: [UI-001]
created_at: "2026-12-02"
resolved_at: "2026-12-02"
---

# Incident: Duplicate Dash page paths
""",
        encoding="utf-8",
    )
    (mem / "README.md").write_text(
        """# Project Learning Memory

Index ngắn gọn.

## Active lessons
<!-- LESSON_INDEX_START -->
<!-- LESSON_INDEX_END -->

## Candidate & draft lessons
<!-- CANDIDATE_INDEX_START -->
<!-- CANDIDATE_INDEX_END -->

## Superseded & archived
<!-- ARCHIVE_INDEX_START -->
<!-- ARCHIVE_INDEX_END -->
""",
        encoding="utf-8",
    )
    return mem


# ---------------------------------------------------------------------------
# Bước 1: Cấu trúc thư mục, templates & skill `/bai-hoc`
# ---------------------------------------------------------------------------


def test_structure_and_skill_files_exist() -> None:
    expected_dirs = [
        MEMORY_DIR / "lessons",
        MEMORY_DIR / "incidents",
        MEMORY_DIR / "candidates",
        MEMORY_DIR / "by-source",
        MEMORY_DIR / "reports",
        MEMORY_DIR / "archive",
        SKILL_DIR,
        REFS_DIR,
        SCRIPTS_DIR,
    ]
    for d in expected_dirs:
        assert d.is_dir(), f"Thiếu thư mục bắt buộc: {d}"

    readme = MEMORY_DIR / "README.md"
    assert readme.is_file()
    readme_text = readme.read_text(encoding="utf-8")
    assert "<!-- LESSON_INDEX_START -->" in readme_text
    assert "<!-- LESSON_INDEX_END -->" in readme_text
    assert len(readme_text.splitlines()) <= 200

    expected_refs = [
        "lesson-template.md",
        "incident-template.md",
        "candidate-template.md",
        "lifecycle-policy.md",
        "maintenance-checklist.md",
    ]
    for ref_name in expected_refs:
        assert (REFS_DIR / ref_name).is_file(), f"Thiếu file reference: {ref_name}"

    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    for mode in ("tra-cuu", "ghi", "bao-tri", "kiem-tra", "lap-chi-muc", "rut-gon", "hop-nhat"):
        assert mode in skill_md, f"SKILL.md thiếu hướng dẫn chế độ `{mode}`"


# ---------------------------------------------------------------------------
# Bước 2: Validator, Duplicate Detection, Index Rebuild, Search, Telemetry, Safe Rollback
# ---------------------------------------------------------------------------


def test_validate_and_rebuild_index_roundtrip(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    lesson_file = mem / "lessons" / "UI-001-avoid-duplicate-dash-page.md"
    lesson_file.write_text(_sample_active_lesson(), encoding="utf-8")

    rebuild_mod = _load_script("rebuild_index")
    validate_mod = _load_script("validate_lessons")

    # Khi chưa rebuild index -> validator phải báo thiếu UI-001 trong README index
    initial_report = validate_mod.validate_memory(mem, repo_root=tmp_path)
    assert not initial_report.ok
    assert any("README" in err and "UI-001" in err for err in initial_report.errors)

    # Chạy rebuild index -> sinh bảng README + by-source
    rebuild_res = rebuild_mod.rebuild_all(mem, repo_root=tmp_path)
    assert rebuild_res.ok
    assert (mem / "by-source" / "app" / "ui" / "pages.md").is_file()

    # Check mode phải xanh
    check_res = rebuild_mod.rebuild_all(mem, repo_root=tmp_path, check_only=True)
    assert check_res.ok

    # Validator sau khi rebuild phải xanh hoàn toàn
    valid_report = validate_mod.validate_memory(mem, repo_root=tmp_path)
    assert valid_report.ok, f"Validator báo lỗi bất ngờ: {valid_report.errors}"


def test_validator_catches_secrets_placeholders_and_duplicate_ids(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    validate_mod = _load_script("validate_lessons")
    rebuild_mod = _load_script("rebuild_index")

    # 1. Lesson chứa secret + placeholder TODO
    bad_text = _sample_active_lesson(
        extra_body="\nConnection string: oracle+oracledb://admin:SuperSecret123@10.0.0.1:1521/PROD\nTODO: bổ sung sau\n"
    )
    (mem / "lessons" / "UI-001-bad.md").write_text(bad_text, encoding="utf-8")
    # 2. Trùng ID UI-001 ở file thứ hai
    (mem / "lessons" / "UI-001-dup.md").write_text(_sample_active_lesson(), encoding="utf-8")
    rebuild_mod.rebuild_all(mem, repo_root=tmp_path)

    report = validate_mod.validate_memory(mem, repo_root=tmp_path)
    assert not report.ok
    joined = "\n".join(report.errors)
    assert "secret" in joined.lower() or "nhạy cảm" in joined.lower()
    assert "duplicate" in joined.lower() or "trùng id" in joined.lower()
    assert "placeholder" in joined.lower() or "todo" in joined.lower()


def test_duplicate_detection_scoring(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    (mem / "lessons" / "UI-001-avoid-duplicate-dash-page.md").write_text(
        _sample_active_lesson(), encoding="utf-8"
    )
    dup_mod = _load_script("detect_duplicates")

    # Ứng viên gần như giống hệt -> >= 0.80 (ưu tiên cập nhật bài cũ)
    near_identical = tmp_path / "cand_same.md"
    near_identical.write_text(
        _sample_active_lesson(lesson_id="UI-099", title="Duplicate Dash page registration on cross import"),
        encoding="utf-8",
    )
    matches_high = dup_mod.find_duplicates_for_file(near_identical, mem)
    assert matches_high
    assert matches_high[0].lesson_id == "UI-001"
    assert matches_high[0].score >= 0.80
    assert matches_high[0].decision == "update_existing"

    # Ứng viên khác hẳn domain SQL/Oracle -> < 0.60
    unrelated = tmp_path / "cand_sql.md"
    unrelated.write_text(
        """---
id: SQL-099
title: Use bind variables for Oracle date filtering
status: candidate
severity: medium
scope:
  paths:
    - app/engine/sql_builder.py
  symbols: []
  excluded_paths: []
technologies:
  - oracle
  - sqlalchemy
error_signatures:
  - ORA-01861 literal does not match format string
root_cause_categories:
  - implicit-date-conversion
---

# SQL-099: Use bind variables

## Prevention checklist
- Luôn truyền bind parameter kiểu datetime thay vì nối chuỗi ngày.
""",
        encoding="utf-8",
    )
    matches_low = dup_mod.find_duplicates_for_file(unrelated, mem)
    assert not matches_low or matches_low[0].score < 0.60


def test_search_lessons_filters_and_follows_superseded(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    # UI-001 bị superseded bởi UI-002; UI-003 đã archived
    old_lesson = _sample_active_lesson(lesson_id="UI-001", status="superseded").replace(
        "superseded_by: null", "superseded_by: UI-002"
    )
    new_lesson = _sample_active_lesson(
        lesson_id="UI-002", title="Isolate Dash pages and shared UI helpers", status="active"
    ).replace("supersedes: []", "supersedes: [UI-001]")
    archived_lesson = _sample_active_lesson(
        lesson_id="UI-003", title="Legacy Dash 1.x callback pattern", status="archived"
    )
    (mem / "lessons" / "UI-001-old.md").write_text(old_lesson, encoding="utf-8")
    (mem / "lessons" / "UI-002-new.md").write_text(new_lesson, encoding="utf-8")
    (mem / "lessons" / "UI-003-archived.md").write_text(archived_lesson, encoding="utf-8")

    search_mod = _load_script("search_lessons")
    results = search_mod.search_lessons(
        mem,
        file_paths=["app/ui/pages/report_lovs.py"],
        technologies=["dash"],
    )
    ids = [r.lesson_id for r in results]
    assert "UI-002" in ids
    assert "UI-001" not in ids  # đã tự chuyển sang UI-002
    assert "UI-003" not in ids  # bỏ qua archived


def test_update_usage_distinguishes_retrieved_and_applied(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    lesson_path = mem / "lessons" / "UI-001-avoid-duplicate-dash-page.md"
    lesson_path.write_text(_sample_active_lesson(), encoding="utf-8")

    usage_mod = _load_script("update_usage")
    common_mod = _load_script("_common")

    # Tăng retrieved không được làm tăng applied
    usage_mod.record_usage(mem, "UI-001", event="retrieved")
    meta1, _ = common_mod.parse_markdown_frontmatter(lesson_path.read_text(encoding="utf-8"))
    assert meta1["usage"]["retrieved_count"] == 1
    assert meta1["usage"]["applied_count"] == 0

    # Tăng applied mà thiếu evidence -> phải từ chối
    with pytest.raises(ValueError):
        usage_mod.record_usage(mem, "UI-001", event="applied", evidence=None)

    # Tăng applied có evidence rõ ràng -> tăng applied_count
    usage_mod.record_usage(mem, "UI-001", event="applied", evidence="docs/tasks/112-ai-project-learning-memory/progress.md")
    meta2, _ = common_mod.parse_markdown_frontmatter(lesson_path.read_text(encoding="utf-8"))
    assert meta2["usage"]["retrieved_count"] == 1
    assert meta2["usage"]["applied_count"] == 1
    assert meta2["usage"]["last_result"] == "applied"


def test_verify_evidence_detects_missing_ref(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    lesson_path = mem / "lessons" / "UI-001-avoid-duplicate-dash-page.md"
    lesson_path.write_text(
        _sample_active_lesson(verified_ref="tests/unit/test_missing_guard.py"),
        encoding="utf-8",
    )
    verify_mod = _load_script("verify_evidence")
    findings = verify_mod.verify_all_evidence(mem, repo_root=tmp_path)
    assert any(f.lesson_id == "UI-001" and f.needs_revalidation for f in findings)


def test_safe_transaction_rolls_back_on_validation_failure(tmp_path: Path) -> None:
    mem = _init_temp_memory(tmp_path)
    lesson_path = mem / "lessons" / "UI-001-avoid-duplicate-dash-page.md"
    original_content = _sample_active_lesson()
    lesson_path.write_text(original_content, encoding="utf-8")

    rebuild_mod = _load_script("rebuild_index")
    rebuild_mod.rebuild_all(mem, repo_root=tmp_path)

    common_mod = _load_script("_common")
    validate_mod = _load_script("validate_lessons")

    # Sửa lesson chèn secret bên trong SafeMemoryTransaction -> validator fail -> tự rollback
    with pytest.raises(RuntimeError):
        with common_mod.SafeMemoryTransaction(
            mem,
            target_files=[lesson_path],
            validator=lambda: validate_mod.validate_memory(mem, repo_root=tmp_path),
        ):
            lesson_path.write_text(
                original_content + "\nAPI_KEY = 'sk-1234567890abcdefghijklmnop'\n",
                encoding="utf-8",
            )

    # Nội dung gốc phải được khôi phục nguyên vẹn
    assert lesson_path.read_text(encoding="utf-8") == original_content


# ---------------------------------------------------------------------------
# Bước 3 & 4: Kho bài học thực tế của repository và tích hợp workflow
# ---------------------------------------------------------------------------


def test_live_repository_memory_and_workflow_integration() -> None:
    validate_mod = _load_script("validate_lessons")
    rebuild_mod = _load_script("rebuild_index")

    report = validate_mod.validate_memory(MEMORY_DIR, repo_root=REPO_ROOT)
    assert report.ok, f"Kho docs/ai-memory hiện tại không hợp lệ: {report.errors}"

    sync_res = rebuild_mod.rebuild_all(MEMORY_DIR, repo_root=REPO_ROOT, check_only=True)
    assert sync_res.ok, f"Index/by-source chưa đồng bộ: {sync_res.messages}"

    # Phải có lesson active UI-001 và ít nhất các candidate đối chiếu từ 5 lỗi mẫu
    assert any(MEMORY_DIR.glob("lessons/UI-001*.md")), "Thiếu active lesson UI-001"
    assert len(list((MEMORY_DIR / "candidates").glob("*.md"))) >= 4

    # Workflow integration checks
    agents_md = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "docs/ai-memory/README.md" in agents_md
    assert "/bai-hoc" in agents_md

    lam_task_md = (REPO_ROOT / ".agents" / "skills" / "lam-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "Applicable lessons" in lam_task_md

    dong_task_md = (REPO_ROOT / ".agents" / "skills" / "dong-task" / "SKILL.md").read_text(encoding="utf-8")
    assert "No new reusable lesson." in dong_task_md

    # Chạy CLI validate_lessons.py trực tiếp phải trả exit code 0
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "validate_lessons.py")],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
