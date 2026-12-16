# Dynamic Form Designer — Mở rộng Trường động CORE+EXT Không sửa Schema

- Mã: `SCR_DYNAMIC_FORM_DESIGNER`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Trình thiết kế trường mở rộng động (CORE+EXT) cho các thực thể nghiệp vụ mà không cần tạo migration DB mới, tự động tích hợp nút Mở rộng độc lập và ẩn/hiện cột `ext__*` trên bảng danh sách.

## 1. Mục tiêu và Phạm vi
Giúp doanh nghiệp tự bổ sung trường thông tin đặc thù (số hợp đồng, mã dự án, người duyệt phụ) vào màn hình chuẩn mà không phải sửa code.

## 2. Bố cục UX và Tính năng cốt lõi (`Entity Selector + 3-Pane Form Builder (Palette | Tab/Section Canvas | Field Properties)`)
- Chọn thực thể nghiệp vụ đã đăng ký (`RECON_DF_ENTITY`), quản lý các Tab/Section bố cục (`RECON_DF_LAYOUT`).
- Thêm trường mở rộng (`RECON_DF_FIELD`) với đa dạng kiểu nhập (Text, Number, Decimal, Date, Select từ Lookup, Checkbox), luật bắt buộc và độ rộng cột.
- Tách biệt rõ trường lõi CORE (không được xóa) và trường mở rộng EXT (lưu JSON có kiểm định schema).
- Tự động xuất hiện trên Modal chi tiết đủ 100% trường EXT và trong nút Ẩn/hiện cột trên bảng danh sách (`UI-006`).

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Mọi trường EXT sử dụng tiền tố ổn định `ext__<field_key>` khi trải phẳng lên lưới dữ liệu để không bao giờ va chạm cột lõi.
- Validate kiểu dữ liệu và giá trị bắt buộc của trường EXT ở tầng runtime trước khi lưu.
- Bảng CSDL chính: `RECON_DF_ENTITY, RECON_DF_FIELD, RECON_DF_LAYOUT`.
- Services liên quan: `app.services.perm`.

## 4. Phân quyền và Bảo mật
- Chỉ ADMIN được thiết kế cấu trúc Form; không cho phép định nghĩa công thức/biểu thức thực thi mã tùy ý.
- Sanitize `field_key` chỉ nhận `[a-z0-9_]` để chống injection vào JSON path hoặc khóa HTML.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `CAND-UI-005, DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Dynamic Form Designer — Mở rộng Trường động CORE+EXT Không sửa Schema

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Entity Selector + 3-Pane Form Builder (Palette | Tab/Section Canvas | Field Properties)`

## 1. Mục tiêu nghiệp vụ
Giúp doanh nghiệp tự bổ sung trường thông tin đặc thù (số hợp đồng, mã dự án, người duyệt phụ) vào màn hình chuẩn mà không phải sửa code.

## 2. Yêu cầu chức năng và luồng tương tác
- Chọn thực thể nghiệp vụ đã đăng ký (`RECON_DF_ENTITY`), quản lý các Tab/Section bố cục (`RECON_DF_LAYOUT`).
- Thêm trường mở rộng (`RECON_DF_FIELD`) với đa dạng kiểu nhập (Text, Number, Decimal, Date, Select từ Lookup, Checkbox), luật bắt buộc và độ rộng cột.
- Tách biệt rõ trường lõi CORE (không được xóa) và trường mở rộng EXT (lưu JSON có kiểm định schema).
- Tự động xuất hiện trên Modal chi tiết đủ 100% trường EXT và trong nút Ẩn/hiện cột trên bảng danh sách (`UI-006`).

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Mọi trường EXT sử dụng tiền tố ổn định `ext__<field_key>` khi trải phẳng lên lưới dữ liệu để không bao giờ va chạm cột lõi.
- Validate kiểu dữ liệu và giá trị bắt buộc của trường EXT ở tầng runtime trước khi lưu.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ ADMIN được thiết kế cấu trúc Form; không cho phép định nghĩa công thức/biểu thức thực thi mã tùy ý.
- Sanitize `field_key` chỉ nhận `[a-z0-9_]` để chống injection vào JSON path hoặc khóa HTML.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Đổi kiểu dữ liệu của trường EXT đang có dữ liệu thật từ Text sang Number**: Gây lỗi parse dữ liệu cũ khi người dùng mở bản ghi lịch sử. (Phòng tránh: Khóa đổi kiểu dữ liệu không tương thích khi trường đã có giá trị lưu trữ; hướng dẫn tạo trường mới và ẩn trường cũ.)
2. **[MEDIUM] Thiếu trường EXT trên Modal nhập liệu hoặc bị trộn lẫn vào giữa cột lõi trên bảng**: Người dùng không nhập đủ trường mở rộng hoặc mất định hướng trên lưới (`UI-006`). (Phòng tránh: Bắt buộc Modal hiển thị đủ 100% trường EXT đang bật và lưới luôn xếp Cột bảng trước, Cột mở rộng sau.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Dùng ID chuỗi tĩnh cho các nút thêm Tab/Field sinh động trên Canvas**: Phát sinh ReferenceError khi tải trang (`CAND-UI-005`). (Phòng tránh: Dùng 100% dictionary ID với `ALL` cho các phần tử động trên Canvas và Property Panel.)
2. **[HIGH] Cập nhật thuộc tính trường chỉ đổi state trên trình duyệt mà không ghi DB**: Mất toàn bộ thiết kế khi chuyển thực thể hoặc làm mới trang (`UI-011`). (Phòng tránh: Lưu nguyên tử cấu trúc Tab/Section/Field và đồng bộ lại Store ngay sau khi lưu thành công.)
