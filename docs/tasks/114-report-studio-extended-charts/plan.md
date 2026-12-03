# Kế hoạch — 114-report-studio-extended-charts

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
Pre-implementation checks:
- [UI-001] Mọi helper/component dùng chung giữa report_studio.py và report_viewer.py đặt trong app/ui/components/semantic_visuals.py, tuyệt đối không import từ app/ui/pages/*.
- [UI-001] Kiểm tra import đầu file app/ui/pages/*.py không chứa app.ui.pages; giữ path/path_template trong dash.register_page(...) duy nhất.
Planned regression guards:
- [UI-001] Chạy tests/unit/test_page_registry_guard.py ở các bước UI.
```

## Bước 1 — DB Constraint `RECON_RPT_VISUAL`, Migration & Schema Introspect
- **File tạo/sửa:**
  - `app/db/metadata.py`: mở rộng `ck_recon_rpt_visual_type` thêm `'PIE'`, `'DONUT'`, `'TREEMAP'`, `'AREA'`, `'COMBO'`.
  - `migrations/versions/0022_report_studio_extended_charts.py`: tạo migration cập nhật check constraint trên `RECON_RPT_VISUAL.VISUAL_TYPE` (hỗ trợ SQLite batch mode và Oracle `DROP CONSTRAINT` / `ADD CONSTRAINT`, có `downgrade`).
  - `docs/data-model/schema-manifest.json` & `docs/data-model/schema-history.json` (sinh tự động qua `uv run poe schema-introspect`).
- **Test viết trước:** `tests/unit/test_report_studio_persistence.py` (test `upgrade`/`downgrade` 0022, insert hợp lệ với 5 loại mới, từ chối giá trị ngoài danh sách).
- **Kiểm tra:** `uv run pytest tests/unit/test_report_studio_persistence.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py -v` và `uv run poe schema-introspect --check`.

## Bước 2 — Schemas, Query Planner & Service Validation
- **File sửa:**
  - `app/schemas/report_studio.py`: mở rộng `VISUAL_TYPES` / `VisualType` thêm `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`; mở rộng `WELL_ROLES` / `WellRole` thêm `Y2` (cho `COMBO`).
  - `app/schemas/semantic_query.py`: mở rộng `VISUAL_TYPES` và `SemanticQueryIntent.visual_type` nhận thêm `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`.
  - `app/engine/semantic_sql.py`: mở rộng nhánh `chart_max_points` (`("BAR", "LINE", "PIE", "DONUT", "TREEMAP", "AREA", "COMBO")`).
  - `app/services/report_studio.py`: cập nhật `_VISUAL_WELLS`, rule kiểm tra well bắt buộc (`PIE`/`DONUT`: `X` + 1 `Y`; `TREEMAP`: 1–2 `X` + 1 `Y`; `AREA`: `X` + `Y` + tùy chọn `SERIES`; `COMBO`: `X` + `Y` + `Y2`), thứ tự cột trong `_build_visual_query_intent` (`X` → `SERIES` → `Y` → `Y2`).
- **Test viết trước:** mở rộng `tests/unit/test_report_studio_persistence.py` và `tests/unit/test_semantic_query_planner.py`.
- **Kiểm tra:** `uv run pytest tests/unit/test_report_studio_persistence.py tests/unit/test_semantic_query_planner.py -v`.

## Bước 3 — Render Plotly cho 2 nhóm biểu đồ (`semantic_visuals.py`)
- **File sửa:**
  - `app/ui/components/semantic_visuals.py`: render `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`, và `BAR` (`stack`/`horizontal`), bao gồm chế độ `schema` preview, 4 trạng thái (`loading`, `schema`, `empty`, `error`), `truncated` banner, và Light/Dark palette từ `tokens.json`.
- **Test viết trước:** mở rộng `tests/unit/test_report_studio_ui.py` kiểm tra trace/layout Plotly cho từng loại biểu đồ mới ở Light và Dark mode.
- **Kiểm tra:** `uv run pytest tests/unit/test_report_studio_ui.py tests/unit/test_page_registry_guard.py -v`.

## Bước 4 — Tích hợp UI Report Studio Designer & Report Viewer
- **File sửa:**
  - `app/ui/pages/report_studio.py`: mở rộng `_VISUAL_TYPE_ORDER`, `_VISUAL_TYPE_META`, `_VISUAL_WELLS_UI`, `_WELL_LABELS`, `_REMAP_WELL`, và vùng cấu hình nhanh `config` trong panel phải.
  - `app/ui/pages/report_viewer.py`: kiểm tra hiển thị và xuất XLSX/CSV từng visual với các loại mới.
- **Test viết trước:** mở rộng `tests/unit/test_report_studio_ui.py` và `tests/unit/test_report_viewer_semantic.py`.
- **Kiểm tra:** `uv run pytest tests/unit/test_report_studio_ui.py tests/unit/test_report_viewer_semantic.py tests/unit/test_page_registry_guard.py -v`.

## Bước 5 — Kiểm thử E2E & Tổng kiểm tra chất lượng
- **File sửa:** `tests/e2e/test_report_studio_e2e.py`.
- **Kiểm tra:** `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run poe e2e`.
