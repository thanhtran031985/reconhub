# 1003-ai-report-analyst-ollama — Trợ lý AI Hỏi đáp Dữ liệu Report Studio qua Ollama Local (Chat · Test SQL · Chart · Table · Excel · Word)

- Mã: `TASK_1003_AI_REPORT_ANALYST_OLLAMA`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-11 - Giai đoạn: GĐ5 — Nền tảng Phân tích Dữ liệu Thông minh (Local-First AI Analyst) - Phụ thuộc: 108, 109, 110, 129, 131 - Nhánh git: `feat/1003-ai-report-analyst-ollama` Xây dựng màn hình **AI Report Analyst (`/ai-analyst`)** cho phép người dùng đặt câu hỏi bằng tiếng Việt tự nhiên để truy vấn dữ liệu từ Database dựa trên các **Semantic Model (`ACTIVE`) của Report Studio**, sử dụng **Ollama Local (`OllamaRuntimeClient`)**, v

# 1003-ai-report-analyst-ollama — Trợ lý AI Hỏi đáp Dữ liệu Report Studio qua Ollama Local (Chat · Test SQL · Chart · Table · Excel · Word)

- Ngày tạo: 2026-12-11
- Giai đoạn: GĐ5 — Nền tảng Phân tích Dữ liệu Thông minh (Local-First AI Analyst)
- Phụ thuộc: 108, 109, 110, 129, 131
- Nhánh git: `feat/1003-ai-report-analyst-ollama`

## Mục tiêu
Xây dựng màn hình **AI Report Analyst (`/ai-analyst`)** cho phép người dùng đặt câu hỏi bằng tiếng Việt tự nhiên để truy vấn dữ liệu từ Database dựa trên các **Semantic Model (`ACTIVE`) của Report Studio**, sử dụng **Ollama Local (`OllamaRuntimeClient`)**, với đầu ra có thể **kiểm chứng (Test & SQL)**, **vẽ biểu đồ (Chart)**, **hiển thị bảng (Table)** và **xuất tải về Excel (`.xlsx`) / Word (`.docx`)**.

## Phạm vi
- **Engine AI Planner (`app/engine/ai_analyst_planner.py`)**:
  - Rút gọn metadata Semantic Model `ACTIVE` (Dimension, Measure, kiểu dữ liệu, nhãn tiếng Việt; loại bỏ mọi trường `HIDDEN`).
  - Gọi `OllamaRuntimeClient.chat(...)` (`app/engine/ollama_client.py`) sinh JSON chuẩn theo `SemanticQueryIntent` + `ChartSpec` (`bar` | `line` | `pie` | `kpi` | `table`), kèm tối đa **1 lượt tự sửa (Self-Correction)** khi `resolve_semantic_plan` báo sai tên trường/toán tử.
  - Biên dịch SQL an toàn qua `resolve_semantic_plan` (`app/engine/semantic_planner.py`) → `semantic_sql.py` → `check_report_sql` (`app/engine/sql_guard.py`: chỉ `SELECT`, bắt buộc bind param, trần dòng).
- **Engine Export (`app/engine/ai_analyst_export.py`)**:
  - Xuất **Excel (`.xlsx`)** dùng `xlsxwriter` (2 sheet: *Dữ liệu kết quả* + *Ngữ cảnh hỏi đáp, SQL & Bộ lọc*).
  - Xuất **Word (`.docx`)** dùng `python-docx` (Tiêu đề, Câu hỏi, Tóm tắt AI, Bảng số liệu định dạng chuẩn, Phụ lục SQL & thời điểm trích xuất).
- **Schema, Repo, Service & Routes**:
  - `app/schemas/ai_analyst.py`: DTO cho phiên hỏi đáp, tin nhắn, `AiAnalystQueryPlanDTO`, `AiAnalystChartSpecDTO`, bộ lọc test lại.
  - `app/db/metadata.py` & Alembic migration (lưu phiên & lịch sử hỏi đáp `RECON_AI_ANALYST_SESSION`, `RECON_AI_ANALYST_MSG` — tuân thủ `DB-002` SQLite/Oracle & Task 31 Data Model Explorer).
  - `app/repo/ai_analyst_repo.py`, `app/services/ai_analyst.py`: kiểm quyền user trên Semantic Model & menu `ai_analyst`, khóa tuần tự thực thi Ollama CPU (tương tự `_OLLAMA_EXEC_LOCK`), ghi `RECON_AUDIT_LOG` khi export/xóa phiên.
  - `app/routes/file_routes.py` (hoặc route riêng): `/download/ai-analyst-export/<msg_id>?fmt=xlsx|docx` có `@login_required` + kiểm quyền sở hữu phiên (anti-IDOR `SEC-001`).
- **Giao diện `/ai-analyst` (`app/ui/pages/ai_analyst.py`, `app/ui/menus.py`, `app/ui/assets/custom.css`)**:
  - Bố cục **Fluent Compact Master–Detail** (tái sử dụng layout và CSS bong bóng chat, khung lịch sử phiên, thanh nhập câu hỏi của **Chat nội bộ `/chat`** — task 131 cho vùng bên trái):
    - Trái: Chọn Semantic Model `ACTIVE` + Model Ollama + Lịch sử phiên + Luồng chat hỏi đáp (theo layout Chat nội bộ) + Chip câu hỏi mẫu + Ô nhập câu hỏi (có spinner/tiến trình rõ ràng theo `UI-013`).
    - Phải: Toolbar (`Xuất Excel`, `Xuất Word`, `Chạy lại Test`) + 3 Tab (`Biểu đồ & Tóm tắt`, `Bảng dữ liệu`, `Kiểm chứng & SQL (Test)`).
  - Đủ 4 trạng thái (đang tải, trống, lỗi + Thử lại, có dữ liệu), Sáng/Tối, cuộn 2D chuẩn `E2E-001`.
- **Tests**: Unit tests (mock Ollama + `resolve_semantic_plan` + export `.xlsx`/`.docx` + RBAC/anti-IDOR) và Playwright E2E full-action + 2D scroll (`E2E-001`).

## Ngoài phạm vi
- Không cho phép Ollama sinh hoặc chạy câu lệnh SQL thô trực tiếp ngoài `semantic_sql` / `sql_guard` (không DDL/DML).
- Không gửi dữ liệu hoặc schema nội bộ ra API đám mây bên ngoài (chỉ dùng `OllamaRuntimeClient` với `local_privacy_mode=True`).

## Thiết kế
- `designs/tokens.json`, `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`, `.agents/rules/security.md`.

## Spec liên quan
- `docs/PRD.md`, `docs/specs/02_security_rbac.md`, `docs/specs/04_execution_worker_retention.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/ollama_client.py` (`OllamaRuntimeClient`): runtime Ollama Local dùng chung, hỗ trợ `/api/chat`, structured JSON và `ssrf_guard`.
  - `app/engine/semantic_planner.py`, `semantic_sql.py`, `app/engine/sql_guard.py`, `app/services/report_studio.py`: lớp ngữ nghĩa Report Studio có sẵn kiểm tra model `ACTIVE`, ẩn cột `HIDDEN`, tự giải `JOIN` và bind param.
  - `app/ui/components/semantic_visuals.py`, `app/ui/components/data_grid.py`: dựng biểu đồ Plotly/KPI và bảng dữ liệu.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Power BI Copilot / Looker Conversational Analytics** | LLM chỉ sinh **Semantic Query JSON** trên danh sách Dimension/Measure đã duyệt; engine tự dựng SQL nên không bịa tên cột hay sai JOIN (đặc biệt hiệu quả với model nhỏ `3b`/`7b`). | Chỉ hỏi được dữ liệu thuộc Semantic Model đang bật. | Bắt buộc Ollama sinh `SemanticQueryIntent` JSON rồi đi qua `resolve_semantic_plan` + `semantic_sql` + `sql_guard`. |
| **WrenAI / Metabase AI** | Mỗi câu trả lời là một **Artifact Card có thể kiểm chứng**: Nhận xét + Table + Chart đề xuất tự động + xem được SQL/bộ lọc đã chạy. | Thêm tab/panel inspect metadata. | Bổ sung tab **Kiểm chứng & SQL (Test)** hiển thị Intent JSON, SQL biên dịch, thời gian chạy từng bước và nút chạy test lại. |
| **ChatGPT Data Analyst / Claude Artifacts** | Tách 2 vùng **Chat bên trái ↔ Output (Chart / Table / Export) bên phải**, bảng rộng và biểu đồ không bị bóp hẹp trong bong bóng chat. | Cần lưu lịch sử phiên hỏi đáp để giữ ngữ cảnh câu hỏi nối tiếp. | Áp dụng bố cục **Fluent Compact Master–Detail** (Chat trái ~36% · Output Canvas 3 tab phải ~64%). |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `summarize_semantic_model_for_ai(bundle)` sinh từ điển metadata động từ Semantic Model `ACTIVE` đang chọn — không hardcode tên bảng/cột nghiệp vụ.
    - `AiAnalystExportEngine` (`xlsx` + `docx`) nhận dữ liệu bảng + ngữ cảnh câu hỏi bất kỳ, dùng chung được cho các báo cáo tự động khác.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Tập loại biểu đồ hỗ trợ (`bar`, `line`, `pie`, `kpi`, `table`) và cấu trúc 2 sheet Excel / section Word là khuôn chuẩn hiển thị của UI và bộ xuất tài liệu.

## Quyết định kiến trúc
1. **Text → `SemanticQueryIntent` JSON → Semantic Engine (0 Raw LLM SQL)**: đảm bảo an toàn SQL Injection, ẩn trường `HIDDEN` và tỷ lệ thành công cao trên Ollama local `qwen2.5:3b` / `7b`.
2. **Tuần tự hóa gọi Ollama CPU (`_AI_ANALYST_OLLAMA_LOCK`)**: tránh OOM khi chạy nhiều câu hỏi đồng thời trên máy dev/server Windows.
3. **Lưu artifact export theo phiên & kiểm quyền anti-IDOR**: chỉ chủ sở hữu phiên hỏi đáp hoặc `ADMIN` được tải `.xlsx` / `.docx`.

## Các bước

### Bước 1 — Schema DB, Migration, DTO & Đăng ký Menu `/ai-analyst`
- Làm: Tạo `app/schemas/ai_analyst.py`, thêm `recon_ai_analyst_session` & `recon_ai_analyst_msg` vào `app/db/metadata.py`, tạo Alembic migration SQLite/Oracle, chạy `uv run poe schema-introspect`, đăng ký menu `ai_analyst` trong `app/ui/menus.py`.
- Test viết trước: Unit test compile DDL SQLite/Oracle, upgrade/downgrade/upgrade & 0 schema drift.
- Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_schema.py -q` & `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Engine AI Planner (Ollama + Self-Correction) & Semantic Execution
- Làm: Tạo `app/engine/ai_analyst_planner.py` (nạp metadata model `ACTIVE`, prompt JSON `SemanticQueryIntent` + `ChartSpec`, 1 lượt self-correction khi `resolve_semantic_plan` báo lỗi) và kết nối `semantic_sql` + `sql_guard`.
- Test viết trước: Unit test mock `OllamaRuntimeClient` với câu hỏi hợp lệ, câu hỏi sai field được tự sửa thành công, và chặn trường `HIDDEN` / SQL không an toàn.
- Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_planner.py -q` → xanh.

### Bước 3 — Engine Export Excel (`.xlsx`) & Word (`.docx`) + Service & Download Routes
- Làm: Tạo `app/engine/ai_analyst_export.py` (`xlsxwriter` + `python-docx`), `app/repo/ai_analyst_repo.py`, `app/services/ai_analyst.py`, và route `/download/ai-analyst-export/<int:msg_id>` trong `app/routes/file_routes.py`.
- Test viết trước: Unit test tạo file `.xlsx`/`.docx` hợp lệ, RBAC phân quyền Semantic Model, anti-IDOR tải file (`403` cho user khác), và ghi `RECON_AUDIT_LOG`.
- Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_service.py -q` → xanh.

### Bước 4 — Giao diện `/ai-analyst` (Chat · Chart · Table · Test SQL · Export)
- Làm: Tạo `app/ui/pages/ai_analyst.py` + CSS token trong `app/ui/assets/custom.css` với Master–Detail (Chat trái + 3 tab phải: `Biểu đồ & Tóm tắt`, `Bảng dữ liệu`, `Kiểm chứng & SQL`), hỗ trợ đổi loại chart, chạy lại test query, tải Excel/Word, đủ 4 trạng thái & Sáng/Tối.
- Test viết trước: Unit test render layout, RBAC và callbacks chính.
- Kiểm tra: `uv run pytest tests/unit/test_page_ai_analyst.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 5 — Playwright E2E Full-Action + Scroll 2D (`E2E-001`) & Ponytail Closeout Gate
- Làm: Tạo `tests/e2e/test_ai_analyst_e2e.py` (mock Ollama deterministic) bấm thử 100% nút/tab/dropdown/modal + kiểm chứng scroll 2D (`E2E-001`) ở `1440×900` Light/Dark & `1366×768`; chạy toàn bộ `typecheck`, `lint`, `security-check`, `schema-introspect --check`, `memory-check` và `ponytail-review` đạt `Verdict: Ship.`.
- Kiểm tra: toàn bộ test & static gates xanh 100%.

## Chấp nhận khi
- [ ] Màn `/ai-analyst` cho phép chọn Semantic Model `ACTIVE` + Ollama model, chat hỏi đáp tiếng Việt nhiều lượt (có spinner/tiến trình `UI-013`).
- [ ] Mọi câu truy vấn đi qua `resolve_semantic_plan` → `semantic_sql` → `sql_guard` (không chạy raw LLM SQL), xem & chạy lại được ở tab **Kiểm chứng & SQL (Test)**.
- [ ] Hiển thị đầy đủ **Chart** (`bar` / `line` / `pie` / `kpi`), **Table** (Tabulator), và tải được **Excel (`.xlsx`)** + **Word (`.docx`)** đúng quyền sở hữu phiên (anti-IDOR).
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, unit tests & `test_ai_analyst_e2e.py` xanh 100%; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [ ] Thêm `RECON_AI_ANALYST_SESSION` & `RECON_AI_ANALYST_MSG` bằng Alembic migration SQLite + Oracle.
- [ ] Chạy `uv run poe schema-introspect` cập nhật `schema-manifest.json` & `schema-history.json`, drift = 0, và cập nhật test Data Model Explorer.

## Câu hỏi mở
- _Không có (cấu trúc chi tiết đã chốt theo Semantic Intent + Ollama Local)._
