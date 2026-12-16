# Cài đặt Hệ thống, Trung tâm Thông báo và Sức khỏe Worker

- Mã: `SCR_SYSTEM_SETTINGS_NOTIF_QUEUE`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cụm vận hành hệ thống: cấu hình SMTP, Telegram, ngưỡng timeout/retention (`/settings`), trung tâm thông báo trong ứng dụng kèm tùy chọn nhận tin (`/notifications`) và giám sát hàng đợi Worker (`/queue-health`).

## 1. Mục tiêu và Phạm vi
Cung cấp bảng điều khiển vận hành tập trung để cấu hình kênh gửi tin, quản lý thông báo cá nhân và giám sát độ khỏe tiến trình nền.

## 2. Bố cục UX và Tính năng cốt lõi (`Tabbed System Config + Notification Inbox + Real-Time Worker Queue Health Monitor`)
- Cài đặt hệ thống (`/settings`): cấu hình SMTP (có nút gửi thử), Bot Telegram (token mã hóa Fernet), timeout báo cáo và chính sách giữ tệp xuất.
- Trung tâm thông báo (`/notifications`): xem tất cả/chưa đọc, đánh dấu đã đọc đơn lẻ hoặc tất cả, điều hướng tới đối tượng liên quan và thiết lập kênh nhận theo loại sự kiện.
- Sức khỏe hàng đợi (`/queue-health`): hiển thị trạng thái nhịp tim Worker, số job READY/RUNNING/FAILED, hàng đợi xuất báo cáo và lịch sử lỗi gần nhất.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Tất cả cấu hình hệ thống lưu dạng khóa-giá trị có kiểu trong `RECON_APP_SETTING`; các trường bí mật (SMTP password, Telegram token) mã hóa Fernet.
- Trạng thái sức khỏe Worker tính theo mốc heartbeat so với ngưỡng cảnh báo (không dựa vào biến RAM nội bộ của tiến trình web).
- Bảng CSDL chính: `RECON_APP_SETTING, RECON_EMAIL_TEMPLATE, RECON_NOTIFICATION, RECON_NOTIFICATION_PREF, RECON_RUN_QUEUE`.
- Services liên quan: `app.services.email_template, app.services.export_retention, app.services.notification, app.services.perm, app.services.report_export, app.services.report_run, app.services.report_timeouts, app.services.smtp_settings, app.services.telegram_notify, app.services.worker_health`.

## 4. Phân quyền và Bảo mật
- Trang `/settings` chỉ mở cho ADMIN; mọi người dùng chỉ được đọc và đánh dấu đã đọc thông báo của chính mình.
- Không trả mật khẩu SMTP hoặc token Telegram về client; chỉ trả trạng thái đã cấu hình.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Cài đặt Hệ thống, Trung tâm Thông báo và Sức khỏe Worker

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Tabbed System Config + Notification Inbox + Real-Time Worker Queue Health Monitor`

## 1. Mục tiêu nghiệp vụ
Cung cấp bảng điều khiển vận hành tập trung để cấu hình kênh gửi tin, quản lý thông báo cá nhân và giám sát độ khỏe tiến trình nền.

## 2. Yêu cầu chức năng và luồng tương tác
- Cài đặt hệ thống (`/settings`): cấu hình SMTP (có nút gửi thử), Bot Telegram (token mã hóa Fernet), timeout báo cáo và chính sách giữ tệp xuất.
- Trung tâm thông báo (`/notifications`): xem tất cả/chưa đọc, đánh dấu đã đọc đơn lẻ hoặc tất cả, điều hướng tới đối tượng liên quan và thiết lập kênh nhận theo loại sự kiện.
- Sức khỏe hàng đợi (`/queue-health`): hiển thị trạng thái nhịp tim Worker, số job READY/RUNNING/FAILED, hàng đợi xuất báo cáo và lịch sử lỗi gần nhất.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Tất cả cấu hình hệ thống lưu dạng khóa-giá trị có kiểu trong `RECON_APP_SETTING`; các trường bí mật (SMTP password, Telegram token) mã hóa Fernet.
- Trạng thái sức khỏe Worker tính theo mốc heartbeat so với ngưỡng cảnh báo (không dựa vào biến RAM nội bộ của tiến trình web).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Trang `/settings` chỉ mở cho ADMIN; mọi người dùng chỉ được đọc và đánh dấu đã đọc thông báo của chính mình.
- Không trả mật khẩu SMTP hoặc token Telegram về client; chỉ trả trạng thái đã cấu hình.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Người dùng chạy đối soát khi Worker bị dừng nhưng không hề nhận được cảnh báo**: Phiên chạy nằm mãi ở trạng thái QUEUED làm đội vận hành chờ đợi vô ích. (Phòng tránh: Theo dõi nhịp tim Worker tại `/queue-health` và hiển thị cảnh báo trạng thái Worker khi bị trễ nhịp.)
2. **[HIGH] Đánh dấu đã đọc nhầm thông báo của người dùng khác qua ID truyền từ client**: Lỗi IDOR làm người dùng khác bỏ lỡ thông báo phê duyệt hoặc lỗi hệ thống. (Phòng tránh: Mọi câu lệnh UPDATE trên `RECON_NOTIFICATION` bắt buộc có điều kiện `AND USER_ID = ctx.user_id`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Poll thông báo trên shell gây lỗi ở các trang không có shell (login/reset-password)**: Callback gắn `dcc.Interval` với biểu tượng chuông không tồn tại ở trang đăng nhập (`CAND-UI-005`). (Phòng tránh: Giữ placeholder hoặc tách cơ chế poll không phụ thuộc vào phần tử chỉ có ở trang đã đăng nhập.)
2. **[MEDIUM] Gửi thử SMTP không đặt timeout socket**: Máy chủ mail không phản hồi làm treo request kiểm tra cấu hình. (Phòng tránh: Đặt timeout kết nối 10 giây và hiển thị trạng thái đang gửi thử rõ ràng (`UI-013`).)
