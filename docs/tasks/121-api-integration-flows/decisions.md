# Quyết định — 121-api-integration-flows

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Lưu `WRITE_MODE` ngay trên `RECON_INTEGRATION_FLOW` để mỗi nguồn/luồng chủ động chọn chế độ ghi riêng vào Dataset đích | Cho phép cùng 1 Dataset nhận cả luồng realtime (`UPSERT`) lẫn luồng chốt kỳ (`REPLACE_RANGE`) | `docs/specs/09_data_ingestion_integration.md` |
| 2026-12-06 | Bổ sung `SESSION_TOKEN` (`0030`), Token Cache TTL + Reactive `401` Refresh, tải song song theo đợt (`concurrency=5`, `max_retries=5`) và bảng `RECON_FLOW_REQUEST_LOG` (`0031`) | Đáp ứng API ERP thực tế (>1.300 trang, ABP `Abp.TenantId`), không xin lại token ở từng trang và theo dõi trực tuyến từng request con trên lưới Tabulator | `app/services/api_connector.py`, `app/services/integration_flow.py`, `app/ui/pages/integrations.py` |
| 2026-12-07 | Bổ sung tab **Tiến trình đang chạy** & dừng chủ động (`kill_flow_job`, `KILL_JOB` trong `RECON_AUDIT_LOG`), đồng thời làm gọn tab **Lịch sử thực thi** (click dòng trực tiếp, bỏ cột `Xem chi tiết` và khối tóm tắt trùng) | Cho phép `ADMIN`/`TEMPLATE_OWNER` dừng an toàn các luồng tải lớn hoặc dọn khóa/lô treo mồ côi sau khi server khởi động lại mà không làm hỏng dữ liệu Dataset đích | `app/services/integration_flow.py`, `app/ui/pages/integrations.py`, `app/ui/assets/integrations_tabulator.js` |
| 2026-12-07 | Áp dụng nguyên tắc **Payload Pass-through** (`API-001`): bỏ ô `Cỡ trang` trên UI, giữ nguyên 100% JSON payload / query cấu hình và tự lưu form trước khi chạy **Dry-run** / **Chạy ngay** | Tránh xung đột hai nguồn sự thật làm ghi đè `page_size` trong payload người dùng; để backend đích quyết định toàn bộ số dòng mỗi trang và điều kiện dừng | `app/services/api_connector.py`, `app/engine/json_extract.py`, `docs/ai-memory/lessons/API-001-*.md` |

## Câu hỏi còn mở
- Không có.
