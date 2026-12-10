# Quyết định — 999-ai-engineering-playbook

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-10 | Chọn kiến trúc **Trang `/ai-playbook` trong ReconHub (Hybrid DB + Markdown)** kết hợp **Bộ xuất gói Hybrid Đa-AI (`.zip` + `kb-explorer.html`)** | Cho phép quản trị, lọc, sửa, đổi Tech Stack sinh Prompt trực quan ngay trên Web UI, đồng thời đóng gói mang sang dự án mới độc lập hoàn toàn với server ReconHub | Thêm menu `ai_playbook`, 3 bảng `RECON_KB_*` và route tải gói `.zip` |
| 2026-12-10 | Chia tri thức thành 3 tầng kế thừa (`UNIVERSAL` → `STACK_PACK` → `PROJECT_LOCAL`) + danh mục đặc biệt **`SCREEN_BLUEPRINT` (Hồ sơ Màn hình Đa Dự án)** | Tách bạch phần dùng chung cho mọi ngôn ngữ với phần gắn theo Stack, đồng thời lưu lại kinh nghiệm thực chiến của từng màn hình qua các dự án (`RECONHUB`, dự án B, C...) | Cấu trúc bảng `RECON_KB_ITEM` và bộ lọc xuất gói Starter Kit |
| 2026-12-10 | Trong mỗi `SCREEN_BLUEPRINT`, tách riêng **Cạm bẫy Nghiệp vụ (`BUSINESS_PITFALLS_JSON`)** và **Cạm bẫy Kỹ thuật (`TECH_PITFALLS_JSON`)**, ghép tự động vào **Khuôn Prompt Đa-Stack** | Khi dự án mới có chức năng tương tự nhưng khác Tech Stack, người dùng chỉ cần đổi `target_stack` trên UI để có ngay Prompt đúng công nghệ mới mà vẫn giữ nguyên 100% cảnh báo lỗi nghiệp vụ & biên dữ liệu | `app/engine/kb_prompt_compiler.py` & Tab 2 trên `/ai-playbook` |
| 2026-12-10 | Hỗ trợ biên dịch đồng thời sang 5 hệ sinh thái AI coding agents (`AGENTS.md`/`.agents`, `CLAUDE.md`/`.claude`, `.cursor/rules/*.mdc`, `.github/copilot-*`, `.windsurf`/`.clinerules`) từ 1 định dạng chuẩn trung tâm | Mọi công cụ AI trên thị trường đều đọc được ngay không cần chỉnh tay lại quy tắc và skills | `app/engine/kb_cross_ai_exporter.py` |
| 2026-12-10 | Đặt mã số task là `999` (`999-ai-engineering-playbook`) | Tách riêng mã số meta-task để không đụng dải số tuần tự `133, 134...` khi chạy song song nhiều task bằng `/swarm` | Khi tạo các task nghiệp vụ thường tiếp theo bằng `/tao-task`, tiếp tục đánh số từ số liền sau `133` (`134-...`) thay vì `1000` |

## Câu hỏi còn mở
- _Không còn câu hỏi mở._
