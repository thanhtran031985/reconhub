# 1010-bug-analytics-report-and-safe-export — Dashboard KPI & Báo cáo Tiến độ Fix Bug theo Team + Xuất CSV/Excel an toàn

- Mã: `TASK_1010_BUG_ANALYTICS_REPORT_AND_SAFE_EXPORT`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 2 (Bước 2/2) - Phụ thuộc: 1006, 1008, 1009 - Nhánh git: `feat/1010-bug-analytics-report-and-safe-export` Cung cấp **Dashboard KPI & Báo cáo vận hành luồng Bug** (học theo WorkHub S11 + nâng tầm với dữ liệu Team & MTTR của ReconHub) để Quản trị và Team Lead nắm tỷ lệ hoàn thành, lượng lỗi quá hạn, thời gian xử lý trung bình (MTTR), phân bổ lỗi theo Team `OPS_SUPPORT

# 1010-bug-analytics-report-and-safe-export — Dashboard KPI & Báo cáo Tiến độ Fix Bug theo Team + Xuất CSV/Excel an toàn

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Nâng cấp Luồng Bug & Giao việc Giai đoạn 2 (Bước 2/2)
- Phụ thuộc: 1006, 1008, 1009
- Nhánh git: `feat/1010-bug-analytics-report-and-safe-export`

## Mục tiêu
Cung cấp **Dashboard KPI & Báo cáo vận hành luồng Bug** (học theo WorkHub S11 + nâng tầm với dữ liệu Team & MTTR của ReconHub) để Quản trị và Team Lead nắm tỷ lệ hoàn thành, lượng lỗi quá hạn, thời gian xử lý trung bình (MTTR), phân bổ lỗi theo Team `OPS_SUPPORT_TEAM` / Nguồn (`USER_REPORT` vs `FROM_EVENT_LOG`), và xuất báo cáo Excel/CSV **chống CSV Formula Injection** (`=`, `+`, `-`, `@`).

## Phạm vi
- **`app/engine/bug_analytics.py` & `app/engine/bug_export.py` (hàm thuần)**:
  - Tổng hợp KPI từ tập phiếu đã qua ACL: `total`, `completed_cnt` (`VERIFIED`/`CLOSED`), `completion_pct` (`0%` khi mẫu số = `0`), `overdue_cnt`, `avg_resolution_hours` (MTTR tính từ `CREATED_AT` tới `COMPLETED_AT`), phân bổ theo `STATUS`, theo `TEAM_CODE` (đọc danh mục động `OPS_SUPPORT_TEAM`), theo `PRIORITY`, và top phiếu đang quá hạn.
  - Xuất CSV UTF-8 BOM (`\ufeff`) & Excel `.xlsx` dùng chung format style `app/engine/export_styles.py`, escape mọi ô bắt đầu bằng `=`, `+`, `-`, `@`, `\t`, `\r` (prefix `'`), giới hạn tối đa configurable (mặc định 10.000 dòng) qua `GET /download/bug-report-export` (`Cache-Control: no-store`, anti-IDOR / menu check).
- **Giao diện Tab Báo cáo & Dashboard (`app/ui/pages/ops_incidents.py` — Tab `Báo cáo tiến độ`)**:
  - 4 thẻ `kpi_card` chuẩn Fluent (`Tổng phiếu`, `Đã nghiệm thu`, `Tỷ lệ hoàn thành %`, `Đang quá hạn` + MTTR).
  - Bộ lọc server-side: Khoảng ngày (`DUE_DATE` hoặc `CREATED_AT`), `Team`, `Loại nguồn`, `Trạng thái`, nút `Xuất CSV`, nút `Xuất Excel`.
  - Biểu đồ Plotly nhẹ tuân thủ Light/Dark theme (`app/ui/components/semantic_visuals.py` theme helper) hiển thị phân bổ theo Trạng thái & theo Team + Danh sách Bug quá hạn click mở Detail phiếu ngay.
  - Quy tắc WorkHub BR-14: chỉ báo cáo tiến độ quy trình/Team, không xếp hạng/chấm KPI cá nhân nhân viên.
- **Tests**:
  - `tests/unit/test_bug_analytics_export.py`: kiểm thử `completion_pct` mẫu số 0, đối soát tổng KPI với SQL, ACL scope cho User vs Admin, escape CSV formula injection (`=CMD(...)`, `+1`, `-1`, `@SUM`) & Excel `.xlsx`.
  - `tests/e2e/test_bug_analytics_e2e.py`: Playwright test lọc khoảng ngày/Team, click phiếu quá hạn mở Detail, tải thật endpoint `/download/bug-report-export` status 200 & nội dung UTF-8 BOM, Scroll 2D Light/Dark.

## Ngoài phạm vi
- Không xây dựng module đánh giá KPI nhân sự cá nhân hay công việc định kỳ không liên quan bug.

## Thiết kế
- `designs/tokens.json`, `app/ui/components/kpi_card.py`, `app/ui/components/semantic_visuals.py`, `app/engine/export_styles.py`.

## Spec liên quan
- WorkHub P0 mục 1.2 (BR-14 không chấm KPI cá nhân), mục 8 (`S11. Reports`), `TC22` (CSV formula injection escape).

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/components/kpi_card.py`, `app/engine/report_center_export.py` & `app/engine/user_export.py` (xuất `.xlsx` an toàn), `app/routes/file_routes.py` (`no-store`).
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Jira Service Management Reports** | Đo MTTR (Time to Resolution), SLA met vs breached, phân tích theo nhóm hỗ trợ. | Cấu hình JQL series phức tạp, thiếu bảo vệ CSV formula mặc định ở plugin ngoài. | Chọn metric `MTTR`, `Overdue count`, phân bổ theo Team `OPS_SUPPORT_TEAM` với query SQLAlchemy Core gọn. |
| **Linear Insights** | Biểu đồ mật độ cao theo trạng thái & chu kỳ, không biến thành công cụ chấm điểm cá nhân. | Đóng gói SaaS, không xuất trực tiếp Excel tiếng Việt chuẩn kế toán/vận hành. | Dùng `export_styles.py` xuất cả `.xlsx` và CSV UTF-8 BOM escape `=,+,-,@`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Thành phần tách dùng chung cho module khác: hàm `sanitize_spreadsheet_cell(val)` (chống CSV/Excel formula injection) tách vào `app/engine/export_styles.py` để mọi module export (`report_center`, `user_export`, `ai_analyst_export`, `bug_export`) dùng chung; nhãn Team lấy động từ `OPS_SUPPORT_TEAM`.
  - Điểm buộc hardcode (nếu có) & lý do: tập ký tự prefix nguy hiểm OWASP CSV injection (`=`, `+`, `-`, `@`, `\t`, `\r`).

## Quyết định kiến trúc
1. Dùng `sanitize_spreadsheet_cell` chuẩn OWASP khi xuất cả CSV lẫn Excel và luôn tính tổng từ dữ liệu đã qua ACL cùng giao diện (không rò rỉ dữ liệu ngoài quyền khi lọc).
2. Tái sử dụng `kpi_card` và bảng màu biểu đồ Light/Dark đã đạt chuẩn `test_dark_mode73.py` ở `semantic_visuals.py`.

## Các bước
### Bước 1 — Pure Analytics Engine & Formula-Safe Export + Route (TDD)
- Làm: Thêm `sanitize_spreadsheet_cell` dùng chung; viết `app/engine/bug_analytics.py`, `app/engine/bug_export.py`, service `get_bug_report_summary` / `export_bug_report`, route `/download/bug-report-export`.
- Test viết trước: `tests/unit/test_bug_analytics_export.py` (đối soát SQL counts, MTTR, ACL scope, `TC22` CSV injection `=SUM(...)`, download route HTTP 200/403).
- Kiểm tra: `uv run pytest tests/unit/test_bug_analytics_export.py -q` → xanh.

### Bước 2 — Tab Báo cáo tiến độ trên `/ops-incidents` & Playwright E2E (TDD)
- Làm: Dựng Tab **Báo cáo tiến độ** (4 KPI cards, biểu đồ phân bổ Trạng thái & Team, danh sách Bug quá hạn click mở Detail, nút Export CSV/Excel).
- Test viết trước: `tests/e2e/test_bug_analytics_e2e.py` (bấm 100% action filter/export/click overdue row + kiểm tra rAF `< 1500ms` + Scroll 2D `1440×900` Light/Dark & `1366×768`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `test_dark_mode73.py`, E2E xanh 100%.

## Chấp nhận khi
- [ ] Số liệu KPI khớp 100% SQL theo đúng ACL scope; `completion_pct = 0` khi tổng = 0.
- [ ] Xuất CSV (UTF-8 BOM) & Excel escape sạch mọi payload bắt đầu bằng `=`, `+`, `-`, `@`.
- [ ] Tab Báo cáo hiển thị sạch ở cả Light/Dark Mode `1440×900` & `1366×768`, pass toàn bộ static & security gates.

### Data Model Impact
- [x] Task không thay đổi database schema.

## Câu hỏi mở
- Không có.
