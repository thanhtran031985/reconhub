# Quyết định kỹ thuật — 128-ocr-document-studio

## Đã chốt khi tạo task (2026-12-09)
1. **Hỗ trợ đa loại chứng từ cấu hình động (`RECON_OCR_DOC_TYPE`)**:
   - Không chỉ giới hạn ở Hóa đơn và PO; seed sẵn 4 loại chuẩn (`INVOICE`, `PO`, `SO`, `DO`) và cho phép người dùng tự đăng ký thêm bất kỳ loại chứng từ nào (Hợp đồng, Packing List, Debit/Credit Note…) kèm schema Header/Line/Validation/Prompt mà không cần sửa code.
2. **Ưu tiên Offline-First, hỗ trợ cấu hình gọi API qua mọi LLM**:
   - Đọc trực tiếp file có cấu trúc (`XML`, `Excel/CSV`, `DOCX`, `PDF text`) trước; chỉ chạy `RapidOCR ONNX` trên ảnh/PDF scan.
   - Hỗ trợ mọi LLM API thông qua chuẩn `OPENAI_COMPATIBLE` + adapter `GEMINI` và `ANTHROPIC` (dùng `httpx` thuần, API key mã hóa Fernet).
3. **Hỗ trợ tất cả định dạng file chứng từ**: `.xml`, `.pdf` (text & scan), `.jpg`, `.jpeg`, `.png`, `.tiff`, `.webp`, `.xlsx`, `.xls`, `.csv`, `.docx`.
4. **Tách kết nối runtime Ollama Local sang Task sau (Task 129), nhưng thiết kế sẵn phần mở rộng trong Prompt & Provider Contract ở Task 128**:
   - Không phải sửa lại schema/prompt khi triển khai Ollama (`qwen2.5:7b` / `qwen2.5:3b` / `qwen2.5vl:7b`) ở Task 129.
5. **Đã duyệt danh sách gói Python bổ sung khi triển khai Task 128**:
   - Người dùng đã đồng ý cài đặt các gói bắt buộc phục vụ đa định dạng & OCR offline trên Windows CPU: `rapidocr-onnxruntime`, `pymupdf`, `pdfplumber`, `pypdfium2`, `opencv-python-headless`, `python-docx`, `defusedxml`, và chuyển `httpx` vào runtime `dependencies`.
   - Lưu ý tối giản khi code: ưu tiên dùng `pymupdf` (`fitz`) cho cả đọc PDF text + render ảnh 250–300 DPI nếu đủ chính xác (tránh cài dư `pypdfium2` nếu `pymupdf` đã đảm nhiệm trọn vẹn).
6. **Bộ loại chứng từ seed mặc định**:
   - Chốt seed sẵn đúng 4 loại (`INVOICE`, `PO`, `SO`, `DO`); các loại chứng từ phát sinh thêm người dùng tự cấu hình động trên UI qua `RECON_OCR_DOC_TYPE`.

## Bổ sung kỹ thuật đã chốt trong giai đoạn hoàn thiện (2026-12-09)
7. **Không cài dư `pypdfium2`**: `pymupdf` (`import pymupdf`) đảm nhiệm trọn vẹn cả đọc PDF text-layer lẫn render 250 DPI cho PDF scan mà không gây FutureWarning.
8. **Fuzzy matching tổng quát & độ tin cậy tổng hợp động (không hardcode)**:
   - Chuẩn hóa `_compact_key()` (bỏ dấu tiếng Việt, chữ thường, bỏ khoảng trắng/ký tự phân cách) kết hợp `difflib.SequenceMatcher` (ngưỡng `>= 0.82`, `min_len=6`) áp dụng chung cho nhãn Header & cột Line Items để chịu lỗi OCR ký tự tương đồng mà không hardcode từ lỗi.
   - Độ tin cậy tổng hợp tính động theo công thức `clamp(0.10, 1.00, source_confidence × extraction_confidence - 0.10 × len(errors))` (với ảnh/scan dùng trung bình độ tin cậy ký tự thực tế từ RapidOCR).
9. **UX hoàn thiện theo góp ý UAT**:
   - Thêm thanh tiến trình tức thì `ocr-processing-bar` (`UI-013`) cho thao tác upload/OCR/xử lý ảnh lâu.
   - Thay Zoom in/out trên card tệp chứng từ gốc bằng nút mở rộng toàn màn hình (`ocr-btn-expand-preview` -> `ocr-preview-modal`).
   - Thêm Modal chỉnh sửa toàn bộ Schema Header/Line JSON (`size="lg"`, chiều cao textarea `60vh`) có nút Định dạng JSON và lưu thẳng DB; prompt AI tự động nhúng khối tóm tắt trường mở rộng từ schema mới.
10. **Kiểm tra Schema Drift**:
    - 6/6 bảng mới (`RECON_OCR_DOC_TYPE`, `RECON_OCR_PROVIDER`, `RECON_OCR_PARTNER_HINT`, `RECON_OCR_BATCH`, `RECON_OCR_DOC`, `RECON_OCR_LINE`) đạt **0 drift** trên SQLite live DB (`data/recon_app.db`). Các drift báo trên `RECON_EMAIL_TEMPLATE` / `RECON_REPORT_*` / `RECON_USER_ROLE` là legacy từ các task trước, ngoài phạm vi Task 128.

## Câu hỏi còn mở
- Không có.

- **2026-12-11 (Cập nhật chéo từ Task 1002)**: Bổ sung phân quyền dữ liệu chứng từ `/ocr-documents` theo user (`CREATED_BY` / người duyệt & ủy quyền liên quan / `ADMIN`) tại `app/repo/ocr.py`, `app/services/ocr_studio.py` và các route tải tệp `/download/ocr-doc/*`, `/download/ocr-export/*` (xem `docs/tasks/1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links/`).
