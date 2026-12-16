# Quy tắc Bảo mật Cốt lõi cho Ứng dụng Doanh nghiệp Nội bộ

- Mã: `RULE_SECURITY_BASELINE`
- Danh mục: `AGENT_RULE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Chuẩn an toàn bắt buộc: mật khẩu argon2id, chống brute-force, phiên HttpOnly + SESSION_VERSION, mã hóa Fernet cho secret kết nối, kiểm soát upload 50MB + magic bytes và 0 secret trong log/UI.

## Danh mục kiểm soát bảo mật bắt buộc
- **Xác thực**: Băm mật khẩu bằng `argon2id`, khóa tài khoản sau `LOGIN_MAX_FAILS` lần sai, thông báo lỗi đăng nhập chung không lộ tài khoản tồn tại, tăng `SESSION_VERSION` khi đổi mật khẩu hoặc khóa.
- **Phân quyền**: Mọi hành động ghi kiểm tra quyền ở Service (`require_role` / `require_menu`), không tin cờ trạng thái từ client.
- **Bí mật kết nối**: Mã hóa bằng khóa đối xứng (Fernet), tuyệt đối không trả secret về UI, Store, log hay Audit.
- **Upload tệp**: Giới hạn dung lượng tối đa 50MB, kiểm phần mở rộng kết hợp magic bytes, chống zip bomb và macro.
- **SQL nguồn**: Dùng tài khoản chỉ đọc, whitelist định danh cột/bảng, 100% giá trị qua bind param, timeout và giới hạn dòng.
- **Cấm đọc trực tiếp file `.env`** trong mã ứng dụng; chỉ nạp qua tầng cấu hình tập trung.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Lộ thông tin tồn tại tài khoản qua thông báo lỗi đăng nhập**: Kẻ tấn công dò danh sách username hợp lệ dựa trên thông báo Sai mật khẩu khác với Không tìm thấy tài khoản. (Phòng tránh: Trả duy nhất một thông điệp chung Tên đăng nhập hoặc mật khẩu không đúng.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Lưu mật khẩu Data Source hoặc token vào dcc.Store / localStorage**: Bị lộ hoàn toàn qua DevTools trình duyệt hoặc lỗi XSS. (Phòng tránh: Chỉ truyền trạng thái has_password dạng boolean ra client; giữ secret hoàn toàn ở server.)
