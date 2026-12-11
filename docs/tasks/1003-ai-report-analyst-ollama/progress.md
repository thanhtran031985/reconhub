# Tiến độ — 1003-ai-report-analyst-ollama

Trạng thái tổng: ✅ Xong

| Bước | Mô tả | Trạng thái |
|---|---|---|
| Bước 1 | Schema DB, Migration, DTO & Đăng ký Menu `/ai-analyst` | ✅ |
| Bước 2 | Engine AI Planner (Ollama + Self-Correction) & Semantic Execution | ✅ |
| Bước 3 | Engine Export Excel (`.xlsx`) & Word (`.docx`) + Service & Download Routes | ✅ |
| Bước 4 | Giao diện `/ai-analyst` (Chat · Chart · Table · Test SQL · Export) | ✅ |
| Bước 5 | Playwright E2E Full-Action + Scroll 2D (`E2E-001`) & Ponytail Closeout Gate | ✅ |

## Nhật ký
- **2026-12-11**: Khởi tạo task `1003-ai-report-analyst-ollama` từ mẫu `_template` theo quy trình `tao-task` (chưa bắt đầu code).
- **2026-12-11 (Bước 1)**:
  - Tạo [ai_analyst.py](file:///d:/reconhub/app/schemas/ai_analyst.py), thêm `RECON_AI_ANALYST_SESSION` & `RECON_AI_ANALYST_MSG` vào [metadata.py](file:///d:/reconhub/app/db/metadata.py), migration [0041_ai_analyst.py](file:///d:/reconhub/migrations/versions/0041_ai_analyst.py), đăng ký menu `ai_analyst` trong [menus.py](file:///d:/reconhub/app/ui/menus.py), `schema-introspect` (97 bảng).
- **2026-12-11 (Bước 2)**:
  - Tạo [ai_analyst_planner.py](file:///d:/reconhub/app/engine/ai_analyst_planner.py) (`summarize_semantic_model_for_ai`, `plan_question_with_ollama` hỗ trợ 1 lượt self-correction, loại bỏ `HIDDEN`).
  - Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_planner.py -q` (5 passed).
- **2026-12-11 (Bước 5 & Đóng task)**:
  - Tạo [test_ai_analyst_e2e.py](file:///d:/reconhub/tests/e2e/test_ai_analyst_e2e.py) (mock Ollama deterministic, full action, reload persistence, E2E-001 2D scroll `1440×900` & `1366×768`, rAF < 1500ms).
  - Bổ sung [0042_ai_analyst_trace.py](file:///d:/reconhub/migrations/versions/0042_ai_analyst_trace.py) (TRACE_JSON realtime & LLM input/output), [0043_ai_analyst_model_cfg.py](file:///d:/reconhub/migrations/versions/0043_ai_analyst_model_cfg.py) (`RECON_AI_ANALYST_MODEL_CFG` chọn trường gửi LLM theo Phương án B), và tái thiết kế giao diện 3 vùng hiện đại (Sidebar trái phiên chat · Khung chat chính hiển thị Biểu đồ/dmc.Table thuần/KPI/Export · Slider Kiểm chứng & SQL ẩn mặc định bên phải).
  - Toàn bộ static gates (`typecheck`, `lint`, `security-check`, `schema-introspect --check`, `memory-check`) & 134/134 unit + Data Model Explorer + E2E tests xanh.
  - **2026-12-11 (Hoàn thiện UX Toolbar nổi khối, Tree LLM, Pagination 20 & Phiên kiểu Gemini/Claude)**:
    - Chuyển Toolbar sang thanh icon dọc nổi khối bo tròn 4 góc bên trái khung chat (`border-radius: 18px`, `margin` trên/dưới/trái, tooltip hover không kèm nhãn thừa, icon Excel `--ok` & Word `--primary` tách biệt, tất cả nút chế độ xem bấm được cả khi ở màn hình nháp).
    - Bỏ giới hạn `limit` nhân tạo, phân trang server-side `dmc.Table` `page_size=20` (`dir="prev"/"next"`), map tên cột theo `display_name` tiếng Việt từ Semantic Model (`_enrich_column_labels`), nâng cấp modal `Chọn trường dữ liệu gửi vào LLM` dạng Tree `Bảng -> Field` đếm số trường realtime.
    - Tạo phiên kiểu Gemini/Claude (không tạo bản ghi rỗng "Phân tích dữ liệu mới", màn chào "Xin chào [tên] / Tôi là Trợ lý AI Dữ liệu, tôi có thể giúp gì cho bạn?" bỏ card hộp thư, tự tạo & đặt tên phiên theo câu hỏi đầu tiên) + tự thu hồi job `RUNNING` mồ côi (`_mark_orphaned_running_messages`).
  - `ponytail-review`: `Verdict: Ship.` (`Must fix = 0`, `Should fix = 0`).
  - Tạo [ai_analyst.py](file:///d:/reconhub/app/ui/pages/ai_analyst.py) theo bố cục Master–Detail tái sử dụng layout/CSS Chat nội bộ (`/chat`) bên trái + 3 tab Output Canvas bên phải (`Biểu đồ & Tóm tắt`, `Bảng dữ liệu`, `Kiểm chứng & SQL (Test)`), bổ sung CSS token vào [custom.css](file:///d:/reconhub/app/ui/assets/custom.css).
  - Kiểm tra: `uv run pytest tests/unit/test_page_ai_analyst.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` (26 passed).
  - Tạo [ai_analyst_export.py](file:///d:/reconhub/app/engine/ai_analyst_export.py), [ai_analyst_repo.py](file:///d:/reconhub/app/repo/ai_analyst_repo.py), [ai_analyst.py](file:///d:/reconhub/app/services/ai_analyst.py), thêm route `/download/ai-analyst-export/<int:msg_id>` trong [file_routes.py](file:///d:/reconhub/app/routes/file_routes.py).
  - Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_service.py -q` (2 passed).
