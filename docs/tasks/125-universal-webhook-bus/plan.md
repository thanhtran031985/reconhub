# Kế hoạch — 125-universal-webhook-bus

```text
Applicable lessons:
- UI-001: Không import trực tiếp giữa các module trang Dash trong app/ui/pages.
- UI-007: Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung 1 dòng, không ghi VD:, tên biến hay hằng số kỹ thuật.
- UI-008: Canh giữa hàng dọc bằng .rh-inline-switch-cell cho dmc.Switch đứng cùng hàng với TextInput / Select có nhãn.
- UI-009: Giữ nguyên lưới Tabulator cho bảng Outbox trên /integrations.
- UI-010: Khóa chiều cao cuộn nội bộ cho card chi tiết và kiểm chứng thực tế scrollHeight > clientHeight & scrollTop > 0 ở 1366×768.
- API-001: Giữ nguyên vẹn payload và template người dùng đã cấu hình, không tự ý ghi đè trường trong CUSTOM_JSON.

Pre-implementation checks:
- Không thay đổi DB schema (tái sử dụng nguyên vẹn EVENTS_JSON, FILTER_JSON trên RECON_WEBHOOK_SUBSCRIPTION và PAYLOAD_JSON trên RECON_WEBHOOK_OUTBOX).
- Không tạo vòng import ngược từ app/core/audit.py lên app/services/webhook_outbound.py (dùng cơ chế đăng ký listener đảo chiều).
- Mọi nhãn ô nhập mới trên /integrations tuân thủ UI-007; cụm nút gạt + nút "Xem thử JSON" đủ độ rộng không bị cắt chữ ở 1366×768.

Planned regression guards:
- Unit test kiểm chứng DB test cục bộ (chỉ tạo bảng RECON_AUDIT_LOG, không có bảng RECON_WEBHOOK_SUBSCRIPTION) vẫn chạy write_audit_log xanh 100% nhờ SAVEPOINT.
- Unit test chống lặp đệ quy vô hạn khi đăng ký AUDIT.* và thực hiện CRUD / PING / RETRY trên các bảng RECON_WEBHOOK_*.
- Unit & E2E guard kiểm tra UI-007 (label sạch), UI-008 (.rh-inline-switch-cell), nút "Xem thử JSON" không tràn/cắt chữ và UI-010 (cuộn dọc card chi tiết).

Benchmark & Reference (Internal + Big Tech):
- Chức năng tương tự trong codebase:
  + app/core/audit.py (write_audit_log): điểm hội tụ của 168 thao tác ghi và 142 cặp (ENTITY, ACTION) trên toàn bộ 25+ thực thể của ReconHub, chạy trong cùng Connection giao dịch và đã có _mask_sensitive.
  + app/services/webhook_outbound.py & app/engine/webhook_payload.py (Task 123): hạ tầng Outbox, xác thực đích 2 lớp, ký HMAC-SHA256, chống SSRF và biến đổi JSON AST.
  + app/schemas/mail_events.py (Task 124): mô hình Registry hợp đồng sự kiện kèm sinh payload mẫu cho trình xem trước.
- Chuẩn ngành / Big Tech tham chiếu:
  + Salesforce CDC & ServiceNow Business Rules: móc phát sự kiện tự động ngay tại tầng ghi Audit/Transaction lõi để mọi chức năng hiện có và tương lai đều phát được sự kiện mà không phải sửa code từng chức năng.
  + Stripe & GitHub Webhooks: tách 2 không gian tên song song — Rich Domain Events (RECON_RUN_COMPLETED, REPORT_EXPORT_READY...) và Resource Action Wildcards (AUDIT.<ENTITY>.<ACTION>, AUDIT.<ENTITY>.*, AUDIT.*) để không bao giờ bắn đúp sự kiện.
  + AWS EventBridge Content-based Filtering: lọc nhẹ theo giá trị trường JSON (field_equals, ví dụ new_data.status=DONE) trước khi đẩy vào Outbox, không dùng eval/regex động.

Ponytail design checks (Lean / Scale / Security):
- Reuse / merge helpers & components sẵn có: tái sử dụng _mask_sensitive (app/core/audit.py), _sanitize_payload_value & _emit_on_conn (app/services/webhook_outbound.py), resolve_envelope_variable & transform_outbound_payload (app/engine/webhook_payload.py); không tạo bảng hay worker mới.
- Scale & tải thực tế: cache danh sách Subscription đang bật trong bộ nhớ theo db_url (TTL 2.0s + xóa cache tức thì khi thêm/sửa/xóa Subscription) -> khi không có Subscription khớp, write_audit_log tốn 0 câu SQL phụ (< 5 µs); bọc SAVEPOINT (conn.begin_nested()) để giữ nguyên tử Transactional Outbox trên DB thật.
- Security & RBAC: loại trừ cứng các bảng hạ tầng RECON_WEBHOOK_* + ContextVar chống tái nhập; lọc nhạy cảm 2 lớp (password, secret, token, _enc, api_key, private_key, authorization, cookie); kiểm quyền require_admin / @requires_menu("integrations") ở server-side; không dùng eval/regex từ người dùng.
```

---

## Bước 1 — Engine Danh mục Sự kiện Động, Khớp Wildcard, Lọc Nội dung & Xem trước Phổ quát
- **File tạo/sửa**:
  - Tạo mới `app/engine/webhook_events.py`:
    - Khai báo catalog **Domain Events** (`RECON_RUN_COMPLETED`, `RECON_MISMATCH_DETECTED`, `BATCH_RUN_COMPLETED`, `INGEST_COMPLETED`, `INGEST_FAILED`, `REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`) và **Audit Domain Groups** cho toàn bộ phân hệ hiện có (`USER`, `ROLE`, `TEMPLATE`, `BATCH_RUN`, `DATA_SOURCE`, `ISSUE`, `RECON_RPT_EXPORT`, `RECON_REPORT`, `RECON_REPORT_RUN`, `RECON_RPT_MODEL`, `RECON_DATASET`, `RECON_INTEGRATION_FLOW`, `RECON_MAIL_TEMPLATE`, `SSO_PROVIDER`, `SETTING`...) kèm nhãn tiếng Việt rõ ràng.
    - Hàm `validate_webhook_event_pattern(pattern)`: chấp nhận Domain Event chuẩn hoặc mẫu `AUDIT.*`, `AUDIT.<ENTITY>.*`, `AUDIT.<ENTITY>.<ACTION>` (chặn ký tự lạ/injection).
    - Hàm `matches_event_pattern(subscribed_patterns, emitted_event)`: hỗ trợ khớp chính xác, khớp wildcard và tự động đồng bộ bí danh tiền tố `RECON_` (ví dụ đăng ký `AUDIT.DATA_SOURCE.*` khớp cả `DATA_SOURCE` lẫn `RECON_DATA_SOURCE`).
    - Hàm `parse_field_equals_text` & `matches_payload_conditions(data, field_equals)`: kiểm tra điều kiện lọc theo đường dẫn dấu chấm (ví dụ `new_data.status=DONE`).
  - Sửa `app/engine/webhook_payload.py` & `app/schemas/webhook.py`:
    - Bỏ giới hạn `Literal` 5 mã cứng trên `WebhookSubscriptionCreateDTO` / `UpdateDTO`; mở rộng `WebhookEventFilter` tương thích ngược thêm `report_id`, `report_ids`, `actor`, `field_equals`.
    - Nâng cấp `_format_human_summary_line` và `build_sample_preview_envelope` để sinh mẫu JSON thực tế & thẻ `TEAMS_CARD` / `SLACK_CHAT` đẹp cho `REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED` và mọi sự kiện `AUDIT.<ENTITY>.<ACTION>`.
- **Test viết trước**: Tạo `tests/unit/test_webhook_universal_events.py` & mở rộng `tests/unit/test_webhook_outbound_schema.py`.
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_universal_events.py tests/unit/test_webhook_outbound_schema.py -q`
- **Rủi ro & kiểm soát**: Khác biệt tiền tố `RECON_` ở các bảng cũ (`DATA_SOURCE` vs `RECON_DATA_SOURCE`) → chuẩn hóa canonical entity khi so khớp wildcard.

---

## Bước 2 — Hook `write_audit_log` Nguyên tử (Transactional Outbox), Cache `O(1)` & Chống Đệ quy
- **File sửa**:
  - `app/core/audit.py`: bổ sung `AuditLogEvent` dataclass, `register_audit_listener(fn)`, cờ `ContextVar` chống tái nhập và gọi listener trong khối `with conn.begin_nested():` ngay sau lệnh `recon_audit_log.insert()`, truyền dữ liệu `masked_old` / `masked_new` đã che mật khẩu.
  - `app/services/webhook_outbound.py`:
    - Đăng ký listener `_on_audit_log_written`: bỏ qua `_EXCLUDED_WEBHOOK_AUDIT_ENTITIES` (`RECON_WEBHOOK_*`), đọc cache Subscription đang bật (TTL `2.0s` theo `db_url`, xóa tức thì khi thêm/sửa/xóa Subscription), đối chiếu `matches_event_pattern` + `_matches_subscription_filter` (gồm `template_id`, `dataset_id`, `report_id`, `actor`, `field_equals`) và ghi thẳng vào `RECON_WEBHOOK_OUTBOX` trên cùng `conn`.
    - Bổ sung service `list_available_webhook_events(ctx)`: hợp nhất danh mục chuẩn với `SELECT DISTINCT ENTITY, ACTION FROM RECON_AUDIT_LOG` để mọi chức năng mới phát sinh trong tương lai tự động hiện lên giao diện mà không cần khai báo code.
- **Test viết trước**: Mở rộng `tests/unit/test_webhook_outbound_service.py` (tự động bắt sự kiện từ `write_audit_log` của bất kỳ thực thể cũ/mới nào; rollback transaction chính kéo theo rollback Outbox; an toàn trên DB cục bộ thiếu bảng webhook; chống vòng lặp `AUDIT.*`; lọc `field_equals`; che bí mật 2 lớp).
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_webhook_outbound_service.py -q`
- **Rủi ro & kiểm soát**: Ảnh hưởng tới các unit test cũ chỉ tạo 1–2 bảng mà không tạo `RECON_WEBHOOK_SUBSCRIPTION` → giải quyết triệt để bằng `SAVEPOINT` (`conn.begin_nested()`).

---

## Bước 3 — Nối Đầy đủ Domain Events (`REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED`)
- **File sửa**:
  - `app/services/report_export.py`: phát `REPORT_EXPORT_READY` ngay khi chốt `STATUS = "DONE"` (gồm `export_id`, `run_id`, `report_id`, `report_code`, `report_name`, `format`, `row_count`, `part_count`, `file_size`, `created_by`, `download_path`) và phát `REPORT_EXPORT_FAILED` trong `_fail_export`.
  - `app/services/batch_run.py`: phát `BATCH_RUN_COMPLETED` tại điểm hoàn tất phiên chạy bộ đối soát kèm kỳ đối soát và thống kê mục thành công/lỗi.
- **Test viết trước**: Bổ sung kịch bản tích hợp trong `tests/unit/test_webhook_outbound_service.py` (chạy `execute_export` thực tế → sinh `REPORT_EXPORT_READY` trong Outbox → bắn HTTP POST định dạng `TEAMS_CARD` & `CUSTOM_JSON` thành công).
- **Lệnh kiểm tra**: `uv run pytest tests/unit/test_report_export.py tests/unit/test_webhook_outbound_service.py -q`

---

## Bước 4 — Giao diện `/integrations` (Chọn Sự kiện Động, Bộ lọc Điều kiện & Xem thử JSON) + E2E
- **File sửa**:
  - `app/ui/pages/integrations.py`:
    - Nạp danh mục sự kiện gom nhóm theo phân hệ từ `list_available_webhook_events` vào `ig-out-events` (`MultiSelect` hỗ trợ tìm nhanh tiếng Việt & mã sự kiện).
    - Thêm ô `Lọc theo báo cáo` và `Điều kiện lọc dữ liệu` (`placeholder="new_data.status=DONE"`, nhãn sạch 1 dòng chuẩn `UI-007`).
    - Cân chỉnh lại độ rộng `GridCol` hàng nút gạt & nút **Xem thử JSON** để hiển thị trọn vẹn chữ ở cả `1366×768` và `1440×900` (chuẩn `UI-008`), cho phép đổi sự kiện mẫu ngay trong hộp thoại **Xem trước nội dung JSON** kèm gợi ý biến `{{...}}` đúng theo loại sự kiện đang xem.
- **Test viết trước**: Mở rộng `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py` (kiểm chứng ở `1440×900` & `1366×768` Sáng/Tối: nút `Xem thử JSON` không bị cụt chữ, đăng ký sự kiện `AUDIT.*` tự động bắn bản tin thật tới HTTP receiver, card chi tiết cuộn dọc chuẩn `UI-010`).
- **Lệnh kiểm tra**:
  - `uv run poe lint`
  - `uv run poe typecheck`
  - `uv run poe security-check`
  - `uv run poe memory-check`
  - `uv run pytest tests/unit/test_page_integrations.py tests/e2e/test_integrations_e2e.py -q`

---

## Chi tiết tự suy ra · Câu hỏi mở · Thư viện cài thêm
- **Tự suy ra từ kiến trúc hiện có**: Giữ nguyên tên 5 mã sự kiện cũ để 100% các đăng ký Outbound Webhook đã tạo trước đây hoạt động không cần chỉnh sửa; dùng tiền tố `AUDIT.` cho tầng sự kiện tự động từ `write_audit_log` để tách bạch không bắn trùng khi một nghiệp vụ vừa có Domain Event vừa ghi Audit Log.
- **Câu hỏi mở**: Không có.
- **Package cài thêm**: Không cài thêm thư viện nào.
