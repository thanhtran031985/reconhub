# 25-reporting-execution – Report execution, pagination và history

- Mã: `TASK_25_REPORTING_EXECUTION`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Phụ thuộc: 24 - Nhánh: `feat/25-reporting-execution` Không tải toàn bộ dataset vào web process. - docs/specs/12_dynamic_reporting.md - docs/specs/12_dynamic_reporting_tables.md - docs/specs/12_dynamic_reporting_dataflow.md - designs/components/Screen16-DynamicReporting/preview.html - REPORT_RUN, bind/whitelist execution - Server-side count/page/filter/sort

# 25-reporting-execution – Report execution, pagination và history

- Phụ thuộc: 24
- Nhánh: `feat/25-reporting-execution`

## Mục tiêu
Không tải toàn bộ dataset vào web process.

## Đọc trước
- docs/specs/12_dynamic_reporting.md
- docs/specs/12_dynamic_reporting_tables.md
- docs/specs/12_dynamic_reporting_dataflow.md
- designs/components/Screen16-DynamicReporting/preview.html

## Phạm vi
- REPORT_RUN, bind/whitelist execution
- Server-side count/page/filter/sort
- Cancel/timeout/metrics
- History, preset, favorite, owner scope

## Quy trình
1. Dùng skill lam-task, đọc code hiện tại và lập Implementation Plan.
2. Viết test đỏ trước; không sửa ngoài phạm vi.
3. Làm từng bước, cập nhật progress.md, dừng chờ continue.
4. Chạy typecheck, lint, test; task UI thêm e2e; task nguồn/migration thêm Oracle qua VPN.

## Chấp nhận
- Mọi ca ưu tiên Cao trong test-checklist.md đạt.
- Không phá golden/reconcile/batch/permission hiện có.
- Không dùng dữ liệu giả trong production path.
