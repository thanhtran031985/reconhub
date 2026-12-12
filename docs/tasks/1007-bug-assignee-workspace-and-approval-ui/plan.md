# Kế hoạch — 1007-bug-assignee-workspace-and-approval-ui

## Giả định đang dùng
- Giữ nguyên `/my-incidents` làm workspace chính cho end-user/assignee/approver với 3 pill scope (`Tôi gửi` · `Giao cho tôi` · `Chờ tôi duyệt`), tránh thêm menu sidebar thừa.
- Toàn bộ Modal tương tác (Tạo/Giao Bug hoặc Sub-task, Xin gia hạn, Nhập lý do Block/Reject/Cancel, Chuyển người duyệt, Sửa bình luận) được đặt sẵn tĩnh trong `layout()` thông qua helper dùng chung ở `ops_ticket_view.py` để tuân thủ `CAND-UI-004` & `CAND-UI-005` và chạy được trên cả `/my-incidents` lẫn `/ops-incidents`.
- Khi ticket ở trạng thái `VERIFIED` / `CLOSED` / `CANCELLED`, UI ẩn/khóa các nút mutation và form checklist/subtask song song với kiểm tra ở service.

## Đối chiếu Benchmark 2 chiều
- **Nội bộ codebase**:
  - `app/ui/components/ops_ticket_view.py` (Chat Workspace, Stepper, Master-Detail rail dùng chung), `app/ui/pages/approval_workflows.py` (duyệt/trả lại có lý do), `app/ui/pages/ops_incidents.py` & `app/ui/pages/my_incidents.py`.
- **Chuẩn ngành & Hãng chuyên dụng**:
  - **Linear Issue Detail** (sub-issues & activity gọn trong 1 canvas) + **Asana My Tasks** (tách `Giao cho tôi` vs `Tôi gửi`) + **WorkHub Prototype 5** (4 tab con + modal lý do). Chọn mô hình 4 Tab (`Tổng quan & Chat` · `Checklist` · `Công việc con` · `Lịch sử`) ngay trong `render_ticket_detail_card`, dùng `keepMounted=True` và design token DMC v8 (Light/Dark).

## Thiết kế tái sử dụng & Quy tắc Learning Memory
- **`app/ui/components/ops_ticket_view.py`**: cung cấp cả `render_ticket_detail_card` (4 tabs, thanh action động theo role/status, `Quá hạn` badge, `Progress` bar, edit comment trong 15 phút), `build_bug_workflow_modals(prefix)` và các action helper (`dispatch_bug_workflow_action`, ...) dùng chung cho `/my-incidents` và `/ops-incidents` (chuẩn bị luôn cho Task `1008`).
- Tuân thủ nghiêm: `UI-001` (không import chéo giữa `pages/`), `UI-007` (label sạch), `UI-008` (không `marginTop` inline), `UI-010` (CSS grid `minmax(0, 1fr)`), `UI-012` (không lặp hàng trăm `dmc.Menu`), `UI-014` (không `dmc.Alert` lặp trạng thái thừa), `CAND-UI-004` (không hậu tố `-body`/`-header`/`-title`), `CAND-UI-005` (không trộn Input tĩnh điều kiện).

## Kiểm soát `ponytail-review`
- Không lặp handler/modal code giữa `my_incidents.py` và `ops_incidents.py` — gom vào helper dùng chung trong `ops_ticket_view.py`.
- Thanh Action Bar ẩn nút Duyệt/Từ chối nếu `assignee_user_id == ctx.user_id` hoặc người dùng không phải Approver/Admin(BUG), đồng bộ 100% với service.

## Các bước
1. **Bước 1 — Nâng cấp `ops_ticket_view.py` (4 Tabs Detail, Sub-task, Checklist & Modals) (TDD)**:
   - Viết `tests/unit/test_bug_detail_ui.py` trước → xác nhận Red.
   - Mở rộng `ops_ticket_view.py` + CSS token nhẹ (nếu cần), chạy `test_bug_detail_ui.py`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`, `test_page_ops_incidents.py`.
2. **Bước 2 — Tích hợp `/my-incidents` & `/ops-incidents` + Playwright E2E 100% Action (TDD)**:
   - Nâng cấp `my_incidents.py` (pill scope `Tôi gửi` · `Giao cho tôi` · `Chờ tôi duyệt` + full workflow callbacks) và `ops_incidents.py` (+ nút Giao việc/Tạo bug, scope filter, full workflow callbacks).
   - Viết mở rộng `tests/e2e/test_ops_incidents_e2e.py` (100% nút hành động + Light/Dark + 1440×900 & 1366×768 + main thread rAF < 1500ms).
   - Chạy `typecheck`, `lint`, `security-check`, `memory-check`, unit + E2E và đóng task theo `dong-task` & `ponytail-review`.
