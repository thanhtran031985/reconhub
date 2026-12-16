# Checklist kiểm thử — 1014-fastapi-async-message-relay

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | A gửi `POST /api/v1/relay/{route_code}` hợp lệ (kèm `Idempotency-Key` & HMAC/Bearer) | Trả ngay `202 Accepted` (`< 200ms`) kèm `correlation_id` và `status_url`; tạo bản ghi `ACCEPTED` + hop `A_IN` | ⬜ |
| **TC-FN-02** | A gửi trùng `Idempotency-Key` trên cùng tuyến | Không tạo message mới; trả lại đúng `correlation_id` hiện hữu | ⬜ |
| **TC-FN-03** | Relay Worker gửi sang B kèm `callback_url` + `callback_token` (theo cấu hình Header hoặc Body) và nhận ACK `200/202` | Lưu `B_ACK_REF`, chuyển `B_STATUS=WAITING_B_RESULT`, ghi hop `SEND_TO_B` & `B_ACK`, đặt hạn `B_DEADLINE_AT` | ⬜ |
| **TC-FN-04** | B gọi lại `POST /api/v1/relay/callbacks/{correlation_id}` kèm đúng `callback_token`/HMAC | Chuyển `B_STATUS=CALLBACK_RECEIVED`, lưu payload kết quả, vô hiệu hóa token 1 lần dùng, ghi hop `B_CALLBACK` | ⬜ |
| **TC-FN-05** | Push kết quả về A thành công & A gọi Pull `GET /api/v1/relay/messages/{correlation_id}` | `A_PUSH_STATUS=DELIVERED`, `OVERALL_STATUS=COMPLETED`; API Pull trả đủ trạng thái, danh sách bước workflow & `result_payload`, tăng `A_PULL_COUNT` | ⬜ |
| **TC-FN-06** | Push về A bị lỗi (500/timeout) nhưng B đã trả kết quả | Retry theo Exponential Backoff rồi chuyển `A_PUSH_STATUS=DLQ`; **A gọi Pull vẫn nhận được kết quả B bình thường**; bấm Replay về A chỉ đẩy lại A không gọi lại B | ⬜ |
| **TC-FN-07** | B từ chối ACK (HTTP 500) hoặc quá hạn `B_DEADLINE_AT` không gọi callback | Chuyển `SEND_B_FAILED` (retry/DLQ) hoặc `TIMEOUT_WAITING_B`; khi B gọi callback muộn sau timeout → ghi nhận hop `LATE_CALLBACK` đúng chính sách tuyến | ⬜ |
| **TC-FN-08** | Heartbeat đối tác A/B & Circuit Breaker | Ping định kỳ ghi `RECON_RELAY_HEALTH_LOG` (`UP/DEGRADED/DOWN`, latency ms); khi B lỗi liên tiếp N lần → mở Circuit Breaker, tạm hoãn đẩy mới + gửi cảnh báo; khi B sống lại → tự phục hồi | ⬜ |
| **TC-FN-09** | Mock System B (chế độ test nội bộ) đủ 5 kịch bản | `SUCCESS`, `SLOW_SUCCESS`, `REJECT_ACK_500`, `TIMEOUT_NO_CALLBACK`, `CALLBACK_BUSINESS_ERROR` + toggle Health `UP/DOWN` hoạt động chính xác end-to-end | ⬜ |
| **TC-FN-10** | Tương thích SQLite (WAL + `busy_timeout`) & Oracle + Data Model Explorer | Migration batch mode xanh, claim job không trùng giữa 2 worker, `schema-introspect` drift = 0, `/data-model` hiển thị đủ 4 bảng `RECON_RELAY_*` | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & từng mục trong context menu 3 chấm, nút trong Modal/Drawer/Empty state đều phải được liệt kê và bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Header & Main Tabs | Chuyển qua lại 3 Tab (`Theo dõi & Workflow`, `Tuyến kết nối`, `Giám sát Heartbeat`) + nút `Làm mới` + nút `Chạy thử End-to-End (Mock B)` | Chuyển tab mượt, lưới Tabulator tự redraw không lệch cột, main thread `< 1500 ms`, 0 lỗi console | ⬜ |
| **TC-UI-02** | Tab 1 — Command Bar | Ô tìm kiếm `Correlation ID / Mã đối chiếu`, bộ lọc `Tuyến`, `Trạng thái`, `Từ ngày / Đến ngày`, nút `Xóa lọc` | Lọc đúng dữ liệu trên bảng Tabulator, không tràn ngang, hết `.dash-spinner` | ⬜ |
| **TC-UI-03** | Tab 1 — Thanh Saved View & Bảng Tabulator | Chọn/Lưu/Khôi phục View, nút `Ẩn/hiện cột (k/N)`, click chọn dòng message, context menu 3 chấm trên dòng (`Xem Workflow`, `Gửi lại sang B`, `Đẩy lại về A`) | Chọn dòng cập nhật panel Workflow tức thì; menu 3 chấm nằm gọn trong viewport | ⬜ |
| **TC-UI-04** | Tab 1 — Panel Workflow trực quan | Bấm từng thẻ bước trên sơ đồ (`[1] A gửi vào`, `[2] Gửi B & ACK`, `[3] B Callback`, `[4a] Push A`, `[4b] A Pull`), chuyển sub-tab chi tiết (`Payload`, `Response`, `Headers`), nút `Gửi lại sang B`, `Đẩy lại về A`, `Gọi thử Pull như A` | Mở đúng chi tiết từng chặng (đã che secret), nút Replay ghi audit & cập nhật trạng thái mới | ⬜ |
| **TC-UI-05** | Tab 1 — Modal Test End-to-End (Mock B) | Chọn tuyến Mock, sửa payload JSON, chọn kịch bản (`SUCCESS`, `SLOW_SUCCESS`, `REJECT_ACK_500`, `TIMEOUT_NO_CALLBACK`, `CALLBACK_BUSINESS_ERROR`), bấm `Gửi thử`, bấm `Đóng` | Gửi qua FastAPI trả `202`, Workflow tự cập nhật trạng thái từng bước đến hoàn tất/lỗi đúng kịch bản | ⬜ |
| **TC-UI-06** | Tab 2 — Quản trị Tuyến (Master–Detail) | Nút `Thêm tuyến`, chọn tuyến trên bảng, sửa cấu hình ở các sub-tab (`Kết nối A/B`, `Callback & Mapping`, `Retry & Heartbeat`), nút `Lưu`, `Bật/Khóa tuyến`, `Xoay khóa bí mật`, `Xóa tuyến` (kèm Modal xác nhận) | Lưu thành công xuống DB, khóa sửa/xóa khi đang bật đúng `SEC-001`, cập nhật bảng tức thì | ⬜ |
| **TC-UI-07** | Tab 2 — Sơ đồ luồng mẫu & Công cụ tích hợp | Nút `Copy cURL mẫu cho A`, nút `Copy mẫu Callback cho B`, kiểm tra sơ đồ Workflow tĩnh cập nhật theo cấu hình tuyến | Copy thành công kèm thông báo gọn, sơ đồ khớp cấu hình tuyến | ⬜ |
| **TC-UI-08** | Tab 3 — Giám sát Heartbeat | Nút `Ping ngay` trên từng đầu cuối A/B, nút `Bật/tắt giả lập Mock B DOWN`, lọc theo trạng thái sức khỏe | Cập nhật ngay trạng thái `UP/DOWN` + latency ms; bật Mock B DOWN kích hoạt hiển thị Circuit Breaker | ⬜ |
| **TC-UI-09** | Responsive, Dark Mode & Cuộn 2D | Kiểm tra ở `1440×900` (Sáng & Tối) và `1366×768` (mở sidebar trái); kiểm thử `scrollTop`/`scrollLeft` trên `.tabulator-tableholder` và panel Workflow phải | `scrollWidth <= innerWidth`, `scrollHeight <= innerHeight`, cuộn nội bộ tới dòng/bước cuối không cắt đáy | ⬜ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (bao gồm `relay_api/`) | ⬜ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (bao gồm `relay_api/`) | ⬜ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ unit & integration test suite xanh | ⬜ |
| **TC-REG-04** | `uv run poe schema-introspect --check` | Manifest Data Model đồng bộ, drift = 0 | ⬜ |
| **TC-REG-05** | `uv run pytest tests/e2e/test_message_relay_e2e.py -v` | 100% action pass trên Chromium thật, 0 lỗi console JS & 0 HTTP 5xx | ⬜ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ⬜ |
| **TC-SEC-02** | Xác thực API & Callback B | Từ chối `401/403` khi sai HMAC/Bearer; từ chối callback B khi thiếu/sai/tái sử dụng `callback_token`; A Pull không đọc được message của tuyến khác | ⬜ |
| **TC-SEC-03** | Chống SSRF & Giới hạn Payload | Chặn URL nội bộ/metadata/redirect không hợp lệ qua `ssrf_guard`; từ chối `413` khi vượt `MAX_PAYLOAD_BYTES` (cả chunked stream) | ⬜ |
| **TC-SEC-04** | RBAC & Che bí mật (Secret/PII) | Viewer không tạo/sửa/xóa tuyến, không xoay khóa, không replay; `SECRET_ENC` mã hóa Fernet, `CALLBACK_TOKEN_HASH` chỉ lưu SHA-256, không lộ secret ra UI/`dcc.Store`/log/audit; Mock B bị tắt khi `RECON_RELAY_ENABLE_MOCK_B=false` | ⬜ |
