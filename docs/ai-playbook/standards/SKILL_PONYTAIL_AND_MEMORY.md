# Cổng Review Ponytail và Kho Trí nhớ Học tập Dự án (bai-hoc V2)

- Mã: `SKILL_PONYTAIL_AND_MEMORY`
- Danh mục: `AGENT_SKILL`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Kết hợp `ponytail-review` (đọc cả caller/callee theo 6 trục chất lượng) với kho tri thức Git-native `docs/ai-memory/` để dự án càng code càng ít lặp lỗi cũ.

## 6 trục rà soát của `ponytail-review`
1. **Đúng logic**: Biên dữ liệu, trạng thái chuyển tiếp, race condition.
2. **An toàn**: RBAC server-side, XSS, SQL injection, lộ secret.
3. **Chịu tải thực tế**: 0 N+1, chia lô IN, không khóa bảng lâu.
4. **Đủ test cho nhánh rủi ro**: Test bao phủ cả nhánh lỗi và phân quyền.
5. **Tốc độ**: Không reflection/quét thừa lặp lại.
6. **Gọn nhẹ**: Không copy-paste helper, không thêm lớp trừu tượng thừa.

## Vòng đời kho `bai-hoc` V2 (`docs/ai-memory/`)
- Trước khi code: `tra-cuu` theo đường dẫn file và công nghệ, nạp có chọn lọc các bài học `active`.
- Sau khi sửa lỗi gốc: kiểm tra trùng bằng `detect_duplicates.py`, ưu tiên thêm regression guard tự động, chạy `memory-reindex` và `memory-check`.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Ghi bài học dài dòng cảm tính không có bằng chứng tái hiện**: Làm nhiễu kho tri thức khiến AI tuân theo các luật sai hoặc lỗi thời. (Phòng tránh: Chỉ thăng hạng `active` khi có nguyên nhân gốc xác minh và regression guard tự động.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Chỉ review phần diff mà không đọc caller và callee liên quan**: Bỏ sót tác dụng phụ khi đổi chữ ký hàm, định dạng trả về hoặc cấu trúc Store. (Phòng tránh: Bắt buộc đọc đầy đủ ngữ cảnh gọi hàm và đạt `Must fix = 0`, `Should fix = 0` trước khi đóng task.)
