# Tiến độ — 1011-ops-bug-chat-tree-and-workflow-polish

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Migration 0046, Engine Rollup/Self-Approve/Cascade Cancel & Repo Tree | ✅ | 2026-12-12 |  |
| 2 | UI Chat riêng kèm File, Slider %, Form Triage đủ trường, Cây Cha–Con & E2E | ✅ | 2026-12-12 |  |

## Nhật ký
- **2026-12-12**: Tạo task 1011 từ yêu cầu nâng cấp `/ops-incidents` (sau khi thống nhất phương án giữ `RECON_SUPPORT_COMMENT` + im lặng khi Enter/Upload).
- **2026-12-12**: Xong Bước 1 — `0046_ops_comment_chat_ext.py`, `schema-introspect` (`106 tables, 206 events`), `bug_workflow.py` (`IN_PROGRESS->VERIFIED` khi cùng người, `compute_parent_progress_from_children`), `ops_incident_repo.py` (`list_support_tickets_tree_paged`, `cascade_cancel_descendants`, `recalculate_parent_progress_chain`), `ops_incident.py` (`119 passed`). Chuyển Bước 2.
- **2026-12-12**: Xong Bước 2 — Tách Tab `Trao đổi` (reply trích dẫn, upload file/ảnh qua `dcc.Upload`, sửa/thu hồi, Enter gửi im lặng không notification), `dmc.Slider` 0–100%, Cây Cha–Con thụt cấp `↳` ở Master List & Bảng, nút `Hoàn tất` khi `Assignee == Approver`, Triage đủ trường. E2E `4 passed` (`test_ops_incidents_e2e.py`). Đóng task ✅.
