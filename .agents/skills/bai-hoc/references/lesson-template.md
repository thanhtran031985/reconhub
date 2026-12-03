---
id: DOMAIN-NNN
title: Short actionable title in English or Vietnamese
status: draft
severity: medium

scope:
  paths:
    - app/example/**
  symbols:
    - example_symbol
  excluded_paths:
    - tests/fixtures/**

technologies:
  - python

error_signatures:
  - exact sanitized error substring

root_cause_categories:
  - category-slug

provenance:
  source_type: incident
  source_ref: INC-YYYYMMDD-NNN
  discovered_in_branch: feat/NN-slug
  discovered_in_commit: commit_sha
  created_by: ai-proposed-human-approved

evidence:
  - type: test
    ref: tests/unit/test_example.py

validity:
  last_verified_date: "YYYY-MM-DD"
  last_verified_branch: feat/NN-slug
  last_verified_commit: commit_sha
  expires_after_days: 180
  revalidate_when:
    - app/example/**

usage:
  retrieved_count: 0
  applied_count: 0
  prevented_issue_count: 0
  failed_application_count: 0
  last_retrieved: null
  last_applied: null
  last_result: null

automation:
  regression_guard: tests/unit/test_example.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons: []
  quarantine_reason: null
---

# DOMAIN-NNN: Tiêu đề bài học

## Context
Mô tả ngắn bối cảnh và vùng hệ thống xảy ra lỗi.

## Symptoms
- Hành vi quan sát được, test/chức năng bị lỗi và điều kiện xuất hiện.

## Error signatures
- Các chuỗi lỗi đã làm sạch dữ liệu nhạy cảm dùng để tra cứu.

## Root cause
Giải thích nguyên nhân gốc đã được kiểm chứng bằng bằng chứng.

## Why the previous approach failed
Nêu rõ giả định hoặc cách làm trước đó vì sao sai (không đổ lỗi cá nhân).

## Immediate workaround
Cách xử lý tạm thời nếu có (ghi rõ không phải permanent fix).

## Permanent fix
Cách khắc phục triệt để nguyên nhân gốc.

## Prevention checklist
- Các kiểm tra bắt buộc trước khi sửa code trong cùng phạm vi.

## Verification
- Lệnh kiểm tra, test case và kết quả mong đợi.

## Regression guard
- Automated guard (constraint, lint, unit/integration/E2E test, CI check) hoặc lý do chưa tự động hóa được.

## Applicability
- Khi nào áp dụng và khi nào không áp dụng.

## Related tasks and incidents
- Liên kết tới task, incident hoặc commit liên quan.

## Change history
- YYYY-MM-DD: Khởi tạo bài học.
