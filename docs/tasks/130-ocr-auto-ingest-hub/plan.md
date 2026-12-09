# Implementation Plan — 130-ocr-auto-ingest-hub

> Kế hoạch triển khai **Kênh nạp chứng từ tự động đa nguồn (Watch Folder Server · Web API · Web UI Queue) → OCR tự động → Duyệt thủ công & Outbound Webhook** trên nhánh `feat/130-ocr-auto-ingest-hub`. Được duyệt toàn quyền thực thi bởi người dùng ngày 2026-12-09.

## Bài học áp dụng (Project Learning Memory V2)
- `UI-001`, `UI-006`, `UI-007`, `UI-008`, `UI-009`, `UI-010`, `UI-011`, `UI-012`, `UI-013`, `API-001`.
- Quy tắc cốt lõi đã rút ra từ Task 125–129:
  - Không đặt hậu tố `-body` cho container bên trong `dmc.Modal` (`ocr-channel-key-modal-content`).
  - Bảo vệ callback pattern-matching `ALL` bằng kiểm tra `if not trig_val: return no_update`.
  - Mọi thao tác lâu (ví dụ **Quét thư mục ngay**) gắn tức thì thanh tiến trình `ocr-processing-bar` (`UI-013`).
  - Mọi bảng dữ liệu mới bắt buộc chạy `uv run poe schema-introspect`, giữ `drift = 0`, và cập nhật kiểm thử Data Model (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).
  - Mọi `delete_provider` / `delete_ingest_channel` phải xóa liên kết FK (`SET NULL`) trong cùng transaction trước khi `DELETE` để tránh lỗi ràng buộc FK trên SQLite & Oracle.
  - Mọi nút/action trên giao diện phải được kiểm kê và bấm thử 100% trong Playwright E2E kèm `requestAnimationFrame < 1500 ms` và kiểm tra persist qua F5.

## Đối chiếu chuẩn ngành & nội bộ (2 chiều)
- **Nội bộ ReconHub**:
  - `app/routes/webhook_routes.py` + `app/ui/app.py`: mẫu Flask Blueprint + `auth_and_security_guard()` cho `/api/v1/...`, giới hạn kích thước stream chống tràn RAM (`request.stream.read(max_bytes + 1)`), `Cache-Control: no-store`.
  - `app/engine/webhook_events.py` + `app/services/webhook_outbound.py`: `emit_outbound_event(..., conn=conn)` ghi Transactional Outbox trong cùng transaction, tự sanitize `Decimal`/`datetime`, hỗ trợ Visual JSON Payload Mapper kéo thả Field → JSON.
  - `app/core/config.py`: `build_public_url(path)` dựng URL đầy đủ (`PUBLIC_BASE_URL` → `request.host_url` → `http://localhost:<DASH_PORT>`).
  - `app/services/ocr_studio.py` + `worker/runner.py`: `create_ocr_upload_batch`, `process_pending_ocr_docs`, `update_ocr_doc_review`, `run_integration_cycle()`.
- **Chuẩn ngành / Big Tech**:
  - **Paperless-ngx (Consume Folder)**: ưu điểm triển khai on-premise đơn giản, tự nhiên với máy scan; nhược điểm không có schema hóa đơn/PO động hay approval webhook → chọn mẫu Watch Folder an toàn khóa gốc `RECON_OCR_WATCH_ROOT`, kiểm tra ổn định tệp `stability_sec`, chống trùng SHA-256, di chuyển `processed/` / `failed/` thay vì xóa.
  - **Rossum ELIS (Document Ingestion API + HITL UI + Approval Webhook)**: ưu điểm luồng kế toán/AP chuẩn (`202 Accepted` → Async OCR → Duyệt Side-by-Side → Approval Webhook); nhược điểm SaaS trả phí & dữ liệu ra Cloud → chọn kiến trúc HITL 100% duyệt thủ công chạy hoàn toàn nội bộ.
  - **AWS Textract + EventBridge**: ưu điểm tách lỏng ingest/OCR/event; nhược điểm phức tạp hạ tầng Cloud → chọn tái sử dụng `worker/runner.py` + `RECON_WEBHOOK_OUTBOX` + Visual Payload Mapper.

## Thiết kế tái sử dụng & chống hardcode
- **Tách dùng chung**:
  - `app/engine/ocr_watch_folder.py`: module thuần dùng `pathlib.Path` 100% (Windows & Linux), có thể tái sử dụng cho mọi bài toán watch folder tương lai (tự động nạp Excel đối soát, nạp Dataset).
  - Đăng ký `OCR_DOC_APPROVED` và `OCR_DOC_READY` trong `app/engine/webhook_events.py` để mọi Outbound Webhook + Visual JSON Payload Mapper tái sử dụng trực tiếp không cần code riêng cho từng ERP.
- **Chống hardcode**:
  - Thư mục gốc cấu hình qua `RECON_OCR_WATCH_ROOT` (mặc định `<storage_dir>/ocr_inbox`); đường dẫn con, loại chứng từ, Provider, chu kỳ quét, đuôi file, giới hạn MB, chế độ chống trùng cấu hình động trong `RECON_OCR_INGEST_CHANNEL`.
  - Định dạng JSON bắn sang ERP hoàn toàn do người dùng cấu hình bằng Visual Payload Mapper trên `/integrations`.
- **Điểm buộc quy ước cố định**:
  - Tên 2 thư mục đích lưu trữ `processed` và `failed` bên trong thư mục watch (tránh vòng lặp tự quét lại chính thư mục đích) và tiền tố REST `/api/v1/ocr/ingest/<channel_code>`.

## Kiểm soát `ponytail-review` (từ bước lập kế hoạch)
- **Tái sử dụng helper sẵn có**: `encrypt_secret`/`decrypt_secret` (`app/core/crypto.py`), `write_audit_log` (`app/core/audit.py`), `build_public_url` (`app/core/config.py`), `emit_outbound_event` (`app/services/webhook_outbound.py`), `validate_file_extension`/`detect_source_kind` (`app/engine/ocr_parsers.py`), `require_admin`/`requires_menu` (`app/services/perm.py`), `pk_from_insert` (`app/db/helpers.py`).
- **Chống N+1 / truy vấn thừa**: `list_docs` JOIN trực tiếp `RECON_OCR_BATCH` + LEFT OUTER JOIN `RECON_OCR_INGEST_CHANNEL` trong 1 query để trả `source_channel`, `channel_id`, `channel_code`, `channel_name` (0 query phụ theo từng dòng).
- **Bảo mật & RBAC server-side**:
  - CRUD + xoay khóa API Key + quét ngay trên `RECON_OCR_INGEST_CHANNEL`: yêu cầu `@requires_menu("ocr_documents")` + `require_admin(ctx, eng)` (riêng `list_ingest_channels` chỉ cần `@requires_menu("ocr_documents")` để hiển thị bộ lọc/danh sách).
  - Web API `POST /api/v1/ocr/ingest/<channel_code>` & `GET /api/v1/ocr/ingest/<channel_code>/docs/<doc_id>`: xác thực hằng thời gian `hmac.compare_digest` với API key giải mã từ `API_KEY_ENC` (kèm hash SHA-256 `API_KEY_HASH`), chặn path traversal trên `channel_code` trong `auth_and_security_guard`, giới hạn stream chống tràn RAM (`max_bytes + 1`), chống IDOR bằng xác nhận `batch.CHANNEL_ID == channel.ID`.
  - Watch Folder: `resolve_confined_watch_dir` kiểm tra `resolve().is_relative_to(root_resolved)` chặn tuyệt đối `..`, đường dẫn tuyệt đối ngoài vùng và symlink thoát gốc.
  - 100% duyệt thủ công: không có luồng tự đặt `REVIEW_STATUS = 'APPROVED'` từ worker hoặc API.

## Kế hoạch 5 bước
1. **Bước 1 — Schema DB, Migration `0035`, Config `RECON_OCR_WATCH_ROOT` & Data Model Explorer**:
   - Cập nhật `app/core/config.py`, `.env.example`, `app/schemas/errors.py`, `app/schemas/ocr.py`, `app/db/metadata.py`, tạo `migrations/versions/0035_ocr_auto_ingest_hub.py`, cập nhật `app/services/schema_inspector.py`.
   - Chạy `uv run poe db-migrate`, `uv run poe schema-introspect`, kiểm tra drift = 0, cập nhật test Data Model.
2. **Bước 2 — Engine Watch Folder (`app/engine/ocr_watch_folder.py`) & Webhook Events (`OCR_DOC_APPROVED`, `OCR_DOC_READY`)**:
   - Viết test `tests/unit/test_ocr_watch_folder.py` & mở rộng `tests/unit/test_webhook_events.py` trước rồi implement.
3. **Bước 3 — Repo, Service Ingest, Worker Polling, Hook Duyệt → Outbound Webhook & Flask Web API**:
   - Mở rộng `app/repo/ocr.py`, tạo `app/services/ocr_ingest.py`, cập nhật `app/services/ocr_studio.py` & `worker/runner.py`, tạo `app/routes/ocr_ingest_routes.py`, đăng ký trong `app/ui/app.py`.
   - Viết test `tests/unit/test_ocr_ingest_service.py` & `tests/unit/test_ocr_ingest_routes.py`.
4. **Bước 4 — Giao diện Tab 4 (`Kênh nạp tự động`) & Nâng cấp Tab 1 (`/ocr-documents`)**:
   - Mở rộng `app/ui/pages/ocr_documents.py`, `app/ui/assets/ocr_documents.js`, `app/ui/assets/custom.css`.
   - Mở rộng `tests/unit/test_page_ocr_documents.py` & chạy `tests/unit/test_dark_mode73.py`.
5. **Bước 5 — Full-Action Playwright E2E, Data Model E2E, Kiểm tra tổng thể & `ponytail-review`**:
   - Mở rộng `tests/e2e/test_ocr_documents_e2e.py`, chạy `tests/e2e/test_data_model_e2e.py`.
   - Chạy toàn bộ quality gates (`typecheck`, `lint`, `security-check`, `memory-check`, `schema-introspect --check`, pytest suites, `ponytail-review: Verdict: Ship.`), đóng Task 130, cập nhật `progress.md` / `checklist.md` / `README.md` / `dashboard.html`, commit và push lên `origin/feat/130-ocr-auto-ingest-hub`.
