# Kế hoạch — 1015-inbound-data-api-engine

## Giả định đã chốt với người dùng (2026-12-16)
1. **Batch error policy ở chế độ `SYNC`**: giữ mặc định `ALL_OR_NOTHING` (HTTP `422`, không ghi bản ghi nào nếu có dòng lỗi) để bảo toàn tính toàn vẹn tài chính/O2C.
2. **Cơ chế xác thực GĐ1**: hỗ trợ đầy đủ **4 cơ chế** — `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY`, và **`OAUTH2_CLIENT_CREDENTIALS`** (cấp JWT ngắn hạn qua `POST /api/v1/ingest/oauth/token` theo RFC 6749 `grant_type=client_credentials`, ký HS256 với `PyJWT`, kèm secret fingerprint để tự động vô hiệu token cũ khi xoay `client_secret`).
3. **Nhánh git & nhịp chạy**: đã commit & push `feat/1014-fastapi-async-message-relay`, tách nhánh mới `feat/1015-inbound-data-api-engine`, chạy liên tục hết 4 bước kèm teamwork song song cho Bước 2 & Bước 3.

## Tra cứu bài học, Benchmark & Kiểm soát `ponytail-review`

```text
Applicable lessons:
- DB-002: Tương thích Oracle/SQLite trong Alembic migration (không dùng res.lastrowid, drop constraint trước khi drop column), chia lô IN bằng chunked_ints/chunked_values (<=500) tránh ORA-01795, tách notify/side-effect ra ngoài transaction ghi SQLite.
- SEC-001: Khóa sửa/xóa cấu hình đang bật (IS_ACTIVE='Y') ở tầng Service, bắt buộc optimistic lock ROW_VERSION khi cập nhật/xoay secret.
- API-001: Giữ nguyên vẹn cấu trúc payload đầu vào do người dùng/hệ thống ngoài gửi, không tự ý ghi đè hay cắt ngắn ngầm dữ liệu khi chạy hoặc dry-run.

Pre-implementation checks:
- [DB-002] Mọi tên bảng, cột, FK, UQ, CK, IX viết HOA <= 30 ký tự; migration 0049 test đủ upgrade -> downgrade -> upgrade trên SQLite và không dùng res.lastrowid.
- [DB-002] Thêm helper tổng quát `chunked_values` vào `app/db/helpers.py` để dùng cho `in_lookup` và `exists_in` (0 N+1, chống ORA-01795).
- [DB-002 / Oracle DDL] `ensure_dataset_lifecycle_columns` (bổ sung `__IS_DELETED`, `__DELETED_AT`, `__EVENT_VERSION` cho bảng `RECON_DS_*` cũ) BẮT BUỘC chạy TRƯỚC khi mở `_atomic_tx` vì DDL trên Oracle tự implicit commit.
- [SEC-001] `update_inbound_api`, `delete_inbound_api`, `save_inbound_api_targets` chặn khi `IS_ACTIVE == 'Y'` (trả `INGEST_API_ACTIVE_LOCKED`); cập nhật/toggle/rotate đều kiểm tra `expected_row_version`.
- [API-001] `dry_run_inbound_api` xử lý đúng toàn bộ payload truyền vào (không cắt ngầm 20/100 dòng làm sai số liệu preview DML).

Planned regression guards:
- tests/unit/test_inbound_api_schema.py: migration upgrade -> downgrade -> upgrade, unique (API_ID, IDEMPOTENCY_KEY), schema-introspect drift = 0, chặn bảng ngoài RECON_DS_*.
- tests/unit/test_payload_validator.py: đầy đủ field/lookup/when-then/Decimal sum/exists_in (0 N+1), chặn AST độc hại & vượt độ sâu.
- tests/unit/test_dataset_writer_crud_parent_child.py: rollback cả Cha khi Con lỗi, soft/hard delete, out-of-order version (`"10" > "2"`), chặn khóa nghiệp vụ rỗng.
- tests/integration/test_inbound_api_o2c_flow.py: trọn luồng Order-to-Cash SYNC + ASYNC + OAUTH2_CLIENT_CREDENTIALS + Idempotency + Replay + SEC-001 lock + RBAC + 413 guard.

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - FastAPI Hub & streaming 413: `relay_api/main.py`, `worker/relay_runner.py` (`RelayWorker` + `DatabaseDialect` atomic claim SQLite/Oracle).
  - Inbound Webhook & Overflow >256KB: `app/services/webhook_inbound.py`, `app/services/relay_message.py`.
  - Dataset Writer & DDL: `app/engine/dataset_writer.py`, `app/engine/dataset_ddl.py`, `app/schemas/dataset.py`.
  - JSON Extract & Rules DSL: `app/engine/json_extract.py`, `app/dynamic_form/rules.py`.
  - Security & Outbound Event Bus: `app/engine/webhook_sig.py`, `app/core/crypto.py`, `app/core/audit.py`, `app/services/webhook_outbound.py`, `app/services/integration_flow.py`.
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Oracle Integration Cloud (OIC) / ORDS | Chuẩn tích hợp ERP (O2C/P2P), hỗ trợ OAuth2 Client Credentials, tách rõ SYNC/ASYNC, ghi đa bảng nguyên tử. | Phụ thuộc Cloud/WebLogic, nặng triển khai trên Windows/SQLite dev. | Multi-target Cha–Con nguyên tử + OAuth2 Client Credentials + SYNC (`200`/`422`) & ASYNC (`202`) tương thích SQLite ↔ Oracle. |
  | Hasura / Directus / PostgREST | Sinh REST CRUD + nested write hoàn toàn từ metadata. | Lộ cấu trúc bảng nội bộ, thiếu luật nghiệp vụ chéo tài chính (tổng dòng con, lookup, out-of-order). | Metadata-driven nested CRUD nhưng khoanh chặt chỉ trong `RECON_DS_*` + chèn Declarative Validator phía trước. |
  | Workato / Boomi / MuleSoft | Tách tầng Validation / Transform / Action DML; có Dry-run simulator. | ESB/SaaS nặng tách rời RBAC, Audit và Dataset nội bộ. | Python thuần: AST-whitelist Validator (0 `eval`), Action-driven DML, Dry-run không commit DB. |
- Phương án chốt & lý do chọn:
  - Mount router `/api/v1/ingest/*` (gồm `/api/v1/ingest/oauth/token` và `/api/v1/ingest/{api_code}`) trên FastAPI hiện hữu (`relay_api/main.py`, `:8060`) và gắn bộ xử lý `ASYNC` vào `worker/relay_runner.py`.
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần thiết kế tổng quát: `app/engine/payload_validator.py`, mở rộng `app/engine/dataset_writer.py`, `app/db/helpers.py::chunked_values`, `relay_api/http_utils.py`, `enqueue_dataset_post_action`.
  - Điểm buộc hardcode & lý do: prefix `/api/v1/ingest/*`, chỉ ghi bảng `RECON_DS_*`, bắt buộc `BUSINESS_KEY` không rỗng cho `UPDATE`/`DELETE`, cấm `eval()`.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers sẵn có: `json_extract.py`, `webhook_sig.py`, `crypto.py`, `audit.py`, `dataset_writer.py::_atomic_tx`, `PyJWT` (đã có trong `pyproject.toml`).
- Scale & tải thực tế: 0 N+1 query (`in_lookup` & `exists_in` batched <=500); payload > 256 KB tràn ra `storage/inbound_api/`; claim ASYNC nguyên tử SQLite/Oracle.
- Security & RBAC: `require_role(ctx, Role.ADMIN, Role.TEMPLATE_OWNER)`, `SEC-001` active lock, Fernet secret + `OAUTH2_CLIENT_CREDENTIALS` HS256 JWT gắn fingerprint khóa để tự động thu hồi khi rotate secret, AST whitelist chống RCE.
```

## Chi tiết 4 bước thực hiện

### Bước 1 — Schema CSDL (`RECON_INBOUND_API*`), Dataset Soft-Delete & Pydantic DTO
- Tạo bảng `RECON_INBOUND_API` (kèm `OAUTH_CLIENT_ID`, `OAUTH_TOKEN_TTL_SEC`), `RECON_INBOUND_API_TARGET`, `RECON_INBOUND_API_LOG` trong `app/db/metadata.py` và migration `migrations/versions/0049_inbound_data_api.py` (cập nhật check constraint `RECON_INGEST_BATCH` cho `SOURCE_TYPE='INBOUND_API'` và các `WRITE_MODE` mới).
- Cập nhật `metadata_migration.py`, `schema_inspector.py`, `app/db/helpers.py::chunked_values`, `app/schemas/errors.py`, `app/schemas/inbound_api.py`.
- Chạy `uv run poe schema-introspect` và test `tests/unit/test_inbound_api_schema.py`.

### Bước 2 & Bước 3 (Song song bằng 2 subagent)
- **Bước 2**: `app/engine/payload_validator.py` + `tests/unit/test_payload_validator.py` (field rules, `in_lookup`, `when`/`then`, cross-field & `Decimal` aggregate `sum(...)` bằng AST whitelist không `eval()`, `exists_in` batched).
- **Bước 3**: mở rộng `app/schemas/dataset.py`, `app/db/dialect.py`, `app/engine/dataset_ddl.py`, `app/engine/dataset_writer.py` + `tests/unit/test_dataset_writer_crud_parent_child.py` (`__IS_DELETED`, `__DELETED_AT`, `__EVENT_VERSION`, `DELETE` Soft/Hard, `ACTION_DRIVEN`, `REPLACE_BY_PARENT_KEY`, out-of-order guard, `execute_multi_target_write` nguyên tử Cha–Con).

### Bước 4 — Tầng Service (`app/services/inbound_api.py`), FastAPI (`/api/v1/ingest/*` + OAuth2 Token), Worker ASYNC & O2C Integration
- Mở rộng `app/engine/webhook_sig.py` (`verify_api_key`, `issue_oauth2_access_token`, `verify_oauth2_access_token`), `app/engine/webhook_events.py`, `app/services/integration_flow.py` (`enqueue_dataset_post_action`).
- Tạo `app/services/inbound_api.py`, `relay_api/http_utils.py`, `relay_api/ingest_routes.py`, gắn vào `relay_api/main.py`.
- Bổ sung `claim_next_inbound_api_log` & `recover_stale_inbound_api_locks` trong `app/db/dialect.py` và tích hợp vào `worker/relay_runner.py`.
- Viết `tests/integration/test_inbound_api_o2c_flow.py` (Order-to-Cash 4 endpoint cấu hình 100% + `OAUTH2_CLIENT_CREDENTIALS` + SYNC/ASYNC + Replay + SEC-001 + RBAC + 413).
- Chạy đầy đủ `typecheck`, `lint`, `security-check`, `schema-introspect --check`, `test`, và audit `ponytail-review`.
