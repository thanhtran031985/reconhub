# 1016-inbound-data-api-studio-o2c — Studio Cấu hình Inbound Data API (No-Code Validation Rules · Mapping Cha–Con · Dry-Run Test & Mẫu Order-to-Cash)

- Ngày tạo: 2026-12-16
- Giai đoạn: GĐ3 (Mở rộng Tích hợp & Nền tảng)
- Phụ thuộc: 19, 31, 101, 115, 120, 121, 122, 126, 1014, 1015
- Nhánh git: feat/1016-inbound-data-api-studio-o2c

## Mục tiêu
Xây dựng màn hình **Inbound Data API Studio (`/inbound-apis`)** theo phong cách Fluent Compact + Master–Detail để quản trị viên / BA cấu hình trọn gói luồng tích hợp bên thứ 3 mà **không cần viết code**:
- Khai báo Endpoint, Auth (`HMAC_SHA256` / `BEARER_TOKEN` / `API_KEY` / `OAUTH2_CLIENT_CREDENTIALS` kèm `oauth_client_id`, TTL, scope), chế độ `SYNC`/`ASYNC`, HTTP methods (`POST`/`PUT`/`DELETE`), chế độ phân giải hành động (`PAYLOAD_FIELD`/`HTTP_METHOD`/`FIXED`), chính sách xóa mềm/cứng và khóa chống out-of-order (`event_version_col`).
- **Trình dựng Luật kiểm tra Payload trực quan (No-Code Validation Rule Builder)**: thêm/sửa/xóa luật theo trường (bắt buộc, kiểu, min/max, regex, Lookup Code), luật điều kiện `When/Then`, luật chéo/tổng dòng con `Decimal` và luật kiểm tra khóa cha `exists_in(Dataset)`.
- **Trình ánh xạ đa bảng Cha–Con (Multi-Target Mapper)**: dán JSON mẫu của đối tác để tự tách cây trường, gán bảng đích `RECON_DS_*` cho Cha (`$.`) và từng bảng Con (`$.lines[*]`), cấu hình kế thừa khóa cha và cờ thao tác `INSERT`/`UPDATE`/`UPSERT`/`DELETE`.
- **Trình chạy thử Dry-Run & Copy cURL (kể cả OAuth2 2 bước)**: dán payload thử (cả hợp lệ lẫn cố tình sai) để xem ngay lỗi `422` chi tiết + bản xem trước số dòng sẽ `INSERT`/`UPDATE`/`DELETE`/`SKIPPED_STALE` trước khi bật thật; sinh sẵn cURL tương ứng từng chế độ Auth (với `OAUTH2_CLIENT_CREDENTIALS` sinh đủ 2 lệnh: lấy token từ `POST /api/v1/ingest/oauth/token` rồi gọi `POST /api/v1/ingest/{api_code}`).
- **Bộ mẫu cài đặt 1 chạm (Blueprint Registry) gồm 2 bộ chuẩn — Order-to-Cash (O2C) & Procure-to-Pay (P2P)**: cho phép chọn cài đặt từng bộ hoặc cả 2 bộ để khởi tạo nhanh trọn bộ Dataset + 4 Inbound API mỗi quy trình (O2C: `Order + Lines`, `Shipment`, `Invoice + Lines`, `Payment`; P2P: `PO + Lines`, `Goods Receipt`, `AP Invoice + Lines`, `Vendor Payment`) kèm đầy đủ Validation Rules & payload mẫu để end-user bấm test ngay.

## Phạm vi
- **Menu & Phân quyền**:
  - Đăng ký menu `inbound_apis` (`/inbound-apis`, nhãn `API Dữ liệu vào`) trong nhóm **Cấu hình (`CAU_HINH`)** cạnh `Luồng tích hợp` & `Trung chuyển API` trong `app/ui/menus.py`, cấp quyền mặc định cho `ADMIN`, `TEMPLATE_OWNER` (chỉnh sửa), `OPERATOR` (vận hành/Dry-run/Replay), `VIEWER` (chỉ xem).
- **Blueprint Installer Service (`app/services/inbound_api_blueprints.py`) & Service bổ trợ**:
  - Kho mẫu cấu hình chuẩn (dữ liệu khai báo thuần JSON, không hardcode nghiệp vụ vào engine) gồm **2 Blueprint đầy đủ**:
    1. **Order-to-Cash (O2C)**: 6 bảng Dataset (`O2C_ORDER`, `O2C_ORDER_LINE`, `O2C_SHIPMENT`, `O2C_INVOICE`, `O2C_INVOICE_LINE`, `O2C_PAYMENT`) + 4 cấu hình `RECON_INBOUND_API` phủ đủ 4 cơ chế Auth (`HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY`, `OAUTH2_CLIENT_CREDENTIALS`), Validation Rules (Lookup, tổng tiền dòng con `Decimal`, khóa cha `exists_in`), mapping Cha–Con (`ACTION_DRIVEN` & `REPLACE_BY_PARENT_KEY`) + bộ payload mẫu hợp lệ/lỗi.
    2. **Procure-to-Pay (P2P)**: 6 bảng Dataset (`P2P_PO`, `P2P_PO_LINE`, `P2P_GRN`, `P2P_AP_INV`, `P2P_AP_INV_LINE`, `P2P_PAYMENT`) + 4 cấu hình `RECON_INBOUND_API` (Đơn mua hàng `PO + Lines`, Phiếu nhập kho `GRN`, Hóa đơn nhà cung cấp `AP Invoice + Lines`, Thanh toán NCC `Vendor Payment`) phủ đủ Validation Rules (tổng dòng con, đối chiếu khóa cha `PO` / `AP Invoice`, điều kiện `When/Then`) + bộ payload mẫu hợp lệ/lỗi.
  - Hàm cài đặt idempotent cho phép chọn cài `O2C`, `P2P` hoặc cả 2 (tạo hoặc bỏ qua bảng/API đã có, không ghi đè dữ liệu hiện hữu, ghi `RECON_AUDIT_LOG`).
  - Bổ sung 2 helper mỏng ở `app/services/inbound_api.py` (không đổi schema DB): `get_inbound_log_detail(ctx, log_id)` (đọc chi tiết payload/headers đã che secret, hỗ trợ đọc file tràn `storage/inbound_api/` khi người dùng bấm chọn dòng để giữ bảng danh sách nhẹ) và `send_live_inbound_api_test(ctx, api_id, ...)` (**chỉ `ADMIN`**, ký/đổi OAuth2 token và gửi thật vào FastAPI hoàn toàn ở tầng server Python, tuyệt đối không trả plain secret về trình duyệt).
- **Component dùng chung (`app/ui/components/inbound_api_builders.py`)**:
  - **Visual Validation Rule Builder**: cấu hình không-code các nhóm luật (Field, Lookup, When/Then, Cross-field/Sum, Referential `exists_in`) có nút chọn trường từ cây JSON mẫu và cảnh báo cú pháp tức thì (tuân thủ `UI-015` chống vòng lặp pattern-matching `ALL`).
  - **Multi-Target Parent–Child Mapping Editor**: nhập JSON mẫu đối tác → hiển thị cây trường nguồn (tái sử dụng `app/engine/webhook_payload_mapper.py` & `json_extract.py`) → khai báo danh sách Target theo thứ tự Cha → Con, khóa nghiệp vụ, cột kế thừa khóa cha và ánh xạ cột.
  - **Static Pipeline Preview Card**: hiển thị sơ đồ 4 chặng trực quan (`Bên thứ 3` → `Xác thực & Idempotency` → `N luật Validate` → `Ghi Cha–Con nguyên tử`) bằng Structured HTML Cards chuẩn `relay_workflow_diagram.py`.
- **Trang `/inbound-apis` (`app/ui/pages/inbound_apis.py` + `app/ui/assets/inbound_apis_tabulator.js`)**:
  - Khung khóa chiều cao tường minh `calc(100vh - var(--size-header) - var(--space-24))`, hỗ trợ Sáng/Tối, responsive `1440×900` và `1366×768` (`E2E-001`, `UI-010`).
  - **3 Tab chính**:
    1. **Cấu hình API & Mapping (Master–Detail)**: Trái = lưới Tabulator danh sách Inbound API (có `saved_view_toolbar` + `Ẩn/hiện cột (k/N)` + menu 3 chấm floating); Phải = 4 sub-tab (`Tổng quan & Auth` hỗ trợ đủ 4 cơ chế gồm `OAUTH2_CLIENT_CREDENTIALS`, `Luật Validate`, `Mapping Cha–Con` hỗ trợ `INSERT`/`UPDATE`/`UPSERT`/`DELETE`/`ACTION_DRIVEN`/`REPLACE_BY_PARENT_KEY`, `cURL & Tích hợp` có lệnh cURL 2 bước cho OAuth2), khóa sửa/xóa khi `IS_ACTIVE='Y'` (`SEC-001`), Modal hiển thị secret/client_secret 1 lần không ghi vào `dcc.Store`, nút **Cài bộ mẫu (O2C / P2P)**.
    2. **Chạy thử (Dry-Run) & Mô phỏng**: chọn API, chọn payload mẫu (Hợp lệ / Thiếu trường / Lệch tổng tiền / Xóa mềm / Sai khóa cha), bấm **Chạy thử Dry-Run** để xem kết quả `200`/`422`, bảng lỗi từng field, và bảng preview các bản ghi sẽ `INSERT`/`UPDATE`/`SOFT_DELETE`/`SKIPPED_STALE` cho từng bảng Cha–Con; nút **Gửi thật qua FastAPI** (thực thi server-side để không lộ secret ra browser, hỗ trợ cả OAuth2 token exchange; **chỉ cho riêng `ADMIN`** khi API đang bật).
    3. **Nhật ký & Hàng đợi (Logs & Replay)**: lưới Tabulator `RECON_INBOUND_API_LOG` lọc theo API/Trạng thái/Ngày, bấm dòng xem chi tiết payload đã che secret + chi tiết lỗi `422` + số dòng `INSERTED/UPDATED/DELETED/SKIPPED_STALE`, nút **Phát lại (Replay)** cho bản ghi lỗi, nút **Xóa log cũ** có Modal xác nhận cho Admin.
- **Kiểm thử Unit & Playwright E2E 100% Action**:
  - `tests/unit/test_inbound_api_blueprints.py`, `tests/unit/test_page_inbound_apis.py`, `tests/e2e/test_inbound_apis_e2e.py` (chạy thật Dash + FastAPI `:8060` + `RelayWorker`, bấm đủ 100% action trong `checklist.md`, cài mẫu Order-to-Cash, Dry-run `422` & `200`, gửi thật tạo/sửa/xóa mềm đơn hàng Cha–Con, cuộn 2D ở `1440×900` Sáng/Tối & `1366×768`, RBAC Viewer).

## Ngoài phạm vi
- Không viết lại tầng engine `payload_validator.py` hay `dataset_writer.py` (thuộc task `1015-inbound-data-api-engine`).
- Không tạo màn hình chỉnh sửa trực tiếp dữ liệu Dataset thô (dùng lại màn `/datasets` sẵn có của Task 120).

## Thiết kế
- `designs/reference/preview-fluent.html` (Fluent Compact + Master–Detail)
- `designs/components/AppShell`
- `designs/components/Tabs`
- `designs/components/DataGrid`
- `designs/components/StatusChip`
- `designs/components/KpiCard`
- `designs/components/CodeBlock`
- `designs/components/Alert`
- `designs/components/EmptyState`
- `designs/components/Button`
- `designs/components/Field`

## Spec liên quan
- `docs/specs/05_services_pages.md`
- `docs/specs/07_security_audit.md`
- `.agents/rules/ui-dash.md`
- `.agents/rules/security.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/pages/message_relay.py` & `app/ui/components/relay_workflow_diagram.py` (Task 1014): mẫu 3 Tab khóa viewport `calc(100vh - ...)`, Structured HTML Pipeline Cards, Modal secret 1 lần an toàn, Tabulator + Saved Views + `Ẩn/hiện cột (k/N)`.
  - `app/ui/pages/integrations.py` & `app/engine/webhook_payload_mapper.py` (Tasks 121–126): trình nhập JSON mẫu tách cây trường nguồn và ánh xạ cột.
  - `app/ui/pages/approval_workflows.py` (Task 132): mẫu Condition/Rule Builder tuân thủ `UI-015` (chặn vòng lặp `ALL` inputs) và khóa chỉnh sửa khi đang bật `SEC-001`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Workato Recipe Studio / Make** | Kéo-thả ánh xạ từ JSON mẫu, có thư viện Blueprint (Order-to-Cash) cài đặt nhanh và tab Test Job xem input/output từng bước. | Giao diện canvas nặng nhiều node tự do, dễ rối với dữ liệu bảng Cha–Con và không bám chuẩn Fluent Compact. | Áp dụng **Import JSON mẫu tách cây trường**, **Blueprint 1 chạm Order-to-Cash** và **Tab Dry-Run Test** trong bố cục Master–Detail gọn nhẹ. |
| **Oracle APEX RESTful Data Services + Validations** | Form cấu hình rõ ràng theo từng sub-tab (Endpoint, Validation, DML Mapping), copy cURL mẫu ngay, dễ vận hành cho BA/Dev nội bộ. | Thiếu trình xem trước luồng trực quan và mô phỏng lỗi `422` trực tiếp trước khi bật. | Áp dụng bố cục **Master–Detail 4 sub-tab** quen thuộc của ReconHub kết hợp **Sơ đồ Pipeline tĩnh** và **Dry-Run 422/DML Preview**. |
| **Postman / Swagger Studio** | Kiểm thử payload, header chữ ký và xem phản hồi JSON/422 rất trực quan. | Chỉ là công cụ test, không gắn liền cấu hình rule/mapping và bảng đích nội bộ. | Tích hợp gọn **Tab Chạy thử (Dry-Run) & Mô phỏng** có sẵn mẫu payload hợp lệ/lỗi + nút Copy cURL ngay trong `/inbound-apis`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/ui/components/inbound_api_builders.py`: Rule Builder & Multi-Target Mapping Editor thiết kế dạng data-driven từ metadata Dataset + Lookup Code, có thể tái sử dụng cho màn hình tích hợp khác.
    - `app/services/inbound_api_blueprints.py`: Registry nạp blueprint từ cấu hình khai báo (JSON/dict chuẩn hóa) để sau này thêm mẫu *Procure-to-Pay (P2P)* hay *Inventory* mà không đổi code UI.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Danh sách toán tử Validation UI (`required`, `min/max`, `regex`, `enum`, `in_lookup`, `when/then`, `cross_field`, `sum_child`, `exists_in`): khớp 1-1 với tập toán tử an toàn được `payload_validator.py` hỗ trợ.

## Quyết định kiến trúc
- Tuân thủ triệt để bộ bài học UI đã xác minh của ReconHub: `UI-001` (không import chéo `pages/`), `UI-006` (`Ẩn/hiện cột (k/N)`), `UI-007` (label sạch không nhúng tên biến), `UI-008` (canh giữa Switch), `UI-009` (Tabulator chuẩn), `UI-010` & `E2E-001` (khóa chiều cao tường minh + cuộn 2D), `UI-012` (singleton floating menu, `rAF < 1500ms`), `UI-014` (không Alert thừa), `UI-015` (chống loop `ALL` inputs), `SEC-001` (khóa sửa/xóa API đang bật), `CAND-UI-004` (không ID hậu tố `-body` trong Modal).
- Không lưu bất kỳ plain secret nào trong `dcc.Store`: Modal hiển thị khóa bí mật 1 lần dùng cơ chế copy clientside trực tiếp từ DOM và xóa sạch khi đóng (giống chuẩn đã kiểm chứng ở Task 1014).

## Các bước

### Bước 1 — Blueprint Installer O2C & P2P (`inbound_api_blueprints.py`), Service bổ trợ & Đăng ký Menu
- Làm:
  - Tạo `app/services/inbound_api_blueprints.py` chứa registry blueprint và 2 gói mẫu chuẩn **Order-to-Cash (O2C)** (6 Dataset + 4 API) & **Procure-to-Pay (P2P)** (6 Dataset + 4 API) phủ đủ `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY`, `OAUTH2_CLIENT_CREDENTIALS`, Validation Rules, Cha–Con mapping + bộ payload mẫu test hợp lệ/lỗi với hàm cài đặt idempotent (từng bộ hoặc cả 2) + RBAC + audit.
  - Bổ sung `get_inbound_log_detail` và `send_live_inbound_api_test` (**chỉ `ADMIN`**) vào `app/services/inbound_api.py` (server-side signing/OAuth2 exchange, zero secret exposure).
  - Đăng ký menu `inbound_apis` (`/inbound-apis`, `CAU_HINH`) trong `app/ui/menus.py` & `ROLE_MENUS_SEED`.
- Test viết trước: `tests/unit/test_inbound_api_blueprints.py` (cài đặt cả O2C & P2P idempotent 2 lần không lỗi/không trùng, chạy thử payload O2C & P2P hợp lệ và lỗi tổng tiền/lỗi khóa cha qua engine Task 1015, kiểm tra `get_inbound_log_detail` che secret & `send_live_inbound_api_test` chặn mọi vai trò khác `ADMIN`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_api_blueprints.py tests/unit/test_menu_display.py tests/unit/test_menu_sync.py -q` → xanh.

### Bước 2 — Component dùng chung (`inbound_api_builders.py`), Tabulator JS & CSS Tokens
- Làm:
  - Tạo `app/ui/components/inbound_api_builders.py` (Rule Builder, Multi-Target Cha–Con Mapping Editor, Pipeline Preview Card chuẩn tokens).
  - Tạo `app/ui/assets/inbound_apis_tabulator.js` (2 lưới Tabulator cho API List có Saved Views + `Ẩn/hiện cột (k/N)` + 3-dot floating menu và Logs/Queue List).
  - Bổ sung CSS scoped `.ia-*` trong `app/ui/assets/custom.css` dùng 100% biến CSS trong `tokens.css` (0 mã màu hardcode).
- Test viết trước: kiểm tra `node --check app/ui/assets/inbound_apis_tabulator.js`, unit test render builder & pipeline cards ở đủ trạng thái.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `node --check app/ui/assets/inbound_apis_tabulator.js` → xanh.

### Bước 3 — Trang `/inbound-apis` (3 Tab · Dry-Run Simulator · Logs & Replay)
- Làm:
  - Tạo `app/ui/pages/inbound_apis.py` với 3 Tab (`Cấu hình API & Mapping`, `Chạy thử Dry-Run & Mô phỏng`, `Nhật ký & Hàng đợi`), đầy đủ RBAC server-side, khóa `SEC-001`, Modal Cài Blueprint O2C, Modal Secret 1 lần, Modal Xóa API & Modal Xóa log cũ.
- Test viết trước: `tests/unit/test_page_inbound_apis.py` (RBAC gate, Admin vs Viewer, `SEC-001` active lock, `UI-015` guard, `CAND-UI-004` guard, không lộ secret trong DOM/Store, `test_page_registry_guard.py`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_page_inbound_apis.py tests/unit/test_page_registry_guard.py -q` → xanh.

### Bước 4 — Kiểm thử Playwright E2E 100% Action, Cuộn 2D, Rà soát UI & Đóng gói
- Làm:
  - Viết `tests/e2e/test_inbound_apis_e2e.py` khởi chạy đồng thời Dash (`:8050` động) + FastAPI (`:8060` động) + `RelayWorker` trên SQLite cô lập.
  - Bấm thử **100% component có action** trong `checklist.md` (`TC-UI-01` → `TC-UI-09`), kiểm tra cài đặt 1 chạm **Order-to-Cash**, Dry-Run payload lỗi `422` & hợp lệ `200`, gửi thật tạo/cập nhật/xóa mềm đơn hàng Cha–Con, kiểm tra cuộn 2D nội bộ ở `1440×900` (Sáng & Tối) và `1366×768` (mở sidebar trái), `rAF < 1500 ms`, 0 lỗi console, 0 HTTP 5xx, kiểm tra RBAC Viewer.
  - Chụp ảnh nghiệm thu và chạy audit `ponytail-review` toàn diff đạt `Verdict: Ship.`.
- Test viết trước: `tests/e2e/test_inbound_apis_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test`, `uv run pytest tests/e2e/test_inbound_apis_e2e.py -v` → toàn bộ xanh.

## Chấp nhận khi
- [ ] Màn hình `/inbound-apis` (nhóm `Cấu hình`) hoạt động trọn vẹn 3 Tab theo phong cách Fluent Compact + Master–Detail, hỗ trợ Sáng/Tối, không cuộn toàn trang ở `1440×900` và `1366×768`.
- [ ] Người dùng không cần viết code vẫn có thể tạo mới Endpoint, cấu hình Validation Rules (field, Lookup, When/Then, tổng dòng con, `exists_in`), Mapping Cha–Con, bấm **Dry-Run** thấy lỗi `422`/preview DML và kích hoạt chạy thật.
- [ ] Nút **Cài bộ mẫu (O2C / P2P)** cho phép cài từng bộ hoặc cả 2 bộ chuẩn (O2C: 6 Dataset + 4 API; P2P: 6 Dataset + 4 API) chạy thông suốt end-to-end ngay trên UI.
- [ ] Tuân thủ 100% phân quyền RBAC (server-side), nút **Gửi thật qua FastAPI** chỉ cấp riêng cho `ADMIN`, khóa `SEC-001` khi đang bật, zero secret leak vào `dcc.Store`/DOM.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` và `tests/e2e/test_inbound_apis_e2e.py` (100% action + cuộn 2D) đều xanh.

### Data Model Impact
- [ ] Task không thay đổi database schema (tái sử dụng 3 bảng `RECON_INBOUND_API*` đã tạo ở task `1015-inbound-data-api-engine`).

## Câu hỏi mở
- Đã chốt (2026-12-16):
  1. Đính kèm **cả 2 bộ mẫu** trong Blueprint Registry ngay ở Task 1016: **Order-to-Cash (O2C)** và **Procure-to-Pay (P2P)**.
  2. Nút **Gửi thật qua FastAPI** trên Tab Dry-Run chỉ cấp riêng cho **`ADMIN`** (khóa cả UI và server-side service).
