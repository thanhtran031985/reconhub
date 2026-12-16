# 1001-ai-playbook-task-artifacts-project-docs-and-screenshots — Liên kết Hồ sơ Task (`task/plan/decisions/checklist`), Tài liệu Dự án & Chụp Screenshot Màn hình/Chức năng/Modal

- Mã: `TASK_1001_AI_PLAYBOOK_TASK_ARTIFACTS_PROJECT_DOCS_AND_SCREENSHOTS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-11 - Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Chuyển đổi Đa-AI / Đa-Stack - Phụ thuộc: 31, 112, 118, 999, 1000 - Nhánh git: `feat/1001-ai-playbook-task-artifacts-project-docs-and-screenshots` Mở rộng kho tri thức `/ai-playbook` thành hệ thống hồ sơ hoàn chỉnh có thể **xem, chuyển qua lại trực tiếp trên UI** và **đóng gói đầy đủ sang dự án/AI khác** ở cả 3 lớp:

# 1001-ai-playbook-task-artifacts-project-docs-and-screenshots — Liên kết Hồ sơ Task (`task/plan/decisions/checklist`), Tài liệu Dự án & Chụp Screenshot Màn hình/Chức năng/Modal

- Ngày tạo: 2026-12-11
- Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Chuyển đổi Đa-AI / Đa-Stack
- Phụ thuộc: 31, 112, 118, 999, 1000
- Nhánh git: `feat/1001-ai-playbook-task-artifacts-project-docs-and-screenshots`

## Mục tiêu
Mở rộng kho tri thức `/ai-playbook` thành hệ thống hồ sơ hoàn chỉnh có thể **xem, chuyển qua lại trực tiếp trên UI** và **đóng gói đầy đủ sang dự án/AI khác** ở cả 3 lớp:

1. **Tầng Màn hình ↔ Hồ sơ Task liên quan (`task.md`, `plan.md`, `decisions.md`, `checklist.md`)**:
   - Tự động ánh xạ 27 `SCREEN_BLUEPRINT` với các thư mục task tương ứng trong `docs/tasks/NN-slug/` (dựa trên route, file màn hình, từ khóa nghiệp vụ và metadata khai báo).
   - Nạp chuẩn hóa bộ `task.md`, `plan.md`, `decisions.md`, `checklist.md` của các task liên quan thành mục tri thức `TASK_ARTIFACT` (gắn `project_code`), còn `SCREEN_BLUEPRINT.meta["related_tasks"]` chỉ lưu danh sách mã task nhẹ (không nhân bản text vào `META_JSON`).
   - Khi **View** trên `/ai-playbook` & `kb-explorer.html`: trong chi tiết màn hình có khu vực **Hồ sơ Task liên quan**, cho phép chọn từng task và chuyển nhanh 4 tab (`task.md` | `plan.md` | `decisions.md` | `checklist.md`) hoặc bấm mở sang mục `TASK_ARTIFACT` đầy đủ.
   - Khi **Export (`SYSTEM_BLUEPRINT`)**: xuất gọn vào `task-artifacts/<NN-slug>/{task,plan,decisions,checklist}.md` (mỗi task 1 bản duy nhất, không trùng lặp), chèn link Markdown tương đối từ `screen-blueprints/<CODE>.md` để AI/người đọc di chuyển trực tiếp giữa hồ sơ màn hình và lịch sử task.

2. **Tài liệu theo Dự án cụ thể (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`)**:
   - Chuẩn hóa phân nhóm tài liệu cấp Dự án (`project_code` cụ thể như `RECONHUB` hoặc dự án import mới), bao gồm `PRD`, `DESIGN_SYSTEM`, `Specs` và `PROMPT_TEMPLATE` đặc thù dự án.
   - Cho phép chuyển qua lại trực tiếp ngay từ chi tiết màn hình sang `PRD` / `DESIGN_SYSTEM` / `Specs` / `Prompt` của đúng dự án đó trên UI, `kb-explorer.html`, và đóng gói đúng theo dự án được chọn khi Export.

3. **Chụp & Quản lý Screenshot (Màn hình chính, Chức năng / Tab trạng thái, Modal / Drawer)**:
   - Bổ sung lệnh Playwright `uv run poe kb-screenshots` (`scripts/capture_kb_screenshots.py`) chạy headless trên Dash test server để chụp ảnh màn hình thực tế cho các màn hình hệ thống, các tab/trạng thái chức năng chính và các modal/drawer quan trọng vào `docs/ai-playbook/screenshots/<SCREEN_CODE>/*.png` kèm `manifest.json`.
   - `SCREEN_BLUEPRINT.meta["screenshots"]` chỉ lưu metadata nhẹ (`id`, `title`, `kind`: `SCREEN` | `FEATURE` | `MODAL`, `rel_path`, `viewport`, `captured_at`).
   - Trên UI `/ai-playbook`: hiển thị **Gallery + Lightbox Modal** ngay trong Tab 1 (phục vụ ảnh qua route Flask có kiểm quyền `@login_required` + `@requires_menu("ai_playbook")` + chặn path traversal), cho phép xem phóng to từng ảnh màn hình/chức năng/modal và xem trạng thái chưa có ảnh nếu chưa chạy capture.
   - Khi **Export (`SYSTEM_BLUEPRINT`)**: đóng gói file `.png` vào `screenshots/<SCREEN_CODE>/*.png` trong `.zip`, chèn thẻ ảnh Markdown tương đối trong `screen-blueprints/<CODE>.md` và hiển thị ảnh lazy-load offline ngay trong `kb-explorer.html`.

## Phạm vi
- `app/schemas/ai_playbook.py`: bổ sung `TASK_ARTIFACT` vào `KB_CATEGORIES` / `KB_CATEGORY_LABELS`, DTO metadata cho `related_tasks` & `screenshots`, tùy chọn `include_task_artifacts` & `include_screenshots` trên `KbBundleExportOptionsDTO`.
- `app/engine/kb_introspector.py` & `app/engine/kb_seed_catalog.py`: quét `docs/tasks/*/{task,plan,decisions,checklist}.md`, ánh xạ `related_tasks` cho 27 `SCREEN_BLUEPRINT`, nạp `manifest.json` từ `docs/ai-playbook/screenshots/`, tách nhóm Tài liệu Dự án (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`) theo `project_code`.
- `app/engine/kb_prompt_compiler.py` & `app/engine/kb_cross_ai_exporter.py`: thêm liên kết `task-artifacts/`, tài liệu dự án, và `screenshots/` vào `screen-blueprints/<CODE>.md`, gói `.zip`, và `kb-explorer.html` (chuyển tab `task/plan/decisions/checklist`, chuyển nhanh sang `PRD/Design/Prompt`, xem Gallery screenshot offline).
- `app/services/ai_playbook.py` & `app/routes/kb_routes.py`: API lấy nội dung `TASK_ARTIFACT` lazy theo màn hình, route `/download/kb-screenshot/<screen_code>/<filename>` an toàn (chống path traversal, đúng RBAC), truyền tùy chọn export mới và đóng gói file PNG nhị phân vào `.zip`.
- `scripts/capture_kb_screenshots.py` & `pyproject.toml`: thêm `uv run poe kb-screenshots` chụp deterministic màn hình chính, chức năng và modal vào `docs/ai-playbook/screenshots/`.
- `app/ui/pages/ai_playbook.py` & `app/ui/assets/custom.css`: UI chuyển nhanh sang Task Artifacts (`task/plan/decisions/checklist`), chip chuyển sang Tài liệu Dự án, Gallery + Lightbox Screenshot (Sáng/Tối, 4 trạng thái).
- `tests/unit/test_*.py` & `tests/e2e/test_ai_playbook_e2e.py`: unit tests + E2E Playwright kiểm chứng full actions và 2D scroll (`E2E-001`).

## Ngoài phạm vi
- Không thay đổi cấu trúc bảng CSDL (`RECON_KB_*` giữ nguyên schema migration `0039`).
- Không lưu chuỗi ảnh base64 vào `RECON_KB_ITEM.META_JSON` hay `kb-bundle.json`.

## Thiết kế
- `designs/tokens.json`, `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`.

## Spec liên quan
- `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00_overview.md` .. `docs/specs/11_menu_permission_tables.md`, `docs/tasks/README.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/routes/kb_routes.py` & `app/routes/` (`send_file` với kiểm quyền RBAC, header `Cache-Control: no-store`, làm sạch tên file): dùng lại pattern bảo mật cho route phục vụ ảnh screenshot.
  - `app/engine/kb_introspector.py` (`scan_living_docs`, `scan_ai_memory_lessons`): cùng mô hình quét tĩnh repo deterministic với `sanitize_kb_text` để quét `docs/tasks/` và `manifest.json` ảnh.
  - `tests/e2e/` (`live_server` fixture): tái sử dụng cách khởi động Dash server + đăng nhập admin cho script `capture_kb_screenshots.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Storybook Docs + Chromatic Visual Snapshots** | Tách file ảnh PNG khỏi JSON metadata; mỗi màn hình có gallery chụp riêng trạng thái chính, tab chức năng và modal kèm Lightbox. | Phụ thuộc dịch vụ cloud Chromatic để lưu/so sánh ảnh. | Lưu PNG cục bộ trong `docs/ai-playbook/screenshots/<CODE>/` + `manifest.json` nhẹ; UI dùng Gallery + Lightbox modal, `.zip` đóng gói file nhị phân tách rời khỏi JSON. |
| **Spotify Backstage TechDocs + Task/ADR Linking** | Chuẩn hóa thực thể tài liệu (`TASK_ARTIFACT`, `PRD`, `DESIGN_SYSTEM`, `PROMPT`) theo `project_code` và liên kết N-N thay vì copy nội dung vào từng trang. | Cần bước lập chỉ mục ánh xạ ban đầu giữa màn hình và task. | Lưu `TASK_ARTIFACT` riêng theo task, `SCREEN_BLUEPRINT` chỉ giữ `related_tasks` nhẹ; UI lazy-load 4 tab `task/plan/decisions/checklist` khi người dùng bấm chọn. |
| **Figma / Docusaurus Offline Spec Bundle** | Cho phép nhảy qua lại giữa Spec màn hình, ảnh chụp UI và PRD/Design System ngay cả khi mở offline từ gói tải về. | Khó đồng bộ tự động nếu đường dẫn ảnh bị hardcode tuyệt đối. | Dùng đường dẫn tương đối chuẩn (`../task-artifacts/...`, `../screenshots/...`) trong Markdown và `screenshots/...` trong `kb-explorer.html` offline. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - Bộ quét `scan_task_artifacts(repo_root, blueprint_specs)` tự động ánh xạ task theo `route`, `page_files` và tên màn hình — khi dự án thêm task hoặc màn hình mới chỉ cần `Đồng bộ Repo`, không sửa tay bảng mapping cứng (chỉ giữ danh sách bổ sung tùy chọn trong metadata nếu tên task không trùng trực tiếp).
    - Helper `safe_resolve_under_dir(base_dir, *parts)` tái sử dụng chung để chống path traversal cho mọi route đọc file tĩnh theo mã thực thể.
    - Script `capture_kb_screenshots.py` đọc danh sách route + selector chức năng/modal từ cấu hình khai báo (registry) theo từng `SCREEN_CODE`, dễ mở rộng cho các màn hình tương lai mà không viết lặp code login/chụp ảnh.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Tên 4 tệp chuẩn của một thư mục task (`task.md`, `plan.md`, `decisions.md`, `checklist.md`) và thư mục gốc `docs/tasks`, `docs/ai-playbook/screenshots` là quy ước cố định của kho dự án ReconHub (`AGENTS.md`).

## Quyết định kiến trúc
1. **Không đổi schema DB & không nhồi ảnh base64 / full task markdown vào `SCREEN_BLUEPRINT.META_JSON`**: giữ `list_kb_overview` nhanh và `dcc.Store` gọn nhẹ (`UI-012`).
2. **Chuẩn hóa `TASK_ARTIFACT` + Nạp lười (Lazy Load)**: UI chi tiết màn hình nạp danh sách task liên quan rồi mới tải nội dung 4 file (`task`, `plan`, `decisions`, `checklist`) khi người dùng chọn task/tab.
3. **Chạy chụp ảnh tách khỏi luồng request web (`uv run poe kb-screenshots`)**: tránh treo HTTP worker khi Playwright chụp hàng loạt màn hình/chức năng/modal; kết quả ghi ra `docs/ai-playbook/screenshots/` + `manifest.json` để `Đồng bộ Repo` và Export sử dụng tức thì.

## Các bước

### Bước 1 — Mở rộng Schema & Quy ước Cấu hình Task/Project/Screenshot
- Làm:
  - Cập nhật `app/schemas/ai_playbook.py`: thêm category `TASK_ARTIFACT` (`Hồ sơ Task`), cập nhật `KbBundleExportOptionsDTO` thêm `include_task_artifacts: bool = True` và `include_screenshots: bool = True`, validate an toàn đường dẫn tương đối của screenshot.
- Test viết trước: mở rộng `tests/unit/test_ai_playbook_schema_migration.py` cho `TASK_ARTIFACT` và tùy chọn export mới.
- Kiểm tra: `uv run pytest tests/unit/test_ai_playbook_schema_migration.py -q` → xanh.

### Bước 2 — Quét `docs/tasks/` (`task/plan/decisions/checklist`), Tài liệu Dự án & Manifest Screenshot (`kb_introspector`, `kb_seed_catalog`)
- Làm:
  - Cập nhật `app/engine/kb_introspector.py`: bổ sung `scan_task_artifacts` (ánh xạ 133+ task tới 27 màn hình theo file/route/từ khóa, khử secret bằng `sanitize_kb_text`) và `scan_screen_screenshots_manifest` (đọc `docs/ai-playbook/screenshots/manifest.json` an toàn).
  - Cập nhật `app/engine/kb_seed_catalog.py`: nạp mục `TASK_ARTIFACT`, gắn `meta["related_tasks"]` & `meta["screenshots"]` cho từng `SCREEN_BLUEPRINT`, và gắn nhóm tài liệu dự án (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`) rõ theo `project_code`.
- Test viết trước: mở rộng `tests/unit/test_kb_introspector_and_seed.py`.
- Kiểm tra: `uv run pytest tests/unit/test_kb_introspector_and_seed.py -q` → xanh.

### Bước 3 — Exporter `.zip`, `kb-explorer.html`, Service Lazy-Load & Route Ảnh An toàn
- Làm:
  - Cập nhật `app/engine/kb_prompt_compiler.py` & `app/engine/kb_cross_ai_exporter.py`: xuất `task-artifacts/<NN-slug>/*.md` (0 trùng lặp), thư mục `screenshots/<SCREEN_CODE>/*.png` nhị phân, tài liệu dự án (`PRD`, `DESIGN_SYSTEM`, `Specs`, `prompts/`) theo dự án chọn, liên kết chéo trong `screen-blueprints/<CODE>.md` và chế độ xem Task Artifacts + Gallery Screenshot + chuyển Tài liệu Dự án ngay trong `kb-explorer.html` offline.
  - Cập nhật `app/services/ai_playbook.py` & `app/routes/kb_routes.py`: thêm service lấy danh sách/nội dung `TASK_ARTIFACT` liên quan màn hình + tài liệu dự án liên kết, route `/download/kb-screenshot/<screen_code>/<filename>` (chống path traversal, kiểm quyền `@login_required` + `ai_playbook`), và đóng gói PNG nhị phân vào `.zip`.
- Test viết trước: mở rộng `tests/unit/test_kb_compiler_and_exporter.py` và `tests/unit/test_ai_playbook_service.py` (gồm test path traversal 400/403/404 và đóng gói PNG).
- Kiểm tra: `uv run pytest tests/unit/test_kb_compiler_and_exporter.py tests/unit/test_ai_playbook_service.py -q` → xanh.

### Bước 4 — Script Chụp Screenshot Playwright (`uv run poe kb-screenshots`) & Giao diện `/ai-playbook`
- Làm:
  - Tạo `scripts/capture_kb_screenshots.py` + lệnh `kb-screenshots` trong `pyproject.toml`: dùng registry cấu hình theo màn hình để chụp tự động màn hình chính (`SCREEN`), các tab/trạng thái chức năng (`FEATURE`) và modal/drawer (`MODAL`) cho các màn hình ReconHub, xuất `docs/ai-playbook/screenshots/<SCREEN_CODE>/*.png` và `manifest.json`.
  - Cập nhật `app/ui/pages/ai_playbook.py` & `app/ui/assets/custom.css`:
    - Trong Tab 1 chi tiết màn hình: thêm khối **Hồ sơ Task liên quan** (dropdown/danh sách task + 4 tab chuyển `task.md` | `plan.md` | `decisions.md` | `checklist.md`), dải nút **Chuyển nhanh Tài liệu Dự án** (`PRD` | `Design System` | `Prompt`), và **Thư viện Ảnh chụp (Màn hình / Chức năng / Modal)** kèm **Modal Lightbox** phóng to.
    - Trong Modal Đóng gói: thêm switch bật/tắt `Kèm Hồ sơ Task` và `Kèm Ảnh chụp Screenshot`.
- Test viết trước: mở rộng `tests/unit/test_page_ai_playbook.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_ai_playbook.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 5 — Chạy Chụp Ảnh Thực tế, Playwright E2E Full-Action + 2D Scroll & Ponytail Closeout Gate
- Làm:
  - Chạy `uv run poe kb-screenshots` (hoặc subset verify) sinh bộ ảnh thật cho các màn hình + chức năng + modal, chạy `Đồng bộ Repo`.
  - Mở rộng `tests/e2e/test_ai_playbook_e2e.py`: kiểm chứng chuyển qua lại 4 tab `task/plan/decisions/checklist` của task liên quan, bấm chuyển sang `PRD`/`DESIGN_SYSTEM`/`Prompt` của dự án, bấm mở ảnh screenshot trong Lightbox Modal, test tải gói `SYSTEM_BLUEPRINT` chứa `task-artifacts/` + `screenshots/` + `kb-explorer.html`, và giữ nguyên kiểm chứng scroll 2D (`E2E-001`) ở `1440×900` (Light/Dark) & `1366×768`.
  - Chạy `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check` và `ponytail-review` đạt `Verdict: Ship.`.
- Kiểm tra: toàn bộ unit tests KB + `test_ai_playbook_e2e.py` + static gates xanh 100%.

## Chấp nhận khi
- [ ] Mỗi `SCREEN_BLUEPRINT` liên kết tới các task liên quan trong `docs/tasks/` và xem/chuyển được `task.md`, `plan.md`, `decisions.md`, `checklist.md` ngay trên `/ai-playbook`, `kb-explorer.html` và gói `.zip` (`task-artifacts/`).
- [ ] Các tài liệu đặc thù dự án (`PRD`, `DESIGN_SYSTEM`, `Specs`, `Prompt`) gắn đúng `project_code`, chuyển qua lại được từ màn hình khi View và đi đầy đủ vào gói Export theo dự án.
- [ ] Có lệnh `uv run poe kb-screenshots` chụp ảnh màn hình chính, chức năng và modal lưu ngoài DB tại `docs/ai-playbook/screenshots/`; xem được trong Gallery + Lightbox trên `/ai-playbook` (đúng RBAC, chống path traversal) và đóng gói vào `.zip` + `kb-explorer.html` offline.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, unit tests KB và Playwright E2E `test_ai_playbook_e2e.py` xanh 100%; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [x] Task không thay đổi database schema (`uv run poe schema-introspect --check` = 0 drift).

## Câu hỏi mở
- _Không có (cấu trúc chi tiết đã chốt theo Phương án chuẩn hóa + lưu ảnh tĩnh ngoài DB)._
