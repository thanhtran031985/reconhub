# Luồng Xác thực, Khôi phục Mật khẩu và Trang Chặn Truy cập

- Mã: `SCR_AUTH_SESSION_FLOW`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cụm màn hình xác thực không dùng AppShell: đăng nhập tài khoản nội bộ hoặc nút SSO doanh nghiệp, quên/đặt lại mật khẩu bằng token một lần có hạn và các trang thông báo 403/tài khoản bị tạm khóa.

## 1. Mục tiêu và Phạm vi
Bảo vệ cổng vào ứng dụng đạt chuẩn bảo mật doanh nghiệp với trải nghiệm đăng nhập và khôi phục mật khẩu rõ ràng.

## 2. Bố cục UX và Tính năng cốt lõi (`Shellless Centered Auth Card + Secure Reset Token Flow + Access Error States`)
- Trang Đăng nhập (`/login`): đăng nhập username/mật khẩu nội bộ và tự hiển thị các nút nhà cung cấp SSO đang kích hoạt.
- Quên mật khẩu (`/forgot-password`) và Đặt lại mật khẩu (`/reset-password`): sinh token ngẫu nhiên băm trong DB, hết hạn ngắn và chỉ dùng 1 lần.
- Trang Không đủ quyền (`/forbidden`) và Tài khoản tạm khóa (`/suspended`): giải thích rõ nguyên nhân và nút quay lại an toàn.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Token đặt lại mật khẩu chỉ lưu dạng hash trong `RECON_PASSWORD_RESET_TOKEN` và đánh dấu `USED_AT` ngay khi sử dụng.
- Mọi lượt đăng nhập thành công/thất bại ghi vào `RECON_LOGIN_LOG` (không ghi mật khẩu).
- Bảng CSDL chính: `RECON_USER, RECON_LOGIN_LOG, RECON_PASSWORD_RESET_TOKEN, RECON_SSO_PROVIDER`.
- Services liên quan: `app.services.password_reset, app.services.perm, app.services.smtp_settings, app.services.sso_provider, app.services.user`.

## 4. Phân quyền và Bảo mật
- Khóa tài khoản tạm thời sau `LOGIN_MAX_FAILS` lần sai liên tiếp; thông báo lỗi chung không tiết lộ tài khoản có tồn tại hay không.
- Cookie phiên đặt `HttpOnly`, `SameSite=Lax`, thời hạn `SESSION_HOURS`; chỉ điều hướng về đường dẫn nội bộ hợp lệ (chống Open Redirect).
- Vai trò truy cập: `PUBLIC, ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `CAND-UI-005, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Luồng Xác thực, Khôi phục Mật khẩu và Trang Chặn Truy cập

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Shellless Centered Auth Card + Secure Reset Token Flow + Access Error States`

## 1. Mục tiêu nghiệp vụ
Bảo vệ cổng vào ứng dụng đạt chuẩn bảo mật doanh nghiệp với trải nghiệm đăng nhập và khôi phục mật khẩu rõ ràng.

## 2. Yêu cầu chức năng và luồng tương tác
- Trang Đăng nhập (`/login`): đăng nhập username/mật khẩu nội bộ và tự hiển thị các nút nhà cung cấp SSO đang kích hoạt.
- Quên mật khẩu (`/forgot-password`) và Đặt lại mật khẩu (`/reset-password`): sinh token ngẫu nhiên băm trong DB, hết hạn ngắn và chỉ dùng 1 lần.
- Trang Không đủ quyền (`/forbidden`) và Tài khoản tạm khóa (`/suspended`): giải thích rõ nguyên nhân và nút quay lại an toàn.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Token đặt lại mật khẩu chỉ lưu dạng hash trong `RECON_PASSWORD_RESET_TOKEN` và đánh dấu `USED_AT` ngay khi sử dụng.
- Mọi lượt đăng nhập thành công/thất bại ghi vào `RECON_LOGIN_LOG` (không ghi mật khẩu).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Khóa tài khoản tạm thời sau `LOGIN_MAX_FAILS` lần sai liên tiếp; thông báo lỗi chung không tiết lộ tài khoản có tồn tại hay không.
- Cookie phiên đặt `HttpOnly`, `SameSite=Lax`, thời hạn `SESSION_HOURS`; chỉ điều hướng về đường dẫn nội bộ hợp lệ (chống Open Redirect).
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép dùng lại link đặt lại mật khẩu nhiều lần hoặc không có hạn sử dụng**: Email cũ bị lộ có thể bị dùng lại để chiếm đoạt tài khoản về sau. (Phòng tránh: Đặt thời hạn token ngắn (15-30 phút), vô hiệu ngay sau lần dùng đầu tiên và tăng `SESSION_VERSION`.)
2. **[HIGH] Tạo vòng lặp chuyển hướng vô hạn khi người dùng chưa đăng nhập hoặc bị khóa mở trang chủ**: Trình duyệt báo ERR_TOO_MANY_REDIRECTS và không vào được trang đăng nhập. (Phòng tránh: Whitelist rõ `/login`, `/forgot-password`, `/reset-password`, `/suspended`, `/health`, `/assets` khỏi bộ lọc bắt buộc đăng nhập.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Lưu mật khẩu vào URL query hoặc log debug khi xảy ra lỗi xác thực**: Lộ trực tiếp mật khẩu trong lịch sử trình duyệt và tập tin log máy chủ. (Phòng tránh: Chỉ gửi mật khẩu qua POST body/callback an toàn và tuyệt đối không đưa giá trị mật khẩu vào log.)
2. **[HIGH] Chấp nhận tham số `next=https://evil.example` sau khi đăng nhập thành công**: Lỗ hổng Open Redirect chuyển người dùng sang trang giả mạo. (Phòng tránh: Chỉ chấp nhận đường dẫn tương đối bắt đầu bằng một dấu `/` và không chứa `//` hay scheme.)
