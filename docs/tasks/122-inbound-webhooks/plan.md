# Kế hoạch — 122-inbound-webhooks

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006 (active, medium): Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT

Pre-implementation checks:
- [UI-001] Tab Inbound Webhooks tích hợp gọn trong `app/ui/pages/integrations.py`, dùng chung component tại `app/ui/components/` và service tại `app/services/webhook_inbound.py`; tuyệt đối không import chéo giữa các trang Dash.
- [UI-006] `RECON_WEBHOOK_ENDPOINT` khai báo sẵn cột `EXT_ATTRS` đồng bộ chuẩn Dynamic Form.
- Tuân thủ Quy tắc Data Model Explorer (task 31): chạy uv run poe schema-introspect sau migration 0028 và giữ schema drift = 0.

Planned regression guards:
- tests/unit/test_webhook_inbound_schema.py (migration 0028 lên/xuống sạch, UniqueConstraint ENDPOINT_ID + EVENT_UID, drift = 0)
- tests/unit/test_webhook_crypto.py (HMAC-SHA256 timing-safe, kiểm tra độ lệch timestamp ±300s, Bearer token, che header nhạy cảm)
- tests/unit/test_webhook_inbound.py (route POST /api/v1/webhooks/<code> 401/403/404/413/202, idempotency, spill file nguyên tử > 256 KB, replay)

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  * Mã hóa `SECRET_ENC`: tái sử dụng `app/core/crypto.py` (Fernet).
  * Ánh xạ trường & nạp dữ liệu vào `RECON_DS_<CODE>` theo `WRITE_MODE` của luồng + kích hoạt đối soát: tái sử dụng trực tiếp pipeline thực thi của `app/services/integration_flow.py` và `ingest_records_or_df_to_dataset` (`app/services/dataset.py`).
- Scale & tải thực tế:
  * Route `POST /api/v1/webhooks/<code>` đọc stream có giới hạn `request.stream.read(max_bytes + 1)` để từ chối `413` ngay mà không cấp phát tràn bộ nhớ; payload > 256 KB ghi ra đĩa nguyên tử qua `os.replace` thay vì nhồi vào SQLite/Oracle; trả `202 Accepted` tức thì để `worker` xử lý nền theo Index `(STATUS, RECEIVED_AT)`.
- Security & RBAC:
  * Miễn phiên đăng nhập Flask hẹp duy nhất cho `POST /api/v1/webhooks/<slug>`; bắt buộc xác thực chữ ký HMAC-SHA256 (`hmac.compare_digest` + chống replay timestamp ±300s) hoặc Bearer Token *trước* khi kiểm tra `Idempotency-Key`.
  * Che toàn bộ header nhạy cảm (`Authorization`, `Cookie`, `X-Api-Key`, `X-Webhook-Signature`, `*secret*/*token*/*key*`) trước khi lưu `HEADERS_REDACTED_JSON`; secret chỉ hiển thị 1 lần lúc tạo hoặc xoay khóa.
```

### Bước 1 — Schema `RECON_WEBHOOK_ENDPOINT` & `RECON_WEBHOOK_INBOX`, Migration `0028`
- **File tạo/sửa**:
  - Sửa `app/db/metadata.py` (thêm `RECON_WEBHOOK_ENDPOINT`, `RECON_WEBHOOK_INBOX` kèm `uq_recon_wh_inbox_ep_uid` và `ix_recon_wh_inbox_status_rcv`).
  - Tạo `migrations/versions/0028_inbound_webhooks.py`, cập nhật `schema_inspector.py`, `metadata_migration.py`, `errors.py` và chạy `uv run poe schema-introspect`.
- **Test viết trước**: `tests/unit/test_webhook_inbound_schema.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_inbound_schema.py tests/unit/test_schema_drift.py -q` và `uv run poe schema-introspect --check`.

### Bước 2 — Xác thực chữ ký HMAC-SHA256, Route `POST /api/v1/webhooks/<code>` & Service quản lý
- **File tạo/sửa**:
  - Tạo `app/engine/webhook_sig.py` và `app/schemas/webhook.py`.
  - Tạo `app/services/webhook_inbound.py` (CRUD endpoint, sinh/xoay secret một lần, nhận sự kiện vào Inbox kèm spill nguyên tử > 256 KB, `process_pending_webhook_inbox`, `replay_webhook_inbox_item` kèm `RECON_AUDIT_LOG`).
  - Tạo `app/routes/webhook_routes.py` (`POST /api/v1/webhooks/<endpoint_code>`) và đăng ký blueprint trong `app/ui/app.py`.
- **Test viết trước**: `tests/unit/test_webhook_crypto.py` và `tests/unit/test_webhook_inbound.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_crypto.py tests/unit/test_webhook_inbound.py -q`.

### Bước 3 — Xử lý nền Inbox trong Worker & Tab Inbound Webhooks trên `/integrations`
- **File tạo/sửa**:
  - Nối `process_pending_webhook_inbox` vào chu kỳ nền của `worker/runner.py`.
  - Mở rộng Tab **Inbound Webhooks** trên `app/ui/pages/integrations.py` (tạo/sửa endpoint, sao chép URL & secret một lần, xoay khóa, danh sách Inbox và nút Phát lại).
- **Test viết trước**: `tests/unit/test_worker_integration_and_webhooks.py`, `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.
- **Lệnh kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/e2e/test_integrations_e2e.py -q`.

### Điểm tự suy ra & Gói cài đặt
- **Tự suy ra từ spec**: Payload Inbound Webhook vượt 256 KB (nhưng ≤ `MAX_PAYLOAD_BYTES`, mặc định 5 MB) tự động lưu file nguyên tử trong `storage/webhooks/` và gắn `STORAGE_PATH` trên `RECON_WEBHOOK_INBOX`.
- **Package cài thêm**: **Không có**.
- **Câu hỏi mở**: Không có.
