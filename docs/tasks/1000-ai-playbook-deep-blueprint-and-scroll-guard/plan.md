# Implementation Plan — 1000-ai-playbook-deep-blueprint-and-scroll-guard

```text
Applicable lessons:
- UI-010: Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử thực tế scrollTop của từng card nội bộ khi có nhiều phần tử
- UI-012: Tránh đưa hàng nghìn Dash component vào layoutHashes gây treo Page Unresponsive; đo rAF < 1500ms sau mọi callback dây chuyền
- UI-013: Mọi tác vụ xử lý lâu (đồng bộ, import, lưu, xuất gói) phải có chỉ báo loading/progress rõ ràng
- UI-014: Không hiển thị banner/Alert diễn giải trạng thái thừa và giữ các nút thao tác chính cùng một hàng toolbar ngăn bằng dấu |
- UI-007 / UI-008 / UI-009: Nhãn sạch không chứa giá trị mẫu; Switch canh giữa bằng .rh-inline-switch-cell; dùng Tabulator kèm bindResizeAndSidebarRedraw
- SEC-001: Kiểm quyền server-side (chỉ ADMIN ghi/đồng bộ/import; ADMIN + TEMPLATE_OWNER xem/xuất gói) và khóa lạc quan expected_row_version
- DB-002: Truy vấn SQLAlchemy Core an toàn trên cả SQLite và Oracle (không coalesce trên CLOB)
- CAND-UI-004 / CAND-UI-005: Không đặt ID hậu tố -body/-header/-title trong Modal; không trộn Input tĩnh và động trong cùng callback

Pre-implementation checks:
- Kiểm tra chuỗi chiều cao từ AppShellMain -> #_pages_content -> .kb-page-root -> .kb-workspace -> .kb-master-pane -> #kb-master-grid-wrap -> #kb-master-grid (loại bỏ dcc.Loading thừa quanh #kb-master-grid vốn chèn div trung gian không có height: 100%).
- Kiểm tra toàn bộ 16 tệp tài liệu sống (docs/PRD.md, docs/DESIGN_SYSTEM.md, docs/specs/00..11) để làm sạch ký tự emoji trang trí trước khi đưa vào seed catalog nhằm vượt qua test vệ sinh UI 100%.
- Đảm bảo kb-items-store chỉ giữ tóm tắt dòng nhẹ, không nhét deep_anatomy của 75+ mục vào store danh sách Master.

Planned regression guards:
- Bài học mới E2E-001 trong docs/ai-memory/lessons/ + kiểm định tự động uv run poe memory-check.
- Helper assert_2d_scrollable_region trong tests/e2e/test_ai_playbook_e2e.py kiểm chứng rect.bottom/right <= viewport, scrollTop > 0 tới dòng cuối cùng (>= 58) và hiển thị/cuộn ngang tới cột cuối cùng trên cả Master Tabulator và 3 Tab Detail ở 1440x900 (Light/Dark) & 1366x768.
- Unit tests kiểm chứng đủ 5 khối Deep Screen Anatomy trên tất cả 27 SCREEN_BLUEPRINT và kiểm chứng cấu trúc ZIP của cả 2 chế độ đóng gói (NEW_PROJECT vs SYSTEM_BLUEPRINT).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase: app/services/schema_inspector.py + docs/data-model/schema-manifest.json (nguồn schema 94 bảng), docs/ai-memory/ (kho bài học V2), /report-models & /mail-template-studio (khóa chiều cao calc(100vh - ...) + Tabulator).
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | AWS Blu Age / GCP App Mod Blueprint | Bóc tách tự động UI inventory, Event-Service matrix, Schema và State Machine độc lập ngôn ngữ từ code gốc. | Công cụ đóng, nặng hạ tầng, không tích hợp trực tiếp chuẩn AI coding agents. | Bóc tự động 5 khối Deep Screen Anatomy bằng Python AST + schema-manifest.json và nhúng thẳng vào Prompt Đa-Stack. |
  | Spotify Backstage Scaffolder vs System TechDocs | Tách biệt rõ khuôn dự án mới sạch với hồ sơ chuyển đổi toàn bộ hệ thống hiện hữu. | Gộp chung 1 chế độ sẽ gây rò rỉ nghiệp vụ cũ hoặc thiếu tài liệu hệ thống khi port. | Tách Modal Đóng gói thành 2 chế độ: NEW_PROJECT (kèm 00_BOOTSTRAP_NEW_PROJECT.md) và SYSTEM_BLUEPRINT (PRD + Specs 00..11 + 94 bảng DB + 27 Deep Blueprints). |
  | Microsoft Fluent UI / AG Grid Playwright Scroll Guard | Đo trực tiếp bounding box + scrollTop/scrollLeft trên từng vùng cuộn nội bộ thay vì chỉ đo documentElement. | Dễ bị bỏ sót nếu không chuẩn hóa thành quy tắc kiểm thử chung. | Ghi thành bài học active E2E-001 (tầng UNIVERSAL) và áp dụng ngay trong Playwright E2E. |
- Phương án chốt & lý do chọn: Giữ nguyên 3 bảng RECON_KB_*, làm giàu META_JSON["deep_anatomy"] bằng pure AST engine + schema-manifest.json sẵn có (0 reflection DB runtime), tách 2 chế độ đóng gói rõ ràng trên cùng endpoint /download/ai-playbook-kit?export_mode=..., sửa gốc lỗi chiều cao CSS + Tabulator.
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần thiết kế tổng quát cho module khác dùng lại: scan_deep_screen_anatomy, scan_living_docs, format_deep_anatomy_markdown, build_database_schema_blueprint_md, build_screen_interaction_map_md và helper E2E scroll 2D.
  - Điểm buộc phải hardcode (nếu có) & lý do không có cách tối ưu hơn: Danh sách đường dẫn chuẩn docs/PRD.md, docs/DESIGN_SYSTEM.md, docs/specs/*.md, docs/data-model/schema-manifest.json (có tham số repo_root để test độc lập).

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: Tái sử dụng docs/data-model/schema-manifest.json (không viết lại SQLAlchemy reflection), tái sử dụng window.ReconTabulatorShared.bindResizeAndSidebarRedraw, compile_prompt và bộ lọc _assert_no_secrets.
- Scale & tải thực tế: Cache kết quả quét AST + schema-manifest theo mtime; không nạp deep_anatomy vào kb-items-store của lưới Master; 0 N+1 query.
- Security & RBAC: Kiểm quyền menu ai_playbook + ADMIN cho thao tác ghi/sync/import; escape XSS tuyệt đối trong kb-explorer.html (createElement + textContent + unicode JSON escaping); chặn path traversal trong ZIP và quét secret toàn bộ tài liệu nạp vào.
```

## Lộ trình thực thi song song (Parallel Execution Waves)
1. **Wave 0 (Coordinator)**: Tạo nhánh `feat/1000-ai-playbook-deep-blueprint-and-scroll-guard`, hồ sơ task `docs/tasks/1000-.../`, mở rộng DTO `KbExportMode` & `KbBundleExportOptionsDTO` trong `app/schemas/ai_playbook.py`.
2. **Wave 1 (3 Workers chạy song song 0 đụng độ file)**:
   - **Worker 1 (`docs/ai-memory/` + `.agents/rules/ui-dash.md`)**: Thực hiện `/bai-hoc ghi` cho bài học `E2E-001`, kiểm tra trùng `detect_duplicates.py`, chạy `uv run poe memory-reindex` & `uv run poe memory-check`.
   - **Worker 2 (`app/engine/kb_introspector.py`, `app/engine/kb_seed_catalog.py`, `tests/unit/test_kb_introspector_and_seed.py`)**: Đồng bộ 16 Tài liệu Sống + AST Deep Screen Anatomy 5 khối cho toàn bộ 27 `SCREEN_BLUEPRINT`.
   - **Worker 3 (`app/engine/kb_prompt_compiler.py`, `app/engine/kb_cross_ai_exporter.py`, `tests/unit/test_kb_compiler_and_exporter.py`)**: Render 5 khối Deep Screen Anatomy vào Prompt Đa-Stack & `kb-explorer.html`; triển khai 2 chế độ Đóng gói `NEW_PROJECT` (kèm `00_BOOTSTRAP_NEW_PROJECT.md`, `docs/PRD.template.md`, `docs/specs/00..07`, `docs/DESIGN_SYSTEM.md`, `designs/tokens.json`) và `SYSTEM_BLUEPRINT` (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`, `system-blueprint/DATABASE_SCHEMA.md` 94 bảng, `system-blueprint/SCREEN_INTERACTION_MAP.md`, 27 `screen-blueprints/<CODE>.md`).
3. **Wave 2 (2 Workers song song ghép tầng Service/Routes & UI/CSS/JS)**:
   - **Worker 4 (`app/services/ai_playbook.py`, `app/routes/kb_routes.py`, `tests/unit/test_ai_playbook_service.py`)**: Hỗ trợ `export_mode`, tự động nâng cấp/đồng bộ Tài liệu Sống & `deep_anatomy` bảo toàn chỉnh sửa người dùng.
   - **Worker 5 (`app/ui/assets/custom.css`, `app/ui/assets/ai_playbook.js`, `app/ui/pages/ai_playbook.py`, `tests/unit/test_page_ai_playbook.py`)**: Sửa triệt để chiều cao `.kb-page-root`, `.kb-toolbar` 1 hàng, cột & scroll dọc/ngang của `#kb-master-grid` + 3 Tab Detail, hiển thị 5 khối Deep Screen Anatomy ở Tab 1 và tách 2 chế độ trên Modal Đóng gói.
4. **Wave 3 (Playwright E2E 2D Scroll + Ponytail Review + Full Quality Gates)**:
   - Cập nhật & chạy `tests/e2e/test_ai_playbook_e2e.py` kiểm chứng kéo thật scroll dọc + ngang ở `1440×900` (Light/Dark) và `1366×768` (mở sidebar trái) + tải kiểm chứng cả 2 gói `.zip`.
   - Chạy reviewer độc lập theo `ponytail-review`, sửa sạch mọi finding tới `Verdict: Ship.`, chạy `typecheck`, `lint`, `security-check`, `schema-introspect --check`, `memory-check`, toàn bộ unit/E2E tests và `tasks-dashboard`.
