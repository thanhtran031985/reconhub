# Tiến độ — 124-mail-studio-v2

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Hợp đồng sự kiện kiểu mạnh (`MailEventContract`) & Trình biên dịch HTML/Plain-Text V2 | ✅ | 2026-12-08 |  |
| 2 | Cổng gửi thư tập trung `mail_dispatcher`, `Rule Binding` & Dọn sạch code gửi mail lặp lại | ✅ | 2026-12-08 |  |
| 3 | Giao diện `/mail-template-studio` V2 (Document-First Canvas, Iframe Preview, Drawer Danh mục & Rule Binding) | ✅ | 2026-12-08 |  |
| 4 | Tích hợp toàn diện, Kiểm thử hồi quy, Bảo mật, E2E Playwright & Rà soát Ponytail | ✅ | 2026-12-08 |  |

## Nhật ký
- **2026-12-08 (Khởi tạo & Quy chuẩn)**: Cập nhật quy tắc tra cứu 2 chiều (Nội bộ + Big Tech) vào `AGENTS.md`, `tao-task`, `lam-task`, `_template/task.md`; khởi tạo `124-mail-studio-v2`.
- **2026-12-08 (Bước 1–3 Song song)**:
  - **Luồng A**: Xây mới `app/schemas/mail_events.py` (7 `MailEventContract` kiểu mạnh bằng Pydantic v2 + `build_mail_context`), đồng bộ `mail_event_registry.py` & `mail_token_inspector.py` (`introspect_tokens_for_event`), nâng cấp `app/engine/mail_renderer.py` V2 (`brandShell`, `callout`, `info` Key-Value động, `kpi` 1–4 thẻ động, Markdown-lite chống XSS). (`26 passed`).
  - **Luồng B**: Xây mới `app/services/mail_dispatcher.py` (`compile_event_mail`, `dispatch_event_mail` gửi đủ HTML + Plain Text), mở rộng `app/services/mail_template_studio.py` (`list_rule_bindings`, `bind_event_template`, `toggle_mail_template_active`, khóa cố định `EVENT_CODE` khi lưu nháp), dọn sạch >220 dòng lắp HTML thủ công tại `user.py`, `user_export.py`, `template_export_import.py`, `report_center_export.py`, `password_reset.py`. (`33 passed`).
  - **Luồng C**: Xây mới `app/ui/assets/mail_studio.css`, nâng cấp `app/ui/assets/mail_drag_drop.js` (chèn Token trực tiếp tại con trỏ + lọc nhanh Token), viết lại `app/ui/pages/mail_template_studio.py` V2 (Canvas liền mạch + Floating Action Pill + `<iframe srcDoc>` Preview + Plain Text + Outline Tree + Drawer Danh mục & Rule Binding `860px` + Version Switcher + giữ nguyên DFF `MAIL_TEMPLATE`) và bổ sung banner điều hướng trên `/settings`. (`38 passed`).
- **2026-12-08 (Bước 4 — Tích hợp, E2E & Ponytail Audit)**:
  - Đồng bộ dải màu Header & `footerText` của `Master Brand Shell` giữa Edit Canvas và `render_html_email`; mở rộng kích thước Drawer Danh mục & Quy tắc lên `860px` (`zIndex=1200`) để hiển thị trọn vẹn bảng 7 cột không cắt chữ.
  - Kết quả kiểm tra: `uv run poe lint` xanh, `uv run poe typecheck` xanh (`254 source files`), `uv run poe security-check` đạt `6/6`, `uv run poe memory-check` xanh, `113 passed` unit/integration regression tests, `tests/e2e/test_mail_studio_v2_e2e.py` xanh ở cả `1440×900` và `1366×768` (Sáng & Tối, 0 console/page/HTTP 5xx errors).
  - Rà soát `ponytail-review`: `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).
- **2026-12-08 (Tinh chỉnh UX trực tiếp theo phản hồi thực tế & Bài học UI-010)**:
  - **Cuộn dọc độc lập cả 3 card & Padding/Margin**: Bổ sung `grid-template-rows: minmax(0, 1fr)` cho `.mail-studio-grid-3col`, bỏ selector `[data-active]` sai trên `.mantine-Tabs-panel` của Mantine v8, tăng khoảng đệm lề trái/phải (`--space-16` / `--space-24`) và khoảng cách giữa các thành phần trong cả 3 card, định kiểu thanh cuộn rõ nét cả chế độ Sáng/Tối.
  - **Khối & Thuộc tính Chỉ báo (`Indicator`)**: Khôi phục khối `Chỉ báo` trên thư viện khối và hộp cấu hình `Chỉ báo nhấn mạnh` (`Chấm tròn`, `Thanh đứng`, `Nhãn màu`, màu sắc, hình dáng) trong bảng Thuộc tính bên phải; đồng bộ hiển thị `has_indicator` (thanh đứng `4px solid`) trên Canvas Soạn thảo khớp 100% với Xem trước HTML.
  - **Thanh tiến trình Gửi thử (`Gửi email thử nghiệm`)**: Bổ sung `dmc.Progress(striped=True, animated=True)` kích hoạt tức thì (`0ms` qua `clientside_callback`) kèm trạng thái `loading` của nút `Gửi ngay` trong suốt quá trình kết nối SMTP.
  - **Ghi bài học Project Learning Memory**: Ghi nhận [`UI-010`](../../ai-memory/lessons/UI-010-inner-card-scroll-grid-minmax-and-e2e-scroll-verify.md), cập nhật chỉ mục `memory-reindex`, vượt qua `memory-check` và bổ sung kiểm thử E2E Playwright xác minh `scrollHeight > clientHeight` & `scrollTop > 0` trên cả 3 card cùng lúc.
  - **Đồng bộ 100% Layout giữa Soạn thảo và Xem trước HTML (Single Source of Truth)**: Loại bỏ toàn bộ >550 dòng dựng xấp xỉ component Dash riêng trên Edit Canvas; hợp nhất về `render_block_fragment_html` và `render_brand_shell_fragments_html` trong `app/engine/mail_renderer.py`, sửa bo góc `badge` thành viên thuốc `999px` (nằm cùng 1 dòng với văn bản thay vì elip `50%` hay rớt dòng `<p>`), dùng `outline` âm `0px` không đẩy kích thước khối và tự động đồng bộ chiều cao `#mail-studio-preview-iframe` không sinh thanh cuộn lồng.
