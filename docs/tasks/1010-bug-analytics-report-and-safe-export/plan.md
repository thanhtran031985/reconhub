# Implementation Plan — 1010-bug-analytics-report-and-safe-export

## Giả định đang dùng
1. **Nguồn dữ liệu báo cáo & ACL đồng nhất**: `get_bug_report_summary` và `/download/bug-report-export` đều sử dụng chung `repo_list_support_tickets` với bộ lọc quyền `viewer_user_id`, `viewer_username`, `is_admin` để số liệu KPI/biểu đồ và file xuất khớp nhau 100%, Operator/User thường chỉ xem/xuất phiếu thuộc phạm vi ACL.
2. **Định nghĩa hoàn thành & MTTR**: Theo `task.md`, phiếu hoàn thành gồm `STATUS in ("VERIFIED", "CLOSED")` (`completion_pct = 0.0` khi mẫu số `0`). MTTR (`avg_resolution_hours`) tính trung bình số giờ từ `CREATED_AT` tới `COMPLETED_AT` (fallback `UPDATED_AT` nếu phiếu cũ đã `VERIFIED`/`CLOSED` mà `COMPLETED_AT` trống), làm tròn 1 chữ số thập phân.
3. **Rule WorkHub BR-14**: Chỉ hiển thị phân bổ theo `STATUS`, `TEAM_CODE` (`OPS_SUPPORT_TEAM`), `PRIORITY`, `SOURCE_TYPE` và danh sách phiếu đang quá hạn — không chấm/xếp hạng KPI cá nhân nhân viên.

## Benchmark nội bộ & so sánh chuẩn ngành
- **Nội bộ ReconHub**: Tái sử dụng `kpi_card` (`app/ui/components/kpi_card.py`), `render_semantic_visual` (`app/ui/components/semantic_visuals.py` — Light/Dark Plotly sẵn chuẩn `test_dark_mode73.py`), `build_list_excel` (`app/engine/export_styles.py`), và pattern route download an toàn `Cache-Control: no-store` (`app/routes/file_routes.py`).

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn cho ReconHub |
|---|---|---|---|
| **Jira Service Management Reports** | Đo MTTR (Mean Time to Resolution) + SLA breach + phân nhóm theo team xử lý. | Cấu hình JQL series nặng, không mặc định chống CSV injection. | Chọn tính MTTR, Overdue count & breakdown theo `OPS_SUPPORT_TEAM` / `STATUS`. |
| **Linear Insights** | Biểu đồ mật độ cao theo trạng thái & team, tránh chấm điểm cá nhân (BR-14). | Không xuất Excel format Việt Nam / CSV UTF-8 BOM. | Kết hợp `render_semantic_visual` với `build_list_excel` + CSV UTF-8 BOM escape chuẩn OWASP. |

## Thiết kế tái sử dụng & tránh hardcode
- Đưa `sanitize_spreadsheet_cell(val)` (chống CSV/Excel formula injection theo OWASP: prefix `'` trước `=`, `+`, `-`, `@`, `\t`, `\r`) vào `app/engine/export_styles.py` để dùng chung trong `build_list_excel` và `app/engine/bug_export.py`.
- Tách hàm thuần `app/engine/bug_analytics.py` (`compute_bug_report_summary`) & `app/engine/bug_export.py` (`build_bug_report_csv`, `build_bug_report_excel`); nhãn trạng thái/team đọc động từ `STATUS_META` / `OPS_SUPPORT_TEAM`.

## Kiểm soát `ponytail-review` & Learning Memory
- Đã kiểm tra `search_lessons.py` → áp dụng `UI-013` (gắn feedback/loading indicator rõ ràng cho nút lọc & Export), `CAND-UI-004`/`005`, `test_dark_mode73.py` (không dùng hex trần trong page/component, giao cho `render_semantic_visual` / CSS tokens).
- Chống lỗ hổng CSV Injection (`TC22`), anti-IDOR route `/download/bug-report-export` (`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `limit` cap tối đa `MAX_BUG_EXPORT_ROWS = 10000`).

## Kế hoạch thực hiện
1. **Bước 1 — Analytics Engine, Formula-Safe Export & Download Route (TDD)**:
   - Bổ sung `sanitize_spreadsheet_cell` vào `app/engine/export_styles.py`.
   - Tạo `app/engine/bug_analytics.py` & `app/engine/bug_export.py`.
   - Thêm service `get_bug_report_summary`, `export_bug_report` trong `app/services/ops_incident.py` + route `GET /download/bug-report-export` trong `app/routes/file_routes.py`.
   - Viết & chạy TDD Red→Green `tests/unit/test_bug_analytics_export.py`.
2. **Bước 2 — Tab Báo cáo tiến độ trên `/ops-incidents` & Playwright E2E (TDD)**:
   - Tạo `render_bug_analytics_tab_panel` / `render_bug_analytics_content` trong `app/ui/components/ops_ticket_view.py` + CSS `.ops-rpt-*` ở `custom.css` dùng CSS token.
   - Gắn Tab thứ 3 `"Báo cáo tiến độ"` (`value="analytics"`) trên `/ops-incidents` với 4 `kpi_card`, bộ lọc Khoảng ngày + Team + Nguồn + Trạng thái, biểu đồ Donut Status & Bar Team (`render_semantic_visual`), danh sách Bug quá hạn (click dòng nhảy mở Detail Drawer), nút `Xuất CSV` & `Xuất Excel` kích hoạt tải `/download/bug-report-export`.
   - Viết & chạy `tests/e2e/test_bug_analytics_e2e.py` (kiểm tra lọc, tải `/download/bug-report-export` HTTP 200 UTF-8 BOM, click phiếu quá hạn mở chi tiết, Light/Dark & Scroll 2D ở `1440×900` & `1366×768`).
   - Nghiệm thu toàn bộ `typecheck`, `lint`, `security-check`, `memory-check`, `ponytail-review`, cập nhật checklist & `README.md` `✅`, merge vào `main`.
