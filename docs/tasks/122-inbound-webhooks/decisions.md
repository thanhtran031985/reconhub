# Quyết định — 122-inbound-webhooks

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Nhận Webhook theo mô hình Inbox bất đồng bộ (`202 Accepted`) + xác thực HMAC-SHA256 & `Idempotency-Key` | Tránh timeout phía đối tác khi lô dữ liệu lớn và chống nhân đôi bản ghi khi đối tác retry | `docs/specs/09_data_ingestion_integration.md` |
| 2026-12-07 | Hỗ trợ tự khởi tạo bảng Dataset đích từ `field_mapping` cho luồng `WEBHOOK` và hỗ trợ `records_json_path = "AUTO"` khi bóc gói tin Inbox | Cho phép người dùng tạo nhanh luồng Inbound Webhook mới mà không cần chọn `API Connector` hay tạo thủ công bảng Dataset trước | `app/services/integration_flow.py`, `app/services/webhook_inbound.py`, `app/ui/pages/integrations.py` |

## Câu hỏi còn mở
- Không có.
