# Quản trị Nguồn Dữ liệu Oracle, Kiểm tra Kết nối và Chuyển Metadata

- Mã: `SCR_DATA_SOURCES_MIGRATION`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Khai báo và kiểm thử kết nối Oracle chế độ Thin (chỉ đọc) với mật khẩu mã hóa Fernet, kèm quy trình kiểm tra điều kiện và chuyển đổi RECON_APP từ SQLite sang Oracle an toàn.

## 1. Mục tiêu và Phạm vi
Quản lý tập trung mọi kết nối nguồn đối soát an toàn bí mật và hỗ trợ chuyển dịch hạ tầng CSDL nội bộ có kiểm chứng.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Data Sources + Connection Test + Metadata Migration Console`)
- CRUD Data Source Oracle (Host, Port, Service Name, Username chỉ đọc, timeout, giới hạn dòng) với mật khẩu mã hóa Fernet.
- Nút Kiểm tra kết nối trực tiếp (có timeout ngắn, không treo UI) trả về phiên bản DB và độ trễ.
- Cảnh báo và chặn xóa Data Source đang được Template hoặc Báo cáo sử dụng.
- Tab Chuyển đổi Metadata (SQLite -> Oracle): chạy checklist điều kiện tiên quyết, sao lưu SQLite an toàn (`VACUUM INTO`), di chuyển và đối chiếu số dòng từng bảng.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mật khẩu được mã hóa ngay trước khi lưu và chỉ gửi cờ `has_password` ra giao diện; bỏ trống khi sửa nghĩa là giữ nguyên mật khẩu cũ.
- Mọi thao tác chuyển metadata lưu nhật ký chi tiết vào `RECON_METADATA_MIGRATION`.
- Bảng CSDL chính: `RECON_DATA_SOURCE, RECON_METADATA_MIGRATION, RECON_AUDIT_LOG`.
- Services liên quan: `app.services.data_source, app.services.metadata_migration, app.services.migration_checklist, app.services.oracle_admin, app.services.perm, app.services.temp_data`.

## 4. Phân quyền và Bảo mật
- Chỉ ADMIN có quyền truy cập; cấm hoàn toàn lộ mật khẩu trong HTML, `dcc.Store`, log và Audit.
- Tài khoản nguồn đối soát chỉ cần quyền SELECT; không bao giờ tạo/xóa đối tượng trên schema Oracle nguồn.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `CAND-UI-005, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Quản trị Nguồn Dữ liệu Oracle, Kiểm tra Kết nối và Chuyển Metadata

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Data Sources + Connection Test + Metadata Migration Console`

## 1. Mục tiêu nghiệp vụ
Quản lý tập trung mọi kết nối nguồn đối soát an toàn bí mật và hỗ trợ chuyển dịch hạ tầng CSDL nội bộ có kiểm chứng.

## 2. Yêu cầu chức năng và luồng tương tác
- CRUD Data Source Oracle (Host, Port, Service Name, Username chỉ đọc, timeout, giới hạn dòng) với mật khẩu mã hóa Fernet.
- Nút Kiểm tra kết nối trực tiếp (có timeout ngắn, không treo UI) trả về phiên bản DB và độ trễ.
- Cảnh báo và chặn xóa Data Source đang được Template hoặc Báo cáo sử dụng.
- Tab Chuyển đổi Metadata (SQLite -> Oracle): chạy checklist điều kiện tiên quyết, sao lưu SQLite an toàn (`VACUUM INTO`), di chuyển và đối chiếu số dòng từng bảng.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mật khẩu được mã hóa ngay trước khi lưu và chỉ gửi cờ `has_password` ra giao diện; bỏ trống khi sửa nghĩa là giữ nguyên mật khẩu cũ.
- Mọi thao tác chuyển metadata lưu nhật ký chi tiết vào `RECON_METADATA_MIGRATION`.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ ADMIN có quyền truy cập; cấm hoàn toàn lộ mật khẩu trong HTML, `dcc.Store`, log và Audit.
- Tài khoản nguồn đối soát chỉ cần quyền SELECT; không bao giờ tạo/xóa đối tượng trên schema Oracle nguồn.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Xóa nhầm mật khẩu cũ khi người dùng chỉ sửa timeout hoặc mô tả Data Source**: Làm gãy toàn bộ các phiên đối soát và báo cáo đang dùng nguồn đó. (Phòng tránh: Quy ước rõ: ô mật khẩu trống khi cập nhật nghĩa là giữ nguyên chuỗi mã hóa cũ trong DB.)
2. **[HIGH] Chuyển metadata sang Oracle khi chưa sao lưu SQLite và chưa đối chiếu số lượng bản ghi**: Có nguy cơ mất cấu hình hoặc sai lệch dữ liệu giữa hai môi trường. (Phòng tránh: Bắt buộc chạy checklist điều kiện, sao lưu bằng `VACUUM INTO` và xác nhận số dòng khớp 100% sau migrate.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Kiểm tra kết nối Oracle qua VPN không đặt timeout kết nối**: Khi VPN rớt, request treo hàng phút làm nghẽn tiến trình web. (Phòng tránh: Đặt `tcp_connect_timeout` và `call_timeout` tường minh cho mọi thao tác test kết nối.)
2. **[HIGH] Gộp callback mở/đóng modal xác nhận xóa với nút nằm trong tab phụ**: Phát sinh lỗi thiếu Input khi chuyển tab (`CAND-UI-005`). (Phòng tránh: Tách callback Modal độc lập với các tab con của màn hình.)
