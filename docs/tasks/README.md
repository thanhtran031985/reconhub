# Danh sách task

Bảng tổng các task, chia theo giai đoạn GĐ0–GĐ3 (docs/PRD.md Phần G). Bảng này là nguồn của `uv run poe tasks-dashboard` (hoặc `python scripts/tasks_dashboard.py`): giữ đúng các cột #, Task, Trạng thái, Phụ thuộc, Nhánh git.

| # | Task | Trạng thái | Phụ thuộc | Nhánh git |
|---|---|---|---|---|
| 00 | [00-repo-setup](00-repo-setup/task.md) — Khung repo Python trên Windows, SQLite + Alembic, poe, CI | ✅ | — | feat/00-repo-setup |
| 01 | [01-auth-users](01-auth-users/task.md) — Người dùng trên RECON_APP, đăng nhập, phân quyền 4 vai trò | ✅ | 00 | feat/01-auth-users |
| 02 | [02-data-sources](02-data-sources/task.md) — Data Source: nguồn Oracle và đích lưu RECON_APP | ✅ | 01 | feat/02-data-sources |
| 03 | [03-template-config](03-template-config/task.md) — TemplateConfig, version và service template | ✅ | 02 | feat/03-template-config |
| 04 | [04-excel-reader](04-excel-reader/task.md) — Đọc Excel, chuẩn hóa, control total, nạp dữ liệu tạm | ✅ | 00 | feat/04-excel-reader |
| 05 | [05-db-fetch](05-db-fetch/task.md) — SQL sinh từ bảng/cột, SQL guard, fetch Oracle qua VPN | ✅ | 02, 03 | feat/05-db-fetch |
| 06 | [06-compare-engine](06-compare-engine/task.md) — Gộp, ghép, so sánh, trạng thái, summary, export | ✅ | 04, 05 | feat/06-compare-engine |
| 07 | [07-run-queue-worker](07-run-queue-worker/task.md) — Run, hàng đợi, worker, dry-run, xóa dữ liệu tạm theo yêu cầu | ✅ | 03, 06 | feat/07-run-queue-worker |
| 08 | [08-app-shell-ui](08-app-shell-ui/task.md) — Component Dash Mantine, AppShell, Templates, Data Sources, Người dùng | ✅ | 01, 02, 03, 07 | feat/08-app-shell-ui |
| 09 | [09-template-wizard-ui](09-template-wizard-ui/task.md) — Wizard đăng ký template 5 bước và Sơ đồ diễn giải | ✅ | 07, 08 | feat/09-template-wizard-ui |
| 10 | [10-new-run-ui](10-new-run-ui/task.md) — Màn Chạy đối soát | ✅ | 07, 08 | feat/10-new-run-ui |
| 11 | [11-run-result-ui](11-run-result-ui/task.md) — Màn Kết quả run, grid động, Đã kiểm tra xong | ✅ | 07, 08 | feat/11-run-result-ui |
| 12 | [12-export-history](12-export-history/task.md) — Lịch sử run (xóa nhiều run), Dashboard tối thiểu, hoàn thiện MVP | ✅ | 10, 11 | feat/12-export-history |
| 13 | [13-metadata-migration](13-metadata-migration/task.md) — Chuyển RECON_APP từ SQLite sang Oracle, xóa bản lưu SQLite cũ | ✅ | 02, 12 | feat/13-metadata-migration |
| 14 | [14-issue-handling](14-issue-handling/task.md) — Xử lý chênh lệch | ✅ | 12 | feat/14-issue-handling |
| 15 | [15-dashboard-compare](15-dashboard-compare/task.md) — Dashboard đầy đủ và so sánh hai run | ✅ | 12 | feat/15-dashboard-compare |
| 16 | [16-production-readiness](16-production-readiness/task.md) — Triển khai trên Windows và Linux (không Docker) | ✅ | 00–15 | feat/16-production-readiness |
| 17 | [17-lookup-codes](17-lookup-codes/task.md) — Quản lý danh mục Lookup Code & Lookup Type dùng chung | ⬜ | 01, 08, 14 | feat/17-lookup-codes |
| 18 | [18-batch-run](18-batch-run/task.md) — Bộ đối soát và chạy nhiều template một lần | ✅ | 07, 12 | feat/18-batch-run |
| 19 | [19-menu-permission](19-menu-permission/task.md) — Phân quyền theo menu và phạm vi dữ liệu theo người chạy | ✅ | 01 | feat/19-menu-permission |
| 20 | [20-menu-admin](20-menu-admin/task.md) — Danh sách menu cho Admin | ✅ | 19 | feat/20-menu-admin |
| 21 | [21-reporting-core](21-reporting-core/task.md) — Reporting Core và versioning | ✅ | 19, 20 | feat/21-reporting-core |
| 22 | [22-reporting-source](22-reporting-source/task.md) — Nguồn dữ liệu CUSTOM_SQL / VIEW / TABLE | ✅ | 21 | feat/22-reporting-source |
| 23 | [23-reporting-parameters](23-reporting-parameters/task.md) — Dynamic Parameter, LOV và layout 12 cột | ✅ | 22 | feat/23-reporting-parameters |
| 24 | [24-reporting-columns](24-reporting-columns/task.md) — Column mapping và result layout | ✅ | 23 | feat/24-reporting-columns |
| 25 | [25-reporting-execution](25-reporting-execution/task.md) — Report execution, pagination và history | ✅ | 24 | feat/25-reporting-execution |
| 26 | [26-reporting-export](26-reporting-export/task.md) — Background export XLSX/CSV/ZIP | ✅ | 25 | feat/26-reporting-export |
| 27 | [27-reporting-ui](27-reporting-ui/task.md) — UI Report Center, Viewer và Wizard | ✅ | 26 | feat/27-reporting-ui |
| 28 | [28-reporting-integration](28-reporting-integration/task.md) — Permission, audit, Oracle migration và hồi quy | ✅ | 27 | feat/28-reporting-integration |
| 29 | [29-reporting-fluent-ui](29-reporting-fluent-ui/task.md) — Đồng bộ giao diện Báo cáo động theo thiết kế chuẩn Screen16 preview.html | ✅ | 27, 28 | feat/29-reporting-fluent-ui |
| 30 | [30-menu-search](30-menu-search/task.md) — Bỏ badge "Mới" ở menu thanh bên và thêm ô tìm kiếm menu ở header | ✅ | 19, 20 | feat/30-menu-search |
| 31 | [31-data-model-explorer](31-data-model-explorer/task.md) — Data Model Explorer + Automatic ER Diagram (DATA-MODEL-01) | ✅ | 19, 20 | feat/31-data-model-explorer |
| 32 | [32-report-delete](32-report-delete/task.md) — Xóa hẳn báo cáo (Report Master) trên /report-admin + sửa cột Thao tác trống với báo cáo chưa có template | ✅ | 21, 27, 28 | feat/32-report-delete |
| 34 | [34-version-reopen](34-version-reopen/task.md) — Mở lại version ACTIVE/DRY_RUN_OK về DRAFT + dry-run preview trên ACTIVE | ✅ | 21, 25, 33 | feat/34-version-reopen |
| 35 | [35-report-aggrid](35-report-aggrid/task.md) — Thay grid cột bước 4 bằng AG Grid (hết treo trang khi lưu/kéo-thả) | ✅ | 21, 24, 33, 34 | feat/35-report-aggrid |
| 95 | [95-db-column-lookup-mapping](95-db-column-lookup-mapping/task.md) — Đồng bộ nhãn cột từ lookup DB_COLUMN_MAPPING khi tạo report template và migrate cột fact_bill | ✅ | 17, 24, 27 | feat/95-db-column-lookup-mapping |
| 96 | [96-smtp-email-export](96-smtp-email-export/task.md) — Trang cấu hình máy chủ SMTP và gửi email đính kèm file xuất | ✅ | 01, 08, 19 | feat/96-smtp-email-export |
| 97 | [97-email-template-builder](97-email-template-builder/task.md) — Hệ thống Mẫu Email động, kéo thả và Live Preview theo chức năng | ✅ | 96 | feat/97-email-template-builder |
| 98 | [98-mail-template-studio](98-mail-template-studio/task.md) — Phân hệ Mail Template Studio (No-Code Email Builder & Multi-Version Engine) | ✅ | 97 | feat/98-mail-template-studio |
| 99 | [99-ui-ux-audit-rubric](99-ui-ux-audit-rubric/task.md) — Chuẩn hóa tiêu chí rà soát UI/UX (Astryx Rubric) và tinh chỉnh giao diện Mail Template Studio | ✅ | 98 | feat/99-ui-ux-audit-rubric |
| 100 | [100-multi-profile-run](100-multi-profile-run/task.md) — Chọn nhiều profile khi chạy đối soát và hỗ trợ hiển thị lịch sử | ✅ | 10, 12 | feat/100-multi-profile-run |
| 101 | [101-interactive-grid](101-interactive-grid/task.md) — Chuyển grid danh sách sang Interactive Grid (Tabulator) phong cách Oracle APEX | ✅ | 18 | feat/101-interactive-grid |
| 102 | [102-fastapi-sso](102-fastapi-sso/task.md) — Hệ thống SSO nội bộ độc lập bằng FastAPI, tích hợp Dual-Mode và màn hình Flow SSO | ✅ | 01 | feat/102-fastapi-sso |
| 103 | [103-forgot-password-email](103-forgot-password-email/task.md) — Chức năng quên mật khẩu và đặt lại mật khẩu tự phục vụ qua email | ✅ | 01, 96 | feat/103-forgot-password-email |
| 104 | [104-layout-cache-perf](104-layout-cache-perf/task.md) — Cache layout, Persistent AppShell và tối ưu tốc độ tải trang | ✅ | 08, 19, 20, 27 | feat/104-layout-cache-perf |
| 105 | [105-multi-sso-oidc](105-multi-sso-oidc/task.md) — Hỗ trợ đăng ký nhiều SSO Provider (Google, Microsoft Entra ID, OIDC bên thứ 3) | ✅ | 102 | feat/105-multi-sso-oidc |
| 106 | [106-semantic-model-core](106-semantic-model-core/task.md) — Semantic Model Core, Catalog Constraints & Impact Analysis (REPORT-STUDIO-01A) | ✅ | 02, 19, 20, 21, 22, 31 | feat/106-semantic-model-core |
| 107 | [107-model-studio-ui](107-model-studio-ui/task.md) — Model Center & Semantic Model Studio UI (REPORT-STUDIO-01B) | ✅ | 106, 31, 104 | feat/107-model-studio-ui |
| 108 | [108-semantic-query-planner](108-semantic-query-planner/task.md) — Semantic Query Planner, Dialect & RLS Metadata Enforcement (REPORT-STUDIO-01C) | ✅ | 106 | feat/108-semantic-query-planner |
| 109 | [109-report-studio-viewer](109-report-studio-viewer/task.md) — Report Studio UI, Persistence & Viewer / Per-Visual Export Integration (REPORT-STUDIO-01D) | ✅ | 106, 107, 108, 25, 26, 27, 29 | feat/109-report-studio-viewer |
| 110 | [110-report-centers-tabulator](110-report-centers-tabulator/task.md) — Thiết kế lại /report-models và /report-studio giống /templates (Tabulator) | ✅ | 109 | feat/110-report-centers-tabulator |
| 111 | [111-shared-lov-and-studio-params](111-shared-lov-and-studio-params/task.md) — Thư viện Shared LOV (kiểu APEX) và đồng bộ Tham số/LOV ở Report Studio | ✅ | 109, 110 | feat/111-shared-lov-and-studio-params |
| 112 | [112-ai-project-learning-memory](112-ai-project-learning-memory/task.md) — Hệ thống Project Learning Memory V2 & Skill `/bai-hoc` | ✅ | 00 | feat/112-ai-project-learning-memory |
| 113 | [113-semantic-viewer-sql-chart-layout](113-semantic-viewer-sql-chart-layout/task.md) — Sửa SQL thực hiện 500 dòng, hiển thị Chart bị che khuất và đồng bộ layout Report Viewer | ✅ | 109, 111 | feat/113-semantic-viewer-sql-chart-layout |
| 114 | [114-report-studio-extended-charts](114-report-studio-extended-charts/task.md) — Bổ sung 2 nhóm biểu đồ mở rộng cho Report Studio (Tỷ trọng/Phân cấp & Xu hướng/So sánh) | ✅ | 109, 113 | feat/114-report-studio-extended-charts |
| 115 | [115-dynamic-form-designer](115-dynamic-form-designer/task.md) — Dynamic Form Designer, Rules Engine, GenericSaveService & cơ chế Attach Form/Modal dùng chung | ✅ | 109, 111 | feat/115-dynamic-form-designer |
| 116 | [116-dynamic-form-report-lovs](116-dynamic-form-report-lovs/task.md) — Gắn Dynamic Form (Pilot) vào màn hình Thư viện LOV (`/report-lovs`) | ✅ | 111, 115 | feat/116-dynamic-form-report-lovs |
| 117 | [117-dynamic-form-cau-hinh](117-dynamic-form-cau-hinh/task.md) — Mở rộng Dynamic Form (DFF) toàn bộ nhóm CẤU HÌNH | ✅ | 115, 116 | feat/117-dynamic-form-cau-hinh |
| 118 | [118-codebase-audit-and-optimization](118-codebase-audit-and-optimization/task.md) — Rà soát toàn diện & Tối ưu mã nguồn ReconHub (Bảo mật, Hiệu năng SQLite/Oracle, DRY Python/JS, UI & Test Hygiene) | ✅ | 112, 115, 116, 117 | feat/118-codebase-audit-and-optimization |
| 119 | [119-table-column-visibility](119-table-column-visibility/task.md) — Ẩn/hiện toàn bộ cột trên bảng (ưu tiên cột bảng trước, cột mở rộng sau) | ✅ | 101, 110, 117, 118 | feat/119-table-column-visibility |
| 120 | [120-dataset-core-upload](120-dataset-core-upload/task.md) — Dataset Core, 4 chế độ ghi & Upload Excel/CSV vào RECON_APP + nối Report Studio / Đối soát | ✅ | 04, 07, 19, 31, 106, 109 | feat/120-dataset-core-upload |
| 121 | [121-api-integration-flows](121-api-integration-flows/task.md) — RESTful API Connector, Quản lý Luồng Tích Hợp (WRITE_MODE theo nguồn) & Lập lịch Worker | ✅ | 120 | feat/121-api-integration-flows |
| 122 | [122-inbound-webhooks](122-inbound-webhooks/task.md) — Inbound Webhook (HMAC-SHA256, Idempotency, Inbox Queue → Integration Flow) | ✅ | 121 | feat/122-inbound-webhooks |
| 123 | [123-outbound-webhooks](123-outbound-webhooks/task.md) — Outbound Webhook (Outbox Queue, HMAC Signing, Exponential Backoff & Event Hooks) | ✅ | 121 | feat/123-outbound-webhooks |
| 124 | [124-mail-studio-v2](124-mail-studio-v2/task.md) — Tái kiến trúc Mail Template Studio V2, Master Brand Layout & Unified Event Mail Dispatcher | ✅ | 96, 98, 99, 103, 117 | feat/124-mail-studio-v2 |
| 125 | [125-universal-webhook-bus](125-universal-webhook-bus/task.md) — Universal Outbound Event Bus (Audit-Driven Transactional Outbox, Dynamic Event Catalog & Content Filtering) | ✅ | 121, 123 | feat/125-universal-webhook-bus |
| 126 | [126-visual-webhook-payload-mapper](126-visual-webhook-payload-mapper/task.md) — Trình thiết kế Mapping kéo thả Field → JSON (Visual Webhook Payload Mapper) | ✅ | 123, 125 | feat/126-visual-webhook-payload-mapper |
| 127 | [127-data-model-perf-optimization](127-data-model-perf-optimization/task.md) — Tối ưu hiệu năng trang Mô hình dữ liệu (`/data-model`): Reflection 1-connection, Caching & Slim DOM/Lazy Drawers | ✅ | 31, 118 | feat/127-data-model-perf-optimization |
| 128 | [128-ocr-document-studio](128-ocr-document-studio/task.md) — OCR Document Studio đa chứng từ (Hóa đơn, PO, SO, Phiếu kho & Chứng từ tùy chỉnh · Offline-First + Multi-LLM + Mở rộng Ollama) | ✅ | 120, 121, 127 | feat/128-ocr-document-studio |
| 129 | [129-ollama-local-llm-provider](129-ollama-local-llm-provider/task.md) — Tích hợp Runtime Ollama Local cho OCR Document Studio (Structured JSON, Vision Fallback, Quản lý Model & Local Privacy) | 🔄 | 128 | feat/129-ollama-local-llm-provider |
| 130 | [130-ocr-auto-ingest-hub](130-ocr-auto-ingest-hub/task.md) — Kênh nạp chứng từ tự động đa nguồn (Watch Folder Server · Web API · Web UI Queue) → OCR tự động → Duyệt thủ công & Outbound Webhook | ✅ | 123, 125, 126, 128, 129 | feat/130-ocr-auto-ingest-hub |
| 131 | [131-internal-chat-core](131-internal-chat-core/task.md) — Ứng dụng Chat nội bộ GĐ1 nhúng trực tiếp trong ReconHub (Phương án C: Chat 1–1 · Nhóm · Đính kèm · Realtime SSE · Badge Topbar) | ✅ | 19, 31, 118 | feat/131-internal-chat-core |
| 132 | [132-approval-workflow-core](132-approval-workflow-core/task.md) — Hệ thống Quy trình phê duyệt nhiều cấp GĐ1, Sơ đồ luồng trực quan (Visual Flow Builder & Tracker), Mô phỏng Dry-run và Phê duyệt Chứng từ OCR | ✅ | 19, 31, 120, 125, 128, 130 | feat/132-approval-workflow-core |
| 133 | [133-approval-workflow-sla-delegation](133-approval-workflow-sla-delegation/task.md) — Quy trình phê duyệt GĐ2: SLA & Leo thang tự động, Ủy quyền vắng mặt, Duyệt hàng loạt, Quorum và Mở rộng đa phân hệ | ✅ | 14, 98, 124, 131, 132 | feat/133-approval-workflow-sla-delegation |
| 999 | [999-ai-engineering-playbook](999-ai-engineering-playbook/task.md) — AI Engineering Playbook & Screen Knowledge Base (Kho tri thức cách code dự án bằng AI, Hồ sơ Màn hình Đa-Stack & Xuất gói Hybrid Đa-AI) | ✅ | 19, 31, 112, 118, 132 | feat/999-ai-engineering-playbook |
| 1000 | [1000-ai-playbook-deep-blueprint-and-scroll-guard](1000-ai-playbook-deep-blueprint-and-scroll-guard/task.md) — Nâng cấp Chiều sâu Giải phẫu Màn hình `/ai-playbook`, Tách 2 Chế độ Đóng gói & Chuẩn hóa Kiểm thử Scroll Dọc-Ngang E2E | ✅ | 31, 112, 118, 999 | feat/1000-ai-playbook-deep-blueprint-and-scroll-guard |
| 1001 | [1001-ai-playbook-task-artifacts-project-docs-and-screenshots](1001-ai-playbook-task-artifacts-project-docs-and-screenshots/task.md) — Liên kết Hồ sơ Task (`task/plan/decisions/checklist`), Tài liệu Dự án & Chụp Screenshot Màn hình/Chức năng/Modal | ✅ | 31, 112, 118, 999, 1000 | feat/1001-ai-playbook-task-artifacts-project-docs-and-screenshots |
| 1002 | [1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links](1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links/task.md) — Phân quyền dữ liệu OCR theo user, Log Notification trong Track Log Workflow & Link click được trong Chat nội bộ | ✅ | 128, 130, 131, 132, 133 | feat/1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links |
| 1003 | [1003-ai-report-analyst-ollama](1003-ai-report-analyst-ollama/task.md) — Trợ lý AI Hỏi đáp Dữ liệu Report Studio qua Ollama Local (Chat · Test SQL · Chart · Table · Excel · Word) | ✅ | 108, 109, 110, 129, 131 | feat/1003-ai-report-analyst-ollama |
| 1004 | [1004-ops-incidents-and-execution-logs](1004-ops-incidents-and-execution-logs/task.md) — Trung tâm Nhật ký chạy, Giám sát lỗi Hệ thống/AI & Báo lỗi Toàn cục kèm Ảnh chụp | ✅ | 01, 08, 17, 19, 31, 131, 1003 | feat/1004-ops-incidents-and-execution-logs |
| 1005 | [1005-bug-workflow-schema-collab-subtask](1005-bug-workflow-schema-collab-subtask/task.md) — GĐ1 (1/4): Schema & Migration mở rộng Luồng Bug (Approver, Collaborators, Sub-task, Checklist & Deadline/Gia hạn) | ✅ | 1004 | feat/1005-bug-workflow-schema-collab-subtask |
| 1006 | [1006-bug-state-machine-approval-and-subtask-service](1006-bug-state-machine-approval-and-subtask-service/task.md) — GĐ1 (2/4): Nghiệp vụ State Machine chặt, Chống tự duyệt, Checklist, Sub-task ≤ 5 cấp & Xin gia hạn Bug | ✅ | 1004, 1005 | feat/1006-bug-state-machine-approval-and-subtask-service |
| 1007 | [1007-bug-assignee-workspace-and-approval-ui](1007-bug-assignee-workspace-and-approval-ui/task.md) — GĐ1 (3/4): Giao diện Việc tôi xử lý, Chờ tôi duyệt, Sub-task, Checklist & Xin gia hạn Bug | ✅ | 1004, 1006 | feat/1007-bug-assignee-workspace-and-approval-ui |
| 1008 | [1008-bug-kanban-and-table-dispatch](1008-bug-kanban-and-table-dispatch/task.md) — GĐ1 (4/4): Chế độ xem Bảng quản trị & Kanban Điều phối Bug tuân thủ State Machine | ✅ | 1006, 1007 | feat/1008-bug-kanban-and-table-dispatch |
| 1009 | [1009-bug-calendar-and-sla-reminder](1009-bug-calendar-and-sla-reminder/task.md) — GĐ2 (1/2): Lịch tháng xử lý Bug (7 cột), Nhắc hạn SLA tự động qua Worker & Cảnh báo Quá hạn | ✅ | 1005, 1006, 1007 | feat/1009-bug-calendar-and-sla-reminder |
| 1010 | [1010-bug-analytics-report-and-safe-export](1010-bug-analytics-report-and-safe-export/task.md) — GĐ2 (2/2): Dashboard KPI & Báo cáo Tiến độ Fix Bug theo Team + Xuất CSV/Excel an toàn | ✅ | 1006, 1008, 1009 | feat/1010-bug-analytics-report-and-safe-export |
| 1011 | [1011-ops-bug-chat-tree-and-workflow-polish](1011-ops-bug-chat-tree-and-workflow-polish/task.md) — Nâng cấp Chat trao đổi kèm File, Cây Cha–Con & Rollup %, Slider Tiến độ, Triage đầy đủ & Tự hoàn tất | ✅ | 1005, 1006, 1007, 1008 | feat/1011-ops-bug-chat-tree-and-workflow-polish |
| 1012 | [1012-ai-analyst-accuracy-and-semantic-sql](1012-ai-analyst-accuracy-and-semantic-sql/task.md) — Nâng cấp Độ chính xác Nghiệp vụ AI Analyst & Mở rộng Semantic SQL Compiler (Đợt 1–3) | ✅ | 108, 109, 129, 1003, 1004 | feat/1012-ai-analyst-accuracy-and-semantic-sql |
| 1013 | [1013-semantic-model-runtime-active-datasource](1013-semantic-model-runtime-active-datasource/task.md) — Phân giải Data Source đang Active lúc Runtime cho Semantic Model | ✅ | 02, 106, 107, 108, 109, 1003 | feat/1013-semantic-model-runtime-active-datasource |
| 1014 | [1014-fastapi-async-message-relay](1014-fastapi-async-message-relay/task.md) — Trung chuyển Message RESTful API Bất đồng bộ (FastAPI Hub · Callback 2 pha · Heartbeat · Workflow UI & Mock System B) | ✅ | 01, 13, 19, 31, 102, 121, 122, 123, 126, 132 | feat/1014-fastapi-async-message-relay |
| 1015 | [1015-inbound-data-api-engine](1015-inbound-data-api-engine/task.md) — Động cơ Inbound Data API Cấu hình hóa (Validate Payload động · Action-driven INSERT/UPDATE/DELETE · Ghi Cha–Con nguyên tử & FastAPI SYNC/ASYNC) | ✅ | 01, 13, 17, 19, 31, 115, 120, 121, 122, 125, 1014 | feat/1015-inbound-data-api-engine |
| 1016 | [1016-inbound-data-api-studio-o2c](1016-inbound-data-api-studio-o2c/task.md) — Studio Cấu hình Inbound Data API (No-Code Validation Rules · Mapping Cha–Con · Dry-Run Test & Mẫu Order-to-Cash) | ✅ | 19, 31, 101, 115, 120, 121, 122, 126, 1014, 1015 | feat/1016-inbound-data-api-studio-o2c |
| 1017 | [1017-inbound-api-visual-mapper-and-master-detail-keys](1017-inbound-api-visual-mapper-and-master-detail-keys/task.md) — Nâng cấp /inbound-apis: Trình thiết kế Mapping & Validate kéo-thả 3 cột (kiểu Task 126) + Động cơ Business Logic & Master–Detail ID tự sinh | ✅ | 17, 19, 31, 101, 115, 120, 121, 122, 126, 1014, 1015, 1016 | feat/1017-inbound-api-visual-mapper-and-master-detail-keys |

Thiết kế: 11 màn (designs/components/Screen01–Screen11), 13 thành phần, Gallery. Giao diện dựng bằng Dash Mantine Components.
- **00 → 01 → 02** nền: repo Python trên Windows, SQLite + Alembic, người dùng và đăng nhập, Data Source Oracle qua VPN.
- **03 → 04 → 05 → 06 → 07** engine và template (04 làm song song với 01–03 được). Xong 07: `uv run poe demo-run` chạy DTP end-to-end, có xóa dữ liệu tạm theo yêu cầu.
- **08 → 09, 10, 11 → 12** giao diện MVP. Xong 12 đưa lên UAT.
- **13** chuyển RECON_APP sang Oracle khi cần. **14, 15 → 16** mở rộng và triển khai.

## Đã chốt (31/10/2026)
- Toàn Python: Dash + dash-mantine-components + dash-ag-grid, Polars. Code bằng Google Antigravity (AGENTS.md, .agents/rules, .agents/skills).
- Không Docker. Dev trên Windows, chạy Python trực tiếp, Oracle server qua VPN (oracledb Thin). Lệnh qua poethepoet (`uv run poe …`). Script hỗ trợ viết bằng Python.
- RECON_APP trên SQLite, chuyển được sang Oracle (task 13); user/password schema Oracle đăng ký ở Data Sources.
- Người dùng và phân quyền lưu trong RECON_APP, đăng nhập bằng user của ứng dụng; mật khẩu tự do (không rỗng); không Entra ID.
- Dữ liệu tạm và file SQLite cũ chỉ xóa khi người dùng yêu cầu; hệ thống chỉ cảnh báo.
- Nguồn DB của template khai báo bằng bảng/view + cột lọc.
- Đối tượng test trên Oracle do người dùng tạo tay bằng `scripts/oracle/*.sql`.
- Task 16 viết hướng dẫn triển khai cho cả Windows và Linux.

## Điểm cần quyết định
- **CI:** GitHub Actions, Azure DevOps hay chưa cần. (task 00)
- **Host/service UAT/PROD và user chỉ đọc** cho nguồn thật; tên bảng/view DTP thật. (task 02, 05; không chặn)
- **Giới hạn:** 50MB/file, 1 triệu dòng/phía, khoảng tìm kiếm tối đa 93 ngày, cảnh báo dữ liệu tạm 5GB / 30 ngày – xác nhận hoặc đổi.
- **Thư viện cần hỏi trước khi cài:** axe-core cho playwright (12), waitress/gunicorn (16).
- **Server UAT/PROD** Windows hay Linux, có reverse proxy/HTTPS không. (task 16)

Mỗi decisions.md liệt kê câu hỏi còn mở của task đó.
