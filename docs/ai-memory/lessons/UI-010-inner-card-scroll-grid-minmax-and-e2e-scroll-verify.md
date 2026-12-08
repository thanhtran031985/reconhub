---
id: UI-010
title: Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử thực tế scrollTop của từng card nội bộ khi có nhiều phần tử
status: active
severity: high

scope:
  paths:
    - app/ui/pages/**
    - app/ui/assets/*.css
    - tests/e2e/**
  symbols:
    - grid-template-rows
    - overflow-y
    - scrollHeight
    - scrollTop
  excluded_paths:
    - tests/fixtures/**

technologies:
  - css
  - python
  - dash
  - dash-mantine-components
  - playwright

error_signatures:
  - inner card missing vertical scrollbar when many components added
  - css grid auto row stretches height 100% panel beyond overflow hidden parent
  - documentElement.scrollHeight <= innerHeight false green while cards clip bottom

root_cause_categories:
  - css-grid-implicit-auto-row-unbounded-height
  - e2e-outer-scroll-check-blind-to-clipped-inner-panels

provenance:
  source_type: task-review
  source_ref: 124-mail-studio-v2
  discovered_in_branch: feat/120-dataset-core-upload
  discovered_in_commit: e88e149
  created_by: ai-proposed-human-approved

evidence:
  - type: code
    ref: app/ui/assets/mail_studio.css
  - type: code
    ref: app/ui/pages/mail_template_studio.py
  - type: test
    ref: tests/e2e/test_mail_studio_v2_e2e.py

validity:
  last_verified_date: "2026-12-08"
  last_verified_branch: feat/120-dataset-core-upload
  last_verified_commit: e88e149
  expires_after_days: 180
  revalidate_when:
    - app/ui/assets/*.css
    - app/ui/layout/shell.py
    - tests/e2e/**

usage:
  retrieved_count: 1
  applied_count: 1
  prevented_issue_count: 1
  failed_application_count: 0
  last_retrieved: "2026-12-08"
  last_applied: "2026-12-08"
  last_result: applied_in_mail_studio_v2

automation:
  regression_guard: tests/e2e/test_mail_studio_v2_e2e.py
  ci_required: true

lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
    - UI-008
    - UI-009
  quarantine_reason: null
---

# UI-010: Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử thực tế scrollTop của từng card nội bộ khi có nhiều phần tử

## Context
Áp dụng cho mọi màn hình Fluent Compact / Master–Detail / Studio nhiều cột của ReconHub (`app/ui/pages/**`, `app/ui/assets/*.css`) nằm trong khung cố định `#_pages_content` (`height: 100%; overflow: hidden`) mà yêu cầu không cuộn cả trang ở `1366×768` và `1440×900`, chỉ cho phép từng card/panel con cuộn độc lập bên trong.

## Symptoms
- Khi màn hình mới mở với ít dữ liệu (2–3 khối), giao diện hiển thị vừa khít và bài test `document.documentElement.scrollHeight <= window.innerHeight` báo `PASSED`.
- Ngay khi người dùng thêm nhiều component hoặc mở khối có nhiều thuộc tính vượt chiều cao màn hình, **tất cả các card/cột đều bị cắt cụt phần đáy và hoàn toàn không xuất hiện thanh cuộn dọc (`scrollbar`)**.

## Error signatures
- `inner card missing vertical scrollbar when many components added`
- `css grid auto row stretches height 100% panel beyond overflow hidden parent`
- `documentElement.scrollHeight <= innerHeight false green while cards clip bottom`

## Root cause
1. **Nguyên nhân Mantine v8 `TabsPanel` không có `[data-active]` + CSS Grid `auto` row**:
   - Trong DMC 2.x (Mantine v8), chỉ `.mantine-Tabs-tab` mới có attribute `data-active="true"`, còn `.mantine-Tabs-panel` ẩn/hiện qua inline `style="display: none"` và **không hề có `[data-active]`**. Viết selector `.mantine-Tabs-panel[data-active]` khiến toàn bộ thuộc tính `flex: 1; min-height: 0; overflow-y: auto; padding: ...` hoàn toàn không được áp dụng, làm đứt chuỗi giới hạn chiều cao từ `Tabs` xuống lưới 3 cột bên dưới.
   - Trên container lưới nhiều cột (`display: grid; grid-template-columns: ...; flex: 1; min-height: 0; height: 100%; overflow: hidden`), nếu không khai báo tường minh `grid-template-rows: minmax(0, 1fr)`, hàng ngầm định của CSS Grid mặc định là `auto` (giãn theo `min-content` của cột cao nhất, ví dụ `1200px`). Khi đó `height: 100%` trên `.panel` con lấy theo chiều cao `1200px` của track lưới thay vì chiều cao viewport thực tế, khiến vùng `.panel-scroll` bên trong không bao giờ tràn so với `.panel` mà bị lớp cha `overflow: hidden` cắt cụt.
2. **Điểm mù khi test E2E**: Chỉ kiểm tra `document.documentElement.scrollHeight <= window.innerHeight` sẽ **luôn xanh giả (`false-green`)** vì `AppShellMain` và `#_pages_content` đã khóa `overflow: hidden` ở ngoài cùng, che giấu việc các card bên trong bị tràn đáy mà không có thanh cuộn.

## Why the previous approach failed
Chỉ kiểm thử giao diện ở trạng thái dữ liệu mẫu ít dòng và chỉ đo `scrollHeight` của `document.documentElement` nên không phát hiện được lỗi mất thanh cuộn nội bộ khi số lượng phần tử tăng lên.

## Immediate workaround
Không giảm kích thước font/padding làm chật giao diện; khóa đúng chiều cao track của CSS Grid và kiểm chứng `scrollTop` thực tế trên từng card.

## Permanent fix
- **Về CSS bố cục khung cố định**:
  - Trên mọi container CSS Grid một hàng chiếm phần chiều cao còn lại của trang: bắt buộc khai báo `grid-template-rows: minmax(0, 1fr); min-height: 0; height: 100%; max-height: 100%; overflow: hidden;`.
  - Trên từng vùng cuộn nội bộ của card (`.panel-scroll`, `.mantine-Tabs-panel[data-active]`, `.canvas-viewport`): đặt `display: block; flex: 1 1 0%; min-height: 0; overflow-y: auto; overflow-x: clip; scrollbar-gutter: stable;` kèm khoảng đệm đáy thoáng để phần tử cuối không dính mép dưới.
- **Về quy trình kiểm thử E2E phần Scroll**:
  - Bắt buộc bơm hoặc bấm thêm đủ số lượng phần tử (ví dụ ≥ 10 khối/dòng) để chiều cao nội dung chắc chắn vượt quá chiều cao viewport `1366×768`.
  - Kiểm chứng trực tiếp trên **từng vùng cuộn nội bộ của mọi card** đủ 4 điều kiện:
    1. `rect.bottom <= window.innerHeight + 2` (đáy card không tràn khỏi màn hình);
    2. `getComputedStyle(el).overflowY` thuộc `("auto", "scroll")`;
    3. `el.scrollHeight > el.clientHeight` (nội dung tràn bên trong vùng cuộn chứ không đẩy giãn card cha);
    4. Gán `el.scrollTop = 90` và xác nhận `el.scrollTop > 0` (cuộn dọc hoạt động thực sự).

## Prevention checklist
- Không bao giờ dùng selector `.mantine-Tabs-panel[data-active]` trong Mantine v8 (DMC 2.x); style trực tiếp `.mantine-Tabs-panel` (không gán `display` cứng để không đè inline `display: none` của tab ẩn, hoặc dùng `:not([style*="none"]):not([hidden])`).
- Mọi layout `display: grid` chia cột trong màn hình không cuộn trang đều phải có `grid-template-rows: minmax(0, 1fr)` và `min-height: 0` xuyên suốt từ root xuống vùng cuộn.
- Khi viết Playwright E2E cho bất kỳ màn hình Studio / Master–Detail nào, luôn có bước nạp dữ liệu vượt chiều cao màn hình và assert `el.scrollHeight > el.clientHeight` + `el.scrollTop > 0` cho tất cả các card có cuộn độc lập.

## Verification
- Chạy lệnh: `uv run pytest tests/e2e/test_mail_studio_v2_e2e.py -q`
- Kết quả mong đợi: ở `1366×768` sau khi thêm > 10 component, cả 3 card (`left`, `center`, `right`) đều đạt `bottomOk == True`, `scrollHeight > clientHeight` và `scrolledTop > 0`.

## Regression guard
- Kiểm thử tự động 4 điều kiện cuộn trên cả 3 card trong `tests/e2e/test_mail_studio_v2_e2e.py`.

## Applicability
- **Áp dụng khi**: xây dựng hoặc kiểm thử mọi màn hình nhiều cột/card có thanh cuộn nội bộ độc lập trong `app/ui/pages/**` và `tests/e2e/**`.
- **Không áp dụng khi**: trang/modal ngắn tự co theo nội dung hoặc chế độ responsive màn hình nhỏ (`< 900px`) chủ đích cho phép cuộn toàn trang.

## Related tasks and incidents
- Task liên quan: `124-mail-studio-v2`.

## Change history
- 2026-12-08: Khởi tạo và kích hoạt `UI-010` từ phản hồi thực tế của người dùng trên Mail Template Studio V2.
