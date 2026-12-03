# Checklist kiểm thử — 113-semantic-viewer-sql-chart-layout

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `113-semantic-viewer-sql-chart-layout`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Tab `SQL thực hiện` (ADMIN) cho báo cáo `SEMANTIC_MODEL` | Trả về đúng SQL thực thi theo `page_size` của run (`50`/`100`/`200`), kèm `count_sql` và `paged_sql`, không còn `FETCH FIRST 500 ROWS ONLY` của bản preview | ✅ |
| **TC-FN-02** | Bảo mật tab `SQL thực hiện` | Người dùng không phải ADMIN không thấy tab `SQL thực hiện` và gọi `get_run_sql` bị chặn `FORBIDDEN`; ADMIN chỉ thấy tên bind, không lộ giá trị | ✅ |
| **TC-FN-03** | Tách Chart (`BAR`/`LINE`) sang Modal riêng via nút/badge **Biểu đồ** | Bảng dữ liệu chính không lẫn Chart; nút **Biểu đồ** (`#viewer-chart-open-btn`) kèm badge số lượng mở `#viewer-chart-modal` hiển thị biểu đồ đầy đủ | ✅ |
| **TC-FN-04** | Phân trang & đổi cỡ trang `50/100/200` trên visual `TABLE` | Chọn cỡ trang hoặc bấm chuyển trang cập nhật dữ liệu trang mới của `TABLE` từ máy chủ đúng tổng số dòng, không hiện banner cắt ngắn giả | ✅ |
| **TC-FN-05** | Hồi quy báo cáo truyền thống (`CUSTOM_SQL` / `VIEW` / `TABLE` như `/reports/15`) | Chạy, phân trang, đổi cỡ trang, `Chạy ngầm`, `Xuất Excel`, xem SQL vẫn hoạt động nguyên vẹn | ✅ |
| **TC-FN-06** | Thống nhất `Chạy ngầm` + `Xuất Excel` (bỏ CSV) cho `SEMANTIC_MODEL` | Báo cáo `SEMANTIC_MODEL` có bảng/KPI hiển thị switch `Chạy ngầm` + nút `Xuất Excel` giống `/reports/15`, không còn nút `Xuất CSV` và không có nút xuất trên Chart | ✅ |
| **TC-FN-07** | Header cột đúng tên tiếng Việt trên `/reports/15` và `/reports/16` | `CUSTOM_SQL` fallback từ nhãn Title Case cũ (`Invoice No`) sang `DB_COLUMN_MAPPING` (`Số hóa đơn`); `SEMANTIC_MODEL` lấy `DISPLAY_NAME` / `DB_COLUMN_MAPPING` (`Số hóa đơn`, `NGÀY HÓA ĐƠN EDIT`) | ✅ |
| **TC-FN-08** | Bảng Tabulator + Saved Views giống `/batches` | Bảng trên `/reports/<id>` hỗ trợ kéo-thả cột, co giãn độ rộng, lọc trên header, lưu/chọn/đặt mặc định/đặt lại/xóa Template cá nhân vào `localStorage` | ✅ |
| **TC-FN-09** | Lưu nháp Report Studio chỉ hiện notification | Bấm `Lưu nháp` trên `/report-studio/<id>` luôn hiện toast thành công/lỗi, không bật `#rs-stale-modal` | ✅ |
| **TC-FN-10** | Tách Matrix/KPI/Chart sang nút bên trái & Modal; Matrix dùng Tabulator | Template có `TABLE` chỉ render `TABLE` trong tab `Kết quả`; `BAR`/`LINE`, `MATRIX`, `KPI` nằm bên trái cạnh `"Kết quả"` và mở trong Modal; nếu không có `TABLE`, visual đầu tiên lên tab `Kết quả`; `MATRIX` render qua Tabulator (`#viewer-matrix-modal` tách `modalTable`) | ✅ |
| **TC-FN-11** | Dữ liệu Matrix & Chart đầy đủ theo filter (không cắt 200 / 50×20) | `MATRIX`/`BAR`/`LINE` tải toàn bộ dòng khớp bộ lọc (`> 200` dòng, Matrix `> 20` cột), SQL debug không có `LIMIT 200`/`500`, không hiện banner `"Kết quả đã bị cắt ngắn"` | ✅ |
| **TC-FN-12** | Xuất Excel riêng cho từng Chart, Matrix, KPI & tất cả báo cáo | Mọi thẻ visual trong `#viewer-chart-modal`, `#viewer-matrix-modal`, `#viewer-kpi-modal` (qua `_wrap_modal_visual_card`) và header `#viewer-export-controls` trên mọi loại báo cáo đều có nút `Xuất Excel` hoạt động qua `now` và `background` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Đồng bộ layout `/reports/<id>` giữa `SEMANTIC_MODEL` và `CUSTOM_SQL` | Thanh tiêu đề Kết quả hiển thị `50/100/200 dòng/trang`, `Chạy ngầm`, `Xuất Excel`, nút `Biểu đồ` (khi có Chart) và thanh `saved_view_toolbar` nhất quán | ✅ |
| **TC-UI-02** | Desktop `1440×900`, `1366×768` (Light & Dark) và Mobile `390×844` | Không tràn ngang ở mọi viewport; Dark Mode đồng bộ cho Tabulator & Modal; mobile hiển thị bảng dữ liệu đầy đủ | ✅ |
| **TC-UI-03** | Zero console/page/HTTP 5xx errors | Mở `/reports/<id>`, bấm Xem báo cáo, mở Chart Modal, chuyển tab SQL, xuất Excel đều 0 lỗi JS/HTTP 5xx | ✅ |
| **TC-UI-04** | Canh phải cột tiền + Cấu hình Tiêu đề & Canh lề trên Studio + Modal Chart không scroll | Cột tiền mặc định canh phải trên Tabulator & Excel; Studio sửa được Tiêu đề cột & Canh lề và ưu tiên hơn mặc định; `#viewer-chart-modal` dùng `dmc.Stack`, không còn div `overflowY: auto` tạo scroll thừa | ✅ |
| **TC-UI-05** | Nút visual phụ nằm bên trái & card Tham số gọn cỡ `xs` | Nút `Biểu đồ`, `Bảng xoay chiều`, `Chỉ số KPI` nằm trong `#viewer-left-header-group` cạnh `"Kết quả"`; control trong `Tham số báo cáo` và nút `Xem báo cáo` dùng `size="xs"` bằng `Xuất Excel` | ✅ |
| **TC-UI-06** | Cuộn ngang khi Matrix/Chart rộng hơn khung nhìn | Matrix Tabulator cuộn ngang khi nhiều cột (`fitDataStretch`), Chart `> 16` danh mục trục X có thanh cuộn ngang (`overflowX: auto`, `overflowY: hidden`) | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (207 file) | ✅ |
| **TC-REG-03** | `uv run poe memory-check` | Validator & index freshness đạt | ✅ |
| **TC-REG-04** | Data Model + Studio + Viewer + Export unit tests | `262/262` tests xanh (gồm `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_report_studio_params_lov.py`, `test_report_studio_persistence.py`, `test_report_studio_ui.py`, `test_report_viewer_semantic.py`, `test_report_export_visual.py`, `test_page_report_viewer.py`, `test_task95_lookup_mapping.py`, `test_page_registry_guard.py`) | ✅ |
| **TC-REG-05** | E2E Playwright (`test_report_studio_e2e.py` & `test_shared_lov_e2e.py`) | `2/2` PASSED ở `1440×900` Light/Dark, `1366×768`, `390×844` | ✅ |
| **TC-REG-06** | Kiểm chứng Bước 6 (Viewer UI + Export Visual + Static + E2E) | `98/98` Viewer unit tests + `13/13` Export visual tests + `2/2` Playwright E2E + `ruff`/`mypy`/`security-check`/`memory-check` PASSED | ✅ |
| **TC-REG-07** | Kiểm chứng Bước 7 (Viewer + Studio + Export + Static + E2E) | `180/180` unit tests (`test_report_viewer_*`, `test_report_export_visual.py`, `test_report_studio_*`, `test_page_registry_guard.py`) + `102/102` re-verify Viewer/Export sau bổ sung Matrix/All-report Export + `2/2` Playwright E2E + `ruff`/`mypy`/`security-check`/`memory-check` PASSED | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Kiểm soát RLS & SQL guard | SQL sinh ra qua `check_report_sql` và giữ nguyên áp dụng RLS theo người chạy | ✅ |
