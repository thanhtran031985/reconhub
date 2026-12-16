# 118-codebase-audit-and-optimization — Rà soát toàn diện & Tối ưu mã nguồn ReconHub (Bảo mật, Hiệu năng SQLite/Oracle, DRY Python/JS, UI & Test Hygiene)

- Mã: `TASK_118_CODEBASE_AUDIT_AND_OPTIMIZATION`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 112, 115, 116, 117 - Nhánh git: feat/118-codebase-audit-and-optimization Thực hiện rà soát chất lượng toàn diện (`ponytail-review`) và tối ưu hóa mã nguồn ReconHub sau chuỗi mở rộng lớn (Reporting Studio, SSO, Dynamic Form Designer & DFF nhóm CẤU HÌNH, AI Learning Memory):

# 118-codebase-audit-and-optimization — Rà soát toàn diện & Tối ưu mã nguồn ReconHub (Bảo mật, Hiệu năng SQLite/Oracle, DRY Python/JS, UI & Test Hygiene)

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 112, 115, 116, 117
- Nhánh git: feat/118-codebase-audit-and-optimization

## Mục tiêu
Thực hiện rà soát chất lượng toàn diện (`ponytail-review`) và tối ưu hóa mã nguồn ReconHub sau chuỗi mở rộng lớn (Reporting Studio, SSO, Dynamic Form Designer & DFF nhóm CẤU HÌNH, AI Learning Memory):
1. **Bảo mật, Phân quyền RBAC & Permission Registry (`Security` & `Risk`)**: Đồng bộ 100% Permission Registry (`app/services/perm.py` ↔ `tests/unit/test_perm_registry.py`), gia cố kiểm quyền server-side (`@requires_menu`, `MENU_CODE`, `page_gate`, write guards), đóng các kẽ hở trên Flask routes (`/download/*`, `/login?next=...`), che bí mật tuyệt đối trong log/audit/store và gia cố `sql_guard.py`.
2. **Hiệu năng SQLite / Oracle VPN & Khử trùng lặp Backend Python (`Scale`, `Speed` & `Lean`)**: Loại bỏ truy vấn N+1 trong các hàm liệt kê/lịch sử/dashboard (chuyển sang truy vấn lô `IN (...)` / `GROUP BY`), loại bỏ reflection catalog sống (`inspect(conn)` / `autoload_with=conn`) lặp lại trên đường nóng qua VPN Oracle, xử lý tận gốc `DeprecationWarning` datetime adapter trên Python 3.12, và gom các helper trùng lặp ở tầng `app/core/` & `app/services/`.
3. **Khử trùng lặp Tabulator JS / Dash UI, AST Hygiene Guards & Bảo trì AI Memory (`Lean` & `/bai-hoc`)**: Hợp nhất logic dùng chung của các bảng Tabulator (`Saved Views`, bộ lọc tiêu đề, thông báo, menu nổi, escape XSS) về module JS chia sẻ mà vẫn bảo toàn 100% hợp đồng `UI-006` và các bài test hiện hữu; bổ sung AST regression guards cho `CAND-UI-004` / `CAND-UI-005` (`tests/unit/test_ui_hygiene_guards.py`) và cập nhật bằng chứng trong `docs/ai-memory/`.
4. **Kiểm thử toàn diện & Đóng cổng `ponytail-review`**: Xác nhận toàn bộ `typecheck`, `lint`, `security-check`, `schema-introspect --check`, `memory-check`, `test-engine` xanh sạch, giảm triệt để cảnh báo thừa và đạt `Verdict: Ship.` (`Must fix = 0`, `Should fix = 0`).

## Phạm vi
- Phân quyền, bảo mật routes, audit redaction và `sql_guard` trong `app/services/`, `app/dynamic_form/`, `app/routes/`, `app/core/`, `app/engine/sql_guard.py`, `app/ui/pages/`.
- Tối ưu truy vấn SQL theo lô, reflection metadata, cấu hình engine/datetime Python 3.12 và gom helper dùng chung trong `app/db/`, `app/repo/`, `app/services/`, `app/engine/`, `worker/`.
- Khử trùng lặp JS Tabulator (`app/ui/assets/*.js`), kiểm tra vệ sinh giao diện Dash (`app/ui/components/`, `app/ui/pages/`), bổ sung AST guards trong `tests/unit/` và cập nhật `docs/ai-memory/`.

## Ngoài phạm vi
- Thay đổi nghiệp vụ cốt lõi của engine đối soát, thêm bảng/cột DB mới (giữ `schema-introspect --check` = 0 drift), hoặc thêm tính năng giao diện mới ngoài phạm vi làm sạch và tối ưu.
- Tự ý tạo/xóa đối tượng trên Oracle server.

## Thiết kế
- Giữ nguyên 100% giao diện người dùng Fluent Compact + Master–Detail, cột `Mở rộng` độc lập và bộ chọn `Cột mở rộng (k/N)` (`UI-006`).
- Tuyệt đối không import chéo giữa các file trong `app/ui/pages/*` (`UI-001`); mọi UI helper dùng chung đặt tại `app/ui/components/`.

## Spec liên quan
- `AGENTS.md`, `.agents/rules/security.md`, `.agents/skills/ponytail-review/SKILL.md`, `.agents/skills/bai-hoc/SKILL.md`
- `docs/ai-memory/README.md` (`UI-001`, `UI-006`, `CAND-UI-004`, `CAND-UI-005`)

## Các bước
### Bước 1 — Gia cố Bảo mật, Phân quyền RBAC & Permission Registry
- Làm: Rà soát và cập nhật đồng bộ `app/services/perm.py`, `@requires_menu` / kiểm quyền ghi server-side trên `app/services/*`, `app/dynamic_form/*`, `app/ui/pages/*`; gia cố xác thực/ủy quyền/redirect trong `app/routes/*`, che bí mật trong audit/log và kiểm tra `app/engine/sql_guard.py`.
- Test viết trước: Cập nhật/bổ sung test trong `tests/unit/test_perm_registry.py` và unit test bảo mật routes/RBAC/sql_guard.
- Kiểm tra: `uv run pytest tests/unit/test_perm_registry.py -v` và `uv run poe security-check`.

### Bước 2 — Tối ưu Hiệu năng SQLite/Oracle VPN, Python 3.12 Datetime & DRY Backend
- Làm: Thay các vòng lặp truy vấn N+1 bằng truy vấn gộp `IN (...)` / `GROUP BY`, thay reflection sống trên hot path bằng `app.db.metadata.metadata`, xử lý tận gốc `DeprecationWarning` datetime Python 3.12 và hợp nhất các helper trùng lặp trong `app/core/` & `app/services/`.
- Test viết trước: Unit/integration test kiểm chứng kết quả truy vấn gộp, xử lý datetime Python 3.12 không phát sinh `DeprecationWarning`, và bảo toàn hợp đồng hàm helper.
- Kiểm tra: `uv run poe typecheck`, `uv run poe schema-introspect --check`, và các bộ unit/integration test dịch vụ liên quan.

### Bước 3 — Khử trùng lặp Tabulator JS / Dash UI, AST Hygiene Guards & Bảo trì AI Memory
- Làm: Tách phần dùng chung của `templates_tabulator.js`, `batches_tabulator.js`, `report_models_tabulator.js`, `report_studio_tabulator.js` sang helper JS dùng chung (`00_tabulator_shared.js` / `00_tabulator_dff_ext.js`); xử lý các vi phạm vệ sinh UI phát hiện được; tạo `tests/unit/test_ui_hygiene_guards.py` và cập nhật kho `docs/ai-memory/`.
- Test viết trước: `tests/unit/test_ui_hygiene_guards.py` + chạy kiểm chứng với `test_report_centers_tabulator.py`, `test_dff_*`, `test_page_registry_guard.py`.
- Kiểm tra: `uv run pytest tests/unit/test_ui_hygiene_guards.py tests/unit/test_page_registry_guard.py tests/unit/test_report_centers_tabulator.py tests/unit/test_dff_core_shared.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py -v` và `uv run poe memory-check`.

### Bước 4 — Kiểm thử hồi quy toàn kho mã, Kiểm soát Cảnh báo & Đóng cổng `ponytail-review`
- Làm: Chạy toàn bộ cổng kiểm tra chất lượng và bộ test tích hợp trên toàn kho mã, xử lý dứt điểm mọi hồi quy hoặc cảnh báo sót lại, thực hiện `ponytail-review` tổng thể trên toàn diff.
- Test viết trước: Đối chiếu toàn bộ checklist hồi quy và ngưỡng cảnh báo so với baseline đầu task.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run poe test-engine`.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check` xanh 100%
- [ ] `uv run poe test-engine` xanh toàn bộ, không còn lỗi lệch Permission Registry và triệt tiêu cảnh báo `DeprecationWarning` datetime adapter Python 3.12
- [ ] Loại bỏ các điểm nghẽn N+1 query / live reflection trên đường nóng và giảm trùng lặp mã Python/JS rõ rệt mà không đổi hành vi nghiệp vụ hay giao diện (`UI-001`, `UI-006`)
- [ ] Audit `ponytail-review` trên toàn bộ diff đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`)
