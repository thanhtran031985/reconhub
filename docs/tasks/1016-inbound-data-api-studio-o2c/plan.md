# Kế hoạch triển khai — 1016-inbound-data-api-studio-o2c

```text
Giả định đang dùng:
1. Người dùng đã chốt: (a) đính kèm cả 2 bộ mẫu chuẩn Order-to-Cash (O2C) và Procure-to-Pay (P2P) trong Blueprint Registry; (b) nút "Gửi thật qua FastAPI" trên Tab 2 chỉ cấp riêng cho ADMIN (khóa cả UI lẫn _require_admin server-side); (c) chạy liên tục trọn vẹn 4 bước + ponytail-review đến Verdict: Ship.
2. Không thay đổi database schema (tái sử dụng 3 bảng RECON_INBOUND_API, RECON_INBOUND_API_TARGET, RECON_INBOUND_API_LOG từ Task 1015).
3. O2C và P2P dùng bảng Dataset RECON_DS_O2C_* / RECON_DS_P2P_* (tên bảng <= 29 ký tự, an toàn Oracle 30 ký tự) và Lookup Types O2C_* / P2P_* được seed idempotent không ghi đè dữ liệu hiện hữu.

Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages/.
- UI-006 (active, medium): Dùng nhãn "Ẩn/hiện cột (k/N)" với saved_view_toolbar + ReconTabulatorDFF.mountColumnPicker.
- UI-007 (active, medium): Label ô nhập sạch, chỉ ghi ý nghĩa nội dung (không nhúng tên biến/giá trị mẫu).
- UI-008 (active, medium): Canh giữa hàng dọc cho dmc.Switch/Checkbox cùng hàng input bằng class .rh-inline-switch-cell.
- UI-009 (active, medium): Dùng lưới Tabulator (ReconTabulatorShared) cho danh sách API và Nhật ký/Hàng đợi.
- UI-010 (active, high): Khóa chiều cao CSS Grid bằng minmax(0, 1fr) và kiểm thử scrollTop/scrollLeft từng vùng cuộn nội bộ.
- UI-011 (active, high): Vòng đời CRUD cấu trúc con (Validation Rules & Targets) lưu bền vững xuống DB và đồng bộ Store 0ms.
- UI-012 (active, high): Singleton floating 3-dot menu + không nhồi hàng nghìn Dash component; đo rAF < 1500ms & hết .dash-spinner.
- UI-013 (active, high): Chỉ báo tiến trình cho thao tác mạng/cài blueprint/gửi thật.
- UI-014 (active, medium): Không đặt Alert giải thích trạng thái thừa; gom nút thao tác cùng 1 hàng toolbar.
- UI-015 (active, high): Chống vòng lặp vô hạn với pattern-matching ALL inputs, giữ cờ quyền trên dcc.Store, so sánh prev==next trả no_update.
- SEC-001 (active, high): Khóa sửa/xóa cấu hình đang bật (IS_ACTIVE='Y') ở cả Service lẫn UI, truyền expected_row_version, zero secret trong Store/DOM.
- E2E-001 (active, high): Khóa chiều cao root calc(100vh - var(--size-header) - var(--space-24)), kiểm thử cuộn 2D ở 1440x900 Sáng/Tối & 1366x768.
- CAND-UI-004: Không đặt ID hậu tố -body cho container bên trong dmc.Modal.
- API-001 / DB-002: Không cắt ngầm payload Dry-Run; dùng chunked_values <= 500; không mở transaction lồng nhau.

Pre-implementation checks:
- Kiểm tra mọi label form sạch (UI-007), mọi dmc.Switch inline bọc .rh-inline-switch-cell (UI-008).
- Mọi secret tạo mới / xoay khóa chỉ hiện 1 lần trong Modal Secret (#ia-secret-display), copy clientside từ DOM, xóa sạch khi đóng, strip secret trước khi ghi dcc.Store.
- Nút Gửi thật qua FastAPI gọi send_live_inbound_api_test (chỉ ADMIN) ký/đổi OAuth2 token trên server Python, kết nối loopback tới FastAPI nội bộ (chống SSRF & zero secret leak).
- Cập nhật SCR_INBOUND_APIS trong app/engine/kb_seed_catalog.py để test_kb_introspector_and_seed.py giữ 100% coverage.

Planned regression guards:
- tests/unit/test_inbound_api_blueprints.py (O2C + P2P idempotent 2 lần, payload valid & 422, get_inbound_log_detail che secret, send_live_inbound_api_test chỉ ADMIN).
- tests/unit/test_page_inbound_apis.py (RBAC Admin/Operator/Viewer, SEC-001 active lock, UI-015 short-circuit, CAND-UI-004, zero secret in DOM/Store, builders & pipeline cards).
- tests/unit/test_page_registry_guard.py, tests/unit/test_menu_sync.py, tests/unit/test_menu_display.py, tests/unit/test_kb_introspector_and_seed.py.
- tests/e2e/test_inbound_apis_e2e.py (100% action TC-UI-01..TC-UI-09, cài O2C + P2P, Dry-Run 422 & 200, Gửi thật Cha–Con + OAuth2, Replay, 2D scroll 1440x900 Sáng/Tối & 1366x768, rAF < 1500ms, RBAC Viewer).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/ui/pages/message_relay.py + app/ui/assets/message_relay_tabulator.js + app/ui/components/relay_workflow_diagram.py (Task 1014): chuẩn 3 Tab khóa viewport, Saved View + Ẩn/hiện cột (k/N), floating 3-dot menu, Modal Secret 1 lần, Structured HTML Pipeline Cards.
  - app/engine/json_extract.py & app/engine/webhook_payload_mapper.py (Tasks 121–126): parse JSON an toàn & tách cây trường mẫu.
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Workato Recipe Studio / Make | Kéo-thả ánh xạ từ JSON mẫu, thư viện Blueprint (O2C/P2P) cài đặt nhanh, tab Test Job từng bước. | Canvas node tự do nặng DOM, rối với bảng Cha–Con, không hợp chuẩn Fluent Compact. | Chọn Import JSON mẫu tách cây Cha–Con, Blueprint Registry 1 chạm (O2C & P2P) và Tab Dry-Run Test trong Master–Detail gọn nhẹ. |
  | Oracle APEX RESTful Data Services | Form sub-tab rõ ràng (Endpoint, Validation, DML Mapping), copy cURL mẫu ngay. | Thiếu sơ đồ Pipeline trực quan và mô phỏng lỗi 422/DML trước khi bật. | Chọn Master–Detail 4 sub-tab + Pipeline Cards tĩnh + Dry-Run 422/DML Preview + cURL (kể cả OAuth2 2 bước). |
  | Postman / Swagger Studio | Kiểm thử payload, method, header chữ ký và xem response JSON rất trực quan. | Không gắn liền cấu hình rule/mapping và bảng Dataset đích nội bộ. | Tích hợp Tab 2 Chạy thử Dry-Run & Mô phỏng có sẵn preset payload hợp lệ/lỗi + nút Gửi thật (Admin). |
- Phương án chốt & lý do chọn:
  Kiến trúc 3 Tab Master–Detail đồng bộ /message-relay (tái sử dụng 100% ReconTabulatorShared, ReconTabulatorDFF, saved_view_toolbar, tokens.css), bổ sung Blueprint Registry khai báo thuần dữ liệu cho O2C & P2P và Visual Builders nhẹ không gây phình DOM.
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần dùng chung: app/engine/json_extract.py::extract_sample_field_tree (tách cây JSON gồm mảng con), app/services/inbound_api_blueprints.py (Blueprint Registry tổng quát cho mọi quy trình ERP), app/ui/components/inbound_api_builders.py (Rule Builder, Multi-Target Mapper, Pipeline Card & cURL generator).
  - Điểm buộc hardcode: tập toán tử Validation UI (required, min/max, regex, enum, in_lookup, when/then, cross_field/sum, exists_in) khớp 1-1 với whitelist an toàn của payload_validator.py.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge: dùng lại ReconTabulatorShared, ReconTabulatorDFF, saved_view_toolbar, page_header, empty_state, alert_box, notification, parse_json_safe, format_vn_datetime — không copy-paste helper.
- Scale & tải thực tế: list_inbound_studio_metadata gộp 2 truy vấn nhẹ lấy danh sách Dataset+Cols & Lookup Types (0 N+1); list_inbound_logs không kéo PAYLOAD_TEXT lớn (tải lười qua get_inbound_log_detail); không sinh hàng trăm dmc.Menu (dùng 1 floating menu singleton).
- Security & RBAC: Mọi mutation kiểm quyền server-side (_require_api_editor cho CRUD/Blueprint, _require_api_operator cho Dry-Run/Replay, _require_admin cho Live Send & Purge); Live Send kết nối loopback FastAPI nội bộ (chống SSRF); zero plain secret trong dcc.Store/DOM; mã hóa Fernet; audit đầy đủ.
```

## Kế hoạch chi tiết theo từng bước

### Bước 1 — Blueprint Installer O2C & P2P, Service bổ trợ, Sample JSON Tree & Menu
- **File tạo/sửa**:
  - `app/engine/json_extract.py`: thêm `extract_sample_field_tree(raw_json)` trích danh sách đường dẫn gốc (`root_fields`), các mảng con (`array_targets` kiểu `$.lines[*]` kèm các trường con), có giới hạn sâu/node an toàn.
  - `app/services/inbound_api.py`: thêm `_require_api_operator` cho `dry_run_inbound_api` & `replay_inbound_log`, thêm lọc `from_dt`/`to_dt` cho `list_inbound_logs`, thêm `list_inbound_studio_metadata`, `get_inbound_log_detail` (đọc payload/overflow đã che secret) và `send_live_inbound_api_test` (chỉ `ADMIN`, loopback FastAPI, hỗ trợ đủ 4 Auth mode gồm OAuth2 token exchange).
  - `app/services/inbound_api_blueprints.py`: Blueprint Registry + 2 gói mẫu chuẩn **O2C** (6 Dataset + 4 API phủ 4 Auth) & **P2P** (6 Dataset + 4 API phủ 4 Auth) + `install_blueprints` (idempotent + audit) + `get_sample_payloads_for_api`.
  - `app/ui/menus.py`, `app/ui/layout/shell.py`, `app/engine/kb_seed_catalog.py`: đăng ký menu `inbound_apis` (`/inbound-apis`, `CAU_HINH`, order `36`), breadcrumb và `SCR_INBOUND_APIS`.
  - Cập nhật test đếm menu: `tests/unit/test_menu_sync.py`, `tests/unit/test_menu_display.py`.
- **Test viết trước**: `tests/unit/test_inbound_api_blueprints.py`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_api_blueprints.py tests/unit/test_menu_display.py tests/unit/test_menu_sync.py tests/unit/test_kb_introspector_and_seed.py -q`.

### Bước 2 — Component dùng chung (`inbound_api_builders.py`), Tabulator JS & CSS Tokens
- **File tạo/sửa**:
  - `app/ui/components/inbound_api_builders.py`:
    - `INBOUND_STATUS_META` & `inbound_status_badge(status)`
    - `render_inbound_pipeline_card(api_detail)` (Structured HTML 4 chặng chuẩn `.ia-wf-*`)
    - `render_validation_rules_editor(rules_dict, *, disabled, lookup_types, datasets, sample_fields)` (No-Code Rule Builder cho Field/Lookup, Conditional When/Then, Cross-Field/Sum, Referential `exists_in`, lưu state trong `dcc.Store` để thêm/sửa/xóa sạch không vòng lặp `ALL`)
    - `render_targets_mapper_editor(targets_list, *, disabled, datasets, sample_tree)` (Multi-Target Cha–Con Mapping Editor)
    - `build_inbound_curl_snippets(api_detail, base_url)` (cURL chuẩn cho cả 4 Auth, gồm 2 bước cho `OAUTH2_CLIENT_CREDENTIALS`)
    - `render_dry_run_result_panel(result)` & `render_log_detail_panel(log_detail)`
  - `app/ui/assets/inbound_apis_tabulator.js`: 2 Tabulator controllers (`window.inboundApiListCtrl` với `saved_view_toolbar` + `Ẩn/hiện cột (k/N)` + 3-dot floating menu và `window.inboundApiLogsCtrl` với filter & row click).
  - `app/ui/assets/custom.css`: bổ sung block `.ia-*` dùng 100% biến CSS trong `tokens.css` (0 hex/px hardcode).
- **Test viết trước**: `tests/unit/test_inbound_api_builders.py` + `node --check app/ui/assets/inbound_apis_tabulator.js`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `node --check app/ui/assets/inbound_apis_tabulator.js`, `uv run pytest tests/unit/test_inbound_api_builders.py -q`.

### Bước 3 — Trang `/inbound-apis` (3 Tab · Dry-Run Simulator · Logs & Replay)
- **File tạo/sửa**:
  - `app/ui/pages/inbound_apis.py`: đăng ký `/inbound-apis` (`MENU_CODE = "inbound_apis"`), 3 Tab Master–Detail:
    - Tab 1 (`Cấu hình API & Mapping`): Trái = Saved View + Tabulator API List; Phải = Sơ đồ Pipeline tĩnh + 4 sub-tab (`Tổng quan & Auth` đủ 4 cơ chế, `Luật Validate` No-Code Builder, `Mapping Cha–Con` kèm phân tích JSON mẫu, `cURL & Tích hợp`), khóa `SEC-001`, Modal Cài bộ mẫu O2C/P2P, Modal Secret 1 lần (copy clientside, xóa khi đóng, 0 secret trong Store), Modal Xóa API.
    - Tab 2 (`Chạy thử Dry-Run & Mô phỏng`): Chọn API, chọn preset payload mẫu, chọn HTTP Method, trình sửa payload JSON, nút `Chạy thử Dry-Run` (hiển thị bảng lỗi 422 / bảng preview DML từng bảng Cha–Con) và nút `Gửi thật qua FastAPI` (chỉ `ADMIN`, chỉ bật khi API đang active).
    - Tab 3 (`Nhật ký & Hàng đợi`): Lọc API/Trạng thái/Từ ngày–Đến ngày/Xóa lọc, Tabulator Logs, Panel chi tiết payload/headers đã che secret + lỗi 422 + thống kê dòng, nút `Phát lại (Replay)`, Modal `Xóa log cũ` (chỉ `ADMIN`).
- **Test viết trước**: `tests/unit/test_page_inbound_apis.py`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_page_inbound_apis.py tests/unit/test_page_registry_guard.py tests/unit/test_kb_introspector_and_seed.py -q`.

### Bước 4 — Kiểm thử Playwright E2E 100% Action, Cuộn 2D, Ponytail Audit & Đóng Task
- **File tạo/sửa**:
  - `tests/e2e/test_inbound_apis_e2e.py`: chạy đồng thời Dash (`:8050` động) + FastAPI (`:8060` động) + `RelayWorker` trên SQLite cô lập; bấm đủ 100% action `TC-UI-01` → `TC-UI-09`, cài O2C & P2P, Dry-Run `422` & `200`, Gửi thật Cha–Con + OAuth2, Replay, cuộn 2D ở `1440×900` (Sáng/Tối) & `1366×768` (mở sidebar trái), `rAF < 1500ms`, 0 lỗi console, 0 HTTP 5xx, RBAC Viewer.
- **Kiểm tra toàn diện & đóng task**:
  - `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe test`, `uv run pytest tests/e2e/test_inbound_apis_e2e.py -v`.
  - Chạy subagent `ponytail-review` độc lập trên toàn bộ diff, sửa sạch đến `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).
  - Cập nhật `checklist.md`, `progress.md`, `docs/tasks/README.md` (`✅`), `uv run poe tasks-dashboard`.
  - Lên lịch tắt máy Windows an toàn (`shutdown /s /t 60`) sau khi mọi kiểm tra đều xanh 100%.
