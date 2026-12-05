# Kế hoạch — 118-codebase-audit-and-optimization

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006: Tách cột Mở rộng độc lập, bật/tắt cột DFF lúc chạy và dựng đủ 100% trường EXT trong Modal
Pre-implementation checks:
- Đặt mọi helper UI dùng chung tại app/ui/components/ (tuyệt đối không import giữa các module trong app/ui/pages/* theo UI-001).
- Khi rút gọn và chia sẻ mã giữa các file *_tabulator.js, giữ nguyên cột Mở rộng độc lập (buildDffOpenColumnDef), bộ chọn Cột mở rộng (mountExtColumnPicker) và đầy đủ các phương thức/tên khóa đang được kiểm tra trong test_report_centers_tabulator.py và test_dff_* (theo UI-006).
- Không dùng hậu tố -body cho ID phần tử con bên trong dmc.Modal (CAND-UI-004) và đảm bảo mọi static Input của callback có mặt trong cây layout khởi tạo hoặc chuyển sang pattern-matching ALL (CAND-UI-005).
- Không thay đổi schema DB (giữ nguyên uv run poe schema-introspect --check với drift = 0).
Planned regression guards:
- tests/unit/test_perm_registry.py (đồng bộ 100% đăng ký quyền dịch vụ & trang)
- tests/unit/test_page_registry_guard.py (chặn import chéo page UI-001 & trùng path)
- tests/unit/test_ui_hygiene_guards.py (AST guard cho CAND-UI-004, CAND-UI-005 và vệ sinh giao diện)
- tests/unit/test_dff_core_shared.py, tests/unit/test_dff_recon_tables.py, tests/unit/test_dff_report_tables.py, tests/unit/test_dff_tab_pages.py (bảo toàn hợp đồng UI-006)
Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: Hợp nhất helper định dạng thời gian/PK/audit ở app/core/ & app/services/ và rút các hàm Saved Views / filter / menu nổi trùng lặp của 4 file *_tabulator.js về app/ui/assets/00_tabulator_shared.js (hoặc 00_tabulator_dff_ext.js) thay vì sao chép trên từng màn hình.
- Scale & tải thực tế: Loại bỏ N+1 SQL query trong các hàm danh sách/lịch sử/dashboard bằng truy vấn lô IN (...) / GROUP BY; ưu tiên app.db.metadata.metadata thay cho inspect(conn) / autoload_with=conn trên đường nóng qua VPN Oracle; giữ giao dịch ghi + audit nguyên tử và cấu hình SQLite pragma/datetime chuẩn Python 3.12.
- Security & RBAC: Kiểm quyền server-side (@requires_menu, page_gate, role write checks) chống giả mạo State từ client, đóng open-redirect / path-traversal trên Flask routes, che tuyệt đối PASSWORD_ENC / SMTP password / SSO secret / reset token khỏi log & RECON_AUDIT_LOG, và escape HTML chống XSS trên mọi formatter JS.
```

## Bước 1 — Gia cố Bảo mật, Phân quyền RBAC & Permission Registry
- **File tạo/sửa:**
  - `app/services/perm.py`, các dịch vụ trong `app/services/*.py` và `app/dynamic_form/*.py` cần đồng bộ `@requires_menu` / kiểm quyền ghi server-side.
  - `app/routes/*.py`, `app/core/{auth,audit,crypto}.py`, `app/engine/sql_guard.py`, `app/ui/pages/*.py` (`MENU_CODE` / `page_gate`).
  - `tests/unit/test_perm_registry.py` và các bài unit test bảo mật/RBAC liên quan.
- **Test viết trước:** Cập nhật/viết bài kiểm thử đỏ cho từng điểm lệch Permission Registry, open-redirect/download auth, redaction và SQL guard trước khi sửa mã.
- **Kiểm tra:** `uv run pytest tests/unit/test_perm_registry.py -v` và `uv run poe security-check`.
- **Rủi ro & kiểm soát:** Không phá vỡ các hàm nội bộ được worker/CLI hoặc trang công khai (`/login`, `/forgot-password`, `/reset-password`) gọi hợp lệ.

## Bước 2 — Tối ưu Hiệu năng SQLite/Oracle VPN, Python 3.12 Datetime & DRY Backend
- **File tạo/sửa:**
  - `app/db/engine.py`, `app/db/dialect.py`, `app/core/time.py` (xử lý tận gốc `DeprecationWarning` datetime adapter trên Python 3.12 + SQLite và rà soát pragma/pool).
  - Các module `app/repo/*.py`, `app/services/*.py`, `app/engine/*.py`, `worker/*.py` có truy vấn N+1, reflection lặp hoặc helper trùng lặp (`_fmt_dt`, `_pk_from_insert`, helper chuẩn hóa).
  - Các bài test trong `tests/unit/` và `tests/integration/` kiểm chứng hiệu năng truy vấn lô và tương thích datetime.
- **Test viết trước:** Viết test bắt `DeprecationWarning` datetime trên SQLite và kiểm chứng kết quả trả về không đổi khi gộp truy vấn `IN (...)` / `GROUP BY`.
- **Kiểm tra:** `uv run poe typecheck`, `uv run poe schema-introspect --check`, và `uv run pytest` trên các module dịch vụ/repo vừa tối ưu.
- **Rủi ro & kiểm soát:** Khi dùng `IN (...)`, chia chunk an toàn (< 1000 phần tử cho giới hạn `ORA-01795` của Oracle) và giữ nguyên chữ ký/kiểu trả về cho mọi caller.

## Bước 3 — Khử trùng lặp Tabulator JS / Dash UI, AST Hygiene Guards & Bảo trì AI Memory
- **File tạo/sửa:**
  - `app/ui/assets/00_tabulator_shared.js` (hoặc mở rộng `00_tabulator_dff_ext.js`) và rút gọn `templates_tabulator.js`, `batches_tabulator.js`, `report_models_tabulator.js`, `report_studio_tabulator.js`.
  - Các file trong `app/ui/components/*.py` và `app/ui/pages/*.py` cần làm sạch vi phạm `CAND-UI-004` / `CAND-UI-005` / XSS hoặc gom helper giao diện.
  - `tests/unit/test_ui_hygiene_guards.py` và cập nhật bằng chứng/chỉ mục trong `docs/ai-memory/`.
- **Test viết trước:** Tạo `tests/unit/test_ui_hygiene_guards.py` quét AST toàn bộ `app/ui/` và chạy kiểm chứng với bộ test Tabulator & DFF.
- **Kiểm tra:** `uv run pytest tests/unit/test_ui_hygiene_guards.py tests/unit/test_page_registry_guard.py tests/unit/test_report_centers_tabulator.py tests/unit/test_dff_core_shared.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py -v`, `uv run poe memory-reindex`, `uv run poe memory-check`.
- **Rủi ro & kiểm soát:** Đảm bảo thứ tự nạp `assets/00_*.js` trước các file `*_tabulator.js` và bảo toàn mọi chuỗi kiểm tra trong các unit test giao diện hiện hữu.

## Bước 4 — Kiểm thử hồi quy toàn kho mã, Kiểm soát Cảnh báo & Đóng cổng `ponytail-review`
- **File tạo/sửa:** Cập nhật `docs/tasks/118-codebase-audit-and-optimization/{progress,decisions,checklist}.md`, `docs/tasks/README.md`, `docs/tasks/dashboard.html` sau khi hoàn tất rà soát.
- **Kiểm tra:** `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run poe test-engine`.
- **Tiêu chí đóng cổng:** `ponytail-review` trên toàn bộ diff của nhánh đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).
