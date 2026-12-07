# Checklist kiểm thử — 122-inbound-webhooks

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Nhận `POST /api/v1/webhooks/<code>` hợp lệ và xử lý qua `worker` | Trả `202 Accepted`, dữ liệu nạp vào `RECON_DS_<CODE>` đúng `WRITE_MODE` của luồng | ✅ |
| **TC-FN-02** | Gửi lặp cùng `Idempotency-Key` | Không nhân đôi dữ liệu trong `RECON_DS_<CODE>` | ✅ |
| **TC-FN-03** | Nút Replay sự kiện lỗi trên UI | Cho phép chạy lại bản ghi `FAILED` trong Inbox | ✅ |
| **TC-FN-04** | Tự tạo bảng Dataset cho luồng `WEBHOOK` qua nút **Khám phá & Tự tạo Dataset** và bóc gói tin với `records_json_path = "AUTO"` | Không yêu cầu chọn `API Connector`, tự sinh bảng Dataset đúng danh sách cột `target` và nhận diện mảng dữ liệu tự động | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Quản lý Endpoint, xoay khóa secret và xem lịch sử Inbox trên `/integrations` | Hiển thị rõ trạng thái, không tràn ở 1440×900 & 1366×768 | ✅ |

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
| **TC-SEC-02** | Xác thực HMAC-SHA256 (`compare_digest`) & chống replay timestamp | Chặn chữ ký giả mạo, timestamp quá hạn và payload vượt ngưỡng `MAX_PAYLOAD_BYTES` | ✅ |
| **TC-SEC-03** | Che header `Authorization`/secret trong `RECON_WEBHOOK_INBOX` | Không lưu token thô vào log hoặc cột header | ✅ |
