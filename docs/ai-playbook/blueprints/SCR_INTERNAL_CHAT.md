# Chat Nội bộ Thời gian thực Theo Phòng và Đính kèm Chứng từ

- Mã: `SCR_INTERNAL_CHAT`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Kênh trao đổi nội bộ gắn liền với quy trình đối soát: phòng chat trực tiếp và nhóm, đính kèm tệp an toàn, đếm tin chưa đọc và giao tiếp nhẹ qua endpoint riêng không làm nặng Dash layout.

## 1. Mục tiêu và Phạm vi
Giúp đội vận hành, kế toán và quản trị trao đổi xử lý chênh lệch ngay trong ứng dụng có lưu vết tập trung.

## 2. Bố cục UX và Tính năng cốt lõi (`3-Pane Chat Workspace (Rooms | Message Stream | Members & Attachments)`)
- Danh sách phòng chat trực tiếp (1-1) và nhóm, hiển thị tin nhắn mới nhất và bộ đếm chưa đọc.
- Luồng tin nhắn cuộn ngược tải theo trang (cursor pagination), gửi tin nhắn nhanh bằng Enter và đính kèm tệp.
- Quản lý thành viên phòng nhóm, tìm kiếm tin nhắn và tải tệp đính kèm có kiểm tra quyền thành viên phòng.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Phân trang tin nhắn theo `before_message_id` (cursor) thay vì OFFSET để không bị nhảy tin khi có tin mới.
- Mọi tệp đính kèm lưu metadata ở `RECON_CHAT_ATTACHMENT` và kiểm soát dung lượng, định dạng an toàn.
- Bảng CSDL chính: `RECON_CHAT_ROOM, RECON_CHAT_MEMBER, RECON_CHAT_MESSAGE, RECON_CHAT_ATTACHMENT`.
- Services liên quan: `app.services.perm`.

## 4. Phân quyền và Bảo mật
- Mọi API đọc/gửi tin nhắn và tải tệp đính kèm bắt buộc kiểm tra người dùng hiện tại có mặt trong `RECON_CHAT_MEMBER` (chống IDOR).
- Render nội dung tin nhắn bằng `textContent` thuần, tuyệt đối không dùng `innerHTML` thô chống XSS.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Chat Nội bộ Thời gian thực Theo Phòng và Đính kèm Chứng từ

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `3-Pane Chat Workspace (Rooms | Message Stream | Members & Attachments)`

## 1. Mục tiêu nghiệp vụ
Giúp đội vận hành, kế toán và quản trị trao đổi xử lý chênh lệch ngay trong ứng dụng có lưu vết tập trung.

## 2. Yêu cầu chức năng và luồng tương tác
- Danh sách phòng chat trực tiếp (1-1) và nhóm, hiển thị tin nhắn mới nhất và bộ đếm chưa đọc.
- Luồng tin nhắn cuộn ngược tải theo trang (cursor pagination), gửi tin nhắn nhanh bằng Enter và đính kèm tệp.
- Quản lý thành viên phòng nhóm, tìm kiếm tin nhắn và tải tệp đính kèm có kiểm tra quyền thành viên phòng.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Phân trang tin nhắn theo `before_message_id` (cursor) thay vì OFFSET để không bị nhảy tin khi có tin mới.
- Mọi tệp đính kèm lưu metadata ở `RECON_CHAT_ATTACHMENT` và kiểm soát dung lượng, định dạng an toàn.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Mọi API đọc/gửi tin nhắn và tải tệp đính kèm bắt buộc kiểm tra người dùng hiện tại có mặt trong `RECON_CHAT_MEMBER` (chống IDOR).
- Render nội dung tin nhắn bằng `textContent` thuần, tuyệt đối không dùng `innerHTML` thô chống XSS.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Người dùng ngoài phòng đoán được room_id hoặc attachment_id để xem trộm tin nhắn**: Lộ dữ liệu tài chính và chứng từ nội bộ giữa các phòng ban. (Phòng tránh: Kiểm tra tư cách thành viên phòng ở mọi endpoint đọc lịch sử, gửi tin và tải tệp.)
2. **[MEDIUM] Bỏ sót đánh dấu đã đọc khiến badge thông báo tin nhắn mới bị lệch**: Người dùng luôn thấy thông báo chưa đọc dù đã mở phòng xem xong. (Phòng tránh: Cập nhật mốc `LAST_READ_MESSAGE_ID` theo từng thành viên ngay khi mở phòng và khi nhận tin lúc đang focus.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Dựng hàng trăm bong bóng chat bằng component Python Dash trong mỗi lần poll**: Gây chậm và phình cây component Dash (`UI-012`). (Phòng tránh: Dùng JS client gọn gọi API JSON riêng và tạo DOM an toàn bằng `document.createElement` + `textContent`.)
2. **[MEDIUM] Cố định chiều cao sai khiến ô nhập chat bị đẩy ra khỏi màn hình 1366x768**: Phá vỡ trải nghiệm nhắn tin (`UI-010`). (Phòng tránh: Khóa khung chat 3 phần (header cố định, danh sách tin nhắn `flex: 1; min-height: 0; overflow-y: auto`, ô nhập cố định đáy).)
