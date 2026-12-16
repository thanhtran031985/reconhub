# 114-report-studio-extended-charts — Bổ sung 2 nhóm biểu đồ mở rộng cho Report Studio (Tỷ trọng/Phân cấp & Xu hướng/So sánh)

- Mã: `TASK_114_REPORT_STUDIO_EXTENDED_CHARTS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-03 - Giai đoạn: GĐ3 - Phụ thuộc: 109, 113 - Nhánh git: feat/114-report-studio-extended-charts Mở rộng hệ thống visual của Report Studio và Report Viewer (hiện mới có 5 loại V1: `TABLE`, `MATRIX`, `KPI`, `BAR`, `LINE`) bằng **2 nhóm biểu đồ mới** dùng chung chuẩn `dcc.Graph` (Plotly) đồng bộ theme Sáng/Tối từ `tokens.json`:

# 114-report-studio-extended-charts — Bổ sung 2 nhóm biểu đồ mở rộng cho Report Studio (Tỷ trọng/Phân cấp & Xu hướng/So sánh)

- Ngày tạo: 2026-12-03
- Giai đoạn: GĐ3
- Phụ thuộc: 109, 113
- Nhánh git: feat/114-report-studio-extended-charts

## Mục tiêu
Mở rộng hệ thống visual của Report Studio và Report Viewer (hiện mới có 5 loại V1: `TABLE`, `MATRIX`, `KPI`, `BAR`, `LINE`) bằng **2 nhóm biểu đồ mới** dùng chung chuẩn `dcc.Graph` (Plotly) đồng bộ theme Sáng/Tối từ `tokens.json`:
1. **Nhóm 1 — Biểu đồ tỷ trọng & phân cấp:** `PIE` (Biểu đồ tròn), `DONUT` (Biểu đồ vòng), `TREEMAP` (Biểu đồ phân cấp ô).
2. **Nhóm 2 — Biểu đồ xu hướng & so sánh mở rộng:** `AREA` (Biểu đồ vùng / vùng xếp chồng), `COMBO` (Biểu đồ kết hợp Cột + Đường, hỗ trợ 2 trục Y), và mở rộng tùy chọn cấu hình cho `BAR` (`stacked` xếp chồng, `horizontal` cột ngang).

## Phạm vi
- **Database & Migration:** Cập nhật constraint `ck_recon_rpt_visual_type` trên `RECON_RPT_VISUAL` trong `app/db/metadata.py` (hỗ trợ `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`); tạo Alembic migration (hỗ trợ SQLite batch mode và Oracle); chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` và `docs/data-model/schema-history.json`.
- **Schemas & Query Planner:** Cập nhật `app/schemas/report_studio.py` (`VISUAL_TYPES`, `WELL_ROLES` nếu thêm `Y2` cho `COMBO` hoặc `PARENT` cho `TREEMAP`), `app/engine/semantic_sql.py` và `app/services/semantic_query.py` để áp dụng giới hạn điểm biểu đồ (`chart_max_points`) và group-by cho các loại chart mới.
- **Service Report Studio:** Cập nhật `app/services/report_studio.py` (`_VISUAL_WELLS`, rule kiểm tra well bắt buộc/tùy chọn, remap well khi đổi loại visual, preview và publish).
- **UI Components & Studio/Viewer:**
  - `app/ui/components/semantic_visuals.py`: render Plotly `pie` (`hole=0` cho `PIE`, `hole=0.55` cho `DONUT`), `treemap`, `scatter` (`fill="tozeroy"` / `stackgroup` cho `AREA`), `COMBO` (`bar` + `scatter` 2 trục Y), và `BAR` hỗ trợ `barmode="stack"` / `orientation="h"` qua `visual["config"]`; đảm bảo đủ 4 trạng thái (Loading, Empty, Error+Retry, Data) và Light/Dark mode.
  - `app/ui/pages/report_studio.py`: bổ sung `_VISUAL_TYPE_ORDER`, `_VISUAL_TYPE_META`, `_VISUAL_WELLS_UI`, `_REMAP_WELL`, và phần cấu hình nâng cao ở panel phải (chọn Bar xếp chồng/ngang, Area xếp chồng, Donut/Pie hiển thị %/nhãn).
  - `app/ui/pages/report_viewer.py`: kiểm tra hiển thị và xuất XLSX/CSV từng visual cho các loại chart mới.
- **Tests:** Unit test schema/migration/validation/render (`tests/unit/test_report_studio_persistence.py`, `tests/unit/test_report_studio_ui.py`) và E2E (`tests/e2e/test_report_studio_e2e.py`).

## Ngoài phạm vi
- Không thêm `GAUGE` hay nâng cấp `KPI` Target/Trend (thuộc nhóm chỉ số, làm ở task riêng nếu cần).
- Không chuyển sang thư viện chart khác (như Recharts của DMC); giữ nhất quán 100% Plotly (`dcc.Graph`).
- Không làm Drill-through liên trang khi click vào lát cắt Pie/Treemap.

## Thiết kế
- `designs/components/DataGrid`
- `designs/components/EmptyState`
- `designs/components/Button`
- `designs/components/Alert`
- `designs/tokens.json` (Light/Dark chart palette), `.agents/rules/ui-dash.md`

## Spec liên quan
- `docs/tasks/109-report-studio-viewer/task.md`
- `docs/tasks/113-semantic-viewer-sql-chart-layout/task.md`
- `app/ui/components/semantic_visuals.py`
- `app/ui/pages/report_studio.py`

## Quyết định kiến trúc
1. **Dùng chung `dcc.Graph` (Plotly):** Tận dụng hạ tầng Plotly sẵn có, không cài thêm thư viện ngoài; đồng bộ `_CHART_LIGHT` / `_CHART_DARK` / `_CHART_SERIES` từ `tokens.json` và giữ `displayModeBar=False`.
2. **Tái sử dụng `BAR` cho Stacked / Horizontal:** Thay vì tạo quá nhiều `VISUAL_TYPE` rời rạc trong DB, `BAR` giữ nguyên loại `BAR` và dùng `config.bar_mode` (`"group"` | `"stack"`) + `config.orientation` (`"v"` | `"h"`), giúp chuyển đổi qua lại không làm mất cấu hình Data Wells.
3. **Well cho `COMBO` và `TREEMAP`:**
   - `PIE` / `DONUT`: dùng `X` (nhãn phân nhóm) và `Y` (1 Measure giá trị).
   - `TREEMAP`: dùng `X` (1–2 Dimension cấp cha/con) và `Y` (1 Measure).
   - `AREA`: dùng `X`, `Y`, `SERIES` (giống `LINE`, thêm `config.stacked` bật `stackgroup`).
   - `COMBO`: dùng `X`, `Y` (cột — trục trái), `Y2` (đường — trục phải).

## Các bước
### Bước 1 — DB Constraint `RECON_RPT_VISUAL`, Migration & Schema Introspect
- Làm: Cập nhật `ck_recon_rpt_visual_type` trong `app/db/metadata.py` bổ sung `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO`; tạo Alembic migration mới (chạy được trên SQLite batch mode và Oracle); chạy `uv run poe schema-introspect`.
- Test viết trước: Mở rộng `tests/unit/test_report_studio_persistence.py` kiểm tra migration upgrade/downgrade và constraint chấp nhận 5 loại visual mới, từ chối giá trị lạ.
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_persistence.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py -v` và `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Schemas, Query Planner & Service Validation
- Làm: Cập nhật `app/schemas/report_studio.py` (`VISUAL_TYPES`, `WELL_ROLES` thêm `Y2`), `app/engine/semantic_sql.py` & `app/services/semantic_query.py` (xử lý `chart_max_points` cho các loại chart mới), và `app/services/report_studio.py` (`_VISUAL_WELLS`, validation well, preview, publish, clone).
- Test viết trước: Mở rộng `tests/unit/test_report_studio_persistence.py` và `tests/unit/test_semantic_query_planner.py` kiểm tra validate thiếu/thừa well cho `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO` và sinh SQL đúng.
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_persistence.py tests/unit/test_semantic_query_planner.py -v` → xanh.

### Bước 3 — Render Plotly cho 2 nhóm biểu đồ (`semantic_visuals.py`)
- Làm: Mở rộng `app/ui/components/semantic_visuals.py` render `PIE`, `DONUT`, `TREEMAP`, `AREA`, `COMBO` và `BAR` (`stack`/`horizontal`), bao gồm chế độ `schema` preview, 4 trạng thái (Loading/Empty/Error+Retry/Data), banner cắt ngắn (`truncated`) và theme Light/Dark.
- Test viết trước: Mở rộng `tests/unit/test_report_studio_ui.py` kiểm tra cấu trúc Plotly trace/layout sinh ra cho từng loại biểu đồ ở cả Light và Dark mode.
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_ui.py -v` → xanh.

### Bước 4 — Tích hợp UI Report Studio Designer & Report Viewer
- Làm: Cập nhật `app/ui/pages/report_studio.py` (danh sách loại visual mới với icon Lucide, hướng dẫn Data Well, `_REMAP_WELL`, panel cấu hình `config` cho `BAR`/`AREA`/`DONUT`/`COMBO`). Kiểm tra `app/ui/pages/report_viewer.py` hiển thị và per-visual export XLSX/CSV hoạt động với các loại mới.
- Test viết trước: Mở rộng `tests/unit/test_report_studio_ui.py` và `tests/unit/test_report_viewer_semantic.py` kiểm tra chọn/đổi loại visual, remap well và export từng visual.
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_ui.py tests/unit/test_report_viewer_semantic.py -v` → xanh.

### Bước 5 — Kiểm thử E2E & Tổng kiểm tra chất lượng
- Làm: Bổ sung kịch bản Playwright trong `tests/e2e/test_report_studio_e2e.py` tạo và xem trước các loại chart mới trên Studio & Viewer ở `1440×900` và `1366×768` (Light/Dark), kiểm tra zero console/callback errors. Chạy toàn bộ kiểm tra dự án.
- Test viết trước: `tests/e2e/test_report_studio_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run poe e2e` → toàn bộ xanh.

## Chấp nhận khi
- [ ] Hỗ trợ đầy đủ nhóm 1 (`PIE`, `DONUT`, `TREEMAP`) và nhóm 2 (`AREA`, `COMBO`, `BAR` stacked/horizontal) trong Report Studio Designer và Report Viewer.
- [ ] Export XLSX/CSV từng visual hoạt động bình thường cho các loại biểu đồ mới.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine`, `uv run poe e2e` xanh 100%.

### Data Model Impact
- [ ] Migration cập nhật (`RECON_RPT_VISUAL.VISUAL_TYPE` check constraint).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- `TREEMAP` cần hỗ trợ tối đa mấy cấp Dimension ở well `X` (mặc định đề xuất 1–2 cấp)?
