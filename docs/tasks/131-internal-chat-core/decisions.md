# Quyết định kỹ thuật — 131-internal-chat-core

## Đã chốt khi tạo task (2026-12-10)
1. **Phương án triển khai — Phương án C (Nhúng trực tiếp vào ReconHub)**:
   - Xây dựng trực tiếp trên stack hiện tại (Python 3.12, Flask, Dash 3 + DMC 2.x, SQLAlchemy 2 Core SQLite/Oracle, không Docker, chạy Waitress Windows / Gunicorn Linux).
   - Dùng chung tài khoản `RECON_USER`, phân quyền menu `RECON_ROLE_MENU` và kho lưu trữ cục bộ `storage/chat/`.
2. **Chia 2 giai đoạn rõ ràng**:
   - **GĐ1 (Task 131)**: 4 bảng DB + Migration + Data Model Explorer, REST API + SSE realtime, trang `/chat` (1–1 & nhóm, Reply, sửa/xóa mềm, đính kèm tệp an toàn, đánh dấu đã đọc + Badge chưa đọc ở Topbar).
   - **GĐ2 (Task sau)**: `@mention` nối chuông thông báo, tìm kiếm toàn cục xuyên phòng, và Drawer **Thảo luận** gắn ngữ cảnh trực tiếp trên `/runs`, `/issues`, `/ocr-documents`.
3. **Giao thức Realtime — SSE + REST POST (0 package mới)**:
   - Chọn SSE (`GET /api/v1/chat/stream`) + `InMemoryChatBus` (có giao diện trừu tượng `ChatRealtimeBus` dễ thay bằng Redis/DB bus sau) + fallback polling nhẹ thay vì `flask-socketio` để chạy mượt trên Waitress Windows / Gunicorn Linux và dễ đi qua VPN/reverse proxy.
4. **Render luồng tin nhắn bằng JS clientside thuần (`chat.js`)**:
   - Dùng `document.createElement` + `textContent` (tuyệt đối 0 `.innerHTML`) để cuộn mượt, không chớp DOM khi có tin nhắn mới và chống XSS triệt để.

## Đã chốt câu hỏi mở (2026-12-10)
- **Quyền tạo nhóm**: giữ mặc định — mọi user có quyền menu `chat` tạo được nhóm; chỉ `OWNER` của nhóm hoặc `ADMIN` được đổi tên nhóm, thêm/xóa thành viên hoặc lưu trữ nhóm.
- **Thời hạn sửa/thu hồi tin nhắn**: giữ mặc định — người gửi được sửa/thu hồi tin nhắn của chính mình không giới hạn thời gian (hiển thị dấu vết `Đã chỉnh sửa` / `Tin nhắn đã được thu hồi`); `OWNER` nhóm hoặc `ADMIN` được thu hồi tin nhắn vi phạm trong phòng.

## Câu hỏi còn mở
- Không có.

- **2026-12-11 (Cập nhật chéo từ Task 1002)**: Bổ sung `appendTextWithSafeLinks` trong `app/ui/assets/chat.js` (100% `document.createElement("a")` + `textContent`, 0 `innerHTML`) cho phép click link nội bộ `/` (chặn `//`) và `http(s)://` để điều hướng thẳng sang chứng từ/mục liên quan.
