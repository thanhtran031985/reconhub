# Kế hoạch triển khai — 124-mail-studio-v2

```text
Applicable lessons:
- UI-001 (active, high): Không import trực tiếp giữa các module trang Dash trong app/ui/pages
- UI-006 (active, medium): Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT
- UI-007 (active, medium): Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu
- UI-008 (active, medium): Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn
- UI-009 (active, medium): Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng

Pre-implementation checks:
- [UI-001] Tuyệt đối không import chéo từ `app.ui.pages.*` sang `mail_template_studio.py` hoặc `settings.py`; chỉ dùng component/service chung.
- [UI-007] Toàn bộ `label` của `TextInput`, `Textarea`, `Select`, `NumberInput` trên Studio V2 viết tiếng Việt ngắn gọn 1 dòng, chuyển toàn bộ gợi ý `vd:` / mã biến sang `placeholder` hoặc `description`.
- [UI-008] Mọi `dmc.Switch` / `dmc.Checkbox` đứng cùng hàng ngang với ô nhập có `label` đều bọc trong `.rh-inline-switch-cell`.
- [UI-009 / UI-006] Danh mục mẫu email trong Drawer dùng cấu trúc lọc tìm kiếm tức thì gọn nhẹ hoặc bảng chuẩn đồng bộ, giữ trọn tab DFF `MAIL_TEMPLATE`.

Planned regression guards:
- `tests/unit/test_page_registry_guard.py` (chặn cross-page import)
- `tests/unit/test_dark_mode73.py` (chặn hardcode màu làm hỏng Dark Mode)
- `tests/unit/test_dff_tab_pages.py` (bảo toàn tích hợp DFF `MAIL_TEMPLATE` & `handle_save_draft`)
- `tests/unit/test_perm_registry.py` (mọi `@service` nhận `ctx` đều khai báo `@requires_menu`)
- `tests/unit/test_mail_dispatcher.py` & `tests/unit/test_page_mail_template_studio.py`

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase: Kế thừa cách tổ chức Persistent Studio không cuộn toàn trang của `/report-studio` & `/form-designer`, hạ tầng gửi SMTP multipart `app/engine/mailer.py`, và hợp đồng DFF `MAIL_TEMPLATE` trong `app/ui/components/dff_tab.py`.
- Chuẩn ngành / Big Tech tham chiếu:
  1. Stripe / Linear / Knock.app: Tách 3 tầng `Master Brand Shell` (Header/Footer thương hiệu dùng chung) != `Data-Driven Body Blocks` (`Key-Value Info`, `Dynamic KPIs`, `Semantic Callout`, `Data Table`) != `Event Rule Binding` (`RECON_MAIL_RULE_BINDING`).
  2. Novu Framework / React Email: Contract-first bằng Pydantic (`app/schemas/mail_events.py`) làm nguồn sự thật duy nhất cho cả danh mục biến trên UI, mock scenario và runtime context; cổng `dispatch_event_mail` 1 dòng lệnh thay cho 50 dòng lắp HTML thủ công.
  3. Stripo / MJML: 1 trình biên dịch HTML duy nhất; chế độ Edit là tờ thư liền mạch có Floating Action Pill khi hover/select; chế độ Preview nhúng thẳng HTML biên dịch vào `<iframe srcDoc>` cô lập hoàn toàn CSS.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: Tái sử dụng `app/engine/mailer.py` (`send_smtp_email`, `AttachmentSpec`), `app/services/smtp_settings.py` (`get_smtp_config_internal`, `build_app_url`), `app/ui/components/alert_box.py`, `empty_state.py`, `notification.py`, `dff_tab.py`. Xóa bỏ hơn 250 dòng lắp ghép HTML/token trùng lặp rải rác ở 5 service và gộp 2 cơ chế đăng ký token chồng chéo về 1 contract.
- Scale & tải thực tế: 0 N+1 query (truy vấn danh sách template + active version + rule binding bằng JOIN/GROUP BY gọn trong 1 kết nối), 0 reflection DB lặp qua VPN (chỉ quét metadata SQLAlchemy Core in-memory đã nạp sẵn), kích hoạt version và gắn Rule Binding chạy trong giao dịch nguyên tử (`engine.begin()`).
- Security & RBAC: Mọi service kiểm quyền server-side (`@requires_menu("mail_template_studio")` + `_require_mail_studio_write_role` chặn `VIEWER` ghi/kích hoạt/gắn rule); giá trị mọi token đều qua `html.escape` trước khi áp Markdown-lite an toàn (chống XSS tuyệt đối); chỉ cho phép liên kết nút bấm thuộc whitelist `links.*` hoặc đường dẫn nội bộ `/...`; không lộ `PASSWORD_HASH` hay cột nhạy cảm trong token introspection; ghi `RECON_AUDIT_LOG` trong cùng transaction.
```

---

## Chiến lược thực thi song song (3 Luồng độc lập không đụng file)

Để rút ngắn tối đa thời gian thực thi mà không xung đột trạng thái file (`dispatching-parallel-agents`), khóa cứng giao diện hàm (Interface Contract) giữa 3 luồng:

### Hợp đồng giao tiếp cố định giữa 3 luồng
1. **`app/schemas/mail_events.py` (Luồng A cung cấp cho Luồng B & C)**:
   - `MailTokenSpec(key, label, data_type, category, description="", example_value=None)`
   - `MailEventContract(code, menu_code, label, description, default_subject, default_preheader="", payload_model=..., scenarios=...)`
   - `get_mail_event_contract(event_code: str) -> MailEventContract | None`
   - `list_mail_event_contracts() -> list[MailEventContract]`
   - `build_mail_context(event_code: str, payload: BaseModel | Mapping[str, Any] | None, scenario: str | None = None) -> dict[str, Any]` (tự trải phẳng cả `prefix.field` lẫn `field`, giữ đầy đủ system tokens).
   - Các sự kiện chuẩn đăng ký sẵn: `BATCH_RUN_COMPLETED`, `REPORT_EXPORT_COMPLETED`, `TEMPLATE_LIST_EXPORT`, `USER_LIST_EXPORT`, `USER_CREATED`, `PASSWORD_RESET`, `GENERAL_EXPORT`.
   - `app/engine/mail_event_registry.py` và `app/engine/mail_token_inspector.py` giữ đủ chữ ký hàm cũ (`get_event_definition`, `list_event_definitions`, `get_sample_payload`, `get_available_pages`, `introspect_tokens_for_page`, `get_mock_payload_for_page`, `get_table_columns_options_for_page`, `get_all_valid_tokens_set`, `COLUMN_LABELS`) đọc từ nguồn thống nhất.
2. **`app/engine/mail_renderer.py` (Luồng A cung cấp cho Luồng B & C)**:
   - Hỗ trợ `design["brandShell"]` (`{"enabled": bool, "subtitle": str, "footerNote": str}` — mặc định `enabled=False` cho thiết kế V1 cũ đã có block `header`/`footer` riêng, `enabled=True` cho thiết kế V2 mới).
   - Hỗ trợ đầy đủ các loại block: `header`, `text`, `callout` (và tương thích `alert`, `indicator`), `info` (hỗ trợ `items: [{"key": ..., "value": ..., "mono": bool}]`), `kpi` (hỗ trợ `metrics: [{"label": ..., "value": ..., "tone": ...}]`), `table`, `button`, `divider`, `spacer`, `footer`.
   - Giữ nguyên chữ ký `render_html_email(design, context, preheader="") -> str`, `render_plain_text(design, context) -> str`, `validate_design(design, event_code, subject="", name="", menu_code=None) -> list[str]`, `evaluate_condition`, `resolve_tokens`, `compute_design_hash`, `sanitize_color`, `clamp_int`, `format_safe_inline_text(raw_text, context) -> str`.
3. **`app/services/mail_template_studio.py` & `app/services/mail_dispatcher.py` (Luồng B cung cấp cho Luồng C & các service)**:
   - Giữ nguyên và nâng cấp: `list_mail_templates`, `get_mail_template_detail`, `create_mail_template`, `save_draft_version` (không tự ý ghi đè `EVENT_CODE` của mẫu đã tạo), `activate_version`, `clone_version`, `test_send_template`, `get_active_template_for_event`.
   - Bổ sung mới (có `@service` + `@requires_menu("mail_template_studio")`):
     - `list_rule_bindings(ctx) -> ServiceResult[list[dict[str, Any]]]`
     - `bind_event_template(ctx, event_code: str, template_id: int | None) -> ServiceResult[dict[str, Any]]`
     - `toggle_mail_template_active(ctx, template_id: int, is_active: bool) -> ServiceResult[dict[str, Any]]`
   - `app/services/mail_dispatcher.py`:
     - `compile_event_mail(event_code: str, payload: Any, *, custom_subject: str | None = None, fallback_subject: str = "") -> CompiledMail`
     - `dispatch_event_mail(event_code: str, recipients: list[str], payload: Any, *, custom_subject: str | None = None, fallback_subject: str = "", attachments: list[AttachmentSpec] | None = None, smtp_cfg: dict[str, Any] | None = None, send_fn: Any = None, timeout: int = 10) -> dict[str, Any]`

---

## Chi tiết từng bước

### Bước 1 (Luồng A) — Schema Sự kiện thống nhất & Renderer V2
- **File tạo/sửa**: `app/schemas/mail_events.py` (tạo mới), `app/engine/mail_event_registry.py`, `app/engine/mail_token_inspector.py`, `app/engine/mail_renderer.py`, `tests/unit/test_mail_event_registry.py`, `tests/unit/test_mail_renderer.py`.
- **Kiểm tra**: `uv run pytest tests/unit/test_mail_event_registry.py tests/unit/test_mail_renderer.py -q`.

### Bước 2 (Luồng B) — Unified Mail Dispatcher, Rule Binding & Refactor 5 Callers
- **File tạo/sửa**: `app/services/mail_dispatcher.py` (tạo mới), `app/services/mail_template_studio.py`, `app/services/user.py`, `app/services/user_export.py`, `app/services/template_export_import.py`, `app/services/report_center_export.py`, `app/services/password_reset.py`, `tests/unit/test_mail_dispatcher.py` (tạo mới), `tests/unit/test_mail_template_service.py`.
- **Kiểm tra**: `uv run pytest tests/unit/test_mail_dispatcher.py tests/unit/test_mail_template_service.py tests/unit/test_template_email.py tests/unit/test_mail_token_inspector_and_user_export.py -q`.

### Bước 3 (Luồng C) — Giao diện Mail Template Studio V2 & Chèn Token tại con trỏ
- **File tạo/sửa**: `app/ui/assets/mail_studio.css` (tạo mới), `app/ui/assets/mail_drag_drop.js`, `app/ui/pages/mail_template_studio.py`, `app/ui/pages/settings.py`, `tests/unit/test_page_mail_template_studio.py`.
- **Kiểm tra**: `uv run pytest tests/unit/test_page_mail_template_studio.py tests/unit/test_dff_tab_pages.py tests/unit/test_dark_mode73.py tests/unit/test_page_registry_guard.py -q`.

### Bước 4 — Tích hợp, Kiểm thử toàn bộ & Audit Ponytail
- **Lệnh kiểm tra**:
  - `uv run poe lint`
  - `uv run poe typecheck`
  - `uv run poe security-check`
  - `uv run pytest tests/unit/test_mail_*.py tests/unit/test_page_mail_template_studio.py tests/unit/test_template_email.py tests/unit/test_dff_tab_pages.py tests/unit/test_perm_registry.py tests/unit/test_dark_mode73.py tests/unit/test_page_registry_guard.py tests/unit/test_page_settings_email_template.py -q`
