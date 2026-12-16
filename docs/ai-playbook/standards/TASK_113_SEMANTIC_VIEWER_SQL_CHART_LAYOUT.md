# 113-semantic-viewer-sql-chart-layout — Sửa SQL thực hiện 500 dòng, hiển thị Chart bị che khuất và đồng bộ layout Report Viewer

- Mã: `TASK_113_SEMANTIC_VIEWER_SQL_CHART_LAYOUT`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-03 - Giai đoạn: GĐ3 - Phụ thuộc: 109-report-studio-viewer, 111-shared-lov-and-studio-params - Nhánh git: feat/113-semantic-viewer-sql-chart-layout Khắc phục 3 lỗi thực tế phát hiện trên `/reports/<id>` cho báo cáo thiết kế từ Report Studio (`SOURCE_TYPE = 'SEMANTIC_MODEL'`, ví dụ `/reports/16`) so với báo cáo truyền thống (`/reports/15`):

# 113-semantic-viewer-sql-chart-layout — Sửa SQL thực hiện 500 dòng, hiển thị Chart bị che khuất và đồng bộ layout Report Viewer

- Ngày tạo: 2026-12-03
- Giai đoạn: GĐ3
- Phụ thuộc: 109-report-studio-viewer, 111-shared-lov-and-studio-params
- Nhánh git: feat/113-semantic-viewer-sql-chart-layout

## Mục tiêu
Khắc phục 3 lỗi thực tế phát hiện trên `/reports/<id>` cho báo cáo thiết kế từ Report Studio (`SOURCE_TYPE = 'SEMANTIC_MODEL'`, ví dụ `/reports/16`) so với báo cáo truyền thống (`/reports/15`):
1. **Tab `SQL thực hiện` hiển thị đúng SQL thực thi của run** (gồm câu truy vấn theo `page_size` thật của run + câu `COUNT(*)` + câu phân trang thực thi giống `/reports/15`), thay vì lấy nhầm SQL xem trước bị gắn `FETCH FIRST 500 ROWS ONLY` từ `build_visual_intent` / `get_semantic_sql_debug`.
2. **Hiển thị đầy đủ Chart (`BAR`/`LINE`) và tất cả các visual trong kết quả** trên `/reports/<id>`: cho phép cuộn dọc độc lập bên trong vùng kết quả (`#viewer-result-container` hoặc wrapper tương ứng) mà không làm cuộn cả trang (giữ chuẩn Fluent Compact), đồng thời tránh banner cảnh báo cắt ngắn chiếm toàn bộ chiều cao màn hình.
3. **Đồng bộ layout và điều khiển phân trang/xuất dữ liệu của `/reports/<id>`** giữa `SEMANTIC_MODEL` (`/reports/16`) và `CUSTOM_SQL`/`VIEW`/`TABLE` (`/reports/15`):
   - Thống nhất thanh công cụ kết quả (chọn cỡ trang `50 dòng/trang`, `100 dòng/trang`, `200 dòng/trang`, điều khiển xuất/chạy ngầm hoặc xuất theo visual rõ ràng, không để thanh phân trang `< 1 >` thừa/chết ở đáy khi không dùng hoặc bật phân trang thật cho visual `TABLE`).

## Phạm vi
- Service SQL & Query Execution:
  - `app/services/report_run.py`: sửa `_get_semantic_run_sql` (và `get_run_sql`) để biên dịch theo `page`/`page_size` thực tế của run (thay vì `limit=500` mặc định của preview), trả đầy đủ `count_sql` (`SELECT COUNT(*) FROM (base_sql)`), `paged_sql` (`page=1, page_size=...`) và tên bind an toàn.
  - `app/services/semantic_query.py`: hỗ trợ sinh SQL debug/metadata cho run (theo `page`, `page_size`, không ép trần `PREVIEW_MAX_ROWS = 500`), và giữ nguyên bảo mật không lộ giá trị bind.
- UI Report Viewer & CSS:
  - `app/ui/pages/report_viewer.py`:
    - Sửa `#viewer-result-container` / vùng chứa đa visual có `overflowY: "auto"` (`minHeight: 0`, `flex: 1`) để cuộn mượt xem toàn bộ các visual (`Table`, `Biểu đồ cột/đường`, `KPI`, `Matrix`) mà vẫn giữ `documentElement.scrollHeight <= innerHeight`.
    - Đồng bộ layout thanh tiêu đề Kết quả & điều khiển giữa `SEMANTIC_MODEL` và `CUSTOM_SQL` (`/reports/15` vs `/reports/16`): hỗ trợ đổi `50/100/200 dòng/trang` và phân trang server-side cho visual `TABLE` (hoặc đồng bộ ẩn/hiện `viewer-pagination` đúng ngữ cảnh), bỏ cảnh báo `Kết quả đã bị cắt ngắn` giả trên `TABLE` khi có phân trang thật (chỉ cảnh báo cắt ngắn với `BAR`/`LINE` vượt `CHART_MAX_POINTS` hoặc `MATRIX` vượt `50×20`).
    - Cập nhật `handle_sql_tab_render` hiển thị đầy đủ câu `COUNT` và câu phân trang thực thi (theo từng visual, giữ nguyên cơ chế chỉ `ADMIN` và không lộ giá trị bind).
  - `app/ui/assets/custom.css`: bổ sung class cuộn chuẩn cho `#viewer-result-container` nếu cần (không inline style thừa, không viết hex/px lạc chuẩn).
- Tests:
  - `tests/unit/test_report_viewer_semantic.py` (kiểm tra `_get_semantic_run_sql` không còn `FETCH FIRST 500 ROWS ONLY` khi run dùng `page_size=50`, trả `count_sql` & `paged_sql`; kiểm tra layout `SEMANTIC_MODEL` có cuộn nội bộ cho nhiều visual; kiểm tra phân trang `TABLE` + đồng bộ toolbar).
  - `tests/e2e/test_report_studio_e2e.py` (bổ sung kiểm tra mở `/reports/<id>` có cả `TABLE` + `BAR` chart: chart hiển thị/cuộn tới được, `SQL thực hiện` không có `500`, desktop `1366×768` & `1440×900` không cuộn trang).

## Ngoài phạm vi
- Không thay đổi cấu trúc DB hay tạo Alembic migration mới.
- Không sửa logic thiết kế canvas của `/report-studio/<id>`.
- Không lộ giá trị bind nhạy cảm cho người dùng không phải `ADMIN` trên tab `SQL thực hiện`.

## Thiết kế
- `designs/components/DataGrid`
- `designs/components/Alert`
- `designs/components/Button`
- `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`

## Spec liên quan
- `app/ui/pages/report_viewer.py`
- `app/services/report_run.py`
- `app/services/semantic_query.py`
- `app/services/report_studio.py`
- `docs/tasks/109-report-studio-viewer/task.md`

## Quyết định kiến trúc
- Áp dụng bài học `UI-001` (`docs/ai-memory/lessons/UI-001-avoid-duplicate-dash-page-registration.md`): không import chéo giữa các file trong `app/ui/pages/`.
- Áp dụng bài học ứng viên `CAND-CSS-001`: dùng `overflow-y: auto` + `overflow-x: clip` / `min-height: 0` đúng vùng cuộn bên trong, tránh sinh thanh cuộn trang.

## Các bước
### Bước 1 — Sửa sinh SQL thực hiện (`_get_semantic_run_sql` / `semantic_query`) không lấy SQL preview 500 dòng
- Làm: Cập nhật `app/services/semantic_query.py` và `app/services/report_run.py` (`_get_semantic_run_sql` / `get_run_sql`) để nhận/áp dụng `page_size` thực tế của run (`50` hoặc `200`, `visual_type="TABLE"` cho nhánh run), sinh đủ `sql_text` (`base_sql`), `count_sql` (`SELECT COUNT(*) ...`), `paged_sql` (`FETCH FIRST <page_size> ROWS ONLY`) không còn cứng `PREVIEW_MAX_ROWS = 500`. Cập nhật `handle_sql_tab_render` trong `app/ui/pages/report_viewer.py`.
- Test viết trước: Mở rộng `tests/unit/test_report_viewer_semantic.py` kiểm tra SQL trả về cho run `TABLE` (`page_size=50`) và `BAR` (`page_size=200`) không chứa `FETCH FIRST 500 ROWS ONLY` và có đủ `count_sql` + `paged_sql`.
- Kiểm tra: `uv run pytest tests/unit/test_report_viewer_semantic.py -k sql -v` → pass.

### Bước 2 — Sửa mất Chart & đồng bộ layout `/reports/<id>` (cuộn vùng kết quả + phân trang/toolbar thống nhất)
- Làm: Cập nhật `app/ui/pages/report_viewer.py` và `app/ui/assets/custom.css`:
  - Đặt vùng cuộn dọc độc lập (`overflow-y: auto`, `min-height: 0`, `flex: 1`) cho `#viewer-result-container` để hiển thị đủ mọi visual (`Table` + `Biểu đồ cột/đường`...) mà trang không bị cuộn ngoài.
  - Bật chọn `50 / 100 / 200 dòng/trang` và phân trang server-side cho visual `TABLE` (hoặc đồng bộ nút `Xuất Excel` / `Chạy ngầm` / `Pagination` thống nhất giữa báo cáo cổ điển và `SEMANTIC_MODEL`), bỏ banner `Kết quả đã bị cắt ngắn` khi `TABLE` đã phân trang thật.
- Test viết trước: Mở rộng `tests/unit/test_report_viewer_semantic.py` kiểm tra render đủ cả `Table` + `Bar` chart, đổi `page_size` & chuyển trang cho `TABLE` semantic, và style vùng cuộn.
- Kiểm tra: `uv run pytest tests/unit/test_report_viewer_semantic.py -v` → pass.

### Bước 3 — Kiểm thử E2E & đóng task
- Làm: Bổ sung assertion trong `tests/e2e/test_report_studio_e2e.py` (tạo báo cáo có cả `TABLE` + `BAR`, mở `/reports/<id>`, kiểm tra `Biểu đồ cột` nhìn thấy được qua cuộn nội bộ, kiểm tra tab `SQL thực hiện` không có `500`, kiểm tra `1366×768` và `1440×900` không cuộn trang). Chạy toàn bộ cổng kiểm tra.
- Test viết trước: `tests/e2e/test_report_studio_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test-engine`, `uv run poe e2e` → toàn bộ xanh.

## Chấp nhận khi
- [ ] Tab `SQL thực hiện` của `/reports/<id>` (`SEMANTIC_MODEL`) hiển thị đúng SQL thực thi theo `page_size` của run (`COUNT` + `paged_sql`), không còn `FETCH FIRST 500 ROWS ONLY` của phần xem trước.
- [ ] Tất cả visual trong báo cáo (gồm `Table` và `Bar`/`Line` chart) đều xem được đầy đủ trên `/reports/<id>` thông qua cuộn nội bộ, không bị cắt khuất bởi `overflow: hidden`.
- [ ] Layout thanh điều khiển (`50/100/200 dòng/trang`, nút `Xuất Excel`, thanh phân trang) giữa báo cáo `SEMANTIC_MODEL` (`/reports/16`) và báo cáo cổ điển (`/reports/15`) nhất quán, hoạt động đúng và không có control chết.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test-engine`, `uv run poe e2e` xanh.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- Không có (đã chốt với người dùng ngày 2026-12-03: phân trang `TABLE` giống `/reports/15` và giữ xuất Excel theo từng card visual).
