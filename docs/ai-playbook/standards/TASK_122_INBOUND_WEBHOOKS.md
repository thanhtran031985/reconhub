# 122-inbound-webhooks — Inbound Webhook (HMAC-SHA256, Idempotency, Inbox Queue → Integration Flow)

- Mã: `TASK_122_INBOUND_WEBHOOKS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 121 - Nhánh git: feat/122-inbound-webhooks 1. Mở cổng nhận dữ liệu và sự kiện đẩy từ hệ thống ngoài vào ReconHub qua Flask route chuyên biệt `POST /api/v1/webhooks/<endpoint_code>`. 2. Bảo đảm an toàn và chống nghẽn: xác thực chữ ký **HMAC-SHA256** (`hmac.compare_digest` + kiểm tra độ lệch timestamp chống replay) hoặc Bearer Token riêng, kiểm tra kích thước payload tối đa, khử trùng lặp theo `I

# 122-inbound-webhooks — Inbound Webhook (HMAC-SHA256, Idempotency, Inbox Queue → Integration Flow)

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 121
- Nhánh git: feat/122-inbound-webhooks

## Mục tiêu
1. Mở cổng nhận dữ liệu và sự kiện đẩy từ hệ thống ngoài vào ReconHub qua Flask route chuyên biệt `POST /api/v1/webhooks/<endpoint_code>`.
2. Bảo đảm an toàn và chống nghẽn: xác thực chữ ký **HMAC-SHA256** (`hmac.compare_digest` + kiểm tra độ lệch timestamp chống replay) hoặc Bearer Token riêng, kiểm tra kích thước payload tối đa, khử trùng lặp theo `Idempotency-Key`, ghi nhanh vào `RECON_WEBHOOK_INBOX` và trả `202 Accepted` tức thì.
3. Tiến trình `worker` xử lý bất đồng bộ các bản ghi trong `RECON_WEBHOOK_INBOX` thông qua `RECON_INTEGRATION_FLOW` tương ứng (áp đúng `WRITE_MODE` đã cấu hình cho nguồn Webhook đó vào `RECON_DS_<CODE>` và tự kích hoạt đối soát nếu bật), kèm giao diện quản lý & phát lại sự kiện trên `/integrations`.

## Phạm vi
- Database & Migration: `app/db/metadata.py` (`RECON_WEBHOOK_ENDPOINT`, `RECON_WEBHOOK_INBOX`), `migrations/versions/0028_inbound_webhooks.py`, `schema_inspector.py`, `metadata_migration.py`, regenerate `schema-manifest.json` & `schema-history.json`.
- Routes & Engine: `app/engine/webhook_sig.py` (ký & xác thực HMAC-SHA256 timing-safe), `app/routes/webhook_routes.py` (`POST /api/v1/webhooks/<endpoint_code>`), đăng ký blueprint trong `app/ui/app.py`.
- Services & Worker: `app/schemas/webhook.py`, `app/services/webhook_inbound.py` (CRUD endpoint, sinh/xoay secret, xử lý inbox, replay sự kiện lỗi), tích hợp xử lý inbox trong `worker/runner.py`.
- UI: Mở rộng Tab **Inbound Webhooks** trên `app/ui/pages/integrations.py` (tạo endpoint, sao chép URL/secret một lần khi tạo hoặc xoay khóa, xem log Inbox và Replay).
- Tests: unit tests cho HMAC/replay/idempotency/size limit + worker processing + Playwright E2E gửi request Webhook thật vào live server.

## Ngoài phạm vi
- Outbound Webhook từ ReconHub bắn sang hệ thống ngoài (triển khai ở task `123-outbound-webhooks`).

## Thiết kế
- `designs/reference/preview-fluent.html`

## Spec liên quan
- `docs/specs/09_data_ingestion_integration.md` (Mục 4.3, 5)

## Quyết định kiến trúc
1. **Phản hồi nhanh `202 Accepted` qua Inbox:** Route HTTP không chạy chuẩn hóa/nạp DB nặng trực tiếp trên thread web mà chỉ xác thực chữ ký + lưu `RECON_WEBHOOK_INBOX` rồi để `worker` xử lý nền.
2. **Secret chỉ hiển thị 1 lần lúc khởi tạo/xoay khóa:** DB chỉ lưu bản mã hóa Fernet (`SECRET_ENC`); sau khi đóng hộp thoại, UI chỉ hiển thị trạng thái đã cấu hình.

## Các bước
### Bước 1 — Schema `RECON_WEBHOOK_ENDPOINT` & `RECON_WEBHOOK_INBOX`, Migration `0028`
- Làm: Thêm 2 bảng vào `app/db/metadata.py`, tạo `migrations/versions/0028_inbound_webhooks.py`, cập nhật `schema_inspector.py`, `metadata_migration.py` và chạy `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_webhook_inbound_schema.py` kiểm tra migration và unique constraint `(ENDPOINT_ID, EVENT_UID)`.
- Kiểm tra: `uv run pytest tests/unit/test_webhook_inbound_schema.py tests/unit/test_schema_drift.py -q`, `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Xác thực chữ ký HMAC-SHA256, Route `POST /api/v1/webhooks/<code>` & Service quản lý
- Làm: Xây dựng `app/engine/webhook_sig.py`, `app/schemas/webhook.py`, `app/services/webhook_inbound.py` và `app/routes/webhook_routes.py` (kiểm tra chữ ký, timestamp lệch ≤ 300s, `MAX_PAYLOAD_BYTES`, `Idempotency-Key` trả `200/202` an toàn khi gửi trùng, che header nhạy cảm trước khi lưu).
- Test viết trước: `tests/unit/test_webhook_inbound_route.py` kiểm tra chữ ký sai (`401`), timestamp quá hạn (`401`), payload quá cỡ (`413`), idempotency trùng không tạo 2 dòng Inbox và endpoint bị khóa (`404/403`).
- Kiểm tra: `uv run pytest tests/unit/test_webhook_inbound_route.py -q` → xanh.

### Bước 3 — Xử lý nền Inbox trong Worker & Tab Inbound Webhooks trên `/integrations`
- Làm: Nối `worker/runner.py` đọc `RECON_WEBHOOK_INBOX (STATUS='PENDING')` đẩy qua `integration_flow` vào `RECON_DS_<CODE>` theo đúng `WRITE_MODE` của luồng; bổ sung Tab **Inbound Webhooks** trên `/integrations` (quản lý endpoint, xoay secret, xem Inbox & nút Replay).
- Test viết trước: `tests/unit/test_webhook_inbound_worker.py` và mở rộng E2E `tests/e2e/test_integrations_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine` → toàn bộ xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` xanh
- [ ] Gửi `POST /api/v1/webhooks/<code>` có chữ ký hợp lệ trả `202` tức thì, `worker` nạp đúng vào `RECON_DS_<CODE>` theo `WRITE_MODE` của nguồn và chống trùng `Idempotency-Key`
- [ ] Không lộ Webhook secret hoặc header nhạy cảm trong DB Inbox / UI / log / audit

### Data Model Impact
- [x] Migration cập nhật (`0028_inbound_webhooks.py`).
- [x] DB model cập nhật (`RECON_WEBHOOK_ENDPOINT`, `RECON_WEBHOOK_INBOX`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- Không có.
