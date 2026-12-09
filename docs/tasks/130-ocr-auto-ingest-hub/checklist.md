# Checklist kiểm thử — 130-ocr-auto-ingest-hub

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 130 (chức năng, giao diện full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration & Schema `RECON_OCR_INGEST_CHANNEL` + cột mới trên `RECON_OCR_BATCH` / `RECON_OCR_DOC` | Chạy sạch trên SQLite batch mode & Oracle; `schema-introspect --check` xanh, 0 drift trên bảng mới (82 bảng, 1135 cột, 103 quan hệ) | ✅ |
| **TC-FN-02** | Watch Folder engine (`ocr_watch_folder.py`): quét file sẵn sàng, bỏ qua file đang ghi dở & tệp tạm | Chỉ nhận file đủ `stability_sec`, bỏ qua `.tmp`/`.part`/`processed/`/`failed/`, di chuyển sang `processed/YYYY-MM-DD/` hoặc `failed/YYYY-MM-DD/` không mất file gốc | ✅ |
| **TC-FN-03** | Worker tự động quét Watch Folder → OCR nền → tạo bản nháp chứng từ nội bộ (`AUTO_OK` / `NEEDS_REVIEW`) | Không tự chuyển `APPROVED`; chống trùng `FILE_SHA256` khi thả lại cùng file | ✅ |
| **TC-FN-04** | Web API `POST /api/v1/ocr/ingest/<channel_code>` (`multipart/form-data` & JSON base64) + `GET .../docs/<doc_id>` | Trả `202 Accepted` kèm `batch_id`/`doc_ids`; chống trùng theo `SHA256` và `external_ref_id` (`409`); tra cứu `GET` trả đủ trạng thái & dữ liệu sau khi worker OCR xong | ✅ |
| **TC-FN-05** | Duyệt thủ công trên màn hình → Tự động phát sự kiện Outbound Webhook `OCR_DOC_APPROVED` | Trong cùng transaction ghi `RECON_WEBHOOK_OUTBOX` với đầy đủ `header`, `lines`, `download_url`, `source_channel`, `external_ref_id`; Visual JSON Payload Mapper ở `/integrations` ánh xạ thành công | ✅ |
| **TC-FN-06** | Upload lô file trên Web UI ở chế độ chạy nền qua Worker | Tạo batch `PENDING` tức thì không treo UI; worker xử lý xong cập nhật trạng thái và bảng danh sách | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi component có action mới trên Tab 4 và Tab 1 của `/ocr-documents` đã được bấm thử thật trong `tests/e2e/test_ocr_documents_e2e.py` kèm đo `requestAnimationFrame < 1500 ms` + hết `.dash-spinner`.

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Tabs chính `/ocr-documents` | Chuyển đổi Tab 4 — `Kênh nạp tự động` ↔ Tab 1/2/3 | Chuyển mượt, không tràn ngang ở 1440×900 & 1366×768 (Sáng/Tối) | ✅ |
| **TC-UI-02** | Tab 4 — CRUD Kênh `WATCH_FOLDER` | Nút `Thêm kênh`, chọn loại `WATCH_FOLDER`, điền mã/tên/đường dẫn con/loại chứng từ/Provider/chu kỳ quét/chống trùng, bấm `Lưu kênh`, reload F5, bấm `Xóa` | Lưu bền vững qua F5 (`row_version`), kiểm soát path hợp lệ, không treo main thread | ✅ |
| **TC-UI-03** | Tab 4 — Quét thư mục ngay | Bấm nút `Quét thư mục ngay` (`ocr-btn-scan-channel-now`) | Bật & ẩn sạch `ocr-processing-bar` (`UI-013`), nạp file từ folder vào chứng từ nội bộ, di chuyển file sang `processed/`, cập nhật `LAST_SCAN_AT` | ✅ |
| **TC-UI-04** | Tab 4 — CRUD Kênh `HTTP_API` & Xoay khóa | Chọn loại `HTTP_API`, bấm `Lưu kênh`, bấm `Xoay khóa API` → mở Modal hiển thị khóa 1 lần → đóng Modal → gọi POST/GET API thật | Khóa API chỉ hiện 1 lần, không lộ lại sau F5; hiển thị đúng endpoint `POST /api/v1/ocr/ingest/<code_kenh>` | ✅ |
| **TC-UI-05** | Tab 1 — Upload nền & Lọc Kênh nguồn | Bật Switch `Chạy nền qua Worker`, lọc Dropdown `Kênh nguồn` (`Web UI` / `Watch Folder` / `Web API`), bấm `Xóa bộ lọc` | Lọc đúng trên Tabulator `ocr-doc-list-grid`, cột Kênh nguồn hiển thị đúng nhãn | ✅ |
| **TC-UI-06** | Tab 1 — Duyệt thủ công → Outbound Webhook | Chọn chứng từ từ kênh Watch Folder → kiểm tra Side-by-Side → bấm `Duyệt` (`ocr-btn-approve-doc`) | Chuyển sang `APPROVED`, kiểm chứng bản ghi `OCR_DOC_APPROVED` trong `RECON_WEBHOOK_OUTBOX`, persist qua F5 | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | 0 lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | 0 lỗi mypy (272 files) | ✅ |
| **TC-REG-03** | `uv run pytest tests/unit/test_ocr_*.py tests/unit/test_ollama_client.py tests/unit/test_webhook_*.py tests/unit/test_worker_integration_and_webhooks.py tests/unit/test_page_ocr_documents.py tests/unit/test_dark_mode73.py tests/unit/test_schema_*.py tests/unit/test_page_data_model.py -q` | 321 passed, 0 failed | ✅ |
| **TC-REG-04** | `uv run pytest tests/e2e/test_ocr_documents_e2e.py` & `tests/e2e/test_data_model_e2e.py` | 100% action xanh, `rAF < 1500 ms`, F5 persistence, 82 bảng trên `/data-model` | ✅ |
| **TC-REG-05** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest & history đồng bộ (0 drift) và memory check xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Chống Path Traversal & Symlink Escape cho `WATCH_FOLDER` | Chặn tuyệt đối `..`, đường dẫn tuyệt đối ngoài `RECON_OCR_WATCH_ROOT`, và symlink trỏ ra ngoài thư mục gốc | ✅ |
| **TC-SEC-03** | Bảo mật Web API Ingest & RBAC | Sai/thiếu API Key trả `401`, quá dung lượng trả `413`, đuôi/doc_type không hợp lệ trả `400`, GET doc khác kênh bị chặn chống IDOR (`404`); quản trị kênh yêu cầu `ADMIN` + ghi `RECON_AUDIT_LOG` | ✅ |
