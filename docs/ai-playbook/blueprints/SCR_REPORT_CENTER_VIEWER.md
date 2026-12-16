# Trung tâm Báo cáo, Trình Xem Tham số động và Lịch sử Xuất file

- Mã: `SCR_REPORT_CENTER_VIEWER`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cổng khai thác báo cáo cho người dùng cuối: tìm kiếm, đánh dấu yêu thích, nhập tham số động theo preset, xem bảng/biểu đồ, ẩn hiện cột linh hoạt và tải file Excel/CSV xuất bất đồng bộ.

## 1. Mục tiêu và Phạm vi
Cung cấp trải nghiệm tra cứu và xuất báo cáo nhanh, nhất quán tham số và không làm nghẽn hệ thống khi xuất dữ liệu lớn.

## 2. Bố cục UX và Tính năng cốt lõi (`Report Catalog + Dynamic Filter Bar & Result Grid + Async Export History`)
- Trung tâm báo cáo liệt kê báo cáo đã xuất bản, nhóm theo danh mục và ghim báo cáo yêu thích (`RECON_RPT_FAVORITE`).
- Trình xem báo cáo dựng thanh bộ lọc gọn 1 hàng theo định nghĩa tham số, hỗ trợ lưu và nạp bộ lọc mẫu (`RECON_RPT_PRESET`).
- Lưới dữ liệu có nút Ẩn/hiện cột chuẩn (`UI-006`), định dạng số căn phải và xuất Excel/CSV theo mẫu báo cáo.
- Lịch sử báo cáo (`/report-runs`) theo dõi tiến độ các yêu cầu chạy/xuất lớn, tải lại tệp còn hạn lưu trữ và xem thông số đã chạy.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi lượt chạy và xuất file lưu vết tham số đầu vào, thời gian thực thi, số dòng và trạng thái vào `RECON_REPORT_RUN` / `RECON_RPT_EXPORT`.
- Áp dụng cấu hình timeout báo cáo và chính sách lưu giữ file xuất (retention).
- Bảng CSDL chính: `RECON_REPORT, RECON_REPORT_RUN, RECON_RPT_EXPORT, RECON_RPT_PRESET, RECON_RPT_FAVORITE`.
- Services liên quan: `app.services.perm, app.services.report, app.services.report_column, app.services.report_export, app.services.report_param, app.services.report_run, app.services.report_studio, app.services.report_template`.

## 4. Phân quyền và Bảo mật
- Kiểm tra quyền xem từng báo cáo và cưỡng chế RLS theo người dùng đăng nhập.
- Đường dẫn tải file xuất kiểm tra người sở hữu hoặc quyền hợp lệ để chống tải chéo dữ liệu.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `CAND-SQL-001, CAND-UI-003, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Trung tâm Báo cáo, Trình Xem Tham số động và Lịch sử Xuất file

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Report Catalog + Dynamic Filter Bar & Result Grid + Async Export History`

## 1. Mục tiêu nghiệp vụ
Cung cấp trải nghiệm tra cứu và xuất báo cáo nhanh, nhất quán tham số và không làm nghẽn hệ thống khi xuất dữ liệu lớn.

## 2. Yêu cầu chức năng và luồng tương tác
- Trung tâm báo cáo liệt kê báo cáo đã xuất bản, nhóm theo danh mục và ghim báo cáo yêu thích (`RECON_RPT_FAVORITE`).
- Trình xem báo cáo dựng thanh bộ lọc gọn 1 hàng theo định nghĩa tham số, hỗ trợ lưu và nạp bộ lọc mẫu (`RECON_RPT_PRESET`).
- Lưới dữ liệu có nút Ẩn/hiện cột chuẩn (`UI-006`), định dạng số căn phải và xuất Excel/CSV theo mẫu báo cáo.
- Lịch sử báo cáo (`/report-runs`) theo dõi tiến độ các yêu cầu chạy/xuất lớn, tải lại tệp còn hạn lưu trữ và xem thông số đã chạy.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi lượt chạy và xuất file lưu vết tham số đầu vào, thời gian thực thi, số dòng và trạng thái vào `RECON_REPORT_RUN` / `RECON_RPT_EXPORT`.
- Áp dụng cấu hình timeout báo cáo và chính sách lưu giữ file xuất (retention).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra quyền xem từng báo cáo và cưỡng chế RLS theo người dùng đăng nhập.
- Đường dẫn tải file xuất kiểm tra người sở hữu hoặc quyền hợp lệ để chống tải chéo dữ liệu.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Xuất báo cáo ra Excel mất định dạng số nguyên lớn hoặc mất số 0 đầu**: Số tài khoản ngân hàng hoặc mã hóa đơn bị Excel chuyển sang dạng khoa học 1.23E+15. (Phòng tránh: Định dạng rõ cột văn bản là chuỗi trong XlsxWriter và cột tiền tệ bằng định dạng số có phân tách.)
2. **[MEDIUM] Người dùng chạy báo cáo khoảng thời gian quá rộng không có ràng buộc bắt buộc**: Quét toàn bộ bảng lịch sử nhiều năm trên Oracle gây nghẽn tài nguyên. (Phòng tránh: Cấu hình tham số ngày bắt buộc và giới hạn khoảng ngày tối đa ở tầng Service.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Chạy xuất file báo cáo hàng trăm nghìn dòng trực tiếp trong HTTP request**: Timeout trình duyệt và không có phản hồi tiến trình (`UI-013`). (Phòng tránh: Đẩy tác vụ xuất lớn sang Worker bất đồng bộ và theo dõi tại `/report-runs`.)
2. **[MEDIUM] Sắp xếp nhầm cột mở rộng lẫn vào giữa cột bảng trong nút Ẩn/hiện cột**: Gây rối thao tác người dùng (`UI-006`). (Phòng tránh: Dùng component chọn cột dùng chung luôn xếp Cột trong bảng trước, Cột mở rộng sau và giữ cố định cột Thao tác.)
