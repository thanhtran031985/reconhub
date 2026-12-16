# Tiến độ — 1014-fastapi-async-message-relay

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema CSDL (SQLite ↔ Oracle), Dialect Claim & Pydantic DTO | ✅ | 2026-12-16 | |
| 2 | Tầng Nghiệp vụ (`relay_route`, `relay_message`, `relay_heartbeat`) & Security/Audit | ✅ | 2026-12-16 | |
| 3 | FastAPI Relay API (`relay_api/`), Mock System B & Relay Worker (`worker/relay_runner.py`) | ✅ | 2026-12-16 | |
| 4 | Giao diện `/message-relay` (3 Tab · Workflow trực quan · Nút Test End-to-End Mock B) | ✅ | 2026-12-16 | |
| 5 | Kiểm thử Playwright E2E 100% Action, Rà soát UI & Đóng gói | ✅ | 2026-12-16 | |

## Nhật ký
- 2026-12-16: Tạo task 1014 từ yêu cầu xây dựng trung tâm trung chuyển message RESTful API bất đồng bộ (FastAPI tách cổng, SQLite ↔ Oracle, B 2 pha ACK + Callback, A Push + Pull, Workflow UI & Mock System B).
- 2026-12-16: Hoàn thành toàn bộ 5 bước + 2 vòng audit `ponytail-review` (sửa triệt để 20/20 + 6 điểm biên cuối: Oracle 2-step `FOR UPDATE SKIP LOCKED`, SSRF loopback `..`/`%2e%2e`, RBAC server-side Mock B & Pull, 1-time secret modal không ghi `dcc.Store`, cURL `/api/v1/relay/*` & `sha256=`, `ping_all_relay_routes_now` song song).
- Kiểm tra cuối xanh: `test_relay_schema_and_dialect` + `test_relay_services` + `test_page_message_relay` + `test_relay_fastapi_e2e_flow` (63 passed), bộ hồi quy Data Model/Menu/Worker (221 passed), `tests/e2e/test_message_relay_e2e.py` (7/7 passed, 100% action + 2D scroll + Dark/Light + RBAC Viewer + `/data-model` drift=0), `typecheck` (327 file, 0 lỗi), `lint` (0 lỗi), `security-check` (6/6), `schema-introspect --check`, `memory-check`.
- Việc người dùng làm tay (nếu muốn xác minh trên Oracle thật): chạy `uv run poe test-oracle` khi kết nối VPN Oracle.
