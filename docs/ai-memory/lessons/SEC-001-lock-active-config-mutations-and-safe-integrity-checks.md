---
id: SEC-001
title: Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI và tránh khóa chết khi kiểm tra SHA-256
status: active
severity: high

scope:
  paths:
    - app/services/**
    - app/ui/pages/**
    - tests/unit/test_*service*.py
  symbols:
    - update_approval_policy
    - delete_approval_policy
    - act_on_approval_step
    - _is_policy_editable
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python
  - sqlalchemy
  - dash
  - pydantic

error_signatures:
  - active approval policy can still be edited or deleted without pausing first
  - snapshot sha256 mismatch permanently deadlocks document by blocking send_back and reject
  - partial quorum or all approval updates instance without optimistic expected_row_version check

root_cause_categories:
  - missing-server-side-active-state-mutation-lock
  - overly-broad-integrity-guard-blocking-recovery-actions
  - missing-optimistic-lock-on-partial-state-update

provenance:
  source_type: user-feedback
  source_ref: 132-approval-workflow-core
  discovered_in_branch: feat/132-approval-workflow-core
  discovered_in_commit: 7138b11
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/services/approval_workflow.py
  - type: code
    ref: app/ui/pages/approval_workflows.py
  - type: test
    ref: tests/unit/test_approval_workflow_service.py
  - type: test
    ref: tests/unit/test_page_approval_workflows.py

validity:
  last_verified_date: "2026-12-10"
  last_verified_branch: feat/132-approval-workflow-core
  last_verified_commit: 7138b11
  expires_after_days: 180
  revalidate_when:
    - app/services/approval_workflow.py
    - app/ui/pages/approval_workflows.py
    - tests/unit/test_approval_workflow_service.py

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 3
  failed_application_count: 0
  last_retrieved: "2026-12-10"
  last_applied: "2026-12-10"
  last_result: enforced_active_policy_lock_and_sha256_recovery_and_optimistic_lock

automation:
  regression_guard: tests/unit/test_approval_workflow_service.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-015
  quarantine_reason: null
---

# SEC-001: Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI và tránh khóa chết khi kiểm tra SHA-256

## Context
Áp dụng cho các cấu hình vận hành đang ở trạng thái kích hoạt (`IS_ACTIVE = 'Y'`, như quy trình phê duyệt, template, kênh nạp) và các luồng phê duyệt có kiểm tra toàn vẹn nội dung (`SNAPSHOT_SHA256`) kèm cập nhật đồng thời (`ROW_VERSION`).

## Symptoms
- Quy trình phê duyệt đang ở trạng thái `Đang bật` vẫn cho phép chỉnh sửa trực tiếp hoặc bấm Xóa, tiềm ẩn rủi ro sửa/xóa nhầm cấu hình đang chạy thực tế.
- Nếu chứng từ bị lệch `SNAPSHOT_SHA256` ngoài luồng và hàm duyệt kiểm tra hash cho mọi hành động, cả `Trả về sửa` lẫn `Từ chối` đều bị chặn gây khóa chết hồ sơ.
- Nhánh ghi nhận chữ ký bán phần (`ALL`/`QUORUM`) cập nhật `RECON_APPROVAL_INSTANCE` không truyền `expected_row_version`, có nguy cơ ghi đè khi 2 người duyệt bấm cùng lúc.

## Root Cause
- Chỉ kiểm tra quyền vai trò (`ADMIN`) mà thiếu kiểm tra điều kiện trạng thái bản ghi (`existing["is_active"]`) ở cả tầng Service (`update_approval_policy`, `delete_approval_policy`) lẫn UI (`_is_policy_editable`).
- Áp đặt guard `SNAPSHOT_SHA256` lên cả hành động khắc phục (`SEND_BACK`, `REJECT`) thay vì chỉ chặn hành động phê duyệt (`APPROVE`).

## Permanent Fix
1. **Khóa sửa/xóa bản ghi đang bật ở cả Server lẫn UI**:
   - Trong `app/services/approval_workflow.py`: `update_approval_policy` và `delete_approval_policy` trả lỗi `APPROVAL_INVALID_STATE` khi `existing["is_active"] == True`, hướng dẫn người dùng bấm `Tạm ngưng` trước (hoặc dùng `Nhân bản`).
   - Trên UI: khóa toàn bộ form, nút `Lưu`, nút `Xóa` và thao tác sửa Canvas khi `persisted_is_active` là `True`; vẫn cho phép bấm chọn node để xem chi tiết chỉ đọc, `Nhân bản`, `Mô phỏng thử` và `Tạm ngưng`.
2. **Bảo toàn đường thoát khi lệch SHA-256 & khóa lạc quan toàn phần**:
   - Chỉ kiểm tra `SNAPSHOT_SHA256` ở nhánh `dto.action == "APPROVE"`; vẫn cho phép `SEND_BACK`/`REJECT` khi lệch hash.
   - Mọi lệnh `update_instance` (kể cả ký bán phần `ALL`/`QUORUM`) đều truyền `expected_row_version` và trả `CONFLICT` nếu có tranh chấp đồng thời.

## Prevention Checklist
- [ ] Mọi cấu hình có trạng thái `Đang bật` / `Nháp` cần cân nhắc khóa sửa/xóa khi đang bật ở cả Service (trả mã lỗi rõ ràng) lẫn UI (nút bị `disabled`).
- [ ] Mọi kiểm tra toàn vẹn hash/checksum chỉ chặn thao tác chốt/phê duyệt, không khóa chết đường trả về sửa hoặc từ chối.
- [ ] Mọi lệnh `UPDATE` bản ghi có `ROW_VERSION` (bao gồm nhánh cập nhật bán phần) phải truyền `expected_row_version`.

## Verification
- Unit tests [test_approval_workflow_service.py](../../../tests/unit/test_approval_workflow_service.py): xác minh `update_approval_policy` và `delete_approval_policy` bị chặn với `APPROVAL_INVALID_STATE` khi đang bật và thành công sau khi `Tạm ngưng`; xác minh lệch SHA-256 chặn `APPROVE` nhưng cho `SEND_BACK`.
- E2E [test_approval_workflows_e2e.py](../../../tests/e2e/test_approval_workflows_e2e.py): kiểm tra `Bật quy trình` khóa Lưu/Xóa/Input → `Tạm ngưng` mở khóa lại.

## Regression Guard
- `tests/unit/test_approval_workflow_service.py` (test khóa sửa/xóa policy đang bật, test lệch SHA-256 và test xung đột `expected_row_version`).
- `tests/unit/test_page_approval_workflows.py` (`test_active_policy_locks_edit_and_delete_until_paused`).

## Applicability
Áp dụng cho mọi service trong `app/services/` quản lý cấu hình đang hoạt động hoặc luồng phê duyệt/chốt dữ liệu có nhiều người dùng tác động đồng thời.
