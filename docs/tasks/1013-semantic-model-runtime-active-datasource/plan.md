# Kế hoạch — 1013-semantic-model-runtime-active-datasource

## Giả định đang dùng
- Cột `RECON_RPT_MODEL.DATA_SOURCE_ID` giữ nguyên làm cấu hình gốc/ưu tiên ban đầu (không đổi schema DB, không tự ý ghi đè DB khi fallback lúc runtime).
- Khi Data Source gốc bị vô hiệu hóa (`IS_ACTIVE != 'Y'`), hệ thống chỉ fallback sang Data Source đang `IS_ACTIVE = 'Y'` có **cùng `DB_TYPE` và `PURPOSE`** (tuyệt đối không fallback chéo sang `METADATA` hoặc `DATASET`).
- Khi có nhiều nguồn cùng `(DB_TYPE, PURPOSE)` đang active, ưu tiên nguồn trùng `DEFAULT_SCHEMA` (hoặc `USERNAME`), sau đó `UPDATED_AT DESC, ID ASC`.

## Đối chiếu chuẩn ngành & nội bộ
- **Nội bộ ReconHub**:
  - `app/services/data_source.py` (`activate_data_source`, `get_active_environment`): xác định môi trường active dựa trên `IS_ACTIVE == 'Y'` và `UPDATED_AT DESC`.
  - `app/services/source_conn.py` (`open_source_connection`): điểm mở kết nối Oracle tập trung.
  - `app/services/semantic_query.py` (`load_bundle_cached`): đã có cơ chế làm mới live metadata (`STATUS`, `ACTIVE_VERSION_ID`) trên bản sao cache LRU.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **dbt (Profiles & Target Switching)** | Tách định nghĩa model logic khỏi kết nối vật lý; chuyển target `dev` -> `prod` lúc runtime mà không sửa model. | Cần file profile riêng ngoài DB metadata. | Giữ `DATA_SOURCE_ID` trên `RECON_RPT_MODEL` làm ưu tiên số 1, tự động resolve sang `RECON_DATA_SOURCE` đang `IS_ACTIVE='Y'` lúc runtime. |
| **Power BI Service (Data Source Binding)** | Giữ nguyên semantic model và tự động trỏ kết nối sang nguồn hoạt động theo môi trường; báo rõ nguồn kết nối trên Studio. | Cấu hình binding rule phức tạp cho nhiều workspace. | Khớp tự động gọn nhẹ theo `(DB_TYPE, PURPOSE, DEFAULT_SCHEMA)` và hiển thị badge nguồn runtime trên header Model Studio. |
| **Metabase / Looker (Active Connection Resolution)** | Không hardcode ID kết nối chết trong query; mọi truy vấn đi qua lớp resolve connection active tại thời điểm chạy. | Nguy cơ chạy nhầm DB khác loại nếu thiếu ràng buộc. | Siết chặt khớp `DB_TYPE` + `PURPOSE`, chặn `METADATA`, ném `ServiceError` rõ ràng khi không còn nguồn active. |

## Thiết kế tái sử dụng & chống hardcode
- **Helper dùng chung**: `resolve_active_data_source(conn, preferred_ds_id)` và `resolve_active_data_source_id(preferred_ds_id)` đặt tại `app/services/source_conn.py` (không phụ thuộc ngược vào `semantic_model.py`, tránh circular import) để `semantic_model.py`, `semantic_model_validate.py`, `semantic_query.py`, `ai_analyst.py` dùng chung một quy tắc duy nhất.
- **Điểm ràng buộc cố định bắt buộc**: Khớp cùng `DB_TYPE` và `PURPOSE` (và cấm fallback với `PURPOSE == 'METADATA'`) để đảm bảo an toàn kiểu SQL và cô lập kho metadata nội bộ.

## Applicable lessons (`docs/ai-memory/README.md`)
- **`DB-002`**: Tương thích SQLite/Oracle — truy vấn `RECON_DATA_SOURCE` bằng SQLAlchemy Core chuẩn và sắp xếp thứ tự ưu tiên bằng Python thuần (tránh khác biệt `NULLS LAST` giữa SQLite và Oracle).
- **`SEC-001`**: Bảo toàn kiểm quyền & bí mật — `_check_prod_admin` trong `semantic_query.py` kiểm tra trên `effective_ds_id` (ngăn user thường chạy trực tiếp nguồn `PROD` khi fallback); không đưa `PASSWORD_ENC` vào dict trả ra UI/Store.
- **`UI-014`**: Không thêm banner/Alert diễn giải trạng thái thừa trên Model Studio — dùng `dmc.Badge` + `dmc.Tooltip` gọn trên cùng hàng header.
- **`UI-015`**: Không thêm callback hoặc pattern-matching ID mới gây re-render thừa trên Model Studio.

## Khối kiểm soát `ponytail-review`
- **Tái sử dụng helper**: Dùng chung `resolve_active_data_source` thay vì lặp lại logic truy vấn `IS_ACTIVE` ở từng service.
- **Chống N+1**: `resolve_model_runtime_ds_map` nạp toàn bộ `RECON_DATA_SOURCE` liên quan và nhóm nguồn active `(DB_TYPE, PURPOSE)` chỉ bằng tối đa 2 truy vấn batch cho cả danh sách model ở `/report-models`.
- **Kiểm quyền server-side**: Giữ nguyên `@requires_menu(...)` trên mọi service và kiểm tra `_check_prod_admin(conn, effective_ds_id, admin)` khi thực thi truy vấn.

## Các bước
### Bước 1 — Tầng phân giải Data Source Active lúc Runtime (`source_conn.py` & `semantic_model.py`)
- Bổ sung `resolve_active_data_source` và `resolve_active_data_source_id` trong `app/services/source_conn.py`.
- Cập nhật `app/services/semantic_model.py` (`_ds_row_to_summary`, `_ds_summary_map`, `resolve_model_runtime_ds_map`, `load_version_bundle`, `_assemble_model_item`, `_build_model_responses_batch`, `add_table_to_draft`, `discover_source_objects`).
- Kiểm tra: `uv run pytest tests/unit/test_semantic_model_runtime_ds.py -q`.

### Bước 2 — Đồng bộ Validation, Semantic Query, AI Analyst & UI Model Studio
- Cập nhật `app/services/semantic_model_validate.py` (`profile_relationship_data`, `_run_model_validation`, `publish_model_version`).
- Cập nhật `app/services/semantic_query.py` (`load_bundle_cached`).
- Cập nhật `app/services/ai_analyst.py` (`sample_dimension_values`).
- Cập nhật `app/ui/pages/report_model_studio.py` (`render_studio_header`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test`.
