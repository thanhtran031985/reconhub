# 115-dynamic-form-designer — Dynamic Form Designer & Generic Form Attach Engine

- Mã: `TASK_115_DYNAMIC_FORM_DESIGNER`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-03 - Giai đoạn: GĐ3 - Phụ thuộc: 109, 111 - Nhánh git: feat/115-dynamic-form-designer Xây dựng phân hệ **Dynamic Form & Form Designer** theo hướng B (mượn kiến trúc 3 cột Fluent Compact của Report Studio): 1. Quản lý cấu hình form bằng metadata (Tab → Section → Dòng → lưới 12 cột), tách bản nháp (`DRAFT`) và bản phát hành (`PUBLISHED`), lưu trữ Hybrid (`CORE` + `ext_attrs` JSON).

# 115-dynamic-form-designer — Dynamic Form Designer & Generic Form Attach Engine

- Ngày tạo: 2026-12-03
- Giai đoạn: GĐ3
- Phụ thuộc: 109, 111
- Nhánh git: feat/115-dynamic-form-designer

## Mục tiêu
Xây dựng phân hệ **Dynamic Form & Form Designer** theo hướng B (mượn kiến trúc 3 cột Fluent Compact của Report Studio):
1. Quản lý cấu hình form bằng metadata (Tab → Section → Dòng → lưới 12 cột), tách bản nháp (`DRAFT`) và bản phát hành (`PUBLISHED`), lưu trữ Hybrid (`CORE` + `ext_attrs` JSON).
2. Cung cấp **Rules Engine** (JSON DSL `visible_when` / `readonly_when` chạy đồng nhất Python & JS clientside), **Coercion & Validation**, **GenericSaveService** (SQLAlchemy Core tương thích SQLite & Oracle, audit log, dry-run).
3. Cung cấp **DynamicFormRenderer + Pattern-Matching Callbacks + `dynamic_form_modal`** để bất kỳ page nào chỉ cần khai báo `entity_code` là gắn được form (inline hoặc Modal) mà không phải viết callback riêng cho từng field.
4. Có **Preview & Sandbox Attach Form/Modal** ngay trong Form Designer để kiểm tra end-to-end việc attach form (lưu thật/dry-run, `df-saved-signal`, đọc lại `CORE + ext_attrs`). Việc gắn vào từng page nghiệp vụ cụ thể (`/report-lovs`, `/data-sources`, ...) sẽ làm ở task riêng.

## Phạm vi
- Database schema & Alembic migration (`0023_dynamic_form.py`): `RECON_DF_ENTITY`, `RECON_DF_FIELD`, `RECON_DF_LAYOUT` (chạy được trên SQLite và Oracle), cập nhật Data Model Explorer (`schema-manifest.json`, `schema-history.json`).
- Lớp lõi `app/dynamic_form/`: `models.py`, `repository.py`, `rules.py`, `coercion.py`, `validation.py`, `save_service.py`, `renderer.py`, `callbacks.py`, `ids.py`, `errors.py`.
- Component attach dùng chung `app/ui/components/dynamic_form_modal.py` (`build_form`, `dynamic_form_modal`, slot `extra_slots`, signal `df-saved-signal`).
- Màn hình **Form Designer** (`app/ui/pages/form_designer.py`, route `/form-designer`): bố cục 3 cột Fluent Compact, nút di chuyển/±span + kéo thả HTML5 thuần (`app/ui/assets/form_designer_dnd.js`), `app/ui/assets/dynamic_form_rules.js`, thanh kiểm tra lỗi, Modal Xem trước (Dry-run) & Modal Kiểm tra Attach Form.
- Đăng ký menu `form_designer` (quyền Admin) trong `app/services/menu.py` / seed nếu cần.

## Ngoài phạm vi
- Attach Dynamic Form vào các page nghiệp vụ có sẵn (`/report-lovs`, `/data-sources`, `/lookups`, ...) — tách thành task riêng.
- Wizard nhiều bước (Template Wizard), Model Studio, Report Studio canvas.
- Grid dữ liệu (Tabulator/AG Grid) động, field kiểu file đính kèm, công thức tính toán, import/export metadata giữa môi trường.
- UI xây dựng nhiều điều kiện `and`/`or` phức tạp (v1 UI hỗ trợ 1 điều kiện; DSL và backend hỗ trợ đầy đủ `and`/`or`).

## Thiết kế
- Tham khảo phong cách: Fluent Compact + Master–Detail (tương tự `app/ui/pages/report_studio.py`).
- Chỉ dùng design tokens từ `app/ui/theme.py` (không hardcode hex/px trong page).

## Spec liên quan
- `PROMPT_SPEC_Dynamic_Form_Designer.md` (tài liệu tham khảo ý tưởng kiến trúc).
- `docs/specs/` và `AGENTS.md` (quy chuẩn SQLAlchemy Core, dialect SQLite/Oracle, bảo mật, Data Model Explorer).

## Quyết định kiến trúc
- Dùng SQLAlchemy Core trong `app/repo/` + `app/db/dialect.py` (hỗ trợ cả SQLite và Oracle), không dùng raw SQLite-only `PRAGMA`/`json_patch` trực tiếp trong service.
- Đặt tên bảng theo chuẩn ReconHub: `RECON_DF_ENTITY`, `RECON_DF_FIELD`, `RECON_DF_LAYOUT` (chi tiết ghi `decisions.md`).
- Không dùng `eval`/`exec` cho rules; dùng `rules_cases.json` dùng chung để kiểm chứng Python và JS clientside cho cùng kết quả.
- Tránh đặt ID hậu tố `-body` cho container bên trong `dmc.Modal` (`CAND-UI-004`), không trộn `MATCH` với output đơn tĩnh mơ hồ (`CAND-UI-002`).

## Các bước
### Bước 1 — Migration metadata & Data Model Explorer
- Làm: Thêm `recon_df_entity`, `recon_df_field`, `recon_df_layout` vào `app/db/metadata.py`, tạo Alembic revision `migrations/versions/0023_dynamic_form.py` (tương thích SQLite batch mode & Oracle), chạy `uv run poe db-migrate` và `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_df_migration.py` (upgrade idempotent, bảng/cột/index tồn tại, `test_schema_inspector.py`, `test_schema_drift.py`).
- Kiểm tra: `uv run pytest tests/unit/test_df_migration.py tests/unit/test_schema_inspector.py tests/unit/test_schema_drift.py` → pass, drift = 0.

### Bước 2 — Models, Repository, Versioning & Cache
- Làm: Xây `app/dynamic_form/models.py`, `app/dynamic_form/errors.py`, `app/dynamic_form/repository.py` (CRUD `DRAFT`, `publish` trong 1 transaction chuyển bản `PUBLISHED` cũ thành `ARCHIVED`, khôi phục version vào nháp, hủy nháp, cache `(entity_code, version)` trong bộ nhớ).
- Test viết trước: `tests/integration/test_df_repository.py` (publish tăng version, duy nhất 1 PUBLISHED, rollback vào nháp, cache invalidation).
- Kiểm tra: `uv run pytest tests/integration/test_df_repository.py` → pass.

### Bước 3 — Rules Engine (Python + JS) & Bộ test dùng chung
- Làm: Xây `app/dynamic_form/rules.py` (toán tử `eq`, `neq`, `in`, `empty`, `not_empty`, `and`/`or`, đệ quy ẩn tối đa 10 cấp, phát hiện vòng lặp) và `app/ui/assets/dynamic_form_rules.js` với logic tương đương.
- Test viết trước: `tests/dynamic_form/rules_cases.json` + `tests/unit/test_df_rules.py` (kiểm tra cả Python và mô phỏng/kiểm chứng JS).
- Kiểm tra: `uv run pytest tests/unit/test_df_rules.py` → pass.

### Bước 4 — Coercion, Validation & Config Validator
- Làm: Xây `app/dynamic_form/coercion.py` (số VN/US → Decimal/float, DATE → ISO `YYYY-MM-DD`, BOOL, MULTI_LOV), `app/dynamic_form/validation.py` (required, max_len, regex an toàn chống ReDoS ≤ 200 ký tự, min/max, LOV check qua `shared_lov`), và config validator (chặn span > 12, trùng field, vòng lặp rule, CORE sai cột).
- Test viết trước: `tests/unit/test_df_validation.py`.
- Kiểm tra: `uv run pytest tests/unit/test_df_validation.py` → pass.

### Bước 5 — GenericSaveService (Hybrid CORE + EXT, Dry-run, Audit)
- Làm: Xây `app/dynamic_form/save_service.py`: nạp metadata `PUBLISHED` phía server, kiểm tra quyền, đánh giá rule ẩn/readonly/immutable, coerce & validate, tách `CORE` và `EXT` (JSON merge an toàn giữ key cũ và giá trị `null`), SQL tham số hóa qua whitelist cột từ SQLAlchemy `inspect`, ghi `RECON_AUDIT_LOG`, hỗ trợ `dry_run=True` (rollback, trả payload + SQL preview).
- Test viết trước: `tests/integration/test_df_save_service.py` (insert/update CORE+EXT, giữ key EXT cũ, field ẩn không ghi đè, immutable, chống SQL injection, dry-run không ghi DB).
- Kiểm tra: `uv run pytest tests/integration/test_df_save_service.py` → pass.

### Bước 6 — DynamicFormRenderer, Pattern-Matching Callbacks & `dynamic_form_modal` (Attach Form)
- Làm: Xây `app/dynamic_form/ids.py`, `app/dynamic_form/renderer.py` (`build_form`, `load_values`, hỗ trợ `extra_slots`), `app/dynamic_form/callbacks.py` (3 callback dùng chung: clientside rules, cascading LOV, generic save bắn `df-saved-signal`), và `app/ui/components/dynamic_form_modal.py` (component attach dạng Modal/Panel dùng chung). Đăng ký `callbacks.py` trong `app/ui/app.py`.
- Test viết trước: `tests/unit/test_df_renderer.py` (render đủ 8 kiểu dữ liệu, layout 12 cột, slot mở rộng, hiệu năng < 300ms cho 50 field, không trùng ID modal `-body`).
- Kiểm tra: `uv run pytest tests/unit/test_df_renderer.py` → pass.

### Bước 7 — Form Designer UI (3 cột Fluent Compact) + Modal Kiểm tra Attach Form
- Làm: Xây `app/dynamic_form/designer_state.py` (thao tác layout thuần Python: thêm/gỡ/di chuyển/đổi span/xóa dòng rỗng/đổi mã field), `app/ui/pages/form_designer.py` (route `/form-designer`, 3 cột: danh sách field | canvas 12 cột | panel thuộc tính giữ focus; thanh kiểm tra lỗi; Modal Phiên bản / Metadata JSON / Xem trước Dry-run; và Modal/Tab **Kiểm tra Attach Form** dùng chính `dynamic_form_modal` + `df-saved-signal`), cùng `app/ui/assets/form_designer_dnd.js` (kéo thả HTML5 thuần, không CDN).
- Test viết trước: `tests/unit/test_df_designer_state.py` và `tests/e2e/test_form_designer.py` (Playwright: mở `/form-designer`, thêm field, đổi span, publish, mở Modal Kiểm tra Attach Form, nhập dữ liệu, thấy rule ẩn/hiện chạy, bấm Lưu và nhận `df-saved-signal`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe test`, `uv run poe e2e` → xanh toàn bộ.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` xanh
- [ ] `uv run poe e2e` xanh với luồng Form Designer + Attach Form Modal
- [ ] `uv run poe security-check` đạt 6/6
- [ ] Gắn được form qua `build_form` / `dynamic_form_modal` trong chế độ kiểm tra, lưu/đọc lại đúng cả `CORE` và `EXT` mà không viết callback riêng cho field

### Data Model Impact
- [ ] Migration cập nhật (`0023_dynamic_form.py`).
- [ ] DB model cập nhật (`app/db/metadata.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị 3 bảng mới trong phân hệ phù hợp.
- [ ] Regression tests pass (`test_schema_inspector.py`, `test_schema_drift.py`, `test_page_data_model.py`).

## Câu hỏi mở
- Sau khi hoàn thành task 115 và kiểm tra ổn định cơ chế attach form, sẽ tạo task kế tiếp (116+) để gắn Dynamic Form vào từng page nghiệp vụ cụ thể nào trước (`/report-lovs` hay `/data-sources`).
