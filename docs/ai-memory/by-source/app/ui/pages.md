# Source Index: `app/ui/pages`

_File sinh tự động bởi `rebuild_index.py` — không sửa tay._

| Lesson | Status | Severity | Symbols | Title |
|---|---|---|---|---|
| [UI-001](../../../lessons/UI-001-avoid-duplicate-dash-page-registration.md) | `active` | high | `dash.register_page` | Không import trực tiếp giữa các module trang Dash trong app/ui/pages |
| [UI-006](../../../lessons/UI-006-dff-table-standalone-column-and-runtime-picker.md) | `active` | medium | `enrich_rows_with_ext_columns`, `get_all_published_ext_columns`, `buildDffOpenColumnDef`, `mountColumnPicker`, `mergeLayoutWithAllColumns`, `table_column_picker`, `extract_ext_form_spec` | Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT |
| [UI-007](../../../lessons/UI-007-clean-field-labels-without-sample-values.md) | `active` | medium | `dmc.TextInput`, `dmc.Select`, `dmc.Textarea`, `dmc.NumberInput`, `dmc.PasswordInput` | Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu |
| [UI-008](../../../lessons/UI-008-inline-switch-checkbox-vertical-center-alignment.md) | `active` | medium | `dmc.Switch`, `dmc.Checkbox`, `rh-inline-switch-cell` | Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn |
| [UI-009](../../../lessons/UI-009-prefer-tabulator-for-tabular-data.md) | `active` | medium | `ReconTabulatorShared`, `ensureTabulator`, `Tabulator` | Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng |
| [UI-010](../../../lessons/UI-010-inner-card-scroll-grid-minmax-and-e2e-scroll-verify.md) | `active` | high | `grid-template-rows`, `overflow-y`, `scrollHeight`, `scrollTop` | Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử thực tế scrollTop của từng card nội bộ khi có nhiều phần tử |
| [UI-011](../../../lessons/UI-011-modal-substructure-crud-db-persistence-and-sync-store.md) | `active` | high | `handle_wpm_apply_to_form`, `update_webhook_subscription`, `wpm-latest-template-store`, `_resolve_working_template` | Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ State 0ms cho Modal thiết kế cấu trúc con |
| [UI-012](../../../lessons/UI-012-avoid-large-dash-component-trees-layout-hashes.md) | `active` | high | `update_workspace_runtime`, `build_workspace_spec`, `renderWorkspace`, `handle_menu_action` | Tránh đưa hàng nghìn Dash component hoặc hàng trăm dmc.Menu vào layoutHashes gây treo Page Unresponsive |
| [UI-013](../../../lessons/UI-013-long-running-action-progress-indicator.md) | `active` | high | `handle_ocr_upload`, `handle_doc_review_actions`, `dcc.Upload`, `dmc.Progress`, `dmc.LoadingOverlay` | Mọi tác vụ xử lý lâu (upload, OCR, xử lý ảnh, export, đồng bộ) phải có Progress bar hoặc Spinner phản hồi tức thì |
