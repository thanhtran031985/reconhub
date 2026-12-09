# Checklist kiểm thử — Task 127

## Gói 1 — Backend Reflection & Caching
- [x] `test_inspect_live_db_uses_single_connection`: SQLAlchemy `connect` event trên SQLite `NullPool` chỉ bắn đúng 1 lần cho toàn bộ 75 bảng (`452` → `1`).
- [x] `test_inspect_live_db_calls_unique_constraints_once_per_table`: `get_unique_constraints` chỉ gọi 1 lần/bảng (`150` → `75`).
- [x] `test_inspect_live_db_skip_tables_avoids_reflecting_ignored`: bảng `RECON_DS_*` và `alembic_version` bị bỏ qua trước khi reflect cột/FK/index.
- [x] `test_check_live_drift_does_not_dispose_singleton_engine`: `check_live_drift()` không gọi `dispose()` lên singleton `get_recon_engine()`.
- [x] `test_data_model_cache_hit_and_sync_invalidation`: `load_manifest`, `load_history`, `_live_drift` hit cache trong TTL; `sync_schema` force refresh và làm mới cache.
- [x] `test_data_model_live_drift_does_not_dispose_singleton`: `_live_drift()` không gọi `dispose()` lên singleton engine.

## Gói 2 — Frontend DOM/React Slimming & Lazy Drawers
- [x] `test_render_canvas_uses_lightweight_html_nodes`: 0 `dmc.Text`/`dmc.Stack`/`dmc.Group` bên trong entity/column; giữ đủ 75 entity, 94 line, marker, highlight.
- [x] `test_render_explorer_slims_tooltips_and_icons`: 0 `dmc.Tooltip`, 4 `DashIconify` (<= 10), giữ đủ 75 dòng bảng, `title` mô tả, 375 menu ngữ cảnh, không có hành động phá hủy.
- [x] `test_lazy_drawers_skip_when_closed_and_render_when_opened`: `handle_history_timeline`, `handle_drift_list`, `handle_drift_copy` trả `dash.no_update` khi `opened=False` và render đúng khi `opened=True`.
- [x] Toàn bộ 65 unit test cũ trong `tests/unit/test_page_data_model.py` + `test_schema_inspector.py` + `test_schema_drift.py` + `test_dark_mode73.py` xanh 100%.

## E2E Playwright & Quality Gates
- [x] `tests/e2e/test_data_model_e2e.py`: kiểm thử trên Chromium thật (`1440×900` & `1366×768`, Light & Dark), cold/warm load ~1,3–1,6s, bấm Đồng bộ schema 75 bảng ~1,8s (`main_thread_ping < 100ms`), action menu (`Xem columns`, `Center`, `Xem lịch sử`), card ER Diagram đồng bộ `/report-models/1` (94 đường SVG Cubic Bezier, 188 chấm nối, badge `PK`/`FK`/`UQ`, pill phân hệ), `Auto Layout`, `Undo vị trí`, `Fit`, căn lề nút thu nhỏ bảng Chi tiết cân đối (`12px`), 0 console/page/HTTP>=400 error.
- [x] Ghi nhận bài học `UI-012` trong `docs/ai-memory/lessons/` + `uv run poe memory-reindex` & `memory-check` (0 cảnh báo).
- [x] `uv run poe lint` (0 lỗi), `uv run poe typecheck` (257 files, 0 lỗi), `uv run poe security-check` (6/6), `uv run poe memory-check` (OK), `uv run poe schema-introspect --check` (up to date).
- [x] `ponytail-review`: `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.
