# Checklist kiểm thử — 124-mail-studio-v2

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `124-mail-studio-v2`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Khai báo `MailEventContract` và tự sinh danh mục Token + Mock Scenarios (`success`, `error`, `empty`) cho 7 sự kiện chuẩn | Đủ biến hệ thống & biến nghiệp vụ, không lộ cột nhạy cảm (`PASSWORD_HASH`, `PASSWORD_ENC`...) | ✅ |
| **TC-FN-02** | Biên dịch `schemaVersion: 2` với **Master Brand Shell** (`brandShell.enabled = True`) và tương thích ngược `schemaVersion: 1` | Sinh HTML `<table>` chuẩn Outlook/Gmail có Header/Footer thương hiệu, không nhân đôi Header với mẫu V1 cũ | ✅ |
| **TC-FN-03** | Biên dịch các khối dữ liệu động: `info` (danh sách cặp Key-Value động), `kpi` (2–4 thẻ chỉ số động theo token & tone), `callout` (4 sắc thái) và Markdown-lite (`**bold**`, `` `code` ``) | Hiển thị chính xác cả ở HTML lẫn Plain Text; giá trị biến chứa mã độc `<script>` bị escape hoàn toàn | ✅ |
| **TC-FN-04** | Gắn và gỡ quy tắc gửi sự kiện (`RECON_MAIL_RULE_BINDING`) qua `bind_event_template` & `list_rule_bindings` | Lưu nguyên tử kèm `RECON_AUDIT_LOG`; `mail_dispatcher` ưu tiên đúng mẫu được gắn Rule Binding | ✅ |
| **TC-FN-05** | Lưu nháp thiết kế (`save_draft_version`) không tự động ghi đè ngầm `EVENT_CODE` gốc của Template; lưu trên bản `ACTIVE` tự tách bản `DRAFT v(N+1)` | `EVENT_CODE` bất biến sau khi tạo mẫu; lịch sử version bảo toàn nguyên vẹn | ✅ |
| **TC-FN-06** | Điều phối gửi thư qua `mail_dispatcher` cho `USER_CREATED`, `USER_LIST_EXPORT`, `TEMPLATE_LIST_EXPORT`, `REPORT_EXPORT_COMPLETED`, `PASSWORD_RESET` | Gửi đủ cả `body_html` và `body_text` (`plain_text`), tôn trọng `custom_subject` và đính kèm file | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Bố cục `/mail-template-studio` ở `1440×900` và `1366×768` (chế độ Sáng & Tối) | Không cuộn toàn trang (`scrollHeight <= innerHeight`, `scrollWidth <= innerWidth`), 3 panel cuộn độc lập, tương phản sắc nét ở Dark Mode | ✅ |
| **TC-UI-02** | Canvas chế độ **Soạn thảo (Blocks)** với thanh công cụ nổi (Floating Action Pill) và **Cây cấu trúc (Outline)** | Các khối hiển thị liền mạch như bức thư thật, click chọn đồng bộ ngay với Outline và Inspector bên phải | ✅ |
| **TC-UI-03** | Chế độ **Xem trước HTML (`<iframe srcDoc>`)** & **Plain Text** kết hợp thanh chuyển kịch bản **`Thành công | Có lỗi | Rỗng`** trên đầu Canvas | Khối có điều kiện ẩn/hiện tức thì theo kịch bản; iframe cô lập hoàn toàn CSS Sáng/Tối | ✅ |
| **TC-UI-04** | Lọc nhanh Token và bấm chèn Token tại vị trí con trỏ (caret) cho `Tiêu đề thư`, `Văn bản xem trước` và `Nội dung khối` | Token chèn đúng vị trí đang đặt con trỏ, nhãn ô nhập tuân thủ `UI-007` & `UI-008` | ✅ |
| **TC-UI-05** | Chuyển đổi phiên bản (**Version Switcher**), mở Drawer **Danh mục & Quy tắc gắn sự kiện**, và giữ nguyên Tab **Thông tin mở rộng (DFF `MAIL_TEMPLATE`)** | Đổi version nạp đúng thiết kế; Drawer rộng `860px` không cắt chữ; test DFF `MAIL_TEMPLATE` xanh 100% | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (`All checks passed!`) | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (`0 issues in 254 source files`) | ✅ |
| **TC-REG-03** | `uv run pytest` (Mail Studio + Dispatcher + DFF + Guards + Playwright E2E) | 113+ unit tests & Playwright E2E xanh 100% | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Mọi `@service` mới gắn `@requires_menu("mail_template_studio")`, chặn `VIEWER` ghi/kích hoạt/gắn rule | ✅ |
| **TC-SEC-03** | Chống XSS & Open Redirect trong Email | Escape HTML mọi giá trị biến trước khi format, chặn URL ngoài whitelist `links.*` / đường dẫn nội bộ | ✅ |
