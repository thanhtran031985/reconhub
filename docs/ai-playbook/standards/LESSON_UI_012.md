# Bài học UI-012 — Tránh đưa hàng nghìn Dash component hoặc hàng trăm dmc.Menu vào layoutHashes gây treo Page Unresponsive

- Mã: `LESSON_UI_012`
- Danh mục: `LESSON_LEARNED`
- Tầng: `STACK_PACK`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Áp dụng cho mọi màn hình Dash + `dash-mantine-components` render tập dữ liệu lớn (sơ đồ ER, cây explorer nhiều bảng/cột, danh sách hàng trăm hàng có menu ngữ cảnh hoặc nút thao tác lặp lại), nơi callback server có thể cập nhật lại toàn bộ vùng hiển thị (như nút Đồng bộ schema, lọc, xóa tìm kiếm).

# UI-012: Tránh đưa hàng nghìn Dash component hoặc hàng trăm `dmc.Menu` vào `layoutHashes` gây treo "Page Unresponsive"

## Context
Áp dụng cho mọi màn hình Dash + `dash-mantine-components` render tập dữ liệu lớn (sơ đồ ER, cây explorer nhiều bảng/cột, danh sách hàng trăm hàng có menu ngữ cảnh hoặc nút thao tác lặp lại), nơi callback server có thể cập nhật lại toàn bộ vùng hiển thị (như nút Đồng bộ schema, lọc, xóa tìm kiếm).

## Symptoms
- Trang mở lần đầu tương đối bình thường (~1,5–2,5 s), nhưng khi bấm **Đồng bộ schema** (replace 75 bảng cũ bằng 75 bảng mới) hoặc bấm một action trong menu 3 chấm (`Xem columns`, `Center`, `Xem lịch sử`), server trả về HTTP 200 trong `< 400 ms` nhưng trình duyệt treo cứng vòng quay loading **3–5 phút** và bật hộp thoại **"Page Unresponsive"**.
- Khi xóa từ khóa tìm kiếm (2 bảng → 75 bảng), trình duyệt khựng 15–20 giây.

## Error signatures
- `page unresponsive when replacing large dash children tree`
- `dash_renderer dashChildrenUpdate O(N^2) Object.entries(state.layoutHashes)`
- `spinner frozen after sync schema or context menu action on large diagram`

## Root cause
1. **Vòng lặp bậc hai `O(M × N)` trong `dash_renderer.v4_5_0.min.js`** (xác minh bằng Chrome CDP CPU Profiler tại offset `243379`/`243628`): mọi component có cờ `dashChildrenUpdate` (như `dmc.Menu`, `dmc.Paper`, `dmc.Group`, `dcc.Loading`...) khi re-render đều chạy `Object.entries(state.layoutHashes).forEach(...)` để kiểm tra prefix path trên **toàn bộ `state.layoutHashes` của trang**. Khi ER Canvas + Explorer tạo ~9.500 Dash component nodes (`75 dmc.Menu` = 675 component + 7.669 node canvas), mỗi lần replace 75 bảng thực thi hàng triệu phép `split(",")`, đóng băng main thread Chromium **196–322 giây**.
2. **Ghi thừa store kích hoạt re-render toàn bộ workspace**: `handle_context_menu` ghi lại `data-model-ui-store` kể cả khi action (`Xem columns`, `Center`, `Xem lịch sử`) không thay đổi `mode`/`expanded`, kéo theo `update_workspace` dựng lại cả 75 bảng.
3. **Hàng trăm pattern-matching `ALL` callbacks**: 619 dict IDs (`375 dm-table-menu` + `75 dm-table-item` + `75 dm-entity` + `94 dm-rel-line`) tạo thêm 4–5 HTTP POST thừa mỗi lần remount.

## Why the previous approach failed
Chỉ thay `dmc.Text` sang `html.Span` ở phía Python chỉ giảm chi phí React wrapper lúc mount đầu tiên, nhưng **mỗi `html.Div`/`html.Span` vẫn là một entry trong `state.layoutHashes` của Dash**, nên vòng lặp `Object.entries(state.layoutHashes)` vẫn đóng băng trình duyệt ~196 giây khi bấm Đồng bộ schema.

## Immediate workaround
Không đưa >500 Dash component động vào `Output(..., "children")` của một callback thường xuyên cập nhật lại; không tạo `dmc.Menu` hoặc `dmc.Tooltip` lặp lại cho từng dòng trong danh sách lớn.

## Permanent fix
- **Clientside `DocumentFragment` Renderer cho vùng đồ họa/danh sách lớn**: Callback server chỉ xuất JSON spec gọn (~50–80 KB) vào một `dcc.Store` (`data-model-workspace-spec-store`), một `clientside_callback` dựng DOM thuần bằng `document.createElement` + `.textContent` (tuyệt đối không dùng `innerHTML` với dữ liệu động để tránh XSS) vào một host `html.Div` rỗng (`#data-model-explorer-host`, `#data-model-canvas-host`) **tách biệt với skeleton của React** (tránh lỗi React `NotFoundError: removeChild` khi unmount). Nhờ đó `state.layoutHashes` giảm từ ~9.500 xuống ~90 entries.
- **Singleton Context Menu + Event Delegation**: Dùng đúng 1 menu ngữ cảnh HTML thuần (`#data-model-row-menu`) + `document.addEventListener('click', ...)` kết hợp `window.dash_clientside.set_props` vào 1 store scalar thay cho hàng trăm `dmc.Menu` và `ALL` pattern-matching callbacks. Khi đóng menu theo sự kiện `scroll`, bảo vệ bằng grace window (`> 150 ms` sau khi mở) để tránh `scrollIntoView` đóng nhầm menu vừa mở.
- **Không ghi store khi trạng thái không đổi**: Các action chỉ chọn bảng/cuộn/mở drawer trả `dash.no_update` cho `data-model-ui-store` khi `mode` không đổi; thêm `delay_show=250` cho `dcc.Loading`.

## Prevention checklist
- Trước khi render >300 node lặp lại trong Dash (sơ đồ, cây, danh sách lớn), không trả trực tiếp hàng nghìn `html.*`/`dmc.*` vào `Output(..., "children")`; chuyển sang `dcc.Store` JSON spec + clientside `DocumentFragment` (`createElement` + `textContent`) vào host div tách biệt khỏi children React.
- Tuyệt đối không lặp `dmc.Menu` / `dmc.Tooltip` / `Input({"type": ..., ALL})` cho >30 dòng; dùng native `title`, 1 singleton menu và Event Delegation.
- **Bắt buộc kiểm kê 100% action/button/dropdown/context-menu trên màn hình trong Playwright E2E** (không bỏ sót bất kỳ nút hay menu con nào).
- **Chống false-positive cho callback nhiều pha trong Playwright**: sau mỗi action kích hoạt callback dây chuyền (như Đồng bộ / Lưu / Đổi bộ lọc), không chỉ kiểm tra nút hết `disabled` rồi thoát ngay — bắt buộc chờ 1 nhịp (`~200 ms`), xác nhận `.dash-spinner` biến mất và đo 2 vòng `requestAnimationFrame` (`< 1500 ms`) để phát hiện ngay mọi lỗi đóng băng main thread / "Page Unresponsive".

## Verification
- Chạy lệnh:
  - `uv run pytest tests/unit/test_page_data_model.py -q`
  - `uv run pytest tests/e2e/test_data_model_e2e.py -s -q`
- Kết quả mong đợi: trên Chromium thật với 75 bảng + 1.007 cột + 94 FK, `cold_load_ms < 2000`, `action_view_columns_ms < 2000`, `sync_schema_75_tables_ms < 3000`, `main_thread_ping_ms < 50`, `clear_search_ms < 2000`, 0 lỗi console/page/HTTP >= 400.

## Regression guard
- `test_render_canvas_uses_lightweight_html_nodes`, `test_render_explorer_slims_tooltips_and_icons`, `test_build_workspace_spec_compact_and_relations`, `test_handle_menu_action_avoids_workspace_rerender_in_relations_mode` trong `tests/unit/test_page_data_model.py`.
- `test_data_model_perf_and_interactions_e2e` (bước 4b action menu, 4c Đồng bộ schema 75 bảng + ping main thread, 5 xóa tìm kiếm) trong `tests/e2e/test_data_model_e2e.py`.

## Applicability
- **Áp dụng khi**: xây dựng hoặc tối ưu màn hình Dash có sơ đồ, cây phân cấp hoặc danh sách lớn (>300 DOM nodes) có thao tác làm mới/đồng bộ/lọc.
- **Không áp dụng khi**: bảng dữ liệu dạng grid (đã có `UI-009` ưu tiên Tabulator/AG Grid) hoặc form nhỏ <100 node.

## Related tasks and incidents
- Task liên quan: `127-data-model-perf-optimization`, `31-data-model-explorer`.

## Change history
- 2026-12-09: Khởi tạo và kích hoạt `UI-012` sau khi dùng Chrome CDP Profiler định vị và khắc phục triệt để lỗi treo 322 giây ("Page Unresponsive") trên `/data-model`.
