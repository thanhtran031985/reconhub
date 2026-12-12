# Kế hoạch — 1008-bug-kanban-and-table-dispatch

## Giả định đang dùng
- Giữ **Chat Rail** (`chat`) làm chế độ xem mặc định ở Tab 1 `/ops-incidents` (hài hòa thiết kế Task 1004/1007), bổ sung pill chuyển `Chat | Bảng | Kanban` ngay trên top-bar của Tab 1 và đồng bộ chung 1 bộ lọc (`search`, `team`, `status`, `source`, `scope`, `due_scope`).
- Khi ở chế độ `chat`, chi tiết hiển thị ở `#ops-tkt-detail-pane` và Detail Drawer đóng/rỗng; khi ở chế độ `table` hoặc `kanban`, `#ops-tkt-detail-pane` không render card để tránh trùng component ID, và click card/dòng sẽ mở **Detail Drawer** dùng chung `render_ticket_detail_card` và toàn bộ callback `ops-tkt` sẵn có.
- Kéo thả Kanban qua HTML5 DnD (`ops_kanban_dnd.js`) chỉ gửi ý định `{ticket_id, from_status, target_status, row_version}` lên server; mọi kiểm tra quyền, chống tự duyệt, lý do bắt buộc (`BLOCKED` / `Reject`) đều đi qua `transition_support_ticket` và `ROW_VERSION`.

## Đối chiếu Benchmark 2 chiều
- **Nội bộ codebase**:
  - `app/ui/assets/mail_drag_drop.js` (HTML5 DnD thuần + `window.dash_clientside.set_props`), `app/ui/components/drawer.py` (`drawer_right`), `app/ui/components/ops_ticket_view.py` (`render_ticket_detail_card` & `register_bug_workflow_callbacks`).
- **Chuẩn ngành & Hãng chuyên dụng**:
  - **Jira Board** (dialog bắt lý do khi transition) + **Linear Board** (card mật độ cao, priority/overdue rõ) + **WorkHub Prototype 5** (toggle `Bảng ↔ Kanban`). Chọn Kanban 5 cột gọn kết hợp Server-side Table pagination (`20` mặc định, tối đa `100`) và transition guard ở backend.

## Thiết kế tái sử dụng & Quy tắc Learning Memory
- **`app/ui/components/ops_ticket_view.py`**: thêm `render_tickets_table_view` (Bảng + phân trang server-side) và `render_tickets_kanban_board` (5 cột Kanban + card draggable + quick-move button) dùng được cho mọi màn điều phối.
- Tuân thủ `UI-012` (không lặp `dmc.Menu` trên từng Kanban card), `UI-010` (`minmax(0, 1fr)` / `min-height: 0` cho board cuộn nội bộ không tràn viewport), `CAND-UI-004`/`005` (tất cả Store & Drawer tĩnh trong `layout()`).

## Kiểm soát `ponytail-review`
- Server-side pagination đếm `total` bằng cùng `WHERE` filter + sắp xếp ổn định `UPDATED_AT DESC, ID DESC` để không lặp/sót dòng giữa các trang.
- Kéo thả sang `BLOCKED` hoặc từ `PENDING_APPROVAL -> IN_PROGRESS` mở Modal lý do thay vì gọi transition rỗng; kéo sai quyền hoặc nhảy cóc hiển thị toast lỗi và render lại card đúng cột DB.

## Các bước
1. **Bước 1 — Pagination Repository & View Table + Kanban Renderer (TDD)**:
   - Viết `tests/unit/test_bug_kanban_table.py` trước → xác nhận Red.
   - Mở rộng `OpsSupportTicketFilterDTO` (`page`, `page_size`), `repo_list_support_tickets` / `list_support_tickets` phân trang server-side, thêm `render_tickets_table_view` và `render_tickets_kanban_board` trong `ops_ticket_view.py`.
2. **Bước 2 — Drag-and-Drop JS + Detail Drawer trên `/ops-incidents` & E2E (TDD)**:
   - Tạo `app/ui/assets/ops_kanban_dnd.js`, thêm CSS board/table vào `custom.css`, tích hợp 3-view switcher + Detail Drawer + DnD drop callback trên `app/ui/pages/ops_incidents.py`.
   - Mở rộng `tests/e2e/test_ops_incidents_e2e.py` kiểm thử `Chat ↔ Bảng ↔ Kanban`, mở Drawer, phân trang, kéo/chuyển hợp lệ và bị chặn bypass, 2D scroll Light/Dark `1440×900` & `1366×768`.
   - Chạy `typecheck`, `lint`, `security-check`, `memory-check`, unit + E2E và đóng task.
