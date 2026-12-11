# Checklist kiểm thử — 1001-ai-playbook-task-artifacts-project-docs-and-screenshots

Mục đích: Kiểm thử đầy đủ liên kết Hồ sơ Task (`task/plan/decisions/checklist`), Tài liệu Dự án (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`), Chụp & Hiển thị/Export Screenshot (Màn hình, Chức năng, Modal) và 100% action + scroll 2D trên `/ai-playbook`.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Ánh xạ `TASK_ARTIFACT` cho 27 `SCREEN_BLUEPRINT` | Quét `docs/tasks/*/{task,plan,decisions,checklist}.md`, mỗi màn hình có `related_tasks` đúng và không nhân bản nội dung vào `META_JSON` | ✅ |
| **TC-FN-02** | Tài liệu Dự án cụ thể (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`) | Lọc & chuyển qua lại theo đúng `project_code` trên UI và khi Export | ✅ |
| **TC-FN-03** | Script `uv run poe kb-screenshots` | Chụp được ảnh màn hình chính (`SCREEN`), tab/trạng thái chức năng (`FEATURE`) và modal/drawer (`MODAL`) kèm `manifest.json` hợp lệ | ✅ |
| **TC-FN-04** | Export `SYSTEM_BLUEPRINT` `.zip` + `kb-explorer.html` | Có `task-artifacts/<NN-slug>/*.md` (0 trùng lặp), `screenshots/<CODE>/*.png`, link chéo trong `screen-blueprints/<CODE>.md` và xem offline trên `kb-explorer.html` | ✅ |

---

## 2. Kiểm thử giao diện & Bảng kiểm kê 100% component có action trên `/ai-playbook`

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo (`rAF < 1500 ms`) | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Toolbar & Master | `#kb-view-mode`, `#kb-search`, lọc `TASK_ARTIFACT` / `SCREEN_BLUEPRINT` / `project_code`, `#kb-master-grid` | Chuyển lọc mượt, chọn dòng nạp đúng chi tiết, giữ scroll 2D `E2E-001` | ✅ |
| **TC-UI-02** | Detail Tab 1 — Hồ sơ Task | Dropdown chọn task liên quan + 4 tab (`task.md` / `plan.md` / `decisions.md` / `checklist.md`) + nút mở sang mục `TASK_ARTIFACT` | Nạp lười đúng nội dung 4 file của task, chuyển qua lại không treo | ✅ |
| **TC-UI-03** | Detail Tab 1 — Tài liệu Dự án | Các nút/chip chuyển nhanh sang `PRD`, `DESIGN_SYSTEM`, `Prompt` của dự án đang xem | Nhảy đúng tới tài liệu dự án tương ứng trên màn hình | ✅ |
| **TC-UI-04** | Detail Tab 1 — Screenshot Gallery | Lọc loại ảnh (`Tất cả` / `Màn hình` / `Chức năng` / `Modal`), bấm ảnh mở **Lightbox Modal**, nút Đóng/Next/Prev | Tải ảnh qua `/download/kb-screenshot/...` thành công, Lightbox hiển thị rõ ở Light/Dark | ✅ |
| **TC-UI-05** | Modal Đóng gói | Switch `Kèm Hồ sơ Task` & `Kèm Ảnh chụp Screenshot`, tải `.zip` | Link download truyền đủ query param, `.zip` chứa đúng `task-artifacts/` & `screenshots/` | ✅ |
| **TC-UI-06** | Toàn bộ action hiện hữu | Tab Prompt Đa-Stack, Tab 5 AI Preview, Modal CRUD/Promote/Delete/Import/Export | Hoạt động đầy đủ 100% không hồi quy, scroll 2D đạt chuẩn `E2E-001` ở `1440×900` & `1366×768` | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` | 0 lỗi `mypy`, 0 lỗi `ruff` | ✅ |
| **TC-REG-02** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Drift = 0, memory V2 hợp lệ | ✅ |
| **TC-REG-03** | Unit tests KB + `tests/e2e/test_ai_playbook_e2e.py` | 100% pass | ✅ |
| **TC-REG-04** | Audit `ponytail-review` | `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.` | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | 6/6 bài kiểm tra đạt (0 vi phạm) | ✅ |
| **TC-SEC-02** | Route `/download/kb-screenshot/...` | Kiểm quyền `@login_required` + `ai_playbook`, chặn path traversal (`..`, ký tự lạ) trả 400/403/404 | ✅ |
| **TC-SEC-03** | Khử bí mật & XSS | Không lộ secret trong `task-artifacts/` hay `kb-bundle.json`, không `innerHTML` thô | ✅ |
