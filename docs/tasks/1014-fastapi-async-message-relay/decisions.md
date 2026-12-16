# Quyết định — 1014-fastapi-async-message-relay

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-16 | Tách dịch vụ FastAPI độc lập cho Message Relay API (`relay_api/main.py`, cổng riêng giống `sso_server`), không thay lõi Flask của Dash | Giữ nguyên ổn định Dash/Flask/Waitress/Gunicorn, cô lập tải API với UI, tận dụng Swagger `/docs` & `async` + `httpx` đã có sẵn trong `pyproject.toml` | Thêm lệnh `uv run poe relay-api` và `uv run poe relay-worker`; chia sẻ `app/services/` & DB |
| 2026-12-16 | Chạy mặc định trên SQLite (WAL + `busy_timeout`), tương thích đồng bộ sang Oracle | Đúng quy tắc kiến trúc ReconHub cho môi trường test nội bộ và mở rộng production sau này | Dùng SQLAlchemy Core, Alembic batch mode, claim job trong `app/db/dialect.py` |
| 2026-12-16 | Giao tiếp B theo 2 pha bất đồng bộ (ACK tức thì + Callback kết quả) với `callback_url` & `callback_token` do ReconHub chủ động cấp | Khớp quy trình xử lý bất đồng bộ thực tế của Hệ thống B và chống giả mạo callback | Sinh `callback_token` 1 lần dùng (lưu SHA-256 hash), ghép `callback_url` từ `RECON_PUBLIC_BASE_URL` |
| 2026-12-16 | Trả kết quả về A hỗ trợ song song cả Push (Webhook Callback) và Pull (GET Polling API) | Tăng độ tin cậy khi A gặp sự cố mạng lúc Push; tách bạch trạng thái B và trạng thái giao hàng A | Tách `B_STATUS` và `A_PUSH_STATUS` trên `RECON_RELAY_MESSAGE` |
| 2026-12-16 | Tích hợp sẵn Mock System B (+ Mock A Receiver) cho môi trường test nội bộ và bổ sung Workflow 4 chặng trực quan trên UI | Giúp end-user và đội tích hợp kiểm thử trọn vòng end-to-end ngay trên UI mà không phụ thuộc hệ thống ngoài | Chỉ bật khi `RECON_RELAY_ENABLE_MOCK_B=true`; vẽ Workflow bằng Structured HTML Cards chuẩn `approval_flow_diagram.py` |
| 2026-12-16 | Chốt 3 tham số mở: menu đặt trong nhóm **Cấu hình (`CAU_HINH`)**, mặc định nhúng callback cho B ở **JSON Body** (`JSON_BODY`), ngưỡng cảnh báo giữ payload **30 ngày** | Người dùng xác nhận trước khi lập mã; đồng nhất vị trí với *Luồng tích hợp* và ngưỡng dữ liệu tạm 30 ngày | Cập nhật `app/ui/menus.py`, default cột `B_CALLBACK_EMBED_MODE='JSON_BODY'`, `RETENTION_WARN_DAYS=30` |

## Câu hỏi còn mở
- Không còn câu hỏi mở (đã chốt toàn bộ ngày 2026-12-16).
