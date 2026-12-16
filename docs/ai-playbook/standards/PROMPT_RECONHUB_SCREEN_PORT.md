# Mẫu Prompt Chuyển đổi Màn hình ReconHub sang Dự án và Tech Stack Mới

- Mã: `PROMPT_RECONHUB_SCREEN_PORT`
- Danh mục: `PROMPT_TEMPLATE`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Prompt chuẩn của dự án ReconHub dùng để tái tạo bất kỳ màn hình nghiệp vụ nào sang dự án đích và Tech Stack mới dựa trên Screen Blueprint, Deep Anatomy và Hồ sơ Task.

## Mục đích sử dụng
Dùng khi cần chuyển đổi một màn hình của `RECONHUB` (ví dụ `SCR_AI_PLAYBOOK`, `SCR_APPROVAL_WORKFLOWS`, `SCR_OCR_DOCUMENT_STUDIO`) sang dự án mới với Tech Stack khác.

## Đầu vào bắt buộc khi chạy Prompt
1. Hồ sơ màn hình (`SCREEN_BLUEPRINT`) kèm khối `deep_anatomy` 5 phần.
2. Danh sách `related_tasks` và nội dung `task.md` / `decisions.md` liên quan.
3. Tài liệu nền dự án (`DOC_RECONHUB_PRD`, `DOC_RECONHUB_DESIGN_SYSTEM`, `DOC_SPEC_*`).

## Khuôn Prompt cốt lõi

# Yêu cầu Chuyển đổi Màn hình Nghiệp vụ từ ReconHub

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL đích: `{{db_dialect}}`

## Quy trình thực hiện bắt buộc
1. Đọc kỹ `SCREEN_BLUEPRINT` và 5 khối `deep_anatomy` (bố cục, ma trận tương tác, hợp đồng Service/RBAC/Audit, schema CSDL, máy trạng thái).
2. Đối chiếu các `TASK_ARTIFACT` liên quan để giữ nguyên biên dữ liệu và quyết định kiến trúc.
3. Triển khai theo kiến trúc phân tầng một chiều, đủ 4 trạng thái UI (Đang tải, Trống, Lỗi, Có dữ liệu), không cuộn toàn trang ở 1440x900 và 1366x768.
4. Viết unit test RBAC/Service và kiểm thử E2E xác minh 100 phần trăm thao tác người dùng.
