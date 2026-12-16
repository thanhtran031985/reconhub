# 128-ocr-document-studio — OCR Document Studio đa chứng từ (Hóa đơn, PO, SO, Phiếu kho & Chứng từ tùy chỉnh · Offline-First + Multi-LLM + Mở rộng Ollama)

- Mã: `TASK_128_OCR_DOCUMENT_STUDIO`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-09 - Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ - Phụ thuộc: 120, 121, 127 - Nhánh git: `feat/128-ocr-document-studio` Xây dựng phân hệ **OCR Document Studio** đọc và chuẩn hóa dữ liệu cho **mọi loại chứng từ nghiệp vụ** — khởi đầu có sẵn bộ mẫu chuẩn cho **Hóa đơn (`INVOICE`)**, **Đơn mua hàng (`PO`)**, **Đơn bán hàng (`SO`)**, **Phiếu giao hàng / Phiếu kho (`DO` / `GRN`)** và cho phép **đăng ký thêm loại chứng từ mới bằ

# 128-ocr-document-studio — OCR Document Studio đa chứng từ (Hóa đơn, PO, SO, Phiếu kho & Chứng từ tùy chỉnh · Offline-First + Multi-LLM + Mở rộng Ollama)

- Ngày tạo: 2026-12-09
- Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ
- Phụ thuộc: 120, 121, 127
- Nhánh git: `feat/128-ocr-document-studio`

## Mục tiêu
Xây dựng phân hệ **OCR Document Studio** đọc và chuẩn hóa dữ liệu cho **mọi loại chứng từ nghiệp vụ** — khởi đầu có sẵn bộ mẫu chuẩn cho **Hóa đơn (`INVOICE`)**, **Đơn mua hàng (`PO`)**, **Đơn bán hàng (`SO`)**, **Phiếu giao hàng / Phiếu kho (`DO` / `GRN`)** và cho phép **đăng ký thêm loại chứng từ mới bằng cấu hình (`RECON_OCR_DOC_TYPE`)** mà không phải sửa code — trên **tất cả định dạng file** (`.xml`, `.pdf` text/scan, `.jpg/.png/.jpeg/.tiff/.webp`, `.xlsx/.xls/.csv`, `.docx`), chạy mượt trên máy CPU Windows (không cần GPU NVIDIA CUDA):
- **Ưu tiên xử lý Offline trước**: đọc trực tiếp XML HĐĐT chuẩn TT78, Excel/CSV, DOCX, PDF text-layer, và chạy OCR offline bằng `rapidocr-onnxruntime` (PP-OCRv4 ONNX) cho PDF scan/ảnh chụp.
- **Cho phép cấu hình gọi API tới mọi LLM** (chuẩn `OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`…) ở chế độ `TEXT_ONLY` (chuẩn hóa JSON từ text OCR/PDF) hoặc `VISION` (gửi thẳng ảnh/PDF).
- **Thiết kế sẵn điểm mở rộng & Prompt cho Ollama Local (Task sau — 129)**: chưa cài đặt runtime kết nối Ollama ở task này, nhưng định nghĩa sẵn `BaseLLMProvider` interface, `PROVIDER_TYPE = OLLAMA_LOCAL`, và **khối mở rộng chuẩn trong Prompt Engine** (JSON Schema động theo loại chứng từ, few-shot/ghi chú theo đối tác/MST, tham số cho `qwen2.5:7b`/`qwen2.5:3b` & fallback `qwen2.5vl:7b`, self-correction loop) để Task 129 gắn adapter Ollama vào chạy ngay.
- Hậu kiểm toán học & nghiệp vụ theo quy tắc từng loại chứng từ (dùng `Decimal`), duyệt Side-by-Side (trái: file gốc, phải: dữ liệu trích xuất), xuất Excel và đẩy thẳng vào **Dataset ReconHub** để chạy đối soát đa chiều (`PO ↔ SO ↔ DO ↔ Hóa đơn ↔ Oracle ERP`).

## Phạm vi
1. **Schema dữ liệu & Migration (SQLite batch mode + Oracle)**:
   - `RECON_OCR_DOC_TYPE`: danh mục **Loại chứng từ cấu hình động** (`CODE`: `INVOICE`, `PO`, `SO`, `DO`, hoặc mã tùy chỉnh do người dùng thêm; `NAME`, `DESCRIPTION`, `HEADER_SCHEMA_JSON`, `LINE_SCHEMA_JSON`, `VALIDATION_RULES_JSON`, `PROMPT_ADDENDUM`, `OLLAMA_EXTENSION_JSON`, `TARGET_DATASET_ID`, `IS_SYSTEM`, `IS_ACTIVE`, `ROW_VERSION`). Seed sẵn 4 loại chuẩn: `INVOICE` (Hóa đơn), `PO` (Purchase Order), `SO` (Sales Order), `DO` (Phiếu giao hàng / Phiếu kho).
   - `RECON_OCR_PROVIDER`: cấu hình nhà cung cấp LLM/OCR (`CODE`, `NAME`, `PROVIDER_TYPE`: `OFFLINE_RULE` | `OPENAI_COMPATIBLE` | `GEMINI` | `ANTHROPIC` | `OLLAMA_LOCAL`, `BASE_URL`, `MODEL_NAME`, `EXEC_MODE`: `TEXT_ONLY` | `VISION`, `API_KEY_ENC` mã hóa Fernet, `HEADERS_ENC`, `TIMEOUT_SEC`, `PRIORITY`, `FALLBACK_PROVIDER_ID`, `EXTRA_CONFIG_JSON`, `IS_ACTIVE`, `ROW_VERSION`).
   - `RECON_OCR_PARTNER_HINT`: ghi chú & few-shot mẫu theo `DOC_TYPE_CODE` + `PARTNER_KEY` (MST / Mã NCC / Mã KH / Tên đối tác) để tăng độ chính xác cho từng mẫu chứng từ đặc thù mà không cần fine-tune.
   - `RECON_OCR_BATCH`: lô upload nhiều chứng từ (`BATCH_NO`, `DOC_TYPE_CODE` — cho phép chọn cụ thể hoặc `AUTO`, `PROVIDER_ID`, `STATUS`, `TOTAL_FILES`, `DONE_FILES`, `FAILED_FILES`, `CREATED_BY`, `CREATED_AT`).
   - `RECON_OCR_DOC`: hồ sơ từng chứng từ đã đọc (metadata file gốc lưu trong `storage/ocr/`, `SOURCE_KIND`: `XML` | `PDF_TEXT` | `PDF_SCAN` | `IMAGE` | `EXCEL` | `DOCX`, `DOC_TYPE_CODE`, `EXTRACTION_METHOD`, `HEADER_JSON`, `RAW_OCR_JSON`, `VALIDATION_JSON`, `CONFIDENCE_SCORE`, `REVIEW_STATUS`: `AUTO_OK` | `NEEDS_REVIEW` | `APPROVED` | `REJECTED`, `EXPORTED_DATASET_ID`, `PURGED_AT`, `ROW_VERSION`).
   - `RECON_OCR_LINE`: chi tiết dòng hàng hóa của chứng từ (`DOC_ID`, `LINE_NO`, `ITEM_CODE`, `ITEM_NAME`, `UNIT`, `QTY_DEC`, `UNIT_PRICE_DEC`, `DISCOUNT_DEC`, `TAX_RATE_DEC`, `LINE_AMOUNT_DEC`, `EXTRA_JSON` chứa trường mở rộng riêng của từng loại chứng từ như số lô/hạn dùng/trọng lượng/kho, `CONFIDENCE_SCORE`, `NEEDS_REVIEW_YN`).
2. **Engine đa định dạng Offline-First (`app/engine/ocr_*.py`)**:
   - **File Router (`ocr_router.py`)**: tự phân loại định dạng & phát hiện PDF text-layer vs PDF scan.
   - **Parsers trực tiếp**:
     - `.xml`: parser HĐĐT Việt Nam (TT78/TT32) + XML chứng từ chung, chống XXE (`defusedxml`, cấm DTD/external entity).
     - `.xlsx` / `.xls` / `.csv`: tái sử dụng `polars` + `fastexcel` + `openpyxl`.
     - `.docx`: đọc paragraph + table bằng `python-docx`.
     - `.pdf` (có text layer): `pymupdf` / `pdfplumber` giữ cấu trúc dòng/cột.
   - **OCR Offline cho `.pdf` scan & ảnh (`.jpg/.png/.jpeg/.tiff/.webp`)**:
     - Render PDF 250–300 DPI (`pypdfium2`), tiền xử lý ảnh (`opencv-python-headless`: deskew xoay thẳng, khử nhiễu, cân sáng).
     - Chạy `rapidocr-onnxruntime` lấy danh sách `(bbox, text, confidence)` và tái dựng bố cục văn bản theo tọa độ `(x, y)` (bảng dòng/cột).
   - **Rule/Layout Extractor mặc định Offline (`ocr_rule_extractor.py`)**: nhận diện tự động `DOC_TYPE_CODE` (`INVOICE`/`PO`/`SO`/`DO`) theo từ khóa tiêu đề & trích xuất Header + Line Items theo schema cấu hình khi không gọi LLM API.
3. **Tầng Prompt Engine động & Multi-LLM Provider (`app/engine/ocr_prompt.py`, `app/engine/ocr_llm.py`)**:
   - **Prompt Builder động theo `RECON_OCR_DOC_TYPE` có sẵn phần mở rộng cho Ollama Local**:
     - Khối `system_prompt`: vai trò chuyên gia bóc tách chứng từ đa loại (Hóa đơn, PO, SO, DO, chứng từ tùy chỉnh), quy tắc chuẩn hóa số tiền/ngày/mã chứng từ/MST, tuyệt đối không bịa số liệu.
     - Khối `document_schema`: JSON Schema sinh **động** từ `HEADER_SCHEMA_JSON` + `LINE_SCHEMA_JSON` của loại chứng từ đang chọn (hỗ trợ cả chế độ `AUTO` nhận diện loại chứng từ).
     - Khối `partner_hints_block`: tiêm ghi chú & few-shot theo đối tác/MST từ `RECON_OCR_PARTNER_HINT`.
     - Khối `input_payload_block`: hỗ trợ cả `layout_text` giữ vị trí hàng/cột cho Text LLM lẫn ảnh base64 cho Vision LLM.
     - Khối **`ollama_extension_block`** (chuẩn bị sẵn cho Task 129): `structured_output_format` (JSON Schema cho tham số `format` của Ollama), `ollama_options` (`temperature: 0`, `num_ctx`, `keep_alive`), chiến lược `text_layout_primary` cho `qwen2.5:7b`/`qwen2.5:3b` và `vision_fallback` cho `qwen2.5vl:7b`, cờ `local_privacy_mode` ngăn gửi dữ liệu ra Internet.
     - Khối **`self_correction_prompt`**: sinh prompt sửa lỗi tự động tối đa 1 vòng kèm danh sách sai lệch kiểm định cụ thể.
   - **Multi-LLM Adapter (`BaseLLMProvider`)**:
     - `OpenAICompatibleProvider` (OpenAI, DeepSeek, Groq, OpenRouter, Azure OpenAI, vLLM/LM Studio nội bộ, Gemini OpenAI endpoint…).
     - `GeminiNativeProvider` (REST API trực tiếp qua `httpx`, hỗ trợ PDF/ảnh + `responseSchema`).
     - `AnthropicProvider` (Claude Messages API qua `httpx` hỗ trợ Vision + structured JSON).
     - `OllamaLocalProvider` (**stub/contract mở rộng** ném mã lỗi rõ ràng `OCR_OLLAMA_NOT_ENABLED` và trả metadata cấu hình hợp lệ; hiện thực kết nối thật sẽ hoàn thiện ở Task 129).
   - Bảo mật gọi ngoài: SSRF guard tương tự `integration_flow.py` / `webhook_outbound.py` (chặn IP nội bộ trừ khi Admin bật `ALLOW_PRIVATE_NET`), API key mã hóa Fernet, tuyệt đối không ghi secret hay nội dung nhạy cảm vào log/Store.
4. **Hậu kiểm toán học & nghiệp vụ linh hoạt theo loại chứng từ (`app/engine/ocr_validator.py`)**:
   - Toàn bộ số lượng/đơn giá/tiền/thuế tính bằng `Decimal` (không `float`).
   - Thực thi bộ quy tắc từ `VALIDATION_RULES_JSON` của `RECON_OCR_DOC_TYPE`:
     - Nhóm thương mại/tài chính (`INVOICE`, `PO`, `SO`): `|SL × Đơn giá - Chiết khấu - Thành tiền| <= tolerance`, `|∑ Thành tiền - Tiền trước thuế| <= tolerance`, `|Tiền trước thuế + VAT - Tổng thanh toán| <= tolerance`, kiểm tra MST 10/13 ký tự, ngày chứng từ, mã tham chiếu (`SO_NO`/`PO_NO`).
     - Nhóm kho/giao nhận (`DO`/`GRN`): kiểm tra `|∑ SL chi tiết - Tổng SL|` và trường bắt buộc không rỗng.
   - Tự kích hoạt tối đa 1 vòng `self_correction` nếu đang dùng LLM và có lỗi kiểm định; đánh dấu `AUTO_OK` hoặc `NEEDS_REVIEW` chi tiết tới từng trường/dòng.
5. **Service + Worker xử lý nền (`app/services/ocr_studio.py`, `worker/`)**:
   - Nhận upload 1 hoặc nhiều file, lưu file tạm vào `storage/ocr/` (không tự xóa; chỉ xóa khi người dùng chủ động yêu cầu + ghi `RECON_AUDIT_LOG`).
   - Xử lý lô lớn hoặc file scan/LLM bất đồng bộ qua `worker/` để không block UI Dash > 2s.
   - Tích hợp **Xuất Excel** (XlsxWriter) và **Đẩy dữ liệu vào Dataset ReconHub** (`app/services/dataset.py`) để đối soát đa chiều (`PO ↔ SO ↔ DO ↔ Hóa đơn ↔ ERP Oracle`).
6. **Giao diện OCR Document Studio (`/ocr-documents`)**:
   - Phong cách Fluent Compact + Master–Detail (hỗ trợ Sáng/Tối 100% token):
     - **Tab 1 — Quét & Duyệt chứng từ**: upload đa file, chọn Loại chứng từ (`AUTO` / `INVOICE` / `PO` / `SO` / `DO` / loại tùy chỉnh) + Provider (mặc định Offline-First), danh sách chứng từ (Tabulator), duyệt **Side-by-Side** (Trái: xem ảnh/PDF/XML gốc; Phải: Form Header động theo schema loại chứng từ + bảng Line Items Tabulator tô màu cảnh báo ô `NEEDS_REVIEW`, cho sửa/thêm/xóa dòng, duyệt `APPROVED`, xuất Excel, đẩy vào Dataset, xóa file gốc).
     - **Tab 2 — Loại chứng từ & Quy tắc đối tác**: quản lý `RECON_OCR_DOC_TYPE` (xem 4 loại có sẵn + thêm/sửa loại chứng từ mới cấu hình Header/Line/Validation/Prompt), quản lý `RECON_OCR_PARTNER_HINT` (few-shot/ghi chú theo đối tác/MST), và xem trước Prompt Template (có khối mở rộng Ollama).
     - **Tab 3 — Cấu hình LLM Provider**: quản lý `RECON_OCR_PROVIDER` (thêm/sửa/xóa/Ping thử/đặt mặc định & fallback, hiển thị sẵn mục `OLLAMA_LOCAL` đánh dấu chờ Task 129).
   - Menu phân quyền `ocr_documents` (RBAC qua `RECON_MENU` / `RECON_ROLE_MENU`, chỉnh cấu hình Provider yêu cầu quyền `ADMIN`).

## Ngoài phạm vi
- **Kết nối runtime trực tiếp tới Ollama Local** (`http://127.0.0.1:11434`, kéo/kiểm tra model `qwen2.5:7b` / `qwen2.5vl:7b`, quản lý tải CPU/RAM local) → tách riêng sang **Task 129 (`129-ollama-local-llm-provider`)**.
- Không huấn luyện / fine-tune model AI (LoRA) trong task này.
- Không đọc trực tiếp hay ghi vào Oracle UAT/PROD nghiệp vụ.

## Thiết kế
- Phong cách chuẩn Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`).
- Dùng Tabulator cho danh sách chứng từ & bảng Line Items (`UI-009`), cuộn độc lập từng cột (`UI-010`), đầy đủ vòng đời INSERT/UPDATE/DELETE xuống DB (`UI-011`), tránh đưa >300 Dash component động vào `layoutHashes` & kiểm kê E2E 100% action (`UI-012`).

## Spec liên quan
- `docs/specs/04_storage_temp_audit.md` (quy tắc dữ liệu tạm chỉ xóa khi người dùng yêu cầu & audit log)
- `docs/specs/05_services_pages.md` (quy ước service `ServiceResult`, menu & RBAC)
- `docs/specs/08_oracle_metadata.md` (tương thích Alembic SQLite batch mode & Oracle)

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/file_service.py`: lưu file upload, kiểm tra kích thước/đuôi file, cơ chế xóa dữ liệu tạm theo yêu cầu + `RECON_AUDIT_LOG`.
  - `app/services/integration_flow.py` & `app/services/webhook_outbound.py`: quản lý kết nối API ngoài, mã hóa API key/headers bằng Fernet (`app/core/crypto.py`), SSRF guard, nút `Ping thử`, chạy job qua `worker/`.
  - `app/services/dataset.py`: nạp dữ liệu chuẩn hóa vào Dataset ReconHub (`RECON_DS_*`) để nối trực tiếp với Report Studio và Đối soát.
  - `app/ui/pages/integrations.py` & `app/ui/components/webhook_payload_mapper.py`: mẫu UI đa tab Fluent Compact, form cấu hình provider, Tabulator grid, và modal xem trước JSON.
- **Chuẩn ngành / Big Tech tham chiếu**:
  - **AWS Textract / Azure Document Intelligence / Google Document AI (Custom Extractor)**: kiến trúc **Schema-Driven Document Type Registry** (không hardcode chỉ 1–2 loại chứng từ — hỗ trợ sẵn Invoice/PO/SO/DO và mở rộng loại chứng từ tùy chỉnh qua JSON Schema), kết hợp **Hybrid Document Router** (bỏ qua OCR với XML/Excel/DOCX/PDF-text, chỉ OCR trang scan) và Human-in-the-Loop Side-by-Side Review.
  - **OpenAI / Gemini / Ollama Structured Outputs**: sinh JSON Schema động từ cấu hình loại chứng từ + Few-shot theo đối tác + **Deterministic Math Validator (`Decimal`) + 1-step Self-Correction** thay vì fine-tune sớm.
  - **LiteLLM / OpenAI-Compatible Adapter Pattern**: trừu tượng hóa mọi nhà cung cấp LLM sau 1 `BaseLLMProvider` duy nhất để dễ chuyển đổi Offline-First ↔ Cloud API ↔ Ollama Local (Task 129).

## Quyết định kiến trúc
1. **Schema-Driven Multi-Document Registry (`RECON_OCR_DOC_TYPE`)**: hỗ trợ sẵn `INVOICE`, `PO`, `SO`, `DO` và cho phép người dùng định nghĩa thêm bất kỳ loại chứng từ nào (Hợp đồng, Packing List, Debit/Credit Note…) bằng cấu hình Header/Line/Validation JSON mà không cần sửa code.
2. **Offline-First Hybrid Pipeline**: luôn ưu tiên parser trực tiếp (`XML` → `Excel/CSV` → `DOCX` → `PDF text`) rồi mới đến `RapidOCR ONNX` (chạy mượt 1–2s/trang trên CPU i5-1335U không cần CUDA); chỉ gọi LLM khi người dùng chọn hoặc fallback theo cấu hình.
3. **Provider-Agnostic Multi-LLM qua `httpx` thuần**: dùng 1 chuẩn `OPENAI_COMPATIBLE` bao phủ hầu hết LLM + 2 adapter gọn cho `GEMINI` và `ANTHROPIC`, và đặt sẵn interface/schema/prompt extension cho `OLLAMA_LOCAL` (Task 129).
4. **Prompt Builder động có sẵn khối mở rộng cho Ollama Local**: tách riêng `app/engine/ocr_prompt.py` sinh prompt theo từng `RECON_OCR_DOC_TYPE` và chứa sẵn khối `ollama_extension` (JSON Schema `format`, `partner_hints`, `text_layout_primary` cho `qwen2.5:7b`/`3b`, `vision_fallback` cho `qwen2.5vl:7b`, `self_correction`).
5. **Hậu kiểm toán học & nghiệp vụ bắt buộc bằng `Decimal`**: kiểm định theo `VALIDATION_RULES_JSON` của từng loại chứng từ trước khi gắn `AUTO_OK`.
6. **Chạy nền qua `worker/`**: mọi tác vụ OCR/LLM có thể tốn > 2 giây đều chạy qua hàng đợi worker, tránh treo UI Dash.
7. **Gói Python cần xác nhận trước khi cài ở bước làm task**: `rapidocr-onnxruntime`, `pymupdf`, `pdfplumber`, `pypdfium2`, `opencv-python-headless`, `python-docx`, `defusedxml`, và đưa `httpx` vào runtime `dependencies` trong `pyproject.toml`.

## Các bước
### Bước 1 — Schema DB, Migration, Document Type Registry & Prompt Extension Contract
- Làm:
  - Tạo 6 bảng `RECON_OCR_DOC_TYPE`, `RECON_OCR_PROVIDER`, `RECON_OCR_PARTNER_HINT`, `RECON_OCR_BATCH`, `RECON_OCR_DOC`, `RECON_OCR_LINE` trong `app/db/metadata.py` + Alembic migration (SQLite batch mode & Oracle) + seed sẵn 4 loại chứng từ (`INVOICE`, `PO`, `SO`, `DO`).
  - Chạy `uv run poe schema-introspect` cập nhật `docs/data-model/`.
  - Xây dựng Pydantic schemas (`app/schemas/ocr.py`) và `app/engine/ocr_prompt.py` (sinh JSON Schema động theo loại chứng từ + khối mở rộng cho Ollama Local & Self-Correction).
- Test viết trước: unit tests schema migration, seed 4 loại chứng từ + tạo loại tùy chỉnh, validation Pydantic `Decimal`, sinh prompt đầy đủ khối mở rộng Ollama & partner hints cho `INVOICE`/`PO`/`SO`/`DO`/custom.
- Kiểm tra: `uv run poe db-migrate`, `uv run poe schema-introspect --check`, `uv run pytest tests/unit/test_ocr_schema_and_prompt.py -q`.

### Bước 2 — Engine Đa Định Dạng Offline-First (XML, Excel/CSV, DOCX, PDF Text, RapidOCR Scan/Ảnh) & Validator Động
- Làm:
  - Cài các gói đã được người dùng duyệt vào `pyproject.toml`.
  - Xây dựng `app/engine/ocr_router.py`, `app/engine/ocr_parsers.py` (XML chống XXE, Excel/CSV, DOCX, PDF text), `app/engine/ocr_vision.py` (pypdfium2 + OpenCV deskew/denoise + RapidOCR ONNX + layout reconstructor), `app/engine/ocr_rule_extractor.py` (nhận diện `INVOICE`/`PO`/`SO`/`DO` + trích xuất offline), và `app/engine/ocr_validator.py` (hậu kiểm `Decimal` theo `VALIDATION_RULES_JSON` của từng loại chứng từ).
- Test viết trước: unit tests với fixture tổng hợp đủ 6 định dạng và đủ 4 loại chứng từ (`INVOICE`, `PO`, `SO`, `DO`), XXE security test, và validator test (`AUTO_OK` vs `NEEDS_REVIEW`).
- Kiểm tra: `uv run pytest tests/unit/test_ocr_engine.py -q`.

### Bước 3 — Tầng Multi-LLM Provider (`OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`, Stub `OLLAMA_LOCAL`) & Self-Correction Loop
- Làm:
  - Xây dựng `app/engine/ocr_llm.py` với `BaseLLMProvider`, 3 adapter thật qua `httpx`, `OllamaLocalProvider` stub mở rộng sẵn hợp đồng cho Task 129, SSRF guard, Fernet key decrypt, retry self-correction tối đa 1 vòng khi lệch kiểm định.
- Test viết trước: unit tests mock HTTP cho cả 3 provider (`OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`), test `OLLAMA_LOCAL` trả contract rõ ràng, test SSRF block IP nội bộ, test self-correction sửa thành công dòng lệch tiền/số lượng.
- Kiểm tra: `uv run pytest tests/unit/test_ocr_llm_providers.py -q`.

### Bước 4 — Service Layer, RBAC, Audit, Worker Processing & Kết Nối Xuất Excel / Dataset
- Làm:
  - Xây dựng `app/repo/ocr.py` và `app/services/ocr_studio.py` (`ServiceResult`, RBAC `ocr_documents` + `require_admin` cho cấu hình Provider & loại chứng từ, CRUD DocType/Provider/PartnerHint, upload lô file, đẩy job vào `worker/`, cập nhật/duyệt chứng từ kèm `ROW_VERSION` chống `STALE_DATA`, xóa file gốc theo yêu cầu + `RECON_AUDIT_LOG`, xuất Excel, đẩy dữ liệu sang `app/services/dataset.py`).
  - Nối job handler vào `worker/runner.py`.
- Test viết trước: unit/integration tests đầy đủ CRUD DB (tạo loại chứng từ mới + đọc/lưu), RBAC, Fernet encryption (0 secret leak), worker chạy xong cập nhật trạng thái lô, xuất Excel và đẩy vào Dataset thành công, purge file gốc ghi audit log.
- Kiểm tra: `uv run pytest tests/unit/test_ocr_service.py -q`.

### Bước 5 — Giao diện `/ocr-documents` (Side-by-Side Review + Loại Chứng Từ + Multi-LLM & Prompt Preview) & Full-Action E2E
- Làm:
  - Đăng ký menu `ocr_documents` trong `app/ui/menus.py`.
  - Xây dựng `app/ui/pages/ocr_documents.py` + JS Tabulator/Preview nhẹ (`app/ui/assets/ocr_documents.js`): Tab 1 Quét & Duyệt Side-by-Side (hỗ trợ form Header động theo loại chứng từ + Line Items Tabulator); Tab 2 Loại chứng từ (`INVOICE`/`PO`/`SO`/`DO`/Tùy chỉnh), Quy tắc đối tác & Xem trước Prompt (hiển thị khối mở rộng Ollama); Tab 3 Quản lý Multi-LLM Provider.
  - Kiểm kê và bấm thử nghiệm **100% component có action trên màn hình** trong `tests/e2e/test_ocr_documents_e2e.py` (1440×900 & 1366×768, Sáng & Tối, đo `requestAnimationFrame < 1500 ms` sau mỗi action dây chuyền, xác minh persistence qua F5 `page.reload()`).
- Test viết trước: unit tests UI + Playwright E2E full-action.
- Kiểm tra: `uv run pytest tests/unit/test_page_ocr_documents.py tests/e2e/test_ocr_documents_e2e.py -q`.

## Chấp nhận khi
- [ ] Đọc và trích xuất chuẩn hóa được đa loại chứng từ (**Hóa đơn `INVOICE`**, **`PO`**, **`SO`**, **`DO`**, và **loại chứng từ tùy chỉnh** do người dùng đăng ký) từ đủ các định dạng `.xml`, `.pdf` (text & scan), ảnh (`.jpg/.png/.tiff/.webp`), `.xlsx/.xls/.csv`, `.docx`.
- [ ] Chế độ Offline-First chạy hoàn toàn trên máy CPU Windows không cần Internet; cấu hình gọi được mọi LLM API (`OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`) có mã hóa Fernet & SSRF guard.
- [ ] Prompt Engine động & Provider Contract đã có sẵn phần mở rộng đầy đủ cho **Ollama Local** (Task 129) mà không phải phá vỡ schema/code hiện hữu.
- [ ] Mọi phép tính tiền/số lượng dùng `Decimal`; hậu kiểm theo rule loại chứng từ gắn đúng `AUTO_OK` / `NEEDS_REVIEW`; dữ liệu tạm chỉ xóa khi người dùng yêu cầu và ghi `RECON_AUDIT_LOG`.
- [ ] Duyệt Side-by-Side, sửa và lưu bền vững qua F5, xuất được Excel và đẩy được vào Dataset ReconHub.
- [ ] Playwright E2E đã bấm thử **100% component có action trên màn hình** kèm main-thread probe (`requestAnimationFrame < 1500 ms`, không kẹt `.dash-spinner`), 0 lỗi console/page/HTTP ≥ 400 ở 1440×900 và 1366×768 (Sáng & Tối).
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check` xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.

### Data Model Impact
- [ ] Migration cập nhật (`RECON_OCR_DOC_TYPE`, `RECON_OCR_PROVIDER`, `RECON_OCR_PARTNER_HINT`, `RECON_OCR_BATCH`, `RECON_OCR_DOC`, `RECON_OCR_LINE`).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi (6 bảng mới xuất hiện đúng phân hệ).
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Không có (đã chốt ngày 2026-12-09 trong `decisions.md`: đồng ý cài các gói bắt buộc `rapidocr-onnxruntime`, `pymupdf`, `pdfplumber`, `opencv-python-headless`, `python-docx`, `defusedxml`, `httpx` và chốt seed sẵn 4 loại chứng từ `INVOICE`, `PO`, `SO`, `DO`).
