# Tiến độ — 1016-inbound-data-api-studio-o2c

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Blueprint Installer O2C & P2P (`inbound_api_blueprints.py`), Service bổ trợ & Đăng ký Menu | ✅ | 2026-12-16 | |
| 2 | Component dùng chung (`inbound_api_builders.py`), Tabulator JS & CSS Tokens | ✅ | 2026-12-16 | |
| 3 | Trang `/inbound-apis` (3 Tab · Dry-Run Simulator · Logs & Replay) | ✅ | 2026-12-16 | |
| 4 | Kiểm thử Playwright E2E 100% Action, Cuộn 2D, Rà soát UI & Đóng gói | ✅ | 2026-12-16 | |

## Nhật ký
- 2026-12-16: Tạo task 1016 (phần 2/2: Studio UI No-Code cho Inbound Data API + bộ mẫu Order-to-Cash).
- 2026-12-16: Rà soát & đồng bộ lại spec/checklist task 1016 với động cơ Task 1015 (bổ sung `OAUTH2_CLIENT_CREDENTIALS`, cURL 2 bước, `get_inbound_log_detail` và `send_live_inbound_api_test` server-side không lộ secret).
- 2026-12-16: Chốt 2 quyết định: hỗ trợ cả 2 bộ mẫu **O2C & P2P** và giới hạn **Gửi thật qua FastAPI** chỉ cho riêng `ADMIN`.
- 2026-12-16: Hoàn tất Bước 1 (`extract_sample_field_tree`, Blueprints O2C+P2P, `list_inbound_studio_metadata`, `get_inbound_log_detail`, `send_live_inbound_api_test` chỉ `ADMIN`, menu `inbound_apis` + breadcrumb), Bước 2 (`inbound_api_builders.py`, `inbound_apis_tabulator.js`, `.ia-*` CSS tokens), Bước 3 (`app/ui/pages/inbound_apis.py`, `SCR_INBOUND_APIS` coverage 100%), và Bước 4 (`tests/e2e/test_inbound_apis_e2e.py` 5/5 PASSED trên Chromium thật).
- 2026-12-16: Đã sửa dứt điểm 15/15 phát hiện của `ponytail-review` và tái thẩm định đạt `Must fix: 0 · Should fix: 0 · Verdict: Ship.`. Toàn bộ kiểm tra cuối xanh: `mypy` (335 files, 0 lỗi), `ruff` (All checks passed), `security-check` (6/6 PASS), `memory-check` (OK), `schema-introspect --check` (up to date), `node --check` (OK), `146 passed` unit/integration + `5 passed` Playwright E2E. Project Learning Memory: `No new reusable lesson.`.
