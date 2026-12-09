# Quyết định kỹ thuật — 129-ollama-local-llm-provider

## Đề xuất chốt trước khi triển khai (2026-12-09)
1. **Không cài thêm thư viện ngoài**: tái sử dụng `httpx` đã có sẵn trong `pyproject.toml` để xây dựng `app/engine/ollama_client.py` dùng chung toàn hệ thống ReconHub.
2. **Không đổi Database Schema (0 Migration)**: sử dụng trực tiếp cột `PROVIDER_TYPE='OLLAMA_LOCAL'`, `EXTRA_CONFIG_JSON`, `ALLOW_PRIVATE_NET` trên `RECON_OCR_PROVIDER` và `OLLAMA_EXTENSION_JSON` trên `RECON_OCR_DOC_TYPE` đã chuẩn bị sẵn từ Task 128.
3. **Bảo mật 2 lớp (`SSRF Guard` + `Local Privacy Mode`)**: mặc định chặn tuyệt đối gọi IP Public Internet đối với `OLLAMA_LOCAL` (chỉ chấp nhận loopback `127.0.0.1`/`localhost`/`::1`, hoặc mạng LAN/VPN khi Admin bật `ALLOW_PRIVATE_NET`), luôn chặn link-local và cloud metadata (`169.254.169.254`).
4. **Không hardcode danh sách model hay model Vision**: đồng bộ động từ `GET /api/tags`, kiểm tra RAM thực tế từ `GET /api/ps`, và nhận diện năng lực Vision từ `POST /api/show`.
5. **Chống tràn RAM trên máy CPU Windows**: tuần tự hóa các lời gọi `OLLAMA_LOCAL` bằng khóa concurrency = 1 và nâng trần timeout Provider lên `600s`.
6. **Tối ưu hiệu năng CPU Windows thực tế (đã benchmark live trên `qwen2.5:3b` 100% CPU)**:
   - Sinh `compact_system_prompt` giảm `system_prompt` cho Ollama từ `9,332` → `1,342` ký tự (-85.6%), rút gọn `description`/`title` khỏi JSON Schema grammar (`strip_schema_descriptions`), và tự co `num_ctx` theo kích thước chứng từ (tối thiểu `3072`, không vượt trần cấu hình).
   - Tự gợi ý `Timeout = 300s` trên Tab 3 khi chọn loại Provider `OLLAMA_LOCAL` (khi giá trị hiện tại `<= 60s`).
   - Kết quả đo live với `qwen2.5:3b` trên `samples/ocr/04_hoa_don_scan.pdf`: `AUTO_OK`, `doc_no=00001589`, `total_amount=3795000`, `lines=3`, `0` lỗi, `prompt_tokens=887`, `eval_tokens=293`.
7. **Nhận dạng tiếng Việt có dấu thật trên ảnh/PDF scan (`Phương án 1`, 0 package mới)**:
   - Kết hợp `RapidOCR Detection` (`ch_PP-OCRv4_det_infer.onnx`) với bộ nhận dạng tiếng Việt chuyên dụng **AsterNet v1.0 ONNX** (`asterxlabs/asternet-vietnamese-ocr`, **MIT License**, `40.76 MB`, 227 ký tự tiếng Việt Unicode NFC) chạy thuần trên `onnxruntime` CPU sẵn có (không cần PyTorch).
   - Model lưu ngoài git tại `storage/ocr_models/asternet/` (hoặc cấu hình động qua `RECON_OCR_VI_MODEL_DIR`), tải 1 lần bằng lệnh `uv run python -m app.cli download-ocr-vi-model`; tự fallback êm sang RapidOCR mặc định nếu máy chưa tải model.

## Câu hỏi mở
- Không có (đã chốt ngày 2026-12-09: khi thiếu model trên Ollama, chỉ hiển thị rõ tên model thiếu kèm lệnh `ollama pull <model>` để Admin chủ động tải, không kéo model hàng GB trực tiếp từ UI web).
