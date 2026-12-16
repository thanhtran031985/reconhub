# 111-shared-lov-and-studio-params — Thư viện Shared LOV (kiểu APEX) và đồng bộ Tham số/LOV ở Report Studio

- Mã: `TASK_111_SHARED_LOV_AND_STUDIO_PARAMS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-02 - Giai đoạn: GĐ3 - Phụ thuộc: 109-report-studio-viewer, 110-report-centers-tabulator - Nhánh git: feat/111-shared-lov-and-studio-params 1. Xây dựng hệ thống **Shared LOV (Danh sách giá trị dùng chung)** kiểu Oracle APEX (`RECON_RPT_SHARED_LOV`) tại màn hình `/report-lovs` (menu `report_lov`, nhóm `CAU_HINH` cho `ADMIN` và `TEMPLATE_OWNER`), hỗ trợ 3 loại nguồn (`STATIC`, `SQL` qua `sql_guard` SELECT-only gắn `DATA_SOURCE_ID

# 111-shared-lov-and-studio-params — Thư viện Shared LOV (kiểu APEX) và đồng bộ Tham số/LOV ở Report Studio

- Ngày tạo: 2026-12-02
- Giai đoạn: GĐ3
- Phụ thuộc: 109-report-studio-viewer, 110-report-centers-tabulator
- Nhánh git: feat/111-shared-lov-and-studio-params

## Mục tiêu
1. Xây dựng hệ thống **Shared LOV (Danh sách giá trị dùng chung)** kiểu Oracle APEX (`RECON_RPT_SHARED_LOV`) tại màn hình `/report-lovs` (menu `report_lov`, nhóm `CAU_HINH` cho `ADMIN` và `TEMPLATE_OWNER`), hỗ trợ 3 loại nguồn (`STATIC`, `SQL` qua `sql_guard` SELECT-only gắn `DATA_SOURCE_ID`, `LOOKUP` trỏ `RECON_LOOKUP_TYPE`), kèm nút Kiểm tra SQL & xem trước và kiểm tra "Nơi đang sử dụng" (Used By) trước khi ngừng dùng/xóa.
2. Mở rộng `RECON_RPT_PARAM_LOV` thêm `SHARED_LOV_ID` (nullable FK) và `LOV_TYPE = 'SHARED'` theo cơ chế tham chiếu động kiểu APEX (sửa Shared LOV cập nhật cho mọi báo cáo dùng nó, cache vô hiệu đúng theo `UPDATED_AT` của Shared LOV).
3. Nâng cấp phần **Bộ lọc báo cáo** trên Report Studio (`/report-studio/<id>`) đồng bộ đầy đủ với phần **Tham số & LOV** của `/report-admin/<id>`:
   - Tab `Bộ lọc báo cáo` trong panel phải giữ danh sách tóm tắt + nút **"Cấu hình Tham số & Layout"** mở Modal lớn 2 cột Master–Detail (trái: Bảng tham số đủ thuộc tính + Canvas 12 cột kéo thả/Hàng/Cột; phải: Panel Setup LOV hỗ trợ `NONE`, `SHARED`, `STATIC`, `SQL` có chọn Data Source, `LOOKUP`).
   - Hỗ trợ `CONTROL_TYPE` (`TEXT`, `NUMBER`, `DATE`, `DATE_RANGE`, `SELECT`, `MULTI_SELECT`), `DEFAULT_TYPE` (`NONE`, `STATIC`, `TODAY`, `FIRST_LOV`), `REQUIRED`, `IS_VISIBLE`, `DISPLAY_ROW`, `GRID_SPAN`, `DISPLAY_ORDER`.
   - Chế độ **Xem trước** của Report Studio resolve options LOV và giá trị mặc định cho thanh lọc báo cáo giống Report Viewer.
4. Tích hợp chọn **Shared LOV** vào `/report-admin/<id>` (Bước 3 — Tham số & LOV) để dùng chung một thư viện LOV trên toàn hệ thống báo cáo.

## Phạm vi
- Database & Migration: `app/db/metadata.py`, `migrations/versions/0020_shared_lov.py`, `app/services/schema_inspector.py`, `app/services/metadata_migration.py`, regenerate `docs/data-model/schema-manifest.json` & `docs/data-model/schema-history.json`.
- Menu & Breadcrumbs: `app/ui/menus.py` (thêm `report_lov` `/report-lovs`), `app/ui/layout/shell.py`.
- Services: `app/services/shared_lov.py` (mới), `app/services/report_param.py`, `app/services/report_studio.py`, `app/services/data_source.py` (`options_data_sources` mở rộng menu `report_studio`, `report_lov`, `report_admin`).
- UI Pages & Components: `app/ui/pages/report_lovs.py` (mới), `app/ui/pages/report_studio.py`, `app/ui/pages/report_admin.py`, `app/ui/components/param_lov_editor.py` (helper dùng chung nếu phù hợp).
- Tests: `tests/unit/test_shared_lov.py`, `tests/unit/test_report_studio_params_lov.py`, cập nhật `tests/integration/test_perm_migration.py`, `tests/unit/test_perm_effective.py`, `tests/unit/test_schema_inspector.py`, `tests/unit/test_page_data_model.py`, và `tests/e2e/test_shared_lov_e2e.py`.

## Ngoài phạm vi
- Không tạo/xóa `RECON_LOOKUP_TYPE` tại `/report-lovs` (vẫn quản lý ở `/lookups`).
- Không thay đổi cấu trúc visual/Data Well của Report Studio ngoài tab Bộ lọc báo cáo & thanh lọc Xem trước.
- Không snapshot LOV lúc Publish báo cáo (Shared LOV tham chiếu động theo kiểu Oracle APEX).

## Thiết kế
- `designs/components/AppShell`
- `designs/components/Button`
- `designs/components/Alert`
- `designs/components/EmptyState`
- `designs/components/StatusChip`
- `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`
- Tham chiếu trực tiếp: `app/ui/pages/report_admin.py` (Bước 3 — Tham số & LOV, Canvas 12 cột) và `app/ui/pages/lookups.py` (Master–Detail).

## Spec liên quan
- `app/services/report_param.py`
- `app/ui/pages/report_admin.py` (render_step3)
- `app/ui/pages/report_studio.py`
- `app/ui/components/report_widgets.py`

## Quyết định kiến trúc
1. Tái sử dụng bảng `RECON_RPT_PARAM` và `RECON_RPT_PARAM_LOV` thay vì tạo bảng tham số riêng cho Studio, giúp `/reports/<id>` render thống nhất cả báo cáo Classic lẫn Report Studio.
2. Lưu `RECON_RPT_SHARED_LOV` làm thư viện dùng chung cho cả `/report-admin/<id>` và `/report-studio/<id>`, tham chiếu qua `SHARED_LOV_ID` và `LOV_TYPE = 'SHARED'` (tham chiếu động kiểu Oracle APEX).
3. Trong `/report-studio/<id>`, panel phải giữ tab `Bộ lọc báo cáo` gọn kèm nút **"Cấu hình Tham số & Layout"** mở Modal lớn 2 cột Master–Detail giống `/report-admin/11`, tránh chật chội trên panel 360px.

## Các bước
### Bước 1 — Schema DB `RECON_RPT_SHARED_LOV`, Migration `0020`, `schema-introspect` & Menu `report_lov`
- Làm: Cập nhật `app/db/metadata.py` (bảng `RECON_RPT_SHARED_LOV`, mở rộng `RECON_RPT_PARAM_LOV` thêm `SHARED_LOV_ID` & `LOV_TYPE IN ('NONE', 'STATIC', 'SQL', 'LOOKUP', 'SHARED')`), tạo `migrations/versions/0020_shared_lov.py` (SQLite batch mode + Oracle), cập nhật `schema_inspector.py`, `metadata_migration.py`, `menus.py` (`report_lov` `/report-lovs` cấp cho `TEMPLATE_OWNER`), chạy `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_shared_lov.py` (migration 0020 upgrade/downgrade, check constraints, menu seed).
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/integration/test_perm_migration.py tests/unit/test_perm_effective.py -v`, `uv run poe schema-introspect --check` → toàn bộ xanh.

### Bước 2 — Service Shared LOV & Nâng cấp `report_param.py` hỗ trợ `SHARED` LOV
- Làm: Tạo `app/services/shared_lov.py` (`list_shared_lovs`, `options_shared_lovs`, `get_shared_lov`, `create_shared_lov`, `update_shared_lov`, `toggle_shared_lov_status`, `delete_shared_lov`, `test_shared_lov_sql`, `list_shared_lov_usages`, audit log, RBAC `ADMIN`/`TEMPLATE_OWNER`). Mở rộng `app/services/data_source.py` (`options_data_sources`), `app/services/report_param.py` (`LovPayload.shared_lov_id`, `_validate_lov`, `_resolve_lov_options` cho `SHARED` kèm cache key theo `UPDATED_AT`, `build_param_layout`, `preview_layout`), và `app/services/report_studio.py` (`save_studio_params`, `build_param_filters` hỗ trợ `MULTI_SELECT`/`IN` và `FIRST_LOV`).
- Test viết trước: mở rộng `tests/unit/test_shared_lov.py` (CRUD, SQL guard, Used By chặn xóa, resolve `SHARED` LOV + invalidate cache khi update Shared LOV, `MULTI_SELECT` + `IN` trong `build_param_filters`).
- Kiểm tra: `uv run pytest tests/unit/test_shared_lov.py tests/unit/test_report_studio_persistence.py -v` → toàn bộ xanh.

### Bước 3 — Màn hình Thư viện Shared LOV (`/report-lovs`)
- Làm: Tạo `app/ui/pages/report_lovs.py` theo bố cục Master–Detail Fluent Compact (trái: tìm kiếm + lọc loại/trạng thái + danh sách Shared LOV; phải: form sửa thông tin + cấu hình `STATIC`/`SQL`/`LOOKUP` + Kiểm tra SQL & xem trước bảng kết quả + tab Nơi đang sử dụng). Cập nhật `shell.py` breadcrumbs & navigation.
- Test viết trước: `tests/unit/test_report_lovs_ui.py` (gate phân quyền, render 4 trạng thái, form toggle theo loại LOV, Test SQL, Used By).
- Kiểm tra: `uv run pytest tests/unit/test_report_lovs_ui.py -v` → toàn bộ xanh.

### Bước 4 — Nâng cấp Bộ lọc báo cáo ở `/report-studio/<id>` giống `/report-admin/<id>`
- Làm: Cập nhật `app/ui/pages/report_studio.py`:
  - Tab `Bộ lọc báo cáo` hiển thị danh sách tóm tắt + nút **"Cấu hình Tham số & Layout"** mở Modal lớn 2 cột Master–Detail giống `/report-admin/11` (trái: bảng tham số đầy đủ Mã, Nhãn, Trường lọc, Toán tử, Kiểu, Control, Hiện, Bắt buộc, Kiểu mặc định, Giá trị mặc định, LOV, STT, Xóa + Canvas 12 cột kéo thả/Hàng/Cột/Tự xếp/Kiểm tra vượt 12 cột; phải: Setup LOV hỗ trợ `NONE`, `SHARED`, `STATIC`, `SQL` chọn Data Source, `LOOKUP`, nút Kiểm tra LOV SQL).
  - Cập nhật `render_preview_filter_bar` & `preview_filters_from_inputs` resolve options LOV + default values cho `SELECT`/`MULTI_SELECT`/`FIRST_LOV`/`TODAY`.
- Test viết trước: `tests/unit/test_report_studio_params_lov.py` (thêm/sửa tham số đủ thuộc tính, canvas 12 cột + kiểm tra vượt 12, gán Shared LOV & Local SQL LOV có Data Source, Xem trước nạp options LOV và lọc `MULTI_SELECT`/`IN`).
- Kiểm tra: `uv run pytest tests/unit/test_report_studio_params_lov.py tests/unit/test_report_studio_ui.py -v` → toàn bộ xanh.

### Bước 5 — Tích hợp Shared LOV vào `/report-admin/<id>` & Kiểm chứng E2E + Toàn hệ thống
- Làm: Cập nhật `app/ui/pages/report_admin.py` Bước 3 — Tham số & LOV thêm lựa chọn `SHARED` (chọn Shared LOV từ thư viện dùng chung + xem thông tin tóm tắt & link mở `/report-lovs`). Cập nhật `checklist.md`, viết và chạy `tests/e2e/test_shared_lov_e2e.py` (tạo Shared LOV ở `/report-lovs` → gắn cho báo cáo ở `/report-studio/<id>` + layout 12 cột → Xem trước & `/reports/<id>` → gắn cho báo cáo ở `/report-admin/<id>` → kiểm tra Light/Dark `1440×900`, `1366×768`, `390×844`, 0 console error). Chạy toàn bộ cổng kiểm tra.
- Test viết trước: `tests/e2e/test_shared_lov_e2e.py` + test unit `report_admin` chọn `SHARED` LOV.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe test-engine`, `uv run poe e2e` → toàn bộ xanh.

## Chấp nhận khi
- [ ] Có màn hình `/report-lovs` đăng ký, kiểm tra SQL, quản lý và theo dõi "Nơi đang sử dụng" cho Shared LOV (kiểu Oracle APEX).
- [ ] Cả `/report-studio/<id>` và `/report-admin/<id>` đều chọn/tái sử dụng được Shared LOV, đồng thời giữ hỗ trợ LOV riêng (`STATIC`, `SQL`, `LOOKUP`).
- [ ] Phần Bộ lọc báo cáo ở `/report-studio/<id>` cấu hình được đầy đủ tham số, control (`SELECT`, `MULTI_SELECT`, `DATE_RANGE`...), mặc định (`FIRST_LOV`, `TODAY`, `STATIC`), layout 12 cột (Hàng/Cột) và chạy đúng trên cả **Xem trước** lẫn `/reports/<id>`.
- [ ] Toàn bộ `typecheck`, `lint`, `security-check`, `schema-introspect --check`, `test-engine`, `e2e` đạt chuẩn.

### Data Model Impact
- [ ] Migration cập nhật (`0020_shared_lov.py`).
- [ ] DB model cập nhật (`RECON_RPT_SHARED_LOV`, `RECON_RPT_PARAM_LOV`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi đúng phân hệ `report`.
- [ ] Regression tests pass.

## Câu hỏi mở
- Không có.
