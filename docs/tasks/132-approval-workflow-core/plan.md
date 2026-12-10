# Implementation Plan — `132-approval-workflow-core`

## 1. Tra cứu bài học dự án (`/bai-hoc tra-cuu`)
- **Applicable lessons**:
  - `UI-001` — Tuyệt đối không import chéo giữa `app/ui/pages/*`; toàn bộ component sơ đồ luồng đặt tại `app/ui/components/approval_flow_diagram.py`.
  - `UI-006` / `UI-007` — Form thuộc tính Fluent Compact sạch nhãn (không kèm ví dụ trong label, đưa vào `placeholder`), đồng bộ 100% biến CSS từ `designs/tokens.json` / `app/ui/assets/tokens.css` cho cả Light & Dark (`test_dark_mode73.py`).
  - `UI-008` — Mọi `dmc.Switch` / `dmc.Checkbox` nằm cùng hàng với `TextInput` / `NumberInput` / `Select` bọc `.rh-inline-switch-cell`.
  - `UI-009` — Bảng lịch sử vòng duyệt hoặc danh sách dạng bảng dùng Tabulator / structured list đồng nhất, không dùng `dmc.Table` thô cho danh sách lớn.
  - `UI-010` — Khung Master (~320px), Visual Flow Canvas và Step Inspector dùng `minmax(0, 1fr)` + `min-height: 0`, cuộn độc lập, trang không cuộn dọc/ngang ở `1440×900` và `1366×768`.
  - `UI-011` — Mọi thao tác Thêm / Chèn `[+]` / Đổi thứ tự `[↑][↓]` / Sửa / Xóa cấp duyệt đồng bộ trọn vẹn `INSERT` / `UPDATE` / `DELETE` xuống DB trong cùng transaction và bền vững sau khi `F5`.
  - `UI-012` — Sơ đồ luồng dùng HTML Card + Inline SVG nhẹ (`< 5 ms`), không dùng `mermaid.min.js`; E2E bấm thử 100% component có action kèm đo `requestAnimationFrame < 1500 ms` sau khi hết `.dash-spinner`.
  - `UI-013` — Mọi nút xử lý (`Lưu quy trình`, `Mô phỏng thử`, `Trình phê duyệt`, `Phê duyệt cấp K`, `Trả về sửa`, `Từ chối`) có trạng thái loading/spinner rõ ràng; tránh đặt ID con bên trong `dmc.Modal` kết thúc bằng `-body` (`CAND-UI-004`).
- **Pre-implementation checks**:
  - Xác nhận khóa ngoại `RECON_OCR_DOC.APPROVAL_INSTANCE_ID -> RECON_APPROVAL_INSTANCE.ID` dùng `op.batch_alter_table("RECON_OCR_DOC")` để chạy sạch trên cả SQLite và Oracle; `RECON_APPROVAL_INSTANCE` tham chiếu đa hình `(ENTITY_TYPE, ENTITY_ID)` nên không tạo vòng lặp FK.
  - Xác nhận toàn bộ biến CSS mới `.aflow-*` trong `app/ui/assets/custom.css` chỉ dùng token hợp lệ trong `app/ui/assets/tokens.css`, 0 mã màu hex.
- **Planned regression guards**:
  - `tests/unit/test_approval_rules.py` (so sánh `Decimal`, điều kiện lồng `ALL`/`ANY`, ưu tiên `PRIORITY`, `SKIP`, Maker–Checker, Linter).
  - `tests/unit/test_approval_workflow_service.py` (tăng `POLICY_VERSION` bảo toàn instance `IN_PROGRESS`, chế độ `ALL`, `SEND_BACK` về `SUBMITTER` tăng `ROUND_NO` & về `PREVIOUS_STEP`, khóa sửa OCR khi đang trình, chỉ bắn `OCR_DOC_APPROVED` ở cấp cuối).
  - `tests/unit/test_approval_flow_diagram.py`, `tests/unit/test_page_approval_workflows.py`, `tests/unit/test_dark_mode73.py`, Data Model tests & Full-Action Playwright E2E.

---

## 2. Benchmark & Reference (Internal + Big Tech)
- **Internal ReconHub reference**:
  - `app/ui/components/model_canvas.py` & `app/ui/pages/data_model.py`: mẫu dựng HTML Card + đường nối Inline SVG theo design token tốc độ cao, tương thích Light/Dark.
  - `app/services/ocr_studio.py` & `app/ui/pages/ocr_documents.py`: đọc động `HEADER_SCHEMA_JSON` của `RECON_OCR_DOC_TYPE`, khóa lạc quan `ROW_VERSION`, phát Outbound Webhook `OCR_DOC_APPROVED` qua `app/services/webhook_outbound.py` và đẩy Dataset qua `push_ocr_doc_to_dataset`.
  - `app/services/notification.py` & `app/core/audit.py`: bắn thông báo chuông Topbar (`RECON_NOTIFICATION`) và ghi `RECON_AUDIT_LOG` trong cùng transaction.

- **External benchmark (pros / cons)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn lọc cho ReconHub |
|---|---|---|---|
| **Ramp / Airbase** *(Structured Vertical Flow Canvas + Card-First Nodes + Live Dry-run)* | Luồng dọc tự căn thẳng hàng rất sạch; mỗi cấp là Card hiển thị rõ Người duyệt, Đồng thuận, nhánh `Skip`; nút `[+]` chèn cấp trực tiếp trên đường nối; click Card sửa ngay ở Inspector bên phải; tô sáng đường chạy khi Dry-run | Không vẽ đồ thị tự do đa vòng lặp phức tạp | **Chọn cho `mode="builder"` trên `/approval-workflows`**: Split Vertical Flow Canvas + Step Inspector + nút `[+]` chèn cấp + Real-time Linter + Dry-run Path Highlight |
| **Tipalti / SAP Concur** *(Conditional Approval Matrix + Horizontal Stepper Strip)* | Khớp quy trình theo độ ưu tiên `PRIORITY` + ngưỡng tiền rất sát nghiệp vụ kế toán; thanh tiến độ duyệt ngang tiết kiệm chiều cao cho màn xem PDF/ảnh hóa đơn; kiểm soát chặt Maker–Checker / 4-Eyes | Màn cấu hình dạng bảng phẳng khó nhìn nhánh `Skip` và đích `Trả về sửa` khi nhiều cấp | **Chọn cho `mode="tracker"` trên `/ocr-documents`** (thanh ngang gọn + Modal bung sơ đồ đầy đủ & lịch sử vòng duyệt) + động cơ `PRIORITY` & Maker–Checker |
| **Camunda BPMN / Mermaid.js** | Kéo dây tự do hoặc sinh SVG từ cú pháp text Mermaid | Dây tự do dễ tạo vòng lặp vô tận; `mermaid.min.js` (3.3 MB) phải parse lại toàn bộ khi sửa form và khó gắn sự kiện click từng Node / nút `[+]` trên Dash | **Không dùng**: chọn HTML Card + Inline SVG thuần nhẹ (`< 5 ms`), kiểm soát 100% click callback |

- **Reusable / anti-hardcode design**:
  - 4 bảng `RECON_APPROVAL_*`, `app/engine/approval_rules.py`, `app/services/approval_workflow.py` và `app/ui/components/approval_flow_diagram.py` đều tham số hóa theo `ENTITY_TYPE` (`'OCR_DOC'` ở GĐ1, sẵn sàng cho `'ISSUE'`, `'TEMPLATE'`, `'DATASET_BATCH'` ở Task 133 mà không thêm bảng mới).
  - Rule Builder đọc động trường từ `HEADER_SCHEMA_JSON` của từng `RECON_OCR_DOC_TYPE` + catalog biến hệ thống (`doc_type_code`, `source_channel`, `confidence_score`, `has_validation_error`, `has_validation_warning`, `line_count`).
  - **Điểm cố định có chủ đích**: tập trạng thái máy hữu hạn (`NONE`, `IN_PROGRESS`, `SENT_BACK`, `APPROVED`, `REJECTED`, `CANCELLED`, `WAITING`, `PENDING`, `SKIPPED`) và 11 toán tử so sánh whitelist (`EQ`, `NEQ`, `GT`, `GTE`, `LT`, `LTE`, `IN`, `NOT_IN`, `CONTAINS`, `IS_EMPTY`, `NOT_EMPTY`) để chặn tuyệt đối `eval()` / code injection.

---

## 3. Ponytail Design Checks (Lean / Scale / Security)
- **Existing helpers / components to reuse**:
  - `pk_from_insert` (`app/db/dialect.py`), `utc_now_naive` & `to_iso` (`app/core/time.py`), `write_audit_log` (`app/core/audit.py`), `notify_user` (`app/services/notification.py`), `emit_outbound_event` (`app/services/webhook_outbound.py`), `parse_decimal_opt` (`app/schemas/ocr.py`), `@service` + `@requires_menu` + `has_role(ctx, "ADMIN")` (`app/services/perm.py`).
- **Data access & scale plan (0 N+1)**:
  - `list_policies`: tải danh sách policy + đếm số cấp (`STEP_COUNT`) và số hồ sơ đang chạy (`ACTIVE_INSTANCE_COUNT`) bằng truy vấn gom nhóm `GROUP BY POLICY_ID` (2 query cố định, 0 N+1).
  - `list_pending_for_user` & bộ lọc `Chờ tôi duyệt` trên `/ocr-documents`: lọc tập `RECON_APPROVAL_STEP_TASK` đang `PENDING` khớp `ctx.username` hoặc danh sách role của user trong 1 truy vấn tập hợp, không lặp từng chứng từ.
  - Tải `role_members_map` 1 lần bằng `JOIN RECON_USER_ROLE + RECON_USER + RECON_ROLE` khi chạy Linter, Dry-run và gửi thông báo chuông.
- **Security & RBAC boundary**:
  - Menu `approval_workflows` cấp cho `ADMIN` và `TEMPLATE_OWNER`; mọi hàm ghi (`save_policy_with_steps`, `toggle_policy_active`, `clone_policy`, `delete_policy`) kiểm tra `has_role(ctx, "ADMIN")` ở tầng Service (trả `ErrorCode.FORBIDDEN` nếu `TEMPLATE_OWNER` gọi trực tiếp endpoint).
  - `update_ocr_doc_review`, `reprocess_ocr_doc`, `purge_ocr_doc_file` chặn cứng ở tầng Service khi `APPROVAL_STATE == 'IN_PROGRESS'` (`ErrorCode.APPROVAL_DOC_LOCKED`).
  - `act_on_approval_step` kiểm tra chặt ở tầng Service: đúng người được phân công ở cấp `PENDING` hiện tại, kiểm tra `SNAPSHOT_SHA256` khớp dữ liệu chứng từ, thực thi `NO_SELF_APPROVE` / `STRICT_FOUR_EYES`, và bắt buộc `comment` không rỗng khi `SEND_BACK` / `REJECT` / override cảnh báo.

---

## 4. Chiến lược thực thi song song (Parallel Subagents)
- **Nền tảng hợp đồng chung (Bước 1 — Agent chính)**: Schema `app/db/metadata.py`, Migration `0037`, DTOs `app/schemas/approval.py`, mã lỗi `app/schemas/errors.py`, Menu `app/ui/menus.py` và regenerate Data Model manifest.
- **Đợt song song 1 (2 Subagents độc lập sau Bước 1)**:
  - *Subagent A (Bước 2 — Pure Rule Engine)*: `app/engine/approval_rules.py` + `tests/unit/test_approval_rules.py`.
  - *Subagent B (Bước 4A — Shared Visual Flow Component & Token CSS)*: `app/ui/components/approval_flow_diagram.py` + block `.aflow-*` trong `app/ui/assets/custom.css` + `tests/unit/test_approval_flow_diagram.py`.
- **Đợt trung tâm (Bước 3 — Repo & Service + Nối OCR Studio)**:
  - `app/repo/approval_repo.py`, `app/services/approval_workflow.py`, tích hợp vào `app/services/ocr_studio.py`, `app/repo/ocr.py`, `app/services/notification.py` + `tests/unit/test_approval_workflow_service.py`.
- **Đợt song song 2 (2 Subagents UI độc lập sau Bước 3 & 4A)**:
  - *Subagent C (Bước 4B — Trang `/approval-workflows`)*: `app/ui/pages/approval_workflows.py` + `tests/unit/test_page_approval_workflows.py`.
  - *Subagent D (Bước 5A — Nâng cấp `/ocr-documents`)*: `app/ui/pages/ocr_documents.py`.
- **Đợt kiểm định cuối (Bước 5B — Agent chính chạy độc lập)**:
  - Unit tests + `test_dark_mode73.py` + `typecheck` + `lint` + `security-check` + Playwright E2E 100% action (`test_approval_workflows_e2e.py`, `test_ocr_documents_e2e.py`, `test_data_model_e2e.py`) + `ponytail-review`.

---

## 5. Chi tiết 5 bước triển khai
1. **Bước 1**: Schema DB 4 bảng `RECON_APPROVAL_*` + 2 cột trên `RECON_OCR_DOC`, Migration `0037_approval_workflow_core.py`, `ErrorCode.APPROVAL_*`, `app/schemas/approval.py`, menu `approval_workflows`, cập nhật `schema_inspector.py` + `schema-introspect`.
2. **Bước 2**: Pure Rule Engine, Linter & Flow Simulator tại `app/engine/approval_rules.py` + `tests/unit/test_approval_rules.py`.
3. **Bước 3**: `app/repo/approval_repo.py`, `app/services/approval_workflow.py`, kết nối `app/services/ocr_studio.py`, `app/repo/ocr.py`, `app/services/notification.py` + `tests/unit/test_approval_workflow_service.py`.
4. **Bước 4**: `app/ui/components/approval_flow_diagram.py` + `.aflow-*` CSS + `app/ui/pages/approval_workflows.py` + unit tests + `test_dark_mode73.py`.
5. **Bước 5**: Tích hợp vào `app/ui/pages/ocr_documents.py` + Playwright E2E 100% action + `typecheck`, `lint`, `security-check`, `test`, `ponytail-review`.
