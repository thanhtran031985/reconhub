# Bài học UI-014 — Không hiển thị banner/Alert diễn giải trạng thái thừa và giữ các nút thao tác chính cùng một hàng toolbar

- Mã: `LESSON_UI_014`
- Danh mục: `LESSON_LEARNED`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho mọi màn hình Master–Detail theo phong cách **Fluent Compact** (đặc biệt trên màn hình máy tính 1440×900 và 1366×768 như `/ocr-documents`, `/approval-workflows`, `/report-models`), nơi mỗi pixel chiều cao đều cần ưu tiên cho vùng làm việc chính (bảng dữ liệu, xem trước chứng từ, sơ đồ luồng).

# UI-014: Không hiển thị banner/Alert diễn giải trạng thái thừa và giữ các nút thao tác chính cùng một hàng toolbar

## Context
Áp dụng cho mọi màn hình Master–Detail theo phong cách **Fluent Compact** (đặc biệt trên màn hình máy tính 1440×900 và 1366×768 như `/ocr-documents`, `/approval-workflows`, `/report-models`), nơi mỗi pixel chiều cao đều cần ưu tiên cho vùng làm việc chính (bảng dữ liệu, xem trước chứng từ, sơ đồ luồng).

## Symptoms
- Trên `/ocr-documents`, khi chọn chứng từ chưa trình duyệt hệ thống hiển thị thêm một băng chữ diễn giải thừa (`Sẵn sàng trình theo quy trình: ...`).
- Khi chứng từ đang ở trạng thái `IN_PROGRESS` hoặc `APPROVED`, mặc dù trên đầu đã có badge trạng thái, thanh tiến trình ngang và toàn bộ ô nhập/nút sửa đã ở trạng thái `disabled`, màn hình vẫn chèn thêm một hộp `dmc.Alert` toàn chiều ngang (`Chứng từ đang trình phê duyệt — đã khóa chỉnh sửa dữ liệu.`) đẩy nội dung chính xuống sâu.
- Nút `Trình phê duyệt` / `Thu hồi trình` / `Phê duyệt` bị tách xuống một hàng riêng bên dưới hàng `Lưu nháp`, làm phình phần header chi tiết.

## Root Cause
Thiết kế UI phòng thủ quá mức: lặp lại thông tin trạng thái ở nhiều tầng (badge + tracker + disabled controls + `dmc.Alert` giải thích) và tách nhóm nút phê duyệt sang một container `dmc.Stack` riêng thay vì đặt chung trên thanh toolbar chính.

## Permanent Fix
1. **Loại bỏ mọi banner/Alert diễn giải trạng thái thừa**:
   - Chỉ dựng thanh tracker (`render_approval_flow_tracker`) khi thực sự có phiên duyệt (`instance` tồn tại); không hiển thị băng diễn giải trạng thái nhàn rỗi (`Sẵn sàng trình theo quy trình: ...`) trên màn tác nghiệp.
   - Không dựng hộp `dmc.Alert` lặp lại trạng thái khóa sửa khi badge trạng thái + thanh tracker + thuộc tính `disabled`/`readOnly` trên form & nút đã thể hiện rõ; bảo vệ dữ liệu vẫn được giữ nguyên 100% ở cả thuộc tính `disabled` trên UI và kiểm tra server-side trong Service.
   - Dùng CSS `.ocr-approval-strip > div:empty { display: none; }` để không để lại khoảng trống padding khi không có tracker.
2. **Gom các nút thao tác chính lên cùng 1 hàng toolbar, phân nhóm bằng dấu `|`**:
   - Đặt nhóm nút phê duyệt (`Trình phê duyệt`, `Thu hồi trình`, `Phê duyệt`, `Trả về sửa`, `Từ chối`) trên cùng hàng với `Lưu nháp`, ngăn cách rõ ràng từng nhóm chức năng bằng phần tử phân cách mảnh `|` (`.ocr-toolbar-sep` dùng token `--border-strong`).

## Prevention Checklist
- [ ] Trước khi thêm `dmc.Alert` hay băng giải thích trạng thái, kiểm tra xem badge trạng thái, tracker hoặc trạng thái `disabled` của control đã đủ rõ chưa; tránh lặp lại thông tin gây tốn chiều cao màn hình.
- [ ] Không hiển thị thanh diễn giải rỗng/nhàn rỗi chiếm chỗ trên vùng Detail; container phụ phải tự thu gọn `0px` khi rỗng.
- [ ] Gom các nút thao tác cùng ngữ cảnh (Lưu, Trình duyệt, Duyệt, Quét lại, Xuất...) lên cùng một hàng toolbar và dùng dấu phân cách `|` để phân nhóm chức năng.
- [ ] Vẫn giữ đầy đủ `disabled`/`readOnly` trên UI và kiểm tra phân quyền/khóa trạng thái ở tầng Service (chỉ bỏ Alert thừa, không bỏ cơ chế bảo vệ).

## Verification
- Kiểm thử unit [test_page_ocr_documents.py](../../../tests/unit/test_page_ocr_documents.py): xác minh `load_ocr_doc_detail_view` không sinh Alert khóa thừa, không sinh dòng `Sẵn sàng trình theo quy trình` khi chưa có `instance`, vẫn khóa toàn bộ input/nút khi `IN_PROGRESS`/`APPROVED`, và gán class `ocr-approval-inline-group` cùng hàng `Lưu nháp`.
- Kiểm thử Playwright E2E [test_approval_workflows_e2e.py](../../../tests/e2e/test_approval_workflows_e2e.py): xác minh trực tiếp trên trình duyệt `abs(save_box["y"] - submit_box["y"]) < 10`, không xuất hiện chuỗi diễn giải/Alert thừa và toàn bộ luồng duyệt nhiều cấp hoạt động xanh.

## Regression Guard
- `tests/unit/test_page_ocr_documents.py` (`test_ocr_detail_lock_sync_for_approved_in_progress_and_legacy_none`): khóa chống quay lại Alert khóa thừa và dòng diễn giải nhàn rỗi.
- `tests/e2e/test_approval_workflows_e2e.py`: kiểm tra tọa độ hàng ngang giữa `#ocr-btn-save-doc` và `#ocr-btn-approval-submit` và kiểm tra không có văn bản Alert thừa.

## Applicability
Áp dụng cho mọi màn hình Dash + `dash-mantine-components` trong `app/ui/pages/` và component dùng chung trong `app/ui/components/` có thanh công cụ nhiều nhóm hành động hoặc trạng thái chỉ đọc/khóa chỉnh sửa.
