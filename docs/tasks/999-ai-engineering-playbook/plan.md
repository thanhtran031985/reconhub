# Kế hoạch triển khai — 999-ai-engineering-playbook

## 1. Tra cứu bài học (`docs/ai-memory/`) & Kiểm soát đầu vào
- **Applicable lessons**: `DB-002` (Oracle/SQLite migration không dùng `res.lastrowid`, `chunked_ints`), `SEC-001` (RBAC server-side, `expected_row_version`, Audit Log), `UI-001`, `UI-007`, `UI-008`, `UI-009` (Tabulator cho danh sách Master), `UI-010` (cuộn nội bộ độc lập), `UI-011` (CRUD bền vững qua F5), `UI-013` (Progress/Spinner khi đồng bộ & đóng gói zip), `UI-014` (không dựng Alert thừa, gom nút cùng 1 hàng với `|`), `UI-015`, `CAND-UI-004` (không hậu tố `-body` trong Modal), `CAND-UI-005` (không trộn Input tĩnh–động).
- **Alembic Head**: nối tiếp trực tiếp sau `0038_approval_sla_delegation` bằng migration `0039_ai_engineering_playbook.py`.

## 2. Phân rã song song (`/teamwork`)
- **Wave 1 (3 worker chạy song song, 0 file trùng)**:
  - **Worker 1 (Bước 1)**: Schema 3 bảng `RECON_KB_PROJECT`, `RECON_KB_ITEM`, `RECON_KB_ITEM_REVISION`, migration `0039_ai_engineering_playbook.py`, DTOs `app/schemas/ai_playbook.py`, `ErrorCode.KB_*`, menu `ai_playbook`, `schema_inspector.py`, tái sinh `schema-manifest.json` & `schema-history.json`.
  - **Worker 2 (Bước 2)**: Pure engine `app/engine/kb_introspector.py` (quét AST pages/menus/rules/skills/lessons + phát hiện Screen Drift) & `app/engine/kb_seed_catalog.py` (8 trụ cột Khung Chuẩn + 25 Hồ sơ Màn hình bao phủ 100% các trang nghiệp vụ của ReconHub).
  - **Worker 3 (Bước 3)**: Pure engine `app/engine/kb_prompt_compiler.py` (registry Stack Profiles đa công nghệ + tự ghép Cảnh báo lỗi nghiệp vụ/kỹ thuật) & `app/engine/kb_cross_ai_exporter.py` (xuất đồng bộ 5 chuẩn AI + `kb-bundle.json` + `kb-explorer.html` offline chống XSS + đóng gói `.zip`).
- **Wave 2 (Bước 4)**: `app/repo/ai_playbook_repo.py`, `app/services/ai_playbook.py`, Flask download routes (`/download/ai-playbook-kit`, `/download/ai-playbook-bundle`), cập nhật `.agents/skills/dong-task/SKILL.md`.
- **Wave 3 (Bước 5)**: `app/ui/pages/ai_playbook.py`, `app/ui/assets/ai_playbook.js` (Tabulator + Copy Prompt 0 `.innerHTML`), CSS `.kb-*` 100% design tokens.
- **Wave 4 (Bước 6)**: `tests/e2e/test_ai_playbook_e2e.py` (full-action 100%, giải nén kiểm tra thật file `.zip`, Light/Dark, 1440×900 & 1366×768) + `ponytail-review` đạt `Verdict: Ship.`.
