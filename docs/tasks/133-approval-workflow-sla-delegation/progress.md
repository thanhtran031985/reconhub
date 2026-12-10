# Tiến độ — 133-approval-workflow-sla-delegation

Trạng thái: ✅ (Hoàn tất 5/5 bước, khắc phục 13/13 điểm Ponytail Review, xanh toàn bộ unit tests + security + schema + Playwright E2E)

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema `RECON_APPROVAL_DELEGATION`, Cột SLA/Bulk/Quorum/Issue, Migration `0038` & Data Model Explorer | ✅ | 2026-12-10 | |
| 2 | Engine SLA (`WALL_CLOCK` / `BUSINESS_HOURS`), Quorum & Giải quyết Ủy quyền vắng mặt | ✅ | 2026-12-10 | |
| 3 | Entity Adapter Registry (`OCR_DOC` + `ISSUE`), Service Delegation/Reassign/Bulk & Worker SLA Đa kênh | ✅ | 2026-12-10 | |
| 4 | Nâng cấp Sơ đồ luồng trực quan & Drawer Ủy quyền trên `/approval-workflows` | ✅ | 2026-12-10 | |
| 5 | Duyệt hàng loạt `/ocr-documents`, Tích hợp Phê duyệt `/issues` & Playwright E2E 100% Action | ✅ | 2026-12-10 | |

## Nhật ký
- **2026-12-10 — Khởi tạo**: Đóng Task 132 (`✅`, merge vào `main` tại `0d1f036`), tách nhánh `feat/133-approval-workflow-sla-delegation`, lưu `plan.md` đã duyệt.
- **2026-12-10 — Bước 1**: Thêm bảng `RECON_APPROVAL_DELEGATION`, mở rộng cột SLA/Bulk/Quorum/Escalation trên `RECON_APPROVAL_POLICY_STEP` & `RECON_APPROVAL_STEP_TASK` và cột `APPROVAL_INSTANCE_ID`, `APPROVAL_STATE` trên `RECON_ISSUE`; migration `0038_approval_sla_delegation.py` (SQLite batch mode & Oracle), DTOs + ErrorCodes, tái sinh `schema-manifest.json` (`91 tables`, `1276 columns`, `119 FKs`, `174 events`, 0 drift) — **117 passed**.
- **2026-12-10 — Bước 2**: Xây dựng pure engine `app/engine/approval_sla.py` (`BusinessHoursConfig`, `compute_sla_due_at`, `classify_sla_urgency`, `detect_delegation_cycle`, `resolve_delegated_approvers`) và mở rộng `app/engine/approval_rules.py` (`ISSUE_DYNAMIC_FIELDS`, `build_issue_eval_context`, `compute_issue_snapshot_sha256`, `resolve_step_approver_details`, Linter SLA/Quorum, Simulator) — **31 passed**.
- **2026-12-10 — Bước 3 & 4A**: Xây dựng `app/services/approval_adapters.py` (`OCR_DOC` + `ISSUE`), mở rộng `approval_repo.py` & `approval_workflow.py` (Delegation CRUD, Admin Reassign, Bulk Approve `ALLOW_BULK`, Worker `process_due_approval_slas` đa kênh `IN_APP`/`EMAIL`/`CHAT` sau commit), tích hợp `worker/runner.py`, `app/services/chat.py`, `app/services/issue.py` (**31 passed**); nâng cấp `approval_flow_diagram.py` (nhánh SLA, đồng hồ 3 mức, nhãn ủy quyền, nút Admin Reassign) & tạo `approval_delegation_drawer.py` (**17 passed**).
- **2026-12-10 — Bước 4B, 5 & Ponytail Review**: Hoàn tất Step Inspector GĐ2 + phân hệ `ISSUE` + Drawer Ủy quyền trên `/approval-workflows`, Bulk Approve + Ủy quyền + Admin Reassign trên `/ocr-documents`, tích hợp Phê duyệt nhiều cấp & `?issue_id=` trên `/issues`; khắc phục trọn vẹn 13/13 điểm Ponytail Review (SLA scan window, savepoint `AUTO_SKIP_IF_CLEAN`, reset `CREATED_AT`, khóa `APPROVED`/Run-Result trên `ISSUE`, chặn giả mạo `from_user_id`, kiểm quyền menu/ownership, pure-engine Maker–Checker delegation, optimistic lock `admin_reassign`, 0-N+1 bulk preload, `conn.engine`, `ISSUE` templates dry-run, `/issues` bulk error alert, tách `get_delegation_form_options` khỏi trang OCR). Xanh toàn bộ `mypy` (288 files), `ruff`, `security-check` (6/6), `schema-introspect --check`, `memory-check` và Playwright E2E.
