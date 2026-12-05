# Checklist kiểm thử — 118-codebase-audit-and-optimization

Mục đích: Theo dõi danh sách test case bảo mật/RBAC, hiệu năng truy vấn SQLite/Oracle, khử trùng lặp Python/JS, vệ sinh giao diện Dash và hồi quy toàn hệ thống cho Task 118.

---

## 1. Bảo mật, Phân quyền RBAC & Permission Registry (Bước 1)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | Kiểm tra đồng bộ Permission Registry (`tests/unit/test_perm_registry.py`) | 100% hàm dịch vụ public và trang giao diện đăng ký khớp quyền hoặc khai báo tường minh (`4/4` passed, 0 mismatch) | ✅ |
| **TC-SEC-02** | Kiểm quyền ghi server-side, `MUST_CHANGE_PW` guard & bảo vệ Flask routes (`/download/*`, `/sso-flow`, `/health`) | Chặn truy cập trái phép, khóa nguyên tử token đặt lại mật khẩu 1 lần, giới hạn `/download/*` trong `RECON_STORAGE_DIR`, chặn zip-bomb `.xlsx`, che `PASSWORD_ENC` / `_enc` / secret trong log & `RECON_AUDIT_LOG`, escape XSS trên `sso_server` & email | ✅ |
| **TC-SEC-03** | Kiểm tra `app/engine/sql_guard.py`, `sql_builder.py` và `uv run poe security-check` | Chặn comment-smuggling qua `"..."`, `q'[...]'`, nháy/comment mở, `EXCEPT`, `*URITYPE`, giữ fail-closed `AS "UNION"`/`AS "DELETE"`; `security-check` đạt `6/6 PASS` | ✅ |

---

## 2. Hiệu năng SQLite/Oracle VPN, Python 3.12 Datetime & DRY Backend (Bước 2)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-PERF-01** | Truy vấn danh sách/lịch sử/dashboard không phát sinh N+1 SQL query | Gộp bằng `IN (...)` (chia chunk `< 500` an toàn `ORA-01795`) / `GROUP BY` và `SELECT count(*)` khi phân trang (`semantic_model`, `user`, `role`, `report_param`, `report_run`, `batch_run`, `smtp_settings`, `worker_health`) | ✅ |
| **TC-PERF-02** | Cache `Engine` an toàn Windows (`NullPool` SQLite / `QueuePool` Oracle) & không gọi reflection catalog sống trên đường nóng | Khóa cache theo URL engine, ưu tiên `app.db.metadata.metadata`, `schema-introspect --check` đạt `drift = 0`, backup/restore SQLite không gặp `WinError 32` | ✅ |
| **TC-PERF-03** | Tương thích datetime adapter trên Python 3.12 + SQLAlchemy/SQLite & gom helper trùng lặp | Triệt tiêu 100% (~25,000+) `DeprecationWarning` datetime của `sqlite3` + 21 cảnh báo `alembic.ini`; hợp nhất `time.py`, `db/helpers.py`, `worker/heartbeat.py` và `export_styles.py` (`-817` dòng riêng export builder) | ✅ |

---

## 3. Khử trùng lặp Tabulator JS / Dash UI, AST Hygiene & AI Memory (Bước 3)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Hợp nhất mã dùng chung của các bảng Tabulator/AG Grid vào `00_tabulator_shared.js`, `saved_view_toolbar.py`, `list_export_email.py`, `formatters.py` | Giảm ròng `-1,820` dòng JS (`-2,872` dòng trên `app/ui/`), bảo toàn 100% cột `Mở rộng` độc lập và `Cột mở rộng (k/N)` (`UI-006`), an toàn `.redraw(true)` trên Playwright E2E, `test_dark_mode73.py` đạt `16/16` | ✅ |
| **TC-UI-02** | AST Hygiene Guards (`tests/unit/test_ui_hygiene_guards.py` & `test_page_registry_guard.py`) | 0 cross-page import (`UI-001`), 0 hậu tố `-body` trong `dmc.Modal` (`CAND-UI-004`), 0 static callback `Input` thiếu trong layout khởi tạo (`CAND-UI-005`), escape HTML tiêu đề cột `viewer_tabulator.js` (`6/6` guards passed) | ✅ |
| **TC-MEM-01** | Bảo trì kho tri thức `docs/ai-memory/` (`memory-reindex`, `memory-check`, `verify_evidence.py --strict`, `detect_duplicates.py`) | `Existing lesson updated: UI-001, UI-006.` + cập nhật `CAND-UI-004`, `CAND-UI-005`; chỉ mục đồng bộ 100%, `0` cảnh báo validator, `0` trùng lặp | ✅ |

---

## 4. Kiểm thử hồi quy toàn kho mã & Cổng `ponytail-review` (Bước 4)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` | `0` lỗi `mypy` (`231` file nguồn + `3` file test mới) và `0` lỗi `ruff` | ✅ |
| **TC-REG-02** | `uv run poe test-engine` | **`2,690 passed, 2 skipped, 0 failed`** (`6` bài Oracle deselected khi VPN tắt), `0` `DeprecationWarning` từ mã nguồn dự án | ✅ |
| **TC-REV-01** | Audit `ponytail-review` trên toàn bộ diff nhánh `feat/118-codebase-audit-and-optimization` | `Must fix = 0`, `Should fix = 0`, **`Verdict: Ship.`** (giảm ròng **`-2,582` dòng mã sản xuất**, bổ sung `+1,720` dòng regression test) | ✅ |
