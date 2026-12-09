# Checklist kiểm thử — 129-ollama-local-llm-provider

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 129 (chức năng, giao diện full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | `OllamaRuntimeClient` kiểm tra phiên bản, danh sách model (`/api/tags`), model đang nạp (`/api/ps`), thông tin chi tiết (`/api/show`) | Trả đúng danh sách model động kèm kích thước, quantization, dung lượng RAM và cờ `supports_vision` (không hardcode tên model) | ✅ |
| **TC-FN-02** | `OllamaRuntimeClient.chat` với Structured Outputs (`format = json_schema`) và chế độ Vision (`images: [base64]`) | Gửi đúng payload chuẩn Ollama `/api/chat`, `stream=False`, `options.temperature`, `options.num_ctx`, `keep_alive`; trả JSON đã parse + telemetry | ✅ |
| **TC-FN-03** | Fallback `format = "json"` khi Ollama phiên bản cũ trả HTTP 400 cho JSON Schema phức tạp | Tự động thử lại 1 lần với `format = "json"` và vẫn parse đúng JSON trả về | ✅ |
| **TC-FN-04** | `OllamaLocalProvider.extract` & `ping` qua `BaseLLMProvider` | `ping()` xác nhận dịch vụ sống + model đã cài + kiểm năng lực Vision nếu `VISION`; `extract()` chạy đủ Self-Correction tối đa 1 vòng | ✅ |
| **TC-FN-05** | Chiến lược 2 tầng trong `ocr_studio.py` (`text_layout_primary` + `vision_fallback` + `auto_lightweight_fallback` + `vision_first`) | Text-layout chạy trước; khi lệch hậu kiểm trên ảnh/PDF scan & bật `vision_fallback` & model vision đã cài → tự gọi Vision Fallback và cải thiện kết quả `AUTO_OK` | ✅ |
| **TC-FN-06** | Fallback an toàn khi Ollama chưa khởi động hoặc model chưa tải | Báo mã lỗi rõ ràng (`OCR_OLLAMA_UNREACHABLE` / `OCR_OLLAMA_MODEL_NOT_FOUND` kèm lệnh `ollama pull <model>`) và fallback sang `Offline Rule` không mất chứng từ | ✅ |
| **TC-FN-07** | Giải phóng RAM (`unload_ollama_model`) & lưu `ollama_metrics` vào `RAW_OCR_JSON` | Gửi `keep_alive: 0`, ghi `RECON_AUDIT_LOG`, chứng từ lưu đủ model/mode/thời gian chạy/token | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi action cũ của `/ocr-documents` (Task 128) và toàn bộ action mới của Ollama Local (Task 129) phải được bấm thử thật trong `tests/e2e/test_ocr_documents_e2e.py` kèm đo `requestAnimationFrame < 1500 ms` + hết `.dash-spinner`.

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Tab 3 — Chọn loại `OLLAMA_LOCAL` | Đổi `ocr-pv-type` sang `OLLAMA_LOCAL` | Tự gợi ý Base URL `http://127.0.0.1:11434` nếu trống; hiện khối điều khiển Ollama Local Runtime; ẩn gọn khi chuyển sang Cloud Provider khác | ✅ |
| **TC-UI-02** | Tab 3 — Đồng bộ Model Ollama | Bấm `ocr-btn-ollama-sync-models` | Bật thanh tiến trình `ocr-processing-bar` (`UI-013`) rồi tự ẩn; hiển thị phiên bản Ollama, danh sách model động vào `ocr-pv-ollama-installed-select` và trạng thái `/api/ps` | ✅ |
| **TC-UI-03** | Tab 3 — Chọn Model & Cấu hình Ollama | Chọn `ocr-pv-ollama-installed-select`, bật/tắt `ocr-pv-ollama-privacy`, `ocr-pv-ollama-vision-fallback`, `ocr-pv-ollama-lightweight-fallback`, sửa `ocr-pv-ollama-keep-alive`, bấm `ocr-btn-save-provider` | Cập nhật `ocr-pv-model-name`, lưu xuống DB (`EXTRA_CONFIG_JSON`), xác minh bền vững qua F5 `page.reload()` | ✅ |
| **TC-UI-04** | Tab 3 — Ping thật & Giải phóng RAM | Bấm `ocr-btn-ping-provider`, bấm `ocr-btn-ollama-unload` | Ping trả trạng thái kết nối thật (không còn thông báo chờ Task 129); Unload gửi `keep_alive: 0` và cập nhật lại trạng thái RAM `/api/ps` | ✅ |
| **TC-UI-05** | Tab 2 — Cấu hình Ollama theo Loại chứng từ | Sửa `ocr-dt-ollama-text-model`, `ocr-dt-ollama-light-model`, `ocr-dt-ollama-vision-model`, `ocr-dt-ollama-strategy`, `ocr-dt-ollama-num-ctx`, `ocr-dt-ollama-keep-alive`, `ocr-dt-ollama-privacy` → `ocr-btn-save-doctype` | Lưu bền vững vào `OLLAMA_EXTENSION_JSON` qua F5; `ocr-btn-preview-prompt` phản ánh đúng cấu hình mới | ✅ |
| **TC-UI-06** | Tab 1 — Quét chứng từ bằng Ollama Local & Modal thời gian xử lý | Chọn Provider `OLLAMA_LOCAL` trên `ocr-upload-provider` → upload chứng từ qua `ocr-upload-files` → bấm chip tổng thời gian `ocr-btn-open-trace-modal` | Bật & ẩn sạch `ocr-processing-bar`, hiện badge `Ollama: <model> · <giây>s` + chip `Tổng: X.XXs`, bấm vào mở Modal `ocr-trace-modal` hiển thị từng `Step 1, Step 2...` kèm thời gian & tỉ trọng `%`, không tràn ngang ở 1440×900 & 1366×768 (Sáng/Tối) | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | 0 lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | 0 lỗi mypy | ✅ |
| **TC-REG-03** | `uv run pytest tests/unit/test_ollama_client.py tests/unit/test_ocr_*.py tests/unit/test_page_ocr_documents.py tests/unit/test_dark_mode73.py -q` | Toàn bộ suite xanh | ✅ |
| **TC-REG-04** | `uv run pytest tests/e2e/test_ocr_documents_e2e.py -q` | 100% action cũ & mới xanh, `rAF < 1500 ms`, F5 persistence | ✅ |
| **TC-REG-05** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest giữ nguyên (0 schema drift) & memory check xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Chính sách `Local Privacy Mode` & `SSRF Guard` | Khi `local_privacy_mode=True` chặn 100% IP Public Internet (vd `8.8.8.8`, `api.openai.com`); luôn chặn link-local/cloud metadata (`169.254.169.254`, `fd00:ec2::/32`); chặn `file://`, redirect | ✅ |
| **TC-SEC-03** | Phân quyền RBAC & Audit Log | `inspect_ollama_runtime` và `unload_ollama_model` yêu cầu quyền `ADMIN` + menu `ocr_documents`; `unload_ollama_model` ghi `RECON_AUDIT_LOG`; không lộ headers/secret trong log hay UI | ✅ |
