# 124-mail-studio-v2 — Tái kiến trúc Mail Template Studio V2, Master Brand Layout & Unified Event Mail Dispatcher

- Mã: `TASK_124_MAIL_STUDIO_V2`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-08 - Giai đoạn: GĐ3 - Phụ thuộc: 96, 98, 99, 103, 117 - Nhánh git: feat/124-mail-studio-v2 Tái thiết kế toàn diện phân hệ **Mail Template Studio V2** theo chuẩn các nền tảng Transactional Notification hiện đại (Stripe, Linear, Knock, Novu, MJML/Stripo), giải quyết triệt để 2 nhóm bất cập hiện hữu: 1. **Design Layout & UX Studio**: Loại bỏ hoàn toàn kiểu hiển thị "hộp trong hộp" (Card-in-Card clutter) và 2 bộ render lệch nhau; 

# 124-mail-studio-v2 — Tái kiến trúc Mail Template Studio V2, Master Brand Layout & Unified Event Mail Dispatcher

- Ngày tạo: 2026-12-08
- Giai đoạn: GĐ3
- Phụ thuộc: 96, 98, 99, 103, 117
- Nhánh git: feat/124-mail-studio-v2

## Mục tiêu
Tái thiết kế toàn diện phân hệ **Mail Template Studio V2** theo chuẩn các nền tảng Transactional Notification hiện đại (Stripe, Linear, Knock, Novu, MJML/Stripo), giải quyết triệt để 2 nhóm bất cập hiện hữu:
1. **Design Layout & UX Studio**: Loại bỏ hoàn toàn kiểu hiển thị "hộp trong hộp" (Card-in-Card clutter) và 2 bộ render lệch nhau; tách **Master Brand Layout** (Header/Footer thương hiệu dùng chung) khỏi phần thân thư; nâng cấp các khối dữ liệu động (`Key-Value Info`, `KPI Cards`, `Callout`, `Table`); dùng `<iframe srcDoc>` cô lập 100% CSS cho Live Preview; hỗ trợ quản lý danh mục mẫu, lịch sử phiên bản (Version Switcher), gắn quy tắc gửi (`Rule Binding`), lọc & chèn Token đúng vị trí con trỏ (caret).
2. **Kiến trúc nhúng vào Code (DX & Runtime Wiring)**: Hợp nhất 2 nguồn đăng ký biến rời rạc (`mail_event_registry` & `mail_token_inspector`) thành **1 hợp đồng sự kiện kiểu mạnh bằng Pydantic (`MailEventContract`)**; xây dựng cổng gửi thư tập trung **`mail_dispatcher`** (1 dòng lệnh gọi từ mọi service nghiệp vụ, biên dịch đầy đủ `HTML` + `Plain Text` multipart, kết nối thực tế bảng `RECON_MAIL_RULE_BINDING` và loại bỏ toàn bộ ~50 dòng boilerplate lặp lại ở các service).

## Phạm vi
- Hợp đồng sự kiện tập trung `app/schemas/mail_events.py` (Pydantic v2 + tự động quét cột an toàn từ SQLAlchemy metadata + tự sinh danh mục Token & Mock Scenarios `success / error / empty`).
- Trình biên dịch `app/engine/mail_renderer.py` V2 (`schemaVersion: 2`, tương thích ngược `schemaVersion: 1`): hỗ trợ **Master Brand Shell** (`useBrandShell`), khối **`info` (Key-Value động)**, khối **`kpi` (1–4 thẻ chỉ số động theo token & sắc thái)**, khối **`callout` (`info / success / warning / danger`)**, định dạng văn bản an toàn (`**in đậm**`, `` `mã mono` `` sau khi escape HTML chống XSS), sinh Table-based HTML chuẩn Outlook/Gmail và Plain Text sạch.
- Cổng điều phối gửi thư `app/services/mail_dispatcher.py` & mở rộng `app/services/mail_template_studio.py`: kích hoạt bảng `RECON_MAIL_RULE_BINDING` (`list_rule_bindings`, `bind_event_template`), quản lý trạng thái mẫu & phiên bản, không tự động ghi đè ngầm `EVENT_CODE` của mẫu khi lưu nháp; chuyển toàn bộ các điểm gửi mail nghiệp vụ (`user.py`, `user_export.py`, `template_export_import.py`, `report_center_export.py`, `password_reset.py`) qua `mail_dispatcher`.
- Giao diện `/mail-template-studio` V2 (`app/ui/pages/mail_template_studio.py`, `app/ui/assets/mail_studio.css`, `app/ui/assets/mail_drag_drop.js`) chuẩn Fluent Compact + Master–Detail, không cuộn cả trang ở `1440×900` và `1366×768`, tương thích Sáng/Tối qua CSS token, giữ nguyên tích hợp Dynamic Form (`MAIL_TEMPLATE` / `MAIL_TPL_DF`), và gắn banner điều hướng thống nhất trên tab *Mẫu Email* cũ ở `/settings`.

## Ngoài phạm vi
- Không thay đổi cấu trúc bảng vật lý trong `app/db/metadata.py` (tận dụng trọn vẹn 3 bảng đã có `RECON_MAIL_TEMPLATE`, `RECON_MAIL_TPL_VERSION`, `RECON_MAIL_RULE_BINDING`).
- Không cài đặt thêm thư viện JavaScript hoặc Python ngoài danh sách Stack chuẩn của dự án.

## Thiết kế
- `designs/components/Screen-MailTemplateStudio/preview.html`
- `designs/reference/preview-fluent.html`

## Spec liên quan
- `docs/specs/05_services_pages.md`
- `docs/specs/06_security_ops.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - Bố cục Studio 3 vùng & Persistent AppShell của `/report-studio`, `/form-designer` (Fluent Compact, thanh công cụ 1 dòng gọn, cuộn nội bộ từng panel, không cuộn trang ở `1366×768`).
  - Tích hợp Dynamic Form (`MAIL_TEMPLATE` / `MAIL_TPL_DF`) từ Task 117 (`render_mail_dff_workspace`, `handle_save_draft`).
  - Quy chuẩn nhãn biểu mẫu sạch (`UI-007`), căn hàng dọc `Switch`/`Checkbox` với `.rh-inline-switch-cell` (`UI-008`), không import chéo giữa các file `app/ui/pages/*` (`UI-001`), và CSS biến theme Sáng/Tối trong `app/ui/assets/`.
- **Chuẩn ngành / Big Tech tham chiếu**:
  - **Stripe / GitHub / Linear Notifications & Knock.app / Novu**: Tách 3 lớp độc lập (`Master Brand Layout` dùng chung toàn hệ thống $\neq$ `Template Content Blocks` $\neq$ `Event Rule Binding`). Người thiết kế mẫu chỉ soạn phần thân nghiệp vụ; đổi thông tin thương hiệu/chân trang ở 1 nơi.
  - **Novu Framework / React Email (Typed Contract & 1-Line Dispatch)**: Mỗi sự kiện gửi mail được định nghĩa bằng 1 Typed Schema duy nhất (Pydantic) làm nguồn sự thật cho cả danh sách biến trên UI Studio, dữ liệu giả lập (Mock Scenarios) và kiểm tra kiểu lúc chạy. Code nghiệp vụ chỉ gọi 1 hàm `dispatch_event_mail(...)`, không tự lắp chuỗi HTML hay cấu hình SMTP.
  - **Stripo / Notion / MJML (Document-First Canvas & Single Compiler Preview)**: Chế độ chỉnh sửa hiển thị liền mạch như tờ thư thật với thanh công cụ nổi (Floating Action Pill) chỉ hiện khi hover/chọn khối và cây cấu trúc (Outline); chế độ Xem trước render trực tiếp HTML biên dịch bên trong `<iframe srcDoc>` cô lập 100% CSS khỏi Dark Mode của ứng dụng mẹ.

## Quyết định kiến trúc
- **Không đổi DB Schema (`Zero Migration`)**: Tận dụng cột `DESIGN_JSON` (`schemaVersion: 2`) trên `RECON_MAIL_TPL_VERSION` và bảng `RECON_MAIL_RULE_BINDING` (`RULE_ID = event_code`, `TEMPLATE_ID`) đã có sẵn trong `app/db/metadata.py`.
- **Tương thích ngược 100%**: Trình biên dịch V2 đọc trơn tru cả `DESIGN_JSON` `schemaVersion: 1` (các mẫu đã lưu trước đây) lẫn `schemaVersion: 2` mới; giữ nguyên chữ ký các hàm public đang được test hồi quy gọi (`create_mail_template`, `save_draft_version`, `activate_version`, `clone_version`, `test_send_template`, `handle_save_draft`, `cb_sync_mail_dff_tab`).
- **Chèn Token tại con trỏ (Clientside Caret Insertion)**: Lưu vị trí `selectionStart`/`selectionEnd` của ô nhập đang focus gần nhất (`Subject`, `Preheader`, `Nội dung khối`, `Tiêu đề Callout`, `Dòng Key-Value`) ở phía trình duyệt và cập nhật qua `dash_clientside.set_props`, không nối đuôi cứng trên server.

## Các bước
### Bước 1 — Hợp đồng sự kiện kiểu mạnh (`MailEventContract`) & Trình biên dịch HTML/Plain-Text V2 (Luồng A)
- Làm: Tạo `app/schemas/mail_events.py`; nâng cấp `app/engine/mail_renderer.py` (Master Brand Shell, khối `info` Key-Value động, `kpi` động, `callout` 4 sắc thái, Markdown-lite an toàn chống XSS); đồng bộ `app/engine/mail_event_registry.py` và `app/engine/mail_token_inspector.py` ủy quyền về nguồn sự thật duy nhất.
- Test viết trước: `tests/unit/test_mail_event_registry.py`, `tests/unit/test_mail_renderer.py`.
- Kiểm tra: `uv run pytest tests/unit/test_mail_event_registry.py tests/unit/test_mail_renderer.py -q` → Xanh 100%.

### Bước 2 — Cổng gửi thư tập trung `mail_dispatcher`, `Rule Binding` & Dọn sạch code gửi mail lặp lại (Luồng B)
- Làm: Tạo `app/services/mail_dispatcher.py`; nâng cấp `app/services/mail_template_studio.py` (quản lý `RECON_MAIL_RULE_BINDING`, khóa `EVENT_CODE` cố định theo mẫu, cập nhật mẫu mặc định V2 sạch HTML thô); chuyển `user.py`, `user_export.py`, `template_export_import.py`, `report_center_export.py`, `password_reset.py` sang dùng `mail_dispatcher` kèm gửi đầy đủ `plain_text`.
- Test viết trước: `tests/unit/test_mail_dispatcher.py`, cập nhật `tests/unit/test_mail_template_service.py`.
- Kiểm tra: `uv run pytest tests/unit/test_mail_dispatcher.py tests/unit/test_mail_template_service.py tests/unit/test_template_email.py tests/unit/test_mail_token_inspector_and_user_export.py -q` → Xanh 100%.

### Bước 3 — Giao diện `/mail-template-studio` V2 (Document-First Canvas, Iframe Preview, Drawer Danh mục & Rule Binding) (Luồng C)
- Làm: Tạo `app/ui/assets/mail_studio.css`, nâng cấp `app/ui/assets/mail_drag_drop.js` (drag-drop mượt + chèn token đúng vị trí con trỏ + lọc nhanh token) và viết lại `app/ui/pages/mail_template_studio.py` theo bố cục V2 (Header gọn + Version Switcher + Drawer Danh mục & Quy tắc gắn sự kiện + Cây cấu trúc + Canvas tài liệu liền mạch có Floating Pill + Preview `<iframe srcDoc>` & Plain Text + Inspector thuộc tính động cho Key-Value/KPI/Callout); bổ sung banner điều hướng sang Studio ở tab *Mẫu Email* trên `app/ui/pages/settings.py`.
- Test viết trước: `tests/unit/test_page_mail_template_studio.py`.
- Kiểm tra: `uv run pytest tests/unit/test_page_mail_template_studio.py tests/unit/test_dff_tab_pages.py tests/unit/test_dark_mode73.py tests/unit/test_page_registry_guard.py -q` → Xanh 100%.

### Bước 4 — Tích hợp toàn diện, Kiểm thử hồi quy, Bảo mật & Rà soát Ponytail
- Làm: Khớp nối 3 luồng song song, chạy trọn bộ `lint`, `typecheck`, `test`, `security-check`, kiểm tra giao diện thực tế và chạy audit `ponytail-review`.
- Test viết trước: Kiểm tra toàn bộ suite hồi quy liên quan email, RBAC, DFF và giao diện.
- Kiểm tra: `uv run poe lint`, `uv run poe typecheck`, `uv run poe security-check`, `uv run poe test-engine` → Xanh toàn bộ, `Must fix = 0`, `Should fix = 0`.

## Chấp nhận khi
- [ ] Màn hình `/mail-template-studio` hiển thị chuẩn Fluent Compact ở `1440×900` và `1366×768` (Sáng & Tối), Canvas chế độ sửa liền mạch không còn khung xám dày trên từng khối, chế độ Xem trước hiển thị qua `<iframe srcDoc>` khớp 100% với HTML gửi thật.
- [ ] Hỗ trợ bật/tắt **Master Brand Shell**, chỉnh sửa động các dòng **Key-Value (`Thông tin`)**, các thẻ **KPI**, **Callout**, chuyển đổi **Scenario (`Thành công / Có lỗi / Rỗng`)** trực tiếp trên thanh Canvas, đổi **Version** và cấu hình **Rule Binding** cho từng sự kiện.
- [ ] Bấm vào Token chèn đúng vị trí con trỏ của ô đang nhập (`Subject`, `Preheader`, `Nội dung`, `Key-Value`).
- [ ] Toàn bộ nơi gửi mail nghiệp vụ đi qua `mail_dispatcher` với cả `HTML` và `Plain Text`, thêm sự kiện mới chỉ cần khai báo 1 contract trong `app/schemas/mail_events.py` và gọi 1 hàm `dispatch_event_mail`.
- [ ] Giữ nguyên tương thích Dynamic Form (`MAIL_TEMPLATE`) và toàn bộ `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine` xanh.

### Data Model Impact
- [x] Task không thay đổi database schema (sử dụng nguyên trạng `RECON_MAIL_TEMPLATE`, `RECON_MAIL_TPL_VERSION`, `RECON_MAIL_RULE_BINDING`).

## Câu hỏi mở
- Không có.
