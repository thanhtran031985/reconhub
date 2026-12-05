# Checklist kiểm thử — 119-table-column-visibility

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `119-table-column-visibility`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Hiển thị nút `Ẩn/hiện cột (k/N)` khi chưa có trường `EXT` nào phát hành | Nút vẫn xuất hiện trên thanh công cụ với đầy đủ danh sách các cột chuẩn trong bảng (`k/N` tính trên tổng cột dữ liệu) | ✅ |
| **TC-FN-02** | Ẩn/hiện từng cột chuẩn trong bảng trên Tabulator (`/report-studio`, `/report-models`, `/templates`, `/batches`) | Bỏ chọn cột chuẩn → cột ẩn ngay trên bảng; chọn lại → cột hiện lại đúng vị trí trong vùng cột chuẩn (trước các cột `ext__*`) | ✅ |
| **TC-FN-03** | Ẩn/hiện kết hợp cột chuẩn và cột mở rộng `ext__*` | Trong cả menu chọn cột và trên bảng dữ liệu, các cột chuẩn luôn đứng trước các cột mở rộng `ext__*`; cột `Thao tác` và `Mở rộng` luôn giữ cố định | ✅ |
| **TC-FN-04** | Ẩn/hiện toàn bộ cột trên bảng `dmc.Table` (`/data-sources`, `/lookups` bảng Lookup Code) | Nút `Ẩn/hiện cột (k/N)` bật/tắt được cả cột chuẩn lẫn cột mở rộng, lưu vào `localStorage`, giữ nguyên `len(TableTh) == len(TableTd)` và cột `Mở rộng` / `Thao tác` | ✅ |
| **TC-FN-05** | Đồng bộ `/reports/<id>` (Tabulator Viewer) và chuyển hẳn `/report-runs` từ AG Grid sang Tabulator Interactive Grid | Cả hai trang dùng Tabulator đồng bộ với các trang còn lại, nút `Ẩn/hiện cột (k/N)` hiện menu trong khung nhìn, bật/tắt cột mượt mà và lưu/khôi phục cùng Saved View | ✅ |
| **TC-FN-06** | Thao tác nhanh (`Hiện tất cả` / `Mặc định` / `Ẩn cột phụ`) và bảo vệ tối thiểu 1 cột | Không cho phép bảng rơi vào trạng thái 0 cột dữ liệu hiển thị; `Khôi phục gốc` trả toàn bộ cột chuẩn về hiện và cột mở rộng về `default_visible` (`show_in_list`) | ✅ |
| **TC-FN-07** | Tương thích ngược `localStorage` (`reconhub_dff_vis_<prefix>`) và guard màn hình tương lai | Giữ nguyên lựa chọn ẩn/hiện cũ; `test_future_screen_guard_all_saved_view_and_table_pickers_support_all_columns` tự động kiểm soát mọi màn hình phát sinh mới | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Bố cục menu chọn cột phân nhóm rõ ràng + CSS toàn cục `.tab-floating-menu` | Nhóm `Cột trong bảng` ở trên, nhóm `Cột mở rộng` (khi có) ở dưới sau đường kẻ ngăn cách; hiển thị đúng trên mọi trang | ✅ |
| **TC-UI-02** | Co giãn độ rộng bảng khi ẩn cột chính (`name` / `report`) | Khi ẩn cột có `widthGrow`, cột dữ liệu đầu tiên còn lại tự nhận `widthGrow` để không bị hụt khoảng trắng bên phải | ✅ |
| **TC-UI-03** | Kiểm tra responsive 1440×900 & 1366×768, chế độ Sáng / Tối | Không tràn ngang ngoài ý muốn, nút và menu dùng đúng CSS token Mantine, `0` lỗi console/page/HTTP | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (`All checks passed!`) | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (`0 issues in 231 source files`) | ✅ |
| **TC-REG-03** | `uv run poe memory-check` | AI Memory V2 hợp lệ, `UI-006` & `ui-dash.md` cập nhật đồng bộ | ✅ |
| **TC-REG-04** | `uv run poe test-engine` | Toàn bộ unit + integration + golden + E2E test suite xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Chống XSS nhãn cột & DOM | Nhãn cột chuẩn và cột mở rộng trong menu & header Tabulator đều qua `escapeHtml` / `textContent` | ✅ |
| **TC-SEC-03** | Bảo vệ dữ liệu nhạy cảm (`DATA_SOURCE`) | Ẩn/hiện cột trên `/data-sources` không bao giờ lộ `PASSWORD_ENC` ra DOM hoặc `dcc.Store` | ✅ |
