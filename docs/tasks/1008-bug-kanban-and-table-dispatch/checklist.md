# Checklist kiểm thử — 1008-bug-kanban-and-table-dispatch

Mục đích: Kiểm thử chuyển đổi 3 chế độ xem (`Chat | Bảng | Kanban`), phân trang server-side và guard State Machine khi chuyển cột.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Phân trang server-side `page_size=20` (tối đa 100), sắp xếp `UPDATED_AT DESC, ID DESC` | Trả đúng trang, không duplicate hoặc thiếu bản ghi | ✅ |
| **TC-FN-02** | Kéo/chuyển card sang cột `IN_PROGRESS` / `PENDING_APPROVAL` hợp lệ | Cập nhật DB + audit + stepper | ✅ |
| **TC-FN-03** | Assignee kéo card sang `VERIFIED` (tự duyệt) hoặc kéo sang `BLOCKED` rồi Cancel modal lý do | Backend chặn (`FORBIDDEN`/`VALIDATION_ERROR`), card hoàn về cột cũ | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Top-bar Tab 1 `/ops-incidents` | Segmented switcher `Chat \| Bảng \| Kanban` | Chuyển mượt giữa 3 chế độ, giữ bộ lọc hiện tại, rAF `< 1500 ms` | ✅ |
| **TC-UI-02** | Chế độ Bảng | Sắp xếp / Chuyển trang 1↔2 / Bấm dòng mở Detail Drawer | Mở Drawer chi tiết dùng chung `ops_ticket_view`, 0 lỗi JS | ✅ |
| **TC-UI-03** | Chế độ Kanban | Kéo thả card sang cột kế tiếp / Menu chuyển trạng thái trên card / Click card mở Drawer | Thao tác xong làm mới đúng số đếm cột | ✅ |
| **TC-UI-04** | Responsive & Dark Mode | Light/Dark & Scroll 2D ở `1440×900` & `1366×768` | Kanban cuộn ngang nội bộ vùng board, không tràn khung trang | ✅ |

---

## 3. Kiểm thử hồi quy & Bảo mật

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck`, `uv run poe lint`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py` | Pass 100% | ✅ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ✅ |
