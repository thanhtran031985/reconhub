# Quyết định — 123-outbound-webhooks

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Dùng mô hình Transactional Outbox gửi nền qua `worker` kèm Exponential Backoff và giới hạn cấu hình cho `ADMIN` | Đảm bảo gửi tin cậy không chặn luồng nghiệp vụ chính và ngăn rò rỉ dữ liệu ra URL ngoài | `docs/specs/09_data_ingestion_integration.md` |

## Câu hỏi còn mở
- Không có.
