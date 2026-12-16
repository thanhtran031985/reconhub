# 1013-semantic-model-runtime-active-datasource — Phân giải Data Source đang Active lúc Runtime cho Semantic Model

- Mã: `TASK_1013_SEMANTIC_MODEL_RUNTIME_ACTIVE_DATASOURCE`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-15 - Giai đoạn: GĐ5 - Phụ thuộc: 02, 106, 107, 108, 109, 1003 - Nhánh git: feat/1013-semantic-model-runtime-active-datasource Khắc phục lỗi `Nguồn dữ liệu ID=... không tồn tại hoặc đã bị vô hiệu hóa` trên Model Studio (`/report-models/<id>`), Report Studio, Semantic Query và AI Analyst khi Data Source gắn lúc tạo model (`RECON_RPT_MODEL.DATA_SOURCE_ID`) bị chuyển sang `IS_ACTIVE = 'N'` và một Data Source thay thế cùng loại đượ

# 1013-semantic-model-runtime-active-datasource — Phân giải Data Source đang Active lúc Runtime cho Semantic Model

- Ngày tạo: 2026-12-15
- Giai đoạn: GĐ5
- Phụ thuộc: 02, 106, 107, 108, 109, 1003
- Nhánh git: feat/1013-semantic-model-runtime-active-datasource

## Mục tiêu
Khắc phục lỗi `Nguồn dữ liệu ID=... không tồn tại hoặc đã bị vô hiệu hóa` trên Model Studio (`/report-models/<id>`), Report Studio, Semantic Query và AI Analyst khi Data Source gắn lúc tạo model (`RECON_RPT_MODEL.DATA_SOURCE_ID`) bị chuyển sang `IS_ACTIVE = 'N'` và một Data Source thay thế cùng loại được kích hoạt (`IS_ACTIVE = 'Y'`).

Cơ chế phân giải thực hiện **động tại thời điểm runtime** thay vì chỉ tin cậy cứng vào `DATA_SOURCE_ID` tĩnh lưu lúc khởi tạo model:
- Nếu `RECON_RPT_MODEL.DATA_SOURCE_ID` đang `IS_ACTIVE = 'Y'`, giữ nguyên nguồn này làm ưu tiên số 1.
- Nếu nguồn gốc bị tắt (`IS_ACTIVE <> 'Y'`) hoặc không còn tồn tại, tự động phân giải sang Data Source đang `IS_ACTIVE = 'Y'` tương thích (cùng `DB_TYPE` và `PURPOSE`, ưu tiên cùng `DEFAULT_SCHEMA`/`USERNAME`, sắp theo `UPDATED_AT DESC, ID ASC`).
- Phản hồi rõ cả `configured_data_source_id` và `data_source_id` thực tế đang chạy ở runtime (`is_fallback_data_source`) lên UI Model Studio để người vận hành nhận biết minh bạch.

## Phạm vi
- `app/services/source_conn.py` & `app/services/data_source.py` (helper dùng chung `resolve_active_data_source_id` / `resolve_active_data_source_row` có kiểm tra tương thích `DB_TYPE`, `PURPOSE`, `DEFAULT_SCHEMA`)
- `app/services/semantic_model.py` (`load_version_bundle`, `_build_model_responses_batch`, `add_table_to_draft`, `discover_source_objects`)
- `app/services/semantic_model_validate.py` (`profile_relationship_data`, `_run_model_validation`)
- `app/services/semantic_query.py` (`_load_plan`, `execute_semantic_preview`, `execute_semantic_query_for_run`, `open_semantic_export_stream`)
- `app/services/ai_analyst.py` (`sample_dimension_values`)
- `app/ui/pages/report_model_studio.py` (hiển thị badge/cảnh báo nhẹ khi model đang chạy bằng nguồn fallback runtime)
- `tests/unit/test_semantic_model_runtime_ds.py`

## Ngoài phạm vi
- Không thay đổi khóa ngoại hay cấu trúc bảng `RECON_RPT_MODEL` (giữ cột `DATA_SOURCE_ID` làm cấu hình gốc/ưu tiên ban đầu, không cần Alembic migration).
- Không tự động ghi đè cột `RECON_RPT_MODEL.DATA_SOURCE_ID` trong database khi thực hiện fallback lúc runtime.
- Không gộp nhầm Data Source giữa `PURPOSE='SOURCE'`, `PURPOSE='DATASET'` và `PURPOSE='METADATA'`.

## Thiết kế
- `designs/tokens.json`, `.agents/rules/ui-dash.md`, `.agents/rules/security.md`

## Spec liên quan
- `docs/PRD.md`
- `docs/specs/02_security_rbac.md`
- `docs/specs/04_execution_worker_retention.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/data_source.py` (`activate_data_source` & `get_active_environment`): khi kích hoạt một Data Source `PURPOSE='SOURCE'`, hệ thống tự tắt các nguồn `SOURCE` khác (`IS_ACTIVE='N'`) và xác định môi trường active theo `IS_ACTIVE == 'Y'` và `UPDATED_AT DESC`.
  - `app/services/source_conn.py` (`open_source_connection`): điểm tập trung mở kết nối Oracle nguồn và kiểm tra `IS_ACTIVE == 'Y'`.
  - `app/services/semantic_model.py` (`load_version_bundle`) & `app/services/semantic_query.py` (`load_bundle_cached`): hiện tại đọc trực tiếp `model["DATA_SOURCE_ID"]` tĩnh và cache bundle theo `version_id`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **dbt (Profiles & Target Switching)** | Tách định nghĩa model logic khỏi kết nối vật lý; chuyển đổi môi trường (`dev` → `prod`) qua target active lúc runtime mà không sửa file model. | Yêu cầu file cấu hình profile riêng ngoài metadata DB. | Giữ `DATA_SOURCE_ID` gốc trên `RECON_RPT_MODEL` làm gợi ý/ưu tiên, tự động resolve sang `RECON_DATA_SOURCE` đang `IS_ACTIVE='Y'` lúc runtime. |
| **Power BI Service (Gateway / Data Source Binding & Deployment Pipelines)** | Giữ nguyên semantic model và tự động trỏ kết nối sang nguồn dữ liệu đang kích hoạt theo môi trường vận hành; báo trạng thái kết nối thực tế trên Studio. | Cấu hình binding rule phức tạp cho nhiều workspace. | Áp dụng quy tắc matching tự động gọn nhẹ theo `(DB_TYPE, PURPOSE, DEFAULT_SCHEMA)` và hiển thị rõ nguồn runtime trên header Model Studio. |
| **Metabase / Looker (Connection Alias & Active Connection Resolution)** | Không hardcode ID kết nối chết trong từng query; mọi truy vấn đi qua lớp resolve connection active tại thời điểm thực thi. | Dễ truy vấn nhầm database khác loại nếu thiếu ràng buộc `DB_TYPE`/`PURPOSE`. | Bắt buộc khớp cùng `DB_TYPE` và `PURPOSE`, chặn chéo `METADATA`/`DATASET`, báo lỗi rõ nếu không có nguồn active. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - Hàm thuần/helper `resolve_active_data_source(conn, preferred_ds_id)` đặt tại `app/services/source_conn.py` trả về `(effective_ds_row, is_fallback)` để `semantic_model.py`, `semantic_model_validate.py`, `semantic_query.py`, `ai_analyst.py` (và sau này `report_source.py` / `batch_run.py` nếu cần) dùng chung một chuẩn duy nhất.
    - `load_bundle_cached` trong `app/services/semantic_query.py` làm mới thông tin `data_source` / `data_source_id` runtime tương tự cách làm mới `STATUS` của version, tránh cache giữ mãi Data Source cũ đã bị vô hiệu hóa.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Ràng buộc khớp cùng `DB_TYPE` và `PURPOSE` (và loại trừ `PURPOSE='METADATA'` khi fallback cho `SOURCE`) là bất biến an toàn bắt buộc để tránh chạy SQL Oracle trên SQLite hoặc truy vấn nhầm kho metadata nội bộ.

## Quyết định kiến trúc
- **Ưu tiên nguồn gắn trên model trước, fallback có điều kiện lúc runtime**: Nếu `model.DATA_SOURCE_ID` đang `IS_ACTIVE = 'Y'`, luôn dùng chính ID đó. Chỉ khi `IS_ACTIVE <> 'Y'` (hoặc không tồn tại) mới tự động chọn nguồn đang `IS_ACTIVE = 'Y'` cùng `DB_TYPE` và `PURPOSE` (ưu tiên trùng `DEFAULT_SCHEMA` / `USERNAME`, sau đó `UPDATED_AT DESC, ID ASC`).
- **Không ghi đè DB tĩnh, minh bạch trên API & UI**: Giữ nguyên `RECON_RPT_MODEL.DATA_SOURCE_ID` trong DB để không làm mất cấu hình ban đầu; payload `model` trả thêm `configured_data_source_id` và `is_fallback_data_source` để UI Model Studio hiển thị badge nguồn đang chạy thực tế.
- **Làm mới thông tin Data Source trên bundle cache**: `load_bundle_cached` cập nhật lại `data_source` runtime mỗi lần đọc để khi Admin bật/tắt Data Source ở `/data-sources`, các phiên Model Studio / Report Studio / AI Analyst nhận ngay nguồn mới mà không cần khởi động lại server.

## Các bước
### Bước 1 — Tầng phân giải Data Source Active lúc Runtime (`source_conn` & `semantic_model`)
- Làm:
  - Bổ sung `resolve_active_data_source_row(conn, preferred_ds_id)` và `resolve_active_data_source_id(preferred_ds_id)` trong `app/services/source_conn.py`.
  - Cập nhật `app/services/semantic_model.py` (`load_version_bundle`, `_build_model_responses_batch`, `add_table_to_draft`, `discover_source_objects`) để sử dụng `data_source_id` đã resolve lúc runtime, kèm `configured_data_source_id` và `is_fallback_data_source`.
- Test viết trước: Unit test trong `tests/unit/test_semantic_model_runtime_ds.py` kiểm tra: (1) nguồn gốc active → giữ nguyên; (2) nguồn gốc `IS_ACTIVE='N'`, có nguồn khác cùng `DB_TYPE` & `PURPOSE` đang `IS_ACTIVE='Y'` → tự động chuyển sang nguồn active; (3) không fallback sang nguồn khác `PURPOSE` (như `METADATA`) hoặc khác `DB_TYPE`; (4) không có nguồn nào active → ném `ServiceError` rõ ràng.
- Kiểm tra: `uv run pytest tests/unit/test_semantic_model_runtime_ds.py -q` → toàn bộ test pass.

### Bước 2 — Đồng bộ Validation, Semantic Query, AI Analyst & Hiển thị Model Studio
- Làm:
  - Cập nhật `app/services/semantic_model_validate.py` (`profile_relationship_data`, `_run_model_validation`), `app/services/semantic_query.py` (`load_bundle_cached`, `_load_plan`, `execute_semantic_preview`, `execute_semantic_query_for_run`, `open_semantic_export_stream`) và `app/services/ai_analyst.py` (`sample_dimension_values`) dùng `data_source_id` đã resolve tại runtime.
  - Cập nhật `app/ui/pages/report_model_studio.py` (`render_studio_header` / `render_status_bar`): hiển thị tên nguồn dữ liệu đang kết nối và gắn badge cảnh báo nhẹ nếu đang dùng nguồn fallback runtime.
- Test viết trước: Bổ sung test trong `tests/unit/test_semantic_model_runtime_ds.py` cho `validate_model`, `load_bundle_cached` khi đổi trạng thái active của Data Source giữa 2 lần gọi, và render header Model Studio.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` → xanh 100%.

## Chấp nhận khi
- [x] Mở `/report-models/1` khi `DATA_SOURCE_ID=2` (`GMD_DEV`) đang `IS_ACTIVE='N'` và `ID=3` (`GMD_DWPROD`) đang `IS_ACTIVE='Y'` tự động dùng nguồn `ID=3`, không còn lỗi `Nguồn dữ liệu ID=2 không tồn tại hoặc đã bị vô hiệu hóa`.
- [x] Khi bật lại `ID=2` (`IS_ACTIVE='Y'`), model tự động ưu tiên dùng lại đúng `ID=2`.
- [x] Không fallback nhầm sang `METADATA` (`ID=1`) hoặc `DATASET` (`ID=4`), và báo lỗi rõ ràng khi toàn bộ nguồn phù hợp đều bị vô hiệu hóa.
- [x] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` xanh.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- _Không có._
