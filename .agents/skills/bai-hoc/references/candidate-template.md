---
id: CAND-DOMAIN-NNN
target_lesson_id: DOMAIN-NNN
title: Tiêu đề ứng viên bài học
status: candidate
severity: medium

scope:
  paths:
    - app/example/**
  symbols: []
  excluded_paths: []

technologies:
  - python

error_signatures:
  - sanitized error pattern

root_cause_categories:
  - category-slug

source_incidents: []
compared_lessons: []
created_at: "YYYY-MM-DD"
next_review_date: "YYYY-MM-DD"
created_by: ai-proposed
---

# CAND-DOMAIN-NNN: Tiêu đề ứng viên bài học

## Root cause hypothesis
Giả thuyết nguyên nhân gốc dựa trên quan sát hiện tại.

## Current evidence
- Các file, đoạn mã, cấu hình hoặc incident hiện có trong repository.

## Missing evidence
- Những bằng chứng còn thiếu (test tái hiện, incident thực tế, permanent fix hoặc regression guard).

## Promotion conditions
- Đủ tối thiểu 1 bằng chứng xác minh nguyên nhân gốc và 1 lần kiểm chứng permanent fix.
- Có regression guard tự động hoặc giải thích hợp lý.
- Có phê duyệt của người dùng/maintainer cho lần kích hoạt đầu tiên lên `active`.

## Proposed prevention checklist
- Kiểm tra đề xuất (chỉ mang tính tham khảo, chưa dùng làm rule bắt buộc).

## Compared lessons
- Đối chiếu với các lesson/candidate hiện hữu và `duplicate_score`.
