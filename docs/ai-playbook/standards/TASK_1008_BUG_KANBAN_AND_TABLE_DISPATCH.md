# 1008-bug-kanban-and-table-dispatch — Chế độ xem Bảng quản trị & Kanban Điều phối Bug tuân thủ State Machine

- Mã: `TASK_1008_BUG_KANBAN_AND_TABLE_DISPATCH`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 4/4) - Phụ thuộc: 1006, 1007 - Nhánh git: `feat/1008-bug-kanban-and-table-dispatch` Bổ sung **chuyển đổi 3 chế độ xem (`Chat Rail | Bảng tổng hợp | Kanban`)** cho màn `/ops-incidents` (Tab 1) giúp Team Lead / Admin điều phối toàn cảnh các lỗi theo Team, tiến độ, hạn hoàn thành và cờ Quá hạn — kèm kéo thả / chuyển cột Kanban **tuân thủ chặt State Machine** (

# 1008-bug-kanban-and-table-dispatch — Chế độ xem Bảng quản trị & Kanban Điều phối Bug tuân thủ State Machine

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 4/4)
- Phụ thuộc: 1006, 1007
- Nhánh git: `feat/1008-bug-kanban-and-table-dispatch`

## Mục tiêu
Bổ sung **chuyển đổi 3 chế độ xem (`Chat Rail | Bảng tổng hợp | Kanban`)** cho màn `/ops-incidents` (Tab 1) giúp Team Lead / Admin điều phối toàn cảnh các lỗi theo Team, tiến độ, hạn hoàn thành và cờ Quá hạn — kèm kéo thả / chuyển cột Kanban **tuân thủ chặt State Machine** (tuyệt đối không cho phép kéo thả lụi bỏ qua bước nghiệm thu hoặc lý do bắt buộc).

## Phạm vi
- **View Switcher (`Chat | Bảng | Kanban`) trên `/ops-incidents`**:
  - Chế độ **Bảng tổng hợp**: bảng `dmc.Table` (hoặc Tabulator dùng chung `00_tabulator_shared.js`) hiển thị cột: `Mã phiếu`, `Tiêu đề & Sub-task`, `Team`, `Người xử lý`, `Người duyệt`, `Trạng thái`, `Ưu tiên`, `Tiến độ %`, `Hạn hoàn thành` + huy hiệu `Quá hạn`; hỗ trợ phân trang server-side (mặc định 20, tối đa 100) sắp xếp ổn định `UPDATED_AT DESC, ID DESC`; bấm dòng mở **Detail Drawer** tái sử dụng `render_ticket_detail_card`.
  - Chế độ **Kanban Board** (các cột: `Mới / Đã phân loại`, `Đang xử lý`, `Vướng mắc`, `Chờ nghiệm thu`, `Đã nghiệm thu / Đóng`): card hiển thị mã, tiêu đề, Team, Avatar/Tên Assignee, Tiến độ %, Due date, badge `Quá hạn`.
  - **Tương tác Kanban an toàn State Machine**:
    - Kéo thả card (HTML5 DnD nhẹ kiểu `mail_drag_drop.js` + `window.dash_clientside.set_props` hoặc nút chuyển nhanh trên card) đều gọi thẳng `transition_support_ticket` ở Service:
      - Nếu kéo sang `BLOCKED` → bật Modal bắt nhập `blocked_reason`.
      - Nếu kéo từ `PENDING_APPROVAL` về `IN_PROGRESS` → bắt nhập `reject_note`.
      - Nếu người đang kéo **không đủ quyền** (vd Assignee kéo card sang `VERIFIED` tự duyệt, hoặc kéo nhảy cóc `NEW → VERIFIED`) → từ chối từ backend, hiển thị toast lỗi rõ ràng và hoàn card về cột cũ.
- **Tests**:
  - `tests/unit/test_bug_kanban_table.py`: test chuyển đổi 3 view, phân trang 20–100 ổn định, guard cấm drag-drop bypass State Machine.
  - `tests/e2e/test_ops_incidents_e2e.py`: Playwright test chuyển `Chat ↔ Bảng ↔ Kanban`, mở Drawer chi tiết từ Bảng & Kanban, thử thao tác kéo/chuyển hợp lệ và bị chặn khi bypass duyệt, kiểm tra 2D scroll ở `1440×900` Light/Dark & `1366×768`.

## Ngoài phạm vi
- Lịch tháng & Worker SLA tự động (Task `1009`).
- Báo cáo biểu đồ KPI & Xuất CSV/Excel (Task `1010`).

## Thiết kế
- `designs/components/Screen03.md` (bảng chuẩn), `app/ui/components/ops_ticket_view.py`, `app/ui/assets/custom.css`.

## Spec liên quan
- WorkHub P0 mục 1.2 (pagination 20/100, `updated_at DESC, id DESC`), mục 8 (S03–S05: Table + Kanban, không cho phép drag-drop status bypass transition).

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/assets/mail_drag_drop.js` & `studio_drag_drop.js` (HTML5 DnD thuần + `dash_clientside.set_props`), `app/ui/components/drawer.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Jira Board** | Kéo thả mượt, hiển thị card count & swimlane rõ, có transition dialog khi cần lý do. | Nặng DOM khi cột quá nhiều thẻ. | Chỉ hiển thị các phiếu đang active trên Kanban (đã đóng giới hạn/phân trang hoặc lọc), giữ Bảng cho lịch sử lớn. |
| **Linear Board** | Card gọn mật độ cao (priority icon, due date đỏ khi trễ, sub-issue count). | Không chặn tự chuyển cột Done ở mọi cấu hình mặc định. | Kết hợp card gọn chuẩn Fluent + guard backend `transition_support_ticket` + popup nhập lý do khi Block/Reject. |
| **WorkHub Prototype 5.html** | Có toggle `Bảng ↔ Kanban` ngay trên filter bar của danh sách. | Cho kéo tự do bằng JS local mà không qua State Machine server. | Nâng cấp thành Kanban server-validated qua `ROW_VERSION` + `transition_support_ticket`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: helper CSS `.ops-kanban-board` / `.ops-kanban-col` dùng tokens `tokens.css`; Detail Drawer dùng chung `render_ticket_detail_card` từ `ops_ticket_view.py`.
  - Điểm buộc hardcode (nếu có) & lý do: mapping cột Kanban sang các nhóm `STATUS` enum trong DB.

## Quyết định kiến trúc
1. Giữ **Chat Workspace Rail** làm chế độ mặc định (hài hòa với thiết kế Task 1004 vừa chốt), cung cấp pill chuyển sang **Bảng** và **Kanban** ngay trên top-bar Tab 1 của `/ops-incidents`.
2. Trên Kanban chỉ dùng HTML5 Drag-and-Drop thuần + `dash_clientside.set_props` (không cài thêm thư viện JS ngoài `Stack`), kèm nút menu chuyển trạng thái bằng chuột/bàn phím để đảm bảo Accessibility.

## Các bước
### Bước 1 — Pagination Repository & View Table + Kanban Renderer (TDD)
- Làm: Bổ sung phân trang `(page, page_size)` (`updated_at DESC, id DESC`) ở `ops_incident_repo.py` / `ops_incident.py`; viết renderer Bảng + Kanban Board trong `ops_ticket_view.py`.
- Test viết trước: `tests/unit/test_bug_kanban_table.py` + `tests/unit/test_dark_mode73.py`.
- Kiểm tra: `uv run pytest tests/unit/test_bug_kanban_table.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 2 — Drag-and-Drop JS + Detail Drawer trên `/ops-incidents` & E2E (TDD)
- Làm: Thêm handler kéo thả trong JS + callback Dash gọi `transition_support_ticket` (mở modal lý do khi vào `BLOCKED`/`Reject`, báo lỗi khi kéo không hợp lệ), mở Detail Drawer khi click card/dòng.
- Test viết trước: Mở rộng `tests/e2e/test_ops_incidents_e2e.py` kiểm thử chuyển 3 view, mở Drawer, kéo thả hợp lệ & chặn bypass, Scroll 2D.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `test_ui_hygiene_guards.py`, E2E xanh 100%.

## Chấp nhận khi
- [ ] Chuyển đổi mượt `Chat Rail ↔ Bảng ↔ Kanban` không nhấp nháy hay mất bộ lọc.
- [ ] Kéo/chuyển card Kanban qua backend State Machine; bị chặn khi Assignee tự kéo sang `VERIFIED` hoặc thiếu lý do.
- [ ] Phân trang Bảng chuẩn server-side (20 dòng/trang), scroll 2D sạch ở `1440×900` Light/Dark & `1366×768`.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- Không có.
