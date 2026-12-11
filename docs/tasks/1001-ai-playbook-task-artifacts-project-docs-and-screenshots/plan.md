# Implementation Plan — 1001-ai-playbook-task-artifacts-project-docs-and-screenshots

## 1. Đối chiếu Benchmark 2 chiều & Tái sử dụng
- **Nội bộ codebase**:
  - Tái sử dụng `kb_introspector.sanitize_kb_text`, `scan_living_docs` và `kb_cross_ai_exporter.sanitize_blueprint_text`, `find_secret_violations` để khử secret đồng nhất trên mọi file `task.md / plan.md / decisions.md / checklist.md`.
  - Tái sử dụng pattern route Flask kiểm quyền `@_require_kb_ctx()` + `send_file` trong `app/routes/kb_routes.py` kèm helper `safe_resolve_under_dir` chống path traversal.
  - Tái sử dụng `live_server` fixture trong `tests/e2e/conftest.py` cho script Playwright `scripts/capture_kb_screenshots.py`.
- **Chuẩn ngành đã đối chiếu**: Storybook Docs + Chromatic (tách PNG khỏi JSON metadata), Backstage TechDocs (chuẩn hóa `TASK_ARTIFACT` + liên kết N-N thay vì nhồi nội dung), Docusaurus Offline Bundle (`../screenshots/`, `../task-artifacts/`).
- **Bài học áp dụng**: `E2E-001` (kiểm chứng scroll 2D thực tế), `UI-010` (`minmax(0, 1fr)`), `UI-012` (không nhồi dữ liệu lớn vào `dcc.Store`), `SEC-001` (RBAC server-side + path traversal guard).

## 2. Kiểm soát `ponytail-review`
- **Không phình `META_JSON` / `list_kb_overview`**: `SCREEN_BLUEPRINT` chỉ lưu `related_tasks: list[str]` và `screenshots: list[dict]` (metadata nhẹ, không base64); nội dung `TASK_ARTIFACT` được lazy-load khi người dùng chọn màn hình/task/tab.
- **Không trùng lặp export**: `task-artifacts/<NN-slug>/{task,plan,decisions,checklist}.md` và `screenshots/<CODE>/*.png` được ghi 1 lần duy nhất vào `.zip`; `screen-blueprints/<CODE>.md` chỉ chèn liên kết tương đối.
- **Tái sử dụng helper**: tách `safe_resolve_under_dir` và registry màn hình/modal cho `capture_kb_screenshots.py`, tránh lặp code login/capture.

## 3. Kế hoạch 5 bước triển khai
1. **Bước 1 (Schema & DTO)**: thêm `TASK_ARTIFACT` vào `KB_CATEGORIES` / `KB_CATEGORY_LABELS`, thêm `include_task_artifacts` & `include_screenshots` trên `KbBundleExportOptionsDTO` (`app/schemas/ai_playbook.py`).
2. **Bước 2 (Introspector & Seed Catalog)**: thêm `scan_task_artifacts` + `scan_screen_screenshots_manifest` trong `kb_introspector.py`, liên kết `related_tasks`, `screenshots`, `project_code` docs (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`) trong `kb_seed_catalog.py`.
3. **Bước 3 (Exporter, Compiler, Service & Routes)**: xuất `task-artifacts/`, `screenshots/` (binary PNG), liên kết chéo & xem offline trên `kb-explorer.html`, lazy API lấy task artifacts & project docs trong `services/ai_playbook.py`, route `/download/kb-screenshot/<screen_code>/<filename>` trong `kb_routes.py`.
4. **Bước 4 (Script Screenshot & UI `/ai-playbook`)**: tạo `scripts/capture_kb_screenshots.py` + `poe kb-screenshots`, bổ sung UI Tab 1 (Hồ sơ Task 4 tab `task/plan/decisions/checklist`, nút chuyển nhanh `PRD/Design/Prompt` dự án, Gallery + Lightbox Screenshot, switch Modal Export).
5. **Bước 5 (Capture + E2E + Gates)**: chạy `uv run poe kb-screenshots`, `Đồng bộ Repo`, mở rộng `tests/e2e/test_ai_playbook_e2e.py`, chạy full checks + `ponytail-review` (`Verdict: Ship.`).
