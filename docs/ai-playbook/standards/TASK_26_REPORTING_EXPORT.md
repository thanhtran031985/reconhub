# 26-reporting-export – Background export XLSX/CSV/ZIP

- Mã: `TASK_26_REPORTING_EXPORT`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Phụ thuộc: 25 - Nhánh: `feat/26-reporting-export` File con giữ format và text leading zeros. - docs/specs/12_dynamic_reporting.md - docs/specs/12_dynamic_reporting_tables.md - docs/specs/12_dynamic_reporting_dataflow.md - designs/components/Screen16-DynamicReporting/preview.html - Queue/worker export - Streaming fetchmany và write-only XLSX

# 26-reporting-export – Background export XLSX/CSV/ZIP

- Phụ thuộc: 25
- Nhánh: `feat/26-reporting-export`

## Mục tiêu
File con giữ format và text leading zeros.

## Đọc trước
- docs/specs/12_dynamic_reporting.md
- docs/specs/12_dynamic_reporting_tables.md
- docs/specs/12_dynamic_reporting_dataflow.md
- designs/components/Screen16-DynamicReporting/preview.html

## Phạm vi
- Queue/worker export
- Streaming fetchmany và write-only XLSX
- Split file/zip/hash/storage
- Download/history/cache/security

## Quy trình
1. Dùng skill lam-task, đọc code hiện tại và lập Implementation Plan.
2. Viết test đỏ trước; không sửa ngoài phạm vi.
3. Làm từng bước, cập nhật progress.md, dừng chờ continue.
4. Chạy typecheck, lint, test; task UI thêm e2e; task nguồn/migration thêm Oracle qua VPN.

## Chấp nhận
- Mọi ca ưu tiên Cao trong test-checklist.md đạt.
- Không phá golden/reconcile/batch/permission hiện có.
- Không dùng dữ liệu giả trong production path.
