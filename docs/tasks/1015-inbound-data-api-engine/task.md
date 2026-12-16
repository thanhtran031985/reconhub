# 1015-inbound-data-api-engine — Động cơ Inbound Data API Cấu hình hóa (Validate Payload động · Action-driven INSERT/UPDATE/DELETE · Ghi Cha–Con nguyên tử & FastAPI SYNC/ASYNC)

- Ngày tạo: 2026-12-16
- Giai đoạn: GĐ3 (Mở rộng Tích hợp & Nền tảng)
- Phụ thuộc: 01, 13, 17, 19, 31, 115, 120, 121, 122, 125, 1014
- Nhánh git: feat/1015-inbound-data-api-engine

## Mục tiêu
Xây dựng **Động cơ Inbound Data API cấu hình hóa 100%** trên nền FastAPI (`:8060`) và Dataset Core (`RECON_DS_*`) để ReconHub chìa RESTful API cho hệ thống bên thứ 3 (ERP, CRM, POS, kế toán…) tự động **xác thực → kiểm tra tính hợp lệ payload → ánh xạ → thực thi `INSERT` / `UPDATE` / `UPSERT` / `DELETE` (Soft/Hard)** trên một hoặc nhiều bảng **Cha–Con nguyên tử** (như luồng *Order-to-Cash*: Đơn hàng, Giao hàng, Hóa đơn, Thanh toán) mà **không cần viết lại code Python** khi phát sinh nghiệp vụ mới.

## Phạm vi
- **Schema CSDL & Migration (SQLite WAL ↔ Oracle)**:
  - 3 bảng cấu hình & vận hành mới trong `app/db/metadata.py` + Alembic migration (hỗ trợ SQLite batch mode & Oracle, cập nhật `metadata_migration.py`, `schema_inspector.py`, `uv run poe schema-introspect`):
    1. `RECON_INBOUND_API`: định nghĩa endpoint `/api/v1/ingest/{api_code}` (xác thực `HMAC_SHA256` / `BEARER_TOKEN` / `API_KEY`, mã hóa secret bằng Fernet, `EXECUTION_MODE` = `SYNC` hoặc `ASYNC`, cho phép HTTP methods `POST`/`PUT`/`DELETE`, giới hạn `MAX_PAYLOAD_BYTES`, `ACTION_MODE_CONFIG_JSON` đọc cờ thao tác từ payload hoặc HTTP method, chính sách `DELETE_POLICY` = `SOFT_DELETE` mặc định / `HARD_DELETE`, cột chống ghi đè out-of-order `EVENT_VERSION_COL`, `POST_ACTION_CONFIG_JSON`, trạng thái `IS_ACTIVE`, `ROW_VERSION`).
    2. `RECON_INBOUND_API_TARGET`: danh sách bước ghi đích (hỗ trợ ghi đa bảng **Cha–Con** theo thứ tự `STEP_ORDER` trong **1 giao dịch nguyên tử**): trỏ tới `TARGET_DATASET_ID` (chỉ cho phép `RECON_DS_*`), `RECORDS_PATH` (vd `$.` cho Cha, `$.lines[*]` cho Con), `PARENT_KEY_INHERIT_JSON` (kế thừa khóa cha xuống dòng con), `WRITE_ACTION_DEFAULT` (`INSERT`/`UPDATE`/`UPSERT`/`DELETE`/`REPLACE_BY_PARENT_KEY`), `BUSINESS_KEY_COLS_JSON` (bắt buộc với `UPDATE`/`DELETE`), `FIELD_MAPPING_JSON` (tái sử dụng `json_extract.py`).
    3. `RECON_INBOUND_API_LOG`: nhật ký nhận/thực thi (idempotency unique `(API_ID, IDEMPOTENCY_KEY)`, trạng thái `ACCEPTED`/`VALIDATED`/`APPLIED`/`VALIDATION_FAILED`/`FAILED`/`DLQ`, số dòng `INSERTED`/`UPDATED`/`DELETED`/`SKIPPED_STALE`, lỗi `422` chi tiết dạng JSON, tràn payload `> 256 KB` ra `storage/inbound_api/`, liên kết `BATCH_ID`).
  - Bổ sung cột hệ thống mềm `__IS_DELETED` (`'N'`/`'Y'`), `__DELETED_AT`, `__EVENT_VERSION` cho bảng Dataset hỗ trợ Soft Delete & chống out-of-order (tương thích ngược với các bảng `RECON_DS_*` cũ chưa có cột này).
- **Động cơ Validate Payload động (`app/engine/payload_validator.py`)**:
  - Hàm thuần, tuyệt đối **không dùng `eval()`** (dùng bộ đánh giá AST whitelist thuần Python, mở rộng triết lý `app/dynamic_form/rules.py`):
    - **Field-level**: `required`, `type` (`STRING`/`NUMBER`/`DECIMAL`/`INTEGER`/`DATE`/`DATETIME`/`BOOLEAN`), `min`/`max`, `min_length`/`max_length`, `regex`, `enum`, `date_format`, `in_lookup(lookup_type)` (đối chiếu `RECON_LOOKUP_CODE` có nạp lô tránh N+1).
    - **Conditional rules**: `when` (dùng cấu trúc điều kiện `and`/`or`/`eq`/`neq`/`in`/`empty`/`not_empty`) → `then_required` / `then_rules`.
    - **Cross-field & Aggregate rules**: so sánh giữa 2 trường (`due_date >= order_date`, `discount <= subtotal`) và đối chiếu tổng dòng con (`total_amount == sum(lines.qty * lines.unit_price)` bằng `Decimal` tuyệt đối chính xác, cho phép sai số cấu hình).
    - **Referential check (tồn tại khóa cha)**: `exists_in(dataset_code, key_col, exclude_deleted=True)` kiểm tra theo lô bằng `chunked_ints`/bind param (0 N+1, chống SQL injection, chỉ cho phép bảng `RECON_DS_*`).
  - Trả cấu trúc lỗi chuẩn hóa `list[PayloadValidationError]` (`path`, `row_index`, `field`, `rule_code`, `message` tiếng Việt rõ ràng) để phản hồi HTTP `422 Unprocessable Entity`.
- **Mở rộng `app/engine/dataset_writer.py` (Action-driven DML & Cha–Con nguyên tử)**:
  - Bổ sung các chế độ ghi mới: `DELETE` (Soft Delete hoặc Hard Delete theo `BUSINESS_KEY`), `ACTION_DRIVEN` (mỗi bản ghi mang cờ `INSERT` / `UPDATE` / `UPSERT` / `DELETE`), `REPLACE_BY_PARENT_KEY` (xóa/soft-delete dòng con cũ theo khóa cha rồi ghi bộ dòng con mới).
  - Bắt buộc **khóa nghiệp vụ không rỗng** cho mọi lệnh `UPDATE`/`DELETE` (chặn tuyệt đối lỗi xóa nhầm toàn bảng).
  - Hỗ trợ kiểm tra **out-of-order** qua `EVENT_VERSION` / `SOURCE_UPDATED_AT` (bỏ qua bản ghi cũ đến sau và đếm `skipped_stale`).
  - Thực thi nhiều Target (Cha + nhiều cấp Con) trong **1 transaction duy nhất** (`_atomic_tx`) — lỗi bất kỳ dòng con nào đều rollback toàn bộ cả Cha lẫn Con.
- **Tầng Service (`app/services/inbound_api.py`) & Cổng FastAPI (`relay_api/ingest_routes.py`)**:
  - Service quản trị CRUD cấu hình Inbound API, Target, Validation Rules, xoay khóa bí mật (Fernet), khóa sửa/xóa khi `IS_ACTIVE='Y'` (`SEC-001`), **Dry-run / Simulate** (chạy thử validate + mapping + preview số dòng sẽ INSERT/UPDATE/DELETE mà **không commit DB**), ghi `RECON_AUDIT_LOG`.
  - Mount router `/api/v1/ingest/{api_code}` (hỗ trợ `POST`, `PUT`, `DELETE`) trên cổng FastAPI (`relay_api/main.py`):
    - Chế độ `SYNC`: xác thực → validate → ghi nguyên tử → trả ngay `200 OK` (kèm thống kê `inserted/updated/deleted/skipped_stale`) hoặc `422 Unprocessable Entity` (kèm danh sách lỗi chi tiết).
    - Chế độ `ASYNC`: xác thực → validate sơ bộ (hoặc full tùy cấu hình) → lưu hàng đợi `RECON_INBOUND_API_LOG` → trả ngay `202 Accepted` để `RelayWorker` xử lý bất đồng bộ + đẩy Post-Action (Outbound Event Bus / chạy đối soát / phê duyệt) + cho phép Replay khi lỗi.

## Ngoài phạm vi
- Không xây dựng giao diện Studio kéo-thả & màn hình quản trị UI trong task này (tách sang task `1016-inbound-data-api-studio-o2c`).
- Không cho phép ghi/xóa vào bất kỳ bảng hệ thống lõi nào ngoài bảng Dataset (`RECON_DS_*`).
- Không tự động xóa log payload lịch sử; người dùng chủ động xóa và ghi `RECON_AUDIT_LOG`.

## Thiết kế
- Task nền tảng backend/engine/API (không tạo màn hình UI mới).

## Spec liên quan
- `docs/specs/01_architecture.md`
- `docs/specs/02_database_schema.md`
- `docs/specs/07_security_audit.md`
- `docs/specs/08_oracle_migration.md`
- `.agents/rules/security.md`
- `.agents/rules/database.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/webhook_inbound.py` (Task 122): xác thực HMAC/Bearer, idempotency, tràn file `> 256 KB`, Inbox queue & replay.
  - `app/engine/dataset_writer.py` & `app/services/dataset.py` (Task 120): quản lý bảng vật lý `RECON_DS_*` (SQLite ↔ Oracle), `validate_dataset_table_name`, `_atomic_tx`.
  - `app/services/integration_flow.py` & `app/engine/json_extract.py` (Task 121): `extract_records`, `apply_field_mapping`, Post-Action kích hoạt đối soát.
  - `app/dynamic_form/rules.py` (Task 115): mẫu JSON DSL `and`/`or`/`eq`/`neq`/`in`/`empty`/`not_empty` không dùng `eval()`.
  - `relay_api/main.py` & `worker/relay_runner.py` (Task 1014): FastAPI tách cổng `:8060`, streaming guard `413`, claim nguyên tử SQLite/Oracle.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Oracle Integration Cloud (OIC) / ORDS** | Chuẩn doanh nghiệp cho tích hợp ERP (O2C/P2P), validate schema đầu vào chặt, tách rõ luồng đồng bộ và bất đồng bộ, hỗ trợ đa bảng giao dịch. | Phụ thuộc hạ tầng Oracle Cloud/WebLogic, chi phí license lớn, khó triển khai gọn trên Windows/SQLite dev. | Áp dụng mô hình **Multi-target Transactional Mapping** (Cha–Con nguyên tử), hỗ trợ cả **SYNC (`200`/`422`)** và **ASYNC (`202`)**, tương thích kép SQLite ↔ Oracle. |
| **Hasura / Directus / PostgREST** | Biến schema DB thành REST/GraphQL CRUD tự động (INSERT/UPDATE/DELETE + nested inserts) chỉ qua metadata. | Phơi trực tiếp cấu trúc bảng nội bộ, yếu về luật nghiệp vụ chéo (tổng dòng con, đối chiếu Lookup, kiểm soát out-of-order tài chính). | Áp dụng ý tưởng **Metadata-driven CRUD + Nested Parent–Child Write**, nhưng khoanh chặt chỉ trên `RECON_DS_*` và chèn tầng **Declarative Business Validator** phía trước. |
| **Workato / Boomi / MuleSoft** | Tách biệt rõ tầng Validation, Transform/Mapping và Action DML; có Dry-run mô phỏng payload để kiểm thử trước khi bật. | Là SaaS/ESB runtime nặng tách rời khỏi RBAC, Lookup, Dataset và Audit của ReconHub. | Chắt lọc bằng Python thuần: **Declarative JSON Rules (không `eval`)**, **Action-driven DML (`INSERT`/`UPDATE`/`UPSERT`/`SOFT_DELETE`)**, và **Dry-run Simulator** không ghi DB. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/engine/payload_validator.py`: bộ máy validate JSON cấu hình hóa (field, lookup, cross-field Decimal, referential check) dùng lại được cho cả Inbound Data API, Relay Hub và OCR Document Studio.
    - Mở rộng `app/engine/dataset_writer.py`: thêm `DELETE`/`SOFT_DELETE`, `ACTION_DRIVEN`, `REPLACE_BY_PARENT_KEY` và out-of-order guard dùng lại cho mọi luồng ghi Dataset.
    - Không hardcode bất kỳ nghiệp vụ nào (Order, Invoice, Payment…): toàn bộ tên endpoint, quy tắc kiểm tra, mapping Cha–Con, khóa nghiệp vụ và chính sách xóa đều lưu trong DB cấu hình.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Prefix endpoint `/api/v1/ingest/{api_code}`: giữ hợp đồng REST rõ ràng, không đụng `/api/v1/relay/*` hay `/api/v1/webhooks/*`.
    - Chỉ cho phép ghi vào bảng mang prefix `RECON_DS_*` (`validate_dataset_table_name`): chốt an toàn tuyệt đối chống cấu hình nhầm ghi/xóa bảng hệ thống lõi.
    - Bắt buộc có `BUSINESS_KEY` không rỗng cho `UPDATE`/`DELETE` và cấm `eval()`: chốt an toàn chống mất dữ liệu và chống RCE.

## Quyết định kiến trúc
- Mount cổng `/api/v1/ingest/{api_code}` trực tiếp trên dịch vụ FastAPI độc lập (`relay_api/main.py`, `:8060`) để tận dụng tốc độ, OpenAPI `/docs`, streaming guard `413` và tách tải khỏi Dash/Flask (`:8050`).
- Tái sử dụng 100% hạ tầng Dataset (`RECON_DS_*`), Lookup (`RECON_LOOKUP_CODE`), chữ ký (`webhook_sig.py`), mã hóa (`crypto.py`), audit (`write_audit_log`) và hàng đợi worker (`worker/relay_runner.py`).
- Mặc định `DELETE_POLICY = SOFT_DELETE` (`__IS_DELETED = 'Y'`, `__DELETED_AT`) để bảo toàn vết kiểm toán/đối soát tài chính; vẫn cho phép cấu hình `HARD_DELETE` khi Admin chủ động chọn.
- Hỗ trợ cả 2 cơ chế xác định thao tác: theo **field trong payload** (vd `"action": "INSERT"|"UPDATE"|"DELETE"`) hoặc theo **HTTP Method** (`POST`→UPSERT/INSERT, `PUT`→UPDATE/UPSERT, `DELETE`→DELETE).

## Các bước

### Bước 1 — Schema CSDL (`RECON_INBOUND_API*`), Dataset Soft-Delete & Pydantic DTO
- Làm:
  - Khai báo 3 bảng `RECON_INBOUND_API`, `RECON_INBOUND_API_TARGET`, `RECON_INBOUND_API_LOG` trong `app/db/metadata.py`.
  - Tạo Alembic migration tương thích SQLite (batch mode) và Oracle; cập nhật `metadata_migration.py`, `schema_inspector.py` và chạy `uv run poe schema-introspect`.
  - Tạo `app/schemas/inbound_api.py` (DTO cấu hình API, Validation Rule JSON DSL, Multi-target mapping, Dry-run result, HTTP 422 error payload) và bổ sung mã lỗi `INGEST_*` vào `app/schemas/errors.py`.
- Test viết trước: `tests/unit/test_inbound_api_schema.py` (migration `upgrade → downgrade → upgrade`, unique `(API_ID, IDEMPOTENCY_KEY)`, validation DTO chặn `UPDATE`/`DELETE` thiếu business key và chặn tên bảng ngoài `RECON_DS_*`, kiểm tra `schema-introspect` drift = 0).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_api_schema.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py -q`, `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Động cơ Validate Payload động (`app/engine/payload_validator.py`)
- Làm:
  - Xây dựng bộ validate thuần Python (không `eval()`) hỗ trợ: field rules (`required`, `type`, `min/max`, `regex`, `enum`, `date_format`), `in_lookup(lookup_type)` (nạp theo lô), conditional `when/then`, cross-field comparison & aggregate `sum(child_path.expr)` bằng `Decimal`, và referential check `exists_in(dataset_code, key_col)` (nạp theo lô dùng `chunked_ints`).
  - Trả cấu trúc lỗi chuẩn hóa `422` theo từng bản ghi/đường dẫn trường.
- Test viết trước: `tests/unit/test_payload_validator.py` (đủ các loại rule, tính tổng `Decimal` không sai số float, kiểm tra Lookup, kiểm tra tồn tại khóa cha `O2C_ORDER`, chặn biểu thức độc hại/lồng quá sâu).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_payload_validator.py -q` → xanh.

### Bước 3 — Mở rộng `dataset_writer.py`: Action-driven DML, Soft/Hard Delete & Ghi Cha–Con nguyên tử
- Làm:
  - Mở rộng `app/engine/dataset_writer.py` (và `app/schemas/dataset.py`): đảm bảo tự bổ sung cột `__IS_DELETED`, `__DELETED_AT`, `__EVENT_VERSION` khi cần; thêm chế độ `DELETE` (Soft/Hard), `ACTION_DRIVEN`, `REPLACE_BY_PARENT_KEY`; kiểm soát khóa nghiệp vụ không rỗng và chống out-of-order theo `EVENT_VERSION`.
  - Xây dựng hàm `execute_multi_target_write(...)` chạy toàn bộ Cha + Con trong 1 transaction nguyên tử (`_atomic_tx`), rollback trọn vẹn khi dòng con lỗi.
- Test viết trước: `tests/unit/test_dataset_writer_crud_parent_child.py` (INSERT/UPDATE/UPSERT/SOFT_DELETE/HARD_DELETE, rollback cả Cha khi Con lỗi, bỏ qua gói tin out-of-order cũ hơn, chặn khóa rỗng).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_dataset_writer_crud_parent_child.py tests/unit/test_dataset_core.py -q` → xanh.

### Bước 4 — Tầng Service (`app/services/inbound_api.py`), FastAPI `/api/v1/ingest/{api_code}` & Worker ASYNC
- Làm:
  - Xây dựng `app/services/inbound_api.py`: CRUD cấu hình (RBAC `ADMIN`/`TEMPLATE_OWNER`, khóa sửa/xóa khi `IS_ACTIVE='Y'` theo `SEC-001`, Fernet secret, `RECON_AUDIT_LOG`), thực thi `ingest_payload(...)` (cả `SYNC` và `ASYNC`), `dry_run_inbound_api(...)` (validate + preview câu lệnh DML không ghi DB), `replay_inbound_log(...)`, `purge_inbound_logs(...)`.
  - Tạo `relay_api/ingest_routes.py` và mount vào `relay_api/main.py` (`POST`/`PUT`/`DELETE /api/v1/ingest/{api_code}`, streaming guard `413`, trả `200`/`202`/`401`/`403`/`409`/`422`).
  - Tích hợp xử lý hàng đợi `ASYNC` vào `worker/relay_runner.py` (claim nguyên tử SQLite/Oracle, Post-Action Outbound Event Bus / kích hoạt đối soát).
- Test viết trước: `tests/integration/test_inbound_api_o2c_flow.py` (kịch bản Order-to-Cash đầu-cuối: tạo/sửa/xóa mềm Order + Lines Cha–Con qua `SYNC`, từ chối `422` khi lệch tổng tiền hoặc sai mã Lookup hoặc thiếu `order_no` ở Invoice, chạy `ASYNC` 202 + Worker + Idempotency + Replay, kiểm tra RBAC & `security-check`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_inbound_api_schema.py tests/unit/test_payload_validator.py tests/unit/test_dataset_writer_crud_parent_child.py tests/integration/test_inbound_api_o2c_flow.py -q` → xanh.

## Chấp nhận khi
- [ ] Chìa endpoint `/api/v1/ingest/{api_code}` trên FastAPI hỗ trợ `POST`/`PUT`/`DELETE`, xác thực `HMAC_SHA256`/`BEARER_TOKEN`/`API_KEY`, chống trùng `Idempotency-Key`, giới hạn payload `413`.
- [ ] Validate payload cấu hình hóa chạy đầy đủ: field, `in_lookup`, điều kiện `when/then`, luật chéo + tổng dòng con bằng `Decimal`, kiểm tra tồn tại khóa cha (`exists_in`), trả HTTP `422` rõ từng lỗi.
- [ ] Tự động thực thi `INSERT` / `UPDATE` / `UPSERT` / `DELETE` (Soft mặc định / Hard tùy chọn) trên 1 hoặc nhiều bảng Cha–Con trong 1 transaction nguyên tử, có chống out-of-order và chỉ cho phép ghi vào `RECON_DS_*`.
- [ ] Kịch bản kiểm thử tích hợp trọn luồng **Order-to-Cash** (Order + Lines → Shipment → Invoice → Payment) chạy hoàn toàn bằng cấu hình, không viết code riêng theo nghiệp vụ.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test` xanh.

### Data Model Impact
- [ ] Migration cập nhật (Alembic chạy được trên SQLite batch mode và Oracle).
- [ ] DB model cập nhật (`RECON_INBOUND_API`, `RECON_INBOUND_API_TARGET`, `RECON_INBOUND_API_LOG`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Khi bên thứ 3 gửi 1 batch nhiều bản ghi ở chế độ `SYNC` và có 1 bản ghi vi phạm validation: ưu tiên **ALL_OR_NOTHING** (từ chối cả request trả `422`, mặc định khuyến nghị cho tài chính/O2C) hay cho phép tùy chọn **PARTIAL_OK** (`207 Multi-Status` ghi dòng đạt, trả danh sách dòng lỗi)?
- Xác thực `OAUTH2_CLIENT_CREDENTIALS` / `API_KEY` ngoài `HMAC_SHA256` & `BEARER_TOKEN` có cần bổ sung ngay trong GĐ1 của task 1015 hay chỉ cần `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY` trước?
