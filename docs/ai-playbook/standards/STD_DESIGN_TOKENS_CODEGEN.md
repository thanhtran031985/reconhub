# Hệ thống Design Tokens đơn nguồn sự thật và Code-gen Sáng/Tối

- Mã: `STD_DESIGN_TOKENS_CODEGEN`
- Danh mục: `DESIGN_SYSTEM`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Quản lý màu sắc, khoảng cách, bo góc và kích thước bố cục từ một file tokens.json duy nhất rồi sinh tự động CSS variables và theme framework, tuyệt đối không viết hex/px cứng trong page.

## Chuỗi sinh mã từ Design Tokens
- Nguồn sự thật duy nhất: `designs/tokens.json` (chỉ đọc với AI khi code page).
- Sinh tự động `tokens.css` (CSS variables cho cả `:root` và `[data-theme=dark]`), `theme.py` / `tailwind.config` và `DESIGN_SYSTEM.md`.
- Quy tắc nghiêm ngặt: cấm màu hex (`#xxxxxx`), cấm `px` cứng lặp lại trong code trang, cấm dùng emoji trang trí và dấu chấm than trong thông điệp giao diện.
- Trạng thái luôn thể hiện bằng bộ ba: màu ngữ nghĩa + icon thống nhất (bộ `lucide:`) + nhãn chữ rõ ràng.
- Số liệu tài chính, mã định danh và SQL bắt buộc dùng font monospace và `tabular-nums`.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Chỉ dùng màu sắc để phân biệt trạng thái Khớp và Lệch**: Người dùng mù màu hoặc in đen trắng không phân biệt được trạng thái nghiệp vụ. (Phòng tránh: Luôn kết hợp Badge màu ngữ nghĩa + icon + văn bản tiếng Việt rõ ràng.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Viết màu nền trắng/xám cứng khiến vỡ hoàn toàn Dark Mode**: Chữ bị tàng hình hoặc thẻ trắng chói khi người dùng chuyển sang giao diện tối. (Phòng tránh: Dùng 100% biến CSS từ tokens và bổ sung unit test kiểm tra tự động cấm hex trong page.)
