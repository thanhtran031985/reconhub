---
id: CAND-CSS-001
target_lesson_id: CSS-001
title: Tránh đặt overflow-x hidden gây phát sinh thanh cuộn dọc ngoài ý muốn (ưu tiên overflow-x clip)
status: candidate
severity: medium

scope:
  paths:
    - app/ui/assets/*.css
    - app/ui/**
  symbols:
    - overflow-x
  excluded_paths: []

technologies:
  - css
  - dash-mantine-components

error_signatures:
  - scrollHeight > innerHeight
  - unexpected vertical scrollbar

root_cause_categories:
  - css-overflow-axis-coupling

source_incidents: []
compared_lessons: []
created_at: "2026-12-02"
next_review_date: "2027-03-02"
created_by: ai-proposed
---

# CAND-CSS-001: Tránh đặt overflow-x hidden gây phát sinh thanh cuộn dọc ngoài ý muốn (ưu tiên overflow-x clip)

## Root cause hypothesis
Theo đặc tả CSS Overflow, khi đặt `overflow-x: hidden` trên một phần tử đang có `overflow-y: visible` (mặc định), trình duyệt tự động tính toán lại `overflow-y` thành `auto`. Nếu phần tử con có âm margin của Mantine Grid, đổ bóng hoặc viền sát mép vài pixel, một thanh cuộn dọc phụ ngoài ý muốn sẽ xuất hiện, vi phạm quy chuẩn khung màn hình không cuộn trang của ReconHub. Dùng `overflow-x: clip` cắt tràn ngang mà không tạo scroll container dọc.

## Current evidence
- Trong `app/ui/assets/custom.css` (dòng `.rlov-detail .mantine-Grid-root`), dự án đã chủ động dùng `overflow-x: clip;` để triệt tiêu tràn ngang từ âm margin của `dmc.Grid` mà không sinh thanh cuộn dọc phụ.
- Rule `.agents/rules/ui-dash.md` yêu cầu ở `1366×768` và `1440×900`: `document.documentElement.scrollHeight <= innerHeight` và không có cuộn ngang.

## Missing evidence
- Chưa có incident cụ thể ghi lại màn hình bị lỗi do `overflow-x: hidden` và chưa có bài test layout chuyên biệt so sánh hai trục cuộn cho quy tắc này.

## Promotion conditions
- Bổ sung hoặc liên kết trực tiếp Playwright layout assertion kiểm tra độc lập `scrollWidth <= clientWidth` và không sinh nested vertical scrollbar ngoài `ScrollArea`.
- Duyệt kích hoạt thành `CSS-001` (`active`).

## Proposed prevention checklist
- Khi chỉ muốn cắt phần tràn ngang (như negative margin của `dmc.Grid`), ưu tiên `overflow-x: clip` thay vì `overflow-x: hidden`.
- Chỉ đặt `overflow-y: auto` trên vùng cuộn chủ đích (`dmc.ScrollArea` hoặc class `.rlov-scroll` có `flex: 1; min-height: 0`).

## Compared lessons
- Không trùng với lesson/candidate nào hiện có (`duplicate_score < 0.20`).
