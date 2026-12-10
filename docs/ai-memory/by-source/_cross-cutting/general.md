# Source Index: `_cross-cutting/general`

_File sinh tự động bởi `rebuild_index.py` — không sửa tay._

| Lesson | Status | Severity | Symbols | Title |
|---|---|---|---|---|
| [SEC-001](../../lessons/SEC-001-lock-active-config-mutations-and-safe-integrity-checks.md) | `active` | high | `update_approval_policy`, `delete_approval_policy`, `act_on_approval_step`, `_is_policy_editable` | Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI và tránh khóa chết khi kiểm tra SHA-256 |
| [UI-006](../../lessons/UI-006-dff-table-standalone-column-and-runtime-picker.md) | `active` | medium | `enrich_rows_with_ext_columns`, `get_all_published_ext_columns`, `buildDffOpenColumnDef`, `mountColumnPicker`, `mergeLayoutWithAllColumns`, `table_column_picker`, `extract_ext_form_spec` | Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT |
| [UI-009](../../lessons/UI-009-prefer-tabulator-for-tabular-data.md) | `active` | medium | `ReconTabulatorShared`, `ensureTabulator`, `Tabulator` | Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng |
| [UI-015](../../lessons/UI-015-prevent-pattern-matching-loop-and-preserve-store-flags.md) | `active` | high | `cb_step_inspector_sync`, `cb_policy_condition_builder`, `cb_refresh_rule_catalog`, `cb_sync_active_lock_controls`, `_operator_arity_changed` | Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa trên Canvas Dash |
