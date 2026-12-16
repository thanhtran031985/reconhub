# Kiến trúc phân tầng một chiều 6 lớp và Hợp đồng ServiceResult

- Mã: `STD_ARCHITECTURE_6LAYER`
- Danh mục: `ARCHITECTURE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Tách rạch ròi UI/Routes -> Services (Ctx + RBAC + Audit + ServiceResult) -> Pure Engine -> Repo/DB -> Worker để giữ logic nghiệp vụ kiểm thử được 100% và dễ chuyển đổi Tech Stack.

## Luồng phụ thuộc một chiều
1. **UI / Routes (`app/ui`, `app/routes`)**: Chỉ lấy ngữ cảnh người dùng (`ctx`), validate đầu vào bằng schema, gọi Service và hiển thị kết quả. Cấm chứa SQL hoặc nghiệp vụ rẽ nhánh phức tạp.
2. **Services (`app/services`)**: Điểm vào duy nhất cho nghiệp vụ. Tự kiểm quyền `require_role`/`require_menu`, mở transaction, gọi Pure Engine + Repo, ghi `AUDIT_LOG` cùng transaction và luôn trả `ServiceResult{ok, data | code, message, details}`.
3. **Pure Engine (`app/engine`)**: Hàm thuần nhận dữ liệu/DTO, trả kết quả deterministic. Không đụng DB, không đọc env, không phụ thuộc framework UI.
4. **Repository & DB (`app/repo`, `app/db`)**: Cô lập truy vấn SQL và khác biệt dialect (SQLite/Oracle/Postgres) vào một nơi duy nhất.
5. **Schemas & Errors (`app/schemas`)**: Hợp đồng DTO bất biến và bảng mã lỗi tập trung.
6. **Worker (`worker/`)**: Xử lý mọi tác vụ nặng quá 2 giây qua hàng đợi bền vững trong DB.

## Khóa lạc quan và Audit
Mọi bản ghi cấu hình quan trọng dùng cột `ROW_VERSION` kiểm tra xung đột cập nhật đồng thời, không cho exception kỹ thuật lọt ra giao diện.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Đặt quy tắc nghiệp vụ hoặc kiểm quyền chỉ ở giao diện**: Người dùng hoặc request API trực tiếp có thể vượt qua nút bị ẩn để sửa/xóa dữ liệu trái phép. (Phòng tránh: Mọi thao tác ghi phải kiểm quyền server-side ở tầng Service trước khi chạm DB.)
2. **[HIGH] Ghi Audit Log ở transaction tách rời sau nghiệp vụ**: Nếu tiến trình dừng đột ngột giữa chừng, dữ liệu đã đổi nhưng mất hoàn toàn dấu vết kiểm toán. (Phòng tránh: Ghi bản ghi Audit Log trong cùng transaction với thao tác tạo/sửa/xóa chính.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Gọi tác vụ xử lý lâu trực tiếp trong HTTP/UI callback**: Gây timeout request, khóa worker web và treo giao diện người dùng. (Phòng tránh: Đẩy mọi tác vụ trên 2 giây sang bảng hàng đợi Worker kèm tiến độ trạng thái.)
2. **[MEDIUM] Truy vấn N+1 trong vòng lặp render danh sách**: Hiệu năng sụp đổ khi dữ liệu tăng lên hàng trăm bản ghi hoặc chạy qua VPN. (Phòng tránh: Gom batch query theo danh sách ID (có chia lô IN) tại Repo trước khi lắp ráp DTO.)
