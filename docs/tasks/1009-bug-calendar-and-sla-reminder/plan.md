# Implementation Plan — 1009-bug-calendar-and-sla-reminder

## Giả định đang dùng
1. **Ngày VN (`Asia/Ho_Chi_Minh`) & trạng thái `OVERDUE`**: Tuân thủ `task.md`, `OVERDUE` tính động so với `today_vn()` chứ không ghi đè vào cột `STATUS` DB; Windows không có gói `tzdata` nên tiếp tục tái sử dụng fallback `VN_TZ` trong `app/engine/bug_workflow.py`.
2. **Cửa sổ nhắc SLA (`OPS_REMINDER_DAYS_BEFORE`)**: Đọc từ `RECON_APP_SETTING` khóa `ops_bug_reminder_days_before` (mặc định `2` ngày nếu chưa cấu hình). Không gửi trùng khi Worker khởi động lại nhiều lần trong cùng ngày VN.
3. **Nơi gắn Lịch & Quick Link**: Tích hợp trực tiếp thành chế độ **Lịch** (`calendar`) trong `ops-tkt-view-mode` (`Chi tiết | Bảng | Kanban | Lịch`) của `/ops-incidents` (hỗ trợ query `?view=calendar`) kèm nút mở nhanh trên `/my-incidents`, tái sử dụng toàn bộ bộ lọc + `ops-tkt-detail-drawer` + ACL hiện có thay vì tách trang riêng trùng lặp bộ lọc.

## Benchmark nội bộ & so sánh chuẩn ngành
- **Nội bộ ReconHub**: Tái sử dụng `VN_TZ`, `TERMINAL_STATUSES`, `today_vn()`, `parse_date_opt()` từ `app/engine/bug_workflow.py`; `get_app_setting()` từ `app/db/helpers.py`; pattern SLA worker từ `worker/runner.py` (`process_due_approval_slas`); và `RECON_NOTIFICATION` từ `app/services/notification.py`.

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn cho ReconHub |
|---|---|---|---|
| **Asana Calendar View** | Lưới T2–CN hỗ trợ dải sự kiện kéo dài Start → Due. | Bar kéo dài qua ô HTML dễ lệch/vỡ khi có >3 sự kiện chồng ngày. | Chỉ dựng 3 loại badge điểm chuẩn WorkHub (`▶ Bắt đầu`, `◆ Hết hạn`, `◈ Cùng ngày`) + Popover `+N mục` giữ ô ngày gọn tuyệt đối. |
| **Jira Service Management SLA** | Tự động quét & leo thang warning trước hạn bằng bảng cấu hình riêng. | Dư thừa scheduler & rule calendar cho quy mô nội bộ < 100 user. | Pure evaluator `app/engine/bug_sla.py` gắn trực tiếp 1 tick nhẹ vào `worker/runner.py` + dedup ngày trong `RECON_NOTIFICATION`. |

## Thiết kế tái sử dụng & tránh hardcode
- Tách `app/engine/bug_calendar.py` (sinh lưới 7 cột T2–CN 5–6 tuần, hỗ trợ tháng 2 năm nhuận, gán badge `START`/`DUE`/`SAME_DAY`, đếm card tháng mỗi phiếu tối đa 1 lần) và `app/engine/bug_sla.py` (lọc ứng viên `DUE_SOON`/`OVERDUE` theo `today_vn` + `reminder_days`).
- Số ngày nhắc trước hạn đọc động từ `RECON_APP_SETTING` (`ops_bug_reminder_days_before`, default `2`), nhãn/loại thông báo lấy từ `EVENT_TYPES` (`OPS_BUG_DUE_SOON`, `OPS_BUG_OVERDUE`). Điểm cố định duy nhất là tuần bắt đầu Thứ Hai theo chuẩn nghiệp vụ Việt Nam.

## Kiểm soát `ponytail-review` & Learning Memory
- Đã chạy `search_lessons.py` (0 lesson trùng scope), đồng thời giữ kỷ luật `DB-002` (emit notification sau khi đọc DB xong, bọc `try/except` như `notification.py`), `CAND-UI-004`/`005` (không đẻ ID lặp trong Drawer/Popover, dùng `Popover` hoặc 1 nút trên cell tránh `Menu` lặp quá nhiều), `UI-012` (giới hạn 3 badge/ngày + `+N mục`), và `0 N+1` bằng truy vấn tập các `RECON_NOTIFICATION` đã gửi trong ngày `f"BUG_SLA:{today_vn}"`.
- Đảm bảo 100% ACL ở `app/services/ops_incident.py`: lọc lịch tháng thông qua `list_support_tickets` đã áp `_apply_ticket_list_filters(..., viewer_user_id, viewer_username, is_admin)`.

## Kế hoạch thực hiện
1. **Bước 1 — Pure Calendar Grid, SLA Evaluator & Worker Job (TDD)**:
   - Tạo `app/engine/bug_calendar.py` & `app/engine/bug_sla.py`.
   - Thêm `OPS_BUG_DUE_SOON`, `OPS_BUG_OVERDUE` vào `app/services/notification.py`.
   - Thêm `get_bug_calendar_month(ctx, year, month, ...)` và `process_due_bug_slas(worker_id, engine=...)` vào `app/services/ops_incident.py` + `app/repo/ops_incident_repo.py` (truy vấn idempotent + bulk select).
   - Móc `process_due_bug_slas` vào `worker/runner.py`.
   - Test Red→Green: `tests/unit/test_bug_calendar_sla.py`.
2. **Bước 2 — Giao diện Lịch tháng trên `/ops-incidents`, Quick Link `/my-incidents` & E2E**:
   - Tạo renderer `render_tickets_calendar_view(...)` trong `app/ui/components/ops_ticket_view.py` + CSS `.ops-cal-*` dùng CSS token ở `app/ui/assets/custom.css`.
   - Tích hợp mode `"calendar"` (`Lịch`) + store `ops-tkt-cal-ym-store`, `ops-tkt-cal-status-card`, nút `Tháng trước`/`Tháng sau`/`Hôm nay`, click badge mở `ops-tkt-detail-drawer` trên `/ops-incidents` (hỗ trợ `?view=calendar`) và nút `Lịch tháng` trên `/my-incidents`.
   - Test Playwright E2E `tests/e2e/test_bug_calendar_e2e.py` (chuyển tháng, click card lọc trạng thái, mở `+N mục` Popover, click badge mở Detail Drawer, Light/Dark & 2D scroll ở `1440×900` & `1366×768`).
   - Kiểm tra đầy đủ `typecheck`, `lint`, `security-check`, `memory-check`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`, `ponytail-review`, cập nhật checklist/README `✅` và merge vào `main`.
