# 1007-bug-assignee-workspace-and-approval-ui — Giao diện Việc tôi xử lý, Chờ tôi duyệt, Sub-task, Checklist & Xin gia hạn Bug

- Mã: `TASK_1007_BUG_ASSIGNEE_WORKSPACE_AND_APPROVAL_UI`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 3/4) - Phụ thuộc: 1004, 1006 - Nhánh git: `feat/1007-bug-assignee-workspace-and-approval-ui` Bổ sung hoàn chỉnh giao diện xử lý & nghiệm thu cho toàn bộ thành viên tham gia luồng Bug (không chỉ riêng Admin): 1. **Góc nhìn "Việc tôi xử lý"** (`ASSIGNEE` / `COLLABORATOR`) và **"Chờ tôi duyệt"** (`APPROVER`, gồm duyệt hoàn thành & duyệt gia hạn) ngay trên hệ t

# 1007-bug-assignee-workspace-and-approval-ui — Giao diện Việc tôi xử lý, Chờ tôi duyệt, Sub-task, Checklist & Xin gia hạn Bug

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 3/4)
- Phụ thuộc: 1004, 1006
- Nhánh git: `feat/1007-bug-assignee-workspace-and-approval-ui`

## Mục tiêu
Bổ sung hoàn chỉnh giao diện xử lý & nghiệm thu cho toàn bộ thành viên tham gia luồng Bug (không chỉ riêng Admin):
1. **Góc nhìn "Việc tôi xử lý"** (`ASSIGNEE` / `COLLABORATOR`) và **"Chờ tôi duyệt"** (`APPROVER`, gồm duyệt hoàn thành & duyệt gia hạn) ngay trên hệ thống phiếu (`my_incidents` / `ops_incidents`) với phong cách Chat Workspace đồng nhất.
2. **Modal Tạo & Giao việc Bug trực tiếp** (`Tạo & Giao xử lý`, gán `Người nhận`, `Người hỗ trợ`, `Người duyệt ≠ Người nhận`, `Start Date`, `Due Date`).
3. **Nâng cấp Detail phiếu thành 4 Tab con** trong `app/ui/components/ops_ticket_view.py`: **Tổng quan & Chat** · **Checklist** · **Công việc con (Sub-tasks)** · **Lịch sử** + các nút hành động đúng theo State Machine & quyền của user hiện tại (Bắt đầu · Báo vướng mắc · Tiếp tục · Xin gia hạn · Gửi nghiệm thu · Duyệt / Trả lại · Chuyển người duyệt · Đóng/Hủy) kèm badge **Quá hạn (`Overdue`)**.

## Phạm vi
- **`app/ui/components/ops_ticket_view.py`**:
  - Nâng cấp `render_ticket_detail_card` với 4 Tab (`overview`, `checklist`, `subtasks`, `history`) và thanh nút hành động động theo vai trò (`creator` / `assignee` / `collaborator` / `approver` / `admin`) + kiểm tra lại ở backend.
  - Component tái sử dụng Modal con: Modal Xin gia hạn (`requested_due_date` + `reason`), Modal Trả lại / Block / Hủy (bắt buộc nhập lý do), Modal Tạo & Giao Bug / Sub-task.
  - Hiển thị tiến độ % thanh ngang, Deadline gốc vs Deadline hiện tại, huy hiệu `Quá hạn` khi `is_overdue=True`, nút chỉnh sửa comment trong 15 phút.
- **`app/ui/pages/my_incidents.py` (`/my-incidents`)**:
  - Thêm bộ chuyển phạm vi nhanh ở rail trái dạng pill (`Tôi gửi` · `Giao cho tôi` · `Chờ tôi duyệt`) — để nhân viên kỹ thuật/dev theo dõi cả lỗi mình báo lẫn lỗi mình được giao/nghiệm thu ngay trên cùng 1 màn hình Chat Workspace gọn gàng.
- **`app/ui/pages/ops_incidents.py` (`/ops-incidents`)**:
  - Thêm nút **"+ Giao việc / Tạo bug"** trên header Tab 1 cho Admin/Điều phối + nút **Chuyển người duyệt** (Admin) + thẻ **Yêu cầu gia hạn chờ duyệt**.
- **Tests**:
  - `tests/unit/test_page_ops_incidents.py` (bổ sung test 4 tab con, scope `assigned`/`pending_approval`, modal validation & `CAND-UI-004`/`005`).
  - `tests/e2e/test_ops_incidents_e2e.py` (E2E đầy đủ: giao bug → assignee cập nhật checklist/progress → xin gia hạn → duyệt gia hạn → tạo sub-task → gửi nghiệm thu → trả lại bắt lý do → gửi lại → duyệt `VERIFIED` → scroll 2D Light/Dark).

## Ngoài phạm vi
- Chế độ xem Bảng quản trị & Kanban kéo thả (Task `1008`).
- Lịch tháng & Worker nhắc hạn tự động (Task `1009`).

## Thiết kế
- `designs/tokens.json`, `designs/components/Screen05.md` (drawer/detail tabs), `.agents/rules/ui-dash.md`, `app/ui/pages/chat.py`.

## Spec liên quan
- WorkHub P0 mục 8 (S03, S04, S06, S07, S08) và luồng F01–F07, F10.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/pages/approval_workflows.py` (phê duyệt / từ chối kèm lý do, khóa snapshot), `app/ui/components/ops_ticket_view.py` (Chat Workspace & Stepper 6 bước).
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Linear Issue Detail** | Tab con & sub-issues gọn ngay trong 1 canvas, thanh trạng thái rõ ràng. | Không tách tab Chờ tôi duyệt riêng cho Reviewer. | Giữ sub-task & checklist gọn trong 4 tab của Detail + thêm pill `Chờ tôi duyệt` trên rail. |
| **Asana My Tasks + Inbox** | Gom `Việc của tôi` tách bạch khỏi `Việc tôi giao`, cập nhật progress nhanh. | Tách rời hộp chat thảo luận sang bên dưới dễ bị trôi. | Giữ Chat bong bóng + nút hành động State Machine ngay trên `/my-incidents` & `/ops-incidents`. |
| **WorkHub Prototype (`Prototype 5.html`)** | Có sẵn drawer tabs `Tổng quan / Công việc con / Trao đổi / Lịch sử` + Modal lý do. | UI HTML thuần dùng nhiều modal lồng thô, chưa có chế độ tối. | Chuyển sang Dash Mantine v8 dùng tokens Light/Dark, giữ nguyên cấu trúc 4 tab & bắt buộc lý do. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: `ops_ticket_view.py` cung cấp toàn bộ Detail Tabs, Action Bar, Checklist UI và Approval Modals dùng chung cho cả `/my-incidents` lẫn `/ops-incidents` (và `/bug-kanban` Task `1008`).
  - Điểm buộc hardcode (nếu có) & lý do: nhãn thao tác gắn với transition enum DB.

## Quyết định kiến trúc
1. Tái sử dụng `/my-incidents` với pill scope (`Tôi gửi` · `Giao cho tôi` · `Chờ tôi duyệt`) thay vì sinh thêm 3 route menu mới gây rối thanh bên trái cho end-user.
2. Tất cả Modal xác nhận (Xin gia hạn, Reject, Block, Cancel) tuân thủ `CAND-UI-004` (không dùng hậu tố `-body`/`-header`/`-title`) và xử lý conflict `ROW_VERSION` mượt bằng reload chi tiết phiếu.

## Các bước
### Bước 1 — Nâng cấp `ops_ticket_view.py` (4 Tabs Detail, Sub-task, Checklist & Modals) (TDD)
- Làm: Thêm render Tab Checklist, Tab Sub-tasks, Tab Lịch sử, Action buttons theo quyền/trạng thái, badge Quá hạn, form Modal Xin gia hạn / Lý do / Tạo mới.
- Test viết trước: `tests/unit/test_bug_detail_ui.py` + `tests/unit/test_ui_hygiene_guards.py`.
- Kiểm tra: `uv run pytest tests/unit/test_bug_detail_ui.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 2 — Tích hợp `/my-incidents` & `/ops-incidents` + Playwright E2E 100% Action (TDD)
- Làm: Gắn callbacks mới trên `my_incidents.py` và `ops_incidents.py` (không trộn static Input điều kiện `CAND-UI-005`).
- Test viết trước: Mở rộng `tests/e2e/test_ops_incidents_e2e.py` bấm thử 100% nút mới (Tạo giao bug → Checklist → Sub-task → Xin gia hạn → Duyệt gia hạn → Trả lại → Nghiệm thu) ở `1440×900` Light/Dark & `1366×768`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, E2E xanh 100%.

## Chấp nhận khi
- [ ] Technical Assignee thấy đầy đủ phiếu giao cho mình (gồm Sub-task), cập nhật được Checklist & Tiến độ, xin gia hạn & gửi nghiệm thu.
- [ ] Approver thấy danh sách `Chờ tôi duyệt`, duyệt hoặc trả lại bắt buộc lý do; cấm tự duyệt cả ở UI lẫn Service.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`, và Playwright E2E 100%-action xanh.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- Không có.
