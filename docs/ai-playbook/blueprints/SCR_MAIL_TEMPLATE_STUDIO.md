# Thiết kế Mẫu Email V2, Biên dịch Biến động và Gắn Luật Sự kiện

- Mã: `SCR_MAIL_TEMPLATE_STUDIO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Trình thiết kế mẫu email thông báo có versioning, bảng biến `{{...}}` theo sự kiện, xem trước bản biên dịch trực tiếp với dữ liệu giả lập, gửi thử và gắn luật kích hoạt sự kiện.

## 1. Mục tiêu và Phạm vi
Tách toàn bộ nội dung email nghiệp vụ ra khỏi mã nguồn, cho phép quản trị viên biên tập an toàn, kiểm thử và khôi phục phiên bản.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Template Studio + Live Preview + Variable Palette + Event Rule Binding`)
- Quản lý danh mục mẫu email theo mã sự kiện, trạng thái DRAFT/PUBLISHED/ARCHIVED và lịch sử phiên bản.
- Chèn nhanh biến mẫu `{{...}}` từ danh sách biến hợp lệ của từng loại sự kiện, tránh sai chính tả tên biến.
- Xem trước trực tiếp tiêu đề và nội dung email sau khi thay biến bằng dữ liệu mẫu, hỗ trợ gửi email thử qua SMTP.
- Gắn luật nhận email (`RECON_MAIL_RULE_BINDING`) theo sự kiện nghiệp vụ và nhóm người nhận.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Thay biến bằng bộ biên dịch chuỗi an toàn (whitelist biến), tuyệt đối không dùng `eval` hoặc template engine cho phép thực thi mã.
- Mỗi lần phát hành tạo bản ghi `RECON_MAIL_TPL_VERSION` bất biến để truy vết nội dung đã gửi.
- Bảng CSDL chính: `RECON_MAIL_TEMPLATE, RECON_MAIL_TPL_VERSION, RECON_MAIL_RULE_BINDING`.
- Services liên quan: `app.services.mail_template_studio, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Escape giá trị biến trước khi chèn vào thân HTML email để chống HTML/CSS injection và header injection (CRLF) ở tiêu đề.
- Chỉ ADMIN được sửa mẫu và cấu hình luật gửi; ghi Audit Log khi phát hành hoặc thay đổi luật.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Thiết kế Mẫu Email V2, Biên dịch Biến động và Gắn Luật Sự kiện

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Template Studio + Live Preview + Variable Palette + Event Rule Binding`

## 1. Mục tiêu nghiệp vụ
Tách toàn bộ nội dung email nghiệp vụ ra khỏi mã nguồn, cho phép quản trị viên biên tập an toàn, kiểm thử và khôi phục phiên bản.

## 2. Yêu cầu chức năng và luồng tương tác
- Quản lý danh mục mẫu email theo mã sự kiện, trạng thái DRAFT/PUBLISHED/ARCHIVED và lịch sử phiên bản.
- Chèn nhanh biến mẫu `{{...}}` từ danh sách biến hợp lệ của từng loại sự kiện, tránh sai chính tả tên biến.
- Xem trước trực tiếp tiêu đề và nội dung email sau khi thay biến bằng dữ liệu mẫu, hỗ trợ gửi email thử qua SMTP.
- Gắn luật nhận email (`RECON_MAIL_RULE_BINDING`) theo sự kiện nghiệp vụ và nhóm người nhận.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Thay biến bằng bộ biên dịch chuỗi an toàn (whitelist biến), tuyệt đối không dùng `eval` hoặc template engine cho phép thực thi mã.
- Mỗi lần phát hành tạo bản ghi `RECON_MAIL_TPL_VERSION` bất biến để truy vết nội dung đã gửi.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Escape giá trị biến trước khi chèn vào thân HTML email để chống HTML/CSS injection và header injection (CRLF) ở tiêu đề.
- Chỉ ADMIN được sửa mẫu và cấu hình luật gửi; ghi Audit Log khi phát hành hoặc thay đổi luật.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Phát hành mẫu email chứa biến chưa được hệ thống cung cấp**: Email gửi thật cho khách hàng hoặc lãnh đạo bị lộ nguyên chuỗi `{{ten_bien}}` thô. (Phòng tránh: Quét toàn bộ biến `{{...}}` trong tiêu đề và nội dung đối chiếu whitelist trước khi cho phát hành.)
2. **[MEDIUM] Sửa trực tiếp mẫu đang phát hành làm ảnh hưởng email đang xếp hàng gửi**: Khó kiểm soát nội dung đã gửi ở thời điểm sự cố. (Phòng tránh: Mọi thay đổi tạo bản nháp mới và tăng số phiên bản khi phát hành.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Render bản xem trước email bằng raw HTML không qua sandbox/escape**: Cho phép script nhúng trong mẫu chạy trên trình duyệt của quản trị viên. (Phòng tránh: Sanitize nghiêm ngặt thẻ HTML hoặc render xem trước trong `iframe` có `sandbox` không cho chạy script.)
2. **[MEDIUM] Khung soạn thảo và khung xem trước không cuộn độc lập**: Nội dung email dài đẩy trôi thanh công cụ Lưu và Gửi thử (`UI-010`). (Phòng tránh: Cố định thanh công cụ trên cùng và khóa chiều cao 2 pane bằng `minmax(0, 1fr)`.)
