# Kết quả Đối soát Chênh lệch, Lọc Trạng thái và Drawer Chi tiết

- Mã: `SCR_RUN_RESULT`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Màn hình phân tích kết quả đối soát gồm thanh tóm tắt 7 trạng thái, số dòng ngoài khoảng, lưới kết quả phân trang phía máy chủ, Drawer soi chi tiết từng cột lệch, tạo Issue và xuất Excel.

## 1. Mục tiêu và Phạm vi
Cho phép tra soát nhanh hàng chục nghìn dòng kết quả đối soát, phân biệt rõ nguyên nhân lệch và xuất báo cáo đầy đủ.

## 2. Bố cục UX và Tính năng cốt lõi (`Summary Pills + Server-Side Infinite Grid + Row Detail Drawer`)
- Hiển thị thanh trạng thái phiên chạy (QUEUED/RUNNING/DONE/FAILED) tự làm mới đến khi hoàn tất.
- Bộ lọc nhanh theo 7 trạng thái đối soát (Khớp, Lệch giá trị, Thiếu DB, Thiếu Excel, Không nhất quán, Trùng khóa, Không hợp lệ) và cảnh báo số dòng Excel ngoài khoảng.
- Lưới kết quả tải theo trang (server-side pagination/infinite scroll), tô nổi ô lệch bằng token chuyên dụng.
- Drawer chi tiết dòng so sánh từng Measure giữa Excel và DB, xem các dòng gốc nếu dữ liệu tạm chưa bị xóa và tạo Issue xử lý chênh lệch.
- Hiển thị rõ mốc thời gian nếu dữ liệu Excel tạm đã được người dùng chủ động xóa trước đó.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Thứ tự ưu tiên phân loại trạng thái bất biến: Không hợp lệ > Trùng khóa > Không nhất quán > Thiếu DB/Excel > Lệch giá trị > Khớp.
- Kết quả và tham số của phiên chạy ở trạng thái DONE là chỉ đọc vĩnh viễn.
- Bảng CSDL chính: `RECON_RUN, RECON_RUN_SUMMARY, RECON_RESULT_ROW, RECON_RESULT_DIFF, RECON_INVALID_ROW, RECON_EXCEL_ROW`.
- Services liên quan: `app.services.dashboard, app.services.issue, app.services.lookup, app.services.perm, app.services.run_service, app.services.temp_data, app.services.template`.

## 4. Phân quyền và Bảo mật
- Kiểm tra quyền xem menu `result`; nút tạo Issue và nút xóa dữ liệu tạm chỉ kích hoạt khi có quyền tương ứng ở Service.
- Đường dẫn tải file xuất kết quả đi qua route Flask có xác thực phiên đăng nhập.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Kết quả Đối soát Chênh lệch, Lọc Trạng thái và Drawer Chi tiết

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Summary Pills + Server-Side Infinite Grid + Row Detail Drawer`

## 1. Mục tiêu nghiệp vụ
Cho phép tra soát nhanh hàng chục nghìn dòng kết quả đối soát, phân biệt rõ nguyên nhân lệch và xuất báo cáo đầy đủ.

## 2. Yêu cầu chức năng và luồng tương tác
- Hiển thị thanh trạng thái phiên chạy (QUEUED/RUNNING/DONE/FAILED) tự làm mới đến khi hoàn tất.
- Bộ lọc nhanh theo 7 trạng thái đối soát (Khớp, Lệch giá trị, Thiếu DB, Thiếu Excel, Không nhất quán, Trùng khóa, Không hợp lệ) và cảnh báo số dòng Excel ngoài khoảng.
- Lưới kết quả tải theo trang (server-side pagination/infinite scroll), tô nổi ô lệch bằng token chuyên dụng.
- Drawer chi tiết dòng so sánh từng Measure giữa Excel và DB, xem các dòng gốc nếu dữ liệu tạm chưa bị xóa và tạo Issue xử lý chênh lệch.
- Hiển thị rõ mốc thời gian nếu dữ liệu Excel tạm đã được người dùng chủ động xóa trước đó.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Thứ tự ưu tiên phân loại trạng thái bất biến: Không hợp lệ > Trùng khóa > Không nhất quán > Thiếu DB/Excel > Lệch giá trị > Khớp.
- Kết quả và tham số của phiên chạy ở trạng thái DONE là chỉ đọc vĩnh viễn.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra quyền xem menu `result`; nút tạo Issue và nút xóa dữ liệu tạm chỉ kích hoạt khi có quyền tương ứng ở Service.
- Đường dẫn tải file xuất kết quả đi qua route Flask có xác thực phiên đăng nhập.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Ẩn các dòng Excel nằm ngoài khoảng p_from/p_to mà không báo số lượng**: Tổng số dòng trong file Excel không khớp với tổng dòng kết quả làm kế toán nghi ngờ công cụ làm rơi dữ liệu. (Phòng tránh: Đếm riêng và hiển thị nổi bật số dòng Excel ngoài khoảng thời gian kèm khả năng kiểm tra.)
2. **[HIGH] Ghi đè hoặc cho phép sửa kết quả đối soát sau khi phiên chạy đã DONE**: Phá hủy tính toàn vẹn bằng chứng đối soát khi kiểm toán lại. (Phòng tránh: Đóng băng toàn bộ bản ghi kết quả DONE; mọi xử lý nghiệp vụ được theo dõi tách biệt qua bảng Issue.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Tải toàn bộ 100.000 dòng kết quả về trình duyệt trong một lần gọi**: Trình duyệt hết bộ nhớ và treo hoàn toàn giao diện (`UI-012`). (Phòng tránh: Dùng infinite/server-side pagination theo khối 100-500 dòng kết hợp chỉ mục trên RUN_ID và STATUS.)
2. **[MEDIUM] Báo lỗi sập trang khi người dùng mở Drawer xem dòng gốc của Run đã xóa dữ liệu tạm**: Truy vấn RECON_EXCEL_ROW trả rỗng sau khi purge nhưng UI giả định luôn có dữ liệu. (Phòng tránh: Kiểm tra cờ trạng thái xóa dữ liệu tạm và hiển thị thông điệp rõ Dữ liệu Excel gốc đã xóa lúc nào.)
