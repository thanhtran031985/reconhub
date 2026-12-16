# Chuẩn bố cục Fluent Compact Master-Detail và Rubric 6 tiêu chuẩn UI

- Mã: `STD_FLUENT_COMPACT_RUBRIC6`
- Danh mục: `DESIGN_SYSTEM`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Chuẩn mật độ cao cho phần mềm doanh nghiệp trên 1440x900 và 1366x768: 0 cuộn toàn trang, toolbar 1 hàng gọn, cuộn nội bộ độc lập từng vùng và Rubric 6 tiêu chí nghiệm thu.

## Khung màn hình chuẩn Fluent Compact
1. **Header 1 dòng**: Tiêu đề (`order=4`) + mô tả ngắn cùng hàng, nhóm nút hành động bên phải phân tách bằng dấu `|`.
2. **Command Bar 1 dòng**: Ô tìm kiếm, bộ lọc chọn nhanh và nút thao tác phụ trong một khung viền mảnh.
3. **Vùng làm việc chính chiếm 100% chiều cao còn lại**: Khóa chiều cao bằng flex/grid `minmax(0, 1fr)`; bảng Master trái và panel Detail phải cuộn độc lập bên trong.
4. **Không sinh Alert diễn giải thừa** cho trạng thái đã thể hiện bằng Badge hoặc nút khóa (`UI-014`).

## Rubric 6 tiêu chuẩn rà soát giao diện
1. Bố cục và 0 cuộn toàn trang ở 1440x900 và 1366x768.
2. Nhất quán mật độ control (`xs`/`sm`), căn lề thẳng hàng (`UI-008`).
3. Đủ 4 trạng thái dữ liệu và phản hồi tiến trình cho tác vụ lâu (`UI-013`).
4. Sáng và Tối tương phản chuẩn, không lộ hex cứng.
5. Ngôn ngữ sạch: tiếng Việt có dấu, 0 emoji, 0 dấu chấm than, nhãn ô nhập không nhồi giá trị mẫu (`UI-007`).
6. 100% component có action hoạt động thật khi bấm thử trên trình duyệt.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Nhồi nhiều hàng banner và bộ lọc làm mất không gian bảng dữ liệu**: Trên màn hình laptop 1366x768 chỉ còn thấy 2-3 dòng bảng, buộc người dùng phải cuộn liên tục. (Phòng tránh: Giới hạn Header và Toolbar mỗi vùng tối đa 1 hàng; bỏ các thông báo giải thích trạng thái hiển nhiên.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Dùng grid-template-rows: 1fr không có minmax(0, 1fr)**: Nội dung dài đẩy bung khung trang tạo thanh cuộn ngoài thay vì cuộn trong card (`UI-010`). (Phòng tránh: Dùng `minmax(0, 1fr)` kết hợp `min-height: 0` và `overflow-y: auto` trên từng vùng nội bộ.)
