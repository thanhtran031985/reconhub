# Kế hoạch — 126-visual-webhook-payload-mapper

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages; đặt component tái sử dụng trong app/ui/components/.
- UI-007: Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung 1 dòng, không ghi VD:, tên biến hay hằng số kỹ thuật.
- UI-008: Canh giữa hàng dọc bằng .rh-inline-switch-cell cho Checkbox/Switch đứng cùng hàng với TextInput/Select có nhãn.
- UI-010: Khóa chiều cao hàng CSS Grid bằng grid-template-rows: minmax(0, 1fr) + min-height: 0 xuyên suốt và kiểm thử thực tế scrollHeight > clientHeight & scrollTop > 0 cho từng cột cuộn độc lập ở 1366×768.
- API-001: Giữ nguyên vẹn mẫu payload người dùng đã cấu hình; không tự chèn, xóa hay ghi đè khóa khi đồng bộ 2 chiều Trực quan <-> Mã JSON.

Pre-implementation checks:
- Không thay đổi DB schema (tái sử dụng nguyên vẹn PAYLOAD_MODE = "CUSTOM_JSON" và PAYLOAD_TEMPLATE trên RECON_WEBHOOK_SUBSCRIPTION).
- Không đặt ID hậu tố "-body" cho container bên trong dmc.Modal (tránh xung đột slot nội bộ Mantine v8), không dùng c="dark", không viết hex cứng, không emoji hay dấu chấm than.
- Mọi node DOM sinh bởi webhook_payload_mapper.js phải tạo bằng document.createElement + textContent / .value (0 innerHTML, 0 eval) để chống XSS tuyệt đối.

Planned regression guards:
- Unit test round-trip 2 chiều (Tree <-> CUSTOM_JSON AST) cho Adaptive Card lồng sâu, mảng, String nội suy nhiều biến, Raw Typed + fallback và chuỗi chứa ký tự đặc biệt (", \n, <script>, {{...}} lồng nhau).
- Unit test lọc khóa nhạy cảm (SENSITIVE_AUDIT_TOKENS) trên cây trường nguồn và kiểm tra RBAC (@requires_menu("integrations")).
- Unit guard quét static: UI-001, UI-007, UI-008, test_dark_mode73.py, không chứa innerHTML / eval trong webhook_payload_mapper.js.
- Playwright E2E thật kiểm chứng Drag & Drop từ Cột trái vào Cột giữa, Nhập từ JSON mẫu đối tác, 3 cột cuộn dọc độc lập (UI-010) ở 1440×900 & 1366×768 (Sáng/Tối).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  + app/engine/webhook_payload.py (Task 123 & 125): parser JSON AST an toàn (_preprocess_template_to_json_ast, _parse_placeholder_expr, validate_payload_template, transform_outbound_payload, build_sample_preview_envelope).
  + app/engine/webhook_events.py & app/services/webhook_outbound.py (Task 125): danh mục sự kiện động list_available_webhook_events, gợi ý biến get_event_variable_hints, che bí mật SENSITIVE_AUDIT_TOKENS.
  + app/ui/assets/mail_drag_drop.js & app/ui/assets/mail_studio.css (Task 124): pattern vanilla JS HTML5 Drag & Drop + chèn {{token}} tại con trỏ đồng bộ qua dash_clientside.set_props và lưới 3 cột cuộn độc lập đạt chuẩn UI-010.
- Chuẩn ngành / Big Tech tham chiếu:
  + n8n Data Mapping & Make.com Mapping Panel: bố cục 3 cột chuẩn (Cây dữ liệu nguồn có kiểu & tìm kiếm | Bộ dựng JSON đích 2 chế độ Trực quan <-> Mã JSON | Live Rendered Preview), hỗ trợ kéo thả lẫn nút chèn nhanh +.
  + Zapier / Workato / AWS EventBridge Input Transformer: "Import from Sample JSON" tự dựng cây đích từ JSON mẫu của đối tác, tách rõ String Interpolation và Raw Typed (giữ nguyên số/boolean/null/object) có fallback mặc định.
  + Microsoft Teams Workflows (Adaptive Card v1.4) & Slack Block Kit: Preset 1-click chuẩn sản xuất tự điền trường theo sự kiện đang chọn.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: tái sử dụng trực tiếp _preprocess_template_to_json_ast, _parse_placeholder_expr, transform_outbound_payload (app/engine/webhook_payload.py), SENSITIVE_AUDIT_TOKENS (app/core/audit.py), list_available_webhook_events & preview_outbound_payload (app/services/webhook_outbound.py); tách UI thành app/ui/components/webhook_payload_mapper.py để integrations.py chỉ thêm ~45 dòng.
- Scale & tải thực tế: thao tác kéo thả/chỉnh sửa cây JSON chạy 100% ở client (0 round-trip mạng mỗi ký tự), chỉ gọi server render Live Preview chính thống sau debounce 250ms; giới hạn kích thước mẫu (<= 16384 ký tự) & độ sâu lồng tối đa (<= 12 cấp) chống payload độc hại làm treo trình duyệt/worker.
- Security & RBAC: kiểm quyền server-side @requires_menu("integrations") cho ngữ cảnh Mapper & Preview, require_admin khi lưu Subscription; lọc khóa nhạy cảm trên cây nguồn; 0 eval / 0 innerHTML / 0 regex động từ người dùng.
```

---

## Bước 1 — Engine Biến đổi 2 chiều (Source Tree, AST ↔ Visual Tree, Presets & Partner Sample Import)
- **File tạo mới**: `app/engine/webhook_payload_mapper.py` (hàm thuần)
  - `extract_source_field_tree(envelope)`: sinh cây trường nguồn đệ quy (`path`, `key`, `value_type`, `sample_preview`, `token_string`, `token_raw`, `children`), bỏ qua key bắt đầu `_` hoặc chứa token thuộc `SENSITIVE_AUDIT_TOKENS`.
  - `parse_template_to_mapper_tree(template_text)` & `compile_mapper_tree_to_template(tree_node)`: biên dịch 2 chiều giữa cây trực quan (`object`, `array`, `string`, `raw_expr` + `fallback`, `number`, `boolean`, `null`) và chuỗi `CUSTOM_JSON` AST dùng lại `_preprocess_template_to_json_ast` & `_parse_placeholder_expr`, bảo toàn thứ tự khóa và ngữ nghĩa 100%.
  - `import_partner_sample_json(sample_json_text)`: phân tích JSON mẫu đối tác thành cây trực quan (giới hạn `<= MAX_PAYLOAD_TEMPLATE_CHARS` và độ sâu `<= 12` cấp).
  - `get_mapper_presets(event_type)` & `build_mapper_preset_template(preset_key, event_type)`: 3 Preset 1-click thích ứng ngữ cảnh sự kiện (*MS Teams Workflows Adaptive Card v1.4*, *Slack Block Kit*, *ERP / API JSON phẳng*).
- **Test viết trước**: `tests/unit/test_webhook_payload_mapper.py`
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_payload_mapper.py -q`

---

## Bước 2 — Service Context & Preview API cho Visual Mapper (RBAC Server-side)
- **File sửa**: `app/services/webhook_outbound.py`
  - Thêm `@service` + `@requires_menu("integrations")` `get_webhook_mapper_context(ctx, *, sample_event_type="INGEST_COMPLETED", payload_template=None)`: trả `sample_event_type`, `source_tree`, `presets` (kèm `template` và `tree`), `initial_tree` (hoặc `parse_error` tiếng Việt thân thiện nếu template hiện tại đang gõ dở), `preview_json` và `preview_error` (sinh từ `transform_outbound_payload`).
  - Tái sử dụng `preview_outbound_payload` & `list_available_webhook_events` sẵn có.
- **Test viết trước**: mở rộng `tests/unit/test_webhook_outbound_service.py`
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_outbound_service.py tests/unit/test_webhook_payload_mapper.py -q`

---

## Bước 3 — Component Modal 3 cột, Vanilla JS Drag & Drop và Token CSS (`UI-007`, `UI-008`, `UI-010`)
- **File tạo mới**:
  - `app/ui/components/webhook_payload_mapper.py`
  - `app/ui/assets/webhook_payload_mapper.js`
  - `app/ui/assets/webhook_payload_mapper.css`
- **File sửa**: `app/ui/pages/integrations.py`
- **Test viết trước**: tạo `tests/unit/test_webhook_payload_mapper_ui.py` & mở rộng `tests/unit/test_page_integrations.py`
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_payload_mapper_ui.py tests/unit/test_page_integrations.py tests/unit/test_dark_mode73.py -q`

---

## Bước 4 — Playwright E2E Kéo thả thật (Sáng/Tối `1440×900` & `1366×768`) & Kiểm định Đóng Task
- **File tạo mới**: `tests/e2e/test_webhook_payload_mapper_e2e.py`
- **Lệnh kiểm tra cuối**: `uv run poe lint`, `uv run poe typecheck`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ unit tests liên quan + `tests/e2e/test_webhook_payload_mapper_e2e.py`, và audit `ponytail-review` đạt `Verdict: Ship.`
