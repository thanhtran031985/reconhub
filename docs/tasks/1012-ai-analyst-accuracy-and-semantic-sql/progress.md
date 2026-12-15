# Tiến độ — 1012-ai-analyst-accuracy-and-semantic-sql

Trạng thái: 🔄

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Đợt 1: Ngữ cảnh thời gian động, Multi-turn Intent State, Minh bạch Sanitize/Clarify & Vận hành (A6, A7, B1, C, D, E) | ✅ | 2026-12-15 |  |
| 2 | Đợt 2: Filter Tree (`AND`/`OR`), `HAVING`, Toán tử đầy đủ, Filtered Measure & Value Resolution (A3, A4, A5, A8, B2, C) | 🔄 | 2026-12-15 |  |
| 3 | Đợt 3: Tỉ trọng %, So sánh kỳ (PoP), Top-N mỗi nhóm (`ROW_NUMBER`) & Verified Queries / Synonyms (A1, A2, B3, B4, B5) | ⬜ |  |  |

## Nhật ký
- **2026-12-15**: Hoàn tất Đợt 1 (16 mốc RELATIVE_DATE, ngữ cảnh TODAY giờ VN, previous_intent multi-turn, CLARIFY/UNSUPPORTED, warnings minh bạch, tôn trọng chart_type LLM, khóa cache theo (msg_id, username) và fallback provider) và bắt đầu Đợt 2.
