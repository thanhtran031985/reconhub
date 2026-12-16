# Trình Wizard 5 bước Đăng ký và Cấu hình Template Đối soát

- Mã: `SCR_TEMPLATE_WIZARD`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Trình hướng dẫn 5 bước cấu hình đầu vào Excel, nguồn bảng/view hoặc SQL nâng cao, ánh xạ trường logic, định nghĩa Profile Group-by/Measure/Sai số và chạy thử Dry-run.

## 1. Mục tiêu và Phạm vi
Giúp Template Owner khai báo chính xác cấu hình đối soát phức tạp theo từng bước có kiểm tra hợp lệ ngay tại chỗ.

## 2. Bố cục UX và Tính năng cốt lõi (`5-Step Horizontal Stepper + Fixed Footer + Dry-Run Preview`)
- Bước 1: Thông tin chung, tải file Excel mẫu để tự phát hiện danh sách sheet và cột.
- Bước 2: Chọn Data Source, bảng/view nguồn (quét cột tự động) và cột lọc Từ ngày, Đến ngày, Đơn vị hoặc chế độ SQL nâng cao qua SQL guard.
- Bước 3: Ánh xạ cột Excel và cột DB về trường logic kèm kiểu dữ liệu chuẩn hóa (String, Decimal, DateTime).
- Bước 4: Cấu hình Profile gồm khóa Group by, Measure SUM/COUNT, quy tắc làm tròn và ngưỡng sai số tuyệt đối/tương đối.
- Bước 5: Xem sơ đồ tóm tắt, chạy thử Dry-run trên dữ liệu mẫu và lưu nháp hoặc kích hoạt.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Giữ toàn bộ cấu hình nháp trong trạng thái có cấu trúc Pydantic TemplateConfig, kiểm tra từng bước trước khi cho chuyển bước.
- Hỗ trợ mở ở chế độ tạo mới và chế độ chỉnh sửa phiên bản nháp từ cùng một màn hình.
- Bảng CSDL chính: `RECON_TEMPLATE, RECON_TEMPLATE_VERSION, RECON_DATA_SOURCE`.
- Services liên quan: `app.services.data_source, app.services.diagram, app.services.file_service, app.services.perm, app.services.run_service, app.services.template`.

## 4. Phân quyền và Bảo mật
- Mọi câu SQL tự viết ở chế độ nâng cao phải đi qua SQL guard chỉ cho phép SELECT và kiểm tra bind parameter.
- Tên bảng và cột sinh SQL tự động phải đối chiếu whitelist từ catalog DB và được quote.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Trình Wizard 5 bước Đăng ký và Cấu hình Template Đối soát

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `5-Step Horizontal Stepper + Fixed Footer + Dry-Run Preview`

## 1. Mục tiêu nghiệp vụ
Giúp Template Owner khai báo chính xác cấu hình đối soát phức tạp theo từng bước có kiểm tra hợp lệ ngay tại chỗ.

## 2. Yêu cầu chức năng và luồng tương tác
- Bước 1: Thông tin chung, tải file Excel mẫu để tự phát hiện danh sách sheet và cột.
- Bước 2: Chọn Data Source, bảng/view nguồn (quét cột tự động) và cột lọc Từ ngày, Đến ngày, Đơn vị hoặc chế độ SQL nâng cao qua SQL guard.
- Bước 3: Ánh xạ cột Excel và cột DB về trường logic kèm kiểu dữ liệu chuẩn hóa (String, Decimal, DateTime).
- Bước 4: Cấu hình Profile gồm khóa Group by, Measure SUM/COUNT, quy tắc làm tròn và ngưỡng sai số tuyệt đối/tương đối.
- Bước 5: Xem sơ đồ tóm tắt, chạy thử Dry-run trên dữ liệu mẫu và lưu nháp hoặc kích hoạt.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Giữ toàn bộ cấu hình nháp trong trạng thái có cấu trúc Pydantic TemplateConfig, kiểm tra từng bước trước khi cho chuyển bước.
- Hỗ trợ mở ở chế độ tạo mới và chế độ chỉnh sửa phiên bản nháp từ cùng một màn hình.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Mọi câu SQL tự viết ở chế độ nâng cao phải đi qua SQL guard chỉ cho phép SELECT và kiểm tra bind parameter.
- Tên bảng và cột sinh SQL tự động phải đối chiếu whitelist từ catalog DB và được quote.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép lưu Profile có trường Group by chưa được ánh xạ đủ ở cả Excel và DB**: Khi chạy đối soát sẽ sinh khóa rỗng hoặc sai lệch toàn bộ dòng dữ liệu. (Phòng tránh: Validate chéo bắt buộc mọi khóa Group by và Measure đều có nguồn ánh xạ hợp lệ ở cả 2 phía.)
2. **[HIGH] Quên cấu hình quy tắc làm tròn Decimal trước khi so ngưỡng sai số**: Số lẻ thập phân 4 chữ số của Oracle lệch với số đã làm tròn 2 chữ số trên Excel gây báo lệch giả. (Phòng tránh: Ép chọn quy tắc làm tròn ROUND_HALF_UP theo từng Measure và thử ngay ở bước Dry-run.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Trộn callback đóng/mở modal với các nút chỉ hiển thị ở từng bước Stepper**: Phát sinh ReferenceError khi bước hiện tại chưa render nút của bước khác (`CAND-UI-005`). (Phòng tránh: Tách riêng callback theo bước hoặc dùng pattern-matching ID (ALL) an toàn.)
2. **[MEDIUM] Mất dữ liệu đang nhập ở bước 3 khi bấm Quay lại bước 2**: Do mỗi bước chỉ đọc DOM mà không đồng bộ vào Store trung tâm khi chuyển bước. (Phòng tránh: Đồng bộ trạng thái nháp vào Store duy nhất sau mỗi thao tác sửa cấu trúc con (`UI-011`).)
