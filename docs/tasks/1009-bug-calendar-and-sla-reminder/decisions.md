# Quyết định — 1009-bug-calendar-and-sla-reminder

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-12 | Tận dụng `worker/runner.py` thay vì chạy thêm tiến trình APScheduler | Tránh trùng lặp scheduler khi scale worker và tận dụng infra sẵn có của ReconHub | `worker/runner.py`, `app/engine/bug_sla.py` |

## Câu hỏi còn mở
- Không có.
