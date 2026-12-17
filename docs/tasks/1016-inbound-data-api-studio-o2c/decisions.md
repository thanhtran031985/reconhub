# Quyết định — 1016-inbound-data-api-studio-o2c

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-16 | Đặt màn hình `/inbound-apis` trong nhóm **Cấu hình (`CAU_HINH`)** với bố cục 3 Tab Fluent Compact + Master–Detail đồng bộ `/message-relay` | Giữ nhất quán trải nghiệm quản trị tích hợp, tái sử dụng `saved_view_toolbar`, Tabulator `Ẩn/hiện cột (k/N)` và Structured HTML Cards | Đăng ký menu `inbound_apis` trong `app/ui/menus.py` |
| 2026-12-16 | Thiết kế bộ mẫu Order-to-Cash dưới dạng Blueprint Registry khai báo thuần dữ liệu (cài đặt 1 chạm, idempotent) | Tránh hardcode nghiệp vụ O2C vào engine/UI và dễ mở rộng thêm các blueprint khác như P2P, Inventory | Tạo `app/services/inbound_api_blueprints.py` |

| 2026-12-16 | Đồng bộ đầy đủ chế độ `OAUTH2_CLIENT_CREDENTIALS` & cơ chế `Gửi thật qua FastAPI` thực thi server-side | Khớp 100% với động cơ Task 1015 đã nâng cấp OAuth2 Client Credentials và tuyệt đối không trả plain secret/`client_secret` về trình duyệt | Sub-tab Tổng quan & Auth, cURL 2 bước, `send_live_inbound_api_test` |

| 2026-12-16 | Bổ sung cả 2 bộ mẫu chuẩn **Order-to-Cash (O2C)** và **Procure-to-Pay (P2P)** trong Blueprint Registry (cài từng bộ hoặc cả 2) | Người dùng chốt dùng cả 2 quy trình nghiệp vụ thực tế làm mẫu chuẩn đầu tiên, kiểm chứng tính tổng quát của Registry không hardcode | `app/services/inbound_api_blueprints.py` & Modal Cài bộ mẫu |
| 2026-12-16 | Giới hạn nút **Gửi thật qua FastAPI** trên Tab Dry-Run chỉ cho riêng **`ADMIN`** | Kiểm soát chặt thao tác ghi dữ liệu thật từ màn mô phỏng, chặn `OPERATOR`/`TEMPLATE_OWNER`/`VIEWER` ở cả UI lẫn `_require_admin` server-side | `send_live_inbound_api_test` & Tab 2 `/inbound-apis` |

## Câu hỏi còn mở
_Không còn câu hỏi mở._
