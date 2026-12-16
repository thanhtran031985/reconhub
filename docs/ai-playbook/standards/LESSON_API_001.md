# Bài học API-001 — Giữ nguyên vẹn payload và query REST API theo cấu hình người dùng, không tự chèn hoặc ghi đè page_size

- Mã: `LESSON_API_001`
- Danh mục: `LESSON_LEARNED`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho mọi kết nối REST API, luồng tích hợp dữ liệu (`app/services/api_connector.py`, `app/services/integration_flow.py`), bộ thu thập phân trang (`app/engine/json_extract.py`) và biểu mẫu cấu hình luồng trên giao diện (`app/ui/pages/integrations.py`).

# API-001: Giữ nguyên vẹn payload và query REST API theo cấu hình người dùng, không tự chèn hoặc ghi đè page_size

## Context
Áp dụng cho mọi kết nối REST API, luồng tích hợp dữ liệu (`app/services/api_connector.py`, `app/services/integration_flow.py`), bộ thu thập phân trang (`app/engine/json_extract.py`) và biểu mẫu cấu hình luồng trên giao diện (`app/ui/pages/integrations.py`).

## Symptoms
- Người dùng cập nhật thêm `"page_size": 200` vào JSON payload (`body_template`), nhưng khi bấm **Dry-run** hoặc **Chạy ngay** thì HTTP request gửi đi thực tế vẫn bị đổi về `"page_size": 10` (hoặc bị cắt cứng ở 20/100 dòng xem trước), khiến số dòng trả về mỗi trang không thay đổi.

## Error signatures
- `user updated page_size in body_template but request still sent old page_size`
- `hardcoded page_size overwrites configured json payload`

## Root cause
1. Tồn tại đồng thời ô nhập cứng `Cỡ trang` (`source_config.page_size = 10` / `100`) và ô JSON payload (`body_template`); khi `body_template` xuất hiện khóa `page_size`, bộ dựng request lại lấy `source_config.page_size` ghi đè ngược lên `body_template["page_size"]`.
2. Trên giao diện, bấm **Dry-run** hoặc **Chạy ngay** ngay sau khi sửa payload mà chưa bấm **Lưu luồng** đọc lại cấu hình cũ trong DB, đồng thời `Dry-run` đặt trần cứng `preview_limit=20` / `max_rows_override=100`.

## Why the previous approach failed
Cố đoán và áp đặt tham số cỡ trang từ phía client lên payload của người dùng vi phạm nguyên tắc pass-through: mỗi API đích có quy ước tham số và logic xử lý riêng ở phía backend.

## Immediate workaround
Không tạo thêm ô `Cỡ trang` rời trên giao diện để tránh xung đột hai nguồn sự thật với JSON payload.

## Permanent fix
- **Nguyên tắc bất biến**: Không hardcode hay tự ý ghi đè bất kỳ trường nào trong payload (`body_template`) hoặc `query_params` người dùng đã cấu hình; cấu hình như thế nào truyền lên đúng như vậy, chỉ tịnh tiến duy nhất khóa con trỏ phân trang (`page_param` / `offset_param` / `cursor_param`) khi bật phân trang (trừ khi người dùng chủ động viết biến `{{page_size}}` / `{{limit}}`).
- Mọi điều kiện dừng và số dòng mỗi trang để backend quyết định thông qua phản hồi (`next_cursor_json_path`, `has_next`, `total_pages`, mảng rỗng hoặc chống lặp SHA-256).
- Khi người dùng bấm **Dry-run** hoặc **Chạy ngay** trên biểu mẫu đang mở, tự động lưu cấu hình hiện hành trước khi thực thi và hiển thị đầy đủ số dòng trang phản hồi trả về.

## Prevention checklist
- Tuyệt đối không chèn hoặc ghi đè `page_size` / `limit` vào `body_template` hay `query_params` đã có cấu hình của người dùng.
- Không đặt hằng số cắt ngắn ngầm (`20` / `100` dòng) làm sai lệch kết quả trang API trả về khi người dùng kiểm tra payload.
- Mọi nút thực thi trực tiếp trên màn hình cấu hình phải đảm bảo đồng bộ cấu hình đang nhập trên form trước khi gọi chạy.

## Verification
- Chạy `uv run pytest tests/unit/test_integration_service.py -k test_payload_passthrough_never_overwrites_user_body_or_page_size -q`.

## Regression guard
- `test_payload_passthrough_never_overwrites_user_body_or_page_size` trong `tests/unit/test_integration_service.py` và kiểm tra vắng mặt `#ig-flow-page-size` trong `tests/unit/test_page_integrations.py`.

## Applicability
- **Áp dụng khi**: xây dựng hoặc bảo trì bất kỳ luồng gọi HTTP/REST API, Webhook hoặc trình thử nghiệm request có nhận payload/query từ người dùng.
- **Không áp dụng khi**: truy vấn phân trang nội bộ trên bảng DB của chính ứng dụng ReconHub.

## Related tasks and incidents
- Task liên quan: `121-api-integration-flows`.

## Change history
- 2026-12-07: Ghi nhận và kích hoạt `API-001` theo yêu cầu giữ nguyên payload cấu hình và để backend quyết định logic xử lý.
