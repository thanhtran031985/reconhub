---
name: tao-task
description: Tạo task mới trong docs/tasks từ mẫu _template. Dùng khi người dùng nói "tạo task mới" hoặc gọi /tao-task.
---

# Tạo task mới

1. Đọc `docs/tasks/README.md`, lấy số lớn nhất + 1 làm NN.
2. **Tra cứu 2 chiều trước khi đề xuất giải pháp & viết `task.md`**:
   - **Nội bộ codebase**: rà soát các chức năng, màn hình, component (`app/ui/components/`), service/engine tương tự đã có trong ReconHub để đồng bộ trải nghiệm (Fluent Compact, Master–Detail, Tabulator, DFF, RBAC) và tránh tạo hai hệ thống chồng chéo.
   - **Chuẩn ngành / Big Tech & hãng chuyên dụng**: nghiên cứu (kết hợp `search_web` khi cần) tối thiểu 2–3 giải pháp tương đương từ các hãng Big Tech hoặc nền tảng chuyên dụng dẫn đầu, **bắt buộc so sánh ưu điểm và nhược điểm** về kiến trúc tầng dữ liệu, UX bố cục, khả năng mở rộng và DX tích hợp; chắt lọc giải pháp gọn nhẹ, thực dụng đúng stack ReconHub.
   - **Thiết kế tái sử dụng & chống hardcode**: ưu tiên kiến trúc cấu hình hóa, tách module/adapter/component dùng chung cho các phân hệ khác tái sử dụng; tránh hardcode nếu có cách tối ưu hơn.
3. Đề xuất slug (kebab-case, tiếng Anh, ngắn); hỏi xác nhận nếu chưa rõ.
4. Copy `docs/tasks/_template/` sang `docs/tasks/NN-slug/` (phải luôn có `task.md`, `progress.md`, `plan.md`, `decisions.md`, `checklist.md`, `_archive/`), điền tiêu đề, ngày, giai đoạn, phụ thuộc.
5. Ghi kết quả đối chiếu (kèm bảng **so sánh ưu / nhược điểm** và định hướng **thiết kế tái sử dụng, tránh hardcode**) vào mục `## Tham chiếu chuẩn ngành & nội bộ` và chốt phương án tại `## Quyết định kiến trúc` trong `task.md` (chưa có nội dung chi tiết thì giữ khung trống).
6. Luôn soạn thảo `checklist.md` với mục đích ghi và cập nhật danh sách test case (chức năng, UI, hồi quy, bảo mật) cho task. **Riêng task có giao diện**: bắt buộc thêm bảng **Kiểm kê 100% component có action trên màn hình** (mọi nút header/toolbar, dropdown/filter, context menu, modal/drawer, empty/error action) để E2E Playwright phải bấm thử nghiệm đủ 100% không bỏ sót.
7. Task có giao diện: liệt kê `designs/components/*` liên quan.
8. Thêm dòng vào bảng README (⬜), chạy `uv run poe tasks-dashboard`.
9. Không bắt đầu làm khi chưa được yêu cầu.
