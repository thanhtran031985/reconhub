# 119-table-column-visibility — Ẩn/hiện toàn bộ cột trên bảng (ưu tiên cột bảng trước, cột mở rộng sau)

- Mã: `TASK_119_TABLE_COLUMN_VISIBILITY`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 101, 110, 117, 118 - Nhánh git: feat/119-table-column-visibility Nâng cấp chức năng ẩn/hiện cột trên bảng (hiện đang giới hạn ở nút `Cột mở rộng (k/N)` chỉ cho chọn các trường mở rộng `EXT`) thành chức năng **`Ẩn/hiện cột (k/N)`** áp dụng cho **tất cả các cột dữ liệu** trên toàn bộ các màn hình có chức năng này:

# 119-table-column-visibility — Ẩn/hiện toàn bộ cột trên bảng (ưu tiên cột bảng trước, cột mở rộng sau)

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 101, 110, 117, 118
- Nhánh git: feat/119-table-column-visibility

## Mục tiêu
Nâng cấp chức năng ẩn/hiện cột trên bảng (hiện đang giới hạn ở nút `Cột mở rộng (k/N)` chỉ cho chọn các trường mở rộng `EXT`) thành chức năng **`Ẩn/hiện cột (k/N)`** áp dụng cho **tất cả các cột dữ liệu** trên toàn bộ các màn hình có chức năng này:
1. **Đổi tên nút phù hợp với phạm vi mới**: đổi nhãn từ `Cột mở rộng (k/N)` sang **`Ẩn/hiện cột (k/N)`** (icon `lucide:columns-3`), luôn hiển thị trên thanh công cụ ngay cả khi màn hình chưa có trường mở rộng `EXT` nào được phát hành (`N_ext = 0`).
2. **Cho phép ẩn/hiện tất cả các cột dữ liệu** (gồm cả các cột chuẩn của bảng và các cột mở rộng `ext__*`), giữ cố định các cột thao tác cấu trúc (`Thao tác` / `Hành động`, `Mở rộng`) và bảo vệ tối thiểu 1 cột định danh chính không bị ẩn trắng bảng.
3. **Thứ tự ưu tiên nhất quán ("cột trong bảng trước, cột mở rộng sau")**:
   - Trong menu chọn cột: nhóm **`Cột trong bảng`** hiển thị ở trên cùng theo đúng thứ tự chuẩn của bảng; nhóm **`Cột mở rộng`** (nếu có) hiển thị phía dưới sau đường phân cách.
   - Trên bảng dữ liệu (mặc định, khi bật/tắt lại cột, hoặc khi đồng bộ Saved View): toàn bộ các cột chuẩn của bảng đang bật **luôn đứng trước** các cột mở rộng `ext__*` đang bật; khi bật lại một cột chuẩn từng ẩn, cột đó quay về đúng vị trí tương đối trong vùng cột chuẩn (không bị đẩy xuống sau cột mở rộng).
4. **Đồng bộ đầy đủ trên tất cả các màn hình có chức năng ẩn/hiện cột & thanh Saved Views**:
   - Nhóm Tabulator + DFF + Saved Views (4 màn): `/report-studio`, `/report-models`, `/templates`, `/batches`.
   - Nhóm `dmc.Table` + DFF (2 màn): `/data-sources` (tab Nguồn đối soát), `/lookups` (bảng Lookup Code cột phải).
   - Nhóm thanh công cụ Saved Views dùng chung `saved_view_toolbar` còn lại (2 màn): `/reports/<id>` (Tabulator Xem báo cáo) và `/report-runs` (chuyển hẳn từ AG Grid sang Tabulator Interactive Grid đồng bộ 100% với các trang còn lại).

## Phạm vi
- Shared JS runtime: `app/ui/assets/00_tabulator_shared.js`, `app/ui/assets/00_tabulator_dff_ext.js` và các controller `report_studio_tabulator.js`, `report_models_tabulator.js`, `templates_tabulator.js`, `batches_tabulator.js`, `viewer_tabulator.js`, `report_runs_views.js`.
- Shared Python component: `app/ui/components/dff_column_picker.py` (mở rộng hỗ trợ `base_cols` + `ext_cols`, đổi nhãn nút sang `Ẩn/hiện cột (k/N)`, thao tác nhanh `Hiện tất cả` / `Mặc định`).
- Các trang UI: `app/ui/pages/data_sources.py`, `app/ui/pages/lookups.py`, `app/ui/pages/form_designer.py` (cập nhật mô tả hướng dẫn nút `Ẩn/hiện cột`).
- Cập nhật bài học `UI-006` trong `docs/ai-memory/` để đồng bộ hợp đồng mới sau khi nghiệm thu.
- Unit tests + Playwright E2E tests kiểm chứng ẩn/hiện cột chuẩn + cột mở rộng, thứ tự ưu tiên cột bảng trước — cột mở rộng sau, lưu/khôi phục gốc và responsive 1440×900 / 1366×768.

## Ngoài phạm vi
- Thay đổi schema cơ sở dữ liệu `RECON_APP` hoặc luồng lưu dữ liệu của `GenericSaveService`.
- Thêm thanh Saved Views mới vào các bảng nhỏ nội bộ trong Modal/Wizard (như bảng preview bước 4 wizard hoặc bảng nhỏ trên Dashboard).

## Thiết kế
- `designs/components/DataGrid`
- `designs/components/Button`
- `designs/components/Screen02-Templates`
- `designs/components/Screen08-DataSources`
- `designs/components/Screen12-Lookups`
- `designs/components/Screen13-BatchRun`
- `designs/components/Screen16-DynamicReporting`
- Phong cách Fluent Compact (`height: 28px`, `font-size: 12px`, không dùng hex cứng ngoài CSS token, hỗ trợ Light/Dark mode).

## Spec liên quan
- `docs/specs/05_services_pages.md`
- `docs/tasks/101-interactive-grid/task.md`
- `docs/tasks/110-report-centers-tabulator/task.md`
- `docs/tasks/117-dynamic-form-cau-hinh/task.md`
- Bài học AI Memory: `UI-001`, `UI-006` (`docs/ai-memory/lessons/`).

## Quyết định kiến trúc
- Dùng chung một cơ chế phân vùng cột 4 vùng (`[Cột thao tác trái] → [Cột chuẩn trong bảng] → [Cột mở rộng ext__*] → [Cột Mở rộng dff_open / Thao tác phải]`) để đảm bảo cột chuẩn trong bảng luôn đứng trước cột mở rộng trong mọi thao tác bật/tắt và sắp xếp.
- Tự động tương thích ngược dữ liệu `localStorage` cũ (`reconhub_dff_vis_<prefix>`) để không làm mất cấu hình ẩn/hiện cột mở rộng người dùng đã chọn trước đó.
- Khi cột co giãn chính (`growField`, ví dụ `name`) bị người dùng ẩn trên Tabulator `fitColumns`, tự động chuyển `widthGrow` sang cột dữ liệu đầu tiên đang hiển thị để bảng không bị hở khoảng trắng bên phải.
- Giữ cố định cột `Thao tác` / `Hành động` và `Mở rộng` (`dff_open`), đồng thời giữ tối thiểu 1 cột dữ liệu hiển thị khi người dùng bỏ chọn hoặc bấm ẩn nhanh.

## Các bước
### Bước 1 — Nâng cấp bộ chọn `Ẩn/hiện cột` dùng chung cho Tabulator, AG Grid & `dmc.Table`
- Làm: Mở rộng `00_tabulator_shared.js`, `00_tabulator_dff_ext.js` và `app/ui/components/dff_column_picker.py` để hỗ trợ đầy đủ cả nhóm `Cột trong bảng` (ưu tiên trước) và `Cột mở rộng` (hiển thị sau), đổi nhãn nút thành `Ẩn/hiện cột (k/N)`, bảo toàn `widthGrow` khi ẩn cột tên chính và tương thích ngược `localStorage`.
- Test viết trước: `tests/unit/test_table_column_visibility.py` (kiểm tra logic phân giải hiển thị cột chuẩn + cột mở rộng, thứ tự ưu tiên cột bảng trước — cột mở rộng sau, giữ tối thiểu 1 cột, component `dff_column_picker.py` và kiểm tra hợp đồng JS).
- Kiểm tra: `uv run pytest tests/unit/test_table_column_visibility.py tests/unit/test_dff_core_shared.py tests/unit/test_ui_hygiene_guards.py -v` → toàn bộ PASS.

### Bước 2 — Tích hợp đồng bộ trên tất cả các màn hình có chức năng ẩn/hiện cột
- Làm: Cập nhật 4 màn Tabulator có DFF (`/report-studio`, `/report-models`, `/templates`, `/batches`), 2 màn `dmc.Table` có DFF (`/data-sources`, `/lookups`), 2 màn `saved_view_toolbar` còn lại (`/reports/<id>`, `/report-runs`) và mô tả hướng dẫn ở `/form-designer`.
- Test viết trước: Mở rộng `tests/unit/test_table_column_visibility.py`, cập nhật các test liên quan ở `tests/unit/test_dff_recon_tables.py` và `tests/unit/test_dff_report_tables.py`.
- Kiểm tra: `uv run pytest tests/unit/test_table_column_visibility.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py tests/unit/test_page_lookups.py tests/unit/test_page_registry_guard.py -v` → toàn bộ PASS.

### Bước 3 — Kiểm thử E2E Playwright, cập nhật AI Memory `UI-006` & đóng cổng chất lượng
- Làm: Bổ sung/cập nhật Playwright E2E kiểm chứng trực tiếp nút `Ẩn/hiện cột (k/N)` (ẩn/hiện cột chuẩn + cột mở rộng, bật lại cột chuẩn vẫn nằm trước cột mở rộng, `Khôi phục gốc`, không tràn ngang ở 1440×900 & 1366×768, Light/Dark); cập nhật `UI-006` qua `/bai-hoc` và chạy toàn bộ cổng kiểm tra.
- Test viết trước: Cập nhật `tests/e2e/test_cau_hinh_dff_e2e.py` (và test E2E ẩn/hiện cột toàn diện).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test-engine` → toàn bộ PASS.

## Chấp nhận khi
- [x] Nút đổi tên thành `Ẩn/hiện cột (k/N)` và hoạt động trên toàn bộ các màn hình mục tiêu (kể cả khi chưa có trường `EXT`).
- [x] Cho phép ẩn/hiện cả cột chuẩn trong bảng và cột mở rộng; trong cả menu lẫn bảng hiển thị, cột chuẩn luôn ưu tiên đứng trước cột mở rộng.
- [x] `Khôi phục gốc` đưa trạng thái hiển thị và vị trí cột về đúng mặc định ban đầu (cột chuẩn bật hết, cột mở rộng theo `show_in_list`).
- [x] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test-engine` xanh, `0` lỗi console/page/HTTP trên E2E.

### Data Model Impact
- [x] Task không thay đổi database schema (`drift = 0`).

## Câu hỏi mở
- Đã chốt: triển khai cho toàn bộ 8 màn hình (chuyển luôn `/report-runs` sang Tabulator đồng bộ với các trang còn lại) và đặt automated guard + quy tắc `UI-006` / `ui-dash.md` cho mọi màn hình phát sinh trong tương lai.
