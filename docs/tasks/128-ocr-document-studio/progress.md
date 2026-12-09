# Tiến độ — 128-ocr-document-studio

Trạng thái: ✅ Hoàn thành (5/5 bước + toàn bộ cải tiến UAT: thanh tiến trình tức thì `UI-013`, mở rộng chứng từ toàn màn hình, Modal sửa Schema JSON, fuzzy matching tổng quát không hardcode & điểm tin cậy tổng hợp động; 173 unit tests + 2 Playwright E2E 100%-action + Security 6/6 + Schema Manifest + Memory Check xanh; `ponytail-review: Verdict: Ship.`).

## Bảng theo dõi bước
| Bước | Nội dung | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | Schema DB (6 bảng), Migration `0034_ocr_document_studio`, Document Type Registry (`INVOICE`/`PO`/`SO`/`DO`/Custom) & Prompt Extension (Ollama Task 129) | ✅ | 6 bảng `RECON_OCR_*`, manifest 81 bảng / 101 quan hệ / 132 sự kiện; 16/16 unit test xanh |
| 2 | Engine đa định dạng Offline-First (XML TT78/XXE, Excel/CSV, DOCX, PDF Text, RapidOCR ONNX CPU) & Validator `Decimal` | ✅ | 9/9 unit test xanh gồm RapidOCR CPU thật trên Windows |
| 3 | Multi-LLM Provider (`OPENAI_COMPATIBLE`, `GEMINI`, `ANTHROPIC`, Stub `OLLAMA_LOCAL`) & Self-Correction Loop | ✅ | 10/10 unit test xanh với `httpx.MockTransport` + SSRF guard |
| 4 | Service Layer (`ocr_studio.py`), Repo (`ocr.py`), RBAC, Fernet, Audit, Flask Download Routes, Worker & Xuất Excel / Đẩy Dataset | ✅ | 5/5 unit test service xanh + đồng bộ đếm 81 bảng cho Data Model |
| 5 | Giao diện `/ocr-documents` (3 Tab + Side-by-Side Review + Tabulator JS + Token CSS) & Full-Action Playwright E2E | ✅ | 21/21 unit + dark-mode test xanh; 100%-action Playwright E2E xanh (1440×900 & 1366×768, Sáng/Tối, F5 persistence) |
