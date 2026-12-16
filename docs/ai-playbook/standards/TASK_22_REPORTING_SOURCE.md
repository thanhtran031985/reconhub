# 22-reporting-source – Nguồn dữ liệu CUSTOM_SQL / VIEW / TABLE

- Mã: `TASK_22_REPORTING_SOURCE`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Phụ thuộc: 21 - Nhánh: `feat/22-reporting-source` Cả ba loại nguồn phải hoạt động ngay. - docs/specs/12_dynamic_reporting.md - docs/specs/12_dynamic_reporting_tables.md - docs/specs/12_dynamic_reporting_dataflow.md - designs/components/Screen16-DynamicReporting/preview.html - SQL validator SELECT-only và bind discovery - Oracle metadata discovery

# 22-reporting-source – Nguồn dữ liệu CUSTOM_SQL / VIEW / TABLE

- Phụ thuộc: 21
- Nhánh: `feat/22-reporting-source`

## Mục tiêu
Cả ba loại nguồn phải hoạt động ngay.

## Đọc trước
- docs/specs/12_dynamic_reporting.md
- docs/specs/12_dynamic_reporting_tables.md
- docs/specs/12_dynamic_reporting_dataflow.md
- designs/components/Screen16-DynamicReporting/preview.html

## Phạm vi
- SQL validator SELECT-only và bind discovery
- Oracle metadata discovery
- VIEW/TABLE object picker và whitelist query builder
- Column/parameter diff khi source đổi

## Quy trình
1. Dùng skill lam-task, đọc code hiện tại và lập Implementation Plan.
2. Viết test đỏ trước; không sửa ngoài phạm vi.
3. Làm từng bước, cập nhật progress.md, dừng chờ continue.
4. Chạy typecheck, lint, test; task UI thêm e2e; task nguồn/migration thêm Oracle qua VPN.

## Chấp nhận
- Mọi ca ưu tiên Cao trong test-checklist.md đạt.
- Không phá golden/reconcile/batch/permission hiện có.
- Không dùng dữ liệu giả trong production path.
