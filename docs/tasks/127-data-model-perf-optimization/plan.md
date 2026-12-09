# Implementation Plan — Task 127: Tối ưu hiệu năng trang Mô hình dữ liệu (`/data-model`)

## 1. Tra cứu 2 chiều (Benchmark)

### 1.1 Nội bộ codebase ReconHub
- **Engine singleton (`app/db/engine.py`)**: Task 118 đã chuẩn hóa `get_recon_engine()` dùng `_ENGINE_CACHE` theo URL và SQLite file dùng `NullPool` kèm 4 PRAGMA mỗi lần `connect`. Tuy nhiên `app/services/schema_drift.py:L211` và `app/services/data_model.py:L56` vẫn còn code cũ gọi `engine.dispose()` trên singleton này.
- **TTL Cache chuẩn dự án (`app/services/webhook_outbound.py`, `app/services/perm.py`)**: Dự án dùng cache nội bộ gọn nhẹ với `threading.Lock` + `time.monotonic()` + hàm `invalidate_*_cache()` rõ ràng (không cần Redis/thư viện ngoài).
- **Kinh nghiệm tối ưu Dash/Mantine (`app/ui/pages/data_model.py`, hồi quy 2026-11-10)**: Trước đây ~5.000 node DMC từng block main thread ~70s trên VM, đã tách clientside zoom/selection/panel-toggle. Phần còn lại là bản thân cây component lúc initial mount và khi đổi search/domain/mode vẫn còn ~2.200+ Mantine wrappers + 450 `DashIconify` + 3 callback Drawer ẩn.
- **Chuẩn token & Dark Mode (`tests/unit/test_dark_mode73.py`, `app/ui/assets/custom.css`)**: Mọi class CSS mới dùng biến token `var(--mantine-color-...)` / `var(--primary)` / `var(--line)`, không dùng màu hex cứng trong page hay `c="dark"`.

### 1.2 Chuẩn ngành / Big Tech
- **SQLAlchemy / Metadata Introspection (Databricks / DBeaver / pgAdmin)**: Luôn mượn 1 session/connection cố định cho toàn bộ chu kỳ schema introspection, lọc bảng hệ thống/tạm ở tầng danh sách tên bảng trước khi truy vấn catalog chi tiết, và cache schema snapshot theo TTL + invalidation chủ động khi người dùng nhấn Refresh/Sync.
- **Large Diagram & Explorer UI (Figma / Supabase Schema Visualizer / Linear)**: Các node lặp hàng nghìn lần (cột ERD, dòng tree item) render bằng DOM thuần nhẹ (`div`/`span` + class CSS tĩnh thay vì UI-library styled wrappers có runtime theme hooks), dùng native `title` hoặc singleton popover thay vì mount hàng trăm Tooltip/Menu portal nặng, và áp dụng lazy mounting cho Drawer/Modal đang đóng.

## 2. Applicable lessons (từ `docs/ai-memory/`)
- `UI-001`, `UI-006`, `UI-007`, `UI-008`, `UI-009`, `UI-010`, `UI-011`, `API-001`.
- Lưu ý kiểm soát trọng yếu:
  - `UI-010`: Không bọc thêm wrapper `flex: 1` sai làm gãy chiều cao cuộn `#data-model-canvas-container` (`overflow: auto` trong container cha `minHeight: 0`).
  - `UI-008`/`UI-009`: Không thay đổi cấu trúc panel toggle hay re-mount Output IDs của `update_workspace`.
  - `UI-006`: Đảm bảo đầy đủ `aria-label`, `aria-selected`, `aria-expanded`, và tương phản tốt ở cả Light & Dark Mode.

## 3. Ponytail design checks
- **Tái sử dụng helper có sẵn**: Giữ nguyên `layout_entities`, `relationship_lines`, `filter_tables`, `matching_columns`, `health_badge`, `empty_state`, `alert_box`, `drawer_right`.
- **Chống N+1 / reflection thừa**:
  - Giảm SQLite `connect` count trong `inspect_live_db` từ ~474 xuống **1**.
  - Giảm `get_unique_constraints` từ 2 lần/bảng xuống **1**.
  - Bỏ qua bảng `alembic_version` và `RECON_DS_*` trước khi reflect chi tiết.
- **Bảo toàn RBAC & READ ONLY**:
  - `get_data_model` giữ `@requires_menu("data_model")`; `sync_schema` giữ `@requires_menu("data_model")` + `require_admin`.
  - `/data-model` tuyệt đối chỉ đọc; không thêm bất kỳ nút hay hành động sửa DB nào.
- **Tương thích ngược test contract**:
  - Giữ chữ ký `get_data_model(ctx, data_dir=None)` (1 arg bắt buộc) để tương thích monkeypatch trong `test_layout_skeletons_and_retry`.
  - Giữ tham số `opened: bool | None = True` mặc định trên `handle_history_timeline`, `handle_drift_list`, `handle_drift_copy` để unit test gọi trực tiếp không cần đổi chữ ký.
  - Giữ nguyên mọi pattern-matching ID (`dm-entity`, `dm-rel-line`, `dm-table-item`, `dm-table-menu`, `dm-group-toggle`, `dm-retry-btn`, `dm-resync-btn`, `dm-rel-nav`) và `data-*` attributes.

## 4. Data Model Impact
- **Không thay đổi schema DB** (không thêm/sửa bảng, cột, index, FK hay migration). Không cần tạo Alembic revision. Vẫn chạy `uv run poe schema-introspect --check` để xác nhận manifest đồng bộ 100%.

## 5. Kế hoạch triển khai chi tiết
1. **Gói 1 — Backend Reflection & Caching (TDD)**:
   - Viết test mới trong `tests/unit/test_schema_inspector.py` (đếm số kết nối `connect` == 1, đếm số lần gọi `get_unique_constraints` == 1/bảng, `skip_tables` bỏ qua `RECON_DS_*`), `tests/unit/test_schema_drift.py` (không dispose singleton engine, bỏ qua `RECON_DS_*` trước khi reflect), và `tests/unit/test_page_data_model.py` (cache hit cho `load_manifest`/`load_history`/`_live_drift`, `sync_schema` force refresh và cập nhật cache).
   - Cập nhật `app/services/schema_inspector.py`, `app/services/schema_drift.py`, `app/services/data_model.py`.
2. **Gói 2 — Frontend DOM/React Slimming & Lazy Drawers (TDD)**:
   - Viết test mới trong `tests/unit/test_page_data_model.py` (kiểm tra `render_canvas` không dùng `dmc.Text`/`dmc.Stack`/`dmc.Group` trong entity/column; `render_explorer` không dùng `dmc.Tooltip` và số `DashIconify` <= 10; `handle_history_timeline`/`handle_drift_list`/`handle_drift_copy` trả `dash.no_update` khi `opened=False` và render đủ khi `opened=True`).
   - Thêm các class token-only vào `app/ui/assets/custom.css` (`.dm-explorer-list`, `.dm-group-inner`, `.dm-table-btn-inner`, `.dm-table-name`, `.dm-table-cnt`, `.dm-more-glyph`, `.dm-entity-body`, `.dm-entity-head`, `.dm-entity-name`, `.dm-entity-cnt`, `.dm-col-name`, `.dm-col-type`).
   - Tối ưu `render_canvas`, `_render_table_row`, `render_explorer`, và 3 callback Drawer trong `app/ui/pages/data_model.py`.
3. **Đo hiệu năng & E2E Playwright**:
   - Đo benchmark Python trước/sau (`_live_drift` cold & warm, `render_explorer` nodes/bytes, `render_canvas` nodes/bytes).
   - Viết và chạy `tests/e2e/test_data_model_e2e.py` trên Chromium thật ở `1440×900` và `1366×768` (Light & Dark), kiểm tra thời gian tải thực tế, lọc/tìm kiếm, chọn bảng, zoom/fit, mở History Drawer, thu/mở panel, 0 console/page/HTTP>=400 error.
4. **Rà soát `ponytail-review` & đóng task**:
   - Chạy `lint`, `typecheck`, `security-check`, `memory-check`, `schema-introspect --check`, pytest unit + E2E.
   - Rà soát diff theo `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.
