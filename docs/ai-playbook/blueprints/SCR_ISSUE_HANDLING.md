# Xử lý Chênh lệch và Giải trình Nghiệp vụ (Issue Tracking)

- Mã: `SCR_ISSUE_HANDLING`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Theo dõi vòng đời xử lý các khoản chênh lệch phát sinh từ kết quả đối soát: phân loại nguyên nhân từ danh mục chuẩn, giao người phụ trách, gửi phê duyệt đa cấp và đóng hồ sơ có dấu vết kiểm toán.

## 1. Mục tiêu và Phạm vi
Biến mọi dòng lệch đối soát thành đầu việc có người chịu trách nhiệm, có nguyên nhân chuẩn hóa và có luồng phê duyệt khép kín.

## 2. Bố cục UX và Tính năng cốt lõi (`Master-Detail Issue Queue + Root Cause Tagging + Approval Integration`)
- Lọc Issue theo trạng thái (Mở, Đang xử lý, Chờ duyệt, Đã đóng), mã nguyên nhân, người phụ trách và Template.
- Panel chi tiết hiển thị số liệu chênh lệch gốc từ Run, lịch sử trao đổi giải trình, chứng từ đính kèm và trạng thái trình duyệt.
- Tích hợp trực tiếp luồng phê duyệt (gửi duyệt, phê duyệt, từ chối kèm lý do) và khóa chỉnh sửa khi Issue đã đóng.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mã nguyên nhân lấy từ bảng danh mục chuẩn `RECON_LOOKUP_CODE`, không để nhập tự do gây vỡ thống kê.
- Mọi chuyển trạng thái Issue đi qua máy trạng thái hợp lệ ở Service và ghi Audit Log.
- Bảng CSDL chính: `RECON_ISSUE, RECON_ISSUE_REASON, RECON_APPROVAL_INSTANCE, RECON_LOOKUP_CODE`.
- Services liên quan: `app.services.approval_workflow, app.services.issue, app.services.lookup, app.services.perm, app.services.run_service, app.services.template`.

## 4. Phân quyền và Bảo mật
- Ngăn người lập giải trình tự phê duyệt Issue của chính mình (Maker-Checker) khi gắn quy trình duyệt.
- Kiểm quyền đóng Issue và mở lại Issue ở Service theo vai trò.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Xử lý Chênh lệch và Giải trình Nghiệp vụ (Issue Tracking)

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master-Detail Issue Queue + Root Cause Tagging + Approval Integration`

## 1. Mục tiêu nghiệp vụ
Biến mọi dòng lệch đối soát thành đầu việc có người chịu trách nhiệm, có nguyên nhân chuẩn hóa và có luồng phê duyệt khép kín.

## 2. Yêu cầu chức năng và luồng tương tác
- Lọc Issue theo trạng thái (Mở, Đang xử lý, Chờ duyệt, Đã đóng), mã nguyên nhân, người phụ trách và Template.
- Panel chi tiết hiển thị số liệu chênh lệch gốc từ Run, lịch sử trao đổi giải trình, chứng từ đính kèm và trạng thái trình duyệt.
- Tích hợp trực tiếp luồng phê duyệt (gửi duyệt, phê duyệt, từ chối kèm lý do) và khóa chỉnh sửa khi Issue đã đóng.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mã nguyên nhân lấy từ bảng danh mục chuẩn `RECON_LOOKUP_CODE`, không để nhập tự do gây vỡ thống kê.
- Mọi chuyển trạng thái Issue đi qua máy trạng thái hợp lệ ở Service và ghi Audit Log.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Ngăn người lập giải trình tự phê duyệt Issue của chính mình (Maker-Checker) khi gắn quy trình duyệt.
- Kiểm quyền đóng Issue và mở lại Issue ở Service theo vai trò.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tạo nhiều Issue trùng cho cùng một dòng kết quả chênh lệch**: Làm sai số lượng tồn đọng và hai nhân sự xử lý chồng chéo cùng một khoản lệch. (Phòng tránh: Ràng buộc kiểm tra Issue đang mở theo `(RUN_ID, RESULT_ROW_ID)` trước khi cho tạo mới.)
2. **[HIGH] Cho phép đóng Issue mà không nhập nguyên nhân gốc hoặc chưa qua bước duyệt bắt buộc**: Bỏ trống hồ sơ giải trình khi kiểm toán nội bộ rà soát. (Phòng tránh: Bắt buộc chọn mã nguyên nhân chuẩn và kiểm tra hoàn tất luồng phê duyệt ở tầng Service.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Hiển thị thêm Alert cảnh báo trùng lặp với Badge trạng thái Chờ duyệt**: Chiếm mất không gian đọc nội dung giải trình trên màn hình 1366x768 (`UI-014`). (Phòng tránh: Thể hiện trạng thái bằng Badge kết hợp thanh tiến trình duyệt gọn 1 dòng.)
2. **[MEDIUM] Tải danh sách lý do và lịch sử duyệt bằng nhiều truy vấn lẻ theo từng dòng Issue**: Gây N+1 query khi danh sách Issue lên đến hàng nghìn bản ghi. (Phòng tránh: Nạp sẵn bảng tra cứu nguyên nhân và trạng thái duyệt theo lô bằng `chunked_ints`.)
