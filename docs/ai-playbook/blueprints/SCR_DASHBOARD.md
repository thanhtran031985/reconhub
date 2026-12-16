# Dashboard Tổng quan Đối soát và Chỉ số Vận hành

- Mã: `SCR_DASHBOARD`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Trang chủ tổng hợp nhanh số phiên chạy trong kỳ, tỷ lệ khớp, số chênh lệch đang mở và danh sách phiên đối soát gần nhất theo phạm vi quyền của người dùng.

## 1. Mục tiêu và Phạm vi
Cung cấp góc nhìn điều hành tức thì về chất lượng đối soát và lối tắt tới phiên chạy mới hoặc chênh lệch cần xử lý.

## 2. Bố cục UX và Tính năng cốt lõi (`KPI Strip + Recent Runs Grid + Pending Issues Panel`)
- Hiển thị dải KPI tóm tắt (Tổng phiên chạy, Tỷ lệ khớp, Số chênh lệch chưa đóng, Số dòng không hợp lệ) theo bộ lọc khoảng thời gian.
- Bảng phiên chạy gần nhất cho phép bấm mở trực tiếp chi tiết kết quả đối soát.
- Danh sách chênh lệch ưu tiên cao giúp điều hướng nhanh sang màn xử lý chênh lệch.
- Tách hoàn toàn thẻ sức khỏe worker sang màn chuyên biệt để trang chủ gọn trong một khung hình.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Tổng hợp KPI bằng câu lệnh GROUP BY / COUNT trực tiếp trên bảng tóm tắt, không nạp toàn bộ dòng chi tiết vào RAM.
- Số tiền và tỷ lệ phần trăm định dạng chuẩn Việt Nam, dùng font tabular-nums.
- Bảng CSDL chính: `RECON_RUN, RECON_RUN_SUMMARY, RECON_ISSUE, RECON_TEMPLATE`.
- Services liên quan: `app.services.dashboard, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Chỉ hiển thị số liệu trong phạm vi menu và dữ liệu người dùng được phân quyền xem.
- Không để lộ thông tin kết nối nguồn DB hay chi tiết lỗi kỹ thuật nội bộ trên thẻ KPI.
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR, VIEWER`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: Dashboard Tổng quan Đối soát và Chỉ số Vận hành

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `KPI Strip + Recent Runs Grid + Pending Issues Panel`

## 1. Mục tiêu nghiệp vụ
Cung cấp góc nhìn điều hành tức thì về chất lượng đối soát và lối tắt tới phiên chạy mới hoặc chênh lệch cần xử lý.

## 2. Yêu cầu chức năng và luồng tương tác
- Hiển thị dải KPI tóm tắt (Tổng phiên chạy, Tỷ lệ khớp, Số chênh lệch chưa đóng, Số dòng không hợp lệ) theo bộ lọc khoảng thời gian.
- Bảng phiên chạy gần nhất cho phép bấm mở trực tiếp chi tiết kết quả đối soát.
- Danh sách chênh lệch ưu tiên cao giúp điều hướng nhanh sang màn xử lý chênh lệch.
- Tách hoàn toàn thẻ sức khỏe worker sang màn chuyên biệt để trang chủ gọn trong một khung hình.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Tổng hợp KPI bằng câu lệnh GROUP BY / COUNT trực tiếp trên bảng tóm tắt, không nạp toàn bộ dòng chi tiết vào RAM.
- Số tiền và tỷ lệ phần trăm định dạng chuẩn Việt Nam, dùng font tabular-nums.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Chỉ hiển thị số liệu trong phạm vi menu và dữ liệu người dùng được phân quyền xem.
- Không để lộ thông tin kết nối nguồn DB hay chi tiết lỗi kỹ thuật nội bộ trên thẻ KPI.
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tính tỷ lệ khớp sai khi tổng số dòng bằng 0 hoặc có dòng ngoài khoảng thời gian**: Chia cho 0 gây lỗi trang hoặc gộp cả dòng Excel ngoài khoảng lọc làm sai lệch KPI. (Phòng tránh: Tách riêng bộ đếm dòng ngoài khoảng và xử lý mẫu số bằng 0 trả về trạng thái chưa có dữ liệu.)
2. **[MEDIUM] Nhầm múi giờ khi gom KPI Hôm nay và 7 ngày gần nhất**: DB lưu UTC nhưng người dùng xem theo giờ Việt Nam (UTC+7) khiến phiên chạy buổi sáng bị nhảy sang ngày hôm trước. (Phòng tránh: Quy đổi ranh giới ngày từ giờ địa phương sang khoảng UTC trước khi truy vấn DB.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Tính KPI bằng cách nạp toàn bộ RECON_RESULT_ROW lên ứng dụng**: Gây chậm trang chủ hàng chục giây khi hệ thống tích lũy nhiều phiên đối soát lớn. (Phòng tránh: Đọc từ bảng tổng hợp RECON_RUN_SUMMARY được tính sẵn khi worker chốt phiên.)
2. **[MEDIUM] Đặt nhiều biểu đồ cao làm trang chủ bị cuộn dài ở 1366x768**: Phá vỡ chuẩn Fluent Compact không cuộn toàn trang. (Phòng tránh: Dùng 1 hàng KPI nhỏ gọn và chia 2 cột cuộn nội bộ cho bảng phiên gần nhất và chênh lệch mở.)
