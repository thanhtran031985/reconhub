---
id: CAND-UI-005
target_id: UI-005
title: Dùng pattern-matching ID (ALL) cho component render động làm Input của callback Dash
status: candidate
severity: high
domain: UI
technologies: [Dash, dash-mantine-components]
scope_paths:
  - app/ui/pages/**
  - app/ui/components/**
error_signatures:
  - "ReferenceError: A nonexistent object was used in an `Input` of a Dash callback"
created: 2026-12-04
last_verified: 2026-12-04
sources:
  - app/ui/pages/form_designer.py
---

## Triệu chứng
Khi mở trang Dash (`/form-designer`), React/Dash DevTools báo lỗi:
`ReferenceError: A nonexistent object was used in an Input of a Dash callback. The id of this object is 'fd-add-tab-btn' and the property is 'n_clicks'.`

## Nguyên nhân gốc
Callback đăng ký `Input("fd-add-tab-btn", "n_clicks")` bằng **ID chuỗi tĩnh**, nhưng component có ID đó chỉ được render động bên trong vùng chứa (`fd-canvas-wrap` hoặc `fd-prop-wrap`) sau khi callback khác chạy, hoặc bị thay thế khi chuyển trạng thái (chuyển giữa Thuộc tính Tab / Section / Field). Khi `layout()` khởi tạo chưa có ID đó trong DOM, Dash phát sinh `ReferenceError`.

## Cách sửa chuẩn
1. Mọi nút bấm / input được sinh động trong vùng chứa callback (`fd-canvas-wrap`, `fd-prop-wrap`, modal body động, ...) **không dùng ID chuỗi tĩnh** làm `Input` của `@callback`.
2. Thay bằng **pattern-matching dictionary ID với `ALL`** (ví dụ `{"type": "fd-canvas-action", "action": ALL}` hoặc `{"type": "fd-field-prop-val", "prop": ALL}`). Dash cho phép 0 hoặc N component khớp `ALL` tồn tại trong DOM mà không bao giờ báo `ReferenceError`.
3. Kiểm tra `dash_ctx.triggered` và `dash_ctx.triggered_id` trước khi xử lý để bỏ qua lần render lại.

## Prevention checklist
- [ ] Mọi `Input("<static-id>", ...)` phải có mặt sẵn trong `layout()` ban đầu.
- [ ] Component sinh động theo trạng thái (tab/section/field/modal) bắt buộc dùng dict ID + `ALL`/`MATCH`.
