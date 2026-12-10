# Checklist kiểm thử — 999-ai-engineering-playbook

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho Task 999 (chức năng, trình sinh Prompt đa-stack, bộ xuất gói Hybrid đa-AI, giao diện full-action 100%, hồi quy và bảo mật).

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Migration 3 bảng `RECON_KB_PROJECT`, `RECON_KB_ITEM`, `RECON_KB_ITEM_REVISION` & Data Model Explorer | Chạy sạch `upgrade → downgrade → upgrade` trên SQLite batch mode & biên dịch chuẩn sang Oracle; `uv run poe schema-introspect --check` xanh, 0 drift | ⬜ |
| **TC-FN-02** | Auto-Introspector & Seed đầy đủ 8 danh mục Khung Chuẩn + ~25 Hồ sơ Màn hình ReconHub | Quét AST chính xác toàn bộ `app/ui/pages/*.py`, liên kết đúng bài học `docs/ai-memory/`, nạp đủ 8 danh mục và 100% trang nghiệp vụ của ReconHub ngay lần mở đầu tiên | ⬜ |
| **TC-FN-03** | Đồng bộ lại từ Repo ReconHub (`sync_from_reconhub_repo`) bảo toàn nội dung đã tinh chỉnh | Cập nhật thêm bài học mới / metadata kỹ thuật mới và phát hiện Screen Drift nhưng **không ghi đè** `PROMPT_CORE_MD` và danh sách Cảnh báo lỗi người dùng đã chỉnh sửa | ⬜ |
| **TC-FN-04** | Trình biên dịch Prompt Đa-Stack (`kb_prompt_compiler`) | Khi đổi `target_stack` (vd từ `Python Dash + Mantine` sang `Next.js + Tailwind` hoặc `React + FastAPI`), phần khung kỹ thuật đổi đúng theo stack mới, biến `{{...}}` được thay chính xác và khối Cảnh báo Lỗi Nghiệp vụ vẫn giữ nguyên 100% | ⬜ |
| **TC-FN-05** | Bộ xuất Gói Hybrid Đa-AI (`.zip` Starter Kit + `kb-explorer.html`) | Gói `.zip` lọc bỏ sạch các mục `PROJECT_LOCAL` không chọn, sinh chuẩn đủ cấu hình cho cả 5 nhóm AI (`AGENTS.md`/`.agents`, `CLAUDE.md`/`.claude`, `.cursor/rules/*.mdc`, `.github/copilot-*`, `.windsurf`/`.clinerules`), khung tài liệu mẫu, `kb-bundle.json` và file `kb-explorer.html` mở độc lập hợp lệ | ⬜ |
| **TC-FN-06** | CRUD Mục Tri thức, Thăng hạng Tầng (`Promote`) & Lịch sử Phiên bản (`Revision`) | Tạo mới, sửa (tăng `ITEM_VERSION + 1` và lưu snapshot), khôi phục phiên bản cũ, thăng hạng từ `PROJECT_LOCAL` lên `STACK_PACK` / `UNIVERSAL`, xóa mục tự tạo bền vững xuống DB | ⬜ |
| **TC-FN-07** | Nhập & Hợp nhất Gói Tri thức Liên dự án (`import_kb_bundle`) | Nhập `kb-bundle.json` từ dự án thứ 2 (vd `WMS_V2`) merge an toàn theo `(PROJECT_CODE, CODE)`, không làm mất mục của `RECONHUB` và lọc xem được theo từng dự án | ⬜ |

---

## 2. Kiểm thử giao diện & Trải nghiệm (UI/UX & E2E Full-Action)

### 2.1 Bảng kiểm kê 100% component có action trên màn hình (bắt buộc cho task UI)
> Mọi nút header/toolbar, segmented control, dropdown/select, tab, dòng trên lưới Tabulator, nút copy, nút trong Modal đều phải được bấm thử thật trong Playwright E2E (`tests/e2e/test_ai_playbook_e2e.py`) kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + không kẹt `.dash-spinner`).

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Command Bar — Bộ lọc & Chuyển phân khu | `SegmentedControl` (`Khung Chuẩn Dự Án` / `Thư viện Màn hình & Prompt`), Ô tìm kiếm (`#kb-search`), Select lọc `Tầng` (`#kb-filter-tier`), Select lọc `Danh mục` (`#kb-filter-category`), Select lọc `Dự án` (`#kb-filter-project`), nút `Xóa lọc` (`#kb-btn-clear-filter`) | Lọc tức thì danh sách Master, `rAF < 1500 ms`, không cuộn toàn trang ở 1440×900 & 1366×768 | ⬜ |
| **TC-UI-02** | Command Bar — Nhóm nút hành động (cùng 1 hàng ngăn bằng `\|`) | Nút `Đồng bộ Repo` (`#kb-btn-sync-repo`), nút `Nhập gói dự án` (`#kb-btn-open-import`), nút `+ Thêm mục` (`#kb-btn-new-item`), nút chính `Đóng gói cho Dự án mới` (`#kb-btn-open-export`) | Nằm gọn trên cùng 1 hàng toolbar theo `UI-014`, hiển thị chỉ báo tiến trình khi chạy đồng bộ/đóng gói theo `UI-013` | ⬜ |
| **TC-UI-03** | Master Pane (Tabulator Grid) | Click chọn dòng mục khung chuẩn & dòng Hồ sơ Màn hình (`#kb-master-grid`), sắp xếp cột | Nạp ngay chi tiết vào khung Detail bên phải, giữ cuộn độc lập (`UI-010`) | ⬜ |
| **TC-UI-04** | Detail Tab 1 — `Tổng quan, Cảnh báo Lỗi & Nội dung` | Xem thông tin kiến trúc/bài học liên quan, các nút `Chỉnh sửa` (`#kb-btn-edit-item`), `Thăng hạng tầng` (`#kb-btn-promote-item`), `Xóa` (`#kb-btn-delete-item` + Modal xác nhận `#kb-delete-cancel`, `#kb-delete-confirm`) | Cập nhật DB bền vững qua F5 (`UI-011`), ghi `RECON_AUDIT_LOG`, khóa nút ghi đối với `TEMPLATE_OWNER` | ⬜ |
| **TC-UI-05** | Detail Tab 2 — `Trình sinh Prompt Đa-Stack` | Select `Tech Stack đích` (`#kb-prompt-target-stack`), các ô nhập biến mẫu (`#kb-prompt-project-name`, `#kb-prompt-entity-name`), Switch `Đính kèm cảnh báo lỗi` (`#kb-prompt-include-pitfalls`, canh giữa theo `UI-008`), nút `Sao chép Prompt` (`#kb-btn-copy-prompt`) | Bản xem trước Prompt cập nhật tức thì theo Stack & biến đã nhập, nút Sao chép phản hồi rõ ràng | ⬜ |
| **TC-UI-06** | Detail Tab 3 — `Xem trước Chuẩn Đa-AI & Lịch sử` | `SegmentedControl` chọn định dạng AI (`Antigravity/Codex`, `Claude Code`, `Cursor`, `Copilot`, `Windsurf`), nút `Sao chép tệp cấu hình` (`#kb-btn-copy-ai-file`), nút `Khôi phục phiên bản` trong bảng lịch sử (`kb-btn-restore-rev`) | Hiển thị đúng cú pháp frontmatter/markdown của từng AI agent và khôi phục đúng phiên bản cũ | ⬜ |
| **TC-UI-07** | Modal `Thêm / Chỉnh sửa Mục Tri thức` | Nhập Tiêu đề, Mã, Danh mục, Tầng, Stack Pack, Tóm tắt, Nội dung Markdown, Khuôn Prompt lõi, thêm/xóa dòng Cảnh báo Nghiệp vụ & Kỹ thuật, nút `Hủy` (`#kb-item-modal-cancel`), `Lưu mục` (`#kb-item-modal-save`) | Validate Pydantic sạch, không trùng ID `-body` (`CAND-UI-004`), lưu & đồng bộ ngay lên Master–Detail | ⬜ |
| **TC-UI-08** | Modal `Nhập gói dự án` & Modal `Đóng gói cho Dự án mới` | Upload/dán `kb-bundle.json` + bấm `Hợp nhất gói` (`#kb-import-confirm`); trong Modal Đóng gói: nhập Tên dự án mới, chọn Stack Packs, tích chọn 5 AI Agents, tùy chọn kèm Screen Blueprints, bấm `Tải gói Starter Kit (.zip)` (`#kb-export-download-btn`) | Import thành công không đè dữ liệu cũ; tải về file `.zip` thật mở được đầy đủ các file đa-AI và `kb-explorer.html` | ⬜ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi ruff | ⬜ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi mypy (strict) | ⬜ |
| **TC-REG-03** | `uv run poe test` & `tests/unit/test_ui_hygiene_guards.py` | Toàn bộ test suite và AST UI guards (`CAND-UI-004`, `CAND-UI-005`, dark mode, menu sync, schema drift) xanh | ⬜ |
| **TC-REG-04** | `uv run poe schema-introspect --check` & `uv run poe memory-check` | Manifest schema đồng bộ 0 drift và kho bài học hợp lệ | ⬜ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 `eval`, 0 secret leak, 0 SQL injection) | ⬜ |
| **TC-SEC-02** | Phân quyền RBAC Server-side | Chỉ `ADMIN` được tạo/sửa/xóa/thăng hạng/đồng bộ ghi/import; `TEMPLATE_OWNER` chỉ xem, sinh Prompt và tải gói `.zip`; user không có quyền menu bị chặn ở cả page, service và download route | ⬜ |
| **TC-SEC-03** | Chống XSS, Zip-Slip & Lộ Bí mật khi Export/Import | `kb-explorer.html` escape toàn bộ chuỗi dữ liệu, JS không dùng `.innerHTML` với dữ liệu thô; bộ quét chặn lưu/xuất chuỗi nghi ngờ là API key/mật khẩu thật; tên file trong `.zip` được sanitize chống path traversal | ⬜ |
