# Checklist kiểm thử — 1006-bug-state-machine-approval-and-subtask-service

Mục đích: Kiểm chứng State Machine, Anti-self-approval, Sub-task, Checklist, Gia hạn & Lock `ROW_VERSION`.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Tạo bug/task tự giao cho mình với `approver == assignee` | Bị từ chối (`OPS_SELF_APPROVAL_FORBIDDEN`); chọn `approver` khác tạo thành công | ⬜ |
| **TC-FN-02** | Sub-task tạo vòng lặp `A -> B -> A` hoặc vượt quá độ sâu 5 cấp | Bị từ chối (`OPS_PARENT_CYCLE_DETECTED`); hoàn thành task con không tự đóng task cha | ⬜ |
| **TC-FN-03** | Chuyển trạng thái hợp lệ & bắt buộc lý do (`BLOCKED` cần `blocked_reason`, `Reject` cần `reject_note`, `CANCELLED` cần `cancel_reason`) | Thiếu lý do trả `VALIDATION_ERROR`; đúng quy trình cập nhật `COMPLETED_AT` & `PROGRESS_PCT=100` | ⬜ |
| **TC-FN-04** | Assignee sửa trực tiếp `DUE_DATE` -> bị chặn `FORBIDDEN`; xin gia hạn hợp lệ (`> old_due`) -> Approver duyệt -> `DUE_DATE` đổi, `ORIGINAL_DUE_DATE` giữ nguyên | Chặn 2 yêu cầu gia hạn `PENDING` song song trên cùng phiếu | ⬜ |
| **TC-FN-05** | Sửa thông tin phiếu khi đang `PENDING_APPROVAL` | Tự động `VOID` yêu cầu duyệt hiện tại và đưa phiếu về `IN_PROGRESS` kèm event lịch sử | ⬜ |
| **TC-FN-06** | Hai thao tác sửa/duyệt đồng thời cùng `ROW_VERSION` | 1 thành công (`ROW_VERSION + 1`), 1 trả `STALE_DATA` | ⬜ |

---

## 2. Kiểm thử hồi quy & Bảo mật (Regression & Security)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` | 0 lỗi mypy/ruff | ⬜ |
| **TC-REG-02** | `uv run pytest tests/unit/test_bug_workflow_engine.py tests/unit/test_bug_workflow_service.py tests/unit/test_ops_incident_service.py` | Toàn bộ pass | ⬜ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ⬜ |
| **TC-SEC-02** | Anti-IDOR đa tầng cho `TASK` nội bộ, Assignee không tự duyệt được phiếu của mình, `notify_user` gọi sau commit | Pass 100% | ⬜ |
