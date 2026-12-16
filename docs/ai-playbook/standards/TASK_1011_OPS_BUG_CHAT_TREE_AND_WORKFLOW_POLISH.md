# 1011-ops-bug-chat-tree-and-workflow-polish — Nâng cấp Chat trao đổi kèm File, Cây Cha–Con & Rollup %, Slider Tiến độ, Triage đầy đủ & Tự hoàn tất

- Mã: `TASK_1011_OPS_BUG_CHAT_TREE_AND_WORKFLOW_POLISH`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-12 - Giai đoạn: GĐ5 — Tinh chỉnh UX & Nghiệp vụ `/ops-incidents` - Phụ thuộc: 1005, 1006, 1007, 1008 - Nhánh git: `feat/1011-ops-bug-chat-tree-and-workflow-polish` Hoàn thiện trải nghiệm vận hành tại `/ops-incidents` theo phản hồi thực tế: 1. Tách **Chat trao đổi** thành mục/tab riêng đầy đủ tính năng trên `RECON_SUPPORT_COMMENT` (reply trích dẫn, upload file/ảnh đính kèm, sửa/xóa mềm, tìm kiếm; **im lặng không bắn toast notif

# 1011-ops-bug-chat-tree-and-workflow-polish — Nâng cấp Chat trao đổi kèm File, Cây Cha–Con & Rollup %, Slider Tiến độ, Triage đầy đủ & Tự hoàn tất

- Ngày tạo: 2026-12-12
- Giai đoạn: GĐ5 — Tinh chỉnh UX & Nghiệp vụ `/ops-incidents`
- Phụ thuộc: 1005, 1006, 1007, 1008
- Nhánh git: `feat/1011-ops-bug-chat-tree-and-workflow-polish`

## Mục tiêu
Hoàn thiện trải nghiệm vận hành tại `/ops-incidents` theo phản hồi thực tế:
1. Tách **Chat trao đổi** thành mục/tab riêng đầy đủ tính năng trên `RECON_SUPPORT_COMMENT` (reply trích dẫn, upload file/ảnh đính kèm, sửa/xóa mềm, tìm kiếm; **im lặng không bắn toast notification khi Enter gửi hoặc upload file**).
2. Mở rộng đầy đủ **Ngày bắt đầu, Hạn kết thúc, Người nhận xử lý, Người duyệt, Người phối hợp** cho cả Bug End-user (`USER_REPORT`) và Nhật ký lỗi (`FROM_EVENT_LOG`). Nếu `Người nhận == Người duyệt` (do người giao chỉ định) thì người nhận có thể tự chuyển thẳng sang Hoàn tất (`VERIFIED`); ngược lại vẫn bắt buộc qua bước `Chờ duyệt`.
3. Đổi `% tiến độ` từ tăng/giảm số sang **thanh kéo `dmc.Slider` 0–100%** (tự khóa khi cha đang có việc con).
4. **Cây Cha–Con** trên cả danh sách bên trái & chế độ Bảng: chỉ liệt kê việc cha ở cấp gốc, việc con lồng thụt cấp vào trong (có dấu hiệu phân biệt, bấm xem chi tiết bình thường); **% tiến độ cha = trung bình cộng % các việc con còn hiệu lực** (loại `CANCELLED`).
5. **Khóa sửa khi hoàn thành & Cascade Hủy**: việc đã hoàn tất/đóng/hủy không được sửa; **hủy việc cha → hủy luôn các việc con chưa hoàn thành và khóa sửa**; **hủy việc con → không ảnh hưởng trạng thái cha, chỉ tính lại % cha**.

## Ngoài phạm vi
- Không chuyển dữ liệu chat phiếu sang bảng `RECON_CHAT_MESSAGE` của module `/chat`.

## Thiết kế
- `designs/tokens.json`, `app/ui/components/ops_ticket_view.py`, `app/ui/pages/ops_incidents.py`, `app/engine/bug_workflow.py`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/ui/pages/chat.py` (reply trích dẫn, đính kèm ảnh/file, sửa/xóa mềm), `app/services/ops_incident.py`, `app/engine/bug_workflow.py`.
- **So sánh ưu / nhược điểm**:

| Phương án | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Gắn phòng `RECON_CHAT_ROOM` cho từng phiếu** | Có sẵn SSE realtime & reaction của `/chat`. | Kéo phụ thuộc phòng chat và trộn thông báo `/chat` với phiếu bug. | Không dùng theo chốt người dùng. |
| **Mở rộng `RECON_SUPPORT_COMMENT` + `RECON_SUPPORT_ATTACHMENT`** | Nhẹ, gắn trực tiếp ACL phiếu, không sinh thông báo thừa khi Enter/Upload. | Tự bổ sung 3 cột (`REPLY_TO_COMMENT_ID`, `IS_DELETED`, `ATTACHMENT_ID`). | **Chọn**: giữ `RECON_SUPPORT_COMMENT`, thêm reply/delete mềm/file đính kèm + im lặng khi gửi. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - Hàm thuần `compute_parent_progress_from_children(children)` & cây cha-con dùng chung cho cả danh sách Master List và Table View.

## Quyết định kiến trúc
1. Giữ trên `RECON_SUPPORT_COMMENT` (thêm 3 cột qua Alembic `0046`), upload file lưu qua `RECON_SUPPORT_ATTACHMENT` (cùng rule an toàn đường dẫn & `nosniff`), im lặng không bắn notification khi gửi tin/upload file trong chat phiếu.
2. Cho phép tự hoàn tất (`IN_PROGRESS -> VERIFIED`) chỉ khi `ASSIGNEE_USER_ID == APPROVER_USER_ID` trên phiếu đó; nếu khác nhau vẫn giữ chốt `OPS_SELF_APPROVAL_FORBIDDEN`.
3. Phân trang chế độ Bảng đếm theo **phiếu cha gốc** (`PARENT_TICKET_ID IS NULL` hoặc không có cha trong kết quả) để không bao giờ xé lẻ cha và con qua 2 trang.

## Các bước
### Bước 1 — Migration `0046`, Engine Rollup % / Self-Approve / Cascade Cancel & Repo Tree (TDD)
- Làm: Thêm 3 cột vào `RECON_SUPPORT_COMMENT` (`metadata.py` + `0046_ops_comment_chat_ext.py`), `schema-introspect`; cập nhật `bug_workflow.py`, `ops_incident_repo.py`, `ops_incident.py`.
- Test: `tests/unit/test_bug_workflow_polish.py` + `test_schema_inspector.py` + `test_schema_drift.py` + `test_page_data_model.py`.

### Bước 2 — Giao diện Chat nâng cao, Slider %, Form Triage đầy đủ, Cây Cha-Con & E2E (TDD)
- Làm: Cập nhật `ops_ticket_view.py`, `ops_incidents.py`, `my_incidents.py`, `custom.css`.
- Test: `tests/e2e/test_ops_incidents_e2e.py` (bổ sung kiểm tra toàn bộ 5 yêu cầu), `typecheck`, `lint`, `security-check`, `memory-check`, `test_ui_hygiene_guards.py`, `test_dark_mode73.py`.

## Chấp nhận khi
- [ ] Chat phiếu là tab riêng hỗ trợ reply, upload file/ảnh, sửa/xóa mềm, Enter/upload không bắn toast thừa.
- [ ] Bug End-user & Event Log sửa đủ ngày bắt đầu/kết thúc, người nhận, người duyệt, người phối hợp; `Assignee == Approver` tự hoàn tất được.
- [ ] `% tiến độ` dùng `dmc.Slider` 0–100%, khóa khi cha có việc con; % cha = trung bình cộng % con active.
- [ ] List & Table lồng việc con thụt cấp dưới cha; Hủy cha cascade hủy con chưa xong & khóa sửa; Hủy con chỉ tính lại % cha.
- [ ] Pass `db-migrate`, `schema-introspect --check`, Data Model tests, `typecheck`, `lint`, `security-check`, `memory-check`, `test_dark_mode73.py` và E2E.

### Data Model Impact
- [x] Bổ sung 3 cột vào `RECON_SUPPORT_COMMENT` (`REPLY_TO_COMMENT_ID`, `IS_DELETED`, `ATTACHMENT_ID`) qua Alembic revision `0046_ops_comment_chat_ext.py` + regenerate `schema-manifest.json` & `schema-history.json`.
