# Kế hoạch — 117-dynamic-form-cau-hinh

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages
Pre-implementation checks:
- Đặt toàn bộ logic DFF dùng chung tại app/dynamic_form/dff_service.py và UI component tại app/ui/components/dff_tab.py, app/ui/components/dff_modal.py (tuyệt đối không import giữa app/ui/pages/*).
- Không đặt hậu tố -body cho bất kỳ container ID nào bên trong dmc.Modal (tham chiếu CAND-UI-004).
- Dùng pattern-matching ID (ALL/MATCH) cho mọi input/checkbox sinh động trong Form Designer và DFF Modal/Tab (tham chiếu CAND-UI-005), đồng thời tách sạch callback đăng ký theo form_key cụ thể tránh trộn MATCH với static ID (tham chiếu CAND-UI-002).
- Dùng op.add_column trong upgrade() của migration 0025 để tương thích cả SQLite (tránh recreate bảng có FK vòng RECON_MAIL_TEMPLATE, RECON_RPT_MODEL) và Oracle; chạy uv run poe schema-introspect đảm bảo drift = 0.
- Che/loại bỏ PASSWORD_ENC và các cột bí mật khỏi context_values cũng như write_audit_log.
Planned regression guards:
- tests/unit/test_page_registry_guard.py (chặn import chéo page UI-001)
- tests/unit/test_schema_inspector.py, tests/unit/test_schema_drift.py, tests/unit/test_page_data_model.py (Data Model Explorer drift = 0)
- tests/unit/test_dff_core_shared.py, tests/unit/test_dff_tab_pages.py, tests/unit/test_dff_recon_tables.py, tests/unit/test_dff_report_tables.py, tests/e2e/test_cau_hinh_dff_e2e.py
```

## Bước 1 — Hạ tầng DFF dùng chung, Migration `0025`, Seeds 9 Entity & Form Designer
- **File tạo/sửa:**
  - `app/db/metadata.py`, `migrations/versions/0025_cau_hinh_ext_attrs.py`, `docs/data-model/schema-manifest.json`, `docs/data-model/schema-history.json`.
  - `app/dynamic_form/seeds.py` (9 entity data-driven), `app/dynamic_form/renderer.py` (`DFF_CORE_FIELD_CODES`, `ext_only`), `app/dynamic_form/save_service.py` (`build_pk_where` hỗ trợ PK đơn & composite `TYPE::CODE`, sanitize `old_data`), `app/dynamic_form/dff_service.py` (parse/enrich O(N), validate/coerce, load modal, `save_record_ext_only`), `app/dynamic_form/callbacks.py`, `app/services/shared_lov.py`.
  - `app/ui/components/dff_tab.py`, `app/ui/components/dff_modal.py`, `app/ui/assets/00_tabulator_dff_ext.js`, `app/ui/pages/form_designer.py`.
- **Kiểm tra:** `uv run pytest tests/unit/test_dff_core_shared.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py -v`.

## Bước 2 — Tích hợp DFF cho 8 màn hình nhóm CẤU HÌNH
- **File tạo/sửa:**
  - Nhóm Tab: `app/services/lookup.py`, `app/ui/pages/lookups.py` (`LOOKUP_TYPE` tab + `LOOKUP_CODE` modal/bảng), `app/services/mail_template_studio.py`, `app/ui/pages/mail_template_studio.py`, `app/ui/pages/report_lovs.py`.
  - Nhóm Bảng/Tabulator: `app/repo/template_repo.py`, `app/services/template.py`, `app/ui/pages/templates.py`, `app/ui/assets/templates_tabulator.js`, `app/services/batch_def.py`, `app/ui/pages/batch_defs.py`, `app/ui/assets/batches_tabulator.js`, `app/services/data_source.py`, `app/ui/pages/data_sources.py`, `app/services/semantic_model.py`, `app/ui/pages/report_models.py`, `app/ui/assets/report_models_tabulator.js`, `app/services/report_studio.py`, `app/ui/pages/report_studio_center.py`, `app/ui/assets/report_studio_tabulator.js`.
- **Kiểm tra:** `uv run pytest tests/unit/test_dff_tab_pages.py tests/unit/test_dff_recon_tables.py tests/unit/test_dff_report_tables.py tests/unit/test_page_registry_guard.py -v`.

## Bước 3 — Rà soát chất lượng & E2E Playwright
- **File tạo/sửa:** `tests/e2e/test_cau_hinh_dff_e2e.py`.
- **Kiểm tra:** `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run pytest tests/e2e/test_cau_hinh_dff_e2e.py -v`.
