# Quyết định — 1016-inbound-data-api-studio-o2c

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-16 | Đặt màn hình `/inbound-apis` trong nhóm **Cấu hình (`CAU_HINH`)** với bố cục 3 Tab Fluent Compact + Master–Detail đồng bộ `/message-relay` | Giữ nhất quán trải nghiệm quản trị tích hợp, tái sử dụng `saved_view_toolbar`, Tabulator `Ẩn/hiện cột (k/N)` và Structured HTML Cards | Đăng ký menu `inbound_apis` trong `app/ui/menus.py` |
| 2026-12-16 | Thiết kế bộ mẫu Order-to-Cash dưới dạng Blueprint Registry khai báo thuần dữ liệu (cài đặt 1 chạm, idempotent) | Tránh hardcode nghiệp vụ O2C vào engine/UI và dễ mở rộng thêm các blueprint khác như P2P, Inventory | Tạo `app/services/inbound_api_blueprints.py` |

## Câu hỏi còn mở
- Có cần đính kèm thêm bộ mẫu thứ 2 (P2P) ngay trong task 1016 hay giữ O2C làm mẫu chuẩn đầu tiên?
- Quyền bấm nút **Gửi thật qua FastAPI** trên Tab Dry-Run: cấp cho `ADMIN` + `OPERATOR` hay chỉ `ADMIN`?
