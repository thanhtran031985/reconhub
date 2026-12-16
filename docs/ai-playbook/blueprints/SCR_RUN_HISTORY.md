# Lịch sử Chạy Đối soát và Quản trị Xóa Dữ liệu Tạm

- Mã: `SCR_RUN_HISTORY`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Tra cứu lịch sử toàn bộ phiên đối soát theo template, người chạy, khoảng ngày và trạng thái; cảnh báo dung lượng dữ liệu tạm và cho phép người dùng chủ động xóa theo lô có xác nhận.

## 1. Mục tiêu và Phạm vi
Cung cấp kho tra cứu lịch sử đối soát minh bạch và cơ chế giải phóng dữ liệu Excel tạm an toàn hoàn toàn do người dùng quyết định.

## 2. Bố cục UX và Tính năng cốt lõi (`Filter Toolbar + Runs Grid + Explicit Temp Data Purge Modal`)
- Lọc lịch sử theo Template, người chạy, trạng thái phiên, trạng thái dữ liệu tạm và khoảng thời gian.
- Hiển thị dung lượng dữ liệu tạm đang chiếm và cảnh báo mềm khi vượt ngưỡng cấu hình.
- Hỗ trợ xóa dữ liệu Excel tạm cho một phiên hoặc nhiều phiên qua Modal nêu rõ phần bị xóa và phần kết quả được giữ lại.
- Yêu cầu gõ chuỗi xác nhận khi xóa hàng loạt và ghi nhận đầy đủ vào RECON_PURGE_LOG và RECON_AUDIT_LOG.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Dữ liệu tạm KHÔNG bao giờ tự động xóa ngầm; chỉ xóa khi có yêu cầu tường minh từ người dùng hoặc lệnh CLI quản trị.
- Xóa theo từng lô nhỏ và giải phóng trang lưu trữ (SQLite incremental_vacuum) sau khi hoàn tất.
- Bảng CSDL chính: `RECON_RUN, RECON_EXCEL_LOAD, RECON_EXCEL_ROW, RECON_FILE, RECON_PURGE_LOG`.
- Services liên quan: `app.services.perm, app.services.run_service, app.services.temp_data, app.services.template, app.services.user`.

## 4. Phân quyền và Bảo mật
- Chỉ ADMIN và vai trò được cấp quyền mới được xóa dữ liệu tạm; kiểm tra quyền tại `temp_data` service.
- Mọi lần xóa phải ghi rõ người xóa, thời điểm, số dòng và dung lượng giải phóng vào Audit Log.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Lịch sử Chạy Đối soát và Quản trị Xóa Dữ liệu Tạm

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Filter Toolbar + Runs Grid + Explicit Temp Data Purge Modal`

## 1. Mục tiêu nghiệp vụ
Cung cấp kho tra cứu lịch sử đối soát minh bạch và cơ chế giải phóng dữ liệu Excel tạm an toàn hoàn toàn do người dùng quyết định.

## 2. Yêu cầu chức năng và luồng tương tác
- Lọc lịch sử theo Template, người chạy, trạng thái phiên, trạng thái dữ liệu tạm và khoảng thời gian.
- Hiển thị dung lượng dữ liệu tạm đang chiếm và cảnh báo mềm khi vượt ngưỡng cấu hình.
- Hỗ trợ xóa dữ liệu Excel tạm cho một phiên hoặc nhiều phiên qua Modal nêu rõ phần bị xóa và phần kết quả được giữ lại.
- Yêu cầu gõ chuỗi xác nhận khi xóa hàng loạt và ghi nhận đầy đủ vào RECON_PURGE_LOG và RECON_AUDIT_LOG.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Dữ liệu tạm KHÔNG bao giờ tự động xóa ngầm; chỉ xóa khi có yêu cầu tường minh từ người dùng hoặc lệnh CLI quản trị.
- Xóa theo từng lô nhỏ và giải phóng trang lưu trữ (SQLite incremental_vacuum) sau khi hoàn tất.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ ADMIN và vai trò được cấp quyền mới được xóa dữ liệu tạm; kiểm tra quyền tại `temp_data` service.
- Mọi lần xóa phải ghi rõ người xóa, thời điểm, số dòng và dung lượng giải phóng vào Audit Log.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tự động lập lịch xóa ngầm file Excel gốc sau N ngày**: Vi phạm quy tắc nghiệp vụ cốt lõi: kế toán có thể cần đối chiếu chứng từ gốc sau kỳ quyết toán. (Phòng tránh: Chỉ hiển thị cảnh báo ngưỡng dung lượng và giữ quyền quyết định xóa hoàn toàn cho người dùng.)
2. **[HIGH] Xóa nhầm cả bảng kết quả đối soát khi xóa dữ liệu tạm**: Làm mất lịch sử kết quả đối soát cần lưu giữ lâu dài. (Phòng tránh: Chỉ xóa RECON_EXCEL_ROW, file upload tạm và cache; giữ nguyên RECON_RUN, RECON_RUN_SUMMARY và RECON_RESULT_ROW.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Xóa hàng trăm nghìn dòng RECON_EXCEL_ROW trong một câu DELETE duy nhất**: Khóa file SQLite trong thời gian dài hoặc làm đầy undo segment trên Oracle. (Phòng tránh: Xóa theo từng lô giới hạn kích thước, giải phóng dần và hiển thị chỉ báo tiến trình (`UI-013`).)
2. **[MEDIUM] Truy vấn N+1 lấy tên Template và người chạy cho từng dòng lịch sử**: Làm chậm tải trang lịch sử khi có hàng nghìn phiên chạy. (Phòng tránh: JOIN trực tiếp hoặc gom batch lookup một lần trong repo.)
