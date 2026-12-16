# 1012-ai-analyst-accuracy-and-semantic-sql — Nâng cấp Độ chính xác Nghiệp vụ AI Analyst & Mở rộng Semantic SQL Compiler (Đợt 1–3)

- Mã: `TASK_1012_AI_ANALYST_ACCURACY_AND_SEMANTIC_SQL`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-15 - Giai đoạn: GĐ5 — Nền tảng Phân tích Dữ liệu Thông minh (AI Analyst V2) - Phụ thuộc: 108, 109, 129, 1003, 1004 - Nhánh git: `feat/1012-ai-analyst-accuracy-and-semantic-sql` Khắc phục toàn diện 5 nhóm hạn chế thực tế (A–E) của hệ thống **AI Report Analyst (`/ai-analyst`)** và **Semantic Query Engine** theo chuẩn các nền tảng phân tích dữ liệu lớn (Snowflake Cortex Analyst, Databricks AI/BI Genie, Looker Conversational Analy

# 1012-ai-analyst-accuracy-and-semantic-sql — Nâng cấp Độ chính xác Nghiệp vụ AI Analyst & Mở rộng Semantic SQL Compiler (Đợt 1–3)

- Ngày tạo: 2026-12-15
- Giai đoạn: GĐ5 — Nền tảng Phân tích Dữ liệu Thông minh (AI Analyst V2)
- Phụ thuộc: 108, 109, 129, 1003, 1004
- Nhánh git: `feat/1012-ai-analyst-accuracy-and-semantic-sql`

## Mục tiêu
Khắc phục toàn diện 5 nhóm hạn chế thực tế (A–E) của hệ thống **AI Report Analyst (`/ai-analyst`)** và **Semantic Query Engine** theo chuẩn các nền tảng phân tích dữ liệu lớn (Snowflake Cortex Analyst, Databricks AI/BI Genie, Looker Conversational Analytics), ưu tiên **LLM hiểu đúng ngữ cảnh nghiệp vụ trước và sinh câu SQL chuẩn xác, minh bạch, không nuốt lỗi** qua 3 đợt triển khai tuần tự:

1. **Đợt 1 (Bước 1 — Vá ngay lỗi sai nghĩa, Ngữ cảnh thời gian, Multi-turn State & Vận hành E):**
   - Bơm ngữ cảnh thời gian động (`TODAY`, tháng/quý/năm hiện tại theo giờ Việt Nam `Asia/Ho_Chi_Minh`) và mở rộng đầy đủ `RELATIVE_DATE_VALUES` (A6, B1).
   - Truyền trạng thái có cấu trúc `last_ok_intent` vào hội thoại multi-turn để phân biệt sửa filter/cột/chart với câu hỏi mới, chấm dứt lỗi gộp sai điều kiện (D).
   - Loại bỏ cơ chế âm thầm đổi nghĩa trong `_sanitize_intent_dict` (C): mọi chuẩn hóa cấu trúc đều ghi vào `warnings[]` hiển thị cho người dùng; xung đột ngữ nghĩa hoặc yêu cầu ngoài khả năng trả về `intent_status = CLARIFY | UNSUPPORTED` (A7).
   - Bỏ ghi đè cứng `chart_type` theo từ khóa khi LLM đã trả loại biểu đồ hợp lệ (C); nâng `max_corrections=2`.
   - Khóa cache `_LIVE_QUERY_RESULTS` theo `(msg_id, username)` chống rò rỉ dữ liệu qua RLS và kích hoạt `FALLBACK_PROVIDER_ID` khi provider chính gặp lỗi 429/timeout (E).

2. **Đợt 2 (Bước 2 — Mở rộng Semantic SQL Compiler: Filter Tree `AND`/`OR`, `HAVING`, Toán tử đầy đủ, Filtered Measure & Value Resolution):**
   - Mở rộng `FILTER_OPERATORS` (`<>`, `>`, `<`, `NOT_IN`, `NOT_NULL`, `CONTAINS`, `NOT_CONTAINS`, `LIKE_SUFFIX`) (A5) và hỗ trợ `FilterGroup` (`AND`/`OR` lồng nhau, tương thích ngược `filters` phẳng) (A4).
   - Bổ sung mệnh đề `having` tách riêng khỏi `filters` để lọc sau tổng hợp (`HAVING SUM(...) > :b0`) (A3) và `Filtered Measure` (`CASE WHEN`) cho đếm có điều kiện + cảnh báo fan-out khi join `1:N` (A8).
   - Tích hợp **Value Indexing / Entity Linking** (`sample_values` từ `shared_lov` hoặc top distinct values có cache) vào prompt và gợi ý giá trị gần đúng khi truy vấn trả về 0 dòng (B2, C).

3. **Đợt 3 (Bước 3 — Analytics nâng cao: Tỉ trọng %, So sánh kỳ PoP, Top-N mỗi nhóm & Kho Verified Queries / Synonyms):**
   - Bổ sung `calculations` (`PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD`) (A1) và `rank_spec` (`ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...)`) cho bài toán Top-N trong từng nhóm (A2) trên cả Oracle 19c và SQLite.
   - Bổ sung từ điển đồng nghĩa nghiệp vụ (`ai_synonyms`), ưu tiên cột canonical (`ai_preferred`) (B3, B4, B5) và **Verified Query Repository** (few-shot intent chuẩn theo Semantic Model) để nâng độ chính xác cho cả model local nhỏ (`qwen2.5:7b`).

## Phạm vi
- `app/schemas/semantic_query.py`, `app/schemas/ai_analyst.py`
- `app/engine/semantic_planner.py`, `app/engine/semantic_sql.py`, `app/engine/ai_analyst_planner.py`
- `app/services/semantic_query.py`, `app/services/ai_analyst.py`
- `app/repo/ai_analyst_repo.py`, `app/db/metadata.py` & Alembic migration (nếu bổ sung bảng Verified Queries / cột cấu hình ở Đợt 3)
- `app/ui/pages/ai_analyst.py` (hiển thị `warnings[]`, `clarify_message` và gợi ý giá trị khi 0 dòng)
- `tests/unit/test_ai_analyst_planner.py`, `tests/unit/test_ai_analyst_service.py`, `tests/unit/test_semantic_sql_compiler.py`

## Ngoài phạm vi
- Không cho phép LLM sinh Raw SQL chạy trực tiếp ngoài `resolve_semantic_plan` → `compile_semantic_query` → `check_report_sql`.
- Không thay đổi kiến trúc giao diện Master–Detail tổng thể của `/ai-analyst`.

## Thiết kế
- `designs/tokens.json`, `.agents/rules/ui-dash.md`, `.agents/rules/security.md`.

## Spec liên quan
- `docs/PRD.md`, `docs/specs/02_security_rbac.md`, `docs/specs/04_execution_worker_retention.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/engine/semantic_planner.py`, `app/engine/semantic_sql.py`, `app/engine/sql_dialect.py`, `app/engine/sql_guard.py`: lõi Semantic Query Compiler hỗ trợ AST, bind param, RLS và dialect Oracle/SQLite.
  - `app/engine/ai_analyst_planner.py`, `app/services/ai_analyst.py`: tầng chuyển đổi ngôn ngữ tự nhiên sang `SemanticQueryIntent` + self-correction.
  - `app/services/report_param.py` & `recon_rpt_shared_lov`: cơ chế nạp và cache danh mục giá trị (LOV) từ Data Source.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Snowflake Cortex Analyst** | Dùng YAML Semantic Model giàu `synonyms`, `sample_values` (Value Indexing), `verified_queries` (few-shot) và cơ chế trả `interpretation` / `warnings` minh bạch thay vì đoán mò. | Phụ thuộc hạ tầng Snowflake Cortex Search riêng. | Áp dụng `sample_values` cache nhẹ, `ai_synonyms`, `verified_queries` và mảng `warnings[]` / trạng thái `CLARIFY`–`UNSUPPORTED`. |
| **Databricks AI/BI Genie** | Truyền trạng thái có cấu trúc của lượt hỏi trước (`Stateful Follow-up`), tự động sampling giá trị cột và phân rã câu hỏi phức tạp. | Tốn nhiều lượt gọi LLM nếu tách agent quá nhỏ cho model 7B local. | Gộp vào 1 lượt JSON chuẩn có `last_ok_intent_json` và `intent_status` để giữ tốc độ trên Ollama CPU. |
| **Looker Conversational Analytics / Cube.dev** | Biểu diễn filter dạng cây `AND`/`OR`, tách `HAVING` khỏi `WHERE`, hỗ trợ post-calculation (`% of total`, `PoP`) và `ROW_NUMBER` partition ngay trong IR an toàn. | Schema IR sâu hơn cần validator chặt. | Mở rộng `SemanticQueryIntent` với `FilterGroup`, `having`, `calculations` và `rank_spec` biên dịch deterministic sang Oracle/SQLite. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - `FilterGroup`, `having`, `calculations` (`PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD`) và `rank_spec` nằm ngay trong `semantic_query.py` / `semantic_planner.py` / `semantic_sql.py` để cả **Report Studio** lẫn **AI Analyst** cùng dùng lại.
    - Helper sampling giá trị distinct của dimension (`sample_dimension_values`) dùng chung hạ tầng `open_semantic_source` + cache LRU có kiểm soát timeout.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Danh sách toán tử whitelist (`FILTER_OPERATORS`), hàm tổng hợp (`AGGREGATIONS`) và loại phép tính post-aggregation (`PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD`) bắt buộc cố định ở tầng compiler để đảm bảo 0% SQL Injection qua `sql_guard`.

## Quyết định kiến trúc
1. **Không bao giờ âm thầm sửa làm sai lệch ngữ nghĩa**: `_sanitize_intent_dict` chỉ chuẩn hóa cú pháp JSON (vd bọc list 1 phần tử cho `IN`) và ghi nhận mọi điều chỉnh vào `warnings[]`; nếu thiếu thông tin hoặc vượt phạm vi (hỏi chéo 2 model, nhiều câu hỏi độc lập) thì trả `CLARIFY` / `UNSUPPORTED`.
2. **Mở rộng Semantic IR thay vì cho LLM viết Raw SQL**: Toàn bộ `OR` lồng nhau, `HAVING`, `<>`/`NOT_IN`/`CONTAINS`, `PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD` và `Top-N per group` đều biên dịch qua `_Binder` (`:b0`, `:b1`...) và đi qua `check_report_sql`.
3. **Bảo toàn tương thích ngược 100%**: Mọi `SemanticQueryIntent` cũ (dùng `filters` phẳng, không có `having`/`calculations`/`rank_spec`) vẫn chạy nguyên vẹn không cần migrate dữ liệu lịch sử.

## Các bước

### Bước 1 — Đợt 1: Ngữ cảnh thời gian động, Multi-turn Intent State, Minh bạch Sanitize/Clarify & Vận hành (A6, A7, B1, C, D, E)
- Làm:
  - Mở rộng `RELATIVE_DATE_VALUES` (16 mốc chuẩn BI) trong `app/schemas/semantic_query.py` và biên dịch đầy đủ trong `app/engine/semantic_sql.py`.
  - Cập nhật `app/schemas/ai_analyst.py` (`intent_status`, `clarify_message`, `warnings`, `CANCELLED`).
  - Cập nhật `app/engine/ai_analyst_planner.py`: inject `TODAY` (`Asia/Ho_Chi_Minh`) + `RELATIVE_DATE_VALUES` vào prompt; nhận `previous_intent` cho hội thoại nối tiếp; ghi `warnings[]` thay vì nuốt lỗi trong `_sanitize_intent_dict`; bỏ ghi đè cứng `chart_type` theo từ khóa; nâng `max_corrections=2`.
  - Cập nhật `app/services/ai_analyst.py` & `app/ui/pages/ai_analyst.py`: truyền `last_ok_intent` vào planner, đổi key cache `_LIVE_QUERY_RESULTS` thành `(msg_id, username)`, hỗ trợ `FALLBACK_PROVIDER_ID`, hiển thị `warnings` và `clarify_message` trên UI.
- Test viết trước: Unit test trong `tests/unit/test_ai_analyst_planner.py` và `tests/unit/test_ai_analyst_service.py` cho B1, A6, A7, C, D, E.
- Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_planner.py tests/unit/test_ai_analyst_service.py -q` → xanh.

### Bước 2 — Đợt 2: Filter Tree (`AND`/`OR`), `HAVING`, Toán tử đầy đủ, Filtered Measure & Value Resolution (A3, A4, A5, A8, B2, C)
- Làm:
  - Mở rộng `app/schemas/semantic_query.py`, `app/engine/semantic_planner.py`, `app/engine/semantic_sql.py`: thêm toán tử `<>`, `>`, `<`, `NOT_IN`, `NOT_NULL`, `CONTAINS`, `NOT_CONTAINS`, `LIKE_SUFFIX`; thêm `FilterGroup` (`AND`/`OR` đệ quy); thêm `having` (lọc trên measure sau `GROUP BY`); thêm `filter` cục bộ trên `QueryMeasureSelection` (`CASE WHEN`) và cảnh báo fan-out `1:N`.
  - Cập nhật `app/engine/ai_analyst_planner.py` & `app/services/ai_analyst.py`: nạp `sample_values` (cache LRU an toàn) cho cột dimension `STRING` đưa vào prompt và gợi ý giá trị gần đúng khi kết quả trả về 0 dòng.
- Test viết trước: Unit test biên dịch SQL (Oracle & SQLite) cho `FilterGroup` `OR`, `HAVING`, các toán tử mới, `Filtered Measure` và entity value suggestion khi 0 dòng.
- Kiểm tra: `uv run pytest tests/unit/test_ai_analyst_planner.py tests/unit/test_semantic_sql_compiler.py -q` → xanh.

### Bước 3 — Đợt 3: Tỉ trọng %, So sánh kỳ (PoP), Top-N mỗi nhóm (`ROW_NUMBER`) & Verified Queries / Synonyms (A1, A2, B3, B4, B5)
- Làm:
  - Mở rộng `SemanticQueryIntent`, `resolve_semantic_plan` và `compile_semantic_query` hỗ trợ `calculations` (`PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD`) và `rank_spec` (`ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...)`) tương thích cả Oracle 19c và SQLite.
  - Bổ sung hỗ trợ `ai_synonyms` / `ai_preferred` và **Verified Query Repository** (lưu cặp câu hỏi mẫu ↔ intent chuẩn theo Semantic Model, tự động chèn few-shot vào `_build_system_prompt()`).
  - Chạy toàn bộ static gates (`typecheck`, `lint`, `security-check`, `memory-check`, `schema-introspect --check` nếu có migration) và `ponytail-review`.
- Test viết trước: Unit test thực thi thật trên SQLite cho `PCT_OF_TOTAL`, `PERIOD_OVER_PERIOD`, `Top-N per group`, synonym matching và verified query few-shot.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` → xanh.

## Chấp nhận khi
- [ ] Bao phủ đầy đủ toàn bộ các điểm A1–A8, B1–B5, C, D, E với test tự động chứng minh cả Oracle dialect lẫn thực thi SQLite.
- [ ] Không còn hành vi âm thầm đổi nghĩa filter/chart/limit; mọi giả định hoặc từ chối ngoài phạm vi đều minh bạch trên UI và trace.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check` và toàn bộ unit/integration tests xanh 100%; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [ ] Đợt 1 & Đợt 2 không thay đổi database schema (tương thích ngược JSON Intent).
- [ ] Đợt 3: nếu thêm bảng `RECON_AI_ANALYST_VERIFIED_Q` để lưu Verified Queries theo Semantic Model, thực hiện đủ quy trình Alembic migration (SQLite + Oracle) + `uv run poe schema-introspect` + drift = 0.

## Câu hỏi mở
- _Không có (toàn bộ 3 đợt đã được người dùng xác nhận triển khai tuần tự)._
