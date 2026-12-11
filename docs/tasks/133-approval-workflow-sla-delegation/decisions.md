# Quyết định — 133-approval-workflow-sla-delegation

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-10 | Chỉ cho phép ủy quyền trực tiếp 1 tầng (`FROM_USER → TO_USER`) và luôn kiểm tra lại Maker–Checker trên từng hồ sơ cụ thể | Ngăn vòng lặp ủy quyền bắc cầu khó kiểm toán và đảm bảo người trình không thể nhận ủy quyền ngược để tự duyệt hồ sơ của mình | Bảng `RECON_APPROVAL_DELEGATION` + cột `DELEGATED_FROM_USER_ID` trên `RECON_APPROVAL_STEP_TASK` |
| 2026-12-10 | Tách Entity Approval Adapter Registry và tích hợp ngay cho phân hệ `ISSUE` (`/issues`) ngoài `OCR_DOC` | Chứng minh tính tái sử dụng thực tế của kiến trúc đa phân hệ trên cùng trang `/approval-workflows` và cùng component sơ đồ `approval_flow_diagram.py` | Liên kết `APPROVAL_INSTANCE_ID` trên `RECON_ISSUE` |

## Câu hỏi còn mở
- Khung giờ làm việc mặc định cho SLA `BUSINESS_HOURS` đặt là `08:00–17:30` (Thứ 2–Thứ 6, giờ Việt Nam), cho phép cấu hình qua biến môi trường / cài đặt hệ thống.

- **2026-12-11 (Cập nhật chéo từ Task 1002)**: Nhật ký gửi Notification đa kênh (`RECON_APPROVAL_NOTIF_LOG`) và kiểm quyền instance theo ủy quyền (`RECON_APPROVAL_DELEGATION`) được nối đồng bộ vào `track_log` và phân quyền dòng chứng từ OCR.
