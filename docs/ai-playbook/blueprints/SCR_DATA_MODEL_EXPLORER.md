# Data Model Explorer — Tự động Quét Schema, Drift và Sơ đồ ER

- Mã: `SCR_DATA_MODEL_EXPLORER`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Màn hình chỉ đọc tự động giới thiệu toàn bộ cấu trúc CSDL theo phân hệ, kiểm tra độ lệch (Drift) giữa metadata code với DB thật, xem lịch sử thay đổi schema và sơ đồ quan hệ ER tương tác.

## 1. Mục tiêu và Phạm vi
Biến mô hình dữ liệu thành tài liệu sống luôn đồng bộ 100% với mã nguồn và phát hiện ngay mọi sai lệch migration.

## 2. Bố cục UX và Tính năng cốt lõi (`Read-Only Schema Catalog + Drift Checker + Interactive ER Diagram + History Timeline`)
- Duyệt toàn bộ bảng, cột, kiểu dữ liệu, PK, FK, Unique, Index và mô tả nghiệp vụ theo từng phân hệ.
- Nút Đồng bộ schema (check live drift) đối chiếu trực tiếp `schema-manifest.json` với CSDL đang chạy và báo rõ bảng/cột thừa thiếu.
- Sơ đồ ER trực quan theo phân hệ cho phép chọn bảng để tô sáng các quan hệ khóa ngoại liên kết.
- Tab Lịch sử tiến hóa schema đọc từ `schema-history.json` theo từng migration.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Nguồn sự thật đến từ `app/db/metadata.py` được introspect ra `docs/data-model/schema-manifest.json` và commit vào git.
- Trang tuyệt đối CHỈ ĐỌC (READ-ONLY): không cho sửa schema hay chạy DDL từ giao diện web.
- Bảng CSDL chính: `RECON_APP_SETTING`.
- Services liên quan: `app.services.data_model, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Chỉ cấp quyền xem cho ADMIN; không lộ dữ liệu nghiệp vụ trong bảng, chỉ hiển thị cấu trúc metadata.
- Chặn hoàn toàn thao tác sinh hoặc thực thi lệnh DDL từ web để bảo vệ toàn vẹn CSDL.
- Vai trò truy cập: `ADMIN`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Data Model Explorer — Tự động Quét Schema, Drift và Sơ đồ ER

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Read-Only Schema Catalog + Drift Checker + Interactive ER Diagram + History Timeline`

## 1. Mục tiêu nghiệp vụ
Biến mô hình dữ liệu thành tài liệu sống luôn đồng bộ 100% với mã nguồn và phát hiện ngay mọi sai lệch migration.

## 2. Yêu cầu chức năng và luồng tương tác
- Duyệt toàn bộ bảng, cột, kiểu dữ liệu, PK, FK, Unique, Index và mô tả nghiệp vụ theo từng phân hệ.
- Nút Đồng bộ schema (check live drift) đối chiếu trực tiếp `schema-manifest.json` với CSDL đang chạy và báo rõ bảng/cột thừa thiếu.
- Sơ đồ ER trực quan theo phân hệ cho phép chọn bảng để tô sáng các quan hệ khóa ngoại liên kết.
- Tab Lịch sử tiến hóa schema đọc từ `schema-history.json` theo từng migration.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Nguồn sự thật đến từ `app/db/metadata.py` được introspect ra `docs/data-model/schema-manifest.json` và commit vào git.
- Trang tuyệt đối CHỈ ĐỌC (READ-ONLY): không cho sửa schema hay chạy DDL từ giao diện web.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ cấp quyền xem cho ADMIN; không lộ dữ liệu nghiệp vụ trong bảng, chỉ hiển thị cấu trúc metadata.
- Chặn hoàn toàn thao tác sinh hoặc thực thi lệnh DDL từ web để bảo vệ toàn vẹn CSDL.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Quên chạy schema-introspect sau khi thêm bảng/cột mới ở task khác**: Tài liệu Data Model Explorer bị cũ, gây lệch thông tin cho cả đội kỹ thuật và AI. (Phòng tránh: Bắt buộc chạy `uv run poe schema-introspect --check` trong CI và quy trình đóng task.)
2. **[HIGH] Cho phép nút Đồng bộ tự động chạy ALTER TABLE sửa drift trên production**: Gây rủi ro mất dữ liệu nghiêm trọng nếu tự động thay đổi schema không qua kiểm duyệt. (Phòng tránh: Giữ trang Data Model 100% chỉ đọc; mọi chỉnh sửa schema chỉ đi qua Alembic migration có review.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Quét reflection trực tiếp toàn bộ DB trong mỗi lần mở trang**: Chậm nhiều giây đặc biệt khi chạy trên Oracle qua VPN. (Phòng tránh: Đọc tức thì từ manifest JSON đã sinh sẵn; chỉ chạy live inspection khi người dùng bấm Đồng bộ schema.)
2. **[MEDIUM] Vẽ sơ đồ ER tất cả 90+ bảng cùng một lúc trên một canvas**: Sơ đồ rối chữ chồng lên nhau, không thể đọc được. (Phòng tránh: Mặc định lọc sơ đồ ER theo từng phân hệ nghiệp vụ và cho phép thu gọn/phóng to.)
