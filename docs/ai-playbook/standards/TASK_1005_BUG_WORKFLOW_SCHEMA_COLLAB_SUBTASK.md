# 1005-bug-workflow-schema-collab-subtask — Schema & Migration mở rộng Luồng Bug (Approver, Collaborators, Sub-task, Checklist & Deadline/Gia hạn)

- Mã: `TASK_1005_BUG_WORKFLOW_SCHEMA_COLLAB_SUBTASK`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 1/4) - Phụ thuộc: 1004 - Nhánh git: `feat/1005-bug-workflow-schema-collab-subtask` Mở rộng mô hình dữ liệu `RECON_SUPPORT_*` (từ Task 1004) trên cả **SQLite** và **Oracle** để luồng Bug hỗ trợ đầy đủ **Người phê duyệt nghiệm thu (`APPROVER_USER_ID` ≠ `ASSIGNEE_USER_ID`)**, **Nhiều người hỗ trợ (`RECON_SUPPORT_COLLAB`)**, **Công việc con đa cấp (`PARENT_TICK

# 1005-bug-workflow-schema-collab-subtask — Schema & Migration mở rộng Luồng Bug (Approver, Collaborators, Sub-task, Checklist & Deadline/Gia hạn)

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 1 (Bước 1/4)
- Phụ thuộc: 1004
- Nhánh git: `feat/1005-bug-workflow-schema-collab-subtask`

## Mục tiêu
Mở rộng mô hình dữ liệu `RECON_SUPPORT_*` (từ Task 1004) trên cả **SQLite** và **Oracle** để luồng Bug hỗ trợ đầy đủ **Người phê duyệt nghiệm thu (`APPROVER_USER_ID` ≠ `ASSIGNEE_USER_ID`)**, **Nhiều người hỗ trợ (`RECON_SUPPORT_COLLAB`)**, **Công việc con đa cấp (`PARENT_TICKET_ID`)**, **Checklist xử lý (`RECON_SUPPORT_CHECKLIST`)**, **Tiến độ %**, **Lý do Block/Reject/Cancel**, **Ngày bắt đầu / Deadline / Deadline gốc bất biến**, và **Yêu cầu xin gia hạn (`RECON_SUPPORT_EXT_REQ`)**.

## Phạm vi
- **`app/db/metadata.py` & Migration `migrations/versions/0045_bug_workflow_ext.py`**:
  - Bổ sung cột vào `RECON_SUPPORT_TICKET`:
    - `TICKET_KIND` (`VARCHAR(20)`, default `'BUG'`, CHECK IN `('BUG', 'TASK')`)
    - `PARENT_TICKET_ID` (`FK -> RECON_SUPPORT_TICKET.ID`, nullable, index `ix_ops_tkt_parent`)
    - `APPROVER_USER_ID` (`FK -> RECON_USER.ID`, nullable, index `ix_ops_tkt_approver`)
    - `START_DATE`, `DUE_DATE`, `ORIGINAL_DUE_DATE` (`DATE` / `DateTime` chuẩn `app/db/dialect.py`, index `ix_ops_tkt_due`)
    - `PROGRESS_PCT` (`Integer`, default `0`, CHECK `0..100`)
    - `BLOCKED_REASON`, `REJECT_NOTE`, `CANCEL_REASON` (`Text`, nullable)
    - `COMPLETED_AT` (`DateTime`, nullable)
    - Cập nhật `CHECK` `STATUS` hỗ trợ trạng thái vòng đời chuẩn: `NEW | TRIAGED | IN_PROGRESS | BLOCKED | PENDING_APPROVAL | FIXED | VERIFIED | CLOSED | CANCELLED`
    - Ràng buộc `CHECK (PARENT_TICKET_ID IS NULL OR PARENT_TICKET_ID <> ID)` và `CHECK (DUE_DATE IS NULL OR START_DATE IS NULL OR DUE_DATE >= START_DATE)`.
  - Thêm 3 bảng mới tương thích SQLite + Oracle:
    1. `RECON_SUPPORT_COLLAB` (`ID`, `TICKET_ID`, `USER_ID`, `ADDED_BY`, `CREATED_AT`, `UNIQUE(TICKET_ID, USER_ID)`).
    2. `RECON_SUPPORT_CHECKLIST` (`ID`, `TICKET_ID`, `TITLE`, `IS_DONE` `'Y'|'N'`, `SORT_ORDER`, `DONE_BY`, `DONE_AT`, `CREATED_AT`).
    3. `RECON_SUPPORT_EXT_REQ` (`ID`, `TICKET_ID`, `REQUESTER_USER_ID`, `APPROVER_USER_ID`, `OLD_DUE_DATE`, `REQUESTED_DUE_DATE`, `REASON`, `STATUS` `'PENDING'|'APPROVED'|'REJECTED'|'VOID'`, `REVIEW_NOTE`, `REVIEWED_BY`, `REVIEWED_AT`, `CREATED_AT`).
  - Thêm bảng lịch sử thay đổi bất biến theo trường `RECON_SUPPORT_EVENT` (`ID`, `TICKET_ID`, `ACTOR_USERNAME`, `EVENT_CODE`, `DETAIL_JSON`, `CREATED_AT`) phục vụ tab Lịch sử trên chi tiết phiếu mà không làm phình `RECON_AUDIT_LOG`.
- **Schemas & Data Model Explorer**:
  - `app/schemas/ops_incident.py`: mở rộng DTOs (`OpsTicketCreateDTO` hỗ trợ `ticket_kind`, `parent_ticket_id`, `approver_user_id`, `collaborator_ids`, `start_date`, `due_date`; `OpsChecklistItemDTO`, `OpsExtensionRequestDTO`, `OpsExtensionReviewDTO`, `OpsTicketTransitionDTO`).
  - `app/schemas/errors.py`: bổ sung `OPS_SELF_APPROVAL_FORBIDDEN`, `OPS_PARENT_CYCLE_DETECTED`, `OPS_INVALID_TRANSITION`, `OPS_PENDING_EXTENSION_EXISTS`.
  - `app/services/schema_inspector.py`: mô tả bảng mới + chạy `uv run poe schema-introspect`.

## Ngoài phạm vi
- Chưa viết UI mới hoặc State Machine service nghiệp vụ chi tiết (làm ở Task `1006`, `1007`).
- Không xóa hoặc làm mất tương thích dữ liệu phiếu đã tạo ở Task `1004`.

## Thiết kế
- `docs/DESIGN_SYSTEM.md`, `app/db/metadata.py`, `docs/tasks/1004-ops-incidents-and-execution-logs/task.md`.

## Spec liên quan
- WorkHub P0 Master Spec mục 5–6 (Data Dictionary, CHECK/UNIQUE constraints, Locking & Events).

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/db/metadata.py` (`recon_approval_instance`, `recon_support_ticket`), `migrations/versions/0044_ops_incidents.py`, `app/services/schema_inspector.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Jira Software / Jira Service Management** | Sub-task, Watchers/Collaborators, Due date tách khỏi Original Estimate, Issue History chi tiết theo field. | Cấu hình workflow scheme & custom field quá nặng cho đội vận hành < 100 người. | Giữ `PARENT_TICKET_ID`, `ORIGINAL_DUE_DATE` vs `DUE_DATE`, và `RECON_SUPPORT_EVENT` gọn theo `RECON_SUPPORT_TICKET`. |
| **Linear (Sub-issues & Relations)** | Sub-issue gọn, progress tự tính, không phân mảnh quá sâu. | Thiếu lớp phê duyệt nghiệm thu (`Approver <> Assignee`) và quy trình xin gia hạn chính thức. | Bổ sung `APPROVER_USER_ID` và bảng `RECON_SUPPORT_EXT_REQ` có khóa tránh 2 yêu cầu `PENDING` song song. |
| **WorkHub P0 PostgreSQL Spec** | Chặt chẽ `CHECK`, partial unique `WHERE status='PENDING'`, history bất biến. | Dùng `UUID` PK và `PostgreSQL`-only `partial unique` không chạy trên SQLite/Oracle cũ. | Dùng `pk_id_column()` integer + check trùng `PENDING` trong transaction service kèm `ROW_VERSION` (đạt cả SQLite & Oracle). |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: chuẩn bảng `*_EVENT` bất biến + extension request tái sử dụng cấu trúc `ROW_VERSION` / `RECON_LOOKUP_CODE` cho mọi danh mục mới (`OPS_SUPPORT_TEAM`).
  - Điểm buộc hardcode (nếu có) & lý do: tập enum `STATUS`, `TICKET_KIND`, `EXT_STATUS` bắt buộc khớp `CHECK` constraint DB để đảm bảo toàn vẹn dữ liệu ở tầng CSDL.

## Quyết định kiến trúc
1. Giữ khóa chính `pk_id_column()` (BigInteger/Integer SQLite) thay cho UUID để đồng nhất 100% với 102 bảng hiện có của ReconHub trên cả SQLite và Oracle Thin.
2. Backfill dữ liệu phiếu cũ của Task 1004 an toàn (`TICKET_KIND='BUG'`, `PROGRESS_PCT=0` hoặc `100` nếu đã `CLOSED`, `ORIGINAL_DUE_DATE=DUE_DATE`) không cần xóa DB.

## Các bước
### Bước 1 — Thiết kế Metadata, Error Codes & Pydantic DTOs
- Làm: Thêm cột/bảng mới vào `app/db/metadata.py`, `app/schemas/errors.py`, `app/schemas/ops_incident.py`, `app/services/schema_inspector.py`.
- Test viết trước: `tests/unit/test_bug_workflow_schema.py` (compile DDL SQLite & Oracle, validate DTOs & CHECK bounds).
- Kiểm tra: `uv run pytest tests/unit/test_bug_workflow_schema.py -q` → xanh.

### Bước 2 — Viết Alembic Migration `0045` (SQLite batch mode + Oracle) & Đồng bộ Data Model Explorer
- Làm: Viết `migrations/versions/0045_bug_workflow_ext.py` (không dùng `res.lastrowid`), chạy `uv run poe db-migrate`, `uv run poe schema-introspect`, cập nhật `test_schema_inspector.py` / `test_page_data_model.py` theo số lượng bảng/cột mới.
- Test viết trước: Test roundtrip `upgrade -> downgrade -> upgrade` trên SQLite + kiểm tra drift = 0.
- Kiểm tra: `uv run pytest tests/unit/test_bug_workflow_schema.py tests/unit/test_schema_inspector.py tests/unit/test_page_data_model.py -q` & `uv run poe schema-introspect --check` → xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check` xanh.
- [ ] DDL SQLite và Oracle compile không lỗi; `upgrade -> downgrade -> upgrade` pass.
- [ ] `uv run poe schema-introspect --check` không báo stale; `/data-model` hiển thị đủ cột/bảng mới.

### Data Model Impact
- [ ] Migration `0045_bug_workflow_ext.py` cập nhật.
- [ ] DB model (`app/db/metadata.py`) cập nhật.
- [ ] `uv run poe schema-introspect` đã chạy và commit `schema-manifest.json`, `schema-history.json`.
- [ ] Schema drift = 0.
- [ ] Regression tests `test_schema_inspector.py` & `test_page_data_model.py` pass.

## Câu hỏi mở
- Không có.
