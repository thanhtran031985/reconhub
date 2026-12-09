# NN-slug — <Tiêu đề>

- Ngày tạo: YYYY-MM-DD
- Giai đoạn: GĐx
- Phụ thuộc: —
- Nhánh git: feat/NN-slug

## Mục tiêu

## Phạm vi
- 

## Ngoài phạm vi
- 

## Thiết kế
- designs/components/<...>

## Spec liên quan
- docs/specs/...

## Tham chiếu chuẩn ngành & nội bộ
- Chức năng tương tự trong ReconHub: 
- So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng):

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| | | | |

- Thiết kế tái sử dụng & chống hardcode:
  - Thành phần tách dùng chung cho module khác: 
  - Điểm buộc hardcode (nếu có) & lý do không có cách tối ưu hơn: 

## Quyết định kiến trúc
- 

## Các bước
### Bước 1 — <tên>
- Làm: 
- Test viết trước: 
- Kiểm tra: `uv run poe ...` → <kết quả mong đợi>

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` xanh

### Data Model Impact
- [ ] Task không thay đổi database schema.
HOẶC (nếu có thay đổi schema):
- [ ] Migration cập nhật.
- [ ] DB model cập nhật.
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0 hoặc đã ghi rõ lý do.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- 
