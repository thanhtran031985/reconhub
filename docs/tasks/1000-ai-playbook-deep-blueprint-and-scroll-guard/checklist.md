# Checklist kiểm thử — 1000-ai-playbook-deep-blueprint-and-scroll-guard

Mục đích: Ghi nhận và cập nhật danh sách test case chi tiết cho task 1000, bao gồm kiểm kê 100% component có action trên `/ai-playbook` và ma trận kiểm thử Scroll Dọc & Ngang 2 chiều theo bài học `E2E-001`.

---

## 1. Kiểm thử chức năng (Functional Test Cases)

| Mã TC | Nội dung kiểm thử | Kết quả mong đợi | Trạng thái |
|---|---|---|---|
| **TC-FN-01** | Ghi bài học `E2E-001` vào `docs/ai-memory/lessons/` | `detect_duplicates.py` < 0.60, `uv run poe memory-reindex` & `uv run poe memory-check` xanh (0 warnings) | ✅ |
| **TC-FN-02** | Đồng bộ bộ Tài liệu Sống (`docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`) | Đủ 16 tài liệu sống nạp vào kho tri thức, tìm kiếm và đọc trực tiếp trên `/ai-playbook` | ✅ |
| **TC-FN-03** | Quét AST Deep Screen Anatomy cho toàn bộ 27 `SCREEN_BLUEPRINT` | Mỗi blueprint có đủ 5 khối: (1) UI Layout & Components, (2) Interaction Matrix, (3) DTO/RBAC/Audit, (4) DB Schema từ `schema-manifest.json`, (5) State Machine | ✅ |
| **TC-FN-04** | Biên dịch Prompt Đa-Stack & `kb-explorer.html` với Deep Screen Anatomy | Đổi Tech Stack sang `nextjs-ts-tailwind` / `react-fastapi-postgres` giữ trọn 5 khối giải phẫu + Cạm bẫy Nghiệp vụ | ✅ |
| **TC-FN-05** | Đóng gói Chế độ 1 — `NEW_PROJECT` (`New Project Starter Kit`) | Xuất `.zip` đủ 5 chuẩn AI, `docs/DESIGN_SYSTEM.md`, `designs/tokens.json`, `docs/PRD.template.md`, `docs/specs/00..07`, `00_BOOTSTRAP_NEW_PROJECT.md`, không rò rỉ tài liệu đặc thù ReconHub | ✅ |
| **TC-FN-06** | Đóng gói Chế độ 2 — `SYSTEM_BLUEPRINT` (`Full System Blueprint`) | Xuất `.zip` đủ 5 chuẩn AI, `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/00..11`, `system-blueprint/DATABASE_SCHEMA.md` (94 bảng), `system-blueprint/SCREEN_INTERACTION_MAP.md`, 27 `screen-blueprints/<CODE>.md` + `kb-explorer.html` | ✅ |
| **TC-FN-07** | Đồng bộ Repo bảo toàn nội dung tùy chỉnh | Cập nhật `deep_anatomy` mới nhất vào `META_JSON` nhưng không ghi đè `PROMPT_CORE_MD` / `BUSINESS_PITFALLS_JSON` người dùng đã sửa | ✅ |

---

## 2. Kiểm thử giao diện, Scroll 2 chiều & E2E Full-Action (`E2E-001`)

### 2.1 Ma trận kiểm thử Scroll Dọc & Ngang (`1440×900` Light/Dark & `1366×768` mở sidebar trái)

| Mã TC | Vùng cuộn nội bộ | Tiêu chí kiểm chứng thực tế trên Playwright | Trạng thái |
|---|---|---|---|
| **TC-SCR-01** | Khung trang `.kb-page-root` & `.kb-toolbar` | `height: calc(100vh - var(--size-header) - var(--space-24))`, `.kb-toolbar` gọn 1 hàng, không tràn trang ngoài | ✅ |
| **TC-SCR-02** | Bảng Master `#kb-master-grid .tabulator-tableholder` | `rect.bottom <= innerHeight`, `scrollHeight > clientHeight`, kéo `scrollTop` tới đáy thấy dòng cuối cùng (≥ dòng 58), cột `Cảnh báo` & `Phiên bản` không bị cắt mất (vừa khít hoặc kéo `scrollLeft > 0` thấy trọn cột cuối và thanh scrollbar ngang nằm trong viewport) | ✅ |
| **TC-SCR-03** | Detail Tab 1 (`.kb-tab-scroll` Tổng quan & Giải phẫu 5 khối) | `rect.bottom <= innerHeight`, kéo `scrollTop > 0` mượt tới cuối nội dung Markdown/Giải phẫu không bị cụt đáy | ✅ |
| **TC-SCR-04** | Detail Tab 2 (`#kb-prompt-output.kb-code-preview`) | `rect.bottom <= innerHeight`, `scrollHeight > clientHeight`, kéo `scrollTop > 0` tới dòng nghiệm thu cuối cùng của Prompt dài | ✅ |
| **TC-SCR-05** | Detail Tab 3 (`.kb-tab-scroll` & `#kb-ai-preview-code`) | `rect.bottom <= innerHeight`, cuộn xem hết mã chuẩn Đa-AI và danh sách lịch sử phiên bản bên dưới | ✅ |

### 2.2 Bảng kiểm kê 100% component có action trên màn hình `/ai-playbook`

| Mã TC | Vùng màn hình | Component / Action | Kết quả mong đợi & kiểm tra không treo (`rAF < 1500 ms`) | Trạng thái |
|---|---|---|---|---|
| **TC-UI-01** | Toolbar | `#kb-view-mode` (`Tất cả` / `Khung chuẩn` / `Hồ sơ màn hình`) | Lọc đúng phân khu, Tabulator cập nhật tức thì | ✅ |
| **TC-UI-02** | Toolbar | `#kb-search`, `#kb-filter-tier`, `#kb-filter-category`, `#kb-filter-project` | Tìm kiếm được Tài liệu Sống & Blueprint, trạng thái trống hiện khi không khớp | ✅ |
| **TC-UI-03** | Toolbar | `#kb-btn-sync-repo`, `#kb-btn-open-import`, `#kb-btn-new-item`, `#kb-btn-open-export` | Phản hồi đúng phân quyền (`ADMIN` vs `TEMPLATE_OWNER`), có trạng thái loading | ✅ |
| **TC-UI-04** | Master Grid | Click chọn dòng trên `#kb-master-grid` & `#kb-btn-retry` | Highlight dòng đang chọn, nạp đúng Detail + 5 khối Deep Screen Anatomy | ✅ |
| **TC-UI-05** | Detail Header & Tab 1 | `#kb-btn-edit-item`, `#kb-btn-open-promote`, `#kb-btn-open-delete`, xem 5 khối Giải phẫu & Cảnh báo lỗi | Mở đúng modal quản trị, hiển thị đủ 5 khối giải phẫu sâu | ✅ |
| **TC-UI-06** | Detail Tab 2 | `#kb-prompt-stack`, `#kb-prompt-var-project`, `#kb-prompt-var-entity`, `#kb-prompt-var-db`, `#kb-prompt-inc-biz`, `#kb-prompt-inc-tech`, `#kb-btn-copy-prompt` | Sinh lại Prompt kèm Deep Anatomy theo Tech Stack đích, sao chép báo `Đã sao chép` | ✅ |
| **TC-UI-07** | Detail Tab 3 | `#kb-ai-preview-target` (đủ 5 chuẩn AI), `#kb-btn-copy-ai-preview`, nút `Khôi phục` phiên bản (`kb-btn-restore-rev`) | Xem trước đúng cả 5 chuẩn AI, khôi phục phiên bản tạo revision mới | ✅ |
| **TC-UI-08** | Modals CRUD / Promote / Delete / Import | Lưu tạo mới, sửa, thăng hạng tầng, xóa, tải lên & hợp nhất `kb-bundle.json` | Lưu DB bền vững qua F5 (`UI-011`), ghi `RECON_AUDIT_LOG` | ✅ |
| **TC-UI-09** | Modal Đóng gói (2 chế độ) | Chuyển `#kb-exp-mode` (`NEW_PROJECT` ↔ `SYSTEM_BLUEPRINT`), chỉnh tham số, tải cả 2 gói `.zip` & `kb-bundle.json`, mở `kb-explorer.html` | Tải thành công cả 2 gói `.zip` đúng cấu trúc tệp; `kb-explorer.html` chạy offline 0 lỗi console | ✅ |

---

## 3. Kiểm thử hồi quy & Chất lượng kỹ thuật (Regression & Quality)

| Mã TC | Lệnh kiểm tra | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-REG-01** | `uv run poe lint` | Không có lỗi `ruff` | ✅ |
| **TC-REG-02** | `uv run poe typecheck` | Không có lỗi `mypy` | ✅ |
| **TC-REG-03** | `uv run poe schema-introspect --check` | Schema drift = 0 (94 bảng) | ✅ |
| **TC-REG-04** | `uv run poe memory-check` | Project Learning Memory V2 hợp lệ, 0 warnings | ✅ |
| **TC-REG-05** | `uv run pytest` (unit + `test_ai_playbook_e2e.py`) | Toàn bộ unit tests KB & Playwright E2E xanh 100% | ✅ |
| **TC-REG-06** | Audit `ponytail-review` | `Must fix = 0`, `Should fix = 0`, `Verdict: Ship.` | ✅ |

---

## 4. Kiểm thử bảo mật tự động & An toàn (Security & Safety)

| Mã TC | Lệnh / Nội dung kiểm thử | Tiêu chí đạt | Trạng thái |
|---|---|---|---|
| **TC-SEC-01** | `uv run poe security-check` | Toàn bộ 6/6 kiểm tra bảo mật tự động đạt (0 vi phạm) | ✅ |
| **TC-SEC-02** | Phân quyền truy cập (RBAC) | `TEMPLATE_OWNER` tải được gói nhưng bị chặn 403 mọi thao tác ghi/đồng bộ/nhập gói; `OPERATOR` bị chặn vào trang | ✅ |
| **TC-SEC-03** | Chống XSS & Secret Leak | `_assert_no_secrets` chặn khóa nhạy cảm; `kb-explorer.html` và `ai_playbook.js` không dùng `innerHTML` thô | ✅ |
