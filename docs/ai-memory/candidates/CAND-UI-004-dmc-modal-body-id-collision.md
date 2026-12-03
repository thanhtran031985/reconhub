---
id: CAND-UI-004
target_lesson_id: UI-004
title: Tránh đặt ID hậu tố -body cho container bên trong dmc.Modal để không trùng slot nội bộ Mantine
status: candidate
severity: medium

scope:
  paths:
    - app/ui/pages/**
    - app/ui/components/**
  symbols:
    - dmc.Modal
    - -body
    - -content
  excluded_paths: []

technologies:
  - dash
  - dash-mantine-components

error_signatures:
  - duplicate element id modal-body
  - modal inner scrollbar unintended

root_cause_categories:
  - dmc-modal-slot-id-collision

source_incidents:
  - 113-semantic-viewer-sql-chart-layout

compared_lessons: []
created_at: "2026-12-03"
next_review_date: "2027-03-03"
created_by: ai-proposed
---

# CAND-UI-004: Tránh đặt ID hậu tố -body cho container bên trong dmc.Modal để không trùng slot nội bộ Mantine

## Root cause hypothesis
Mantine v8 (`dash-mantine-components` 2.x) tự động gán thuộc tính `id="<modal-id>-body"` (cũng như `-header`, `-title`, `-content`) cho phần thân nội bộ của `dmc.Modal`. Nếu ứng dụng tiếp tục đặt `html.Div(id="<modal-id>-body")` làm `children` của Modal đó, DOM sẽ có 2 phần tử trùng ID, làm callback/CSS target nhầm vào wrapper ngoài hoặc phát sinh vùng cuộn kép.

## Current evidence
- Trong `app/ui/pages/report_viewer.py` (task `113-semantic-viewer-sql-chart-layout`), `#viewer-chart-modal` từng dùng `html.Div(id="viewer-chart-modal-body")` cùng với `maxHeight: 72vh; overflowY: auto`, gây trùng ID slot của Mantine Modal và làm Modal Chart luôn hiện thanh cuộn.
- Đã sửa thống nhất sang hậu tố `-content` (`viewer-chart-modal-content`, `viewer-matrix-modal-content`, `viewer-kpi-modal-content`) và được kiểm chứng bằng unit test `test_chart_modal_no_inner_scroll_wrapper_for_single_chart` trong `tests/unit/test_report_viewer_semantic.py` và E2E `tests/e2e/test_report_studio_e2e.py`.

## Missing evidence
- Cần kiểm tra các Modal khác trong hệ thống và phê duyệt kích hoạt từ người dùng/maintainer để nâng lên `UI-004` (`active`).

## Promotion conditions
- Rà soát hoặc thêm guard không trùng hậu tố `-body` trên các `dmc.Modal` khác trong `app/ui/`.
- Duyệt kích hoạt thành `UI-004` (`active`).

## Proposed prevention checklist
- Khi cần đặt ID cho `children` của `dmc.Modal(id="xyz")`, dùng `id="xyz-content"` (hoặc tên khác như `xyz-container`), không dùng `id="xyz-body"` hoặc `id="xyz-header"`.
- Khi modal chỉ cần xếp chồng dọc các thẻ card, dùng `dmc.Stack` thay vì `dmc.Grid` để tránh margin âm gây tràn ngang/cuộn thừa.

## Compared lessons
- Khác với `UI-001` (import chéo Dash page) và `CAND-CSS-001` (axis coupling của `overflow-x: hidden`); sẽ đối chiếu lại bằng `detect_duplicates.py`.
