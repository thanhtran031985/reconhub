# Tiến độ — 122-inbound-webhooks

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema `RECON_WEBHOOK_ENDPOINT` & `RECON_WEBHOOK_INBOX`, Migration `0028` | ✅ | 2026-12-06 |  |
| 2 | Xác thực chữ ký HMAC-SHA256, Route `POST /api/v1/webhooks/<code>` & Service quản lý | ✅ | 2026-12-06 |  |
| 3 | Xử lý nền Inbox trong Worker & Tab Inbound Webhooks trên `/integrations` | ✅ | 2026-12-06 |  |

## Nhật ký

- **2026-12-06 — Bước 1 (Schema & Migration `0028`)**:
  - Bổ sung `RECON_WEBHOOK_ENDPOINT` (có `EXT_ATTRS`) và `RECON_WEBHOOK_INBOX` (ràng buộc `uq_recon_wh_inbox_ep_uid` theo `(ENDPOINT_ID, EVENT_UID)`, FK `BATCH_ID -> RECON_INGEST_BATCH.ID`, Index `ix_recon_wh_inbox_status_rcv`) trong `app/db/metadata.py` và `migrations/versions/0028_inbound_webhooks.py`; cập nhật `schema_inspector.py`, `metadata_migration.py` và regenerate `schema-manifest.json` & `schema-history.json`.
  - Kiểm thử: `tests/unit/test_webhook_inbound_schema.py` xanh 100%, `poe schema-introspect --check` đồng bộ.
- **2026-12-06 — Bước 2 (HMAC-SHA256, Route `POST /api/v1/webhooks/<code>` & Service Inbound)**:
  - Xây dựng `app/engine/webhook_sig.py` & `app/schemas/webhook.py` (**70 passed** trong `test_webhook_crypto.py`), `app/services/webhook_inbound.py` và `app/routes/webhook_routes.py` + miễn phiên hẹp trong `app/ui/app.py` (xác thực HMAC timing-safe ±300s / Bearer trước khi tra cứu idempotency, đọc stream có giới hạn `max_bytes + 1` trả `413`, che header nhạy cảm, ghi file nguyên tử `os.replace` khi payload > 256 KB, `process_pending_webhook_inbox` và `replay_webhook_inbox_item` kèm `RECON_AUDIT_LOG`).
  - Kiểm thử: `tests/unit/test_webhook_inbound.py` xanh 100%.
- **2026-12-06 — Bước 3 (Worker Inbox, Tab Inbound Webhooks trên `/integrations` & Đóng task)**:
  - Nối `process_pending_webhook_inbox` vào `ReconWorker.run_integration_cycle()` (`worker/runner.py`) cách ly lỗi an toàn, hoàn thiện Tab **Inbound Webhooks** trên `app/ui/pages/integrations.py` (hiển thị URL `POST /api/v1/webhooks/<CODE>`, banner khóa bí mật một lần khi tạo và `Xoay khóa Secret`, không lưu secret vào `dcc.Store`, bảng nhật ký Inbox và nút `Phát lại` bản ghi `FAILED`).
  - Kiểm thử & đóng task (`ponytail-review`): `tests/unit/test_worker_integration_and_webhooks.py`, `tests/unit/test_page_integrations.py` và Chromium E2E `tests/e2e/test_integrations_e2e.py` (POST Webhook ký HMAC thật trả `202` -> xử lý Inbox nạp `APPEND` vào Dataset) xanh 100% ở `1440×900` (Light/Dark) & `1366×768`; `poe lint`, `poe typecheck`, `poe security-check` (6/6 PASS), `poe schema-introspect --check` đều xanh (`Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`).
- **2026-12-07 — Nâng cấp trải nghiệm cấu hình luồng nguồn `WEBHOOK`**:
  - Tự động khóa mờ ô `Kết nối REST API` khi chọn `Loại nguồn dữ liệu = WEBHOOK`, hỗ trợ `records_json_path = "AUTO"` khi bóc gói tin trong `_extract_webhook_records` (`app/services/webhook_inbound.py`) và bổ sung `discover_and_prepare_webhook_flow` để nút **Khám phá & Tự tạo Dataset** (hoặc **Lưu luồng**) tự sinh bảng Dataset đích trực tiếp từ `field_mapping` mà không yêu cầu `API Connector`.
