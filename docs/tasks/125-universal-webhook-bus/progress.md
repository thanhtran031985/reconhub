# Tiến độ — 125-universal-webhook-bus

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Engine Danh mục Sự kiện Động, Khớp Wildcard, Lọc Nội dung & Xem trước Phổ quát | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 2 | Hook `write_audit_log` Nguyên tử (Transactional Outbox), Cache `O(1)` & Chống Đệ quy | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 3 | Nối Đầy đủ Domain Events (`REPORT_EXPORT_READY`, `REPORT_EXPORT_FAILED`, `BATCH_RUN_COMPLETED`) | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 4 | Giao diện `/integrations` (Chọn Sự kiện Động, Bộ lọc Điều kiện & Xem thử JSON) + E2E | ✅ | 2026-12-08 | (chờ duyệt commit) |

## Nhật ký

### 2026-12-08 — Triển khai song song toàn bộ 4 bước & kiểm định đóng task
- **Bước 1 (Engine & Schema)**:
  - Tạo [webhook_events.py](file:///d:/reconhub/app/engine/webhook_events.py): danh mục 7 Domain Events + 5 nhóm Audit chuẩn, `validate_webhook_event_pattern`, `matches_event_pattern` (hỗ trợ wildcard & bí danh `RECON_`, tách biệt tuyệt đối `AUDIT.*` với Domain Events), `parse_field_equals_text` / `format_field_equals_text` / `matches_payload_conditions`, `build_grouped_event_catalog`, `get_event_variable_hints`, `build_audit_sample_envelope`, `is_excluded_audit_entity`.
  - Cập nhật [webhook_payload.py](file:///d:/reconhub/app/engine/webhook_payload.py) & [webhook.py](file:///d:/reconhub/app/schemas/webhook.py): bỏ `Literal` 5 mã cứng, mở rộng `WebhookEventFilter` thêm `report_id`, `report_ids`, `actor`, `field_equals`, nâng cấp `TEAMS_CARD` / `SLACK_CHAT` và `build_sample_preview_envelope` cho đủ 7 Domain Events + mọi `AUDIT.*`.
- **Bước 2 (Audit Core Hook & Outbound Event Bus Service)**:
  - Cập nhật [audit.py](file:///d:/reconhub/app/core/audit.py): export `SENSITIVE_AUDIT_TOKENS` (bổ sung `authorization`, `cookie`), thêm `AuditLogEvent`, `register_audit_listener(listener, *, prefilter=...)`, cờ chống tái nhập `ContextVar`, chạy `prefilter` thuần bộ nhớ trước `conn.begin_nested()` (`SAVEPOINT`) để 0 SQL phụ & 0 `SAVEPOINT` khi cache ấm không khớp.
  - Cập nhật [webhook_outbound.py](file:///d:/reconhub/app/services/webhook_outbound.py) & [app.py](file:///d:/reconhub/app/ui/app.py): đăng ký `_on_audit_log_written` + `_should_run_audit_webhook`, cache `O(1)` TTL 2s theo `db_url` (tách riêng SQLite `:memory:#id`), xóa cache tức thì khi CRUD, retry 1 lần khi gặp FK `IntegrityError` do stale cache đa tiến trình, cắt `EVENT_TYPE[:60]` cho cột Oracle `VARCHAR2(60)` nhưng giữ nguyên tên đầy đủ trong `PAYLOAD_JSON` và header `X-ReconHub-Event`, bổ sung `@requires_menu("integrations")` `list_available_webhook_events(ctx)` và `variable_hints` cho `preview_outbound_payload`.
- **Bước 3 (Domain Event Emitters & chống bắn trùng Worker)**:
  - Cập nhật [report_export.py](file:///d:/reconhub/app/services/report_export.py) phát `REPORT_EXPORT_READY` (11 trường đầy đủ gồm `download_path`) và `REPORT_EXPORT_FAILED` trong cùng transaction chốt trạng thái.
  - Cập nhật [batch_run.py](file:///d:/reconhub/app/services/batch_run.py) phát `BATCH_RUN_COMPLETED` với compare-and-swap nguyên tử `.where(STATUS == "RUNNING")` chống bắn lặp.
  - Xóa `_emit_export_ready_if_done` cũ trong [export_runner.py](file:///d:/reconhub/worker/export_runner.py) để tránh bắn trùng `REPORT_EXPORT_READY` 2 lần trên worker.
- **Bước 4 (Giao diện `/integrations` & Playwright E2E)**:
  - Cập nhật [integrations.py](file:///d:/reconhub/app/ui/pages/integrations.py): `MultiSelect` sự kiện gom nhóm động (`searchable`, `clearable`), bổ sung `Lọc theo báo cáo` (`ig-out-filter-report`) và `Điều kiện lọc dữ liệu` (`ig-out-filter-field-equals`) chuẩn `UI-007`, tách 2 hàng điều khiển chuẩn `UI-008` sửa dứt điểm cắt chữ nút `Xem thử JSON` ở `1366×768` & `1440×900`, thêm `ig-out-preview-event-select` đổi sự kiện mẫu + gợi ý biến động ngay trong Modal Xem trước JSON, bỏ quét `RECON_AUDIT_LOG` khi kích hoạt từ `ig-flow-search` / `ig-refresh-seq`, xóa hằng thừa `OUTBOUND_EVENT_OPTIONS`.
- **Kiểm tra & Rà soát `ponytail-review`**:
  - Vòng 1 `ponytail-review` phát hiện 4 Must fix, 3 Should fix, 1 Nice to have -> đã sửa dứt điểm toàn bộ 8/8.
  - Vòng 2 `ponytail-review`: **`Must fix: 0 · Should fix: 0 · Nice to have: 0 · Verdict: Ship.`**
  - `uv run poe lint`: **All checks passed!**
  - `uv run poe typecheck`: **Success: no issues found in 255 source files**
  - `uv run poe security-check`: **6/6 PASS (0 vi phạm)**
  - `uv run poe memory-check`: **Validation OK · Rebuild index OK**
  - `uv run poe schema-introspect --check`: **Schema manifest is up to date**
  - Bộ 17 file test liên quan (gồm toàn bộ unit tests webhook, audit, worker, report export, batch rerun, integrations UI, dark mode, security audit và Playwright E2E Chromium thật `tests/e2e/test_integrations_e2e.py`): **262 passed, 0 failed**.
- **Lưu ý Oracle VPN**: Chưa chạy `uv run poe test-oracle` do chưa bật VPN / biến `ORACLE_TEST_*`; người dùng có thể chạy bổ sung khi kết nối Oracle VPN.
