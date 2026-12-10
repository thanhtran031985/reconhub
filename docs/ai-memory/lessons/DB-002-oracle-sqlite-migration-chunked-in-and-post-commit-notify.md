---
id: DB-002
title: Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit
status: active
severity: high

scope:
  paths:
    - migrations/versions/**
    - app/repo/**
    - app/services/**
  symbols:
    - chunked_ints
    - notify_user
    - upgrade
    - downgrade
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - sqlalchemy
  - alembic
  - sqlite
  - oracle

error_signatures:
  - python-oracledb res.lastrowid returns ROWID string causing int conversion crash in migration
  - SQLite batch_alter_table downgrade fails with no such column when check constraint not dropped first
  - Oracle ORA-01795 maximum number of expressions in a list is 1000
  - SQLite database is locked when notify_user opens nested write transaction inside eng.begin

root_cause_categories:
  - sqlite-specific-lastrowid-assumption-in-migration
  - missing-oracle-in-clause-chunking
  - nested-write-transaction-causing-sqlite-lock

provenance:
  source_type: review
  source_ref: 132-approval-workflow-core
  discovered_in_branch: feat/132-approval-workflow-core
  discovered_in_commit: 7138b11
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: migrations/versions/0037_approval_workflow_core.py
  - type: code
    ref: app/repo/approval_repo.py
  - type: code
    ref: app/services/approval_workflow.py
  - type: test
    ref: tests/unit/test_approval_schema_migration.py

validity:
  last_verified_date: "2026-12-10"
  last_verified_branch: feat/132-approval-workflow-core
  last_verified_commit: 7138b11
  expires_after_days: 180
  revalidate_when:
    - migrations/versions/0037_approval_workflow_core.py
    - app/repo/approval_repo.py
    - app/services/approval_workflow.py

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 3
  failed_application_count: 0
  last_retrieved: "2026-12-10"
  last_applied: "2026-12-10"
  last_result: verified_migration_upgrade_downgrade_and_zero_sqlite_locks

automation:
  regression_guard: tests/unit/test_approval_schema_migration.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons: []
  quarantine_reason: null
---

# DB-002: Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit

## Context
ReconHub chạy mặc định trên SQLite (WAL) ở máy dev nhưng phải tương thích đầy đủ với Oracle (`python-oracledb` Thin) cho mọi migration Alembic, truy vấn Repository và giao dịch Service.

## Symptoms
- Dùng `int(res.lastrowid)` để lấy ID bản ghi vừa seed trong migration Alembic chạy được trên SQLite nhưng sẽ crash trên Oracle vì `python-oracledb` trả về chuỗi ROWID thay vì số nguyên.
- Downgrade trên SQLite với `batch_alter_table` bị lỗi `no such column` nếu chưa drop check constraint gắn trên cột trước khi `drop_column`.
- Truy vấn `.in_(id_list)` không chia lô sẽ chạm giới hạn 1000 phần tử (`ORA-01795`) trên Oracle khi tập dữ liệu lớn.
- Gọi `notify_user(eng, ...)` ngay bên trong `with eng.begin() as conn:` mở thêm 1 kết nối ghi song song dẫn tới lỗi `database is locked` trên SQLite.

## Root Cause
Giả định hành vi cục bộ của SQLite (như `lastrowid`, không giới hạn `IN`) hoặc mở giao dịch ghi thứ hai (`eng.begin()`) lồng trong một giao dịch đang giữ write-lock trên SQLite.

## Permanent Fix
1. **Migration tương thích kép SQLite/Oracle**:
   - Không dùng `res.lastrowid` trong migration; sau khi `INSERT` bản ghi seed có khóa tự nhiên duy nhất (`CODE`), truy vấn lại `SELECT ID FROM ... WHERE CODE = :code`.
   - Khi downgrade xóa cột có check constraint hoặc FK trên SQLite, dùng `batch_alter_table` và `drop_constraint` trước khi `drop_column`.
2. **Chia lô mệnh đề `IN`**:
   - Luôn dùng helper `chunked_ints` (`app/db/helpers.py`) cho mọi truy vấn lọc theo danh sách ID có thể vượt 500–1000 phần tử trong `app/repo/`.
3. **Bắn thông báo ngoài transaction ghi**:
   - Thu thập danh sách `pending_notifications` bên trong khối `with eng.begin() as conn:`, chỉ gọi `_fire_notifications(eng, pending_notifications)` **sau khi** khối `with eng.begin()` đã commit xong.

## Prevention Checklist
- [ ] Mọi migration Alembic mới đều kiểm thử đầy đủ vòng `upgrade` → `downgrade` → `upgrade` trên SQLite và không dùng `res.lastrowid`.
- [ ] Mọi truy vấn `col.in_(ids)` trong `app/repo/` dùng `chunked_ints` (và gộp truy vấn tổng hợp tránh N+1).
- [ ] Tuyệt đối không gọi `notify_user(eng, ...)` hay hàm tự mở `eng.begin()` khác bên trong một transaction đang mở.

## Verification
- Unit test [test_approval_schema_migration.py](../../../tests/unit/test_approval_schema_migration.py): chạy `upgrade -> downgrade -> upgrade` và kiểm tra biên dịch DDL sang dialect Oracle.
- Unit test [test_approval_workflow_service.py](../../../tests/unit/test_approval_workflow_service.py): xác minh toàn bộ chu trình trình duyệt, trả về, duyệt nhiều cấp bắn thông báo chuông sạch không lỗi lock SQLite.

## Regression Guard
- `tests/unit/test_approval_schema_migration.py`: khóa chống lỗi migration upgrade/downgrade và tương thích SQLite/Oracle.
- `tests/unit/test_approval_workflow_service.py`: xác minh bắn thông báo sau commit và truy vấn danh sách chờ duyệt theo lô.

## Applicability
Áp dụng cho mọi Alembic revision trong `migrations/versions/`, mọi module repository trong `app/repo/` và mọi service trong `app/services/` có ghi DB kèm gửi thông báo.
