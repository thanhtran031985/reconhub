# Source Index: `app/services`

_File sinh tự động bởi `rebuild_index.py` — không sửa tay._

| Lesson | Status | Severity | Symbols | Title |
|---|---|---|---|---|
| [DB-002](../../lessons/DB-002-oracle-sqlite-migration-chunked-in-and-post-commit-notify.md) | `active` | high | `chunked_ints`, `notify_user`, `upgrade`, `downgrade` | Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit |
| [SEC-001](../../lessons/SEC-001-lock-active-config-mutations-and-safe-integrity-checks.md) | `active` | high | `update_approval_policy`, `delete_approval_policy`, `act_on_approval_step`, `_is_policy_editable` | Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI và tránh khóa chết khi kiểm tra SHA-256 |
