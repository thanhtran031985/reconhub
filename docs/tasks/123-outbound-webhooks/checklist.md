# Checklist kiểm thử — 123-outbound-webhooks

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Phát sự kiện `RECON_RUN_COMPLETED` & `INGEST_COMPLETED` ra Outbox | Worker gửi POST kèm header `X-ReconHub-Signature` hợp lệ, trạng thái chuyển `DELIVERED` | ✅ |
| **TC-FN-02** | Retry lũy tiến khi đích trả HTTP 500/timeout | Tăng `ATTEMPT_COUNT`, lùi `NEXT_RETRY_AT`, quá `MAX_RETRIES` chuyển `DEAD_LETTER` | ✅ |
| **TC-FN-03** | Ping Test & Gửi lại thủ công trên UI | Gửi lại thành công bản ghi `DEAD_LETTER` | ✅ |
| **TC-FN-04** | Xác thực đích 2 lớp (`API_KEY`, `BEARER`, `BASIC`, `CONNECTOR` `SESSION_TOKEN`/`OAUTH2` + Custom Headers) kèm chữ ký HMAC | Đích nhận đủ cả header xác thực của hệ thống ngoài lẫn chữ ký `X-ReconHub-Signature`; tự refresh token 1 lần khi gặp `401` | ✅ |
| **TC-FN-05** | Phân loại lỗi `4xx` tĩnh (`401`/`403`/`404`) so với lỗi tạm thời (`429`/`5xx`/timeout) | Lỗi `403` sai API Key chuyển ngay vào `DEAD_LETTER` sau lần đầu, không spam retry | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Tab Outbound Webhooks trên `/integrations` | Hiển thị đủ trạng thái gửi, HTTP status, không tràn ở 1440×900 & 1366×768 | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ test suite xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Đạt 100% | ✅ |
| **TC-SEC-02** | Phân quyền `ADMIN` & chống SSRF cho URL nhận | Chặn non-admin tạo subscription; chặn URL trỏ loopback/metadata nội bộ | ✅ |
| **TC-SEC-03** | Bảo vệ secret ký Webhook & khóa xác thực đích (`DEST_AUTH_CONFIG_ENC`, `CUSTOM_HEADERS_ENC`) | Mã hóa Fernet toàn bộ, chặn ghi đè header chữ ký hệ thống dành riêng, không lộ trong payload/UI/`dcc.Store`/log/`RECON_AUDIT_LOG` | ✅ |
