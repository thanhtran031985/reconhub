# 1014-fastapi-async-message-relay — Trung chuyển Message RESTful API Bất đồng bộ (FastAPI Hub · Callback 2 pha · Heartbeat · Workflow UI & Mock System B)

- Ngày tạo: 2026-12-16
- Giai đoạn: GĐ3 (Mở rộng Tích hợp & Nền tảng)
- Phụ thuộc: 01, 13, 19, 31, 102, 121, 122, 123, 126, 132
- Nhánh git: feat/1014-fastapi-async-message-relay

## Mục tiêu
Biến ReconHub thành một **Trung tâm trung chuyển Message RESTful API bất đồng bộ (Async Message Relay Hub)** phục vụ kiểm thử và vận hành nội bộ:
- **Hệ thống A** gửi yêu cầu vào cổng **FastAPI độc lập** (tách cổng riêng giống `sso_server`, mặc định `:8060`) → ReconHub xác thực, lưu hàng đợi bền vững và trả ngay **`202 Accepted`** kèm `correlation_id` + `status_url`.
- **Relay Worker độc lập** đẩy message sang **Hệ thống B** kèm thông tin callback mà ReconHub chủ động chìa ra (`callback_url`, `callback_token`, `correlation_id`). **Hệ thống B** phản hồi ngay xác nhận đã nhận dữ liệu (`ACK`, chưa xử lý).
- Sau khi xử lý xong, **Hệ thống B** gọi lại đúng `callback_url` của ReconHub để trả kết quả cuối cùng.
- **Hệ thống A** nhận được kết quả theo **cả 2 cơ chế song song**:
  1. **Push**: ReconHub đẩy webhook kết quả về `callback_url` của A (có retry Exponential Backoff + DLQ).
  2. **Pull**: A chủ động gọi API `GET /api/v1/relay/messages/{correlation_id}` để tra cứu trạng thái, tiến độ và kết quả.
- **Tracking, Heartbeat & Workflow UI**: theo dõi đầy đủ trạng thái từng chặng (`A → Hub → B [ACK] → B [Callback] → Hub → A [Push/Pull]`), kiểm tra Heartbeat chủ động đối tác A/B (kèm Circuit Breaker) + nhịp tim Relay Worker, hiển thị **Workflow trực quan** cho end-user và tích hợp sẵn **Mock System B** (cùng Mock A receiver) trong môi trường test nội bộ để bấm chạy thử end-to-end ngay trên UI.

## Phạm vi
- **Schema & Migration (SQLite WAL ↔ Oracle)**:
  - 4 bảng mới trong `app/db/metadata.py` + Alembic migration (hỗ trợ SQLite batch mode & Oracle, tương thích `migrate-metadata`):
    1. `RECON_RELAY_ROUTE`: cấu hình tuyến `A → B → A` (xác thực A, connector B, vị trí/mẫu nhúng `callback_url`/`callback_token` cho B, mapping payload A→B & B→A, timeout chờ B, bật/tắt Push A, allowlist `reply_to_url`, retry/backoff, cấu hình Heartbeat A/B).
    2. `RECON_RELAY_MESSAGE`: bản ghi từng message (`CORRELATION_ID`, `IDEMPOTENCY_KEY` unique theo route, tách bạch `OVERALL_STATUS`, `B_STATUS`, `A_PUSH_STATUS`, `CALLBACK_TOKEN_HASH` SHA-256, `B_ACK_REF`, payload vào/ra — tự tràn file ra `storage/` nếu `> 256 KB`, bộ đếm `A_PULL_COUNT`, `B_DEADLINE_AT`, `NEXT_RETRY_AT`, `LOCKED_BY`, `LOCKED_AT`).
    3. `RECON_RELAY_HOP_LOG`: lịch sử chi tiết từng chặng (`A_IN`, `SEND_TO_B`, `B_ACK`, `B_CALLBACK`, `PUSH_TO_A`, `A_PULL`, `LATE_CALLBACK`, `REPLAY`) gồm thời điểm, HTTP status, latency (ms), mã lỗi tiếng Việt, snippet request/response/headers đã che secret.
    4. `RECON_RELAY_HEALTH_LOG`: lịch sử & trạng thái Heartbeat gần nhất của đầu cuối A & B (`UP` / `DEGRADED` / `DOWN`, latency ms, số lỗi liên tiếp, trạng thái Circuit Breaker).
  - Bổ sung hàm claim nguyên tử trong `app/db/dialect.py` (SQLite atomic conditional update + `busy_timeout >= 5000ms`; Oracle `SELECT ... FOR UPDATE SKIP LOCKED`) và cập nhật Data Model Explorer (`uv run poe schema-introspect`).
- **Tầng Service & Engine (`app/services/`, `app/engine/`, `app/schemas/`)**:
  - `app/schemas/relay.py`: Pydantic v2 DTO cho Route, Inbound Request, Callback B, Status Response (Pull), Hop Log, Heartbeat, Mock B Simulator config.
  - `app/services/relay_route.py`: CRUD Route, xoay khóa bí mật, kiểm tra cấu hình, sinh cURL mẫu cho A & mẫu Callback cho B, ghi `RECON_AUDIT_LOG`.
  - `app/services/relay_message.py`: tiếp nhận message từ A (idempotent), xử lý callback từ B (xác thực `callback_token` 1 lần dùng / HMAC, chống trùng, xử lý `LATE_CALLBACK`), truy vấn trạng thái cho A Pull (kiểm tra đúng phạm vi route/client A), Replay từ chặng `TO_B` hoặc `TO_A`, xóa dữ liệu payload test theo yêu cầu người dùng.
  - `app/services/relay_heartbeat.py`: probe Heartbeat A/B (chống SSRF qua `app/engine/ssrf_guard.py`), Circuit Breaker (`CLOSED` / `OPEN` / `HALF_OPEN`), nhịp tim `WORKER_HEARTBEAT_RELAY` qua [worker_health.py](../../../app/services/worker_health.py).
  - Tái sử dụng `app/engine/ssrf_guard.py`, `app/engine/webhook_sig.py`, `app/engine/webhook_payload.py`, `app/engine/webhook_payload_mapper.py`, `app/services/api_connector.py`.
- **Dịch vụ FastAPI độc lập (`relay_api/`)**:
  - `relay_api/main.py` (chạy riêng cổng `:8060` qua `uv run poe relay-api`, có Swagger `/docs` tự động):
    - `POST /api/v1/relay/{route_code}` — A gửi message → trả ngay `202 Accepted`.
    - `POST /api/v1/relay/callbacks/{correlation_id}` — B gọi lại trả kết quả sau khi xử lý xong.
    - `GET /api/v1/relay/messages/{correlation_id}` — A chủ động Pull trạng thái, workflow steps & kết quả (kèm `Retry-After` khi chưa hoàn tất).
    - `GET /api/v1/relay/health` — kiểm tra sức khỏe Relay API + DB + Relay Worker heartbeat.
  - `relay_api/mock_b.py` (chỉ bật khi `RECON_RELAY_ENABLE_MOCK_B=true` cho môi trường dev/test nội bộ):
    - `POST /mock/system-b/receive`: nhận dữ liệu từ ReconHub, trả ngay `202 Accepted` kèm `b_ack_ref`, sau đó chạy tác vụ nền chờ `delay_ms` rồi tự gọi ngược vào `callback_url` mà ReconHub đã chìa kèm `callback_token`. Hỗ trợ 5 kịch bản test: `SUCCESS`, `SLOW_SUCCESS`, `REJECT_ACK_500`, `TIMEOUT_NO_CALLBACK`, `CALLBACK_BUSINESS_ERROR`.
    - `GET /mock/system-b/health`: giả lập endpoint Heartbeat (có thể bật/tắt chế độ `DOWN`/`DEGRADED` từ UI để test Circuit Breaker).
    - `POST /mock/system-a/callback` & `GET /mock/system-a/health`: giả lập đầu nhận Push Callback của A để test trọn vòng end-to-end không cần hệ thống ngoài.
- **Relay Worker độc lập (`worker/relay_runner.py`)**:
  - Chạy riêng tiến trình (`uv run poe relay-worker`), không chạy chung vòng lặp đồng bộ với `execute_run()` đối soát Excel.
  - Dùng `ThreadPoolExecutor` + `httpx` gửi sang B và đẩy Push về A; quét SLA quá hạn `B_DEADLINE_AT`, thu hồi lock treo, chạy Heartbeat Prober & ghi `WORKER_HEARTBEAT_RELAY`.
- **Giao diện Dash `/message-relay` (Fluent Compact + Master–Detail + Workflow trực quan)**:
  - Component dùng chung `app/ui/components/relay_workflow_diagram.py` (Structured HTML Cards + CSS Design Tokens + Lucide Icons theo mẫu `approval_flow_diagram.py`, render `< 5ms`, hỗ trợ Sáng/Tối).
  - 3 Tab chính trong 1 khung khóa chiều cao (`calc(100vh - 48px)`, không cuộn cả trang ở `1440×900` và `1366×768`):
    1. **Theo dõi Message & Workflow**: Trái = bảng Tabulator danh sách message (có `saved_view_toolbar` + `Ẩn/hiện cột`); Phải = **Sơ đồ Workflow 4 chặng trực quan** (`[1] A gửi vào` → `[2] Gửi B & nhận ACK` → `[3] B xử lý & Callback` → nhánh song song `[4a] Push về A` & `[4b] A Pull API`), bấm từng bước xem chi tiết Payload/Headers/HTTP Status/Latency/Lỗi tiếng Việt + nút **Gửi lại sang B**, **Đẩy lại về A**, **Gọi thử Pull như A**, và nút **Chạy thử End-to-End (Mock B)** mở Modal chọn kịch bản Mock B để end-user nhìn workflow chạy trực tiếp.
    2. **Cấu hình Tuyến (Routes) & Luồng mẫu**: Master–Detail quản trị tuyến, xem trước sơ đồ luồng tĩnh + nút *Copy cURL mẫu cho A* & *Copy mẫu Callback cho B*, tái sử dụng trình ánh xạ `webhook_payload_mapper`.
    3. **Giám sát Heartbeat & Sức khỏe**: KPI gọn (Relay Worker, Tuyến UP/DOWN, Chờ B, DLQ), bảng trạng thái Heartbeat A/B + Circuit Breaker, nút **Ping ngay**, và nút chuyển trạng thái **Mock B Health (UP/DOWN)** trong môi trường test.

## Ngoài phạm vi
- Không cài đặt hoặc đòi hỏi broker ngoài (Kafka, RabbitMQ, Redis, Celery) hay Docker.
- Không thay thế lõi Flask của Dash (`app/ui/app.py` vẫn giữ Flask/Waitress/Gunicorn ổn định).
- Không tự động xóa dữ liệu payload test; chỉ cảnh báo vượt ngưỡng và cho phép người dùng chủ động xóa (ghi `RECON_AUDIT_LOG`).

## Thiết kế
- `designs/reference/preview-fluent.html` (Fluent Compact + Master–Detail)
- `designs/components/AppShell`
- `designs/components/Tabs`
- `designs/components/DataGrid`
- `designs/components/Stepper`
- `designs/components/StatusChip`
- `designs/components/KpiCard`
- `designs/components/CodeBlock`
- `designs/components/Alert`
- `designs/components/EmptyState`
- `designs/components/Button`
- `designs/components/Field`

## Spec liên quan
- `docs/specs/01_architecture.md`
- `docs/specs/05_services_pages.md`
- `docs/specs/07_security_audit.md`
- `docs/specs/08_oracle_migration.md`
- `.agents/rules/security.md`
- `.agents/rules/ui-dash.md`
- `.agents/rules/database.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `sso_server/main.py` (Task 102): mẫu dịch vụ **FastAPI + Uvicorn** tách cổng riêng chạy song song với Dash.
  - `app/services/webhook_inbound.py` (Task 122): cổng nhận webhook HMAC/Bearer, giới hạn kích thước payload, tràn file `storage/` khi `> 256 KB`, hàng đợi Inbox & replay.
  - `app/services/webhook_outbound.py` + `app/engine/ssrf_guard.py` + `app/engine/webhook_payload_mapper.py` (Tasks 123, 125, 126): Transactional Outbox, chống SSRF, Exponential Backoff, Dead-Letter, trình kéo thả ánh xạ JSON.
  - `app/services/worker_health.py` (Task 62): cơ chế ghi nhịp tim worker vào `RECON_APP_SETTING` và phát hiện job treo.
  - `app/ui/components/approval_flow_diagram.py` (Tasks 132–133): mẫu **Structured HTML Workflow Cards** trực quan không cần Mermaid JS, tương thích Sáng/Tối.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Temporal** (Durable Execution / Async Callback Workflow) | Quản lý state machine bền vững, hỗ trợ chờ callback dài ngày (Activity Async Completion + Heartbeat/Timeout), giao diện Event History từng bước cực rõ để debug. | Cần cụm server Temporal + DB chuyên biệt + Worker SDK riêng, nặng để triển khai nội bộ không Docker trên Windows. | Áp dụng mô hình **State Machine bền vững + Event/Hop Log theo từng chặng** (`RECON_RELAY_HOP_LOG`), cơ chế **Async Callback Token + SLA Deadline** và UI **Timeline Workflow bấm xem từng bước**. |
| **AWS Step Functions (`waitForTaskToken`) + API Gateway** | Mẫu `waitForTaskToken` cực chuẩn cho bài toán 2 pha: cấp 1 `taskToken` cho hệ thống B khi gửi đi, tạm dừng workflow chờ B gọi callback kèm đúng token đó rồi mới chạy bước tiếp theo. | Phụ thuộc hạ tầng AWS cloud, chi phí/mạng không phù hợp app nội bộ chạy on-prem SQLite/Oracle. | Áp dụng trực tiếp mẫu **`callback_token` một lần dùng (lưu SHA-256 hash)** cấp cho B kèm `callback_url` ở Pha 1 và đối chiếu khi B gọi về ở Pha 2. |
| **Hookdeck / Svix** (Enterprise Webhook & API Relay Gateway) | Chuyên sâu cho nhận webhook 202 nhanh, retry Exponential Backoff, Dead-Letter, Replay theo từng chặng, kiểm tra sức khỏe endpoint đích và giao diện tra cứu payload trực quan. | Là SaaS/hạ tầng tách rời khỏi cơ sở dữ liệu nghiệp vụ, không tích hợp sẵn RBAC & Audit nội bộ của ReconHub. | Áp dụng **tách riêng trạng thái Push & Pull**, cho phép **Replay chọn lọc từ chặng lỗi** (gửi lại B hoặc chỉ đẩy lại về A), **Circuit Breaker theo Heartbeat** và **Copy cURL mẫu** trực tiếp trên UI. |
| **MuleSoft Anypoint / Apache Camel** (Enterprise ESB / Integration Hub) | Đầy đủ mẫu EIP (Correlation ID, Idempotent Receiver, Content-Based Router, Wire Tap, Dead Letter Channel) cho trung chuyển A ↔ B. | Cồng kềnh (JVM/XML/runtime riêng), vượt xa nhu cầu stack toàn Python của ReconHub. | Chắt lọc đúng 4 mẫu EIP cốt lõi bằng Python thuần + FastAPI + SQLAlchemy Core: **Idempotent Receiver**, **Correlation ID**, **Async Callback**, **Dead Letter Channel**. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/ui/components/relay_workflow_diagram.py`: component sơ đồ luồng ngang/dọc theo danh sách bước chuẩn hóa (có thể tái sử dụng cho các luồng tích hợp khác ngoài Relay).
    - `app/services/relay_heartbeat.py`: bộ probe sức khỏe HTTP endpoint + Circuit Breaker tái sử dụng được cho `RECON_API_CONNECTOR`.
    - `app/engine/webhook_sig.py`, `app/engine/ssrf_guard.py`, `app/engine/webhook_payload_mapper.py`, `app/services/api_connector.py`: tái sử dụng nguyên trạng, không viết lại bản sao.
    - Không hardcode cấu trúc JSON gửi B hay vị trí `callback_url`/`callback_token` — toàn bộ khai báo động trên `RECON_RELAY_ROUTE` (body path hoặc header name).
  - **Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn**:
    - Đường dẫn gốc chuẩn hóa `/api/v1/relay/*` và `/mock/system-b/*` (để giữ hợp đồng REST rõ ràng, chống trùng route và dễ cấu hình reverse proxy).
    - Ngưỡng tràn payload inline `_INLINE_PAYLOAD_MAX_BYTES = 256 * 1024` (đồng nhất với `webhook_inbound.py` để bảo vệ hiệu năng SQLite/Oracle).
    - Cờ chặn bảo mật: chỉ mount router `mock_b.py` khi `RECON_RELAY_ENABLE_MOCK_B=true` (mặc định `false` ở production).

## Quyết định kiến trúc
- **Tách cổng FastAPI riêng (`relay_api/main.py`, mặc định cổng `8060`)** tương tự `sso_server` — giữ nguyên Dash/Flask trên cổng `8050`, chia sẻ chung `app/services/`, `app/db/`, `app/schemas/`.
- **SQLite (WAL + `busy_timeout >= 5000ms`) làm mặc định test nội bộ, tương thích 100% Oracle** qua SQLAlchemy Core + `app/db/dialect.py` + Alembic batch mode.
- **Tách riêng tiến trình `worker/relay_runner.py`** khỏi `worker/runner.py` (dùng `ThreadPoolExecutor` + `httpx`) để job đối soát Excel nặng không làm nghẽn luồng trung chuyển message.
- **Cơ chế B 2 pha (ACK + Callback)**: ReconHub chủ động ghép `callback_url` từ `RECON_PUBLIC_BASE_URL` (không suy diễn từ `Host` header của A) + sinh `callback_token` 1 lần dùng (lưu SHA-256 hash), chèn vào payload hoặc header theo cấu hình Route.
- **Cơ chế A nhận kết quả kép (Push + Pull)**: tách riêng `B_STATUS` và `A_PUSH_STATUS` để A luôn Pull được kết quả ngay khi B xong, kể cả khi Push về A đang lỗi/retry.
- **Mock System B & Mock A Receiver tích hợp sẵn** cho môi trường test nội bộ để end-user bấm test toàn bộ kịch bản end-to-end ngay trên UI `/message-relay`.

## Các bước

### Bước 1 — Schema CSDL (SQLite ↔ Oracle), Dialect Claim & Pydantic DTO
- Làm:
  - Khai báo 4 bảng `RECON_RELAY_ROUTE`, `RECON_RELAY_MESSAGE`, `RECON_RELAY_HOP_LOG`, `RECON_RELAY_HEALTH_LOG` trong `app/db/metadata.py`.
  - Tạo Alembic migration chạy sạch trên SQLite (batch mode) và Oracle; đảm bảo `PRAGMA busy_timeout` cho SQLite trong `app/db/engine.py`; bổ sung claim nguyên tử trong `app/db/dialect.py`.
  - Tạo `app/schemas/relay.py` (DTO cấu hình tuyến, message, hop log, heartbeat, mock B) và bổ sung mã lỗi vào `app/schemas/errors.py`.
  - Chạy `uv run poe schema-introspect` cập nhật manifest cho `/data-model`.
- Test viết trước:
  - `tests/unit/test_relay_schema_and_dialect.py`: test migration upgrade/downgrade trên SQLite, unique `(ROUTE_ID, IDEMPOTENCY_KEY)`, claim không trùng giữa 2 worker, và `test_schema_inspector.py` / `test_schema_drift.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_relay_schema_and_dialect.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py -q` → xanh, schema drift = 0.

### Bước 2 — Tầng Nghiệp vụ (`relay_route`, `relay_message`, `relay_heartbeat`) & Security/Audit
- Làm:
  - Xây dựng `app/services/relay_route.py` (CRUD tuyến, RBAC ADMIN/TEMPLATE_OWNER, mã hóa secret bằng Fernet, sinh cURL mẫu cho A & B, ghi `RECON_AUDIT_LOG`).
  - Xây dựng `app/services/relay_message.py` (tiếp nhận A idempotent + kiểm tra HMAC/Bearer + tràn file > 256 KB, chuẩn bị payload/header chèn `callback_url` + `callback_token` gửi B, xử lý ACK từ B, xử lý Callback B kèm xác thực token/HMAC + `LATE_CALLBACK`, phục vụ A Pull đúng phạm vi route, Replay từ chặng `TO_B` hoặc `TO_A`, xóa dữ liệu payload test có audit).
  - Xây dựng `app/services/relay_heartbeat.py` (probe A/B qua `ssrf_guard`, Circuit Breaker 3 trạng thái, ghi `WORKER_HEARTBEAT_RELAY` qua `worker_health.py`).
- Test viết trước:
  - `tests/unit/test_relay_services.py`: test đủ luồng A→Hub→B(ACK)→B(Callback)→A(Push+Pull), idempotency trùng khóa, sai/hết hạn `callback_token`, callback muộn, SSRF bị chặn với `reply_to_url` nội bộ/loopback (khi không bật mock), RBAC bị từ chối với Viewer, audit log đầy đủ, Circuit Breaker đóng/mở.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_relay_services.py -q`, `uv run poe security-check` → xanh.

### Bước 3 — FastAPI Relay API (`relay_api/`), Mock System B & Relay Worker (`worker/relay_runner.py`)
- Làm:
  - Tạo `relay_api/main.py` với 4 endpoint chính (`POST /api/v1/relay/{route_code}`, `POST /api/v1/relay/callbacks/{correlation_id}`, `GET /api/v1/relay/messages/{correlation_id}`, `GET /api/v1/relay/health`) + OpenAPI `/docs`.
  - Tạo `relay_api/mock_b.py` (chỉ bật khi `RECON_RELAY_ENABLE_MOCK_B=true`): Mock System B (`ACK` ngay + gọi lại `callback_url` sau `delay_ms` với 5 kịch bản lỗi/thành công + toggle Health `UP/DOWN`) và Mock System A callback receiver.
  - Tạo `worker/relay_runner.py` (tiến trình độc lập, `ThreadPoolExecutor` + `httpx`, Exponential Backoff + DLQ, SLA timeout scanner, Heartbeat prober).
  - Bổ sung lệnh poe `relay-api`, `relay-worker` trong `pyproject.toml`, cập nhật `.env.example` (`RECON_PUBLIC_BASE_URL`, `RECON_RELAY_API_PORT`, `RECON_RELAY_ENABLE_MOCK_B`), và hỗ trợ tùy chọn khởi chạy trong `scripts/dev_server.py`.
- Test viết trước:
  - `tests/integration/test_relay_fastapi_e2e_flow.py`: dùng `TestClient`/server thật + Mock B + Relay Worker test đủ 5 kịch bản (thành công Push+Pull, chậm, B từ chối ACK 500, B timeout không callback + late callback, Push A lỗi nhưng Pull A vẫn lấy được kết quả + Replay Push A).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/integration/test_relay_fastapi_e2e_flow.py -q` → xanh.

### Bước 4 — Giao diện `/message-relay` (3 Tab · Workflow trực quan · Nút Test End-to-End Mock B)
- Làm:
  - Đăng ký menu `message_relay` (nhóm Tích hợp / Vận hành) trong `app/services/menu_sync.py` & phân quyền RBAC.
  - Tạo component `app/ui/components/relay_workflow_diagram.py`: vẽ **Sơ đồ Workflow 4 chặng trực quan** (A vào → Gửi B & ACK → B Callback → nhánh song song Push A / Pull A) bằng Structured HTML Cards + CSS tokens, hỗ trợ Sáng/Tối, bấm vào từng chặng để mở khung chi tiết Payload/Headers/Latency/Lỗi.
  - Tạo trang `app/ui/pages/message_relay.py` (3 Tab: *Theo dõi & Workflow*, *Tuyến kết nối & Luồng mẫu*, *Giám sát Heartbeat*):
    - Bảng Tabulator có `saved_view_toolbar` + `Ẩn/hiện cột`.
    - Modal **Chạy thử End-to-End (Mock System B)** cho phép chọn tuyến, nhập/chọn JSON mẫu, chọn kịch bản Mock B (`Thành công`, `Chậm 3s`, `B lỗi ACK 500`, `B quá hạn không gọi lại`, `B trả lỗi nghiệp vụ`) và xem Workflow chuyển trạng thái từng bước trực tiếp trên UI.
    - Nút **Gửi lại sang B**, **Đẩy lại về A**, **Gọi thử Pull như A**, **Copy cURL mẫu**, **Ping Heartbeat ngay**, **Bật/tắt Mock B DOWN** (khi bật chế độ test).
- Test viết trước:
  - `tests/unit/test_page_message_relay.py`: test layout, RBAC gate, render Workflow diagram cho đủ trạng thái (`ACCEPTED`, `WAITING_B_RESULT`, `COMPLETED`, `TIMEOUT_WAITING_B`, `DLQ`), không lộ secret trong DOM/Store.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run pytest tests/unit/test_page_message_relay.py -q` → xanh.

### Bước 5 — Kiểm thử Playwright E2E 100% Action, Rà soát UI & Đóng gói
- Làm:
  - Viết `tests/e2e/test_message_relay_e2e.py` khởi chạy đồng thời Dash (`:8050` động), FastAPI Relay API + Mock B (`:8060` động) và Relay Worker trên SQLite cô lập.
  - Bấm thử nghiệm **100% component có action** trong `checklist.md` (chạy thử End-to-End qua Mock B, quan sát Workflow nhảy đủ 4 bước, bấm từng bước xem chi tiết, kiểm tra Pull API, thử kịch bản lỗi + Replay, tạo/sửa Route + Copy cURL, Ping Heartbeat + bật Mock B DOWN để thấy Circuit Breaker, phân quyền Viewer).
  - Kiểm tra cuộn 2D nội bộ (`.tabulator-tableholder`, panel Workflow phải) ở `1440×900` (Sáng & Tối) và `1366×768`, `scrollWidth <= innerWidth`, `scrollHeight <= innerHeight`, `requestAnimationFrame < 1500 ms`, 0 lỗi console JS, 0 lỗi HTTP 5xx.
  - Kiểm tra `/data-model` hiển thị đủ 4 bảng `RECON_RELAY_*` với drift = 0.
- Test viết trước: `tests/e2e/test_message_relay_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test`, `uv run pytest tests/e2e/test_message_relay_e2e.py -v` → toàn bộ xanh.

## Chấp nhận khi
- [ ] FastAPI Relay API chạy độc lập (tách cổng khỏi Dash), có OpenAPI `/docs`, nhận A trả `202 Accepted` trong `< 200ms`.
- [ ] Luồng 2 pha với B hoạt động trọn vẹn: ReconHub chìa `callback_url` + `callback_token` (SHA-256 hash) cho B, ghi nhận ACK tức thì, nhận Callback khi B xong, xử lý đúng `TIMEOUT_WAITING_B` và `LATE_CALLBACK`.
- [ ] A nhận được kết quả qua **cả Push (retry Exponential Backoff + DLQ) lẫn Pull (`GET`)**, tách bạch trạng thái để Push lỗi không chặn Pull và Replay về A không gọi lại B.
- [ ] Heartbeat 2 lớp (Relay Worker + đầu cuối A/B kèm Circuit Breaker) hoạt động và hiển thị trực quan.
- [ ] Màn hình `/message-relay` có **Workflow 4 chặng trực quan** dễ hiểu cho end-user và nút **Test End-to-End với Mock System B** chạy thông suốt ngay trên UI.
- [ ] Tương thích 100% SQLite (WAL) và Oracle (Alembic + `dialect.py` + `migrate-metadata`).
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` và `tests/e2e/test_message_relay_e2e.py` (100% action) đều xanh.

### Data Model Impact
- [ ] Migration cập nhật (Alembic chạy được trên SQLite batch mode và Oracle).
- [ ] DB model cập nhật (`RECON_RELAY_ROUTE`, `RECON_RELAY_MESSAGE`, `RECON_RELAY_HOP_LOG`, `RECON_RELAY_HEALTH_LOG`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Vị trí đặt menu **Trung chuyển API (`/message-relay`)**: đặt trong nhóm **CẤU HÌNH** (cạnh *Luồng tích hợp*) hay nhóm **ĐỐI SOÁT / VẬN HÀNH** (cạnh *Hàng đợi & worker*)?
- Quy ước mặc định cho vị trí nhúng `callback_url` & `callback_token` khi gửi sang Hệ thống B: ưu tiên mặc định ở **HTTP Header** (`X-Callback-Url`, `X-Callback-Token`, `X-Correlation-Id`) hay trong **JSON Body** (vẫn cho phép cấu hình đổi trên từng Route)?
- Thời hạn lưu giữ payload chi tiết (`RECON_RELAY_MESSAGE` / `storage/relay/`) mặc định cảnh báo bao nhiêu ngày (vd 30 ngày giống dữ liệu tạm)?
