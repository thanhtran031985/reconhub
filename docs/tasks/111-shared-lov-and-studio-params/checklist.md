# Checklist kiểm thử — 111-shared-lov-and-studio-params

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `111-shared-lov-and-studio-params`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `0020_shared_lov` & `schema-introspect` | Tạo bảng `RECON_RPT_SHARED_LOV`, thêm `SHARED_LOV_ID` & `LOV_TYPE='SHARED'` vào `RECON_RPT_PARAM_LOV`; upgrade/downgrade SQLite + drift = 0 | ✅ |
| **TC-FN-02** | CRUD Shared LOV & Kiểm tra SQL (`/report-lovs`) | Tạo/sửa `STATIC`, `SQL` (SELECT-only qua `sql_guard`, bắt buộc alias `VALUE`, `LABEL`), `LOOKUP`; test preview SQL thành công; chặn xóa khi còn tham số dùng | ✅ |
| **TC-FN-03** | Tham chiếu động Shared LOV & Cache | Gắn `SHARED` LOV vào tham số → `resolve_lov` trả đúng options; cập nhật Shared LOV → lần resolve kế tiếp trả dữ liệu mới ngay | ✅ |
| **TC-FN-04** | Cấu hình Tham số & Layout 12 cột ở `/report-studio/<id>` | Sửa được `CODE`, `LABEL`, `DATA_TYPE`, `CONTROL_TYPE` (`SELECT`, `MULTI_SELECT`, `DATE_RANGE`...), `DEFAULT_TYPE` (`FIRST_LOV`/`TODAY`/`STATIC`), `DISPLAY_ROW`/`GRID_SPAN`; cảnh báo khi hàng > 12 cột | ✅ |
| **TC-FN-05** | Xem trước & Report Viewer (`/reports/<id>`) dùng LOV từ Studio | Bấm `Xem trước` trong Studio và mở `/reports/<id>` đều nạp đủ options LOV (`SHARED`/`SQL`/`STATIC`/`LOOKUP`), mặc định `FIRST_LOV`/`TODAY`, lọc `SELECT`/`=` và `MULTI_SELECT`/`IN` đúng dữ liệu | ✅ |
| **TC-FN-06** | Tích hợp Shared LOV ở `/report-admin/<id>` | Chọn `LOV_TYPE = SHARED` và chọn Shared LOV trong Bước 3 — Tham số & LOV; lưu & hiển thị đúng trên `/reports/<id>` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | `/report-lovs` Master–Detail (4 trạng thái & responsive) | Đủ Loading, Empty, Error + Retry, Data; `1440×900` & `1366×768` (Light/Dark) gọn, không tràn ngang | ✅ |
| **TC-UI-02** | Modal Tham số & Layout trong `/report-studio/<id>` | Giao diện 2 cột (trái bảng + canvas 12 cột, phải Setup LOV) giống `/report-admin/11`, kéo thả/chỉnh Hàng-Cột mượt, 0 console/callback error | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Manifest và history đồng bộ 100% | ✅ |
| **TC-REG-04** | `uv run poe test-engine` | Unit/integration test mới + hồi quy `report_admin`/`report_studio`/`perm` xanh | ✅ |
| **TC-REG-05** | `uv run poe e2e` | `test_shared_lov_e2e.py` và bộ E2E liên quan xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Phân quyền & An toàn SQL LOV | `report_lov` chỉ `ADMIN` & `TEMPLATE_OWNER`; SQL LOV qua `sql_guard` SELECT-only; không lộ mật khẩu/DSN Data Source | ✅ |
