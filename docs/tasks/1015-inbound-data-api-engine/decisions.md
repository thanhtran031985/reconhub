# Quyết định — 1015-inbound-data-api-engine

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-16 | Mount endpoint `/api/v1/ingest/{api_code}` trên cổng FastAPI độc lập (`relay_api/main.py`, `:8060`) và chỉ cho phép ghi vào bảng Dataset (`RECON_DS_*`) | Tách tải khỏi Dash/Flask, tận dụng OpenAPI `/docs` + streaming `413`, và chặn tuyệt đối rủi ro sửa/xóa bảng hệ thống lõi | Thêm `relay_api/ingest_routes.py`; kiểm tra `validate_dataset_table_name` |
| 2026-12-16 | Mặc định `DELETE_POLICY = SOFT_DELETE` (`__IS_DELETED='Y'`) và cấm `eval()` cho bộ Validation Rules | Bảo toàn vết đối soát/kiểm toán tài chính (Order-to-Cash) và loại bỏ hoàn toàn lỗ hổng RCE | Thêm cột hệ thống mềm cho Dataset; dùng bộ đánh giá AST whitelist trong `payload_validator.py` |

## Câu hỏi còn mở
- Chế độ xử lý lỗi batch `SYNC`: mặc định `ALL_OR_NOTHING` (`422`) hay cần thêm tùy chọn `PARTIAL_OK` (`207`)?
- Nhóm chế độ xác thực GĐ1: `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY` đã đủ chưa hay cần thêm `OAUTH2` ngay ở task 1015?
