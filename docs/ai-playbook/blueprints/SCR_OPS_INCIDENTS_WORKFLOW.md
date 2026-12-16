# Trung tâm Giám sát Sự cố Vận hành, Telemetry và Quản trị Ticket Đa Chế độ

- Mã: `SCR_OPS_INCIDENTS_WORKFLOW`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Hệ thống khép kín giám sát nhật ký thực thi và lỗi tự động kèm `ERROR_FINGERPRINT`, hộp thoại báo lỗi toàn cục dán ảnh `Ctrl+V`, cùng không gian quản trị Ticket hỗ trợ 5 góc nhìn (Chat, Bảng, Kanban, Lịch tháng, Thống kê SLA), cây cha-con và phê duyệt gia hạn.

## 1. Mục tiêu và Phạm vi
Kết nối trực tiếp tín hiệu lỗi vận hành thực tế (`RECON_SYS_EVENT_LOG`) với quy trình xử lý sự cố và công việc có cam kết SLA, phê duyệt Maker-Checker và phân tích hiệu suất đội ngũ.

## 2. Bố cục UX và Tính năng cốt lõi (`Dual-Portal Incident Suite (/ops-incidents & /my-incidents) + Shared Multi-View Workspace (Chat Rail | Table | Kanban | Monthly Calendar | Analytics) + Detail Drawer`)
- Thu thập tự động nhật ký thực thi & lỗi hệ thống (`@service` `request_id`, gom nhóm theo `ERROR_FINGERPRINT`, khử sạch secret) và cho phép tạo nhanh Ticket sự cố gắn thẳng mã vết lỗi.
- Nút Báo lỗi toàn cục trên AppShell hỗ trợ dán ảnh chụp màn hình trực tiếp từ clipboard (`Ctrl+V`), đính kèm tệp có kiểm định magic bytes và trang `/my-incidents` để người dùng theo dõi yêu cầu liên quan.
- Component dùng chung `ops_ticket_view.py` đồng bộ bộ lọc trên 5 chế độ xem: Luồng trao đổi (Chat Rail), Bảng Tabulator, Bảng kéo thả trạng thái Kanban, Lịch tháng 7 cột theo hạn xử lý (`bug_calendar`) và Bảng phân tích KPI/SLA (`bug_analytics`) kèm xuất Excel/CSV an toàn.
- Quản trị chiều sâu công việc: phân rã cây Ticket cha-con có tự động cuộn tiến độ phần trăm (`ROLLUP_PROGRESS`), danh sách việc con (`RECON_SUPPORT_CHECKLIST`), người phối hợp (`RECON_SUPPORT_COLLAB`), luồng duyệt phương án và yêu cầu xin gia hạn hạn chót (`RECON_SUPPORT_EXT_REQ`).

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi chuyển đổi trạng thái Ticket tuân thủ máy trạng thái thuần trong `bug_workflow`, kiểm tra khóa lạc quan `ROW_VERSION` và ghi dòng sự kiện bất biến vào `RECON_SUPPORT_EVENT` cùng `RECON_AUDIT_LOG`.
- Tách hoàn toàn lời gọi gửi thông báo (`notify_user`) ra sau khi transaction DB đã commit xong để tránh khóa chéo `database is locked` trên SQLite (`DB-002`).
- Bảng CSDL chính: `RECON_SYS_EVENT_LOG, RECON_SUPPORT_TICKET, RECON_SUPPORT_COMMENT, RECON_SUPPORT_ATTACHMENT, RECON_SUPPORT_COLLAB, RECON_SUPPORT_CHECKLIST, RECON_SUPPORT_EXT_REQ, RECON_SUPPORT_EVENT`.
- Services liên quan: `app.services.lookup, app.services.notification, app.services.ops_incident, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Phân tách chặt phạm vi dữ liệu server-side: `/ops-incidents` dành cho đội vận hành có quyền `ops_incidents`; `/my-incidents` và endpoint tải tệp đính kèm `/download/ops-attachments/<id>` chỉ trả Ticket mà người dùng là người báo, người xử lý, người duyệt hoặc người phối hợp (chống IDOR).
- Khử sạch tham số nhạy cảm trong payload Telemetry trước khi ghi `RECON_SYS_EVENT_LOG`, kiểm tra magic bytes tệp đính kèm và khử ký tự công thức nguy hiểm (`=`, `+`, `-`, `@`) khi xuất Excel/CSV (`bug_export`).
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Trung tâm Giám sát Sự cố Vận hành, Telemetry và Quản trị Ticket Đa Chế độ

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Dual-Portal Incident Suite (/ops-incidents & /my-incidents) + Shared Multi-View Workspace (Chat Rail | Table | Kanban | Monthly Calendar | Analytics) + Detail Drawer`

## 1. Mục tiêu nghiệp vụ
Kết nối trực tiếp tín hiệu lỗi vận hành thực tế (`RECON_SYS_EVENT_LOG`) với quy trình xử lý sự cố và công việc có cam kết SLA, phê duyệt Maker-Checker và phân tích hiệu suất đội ngũ.

## 2. Yêu cầu chức năng và luồng tương tác
- Thu thập tự động nhật ký thực thi & lỗi hệ thống (`@service` `request_id`, gom nhóm theo `ERROR_FINGERPRINT`, khử sạch secret) và cho phép tạo nhanh Ticket sự cố gắn thẳng mã vết lỗi.
- Nút Báo lỗi toàn cục trên AppShell hỗ trợ dán ảnh chụp màn hình trực tiếp từ clipboard (`Ctrl+V`), đính kèm tệp có kiểm định magic bytes và trang `/my-incidents` để người dùng theo dõi yêu cầu liên quan.
- Component dùng chung `ops_ticket_view.py` đồng bộ bộ lọc trên 5 chế độ xem: Luồng trao đổi (Chat Rail), Bảng Tabulator, Bảng kéo thả trạng thái Kanban, Lịch tháng 7 cột theo hạn xử lý (`bug_calendar`) và Bảng phân tích KPI/SLA (`bug_analytics`) kèm xuất Excel/CSV an toàn.
- Quản trị chiều sâu công việc: phân rã cây Ticket cha-con có tự động cuộn tiến độ phần trăm (`ROLLUP_PROGRESS`), danh sách việc con (`RECON_SUPPORT_CHECKLIST`), người phối hợp (`RECON_SUPPORT_COLLAB`), luồng duyệt phương án và yêu cầu xin gia hạn hạn chót (`RECON_SUPPORT_EXT_REQ`).

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi chuyển đổi trạng thái Ticket tuân thủ máy trạng thái thuần trong `bug_workflow`, kiểm tra khóa lạc quan `ROW_VERSION` và ghi dòng sự kiện bất biến vào `RECON_SUPPORT_EVENT` cùng `RECON_AUDIT_LOG`.
- Tách hoàn toàn lời gọi gửi thông báo (`notify_user`) ra sau khi transaction DB đã commit xong để tránh khóa chéo `database is locked` trên SQLite (`DB-002`).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Phân tách chặt phạm vi dữ liệu server-side: `/ops-incidents` dành cho đội vận hành có quyền `ops_incidents`; `/my-incidents` và endpoint tải tệp đính kèm `/download/ops-attachments/<id>` chỉ trả Ticket mà người dùng là người báo, người xử lý, người duyệt hoặc người phối hợp (chống IDOR).
- Khử sạch tham số nhạy cảm trong payload Telemetry trước khi ghi `RECON_SYS_EVENT_LOG`, kiểm tra magic bytes tệp đính kèm và khử ký tự công thức nguy hiểm (`=`, `+`, `-`, `@`) khi xuất Excel/CSV (`bug_export`).
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho phép tạo quan hệ Ticket cha-con vòng tròn hoặc đóng Ticket cha khi việc con chưa hoàn tất**: Gây lặp vô hạn khi tính phần trăm tiến độ tổng hợp (rollup) và làm sai lệch báo cáo SLA hoàn thành. (Phòng tránh: Kiểm tra chống chu trình cây cha-con trước khi lưu `PARENT_TICKET_ID` và chặn chuyển Ticket cha sang trạng thái hoàn tất khi còn Ticket con đang mở.)
2. **[HIGH] Cho người xử lý tự ý lùi hạn chót SLA hoặc tự duyệt yêu cầu gia hạn của chính mình**: Làm mất ý nghĩa cam kết SLA và vi phạm nguyên tắc kiểm soát chéo Maker-Checker. (Phòng tránh: Bắt buộc tạo phiếu `RECON_SUPPORT_EXT_REQ` kèm lý do, khóa không cho người gửi tự phê duyệt gia hạn của mình và lưu lịch sử hạn cũ-mới vào `RECON_SUPPORT_EVENT`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Sao chép trùng lặp layout và chuỗi callback giữa hai trang /ops-incidents và /my-incidents**: Khi bổ sung chế độ xem Kanban, Lịch hoặc trường mới dễ bị lệch hành vi và phát sinh đụng độ ID callback. (Phòng tránh: Đóng gói trọn bộ giao diện đa chế độ vào `app/ui/components/ops_ticket_view.py` với tiền tố ID tham số hóa (`prefix`) và kiểm quyền phạm vi tại tầng Service.)
2. **[HIGH] Ghi thẳng ngoại lệ hoặc tham số hàm vào RECON_SYS_EVENT_LOG không qua bộ lọc che bí mật và ngân sách kích thước**: Làm lộ mật khẩu/token trong bảng nhật ký sự kiện hoặc phình dung lượng DB khi xảy ra bão lỗi lặp lại. (Phòng tránh: Chạy bộ khử secret, cắt gọn stack trace theo ngân sách ký tự và gom nhóm sự cố trùng bằng `ERROR_FINGERPRINT` trong `ops_telemetry`.)
