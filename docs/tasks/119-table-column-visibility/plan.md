# Kế hoạch — 119-table-column-visibility

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006: Tách cột Mở rộng độc lập, bật/tắt cột lúc chạy và dựng đủ 100% trường EXT trong Modal
  (Cập nhật hợp đồng UI-006 ở bước cuối: nâng cấp nút 'Cột mở rộng (k/N)' thành 'Ẩn/hiện cột (k/N)' cho toàn bộ cột bảng + cột mở rộng trên tất cả các màn hình hiện tại và màn hình phát sinh trong tương lai dùng mẫu bảng này; giữ nguyên cột 'Mở rộng' độc lập và 100% trường EXT trong Modal)

Pre-implementation checks:
- [UI-001] Mọi helper Python dùng chung đặt tại app/ui/components/dff_column_picker.py; không import chéo giữa app/ui/pages/*.py.
- [UI-006] Giữ nguyên cột 'Mở rộng' (dff_open / dff_open_cell_button) tách rời khỏi 'Thao tác'; Modal DFF vẫn dựng đủ 100% trường EXT.
- [CAND-UI-005] Giữ một dmc.CheckboxGroup pattern-matching duy nhất cho dmc.Table (lồng 2 nhóm hiển thị bên trong cùng CheckboxGroup) và kiểm tra set hiển thị không đổi trước khi ghi dcc.Store.

Planned regression guards:
- Unit test mới tests/unit/test_table_column_visibility.py (kèm automated AST/source guard kiểm tra mọi màn hình dùng saved_view_toolbar hoặc dff_table_column_picker trong hiện tại và tương lai đều gắn đầy đủ bộ chọn Ẩn/hiện cột toàn diện)
- tests/unit/test_page_registry_guard.py + tests/unit/test_ui_hygiene_guards.py
- Playwright E2E tests/e2e/test_cau_hinh_dff_e2e.py kiểm chứng ẩn/hiện cột chuẩn + cột mở rộng và thứ tự ưu tiên trên trình duyệt thật.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: Mở rộng trực tiếp app/ui/assets/00_tabulator_shared.js, app/ui/assets/00_tabulator_dff_ext.js và app/ui/components/dff_column_picker.py dùng chung cho cả 8 màn hình hiện tại và tự động phục vụ các màn hình tương lai, không nhân bản logic sang từng trang.
- Scale & tải thực tế: Ẩn/hiện cột chạy thuần client-side (Tabulator/AG Grid) hoặc lọc render in-memory từ store sẵn có (dmc.Table), 0 query DB phát sinh khi bật/tắt cột, 0 reflection lặp.
- Security & RBAC: Mọi nhãn cột đưa vào menu / header Tabulator đều qua escapeHtml / textContent chống XSS; trên /data-sources tiếp tục lọc bỏ PASSWORD_ENC trước khi render.
```

## Bước 1 — Nâng cấp bộ chọn `Ẩn/hiện cột (k/N)` & thuật toán phân vùng cột dùng chung
- **File tạo/sửa**:
  - `app/ui/assets/00_tabulator_shared.js`: bổ sung fallback `widthGrow` trong `reconcileColumns` khi cột chính (`name`) đang bị ẩn; tích hợp lưu/khôi phục trạng thái ẩn/hiện cột cùng Saved View.
  - `app/ui/assets/00_tabulator_dff_ext.js`: nâng cấp thành bộ điều khiển `Ẩn/hiện cột (k/N)` hợp nhất (`mountColumnPicker` + giữ alias tương thích ngược `mountExtColumnPicker`), phân 2 nhóm `Cột trong bảng` trước — `Cột mở rộng` sau, hợp nhất layout 4 vùng đảm bảo cột chuẩn luôn đứng trước `ext__*`, giữ tối thiểu 1 cột định danh chính, hỗ trợ cả Tabulator và AG Grid, tương thích ngược `reconhub_dff_vis_<prefix>`.
  - `app/ui/components/dff_column_picker.py`: mở rộng nhận `base_cols` + `ext_cols` (`table_column_picker` + tương thích `dff_table_column_picker`), đổi nhãn nút sang `Ẩn/hiện cột (k/N)`, hiển thị phân nhóm `Cột trong bảng` / `Cột mở rộng`, bảo vệ tối thiểu 1 cột định danh.
- **Test viết trước**: `tests/unit/test_table_column_visibility.py`.
- **Kiểm tra**: `uv run pytest tests/unit/test_table_column_visibility.py tests/unit/test_dff_core_shared.py tests/unit/test_ui_hygiene_guards.py -v`.

## Bước 2 — Tích hợp lên toàn bộ 8 màn hình & gắn Guard cho màn hình phát sinh tương lai
- **File sửa**:
  - 4 màn Tabulator + DFF: `app/ui/assets/report_studio_tabulator.js`, `app/ui/assets/report_models_tabulator.js`, `app/ui/assets/templates_tabulator.js`, `app/ui/assets/batches_tabulator.js`.
  - 2 màn `dmc.Table` + DFF: `app/ui/pages/data_sources.py`, `app/ui/pages/lookups.py`.
  - 2 màn `saved_view_toolbar` còn lại: `app/ui/assets/viewer_tabulator.js` (`/reports/<id>`) và `app/ui/assets/report_runs_views.js` (`/report-runs`).
  - `app/ui/components/saved_view_toolbar.py` + `app/ui/pages/form_designer.py`: cập nhật tài liệu/nhãn hướng dẫn chuẩn `Ẩn/hiện cột`.
- **Test viết trước**: Mở rộng `tests/unit/test_table_column_visibility.py` (gồm automated guard kiểm tra 100% caller của `saved_view_toolbar` và `dff_column_picker`), cập nhật `tests/unit/test_dff_recon_tables.py`, `tests/unit/test_dff_report_tables.py`.
- **Kiểm tra**: `uv run pytest tests/unit/test_table_column_visibility.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py tests/unit/test_page_lookups.py tests/unit/test_page_registry_guard.py -v`.

## Bước 3 — Kiểm thử E2E Playwright, ghi nhớ bài học `UI-006` (cho cả màn hình tương lai) & đóng cổng chất lượng
- **File sửa**:
  - `tests/e2e/test_cau_hinh_dff_e2e.py`: bổ sung kịch bản E2E kiểm chứng nút `Ẩn/hiện cột (k/N)` (tắt cột chuẩn → bật lại cột chuẩn vẫn đứng trước cột mở rộng, kiểm tra trên cả Tabulator `/report-studio` và `dmc.Table` `/data-sources`, kiểm tra `Khôi phục gốc`, responsive `1440×900` & `1366×768`).
  - `docs/ai-memory/lessons/UI-006-dff-table-standalone-column-and-runtime-picker.md` & `.agents/rules/ui-dash.md`: ghi rõ quy tắc bắt buộc cho cả các màn hình danh sách phát sinh trong tương lai; chạy `uv run poe memory-reindex`, `uv run poe memory-check`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run poe test-engine`.
