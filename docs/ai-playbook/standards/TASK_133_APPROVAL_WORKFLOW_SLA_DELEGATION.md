# 133-approval-workflow-sla-delegation — Quy trình phê duyệt GĐ2: SLA & Leo thang tự động, Ủy quyền vắng mặt, Duyệt hàng loạt, Quorum và Mở rộng đa phân hệ

- Mã: `TASK_133_APPROVAL_WORKFLOW_SLA_DELEGATION`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-10 - Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ - Phụ thuộc: 14, 98, 124, 131, 132 - Nhánh git: `feat/133-approval-workflow-sla-delegation` Hoàn thiện **Giai đoạn 2 (GĐ2)** của hệ thống Quy trình phê duyệt nhiều cấp dựa trên nền tảng Core & Sơ đồ luồng trực quan của Task 132, bổ sung các năng lực vận hành doanh nghiệp (Enterprise Governance) mà không phải sửa lại kiến trúc nền:

# 133-approval-workflow-sla-delegation — Quy trình phê duyệt GĐ2: SLA & Leo thang tự động, Ủy quyền vắng mặt, Duyệt hàng loạt, Quorum và Mở rộng đa phân hệ

- Ngày tạo: 2026-12-10
- Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ
- Phụ thuộc: 14, 98, 124, 131, 132
- Nhánh git: `feat/133-approval-workflow-sla-delegation`

## Mục tiêu
Hoàn thiện **Giai đoạn 2 (GĐ2)** của hệ thống Quy trình phê duyệt nhiều cấp dựa trên nền tảng Core & Sơ đồ luồng trực quan của Task 132, bổ sung các năng lực vận hành doanh nghiệp (Enterprise Governance) mà không phải sửa lại kiến trúc nền:
1. **SLA, Nhắc hạn đa kênh & Leo thang tự động khi quá hạn (`worker/runner.py`)**:
   - Cấu hình thời hạn xử lý (`SLA_HOURS`, hỗ trợ giờ thực hoặc giờ làm việc), mốc nhắc trước hạn và kênh gửi cảnh báo (**Chuông Topbar**, **Email qua Mail Template Studio V2**, **Tin nhắn hệ thống trong Chat nội bộ**).
   - Tự động xử lý khi quá hạn (`WARN_ONLY` cảnh báo quá hạn | `ESCALATE_TO` gán thêm hoặc chuyển quyền cho người/vai trò dự phòng | `AUTO_SKIP_IF_CLEAN` tự bỏ qua cấp nếu hồ sơ không có lỗi/cảnh báo hậu kiểm).
2. **Ủy quyền phê duyệt khi vắng mặt / Nghỉ phép (`RECON_APPROVAL_DELEGATION`) & Điều phối lại hồ sơ kẹt (Admin Reassign)**:
   - Cho phép Người duyệt tự cài lịch ủy quyền có thời hạn (`Từ ngày giờ` → `Đến ngày giờ`, giới hạn theo Phân hệ hoặc Quy trình) hoặc Admin khai báo/điều phối hộ.
   - Tự động kiểm tra chống xung đột **Maker–Checker** (nếu người nhận ủy quyền trùng với người trình của hồ sơ đó thì không áp dụng ủy quyền cho hồ sơ đó) và ghi vết minh bạch trên Sơ đồ luồng lẫn `RECON_AUDIT_LOG` (*"Duyệt bởi user_B (theo ủy quyền từ user_A)"*).
3. **Đồng thuận Quorum ($K/M$ người duyệt) & Duyệt hàng loạt có kiểm soát (`Bulk Approval`)**:
   - Mở rộng quy tắc đồng thuận `QUORUM` (tối thiểu $K$ người trong nhóm đồng ý).
   - Cho phép cấu hình cờ `ALLOW_BULK` trên từng cấp duyệt (ví dụ tắt ở Cấp 1 để bắt buộc kiểm ảnh chứng từ Side-by-Side, bật ở Cấp 2/3 cho lãnh đạo chọn nhiều dòng duyệt nhanh một lần).
4. **Nâng cấp Sơ đồ luồng trực quan (`approval_flow_diagram.py`) & Mở rộng tái sử dụng đa phân hệ (`ISSUE`)**:
   - Vẽ trực tiếp **Nhánh phụ SLA & Leo thang** bên cạnh mỗi Step Card trên sơ đồ Builder (`SLA 8h → Quá hạn: Leo thang sang ADMIN`), hiển thị **Đồng hồ đếm ngược SLA** (Bình thường / Sắp quá hạn `< 25%` / Quá hạn) và **Huy hiệu Ủy quyền (`user_A ⇄ user_B`)** ngay trên Node ở cả màn Mô phỏng thử lẫn thanh Tracker tác nghiệp.
   - Tái sử dụng nguyên động cơ, màn hình `/approval-workflows` và component sơ đồ sang phân hệ thứ 2: **`ISSUE` — Xử lý chênh lệch (`/issues`)** (ví dụ phê duyệt đóng/xóa bỏ chênh lệch giá trị lớn), chứng minh kiến trúc `ENTITY_TYPE` vận hành đa phân hệ không cần viết lặp code.

## Phạm vi
1. **Schema DB, Migration (SQLite batch mode & Oracle) & Data Model Explorer**:
   - Tạo bảng `RECON_APPROVAL_DELEGATION`:
     - `ID`, `FROM_USER_ID` (FK → `RECON_USER.ID`), `TO_USER_ID` (FK → `RECON_USER.ID`), `ENTITY_TYPE` (`'*'` hoặc `'OCR_DOC'`, `'ISSUE'`, ...), `POLICY_ID` (FK nullable → `RECON_APPROVAL_POLICY.ID`), `VALID_FROM`, `VALID_TO`, `REASON`, `IS_ACTIVE` (`Y`/`N`), `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
   - Mở rộng cột GĐ2 trên `RECON_APPROVAL_POLICY_STEP`:
     - `ALLOW_BULK` (`Y`/`N`, mặc định `'N'`), `SLA_HOURS` (nullable int), `SLA_CALENDAR_MODE` (`WALL_CLOCK` | `BUSINESS_HOURS`, mặc định `'WALL_CLOCK'`), `REMIND_BEFORE_MINUTES` (nullable int), `NOTIFY_CHANNELS_JSON` (`["IN_APP", "EMAIL", "CHAT"]`), `ESCALATION_ACTION` (`NONE` | `WARN_ONLY` | `ESCALATE_TO` | `AUTO_SKIP_IF_CLEAN`), `ESCALATE_TO_TYPE` (`ROLE` | `USERS`, nullable), `ESCALATE_TO_REFS_JSON` (nullable).
   - Mở rộng cột GĐ2 trên `RECON_APPROVAL_STEP_TASK`:
     - `QUORUM_REQUIRED` (nullable int), `ALLOW_BULK` (`Y`/`N`), `DUE_AT` (nullable, index `(STATUS, DUE_AT)` để Worker quét `O(log N)` không full-scan), `REMINDED_AT` (nullable), `ESCALATED_AT` (nullable), `ESCALATED_TO_JSON` (nullable), `DELEGATED_FROM_USER_ID` (FK nullable → `RECON_USER.ID`).
   - Mở rộng nhẹ `RECON_ISSUE` (nếu cần cột liên kết nhanh `APPROVAL_INSTANCE_ID` nullable để tránh N+1 khi render danh sách `/issues`).
   - Chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`, đồng bộ kiểm thử Data Model.
2. **Engine SLA, Lịch giờ hành chính & Giải quyết Ủy quyền (`app/engine/approval_sla.py` & `app/engine/approval_rules.py`)**:
   - Hàm thuần tính `compute_sla_due_at(started_at, sla_hours, calendar_mode)` (giờ Việt Nam; `BUSINESS_HOURS` tính Thứ 2–Thứ 6 khung `08:00–17:30` cấu hình được, không hardcode cố định).
   - Hàm thuần phân loại trạng thái SLA cho Sơ đồ luồng: `ON_TRACK` | `WARNING` (còn `< 25%` thời lượng hoặc đã vào ngưỡng `REMIND_BEFORE_MINUTES`) | `BREACHED` (đã quá `DUE_AT`).
   - Hàm giải quyết danh sách người duyệt hiệu lực có xét `RECON_APPROVAL_DELEGATION` đang còn hạn (`VALID_FROM <= now <= VALID_TO`), chống vòng lặp ủy quyền bắc cầu (`A → B → A`) và tự động bỏ qua ủy quyền nếu `TO_USER` vi phạm Maker–Checker trên hồ sơ cụ thể.
   - Mở rộng `QUORUM` ($1 \le K \le M$) và cập nhật `lint_policy_definition` + `simulate_policy_flow` để hiển thị cả nhánh SLA & người nhận ủy quyền thực tế khi chạy **Mô phỏng thử**.
3. **Worker Quét SLA / Escalation, Thông báo Đa kênh & Service Bulk / Delegation (`app/services/approval_workflow.py`, `worker/runner.py`)**:
   - CRUD Ủy quyền vắng mặt (`list_delegations`, `save_delegation`, `revoke_delegation`): người dùng thường chỉ quản lý ủy quyền của chính mình (`FROM_USER_ID == ctx.user_id`), `ADMIN` quản lý/thu hồi được toàn hệ thống; thêm `admin_reassign_step_task` (bắt buộc nhập lý do + ghi `RECON_AUDIT_LOG`) cho trường hợp người duyệt nghỉ đột xuất chưa kịp lập ủy quyền.
   - Tác vụ nền `process_due_approval_slas(worker_id, engine=...)` gắn vào chu kỳ `worker/runner.py`:
     - Quét các `RECON_APPROVAL_STEP_TASK` đang `PENDING` sắp đến hạn (`REMINDED_AT IS NULL`) hoặc quá hạn (`DUE_AT <= now` và `ESCALATED_AT IS NULL`), khóa cập nhật chống gửi trùng giữa nhiều vòng quét.
     - Phát thông báo theo `NOTIFY_CHANNELS_JSON` tái sử dụng 100% hạ tầng sẵn có:
       1. `IN_APP`: tạo `RECON_NOTIFICATION` trên Chuông Topbar.
       2. `EMAIL`: phát qua Unified Event Mail Dispatcher (`Mail Template Studio V2`, Task 124).
       3. `CHAT`: gửi tin nhắn thông báo hệ thống vào cuộc trò chuyện trực tiếp tới người duyệt trong `Chat nội bộ` (Task 131).
     - Thực thi `ESCALATION_ACTION` (`WARN_ONLY`, `ESCALATE_TO`, hoặc `AUTO_SKIP_IF_CLEAN` kèm kiểm tra chứng từ sạch lỗi hậu kiểm) và ghi `RECON_AUDIT_LOG`.
   - API `bulk_approve_entities(ctx, entity_type, entity_ids, comment)`:
     - Kiểm tra từng hồ sơ trong 1 batch gọn (chống N+1 query): chỉ duyệt các hồ sơ đang ở cấp có `ALLOW_BULK == 'Y'` và user hiện tại hợp lệ (bao gồm quyền nhận ủy quyền + không vi phạm Maker–Checker); trả báo cáo chi tiết `{succeeded_ids, skipped_items_with_reason}`.
4. **Nâng cấp Sơ đồ luồng trực quan (`approval_flow_diagram.py`) & Giao diện `/approval-workflows`**:
   - Trên **`mode="builder"` (`/approval-workflows`)**:
     ```text
       ┌──────────────────────────────────────────────────────────┐
       │ CẤP 2 · Kế toán trưởng             [Bulk: Bật] [Quorum 2]│
       │ Người duyệt: Vai trò FINANCE_LEAD (Đang ủy quyền 1 người)│
       └──────────────────────────┬───────────────────────────────┘
                                  ├───▶ [⏱ SLA 16h (Giờ làm việc) → Quá hạn: Leo thang ADMIN]
                                  ▼
     ```
     - Vẽ nhánh phụ SVG **SLA & Escalation** bên cạnh các Step Card có cài SLA, cùng huy hiệu `Bulk` và `Quorum K`.
     - Trong **Mô phỏng thử (Dry-run)**: hiển thị rõ thời hạn SLA dự kiến từng cấp, đường leo thang khi quá hạn và mũi tên chuyển quyền `user_A ⇄ user_B (Ủy quyền nghỉ phép)`.
   - Trên **`mode="tracker"` (`/ocr-documents`, `/issues` & Modal chi tiết)**:
     - Gắn chip SLA có icon đồng hồ + chữ trạng thái (`Còn 6 giờ`, `Sắp quá hạn · còn 40 phút`, `Quá hạn 2 giờ · Đã leo thang`) và nhãn minh bạch `Duyệt bởi user_B (ủy quyền từ user_A)`.
   - Bổ sung trên `/approval-workflows`:
     - Nút **Ủy quyền vắng mặt** mở Drawer quản lý lịch ủy quyền có thời hạn (ai cũng mở để cài lịch nghỉ phép cá nhân được qua nút nhanh hoặc trên `/approval-workflows`).
     - Các trường cấu hình GĐ2 trong **Step Inspector**: `Quy tắc Quorum K`, Switch `Cho phép duyệt hàng loạt`, `Thời hạn SLA (giờ)`, `Chế độ lịch SLA`, `Nhắc trước hạn`, MultiSelect `Kênh thông báo`, `Hành động khi quá hạn` và `Người/Vai trò nhận leo thang`.
5. **Duyệt hàng loạt trên `/ocr-documents` & Tái sử dụng quy trình cho `/issues` (`Xử lý chênh lệch`)**:
   - Trên `/ocr-documents`:
     - Hỗ trợ chọn nhiều chứng từ ở bộ lọc `Chờ tôi duyệt` → bấm **Duyệt hàng loạt** (mở Modal xác nhận danh sách đủ điều kiện `ALLOW_BULK == 'Y'`, nhập ghi chú chung, hiển thị thanh tiến trình `UI-013` và tóm tắt kết quả).
     - Nút **Ủy quyền của tôi** mở nhanh Drawer cài lịch vắng mặt ngay từ màn duyệt chứng từ; nút **Điều phối lại** (chỉ `ADMIN`) trên Modal chi tiết quy trình khi hồ sơ bị kẹt.
   - Mở rộng sang phân hệ **`ISSUE` (`/issues`)**:
     - Đăng ký adapter `ENTITY_TYPE = 'ISSUE'` (ngữ cảnh điều kiện đọc động từ `status`, `resolution_type`, `diff_amount`, `template_code` của chênh lệch).
     - Khi Admin bật một quy trình `ENTITY_TYPE = 'ISSUE'` trên `/approval-workflows` (ví dụ chênh lệch có `abs_diff_amount >= 20,000,000` khi xin đóng/bỏ qua phải qua Cấp 1 Tổ trưởng → Cấp 2 Admin), màn `/issues` tự động hiển thị cùng thanh `approval_flow_diagram(..., mode="tracker")` và các nút `Trình phê duyệt` / `Phê duyệt` / `Trả về` mà không cần viết thêm bất kỳ bảng hay màn cấu hình mới nào.

## Ngoài phạm vi
- Không tích hợp lịch ngày lễ quốc gia tự động từ API Internet ngoài (cho phép cấu hình danh sách ngày nghỉ lễ nội bộ qua cài đặt/JSON hoặc mặc định Thứ 2–Thứ 6).
- Không duyệt qua cú pháp reply email trực tiếp (người duyệt bấm link từ Email / Chat nội bộ mở thẳng hồ sơ trên Web App có phiên đăng nhập xác thực an toàn).

## Thiết kế
- Giữ nguyên chuẩn Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`), 100% design token Sáng & Tối (`test_dark_mode73.py`).
- Màu cảnh báo SLA luôn đi kèm icon Lucide + chữ tiếng Việt rõ nghĩa (`Đúng hạn`, `Sắp đến hạn`, `Quá hạn`), không chỉ dùng màu đơn độc, không dùng emoji, không dùng dấu chấm than.
- Tuân thủ đầy đủ các bài học `UI-001`, `UI-007`..`UI-013`.

## Spec liên quan
- `docs/specs/04_storage_temp_audit.md` (ghi `RECON_AUDIT_LOG` cho ủy quyền, điều phối lại, leo thang SLA và duyệt hàng loạt)
- `docs/specs/05_services_pages.md` (`ServiceResult`, RBAC)
- `docs/specs/08_oracle_metadata.md` (tương thích SQLite batch mode & Oracle)
- `docs/tasks/124-mail-studio-v2/task.md`, `docs/tasks/131-internal-chat-core/task.md`, `docs/tasks/132-approval-workflow-core/task.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `worker/runner.py`: vòng lặp xử lý hàng đợi định kỳ (`run_integration_cycle`) dùng chung để quét SLA/Escalation mà không cần cài thêm Celery/Redis.
  - `app/services/mail_dispatcher.py` (Task 124), `app/services/notification.py` (Task 78) và `app/services/chat_service.py` (Task 131): 3 kênh thông báo nội bộ sẵn có.
  - `app/services/issue_service.py` & `app/ui/pages/issues.py` (Task 14): phân hệ xử lý chênh lệch đối soát dùng để tích hợp tái sử dụng `ENTITY_TYPE = 'ISSUE'`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Tipalti / Coupa AP (Visual SLA Branch & Automated Escalation)** | Gắn nhánh SLA ngay cạnh bước duyệt trên sơ đồ, đồng hồ đếm ngược 3 mức màu trên hộp thư duyệt, tự leo thang lên cấp quản lý dự phòng khi quá hạn giúp hóa đơn không bao giờ bị ngâm quên | Cấu hình lịch ca kíp đa múi giờ toàn cầu rất nặng cho ứng dụng nội bộ 1 múi giờ | **Chọn nhánh SVG SLA & Escalation trực tiếp trên Step Card** + 2 chế độ lịch tinh gọn (`Giờ thực` / `Giờ làm việc Việt Nam`) + 3 hành động quá hạn chạy qua `worker/runner.py` |
| **Workday / SAP Concur (Time-bound Delegation with SoD Check)** | Ủy quyền có ngày bắt đầu/kết thúc tự hết hạn, lọc được theo phạm vi nghiệp vụ, tự chặn gian lận nếu người nhận ủy quyền chính là người lập phiếu và ghi rõ tên cả 2 người trên Audit Trail | Một số hệ thống cho phép ủy quyền bắc cầu nhiều tầng (`A → B → C`) gây khó truy vết trách nhiệm | **Chọn ủy quyền 1 tầng trực tiếp (`A → B`, chặn vòng lặp bắc cầu)**, tự kiểm tra Maker–Checker trên từng hồ sơ và hiển thị minh bạch `user_B (ủy quyền từ user_A)` trên cả Sơ đồ luồng lẫn Audit Log |
| **Ramp / Linear Triage (Controlled Bulk Approval)** | Cho phép lãnh đạo chọn nhiều hồ sơ rủi ro thấp duyệt nhanh 1 lần, nhưng khóa cứng không cho duyệt gộp các bước kiểm tra chứng từ gốc lần đầu | Nếu mở Bulk tràn lan cho mọi cấp sẽ làm nhân viên bấm duyệt mù không kiểm tra ảnh hóa đơn | **Chọn cờ `ALLOW_BULK` cấu hình riêng trên từng cấp duyệt** (mặc định tắt ở cấp kiểm tra đầu, Admin chủ động bật cho cấp phê duyệt lãnh đạo) |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - Cơ chế **Entity Approval Adapter Registry** (`register_approval_entity_adapter("OCR_DOC", ...)` và `register_approval_entity_adapter("ISSUE", ...)`) giúp bất kỳ module nào sau này (`TEMPLATE`, `DATASET_BATCH`, `REPORT_EXPORT`) gắn vào hệ thống phê duyệt chỉ bằng ~40 dòng khai báo schema ngữ cảnh & hook hoàn tất, dùng chung 100% bảng DB, Worker SLA, Ủy quyền và Sơ đồ luồng.
  - **Chống hardcode**:
    - Khung giờ làm việc hành chính đọc từ `app/core/config.py` / `RECON_APP_SETTING` (mặc định `08:00–17:30`, Thứ 2–Thứ 6), kênh thông báo cấu hình theo từng cấp (`IN_APP`, `EMAIL`, `CHAT`).
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Chặn ủy quyền bắc cầu nhiều tầng (chỉ giải quyết 1 bước `FROM_USER → TO_USER`) để đảm bảo tính minh bạch kiểm toán nội bộ và truy vấn `O(1)`.

## Quyết định kiến trúc
1. **Quét SLA idempotent trong `worker/runner.py` qua index `(STATUS, DUE_AT)`**: dùng mốc `REMINDED_AT` và `ESCALATED_AT` để đảm bảo mỗi cấp chỉ nhắc hạn và leo thang đúng 1 lần, không spam thông báo khi Worker lặp chu kỳ.
2. **Ủy quyền vắng mặt an toàn tuyệt đối với Maker–Checker**: ủy quyền không bao giờ được phép vượt qua quy tắc `NO_SELF_APPROVE` / `STRICT_FOUR_EYES`; nếu người nhận ủy quyền trùng người trình trên hồ sơ X thì hồ sơ X vẫn giữ ở người/nhóm gốc hoặc chờ Admin điều phối.
3. **Entity Approval Adapter Registry chống viết lặp đa phân hệ**: chứng minh ngay trong task bằng việc kích hoạt `ENTITY_TYPE = 'ISSUE'` trên `/issues` dùng chung hoàn toàn trang `/approval-workflows` và component `approval_flow_diagram.py`.

## Các bước
### Bước 1 — Schema `RECON_APPROVAL_DELEGATION`, Cột SLA/Bulk/Quorum, Migration & Data Model Explorer
- Làm:
  - Thêm bảng `RECON_APPROVAL_DELEGATION`, mở rộng cột SLA/Escalation/Quorum/Bulk trên `RECON_APPROVAL_POLICY_STEP` & `RECON_APPROVAL_STEP_TASK` (+ cột liên kết `APPROVAL_INSTANCE_ID` trên `RECON_ISSUE`) trong `app/db/metadata.py` và Alembic migration (SQLite batch mode & Oracle).
  - Mở rộng DTOs trong `app/schemas/approval.py`, mã lỗi trong `app/schemas/errors.py`, cập nhật `app/services/schema_inspector.py` và chạy `uv run poe schema-introspect`.
- Test viết trước: unit test migration SQLite/Oracle, Pydantic validation cho SLA/Quorum/Delegation, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run poe db-migrate`, `uv run poe schema-introspect --check`, `uv run pytest tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -q`.

### Bước 2 — Engine SLA (`WALL_CLOCK` / `BUSINESS_HOURS`), Quorum & Giải quyết Ủy quyền vắng mặt (`app/engine/approval_sla.py`, `app/engine/approval_rules.py`)
- Làm:
  - Xây dựng `compute_sla_due_at`, `classify_sla_urgency` (`ON_TRACK` / `WARNING` / `BREACHED`), bộ giải quyết ủy quyền 1 tầng chống vòng lặp & kiểm tra Maker–Checker, quy tắc đồng thuận `QUORUM`, và mở rộng `simulate_policy_flow` trả thông tin nhánh SLA + đường rẽ ủy quyền.
- Test viết trước: `tests/unit/test_approval_sla_and_delegation.py` (tính hạn qua cuối tuần ở chế độ giờ làm việc, ủy quyền hết hạn không áp dụng, chặn ủy quyền tự xoay vòng `A → B`, chặn người nhận ủy quyền trùng người trình, tính đủ `QUORUM` $K/M$).
- Kiểm tra: `uv run pytest tests/unit/test_approval_sla_and_delegation.py tests/unit/test_approval_rules.py -q` → 100% xanh.

### Bước 3 — Service Delegation, Bulk Approval, Worker SLA/Escalation Đa kênh & Adapter `ISSUE`
- Làm:
  - Bổ sung CRUD `RECON_APPROVAL_DELEGATION`, `admin_reassign_step_task`, `bulk_approve_entities` (chống N+1, chỉ duyệt cấp bật `ALLOW_BULK == 'Y'`) trong `app/services/approval_workflow.py`.
  - Xây dựng `process_due_approval_slas` nối vào `worker/runner.py` và tích hợp gửi thông báo qua `IN_APP` (`RECON_NOTIFICATION`), `EMAIL` (Unified Mail Dispatcher) và `CHAT` (`chat_service`).
  - Tách **Entity Approval Adapter Registry** (`OCR_DOC` + `ISSUE`) và kết nối vòng đời phê duyệt vào `app/services/issue_service.py`.
- Test viết trước: `tests/unit/test_approval_worker_sla.py` và mở rộng `tests/unit/test_approval_workflow_service.py` (nhắc hạn & leo thang idempotent không gửi trùng, 3 chế độ `WARN_ONLY` / `ESCALATE_TO` / `AUTO_SKIP_IF_CLEAN`, duyệt thay theo ủy quyền ghi rõ cả 2 user trong Audit Log, Bulk Approve lọc đúng hồ sơ hợp lệ, và trình/duyệt `ISSUE` đầu-cuối).
- Kiểm tra: `uv run pytest tests/unit/test_approval_worker_sla.py tests/unit/test_approval_workflow_service.py -q` → 100% xanh.

### Bước 4 — Nâng cấp Sơ đồ luồng trực quan (Nhánh SLA + Đồng hồ đếm ngược + Huy hiệu Ủy quyền) & Drawer Ủy quyền trên `/approval-workflows`
- Làm:
  - Mở rộng `app/ui/components/approval_flow_diagram.py`: vẽ nhánh phụ SVG `SLA & Escalation`, badge `Bulk` / `Quorum K` trên `mode="builder"`; hiển thị chip đếm ngược SLA 3 mức + nhãn ủy quyền `user_A ⇄ user_B` trên `mode="tracker"` và trong kết quả **Mô phỏng thử**.
  - Cập nhật `app/ui/pages/approval_workflows.py`: bổ sung cấu hình SLA/Escalation/Quorum/Bulk trong Step Inspector, hỗ trợ chọn `Phân hệ = ISSUE` với danh sách trường động của Chênh lệch, và xây dựng **Drawer Quản lý Ủy quyền vắng mặt** (CRUD bền vững qua F5 theo `UI-011`).
- Test viết trước: mở rộng `tests/unit/test_approval_flow_diagram.py`, `tests/unit/test_page_approval_workflows.py` và `tests/unit/test_dark_mode73.py`.
- Kiểm tra: `uv run pytest tests/unit/test_approval_flow_diagram.py tests/unit/test_page_approval_workflows.py tests/unit/test_dark_mode73.py -q` → 100% xanh.

### Bước 5 — UI Duyệt hàng loạt trên `/ocr-documents`, Tích hợp Phê duyệt vào `/issues` & E2E 100% Action
- Làm:
  - Cập nhật `app/ui/pages/ocr_documents.py`: thêm nút **Duyệt hàng loạt** (kèm Modal xác nhận + thanh tiến trình `UI-013`), nút **Ủy quyền của tôi** mở nhanh Drawer lịch vắng mặt, và nút **Điều phối lại** (cho `ADMIN`) trên Modal chi tiết quy trình.
  - Cập nhật `app/ui/pages/issues.py`: nhúng thanh `approval_flow_diagram(..., mode="tracker")` và các nút `Trình phê duyệt` / `Phê duyệt` / `Trả về` / `Từ chối` khi chênh lệch khớp quy trình `ENTITY_TYPE = 'ISSUE'`.
  - Mở rộng E2E Playwright kiểm thử 100% action mới trên `/approval-workflows`, `/ocr-documents` và `/issues` kèm đo `rAF < 1500 ms`.
- Test viết trước: mở rộng `tests/e2e/test_approval_workflows_e2e.py`, `tests/e2e/test_ocr_documents_e2e.py` và test E2E cho luồng phê duyệt `/issues`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test`, `uv run pytest tests/e2e/test_approval_workflows_e2e.py tests/e2e/test_ocr_documents_e2e.py -q`.

## Chấp nhận khi
- [ ] Sơ đồ luồng trực quan hiển thị rõ nhánh SLA & Leo thang, huy hiệu `Quorum` / `Bulk`, đồng hồ SLA 3 trạng thái (có icon + chữ, Sáng & Tối) và nhãn chuyển tiếp Ủy quyền `user_A ⇄ user_B` ở cả màn Thiết lập, Mô phỏng thử lẫn thanh Tracker tác nghiệp.
- [ ] Worker tự động nhắc hạn và leo thang đúng cấu hình (`WARN_ONLY`, `ESCALATE_TO`, `AUTO_SKIP_IF_CLEAN`) qua các kênh được bật (`IN_APP`, `EMAIL`, `CHAT`), hoàn toàn idempotent không gửi trùng.
- [ ] Ủy quyền vắng mặt hoạt động đúng khung thời gian, tự động chặn nếu vi phạm Maker–Checker và ghi nhận đầy đủ cả người duyệt lẫn người ủy quyền vào Timeline & `RECON_AUDIT_LOG`.
- [ ] Duyệt hàng loạt (`Bulk Approval`) trên `/ocr-documents` chỉ thực thi cho các cấp bật `ALLOW_BULK == 'Y'` và báo cáo rõ kết quả từng dòng.
- [ ] Phân hệ `ISSUE` (`/issues`) đăng ký và chạy được quy trình phê duyệt nhiều cấp ngay trên cùng trang `/approval-workflows` và cùng component sơ đồ luồng.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` và E2E Playwright (100% component có action, `rAF < 1500 ms`) đều xanh.

### Data Model Impact
- [ ] Migration cập nhật (`RECON_APPROVAL_DELEGATION` + các cột SLA/Escalation/Quorum/Bulk trên `RECON_APPROVAL_POLICY_STEP`, `RECON_APPROVAL_STEP_TASK` và cột liên kết trên `RECON_ISSUE`, tương thích SQLite batch mode & Oracle).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị bảng `RECON_APPROVAL_DELEGATION` và các cột mới.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Khung giờ làm việc mặc định cho chế độ `BUSINESS_HOURS` đặt là `08:00–17:30` (Thứ 2 đến Thứ 6, giờ Việt Nam) và cho phép ghi đè qua biến cấu hình / `RECON_APP_SETTING`.
