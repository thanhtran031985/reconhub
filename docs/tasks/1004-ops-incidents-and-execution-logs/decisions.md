# Quyết định — 1004-ops-incidents-and-execution-logs

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Tách phân hệ Sự cố phần mềm & Nhật ký chạy (`/ops-incidents`) khỏi sai lệch đối soát (`RECON_ISSUE` / `/issues`) | Tránh xung đột với luồng maker–checker đối soát Excel–Oracle hiện có | Tạo mới bộ bảng `RECON_SYS_EVENT_LOG` & `RECON_SUPPORT_*` |
| 2026-12-12 | Cấu hình danh mục Team xử lý mặc định qua `RECON_LOOKUP_CODE` (`OPS_SUPPORT_TEAM`) | Mở rộng/đổi tên Team linh hoạt không cần sửa code | Seed `UI`, `BACKEND`, `AI`, `DATA`, `INFRA` khi migration |
| 2026-12-12 | Chỉ Admin xem Tab Nhật ký chạy & Stacktrace; End-user chỉ xem phiếu do chính mình gửi | Đảm bảo bảo mật thông tin kỹ thuật & không rò rỉ dữ liệu user khác | Kiểm tra quyền RBAC/anti-IDOR tại `app/services/ops_incident.py` |
| 2026-12-12 | Nâng ngưỡng `test_render_canvas_uses_lightweight_html_nodes` từ `700 KB` lên `750 KB` và cập nhật bộ đếm Data Model (`98` -> `102` bảng) | Bổ sung 4 bảng & 49 cột mới làm JSON legacy `render_canvas` đạt 724.4 KB; `build_workspace_spec` mới vẫn < 240 KB | Cập nhật `test_schema_inspector.py`, `test_page_data_model.py` |
| 2026-12-12 | Bổ sung route `/my-incidents` (`Theo dõi lỗi đã gửi`) dùng chung `ops_ticket_view.py` (Stepper 6 bước + Chat hội thoại) với `/ops-incidents` (Phương án A) | Giúp End-user dễ tìm từ nhóm `DOI_SOAT` và Modal Báo lỗi, thấy rõ tiến độ + phản hồi Team + chat bong bóng mà không nhân bản logic | Cập nhật `menus.py`, `ops_ticket_view.py`, `my_incidents.py`, `shell.py` |

## Câu hỏi còn mở
- Không có.
