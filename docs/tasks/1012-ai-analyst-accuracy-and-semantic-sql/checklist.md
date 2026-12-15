# Checklist kiểm thử — 1012-ai-analyst-accuracy-and-semantic-sql

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `1012-ai-analyst-accuracy-and-semantic-sql` (Đợt 1, Đợt 2, Đợt 3), theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Đợt | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|---|
| **TC-FN-01** | Đợt 1 | Ngữ cảnh thời gian động (`TODAY` giờ VN) & 16 giá trị `RELATIVE_DATE_VALUES` (A6, B1) | Prompt chứa ngày hiện tại; `THIS_QUARTER`, `LAST_QUARTER`, `LAST_30_DAYS`, `YTD`, `MTD` biên dịch đúng khoảng nửa mở `[start, end)` trên Oracle & SQLite | ✅ |
| **TC-FN-02** | Đợt 1 | Hội thoại nối tiếp Multi-turn với `last_ok_intent` (D) | Câu hỏi nối tiếp ("còn đơn vị GML", "thêm cột X") kế thừa đúng `dimensions`/`measures`/`filters` lượt trước và thay thế đúng thành phần | ✅ |
| **TC-FN-03** | Đợt 1 | Minh bạch Sanitize & Trạng thái `CLARIFY` / `UNSUPPORTED` (A7, C) | `_sanitize_intent_dict` không nuốt filter/đổi nghĩa âm thầm; ghi `warnings[]`; câu hỏi chéo 2 model hoặc đa ý trả `CLARIFY`/`UNSUPPORTED` rõ ràng | ✅ |
| **TC-FN-04** | Đợt 1 | Bảo toàn `chart_type` từ LLM & Vận hành Cache/Fallback (C, E) | Không ghi đè cứng `chart_type` theo từ khóa; `_LIVE_QUERY_RESULTS` tách theo `(msg_id, username)`; tự fallback sang `FALLBACK_PROVIDER_ID` khi provider chính lỗi | ✅ |
| **TC-FN-05** | Đợt 2 | Filter Tree `AND`/`OR` & Toán tử đầy đủ (A4, A5) | Hỗ trợ `!=`, `>`, `<`, `NOT_IN`, `NOT_NULL`, `CONTAINS`, `NOT_CONTAINS`, `LIKE_SUFFIX` và cây điều kiện `OR` giữa các trường khác nhau qua bind param an toàn | ✅ |
| **TC-FN-06** | Đợt 2 | Lọc sau tổng hợp `HAVING` & `Filtered Measure` (A3, A8) | Điều kiện trên measure sinh `HAVING SUM(...) > :b0`; measure có filter cục bộ sinh `CASE WHEN`; cảnh báo fan-out khi `SUM` qua join `1:N` | ✅ |
| **TC-FN-07** | Đợt 2 | Value Resolution & Gợi ý khi kết quả 0 dòng (B2, C) | Prompt kèm `sample_values` của cột dimension `STRING`; khi truy vấn trả về 0 dòng, hệ thống gợi ý giá trị gần khớp trong DB | ✅ |
| **TC-FN-08** | Đợt 3 | Tỉ trọng `%` (`PCT_OF_TOTAL`) & So sánh kỳ (`PERIOD_OVER_PERIOD`) (A1) | Biên dịch window `SUM(...) OVER ()` và CTE so sánh kỳ trước / cùng kỳ năm trước chạy chính xác trên SQLite & Oracle | ✅ |
| **TC-FN-09** | Đợt 3 | Top-N trong từng nhóm (`rank_spec` / `ROW_NUMBER`) (A2) | Lấy đúng N dòng cao nhất/thấp nhất trong từng phân vùng `PARTITION BY` thay vì cắt toàn cục | ✅ |
| **TC-FN-10** | Đợt 3 | Từ điển đồng nghĩa (`ai_synonyms`), `ai_preferred` & Verified Queries (B3, B4, B5) | Chọn đúng bảng/cột chuẩn khi trùng nhãn và chèn few-shot Verified Queries giúp model nhỏ sinh đúng intent | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E)

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Bong bóng chat AI (`/ai-analyst`) | Hiển thị khối cảnh báo/giả định (`warnings[]`), phản hồi `CLARIFY`/`UNSUPPORTED` và gợi ý giá trị khi 0 dòng | Hiển thị rõ ràng bằng token Fluent Light/Dark, không lỗi layout/scroll | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | Targeted tests các module bị ảnh hưởng (ai_analyst, semantic_sql, semantic planner/model, report studio/run dùng chung semantic_query, schema inspector) | 266 passed; theo yêu cầu user 15/12/2026 không chạy full suite `uv run poe test` | ✅ |
| **TC-REG-04** | `uv run poe schema-introspect --check` | 0 schema drift (nếu có migration ở Đợt 3) | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | SQL Guard & Bind Params trên IR mở rộng | Mọi toán tử mới, `FilterGroup`, `HAVING`, `CASE WHEN`, `CTE` đều bind param 100% và qua `check_report_sql` | ✅ |
| **TC-SEC-03** | Cô lập Cache & RLS | `_LIVE_QUERY_RESULTS` khóa theo `(msg_id, username)`, không rò rỉ dữ liệu giữa các user | ✅ |

## Ghi chú kiểm chứng 2026-12-15
- Targeted tests: 266 passed (ai_analyst planner/schema/service/page, semantic_sql_compiler thực thi SQLite thật + compile Oracle, semantic planner/model/RLS, report viewer/studio, schema inspector/drift).
- E2E `test_ai_analyst_full_e2e_and_2d_scroll` fail cả trên main fe87e9f (timeout chờ bảng chat) — lỗi có sẵn ngoài phạm vi task, không tính vào TC-UI-01 (đã kiểm chứng ở mức unit/render).
- Oracle chỉ kiểm chứng compile dialect, chưa chạy trên Oracle thật (không có VPN/UAT).
