# Kế hoạch — 115-dynamic-form-designer

## 1. Bối cảnh & Mục tiêu
Xây dựng hệ thống **Dynamic Form & Form Designer** cho ReconHub theo hướng B (áp dụng kiến trúc 3 cột Fluent Compact từ Report Studio, lưu trữ Hybrid `CORE` + `ext_attrs`, versioning `DRAFT`/`PUBLISHED`), đồng thời đóng gói sẵn **cơ chế attach form/modal dùng chung** (`build_form` + `dynamic_form_modal` + pattern-matching callbacks) và kiểm chứng ngay trên môi trường kiểm tra (Preview Dry-run + Sandbox Attach Modal) trong Form Designer. Việc attach vào các page nghiệp vụ cụ thể (`/report-lovs`, `/data-sources`, ...) sẽ tách sang task riêng.

## 2. Tra cứu Project Learning Memory (`/bai-hoc tra-cuu`)
- **Applicable lessons:**
  - `UI-001` (Active): Không import trực tiếp giữa các module trang Dash trong `app/ui/pages/**` (toàn bộ component attach như `dynamic_form_modal.py` đặt ở `app/ui/components/` và `app/dynamic_form/`).
  - `CAND-UI-002` (Tham khảo): Không trộn output pattern-matching `MATCH` với output đơn tĩnh mơ hồ trong cùng nhánh.
  - `CAND-UI-004` (Tham khảo): Tránh đặt ID hậu tố `-body` cho container bên trong `dmc.Modal` (dùng `-content` hoặc `-wrap`).
  - `CAND-DB-001` (Tham khảo): Đảm bảo chạy `uv run poe db-migrate` lên Alembic head trước khi chạy app/integration test.
- **Pre-implementation checks:**
  - Kiểm tra SQLAlchemy Core + `app/db/dialect.py` để migration và JSON update chạy được trên cả SQLite và Oracle.
  - Kiểm tra không dùng `eval`/`exec` và mọi text người dùng cấu hình đều render qua component DMC (không `dangerously_allow_html`).
- **Planned regression guards:**
  - Unit tests: `test_df_migration.py`, `test_df_rules.py` (kèm `rules_cases.json`), `test_df_validation.py`, `test_df_renderer.py`, `test_df_designer_state.py`.
  - Integration tests: `test_df_repository.py`, `test_df_save_service.py`.
  - E2E test: `tests/e2e/test_form_designer.py`.
  - Schema tests: `test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`.

## 3. Kiến trúc & Thiết kế chi tiết
1. **Database (`app/db/metadata.py` & `migrations/versions/0023_dynamic_form.py`):**
   - `RECON_DF_ENTITY`: `entity_code` (PK), `entity_name`, `table_name`, `pk_column`, `ext_column` (`ext_attrs`), `menu_code`, `is_active`, `created_by/at`, `updated_by/at`.
   - `RECON_DF_FIELD`: `(entity_code, field_code)` PK, `label`, `help_text`, `data_type`, `storage` (`CORE`/`EXT`), `column_name`, `required`, `default_value`, `lov_code`, `lov_binds_json`, `format_json`, `validation_json`, `visible_when`, `readonly_when`, `readonly`, `immutable_on_edit`, `searchable`, `show_in_list`, `role_rules_json`, `status`.
   - `RECON_DF_LAYOUT`: `(entity_code, version)` PK (`version=0` là `DRAFT`), `status` (`DRAFT`/`PUBLISHED`/`ARCHIVED`), `layout_json`, `fields_json`, `note`, `published_by/at`, `updated_by/at`. Unique partial index (hoặc constraint tương thích Oracle/SQLite) đảm bảo mỗi `entity_code` chỉ có tối đa 1 `PUBLISHED`.
2. **Lõi nghiệp vụ (`app/dynamic_form/`):**
   - `repository.py`: Đọc/ghi nháp, publish atomic (transaction), rollback vào nháp, hủy nháp, cache in-memory theo `(entity_code, version)` và xóa cache khi publish.
   - `rules.py` + `app/ui/assets/dynamic_form_rules.js`: Đánh giá JSON DSL (`eq`, `neq`, `in`, `empty`, `not_empty`, `and`, `or`), đệ quy ẩn tối đa 10 cấp, phát hiện vòng lặp khi publish.
   - `coercion.py` & `validation.py`: Chuẩn hóa kiểu VN/US, regex an toàn (pattern ≤ 200 ký tự, input ≤ 10.000), kiểm tra LOV qua `app/services/shared_lov.py`, validator cấu hình thiết kế.
   - `save_service.py`: Đọc metadata `PUBLISHED` từ server, kiểm quyền, lọc field ẩn/readonly/immutable, tách `CORE` vs `EXT`, SQL tham số hóa qua SQLAlchemy Core (cột phải nằm trong `inspect(engine).get_columns(table_name)`), ghi `RECON_AUDIT_LOG`, hỗ trợ `dry_run=True`.
3. **Cơ chế Attach Form / Modal dùng chung:**
   - `ids.py`: `{"type": "df-input"|"df-wrap"|"df-error", "form": form_key, "field": FIELD_CODE}`, `{"type": "df-meta"|"df-save-btn"|"df-saved-signal", "form": form_key}`.
   - `renderer.py`: `build_form(entity_code, mode, record, ctx, form_key=None, extra_slots=None)` + `load_values(entity_code, record_id)`.
   - `callbacks.py`: 3 callback `MATCH` theo `"form"` đăng ký 1 lần trong `app/ui/app.py`.
   - `app/ui/components/dynamic_form_modal.py`: Component Modal chuẩn giúp bất kỳ page nào gắn form chỉ bằng vài dòng code và lắng nghe `df-saved-signal`.
4. **Form Designer UI (`app/ui/pages/form_designer.py`, route `/form-designer`):**
   - 3 cột Fluent Compact: Trái (chọn entity, `+ Field`, tìm kiếm, Chưa đặt / Đã đặt) | Giữa (Tabs + Canvas 12 cột + nút di chuyển/±span + kéo thả HTML5) | Phải (Panel thuộc tính giữ focus khi gõ).
   - Thanh kiểm tra lỗi dưới đáy + Modal Phiên bản + Modal Metadata JSON + Modal Xem trước (Dry-run) + **Modal Kiểm tra Attach Form** (chạy thử `dynamic_form_modal` gắn trực tiếp vào entity đang test và nhận `df-saved-signal`).

## 4. Trình tự thực hiện (7 bước)
1. **Bước 1:** Migration `0023_dynamic_form.py`, cập nhật `metadata.py` và Data Model Explorer.
2. **Bước 2:** `models.py`, `errors.py`, `repository.py` + integration test.
3. **Bước 3:** `rules.py` + `dynamic_form_rules.js` + `rules_cases.json` + unit test.
4. **Bước 4:** `coercion.py`, `validation.py` + unit test.
5. **Bước 5:** `save_service.py` (CORE/EXT, dry-run, audit) + integration test.
6. **Bước 6:** `ids.py`, `renderer.py`, `callbacks.py`, `dynamic_form_modal.py` + unit test.
7. **Bước 7:** `designer_state.py`, `form_designer.py` (gồm cả Modal Kiểm tra Attach Form), `form_designer_dnd.js` + unit/E2E tests.

## 5. Tiêu chí hoàn thành
- Tất cả bước test xanh (`typecheck`, `lint`, `test`, `e2e`, `security-check`, `schema-introspect --check`).
- Không có thay đổi ngoài phạm vi sang các page CRUD hiện có (việc gắn vào page cụ thể để ở task riêng).
