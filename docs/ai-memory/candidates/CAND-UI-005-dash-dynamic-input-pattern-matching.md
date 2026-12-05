---
id: CAND-UI-005
target_lesson_id: UI-005
title: Dùng pattern-matching ID (ALL) hoặc tách callback đơn cho component render động làm Input của callback Dash
status: candidate
severity: high

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
    - app/ui/layout/**
  symbols:
    - dash.ALL
    - Input
  excluded_paths: []

technologies:
  - python
  - dash
  - dash-mantine-components

error_signatures:
  - "ReferenceError: A nonexistent object was used in an `Input` of a Dash callback"

root_cause_categories:
  - dash-missing-static-callback-input
  - conditional-dom-omission

source_incidents:
  - 115-dynamic-form-designer
  - 118-codebase-audit-and-optimization

compared_lessons:
  - UI-001
  - CAND-UI-002
created_at: "2026-12-04"
next_review_date: "2027-03-04"
created_by: ai-proposed
---

# CAND-UI-005: Dùng pattern-matching ID (ALL) hoặc tách callback đơn cho component render động làm Input của callback Dash

## Root cause hypothesis
Khi một `@callback` đăng ký `Input("<static-id>", "n_clicks")` bằng ID chuỗi tĩnh nhưng phần tử đó chỉ xuất hiện ở một nhánh render có điều kiện (tab con, bước wizard, trạng thái `DRAFT`, hoặc header chưa đăng nhập), đồng thời cùng callback đó lại gắn thêm một `Input` hoặc `Output` luôn tồn tại trong `layout()` (ví dụ nút `Cancel`/`Confirm` của Modal hoặc `dcc.Interval`), Dash sẽ báo `ReferenceError: A nonexistent object was used in an Input of a Dash callback` và hủy thực thi callback ngay khi `Input` còn lại kích hoạt.

## Current evidence
- Trong `app/ui/pages/form_designer.py` (task `115`), các nút trong `fd-canvas-wrap` và `fd-prop-wrap` từng dùng ID chuỗi tĩnh (`fd-add-tab-btn`), gây `ReferenceError` lúc khởi tạo trang; đã chuyển sang dictionary ID với `ALL`.
- Trong task `118-codebase-audit-and-optimization`, quét AST toàn kho phát hiện và sửa:
  - `app/ui/pages/batch_def_edit.py`: `_run_def_action` từng ghép chung `Input("bdef-edit-archive-modal-confirm")` (luôn có trong `layout()`) với `Input("bdef-activate-btn")` (chỉ render khi `status == "DRAFT"`), làm thao tác xác nhận Lưu trữ bộ đang `ACTIVE` không chạy được.
  - `app/ui/layout/shell.py`: `handle_notif_panel` ghép `Input("app-notif-poll", "n_intervals")` (60s) với `app-notif-bell` / `app-notif-tabs` vắng mặt ở chế độ shellless (`/login`, `/forgot-password`, `/reset-password`).
  - `app/ui/pages/batch_run_wizard.py`, `app/ui/pages/data_sources.py`, `app/ui/pages/template_wizard.py`: tách riêng callback mở và đóng/hủy Modal khỏi các nút chỉ render theo tab/bước.
- Đã bổ sung automated AST & unit regression guards trong `tests/unit/test_ui_hygiene_guards.py` (`test_cand_ui_005_no_mixed_layout_and_conditional_static_inputs`, `test_shell_shellless_placeholders_and_url_keyed_caches`, `test_batch_def_edit_always_mounts_action_buttons`).

## Missing evidence
- Đã có bằng chứng nguyên nhân gốc thực tế và AST regression guard tự động; chờ người dùng/maintainer duyệt kích hoạt lần đầu thành `UI-005` (`active`).

## Promotion conditions
- AST guard `tests/unit/test_ui_hygiene_guards.py` xanh trên CI.
- Được người dùng/maintainer phê duyệt chuyển sang `UI-005` (`active`).

## Proposed prevention checklist
- Không trộn `Input("<static-id>", ...)` luôn có trong `layout()` với một `Input("<static-id>", ...)` chỉ render có điều kiện trong cùng một `@callback`.
- Với nút sinh động trong vùng callback, ưu tiên dùng pattern-matching ID (`{"type": ..., "index": ALL}`), hoặc luôn giữ phần tử trong DOM bằng `style={"display": "none"}` khi ẩn, hoặc tách thành hai callback 1-`Input` độc lập.

## Compared lessons
- `UI-001` và `CAND-UI-002`: `duplicate_score < 0.35` (cùng hệ sinh thái Dash nhưng khác hẳn cơ chế lỗi `nonexistent object` của static `Input`).
