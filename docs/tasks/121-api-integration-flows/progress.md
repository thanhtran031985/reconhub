# Tiến độ — 121-api-integration-flows

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema `RECON_API_CONNECTOR` & `RECON_INTEGRATION_FLOW`, Migration `0027` & Menu `integrations` | ✅ | 2026-12-06 |  |
| 2 | Engine SSRF Guard, JSONPath Extractor, Pagination & Cron Parser | ✅ | 2026-12-06 |  |
| 3 | Service API Connector, Flow Execution (`WRITE_MODE` theo nguồn + Trigger Run) & Worker Scheduler | ✅ | 2026-12-06 |  |
| 4 | Giao diện `/integrations` (API Connectors, Luồng tích hợp, Dry-run & Lịch sử chạy) | ✅ | 2026-12-06 |  |

## Nhật ký

- **2026-12-06 — Bước 1 (Schema, Migration `0027` & Menu `integrations`)**:
  - Bổ sung `RECON_API_CONNECTOR` và `RECON_INTEGRATION_FLOW` trong `app/db/metadata.py` kèm `EXT_ATTRS`, Index lịch Cron `ix_recon_int_flow_sched_next`, tạo `migrations/versions/0027_integration_flows.py`, thêm menu `integrations` (`/integrations`, nhóm `CAU_HINH`, thứ tự `37`, icon `lucide:workflow`) cấp cho `TEMPLATE_OWNER` và regenerate `schema-manifest.json` & `schema-history.json`.
  - Kiểm thử: `tests/unit/test_integration_schema.py` xanh 100%, `poe schema-introspect --check` đồng bộ.
- **2026-12-06 — Bước 2 (Engine SSRF Guard, JSONPath Extractor, Pagination & Cron Parser)**:
  - Xây dựng `app/engine/ssrf_guard.py`, `app/engine/json_extract.py` và `app/engine/cron.py` bằng Python thuần + Polars (bóc IPv4-in-IPv6, `SafeRedirectHandler`, JSONPath `Decimal`-safe, phân trang `PAGE`/`OFFSET`/`CURSOR` có trần cứng, Cron 5 trường theo giờ Việt Nam).
  - Kiểm thử: `tests/unit/test_integration_engine.py` đạt **91 passed**.
- **2026-12-06 — Bước 3 (Schemas, Services API Connector / Integration Flow & Worker Scheduler)**:
  - Xây dựng `app/schemas/integration.py` (**32 passed** trong `test_integration_schemas.py`), `app/services/api_connector.py` và `app/services/integration_flow.py` (mã hóa Fernet `AUTH_CONFIG_ENC`, kiểm quyền `ADMIN` cho `ALLOW_PRIVATE_NET` kể cả khi cập nhật `token_url`/`verify_ssl`, cấu hình `WRITE_MODE` riêng trên từng luồng, Dry-run 20 dòng, `claim_and_run_due_flows`, kiểm tra phiên bản active cho `TRIGGER_BATCH_RUN` và gộp hàng đợi khi có burst `TRIGGER_TEMPLATE_RUN`).
  - Tích hợp `ReconWorker.run_integration_cycle()` trong `worker/runner.py` thực thi `claim_and_run_due_flows` cách ly lỗi theo phân hệ, kèm bảo toàn upper-bound `00:00:00` cho cột `DATE`/`DATETIME` trong `_prepare_sqlite_binds` (`app/services/run_executor.py`).
  - Kiểm thử: `tests/unit/test_integration_service.py` và `tests/unit/test_worker_integration_and_webhooks.py` xanh 100%.
- **2026-12-06 — Bước 4 (Giao diện `/integrations` & Đóng task)**:
  - Xây dựng `app/ui/pages/integrations.py` chuẩn Fluent Compact Master–Detail (Tab `Luồng tích hợp` với chọn `WRITE_MODE` theo nguồn, `Dry-run 20 dòng`, `Chạy ngay`, lịch sử thực thi và bảo toàn cấu hình con `source_config`/`post_action_config` khi sửa; Tab `Kết nối REST API` che secret Fernet, reset sạch input xác thực phụ khi đổi kết nối và nút `Kiểm tra kết nối`) cùng `.ig-*` CSS dùng thuần design token trong `app/ui/assets/custom.css`.
  - Kiểm thử & đóng task (`ponytail-review`): `tests/unit/test_page_integrations.py`, `test_page_registry_guard.py` và Chromium E2E `tests/e2e/test_integrations_e2e.py` xanh 100% ở `1440×900` (Light/Dark) & `1366×768` (0 tràn ngang/dọc, 0 console/page/HTTP error); `poe lint`, `poe typecheck`, `poe security-check` (6/6 PASS), `poe schema-introspect --check` đều xanh (`Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`).
- **2026-12-07 — Nâng cấp vận hành thực tế (Xác thực `SESSION_TOKEN`, Tải đa luồng, Nhật ký Request `0031`, Kill Job & Payload Pass-through)**:
  - Mở rộng `RECON_API_CONNECTOR` hỗ trợ `SESSION_TOKEN` 3 bước (`migrations/versions/0030_api_connector_session_token.py`), cho phép dấu `.` trong tên HTTP Header (`Abp.TenantId`), Token Cache theo TTL (`expires_in` / `expireInSeconds` / JWT `exp` + reactive `401` refresh), HTTP Retry (mặc định `5` lần) và tải song song theo đợt (`ThreadPoolExecutor` wave pagination, mặc định `5` luồng).
  - Thêm `migrations/versions/0031_flow_execution_trace.py` (`RECON_FLOW_REQUEST_LOG` + cột tiến độ trên `RECON_INGEST_BATCH`), chuyển toàn bộ bảng dữ liệu trên `/integrations` sang **Tabulator** (`UI-009`), tách 4 sub-tab (`Cấu hình luồng`, `Dữ liệu Dataset`, `Lịch sử thực thi`, `Dry-run`), bỏ nút `Xem chi tiết` và khối `Chi tiết lô #...` dư thừa để click dòng trực tiếp.
  - Bổ sung tab **Tiến trình đang chạy** kèm quyền **Dừng (Kill)** job đang chạy hoặc treo mồ côi (`ORPHANED`), dừng hợp tác đa luồng / liên tiến trình không ghi đè dữ liệu dở vào Dataset và ghi `RECON_AUDIT_LOG` (`KILL_JOB`).
  - Chuẩn hóa nguyên tắc **Payload Pass-through** (`API-001`): bỏ ô cứng `Cỡ trang` trên giao diện, truyền nguyên vẹn 100% JSON payload / query người dùng cấu hình (không tự chèn hay ghi đè `page_size`), tự lưu cấu hình trên form trước khi chạy **Dry-run** / **Chạy ngay** và để backend quyết định cỡ trang & điều kiện dừng.
