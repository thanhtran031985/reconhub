# 999-ai-engineering-playbook — AI Engineering Playbook & Screen Knowledge Base (Kho tri thức cách code dự án bằng AI, Hồ sơ Màn hình Đa-Stack & Xuất gói Hybrid Đa-AI)

- Mã: `TASK_999_AI_ENGINEERING_PLAYBOOK`
- Danh mục: `PRD_SPEC_ADR`
- Tầng: `PROJECT_LOCAL`
- Dự án: `RECONHUB`
- Phiên bản: `v1`

- Ngày tạo: 2026-12-10 - Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Tái sử dụng Liên dự án - Phụ thuộc: 19, 31, 112, 118, 132 - Nhánh git: `feat/999-ai-engineering-playbook` Xây dựng phân hệ **AI Engineering Playbook & Screen Knowledge Base (`/ai-playbook`)** ngay trong ReconHub để lưu trữ, chuẩn hóa và tích lũy liên tục toàn bộ tri thức **"cách xây dựng một dự án phần mềm bằng AI từ A–Z"**, kết hợp cơ chế **chuyển đổi 1-click sang Gó

# 999-ai-engineering-playbook — AI Engineering Playbook & Screen Knowledge Base (Kho tri thức cách code dự án bằng AI, Hồ sơ Màn hình Đa-Stack & Xuất gói Hybrid Đa-AI)

- Ngày tạo: 2026-12-10
- Giai đoạn: GĐ5 — Nền tảng Quản trị Tri thức Kỹ thuật & Tái sử dụng Liên dự án
- Phụ thuộc: 19, 31, 112, 118, 132
- Nhánh git: `feat/999-ai-engineering-playbook`

## Mục tiêu
Xây dựng phân hệ **AI Engineering Playbook & Screen Knowledge Base (`/ai-playbook`)** ngay trong ReconHub để lưu trữ, chuẩn hóa và tích lũy liên tục toàn bộ tri thức **"cách xây dựng một dự án phần mềm bằng AI từ A–Z"**, kết hợp cơ chế **chuyển đổi 1-click sang Gói Hybrid Đa-AI** dùng ngay cho bất kỳ dự án mới nào mà không phải thiết lập lại từ đầu:

1. **Phân tách 3 tầng kế thừa rõ ràng (`UNIVERSAL` → `STACK_PACK` → `PROJECT_LOCAL`)**:
   - **`UNIVERSAL` (Chung 100% mọi dự án, độc lập ngôn ngữ)**: Khuôn `PRD` theo màn hình, mẫu `Specs/ADR 00..07`, cơ chế `Design Tokens → Code-gen` & Rubric 6 tiêu chuẩn UI/UX, kiến trúc phân tầng một chiều (`UI/Routes → Services [Ctx + RBAC + Audit + ServiceResult] → Pure Engine → Repo/DB`), thư viện **Prompt Đặc tả 2 pha (`GENERATE-TASK-ONLY` → `EXECUTE`)**, quy tắc phản biện `Challenge-before-Edit` (5 Red Flags), bộ quy trình `tao-task` / `lam-task` / `dong-task` / `ponytail-review` / `bai-hoc`, mẫu `docs/tasks/_template/`, chuẩn E2E full-action (`rAF < 1500 ms`) và các bài học chung (`UI-007`, `UI-013`, `UI-014`, `SEC-001`...).
   - **`STACK_PACK` (Gói công nghệ gắn/gỡ linh hoạt)**: Bóc tách sẵn gói `python-dash-mantine` (`ui-dash.md`, Tabulator, `UI-001`, `UI-008..012`, `UI-015`, `CAND-UI-002..005`) và `sqlalchemy-sqlite-oracle` (`database.md`, `DB-002`), đồng thời hỗ trợ định nghĩa các Stack Profile đích (`nextjs-ts-tailwind`, `react-fastapi-postgres`, `angular-dotnet-sqlserver`...) để hoán đổi lớp vỏ kỹ thuật trong Prompt.
   - **`PROJECT_LOCAL` & Thư viện Hồ sơ Màn hình Thực chiến (`Screen Blueprints` đa dự án)**: Lưu chi tiết **từng màn hình / cụm màn hình của ReconHub (~25 hồ sơ bao phủ toàn bộ 45 pages hiện có)** và mở rộng cho các dự án tiếp theo (`PROJECT_CODE`). Mỗi hồ sơ màn hình lưu:
     - *Hồ sơ kiến trúc thực tế*: Route, UX pattern (Master–Detail / Wizard / Split Review / Visual Canvas), RBAC, bảng DB, services/files liên quan và các bài học `docs/ai-memory/` gắn với màn đó.
     - *Sổ tay Cảnh báo Lỗi (Pitfall Guardrails)* tách riêng **Cạm bẫy Nghiệp vụ & Biên dữ liệu** (độc lập ngôn ngữ — đổi sang React/.NET vẫn áp dụng nguyên vẹn) và **Cạm bẫy Kỹ thuật & UI/UX**.
     - *Khuôn Prompt Đa-Stack (`Stack-Agnostic Prompt Builder`)*: chọn Tech Stack đích trên giao diện → tự ghép phần lõi chức năng + lớp vỏ công nghệ đích + tự động đính kèm khối `## CẢNH BÁO LỖI NGHIỆP VỤ & EDGE CASES BẮT BUỘC PHÒNG TRÁNH` để sao chép dùng ngay cho dự án mới.
2. **Đóng gói & Xuất Starter Kit Hybrid Chuẩn Mọi AI (`Cross-AI Hybrid Exporter`)**:
   - Biên dịch từ một nguồn chuẩn trung tâm sang định dạng gốc của **tất cả các AI coding agents phổ biến**:
     - **Google Antigravity / OpenAI Codex / OpenCode / Aider**: `AGENTS.md` + `.agents/rules/*.md` + `.agents/skills/*/SKILL.md`
     - **Claude Code**: `CLAUDE.md` + `.claude/rules/*.md` + `.claude/commands/*.md`
     - **Cursor**: `.cursor/rules/*.mdc` (chuẩn MDC frontmatter `description`, `globs`, `alwaysApply`)
     - **GitHub Copilot**: `.github/copilot-instructions.md` + `.github/instructions/*.instructions.md` (`applyTo`) + `.github/prompts/*.prompt.md`
     - **Windsurf / Cline / Roo Code**: `.windsurf/rules/*.md` + `.clinerules/*.md`
   - Đính kèm trong gói `.zip` xuất ra: khung thư mục dự án mẫu, mẫu `PRD/Specs/ADR/tokens.json/tasks/_template/ai-memory`, thư mục `screen-blueprints/`, tệp trao đổi liên dự án `kb-bundle.json`, và trang **`kb-explorer.html`** tĩnh 1 file (mở trực tiếp trên Chrome để tìm kiếm, lọc màn hình, đổi Tech Stack và copy Prompt offline không cần chạy server).

## Phạm vi
1. **Schema DB, Alembic Migration (SQLite batch mode & Oracle) & Data Model Explorer**:
   - Bổ sung 3 bảng trong `app/db/metadata.py` (tên bảng/cột chữ HOA ≤ 30 ký tự):
     - `RECON_KB_PROJECT`: `ID`, `CODE` (unique, vd `'GLOBAL'`, `'RECONHUB'`, `'WMS_V2'`), `NAME`, `TECH_STACK_SUMMARY`, `DESCRIPTION`, `IS_SYSTEM` (`Y`/`N`), `CREATED_BY`, `CREATED_AT`, `UPDATED_AT`.
     - `RECON_KB_ITEM`: `ID`, `CODE` (unique theo `(PROJECT_CODE, CODE)`), `PROJECT_CODE` (mặc định `'GLOBAL'` cho mục chung/stack, `'RECONHUB'` cho hồ sơ riêng/màn hình ReconHub), `TITLE`, `CATEGORY` (`ARCHITECTURE` | `PRD_SPEC_ADR` | `DESIGN_SYSTEM` | `PROMPT_TEMPLATE` | `AGENT_RULE` | `AGENT_SKILL` | `LESSON_LEARNED` | `QUALITY_GATE` | `SCREEN_BLUEPRINT`), `SCOPE_TIER` (`UNIVERSAL` | `STACK_PACK` | `PROJECT_LOCAL`), `STACK_PACK_CODE` (nullable, vd `'python-dash-mantine'`, `'sqlalchemy-sqlite-oracle'`), `ARCHETYPE_CODE` (nullable, vd `'APPROVAL_WORKFLOW'`, `'OCR_REVIEW_STUDIO'`, `'WEBHOOK_JSON_MAPPER'`), `SUMMARY`, `CONTENT_MD` (`Text`), `PROMPT_CORE_MD` (`Text`, nullable), `BUSINESS_PITFALLS_JSON` (`JsonText` — danh sách cảnh báo lỗi nghiệp vụ/biên dữ liệu), `TECH_PITFALLS_JSON` (`JsonText` — danh sách cảnh báo lỗi kỹ thuật/UI), `META_JSON` (`JsonText` — route, roles, tables, source_files, glob_pattern, variables, related_lessons), `SOURCE_REF` (đường dẫn file liên kết trong repo nếu có), `ITEM_VERSION` (int ≥ 1), `IS_ACTIVE` (`Y`/`N`), `CREATED_BY`, `CREATED_AT`, `UPDATED_BY`, `UPDATED_AT`, `ROW_VERSION`.
     - `RECON_KB_ITEM_REVISION`: `ID`, `ITEM_ID` (FK → `RECON_KB_ITEM.ID` cascade/delete), `ITEM_VERSION`, `SNAPSHOT_JSON` (`JsonText`), `CHANGE_NOTE`, `CREATED_BY`, `CREATED_AT`.
   - Tạo Alembic migration nối tiếp `head` hiện tại, chạy sạch `upgrade` / `downgrade` trên SQLite batch mode và biên dịch chuẩn sang Oracle.
   - Đăng ký phân hệ / mô tả bảng trong `app/services/schema_inspector.py`, chạy `uv run poe schema-introspect` cập nhật `docs/data-model/schema-manifest.json` & `schema-history.json` (0 drift).
   - Đăng ký menu `ai_playbook` (*Kho tri thức AI & Màn hình*, đường dẫn `/ai-playbook`, nhóm `CAU_HINH`, icon `lucide:book-open-check`) trong `app/ui/menus.py` (cấp xem & dùng Prompt/Xuất gói cho `ADMIN`, `TEMPLATE_OWNER`; chỉ `ADMIN` được thêm/sửa/xóa/thăng hạng/import).
2. **Engine Quét Tự động Codebase & Kho Seed Đầy đủ 8 Trụ cột + ~25 Hồ sơ Màn hình ReconHub (`app/engine/kb_introspector.py`, `app/engine/kb_seed_catalog.py`)**:
   - `kb_introspector.py` (hàm thuần / đọc file chỉ đọc):
     - Tự động quét `app/ui/pages/*.py` (AST), `app/ui/menus.py`, `docs/ai-memory/lessons/*.md`, `docs/ai-memory/candidates/*.md`, `.agents/rules/*.md`, `.agents/skills/*/SKILL.md` để trích xuất metadata thật: route, `MENU_CODE`, roles, danh sách `app/services/*` được import, các component dùng chung, và danh sách bài học `UI-*`/`SEC-*`/`DB-*`/`API-*` khớp theo `scope.paths`, đồng thời phát hiện **Screen Drift** (màn hình mới trong `app/ui/pages/` chưa có hồ sơ `SCREEN_BLUEPRINT`).
   - `kb_seed_catalog.py`:
     - Đóng gói dữ liệu khởi tạo chất lượng cao (không viết chung chung) bóc tách trực tiếp từ ReconHub cho đủ **8 danh mục Khung Chuẩn** (`PRD theo màn hình`, `Spec/ADR 00..07`, `Design Tokens & Rubric 6 tiêu chí`, `Kiến trúc 6 tầng & ServiceResult`, `4 Mẫu Prompt Đặc tả 2 pha`, `Rules + Challenge-before-Edit 5 Red Flags`, `7 Skills & Vòng đời Task`, `Quality Gates & AST Guards` + đồng bộ toàn bộ bài học từ `docs/ai-memory/`).
     - Đóng gói đầy đủ **~25 Hồ sơ Màn hình / Cụm Chức năng bao phủ toàn bộ 45 pages của ReconHub** (gồm: *Dashboard*, *Templates & Template Wizard 5 bước + Diagram*, *New Run & Run Result + Drawer*, *History & Export Queue*, *Batch Run 4 màn*, *Issue Handling*, *Data Sources & Metadata Migration*, *Users / Roles / Menus / Permissions / Multi-SSO*, *Shared Lookups & Report LOVs*, *Dynamic Form Designer `CORE+EXT`*, *Semantic Model Studio*, *Report Studio & Report Viewer*, *Data Model Explorer & Auto ER Diagram*, *Dataset Core Upload*, *REST API Integration Flows & Inbound/Outbound Webhooks + Visual JSON Payload Mapper*, *Mail Template Studio V2*, *OCR Document Studio + Ollama Local + Auto-Ingest Hub*, *Internal Chat*, *Visual Multi-Step Approval Workflows*, *Notification Center & Worker Queue Health*), mỗi hồ sơ có sẵn **Prompt Đa-Stack** và **Cảnh báo Lỗi Nghiệp vụ + Kỹ thuật** thực tế đã đúc kết qua 132 tasks.
3. **Engine Sinh Prompt Đa-Stack, Biên dịch Đa-AI & Xuất Gói Hybrid (`app/engine/kb_prompt_compiler.py`, `app/engine/kb_cross_ai_exporter.py`)**:
   - `kb_prompt_compiler.py`:
     - Định nghĩa danh mục **Stack Profiles** cấu hình hóa (`python-dash-mantine`, `nextjs-ts-tailwind`, `react-fastapi-postgres`, `vue-nestjs-postgres`, `angular-dotnet-sqlserver`, `custom`).
     - Hàm `compile_screen_or_template_prompt(item, target_stack, variables, include_pitfalls=True)`: thay biến `{{project_name}}`, `{{entity_name}}`, `{{db_dialect}}`..., ghép khối kiến trúc theo `target_stack`, và tự động render mục `## CẢNH BÁO LỖI NGHIỆP VỤ & EDGE CASES BẮT BUỘC PHÒNG TRÁNH` + `## CẢNH BÁO KỸ THUẬT & UI/UX`.
   - `kb_cross_ai_exporter.py`:
     - Biên dịch tập `RECON_KB_ITEM` được lọc (`UNIVERSAL` + các `STACK_PACK` đã chọn + tùy chọn đính kèm `SCREEN_BLUEPRINT` tham chiếu, loại bỏ sạch chi tiết nội bộ không được chọn) sang cấu trúc đa-AI (`AGENTS.md`, `.agents/`, `CLAUDE.md`, `.claude/`, `.cursor/rules/*.mdc`, `.github/`, `.windsurf/`, `.clinerules/`).
     - Sinh file **`kb-explorer.html`** độc lập (0 CDN, hỗ trợ Light/Dark, tìm kiếm tức thì, lọc theo Tầng / Danh mục / Dự án / Mẫu màn hình, đổi dropdown Tech Stack để ghép Prompt động bằng JS thuần và bấm Copy ngay trên trình duyệt).
     - Đóng gói toàn bộ thành bytes `.zip` trong bộ nhớ + kèm `kb-bundle.json` để dự án khác có thể chỉnh sửa/bổ sung rồi **Import & Merge** ngược lại.
4. **Repository, Service Quản trị Hybrid DB ↔ Markdown & Route Tải Gói (`app/repo/ai_playbook_repo.py`, `app/services/ai_playbook.py`, `app/routes/file_routes.py`)**:
   - Tự động lazy-seed lần đầu nếu bảng trống; nút **`Đồng bộ từ Repo ReconHub`** cập nhật bài học mới từ `docs/ai-memory/`, cập nhật metadata AST của các màn hình mà **không ghi đè** nội dung Prompt/Cảnh báo do người dùng đã tinh chỉnh, đồng thời xuất/đồng bộ cây Markdown chuẩn ra `docs/ai-playbook/` khi Admin yêu cầu.
   - CRUD mục tri thức & dự án (`create_kb_item`, `update_kb_item` tự lưu lịch sử `RECON_KB_ITEM_REVISION` + `ITEM_VERSION + 1`, `delete_kb_item`, `promote_kb_item_tier` thăng hạng `PROJECT_LOCAL` → `STACK_PACK` hoặc `UNIVERSAL`).
   - Import & Merge gói `kb-bundle.json` từ dự án khác theo khóa `(PROJECT_CODE, CODE)` có kiểm tra Pydantic schema, chống XSS/secret leak và ghi `RECON_AUDIT_LOG`.
   - Endpoint tải xuống gói `.zip` an toàn tại `/download/ai-playbook-kit` (kiểm tra phiên đăng nhập & quyền menu `ai_playbook`).
5. **Giao diện Trang `/ai-playbook` (Fluent Compact + Master–Detail, 0 Scroll toàn trang)**:
   - Thanh trên 1 dòng gọn theo đúng bài học `UI-014`:
     - Chuyển nhanh 2 phân khu (`SegmentedControl`): **`Tất cả / Khung Chuẩn Dự Án`** vs **`Thư viện Màn hình & Prompt (Screen Blueprints)`** · Ô tìm kiếm · Lọc `Tầng (Chung / Theo Stack / Riêng dự án)` · Lọc `Danh mục` · Lọc `Dự án nguồn`.
     - Cụm nút hành động cùng 1 hàng phân nhóm bằng dấu `|`: `Đồng bộ Repo` · `Nhập gói dự án` `|` `+ Thêm mục` `|` **`Đóng gói cho Dự án mới`**.
   - **Cột trái Master (Tabulator Grid)**: hiển thị Mã, Tiêu đề, Danh mục, Tầng (`Chung` / `Stack` / `Riêng`), Dự án, Số cảnh báo lỗi, Phiên bản `vN`, kèm badge báo nếu có màn hình mới trong code chưa lập hồ sơ.
   - **Cột phải Detail (3 Tab gọn, cuộn nội bộ độc lập theo `UI-010`)**:
     - **Tab 1 — `Tổng quan, Cảnh báo Lỗi & Nội dung`**: Tóm tắt kiến trúc/route/bảng DB/bài học liên quan; 2 khung rõ nét **Cảnh báo Lỗi Nghiệp vụ & Biên dữ liệu** và **Cảnh báo Lỗi Kỹ thuật & UI/UX**; nội dung Markdown chi tiết; thanh nút `Chỉnh sửa` | `Thăng hạng lên Chung/Stack` | `Xóa`.
     - **Tab 2 — `Trình sinh Prompt Đa-Stack`**: Chọn `Tech Stack đích` (`Python Dash + Mantine`, `Next.js + Tailwind`, `React + FastAPI`, `Angular + .NET`...), điền nhanh biến mẫu (`Tên dự án`, `Đối tượng nghiệp vụ`...), bật/tắt đính kèm danh sách Cảnh báo lỗi → xem trực tiếp bản Prompt hoàn chỉnh và bấm **`Sao chép Prompt`**.
     - **Tab 3 — `Xem trước Chuẩn Đa-AI & Lịch sử`**: Chọn xem trực tiếp tệp sinh ra cho `Antigravity / Codex (AGENTS.md & SKILL.md)`, `Claude Code (CLAUDE.md & commands)`, `Cursor (.mdc)`, `GitHub Copilot`, `Windsurf` + bảng lịch sử phiên bản (`Khôi phục phiên bản`).
   - **Modal `Đóng gói Starter Kit cho Dự án mới`** & **Modal `Thêm / Chỉnh sửa Mục Tri thức`** & **Modal `Nhập gói kb-bundle.json`**.

## Ngoài phạm vi
- Không gọi LLM bên ngoài để tự viết lại bài học tự động không qua kiểm duyệt (mọi nội dung thăng hạng hoặc import đều tường minh, deterministic).
- Không tự động push trực tiếp sang GitHub repository từ xa từ Web UI (người dùng tải gói `.zip` hoặc xuất thư mục cục bộ rồi `git init` / commit chủ động).

## Thiết kế
- Tuân thủ nghiêm ngặt `designs/tokens.json`, `designs/reference/preview-fluent.html` và `.agents/rules/ui-dash.md` (Fluent Compact + Master–Detail, 4 trạng thái dữ liệu, Sáng/Tối, 0 hex/px cứng, 0 emoji, 0 dấu `.`).

## Spec liên quan
- `docs/PRD.md`, `docs/DESIGN_SYSTEM.md`, `docs/specs/01_architecture_adr.md`, `docs/specs/06_security_ops.md`, `docs/specs/11_menu_permission.md`, `AI_PROJECT_LEARNING_MEMORY_PROMPT_V2.md`, `PROMPT_SPEC_Dynamic_Form_Designer.md`.

## Tham chiếu chuẩn ngành & nội bộ
- **Chức năng tương tự trong ReconHub**:
  - `docs/ai-memory/` + `.agents/skills/bai-hoc` (Task 112): kho bài học YAML V2 + kiểm tra trùng lặp & quét secret.
  - `/data-model` (`app/services/schema_inspector.py`, Task 31 & 127): mô hình quét metadata tự động từ mã nguồn + phát hiện drift + cache nhanh.
  - `/mail-template-studio` & `/approval-workflows` (Task 124, 132): bố cục Master–Detail Fluent Compact, biên dịch biến mẫu `{{...}}` và kiểm soát phiên bản `VERSION`.

- **So sánh ưu / nhược điểm (Big Tech & hãng chuyên dụng)**:

| Giải pháp / Hãng | Ưu điểm | Nhược điểm | Phần chọn áp dụng cho ReconHub |
|---|---|---|---|
| **Spotify Backstage (Software Templates & TechDocs)** | Chuẩn hóa cực tốt khuôn khởi tạo dự án mới (Scaffolder) gắn liền tài liệu kỹ thuật sống theo từng module/service. | Hạ tầng Node/React đồ sộ, nặng vận hành, không xuất trực tiếp ra bộ rule/skill đa-AI (`AGENTS.md`, `CLAUDE.md`, `.mdc`). | Học mô hình **Catalog + Parameterized Starter Template** (điền tham số dự án & stack → xuất bộ khung dự án hoàn chỉnh). |
| **Chuẩn mở `AGENTS.md` + Anthropic Agent Skills (`SKILL.md`) + Cursor `.mdc`** | Được hầu hết AI coding agents đọc trực tiếp với cơ chế *progressive disclosure* (tiết kiệm context), Git-native, dễ kiểm chứng. | Mỗi hãng vẫn có khác biệt nhỏ về đường dẫn/frontmatter (`CLAUDE.md`, `.cursor/rules/*.mdc`, `.github/copilot-instructions.md`); thiếu giao diện tra cứu & lắp ghép Prompt theo màn hình. | Lưu **1 định dạng chuẩn trung tâm** rồi dùng **Cross-AI Compiler** sinh đồng thời đủ cấu hình cho cả 5 nhóm AI agents. |
| **Storybook / Meta Astryx + ADR-Tools** | Gắn chặt từng màn hình/component với đặc tả trạng thái, rubric kiểm thử và lịch sử quyết định kiến trúc. | Chỉ thiên về UI component hoặc chỉ thiên về văn bản ADR rời rạc, thiếu danh sách *Cạm bẫy Nghiệp vụ* để nhúng vào Prompt AI. | Kết hợp thành **Screen Blueprint 4 khối**: *Hồ sơ kiến trúc + Bẫy Nghiệp vụ/Kỹ thuật + Prompt Đa-Stack + Bài học liên kết*. |

- **Thiết kế tái sử dụng & chống hardcode**:
  - **Thành phần tách dùng chung**: `kb_introspector.py`, `kb_prompt_compiler.py`, `kb_cross_ai_exporter.py` là các pure engine hoàn toàn độc lập UI — có thể gọi từ Web UI `/ai-playbook`, từ CLI `app/cli.py`, hoặc mang nguyên sang dự án Python khác. Danh sách Stack Profiles và bộ Adapter đa-AI được cấu hình hóa theo registry dict/schema, thêm AI agent mới hoặc tech stack mới chỉ cần khai báo thêm 1 entry mà không sửa luồng xử lý.
  - **Điểm buộc hardcode**: Không hardcode nội dung trong callback/UI; dữ liệu khởi tạo ReconHub được tách riêng thành catalog dữ liệu seed có cấu trúc (`kb_seed_catalog.py`) và cho phép sửa/mở rộng hoàn toàn trong DB + import/export JSON/Markdown.

## Quyết định kiến trúc
1. **Mô hình lưu trữ Hybrid DB + Markdown**: quản trị, tìm kiếm, phân quyền, versioning trên 3 bảng `RECON_KB_*` (chạy cả SQLite và Oracle), đồng thời hỗ trợ đồng bộ 2 chiều với `docs/ai-memory/` và xuất ra cây `docs/ai-playbook/` + gói `.zip` Hybrid.
2. **Bảo vệ tri thức tinh chỉnh khi đồng bộ**: `kb_introspector` chỉ cập nhật trường kỹ thuật tự động (`META_JSON` như routes, services, linked lessons) và thêm màn hình mới, tuyệt đối không ghi đè `PROMPT_CORE_MD`, `BUSINESS_PITFALLS_JSON`, `TECH_PITFALLS_JSON` đã được người dùng chỉnh sửa.
3. **Thiết kế chia bước thân thiện với Swarm / Parallel Agents**: Bước 2 và Bước 3 là các module `app/engine/kb_*.py` thuần không đụng chung file, có thể chạy song song 100% sau khi chốt DTO ở Bước 1.

## Các bước

### Bước 1 — Schema DB (`RECON_KB_*`), Migration, DTOs, Menu & Data Model Explorer
- Làm:
  - Khai báo `RECON_KB_PROJECT`, `RECON_KB_ITEM`, `RECON_KB_ITEM_REVISION` trong `app/db/metadata.py`.
  - Tạo Alembic migration nối tiếp `head` hiện tại (tương thích SQLite batch mode & Oracle, tuân thủ bài học `DB-002`: không dùng `res.lastrowid`).
  - Tạo `app/schemas/ai_playbook.py` (DTOs, enums `KbCategory`, `KbScopeTier`, `StackProfileDTO`, `KbBundleExportOptionsDTO`, `KbBundlePayloadDTO`) và mã lỗi `KB_*` trong `app/schemas/errors.py`.
  - Đăng ký menu `ai_playbook` trong `app/ui/menus.py` và mô tả bảng trong `app/services/schema_inspector.py`; chạy `uv run poe db-migrate` và `uv run poe schema-introspect`.
- Test viết trước: `tests/unit/test_ai_playbook_schema_migration.py` + cập nhật test đếm menu/schema (`test_menu_sync.py`, `test_perm_effective.py`, `test_schema_inspector.py`, `test_page_data_model.py`).
- Kiểm tra: `uv run pytest tests/unit/test_ai_playbook_schema_migration.py tests/unit/test_menu_sync.py tests/unit/test_schema_inspector.py -q` và `uv run poe schema-introspect --check` → xanh, 0 drift.

### Bước 2 — *(Chạy song song được với Bước 3)* Pure Engine Quét AST Màn hình & Seed Catalog 8 Trụ cột + ~25 Hồ sơ Màn hình ReconHub
- Làm:
  - Viết `app/engine/kb_introspector.py`: quét AST `app/ui/pages/*.py`, `app/ui/menus.py`, `.agents/rules/*.md`, `.agents/skills/*/SKILL.md`, `docs/ai-memory/lessons/*.md` & `candidates/*.md`; ánh xạ bài học vào từng màn hình và phát hiện màn hình chưa có blueprint.
  - Viết `app/engine/kb_seed_catalog.py`: định nghĩa trọn bộ tri thức khởi tạo chất lượng cao gồm 8 danh mục Khung Chuẩn (`UNIVERSAL` + `STACK_PACK`) và **~25 Hồ sơ Màn hình/Cụm chức năng bao phủ 100% các trang nghiệp vụ của ReconHub**, mỗi hồ sơ có đủ *Kiến trúc & UX*, *Cạm bẫy Nghiệp vụ*, *Cạm bẫy Kỹ thuật/UI* và *Khuôn Prompt Đa-Stack*.
- Test viết trước: `tests/unit/test_kb_introspector_and_seed.py` (kiểm chứng 100% page nghiệp vụ trong `app/ui/pages/` đều được bao phủ bởi ít nhất 1 `SCREEN_BLUEPRINT`, không chứa secret, đủ cả `BUSINESS_PITFALLS` và `PROMPT_CORE_MD`).
- Kiểm tra: `uv run pytest tests/unit/test_kb_introspector_and_seed.py -q` → xanh.

### Bước 3 — *(Chạy song song được với Bước 2)* Pure Engine Biên dịch Prompt Đa-Stack, Xuất Chuẩn Đa-AI & Sinh `kb-explorer.html`
- Làm:
  - Viết `app/engine/kb_prompt_compiler.py`: registry Stack Profiles (`python-dash-mantine`, `nextjs-ts-tailwind`, `react-fastapi-postgres`, `angular-dotnet-sqlserver`, `custom`), thay biến `{{...}}` an toàn (không dùng `eval`), tự ghép khối ràng buộc Stack + khối Cảnh báo Lỗi Nghiệp vụ & Kỹ thuật.
  - Viết `app/engine/kb_cross_ai_exporter.py`: biên dịch tập mục được chọn ra đủ bộ file chuẩn cho **5 hệ sinh thái AI** (`AGENTS.md` + `.agents/`, `CLAUDE.md` + `.claude/`, `.cursor/rules/*.mdc`, `.github/copilot-*`, `.windsurf/` + `.clinerules/`), khung tài liệu mẫu dự án mới, file `kb-bundle.json`, trang **`kb-explorer.html`** offline tự hành (escape HTML chống XSS 100%), và nén `.zip` trong bộ nhớ.
- Test viết trước: `tests/unit/test_kb_compiler_and_exporter.py` (kiểm chứng đổi Tech Stack giữ nguyên cảnh báo nghiệp vụ & đổi đúng khung công nghệ; gói `.zip` lọc sạch mục `PROJECT_LOCAL` không chọn, sinh đủ file cho cả 5 nhóm AI và `kb-explorer.html` hợp lệ, không lỗ hổng XSS).
- Kiểm tra: `uv run pytest tests/unit/test_kb_compiler_and_exporter.py -q` → xanh.

### Bước 4 — Repository, Service Quản trị Hybrid DB ↔ Markdown & Route Tải Gói `.zip`
- Làm:
  - Viết `app/repo/ai_playbook_repo.py` (truy cập SQLAlchemy Core, chia lô `chunked_ints` theo `DB-002`, 0 N+1).
  - Viết `app/services/ai_playbook.py`: lazy-seed lần đầu, tìm kiếm/lọc, CRUD kèm lưu `RECON_KB_ITEM_REVISION` + optimistic lock `expected_row_version`, `promote_kb_item_tier` (thăng hạng bài học/mẫu lên `STACK_PACK` hoặc `UNIVERSAL`), `sync_from_reconhub_repo` (không ghi đè phần người dùng đã sửa, có tùy chọn xuất cây Markdown `docs/ai-playbook/`), `import_kb_bundle` (merge đa dự án theo `(PROJECT_CODE, CODE)`), `export_starter_kit_zip`, kiểm quyền server-side `ADMIN` cho thao tác ghi và ghi `RECON_AUDIT_LOG` cùng transaction.
  - Mở rộng `app/routes/file_routes.py` (hoặc `app/routes/kb_routes.py` đăng ký vào Flask server): route tải gói `.zip` và `.json` an toàn có kiểm tra đăng nhập & quyền menu.
  - Cập nhật nhẹ `.agents/skills/dong-task/SKILL.md`: thêm dòng kiểm tra cập nhật `SCREEN_BLUEPRINT` / cảnh báo lỗi khi task có tạo mới hoặc sửa màn hình.
- Test viết trước: `tests/unit/test_ai_playbook_service.py` (CRUD, versioning & khôi phục, RBAC chặn non-admin sửa/xóa/promote/import, sync không ghi đè nội dung đã sửa, round-trip export → import `kb-bundle.json` từ dự án thứ 2 `WMS_V2`).
- Kiểm tra: `uv run pytest tests/unit/test_ai_playbook_service.py -q` → xanh.

### Bước 5 — Giao diện Trang `/ai-playbook` (Fluent Compact + Master–Detail, Trình sinh Prompt & Xuất Gói Đa-AI)
- Làm:
  - Xây dựng `app/ui/pages/ai_playbook.py`, `app/ui/assets/ai_playbook.js` (Tabulator danh sách Master + nút Copy Prompt/Code phản hồi tức thì, 0 `.innerHTML` thô) và bổ sung class `.kb-*` dùng 100% design tokens trong `app/ui/assets/custom.css`.
  - Áp dụng nghiêm ngặt các bài học `UI-001`, `UI-007..015`, `CAND-UI-004`, `CAND-UI-005`:
    - Không cuộn toàn trang ở `≥ 1366×768`; các nút hành động gom gọn trên 1 hàng toolbar ngăn bằng dấu `|` (`UI-014`); không sinh Alert diễn giải thừa; có chỉ báo tiến trình khi đồng bộ/đóng gói `.zip` (`UI-013`).
    - Đủ 3 Tab Detail (*Tổng quan & Cảnh báo Lỗi*, *Trình sinh Prompt Đa-Stack*, *Xem trước Chuẩn Đa-AI & Lịch sử*), Modal *Thêm/Sửa mục*, Modal *Nhập gói dự án*, Modal *Đóng gói Starter Kit cho Dự án mới*.
- Test viết trước: `tests/unit/test_page_ai_playbook.py` (kiểm tra layout, 4 trạng thái dữ liệu, 0 hex/emoji/`.`, tách callback tuân thủ `CAND-UI-004` & `CAND-UI-005`, phân quyền ẩn/khóa nút sửa cho `TEMPLATE_OWNER`).
- Kiểm tra: `uv run pytest tests/unit/test_page_ai_playbook.py tests/unit/test_ui_hygiene_guards.py tests/unit/test_dark_mode73.py -q` → xanh.

### Bước 6 — Full-Action Playwright E2E & Ponytail Closeout Gate
- Làm:
  - Viết `tests/e2e/test_ai_playbook_e2e.py`: kiểm thử thực tế trên trình duyệt 100% component có action trên `/ai-playbook` (chuyển phân khu Khung Chuẩn ↔ Thư viện Màn hình, tìm kiếm, các bộ lọc Tầng/Danh mục/Dự án, chọn màn hình xem Cảnh báo lỗi, đổi Tech Stack trong Tab Prompt & bấm Sao chép, xem trước cả 5 chuẩn AI, Tạo mới → Sửa → Thăng hạng lên Chung → Khôi phục phiên bản → Xóa mục thử nghiệm, Đồng bộ Repo, Mở Modal Đóng gói & tải thật file `.zip` xác minh giải nén có đủ `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/`, `.github/copilot-instructions.md`, `kb-explorer.html`) kèm đo `requestAnimationFrame < 1500 ms`, kiểm tra 1440×900 & 1366×768 ở cả Light và Dark mode.
  - Chạy toàn bộ cổng kiểm tra tĩnh, bảo mật và audit `ponytail-review`.
- Test viết trước: `tests/e2e/test_ai_playbook_e2e.py`.
- Kiểm tra: `uv run poe typecheck`, `uv run poe lint`, `uv run poe security-check`, `uv run poe schema-introspect --check`, `uv run poe memory-check`, `uv run pytest tests/e2e/test_ai_playbook_e2e.py -q` → xanh 100%.

## Chấp nhận khi
- [ ] Trang `/ai-playbook` hiển thị sẵn đầy đủ 8 danh mục Khung Chuẩn Dự Án và toàn bộ ~25 Hồ sơ Màn hình/Cụm chức năng thực chiến của ReconHub ngay lần mở đầu tiên.
- [ ] Mỗi Hồ sơ Màn hình tách rõ **Cảnh báo Lỗi Nghiệp vụ** (độc lập ngôn ngữ) và **Cảnh báo Lỗi Kỹ thuật/UI**, cho phép chọn **Tech Stack đích** để sinh ngay bản Prompt hoàn chỉnh có nhúng sẵn các cảnh báo này.
- [ ] Chức năng **Đóng gói cho Dự án mới** tải về gói `.zip` chứa đầy đủ cấu hình tương thích cho cả 5 nhóm AI coding agents (`AGENTS.md`/`.agents`, `CLAUDE.md`/`.claude`, `.cursor/rules/*.mdc`, `.github/copilot-*`, `.windsurf`/`.clinerules`), khung tài liệu dự án mới, `kb-bundle.json` và trang tra cứu tĩnh `kb-explorer.html` chạy offline.
- [ ] Hỗ trợ **Import & Merge** gói `kb-bundle.json` từ dự án khác theo `PROJECT_CODE` và thăng hạng mục từ `PROJECT_LOCAL` lên `STACK_PACK` / `UNIVERSAL`, lưu lịch sử phiên bản và ghi `RECON_AUDIT_LOG`.
- [ ] Giao diện đạt chuẩn Fluent Compact + Master–Detail, không cuộn toàn trang ở `1440×900` và `1366×768`, hỗ trợ Sáng/Tối, tuân thủ toàn bộ bài học `UI-001..015`, `SEC-001`, `DB-002`.
- [ ] `uv run poe typecheck`, `uv run poe lint`, `uv run poe test`, `uv run poe security-check`, `uv run poe memory-check` và Playwright E2E full-action 100% xanh; `ponytail-review` đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`).

### Data Model Impact
- [ ] Migration cập nhật (3 bảng `RECON_KB_PROJECT`, `RECON_KB_ITEM`, `RECON_KB_ITEM_REVISION` chạy trên SQLite batch mode và Oracle).
- [ ] DB model cập nhật (`app/db/metadata.py` + `app/services/schema_inspector.py`).
- [ ] `uv run poe schema-introspect` đã chạy.
- [ ] `docs/data-model/schema-manifest.json` đã regenerate.
- [ ] `docs/data-model/schema-history.json` đã cập nhật.
- [ ] Schema drift = 0.
- [ ] Page `/data-model` hiển thị 3 bảng mới đúng phân hệ.
- [ ] Regression tests pass.

## Câu hỏi mở
- _Không còn câu hỏi mở (đã chốt toàn bộ kiến trúc lưu trữ Hybrid DB + Markdown, seed đầy đủ 8 danh mục + hồ sơ màn hình ReconHub, khuôn Prompt đa-stack kèm cảnh báo lỗi nghiệp vụ/kỹ thuật và xuất gói chuẩn đa-AI)._
