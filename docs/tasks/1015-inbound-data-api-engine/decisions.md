# Quyết định — 1015-inbound-data-api-engine

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-16 | Mount endpoint `/api/v1/ingest/{api_code}` trên cổng FastAPI độc lập (`relay_api/main.py`, `:8060`) và chỉ cho phép ghi vào bảng Dataset (`RECON_DS_*`) | Tách tải khỏi Dash/Flask, tận dụng OpenAPI `/docs` + streaming `413`, và chặn tuyệt đối rủi ro sửa/xóa bảng hệ thống lõi | Thêm `relay_api/ingest_routes.py`; kiểm tra `validate_dataset_table_name` |
| 2026-12-16 | Mặc định `DELETE_POLICY = SOFT_DELETE` (`__IS_DELETED='Y'`) và cấm `eval()` cho bộ Validation Rules | Bảo toàn vết đối soát/kiểm toán tài chính (Order-to-Cash) và loại bỏ hoàn toàn lỗ hổng RCE | Thêm cột hệ thống mềm cho Dataset; dùng bộ đánh giá AST whitelist trong `payload_validator.py` |
| 2026-12-16 | Chốt chế độ xử lý lỗi batch `SYNC` = `ALL_OR_NOTHING` (`422`) và hỗ trợ đủ 4 cơ chế xác thực gồm `OAUTH2_CLIENT_CREDENTIALS` | Bảo toàn tính nguyên tử tài chính (Order-to-Cash) và đáp ứng chuẩn doanh nghiệp OAuth2 Client Credentials (RFC 6749) ngay GĐ1 bằng `PyJWT` có sẵn | Thêm `OAUTH_CLIENT_ID`, `OAUTH_TOKEN_TTL_SEC` trên `RECON_INBOUND_API` và endpoint `POST /api/v1/ingest/oauth/token` |

## Câu hỏi còn mở
- Không có (đã chốt toàn bộ ngày 2026-12-16).
