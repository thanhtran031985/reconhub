# Tiến độ — 1008-bug-kanban-and-table-dispatch

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Pagination Repository & View Table + Kanban Renderer | ✅ | 2026-12-12 |  |
| 2 | Drag-and-Drop JS + Detail Drawer trên `/ops-incidents` & E2E | ✅ | 2026-12-12 |  |

## Nhật ký
- **2026-12-12**: Khởi tạo task từ đối chiếu WorkHub P0 Giai đoạn 1 (Bước 4/4 — Chế độ Bảng & Kanban Điều phối Bug).
- **2026-12-12**: Tạo nhánh `feat/1008-bug-kanban-and-table-dispatch`, chốt `plan.md`, bắt đầu Bước 1 (TDD).
- **2026-12-12**: Xong Bước 1 — `test_bug_kanban_table.py`, `test_bug_workflow_service.py`, `test_bug_detail_ui.py`, `test_dark_mode73.py` (26 passed). Chuyển sang Bước 2.
- **2026-12-12**: Hoàn tất Bước 2 — `ops_kanban_dnd.js`, Detail Drawer loại trừ trùng ID trên `/ops-incidents`, E2E Playwright `3 passed`, `ponytail-review` `Verdict: Ship.` (`Must fix = 0`, `Should fix = 0`). Đóng task ✅.
