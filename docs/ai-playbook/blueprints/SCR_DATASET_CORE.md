# Kho Dữ liệu Nội bộ (Dataset Core) và Nạp Dữ liệu Phiên bản

- Mã: `SCR_DATASET_CORE`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Quản lý các bảng dữ liệu chuẩn hóa nạp từ Excel, CSV, API tích hợp hoặc OCR để dùng lại làm đầu vào cho Đối soát, Báo cáo và Quy trình tự động.

## 1. Mục tiêu và Phạm vi
Tạo lớp dữ liệu trung gian có schema cột rõ ràng và lịch sử từng lô nạp (ingest batch) phục vụ tái sử dụng đa phân hệ.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Dataset Catalog + Schema Inspector + Preview Grid`)
- Tạo Dataset mới bằng tải file Excel/CSV (tự gợi ý kiểu cột) hoặc từ luồng tích hợp/OCR.
- Xem cấu trúc cột (`RECON_DATASET_COL`), lịch sử các lô nạp (`RECON_INGEST_BATCH`) và xem trước dữ liệu theo trang.
- Hỗ trợ chế độ nạp Ghi đè (Replace) hoặc Nối thêm (Append) có kiểm tra tương thích cột.
- Quản lý trạng thái Dataset và chặn xóa khi đang được tham chiếu bởi Template hoặc Luồng tích hợp.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Tên cột vật lý chuẩn hóa an toàn (slug ASCII, chống đụng từ khóa SQL) và lưu song song nhãn hiển thị tiếng Việt.
- Mỗi lô nạp ghi rõ nguồn phát sinh, số dòng thành công, số dòng lỗi và người thực hiện.
- Bảng CSDL chính: `RECON_DATASET, RECON_DATASET_COL, RECON_INGEST_BATCH`.
- Services liên quan: `app.services.dataset, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Không nối trực tiếp tên cột người dùng nhập vào câu SQL khi xem trước; luôn quote theo danh sách `RECON_DATASET_COL`.
- Kiểm quyền ghi/xóa Dataset ở Service và ghi Audit Log.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Kho Dữ liệu Nội bộ (Dataset Core) và Nạp Dữ liệu Phiên bản

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Dataset Catalog + Schema Inspector + Preview Grid`

## 1. Mục tiêu nghiệp vụ
Tạo lớp dữ liệu trung gian có schema cột rõ ràng và lịch sử từng lô nạp (ingest batch) phục vụ tái sử dụng đa phân hệ.

## 2. Yêu cầu chức năng và luồng tương tác
- Tạo Dataset mới bằng tải file Excel/CSV (tự gợi ý kiểu cột) hoặc từ luồng tích hợp/OCR.
- Xem cấu trúc cột (`RECON_DATASET_COL`), lịch sử các lô nạp (`RECON_INGEST_BATCH`) và xem trước dữ liệu theo trang.
- Hỗ trợ chế độ nạp Ghi đè (Replace) hoặc Nối thêm (Append) có kiểm tra tương thích cột.
- Quản lý trạng thái Dataset và chặn xóa khi đang được tham chiếu bởi Template hoặc Luồng tích hợp.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Tên cột vật lý chuẩn hóa an toàn (slug ASCII, chống đụng từ khóa SQL) và lưu song song nhãn hiển thị tiếng Việt.
- Mỗi lô nạp ghi rõ nguồn phát sinh, số dòng thành công, số dòng lỗi và người thực hiện.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Không nối trực tiếp tên cột người dùng nhập vào câu SQL khi xem trước; luôn quote theo danh sách `RECON_DATASET_COL`.
- Kiểm quyền ghi/xóa Dataset ở Service và ghi Audit Log.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Nối thêm lô dữ liệu mới bị lệch tên hoặc thiếu cột bắt buộc**: Làm lệch cột giá trị hoặc sinh NULL hàng loạt phá hỏng báo cáo downstream. (Phòng tránh: So khớp danh sách cột lô mới với `RECON_DATASET_COL` và từ chối nạp kèm báo cáo cột thiếu/thừa.)
2. **[MEDIUM] Mất khả năng truy vết dữ liệu đến từ lô nạp nào khi có sai sót**: Không thể khoanh vùng hoặc gỡ riêng lô nạp bị lỗi. (Phòng tránh: Gắn `INGEST_BATCH_ID` vào từng bản ghi dữ liệu để hỗ trợ lọc và hoàn tác theo lô.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Tải toàn bộ dữ liệu Dataset để xem trước trên trình duyệt**: Tràn RAM và đóng băng UI với Dataset hàng chục nghìn dòng. (Phòng tránh: Giới hạn truy vấn xem trước theo phân trang server-side và dùng lưới Tabulator (`UI-009`).)
2. **[HIGH] Tự đoán kiểu số cho cột mã bưu chính hoặc mã khách hàng bắt đầu bằng số 0**: Cắt mất số 0 đầu gây sai lệch khóa nối với hệ thống khác. (Phòng tránh: Đọc toàn bộ dữ liệu thô dạng chuỗi trước, chỉ ép kiểu số cho các cột được xác nhận là số lượng/tiền tệ.)
