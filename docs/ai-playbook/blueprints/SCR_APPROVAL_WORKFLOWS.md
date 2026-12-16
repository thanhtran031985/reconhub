# Thiết kế và Vận hành Quy trình Phê duyệt Đa cấp (Visual Approval Flow)

- Mã: `SCR_APPROVAL_WORKFLOWS`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Động cơ phê duyệt đa cấp dùng chung toàn hệ thống: định nghĩa Policy theo loại đối tượng và điều kiện giá trị, cấu hình chuỗi bước duyệt tuần tự/song song (ALL/ANY), ủy quyền có thời hạn và hộp thư việc cần duyệt.

## 1. Mục tiêu và Phạm vi
Chuẩn hóa quy trình Maker-Checker và phê duyệt nhiều cấp có thể gắn vào Chứng từ OCR, Issue chênh lệch hoặc bất kỳ nghiệp vụ mới nào.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Policy Builder + Visual Flow Canvas + Delegation & Task Inbox`)
- Quản lý Policy theo `ENTITY_TYPE`, thứ tự ưu tiên, điều kiện kích hoạt (ngưỡng tiền, đơn vị) và trạng thái DRAFT/ACTIVE/ARCHIVED.
- Trình thiết kế bước duyệt trực quan: thêm/sửa/sắp xếp bước, chọn cơ chế duyệt ANY (1 người) hoặc ALL (mọi người), chỉ định vai trò/người duyệt và thời hạn SLA.
- Quản lý Ủy quyền phê duyệt (`RECON_APPROVAL_DELEGATION`) theo khoảng thời gian hiệu lực.
- Tab Hộp thư duyệt việc và Theo dõi hồ sơ: phê duyệt, từ chối bắt buộc nhập lý do, hoàn trả bước trước và xem sơ đồ trạng thái trực quan.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Khi khởi tạo `RECON_APPROVAL_INSTANCE`, chụp cứng snapshot chuỗi bước hiện hành để việc sửa Policy sau này không phá hồ sơ đang chạy.
- Tách lời gọi gửi thông báo cho người duyệt kế tiếp ra sau khi commit transaction (`DB-002`).
- Bảng CSDL chính: `RECON_APPROVAL_POLICY, RECON_APPROVAL_POLICY_STEP, RECON_APPROVAL_INSTANCE, RECON_APPROVAL_STEP_TASK, RECON_APPROVAL_DELEGATION`.
- Services liên quan: `app.services.approval_workflow, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Khóa sửa/xóa Policy đang ở trạng thái ACTIVE ở cả Service lẫn UI (`SEC-001`).
- Cấm người trình duyệt tự phê duyệt bước của chính mình và kiểm tra chặt quyền người duyệt hoặc người được ủy quyền hợp lệ tại Service.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Thiết kế và Vận hành Quy trình Phê duyệt Đa cấp (Visual Approval Flow)

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Policy Builder + Visual Flow Canvas + Delegation & Task Inbox`

## 1. Mục tiêu nghiệp vụ
Chuẩn hóa quy trình Maker-Checker và phê duyệt nhiều cấp có thể gắn vào Chứng từ OCR, Issue chênh lệch hoặc bất kỳ nghiệp vụ mới nào.

## 2. Yêu cầu chức năng và luồng tương tác
- Quản lý Policy theo `ENTITY_TYPE`, thứ tự ưu tiên, điều kiện kích hoạt (ngưỡng tiền, đơn vị) và trạng thái DRAFT/ACTIVE/ARCHIVED.
- Trình thiết kế bước duyệt trực quan: thêm/sửa/sắp xếp bước, chọn cơ chế duyệt ANY (1 người) hoặc ALL (mọi người), chỉ định vai trò/người duyệt và thời hạn SLA.
- Quản lý Ủy quyền phê duyệt (`RECON_APPROVAL_DELEGATION`) theo khoảng thời gian hiệu lực.
- Tab Hộp thư duyệt việc và Theo dõi hồ sơ: phê duyệt, từ chối bắt buộc nhập lý do, hoàn trả bước trước và xem sơ đồ trạng thái trực quan.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Khi khởi tạo `RECON_APPROVAL_INSTANCE`, chụp cứng snapshot chuỗi bước hiện hành để việc sửa Policy sau này không phá hồ sơ đang chạy.
- Tách lời gọi gửi thông báo cho người duyệt kế tiếp ra sau khi commit transaction (`DB-002`).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Khóa sửa/xóa Policy đang ở trạng thái ACTIVE ở cả Service lẫn UI (`SEC-001`).
- Cấm người trình duyệt tự phê duyệt bước của chính mình và kiểm tra chặt quyền người duyệt hoặc người được ủy quyền hợp lệ tại Service.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép sửa cấu trúc bước của Policy đang có hồ sơ chờ duyệt**: Làm mồ côi các bước duyệt đang mở hoặc đổi tiêu chuẩn duyệt giữa chừng. (Phòng tránh: Khóa bất biến Policy đang ACTIVE (`SEC-001`) và chụp snapshot các bước vào Instance lúc trình duyệt.)
2. **[HIGH] Ủy quyền vòng tròn hoặc ủy quyền không có ngày kết thúc**: A ủy quyền cho B và B ủy quyền ngược lại cho A gây vòng lặp vô hạn hoặc mất kiểm soát quyền duyệt. (Phòng tránh: Chặn ủy quyền vòng tròn, yêu cầu khoảng ngày hợp lệ và kiểm tra tại thời điểm xử lý bước duyệt.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Vòng lặp vô hạn khi vẽ lại sơ đồ Canvas kết hợp Pattern-Matching ALL**: Cập nhật sơ đồ kích hoạt lại callback chọn bước làm trang giật liên tục (`UI-015`). (Phòng tránh: Kiểm soát chặt `ctx.triggered_id`, chỉ re-render sơ đồ khi dữ liệu bước thực sự thay đổi và giữ cờ quyền trên Store.)
2. **[HIGH] Gọi notify_user bên trong transaction duyệt trên SQLite**: Gây lỗi `database is locked` khi cập nhật trạng thái duyệt (`DB-002`). (Phòng tránh: Trả danh sách thông báo cần gửi ra ngoài khối `eng.begin()` rồi mới gọi gửi thông báo.)
