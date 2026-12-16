# 120-dataset-core-upload — Dataset Core, 4 chế độ ghi & Upload Excel/CSV vào RECON_APP

- Mã: `TASK_120_DATASET_CORE_UPLOAD`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 04, 07, 19, 31, 106, 109 - Nhánh git: feat/120-dataset-core-upload 1. Xây dựng tầng lưu trữ **Dataset nội bộ trên `RECON_APP`** theo Phương án A: bảng quản trị cố định (`RECON_DATASET`, `RECON_DATASET_COL`, `RECON_INGEST_BATCH`) kết hợp bảng dữ liệu vật lý định kiểu riêng `RECON_DS_<CODE>` tương thích cả SQLite và Oracle.

# 120-dataset-core-upload — Dataset Core, 4 chế độ ghi & Upload Excel/CSV vào RECON_APP

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 04, 07, 19, 31, 106, 109
- Nhánh git: feat/120-dataset-core-upload

## Mục tiêu
1. Xây dựng tầng lưu trữ **Dataset nội bộ trên `RECON_APP`** theo Phương án A: bảng quản trị cố định (`RECON_DATASET`, `RECON_DATASET_COL`, `RECON_INGEST_BATCH`) kết hợp bảng dữ liệu vật lý định kiểu riêng `RECON_DS_<CODE>` tương thích cả SQLite và Oracle.
2. Hỗ trợ đầy đủ **4 chế độ ghi dữ liệu (`APPEND`, `UPSERT`, `REPLACE_RANGE`, `TRUNCATE_LOAD`)** kèm cơ chế lưu lịch sử đợt nạp (`INGEST_BATCH`), chủ động rollback/xóa theo đợt nạp và ghi `RECON_AUDIT_LOG`.
3. Nối trực tiếp các bảng `RECON_DS_<CODE>` vào **Semantic Model / Report Studio** (qua Data Source nội bộ chỉ đọc `RECON_APP_DATASET`, whitelist nghiêm ngặt `RECON_DS_*`) và vào **Chạy đối soát** (cho phép lấy dữ liệu từ Dataset thay vì chỉ upload file tay).
4. Xây dựng giao diện quản trị **`/datasets`** chuẩn Fluent Compact Master–Detail để định nghĩa Dataset, upload Excel/CSV có xem trước & kiểm tra kiểu bằng Polars, chọn chế độ ghi và quản lý lịch sử nạp.

## Phạm vi
- Database & Migration: `app/db/metadata.py`, `app/db/dialect.py`, `migrations/versions/0026_dataset_core.py`, `app/services/schema_inspector.py`, `app/services/schema_drift.py` (loại trừ `RECON_DS_*`), `app/services/metadata_migration.py`, regenerate `docs/data-model/schema-manifest.json` & `schema-history.json`.
- Engine & Catalog: `app/engine/dataset_ddl.py` (sinh DDL `CREATE TABLE` / `ALTER TABLE ADD COLUMN` / Index cho `RECON_DS_<CODE>`), `app/engine/dataset_writer.py` (chuẩn hóa Polars + 4 chế độ ghi nguyên tử), mở rộng whitelist `RECON_DS_*` trong `app/engine/catalog.py` & `app/engine/sql_guard.py`.
- Schemas & Services: `app/schemas/dataset.py`, `app/schemas/template_config.py` / `run_params.py` (tùy chọn đọc phía A từ Dataset), `app/services/dataset.py`, tích hợp trong `app/services/run_executor.py`.
- UI & Menu: `app/ui/menus.py` (menu `datasets` → `/datasets`), `app/ui/pages/datasets.py`, mở rộng chọn nguồn Dataset trên `/new-run`.
- Tests: unit tests cho DDL/4 chế độ ghi/catalog whitelist/run từ dataset + UI tests & Playwright E2E cho `/datasets`.

## Ngoài phạm vi
- Chưa bao gồm RESTful API Connector và lập lịch luồng tích hợp tự động (triển khai ở task `121-api-integration-flows`).
- Chưa bao gồm Inbound Webhook (task `122-inbound-webhooks`) và Outbound Webhook (task `123-outbound-webhooks`).
- Không ghi hoặc sửa bất kỳ đối tượng nào trên các Data Source Oracle UAT/PROD nguồn.

## Thiết kế
- `designs/reference/preview-fluent.html` (khung Master–Detail Fluent Compact)
- `designs/components/Screen04` / `Screen08` (bảng dữ liệu, drawer/modal cấu hình, upload & preview)

## Spec liên quan
- `docs/specs/09_data_ingestion_integration.md` (Mục 1, 2, 3, 4.1, 5)
- `docs/specs/04_recon_engine.md` (chuẩn đọc chuỗi trước, ép kiểu sau, số `Decimal`, lọc `[p_from, p_to]`)

## Quyết định kiến trúc
1. **Bảng vật lý `RECON_DS_<CODE>`:** Tên bảng bắt buộc theo mẫu `RECON_DS_<CODE>` (`CODE` khớp `^[A-Z][A-Z0-9_]{1,20}$`), có các cột quản trị chuẩn `__ID`, `__BATCH_ID`, `__ROW_NO`, `__INGESTED_AT`, `__UPDATED_AT` và Index trên `BUSINESS_KEYS`, `PARTITION_COL`, `__BATCH_ID`.
2. **Bảo vệ Schema Drift & Bảo mật Catalog:** `schema_drift.py` bỏ qua bảng bắt đầu bằng `RECON_DS_` khi đối chiếu model Alembic; Data Source nội bộ `RECON_APP_DATASET` chỉ liệt kê và cho phép truy vấn các bảng `RECON_DS_*` đang active, chặn tuyệt đối mọi bảng `RECON_*` khác.
3. **Giao dịch nguyên tử cho cả 4 chế độ ghi:** `APPEND`, `UPSERT`, `REPLACE_RANGE` và `TRUNCATE_LOAD` chạy trọn vẹn trong 1 DB transaction theo lô (`executemany`), lỗi giữa chừng tự rollback toàn bộ.

## Các bước
### Bước 1 — Schema `RECON_DATASET*`, Migration `0026`, Schema Drift Guard & Menu `datasets`
- Làm: Thêm `RECON_DATASET`, `RECON_DATASET_COL`, `RECON_INGEST_BATCH` vào `app/db/metadata.py`; viết `migrations/versions/0026_dataset_core.py` (SQLite batch mode & Oracle); cập nhật `schema_inspector.py`, `schema_drift.py` (bỏ qua `RECON_DS_*`), `metadata_migration.py`, `menus.py` (`datasets`) và chạy `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_dataset_schema.py` kiểm tra migration upgrade/downgrade, drift = 0 kể cả khi có bảng `RECON_DS_TEST` trong DB thật, và phân quyền menu.
- Kiểm tra: `uv run pytest tests/unit/test_dataset_schema.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py -q`, `uv run poe schema-introspect --check` → xanh, drift = 0.

### Bước 2 — Engine DDL động `RECON_DS_<CODE>` & 4 chế độ ghi (`APPEND`, `UPSERT`, `REPLACE_RANGE`, `TRUNCATE_LOAD`)
- Làm: Xây dựng `app/schemas/dataset.py`, `app/engine/dataset_ddl.py` (tạo bảng, thêm cột mới, tạo index qua `dialect.py`) và `app/engine/dataset_writer.py` (chuẩn hóa DataFrame Polars từ Excel/CSV bằng `reader.py` + `normalize.py`, kiểm tra cột bắt buộc/kiểu số `Decimal`/ngày, khử trùng khóa nội bộ lô và ghi theo 4 chế độ).
- Test viết trước: `tests/unit/test_dataset_writer.py` kiểm tra từng chế độ `APPEND`, `UPSERT` (cập nhật đúng khóa + thêm mới), `REPLACE_RANGE` (xóa đúng khoảng ngày, giữ nguyên ngày ngoài khoảng, rollback khi có dòng lỗi), `TRUNCATE_LOAD` và `ALTER TABLE ADD COLUMN`.
- Kiểm tra: `uv run pytest tests/unit/test_dataset_writer.py -q` → xanh.

### Bước 3 — Service Quản trị Dataset, Upload/Preview/Rollback & Nối Report Studio + Đối soát
- Làm: Xây dựng `app/services/dataset.py` (`create_dataset`, `update_dataset`, `add_dataset_column`, `preview_dataset_file`, `ingest_dataset_file`, `rollback_ingest_batch`, `ensure_internal_dataset_source` tự tạo/đồng bộ Data Source `RECON_APP_DATASET`, ghi `RECON_AUDIT_LOG`). Cập nhật `catalog.py` / `sql_guard.py` chỉ whitelist `RECON_DS_*` cho Data Source nội bộ; hỗ trợ chọn Dataset làm nguồn dữ liệu đầu vào khi chạy đối soát (`run_executor.py`).
- Test viết trước: `tests/unit/test_dataset_service.py` kiểm tra RBAC (`ADMIN`/`TEMPLATE_OWNER` quản trị cấu trúc, `OPERATOR` nạp file), chặn truy cập `RECON_USER` qua `RECON_APP_DATASET`, dựng Semantic Model trên `RECON_DS_*`, chạy đối soát từ `RECON_DS_*` (đếm đúng dòng ngoài `[p_from, p_to]`) và rollback batch.
- Kiểm tra: `uv run pytest tests/unit/test_dataset_service.py -q` → xanh.

### Bước 4 — Giao diện `/datasets` (Master–Detail) & Mở rộng chọn Dataset trên `/new-run`
- Làm: Xây dựng `app/ui/pages/datasets.py` (cột trái danh sách Dataset; cột phải gồm Tab Cấu trúc cột, Tab Upload Excel/CSV kèm xem trước 50 dòng & chọn `WRITE_MODE`, Tab Dữ liệu mẫu và Tab Lịch sử đợt nạp có nút Rollback; đủ 4 trạng thái tải/trống/lỗi/có dữ liệu, chỉ dùng design token). Bổ sung tùy chọn lấy dữ liệu từ Dataset trên `/new-run`.
- Test viết trước: `tests/unit/test_page_datasets.py` và `tests/e2e/test_datasets_e2e.py` (tạo Dataset → upload CSV/Excel ở chế độ `APPEND` & `UPSERT` → mở `/report-models` thấy bảng `RECON_DS_*` → kiểm tra không tràn 1440×900 & 1366×768).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine`, `uv run pytest tests/e2e/test_datasets_e2e.py -q` → toàn bộ xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` xanh
- [ ] Tạo Dataset sinh bảng `RECON_DS_<CODE>` đúng kiểu, hỗ trợ đủ 4 chế độ ghi và rollback đợt nạp có ghi `RECON_AUDIT_LOG`
- [ ] Data Source nội bộ `RECON_APP_DATASET` dùng được ngay trong Semantic Model / Report Studio và chặn tuyệt đối truy cập các bảng `RECON_*` ngoài `RECON_DS_*`
- [ ] Giao diện `/datasets` và `/new-run` đạt chuẩn Fluent Compact, không tràn ngang/dọc ở 1440×900 và 1366×768

### Data Model Impact
- [x] Migration cập nhật (`0026_dataset_core.py`).
- [x] DB model cập nhật (`RECON_DATASET`, `RECON_DATASET_COL`, `RECON_INGEST_BATCH`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 (đã loại trừ tiền tố bảng dữ liệu động `RECON_DS_*`).
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- Không còn (đã chốt Phương án A và 4 chế độ ghi tại `docs/specs/09_data_ingestion_integration.md`).
