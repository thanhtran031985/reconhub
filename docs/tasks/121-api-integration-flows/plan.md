# Kế hoạch — 121-api-integration-flows

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006 (active, medium): Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT

Pre-implementation checks:
- [UI-001] Mọi helper dùng chung cho /integrations đặt tại app/ui/components/ hoặc app/services/; không import chéo giữa các file trong app/ui/pages/*.py.
- [UI-006] Bảng cấu hình `RECON_API_CONNECTOR` và `RECON_INTEGRATION_FLOW` có sẵn cột `EXT_ATTRS`; nếu dùng picker cột thì đặt nhãn chuẩn 'Ẩn/hiện cột (k/N)' với cột chuẩn trước cột mở rộng.
- Tuân thủ Quy tắc Data Model Explorer (task 31): chạy uv run poe schema-introspect sau khi thêm bảng quản trị và đảm bảo schema drift = 0.

Planned regression guards:
- tests/unit/test_integration_schema.py + tests/unit/test_schema_drift.py (migration 0027 lên/xuống sạch, drift = 0, quyền menu integrations)
- tests/unit/test_integration_engine.py (chống SSRF qua IPv4-in-IPv6/redirect, JSONPath Decimal-safe, phân trang có trần, Cron 5 trường giờ VN)
- tests/unit/test_integration_schemas.py + tests/unit/test_integration_service.py (2 luồng ghi độc lập WRITE_MODE vào cùng Dataset, che secret Fernet, gộp hàng đợi post-action)
- tests/unit/test_page_registry_guard.py (chặn cross-page import & trùng route trên /integrations)

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  * Ghi dữ liệu vào `RECON_DS_<CODE>`, cập nhật `RECON_INGEST_BATCH` & `ROW_COUNT_CACHED`: tái sử dụng `ingest_records_or_df_to_dataset` từ `app/services/dataset.py`.
  * Mã hóa thông tin xác thực API (`AUTH_CONFIG_ENC`): tái sử dụng `encrypt_secret` / `decrypt_secret` từ `app/core/crypto.py`.
  * Chuẩn hóa trường dữ liệu nguồn: tái sử dụng `_apply_norm_ops` từ `app/engine/normalize.py` và `validate_dataset_col_name` từ `app/schemas/dataset.py`.
  * Giao diện chuẩn: tái sử dụng `page_header`, `empty_state`, `error_state`, `status_chip`, `toast_*` trong `app/ui/components/`.
- Scale & tải thực tế:
  * Phân trang API có trần cứng `max_pages` (≤ 500) và `max_rows` (≤ 500.000), chống vòng lặp cursor vô hạn.
  * Đánh sẵn Index `(SCHEDULE_ENABLED, IS_ACTIVE, NEXT_RUN_AT)` trên `RECON_INTEGRATION_FLOW` để `worker` claim lịch Cron đạt O(log N) và thu hồi khóa treo an toàn; gộp kích hoạt `TRIGGER_TEMPLATE_RUN` khi có burst.
- Security & RBAC:
  * Kiểm quyền server-side: `ADMIN` và `TEMPLATE_OWNER` quản lý Connector & Flow; chỉ `ADMIN` được bật `ALLOW_PRIVATE_NET = 'Y'` (kể cả khi cập nhật `token_url` / `verify_ssl`).
  * Chống SSRF toàn diện (`ssrf_guard.py`): phân giải DNS trước khi gọi và kiểm tra lại mọi bước HTTP redirect; luôn chặn `169.254.0.0/16` metadata & `0.0.0.0/8`.
  * Tuyệt đối không trả `AUTH_CONFIG_ENC` hoặc token thô ra DTO, `dcc.Store`, log hay `RECON_AUDIT_LOG`.
```

### Bước 1 — Schema `RECON_API_CONNECTOR` & `RECON_INTEGRATION_FLOW`, Migration `0027` & Menu `integrations`
- **File tạo/sửa**:
  - Sửa `app/db/metadata.py` (thêm `RECON_API_CONNECTOR`, `RECON_INTEGRATION_FLOW` kèm `EXT_ATTRS`, UQ/CK/FK/Index).
  - Tạo `migrations/versions/0027_integration_flows.py` (tương thích SQLite & Oracle, seed menu `integrations` → `/integrations` nhóm `CAU_HINH` order `37`, cấp cho `TEMPLATE_OWNER`).
  - Sửa `app/ui/menus.py`, `app/schemas/errors.py`, `app/services/schema_inspector.py`, `app/services/metadata_migration.py` và chạy `uv run poe schema-introspect`.
- **Test viết trước**: `tests/unit/test_integration_schema.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_integration_schema.py tests/unit/test_schema_drift.py -q` và `uv run poe schema-introspect --check`.

### Bước 2 — Engine SSRF Guard, JSONPath Extractor, Pagination & Cron Parser
- **File tạo/sửa**:
  - Tạo `app/engine/ssrf_guard.py` (kiểm tra IP/DNS, bóc IPv4-in-IPv6, `SafeRedirectHandler`).
  - Tạo `app/engine/json_extract.py` (parse JSON an toàn với `Decimal`, trích xuất JSONPath, `apply_field_mapping`, `records_to_polars_df`, `collect_paginated_records`).
  - Tạo `app/engine/cron.py` (parser Cron 5 trường thuần Python và tính `next_cron_run` theo giờ Việt Nam `UTC+7`).
- **Test viết trước**: `tests/unit/test_integration_engine.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_integration_engine.py -q`.

### Bước 3 — Service API Connector, Flow Execution (`WRITE_MODE` theo nguồn + Trigger Run) & Worker Scheduler
- **File tạo/sửa**:
  - Tạo `app/schemas/integration.py` (DTO cho `ApiConnector*`, `IntegrationFlow*`, `RestApiSourceConfigDTO`, `PostActionConfigDTO`).
  - Tạo `app/services/api_connector.py` (CRUD connector, mã hóa Fernet `AUTH_CONFIG_ENC`, kiểm quyền `ALLOW_PRIVATE_NET`, kiểm tra kết nối).
  - Tạo `app/services/integration_flow.py` (CRUD flow với `WRITE_MODE` riêng theo nguồn, Dry-run 20 dòng, thực thi luồng qua `ingest_records_or_df_to_dataset`, tự kích hoạt `Template Run`/`Batch Run`, `claim_and_run_due_flows`) và nối chu kỳ lập lịch trong `worker/runner.py`.
- **Test viết trước**: `tests/unit/test_integration_schemas.py` và `tests/unit/test_integration_service.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_integration_schemas.py tests/unit/test_integration_service.py -q`.

### Bước 4 — Giao diện `/integrations` (API Connectors, Luồng tích hợp, Dry-run & Lịch sử chạy)
- **File tạo/sửa**:
  - Tạo `app/ui/pages/integrations.py` chuẩn Fluent Compact (Tab Luồng tích hợp, Tab Kết nối REST API, Dry-run 20 dòng, Chạy ngay, Lịch sử thực thi) và bổ sung style `.ig-*` dùng design token trong `app/ui/assets/custom.css`.
- **Test viết trước**: `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.
- **Lệnh kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_page_integrations.py tests/e2e/test_integrations_e2e.py -q`.

### Điểm tự suy ra & Gói cài đặt
- **Tự suy ra từ spec**: Menu `/integrations` hiển thị là **"Luồng tích hợp"** ở vị trí `order = 37` ngay sau **"Kho dữ liệu"** (`35`) trong nhóm **Cấu hình**.
- **Package cài thêm**: **Không có** (dùng 100% stdlib + Polars + thư viện sẵn có).
- **Câu hỏi mở**: Không có.
