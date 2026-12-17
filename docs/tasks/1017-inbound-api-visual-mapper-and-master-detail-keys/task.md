# 1017-inbound-api-visual-mapper-and-master-detail-keys — Nâng cấp /inbound-apis: Trình thiết kế Mapping & Validate kéo-thả 3 cột (kiểu Task 126) + Động cơ Business Logic & Master–Detail ID tự sinh

- Ngày tạo: 2026-12-17
- Giai đoạn: GĐ3 (Mở rộng Tích hợp & Nền tảng)
- Phụ thuộc: 17, 19, 31, 101, 115, 120, 121, 122, 126, 1014, 1015, 1016
- Nhánh git: feat/1017-inbound-api-visual-mapper-and-master-detail-keys

## Mục tiêu
Nâng cấp toàn diện phân hệ **Inbound Data API Studio (`/inbound-apis`)** và động cơ thực thi phía dưới (Tasks 1015 & 1016) để giải quyết trọn vẹn 4 bài toán thực tế khi tích hợp ERP/CRM/kế toán mà **không đổi DB schema** và **tương thích ngược 100%** với toàn bộ cấu hình O2C / P2P hiện có:
1. **Gom giao diện Luật Validate & Mapping Cha–Con thành 1 sub-tab `Mapping & Validate` + Modal kéo-thả 3 cột (`size="95%"`)** theo mẫu Task 126 (`webhook_payload_mapper`: pure DOM clientside + debounced server-side Live Preview, mượt ở `1440×900` & `1366×768` Sáng/Tối).
2. **Validate Rule theo từng JSON field (nhiều rule độc lập trên cùng 1 field + phạm vi hành động `apply_on_actions`)**: tránh lỗi `422` vô lý khi `DELETE` chỉ gửi khóa nghiệp vụ, cho phép đặt thông điệp lỗi và điều kiện `when` riêng cho từng quy tắc.
3. **Động cơ Mapping 6 nguồn Business Logic an toàn (0 `eval`), cờ `write_on`, Hook Registry có kiểm soát và hoàn thiện CRUD**: xử lý chuẩn cột DB không có trong payload (`CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`, `PARENT_REF`), phân biệt trường vắng mặt (`KEEP_OLD`) vs gửi `null` tường minh (`SET_NULL`/`USE_DEFAULT`) khi `UPDATE`, chặn trùng khóa `409 Conflict` khi `INSERT`, và Cascade `DELETE` trong cùng 1 transaction.
4. **Pipeline Master–Detail tuần tự lan truyền ID tự sinh (`__ID` / `AUTO_KEY`)**: ghi Master (bước 1) → truy vấn lô (`chunked <= 500`, không dùng `lastrowid`, chạy chuẩn cả SQLite & Oracle) lấy map `{business_key -> {__ID, AUTO_KEY, các cột tham chiếu}}` → bơm `PARENT_REF` (`$parent.__ID`, `$parent.<COL>`) xuống Detail (bước 2+) trong cùng 1 `_atomic_tx`.

## Phạm vi
- **1. Validate Rule theo từng JSON field (nhiều rule/field + `apply_on_actions` + `when`)**:
  - Mở rộng `app/schemas/inbound_api.py`:
    - `FieldValidationRule` bổ sung các trường tùy chọn (mặc định `None`, tương thích ngược 100%): `rule_id` / `name` (định danh hiển thị khi có nhiều rule trên cùng `(records_path, field)`), `when: dict[str, Any] | None = None` (dùng lại `_validate_condition_node`), `apply_on_actions: list[ActionLiteral] | None = None` (`INSERT` / `UPDATE` / `DELETE`; bỏ trống = áp dụng cho mọi hành động).
    - `ConditionalRule`, `CrossFieldRule`, `ReferentialCheckRule` cũng bổ sung tùy chọn `apply_on_actions: list[ActionLiteral] | None = None` để bỏ qua sạch các luật không áp dụng khi chạy `DELETE`.
    - Bổ sung mã lỗi `INGEST_API_CONFLICT` (`409`) vào `app/schemas/errors.py`.
  - Nâng cấp `app/engine/payload_validator.py`:
    - Nhận thêm ngữ cảnh phân giải hành động từng bản ghi (`row_actions` hoặc `action_cfg` + `http_method`), chỉ thực thi các rule khớp `apply_on_actions` và điều kiện `when` của bản ghi đó.
    - Hỗ trợ đầy đủ nhiều `FieldValidationRule` độc lập cho cùng `(records_path, field)`, mỗi rule sinh lỗi `PayloadValidationError` kèm `message` riêng.
- **2. Động cơ Mapping 6 nguồn Business Logic, `write_on` & Hook Registry (`app/engine/inbound_mapping.py` & `app/engine/inbound_hooks.py`)**:
  - Chuẩn hóa đặc tả `field_mapping[COL_NAME]` trong `app/schemas/inbound_api.py` (tương thích ngược hoàn toàn dạng chuỗi `{COL: "$.path"}` và dạng object `{COL: {"path": ..., "default": ..., "norm": ...}}` cũ) sang `FieldMappingSpec` hỗ trợ **6 nguồn an toàn (0 `eval`)**:
    1. `PAYLOAD`: `path` (JSONPath), `norm` (danh sách phép chuẩn hóa sẵn có), `default`, `missing_policy` (`KEEP_OLD` | `SET_NULL` | `USE_DEFAULT`; mặc định `KEEP_OLD` khi `UPDATE`, `USE_DEFAULT` khi `INSERT`).
    2. `CONSTANT`: hằng số cố định (`value`).
    3. `SYSTEM`: biến hệ thống an toàn được whitelist (`$now_vn`, `$now_utc`, `$today_vn`, `$uuid4`, `$ulid`, `$api_code`, `$idempotency_key`, `$batch_id`, `$http_method`).
    4. `EXPR`: biểu thức tính toán `Decimal` / chuỗi dựa trên AST whitelist nghiêm ngặt (tái sử dụng kiến trúc chống RCE của `payload_validator.py`, giới hạn số node/độ sâu): toán tử `+`, `-`, `*`, `/` (chia bằng `Decimal`, chống chia 0 có kiểm soát) và các hàm thuần `round`, `coalesce`, `concat`, `if_else`; cho phép tham chiếu trường payload, cột đã ánh xạ hoặc biến `$parent.*` / `$system`.
    5. `LOOKUP_DERIVE`: tra cứu bổ sung theo lô (`chunked_values <= 500`, 0 N+1) từ `RECON_LOOKUP_CODE` (theo `lookup_type`, khớp `code`/`label` → lấy cột mục tiêu) hoặc từ bảng `RECON_DS_*` (bắt buộc qua `validate_dataset_table_name` + `validate_dataset_col_name`, loại dòng `__IS_DELETED = 'Y'` khi bảng có cột vòng đời).
    6. `AUTO_KEY` (`UUIDV7` | `ULID` | `DB_IDENTITY`) và `PARENT_REF` (`$parent.__ID`, `$parent.<COL>`).
  - Thêm cờ `write_on` trên từng cột ánh xạ: `ALWAYS` (mặc định) | `INSERT_ONLY` | `UPDATE_ONLY` | `IGNORE` để bảo vệ các cột chỉ khởi tạo lúc tạo mới (`CREATED_AT`, `STATUS` mặc định, khóa `AUTO_KEY` cũ) khỏi bị ghi đè trong lệnh `UPDATE` / `UPSERT`.
  - Tạo **Hook Registry có kiểm soát (`app/engine/inbound_hooks.py`)**: đăng ký whitelist hàm chuyển đổi/hậu xử lý theo `hook_code` (lưu `hook_code` trong cấu hình JSON sẵn có, không đổi DB schema, không dynamic import chuỗi tự do); cung cấp tối thiểu 1 hook chuẩn tái sử dụng (ví dụ `NOOP` / chuẩn hóa nghiệp vụ mẫu) và API tra cứu danh sách hook đã đăng ký cho UI.
- **3. Hoàn thiện CRUD & Pipeline Master–Detail tuần tự lan truyền ID tự sinh**:
  - Nâng cấp `app/engine/dataset_writer.py`, `app/services/inbound_api.py` và `relay_api/ingest_routes.py`:
    - **`INSERT`**: kiểm tra trùng khóa nghiệp vụ theo lô (`chunked <= 500`) trước khi ghi → nếu tồn tại bản ghi trùng khóa đang hoạt động, ném xung đột `ErrorCode.INGEST_API_CONFLICT` và phản hồi **HTTP `409 Conflict`** (không ghi đè ngầm, không chèn trùng).
    - **`UPDATE` (JSON Merge Patch / partial update)**: theo dõi tập cột thực sự có mặt trên từng bản ghi (`row_present_cols`) + cờ `write_on` (`INSERT_ONLY` bỏ qua khi UPDATE, `UPDATE_ONLY` chỉ ghi khi UPDATE):
      - Field vắng mặt trong JSON → xử lý theo `missing_policy` (`KEEP_OLD` giữ nguyên giá trị DB cũ; `SET_NULL` xóa về `NULL`; `USE_DEFAULT` gán `default`).
      - Field có mặt tường minh với giá trị `null` → `SET_NULL` (hoặc `USE_DEFAULT` nếu cấu hình yêu cầu).
      - Với Detail `REPLACE_BY_PARENT_KEY` khi Master là `UPDATE`: nếu payload `UPDATE` **không chứa key mảng con** (ví dụ không gửi `lines`) thì **giữ nguyên toàn bộ dòng con hiện có**; chỉ xóa & thay thế khi key mảng con xuất hiện tường minh trong payload (kể cả mảng rỗng `[]`).
    - **`DELETE`**: hỗ trợ `SOFT_DELETE` và `HARD_DELETE`, đồng thời **Cascade xuống Detail** trong cùng 1 transaction (truy vấn sẵn `{business_key -> {__ID, AUTO_KEY, referenced_cols}}` của Master **trước** khi xóa Master để Cascade hoạt động chính xác ngay cả với `HARD_DELETE`).
    - **Pipeline Master–Detail tuần tự trong `_atomic_tx`**:
      - Thay vì dựng trước toàn bộ DataFrame cho mọi target trước khi chạy DB, thực thi tuần tự từng bước `step_order` trong **1 transaction duy nhất**:
        1. Đánh giá mapping + ghi Master (bước 1).
        2. Thực hiện 1 lượt `SELECT` theo lô (`chunked <= 500`, tương thích SQLite & Oracle, **không dùng `lastrowid`**) theo tập khóa nghiệp vụ đã ghi/cập nhật để xây `parent_context_map = {business_key -> {"__ID": ..., <AUTO_KEY>: ..., <referenced_cols>: ...}}` (bảo đảm khi `UPDATE`/`UPSERT` tái sử dụng đúng `__ID`/`AUTO_KEY` hiện hữu).
        3. Bơm `PARENT_REF` (`$parent.__ID`, `$parent.<COL>`) vào từng dòng Detail (bước 2+), đánh giá nốt các cột `EXPR`/`LOOKUP_DERIVE` phụ thuộc cha, rồi thực thi `REPLACE_BY_PARENT_KEY` / `ACTION_DRIVEN` / `UPSERT` / Cascade `DELETE`.
  - Cập nhật `dry_run_inbound_api` (và helper `preview_inbound_visual_mapper` cho Cột phải Modal): chạy validate theo action + mô phỏng trọn bộ 6 nguồn mapping (`AUTO_KEY`, `$parent.__ID` lấy thật từ DB nếu bản ghi Master đã tồn tại hoặc sinh giá trị mô phỏng `PREVIEW_ID_1` nếu tạo mới, `EXPR`, `LOOKUP_DERIVE`, `write_on`, `missing_policy`, phát hiện xung đột `409`) mà **tuyệt đối không commit DB**.
  - Cập nhật `app/services/inbound_api_blueprints.py`: bổ sung (hoặc nâng cấp tương thích ngược) ít nhất 1 cấu hình mẫu minh họa đầy đủ Master–Detail nối bằng ID tự sinh (`$parent.__ID`) + cột `EXPR`/`SYSTEM`/`INSERT_ONLY` + nhiều Validate Rule độc lập trên cùng 1 field kèm `apply_on_actions` (giữ nguyên toàn bộ test O2C/P2P hiện hữu xanh).
- **4. Nâng cấp UI `/inbound-apis`: Gom sub-tab `Mapping & Validate` + Modal kéo-thả 3 cột chuẩn Task 126**:
  - Trên Tab 1 (`/inbound-apis`, `app/ui/pages/inbound_apis.py`):
    - Gom 2 sub-tab cũ (`Luật Validate` và `Mapping Cha–Con`) thành **1 sub-tab duy nhất `Mapping & Validate`** (`value="mapping_validate"`): hiển thị thẻ tóm tắt gọn (sơ đồ bảng Cha–Con, số cột đã ánh xạ/tổng cột vật lý, số luật validate theo tầng, danh sách Target) + nút chính **Mở Trình thiết kế Mapping & Validate** (`size="95%"`).
    - Giữ nguyên 2 sub-tab còn lại (`Tổng quan & Auth`, `cURL & Tích hợp`) và Tab 2 (`Chạy thử Dry-Run & Mô phỏng`), Tab 3 (`Nhật ký & Hàng đợi`).
  - Tách riêng module UI tái sử dụng:
    - `app/ui/components/inbound_visual_mapper.py`: khung Modal toàn khung (`size="95%"`, khóa chiều cao tường minh không tràn ở `1366×768` & `1440×900`, không dùng hậu tố `-body` cho ID trong `dmc.Modal` theo `CAND-UI-004`, tuân thủ `UI-001`, `UI-007`, `UI-008`, `UI-014`, `UI-015`, `SEC-001`) + các callback tải ngữ cảnh, chạy Live Preview từ server và Áp dụng ngược vào nháp API trên `/inbound-apis`.
    - `app/ui/assets/inbound_visual_mapper.js`: renderer & tương tác **pure DOM** (`document.createElement` + `textContent`/`.value`, **0 `innerHTML`** chống XSS, không tạo hàng trăm `dmc.Menu` theo `UI-012`), hỗ trợ:
      - **Cột trái — Cây Payload JSON nguồn**: chọn payload mẫu có sẵn hoặc dán JSON tùy chỉnh + ô tìm kiếm tức thì + nút thu gọn/mở rộng toàn bộ; tách rõ nhánh gốc (`$`) và nhánh mảng con (`$.lines[*]`); chip kiểu dữ liệu; kéo-thả (HTML5 Drag & Drop) hoặc bấm `+` gán vào cột DB đang chọn ở Cột giữa; huy hiệu số lượng Validate Rule ngay trên từng field JSON; bấm vào field để mở panel nội tuyến thêm/sửa/xóa nhiều `FieldValidationRule` độc lập (kèm `when`, `apply_on_actions`, `message`).
      - **Cột giữa — Bảng đích Database Cha–Con & Luật cấp bản ghi**: thanh chuyển bước Target (`Bước 1: Master` → `Bước 2: Detail` → `+ Thêm bảng đích`, nút xóa/cài đặt Target: Dataset, `records_path`, `write_action_default`, `business_key_cols`, `parent_key_cols`, `delete_policy_override`, `hook_code`); tự nạp danh sách đầy đủ cột vật lý từ `RECON_DATASET_COL` (hiển thị rõ huy hiệu `BK`, `Bắt buộc`, kiểu dữ liệu); mỗi dòng cột DB hỗ trợ vùng thả Drop Target từ payload hoặc chuyển nhanh giữa 6 nguồn (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`, `PARENT_REF`) + chọn `write_on` (`ALWAYS`/`INSERT_ONLY`/`UPDATE_ONLY`/`IGNORE`) + `missing_policy` (`KEEP_OLD`/`SET_NULL`/`USE_DEFAULT`); bên dưới/chuyển đổi gọn có khu vực **Luật cấp bản ghi & Đa trường** (`When/Then`, `So sánh chéo & sum(...)`, `Khóa cha exists_in` kèm `apply_on_actions`).
      - **Cột phải — Xem trước trực tiếp (Live Preview)**: đồng bộ bản nháp qua `dash_clientside.set_props` với debounce `250ms` để gọi server-side Dry-Run chính thống; cho chọn phương thức thử (`POST`/`PUT`/`DELETE`) hoặc hành động mô phỏng; hiển thị huy hiệu `HỢP LỆ` / `N LỖI 422` / `XUNG ĐỘT 409`, danh sách lỗi theo đường dẫn JSON, và bảng/JSON kết quả từng bảng Master & Detail (hiển thị rõ cột tự sinh `__ID`/`AUTO_KEY`, công thức `EXPR`, biến `SYSTEM`, kế thừa `$parent.__ID`, và đánh dấu cột giữ nguyên khi `UPDATE`).
    - `app/ui/assets/inbound_visual_mapper.css`: 100% biến CSS trong `tokens.css` & `--mantine-*` (0 mã màu hex cứng), khóa 3 cột độc lập bằng `grid-template-rows: minmax(0, 1fr)` và `min-height: 0` xuyên suốt (`UI-010`, `E2E-001`), hoạt động sạch ở `1366×768` và `1440×900` (Sáng & Tối).
  - Cập nhật `app/engine/kb_seed_catalog.py` (nếu cần đồng bộ mô tả `SCR_INBOUND_APIS` với sub-tab `Mapping & Validate` mới).
- **5. Kiểm thử toàn diện**:
  - Unit tests cho schema mở rộng, validator đa rule + `apply_on_actions`, engine mapping 6 nguồn + AST expression + batched `LOOKUP_DERIVE` + Hook Registry, CRUD (`409` INSERT, Partial UPDATE, Cascade DELETE), và component/page UI.
  - Integration test end-to-end (SQLite + tương thích SQL Oracle) kiểm chứng Master–Detail nối bằng ID tự sinh (`__ID` & `AUTO_KEY`), `INSERT` → `409` trùng → Partial `UPDATE` giữ dòng con & giữ cột `INSERT_ONLY` → `UPDATE` có `lines` thay dòng con giữ nguyên Master `__ID` → `DELETE` (Soft & Hard) cascade xuống Detail trong cùng 1 transaction.
  - Playwright E2E trên Chromium thật (`tests/e2e/test_inbound_apis_e2e.py` mở rộng hoặc file mới) bấm đủ 100% component action trong `checklist.md`, kéo-thả thật (Drag & Drop + bấm `+`), kiểm chứng cuộn 2D ở `1440×900` (Sáng & Tối) và `1366×768` (mở sidebar trái), `rAF < 1500 ms`, 0 lỗi console / HTTP `>= 400`.

## Ngoài phạm vi
- Không thay đổi database schema (không tạo bảng mới, không tạo migration Alembic mới; tận dụng nguyên vẹn các cột JSON hiện có `VALIDATION_RULES_JSON`, `FIELD_MAPPING_JSON`, `PARENT_KEY_INHERIT_JSON`, `POST_ACTION_CONFIG_JSON` trên `RECON_INBOUND_API` và `RECON_INBOUND_API_TARGET`).
- Không cho phép `eval()`, `exec()`, hay dynamic import tên hàm Python từ dữ liệu DB (mọi biểu thức `EXPR` đi qua AST whitelist; mọi Hook phải nằm trong whitelist tĩnh của `app/engine/inbound_hooks.py`).
- Không bỏ hay làm gãy các tính năng hiện có của Task 1015/1016 (OAuth2 Client Credentials, Dry-Run tab, Logs/Replay/Purge tab, 2 bộ mẫu O2C & P2P, khóa sửa khi đang bật `SEC-001`).

## Thiết kế
- `designs/reference/preview-fluent.html` (Fluent Compact + Master–Detail)
- `app/ui/assets/webhook_payload_mapper.css` (mẫu chuẩn Modal 3 cột cuộn độc lập Task 126)
- `designs/components/AppShell`
- `designs/components/Tabs`
- `designs/components/Modal`
- `designs/components/DataGrid`
- `designs/components/StatusChip`
- `designs/components/CodeBlock`
- `designs/components/Alert`
- `designs/components/EmptyState`
- `designs/components/Button`
- `designs/components/Field`

## Spec liên quan
- `docs/specs/05_services_pages.md`
- `docs/specs/06_security_ops.md`
- `docs/tasks/126-visual-webhook-payload-mapper/task.md`
- `docs/tasks/1015-inbound-data-api-engine/task.md`
- `docs/tasks/1016-inbound-data-api-studio-o2c/task.md`
- `.agents/rules/ui-dash.md`
- `.agents/rules/security.md`
- `.agents/rules/database.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/components/webhook_payload_mapper.py`, `app/ui/assets/webhook_payload_mapper.js`, `app/ui/assets/webhook_payload_mapper.css` (Task 126): mẫu chuẩn đã kiểm chứng cho Modal kéo-thả 3 cột cuộn dọc độc lập (`UI-010`, `E2E-001`), pure DOM không `innerHTML`, `dash_clientside.set_props` debounce `250ms` gọi server render Live Preview chính thống.
  - `app/engine/payload_validator.py` & `app/schemas/inbound_api.py` (Task 1015): đã có bộ đánh giá AST whitelist cho số học `Decimal` và cấu trúc điều kiện `when` (`and`/`or`/`eq`/`neq`/`in`/`empty`/`not_empty`/`gt`/`gte`/`lt`/`lte`), cùng batched `chunked_values` tra cứu `RECON_LOOKUP_CODE` và `RECON_DS_*`.
  - `app/engine/dataset_ddl.py` & `app/db/dialect.py` (Tasks 120 & 1015): mọi bảng `RECON_DS_*` đều có sẵn cột tự tăng `"__ID"` (`INTEGER PRIMARY KEY AUTOINCREMENT` trên SQLite, `NUMBER(19) GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` trên Oracle) và 3 cột vòng đời `__IS_DELETED`, `__DELETED_AT`, `__EVENT_VERSION`.
  - `app/engine/dataset_writer.py` & `app/services/inbound_api.py` (Tasks 1015 & 1016): đã có `_atomic_tx`, `execute_multi_target_write`, `dry_run_inbound_api`, `list_inbound_studio_metadata` (trả sẵn danh sách cột vật lý `RECON_DATASET_COL` không N+1) và `app/ui/pages/inbound_apis.py`.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Oracle Integration Cloud (OIC) Visual Mapper** | Giao diện kéo-thả trực quan theo cây nguồn → cây đích, có hàm biến đổi tích hợp và tra cứu Lookup chuẩn doanh nghiệp ERP (O2C/P2P), dễ kiểm soát bởi BA. | Nền tảng XSLT 2.0 nặng, cứng nhắc với JSON bán phần (`PATCH`/partial update), gỡ lỗi runtime khó khi lan truyền khóa tự sinh đa tầng. | Áp dụng bố cục **Cây JSON nguồn → Danh sách cột DB đích** theo từng tầng Target (Master → Detail), tích hợp trực tiếp **Validate badge trên field nguồn** và **tra cứu Lookup/Dataset theo lô**. |
| **Workato / Make.com Recipe Studio** | Trải nghiệm kéo-thả data pill cực nhanh, xử lý Master–Detail theo chuỗi bước tuần tự (*Ghi Master → Lấy ID → Ghi Detail*) rất trực quan và dễ hiểu. | Khi mảng lồng sâu dễ phình số bước lặp và gọi DB/API lẻ từng dòng trong vòng lặp (N+1), khó đảm bảo giao dịch nguyên tử 1 transaction. | Áp dụng **Pipeline tuần tự theo `step_order`** nhưng chạy **100% theo lô (`chunked <= 500`) trong 1 `_atomic_tx` duy nhất**, truy vấn ngược `{business_key -> {__ID, AUTO_KEY}}` 1 lượt thay vì lặp từng dòng hay dùng `lastrowid`. |
| **MuleSoft DataWeave + chuẩn RFC 7386 (JSON Merge Patch) / Hasura Nested Writes** | Tách rạch ròi ngữ nghĩa *vắng mặt field* vs *gửi `null` tường minh*, biểu thức chuyển đổi mạnh, hỗ trợ nested upsert & tạo khóa trong bộ nhớ cực sạch. | DataWeave hoàn toàn viết code (không kéo-thả cho BA); Hasura/ORM dựa vào `RETURNING`/`lastrowid` dễ vướng khác biệt SQLite ↔ Oracle khi bulk upsert. | Chắt lọc **6 nguồn ánh xạ khai báo + AST Expression whitelist (0 `eval`)**, **theo dõi hiện diện field từng dòng** (`KEEP_OLD` vs `SET_NULL`) + cờ `write_on`, và **truy vấn khóa cha theo lô** tương thích tuyệt đối cả SQLite lẫn Oracle. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/engine/inbound_mapping.py`: động cơ biên dịch & đánh giá 6 nguồn ánh xạ (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`/`PARENT_REF`), chuẩn hóa tương thích ngược `field_mapping` cũ ↔ mới, theo dõi hiện diện field từng dòng — có thể tái sử dụng cho cả `integrations.py` (Task 121) và `ocr_ingest` (Task 130) khi cần ánh xạ JSON sang `RECON_DS_*`.
    - `app/engine/inbound_hooks.py`: Hook Registry dạng decorator/dict tĩnh theo `hook_code`, dùng chung cho các luồng nạp dữ liệu cần nghiệp vụ mở rộng an toàn có kiểm soát.
    - `app/ui/components/inbound_visual_mapper.py` + `inbound_visual_mapper.js` + `inbound_visual_mapper.css`: component Modal kéo-thả 3 cột độc lập (không import `app/ui/pages/*`), chỉ nhận metadata Dataset/Lookup và bản nháp cấu hình API.
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Danh sách 6 nguồn mapping (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`/`PARENT_REF`), danh sách biến `$system` (`$now_vn`, `$now_utc`, `$today_vn`, `$uuid4`, `$ulid`, `$api_code`, `$idempotency_key`, `$batch_id`, `$http_method`), cờ `write_on` (`ALWAYS`/`INSERT_ONLY`/`UPDATE_ONLY`/`IGNORE`) và `missing_policy` (`KEEP_OLD`/`SET_NULL`/`USE_DEFAULT`): là hợp đồng engine cố định để validate fail-closed bằng Pydantic v2.
    - Tập hàm AST whitelist (`round`, `coalesce`, `concat`, `if_else`) và giới hạn tên bảng `RECON_DS_*` + `chunk <= 500`: chốt an toàn bắt buộc chống RCE, SQL Injection và giới hạn `IN (...)` trên Oracle (`DB-002`).

## Quyết định kiến trúc
- **0 thay đổi DB schema & Tương thích ngược 100%**:
  - Giữ nguyên 3 bảng `RECON_INBOUND_API`, `RECON_INBOUND_API_TARGET`, `RECON_INBOUND_API_LOG`.
  - Trường `field_mapping` trên `RECON_INBOUND_API_TARGET` chấp nhận đồng thời dạng chuỗi cũ (`{"ORDER_NO": "$.order_no"}`), dạng object cũ (`{"ORDER_NO": {"path": "$.order_no", "default": ...}}`) và dạng v2 (`{"ORDER_NO": {"source": "PAYLOAD", "path": "$.order_no", "write_on": "ALWAYS", "missing_policy": "KEEP_OLD"}}`).
  - `hook_code` được lưu trong cấu hình JSON sẵn có (ví dụ `POST_ACTION_CONFIG_JSON` hoặc khóa chuẩn hóa trong `ACTION_MODE_CONFIG_JSON` / metadata target) không cần cột mới.
- **Pipeline Master–Detail không dùng `lastrowid` (chuẩn SQLite ↔ Oracle)**:
  - Sau khi ghi Master (bước 1) trong `_atomic_tx`, hệ thống thực hiện **1 truy vấn `SELECT` theo lô (`chunked_values <= 500`)** dựa trên khóa nghiệp vụ của Master để lấy `{"__ID", <AUTO_KEY>, <các cột Detail tham chiếu>}` cho toàn bộ bản ghi vừa `INSERT` / `UPDATE` / `UPSERT`.
  - Với nhánh `DELETE` (cả `SOFT_DELETE` lẫn `HARD_DELETE`), hệ thống **truy vấn trước** map `{business_key -> {__ID, AUTO_KEY, referenced_cols}}` của Master trước khi thực hiện xóa Master để bước Detail phía sau có đủ khóa cha thực hiện Cascade Delete trong cùng 1 transaction.
- **Tách rõ hiện diện trường khi `UPDATE` & bảo vệ dòng con khi thiếu mảng con**:
  - Đánh giá ánh xạ trả về cả giá trị lẫn `present_cols: set[str]` cho từng dòng; `_write_dataframe_on_conn` khi xây câu lệnh `UPDATE` chỉ đưa vào `SET` các cột hợp lệ theo `write_on` (`ALWAYS` / `UPDATE_ONLY`) và hiện diện (hoặc có `missing_policy` là `SET_NULL` / `USE_DEFAULT`), đảm bảo không bao giờ ghi đè `NULL` lên cột không gửi hoặc cột `INSERT_ONLY`.
  - Với Target con dùng `REPLACE_BY_PARENT_KEY`, khi bản ghi cha đang thực thi `UPDATE`, hệ thống kiểm tra khóa đường dẫn mảng con có xuất hiện tường minh trong object cha hay không (`_path_key_present`); nếu vắng mặt thì bỏ qua bước thay thế dòng con cho bản ghi cha đó (giữ nguyên dữ liệu con).
- **UI/UX chuẩn Task 126 & kho bài học `docs/ai-memory/`**:
  - Tuân thủ triệt để `UI-001` (không import chéo `pages/`), `UI-007` (label sạch), `UI-008` (canh giữa Switch/Checkbox), `UI-010` & `E2E-001` (khóa chiều cao tường minh + 3 cột cuộn độc lập `minmax(0, 1fr)`), `UI-011` (đồng bộ State 0ms khi Áp dụng từ Modal), `UI-012` (pure DOM clientside, không phình Dash tree, `rAF < 1500ms`), `UI-014` (không Alert thừa), `UI-015` (không vòng lặp pattern-matching `ALL`), `SEC-001` (khóa chỉnh sửa khi API đang bật), `API-001` (không tự ý ghi đè cấu hình người dùng), `CAND-UI-004` (không ID hậu tố `-body` trong `dmc.Modal`).

## Các bước

### Bước 1 — Nâng cấp Schema DTO & Động cơ Validate đa rule theo field + hành động (`apply_on_actions`)
- Làm:
  - Mở rộng `app/schemas/inbound_api.py`: thêm `rule_id`/`name`, `when`, `apply_on_actions` vào `FieldValidationRule` (và `apply_on_actions` vào `ConditionalRule`, `CrossFieldRule`, `ReferentialCheckRule`); bổ sung `FieldMappingSpec` (6 nguồn + `write_on` + `missing_policy` + normalizer tương thích ngược dạng cũ) và `hook_code` tùy chọn; thêm `ErrorCode.INGEST_API_CONFLICT` vào `app/schemas/errors.py`.
  - Nâng cấp `app/engine/payload_validator.py`: hỗ trợ nhận ngữ cảnh action từng bản ghi, lọc rule theo `apply_on_actions` và `when` trên từng `FieldValidationRule`, hỗ trợ nhiều rule độc lập cho cùng `(records_path, field)` với `message` riêng.
- Test viết trước: mở rộng `tests/unit/test_inbound_api_schema.py` và `tests/unit/test_payload_validator.py` (nhiều rule trên 1 field, `apply_on_actions=["INSERT","UPDATE"]` bỏ qua khi `DELETE`, `when` trên field rule, tương thích ngược toàn bộ O2C/P2P cũ, chặn biểu thức/cấu hình không hợp lệ).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_api_schema.py tests/unit/test_payload_validator.py -q` → xanh 100%.

### Bước 2 — Động cơ Mapping 6 nguồn (`inbound_mapping.py`), AST Expression, Batched `LOOKUP_DERIVE` & Hook Registry (`inbound_hooks.py`)
- Làm:
  - Tạo `app/engine/inbound_mapping.py`: chuẩn hóa `field_mapping` cũ ↔ mới, đánh giá 6 nguồn (`PAYLOAD` có phân biệt vắng mặt vs explicit `null`, `CONSTANT`, `SYSTEM` với 9 biến whitelist, `EXPR` qua AST whitelist `Decimal`/chuỗi không `eval`, `LOOKUP_DERIVE` tra cứu theo lô `<= 500` trên `RECON_LOOKUP_CODE` và `RECON_DS_*`, `AUTO_KEY` `UUIDV7`/`ULID`/`DB_IDENTITY`, `PARENT_REF` `$parent.__ID`/`$parent.<COL>`), và trả về bản ghi đã ánh xạ kèm metadata hiện diện cột & cờ `write_on`.
  - Tạo `app/engine/inbound_hooks.py`: Hook Registry có kiểm soát theo `hook_code` whitelist + hàm tra cứu danh mục hook.
- Test viết trước: tạo `tests/unit/test_inbound_mapping.py` (đủ 6 nguồn, `EXPR` Decimal/chuỗi & chống RCE/chia 0/lồng sâu, `LOOKUP_DERIVE` theo lô 0 N+1 & chặn bảng ngoài `RECON_DS_*`, phân biệt thiếu key vs explicit `null`, cờ `write_on`, Hook Registry từ chối `hook_code` lạ).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_mapping.py -q` → xanh 100%.

### Bước 3 — Hoàn thiện CRUD (`409`, Partial UPDATE, Cascade DELETE), Pipeline Master–Detail ID tự sinh & Service Preview + Blueprint mẫu
- Làm:
  - Nâng cấp `app/engine/dataset_writer.py`:
    - `INSERT` kiểm tra trùng khóa nghiệp vụ theo lô (`<= 500`) → ném `ErrorCode.INGEST_API_CONFLICT` (`409`).
    - `UPDATE` / `UPSERT` tôn trọng `row_present_cols`, `missing_policy` (`KEEP_OLD` vs `SET_NULL` vs `USE_DEFAULT`) và `write_on` (`INSERT_ONLY` / `UPDATE_ONLY` / `IGNORE`).
    - `execute_multi_target_write` (hoặc pipeline step-by-step trong `_atomic_tx`) hỗ trợ callback/hook giữa các bước: đọc lô `{business_key -> {__ID, AUTO_KEY, referenced_cols}}` sau bước Master (và đọc trước khi Master `DELETE` để Cascade Delete Detail kể cả `HARD_DELETE`), bơm `PARENT_REF` vào Detail, giữ nguyên Detail khi `UPDATE` Master không gửi key mảng con.
  - Nâng cấp `app/services/inbound_api.py` & `relay_api/ingest_routes.py`:
    - Ánh xạ `ErrorCode.INGEST_API_CONFLICT` sang HTTP `409 Conflict`.
    - Nối Pipeline tuần tự Master → Detail, gọi Hook Registry an toàn (nếu cấu hình), cập nhật `dry_run_inbound_api` + thêm service preview `preview_inbound_visual_mapper(ctx, ...)` (RBAC `@requires_menu("inbound_apis")`, không commit DB, hiển thị rõ kết quả từng bảng Master/Detail, giá trị tự sinh & lỗi `422`/`409`).
  - Cập nhật `app/services/inbound_api_blueprints.py`: bổ sung cấu hình mẫu minh họa Master–Detail nối bằng `$parent.__ID` + cột `EXPR`/`SYSTEM`/`INSERT_ONLY` + nhiều rule trên cùng 1 field + `apply_on_actions` (tương thích ngược toàn bộ mẫu O2C & P2P cũ).
- Test viết trước: mở rộng `tests/unit/test_dataset_writer_crud_parent_child.py`, `tests/unit/test_inbound_api_blueprints.py` và tạo/mở rộng `tests/integration/test_inbound_api_master_detail_autokey_flow.py` (test đủ vòng đời `INSERT` → `409` trùng → Partial `UPDATE` giữ Detail & cột `INSERT_ONLY` → `UPDATE` thay Detail tái sử dụng đúng Master `__ID` → `DELETE` Soft & Hard cascade xuống Detail + rollback nguyên tử khi Detail lỗi).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_dataset_writer_crud_parent_child.py tests/unit/test_inbound_api_blueprints.py tests/integration/test_inbound_api_o2c_flow.py tests/integration/test_inbound_api_master_detail_autokey_flow.py -q` → xanh 100%.

### Bước 4 — Giao diện `/inbound-apis`: Gom sub-tab `Mapping & Validate` & Modal kéo-thả 3 cột chuẩn Task 126
- Làm:
  - Tạo `app/ui/components/inbound_visual_mapper.py`, `app/ui/assets/inbound_visual_mapper.js`, `app/ui/assets/inbound_visual_mapper.css`:
    - Modal toàn khung (`size="95%"`, 0 ID hậu tố `-body`, 100% design tokens, 3 cột cuộn độc lập `minmax(0, 1fr)`).
    - Cột trái: dán/chọn JSON mẫu, tìm kiếm, thu gọn/mở rộng, tách nhánh gốc & mảng con, kéo-thả & nút `+`, badge số Validate Rule trên từng field JSON, panel nội tuyến thêm/sửa/xóa nhiều rule độc lập trên 1 field (kèm `when`, `apply_on_actions`, `message`).
    - Cột giữa: thanh bước Target (`Master` → `Detail` → `+ Thêm bảng đích`), nạp sẵn cột từ `RECON_DATASET_COL` (huy hiệu `BK`, `Bắt buộc`, kiểu), chọn 6 nguồn Business Logic + `write_on` + `missing_policy` + kéo thả từ cột trái, khu vực Luật cấp bản ghi (`When/Then`, `So sánh chéo & sum(...)`, `Khóa cha exists_in`) & `hook_code`.
    - Cột phải: Live Preview debounced `250ms` từ server-side Dry-Run, chọn method/action mô phỏng, badge `HỢP LỆ` / `N LỖI 422` / `XUNG ĐỘT 409`, kết quả bản ghi Master & Detail.
    - Khóa chỉnh sửa trong Modal khi API đang bật (`SEC-001`) hoặc không có quyền chỉnh sửa.
  - Cập nhật `app/ui/pages/inbound_apis.py` & `app/ui/components/inbound_api_builders.py`: gom 2 sub-tab `Luật Validate` và `Mapping Cha–Con` thành 1 sub-tab `Mapping & Validate` (tóm tắt sơ đồ Cha–Con, số cột ánh xạ, số luật validate + nút mở Modal 3 cột) và đồng bộ 2 chiều với nháp API (`UI-011`, `UI-015`).
  - Cập nhật `app/engine/kb_seed_catalog.py` nếu cần để khớp cấu trúc 3 sub-tab mới của `SCR_INBOUND_APIS`.
- Test viết trước: tạo `tests/unit/test_inbound_visual_mapper_ui.py` và cập nhật `tests/unit/test_page_inbound_apis.py`, `tests/unit/test_inbound_api_builders.py` (kiểm tra `node --check app/ui/assets/inbound_visual_mapper.js`, cấm `innerHTML`/hex cứng/`c="dark"`/dấu `!`/ID `-body`, guard `UI-001`, `UI-007`, `UI-008`, khóa sửa `SEC-001`, callback mở/preview/áp dụng Modal).
- Kiểm tra: `node --check app/ui/assets/inbound_visual_mapper.js`, `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_visual_mapper_ui.py tests/unit/test_page_inbound_apis.py tests/unit/test_inbound_api_builders.py tests/unit/test_page_registry_guard.py tests/unit/test_kb_introspector_and_seed.py -q` → xanh 100%.

### Bước 5 — Playwright E2E 100% Action, Kéo-thả thật, Cuộn 2D (`1440×900` & `1366×768`) & Ponytail Review
- Làm:
  - Mở rộng `tests/e2e/test_inbound_apis_e2e.py` (hoặc bổ sung `tests/e2e/test_inbound_visual_mapper_e2e.py`) chạy thật 3 tiến trình (Dash + FastAPI `:8060` + Worker) bao phủ 100% action trong `checklist.md`:
    - Mở `/inbound-apis` → sub-tab `Mapping & Validate` → mở Modal 3 cột (`size="95%"`).
    - Dán/chọn JSON mẫu, tìm kiếm/thu gọn cây nguồn, bấm vào field thêm 2 Validate Rule độc lập (kèm `apply_on_actions`), kéo-thả thật (HTML5 Drag & Drop) và bấm `+` sang cột DB ở Cột giữa, cấu hình đủ 6 nguồn (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`/`PARENT_REF`), `write_on=INSERT_ONLY`, thêm bước Detail nối `$parent.__ID`, thêm luật cấp bản ghi, kiểm chứng Cột phải Live Preview cập nhật `422` → `HỢP LỆ` kèm giá trị tự sinh & kế thừa cha.
    - Bấm **Áp dụng** → Lưu API → kiểm thử luồng sống `INSERT` (200) → `INSERT` trùng (409) → Partial `UPDATE` (200, giữ Detail & cột `INSERT_ONLY`) → `DELETE` (200, cascade Detail).
    - Kiểm chứng cuộn 2D thực tế trên từng cột Modal & màn chính ở `1440×900` (Sáng & Tối) và `1366×768` (mở sidebar trái), `rAF < 1500 ms`, RBAC Viewer chỉ đọc, 0 lỗi console / HTTP `>= 400`, chụp ảnh bằng chứng lưu vào `_archive/`.
  - Rà soát độc lập `ponytail-review` đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).
- Kiểm tra:
  - `uv run poe typecheck`
  - `uv run poe lint`
  - `uv run poe security-check` (6/6)
  - `uv run poe memory-check`
  - `uv run poe schema-introspect --check`
  - `uv run pytest tests/unit/test_inbound_api_schema.py tests/unit/test_payload_validator.py tests/unit/test_inbound_mapping.py tests/unit/test_dataset_writer_crud_parent_child.py tests/unit/test_inbound_api_blueprints.py tests/unit/test_inbound_api_builders.py tests/unit/test_inbound_visual_mapper_ui.py tests/unit/test_page_inbound_apis.py tests/integration/test_inbound_api_o2c_flow.py tests/integration/test_inbound_api_master_detail_autokey_flow.py -q`
  - `uv run pytest tests/e2e/test_inbound_apis_e2e.py tests/e2e/test_inbound_visual_mapper_e2e.py -v`

## Chấp nhận khi
- [ ] Sub-tab `Luật Validate` và `Mapping Cha–Con` trên Tab 1 (`/inbound-apis`) được gom gọn thành 1 sub-tab `Mapping & Validate` hiển thị tóm tắt đầy đủ và mở được Modal 3 cột kéo-thả (`size="95%"`) mượt mà ở `1440×900` (Sáng/Tối) và `1366×768` (mở sidebar trái) không tràn/cắt chữ.
- [ ] Hỗ trợ nhiều `FieldValidationRule` độc lập trên cùng `(records_path, field)` có `message`, `when`, `apply_on_actions` riêng; không gây `422` vô lý khi `DELETE` chỉ gửi khóa nghiệp vụ; tương thích ngược 100% O2C & P2P cũ.
- [ ] Động cơ Mapping hỗ trợ đủ 6 nguồn an toàn (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`/`PARENT_REF`), `write_on` (`ALWAYS`/`INSERT_ONLY`/`UPDATE_ONLY`/`IGNORE`), `missing_policy` (`KEEP_OLD`/`SET_NULL`/`USE_DEFAULT`) và Hook Registry whitelist (`app/engine/inbound_hooks.py`), tuyệt đối không dùng `eval()` hay dynamic import.
- [ ] CRUD chuẩn xác: `INSERT` trùng khóa trả `409 Conflict`; `UPDATE` phân biệt vắng mặt (`KEEP_OLD`) vs gửi `null` tường minh (`SET_NULL`/`USE_DEFAULT`) và giữ nguyên Detail khi không gửi key mảng con; `DELETE` (`SOFT_DELETE`/`HARD_DELETE`) cascade xuống Detail trong 1 transaction.
- [ ] Pipeline Master–Detail tuần tự truy vấn theo lô (`<= 500`, không dùng `lastrowid`, tương thích SQLite & Oracle) lan truyền chính xác `$parent.__ID` / `$parent.<COL>` sang Detail trong cùng `_atomic_tx` cho cả `INSERT`, `UPDATE`/`UPSERT` (tái sử dụng ID cũ) và Cascade `DELETE`.
- [ ] Bảng kiểm kê 100% component action trong `checklist.md` pass đầy đủ trên Playwright E2E với `rAF < 1500 ms`, cuộn 2D pass ở `1440×900` Sáng/Tối & `1366×768`, 0 lỗi console/HTTP `>= 400`.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ unit/integration/E2E tests xanh và `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [x] Task không thay đổi database schema (tận dụng các cột JSON cấu hình hiện có trên `RECON_INBOUND_API` và `RECON_INBOUND_API_TARGET`; cột `"__ID"` tự sinh đã có sẵn trên mọi bảng `RECON_DS_*`).

## Câu hỏi mở
- Khi thực thi hành động `INSERT` và bản ghi có cùng khóa nghiệp vụ trước đó đã bị xóa mềm (`__IS_DELETED = 'Y'`): hệ thống nên chỉ tính xung đột `409 Conflict` với bản ghi đang hoạt động (`__IS_DELETED = 'N'`) hay tính xung đột với cả bản ghi đã xóa mềm? *(Đề xuất mặc định: chỉ xung đột `409` với bản ghi đang hoạt động `__IS_DELETED = 'N'` để cho phép tạo lại đơn hàng mới sau khi đã hủy/xóa mềm; sẽ chốt rõ trong Implementation Plan khi chạy `/lam-task 1017`.)*
