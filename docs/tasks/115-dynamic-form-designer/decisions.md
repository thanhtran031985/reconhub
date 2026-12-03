# Quyết định — 115-dynamic-form-designer

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-03 | Đặt tên bảng `RECON_DF_ENTITY`, `RECON_DF_FIELD`, `RECON_DF_LAYOUT` và dùng SQLAlchemy Core qua `app/db/dialect.py` | Đồng bộ quy ước đặt tên bảng `RECON_*` của ReconHub và đảm bảo chạy được trên cả SQLite lẫn Oracle (thay vì DDL/PRAGMA thuần SQLite trong prompt tham khảo) | `app/db/metadata.py`, `migrations/versions/0023_dynamic_form.py` |
| 2026-12-03 | Tích hợp Modal Kiểm tra Attach Form ngay trong Form Designer (`/form-designer`) thay vì sửa sẵn page `/report-lovs` hoặc `/data-sources` | Đáp ứng yêu cầu kiểm chứng cơ chế attach form/modal trong task này, giữ nguyên các page nghiệp vụ cho task riêng | `app/ui/pages/form_designer.py`, `app/ui/components/dynamic_form_modal.py` |

## Câu hỏi còn mở
- Sau task 115, task kế tiếp sẽ attach Dynamic Form vào page nào trước (`/report-lovs`, `/data-sources`, hay thêm phần "Thông tin bổ sung" ở page khác)?
