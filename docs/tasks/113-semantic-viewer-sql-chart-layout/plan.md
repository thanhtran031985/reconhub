# Implementation Plan — 113-semantic-viewer-sql-chart-layout

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages (tách helper dùng chung sang app/ui/components/).
- CAND-CSS-001 (candidate, tham khảo): Tránh overflow-x: hidden làm sinh thanh cuộn dọc ngoài ý muốn; đặt overflow-y: auto; overflow-x: clip; min-height: 0 đúng vùng cuộn nội bộ.

Pre-implementation checks:
- Không import chéo app.ui.pages.* hoặc pages.* trong app/ui/pages/report_viewer.py.
- Đảm bảo không làm vỡ luồng cổ điển (/reports/15: CUSTOM_SQL/VIEW/TABLE) và giữ nguyên quyền chỉ-ADMIN / không lộ giá trị bind trên tab SQL thực hiện.

Planned regression guards:
- tests/unit/test_page_registry_guard.py (bảo vệ UI-001)
- tests/unit/test_report_viewer_semantic.py (bảo vệ SQL thực thi, cuộn đa visual & phân trang TABLE)
- tests/e2e/test_report_studio_e2e.py (E2E mở /reports/<id> đa visual + SQL + 1366x768 & 1440x900)
```

## Bước 1 — Sửa sinh SQL thực hiện (`_get_semantic_run_sql` / `semantic_query`) không lấy SQL preview 500 dòng
- File tạo/sửa:
  - `app/services/semantic_query.py`: nâng cấp `get_semantic_sql_debug` (bổ sung `for_run: bool = False, page: int = 1, page_size: int = 50`) để khi xem SQL của run (`for_run=True`), biên dịch đúng như `execute_semantic_query_for_run` (`visual_type="TABLE"`, `limit=page_size`, `offset=(page - 1) * page_size`, `preview_max_rows=max(page_size, settings.PREVIEW_MAX_ROWS)`), trả kèm `base_sql`, `count_sql = SELECT COUNT(*) FROM (base_sql) "t_count"`, `paged_sql = plan.sql` — chỉ trả tên bind, không lộ giá trị, không chạy SQL.
  - `app/services/report_run.py`: cập nhật `get_run_sql(ctx, run_id, page=1, page_size=50)` và `_get_semantic_run_sql` để dùng `for_run=True`, tự áp dụng `page_size` thực tế (`200` cho `BAR`/`LINE`/`MATRIX` nếu caller giữ mặc định, hoặc `page_size` đang xem cho `TABLE`), trả đủ `sql_text` (`base_sql`), `count_sql`, `paged_sql`.
  - `app/ui/pages/report_viewer.py`: cập nhật `handle_sql_tab_render` nhận thêm `page` và `page_size` hiện tại (của `viewer-page-store` / `viewer-page-size`), hiển thị rõ `Câu truy vấn`, `Câu COUNT`, `Câu phân trang` theo từng visual giống `/reports/15`.
- Test viết trước: Mở rộng `tests/unit/test_report_viewer_semantic.py` kiểm tra `get_run_sql` cho run `SEMANTIC_MODEL`:
  - Không chứa `FETCH FIRST 500 ROWS ONLY` (trả `FETCH FIRST 50 ROWS ONLY` khi `page_size=50`, `FETCH FIRST 100 ROWS ONLY` khi `page_size=100`).
  - Có đủ `count_sql` (`SELECT COUNT(*)`) và `paged_sql`, không lộ giá trị bind.
  - Caller không phải `ADMIN` vẫn bị `FORBIDDEN`.
- Kiểm tra: `uv run pytest tests/unit/test_report_viewer_semantic.py -k "sql" -v` → pass.
- Rủi ro: Chữ ký `get_run_sql(ctx, run_id)` đang được test cũ gọi không truyền `page`/`page_size`, nên bắt buộc giữ mặc định `page=1, page_size=50` để tương thích ngược 100%.

## Bước 2 — Sửa mất Chart & đồng bộ layout + phân trang `/reports/<id>`
- File tạo/sửa:
  - `app/ui/assets/custom.css`: thêm class `.viewer-semantic-scroll` (`flex: 1; min-height: 0; overflow-y: auto; overflow-x: clip; padding-right: 4px; overscroll-behavior: contain;`) để cuộn mượt toàn bộ các visual (`Table` + `Biểu đồ cột`...) trong vùng kết quả mà không cuộn trang.
  - `app/ui/pages/report_viewer.py`:
    - Tách `viewer-page-size` (`50 dòng/trang | 100 dòng/trang | 200 dòng/trang`) ra ngoài `viewer-export-controls` (trong cùng `dmc.Group`), giữ `viewer-export-controls` chỉ bọc `[viewer-export-mode, viewer-export-btn]` và ẩn khi `is_semantic` (xuất Excel giữ theo từng card visual). Nếu version semantic không có visual `TABLE` nào, ẩn gọn `viewer-page-size` và thanh `viewer-pagination`.
    - Bật phân trang thật cho visual `TABLE` của `SEMANTIC_MODEL`:
      - `handle_run_click` đọc `State("viewer-page-size", "value")` truyền vào `_run_semantic_report` cho visual `TABLE`.
      - `handle_page_change` cho phép đổi trang khi `run_store` là `semantic` có visual `TABLE`.
      - `handle_pagination_sync` tính `total_pages` từ `total` của visual `TABLE` (thay vì khóa `(1, 1)`).
      - `handle_result_render` nhận `Input("viewer-page-size", "value")` (để đổi `50 -> 100 -> 200` ngay ở trang 1 vẫn nạp lại từ server); khi đổi trang hoặc đổi `page_size` ở `semantic`, chỉ gọi `get_report_page` cho visual `TABLE`, giữ nguyên dữ liệu `BAR`/`LINE`/`KPI`/`MATRIX`.
    - Trong `_render_semantic_results`: bọc `dmc.Grid` bằng `.viewer-semantic-scroll`; với visual `TABLE`, không đánh dấu `truncated=True` (bỏ banner cam cắt ngắn giả, thay bằng tiêu đề `N dòng · Trang p/total_pages` khi `total > page_size`). Giữ nguyên banner cắt ngắn với `BAR`/`LINE` vượt `CHART_MAX_POINTS` và `MATRIX` vượt `50×20`.
- Test viết trước: Mở rộng `tests/unit/test_report_viewer_semantic.py` kiểm tra:
  - Báo cáo `TABLE` + `BAR`: cả 2 visual cùng có mặt trong output với container `.viewer-semantic-scroll`, và `viewer-page-size` hiển thị bình thường trong khi `viewer-export-controls` vẫn ẩn cho `SEMANTIC_MODEL`.
  - Phân trang & đổi `page_size` (`50 -> 100 -> 200`) cho `TABLE` semantic đồng bộ `viewer-pagination`, gọi `get_report_page` đúng trang mới và không hiện banner `"Kết quả đã bị cắt ngắn"` trên `TABLE`.
- Kiểm tra: `uv run pytest tests/unit/test_report_viewer_semantic.py tests/unit/test_report_viewer_fixes40.py tests/unit/test_report_viewer_button42.py -v` → pass.
- Rủi ro: Khi `viewer-page-size` chuyển từ `State` sang `Input` trên `handle_result_render`, giữ `handle_page_size_change` reset `viewer-page-store = 1` kết hợp xử lý `page = 1` khi `triggered_id == "viewer-page-size"` để tránh query trùng trang cũ.

## Bước 3 — Kiểm thử E2E & đóng task
- File tạo/sửa:
  - `tests/e2e/test_report_studio_e2e.py`: bổ sung kiểm tra trên `/reports/<id>` (có `TABLE` + `BAR`):
    - Chọn `50/100/200 dòng/trang` hiển thị và hoạt động.
    - Cuộn trong `.viewer-semantic-scroll` nhìn thấy và tương tác được card `Biểu đồ` (`BAR` / nút `Xuất CSV`) dù nằm dưới `Table`.
    - Tab `SQL thực hiện` (khi đăng nhập ADMIN) hiển thị `COUNT` + `FETCH FIRST <page_size> ROWS ONLY`, không có `FETCH FIRST 500 ROWS ONLY`.
    - Kiểm tra `1366×768` và `1440×900` (`scrollHeight <= innerHeight`, 0 lỗi console/HTTP 5xx).
  - Cập nhật `docs/tasks/113-semantic-viewer-sql-chart-layout/checklist.md`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test-engine`, `uv run poe e2e` → toàn bộ xanh.

## Bước 4 — Đồng bộ `/reports/16` & `/reports/15` theo phản hồi test thực tế
- File tạo/sửa:
  - `app/services/report_source.py`: cập nhật `effective_column_label` chỉ xem `stored_label` là nhãn tùy chỉnh khi khác cả `field_name` lẫn `prettify_column_label(field_name)` → tự động tra `DB_COLUMN_MAPPING` (`INVOICE_NO` → `Số hóa đơn`) cho các template cũ như `/reports/15` mà không đè nhãn user đã sửa.
  - `app/services/report_studio.py`: cập nhật `enrich_columns_with_visual_fields` lấy nhãn mặc định từ `display_name` của model field / `name` của measure kết hợp `effective_column_label(..., lookup_map)` khi `label_override` trống → `/reports/16` hiển thị `Số hóa đơn`, `NGÀY HÓA ĐƠN EDIT`, `Số container`... thay vì `INVOICE_NO`.
  - `app/ui/assets/viewer_tabulator.js` (mới) & `app/ui/assets/lazy/tabulator_fluent.css`: bộ điều khiển Tabulator dùng chung cho bảng kết quả `/reports/<id>` (header filter từng cột, kéo thả đổi thứ tự cột, kéo chỉnh độ rộng cột, lưu Template/View theo `report_id` + `template_id` trong `localStorage`, cuộn ngang/dọc mượt cho bảng nhiều cột, footer `Tổng cộng` khi có `is_total`).
  - `app/ui/pages/report_viewer.py`:
    - Bật `viewer-export-controls` (`Chạy ngầm` + `Xuất Excel`) cho `SEMANTIC_MODEL` có dữ liệu bảng (`TABLE`/`MATRIX`); bỏ toàn bộ nút `Xuất CSV` và nút xuất dưới từng card visual; `handle_export_click` chạy & xuất XLSX cho visual bảng chính qua đúng worker pipeline (`now` & `background`).
    - Tách Chart (`BAR`/`LINE`) khỏi vùng bảng chính; thêm badge/nút `Biểu đồ (N)` (`viewer-chart-open-btn`) mở `dmc.Modal(id="viewer-chart-modal")` hiển thị riêng các biểu đồ (không có nút xuất Excel/CSV).
    - Gắn `saved_view_toolbar("viewer", ...)` + modal lưu/xóa view + clientside callbacks cho `viewerTabulator`; `handle_result_render` trả container `#viewer-tabulator-table` + `dcc.Store(id="viewer-tabulator-ready-data")` thống nhất cho cả `/reports/15` và `/reports/16`.
  - Cập nhật `tests/unit/test_report_viewer_semantic.py`, `tests/unit/test_page_report_viewer.py`, `tests/unit/test_task95_lookup_mapping.py`, `tests/e2e/test_report_studio_e2e.py`.
- Kiểm tra: toàn bộ unit tests viewer + lookup, `lint`, `typecheck`, `security-check`, `memory-check`, và `tests/e2e/test_report_studio_e2e.py` + `tests/e2e/test_shared_lov_e2e.py` đều xanh.

## Bước 5 — Canh phải cột tiền, sửa tiêu đề/canh lề trên Studio, bỏ scroll Modal Chart & đồng bộ Excel Export
- File tạo/sửa:
  - `app/db/metadata.py` & `migrations/versions/0021_visual_field_alignment.py`: thêm cột nullable `ALIGNMENT VARCHAR(10)` (`CHECK (ALIGNMENT IS NULL OR ALIGNMENT IN ('LEFT', 'CENTER', 'RIGHT'))`) vào `RECON_RPT_VISUAL_FIELD`; chạy `uv run poe db-migrate` và `uv run poe schema-introspect` đồng bộ `docs/data-model/schema-manifest.json` + `schema-history.json`.
  - `app/schemas/report_studio.py`: thêm `alignment: Literal["LEFT", "CENTER", "RIGHT"] | None = None` vào `StudioVisualFieldDTO`.
  - `app/services/report_studio.py`: thêm helper `is_money_or_numeric_column` và `effective_column_alignment` (ưu tiên `alignment` cấu hình trong Studio; nếu để trống thì mặc định `RIGHT` cho cột số/tiền/measure/format số và các cột tiền kiểu chuỗi như `UNIT_PRICE`, `CENTER` cho ngày, `LEFT` cho chuỗi thường). Bổ sung `alignment` vào `_field_dict`, `_clone_visuals`, `save_studio_draft`, `enrich_columns_with_visual_fields`.
  - `app/ui/pages/report_studio.py`: bổ sung `Tiêu đề cột` (`rs-well-label` → `label_override`) và `Canh lề` (`rs-well-align` → `alignment`: Mặc định / Trái / Giữa / Phải) vào chip cấu hình trường trong Data Well (`_render_well_chip` + `handle_well_change`).
  - `app/ui/components/semantic_visuals.py` & `app/services/report_export.py` & `app/ui/pages/report_viewer.py`: đồng bộ dùng `alignment` (Studio → Viewer Tabulator → Studio Preview → Excel Export) và bỏ thanh scroll thừa trong `#viewer-chart-modal` (`dmc.Stack`, không bọc `maxHeight: 72vh` / `Grid` âm margin khi chỉ có 1–2 biểu đồ).
  - `app/ui/assets/lazy_loader.js` & `app/ui/assets/lazy/tabulator_fluent.css`: nâng `?v=2` cho CSS/JS Tabulator để xóa cache trình duyệt và bổ sung `[tabulator-align="right"], .tab-cell-right { justify-content: flex-end !important; }`.
- Test viết trước: mở rộng `tests/unit/test_report_studio.py`, `tests/unit/test_report_viewer_semantic.py`, `tests/unit/test_report_export_visual.py` kiểm tra round-trip `label_override`/`alignment`, ưu tiên Studio → mặc định canh phải tiền, modal chart không scroll wrapper, Excel export giữ đúng alignment & nhãn đã cấu hình.
- Kiểm tra: `uv run poe schema-introspect --check`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `lint`, `typecheck`, `security-check`, `memory-check`, unit tests & E2E đều xanh.

## Bước 6 — Tách Matrix/KPI/Chart sang nút bên trái & Modal, Matrix dùng Tabulator trên Viewer, thu gọn card Tham số báo cáo
- File tạo/sửa:
  - `app/ui/components/report_widgets.py`: thêm tham số `size: str = "xs"` cho `render_param_control` và `control_size: str = "xs"` cho `render_param_form` để các textbox/select/date gọn hơn (`30px`, khớp với nút `Xuất Excel`).
  - `app/ui/assets/viewer_tabulator.js`: hỗ trợ quản lý nhiều instance Tabulator độc lập theo `containerId` (`viewer-tabulator-table` cho bảng chính ở tab `Kết quả` gắn `saved_view_toolbar`, và `viewer-modal-tabulator-table` cho bảng Matrix trong Modal không ghi đè Saved Views của bảng chính).
  - `app/ui/pages/report_viewer.py`:
    - Thu gọn card `Tham số báo cáo`: dùng `size="xs"` cho các ô nhập và đổi nút `Xem báo cáo` (`#viewer-run-btn`) từ `size="sm"` → `size="xs"` (bằng đúng nút `Xuất Excel`).
    - Quy tắc chọn visual ở tab `Kết quả`:
      - Nếu template có `TABLE`: chỉ hiển thị visual `TABLE` đầu tiên bằng Tabulator ở tab `Kết quả`; mọi visual còn lại (`BAR`/`LINE`, `MATRIX`, `KPI`, …) đều thành nút mở Modal riêng.
      - Nếu template KHÔNG có `TABLE`: hiển thị visual đầu tiên vào thẳng tab `Kết quả` (`MATRIX` dùng Tabulator, còn lại dùng `render_semantic_visual`); các visual từ thứ 2 trở đi thành nút mở Modal riêng.
    - Di chuyển cụm nút mở visual phụ (**Biểu đồ**, **Bảng xoay chiều**, **Chỉ số KPI**) sang **bên trái** cạnh tiêu đề `Kết quả` (bên phải giữ `50/100/200 dòng/trang`, `Chạy ngầm`, `Xuất Excel`).
    - Chuyển `MATRIX` trên Viewer (cả khi làm visual chính hoặc trong `#viewer-matrix-modal`) sang dùng Tabulator (`_render_matrix_tabulator` + clientside mount `#viewer-modal-tabulator-table`).
    - Cập nhật `handle_viewer_tab_switch_click` đồng bộ hiển thị các nút bên trái, `viewer-page-size-wrap`, `viewer-pagination-wrap` và `viewer-export-controls`.
  - Cập nhật `tests/unit/test_report_viewer_button42.py`, `tests/unit/test_report_viewer_semantic.py`.
- Kiểm tra: `lint`, `typecheck`, `security-check`, `memory-check`, unit tests & `tests/e2e/test_report_studio_e2e.py` + `tests/e2e/test_shared_lov_e2e.py` xanh.

## Bước 7 — Hiển thị đầy đủ dữ liệu Matrix/Chart theo filter (bỏ cắt ngắn 200 dòng, scroll ngang khi tràn rộng) & Xuất Excel từng Chart
- File tạo/sửa:
  - `app/services/report_studio.py`: thêm tham số tùy chọn `max_rows: int | None = _MATRIX_MAX_ROWS, max_cols: int | None = _MATRIX_MAX_COLS` cho `_pivot_matrix` và `pivot_visual_rows`; Preview Studio giữ `(50, 20)`, còn Viewer truyền `(None, None)` để pivot đủ toàn bộ hàng và cột theo bộ lọc.
  - `app/services/semantic_query.py`: thêm tùy chọn `unpaged: bool = False` cho `get_semantic_sql_debug` (khi `for_run=True, unpaged=True` trả SQL đầy đủ theo filter không kèm `LIMIT 200` hay `500` preview).
  - `app/services/report_run.py`: trong `_execute_semantic_page` và `_get_semantic_run_sql`, với visual `MATRIX`, `BAR`, `LINE`, dùng `open_semantic_export_stream` (kèm `export_max_rows`, giữ nguyên RLS/SQL guard/PROD check) để lấy **đầy đủ** mọi dòng khớp bộ lọc thay vì cắt ở `page_size=200`; `TABLE` vẫn giữ phân trang server `50/100/200`.
  - `app/ui/components/semantic_visuals.py`: trong `_render_chart`, thêm tham số `wide_scroll: bool = False` — khi số danh mục trục X vượt ngưỡng hiển thị (`> 16`), bọc `dcc.Graph` có `minWidth` động trong khung cuộn ngang (`overflowX: auto`, `overflowY: hidden`) để không bị bóp méo biểu đồ khi nhiều cột.
  - `app/ui/pages/report_viewer.py`:
    - Bỏ hoàn toàn cảnh báo `"Kết quả đã bị cắt ngắn"` / `"chỉ hiển thị X dòng đầu"` trên Viewer (`_render_matrix_tabulator`, `_render_semantic_results`, `handle_chart_modal_open`, `handle_kpi_modal_open`, luôn truyền `show_truncation_banner=False` và `wide_scroll=True` cho chart).
    - Thêm helper `_render_chart_card` (dùng chung cho Chart trong `#viewer-chart-modal` và Chart chính khi template chỉ có Chart) gắn nút **Xuất Excel** riêng cho từng chart (`id={"type": "viewer-chart-export-btn", "visual_id": <id>}`).
    - Thêm `html.Div(id="viewer-chart-modal-export-status")` trong `#viewer-chart-modal` + callback `sync_chart_modal_export_status` phản chiếu tiến độ/lỗi vào trong Modal; thêm `handle_chart_export_click` xuất XLSX riêng cho từng chart (hỗ trợ cả Chạy ngầm & Xuất ngay), và cho phép `#viewer-export-btn` ở header xuất visual đầu tiên khi template chỉ có biểu đồ.
  - Cập nhật `tests/unit/test_report_viewer_semantic.py` (kiểm tra `BAR`/`MATRIX` >200 dòng trả đủ không cắt ngắn, Matrix >20 cột không cắt cột, không còn banner `"Kết quả đã bị cắt ngắn"`, Chart nhiều danh mục cuộn ngang, và xuất Excel từng chart riêng biệt).
- Kiểm tra: `lint`, `typecheck`, `security-check`, `memory-check`, unit tests & `tests/e2e/test_report_studio_e2e.py` + `tests/e2e/test_shared_lov_e2e.py` xanh.
