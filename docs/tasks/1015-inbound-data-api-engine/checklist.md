# Checklist kiểm thử — 1015-inbound-data-api-engine

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Gửi `POST /api/v1/ingest/{api_code}` hợp lệ (chế độ `SYNC`, `HMAC_SHA256`/`BEARER`/`API_KEY`/`OAUTH2_CLIENT_CREDENTIALS`) | Trả `200 OK` kèm thống kê `inserted`/`updated`/`deleted`; bản ghi được lưu chính xác vào `RECON_DS_*` và ghi `RECON_INBOUND_API_LOG` | ✅ |
| **TC-FN-02** | Trùng `Idempotency-Key` trên cùng API | Không ghi trùng dữ liệu; trả lại kết quả idempotent hiện hữu (`duplicate: true`) | ✅ |
| **TC-FN-03** | Validate Payload động (Field + Lookup + Conditional + Cross-field Decimal + Referential `exists_in`) | Payload sai trả ngay `422 Unprocessable Entity` kèm danh sách lỗi chính xác từng `path`/`row_index`/`rule_code`/`message` và không ghi dữ liệu rác | ✅ |
| **TC-FN-04** | Action-driven DML (`INSERT`, `UPDATE` bán phần, `UPSERT`, `SOFT_DELETE`, `HARD_DELETE`) theo field payload và HTTP Method | Thực thi đúng thao tác theo cấu hình; `SOFT_DELETE` cập nhật `__IS_DELETED='Y'`, `__DELETED_AT` mà không mất bản ghi lịch sử; partial `UPDATE` giữ nguyên cột không ánh xạ | ✅ |
| **TC-FN-05** | Ghi đa bảng Cha–Con nguyên tử (Header `O2C_ORDER` + `lines[*]` `O2C_ORDER_LINE`) | Thành công ghi đủ Cha + Con kế thừa khóa cha; lỗi dòng Con -> rollback cả Cha lẫn Con; xóa Cha -> xóa mềm Con không chèn lại | ✅ |
| **TC-FN-06** | Chống ghi đè out-of-order (`EVENT_VERSION` / `SOURCE_UPDATED_AT`) | Gói tin version cũ hơn bị bỏ qua cả Cha lẫn Con (`skipped_stale`), không ghi đè dữ liệu mới hơn | ✅ |
| **TC-FN-07** | Chế độ `ASYNC` (`202 Accepted`) + Worker + Post-Action + Retry/DLQ + Replay | Trả `202` nhanh, `RelayWorker` claim & xử lý bất đồng bộ, phát sự kiện `INBOUND_API_APPLIED`/`INBOUND_API_FAILED`, DLQ & khôi phục lock treo, Replay sạch không race | ✅ |
| **TC-FN-08** | Dry-run Simulator (`dry_run_inbound_api`) | Trả kết quả validate + dự báo chính xác `INSERT/UPDATE/DELETE/SKIPPED_STALE` (kể cả số dòng con `REPLACE_BY_PARENT_KEY`) mà không thay đổi DB | ✅ |
| **TC-FN-09** | Trọn luồng Order-to-Cash (`Order` → `Shipment` → `Invoice` → `Payment`) hoàn toàn bằng cấu hình | Chạy thông suốt 4 endpoint chỉ từ cấu hình DB (0 dòng code nghiệp vụ riêng) | ✅ |
| **TC-FN-10** | Tương thích SQLite (WAL) ↔ Oracle & Data Model Explorer | Migration `upgrade → downgrade → upgrade` xanh, bỏ `ON DELETE RESTRICT`, `schema-introspect --check` drift = 0, `test_page_data_model.py` (72/72) xanh | ✅ |

---

## 2. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff (`All checks passed!`) | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (`Success: no issues found in 332 source files`) | ✅ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Manifest Data Model đồng bộ, drift = 0 | ✅ |
| **TC-REG-04** | `uv run pytest` (unit + integration + data model + relay + dataset) | Toàn bộ bộ test xanh (không hồi quy Dataset/Integration/Relay/Data Model) | ✅ |

---

## 3. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 vi phạm) | ✅ |
| **TC-SEC-02** | Chặn ghi/xóa ngoài `RECON_DS_*` & chặn khóa nghiệp vụ rỗng | Từ chối tạo Target trỏ bảng lõi (`RECON_USER`, `RECON_AUDIT_LOG`...); từ chối `UPDATE`/`DELETE` khi thiếu hoặc rỗng `BUSINESS_KEY` | ✅ |
| **TC-SEC-03** | Chống RCE, OAuth2 JWT hardening, Path traversal & Payload OOM (`413`) | Bộ Validation Rules không dùng `eval()`, chặn AST lạ; OAuth2 JWT chặn expired/wrong-aud/tampered/`alg=none` + HMAC-keyed `sfp` thu hồi ngay khi xoay khóa; vượt `MAX_PAYLOAD_BYTES` trả `413`; malformed `>256KB` không rò file mồ côi; chặn path traversal | ✅ |
| **TC-SEC-04** | RBAC, `SEC-001`, Optimistic Lock & Che bí mật | Viewer/Operator bị chặn; cấu hình `IS_ACTIVE='Y'` bị khóa sửa/xóa cho tới khi tạm ngưng; `expected_row_version` chống ghi đè; secret mã hóa Fernet, không lộ ra log/audit | ✅ |
