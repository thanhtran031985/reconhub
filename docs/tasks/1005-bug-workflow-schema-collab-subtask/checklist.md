# Checklist kiểm thử — 1005-bug-workflow-schema-collab-subtask

Mục đích: Ghi nhận và cập nhật danh sách test case cho task mở rộng schema luồng Bug (Giai đoạn 1).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Compile DDL SQLite & Oracle cho cột mới ở `RECON_SUPPORT_TICKET` và các bảng `RECON_SUPPORT_COLLAB`, `RECON_SUPPORT_CHECKLIST`, `RECON_SUPPORT_EXT_REQ`, `RECON_SUPPORT_EVENT` | Compile sạch 0 lỗi dialect | ✅ |
| **TC-FN-02** | Alembic roundtrip `upgrade -> downgrade -> upgrade` trên DB có sẵn dữ liệu phiếu Task 1004 | Dữ liệu cũ giữ nguyên (`TICKET_KIND='BUG'`), 0 lỗi migration | ✅ |
| **TC-FN-03** | Pydantic validation cho `OpsTicketCreateDTO`, `OpsExtensionRequestDTO` (`due >= start`, `progress 0..100`) | Chặn đúng payload sai | ✅ |
| **TC-FN-04** | `uv run poe schema-introspect --check` & kiểm tra live drift | 0 schema drift | ✅ |

---

## 2. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run pytest tests/unit/test_bug_workflow_schema.py tests/unit/test_schema_inspector.py tests/unit/test_page_data_model.py` | Toàn bộ pass | ✅ |
| **TC-SEC-01** | `uv run poe security-check` | 6/6 đạt | ✅ |
