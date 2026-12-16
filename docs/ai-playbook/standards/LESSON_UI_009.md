# Bài học UI-009 — Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng

- Mã: `LESSON_UI_009`
- Danh mục: `LESSON_LEARNED`
- Tầng: `STACK_PACK`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho toàn bộ các màn hình quản trị, danh mục, lịch sử thực thi, xem trước dữ liệu (Dry-run, Dataset, Inbox/Outbox, nhật ký request) có hiển thị dữ liệu dạng bảng trên ReconHub (`app/ui/pages/**`).

# UI-009: Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng

## Context
Áp dụng cho toàn bộ các màn hình quản trị, danh mục, lịch sử thực thi, xem trước dữ liệu (Dry-run, Dataset, Inbox/Outbox, nhật ký request) có hiển thị dữ liệu dạng bảng trên ReconHub (`app/ui/pages/**`).

## Symptoms
- Dùng `dmc.Table` HTML tĩnh khiến người dùng không thể lọc trực tiếp trên đầu cột (header filter), không sắp xếp theo cột, không kéo giãn/đổi chỗ cột, không chọn số dòng mỗi trang và gây nặng DOM khi bảng có hàng nghìn bản ghi.
- Trải nghiệm bảng không đồng nhất với các màn hình chuẩn của hệ thống như `/report-models`, `/templates`, `/batches`.

## Error signatures
- `static dmc.Table lacks column filter sort resize and pagination`
- `large dataset rendered as raw html table slows dom`

## Root cause
Dựng bảng nhanh bằng `dmc.Table` (`TableThead` / `TableTbody`) thay vì tái sử dụng hạ tầng `window.ReconTabulatorShared` (`app/ui/assets/00_tabulator_shared.js`) và cơ chế nạp lười `window.reconLazy.ensureTabulator()`.

## Why the previous approach failed
Bảng HTML tĩnh chỉ phù hợp với khung 2–3 dòng cố định; ngay khi dữ liệu thực tế tăng lên vài trăm hoặc hàng chục nghìn dòng (như `1,301` request phân trang hoặc `13,003` bản ghi Dataset), người dùng không có công cụ tìm kiếm theo cột hay phân trang cục bộ.

## Immediate workaround
Không vẽ thêm ô tìm kiếm thủ công cho `dmc.Table`; chuyển thẳng sang controller Tabulator dùng chung.

## Permanent fix
- Khi hiển thị dữ liệu dạng bảng trên màn hình mới hoặc nâng cấp màn hình cũ, **luôn ưu tiên dùng Tabulator** theo mẫu chuẩn của `/report-models` (`app/ui/pages/report_models.py` + `app/ui/assets/report_models_tabulator.js`):
  - Tái sử dụng `window.ReconTabulatorShared` (`createHeaderInputFilter`, `createSelectHeaderFilter`, `triggerRowAction`, `bindResizeAndSidebarRedraw`).
  - Khởi tạo qua `window.reconLazy.ensureTabulator()` trong `clientside_callback` nhận dữ liệu từ `dcc.Store`.
  - Bật sẵn `layout: "fitColumns"`, `movableColumns: true`, `resizableColumnFit: true`, `headerFilterLiveFilter: true`, `pagination: true`, `paginationSizeSelector: [10, 20, 50, 100, 200]` và giữ đủ 4 trạng thái (đang tải `skeleton_grid`, trống `empty_state`, lỗi `error_state`, có dữ liệu).

## Prevention checklist
- Trước khi viết `dmc.Table` trên bất kỳ trang nào trong `app/ui/pages/`, kiểm tra xem vùng đó có phải bảng danh sách / lịch sử / dữ liệu bản ghi không; nếu có, bắt buộc dùng Tabulator (`00_tabulator_shared.js`).
- Gắn `S.bindResizeAndSidebarRedraw` để bảng Tabulator nằm trong `dmc.TabsPanel` tự động `redraw(true)` khi người dùng chuyển tab.

## Verification
- Chạy `uv run pytest tests/unit/test_page_integrations.py -q` và kiểm thử E2E xác nhận `.tabulator` hiển thị đúng cột, lọc đầu cột và phân trang ở cả chế độ Sáng/Tối.

## Regression guard
- Kiểm tra cấu trúc container và Store dữ liệu Tabulator trong `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.

## Applicability
- **Áp dụng khi**: hiển thị bất kỳ bảng danh sách, bảng dữ liệu Dataset, bảng Dry-run, bảng lịch sử chạy hoặc nhật ký sự kiện trên UI.
- **Không áp dụng khi**: hiển thị cặp nhãn–giá trị đơn giản dạng thẻ thông tin (Key–Value summary card) hoặc ma trận đặc thù của AgGrid trong Report Studio đã quy định riêng.

## Related tasks and incidents
- Task liên quan: `110-report-models`, `118-shared-tabulator`, `121-api-integration-flows` (`06c1b6f`).

## Change history
- 2026-12-06: Khởi tạo và kích hoạt `UI-009` theo chỉ đạo chuẩn hóa bảng Tabulator của người dùng.
