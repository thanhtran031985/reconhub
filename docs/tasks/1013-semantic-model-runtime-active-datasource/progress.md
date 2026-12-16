# Tiến độ — 1013-semantic-model-runtime-active-datasource

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Tầng phân giải Data Source Active lúc Runtime (`source_conn` & `semantic_model`) | ✅ | 2026-12-15 | — |
| 2 | Đồng bộ Validation, Semantic Query, AI Analyst, Report Run/LOV & Hiển thị Model Studio | ✅ | 2026-12-15 | — |

### Đã thực hiện
1. **Tầng phân giải Data Source active runtime (`app/services/source_conn.py`)**:
   - Thêm `resolve_active_data_source(conn, preferred_ds_id)` và `resolve_active_data_source_id(preferred_ds_id)`.
   - Ưu tiên nguồn gắn trên model nếu `IS_ACTIVE == 'Y'`; khi nguồn gốc tắt, tự động tìm nguồn `IS_ACTIVE == 'Y'` cùng `DB_TYPE` và `PURPOSE` (loại trừ `METADATA`), xếp hạng theo khớp `DEFAULT_SCHEMA`/`USERNAME`, `UPDATED_AT DESC, ID ASC`.
2. **Đồng bộ Semantic Model & Validation & Query & AI Analyst**:
   - `app/services/semantic_model.py`: cập nhật `resolve_model_runtime_ds_map`, `load_version_bundle`, `_assemble_model_item`, `_build_model_responses_batch`, `add_table_to_draft`, `discover_source_objects`; bổ sung `configured_data_source_id`, `configured_data_source_name`, `is_fallback_data_source`.
   - `app/services/semantic_model_validate.py`: cập nhật `profile_relationship_data`, `_run_model_validation` (cảnh báo `RUNTIME_FALLBACK_DATASOURCE`), `publish_model_version`.
   - `app/services/semantic_query.py`: làm mới thông tin `data_source` runtime trong `load_bundle_cached` để nhận thay đổi active ngay lập tức.
   - `app/services/ai_analyst.py`: resolve `data_source_id` active trong `sample_dimension_values`.
3. **UI Model Studio (`app/ui/pages/report_model_studio.py`)**:
   - Hiển thị badge nguồn dữ liệu đang chạy thực tế (`Nguồn: <tên>` hoặc `Nguồn: <tên> (thay thế)` kèm tooltip giải thích) trên header Model Studio.
4. **Kiểm thử & Chất lượng**:
   - `tests/unit/test_semantic_model_runtime_ds.py` (5/5 passed) và hồi quy semantic model/query (69/69 passed).
   - `uv run poe typecheck`: 0 lỗi trên 316 file.
   - `uv run poe lint`: 0 lỗi.
   - `uv run poe security-check`: đạt toàn bộ.
