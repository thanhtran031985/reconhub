# Implementation Plan — 1012-ai-analyst-accuracy-and-semantic-sql

Giả định đang dùng:
- Tương thích ngược 100% với `INTENT_JSON` cũ lưu trong `RECON_AI_ANALYST_MSG` (dùng mảng `filters` phẳng, không có `having` / `calculations` / `rank_spec`).
- Không cài thêm thư viện ngoài; dùng thuần Python 3.12, Pydantic v2, SQLAlchemy 2 Core và chuẩn SQL window/CTE chạy đồng nhất trên cả Oracle 19c và SQLite 3.25+.

```text
Applicable lessons:
- API-001: Giữ nguyên vẹn ý định truy vấn của người dùng/LLM; không âm thầm ghi đè chart_type, filter hoặc limit mà không ghi nhận vào warnings[].
- SEC-001: Cô lập cache kết quả truy vấn theo (msg_id, username) chống rò rỉ xuyên RLS; bảo toàn che API_KEY_ENC khi chuyển sang FALLBACK_PROVIDER_ID.
- DB-002: Nếu Đợt 3 bổ sung bảng Verified Queries, migration phải tương thích cả SQLite batch mode lẫn Oracle, dùng pk_from_insert và chạy schema-introspect.
- UI-013 & UI-014: Tắt trạng thái RUNNING sạch ở mọi nhánh (READY, CLARIFY, UNSUPPORTED, ERROR); hiển thị warnings và clarify_message gọn ngay trong bong bóng AI, không thêm Alert banner thừa.
- CAND-SQL-001: Tách bạch logic giới hạn dòng preview/export/rank_spec và không gán hằng số cấu hình làm default argument tĩnh ở hàm Python.

Pre-implementation checks:
- [API-001] Gỡ bỏ quy tắc ép cứng chart_type = "table" khi câu hỏi không chứa từ khóa "biểu đồ" trong _normalize_chart_spec(); chỉ fallback khi LLM trả chart_type không hợp lệ.
- [SEC-001] Kiểm tra _LIVE_QUERY_RESULTS dùng tuple key (int(msg_id), str(ctx.username)) ở cả ghi cache lẫn đọc cache.
- [SQL-Guard] Mọi toán tử mới (!=, >, <, NOT_IN, NOT_NULL, CONTAINS, NOT_CONTAINS, LIKE_SUFFIX), FilterGroup OR, HAVING, CASE WHEN và CTE window đều bind qua _Binder (:b0, :b1...) và đi qua check_report_sql().

Planned regression guards:
- tests/unit/test_ai_analyst_planner.py (B1 ngày hiện tại, A6 relative dates, A7 CLARIFY/UNSUPPORTED, C warnings & chart_type, D multi-turn patch)
- tests/unit/test_ai_analyst_service.py (E cache isolation theo user, FALLBACK_PROVIDER_ID khi lỗi 429/timeout, entity suggestion khi 0 dòng)
- tests/unit/test_semantic_sql_compiler.py (A1 PCT_OF_TOTAL & PoP, A2 ROW_NUMBER Top-N mỗi nhóm, A3 HAVING, A4 FilterGroup OR, A5 toán tử mới, A8 Filtered Measure & fan-out 1:N)

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  - app/engine/semantic_planner.py & app/engine/semantic_sql.py: AST evaluator, _Binder, RLS enforcement và dialect Oracle/SQLite.
  - app/engine/ai_analyst_planner.py & app/services/ai_analyst.py: luồng text-to-intent + self-correction + Multi-LLM adapter (app/engine/ocr_llm.py).
  - app/services/report_param.py: cơ chế nạp và cache LOV từ Data Source.
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):
  | Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
  |---|---|---|---|
  | Snowflake Cortex Analyst | Giàu synonyms, sample_values (Value Indexing), verified_queries và trả interpretation/warnings minh bạch. | Cần dịch vụ search vector riêng của Snowflake. | Áp dụng sample_values cache nhẹ, ai_synonyms, verified_queries và mảng warnings[] / trạng thái CLARIFY–UNSUPPORTED. |
  | Databricks AI/BI Genie | Truyền trạng thái có cấu trúc của lượt hỏi trước (Stateful Follow-up) và tự sampling giá trị cột. | Tốn nhiều vòng gọi LLM nếu tách quá nhiều sub-agent cho model 7B local. | Gộp vào 1 lượt JSON chuẩn có last_ok_intent_json và intent_status để giữ tốc độ trên Ollama CPU. |
  | Looker / Cube.dev | Biểu diễn filter dạng cây AND/OR, tách HAVING khỏi WHERE, hỗ trợ post-calculation (% of total, PoP) và ROW_NUMBER partition trong IR an toàn. | Schema IR sâu hơn cần validator chặt. | Mở rộng SemanticQueryIntent với FilterGroup, having, calculations và rank_spec biên dịch deterministic sang Oracle/SQLite. |
- Phương án chốt & lý do chọn:
  Nâng cấp tuần tự 3 đợt trên kiến trúc Semantic Query IR + Grounded LLM: vừa khóa chặt an toàn SQL (0 Raw LLM SQL), vừa giải quyết dứt điểm các ca nghiệp vụ thực tế (A1–A8, B1–B5) và minh bạch hóa mọi giả định/lỗi (C, D, E).
- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần thiết kế tổng quát cho module khác dùng lại:
    - FilterGroup, having, calculations (PCT_OF_TOTAL, PERIOD_OVER_PERIOD) và rank_spec đặt trong semantic_query.py / semantic_planner.py / semantic_sql.py để Report Studio và AI Analyst dùng chung.
    - Helper sample_dimension_values() dùng chung _open_semantic_source + cache LRU có kiểm soát timeout.
  - Điểm buộc hardcode (nếu có) & lý do:
    - Danh sách whitelist toán tử, aggregation và loại phép tính window bắt buộc cố định tại compiler để bảo đảm sql_guard fail-closed 100%.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có:
  - Tái sử dụng _Binder, date_part_expr, safe_divide, check_report_sql, _open_semantic_source, build_llm_provider và _build_llm_client_for_selection.
- Scale & tải thực tế:
  - Sampling distinct values chỉ chạy cho các cột STRING được chọn vào prompt (tối đa 25 giá trị/cột, cache LRU TTL 10 phút, timeout ngắn 3s) để không làm chậm Oracle VPN.
  - Bổ sung heartbeat timestamp cho job RUNNING để tránh đánh dấu nhầm orphaned trong môi trường multi-worker.
- Security & RBAC:
  - Cô lập _LIVE_QUERY_RESULTS theo (msg_id, username) để không vượt quyền RLS khi Admin hoặc user khác xem.
  - Mọi giá trị trong FilterGroup, HAVING, CASE WHEN và CTE PoP đều bind qua :b0, :b1...; không nối chuỗi giá trị.
```

## Các bước
1. **Bước 1 — Đợt 1: Ngữ cảnh thời gian động, Multi-turn Intent State, Minh bạch Sanitize/Clarify & Vận hành (`A6`, `A7`, `B1`, `C`, `D`, `E`)**: `app/schemas/semantic_query.py`, `app/schemas/ai_analyst.py`, `app/engine/semantic_sql.py`, `app/engine/ai_analyst_planner.py`, `app/services/ai_analyst.py`, `app/ui/pages/ai_analyst.py`, `tests/unit/test_ai_analyst_planner.py`, `tests/unit/test_ai_analyst_service.py`.
2. **Bước 2 — Đợt 2: Filter Tree (`AND`/`OR`), `HAVING`, Toán tử đầy đủ, Filtered Measure & Value Resolution (`A3`, `A4`, `A5`, `A8`, `B2`, `C`)**: `app/schemas/semantic_query.py`, `app/engine/semantic_planner.py`, `app/engine/semantic_sql.py`, `app/engine/ai_analyst_planner.py`, `app/services/ai_analyst.py`, `tests/unit/test_semantic_sql_compiler.py`.
3. **Bước 3 — Đợt 3: Tỉ trọng `%`, So sánh kỳ (`PoP`), Top-N mỗi nhóm (`ROW_NUMBER`) & Verified Queries / Synonyms (`A1`, `A2`, `B3`, `B4`, `B5`)**: `app/schemas/semantic_query.py`, `app/engine/semantic_planner.py`, `app/engine/semantic_sql.py`, `app/engine/ai_analyst_planner.py`, `app/services/ai_analyst.py`, `app/repo/ai_analyst_repo.py`, `app/db/metadata.py`, `migrations/versions/0047_ai_analyst_verified_queries.py`, `uv run poe schema-introspect`, `tests/unit/test_semantic_sql_compiler.py`, `tests/unit/test_ai_analyst_planner.py`.
