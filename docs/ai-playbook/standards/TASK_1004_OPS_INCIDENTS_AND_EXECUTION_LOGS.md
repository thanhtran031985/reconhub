# 1004-ops-incidents-and-execution-logs — Trung tâm Nhật ký chạy, Giám sát lỗi Hệ thống/AI & Báo lỗi Toàn cục kèm Ảnh chụp

- Mã: `TASK_1004_OPS_INCIDENTS_AND_EXECUTION_LOGS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Khả năng Quan sát (Observability) & Vận hành Hậu kiểm Toàn hệ thống - Phụ thuộc: 01, 08, 17, 19, 31, 131, 1003 - Nhánh git: `feat/1004-ops-incidents-and-execution-logs` Xây dựng hệ thống **Ghi nhận nhật ký thực thi & Xử lý sự cố toàn hệ thống** gồm hai luồng tích hợp thống nhất: 1. **Nhật ký chạy & Lỗi tự động (Auto Execution & Error Telemetry)**: tự động ghi lại các sự cố nội bộ (`@service` trong `app/se

# 1004-ops-incidents-and-execution-logs — Trung tâm Nhật ký chạy, Giám sát lỗi Hệ thống/AI & Báo lỗi Toàn cục kèm Ảnh chụp

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Khả năng Quan sát (Observability) & Vận hành Hậu kiểm Toàn hệ thống
- Phụ thuộc: 01, 08, 17, 19, 31, 131, 1003
- Nhánh git: `feat/1004-ops-incidents-and-execution-logs`

## Mục tiêu
Xây dựng hệ thống **Ghi nhận nhật ký thực thi & Xử lý sự cố toàn hệ thống** gồm hai luồng tích hợp thống nhất:
1. **Nhật ký chạy & Lỗi tự động (Auto Execution & Error Telemetry)**: tự động ghi lại các sự cố nội bộ (`@service` trong `app/services/__init__.py` gắn `request_id`, Flask/Dash callback errors, JS `window.onerror`) và nhật ký chạy AI Analyst (user hỏi, câu trả lời AI, thời gian chạy từng bước, SQL sinh ra, stacktrace đã che secret) để **Admin** tra cứu ngược mã tham chiếu (vd `d8b303ada8ef`), biết nguyên nhân gốc và hướng khắc phục.
2. **Báo lỗi & Upload/Dán ảnh chụp từ MỌI màn hình (Global In-App Bug Reporter)**: mọi end-user ở bất kỳ trang nào đều có thể bấm nút **"Báo lỗi"** trên thanh header chung (`app/ui/layout/shell.py`) hoặc từ banner lỗi, mô tả nội dung, tải lên/dán nhiều ảnh chụp màn hình (`Ctrl+V`) kèm ngữ cảnh tự động (`PAGE_PATH`, `VIEWPORT`, `USER/ROLE`, `REQUEST_ID` lỗi gần nhất) để **Admin phân công theo Team xử lý**, theo dõi tiến độ và ghi **Root Cause / Hướng fix**.

## Phạm vi
- **Schema & Alembic Migration (`app/db/metadata.py`, `migrations/versions/`)**:
  - `RECON_SYS_EVENT_LOG`: nhật ký chạy & lỗi tự động (`EVENT_TYPE`: `AI_RUN | SERVICE_ERROR | UI_CLIENT_ERROR | WORKER_ERROR`, `REQUEST_ID`, `ERROR_FINGERPRINT`, `OCCURRENCE_COUNT`, `PAGE_PATH`, `USER_NAME`, `SUMMARY`, `QUESTION_TEXT`, `ANSWER_TEXT`, `DURATION_MS`, `TRACE_JSON`, `STACKTRACE_MASKED`, `AI_MSG_ID`, `LAST_SEEN_AT`).
  - `RECON_SUPPORT_TICKET`: phiếu sự cố/báo lỗi chia team (`TICKET_CODE`, `SOURCE`: `USER_REPORT | FROM_EVENT_LOG`, `LINKED_EVENT_ID`, `REQUEST_ID`, `PAGE_PATH`, `BROWSER_INFO`, `TEAM_CODE`, `PRIORITY`, `STATUS`, `REPORTER_USERNAME`, `ASSIGNEE_USER_ID`, `TITLE`, `DESCRIPTION`, `ROOT_CAUSE`, `FIX_GUIDE`).
  - `RECON_SUPPORT_COMMENT` & `RECON_SUPPORT_ATTACHMENT`: trao đổi xử lý và tệp ảnh đính kèm (hỗ trợ nhiều ảnh, tên file gốc, MIME, kích thước, đường dẫn an toàn trong `RECON_STORAGE_DIR/support_attachments/`).
  - Seed danh mục **Team xử lý** cấu hình qua bảng danh mục dùng chung (`RECON_LOOKUP_CODE` `LOOKUP_TYPE = 'OPS_SUPPORT_TEAM'`): `UI` (UI / Giao diện), `BACKEND` (Backend / Nghiệp vụ), `AI` (AI / Ollama), `DATA` (Dữ liệu / Oracle), `INFRA` (Hệ thống / Hạ tầng) — không hardcode cố định.
- **Engine Masking & Telemetry Hook (`app/engine/ops_telemetry.py`, `app/services/__init__.py`)**:
  - Scrub thông tin nhạy cảm (`password`, `token`, `secret`, `Authorization`, `Fernet`, `DSN`) trước khi lưu `STACKTRACE_MASKED` hoặc `TRACE_JSON`.
  - Tính `ERROR_FINGERPRINT` (SHA-256) để gom các lỗi lặp lại (`OCCURRENCE_COUNT += 1`) thay vì phình bảng log.
  - Hook an toàn trong `@service` (cả lỗi `INTERNAL_ERROR` có `req_id` lẫn sự cố cần theo dõi) và AI Analyst pipeline (`_execute_ask_pipeline`) đồng bộ `AI_RUN`; bọc `try/except` fail-safe để việc ghi telemetry không làm sập nghiệp vụ chính.
- **Upload / Download Route an toàn (`app/routes/file_routes.py`)**:
  - Endpoint upload/tải ảnh phiếu lỗi (`/download/support-attachment/<int:attachment_id>`) kiểm tra magic bytes + MIME whitelist (`image/png`, `image/jpeg`, `image/webp`), giới hạn kích thước (5 MB/ảnh), kiểm quyền anti-IDOR (`ADMIN`, người báo lỗi, hoặc người được giao `ASSIGNEE_USER_ID`).
- **Global UI Bug Reporter trong App Shell (`app/ui/layout/shell.py`, `app/ui/assets/ops_reporter.js`)**:
  - Nút **"Báo lỗi"** trên topbar mọi trang + JS toàn cục bắt `window.onerror` / `unhandledrejection` (tối giản, có rate-limit chống spam) + bắt sự kiện dán ảnh `Ctrl+V` từ clipboard khi mở modal báo lỗi.
  - Modal báo lỗi toàn cục tự điền `PAGE_PATH`, kích thước màn hình, `REQUEST_ID` lỗi gần nhất trong phiên (`session/dcc.Store`), hỗ trợ xem trước ảnh vừa dán/upload trước khi gửi.
- **Màn hình `/ops-incidents` (`app/ui/pages/ops_incidents.py`, `app/ui/menus.py`, `app/ui/assets/custom.css`)**:
  - Phân quyền RBAC chặt (kiểm tại `app/services/ops_incident.py`):
    - **ADMIN**: toàn quyền xem cả **Tab 1 (Phiếu báo lỗi & Chia team)** lẫn **Tab 2 (Nhật ký chạy AI & Lỗi hệ thống)**; gán Team, Assignee, đổi trạng thái, ghi `Root Cause` & `Hướng fix`, tạo nhanh phiếu từ 1 dòng event log ("Giao team xử lý"), tự gửi thông báo qua `notify_user` (`recon_notification`).
    - **End-user (Operator / Viewer / Template Owner)**: chỉ xem được **Tab 1** giới hạn ở các phiếu **do chính mình báo cáo** (`REPORTER_USERNAME == ctx.username`), xem ảnh và theo dõi tiến độ/hướng dẫn phản hồi; **cấm truy cập** Tab Nhật ký/Stacktrace hệ thống (`FORBIDDEN`).

## Ngoài phạm vi
- Không gộp chung với bảng `RECON_ISSUE` / màn `/issues` (vốn là sai lệch nghiệp vụ đối soát Excel–Oracle có maker–checker riêng).
- Không gửi log hoặc stacktrace ra dịch vụ cloud bên ngoài (100% nội bộ trên `RECON_APP`).
- Không cho phép xóa sửa bất biến dòng nhật ký `RECON_SYS_EVENT_LOG` (chỉ Admin xem và liên kết tạo phiếu).

## Thiết kế
- `designs/tokens.json`, `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`, `.agents/rules/security.md`.

## Spec liên quan
- `docs/PRD.md`, `docs/specs/02_security_rbac.md`, `docs/specs/04_execution_worker_retention.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/__init__.py` (`@service`): đã sinh sẵn `req_id = uuid.uuid4().hex[:12]` cho mọi exception chưa bắt (`Lỗi hệ thống nội bộ (mã tham chiếu: {req_id})`).
  - `app/services/notification.py` (`notify_user`), `app/routes/file_routes.py` (`download_chat_attachment` anti-IDOR), `app/core/audit.py` (`write_audit_log`), và bảng `RECON_LOOKUP_CODE` cho danh mục động.
  - Layout Master–Detail + Lightbox xem ảnh tương đồng chuẩn Fluent Compact ở `app/ui/pages/ocr_documents.py` và `app/ui/pages/ai_analyst.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Sentry / Datadog RUM + User Feedback** | Gắn `event_id` tự động cho mọi exception; gom lỗi lặp theo `fingerprint`; liên kết 1-chạm phản hồi + ảnh user tới đúng stacktrace. | Thuần góc nhìn kỹ thuật cho Dev; thiếu dòng hỏi–đáp AI nghiệp vụ; replay DOM nặng. | Áp dụng `REQUEST_ID` liên thông + gom nhóm `ERROR_FINGERPRINT` + đính kèm ảnh từ banner lỗi. |
| **LangSmith / OpenAI Platform Logs** | Ghi Trace từng bước AI (câu hỏi, prompt rút gọn, SQL, thời gian chạy ms, kết quả); dễ kiểm chứng nguyên nhân AI sai/chậm. | Không có luồng tiếp nhận ảnh chụp màn hình và phân chia team cho các trang khác. | Đồng bộ AI Analyst runs vào `RECON_SYS_EVENT_LOG` để Admin tra cứu chéo câu hỏi–trả lời–latency–lỗi. |
| **Linear Asks / Jira Service Management** | Widget báo lỗi toàn cục ở header mọi màn hình; dán ảnh `Ctrl+V`; chia Team, Priority, Assignee, lưu `Root Cause & Fix Guide`. | Nếu tách rời telemetry server, user hay quên gửi URL hoặc mã lỗi kỹ thuật. | Dùng nút "Báo lỗi" toàn cục ở `shell.py` kết hợp danh mục Team cấu hình động và form `Root Cause / Fix Guide`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `ops_telemetry.py` (`record_system_event`, `mask_sensitive_payload`, `compute_error_fingerprint`) cho phép mọi worker/route/service (OCR, Webhook, Report Run, AI Analyst) đẩy sự kiện lỗi về cùng một kho chuẩn hóa.
    - Danh mục Team xử lý, mức ưu tiên đọc từ `RECON_LOOKUP_CODE` (quản trị thêm/sửa Team mới không cần sửa code).
    - Global Bug Reporter Modal gắn trong `shell.py` dùng chung cho 100% route hiện có và các màn mới về sau.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Danh sách `EVENT_TYPE` (`AI_RUN`, `SERVICE_ERROR`, `UI_CLIENT_ERROR`, `WORKER_ERROR`) và state machine chuẩn của phiếu (`NEW`, `TRIAGED`, `IN_PROGRESS`, `FIXED`, `VERIFIED`, `CLOSED`) cần cố định theo enum DB/CHECK constraint để đảm bảo toàn vẹn thống kê và phân tuyến tự động.

## Quyết định kiến trúc
1. **Tách `RECON_SYS_EVENT_LOG` (Telemetry tự động) khỏi `RECON_SUPPORT_TICKET` (Phiếu chia team)**: giữ log hệ thống bất biến, tránh rác phiếu khi 1 bug lặp lại 100 lần (nhờ `ERROR_FINGERPRINT`), đồng thời cho phép nâng cấp 1 dòng log bất kỳ thành phiếu giao team chỉ bằng 1 click.
2. **Bảo mật dữ liệu đa lớp (`SEC-01`, `SEC-001`)**: Scrub secret trước khi ghi `TRACE_JSON` / `STACKTRACE_MASKED`; chặn cứng End-user xem Tab Nhật ký hệ thống & Stacktrace ở tầng Service (`@require_role`) lẫn UI; chỉ cho tải ảnh qua route anti-IDOR có kiểm tra magic bytes.
3. **Zero-blocking Telemetry & Global Shell Light DOM (`UI-012`)**: Modal báo lỗi toàn cục ở `shell.py` giữ DOM tối giản (không mount nặng khi đóng), ghi log lỗi bọc fail-safe không làm gián đoạn phản hồi người dùng.

## Các bước
### Bước 1 — Schema DB, Migration, Lookup Seed, DTO & Đăng ký Menu `/ops-incidents`
- Làm: Tạo `app/schemas/ops_incident.py`, thêm 4 bảng (`RECON_SYS_EVENT_LOG`, `RECON_SUPPORT_TICKET`, `RECON_SUPPORT_COMMENT`, `RECON_SUPPORT_ATTACHMENT`) vào `app/db/metadata.py`, tạo Alembic migration SQLite/Oracle, seed `OPS_SUPPORT_TEAM` trong `RECON_LOOKUP_CODE`, chạy `uv run poe schema-introspect`, đăng ký menu `ops_incidents` trong `app/ui/menus.py`.
- Test viết trước: `tests/unit/test_ops_incident_schema.py` (compile DDL SQLite/Oracle, roundtrip upgrade/downgrade/upgrade, DTO validation & `schema-introspect`).
- Kiểm tra: `uv run pytest tests/unit/test_ops_incident_schema.py tests/unit/test_schema_inspector.py -q` & `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Engine Telemetry Masking, Repo, Service & Hook toàn hệ thống (`@service`, AI Analyst, UI JS)
- Làm: Tạo `app/engine/ops_telemetry.py` (`mask_sensitive_payload`, `compute_error_fingerprint`), `app/repo/ops_incident_repo.py`, `app/services/ops_incident.py` (RBAC chặt Admin vs End-user, triage Team/Assignee/Root Cause/Fix Guide, gửi `notify_user`, upload/xem ảnh an toàn); tích hợp hook vào `app/services/__init__.py` (`@service`) và `app/services/ai_analyst.py` (`_execute_ask_pipeline`).
- Test viết trước: `tests/unit/test_ops_incident_service.py` (masking secrets, fingerprint dedup, escalation event → ticket, RBAC anti-IDOR End-user không xem được Tab Telemetry/Stacktrace hay phiếu người khác, magic-bytes attachment check).
- Kiểm tra: `uv run pytest tests/unit/test_ops_incident_service.py -q` → xanh.

### Bước 3 — Route Tệp đính kèm & Global Bug Reporter trong App Shell (`shell.py` + `ops_reporter.js`)
- Làm: Thêm endpoint tải ảnh `/download/support-attachment/<int:attachment_id>` và nhận báo lỗi JS client trong `app/routes/`; bổ sung nút **"Báo lỗi"** trên header mọi trang + Global Modal hỗ trợ upload/dán ảnh `Ctrl+V`, tự điền ngữ cảnh URL/viewport/`request_id` gần nhất trong `app/ui/layout/shell.py` & `app/ui/assets/ops_reporter.js`.
- Test viết trước: Unit test shell global modal rendering, attachment anti-IDOR `403`, và bắt client JS error rate-limited.
- Kiểm tra: `uv run pytest tests/unit/test_ops_reporter_shell.py tests/unit/test_ui_hygiene_guards.py -q` → xanh.

### Bước 4 — Giao diện `/ops-incidents` (Tab Chia team kèm Lightbox ảnh + Tab Nhật ký chạy & Stacktrace)
- Làm: Tạo `app/ui/pages/ops_incidents.py` + CSS token trong `app/ui/assets/custom.css` theo chuẩn Fluent Compact Master–Detail (4 trạng thái, Sáng/Tối, Lightbox ảnh chụp, lọc Team/Trạng thái/Nguồn/Mã tham chiếu, form Root Cause & Hướng fix, nút Giao team xử lý từ Event Log).
- Test viết trước: `tests/unit/test_page_ops_incidents.py` (RBAC Admin vs End-user 1 tab vs 2 tab, render đủ 4 trạng thái, triage update).
- Kiểm tra: `uv run pytest tests/unit/test_page_ops_incidents.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 5 — Playwright E2E Full-Action + Scroll 2D (`E2E-001`) & Ponytail Closeout Gate
- Làm: Tạo `tests/e2e/test_ops_incidents_e2e.py` bấm thử 100% nút trên Global Bug Reporter Modal (gắn ngữ cảnh, upload ảnh) và màn `/ops-incidents` (Admin xem cả 2 tab, tra cứu mã `request_id`, chuyển log lỗi thành phiếu, gán Team + Root Cause + Hướng fix, xem ảnh Lightbox; Operator chỉ thấy phiếu mình gửi và bị chặn Tab Log), đo `requestAnimationFrame < 1500ms` + scroll 2D ở `1440×900` & `1366×768`; chạy toàn bộ static gates + `ponytail-review` đạt `Verdict: Ship.`.
- Kiểm tra: toàn bộ test & static gates xanh 100%.

## Chấp nhận khi
- [ ] Mọi màn hình trên hệ thống có nút **Báo lỗi** toàn cục, gửi được mô tả + ảnh (upload hoặc dán `Ctrl+V`) kèm tự động gắn URL, kích thước màn hình và `request_id` lỗi gần nhất.
- [ ] Lỗi từ `@service` (có `mã tham chiếu`) và các lượt chạy AI Analyst (câu hỏi, câu trả lời, thời gian chạy, trace, lỗi) được ghi an toàn (đã che secret) vào `RECON_SYS_EVENT_LOG`.
- [ ] Màn `/ops-incidents` phân quyền đúng: **Admin** xem được toàn bộ **Nhật ký chạy & Lỗi hệ thống**, chuyển log thành phiếu và gán **Team / Assignee / Root Cause / Hướng fix**; **End-user** chỉ xem các phiếu do chính mình gửi.
- [ ] Ảnh đính kèm kiểm tra MIME + magic bytes và áp dụng anti-IDOR khi tải xem.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, unit tests & E2E xanh 100%; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [ ] Thêm `RECON_SYS_EVENT_LOG`, `RECON_SUPPORT_TICKET`, `RECON_SUPPORT_COMMENT`, `RECON_SUPPORT_ATTACHMENT` bằng Alembic migration SQLite + Oracle.
- [ ] Chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`, drift = 0, và cập nhật test Data Model Explorer (`/data-model`).

## Câu hỏi mở
- (Đã chốt cùng người dùng ngày 2026-12-12: mặc định 5 Team cấu hình động qua `OPS_SUPPORT_TEAM`; Tab Nhật ký chạy & Lỗi hệ thống chỉ dành cho Admin, End-user chỉ xem phiếu do chính mình gửi).
