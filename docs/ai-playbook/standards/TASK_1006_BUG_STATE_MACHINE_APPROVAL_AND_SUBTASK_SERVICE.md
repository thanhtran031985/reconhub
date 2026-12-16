# 1006-bug-state-machine-approval-and-subtask-service — Nghiệp vụ State Machine chặt, Nghiệm thu (Chống tự duyệt), Checklist, Sub-task & Xin gia hạn Bug

- Mã: `TASK_1006_BUG_STATE_MACHINE_APPROVAL_AND_SUBTASK_SERVICE`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 2/4) - Phụ thuộc: 1004, 1005 - Nhánh git: `feat/1006-bug-state-machine-approval-and-subtask-service` Xây dựng tầng engine thuần và service nghiệp vụ chặt chẽ (học chuẩn WorkHub P0 + giữ tương thích SQLite/Oracle của ReconHub) cho toàn bộ vòng đời xử lý Bug: **State Machine chuyển trạng thái hợp lệ**, **chống tự duyệt (`approver_id <> assignee_id`)**, **Sub-

# 1006-bug-state-machine-approval-and-subtask-service — Nghiệp vụ State Machine chặt, Nghiệm thu (Chống tự duyệt), Checklist, Sub-task & Xin gia hạn Bug

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 2/4)
- Phụ thuộc: 1004, 1005
- Nhánh git: `feat/1006-bug-state-machine-approval-and-subtask-service`

## Mục tiêu
Xây dựng tầng engine thuần và service nghiệp vụ chặt chẽ (học chuẩn WorkHub P0 + giữ tương thích SQLite/Oracle của ReconHub) cho toàn bộ vòng đời xử lý Bug: **State Machine chuyển trạng thái hợp lệ**, **chống tự duyệt (`approver_id <> assignee_id`)**, **Sub-task tối đa 5 cấp chống cycle**, **Checklist xử lý**, **Xin & duyệt gia hạn deadline** giữ `ORIGINAL_DUE_DATE`, **Tạo mới / Giao xử lý Bug trực tiếp**, **khóa phiếu đã đóng**, và **ACL phân biệt `BUG` vs `TASK`**.

## Phạm vi
- **`app/engine/bug_workflow.py` (hàm thuần)**:
  - State transition validator:
    - `NEW / TRIAGED → IN_PROGRESS` (bắt đầu xử lý)
    - `NEW / TRIAGED / IN_PROGRESS → BLOCKED` (bắt buộc nhập `blocked_reason`)
    - `BLOCKED → IN_PROGRESS` (tiếp tục xử lý)
    - `IN_PROGRESS / BLOCKED / FIXED → PENDING_APPROVAL` (gửi nghiệm thu; yêu cầu `approver_id <> assignee_id` và ghi nhận hướng xử lý)
    - `PENDING_APPROVAL → VERIFIED` (duyệt nghiệm thu hoàn tất, ghi `COMPLETED_AT`, `PROGRESS_PCT = 100`)
    - `PENDING_APPROVAL → IN_PROGRESS` (từ chối/trả lại, bắt buộc `reject_note`)
    - `NEW / TRIAGED / IN_PROGRESS / BLOCKED / PENDING_APPROVAL → CANCELLED` (người tạo hoặc Admin hủy, bắt buộc `cancel_reason`)
    - `VERIFIED → CLOSED` (đóng phiếu, bất biến sau đóng).
  - Hàm thuần tính cờ `is_overdue(due_date, status, today_vn)` theo múi giờ `Asia/Ho_Chi_Minh` (không lưu status `OVERDUE` vào DB).
  - Hàm kiểm tra `detect_parent_cycle(parent_chain, max_depth=5)`.
- **`app/repo/ops_incident_repo.py` & `app/services/ops_incident.py`**:
  - Tạo phiếu/giao bug trực tiếp (`create_assigned_bug_or_task`): gán `ASSIGNEE_USER_ID`, `APPROVER_USER_ID` (mặc định người giao; nếu giao cho chính mình bắt buộc chọn `approver_user_id` khác), `COLLABORATORS`, `START_DATE`, `DUE_DATE` (`ORIGINAL_DUE_DATE = DUE_DATE`).
  - Liệt kê phiếu theo scope mới: `scope="reported"` (Tôi gửi), `scope="assigned"` (Giao cho tôi — Assignee hoặc Collaborator), `scope="pending_approval"` (Chờ tôi duyệt nghiệm thu / gia hạn), `scope="all"` (Admin điều phối).
  - Kiểm tra quyền chặt ở server-side: Assignee **không** được tự sửa `DUE_DATE` (phải qua xin gia hạn), **không** được tự duyệt; Edit thông tin phạm vi khi phiếu đang `PENDING_APPROVAL` sẽ tự động `VOID` yêu cầu duyệt hiện tại và mở lại `IN_PROGRESS`; phiếu `VERIFIED`/`CLOSED`/`CANCELLED` cấm mọi mutation.
  - Checklist CRUD (`add_checklist_item`, `toggle_checklist_item`, `delete_checklist_item`) cho Participant / Admin.
  - Luồng Gia hạn (`request_due_extension`, `review_due_extension`): chặn > 1 yêu cầu `PENDING` trên cùng phiếu; khi Approve cập nhật `DUE_DATE` mới nhưng giữ nguyên `ORIGINAL_DUE_DATE`.
  - Admin chuyển người duyệt (`transfer_ticket_approver` <> `assignee_id`) có audit & notify người duyệt cũ/mới.
  - Cho phép sửa comment của chính mình trong **15 phút** (cấu hình được), khóa sau 15 phút hoặc khi phiếu đóng.
  - Mọi mutation ghi `RECON_SUPPORT_EVENT` + `RECON_AUDIT_LOG` trong transaction và chỉ gọi `notify_user` **SAU** khi `eng.begin()` commit (`DB-002`).

## Ngoài phạm vi
- Giao diện Dash mới (`/ops-incidents`, `/my-incidents`, Tab Chờ duyệt, Kanban) thuộc Task `1007`, `1008`.
- Lịch tháng & Job nhắc hạn Worker thuộc Task `1009`.

## Thiết kế
- `docs/specs/02_security_rbac.md`, `app/services/ops_incident.py`, `app/engine/approval_rules.py`.

## Spec liên quan
- WorkHub P0 mục 1.2, 3, 4, 6.1, 9 (F01–F10) và bộ TC01–TC27 (loại trừ HR/PostgreSQL-only).

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/approval_rules.py` (state machine & chống tự duyệt `APPROVAL_MAKER_CHECKER_VIOLATION`), `app/services/ops_incident.py` (`ROW_VERSION` optimistic lock, `DB-002` post-commit notify), `app/core/time.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **GitLab Issues & Epics** | Tách Assignee vs Reviewer/Approver; Confidential issue; System notes lịch sử tự động khi đổi hạn/trạng thái. | Không bắt buộc lý do trả lại hay luồng duyệt gia hạn chính thức. | Ghi system event `RECON_SUPPORT_EVENT` tự động + bắt buộc `reject_note`/`blocked_reason`. |
| **Jira Workflow Transitions** | Chặn nhảy cóc trạng thái bằng Transition Guards & Post-functions. | Validator JSON quá phức tạp cho đội nhỏ. | Pure `validate_transition()` Python table nhỏ gọn dễ kiểm thử unit 100%. |
| **WorkHub P0 Service Contract** | Cấm tự duyệt, giữ `original_due`, void approval khi sửa giữa chừng, ACL participant strict. | Gợi ý cấm Admin xem toàn bộ nội dung ngay cả với bug hệ thống. | Với `TICKET_KIND='BUG'`, Admin vẫn xem để điều phối team; với `TICKET_KIND='TASK'` áp dụng ACL participant strict. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: `app/engine/bug_workflow.py` (transition table, cycle guard max-depth tham số hóa, `is_overdue` thuần theo timezone) dùng được cho cả `/ops-incidents`, `/my-incidents`, Worker nhắc hạn (`1009`) và Báo cáo (`1010`); cửa sổ sửa comment `15 phút` đọc qua cấu hình/tham số.
  - Điểm buộc hardcode (nếu có) & lý do: bảng chuyển trạng thái chuẩn `ALLOWED_TRANSITIONS` gắn trực tiếp với CHECK constraint DB.

## Quyết định kiến trúc
1. Giữ nguyên hàm `triage_support_ticket` cũ tương thích cho thao tác gán `TEAM_CODE` / `PRIORITY` / `ROOT_CAUSE` / `FIX_GUIDE` của Admin, còn mọi thay đổi `STATUS` nghiệm thu/tạm dừng/hủy đi qua `transition_support_ticket` tuân thủ State Machine chặt.
2. Sub-task có vòng đời độc lập, hoàn thành tất cả sub-task **không** tự động đóng task cha (tránh đóng nhầm khi bug gốc còn bước kiểm thử tích hợp).

## Các bước
### Bước 1 — Pure Engine `app/engine/bug_workflow.py` (TDD)
- Làm: Cài đặt transition guards, anti-self-approval check, `detect_parent_cycle` (≤ 5 cấp), `is_overdue` (VN timezone), validate gia hạn (`requested_due > old_due`).
- Test viết trước: `tests/unit/test_bug_workflow_engine.py` bao phủ mọi chuyển trạng thái hợp lệ/cấm, cycle, overdue, self-approval.
- Kiểm tra: `uv run pytest tests/unit/test_bug_workflow_engine.py -q` → xanh.

### Bước 2 — Repo & Service Sub-task, Checklist, Gia hạn, Chuyển duyệt & ACL (TDD)
- Làm: Mở rộng `app/repo/ops_incident_repo.py` (0 N+1 query với `chunked_ints` cho collaborators/checklist/subtasks count) và `app/services/ops_incident.py`.
- Test viết trước: `tests/unit/test_bug_workflow_service.py` (khớp TC01–TC15, TC20, TC23, TC25: cycle, self-approval 422, assignee edit due 403, concurrent `ROW_VERSION` 409, void pending approval khi creator sửa scope, extension double-pending 409, `notify_user` sau commit).
- Kiểm tra: `uv run pytest tests/unit/test_bug_workflow_service.py tests/unit/test_ops_incident_service.py -q` → xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check` xanh.
- [ ] Pass 100% test state machine, anti-self-approval, chống cycle ≤ 5 cấp, gia hạn giữ `ORIGINAL_DUE_DATE`, `ROW_VERSION` conflict và anti-IDOR.
- [ ] Không có exception lọt ra ngoài `@service`; `notify_user` luôn chạy ngoài transaction DB.

### Data Model Impact
- [x] Task không thay đổi thêm database schema (đã chuẩn bị ở Task `1005`).

## Câu hỏi mở
- Không có.
