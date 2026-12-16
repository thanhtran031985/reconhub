# Bài học UI-011 — Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ State 0ms cho Modal thiết kế cấu trúc con

- Mã: `LESSON_UI_011`
- Danh mục: `LESSON_LEARNED`
- Tầng: `STACK_PACK`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho mọi Modal, Drawer hoặc Trình thiết kế cấu trúc con (như Trình thiết kế Mapping kéo thả Field → JSON, trình sửa cột, trình cấu hình điều kiện/trường mở rộng) cho phép người dùng **thêm, sửa, xóa giá trị con** (object, key, phần tử mảng, rule) gắn với một bản ghi cha trên màn hình quản trị ReconHub.

# UI-011: Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ State 0ms cho Modal thiết kế cấu trúc con

## Context
Áp dụng cho mọi Modal, Drawer hoặc Trình thiết kế cấu trúc con (như Trình thiết kế Mapping kéo thả Field → JSON, trình sửa cột, trình cấu hình điều kiện/trường mở rộng) cho phép người dùng **thêm, sửa, xóa giá trị con** (object, key, phần tử mảng, rule) gắn với một bản ghi cha trên màn hình quản trị ReconHub.

## Symptoms
- Người dùng mở một bản ghi đã lưu trong DB (ví dụ Outbound Webhook Subscription `TEST_OUTBOUND_GW`), mở Modal thiết kế cấu trúc JSON, thêm đối tượng con và khóa mới rồi nhấn **Áp dụng** — giao diện báo thành công nhưng giá trị mới không được lưu bền vững vào cơ sở dữ liệu (F5 hoặc chạy nghiệp vụ ngay vẫn dùng dữ liệu cũ).
- Khi thao tác nhanh trong chế độ trực quan lúc ô nhập mã nguồn đang ẩn (`display: none`), callback Áp dụng có nguy cơ đọc nhầm giá trị cũ từ `dcc.Textarea` ẩn thay vì trạng thái cây mới nhất.

## Error signatures
- `added object or key inside modal not persisted to database after apply`
- `hidden textarea stale value overrides latest visual tree state on apply`
- `e2e only tested create flow and missed reload persistence on existing record`

## Root cause
1. **Thiếu vòng đời lưu DB ngay khi xác nhận trên bản ghi đã tồn tại**: nút xác nhận trong Modal chỉ gán giá trị tạm vào `Textarea` trên biểu mẫu cha mà không gọi service `UPDATE` xuống DB, khiến thao tác thêm/sửa/xóa giá trị con bị mất nếu người dùng không cuộn lên bấm thêm nút lưu thứ hai ở ngoài biểu mẫu.
2. **Đọc State từ input ẩn (`display: none`) trước store đồng bộ**: `_resolve_working_template` ưu tiên `State("wpm-raw-json-input", "value")` (bị ẩn khi đang ở tab Trực quan) trước store đồng bộ từ JS; trong khi store xem trước lại bị trễ 250ms debounce.
3. **Điểm mù kiểm thử**: E2E ban đầu chỉ kiểm chứng luồng tạo mới (`CREATE`) rồi gửi thử, chưa kiểm chứng đủ vòng đời **thêm/sửa/xóa giá trị con → lưu xuống DB → `page.reload()` (F5)** trên một bản ghi đã tồn tại (`UPDATE` / `DELETE`).

## Why the previous approach failed
Chỉ đẩy chuỗi tạm ra ô nhập trên form mà không hoàn tất giao dịch ghi DB cho bản ghi đã tồn tại, và không có `dcc.Store` đồng bộ tức thì (`0ms`) tách khỏi debounce xem trước.

## Immediate workaround
Không bắt người dùng phải bấm hai nút lưu tách rời cho cùng một chỉnh sửa trên bản ghi đã lưu; tách store đồng bộ `0ms` và lưu thẳng xuống DB kèm đồng bộ `row_version`.

## Permanent fix
- **Vòng đời CRUD đầy đủ xuống DB**: Bất kỳ Modal/Trình thiết kế nào cho phép người dùng thêm, sửa, xóa giá trị con trên bản ghi đã tồn tại (`selected_id` khác `None`) phải gọi thẳng service ghi DB (INSERT/UPDATE/DELETE) trong cùng hành động xác nhận (**Áp dụng & Lưu**), kiểm quyền server-side (`require_admin` / RBAC), xử lý `row_version` (`STALE_DATA`), ghi `RECON_AUDIT_LOG`, và đồng bộ lại `row_version` + `refresh_seq` ra biểu mẫu cha. Nếu là bản ghi đang tạo mới (`selected_id is None`), thông báo rõ ràng rằng giá trị đã gắn vào biểu mẫu và cần nhấn Lưu để tạo mới vào DB.
- **Đồng bộ State `0ms` không lệ thuộc input ẩn**: Bổ sung một `dcc.Store` chuyên dụng (ví dụ `wpm-latest-template-store`) nhận cập nhật `0ms` qua `dash_clientside.set_props` mỗi khi cây trực quan thay đổi (tách khỏi store có debounce dùng cho Live Preview), và ưu tiên đọc store này khi ở chế độ trực quan.
- **Kiểm thử persistence qua `page.reload()`**: Mọi tính năng cho phép thêm/sửa/xóa giá trị cấu trúc con phải có cả unit test DB lẫn Playwright E2E kiểm chứng đủ 3 thao tác **thêm → lưu → F5 xác nhận còn**, **sửa → lưu → F5 xác nhận đổi**, và **xóa → lưu → F5 xác nhận mất** trên bản ghi đã tồn tại.

## Prevention checklist
- Nếu giao diện/Modal cho phép thêm giá trị mới (object, key, phần tử, cấu hình con), kiểm tra đủ cả 3 luồng **INSERT, UPDATE, DELETE xuống DB** và đồng bộ `row_version` sau mỗi lần lưu.
- Không đọc `State` duy nhất từ `dcc.Textarea` / input đang bị `display: none` khi người dùng đang thao tác trên trình thiết kế trực quan; luôn dùng `dcc.Store` đồng bộ tức thì (`0ms`).
- Trong Playwright E2E, không chỉ test tạo mới (`CREATE`): luôn thêm bước sửa/xóa giá trị trên bản ghi đã lưu, gọi `page.reload()` và xác nhận dữ liệu trong DB & UI khớp 100%.

## Verification
- Chạy lệnh:
  - `uv run pytest tests/unit/test_webhook_payload_mapper_ui.py -q`
  - `uv run pytest tests/e2e/test_webhook_payload_mapper_e2e.py -q`
- Kết quả mong đợi: `test_wpm_apply_persists_direct_db_insert_update_delete_and_guards` và bước 8 (`UPDATE` + `DELETE` qua `page.reload()`) trong `test_webhook_payload_mapper_e2e.py` đều xanh 100%.

## Regression guard
- Unit test DB INSERT/UPDATE/DELETE + `STALE_DATA` + RBAC trong `tests/unit/test_webhook_payload_mapper_ui.py`.
- Playwright E2E kiểm chứng thêm & xóa đối tượng con qua `page.reload()` trên bản ghi đã tồn tại trong `tests/e2e/test_webhook_payload_mapper_e2e.py`.

## Applicability
- **Áp dụng khi**: xây dựng hoặc chỉnh sửa bất kỳ Modal/Trình thiết kế cấu trúc con nào trong `app/ui/components/**` và `app/ui/pages/**` có cho phép thêm/sửa/xóa giá trị.
- **Không áp dụng khi**: hộp thoại chỉ đọc (xem trước JSON, xem log) không có thao tác thay đổi dữ liệu.

## Related tasks and incidents
- Task liên quan: `126-visual-webhook-payload-mapper`.

## Change history
- 2026-12-09: Khởi tạo và kích hoạt `UI-011` theo yêu cầu người dùng sau khi khắc phục lỗi lưu DB khi thêm đối tượng/khóa trong Visual Webhook Payload Mapper.
