# 126-visual-webhook-payload-mapper — Trình thiết kế Mapping kéo thả Field → JSON (Visual Webhook Payload Mapper)

- Mã: `TASK_126_VISUAL_WEBHOOK_PAYLOAD_MAPPER`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-08 - Giai đoạn: GĐ3 - Phụ thuộc: 123, 125 - Nhánh git: feat/126-visual-webhook-payload-mapper Xây dựng **Trình thiết kế Mapping kéo thả Field → JSON (Visual Webhook Payload Mapper)** theo phong cách n8n / Make cho Outbound Webhook trên màn hình `/integrations`, giúp quản trị viên không cần gõ tay JSON vẫn dựng được các payload phức tạp (MS Teams Workflows Adaptive Card, Slack Block Kit, ERP/REST Gateway) bằng thao tác kéo thả 

# 126-visual-webhook-payload-mapper — Trình thiết kế Mapping kéo thả Field → JSON (Visual Webhook Payload Mapper)

- Ngày tạo: 2026-12-08
- Giai đoạn: GĐ3
- Phụ thuộc: 123, 125
- Nhánh git: feat/126-visual-webhook-payload-mapper

## Mục tiêu
Xây dựng **Trình thiết kế Mapping kéo thả Field → JSON (Visual Webhook Payload Mapper)** theo phong cách n8n / Make cho Outbound Webhook trên màn hình `/integrations`, giúp quản trị viên không cần gõ tay JSON vẫn dựng được các payload phức tạp (MS Teams Workflows Adaptive Card, Slack Block Kit, ERP/REST Gateway) bằng thao tác kéo thả trực quan, đồng bộ 2 chiều hoàn toàn với chuỗi `PAYLOAD_TEMPLATE` (`CUSTOM_JSON`) hiện có.

## Phạm vi
- Xây dựng module hàm thuần `app/engine/webhook_payload_mapper.py`:
  - Trích xuất cây dữ liệu nguồn (`extract_source_field_tree`) từ gói sự kiện mẫu của Task 125 (`build_sample_preview_envelope`) kèm kiểu dữ liệu (`string`, `number`, `boolean`, `null`, `object`, `array`), giá trị mẫu rút gọn an toàn (lọc bỏ khóa nhạy cảm theo `SENSITIVE_AUDIT_TOKENS`) và cú pháp chèn nhanh `{{...}}`.
  - Biên dịch 2 chiều **Cây trực quan (Mapper Tree) ↔ Mẫu `CUSTOM_JSON` AST** (`parse_template_to_mapper_tree` & `compile_mapper_tree_to_template`), tái sử dụng trực tiếp `_preprocess_template_to_json_ast` & `_parse_placeholder_expr` từ `app/engine/webhook_payload.py`, hỗ trợ đầy đủ `String` (nội suy nhiều biến), `Raw Typed` (giữ nguyên kiểu số/boolean/null/object/array + `fallback`), `Object` lồng sâu, `Array` (ví dụ mảng `attachments` / `body` của MS Teams Adaptive Card), và `Number`/`Boolean`/`Null` tĩnh.
  - Bộ **Preset 1-click** tự thích ứng theo sự kiện đang chọn (*MS Teams Workflows Adaptive Card v1.4*, *Slack Block Kit*, *ERP / API JSON phẳng*) và chức năng **Nhập từ JSON mẫu đối tác** (dán JSON thuần từ hệ thống đích → tự dựng thành cây trực quan để kéo thả field nguồn vào).
- Mở rộng `app/services/webhook_outbound.py`:
  - Bổ sung `@service` + `@requires_menu("integrations")` `get_webhook_mapper_context(ctx, *, sample_event_type, payload_template)` trả cây dữ liệu nguồn, danh mục sự kiện mẫu (tái sử dụng `list_available_webhook_events`), bộ Preset theo sự kiện, cây khởi tạo (nếu template hợp lệ) và Live Preview sinh từ chính `transform_outbound_payload`.
  - Tái sử dụng trực tiếp `preview_outbound_payload` để xác thực cú pháp AST & render Live Preview chuẩn 100% với runtime thật.
- Xây dựng component độc lập `app/ui/components/webhook_payload_mapper.py` + `app/ui/assets/webhook_payload_mapper.js` + `app/ui/assets/webhook_payload_mapper.css` và nối vào Tab **Outbound Webhooks** trong `app/ui/pages/integrations.py`:
  - Nút **"Thiết kế kéo thả JSON"** nằm ngay tại khu vực `CUSTOM_JSON` (`ig-out-row-payload-tpl`), mở Modal 3 cột cuộn dọc độc lập chuẩn `UI-010`:
    1. **Cột trái — Cây dữ liệu nguồn**: chọn sự kiện mẫu (Domain Event hoặc `AUDIT.*`), ô tìm kiếm nhanh theo tên/đường dẫn, hiển thị cây trường kèm huy hiệu kiểu dữ liệu & giá trị mẫu; hỗ trợ cả kéo thả (HTML5 Drag & Drop) lẫn bấm nút chèn nhanh `+`.
    2. **Cột giữa — Khu vực thiết kế JSON đích (2 chế độ đồng bộ 2 chiều: Trực quan ↔ Mã JSON)**: JSON Tree Builder (thêm/xóa/đổi tên key, đổi kiểu `String` / `Raw Typed` / `Object` / `Array` / hằng tĩnh, thả field nguồn thẳng vào ô giá trị hoặc đặt `fallback`), thanh **Preset 1-click** & nút **Nhập từ JSON mẫu đối tác**, đồng bộ 2 chiều với tab **Mã JSON** (giữ nguyên vẹn mẫu người dùng đã cấu hình theo `API-001`).
    3. **Cột phải — Xem trước trực tiếp (Live Preview)**: tự động render JSON đầu ra thực tế từ engine Python `transform_outbound_payload` ngay khi kéo thả/chỉnh sửa, hiển thị lỗi cú pháp tiếng Việt rõ ràng nếu có và nút **Sao chép JSON**.
  - Nút **Áp dụng vào mẫu JSON** đồng bộ chuỗi `CUSTOM_JSON` vào ô `ig-out-payload-template` trên form Outbound Webhook (vẫn kiểm quyền Admin ở server-side khi Lưu đăng ký).

## Ngoài phạm vi
- Không thay đổi database schema (tái sử dụng nguyên vẹn `PAYLOAD_MODE = "CUSTOM_JSON"` và `PAYLOAD_TEMPLATE` trên `RECON_WEBHOOK_SUBSCRIPTION`).
- Không hỗ trợ biểu thức thực thi code (`eval`, JS expression, vòng lặp/điều kiện lập trình phức tạp) bên trong template để đảm bảo an toàn tuyệt đối chống SSTI / JSON Injection.
- Không gọi mạng gửi thử tới đích bên ngoài ngay trong trình thiết kế Mapping (việc gửi thử vẫn dùng nút **Ping thử** có chống SSRF trên `/integrations`).

## Thiết kế
- `designs/reference/preview-fluent.html` (Fluent Compact + Master–Detail trên `/integrations`)
- `app/ui/assets/mail_studio.css` (pattern 3 cột cuộn dọc độc lập `UI-010` của Mail Template Studio V2)
- `docs/DESIGN_SYSTEM.md`

## Spec liên quan
- `docs/specs/06_security_ops.md`
- `docs/tasks/123-outbound-webhooks/task.md`
- `docs/tasks/124-mail-studio-v2/task.md`
- `docs/tasks/125-universal-webhook-bus/task.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/webhook_payload.py` (Task 123 & 125): đã có parser AST JSON an toàn (`_preprocess_template_to_json_ast`, `_parse_placeholder_expr`, `validate_payload_template`, `transform_outbound_payload`, `build_sample_preview_envelope`) — nguồn sự thật duy nhất khi thực thi.
  - `app/engine/webhook_events.py` & `app/services/webhook_outbound.py` (Task 125): đã có `list_available_webhook_events`, `get_event_variable_hints`, `SENSITIVE_AUDIT_TOKENS` (từ `app/core/audit.py`).
  - `app/ui/assets/mail_drag_drop.js` & `app/ui/assets/mail_studio.css` (Task 124): đã xác minh pattern vanilla JS HTML5 Drag & Drop + chèn `{{token}}` tại vị trí con trỏ đồng bộ qua `window.dash_clientside.set_props` và bố cục CSS Grid 3 cột `grid-template-rows: minmax(0, 1fr)` cuộn dọc độc lập đạt chuẩn `UI-010` ở `1366×768` & `1440×900`.
- **Chuẩn ngành / Big Tech tham chiếu**:
  - **n8n Data Mapping & Make.com Mapping Panel**: bố cục 3 cột chuẩn công nghiệp — *Input Schema Tree* (trái, kéo thả + tìm kiếm + kiểu dữ liệu) | *Target Payload Builder* (giữa, hỗ trợ cả trực quan và mã nguồn) | *Live Rendered Output* (phải, phản hồi tức thì), hỗ trợ cả kéo thả lẫn click chèn nhanh.
  - **Zapier / Workato / AWS EventBridge Input Transformer**: nhập JSON mẫu đối tác ("Import from Sample JSON") để tự dựng khung cây đích thay vì gõ từng key, tách rõ `String Interpolation` và `Raw Typed Value` có `fallback` để bảo toàn kiểu dữ liệu số/boolean/null/object trong JSON.
  - **Microsoft Teams Workflows (Adaptive Card v1.4) & Slack Block Kit Builder**: cung cấp sẵn mẫu Preset chuẩn sản xuất để quản trị viên chỉ cần kéo thả điều chỉnh trường mà không cần nhớ cấu trúc lồng sâu (`attachments[].content.body[]`).

## Quyết định kiến trúc
- **Không đổi DB schema & Single Source of Truth bằng Python AST**:
  - Toàn bộ cây trực quan luôn biên dịch 2 chiều sang chuỗi `PAYLOAD_TEMPLATE` chuẩn `CUSTOM_JSON` và ngược lại. Khi nhấn **Áp dụng vào mẫu JSON** hoặc chạy **Live Preview**, máy chủ dùng đúng `validate_payload_template` + `transform_outbound_payload` hiện có → đảm bảo 100% bản xem trước khớp chính xác dữ liệu gửi đi thực tế.
- **Tách riêng Component UI để giữ `integrations.py` gọn nhẹ (`UI-001` & Ponytail Lean)**:
  - Đặt toàn bộ layout/callback trình thiết kế trong `app/ui/components/webhook_payload_mapper.py`, JS tương tác kéo thả trong `app/ui/assets/webhook_payload_mapper.js` và style token-only trong `app/ui/assets/webhook_payload_mapper.css`. File `app/ui/pages/integrations.py` chỉ gắn nút mở Modal + kết nối dữ liệu với `ig-out-payload-template` (~40–50 dòng).
- **Clientside Tree Editor mượt + Server-side Authoritative Preview (chống giật lag & chống XSS)**:
  - Tương tác kéo thả, sửa key, đổi kiểu, thêm/xóa node lồng sâu, tìm kiếm cây nguồn và chuyển đổi nhanh Trực quan ↔ Mã JSON chạy ngay trên client bằng vanilla JS (tạo DOM bằng `document.createElement` + `textContent`/`.value`, tuyệt đối không dùng `innerHTML` để chống XSS), sau đó đẩy chuỗi `CUSTOM_JSON` qua `dash_clientside.set_props` với debounce `250ms` để server render Live Preview chính thống bằng Python AST.
- **Bảo toàn nguyên vẹn mẫu người dùng (`API-001`)**:
  - Khi người dùng đang ở tab **Mã JSON** và gõ tay một mẫu hợp lệ (hoặc mở Modal từ mẫu có sẵn), hệ thống tuyệt đối không tự chèn/xóa/ghi đè trường; chỉ khi người dùng chủ động sửa trên cây trực quan, chọn Preset hoặc xác nhận Nhập JSON mẫu thì chuỗi `CUSTOM_JSON` mới cập nhật tương ứng.

## Các bước
### Bước 1 — Engine Biến đổi 2 chiều (Source Tree, AST ↔ Visual Tree, Presets & Partner Sample Import)
- Làm:
  - Tạo `app/engine/webhook_payload_mapper.py` (hàm thuần, tái sử dụng `_preprocess_template_to_json_ast`, `_parse_placeholder_expr`, `validate_payload_template` từ `app/engine/webhook_payload.py` và `SENSITIVE_AUDIT_TOKENS` từ `app/core/audit.py`):
    - `extract_source_field_tree(envelope)` sinh cây trường nguồn đệ quy có đường dẫn, kiểu dữ liệu, giá trị mẫu rút gọn an toàn và cú pháp `{{...}}`.
    - `parse_template_to_mapper_tree(template_text)` & `compile_mapper_tree_to_template(tree_node)` hỗ trợ đầy đủ `object`, `array`, `string`, `raw_expr` (kèm `fallback`), `number`, `boolean`, `null` và bảo toàn thứ tự khóa, tương thích hoàn toàn với JSON lồng sâu (Adaptive Card, Slack Block Kit) và các mẫu `CUSTOM_JSON` phức tạp.
    - `import_partner_sample_json(sample_json_text)` phân tích JSON mẫu của đối tác (chặn kích thước quá `MAX_PAYLOAD_TEMPLATE_CHARS`, chặn độ sâu lồng quá giới hạn) thành cây trực quan sẵn sàng kéo thả.
    - `get_mapper_presets(event_type)` & `build_mapper_preset_template(preset_key, event_type)` cho 3 Preset 1-click (`TEAMS_ADAPTIVE_CARD`, `SLACK_BLOCK_KIT`, `ERP_FLAT_JSON`) thích ứng theo từng sự kiện Domain & `AUDIT.*`.
- Test viết trước: tạo `tests/unit/test_webhook_payload_mapper.py` kiểm chứng round-trip 2 chiều (`parse -> compile -> transform_outbound_payload` giữ nguyên 100% ngữ nghĩa kể cả chuỗi có dấu ngoặc kép/xuống dòng, `Raw Typed` + `fallback`, JSON lồng sâu & mảng Adaptive Card), lọc khóa nhạy cảm trong cây nguồn, kiểm tra cả 3 Preset trên mọi sự kiện đều pass `validate_payload_template` & `transform_outbound_payload`, và chặn JSON mẫu lỗi/quá cỡ/quá sâu.
- Kiểm tra: `uv run pytest tests/unit/test_webhook_payload_mapper.py -q` → xanh 100%.

### Bước 2 — Service Context & Preview API cho Visual Mapper (RBAC Server-side)
- Làm:
  - Cập nhật `app/services/webhook_outbound.py`:
    - Bổ sung `@service` + `@requires_menu("integrations")` `get_webhook_mapper_context(ctx, *, sample_event_type="INGEST_COMPLETED", payload_template=None)` trả cây trường nguồn, danh sách Preset kèm template mẫu, cây khởi tạo (nếu `payload_template` hợp lệ hoặc trả thông báo lỗi thân thiện không làm sập UI nếu template đang gõ dở), và Live Preview đầu ra từ `transform_outbound_payload`.
    - Tái sử dụng `preview_outbound_payload` & `list_available_webhook_events` sẵn có (0 trùng lặp logic, 0 truy vấn thừa).
- Test viết trước: mở rộng `tests/unit/test_webhook_outbound_service.py` kiểm chứng RBAC (user không có quyền `integrations` bị từ chối), `get_webhook_mapper_context` cho cả `REPORT_EXPORT_READY`, `RECON_RUN_COMPLETED`, `AUDIT.USER.CREATE_USER`, template hợp lệ lẫn template đang gõ lỗi cú pháp, và đảm bảo 0 trường nhạy cảm lọt vào cây nguồn hay preview.
- Kiểm tra: `uv run pytest tests/unit/test_webhook_outbound_service.py tests/unit/test_webhook_payload_mapper.py -q` → xanh 100%.

### Bước 3 — Component Modal 3 cột, Vanilla JS Drag & Drop và Token CSS (`UI-007`, `UI-008`, `UI-010`)
- Làm:
  - Tạo `app/ui/components/webhook_payload_mapper.py`:
    - Dựng Modal 3 cột cuộn dọc độc lập (không đặt ID hậu tố `-body` bên trong `dmc.Modal`, không dùng `c="dark"`, nhãn sạch 1 dòng chuẩn `UI-007`, công tắc/checkbox chuẩn `UI-008`, không emoji/dấu `.`).
    - Cột trái: `dmc.Select` chọn sự kiện mẫu + ô tìm kiếm tức thì + container cây nguồn (`#wpm-source-tree-host`).
    - Cột giữa: thanh **Preset 1-click** (*MS Teams Adaptive Card*, *Slack Block Kit*, *ERP JSON phẳng*) + nút **Nhập từ JSON mẫu đối tác** (popover/sub-panel dán JSON) + chuyển đổi 2 chế độ **Trực quan** (`#wpm-tree-editor-host`) ↔ **Mã JSON** (`#wpm-raw-json-input`).
    - Cột phải: Live Preview JSON (`#wpm-live-preview-pre`), hộp báo lỗi cú pháp rõ ràng (`#wpm-preview-error`), nút **Sao chép JSON** và thanh chân Modal có **Hủy** / **Áp dụng vào mẫu JSON**.
  - Tạo `app/ui/assets/webhook_payload_mapper.js`:
    - Render cây nguồn & cây đích bằng `document.createElement` + `textContent`/`.value` (0 `innerHTML` chống XSS).
    - HTML5 Drag & Drop từ bất kỳ trường nào ở Cột trái thả thẳng vào ô giá trị của key đích ở Cột giữa (nếu node đang là `Raw Typed` thì tự gán `var_path` & gợi ý `fallback` theo kiểu dữ liệu; nếu là `String` thì chèn `{{path}}` ngay tại vị trí con trỏ), hỗ trợ thêm nút `+` chèn nhanh vào ô đang focus.
    - Đồng bộ 2 chiều tức thì giữa Cây Trực quan ↔ Mã JSON (biên dịch an toàn, bảo toàn chuỗi người dùng ở tab Mã JSON theo `API-001`), gửi mẫu về Dash Store (`wpm-sync-template-store`) với debounce `250ms` để server render Live Preview chính thống.
  - Tạo `app/ui/assets/webhook_payload_mapper.css`:
    - Chỉ dùng token từ `tokens.css` & `--mantine-*` (hỗ trợ hoàn chỉnh Sáng/Tối, 0 hex cứng).
    - Khóa khung lưới 3 cột `grid-template-rows: minmax(0, 1fr)` và `min-height: 0` xuyên suốt từ container Modal tới 3 vùng cuộn độc lập (chuẩn `UI-010`).
  - Nối gọn vào `app/ui/pages/integrations.py`: thêm nút **"Thiết kế kéo thả JSON"** ngay trên khu vực `ig-out-row-payload-tpl` (chỉ hiện khi `PAYLOAD_MODE == "CUSTOM_JSON"`), mở Modal nạp từ `ig-out-payload-template` + sự kiện đang chọn trên form, và khi bấm **Áp dụng vào mẫu JSON** sẽ cập nhật ngược vào `ig-out-payload-template` (không tự ý lưu DB cho tới khi Admin nhấn **Lưu đăng ký**).
- Test viết trước: tạo `tests/unit/test_webhook_payload_mapper_ui.py` và mở rộng `tests/unit/test_page_integrations.py` (guard `UI-001`, `UI-007`, `UI-008`, kiểm tra không có `c="dark"` / hex cứng / `innerHTML` trong JS / dấu `.`, kiểm tra callback mở Modal, đổi sự kiện mẫu, áp dụng template ngược vào `ig-out-payload-template`, và kiểm tra `test_dark_mode73.py`).
- Kiểm tra: `uv run pytest tests/unit/test_webhook_payload_mapper_ui.py tests/unit/test_page_integrations.py tests/unit/test_dark_mode73.py -q` → xanh 100%.

### Bước 4 — Playwright E2E Kéo thả thật, Sáng/Tối `1440×900` & `1366×768` + Kiểm định Đóng Task
- Làm:
  - Tạo `tests/e2e/test_webhook_payload_mapper_e2e.py` chạy trên trình duyệt Chromium thật ở cả `1440×900` và `1366×768` (Sáng & Tối):
    - Mở `/integrations` → Tab Outbound Webhooks → chọn chế độ `CUSTOM_JSON` → nhấn **"Thiết kế kéo thả JSON"**.
    - Chọn sự kiện mẫu `REPORT_EXPORT_READY` và `AUDIT.USER.CREATE_USER`, kiểm tra tìm kiếm trên cây nguồn Cột trái.
    - Chọn Preset **MS Teams Adaptive Card**, sau đó thực hiện **Drag & Drop thật** (`drag_to` / HTML5 drag events) một trường từ Cột trái thả vào ô giá trị ở Cột giữa → xác nhận Live Preview ở Cột phải cập nhật đúng giá trị mẫu thực tế.
    - Thử chức năng **Nhập từ JSON mẫu đối tác** (dán JSON lồng sâu + mảng) → xác nhận cây trực quan tự dựng đủ node và chuyển đổi 2 chiều Trực quan ↔ Mã JSON không mất dữ liệu (`API-001`).
    - Kiểm chứng 3 cột cuộn dọc độc lập đạt chuẩn `UI-010` (`scrollHeight > clientHeight`, `scrollTop > 0`, không tràn viewport, không cắt chữ) ở `1366×768`.
    - Nhấn **Áp dụng vào mẫu JSON** → đóng Modal → xác nhận `ig-out-payload-template` nhận đúng chuỗi `CUSTOM_JSON` và bấm **Lưu đăng ký** + **Ping thử** tới mock HTTP server thành công với 0 lỗi console/page/HTTP >= 400.
- Kiểm tra:
  - `uv run poe lint`
  - `uv run poe typecheck`
  - `uv run poe security-check` (6/6)
  - `uv run poe memory-check`
  - `uv run poe schema-introspect --check`
  - `uv run pytest tests/unit/test_webhook_payload_mapper.py tests/unit/test_webhook_payload_mapper_ui.py tests/unit/test_webhook_outbound_service.py tests/unit/test_page_integrations.py tests/unit/test_dark_mode73.py tests/e2e/test_webhook_payload_mapper_e2e.py -q`
  - Rà soát `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`

## Chấp nhận khi
- [ ] Nút **"Thiết kế kéo thả JSON"** hiển thị rõ tại mục `CUSTOM_JSON` trên `/integrations` và mở Modal 3 cột cuộn dọc độc lập hoạt động mượt ở cả `1440×900` và `1366×768` (Sáng & Tối).
- [ ] Kéo thả (Drag & Drop) hoặc bấm `+` từ cây trường nguồn (Cột trái) vào ô giá trị ở Cột giữa hoạt động chính xác cho cả `String` (nội suy nhiều biến) và `Raw Typed` (giữ nguyên kiểu số/boolean/null/object + `fallback`).
- [ ] Đồng bộ 2 chiều **Trực quan ↔ Mã JSON** chính xác cho JSON lồng sâu & mảng (Adaptive Card, Slack Block Kit), không tự ghi đè mẫu người dùng (`API-001`), hỗ trợ 3 **Preset 1-click** và **Nhập từ JSON mẫu đối tác**.
- [ ] Live Preview ở Cột phải render từ chính Python AST engine `transform_outbound_payload`, hiển thị đúng đầu ra thực tế và báo lỗi cú pháp rõ ràng nếu có.
- [ ] Không lộ trường nhạy cảm trong cây nguồn/preview, không dùng `eval` hay `innerHTML` (chống JSON Injection & XSS), kiểm quyền server-side (`@requires_menu("integrations")` / `require_admin`), `uv run poe security-check` đạt 6/6.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ unit test mới và Playwright E2E xanh.

### Data Model Impact
- [x] Task không thay đổi database schema (tái sử dụng nguyên vẹn `PAYLOAD_MODE = "CUSTOM_JSON"` và `PAYLOAD_TEMPLATE` trên `RECON_WEBHOOK_SUBSCRIPTION`).

## Câu hỏi mở
- Không có (mọi quyết định kiến trúc đã đồng bộ với Task 123, 124, 125 và kho bài học `docs/ai-memory/`).
