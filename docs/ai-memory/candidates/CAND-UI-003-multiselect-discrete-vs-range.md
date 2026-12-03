---
id: CAND-UI-003
target_lesson_id: UI-003
title: Giữ hai giá trị chọn từ dmc.MultiSelect là tập rời rạc (IN), không ép nhầm thành khoảng từ–đến (BETWEEN)
status: candidate
severity: high

scope:
  paths:
    - app/services/report_param.py
    - app/ui/components/report_widgets.py
  symbols:
    - dmc.MultiSelect
    - _validate_resolved_value
  excluded_paths: []

technologies:
  - python
  - dash-mantine-components

error_signatures:
  - cần đúng 2 giá trị (từ – đến)
  - giá trị đầu phải <= giá trị cuối

root_cause_categories:
  - discrete-selection-coerced-to-range

source_incidents: []
compared_lessons:
  - UI-001
created_at: "2026-12-02"
next_review_date: "2027-03-02"
created_by: ai-proposed
---

# CAND-UI-003: Giữ hai giá trị chọn từ dmc.MultiSelect là tập rời rạc (IN), không ép nhầm thành khoảng từ–đến (BETWEEN)

## Root cause hypothesis
Khi người dùng chọn đúng 2 mục rời rạc trong `dmc.MultiSelect` (ví dụ `["HN", "HCM"]`), giá trị trả về là mảng 2 phần tử. Nếu tầng chuẩn hóa tham số kiểm tra `len(value) == 2` hoặc đặt điều kiện `op == "BETWEEN"` trước `control_type == "MULTI_SELECT"` (hoặc cho phép gán nhầm toán tử `BETWEEN` cho `MULTI_SELECT`), mảng 2 phần tử độc lập sẽ bị hiểu nhầm thành khoảng `[from, to]` và lấy luôn các giá trị nằm giữa.

## Current evidence
- Trong `app/services/report_param.py` (`_normalize_pair` và `_validate_resolved_value`), nhánh `if control_type == "DATE_RANGE" or op == "BETWEEN":` nhận `isinstance(value, (list, tuple)) and len(value) == 2` đứng trước nhánh `if op == "IN" or control_type == "MULTI_SELECT":`.
- E2E test `tests/e2e/test_shared_lov_e2e.py` kiểm tra chọn 2 mục rời rạc (`Hà Nội`, `TP. HCM`) với toán tử `IN`.

## Missing evidence
- Chưa có incident ghi nhận trường hợp cấu hình thực tế làm `MULTI_SELECT` bị biến thành `BETWEEN` và chưa có unit test chặn tổ hợp `control_type="MULTI_SELECT"` kèm `filter_operator="BETWEEN"` khi lưu tham số.

## Promotion conditions
- Bổ sung unit test với 2 giá trị không liên tiếp trong `MultiSelect` khẳng định kết quả lọc chỉ chứa đúng 2 phần tử rời rạc, không sinh khoảng giữa.
- Duyệt kích hoạt thành `UI-003` (`active`).

## Proposed prevention checklist
- Phân biệt kiểu ngữ nghĩa theo `control_type` (`MULTI_SELECT` luôn là tập rời rạc `IN`, `DATE_RANGE` mới là khoảng) thay vì đoán theo `len(list) == 2`.
- Khi validate cấu hình tham số, không cho phép gán `filter_operator = "BETWEEN"` cho `control_type = "MULTI_SELECT"`.

## Compared lessons
- `UI-001`, `CAND-UI-002`: `duplicate_score < 0.30` (khác vùng nghiệp vụ tham số và nguyên nhân gốc).
