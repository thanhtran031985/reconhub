# Report Studio — Thiết kế Biểu đồ, Bảng và Tham số trên Semantic Model

- Mã: `SCR_REPORT_STUDIO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Môi trường thiết kế báo cáo tự phục vụ trên nền Semantic Model: lắp ghép bảng dữ liệu, biểu đồ cột/đường/tròn, cấu hình bộ lọc tham số dùng Shared LOV, xem trước tức thì và xuất bản sang Trung tâm Báo cáo.

## 1. Mục tiêu và Phạm vi
Cho phép tạo nhanh báo cáo phân tích đa góc nhìn với truy vấn SQL tự sinh an toàn mà không cần viết mã.

## 2. Bố cục UX và Tính năng cốt lõi (`Studio Center + 3-Pane Visual Designer (Field Tree | Live Canvas | Properties & Params)`)
- Trung tâm quản lý danh sách báo cáo Studio: tạo mới từ Semantic Model, nhân bản, phân nhóm và xuất bản.
- Trình thiết kế 3 vùng: cây trường dữ liệu & Measure bên trái, khung hiển thị trực tiếp (bảng/biểu đồ) ở giữa và thuộc tính định dạng/bộ lọc bên phải.
- Gắn tham số lọc kết nối Thư viện LOV dùng chung, hỗ trợ chọn đơn, chọn nhiều rời rạc và khoảng thời gian.
- Chạy xem trước nhanh có giới hạn dòng bảo vệ và xuất bản sang màn hình người dùng cuối.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Bóc tách cấu hình từng visual (`RECON_RPT_VISUAL`, `RECON_RPT_VISUAL_FIELD`) và sinh truy vấn động qua `semantic_query`.
- Phân biệt tuyệt đối giá trị MultiSelect (toán tử `IN`) với kiểu khoảng từ-đến (`BETWEEN`) (`CAND-UI-003`).
- Bảng CSDL chính: `RECON_REPORT, RECON_RPT_VISUAL, RECON_RPT_VISUAL_FIELD, RECON_RPT_PARAM, RECON_RPT_MODEL`.
- Services liên quan: `app.services.perm, app.services.report_center_export, app.services.report_param, app.services.report_studio, app.services.semantic_model, app.services.semantic_query, app.services.shared_lov`.

## 4. Phân quyền và Bảo mật
- Mọi truy vấn xem trước đều áp dụng đầy đủ luật RLS của Semantic Model và giới hạn timeout.
- Kiểm quyền `report_studio` ở Service; không cho xuất bản báo cáo khi có visual lỗi cấu hình.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `CAND-SQL-001, CAND-UI-003, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Report Studio — Thiết kế Biểu đồ, Bảng và Tham số trên Semantic Model

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Studio Center + 3-Pane Visual Designer (Field Tree | Live Canvas | Properties & Params)`

## 1. Mục tiêu nghiệp vụ
Cho phép tạo nhanh báo cáo phân tích đa góc nhìn với truy vấn SQL tự sinh an toàn mà không cần viết mã.

## 2. Yêu cầu chức năng và luồng tương tác
- Trung tâm quản lý danh sách báo cáo Studio: tạo mới từ Semantic Model, nhân bản, phân nhóm và xuất bản.
- Trình thiết kế 3 vùng: cây trường dữ liệu & Measure bên trái, khung hiển thị trực tiếp (bảng/biểu đồ) ở giữa và thuộc tính định dạng/bộ lọc bên phải.
- Gắn tham số lọc kết nối Thư viện LOV dùng chung, hỗ trợ chọn đơn, chọn nhiều rời rạc và khoảng thời gian.
- Chạy xem trước nhanh có giới hạn dòng bảo vệ và xuất bản sang màn hình người dùng cuối.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Bóc tách cấu hình từng visual (`RECON_RPT_VISUAL`, `RECON_RPT_VISUAL_FIELD`) và sinh truy vấn động qua `semantic_query`.
- Phân biệt tuyệt đối giá trị MultiSelect (toán tử `IN`) với kiểu khoảng từ-đến (`BETWEEN`) (`CAND-UI-003`).
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Mọi truy vấn xem trước đều áp dụng đầy đủ luật RLS của Semantic Model và giới hạn timeout.
- Kiểm quyền `report_studio` ở Service; không cho xuất bản báo cáo khi có visual lỗi cấu hình.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Ép nhầm 2 giá trị chọn từ MultiSelect thành khoảng BETWEEN**: Chọn 2 mã đơn vị rời rạc lại kéo cả các đơn vị nằm giữa theo thứ tự chữ cái (`CAND-UI-003`). (Phòng tránh: Giữ nguyên ngữ nghĩa tập rời rạc `IN` cho MultiSelect và dùng cặp trường riêng cho kiểu Range.)
2. **[HIGH] Cắt cụt dữ liệu khi chạy báo cáo thật do dùng chung giới hạn dòng xem trước**: Báo cáo xuất Excel cho lãnh đạo bị thiếu dòng mà không có cảnh báo (`CAND-SQL-001`). (Phòng tránh: Tách riêng tham số giới hạn preview và nhánh thực thi đầy đủ cho chế độ chạy/xuất.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Re-render toàn bộ cây cấu hình khi chỉ đổi tiêu đề 1 visual**: Gây giật giao diện và mất vị trí cuộn của panel thuộc tính (`UI-015`). (Phòng tránh: Tách callback cập nhật thuộc tính nhẹ khỏi callback chạy lại truy vấn dữ liệu.)
2. **[HIGH] Lưu thuộc tính visual trên Store mà không ghi đồng bộ xuống DB khi đóng modal cấu trúc con**: Tải lại trang bị mất toàn bộ cấu hình cột vừa sửa (`UI-011`). (Phòng tránh: Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ lại Store tức thì.)
