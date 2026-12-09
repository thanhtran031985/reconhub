# Checklist kiểm thử — 126-visual-webhook-payload-mapper

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task `126-visual-webhook-payload-mapper`, theo dõi trạng thái kiểm thử trước và sau khi hoàn thành code.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Trích xuất cây dữ liệu nguồn (`extract_source_field_tree`) cho mọi Domain Event (`REPORT_EXPORT_READY`, `RECON_RUN_COMPLETED`, `BATCH_RUN_COMPLETED`, `INGEST_COMPLETED`) và `AUDIT.*` | Cây đầy đủ đường dẫn dấu chấm, đúng kiểu dữ liệu (`string`, `number`, `boolean`, `null`, `object`, `array`), giá trị mẫu rõ ràng, không chứa khóa bắt đầu `_` hay khóa nhạy cảm | ✅ |
| **TC-FN-02** | Chuyển đổi 2 chiều `parse_template_to_mapper_tree` ↔ `compile_mapper_tree_to_template` cho cấu trúc phức tạp | JSON lồng sâu, mảng Adaptive Card, `String` nội suy nhiều biến, `Raw Typed` có/không `fallback`, hằng `number`/`boolean`/`null` đều round-trip bảo toàn 100% thứ tự khóa và kết quả `transform_outbound_payload` | ✅ |
| **TC-FN-03** | Bộ 3 Preset 1-click (*MS Teams Workflows Adaptive Card*, *Slack Block Kit*, *ERP / API JSON phẳng*) | Cả 3 Preset trên mọi sự kiện mẫu đều vượt qua `validate_payload_template` và render hợp lệ qua `transform_outbound_payload` với đúng trường dữ liệu của sự kiện đang chọn | ✅ |
| **TC-FN-04** | Nhập từ JSON mẫu đối tác (`import_partner_sample_json`) | Dán JSON thuần của đối tác (kể cả object lồng sâu & mảng) tự dựng thành cây trực quan chỉnh sửa được; chặn JSON sai cú pháp, quá `16384` ký tự hoặc lồng sâu vượt ngưỡng an toàn với thông báo tiếng Việt | ✅ |
| **TC-FN-05** | Đồng bộ 2 chiều Trực quan ↔ Mã JSON & tuân thủ `API-001` | Chỉnh sửa trên cây trực quan cập nhật chính xác sang tab Mã JSON và ngược lại; không tự ý thêm/bớt/ghi đè khóa người dùng đã nhập | ✅ |
| **TC-FN-06** | Áp dụng vào mẫu JSON trên `/integrations` và gửi thử đầu cuối | Nhấn **Áp dụng vào mẫu JSON** cập nhật đúng `ig-out-payload-template`; Lưu đăng ký và Ping thử tới HTTP receiver nhận đúng JSON đã thiết kế | ✅ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-UI-01** | Nút **Thiết kế kéo thả JSON** tại khu vực `CUSTOM_JSON` trên `/integrations` | Chỉ hiển thị rõ khi chọn chế độ `CUSTOM_JSON`, không bị cắt chữ ở `1366×768` & `1440×900`, mở Modal 3 cột tức thì | ✅ |
| **TC-UI-02** | Kéo thả (Drag & Drop) & bấm `+` chèn biến từ Cột trái vào Cột giữa | Kéo trường từ cây nguồn thả thẳng vào ô giá trị của key đích chèn đúng `{{path}}` (String) hoặc gán `var_path` + `fallback` (Raw Typed); tìm kiếm tức thì trên Cột trái hoạt động mượt | ✅ |
| **TC-UI-03** | Xem trước trực tiếp (Live Preview) ở Cột phải | Tự động cập nhật JSON đầu ra ngay khi kéo thả/chỉnh sửa; hiển thị lỗi cú pháp tiếng Việt rõ ràng khi mẫu lỗi; nút **Sao chép JSON** hoạt động | ✅ |
| **TC-UI-04** | Chuẩn `UI-007`, `UI-008`, Dark Mode & không emoji/dấu `!` | Toàn bộ nhãn 1 dòng sạch (không `VD:`, tên biến, hằng số kỹ thuật), nút gạt căn giữa bằng `.rh-inline-switch-cell`, không `c="dark"` hay hex cứng, không ID hậu tố `-body` trong `dmc.Modal` | ✅ |
| **TC-UI-05** | 3 cột cuộn dọc độc lập chuẩn `UI-010` ở `1440×900` & `1366×768` (Sáng & Tối) | Khi nạp cây nguồn lớn + Adaptive Card + Live Preview dài, khung Modal không tràn viewport và cả 3 cột đều đạt `scrollHeight > clientHeight` & `scrollTop > 0` | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy | ✅ |
| **TC-REG-03** | `uv run poe memory-check` & `uv run poe schema-introspect --check` | Kho bài học và manifest schema hợp lệ 100% | ✅ |
| **TC-REG-04** | Unit tests mapper + integrations + dark mode + Playwright E2E `test_webhook_payload_mapper_e2e.py` | 100% xanh, 0 console/page/HTTP >= 400 errors | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | `get_webhook_mapper_context` và `preview_outbound_payload` kiểm quyền `@requires_menu("integrations")`; lưu đăng ký vẫn kiểm `require_admin` ở server-side | ✅ |
| **TC-SEC-03** | Chống XSS & JSON Injection / SSTI | `webhook_payload_mapper.js` không dùng `innerHTML` hay `eval`; chuỗi mẫu chứa `"`, `\n`, `<script>`, `{{...}}` lồng nhau được thoát chuỗi an toàn qua Python AST | ✅ |
| **TC-SEC-04** | Chống lộ dữ liệu nhạy cảm | Cây nguồn và Live Preview tuyệt đối không hiển thị giá trị trường khớp `SENSITIVE_AUDIT_TOKENS` (`password`, `secret`, `token`, `_enc`, `api_key`, `private_key`, `authorization`, `cookie`) | ✅ |
