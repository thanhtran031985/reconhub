# Khởi tạo Phiên Chạy Đối soát và Nạp File Excel / Dataset

- Mã: `SCR_NEW_RUN`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Màn hình khởi chạy phiên đối soát mới: chọn Template phiên bản ACTIVE, nguồn file Excel tải lên hoặc Dataset có sẵn, nhập khoảng ngày giờ p_from/p_to (giờ Việt Nam) và đẩy job sang Worker.

## 1. Mục tiêu và Phạm vi
Giúp Operator tạo phiên đối soát chính xác tham số thời gian, đơn vị và theo dõi ngay tiến trình nạp file.

## 2. Bố cục UX và Tính năng cốt lõi (`Compact Execution Form + File/Dataset Source Switch + Progress Indicator`)
- Chọn Template đang ACTIVE và hiển thị tóm tắt nguồn DB, danh sách Profile sẽ chạy.
- Hỗ trợ chọn đầu vào từ tệp Excel tải lên (kiểm tra kích thước <= 50MB và định dạng hợp lệ) hoặc chọn từ Kho Dataset nội bộ.
- Nhập tham số p_from, p_to đầy đủ đến giây theo giờ Việt Nam (bao gồm cả 2 đầu mút) và bộ lọc Đơn vị.
- Gửi job vào hàng đợi RECON_RUN_QUEUE và điều hướng ngay sang trang theo dõi kết quả phiên chạy.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Khóa chặt phiên bản Template (`TEMPLATE_VERSION_ID`) tại thời điểm tạo Run để kết quả sau này bất biến.
- Áp dụng đúng p_from và p_to cho cả phía DB lẫn phía Excel; tuyệt đối không tự lấy min/max ngày trong file.
- Bảng CSDL chính: `RECON_RUN, RECON_RUN_QUEUE, RECON_FILE, RECON_TEMPLATE, RECON_DATASET`.
- Services liên quan: `app.services.dataset, app.services.file_service, app.services.perm, app.services.run_service`.

## 4. Phân quyền và Bảo mật
- Kiểm tra phần mở rộng, magic bytes, dung lượng <= 50MB và chống zip bomb trước khi lưu file tải lên.
- Chỉ cho phép tạo Run với vai trò có quyền menu `run` và Template đang ở trạng thái ACTIVE.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Khởi tạo Phiên Chạy Đối soát và Nạp File Excel / Dataset

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Compact Execution Form + File/Dataset Source Switch + Progress Indicator`

## 1. Mục tiêu nghiệp vụ
Giúp Operator tạo phiên đối soát chính xác tham số thời gian, đơn vị và theo dõi ngay tiến trình nạp file.

## 2. Yêu cầu chức năng và luồng tương tác
- Chọn Template đang ACTIVE và hiển thị tóm tắt nguồn DB, danh sách Profile sẽ chạy.
- Hỗ trợ chọn đầu vào từ tệp Excel tải lên (kiểm tra kích thước <= 50MB và định dạng hợp lệ) hoặc chọn từ Kho Dataset nội bộ.
- Nhập tham số p_from, p_to đầy đủ đến giây theo giờ Việt Nam (bao gồm cả 2 đầu mút) và bộ lọc Đơn vị.
- Gửi job vào hàng đợi RECON_RUN_QUEUE và điều hướng ngay sang trang theo dõi kết quả phiên chạy.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Khóa chặt phiên bản Template (`TEMPLATE_VERSION_ID`) tại thời điểm tạo Run để kết quả sau này bất biến.
- Áp dụng đúng p_from và p_to cho cả phía DB lẫn phía Excel; tuyệt đối không tự lấy min/max ngày trong file.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra phần mở rộng, magic bytes, dung lượng <= 50MB và chống zip bomb trước khi lưu file tải lên.
- Chỉ cho phép tạo Run với vai trò có quyền menu `run` và Template đang ở trạng thái ACTIVE.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tự động suy khoảng ngày lọc DB từ min/max ngày có trong file Excel**: Nếu file Excel thiếu hoàn toàn dữ liệu ngày cuối tháng, hệ thống sẽ không kéo ngày đó từ DB và bỏ sót chênh lệch Thiếu trong Excel. (Phòng tránh: Bắt buộc người dùng nhập p_from và p_to tường minh và áp dụng thống nhất cho cả hai nguồn.)
2. **[HIGH] Cho phép nạp Excel bằng kiểu tự đoán làm mất số 0 đầu của mã hóa đơn**: Số hóa đơn dạng 0012345 bị biến thành 12345 dẫn đến báo lệch toàn bộ khóa ghép. (Phòng tránh: Đọc toàn bộ cột Excel dưới dạng chuỗi trước rồi mới chuẩn hóa theo kiểu khai báo trên Template.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Không có chỉ báo tiến trình khi upload tệp Excel dung lượng lớn**: Người dùng tưởng nút không ăn và bấm Chạy nhiều lần tạo ra các phiên đối soát trùng lặp (`UI-013`). (Phòng tránh: Khóa nút gửi, hiển thị tiến trình upload/đẩy hàng đợi và dùng idempotency check ngắn hạn.)
2. **[MEDIUM] Nhãn ô nhập tham số chứa ví dụ mẫu làm rối bố cục**: Vi phạm chuẩn nhãn sạch (`UI-007`). (Phòng tránh: Nhãn chỉ nêu ý nghĩa tham số; định dạng ngày giờ đặt trong placeholder hoặc hướng dẫn ngắn.)
