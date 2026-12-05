---
id: UI-006
title: Tách cột Mở rộng độc lập, bật/tắt cột DFF lúc chạy và dựng đủ 100% trường EXT trong Modal
status: active
severity: medium

scope:
  paths:
    - app/dynamic_form/**
    - app/ui/components/dff_*.py
    - app/ui/assets/*tabulator*.js
    - app/ui/pages/**
  symbols:
    - enrich_rows_with_ext_columns
    - get_all_published_ext_columns
    - buildDffOpenColumnDef
    - mountExtColumnPicker
    - dff_table_column_picker
    - extract_ext_form_spec
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - dash
  - dash-mantine-components
  - tabulator

error_signatures:
  - dff action cramped inside actions column
  - published ext field missing from runtime column picker
  - redundant Ngu canh section header inside dff modal

root_cause_categories:
  - dff-column-visibility-coupled-to-publish
  - action-column-overcrowding
  - designer-context-header-leaked-to-modal

provenance:
  source_type: task-review
  source_ref: 117-dynamic-form-cau-hinh
  discovered_in_branch: feat/117-dynamic-form-cau-hinh
  discovered_in_commit: 0e2d291
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/dynamic_form/dff_service.py
  - type: code
    ref: app/ui/assets/00_tabulator_dff_ext.js
  - type: code
    ref: app/ui/components/dff_column_picker.py
  - type: code
    ref: app/dynamic_form/renderer.py
  - type: test
    ref: tests/unit/test_dff_core_shared.py
  - type: test
    ref: tests/e2e/test_cau_hinh_dff_e2e.py
  - type: commit
    ref: 2d188b4

validity:
  last_verified_date: "2026-12-05"
  last_verified_branch: feat/118-codebase-audit-and-optimization
  last_verified_commit: 2d188b4
  expires_after_days: 180
  revalidate_when:
    - app/dynamic_form/dff_service.py
    - app/dynamic_form/renderer.py
    - app/ui/assets/00_tabulator_dff_ext.js
    - app/ui/components/dff_column_picker.py

usage:
  retrieved_count: 0
  applied_count: 1
  prevented_issue_count: 0
  failed_application_count: 0
  last_retrieved: null
  last_applied: "2026-12-05"
  last_result: applied_in_task_117

automation:
  regression_guard: tests/e2e/test_cau_hinh_dff_e2e.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-001
  quarantine_reason: null
---

# UI-006: Tách cột Mở rộng độc lập, bật/tắt cột DFF lúc chạy và dựng đủ 100% trường EXT trong Modal

## Context
Khi tích hợp Descriptive Flexfield (DFF — `EXT_ATTRS`) cho các màn hình bảng danh sách dùng Tabulator (`/templates`, `/batches`, `/report-models`, `/report-studio`) hoặc `dmc.Table` (`/data-sources`, `/lookups`), người dùng vừa cần xem nhanh một số cột mở rộng trên bảng, vừa cần mở Modal để nhập/xem đầy đủ toàn bộ các trường `EXT` đã phát hành.

## Symptoms
- Nhét nút mở Modal DFF vào chung cột `Thao tác` (`actions`) hoặc menu ba chấm (`...`) làm chật cụm icon nghiệp vụ (sửa, xóa, lưu trữ, kiểm tra kết nối) và dễ bị cắt khuất khi có Saved View cũ trong `localStorage`.
- Các trường `EXT` có `show_in_list=False` không thể bật xem nhanh trên bảng lúc chạy; muốn đổi mặc định hiện cột phải Unpublish toàn bộ biểu mẫu trong `/form-designer`.
- Bên trong Modal hoặc Tab `Thông tin mở rộng` xuất hiện dòng tiêu đề thừa kiểu `Ngữ cảnh Báo cáo Studio` / `Ngữ cảnh Data Source` lấy từ section mặc định `SEC_GENERAL` của Form Designer.

## Error signatures
- `dff action cramped inside actions column`
- `published ext field missing from runtime column picker`
- `redundant Ngu canh section header inside dff modal`

## Root cause
1. Cờ `show_in_list` của `FieldMeta` bị dùng làm bộ lọc cứng khi làm giàu dữ liệu dòng (`enrich_rows_with_ext_columns`) thay vì chỉ đóng vai trò `default_visible` cho bộ chọn cột phía người dùng, đồng thời bị khóa chỉnh sửa sau khi `PUBLISHED`.
2. Nút mở DFF bị ghép vào cột `actions` thay vì tách thành một cột độc lập có độ rộng cố định.
3. `extract_ext_form_spec` sao chép nguyên `show_title=True` của section `SEC_GENERAL` (`Ngữ cảnh ...`) sang biểu mẫu `EXT` hiển thị cho người dùng cuối.

## Why the previous approach failed
Lọc cứng theo `show_in_list` ở backend giúp giảm vài khóa trong JSON dòng nhưng buộc quản trị viên phải Unpublish/Publish lại mỗi khi người dùng muốn đối chiếu thêm một trường `EXT` trên lưới, đồng thời làm người dùng lầm tưởng trường không hiện trên bảng thì cũng biến mất hoặc bị khóa.

## Immediate workaround
Không dùng workaround cục bộ trên từng trang; xử lý tập trung tại `dff_service.py`, `00_tabulator_dff_ext.js`, `dff_column_picker.py` và `renderer.py`.

## Permanent fix
- **Làm giàu đủ 100% trường `EXT` đã phát hành**: `get_all_published_ext_columns` và `enrich_rows_with_ext_columns` trong `app/dynamic_form/dff_service.py` luôn định dạng giá trị cho mọi trường `EXT` đang hoạt động (phân giải nhãn LOV một lượt O(N)), gắn cờ `default_visible = bool(f.show_in_list)`.
- **Cột `Mở rộng` độc lập**: dùng `buildDffOpenColumnDef` (`field: "dff_open"`, rộng `84px`) trên Tabulator và `dmc.TableTh("Mở rộng")` + `dff_open_cell_button` trên `dmc.Table`; tuyệt đối không đặt nút/mục DFF trong cột `Thao tác` hay menu `...`. Cột `Mở rộng` luôn hiện khi `has_dff=True` (kể cả khi ẩn `0/N` cột xem nhanh) và Modal luôn hiển thị đủ 100% trường `EXT`.
- **Bộ chọn `Cột mở rộng (k/N)` lúc chạy & gạt trực tiếp khi Published**: gắn `mountExtColumnPicker` (`00_tabulator_dff_ext.js`) cho Tabulator và `dff_table_column_picker` (`app/ui/components/dff_column_picker.py`, luôn giữ `dmc.CheckboxGroup` ẩn khi rỗng để an toàn `CAND-UI-005`) lưu cấu hình theo từng bảng trong `localStorage` và khôi phục về `default_visible` khi bấm `Khôi phục gốc`. Trong `/form-designer`, dùng `dmc.Switch` `Mặc định hiện cột trên bảng` cho phép cập nhật trực tiếp cả khi đang `PUBLISHED` qua `repository.update_field_show_in_list`.
- **Ẩn tiêu đề section ngữ cảnh mặc định**: `extract_ext_form_spec` tự động đặt `show_title=False` cho section `SEC_GENERAL` hoặc nhãn bắt đầu bằng `Ngữ cảnh ` để Modal/Tab gọn sạch.

## Prevention checklist
- Khi gắn DFF cho màn hình bảng mới (Tabulator hoặc `dmc.Table`), luôn dùng cột `Mở rộng` độc lập (`buildDffOpenColumnDef` / `dff_open_cell_button`), không thêm icon DFF vào cột `Thao tác` hay menu `...`.
- Truyền danh sách đầy đủ `get_all_published_ext_columns(entity_code)` xuống bộ chọn `Cột mở rộng (k/N)` để người dùng chủ động bật/tắt cột lúc chạy, đồng thời đảm bảo `Khôi phục gốc` xóa override trong `localStorage`.
- Với `dmc.Table`, dùng pattern-matching ID cho `dff_table_column_picker` và kiểm tra điều kiện không đổi tập cột trước khi ghi `dcc.Store` để tránh vòng lặp callback hoặc lỗi `CAND-UI-005`.
- Đảm bảo Modal/Tab DFF dựng từ `build_ext_form(..., ext_only=True)` luôn hiển thị đủ 100% trường `EXT` đã đặt trên canvas và không hiện tiêu đề thừa `Ngữ cảnh ...`.

## Verification
- Chạy unit test: `uv run pytest tests/unit/test_dff_core_shared.py tests/unit/test_dff_tab_pages.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py -v`
- Chạy Playwright E2E: `uv run pytest tests/e2e/test_cau_hinh_dff_e2e.py -v`
- Kết quả mong đợi: tất cả `PASSED`, `0` lỗi console/page/HTTP.

## Regression guard
- Unit tests tại `tests/unit/test_dff_core_shared.py`, `tests/unit/test_dff_recon_tables.py`, `tests/unit/test_dff_report_tables.py`, `tests/unit/test_dff_tab_pages.py` và kiểm thử trình duyệt thật tại `tests/e2e/test_cau_hinh_dff_e2e.py`.

## Applicability
- **Áp dụng khi**: tích hợp hoặc mở rộng Dynamic Form (DFF — `EXT_ATTRS`) cho bất kỳ màn hình danh sách (Tabulator, `dmc.Table`, `dash-ag-grid`) hoặc Modal/Tab cấu hình nào trong ReconHub.
- **Không áp dụng khi**: màn hình chỉ có biểu mẫu đơn không có bảng danh sách (chỉ áp dụng quy tắc ẩn tiêu đề `SEC_GENERAL` và dựng đủ 100% trường `EXT` trên Tab).

## Related tasks and incidents
- Task liên quan: `117-dynamic-form-cau-hinh`, `116-dynamic-form-report-lovs` (`0e2d291`).
- Bài học liên quan: [UI-001](UI-001-avoid-duplicate-dash-page-registration.md).

## Change history
- 2026-12-05: Khởi tạo và kích hoạt `UI-006` từ phản hồi duyệt giao diện thực tế ở Task `117-dynamic-form-cau-hinh`, cập nhật xác minh commit `2d188b4` ở Task `118`.
