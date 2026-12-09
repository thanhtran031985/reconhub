# Quyết định kỹ thuật — Task 127

## Đã chốt
1. **Giữ chữ ký `get_data_model(ctx, data_dir=None)` và không tách `dcc.Interval` cho SQLite**:
   - Với 1-connection reflection (~0.25s cold) + TTL cache 60s (< 0.1 ms warm), `get_data_model(ctx)` đã đủ nhanh mà vẫn giữ `health_status` chính xác ngay từ HTML đầu tiên và tương thích 100% với monkeypatch `lambda ctx: ...` trong `test_layout_skeletons_and_retry`.
2. **Không `dispose()` shared singleton engine từ `get_recon_engine()`**:
   - Từ task 118, `get_recon_engine()` trả singleton cache theo URL; gọi `dispose()` trong `schema_drift.py` và `data_model.py` làm gián đoạn pool dùng chung (đặc biệt trên Oracle).
3. **Cache đọc file JSON theo `(resolved_path, mtime_ns, size)` & cache drift TTL 60s theo `(url, id(engine))`**:
   - Phân tách tự động khi test dùng `tmp_path` SQLite hoặc engine khác nhau.
   - `sync_schema` luôn vô hiệu cache và gọi `_live_drift(force_refresh=True)` để đảm bảo kết quả mới nhất sau khi bấm **Đồng bộ schema**, đồng thời nạp sẵn cache cho lần `get_data_model(ctx)` ngay kế tiếp trong `handle_sync_run`.
4. **Thay `dmc.Tooltip` bằng HTML `title` và lược bỏ `DashIconify` trong 375 `dmc.MenuItem` đang đóng**:
   - Giảm > 95% số React component nặng trong Explorer mà vẫn giữ nguyên `description` trong DOM, đầy đủ 5 hành động ngữ cảnh và `aria-label` tiếp cận.
5. **Lazy Drawers với `prevent_initial_call=True` + default `opened: bool | None = True`**:
   - Loại bỏ 3 callback khởi tạo (650 KB) khi Drawer đang đóng mà vẫn tương thích ngược 100% với unit test gọi trực tiếp hàm Python.
6. **Chuyển 619 nút click (`dm-table-menu`, `dm-table-item`, `dm-entity`, `dm-rel-line`) từ pattern-matching `ALL` sang Event Delegation (`data_model_canvas.js`)**:
   - Loại bỏ hoàn toàn hiện tượng `dash-renderer` block main thread **321,6 giây** khi replace children có 619 wildcard dict IDs, đồng thời tránh ghi lại `data-model-ui-store` khi bấm action (`Xem columns`, `Center`, `Xem relationships`, `Xem lịch sử thay đổi`) ở chế độ `relations`.
   - Giữ nguyên 4 hàm Python cũ (`handle_table_click`, `handle_context_menu`, `handle_entity_click`, `handle_rel_click`) không gắn `@callback(ALL)` để 100% unit test hiện có tiếp tục pass.

## Câu hỏi còn mở
- Không có.
