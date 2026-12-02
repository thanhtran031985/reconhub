# Quyết định — 112-ai-project-learning-memory

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-02 | Giữ quy tắc vùng trong `.agents/rules/ui-dash.md` và `.agents/rules/database.md` hiện có thay vì tạo thêm `lessons-ui.md` / `lessons-db.md` | Repo đã có sẵn rule glob cho UI/E2E (`app/ui/**, tests/e2e/**`) và DB (`app/db/**, migrations/**, ...`); gộp chung giúp tránh phân mảnh rule cùng glob, vẫn giữ liên kết rõ về ID bài học | `.agents/rules/ui-dash.md`, `.agents/rules/database.md` |
| 2026-12-02 | Kích hoạt `UI-001` làm durable lesson `active` duy nhất khi khởi tạo; 4 lỗi mẫu còn lại giữ ở `candidates/` | Chỉ lỗi trùng đăng ký Dash page có bằng chứng lịch sử trực tiếp trong repo (`queue_health.py`, `lov_helpers.py`) kèm unit test guard mới và đã được người dùng duyệt triển khai sau báo cáo Phase 1; 4 lỗi còn lại chưa có incident tái hiện lịch sử nên tuân thủ nguyên tắc không suy đoán của V2 | `docs/ai-memory/lessons/`, `docs/ai-memory/candidates/` |
| 2026-12-02 | Đặt các script hỗ trợ trong `.agents/skills/bai-hoc/scripts/` và khai báo poe task `memory-check`, `memory-reindex` | Khớp cấu trúc mục 5 của đặc tả V2 đồng thời chạy được đồng nhất qua `uv run poe` trên Windows/Linux và trong GitHub Actions CI | `pyproject.toml`, `.github/workflows/ci.yml` |

## Câu hỏi còn mở
- Không có.
