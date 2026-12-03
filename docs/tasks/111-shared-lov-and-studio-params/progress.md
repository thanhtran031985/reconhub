# Tiến độ — 111-shared-lov-and-studio-params

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Schema DB `RECON_RPT_SHARED_LOV`, Migration `0020`, `schema-introspect` & Menu `report_lov` | ✅ | 2026-12-02 |  |
| 2 | Service Shared LOV & Nâng cấp `report_param.py` hỗ trợ `SHARED` LOV | ✅ | 2026-12-02 |  |
| 3 | Màn hình Thư viện Shared LOV (`/report-lovs`) | ✅ | 2026-12-02 |  |
| 4 | Nâng cấp Bộ lọc báo cáo ở `/report-studio/<id>` giống `/report-admin/<id>` | ✅ | 2026-12-02 |  |
| 5 | Tích hợp Shared LOV vào `/report-admin/<id>`, kiểm chứng E2E & hồi quy | ✅ | 2026-12-02 |  |

## Nhật ký
- 2026-12-02: Khởi tạo task 111 từ yêu cầu của người dùng. Chờ duyệt Implementation Plan trước khi tạo nhánh `feat/111-shared-lov-and-studio-params` và triển khai Bước 1.
- 2026-12-02: Bước 1 ✅ — thêm `RECON_RPT_SHARED_LOV` và mở rộng `RECON_RPT_PARAM_LOV` (`SHARED_LOV_ID`, `LOV_TYPE = 'SHARED'`) trong `app/db/metadata.py`, tạo `migrations/versions/0020_shared_lov.py` (upgrade/downgrade + seed menu `report_lov` cho `TEMPLATE_OWNER`), cập nhật `schema_inspector.py`, `metadata_migration.py`, `menus.py`; `schema-introspect` (62 tables, 92 history events, `--check` pass); 121 tests pass (`test_shared_lov.py`, `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`, `test_perm_migration.py`, `test_perm_effective.py`).
- 2026-12-02: Bước 2 ✅ — tạo `app/services/shared_lov.py` (CRUD `RECON_RPT_SHARED_LOV`, optimistic lock `ROW_VERSION`, `test_shared_lov_sql`, `list_shared_lov_usages`, chặn xóa khi còn tham chiếu, xóa cache SQL LOV cũ khi cập nhật, audit log); mở rộng `options_data_sources`, `report_source.py` (hỗ trợ SQLite `FILE_PATH` trong `open_checked_connection` & `describe_report_sql`), `report_param.py` (`LovPayload.shared_lov_id`, `SHARED` LOV, `resolve_lov_payload`, `FIRST_LOV` cho `MULTI_SELECT`/`IN`), `report_studio.py`, `report_template.py`, `report_widgets.py`. 7/7 tests trong `test_shared_lov.py` pass.
- 2026-12-02: Bước 3 ✅ — tạo `app/ui/pages/report_lovs.py` (`/report-lovs` Master–Detail Fluent Compact, 4 trạng thái, lọc/tìm kiếm, CRUD `SQL`/`STATIC`/`LOOKUP`, Kiểm tra SQL & Xem trước, tab Nơi đang sử dụng, modal xóa), thêm breadcrumbs ở `shell.py` và CSS token ở `custom.css` (không inline hex/px). 3/3 tests trong `test_report_lovs_ui.py` pass.
- 2026-12-02: Bước 4 ✅ — tạo `app/ui/components/studio_params_modal.py` và nâng cấp `app/ui/pages/report_studio.py`: tab Bộ lọc báo cáo hiện badge LOV/Control/Hàng-Cột + nút mở Modal lớn 2 cột Master–Detail (bảng tham số đủ thuộc tính, Canvas 12 cột + kiểm tra vượt 12 + Tự xếp 12 cột, panel Setup LOV đủ 5 loại `NONE`/`SHARED`/`STATIC`/`SQL` có Data Source/`LOOKUP` + Kiểm tra SQL); cập nhật `render_preview_filter_bar` nạp options LOV & giá trị mặc định (`TODAY`, `STATIC`, `FIRST_LOV`). 55/55 tests trong `test_report_studio_params_lov.py` và `test_report_studio_ui.py` pass.
- 2026-12-02: Bước 5 ✅ — tích hợp `SHARED` LOV vào `/report-admin/<id>` Bước 3 (`report_admin.py`); tạo và chạy E2E `tests/e2e/test_shared_lov_e2e.py` (tạo SQL Shared LOV -> gắn vào Studio -> Preview -> Publish -> Viewer `/reports/<id>` -> Used By `/report-lovs` -> `/report-admin/<id>` Bước 3 -> 1366x768 & 390x844, 0 console/page/HTTP 5xx errors). Sau lần sửa cuối: `typecheck` (0 lỗi/199 files), `lint` pass, `security-check` (6/6 PASS), `schema-introspect --check` pass, 182/182 unit regression tests pass (`test_shared_lov.py`, `test_report_lovs_ui.py`, `test_report_studio_params_lov.py`, `test_report_studio_ui.py`, `test_report_studio_persistence.py`, `test_page_report_admin.py`, `test_report_viewer_semantic.py`), và 2/2 E2E (`test_report_studio_e2e.py`, `test_shared_lov_e2e.py`) pass.
