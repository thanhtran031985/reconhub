# Tiến độ — 126-visual-webhook-payload-mapper

Trạng thái: ✅

| Bước | Nội dung | Trạng thái | Ngày | Commit |
|---|---|---|---|---|
| 1 | Engine Biến đổi 2 chiều (Source Tree, AST ↔ Visual Tree, Presets & Partner Sample Import) | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 2 | Service Context & Preview API cho Visual Mapper (RBAC Server-side) | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 3 | Component Modal 3 cột, Vanilla JS Drag & Drop và Token CSS (`UI-007`, `UI-008`, `UI-010`) | ✅ | 2026-12-08 | (chờ duyệt commit) |
| 4 | Playwright E2E Kéo thả thật, Sáng/Tối `1440×900` & `1366×768` + Kiểm định Đóng Task | ✅ | 2026-12-08 | (chờ duyệt commit) |

## Nhật ký

### 2026-12-08 — Hoàn tất toàn bộ 4 bước, Ponytail Review (Ship) & Playwright E2E Chromium thật
- **Bước 1 (Engine Mapper 2 chiều)**:
  - Tạo [webhook_payload_mapper.py](file:///d:/reconhub/app/engine/webhook_payload_mapper.py): `extract_source_field_tree` (lọc khóa `_` & `SENSITIVE_AUDIT_TOKENS`), biên dịch 2 chiều `parse_template_to_mapper_tree` ↔ `compile_mapper_tree_to_template` (tái sử dụng `_preprocess_template_to_json_ast` & `_parse_placeholder_expr`, chặn trùng khóa JSON, chặn `NaN`/`Infinity`, giới hạn độ sâu `<= 12` & `<= 400` node), `import_partner_sample_json`, và 3 Preset 1-click thích ứng theo sự kiện (`TEAMS_ADAPTIVE_CARD` v1.4, `SLACK_BLOCK_KIT`, `ERP_FLAT_JSON`).
  - Cập nhật [webhook_payload.py](file:///d:/reconhub/app/engine/webhook_payload.py) từ chối hằng số JSON không chuẩn (`NaN`/`Infinity`) bằng `parse_constant` đồng bộ 100% giữa Python và JS.
- **Bước 2 (Service Context & Import Sample API)**:
  - Cập nhật [webhook_outbound.py](file:///d:/reconhub/app/services/webhook_outbound.py): bổ sung `@service` + `@requires_menu("integrations")` `get_webhook_mapper_context` (hỗ trợ `fallback_to_default`, `allow_nan=False`, giữ nguyên mẫu lỗi cú pháp theo `API-001`) và `import_webhook_mapper_sample`.
- **Bước 3 (Component Modal 3 cột, JS Drag & Drop & Token CSS)**:
  - Tạo [webhook_payload_mapper.py](file:///d:/reconhub/app/ui/components/webhook_payload_mapper.py), [webhook_payload_mapper.js](file:///d:/reconhub/app/ui/assets/webhook_payload_mapper.js) (100% DOM chuẩn 0 `innerHTML`/0 `eval`, Drag & Drop + nút `+`, chặn trùng khóa, truyền `compile_error` ngay lập tức để chặn Apply sai, dùng `dash_clientside.set_props`, hủy debounce timer khi đóng/mở/import), và [webhook_payload_mapper.css](file:///d:/reconhub/app/ui/assets/webhook_payload_mapper.css) (100% CSS tokens `tokens.css`, 0 hex cứng, 3 cột cuộn dọc độc lập `UI-010`).
  - Nối gọn vào [integrations.py](file:///d:/reconhub/app/ui/pages/integrations.py) (`+44/-10` dòng): nút `"Thiết kế kéo thả JSON"` tại khu vực `CUSTOM_JSON` + nhúng Modal.
- **Bước 4 (Playwright E2E Chromium thật & Kiểm định đóng task)**:
  - Tạo [test_webhook_payload_mapper_e2e.py](file:///d:/reconhub/tests/e2e/test_webhook_payload_mapper_e2e.py): kiểm chứng thực tế trên Chromium (đổi sự kiện mẫu `REPORT_EXPORT_READY`/`AUDIT.USER.CREATE_USER`, tìm kiếm Cột trái, Preset 1-click, Drag & Drop thật `string` & `raw_expr` giữ kiểu `int`, Nhập JSON mẫu đối tác + đồng bộ 2 chiều `API-001`, chặn Apply khi key rỗng + Immediate Apply `< 250ms` sau Drag & Drop, 3 cột cuộn độc lập `UI-010` tại `1440×900` & `1366×768` Sáng/Tối, lưu & Ping thử Adaptive Card v1.4 HTTP 200 tới mock HTTP server, 0 console/page/HTTP >= 400 errors).
  - Rà soát `ponytail-review`: vòng 1 phát hiện 10 điểm → đã sửa dứt điểm 10/10; vòng 2 xác nhận toàn bộ mã sản xuất đạt chuẩn Ship và sau khi sửa selector bước E2E vừa bổ sung, toàn bộ **176 passed, 0 failed**.
  - `uv run poe lint`: **All checks passed** · `uv run poe typecheck`: **0 issues across 257 source files** · `uv run poe security-check`: **6/6 PASS** · `uv run poe memory-check` & `uv run poe schema-introspect --check`: **OK** · `node --check app/ui/assets/webhook_payload_mapper.js`: **OK**.
