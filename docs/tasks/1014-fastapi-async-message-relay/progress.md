# Tiến độ — 1014-fastapi-async-message-relay

Trạng thái: ⬜

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema CSDL (SQLite ↔ Oracle), Dialect Claim & Pydantic DTO | ⬜ | | |
| 2 | Tầng Nghiệp vụ (`relay_route`, `relay_message`, `relay_heartbeat`) & Security/Audit | ⬜ | | |
| 3 | FastAPI Relay API (`relay_api/`), Mock System B & Relay Worker (`worker/relay_runner.py`) | ⬜ | | |
| 4 | Giao diện `/message-relay` (3 Tab · Workflow trực quan · Nút Test End-to-End Mock B) | ⬜ | | |
| 5 | Kiểm thử Playwright E2E 100% Action, Rà soát UI & Đóng gói | ⬜ | | |

## Nhật ký
- 2026-12-16: Tạo task 1014 từ yêu cầu xây dựng trung tâm trung chuyển message RESTful API bất đồng bộ (FastAPI tách cổng, SQLite ↔ Oracle, B 2 pha ACK + Callback, A Push + Pull, Workflow UI & Mock System B).
