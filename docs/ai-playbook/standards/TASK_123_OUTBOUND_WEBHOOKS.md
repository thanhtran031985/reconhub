# 123-outbound-webhooks — Outbound Webhook (Outbox Queue, HMAC Signing, Exponential Backoff & Event Hooks)

- Mã: `TASK_123_OUTBOUND_WEBHOOKS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 121 - Nhánh git: feat/123-outbound-webhooks 1. Cho phép ReconHub chủ động phát thông báo sự kiện chuẩn JSON ra hệ thống bên ngoài (`RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED`, `INGEST_COMPLETED`, `INGEST_FAILED`, `REPORT_EXPORT_READY`) thông qua bảng đăng ký `RECON_WEBHOOK_SUBSCRIPTION` và hàng đợi `RECON_WEBHOOK_OUTBOX`.

# 123-outbound-webhooks — Outbound Webhook (Outbox Queue, HMAC Signing, Exponential Backoff & Event Hooks)

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 121
- Nhánh git: feat/123-outbound-webhooks

## Mục tiêu
1. Cho phép ReconHub chủ động phát thông báo sự kiện chuẩn JSON ra hệ thống bên ngoài (`RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED`, `INGEST_COMPLETED`, `INGEST_FAILED`, `REPORT_EXPORT_READY`) thông qua bảng đăng ký `RECON_WEBHOOK_SUBSCRIPTION` và hàng đợi `RECON_WEBHOOK_OUTBOX`.
2. Ký chữ ký HMAC-SHA256 (`X-ReconHub-Signature`), kiểm tra chống SSRF, gửi bất đồng bộ qua `worker` với cơ chế **Exponential Backoff Retry** khi đích trả lỗi mạng / HTTP 5xx, và chuyển sang `DEAD_LETTER` khi hết lượt thử.
3. Bổ sung Tab **Outbound Webhooks** trên `/integrations` để đăng ký URL nhận sự kiện (chỉ `ADMIN`), gửi bản tin thử (`Ping Test`), tra cứu HTTP status trả về và bấm **Gửi lại thủ công**.

## Phạm vi
- Database & Migration: `app/db/metadata.py` (`RECON_WEBHOOK_SUBSCRIPTION`, `RECON_WEBHOOK_OUTBOX`), `migrations/versions/0029_outbound_webhooks.py`, `schema_inspector.py`, `metadata_migration.py`, regenerate `schema-manifest.json` & `schema-history.json`.
- Services & Worker: `app/services/webhook_outbound.py` (CRUD subscription, enqueue event, gửi có ký HMAC + chống SSRF + backoff retry, manual retry, ping test), tích hợp phát sự kiện tại `run_executor.py`, `dataset.py`/`integration_flow.py`, `export_runner.py` và gửi nền trong `worker/runner.py`.
- UI: Mở rộng Tab **Outbound Webhooks** trên `app/ui/pages/integrations.py`.
- Tests: unit tests cho enqueue/filter/HMAC/backoff/SSRF + E2E nhận Outbound Webhook trên mock HTTP receiver nội bộ.

## Ngoài phạm vi
- Không gửi dữ liệu thô nhạy cảm hoặc mật khẩu trong payload sự kiện (chỉ gửi mã định danh, số liệu tổng hợp và trạng thái).

## Thiết kế
- `designs/reference/preview-fluent.html`

## Spec liên quan
- `docs/specs/09_data_ingestion_integration.md` (Mục 4.4, 5)

## Quyết định kiến trúc
1. **Mô hình Transactional Outbox:** Sự kiện chỉ ghi vào `RECON_WEBHOOK_OUTBOX` (không gọi HTTP trực tiếp trên luồng chạy chính để không làm chậm/lỗi Run hoặc Export), `worker` quét gửi kèm retry lũy tiến (`30s → 2m → 10m → 1h → 4h`).
2. **Chỉ `ADMIN` quản lý Outbound Subscription:** Ngăn người dùng thường đăng ký URL ra ngoài làm rò rỉ siêu dữ liệu vận hành.

## Các bước
### Bước 1 — Schema `RECON_WEBHOOK_SUBSCRIPTION` & `RECON_WEBHOOK_OUTBOX`, Migration `0029`
- Làm: Thêm 2 bảng vào `app/db/metadata.py`, tạo `migrations/versions/0029_outbound_webhooks.py`, cập nhật `schema_inspector.py`, `metadata_migration.py` và chạy `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_webhook_outbound_schema.py`.
- Kiểm tra: `uv run pytest tests/unit/test_webhook_outbound_schema.py tests/unit/test_schema_drift.py -q`, `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Service Outbox, Ký HMAC, Backoff Retry & Gắn Event Hooks (Run / Ingest / Export)
- Làm: Xây dựng `app/services/webhook_outbound.py` và gắn hook phát sự kiện vào `run_executor.py`, `dataset.py`/`integration_flow.py`, `export_runner.py` cùng vòng gửi nền trong `worker/runner.py`.
- Test viết trước: `tests/unit/test_webhook_outbound_service.py` kiểm tra lọc sự kiện, ký HMAC, tính `NEXT_RETRY_AT`, chuyển `DEAD_LETTER` sau `MAX_RETRIES`, chặn SSRF và chỉ cho `ADMIN` cấu hình.
- Kiểm tra: `uv run pytest tests/unit/test_webhook_outbound_service.py -q` → xanh.

### Bước 3 — Giao diện Tab Outbound Webhooks, Ping Test & Gửi lại thủ công trên `/integrations`
- Làm: Bổ sung Tab **Outbound Webhooks** vào `app/ui/pages/integrations.py` (quản lý đăng ký, Ping Test, bảng lịch sử Outbox kèm HTTP status và nút Gửi lại).
- Test viết trước: mở rộng `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine` → toàn bộ xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` xanh
- [ ] Khi Run đối soát hoặc luồng nạp hoàn tất, Outbox tự động gửi JSON ký HMAC đúng đích và retry đúng lịch khi lỗi tạm thời
- [ ] Chỉ `ADMIN` được tạo/sửa Outbound Subscription; chống SSRF và không lộ secret

### Data Model Impact
- [x] Migration cập nhật (`0029_outbound_webhooks.py`).
- [x] DB model cập nhật (`RECON_WEBHOOK_SUBSCRIPTION`, `RECON_WEBHOOK_OUTBOX`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- Không có.
