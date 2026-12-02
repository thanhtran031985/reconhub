# Tiến độ — 112-ai-project-learning-memory

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Cấu trúc `docs/ai-memory/`, templates và skill `/bai-hoc` | ✅ | 2026-12-02 |  |
| 2 | Bộ 6 script deterministic, safe rollback & CI integration | ✅ | 2026-12-02 |  |
| 3 | Khởi tạo incident, candidate, lesson `UI-001` và automated guard | ✅ | 2026-12-02 |  |
| 4 | Tích hợp workflow (`AGENTS.md`, `/lam-task`, `/dong-task`, rules) & nghiệm thu | ✅ | 2026-12-02 |  |

## Nhật ký
- 2026-12-02: Khởi tạo task `112-ai-project-learning-memory` trên nhánh `feat/112-ai-project-learning-memory` theo đặc tả `AI_PROJECT_LEARNING_MEMORY_PROMPT_V2.md`.
- 2026-12-02: Bước 1 ✅ — tạo `docs/ai-memory/` (`README.md` ≤ 200 dòng, `lessons/`, `incidents/2026/`, `candidates/`, `by-source/`, `reports/`, `archive/`), `.gitignore` cho `docs/ai-memory/.backups/`, `.agents/skills/bai-hoc/SKILL.md` và 5 file trong `references/`.
- 2026-12-02: Bước 2 ✅ — viết `_common.py`, `validate_lessons.py`, `rebuild_index.py`, `search_lessons.py`, `detect_duplicates.py`, `verify_evidence.py`, `update_usage.py`; thêm poe tasks `memory-check`, `memory-reindex`, mở rộng `lint`/`typecheck`/`format` trong `pyproject.toml` và gắn `memory-check` vào `.github/workflows/ci.yml`.
- 2026-12-02: Bước 3 ✅ — tạo automated AST guard `tests/unit/test_page_registry_guard.py`, ghi nhận `INC-20261202-001` + durable lesson `UI-001` (`active`), 4 ứng viên `candidates/` (`CAND-UI-002`, `CAND-UI-003`, `CAND-CSS-001`, `CAND-DB-001`), sinh `by-source/app/ui/pages.md` và xuất báo cáo `reports/2026-12-02-initial-maintenance.md`.
- 2026-12-02: Bước 4 ✅ — tích hợp workflow vào `AGENTS.md`, `.agents/skills/lam-task/SKILL.md`, `.agents/skills/dong-task/SKILL.md`, `.agents/rules/ui-dash.md`, `.agents/rules/database.md`. Kiểm tra `lint` (0 lỗi), `typecheck` (0 lỗi / 207 file), `memory-check` (OK), `security-check` (6/6 PASS), `schema-introspect --check` (OK) và bộ unit test liên quan (`11/11 passed`). Kết luận đóng task: `New lesson created: UI-001.` & `Incident recorded: INC-20261202-001.`.
