# Bộ Specs và ADR chuẩn 00 đến 07 cho dự án doanh nghiệp

- Mã: `STD_SPECS_ADR_00_07`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Tách tài liệu kỹ thuật thành 8 hồ sơ chuyên biệt (Tổng quan, Kiến trúc ADR, Schema DB, Engine, Luồng chạy, Services-Pages, Bảo mật-Vận hành, UI-Testing) giúp AI nạp đúng ngữ cảnh.

## Bộ 8 tài liệu Specs nguồn sự thật
- `00_overview.md`: Biên giới hệ thống, thuật ngữ nghiệp vụ, danh mục vai trò.
- `01_architecture_adr.md`: Quyết định kiến trúc (ADR) kèm lý do chọn và phương án loại bỏ.
- `02_database_schema.md`: Sơ đồ bảng, kiểu dữ liệu, ràng buộc duy nhất, chính sách migration.
- `03_engine_rules.md`: Thuật toán thuần, chuẩn hóa số/ngày, bảng chân lý trạng thái.
- `04_execution_lifecycle.md`: Hàng đợi bất đồng bộ, vòng đời job, chính sách giữ và xóa dữ liệu tạm.
- `05_services_pages.md`: Danh mục route, menu code, hợp đồng service và mã lỗi.
- `06_security_ops.md`: Xác thực, băm mật khẩu, mã hóa secret, audit log, sao lưu và vận hành.
- `07_ui_testing.md`: Quy chuẩn giao diện, golden test, integration test và E2E.

## Nguyên tắc Progressive Loading
Không nhồi toàn bộ specs vào một prompt. Mỗi task chỉ trỏ đúng 1-2 file spec liên quan.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Gộp toàn bộ kiến trúc vào một file đặc tả khổng lồ**: Làm loãng cửa sổ ngữ cảnh của AI và dễ phát sinh mâu thuẫn giữa phần đầu với phần cuối tài liệu. (Phòng tránh: Chia theo 8 miền trách nhiệm rõ ràng và ghi mọi thay đổi khác spec vào decisions.md.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Schema tài liệu bị lệch so với mã nguồn thực tế**: AI đọc tài liệu cũ và sinh truy vấn tới cột không còn tồn tại. (Phòng tránh: Dùng cơ chế introspect tự động sinh manifest schema từ mã nguồn và chặn CI khi lệch.)
