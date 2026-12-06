# Checklist kiểm thử — 120-dataset-core-upload

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Tạo Dataset mới và thêm cột bổ sung | Sinh bảng `RECON_DS_<CODE>` kèm index; thêm cột chạy `ALTER TABLE ADD COLUMN` an toàn | ✅ |
| **TC-FN-02** | Nạp dữ liệu ở chế độ `APPEND` và `TRUNCATE_LOAD` | `APPEND` nối thêm dòng mới; `TRUNCATE_LOAD` thay thế toàn bộ trong 1 transaction | ✅ |
| **TC-FN-03** | Nạp dữ liệu ở chế độ `UPSERT` theo `BUSINESS_KEYS` | Bản ghi trùng khóa được cập nhật, bản ghi mới được chèn, khử trùng lặp nội bộ lô đúng | ✅ |
| **TC-FN-04** | Nạp dữ liệu ở chế độ `REPLACE_RANGE` theo `PARTITION_COL` | Xóa đúng khoảng ngày nạp, giữ nguyên ngày ngoài khoảng; lỗi giữa chừng tự rollback toàn bộ | ✅ |
| **TC-FN-05** | Rollback một đợt nạp (`INGEST_BATCH`) & ghi Audit | Xóa sạch dòng của `BATCH_ID` (với `APPEND`), đổi trạng thái `ROLLED_BACK` và ghi `RECON_AUDIT_LOG` | ✅ |
| **TC-FN-06** | Dùng `RECON_DS_<CODE>` trong Semantic Model / Report Studio & Chạy đối soát | Tạo được Model/Report trên `RECON_APP_DATASET`; chạy đối soát lọc đúng `[p_from, p_to]` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Màn `/datasets` đủ 4 trạng thái (đang tải, trống, lỗi, có dữ liệu) | Hiển thị đúng chuẩn Fluent Compact, tiếng Việt có dấu, chỉ dùng design token | ✅ |
| **TC-UI-02** | Upload Excel/CSV xem trước 50 dòng & chọn chế độ ghi | Báo rõ dòng sai kiểu trước khi nạp; nạp xong cập nhật số dòng và lịch sử batch | ✅ |
| **TC-UI-03** | Kiểm tra responsive Desktop 1440×900 & 1366×768 (Light + Dark) | Không cuộn trang ngoài ý muốn, không tràn ngang, 0 lỗi console/HTTP | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Schema manifest đồng bộ, drift = 0 kể cả khi có bảng `RECON_DS_*` | ✅ |
| **TC-REG-04** | `uv run poe test` | Toàn bộ test suite xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Phân quyền RBAC server-side (`ADMIN`/`TEMPLATE_OWNER` vs `OPERATOR` vs `VIEWER`) | Chặn `VIEWER` sửa/upload; `OPERATOR` chỉ được nạp dữ liệu, không đổi cấu trúc bảng | ✅ |
| **TC-SEC-03** | Cô lập whitelist `RECON_APP_DATASET` & chống SQL Injection | Chặn truy vấn sang `RECON_USER` / `RECON_DATA_SOURCE`; định danh cột/bảng kiểm tra regex nghiêm ngặt | ✅ |
