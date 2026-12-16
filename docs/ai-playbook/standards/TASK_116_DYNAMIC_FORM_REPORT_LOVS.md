# 116-dynamic-form-report-lovs — Gắn Dynamic Form (Pilot) vào màn hình Thư viện LOV (`/report-lovs`)

- Mã: `TASK_116_DYNAMIC_FORM_REPORT_LOVS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-04 - Giai đoạn: GĐ3 - Phụ thuộc: 111, 115 - Nhánh git: feat/116-dynamic-form-report-lovs Chuyển đổi Pilot màn hình **Thư viện LOV (`/report-lovs`)** sang tích hợp **Dynamic Form** của entity `LOV`: 1. Bổ sung cột `EXT_ATTRS` (`Text`, mặc định `'{}'`) vào bảng `RECON_RPT_SHARED_LOV` (Alembic migration `0024_shared_lov_ext_attrs.py` tương thích SQLite batch mode & Oracle) và cập nhật Data Model Explorer (`schema-manifest.json`, 

# 116-dynamic-form-report-lovs — Gắn Dynamic Form (Pilot) vào màn hình Thư viện LOV (`/report-lovs`)

- Ngày tạo: 2026-12-04
- Giai đoạn: GĐ3
- Phụ thuộc: 111, 115
- Nhánh git: feat/116-dynamic-form-report-lovs

## Mục tiêu
Chuyển đổi Pilot màn hình **Thư viện LOV (`/report-lovs`)** sang tích hợp **Dynamic Form** của entity `LOV`:
1. Bổ sung cột `EXT_ATTRS` (`Text`, mặc định `'{}'`) vào bảng `RECON_RPT_SHARED_LOV` (Alembic migration `0024_shared_lov_ext_attrs.py` tương thích SQLite batch mode & Oracle) và cập nhật Data Model Explorer (`schema-manifest.json`, `schema-history.json`).
2. Mở rộng `app/dynamic_form/lov_helper.py` & `app/dynamic_form/seeds.py` để hỗ trợ nguồn tùy chọn hệ thống dùng chung (`__SYS_LOV_TYPES__`, `__SYS_DATA_SOURCES__`, `__SYS_LOOKUP_TYPES__`) và bộ seed đầy đủ cho entity `LOV` (gồm các trường `CORE` chuẩn của `RECON_RPT_SHARED_LOV` kèm `visible_when` theo `LOV_TYPE = STATIC / SQL / LOOKUP`).
3. Khi entity `LOV` đã được **Publish** trên `/form-designer`, tab **"Cấu hình LOV"** của `/report-lovs` tự động render bằng `build_form("LOV", ...)` kèm `extra_slots` (**Kiểm tra SQL & Xem trước dữ liệu**) và lưu qua pipeline kết hợp `GenericSaveService` + kiểm chứng nghiệp vụ Shared LOV (`sql_guard` SELECT-only, parse `STATIC`, kiểm `LOOKUP_TYPE`, xóa cache SQL LOV, lưu `CORE + EXT_ATTRS` và `RECON_AUDIT_LOG`).
4. Khi entity `LOV` chưa Publish (hoặc Admin chuyển về `Draft`), `/report-lovs` fallback mượt về form mặc định hiện hữu để không làm gián đoạn vận hành và bảo toàn tương thích ngược với các luồng hiện có.

## Phạm vi
- Migration `migrations/versions/0024_shared_lov_ext_attrs.py` + cập nhật `recon_rpt_shared_lov` trong `app/db/metadata.py` + `uv run poe schema-introspect`.
- Tách seed chuẩn của `LOV` sang `app/dynamic_form/seeds.py` (tuân thủ `UI-001`, không import chéo giữa `app/ui/pages/`), bổ sung nguồn LOV hệ thống trong `app/dynamic_form/lov_helper.py` và `app/dynamic_form/validation.py`.
- Bổ sung hỗ trợ đọc/lưu `ext_attrs` và hook/service lưu Dynamic Form cho Shared LOV trong `app/services/shared_lov.py`.
- Cập nhật `app/ui/pages/report_lovs.py`: hiển thị Dynamic Form (`build_form` + `extra_slots` Kiểm tra SQL + badge phiên bản `Dynamic Form vN` + link mở `/form-designer` cho Admin) khi `LOV` đã Publish, giữ nguyên các static ID ở vùng ẩn khi cần để không vi phạm `CAND-UI-005`, đồng bộ `df-saved-signal` và nút Lưu trên header với danh sách Master bên trái.

## Ngoài phạm vi
- Chuyển đổi `/data-sources`, `/users`, `/lookups` sang Dynamic Form (sẽ thực hiện ở các task tiếp theo sau Pilot `/report-lovs`).
- Thay đổi cấu trúc lưu trữ `RECON_RPT_PARAM_LOV` hoặc runtime lọc báo cáo trong Report Studio / Report Viewer.

## Thiết kế
- Giữ nguyên bố cục Master–Detail 2 cột Fluent Compact của `/report-lovs` (Task 111).
- Chỉ dùng design tokens từ `app/ui/theme.py` và CSS class trong `app/ui/assets/custom.css`.

## Spec liên quan
- `PROMPT_SPEC_Dynamic_Form_Designer.md` (Pilot chuyển màn Thư viện LOV sang Dynamic Form).
- `docs/tasks/111-shared-lov-and-studio-params/task.md` và `docs/tasks/115-dynamic-form-designer/task.md`.
- `AGENTS.md` (quy tắc Data Model Explorer, SQLAlchemy Core SQLite/Oracle, `UI-001`).

## Các bước
### Bước 1 — Migration `EXT_ATTRS` cho `RECON_RPT_SHARED_LOV` & Data Model Explorer
- Làm: Thêm cột `Column("EXT_ATTRS", Text, nullable=True, default="{}")` vào `recon_rpt_shared_lov` trong `app/db/metadata.py`; tạo `migrations/versions/0024_shared_lov_ext_attrs.py` (batch mode SQLite & Oracle, idempotent); chạy `uv run poe db-migrate` và `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_shared_lov_dynamic_form.py` (kiểm tra cột `EXT_ATTRS` trong metadata & migration idempotent) + chạy `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py` + `uv run poe schema-introspect --check`.

### Bước 2 — System LOV Providers, Seed `LOV` đầy đủ & Lưu Hybrid `CORE + EXT_ATTRS` cho Shared LOV
- Làm: Mở rộng `app/dynamic_form/lov_helper.py` & `validation.py` hỗ trợ `__SYS_LOV_TYPES__`, `__SYS_DATA_SOURCES__`, `__SYS_LOOKUP_TYPES__`; tạo `app/dynamic_form/seeds.py` định nghĩa seed chuẩn cho entity `LOV` (đủ trường `CORE` + `visible_when` theo `LOV_TYPE`) dùng chung cho `form_designer.py`; cập nhật `app/services/shared_lov.py` đọc/ghi `ext_attrs` (JSON merge an toàn giữ key cũ/ẩn) kết hợp kiểm chứng `validate_shared_lov_definition` (`sql_guard`, `STATIC` `value|label`, `LOOKUP_TYPE`, xóa cache SQL LOV, `RECON_AUDIT_LOG`).
- Test viết trước: bổ sung unit/integration test trong `tests/unit/test_shared_lov_dynamic_form.py` (publish `LOV` + thêm field mở rộng `EXT` như `OWNER_DEPT`, tạo/sửa LOV loại `STATIC`/`SQL`/`LOOKUP`, kiểm tra `sql_guard` chặn DML, kiểm tra field ẩn không bị ghi đè, giữ nguyên `EXT_ATTRS` khi sửa).
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_shared_lov.py`.

### Bước 3 — Gắn Dynamic Form + `extra_slots` (Kiểm tra SQL) vào `/report-lovs` & E2E
- Làm: Cập nhật `app/ui/pages/report_lovs.py` để khi `LOV` có phiên bản `PUBLISHED` thì render Tab "Cấu hình LOV" bằng `build_form("LOV", ...)` + `extra_slots` cho cụm **Kiểm tra SQL & Xem trước**, lắng nghe `df-saved-signal` (và đồng bộ nút Lưu header), hiển thị badge `Dynamic Form vN`, và fallback sạch về form mặc định khi `LOV` chưa Publish; đảm bảo không phát sinh static Input ID thiếu trong DOM (`CAND-UI-005`) và không import chéo page (`UI-001`).
- Test viết trước: cập nhật/bổ sung test UI & Playwright E2E (`tests/unit/test_shared_lov_dynamic_form.py`, `tests/unit/test_report_lovs_ui.py`, `tests/e2e/test_form_designer.py` / `tests/e2e/test_shared_lov_e2e.py`): thêm field mở rộng `EXT` cho `LOV` ở `/form-designer` → Publish → mở `/report-lovs` thấy field mới + rule ẩn/hiện `SQL`/`STATIC`/`LOOKUP` + Kiểm tra SQL + Lưu & đọc lại đúng cả `CORE` và `EXT_ATTRS`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_report_lovs_ui.py tests/unit/test_page_registry_guard.py tests/e2e/test_shared_lov_e2e.py`.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check` xanh (6/6)
- [ ] Khi Publish entity `LOV` (kèm field `EXT` tự thêm trong `/form-designer`), màn `/report-lovs` tự hiển thị Dynamic Form có hiệu lực `visible_when`, chạy được **Kiểm tra SQL & Xem trước**, lưu & đọc lại đúng cả cột `CORE` lẫn `EXT_ATTRS`
- [ ] Khi `LOV` chưa Publish hoặc chuyển về `Draft`, `/report-lovs` fallback về form mặc định và toàn bộ test hiện hữu (`test_report_lovs_ui.py`, `test_shared_lov_e2e.py`) pass 100%

### Data Model Impact
- [ ] Migration cập nhật (`0024_shared_lov_ext_attrs.py`).
- [ ] DB model cập nhật (`app/db/metadata.py` — `RECON_RPT_SHARED_LOV.EXT_ATTRS`).
- [ ] `uv run poe schema-introspect` đã chạy (`--check` pass).
- [ ] `docs/data-model/schema-manifest.json` và `schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).
