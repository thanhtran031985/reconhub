# Implementation Plan — 131-internal-chat-core

> Kế hoạch triển khai **Ứng dụng Chat nội bộ GĐ1 nhúng trực tiếp trong ReconHub (Phương án C)** trên nhánh `feat/131-internal-chat-core`. Đã chốt giữ mặc định (mọi user có quyền menu `chat` được tạo nhóm; người gửi sửa/thu hồi tin của chính mình không giới hạn thời gian) ngày 2026-12-10.

## Bài học áp dụng (Project Learning Memory V2)
- `UI-006`, `UI-007`, `UI-008`, `UI-010`, `UI-011`, `UI-012`, `UI-013`, `CAND-UI-004`, `CAND-UI-005`.
- Ràng buộc thiết kế áp dụng xuyên suốt:
  - Không đặt hậu tố `-body` cho container bên trong `dmc.Modal` (`chat-new-room-modal-content`, `chat-members-modal-content`).
  - Giữ đủ placeholder ẩn cho `app-chat-indicator` / `app-chat-shortcut` khi `ctx=None` hoặc trên `_SHELLLESS_PATHS` (`CAND-UI-005`).
  - Luồng tin nhắn dựng bằng JS clientside thuần (`document.createElement` + `textContent`, **0 `.innerHTML`**) chống XSS và cuộn mượt không chớp DOM.
  - Mọi upload tệp đính kèm có thanh/nhãn tiến trình tức thì (`UI-013`) và tắt sạch ở cả nhánh thành công lẫn lỗi.
  - 4 bảng mới (`RECON_CHAT_ROOM`, `RECON_CHAT_MEMBER`, `RECON_CHAT_MESSAGE`, `RECON_CHAT_ATTACHMENT`) bắt buộc chạy `uv run poe schema-introspect`, giữ `drift = 0`, và đồng bộ các kiểm thử Data Model (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_data_model_e2e.py`).
  - Bấm thử 100% component có action trong Playwright E2E (`tests/e2e/test_chat_e2e.py`) gồm 2 tài khoản chat realtime qua SSE, đo `rAF < 1500 ms` và persist qua F5.

## Đối chiếu chuẩn ngành & nội bộ (2 chiều)
- **Nội bộ ReconHub**:
  - `app/ui/layout/shell.py` (`app-notif-bell` + `app-notif-indicator` + `app-notif-poll`): mẫu Topbar Badge + placeholder ẩn khi chưa đăng nhập.
  - `app/routes/file_routes.py` (`_resolve_confined_storage_path` + `send_file`): mẫu tải tệp an toàn chống Path Traversal.
  - `app/ui/pages/ocr_documents.py` + `app/ui/assets/ocr_documents.js`: mẫu Master–Detail cuộn độc lập 2 cột (`UI-010`), JS clientside 0 `.innerHTML`, 100% design token Sáng/Tối.
- **Chuẩn ngành / Big Tech**:
  - **Slack / Mattermost**: ưu điểm `DIRECT_KEY` chống trùng 1–1, watermark `LAST_READ_MSG_ID` tính unread chính xác và cursor pagination `before_id`/`after_id`; nhược điểm cần cluster/Redis/Elasticsearch → chọn mô hình schema & cursor pagination tinh gọn trên SQLite/Oracle.
  - **Microsoft Teams / Zulip**: ưu điểm phòng gắn ngữ cảnh nghiệp vụ và kiểm soát thành viên/file chặt chẽ; nhược điểm UI nặng nhiều tầng → chọn đặt sẵn `CONTEXT_ENTITY`/`CONTEXT_ID` cho GĐ2 và confine tệp trong `storage/chat/`.
  - **Linear / GitHub Live Updates (SSE + REST POST)**: ưu điểm 0 package mới, chạy mượt trên WSGI đa luồng (Waitress/Gunicorn), đi qua VPN/proxy doanh nghiệp dễ hơn WebSocket → chọn SSE (`GET /api/v1/chat/stream`) + REST POST + `InMemoryChatBus` (trừu tượng hóa `ChatRealtimeBus` để nâng cấp Redis/DB bus sau) + fallback polling.

## Thiết kế tái sử dụng & chống hardcode
- **Tách dùng chung**:
  - `app/engine/chat_bus.py`: giao diện `ChatRealtimeBus` + `InMemoryChatBus` (thread-safe `queue.Queue` giới hạn sức chứa, auto-cleanup) có thể tái sử dụng cho push realtime chuông thông báo hoặc hàng đợi OCR/Run.
  - `app/engine/chat_rules.py`: hàm thuần `build_direct_key`, validate nội dung/tệp đính kèm, chuẩn hóa tên tệp & confine path.
  - Schema chuẩn bị sẵn `CONTEXT_ENTITY`, `CONTEXT_ID`, `MENTIONS_JSON`, `CONTEXT_REFS_JSON` để GĐ2 nối Drawer ngữ cảnh không cần migration phá vỡ.
- **Chống hardcode**:
  - `CHAT_MAX_ATTACHMENT_MB` cấu hình qua `app/core/config.py` & `.env.example` (mặc định 20 MB); quyền truy cập `/chat` cấu hình động qua `RECON_ROLE_MENU` (`app/ui/menus.py`).
- **Quy ước bảo mật cố định**:
  - Blocklist đuôi thực thi nguy hiểm (`.exe`, `.bat`, `.cmd`, `.ps1`, `.sh`, `.msi`, `.vbs`, `.js`, `.mjs`, `.html`, `.htm`, `.svg`, `.php`, `.dll`, `.scr`) và tiền tố `/api/v1/chat/*`, `/download/chat-attachment/<id>`.

## Kiểm soát `ponytail-review` (từ bước lập kế hoạch)
- **Tái sử dụng helper sẵn có**: `pk_from_insert` (`app/db/helpers.py`), `utc_now_naive` / `to_iso` (`app/core/time.py`), `write_audit_log` (`app/core/audit.py`), `_resolve_confined_storage_path` (`app/routes/file_routes.py`), `requires_menu` / `is_admin` (`app/services/perm.py`), `get_current_ctx` (`app/core/session.py`).
- **Chống N+1**:
  - `list_my_chat_rooms`: tải danh sách phòng + tin nhắn cuối (`LAST_MESSAGE_ID` join trực tiếp `RECON_CHAT_MESSAGE`) + đếm unread theo phòng bằng 1 câu `GROUP BY` + thành viên bằng 1 câu `IN (room_ids)` (tổng 3 query cố định bất kể số phòng!).
  - `list_room_messages`: 1 câu lấy trang tin nhắn + JOIN sender + LEFT JOIN reply message + 1 câu `IN (msg_ids)` lấy đính kèm (tổng 2 query cố định!).
- **Bảo mật & RBAC server-side**:
  - Mọi API `/api/v1/chat/*`, SSE `/api/v1/chat/stream` và `/download/chat-attachment/<id>` đều đi qua session auth (KHÔNG bypass trong `auth_and_security_guard`!), kiểm tra `Origin` chống CSRF trên POST/PATCH/DELETE, kiểm tra menu `chat` + thành viên phòng `RECON_CHAT_MEMBER` (chống IDOR 100%).
  - Mọi file tải về dùng `as_attachment=True` + `Cache-Control: no-store` chống XSS từ file upload.

## Kế hoạch 5 bước
1. **Bước 1 — Schema DB (4 bảng), Alembic Migration `0036`, Config, Menu `chat` & Data Model Explorer**
2. **Bước 2 — Engine thuần (`app/engine/chat_rules.py`) & Realtime Bus (`app/engine/chat_bus.py`)**
3. **Bước 3 — Repository (`app/repo/chat.py`) & Service Layer (`app/services/chat.py`)**
4. **Bước 4 — Flask REST API, SSE Stream (`app/routes/chat_routes.py`) & Download Attachment (`app/routes/file_routes.py`)**
5. **Bước 5 — Giao diện `/chat` (Master–Detail), Badge Topbar, Full-Action Playwright E2E (2 user realtime), Data Model E2E & `ponytail-review`**
