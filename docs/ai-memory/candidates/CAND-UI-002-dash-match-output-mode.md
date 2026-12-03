---
id: CAND-UI-002
target_lesson_id: UI-002
title: Không trộn output pattern-matching MATCH với output đơn tĩnh trong cùng nhánh xử lý mơ hồ
status: candidate
severity: medium

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
  symbols:
    - dash.MATCH
  excluded_paths: []

technologies:
  - python
  - dash

error_signatures:
  - Wildcard callback output mismatch
  - MATCH output mixed with static output

root_cause_categories:
  - dash-pattern-matching-callback

source_incidents: []
compared_lessons:
  - UI-001
created_at: "2026-12-02"
next_review_date: "2027-03-02"
created_by: ai-proposed
---

# CAND-UI-002: Không trộn output pattern-matching MATCH với output đơn tĩnh trong cùng nhánh xử lý mơ hồ

## Root cause hypothesis
Trong Dash, callback dùng `Output({"type": ..., "k": MATCH}, ...)` yêu cầu mọi `Output` có wildcard phải khớp cùng khóa định danh `MATCH`, và giá trị trả về phân nhánh theo kiểu ngữ nghĩa rõ ràng thay vì đoán qua chuỗi ID. Khi gộp chung callback cập nhật phần tử `MATCH` với output ngoài ngữ cảnh hoặc phân nhánh bằng string matching lỏng lẻo, Dash dễ sinh lỗi mismatch hoặc cập nhật sai phần tử.

## Current evidence
- Repository hiện đang dùng `dash.MATCH` tách biệt sạch sẽ trong `app/ui/pages/lookups.py` (`lookups-toggle-code-switch`) và `app/ui/pages/report_studio.py` (`handle_pm_lov_type_switch`).

## Missing evidence
- Chưa có bản ghi incident hoặc commit lỗi cụ thể trong lịch sử Git của repository tái hiện lỗi trộn `MATCH` với output thường.
- Chưa có unit test chuyên biệt kiểm chứng regression cho trường hợp này.

## Promotion conditions
- Bổ sung ít nhất 1 incident thực tế hoặc test tái hiện hành vi lỗi và kiểm chứng cách tách callback.
- Được người dùng/maintainer phê duyệt chuyển sang `UI-002` (`active`).

## Proposed prevention checklist
- Giữ các callback dùng `MATCH` chỉ điều khiển các phần tử con cùng khóa wildcard (ví dụ ẩn/hiện khung con theo loại).
- Phân nhánh theo kiểu dữ liệu / enum tường minh thay vì khớp chuỗi con trên component ID.

## Compared lessons
- `UI-001`: `duplicate_score < 0.40` (cùng công nghệ Dash nhưng khác hoàn toàn nguyên nhân gốc và cơ chế phòng tránh).
