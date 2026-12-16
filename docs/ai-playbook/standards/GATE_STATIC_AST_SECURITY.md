# Cổng kiểm định tĩnh, AST Hygiene Guards và Security Check tự động

- Mã: `GATE_STATIC_AST_SECURITY`
- Danh mục: `QUALITY_GATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Chuỗi kiểm định tự động chạy trước mọi commit: mypy strict, ruff, security-check, schema-introspect --check, memory-check và AST guards chặn tái diễn lỗi UI/DB.

## Bộ lệnh Quality Gate bắt buộc xanh 100%
1. **Kiểm kiểu tĩnh**: `uv run poe typecheck` (`mypy --strict`).
2. **Lint & Format**: `uv run poe lint` (`ruff check`).
3. **Bảo mật tự động**: `uv run poe security-check` (6 nhóm SEC-01..SEC-06: quét secret, cấm đọc `.env`, kiểm `argon2id`, chống SQL injection, che mật khẩu Data Source, baseline phiên/upload).
4. **Đồng bộ Schema**: `uv run poe schema-introspect --check` (bắt buộc 0 drift).
5. **Toàn vẹn kho bài học**: `uv run poe memory-check` (schema YAML, link nội bộ, quét secret).
6. **AST Hygiene Guards**: Tự động quét mã nguồn UI phát hiện import chéo trang (`UI-001`), trộn Input tĩnh/động (`CAND-UI-005`), ID `-body` trong Modal (`CAND-UI-004`), màu hex, emoji và dấu chấm than.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Bỏ qua cảnh báo linter hoặc tắt kiểm tra bảo mật để đi nhanh**: Mở cửa cho lỗi lộ bí mật, SQL injection hoặc lệch schema lọt lên môi trường thật. (Phòng tránh: Đưa toàn bộ 6 cổng kiểm định vào quy trình đóng task bắt buộc và CI.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Chỉ ghi quy tắc bằng văn bản mà không chuyển thành AST test tự động**: AI vẫn có thể vi phạm quy tắc cũ khi ngữ cảnh dài hoặc ở phiên làm việc mới. (Phòng tránh: Mỗi lỗi lặp lại từ 2 lần phải được mã hóa thành một unit test quét AST.)
