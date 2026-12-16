# Task 110 — Thiết kế lại /report-models và /report-studio giống /templates (Tabulator)

- Mã: `TASK_110_REPORT_CENTERS_TABULATOR`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Thiết kế lại 2 trang Center `/report-models` và `/report-studio` giống trang `/templates`: đổi lưới từ AG Grid sang Tabulator kiểu Oracle APEX. - **Làm:** 2 trang Center `/report-models` (Model Center) và `/report-studio` (Report Studio Center) — chỉ phần danh sách. - **Không làm:** Designer `/report-studio/<id>`, Model Studio

# Task 110 — Thiết kế lại /report-models và /report-studio giống /templates (Tabulator)

## Yêu cầu (user duyệt 01/12/2026)

Thiết kế lại 2 trang Center `/report-models` và `/report-studio` giống trang
`/templates`: đổi lưới từ AG Grid sang Tabulator kiểu Oracle APEX.

## Phạm vi

- **Làm:** 2 trang Center `/report-models` (Model Center) và `/report-studio`
  (Report Studio Center) — chỉ phần danh sách.
- **Không làm:** Designer `/report-studio/<id>`, Model Studio
  `/report-models/<id>`, Viewer `/reports/...`, phân quyền/menu, schema/migration.

## Giữ nguyên

- Các cột và action hiện có của mỗi trang (Mở Studio/Designer, Nhân bản,
  Impact, Lưu trữ, Phát hành) và service/callback lọc.
- Import JSON của `/templates` KHÔNG mang sang (riêng template).

## Giống /templates ở những điểm nào

1. Lưới Tabulator (Oracle APEX Interactive Grid) thay AG Grid.
2. Thanh Saved Views (`saved_view_toolbar`): Lưu vị trí cột / Lưu thành View
   mới / Đặt mặc định / Khôi phục gốc / Xóa View (lưu localStorage, không
   cần migration).
3. Header có nút Làm mới + menu "Xuất danh sách" (Excel/Word/PDF/Email) +
   nút chính (Tạo mô hình / Tạo báo cáo).
4. Lọc trong header từng cột của lưới (thay ô tìm kiếm chung + Select ở
   command bar); command bar bỏ.
5. Cột Thao tác dạng menu nổi (nút ⋯) như /templates, thay dãy nút dài.

## Kiểm chứng

- Unit + e2e (Playwright) cho cả 2 trang, live check so sánh trực quan 3 trang
  ở 1440×900 và 1366×768.
- Typecheck + lint + security-check + schema-introspect --check sạch;
  full suite không hồi quy so với baseline.
