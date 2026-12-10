# Checklist kiểm thử — 132-approval-workflow-core

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 132 (chức năng, sơ đồ luồng trực quan, giao diện full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration 4 bảng `RECON_APPROVAL_*` + 2 cột liên kết trên `RECON_OCR_DOC` & Data Model Explorer | Chạy sạch trên SQLite batch mode & biên dịch SQL Oracle; `uv run poe schema-introspect --check` xanh, 0 drift | ✅ |
| **TC-FN-02** | Dynamic Rule Builder & Evaluator (`Decimal`) | Nạp động trường từ `HEADER_SCHEMA_JSON` + biến hệ thống; so sánh `Decimal` chính xác với `ALL`/`ANY`, khớp đúng quy trình có `PRIORITY` nhỏ nhất | ✅ |
| **TC-FN-03** | Chuỗi duyệt nhiều cấp có cấp giữa tự động `SKIP` theo `SKIP_CONDITION_JSON` | Cấp không thỏa điều kiện tự ghi nhận `SKIPPED` kèm lý do và chuyển thẳng sang cấp kế tiếp hoặc hoàn tất | ✅ |
| **TC-FN-04** | Chế độ đồng thuận `ANY_ONE` vs `ALL` (và `QUORUM`) trên một cấp duyệt | `ANY_ONE`: 1 người duyệt là qua cấp; `ALL`: phải đủ toàn bộ người được chỉ định duyệt mới chuyển cấp; `QUORUM`: đủ K chữ ký | ✅ |
| **TC-FN-05** | Vòng lặp `Trả về sửa (SEND_BACK)` về Người trình (`SUBMITTER`) và về Cấp liền trước (`PREVIOUS_STEP`) | Trả về Người trình: mở khóa sửa OCR, trình lại tăng `ROUND_NO + 1`; trả về Cấp `N-1`: mở lại đúng cấp trước không bị `SKIP` | ✅ |
| **TC-FN-06** | `Thu hồi trình (Recall)` & Khóa toàn vẹn dữ liệu `SNAPSHOT_SHA256` | Chặn sửa Header/Lines khi đang `IN_PROGRESS` hoặc đã `APPROVED` nhiều cấp; Người trình thu hồi được khi Cấp 1 chưa ai duyệt, chặn thu hồi khi đã có cấp duyệt; lệch SHA-256 chặn `APPROVE` nhưng vẫn cho `SEND_BACK`/`REJECT` | ✅ |
| **TC-FN-07** | Policy Versioning (`POLICY_VERSION` + `POLICY_SNAPSHOT_JSON`) | Sửa quy trình đang có hồ sơ `IN_PROGRESS` tự tăng `POLICY_VERSION + 1`; hồ sơ cũ chạy nốt theo snapshot cũ, hồ sơ trình mới theo version mới | ✅ |
| **TC-FN-08** | Hậu xử lý khi Cấp cuối duyệt xong & Tương thích ngược duyệt 1 bước | Chỉ phát Outbound Webhook `OCR_DOC_APPROVED` (+ auto-push `TARGET_DATASET_ID` nếu bật) khi cấp cuối hoàn tất; loại chứng từ không khớp quy trình vẫn duyệt 1 bước bình thường | ✅ |
| **TC-FN-09** | Mô phỏng thử quy trình (Policy Dry-run Simulator) | Mô phỏng với chứng từ thật hoặc dữ liệu giả lập trả đúng quy trình khớp, danh sách cấp chạy / cấp `SKIP`, người duyệt hợp lệ và cảnh báo Linter/Maker–Checker | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, tab, Node & nút chèn `[+]` trên Sơ đồ luồng trực quan, nút trong Modal/Drawer/Empty state trên `/approval-workflows` và `/ocr-documents` đã được bấm thử thật trong Playwright E2E (`tests/e2e/test_approval_workflows_e2e.py`, `test_ocr_documents_e2e.py`, `test_data_model_e2e.py`) kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Master Pane `/approval-workflows` | Ô tìm kiếm quy trình (`#aw-search`), Dropdown lọc `Phân hệ` (`#aw-filter-entity`), Dropdown lọc `Trạng thái` (`#aw-filter-status`), click chọn dòng quy trình (`aw-policy-item`), nút `Làm mới` (`#aw-btn-refresh`), nút `+ Tạo quy trình` (`#aw-btn-new`) | Lọc tức thì, nạp đúng chi tiết & sơ đồ bên phải, `rAF < 1500 ms`, 0 lỗi console | ✅ |
| **TC-UI-02** | Toolbar Detail `/approval-workflows` | Các nút `Lưu quy trình` (`#aw-btn-save`), `Nhân bản` (`#aw-btn-clone`), `Bật / Tạm ngưng` (`#aw-btn-toggle-active`), `Xóa quy trình` (`#aw-btn-delete-open`, `#aw-delete-cancel`, `#aw-delete-confirm`), `Mô phỏng thử` (`#aw-btn-open-dryrun`) | INSERT/UPDATE/DELETE bền vững xuống DB qua F5 (`UI-011`), khóa sửa & xóa khi `Đang bật` (bắt buộc bấm `Tạm ngưng` trước), ghi `RECON_AUDIT_LOG` | ✅ |
| **TC-UI-03** | Khối Phạm vi & Dynamic Rule Builder | Select `Phân hệ`, MultiSelect `Loại chứng từ`, `Kênh nạp`, `Chế độ khởi tạo`, NumberInput `Thứ tự ưu tiên`, nút `+ Thêm điều kiện` (`#aw-cond-add`), đổi Trường/Toán tử/Giá trị, nút `Xóa điều kiện` (`aw-cond-del`) | Danh sách trường cập nhật động theo Loại chứng từ đã chọn, nhãn sạch theo `UI-007`, Switch canh giữa theo `UI-008` | ✅ |
| **TC-UI-04** | Canvas Sơ đồ luồng trực quan (`mode="builder"`) | Click chọn từng Step Card (`aw-flow-select`, gồm cả Cấp 2 có `SKIP` không xoay/lặp), bấm nút `[+]` chèn cấp (`aw-flow-insert`), nút icon `↑` / `↓` (`aw-flow-move-up`/`down`), nút icon `Xóa cấp` (`aw-flow-delete`, có Tooltip hover) | Sơ đồ HTML+CSS vẽ lại tức thì với nhánh `Chạy cấp` / `Tự động SKIP` / `Trả về sửa` và badge Linter, cuộn độc lập (`UI-010`) | ✅ |
| **TC-UI-05** | Step Inspector (Khung cấu hình cấp đang chọn) | Sửa `Tên cấp` (`#aw-step-name`), `Loại người duyệt` (`#aw-step-approver-type`), `Danh sách người/vai trò` (`#aw-step-approver-refs`), `Quy tắc đồng thuận` (`#aw-step-mode`), `Đích trả về sửa` (`#aw-step-sendback`), thêm/xóa `Điều kiện bỏ qua cấp` (`#aw-skip-add`, `aw-skip-*`) | Đồng bộ ngay lên Step Card trên Sơ đồ luồng và lưu bền vững xuống DB sau khi bấm Lưu + reload F5 | ✅ |
| **TC-UI-06** | Khối Kiểm soát & Hậu xử lý | Select `Chế độ Maker–Checker`, Switch `Bắt buộc ghi chú khi có cảnh báo`, Switch `Phát Outbound Webhook`, Switch `Tự động đẩy Kho dữ liệu`, Switch `Kích hoạt quy trình` | Lưu & hiển thị đúng trên Node Hoàn tất của Sơ đồ luồng | ✅ |
| **TC-UI-07** | Modal Mô phỏng thử quy trình | Chọn chứng từ OCR thật hoặc nhập dữ liệu giả lập (`#aw-dryrun-amount`, tự chọn loại chứng từ theo phạm vi quy trình), bấm `Chạy mô phỏng` (`#aw-dryrun-run`), `Xóa tô sáng mô phỏng` (`#aw-dryrun-clear`), đóng Modal | Sơ đồ tô sáng đúng nhánh chạy xanh lá (`sim-active`), nhánh `SKIP` nét đứt xám (`sim-skipped`) kèm lý do, không treo main thread | ✅ |
| **TC-UI-08** | `/ocr-documents` — Quy trình duyệt (Track Log) & Bộ lọc | Nút `Quy trình duyệt` (`#ocr-btn-open-workflows`, hiện cho mọi vai trò), pill/dropdown lọc `Chờ tôi duyệt` (`#ocr-pending-my-approval-badge`) và `Bị trả về sửa` | Mở Modal vẽ sơ đồ luồng áp dụng (dự kiến hoặc đang chạy) + banner vị trí đang `PENDING` + `Nhật ký tiến trình từng bước (Track Log)` theo giờ VN (đạt `CAND-UI-005`), chỉ hiện link cấu hình ở chân Modal cho Admin/Template Owner; lọc chính xác chứng từ cần xử lý | ✅ |
| **TC-UI-09** | `/ocr-documents` — Thanh Tracker sơ đồ ngang & Hành động duyệt | Thanh `mode="tracker"` ngang, nút icon mở `Modal xem sơ đồ đầy đủ & lịch sử vòng duyệt` (`#ocr-approval-open-modal`), các nút `Trình phê duyệt` / `Trình lại vòng N`, `Thu hồi trình`, `Phê duyệt cấp K`, `Trả về sửa`, `Từ chối` + Modal lý do | Hiển thị đúng bước hiện tại bằng màu + icon + chữ (Sáng & Tối, 1440×900 & 1366×768), khóa ô nhập khi `IN_PROGRESS`/`APPROVED`, luồng 4 user trình → thu hồi → trả về → trình lại vòng 2 → duyệt 2 cấp hoàn tất + bắn Webhook | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (285 source files) | ✅ |
| **TC-REG-03** | `uv run pytest` (toàn bộ approval + OCR + UI + Menu + Data Model + E2E) | Toàn bộ unit test & 3 bộ Playwright E2E xanh (gồm `test_dark_mode73.py`, `test_ocr_*.py`, `test_menu_*.py`, `test_schema_*.py`) | ✅ |
| **TC-REG-04** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest schema đồng bộ 0 drift và kho bài học hợp lệ | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 `eval`, 0 secret leak, 0 SQL injection) | ✅ |
| **TC-SEC-02** | Phân quyền RBAC & Chống tự duyệt Server-side (Maker–Checker) | Chỉ `ADMIN` lưu/xóa quy trình; user không thuộc danh sách người duyệt của cấp hiện tại hoặc vi phạm `NO_SELF_APPROVE` / `STRICT_FOUR_EYES` gọi trực tiếp Service bị chặn bằng mã lỗi rõ ràng | ✅ |
| **TC-SEC-03** | Chống sửa dữ liệu chứng từ đang trình / đã duyệt & Toàn vẹn Audit | Gọi `update_ocr_doc_review`/`reprocess_ocr_doc`/`purge_ocr_doc_file` khi chứng từ `IN_PROGRESS` hoặc `APPROVED` nhiều cấp bị từ chối ở tầng Service; `expected_row_version` chống ghi đè đồng thời; mọi thao tác đều ghi `RECON_AUDIT_LOG` | ✅ |
