# Kế hoạch — 1006-bug-state-machine-approval-and-subtask-service

## Giả định đang dùng
- Với `TICKET_KIND='BUG'`, Admin điều phối được xem/phân công mọi phiếu; với `TICKET_KIND='TASK'`, chỉ Creator, Assignee, Collaborators hoặc Approver mới xem và thao tác (`FORBIDDEN` cho Admin không liên quan).
- Độ sâu Sub-task tối đa 5 cấp (`root` = cấp 1 có 0 tổ tiên, tối đa 4 tổ tiên phía trên khi tạo node cấp 5; tạo node cấp 6 sẽ bị chặn `OPS_PARENT_CYCLE_DETECTED`).
- Cửa sổ cho phép tác giả tự sửa bình luận mặc định 15 phút (`COMMENT_EDIT_WINDOW_MINUTES = 15`), truyền qua tham số cấu hình và khóa khi phiếu `VERIFIED`/`CLOSED`/`CANCELLED`.

## Đối chiếu Benchmark 2 chiều
- **Nội bộ codebase**:
  - `app/engine/approval_rules.py` (`APPROVAL_MAKER_CHECKER_VIOLATION`), `app/services/ops_incident.py` (`ROW_VERSION` optimistic lock, `mask_sensitive_text`, `write_audit_log`, `notify_user` ngoài transaction theo `DB-002`), `app/db/helpers.py` (`chunked_ints`, `pk_from_insert`).
- **Chuẩn ngành & Hãng chuyên dụng**:
  - **GitLab Issues** (tách Assignee vs Approver, system notes tự động trong `RECON_SUPPORT_EVENT`) vs **Jira Workflow Transitions** (table chuyển trạng thái chặt) vs **WorkHub P0 Service Contract** (giữ `ORIGINAL_DUE_DATE`, tự `VOID` duyệt khi sửa lúc `PENDING_APPROVAL`, chống tự duyệt). Chọn bảng chuyển trạng thái Python thuần + system event log + giữ ACL `BUG` vs `TASK` để tránh over-engineering.

## Thiết kế tái sử dụng & Quy tắc Learning Memory (`SEC-001`, `DB-002`)
- **`app/engine/bug_workflow.py`** (100% thuần, không SQLAlchemy/I/O): dùng chung cho Service (1006), UI (1007–1008), Worker nhắc hạn (1009) và Báo cáo KPI (1010).
- **`SEC-001`**: mọi `UPDATE` trên `RECON_SUPPORT_TICKET` có kiểm tra `ROW_VERSION == expected_row_version`; các đường trả lại (`PENDING_APPROVAL -> IN_PROGRESS`, `VOID` khi sửa) luôn thông thoáng, không khóa chết.
- **`DB-002`**: không dùng `res.lastrowid`; batch query dùng `chunked_ints` (0 N+1); mọi `notify_user` gọi **sau** khi `eng.begin()` commit.

## Kiểm soát `ponytail-review`
- Giữ tương thích ngược cho caller hiện hữu (`ops_incidents.py`, `my_incidents.py`, `shell.py`, `test_ops_incident_service.py`).
- Không lặp code validate ACL / ghi event / kiểm tra `ROW_VERSION` — gom helper nội bộ gọn trong `app/services/ops_incident.py` và `app/repo/ops_incident_repo.py`.

## Các bước
1. **Bước 1 — Pure Engine `app/engine/bug_workflow.py` (TDD)**:
   - Viết `tests/unit/test_bug_workflow_engine.py` trước → xác nhận Red.
   - Cài đặt `ALLOWED_TRANSITIONS`, `BugWorkflowRuleError`, `validate_transition`, `validate_approver_assignee`, `today_vn`, `is_overdue`, `detect_parent_cycle`, `validate_extension_dates`.
2. **Bước 2 — Repo & Service Sub-task, Checklist, Gia hạn, Chuyển duyệt & ACL (TDD)**:
   - Bổ sung DTO nhẹ nếu cần (`OpsTicketUpdateDTO`, `OpsCommentUpdateDTO`, `OpsChecklistToggleDTO`) trong `app/schemas/ops_incident.py`.
   - Viết `tests/unit/test_bug_workflow_service.py` trước → xác nhận Red.
   - Mở rộng `app/repo/ops_incident_repo.py` (0 N+1 bằng `chunked_ints`) & `app/services/ops_incident.py` (đầy đủ hàm + ACL + audit + `RECON_SUPPORT_EVENT` + post-commit `notify_user`).
   - Chạy toàn bộ kiểm tra (`pytest`, `typecheck`, `lint`, `security-check`, `memory-check`) & `ponytail-review` đóng task.
