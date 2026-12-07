# Checklist kiểm thử — 121-api-integration-flows

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Kết nối REST API (Bearer / API Key / Basic / OAuth2) & phân trang | Kéo đủ các trang trong giới hạn `max_pages`/`max_rows`, bóc tách đúng JSONPath | ✅ |
| **TC-FN-02** | Hai nguồn khác nhau ghi vào cùng 1 Dataset với 2 `WRITE_MODE` khác nhau | Luồng 1 ghi `UPSERT`, Luồng 2 ghi `REPLACE_RANGE` hoạt động chính xác độc lập | ✅ |
| **TC-FN-03** | Lập lịch Cron trong `worker` & tự kích hoạt `Run`/`Batch Run` | Chạy đúng thời điểm `NEXT_RUN_AT`, khóa chống chạy đúp, tự tạo Run sau khi nạp xong | ✅ |
| **TC-FN-04** | Tải song song đa luồng (`concurrency`), HTTP retry (`max_retries`), Token Cache TTL & reactive `401` refresh | Tái sử dụng token còn hạn, tự xin lại khi gặp `401`, ghi đủ `ATTEMPT_COUNT` và chi tiết lỗi vào `RECON_FLOW_REQUEST_LOG` | ✅ |
| **TC-FN-05** | Payload Pass-through (`API-001`): cấu hình `"page_size": 200` trực tiếp trong JSON payload | Gửi nguyên bản `"page_size": 200` ở mọi trang (không bị ghi đè), Dry-run trả đủ số dòng trang 1 từ backend | ✅ |
| **TC-FN-06** | Theo dõi tiến trình đang chạy / treo (`ORPHANED`) và bấm **Dừng (Kill)** job | Chặn `OPERATOR`/`VIEWER`, dừng thread nền không ghi dữ liệu dở vào Dataset, giải phóng `LOCKED_BY`, ghi `RECON_AUDIT_LOG` `KILL_JOB` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Tạo API Connector & Luồng tích hợp, bấm Dry-run 20 dòng trên `/integrations` | Hiển thị bảng xem trước dữ liệu ánh xạ trước khi lưu/bật lịch | ✅ |
| **TC-UI-02** | Responsive Desktop 1440×900 & 1366×768 (Light + Dark) | Không tràn ngang/dọc, đủ 4 trạng thái bảng, 0 lỗi console | ✅ |
| **TC-UI-03** | Lưới Tabulator đồng bộ trên các sub-tab & click dòng Lịch sử thực thi | Không còn cột nút `Xem chi tiết` hay khối `Chi tiết lô #...` trùng lặp; click dòng nạp ngay danh sách request con | ✅ |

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
| **TC-SEC-02** | Chống SSRF & bảo vệ `ALLOW_PRIVATE_NET` | Chặn `127.0.0.1` / `169.254.169.254` mặc định; chỉ `ADMIN` mới bật được cờ mạng nội bộ | ✅ |
| **TC-SEC-03** | Bảo vệ API Secret | Mã hóa Fernet, không trả secret thô ra UI/`dcc.Store`/log/audit | ✅ |
