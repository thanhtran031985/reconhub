# Chạy Bộ Đối soát Hàng loạt và Tổng hợp Kết quả Batch

- Mã: `SCR_BATCH_RUN_STUDIO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Kéo thả nhiều file Excel cùng lúc, tự động ghép vào từng Template trong Bộ đối soát, khởi chạy song song qua Worker và theo dõi tiến độ tổng hợp từng mục con.

## 1. Mục tiêu và Phạm vi
Rút ngắn thời gian vận hành kỳ đối soát nhiều biểu mẫu từ hàng chục thao tác rời rạc xuống một quy trình thống nhất.

## 2. Bố cục UX và Tính năng cốt lõi (`Multi-File Dropzone Wizard + Auto-Match Mapping + Aggregated Batch Result`)
- Chọn Bộ đối soát ACTIVE, tải lên đồng loạt nhiều tệp Excel và xem bảng ánh xạ tự động tệp <-> Template (cho phép chỉnh tay nếu cần).
- Nhập chung tham số p_from, p_to và Đơn vị áp dụng đồng nhất cho toàn bộ các phiên con.
- Màn kết quả Batch hiển thị tỷ lệ hoàn thành tổng thể, trạng thái từng phiên con, nút mở nhanh kết quả chi tiết và xuất báo cáo tổng hợp.
- Hỗ trợ chạy lại riêng các mục con bị lỗi (partial retry) mà không phải chạy lại các mục đã DONE.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Trạng thái tổng của Batch Run tính nhất quán từ tập trạng thái của các `RECON_BATCH_RUN_ITEM` (DONE, PARTIAL_FAILED, FAILED, RUNNING).
- Mỗi mục con sinh một `RECON_RUN` độc lập liên kết khóa ngoại về `RECON_BATCH_RUN`.
- Bảng CSDL chính: `RECON_BATCH_RUN, RECON_BATCH_RUN_FILE, RECON_BATCH_RUN_ITEM, RECON_RUN`.
- Services liên quan: `app.services.batch_run, app.services.data_source, app.services.perm, app.services.run_service, app.services.temp_data`.

## 4. Phân quyền và Bảo mật
- Kiểm tra tổng dung lượng và từng file upload chống zip bomb trước khi tạo bản ghi `RECON_BATCH_RUN_FILE`.
- Kiểm quyền `batch_run` ở Service cho cả bước khởi tạo, chạy lại mục lỗi và xóa dữ liệu tạm của batch.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR`.
- Bài học liên kết: `CAND-UI-005, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Chạy Bộ Đối soát Hàng loạt và Tổng hợp Kết quả Batch

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Multi-File Dropzone Wizard + Auto-Match Mapping + Aggregated Batch Result`

## 1. Mục tiêu nghiệp vụ
Rút ngắn thời gian vận hành kỳ đối soát nhiều biểu mẫu từ hàng chục thao tác rời rạc xuống một quy trình thống nhất.

## 2. Yêu cầu chức năng và luồng tương tác
- Chọn Bộ đối soát ACTIVE, tải lên đồng loạt nhiều tệp Excel và xem bảng ánh xạ tự động tệp <-> Template (cho phép chỉnh tay nếu cần).
- Nhập chung tham số p_from, p_to và Đơn vị áp dụng đồng nhất cho toàn bộ các phiên con.
- Màn kết quả Batch hiển thị tỷ lệ hoàn thành tổng thể, trạng thái từng phiên con, nút mở nhanh kết quả chi tiết và xuất báo cáo tổng hợp.
- Hỗ trợ chạy lại riêng các mục con bị lỗi (partial retry) mà không phải chạy lại các mục đã DONE.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Trạng thái tổng của Batch Run tính nhất quán từ tập trạng thái của các `RECON_BATCH_RUN_ITEM` (DONE, PARTIAL_FAILED, FAILED, RUNNING).
- Mỗi mục con sinh một `RECON_RUN` độc lập liên kết khóa ngoại về `RECON_BATCH_RUN`.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra tổng dung lượng và từng file upload chống zip bomb trước khi tạo bản ghi `RECON_BATCH_RUN_FILE`.
- Kiểm quyền `batch_run` ở Service cho cả bước khởi tạo, chạy lại mục lỗi và xóa dữ liệu tạm của batch.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Chạy tiếp toàn bộ batch khi một số mục bắt buộc chưa có tệp ghép**: Bỏ sót kiểm tra các biểu mẫu quan trọng mà người dùng tưởng đã chạy đủ. (Phòng tránh: Phân biệt rõ mục bắt buộc và mục tùy chọn; chặn chạy nếu thiếu file cho mục bắt buộc.)
2. **[MEDIUM] Chạy lại toàn bộ batch khi chỉ 1 trong 10 template gặp lỗi mạng Oracle**: Lãng phí thời gian và tạo thêm 9 phiên đối soát trùng lặp. (Phòng tránh: Cung cấp hành động chạy lại riêng các mục FAILED và gắn liên kết lịch sử lần thử.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Polling quá dày trên màn hình kết quả batch khi tất cả mục đã kết thúc**: Gây tốn tải server và nhấp nháy giao diện. (Phòng tránh: Tự động tắt `dcc.Interval` ngay khi trạng thái batch chuyển sang trạng thái kết thúc.)
2. **[HIGH] Mở/đóng modal hủy batch trộn chung Input với các nút động theo bước**: Phát sinh lỗi callback không tìm thấy Input (`CAND-UI-005`). (Phòng tránh: Tách riêng callback quản lý Modal khỏi các control chỉ tồn tại ở từng bước Wizard.)
