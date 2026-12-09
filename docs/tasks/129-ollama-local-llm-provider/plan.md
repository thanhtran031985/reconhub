# Implementation Plan — 129-ollama-local-llm-provider

> Đã được người dùng duyệt ngày 2026-12-09.

## 1. Tra cứu bài học, Đối chiếu Benchmark 2 chiều & Kiểm soát Ponytail

```text
Applicable lessons:
- UI-001 (High): Không import trực tiếp giữa các module trang Dash trong app/ui/pages/.
- UI-007 (Medium): Tiêu đề nhãn ô nhập ngắn gọn 1 dòng ở 1366×768, không chứa "VD:", tên khóa JSON hay hằng số trong ngoặc.
- UI-008 (Medium): Bọc mọi dmc.Switch đứng cùng hàng với TextInput/NumberInput/Select có label bằng .rh-inline-switch-cell.
- UI-010 (High): Giữ minmax(0, 1fr) và min-height: 0; không dùng selector .mantine-Tabs-panel[data-active].
- UI-011 (High): Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB, đồng bộ row_version, xác minh persist qua F5 (page.reload()).
- UI-012 (High): Không thêm node lặp lớn vào layoutHashes; kiểm kê và bấm thử 100% component có action trong Playwright E2E kèm requestAnimationFrame < 1500 ms + hết .dash-spinner.
- UI-013 (High): Mọi tác vụ xử lý lâu (Đồng bộ Model Ollama, Ping, Quét bằng Ollama, Giải phóng RAM) đều kích hoạt thanh tiến trình tức thì ocr-processing-bar và tắt sạch ở cả nhánh thành công lẫn lỗi.
- API-001 (High): Bảo toàn headers/options người dùng cấu hình và đồng bộ state đang nhập trên form trước khi Ping / Đồng bộ.

Pre-implementation checks:
- 0 thay đổi Database Schema (tái sử dụng nguyên vẹn 6 bảng RECON_OCR_* từ Task 128).
- 0 cài thêm package Python ngoài (dùng httpx thuần đã có trong pyproject.toml).
- Bảo mật 2 lớp cho Ollama: khi local_privacy_mode = True (mặc định), chỉ chấp nhận loopback (127.0.0.1, ::1, localhost) hoặc mạng nội bộ LAN/VPN (khi Admin bật ALLOW_PRIVATE_NET), chặn tuyệt đối Public Internet; luôn chặn link-local / cloud metadata (169.254.169.254, fd00:ec2::/32) và follow_redirects=False.
- Khóa tuần tự hóa OLLAMA_LOCAL (concurrency = 1) để tránh tràn RAM 16GB trên máy CPU Windows khi lô nhiều chứng từ chạy song song.
- Khi thiếu model trên Ollama: chỉ báo rõ tên model thiếu kèm lệnh `ollama pull <model>` để Admin tải chủ động.

Planned regression guards:
- tests/unit/test_ollama_client.py: mock HTTP cho /api/version, /api/tags, /api/ps, /api/show, /api/chat (text + vision + fallback schema 400 -> "json" + think=False), unload_model, Local Privacy Mode & SSRF guard, lỗi unreachable / model not found.
- tests/unit/test_ocr_llm_providers.py & tests/unit/test_ocr_service.py: OllamaLocalProvider thật (extract + ping), Self-Correction 1 vòng, chiến lược 2 tầng (text_layout_primary + auto_lightweight_fallback + vision_fallback, vision_first), fallback Offline Rule, RBAC inspect/unload + audit log.
- tests/unit/test_page_ocr_documents.py & tests/unit/test_dark_mode73.py: bố cục Tab 1/2/3 mới, nhãn sạch, token 100%.
- tests/e2e/test_ocr_documents_e2e.py: full-action 100% kèm mock Ollama loopback server (1440×900 & 1366×768, Sáng/Tối, F5 persistence, rAF < 1500 ms).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/engine/ocr_llm.py & app/engine/ocr_prompt.py (Task 128): BaseLLMProvider, BuiltOcrPrompt, OllamaExtensionConfig, extract_with_self_correction.
  - app/engine/ssrf_guard.py: kiểm soát loopback / RFC1918 và chặn link-local / cloud metadata.
  - app/services/ocr_studio.py & app/ui/pages/ocr_documents.py: CRUD Provider mã hóa Fernet, Ping thử, thanh tiến trình ocr-processing-bar (UI-013), worker/runner.py.
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Ollama Native REST API | Native Windows 1-click, GGUF tốt trên CPU/RAM phổ thông, Structured Outputs format JSON Schema, Vision images, keep_alive, /api/tags & /api/ps | Không tối ưu concurrent cao bằng GPU server; cold-start CPU cần timeout dài hơn | Chọn làm runtime chuẩn qua httpx thuần, đồng bộ model động, khóa concurrency=1 trên CPU Windows |
  | vLLM (vllm serve) | Thông lượng GPU Linux cao nhất, Outlines structured output mạnh | Không hỗ trợ native Windows (cần Linux/WSL2), không tối ưu GGUF 4-bit trên RAM PC | Không chọn làm local Windows runtime; server GPU Linux vẫn nối qua OPENAI_COMPATIBLE |
  | llama.cpp (llama-server) / LM Studio | Hiệu năng CPU AVX2/AVX-512 gốc, GBNF grammar cực chặt | Quản lý file .gguf và cờ CLI thủ công, thiếu API quản lý vòng đời nhiều model như Ollama | Thừa hưởng ép JSON Schema + num_ctx (Ollama dùng llama.cpp bên dưới); tương thích OPENAI_COMPATIBLE |
- Thiết kế tái sử dụng & chống hardcode:
  - Tách riêng app/engine/ollama_client.py (OllamaRuntimeClient) độc lập với OCR để các phân hệ AI tương lai tái sử dụng.
  - Không hardcode danh sách model hay tên model Vision: đọc động từ /api/tags, /api/ps, /api/show; mọi tham số model/strategy/num_ctx/keep_alive lấy từ DB.
  - Điểm cố định duy nhất: đường dẫn chuẩn REST API của Ollama (/api/version, /api/tags, /api/ps, /api/show, /api/chat, /api/generate) và URL gợi ý mặc định http://127.0.0.1:11434 (người dùng tự do ghi đè).

Ponytail design checks (Lean / Scale / Security):
- Reuse helpers sẵn có: app/engine/ssrf_guard.py, app/core/crypto.py, app/core/audit.py, app/engine/ocr_prompt.py.
- Scale & tải thực tế: 0 N+1 query, khóa tuần tự hóa OLLAMA_LOCAL chống OOM CPU Windows, timeout max 600s, không thêm node lặp lớn vào layoutHashes.
- Security & RBAC: @requires_menu("ocr_documents") + _require_admin cho inspect_ollama_runtime & unload_ollama_model + RECON_AUDIT_LOG; Local Privacy Mode chặn Public Internet; che sạch secret khỏi lỗi/log.
```

## 2. Kế hoạch 4 bước triển khai

### Bước 1 — Ollama Runtime Client dùng chung (`app/engine/ollama_client.py`) & Local Privacy Policy
- `app/schemas/errors.py`: thêm `OCR_OLLAMA_UNREACHABLE`, `OCR_OLLAMA_MODEL_NOT_FOUND`.
- `app/engine/ollama_client.py`: `validate_ollama_endpoint`, `OllamaRuntimeClient` (`/api/version`, `/api/tags`, `/api/ps`, `/api/show`, `/api/chat` + Structured Outputs + Vision + fallback `"json"` + `think` + telemetry, `unload_model`).
- Test trước: `tests/unit/test_ollama_client.py`.

### Bước 2 — Kích hoạt `OllamaLocalProvider` & Pipeline 2 tầng trong Service/Worker
- `app/schemas/ocr.py`: nâng trần `timeout_sec` từ `300` lên `600`.
- `app/engine/ocr_llm.py`: thay stub `OllamaLocalProvider` bằng runtime thật gọi `OllamaRuntimeClient` (`extract` + `ping` thật + telemetry cuối cùng).
- `app/services/ocr_studio.py`: khóa tuần tự hóa `OLLAMA_LOCAL`, chiến lược `text_layout_primary` (+ `auto_lightweight_fallback` + `vision_fallback`) và `vision_first`, fallback an toàn sang `Offline Rule`, lưu `ollama_metrics` vào `RAW_OCR_JSON`, thêm `inspect_ollama_runtime` & `unload_ollama_model` (RBAC Admin + Audit).
- Test trước: mở rộng `tests/unit/test_ocr_llm_providers.py` & `tests/unit/test_ocr_service.py`.

### Bước 3 — Nâng cấp giao diện `/ocr-documents`
- `app/ui/pages/ocr_documents.py`, `app/ui/assets/ocr_documents.js`, `app/ui/assets/custom.css`:
  - Tab 3: khối điều khiển **Ollama Local Runtime** (Đồng bộ Model động, trạng thái `/api/version` & `/api/ps`, Giải phóng RAM, Switch `local_privacy_mode` / `enable_vision_fallback` / `auto_lightweight_fallback`, `keep_alive`, Ping thật).
  - Tab 2: hoàn thiện cấu hình `lightweight_text_model`, `strategy`, `keep_alive`.
  - Tab 1: hiển thị badge gọn model & thời gian chạy Ollama + `ocr-processing-bar` (`UI-013`).
- Test trước: cập nhật `tests/unit/test_page_ocr_documents.py` & `tests/unit/test_dark_mode73.py`.

### Bước 4 — Full-Action Playwright E2E với Mock Ollama Loopback Server & Chốt chất lượng
- `tests/e2e/test_ocr_documents_e2e.py`: bổ sung kịch bản full-action Ollama với mock HTTP server tại `127.0.0.1:<port>` (đồng bộ model, chọn model, ping thật, giải phóng RAM, lưu & F5, quét chứng từ bằng Ollama, rAF `< 1500 ms`, Light/Dark 1440×900 & 1366×768).
- Optional live test `@pytest.mark.ollama` (tự skip nếu thiếu `OLLAMA_LIVE_TEST_URL`).
- Xác nhận xanh: `typecheck`, `lint`, `security-check`, `memory-check`, `schema-introspect --check`, toàn bộ suite OCR + Dark Mode + E2E, và `ponytail-review: Verdict: Ship.`.
