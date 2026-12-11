# Quyết định kỹ thuật — 130-ocr-auto-ingest-hub

## Đã chốt khi tạo task (2026-12-09)
1. **Đích dữ liệu sau khi OCR & Duyệt**:
   - Mọi chứng từ nạp từ 3 kênh (Watch Folder, Web API, Web UI) được OCR tự động và lưu vào chứng từ nội bộ (`RECON_OCR_DOC` + `RECON_OCR_LINE`).
   - Khi người dùng bấm **Duyệt (`APPROVED`)** trên màn hình `/ocr-documents`, hệ thống tự động phát sự kiện **`OCR_DOC_APPROVED`** vào **Outbound Webhook Outbox** trong cùng transaction (tái sử dụng 100% Universal Outbound Webhook Bus + Visual JSON Payload Mapper để đẩy sang ERP / phần mềm kế toán đích).
2. **Duyệt thủ công 100%**:
   - Không có chế độ tự động duyệt (`AUTO_APPROVE`); mọi chứng từ đều qua người dùng kiểm tra Side-by-Side và bấm **Duyệt** thủ công.
3. **Watch Folder đa nền tảng trên máy chủ (Windows hoặc Linux tùy server)**:
   - Dùng 100% `pathlib.Path`, khóa chặt đường dẫn bên trong thư mục gốc cấu hình `RECON_OCR_WATCH_ROOT` (chống path traversal & symlink escape).
   - Không tự xóa vĩnh viễn tệp gốc (chỉ copy vào `storage/ocr/` và chuyển file gốc sang subfolder `processed/` hoặc `failed/` theo Spec 04).

## Quy ước cố định & xử lý trong quá trình triển khai
- Tên 2 thư mục đích lưu trữ `processed` và `failed` bên trong thư mục watch (tránh vòng lặp tự quét lại file đã xử lý) và tiền tố REST `/api/v1/ocr/ingest/<channel_code>`.
- Khi xóa `RECON_OCR_INGEST_CHANNEL`, gỡ liên kết `RECON_OCR_BATCH.CHANNEL_ID = NULL` trong cùng transaction để giữ toàn vẹn lịch sử chứng từ đã quét (tương tự cơ chế `delete_provider` cũng gỡ `RECON_OCR_INGEST_CHANNEL.PROVIDER_ID = NULL`).
- Trong `populate_channel_form` (Dash UI), bổ sung fallback tra cứu trực tiếp `get_ocr_ingest_channel(ctx, selected_id)` khi `ocr-channels-store` chưa kịp đồng bộ ngay lượt tạo mới, loại bỏ hoàn toàn race condition reset loại kênh.

## Câu hỏi còn mở
- Không có.

- **2026-12-11 (Cập nhật chéo từ Task 1002)**: Áp dụng phân quyền dòng dữ liệu chứng từ OCR theo user (`CREATED_BY` / người duyệt & ủy quyền / `ADMIN`) trên `list_ocr_docs`, `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel` và route download.
