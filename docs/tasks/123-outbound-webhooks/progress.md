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
- **2026-12-07 — Bổ sung Xác thực đích 2 lớp (`0032`) & Bộ biến đổi JSON Payload Template (`0033`) chuẩn Enterprise**:
  - Thêm `migrations/versions/0032_outbound_webhook_dest_auth.py` bổ sung `DEST_AUTH_TYPE` (`NONE | API_KEY | BEARER | BASIC | CONNECTOR`), `API_CONNECTOR_ID` (`fk_recon_wh_sub_conn`), `DEST_AUTH_CONFIG_ENC` và `CUSTOM_HEADERS_ENC` (mã hóa Fernet) trên `RECON_WEBHOOK_SUBSCRIPTION`.
  - Thêm `migrations/versions/0033_outbound_webhook_payload_template.py` và `app/engine/webhook_payload.py` bổ sung `PAYLOAD_MODE` (`STANDARD | DATA_ONLY | SLACK_CHAT | TEAMS_CARD | CUSTOM_JSON`) và `PAYLOAD_TEMPLATE` theo cây cú pháp **JSON AST Input Transformer** (chuẩn AWS EventBridge / Grafana): chống 100% lỗi JSON Injection và SSTI khi dữ liệu sự kiện chứa dấu ngoặc kép/xuống dòng, hỗ trợ truyền kiểu gốc không ngoặc kép (`{{data.inserted_rows | 0}}`, `{{data}}`) lẫn nội suy chuỗi, và tự re-render mẫu mới khi bấm **Gửi lại** bản tin `DEAD_LETTER`; đồng bộ Data Model Explorer (`75` bảng, `94` FK, `126` sự kiện lịch sử, `drift = 0`).
  - Nâng cấp `app/services/webhook_outbound.py` và tab **Outbound Webhooks** trên `app/ui/pages/integrations.py` (thêm chọn `Định dạng nội dung gửi`, trình sửa `Mẫu nội dung JSON tùy chỉnh`, nút **Xem thử JSON**); kiểm thử xanh toàn bộ unit test + Playwright E2E ở `1440×900` & `1366×768`.
