# Tiến độ — 1012-ai-analyst-accuracy-and-semantic-sql

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Đợt 1: Ngữ cảnh thời gian động, Multi-turn Intent State, Minh bạch Sanitize/Clarify & Vận hành (A6, A7, B1, C, D, E) | ✅ | 2026-12-15 | 045fb24 + 0eaae88 |
| 2 | Đợt 2: Filter Tree (`AND`/`OR`), `HAVING`, Toán tử đầy đủ, Filtered Measure & Value Resolution (A3, A4, A5, A8, B2, C) | ✅ | 2026-12-15 | 045fb24 + 0eaae88 |
| 3 | Đợt 3: Tỉ trọng %, So sánh kỳ (PoP), Top-N mỗi nhóm (`ROW_NUMBER`) & Verified Queries / Synonyms (A1, A2, B3, B4, B5) | ✅ | 2026-12-15 | 045fb24 + 0eaae88 |

## Nhật ký
- **2026-12-15**: Hoàn tất Đợt 1 (16 mốc RELATIVE_DATE, ngữ cảnh TODAY giờ VN, previous_intent multi-turn, CLARIFY/UNSUPPORTED, warnings minh bạch, tôn trọng chart_type LLM, khóa cache theo (msg_id, username) và fallback provider) và bắt đầu Đợt 2.
- **2026-12-15 (hoàn thiện)**: Sửa 2 lỗi gãy của 045fb24 (thiếu bảng `RECON_AI_ANALYST_VERIFIED_Q` + cột `AI_SYNONYMS` trong metadata; `_filter_predicate` bị nát), khôi phục `FieldUpdateDTO` bị cắt cụt, sửa rank_spec qualify alias, fallback provider mã lỗi, verified query NameError, cache UI thiếu username. Bổ sung test checklist (266 targeted passed), lint/typecheck/security/schema-introspect đạt. Theo yêu cầu user không chạy full suite.
- **2026-12-15 (follow-up tối ưu prompt)**: Nén system prompt mẫu 22 field từ 4.402 xuống 3.129 ký tự, giới hạn sample/verified queries/previous_intent/history, thêm quy tắc limit mặc định 10000; Gemini chat dùng thinkingBudget 0 cho Flash/latest, 512 cho Pro (ghi đè qua extra_config) và hạ maxOutputTokens theo ngân sách intent. Kiểm chứng targeted, không chạy full suite theo yêu cầu user.
- **2026-12-15 (follow-up Matrix)**: Thêm nút Ma trận trên toolbar `/ai-analyst` (icon `lucide:grid-3x3` như Report Studio), LLM chọn được `MATRIX`/`matrix` cho câu hỏi ma trận/bảng chéo, pivot server-side tái sử dụng Matrix của Report Studio (chiều đầu + chiều từ thứ 3 làm hàng, chiều thứ 2 làm cột, measure/calculation làm giá trị; hiển thị giới hạn 50 hàng x 20 cột, nạp tối đa 1.000 dòng tổng hợp), thiếu 2 chiều/1 chỉ số thì fallback Bảng kèm warning, xuất Excel/Word dạng ma trận không giới hạn 50x20. Kiểm chứng targeted, không chạy full suite theo yêu cầu user.
- **2026-12-15 (follow-up alias)**: LLM đặt alias tiếng Việt có dấu làm validation `SemanticQueryIntent` chết cả câu hỏi; sanitize nay tự chuẩn hóa mọi alias về ASCII snake_case (bỏ dấu, ký tự lạ thành `_`, bắt đầu bằng chữ, tối đa 128 ký tự, rỗng thì lấy field/measure code), dedupe hậu tố khi trùng sau chuẩn hóa và remap nhất quán tham chiếu trong sorts/calculations/rank_spec, ghi warnings minh bạch; prompt thêm quy tắc alias ASCII không dấu trong ngân sách đã tối ưu. Kiểm chứng targeted, không chạy full suite theo yêu cầu user.
