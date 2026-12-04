# Checklist kiểm thử — 116-dynamic-form-report-lovs

Mục đích: Theo dõi danh sách test case chức năng, giao diện, hồi quy và bảo mật khi gắn Dynamic Form vào `/report-lovs`.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `0024_shared_lov_ext_attrs.py` & `schema-introspect` | Bảng `RECON_RPT_SHARED_LOV` có cột `EXT_ATTRS`, chạy lại idempotent, `drift = 0` | ✅ |
| **TC-FN-02** | Nguồn LOV hệ thống (`__SYS_LOV_TYPES__`, `__SYS_DATA_SOURCES__`, `__SYS_LOOKUP_TYPES__`) & seed `LOV` | Trả đúng danh sách tùy chọn theo quyền và trạng thái active | ✅ |
| **TC-FN-03** | Lưu tạo mới & cập nhật Shared LOV qua Dynamic Form (`CORE + EXT_ATTRS`) | Ghi đúng cột `CORE` + JSON merge `EXT_ATTRS`, giữ key ẩn/cũ, kiểm `sql_guard`, xóa cache SQL LOV, ghi `RECON_AUDIT_LOG` | ✅ |
| **TC-FN-04** | Fallback khi `LOV` chưa Publish hoặc chuyển về Draft | `/report-lovs` hiển thị và lưu bình thường qua form mặc định | ✅ |
| **TC-FN-05** | Kiểm tra cấu hình `validate_config` chống va chạm `EXT` / `CORE` và `SYSTEM_LOV_CODES` | Trả lỗi `EXT_COLUMN_COLLISION` khi `EXT` trùng tên cột vật lý (`DESCRIPTION`, `CODE`), `EXT_HAS_COLUMN_NAME` khi `EXT` có `column_name`, và `LOV_INACTIVE` với mã `__SYS_FAKE__` | ✅ |
| **TC-FN-06** | Đồng bộ hồi phục `ensure_lov_entity_seed` trên Draft bị lệch `CORE` | Khôi phục `DESCRIPTION` về `CORE` + `TEXTAREA` + `required=False`, giữ nguyên các trường `EXT` tùy biến và layout đã gắn, không tự động `publish` | ✅ |
| **TC-FN-07** | Tương thích seam `get_db_engine` / `get_recon_engine` với test tích hợp Task 115 | `tests/integration/test_df_repository.py` và `tests/integration/test_df_save_service.py` chạy qua engine monkeypatch đúng | ✅ |
| **TC-FN-08** | Gia cố Gate 2: xóa trắng `NumberInput` (`""`), đồng bộ đủ 11 `Input` `CORE`, `normalize_lov_core_context` & từ chối LOV rỗng trong `save_record` | `_parse_optional_int("")` trả `None` không lỗi `ValueError`; `handle_sync_ext_context_rules` kích hoạt trên cả 11 `Input` `CORE`; đổi `LOV_TYPE` sang `STATIC` xóa ngữ cảnh `DATA_SOURCE_ID` làm ẩn trường `EXT` phụ thuộc; `_lov_allowed_values` trong `save_record` từ chối giá trị sai khi LOV rỗng `[]` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Tách lớp DFF trên `/report-lovs` khi `LOV` đã Publish | Tab **"Cấu hình LOV"** giữ nguyên 100% form chuẩn; tab **"Thông tin mở rộng"** chỉ hiện khi có `>= 1` trường `EXT` hợp lệ, không bao giờ rò rỉ `DESCRIPTION` (`Mô tả *`) hay cột `CORE` nào dù snapshot cũ bị lệch | ✅ |
| **TC-UI-02** | Đồng bộ ngữ cảnh 11 trường `CORE` & rule `visible_when` + slot **Kiểm tra SQL** | Đổi `LOV_TYPE`, `IS_ACTIVE`, `DESCRIPTION`, `DATA_SOURCE_ID`, `LOOKUP_TYPE`… cập nhật `df-meta` (giữ nguyên các key `CORE` khác) và ẩn/hiện đúng trường `EXT`; nút Kiểm tra SQL hiển thị bảng xem trước; lưu thành công xóa sạch `df-error` | ✅ |
| **TC-UI-03** | Không vi phạm static Input ID (`CAND-UI-005`) & không import chéo page (`UI-001`) | Mở `/report-lovs` ở cả 2 chế độ (Published / Draft) 0 lỗi console `ReferenceError` | ✅ |
| **TC-UI-04** | `/form-designer` chế độ DFF cho `LOV` & Dry-run Preview 2 tab | Palette/Canvas đánh dấu khóa `CORE · Form chuẩn`; Modal Preview chia 2 tab **"Thông tin mở rộng (DFF)"** (hiện cảnh báo rõ khi 0 trường `EXT`) và **"Ngữ cảnh Form chuẩn (CORE)"** | ✅ |
| **TC-UI-05** | Xác minh `data/recon_app.db` (`LOV v4`) trên `/report-lovs` và `/form-designer` | `RECON_DF_LAYOUT` có `VERSION=4` (`PUBLISHED`) gồm 11 trường `CORE`, `0` trường `EXT`; `/report-lovs` không hiện tab **"Thông tin mở rộng"** hay `Mô tả *` bên trong | ✅ |

---

## 3. Kiểm thử hồi quy & Bảo mật (Regression & Security)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` | 0 lỗi `mypy` và `ruff` | ✅ |
| **TC-REG-02** | `uv run pytest tests/unit/test_shared_lov_dynamic_form.py tests/unit/test_shared_lov.py tests/unit/test_report_lovs_ui.py tests/unit/test_page_registry_guard.py` | 100% pass (19/19 test trong `test_shared_lov_dynamic_form.py`, gồm hồi quy DFF, `validate_config`, `ensure_lov_entity_seed`, `extract_ext_form_spec`, ngữ cảnh 11 `CORE`, RBAC, khóa trường, Gate 2 hardening) | ✅ |
| **TC-REG-03** | `uv run pytest tests/e2e/test_shared_lov_e2e.py tests/e2e/test_form_designer.py` | E2E Shared LOV + Dynamic Form (2 tab Preview, không rò rỉ `DESCRIPTION`, Unpublish fallback) xanh | ✅ |
| **TC-SEC-01** | `uv run poe security-check` & `uv run poe schema-introspect --check` | 6/6 kiểm tra bảo mật tự động ĐẠT, schema drift = 0 | ✅ |
| **TC-SEC-02** | Kiểm tra RBAC (`is_admin`) trên `form_designer.py` & chống lách validate `/report-lovs` | Non-admin (`VIEWER`, `TEMPLATE_OWNER`) bị chặn (`PreventUpdate`/từ chối) ở mọi callback `/form-designer`; khóa `field_code`/`storage`/`column_name` server-side sau `unpublish()`; `handle_lov_save` bắt buộc validate `EXT` ngay cả khi `df_input_ids=[]`; bảo toàn giá trị `readonly`/`immutable_on_edit` khi xét rule; từ chối giá trị sai khi `LOV`/`MULTI_LOV` rỗng `[]` | ✅ |
