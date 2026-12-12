# Checklist kiểm thử — 1007-bug-assignee-workspace-and-approval-ui

Mục đích: Kiểm kê đầy đủ unit test & 100% component có action trong Playwright E2E cho luồng Giao xử lý Bug & Nghiệm thu.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Tạo & giao bug mới (gán Assignee, Collaborators, Approver ≠ Assignee, Start/Due date) | Phiếu xuất hiện ở `Giao cho tôi` của Assignee và `Chờ duyệt` khi gửi | ⬜ |
| **TC-FN-02** | Checklist & Sub-task hiển thị trong Tab Detail | Check/uncheck cập nhật % tiến độ; tạo sub-task gắn đúng `PARENT_TICKET_ID` | ⬜ |
| **TC-FN-03** | Xin gia hạn & Approver duyệt/từ chối | `DUE_DATE` cập nhật mới, `ORIGINAL_DUE_DATE` giữ nguyên; thiếu lý do báo lỗi inline | ⬜ |
| **TC-FN-04** | Chuyển scope `Tôi gửi` / `Giao cho tôi` / `Chờ tôi duyệt` & cờ `Quá hạn` | Đúng dữ liệu theo quyền | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Header Tab 1 `/ops-incidents` | Nút `Tạo / Giao bug`, mở Modal, chọn Assignee/Approver/Collaborators, Lưu / Hủy | Tạo thành công hoặc báo inline khi `approver == assignee`, rAF `< 1500 ms` | ⬜ |
| **TC-UI-02** | `/my-incidents` Rail trái | Pill chuyển scope `Tôi gửi` / `Giao cho tôi` / `Chờ tôi duyệt` + Tìm kiếm + Lọc trạng thái + Refresh | Danh sách & chi tiết đổi đúng scope, 0 console error | ⬜ |
| **TC-UI-03** | Detail Action Bar | Nút `Bắt đầu`, `Báo vướng mắc` (modal lý do), `Tiếp tục`, `Xin gia hạn` (modal date+lý do), `Gửi nghiệm thu`, `Phê duyệt`, `Trả lại` (modal lý do) | Đổi trạng thái đúng State Machine & cập nhật Stepper sau F5 | ⬜ |
| **TC-UI-04** | Detail 4 Tabs con | Tab `Tổng quan`, `Checklist` (thêm/tick/xóa), `Công việc con` (thêm/click mở sub-task), `Lịch sử` (timeline audit) | Chuyển tab mượt, lưu DB bền vững | ⬜ |
| **TC-UI-05** | Responsive & Dark Mode | Light/Dark mode + Scroll 2D ở `1440×900` & `1366×768` | Không tràn ngang/dọc, 0 HTTP ≥ 400 | ⬜ |

---

## 3. Kiểm thử hồi quy & Bảo mật

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck`, `uv run poe lint`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py` | Pass 100% | ⬜ |
| **TC-SEC-01** | `uv run poe security-check` & kiểm tra UI không hiển thị nút Duyệt cho chính Assignee | Pass 100% | ⬜ |
