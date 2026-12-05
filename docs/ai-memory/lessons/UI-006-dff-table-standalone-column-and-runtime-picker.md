---
id: UI-006
title: Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT
status: active
severity: medium

scope:
  paths:
    - app/dynamic_form/**
    - app/ui/components/dff_*.py
    - app/ui/components/saved_view_toolbar.py
    - app/ui/assets/*tabulator*.js
    - app/ui/assets/report_runs_views.js
    - app/ui/pages/**
  symbols:
    - enrich_rows_with_ext_columns
    - get_all_published_ext_columns
    - buildDffOpenColumnDef
    - mountColumnPicker
    - mergeLayoutWithAllColumns
    - table_column_picker
    - extract_ext_form_spec
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - dash
  - dash-mantine-components
  - tabulator
  - dash-ag-grid

error_signatures:
  - dff action cramped inside actions column
  - published ext field missing from runtime column picker
  - column picker only toggles ext columns instead of all table columns
  - re-enabled base column placed after ext columns
  - redundant Ngu canh section header inside dff modal

root_cause_categories:
  - dff-column-visibility-coupled-to-publish
  - partial-column-picker-scope
  - unzoned-column-reconciliation-order
  - action-column-overcrowding
  - designer-context-header-leaked-to-modal

provenance:
  source_type: task-review
  source_ref: 119-table-column-visibility
  discovered_in_branch: feat/119-table-column-visibility
  discovered_in_commit: 2909677
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/dynamic_form/dff_service.py
  - type: code
    ref: app/ui/assets/00_tabulator_dff_ext.js
  - type: code
    ref: app/ui/assets/00_tabulator_shared.js
  - type: code
    ref: app/ui/components/dff_column_picker.py
  - type: code
    ref: app/dynamic_form/renderer.py
  - type: test
    ref: tests/unit/test_table_column_visibility.py
  - type: test
    ref: tests/unit/test_dff_core_shared.py
  - type: test
    ref: tests/e2e/test_cau_hinh_dff_e2e.py
  - type: commit
    ref: 2d188b4

validity:
  last_verified_date: "2026-12-05"
  last_verified_branch: feat/119-table-column-visibility
  last_verified_commit: 2909677
  expires_after_days: 180
  revalidate_when:
    - app/dynamic_form/dff_service.py
    - app/dynamic_form/renderer.py
    - app/ui/assets/00_tabulator_dff_ext.js
    - app/ui/assets/00_tabulator_shared.js
    - app/ui/components/dff_column_picker.py

usage:
  retrieved_count: 1
  applied_count: 2
  prevented_issue_count: 1
  failed_application_count: 0
  last_retrieved: "2026-12-05"
  last_applied: "2026-12-05"
  last_result: updated_in_task_119

automation:
  regression_guard: tests/unit/test_table_column_visibility.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-001
  quarantine_reason: null
---

# UI-006: Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT

## Context
Áp dụng cho toàn bộ các màn hình bảng danh sách dùng `saved_view_toolbar` trên Tabulator (`/templates`, `/batches`, `/report-models`, `/report-studio`, `/reports/<id>`, `/report-runs`), bảng `dmc.Table` (`/data-sources`, `/lookups`) và **mọi màn hình bảng phát sinh mới trong tương lai** có chức năng quản lý hiển thị cột hoặc tích hợp Descriptive Flexfield (DFF — `EXT_ATTRS`).

## Symptoms
- Nút ẩn/hiện cột chỉ cho chọn trên các trường mở rộng `EXT` (nhãn cũ `Cột mở rộng (k/N)`) hoặc tự biến mất khi chưa có trường `EXT`, khiến người dùng không thể ẩn bớt các cột chuẩn của bảng.
- Khi ẩn một cột chuẩn trong bảng rồi bật lại, cột chuẩn bị nối đuôi ra **sau** các cột mở rộng `ext__*`, hoặc khi ẩn cột tên chính (`growField`) bảng `fitColumns` bị hở khoảng trắng bên phải.
- Nhét nút mở Modal DFF vào chung cột `Thao tác` (`actions`) hoặc menu ba chấm (`...`) làm chật cụm icon nghiệp vụ.
- Bên trong Modal hoặc Tab `Thông tin mở rộng` xuất hiện dòng tiêu đề thừa kiểu `Ngữ cảnh ...` lấy từ section mặc định `SEC_GENERAL`.

## Error signatures
- `dff action cramped inside actions column`
- `published ext field missing from runtime column picker`
- `column picker only toggles ext columns instead of all table columns`
- `re-enabled base column placed after ext columns`
- `redundant Ngu canh section header inside dff modal`

## Root cause
1. Bộ chọn cột ban đầu chỉ đọc danh sách `allExtCols` thay vì nhận đầy đủ hai phân nhóm `baseCols` (cột chuẩn của bảng) và `extCols` (cột mở rộng).
2. `getCurrentColumnLayout()` của Tabulator chỉ trả về các cột đang hiển thị trên DOM; nếu chèn cột vừa bật lại vào cuối mảng mà không phân vùng, cột chuẩn sẽ rơi xuống sau cột `ext__*`.
3. Nút mở DFF bị ghép vào cột `actions` thay vì tách thành cột độc lập; `extract_ext_form_spec` giữ `show_title=True` cho `SEC_GENERAL`.

## Why the previous approach failed
Giới hạn ẩn/hiện ở riêng cột mở rộng buộc người dùng luôn phải xem toàn bộ cột chuẩn của bảng dù màn hình nhỏ, đồng thời tạo sự thiếu nhất quán giữa các màn hình cùng dùng thanh công cụ `Template/View` (`saved_view_toolbar`).

## Immediate workaround
Không dùng workaround cục bộ trên từng trang; xử lý tập trung tại `00_tabulator_dff_ext.js`, `00_tabulator_shared.js`, `dff_column_picker.py`, `dff_service.py` và `renderer.py`.

## Permanent fix
- **Nút `Ẩn/hiện cột (k/N)` toàn diện (áp dụng cho cả màn hình tương lai)**:
  - Trên Tabulator & AG Grid có `saved_view_toolbar`: bắt buộc gọi `ReconTabulatorDFF.mountColumnPicker(controller, prefix, pickerBaseCols, allExtCols, opts)` để hiển thị nút `Ẩn/hiện cột (k/N)` ngay cả khi `allExtCols` rỗng.
  - Trên `dmc.Table`: dùng `table_column_picker(checkbox_group_id, base_cols=..., ext_cols=..., stored_map=...)` trong `app/ui/components/dff_column_picker.py` (giữ `dmc.CheckboxGroup` ẩn khi rỗng hoàn toàn để an toàn `CAND-UI-005`).
  - Giữ tối thiểu 1 cột dữ liệu hiển thị khi người dùng bỏ chọn hết; trong `reconcileColumns` (`00_tabulator_shared.js`), tự động cấp `widthGrow` dự phòng cho cột dữ liệu đầu tiên khi cột `growField` đang bị ẩn.
- **Thứ tự ưu tiên bất biến — Cột trong bảng trước, Cột mở rộng sau**:
  - Trong menu chọn cột: nhóm **`Cột trong bảng`** luôn nằm trên cùng, nhóm **`Cột mở rộng`** nằm dưới sau vạch ngăn cách.
  - Trên bảng dữ liệu: dùng `mergeLayoutWithAllColumns` (`00_tabulator_dff_ext.js`) và `resolve_visible_table_cols` (`dff_column_picker.py`) duy trì 4 vùng cố định `[Thao tác trái] → [Cột chuẩn trong bảng] → [Cột mở rộng ext__*] → [Mở rộng (dff_open) / Thao tác phải]`. Khi bật lại một cột chuẩn từng ẩn, cột đó quay về đúng vị trí tương đối trong vùng cột chuẩn, tuyệt đối không nhảy ra sau `ext__*`.
- **Cột `Mở rộng` độc lập & 100% trường `EXT` trong Modal**:
  - Làm giàu đủ 100% trường `EXT` (`get_all_published_ext_columns` + `enrich_rows_with_ext_columns`, gắn `default_visible = bool(f.show_in_list)`).
  - Cột `Mở rộng` (`field: "dff_open"` / `dff_open_cell_button`) luôn đứng độc lập, không gộp vào `Thao tác` hay menu `...`; Modal dựng từ `build_ext_form(..., ext_only=True)` luôn hiển thị đủ 100% trường `EXT` và ẩn tiêu đề `SEC_GENERAL` / `Ngữ cảnh ...`.

## Prevention checklist
- Khi thiết kế bất kỳ màn hình bảng mới nào có `saved_view_toolbar` hoặc bộ chọn cột (`table_column_picker`): bắt buộc dùng nhãn `Ẩn/hiện cột (k/N)`, truyền đầy đủ `pickerBaseCols` / `base_cols` (ưu tiên trước) cùng `extCols` (hiển thị sau).
- Luôn dùng `mergeLayoutWithAllColumns` / `resolve_visible_table_cols` để khi người dùng tắt rồi bật lại cột chuẩn, cột chuẩn vẫn đứng trước toàn bộ cột `ext__*`; đảm bảo `Khôi phục gốc` gọi `clearVisibilityOverrides`.
- Luôn tách cột `Mở rộng` độc lập khỏi cột `Thao tác` và kiểm tra `len(TableTh) == len(TableTd)` trên mọi tổ hợp ẩn/hiện của `dmc.Table`.

## Verification
- Chạy unit & guard tests: `uv run pytest tests/unit/test_table_column_visibility.py tests/unit/test_dff_core_shared.py tests/unit/test_dff_tab_pages.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py -v`
- Chạy Playwright E2E: `uv run pytest tests/e2e/test_cau_hinh_dff_e2e.py -v`
- Kết quả mong đợi: tất cả `PASSED`, `0` lỗi console/page/HTTP.

## Regression guard
- Automated future-screen guard `test_future_screen_guard_all_saved_view_and_table_pickers_support_all_columns` cùng bộ test tại `tests/unit/test_table_column_visibility.py` và E2E trình duyệt thật tại `tests/e2e/test_cau_hinh_dff_e2e.py`.

## Applicability
- **Áp dụng khi**: xây dựng mới hoặc nâng cấp bất kỳ màn hình bảng danh sách (Tabulator, `dmc.Table`, `dash-ag-grid`) nào có thanh quản lý View / ẩn hiện cột hoặc tích hợp Dynamic Form (`EXT_ATTRS`) trong ReconHub.
- **Không áp dụng khi**: màn hình chỉ có biểu mẫu đơn không có bảng danh sách (chỉ áp dụng quy tắc ẩn tiêu đề `SEC_GENERAL` và dựng đủ 100% trường `EXT` trên Tab).

## Related tasks and incidents
- Task liên quan: `119-table-column-visibility`, `117-dynamic-form-cau-hinh` (`2d188b4`), `116-dynamic-form-report-lovs` (`0e2d291`).
- Bài học liên quan: [UI-001](UI-001-avoid-duplicate-dash-page-registration.md).

## Change history
- 2026-12-05: Khởi tạo và kích hoạt `UI-006` ở Task `117-dynamic-form-cau-hinh` (`2d188b4`).
- 2026-12-05: Nâng cấp ở Task `119-table-column-visibility` — mở rộng nút thành `Ẩn/hiện cột (k/N)` cho toàn bộ cột bảng + cột mở rộng (ưu tiên cột trong bảng hiện trước, cột mở rộng hiện sau) trên cả 8 màn hình hiện hữu và đặt automated guard cho các màn hình phát sinh trong tương lai.
