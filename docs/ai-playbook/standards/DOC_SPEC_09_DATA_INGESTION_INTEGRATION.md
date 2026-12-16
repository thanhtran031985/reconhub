# 09 — Phân hệ Nạp Dữ Liệu Đa Nguồn, Luồng Tích Hợp & Webhook (`DATA-HUB-01`)

- Mã: `DOC_SPEC_09_DATA_INGESTION_INTEGRATION`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v2`

**Ngày chốt thiết kế:** 2026-12-05

# 09 — Phân hệ Nạp Dữ Liệu Đa Nguồn, Luồng Tích Hợp & Webhook (`DATA-HUB-01`)

- **Ngày chốt thiết kế:** 2026-12-05
- **Phạm vi triển khai:** Task `120` → `123`
- **Tương thích DB:** `RECON_APP` trên **SQLite** (WAL) và **Oracle** (qua `app/db/dialect.py`)

---

## 1. Mục tiêu & Ngữ cảnh nghiệp vụ

Mở rộng **ReconHub** từ mô hình chỉ upload file Excel thủ công theo từng lần chạy thành nền tảng quản trị dữ liệu đầu vào tập trung trên `RECON_APP`, phục vụ đồng thời **2 mục đích**:

1. **Chạy Đối soát tự động hoặc bán tự động (`Run` / `Batch Run`)**: Cho phép nạp dữ liệu từ Excel/CSV, kéo định kỳ từ RESTful API hoặc nhận realtime qua Inbound Webhook vào bảng Dataset nội bộ trên `RECON_APP`, sau đó dùng trực tiếp làm nguồn dữ liệu đối soát (hoặc tự động kích hoạt `Run` / `Batch Run` ngay khi nạp xong).
2. **Kho dữ liệu phân tích cho Semantic Model & Report Studio (`/report-models`, `/report-studio`)**: Dữ liệu đã nạp vào `RECON_APP` có kiểu dữ liệu chuẩn và Index vật lý, cho phép đưa thẳng vào Semantic Model để dựng biểu đồ, bảng, Matrix, KPI và xuất Excel giống hệt bảng Oracle nguồn.
3. **Tích hợp hai chiều qua Webhook**: Hệ thống ngoài có thể đẩy dữ liệu/sự kiện vào ReconHub (`Inbound Webhook`), và ReconHub có thể phát thông báo kết quả đối soát / trạng thái nạp / file xuất sang hệ thống ngoài (`Outbound Webhook`).

### Phi mục tiêu (Non-goals) & Ràng buộc bất biến
- **Tuyệt đối không ghi/sửa/xóa trên các Data Source Oracle UAT/PROD nguồn**: Mọi dữ liệu thu thập chỉ ghi vào `RECON_APP` (bảng `RECON_DS_<CODE>`).
- **Không dùng Docker / Celery / Redis / Kafka**: Toàn bộ lập lịch Cron, xử lý bất đồng bộ, retry lũy tiến chạy ngay trên tiến trình `worker` sẵn có của ReconHub.
- **Không tự động xóa ngầm dữ liệu đã nạp ngoài ý muốn người dùng**: Mọi lần xóa/rollback đợt nạp (`INGEST_BATCH`) hoặc ghi đè theo cấu hình (`REPLACE_RANGE`, `TRUNCATE_LOAD`) đều do cấu hình chủ động và bắt buộc ghi `RECON_AUDIT_LOG` trong cùng transaction.
- **Cross-DB trên Report Studio**: Một Semantic Model sinh 1 câu SQL trên 1 Data Source. Khi `RECON_APP` chạy SQLite, các bảng `RECON_DS_*` `JOIN` trực tiếp với nhau trên Data Source nội bộ `RECON_APP_DATASET`; đối soát chéo giữa `RECON_DS_*` và bảng Oracle từ xa thực hiện qua engine Polars sẵn có của ReconHub.

---

## 2. Quyết định kiến trúc lưu trữ (Phương án A đã duyệt)

| Phương án | Mô tả | Đánh giá & Quyết định |
|---|---|---|
| **Phương án A (Đã chọn)** | Bảng quản trị cố định (`RECON_DATASET*`, `RECON_INTEGRATION_FLOW`, `RECON_INGEST_BATCH`, `RECON_WEBHOOK*`) + **Bảng dữ liệu vật lý định kiểu riêng `RECON_DS_<CODE>`** ngay trên `RECON_APP` | **Chọn**: Cột có kiểu thật (`VARCHAR`, `NUMERIC(28,6)`, `DATE`, `TIMESTAMP`), đánh được Index vật lý trên khóa nghiệp vụ & cột ngày, truy vấn `SUM/GROUP BY/JOIN` trên Report Studio đạt hiệu năng tối đa, rollback theo `__BATCH_ID` tức thì. |
| Phương án B (Loại bỏ) | Gom toàn bộ dữ liệu của mọi Dataset vào 1 bảng `RECON_DATASET_ROW` dạng `ROW_JSON` | Loại bỏ: Phải `json_extract` / `CAST` khi lên Report Studio, không đánh được Index riêng theo từng Dataset, chậm khi dữ liệu lớn. |

### Quy tắc đồng bộ với Data Model Explorer (`task 31`) & Bảo mật Catalog
1. **Tiền tố bảng dữ liệu động**: Bắt buộc dùng tiền tố `RECON_DS_` + `CODE` hợp lệ (`^[A-Z][A-Z0-9_]{1,20}$` → tên bảng tối đa 29 ký tự, đạt chuẩn giới hạn 30 ký tự của Oracle).
2. **Schema Drift (`app/services/schema_drift.py`)**: Bỏ qua các bảng có tiền tố `RECON_DS_` khi kiểm tra drift tĩnh giữa `app/db/metadata.py` và DB thật để CI `uv run poe schema-introspect --check` luôn đạt `drift = 0`.
3. **Data Source nội bộ `RECON_APP_DATASET`**:
   - Khai báo `PURPOSE = 'DATASET_INTERNAL'` (hoặc mã định danh hệ thống `RECON_APP_DATASET`, chỉ đọc).
   - Khi `app/engine/catalog.py` và `sql_guard.py` chạy trên Data Source này: **chỉ whitelist các bảng bắt đầu bằng `RECON_DS_`** đã đăng ký active trong `RECON_DATASET`; từ chối tuyệt đối mọi truy cập sang `RECON_USER`, `RECON_DATA_SOURCE`, `RECON_AUDIT_LOG` và các bảng hệ thống khác.

---

## 3. Chế độ ghi dữ liệu (`WRITE_MODE`) cấu hình theo từng Nguồn

Cùng một Dataset đích `RECON_DS_<CODE>` có thể nhận dữ liệu từ nhiều nguồn khác nhau, mỗi nguồn/luồng tích hợp được phép cấu hình **`WRITE_MODE` độc lập**:

1. **`APPEND` (Chèn nối tiếp)**:
   - Chèn toàn bộ bản ghi hợp lệ kèm `__BATCH_ID`, `__ROW_NO`, `__INGESTED_AT`. Không sửa/xóa dòng cũ.
2. **`UPSERT` (Cập nhật theo khóa nghiệp vụ, chưa có thì thêm mới)**:
   - Yêu cầu Dataset có khai báo `BUSINESS_KEYS` (1 hoặc nhiều cột).
   - Trong cùng lô nạp: khử trùng lặp theo chính sách cấu hình (`LAST_WINS` mặc định hoặc `REJECT_DUPLICATE`).
   - Ghi xuống `RECON_DS_<CODE>` theo khóa `BUSINESS_KEYS` (`ON CONFLICT DO UPDATE` trên SQLite / `MERGE INTO` hoặc cập nhật nguyên tử theo khóa trên Oracle qua `dialect.py`), cập nhật `__BATCH_ID` và `__UPDATED_AT`.
3. **`REPLACE_RANGE` (Xóa theo khoảng kỳ/ngày rồi nạp lại trong 1 transaction)**:
   - Yêu cầu Dataset có khai báo `PARTITION_COL` (cột ngày hoặc mã kỳ).
   - Xác định khoảng `[range_from, range_to]` từ tham số luồng chạy (hoặc min/max của lô dữ liệu khi cấu hình `RANGE_SOURCE = 'PAYLOAD_MIN_MAX'`), thực thi `DELETE FROM RECON_DS_<CODE> WHERE <PARTITION_COL> BETWEEN :p_from AND :p_to` rồi `INSERT` lô mới trong **cùng 1 DB transaction** (nếu bước nạp lỗi, toàn bộ `DELETE` tự rollback).
4. **`TRUNCATE_LOAD` (Làm mới toàn bộ bảng)**:
   - Thực thi `DELETE FROM RECON_DS_<CODE>` + `INSERT` toàn bộ lô mới trong **cùng 1 DB transaction** (dùng cho bảng danh mục / master data).

---

## 4. Thiết kế Schema Quản Trị trên `RECON_APP`

### 4.1. Nhóm Dataset & Lịch sử nạp (Task 120 — Migration `0026`)
- **`RECON_DATASET`**:
  - `ID` (PK), `CODE` (Unique, `A-Z0-9_`), `NAME`, `DESCRIPTION`, `TABLE_NAME` (`RECON_DS_<CODE>`),
  - `BUSINESS_KEYS_JSON` (danh sách mã cột khóa nghiệp vụ), `PARTITION_COL` (cột ngày/kỳ phục vụ `REPLACE_RANGE` & lọc đối soát), `ORG_COL` (cột đơn vị nếu có),
  - `DEFAULT_WRITE_MODE` (`APPEND | UPSERT | REPLACE_RANGE | TRUNCATE_LOAD`),
  - `ROW_COUNT_CACHED`, `LAST_INGESTED_AT`, `IS_ACTIVE` (`Y/N`), `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
- **`RECON_DATASET_COL`**:
  - `ID` (PK), `DATASET_ID` (FK), `COL_NAME` (`A-Z0-9_`), `LABEL`, `DATA_TYPE` (`STRING | NUMBER | DATE | DATETIME`),
  - `MAX_LENGTH` (cho `STRING`), `PRECISION` / `SCALE` (cho `NUMBER`, mặc định `28, 6`), `IS_REQUIRED` (`Y/N`), `IS_BUSINESS_KEY` (`Y/N`), `FORMAT_HINT`, `NORM_RULES_JSON`, `DISPLAY_ORDER`.
- **`RECON_INGEST_BATCH`**:
  - `ID` (PK), `DATASET_ID` (FK), `FLOW_ID` (FK nullable — null khi upload trực tiếp tại `/datasets`),
  - `SOURCE_TYPE` (`FILE_UPLOAD | REST_API | WEBHOOK`), `SOURCE_REF` (tên file / mã flow / event id), `STORAGE_PATH` (đường dẫn file gốc nếu có),
  - `WRITE_MODE` (`APPEND | UPSERT | REPLACE_RANGE | TRUNCATE_LOAD`), `RANGE_FROM`, `RANGE_TO`,
  - `STATUS` (`QUEUED | PROCESSING | DONE | FAILED | ROLLED_BACK`),
  - `TOTAL_ROWS`, `INSERTED_ROWS`, `UPDATED_ROWS`, `DELETED_ROWS`, `REJECTED_ROWS`,
  - `ERROR_CODE`, `ERROR_MESSAGE`, `ERROR_SAMPLE_JSON` (tối đa 50 lỗi dòng đầu),
  - `STARTED_AT`, `FINISHED_AT`, `ROLLED_BACK_AT`, `ROLLED_BACK_BY`, `CREATED_BY`, `CREATED_AT`.
- **Cột chuẩn tự sinh trên mọi bảng `RECON_DS_<CODE>`**:
  - `__ID` (PK tự tăng), `__BATCH_ID` (Integer/BigInt, Indexed), `__ROW_NO` (Integer), `__INGESTED_AT` (DateTime), `__UPDATED_AT` (DateTime nullable), tiếp theo là các cột nghiệp vụ `<COL_NAME>`.

### 4.2. Nhóm REST API Connector & Luồng tích hợp (Task 121 — Migration `0027`)
- **`RECON_API_CONNECTOR`**:
  - `ID` (PK), `CODE` (Unique), `NAME`, `BASE_URL`, `AUTH_TYPE` (`NONE | API_KEY | BEARER | BASIC | OAUTH2_CLIENT_CREDENTIALS`),
  - `AUTH_CONFIG_ENC` (Fernet-encrypted JSON chứa token/key/username/password/client_secret/token_url — không bao giờ trả ngược ra UI),
  - `DEFAULT_HEADERS_JSON`, `TIMEOUT_SEC` (mặc định 30, tối đa 120), `VERIFY_SSL` (`Y/N`), `ALLOW_PRIVATE_NET` (`N` mặc định, chỉ `ADMIN` mới bật được để chống SSRF), `IS_ACTIVE`, audit + `ROW_VERSION`.
- **`RECON_INTEGRATION_FLOW`**:
  - `ID` (PK), `CODE` (Unique), `NAME`, `DESCRIPTION`,
  - `SOURCE_TYPE` (`REST_API | FILE_DROP | WEBHOOK`), `API_CONNECTOR_ID` (FK nullable),
  - `SOURCE_CONFIG_JSON` (endpoint path, HTTP method, query/body template `{{from_date}}`, `records_json_path` như `$.data.items`, cấu hình phân trang `NONE | PAGE | OFFSET | CURSOR`, `max_pages`, `max_rows`),
  - `TARGET_DATASET_ID` (FK → `RECON_DATASET.ID`),
  - **`WRITE_MODE`** (`APPEND | UPSERT | REPLACE_RANGE | TRUNCATE_LOAD` — **cấu hình riêng cho nguồn này**), `DEDUP_POLICY` (`LAST_WINS | REJECT_DUPLICATE`), `RANGE_MODE` (`PAYLOAD_MIN_MAX | FLOW_WINDOW`),
  - `FIELD_MAPPING_JSON` (ánh xạ đường dẫn JSON / tiêu đề cột nguồn → `COL_NAME` của Dataset + quy tắc chuẩn hóa),
  - `SCHEDULE_ENABLED` (`Y/N`), `CRON_EXPR` (biểu thức 5 trường chuẩn, giờ Việt Nam), `NEXT_RUN_AT`, `LAST_RUN_AT`, `LOCKED_BY`, `LOCKED_AT`,
  - `POST_ACTION_TYPE` (`NONE | TRIGGER_TEMPLATE_RUN | TRIGGER_BATCH_RUN`), `POST_ACTION_CONFIG_JSON` (`template_id` / `batch_id`, cách suy ra `p_from`, `p_to`),
  - `IS_ACTIVE`, audit + `ROW_VERSION`.

### 4.3. Nhóm Inbound Webhook (Task 122 — Migration `0028`)
- **`RECON_WEBHOOK_ENDPOINT`**:
  - `ID` (PK), `CODE` (Unique — tạo URL `POST /api/v1/webhooks/<CODE>`), `NAME`, `FLOW_ID` (FK → `RECON_INTEGRATION_FLOW.ID`),
  - `AUTH_MODE` (`HMAC_SHA256 | BEARER_TOKEN`), `SECRET_ENC` (mã hóa Fernet), `SIGNATURE_HEADER` (mặc định `X-Webhook-Signature`), `TIMESTAMP_HEADER` (`X-Webhook-Timestamp`, lệch tối đa 300s),
  - `MAX_PAYLOAD_BYTES` (mặc định 5 MB), `IS_ACTIVE`, audit + `ROW_VERSION`.
- **`RECON_WEBHOOK_INBOX`**:
  - `ID` (PK), `ENDPOINT_ID` (FK), `EVENT_UID` (Unique theo `(ENDPOINT_ID, IDEMPOTENCY_KEY)` khi có `Idempotency-Key`),
  - `HEADERS_REDACTED_JSON`, `PAYLOAD_TEXT` (hoặc lưu file khi lớn), `SOURCE_IP`,
  - `STATUS` (`PENDING | PROCESSING | PROCESSED | FAILED | DUPLICATE`), `BATCH_ID` (FK nullable → `RECON_INGEST_BATCH.ID`),
  - `ERROR_MESSAGE`, `RECEIVED_AT`, `PROCESSED_AT`, `RETRY_COUNT`.

### 4.4. Nhóm Outbound Webhook (Task 123 — Migration `0029`)
- **`RECON_WEBHOOK_SUBSCRIPTION`**:
  - `ID` (PK), `CODE` (Unique), `NAME`, `TARGET_URL`, `SECRET_ENC` (ký `X-ReconHub-Signature` HMAC-SHA256),
  - `EVENTS_JSON` (`["RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED", "INGEST_COMPLETED", "INGEST_FAILED", "REPORT_EXPORT_READY"]`),
  - `FILTER_JSON` (lọc theo `template_id`, `dataset_id` tùy chọn), `TIMEOUT_SEC` (mặc định 10s), `MAX_RETRIES` (mặc định 5), `IS_ACTIVE`, audit + `ROW_VERSION`.
- **`RECON_WEBHOOK_OUTBOX`**:
  - `ID` (PK), `SUBSCRIPTION_ID` (FK), `EVENT_TYPE`, `EVENT_KEY`, `PAYLOAD_JSON`,
  - `STATUS` (`PENDING | SENDING | DELIVERED | DEAD_LETTER`), `ATTEMPT_COUNT`, `NEXT_RETRY_AT`,
  - `LAST_HTTP_STATUS`, `LAST_RESPONSE_SNIPPET`, `LAST_ERROR`, `CREATED_AT`, `DELIVERED_AT`.

---

## 5. Bảo mật & Chịu tải

1. **Quản trị bí mật**: Mọi API Token, Client Secret, Webhook Secret mã hóa qua `app/core/crypto.py` (Fernet); UI chỉ hiển thị trạng thái `"Đã cấu hình (••••)"`; tuyệt đối không ghi ra `dcc.Store`, log hoặc `RECON_AUDIT_LOG`.
2. **Chống SSRF cho REST API & Outbound Webhook**: Kiểm tra phân giải DNS + IP trước khi gửi request; mặc định chặn `127.0.0.0/8`, `169.254.0.0/16`, `::1`, `localhost` (trừ khi `ADMIN` bật rõ cờ `ALLOW_PRIVATE_NET = 'Y'` cho hệ thống nội bộ LAN/VPN).
3. **Chống SQL Injection cho `RECON_DS_<CODE>`**: Tên bảng `RECON_DS_<CODE>` và `COL_NAME` bắt buộc khớp regex định danh nghiêm ngặt `^[A-Z][A-Z0-9_]{0,29}$` và qua `quote_identifier`; mọi giá trị dữ liệu dùng bind parameters theo lô (`executemany` chunk 1.000 dòng).
4. **Phân quyền RBAC server-side**:
   - Menu `/datasets` (`datasets`): `ADMIN`, `TEMPLATE_OWNER` tạo/sửa cấu trúc Dataset; `OPERATOR` được upload/nạp dữ liệu theo cấu hình sẵn.
   - Menu `/integrations` (`integrations`): `ADMIN`, `TEMPLATE_OWNER` cấu hình Flow / API / Webhook; chỉ `ADMIN` cấu hình `ALLOW_PRIVATE_NET` và Outbound Webhook ra ngoài.

---

## 6. Lộ trình 4 Task triển khai

| Task | Slug | Nội dung chính | Phụ thuộc |
|---|---|---|---|
| **120** | `120-dataset-core-upload` | Schema `RECON_DATASET*`, bảng động `RECON_DS_<CODE>`, 4 chế độ ghi (`APPEND`, `UPSERT`, `REPLACE_RANGE`, `TRUNCATE_LOAD`), UI `/datasets` upload Excel/CSV + nối thẳng Report Studio & Chạy đối soát | 04, 07, 19, 31, 106, 109 |
| **121** | `121-api-integration-flows` | `RECON_API_CONNECTOR`, `RECON_INTEGRATION_FLOW` (cấu hình `WRITE_MODE` theo từng nguồn, JSONPath, phân trang, Cron scheduler trong `worker`, auto-trigger `Run`/`Batch`), UI `/integrations` | 120 |
| **122** | `122-inbound-webhooks` | Endpoint `POST /api/v1/webhooks/<code>`, xác thực HMAC-SHA256 + timestamp + `Idempotency-Key`, hàng đợi `RECON_WEBHOOK_INBOX` xử lý qua `worker` vào Flow, tab Webhook trên `/integrations` | 121 |
| **123** | `123-outbound-webhooks` | `RECON_WEBHOOK_SUBSCRIPTION` + `RECON_WEBHOOK_OUTBOX`, ký HMAC, retry lũy tiến trong `worker`, phát sự kiện từ `Run` / `Ingest` / `Export` và màn giám sát gửi lại | 121 |
