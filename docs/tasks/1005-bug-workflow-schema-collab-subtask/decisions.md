# Quyết định — 1005-bug-workflow-schema-collab-subtask

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Giữ `pk_id_column()` (Integer/BigInteger) thay vì UUID cho 4 bảng/cột mở rộng luồng Bug | Đồng nhất với 102 bảng hiện có, tương thích SQLite + Oracle Thin | `app/db/metadata.py`, `migrations/versions/0045_bug_workflow_ext.py` |

## Câu hỏi còn mở
- Không có.
