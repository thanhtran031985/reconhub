# 112-ai-project-learning-memory — Hệ thống Project Learning Memory V2 & Skill `/bai-hoc`

- Mã: `TASK_112_AI_PROJECT_LEARNING_MEMORY`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-02 - Giai đoạn: GĐ3 (Hạ tầng AI Engineering & Chất lượng) - Phụ thuộc: 00 - Nhánh git: feat/112-ai-project-learning-memory Xây dựng cơ chế **Project Learning Memory V2** (Git-native, file-backed, source-linked, evidence-based, human-governed) ngay trong repository để AI agent tra cứu bài học kỹ thuật trước khi làm task, ghi nhận sự cố/ứng viên/bài học không trùng lặp với bằng chứng kiểm chứng được, chuyển bài học quan trọng th

# 112-ai-project-learning-memory — Hệ thống Project Learning Memory V2 & Skill `/bai-hoc`

- Ngày tạo: 2026-12-02
- Giai đoạn: GĐ3 (Hạ tầng AI Engineering & Chất lượng)
- Phụ thuộc: 00
- Nhánh git: feat/112-ai-project-learning-memory

## Mục tiêu
Xây dựng cơ chế **Project Learning Memory V2** (Git-native, file-backed, source-linked, evidence-based, human-governed) ngay trong repository để AI agent tra cứu bài học kỹ thuật trước khi làm task, ghi nhận sự cố/ứng viên/bài học không trùng lặp với bằng chứng kiểm chứng được, chuyển bài học quan trọng thành automated regression guard, và duy trì kho tri thức gọn nhẹ, không rò rỉ dữ liệu nhạy cảm.

## Phạm vi
- Tạo kho tri thức `docs/ai-memory/` gồm `README.md` (index ≤ 200 dòng cho progressive loading), `lessons/`, `incidents/YYYY/`, `candidates/`, `by-source/` (tự sinh theo file/symbol), `reports/`, `archive/`, `.backups/` (gitignore).
- Tạo skill `/bai-hoc` tại `.agents/skills/bai-hoc/` với 3 chế độ chính (`tra-cuu`, `ghi`, `bao-tri`) và 4 thao tác deterministic (`kiem-tra`, `lap-chi-muc`, `rut-gon`, `hop-nhat`), kèm bộ `references/` (`lesson-template.md`, `incident-template.md`, `candidate-template.md`, `lifecycle-policy.md`, `maintenance-checklist.md`) và cơ chế safe update (backup/rollback khi validator fail).
- Viết 6 script Python deterministic trong `.agents/skills/bai-hoc/scripts/`: `search_lessons.py`, `validate_lessons.py`, `rebuild_index.py`, `detect_duplicates.py`, `verify_evidence.py`, `update_usage.py` (kèm helper dùng chung `_common.py`).
- Khởi tạo dữ liệu đối chiếu thực tế với repository cho 5 lỗi mẫu: ghi nhận `INC-20261202-001` + durable lesson `UI-001` (trùng đăng ký Dash page do import chéo, có bằng chứng thật trong repo) kèm automated guard `tests/unit/test_page_registry_guard.py`; giữ 4 lỗi mẫu chưa có incident lịch sử ở `candidates/`.
- Tích hợp vào workflow: `AGENTS.md`, `.agents/skills/lam-task/SKILL.md`, `.agents/skills/dong-task/SKILL.md`, `.agents/rules/ui-dash.md`, `.agents/rules/database.md`, `pyproject.toml` (`memory-check`, `memory-reindex`) và `.github/workflows/ci.yml`.

## Ngoài phạm vi
- Không tạo vector database, embedding service hay hạ tầng ngoài repository.
- Không chạy background worker tự động distill transcript.
- Không refactor code nghiệp vụ không liên quan của ứng dụng.

## Thiết kế
- Không có giao diện người dùng (hạ tầng tài liệu, skill và kiểm tra tự động cho AI agent & CI).

## Spec liên quan
- `AI_PROJECT_LEARNING_MEMORY_PROMPT_V2.md`
- `AGENTS.md`

## Quyết định kiến trúc
- Metadata V2 bắt buộc cho durable lesson: `scope` (`paths`, `symbols`, `excluded_paths`), `provenance`, `evidence`, `validity` (commit-aware + `revalidate_when`), `usage` (tách `retrieved_count` và `applied_count`), `automation`, `lifecycle`.
- Chống trùng bằng công thức deterministic `duplicate_score` (0.30 error signature + 0.25 root cause + 0.20 scope + 0.15 technology + 0.10 prevention) dùng Jaccard/token overlap, không cần embedding.
- Cập nhật an toàn: snapshot/backup vào `docs/ai-memory/.backups/` trước khi ghi và tự rollback khi `validate_lessons.py` báo lỗi hoặc phát hiện secret / vượt scope.
- Giữ quy tắc theo vùng ngắn gọn ngay trong `.agents/rules/ui-dash.md` và `.agents/rules/database.md` hiện hữu (kèm tham chiếu ID bài học) thay vì nhân bản file rule cùng glob.

## Các bước
### Bước 1 — Cấu trúc `docs/ai-memory/`, templates và skill `/bai-hoc`
- Làm: Tạo cây thư mục `docs/ai-memory/`, `docs/ai-memory/README.md` có cặp marker index, `.gitignore` cho `.backups/`, `.agents/skills/bai-hoc/SKILL.md` và 5 file trong `.agents/skills/bai-hoc/references/`.
- Test viết trước: Kiểm tra cấu trúc thư mục và tài liệu skill trong `tests/unit/test_ai_memory.py`.
- Kiểm tra: `uv run pytest tests/unit/test_ai_memory.py -k structure -v` → pass.

### Bước 2 — Bộ 6 script deterministic, safe rollback & CI integration
- Làm: Viết `_common.py`, `validate_lessons.py`, `rebuild_index.py`, `search_lessons.py`, `detect_duplicates.py`, `verify_evidence.py`, `update_usage.py`; thêm poe tasks `memory-check`, `memory-reindex` vào `pyproject.toml` và bước kiểm tra vào `.github/workflows/ci.yml`.
- Test viết trước: `tests/unit/test_ai_memory.py` (validate YAML/status/evidence/secret/placeholder, duplicate scoring 3 ngưỡng, rebuild README + `by-source/`, verify evidence & source change, atomic usage telemetry, backup/rollback khi fail).
- Kiểm tra: `uv run pytest tests/unit/test_ai_memory.py -v` → pass.

### Bước 3 — Khởi tạo incident, candidate, lesson `UI-001` và automated guard
- Làm: Tạo `tests/unit/test_page_registry_guard.py` (chặn import chéo giữa các file `app/ui/pages/*.py` và trùng path đăng ký); tạo `INC-20261202-001`, lesson `UI-001`, và 4 candidate (`CAND-UI-002`, `CAND-UI-003`, `CAND-CSS-001`, `CAND-DB-001`); chạy `memory-reindex` và `memory-check`, lưu báo cáo đầu tiên vào `docs/ai-memory/reports/`.
- Test viết trước: `tests/unit/test_page_registry_guard.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_registry_guard.py -v` và `uv run poe memory-check` → pass.

### Bước 4 — Tích hợp workflow (`AGENTS.md`, `/lam-task`, `/dong-task`, rules) & nghiệm thu
- Làm: Cập nhật `AGENTS.md`, `.agents/skills/lam-task/SKILL.md`, `.agents/skills/dong-task/SKILL.md`, `.agents/rules/ui-dash.md`, `.agents/rules/database.md`; chạy toàn bộ bộ kiểm tra đóng task.
- Test viết trước: Test kiểm tra sự hiện diện của tích hợp workflow trong `tests/unit/test_ai_memory.py`.
- Kiểm tra: `uv run poe memory-check`, `uv run poe lint`, `uv run poe typecheck`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine` → tất cả xanh.

## Chấp nhận khi
- [x] Có `docs/ai-memory/README.md` (≤ 200 dòng) cùng đầy đủ `lessons/`, `incidents/`, `candidates/`, `by-source/`, `reports/`, `archive/`.
- [x] Skill `/bai-hoc` hỗ trợ đầy đủ `tra-cuu`, `ghi`, `bao-tri` (`kiem-tra`, `lap-chi-muc`, `rut-gon`, `hop-nhat`), có chống trùng `duplicate_score`, promotion gate, secret check và safe rollback.
- [x] `AGENTS.md`, `/lam-task`, `/dong-task` và `.agents/rules/` tích hợp đúng quy trình tra cứu trước code & rà soát bài học khi đóng task.
- [x] Lesson active `UI-001` có đầy đủ provenance, commit-aware validity, evidence thật và automated regression guard (`tests/unit/test_page_registry_guard.py`); 4 lỗi mẫu thiếu bằng chứng lịch sử được giữ ở `candidates/`.
- [x] `uv run poe memory-check`, `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine` xanh.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- Không có.
