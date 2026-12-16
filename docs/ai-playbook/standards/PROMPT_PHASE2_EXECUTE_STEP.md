# Mẫu Prompt Pha 2 — EXECUTE Từng Bước Chuẩn TDD và Review

- Mã: `PROMPT_PHASE2_EXECUTE_STEP`
- Danh mục: `PROMPT_TEMPLATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Điều phối AI thực thi từng bước đã duyệt theo kỷ luật TDD (đỏ trước, xanh sau), tự rà soát ponytail-review, chạy đủ bộ kiểm tra và dừng chờ xác nhận trước khi commit.

## Kỷ luật thực thi Pha 2
Mỗi lượt chỉ làm đúng 1 bước trong `plan.md`, không gộp nhiều bước, không tự ý cài package mới và không bỏ qua bước tự review logic, an toàn, hiệu năng.

## Khuôn Prompt cốt lõi

# CHẾ ĐỘ: EXECUTE — THỰC THI BƯỚC TIẾP THEO TRONG KẾ HOẠCH ĐÃ DUYỆT

Dự án: `{{project_name}}` | Đối tượng: `{{entity_name}}` | CSDL: `{{db_dialect}}`

## Trình tự bắt buộc
1. Đọc lại kế hoạch đã duyệt và trạng thái tiến độ hiện tại; không làm lại bước đã hoàn tất.
2. **TDD**: Viết test hành vi cho bước hiện tại trước và chạy xác nhận fail đúng lý do.
3. Triển khai mã nguồn gọn, tái sử dụng helper sẵn có, kiểm quyền server-side và tuân thủ giới hạn phạm vi bước.
4. Chạy bộ kiểm tra của bước (unit test, typecheck, lint, security-check).
5. Tự rà soát diff theo thứ tự: Logic -> Bảo mật -> Chịu tải (0 N+1) -> Độ phủ test -> Hiệu năng -> Gọn nhẹ.
6. Cập nhật tiến độ, báo cáo ngắn kết quả kiểm tra và dừng chờ lệnh tiếp tục.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] AI tự ý mở rộng sang bước sau khi bước hiện tại chưa được nghiệm thu**: Sai sót nhỏ ở schema hoặc hợp đồng DTO lan rộng sang toàn bộ tầng UI. (Phòng tránh: Bắt buộc chốt kiểm tra và dừng sau mỗi bước để người dùng xác nhận.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Viết test sau để khớp với code lỗi thay vì viết test hành vi trước**: Test chỉ xác nhận lại bug hiện có thay vì bảo vệ yêu cầu nghiệp vụ. (Phòng tránh: Viết test theo đặc tả trước khi code và lưu bằng chứng chạy đỏ rồi xanh.)
