# Checklist kiểm thử — 115-dynamic-form-designer

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration `0023_dynamic_form.py` chạy upgrade và `schema-introspect` | Tạo đủ 3 bảng `RECON_DF_*`, chạy 2 lần idempotent, `schema-drift = 0` | ✅ |
| **TC-FN-02** | Repository versioning: lưu `DRAFT`, `PUBLISH`, `ARCHIVED`, khôi phục nháp, hủy nháp | Mỗi `entity_code` có tối đa 1 bản `PUBLISHED`, publish xóa cache | ✅ |
| **TC-FN-03** | Rules Engine Python & JS (`rules_cases.json`) | Đủ toán tử `eq/neq/in/empty/not_empty`, `and/or`, đệ quy ẩn ≤ 10 cấp, phát hiện vòng lặp; Python & JS khớp 100% | ✅ |
| **TC-FN-04** | Coercion & Validation (VN/US number, ISO date, BOOL, MULTI_LOV, regex, min/max, LOV) | Chuyển kiểu đúng, lỗi trả đúng `field_code`, chặn regex ReDoS | ✅ |
| **TC-FN-05** | `GenericSaveService` (insert/update `CORE + EXT`, giữ key EXT cũ, field ẩn/immutable không bị ghi đè, `dry_run`) | Ghi DB đúng, ghi `RECON_AUDIT_LOG`, dry-run rollback sạch | ✅ |
| **TC-FN-06** | `build_form` & `dynamic_form_modal` (Attach Form) | Gắn vào Modal/Container bằng `entity_code`, lưu xong phát `df-saved-signal`, đọc lại đúng `CORE + EXT` | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Form Designer 3 cột Fluent Compact (1440×900 và 1366×768) | Không cuộn toàn trang, panel thuộc tính giữ focus khi gõ | ✅ |
| **TC-UI-02** | Thao tác layout 12 cột (nút di chuyển, ±span, kéo thả HTML5) | Dòng > 12 cảnh báo viền đỏ và chặn Publish; lưu nháp không mất khi reload | ✅ |
| **TC-UI-03** | Modal Xem trước (Dry-run) & Modal Kiểm tra Attach Form | Ẩn/hiện rule tức thì, báo lỗi đúng field, lưu thử/lưu thật hoạt động | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe test` | Toàn bộ test suite Task 115 + Data Model (117/117) xanh | ✅ |
| **TC-REG-04** | `uv run poe e2e` | E2E Form Designer + Attach Modal xanh | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (zero leaks/injections) | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | Form Designer & Publish kiểm quyền Admin; `GenericSaveService` kiểm quyền theo `entity.menu_code` | ✅ |
| **TC-SEC-03** | Chống SQL Injection & ReDoS | Tên bảng/cột qua whitelist `inspect`, tham số hóa SQL, giới hạn regex, không `eval`/`exec` | ✅ |
