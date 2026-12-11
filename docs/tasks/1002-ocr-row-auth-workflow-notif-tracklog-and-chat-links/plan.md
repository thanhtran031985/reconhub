# Implementation Plan — 1002-ocr-row-auth-workflow-notif-tracklog-and-chat-links

## 1. Đối chiếu Benchmark 2 chiều & Bài học áp dụng
- **Nội bộ codebase**:
  - `app/services/ocr_studio.py` (`list_ocr_docs`, `get_ocr_doc_detail`, `update_ocr_doc_review`, `export_ocr_doc_excel`) và `app/routes/file_routes.py` (`/download/ocr-doc/<id>`, `/download/ocr-export/<id>`).
  - `app/services/approval_workflow.py` (`_dispatch_multi_channel_notifications`, `build_entity_approval_timeline_in_conn`, `track_log`) và `app/services/perm.py` (`is_admin`).
  - `app/ui/assets/chat.js` (render tin nhắn bằng `document.createElement` + `textContent`).
- **Bài học áp dụng**: `DB-002` (Alembic SQLite/Oracle + post-commit notification write), `SEC-001` (kiểm quyền server-side tại cả service lẫn download route), `E2E-001` / `UI-010` / `UI-015` / Task 31 (`schema-introspect` sau migration).

## 2. Kiểm soát `ponytail-review`
- Dùng chung helper `assert_ocr_doc_access` cho detail/update/export/download và batch predicate trong `list_ocr_docs` (0 query N+1).
- Ghi `RECON_APPROVAL_NOTIF_LOG` trong transaction ngắn sau commit để không giữ lock khi gọi SMTP.
- Zero `innerHTML` trong `app/ui/assets/chat.js`, chỉ whitelist `/` (không `//`) và `http(s)://`.

## 3. Các bước triển khai song song
1. **Bước 1**: Phân quyền dòng dữ liệu `/ocr-documents` theo `CREATED_BY` / người duyệt & ủy quyền / `ADMIN`.
2. **Bước 2**: Bổ sung bảng `RECON_APPROVAL_NOTIF_LOG` (Alembic `0040` + `schema-introspect`), log gửi `IN_APP`/`EMAIL`/`CHAT` vào `track_log` & UI modal Track Log.
3. **Bước 3**: Parse & render link click được an toàn trong `app/ui/assets/chat.js` + CSS token.
4. **Bước 4**: Regression + E2E + cập nhật chéo tài liệu các task liên quan (`128`, `130`, `131`, `132`, `133`) + `ponytail-review` (`Verdict: Ship.`).
