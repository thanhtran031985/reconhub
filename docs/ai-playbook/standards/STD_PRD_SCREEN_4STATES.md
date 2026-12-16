# Chuẩn viết PRD theo màn hình và 4 trạng thái dữ liệu

- Mã: `STD_PRD_SCREEN_4STATES`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Khuôn PRD theo từng màn hình với ma trận quyền, biên dữ liệu, 4 trạng thái giao diện và tiêu chí nghiệm thu đo được để AI hiểu chính xác phạm vi ngay từ đầu.

## Cấu trúc PRD theo màn hình
Mỗi màn hình nghiệp vụ trong PRD bắt buộc mô tả đủ 6 mục ngắn gọn:
1. **Mục tiêu và đối tượng sử dụng**: Vai trò nào được xem, tạo, sửa, duyệt, xóa.
2. **Bố cục và mật độ**: Mẫu giao diện (Master-Detail, Wizard, Split Studio, Analytics Grid), không cuộn toàn trang ở 1366x768 và 1440x900.
3. **4 trạng thái bắt buộc**: Đang tải (Skeleton), Trống (lý do và 1 hành động), Lỗi (giữ nguyên dữ liệu đang xem kèm nút Thử lại), Có dữ liệu.
4. **Biên dữ liệu và quy tắc nghiệp vụ**: Giới hạn ký tự, tiền tệ dùng Decimal, múi giờ rõ ràng, luật khóa bản ghi đang hoạt động.
5. **Ngoài phạm vi (Non-goals)**: Ghi rõ những gì không làm để chặn AI tự vẽ thêm tính năng.
6. **Tiêu chí chấp nhận (Acceptance Criteria)**: Dạng checkbox kiểm chứng được bằng test.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] PRD mô tả chung chung không có mục Ngoài phạm vi**: AI có xu hướng tự suy diễn và thêm tính năng ngoài yêu cầu gây phình code và lệch nghiệp vụ. (Phòng tránh: Luôn có mục Ngoài phạm vi tường minh và ma trận RBAC theo từng hành động.)
2. **[MEDIUM] Thiếu mô tả trạng thái lỗi và trạng thái trống**: Khi API lỗi hoặc truy vấn trả 0 dòng, màn hình bị trắng xóa hoặc mất sạch bộ lọc người dùng vừa nhập. (Phòng tránh: Đặc tả rõ cả 4 trạng thái và yêu cầu giữ nguyên dữ liệu cũ khi reload lỗi.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Tiêu chí nghiệm thu không gắn với kiểm thử tự động**: Khó xác định khi nào task thực sự hoàn tất nếu chỉ đánh giá bằng cảm quan. (Phòng tránh: Gắn mỗi mục Chấp nhận khi với tên test unit/E2E hoặc lệnh CLI cụ thể.)
