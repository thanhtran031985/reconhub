# Quyết định — 121-api-integration-flows

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Lưu `WRITE_MODE` ngay trên `RECON_INTEGRATION_FLOW` để mỗi nguồn/luồng chủ động chọn chế độ ghi riêng vào Dataset đích | Cho phép cùng 1 Dataset nhận cả luồng realtime (`UPSERT`) lẫn luồng chốt kỳ (`REPLACE_RANGE`) | `docs/specs/09_data_ingestion_integration.md` |

## Câu hỏi còn mở
- Không có.
