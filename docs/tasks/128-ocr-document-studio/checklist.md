# Checklist kiểm thử — 128-ocr-document-studio

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Registry loại chứng từ (`INVOICE`, `PO`, `SO`, `DO` + tạo loại tùy chỉnh mới) | Seed đủ 4 loại chuẩn; thêm loại chứng từ mới cấu hình Header/Line/Validation chạy trích xuất được mà không sửa code | ✅ |
| **TC-FN-02** | Parse file `.xml` HĐĐT chuẩn TT78 (và chống XXE) | Trích xuất chính xác 100% Header + Line Items, từ chối DTD/external entity (`OCR_XXE_BLOCKED`) | ✅ |
| **TC-FN-03** | Đọc file `.xlsx` / `.csv` / `.docx` cho Hóa đơn, PO, SO, DO | Chuẩn hóa đúng cột, không mất số 0 đầu mã, tiền/số lượng dạng `Decimal` | ✅ |
| **TC-FN-04** | Đọc `.pdf` có text-layer bằng `pymupdf`/`pdfplumber` | Bỏ qua OCR, trích xuất bảng & header nhanh | ✅ |
| **TC-FN-05** | Đọc `.pdf` scan & ảnh (`.jpg/.png/.tiff/.webp`) qua `RapidOCR ONNX` | Tiền xử lý deskew/denoise, giữ tọa độ dòng/cột, trích xuất đúng các trường chính trên CPU | ✅ |
| **TC-FN-06** | Hậu kiểm toán học & nghiệp vụ theo `VALIDATION_RULES_JSON` (`Decimal`) | Đúng công thức (`INVOICE`/`PO`/`SO` tiền + VAT, `DO` tổng SL) → `AUTO_OK`; sai lệch → `NEEDS_REVIEW` kèm lỗi & `flagged_line_nos` | ✅ |
| **TC-FN-07** | Prompt Builder động & khối mở rộng Ollama Local | Sinh đúng JSON Schema theo từng `DOC_TYPE` (`INVOICE`/`PO`/`SO`/`DO`/Custom), `partner_hints`, `ollama_extension` (`qwen2.5:7b`/`3b`/`qwen2.5vl:7b`) và `self_correction_prompt` | ✅ |
| **TC-FN-08** | Multi-LLM Provider (`OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`, Stub `OLLAMA_LOCAL`) | Mock HTTP pass cả 3 adapter thật; Self-Correction retry tối đa 1 vòng; `OLLAMA_LOCAL` trả contract lỗi `OCR_OLLAMA_NOT_ENABLED` chờ Task 129 | ✅ |
| **TC-FN-09** | Worker xử lý lô nhiều file + Lưu duyệt + Xuất Excel + Đẩy vào Dataset | Chạy nền không block UI, sửa Header/Line lưu bền vững qua F5, xuất Excel 2 sheet & nạp vào Dataset đối soát đa chiều | ✅ |
| **TC-FN-10** | Xóa file gốc theo yêu cầu (Temp Data Policy) | Không tự xóa; khi người dùng xác nhận xóa thì xóa file, cập nhật `PURGED_AT` và ghi `RECON_AUDIT_LOG` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & nút trong Modal/Empty state đều đã được bấm thử thật trong `tests/e2e/test_ocr_documents_e2e.py` kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Tabs chính `/ocr-documents` | Chuyển đổi 3 Tab: `Quét & Duyệt chứng từ` ↔ `Loại chứng từ & Quy tắc đối tác` ↔ `Cấu hình Multi-LLM Provider` | Chuyển mượt, không tràn ngang ở 1440×900 & 1366×768 (Sáng/Tối) | ✅ |
| **TC-UI-02** | Tab 1 — Upload & Chạy | Chọn `ocr-upload-doctype`, `ocr-upload-provider`, upload XML TT78 / PDF scan / ảnh nghiêng qua `ocr-upload-files`; thanh tiến trình tức thì `ocr-processing-bar` (`UI-013`) | Hiện tiến trình tức thì rồi tự ẩn khi xong; hiện bảng Tabulator `ocr-doc-list-grid`, tự mở khung Side-by-Side | ✅ |
| **TC-UI-03** | Tab 1 — Bộ lọc danh sách | `ocr-filter-search`, `ocr-filter-doctype`, `ocr-filter-status`, `ocr-btn-refresh`, `ocr-btn-clear-filter` | Lọc đúng trên Tabulator, không kẹt spinner | ✅ |
| **TC-UI-04** | Tab 1 — Duyệt Side-by-Side | Click chọn chứng từ, nút mở rộng toàn màn hình (`ocr-btn-expand-preview` -> `ocr-preview-modal`), sửa Header động + `ocr-review-note`, `ocr-btn-add-line` & `ocr-btn-del-line` trên `ocr-lines-grid` | Modal full-screen hiển thị chứng từ rõ; phản hồi mượt `< 1500 ms`, đồng bộ 0ms vào `ocr-lines-draft-store` | ✅ |
| **TC-UI-05** | Tab 1 — Lưu & Duyệt & Xuất | `ocr-btn-save-doc`, `ocr-btn-approve-doc`, `ocr-btn-reject-doc`, `ocr-btn-reprocess-doc`, `ocr-export-excel-link` (HTTP 200 `.xlsx`), `ocr-push-dataset-select` + `ocr-btn-push-dataset`, `ocr-btn-open-purge` -> `ocr-btn-cancel-purge` / `ocr-btn-confirm-purge` | Lưu DB bền vững qua F5, chống `STALE_DATA`, giữ nguyên dữ liệu sau khi xóa file gốc | ✅ |
| **TC-UI-06** | Tab 2 — Loại chứng từ & Đối tác | `ocr-btn-new-doctype`, `ocr-btn-save-doctype`, `ocr-btn-del-doctype`, Modal chỉnh sửa toàn bộ Schema JSON (`ocr-btn-open-header-schema-modal`, `ocr-btn-open-line-schema-modal`, `ocr-btn-schema-format`, `ocr-btn-schema-save`), `ocr-btn-new-hint`, `ocr-btn-save-hint`, `ocr-btn-del-hint`, `ocr-btn-preview-prompt` (`TEXT_ONLY`/`VISION` + khối Ollama Local Task 129) | Schema JSON Editor cân đối (cao 60vh), format & lưu trực tiếp xuống DB, khối mở rộng Ollama động theo schema mới, persist qua F5 | ✅ |
| **TC-UI-07** | Tab 3 — Cấu hình LLM Provider | `ocr-btn-new-provider`, `ocr-pv-type` (`OLLAMA_LOCAL`), `ocr-btn-save-provider`, `ocr-btn-ping-provider`, `ocr-btn-del-provider` | Lưu mã hóa Fernet, không lộ API key, Ping thử phản hồi rõ thông điệp Task 129 | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (`All checks passed!`) | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (`268 source files`, 0 issues) | ✅ |
| **TC-REG-03** | `uv run pytest` (OCR + Dark Mode + Data Model + E2E) | Toàn bộ suite xanh | ✅ |
| **TC-REG-04** | `uv run poe schema-introspect --check` | Manifest (81 bảng) & history (132 sự kiện) khớp model | ✅ |
| **TC-REG-05** | `uv run poe memory-check` | Validation & index `docs/ai-memory/` xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 vi phạm) | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Service kiểm quyền menu `ocr_documents`; cấu hình Provider, Loại chứng từ & Partner Hint yêu cầu `ADMIN` | ✅ |
| **TC-SEC-03** | Bảo vệ dữ liệu, SSRF & XXE | API key mã hóa Fernet không lộ ra UI/Store/log; chặn SSRF IP nội bộ; chặn XXE trên file XML | ✅ |
