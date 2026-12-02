# Tiến độ — Task 110

Trạng thái: ✅

- 01/12/2026: user duyệt hướng đổi sang Tabulator giống /templates (cách A).
  Khảo sát mẫu /templates + /batches, viết task.md + plan.md, tạo nhánh
  `feat/110-report-centers-tabulator` từ `61345cd`.
- 01/12/2026: bước 1 — baseline full suite trên 61345cd: **20 failed, 2499
  passed, 1 skipped** (ghi `~/workspace/task110-baseline-failures.txt`,
  trùng hệt baseline 109f). Tests-first: 2 file mới
  (`tests/unit/test_report_center_export.py`,
  `tests/unit/test_report_centers_tabulator.py`) — đỏ (13 failed, 1 passed,
  5 errors do module export chưa có; chỉ test toolbar dùng chung đã xanh).
- 01/12/2026: bước 2 — /report-models sang Tabulator xong (JS mới
  `report_models_tabulator.js`, bỏ AG Grid + command bar, header thêm
  refresh + menu "Xuất danh sách", trigger Store cho action, export/email
  callbacks). Test export 12/12 xanh; test wiring models 4/4 xanh.
- 01/12/2026: bước 3 — /report-studio sang Tabulator xong (JS mới
  `report_studio_tabulator.js`, thêm filter Semantic Model qua
  `model_options`, export/email có `model_code`). Test wiring rs
  (grid action + refresh/retry) xanh; toàn bộ 4 file test liên quan
  (export + wiring + 2 file page cũ đã cập nhật) **65 passed**.
- 01/12/2026: bước 4 — gộp trong bước 2/3: menu "Xuất danh sách"
  Excel/Word/PDF/Email cho cả 2 trang (engine + service
  `report_center_export.py`, hidden input đồng bộ filter).
- 01/12/2026: bước 5 — dọn code chết xong: xóa 4 renderer AG Grid khỏi
  `dashAgGridFunctions.js`, `STATUS_OPTIONS` cả 2 trang,
  `_load_model_filter_options` (Studio Center); grep xác nhận 0 tham chiếu
  còn lại (`handle_center_filter_or_refresh`, `rm-center-ds-filter`,
  `has_filter`, `_grid_column_defs` của 2 Center đều đã sạch).
- 01/12/2026: bước 6 — cổng kiểm tra xong: typecheck + lint +
  security-check 6/6 + schema-introspect --check đều xanh (sau khi fix 1 lỗi
  type annotation + 2 lỗi lint ở code mới); full suite **20 failed, 2520
  passed, 1 skipped** — diff fail list rỗng so với baseline bước 1 (+21 test
  mới); live check `~/workspace/check-110.py` (port 8155) **ALL PASS 27
  checks** — /templates, 2 Center ở 1440×900 và 1366×768 (toolbar Saved
  Views, header filter từng cột, menu Thao tác nổi, drawer/modal, lưu view +
  tải lại, export Excel cả 2 trang, 0 console/page error).
- 01/12/2026: parent review — sửa tên view mặc định trong 2 file JS mới
  (`"Template cá nhân"` sao từ /templates → `"View cá nhân"`, test tĩnh đỏ →
  xanh); chạy lại độc lập: 4 file unit liên quan 65 passed, typecheck (196
  file) + lint + security-check 6/6 + schema-introspect --check sạch, full
  suite 20 failed/2520 passed trùng hệt baseline (diff rỗng), live check
  check-110.py ALL PASS.
- 02/12/2026: Đóng task chính thức — kiểm chứng lại `typecheck` (196 file), `lint`, `security-check` 6/6, `schema-introspect --check` sạch; 131 unit test (109+110) passed; `tests/e2e/test_report_studio_e2e.py` 1 passed. Cập nhật `README.md` và `progress.md` sang ✅.
