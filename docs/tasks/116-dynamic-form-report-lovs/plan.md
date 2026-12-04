# Kế hoạch — 116-dynamic-form-report-lovs

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages
Pre-implementation checks:
- Tách hàm seed chuẩn của entity LOV sang app/dynamic_form/seeds.py thay vì import từ app/ui/pages/form_designer.py sang app/ui/pages/report_lovs.py.
- Đảm bảo mọi static Input/State ID trong app/ui/pages/report_lovs.py vẫn có mặt trong DOM (ẩn display:none khi render chế độ Dynamic Form) để không phát sinh ReferenceError (tham chiếu CAND-UI-005).
- Bổ sung cột EXT_ATTRS tuân thủ đầy đủ quy trình Data Model Explorer (Alembic SQLite batch mode & Oracle + uv run poe schema-introspect + drift = 0).
Planned regression guards:
- tests/unit/test_page_registry_guard.py (chặn import chéo page UI-001)
- tests/unit/test_schema_inspector.py, tests/unit/test_schema_drift.py, tests/unit/test_page_data_model.py (Data Model Explorer)
- tests/unit/test_shared_lov_dynamic_form.py (kiểm tra cả 2 chế độ Published & Fallback, static ID guard, lưu CORE + EXT_ATTRS + sql_guard)
```

## Bước 1 — Migration `EXT_ATTRS` cho `RECON_RPT_SHARED_LOV` & Data Model Explorer
- **File tạo/sửa:**
  - Sửa `app/db/metadata.py`: thêm `Column("EXT_ATTRS", Text, nullable=True)` vào `recon_rpt_shared_lov`.
  - Tạo `migrations/versions/0024_shared_lov_ext_attrs.py` (tương thích SQLite batch mode và Oracle, idempotent nếu cột đã có).
  - Chạy `uv run poe db-migrate` và `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json`.
- **Test viết trước:** `tests/unit/test_shared_lov_dynamic_form.py` (test bảng `RECON_RPT_SHARED_LOV` có cột `EXT_ATTRS` và chạy migration 2 lần idempotent).
- **Lệnh kiểm tra:**
  `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py tests/unit/test_page_data_model.py` và `uv run poe schema-introspect --check`.
- **Rủi ro:** Drift schema nếu quên regenerate manifest → chặn bằng `schema-introspect --check` và `test_schema_drift.py`.

## Bước 2 — Nguồn LOV hệ thống, Seed `LOV` đầy đủ & Lưu Hybrid `CORE + EXT_ATTRS`
- **File tạo/sửa:**
  - Sửa `app/dynamic_form/lov_helper.py` và `app/dynamic_form/validation.py`: hỗ trợ 3 mã nguồn tùy chọn hệ thống dùng chung (`__SYS_LOV_TYPES__` → `STATIC/SQL/LOOKUP`, `__SYS_DATA_SOURCES__` → danh sách Data Source active, `__SYS_LOOKUP_TYPES__` → danh sách Lookup Type active).
  - Tạo `app/dynamic_form/seeds.py` và cập nhật `app/ui/pages/form_designer.py`: seed đầy đủ entity `LOV` (các trường `CODE`, `NAME`, `IS_ACTIVE`, `DESCRIPTION`, `LOV_TYPE` cùng các trường có `visible_when` theo `LOV_TYPE`: `STATIC_JSON`, `DATA_SOURCE_ID`, `CACHE_SECONDS`, `MAX_ROWS`, `SQL_TEXT`, `LOOKUP_TYPE`; tự động bổ sung field thiếu vào bản nháp `LOV` hiện hữu mà không làm mất chỉnh sửa của Admin).
  - Sửa `app/services/shared_lov.py`: đọc/trả `ext_attrs` trong `shared_lov_summary_dict` / `get_shared_lov`, và thêm service `save_shared_lov_dynamic(ctx, mode, selected_id, row_version, raw_values)` kết hợp coerce/validate metadata `PUBLISHED` của `LOV` + `validate_shared_lov_definition` (`sql_guard`, parse `STATIC` `value|label`, kiểm `LOOKUP_TYPE`, xóa cache SQL LOV, JSON merge `EXT_ATTRS` giữ nguyên key ẩn/cũ, ghi `RECON_AUDIT_LOG`).
- **Test viết trước:** mở rộng `tests/unit/test_shared_lov_dynamic_form.py` (publish `LOV` kèm thêm field mở rộng `OWNER_DEPT` kiểu `EXT`, test tạo/sửa `STATIC`/`SQL`/`LOOKUP`, chặn SQL không hợp lệ, giữ nguyên `EXT_ATTRS` của field ẩn).
- **Lệnh kiểm tra:**
  `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_shared_lov.py`.

## Bước 3 — Gắn Dynamic Form + `extra_slots` (Kiểm tra SQL) vào `/report-lovs` & E2E
- **File tạo/sửa:**
  - Sửa `app/ui/pages/report_lovs.py`:
    - Khi `repo.get_published("LOV")` có phiên bản `PUBLISHED`: Tab **"Cấu hình LOV"** hiển thị badge `Dynamic Form vN` (kèm link nhanh sang `/form-designer` cho Admin) và dựng form bằng `build_form("LOV", ..., form_key="RLOV_DF", show_actions=False, extra_slots={"after_SQL_TEXT": ...})` gắn cụm **Kiểm tra SQL & Xem trước dữ liệu**; nút **Lưu cập nhật / Tạo Shared LOV** trên header đọc giá trị từ các input `df-input` / `df-bool-input` của `RLOV_DF` và gọi `save_shared_lov_dynamic`.
    - Khi `LOV` chưa Publish (hoặc chuyển về `Draft`): fallback mượt về form mặc định hiện có để bảo toàn vận hành và tương thích 100% với bộ test hiện hữu.
- **Test viết trước:** bổ sung test render + callback Dynamic Form trên `/report-lovs` trong `tests/unit/test_shared_lov_dynamic_form.py` và kiểm tra Playwright thực tế (thêm field `EXT` ở `/form-designer` → Publish → qua `/report-lovs` nhập `CORE` + `EXT`, bấm Kiểm tra SQL, bấm Lưu và đọc lại).
- **Lệnh kiểm tra:**
  `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_report_lovs_ui.py tests/unit/test_page_registry_guard.py tests/e2e/test_shared_lov_e2e.py`.
