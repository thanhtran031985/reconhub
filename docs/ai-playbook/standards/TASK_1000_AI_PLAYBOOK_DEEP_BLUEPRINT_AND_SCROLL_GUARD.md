# 1000-ai-playbook-deep-blueprint-and-scroll-guard — Nâng cấp Chiều sâu Giải phẫu Màn hình `/ai-playbook`, Tách 2 Chế độ Đóng gói & Chuẩn hóa Kiểm thử Scroll Dọc-Ngang E2E

- Mã: `TASK_1000_AI_PLAYBOOK_DEEP_BLUEPRINT_AND_SCROLL_GUARD`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-11 - Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Chuyển đổi Đa-AI / Đa-Stack - Phụ thuộc: 31, 112, 118, 999 - Nhánh git: `feat/1000-ai-playbook-deep-blueprint-and-scroll-guard` Giải quyết dứt điểm 3 bài toán cốt lõi trên phân hệ **Kho tri thức AI & Màn hình (`/ai-playbook`)** và quy trình kiểm thử E2E của dự án:

# 1000-ai-playbook-deep-blueprint-and-scroll-guard — Nâng cấp Chiều sâu Giải phẫu Màn hình `/ai-playbook`, Tách 2 Chế độ Đóng gói & Chuẩn hóa Kiểm thử Scroll Dọc-Ngang E2E

- Ngày tạo: 2026-12-11
- Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Chuyển đổi Đa-AI / Đa-Stack
- Phụ thuộc: 31, 112, 118, 999
- Nhánh git: `feat/1000-ai-playbook-deep-blueprint-and-scroll-guard`

## Mục tiêu
Giải quyết dứt điểm 3 bài toán cốt lõi trên phân hệ **Kho tri thức AI & Màn hình (`/ai-playbook`)** và quy trình kiểm thử E2E của dự án:

1. **Sửa triệt để lỗi cắt đáy / mất thanh cuộn dọc & ngang trên `/ai-playbook`**:
   - Khóa tường minh chiều cao `.kb-page-root` bằng `height: calc(100vh - var(--size-header) - var(--space-24))` (bỏ kiểu `height: 100%; max-height: ...` khiến track `1fr` giãn theo chiều cao nội dung rồi bị `overflow: hidden` cắt mất đáy `.tabulator-tableholder` và thanh cuộn ngang).
   - Loại bỏ wrapper trung gian làm đứt chuỗi `flex: 1 1 0%; min-height: 0` trên `#kb-master-grid`, gom gọn `.kb-toolbar` trên 1 hàng và cân chỉnh độ rộng cột Tabulator `#kb-master-grid` ở cả `1366×768` và `1440×900` (khi mở sidebar trái): không cắt mất cột `Cảnh báo` / `Phiên bản`, thanh cuộn ngang (nếu tràn khung) nằm trọn trong viewport và kéo hết tới cột cuối, thanh cuộn dọc kéo mượt tới dòng cuối cùng (≥ 58 dòng), đồng thời cả 3 tab bên khung Detail (`.kb-tab-scroll`, `.kb-code-preview`) cuộn dọc/ngang đầy đủ không cụt đáy.
2. **Chuẩn hóa bài học `E2E-001` trong `docs/ai-memory/` (`/bai-hoc ghi`) về Kiểm thử Scroll Dọc & Ngang 2 chiều trong Playwright E2E**:
   - Chấm dứt điểm mù chỉ đo `document.documentElement.scrollHeight <= innerHeight` (bị `overflow: hidden` ngoài cùng che giấu lỗi cắt đáy nội bộ).
   - Thiết lập hợp đồng kiểm thử bắt buộc cho mọi bài E2E: seed đủ dữ liệu dài & rộng, đo thực tế trên từng vùng cuộn nội bộ (`.tabulator-tableholder`, bảng chi tiết, vùng preview code, tab scroll) đủ 3 nhóm điều kiện (biên viewport `rect.bottom <= innerHeight` & `rect.right <= innerWidth`; cuộn dọc `scrollTop > 0` thấy dòng cuối; cột cuối hiển thị gọn hoặc kéo `scrollLeft > 0` tới sát cột cuối mà thanh scrollbar ngang không bị che).
3. **Nâng cấp chiều sâu tri thức `/ai-playbook` lên mức Full System Blueprint**:
   - **Nạp bộ Tài liệu Sống (`Living Docs`)**: đồng bộ trực tiếp nội dung thật từ `docs/PRD.md`, `docs/DESIGN_SYSTEM.md` và toàn bộ `docs/specs/00..11` vào danh mục tài liệu chuẩn trên `/ai-playbook`.
   - **Tự động bóc Giải phẫu Màn hình Sâu (`Deep Screen Anatomy` — 5 khối độc lập ngôn ngữ) bằng AST + `schema-manifest.json`** cho toàn bộ 27 `SCREEN_BLUEPRINT`:
     1. *Sơ đồ bố cục & Danh mục Component* (vùng màn hình, nút Toolbar phân nhóm `|`, bộ lọc, Tab, cột Grid, Modal/Drawer và Field + kiểu/validation).
     2. *Ma trận Sự kiện & Luồng tương tác* (`UI Trigger -> Input/State -> Service Function -> UI Outputs & Side Effects`).
     3. *Hợp đồng DTO / API & Quy tắc phân quyền RBAC + Audit Log*.
     4. *Schema CSDL chi tiết của màn hình* (trích xuất từ `docs/data-model/schema-manifest.json`: bảng, cột, kiểu, nullable, PK/FK, index, check constraint).
     5. *State Machine (sơ đồ chuyển trạng thái)* + *Cạm bẫy Nghiệp vụ & Kỹ thuật*, nhúng đồng bộ vào Tab Tổng quan, Trình sinh Prompt Đa-Stack và `kb-explorer.html`.
   - **Tách Modal Đóng gói thành 2 chế độ chuyên biệt**:
     - *Chế độ 1 — `Khởi tạo Dự án Mới (New Project Starter Kit)`*: 5 chuẩn AI + `docs/DESIGN_SYSTEM.md` Fluent Compact + `designs/tokens.json` + bộ khuôn chi tiết `docs/PRD.template.md` & `docs/specs/00..07` + `00_BOOTSTRAP_NEW_PROJECT.md` (prompt mồi dẫn dắt AI phỏng vấn nghiệp vụ → sinh PRD → Schema → Backlog Task).
     - *Chế độ 2 — `Chuyển đổi Hệ thống sang AI & Tech Stack Khác (Full System Blueprint)`*: 5 chuẩn AI + trọn bộ `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11` + `system-blueprint/DATABASE_SCHEMA.md` (toàn bộ 94 bảng từ `schema-manifest.json`) + `system-blueprint/SCREEN_INTERACTION_MAP.md` + 27 hồ sơ `screen-blueprints/<CODE>.md` kèm Deep Screen Anatomy biên dịch sang Tech Stack đích + `kb-explorer.html`.

## Phạm vi
- `docs/ai-memory/lessons/E2E-001-*.md` + cập nhật index `docs/ai-memory/` và `.agents/rules/ui-dash.md`.
- `app/schemas/ai_playbook.py`: bổ sung `KbExportMode` (`NEW_PROJECT` | `SYSTEM_BLUEPRINT`) và mở rộng `KbBundleExportOptionsDTO`.
- `app/engine/kb_introspector.py` & `app/engine/kb_seed_catalog.py`: quét Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`) và bóc tự động 5 khối Deep Screen Anatomy bằng AST (`app/ui/pages/*.py`, `app/schemas/*.py`, `app/services/*.py`) + `docs/data-model/schema-manifest.json`.
- `app/engine/kb_prompt_compiler.py` & `app/engine/kb_cross_ai_exporter.py`: nhúng 5 khối Deep Screen Anatomy vào Prompt Đa-Stack & `kb-explorer.html`; hỗ trợ 2 chế độ đóng gói `.zip` (`NEW_PROJECT` và `SYSTEM_BLUEPRINT`).
- `app/services/ai_playbook.py` & `app/routes/kb_routes.py`: tự động nâng cấp/đồng bộ Tài liệu Sống + `deep_anatomy` (bảo toàn 100% nội dung người dùng tinh chỉnh) và truyền `export_mode` qua API tải gói `.zip`.
- `app/ui/assets/custom.css`, `app/ui/assets/ai_playbook.js`, `app/ui/pages/ai_playbook.py`: sửa triệt để chiều cao khung cuộn dọc/ngang, hiển thị Giải phẫu Màn hình Sâu trên Tab 1 và tách 2 chế độ trên Modal Đóng gói.
- `tests/unit/test_kb_*.py`, `tests/unit/test_ai_playbook_service.py`, `tests/unit/test_page_ai_playbook.py` và `tests/e2e/test_ai_playbook_e2e.py` (kiểm thử thực tế kéo scroll dọc + ngang trên Master Grid & 3 Tab Detail ở `1440×900` Light/Dark và `1366×768`).

## Ngoài phạm vi
- Không thay đổi cấu trúc bảng CSDL (`RECON_KB_*` giữ nguyên schema migration `0039`, lưu `deep_anatomy` trong `META_JSON` và `CONTENT_MD`).
- Không gọi LLM bên ngoài khi quét AST hoặc đóng gói blueprint (100% deterministic, offline, tốc độ cao).

## Thiết kế
- `designs/tokens.json`, `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`.

## Spec liên quan
- `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00_overview.md` .. `docs/specs/11_menu_permission_tables.md`, `docs/data-model/schema-manifest.json`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/schema_inspector.py` & `docs/data-model/schema-manifest.json` (Task 31, 127): nguồn sự thật metadata CSDL 94 bảng đã chuẩn hóa sẵn PK/FK/Index/Column, dùng lại trực tiếp không cần mở kết nối reflection mới.
  - `docs/ai-memory/` & `.agents/skills/bai-hoc` (Task 112): quy trình kiểm định bài học deterministic (`detect_duplicates.py`, `rebuild_index.py`, `validate_lessons.py`), bổ sung `E2E-001` kết nối với `UI-010`.
  - `/report-models` & `/mail-template-studio` (Task 110, 124): chuẩn khóa chiều cao viewport `calc(100vh - ...)` kết hợp `grid-template-rows: minmax(0, 1fr)` cho Tabulator và các panel cuộn độc lập.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **AWS Blu Age / Google Cloud Application Modernization Blueprint** | Trích xuất tự động từ mã nguồn ra hồ sơ trung gian độc lập ngôn ngữ gồm UI Components, Event-to-Service Matrix, Data Schema và State Machine để tái sinh sang stack mới chính xác. | Bộ công cụ thương mại đóng, nặng hạ tầng phân tích và không xuất trực tiếp sang cấu hình AI coding agents (`AGENTS.md`, `CLAUDE.md`, `.mdc`). | Áp dụng mô hình **5 khối Deep Screen Anatomy** trích xuất tự động bằng Python `ast` + `schema-manifest.json` rồi biên dịch thẳng vào Prompt Đa-Stack. |
| **Spotify Backstage Scaffolder vs System TechDocs Bundle** | Tách bạch rõ **Software Template** (khung sạch cho dự án mới, không dính nghiệp vụ cũ) với **System Documentation Bundle** (hồ sơ toàn diện của một hệ thống đang chạy). | Nếu gộp chung một nút xuất sẽ làm dự án mới bị lẫn tài liệu hệ thống cũ hoặc ngược lại thiếu chiều sâu khi cần port hệ thống. | Tách Modal Đóng gói thành **2 chế độ rõ ràng**: `NEW_PROJECT` (khung sạch + `00_BOOTSTRAP_NEW_PROJECT.md`) và `SYSTEM_BLUEPRINT` (trọn bộ PRD/Specs 00..11 + 94 bảng DB + 27 Deep Screen Blueprints). |
| **Playwright Layout & Scrollability Testing (Microsoft Fluent UI / AG Grid VR)** | Không tin kiểm tra chiều cao `documentElement` khi shell dùng `overflow: hidden`; bắt buộc kiểm chứng bounding box, `scrollTop` tới dòng cuối và `scrollLeft` tới cột cuối trên từng scroll container con. | Tốn thêm vài bước dựng dữ liệu nhiều dòng/cột rộng trong E2E nếu viết thủ công rời rạc. | Chuẩn hóa thành bài học `E2E-001` và helper kiểm chứng 2D Scroll dùng chung trong Playwright E2E ở cả `1440×900` và `1366×768`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - Bộ phân tích tĩnh `scan_deep_screen_anatomy` và `scan_living_docs` trong `app/engine/kb_introspector.py` hoạt động hoàn toàn dựa trên cấu trúc AST và `schema-manifest.json` — khi dự án thêm trang mới, DTO mới, service mới hoặc bảng mới, chỉ cần bấm `Đồng bộ Repo` là tự động trích xuất đầy đủ Giải phẫu 5 khối mà không phải sửa code parser.
    - Helper kiểm thử cuộn 2 chiều (`assert_2d_scrollable_region`) trong `tests/e2e/test_ai_playbook_e2e.py` và quy tắc `E2E-001` áp dụng thống nhất cho mọi màn hình Tabulator / Master–Detail tiếp theo.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Chỉ khai báo hằng số đường dẫn thư mục chuẩn của repo (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/*.md`, `docs/data-model/schema-manifest.json`) ở đầu engine kèm tham số `repo_root` truyền vào để vừa deterministic vừa dễ test cô lập trên `tmp_path`.

## Quyết định kiến trúc
1. **Không đổi schema DB**: lưu cấu trúc 5 khối `deep_anatomy` dưới dạng JSON chuẩn trong `RECON_KB_ITEM.META_JSON["deep_anatomy"]` để vừa render UI trực quan ở Tab 1, vừa nhúng động vào `compile_prompt()` theo `target_stack`, vừa nhúng vào `kb-explorer.html` và gói `.zip` mà không tốn thêm migration.
2. **Bảo toàn tuyệt đối chỉnh sửa của người dùng khi đồng bộ**: `deep_anatomy` thuộc danh sách `_AUTO_SCANNED_BLUEPRINT_META_KEYS` nên `Đồng bộ Repo` làm giàu metadata giải phẫu mới nhất mà không bao giờ ghi đè `PROMPT_CORE_MD` hay `BUSINESS_PITFALLS_JSON` do người dùng đã tinh chỉnh (`item_version > 1`).
3. **Chống phình `dcc.Store` (`UI-012`)**: `kb-items-store` của bảng Master chỉ chứa tóm tắt nhẹ của từng dòng; khối `deep_anatomy` và nội dung tài liệu dài chỉ nạp theo mục đang chọn vào `kb-active-item-store`.

## Các bước

### Bước 1 — Ghi bài học `E2E-001` vào `docs/ai-memory/` & Mở rộng DTO `KbExportMode`
- Làm:
  - Tạo bài học `docs/ai-memory/lessons/E2E-001-playwright-2d-inner-scroll-and-explicit-viewport-height.md` theo đúng quy trình `/bai-hoc ghi`, chạy `detect_duplicates.py`, `uv run poe memory-reindex`, `uv run poe memory-check` và bổ sung tham chiếu ngắn vào `.agents/rules/ui-dash.md`.
  - Mở rộng `app/schemas/ai_playbook.py` thêm `KbExportMode = Literal["NEW_PROJECT", "SYSTEM_BLUEPRINT"]`, `KB_EXPORT_MODES`, `KB_EXPORT_MODE_LABELS` và trường `export_mode` trên `KbBundleExportOptionsDTO` (mặc định `"NEW_PROJECT"`, tương thích ngược 100%).
- Test viết trước: mở rộng `tests/unit/test_ai_playbook_schema_migration.py` cho `KbExportMode` & `KbBundleExportOptionsDTO`.
- Kiểm tra: `uv run poe memory-check` và `uv run pytest tests/unit/test_ai_playbook_schema_migration.py -q` → xanh.

### Bước 2 — *(Song song)* AST Deep Screen Anatomy (5 khối) & Đồng bộ Tài liệu Sống (`kb_introspector.py`, `kb_seed_catalog.py`)
- Làm:
  - Nâng cấp `app/engine/kb_introspector.py`:
    - Quét `docs/PRD.md`, `docs/DESIGN_SYSTEM.md` và toàn bộ `docs/specs/00..11` (`scan_living_docs`).
    - Quét AST sâu trên `app/ui/pages/*.py`, `app/schemas/*.py`, `app/services/*.py` kết hợp `docs/data-model/schema-manifest.json` để sinh tự động cấu trúc 5 khối `deep_anatomy` cho từng màn hình: (1) Layout & Component Inventory (regions, toolbar groups phân tách `|`, filters, tabs, grids, modals/drawers & fields), (2) Interaction Matrix (`Trigger -> Input/State -> Service -> Outputs & Side Effects`), (3) DTO/API + RBAC + Audit Log contract, (4) Database Schema chi tiết (bảng, cột, kiểu, nullable, PK/FK, index, check constraint), (5) State Machine (`states`, `transitions`, `mermaid`).
    - Đưa `E2E-001` vào `UNIVERSAL_LESSON_IDS`.
  - Nâng cấp `app/engine/kb_seed_catalog.py`: tích hợp toàn bộ Tài liệu Sống vào danh mục chuẩn và đính kèm `deep_anatomy` đầy đủ 5 khối vào cả 27 `SCREEN_BLUEPRINT`.
- Test viết trước: `tests/unit/test_kb_introspector_and_seed.py` (kiểm chứng đủ 16 Tài liệu Sống và cả 27 `SCREEN_BLUEPRINT` đều có đủ 5 khối `deep_anatomy` thực chất, 0 emoji, 0 `.`, 0 secret).
- Kiểm tra: `uv run pytest tests/unit/test_kb_introspector_and_seed.py -q` → xanh.

### Bước 3 — *(Song song)* Biên dịch Deep Anatomy Đa-Stack & Tách 2 Chế độ Đóng gói (`kb_prompt_compiler.py`, `kb_cross_ai_exporter.py`, `ai_playbook.py` service, `kb_routes.py`)
- Làm:
  - Nâng cấp `app/engine/kb_prompt_compiler.py`: hàm `format_deep_anatomy_markdown` và `compile_prompt` tự động nhúng trọn vẹn 5 khối Giải phẫu Màn hình Sâu (độc lập ngôn ngữ) vào bản Prompt biên dịch theo `target_stack`.
  - Nâng cấp `app/engine/kb_cross_ai_exporter.py`:
    - Hiển thị & biên dịch đầy đủ 5 khối Deep Screen Anatomy trong `kb-explorer.html` offline (0 CDN, 100% `createElement` + `textContent`).
    - Tách rõ 2 chế độ xuất `.zip`:
      - `NEW_PROJECT`: 5 chuẩn AI + `docs/DESIGN_SYSTEM.md` chuẩn Fluent Compact + `designs/tokens.json` + bộ khuôn chi tiết `docs/PRD.template.md` & `docs/specs/00..07` + `00_BOOTSTRAP_NEW_PROJECT.md` (prompt phỏng vấn nghiệp vụ → PRD → Schema → Backlog Task), không rò rỉ tài liệu đặc thù ReconHub.
      - `SYSTEM_BLUEPRINT`: 5 chuẩn AI + trọn bộ `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11` thật + `system-blueprint/DATABASE_SCHEMA.md` (đủ 94 bảng từ `schema-manifest.json`) + `system-blueprint/SCREEN_INTERACTION_MAP.md` + trọn bộ 27 `screen-blueprints/<CODE>.md` kèm Deep Screen Anatomy biên dịch sang `target_stack` + `kb-explorer.html`.
  - Cập nhật `app/services/ai_playbook.py` và `app/routes/kb_routes.py`: hỗ trợ `export_mode`, tự động nâng cấp/đồng bộ Tài liệu Sống & `deep_anatomy` trên DB hiện hữu mà không ghi đè chỉnh sửa của người dùng.
- Test viết trước: `tests/unit/test_kb_compiler_and_exporter.py` và `tests/unit/test_ai_playbook_service.py`.
- Kiểm tra: `uv run pytest tests/unit/test_kb_compiler_and_exporter.py tests/unit/test_ai_playbook_service.py -q` → xanh.

### Bước 4 — Sửa Triệt để CSS/Tabulator Scroll & Nâng cấp Giao diện `/ai-playbook`
- Làm:
  - Sửa `app/ui/assets/custom.css`: đặt `.kb-page-root { height: calc(100vh - var(--size-header) - var(--space-24)); }` tường minh, tinh chỉnh `.kb-toolbar` gọn 1 hàng ở `1366×768` & `1440×900`, khóa chặt chuỗi `min-height: 0` xuống `#kb-master-grid`, `.kb-tab-scroll` và `.kb-code-preview`, bổ sung style `.kb-anatomy-*` bằng 100% design tokens.
  - Sửa `app/ui/assets/ai_playbook.js`: cân chỉnh độ rộng/cột của Tabulator `#kb-master-grid` để không cắt cụt cột `Cảnh báo` / `Phiên bản` ở `1366×768` và `1440×900` (khi mở sidebar trái); nếu hẹp hơn tổng `minWidth` các cột thì thanh cuộn ngang nằm trọn trong viewport và kéo mượt tới cột cuối, thanh cuộn dọc kéo tới dòng cuối cùng.
  - Nâng cấp `app/ui/pages/ai_playbook.py`: bỏ `dcc.Loading` thừa bọc quanh `#kb-master-grid` (vốn làm đứt chuỗi chiều cao `100%`), hiển thị trực quan 5 khối **Giải phẫu Màn hình Sâu** trong Tab 1, và nâng cấp Modal Đóng gói thành 2 chế độ rõ ràng (`Khởi tạo Dự án Mới` vs `Chuyển đổi Hệ thống sang AI & Tech Stack Khác`).
- Test viết trước: `tests/unit/test_page_ai_playbook.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_ai_playbook.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 5 — Full-Action Playwright E2E (Kiểm thử Scroll Dọc & Ngang Thật) & Ponytail Closeout Gate
- Làm:
  - Nâng cấp `tests/e2e/test_ai_playbook_e2e.py` theo đúng chuẩn `E2E-001`:
    - Kiểm chứng kéo thật scroll dọc (`scrollTop > 0` tới dòng cuối cùng ≥ 58) và kiểm chứng chiều ngang / `scrollLeft` + không cắt mất cột `Cảnh báo` / `Phiên bản` trên Tabulator `#kb-master-grid` (`.tabulator-tableholder`) cũng như cả 3 tab bên khung Detail (`.kb-tab-scroll`, `#kb-prompt-output`, `#kb-ai-preview-code`) ở cả `1440×900` (Light & Dark) và `1366×768` (khi đang mở sidebar trái).
    - Kiểm chứng tìm kiếm & xem Tài liệu Sống (`PRD`, `DESIGN_SYSTEM`, `specs/00..11`), kiểm chứng 5 khối Giải phẫu Màn hình Sâu trên UI & Prompt Đa-Stack, và bấm tải thật cả **2 chế độ Đóng gói `.zip`** (`NEW_PROJECT` có `00_BOOTSTRAP_NEW_PROJECT.md` + `PRD.template.md`; `SYSTEM_BLUEPRINT` có `system-blueprint/DATABASE_SCHEMA.md` 94 bảng + `SCREEN_INTERACTION_MAP.md` + 27 blueprints + `docs/specs/00..11` + mở `kb-explorer.html` 0 lỗi).
  - Chạy toàn bộ cổng chất lượng tĩnh, bảo mật và audit `ponytail-review` đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run pytest tests/e2e/test_ai_playbook_e2e.py -q` → xanh 100%.

## Chấp nhận khi
- [ ] `.kb-page-root` dùng `height: calc(100vh - var(--size-header) - var(--space-24))` tường minh; `.kb-toolbar` gọn 1 hàng; Tabulator `#kb-master-grid` và cả 3 Tab Detail cuộn dọc/ngang mượt, không bị cắt đáy hay cắt mất cột `Cảnh báo` / `Phiên bản` ở cả `1366×768` và `1440×900` (Light/Dark, đang mở sidebar trái).
- [ ] Bài học `E2E-001` được ghi chuẩn V2 trong `docs/ai-memory/lessons/`, qua `detect_duplicates.py`, `uv run poe memory-reindex` và `uv run poe memory-check` xanh (0 warnings).
- [ ] Toàn bộ Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`) có mặt và tìm kiếm/xem được trực tiếp trên `/ai-playbook`.
- [ ] Toàn bộ 27 `SCREEN_BLUEPRINT` được tự động làm giàu đủ 5 khối **Giải phẫu Màn hình Sâu** từ AST + `schema-manifest.json` và hiển thị đầy đủ ở Tab Tổng quan, Trình sinh Prompt Đa-Stack và `kb-explorer.html`.
- [ ] Modal Đóng gói tách rõ 2 chế độ (`Khởi tạo Dự án Mới` vs `Chuyển đổi Hệ thống sang AI & Tech Stack Khác`), xuất đúng cấu trúc tệp `.zip` của từng chế độ cho cả 5 hệ sinh thái AI.
- [ ] Toàn bộ unit tests, Playwright E2E (có test kéo scroll dọc + ngang thật), `mypy`, `ruff`, `security-check`, `schema-introspect --check`, `memory-check` xanh 100%; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [x] Task không thay đổi database schema (`uv run poe schema-introspect --check` = 0 drift).

## Câu hỏi mở
- _Không có (toàn bộ yêu cầu kỹ thuật và nghiệm thu đã được chỉ định rõ)._
