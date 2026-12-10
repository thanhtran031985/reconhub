# Tiến độ — 132-approval-workflow-core

Trạng thái: ✅ (Đóng task 2026-12-10 — Đạt 100% tiêu chí Chấp nhận khi, Ponytail Review `Verdict: Ship.`, full-action E2E xanh, đã ghi nhận 4 bài học `UI-014`, `UI-015`, `SEC-001`, `DB-002` và merge vào `main`)

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema DB 4 bảng `RECON_APPROVAL_*`, Migration, Menu & Data Model Explorer | ✅ | 2026-12-10 | `3f1ca93` |
| 2 | Engine Điều kiện động `Decimal`, Linter & Mô phỏng luồng (`app/engine/approval_rules.py`) | ✅ | 2026-12-10 | `3f1ca93` |
| 3 | Repository & Service Quản trị + Vòng đời Phê duyệt nối OCR Studio | ✅ | 2026-12-10 | `3f1ca93` |
| 4 | Component Sơ đồ luồng trực quan (`approval_flow_diagram.py`) & Trang `/approval-workflows` | ✅ | 2026-12-10 | `3f1ca93` |
| 5 | Tích hợp Luồng Trình/Duyệt & Tracker vào `/ocr-documents` + Kiểm thử E2E 100% Action | ✅ | 2026-12-10 | `3f1ca93` |

## Nhật ký
- **2026-12-10 — Bước 1**: Thêm 4 bảng `RECON_APPROVAL_POLICY`, `RECON_APPROVAL_POLICY_STEP`, `RECON_APPROVAL_INSTANCE`, `RECON_APPROVAL_STEP_TASK` + 2 cột `APPROVAL_INSTANCE_ID`, `APPROVAL_STATE` trên `RECON_OCR_DOC`; migration `0037_approval_workflow_core.py` (SQLite batch mode & Oracle + seed quy trình mẫu Nháp `WF_OCR_INVOICE_2STEP`); DTOs `app/schemas/approval.py`, `ErrorCode.APPROVAL_*`, menu `approval_workflows` (31 menu); tái sinh `schema-manifest.json` (`90 tables`, `114 relationships`, `1245 columns`, `152 events`, 0 drift).
- **2026-12-10 — Bước 2**: Xây dựng pure rule engine `app/engine/approval_rules.py` (`Decimal` thuần, 0 `eval`, 11 toán tử whitelist, `ALL`/`ANY` lồng cấp, `PRIORITY`, Linter 8 mã, `simulate_policy_flow`, `compute_ocr_snapshot_sha256`) + `tests/unit/test_approval_rules.py` (19 passed).
- **2026-12-10 — Bước 3**: Xây dựng `app/repo/approval_repo.py` (0 N+1, `chunked_ints` Oracle), `app/services/approval_workflow.py` (CRUD + `POLICY_VERSION` snapshot isolation + vòng đời trình/thu hồi/duyệt `ANY_ONE`/`ALL`/`QUORUM`/trả về `SUBMITTER`/`PREVIOUS_STEP`/từ chối + Maker–Checker/4-Eyes + `SNAPSHOT_SHA256` + `AUTO_ON_CLEAN_OCR` + thông báo Chuông sau commit + Outbound Webhook `OCR_DOC_APPROVED` ở cấp cuối + auto-push Dataset), tích hợp vào `app/services/ocr_studio.py` & `app/services/notification.py`.
- **2026-12-10 — Bước 4**: Xây dựng component dùng chung `app/ui/components/approval_flow_diagram.py` (`mode="builder"` dọc & `mode="tracker"` ngang + Modal lịch sử vòng duyệt, 100% design token `.aflow-*`, 0 hex) và trang `/approval-workflows` (Master–Detail Fluent Compact, Dynamic Rule Builder, Split Visual Canvas + Step Inspector, Dry-run Simulator).
- **2026-12-10 — Bước 5 & Audit Ponytail**: Tích hợp nút **Quy trình duyệt**, bộ lọc `Chờ tôi duyệt (N)` & `Bị trả về sửa`, thanh tracker ngang + Modal lịch sử, khóa chỉnh sửa khi `IN_PROGRESS`/`APPROVED` nhiều cấp, thanh hành động trình/thu hồi/duyệt/trả về/từ chối vào `/ocr-documents`. Khắc phục trọn vẹn 13/13 điểm audit `ponytail-review` + triệt tiêu vòng lặp callback khi chọn Cấp 2 có `SKIP` trên `/approval-workflows`. Đạt `Verdict: Ship.` (`Must fix = 0`, `Should fix = 0`) và Playwright E2E 100% action pass trên `/approval-workflows`, `/ocr-documents`, `/data-model`.
