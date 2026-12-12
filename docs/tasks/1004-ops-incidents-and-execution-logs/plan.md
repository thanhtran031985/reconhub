# Kế hoạch — 1004-ops-incidents-and-execution-logs

```text
Applicable lessons:
- DB-002: Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit.
- SEC-001: Khóa sửa/xóa cấu hình hoặc kiểm tra quyền server-side chống thao tác trái phép & truyền expected_row_version khi cập nhật đồng thời.
- UI-015: Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa.
- E2E-001: Khóa chiều cao khung root bằng calc tường minh và kiểm thử cuộn 2D trên từng vùng cuộn nội bộ ở 1440×900 & 1366×768.
- UI-001 / UI-012 / UI-014: Không import chéo giữa các page Dash; giữ DOM nhẹ (Global Modal trong shell không render danh sách nặng khi đóng); không lặp badge/alert thừa.

Pre-implementation checks:
- Mọi migration Alembic chạy đủ roundtrip upgrade -> downgrade -> upgrade trên SQLite và biên dịch hợp lệ cho Oracle (không dùng res.lastrowid).
- Truy vấn IN số lượng lớn dùng chunked_ints; gọi notify_user SAU khi commit xong eng.begin() (DB-002).
- Kiểm tra toàn bộ đường dẫn lưu/tải ảnh đi qua _resolve_confined_storage_path + kiểm tra magic bytes (PNG/JPG/WEBP) + kiểm quyền anti-IDOR.
- Đọc trang tài liệu DMC (Modal, Tabs, Drawer/Badge/Select/Button) và đảm bảo các container trong Global Bug Reporter Modal không dùng ID hậu tố `-body` (CAND-UI-004).
- Mọi shellless route (/login, /forgot-password, /reset-password) có placeholder ID khớp các component toàn cục mới thêm vào shell.py (tránh lỗi test_shell_shellless_placeholders_and_url_keyed_caches).

Planned regression guards:
- tests/unit/test_ops_incident_schema.py (DDL compile SQLite/Oracle + migration roundtrip + schema-introspect).
- tests/unit/test_ops_incident_service.py (masking secrets, fingerprint dedup, RBAC Admin vs End-user, escalation, magic-bytes attachment & anti-IDOR).
- tests/unit/test_page_ops_incidents.py & tests/unit/test_ops_reporter_shell.py (RBAC UI 2 tab vs 1 tab, shellless placeholders, UI hygiene).
- tests/e2e/test_ops_incidents_e2e.py (100% component actions + upload ảnh + Lightbox + Admin triage + E2E-001 2D scroll & rAF < 1500ms).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/services/__init__.py (@service sinh request_id 12 hex khi lỗi nội bộ)
  - app/services/lookup.py (RECON_LOOKUP_TYPE / RECON_LOOKUP_CODE danh mục cấu hình động)
  - app/routes/file_routes.py (download_chat_attachment anti-IDOR)
  - app/services/notification.py (notify_user thông báo realtime)
  - app/ui/pages/ai_analyst.py & ocr_documents.py (Master–Detail Fluent Compact, Trace bước, Lightbox ảnh)
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Sentry / Datadog RUM + Feedback | Gắn event_id tự động; gom lỗi trùng theo fingerprint; nối phản hồi/ảnh trực tiếp vào stacktrace. | Thiếu luồng Q&A AI cho Business Admin; DOM replay nặng. | Dùng REQUEST_ID liên kết + ERROR_FINGERPRINT SHA-256 + OCCURRENCE_COUNT. |
  | LangSmith / OpenAI Platform Logs | Trace đầy đủ câu hỏi -> prompt -> SQL -> kết quả -> latency ms. | Không giải quyết ticket chia team UI ở màn khác. | Đồng bộ AI_RUN từ AI Analyst sang RECON_SYS_EVENT_LOG để tra cứu tập trung. |
  | Linear Asks / Jira Service Management | Widget "Báo lỗi" toàn cục mọi trang, hỗ trợ Ctrl+V ảnh, phân Team/Assignee/Root Cause/Fix Guide. | Tách rời telemetry kỹ thuật nếu không nối mã tham chiếu. | Global Bug Reporter ở App Shell tự gắn page_path, viewport, request_id & danh mục Team qua Lookup Code. |
- Phương án chốt & lý do chọn:
  - Kết hợp `RECON_SYS_EVENT_LOG` (Telemetry tự động read-only có gom nhóm fingerprint) + `RECON_SUPPORT_TICKET`/`COMMENT`/`ATTACHMENT` (Phiếu chia team do User gửi hoặc Admin tạo từ Event Log), tách biệt hoàn toàn khỏi `RECON_ISSUE` (sai lệch đối soát). Phù hợp 100% stack Python/Dash/SQLAlchemy Core chạy SQLite lẫn Oracle.
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần thiết kế tổng quát cho module khác dùng lại:
    - `app/engine/ops_telemetry.py` (`record_system_event`, `mask_sensitive_payload`, `compute_error_fingerprint`, `validate_image_magic_bytes`) để mọi service/worker/route đẩy telemetry an toàn và validate ảnh tái sử dụng.
    - Danh mục `OPS_SUPPORT_TEAM` quản trị qua `RECON_LOOKUP_CODE` (không hardcode Team cố định).
    - Global Bug Reporter Modal gắn tại `shell.py` phục vụ 100% các page hiện có và mới tạo về sau.
  - Điểm buộc phải hardcode (nếu có) & lý do không có cách tối ưu hơn:
    - Enum `EVENT_TYPE` (`AI_RUN`, `SERVICE_ERROR`, `UI_CLIENT_ERROR`, `WORKER_ERROR`), `TICKET_STATUS` (`NEW`, `TRIAGED`, `IN_PROGRESS`, `FIXED`, `VERIFIED`, `CLOSED`) và `PRIORITY` (`P1`..`P4`) gắn với CHECK constraint DB để bảo đảm quy tắc tổng hợp và phân tuyến.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: dùng lại `pk_id_column`, `chunked_ints`, `_resolve_confined_storage_path`, `notify_user`, `write_audit_log`, `empty_state`, `error_state`, `app.services.lookup`.
- Scale & tải thực tế: 0 N+1 query (gom đếm attachment/comment hoặc JOIN gọn trong repo); `record_system_event` fail-safe; gom lỗi trùng theo `ERROR_FINGERPRINT`; `OCCURRENCE_COUNT` cập nhật nguyên tử.
- Security & RBAC: Kiểm quyền ở `app/services/ops_incident.py` (`require_role` ADMIN cho Tab Telemetry/Stacktrace/Triage; End-user chỉ xem/bình luận phiếu của chính mình); scrub secrets (`password`, `token`, `secret`, `fernet`, `dsn`, `authorization`) trước khi ghi log; kiểm magic bytes PNG/JPG/WEBP và `Cache-Control: no-store` trên ảnh tải về.
```

## Lộ trình triển khai chi tiết

### Bước 1 — Schema DB, Migration, Lookup Seed, DTO & Đăng ký Menu `/ops-incidents`
- Files tạo/sửa:
  - `app/db/metadata.py`: thêm `recon_sys_event_log`, `recon_support_ticket`, `recon_support_comment`, `recon_support_attachment`.
  - `migrations/versions/0044_ops_incidents.py`: migration SQLite + Oracle tạo 4 bảng + seed `OPS_SUPPORT_TEAM` trong `RECON_LOOKUP_TYPE` / `RECON_LOOKUP_CODE`.
  - `app/services/lookup.py`: đồng bộ seed `OPS_SUPPORT_TEAM` idempotent trong `seed_default_lookups`.
  - `app/schemas/ops_incident.py`: DTO tạo báo lỗi, triage, bình luận, lọc nhật ký/phiếu.
  - `app/schemas/errors.py`: thêm các mã lỗi nghiệp vụ (`INCIDENT_NOT_FOUND`, `INCIDENT_INVALID_STATE`, `ATTACHMENT_TOO_LARGE`).
  - `app/ui/menus.py`: đăng ký menu `ops_incidents` (`/ops-incidents`, nhóm `QUAN_TRI`, cho phép cả Admin và các vai trò xem phiếu của mình; tab nhật ký/chia team chặn trong service/UI cho ADMIN).
  - Chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`.
- Test viết trước: `tests/unit/test_ops_incident_schema.py` + cập nhật test Data Model Explorer (`test_schema_inspector.py`).
- Kiểm tra: `uv run pytest tests/unit/test_ops_incident_schema.py tests/unit/test_schema_inspector.py tests/unit/test_page_data_model.py -q` & `uv run poe schema-introspect --check`.

### Bước 2 — Engine Telemetry Masking, Repo, Service & Hook toàn hệ thống
- Files tạo/sửa:
  - `app/engine/ops_telemetry.py`: `mask_sensitive_payload`, `compute_error_fingerprint`, `validate_image_magic_bytes`.
  - `app/repo/ops_incident_repo.py`: CRUD + filter cho Event Log (upsert theo fingerprint) & Support Ticket / Comment / Attachment (0 N+1, dùng `chunked_ints`).
  - `app/services/ops_incident.py`: `record_system_event`, `list_system_events` (ADMIN only), `get_system_event_detail` (ADMIN only), `create_support_ticket`, `list_support_tickets` (ADMIN xem hết, user thường chỉ xem phiếu mình), `get_support_ticket_detail`, `escalate_event_to_ticket` (ADMIN only), `triage_support_ticket` (ADMIN only + `ROW_VERSION` + `notify_user` SAU commit), `add_ticket_comment`, `get_support_attachment_for_download`.
  - Hook nhẹ vào `app/services/__init__.py` (`@service` tự ghi `SERVICE_ERROR` kèm `request_id` khi gặp `Exception`) và `app/services/ai_analyst.py` (`_execute_ask_pipeline` đồng bộ `AI_RUN` sang `RECON_SYS_EVENT_LOG`).
- Test viết trước: `tests/unit/test_ops_incident_service.py` (masking, fingerprint dedup, AI_RUN hook, RBAC ADMIN vs Operator, escalate event -> ticket, upload magic-bytes & anti-IDOR).
- Kiểm tra: `uv run pytest tests/unit/test_ops_incident_service.py tests/unit/test_ai_analyst_service.py -q`.

### Bước 3 — Route Tệp đính kèm & Global Bug Reporter trong App Shell (`shell.py` + `ops_reporter.js`)
- Files tạo/sửa:
  - `app/routes/file_routes.py`: route `GET /download/support-attachment/<int:attachment_id>` (anti-IDOR, confined, `Cache-Control: no-store`, hỗ trợ `?inline=1` cho Lightbox `<img>` kèm `X-Content-Type-Options: nosniff`).
  - `app/routes/ops_routes.py` (hoặc blueprint `file_routes.py` / `app/ui/app.py`): endpoint `POST /api/ops-client-error` có `@login_required`/session check nhẹ & rate-limit để JS `window.onerror` / `unhandledrejection` báo lỗi client + trả `request_id`.
  - `app/ui/layout/shell.py`: nút **"Báo lỗi"** trên topbar mọi trang (`#global-btn-open-bug-report`), `dcc.Store(id="global-bug-context-store")`, Global Bug Report `dmc.Modal` (`#global-bug-modal`, tránh hậu tố `-body`), hỗ trợ `dcc.Upload` nhiều ảnh + hiển thị badge `request_id` lỗi gần nhất + cập nhật shellless placeholders cho 3 route `/login`, `/forgot-password`, `/reset-password`.
  - `app/ui/assets/ops_reporter.js`: lắng nghe `window.onerror` / `unhandledrejection` (debounce + rate limit) và sự kiện `paste` (`Ctrl+V` dán ảnh từ clipboard vào danh sách upload khi Modal đang mở).
- Test viết trước: `tests/unit/test_ops_reporter_shell.py` & `tests/unit/test_ui_hygiene_guards.py`.
- Kiểm tra: `uv run pytest tests/unit/test_ops_reporter_shell.py tests/unit/test_ui_hygiene_guards.py -q`.

### Bước 4 — Giao diện `/ops-incidents` (Tab Chia team kèm Lightbox ảnh + Tab Nhật ký chạy & Stacktrace)
- Files tạo/sửa:
  - `app/ui/pages/ops_incidents.py`: bố cục Master–Detail Fluent Compact:
    - ADMIN thấy 2 Tab: **Phiếu báo lỗi & Chia team** và **Nhật ký chạy & Lỗi hệ thống**; End-user chỉ thấy Tab **Phiếu báo lỗi của tôi** (không render tab nhật ký/stacktrace).
    - Tab 1: Lọc Team / Trạng thái / Nguồn / Tìm mã phiếu hoặc mã lỗi; Master danh sách phiếu; Detail xem mô tả, ảnh thumbnail bấm phóng to Lightbox (`dmc.Modal` chỉ mở khi click ảnh), ngữ cảnh kỹ thuật (`PAGE_PATH`, `BROWSER_INFO`, `REQUEST_ID`), form phân Team / Assignee / Priority / Status / `ROOT_CAUSE` / `FIX_GUIDE`, bình luận trao đổi.
    - Tab 2 (ADMIN): Lọc theo loại (`AI_RUN`, `SERVICE_ERROR`, `UI_CLIENT_ERROR`), tìm nhanh theo `REQUEST_ID` (vd `d8b303ada8ef`) hoặc user; Detail xem Câu hỏi · Câu trả lời · Thời gian chạy · Trace từng bước · Stacktrace đã che secret + nút **"Giao team xử lý"**.
  - `app/ui/assets/custom.css`: style dùng design token `tokens.css` (Light/Dark 100%).
  - `app/engine/kb_seed_catalog.py`: bổ sung `SCREEN_BLUEPRINT` cho `/ops-incidents` nếu playbook seed quản lý screen list.
- Test viết trước: `tests/unit/test_page_ops_incidents.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_ops_incidents.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q`.

### Bước 5 — Playwright E2E Full-Action + Scroll 2D (`E2E-001`) & Ponytail Closeout Gate
- Files tạo/sửa:
  - `tests/e2e/test_ops_incidents_e2e.py`: kiểm thử 100% component action trên Global Bug Reporter Modal (upload ảnh thật PNG bytes, gửi phiếu ở `/ai-analyst` hoặc `/dashboard` kiểm chứng tự gắn URL) và màn `/ops-incidents` (Admin xem 2 tab, tìm `request_id`, chuyển event log -> phiếu, gán Team + Assignee + Root Cause + Hướng fix, mở Lightbox xem ảnh, Operator chỉ thấy phiếu mình gửi và không thấy Tab Nhật ký), đo rAF `< 1500ms` & kiểm tra scroll 2D ở `1440×900` Light/Dark & `1366×768`.
- Kiểm tra cuối (đóng task `dong-task`):
  - `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run poe test`, `pytest tests/e2e/test_ops_incidents_e2e.py`, và `ponytail-review` đạt `Verdict: Ship.`.
