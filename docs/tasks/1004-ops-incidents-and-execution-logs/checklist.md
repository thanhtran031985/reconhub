# Checklist kiểm thử — 1004-ops-incidents-and-execution-logs

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Compile DDL SQLite/Oracle & Alembic migration roundtrip cho 4 bảng mới + `schema-introspect` | Upgrade/downgrade/upgrade sạch, 0 schema drift | ✅ |
| **TC-FN-02** | Exception chưa bắt trong `@service` tự ghi `RECON_SYS_EVENT_LOG` với đúng `REQUEST_ID`, stacktrace đã mask secret | Tìm lại được đúng bản ghi theo mã tham chiếu (vd `d8b303ada8ef`), `occurrence_count` tăng khi lặp lỗi cùng fingerprint | ✅ |
| **TC-FN-03** | Chạy AI Analyst (thành công & lỗi) tự đồng bộ sang `RECON_SYS_EVENT_LOG` | Lưu đủ `question_text`, `answer_text`, `duration_ms`, `trace_json`, liên kết `ai_msg_id` | ✅ |
| **TC-FN-04** | End-user gửi báo lỗi từ Global Modal kèm 1–2 ảnh PNG/JPG | Sinh `RECON_SUPPORT_TICKET` (`INC-xxxx`), lưu ảnh an toàn, tự gắn `page_path` và `request_id` gần nhất | ✅ |
| **TC-FN-05** | Admin tạo phiếu từ 1 dòng Event Log ("Giao team xử lý"), phân công `TEAM_CODE` (`OPS_SUPPORT_TEAM`), `ASSIGNEE_USER_ID`, `ROOT_CAUSE`, `FIX_GUIDE` | Phiếu liên kết `LINKED_EVENT_ID`, ghi audit log, bắn `recon_notification` cho Assignee & Reporter | ✅ |
| **TC-FN-06** | Bộ lọc danh sách phiếu & tìm kiếm nhật ký theo mã tham chiếu / user / trạng thái / khoảng ngày | Lọc chính xác trên cả SQLite & dialect helper | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & từng mục trong context menu 3 chấm, nút trong Modal/Drawer/Empty state đều phải được liệt kê và bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | App Shell Topbar (mọi trang) | Nút `Báo lỗi` (`#global-btn-open-bug-report`) | Mở Global Modal ở mọi route, tự điền URL trang hiện tại & `request_id` gần nhất, rAF `< 1500 ms` | ✅ |
| **TC-UI-02** | Global Bug Reporter Modal | Nhập tiêu đề, mô tả, chọn mức ưu tiên, upload/paste ảnh (`#global-bug-upload`), bấm `Gửi báo lỗi` / `Hủy` / `Theo dõi lỗi đã gửi` | Tạo phiếu thành công, hiển thị mã phiếu `INC-xxxx`, đóng modal sạch, 0 console error | ✅ |
| **TC-UI-03** | `/ops-incidents` & `/my-incidents` — Tabs & Bộ lọc | Chuyển Tab `Phiếu báo lỗi & Chia team` / `Nhật ký chạy & Lỗi`, lọc Team, Trạng thái, Nguồn, Tìm mã tham chiếu | Chuyển tab & lọc đúng dữ liệu, không nhấp nháy hay tràn layout ở `1440×900` & `1366×768` | ✅ |
| **TC-UI-04** | `/ops-incidents` & `/my-incidents` — Master–Detail, Stepper & Chat | Chọn dòng phiếu, xem Stepper 6 bước, mở ảnh Lightbox, đổi Team / Assignee / Trạng thái / nhập `Root Cause` + `Hướng fix`, bấm `Lưu xử lý`, gửi Chat hội thoại | Cập nhật DB bền vững qua F5 Reload, ảnh phóng to sắc nét, end-user thấy phản hồi Team & chat bong bóng, 0 HTTP ≥ 400 | ✅ |
| **TC-UI-05** | `/ops-incidents` — Tab Nhật ký (Admin) | Chọn dòng `AI_RUN` / `SERVICE_ERROR`, xem Câu hỏi · Trả lời · Thời gian chạy · Stacktrace, bấm `Giao team xử lý` | Mở/tạo phiếu liên kết sẵn `REQUEST_ID`, chuyển mượt sang phiếu vừa tạo | ✅ |
| **TC-UI-06** | `/ops-incidents` & `/my-incidents` — 4 trạng thái & Dark Mode | Empty state, Error retry action, Scroll 2D nội bộ & Dark Mode | Cuộn mượt theo `E2E-001`, tương phản chữ & token chuẩn Light/Dark | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Manifest & schema-history khớp DB mới | ✅ |
| **TC-REG-04** | `uv run poe memory-check` | Tri thức & chỉ mục hợp lệ | ✅ |
| **TC-REG-05** | `pytest` các file sửa & `tests/e2e/test_ops_incidents_e2e.py` | 134 unit/guard tests & Playwright E2E xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 leaks/injections) | ✅ |
| **TC-SEC-02** | RBAC & Anti-IDOR đa tầng | End-user bị `FORBIDDEN` khi gọi API/Tab `RECON_SYS_EVENT_LOG`, Stacktrace hoặc xem phiếu/ảnh của user khác | ✅ |
| **TC-SEC-03** | Scrub Secret & Upload Security | Mật khẩu/JWT/Fernet/DSN bị mask trước khi ghi DB; từ chối file giả mạo MIME (kiểm tra magic bytes) | ✅ |
