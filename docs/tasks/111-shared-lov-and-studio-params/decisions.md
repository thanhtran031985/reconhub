# Quyết định — 111-shared-lov-and-studio-params

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-02 | Thiết kế Shared LOV tham chiếu động kiểu Oracle APEX (`LOV_TYPE = 'SHARED'`, `SHARED_LOV_ID`) thay vì copy snapshot vào từng tham số | Sửa danh sách dùng chung (VD thêm chi nhánh/sửa SQL) cập nhật đồng loạt cho mọi báo cáo đang dùng; vẫn giữ loại Local (`STATIC`/`SQL`/`LOOKUP`) khi cần cấu hình riêng | `RECON_RPT_SHARED_LOV`, `RECON_RPT_PARAM_LOV`, `report_param.py` |
| 2026-12-02 | Trong `/report-studio/<id>`, giữ tab `Bộ lọc báo cáo` gọn và mở Modal lớn 2 cột Master–Detail giống `/report-admin/11` để cấu hình Tham số, Canvas 12 cột & LOV | Panel phải của Report Studio chỉ rộng ~360px, không đủ chỗ cho bảng tham số + canvas 12 cột + Setup LOV | `app/ui/pages/report_studio.py` |

## Câu hỏi còn mở
- Không có.
