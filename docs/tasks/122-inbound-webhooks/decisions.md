# Quyết định — 122-inbound-webhooks

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Nhận Webhook theo mô hình Inbox bất đồng bộ (`202 Accepted`) + xác thực HMAC-SHA256 & `Idempotency-Key` | Tránh timeout phía đối tác khi lô dữ liệu lớn và chống nhân đôi bản ghi khi đối tác retry | `docs/specs/09_data_ingestion_integration.md` |

## Câu hỏi còn mở
- Không có.
