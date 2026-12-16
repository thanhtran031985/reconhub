# Quản trị Người dùng, Vai trò RBAC, Menu động, Multi-SSO và Tài khoản

- Mã: `SCR_USERS_ROLES_MENUS_SSO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cụm quản trị định danh và phân quyền toàn hệ thống: quản lý tài khoản, ma trận Vai trò-Menu động, cấu hình cây Menu, tích hợp Multi-SSO (OIDC/SAML/OAuth2) và trang hồ sơ cá nhân/đổi mật khẩu.

## 1. Mục tiêu và Phạm vi
Đảm bảo quản trị truy cập chặt chẽ theo nguyên tắc đặc quyền tối thiểu, hỗ trợ cả đăng nhập nội bộ lẫn SSO doanh nghiệp.

## 2. Bố cục UX và Tính năng cốt lõi (`Admin Suite (Master-Detail Users | Role-Menu Matrix | Menu Hierarchy | SSO Flow & Profile)`)
- Quản trị Người dùng (`/users`): tạo, gán vai trò, khóa/mở khóa, đặt lại mật khẩu tạm và xuất danh sách người dùng.
- Quản trị Vai trò (`/roles`): ma trận bật/tắt quyền menu theo vai trò, khóa không cho sửa/xóa vai trò hệ thống `ADMIN`.
- Quản trị Menu (`/menus`): đồng bộ từ code (`app/ui/menus.py`), đổi nhãn/thứ tự, ẩn tạm các menu có `hideable=Y`.
- Kiến trúc Multi-SSO (`/sso-flow`): cấu hình nhiều nhà cung cấp SSO, liên kết danh tính (`RECON_USER_IDENTITY`) và theo dõi luồng xác thực.
- Tài khoản cá nhân (`/account`): đổi mật khẩu hiện tại, cấu hình nhận cảnh báo cá nhân (Telegram) và xem phiên đăng nhập.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi thao tác khóa tài khoản, đổi mật khẩu hoặc thu hồi vai trò đều tăng `SESSION_VERSION` để vô hiệu ngay lập tức các phiên cũ.
- Danh sách menu cốt lõi đồng bộ một chiều từ code vào DB qua `menu_sync` để không bao giờ mất menu quản trị.
- Bảng CSDL chính: `RECON_USER, RECON_USER_ROLE, RECON_ROLE, RECON_ROLE_MENU, RECON_MENU, RECON_MENU_GROUP, RECON_SSO_PROVIDER, RECON_USER_IDENTITY, RECON_LOGIN_LOG`.
- Services liên quan: `app.services.menu_admin, app.services.menu_sync, app.services.perm, app.services.role, app.services.run_service, app.services.sso_provider, app.services.telegram_notify, app.services.user, app.services.user_export`.

## 4. Phân quyền và Bảo mật
- Chặn Admin tự khóa hoặc tự gỡ vai trò ADMIN của tài khoản quản trị cuối cùng đang hoạt động.
- Băm mật khẩu bằng `argon2id`, mã hóa `client_secret` SSO bằng Fernet và ghi Audit Log cho mọi thay đổi quyền.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Quản trị Người dùng, Vai trò RBAC, Menu động, Multi-SSO và Tài khoản

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Admin Suite (Master-Detail Users | Role-Menu Matrix | Menu Hierarchy | SSO Flow & Profile)`

## 1. Mục tiêu nghiệp vụ
Đảm bảo quản trị truy cập chặt chẽ theo nguyên tắc đặc quyền tối thiểu, hỗ trợ cả đăng nhập nội bộ lẫn SSO doanh nghiệp.

## 2. Yêu cầu chức năng và luồng tương tác
- Quản trị Người dùng (`/users`): tạo, gán vai trò, khóa/mở khóa, đặt lại mật khẩu tạm và xuất danh sách người dùng.
- Quản trị Vai trò (`/roles`): ma trận bật/tắt quyền menu theo vai trò, khóa không cho sửa/xóa vai trò hệ thống `ADMIN`.
- Quản trị Menu (`/menus`): đồng bộ từ code (`app/ui/menus.py`), đổi nhãn/thứ tự, ẩn tạm các menu có `hideable=Y`.
- Kiến trúc Multi-SSO (`/sso-flow`): cấu hình nhiều nhà cung cấp SSO, liên kết danh tính (`RECON_USER_IDENTITY`) và theo dõi luồng xác thực.
- Tài khoản cá nhân (`/account`): đổi mật khẩu hiện tại, cấu hình nhận cảnh báo cá nhân (Telegram) và xem phiên đăng nhập.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi thao tác khóa tài khoản, đổi mật khẩu hoặc thu hồi vai trò đều tăng `SESSION_VERSION` để vô hiệu ngay lập tức các phiên cũ.
- Danh sách menu cốt lõi đồng bộ một chiều từ code vào DB qua `menu_sync` để không bao giờ mất menu quản trị.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chặn Admin tự khóa hoặc tự gỡ vai trò ADMIN của tài khoản quản trị cuối cùng đang hoạt động.
- Băm mật khẩu bằng `argon2id`, mã hóa `client_secret` SSO bằng Fernet và ghi Audit Log cho mọi thay đổi quyền.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép xóa hoặc khóa tài khoản ADMIN duy nhất còn hoạt động**: Hệ thống bị khóa chết quyền quản trị (admin lockout). (Phòng tránh: Kiểm tra ở Service luôn còn tối thiểu 1 tài khoản ADMIN đang kích hoạt trước khi cho khóa hoặc gỡ vai trò.)
2. **[HIGH] Đổi mật khẩu hoặc khóa tài khoản nhưng phiên trình duyệt cũ vẫn dùng tiếp được**: Tài khoản đã bị thu hồi quyền vẫn thực hiện được thao tác đến khi cookie hết hạn. (Phòng tránh: Tăng `SESSION_VERSION` trong DB và đối chiếu `SESSION_VERSION` ở mỗi request trên Flask `before_request`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Che giấu menu ở sidebar nhưng quên kiểm tra `effective_menus` ở trang đích và Service**: Người dùng gõ trực tiếp URL hoặc gọi callback Dash vẫn truy cập được màn quản trị. (Phòng tránh: Kiểm tra quyền menu ở cả đầu hàm layout trang lẫn trong mọi hàm Service.)
2. **[MEDIUM] Lệch hàng dọc giữa Switch kích hoạt và ô nhập liệu trong form cấu hình SSO/User**: Làm giao diện form bị xộc xệch (`UI-008`). (Phòng tránh: Áp dụng lớp canh giữa hàng dọc chuẩn cho Switch và Checkbox đứng cùng hàng với TextInput/Select.)
