# Mẫu Prompt REFACTOR-WITH-GUARD — Tái cấu trúc an toàn không vỡ hợp đồng

- Mã: `PROMPT_REFACTOR_WITH_GUARD`
- Danh mục: `PROMPT_TEMPLATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Tách module, gom helper dùng chung và loại bỏ hardcode mà vẫn bảo toàn 100% hành vi nhờ bộ characterization/golden tests chạy trước và sau tái cấu trúc.

## Nguyên tắc Refactor an toàn
- Không vừa refactor cấu trúc vừa thay đổi hành vi nghiệp vụ trong cùng một bước.
- Khóa hành vi hiện tại bằng bộ test đặc trưng trước khi di chuyển hoặc gộp hàm.
- Quét toàn bộ caller trên toàn repository để không bỏ sót chữ ký hàm cũ.

## Khuôn Prompt cốt lõi

# CHẾ ĐỘ: REFACTOR-WITH-GUARD — TÁI CẤU TRÚC AN TOÀN

Dự án: `{{project_name}}` | Module mục tiêu: `{{entity_name}}` | CSDL: `{{db_dialect}}`

## Trình tự thực hiện
1. Quét toàn bộ caller và test đang phụ thuộc vào module mục tiêu.
2. Bổ sung test bảo vệ hợp đồng đầu vào/đầu ra nếu vùng code chưa đủ độ phủ.
3. Tách logic thuần sang tầng Engine, gom cấu hình lặp vào registry/helper dùng chung, xóa mã chết.
4. Không thay đổi hành vi nghiệp vụ ngoài phạm vi yêu cầu.
5. Xác minh 100% test cũ và mới xanh, typecheck strict và lint đạt 0 cảnh báo.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Đổi âm thầm mã lỗi hoặc định dạng xuất khi dọn dẹp code**: Làm hỏng các hệ thống tích hợp hoặc kịch bản kiểm thử phụ thuộc vào mã lỗi cũ. (Phòng tránh: Giữ nguyên hợp đồng DTO và mã lỗi trừ khi có quyết định thay đổi tường minh.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Tách quá nhiều lớp trừu tượng giả cho trường hợp chỉ dùng 1 lần**: Tăng độ phức tạp đọc hiểu mà không mang lại lợi ích tái sử dụng thực tế. (Phòng tránh: Chỉ tổng quát hóa khi có từ 2 điểm sử dụng thật hoặc registry mở rộng rõ ràng.)
