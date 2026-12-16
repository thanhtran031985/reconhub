# Task 127 — Tối ưu hiệu năng trang Mô hình dữ liệu (`/data-model`)

- Mã: `TASK_127_DATA_MODEL_PERF_OPTIMIZATION`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Giảm thời gian mở và thao tác trang **Mô hình dữ liệu** (`/data-model`) từ ~12–15 giây xuống dưới 1–2 giây trên máy dev Windows/SQLite (và dưới 0.5 giây ở các lần tải lại ấm), đồng thời giảm tải DOM/React trên trình duyệt mà vẫn giữ nguyên 100% tính năng, giao diện Fluent Compact + Dark Mode, chế độ chỉ đọc (READ ONLY) và toàn bộ test contract hiện có.

# Task 127 — Tối ưu hiệu năng trang Mô hình dữ liệu (`/data-model`)

## Mục tiêu
Giảm thời gian mở và thao tác trang **Mô hình dữ liệu** (`/data-model`) từ ~12–15 giây xuống dưới 1–2 giây trên máy dev Windows/SQLite (và dưới 0.5 giây ở các lần tải lại ấm), đồng thời giảm tải DOM/React trên trình duyệt mà vẫn giữ nguyên 100% tính năng, giao diện Fluent Compact + Dark Mode, chế độ chỉ đọc (READ ONLY) và toàn bộ test contract hiện có.

## Nguyên nhân gốc đã đo đạc
1. **N+1 kết nối SQLite `NullPool` + PRAGMA trong `inspect_live_db`** (`app/services/schema_inspector.py`): gọi `inspect(engine)` thay vì `with engine.connect() as conn: inspect(conn)`. Mỗi lệnh reflect (`get_pk_constraint`, `get_foreign_keys`, `get_unique_constraints` × 2, `get_columns`, `get_indexes`) mở mới một kết nối SQLite và chạy lại 4 PRAGMA (~15–20 ms × ~474 lần = **~12.1 giây**). Ngoài ra `get_unique_constraints` bị gọi 2 lần/bảng, và bảng động `RECON_DS_*`/`alembic_version` vẫn bị reflect trước khi lọc bỏ.
2. **Dispose singleton engine & thiếu cache metadata/drift** (`app/services/schema_drift.py`, `app/services/data_model.py`): gọi `engine.dispose()` lên singleton trả về từ `get_recon_engine()`, và đọc/parse lại file JSON + reflect live DB ở mọi lần mở trang cũng như 2 lần liên tiếp trong `handle_sync_run`.
3. **Cây component Dash/Mantine quá nặng và 3 callback Drawer chạy thừa khi mới tải trang** (`app/ui/pages/data_model.py`):
   - `render_canvas`: ~4.573 node / ~488 KB JSON (2.014+ `dmc.Text` + 75 `dmc.Stack`/`dmc.Group` cho 75 bảng & 1.007 cột).
   - `render_explorer`: ~1.292 node / ~137 KB JSON (75 `dmc.Tooltip` + 75 `dmc.Menu` + 375 `dmc.MenuItem` chứa 450 `DashIconify`).
   - `handle_history_timeline`, `handle_drift_list`, `handle_drift_copy`: chạy ngay lúc mở trang dù 2 Drawer đang đóng (`opened=False`), đẩy thêm `216.8 KB × 3` qua mạng và dựng sẵn 884+ node timeline ẩn.

## Phạm vi công việc
### Gói 1 — Backend Reflection & Caching
1. `app/services/schema_inspector.py`:
   - `inspect_live_db(engine, *, skip_tables=None)` dùng duy nhất 1 connection (`with engine.connect() as conn: insp = inspect(conn)`).
   - Chỉ gọi `insp.get_unique_constraints(name)` 1 lần mỗi bảng.
   - Bỏ qua bảng khớp `skip_tables(name)` ngay trước khi reflect cột/khóa/index.
2. `app/services/schema_drift.py`:
   - Truyền `skip_tables=_is_dynamic_or_ignored_table` vào `inspect_live_db`.
   - Không `dispose()` shared singleton engine của `get_recon_engine()`.
3. `app/services/data_model.py`:
   - Không `dispose()` shared singleton engine trong `_live_drift()`.
   - Cache đọc file `load_manifest` và `load_history` theo `(resolved_path, mtime_ns, size)` có `threading.Lock`.
   - Cache `_live_drift()` theo `(url, id(engine))` với TTL 60 giây (`DRIFT_CACHE_TTL_SECONDS = 60.0`), hỗ trợ `force_refresh=True` và hàm `invalidate_data_model_cache()`.
   - `sync_schema()` vô hiệu cache và gọi `_live_drift(force_refresh=True)` để kiểm tra DB trực tiếp và cập nhật cache cho lần reload ngay sau đó.

### Gói 2 — Frontend DOM/React Slimming & Lazy Drawers
4. `app/ui/pages/data_model.py` + `app/ui/assets/custom.css`:
   - `render_canvas`: thay toàn bộ `dmc.Stack`, `dmc.Group`, `dmc.Text` bên trong 75 entity card & 1.007 dòng cột bằng `html.Div`/`html.Span` nhẹ + CSS class dùng design token trong `custom.css`, giữ nguyên 100% `id`, `data-*`, class highlight (`.selected`, `.related`, `.dimmed`, `.dm-match`), marker (`◆`, `↗`, `◆↗`, `U`), và layout tọa độ.
   - `render_explorer`: thay 75 `dmc.Tooltip` bằng thuộc tính HTML `title=description`; thay `dmc.Group`/`dmc.Text` bên trong dòng bảng & header nhóm bằng `html.Span`/`html.Div` nhẹ; loại bỏ 450 `DashIconify` thừa bên trong 75 nút thao tác và 375 `dmc.MenuItem` đang đóng (giữ nguyên toàn bộ ID `dm-table-menu`, label và tính năng).
   - Lazy Drawers: `handle_history_timeline`, `handle_drift_list`, `handle_drift_copy` nhận thêm `Input(..., "opened")` (mặc định `opened=True` khi gọi trực tiếp trong test), bật `prevent_initial_call=True` và trả `dash.no_update` khi `opened is False`.

## Không làm trong task này
- Không thay đổi schema DB, không thêm bảng/cột/migration (chỉ READ ONLY).
- Không cài thêm thư viện ngoài Stack.
- Không thay đổi logic phân quyền `data_model` / `require_admin`.

## Các bước thực hiện
1. Tạo hồ sơ task 127 & chốt test contract tương thích ngược.
2. Triển khai Gói 1 (Backend Reflection & Caching) theo TDD + benchmark Python.
3. Triển khai Gói 2 (DOM/React Slimming, Token CSS & Lazy Drawers) theo TDD + benchmark payload/node.
4. Kiểm thử Playwright E2E trên Chromium thật (`1440×900` & `1366×768`, Light & Dark), đo tốc độ tải trang thực tế.
5. Chạy toàn bộ gate kiểm tra (`lint`, `typecheck`, `security-check`, `memory-check`, `schema-introspect --check`, pytest) và audit `ponytail-review` đạt `Verdict: Ship.`.

## Chấp nhận khi
- [ ] `inspect_live_db` chỉ mở **1** kết nối duy nhất trên toàn bộ 75+ bảng, chỉ gọi `get_unique_constraints` 1 lần/bảng và bỏ qua `RECON_DS_*` / `alembic_version`.
- [ ] Thời gian `_live_drift()` lạnh giảm từ ~12s xuống < 0.6s; lần tải ấm trong TTL < 5ms; `sync_schema` luôn làm mới kết quả drift trực tiếp.
- [ ] `render_canvas` không còn Mantine wrapper (`dmc.Text`/`dmc.Stack`/`dmc.Group`) bên trong entity/column; JSON payload giảm ≥ 45%.
- [ ] `render_explorer` bỏ 75 `dmc.Tooltip` và giảm > 90% số `DashIconify`, vẫn giữ nguyên đầy đủ menu ngữ cảnh, tooltip mô tả, tìm kiếm, chọn bảng và phím tắt.
- [ ] 3 callback Drawer không chạy lúc mới tải trang (`prevent_initial_call=True` + guard `opened is False`), vẫn hoạt động đầy đủ khi mở History Drawer và Drift Drawer.
- [ ] Toàn bộ 65+ unit test hiện có (`test_page_data_model.py`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_dark_mode73.py`) + unit test mới + E2E Playwright xanh 100%, 0 lỗi console/page/HTTP >= 400.
- [ ] `uv run poe lint`, `typecheck`, `security-check`, `memory-check`, `schema-introspect --check` xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.
