# Kế hoạch — 1005-bug-workflow-schema-collab-subtask

## Mục tiêu & Phạm vi
Hoàn thiện tầng Schema (SQLAlchemy Core), Mã lỗi, Pydantic DTOs, Alembic Migration `0045_bug_workflow_ext` (SQLite batch mode + Oracle Thin) và đồng bộ Data Model Explorer cho toàn bộ Giai đoạn 1 mở rộng luồng Bug & Giao việc (Approver/Maker-Checker, Collaborators, Sub-task 1 cấp, Checklist, Deadline & Gia hạn, Timeline Event). Không thay đổi UI hoặc thêm service/API ngoài phạm vi schema ở Task 1005 (các task 1006–1010 sẽ dùng schema này).

## Đối chiếu Benchmark 2 chiều
- **Nội bộ codebase**:
  - Tái sử dụng quy ước `pk_id_column()`, `BigInteger().with_variant(Integer, "sqlite")`, `UniqueConstraint`, `CheckConstraint`, `Index`, `ondelete="CASCADE"`/`"SET NULL"` từ `app/db/metadata.py` (`RECON_SUPPORT_*`, `RECON_APPROVAL_*`).
  - Tái sử dụng pattern `migrations/versions/0038_approval_sla_delegation.py` (`sa.inspect(bind)`, `with op.batch_alter_table("...") as batch_op:` dùng nháy kép đúng chuẩn AST parser của `app/services/schema_inspector.py`, và helper `_drop_matching_check_constraints` / `_drop_matching_fk` cho SQLite downgrade an toàn).
  - Tái sử dụng `OpsSupportTicketCreateDTO` / `OpsTicketTriageDTO` / `OpsSupportTicketFilterDTO` trong `app/schemas/ops_incident.py` với giá trị mặc định tương thích ngược hoàn toàn cho Task 1004 (`/ops-incidents`, `/my-incidents`, `shell.py`).
- **Chuẩn ngành (Jira Sub-task + Linear Cycles/Deadlines + GitLab/YouTrack Approver & Audit Events)**:
  - *Cây công việc (1 cấp vs Đệ quy N cấp)*: chọn `PARENT_TICKET_ID` self-FK với ràng buộc 1 cấp (`parent` của task con không được có `parent`, tránh cycle/CTE đệ quy nặng trên SQLite + Oracle). Nhược điểm: không hỗ trợ 3+ cấp lồng nhau — phù hợp nhu cầu Task 1005–1008.
  - *Collaborators & Checklist (JSON column vs Bảng quan hệ chuẩn hóa)*: chọn bảng riêng `RECON_SUPPORT_COLLAB` (unique `(TICKET_ID, USER_ID)`) và `RECON_SUPPORT_CHECKLIST` để query theo user (`WHERE USER_ID = :uid` ở Task 1007/1009) không cần full-table JSON scan trên Oracle/SQLite.
  - *Gia hạn & Timeline (Event log riêng vs gộp chung comment)*: tách `RECON_SUPPORT_EXT_REQ` (luồng 1 pending/ticket có CHECK `REQUESTED_DUE_DATE > OLD_DUE_DATE`) và `RECON_SUPPORT_EVENT` (audit dòng thời gian có cấu trúc) thay vì nhồi vào `RECON_SUPPORT_COMMENT`.

## Thiết kế tái sử dụng & Quy tắc Learning Memory
- Áp dụng bài học **`DB-002`**: không dùng `res.lastrowid`; trong `downgrade()` của SQLite `batch_alter_table`, drop toàn bộ index, check constraint và FK trước khi `drop_column`; dùng `sa.Date()` (an toàn cả SQLite lẫn Oracle).
- Giữ `STATUS_META` trong `app/ui/components/ops_ticket_view.py` đồng bộ với `VALID_TICKET_STATUSES` mới để không vỡ render UI hiện tại.
- Không hardcode danh sách trạng thái rải rác — xuất tập hằng chuẩn từ `app/schemas/ops_incident.py`.

## Kiểm soát `ponytail-review`
- Không lặp logic DTO/Check constraint; giữ tên constraint ngắn gọn (`<= 30` ký tự cho Oracle compatibility).
- Mọi ràng buộc toàn vẹn cốt lõi (`PROGRESS_PCT` 0..100, `DUE_DATE >= START_DATE`, `REQUESTED_DUE_DATE > OLD_DUE_DATE`, `PARENT_TICKET_ID <> ID`, `UNIQUE(TICKET_ID, USER_ID)`) đặt ở cả SQL `CheckConstraint`/`UniqueConstraint` và Pydantic validator.
- Bảo đảm `0045_bug_workflow_ext` an toàn re-run (`sa.inspect`) và `downgrade()` trả lại nguyên trạng schema `0044_ops_incidents`.

## Các bước thực hiện
1. **Bước 1 — Thiết kế Metadata, Error Codes & Pydantic DTOs (TDD)**:
   - Viết `tests/unit/test_bug_workflow_schema.py` (DDL SQLite + Oracle, CheckConstraint, DTO validation, backward compatibility).
   - Cập nhật `app/db/metadata.py` (11 cột mới + 3 index + CheckConstraint trên `RECON_SUPPORT_TICKET`; thêm 4 bảng `RECON_SUPPORT_COLLAB`, `RECON_SUPPORT_CHECKLIST`, `RECON_SUPPORT_EXT_REQ`, `RECON_SUPPORT_EVENT`).
   - Cập nhật `app/schemas/errors.py`, `app/schemas/ops_incident.py`, `app/ui/components/ops_ticket_view.py` (`STATUS_META`), `app/services/schema_inspector.py` (`TABLE_DESCRIPTIONS`).
2. **Bước 2 — Alembic Migration `0045` & Data Model Explorer (TDD)**:
   - Bổ sung test migration roundtrip `upgrade -> downgrade -> upgrade` kèm seed dữ liệu Task 1004 và `check_live_drift`.
   - Tạo `migrations/versions/0045_bug_workflow_ext.py` (`down_revision = "0044_ops_incidents"`).
   - Chạy `uv run poe db-migrate`, `uv run poe schema-introspect`, cập nhật assertion thống kê ở `tests/unit/test_schema_inspector.py` & `tests/unit/test_page_data_model.py`, chạy toàn bộ kiểm tra và `ponytail-review` để đóng task.
