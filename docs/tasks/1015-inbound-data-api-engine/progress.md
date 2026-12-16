# Tiến độ — 1015-inbound-data-api-engine

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema CSDL (`RECON_INBOUND_API*`), Dataset Soft-Delete & Pydantic DTO | ✅ | 2026-12-16 | |
| 2 | Động cơ Validate Payload động (`app/engine/payload_validator.py`) | ✅ | 2026-12-16 | |
| 3 | Mở rộng `dataset_writer.py`: Action-driven DML, Soft/Hard Delete & Ghi Cha–Con nguyên tử | ✅ | 2026-12-16 | |
| 4 | Tầng Service (`app/services/inbound_api.py`), FastAPI `/api/v1/ingest/*` (kèm OAuth2) & Worker ASYNC | ✅ | 2026-12-16 | |

## Nhật ký
- 2026-12-16: Tạo task 1015 (phần 1/2: Engine + FastAPI cho luồng tích hợp Inbound Data API cấu hình hóa không cần viết code).
- 2026-12-16: Commit & push nhánh cũ `feat/1014-fastapi-async-message-relay` (`94922e5`), tách nhánh `feat/1015-inbound-data-api-engine`. Chốt kế hoạch với người dùng (`ALL_OR_NOTHING`, hỗ trợ đủ 4 cơ chế xác thực gồm `OAUTH2_CLIENT_CREDENTIALS`, chạy liên tục kết hợp teamwork song song).
- 2026-12-16 — **Bước 1**: Tạo 3 bảng `RECON_INBOUND_API`, `RECON_INBOUND_API_TARGET`, `RECON_INBOUND_API_LOG` + migration `0049_inbound_data_api.py` (mở rộng check constraint `RECON_INGEST_BATCH`, tương thích SQLite/Oracle, index unique `ix_inb_api_oauth_cid`), đăng ký `metadata_migration.py` & `schema_inspector.py`, bổ sung `chunked_values` (`app/db/helpers.py`), mã lỗi `INGEST_API_*` (`app/schemas/errors.py`) và DTO `app/schemas/inbound_api.py`. Chạy `uv run poe schema-introspect` (`114` bảng, `149` FK, `1654` cột, `217` sự kiện, drift = 0).
- 2026-12-16 — **Bước 2 & Bước 3 (Teamwork song song)**:
  - Bước 2: Xây dựng `app/engine/payload_validator.py` (không `eval()`, AST whitelist `Decimal` có cache, `in_lookup` batched, conditional `when/then`, cross-field & `sum(...)`, `exists_in` chuẩn hóa kiểu SQLite/Oracle) + `32` unit tests xanh.
  - Bước 3: Mở rộng `app/schemas/dataset.py`, `app/db/dialect.py`, `app/engine/dataset_ddl.py` (`__IS_DELETED`, `__DELETED_AT`, `__EVENT_VERSION`, `ensure_dataset_lifecycle_columns` chạy trước transaction cho Oracle), `app/engine/dataset_writer.py` (`DELETE` Soft/Hard batched, `ACTION_DRIVEN`, `REPLACE_BY_PARENT_KEY` chống out-of-order & đồng bộ Cha–Con, `execute_multi_target_write` nguyên tử, `fetch_existing_key_states`, `count_active_rows_for_keys`) + `12` unit tests xanh.
- 2026-12-16 — **Bước 4 & Ponytail Audit**:
  - Mở rộng `app/engine/webhook_sig.py` (`verify_api_key`, `issue_oauth2_access_token`/`verify_oauth2_access_token` với HMAC-keyed `sfp` thu hồi token khi xoay secret), `app/engine/webhook_events.py` (`INBOUND_API_APPLIED`/`INBOUND_API_FAILED`), `app/db/dialect.py` (`claim_next_inbound_api_log` SQLite/Oracle & `recover_stale_inbound_api_locks`).
  - Xây dựng `app/services/inbound_api.py`, `relay_api/http_utils.py`, `relay_api/ingest_routes.py` (`/api/v1/ingest/oauth/token` + `POST`/`PUT`/`DELETE /api/v1/ingest/{api_code}`), gắn vào `relay_api/main.py` & `worker/relay_runner.py`.
  - Chạy kịch bản tích hợp Order-to-Cash đầu-cuối (`tests/integration/test_inbound_api_o2c_flow.py`), xử lý dứt điểm toàn bộ 16 phát hiện + 1 phát hiện dry-run từ audit độc lập `ponytail-review` đạt **`Verdict: Ship.`** (`Must fix = 0`, `Should fix = 0`).
  - Toàn bộ cổng kiểm soát xanh: `uv run poe lint`, `uv run poe typecheck` (332 files), `uv run poe security-check` (6/6), `uv run poe schema-introspect --check`, toàn bộ unit & integration tests (xem báo cáo).
  - Việc người dùng làm tay (khi có VPN Oracle): chạy `uv run poe test-oracle` để xác minh thêm trên Oracle thật (test Oracle tự skip khi thiếu biến `ORACLE_TEST_*`).
