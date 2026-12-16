# 131-internal-chat-core — Ứng dụng Chat nội bộ GĐ1 nhúng trực tiếp trong ReconHub (Phương án C: Chat 1–1 · Nhóm · Đính kèm · Realtime SSE · Badge Topbar)

- Mã: `TASK_131_INTERNAL_CHAT_CORE`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-10 - Giai đoạn: GĐ5 — Cộng tác & Tự động hóa nội bộ - Phụ thuộc: 19, 31, 118 - Nhánh git: `feat/131-internal-chat-core` Xây dựng **module Chat nội bộ Giai đoạn 1 (MVP dùng ngay)** theo **Phương án C** đã chốt — nhúng trực tiếp trên stack hiện có của ReconHub (Python 3.12 · Flask · Dash 3 + DMC 2.x · SQLAlchemy 2 Core SQLite/Oracle · không Docker · chạy Waitress Windows & Gunicorn Linux), dùng chung tài khoản `RECON_USER`, phân

# 131-internal-chat-core — Ứng dụng Chat nội bộ GĐ1 nhúng trực tiếp trong ReconHub (Phương án C: Chat 1–1 · Nhóm · Đính kèm · Realtime SSE · Badge Topbar)

- Ngày tạo: 2026-12-10
- Giai đoạn: GĐ5 — Cộng tác & Tự động hóa nội bộ
- Phụ thuộc: 19, 31, 118
- Nhánh git: `feat/131-internal-chat-core`

## Mục tiêu
Xây dựng **module Chat nội bộ Giai đoạn 1 (MVP dùng ngay)** theo **Phương án C** đã chốt — nhúng trực tiếp trên stack hiện có của ReconHub (Python 3.12 · Flask · Dash 3 + DMC 2.x · SQLAlchemy 2 Core SQLite/Oracle · không Docker · chạy Waitress Windows & Gunicorn Linux), dùng chung tài khoản `RECON_USER`, phân quyền menu `RECON_ROLE_MENU` và thư mục `storage/chat/`:
1. **Chat 1–1 (`DIRECT`) & Nhóm (`GROUP`)**: tạo nhanh hội thoại 1–1 (tự chống trùng phòng bằng `DIRECT_KEY`), tạo/đổi tên/lưu trữ nhóm, quản lý thành viên (`OWNER` / `MEMBER`), tắt thông báo phòng (`MUTED_YN`).
2. **Nhắn tin realtime mượt (< 100 ms) không cài thêm package ngoài**: sử dụng **Flask REST API + Server-Sent Events (`GET /api/v1/chat/stream`)** chạy tốt trên cả Waitress (Windows) lẫn Gunicorn (Linux), có cơ chế heartbeat + tự động fallback polling khi VPN/proxy ngắt kết nối dài.
3. **Đầy đủ thao tác nhắn tin cốt lõi**: gửi tin (`Enter` gửi / `Shift+Enter` xuống dòng), trả lời tin (`Reply`), sửa tin (`EDITED_AT`), xóa mềm/thu hồi (`DELETED_AT`), đính kèm tệp an toàn (`storage/chat/room_<id>/`, không tự xóa vĩnh viễn theo Spec 04), tải tệp chống IDOR, đánh dấu đã đọc (`LAST_READ_MSG_ID`) và hiển thị số tin chưa đọc trên từng phòng lẫn **Badge Chat ở Topbar**.
4. **Sẵn sàng cho GĐ2 không phải sửa schema**: thiết kế sẵn cột `CONTEXT_ENTITY`, `CONTEXT_ID` trên `RECON_CHAT_ROOM` và `MENTIONS_JSON`, `CONTEXT_REFS_JSON` trên `RECON_CHAT_MESSAGE` để GĐ2 nối `@mention` chuông thông báo, tìm kiếm toàn cục và Drawer thảo luận theo ngữ cảnh (`#Run`, `#Issue`, `#OCR-Doc`) mà không phá vỡ cấu trúc dữ liệu.

## Phạm vi
1. **Schema DB (4 bảng) & Alembic Migration (`0036_internal_chat_core.py`, SQLite batch mode & Oracle) + Data Model Explorer**:
   - `RECON_CHAT_ROOM`: `ID`, `ROOM_TYPE` (`DIRECT` | `GROUP` | `CONTEXT`), `DIRECT_KEY` (unique nullable dạng `min(u1,u2):max(u1,u2)` chống tạo trùng phòng 1–1), `NAME`, `DESCRIPTION`, `CONTEXT_ENTITY` (nullable: `RUN` | `ISSUE` | `OCR_DOC` | `BATCH_RUN`), `CONTEXT_ID` (nullable), `LAST_MESSAGE_ID` (nullable, tối ưu sắp xếp phòng không N+1), `LAST_MESSAGE_AT` (nullable), `IS_ARCHIVED` (`'Y'`/`'N'`), `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
   - `RECON_CHAT_MEMBER`: `ID`, `ROOM_ID` (FK `RECON_CHAT_ROOM.ID` `CASCADE`), `USER_ID` (FK `RECON_USER.ID`), `MEMBER_ROLE` (`OWNER` | `MEMBER`), `LAST_READ_MSG_ID` (nullable), `MUTED_YN` (`'Y'`/`'N'`), `JOINED_AT`, `LEFT_AT` (nullable) — unique `(ROOM_ID, USER_ID)`, index `(USER_ID, LEFT_AT)`.
   - `RECON_CHAT_MESSAGE`: `ID`, `ROOM_ID` (FK `RECON_CHAT_ROOM.ID` `CASCADE`), `SENDER_ID` (FK `RECON_USER.ID`), `BODY_TEXT` (`Text`), `REPLY_TO_MSG_ID` (self-FK nullable `RECON_CHAT_MESSAGE.ID`), `MENTIONS_JSON` (`JsonText`), `CONTEXT_REFS_JSON` (`JsonText`), `EDITED_AT`, `DELETED_AT`, `CREATED_AT` — index `(ROOM_ID, ID)`.
   - `RECON_CHAT_ATTACHMENT`: `ID`, `MESSAGE_ID` (FK `RECON_CHAT_MESSAGE.ID` `CASCADE`), `ROOM_ID` (FK `RECON_CHAT_ROOM.ID`), `FILE_NAME`, `FILE_EXT`, `FILE_SIZE_BYTES`, `FILE_SHA256`, `STORAGE_PATH`, `PURGED_AT`, `PURGED_BY`, `CREATED_BY`, `CREATED_AT` — index `(MESSAGE_ID)` và `(ROOM_ID)`.
   - Cập nhật `TABLE_DESCRIPTIONS` & phân hệ trong `app/services/schema_inspector.py`, chạy `uv run poe schema-introspect` đồng bộ `docs/data-model/` và cập nhật kiểm thử Data Model (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).
2. **Engine thuần & Realtime Event Bus (`app/engine/chat_rules.py`, `app/engine/chat_bus.py`)**:
   - `app/engine/chat_rules.py`: hàm thuần `build_direct_key(u1, u2)`, kiểm tra độ dài/nội dung tin nhắn, allowlist phần mở rộng tệp đính kèm an toàn (chặn `.exe`, `.bat`, `.ps1`, `.sh`, `.js`, `.html`, `.svg`…), chuẩn hóa tên tệp & confine đường dẫn trong `storage/chat/`, bộ lọc phân trang cursor (`before_id` / `after_id`).
   - `app/engine/chat_bus.py`: trừu tượng hóa `ChatRealtimeBus` (giao diện `subscribe(user_id)` / `unsubscribe` / `publish(user_ids, event)`) với cài đặt mặc định `InMemoryChatBus` (thread-safe `queue.Queue` giới hạn sức chứa chống tràn RAM, tự dọn subscriber khi client ngắt kết nối) — sẵn sàng thay bằng Redis/DB bus khi mở rộng đa tiến trình mà không sửa API hay UI.
3. **Repository & Service Layer (`app/repo/chat.py`, `app/services/chat.py`)**:
   - Quản lý phòng: `list_my_chat_rooms(ctx)` (trả danh sách phòng kèm tin nhắn cuối, tổng số chưa đọc tính bằng `GROUP BY` — **0 N+1 query**, danh sách thành viên tóm tắt), `open_or_create_direct_room(ctx, target_user_id)`, `create_group_room(ctx, dto)`, `update_group_room(ctx, room_id, dto)`, `add_room_members(ctx, room_id, user_ids)`, `remove_room_member(ctx, room_id, target_user_id)`, `leave_room(ctx, room_id)`, `archive_room(ctx, room_id)`, `toggle_room_mute(ctx, room_id, muted)`.
   - Quản lý tin nhắn & tệp: `list_room_messages(ctx, room_id, before_id=None, after_id=None, limit=50)` (cursor pagination + kèm thông tin Reply + danh sách Attachment trong 2 query), `send_chat_message(ctx, room_id, dto, files=None)` (ghi DB + lưu tệp vào `storage/chat/room_<id>/` + phát sự kiện realtime cho thành viên phòng), `edit_chat_message(ctx, message_id, body_text)` (chỉ người gửi), `soft_delete_chat_message(ctx, message_id)` (người gửi hoặc `OWNER`/`ADMIN`), `mark_room_read(ctx, room_id, last_msg_id)`, `get_total_unread_count(ctx)`, `get_chat_attachment_for_download(ctx, attachment_id)`, `purge_chat_attachment(ctx, attachment_id)` (xóa tệp chủ động theo yêu cầu — Spec 04).
   - **Bảo mật & Audit**: mọi hàm service đều kiểm tra tư cách thành viên phòng (`_require_room_member` / `_require_room_owner_or_admin`) chống IDOR tuyệt đối; ghi `RECON_AUDIT_LOG` trong cùng transaction cho tạo/sửa/lưu trữ nhóm, thêm/xóa thành viên và xóa tệp đính kèm.
4. **Flask REST API, SSE Stream & File Download (`app/routes/chat_routes.py`, `app/routes/file_routes.py`, `app/ui/app.py`)**:
   - Đăng ký Blueprint `chat_bp` (bắt buộc đã đăng nhập phiên `RECON_USER` — không mở public, kiểm tra `Origin` chống CSRF cho mọi POST/PATCH/DELETE, trả `Cache-Control: no-store`):
     - `GET /api/v1/chat/rooms` · `POST /api/v1/chat/rooms/direct` · `POST /api/v1/chat/rooms/group` · `PATCH /api/v1/chat/rooms/<id>` · `POST /api/v1/chat/rooms/<id>/members` · `DELETE /api/v1/chat/rooms/<id>/members/<user_id>` · `POST /api/v1/chat/rooms/<id>/archive` · `POST /api/v1/chat/rooms/<id>/mute`.
     - `GET /api/v1/chat/rooms/<id>/messages` · `POST /api/v1/chat/rooms/<id>/messages` (JSON hoặc `multipart/form-data` kèm đính kèm, giới hạn dung lượng chống tràn RAM) · `PATCH /api/v1/chat/messages/<id>` · `DELETE /api/v1/chat/messages/<id>` · `POST /api/v1/chat/rooms/<id>/read`.
     - `GET /api/v1/chat/users` (danh sách user nội bộ đang hoạt động để chọn mở chat 1–1 / thêm vào nhóm — không lộ thông tin nhạy cảm) · `GET /api/v1/chat/unread-count`.
     - `GET /api/v1/chat/stream` (SSE `text/event-stream`, heartbeat định kỳ 15s, hỗ trợ `Last-Event-ID` / fallback polling).
   - Bổ sung route `GET /download/chat-attachment/<int:attachment_id>` trong `app/routes/file_routes.py` (xác thực phiên + thành viên phòng + `_resolve_confined_storage_path` chống Path Traversal & IDOR).
5. **Giao diện `/chat` & Badge Topbar (`app/ui/pages/chat.py`, `app/ui/assets/chat.js`, `app/ui/assets/custom.css`, `app/ui/layout/shell.py`, `app/ui/menus.py`)**:
   - Đăng ký menu `chat` (`/chat`, tên `"Chat nội bộ"`, icon `lucide:message-square`) trong `app/ui/menus.py` (tự đồng bộ qua `menu_sync.py`, phân quyền theo `RECON_ROLE_MENU`).
   - **Trang `/chat`** chuẩn Fluent Compact + Master–Detail, 100% design token Sáng/Tối, cuộn độc lập 2 cột (`UI-010`), dựng luồng tin nhắn bằng JS clientside thuần (`document.createElement` + `textContent`, **0 `.innerHTML`**):
     - **Cột trái (Master ~310px)**: tìm phòng/người, bộ lọc (`Tất cả` / `Chưa đọc` / `Nhóm`), nút **Tin nhắn mới** (Modal chọn 1 người mở chat 1–1 hoặc chọn nhiều người + tên nhóm để tạo nhóm), danh sách phòng hiện tin cuối, thời gian giờ VN và badge số chưa đọc.
     - **Cột phải (Detail)**: header phòng (tên, số thành viên, nút **Quản lý thành viên** mở Modal thêm/xóa/rời nhóm/lưu trữ, nút tắt/bật thông báo phòng, tìm tin trong phòng), luồng tin nhắn (nút **Tải tin cũ hơn**, phân tách ngày, nhóm tin cùng người gửi, trích dẫn Reply, thẻ đính kèm có nút tải & xóa tệp chủ động, hành động hover **Trả lời / Sửa / Thu hồi**), khung nhập hỗ trợ `Enter` gửi / `Shift+Enter` xuống dòng, thanh báo đang trả lời / đang sửa, chọn tệp đính kèm, trạng thái kết nối realtime (`Trực tuyến` / `Đang kết nối lại`).
   - **Badge Chat trên Topbar** (`app/ui/layout/shell.py`, đặt cạnh chuông thông báo `app-notif-bell`): hiển thị tổng số tin chưa đọc (`app-chat-badge-indicator`), bấm mở nhanh `/chat` (giữ placeholder ẩn khi `ctx=None` theo `CAND-UI-005`).

## Ngoài phạm vi
- **Thuộc GĐ2 (tách thành task sau)**: `@mention` tự đẩy thông báo chuông, tìm kiếm tin nhắn toàn cục xuyên phòng, và Drawer **Thảo luận** gắn ngữ cảnh trực tiếp trên trang `/runs`, `/issues`, `/ocr-documents`.
- Không tích hợp gọi thoại / video call (WebRTC), không xây ứng dụng mobile riêng (iOS/Android), không cài đặt Redis / RabbitMQ / `flask-socketio` hay Docker.
- Không tự động xóa vĩnh viễn tệp đính kèm (tuân thủ Spec 04 — chỉ xóa khi người dùng/Admin chủ động yêu cầu).

## Thiết kế
- Phong cách Fluent Compact + Master–Detail (`designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`), 100% design token Sáng/Tối (xanh `test_dark_mode73.py`).
- Tham chiếu quy chuẩn đã học: cuộn độc lập 2 cột (`UI-010`), lưu DB bền vững qua F5 (`UI-011`), kiểm kê E2E 100% action + `rAF < 1500 ms` (`UI-012`), thanh xử lý khi upload đính kèm (`UI-013`), nhãn sạch không emoji/chấm than (`UI-007`), canh giữa switch (`UI-008`), giữ placeholder Topbar khi chưa đăng nhập (`CAND-UI-005`), tránh hậu tố `-body` trong inner Modal (`CAND-UI-004`).

## Spec liên quan
- `docs/specs/04_storage_temp_audit.md` (lưu tệp cục bộ không tự xóa, `RECON_AUDIT_LOG`)
- `docs/specs/05_services_pages.md` (quy ước `ServiceResult`, RBAC, menu)
- `docs/specs/08_oracle_metadata.md` (tương thích Alembic SQLite batch mode & Oracle)
- `docs/specs/11_menu_permission.md` (đăng ký menu & phân quyền `RECON_ROLE_MENU`)

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/layout/shell.py` & `app/services/notification.py`: mẫu Indicator trên Topbar + polling chuông thông báo + giữ placeholder ẩn khi `ctx=None`.
  - `app/routes/file_routes.py`: mẫu `_resolve_confined_storage_path` + `send_file` tải tệp an toàn chống Path Traversal.
  - `app/ui/pages/ocr_documents.py` & `app/ui/assets/ocr_documents.js`: mẫu Master–Detail cuộn độc lập 2 cột + JS clientside thuần (`document.createElement` + `textContent`, 0 `.innerHTML`) giúp render mượt và không chớp DOM.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Slack / Mattermost** | Mô hình Channel + DM chuẩn vàng; tính unread cực chính xác nhờ watermark `last_read_msg_id` và phân trang cursor theo `before_id` (không nhảy dòng khi có tin mới) | Kiến trúc lớn (cần WebSocket cluster, Redis, Elasticsearch, mobile app) vượt xa nhu cầu nhúng nội bộ | **Chọn mô hình dữ liệu & phân trang**: `DIRECT_KEY` chống trùng 1–1, watermark `LAST_READ_MSG_ID` tính unread O(1)/`GROUP BY`, cursor pagination `before_id`/`after_id` |
| **Microsoft Teams / Zulip** | Mạnh về cộng tác theo ngữ cảnh công việc (gắn phòng theo thực thể nghiệp vụ), kiểm soát thành viên chặt chẽ và quản trị tệp nội bộ theo chính sách doanh nghiệp | Giao diện nhiều tầng phức tạp; vận hành on-premise nặng tài nguyên | **Chọn tư duy phòng theo ngữ cảnh & quản trị tệp**: chuẩn bị sẵn cột `CONTEXT_ENTITY`/`CONTEXT_ID` cho GĐ2, kiểm quyền thành viên ở mọi API/download, lưu tệp confined trong `storage/chat/` không tự xóa |
| **Linear / GitHub Live Updates (SSE + REST POST)** | Dùng SSE 1 chiều (server → client) kết hợp HTTP REST POST chuẩn cho thao tác gửi/sửa/xóa; đi qua VPN/reverse proxy doanh nghiệp dễ hơn WebSocket, tương thích 100% WSGI đa luồng (Waitress/Gunicorn) mà không cần `eventlet`/`gevent` | Không hỗ trợ truyền nhị phân 2 chiều như WebSocket (không làm voice/video) | **Chọn kiến trúc truyền tải SSE + REST POST** kèm `InMemoryChatBus` (có giao diện trừu tượng để nâng cấp multi-process sau) + fallback polling nhẹ |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `app/engine/chat_bus.py` (`ChatRealtimeBus` / `InMemoryChatBus`): bus sự kiện SSE dùng chung, có thể tái sử dụng để đẩy thông báo realtime cho chuông Topbar hoặc tiến độ hàng đợi OCR/Run về sau.
    - `app/engine/chat_rules.py`: bộ quy tắc chuẩn hóa `DIRECT_KEY`, kiểm duyệt tệp đính kèm, cursor pagination thuần không phụ thuộc DB/UI.
    - Schema `RECON_CHAT_ROOM` (`CONTEXT_ENTITY`, `CONTEXT_ID`) & `RECON_CHAT_MESSAGE` (`MENTIONS_JSON`, `CONTEXT_REFS_JSON`) mở sẵn cho GĐ2 (Drawer thảo luận theo Run/Issue/OCR Doc) mà không cần migration phá vỡ.
  - **Chống hardcode**:
    - Giới hạn dung lượng tệp đính kèm (`CHAT_MAX_ATTACHMENT_MB`), độ dài tối đa tin nhắn, chu kỳ heartbeat SSE cấu hình hóa qua `app/core/config.py` / hằng cấu hình tập trung (không rải rác ở route và UI).
    - Quyền truy cập `/chat` cấu hình động qua `RECON_ROLE_MENU` giống toàn bộ màn hình khác của ReconHub.
  - **Điểm buộc quy ước cố định (nếu có) & lý do không có cách tối ưu hơn**:
    - Danh sách đuôi tệp thực thi nguy hiểm bị chặn (`.exe`, `.bat`, `.cmd`, `.ps1`, `.sh`, `.msi`, `.vbs`, `.js`, `.html`, `.svg`) để bảo đảm an toàn bảo mật mặc định chống XSS/RCE; tiền tố API `/api/v1/chat/*` và `/download/chat-attachment/<id>`.

## Quyết định kiến trúc
1. **Nhúng trực tiếp vào ReconHub (Phương án C)**, chia 2 giai đoạn rõ ràng — Task 131 triển khai trọn vẹn **GĐ1 (MVP dùng ngay)**; GĐ2 (`@mention` chuông thông báo, tìm kiếm toàn cục, Drawer ngữ cảnh Run/Issue/OCR) tách thành task riêng để giữ phạm vi gọn và kiểm soát chất lượng chặt.
2. **Realtime bằng SSE (`GET /api/v1/chat/stream`) + REST API** thay vì WebSocket/`flask-socketio`: 0 package mới, chạy ổn định trên Waitress Windows & Gunicorn Linux, đi qua VPN/proxy doanh nghiệp sạch sẽ, có fallback polling tự động khi mất kết nối SSE.
3. **Render luồng tin nhắn bằng JS clientside thuần (`app/ui/assets/chat.js`)** (`document.createElement` + `textContent`, 0 `.innerHTML`) gọi trực tiếp `/api/v1/chat/*`: cuộn mượt 60fps, không bị chớp/mất vị trí con trỏ hay xung đột callback Dash, vẫn giữ nguyên lớp vỏ trang Dash + Topbar + theme Mantine Sáng/Tối.
4. **Bảo mật nghiêm ngặt ở tầng server**: mọi endpoint đọc/gửi/sửa/xóa/SSE/tải tệp đều xác thực phiên `RECON_USER` + kiểm tra thành viên phòng (`RECON_CHAT_MEMBER`) chống IDOR, kiểm tra `Origin` chống CSRF, giới hạn dung lượng stream chống tràn RAM, confine đường dẫn trong `storage/chat/`, và ghi `RECON_AUDIT_LOG` cho các thao tác quản trị phòng & xóa tệp.

## Các bước
### Bước 1 — Schema DB (4 bảng), Alembic Migration `0036`, Config & Data Model Explorer
- Làm:
  - Khai báo 4 bảng `RECON_CHAT_ROOM`, `RECON_CHAT_MEMBER`, `RECON_CHAT_MESSAGE`, `RECON_CHAT_ATTACHMENT` trong `app/db/metadata.py` và tạo migration `migrations/versions/0036_internal_chat_core.py` (SQLite batch mode & Oracle).
  - Thêm mã lỗi `CHAT_*` vào `app/schemas/errors.py`, Pydantic DTOs vào `app/schemas/chat.py`, biến cấu hình `CHAT_MAX_ATTACHMENT_MB` vào `app/core/config.py` & `.env.example`, đăng ký menu `chat` trong `app/ui/menus.py`.
  - Cập nhật `app/services/schema_inspector.py`, chạy `uv run poe db-migrate` và `uv run poe schema-introspect`, đồng bộ các kiểm thử đếm bảng Data Model.
- Test viết trước: unit test migration & DTOs (`tests/unit/test_chat_rules.py`), `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run poe db-migrate`, `uv run poe schema-introspect --check`, `uv run pytest tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -q`.

### Bước 2 — Engine thuần (`app/engine/chat_rules.py`) & Realtime Bus (`app/engine/chat_bus.py`)
- Làm:
  - Xây dựng `app/engine/chat_rules.py` (`build_direct_key`, validate nội dung tin nhắn, allowlist/blocklist phần mở rộng tệp đính kèm an toàn, sanitize tên tệp & confine đường dẫn trong `storage/chat/`).
  - Xây dựng `app/engine/chat_bus.py` (`ChatRealtimeBus` + `InMemoryChatBus` thread-safe theo `user_id`, giới hạn queue chống tràn RAM, heartbeat & tự dọn subscriber).
- Test viết trước: `tests/unit/test_chat_rules.py` & `tests/unit/test_chat_bus.py` (trùng/đảo ngược `build_direct_key`, chặn đuôi nguy hiểm `.exe`/`.html`/`.svg`, đa subscriber nhận đúng sự kiện theo `user_id`, đầy queue không block publisher).
- Kiểm tra: `uv run pytest tests/unit/test_chat_rules.py tests/unit/test_chat_bus.py -q`.

### Bước 3 — Repository (`app/repo/chat.py`) & Service Layer (`app/services/chat.py`)
- Làm:
  - Xây dựng `app/repo/chat.py` (SQLAlchemy Core tương thích SQLite & Oracle, tính unread & tin cuối bằng batch/GROUP BY chống N+1, cursor pagination theo `before_id`/`after_id`).
  - Xây dựng `app/services/chat.py` (`@service`, `@requires_menu("chat")`): đầy đủ vòng đời phòng 1–1 & nhóm, thành viên, gửi/sửa/xóa mềm/trả lời tin nhắn, đính kèm & xóa tệp chủ động (Spec 04), đánh dấu đã đọc, tổng unread, phát sự kiện vào `ChatRealtimeBus`, kiểm quyền thành viên chống IDOR và ghi `RECON_AUDIT_LOG`.
- Test viết trước: `tests/unit/test_chat_service.py` (chống tạo trùng phòng 1–1, chống IDOR khi user ngoài phòng đọc/gửi/tải file/xem thành viên, sửa/xóa tin đúng quyền, tính unread chính xác trước/sau `mark_room_read`, xóa mềm giữ nguyên chuỗi Reply, ghi `RECON_AUDIT_LOG`, xóa tệp chủ động `PURGED_AT`).
- Kiểm tra: `uv run pytest tests/unit/test_chat_service.py -q`.

### Bước 4 — Flask REST API, SSE Stream (`app/routes/chat_routes.py`) & Download Attachment (`app/routes/file_routes.py`)
- Làm:
  - Tạo Blueprint `chat_bp` (`/api/v1/chat/*` gồm REST CRUD phòng/thành viên/tin nhắn/đã đọc/unread + `GET /api/v1/chat/stream` SSE), đăng ký vào `app/ui/app.py` (bắt buộc phiên đăng nhập, kiểm tra `Origin` chống CSRF, giới hạn kích thước stream chống tràn RAM, `Cache-Control: no-store`).
  - Bổ sung `GET /download/chat-attachment/<int:attachment_id>` trong `app/routes/file_routes.py` kiểm quyền thành viên + `_resolve_confined_storage_path` + `Content-Disposition: attachment` (chặn inline HTML/SVG XSS).
- Test viết trước: `tests/unit/test_chat_routes.py` (chưa đăng nhập → 401/302, sai Origin → 403, gửi tin JSON & multipart đính kèm, quá dung lượng → 413, đuôi nguy hiểm → 400, tải đính kèm của phòng khác → 403/404, SSE stream nhận sự kiện tin nhắn mới realtime).
- Kiểm tra: `uv run pytest tests/unit/test_chat_routes.py -q`.

### Bước 5 — Giao diện `/chat` (Master–Detail), Badge Topbar & Full-Action Playwright E2E + `ponytail-review`
- Làm:
  - Dựng trang `app/ui/pages/chat.py` + controller `app/ui/assets/chat.js` (0 `.innerHTML`, chỉ `document.createElement` + `textContent`, SSE `EventSource` + auto-reconnect + fallback polling) + CSS token trong `app/ui/assets/custom.css`.
  - Gắn Badge Chat chưa đọc (`app-chat-badge-indicator`) lên Topbar trong `app/ui/layout/shell.py` (kèm placeholder ẩn khi `ctx=None`).
  - Viết `tests/unit/test_page_chat.py` (kiểm tra 0 hex, 0 emoji, 0 `.`, 0 `.innerHTML`, đầy đủ ID) và `tests/e2e/test_chat_e2e.py` (2 tài khoản thật mở 2 context trình duyệt kiểm chứng gửi/nhận realtime qua SSE, tạo chat 1–1 & nhóm, quản lý thành viên, Reply, Sửa, Thu hồi, đính kèm & tải tệp, đánh dấu đã đọc, Badge Topbar cập nhật, persist qua F5, bấm thử **100% component có action** ở 1440×900 & 1366×768 Light/Dark với `rAF < 1500 ms`).
  - Chạy `tests/e2e/test_data_model_e2e.py` xác nhận 4 bảng `RECON_CHAT_*` hiện đúng trên `/data-model`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, toàn bộ suite Chat + Data Model + Dark Mode + E2E, và `ponytail-review: Verdict: Ship.`.

## Chấp nhận khi
- [ ] Người dùng đã cấp quyền menu `chat` có thể mở `/chat`, tạo/mở chat **1–1** (không trùng phòng) và **nhóm**, thêm/xóa/rời thành viên, lưu trữ nhóm, tắt/bật thông báo phòng.
- [ ] Gửi tin nhắn (`Enter` / `Shift+Enter`), trả lời (`Reply`), sửa tin (`Đã chỉnh sửa`), thu hồi/xóa mềm (`Tin nhắn đã được thu hồi`), đính kèm tệp và tải xuống an toàn; người nhận thấy tin nhắn xuất hiện **realtime qua SSE** (và tự phục hồi qua fallback polling nếu ngắt kết nối).
- [ ] Số tin chưa đọc tính chính xác trên từng phòng và hiển thị trên **Badge Chat ở Topbar**; đọc tin tự giảm badge về 0 và bền vững qua F5.
- [ ] Bảo mật đạt chuẩn: chống IDOR 100% ở mọi API/SSE/download, chống XSS (0 `.innerHTML`, escape toàn bộ nội dung), chống CSRF (`Origin` check), confine tệp trong `storage/chat/`, chặn đuôi thực thi nguy hiểm, không tự xóa tệp đính kèm, ghi `RECON_AUDIT_LOG`.
- [ ] Playwright E2E bấm thử **100% component có action** trên `/chat` và Topbar (gồm 2 user chat realtime), `requestAnimationFrame < 1500 ms`, 1440×900 & 1366×768 Sáng/Tối, 0 lỗi console/page/HTTP ≥ 400.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run poe schema-introspect --check`, các suite unit/E2E xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.

### Data Model Impact
- [ ] Migration cập nhật (`0036_internal_chat_core.py`: `RECON_CHAT_ROOM`, `RECON_CHAT_MEMBER`, `RECON_CHAT_MESSAGE`, `RECON_CHAT_ATTACHMENT`).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi (4 bảng `RECON_CHAT_*` xuất hiện đúng phân hệ).
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).

## Câu hỏi mở
- Quyền tạo nhóm chat: mặc định cho mọi user có quyền menu `chat` tạo nhóm (và chỉ `OWNER` của nhóm hoặc `ADMIN` mới được đổi tên/thêm-xóa thành viên/lưu trữ nhóm) — xác nhận nếu muốn siết chỉ `ADMIN` được tạo nhóm.
- Thời hạn sửa/thu hồi tin nhắn: mặc định cho phép người gửi sửa/thu hồi tin nhắn của chính mình không giới hạn thời gian (kèm dấu vết `Đã chỉnh sửa` / `Tin nhắn đã được thu hồi`) — xác nhận nếu muốn giới hạn cửa sổ phút (ví dụ 15 phút).
