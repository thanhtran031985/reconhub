# 1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links — Phân quyền dữ liệu OCR theo user, Log Notification trong Track Log Workflow & Link click được trong Chat nội bộ

- Mã: `TASK_1002_OCR_ROW_AUTH_WORKFLOW_NOTIF_TRACKLOG_AND_CHAT_LINKS`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-11 - Giai đoạn: GĐ5 — Nâng cấp Bảo mật Dữ liệu, Minh bạch Quy trình & Trải nghiệm Điều hướng - Phụ thuộc: 128, 130, 131, 132, 133 - Nhánh git: `feat/1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links` Hoàn thiện 3 hạng mục liên thông trên phân hệ OCR, Approval Workflow, Notification và Chat nội bộ:

# 1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links — Phân quyền dữ liệu OCR theo user, Log Notification trong Track Log Workflow & Link click được trong Chat nội bộ

- Ngày tạo: 2026-12-11
- Giai đoạn: GĐ5 — Nâng cấp Bảo mật Dữ liệu, Minh bạch Quy trình & Trải nghiệm Điều hướng
- Phụ thuộc: 128, 130, 131, 132, 133
- Nhánh git: `feat/1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links`

## Mục tiêu
Hoàn thiện 3 hạng mục liên thông trên phân hệ OCR, Approval Workflow, Notification và Chat nội bộ:

1. **Phân quyền dữ liệu chứng từ `/ocr-documents` theo user (Row-level Authorization)**:
   - Kiểm tra quyền sở hữu (`CREATED_BY`) hoặc người duyệt / người được ủy quyền còn hiệu lực liên quan tới quy trình duyệt của chứng từ cho: `list_ocr_docs`, `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel` (`app/services/ocr_studio.py`) và các route tải tệp `/download/ocr-doc/<int:doc_id>`, `/download/ocr-export/<int:doc_id>` (`app/routes/file_routes.py`).
   - Vai trò `ADMIN` được phép xem và thao tác tất cả; người dùng không có quyền trên bản ghi bị chặn ngay ở tầng service/route (`403` / `FORBIDDEN`), không lộ dữ liệu của người khác qua API hay URL tải trực tiếp.

2. **Bổ sung thông tin gửi Notification đa kênh vào Track Log của Approval Workflow**:
   - Khi `_dispatch_multi_channel_notifications` (`app/services/approval_workflow.py`) phát thông báo qua các kênh (`IN_APP`, `EMAIL`, `CHAT`), lưu vết kết quả gửi (kênh gửi, người nhận, trạng thái thành công/lỗi, chi tiết lỗi nếu có, thời điểm) gắn với bước/vòng phê duyệt tương ứng.
   - Hiển thị rõ trong `track_log` trên modal Quy trình phê duyệt & Track Log (`/ocr-documents`, `/approval-workflows`) để người trình/người duyệt theo dõi minh bạch đã thông báo tới ai qua kênh nào.

3. **Cho phép click link an toàn trong Chat nội bộ (`/chat`)**:
   - Parse an toàn đường dẫn nội bộ (bắt đầu bằng `/`, ví dụ `/ocr-documents?doc_id=...`, `/approval-workflows`) hoặc URL `http(s)://` trong `app/ui/assets/chat.js`.
   - Render link bằng `document.createElement("a")` + `textContent` (tuyệt đối không dùng `innerHTML`, chặn giao thức nguy hiểm như `javascript:`, `data:`), cho phép bấm nhảy thẳng sang màn hình chứng từ hoặc mục liên quan.

## Phạm vi
- `app/services/ocr_studio.py`, `app/repo/` (truy vấn điều kiện row-level & người duyệt/ủy quyền liên quan `RECON_OCR_DOC` / `RECON_APPROVAL_*`), `app/routes/file_routes.py`.
- `app/services/approval_workflow.py`, `app/repo/approval_repo.py` (và schema/migration nếu cần lưu bảng/cột log gửi notification cho Track Log — tuân thủ quy tắc Data Model Explorer Task 31 nếu đổi DB schema), `app/ui/pages/` modal Track Log.
- `app/ui/assets/chat.js` (và `app/ui/assets/custom.css` nếu cần style link sạch theo token).
- `tests/unit/`, `tests/e2e/` tương ứng cho OCR, Approval Workflow và Chat.

## Ngoài phạm vi
- Không thay đổi logic bóc tách OCR hay luật phê duyệt cốt lõi ngoài phạm vi phân quyền dòng dữ liệu và log notification.
- Không mở rộng Chat sang đính kèm file mới hoặc WebSocket.

## Thiết kế
- `designs/tokens.json`, `designs/reference/preview-fluent.html`, `.agents/rules/ui-dash.md`, `.agents/rules/security.md`.

## Spec liên quan
- `docs/specs/02_security_rbac.md`, `docs/specs/06_audit_notifications.md`, `docs/PRD.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `app/services/approval_workflow.py` (`get_approval_entity_adapter`, `can_user_act_on_step` / delegation check, `track_log`) và `app/services/notification.py` (`notify_user`): tái sử dụng trực tiếp nguồn dữ liệu người duyệt/ủy quyền và chuẩn trạng thái thông báo.
  - `app/routes/file_routes.py` (`@login_required` + kiểm quyền trước `send_file`): dùng lại pattern kiểm quyền tải tệp.
  - `app/ui/assets/chat.js` & `app/engine/kb_cross_ai_exporter.py`: dùng `document.createElement` + `textContent` chống XSS.
- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **AWS IAM / PostgreSQL RLS vs Service-Layer Predicate** | Tách quyền xem dòng dữ liệu tập trung tại một predicate/helper duy nhất, dùng chung cho cả `list`, `detail`, `update`, `export` và `download` route. | Nếu phân quyền rải rác từng hàm sẽ dễ bỏ sót route tải file trực tiếp. | Tách 1 helper dùng chung `assert_ocr_doc_access(conn, ctx, doc)` + SQL filter predicate ở repo cho `list_ocr_docs`, tái sử dụng ở cả `ocr_studio.py` và `file_routes.py`. |
| **ServiceNow / Jira Activity Stream (Notification Audit in Timeline)** | Gộp sự kiện nghiệp vụ (trình/duyệt) và nhật ký phát thông báo đa kênh (`IN_APP`, `EMAIL`, `CHAT`) trên cùng timeline để truy vết lỗi gửi mail/chat ngay tại chỗ. | Gây chậm giao dịch chính nếu gọi SMTP/Chat trước khi commit. | Giữ nguyên phát thông báo **sau commit** (`DB-002`), ghi kết quả gửi vào log sau commit hoặc `RECON_APPROVAL_EVENT` / `RECON_NOTIFICATION_DELIVERY` rồi nối vào `track_log`. |
| **Slack / MS Teams Safe Linkifier** | Chỉ biến đổi chuỗi bắt đầu bằng `/` hoặc `http(s)://` bằng DOM API thuần, cắt dấu câu cuối câu (`.`, `,`, `)`) chính xác. | Dùng regex thay chuỗi thô với `innerHTML` dễ dính XSS. | Parse token bằng regex an toàn + tạo `<a href=...>` bằng `document.createElement("a")` & `textContent`, chỉ chấp nhận `/` (không `//`) hoặc `http://`/`https://`. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung cho module khác**:
    - Helper kiểm quyền row-level cho đối tượng gắn quy trình phê duyệt (`owner OR assigned approver OR active delegate OR ADMIN`) có thể tái sử dụng cho `ISSUE` hoặc các entity duyệt khác.
    - Helper JS `appendTextWithSafeLinks(container, text)` tách riêng trong `chat.js` để tái sử dụng cho mọi vùng hiển thị tin nhắn/preview.
  - **Điểm buộc hardcode (nếu có) & lý do**:
    - Whitelist protocol an toàn (`http:`, `https:`, đường dẫn nội bộ `/`) là quy tắc bảo mật cố định chống XSS (`javascript:`, `data:`).

## Quyết định kiến trúc
- Tách hàm kiểm quyền dòng dữ liệu chứng từ OCR dùng chung giữa service và Flask download route; tuân thủ `DB-002` (không giữ write transaction khi gửi mail/chat ngoài DB) và `E2E-001` khi kiểm thử UI.

## Các bước
### Bước 1 — Phân quyền dữ liệu `/ocr-documents` theo user (Service, Repo & Download Routes)
- Làm: Thêm filter row-level cho `list_ocr_docs` và guard dùng chung cho `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel`, `/download/ocr-doc/<id>`, `/download/ocr-export/<id>`.
- Test viết trước: Unit test phân quyền cho `ADMIN`, chủ sở hữu `CREATED_BY`, người duyệt/ủy quyền hợp lệ, và user khác bị chặn `403`/`FORBIDDEN`.
- Kiểm tra: `uv run pytest tests/unit/test_ocr_*.py -q` → xanh.

### Bước 2 — Bổ sung log gửi Notification đa kênh vào Track Log Approval Workflow
- Làm: Ghi nhận kết quả gửi từng kênh (`IN_APP`, `EMAIL`, `CHAT`: kênh, người nhận, trạng thái thành công/lỗi, thời điểm) sau khi dispatch và hiển thị trong `track_log` trên UI modal Track Log.
- Test viết trước: Unit test dispatch thành công/lỗi cả 3 kênh và xuất hiện đúng trong `track_log`.
- Kiểm tra: `uv run pytest tests/unit/test_approval_*.py -q` → xanh.

### Bước 3 — Parse & render link click được an toàn trong Chat nội bộ (`chat.js`)
- Làm: Cập nhật `app/ui/assets/chat.js` parse đường dẫn nội bộ (`/path...`, chặn `//`) và `http(s)://...` bằng `document.createElement("a")` + `textContent` (0 `innerHTML`), nhảy thẳng tới chứng từ/màn hình liên quan.
- Test viết trước: Unit/Playwright test gửi link `/ocr-documents?doc_id=1` và `javascript:alert(1)` -> link nội bộ bấm điều hướng đúng, payload XSS không render thành thẻ `<a>`.
- Kiểm tra: `node --check app/ui/assets/chat.js` và test liên quan → xanh.

### Bước 4 — Kiểm thử E2E & Ponytail Closeout Gate
- Làm: Chạy E2E kiểm chứng đủ 3 luồng + scroll 2D (`E2E-001`), `mypy`, `ruff`, `security-check`, `schema-introspect --check`, `memory-check` và `ponytail-review` đạt `Verdict: Ship.`.
- Kiểm tra: toàn bộ gates xanh 100%.

## Chấp nhận khi
- [ ] `list_ocr_docs`, `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel`, `/download/ocr-doc/*`, `/download/ocr-export/*` kiểm quyền đúng `ADMIN` / `CREATED_BY` / người duyệt & ủy quyền liên quan.
- [ ] Track Log của Approval Workflow hiển thị đủ thông tin gửi notification đa kênh (`IN_APP`, `EMAIL`, `CHAT`: kênh, người nhận, trạng thái, thời điểm).
- [ ] Link nội bộ (`/`) và `http(s)://` trong `/chat` click chuyển trang được, an toàn XSS (0 `innerHTML`, chặn `javascript:`/`data:`).
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, unit & E2E liên quan xanh; `ponytail-review` đạt `Verdict: Ship.`.

### Data Model Impact
- [ ] Xác định trong `plan.md` khi triển khai Bước 2 (nếu bổ sung bảng/cột DB phải tạo Alembic revision SQLite + Oracle và chạy `uv run poe schema-introspect`).

## Câu hỏi mở
- _Không có._
