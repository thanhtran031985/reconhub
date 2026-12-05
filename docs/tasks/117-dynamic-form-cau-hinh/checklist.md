# Checklist kiểm thử — 117-dynamic-form-cau-hinh

Mục đích: Theo dõi danh sách test case chức năng, giao diện, hiệu năng O(N), hồi quy và bảo mật khi mở rộng Dynamic Form (DFF) cho toàn bộ nhóm `CẤU HÌNH`.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `0025_cau_hinh_ext_attrs.py` & `schema-introspect` | 8 bảng cấu hình mới có cột `EXT_ATTRS`, chạy idempotent, `drift = 0` | ✅ |
| **TC-FN-02** | Seed tự động 9 entity DFF (`LOV`, `TEMPLATE`, `BATCH_DEF`, `DATA_SOURCE`, `LOOKUP_TYPE`, `LOOKUP_CODE`, `REPORT_MODEL`, `REPORT_STUDIO`, `MAIL_TEMPLATE`) | Đủ trường `CORE` chuẩn (bố cục `2×6` gọn thoáng), `DATA_SOURCE` tuyệt đối không chứa `PASSWORD_ENC`, tương thích ngược `ensure_lov_entity_seed` | ✅ |
| **TC-FN-03** | `dff_service.save_record_ext_only` với PK đơn (`ID`, `LOOKUP_TYPE`), Oracle `NUMBER(19, 0)` và PK kép (`LOOKUP_CODE` `"TYPE::CODE"`) | Giao dịch `engine.begin()` nguyên tử, kiểm quyền RBAC chuẩn, đánh giá `visible_when`/`readonly_when`, JSON merge giữ key ẩn/cũ, từ chối sạch PK sai định dạng, ghi `RECON_AUDIT_LOG` không lộ `PASSWORD_ENC` | ✅ |
| **TC-FN-04** | `enrich_rows_with_ext_columns` định dạng cột `show_in_list` theo đúng thứ tự Canvas | Phân giải nhãn `LOV`/`MULTI_LOV` 1 lần/lov_code (0 N+1), định dạng `BOOL` theo `bool_pair` và `DATE` `dd/mm/yyyy` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | `/form-designer?entity=<CODE>` & Switch `Mặc định hiện cột trên bảng` (`show_in_list`) | Tự chọn đúng entity từ URL query, trường `EXT` mới mặc định bật `show_in_list=True`, gạt trực tiếp được cả khi đang `PUBLISHED` (`update_field_show_in_list`) và hiện badge `Bảng` trên Palette/Canvas | ✅ |
| **TC-UI-02** | Nhóm Tab (`/lookups` `LOOKUP_TYPE`, `/mail-template-studio`, `/report-lovs`) | Hiện tab `Thông tin mở rộng` kèm badge đếm số trường có giá trị, không hiện tiêu đề thừa `Ngữ cảnh ...`, lưu `LOOKUP_CODE` không xóa nội dung đang gõ ở tab `LOOKUP_TYPE` | ✅ |
| **TC-UI-03** | Nhóm Bảng/Tabulator (`/templates`, `/batches`, `/data-sources`, `/lookups` `LOOKUP_CODE`, `/report-models`, `/report-studio`) | Tách riêng cột `Mở rộng` độc lập (0 nút DFF trong `Thao tác`/`...`), bộ chọn `Cột mở rộng (k/N)` bật/tắt tức thì mọi trường `EXT` (`localStorage` + `Khôi phục gốc`), Modal luôn dựng đủ 100% trường `EXT` | ✅ |
| **TC-UI-04** | E2E Playwright `tests/e2e/test_cau_hinh_dff_e2e.py` (`1440×900` light/dark & `1366×768`) | Kiểm chứng cột `Mở rộng` độc lập, `Cột mở rộng (k/N)`, Switch `Mặc định hiện cột trên bảng` khi `PUBLISHED`, Modal/Tab gọn sạch trên trình duyệt thật đạt 0 lỗi console/page/HTTP | ✅ |

---

## 3. Kiểm thử hồi quy & Bảo mật (Regression & Security)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe typecheck` & `uv run poe lint` | 0 lỗi `mypy` (`227` file) và `ruff` | ✅ |
| **TC-REG-02** | `uv run pytest tests/unit/test_page_registry_guard.py` + `340` bài test hồi quy liên quan | 0 cross-page import (`UI-001`), 0 `-body` trong `dmc.Modal` (`CAND-UI-004`), 0 cảnh báo input động (`CAND-UI-005`), 100% pass | ✅ |
| **TC-SEC-01** | `uv run poe security-check` & `uv run poe schema-introspect --check` & `uv run poe memory-check` | Bảo mật đạt 6/6, không lộ `PASSWORD_ENC`, chống giả mạo `df-meta` client State, schema drift = 0 | ✅ |
