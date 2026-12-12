# Checklist kiểm thử — 1009-bug-calendar-and-sla-reminder

Mục đích: Kiểm chứng logic Lịch 7 cột T2–CN, ACL lịch tháng, SLA Worker idempotent và giao diện Light/Dark 2D scroll.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Bug có `START_DATE != DUE_DATE` trong cùng tháng | Lịch vẽ đủ 2 badge (`▶ Start`, `◆ Due`), card thống kê tháng chỉ đếm **1** lần | ✅ |
| **TC-FN-02** | Bug có `START_DATE == DUE_DATE` | Lịch vẽ **1** badge `◈ Cùng ngày` duy nhất | ✅ |
| **TC-FN-03** | Tháng 6 tuần & tháng 2 năm nhuận (29 ngày) | Lưới 42 ô căn đúng T2–CN theo giờ VN | ✅ |
| **TC-FN-04** | User D không liên quan xem lịch tháng | Không thấy badge hoặc số đếm của bug ngoài ACL | ✅ |
| **TC-FN-05** | Worker chạy SLA 2 lần trong cùng ngày VN | Chỉ tạo đúng 1 `RECON_NOTIFICATION` / phiếu / loại sự kiện | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Toolbar Lịch | Nút `Tháng trước`, `Tháng sau`, `Hôm nay` | Cập nhật đúng lưới lịch & counters, rAF `< 1500 ms` | ✅ |
| **TC-UI-02** | Thẻ thống kê tháng | Click từng card trạng thái & nút `Bỏ lọc` | Lọc đúng badge trên ô ngày | ✅ |
| **TC-UI-03** | Ô ngày trên Lịch | Click badge sự kiện & nút `+N mục` popover | Mở Popover đủ danh sách; click item mở Detail phiếu | ✅ |
| **TC-UI-04** | Responsive & Dark Mode | Light/Dark & Scroll 2D ở `1440×900` & `1366×768` | Ô ngày không vỡ/chồng chữ, không tràn khung trang | ✅ |

---

## 3. Kiểm thử hồi quy & Bảo mật

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck`, `uv run poe lint`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py` | Pass 100% | ✅ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ✅ |
