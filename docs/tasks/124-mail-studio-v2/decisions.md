# Quyết định — 124-mail-studio-v2

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-08 | Không thay đổi schema vật lý DB, nâng cấp `DESIGN_JSON` lên `schemaVersion: 2` (tương thích ngược `v1`) và kích hoạt bảng `RECON_MAIL_RULE_BINDING` sẵn có | Ba bảng `RECON_MAIL_TEMPLATE`, `RECON_MAIL_TPL_VERSION`, `RECON_MAIL_RULE_BINDING` đã có đủ trường cần thiết; tránh phát sinh migration thừa và giữ tương thích 100% dữ liệu cũ | Không đổi ERD `/data-model`, tận dụng trọn vẹn bảng `RECON_MAIL_RULE_BINDING` |
| 2026-12-08 | Dùng `<iframe srcDoc>` hiển thị trực tiếp đầu ra của `render_html_email` ở chế độ Xem trước và bỏ thanh header xám trên từng block ở chế độ Chỉnh sửa | Triệt tiêu sai lệch giữa 2 bộ render (Dash vs HTML Table), ngăn Dark Mode của ứng dụng mẹ làm biến dạng màu bên trong email, và loại bỏ hiệu ứng "hộp trong hộp" rối mắt | Cải thiện trực tiếp trải nghiệm `/mail-template-studio` theo hướng Stripo/Linear |
| 2026-12-08 | Giữ lại các hàm service cũ của `app/services/email_template.py` cho test hồi quy nhưng chuyển 100% luồng gửi mail runtime qua `mail_dispatcher` và đặt banner điều hướng trên `/settings` | Tránh phá vỡ các unit test bảo mật/RBAC cũ đang kiểm tra `email_template` nhưng đảm bảo vận hành thực tế thống nhất về 1 nguồn Mail Template Studio duy nhất | Đồng nhất hành vi gửi mail toàn hệ thống |

## Câu hỏi còn mở
- Không có.
