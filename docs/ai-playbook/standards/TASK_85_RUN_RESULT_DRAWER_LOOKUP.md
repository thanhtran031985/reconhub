# Task 85 — /runs/<id>: bấm dòng "Thiếu trong DB" không mở drawer + 2 Select trong drawer lấy từ lookup

- Mã: `TASK_85_RUN_RESULT_DRAWER_LOOKUP`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

1. Tab "Thiếu trong DB" (6.114 dòng): bấm vào 1 dòng không hiện drawer "Chi tiết nhóm đối soát", trong khi tab "Thiếu trong Excel" bấm vào mở drawer bình thường (ảnh 2: drawer mở cho nhóm 2026-07-23 16:57:54 | C26TBP0003038, THIẾU TRONG EXCEL). Yêu cầu: kiểm tra tại sao, nếu chưa có hoặc lỗi thì fix. 2. Trong drawer, 2 Select "Trạng thái đối soát" và "Nguyên nhân chênh lệch" có phải đang hardcode không? Yêu cầu: tạo 2 lookup code trong /lookups; 

# Task 85 — /runs/<id>: bấm dòng "Thiếu trong DB" không mở drawer + 2 Select trong drawer lấy từ lookup

## Báo cáo (user 12:34 13/11/2026, kèm 2 ảnh run #1040 "Doanh thu Vtos", BY_INVOICE_VTOS 2026-07)
1. Tab "Thiếu trong DB" (6.114 dòng): bấm vào 1 dòng không hiện drawer "Chi tiết nhóm đối soát", trong khi tab "Thiếu trong Excel" bấm vào mở drawer bình thường (ảnh 2: drawer mở cho nhóm 2026-07-23 16:57:54 | C26TBP0003038, THIẾU TRONG EXCEL). Yêu cầu: kiểm tra tại sao, nếu chưa có hoặc lỗi thì fix.
2. Trong drawer, 2 Select "Trạng thái đối soát" và "Nguyên nhân chênh lệch" có phải đang hardcode không? Yêu cầu: tạo 2 lookup code trong /lookups; nếu lookup code không có thì lấy dữ liệu hiện tại (fallback).

## Phân tích sơ bộ (parent đọc code trước khi giao — chưa kiểm chứng live)
- Trang: `app/ui/pages/run_result.py` (`/runs/<run_id>`), drawer = `dmc.Drawer#run-res-detail-drawer` ("Chi tiết nhóm đối soát", `render_detail_drawer` dòng 904), mở bởi `handle_row_click_open_drawer` (dòng 1765, Input `{"type": "run-res-row", "index": ALL}` n_clicks) → gọi `get_row_detail` (run_service.py:625) → `render_detail_drawer`. Mọi dòng trong lưới đều có id `run-res-row` như nhau (dòng 621) nên khác biệt phải nằm ở phía sau click: `get_row_detail` trả not-ok (callback `return False, dash.no_update` — im lặng, không mở drawer) hoặc `render_detail_drawer` ném lỗi.
- Nghi phạm chính chưa xác minh: với dòng MISSING_IN_DB, `get_row_detail` đọc dòng Excel gốc (`EXCEL_ROW_NOS` có dữ liệu, khác MISSING_IN_EXCEL là rỗng) hoặc `render_detail_drawer` vẽ các section theo hình dạng dữ liệu thiếu DB (DB_JSON null, `excel_raw` có dòng, `db_json` rỗng). CẦN repro Playwright để chốt nguyên nhân đúng trước khi sửa.
- Select "Trạng thái đối soát": HARDCODE thật — 4 option OPEN/IN_PROGRESS/ACCEPTED/RESOLVED viết cứng trong `render_detail_drawer` (~dòng 1000).
- Select "Nguyên nhân chênh lệch": KHÔNG hardcode mà đọc `list_reasons` (issue.py:60) từ bảng riêng `RECON_ISSUE_REASON` (+ seed `DEFAULT_ISSUE_REASONS` 6 mã) — không phải từ hệ lookup.
- Dữ liệu lookup ĐÃ CÓ SẴN trùng khớp: `ensure_default_lookup_data` (lookup.py:62) seed 2 loại hệ thống ISSUE_STATUS (4 mã OPEN/IN_PROGRESS/ACCEPTED/RESOLVED, nhãn y hệt drawer hiện tại) + ISSUE_REASON (6 mã ROUNDING/TIMING/SYSTEM_BUG/DATA_INPUT/POLICY_EXCEPTION/OTHER, nhãn y hệt `DEFAULT_ISSUE_REASONS`). Ảnh /lookups của user cũng cho thấy 2 loại này (4 và 6 giá trị). Việc cần làm là NỐI drawer sang đọc lookup, không cần tạo dữ liệu mới.
- Lưu ý tích hợp: `upsert_issue_for_row` (issue.py:334) KHÔNG validate reason_code với `RECON_ISSUE_REASON` (chỉ ghi thẳng) nên mã lý do mới thêm ở /lookups vẫn lưu được; nhưng nhãn hiển thị ở lưới lấy qua outerjoin `RECON_ISSUE_REASON` — mã chỉ có trong lookup thì nhãn ra sao cần kiểm tra và chọn cách fallback nhỏ nhất.
