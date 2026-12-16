# Checklist kiểm thử — 1013-semantic-model-runtime-active-datasource

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Model trỏ tới `DATA_SOURCE_ID=2` (`IS_ACTIVE='Y'`) và có nguồn `ID=3` (`IS_ACTIVE='Y'`) | Giữ nguyên `data_source_id=2`, `is_fallback_data_source=False` | ✅ |
| **TC-FN-02** | Model trỏ tới `DATA_SOURCE_ID=2` (`IS_ACTIVE='N'`), nguồn `ID=3` (`ORACLE`, `SOURCE`, `IS_ACTIVE='Y'`) đang bật | Runtime phân giải sang `data_source_id=3`, `configured_data_source_id=2`, `is_fallback_data_source=True` | ✅ |
| **TC-FN-03** | Có nhiều nguồn `ORACLE` `SOURCE` đang active | Ưu tiên nguồn trùng `DEFAULT_SCHEMA`/`USERNAME` với nguồn gốc, sau đó `UPDATED_AT DESC, ID ASC` | ✅ |
| **TC-FN-04** | Nguồn gốc `ORACLE`/`SOURCE` bị tắt, chỉ có nguồn `SQLITE`/`METADATA` hoặc `DATASET` đang active | Không fallback chéo loại/mục đích; ném `ServiceError` thông báo rõ ràng | ✅ |
| **TC-FN-05** | `load_bundle_cached` khi Admin chuyển trạng thái active giữa nguồn `ID=2` và `ID=3` | Lần gọi tiếp theo nhận ngay `data_source_id` mới mà không cần khởi động lại app | ✅ |
| **TC-FN-06** | `validate_model`, `discover_source_objects`, `profile_relationship_data`, `execute_semantic_preview` dùng nguồn fallback | Kết nối và thực thi thành công trên nguồn active mà không báo lỗi `ID=2 không tồn tại hoặc đã bị vô hiệu hóa` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & từng mục trong context menu 3 chấm, nút trong Modal/Drawer/Empty state đều phải được liệt kê và bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Model Studio Header (`/report-models/1`) | Hiển thị badge nguồn dữ liệu đang chạy thực tế (`GMD_DWPROD`) khi nguồn gốc (`GMD_DEV`) bị tắt | Hiển thị rõ nguồn runtime, không báo lỗi `Nguồn dữ liệu ID=2 không tồn tại hoặc đã bị vô hiệu hóa` | ✅ |
| **TC-UI-02** | Model Explorer (`/report-models/1`) | Bấm nút `Thêm bảng` (`#rms-add-table-btn`) | Drawer mở mượt, tải danh sách bảng từ nguồn active `GMD_DWPROD` thành công, main thread < 1500 ms | ✅ |
| **TC-UI-03** | Model Studio Header (`/report-models/1`) | Bấm nút `Kiểm tra model` (`#rms-validate-btn`) | Drawer kiểm tra vật lý chạy trên nguồn active `GMD_DWPROD`, không lỗi kết nối nguồn cũ | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ test suite xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Giữ nguyên `@requires_menu("report_model")` và kiểm tra `_check_prod_admin` với `effective_ds_id` (chặn user thường chạy trực tiếp nguồn `PROD` nếu không có quyền) | ✅ |
| **TC-SEC-03** | Bảo vệ dữ liệu & Bí mật | Không lộ `PASSWORD_ENC` hoặc thông tin xác thực trong bundle, `dcc.Store` hay log | ✅ |
