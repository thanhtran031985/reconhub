# Quyết định — 1006-bug-state-machine-approval-and-subtask-service

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Phân biệt ACL theo `TICKET_KIND` (`BUG`: Admin xem để điều phối; `TASK`: chỉ Creator/Assignee/Collaborator/Approver) | Dung hòa giữa yêu cầu bảo mật WorkHub và nhu cầu thực tế Admin quản lý lỗi toàn hệ thống | `app/services/ops_incident.py` |

## Câu hỏi còn mở
- Không có.
