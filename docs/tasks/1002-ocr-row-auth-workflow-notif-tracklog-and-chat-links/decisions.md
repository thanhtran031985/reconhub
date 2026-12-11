# Quyết định kỹ thuật — 1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links

1. **Ghi nhận liên thông tài liệu task liên quan**: Khi triển khai Task `1002`, đồng bộ cập nhật ghi chú liên quan tới `1002` vào các file tài liệu (`decisions.md`, `progress.md`, `checklist.md`) của các task gốc liên quan (`128`, `130`, `131`, `132`, `133`) bên cạnh bộ tài liệu của Task `1002` (giữ nguyên nguyên tắc không sửa ngược nội dung `task.md` đã đóng trừ khi bổ sung tham chiếu cần thiết).
2. **Bảo mật & Hiệu năng**:
   - Dùng chung helper kiểm quyền dòng chứng từ OCR giữa `app/services/ocr_studio.py` và `app/routes/file_routes.py`.
   - Phát thông báo đa kênh sau commit (`DB-002`) và chỉ render link an toàn (`/` không `//`, `http(s)://`) bằng `document.createElement("a")` + `textContent` trong `app/ui/assets/chat.js`.
