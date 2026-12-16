# Stack Pack — Python Dash 3 + Mantine v8 + Tabulator

- Mã: `STACK_PYTHON_DASH_MANTINE`
- Danh mục: `AGENT_RULE`
- Tầng: `STACK_PACK`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Gói quy tắc và bài học thực chiến cho stack Dash 3 + dash-mantine-components 2.x + Tabulator: chặn import chéo page (UI-001), tránh phình layoutHashes (UI-012), chống vòng lặp ALL (UI-015) và khớp modal ID.

## Ràng buộc đặc thù cho Python Dash + Mantine v8
- **Không import chéo giữa các file trong `app/ui/pages/` (`UI-001`)**: Đưa mọi helper/component dùng chung sang `app/ui/components/`.
- **Ưu tiên Tabulator (`UI-009`)**: Bảng danh sách lớn dùng Tabulator kết hợp helper dùng chung để không tạo hàng nghìn component Dash (`UI-012`).
- **Tránh đụng độ slot Mantine (`CAND-UI-004`)**: Không đặt ID hậu tố `-body` cho container bên trong `dmc.Modal`.
- **Callback động an toàn (`CAND-UI-005`, `UI-015`)**: Không trộn Input tĩnh có điều kiện với Input cố định; dùng `ALL` kèm kiểm tra `ctx.triggered` để chặn vòng lặp vô hạn; bảo toàn cờ quyền trên `dcc.Store`.
- **Canh giữa inline Switch/Checkbox (`UI-008`)** và khóa cuộn nội bộ bằng `minmax(0, 1fr)` (`UI-010`).

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Mất cờ quyền đọc/ghi trên Store sau khi lưu bản ghi**: Callback cập nhật Store chỉ trả payload dữ liệu mà quên giữ cờ can_write khiến nút sửa biến mất hoặc mở nhầm. (Phòng tránh: Luôn hợp nhất cờ quyền từ nguồn server-side vào mọi nhánh cập nhật Store (`UI-015`).)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Render hàng trăm dmc.Menu hoặc hàng nghìn thẻ con trong layout Dash**: Làm `layoutHashes` của Dash chạy chậm gây treo tab Page Unresponsive (`UI-012`). (Phòng tránh: Render bảng dữ liệu qua Tabulator/AgGrid và dùng 1 context menu dùng chung thay vì lặp theo dòng.)
2. **[MEDIUM] Đặt ID container con bên trong dmc.Modal kết thúc bằng -body**: Trùng ID slot nội bộ của Mantine Modal làm vỡ sự kiện đóng mở (`CAND-UI-004`). (Phòng tránh: Dùng hậu tố `-content` hoặc `-wrap` thay cho `-body` và chạy AST guard tự động.)
