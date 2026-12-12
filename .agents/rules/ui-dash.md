---
trigger: glob
globs: app/ui/**, tests/e2e/**
description: Quy tắc giao diện Dash Mantine, phong cách Fluent Compact + Master–Detail và chuyển thiết kế từ designs/.
---

## Giao diện Dash Mantine
- designs/ CHỈ ĐỌC. Chỉ đọc designs/components/<Tên>/README.md và preview.html mà task liệt kê. Bảng ánh xạ thành phần → DMC ở designs/README.md mục "Ánh xạ sang Dash Mantine".
- Trước khi dùng component DMC, đọc trang của nó từ https://www.dash-mantine-components.com/llms (DMC 2.x, Mantine v8).
- Theme: app/ui/theme.py sinh bởi uv run poe theme. Không viết hex/px trong page; dùng color="primary", p="md", radius="md" hoặc biến CSS assets/tokens.css. Thiếu token: thêm vào tokens.json, chạy uv run poe design-system và uv run poe theme, báo cáo.
- Page: dash.register_page theo path ở docs/specs/05_services_pages.md mục 3. Mọi page (trừ /login) yêu cầu đăng nhập; page không đủ quyền chuyển tới /forbidden. ID component dạng <page>-<khối>-<tên>. Tuyệt đối không import chéo giữa các module trong `app/ui/pages/` — helper/component dùng chung đặt ở `app/ui/components/` (xem bài học `UI-001` tại `docs/ai-memory/lessons/UI-001-avoid-duplicate-dash-page-registration.md`).
- Callback chỉ: lấy ctx, validate Pydantic, gọi service, dựng component. Việc > 2 giây giao cho worker.
- Bốn trạng thái: dmc.Skeleton; EmptyState (lý do + một hành động); dmc.Alert lỗi giữ dữ liệu cũ + Thử lại; có dữ liệu.
- Grid kết quả: dag.AgGrid(rowModelType="infinite"), columnDefs dựng từ metadata cột của service; ô lệch class rh-diff.
- Ngày giờ: dmc.DateTimePicker(withSeconds=True, valueFormat="DD/MM/YYYY HH:mm:ss"), giờ Việt Nam. Tiền 24.114.547.250.
- Thao tác xóa (dữ liệu tạm, file SQLite cũ, khóa user): luôn qua dmc.Modal nêu rõ sẽ xóa gì, giữ lại gì; xóa hàng loạt yêu cầu gõ xác nhận.
- Kiểm tra giao diện bằng trình duyệt của Antigravity hoặc Playwright ở 1440×900 và 1366×768, chụp ảnh đính vào báo cáo bước.

## Phong cách: Fluent Compact + Master–Detail
Mẫu đối chiếu: designs/reference/preview-fluent.html (CHỈ ĐỌC). Mọi page dùng một phong cách này; không tự tạo style mới. docs/design/DESIGN_STYLE_PROMPTS.md chỉ để tham khảo, không áp dụng.
Ưu tiên khi mâu thuẫn: tokens.json / rule này > task.md > hướng dẫn trong skill.

### Khung màn hình (không cuộn cả trang)
- Dùng dmc.AppShell trong app/ui/layout/: navbar (thu gọn được về chỉ icon + tooltip), header một dòng (breadcrumb trái; theme, môi trường, user phải). Kích thước navbar/header lấy từ token layout, không đặt trong page.
- Ở 1366×768 trở lên: trang KHÔNG cuộn. Chỉ grid, danh sách, panel cuộn bên trong (dmc.ScrollArea hoặc AgGrid). Vùng chính dùng dmc.Stack có flex 1 và min-height 0 (qua class trong assets/, không style inline).
- Mỗi page gồm 3 vùng theo thứ tự: header trang một dòng (dmc.Title order=4 + dmc.Text c="dimmed" size="sm" cùng hàng, nút chính bên phải) | command bar | vùng chính chiếm phần còn lại. Không dùng khối hero lớn.
- Dưới 900px: cho phép cuộn trang, navbar thành menu trượt (burger), panel chia đôi chuyển thành xếp dọc.

### Mật độ
- Input, Select, Button trong form: size="xs" hoặc "sm" thống nhất theo token; control trong grid/command bar: size="xs". Không dùng size="md" trở lên trong nội dung.
- Khoảng cách: gap="xs", p="sm" cho panel; không dùng p="xl" / gap="xl".
- dmc.Title trong nội dung tối đa order=4; tiêu đề section order=5.
- AgGrid: rowHeight và headerHeight lấy từ hằng số chung trong app/ui/components/ (một nơi), không đặt riêng từng page. Số căn phải, font tabular.
- Danh sách nhiều mục (báo cáo, template, menu, user…): dùng AgGrid hoặc bảng có dòng nhóm, KHÔNG dùng lưới card.

### Mẫu bố cục
- Command bar: dmc.Group gồm ô tìm kiếm, bộ lọc, nút Thêm / Xóa / Xuất; đặt ngay trên grid, trong một dmc.Paper withBorder.
- Ẩn/hiện cột trên bảng danh sách (hiện tại và mọi màn hình phát sinh mới dùng `saved_view_toolbar` hoặc `table_column_picker` / `mountColumnPicker`): nút luôn mang nhãn `Ẩn/hiện cột (k/N)` (icon `lucide:columns-3`), cho phép bật/tắt toàn bộ cột dữ liệu kể cả khi chưa có trường mở rộng `EXT`; luôn ưu tiên nhóm `Cột trong bảng` hiển thị & sắp xếp trước, nhóm `Cột mở rộng` (`ext__*`) hiển thị & sắp xếp sau trong cả menu lẫn trên lưới; giữ cố định cột `Thao tác` / `Hành động` và `Mở rộng` (`dff_open`).
- Màn danh sách: grid chiếm hết chiều cao còn lại.
- Màn cấu hình (tham số & LOV, cột, menu, phân quyền, template, Data Source): MASTER–DETAIL. Trái = grid/danh sách (flex 1); phải = panel thuộc tính độ rộng cố định theo token, nền phụ, viền trái, cuộn độc lập. Chọn dòng → chi tiết hiện ngay bên phải; không mở Modal để sửa.
- **Màn hình tương tác / trao đổi / theo dõi xử lý (Chat, Hỗ trợ sự cố, Hỏi đáp — Chat-style Master–Detail Workspace)** (mẫu đối chiếu: `app/ui/pages/chat.py`, `app/ui/pages/my_incidents.py`, `app/ui/pages/ops_incidents.py`):
  - **Khung nguyên khối khóa chiều cao**: `.ops-page` / `.chat-page-root` (`height: calc(100vh - 52px); overflow: hidden; background-color: var(--bg)`), bên trong bọc 1 khung workspace liền mạch bo góc `10px`, viền `1px solid var(--line)`, bóng `var(--shadow-card)` (`border-radius: 10px`). Nếu có nhiều tab trên cùng, dùng `dmc.Tabs(variant="pills", radius="xl")` gọn ở thanh trên cùng.
  - **Cột trái (`Master Rail`, ~320–360px)**: header gọn gồm tiêu đề (`chat-page-title`) + nút thao tác tròn (`radius="xl"`), ô tìm kiếm và bộ lọc dạng viên thuốc (`radius="xl"`, `size="xs"`), danh sách thẻ bo góc mềm (`border-radius: 8px`) khi chọn đổi nền `--primary-soft` + viền `--primary`, cuộn độc lập.
  - **Vùng phải (`Detail Canvas`)**: nền `--bg` dịu mắt, các khối nội dung/thông tin/stepper dùng thẻ `--surface` bo góc `10px–12px`; luồng trao đổi dùng **bong bóng hội thoại bất đối xứng kiểu Telegram/Chat** (tin của mình căn phải `border-radius: 14px 14px 4px 14px`, nền `--primary-soft`; tin của đối phương/Team căn trái `border-radius: 14px 14px 14px 4px`, nền `--surface-2`), và thanh nhập liệu bo tròn kiểu **Pill Composer Bar** (`border-radius: 20px`) kèm nút gửi tròn (`ActionIcon` `radius="xl"`).
  - **Nút trên header chung & Modal thao tác nhanh**: action trên topbar dùng icon-only (`dmc.ActionIcon`) kèm `dmc.Tooltip` ngắn gọn (không lặp chữ dài trên topbar); Modal tạo/gửi nhanh dùng `radius="lg"`, icon badge ở tiêu đề, khối ngữ cảnh nền `--surface-2` `radius="md"`, nút hành động bo `radius="xl"`.
- Màn xem báo cáo / chạy Run: bộ lọc gọn một hàng (dmc.SimpleGrid tự co cột) + nút chạy; grid kết quả chiếm phần còn lại.
- Wizard: dmc.Stepper size="xs" một hàng ở đầu panel; nút Quay lại / Tiếp theo nằm ở footer cố định của panel, không nổi đè nội dung.
- dmc.Modal chỉ cho xác nhận, thông báo ngắn và thao tác xóa (như mục trên); không dùng Modal làm form dài.

### Hình thức
- dmc.Paper withBorder, radius="sm", shadow="xs" hoặc không bóng. Không gradient, không bo góc lớn, không icon nhiều màu, không hiệu ứng trang trí.
- Mục navbar đang chọn: dmc.NavLink active (nền nhạt màu primary). Icon dash-iconify bộ lucide:, cùng kích thước.
- Màu chỉ dùng cho nút chính, focus, mục đang chọn và trạng thái (luôn kèm icon và chữ).
- Hỗ trợ sáng/tối qua theme; không hardcode màu.

### Tương tác và truy cập
- Mọi control có label hoặc aria-label; focus nhìn thấy rõ.
- Chuyển động chỉ dùng mặc định của Mantine; không thêm animation; tôn trọng prefers-reduced-motion.
- Kết quả/lỗi cập nhật động: đặt trong vùng aria-live="polite".

### Nghiệm thu giao diện (bổ sung cho mục kiểm tra ở trên)
- Playwright e2e ở 1366×768 và 1440×900: document.documentElement.scrollHeight <= innerHeight và không có cuộn ngang, với mọi page trong task.
- **Kiểm thử cuộn 2D nội bộ thực tế (bắt buộc)**: mọi bài Playwright E2E (ở cả `1440×900` và `1366×768` khi mở sidebar trái) không chỉ đo `documentElement`, mà phải nạp đủ dữ liệu và kiểm thử cuộn dọc (`scrollTop` tới dòng/phần tử cuối) lẫn cuộn ngang/cột cuối (`scrollLeft` hoặc không tràn, không cắt đáy hay thanh scrollbar ngang) trên từng vùng cuộn nội bộ (`.tabulator-tableholder`, bảng chi tiết, `<pre>`, vùng cuộn tab) theo bài học `E2E-001` (`docs/ai-memory/lessons/E2E-001-playwright-2d-inner-scroll-and-explicit-viewport-height.md`).
- **Kiểm thử E2E đủ 100% component có action (bắt buộc với mọi task UI mới)**:
  - Lập bảng kiểm kê mọi component có action trên màn hình trong `checklist.md` (nút header/toolbar, ô tìm kiếm, dropdown/select, tab, nút trên từng dòng & toàn bộ mục trong context menu 3 chấm, nút mở/lọc/lưu/đóng trong Modal & Drawer, nút ở trạng thái trống/lỗi, click/dblclick tương tác trên canvas/grid).
  - Trong Playwright E2E, phải bấm thử nghiệm **toàn bộ 100% action đã kiểm kê** trên trình duyệt thật (không chỉ mở trang hay test 1–2 nút mẫu).
  - **Chống false-positive với callback dây chuyền**: sau mỗi action kích hoạt callback đa pha (như Đồng bộ, Lưu, Áp dụng, Đổi bộ lọc/chế độ), phải chờ đủ để callback kế tiếp chạy xong, xác nhận `.dash-spinner` biến mất và đo phản hồi main thread (`requestAnimationFrame` 2 vòng `< 1500 ms`) để phát hiện sớm mọi lỗi đóng băng / "Page Unresponsive" (xem bài học `UI-012`).
- Đối chiếu ảnh chụp với designs/reference/preview-fluent.html: mật độ, vị trí command bar, master–detail, footer wizard.
- Báo cáo bước liệt kê ngắn phần giao diện đã đổi; không đổi gì ngoài phạm vi task.
