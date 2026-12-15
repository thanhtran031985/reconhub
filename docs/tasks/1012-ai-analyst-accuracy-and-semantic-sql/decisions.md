# Quyết định — 1012-ai-analyst-accuracy-and-semantic-sql

| Ngày | Quyết định | Lý do | Ảnh hưởng spec/thiết kế |
|---|---|---|---|
| 2026-12-15 | `ai_preferred` suy ra từ `ai_synonyms` (có synonyms thì preferred, +điểm khi chọn field, ghi trong prompt) thay vì cột `AI_PREFERRED` riêng | Migration 0047 đã push, tránh sửa migration đã phát hành; vẫn đạt mục tiêu chọn đúng cột trùng nhãn | Lệch nhỏ so với task.md Đợt 3, không đổi schema |
| 2026-12-15 | `SAME_PERIOD_LAST_YEAR` dùng LAG theo date_part (MONTH=12, QUARTER=4, YEAR=1); date_part khác báo lỗi validation rõ ràng | Tránh so kỳ sai âm thầm với grain ngày/tuần | PERIOD_OVER_PERIOD yêu cầu dimension thời gian tháng/quý/năm cho chế độ cùng kỳ năm trước |
| 2026-12-15 | TC-REG-03 chạy targeted tests thay full suite | Yêu cầu user 15/12/2026 | Checklist ghi rõ, không khẳng định full suite xanh |

## Câu hỏi còn mở
- _Không có._
