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
