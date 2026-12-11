# Checklist kiểm thử — 1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links

Mục đích: Kiểm thử phân quyền dữ liệu OCR theo user, nhật ký gửi Notification đa kênh trong Track Log Workflow, click link an toàn trong Chat nội bộ và 100% action UI liên quan.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Row-level auth OCR (`list_ocr_docs`, `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel`) | `ADMIN` thấy tất cả; user chỉ thấy/sửa/export chứng từ của mình (`CREATED_BY`) hoặc đang được phân công duyệt / ủy quyền hợp lệ; user khác nhận `FORBIDDEN` | ✅ |
| **TC-FN-02** | Download routes `/download/ocr-doc/<id>` & `/download/ocr-export/<id>` | Chặn `403` khi user không có quyền trên chứng từ đó; cho phép đúng chủ sở hữu / người duyệt / `ADMIN` | ✅ |
| **TC-FN-03** | Track Log chứa nhật ký gửi Notification đa kênh | Ghi nhận đủ `IN_APP`, `EMAIL`, `CHAT` (kênh, người nhận, trạng thái thành công/lỗi, thời điểm) sau khi dispatch | ✅ |
| **TC-FN-04** | Parse link an toàn trong `chat.js` | Đường dẫn `/ocr-documents?...` & `http(s)://...` thành thẻ `<a>` dùng `textContent`; chặn `javascript:`, `data:`, `//evil` | ✅ |

---

## 2. Kiểm thử giao diện & Bảng kiểm kê component có action (E2E)

| Mã TC | Màn hình | Component / Action | Kết quả mong đợi (`rAF < 1500 ms` + scroll `E2E-001`) | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | `/ocr-documents` | Mở danh sách, chi tiết, sửa review, xuất Excel, tải tệp gốc | Chỉ thấy chứng từ hợp quyền; mở modal Track Log thấy tab nhật ký kèm thông tin gửi Notification | ✅ |
| **TC-UI-02** | `/approval-workflows` | Mở Track Log quy trình | Hiển thị rõ dòng thông báo đa kênh (`IN_APP`, `EMAIL`, `CHAT`), trạng thái và thời điểm | ✅ |
| **TC-UI-03** | `/chat` | Gửi tin nhắn chứa link `/ocr-documents?doc_id=...`, bấm vào link | Tin nhắn render link an toàn bằng DOM thuần, bấm nhảy thẳng tới màn hình chứng từ đích | ✅ |

---

## 3. Kiểm thử hồi quy, Chất lượng & Bảo mật

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` & `node --check app/ui/assets/chat.js` | 0 lỗi | ✅ |
| **TC-REG-02** | `uv run poe security-check`, `schema-introspect --check`, `memory-check` | 100% pass, 0 drift | ✅ |
| **TC-REG-03** | Unit tests + Playwright E2E liên quan + `ponytail-review` | 100% pass, `Verdict: Ship.` | ✅ |
