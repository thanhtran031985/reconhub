# 1009-bug-calendar-and-sla-reminder — Lịch tháng xử lý Bug (7 cột), Nhắc hạn SLA tự động qua Worker & Cảnh báo Quá hạn

- Mã: `TASK_1009_BUG_CALENDAR_AND_SLA_REMINDER`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 2 (Bước 1/2) - Phụ thuộc: 1005, 1006, 1007 - Nhánh git: `feat/1009-bug-calendar-and-sla-reminder` Giúp Team và Quản trị theo dõi hạn fix bug trực quan theo **Lịch tháng 7 cột (`T2..CN`)** và chủ động phát hiện bug sắp đến hạn / quá hạn qua **Worker nhắc hạn SLA tự động (`RECON_NOTIFICATION`)**, không để bug trễ hạn bị trôi mất.

# 1009-bug-calendar-and-sla-reminder — Lịch tháng xử lý Bug (7 cột), Nhắc hạn SLA tự động qua Worker & Cảnh báo Quá hạn

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 2 (Bước 1/2)
- Phụ thuộc: 1005, 1006, 1007
- Nhánh git: `feat/1009-bug-calendar-and-sla-reminder`

## Mục tiêu
Giúp Team và Quản trị theo dõi hạn fix bug trực quan theo **Lịch tháng 7 cột (`T2..CN`)** và chủ động phát hiện bug sắp đến hạn / quá hạn qua **Worker nhắc hạn SLA tự động (`RECON_NOTIFICATION`)**, không để bug trễ hạn bị trôi mất.

## Phạm vi
- **Màn hình / Tab Lịch xử lý Bug (`/ops-incidents` hoặc Tab `Lịch xử lý` & `/my-incidents`)**:
  - Lưới lịch tháng 7 cột `T2..CN`, hỗ trợ `Tháng trước`, `Tháng sau`, `Hôm nay`, tháng có 6 tuần và tháng 2 năm nhuận.
  - Badge trên từng ô ngày (chỉ hiển thị bug user có quyền xem theo ACL):
    - `▶ Bắt đầu` (`START_DATE == date`)
    - `◆ Hết hạn` (`DUE_DATE == date`)
    - `◈ Cùng ngày` (`START_DATE == DUE_DATE == date` — render đúng 1 badge)
    - Khi > 3 mục/ngày hiển thị `+N mục` mở Popover danh sách đầy đủ; click badge mở thẳng chi tiết phiếu.
  - Hàng thẻ thống kê trạng thái theo tháng (mỗi bug đếm tối đa **1 lần** trong tháng kể cả khi `start` và `due` khác ngày); click card lọc lịch theo trạng thái.
- **Nhắc hạn SLA tự động trong Worker (`worker/runner.py` & `app/engine/bug_sla.py`)**:
  - Hàm thuần tính danh sách phiếu cần nhắc (`DUE_DATE - N ngày <= today_vn` với `N` đọc từ `RECON_APP_SETTING` — mặc định `2` ngày, không hardcode cố định) và phiếu vừa quá hạn (`DUE_DATE < today_vn` chưa terminal).
  - Thêm loại thông báo `OPS_BUG_DUE_SOON` và `OPS_BUG_OVERDUE` vào `app/services/notification.py` (`EVENT_TYPES`); gửi thông báo in-app idempotent theo ngày `(ticket_id, event_type, date_vn)` để Worker restart/retry trong ngày **không gửi trùng**.

## Ngoài phạm vi
- Không gửi email/Teams ra ngoài (dùng `RECON_NOTIFICATION` in-app sẵn có).
- Không triển khai Công việc định kỳ hay Báo cáo biểu đồ KPI (Task `1010`).

## Thiết kế
- `designs/tokens.json`, `.agents/rules/ui-dash.md`, `app/engine/approval_sla.py`, `worker/runner.py`.

## Spec liên quan
- WorkHub P0 mục 1.2 (VN date, đếm tối đa 1 lần/tháng), mục 8 (`S10. Calendar tháng`), mục 15 (`OPEN-05`), và `TC17`–`TC19`, `TC27`–`TC28`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/approval_sla.py` & `worker/runner.py` (quét SLA phê duyệt idempotent + `notify_user`), `app/services/notification.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Asana Calendar View** | Lịch tháng T2–CN kéo dài theo start→due bar. | Trên bảng HTML dễ lệch layout khi nhiều sự kiện chồng nhau. | Dùng badge tách điểm Start (`▶`) / Due (`◆`) / Same-day (`◈`) giống WorkHub P0, không tràn lưới. |
| **Jira Service Management SLA** | Tự bắn warning trước hạn & escalated khi breach. | Cấu hình calendar/holidays phức tạp cho quy mô < 100 user. | Pure evaluator `app/engine/bug_sla.py` chạy trong `worker/runner.py` đọc `N` ngày nhắc hạn từ `RECON_APP_SETTING` + dedup theo ngày. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: `app/engine/bug_calendar.py` (tạo ma trận tuần `T2..CN`, đếm card tháng không trùng, gán badge) dùng cho bất kỳ màn hình lịch deadline nào; tham số `OPS_REMINDER_DAYS_BEFORE` cấu hình qua Cài đặt hệ thống (`/settings`).
  - Điểm buộc hardcode (nếu có) & lý do: khung tuần 7 cột bắt đầu Thứ Hai theo chuẩn VN.

## Quyết định kiến trúc
1. Tận dụng vòng lặp Worker hiện có (`worker/runner.py`) kèm kiểm tra dedup theo ngày thay vì mở tiến trình APScheduler thứ hai, bảo đảm "chỉ có một scheduler leader" và chạy được cả trên Windows Service lẫn Linux systemd.
2. Cờ `overdue` luôn tính động theo ngày VN `Asia/Ho_Chi_Minh`, không lưu status `OVERDUE` tĩnh vào DB.

## Các bước
### Bước 1 — Pure Calendar Grid & SLA Evaluator + Worker Job (TDD)
- Làm: Viết `app/engine/bug_calendar.py` & `app/engine/bug_sla.py`; thêm query lịch theo ACL & worker hook idempotent trong `worker/runner.py`.
- Test viết trước: `tests/unit/test_bug_calendar_sla.py` (`TC17` start<>due 2 badge 1 count, `TC18` same-day 1 badge, `TC19` ACL filter, `TC28` tháng 6 tuần & 29/02 năm nhuận, worker retry cùng ngày không bắn trùng `RECON_NOTIFICATION`).
- Kiểm tra: `uv run pytest tests/unit/test_bug_calendar_sla.py -q` → xanh.

### Bước 2 — Giao diện Tab Lịch xử lý Bug & Playwright E2E (TDD)
- Làm: Thêm Tab/View **Lịch tháng** trên `/ops-incidents` (và nút mở nhanh trên `/my-incidents`) với thẻ thống kê tháng, lưới 7 cột, Popover `+N mục` và mở Detail Drawer khi click badge.
- Test viết trước: `tests/e2e/test_bug_calendar_e2e.py` (bấm prev/next/today, click card lọc trạng thái, mở popover `+N`, click badge mở Detail, 2D scroll Light/Dark ở `1440×900` & `1366×768`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `test_dark_mode73.py`, E2E xanh 100%.

## Chấp nhận khi
- [ ] Lưới lịch hiển thị đúng tháng 6 tuần, tháng 2 năm nhuận; start=due render 1 badge; mỗi phiếu đếm 1 lần trong card tháng; tuân thủ ACL 100%.
- [ ] Worker bắn thông báo sắp đến hạn / quá hạn idempotent theo ngày VN; `N` ngày nhắc đọc từ cấu hình.
- [ ] Pass toàn bộ static gates, `test_dark_mode73.py`, `test_ui_hygiene_guards.py` và E2E.

### Data Model Impact
- [x] Task không thay đổi thêm database schema (hoặc chỉ cấu hình khóa `RECON_APP_SETTING`).

## Câu hỏi mở
- Không có.
