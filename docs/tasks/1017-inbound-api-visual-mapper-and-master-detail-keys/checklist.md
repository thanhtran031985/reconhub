# Checklist kiểm thử — 1017-inbound-api-visual-mapper-and-master-detail-keys

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Nhiều `FieldValidationRule` độc lập trên cùng `(records_path, field)` có `message` và điều kiện `when` riêng | Mỗi rule vi phạm sinh lỗi `422` riêng kèm `message` đúng của rule đó; rule có `when` không khớp được bỏ qua | ✅ |
| **TC-FN-02** | Validate Rule theo `apply_on_actions` (`INSERT`/`UPDATE`/`DELETE`) | Khi gửi `DELETE` chỉ có khóa nghiệp vụ, các rule gắn `["INSERT", "UPDATE"]` được bỏ qua sạch, không trả lỗi `422` vô lý | ✅ |
| **TC-FN-03** | Tương thích ngược cấu hình O2C & P2P Task 1015/1016 | Toàn bộ cấu hình `field_mapping` dạng `{COL: path}` cũ và `PayloadValidationConfig` cũ chạy xanh 100% không cần migrate | ✅ |
| **TC-FN-04** | Động cơ Mapping 6 nguồn (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY` & `PARENT_REF`) | Đánh giá chính xác tất cả 6 nguồn bằng `Decimal`/chuỗi; `LOOKUP_DERIVE` nạp theo lô `<= 500` (0 N+1) từ `RECON_LOOKUP_CODE` và `RECON_DS_*` | ✅ |
| **TC-FN-05** | Cờ `write_on` (`ALWAYS`, `INSERT_ONLY`, `UPDATE_ONLY`, `IGNORE`) | Khi `INSERT` áp dụng `ALWAYS` & `INSERT_ONLY`; khi `UPDATE`/`UPSERT` (nhánh update) giữ nguyên cột `INSERT_ONLY` (vd `CREATED_AT`, `STATUS` khởi tạo, `AUTO_KEY` cũ) và chỉ ghi `ALWAYS`/`UPDATE_ONLY` | ✅ |
| **TC-FN-06** | Hook Registry (`app/engine/inbound_hooks.py`) | Thực thi đúng hook đã đăng ký theo `hook_code`; từ chối fail-closed nếu `hook_code` chưa đăng ký | ✅ |
| **TC-FN-07** | Hành vi `INSERT` phát hiện trùng khóa nghiệp vụ | Trả HTTP `409 Conflict` (`ErrorCode.INGEST_API_CONFLICT`), không ghi đè ngầm và không chèn trùng | ✅ |
| **TC-FN-08** | Hành vi Partial `UPDATE` (`missing_policy`: `KEEP_OLD` vs `SET_NULL` vs `USE_DEFAULT`) | Field vắng mặt trong JSON giữ nguyên DB cũ (`KEEP_OLD`); field gửi tường minh `null` ghi `NULL` (`SET_NULL`) hoặc `default` (`USE_DEFAULT`); với Detail `REPLACE_BY_PARENT_KEY`, payload `UPDATE` không gửi key mảng con giữ nguyên dòng con hiện có, gửi `lines: [...]` hoặc `lines: []` thì thay thế đúng | ✅ |
| **TC-FN-09** | Pipeline Master–Detail tuần tự lan truyền ID tự sinh (`__ID` / `AUTO_KEY`) | Ghi Master (bước 1) → truy vấn lô `<= 500` lấy `{business_key -> {__ID, AUTO_KEY, cols}}` (không dùng `lastrowid`) → bơm `$parent.__ID` / `$parent.<COL>` xuống Detail (bước 2+); `UPDATE`/`UPSERT` tái sử dụng đúng ID cũ; lỗi ở Detail rollback cả Master lẫn Detail | ✅ |
| **TC-FN-10** | Cascade `DELETE` (`SOFT_DELETE` & `HARD_DELETE`) theo Master ID tự sinh | Pre-lookup lấy Master `__ID`/`AUTO_KEY` trước khi xóa Master → xóa/xóa mềm đồng bộ toàn bộ dòng Detail tham chiếu trong cùng 1 transaction | ✅ |
| **TC-FN-11** | Dry-Run & Live Preview không commit DB | Mô phỏng đầy đủ validate `422`, xung đột `409`, 6 nguồn mapping, `$parent.__ID` (thật từ DB nếu tồn tại hoặc giả lập nếu tạo mới), `write_on`, số dòng `INSERT`/`UPDATE`/`DELETE` mà DB giữ nguyên không đổi | ✅ |
| **TC-FN-12** | Blueprint mẫu Master–Detail ID tự sinh | Cài đặt idempotent 2 lần không lỗi/không trùng; chạy thử và chạy thật pass trọn vòng đời CRUD Master–Detail | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, nút trên dòng & từng mục trong context menu 3 chấm, nút trong Modal/Drawer/Empty state đều phải được liệt kê và bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | `/inbound-apis` — Header & Master List | Nút Làm mới, Cài bộ mẫu (O2C/P2P), Xóa log cũ (Admin), Tìm kiếm/Saved Views/`Ẩn/hiện cột (k/N)`, chọn dòng API, Context Menu 3 chấm (Sửa/Nhân bản/Bật-Tắt/Xoay khóa/Xóa) | Phản hồi đúng, main thread `rAF < 1500 ms`, không kẹt spinner, 0 lỗi console/HTTP `>= 400` | ✅ |
| **TC-UI-02** | `/inbound-apis` — Tab 1 Sub-tabs | Chuyển đổi 3 sub-tab (`Tổng quan & Auth`, `Mapping & Validate`, `cURL & Tích hợp`); kiểm tra không còn 2 sub-tab tách rời cũ | Hiển thị đúng tóm tắt sơ đồ Cha–Con, số cột ánh xạ, số luật validate trên `Mapping & Validate` | ✅ |
| **TC-UI-03** | Sub-tab `Mapping & Validate` | Bấm nút **Mở Trình thiết kế Mapping & Validate** (và bấm vào từng Target trên bảng tóm tắt để mở đúng bước) | Mở Modal toàn khung (`size="95%"`) với 3 cột hiển thị đầy đủ, `rAF < 1500 ms`, không tràn ở `1366×768` | ✅ |
| **TC-UI-04** | Modal 3 cột — Cột trái (JSON nguồn) | Chọn Payload mẫu từ dropdown, dán JSON tùy chỉnh + bấm Phân tích, gõ ô Tìm kiếm trường, bấm Thu gọn/Mở rộng cây | Cây tách rõ nhánh gốc `$` và mảng con `$.lines[*]`, hiển thị chip kiểu dữ liệu & badge số Validate Rule | ✅ |
| **TC-UI-05** | Modal 3 cột — Cột trái (Quản lý đa Rule theo Field) | Bấm vào 1 field JSON → mở panel Rule nội tuyến → thêm 2 Validate Rule độc lập trên cùng 1 field (kèm `when`, `apply_on_actions`, `message`) → sửa 1 rule → xóa 1 rule | Badge số rule trên field cập nhật tức thì (0ms clientside), Cột phải Live Preview phản ánh đúng lỗi `422` theo action | ✅ |
| **TC-UI-06** | Modal 3 cột — Cột trái ↔ Cột giữa (Kéo-thả & `+`) | Kéo-thả thật (HTML5 Drag & Drop) 1 trường JSON thả vào dòng cột DB ở Cột giữa; bấm nút `+` trên 1 trường JSON khác để gán nhanh vào cột đang chọn | Cột DB nhận đúng nguồn `PAYLOAD` + `path`, highlight phản hồi drop, Live Preview tự cập nhật sau debounce `250ms` | ✅ |
| **TC-UI-07** | Modal 3 cột — Cột giữa (Quản lý Target & 6 nguồn) | Bấm `+ Thêm bảng đích` (tạo bước Detail), chuyển tab bước `Master` ↔ `Detail`, chọn Dataset đích nạp cột `RECON_DATASET_COL`, đổi `records_path`/`write_action_default`/`business_key_cols`/`parent_key_cols`/`hook_code`, xóa Target phụ | Danh sách cột vật lý hiện đủ huy hiệu `BK`, `Bắt buộc`, kiểu; cấu hình đủ 6 nguồn (`PAYLOAD`, `CONSTANT`, `SYSTEM`, `EXPR`, `LOOKUP_DERIVE`, `AUTO_KEY`/`PARENT_REF`), `write_on`, `missing_policy` mượt mà | ✅ |
| **TC-UI-08** | Modal 3 cột — Cột giữa (Luật cấp bản ghi & Đa trường) | Thêm/sửa/xóa Luật điều kiện (`When/Then`), Luật so sánh chéo & tổng dòng con (`sum(...)`), Luật kiểm tra khóa cha (`exists_in`) kèm `apply_on_actions` | Rule lưu vào nháp Modal, Cột phải Live Preview hiển thị đúng lỗi khi cố tình làm sai tổng tiền / thiếu khóa cha | ✅ |
| **TC-UI-09** | Modal 3 cột — Cột phải (Live Preview) | Chuyển phương thức/hành động mô phỏng (`POST`/`PUT`/`DELETE`), bấm nút Chạy xem trước thủ công, chuyển tab xem kết quả Master vs Detail | Badge `HỢP LỆ` / `N LỖI 422` / `XUNG ĐỘT 409` chính xác; bản ghi Detail hiển thị giá trị `$parent.__ID`, cột `EXPR`/`SYSTEM`, đánh dấu cột `INSERT_ONLY` khi `PUT` | ✅ |
| **TC-UI-10** | Modal 3 cột — Thanh chân Modal (Áp dụng / Hủy) & Lưu API | Bấm **Hủy** (không làm đổi nháp ngoài); mở lại chỉnh sửa rồi bấm **Áp dụng** → kiểm tra tóm tắt trên sub-tab `Mapping & Validate` cập nhật 0ms → bấm **Lưu API** | Dữ liệu lưu bền xuống DB (`UI-011`), reload trang giữ nguyên 100% cấu hình 6 nguồn & đa rule | ✅ |
| **TC-UI-11** | Khóa chỉnh sửa `SEC-001` & RBAC `VIEWER` | Mở Modal khi API đang bật (`IS_ACTIVE='Y'`) và khi đăng nhập bằng tài khoản `VIEWER` | Toàn bộ nút thêm/sửa/xóa/kéo-thả/Áp dụng bị khóa chỉ đọc, vẫn xem được cấu hình và chạy Live Preview | ✅ |
| **TC-UI-12** | Tab 2 (Dry-Run) & Tab 3 (Logs & Replay) hồi quy | Chạy Dry-Run, Gửi thật qua FastAPI (Admin), kiểm tra Tab Logs lọc/xem chi tiết/Replay | Hoạt động trơn tru với cấu hình mới từ Modal 3 cột, không hồi quy | ✅ |
| **TC-UI-13** | Cuộn 2D & Responsive `1440×900` (Sáng/Tối) + `1366×768` (mở sidebar) | Kiểm tra `scrollHeight > clientHeight` & `scrollTop > 0` độc lập trên cả 3 cột Modal và vùng nội dung chính ở `1440×900` Light/Dark & `1366×768` mở sidebar trái | Không tràn viewport ngoài, không cắt nút/chữ, đối chiếu theme Sáng/Tối sạch 0 hex cứng (`UI-010`, `E2E-001`) | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `node --check app/ui/assets/inbound_visual_mapper.js` | Cú pháp JS sạch, exit 0 | ✅ |
| **TC-REG-04** | `uv run poe test` | Toàn bộ unit & integration tests xanh (không vỡ O2C/P2P cũ) | ✅ |
| **TC-REG-05** | `uv run poe memory-check` & `uv run poe schema-introspect --check` | 0 cảnh báo memory, schema manifest khớp 100% | ✅ |
| **TC-REG-06** | `ponytail-review` toàn diff | `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.` | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ✅ |
| **TC-SEC-02** | Chống RCE, SQLi & Dynamic Import | Cấm `eval()`/`exec()`/`__import__`; `EXPR` chỉ chạy AST whitelist có giới hạn node/độ sâu; `LOOKUP_DERIVE` chỉ cho bảng `RECON_DS_*` qua `validate_dataset_table_name` + bind params; Hook chỉ chạy `hook_code` whitelist | ✅ |
| **TC-SEC-03** | Chống XSS trên Visual Mapper JS | `app/ui/assets/inbound_visual_mapper.js` dựng DOM 100% bằng `document.createElement` + `textContent`/`.value`, tuyệt đối không dùng `innerHTML` | ✅ |
| **TC-SEC-04** | Phân quyền truy cập (RBAC) & `SEC-001` | Service preview/CRUD kiểm quyền server-side đúng vai trò; khóa sửa/xóa API đang `IS_ACTIVE='Y'` ở cả Service lẫn Modal UI; không lộ secret trong `dcc.Store`/DOM/log | ✅ |
