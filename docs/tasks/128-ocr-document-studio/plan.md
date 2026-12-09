# Implementation Plan — 128-ocr-document-studio

> Đã được người dùng duyệt ngày 2026-12-09.

## 1. Tra cứu bài học, Đối chiếu Benchmark & Kiểm soát Ponytail

```text
Applicable lessons:
- UI-001 (High): Không import trực tiếp giữa các module trong app/ui/pages/; helper dùng chung đặt tại app/ui/components/.
- UI-006 (Medium): Mọi bảng dùng saved_view_toolbar/picker phải có nút Ẩn/hiện cột (k/N) và cột bảng trước cột mở rộng.
- UI-007 (Medium): Nhãn ô nhập (label) ngắn gọn 1 dòng ở 1366×768, không chứa "VD:", tên biến JSON hay hằng số trong ngoặc.
- UI-008 (Medium): Canh giữa dọc bằng .rh-inline-switch-cell cho Switch/Checkbox chung hàng với Input/Select có label.
- UI-009 (Medium): Dùng Tabulator (00_tabulator_shared.js + bindResizeAndSidebarRedraw) cho danh sách chứng từ và bảng Line Items.
- UI-010 (High): Khóa hàng CSS Grid bằng minmax(0, 1fr) + min-height: 0; không dùng selector .mantine-Tabs-panel[data-active]; E2E kiểm tra scrollTop độc lập của từng card (viewer trái & form phải).
- UI-011 (High): Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB, đồng bộ row_version, đồng bộ State 0ms (không lệ thuộc textarea ẩn), E2E kiểm chứng persist qua F5 (page.reload()).
- UI-012 (High): Không đưa >300 Dash component động hoặc lặp dmc.Menu/dmc.Tooltip vào layoutHashes; kiểm kê và bấm thử 100% component có action trong Playwright E2E kèm probe requestAnimationFrame < 1500 ms + hết .dash-spinner.
- API-001 (High): Giữ nguyên cấu hình payload/headers người dùng cho LLM Provider, không cắt ngắn ngầm và đồng bộ state form trước khi Ping thử.

Pre-implementation checks:
- Không import chéo từ app/ui/pages/integrations.py hay dataset pages; tái sử dụng service/engine/components chuẩn.
- Kiểm tra toàn bộ 6 bảng mới RECON_OCR_* tương thích SQLite batch mode + Oracle (cột VARCHAR/TEXT/INTEGER/DATETIME, không dùng kiểu đặc thù SQLite), và cập nhật TABLE_DESCRIPTIONS + schema-introspect ngay ở Bước 1.
- Mọi phép tính số lượng, đơn giá, chiết khấu, VAT, thành tiền bắt buộc dùng Decimal (cột lưu dạng DecimalText chuẩn của ReconHub), tuyệt đối không dùng float.
- Chặn XXE trên XML (defusedxml), chặn SSRF trên URL LLM (validate_url từ app/engine/ssrf_guard.py), mã hóa Fernet API key/headers (app/core/crypto.py), chặn path traversal khi xem/tải/xóa file trong storage/ocr/.
- File gốc lưu tạm trong storage/ocr/ không tự xóa; chỉ xóa khi người dùng xác nhận qua Modal, cập nhật PURGED_AT và ghi RECON_AUDIT_LOG trong cùng transaction.

Planned regression guards:
- Unit tests cho 6 bảng migration + schema-introspect --check + test_schema_inspector/drift/data_model.
- Unit tests 6 định dạng file (XML/XXE, XLSX/CSV, DOCX, PDF text, PDF scan/ảnh RapidOCR) & 4 loại chứng từ (INVOICE/PO/SO/DO) + loại tùy chỉnh.
- Unit tests mock HTTP cho OPENAI_COMPATIBLE / GEMINI / ANTHROPIC + stub OLLAMA_LOCAL + SSRF block + Self-Correction 1 vòng.
- Unit/integration tests RBAC, Fernet encryption (0 secret leak), ROW_VERSION (STALE_DATA), Worker queue, Xuất Excel, Đẩy Dataset, Purge file + audit log.
- Playwright E2E full-action (tests/e2e/test_ocr_documents_e2e.py): bấm đủ 100% nút/tab/dropdown/modal/menu ở 1440×900 & 1366×768 (Sáng & Tối), kiểm tra scrollTop độc lập, persist qua F5, main-thread requestAnimationFrame < 1500 ms.

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/services/file_service.py + app/routes/file_routes.py: lưu file upload tạm, phục vụ download/preview an toàn theo session + RBAC, xóa file tạm theo yêu cầu + RECON_AUDIT_LOG.
  - app/services/webhook_outbound.py + app/engine/ssrf_guard.py + app/core/crypto.py: mã hóa Fernet API key/headers, SSRF guard cho kết nối ngoài, nút Ping thử, chạy nền qua worker/runner.py (run_integration_cycle).
  - app/services/dataset.py (ingest_records_or_df_to_dataset, list_active_dataset_options): đẩy dữ liệu chuẩn hóa vào Dataset RECON_DS_* để nối Report Studio & Đối soát.
  - app/ui/pages/integrations.py + app/ui/assets/00_tabulator_shared.js: bố cục 3 tab Fluent Compact + Master–Detail, Tabulator tái sử dụng, Modal xem trước JSON/Prompt.
- Chuẩn ngành / Big Tech tham chiếu:
  - AWS Textract / Azure Document Intelligence / Google Document AI: Schema-Driven Document Type Registry (RECON_OCR_DOC_TYPE cấu hình động), Hybrid Router (parser trực tiếp trước, chỉ OCR trang scan), Human-in-the-Loop Side-by-Side Review.
  - OpenAI / Gemini / Ollama Structured Outputs: JSON Schema sinh động theo loại chứng từ + Few-shot theo đối tác (RECON_OCR_PARTNER_HINT) + Deterministic Decimal Math Validator + 1-step Self-Correction.
  - LiteLLM Adapter Pattern: 1 interface BaseLLMProvider thống nhất cho Offline / Cloud API / Ollama Local (Task 129).

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers sẵn có: app/core/crypto.py, app/engine/ssrf_guard.py, app/core/audit.py, app/services/dataset.py, app/ui/assets/00_tabulator_shared.js.
- Tối giản dependency: dùng pymupdf (fitz) cho cả trích text PDF lẫn render ảnh 250–300 DPI cho RapidOCR (không cài dư pypdfium2).
- Scale & tải thực tế: tác vụ OCR/LLM chạy nền qua worker/runner.py; RapidOCR dùng lazy singleton cache (threading.Lock); bảng dùng Tabulator tránh phình layoutHashes.
- Security & RBAC: @service + @requires_menu("ocr_documents"); quản trị Provider & DocType yêu cầu require_admin; route /download/ocr-* kiểm session + quyền + canonical path; không lộ API key plaintext.
```

## 2. Kế hoạch triển khai 5 bước

### Bước 1 — Schema DB (6 bảng), Migration, Document Type Registry & Prompt Extension (Ollama)
- `app/db/metadata.py`: 6 bảng `RECON_OCR_DOC_TYPE`, `RECON_OCR_PROVIDER`, `RECON_OCR_PARTNER_HINT`, `RECON_OCR_BATCH`, `RECON_OCR_DOC`, `RECON_OCR_LINE`.
- `migrations/versions/0034_ocr_document_studio.py`: tương thích SQLite batch mode & Oracle + seed sẵn 4 loại `INVOICE`, `PO`, `SO`, `DO`.
- `app/services/schema_inspector.py` + `uv run poe schema-introspect`: cập nhật `TABLE_DESCRIPTIONS` & regenerate `docs/data-model/`.
- `app/schemas/errors.py` + `app/schemas/ocr.py`: mã lỗi `OCR_*` và Pydantic v2 DTOs (dùng `Decimal`).
- `app/engine/ocr_prompt.py`: Prompt Builder động theo `RECON_OCR_DOC_TYPE` + khối `ollama_extension_block` & `self_correction_prompt`.
- Test viết trước: `tests/unit/test_ocr_schema_and_prompt.py` + đồng bộ tổng số bảng (81) trong `test_schema_inspector.py`, `test_page_data_model.py`, `test_data_model_e2e.py`.

### Bước 2 — Cài gói đã duyệt & Engine Đa Định Dạng Offline-First + Validator Động
- `pyproject.toml`: `rapidocr-onnxruntime`, `pymupdf`, `pdfplumber`, `opencv-python-headless`, `python-docx`, `defusedxml`, và đưa `httpx` vào runtime `dependencies`.
- `app/engine/ocr_router.py`, `app/engine/ocr_parsers.py`, `app/engine/ocr_vision.py`, `app/engine/ocr_rule_extractor.py`, `app/engine/ocr_validator.py`.
- Test viết trước: `tests/unit/test_ocr_engine.py`.

### Bước 3 — Tầng Multi-LLM Provider & Self-Correction Loop
- `app/engine/ocr_llm.py`: `BaseLLMProvider`, `OpenAICompatibleProvider`, `GeminiNativeProvider`, `AnthropicProvider`, `OllamaLocalProvider` stub, SSRF guard, Fernet key decrypt, 1-step self-correction.
- Test viết trước: `tests/unit/test_ocr_llm_providers.py`.

### Bước 4 — Repository, Service Layer, RBAC, Audit, Worker & Kết Nối Xuất Excel / Dataset
- `app/repo/ocr.py`, `app/services/ocr_studio.py`, `app/routes/file_routes.py`, `worker/runner.py`.
- Test viết trước: `tests/unit/test_ocr_service.py`.

### Bước 5 — Giao diện `/ocr-documents` (3 Tab + Side-by-Side Review) & Full-Action Playwright E2E
- `app/ui/menus.py` (`ocr_documents` nhóm `DOI_SOAT`, order 55), `app/ui/pages/ocr_documents.py`, `app/ui/assets/ocr_documents.js`, `app/ui/assets/custom.css`.
- Test viết trước: `tests/unit/test_page_ocr_documents.py` + `tests/e2e/test_ocr_documents_e2e.py` (100% component có action + `requestAnimationFrame < 1500 ms` + persist qua F5 + 1440×900/1366×768 Sáng & Tối).
