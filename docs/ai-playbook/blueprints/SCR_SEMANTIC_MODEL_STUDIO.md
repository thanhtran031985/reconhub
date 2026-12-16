# Semantic Model Studio — Thiết kế Bảng, Quan hệ, Measure và RLS

- Mã: `SCR_SEMANTIC_MODEL_STUDIO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Xây dựng tầng ngữ nghĩa (Semantic Layer) trên nguồn Oracle/Dataset: chọn bảng, định nghĩa quan hệ JOIN, khai báo trường hiển thị, công thức Measure, luật bảo mật dòng RLS và kiểm định mô hình trước khi phát hành.

## 1. Mục tiêu và Phạm vi
Chuẩn hóa định nghĩa nghiệp vụ dùng chung cho mọi báo cáo tự phục vụ mà không để người làm báo cáo phải viết lại SQL thô.

## 2. Bố cục UX và Tính năng cốt lõi (`Catalog + 3-Pane Modeling Studio (Tables/Fields | Relationships/Measures | Validation & RLS)`)
- Danh mục Semantic Model có tìm kiếm, nhân bản, xuất/nhập và quản lý phiên bản phát hành.
- Nạp tự động metadata bảng/cột từ Data Source hoặc Dataset, đặt nhãn thân thiện và định dạng hiển thị.
- Khai báo quan hệ JOIN giữa các bảng (1-N, N-1, hướng lọc), phát hiện vòng lặp quan hệ và bảng cô lập.
- Định nghĩa Measure tổng hợp (SUM, COUNT, DISTINCT, biểu thức an toàn) và luật bảo mật theo dòng (Row-Level Security).
- Nút Kiểm định mô hình (Validate) phát hiện lỗi quan hệ, trùng tên cột hoặc công thức sai trước khi publish.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi biểu thức Measure và RLS chỉ chấp nhận định danh đã đăng ký trong mô hình, sinh SQL hoàn toàn có tham số ràng buộc.
- Lưu bản chụp bất biến vào `RECON_RPT_MODEL_VER` mỗi khi phát hành để báo cáo đang dùng không bị vỡ đột ngột.
- Bảng CSDL chính: `RECON_RPT_MODEL, RECON_RPT_MODEL_TABLE, RECON_RPT_MODEL_FIELD, RECON_RPT_MODEL_REL, RECON_RPT_MODEL_MEASURE, RECON_RPT_MODEL_RLS, RECON_RPT_MODEL_VER`.
- Services liên quan: `app.services.data_source, app.services.perm, app.services.report_center_export, app.services.semantic_model, app.services.semantic_model_validate`.

## 4. Phân quyền và Bảo mật
- Luật RLS được cưỡng chế tự động tại tầng biên dịch truy vấn (`semantic_query`), người xem báo cáo không thể tắt RLS.
- Kiểm quyền `report_model` ở Service cho mọi thao tác thay đổi cấu trúc và phát hành.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `CAND-SQL-001, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Semantic Model Studio — Thiết kế Bảng, Quan hệ, Measure và RLS

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Catalog + 3-Pane Modeling Studio (Tables/Fields | Relationships/Measures | Validation & RLS)`

## 1. Mục tiêu nghiệp vụ
Chuẩn hóa định nghĩa nghiệp vụ dùng chung cho mọi báo cáo tự phục vụ mà không để người làm báo cáo phải viết lại SQL thô.

## 2. Yêu cầu chức năng và luồng tương tác
- Danh mục Semantic Model có tìm kiếm, nhân bản, xuất/nhập và quản lý phiên bản phát hành.
- Nạp tự động metadata bảng/cột từ Data Source hoặc Dataset, đặt nhãn thân thiện và định dạng hiển thị.
- Khai báo quan hệ JOIN giữa các bảng (1-N, N-1, hướng lọc), phát hiện vòng lặp quan hệ và bảng cô lập.
- Định nghĩa Measure tổng hợp (SUM, COUNT, DISTINCT, biểu thức an toàn) và luật bảo mật theo dòng (Row-Level Security).
- Nút Kiểm định mô hình (Validate) phát hiện lỗi quan hệ, trùng tên cột hoặc công thức sai trước khi publish.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi biểu thức Measure và RLS chỉ chấp nhận định danh đã đăng ký trong mô hình, sinh SQL hoàn toàn có tham số ràng buộc.
- Lưu bản chụp bất biến vào `RECON_RPT_MODEL_VER` mỗi khi phát hành để báo cáo đang dùng không bị vỡ đột ngột.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Luật RLS được cưỡng chế tự động tại tầng biên dịch truy vấn (`semantic_query`), người xem báo cáo không thể tắt RLS.
- Kiểm quyền `report_model` ở Service cho mọi thao tác thay đổi cấu trúc và phát hành.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tạo vòng lặp quan hệ JOIN hoặc đường dẫn mơ hồ giữa hai bảng Fact/Dimension**: Gây nhân bản dòng (fan-out) làm tổng doanh thu hoặc số lượng bị tăng gấp nhiều lần. (Phòng tránh: Chạy bộ kiểm định đồ thị quan hệ (`semantic_model_validate`) chặn chu trình và đường JOIN mơ hồ trước khi phát hành.)
2. **[HIGH] Xóa hoặc đổi tên cột trong Model đang được nhiều Report Studio sử dụng**: Làm hỏng hàng loạt báo cáo đã bàn giao cho người dùng cuối. (Phòng tránh: Kiểm tra tham chiếu báo cáo trước khi xóa trường và yêu cầu phát hành phiên bản mới có cảnh báo ảnh hưởng.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Quét lại toàn bộ catalog Oracle mỗi lần người dùng bấm chuyển tab trong Studio**: Chậm nặng khi kết nối Oracle qua VPN. (Phòng tránh: Cache danh sách bảng/cột theo Data Source và chỉ làm mới khi người dùng bấm nút Đồng bộ metadata.)
2. **[HIGH] Trộn giới hạn xem trước (PREVIEW_MAX_ROWS) vào nhánh biên dịch SQL chạy thật**: Làm báo cáo xuất thật bị cắt cụt dữ liệu (`CAND-SQL-001`). (Phòng tránh: Tách rạch ròi cờ `for_run / unpaged` khỏi chế độ preview.)
