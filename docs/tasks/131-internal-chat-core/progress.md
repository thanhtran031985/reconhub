# Tiến độ — 131-internal-chat-core

Trạng thái: ✅ Hoàn thành (nhánh `feat/131-internal-chat-core`, `ponytail-review: Verdict: Ship.`).

## Bảng theo dõi bước
| Bước | Nội dung | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | Schema DB 4 bảng (`RECON_CHAT_*`), Migration `0036`, Config, Menu `chat` & Data Model Explorer | ✅ | 4 bảng `RECON_CHAT_*` + migration `0036_internal_chat_core.py`, `schema-introspect --check` xanh (86 bảng, 1180 cột, 110 quan hệ, 0 drift), đã đồng bộ test Data Model & Menu/Perm |
| 2 | Engine thuần (`app/engine/chat_rules.py`) & Realtime Bus (`app/engine/chat_bus.py`) | ✅ | `build_direct_key`, `validate_chat_attachment`, `resolve_confined_chat_path`, `InMemoryChatBus` (bounded queue, thread-safe); 16/16 unit test xanh |
| 3 | Repository (`app/repo/chat.py`) & Service Layer (`app/services/chat.py`) | ✅ | 0 N+1 (3 query danh sách phòng, 2 query phân trang tin nhắn, 1 query unread badge), anti-IDOR, audit log, explicit purge Spec 04; `test_chat_service.py` xanh |
| 4 | Flask REST API, SSE Stream (`app/routes/chat_routes.py`) & Download Attachment | ✅ | 16 REST endpoints + `GET /api/v1/chat/stream` SSE (kèm sửa `http_cache.py` không buffer/gzip `text/event-stream`) + `GET /download/chat-attachment/<id>` (session + Origin CSRF + confined + `as_attachment` + `no-store`); `test_chat_routes.py` xanh |
| 5 | Giao diện `/chat`, Badge Topbar, Full-Action Playwright E2E & `ponytail-review` | ✅ | UI `/chat` phong cách MS Teams + Telegram Desktop (`chat.py` + `chat.js` 0 innerHTML + native uncontrolled inputs + Slide-Over Info Drawer bên phải + nút icon tooltip + `✓`/`✓✓` realtime SSE `room.seen` + tab Lưu trữ độc lập + `.chat-*` 100% token), Topbar badge (`shell.py` giữ `CAND-UI-005`), E2E 2 user realtime SSE (`test_chat_e2e.py`) & `test_data_model_e2e.py` xanh, `typecheck`/`lint`/`security-check`/`memory-check` xanh, `ponytail-review: Verdict: Ship.` |
