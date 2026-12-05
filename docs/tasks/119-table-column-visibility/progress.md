# Tiến độ — 119-table-column-visibility

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Nâng cấp bộ chọn `Ẩn/hiện cột` dùng chung cho Tabulator, AG Grid & `dmc.Table` | ✅ | 2026-12-05 |  |
| 2 | Tích hợp đồng bộ trên tất cả các màn hình có chức năng ẩn/hiện cột | ✅ | 2026-12-05 |  |
| 3 | Kiểm thử E2E Playwright, cập nhật AI Memory `UI-006` & đóng cổng chất lượng | ✅ | 2026-12-05 |  |

## Nhật ký
- **2026-12-05**: Khởi tạo task `119-table-column-visibility`, phân tích hiện trạng và lập kế hoạch chờ duyệt.
- **2026-12-05 (Bước 1)**: Hoàn thành nâng cấp `app/ui/components/dff_column_picker.py`, `app/ui/assets/00_tabulator_shared.js`, `app/ui/assets/00_tabulator_dff_ext.js` theo TDD (`17/17` unit & JS tests PASS).
- **2026-12-05 (Bước 2)**: Tích hợp nút `Ẩn/hiện cột (k/N)` và ưu tiên thứ tự cột bảng trước — cột mở rộng sau trên đủ 8 màn hình (`/report-studio`, `/report-models`, `/templates`, `/batches`, `/data-sources`, `/lookups`, `/reports/<id>`, `/report-runs`) kèm automated guard cho màn hình tương lai (`53/53` tests PASS).
- **2026-12-05 (Bổ sung theo góp ý live test)**: Bỏ hoàn toàn `dag.AgGrid` trên `/report-runs` và chuyển sang Tabulator Interactive Grid đồng bộ 100% với các trang còn lại (`report_runs.py` + `report_runs_views.js`), đưa `.tab-floating-menu*` lên `custom.css` toàn cục; cập nhật bộ test `/report-runs` (`110/110` PASS).
- **2026-12-05 (Bước 3 & Đóng cổng chất lượng)**: Cập nhật bài học `UI-006`, quy tắc `.agents/rules/ui-dash.md`, bộ Playwright E2E (`test_cau_hinh_dff_e2e.py`, `test_e2e_screens.py` 15/15, `test_model_studio_e2e.py` PASS), toàn bộ cổng tĩnh (`typecheck`, `lint`, `security-check`, `schema-introspect --check`, `memory-check`) và `test-engine` (`2,696 passed`) xanh 100%; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.`.
