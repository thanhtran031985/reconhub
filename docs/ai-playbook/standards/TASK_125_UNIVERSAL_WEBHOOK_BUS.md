# 125-universal-webhook-bus — Universal Outbound Event Bus (Audit-Driven Transactional Outbox, Dynamic Event Catalog & Content Filtering)

- Mã: `TASK_125_UNIVERSAL_WEBHOOK_BUS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-08 - Giai đoạn: GĐ3 - Phụ thuộc: 121, 123 - Nhánh git: feat/125-universal-webhook-bus Chuyển đổi kiến trúc Outbound Webhook từ danh sách 5 mã sự kiện khóa cứng (`Literal`) và đặt lệnh `emit_outbound_event` thủ công rải rác sang **Universal Outbound Event Bus 2 tầng** chuẩn Big Tech: 1. **Tầng tự động toàn hệ thống (Audit-Driven Event Bus)**: móc trực tiếp tại điểm giao dịch trung tâm `write_audit_log(...)` (`app/core/audit.py`

# 125-universal-webhook-bus — Universal Outbound Event Bus (Audit-Driven Transactional Outbox, Dynamic Event Catalog & Content Filtering)

- Ngày tạo: 2026-12-08
- Giai đoạn: GĐ3
- Phụ thuộc: 121, 123
- Nhánh git: feat/125-universal-webhook-bus

## Mục tiêu
Chuyển đổi kiến trúc Outbound Webhook từ danh sách 5 mã sự kiện khóa cứng (`Literal`) và đặt lệnh `emit_outbound_event` thủ công rải rác sang **Universal Outbound Event Bus 2 tầng** chuẩn Big Tech:
1. **Tầng tự động toàn hệ thống (Audit-Driven Event Bus)**: móc trực tiếp tại điểm giao dịch trung tâm `write_audit_log(...)` (`app/core/audit.py` — nơi >140 hành động nghiệp vụ của toàn bộ các phân hệ đã đi qua trong cùng transaction và đã che bí mật), giúp **mọi chức năng hiện hữu và tương lai tự động phát được Outbound Webhook (`AUDIT.<ENTITY>.<ACTION>`, `AUDIT.<ENTITY>.*`, `AUDIT.*`) mà không cần sửa code từng chức năng**.
2. **Tầng sự kiện nghiệp vụ giàu ngữ cảnh (Domain Events)**: giữ tương thích 100% và nối đầy đủ các sự kiện tổng hợp chưa gắn hoặc cần giàu số liệu (`REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED`, bên cạnh `RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED`, `INGEST_COMPLETED`, `INGEST_FAILED`).
3. **Danh mục sự kiện động, Lọc điều kiện nội dung (Content-based Filter) & Xem thử JSON phổ quát**: Admin chọn sự kiện theo phân hệ ngay trên `/integrations`, lọc theo điều kiện trường dữ liệu (ví dụ chỉ bắn khi `new_data.status = DONE`) và xem thử JSON / MS Teams Card / Slack / Custom JSON cho bất kỳ sự kiện nào.

## Phạm vi
- Xây dựng module danh mục & khớp mẫu sự kiện `app/engine/webhook_events.py` (hàm thuần): chuẩn hóa mã sự kiện Domain & Audit, khớp wildcard (`AUDIT.*`, `AUDIT.<ENTITY>.*`, `AUDIT.<ENTITY>.<ACTION>`, hỗ trợ bí danh tiền tố `RECON_`), bộ lọc điều kiện nội dung (`field_equals` theo đường dẫn dấu chấm), tự sinh `envelope` mẫu và tóm tắt tiếng Việt cho `SLACK_CHAT` / `TEAMS_CARD` với mọi sự kiện.
- Mở rộng `app/schemas/webhook.py`: bỏ `Literal` 5 mã cứng, thay bằng validator cú pháp an toàn cho mọi Domain Event và Audit Event Pattern; mở rộng `WebhookEventFilter` tương thích ngược thêm `report_id`, `report_ids`, `actor`, `field_equals` (giới hạn số cặp & độ dài an toàn).
- Nâng cấp `app/core/audit.py` & `app/services/webhook_outbound.py`:
  - Bổ sung cơ chế listener sau ghi audit (`register_audit_listener`) trong `app/core/audit.py` không tạo vòng import ngược từ `app/core` lên `app/services`, bọc trong `SAVEPOINT` (`conn.begin_nested()`) để an toàn tuyệt đối với cả DB test cục bộ thiếu bảng webhook, nhưng vẫn giữ tính nguyên tử **Transactional Outbox** trên DB thật.
  - Chặn đệ quy vô hạn bằng danh sách loại trừ thực thể hạ tầng webhook (`RECON_WEBHOOK_OUTBOX`, `RECON_WEBHOOK_SUBSCRIPTION`, `RECON_WEBHOOK_ENDPOINT`, `RECON_WEBHOOK_INBOX`) và cờ chống tái nhập (`contextvars.ContextVar`).
  - Bổ sung bộ nhớ đệm danh sách Subscription đang bật theo `db_url` (TTL ngắn 2 giây + xóa tức thì khi thêm/sửa/xóa Subscription) để `write_audit_log` tốn `0` câu truy vấn DB phụ khi không có Subscription khớp.
  - Bổ sung hàm dịch vụ liệt kê danh mục sự kiện động (hợp nhất Domain Events + Catalog chuẩn từ codebase + `SELECT DISTINCT ENTITY, ACTION FROM RECON_AUDIT_LOG`).
- Nối hoàn chỉnh các Domain Events giàu ngữ cảnh còn thiếu:
  - `REPORT_EXPORT_READY` và `REPORT_EXPORT_FAILED` trong `app/services/report_export.py` (gồm `export_id`, `run_id`, `report_id`, `report_code`, `report_name`, `format`, `row_count`, `part_count`, `file_size`, `created_by`, `download_path`).
  - `BATCH_RUN_COMPLETED` trong `app/services/batch_run.py` khi bộ đối soát chuyển sang trạng thái hoàn tất.
- Nâng cấp giao diện Tab **Outbound Webhooks** trên `app/ui/pages/integrations.py`:
  - `MultiSelect` sự kiện gom nhóm theo phân hệ (Sự kiện nghiệp vụ chuẩn + các phân hệ Hệ thống tự động qua Audit + sự kiện mới phát sinh trong DB).
  - Thêm ô lọc `Lọc theo báo cáo` và `Điều kiện lọc dữ liệu` (nhãn sạch chuẩn `UI-007`), sửa bố cục hàng điều khiển để nút **Xem thử JSON** không bị cắt chữ ở `1366×768` và `1440×900`, cho phép chọn sự kiện bất kỳ trong danh sách đã đăng ký để xem thử JSON / MS Teams / Slack / Custom JSON.

## Ngoài phạm vi
- Không thay đổi database schema (tận dụng nguyên vẹn các cột JSON `EVENTS_JSON`, `FILTER_JSON`, `PAYLOAD_MODE`, `PAYLOAD_TEMPLATE` đã có trên `RECON_WEBHOOK_SUBSCRIPTION` và `RECON_WEBHOOK_OUTBOX`).
- Không xây dựng ngôn ngữ biểu thức tùy ý (`eval` / regex động từ người dùng) trong bộ lọc sự kiện để tránh ReDoS và lỗi bảo mật.
- Không bắn Outbound Webhook cho các thao tác chỉ đọc (`SELECT` / mở trang) không ghi `RECON_AUDIT_LOG`.

## Thiết kế
- `designs/reference/preview-fluent.html` (Fluent Compact + Master–Detail trên `/integrations`)
- `docs/DESIGN_SYSTEM.md`

## Spec liên quan
- `docs/specs/06_security_ops.md`
- `docs/tasks/123-outbound-webhooks/task.md`

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/core/audit.py` (`write_audit_log`): điểm hội tụ duy nhất của 168 điểm ghi kiểm toán và 142 cặp `(ENTITY, ACTION)` trên toàn bộ các phân hệ, luôn chạy trong cùng `Connection` giao dịch và đã có `_mask_sensitive`.
  - `app/services/webhook_outbound.py` & `app/engine/webhook_payload.py` (Task 123): đã có hạ tầng Outbox bất đồng bộ, xác thực đích 2 lớp, ký HMAC-SHA256 Standard Webhooks, chống SSRF và bộ biến đổi cây cú pháp JSON AST (`STANDARD`, `DATA_ONLY`, `SLACK_CHAT`, `TEAMS_CARD`, `CUSTOM_JSON`).
  - `app/schemas/mail_events.py` & `app/services/mail_dispatcher.py` (Task 124): mô hình Registry hợp đồng sự kiện kèm sinh payload mẫu cho trình xem trước.
- **Chuẩn ngành / Big Tech tham chiếu**:
  - **Salesforce Change Data Capture (CDC) & ServiceNow Business Rules**: móc sự kiện tự động ở tầng ghi giao dịch/audit trung tâm để mọi bảng nghiệp vụ mới đều phát được sự kiện ra ngoài mà không cần sửa code từng màn hình.
  - **Stripe Webhooks (`customer.*`, `invoice.paid`) & GitHub Organization Webhooks**: kết hợp song song **Rich Domain Events** (gói dữ liệu tổng hợp chuyên biệt) và **Resource Action Wildcards** (`<resource>.<action>`, `<resource>.*`), giúp đối tác tích hợp dùng được cả sự kiện tóm tắt lẫn sự kiện chi tiết từng thao tác quản trị.
  - **AWS EventBridge Input Transformer & Content-based Filtering**: lọc sự kiện theo giá trị trường JSON (`field_equals`, ví dụ `new_data.status = DONE`) trước khi đẩy vào hàng đợi gửi mạng để giảm nhiễu, kết hợp biến đổi JSON AST không dùng `eval`.
  - **Debezium / Microservices Transactional Outbox**: ghi bản tin vào bảng `OUTBOX` trong cùng DB transaction với thao tác nghiệp vụ (bọc `SAVEPOINT` an toàn) để đảm bảo không mất tin và không bắn tin ma khi transaction rollback.

## Quyết định kiến trúc
- **Kiến trúc 2 không gian tên sự kiện (Dual-Namespace Event Bus) không cần migration DB**:
  1. Không gian **Domain Events** (`RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED`, `INGEST_COMPLETED`, `INGEST_FAILED`, `REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED`): phát từ điểm chốt kết quả tổng hợp với đầy đủ số liệu làm giàu.
  2. Không gian **Audit Events** (`AUDIT.<ENTITY>.<ACTION>`, hỗ trợ wildcard `AUDIT.<ENTITY>.*` và `AUDIT.*`): phát tự động 100% từ `write_audit_log` trong `app/core/audit.py`. Vì tách tiền tố `AUDIT.`, một Subscription chọn `REPORT_EXPORT_READY` sẽ không bao giờ bị bắn trùng 2 lần bởi bản ghi audit `RECON_RPT_EXPORT.EXECUTE_EXPORT`.
- **Đảo chiều phụ thuộc bằng Listener Registry + `SAVEPOINT` + `ContextVar`**:
  - `app/core/audit.py` chỉ giữ danh sách hàm callback `register_audit_listener(fn)` và cờ `ContextVar` chống tái nhập; `app/services/webhook_outbound.py` tự đăng ký listener khi nạp module → giữ sạch kiến trúc phân tầng `core` < `services`, không có circular import.
  - Khi gọi listener trong `write_audit_log`, bọc bằng `conn.begin_nested()` (`SAVEPOINT`): nếu DB thật commit thì bản tin Outbox commit nguyên tử cùng giao dịch nghiệp vụ; nếu unit test chỉ tạo bảng cục bộ (không tạo bảng `RECON_WEBHOOK_SUBSCRIPTION`) thì chỉ rollback `SAVEPOINT` mà không làm hỏng giao dịch chính.
- **Tối ưu hiệu năng `O(1)` trên đường nóng `write_audit_log`**:
  - Cache danh sách Subscription đang bật trong bộ nhớ theo khóa `str(conn.engine.url)` với TTL `2.0` giây và chủ động xóa cache ngay khi `create` / `update` / `delete` Subscription. Khi hệ thống không có Subscription nào khớp, mỗi lần gọi `write_audit_log` tốn `0` câu SQL phụ.

## Các bước
### Bước 1 — Engine Danh mục Sự kiện Động, Khớp Wildcard, Lọc Nội dung & Xem trước Phổ quát
- Làm:
  - Tạo `app/engine/webhook_events.py` (hàm thuần): định nghĩa catalog Domain Events + nhóm phân hệ Audit chuẩn (kèm nhãn tiếng Việt), hàm kiểm tra cú pháp mã/pattern sự kiện, hàm khớp sự kiện `matches_event_pattern(subscribed_patterns, emitted_event)` (hỗ trợ cả bí danh có/không tiền tố `RECON_`, ví dụ `AUDIT.USER.*` và `AUDIT.RECON_USER.*`), hàm kiểm tra điều kiện lọc nội dung `matches_payload_conditions(data, field_equals)` theo đường dẫn dấu chấm, và bộ sinh `envelope` mẫu thông minh cho mọi Domain Event lẫn `AUDIT.<ENTITY>.<ACTION>`.
  - Cập nhật `app/engine/webhook_payload.py` và `app/schemas/webhook.py`: mở rộng `WebhookSubscriptionCreateDTO` / `UpdateDTO` chấp nhận mọi pattern hợp lệ, mở rộng `WebhookEventFilter` thêm `report_id`, `report_ids`, `actor`, `field_equals`, và nâng cấp `_format_human_summary_line` + `build_sample_preview_envelope` để `SLACK_CHAT`, `TEAMS_CARD`, `STANDARD`, `DATA_ONLY`, `CUSTOM_JSON` hiển thị đầy đủ cho cả `REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED` và mọi sự kiện `AUDIT.*`.
- Test viết trước: `tests/unit/test_webhook_universal_events.py` và mở rộng `tests/unit/test_webhook_outbound_schema.py` (kiểm tra khớp exact/wildcard/alias `RECON_`, chặn pattern sai cú pháp, lọc `field_equals`, render `TEAMS_CARD` & `CUSTOM_JSON` cho `REPORT_EXPORT_READY` và `AUDIT.USER.CREATE_USER`).
- Kiểm tra: `uv run pytest tests/unit/test_webhook_universal_events.py tests/unit/test_webhook_outbound_schema.py -q` → xanh 100%.

### Bước 2 — Hook `write_audit_log` Nguyên tử (Transactional Outbox), Cache `O(1)` & Chống Đệ quy
- Làm:
  - Cập nhật `app/core/audit.py`: thêm `AuditLogEvent`, `register_audit_listener`, cờ chống tái nhập `ContextVar` và gọi listener an toàn qua `conn.begin_nested()` ngay sau khi ghi `RECON_AUDIT_LOG` (truyền dữ liệu `masked_old` / `masked_new` đã che bí mật).
  - Cập nhật `app/services/webhook_outbound.py`: đăng ký listener `_on_audit_log_written`, bỏ qua các bảng hạ tầng `_EXCLUDED_WEBHOOK_AUDIT_ENTITIES`, tra cứu cache Subscription đang bật (TTL 2s + invalidate tức thì khi CRUD), đối chiếu pattern + `FILTER_JSON` (`template_id`, `dataset_id`, `report_id`, `actor`, `field_equals`) và ghi thẳng vào `RECON_WEBHOOK_OUTBOX` trong cùng transaction; bổ sung service `list_available_webhook_events(ctx)` hợp nhất catalog chuẩn với `SELECT DISTINCT ENTITY, ACTION FROM RECON_AUDIT_LOG`.
- Test viết trước: mở rộng `tests/unit/test_webhook_outbound_service.py` (kiểm chứng: gọi bất kỳ hành động ghi `write_audit_log` như tạo User / cập nhật Issue / xuất Báo cáo đều tự động sinh bản tin Outbox khi đăng ký `AUDIT.*` mà không cần sửa service đó; rollback transaction chính thì Outbox cũng rollback; `PING`/`RETRY` trên bảng `RECON_WEBHOOK_*` không gây lặp vô hạn; DB cục bộ thiếu bảng webhook vẫn ghi `write_audit_log` bình thường; mật khẩu/token bị che `***` hoặc lược bỏ 100%).
- Kiểm tra: `uv run pytest tests/unit/test_webhook_outbound_service.py -q` → xanh 100%.

### Bước 3 — Nối Đầy đủ Domain Events (`REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED`)
- Làm:
  - Cập nhật `app/services/report_export.py`: phát `REPORT_EXPORT_READY` khi chốt `STATUS = "DONE"` (kèm `export_id`, `run_id`, `report_id`, `report_code`, `report_name`, `format`, `row_count`, `part_count`, `file_size`, `created_by`, `download_path`) và `REPORT_EXPORT_FAILED` trong `_fail_export` khi chốt `STATUS = "FAILED"`.
  - Cập nhật `app/services/batch_run.py`: phát `BATCH_RUN_COMPLETED` khi phiên chạy bộ đối soát hoàn tất tất cả mục (`DONE` / `PARTIAL` / `FAILED`) kèm tổng hợp số mục thành công/lỗi.
- Test viết trước: bổ sung test tích hợp trong `tests/unit/test_webhook_outbound_service.py` (chạy thật `execute_export` của báo cáo với Subscription đăng ký `REPORT_EXPORT_READY` + lọc `report_id`, xác nhận Outbox nhận đúng payload báo cáo và gửi sang mock HTTP receiver của MS Teams / Custom JSON thành công).
- Kiểm tra: `uv run pytest tests/unit/test_report_export.py tests/unit/test_webhook_outbound_service.py -q` → xanh 100%.

### Bước 4 — Giao diện `/integrations` (Chọn Sự kiện Động theo Phân hệ, Bộ lọc Điều kiện & Xem thử JSON) + E2E
- Làm:
  - Cập nhật Tab **Outbound Webhooks** trong `app/ui/pages/integrations.py`:
    - Nạp danh mục sự kiện gom nhóm (`group` / `items`) từ `list_available_webhook_events` cho `ig-out-events` (gồm nhóm *Sự kiện nghiệp vụ chuẩn* và các nhóm *Tự động theo phân hệ Audit*).
    - Bổ sung ô `Lọc theo báo cáo` và `Điều kiện lọc dữ liệu` (ví dụ nhập `new_data.status=DONE` trong `placeholder`, giữ `label` sạch chuẩn `UI-007`).
    - Cân chỉnh lại lưới cột hàng nút gạt & nút **Xem thử JSON** (`.rh-inline-switch-cell` chuẩn `UI-008`, đủ độ rộng không cắt chữ `Xem thử JSO` ở cả `1366×768` và `1440×768`), bổ sung chọn sự kiện mẫu ngay trong Modal Xem trước JSON và cập nhật danh sách biến `{{...}}` gợi ý theo đúng loại sự kiện đang xem.
- Test viết trước: cập nhật `tests/unit/test_page_integrations.py` (guard `UI-007`, `UI-008`, render danh mục sự kiện động, lưu & nạp bộ lọc `field_equals` / `report_id`, xem trước JSON cho `REPORT_EXPORT_READY` và `AUDIT.USER.CREATE_USER`) và `tests/e2e/test_integrations_e2e.py` (kiểm chứng ở `1440×900` và `1366×768` Sáng/Tối: nút `Xem thử JSON` hiển thị trọn vẹn chữ, chọn sự kiện Audit tự động bắn thật tới HTTP receiver, card chi tiết cuộn dọc chuẩn `UI-010`).
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe memory-check`, `uv run pytest tests/unit/test_page_integrations.py tests/e2e/test_integrations_e2e.py -q` → xanh toàn bộ.

## Chấp nhận khi
- [ ] Mọi chức năng trong hệ thống có gọi `write_audit_log` đều có thể đăng ký bắn Outbound Webhook tự động qua `AUDIT.<ENTITY>.<ACTION>`, `AUDIT.<ENTITY>.*` hoặc `AUDIT.*` ngay trên giao diện `/integrations` mà không cần sửa code của chức năng đó.
- [ ] Giao dịch nghiệp vụ rollback thì bản tin Outbox phát sinh từ `write_audit_log` cũng tự động rollback (Transactional Outbox); không bao giờ xảy ra vòng lặp vô hạn khi thao tác trên các bảng `RECON_WEBHOOK_*`.
- [ ] Khi xuất file báo cáo hoàn tất (`execute_export`), hệ thống phát sự kiện `REPORT_EXPORT_READY` đầy đủ thông tin báo cáo (`export_id`, `report_id`, `report_code`, `report_name`, `format`, `row_count`, `download_path`) và `REPORT_EXPORT_FAILED` khi lỗi.
- [ ] Màn hình `/integrations` hiển thị danh mục sự kiện gom nhóm rõ ràng, hỗ trợ lọc điều kiện dữ liệu (`field_equals`), nút **Xem thử JSON** không bị cắt chữ ở `1366×768` & `1440×900` và xem trước chính xác cho cả `STANDARD`, `DATA_ONLY`, `SLACK_CHAT`, `TEAMS_CARD`, `CUSTOM_JSON`.
- [ ] Không lộ bất kỳ trường nhạy cảm nào (`password`, `secret`, `token`, `_enc`, `api_key`, `private_key`) trong Outbox, Preview hay Log; `uv run poe security-check` đạt 6/6.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` và Playwright E2E xanh.

### Data Model Impact
- [x] Task không thay đổi database schema (tái sử dụng nguyên vẹn `EVENTS_JSON` và `FILTER_JSON` trên `RECON_WEBHOOK_SUBSCRIPTION` và `PAYLOAD_JSON` trên `RECON_WEBHOOK_OUTBOX`).

## Câu hỏi mở
- Không còn.
