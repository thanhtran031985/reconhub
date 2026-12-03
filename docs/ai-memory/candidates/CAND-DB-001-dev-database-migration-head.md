---
id: CAND-DB-001
target_lesson_id: DB-001
title: Đảm bảo database môi trường dev ở Alembic migration head trước khi chạy app hoặc integration test
status: candidate
severity: high

scope:
  paths:
    - app/db/**
    - migrations/**
    - tests/integration/**
  symbols:
    - alembic
  excluded_paths: []

technologies:
  - python
  - sqlalchemy
  - alembic
  - sqlite

error_signatures:
  - no such table
  - no such column
  - schema drift

root_cause_categories:
  - unmigrated-dev-database

source_incidents: []
compared_lessons: []
created_at: "2026-12-02"
next_review_date: "2027-03-02"
created_by: ai-proposed
---

# CAND-DB-001: Đảm bảo database môi trường dev ở Alembic migration head trước khi chạy app hoặc integration test

## Root cause hypothesis
Khi chuyển nhánh hoặc vừa kéo/tạo Alembic revision mới mà quên chạy `uv run poe db-migrate` trên file SQLite cục bộ (`data/recon_app.db`), ứng dụng dev hoặc integration test đọc/ghi theo `app/db/metadata.py` mới trên schema DB cũ sẽ văng lỗi `OperationalError: no such table / no such column` dễ gây nhầm lẫn là lỗi code nghiệp vụ.

## Current evidence
- `.github/workflows/ci.yml` chạy `uv run poe db-migrate` và `uv run poe schema-introspect --check` trước `test-engine`.
- `.agents/rules/database.md` quy định kiểm tra `upgrade head` 2 lần và `downgrade base` → `upgrade head`.
- `app/cli.py` có ghi chú xử lý tình huống DB mới chưa chạy hết migration.

## Missing evidence
- Chưa có incident cụ thể được ghi nhận trong `docs/ai-memory/incidents/` và chưa có bước kiểm tra tự động cảnh báo lệch revision ngay khi khởi động `scripts/dev_server.py`.

## Promotion conditions
- Bổ sung kiểm tra revision hiện tại của SQLite dev so với Alembic `head` (hoặc xác nhận từ một incident thực tế) và được người dùng duyệt nâng lên `DB-001` (`active`).

## Proposed prevention checklist
- Sau mọi thay đổi trong `app/db/metadata.py` hoặc `migrations/versions/`, luôn chạy `uv run poe db-migrate` và `uv run poe schema-introspect`.
- Khi gặp lỗi `no such column` / `no such table` trên môi trường dev, kiểm tra `uv run alembic current` so với `uv run alembic heads` đầu tiên trước khi sửa code.

## Compared lessons
- Không trùng với lesson/candidate nào hiện có (`duplicate_score < 0.20`).
