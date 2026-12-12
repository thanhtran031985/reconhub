# Quyết định — 1011-ops-bug-chat-tree-and-workflow-polish

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Mở rộng `RECON_SUPPORT_COMMENT` + `RECON_SUPPORT_ATTACHMENT` thay vì dùng phòng `/chat`; im lặng khi Enter/Upload file | Tránh nhân đôi phòng chat & notification thừa | `metadata.py`, `0046_ops_comment_chat_ext.py`, `ops_ticket_view.py` |
| 2026-12-12 | Cho phép `Assignee == Approver` tự hoàn tất; khác người vẫn khóa tự duyệt; Hủy cha chỉ cascade hủy con chưa hoàn thành | Cân bằng linh hoạt giao việc 1 người và kiểm soát chéo + bảo toàn lịch sử con đã xong | `bug_workflow.py`, `ops_incident.py` |

## Câu hỏi còn mở
- Không có.
