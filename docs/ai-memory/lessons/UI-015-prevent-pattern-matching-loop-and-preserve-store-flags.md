---
id: UI-015
title: Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa trên Canvas Dash
status: active
severity: high

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
    - tests/unit/test_page_*.py
    - tests/e2e/**
  symbols:
    - cb_step_inspector_sync
    - cb_policy_condition_builder
    - cb_refresh_rule_catalog
    - cb_sync_active_lock_controls
    - _operator_arity_changed
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - dash
  - dash-mantine-components
  - playwright

error_signatures:
  - infinite Dash callback loop when clicking step with pattern-matching ALL inputs
  - dcc.Loading spinner flashing or hanging infinitely on interactive canvas click
  - refreshing catalog dcc.Store overwrites can_edit flag and unexpectedly disables form
  - main thread spike above 1500ms after moving canvas node due to redundant 23-control re-render

root_cause_categories:
  - unconditional-rerender-of-pattern-matching-all-container
  - store-refresh-dropping-derived-permission-flag
  - redundant-multi-output-disabled-sync-on-unrelated-draft-edits

provenance:
  source_type: user-feedback
  source_ref: 132-approval-workflow-core
  discovered_in_branch: feat/132-approval-workflow-core
  discovered_in_commit: 7138b11
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/ui/pages/approval_workflows.py
  - type: test
    ref: tests/unit/test_page_approval_workflows.py
  - type: test
    ref: tests/e2e/test_approval_workflows_e2e.py

validity:
  last_verified_date: "2026-12-10"
  last_verified_branch: feat/132-approval-workflow-core
  last_verified_commit: 7138b11
  expires_after_days: 180
  revalidate_when:
    - app/ui/pages/approval_workflows.py
    - tests/unit/test_page_approval_workflows.py

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 3
  failed_application_count: 0
  last_retrieved: "2026-12-10"
  last_applied: "2026-12-10"
  last_result: fixed_step_click_spin_loop_and_catalog_can_edit_and_canvas_perf

automation:
  regression_guard: tests/unit/test_page_approval_workflows.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-012
    - UI-013
    - UI-014
  quarantine_reason: null
---

# UI-015: Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa trên Canvas Dash

## Context
Áp dụng cho các trang Dash có Rule Builder động dùng `Input({"type": ..., "idx": ALL}, "value")`, Visual Canvas tương tác tần suất cao và nhiều callback đồng bộ `dcc.Store` (như `/approval-workflows`).

## Symptoms
1. Khi bấm chọn Cấp 2 (có sẵn điều kiện `skip_condition`) trên Canvas, giao diện xoay spinner liên tục không dừng do vòng lặp callback vô hạn.
2. Khi chọn lại `Loại chứng từ` để nạp danh sách trường động mới, toàn bộ form đột ngột bị khóa `disabled` dù đang đăng nhập bằng `ADMIN`.
3. Khi bấm di chuyển bước lên/xuống trên Canvas, main thread bị chậm vượt ngưỡng `1500 ms` vì callback đồng bộ khóa phát lại đồng loạt 23 thuộc tính `disabled`.

## Root Cause
1. Khi container chứa các component pattern-matching `ALL` được render mới, Dash lập tức kích hoạt callback nghe `Input({"type": "aw-skip-op", "idx": ALL}, "value")`. Callback kiểm tra `isinstance(trig, dict)` và re-render lại container trước khi kiểm tra `updated == base`, tạo thành vòng lặp vô hạn; đồng thời bọc `dcc.Loading` quanh Canvas khiến mỗi lần click đều nháy vòng xoay.
2. Callback `cb_refresh_rule_catalog` ghi đè `aw-catalog-store` bằng dữ liệu từ service nhưng không gán lại cờ `catalog["can_edit"] = _can_edit_policies(ctx)`.
3. Callback `cb_sync_active_lock_controls` trả lại toàn bộ 24 output trên mọi thay đổi của `aw-draft-store` dù trạng thái khóa không hề thay đổi.

## Permanent Fix
1. **Chặn vòng lặp `ALL` Inputs**:
   - Luôn so sánh `if updated == base: return no_update, no_update` trước khi quyết định render lại container.
   - Chỉ render lại các dòng điều kiện khi số ngôi toán tử thực sự thay đổi giữa 1 ngôi và 2 ngôi (`_operator_arity_changed(prev_group, new_group)`).
   - Không bọc `dcc.Loading` quanh Canvas tương tác tần suất cao; bỏ qua no-op khi người dùng bấm lại đúng node đang chọn.
2. **Bảo toàn cờ quyền khi refresh Store**:
   - Mọi callback ghi đè `dcc.Store` dùng chung (như `aw-catalog-store`) phải tái gán đầy đủ trường dẫn xuất (`catalog["can_edit"] = _can_edit_policies(ctx)`).
3. **Ngắn mạch callback đồng bộ nhiều output**:
   - So sánh `prev_locked` từ `State` và trả `(no_update,) * N` nếu trạng thái khóa không đổi; khi di chuyển chính cấp đang mở ở Inspector, chỉ cập nhật tiêu đề cấp thay vì re-mount toàn bộ 10 input.

## Prevention Checklist
- [ ] Callback nhận `Input({"type": ..., "idx": ALL}, ...)` và có `Output` render lại container chứa chính các `ALL` đó phải so sánh diff trước và chỉ re-render khi đổi cấu trúc thật sự.
- [ ] Không bọc `dcc.Loading` quanh Canvas chọn/di chuyển node tức thì.
- [ ] Mọi callback refresh `dcc.Store` giữ đủ các cờ quyền (`can_edit`, `can_delete`) mà các callback khác đọc từ store đó.
- [ ] Callback đồng bộ trạng thái khóa/hiển thị nhiều output (>5 outputs) phải kiểm tra `prev == next` để trả `no_update` khi không đổi.

## Verification
- Unit tests [test_page_approval_workflows.py](../../../tests/unit/test_page_approval_workflows.py): xác minh bấm lại bước đang chọn trả `no_update`, đổi toán tử cùng nhóm không re-render container `ALL`, và `cb_refresh_rule_catalog` giữ `can_edit is True`.
- Playwright E2E [test_approval_workflows_e2e.py](../../../tests/e2e/test_approval_workflows_e2e.py): bấm Cấp 2 (có `skip_condition`) → Cấp 1, đổi loại chứng từ, thêm/xóa điều kiện, di chuyển bước lên/xuống đều hoàn tất với `rAF < 1500 ms` và không kẹt spinner.

## Regression Guard
- `tests/unit/test_page_approval_workflows.py` (`test_step_select_and_skip_op_do_not_trigger_infinite_rerender_loop` và assertion `new_cat.get("can_edit") is True`).
- `tests/e2e/test_approval_workflows_e2e.py` (`aw:select-seed-step2-with-skip`, `aw:select-doc-type`, `aw:canvas-move-down`).

## Applicability
Áp dụng cho mọi trang Dash trong `app/ui/pages/` dùng pattern-matching `ALL` inputs, Visual Canvas tương tác hoặc `dcc.Store` chia sẻ metadata/quyền giữa nhiều callback.
