# Bộ kỹ năng vòng đời Task: tao-task, lam-task, ra-soat-ui và dong-task

- Mã: `SKILL_TASK_LIFECYCLE`
- Danh mục: `AGENT_SKILL`
- Tầng: `UNIVERSAL`
- Dự án: `GLOBAL`
- Phiên bản: `v1`

Chuỗi 4 skill cốt lõi quản trị toàn bộ vòng đời tính năng từ khởi tạo task, lập kế hoạch, code theo TDD từng bước, rà soát UI theo Rubric đến cổng đóng task nghiêm ngặt.

## Vòng đời chuẩn của một Task trong `docs/tasks/NN-slug/`
1. **`/tao-task`**: Tạo thư mục task từ `_template/` gồm `task.md`, `progress.md`, `decisions.md`, `checklist.md`, đính kèm bảng đối chiếu nội bộ + Big Tech và cập nhật bảng tổng `docs/tasks/README.md`.
2. **`/lam-task`**: Đọc ngữ cảnh, tra cứu `docs/ai-memory/`, lập `plan.md`, thực hiện tuần tự từng bước theo TDD, tự kiểm tra `ponytail-review`, cập nhật `progress.md`, sinh lại dashboard và dừng chờ xác nhận trước khi commit.
3. **`/ra-soat-ui`**: Kiểm tra màn hình đã code ở 2 kích thước (`1440x900`, `1366x768`), 4 trạng thái và Sáng/Tối.
4. **`/dong-task`**: Kiểm từng mục Chấp nhận khi, chạy toàn bộ bộ test + static check + `ponytail-review` đạt `Verdict: Ship.` rồi mới đổi trạng thái hoàn thành.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[MEDIUM] Sửa trực tiếp task.md để hạ chuẩn thay vì ghi nhận quyết định thay đổi**: Làm mất lịch sử lý do sai khác giữa yêu cầu ban đầu và thực tế triển khai. (Phòng tránh: Giữ `task.md` bất biến và ghi mọi điều chỉnh kèm lý do vào `decisions.md`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[MEDIUM] Quên cập nhật hồ sơ màn hình và schema manifest khi đóng task**: Gây lệch giữa mã nguồn thật với tài liệu Data Model Explorer và Screen Blueprints. (Phòng tránh: Gắn bước kiểm tra `schema-introspect --check` và `detect_screen_drift` vào quy trình đóng task.)
