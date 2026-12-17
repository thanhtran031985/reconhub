# Checklist kiểm thử — 1016-inbound-data-api-studio-o2c

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Cài đặt 1 chạm Blueprint **Order-to-Cash (O2C)** & **Procure-to-Pay (P2P)** (và bấm cài lại lần 2 kiểm tra idempotent) | Tạo đủ 6 Dataset `RECON_DS_O2C_*` + 4 API O2C và 6 Dataset `RECON_DS_P2P_*` + 4 API P2P kèm rules & mapping; bấm lần 2 không lỗi, không tạo trùng, ghi audit | ✅ |
| **TC-FN-02** | Tạo/sửa cấu hình Inbound API qua 4 sub-tab (Tổng quan/Auth, Luật Validate, Mapping Cha–Con, cURL) | Lưu đầy đủ xuống `RECON_INBOUND_API` & `RECON_INBOUND_API_TARGET`; không cần sửa code Python | ✅ |
| **TC-FN-03** | Import JSON mẫu đối tác để tách cây trường nguồn và ánh xạ Cha–Con | Tự trích cây trường (kể cả mảng `lines[*]`), sinh cấu hình mapping + kế thừa khóa cha hợp lệ | ✅ |
| **TC-FN-04** | Chạy thử **Dry-Run** với payload hợp lệ & payload cố tình sai (thiếu trường, sai Lookup, lệch tổng dòng con, thiếu khóa cha) | Hiển thị chuẩn kết quả `200`/`422`, bảng lỗi từng field và bảng preview `INSERT/UPDATE/SOFT_DELETE`, **không thay đổi DB** | ✅ |
| **TC-FN-05** | Gửi thật qua FastAPI từ Tab Dry-Run + xem kết quả trên Tab Nhật ký & Replay | Bản ghi Cha–Con ghi vào `RECON_DS_*`, log hiện tức thì trên Tab 3; bản ghi lỗi `ASYNC` có thể bấm Replay thành công | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & từng mục trong context menu 3 chấm, nút trong Modal/Drawer/Empty state đều phải được liệt kê và bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Header & Main Tabs | Chuyển 3 Tab (`Cấu hình API & Mapping`, `Chạy thử Dry-Run`, `Nhật ký & Hàng đợi`), nút `Làm mới`, nút `Cài bộ mẫu (O2C / P2P)`, nút `Xóa log cũ` (Admin) | Chuyển tab mượt, lưới Tabulator tự redraw đúng cột, rAF `< 1500 ms`, hết `.dash-spinner`, 0 lỗi console | ✅ |
| **TC-UI-02** | Tab 1 — Thanh Saved View & Lưới API | Chọn/Lưu/Khôi phục View, nút `Ẩn/hiện cột (k/N)`, ô tìm kiếm, click chọn dòng API, context menu 3 chấm (`Xem/Sửa`, `Bật/Khóa API`, `Nhân bản`, `Xóa API`) | Chọn dòng nạp chi tiết bên phải tức thì; menu 3 chấm nằm gọn trong viewport | ✅ |
| **TC-UI-03** | Tab 1 — Sub-tab Tổng quan & Auth + Toolbar | Nút `Thêm API`, nhập form Auth (chuyển qua lại cả 4 chế độ `HMAC_SHA256`, `BEARER_TOKEN`, `API_KEY`, `OAUTH2_CLIENT_CREDENTIALS` hiện đúng nhóm trường `oauth_client_id`/`TTL`/`scope`)/SYNC-ASYNC/Action Mode/Delete policy/Out-of-order, nút `Lưu`, `Bật/Khóa API`, `Xoay khóa bí mật` (Modal 1 lần + Copy clientside + Đóng), `Xóa API` (Modal xác nhận) | Khóa sửa/xóa khi đang bật (`SEC-001`); Modal secret xóa sạch DOM khi đóng, không ghi `dcc.Store` | ✅ |
| **TC-UI-04** | Tab 1 — Sub-tab Luật Validate (Rule Builder) | Nút `Thêm luật`, đổi loại luật (`Field`, `Lookup`, `When/Then`, `Cross-field/Sum`, `Exists In`), chọn trường/toán tử/giá trị, nút `Xóa luật` | Thêm/sửa/xóa mượt không kẹt vòng lặp `ALL` (`UI-015`), lưu bền vững xuống DB | ✅ |
| **TC-UI-05** | Tab 1 — Sub-tab Mapping Cha–Con & cURL | Dán JSON mẫu + bấm `Phân tích JSON mẫu`, nút `Thêm bảng đích`, gán Dataset `RECON_DS_*`, cấu hình `RECORDS_PATH` / chế độ ghi (`ACTION_DRIVEN`/`REPLACE_BY_PARENT_KEY`) / khóa nghiệp vụ / kế thừa khóa cha, thêm/xóa dòng mapping, bấm `Copy cURL mẫu` (gồm cả lệnh 2 bước cho `OAUTH2_CLIENT_CREDENTIALS`) | Sơ đồ Pipeline tĩnh cập nhật khớp cấu hình; copy cURL kèm thông báo gọn | ✅ |
| **TC-UI-06** | Tab 1 — Modal Cài bộ mẫu (O2C / P2P) | Mở Modal `Cài bộ mẫu`, chọn gói (`O2C`, `P2P`, hoặc `Cả 2`), bấm `Cài đặt ngay`, bấm `Đóng` | Cài thành công 4 API O2C và/hoặc 4 API P2P, lưới API cập nhật ngay | ✅ |
| **TC-UI-07** | Tab 2 — Chạy thử Dry-Run & Mô phỏng | Chọn API (gồm cả API `OAUTH2_CLIENT_CREDENTIALS`), chọn bộ payload mẫu (`Hợp lệ`, `Lỗi 422`, `Xóa mềm`), chọn HTTP Method (`POST`/`PUT`/`DELETE`), bấm `Chạy thử Dry-Run`, bấm `Gửi thật qua FastAPI` | Hiển thị rõ lỗi `422` theo từng trường hoặc bảng preview `INSERT/UPDATE/DELETE/SKIPPED_STALE`; gửi thật ký/đổi token ở server không lộ secret ra browser và tạo log mới | ✅ |
| **TC-UI-08** | Tab 3 — Nhật ký & Hàng đợi | Bộ lọc `API`, `Trạng thái`, `Từ ngày / Đến ngày`, `Xóa lọc`, click chọn dòng xem payload/lỗi `422`, bấm `Phát lại (Replay)`, mở/hủy Modal `Xóa log cũ` | Lọc đúng, chi tiết đã che secret, Replay ghi audit và cập nhật trạng thái | ✅ |
| **TC-UI-09** | Responsive, Dark Mode, Cuộn 2D & RBAC Viewer | Kiểm tra ở `1440×900` (Sáng & Tối) và `1366×768` (mở sidebar trái); kiểm thử `scrollTop`/`scrollLeft` trên `.tabulator-tableholder` và panel phải; đăng nhập `VIEWER` kiểm tra khóa toàn bộ thao tác ghi | `scrollWidth <= innerWidth`, `scrollHeight <= innerHeight`, cuộn 2D nội bộ không cắt đáy; Viewer chỉ đọc | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ unit & integration test suite xanh | ✅ |
| **TC-REG-04** | `uv run pytest tests/e2e/test_inbound_apis_e2e.py -v` | 100% action pass trên Chromium thật, 0 lỗi console JS & 0 HTTP 5xx | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Viewer bị vô hiệu hóa nút ghi/cài blueprint/replay/gửi thật cả trên UI lẫn server-side service; nút `Gửi thật qua FastAPI` chỉ cấp riêng cho `ADMIN` (chặn cả `OPERATOR` & `TEMPLATE_OWNER` ở server-side) | ✅ |
| **TC-SEC-03** | Bảo vệ Bí mật & `SEC-001` | Không có `*_ENC` hay plain secret trong DOM/`dcc.Store`; API đang bật khóa sửa/xóa cho tới khi tạm ngưng | ✅ |
