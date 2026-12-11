# Project Learning Memory (V2)

Kho tri thức kỹ thuật có kiểm soát của dự án ReconHub (Git-native, source-linked, evidence-based, human-governed). Đây không phải huấn luyện lại mô hình AI mà là cơ sở tri thức đối chiếu bằng chứng thực tế trong repository.

## 1. Quy trình tra cứu trước khi làm task (`/bai-hoc tra-cuu`)
1. Đọc bảng **Active lessons** bên dưới (progressive loading — không đọc toàn bộ thư mục `lessons/`).
2. Đối chiếu file/glob dự kiến sửa (`docs/ai-memory/by-source/`), công nghệ, error signature và loại task; hoặc chạy `uv run python .agents/skills/bai-hoc/scripts/search_lessons.py --path <path> --tech <tech>`.
3. Chỉ mở các file bài học `active` phù hợp; kiểm tra `validity` trước khi áp dụng. Không dùng `candidate`, `stale`, `needs-revalidation`, `quarantined` làm rule bắt buộc.
4. Đưa `Applicable lessons`, `Pre-implementation checks` và `Planned regression guards` vào kế hoạch task.

## 2. Quy trình ghi nhận sau khi sửa lỗi (`/bai-hoc ghi`)
1. Xác minh nguyên nhân gốc và permanent fix bằng test/log sạch/diff thật; tuyệt đối không ghi dữ liệu nhạy cảm.
2. Kiểm tra trùng bằng `detect_duplicates.py` (`>= 0.80` cập nhật bài cũ; `0.60–0.79` so sánh chờ duyệt; `< 0.60` đề xuất mới).
3. Sự cố đơn lẻ ghi vào `incidents/YYYY/`; mẫu có tiềm năng tái sử dụng nhưng thiếu bằng chứng hoặc chưa có người duyệt lần đầu ghi vào `candidates/`.
4. Ưu tiên bổ sung automated regression guard (constraint → lint → unit/integration/E2E test → CI) hơn tài liệu thuần túy.
5. Chạy `uv run poe memory-reindex` và `uv run poe memory-check` (tự rollback nếu validator lỗi).

## 3. Quy ước ID & Trạng thái
- **Domain ID** (cố định, không tái sử dụng): `UI-NNN`, `CSS-NNN`, `DB-NNN`, `API-NNN`, `SQL-NNN`, `E2E-NNN`, `SEC-NNN`, `PERF-NNN`, `ARCH-NNN`.
- **Status**: `draft` · `candidate` · `active` · `needs-revalidation` · `stale` · `superseded` · `quarantined` · `archived`.
- **Chính sách index**: tối đa `200` dòng, tóm tắt ≤ `240` ký tự, tối đa `30` active lessons mỗi nhóm.

## 4. Active lessons
<!-- LESSON_INDEX_START -->
| ID | Area | Scope/Trigger | Summary | Severity | Last verified |
|---|---|---|---|---|---|
| [API-001](lessons/API-001-passthrough-user-configured-payload-without-hardcode.md) | Python | `app/services/api_connector.py`, `app/services/integration_flow.py` | Giữ nguyên vẹn payload và query REST API theo cấu hình người dùng, không tự chèn hoặc ghi đè page_size | High | 2026-12-07 |
| [DB-002](lessons/DB-002-oracle-sqlite-migration-chunked-in-and-post-commit-notify.md) | Python | `migrations/versions/**`, `app/repo/**` | Tương thích Oracle/SQLite trong Alembic migration, chia lô IN với chunked_ints và tách notify_user ra sau commit | High | 2026-12-10 |
| [E2E-001](lessons/E2E-001-playwright-2d-inner-scroll-and-explicit-viewport-height.md) | Playwright | `tests/e2e/**`, `app/ui/assets/*.css` | Khóa chiều cao khung root bằng calc tường minh và kiểm thử cuộn 2D thực tế trên từng vùng cuộn nội bộ trong Playwright E2E | High | 2026-12-11 |
| [SEC-001](lessons/SEC-001-lock-active-config-mutations-and-safe-integrity-checks.md) | Python | `app/services/**`, `app/ui/pages/**` | Khóa sửa/xóa cấu hình đang bật ở cả Service lẫn UI và tránh khóa chết khi kiểm tra SHA-256 | High | 2026-12-10 |
| [UI-001](lessons/UI-001-avoid-duplicate-dash-page-registration.md) | Python | `app/ui/pages/**` | Không import trực tiếp giữa các module trang Dash trong app/ui/pages | High | 2026-12-05 |
| [UI-006](lessons/UI-006-dff-table-standalone-column-and-runtime-picker.md) | Python | `app/dynamic_form/**`, `app/ui/components/dff_*.py` | Cột Mở rộng độc lập, nút Ẩn/hiện cột toàn diện (cột bảng trước, cột mở rộng sau) và Modal đủ 100% trường EXT | Medium | 2026-12-05 |
| [UI-007](lessons/UI-007-clean-field-labels-without-sample-values.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Tiêu đề nhãn ô nhập (label) chỉ ghi ý nghĩa nội dung, không ghi tên biến hay giá trị mẫu | Medium | 2026-12-06 |
| [UI-008](lessons/UI-008-inline-switch-checkbox-vertical-center-alignment.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Canh giữa hàng dọc cho Checkbox và Switch khi đứng cùng hàng với TextInput hoặc Select có nhãn | Medium | 2026-12-06 |
| [UI-009](lessons/UI-009-prefer-tabulator-for-tabular-data.md) | Python | `app/ui/pages/**`, `app/ui/assets/*tabulator*.js` | Ưu tiên dùng lưới tương tác Tabulator như /report-models cho mọi vùng hiển thị dữ liệu dạng bảng | Medium | 2026-12-06 |
| [UI-010](lessons/UI-010-inner-card-scroll-grid-minmax-and-e2e-scroll-verify.md) | Css | `app/ui/pages/**`, `app/ui/assets/*.css` | Khóa chiều cao hàng CSS Grid bằng minmax(0, 1fr) và kiểm thử thực tế scrollTop của từng card nội bộ khi có nhiều phần tử | High | 2026-12-08 |
| [UI-011](lessons/UI-011-modal-substructure-crud-db-persistence-and-sync-store.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Đảm bảo vòng đời INSERT/UPDATE/DELETE xuống DB và đồng bộ State 0ms cho Modal thiết kế cấu trúc con | High | 2026-12-09 |
| [UI-012](lessons/UI-012-avoid-large-dash-component-trees-layout-hashes.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Tránh đưa hàng nghìn Dash component hoặc hàng trăm dmc.Menu vào layoutHashes gây treo Page Unresponsive | High | 2026-12-09 |
| [UI-013](lessons/UI-013-long-running-action-progress-indicator.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Mọi tác vụ xử lý lâu (upload, OCR, xử lý ảnh, export, đồng bộ) phải có Progress bar hoặc Spinner phản hồi tức thì | High | 2026-12-09 |
| [UI-014](lessons/UI-014-avoid-redundant-status-alerts-and-unify-toolbar-row.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Không hiển thị banner/Alert diễn giải trạng thái thừa và giữ các nút thao tác chính cùng một hàng toolbar | Medium | 2026-12-10 |
| [UI-015](lessons/UI-015-prevent-pattern-matching-loop-and-preserve-store-flags.md) | Python | `app/ui/pages/**`, `app/ui/components/**` | Chống vòng lặp vô hạn với Pattern-Matching ALL Inputs, giữ cờ quyền trên dcc.Store và tránh re-render thừa trên Canvas Dash | High | 2026-12-10 |
<!-- LESSON_INDEX_END -->

## 5. Candidate & draft lessons (chờ thêm bằng chứng hoặc duyệt kích hoạt)
<!-- CANDIDATE_INDEX_START -->
| ID | Target | Scope | Summary | Status | Review / Verified |
|---|---|---|---|---|---|
| [CAND-CSS-001](candidates/CAND-CSS-001-overflow-x-vertical-scrollbar.md) | `CSS-001` | `app/ui/assets/*.css`, `app/ui/**` | Tránh đặt overflow-x hidden gây phát sinh thanh cuộn dọc ngoài ý muốn (ưu tiên overflow-x clip) | `candidate` | 2027-03-02 |
| [CAND-DB-001](candidates/CAND-DB-001-dev-database-migration-head.md) | `DB-001` | `app/db/**`, `migrations/**` | Đảm bảo database môi trường dev ở Alembic migration head trước khi chạy app hoặc integration test | `candidate` | 2027-03-02 |
| [CAND-SQL-001](candidates/CAND-SQL-001-separate-preview-limit-and-dynamic-cap.md) | `SQL-001` | `app/services/semantic_query.py`, `app/services/report_run.py` | Tách nhánh biên dịch SQL thực thi (for_run / unpaged) khỏi trần PREVIEW_MAX_ROWS và không bind hằng số giới hạn vào tham số mặc định Python | `candidate` | 2027-03-03 |
| [CAND-UI-002](candidates/CAND-UI-002-dash-match-output-mode.md) | `UI-002` | `app/ui/pages/**`, `app/ui/components/**` | Không trộn output pattern-matching MATCH với output đơn tĩnh trong cùng nhánh xử lý mơ hồ | `candidate` | 2027-03-02 |
| [CAND-UI-003](candidates/CAND-UI-003-multiselect-discrete-vs-range.md) | `UI-003` | `app/services/report_param.py`, `app/ui/components/report_widgets.py` | Giữ hai giá trị chọn từ dmc.MultiSelect là tập rời rạc (IN), không ép nhầm thành khoảng từ–đến (BETWEEN) | `candidate` | 2027-03-02 |
| [CAND-UI-004](candidates/CAND-UI-004-dmc-modal-body-id-collision.md) | `UI-004` | `app/ui/pages/**`, `app/ui/components/**` | Tránh đặt ID hậu tố -body cho container bên trong dmc.Modal để không trùng slot nội bộ Mantine | `candidate` | 2027-03-03 |
| [CAND-UI-005](candidates/CAND-UI-005-dash-dynamic-input-pattern-matching.md) | `UI-005` | `app/ui/pages/**`, `app/ui/components/**` | Dùng pattern-matching ID (ALL) hoặc tách callback đơn cho component render động làm Input của callback Dash | `candidate` | 2027-03-04 |
<!-- CANDIDATE_INDEX_END -->

## 6. Superseded & archived
<!-- ARCHIVE_INDEX_START -->
- Xem lịch sử lưu trữ tại [archive/](archive/). Hiện chưa có bài học `superseded` hoặc `archived`.
<!-- ARCHIVE_INDEX_END -->

## 7. Lệnh kiểm tra & bảo trì deterministic
- Kiểm tra toàn vẹn & secret (`kiem-tra`): `uv run poe memory-check`
- Tái tạo index & `by-source/` (`lap-chi-muc`): `uv run poe memory-reindex`
- Tra cứu nhanh (`tra-cuu`): `uv run python .agents/skills/bai-hoc/scripts/search_lessons.py --path app/ui/pages/new_run.py`
- Phát hiện trùng (`hop-nhat`): `uv run python .agents/skills/bai-hoc/scripts/detect_duplicates.py`
- Kiểm tra bằng chứng & độ mới source: `uv run python .agents/skills/bai-hoc/scripts/verify_evidence.py`
