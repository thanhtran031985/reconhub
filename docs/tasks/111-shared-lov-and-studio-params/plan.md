# Implementation Plan — 111-shared-lov-and-studio-params

## Bước 1 — Schema DB `RECON_RPT_SHARED_LOV`, Migration `0020`, `schema-introspect` & Menu `report_lov`
- File tạo/sửa:
  - `app/db/metadata.py`:
    - Thêm bảng `RECON_RPT_SHARED_LOV` (`ID`, `CODE` unique `String(60)`, `NAME` `String(200)`, `DESCRIPTION`, `LOV_TYPE` `IN ('STATIC', 'SQL', 'LOOKUP')`, `DATA_SOURCE_ID` FK nullable `RECON_DATA_SOURCE.ID`, `SQL_TEXT`, `LOOKUP_TYPE`, `STATIC_JSON`, `CACHE_SECONDS` `0..3600`, `MAX_ROWS` `> 0`, `IS_ACTIVE` `'Y'/'N'`, `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`).
    - Mở rộng `RECON_RPT_PARAM_LOV`: thêm `SHARED_LOV_ID` (nullable FK tới `RECON_RPT_SHARED_LOV.ID`) và nới check `LOV_TYPE IN ('NONE', 'STATIC', 'SQL', 'LOOKUP', 'SHARED')`.
  - `migrations/versions/0020_shared_lov.py`: upgrade/downgrade hỗ trợ cả SQLite (`batch_alter_table(..., recreate="always")` cho check constraint mới) và Oracle; seed menu `report_lov` + cấp mặc định cho `TEMPLATE_OWNER` (idempotent).
  - `app/services/schema_inspector.py` & `app/services/metadata_migration.py` (thêm `RECON_RPT_SHARED_LOV` trước `RECON_RPT_PARAM_LOV` trong `RECON_TABLES_ORDER` và `CONFIG_ONLY_TABLES`).
  - `app/ui/menus.py`: thêm `MenuDef("report_lov", "Thư viện LOV", "CAU_HINH", "/report-lovs", 48, "lucide:list-filter")` + thêm `"report_lov"` vào `ROLE_MENUS_SEED["TEMPLATE_OWNER"]`.
  - Regenerate `docs/data-model/schema-manifest.json` & `docs/data-model/schema-history.json`.
- Test viết trước: `tests/unit/test_shared_lov.py` (metadata, migration `0020` upgrade/downgrade, check constraints, seed menu `report_lov`), cập nhật số đếm menu/schema trong `test_perm_migration.py`, `test_perm_effective.py`, `test_schema_inspector.py`, `test_page_data_model.py`.
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/integration/test_perm_migration.py tests/unit/test_perm_effective.py -v` và `uv run poe schema-introspect --check`.

## Bước 2 — Service Shared LOV & Nâng cấp `report_param.py` / `report_studio.py`
- File tạo/sửa:
  - `app/services/shared_lov.py` (mới): CRUD `RECON_RPT_SHARED_LOV`, audit log, RBAC `ADMIN`/`TEMPLATE_OWNER`, `test_shared_lov_sql`, `list_shared_lov_usages` (chặn xóa khi còn tham số tham chiếu).
  - `app/services/data_source.py`: mở rộng `@requires_menu` trên `options_data_sources` thêm `"report_studio"`, `"report_lov"`, `"report_admin"`.
  - `app/services/report_param.py`: `LovPayload.shared_lov_id`, `_LOV_TYPES` thêm `"SHARED"`, `_validate_lov`, `_resolve_lov_options` & `_preview_default`/`resolve_lov` hỗ trợ `SHARED` (cache key kèm `UPDATED_AT`/`ROW_VERSION`).
  - `app/services/report_studio.py`: `_param_payload_from_store` giữ đủ thuộc tính & `lov.shared_lov_id`, kiểm chứng `build_param_filters` với `MULTI_SELECT` (`IN`) và `FIRST_LOV`.
- Test viết trước: mở rộng `tests/unit/test_shared_lov.py`.
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov.py tests/unit/test_report_studio_persistence.py -v`.

## Bước 3 — Màn hình Thư viện Shared LOV (`/report-lovs`)
- File tạo/sửa:
  - `app/ui/pages/report_lovs.py` (mới): Master–Detail Fluent Compact, 4 trạng thái, tìm kiếm/lọc, CRUD `STATIC`/`SQL`/`LOOKUP`, Test SQL preview tối đa 50 dòng, tab Nơi đang sử dụng.
  - `app/ui/layout/shell.py`: breadcrumbs `/report-lovs`.
- Test viết trước: `tests/unit/test_report_lovs_ui.py`.
- Kiểm tra: `uv run pytest tests/unit/test_report_lovs_ui.py -v`.

## Bước 4 — Nâng cấp Bộ lọc báo cáo ở `/report-studio/<id>` giống `/report-admin/<id>`
- File tạo/sửa:
  - `app/ui/pages/report_studio.py`: Modal lớn 2 cột Master–Detail (trái: bảng tham số đủ thuộc tính + Canvas 12 cột kéo thả/Hàng/Cột/Tự xếp/kiểm tra vượt 12; phải: Setup LOV hỗ trợ `NONE`, `SHARED`, `STATIC`, `SQL` chọn Data Source, `LOOKUP`, nút Kiểm tra LOV SQL) + cập nhật `render_preview_filter_bar` resolve options LOV & giá trị mặc định.
- Test viết trước: `tests/unit/test_report_studio_params_lov.py`.
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_params_lov.py tests/unit/test_report_studio_ui.py -v`.

## Bước 5 — Tích hợp Shared LOV vào `/report-admin/<id>` & Kiểm chứng E2E + Toàn hệ thống
- File tạo/sửa:
  - `app/ui/pages/report_admin.py`: mở rộng Bước 3 `LOV_TYPE_OPTIONS` thêm `SHARED`, dropdown chọn Shared LOV + tóm tắt + link `/report-lovs`.
  - `tests/e2e/test_shared_lov_e2e.py` (mới) + cập nhật `checklist.md`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run poe e2e`.
