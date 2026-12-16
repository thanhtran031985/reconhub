# 129-ollama-local-llm-provider — Tích hợp Runtime Ollama Local cho OCR Document Studio (Structured JSON, Vision Fallback, Quản lý Model & Local Privacy)

- Mã: `TASK_129_OLLAMA_LOCAL_LLM_PROVIDER`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-09 - Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ - Phụ thuộc: 128 - Nhánh git: `feat/129-ollama-local-llm-provider` Kích hoạt hoàn chỉnh runtime kết nối trực tiếp tới **Ollama Local** (`http://127.0.0.1:11434` hoặc máy chủ Ollama nội bộ trong mạng LAN/VPN) cho **OCR Document Studio** trên nền hợp đồng mở rộng đã thiết kế sẵn từ **Task 128** (`RECON_OCR_PROVIDER.PROVIDER_TYPE = 'OLLAMA_LOCAL'`, `RECON_OCR_DOC_TYPE.OLLAMA_EX

# 129-ollama-local-llm-provider — Tích hợp Runtime Ollama Local cho OCR Document Studio (Structured JSON, Vision Fallback, Quản lý Model & Local Privacy)

- Ngày tạo: 2026-12-09
- Giai đoạn: GĐ5 — Mở rộng & Tự động hóa chứng từ
- Phụ thuộc: 128
- Nhánh git: `feat/129-ollama-local-llm-provider`

## Mục tiêu
Kích hoạt hoàn chỉnh runtime kết nối trực tiếp tới **Ollama Local** (`http://127.0.0.1:11434` hoặc máy chủ Ollama nội bộ trong mạng LAN/VPN) cho **OCR Document Studio** trên nền hợp đồng mở rộng đã thiết kế sẵn từ **Task 128** (`RECON_OCR_PROVIDER.PROVIDER_TYPE = 'OLLAMA_LOCAL'`, `RECON_OCR_DOC_TYPE.OLLAMA_EXTENSION_JSON`, `BuiltOcrPrompt.ollama_request_options`), chạy ổn định trên máy **Windows CPU (không cần GPU CUDA)** với chi phí API bằng 0 và bảo mật dữ liệu nội bộ tuyệt đối:
- **Tách client dùng chung (`app/engine/ollama_client.py`)** qua `httpx` thuần (không cài thêm gói ngoài) để không chỉ OCR Document Studio mà các phân hệ AI tương lai của ReconHub đều tái sử dụng được.
- **Trích xuất chuẩn JSON bằng Structured Outputs (`POST /api/chat` + `format = json_schema`)** và chiến lược 2 tầng tối ưu CPU:
  1. `text_layout_primary`: chạy text-layout (từ parser trực tiếp hoặc `RapidOCR ONNX`) với model text cấu hình động (mặc định gợi ý `qwen2.5:7b` hoặc model nhẹ `qwen2.5:3b` khi thiếu/quá tải), giữ `temperature = 0`, `num_ctx`, `keep_alive`, kèm 1 vòng Self-Correction khi hậu kiểm `Decimal` báo lỗi.
  2. `vision_fallback` / `vision_first`: khi tài liệu là ảnh/PDF scan bị lệch hậu kiểm (hoặc chọn chế độ `VISION`), gửi ảnh trực tiếp (`images: [base64]`) tới model multimodal đã cài (như `qwen2.5vl:7b`) để đối chiếu thị giác.
- **Bảo mật dữ liệu nội bộ (`local_privacy_mode`)**: mặc định chặn tuyệt đối gửi dữ liệu ra Public Internet đối với provider `OLLAMA_LOCAL` (chỉ cho phép loopback `127.0.0.1`/`localhost`/`::1` hoặc LAN/VPN khi Admin bật `ALLOW_PRIVATE_NET`, luôn chặn cloud metadata/link-local qua `ssrf_guard`).
- **Quản lý vòng đời model & tài nguyên RAM/CPU ngay trên UI `/ocr-documents`**: đồng bộ danh sách model đã cài động từ `/api/tags` (không hardcode danh sách model), kiểm tra model đang nạp RAM từ `/api/ps`, kiểm tra khả năng Vision từ `/api/show`, Ping thử kết nối thật, và nút giải phóng RAM (`keep_alive: 0`).

## Phạm vi
1. **Không thay đổi Database Schema (0 Migration)**:
   - Tái sử dụng 100% 6 bảng `RECON_OCR_*` từ Task 128 (`RECON_OCR_PROVIDER`, `RECON_OCR_DOC_TYPE.OLLAMA_EXTENSION_JSON`, `RECON_OCR_DOC.RAW_OCR_JSON`).
2. **Ollama Runtime Client tái sử dụng (`app/engine/ollama_client.py`)**:
   - Dùng `httpx` thuần (đã có trong `pyproject.toml`), không phụ thuộc SDK ngoài.
   - Các hàm/phương thức thuần:
     - `validate_ollama_endpoint(url, *, allow_private_net, local_privacy_mode, resolver)`: kết hợp `app/engine/ssrf_guard.py`; khi `local_privacy_mode=True` chỉ cho phép loopback (`127.0.0.1`, `::1`, `localhost`) hoặc RFC1918/VPN (nếu `allow_private_net=True`), chặn hoàn toàn Public Internet và luôn chặn link-local/metadata (`169.254.169.254`, `fd00:ec2::/32`).
     - `get_version()` (`GET /api/version`), `list_installed_models()` (`GET /api/tags`), `list_running_models()` (`GET /api/ps`), `show_model_info(model)` (`POST /api/show`, tự phát hiện khả năng `vision` và `context_length` động).
     - `chat(model, messages, *, format_schema, options, keep_alive, think)` (`POST /api/chat`, `stream=False`): truyền JSON Schema vào `format` (có fallback an toàn sang `format="json"` nếu server Ollama cũ trả HTTP 400 cho schema), hỗ trợ `images` base64 cho Vision, hỗ trợ `think=False` cho nhóm model suy luận, trả kèm telemetry (`total_duration_ms`, `prompt_eval_count`, `eval_count`).
     - `unload_model(model)` (`POST /api/generate` với `keep_alive=0`) để giải phóng RAM/VRAM chủ động.
   - Phân biệt rõ mã lỗi thân thiện: `OCR_OLLAMA_UNREACHABLE` (dịch vụ Ollama chưa bật/không kết nối được), `OCR_OLLAMA_MODEL_NOT_FOUND` (model chưa tải kèm hướng dẫn `ollama pull <model>`), `OCR_PROVIDER_CALL_FAILED`.
3. **Nâng cấp `OllamaLocalProvider` (`app/engine/ocr_llm.py`) & Pipeline Thực Thi 2 Tầng (`app/services/ocr_studio.py`, `worker/runner.py`)**:
   - Thay thế stub `OllamaLocalProvider` bằng adapter gọi `OllamaRuntimeClient` thật (`CAPABILITIES["runtime_enabled"] = True`).
   - Hỗ trợ đọc toàn bộ tùy chọn từ `BuiltOcrPrompt.ollama_request_options` + `LlmProviderConfig.extra_config` (`keep_alive`, `num_ctx`, `temperature`, `local_privacy_mode`, `auto_lightweight_fallback`, `enable_vision_fallback`, `disable_thinking`).
   - Trong `app/services/ocr_studio.py`:
     - Nâng giới hạn `timeout_sec` của Provider DTO từ `300s` lên `600s` cho tải CPU Windows.
     - Tuần tự hóa gọi `OLLAMA_LOCAL` bằng khóa nhẹ (`threading.Lock`) trong worker/service để chống 2 request chạy đồng thời làm tràn RAM 16GB trên máy CPU Windows.
     - Thực thi chiến lược `text_layout_primary` → Self-Correction 1 vòng → (nếu vẫn `NEEDS_REVIEW` trên ảnh/PDF scan & bật `enable_vision_fallback` & model vision đã cài) tự chạy vòng **Vision Fallback** với ảnh gốc; hoặc `vision_first` khi cấu hình yêu cầu.
     - Nếu Ollama chưa bật hoặc model lỗi: fallback an toàn sang `Offline Rule` kèm cảnh báo rõ ràng (không làm mất chứng từ upload).
     - Lưu telemetry Ollama (`model_used`, `mode_used`, `duration_ms`, `prompt_tokens`, `eval_tokens`, `used_vision_fallback`, `local_privacy_mode`) vào `RAW_OCR_JSON`.
     - Thêm service RBAC (`@requires_menu("ocr_documents")` + `_require_admin`): `inspect_ollama_runtime(ctx, provider_id_or_url)` (trả version, danh sách model đã cài, model đang nạp RAM) và `unload_ollama_model(ctx, provider_id, model_name)` (kèm `RECON_AUDIT_LOG`).
4. **Nâng cấp giao diện `/ocr-documents` (`app/ui/pages/ocr_documents.py`, `app/ui/assets/ocr_documents.js`, `app/ui/assets/custom.css`)**:
   - **Tab 3 — Cấu hình Multi-LLM Provider**:
     - Khi `Loại Provider = OLLAMA_LOCAL`: tự điền `Base URL` mặc định `http://127.0.0.1:11434` nếu trống; hiển thị khối **Điều khiển Ollama Local Runtime**:
       - Nút **Đồng bộ Model Ollama** (`ocr-btn-ollama-sync-models`, bật thanh tiến trình `ocr-processing-bar` theo `UI-013`) nạp động danh sách model đã cài vào Select chọn nhanh (`ocr-pv-ollama-installed-select`) + hiển thị badge trạng thái dịch vụ (phiên bản, số model đã cài, model đang nạp RAM & dung lượng).
       - Nút **Giải phóng RAM** (`ocr-btn-ollama-unload`) cho model đang nạp trong `/api/ps`.
       - Khối cấu hình gọn chuẩn token (`.rh-inline-switch-cell` theo `UI-008`, nhãn sạch theo `UI-007`): `local_privacy_mode` (mặc định bật), `enable_vision_fallback`, `auto_lightweight_fallback`, `keep_alive` (`10m` / `5m` / `0` / `-1`).
     - Nút **Ping thử kết nối**: kiểm tra kết nối thật + kiểm tra model đang chọn có sẵn trong `/api/tags` + kiểm tra khả năng Vision qua `/api/show` nếu chọn `VISION`.
   - **Tab 2 — Loại chứng từ**:
     - Cập nhật khối `"Cấu hình thực thi Ollama Local"` (thêm `lightweight_text_model`, `strategy`, `keep_alive` để điều chỉnh đủ mọi tham số trong `OLLAMA_EXTENSION_JSON` mà không cần sửa JSON tay).
   - **Tab 1 — Quét & Duyệt chứng từ**:
     - Hiển thị badge gọn model & thời gian xử lý Ollama trên khung chi tiết chứng từ (`Ollama: <model> · <giây>s`, gắn nhãn nếu dùng Vision Fallback).
     - Thanh tiến trình `ocr-processing-bar` (`UI-013`) hiện trạng thái rõ khi đang chạy Ollama Local.
5. **Kiểm thử Unit + Integration (Mock HTTP & Optional Live Ollama) + Full-Action Playwright E2E**:
   - Unit tests 100% deterministic bằng `httpx.MockTransport` (không yêu cầu cài Ollama thật trên CI).
   - Test tích hợp tùy chọn (`@pytest.mark.ollama` tự skip nếu `OLLAMA_LIVE_TEST_URL` không cấu hình).
   - Playwright E2E (`tests/e2e/test_ocr_documents_e2e.py`) kiểm tra toàn bộ action mới của Ollama với mock Ollama HTTP server chạy tại loopback (`http://127.0.0.1:<ephemeral_port>`) + đo `requestAnimationFrame < 1500 ms` + persist qua F5.

## Ngoài phạm vi
- Không tự động tải/cài đặt bộ cài `ollama.exe` lên máy Windows của người dùng (người dùng cài Ollama chuẩn của hãng).
- Không kéo (`ollama pull`) model hàng GB đồng bộ trong request web Dash gây nghẽn trình duyệt; nếu thiếu model, hệ thống hiển thị rõ tên model thiếu và lệnh `ollama pull <model>` để Admin chạy chủ động.
- Không huấn luyện / fine-tune (LoRA/GGUF quantization) model.
- Không ghi dữ liệu vào Oracle UAT/PROD.

## Thiết kế
- Phong cách Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`), 100% design token (hỗ trợ Sáng/Tối, phải xanh `test_dark_mode73.py`).
- Kế thừa trực tiếp bố cục 3 tab đã hoàn thiện ở `/ocr-documents` (Task 128), tuân thủ nghiêm ngặt `UI-001`, `UI-007`, `UI-008`, `UI-010`, `UI-011`, `UI-012`, `UI-013`, `API-001`.

## Spec liên quan
- `docs/tasks/128-ocr-document-studio/task.md` (hợp đồng schema, Prompt Engine và Provider interface đã thiết kế sẵn)
- `docs/specs/04_storage_temp_audit.md` (chính sách dữ liệu tạm & audit log)
- `docs/specs/05_services_pages.md` (quy ước `ServiceResult`, RBAC, menu)

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/ocr_llm.py` & `app/engine/ocr_prompt.py` (Task 128): `BaseLLMProvider`, `BuiltOcrPrompt`, `OllamaExtensionConfig`, `extract_with_self_correction`.
  - `app/engine/ssrf_guard.py`: chính sách kiểm soát loopback (`allow_loopback_for_test` / `allow_private_net`) và chặn tuyệt đối link-local / cloud metadata.
  - `app/services/ocr_studio.py` & `app/ui/pages/ocr_documents.py`: CRUD Provider mã hóa Fernet, nút `Ping thử kết nối`, thanh tiến trình tức thì `ocr-processing-bar` (`UI-013`), worker chạy nền (`worker/runner.py`).
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Ollama Native REST API (`/api/chat`, `/api/tags`, `/api/ps`, `/api/show`)** | Cài đặt 1-click trên Windows (native app + service), chạy tốt GGUF lượng tử hóa trên CPU/RAM phổ thông, hỗ trợ trực tiếp Structured Outputs (`format: <json_schema>`), Vision (`images`), quản lý bộ nhớ (`keep_alive`) và kiểm kê model động (`/api/tags`, `/api/ps`) | Không tối ưu xử lý đồng thời tải cao như server GPU chuyên dụng; cold-start trên CPU mất thời gian nạp model nếu `keep_alive` quá ngắn | **Chọn làm runtime chuẩn**: dùng `httpx` gọi trực tiếp Native API (`/api/chat`, `/api/tags`, `/api/ps`, `/api/show`, `keep_alive`), không cài SDK ngoài; khóa concurrency = 1 trên CPU Windows |
| **vLLM (`vllm serve` — OpenAI Compatible)** | Thông lượng cao nhất trên GPU Linux (PagedAttention, continuous batching), hỗ trợ Outlines structured output mạnh | Không hỗ trợ native Windows (cần Linux/WSL2), backend CPU hướng tới Xeon/EPYC server và không tối ưu GGUF 4-bit trên RAM máy desktop | Không chọn làm mặc định cho máy dev/Windows nội bộ; vẫn tương thích sẵn nếu doanh nghiệp triển khai server vLLM riêng thông qua `OPENAI_COMPATIBLE` của Task 128 |
| **llama.cpp (`llama-server`) / LM Studio** | Hiệu năng CPU AVX2/AVX-512 gốc và GBNF grammar cực chặt ở mức token logits; nhẹ, chạy native trên Windows | Tự quản lý file `.gguf` và tham số CLI thủ công (`-t`, `-c`, `-m`), không có API quản lý vòng đời nhiều model đồng thời (`/api/tags`, `/api/ps`, `keep_alive`) tiện bằng Ollama | Kế thừa ý tưởng kiểm soát `num_ctx` & JSON Schema grammar (vốn Ollama chạy `llama.cpp` bên dưới); server `llama-server`/LM Studio vẫn cắm được qua `OPENAI_COMPATIBLE` |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/engine/ollama_client.py` (`OllamaRuntimeClient`, `OllamaEndpointPolicy`, `OllamaModelInfo`, `OllamaChatMetrics`): lớp client chuẩn cho toàn ReconHub, không dính nghiệp vụ OCR; các phân hệ tương lai (AI SQL Assistant, Report Copilot, Giải thích lệch đối soát) chỉ cần import và gọi lại.
    - Chính sách kiểm soát `local_privacy_mode` tích hợp trực tiếp trên nền `app/engine/ssrf_guard.py`.
  - **Chống hardcode**:
    - Danh sách model khả dụng đọc động từ `GET /api/tags`, trạng thái RAM đọc động từ `GET /api/ps`, khả năng Vision & giới hạn context đọc động từ `POST /api/show` — không hardcode danh sách model hay tên model Vision cố định.
    - Tham số `primary_text_model`, `lightweight_text_model`, `vision_fallback_model`, `strategy`, `num_ctx`, `keep_alive`, `temperature` lấy hoàn toàn từ cấu hình DB (`RECON_OCR_PROVIDER` + `RECON_OCR_DOC_TYPE.OLLAMA_EXTENSION_JSON`).
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Đường dẫn chuẩn REST của Ollama (`/api/version`, `/api/tags`, `/api/ps`, `/api/show`, `/api/chat`, `/api/generate`) và cổng mặc định gợi ý `http://127.0.0.1:11434` (người dùng ghi đè tự do qua `BASE_URL`) — đây là chuẩn giao thức chính thức của Ollama server.

## Quyết định kiến trúc
1. **Không thêm dependency mới**: dùng `httpx` thuần đã có trong `pyproject.toml` để gọi Ollama Native REST API, giảm rủi ro xung đột thư viện và kiểm soát hoàn toàn SSRF + timeout + secret redaction.
2. **Không thay đổi DB Schema (0 Migration)**: tận dụng toàn bộ `RECON_OCR_PROVIDER` (`PROVIDER_TYPE='OLLAMA_LOCAL'`, `EXTRA_CONFIG_JSON`, `ALLOW_PRIVATE_NET`) và `RECON_OCR_DOC_TYPE.OLLAMA_EXTENSION_JSON` đã xây ở Task 128.
3. **Bảo mật 2 lớp cho Ollama (`SSRF Guard` + `Local Privacy Mode`)**:
   - Khi `local_privacy_mode=True` (mặc định): chỉ chấp nhận loopback (`127.0.0.1`/`::1`/`localhost`) hoặc mạng riêng LAN/VPN (khi `allow_private_net=True`); **từ chối mọi IP công cộng (Public Internet)** để bảo đảm dữ liệu chứng từ không thoát ra ngoài.
   - Luôn chặn link-local / cloud metadata (`169.254.169.254`, `fe80::/10`, `fd00:ec2::/32`) và `follow_redirects=False`.
4. **Chiến lược thực thi 2 tầng & Bảo vệ CPU/RAM Windows**:
   - Mặc định `text_layout_primary` (`RapidOCR` + Text LLM + 1 vòng Self-Correction) → chỉ kích hoạt `Vision Fallback` trên ảnh/PDF scan khi vẫn còn lỗi hậu kiểm `Decimal` và model vision đã cài.
   - Khóa concurrency = 1 cho các lời gọi `OLLAMA_LOCAL` trong tiến trình app/worker để tránh OOM khi nhiều file trong lô chạy cùng lúc trên máy CPU Windows.
   - Luôn fallback an toàn sang `Offline Rule` kèm cảnh báo rõ ràng nếu Ollama ngừng chạy.

## Các bước
### Bước 1 — Ollama Runtime Client dùng chung (`app/engine/ollama_client.py`) & Chính sách Local Privacy
- Làm:
  - Bổ sung mã lỗi `OCR_OLLAMA_UNREACHABLE`, `OCR_OLLAMA_MODEL_NOT_FOUND` trong `app/schemas/errors.py`.
  - Xây dựng `app/engine/ollama_client.py` (`OllamaRuntimeClient`, `validate_ollama_endpoint`, `get_version`, `list_installed_models`, `list_running_models`, `show_model_info`, `chat` có Structured Outputs `format` + fallback `"json"` + `images` Vision + `think` + telemetry, `unload_model`).
- Test viết trước: `tests/unit/test_ollama_client.py` (mock `httpx.MockTransport` cho `/api/version`, `/api/tags`, `/api/ps`, `/api/show`, `/api/chat` text & vision, fallback schema 400 -> `"json"`, `unload_model`, `local_privacy_mode` chặn Public IP & cho phép loopback/LAN có kiểm soát, chặn cloud metadata `169.254.169.254`, xử lý timeout/connect error/model chưa cài).
- Kiểm tra: `uv run pytest tests/unit/test_ollama_client.py -q`.

### Bước 2 — Kích hoạt `OllamaLocalProvider` (`app/engine/ocr_llm.py`) & Chiến lược 2 tầng trong Service/Worker (`app/services/ocr_studio.py`)
- Làm:
  - Thay stub `OllamaLocalProvider` bằng runtime thật gọi `OllamaRuntimeClient` (cả `extract` lẫn `ping` thật kèm kiểm tra model đã cài & năng lực Vision).
  - Nâng trần `timeout_sec` trong `app/schemas/ocr.py` từ `300` lên `600`.
  - Cập nhật `app/services/ocr_studio.py`:
    - Khóa tuần tự hóa `OLLAMA_LOCAL` (`threading.Lock`) chống OOM trên Windows CPU.
    - Nối đủ chiến lược `text_layout_primary` (+ `auto_lightweight_fallback` + `vision_fallback`) và `vision_first`; lưu `ollama_metrics` vào `RAW_OCR_JSON`.
    - Thêm 2 service RBAC Admin: `inspect_ollama_runtime` và `unload_ollama_model` (có `RECON_AUDIT_LOG`).
- Test viết trước: mở rộng `tests/unit/test_ocr_llm_providers.py` và `tests/unit/test_ocr_service.py` (mock HTTP Ollama thật: trích xuất thành công, Self-Correction 1 vòng sửa lệch tiền, Vision Fallback khi text còn lệch, fallback Offline Rule khi Ollama tắt, kiểm quyền RBAC cho inspect/unload + audit log).
- Kiểm tra: `uv run pytest tests/unit/test_ocr_llm_providers.py tests/unit/test_ocr_service.py -q`.

### Bước 3 — Nâng cấp Giao diện `/ocr-documents` (Điều khiển Ollama Runtime, Đồng bộ Model động, Giải phóng RAM & Telemetry)
- Làm:
  - Tab 3 (`app/ui/pages/ocr_documents.py`): khối điều khiển Ollama Local Runtime (hiện tự động khi chọn `OLLAMA_LOCAL`), nút **Đồng bộ Model Ollama** + dropdown chọn model đã cài từ `/api/tags` + trạng thái `/api/version` & `/api/ps` + nút **Giải phóng RAM** + các Switch `local_privacy_mode`, `enable_vision_fallback`, `auto_lightweight_fallback` (`.rh-inline-switch-cell`), ô `keep_alive`; cập nhật nút `Ping thử kết nối` hiển thị kết quả thật.
  - Tab 2: hoàn thiện cấu hình `lightweight_text_model`, `strategy`, `keep_alive` trên form loại chứng từ (đổi tiêu đề bỏ nhãn chờ Task 129).
  - Tab 1: hiển thị badge gọn model & thời gian chạy Ollama trên khung duyệt Side-by-Side; đảm bảo `ocr-processing-bar` (`UI-013`) bật tức thì khi đồng bộ model hoặc quét bằng Ollama.
  - Cập nhật `app/ui/assets/ocr_documents.js` (bật/tắt thanh tiến trình cho nút đồng bộ/unload/ping mới) và `app/ui/assets/custom.css` (100% design token).
- Test viết trước: cập nhật `tests/unit/test_page_ocr_documents.py` + `tests/unit/test_dark_mode73.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_ocr_documents.py tests/unit/test_dark_mode73.py -q`.

### Bước 4 — Kiểm thử Full-Action Playwright E2E với Mock Ollama Local Server & Chốt chất lượng
- Làm:
  - Bổ sung kịch bản Ollama Local vào `tests/e2e/test_ocr_documents_e2e.py` dùng mock HTTP Ollama server chạy ngay tại loopback `127.0.0.1:<port>`:
    - Tạo/lưu Provider `OLLAMA_LOCAL`, bấm **Đồng bộ Model Ollama** → chọn model từ dropdown động → bấm **Ping thử kết nối** (xanh thật) → bấm **Giải phóng RAM** → reload F5 xác minh lưu bền vững.
    - Quét 1 chứng từ bằng Provider `OLLAMA_LOCAL` ở Tab 1 → xác nhận trích xuất thành công, hiện badge model & thời gian chạy, thanh tiến trình tự ẩn sạch, không treo main thread (`requestAnimationFrame < 1500 ms`), 1440×900 & 1366×768 Light/Dark, 0 lỗi console/page/HTTP ≥ 400.
  - Thêm test tích hợp live tùy chọn (`@pytest.mark.ollama`, tự skip khi chưa cấu hình `OLLAMA_LIVE_TEST_URL`) để người dùng có thể test trực tiếp với Ollama thật trên máy Windows.
- Kiểm tra: `uv run pytest tests/e2e/test_ocr_documents_e2e.py -q`, `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, `ponytail-review`.

## Chấp nhận khi
- [ ] `app/engine/ollama_client.py` hoạt động độc lập, tái sử dụng được cho các module khác trong ReconHub, hỗ trợ `/api/version`, `/api/tags`, `/api/ps`, `/api/show`, `/api/chat` (Structured Outputs `format` + Vision `images` + `keep_alive` + `num_ctx`), và `unload_model` mà không cài thêm package ngoài.
- [ ] `OllamaLocalProvider` thực thi thật trên `http://127.0.0.1:11434` (hoặc máy chủ LAN/VPN được Admin cho phép), bảo đảm `local_privacy_mode` chặn hoàn toàn Public Internet và `ssrf_guard` luôn chặn cloud metadata/link-local.
- [ ] Hỗ trợ đầy đủ chiến lược 2 tầng (`text_layout_primary` + Self-Correction 1 vòng + tùy chọn `vision_fallback` / `auto_lightweight_fallback`, và `vision_first`), khóa tuần tự hóa chống tràn RAM CPU Windows, và fallback an toàn sang `Offline Rule` khi Ollama chưa chạy.
- [ ] Giao diện `/ocr-documents` cho phép đồng bộ danh sách model động từ Ollama, xem trạng thái RAM/VRAM (`/api/ps`), Ping thử thật, giải phóng RAM, cấu hình đủ tham số Ollama trên Provider & DocType, có thanh tiến trình tức thì (`UI-013`), và hiển thị telemetry model/thời gian trên chứng từ.
- [ ] Playwright E2E đã bấm thử **100% component có action** (gồm toàn bộ nút mới của Ollama) với mock Ollama loopback server, main-thread `requestAnimationFrame < 1500 ms`, persist qua F5, 1440×900 & 1366×768 Light/Dark, 0 lỗi console/page/HTTP ≥ 400.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` (OCR + Dark Mode + Data Model), `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check` xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.

### Data Model Impact
- [x] Task không thay đổi database schema (tái sử dụng nguyên vẹn 6 bảng `RECON_OCR_*` từ Task 128).

## Câu hỏi mở
- Có cần thêm tùy chọn bật/tắt tự động gọi `POST /api/pull` ngay từ UI Dash (chạy qua worker nền), hay chỉ hiển thị lệnh `ollama pull <model>` cho Admin chạy chủ động trên máy chủ Windows? (Đề xuất mặc định: chỉ hiển thị lệnh `ollama pull <model>` để kiểm soát băng thông & ổ đĩa an toàn trên máy nội bộ.)
