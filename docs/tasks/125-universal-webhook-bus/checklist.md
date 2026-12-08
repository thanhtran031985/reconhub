# Checklist kiểm thử — 125-universal-webhook-bus

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `125-universal-webhook-bus`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Khớp sự kiện Audit chính xác & Wildcard (`AUDIT.USER.CREATE_USER`, `AUDIT.USER.*`, `AUDIT.*`, bí danh `RECON_`) | Khớp đúng Subscription đăng ký, không bắn nhầm sang Subscription khác phân hệ | ⬜ |
| **TC-FN-02** | Tự động bắn Outbound Webhook từ `write_audit_log` cho chức năng bất kỳ (VD tạo User, sửa Issue, tạo thực thể mới `RECON_CUSTOM_ENTITY`) mà không sửa service đó | Bản tin `AUDIT.<ENTITY>.<ACTION>` tự động xuất hiện trong `RECON_WEBHOOK_OUTBOX` với đầy đủ `entity`, `entity_id`, `action`, `actor`, `old_data`, `new_data` | ⬜ |
| **TC-FN-03** | Tính nguyên tử Transactional Outbox khi nghiệp vụ lỗi giữa chừng | Khi DB transaction của service bị rollback, bản tin Outbox sinh từ `write_audit_log` cũng tự động rollback (`0` bản tin rác) | ⬜ |
| **TC-FN-04** | Tương thích DB test cục bộ (chỉ tạo `RECON_AUDIT_LOG`, không tạo bảng `RECON_WEBHOOK_SUBSCRIPTION`) | Nhờ `SAVEPOINT` (`conn.begin_nested()`), `write_audit_log` vẫn thành công 100%, không làm hỏng giao dịch hiện tại | ⬜ |
| **TC-FN-05** | Chống lặp đệ quy vô hạn trên các bảng `RECON_WEBHOOK_*` | Khi đăng ký `AUDIT.*`, các thao tác tạo/sửa/ping Subscription hay retry Outbox/Inbox tuyệt đối không tự sinh thêm bản tin Outbox mới | ⬜ |
| **TC-FN-06** | Bộ lọc điều kiện nội dung (`field_equals`, `report_id`, `template_id`, `dataset_id`, `actor`) | Đăng ký `AUDIT.RECON_RPT_EXPORT.EXECUTE_EXPORT` kèm `new_data.status=DONE` chỉ bắn khi `status == "DONE"`, bỏ qua khi `status == "FAILED"` | ⬜ |
| **TC-FN-07** | Phát Domain Event `REPORT_EXPORT_READY` & `REPORT_EXPORT_FAILED` khi chạy `execute_export` | Khi xuất file báo cáo xong (`XLSX`/`CSV`/`ZIP`), Outbox nhận đúng `REPORT_EXPORT_READY` kèm `export_id`, `report_id`, `report_code`, `report_name`, `row_count`, `format`, `download_path`; không bị bắn đúp nếu chỉ chọn `REPORT_EXPORT_READY` | ⬜ |
| **TC-FN-08** | Phát Domain Event `BATCH_RUN_COMPLETED` khi hoàn tất chạy bộ đối soát | Phiên chạy bộ kết thúc phát đúng `BATCH_RUN_COMPLETED` kèm thông tin kỳ đối soát và tổng hợp mục thành công/lỗi | ⬜ |
| **TC-FN-09** | Tự động phát hiện sự kiện mới từ `RECON_AUDIT_LOG` vào `list_available_webhook_events` | Một cặp `(ENTITY, ACTION)` mới vừa được ghi vào `RECON_AUDIT_LOG` tự động xuất hiện trong danh sách sự kiện có thể chọn mà không cần khai báo cứng | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Dropdown `Sự kiện đăng ký nhận` gom nhóm theo phân hệ trên `/integrations` | Hiển thị rõ nhóm *Sự kiện nghiệp vụ chuẩn* và các nhóm *Tự động theo phân hệ (Audit)*, tìm kiếm nhanh theo tên tiếng Việt và mã sự kiện | ⬜ |
| **TC-UI-02** | Nút `Xem thử JSON` không bị cắt chữ ở cả `1440×900` và `1366×768` | Nhãn nút `Xem thử JSON` hiển thị trọn vẹn (không bị cắt thành `Xem thử JSO`), các `Switch` cùng hàng căn thẳng tâm theo `.rh-inline-switch-cell` (`UI-008`) | ⬜ |
| **TC-UI-03** | Hộp thoại `Xem trước nội dung JSON Outbound Webhook` cho mọi sự kiện (`REPORT_EXPORT_READY`, `AUDIT.*`, ...) | Hiển thị đúng mẫu dữ liệu tương ứng với sự kiện đang chọn trên cả 5 chế độ (`STANDARD`, `DATA_ONLY`, `SLACK_CHAT`, `TEAMS_CARD`, `CUSTOM_JSON`) và danh sách biến `{{...}}` gợi ý khớp ngữ cảnh | ⬜ |
| **TC-UI-04** | Quy chuẩn nhãn sạch `UI-007` trên các ô lọc mới (`Lọc theo báo cáo`, `Điều kiện lọc dữ liệu`) | `label` ngắn gọn 1 dòng, không chứa `VD:`, tên biến kỹ thuật hay mã hằng số trong ngoặc; toàn bộ ví dụ đặt trong `placeholder` | ⬜ |
| **TC-UI-05** | Cuộn dọc độc lập trong panel chi tiết Outbound Webhook (`UI-010`) ở `1366×768` Sáng & Tối | Khi mở đầy đủ `CUSTOM_JSON` + danh sách nhiều sự kiện + bảng Outbox, khung trang không tràn ngoài viewport và card chi tiết cuộn dọc mượt (`scrollTop > 0`) | ⬜ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ⬜ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ⬜ |
| **TC-REG-03** | `uv run poe memory-check` & `uv run poe schema-introspect --check` | Kho bài học và manifest schema hợp lệ 100% | ⬜ |
| **TC-REG-04** | `uv run poe test` & `uv run pytest tests/e2e/test_integrations_e2e.py -q` | Toàn bộ unit/integration test và Playwright E2E xanh | ⬜ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ⬜ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Mọi hàm tạo/sửa/xóa/xem danh mục cấu hình Outbound kiểm quyền server-side (`require_admin` / `@requires_menu("integrations")`) | ⬜ |
| **TC-SEC-03** | Chống lộ bí mật qua Audit Event Bus | Các trường `password`, `secret`, `token`, `_enc`, `api_key`, `private_key`, `authorization`, `cookie` trong `old_data`/`new_data` bị che/lược bỏ 2 lớp trước khi vào `RECON_WEBHOOK_OUTBOX` | ⬜ |
| **TC-SEC-04** | An toàn bộ lọc & biến đổi JSON | Không dùng `eval` hay regex tự do từ người dùng; chặn JSON Injection & SSTI khi dữ liệu sự kiện chứa dấu ngoặc kép, xuống dòng hoặc biểu thức `{{...}}` lồng nhau | ⬜ |
