# Mẫu Prompt Pha 1 — GENERATE-TASK-ONLY (Đặc tả và Kế hoạch)

- Mã: `PROMPT_PHASE1_GENERATE_TASK`
- Danh mục: `PROMPT_TEMPLATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Khóa chặt AI ở pha thiết kế: bắt buộc đối chiếu nội bộ + so sánh ưu/nhược điểm Big Tech, chốt schema/DTO/RBAC và tách bước rõ ràng trước khi sửa bất kỳ dòng code nào.

## Khi nào dùng Pha 1
Dùng trước mọi tính năng mới hoặc thay đổi ảnh hưởng từ 3 file trở lên. Chế độ `GENERATE-TASK-ONLY` ngăn AI nhảy thẳng vào viết code khi chưa chốt biên dữ liệu và hợp đồng.

## Khuôn Prompt cốt lõi

# CHẾ ĐỘ: GENERATE-TASK-ONLY (CHỈ LẬP ĐẶC TẢ VÀ KẾ HOẠCH — CHƯA SỬA CODE)

Dự án: `{{project_name}}` | Đối tượng: `{{entity_name}}` | CSDL: `{{db_dialect}}`

## Yêu cầu đầu ra bắt buộc
1. **Tra cứu bài học hiện có**: Đọc kho bài học của dự án và liệt kê các bài học áp dụng.
2. **Đối chiếu 2 chiều**:
   - Nội bộ: Liệt kê các màn hình, service, helper sẵn có để tái sử dụng.
   - Chuẩn ngành / Big Tech: So sánh tối thiểu 2-3 giải pháp tương đương kèm bảng Ưu điểm, Nhược điểm và phần chọn áp dụng.
3. **Thiết kế tái sử dụng và chống hardcode**: Chỉ rõ phần tách ra engine/registry dùng chung.
4. **Hợp đồng kỹ thuật**: Schema DB + Migration, DTO đầu vào/đầu ra, mã lỗi, ma trận RBAC, bố cục 4 trạng thái.
5. **Chia bước thực hiện (3-6 bước)**: Mỗi bước nêu rõ danh sách file, test viết trước (TDD) và lệnh kiểm tra.
6. **Dừng lại chờ người dùng phê duyệt kế hoạch** trước khi chuyển sang Pha 2.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Cho AI vừa thiết kế vừa code ngay trong một lượt**: Dễ dẫn đến sai cấu trúc bảng DB, bỏ sót phân quyền hoặc viết lặp lại helper đã có. (Phòng tránh: Luôn chạy Pha 1 GENERATE-TASK-ONLY để duyệt kiến trúc trước khi mở Pha 2.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Kế hoạch thiếu danh sách file cụ thể và lệnh kiểm chứng**: Khó kiểm soát phạm vi thay đổi và dễ phát sinh chỉnh sửa lan man ngoài task. (Phòng tránh: Mỗi bước trong kế hoạch phải liệt kê chính xác file sở hữu và lệnh test tương ứng.)
