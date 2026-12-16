# 121-api-integration-flows — RESTful API Connector, Quản lý Luồng Tích Hợp (WRITE_MODE theo nguồn) & Lập lịch Worker

- Mã: `TASK_121_API_INTEGRATION_FLOWS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-05 - Giai đoạn: GĐ3 - Phụ thuộc: 120 - Nhánh git: feat/121-api-integration-flows 1. Xây dựng bộ kết nối **RESTful API Connector** (`RECON_API_CONNECTOR`) hỗ trợ đầy đủ các phương thức xác thực (`NONE`, `API_KEY`, `BEARER`, `BASIC`, `OAUTH2_CLIENT_CREDENTIALS` mã hóa Fernet), phân trang tự động (`PAGE`, `OFFSET`, `CURSOR`), JSONPath trích xuất mảng dữ liệu và kiểm soát chống SSRF.

# 121-api-integration-flows — RESTful API Connector, Quản lý Luồng Tích Hợp (WRITE_MODE theo nguồn) & Lập lịch Worker

- Ngày tạo: 2026-12-05
- Giai đoạn: GĐ3
- Phụ thuộc: 120
- Nhánh git: feat/121-api-integration-flows

## Mục tiêu
1. Xây dựng bộ kết nối **RESTful API Connector** (`RECON_API_CONNECTOR`) hỗ trợ đầy đủ các phương thức xác thực (`NONE`, `API_KEY`, `BEARER`, `BASIC`, `OAUTH2_CLIENT_CREDENTIALS` mã hóa Fernet), phân trang tự động (`PAGE`, `OFFSET`, `CURSOR`), JSONPath trích xuất mảng dữ liệu và kiểm soát chống SSRF.
2. Xây dựng **Luồng tích hợp (`RECON_INTEGRATION_FLOW`)** cho phép cấu hình rõ **từng nguồn sẽ ghi vào Dataset đích ở chế độ ghi nào (`APPEND | UPSERT | REPLACE_RANGE | TRUNCATE_LOAD`)**, ánh xạ trường nguồn → cột Dataset, lập lịch chạy Cron ngay trong `worker` và tùy chọn tự động kích hoạt `Template Run` / `Batch Run` ngay khi nạp xong.
3. Xây dựng giao diện quản trị **`/integrations`** chuẩn Fluent Compact Master–Detail để thiết kế API Connector & Luồng tích hợp, chạy thử Dry-run 20 dòng, bật/tắt lịch và theo dõi lịch sử thực thi kèm nút Chạy lại (Replay).

## Phạm vi
- Database & Migration: `app/db/metadata.py`, `migrations/versions/0027_integration_flows.py`, `schema_inspector.py`, `metadata_migration.py`, regenerate `schema-manifest.json` & `schema-history.json`.
- Engine: `app/engine/json_extract.py` (JSONPath an toàn → Polars DataFrame), `app/engine/cron.py` (tính `NEXT_RUN_AT` giờ Việt Nam bằng Python thuần), `app/engine/ssrf_guard.py` (kiểm tra DNS/IP chống SSRF).
- Schemas, Services & Worker: `app/schemas/integration.py`, `app/services/api_connector.py`, `app/services/integration_flow.py`, tích hợp bộ lập lịch & thực thi flow trong `worker/runner.py`.
- UI & Menu: `app/ui/menus.py` (menu `integrations` → `/integrations`), `app/ui/pages/integrations.py`.
- Tests: unit tests cho SSRF guard, JSONPath, phân trang, Cron, 4 chế độ ghi theo nguồn, auto-trigger Run + UI & Playwright E2E cho `/integrations`.

## Ngoài phạm vi
- Chưa bao gồm endpoint nhận Inbound Webhook từ ngoài đẩy vào (triển khai ở task `122-inbound-webhooks`).
- Chưa bao gồm Outbound Webhook bắn sự kiện ra hệ thống ngoài (triển khai ở task `123-outbound-webhooks`).

## Thiết kế
- `designs/reference/preview-fluent.html` (khung Master–Detail Fluent Compact)

## Spec liên quan
- `docs/specs/09_data_ingestion_integration.md` (Mục 3, 4.2, 5)

## Quyết định kiến trúc
1. **Chế độ ghi cấu hình độc lập trên từng Luồng (`RECON_INTEGRATION_FLOW.WRITE_MODE`):** Cùng một Dataset đích có thể nhận luồng API trong ngày ghi `UPSERT` và luồng chốt cuối ngày ghi `REPLACE_RANGE`.
2. **Không thêm thư viện ngoài:** Dùng `urllib.request` chuẩn với timeout chặt, JSONPath và bộ tính lịch Cron 5 trường bằng Python thuần đã kiểm thử đơn vị đầy đủ.
3. **Chống SSRF mặc định:** Chặn loopback/link-local/private IP trừ khi `ADMIN` bật cờ `ALLOW_PRIVATE_NET = 'Y'` cho API nội bộ qua VPN/LAN.

## Các bước
### Bước 1 — Schema `RECON_API_CONNECTOR` & `RECON_INTEGRATION_FLOW`, Migration `0027` & Menu `integrations`
- Làm: Thêm 2 bảng vào `app/db/metadata.py`, tạo `migrations/versions/0027_integration_flows.py`, cập nhật `schema_inspector.py`, `metadata_migration.py`, `menus.py` và chạy `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_integration_schema.py` kiểm tra migration, schema drift = 0 và phân quyền menu.
- Kiểm tra: `uv run pytest tests/unit/test_integration_schema.py tests/unit/test_schema_drift.py -q`, `uv run poe schema-introspect --check` → xanh.

### Bước 2 — Engine SSRF Guard, JSONPath Extractor, Pagination & Cron Parser
- Làm: Xây dựng `app/engine/ssrf_guard.py`, `app/engine/json_extract.py` và `app/engine/cron.py`.
- Test viết trước: `tests/unit/test_integration_engine.py` kiểm tra chặn IP nội bộ/metadata, bóc tách JSON lồng nhau, giới hạn `max_pages`/`max_rows` và tính `NEXT_RUN_AT` qua ranh giới ngày/tháng.
- Kiểm tra: `uv run pytest tests/unit/test_integration_engine.py -q` → xanh.

### Bước 3 — Service API Connector, Flow Execution (WRITE_MODE theo nguồn + Trigger Run) & Worker Scheduler
- Làm: Xây dựng `app/schemas/integration.py`, `app/services/api_connector.py` (mã hóa Fernet secret, test kết nối), `app/services/integration_flow.py` (Dry-run 20 dòng, thực thi luồng ghi vào `RECON_DS_<CODE>` theo `flow.write_mode`, tự kích hoạt `Template Run`/`Batch Run`, ghi `RECON_AUDIT_LOG`) và vòng lặp claim lịch Cron chống chạy trùng trong `worker/runner.py`.
- Test viết trước: `tests/unit/test_integration_service.py` kiểm tra 2 luồng khác nhau ghi vào cùng 1 Dataset ở 2 `WRITE_MODE` khác nhau (`UPSERT` và `REPLACE_RANGE`), không lộ secret API và kích hoạt Run tự động.
- Kiểm tra: `uv run pytest tests/unit/test_integration_service.py -q` → xanh.

### Bước 4 — Giao diện `/integrations` (API Connectors, Luồng tích hợp, Dry-run & Lịch sử chạy)
- Làm: Xây dựng `app/ui/pages/integrations.py` chuẩn Fluent Compact (Tab Luồng tích hợp, Tab Kết nối REST API, Tab Nhật ký thực thi; form cấu hình nguồn, mapping cột, chọn `WRITE_MODE` theo nguồn, lịch Cron và hành động sau nạp).
- Test viết trước: `tests/unit/test_page_integrations.py` và `tests/e2e/test_integrations_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test-engine`, `uv run pytest tests/e2e/test_integrations_e2e.py -q` → toàn bộ xanh.

## Chấp nhận khi
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe test` xanh
- [ ] Cấu hình được nhiều nguồn ghi vào cùng 1 Dataset với `WRITE_MODE` riêng trên từng nguồn; secret API được mã hóa Fernet và che hoàn toàn trên UI/log
- [ ] Worker tự động chạy luồng đến hạn Cron, chống chạy trùng và tự kích hoạt đối soát khi cấu hình

### Data Model Impact
- [x] Migration cập nhật (`0027_integration_flows.py`).
- [x] DB model cập nhật (`RECON_API_CONNECTOR`, `RECON_INTEGRATION_FLOW`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Page `/data-model` hiển thị thay đổi.
- [ ] Regression tests pass.

## Câu hỏi mở
- Không có.
