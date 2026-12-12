# Checklist kiểm thử — 1010-bug-analytics-report-and-safe-export

Mục đích: Kiểm chứng KPI MTTR/Overdue khớp SQL theo ACL, xuất CSV/Excel chống formula injection (`TC22`) và giao diện Tab Báo cáo.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Tính KPI tổng hợp (`total`, `completed`, `%`, `overdue`, `MTTR`) khi có dữ liệu & khi tập rỗng | Khớp 100% SQL, không chia cho 0 khi rỗng | ⬜ |
| **TC-FN-02** | Áp dụng ACL khi Operator vs Admin xem/xuất báo cáo | Operator chỉ thấy số liệu trong phạm vi quyền của mình | ⬜ |
| **TC-FN-03** | Xuất CSV chứa tiêu đề bắt đầu bằng `=`, `+`, `-`, `@` | Cell được escape tiền tố `'` chống formula injection, có UTF-8 BOM | ⬜ |
| **TC-FN-04** | Tải Excel `.xlsx` qua `/download/bug-report-export?fmt=xlsx` | HTTP 200, header `Cache-Control: no-store`, mở hợp lệ bằng openpyxl | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Tab Báo cáo `/ops-incidents` | Bộ lọc Khoảng ngày, Team, Nguồn, Trạng thái, Làm mới | KPI & biểu đồ cập nhật chính xác, rAF `< 1500 ms` | ⬜ |
| **TC-UI-02** | Toolbar Export | Nút `Xuất CSV` & `Xuất Excel` | Tải được file hợp lệ HTTP 200 | ⬜ |
| **TC-UI-03** | Danh sách Quá hạn | Click 1 dòng bug quá hạn trong danh sách | Chuyển sang chi tiết đúng phiếu đó | ⬜ |
| **TC-UI-04** | Responsive & Dark Mode | Light/Dark & Scroll 2D ở `1440×900` & `1366×768` | Chart & cards không chồng chéo/tràn khung | ⬜ |

---

## 3. Kiểm thử hồi quy & Bảo mật

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck`, `uv run poe lint`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py` | Pass 100% | ⬜ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ⬜ |
