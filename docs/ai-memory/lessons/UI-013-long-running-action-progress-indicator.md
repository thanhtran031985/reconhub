---
id: UI-013
title: Mọi tác vụ xử lý lâu (upload, OCR, xử lý ảnh, export, đồng bộ) phải có Progress bar hoặc Spinner phản hồi tức thì
status: active
severity: high

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
    - app/ui/assets/*.js
    - tests/e2e/**
  symbols:
    - handle_ocr_upload
    - handle_doc_review_actions
    - dcc.Upload
    - dmc.Progress
    - dmc.LoadingOverlay
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - dash
  - dash-mantine-components
  - javascript
  - playwright

error_signatures:
  - no loading spinner or progress bar during file upload or image OCR processing
  - user clicks Open in file picker and UI looks frozen with zero feedback
  - long-running server callback runs silently without disabling duplicate submit

root_cause_categories:
  - missing-immediate-loading-feedback-on-heavy-server-callback
  - missing-progress-banner-or-loading-overlay-for-upload-and-image-processing

provenance:
  source_type: user-feedback
  source_ref: 128-ocr-document-studio
  discovered_in_branch: feat/128-ocr-document-studio
  discovered_in_commit: 33cfb80
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/ui/pages/ocr_documents.py
  - type: code
    ref: app/ui/assets/ocr_documents.js
  - type: test
    ref: tests/e2e/test_ocr_documents_e2e.py

validity:
  last_verified_date: "2026-12-09"
  last_verified_branch: feat/128-ocr-document-studio
  last_verified_commit: 33cfb80
  expires_after_days: 180
  revalidate_when:
    - app/ui/pages/ocr_documents.py
    - app/ui/assets/ocr_documents.js
    - tests/e2e/test_ocr_documents_e2e.py

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 1
  failed_application_count: 0
  last_retrieved: "2026-12-09"
  last_applied: "2026-12-09"
  last_result: applied_in_ocr_document_studio_upload_and_reprocess

automation:
  regression_guard: tests/e2e/test_ocr_documents_e2e.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-011
    - UI-012
  quarantine_reason: null
---

# UI-013: Mọi tác vụ xử lý lâu (upload, OCR, xử lý ảnh, export, đồng bộ) phải có Progress bar hoặc Spinner phản hồi tức thì

## Context
Áp dụng cho mọi màn hình Dash + `dash-mantine-components` có thao tác xử lý kéo dài trên server hoặc xử lý tệp/hình ảnh (tải tệp qua `dcc.Upload`, quét OCR/RapidOCR ảnh & PDF scan, chạy trích xuất AI/LLM, xuất báo cáo lớn, đồng bộ schema hoặc gọi API tích hợp).

## Symptoms
- Người dùng bấm chọn tệp và nhấn Open trong hộp thoại tải lên (hoặc bấm Quét lại ảnh/PDF scan), backend xử lý mất 2–15 giây nhưng giao diện không hiển thị bất kỳ Progress bar hay Loading spinner nào.
- Người dùng tưởng ứng dụng bị treo và bấm lặp nhiều lần gây gửi trùng request.

## Root Cause
Callback server xử lý nặng (đọc PDF, tiền xử lý OpenCV, chạy RapidOCR ONNX hoặc gọi LLM) chạy đồng bộ không gắn thanh `dmc.Progress` / `dmc.LoadingOverlay` / `dcc.Loading` kích hoạt ngay tại thời điểm người dùng chọn tệp hoặc bấm nút.

## Permanent Fix
1. **Hiển thị Progress bar hoặc Loading spinner tức thì**:
   - Gắn thanh `dmc.Progress(animated=True)` kèm thông điệp trạng thái rõ ràng hoặc `dmc.LoadingOverlay` cho mọi `dcc.Upload` và nút xử lý nặng (upload chứng từ, quét lại/xử lý ảnh, xuất dữ liệu, đồng bộ).
   - Kích hoạt chỉ báo ngay ở clientside khi chọn tệp hoặc bấm nút (`ocr-upload-files`, `ocr-btn-reprocess-doc`), đồng thời khóa nút tránh bấm lặp.
2. **Tự tắt sạch & không kẹt spinner**:
   - Khi callback server hoàn tất (cả nhánh thành công lẫn lỗi), bắt buộc ẩn thanh tiến trình/spinner và hiển thị Toast kết quả rõ ràng.

## Prevention Checklist
- [ ] Mọi `dcc.Upload` và nút xử lý tệp/ảnh/OCR/AI đều gắn thanh `dmc.Progress` hoặc `LoadingOverlay` có nhãn trạng thái tiếng Việt có dấu.
- [ ] Chỉ báo tiến trình bật tức thì khi chọn tệp/bấm nút và tắt sạch ở cả nhánh thành công lẫn lỗi.
- [ ] Test unit và E2E xác minh thành phần tiến trình có mặt trong layout và tự ẩn hoàn toàn sau khi callback hoàn tất.

## Verification
- Kiểm thử thực tế trên `/ocr-documents`: chọn tệp PDF scan/ảnh bấm Open -> thanh tiến trình `ocr-processing-bar` hiển thị ngay lập tức trong lúc RapidOCR xử lý và tự ẩn khi bảng kết quả cập nhật.
- Chạy `uv run pytest tests/unit/test_page_ocr_documents.py tests/e2e/test_ocr_documents_e2e.py -q` xanh.

## Regression Guard
- `tests/unit/test_page_ocr_documents.py`: kiểm tra sự tồn tại của thanh tiến trình xử lý (`ocr-processing-bar`) và callback bật/tắt trạng thái xử lý.
- `tests/e2e/test_ocr_documents_e2e.py`: kiểm tra sau mọi action upload/reprocess thanh tiến trình tự ẩn sạch và không còn `.dash-spinner` kẹt.

## Applicability
Áp dụng cho mọi page Dash trong `app/ui/pages/` và component trong `app/ui/components/` có upload file, xử lý ảnh/OCR, chạy đối soát/báo cáo hoặc gọi dịch vụ bên ngoài kéo dài trên 300 ms.
