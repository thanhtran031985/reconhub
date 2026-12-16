# Quản lý và Biên tập Bộ Đối soát Nhiều Template (Batch Definition)

- Mã: `SCR_BATCH_DEFINITIONS`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Gom nhiều Template đối soát thành một Bộ đối soát định kỳ (theo kỳ kế toán/chi nhánh) với quy tắc khớp tệp tự động theo tên/sheet, thứ tự thực thi và quản lý trạng thái DRAFT/ACTIVE/ARCHIVED.

## 1. Mục tiêu và Phạm vi
Cho phép thiết kế các gói đối soát tổng hợp nhiều bảng biểu để Operator chạy đồng loạt thay vì chạy lẻ từng Template.

## 2. Bố cục UX và Tính năng cốt lõi (`Catalog Grid + Detail Editor with Ordered Items & Rule Mapping`)
- Danh sách Bộ đối soát kèm bộ lọc trạng thái, số lượng mục con và lịch sử sử dụng.
- Màn biên tập chi tiết thêm/xóa/sắp xếp các Template thành phần, khai báo quy tắc tự nhận diện file Excel cho từng mục.
- Chuyển trạng thái DRAFT -> ACTIVE -> ARCHIVED có xác nhận qua Modal và khóa sửa trực tiếp khi đang ACTIVE.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mỗi mục con trong bộ liên kết tới Template ACTIVE và lưu thứ tự chạy tường minh.
- Khóa lạc quan ROW_VERSION chống ghi đè khi hai người cùng sửa một Bộ đối soát.
- Bảng CSDL chính: `RECON_BATCH_DEF, RECON_BATCH_DEF_ITEM, RECON_TEMPLATE`.
- Services liên quan: `app.services.batch_def, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Chỉ ADMIN và TEMPLATE_OWNER được tạo, sửa, kích hoạt hoặc lưu trữ Bộ đối soát.
- Ghi Audit Log cho mọi thao tác thay đổi cấu trúc mục con và trạng thái.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, VIEWER`.
- Bài học liên kết: `CAND-UI-005, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Quản lý và Biên tập Bộ Đối soát Nhiều Template (Batch Definition)

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Catalog Grid + Detail Editor with Ordered Items & Rule Mapping`

## 1. Mục tiêu nghiệp vụ
Cho phép thiết kế các gói đối soát tổng hợp nhiều bảng biểu để Operator chạy đồng loạt thay vì chạy lẻ từng Template.

## 2. Yêu cầu chức năng và luồng tương tác
- Danh sách Bộ đối soát kèm bộ lọc trạng thái, số lượng mục con và lịch sử sử dụng.
- Màn biên tập chi tiết thêm/xóa/sắp xếp các Template thành phần, khai báo quy tắc tự nhận diện file Excel cho từng mục.
- Chuyển trạng thái DRAFT -> ACTIVE -> ARCHIVED có xác nhận qua Modal và khóa sửa trực tiếp khi đang ACTIVE.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mỗi mục con trong bộ liên kết tới Template ACTIVE và lưu thứ tự chạy tường minh.
- Khóa lạc quan ROW_VERSION chống ghi đè khi hai người cùng sửa một Bộ đối soát.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ ADMIN và TEMPLATE_OWNER được tạo, sửa, kích hoạt hoặc lưu trữ Bộ đối soát.
- Ghi Audit Log cho mọi thao tác thay đổi cấu trúc mục con và trạng thái.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép kích hoạt Bộ đối soát rỗng hoặc chứa Template đã ARCHIVED**: Operator chọn chạy bộ sẽ bị lỗi hàng loạt ngay khi khởi tạo. (Phòng tránh: Validate tại Service trước khi kích hoạt: tối thiểu 1 mục con và mọi Template đều đang ACTIVE.)
2. **[MEDIUM] Hai mục con có quy tắc khớp tên tệp trùng nhau gây gán nhầm file Excel**: Một file được gán cho sai Template dẫn đến kết quả đối soát sai hoàn toàn. (Phòng tránh: Cảnh báo ngay khi phát hiện mẫu nhận diện tệp trùng hoặc mơ hồ giữa các mục con.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Gắn chung nút Archive trong Modal cố định với nút Activate chỉ render khi DRAFT**: Gây ReferenceError khiến nút Lưu trữ bộ đang ACTIVE không thể bấm được (`CAND-UI-005`). (Phòng tránh: Luôn mount đủ các nút hành động trong layout (chỉ ẩn bằng style/disabled) hoặc tách callback độc lập.)
2. **[MEDIUM] Không lưu thay đổi thứ tự mục con xuống DB khi bấm Lưu**: Trạng thái UI thay đổi nhưng tải lại trang quay về thứ tự cũ (`UI-011`). (Phòng tránh: Đồng bộ đầy đủ danh sách mục con trong một transaction nguyên tử khi lưu.)
