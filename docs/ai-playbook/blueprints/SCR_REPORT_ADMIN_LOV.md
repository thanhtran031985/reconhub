# Quản trị Báo cáo SQL/Mẫu và Thư viện Danh mục Tham số LOV

- Mã: `SCR_REPORT_ADMIN_LOV`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cấu hình báo cáo nâng cao dựa trên SQL/View nguồn, quản lý tham số, cột hiển thị, mẫu xuất Excel có phiên bản và thư viện danh sách giá trị động (Shared LOV) có cơ chế cache TTL.

## 1. Mục tiêu và Phạm vi
Cung cấp bộ công cụ quản trị mạnh mẽ cho báo cáo tùy biến cao và tái sử dụng nguồn danh mục tham số trên nhiều báo cáo.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Report Config + Sub-tabs (Source/Params/Columns/Template) + Shared LOV Library`)
- Khai báo nguồn SQL chỉ đọc (qua SQL guard), tự phát hiện danh sách bind parameter và cột kết quả.
- Cấu hình chi tiết từng tham số (kiểu dữ liệu, bắt buộc, mặc định, nguồn Shared LOV, phụ thuộc phân cấp) và từng cột (nhãn, định dạng, tổng cộng).
- Quản lý mẫu xuất Excel (`RECON_REPORT_TEMPLATE`) với lịch sử phiên bản và ánh xạ vùng điền dữ liệu.
- Thư viện LOV dùng chung (`/report-lovs`): định nghĩa nguồn tĩnh hoặc truy vấn SQL có cache (`RECON_RPT_LOV_CACHE`) và nút làm mới cache.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi truy vấn SQL nguồn và SQL LOV đều đi qua SQL guard chỉ cho phép SELECT và gắn timeout/row limit.
- Thay đổi cấu trúc cột hoặc tham số kiểm tra tương thích với mẫu xuất đang kích hoạt.
- Bảng CSDL chính: `RECON_REPORT, RECON_RPT_PARAM, RECON_RPT_PARAM_LOV, RECON_RPT_COLUMN, RECON_REPORT_TEMPLATE, RECON_RPT_TPL_VER, RECON_RPT_SHARED_LOV, RECON_RPT_LOV_CACHE`.
- Services liên quan: `app.services.data_source, app.services.lookup, app.services.perm, app.services.report, app.services.report_column, app.services.report_param, app.services.report_run, app.services.report_source, app.services.report_template, app.services.shared_lov`.

## 4. Phân quyền và Bảo mật
- Trang `/report-admin` chỉ cấp cho ADMIN; ngăn SQL injection qua kiểm duyệt cú pháp và ép bind parameter 100%.
- Kiểm tra định dạng tệp `.xlsx` an toàn không chứa macro khi tải lên mẫu xuất báo cáo.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `CAND-UI-004, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Quản trị Báo cáo SQL/Mẫu và Thư viện Danh mục Tham số LOV

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Report Config + Sub-tabs (Source/Params/Columns/Template) + Shared LOV Library`

## 1. Mục tiêu nghiệp vụ
Cung cấp bộ công cụ quản trị mạnh mẽ cho báo cáo tùy biến cao và tái sử dụng nguồn danh mục tham số trên nhiều báo cáo.

## 2. Yêu cầu chức năng và luồng tương tác
- Khai báo nguồn SQL chỉ đọc (qua SQL guard), tự phát hiện danh sách bind parameter và cột kết quả.
- Cấu hình chi tiết từng tham số (kiểu dữ liệu, bắt buộc, mặc định, nguồn Shared LOV, phụ thuộc phân cấp) và từng cột (nhãn, định dạng, tổng cộng).
- Quản lý mẫu xuất Excel (`RECON_REPORT_TEMPLATE`) với lịch sử phiên bản và ánh xạ vùng điền dữ liệu.
- Thư viện LOV dùng chung (`/report-lovs`): định nghĩa nguồn tĩnh hoặc truy vấn SQL có cache (`RECON_RPT_LOV_CACHE`) và nút làm mới cache.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi truy vấn SQL nguồn và SQL LOV đều đi qua SQL guard chỉ cho phép SELECT và gắn timeout/row limit.
- Thay đổi cấu trúc cột hoặc tham số kiểm tra tương thích với mẫu xuất đang kích hoạt.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Trang `/report-admin` chỉ cấp cho ADMIN; ngăn SQL injection qua kiểm duyệt cú pháp và ép bind parameter 100%.
- Kiểm tra định dạng tệp `.xlsx` an toàn không chứa macro khi tải lên mẫu xuất báo cáo.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Dữ liệu danh mục LOV bị cũ nhưng không có cơ chế làm mới hoặc hết hạn TTL**: Đơn vị hoặc chi nhánh mới tạo trên Oracle không xuất hiện trong dropdown lọc báo cáo. (Phòng tránh: Cấu hình TTL cache tường minh cho mỗi Shared LOV và cung cấp nút Làm mới cache ngay trên UI.)
2. **[HIGH] Sửa câu SQL đổi tên bí danh cột làm lệch toàn bộ định dạng cột và mẫu Excel**: Báo cáo chạy ra cột trống hoặc lỗi ánh xạ khi xuất file. (Phòng tránh: Chạy đồng bộ cột sau khi sửa SQL và cảnh báo các cột/tham số bị mất tham chiếu trước khi lưu.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Đặt nhiều sub-modal con có ID kết thúc bằng -body trong trang nhiều tab**: Xung đột slot nội bộ Mantine Modal (`CAND-UI-004`). (Phòng tránh: Đặt quy ước ID `<prefix>-modal-wrap` và kiểm chứng bằng AST guard tự động.)
2. **[MEDIUM] Số lượng callback lớn khó bảo trì khi gộp hết logic vào file page**: Dễ phát sinh lỗi vòng lặp hoặc trùng Output. (Phòng tránh: Tách sạch nghiệp vụ sang các service chuyên trách (`report_source`, `report_param`, `report_column`, `report_template`).)
