# Tiến độ — 129-ollama-local-llm-provider

Trạng thái: 🔄 Hoàn tất 4/4 bước + tối ưu CPU Windows (`compact_system_prompt`, `strip_schema_descriptions`, `num_ctx` động, gợi ý `Timeout=300s`) + chip tổng thời gian & Modal `Step 1..N` + nhận dạng tiếng Việt có dấu thật từ ảnh/PDF scan (`RapidOCR Detection + AsterNet v1.0 ONNX`, MIT License, CLI `download-ocr-vi-model`) (`71 passed` unit/dark-mode + Playwright E2E 100%-action + Security 6/6 + `ponytail-review: Verdict: Ship.`; sẵn sàng đóng task khi người dùng xác nhận).

## Bảng theo dõi bước
| Bước | Nội dung | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | Ollama Runtime Client dùng chung (`app/engine/ollama_client.py`) & Local Privacy Policy | ✅ | `/api/version`, `/api/tags`, `/api/ps`, `/api/show`, `/api/chat` (JSON Schema + fallback `"json"` + Vision + `think=False` + telemetry), `unload_model`, Local Privacy chặn Public IP; 4/4 unit test xanh |
| 2 | Kích hoạt `OllamaLocalProvider`, chiến lược 2 tầng (`text_layout_primary` / `vision_fallback`), khóa chống OOM & Service inspect/unload | ✅ | Khóa `_OLLAMA_EXEC_LOCK`, nâng trần `timeout_sec=600`, `inspect_ollama_runtime` + `unload_ollama_model` (RBAC Admin + Audit), gỡ FK an toàn khi xóa Provider lịch sử; 20/20 unit test xanh |
| 3 | Nâng cấp UI `/ocr-documents` (đồng bộ model động, trạng thái RAM `/api/ps`, giải phóng RAM, cấu hình Ollama trên Tab 2/Tab 3 & badge telemetry Tab 1) | ✅ | 100% design token, thanh tiến trình tức thì `UI-013`, đồng bộ state form `API-001`; 21/21 UI & Dark Mode test xanh |
| 4 | Full-Action Playwright E2E với Mock Ollama server, optional live test (`@pytest.mark.ollama`) & kiểm tra chất lượng (`ponytail-review`) | ✅ | `test_ocr_documents_e2e.py` xanh (`1 passed`), `mypy` 0 lỗi (269 files), `ruff` 0 lỗi, `security-check` 6/6, `memory-check` & `schema-introspect --check` xanh, `ponytail-review: Verdict: Ship.` |
