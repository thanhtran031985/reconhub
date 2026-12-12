# Checklist kiểm thử — 1011-ops-bug-chat-tree-and-workflow-polish

Mục đích: Kiểm chứng chat phiếu (reply, upload file/ảnh, xóa mềm, không notification), tự hoàn tất khi `Assignee == Approver`, Slider %, cây Cha–Con, rollup % và cascade hủy.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Triage `USER_REPORT` / `FROM_EVENT_LOG` cập nhật đủ `start_date`, `due_date`, `approver_user_id`, `collaborator_user_ids` | Lưu DB & audit log đầy đủ | ✅ |
| **TC-FN-02** | `Assignee == Approver` chuyển `IN_PROGRESS -> VERIFIED`; `Assignee != Approver` cố tự duyệt | Trùng người được phép hoàn tất; khác người bị chặn `OPS_SELF_APPROVAL_FORBIDDEN` | ✅ |
| **TC-FN-03** | Cập nhật `%` con -> tự tính lại `%` cha (trung bình cộng con active, loại `CANCELLED`) | `PROGRESS_PCT` của cha khớp 100% | ✅ |
| **TC-FN-04** | Hủy việc cha vs Hủy việc con | Hủy cha cascade hủy con chưa terminal; Hủy con giữ cha & tính lại % cha | ✅ |
| **TC-FN-05** | Chat phiếu: gửi text, reply trích dẫn, đính kèm file/ảnh, sửa/xóa mềm | Thành công, kiểm ACL file tải, không bắn toast/notification khi gửi | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Tab Chat trao đổi riêng | Reply, upload file/ảnh (`dcc.Upload`), sửa/xóa tin, Enter gửi | Cập nhật mượt, không hiện toast notification | ✅ |
| **TC-UI-02** | Hộp xử lý & Thanh tiến độ | `dmc.Slider` 0–100%, khóa khi cha có con; đủ trường ngày/duyệt/phối hợp | Kéo slider lưu `%` chuẩn, tự ẩn/khóa khi có con | ✅ |
| **TC-UI-03** | Master List & Bảng | Cây Cha–Con thụt cấp (`↳`), thu gọn/mở rộng, bấm con mở chi tiết | Đúng cấu trúc cây, không mất con khi phân trang | ✅ |
| **TC-UI-04** | Responsive & Dark Mode | Light/Dark & Scroll 2D ở `1440×900` & `1366×768` | Không tràn, rAF `< 1500 ms` | ✅ |

---

## 3. Kiểm thử hồi quy & Bảo mật

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck`, `uv run poe lint`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`, Data Model tests | Pass 100% | ✅ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ✅ |
