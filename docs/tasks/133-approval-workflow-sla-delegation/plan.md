# Kế hoạch triển khai — 133-approval-workflow-sla-delegation

## 1. Tra cứu bài học (`docs/ai-memory/`) & Kiểm soát đầu vào
```text
Applicable lessons:
- DB-002 (active, high): Tương thích Oracle/SQLite trong Alembic migration (không dùng res.lastrowid), chia lô IN với chunked_ints và tách notify_user ra sau commit.
- SEC-001 (active, high): Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI, không khóa chết nhánh SEND_BACK/REJECT khi lệch SHA-256, dùng expected_row_version cho mọi lệnh UPDATE.
- UI-001 (active, high): Không import chéo giữa các module trong app/ui/pages/; tách component dùng chung sang app/ui/components/.
- UI-007 / UI-008 / UI-010 / UI-011 / UI-013 / UI-014 / UI-015: Nhãn sạch không ví dụ; Switch/Checkbox canh giữa (.rh-inline-switch-cell); không dùng .mantine-Tabs-panel[data-active]; CRUD Modal/Drawer bền vững qua F5; Progress/Spinner cho tác vụ Bulk; không dựng Alert thừa & gom nút cùng 1 hàng toolbar với dấu |; chống vòng lặp ALL Inputs & bảo toàn cờ can_edit trên dcc.Store.

Pre-implementation checks:
- Migration 0038 dùng SQLite batch_alter_table + tương thích Oracle DDL, không dùng res.lastrowid; có index (STATUS, DUE_AT) trên RECON_APPROVAL_STEP_TASK.
- Tách toàn bộ gửi thông báo (IN_APP, EMAIL, CHAT) và audit hậu xử lý sang sau khi transaction DB đã commit (DB-002).
- Kiểm tra Maker-Checker ở tầng Service cho cả người nhận ủy quyền và Bulk Approval; giữ khóa sửa/xóa quy trình đang bật (SEC-001).
- Không trộn static Input với dynamic Input trong callback trên /ocr-documents, /issues, /approval-workflows (CAND-UI-005).
- Drawer Ủy quyền vắng mặt tách thành component dùng chung trong app/ui/components/ để /approval-workflows và /ocr-documents cùng tái sử dụng (UI-001).

Planned regression guards:
- tests/unit/test_approval_schema_migration.py (upgrade -> downgrade -> upgrade + Oracle DDL + schema-introspect --check)
- tests/unit/test_approval_sla_and_delegation.py (giờ hành chính VN qua cuối tuần, chặn vòng lặp ủy quyền A->B->A, chặn tự duyệt qua ủy quyền, QUORUM K/M)
- tests/unit/test_approval_worker_sla.py (idempotent REMINDED_AT/ESCALATED_AT, 3 chế độ WARN_ONLY/ESCALATE_TO/AUTO_SKIP_IF_CLEAN, đa kênh IN_APP/EMAIL/CHAT)
- tests/unit/test_approval_workflow_service.py (CRUD delegation, admin_reassign, bulk_approve ALLOW_BULK, adapter ISSUE end-to-end)
- tests/e2e/test_approval_workflows_e2e.py & tests/e2e/test_issues_approval_e2e.py (full-action 100%, rAF < 1500 ms, Light & Dark)
```

## 2. Benchmark & Reference (Internal + Big Tech)
- **Chức năng tương tự trong codebase**:
  - `worker/runner.py` (`run_integration_cycle`): gắn thêm `process_due_approval_slas` vào vòng quét sẵn có.
  - `app/services/notification.py`, `app/services/mail_dispatcher.py` (`dispatch_event_mail`), `app/services/chat.py`: 3 kênh thông báo nội bộ sẵn có.
  - `app/services/issue.py` & `app/ui/pages/issues.py`: phân hệ Chênh lệch đối soát để tái sử dụng `ENTITY_TYPE = 'ISSUE'`.
  - `app/ui/components/approval_flow_diagram.py`: nâng cấp nhánh phụ SLA/Escalation, badge `Quorum K`/`Bulk`, đồng hồ SLA 3 mức và nhãn ủy quyền `user_A ⇄ user_B`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Tipalti / Coupa AP (Visual SLA & Escalation)** | Nhánh SLA gắn ngay cạnh bước duyệt, đồng hồ 3 mức màu, tự leo thang tránh ngâm phiếu | Cấu hình lịch ca kíp đa múi giờ nặng nề cho app nội bộ 1 múi giờ | Nhánh SLA trực tiếp trên Step Card + 2 chế độ lịch (`WALL_CLOCK` / `BUSINESS_HOURS` VN cấu hình được) + 3 hành động quá hạn qua `worker/runner.py` |
| **Workday / SAP Concur (Time-bound Delegation + SoD)** | Ủy quyền theo khoảng thời gian, lọc phạm vi, chặn tự duyệt nếu người nhận trùng người lập phiếu và ghi vết cả 2 người | Ủy quyền bắc cầu nhiều tầng (`A → B → C`) phức tạp, khó kiểm toán | Ủy quyền 1 tầng trực tiếp (`A → B`, chặn bắc cầu/vòng lặp), kiểm tra Maker–Checker theo từng hồ sơ và hiển thị `user_B (ủy quyền từ user_A)` |
| **Ramp / Linear Triage (Controlled Bulk Approval)** | Cho phép lãnh đạo duyệt nhanh nhiều hồ sơ rủi ro thấp, khóa bước kiểm tra gốc đầu tiên | Nếu mở bulk mọi cấp dễ duyệt mù chứng từ | Cờ `ALLOW_BULK` cấu hình riêng từng cấp (mặc định tắt ở Cấp 1, Admin chủ động bật cho cấp lãnh đạo) |

- **Thiết kế tái sử dụng & chống hardcode**:
  - `app/services/approval_adapters.py`: Entity Approval Adapter Registry (`OCR_DOC` + `ISSUE`).
  - `app/ui/components/approval_delegation_drawer.py`: Drawer Ủy quyền vắng mặt dùng chung cho `/approval-workflows` và `/ocr-documents`.
  - Khung giờ hành chính (`08:00–17:30`, T2–T6, ngày nghỉ lễ nội bộ) cấu hình được qua `RECON_APP_SETTING` / `app/core/config.py`.
  - Điểm cố định có chủ đích: ủy quyền 1 tầng trực tiếp (`FROM_USER → TO_USER`) để đảm bảo truy vết kiểm toán rõ ràng và truy vấn `O(1)`.

## 3. Ponytail Design Checks (Lean / Scale / Security)
- **Reuse**: tái sử dụng `chunked_ints`, `notify_user`, `dispatch_event_mail`, `approval_flow_diagram.py`, `approval_rules.py`, `approval_repo.py`.
- **Scale**: quét SLA qua index `(STATUS, DUE_AT)` với cờ idempotent `REMINDED_AT` / `ESCALATED_AT`; `bulk_approve_entities` nạp theo lô (`chunked_ints`), 0 N+1; gắn `APPROVAL_INSTANCE_ID` trên `RECON_ISSUE`.
- **Security & RBAC**: user thường chỉ quản lý ủy quyền của chính mình (`FROM_USER_ID == ctx.user_id`), chỉ `ADMIN` quản lý hộ & `admin_reassign_step_task` (bắt buộc lý do + ghi `RECON_AUDIT_LOG`); Bulk & Delegation kiểm tra Maker–Checker ở tầng Service.

## 4. 5 Bước triển khai (song song theo nhóm không trùng file)
1. **Bước 1**: Schema `RECON_APPROVAL_DELEGATION`, cột SLA/Bulk/Quorum/Issue, Migration `0038`, DTOs, Errors & Data Model Explorer (`schema-introspect`).
2. **Bước 2**: Pure Engine `app/engine/approval_sla.py` & mở rộng `app/engine/approval_rules.py` (SLA, Business Hours, Delegation 1-hop + Maker–Checker, Quorum, `ISSUE` context).
3. **Bước 3**: `app/services/approval_adapters.py` (`OCR_DOC` + `ISSUE`), Repository/Service Delegation + Admin Reassign + Bulk Approval + Worker `process_due_approval_slas` (`IN_APP`/`EMAIL`/`CHAT`) + `app/services/issue.py`.
4. **Bước 4**: Nâng cấp `approval_flow_diagram.py` (nhánh SLA, đồng hồ SLA 3 mức, nhãn ủy quyền, badge Bulk/Quorum) + `approval_delegation_drawer.py` + `/approval-workflows` (Step Inspector GĐ2, phân hệ `ISSUE`, Drawer ủy quyền).
5. **Bước 5**: Duyệt hàng loạt + Ủy quyền + Điều phối lại trên `/ocr-documents`, tích hợp Phê duyệt trên `/issues` và Playwright E2E 100% Action + `ponytail-review`.
