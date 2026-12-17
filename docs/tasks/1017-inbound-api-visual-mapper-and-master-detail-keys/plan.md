# Kế hoạch — 1017-inbound-api-visual-mapper-and-master-detail-keys

_Đã duyệt ngày 2026-12-17._

### Giả định đang dùng
1. **Xung đột `409` khi `INSERT`**: chỉ tính xung đột với bản ghi đang hoạt động (`__IS_DELETED = 'N'`), cho phép tạo mới lại nếu bản ghi cũ cùng khóa đã bị xóa mềm (`__IS_DELETED = 'Y'`).
2. **Lưu `hook_code` không đổi DB schema**: lưu `hook_code` tùy chọn trong `POST_ACTION_CONFIG_JSON` (`pre_write_hook_code`, `post_write_hook_code`, `target_hooks`) để giữ `FIELD_MAPPING_JSON` 100% sạch chỉ chứa tên cột vật lý.
3. **UUIDv7 & ULID không cài thêm package**: tự triển khai gọn (~25 dòng stdlib `time.time_ns()` + `secrets.token_bytes()` theo RFC 9562 UUIDv7 và Crockford Base32 26 ký tự ULID) trong `app/engine/inbound_mapping.py`, không cài thêm thư viện ngoài.

---

### Tra cứu Project Learning Memory (`docs/ai-memory/`)
- **Applicable lessons**:
  - `UI-001` (High): Không import chéo giữa `app/ui/pages/*`; tách Modal 3 cột vào `app/ui/components/inbound_visual_mapper.py`.
  - `UI-007`, `UI-008`, `UI-014` (Medium): Label sạch không nhúng tên biến/giá trị mẫu; canh giữa Switch/Checkbox (`.rh-inline-switch-cell`); không đặt Alert diễn giải trạng thái thừa.
  - `UI-010`, `E2E-001` (High): Khóa chiều cao khung Modal & lưới 3 cột bằng `grid-template-rows: minmax(0, 1fr)` + `min-height: 0` và kiểm thử cuộn 2D (`scrollHeight > clientHeight`, `scrollTop > 0`) ở `1440×900` (Sáng/Tối) và `1366×768` (mở sidebar).
  - `UI-011` (High): Đồng bộ State 0ms giữa Modal 3 cột và form ngoài qua `dcc.Store`, test đủ INSERT/UPDATE/DELETE + `page.reload()`.
  - `UI-012`, `UI-015` (High): Render cây JSON nguồn & danh sách cột DB trong Modal bằng **clientside pure DOM** (`document.createElement` + `textContent`/`.value`, 0 `innerHTML`, 0 `dmc.Menu` lặp, 0 vòng lặp `ALL` inputs), đảm bảo `rAF < 1500 ms`.
  - `SEC-001` (High): Khóa chỉnh sửa cấu hình khi `IS_ACTIVE='Y'` ở cả Service lẫn Modal 3 cột; giữ `expected_row_version` khi update.
  - `DB-002` (High): Mọi truy vấn `IN (...)` (kiểm trùng `INSERT`, `LOOKUP_DERIVE`, lấy `{business_key -> {__ID, AUTO_KEY}}`) đều chia lô `<= 500` bằng `chunked_values` tương thích SQLite & Oracle; không dùng `lastrowid`.
  - `API-001` (High): Bảo toàn nguyên vẹn cấu hình người dùng, tương thích ngược 100% O2C & P2P cũ.
  - `CAND-UI-004` (Candidate): Không dùng hậu tố `-body` cho ID phần tử bên trong `dmc.Modal`.
- **Pre-implementation checks**:
  - Kiểm tra mọi caller của `validate_payload`, `execute_multi_target_write`, `dry_run_inbound_api`, `_prepare_target_plan` để giữ tương thích ngược chữ ký tham số (mặc định optional).
  - Kiểm tra CSS 100% dùng biến `tokens.css` & `--mantine-*` (0 hex cứng, 0 `c="dark"`).
  - Kiểm tra `app/ui/assets/inbound_visual_mapper.js` bằng `node --check` và quét regex cấm `innerHTML`.
- **Planned regression guards**:
  - `tests/unit/test_inbound_api_schema.py`, `tests/unit/test_payload_validator.py`, `tests/unit/test_inbound_mapping.py`, `tests/unit/test_dataset_writer_crud_parent_child.py`, `tests/unit/test_inbound_api_blueprints.py`, `tests/unit/test_inbound_visual_mapper_ui.py`, `tests/unit/test_page_inbound_apis.py`, `tests/unit/test_page_registry_guard.py`, `tests/integration/test_inbound_api_o2c_flow.py`, `tests/integration/test_inbound_api_master_detail_autokey_flow.py`, `tests/e2e/test_inbound_apis_e2e.py`, `tests/e2e/test_inbound_visual_mapper_e2e.py`.

---

### Benchmark & Reference (Internal + Big Tech)
- **Chức năng tương tự trong codebase**:
  - `app/ui/components/webhook_payload_mapper.py` + `.js` + `.css` (Task 126): mẫu chuẩn Modal kéo-thả 3 cột cuộn dọc độc lập, pure DOM không `innerHTML`, `dash_clientside.set_props` debounce `250ms` gọi server Live Preview.
  - `app/engine/payload_validator.py` & `app/engine/json_extract.py` (Task 1015): đã có AST số học `Decimal`, `eval_condition`, `extract_sample_field_tree`, `chunked_values`.
  - `app/engine/dataset_ddl.py` & `app/db/dialect.py`: mọi `RECON_DS_*` đã có cột `"__ID"` tự tăng trên cả SQLite và Oracle.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Oracle Integration Cloud (OIC) Visual Mapper** | Cây nguồn → cây đích trực quan, hàm biến đổi & Lookup chuẩn ERP. | Nền tảng XSLT 2.0 nặng, cứng nhắc với partial `PATCH` và gỡ lỗi runtime khó. | Áp dụng bố cục **Cây JSON nguồn → Cột DB đích** theo bước Master/Detail + badge Validate trên từng field + `LOOKUP_DERIVE` theo lô. |
| **Workato / Make.com Recipe Studio** | Kéo-thả pill nhanh, luồng tuần tự Ghi Master → Lấy ID → Ghi Detail trực quan. | Vòng lặp con dễ sinh N+1 query và khó đảm bảo 1 transaction nguyên tử. | Áp dụng **Pipeline tuần tự từng bước `step_order`** nhưng chạy **100% theo lô (`chunked <= 500`) trong 1 `_atomic_tx`**. |
| **MuleSoft DataWeave + RFC 7386 Merge Patch / Hasura** | Phân biệt rạch ròi field vắng mặt vs `null` tường minh; biểu thức chuyển đổi mạnh. | DataWeave code-first không có kéo-thả; `RETURNING`/`lastrowid` lệch dialect SQLite ↔ Oracle khi bulk upsert. | Áp dụng **6 nguồn khai báo + AST whitelist**, **theo dõi hiện diện field (`KEEP_OLD` vs `SET_NULL`) + `write_on`**, và **batch `SELECT` theo khóa nghiệp vụ** không `lastrowid`. |

- **Phương án chốt & lý do chọn**: Kết hợp UI kéo-thả 3 cột pure DOM chuẩn Task 126 (không đổi schema DB) với động cơ Mapping 6 nguồn + Pipeline tuần tự batch `SELECT` trong `_atomic_tx` — gọn nhẹ, không thêm dependency, chạy đồng nhất SQLite & Oracle.
- **Thiết kế tái sử dụng & chống hardcode**:
  - **Tách dùng chung**: `app/engine/inbound_mapping.py`, `app/engine/inbound_hooks.py`, `app/ui/components/inbound_visual_mapper.py` + `.js` + `.css`.
  - **Điểm buộc hardcode có lý do**: tập 6 loại nguồn mapping, 9 biến `$system`, 4 cờ `write_on`, 3 `missing_policy`, 4 hàm AST whitelist (`round`, `coalesce`, `concat`, `if_else`), giới hạn prefix `RECON_DS_*` và chunk `<= 500` — bắt buộc cố định để fail-closed bằng Pydantic, chống RCE/SQLi và tuân thủ giới hạn Oracle.

---

### Ponytail Design Checks (Lean / Scale / Security)
- **Reuse / merge helpers sẵn có**: tái sử dụng `chunked_values` (`app/db/helpers.py`), `quote_identifier` (`app/engine/sql_dialect.py`), `validate_dataset_table_name`/`validate_dataset_col_name` (`app/schemas/dataset.py`), `extract_json_path`/`extract_sample_field_tree` (`app/engine/json_extract.py`), `eval_condition`/`_validate_condition_node` (`app/engine/payload_validator.py`, `app/schemas/inbound_api.py`), `_atomic_tx`/`_fetch_existing_state_for_chunk` (`app/engine/dataset_writer.py`), `list_inbound_studio_metadata` (`app/services/inbound_api.py`).
- **Scale & tải thực tế**: 0 N+1 query (`LOOKUP_DERIVE`, kiểm trùng `INSERT`, và batch `SELECT` Master IDs đều gom lô `<= 500`); 0 reflection lặp; 1 transaction nguyên tử cho toàn bộ Master–Detail; debounce `250ms` ở client trước khi gọi server Live Preview.
- **Security & RBAC**: 0 `eval()`/`exec()`, 0 dynamic import từ DB, 0 `innerHTML` trong JS; `preview_inbound_visual_mapper` kiểm quyền server-side (`_require_inbound_menu`); lưu cấu hình kiểm `_require_api_editor` + khóa `SEC-001` khi `IS_ACTIVE='Y'`; 0 secret trong `dcc.Store`/preview/log.

---

### Kế hoạch 5 bước triển khai

#### Bước 1 — Nâng cấp Schema DTO & Động cơ Validate đa rule theo field + `apply_on_actions`
- **File sửa**:
  - `app/schemas/errors.py`: thêm `INGEST_API_CONFLICT`.
  - `app/schemas/inbound_api.py`: thêm `rule_id`/`name`, `when`, `apply_on_actions` vào `FieldValidationRule` và `apply_on_actions` vào `ConditionalRule`, `CrossFieldRule`, `ReferentialCheckRule`; định nghĩa `MappingSourceType`, `WriteOnPolicy`, `MissingPolicy`, `AutoKeyKind`, `FieldMappingSpec` (kèm helper chuẩn hóa tương thích ngược `{COL: path}` & `{COL: {"path": ...}}`); thêm `pre_write_hook_code`/`post_write_hook_code`/`target_hooks` vào `PostActionConfig`.
  - `app/engine/payload_validator.py`: thêm tham số optional `row_actions` / `action_resolver` cho `validate_payload`, lọc rule theo `apply_on_actions` và `when` trên từng bản ghi (mặc định `None` giữ nguyên hành vi cũ 100%).
- **Test viết trước**: mở rộng `tests/unit/test_inbound_api_schema.py`, `tests/unit/test_payload_validator.py`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_api_schema.py tests/unit/test_payload_validator.py -q`.

#### Bước 2 — Động cơ Mapping 6 nguồn (`inbound_mapping.py`) & Hook Registry (`inbound_hooks.py`)
- **File tạo mới**:
  - `app/engine/inbound_mapping.py`: `normalize_field_mapping`, `generate_uuidv7`, `generate_ulid`, AST expression evaluator (`+`, `-`, `*`, `/`, `round`, `coalesce`, `concat`, `if_else`, `Decimal`, giới hạn node/độ sâu), batched `LOOKUP_DERIVE` (`<= 500` trên `RECON_LOOKUP_CODE` và `RECON_DS_*`), hàm `evaluate_target_mapping(...)` trả `MappedRowResult` (gồm `values`, `present_cols`, `write_on_map`, `missing_policy_map`, `auto_key_cols`).
  - `app/engine/inbound_hooks.py`: `register_inbound_hook`, `get_inbound_hook`, `list_inbound_hooks`, `run_inbound_hook` (fail-closed khi `hook_code` lạ) + tối thiểu 1 hook mẫu hữu ích đã đăng ký.
- **Test viết trước**: tạo `tests/unit/test_inbound_mapping.py`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_mapping.py -q`.

#### Bước 3 — Hoàn thiện CRUD (`409`, Partial UPDATE, Cascade DELETE), Pipeline Master–Detail ID tự sinh & Service Preview + Blueprint mẫu
- **File sửa**:
  - `app/engine/dataset_writer.py`: strict `INSERT` kiểm trùng active rows (`__IS_DELETED = 'N'`) theo lô `<= 500` → `ErrorCode.INGEST_API_CONFLICT` (`409`); `UPDATE`/`UPSERT` hỗ trợ `row_present_cols`, `col_write_on`, `col_missing_policy`; Pipeline tuần tự theo `step_order` trong `_atomic_tx` với pre-lookup trước `DELETE` và post-lookup lô `<= 500` sau Master lấy `{business_key -> {"__ID", <AUTO_KEY>, <referenced_cols>}}` không dùng `lastrowid`, bơm `PARENT_REF` vào Detail, giữ nguyên Detail khi `UPDATE` Master không gửi key mảng con.
  - `app/services/inbound_api.py` & `relay_api/ingest_routes.py`: ánh xạ `ErrorCode.INGEST_API_CONFLICT` → HTTP `409 Conflict`; nối `validate_payload` có `action_resolver`, Pipeline tuần tự và Hook Registry; nâng cấp `dry_run_inbound_api` + thêm `preview_inbound_visual_mapper(ctx, ...)`.
  - `app/services/inbound_api_blueprints.py`: bổ sung mẫu Master–Detail nối `$parent.__ID` + `EXPR`/`SYSTEM`/`INSERT_ONLY` + nhiều rule/field kèm `apply_on_actions`.
- **Test viết trước**: mở rộng `tests/unit/test_dataset_writer_crud_parent_child.py`, `tests/unit/test_inbound_api_blueprints.py`, tạo `tests/integration/test_inbound_api_master_detail_autokey_flow.py`.
- **Kiểm tra**: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_dataset_writer_crud_parent_child.py tests/unit/test_inbound_api_blueprints.py tests/integration/test_inbound_api_o2c_flow.py tests/integration/test_inbound_api_master_detail_autokey_flow.py -q`.

#### Bước 4 — UI `/inbound-apis`: Gom sub-tab `Mapping & Validate` & Modal kéo-thả 3 cột chuẩn Task 126
- **File tạo mới**:
  - `app/ui/components/inbound_visual_mapper.py`, `app/ui/assets/inbound_visual_mapper.js`, `app/ui/assets/inbound_visual_mapper.css`.
- **File sửa**:
  - `app/ui/pages/inbound_apis.py`, `app/ui/components/inbound_api_builders.py`, `app/engine/kb_seed_catalog.py`.
- **Test viết trước**: tạo `tests/unit/test_inbound_visual_mapper_ui.py`, cập nhật `tests/unit/test_page_inbound_apis.py`, `tests/unit/test_inbound_api_builders.py`.
- **Kiểm tra**: `node --check app/ui/assets/inbound_visual_mapper.js`, `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_inbound_visual_mapper_ui.py tests/unit/test_page_inbound_apis.py tests/unit/test_inbound_api_builders.py tests/unit/test_page_registry_guard.py tests/unit/test_kb_introspector_and_seed.py -q`.

#### Bước 5 — Playwright E2E 100% Action, Kéo-thả thật, Cuộn 2D (`1440×900` & `1366×768`) & Ponytail Review
- **File tạo/sửa**: cập nhật `tests/e2e/test_inbound_apis_e2e.py` và tạo `tests/e2e/test_inbound_visual_mapper_e2e.py` chạy đủ 3 tiến trình, 100% action trong `checklist.md`, kéo-thả thật, CRUD sống (`200` → `409` → Partial `UPDATE` → Cascade `DELETE`), cuộn 2D `1440×900` (Sáng/Tối) & `1366×768` (mở sidebar), `rAF < 1500 ms`, chụp ảnh vào `_archive/`.
- **Kiểm tra đóng task**: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ unit/integration/E2E tests xanh và `ponytail-review` đạt `Verdict: Ship.`.
