# Tiến độ — 117-dynamic-form-cau-hinh

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Hạ tầng DFF dùng chung, Migration `0025`, Seeds 9 Entity & Form Designer | ✅ | 2026-12-05 | |
| 2 | Tích hợp DFF cho nhóm Master–Detail / Studio & Bảng danh sách CẤU HÌNH | ✅ | 2026-12-05 | |
| 3 | Rà soát chất lượng, Bảo mật & Kiểm thử E2E Playwright | ✅ | 2026-12-05 | |

## Nhật ký
- 2026-12-05: Hoàn thành Bước 1 — thêm `EXT_ATTRS` (`Text`, nullable) vào 8 bảng `CẤU HÌNH` (`RECON_DATA_SOURCE`, `RECON_TEMPLATE`, `RECON_BATCH_DEF`, `RECON_LOOKUP_TYPE`, `RECON_LOOKUP_CODE`, `RECON_REPORT`, `RECON_MAIL_TEMPLATE`, `RECON_RPT_MODEL`) kèm migration `0025_cau_hinh_ext_attrs.py` idempotent, đồng bộ Data Model Explorer (`105` events, `drift = 0`), xây dựng `seeds.py` data-driven cho đủ 9 entity, `dff_service.py` (O(N) LOV enrichment, PK đơn & composite `TYPE::CODE`, RBAC + che `PASSWORD_ENC`), `dff_tab.py`, `dff_modal.py`, `00_tabulator_dff_ext.js`, và nâng cấp `/form-designer` (`?entity=` & `show_in_list` + badge `Bảng`).
- 2026-12-05: Hoàn thành Bước 2 — gắn DFF đồng bộ trên toàn bộ 8 màn hình nhóm `CẤU HÌNH`:
  - **Master–Detail / Studio (Tab "Thông tin mở rộng")**: `/lookups` (`LOOKUP_TYPE`), `/mail-template-studio` (`MAIL_TEMPLATE`, lưu chung với bản nháp hoặc lưu riêng trên tab), `/report-lovs` (`LOV` cập nhật link `/form-designer?entity=LOV` và dùng chung `extract_df_inputs_to_dict`).
  - **Bảng danh sách / Tabulator (Cột xem nhanh `show_in_list` + Modal DFF 1-click)**: `/templates` (`TEMPLATE`), `/batches` (`BATCH_DEF`), `/data-sources` (`DATA_SOURCE`), `/lookups` (`LOOKUP_CODE` khóa kép `TYPE::CODE`), `/report-models` (`REPORT_MODEL`), `/report-studio` (`REPORT_STUDIO`).
  - Bổ sung 3 bộ unit test chuyên biệt: `tests/unit/test_dff_tab_pages.py`, `tests/unit/test_dff_recon_tables.py`, `tests/unit/test_dff_report_tables.py`.
- 2026-12-05: Hoàn thành Bước 3 — xây dựng bộ kiểm thử Playwright E2E `tests/e2e/test_cau_hinh_dff_e2e.py` trên Chromium thực tế (`1440×900` light/dark & `1366×768`, 0 lỗi console/HTTP) và thực hiện `ponytail-review` toàn diện, xử lý triệt để cả 8 hạng mục gia cố (`Verdict: Ship.`):
  1. Đóng lỗ hổng giả mạo `df-meta` (`ext_only=False` / `use_draft=True`) trong `callbacks.py` & `save_record` (`save_service.py`), đảm bảo `VIEWER`/`OPERATOR` không thể ghi đè `TEMPLATE`/`BATCH_DEF` và `TEMPLATE_OWNER` không thể ghi đè cột `CORE`.
  2. Escape XSS `self.escapeHtml(...)` trên tiêu đề cột `title:` trong `00_tabulator_dff_ext.js` và tự chèn cột `ext__*` trước cột `actions` cuối bảng.
  3. Hỗ trợ kiểu khóa chính `ORACLE.NUMBER(19, 0)` (`Numeric(scale=0)`) và chặn nghiêm ngặt `record_id` phi số/boolean với thông báo tiếng Việt sạch.
  4. Ưu tiên tra cứu `Table` từ `app.db.metadata.metadata.tables` (0 truy vấn catalog qua VPN Oracle) và gộp đọc + kiểm tra + cập nhật + ghi `RECON_AUDIT_LOG` vào 1 giao dịch `engine.begin()` nguyên tử trong `save_record_ext_only`.
  5. Tách trigger làm mới tab `LOOKUP_TYPE` khỏi `lookups-refresh-store` trên `/lookups` để bảo toàn dữ liệu đang gõ khi lưu `LOOKUP_CODE`.
  6. Giữ độ rộng `95px` cho cột `actions` của `batches_tabulator.js` khi khôi phục Saved View từ `localStorage`.
  7. Khử trùng lặp `-67` dòng code qua `extract_df_inputs_to_dict` (`ids.py`), `parse_ext_json`, `get_dff_fingerprint_meta`, và `row_action_trigger_id` (`dff_modal.py`).
  8. Thêm guard `self.table.element.isConnected` trước `redraw(true)` trên cả 4 file `*_tabulator.js`, tách hàng seed `4×3` thành `2×6`, và gắn `_hidden_code_pagination()` trên `/lookups` (0 cảnh báo `CAND-UI-005`).
- 2026-12-05: Hoàn thành tinh chỉnh UX Vòng 2 theo phản hồi duyệt thực tế của người dùng (`ponytail-review` `Verdict: Ship.`, `Must fix = 0`, `Should fix = 0`):
  - Tách cột `Mở rộng` độc lập (`field: "dff_open"` trên cả 4 bảng Tabulator và `dmc.TableTh("Mở rộng")` trên `/data-sources`, `/lookups`), loại bỏ hoàn toàn icon/mục DFF khỏi cột `Thao tác` và menu `...`.
  - Làm giàu toàn bộ 100% trường `EXT` đã phát hành (`get_all_published_ext_columns`, `enrich_rows_with_ext_columns`) kèm bộ chọn `Cột mở rộng (k/N)` bật/tắt tức thì lúc chạy lưu `localStorage` (`mountExtColumnPicker` cho Tabulator, `dff_table_column_picker` an toàn `CAND-UI-005` cho `dmc.Table`, hỗ trợ `Khôi phục gốc` về `default_visible`), trong khi Modal luôn hiển thị đủ 100% trường `EXT`.
  - Nâng cấp `/form-designer`: trường `EXT` mới mặc định bật `Mặc định hiện cột trên bảng` (`dmc.Switch`) và cho phép gạt trực tiếp cả khi đang `PUBLISHED` (`repository.update_field_show_in_list`); ẩn tiêu đề section `SEC_GENERAL` / `Ngữ cảnh ...` trong Modal/Tab người dùng cuối (`show_title=False`).
  - Tích hợp tự động `ponytail-review` vào `lam-task`, `dong-task`, `AGENTS.md` và ghi nhận bài học tái sử dụng mới vào Project Learning Memory: `New lesson created: UI-006.` (`docs/ai-memory/lessons/UI-006-dff-table-standalone-column-and-runtime-picker.md`).
- 2026-12-05: Toàn bộ cổng kiểm tra đạt 100%: `typecheck` (`0 issues in 227 files` + strict `mypy tests/e2e/test_cau_hinh_dff_e2e.py`), `lint` (`All checks passed!`), `security-check` (`6/6`), `schema-introspect --check` (`0 drift`), `memory-check` (`0 warnings`), và `23/23` bài test trong bộ DFF unit + Playwright E2E (`test_dff_core_shared.py`, `test_dff_tab_pages.py`, `test_dff_recon_tables.py`, `test_dff_report_tables.py`, `test_form_designer.py`, `test_shared_lov_e2e.py`, `test_cau_hinh_dff_e2e.py`) xanh toàn bộ.
