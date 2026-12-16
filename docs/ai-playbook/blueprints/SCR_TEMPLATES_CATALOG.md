# Quản lý Danh mục Template Đối soát và Sơ đồ Diễn giải

- Mã: `SCR_TEMPLATES_CATALOG`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Danh mục Template đối soát theo phiên bản (DRAFT/ACTIVE/ARCHIVED), hỗ trợ nhân bản, xuất nhập JSON an toàn giữa các môi trường và xem sơ đồ luồng ánh xạ Excel-DB.

## 1. Mục tiêu và Phạm vi
Quản trị tập trung vòng đời cấu hình đối soát có versioning và cho phép đối chiếu nhanh luồng ánh xạ qua sơ đồ.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Catalog + Export/Import JSON + Visual Flow Diagram`)
- Lọc danh sách template theo trạng thái, nguồn dữ liệu và tìm kiếm nhanh theo mã/tên.
- Panel chi tiết hiển thị phiên bản hiện hành, danh sách profile đối soát, lịch sử phiên bản và nút chuyển trạng thái.
- Xuất/Nhập cấu hình template dưới dạng JSON chuẩn hóa (có kiểm tra schema và không mang theo thông tin bí mật Data Source).
- Màn sơ đồ diễn giải trực quan hóa nguồn Excel, phép chuẩn hóa, khóa ghép, nguồn DB và các Measure so sánh.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mỗi lần sửa template đã từng chạy phải tạo phiên bản mới, không ghi đè phiên bản gắn với Run DONE.
- Nhập JSON template ánh xạ Data Source theo mã logic thay vì ID số nguyên cục bộ.
- Bảng CSDL chính: `RECON_TEMPLATE, RECON_TEMPLATE_VERSION, RECON_DATA_SOURCE`.
- Services liên quan: `app.services.diagram, app.services.perm, app.services.template, app.services.template_export_import`.

## 4. Phân quyền và Bảo mật
- VIEWER chỉ được xem danh mục và sơ đồ; chỉ ADMIN và TEMPLATE_OWNER mới được tạo, kích hoạt, lưu trữ hoặc nhập JSON.
- Ghi RECON_AUDIT_LOG cho mọi thay đổi trạng thái và nhập cấu hình.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Quản lý Danh mục Template Đối soát và Sơ đồ Diễn giải

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Catalog + Export/Import JSON + Visual Flow Diagram`

## 1. Mục tiêu nghiệp vụ
Quản trị tập trung vòng đời cấu hình đối soát có versioning và cho phép đối chiếu nhanh luồng ánh xạ qua sơ đồ.

## 2. Yêu cầu chức năng và luồng tương tác
- Lọc danh sách template theo trạng thái, nguồn dữ liệu và tìm kiếm nhanh theo mã/tên.
- Panel chi tiết hiển thị phiên bản hiện hành, danh sách profile đối soát, lịch sử phiên bản và nút chuyển trạng thái.
- Xuất/Nhập cấu hình template dưới dạng JSON chuẩn hóa (có kiểm tra schema và không mang theo thông tin bí mật Data Source).
- Màn sơ đồ diễn giải trực quan hóa nguồn Excel, phép chuẩn hóa, khóa ghép, nguồn DB và các Measure so sánh.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mỗi lần sửa template đã từng chạy phải tạo phiên bản mới, không ghi đè phiên bản gắn với Run DONE.
- Nhập JSON template ánh xạ Data Source theo mã logic thay vì ID số nguyên cục bộ.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- VIEWER chỉ được xem danh mục và sơ đồ; chỉ ADMIN và TEMPLATE_OWNER mới được tạo, kích hoạt, lưu trữ hoặc nhập JSON.
- Ghi RECON_AUDIT_LOG cho mọi thay đổi trạng thái và nhập cấu hình.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép sửa đè cấu hình template đang ACTIVE hoặc đã có phiên chạy DONE**: Làm sai lệch khả năng tái kiểm toán của các phiên đối soát lịch sử. (Phòng tránh: Khóa chỉnh sửa trực tiếp bản đang bật (`SEC-001`); bắt buộc tạo bản nháp phiên bản kế tiếp.)
2. **[HIGH] Export template mang theo mật khẩu hoặc chuỗi kết nối thật của Data Source**: Rò rỉ thông tin đăng nhập CSDL khi chia sẻ file JSON giữa UAT và PROD. (Phòng tránh: Chỉ xuất mã tham chiếu Data Source và kiểm tra tồn tại khi nhập sang môi trường mới.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Vẽ sơ đồ bằng chuỗi HTML nối tay gây rủi ro XSS khi tên cột chứa ký tự đặc biệt**: Tên cột Excel hoặc mô tả người dùng nhập có thể chứa thẻ HTML hoặc cú pháp phá vỡ sơ đồ. (Phòng tránh: Escape toàn bộ nhãn node sơ đồ và dựng bằng cú pháp an toàn từ bộ sinh thuần ở tầng Engine.)
2. **[MEDIUM] Tải toàn bộ lịch sử JSON phiên bản cho mọi dòng trong danh sách Master**: Làm nặng payload danh sách template khi có nhiều phiên bản. (Phòng tránh: Danh sách Master chỉ tải metadata tóm tắt; nạp JSON chi tiết khi chọn 1 template.)
