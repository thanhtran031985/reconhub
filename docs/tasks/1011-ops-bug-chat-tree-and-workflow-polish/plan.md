# Implementation Plan — 1011-ops-bug-chat-tree-and-workflow-polish

## Giả định đang dùng
1. **Chat trên `RECON_SUPPORT_COMMENT` (không dùng phòng `/chat`)**: Mở rộng bảng `RECON_SUPPORT_COMMENT` thêm `REPLY_TO_COMMENT_ID`, `IS_DELETED`, `ATTACHMENT_ID` (lưu file qua `RECON_SUPPORT_ATTACHMENT`). Upload file/ảnh trong khung chat và Enter gửi tin **im lặng cập nhật thẳng khung chat (không bắn `toast_success` / `RECON_NOTIFICATION`)**.
2. **Tự hoàn tất khi `Assignee == Approver`**: Chỉ cho phép `IN_PROGRESS -> VERIFIED` (hoặc `PENDING_APPROVAL -> VERIFIED`) khi `assignee_user_id == approver_user_id`; nếu khác người vẫn giữ chặt `OPS_SELF_APPROVAL_FORBIDDEN`.
3. **Rollup % cha & Cascade Hủy**: Trung bình cộng `PROGRESS_PCT` của các con chưa `CANCELLED` (làm tròn `round`); hủy cha -> cascade hủy mọi con chưa terminal (`!= VERIFIED/CLOSED/CANCELLED`); hủy con -> chỉ tính lại % cha.
4. **Cây Cha–Con trên List & Table**: Phân trang Table đếm theo **phiếu cha gốc** (`page_size=20` phiếu cha/trang) rồi hydrate toàn bộ cây con thuộc các cha trên trang đó, lồng thụt cấp dưới cha.

## Benchmark nội bộ & so sánh chuẩn ngành
- **Nội bộ ReconHub**: Tái sử dụng `RECON_SUPPORT_ATTACHMENT` (download `/download/support-attachment/<id>` đã có sẵn `no-store` + `nosniff` + ACL), `chunked_ints`, `write_audit_log`, `dmc.Slider`.
- **So sánh**: Giữ `RECON_SUPPORT_COMMENT` gọn nhẹ hơn hẳn việc gắn phòng `RECON_CHAT_ROOM` tách rời (tránh đẻ dữ liệu trùng và notification dư).

## Kiểm soát `ponytail-review` & Learning Memory
- Cập nhật Data Model Explorer đầy đủ theo rule Task 31 (`0046_ops_comment_chat_ext.py`, `uv run poe schema-introspect`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).
- Không đẻ N+1 khi hydrate cây con & reply map (dùng `chunked_ints`).
- Tuân thủ `CAND-UI-004`/`005`, `UI-013`, `test_dark_mode73.py`, `test_ui_hygiene_guards.py`.

## Kế hoạch thực hiện
1. **Bước 1 — Migration `0046` + Engine + Repo/Service (TDD)**:
   - Cập nhật `app/db/metadata.py`, tạo `migrations/versions/0046_ops_comment_chat_ext.py`, chạy `db-migrate` & `schema-introspect`.
   - Cập nhật `app/engine/bug_workflow.py` (`validate_approver_assignee` cho phép optional `allow_same`, `compute_parent_progress_from_children`).
   - Cập nhật `app/schemas/ops_incident.py`, `app/repo/ops_incident_repo.py`, `app/services/ops_incident.py` (triage/escalate đầy đủ trường, cascade hủy cha->con, rollup % cha, upload file chat + reply + xóa mềm, tree pagination).
   - Viết & chạy `tests/unit/test_bug_workflow_polish.py` + Data Model tests.
2. **Bước 2 — UI: Tab Chat riêng, Slider %, Triage đủ trường, Cây Cha–Con & E2E**:
   - Cập nhật `app/ui/components/ops_ticket_view.py`, `app/ui/pages/ops_incidents.py`, `app/ui/pages/my_incidents.py`, `app/ui/assets/custom.css`.
   - Bổ sung kiểm thử Playwright trong `tests/e2e/test_ops_incidents_e2e.py`.
   - Chạy toàn bộ `typecheck`, `lint`, `security-check`, `memory-check`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`, `ponytail-review`, đóng task `✅` và merge vào `main`.
