# Quyết định — 119-table-column-visibility

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-05 | Triển khai đồng bộ trên toàn bộ 8 màn hình hiện hữu (6 màn nhóm CẤU HÌNH + `/reports/<id>` + `/report-runs`) và đặt quy tắc + automated guard bắt buộc cho mọi màn hình dùng mẫu bảng này phát sinh trong tương lai | Người dùng xác nhận áp dụng cho tất cả các màn hình dạng này và ghi nhớ cho các màn hình phát sinh về sau | Cập nhật `UI-006`, `.agents/rules/ui-dash.md` và bổ sung test guard tự động |
| 2026-12-05 | Chốt tên nút là `Ẩn/hiện cột (k/N)` (nhóm `Cột trong bảng` đứng trước, `Cột mở rộng` đứng sau trong cả menu và thứ tự cột trên bảng) | Người dùng duyệt nhãn `Ẩn/hiện cột (k/N)` và quy tắc ưu tiên thứ tự | Thay nhãn cũ `Cột mở rộng (k/N)` trên toàn dự án |
| 2026-12-05 | Chuyển bảng `/report-runs` từ `dag.AgGrid` sang Tabulator Interactive Grid đồng bộ 100% với các trang còn lại (`/report-studio`, `/report-models`, `/templates`, `/batches`, `/reports/<id>`) | Người dùng yêu cầu bỏ AG Grid trên `/report-runs` và chuyển sang Tabulator giống các trang còn lại để giao diện, lọc cột và nút `Ẩn/hiện cột` hoạt động đồng nhất | Cập nhật `app/ui/pages/report_runs.py`, `app/ui/assets/report_runs_views.js` và các unit/E2E test của `/report-runs` |

## Câu hỏi còn mở
- Không còn câu hỏi mở.
