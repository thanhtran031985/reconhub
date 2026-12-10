# Checklist kiểm thử — 131-internal-chat-core

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 131 (chức năng, giao diện full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `0036_internal_chat_core.py` tạo 4 bảng `RECON_CHAT_ROOM`, `RECON_CHAT_MEMBER`, `RECON_CHAT_MESSAGE`, `RECON_CHAT_ATTACHMENT` | Chạy sạch trên SQLite batch mode & Oracle; `schema-introspect --check` xanh, 0 drift | ✅ |
| **TC-FN-02** | Mở/tạo chat 1–1 (`DIRECT`) từ 2 chiều A→B và B→A | Dùng chung duy nhất 1 phòng theo `DIRECT_KEY`, không tạo trùng phòng | ✅ |
| **TC-FN-03** | Tạo nhóm (`GROUP`), đổi tên nhóm, thêm/xóa thành viên, rời nhóm, lưu trữ nhóm | Cập nhật đúng `RECON_CHAT_MEMBER`, ghi `RECON_AUDIT_LOG` trong cùng transaction | ✅ |
| **TC-FN-04** | Gửi tin nhắn văn bản, trả lời (`Reply`), sửa tin (`EDITED_AT`), thu hồi/xóa mềm (`DELETED_AT`) | Tin nhắn lưu DB bền vững, sửa/xóa mềm giữ toàn vẹn chuỗi Reply, hiển thị đúng nhãn `Đã chỉnh sửa` / `Tin nhắn đã được thu hồi` | ✅ |
| **TC-FN-05** | Đính kèm tệp, tải tệp xuống và xóa tệp chủ động (`PURGED_AT`) | Lưu trong `storage/chat/room_<id>/`, tải đúng tên & nội dung; xóa chủ động xóa file vật lý + ghi audit và hiện thông báo đã xóa | ✅ |
| **TC-FN-06** | Nhận tin nhắn realtime qua SSE (`GET /api/v1/chat/stream`), đánh dấu đã đọc (`LAST_READ_MSG_ID`) & tính tổng unread | User B nhận sự kiện tin mới realtime; số chưa đọc tăng/giảm chính xác cả trong phòng lẫn Badge Topbar | ✅ |
| **TC-FN-07** | Phân trang cursor tải tin cũ hơn (`before_id`) & lọc danh sách phòng (`Tất cả` / `Chưa đọc` / `Nhóm` / tìm kiếm) | Không trùng/sót tin nhắn khi có tin mới đến trong lúc cuộn ngược lịch sử | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi component có action trên `/chat` và Topbar đã được bấm thử thật trong `tests/e2e/test_chat_e2e.py` kèm đo `requestAnimationFrame < 1500 ms` + hết `.dash-spinner`.

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Topbar toàn cục | Nút & Badge Chat chưa đọc (`app-chat-shortcut`, `app-chat-indicator`) | Hiển thị tổng số tin chưa đọc, bấm chuyển thẳng tới `/chat`, ẩn sạch khi chưa đăng nhập (`CAND-UI-005`) | ✅ |
| **TC-UI-02** | Cột trái `/chat` (Master) | Ô tìm phòng/người, bộ lọc (`Tất cả` / `Chưa đọc` / `Nhóm` / `Lưu trữ`), chọn từng phòng trong danh sách | Lọc chính xác, chuyển phòng mượt < 1500ms, đánh dấu đã đọc & giảm badge unread | ✅ |
| **TC-UI-03** | Modal **Cuộc trò chuyện mới** | Bấm nút `Cuộc trò chuyện`, chọn 1 người (tạo 1–1), chọn nhiều người + nhập tên nhóm (tạo nhóm), nút đóng / `Tạo nhóm` | Mở phòng ngay, phòng hiện lên đầu danh sách và persist qua F5 | ✅ |
| **TC-UI-04** | Header phòng (Detail) | Nút `Thành viên và thiết lập phòng` (thêm/gỡ thành viên, đổi tên nhóm, rời nhóm, lưu trữ nhóm), nút `Tắt/Bật thông báo phòng`, ô tìm tin trong phòng & xóa tìm kiếm, nút làm mới | Mọi thao tác lưu DB bền vững qua F5, cập nhật đúng số lượng thành viên | ✅ |
| **TC-UI-05** | Luồng tin nhắn (Detail) | Nút `Tải tin nhắn cũ hơn`, hành động trên tin nhắn (`Trả lời`, `Sửa`, `Thu hồi`), nút tải tệp đính kèm & xóa tệp chủ động | Render clientside mượt (0 `.innerHTML`), chuỗi Reply rõ ràng, tải file trả HTTP 200 | ✅ |
| **TC-UI-06** | Khung soạn tin (Composer) | Nhập văn bản (`Enter` gửi / `Shift+Enter` xuống dòng), chọn tệp đính kèm kèm tiến trình upload (`UI-013`), hủy tệp/hủy Reply/hủy Sửa, bấm nút `Gửi` | 2 user mở 2 trình duyệt thấy tin đến realtime qua SSE, persist qua F5 | ✅ |
| **TC-UI-07** | Responsive & Sáng/Tối | Kiểm tra 1440×900 & 1366×768 ở cả Light & Dark mode | Không tràn ngang, cuộn độc lập 2 cột (`UI-010`), 100% design token (0 hex), 0 lỗi console/page/HTTP ≥ 400 | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | 0 lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | 0 lỗi mypy (279 files) | ✅ |
| **TC-REG-03** | `uv run pytest tests/unit/test_chat_*.py tests/unit/test_page_chat.py tests/unit/test_dark_mode73.py tests/unit/test_schema_*.py tests/unit/test_page_data_model.py tests/unit/test_menu_*.py tests/unit/test_perm_effective.py -q` | Toàn bộ suite xanh | ✅ |
| **TC-REG-04** | `uv run pytest tests/e2e/test_chat_e2e.py -q` & `tests/e2e/test_data_model_e2e.py -q` | 100% action xanh (gồm 2 user realtime SSE), `rAF < 1500 ms`, F5 persistence, 4 bảng mới hiện trên `/data-model` | ✅ |
| **TC-REG-05** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest & history đồng bộ (0 drift) và memory check xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Chống IDOR tuyệt đối trên API/SSE/Download | User không phải thành viên phòng bị chặn (`403`/`404`) khi đọc tin, gửi tin, quản lý thành viên, nghe SSE phòng khác hoặc tải tệp `/download/chat-attachment/<id>` | ✅ |
| **TC-SEC-03** | Chống XSS, CSRF, Path Traversal & upload độc hại | Render hoàn toàn bằng `textContent` (0 `.innerHTML`), sai `Origin` trả `403`, chặn đuôi thực thi `.exe`/`.html`/`.svg` trả `400`, quá dung lượng trả `413`, file đính kèm confined trong `storage/chat/` | ✅ |
