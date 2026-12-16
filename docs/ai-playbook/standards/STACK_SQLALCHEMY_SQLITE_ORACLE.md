# Stack Pack — SQLAlchemy 2 Core + Alembic Dual-Dialect (SQLite WAL và Oracle)

- Mã: `STACK_SQLALCHEMY_SQLITE_ORACLE`
- Danh mục: `AGENT_RULE`
- Tầng: `STACK_PACK`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Gói chuẩn CSDL kép SQLite WAL + Oracle Thin: DecimalText/JsonText, tên bảng/cột HOA <= 30 ký tự, Alembic batch mode, không dùng res.lastrowid, chia lô IN với chunked_ints và tách notify ra sau commit.

## Quy chuẩn Dual-Dialect SQLite và Oracle
- **Định nghĩa một nơi tại `app/db/metadata.py`**: Tên bảng/cột viết HOA, tối đa 30 ký tự để tương thích mọi phiên bản Oracle.
- **Kiểu dữ liệu an toàn**: Tiền tệ dùng `DecimalText` (TEXT trên SQLite, `NUMBER(38,4)` trên Oracle); JSON dùng `JsonText` (TEXT / `CLOB IS JSON`); thời gian lưu UTC naive.
- **SQLite vận hành bền vững**: Bật `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=30000`, dùng `BEGIN IMMEDIATE` cho luồng đọc-rồi-ghi.
- **Bài học bắt buộc (`DB-002`)**:
  1. Không dùng `res.lastrowid` trong migration hoặc repo (trên Oracle trả về chuỗi ROWID gây lỗi ép kiểu `int`).
  2. Chia lô mệnh đề `IN (...)` tối đa 900 phần tử bằng `chunked_ints` để tránh lỗi `ORA-01795`.
  3. Tách các lời gọi `notify_user` mở kết nối ghi riêng ra NGOÀI khối `eng.begin()` để tránh lỗi `SQLite database is locked`.
  4. Trong Alembic `downgrade` với SQLite batch mode, xóa check constraint trước khi xóa cột.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Dùng kiểu float lưu tiền tệ hoặc số lượng kế toán**: Sai số dấu phẩy động làm lệch tổng tiền khi đối soát số lượng lớn. (Phòng tránh: Lưu Decimal xuyên suốt từ đọc Excel, tính toán đến CSDL và xuất báo cáo.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Dùng res.lastrowid hoặc danh sách IN vượt quá 1000 phần tử trên Oracle**: Chạy xanh trên SQLite nhưng sập ngay khi triển khai lên Oracle (`DB-002`). (Phòng tránh: Dùng `inserted_primary_key` / truy vấn lại theo khóa duy nhất và luôn bọc `IN` bằng `chunked_ints`.)
2. **[HIGH] Mở transaction ghi phụ bên trong transaction chính trên SQLite**: Gây khóa chéo `database is locked` khi gửi thông báo trong lúc đang lưu nghiệp vụ. (Phòng tránh: Gom danh sách sự kiện thông báo trong RAM rồi gọi gửi sau khi transaction chính commit xong.)
