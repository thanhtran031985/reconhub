# Implementation Plan — 1003-ai-report-analyst-ollama

```text
Applicable lessons:
- DB-002: Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit.
- SEC-001: Khóa sửa/xóa ở cả Service lẫn UI; kiểm quyền sở hữu phiên & Semantic Model ở server-side.
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages/.
- UI-009: Ưu tiên lưới tương tác Tabulator cho vùng hiển thị dữ liệu dạng bảng.
- UI-010: Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử scrollTop nội bộ.
- UI-012: Tránh lặp hàng trăm Dash component vào layoutHashes; kiểm kê 100% action + đo requestAnimationFrame < 1500ms trong E2E.
- UI-013: Tác vụ chạy lâu (gọi Ollama, chạy Test SQL, export) có Progress/Spinner phản hồi tức thì và tắt sạch ở cả nhánh thành công lẫn lỗi.
- UI-014: Không hiển thị banner/Alert diễn giải trạng thái thừa; gom nút thao tác cùng một hàng toolbar.
- UI-015: Không tạo vòng lặp vô hạn với Pattern-Matching ALL Inputs; giữ cờ quyền trên dcc.Store.
- E2E-001: Khóa chiều cao .page-root bằng calc(100vh - var(--size-header) - var(--space-24)) và kiểm thử cuộn 2D ở 1440×900 & 1366×768.

Pre-implementation checks:
- [DB-002] Alembic migration mới kiểm thử đầy đủ upgrade -> downgrade -> upgrade trên SQLite; dùng pk_from_insert (không dùng res.lastrowid); dùng chunked_ints cho truy vấn IN.
- [UI-013] Nút Gửi câu hỏi / Chạy lại Test / Xuất Excel / Xuất Word đều có trạng thái đang tải rõ ràng và tự tắt khi xong hoặc lỗi.
- [E2E-001] Flex/Grid container giữa .page-root và vùng cuộn chat/bảng có min-height: 0.
- [SEC-001] Route download /download/ai-analyst-export/<msg_id> và mọi thao tác phiên kiểm tra user_id == ctx.user_id (hoặc ADMIN).

Planned regression guards:
- tests/unit/test_ai_analyst_schema.py (DDL SQLite/Oracle, upgrade/downgrade/upgrade, 0 schema drift)
- tests/unit/test_ai_analyst_planner.py (mock Ollama, 1 lượt self-correction, chặn trường HIDDEN / raw SQL)
- tests/unit/test_ai_analyst_service.py (export .xlsx/.docx, RBAC Semantic Model, anti-IDOR 403, audit log)
- tests/unit/test_page_ai_analyst.py + test_ui_hygiene_guards.py + test_dark_mode73.py
- tests/e2e/test_ai_analyst_e2e.py (100% action + 2D scroll + rAF < 1500ms)

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/engine/ollama_client.py (OllamaRuntimeClient: /api/tags, /api/chat, structured JSON, SSRF local_privacy_mode=True).
  - app/engine/semantic_planner.py + app/engine/semantic_sql.py + app/services/semantic_query.py (kiểm tra version ACTIVE, ẩn HIDDEN, giải JOIN, bind param).
  - app/ui/components/semantic_visuals.py (vẽ biểu đồ Plotly/KPI theo token Fluent Light/Dark).
  - app/ui/pages/chat.py & app/ui/assets/custom.css (tái sử dụng layout và CSS bong bóng chat, thanh nhập câu hỏi, khung danh sách phiên của Chat nội bộ cho phần Chat bên trái).
  - app/routes/file_routes.py (_resolve_confined_storage_path + @login_required).
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Power BI Copilot / Looker Conversational Analytics | LLM chỉ sinh Semantic Query JSON trên danh sách Dimension/Measure đã duyệt; engine tự dựng SQL nên không bịa cột hay sai JOIN (rất hiệu quả trên model nhỏ 3b/7b). | Chỉ hỏi được dữ liệu nằm trong Semantic Model đang bật. | Bắt buộc Ollama sinh SemanticQueryIntent JSON rồi đi qua resolve_semantic_plan + semantic_sql + sql_guard. |
  | WrenAI / Metabase AI | Mỗi câu trả lời là Artifact Card kiểm chứng được: Nhận xét + Table + Chart đề xuất + xem SQL/bộ lọc đã chạy. | Cần thêm tab inspect metadata. | Thêm tab "Kiểm chứng & SQL (Test)" hiển thị Intent JSON, SQL biên dịch, thời gian chạy và nút Chạy lại Test. |
  | ChatGPT Data Analyst / Claude Artifacts | Tách 2 vùng Chat trái ↔ Output Canvas phải (Chart/Table/Export), bảng và chart không bị bóp hẹp. | Cần lưu lịch sử phiên hỏi đáp để giữ ngữ cảnh. | Bố cục Fluent Compact Master–Detail (Chat trái theo phong cách Chat nội bộ ~36% · Output Canvas 3 tab phải ~64%). |
- Phương án chốt & lý do chọn:
  Text → SemanticQueryIntent JSON → Semantic Engine (0 Raw LLM SQL) kết hợp Master–Detail. Đảm bảo 0% SQL Injection, tuân thủ trường HIDDEN/RLS, tỷ lệ sinh truy vấn đúng cao trên Ollama local (qwen2.5:3b/7b).
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần thiết kế tổng quát cho module khác dùng lại:
    - summarize_semantic_model_for_ai(bundle) sinh từ điển metadata động từ Semantic Model ACTIVE đang chọn.
    - AiAnalystExportEngine (app/engine/ai_analyst_export.py) xuất .xlsx (2 sheet) và .docx nhận dữ liệu bảng + ngữ cảnh câu hỏi bất kỳ.
  - Điểm buộc phải hardcode (nếu có) & lý do:
    - Tập loại visual hỗ trợ (bar, line, pie, kpi, table) và khuôn 2 sheet Excel / section Word là chuẩn hiển thị cố định của UI và tài liệu xuất.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  - Dùng lại OllamaRuntimeClient, resolve_semantic_plan, compile_semantic_query + run_semantic_query, semantic_visuals.py, pk_from_insert & chunked_ints, _resolve_confined_storage_path, và CSS class chat nội bộ (app/ui/assets/custom.css).
- Scale & tải thực tế:
  - Khóa tuần tự thực thi Ollama CPU (_AI_ANALYST_OLLAMA_LOCK) tránh OOM trên Windows.
  - Dùng load_bundle_cached (cache LRU sẵn có) để không reflection lặp lên Oracle.
  - Giới hạn số lượt lịch sử ngữ cảnh gửi kèm prompt (6 tin nhắn gần nhất) và trần dòng truy vấn theo SemanticQueryIntent.
- Security & RBAC:
  - Không bao giờ chạy SQL do LLM sinh trực tiếp; mọi truy vấn đi qua resolve_semantic_plan + semantic_sql + sql_guard.
  - Kiểm quyền menu ai_analyst và quyền xem Semantic Model ở tầng Service.
  - Anti-IDOR: mọi API/route đọc phiên hoặc tải .xlsx/.docx kiểm tra CREATED_BY == ctx.user_id (hoặc ADMIN); file export lưu trong RECON_STORAGE_DIR/ai_analyst_exports/ và kiểm tra _resolve_confined_storage_path.
```

## Các bước
1. **Bước 1 — Schema DB, Migration, DTO & Đăng ký Menu `/ai-analyst`**: `app/schemas/ai_analyst.py`, `app/db/metadata.py`, `migrations/versions/0041_ai_analyst.py`, `app/ui/menus.py`, `uv run poe schema-introspect`.
2. **Bước 2 — Engine AI Planner (Ollama + Self-Correction) & Semantic Execution**: `app/engine/ai_analyst_planner.py`.
3. **Bước 3 — Engine Export Excel (`.xlsx`) & Word (`.docx`) + Service & Download Routes**: `app/engine/ai_analyst_export.py`, `app/repo/ai_analyst_repo.py`, `app/services/ai_analyst.py`, `app/routes/file_routes.py`.
4. **Bước 4 — Giao diện `/ai-analyst` (Chat theo layout Chat nội bộ · Chart · Table · Test SQL · Export)**: `app/ui/pages/ai_analyst.py`, `app/ui/assets/custom.css`.
5. **Bước 5 — Playwright E2E Full-Action + Scroll 2D (`E2E-001`) & Ponytail Closeout Gate**: `tests/e2e/test_ai_analyst_e2e.py`.
