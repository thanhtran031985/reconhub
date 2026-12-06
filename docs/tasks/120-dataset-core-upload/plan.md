# Kế hoạch — 120-dataset-core-upload

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006 (active, medium): Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT

Pre-implementation checks:
- [UI-001] Mọi helper dùng chung giữa /datasets và /runs/new đặt tại app/ui/components/ hoặc app/services/; không import chéo trong app/ui/pages/*.py.
- [UI-006] Bảng danh sách Dataset / lịch sử nạp nếu dùng saved_view_toolbar hoặc column picker phải đặt nhãn 'Ẩn/hiện cột (k/N)' với cột chuẩn đứng trước cột mở rộng.
- Tuân thủ Quy tắc Data Model Explorer (task 31): chạy uv run poe schema-introspect sau khi thêm bảng quản trị và đảm bảo schema drift = 0.

Planned regression guards:
- tests/unit/test_page_registry_guard.py (chặn cross-page import & trùng route)
- tests/unit/test_schema_drift.py + tests/unit/test_dataset_schema.py (bảng động RECON_DS_* không gây lỗi TABLE_EXTRA trên schema-introspect)
- tests/unit/test_dataset_service.py (chặn đọc bảng nhạy cảm RECON_USER / RECON_DATA_SOURCE qua Data Source nội bộ RECON_APP_DATASET)

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  * Đọc Excel/CSV & nhận diện delimiter: tái sử dụng app/engine/reader.py (read_sheet, _detect_csv_delimiter).
  * Chuẩn hóa chuỗi/số Decimal/ngày giờ: tái sử dụng app/engine/normalize.py.
  * Kiểm tra định danh & quote SQL: tái sử dụng app/engine/sql_dialect.py (quote_identifier) và NAME_REGEX từ app/schemas/template_config.py.
  * Khác biệt SQLite / Oracle: đặt gọn trong app/db/dialect.py.
  * Giao diện chuẩn: tái sử dụng page_header, empty_state, error_state, status_chip, toast_* trong app/ui/components/.
- Scale & tải thực tế:
  * Ghi dữ liệu vào RECON_DS_<CODE> theo lô executemany (chunk 1.000 dòng) trong 1 DB transaction duy nhất; 0 N+1 query.
  * Đánh sẵn Index vật lý trên __BATCH_ID, BUSINESS_KEYS và PARTITION_COL ngay khi tạo bảng để UPSERT, REPLACE_RANGE, Rollback và truy vấn Report Studio đạt O(log N).
- Security & RBAC:
  * Kiểm quyền server-side trong mọi hàm @service: ADMIN/TEMPLATE_OWNER tạo/sửa cấu trúc Dataset & rollback; OPERATOR được phép preview & nạp dữ liệu; VIEWER bị từ chối.
  * Kiểm kích thước file upload (≤ 50 MB), phần mở rộng & magic bytes (.xlsx/.csv), không chạy macro.
  * Whitelist cứng tiền tố RECON_DS_* ở cả catalog.py và sql_guard.py khi truy vấn qua Data Source nội bộ RECON_APP_DATASET; ghi RECON_AUDIT_LOG trong cùng transaction.
```

### Bước 1 — Schema `RECON_DATASET*`, Migration `0026`, Schema Drift Guard & Menu `datasets`
- **File tạo/sửa**:
  - Sửa `app/db/metadata.py` (thêm `RECON_DATASET`, `RECON_DATASET_COL`, `RECON_INGEST_BATCH`; hỗ trợ `PURPOSE = 'DATASET_INTERNAL'` trên Data Source nội bộ).
  - Tạo `migrations/versions/0026_dataset_core.py` (SQLite batch mode & Oracle).
  - Sửa `app/services/schema_inspector.py` (phân hệ `dataset`), `app/services/schema_drift.py` (bỏ qua bảng bắt đầu bằng `RECON_DS_` trong so sánh drift tĩnh Alembic), `app/services/metadata_migration.py`.
  - Sửa `app/schemas/errors.py`, `app/ui/menus.py` (thêm menu `datasets` → `/datasets` vào nhóm `CAU_HINH`, cấp cho `TEMPLATE_OWNER` và `OPERATOR`).
  - Chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`.
- **Test viết trước**: `tests/unit/test_dataset_schema.py` (upgrade/downgrade migration, kiểm tra `compare_schemas` trả `drift = 0` ngay cả khi DB thật đang có bảng `RECON_DS_SAMPLE`, kiểm tra seed quyền menu `datasets`).
- **Lệnh kiểm tra**:
  `uv run pytest tests/unit/test_dataset_schema.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -q` và `uv run poe schema-introspect --check`.

### Bước 2 — Engine DDL động `RECON_DS_<CODE>` & 4 chế độ ghi (`APPEND`, `UPSERT`, `REPLACE_RANGE`, `TRUNCATE_LOAD`)
- **File tạo/sửa**:
  - Tạo `app/schemas/dataset.py` (Pydantic v2 DTO cho Dataset, Column, WriteMode, IngestPreview, IngestResult).
  - Tạo `app/engine/dataset_ddl.py` & mở rộng `app/db/dialect.py` (sinh DDL `CREATE TABLE RECON_DS_<CODE>`, `ALTER TABLE ADD COLUMN`, Index trên `__BATCH_ID` / `BUSINESS_KEYS` / `PARTITION_COL` tương thích SQLite & Oracle).
  - Tạo `app/engine/dataset_writer.py` (đọc Excel/CSV qua `reader.py`, chuẩn hóa Polars Decimal/Date/Datetime, kiểm tra lỗi dòng bắt buộc/sai kiểu, thực thi 4 chế độ ghi nguyên tử trong 1 transaction theo chunk 1.000 dòng).
- **Test viết trước**: `tests/unit/test_dataset_writer.py` (kiểm thử đủ 4 chế độ `APPEND`, `UPSERT` trùng khóa + thêm mới + khử trùng trong lô, `REPLACE_RANGE` chỉ thay đúng khoảng ngày & tự rollback toàn bộ nếu có lỗi, `TRUNCATE_LOAD`, và `ALTER TABLE ADD COLUMN`).
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_dataset_writer.py -q`.

### Bước 3 — Service Quản trị Dataset, Upload/Preview/Rollback & Nối Report Studio + Đối soát
- **File tạo/sửa**:
  - Tạo `app/services/dataset.py` (`list_datasets`, `get_dataset_detail`, `create_dataset`, `update_dataset`, `add_dataset_column`, `preview_dataset_upload`, `ingest_dataset_upload`, `query_dataset_sample`, `rollback_ingest_batch`, `ensure_internal_dataset_source`, kèm kiểm quyền RBAC & ghi `RECON_AUDIT_LOG`).
  - Sửa `app/engine/catalog.py` & `app/engine/sql_guard.py` (khi Data Source là `RECON_APP_DATASET`, chỉ liệt kê & cho phép truy vấn bảng `RECON_DS_*` active, chặn tuyệt đối `RECON_USER` và mọi bảng `RECON_*` khác).
  - Sửa `app/schemas/run_params.py` & `app/services/run_executor.py` / `app/services/run_service.py` (cho phép chọn Dataset `RECON_DS_<CODE>` làm nguồn dữ liệu đầu vào khi tạo Run đối soát, vẫn áp chuẩn lọc `[p_from, p_to]` và đếm dòng ngoài khoảng).
- **Test viết trước**: `tests/unit/test_dataset_service.py` (kiểm tra RBAC 4 vai trò, chặn truy cập bảng nhạy cảm qua `RECON_APP_DATASET`, dựng Semantic Model & chạy query trên `RECON_DS_*`, chạy đối soát end-to-end lấy nguồn từ `RECON_DS_*` và rollback đợt nạp).
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_dataset_service.py -q`.

### Bước 4 — Giao diện `/datasets` (Master–Detail) & Chọn nguồn Dataset trên `/runs/new`
- **File tạo/sửa**:
  - Tạo `app/ui/pages/datasets.py` (Master–Detail Fluent Compact: cột trái danh sách Dataset + tìm kiếm; cột phải gồm Tab Cấu trúc cột, Tab Nạp Excel/CSV có xem trước 50 dòng + báo dòng lỗi + chọn `WRITE_MODE`, Tab Dữ liệu mẫu, Tab Lịch sử đợt nạp có nút Rollback; đủ 4 trạng thái tải/trống/lỗi/có dữ liệu).
  - Sửa `app/ui/pages/new_run.py` (thêm lựa chọn nguồn đầu vào: `Upload file Excel/CSV` hoặc `Chọn từ Kho dữ liệu (Dataset)`).
  - Bổ sung CSS class dùng design token trong `app/ui/assets/custom.css` (không viết hex/px cứng trong page).
- **Test viết trước**: `tests/unit/test_page_datasets.py` và `tests/e2e/test_datasets_e2e.py` (luồng Chromium thật: tạo Dataset → upload file ở `APPEND` & `UPSERT` → kiểm tra xuất hiện trên `/report-models` → kiểm tra không tràn ở 1440×900 & 1366×768 Light/Dark, 0 console/page/HTTP error).
- **Lệnh kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine`, `uv run pytest tests/e2e/test_datasets_e2e.py -q`.

### Điểm tự suy ra & Gói cài đặt
- **Tự suy ra từ spec**: Tên menu `/datasets` hiển thị là **"Kho dữ liệu"** thuộc nhóm **Cấu hình**; giới hạn cột tối đa mỗi Dataset là 100 cột, kích thước file upload tối đa giữ chuẩn 50 MB của hệ thống.
- **Package cài thêm**: **Không có** (dùng 100% thư viện sẵn có trong `pyproject.toml`).
- **Câu hỏi mở**: Không có.
