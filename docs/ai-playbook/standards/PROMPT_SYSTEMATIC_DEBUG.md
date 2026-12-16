# Mẫu Prompt SYSTEMATIC-DEBUG — Truy nguyên nhân gốc và Regression Guard

- Mã: `PROMPT_SYSTEMATIC_DEBUG`
- Danh mục: `PROMPT_TEMPLATE`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Chặn thói quen sửa mò triệu chứng: buộc AI tái hiện tối thiểu, chứng minh nguyên nhân gốc, vá triệt để kèm bài test chặn tái diễn và cập nhật kho bài học.

## Quy trình 4 bước xử lý lỗi không tầm thường
1. Thu thập triệu chứng, log, mã lỗi và tái hiện tối thiểu.
2. Xác định nguyên nhân gốc (Root Cause) bằng bằng chứng từ code và test, không phỏng đoán.
3. Triển khai bản vá bền vững và viết test hồi quy (regression guard) chứng minh lỗi không thể quay lại.
4. Ghi nhận hoặc cập nhật bài học vào kho tri thức nếu lỗi có giá trị phòng tránh cho tương lai.

## Khuôn Prompt cốt lõi

# CHẾ ĐỘ: SYSTEMATIC-DEBUG — TRUY NGUYÊN NHÂN GỐC VÀ CHỐT REGRESSION GUARD

Dự án: `{{project_name}}` | Phân hệ: `{{entity_name}}` | CSDL: `{{db_dialect}}`

## Quy tắc bắt buộc
1. Không đề xuất sửa code trước khi đọc đầy đủ mã nguồn caller/callee và tái hiện lỗi bằng test.
2. Nêu rõ: Triệu chứng -> Đường đi dữ liệu -> Nguyên nhân gốc đã xác minh.
3. Viết bài test tái hiện lỗi (phải fail trên code hiện tại).
4. Sửa đúng nguyên nhân gốc (không che triệu chứng bằng try/except nuốt lỗi).
5. Chạy lại toàn bộ test liên quan + typecheck + lint và đề xuất cập nhật kho bài học nếu cần.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Dùng try/except bắt mọi lỗi để giấu sự cố**: Làm sai lệch dữ liệu âm thầm và khiến việc điều tra sự cố sản xuất bất khả thi. (Phòng tránh: Chỉ bắt lỗi dự kiến, ánh xạ sang mã lỗi nghiệp vụ rõ ràng và giữ log kỹ thuật sạch.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Sửa xong lỗi nhưng không thêm regression test**: Lỗi tương tự tái phát khi người khác hoặc AI sửa tính năng kế bên. (Phòng tránh: Mọi lỗi mức High bắt buộc có test đơn vị, AST guard hoặc E2E khóa chặt.)
