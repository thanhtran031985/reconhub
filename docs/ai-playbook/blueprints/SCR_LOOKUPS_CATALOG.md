# Danh mục Hệ thống Hai Cấp (Shared Lookups Type và Code)

- Mã: `SCR_LOOKUPS_CATALOG`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Quản trị tập trung toàn bộ danh mục dùng chung hai cấp (Nhóm danh mục và Mã giá trị) phục vụ lý do chênh lệch, đơn vị, phân loại chứng từ và trường chọn động không hardcode.

## 1. Mục tiêu và Phạm vi
Loại bỏ hoàn toàn danh mục mã cứng trong code, cho phép quản trị viên bổ sung và ngưng sử dụng giá trị danh mục an toàn.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail 2-Level Catalog (Lookup Types Left | Lookup Codes Right)`)
- Cột trái quản lý Nhóm danh mục (`RECON_LOOKUP_TYPE`), phân biệt rõ nhóm hệ thống (không được xóa mã) và nhóm tùy biến.
- Cột phải quản lý các Mã giá trị (`RECON_LOOKUP_CODE`) kèm nhãn hiển thị, thứ tự sắp xếp, màu ngữ nghĩa và cờ hiệu lực.
- Hỗ trợ lọc nhanh, vô hiệu hóa mềm (Soft Deactivate) thay vì xóa vật lý để bảo toàn dữ liệu lịch sử.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Khóa duy nhất theo `(TYPE_CODE, CODE)`, mã chuẩn hóa chữ HOA không dấu và không chứa khoảng trắng.
- Các màn hình khác đọc danh mục qua `lookup` service (chỉ lấy mã đang hiệu lực khi tạo mới, vẫn hiển thị nhãn mã cũ khi xem lịch sử).
- Bảng CSDL chính: `RECON_LOOKUP_TYPE, RECON_LOOKUP_CODE`.
- Services liên quan: `app.services.lookup, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Chỉ ADMIN được thêm/sửa/vô hiệu hóa danh mục; mọi thao tác ghi `RECON_AUDIT_LOG`.
- Chặn xóa vật lý hoặc đổi mã của các nhóm danh mục lõi được đánh dấu `IS_SYSTEM = Y`.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Danh mục Hệ thống Hai Cấp (Shared Lookups Type và Code)

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail 2-Level Catalog (Lookup Types Left | Lookup Codes Right)`

## 1. Mục tiêu nghiệp vụ
Loại bỏ hoàn toàn danh mục mã cứng trong code, cho phép quản trị viên bổ sung và ngưng sử dụng giá trị danh mục an toàn.

## 2. Yêu cầu chức năng và luồng tương tác
- Cột trái quản lý Nhóm danh mục (`RECON_LOOKUP_TYPE`), phân biệt rõ nhóm hệ thống (không được xóa mã) và nhóm tùy biến.
- Cột phải quản lý các Mã giá trị (`RECON_LOOKUP_CODE`) kèm nhãn hiển thị, thứ tự sắp xếp, màu ngữ nghĩa và cờ hiệu lực.
- Hỗ trợ lọc nhanh, vô hiệu hóa mềm (Soft Deactivate) thay vì xóa vật lý để bảo toàn dữ liệu lịch sử.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Khóa duy nhất theo `(TYPE_CODE, CODE)`, mã chuẩn hóa chữ HOA không dấu và không chứa khoảng trắng.
- Các màn hình khác đọc danh mục qua `lookup` service (chỉ lấy mã đang hiệu lực khi tạo mới, vẫn hiển thị nhãn mã cũ khi xem lịch sử).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ ADMIN được thêm/sửa/vô hiệu hóa danh mục; mọi thao tác ghi `RECON_AUDIT_LOG`.
- Chặn xóa vật lý hoặc đổi mã của các nhóm danh mục lõi được đánh dấu `IS_SYSTEM = Y`.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Xóa cứng mã danh mục đã được gắn vào Issue hoặc chứng từ cũ**: Làm mất nhãn hiển thị trên các báo cáo và hồ sơ lịch sử. (Phòng tránh: Chỉ cho phép chuyển trạng thái Ngưng hiệu lực và vẫn giữ bản ghi tra cứu nhãn cho dữ liệu cũ.)
2. **[MEDIUM] Cho phép nhập trùng thứ tự hoặc để trống nhãn tiếng Việt**: Dropdown hiển thị mã thô khó hiểu và nhảy thứ tự ngẫu nhiên. (Phòng tránh: Validate bắt buộc mã hợp lệ, nhãn không rỗng và sắp xếp ổn định theo `(SORT_ORDER, CODE)`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Gọi truy vấn DB lặp lại cho mỗi dòng bảng để dịch mã Lookup sang nhãn**: Tạo N+1 query trên các màn danh sách. (Phòng tránh: Tải bản đồ `code -> label` theo `type_code` một lần cho mỗi request.)
2. **[MEDIUM] Khóa sai trạng thái chọn nhóm khi lọc danh sách bên trái**: Panel bên phải vẫn hiện mã con của nhóm cũ không khớp dòng đang chọn. (Phòng tránh: Đồng bộ lại `selected_type` hoặc đưa panel phải về trạng thái trống hợp lệ khi danh sách trái thay đổi.)
