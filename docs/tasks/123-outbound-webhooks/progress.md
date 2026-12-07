# Tiến độ — 123-outbound-webhooks

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema `RECON_WEBHOOK_SUBSCRIPTION` & `RECON_WEBHOOK_OUTBOX`, Migration `0029` | ✅ | 2026-12-06 |  |
| 2 | Service Outbox, Ký HMAC, Backoff Retry & Gắn Event Hooks (Run / Ingest / Export) | ✅ | 2026-12-06 |  |
| 3 | Giao diện Tab Outbound Webhooks, Ping Test & Gửi lại thủ công trên `/integrations` | ✅ | 2026-12-06 |  |

## Nhật ký

- **2026-12-06 — Bước 1 (Schema & Migration `0029`)**:
  - Bổ sung `RECON_WEBHOOK_SUBSCRIPTION` (có `ALLOW_PRIVATE_NET`, `EXT_ATTRS`) và `RECON_WEBHOOK_OUTBOX` (Index `ix_recon_wh_outbox_status_next`, `ix_recon_wh_outbox_sub_created`) trong `app/db/metadata.py` và `migrations/versions/0029_outbound_webhooks.py`; cập nhật `schema_inspector.py`, `metadata_migration.py` và regenerate `schema-manifest.json` (`74` bảng, head `0029_outbound_webhooks`) & `schema-history.json` (`114` sự kiện).
  - Kiểm thử: `tests/unit/test_webhook_outbound_schema.py` xanh 100%, `poe schema-introspect --check` đồng bộ.
- **2026-12-06 — Bước 2 (Service Outbound Webhook, Event Hooks & Worker Delivery)**:
  - Xây dựng `app/services/webhook_outbound.py` (chỉ `ADMIN` tạo/sửa/xóa/xoay khóa/ping subscription, mã hóa Fernet `SECRET_ENC`, lọc sự kiện theo `template_id`/`dataset_id`, gửi HTTP POST ký `X-ReconHub-Signature` qua `ssrf_guard`, retry lũy tiến `30s -> 2m -> 10m -> 1h -> 4h` sang `DEAD_LETTER`, gửi lại thủ công kèm `RECON_AUDIT_LOG`).
  - Gắn event hooks bọc cách ly lỗi tại `app/services/dataset.py` (`INGEST_COMPLETED`, `INGEST_FAILED`), `app/services/run_executor.py` (`RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED` khi `discrepancy_count > 0`), `worker/export_runner.py` (`REPORT_EXPORT_READY`) và `deliver_pending_outbox` trong `worker/runner.py`.
  - Kiểm thử: `tests/unit/test_webhook_outbound_service.py` và `tests/unit/test_worker_integration_and_webhooks.py` xanh 100%.
- **2026-12-06 — Bước 3 (Tab Outbound Webhooks trên `/integrations` & Đóng task)**:
  - Hoàn thiện Tab **Outbound Webhooks** trên `app/ui/pages/integrations.py` (khóa toàn bộ nút tạo/sửa/xóa/xoay khóa/ping cho non-admin, chọn đa sự kiện `WEBHOOK_EVENT_TYPES`, nút `Ping thử`, `Gửi Outbox ngay`, bảng lịch sử Outbox kèm HTTP status và nút `Gửi lại`).
  - Kiểm thử & đóng task (`ponytail-review`): `tests/unit/test_page_integrations.py` và Chromium E2E `tests/e2e/test_integrations_e2e.py` (bấm `Ping thử` trên live UI và xác minh chữ ký `X-ReconHub-Signature` HMAC-SHA256 hợp lệ tại HTTP receiver ở Light/Dark mode) xanh 100%; `poe lint`, `poe typecheck`, `poe security-check` (6/6 PASS), `poe schema-introspect --check` đều xanh (`Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`).
- **2026-12-07 — Bổ sung Xác thực đích 2 lớp chuẩn Enterprise (`0032_outbound_webhook_dest_auth`)**:
  - Thêm `migrations/versions/0032_outbound_webhook_dest_auth.py` bổ sung `DEST_AUTH_TYPE` (`NONE | API_KEY | BEARER | BASIC | CONNECTOR`), `API_CONNECTOR_ID` (`fk_recon_wh_sub_conn`), `DEST_AUTH_CONFIG_ENC` và `CUSTOM_HEADERS_ENC` (mã hóa Fernet) trên `RECON_WEBHOOK_SUBSCRIPTION`; đồng bộ Data Model Explorer (`75` bảng, `94` FK, `124` sự kiện lịch sử, `drift = 0`).
  - Nâng cấp `app/services/webhook_outbound.py` gửi Outbound POST 2 lớp: **Lớp 1** đính kèm xác thực cổng đích của hệ thống ngoài (`X-API-Key` / `Bearer` / `Basic` / tái sử dụng `RECON_API_CONNECTOR` có `OAUTH2_CLIENT_CREDENTIALS` & `SESSION_TOKEN` kèm reactive `401` refresh + custom headers) và **Lớp 2** ký toàn vẹn Standard Webhooks (`X-ReconHub-Signature`, `X-ReconHub-Timestamp`, `X-ReconHub-Delivery-Id`, `Webhook-Id`, `Webhook-Timestamp`), đồng thời chuyển thẳng lỗi cấu hình/xác thực `4xx` tĩnh (ngoài `408/425/429`) vào `DEAD_LETTER` không spam retry.
  - Cập nhật giao diện tab **Outbound Webhooks** trên `app/ui/pages/integrations.py` và kiểm thử xanh toàn bộ unit test + Playwright E2E ở `1440×900` & `1366×768`.
