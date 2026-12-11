---
id: E2E-001
title: Khóa chiều cao khung root bằng calc tường minh và kiểm thử cuộn 2D thực tế trên từng vùng cuộn nội bộ trong Playwright E2E
status: active
severity: high
scope:
  paths:
  - tests/e2e/**
  - app/ui/assets/*.css
  - app/ui/assets/*.js
  symbols:
  - .tabulator-tableholder
  - .kb-page-root
  - .kb-tab-scroll
  - scrollLeft
  - scrollTop
  - AppShellMain
  excluded_paths:
  - tests/fixtures/**
technologies:
- playwright
- css
- tabulator
- javascript
error_signatures:
- tabulator-tableholder bottom and horizontal scrollbar clipped by max-height overflow hidden
- appshellmain min-height 100dvh breaks height 100 percent percentage chain
- dcc.loading wrapper div height auto breaks flex min-height 0 before tabulator
- e2e scrollLeft horizontal column end check missing while right columns clip
root_cause_categories:
- explicit-viewport-height-missing-under-min-height-parent
- tabulator-horizontal-scrollbar-bottom-clipping
- e2e-missing-2d-scrollTop-scrollLeft-last-row-last-col-check
provenance:
  source_type: task-review
  source_ref: 1000-ai-playbook-deep-blueprint-and-scroll-guard
  discovered_in_branch: feat/1000-ai-playbook-deep-blueprint-and-scroll-guard
  discovered_in_commit: be66d66
  created_by: ai-proposed-human-approved
evidence:
- type: code
  ref: app/ui/assets/custom.css
- type: code
  ref: app/ui/assets/ai_playbook.js
- type: test
  ref: tests/e2e/test_ai_playbook_e2e.py
validity:
  last_verified_date: '2026-12-11'
  last_verified_branch: feat/1000-ai-playbook-deep-blueprint-and-scroll-guard
  last_verified_commit: be66d66
  expires_after_days: 180
  revalidate_when:
  - tests/e2e/**
  - app/ui/assets/custom.css
  - app/ui/assets/ai_playbook.js
usage:
  retrieved_count: 0
  applied_count: 0
  prevented_issue_count: 0
  failed_application_count: 0
  last_retrieved: null
  last_applied: null
  last_result: null
automation:
  regression_guard: tests/e2e/test_ai_playbook_e2e.py
  ci_required: true
lifecycle:
  supersedes: []
  superseded_by: null
  related_lessons:
  - UI-010
  - UI-012
  quarantine_reason: null
---

# E2E-001: Khóa chiều cao khung root bằng calc tường minh và kiểm thử cuộn 2D thực tế trên từng vùng cuộn nội bộ trong Playwright E2E

## Context
Áp dụng cho mọi màn hình khung cố định (`AppShellMain` trong `app/ui/layout/`) có bảng Tabulator (`.tabulator-tableholder`), bảng chi tiết, vùng preview code `<pre>` hoặc vùng cuộn tab (`.kb-tab-scroll`) và mọi bộ test Playwright E2E (`tests/e2e/**`) kiểm thử bố cục ở `1440×900` và `1366×768` khi mở sidebar trái.

## Symptoms
- Bảng Tabulator có nhiều dữ liệu (58+ dòng) hoặc nhiều cột bị cắt cụt phần đáy trong vùng nhìn, không thấy dòng cuối và mất luôn thanh cuộn ngang (`horizontal scrollbar`) nằm ở mép dưới `.tabulator-tableholder`.
- Các cột bên phải hoặc nội dung rộng trong `<pre>` / bảng chi tiết bị xén mép phải nhưng trang ngoài không có thanh cuộn và test E2E chỉ đo `document.documentElement.scrollHeight <= window.innerHeight` vẫn báo `PASSED`.
- Khi bọc `#...-grid` bằng `dcc.Loading`, container bảng mất ràng buộc chiều cao và phình theo tổng chiều cao nội dung thay vì cuộn bên trong `.tabulator-tableholder`.

## Error signatures
- `tabulator-tableholder bottom and horizontal scrollbar clipped by max-height overflow hidden`
- `appshellmain min-height 100dvh breaks height 100 percent percentage chain`
- `dcc.loading wrapper div height auto breaks flex min-height 0 before tabulator`
- `e2e scrollLeft horizontal column end check missing while right columns clip`

## Root cause
1. **Đứt chuỗi chiều cao dưới `AppShellMain` (`min-height: 100dvh`) và `dcc.Loading`**:
   - `AppShellMain` của Mantine chỉ đặt `min-height: 100dvh` mà không đặt `height` xác định. Khi `.page-root` (như `.kb-page-root` trong `app/ui/assets/custom.css`) khai báo `height: 100%; max-height: calc(100vh - var(--size-header) - var(--space-20)); display: grid; grid-template-rows: auto minmax(0, 1fr); overflow: hidden;`, giá trị phần trăm `height: 100%` không có tham chiếu chiều cao xác định từ cha nên bị trình duyệt quy về `auto`.
   - Khi bên trong có `dcc.Loading` chèn thêm thẻ `div` trung gian mặc định `height: auto` bao quanh `#...-grid`, track `1fr` bị kéo giãn theo toàn bộ chiều cao nội dung (58+ dòng) rồi bị `max-height` + `overflow: hidden` ở `.page-root` cắt cụt phần đáy `.tabulator-tableholder` và cắt luôn thanh cuộn ngang ở đáy bảng.
2. **Kiểm tra E2E một chiều gây xanh giả (`false-green`)**:
   - Test E2E chỉ kiểm tra `document.documentElement.scrollHeight <= window.innerHeight` và `document.documentElement.scrollWidth <= window.innerWidth` luôn báo xanh giả vì `overflow: hidden` trên `.page-root` và `#_pages_content` đã che giấu hoàn toàn việc `.tabulator-tableholder`, `<pre>` hoặc `.kb-tab-scroll` bị cắt đáy hoặc xén cột phải.

## Why the previous approach failed
Cách viết cũ dựa vào `height: 100%` kết hợp `max-height` để giới hạn khung trang và chỉ kiểm tra kích thước tổng thể của `document.documentElement` trong E2E, bỏ qua việc xác minh hình học (`getBoundingClientRect`), khả năng cuộn tới dòng cuối (`scrollTop`) và khả năng nhìn/cuộn tới cột cuối bên phải (`scrollLeft` và vị trí scrollbar ngang) trên từng vùng cuộn nội bộ.

## Immediate workaround
Không thu nhỏ font hay ẩn bớt cột để né tràn; bắt buộc đặt `height` tường minh bằng `calc(...)` trên `.page-root`, nối liền chuỗi `flex: 1 1 0%; min-height: 0` qua mọi lớp bọc (kể cả `dcc.Loading`), và nâng cấp assertion cuộn 2D trong Playwright E2E.

## Permanent fix
1. **CSS khung root và chuỗi flex tới Tabulator / vùng cuộn**:
   - Khung root màn hình cố định phải dùng `height: calc(100vh - var(--size-header) - var(--space-24))` tường minh (không dùng `height: 100%; max-height: ...`).
   - Giữ chuỗi `flex: 1 1 0%; min-height: 0; min-width: 0` liền mạch từ `.workspace` / `.pane` qua mọi `div` bọc trung gian (bao gồm wrapper của `dcc.Loading` và `.dash-loading`) xuống tới tận container Tabulator (`.tabulator`, `.tabulator-tableholder`) hoặc vùng cuộn nội bộ.
2. **Quy tắc bắt buộc cho mọi bài test Playwright E2E (từ nay về sau)**:
   - Chạy kiểm chứng trên cả `1440×900` và `1366×768` trong trạng thái **đang mở sidebar trái**.
   - **Không** chỉ đo `document.documentElement.scrollHeight <= innerHeight` hay `scrollWidth <= innerWidth`.
   - Bắt buộc seed đủ dữ liệu nhiều dòng và nội dung dài/rộng, sau đó kiểm chứng thực tế trên **từng vùng cuộn nội bộ** (Tabulator `.tabulator-tableholder`, bảng chi tiết, vùng preview code `<pre>`, `.kb-tab-scroll` / tab scroll) đủ 3 tiêu chí 2D:
     - **(a) Không cắt khung nhìn**: `rect.bottom <= window.innerHeight + 2` và `rect.right <= window.innerWidth + 2`.
     - **(b) Cuộn dọc tới phần tử cuối (`scrollHeight > clientHeight`)**: gán/cuộn `scrollTop` xuống đáy (`scrollHeight - clientHeight`), assert `scrollTop > 0` và xác nhận dòng hoặc phần tử cuối cùng thực sự cuộn vào trong khung nhìn của container (`lastRect.bottom <= containerRect.bottom + 2`).
     - **(c) Kiểm tra toàn vẹn chiều ngang & cột cuối bên phải**: hoặc nằm gọn không tràn ngang (`scrollWidth <= clientWidth + 2` và mép phải cột header/cell cuối `<= holderRect.right + 2`), hoặc nếu thiết kế có cuộn ngang có chủ đích thì phải kéo được `scrollLeft > 0` tới sát cột cuối (`lastColRect.right <= holderRect.right + 2`) và thanh scrollbar ngang ở đáy bảng nằm trọn trong viewport (`holderRect.bottom <= window.innerHeight + 2`) không bị che khuất.

## Prevention checklist
- Tuyệt đối không dùng cặp `height: 100%; max-height: calc(...)` cho `.page-root` đặt trong `AppShellMain` có `min-height: 100dvh`; luôn dùng `height: calc(100vh - var(--size-header) - var(--space-24))` tường minh.
- Khi thêm `dcc.Loading` hoặc container bọc quanh Tabulator / AgGrid / vùng cuộn, phải kiểm tra trên DOM thật mọi `div` sinh ra giữa `.pane` và `.tabulator-tableholder` đều có `flex: 1 1 0%; min-height: 0; height: 100%` (hoặc cấu hình `parent_style` / class CSS tương ứng).
- Mọi bài Playwright E2E cho trang Dashboard/Studio/Master–Detail đều phải có helper kiểm thử cuộn 2D (`scrollTop` tới dòng cuối + `scrollLeft`/mép phải cột cuối + `rect.bottom`/`rect.right` trong viewport) ở cả `1440×900` và `1366×768` khi mở sidebar trái.

## Verification
- Chạy `uv run pytest tests/e2e/test_ai_playbook_e2e.py -q`
- Kết quả mong đợi: tại cả `1440×900` và `1366×768` (sidebar trái đang mở), `#kb-master-grid .tabulator-tableholder`, bảng chi tiết, vùng `<pre>` và `.kb-tab-scroll` đều đạt `rect.bottom <= window.innerHeight + 2`, `rect.right <= window.innerWidth + 2`, cuộn `scrollTop` tới được dòng/phần tử cuối cùng và mép phải cột cuối hoặc `scrollLeft` hoạt động không bị cắt scrollbar ngang.

## Regression guard
- Kiểm thử tự động cuộn 2D và kiểm tra biên viewport trên các vùng cuộn nội bộ trong `tests/e2e/test_ai_playbook_e2e.py` (`ci_required: true`).

## Applicability
- **Áp dụng khi**: thiết kế layout CSS khung cố định dưới `AppShellMain` hoặc viết/duy trì Playwright E2E cho mọi màn hình có Tabulator, bảng chi tiết, khối `<pre>` hoặc vùng cuộn nội bộ (`tests/e2e/**`, `app/ui/assets/*.css`, `app/ui/assets/*.js`).
- **Không áp dụng khi**: trang ngắn dạng biểu mẫu cuộn toàn trang ở màn hình nhỏ (`< 900px`) hoặc trang không có vùng cuộn nội bộ.

## Related tasks and incidents
- Task liên quan: `999-ai-playbook`, `1000-ai-playbook-deep-blueprint-and-scroll-guard`.
- Bài học liên quan: `UI-010`, `UI-012`.

## Change history
- 2026-12-11: Khởi tạo và kích hoạt `E2E-001` theo yêu cầu chuẩn hóa kiểm thử cuộn 2D nội bộ và chiều cao viewport tường minh ở Task 1000.
