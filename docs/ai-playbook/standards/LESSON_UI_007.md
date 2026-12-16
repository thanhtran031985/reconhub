# Bài học UI-007 — Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu

- Mã: `LESSON_UI_007`
- Danh mục: `LESSON_LEARNED`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho mọi biểu mẫu nhập liệu (`dmc.TextInput`, `dmc.Textarea`, `dmc.Select`, `dmc.MultiSelect`, `dmc.NumberInput`, `dmc.PasswordInput`) trên các màn hình Dash Mantine của ReconHub (`app/ui/pages/**`, `app/ui/components/**`).

# UI-007: Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu

## Context
Áp dụng cho mọi biểu mẫu nhập liệu (`dmc.TextInput`, `dmc.Textarea`, `dmc.Select`, `dmc.MultiSelect`, `dmc.NumberInput`, `dmc.PasswordInput`) trên các màn hình Dash Mantine của ReconHub (`app/ui/pages/**`, `app/ui/components/**`).

## Symptoms
- Tiêu đề (`label`) của ô nhập bị dài, rối mắt, tràn dòng trên màn hình `1366×768` hoặc trộn lẫn giá trị cụ thể của một API riêng lẻ (ví dụ: `JSONPath Cursor / has_next`, `Mã luồng (CODE) *`, `Headers mặc định JSON (VD: Abp.TenantId)`, `JSONPath mảng bản ghi (AUTO = tự nhận diện)`).
- Khi dùng cho nguồn dữ liệu khác không có khóa `has_next` hay `Abp.TenantId`, tiêu đề gây hiểu nhầm rằng hệ thống chỉ chấp nhận đúng tên khóa đó.

## Error signatures
- `field label contains raw json key or sample value`
- `label mixes parameter name like has_next or AUTO into title`

## Root cause
Đặt nhầm phần gợi ý cú pháp hoặc ví dụ giá trị (`has_next`, `AUTO`, `Abp.TenantId`, tên cột DB `WRITE_MODE`) vào thuộc tính `label` thay vì đặt ở `placeholder`.

## Why the previous approach failed
Nhét cả giải thích kỹ thuật lẫn giá trị mẫu vào `label` khiến chiều cao dòng nhãn không đồng đều khi xếp nhiều cột trong `dmc.Grid`, gây lệch hàng giữa các ô nhập cạnh nhau và vi phạm nguyên tắc Fluent Compact.

## Immediate workaround
Không dùng workaround nối chuỗi hướng dẫn dài vào `label`; chuyển ngay phần ví dụ sang `placeholder`.

## Permanent fix
- Thuộc tính `label` chỉ ghi ngắn gọn **ý nghĩa nghiệp vụ tiếng Việt có dấu** của trường đó (ví dụ: `Đường dẫn điều kiện phân trang`, `Đường dẫn mảng bản ghi`, `Headers mặc định`, `Chế độ ghi nguồn dữ liệu`).
- Mọi giá trị mẫu, từ khóa đặc biệt hoặc gợi ý cú pháp (`AUTO`, `$.pagination.has_next`, `{"Abp.TenantId": "2"}`) đặt hoàn toàn vào `placeholder`.

## Prevention checklist
- Trước khi tạo hoặc sửa form control, đọc lại từng `label`: đảm bảo không chứa `VD:`, không chứa tên khóa JSON mẫu (`has_next`, `accessToken`), không chứa mã hằng số hệ thống trong ngoặc (`(CODE)`, `(WRITE_MODE)`, `(AUTH_TYPE)`).
- Đảm bảo `label` ngắn gọn trên 1 dòng ở độ phân giải `1366×768`.

## Verification
- Chạy lệnh: `uv run pytest tests/unit/test_page_integrations.py -q`
- Mở trang ở viewport `1366×768` kiểm tra toàn bộ nhãn ô nhập gọn 1 dòng, ví dụ nằm trong `placeholder`.

## Regression guard
- Kiểm tra tự động trên cây component layout trong `tests/unit/test_page_integrations.py` bảo đảm nhãn các trường trên `/integrations` không chứa giá trị mẫu kỹ thuật như `has_next`.

## Applicability
- **Áp dụng khi**: thiết kế mới hoặc chỉnh sửa bất kỳ biểu mẫu nhập liệu nào trong `app/ui/pages/**` và `app/ui/components/**`.
- **Không áp dụng khi**: giữ các thuật ngữ nghiệp vụ chuẩn đã quy định trong `AGENTS.md` (Template, Profile, Measure, Group by, Data Source, Run, Dry-run, Dataset, Webhook).

## Related tasks and incidents
- Task liên quan: `121-api-integration-flows` (`06c1b6f`).

## Change history
- 2026-12-06: Khởi tạo và kích hoạt `UI-007` theo yêu cầu chuẩn hóa biểu mẫu của người dùng.
