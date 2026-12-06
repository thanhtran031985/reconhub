# Kế hoạch — 123-outbound-webhooks

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006 (active, medium): Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT

Pre-implementation checks:
- [UI-001] Tab Outbound Webhooks đặt gọn trong `app/ui/pages/integrations.py`, gọi trực tiếp `app/services/webhook_outbound.py`; không import chéo giữa các trang Dash.
- [UI-006] `RECON_WEBHOOK_SUBSCRIPTION` khai báo sẵn cột `EXT_ATTRS` đồng bộ chuẩn Dynamic Form.
- Tuân thủ Quy tắc Data Model Explorer (task 31): chạy uv run poe schema-introspect sau migration 0029 và giữ schema drift = 0.

Planned regression guards:
- tests/unit/test_webhook_outbound_schema.py (migration 0029 lên/xuống sạch, CheckConstraint STATUS, drift = 0)
- tests/unit/test_webhook_crypto.py (ký HMAC-SHA256, lịch backoff lũy tiến `30, 120, 600, 3600, 14400`, DTO Subscription)
- tests/unit/test_worker_integration_and_webhooks.py (phát sự kiện không ném lỗi làm hỏng luồng chính, worker gửi Outbox + retry + DEAD_LETTER)

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  * Ký chữ ký `X-ReconHub-Signature` & tính lịch retry lũy tiến: tái sử dụng `sign_webhook_payload` và `compute_outbox_backoff_seconds` từ `app/engine/webhook_sig.py`.
  * Chống SSRF khi gửi HTTP POST ra ngoài (kể cả khi đích trả redirect): tái sử dụng `validate_url` và `SafeRedirectHandler` từ `app/engine/ssrf_guard.py`.
  * Mã hóa `SECRET_ENC`: tái sử dụng `app/core/crypto.py` (Fernet).
- Scale & tải thực tế:
  * Mô hình Transactional Outbox (`RECON_WEBHOOK_OUTBOX`) tách hoàn toàn lệnh gọi HTTP khỏi luồng chạy `Run` / `Ingest` / `Export`; hook phát sự kiện bọc cách ly lỗi để không bao giờ làm hỏng giao dịch nghiệp vụ chính.
  * Đánh sẵn Index `(STATUS, NEXT_RETRY_AT)` và `(SUBSCRIPTION_ID, CREATED_AT)` trên `RECON_WEBHOOK_OUTBOX` để `worker` quét gửi và màn giám sát đạt O(log N).
- Security & RBAC:
  * Chỉ `ADMIN` được phép tạo/sửa/xóa/xoay khóa/ping `RECON_WEBHOOK_SUBSCRIPTION` và bật `ALLOW_PRIVATE_NET = 'Y'`.
  * Payload sự kiện chỉ chứa mã định danh, số liệu tổng hợp và trạng thái (tuyệt đối không đính kèm dữ liệu nhạy cảm hay bí mật hệ thống).
```

### Bước 1 — Schema `RECON_WEBHOOK_SUBSCRIPTION` & `RECON_WEBHOOK_OUTBOX`, Migration `0029`
- **File tạo/sửa**:
  - Sửa `app/db/metadata.py` (thêm `RECON_WEBHOOK_SUBSCRIPTION` kèm `ALLOW_PRIVATE_NET` & `EXT_ATTRS`, `RECON_WEBHOOK_OUTBOX` kèm `ix_recon_wh_outbox_status_next` & `ix_recon_wh_outbox_sub_created`).
  - Tạo `migrations/versions/0029_outbound_webhooks.py`, cập nhật `schema_inspector.py`, `metadata_migration.py` và chạy `uv run poe schema-introspect`.
- **Test viết trước**: `tests/unit/test_webhook_outbound_schema.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_outbound_schema.py tests/unit/test_schema_drift.py -q` và `uv run poe schema-introspect --check`.

### Bước 2 — Service Outbox, Ký HMAC, Backoff Retry & Gắn Event Hooks (Run / Ingest / Export)
- **File tạo/sửa**:
  - Tạo `app/services/webhook_outbound.py` (CRUD subscription dành riêng cho `ADMIN`, lọc theo `template_id`/`dataset_id`, enqueue Outbox, gửi HTTP kèm `X-ReconHub-Signature` + chống SSRF, exponential backoff → `DEAD_LETTER`, Ping Test, gửi lại thủ công kèm `RECON_AUDIT_LOG`).
  - Gắn event hooks an toàn tại `app/services/dataset.py`, `app/services/run_executor.py`, `worker/export_runner.py` và vòng gửi nền trong `worker/runner.py`.
- **Test viết trước**: `tests/unit/test_worker_integration_and_webhooks.py` (kèm unit test service Outbound).
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_worker_integration_and_webhooks.py -q`.

### Bước 3 — Giao diện Tab Outbound Webhooks, Ping Test & Gửi lại thủ công trên `/integrations`
- **File tạo/sửa**:
  - Mở rộng Tab **Outbound Webhooks** trên `app/ui/pages/integrations.py` (quản lý đăng ký, Ping Test, tra cứu lịch sử Outbox kèm HTTP status và nút Gửi lại).
- **Test viết trước**: mở rộng `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.
- **Lệnh kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/e2e/test_integrations_e2e.py -q`.

### Điểm tự suy ra & Gói cài đặt
- **Tự suy ra từ spec**: Bổ sung cột `ALLOW_PRIVATE_NET` (`'Y'/'N'`, mặc định `'N'`) trên `RECON_WEBHOOK_SUBSCRIPTION` đồng bộ với `RECON_API_CONNECTOR` (spec 09 §5.2) để `ADMIN` chủ động cho phép nhận Webhook nội bộ LAN/VPN khi cần.
- **Package cài thêm**: **Không có**.
- **Câu hỏi mở**: Không có.
