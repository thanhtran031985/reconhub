# 130-ocr-auto-ingest-hub — Kênh nạp chứng từ tự động đa nguồn (Watch Folder Server · Web API · Web UI Queue) → OCR tự động → Duyệt thủ công & Outbound Webhook

- Mã: `TASK_130_OCR_AUTO_INGEST_HUB`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-09 - Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ - Phụ thuộc: 123, 125, 126, 128, 129 - Nhánh git: `feat/130-ocr-auto-ingest-hub` Xây dựng tầng **nạp chứng từ tự động đa kênh** tái sử dụng hoàn toàn động cơ OCR Document Studio (Task 128–129) và Universal Outbound Webhook Bus + Visual JSON Payload Mapper (Task 125–126), giúp người dùng và hệ thống ngoài đẩy tệp chứng từ (Hóa đơn, PO, SO, Phiếu kho, chứng từ tùy chỉnh) qua *

# 130-ocr-auto-ingest-hub — Kênh nạp chứng từ tự động đa nguồn (Watch Folder Server · Web API · Web UI Queue) → OCR tự động → Duyệt thủ công & Outbound Webhook

- Ngày tạo: 2026-12-09
- Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ
- Phụ thuộc: 123, 125, 126, 128, 129
- Nhánh git: `feat/130-ocr-auto-ingest-hub`

## Mục tiêu
Xây dựng tầng **nạp chứng từ tự động đa kênh** tái sử dụng hoàn toàn động cơ OCR Document Studio (Task 128–129) và Universal Outbound Webhook Bus + Visual JSON Payload Mapper (Task 125–126), giúp người dùng và hệ thống ngoài đẩy tệp chứng từ (Hóa đơn, PO, SO, Phiếu kho, chứng từ tùy chỉnh) qua **3 kênh thống nhất**:
1. **Thư mục theo dõi trên máy chủ (`WATCH_FOLDER`)**: hoạt động đồng nhất trên cả **Windows và Linux** (`pathlib.Path`), khóa an toàn bên trong thư mục gốc cấu hình `RECON_OCR_WATCH_ROOT`; worker định kỳ quét file mới đã ghi xong, chống trùng bằng `FILE_SHA256`, đưa vào OCR tự động và chuyển file nguồn sang thư mục con `processed/` hoặc `failed/` (không tự xóa vĩnh viễn theo Spec 04).
2. **Web API nhận tệp (`POST /api/v1/ocr/ingest/<channel_code>`)**: xác thực Bearer Token / API Key (mã hóa Fernet), nhận `multipart/form-data` hoặc JSON base64 (có `external_ref_id` chống gửi trùng), trả ngay `202 Accepted` để worker xử lý OCR nền + cổng tra cứu trạng thái `GET /api/v1/ocr/docs/<doc_id>`.
3. **Upload nhanh chạy nền trên Web UI (`/ocr-documents`)**: hỗ trợ đẩy lô nhiều tệp vào hàng đợi Worker nền (không bắt người dùng đợi trên trình duyệt) cùng bộ lọc theo kênh nguồn (`UI` / `WATCH_FOLDER` / `HTTP_API`).

Mọi chứng từ sau khi OCR xong đều được lưu thành **bản nháp chứng từ nội bộ** (`RECON_OCR_DOC` + `RECON_OCR_LINE`, trạng thái `AUTO_OK` / `NEEDS_REVIEW`). **Người dùng luôn kiểm tra Side-by-Side và duyệt thủ công (`APPROVED`)**; ngay khi bấm **Duyệt**, hệ thống tự động phát sự kiện **`OCR_DOC_APPROVED`** vào **Outbound Webhook Outbox** trong cùng transaction để bắn JSON (đã ánh xạ qua Visual JSON Payload Mapper của Task 126) sang ERP / phần mềm kế toán đích.

## Phạm vi
1. **Schema DB & Alembic Migration (SQLite batch mode & Oracle) + Data Model Explorer**:
   - Tạo bảng `RECON_OCR_INGEST_CHANNEL`:
     - `ID`, `CODE` (unique), `NAME`, `DESCRIPTION`, `CHANNEL_TYPE` (`WATCH_FOLDER` | `HTTP_API`), `DOC_TYPE_CODE` (`AUTO` hoặc mã trong `RECON_OCR_DOC_TYPE`), `PROVIDER_ID` (FK nullable → `RECON_OCR_PROVIDER.ID`, `NULL` = Offline-First), `WATCH_SUBPATH` (đường dẫn tương đối bên trong `RECON_OCR_WATCH_ROOT`, dùng `/` chuẩn hóa bởi `pathlib`), `POLL_INTERVAL_SEC`, `ALLOWED_EXTS_JSON` (tùy chọn lọc đuôi file; mặc định toàn bộ `ALLOWED_OCR_EXTENSIONS`), `API_KEY_HASH` / `API_KEY_ENC` (Fernet/Argon2 cho kênh `HTTP_API`, không lộ plaintext), `MAX_FILE_MB`, `DEDUP_MODE` (`SHA256` | `EXTERNAL_REF` | `NONE`), `LAST_SCAN_AT`, `LAST_SCAN_STATUS`, `LAST_ERROR`, `IS_ACTIVE`, `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
   - Mở rộng nhẹ `RECON_OCR_BATCH`: thêm `CHANNEL_ID` (FK nullable → `RECON_OCR_INGEST_CHANNEL.ID`), `SOURCE_CHANNEL` (`WEB_UI` | `WATCH_FOLDER` | `HTTP_API`, mặc định `'WEB_UI'`).
   - Mở rộng nhẹ `RECON_OCR_DOC`: thêm `EXTERNAL_REF_ID` (nullable, index theo `(CHANNEL_ID, EXTERNAL_REF_ID)` hoặc `(FILE_SHA256)` phục vụ chống nạp trùng an toàn), `SOURCE_ORIGINAL_PATH` (lưu đường dẫn file đã chuyển sang `processed/` hoặc `failed/` cho kênh folder).
   - Cập nhật `app/services/schema_inspector.py`, chạy `uv run poe schema-introspect` để tái sinh `docs/data-model/schema-manifest.json` và `schema-history.json`, cập nhật kiểm thử Data Model (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).
   - Khai báo biến `RECON_OCR_WATCH_ROOT` trong `.env.example` và `app/core/config.py` (mặc định `<storage_dir>/ocr_inbox`, chạy được trên cả Windows và Linux).
2. **Engine quét thư mục đa nền tảng (`app/engine/ocr_watch_folder.py`)**:
   - Hàm thuần dùng `pathlib.Path` 100% (không hardcode `/` hay `\`), chạy đồng nhất trên Windows và Linux:
     - `resolve_confined_watch_dir(watch_root, subpath)`: kiểm tra canonical path (`resolve()` + `is_relative_to()`), chặn tuyệt đối `..`, symlink thoát ra ngoài `watch_root`, hoặc đường dẫn tuyệt đối ngoài vùng cho phép.
     - `scan_ready_files(watch_dir, allowed_exts, stability_sec)`: bỏ qua subfolder `processed/` và `failed/`, bỏ qua tệp tạm (`.tmp`, `.part`, `~$*`, ẩn bắt đầu bằng `.`), chỉ nhận tệp có `mtime` cách hiện tại ≥ `stability_sec` (mặc định 2–3s) để tránh đọc tệp đang copy dở.
     - `move_file_to_archive(src_path, watch_dir, outcome)`: chuyển an toàn (kèm hậu tố timestamp nếu trùng tên) sang `<watch_dir>/processed/YYYY-MM-DD/` hoặc `<watch_dir>/failed/YYYY-MM-DD/` — **tuyệt đối không xóa vĩnh viễn tệp gốc** (tuân thủ Spec 04).
3. **Web API Ingest chứng từ (`app/routes/ocr_ingest_routes.py`)**:
   - Đăng ký Blueprint Flask `ocr_ingest_bp`:
     - `POST /api/v1/ocr/ingest/<string:channel_code>`:
       - Xác thực `Authorization: Bearer <token>` hoặc `X-API-Key: <token>` so sánh hằng thời gian (`hmac.compare_digest`) với khóa của kênh `HTTP_API` đang kích hoạt.
       - Hỗ trợ 2 định dạng payload:
         - `multipart/form-data`: trường `files` (1 hoặc nhiều tệp) + tùy chọn `doc_type_code`, `external_ref_id`.
         - `application/json`: `{"filename": "...", "content_base64": "...", "doc_type_code": "AUTO", "external_ref_id": "..."}` (hoặc mảng `files`).
       - Kiểm tra kích thước tối đa (`MAX_FILE_MB`, chống tràn RAM khi stream), kiểm tra đuôi file hợp lệ (`validate_file_extension`), chống trùng theo `DEDUP_MODE` (`SHA256` hoặc `EXTERNAL_REF`, trả `200`/`409` rõ ràng kèm `existing_doc_id` không tạo bản ghi trùng).
       - Lưu tệp vào `storage/ocr/` và tạo `RECON_OCR_BATCH` + `RECON_OCR_DOC (PENDING)` với `process_immediately=False`, trả ngay HTTP `202 Accepted` + `Cache-Control: no-store`.
     - `GET /api/v1/ocr/ingest/<string:channel_code>/docs/<int:doc_id>`:
       - Cùng cơ chế xác thực API Key của kênh, trả trạng thái xử lý (`PENDING` / `AUTO_OK` / `NEEDS_REVIEW` / `APPROVED` / `REJECTED` / `FAILED`), `header`, `lines`, `validation` (chỉ cho xem doc thuộc đúng kênh đó — chống IDOR.).
4. **Service Layer, Worker tự động & Phát sự kiện Outbound Webhook khi Duyệt (`app/services/ocr_ingest.py`, `app/services/ocr_studio.py`, `app/engine/webhook_events.py`, `worker/runner.py`)**:
   - CRUD kênh nạp `RECON_OCR_INGEST_CHANNEL` (RBAC `ADMIN` + menu `ocr_documents`, `ROW_VERSION` chống `STALE_DATA`, xoay khóa API Key `rotate_channel_api_key` chỉ hiện 1 lần, ghi `RECON_AUDIT_LOG` cho mọi tạo/sửa/xóa/xoay khóa).
   - `poll_due_watch_folders(worker_id, engine=...)` và `trigger_watch_folder_scan(ctx, channel_id)`: nối vào `worker/runner.py` (`run_integration_cycle`) chạy ngay trước `process_pending_ocr_docs` để file mới vừa vào là được OCR liền mạch.
   - **Tích hợp Outbound Webhook khi duyệt thủ công**:
     - Đăng ký thêm 2 Domain Events vào `app/engine/webhook_events.py`:
       - `OCR_DOC_APPROVED` — *"Chứng từ OCR đã được duyệt"* (bắn tự động trong cùng transaction của `update_ocr_doc_review` khi chuyển trạng thái sang `APPROVED`, đính kèm đầy đủ `doc_id`, `batch_id`, `doc_type_code`, `source_channel`, `channel_code`, `external_ref_id`, `file_name`, `download_url`, `approved_by`, `approved_at`, `confidence_score`, `header`, `lines`, `review_note`).
       - `OCR_DOC_READY` (tùy chọn đăng ký) — *"Chứng từ OCR quét xong chờ duyệt"* (bắn khi worker hoàn tất OCR 1 chứng từ từ kênh tự động để báo nhân sự vào kiểm tra & duyệt).
     - Bổ sung sample payload đầy đủ cho `OCR_DOC_APPROVED` và `OCR_DOC_READY` để **Visual JSON Payload Mapper** ở `/integrations` cho phép kéo thả trực tiếp các trường `data.header.*`, `data.lines`, `data.download_url`, `data.external_ref_id` sang cấu trúc JSON của ERP đích mà không phải sửa code.
     - Đảm bảo **duyệt thủ công 100%**: không có cơ chế tự động chuyển trạng thái `APPROVED` từ worker hay API.
5. **Giao diện quản lý Kênh nạp & Hộp thư chờ duyệt trên `/ocr-documents`**:
   - Mở rộng `/ocr-documents` thêm **Tab 4 — Kênh nạp tự động (Folder & API)** (Master–Detail Fluent Compact, 100% token Sáng/Tối):
     - CRUD kênh `WATCH_FOLDER` (chọn đường dẫn con trong `RECON_OCR_WATCH_ROOT`, chọn Loại chứng từ, Provider, chu kỳ quét, chế độ chống trùng) và kênh `HTTP_API` (tạo/xoay khóa API Key hiện 1 lần trong Modal an toàn, hiển thị mẫu URL `POST /api/v1/ocr/ingest/<code_kenh>` và ví dụ cURL).
     - Nút **Quét thư mục ngay** (`ocr-btn-scan-channel-now`) có thanh tiến trình tức thì `ocr-processing-bar` (`UI-013`).
   - Nâng cấp **Tab 1 — Quét & Duyệt chứng từ**:
     - Thêm Switch **Chạy nền qua Worker** khi upload lô nhiều tệp trên UI.
     - Thêm bộ lọc **Kênh nguồn** (`Tất cả` / `Web UI` / `Watch Folder` / `Web API`) và cột **Kênh nguồn** trên lưới Tabulator `ocr-doc-list-grid`.
     - Hiển thị rõ trạng thái đã phát sự kiện Outbound Webhook sau khi bấm **Duyệt** (kèm liên kết nhanh sang `/integrations` tab Outbound Webhooks nếu muốn xem hàng đợi gửi).

## Ngoài phạm vi
- **Không tự động duyệt (`AUTO_APPROVE`)**: 100% chứng từ phải qua người dùng kiểm tra và bấm **Duyệt** thủ công trên màn hình.
- Không đọc email (IMAP/SMTP/Graph) hoặc giao thức SFTP/FTP trong task này (có thể mở rộng thêm `CHANNEL_TYPE` mới ở task sau mà không phá vỡ bảng `RECON_OCR_INGEST_CHANNEL`).
- Không tự xóa vĩnh viễn file gốc trong thư mục theo dõi (chỉ di chuyển sang `processed/` hoặc `failed/`).
- Không ghi dữ liệu trực tiếp vào Oracle UAT/PROD nghiệp vụ.

## Thiết kế
- Phong cách chuẩn Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`), 100% design token (Sáng & Tối, xanh `test_dark_mode73.py`).
- Kế thừa `/ocr-documents` (Tabulator + `00_tabulator_shared.js` theo `UI-009`, cuộn độc lập theo `UI-010`, DB persist qua F5 theo `UI-011`, kiểm kê E2E 100% action + `rAF < 1500 ms` theo `UI-012`, thanh tiến trình tức thì theo `UI-013`, nhãn sạch theo `UI-007`, switch cùng hàng bọc `.rh-inline-switch-cell` theo `UI-008`).

## Spec liên quan
- `docs/specs/04_storage_temp_audit.md` (chính sách dữ liệu tạm không tự xóa & audit log)
- `docs/specs/05_services_pages.md` (quy ước `ServiceResult`, RBAC, menu)
- `docs/specs/08_oracle_metadata.md` (tương thích Alembic SQLite batch mode & Oracle)
- `docs/tasks/125-universal-webhook-bus/task.md` & `docs/tasks/126-visual-webhook-payload-mapper/task.md` (Outbound Webhook Bus & Visual JSON Payload Mapper)
- `docs/tasks/128-ocr-document-studio/task.md` & `docs/tasks/129-ollama-local-llm-provider/task.md` (OCR Document Studio & Ollama Local Runtime)

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/routes/webhook_routes.py` & `app/services/webhook_inbound.py`: mẫu Flask Blueprint nhận HTTP ngoài, xác thực khóa bí mật, giới hạn kích thước stream chống tràn RAM, chống gửi trùng.
  - `app/engine/webhook_events.py` & `app/services/webhook_outbound.py`: Universal Outbound Webhook Bus (`emit_domain_event` / Transactional Outbox) và Visual JSON Payload Mapper kéo thả Field → JSON.
  - `app/services/ocr_studio.py` & `worker/runner.py`: `create_ocr_upload_batch(..., process_immediately=False)`, `process_pending_ocr_docs`, `update_ocr_doc_review`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Paperless-ngx (Consume Folder)** | Tự vận hành on-premise miễn phí, tích hợp cực dễ với máy scan/script chỉ cần thả file vào thư mục cục bộ trên máy chủ, giữ toàn vẹn quyền riêng tư dữ liệu | OCR & trích xuất chỉ dừng ở mức lưu trữ/gắn tag cơ bản, thiếu schema hóa đơn/PO/line-items động và không có workflow duyệt thủ công bắn Outbound Webhook sang ERP | **Chọn mẫu Consume Folder an toàn**: khóa đường dẫn trong `RECON_OCR_WATCH_ROOT` (`pathlib` Windows/Linux), kiểm tra ổn định kích thước file, chống trùng SHA-256, di chuyển sang `processed/` / `failed/` thay vì xóa |
| **Rossum ELIS (Document Ingestion API + HITL UI + Approval Webhook)** | Luồng chuẩn vàng cho kế toán/AP: nạp đa kênh (API/UI) → OCR cấu trúc sâu Header + Line Items → UI duyệt Side-by-Side thủ công → bắn Webhook khi chứng từ được duyệt sang ERP | SaaS trả phí theo từng trang chứng từ, dữ liệu tài chính nhạy cảm phải đẩy ra Cloud ngoài | **Chọn luồng nghiệp vụ chuẩn HITL**: tách rõ `Ingest (202 Accepted) → Async OCR → Manual Approval UI → Transactional Outbound Webhook (OCR_DOC_APPROVED)` ngay trên hạ tầng nội bộ ReconHub |
| **AWS Textract + EventBridge + Step Functions** | Khả năng mở rộng sự kiện lớn, tách lỏng giữa bước nhận file, OCR bất đồng bộ và phân phối sự kiện | Chi phí vận hành/hạ tầng phức tạp trên Cloud, không có sẵn giao diện duyệt thủ công hay trình kéo thả mapping JSON | **Chọn tư duy hướng sự kiện tinh gọn**: tái sử dụng trực tiếp hàng đợi SQLite/Oracle `worker/runner.py` + `RECON_WEBHOOK_OUTBOX` + Visual JSON Payload Mapper đã có sẵn trong ReconHub |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/engine/ocr_watch_folder.py`: bộ quét thư mục bị khóa gốc (`pathlib` Windows/Linux + kiểm tra ổn định tệp + di chuyển sang `processed/`/`failed/`) thiết kế hàm thuần để mọi tính năng tương lai cần watch folder (ví dụ tự động nạp Excel đối soát hoặc Dataset từ thư mục server) tái sử dụng trực tiếp.
    - Đăng ký `OCR_DOC_APPROVED` / `OCR_DOC_READY` trên chuẩn `app/engine/webhook_events.py` giúp tận dụng 100% hệ thống Outbound Webhook, Visual Payload Mapper, HMAC signing, Retry/Dead-Letter và Audit Log sẵn có.
  - **Chống hardcode**:
    - Thư mục gốc theo dõi cấu hình qua `RECON_OCR_WATCH_ROOT`, thư mục con/loại chứng từ/Provider/chu kỳ quét/đuôi file/chế độ chống trùng cấu hình động trong `RECON_OCR_INGEST_CHANNEL`.
    - Cấu trúc JSON đẩy sang ERP khi duyệt không hardcode bất kỳ format ERP cố định nào — người dùng tự kéo thả trên Visual JSON Payload Mapper của Outbound Webhook.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Tên 2 thư mục con quy ước `processed` và `failed` bên trong thư mục watch (để tránh người dùng cấu hình vòng lặp vô tận quét lại chính thư mục đích) và đường dẫn chuẩn REST `/api/v1/ocr/ingest/<channel_code>`.

## Quyết định kiến trúc
1. **Duyệt thủ công 100% (Human-in-the-Loop)**: mọi chứng từ từ Watch Folder, Web API hay Web UI đều dừng ở bản nháp (`AUTO_OK` / `NEEDS_REVIEW`) trong `RECON_OCR_DOC`; chỉ khi người dùng bấm **Duyệt (`APPROVED`)** trên `/ocr-documents` mới phát sự kiện `OCR_DOC_APPROVED` vào Outbound Webhook Outbox trong cùng transaction.
2. **Watch Folder đa nền tảng Windows & Linux an toàn**: 100% dùng `pathlib.Path`, khóa chặt bên trong `RECON_OCR_WATCH_ROOT` (`resolve()` + `is_relative_to()`), kiểm tra độ ổn định tệp trước khi đọc, chống nạp trùng bằng `FILE_SHA256`, và chỉ di chuyển sang `processed/` hoặc `failed/` (không tự xóa vĩnh viễn theo Spec 04).
3. **Web API bất đồng bộ chuẩn `202 Accepted` + chống IDOR**: theo đúng mẫu `webhook_routes.py`, xác thực API Key hằng thời gian, giới hạn dung lượng stream, hỗ trợ `multipart/form-data` & JSON base64 + `external_ref_id` idempotency, và endpoint `GET` tra cứu chỉ trả chứng từ thuộc đúng kênh đó.
4. **Tái sử dụng 100% Outbound Webhook Bus & Visual JSON Payload Mapper**: không xây hệ thống đẩy ERP riêng; sự kiện `OCR_DOC_APPROVED` mang đầy đủ `header`, `lines`, `download_url`, `external_ref_id` để ánh xạ sang bất kỳ ERP/hệ thống kế toán nào.

## Các bước
### Bước 1 — Schema DB, Migration, Config `RECON_OCR_WATCH_ROOT` & Data Model Explorer
- Làm:
  - Thêm bảng `RECON_OCR_INGEST_CHANNEL` và cột mở rộng (`CHANNEL_ID`, `SOURCE_CHANNEL` trên `RECON_OCR_BATCH`; `EXTERNAL_REF_ID`, `SOURCE_ORIGINAL_PATH` trên `RECON_OCR_DOC`) trong `app/db/metadata.py` + Alembic migration (SQLite batch mode & Oracle).
  - Bổ sung mã lỗi `OCR_CHANNEL_*` vào `app/schemas/errors.py`, Pydantic DTOs vào `app/schemas/ocr.py`, biến `RECON_OCR_WATCH_ROOT` vào `app/core/config.py` & `.env.example`.
  - Cập nhật `TABLE_DESCRIPTIONS` trong `app/services/schema_inspector.py`, chạy `uv run poe schema-introspect` cập nhật `docs/data-model/` và đồng bộ test đếm bảng Data Model.
- Test viết trước: unit test migration SQLite/Oracle compatibility, Pydantic DTOs, `schema-introspect --check`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run poe db-migrate`, `uv run poe schema-introspect --check`, `uv run pytest tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -q`.

### Bước 2 — Engine Watch Folder đa nền tảng (`app/engine/ocr_watch_folder.py`) & Đăng ký Sự kiện Outbound Webhook (`OCR_DOC_APPROVED`, `OCR_DOC_READY`)
- Làm:
  - Xây dựng `app/engine/ocr_watch_folder.py` (`resolve_confined_watch_dir` chặn path traversal/symlink, `scan_ready_files` kiểm tra ổn định tệp & bỏ qua `processed`/`failed`/tệp tạm, `move_file_to_archive`).
  - Đăng ký sự kiện `OCR_DOC_APPROVED` và `OCR_DOC_READY` kèm sample payload giàu ngữ cảnh (đầy đủ `header`, `lines`, `download_url`, `source_channel`, `external_ref_id`) trong `app/engine/webhook_events.py` (kiểm chứng tương thích Visual JSON Payload Mapper).
- Test viết trước: `tests/unit/test_ocr_watch_folder.py` (path traversal, symlink escape, file đang ghi dở, lọc đuôi, di chuyển sang `processed`/`failed` không trùng tên) + mở rộng test `webhook_events`.
- Kiểm tra: `uv run pytest tests/unit/test_ocr_watch_folder.py tests/unit/test_webhook_events.py -q`.

### Bước 3 — Service Ingest, Worker Polling, Hook Duyệt → Outbound Webhook & Web API Flask Blueprint
- Làm:
  - Xây dựng `app/repo/ocr.py` (CRUD `RECON_OCR_INGEST_CHANNEL`, lookup dedup `FILE_SHA256` / `EXTERNAL_REF_ID`, lọc `list_docs` theo `source_channel` & `channel_id`) và `app/services/ocr_ingest.py` (`create/update/delete/rotate_key` RBAC ADMIN + `RECON_AUDIT_LOG`, `ingest_files_from_channel` chống trùng, `poll_due_watch_folders`, `trigger_watch_folder_scan`).
  - Nối `poll_due_watch_folders` vào `worker/runner.py` (chạy trước `process_pending_ocr_docs`).
  - Trong `app/services/ocr_studio.py`: khi `update_ocr_doc_review` chuyển trạng thái sang `APPROVED` (thủ công), ghi sự kiện `OCR_DOC_APPROVED` vào `RECON_WEBHOOK_OUTBOX` trong cùng transaction (và `OCR_DOC_READY` khi worker hoàn tất OCR từ kênh tự động).
  - Xây dựng Flask Blueprint `app/routes/ocr_ingest_routes.py` (`POST /api/v1/ocr/ingest/<channel_code>`, `GET /api/v1/ocr/ingest/<channel_code>/docs/<doc_id>`) và đăng ký vào `app/ui/app.py`.
- Test viết trước: `tests/unit/test_ocr_ingest_service.py` & `tests/unit/test_ocr_ingest_routes.py` (CRUD + RBAC + Audit, watch folder end-to-end → worker OCR → duyệt thủ công → kiểm chứng Outbox nhận đúng sự kiện `OCR_DOC_APPROVED` với đủ Header & Lines, Web API multipart & JSON base64, sai API key → 401, quá dung lượng → 413, chống trùng SHA-256 & `external_ref_id`, chống IDOR khi GET doc của kênh khác).
- Kiểm tra: `uv run pytest tests/unit/test_ocr_ingest_service.py tests/unit/test_ocr_ingest_routes.py tests/unit/test_ocr_service.py -q`.

### Bước 4 — Giao diện Tab 4 Quản lý Kênh nạp & Nâng cấp Tab 1 (`/ocr-documents`)
- Làm:
  - Tab 4 (`app/ui/pages/ocr_documents.py`): quản lý `RECON_OCR_INGEST_CHANNEL` (tạo/sửa/xóa kênh `WATCH_FOLDER` & `HTTP_API`, xoay khóa API Key hiện 1 lần trong Modal, nút **Quét thư mục ngay** gắn `ocr-processing-bar` theo `UI-013`, hiển thị mẫu cURL/endpoint cho kênh API, hiển thị trạng thái quét gần nhất).
  - Tab 1: thêm Switch **Chạy nền qua Worker** khi upload trên UI, bộ lọc & cột **Kênh nguồn** (`WEB_UI` / `WATCH_FOLDER` / `HTTP_API`) trên Tabulator, hiển thị thông báo rõ khi bấm **Duyệt** đã đẩy sự kiện `OCR_DOC_APPROVED` sang hàng đợi Outbound Webhook.
  - Cập nhật `app/ui/assets/ocr_documents.js` & `app/ui/assets/custom.css` (100% design token, 0 `.innerHTML`).
- Test viết trước: mở rộng `tests/unit/test_page_ocr_documents.py` & `tests/unit/test_dark_mode73.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_ocr_documents.py tests/unit/test_dark_mode73.py -q`.

### Bước 5 — Full-Action Playwright E2E & Chốt chất lượng (`ponytail-review`)
- Làm:
  - Mở rộng `tests/e2e/test_ocr_documents_e2e.py` bấm thử nghiệm **100% component có action** ở cả Tab 4 mới & Tab 1 nâng cấp: tạo kênh `WATCH_FOLDER` → thả file mẫu vào thư mục tạm → bấm **Quét thư mục ngay** → kiểm chứng chứng từ hiện ở Tab 1 với nguồn `Watch Folder` → mở Side-by-Side bấm **Duyệt** → kiểm chứng bản ghi `OCR_DOC_APPROVED` xuất hiện trong Outbound Webhook Outbox; tạo kênh `HTTP_API` → xoay khóa → gọi `POST /api/v1/ocr/ingest/<code_kenh>` thật → xác minh persist qua F5; chạy 1440×900 & 1366×768 Light/Dark, `rAF < 1500 ms`, 0 lỗi console/page/HTTP ≥ 400.
  - Mở `/data-model` (chạy `tests/e2e/test_data_model_e2e.py`) xác nhận bảng mới `RECON_OCR_INGEST_CHANNEL` hiển thị đúng phân hệ.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ suite OCR + Webhook + Data Model + E2E, và `ponytail-review: Verdict: Ship.`.

## Chấp nhận khi
- [ ] Hỗ trợ đủ 3 kênh nạp chứng từ (**Watch Folder trên máy chủ Windows/Linux**, **Web API `POST /api/v1/ocr/ingest/<channel_code>`**, **Web UI chạy nền qua Worker**), tự động chạy OCR nền (Offline / AsterNet tiếng Việt / Ollama Local / Cloud LLM) và lưu vào chứng từ nội bộ `RECON_OCR_DOC` + `RECON_OCR_LINE`.
- [ ] Chống nạp trùng theo `FILE_SHA256` / `EXTERNAL_REF_ID`; Watch Folder khóa chặt trong `RECON_OCR_WATCH_ROOT` (chặn path traversal/symlink), kiểm tra ổn định file và di chuyển file gốc sang `processed/` hoặc `failed/` (không tự xóa vĩnh viễn).
- [ ] **100% duyệt thủ công**: khi người dùng bấm **Duyệt (`APPROVED`)** trên `/ocr-documents`, hệ thống tự động ghi sự kiện `OCR_DOC_APPROVED` (đầy đủ `header`, `lines`, `download_url`, `external_ref_id`) vào Outbound Webhook Outbox trong cùng transaction và ánh xạ được bằng Visual JSON Payload Mapper ở `/integrations`.
- [ ] Web API bảo mật đúng chuẩn: xác thực Bearer/API Key hằng thời gian, không lộ key sau khi tạo/xoay khóa, giới hạn dung lượng chống tràn RAM, chống IDOR khi tra cứu `GET`.
- [ ] Playwright E2E đã bấm thử **100% component có action** (cả Tab 4 mới & Tab 1 nâng cấp) kèm `requestAnimationFrame < 1500 ms`, persist qua F5, 1440×900 & 1366×768 Light/Dark, 0 lỗi console/page/HTTP ≥ 400.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` (OCR + Webhook + Data Model + Dark Mode), `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check` xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.

### Data Model Impact
- [ ] Migration cập nhật (`RECON_OCR_INGEST_CHANNEL` + cột mở rộng trên `RECON_OCR_BATCH`, `RECON_OCR_DOC`).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi (`RECON_OCR_INGEST_CHANNEL` xuất hiện đúng phân hệ).
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).

## Câu hỏi mở
- Không có (đã chốt ngày 2026-12-09: lưu chứng từ nội bộ + duyệt thủ công trên màn hình tự bắn Outbound Webhook `OCR_DOC_APPROVED`; Watch Folder nằm trên máy chủ Windows hoặc Linux tùy môi trường triển khai).
