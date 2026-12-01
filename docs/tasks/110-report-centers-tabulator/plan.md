# Plan — Task 110: /report-models + /report-studio sang Tabulator giống /templates

Base: `feat/109-report-studio-viewer` @ `61345cd` (đã gồm follow-up 109).
Nhánh: `feat/110-report-centers-tabulator`. Không migration, không đổi schema.

## Mẫu tham chiếu (đã khảo sát 01/12/2026)

- `/templates` (`app/ui/pages/templates.py`): `page_header` (Làm mới + menu
  "Xuất danh sách" + Import JSON + CTA) → `saved_view_toolbar("tmpl")` →
  Tabulator (`tmpl-tabulator-table` + Store `tmpl-tabulator-ready-data` +
  clientside callback gọi `window.templatesTabulator.init(...)`).
- JS mỗi trang một file riêng: `templates_tabulator.js` (778 dòng),
  `batches_tabulator.js` (561 dòng) — `init(containerId, rows, isAdmin)` +
  `saveCurrentView/saveNewView/setDefaultView/resetToDefault` +
  `triggerRowAction` qua `dash_clientside.set_props` lên trigger Store.
- Views lưu **localStorage** (theo storageKey từng trang), không backend.
- `saved_view_toolbar(prefix)` là component dùng chung (đã dùng cho
  /templates và /report-runs) — tái dùng với prefix `"rm"` / `"rs"`.
- Export danh sách là server-side (`app/services/template_export_import.py`:
  `export_templates_list_excel/docx/pdf` + `build_templates_list_*`); bộ lọc
  hiện tại đồng bộ từ Tabulator về Dash qua hidden input
  (`tmpl-filter-search` / `tmpl-filter-status`) để phục vụ Export/Email.
- Cột Thao tác ở /templates là menu nổi (nút ⋯ → `openFloatingMenu`).

## Các bước

### Bước 1 — Baseline + tests-first cho phần giữ nguyên
- Ghi baseline full-suite failures trên `61345cd` vào
  `~/workspace/task110-baseline-failures.txt`.
- Viết test mới (đỏ trước): export service cho danh sách model/report
  (Excel/Word/PDF theo đúng cột hiển thị + đúng bộ lọc search/status);
  test tĩnh cho wiring clientside (toolbar prefix `rm`/`rs`, init đúng
  container, trigger Store đúng shape của `handle_grid_action` hiện có).

### Bước 2 — /report-models sang Tabulator
- JS mới `app/ui/assets/report_models_tabulator.js` theo mẫu
  `templates_tabulator.js`: cột Mã mô hình / Tên / Fact-Dim-Rel / Phiên bản /
  Trạng thái (badge) / Cập nhật + cột Thao tác menu nổi (Mở Studio, Nhân bản,
  Impact, Lưu trữ); header filter: text cho Mã/Tên, select cho Trạng thái;
  sort + phân trang như /templates.
- Page `app/ui/pages/report_models.py`: bỏ AG Grid (`_grid_column_defs`,
  `render_models_body` phần grid, `command_bar`) → `page_header` (thêm nút
  Làm mới + menu "Xuất danh sách") + `saved_view_toolbar("rm")` + div
  `rm-tabulator-table` + Store `rm-tabulator-ready-data` + clientside
  callback init (mẫu `templates.py` + `batch_defs.py`).
- Giữ nguyên: `models_to_grid_rows` (đưa rows cho Tabulator),
  `list_models` service, modals Tạo/Nhân bản/Lưu trữ + impact drawer,
  `handle_grid_action` (JS `triggerRowAction` bắn đúng shape trigger Store
  hiện có — không đổi callback).
- Trạng thái loading/error/empty giữ dạng như /templates (skeleton, alert +
  Thử lại, empty state + CTA).

### Bước 3 — /report-studio sang Tabulator (làm tương tự bước 2)
- JS mới `app/ui/assets/report_studio_tabulator.js`, prefix `"rs"`; cột Mã báo
  cáo / Tên / Semantic Model / Phiên bản / Visual / Trạng thái + Thao tác
  (Mở Designer, Nhân bản, Impact, Lưu trữ, Phát hành); header filter thêm
  select Semantic Model.
- Page `app/ui/pages/report_studio_center.py`: tương tự bước 2, giữ nguyên
  `studio_reports_to_grid_rows`, modals Tạo/Nhân bản/Lưu trữ/Phát hành +
  impact drawer, `handle_grid_action`.

### Bước 4 — Menu "Xuất danh sách" cho 2 trang
- Service mới theo mẫu `template_export_import.py`: export danh sách model /
  report ra Excel/Word/PDF theo đúng cột hiển thị + đúng bộ lọc hiện tại
  (đồng bộ filter Tabulator về Dash qua hidden input, đúng cơ chế
  `tmpl-filter-search`/`tmpl-filter-status` của /templates); mục Email dùng
  chung đường gửi của /templates.
- Header mỗi trang thêm menu "Xuất danh sách" (Excel/Word/PDF/Email) +
  nút Làm mới; bỏ nút Làm mới khỏi command bar (command bar đã bỏ ở bước 2/3).

### Bước 5 — Dọn code chết
- Xóa 4 cell renderer chỉ dùng cho 2 Center khỏi
  `app/ui/assets/dashAgGridFunctions.js` (`rmModelStatusCell`,
  `rmModelActionsCell`, `rsStudioStatusCell`, `rsStudioActionsCell`) nếu
  không còn trang nào dùng; xóa `_grid_column_defs` AG Grid +
  `filter_models`/`filter_studio_reports` + callback lọc Dash-side đã thay
  bằng lọc client-side của Tabulator (chỉ xóa khi đã chắc không còn tham
  chiếu — kiểm tra bằng grep trước khi xóa).

### Bước 6 — Kiểm chứng
- Targeted tests: unit 2 trang + export service + e2e liên quan.
- Typecheck (194 file) + lint + security-check + schema-introspect --check.
- Full suite so với baseline bước 1 (diff fail list phải rỗng).
- Live check Playwright mới `~/workspace/check-110.py` (port 8155): mở
  /templates, /report-models, /report-studio ở 1440×900 và 1366×768 —
  so sánh trực quan (toolbar Saved Views, header filter, menu Thao tác nổi,
  menu Xuất); đổi view + tải lại trang (view còn lưu); export Excel tải
  được; bấm action trong menu nổi mở đúng modal/drawer; 0 console/page error.

## Thay đổi hành vi cần user biết (đã nêu khi trình plan)

- Ô tìm kiếm chung (tìm mã hoặc tên) + Select trạng thái/model ở command bar
  đổi thành lọc từng cột trong header lưới (Mã, Tên, Trạng thái, Model...),
  giống /templates.
- Dãy nút Thao tác dài trên mỗi dòng đổi thành 1 nút ⋯ mở menu nổi.
- Không còn Import JSON (riêng template, không mang sang).

## Không làm

- Không đổi Designer, Model Studio, Viewer, service/callback lọc (trừ export
  mới), phân quyền/menu, schema/migration.
- Không đổi /templates hay /batches (chỉ tái dùng component/JS mẫu của chúng).
