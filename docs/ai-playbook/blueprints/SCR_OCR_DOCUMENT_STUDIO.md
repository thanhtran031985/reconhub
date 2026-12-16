# OCR Chứng từ Thông minh (Split-View Review, Ollama Local và Auto-Ingest)

- Mã: `SCR_OCR_DOCUMENT_STUDIO`
- Danh mục: `SCREEN_BLUEPRINT`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

Phòng xử lý chứng từ PDF/ảnh tự động kết hợp RapidOCR + Ollama Local LLM, giao diện chia đôi đối chiếu ảnh gốc với bảng dòng hàng hóa, kênh tự nhận chứng từ (Thư mục/Email/Webhook) và trình duyệt đa cấp.

## 1. Mục tiêu và Phạm vi
Số hóa nhanh hóa đơn, hợp đồng, biên bản thành dữ liệu có cấu trúc đáng tin cậy và đẩy thẳng vào Kho Dataset hoặc quy trình đối soát.

## 2. Bố cục UX và Tính năng cốt lõi (`Master Queue + Split-View Document Viewer (PDF/Image) & Structured Form + Approval Bar`)
- Tải lên đơn lẻ hoặc hàng loạt PDF/ảnh (kèm tiền xử lý xoay nghiêng, khử nhiễu, chỉ báo tiến trình rõ ràng).
- Màn đối soát chia đôi (Split-View): trái xem PDF/ảnh có phóng to/xoay/chuyển trang; phải sửa trường Header và lưới dòng hàng hóa (`RECON_OCR_LINE`) kèm mức độ tin cậy từng trường.
- Quản trị loại chứng từ (`RECON_OCR_DOC_TYPE`), cấu hình nhà cung cấp OCR/Ollama Local, gợi ý đối tác và kênh Auto-Ingest.
- Tích hợp thanh hành động 1 hàng gọn (Lưu, Chạy lại OCR, Trình duyệt/Phê duyệt, Đẩy sang Dataset) không có banner diễn giải thừa.

## 3. Hợp đồng Dữ liệu và Bảng liên quan
- Tách rõ giá trị OCR thô và giá trị người dùng đã hiệu đính để đo độ chính xác và cải thiện gợi ý đối tác.
- Tổng tiền dòng hàng hóa và tổng tiền Header kiểm tra cân bằng bằng `Decimal` trước khi cho duyệt hoặc xuất Dataset.
- Bảng CSDL chính: `RECON_OCR_DOC, RECON_OCR_LINE, RECON_OCR_BATCH, RECON_OCR_DOC_TYPE, RECON_OCR_PROVIDER, RECON_OCR_INGEST_CHANNEL, RECON_OCR_PARTNER_HINT`.
- Services liên quan: `app.services.approval_workflow, app.services.dataset, app.services.ocr_ingest, app.services.ocr_studio, app.services.perm`.

## 4. Phân quyền và Bảo mật
- Kiểm tra magic bytes, giới hạn số trang PDF/dung lượng tệp chống zip/decompression bomb trước khi render ảnh.
- Khóa sửa nội dung chứng từ khi đang Chờ duyệt hoặc Đã duyệt ở cả Service lẫn UI (`SEC-001`).
- Vai trò truy cập: `ADMIN, TEMPLATE_OWNER, OPERATOR`.
- Bài học liên kết: `DB-002, SEC-001, UI-001, UI-006, UI-007, UI-008, UI-009, UI-010, UI-011, UI-012, UI-013, UI-014, UI-015`.

## Khuôn Prompt cốt lõi

# Đặc tả triển khai màn hình: OCR Chứng từ Thông minh (Split-View Review, Ollama Local và Auto-Ingest)

- Dự án đích: `{{project_name}}`
- Đối tượng nghiệp vụ chính: `{{entity_name}}`
- Hệ quản trị CSDL: `{{db_dialect}}`
- Mẫu bố cục UX: `Master Queue + Split-View Document Viewer (PDF/Image) & Structured Form + Approval Bar`

## 1. Mục tiêu nghiệp vụ
Số hóa nhanh hóa đơn, hợp đồng, biên bản thành dữ liệu có cấu trúc đáng tin cậy và đẩy thẳng vào Kho Dataset hoặc quy trình đối soát.

## 2. Yêu cầu chức năng và luồng tương tác
- Tải lên đơn lẻ hoặc hàng loạt PDF/ảnh (kèm tiền xử lý xoay nghiêng, khử nhiễu, chỉ báo tiến trình rõ ràng).
- Màn đối soát chia đôi (Split-View): trái xem PDF/ảnh có phóng to/xoay/chuyển trang; phải sửa trường Header và lưới dòng hàng hóa (`RECON_OCR_LINE`) kèm mức độ tin cậy từng trường.
- Quản trị loại chứng từ (`RECON_OCR_DOC_TYPE`), cấu hình nhà cung cấp OCR/Ollama Local, gợi ý đối tác và kênh Auto-Ingest.
- Tích hợp thanh hành động 1 hàng gọn (Lưu, Chạy lại OCR, Trình duyệt/Phê duyệt, Đẩy sang Dataset) không có banner diễn giải thừa.

## 3. Hợp đồng dữ liệu, 4 trạng thái và hiệu năng
- Tách rõ giá trị OCR thô và giá trị người dùng đã hiệu đính để đo độ chính xác và cải thiện gợi ý đối tác.
- Tổng tiền dòng hàng hóa và tổng tiền Header kiểm tra cân bằng bằng `Decimal` trước khi cho duyệt hoặc xuất Dataset.
- Bắt buộc đủ 4 trạng thái: Đang tải (Skeleton), Trống (EmptyState kèm 1 hành động), Lỗi (giữ dữ liệu cũ và nút Thử lại), Có dữ liệu.
- Giữ mật độ gọn trên màn hình 1440x900 và 1366x768, không cuộn toàn trang, hỗ trợ Sáng/Tối.

## 4. Phân quyền, Audit và kiểm chứng
- Kiểm tra magic bytes, giới hạn số trang PDF/dung lượng tệp chống zip/decompression bomb trước khi render ảnh.
- Khóa sửa nội dung chứng từ khi đang Chờ duyệt hoặc Đã duyệt ở cả Service lẫn UI (`SEC-001`).
- Kiểm quyền server-side ở tầng Service, trả hợp đồng kết quả có mã lỗi chuẩn và ghi Audit Log cùng transaction.
- Viết unit test cho nhánh nghiệp vụ/RBAC và kiểm thử E2E bấm đủ 100% thao tác trên màn hình.

## Cảnh báo Lỗi Nghiệp vụ và Biên dữ liệu

1. **[HIGH] Tin tuyệt đối kết quả bóc tách LLM/OCR mà không kiểm tra cân đối tổng tiền**: OCR dễ đọc nhầm dấu chấm và dấu phẩy thập phân hoặc bỏ sót 1 dòng hàng hóa. (Phòng tránh: Chạy kiểm tra chéo tổng tiền các dòng so với tiền hàng + thuế VAT trên Header bằng Decimal và tô nổi sai lệch.)
2. **[HIGH] Nạp trùng cùng một file hóa đơn qua kênh Auto-Ingest nhiều lần**: Tạo chứng từ trùng trong danh sách chờ duyệt và nhân đôi doanh số/chi phí. (Phòng tránh: Tính mã băm SHA-256 tệp gốc và cảnh báo hoặc chặn nạp trùng theo `(DOC_TYPE, FILE_SHA256)`.)

## Cảnh báo Lỗi Kỹ thuật và UI/UX

1. **[HIGH] Chạy OCR hoặc gọi Ollama đồng bộ trong callback giao diện không có tiến trình**: Tác vụ kéo dài 5-30 giây làm người dùng tưởng treo trang (`UI-013`). (Phòng tránh: Hiển thị tiến trình tức thì, xử lý bất đồng bộ qua Worker hoặc luồng tách biệt có timeout rõ ràng.)
2. **[MEDIUM] Dùng Alert trạng thái thừa và tách nút duyệt xuống hàng thứ 2 làm hẹp khung xem ảnh chứng từ**: Trên 1366x768 bị mất diện tích đối chiếu hóa đơn (`UI-014`). (Phòng tránh: Gom toàn bộ hành động lên 1 hàng toolbar ngăn bằng dấu `|` và giữ vùng cuộn độc lập bằng `minmax(0, 1fr)` (`UI-010`).)
