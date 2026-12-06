# Tiến độ — 120-dataset-core-upload

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema `RECON_DATASET*`, Migration `0026`, Schema Drift Guard & Menu `datasets` | ✅ | 2026-12-06 |  |
| 2 | Engine DDL động `RECON_DS_<CODE>` & 4 chế độ ghi (`APPEND`, `UPSERT`, `REPLACE_RANGE`, `TRUNCATE_LOAD`) | ✅ | 2026-12-06 |  |
| 3 | Service Quản trị Dataset, Upload/Preview/Rollback & Nối Report Studio + Đối soát | ✅ | 2026-12-06 |  |
| 4 | Giao diện `/datasets` (Master–Detail) & Mở rộng chọn Dataset trên `/runs/new` | ✅ | 2026-12-06 |  |

## Nhật ký

- **2026-12-06 — Bước 1 (Schema, Migration `0026`, Schema Drift Guard & Menu `datasets`)**:
  - Bổ sung `recon_dataset` (`RECON_DATASET`), `recon_dataset_col` (`RECON_DATASET_COL`), `recon_ingest_batch` (`RECON_INGEST_BATCH`) trong `app/db/metadata.py` kèm đầy đủ UQ/CK/FK/Index đặt tên tường minh và cột `EXT_ATTRS`.
  - Tạo `migrations/versions/0026_dataset_core.py` tương thích SQLite & Oracle, idempotent seed menu `datasets` (`/datasets`, nhóm `CAU_HINH`, thứ tự `35`, icon `lucide:table-properties`) cấp quyền mặc định cho `TEMPLATE_OWNER` và `OPERATOR`.
  - Cập nhật `app/services/schema_drift.py` bỏ qua bảng dữ liệu động tiền tố `RECON_DS_*` khi kiểm tra drift tĩnh/live nhưng vẫn phát hiện bảng lạ ngoài `RECON_DS_*`; cập nhật `schema_inspector.py`, `metadata_migration.py`, `errors.py`, `menus.py` và regenerate `docs/data-model/schema-manifest.json` & `schema-history.json`.
  - Kiểm thử: `tests/unit/test_dataset_schema.py`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_menu_sync.py`, `test_page_roles.py` xanh 100%; `uv run poe schema-introspect --check` đồng bộ.
- **2026-12-06 — Bước 2 (Engine DDL động `RECON_DS_<CODE>` & 4 chế độ ghi)**:
  - Xây dựng `app/schemas/dataset.py`, `app/engine/dataset_ddl.py` + `app/db/dialect.py` (sinh DDL SQLite/Oracle kèm Index `IX_DS_<CODE>_B/K/P`, chặn tên cột hệ thống `__*` và chống SQL Injection).
  - Xây dựng `app/engine/dataset_writer.py` đọc `.xlsx`/`.csv` string-first, chuẩn hóa `Decimal`/`Date`/`Datetime` chính xác, báo lỗi chi tiết theo dòng và ghi nguyên tử 1,000 dòng/lô cho cả 4 chế độ `APPEND`, `UPSERT` (`LAST_WINS` / `REJECT_DUPLICATE`), `REPLACE_RANGE` (hỗ trợ microsecond upper-bound) và `TRUNCATE_LOAD`, kèm cờ `already_prepared` chống nhân đôi `multiply`/`value_map`.
  - Kiểm thử: `tests/unit/test_dataset_writer.py` đạt **33 passed**.
- **2026-12-06 — Bước 3 (Service Quản trị Dataset, Cô lập Catalog/SQL Guard & Nối Đối soát)**:
  - Xây dựng `app/services/dataset.py` kiểm quyền RBAC 4 vai trò, kiểm tra kích thước ≤ 50 MB / magic bytes `PK\x03\x04` / chặn macro `vbaProject.bin`, đảm bảo thứ tự DDL-trước-metadata an toàn trên Oracle, giới hạn `MAX_DATASET_COLUMNS = 100`, hàm dùng chung `ingest_records_or_df_to_dataset`, rollback đợt nạp `APPEND` và ghi `RECON_AUDIT_LOG`.
  - Cập nhật `app/engine/catalog.py` & `app/engine/sql_guard.py` (`check_dataset_source_tables` fail-closed chặn tuyệt đối `RECON_USER` và mọi bảng ngoài `RECON_DS_*`, ẩn cột nội bộ `__*`, tách kết nối đọc SQLite không làm nhiễm `PRAGMA query_only` lên pool `get_recon_engine()`).
  - Xây dựng `app/engine/dataset_recon_reader.py` và mở rộng `run_params.py` / `run_service.py` / `run_executor.py` cho phép chạy đối soát trực tiếp từ `RECON_DS_<CODE>` theo khoảng `[p_from, p_to]`.
  - Kiểm thử: `tests/unit/test_dataset_service.py` (**6 passed**) và `tests/unit/test_dataset_catalog_and_recon.py` + suite liên quan (**69 passed**).
- **2026-12-06 — Bước 4 (Giao diện `/datasets`, Mở rộng `/runs/new` & Playwright E2E)**:
  - Xây dựng `app/ui/pages/datasets.py` chuẩn Fluent Compact Master–Detail (4 tab: Cấu trúc cột, Nạp Excel/CSV xem trước 50 dòng & báo mã lỗi dòng, Dữ liệu mẫu, Lịch sử đợt nạp kèm nút Rollback; đủ 4 trạng thái tải/trống/lỗi/có dữ liệu), mở rộng chọn nguồn Dataset trên `app/ui/pages/new_run.py` và `report_models.py`, bổ sung CSS dùng thuần design token trong `app/ui/assets/custom.css`.
  - Kiểm thử & đóng task (`ponytail-review`): `tests/unit/test_page_datasets.py`, `test_page_registry_guard.py` và Chromium E2E `tests/e2e/test_datasets_e2e.py` xanh 100% ở `1440×900` (Light/Dark) và `1366×768` (0 tràn ngang/dọc, 0 console/page/HTTP error); `poe lint`, `poe typecheck`, `poe security-check` (6/6 PASS), `poe schema-introspect --check` đều xanh (`Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`).
