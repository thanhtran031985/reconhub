# Source Index: `app/ui/components`

_File sinh tự động bởi `rebuild_index.py` — không sửa tay._

| Lesson | Status | Severity | Symbols | Title |
|---|---|---|---|---|
| [UI-007](../../../lessons/UI-007-clean-field-labels-without-sample-values.md) | `active` | medium | `dmc.TextInput`, `dmc.Select`, `dmc.Textarea`, `dmc.NumberInput`, `dmc.PasswordInput` | Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu |
| [UI-008](../../../lessons/UI-008-inline-switch-checkbox-vertical-center-alignment.md) | `active` | medium | `dmc.Switch`, `dmc.Checkbox`, `rh-inline-switch-cell` | Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn |
| [UI-011](../../../lessons/UI-011-modal-substructure-crud-db-persistence-and-sync-store.md) | `active` | high | `handle_wpm_apply_to_form`, `update_webhook_subscription`, `wpm-latest-template-store`, `_resolve_working_template` | Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ State 0ms cho Modal thiết kế cấu trúc con |
| [UI-012](../../../lessons/UI-012-avoid-large-dash-component-trees-layout-hashes.md) | `active` | high | `update_workspace_runtime`, `build_workspace_spec`, `renderWorkspace`, `handle_menu_action` | Tránh đưa hàng nghìn Dash component hoặc hàng trăm dmc.Menu vào layoutHashes gây treo Page Unresponsive |
| [UI-013](../../../lessons/UI-013-long-running-action-progress-indicator.md) | `active` | high | `handle_ocr_upload`, `handle_doc_review_actions`, `dcc.Upload`, `dmc.Progress`, `dmc.LoadingOverlay` | Mọi tác vụ xử lý lâu (upload, OCR, xử lý ảnh, export, đồng bộ) phải có Progress bar hoặc Spinner phản hồi tức thì |
| [UI-014](../../../lessons/UI-014-avoid-redundant-status-alerts-and-unify-toolbar-row.md) | `active` | medium | `load_ocr_doc_detail_view`, `render_approval_flow_tracker`, `dmc.Alert` | Không hiển thị banner/Alert diễn giải trạng thái thừa và giữ các nút thao tác chính cùng một hàng toolbar |
| [UI-015](../../../lessons/UI-015-prevent-pattern-matching-loop-and-preserve-store-flags.md) | `active` | high | `cb_step_inspector_sync`, `cb_policy_condition_builder`, `cb_refresh_rule_catalog`, `cb_sync_active_lock_controls`, `_operator_arity_changed` | Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa trên Canvas Dash |
