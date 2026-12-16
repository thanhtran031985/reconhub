# Kế hoạch — 1014-fastapi-async-message-relay

## Giả định & Chốt cấu hình (đã duyệt 2026-12-16)
- Menu **Trung chuyển API (`/message-relay`)**: đặt trong nhóm **Cấu hình (`CAU_HINH`)** ngay cạnh *Luồng tích hợp* (`integrations`).
- Vị trí nhúng mặc định `callback_url` / `callback_token` / `correlation_id` gửi sang Hệ thống B: **JSON Body** (`JSON_BODY`, cho phép đổi sang `HEADER` theo từng Route).
- Ngưỡng cảnh báo giữ payload chi tiết mặc định: **30 ngày** (`RETENTION_WARN_DAYS=30`, không tự xóa — người dùng chủ động xóa và ghi `RECON_AUDIT_LOG`).
- Dịch vụ FastAPI tách cổng mặc định `:8060` (`relay_api/main.py`), chia sẻ `app/db/engine.py` và `app/services/` với Dash (`:8050`).
- Cấu hình đọc qua `app/core/config.py` (`Settings` có giá trị mặc định an toàn cho `SEC-06`): `RECON_RELAY_PUBLIC_BASE_URL` (fallback `PUBLIC_BASE_URL` → `http://127.0.0.1:8060`), `RECON_RELAY_API_PORT=8060`, `RECON_RELAY_ENABLE_MOCK_B=false`, `RECON_RELAY_RETENTION_WARN_DAYS=30`.
- Khóa sửa/xóa `RECON_RELAY_ROUTE` khi `IS_ACTIVE='Y'` ở cả Service lẫn UI theo `SEC-001`.

## Tra cứu bài học, Benchmark & Kiểm soát `ponytail-review`

```text
Applicable lessons:
- DB-002 (active, high): Migration Alembic tương thích kép SQLite/Oracle, không dùng res.lastrowid, chia lô IN bằng chunked_ints, tách notify ra ngoài transaction ghi.
- SEC-001 (active, high): Khóa sửa/xóa cấu hình đang bật ở cả Service và UI; khóa lạc quan ROW_VERSION cho mọi UPDATE trạng thái.
- API-001 (active, high): Giữ nguyên vẹn payload/query theo cấu hình người dùng, không tự ý chèn hoặc cắt ngắn dữ liệu ngoài cấu hình.
- UI-001 (active, high): Không import chéo giữa các module trong app/ui/pages/; component dùng chung đặt ở app/ui/components/.
- UI-006 (active, medium): Thanh saved_view_toolbar kèm nút "Ẩn/hiện cột (k/N)" ưu tiên cột bảng trước, cột mở rộng sau, giữ cố định cột Thao tác.
- UI-007 (active, medium): Label trường nhập chỉ ghi ý nghĩa nghiệp vụ, không nhúng tên biến hay giá trị mẫu vào label.
- UI-008 (active, medium): Canh giữa hàng dọc cho Switch/Checkbox khi đứng cùng hàng với TextInput/Select có label.
- UI-009 (active, medium): Dùng lưới Tabulator chuẩn (00_tabulator_shared.js) cho bảng danh sách Message, Route và Heartbeat.
- UI-010 & E2E-001 (active, high): Khóa chiều cao root tường minh bằng calc(100vh - var(--size-header) - var(--space-24)), giữ chuỗi flex: 1 1 0%; min-height: 0 tới .tabulator-tableholder và panel Workflow; kiểm thử cuộn 2D thực tế ở 1440×900 và 1366×768.
- UI-012 (active, high): Tránh phình DOM/Menu theo từng dòng (dùng singleton floating menu + event delegation) và đo main thread rAF < 1500 ms + hết .dash-spinner trên 100% action E2E.
- UI-013 (active, high): Nút gửi thử Mock B, Ping ngay, Replay có trạng thái loading/spinner rõ và tắt sạch ở cả nhánh lỗi.
- UI-014 (active, medium): Không đặt Alert diễn giải trạng thái thừa trên vùng Detail; gom nút thao tác cùng ngữ cảnh trên 1 hàng toolbar.
- UI-015 (active, high): Callback nhận pattern-matching ALL phải kiểm tra triggered_id/value và ngắn mạch no_update khi bấm lại chặng đang chọn; không bọc dcc.Loading quanh sơ đồ Workflow; giữ đủ cờ quyền can_edit/can_delete khi refresh dcc.Store.

Pre-implementation checks:
- Migration 0048 (down_revision = "0047_ai_analyst_verified_queries") dùng chuỗi ngoặc kép ("RECON_RELAY_*"), tên bảng/cột/ràng buộc HOA <= 30 ký tự, kiểm tra upgrade -> downgrade -> upgrade trên SQLite.
- Mọi HTTP đi ra (gửi B, đẩy Push A, probe Heartbeat) đi qua helper httpx chống SSRF theo từng redirect hop (follow_redirects=False + validate_url từng bước + bỏ Authorization/Cookie/X-Callback-Token khi đổi origin).
- Chế độ Mock B chỉ mount router khi RECON_RELAY_ENABLE_MOCK_B=true và chỉ cho phép allow_loopback_for_test với URL mock cục bộ khi cờ này bật.
- Không đụng logic status của get_worker_health() (giữ tính trên recon + export); thêm kind="relay" vào HEARTBEAT_KEYS và hàm đọc riêng get_relay_worker_heartbeat().
- Cập nhật RECON_TABLES_ORDER (4 bảng) & CONFIG_ONLY_TABLES (RECON_RELAY_ROUTE) trong metadata_migration.py, TABLE_DESCRIPTIONS trong schema_inspector.py và chạy uv run poe schema-introspect.

Planned regression guards:
- tests/unit/test_relay_schema_and_dialect.py
- tests/unit/test_relay_services.py
- tests/integration/test_relay_fastapi_e2e_flow.py
- tests/unit/test_page_message_relay.py
- tests/e2e/test_message_relay_e2e.py

Benchmark & Reference (Internal + Big Tech):
- Nội bộ: sso_server/main.py, webhook_inbound.py, webhook_outbound.py, ssrf_guard.py, webhook_sig.py, webhook_payload.py, webhook_payload_mapper.py, api_connector.py, worker_health.py, approval_flow_diagram.py, saved_view_toolbar.py, 00_tabulator_shared.js.
- Big Tech: Temporal (State Machine + Hop Log + SLA Deadline), AWS Step Functions waitForTaskToken (1-time SHA-256 callback_token), Hookdeck/Svix (Push/Pull tách bạch, Replay chọn lọc, Circuit Breaker, Copy cURL), MuleSoft/Camel (4 mẫu EIP cốt lõi bằng Python thuần).
- Thiết kế tái sử dụng: relay_workflow_diagram.py (HTML workflow cards chuẩn), relay_heartbeat.py (HTTP SSRF-safe httpx helper + Heartbeat prober + Circuit Breaker).

Ponytail design checks (Lean / Scale / Security):
- Reuse 100% webhook_sig, ssrf_guard, webhook_payload, api_connector, crypto, audit, chunked_ints, saved_view_toolbar, 00_tabulator_shared.js.
- Scale: atomic claim SQLite/Oracle trong dialect.py, không giữ transaction DB khi gọi HTTP, chunked_ints chống N+1, giới hạn stream/response snippet.
- Security: HMAC/Bearer timing-safe, Fernet secret, SHA-256 1-time callback_token, chống IDOR ở A Pull, RBAC server-side, chống SSRF cả redirect hops, che secret toàn bộ Hop Log/Audit/UI.
```

## Các bước triển khai (kết hợp subagent song song)
1. **Bước 1 — Schema CSDL (SQLite ↔ Oracle), Dialect Claim & Pydantic DTO**: `metadata.py`, `migrations/versions/0048_async_message_relay.py`, `dialect.py`, `metadata_migration.py`, `schema_inspector.py`, `config.py`, `schemas/relay.py`, `schemas/errors.py`, `schema-introspect`, `tests/unit/test_relay_schema_and_dialect.py`.
2. **Bước 2 — Tầng Nghiệp vụ & Security/Audit**: `worker_health.py`, `relay_heartbeat.py`, `relay_route.py`, `relay_message.py`, `tests/unit/test_relay_services.py`.
3. **Bước 3 — FastAPI Relay API, Mock System B & Relay Worker**: `relay_api/main.py`, `relay_api/mock_b.py`, `worker/relay_runner.py`, `worker/relay_main.py`, `pyproject.toml`, `.env.example`, `scripts/dev_server.py`, `tests/integration/test_relay_fastapi_e2e_flow.py`.
4. **Bước 4 — Giao diện `/message-relay`**: `menus.py`, `relay_workflow_diagram.py`, `message_relay_tabulator.js`, `custom.css`, `message_relay.py`, `tests/unit/test_page_message_relay.py`.
5. **Bước 5 — Playwright E2E 100% Action, Rà soát UI & Đóng gói**: `tests/e2e/test_message_relay_e2e.py`, kiểm tra `/data-model`, cập nhật `checklist.md`, audit `ponytail-review`, chạy toàn bộ bộ test & lint/typecheck/security-check.
