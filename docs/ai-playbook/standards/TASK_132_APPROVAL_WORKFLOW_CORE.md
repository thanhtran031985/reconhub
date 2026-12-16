# 132-approval-workflow-core — Hệ thống Quy trình phê duyệt nhiều cấp GĐ1, Sơ đồ luồng trực quan (Visual Flow Builder & Tracker), Mô phỏng Dry-run và Phê duyệt Chứng từ OCR

- Mã: `TASK_132_APPROVAL_WORKFLOW_CORE`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-10 - Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ - Phụ thuộc: 19, 31, 120, 125, 128, 130 - Nhánh git: `feat/132-approval-workflow-core` Xây dựng phân hệ **Đăng ký & Vận hành Quy trình phê duyệt nhiều cấp GĐ1** theo kiến trúc cấu hình hóa đa phân hệ (`ENTITY_TYPE`, áp dụng đầu tiên cho `OCR_DOC` trên `/ocr-documents`), kết hợp **Sơ đồ luồng các bước duyệt trực quan (Visual Approval Flow Diagram)** lấy cảm hứng từ chuẩn thiế

# 132-approval-workflow-core — Hệ thống Quy trình phê duyệt nhiều cấp GĐ1, Sơ đồ luồng trực quan (Visual Flow Builder & Tracker), Mô phỏng Dry-run và Phê duyệt Chứng từ OCR

- Ngày tạo: 2026-12-10
- Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ
- Phụ thuộc: 19, 31, 120, 125, 128, 130
- Nhánh git: `feat/132-approval-workflow-core`

## Mục tiêu
Xây dựng phân hệ **Đăng ký & Vận hành Quy trình phê duyệt nhiều cấp GĐ1** theo kiến trúc cấu hình hóa đa phân hệ (`ENTITY_TYPE`, áp dụng đầu tiên cho `OCR_DOC` trên `/ocr-documents`), kết hợp **Sơ đồ luồng các bước duyệt trực quan (Visual Approval Flow Diagram)** lấy cảm hứng từ chuẩn thiết kế hiện đại của Ramp, Airbase và Tipalti:
1. **Trang cấu hình `/approval-workflows` (Master–Detail + Split Visual Flow Canvas & Step Inspector)**:
   - Khai báo phạm vi kích hoạt (Phân hệ, Loại chứng từ, Kênh tiếp nhận, Độ ưu tiên `PRIORITY`, Chế độ trình thủ công hoặc tự động từ `AUTO_OK`) và **Trình dựng điều kiện động (Dynamic Rule Builder)** đọc trực tiếp danh sách trường từ `HEADER_SCHEMA_JSON` của Loại chứng từ kết hợp biến hệ thống (`confidence_score`, `has_validation_error`, `has_validation_warning`, `line_count`, `source_channel`) — không hardcode tên cột.
   - **Sơ đồ luồng các bước duyệt trực quan (`mode="builder"`)**: hiển thị luồng dọc có cấu trúc (**Structured Vertical Flow Canvas**) bằng HTML Card + đường nối Inline SVG sắc nét: Node Khởi tạo (Trigger) → nút `[+]` chèn nhanh cấp vào giữa → chuỗi Step Card `1..N` (hiển thị Người duyệt theo Vai trò/Người dùng, Quy tắc đồng thuận `ANY_ONE`/`ALL`, nhánh rẽ SVG *Chạy cấp* vs nhánh nét đứt *Tự động bỏ qua `SKIP`*, cung phản hồi *Trả về sửa*, huy hiệu kiểm lỗi trực tiếp Real-time Linter, click chọn Node để sửa ngay ở khung Inspector bên cạnh) → Node Hoàn tất (bắn Outbound Webhook `OCR_DOC_APPROVED` + tùy chọn tự đẩy vào Kho dữ liệu `TARGET_DATASET_ID`).
   - **Mô phỏng thử quy trình (Policy Dry-run Simulator)** ngay trên sơ đồ: chọn 1 chứng từ OCR thật hoặc nhập dữ liệu giả lập → tô sáng trực tiếp đường đi thực tế trên sơ đồ (nhánh chạy xanh lá, nhánh bị `SKIP` xám đứt nét kèm lý do, cảnh báo nếu vướng Maker–Checker).
   - **Quản lý phiên bản quy trình (`POLICY_VERSION`)**: bảo toàn `POLICY_SNAPSHOT_JSON` cho các chứng từ đang trình dở (`IN_PROGRESS`) khi Admin chỉnh sửa quy trình.
2. **Tích hợp luồng trình duyệt nhiều cấp vào `/ocr-documents`**:
   - Nhúng **Thanh sơ đồ tiến độ duyệt ngang (`mode="tracker"`)** ngay trên khung rà soát Side-by-Side (kèm nút mở Modal xem sơ đồ đầy đủ và lịch sử các vòng duyệt `Round 1..K`).
   - Vòng đời đầy đủ: `Trình phê duyệt` (khóa sửa Header/Lines, chốt `SNAPSHOT_SHA256`) → `Thu hồi trình` (khi Cấp 1 chưa xử lý) → `Phê duyệt cấp N` (kiểm soát Maker–Checker / 4-Eyes, tự nhảy qua cấp `SKIPPED`) → `Trả về sửa` (về Người trình hoặc lùi về Cấp `N - 1`, bắt buộc nhập lý do) → `Từ chối` → khi Cấp cuối hoàn tất mới đổi trạng thái `APPROVED`, phát Outbound Webhook `OCR_DOC_APPROVED` và tự đẩy `TARGET_DATASET_ID` (nếu bật). Tương thích ngược 100% với duyệt 1 bước khi không có quy trình nào khớp.

## Phạm vi
1. **Schema DB, Alembic Migration (SQLite batch mode & Oracle) & Data Model Explorer**:
   - Tạo 4 bảng nền tảng dùng chung đa phân hệ trong `app/db/metadata.py` (thiết kế sẵn cột chờ GĐ2 để không phá vỡ khóa ngoại ở Task 133):
     - `RECON_APPROVAL_POLICY`: `ID`, `CODE` (unique), `NAME`, `DESCRIPTION`, `ENTITY_TYPE` (`'OCR_DOC'`, mở rộng được sang `'ISSUE'`, `'TEMPLATE'`, `'DATASET_BATCH'`), `SCOPE_FILTER_JSON` (`doc_type_codes`, `source_channels`), `TRIGGER_MODE` (`MANUAL_SUBMIT` | `AUTO_ON_CLEAN_OCR`), `CONDITION_RULES_JSON`, `PRIORITY` (int, nhỏ khớp trước), `MAKER_CHECKER_MODE` (`NONE` | `NO_SELF_APPROVE` | `STRICT_FOUR_EYES`), `REQUIRE_COMMENT_ON_OVERRIDE` (`Y`/`N`), `POST_ACTION_JSON` (`emit_webhook`, `auto_push_dataset`), `POLICY_VERSION` (int ≥ 1), `IS_ACTIVE` (`Y`/`N`), `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
     - `RECON_APPROVAL_POLICY_STEP`: `ID`, `POLICY_ID` (FK → `RECON_APPROVAL_POLICY.ID`), `STEP_NO` (int, unique theo `(POLICY_ID, STEP_NO)`), `STEP_NAME`, `APPROVER_TYPE` (`ROLE` | `USERS`), `APPROVER_REFS_JSON` (danh sách `role_code` hoặc `username`/`user_id`), `APPROVAL_MODE` (`ANY_ONE` | `ALL` | `QUORUM`), `QUORUM_COUNT` (nullable, dùng mở rộng GĐ2), `SKIP_CONDITION_JSON` (nullable), `SEND_BACK_TARGET` (`SUBMITTER` | `PREVIOUS_STEP`), `CREATED_AT`, `UPDATED_AT`.
     - `RECON_APPROVAL_INSTANCE`: `ID`, `ENTITY_TYPE`, `ENTITY_ID` (index `(ENTITY_TYPE, ENTITY_ID)`), `POLICY_ID` (FK → `RECON_APPROVAL_POLICY.ID`), `POLICY_CODE`, `POLICY_VERSION`, `POLICY_SNAPSHOT_JSON`, `ROUND_NO` (int ≥ 1), `CURRENT_STEP_NO` (nullable), `STATUS` (`IN_PROGRESS` | `SENT_BACK` | `APPROVED` | `REJECTED` | `CANCELLED`), `SNAPSHOT_SHA256`, `SUBMITTED_BY`, `SUBMITTED_AT`, `COMPLETED_BY`, `COMPLETED_AT`, `FINAL_NOTE`, `ROW_VERSION`.
     - `RECON_APPROVAL_STEP_TASK`: `ID`, `INSTANCE_ID` (FK → `RECON_APPROVAL_INSTANCE.ID`), `ROUND_NO`, `STEP_NO`, `STEP_NAME`, `ASSIGNED_TYPE`, `ASSIGNED_REFS_JSON`, `APPROVAL_MODE`, `STATUS` (`WAITING` | `PENDING` | `APPROVED` | `SKIPPED` | `SENT_BACK` | `REJECTED` | `CANCELLED`), `SKIP_REASON`, `APPROVALS_JSON` (lưu danh sách quyết định từng người cho chế độ `ALL`), `ACTED_BY`, `ACTED_AT`, `COMMENT_TEXT`, `CREATED_AT`.
   - Mở rộng nhẹ `RECON_OCR_DOC`: thêm `APPROVAL_INSTANCE_ID` (FK nullable → `RECON_APPROVAL_INSTANCE.ID`), `APPROVAL_STATE` (`NONE` | `IN_PROGRESS` | `SENT_BACK` | `APPROVED` | `REJECTED`, mặc định `'NONE'`).
   - Cập nhật `app/services/schema_inspector.py` (phân hệ `Workflow` hoặc `OCR`), chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`, đồng bộ test Data Model.
2. **Engine Đánh giá Điều kiện, Định tuyến, Linter & Mô phỏng (`app/engine/approval_rules.py`)**:
   - Hàm thuần 100%, so sánh tiền tệ/số lượng bằng `Decimal` (không dùng `float`):
     - `build_ocr_eval_context(doc_row, doc_type_row, line_count)`: hợp nhất động các trường từ `HEADER_JSON` (ép kiểu chuẩn theo `HEADER_SCHEMA_JSON`) với biến hệ thống (`doc_type_code`, `source_channel`, `confidence_score`, `has_validation_error`, `has_validation_warning`, `line_count`).
     - `evaluate_condition_group(rules_json, context)`: hỗ trợ `ALL` (AND) / `ANY` (OR) với toán tử `EQ`, `NEQ`, `GT`, `GTE`, `LT`, `LTE`, `IN`, `NOT_IN`, `CONTAINS`, `IS_EMPTY`, `NOT_EMPTY`.
     - `match_active_policy(policies, entity_type, context)`: lọc theo phạm vi + điều kiện, sắp xếp theo `(PRIORITY ASC, ID ASC)` trả quy trình khớp đầu tiên.
     - `lint_policy_definition(policy_dto, steps_dto, active_roles, active_users)`: kiểm tra trực tiếp cho Canvas (cấp chưa gán người duyệt, vai trò không còn user hoạt động, `STEP_NO` không liên tục, biểu thức điều kiện thiếu toán hạng, chế độ `ALL` nhưng chỉ có 1 user trùng người trình).
     - `simulate_policy_flow(policy, steps, context, submitter_username, role_members_map)`: trả danh sách trạng thái dự kiến từng Node (`WILL_RUN` / `WILL_SKIP` / `MAKER_CHECKER_CONFLICT`), danh sách người duyệt hợp lệ sau khi lọc Maker–Checker, và đường đi trực quan để tô màu lên Sơ đồ luồng.
3. **Service Quản trị & Vận hành Quy trình phê duyệt (`app/services/approval_workflow.py` + kết nối `app/services/ocr_studio.py`)**:
   - CRUD Quy trình & Chuỗi cấp duyệt trong 1 transaction (`list_policies`, `get_policy_detail`, `save_policy_with_steps`, `toggle_policy_active`, `clone_policy`, `delete_policy`, `dry_run_policy`):
     - Nếu quy trình đã có `RECON_APPROVAL_INSTANCE` tham chiếu và Admin sửa cấu trúc cấp/điều kiện/kiểm soát: tự động tăng `POLICY_VERSION + 1`, ghi `RECON_AUDIT_LOG`.
   - Động cơ chạy vòng đời phê duyệt (`submit_for_approval`, `recall_submission`, `act_on_approval_step`, `get_entity_approval_timeline`, `list_pending_for_user`):
     - Khi `submit_for_approval`: kiểm chứng chứng từ đã trích xuất xong (`AUTO_OK` / `NEEDS_REVIEW` hoặc `SENT_BACK`), tìm quy trình khớp, tính `SNAPSHOT_SHA256` của `HEADER_JSON + LINES`, khóa chỉnh sửa dữ liệu OCR, khởi tạo các `RECON_APPROVAL_STEP_TASK`, tự động đánh dấu `SKIPPED` cho các cấp đầu không thỏa `SKIP_CONDITION_JSON` và kích hoạt `PENDING` cho cấp cần duyệt đầu tiên; bắn thông báo Chuông Topbar (`RECON_NOTIFICATION`) cho danh sách người duyệt hợp lệ.
     - Hỗ trợ `TRIGGER_MODE == 'AUTO_ON_CLEAN_OCR'`: khi chứng từ đạt `AUTO_OK` không lỗi hậu kiểm, tự động tạo phiên trình Cấp 1 (`SUBMITTED_BY = 'system'` hoặc người upload).
     - Khi `act_on_approval_step` (`APPROVE` | `SEND_BACK` | `REJECT`):
       - Kiểm tra nghiêm ngặt quyền người duyệt hiện tại + ràng buộc Maker–Checker (`NO_SELF_APPROVE` chặn người trình; `STRICT_FOUR_EYES` chặn thêm người đã duyệt ở cấp trước trong cùng vòng `ROUND_NO`).
       - Bắt buộc `comment` không rỗng khi `SEND_BACK`, `REJECT`, hoặc khi chứng từ đang có cảnh báo hậu kiểm mà bật `REQUIRE_COMMENT_ON_OVERRIDE`.
       - Với `APPROVAL_MODE == 'ALL'`: ghi nhận chữ ký của từng user trong `APPROVALS_JSON`, chỉ chuyển cấp tiếp theo khi đủ 100% người được chỉ định đã duyệt.
       - Với `SEND_BACK`: nếu `SEND_BACK_TARGET == 'SUBMITTER'` → chuyển instance sang `SENT_BACK`, mở khóa chứng từ để Operator sửa dữ liệu OCR rồi bấm `Trình lại` (tăng `ROUND_NO + 1`); nếu `PREVIOUS_STEP` → mở lại cấp liền trước không bị `SKIP` trong cùng vòng.
       - Khi cấp cần duyệt cuối cùng hoàn tất: chuyển instance & `RECON_OCR_DOC` sang `APPROVED`, phát sự kiện Outbound Webhook `OCR_DOC_APPROVED` trong cùng transaction, và tự động gọi `push_ocr_doc_to_dataset` nếu `POST_ACTION_JSON.auto_push_dataset == true` và loại chứng từ đã gắn `TARGET_DATASET_ID`.
     - Tương thích ngược: nếu `match_active_policy` trả `None`, màn `/ocr-documents` giữ nguyên nút `Duyệt` / `Từ chối` trực tiếp 1 bước như Task 128–130.
4. **Component Sơ đồ luồng các bước duyệt trực quan dùng chung (`app/ui/components/approval_flow_diagram.py`)**:
   - Xây dựng bằng **Structured HTML Cards + CSS Design Tokens + Inline SVG Connectors** (0 thư viện JS ngoài, render `< 5 ms`, không phụ thuộc `mermaid.min.js`, 100% tương thích Sáng/Tối):
   - **`mode="builder"` (Canvas dọc có cấu trúc trên `/approval-workflows`)**:
     ```text
             [ KHỞI TẠO: OCR Chứng từ · INVOICE · Ưu tiên 1 ]
             [ Điều kiện: total_amount >= 10,000,000        ]
                                    │
                                   (+)  <-- Nút chèn nhanh cấp mới vào đúng vị trí
                                    ▼
       ┌──────────────────────────────────────────────────────────┐
       │ CẤP 1 · Kiểm soát chứng từ              [↑] [↓] [Xóa]    │
       │ Người duyệt: Vai trò TEMPLATE_OWNER · Đồng thuận: 1 người│
       │ Trả về sửa: Người trình ban đầu                          │
       └──────────────────────────────────────────────────────────┘
                     │                              ┆ (Nếu < 50,000,000 & sạch lỗi)
                     ▼ Chạy cấp                     ┆ Tự động SKIP
       ┌────────────────────────────────────────────┴─────────────┐
       │ CẤP 2 · Kế toán trưởng                  [↑] [↓] [Xóa]    │
       │ Người duyệt: user ktt_01 · Đồng thuận: 1 người           │
       │ Điều kiện chạy: total_amount >= 50,000,000 hoặc cảnh báo │
       └──────────────────────────────────────────────────────────┘
                                    │
                                   (+)
                                    ▼
             [ HOÀN TẤT DUYỆT (APPROVED)                    ]
             [ Bắn Webhook OCR_DOC_APPROVED · Đẩy Dataset   ]
     ```
     - Bấm vào bất kỳ Step Card nào sẽ chọn cấp đó (`is-selected`) để chỉnh chi tiết ở khung Inspector bên phải; mọi thay đổi cập nhật lại sơ đồ tức thì.
     - Hiển thị trực tiếp badge cảnh báo Linter trên từng Card nếu cấu hình thiếu hoặc xung đột.
     - Khi chạy **Mô phỏng thử**, tô màu trực tiếp trên từng Card & đường nối SVG (`sim-active` xanh lá, `sim-skipped` nét đứt xám + lý do skip, `sim-conflict` hổ phách).
   - **`mode="tracker"` (Thanh tiến độ luồng ngang trên `/ocr-documents` + Modal Sơ đồ chi tiết)**:
     - Chuỗi Step Pill ngang nhỏ gọn nối bằng mũi tên SVG: `[Trình bởi ...] ──▶ [Cấp 1: Đã duyệt] ──▶ [Cấp 2: Đang chờ duyệt] ──▶ [Cấp 3: Tự động bỏ qua] ──▶ [Hoàn tất]`.
     - Màu trạng thái luôn đi kèm icon Lucide + nhãn chữ tiếng Việt (`Đã duyệt`, `Đang chờ`, `Tự động bỏ qua`, `Trả về sửa`, `Từ chối`, `Chưa tới`).
     - Có nút icon (kèm Tooltip) mở Modal xem toàn bộ sơ đồ dọc đầy đủ + bảng lịch sử quyết định qua từng vòng (`Round 1`, `Round 2`...).
5. **Giao diện Trang `/approval-workflows` & Nâng cấp `/ocr-documents`**:
   - Đăng ký menu `approval_workflows` (*Quy trình phê duyệt*, đường dẫn `/approval-workflows`, nhóm `CAU_HINH`, icon `lucide:git-pull-request-arrow`) trong `app/ui/menus.py` (cấp cho `ADMIN` và `TEMPLATE_OWNER`; chỉ `ADMIN` được thêm/sửa/xóa/bật-tắt, `TEMPLATE_OWNER` được xem & mô phỏng thử).
   - Trang `app/ui/pages/approval_workflows.py`:
     - Cột trái Master (~320px): tìm kiếm, lọc Phân hệ, lọc Trạng thái, danh sách quy trình hiển thị Mã, Tên, `Priority`, Số cấp, Phiên bản `vN`, trạng thái Bật/Nháp.
     - Cột phải Detail: Thanh công cụ (`Mô phỏng thử`, `Nhân bản`, `Bật/Tạm ngưng`, `Xóa`, `Lưu quy trình`), 3 vùng cấu hình (*Phạm vi & Điều kiện động*, *Canvas Sơ đồ luồng + Khung chi tiết cấp đang chọn*, *Kiểm soát Maker–Checker & Hậu xử lý*), cùng Modal/Drawer **Mô phỏng thử quy trình** (chọn chứng từ thật hoặc nhập JSON/form thử nghiệm).
   - Nâng cấp `app/ui/pages/ocr_documents.py`:
     - Thêm nút mở nhanh **Quy trình duyệt** dẫn tới `/approval-workflows?entity=OCR_DOC` (hiển thị theo quyền menu).
     - Bộ lọc trạng thái quy trình trên danh sách chứng từ: thêm tùy chọn **`Chờ tôi duyệt`** (kèm badge đếm số chứng từ đang đợi user hiện tại duyệt) và **`Bị trả về sửa`**.
     - Khung rà soát Side-by-Side: gắn thanh `approval_flow_diagram(..., mode="tracker")`, khóa các ô sửa Header/Lines khi chứng từ đang `IN_PROGRESS`, hiển thị đúng tổ hợp nút theo trạng thái & quyền (`Trình phê duyệt`, `Trình lại vòng N`, `Thu hồi trình`, `Phê duyệt cấp K`, `Trả về sửa`, `Từ chối`) kèm Modal nhập lý do.

## Ngoài phạm vi
- Chưa bao gồm SLA đếm ngược / Worker tự động leo thang khi quá hạn, Ủy quyền nghỉ phép có thời hạn (`RECON_APPROVAL_DELEGATION`), Quorum $K/M$, Duyệt hàng loạt (`Bulk Approve`) và gắn UI vào trang `/issues` — các phần này được tách sang **Task 133 (GĐ2)**.
- Không xây dựng bộ kéo-thả dây tự do kiểu BPMN đa vòng lặp vô hướng (chủ đích dùng sơ đồ luồng có cấu trúc để chống vòng lặp vô tận và rối dây cho người dùng nghiệp vụ).

## Thiết kế
- Phong cách Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`), 100% design token (`designs/tokens.json`), hỗ trợ đầy đủ chế độ Sáng & Tối (`test_dark_mode73.py`).
- Tuân thủ toàn bộ bài học giao diện đang `active`: không import chéo giữa `app/ui/pages/*` (`UI-001`), nhãn ô nhập sạch không kèm giá trị mẫu (`UI-007`), Switch/Checkbox cùng hàng canh giữa dọc `.rh-inline-switch-cell` (`UI-008`), bảng danh sách dùng Tabulator (`UI-009`), cuộn độc lập `minmax(0, 1fr)` cho cột Master / Canvas / Inspector (`UI-010`), CRUD cấp duyệt đồng bộ bền vững xuống DB qua F5 (`UI-011`), cây DOM gọn nhẹ `rAF < 1500 ms` (`UI-012`), thanh tiến trình/spinner phản hồi cho thao tác trình/duyệt/mô phỏng (`UI-013`).

## Spec liên quan
- `docs/specs/04_storage_temp_audit.md` (ghi `RECON_AUDIT_LOG` trong cùng transaction)
- `docs/specs/05_services_pages.md` (`ServiceResult`, RBAC, menu sync)
- `docs/specs/08_oracle_metadata.md` (tương thích SQLite batch mode & Oracle)
- `docs/tasks/128-ocr-document-studio/task.md` & `docs/tasks/130-ocr-auto-ingest-hub/task.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/components/model_canvas.py` & `app/ui/pages/data_model.py`: kỹ thuật dựng Card HTML + đường nối Inline SVG bằng design token tốc độ cao, không giật lag và hỗ trợ tốt Dark Mode.
  - `app/services/template_service.py`: cơ chế quản lý phiên bản cấu hình (`VERSION`) giúp các phiên đang chạy giữ nguyên cấu hình tại thời điểm khởi tạo.
  - `app/services/notification.py` & `app/services/webhook_outbound.py`: thông báo Chuông Topbar (`RECON_NOTIFICATION`) và phát sự kiện `OCR_DOC_APPROVED` qua Transactional Outbox.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng — đặc biệt về Sơ đồ các bước duyệt)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Ramp / Airbase (Structured Vertical Flow Canvas + Card-First Nodes + Live Dry-run)** | Sơ đồ dọc tự căn thẳng hàng rất sạch, mỗi bước là một Card giàu thông tin (Người duyệt, Đồng thuận, Nhánh điều kiện `Skip`), có nút `[+]` chèn cấp ngay trên mũi tên nối, click vào Card mở khung sửa bên cạnh và tô sáng trực tiếp đường chạy khi bấm Mô phỏng | Không vẽ các đồ thị chu trình tự do phức tạp kiểu quy trình sản xuất công nghiệp | **Chọn làm mẫu chính cho `mode="builder"` trên `/approval-workflows`**: Split Canvas dọc + Step Inspector + nút `[+]` chèn cấp + Real-time Linter + Live Dry-run Path Highlight |
| **Tipalti / SAP Concur (Conditional Approval Matrix + Horizontal Stepper Strip)** | Ma trận điều kiện theo ngưỡng tiền/loại hóa đơn rất sát kế toán AP; thanh tiến độ duyệt ngang (Horizontal Stepper) đặt trên màn duyệt chứng từ cực kỳ tiết kiệm diện tích dọc cho khung xem ảnh PDF/hóa đơn, kiểm soát chặt Maker–Checker | Màn thiết lập quy trình dạng bảng phẳng thuần túy khó hình dung các nhánh `Skip` và đích `Trả về sửa` khi có từ 3–4 cấp trở lên | **Chọn thanh `mode="tracker"` ngang gọn cho màn `/ocr-documents`** (kèm nút bung Modal sơ đồ đầy đủ) + động cơ khớp quy trình theo `PRIORITY` & kiểm soát Maker–Checker / 4-Eyes |
| **Camunda BPMN / Rossum DAG / Render bằng Mermaid.js** | Tự do kéo nối dây bất kỳ hoặc sinh hình nhanh từ chuỗi text Mermaid | Kéo dây tự do dễ tạo spaghetti / vòng lặp vô tận cho kế toán; còn `mermaid.min.js` (3.3 MB) phải parse lại toàn bộ SVG mỗi lần sửa form và khó gắn tương tác click chọn từng Node / nút `[+]` mượt trên Dash | **Không dùng freeform BPMN và không dùng Mermaid cho Builder**; dùng Structured HTML Card + Inline SVG thuần nhẹ, tức thì và kiểm soát 100% sự kiện click |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - 4 bảng `RECON_APPROVAL_*`, `app/engine/approval_rules.py`, `app/services/approval_workflow.py` và component `app/ui/components/approval_flow_diagram.py` đều tham số hóa hoàn toàn theo `entity_type` (`'OCR_DOC'` trước, mở rộng sang `'ISSUE'`, `'TEMPLATE'`, `'DATASET_BATCH'` ở Task 133 mà không tạo bảng hay màn hình đăng ký thứ hai).
  - **Chống hardcode**:
    - Danh sách trường trong Rule Builder đọc động từ `HEADER_SCHEMA_JSON` của từng `RECON_OCR_DOC_TYPE` + catalog biến hệ thống khai báo tập trung.
    - Số cấp duyệt (`1..N`), vai trò/người duyệt, ngưỡng tiền, điều kiện bỏ qua cấp, đích trả về và hậu xử lý (`emit_webhook`, `auto_push_dataset`) cấu hình 100% trong DB.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Tập trạng thái chuẩn của máy trạng thái phê duyệt (`IN_PROGRESS`, `SENT_BACK`, `APPROVED`, `REJECTED`, `CANCELLED`, `SKIPPED`) và tập toán tử so sánh an toàn (`EQ`, `NEQ`, `GT`, `GTE`, `LT`, `LTE`, `IN`, `NOT_IN`, `CONTAINS`, `IS_EMPTY`, `NOT_EMPTY`) để chặn tuyệt đối `eval()` / code injection.

## Quyết định kiến trúc
1. **Một Component Sơ đồ luồng trực quan 2 chế độ (`builder` dọc & `tracker` ngang)**: dùng HTML Card + CSS Token + Inline SVG thay vì Mermaid/canvas nặng, vừa cho phép click chọn Node, chèn `[+]`, báo lỗi Linter và tô màu Dry-run ở màn đăng ký, vừa hiển thị thanh tiến độ gọn nhẹ trên màn Side-by-Side `/ocr-documents`.
2. **Bảo toàn phiên đang chạy bằng `POLICY_VERSION` + `POLICY_SNAPSHOT_JSON`**: mọi chứng từ đang `IN_PROGRESS` đi hết vòng duyệt theo bản chụp cấu hình lúc trình; chỉnh sửa quy trình không bao giờ làm lệch số cấp của hồ sơ đang chạy dở.
3. **Khóa toàn vẹn dữ liệu bằng `SNAPSHOT_SHA256` & Maker–Checker Server-side**: chặn sửa Header/Lines khi chứng từ đang `IN_PROGRESS` và kiểm tra quyền người duyệt + chống tự duyệt ngay tại tầng `app/services/approval_workflow.py` (không chỉ ẩn nút ở UI).
4. **Hoãn phát Outbound Webhook `OCR_DOC_APPROVED` tới Cấp cuối**: khi chứng từ đi qua quy trình nhiều cấp, chỉ phát sự kiện `OCR_DOC_APPROVED` (và auto-push Dataset nếu bật) tại transaction hoàn tất cấp cần duyệt cuối cùng; nếu không có quy trình nào khớp thì giữ nguyên duyệt 1 bước hiện hữu.

## Các bước
### Bước 1 — Schema DB 4 bảng `RECON_APPROVAL_*`, Migration, Menu & Data Model Explorer
- Làm:
  - Khai báo `RECON_APPROVAL_POLICY`, `RECON_APPROVAL_POLICY_STEP`, `RECON_APPROVAL_INSTANCE`, `RECON_APPROVAL_STEP_TASK` và cột `APPROVAL_INSTANCE_ID`, `APPROVAL_STATE` trên `RECON_OCR_DOC` trong `app/db/metadata.py` + Alembic migration tương thích SQLite batch mode & Oracle.
  - Bổ sung mã lỗi `APPROVAL_*` vào `app/schemas/errors.py`, Pydantic DTOs vào `app/schemas/approval.py`, đăng ký menu `approval_workflows` vào `app/ui/menus.py` (đồng bộ test menu).
  - Cập nhật `app/services/schema_inspector.py`, chạy `uv run poe schema-introspect` tái sinh manifest & history.
- Test viết trước: unit test migration SQLite/Oracle SQL compile, Pydantic validation, menu sync (`test_menu_sync.py`, `test_perm_effective.py`, `test_menu_display.py`), Data Model (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).
- Kiểm tra: `uv run poe db-migrate`, `uv run poe schema-introspect --check`, `uv run pytest tests/unit/test_menu_sync.py tests/unit/test_perm_effective.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -q`.

### Bước 2 — Engine Điều kiện động `Decimal`, Linter & Mô phỏng luồng (`app/engine/approval_rules.py`)
- Làm:
  - Xây dựng `build_ocr_eval_context`, `evaluate_condition_group` (AND/OR lồng cấp, so sánh `Decimal` chính xác), `match_active_policy` theo `PRIORITY`, `lint_policy_definition` và `simulate_policy_flow` (tính rõ nhánh `WILL_RUN` / `WILL_SKIP` / `MAKER_CHECKER_CONFLICT`).
- Test viết trước: `tests/unit/test_approval_rules.py` kiểm thử trường động từ `HEADER_SCHEMA_JSON`, biên số tiền `Decimal`, thứ tự ưu tiên, điều kiện `SKIP` từng cấp, xung đột Maker–Checker (`NO_SELF_APPROVE`, `STRICT_FOUR_EYES`) và Linter bắt lỗi cấu hình.
- Kiểm tra: `uv run pytest tests/unit/test_approval_rules.py -q` → 100% xanh.

### Bước 3 — Repository & Service Quản trị + Vòng đời Phê duyệt nối OCR Studio (`app/repo/approval_repo.py`, `app/services/approval_workflow.py`, `app/services/ocr_studio.py`)
- Làm:
  - Xây dựng CRUD quy trình có tăng `POLICY_VERSION` khi đã phát sinh instance, nhân bản quy trình, bật/tắt, xóa an toàn, và API `dry_run_policy`.
  - Xây dựng vòng đời `submit_for_approval` (kèm tự động trình khi `TRIGGER_MODE == 'AUTO_ON_CLEAN_OCR'`), `recall_submission`, `act_on_approval_step` (`APPROVE` với `ANY_ONE`/`ALL`, `SEND_BACK` về `SUBMITTER` tăng `ROUND_NO` hoặc về `PREVIOUS_STEP`, `REJECT`), khóa sửa `update_ocr_doc_review` khi đang `IN_PROGRESS`, thông báo `RECON_NOTIFICATION`, ghi `RECON_AUDIT_LOG`, và phát `OCR_DOC_APPROVED` + auto-push Dataset ở cấp cuối.
- Test viết trước: `tests/unit/test_approval_workflow_service.py` bao phủ đầy đủ: chuỗi 3 cấp có cấp giữa tự `SKIP`, chế độ `ALL` cần đủ 2 người duyệt, `SEND_BACK` về Operator sửa rồi trình lại `Round 2`, `SEND_BACK` về `Cấp N-1`, chặn người trình tự duyệt, chặn sửa OCR khi đang trình, sửa quy trình tăng `POLICY_VERSION` không ảnh hưởng hồ sơ đang chạy, và bắn `OCR_DOC_APPROVED` đúng thời điểm cấp cuối duyệt.
- Kiểm tra: `uv run pytest tests/unit/test_approval_workflow_service.py tests/unit/test_ocr_*.py -q` → 100% xanh.

### Bước 4 — Component Sơ đồ luồng trực quan (`approval_flow_diagram.py`) & Trang `/approval-workflows`
- Làm:
  - Xây dựng `app/ui/components/approval_flow_diagram.py` + style token trong `app/ui/assets/custom.css` cho cả `mode="builder"` (Structured Vertical Flow Canvas: Trigger Card, nút `[+]` chèn cấp giữa 2 node, Step Cards có nhánh SVG `Chạy cấp` / `Tự động SKIP`, cung `Trả về sửa`, badge Linter, highlight kết quả Dry-run) và `mode="tracker"` (Horizontal Flow Strip + Modal sơ đồ đầy đủ).
  - Xây dựng trang `app/ui/pages/approval_workflows.py` (Master–Detail Fluent Compact, Dynamic Rule Builder đọc schema chứng từ, Split Visual Canvas + Step Inspector thêm/chèn/đổi thứ tự/xóa cấp lưu DB bền vững theo `UI-011`, và Drawer/Modal **Mô phỏng thử quy trình**).
- Test viết trước: `tests/unit/test_approval_flow_diagram.py`, `tests/unit/test_page_approval_workflows.py`, kiểm tra token Sáng/Tối (`tests/unit/test_dark_mode73.py`).
- Kiểm tra: `uv run pytest tests/unit/test_approval_flow_diagram.py tests/unit/test_page_approval_workflows.py tests/unit/test_dark_mode73.py -q` → 100% xanh.

### Bước 5 — Tích hợp Luồng Trình/Duyệt & Tracker vào `/ocr-documents` + Kiểm thử E2E 100% Action
- Làm:
  - Cập nhật `app/ui/pages/ocr_documents.py`: thêm nút mở nhanh **Quy trình duyệt**, bộ lọc `Chờ tôi duyệt` (có đếm số lượng) & `Bị trả về sửa`, thanh sơ đồ ngang `mode="tracker"` + Modal xem sơ đồ & lịch sử vòng duyệt, khóa input khi `IN_PROGRESS`, tổ hợp nút `Trình phê duyệt` / `Thu hồi trình` / `Phê duyệt cấp K` / `Trả về sửa` / `Từ chối` kèm Modal nhập lý do và thanh phản hồi tiến trình (`UI-013`).
  - Viết E2E Playwright bấm thử 100% component có action trên `/approval-workflows` và luồng trình → duyệt nhiều cấp / trả về sửa → duyệt hoàn tất trên `/ocr-documents` kèm đo `requestAnimationFrame < 1500 ms`.
- Test viết trước: `tests/e2e/test_approval_workflows_e2e.py` và mở rộng `tests/e2e/test_ocr_documents_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test`, `uv run pytest tests/e2e/test_approval_workflows_e2e.py tests/e2e/test_ocr_documents_e2e.py -q`.

## Chấp nhận khi
- [ ] Trang `/approval-workflows` hiển thị đúng chuẩn Fluent Compact Master–Detail (1440×900 & 1366×768, Sáng & Tối), vẽ **Sơ đồ luồng các bước duyệt trực quan** (`Trigger → Step 1..N + nhánh Skip/Trả về → Hoàn tất`), cho phép click chọn Node, chèn cấp bằng nút `[+]`, đổi thứ tự, xóa cấp, báo lỗi Linter trực tiếp và lưu bền vững qua F5.
- [ ] Rule Builder nạp động danh sách trường từ `HEADER_SCHEMA_JSON` của Loại chứng từ + biến hệ thống, không hardcode tên cột.
- [ ] Chức năng **Mô phỏng thử quy trình (Dry-run)** tô sáng đúng đường đi thực tế (cấp chạy, cấp `SKIP`, xung đột Maker–Checker) ngay trên Sơ đồ luồng.
- [ ] Chỉnh sửa quy trình đã có hồ sơ chạy tự tăng `POLICY_VERSION`, không làm hỏng các chứng từ đang `IN_PROGRESS`.
- [ ] Trang `/ocr-documents` hiển thị thanh sơ đồ tiến độ duyệt ngang + Modal sơ đồ chi tiết, khóa sửa dữ liệu khi đang trình, thực thi đúng Maker–Checker ở tầng Service, hỗ trợ `Trình` / `Thu hồi` / `Duyệt cấp` / `Trả về sửa (Round + 1)` / `Từ chối`, và chỉ bắn Outbound Webhook `OCR_DOC_APPROVED` (+ auto-push Dataset nếu bật) khi cấp cuối hoàn tất; giữ tương thích 100% với duyệt 1 bước khi không có quy trình khớp.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` và E2E Playwright (100% component có action, `rAF < 1500 ms`) đều xanh.

### Data Model Impact
- [ ] Migration cập nhật (`RECON_APPROVAL_POLICY`, `RECON_APPROVAL_POLICY_STEP`, `RECON_APPROVAL_INSTANCE`, `RECON_APPROVAL_STEP_TASK` + 2 cột liên kết trên `RECON_OCR_DOC`, chạy được trên SQLite batch mode và Oracle).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị 4 bảng mới đúng phân hệ và đường nối FK.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Mặc định seed sẵn 1 quy trình mẫu ở trạng thái **Nháp (`IS_ACTIVE = 'N'`)** cho chứng từ `INVOICE` (2 cấp: Kiểm soát chứng từ → Kế toán trưởng cho hóa đơn `>= 50,000,000`) để Admin dễ tham khảo sơ đồ và bật ngay khi cần, không ảnh hưởng luồng duyệt 1 bước mặc định khi chưa kích hoạt.
