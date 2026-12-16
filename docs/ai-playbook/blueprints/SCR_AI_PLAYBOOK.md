# Kho Tri thức AI Engineering Playbook, Screen Blueprints và Xuất gói Đa-AI

- Mã: `SCR_AI_PLAYBOOK`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Kho tri thức chuẩn hóa cách xây dựng dự án phần mềm bằng AI theo 3 tầng UNIVERSAL/STACK_PACK/PROJECT_LOCAL, quản lý Hồ sơ Màn hình kèm Cảnh báo Lỗi, sinh Prompt Đa-Stack và đóng gói Starter Kit chuẩn cho 5 hệ AI.

## 1. Mục tiêu và Phạm vi
Tích lũy và tái sử dụng toàn bộ kỷ luật kỹ thuật, bài học thực chiến và hồ sơ màn hình sang mọi dự án mới chỉ bằng một lượt đóng gói.

## 2. Bố cục UX và Tính năng cốt lõi (`Segmented Hub + Master Tabulator + 3-Tab Detail (Pitfalls | Stack Prompt Builder | Cross-AI Preview)`)
- Chuyển nhanh 2 phân khu: Khung Chuẩn Dự Án (8 trụ cột) và Thư viện Màn hình Thực chiến (Screen Blueprints) kèm cảnh báo Screen Drift.
- Tab 1: Xem hồ sơ kiến trúc, route/bảng/bài học liên kết và 2 khung Cảnh báo Lỗi Nghiệp vụ và Kỹ thuật tách biệt.
- Tab 2: Trình sinh Prompt Đa-Stack cho phép chọn Tech Stack đích, điền biến mẫu và sao chép Prompt có tự động nhúng danh sách Cảnh báo Lỗi.
- Tab 3: Xem trước cấu hình biên dịch cho 5 hệ AI (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules/*.mdc`, Copilot, Windsurf/Cline) và lịch sử phiên bản có khôi phục.
- Đồng bộ tự động từ Repo (không ghi đè phần người dùng chỉnh sửa), Nhập/Gộp gói `kb-bundle.json` đa dự án và Đóng gói `.zip` kèm `kb-explorer.html` offline.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Khóa duy nhất `(PROJECT_CODE, CODE)`, hỗ trợ thăng hạng từ `PROJECT_LOCAL` lên `STACK_PACK` hoặc `UNIVERSAL`.
- Mỗi lần sửa tạo bản chụp `RECON_KB_ITEM_REVISION` và tăng `ITEM_VERSION` kèm khóa lạc quan `ROW_VERSION`.
- Bảng CSDL chính: `RECON_KB_PROJECT, RECON_KB_ITEM, RECON_KB_ITEM_REVISION`.
- Services liên quan: `app.services.ai_playbook, app.services.perm`.

## 4. Phân quyền và Bảo mật
- ADMIN và TEMPLATE_OWNER được xem, sinh Prompt và tải gói; chỉ ADMIN được tạo, sửa, xóa, thăng hạng, đồng bộ và nhập gói.
- Escape toàn bộ nội dung HTML trong `kb-explorer.html` xuất ra và quét chặn bí mật khi nhập gói `kb-bundle.json`.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Kho Tri thức AI Engineering Playbook, Screen Blueprints và Xuất gói Đa-AI

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Segmented Hub + Master Tabulator + 3-Tab Detail (Pitfalls | Stack Prompt Builder | Cross-AI Preview)`

## 1. Mục tiêu nghiệp vụ
Tích lũy và tái sử dụng toàn bộ kỷ luật kỹ thuật, bài học thực chiến và hồ sơ màn hình sang mọi dự án mới chỉ bằng một lượt đóng gói.

## 2. Yêu cầu chức năng và luồng tương tác
- Chuyển nhanh 2 phân khu: Khung Chuẩn Dự Án (8 trụ cột) và Thư viện Màn hình Thực chiến (Screen Blueprints) kèm cảnh báo Screen Drift.
- Tab 1: Xem hồ sơ kiến trúc, route/bảng/bài học liên kết và 2 khung Cảnh báo Lỗi Nghiệp vụ và Kỹ thuật tách biệt.
- Tab 2: Trình sinh Prompt Đa-Stack cho phép chọn Tech Stack đích, điền biến mẫu và sao chép Prompt có tự động nhúng danh sách Cảnh báo Lỗi.
- Tab 3: Xem trước cấu hình biên dịch cho 5 hệ AI (`AGENTS.md`, `CLAUDE.md`, `.cursor/rules/*.mdc`, Copilot, Windsurf/Cline) và lịch sử phiên bản có khôi phục.
- Đồng bộ tự động từ Repo (không ghi đè phần người dùng chỉnh sửa), Nhập/Gộp gói `kb-bundle.json` đa dự án và Đóng gói `.zip` kèm `kb-explorer.html` offline.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Khóa duy nhất `(PROJECT_CODE, CODE)`, hỗ trợ thăng hạng từ `PROJECT_LOCAL` lên `STACK_PACK` hoặc `UNIVERSAL`.
- Mỗi lần sửa tạo bản chụp `RECON_KB_ITEM_REVISION` và tăng `ITEM_VERSION` kèm khóa lạc quan `ROW_VERSION`.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- ADMIN và TEMPLATE_OWNER được xem, sinh Prompt và tải gói; chỉ ADMIN được tạo, sửa, xóa, thăng hạng, đồng bộ và nhập gói.
- Escape toàn bộ nội dung HTML trong `kb-explorer.html` xuất ra và quét chặn bí mật khi nhập gói `kb-bundle.json`.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Đồng bộ tự động từ mã nguồn ghi đè mất Cảnh báo Lỗi và Prompt do đội kỹ thuật đã tinh chỉnh**: Làm mất toàn bộ tri thức thực chiến quý giá sau mỗi lần bấm Đồng bộ Repo. (Phòng tránh: Đồng bộ chỉ cập nhật trường metadata tĩnh tự quét (routes, services, related_lessons) và thêm màn mới, bảo toàn 100% nội dung đã chỉnh sửa.)
2. **[MEDIUM] Xuất gói dự án mới mang theo các mục PROJECT_LOCAL đặc thù của dự án cũ**: Gây nhiễu ngữ cảnh AI ở dự án mới vì chứa tên bảng và nghiệp vụ không liên quan. (Phòng tránh: Mặc định gói xuất chỉ gồm UNIVERSAL + Stack Pack đã chọn; chỉ đính kèm Screen Blueprint tham chiếu khi người dùng chọn rõ.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Dùng innerHTML thô khi hiển thị Prompt hoặc Markdown trong kb-explorer.html offline**: Phát sinh lỗ hổng XSS khi nội dung Prompt chứa thẻ `<script>` hoặc chuỗi HTML ví dụ. (Phòng tránh: Escape 100% ký tự đặc biệt HTML và gắn nội dung bằng `textContent` trong cả Web UI lẫn file tĩnh xuất ra.)
2. **[MEDIUM] Tách thanh nút Đồng bộ / Nhập gói / Thêm mục / Đóng gói thành nhiều hàng gây chật màn hình**: Vi phạm chuẩn toolbar gọn 1 hàng (`UI-014`) và làm hẹp bảng Master ở 1366x768. (Phòng tránh: Gom toàn bộ cụm nút trên 1 hàng duy nhất phân nhóm bằng dấu `|` và khóa cuộn độc lập 2 cột bằng `minmax(0, 1fr)`.)
