# Checklist kiểm thử — 133-approval-workflow-sla-delegation

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 133 (SLA & Leo thang, Ủy quyền vắng mặt, Quorum, Duyệt hàng loạt, Sơ đồ luồng GĐ2, Mở rộng phân hệ `ISSUE`, E2E full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `RECON_APPROVAL_DELEGATION` + cột SLA/Bulk/Quorum & Data Model Explorer | Chạy sạch trên SQLite batch mode & biên dịch SQL Oracle; `uv run poe schema-introspect --check` xanh, 0 drift | ⬜ |
| **TC-FN-02** | Tính hạn SLA theo `WALL_CLOCK` và `BUSINESS_HOURS` | Tính đúng `DUE_AT` (bỏ qua Thứ 7/Chủ nhật khi chọn `BUSINESS_HOURS`), phân loại đúng 3 mức `ON_TRACK` / `WARNING` (`< 25%`) / `BREACHED` | ⬜ |
| **TC-FN-03** | Worker quét nhắc hạn & leo thang quá hạn (`WARN_ONLY`, `ESCALATE_TO`, `AUTO_SKIP_IF_CLEAN`) | Phát thông báo qua `IN_APP` / `EMAIL` / `CHAT` đúng 1 lần (idempotent qua `REMINDED_AT`, `ESCALATED_AT`); `ESCALATE_TO` gán quyền duyệt cho người dự phòng; `AUTO_SKIP_IF_CLEAN` chỉ bỏ qua khi hồ sơ không có lỗi/cảnh báo | ⬜ |
| **TC-FN-04** | Ủy quyền vắng mặt có thời hạn & Chống xung đột Maker–Checker | Trong hạn `VALID_FROM..VALID_TO`, người nhận ủy quyền duyệt thay được và ghi rõ `Duyệt bởi user_B (ủy quyền từ user_A)`; tự động chặn nếu `user_B` chính là người trình hồ sơ đó hoặc ủy quyền đã hết hạn | ⬜ |
| **TC-FN-05** | Đồng thuận `QUORUM` ($K/M$ người duyệt) & Admin Điều phối lại (`Reassign`) | Cấp chỉ hoàn tất khi đủ $K$ người hợp lệ khác nhau bấm duyệt; Admin điều phối lại hồ sơ kẹt bắt buộc nhập lý do và ghi `RECON_AUDIT_LOG` | ⬜ |
| **TC-FN-06** | Duyệt hàng loạt (`Bulk Approval`) có kiểm soát theo cờ `ALLOW_BULK` | Duyệt gộp thành công các hồ sơ ở cấp `ALLOW_BULK == 'Y'` và phát đủ Outbound Webhook `OCR_DOC_APPROVED` ở cấp cuối; tự từ chối/bỏ qua kèm lý do với hồ sơ thuộc cấp `ALLOW_BULK == 'N'` hoặc vướng Maker–Checker | ⬜ |
| **TC-FN-07** | Tái sử dụng quy trình phê duyệt cho phân hệ `ISSUE` (`/issues`) | Tạo quy trình `ENTITY_TYPE = 'ISSUE'` trên `/approval-workflows`, trình và duyệt đóng chênh lệch trên `/issues` hoạt động đầu-cuối trên cùng engine & bảng DB | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, dropdown/select, Drawer Ủy quyền, Modal Duyệt hàng loạt / Điều phối lại, nhánh SLA trên Sơ đồ luồng của `/approval-workflows`, `/ocr-documents` và `/issues` phải được bấm thử thật trong Playwright E2E kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Step Inspector & Sơ đồ `mode="builder"` trên `/approval-workflows` | Chỉnh `Quorum K`, Switch `Cho phép duyệt hàng loạt`, `Thời hạn SLA`, `Chế độ lịch`, `Nhắc trước hạn`, MultiSelect `Kênh thông báo`, `Hành động quá hạn`, `Đích leo thang`, bấm `Lưu quy trình` | Sơ đồ vẽ ngay nhánh phụ SVG `SLA & Leo thang` + badge `Bulk`/`Quorum`, lưu bền vững qua F5 (`UI-011`) | ⬜ |
| **TC-UI-02** | Drawer `Ủy quyền vắng mặt` (`/approval-workflows` & `/ocr-documents`) | Nút mở Drawer `Ủy quyền vắng mặt` / `Ủy quyền của tôi`, điền Người nhận, Khoảng ngày giờ, Phân hệ/Quy trình, Lý do, bấm `Lưu ủy quyền`, `Thu hồi ủy quyền`, `Đóng` | Lưu/thu hồi bền vững xuống DB qua F5, chặn tự ủy quyền cho chính mình, `rAF < 1500 ms` | ⬜ |
| **TC-UI-03** | Mô phỏng thử quy trình (GĐ2) | Chạy `Mô phỏng thử` khi người duyệt chính đang có lịch ủy quyền nghỉ phép và cấp có cài SLA | Sơ đồ tô sáng cả hạn SLA dự kiến, nhánh leo thang và mũi tên chuyển quyền `user_A ⇄ user_B` | ⬜ |
| **TC-UI-04** | `/ocr-documents` — Duyệt hàng loạt & Điều phối lại | Tick chọn nhiều dòng ở bộ lọc `Chờ tôi duyệt`, bấm `Duyệt hàng loạt` → Modal xác nhận + nhập ghi chú → `Xác nhận duyệt hàng loạt`; mở Modal chi tiết sơ đồ bấm `Điều phối lại` (Admin) | Thanh tiến trình phản hồi tức thì (`UI-013`), cập nhật danh sách & trạng thái chính xác, không treo trang | ⬜ |
| **TC-UI-05** | Thanh Tracker `mode="tracker"` (SLA & Ủy quyền) & Trang `/issues` | Kiểm tra hiển thị chip đồng hồ SLA 3 mức + nhãn ủy quyền trên Tracker; chuyển sang `/issues` bấm `Trình phê duyệt` → `Phê duyệt` / `Trả về` trên dòng chênh lệch khớp quy trình | Màu trạng thái kèm icon + chữ rõ ràng (Sáng & Tối), luồng trình/duyệt trên `/issues` đồng bộ hoàn toàn với `/ocr-documents` | ⬜ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ⬜ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ⬜ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ test suite xanh (bao gồm `test_dark_mode73.py`, `test_approval_*.py`, `test_ocr_*.py`, `test_issue_*.py`, `test_chat_*.py`, `test_schema_*.py`) | ⬜ |
| **TC-REG-04** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest schema đồng bộ 0 drift và kho bài học hợp lệ | ⬜ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ⬜ |
| **TC-SEC-02** | Chống lạm quyền Ủy quyền & Bulk Approval Bypass | Người dùng thường không thể tạo/thu hồi ủy quyền của người khác; gọi trực tiếp API `bulk_approve_entities` trên cấp `ALLOW_BULK == 'N'` hoặc hồ sơ vi phạm Maker–Checker thông qua ủy quyền đều bị chặn ở tầng Service | ⬜ |
| **TC-SEC-03** | Toàn vẹn Audit Trail cho Ủy quyền, Leo thang & Điều phối | Mọi thao tác tạo/thu hồi ủy quyền, Worker tự leo thang SLA, Admin điều phối lại và duyệt thay theo ủy quyền đều ghi `RECON_AUDIT_LOG` đầy đủ cả `actor` và `delegated_from` | ⬜ |
