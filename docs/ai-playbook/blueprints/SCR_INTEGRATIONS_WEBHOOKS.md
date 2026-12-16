# Luồng Tích hợp REST API, Webhook Inbound/Outbound và Visual JSON Mapper

- Mã: `SCR_INTEGRATIONS_WEBHOOKS`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Cấu hình kết nối REST API đối tác, luồng kéo dữ liệu kèm trình ánh xạ JSON trực quan vào Dataset, cổng nhận Webhook ký HMAC và hàng đợi đẩy Webhook Outbox có thử lại tự động.

## 1. Mục tiêu và Phạm vi
Kết nối tự động hai chiều giữa ứng dụng với các hệ thống vệ tinh bằng cấu hình không cần viết code mới.

## 2. Bố cục UX và Tính năng cốt lõi (`Multi-Tab Integration Hub + Visual JSON Path Mapper + Delivery Logs`)
- Quản trị API Connector (Base URL, Auth header/Bearer/Basic mã hóa Fernet, timeout, retry).
- Thiết kế Integration Flow: chọn method, endpoint, query/body tùy biến nguyên vẹn, chạy thử mẫu JSON và ánh xạ trực quan JSONPath sang cột Dataset đích.
- Quản trị Inbound Webhook Endpoint (khóa bí mật xác thực chữ ký HMAC, chống phát lại, hộp thư Inbox).
- Quản trị Outbound Webhook Subscription (đăng ký sự kiện, hàng đợi Outbox, theo dõi nhật ký gửi và bấm gửi lại).

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Giữ nguyên vẹn payload và query REST API người dùng khai báo, tuyệt đối không tự chèn tham số mặc định (`API-001`).
- Mọi request/response log phải che sạch Authorization header và token bí mật trước khi lưu DB.
- Bảng CSDL chính: `RECON_API_CONNECTOR, RECON_INTEGRATION_FLOW, RECON_FLOW_REQUEST_LOG, RECON_WEBHOOK_ENDPOINT, RECON_WEBHOOK_INBOX, RECON_WEBHOOK_SUBSCRIPTION, RECON_WEBHOOK_OUTBOX`.
- Services liên quan: `app.services.api_connector, app.services.dataset, app.services.integration_flow, app.services.perm, app.services.report, app.services.webhook_inbound, app.services.webhook_outbound`.

## 4. Phân quyền và Bảo mật
- Chặn SSRF đối với URL nội bộ/metadata cloud theo danh sách cho phép; xác thực HMAC thời gian hằng cho Inbound Webhook.
- Khóa sửa/xóa Connector hoặc Flow đang ở trạng thái kích hoạt (`SEC-001`).
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `API-001, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Luồng Tích hợp REST API, Webhook Inbound/Outbound và Visual JSON Mapper

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Multi-Tab Integration Hub + Visual JSON Path Mapper + Delivery Logs`

## 1. Mục tiêu nghiệp vụ
Kết nối tự động hai chiều giữa ứng dụng với các hệ thống vệ tinh bằng cấu hình không cần viết code mới.

## 2. Yêu cầu chức năng và luồng tương tác
- Quản trị API Connector (Base URL, Auth header/Bearer/Basic mã hóa Fernet, timeout, retry).
- Thiết kế Integration Flow: chọn method, endpoint, query/body tùy biến nguyên vẹn, chạy thử mẫu JSON và ánh xạ trực quan JSONPath sang cột Dataset đích.
- Quản trị Inbound Webhook Endpoint (khóa bí mật xác thực chữ ký HMAC, chống phát lại, hộp thư Inbox).
- Quản trị Outbound Webhook Subscription (đăng ký sự kiện, hàng đợi Outbox, theo dõi nhật ký gửi và bấm gửi lại).

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Giữ nguyên vẹn payload và query REST API người dùng khai báo, tuyệt đối không tự chèn tham số mặc định (`API-001`).
- Mọi request/response log phải che sạch Authorization header và token bí mật trước khi lưu DB.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chặn SSRF đối với URL nội bộ/metadata cloud theo danh sách cho phép; xác thực HMAC thời gian hằng cho Inbound Webhook.
- Khóa sửa/xóa Connector hoặc Flow đang ở trạng thái kích hoạt (`SEC-001`).
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Hệ thống tự chèn tham số phân trang page_size hoặc limit vào API đối tác**: Nhiều API đối tác từ chối hoặc đổi cấu trúc phản hồi khi nhận tham số lạ (`API-001`). (Phòng tránh: Truyền nguyên trạng query và body theo đúng cấu hình người dùng; chỉ thêm tham số phân trang khi người dùng bật cấu hình tường minh.)
2. **[HIGH] Xử lý trùng sự kiện khi đối tác gửi lại cùng một Webhook**: Tạo dữ liệu nhân đôi trong Dataset hoặc kích hoạt trùng quy trình nghiệp vụ. (Phòng tránh: Dùng khóa idempotency theo header sự kiện hoặc hash payload trong `RECON_WEBHOOK_INBOX`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Ghi nguyên header Authorization hoặc API key vào bảng RECON_FLOW_REQUEST_LOG**: Làm lộ bí mật đối tác cho bất kỳ ai có quyền xem nhật ký tích hợp. (Phòng tránh: Chạy bộ lọc redaction trên toàn bộ headers và body trước khi ghi log.)
2. **[HIGH] Đẩy Outbound Webhook đồng bộ ngay trong request người dùng**: Đối tác phản hồi chậm sẽ làm treo toàn bộ thao tác lưu nghiệp vụ chính. (Phòng tránh: Ghi sự kiện vào bảng `RECON_WEBHOOK_OUTBOX` trong cùng transaction rồi giao cho Worker gửi và retry theo backoff.)
