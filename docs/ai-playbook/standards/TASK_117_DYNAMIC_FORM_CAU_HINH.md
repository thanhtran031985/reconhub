# 117-dynamic-form-cau-hinh — Mở rộng Dynamic Form (DFF) toàn bộ nhóm CẤU HÌNH

- Mã: `TASK_117_DYNAMIC_FORM_CAU_HINH`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 115, 116 - Nhánh git: feat/117-dynamic-form-cau-hinh Mở rộng kiến trúc **Descriptive Flexfield (DFF — Thông tin mở rộng)** từ Pilot `/report-lovs` sang toàn bộ 8 màn hình thuộc nhóm **CẤU HÌNH** (tổng cộng 9 entity DFF): 1. Bổ sung cột `EXT_ATTRS` (`Text`, nullable, 0 drift trên SQLite & Oracle) cho 8 bảng cấu hình (`RECON_DATA_SOURCE`, `RECON_TEMPLATE`, `RECON_BATCH_DEF`, `RECON_LOOKUP_TYPE`, 

# 117-dynamic-form-cau-hinh — Mở rộng Dynamic Form (DFF) toàn bộ nhóm CẤU HÌNH

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 115, 116
- Nhánh git: feat/117-dynamic-form-cau-hinh

## Mục tiêu
Mở rộng kiến trúc **Descriptive Flexfield (DFF — Thông tin mở rộng)** từ Pilot `/report-lovs` sang toàn bộ 8 màn hình thuộc nhóm **CẤU HÌNH** (tổng cộng 9 entity DFF):
1. Bổ sung cột `EXT_ATTRS` (`Text`, nullable, 0 drift trên SQLite & Oracle) cho 8 bảng cấu hình (`RECON_DATA_SOURCE`, `RECON_TEMPLATE`, `RECON_BATCH_DEF`, `RECON_LOOKUP_TYPE`, `RECON_LOOKUP_CODE`, `RECON_REPORT`, `RECON_MAIL_TEMPLATE`, `RECON_RPT_MODEL`) qua migration `0025_cau_hinh_ext_attrs.py` và đồng bộ Data Model Explorer.
2. Chuẩn hóa tầng DFF dùng chung (DRY, O(N) phân giải LOV không N+1, hỗ trợ khóa chính đơn và phức hợp `LOOKUP_TYPE,LOOKUP_CODE`, che mật khẩu `PASSWORD_ENC` trong context và audit): `app/dynamic_form/seeds.py`, `app/dynamic_form/dff_service.py`, `app/ui/components/dff_tab.py`, `app/ui/components/dff_modal.py`, `app/ui/assets/00_tabulator_dff_ext.js`.
3. Nâng cấp `/form-designer` tự động seed đủ 9 entity nhóm CẤU HÌNH, hỗ trợ query `?entity=<CODE>`, bật/tắt `Hiện trên bảng` (`show_in_list`) cho trường `EXT`.
4. Tích hợp DFF đồng bộ trên cả 2 mẫu giao diện:
   - **Master–Detail / Studio (Tab "Thông tin mở rộng")**: `/report-lovs` (`LOV`), `/lookups` (`LOOKUP_TYPE`), `/mail-template-studio` (`MAIL_TEMPLATE`).
   - **Bảng danh sách / Tabulator (Cột xem nhanh `show_in_list` + Modal DFF 1-click)**: `/templates` (`TEMPLATE`), `/batches` (`BATCH_DEF`), `/data-sources` (`DATA_SOURCE`), `/lookups` (`LOOKUP_CODE`), `/report-models` (`REPORT_MODEL`), `/report-studio` (`REPORT_STUDIO`).

## Phạm vi
- Migration `migrations/versions/0025_cau_hinh_ext_attrs.py` + `app/db/metadata.py` + `uv run poe schema-introspect`.
- Mở rộng `app/dynamic_form/` (`seeds.py`, `renderer.py`, `save_service.py`, `dff_service.py`, `callbacks.py`) và `app/services/shared_lov.py`.
- Tạo shared UI components `app/ui/components/dff_tab.py`, `app/ui/components/dff_modal.py`, `app/ui/assets/00_tabulator_dff_ext.js`.
- Nâng cấp `app/ui/pages/form_designer.py` và gắn DFF cho các màn nhóm CẤU HÌNH (`/templates`, `/batches`, `/data-sources`, `/lookups`, `/report-models`, `/report-studio`, `/report-lovs`, `/mail-template-studio`).

## Ngoài phạm vi
- Thay đổi luồng wizard 5 bước của `/templates/<id>/edit`, Semantic Model Studio canvas `/report-models/<id>`, hoặc Report Studio visual builder `/report-studio/<id>`.
- Thay đổi các màn hình thuộc nhóm `ĐỐI SOÁT` và `QUẢN TRỊ` (ngoài `/form-designer` và `/data-model`).

## Thiết kế
- Giữ nguyên bố cục Fluent Compact + Master–Detail / Tabulator Interactive Grid hiện hữu của từng màn hình.
- Nút **Thiết kế form** dùng style ẩn viền `.rh-hover-border-btn` trỏ tới `/form-designer?entity=<ENTITY_CODE>` (chỉ hiển thị với Admin).
- Không dùng hậu tố `-body` cho phần tử bên trong `dmc.Modal` (`CAND-UI-004`), không import chéo giữa `app/ui/pages/*` (`UI-001`), dùng pattern-matching ID cho input động (`CAND-UI-005`).

## Spec liên quan
- `PROMPT_SPEC_Dynamic_Form_Designer.md`
- `docs/tasks/115-dynamic-form-designer/task.md`, `docs/tasks/116-dynamic-form-report-lovs/task.md`
- `AGENTS.md` (Data Model Explorer, RBAC, Audit Log, UI-001)

## Các bước
### Bước 1 — Hạ tầng DFF dùng chung, Migration `0025`, Seeds 9 Entity & Form Designer
- Làm: Thêm `EXT_ATTRS` vào 8 bảng trong `app/db/metadata.py` + migration `0025_cau_hinh_ext_attrs.py` + `schema-introspect`; mở rộng `seeds.py`, `renderer.py`, `save_service.py`, `callbacks.py`, tạo `dff_service.py`, `dff_tab.py`, `dff_modal.py`, `00_tabulator_dff_ext.js`; nâng cấp `form_designer.py` (`?entity=`, `show_in_list`).
- Test viết trước: `tests/unit/test_dff_core_shared.py` + cập nhật `test_schema_inspector.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run pytest tests/unit/test_dff_core_shared.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -v`.

### Bước 2 — Tích hợp DFF cho nhóm Master–Detail / Studio & Bảng danh sách CẤU HÌNH
- Làm: Gắn Tab DFF và Modal DFF + cột `show_in_list` cho `/lookups` (`LOOKUP_TYPE` + `LOOKUP_CODE`), `/mail-template-studio` (`MAIL_TEMPLATE`), `/report-lovs` (`LOV`), `/templates` (`TEMPLATE`), `/batches` (`BATCH_DEF`), `/data-sources` (`DATA_SOURCE`), `/report-models` (`REPORT_MODEL`), `/report-studio` (`REPORT_STUDIO`).
- Test viết trước: `tests/unit/test_dff_tab_pages.py`, `tests/unit/test_dff_recon_tables.py`, `tests/unit/test_dff_report_tables.py`.
- Kiểm tra: `uv run pytest tests/unit/test_dff_tab_pages.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py tests/unit/test_page_registry_guard.py -v`.

### Bước 3 — Rà soát chất lượng, Bảo mật & Kiểm thử E2E Playwright
- Làm: Kiểm thử E2E luồng thêm trường `EXT` (`show_in_list=True`) trên `/form-designer?entity=...` → Publish → nhập/lưu DFF từ Modal & Tab → hiển thị cột xem nhanh trên bảng; chạy toàn bộ kiểm tra chất lượng.
- Test viết trước: `tests/e2e/test_cau_hinh_dff_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run pytest tests/e2e/test_cau_hinh_dff_e2e.py`.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check` xanh
- [ ] Cả 9 entity nhóm `CẤU HÌNH` hoạt động đầy đủ với Form Designer (`?entity=`, `show_in_list`, khóa trường `CORE`), RBAC server-side chặt chẽ, không rò rỉ `PASSWORD_ENC` trong context hay `RECON_AUDIT_LOG`
- [ ] Các bảng Tabulator và `dmc.Table` hiển thị đúng cột mở rộng `show_in_list` (phân giải nhãn LOV O(N), không N+1) và mở/lưu Modal DFF mượt mà

### Data Model Impact
- [ ] Migration cập nhật (`0025_cau_hinh_ext_attrs.py`).
- [ ] DB model cập nhật (`app/db/metadata.py` — 8 bảng thêm `EXT_ATTRS`).
- [ ] `uv run poe schema-introspect` đã chạy (`--check` pass).
- [ ] `docs/data-model/schema-manifest.json` và `schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).
