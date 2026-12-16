# Chuẩn E2E Playwright Bấm đủ 100% Action và Đo Main Thread rAF < 1500 ms

- Mã: `GATE_PLAYWRIGHT_FULL_ACTION_E2E`
- Danh mục: `QUALITY_GATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Kiểm thử trình duyệt thực tế cho mọi màn hình mới: kiểm kê và bấm 100% nút/bộ lọc/menu/modal, đo phản hồi main thread rAF dưới 1500 ms, xác minh 0 cuộn toàn trang và Sáng/Tối.

## Kỷ luật E2E Full-Action
1. **Kiểm kê 100% component có action** vào `checklist.md`: nút header, ô tìm kiếm, bộ lọc dropdown, tab, nút trên dòng, mọi mục trong context menu 3 chấm, nút trong Modal/Drawer và EmptyState.
2. **Bấm thử toàn bộ trên trình duyệt thật** (Playwright) ở cả `1440x900` và `1366x768`, cả Light và Dark mode.
3. **Đo phản hồi Main Thread**: Dùng `requestAnimationFrame` xác nhận UI không bị đóng băng (`< 1500 ms`) và chờ hết spinner/callback dây chuyền trước khi khẳng định trạng thái.
4. **Kiểm chứng cuộn**: `document.documentElement.scrollHeight <= innerHeight`, 0 tràn ngang, và kiểm chứng thật `scrollTop` của từng vùng cuộn nội bộ (`UI-010`).

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Chỉ mở trang chụp ảnh mà không bấm thử các nút phụ và menu ngữ cảnh**: Nút xóa, nút xuất file hoặc modal xác nhận bị hỏng âm thầm đến khi người dùng bấm vào. (Phòng tránh: Lập bảng kiểm kê 100% action và yêu cầu E2E đi qua toàn bộ bảng kiểm kê.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Thoát bài test E2E sớm trước khi chuỗi callback chạy xong**: Bỏ lỡ lỗi treo Page Unresponsive hoặc lỗi hiển thị phát sinh sau phản hồi thứ 2. (Phòng tránh: Chờ hết `.dash-spinner` và đo `rAF` sau mỗi hành động kích hoạt callback dây chuyền.)
