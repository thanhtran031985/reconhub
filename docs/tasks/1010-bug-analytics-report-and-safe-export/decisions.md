# Quyết định — 1010-bug-analytics-report-and-safe-export

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Đưa helper `sanitize_spreadsheet_cell` vào `export_styles.py` dùng chung thay vì viết riêng trong `bug_export.py` | Ngăn CSV/Excel formula injection thống nhất trên mọi báo cáo | `app/engine/export_styles.py`, `app/engine/bug_export.py` |

## Câu hỏi còn mở
- Không có.
