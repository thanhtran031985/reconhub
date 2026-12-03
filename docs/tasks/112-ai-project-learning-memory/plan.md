# Implementation Plan — 112-ai-project-learning-memory

## Bước 1 — Cấu trúc `docs/ai-memory/`, templates và skill `/bai-hoc`
- File tạo/sửa:
  - `.gitignore`: thêm `docs/ai-memory/.backups/`.
  - `docs/ai-memory/README.md`: index ngắn gọn ≤ 200 dòng với cặp marker `<!-- LESSON_INDEX_START -->` / `<!-- LESSON_INDEX_END -->`, `<!-- CANDIDATE_INDEX_START -->` / `<!-- CANDIDATE_INDEX_END -->`, `<!-- ARCHIVE_INDEX_START -->` / `<!-- ARCHIVE_INDEX_END -->`.
  - `docs/ai-memory/{lessons,incidents/2026,candidates,by-source,reports,archive}/.gitkeep`.
  - `.agents/skills/bai-hoc/SKILL.md`: định nghĩa 3 workflow chính (`tra-cuu`, `ghi`, `bao-tri`) và 4 thao tác deterministic (`kiem-tra`, `lap-chi-muc`, `rut-gon`, `hop-nhat`), safe update protocol, chống trùng, promotion gate, secret redaction.
  - `.agents/skills/bai-hoc/references/`: `lesson-template.md`, `incident-template.md`, `candidate-template.md`, `lifecycle-policy.md`, `maintenance-checklist.md`.
- Test viết trước: `tests/unit/test_ai_memory.py` (nhóm test cấu trúc & references).
- Kiểm tra: `uv run pytest tests/unit/test_ai_memory.py -k structure -v`.
- Rủi ro: Không tạo trùng skill ở `.github/skills` hay `.claude/skills`; chỉ đặt đúng chuẩn `.agents/skills/bai-hoc/`.

## Bước 2 — Bộ 6 script deterministic, safe rollback & CI integration
- File tạo/sửa:
  - `.agents/skills/bai-hoc/scripts/_common.py`: parser YAML frontmatter, chuẩn hóa token, quét secret, backup & rollback an toàn trong allowed paths (`docs/ai-memory/**`).
  - `.agents/skills/bai-hoc/scripts/validate_lessons.py`: kiểm tra schema V2, ID duy nhất, tên file khớp ID, status/severity hợp lệ, link nội bộ, evidence của active lesson, target của superseded, placeholder chưa hoàn tất, secret scan, độ dài `README.md` (≤ 200 dòng) và độ khớp index. Exit code ≠ 0 khi lỗi.
  - `.agents/skills/bai-hoc/scripts/rebuild_index.py`: sinh bảng trong `README.md` giữa marker và tái tạo `docs/ai-memory/by-source/` từ `scope.paths` & `scope.symbols` (hỗ trợ `--check` và safe rollback).
  - `.agents/skills/bai-hoc/scripts/search_lessons.py`: lọc deterministic theo `--query`, `--path`, `--tech`, `--error`, `--category`, `--status`, tự chuyển hướng `superseded` và bỏ qua `archived` mặc định.
  - `.agents/skills/bai-hoc/scripts/detect_duplicates.py`: tính `duplicate_score` theo đúng trọng số V2 (`0.30 / 0.25 / 0.20 / 0.15 / 0.10`), phân loại `>= 0.80`, `0.60–0.79`, `< 0.60`.
  - `.agents/skills/bai-hoc/scripts/verify_evidence.py`: kiểm tra file/test/commit và `git diff` trên `validity.revalidate_when` sau `last_verified_commit` để báo `needs-revalidation` hoặc `stale`.
  - `.agents/skills/bai-hoc/scripts/update_usage.py`: cập nhật nguyên tử `retrieved_count`, `applied_count` (yêu cầu `--evidence`), `prevented_issue_count`, `failed_application_count`.
  - `pyproject.toml` & `.github/workflows/ci.yml`: thêm `memory-check`, `memory-reindex` và gắn `uv run poe memory-check` vào CI.
- Test viết trước: `tests/unit/test_ai_memory.py` cho cả 6 script và safe rollback.
- Kiểm tra: `uv run pytest tests/unit/test_ai_memory.py -v`.

## Bước 3 — Khởi tạo incident, candidate, lesson `UI-001` và automated guard
- File tạo/sửa:
  - `tests/unit/test_page_registry_guard.py`: AST check đảm bảo không file nào trong `app/ui/pages/*.py` import từ `app.ui.pages.*` hoặc `pages.*`, và không có 2 file page đăng ký trùng `path`.
  - `docs/ai-memory/incidents/2026/INC-20261202-001-dash-duplicate-page-registration.md`.
  - `docs/ai-memory/lessons/UI-001-avoid-duplicate-dash-page-registration.md` (`status: active`, đối chiếu `app/ui/pages/queue_health.py`, `app/ui/components/lov_helpers.py`, `tests/unit/test_page_registry_guard.py`).
  - `docs/ai-memory/candidates/`: `CAND-UI-002-dash-match-output-mode.md`, `CAND-UI-003-multiselect-discrete-vs-range.md`, `CAND-CSS-001-overflow-x-vertical-scrollbar.md`, `CAND-DB-001-dev-database-migration-head.md`.
  - Sinh `docs/ai-memory/by-source/**`, cập nhật `docs/ai-memory/README.md` và xuất báo cáo kiểm tra `docs/ai-memory/reports/initial-maintenance-report.md`.
- Test viết trước: `tests/unit/test_page_registry_guard.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_registry_guard.py -v` và `uv run poe memory-check`.

## Bước 4 — Tích hợp workflow & nghiệm thu đóng task
- File tạo/sửa:
  - `AGENTS.md`: thêm section ngắn `## Project learning memory`.
  - `.agents/skills/lam-task/SKILL.md`: thêm bước tra cứu `/bai-hoc tra-cuu` và ghi `Applicable lessons` / `Pre-implementation checks` / `Planned regression guards` trong plan.
  - `.agents/skills/dong-task/SKILL.md`: thêm checklist 12 mục rà soát bài học và 5 kết luận chuẩn khi đóng task.
  - `.agents/rules/ui-dash.md` & `.agents/rules/database.md`: bổ sung dòng quy tắc ngắn liên kết `UI-001` / `CAND-DB-001`.
- Kiểm tra: `uv run poe memory-check`, `uv run poe lint`, `uv run poe typecheck`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`.
