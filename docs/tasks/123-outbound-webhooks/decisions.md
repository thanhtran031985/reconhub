# Quyết định — 123-outbound-webhooks

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Dùng mô hình Transactional Outbox gửi nền qua `worker` kèm Exponential Backoff và giới hạn cấu hình cho `ADMIN` | Đảm bảo gửi tin cậy không chặn luồng nghiệp vụ chính và ngăn rò rỉ dữ liệu ra URL ngoài | `docs/specs/09_data_ingestion_integration.md` |
| 2026-12-07 | Bổ sung kiến trúc xác thực 2 lớp cho Outbound Webhook (`0032`: Destination Auth `NONE / API_KEY / BEARER / BASIC / CONNECTOR` + Custom Headers mã hóa Fernet kết hợp chữ ký Standard Webhooks HMAC-SHA256) và dừng retry sớm với lỗi `4xx` tĩnh | Theo chuẩn AWS EventBridge API Destinations + Standard Webhooks để đi qua được API Gateway doanh nghiệp yêu cầu khóa xác thực riêng của hệ thống ngoài mà vẫn bảo toàn tính toàn vẹn chữ ký số và không khóa tài khoản đích khi sai key | `migrations/versions/0032_outbound_webhook_dest_auth.py`, `app/services/webhook_outbound.py`, `app/ui/pages/integrations.py` |

## Câu hỏi còn mở
- Không có.
