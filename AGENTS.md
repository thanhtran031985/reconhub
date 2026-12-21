# ReconHub — Hướng dẫn cho agent (Antigravity)

File này luôn được nạp. Quy tắc theo vùng code ở `.agents/rules/` (tự nạp theo glob), quy trình lặp lại ở `.agents/skills/`.

## Dự án
ReconHub là web app nội bộ đối soát file Excel với Oracle. Người dùng đăng ký **template** (mapping cột Excel và cột DB về trường logic; bảng/view nguồn + cột lọc Từ ngày, Đến ngày, Đơn vị; profile gồm Group by và Measure SUM/COUNT, sai số), rồi upload file, nhập khoảng ngày giờ tìm kiếm và chạy. Kết quả: Khớp, Lệch giá trị, Thiếu trong DB, Thiếu trong Excel, Không nhất quán, Trùng khóa, Không hợp lệ. Dữ liệu Excel đã nạp là **dữ liệu tạm**, người dùng **chủ động xóa** (không tự xóa).

- Vai trò: Admin, Template Owner, Operator, Viewer. Người dùng và vai trò lưu trong RECON_APP; đăng nhập bằng username/mật khẩu của ứng dụng.
- File mẫu (dữ liệu tổng hợp theo cấu trúc file DTP thật): `samples/dtp_sample_200.xlsx`; template mẫu `samples/templates/DTP_HOA_DON_TAC_NGHIEP.json`.
- Tài liệu: `docs/PRD.md` (theo màn hình), `docs/specs/00–08` (nguồn chi tiết), `docs/DESIGN_SYSTEM.md`, `designs/` (CHỈ ĐỌC).

## Môi trường
- Máy dev: **Windows**, chạy Python trực tiếp (không Docker). Kết nối Oracle server qua **VPN** bằng python-oracledb chế độ Thin (không cần Oracle Client).
- Đối tượng test trên Oracle do người dùng tạo tay bằng `scripts/oracle/*.sql`. Agent KHÔNG tự tạo/xóa đối tượng trên Oracle; test tích hợp Oracle chỉ đọc bảng test đã có và tự **skip** khi thiếu biến `ORACLE_TEST_*` trong môi trường.
- Lệnh chạy bằng **poethepoet**: `uv run poe <tên>` (khai báo trong `pyproject.toml`), dùng được trên Windows và Linux. Lệnh shell trong task viết dạng PowerShell-compatible; đường dẫn dùng `pathlib`, không hardcode `/` hay `\`.

## Stack (toàn Python)
- Giao diện: Dash 3 + dash-mantine-components 2.x (Mantine v8), dash-ag-grid, dash-iconify (bộ `lucide:`), Mermaid nạp từ `app/ui/assets/`. Trước khi viết code UI, đọc trang của component cần dùng ở https://www.dash-mantine-components.com/llms.
- Nghiệp vụ: Python 3.12, Pydantic v2, Polars, fastexcel/calamine, XlsxWriter, SQLAlchemy 2 Core, Alembic, python-oracledb (Thin), cryptography, argon2-cffi, structlog. Quản lý gói: uv. Lệnh: poethepoet. Test: pytest, pytest-playwright. Lint/type: ruff, mypy.
- RECON_APP (người dùng, metadata, hàng đợi, dữ liệu Excel tạm, kết quả): mặc định **SQLite** (`data/recon_app.db`, WAL). Chuyển được sang **Oracle** (spec 08).
- Nguồn đối soát: Oracle, khai báo ở Data Sources, user chỉ đọc.
- Đăng nhập: bảng `RECON_USER` trên RECON_APP, mật khẩu băm argon2, phiên Flask. Không dùng Entra ID.
- Chạy server: dev dùng server Dash; triển khai Windows dùng waitress + Windows Service, Linux dùng gunicorn + systemd (task 16).

## Cấu trúc mã
```
app/ui/          app.py, theme.py (sinh ra), layout/, pages/ (dash.register_page), components/, assets/
app/services/    nghiệp vụ, trả ServiceResult
app/engine/      hàm thuần: reader, normalize, filters, aggregate, sql_builder, fetch, compare, export
app/repo/ app/db/  SQLAlchemy Core: metadata.py (nguồn sự thật schema), engine.py, dialect.py (SQLite | Oracle)
app/schemas/     Pydantic: TemplateConfig, RunParams, ServiceResult, errors.py
app/core/        config, auth (mật khẩu, phiên), crypto, audit, time
app/routes/      Flask: /health, /download/*, /login, /logout
app/cli.py       lệnh quản trị: create-admin, reset-password, purge-temp, migrate-metadata
worker/          lấy job từ RECON_RUN_QUEUE
migrations/      Alembic (SQLite batch mode và Oracle)
tests/           unit, integration, golden/, e2e/
scripts/         tasks_dashboard.py, design_system.py, gen_dmc_theme.py, oracle/*.sql
data/ storage/ backup/   SQLite, file upload/cache/export, bản sao lưu (gitignore)
```

## Cấu trúc task
`docs/tasks/README.md` là bảng tổng (cột #, Task, Trạng thái, Phụ thuộc, Nhánh git). Mỗi task `docs/tasks/NN-slug/` có `task.md` (yêu cầu, KHÔNG tự sửa), `progress.md` (agent cập nhật sau mỗi bước), `plan.md` (kế hoạch đã duyệt), `decisions.md`, `checklist.md` (ghi và cập nhật test case), `_archive/`. Nhánh `feat/NN-slug`. `docs/tasks/dashboard.html` sinh bởi `uv run poe tasks-dashboard`, không sửa tay.
Trạng thái: ⬜ chưa làm · 🔄 đang làm · ❓ có code chưa rà soát · ⚠️ khác task.md · ❌ thiếu · ✅ xong.

## Quy tắc phản biện kỹ thuật trước khi sửa (Challenge-before-Edit)
Không tự động đồng ý hoặc sửa theo mọi yêu cầu một cách dễ dãi. Trước khi sửa code theo yêu cầu thay đổi chức năng/UX của người dùng, đọc code liên quan + `docs/ai-memory/` và áp dụng **phản biện có chọn lọc**:
- **Sửa nhỏ, rõ ràng, không chạm tín hiệu đỏ** (sửa bug rõ nguyên nhân, đổi nhãn/token, bỏ phần tử thừa đúng chuẩn UI): thực hiện thẳng, không hỏi dài dòng.
- **Tự soi 5 nhóm tín hiệu đỏ (Red Flags)** — nếu yêu cầu chạm ít nhất 1 nhóm hoặc có cách làm gọn/bền hơn đạt cùng mục tiêu, **bắt buộc dừng lại phản biện trước khi viết code**:
  1. **Biên dữ liệu & mở rộng**: chỉ đẹp với mẫu nhỏ (2 cấp, ít dòng, tên ngắn) nhưng dễ vỡ/tràn khi lên 5–10 cấp, dữ liệu lớn, chuỗi dài hoặc giá trị rỗng.
  2. **Toàn vẹn nghiệp vụ & tương thích ngược**: làm mất vết audit (`RECON_AUDIT_LOG`), phá luồng cũ, mất tương thích SQLite/Oracle, hoặc phải hardcode theo 1 trường hợp riêng thay vì cấu hình hóa.
  3. **Bảo mật & phân quyền**: nới lỏng RBAC/Maker–Checker, cho sửa/xóa bản ghi đang khóa/đã chốt, hoặc chỉ chặn ở UI mà thiếu chặn server-side ở `app/services`.
  4. **UX & mật độ màn hình (`1440×900` / `1366×768`)**: lặp thông tin đã thể hiện bằng badge/disabled (`UI-014`), phá nhất quán với các màn Master–Detail khác, hoặc gây tràn ngang / mất chiều cao vùng làm việc chính.
  5. **Kiến trúc, hiệu năng & phạm vi ảnh hưởng**: tác động ngoài dự kiến lên component/service dùng chung, phát sinh vòng lặp callback Dash, phình DOM (`UI-012`), trộn Input tĩnh–động (`CAND-UI-005`), hoặc truy vấn N+1.
- **Cách trình bày phản biện (ngắn gọn ~8–12 dòng, có bằng chứng)**:
  1. **Điểm hợp lý**: phần nào giải quyết đúng mục tiêu gốc.
  2. **Rủi ro / điểm chưa tối ưu**: chỉ rõ **kịch bản gãy cụ thể** dựa trên code/spec thật (cấm nói chung chung cho có).
  3. **Phương án tối ưu hơn**: đề xuất 1–2 hướng thay thế kèm so sánh ưu/nhược điểm ngắn.
  4. **Chốt hướng**: hỏi người dùng xác nhận trong 1 lượt; khi người dùng đã cân nhắc và chốt giữ phương án gốc thì tôn trọng và triển khai trọn vẹn (ghi `decisions.md` nếu đáng lưu vết).

## Quy trình khi làm một task (chi tiết: skill `lam-task`)
- Mở phiên mới hoặc sau khi ngữ cảnh bị nén: đọc `docs/tasks/README.md` → `task.md` → `progress.md` → `decisions.md`, tiếp tục từ bước dở, không làm lại bước ✅.
- Trước khi tạo task mới (`tao-task`) hoặc lập **Implementation Plan** (`lam-task`): bắt buộc **tra cứu 2 chiều** rồi mới đề xuất giải pháp:
  1. **Nội bộ codebase**: các chức năng, màn hình, service và component tương tự đã có trong ReconHub để đồng bộ UX pattern và tái sử dụng tối đa.
  2. **Chuẩn ngành / Big Tech & hãng chuyên dụng**: khảo sát tối thiểu 2–3 giải pháp tương đương từ các hãng công nghệ lớn hoặc sản phẩm chuyên dụng dẫn đầu, **bắt buộc so sánh rõ ưu điểm và nhược điểm** của từng hướng (kiến trúc, UX workflow, data schema, DX/API contract, chi phí vận hành), từ đó chọn và chắt lọc phần tinh gọn phù hợp stack ReconHub (tránh over-engineering).
- Luôn lập **Implementation Plan** trước (kèm khối **Giả định đang dùng** 2–3 dòng để phơi bày các giả định ngầm/đa nghĩa trước khi code, khối đối chiếu Benchmark Nội bộ + **so sánh ưu/nhược điểm Big Tech/hãng chuyên dụng**, phương án **thiết kế tái sử dụng cho module khác / tránh hardcode**, và khối kiểm soát `ponytail-review`: liệt kê helper/component sẵn có để tái sử dụng, chống N+1/reflection thừa và kiểm quyền server-side). Khi được duyệt: chép nguyên văn vào `plan.md`, tạo nhánh `feat/NN-slug`, đổi trạng thái 🔄.
- Làm đúng thứ tự các bước trong task.md. Viết test hành vi trước (thấy đỏ) rồi code cho xanh.
- Sau MỖI bước: chạy phần "Kiểm tra"; tự rà soát diff theo `ponytail-review`; cập nhật `progress.md`; chạy `uv run poe tasks-dashboard`; báo cáo ngắn; đề xuất commit `NN-slug: step N — <mô tả>`; **DỪNG** chờ "continue". Chỉ commit khi được đồng ý.
- Khác task.md/spec/thiết kế: ghi `decisions.md`. Mơ hồ hoặc mâu thuẫn: DỪNG và hỏi. Chi tiết nhỏ: tự suy ra từ spec, báo đã suy ra gì.
- Không cài package ngoài danh sách Stack khi chưa hỏi.
- Xong task (skill `dong-task`): bắt buộc chạy audit `ponytail-review` trên toàn diff đạt `Must fix = 0`, `Should fix = 0` (`Verdict: Ship.`) trước khi đổi trạng thái ✅ trong `docs/tasks/README.md`.

## Quy tắc code (mọi task)
- Nghiệp vụ chỉ ở `app/services` và `app/engine`. Callback Dash chỉ lấy người dùng hiện tại, validate bằng Pydantic, gọi service, dựng lại component.
- Service nhận `ctx` (người dùng hiện tại), tự kiểm quyền, trả `ServiceResult {ok, data | code, message, details}`; `code` từ `app/schemas/errors.py`; `message` tiếng Việt có dấu. Không để exception lọt ra giao diện.
- Truy cập RECON_APP chỉ qua SQLAlchemy Core trong `app/repo`. Khác biệt SQLite/Oracle gom ở `app/db/dialect.py`.
- Đổi schema bằng Alembic revision chạy được trên SQLite (batch mode) và Oracle.
- Không có secret trong component, `dcc.Store`, log, audit. Mật khẩu người dùng băm argon2; mật khẩu Data Source mã hóa Fernet.
- Chỉ dùng design token (theme DMC sinh từ `designs/tokens.json`); không viết hex/px trong page.
- **Thiết kế để tái sử dụng & tránh hardcode (cân bằng Simplicity First)**: chỉ tách adapter, schema/registry hoặc UI component dùng chung (`app/engine/`, `app/services/`, `app/ui/components/`) khi có từ 2 caller trở lên hoặc spec xác nhận các module/task sau dùng lại; với 1 caller thì dùng hàm thuần gọn nhẹ, không đẻ abstraction/config suy đoán. Không hardcode quy tắc nghiệp vụ, danh mục, đường dẫn hay nhãn cố định nếu có cách cấu hình hóa gọn hơn; trường hợp bất khả kháng phải hardcode vì hiệu năng, bảo mật hoặc độ đơn giản, bắt buộc ghi rõ lý do trong `plan.md` hoặc `decisions.md`.
- **Sửa gọn trong phạm vi (Surgical Changes)**: chỉ sửa trong phạm vi task và không tự ý refactor/định dạng lại code lân cận không liên quan; đồng thời phải tự dọn sạch import thừa, biến/hàm mồ côi do chính lượt sửa của mình tạo ra. Không thêm tính năng ngoài `task.md`.
- Trước khi báo xong: `uv run poe typecheck`, `uv run poe lint`, `uv run poe test` xanh; task có giao diện chạy thêm `uv run poe e2e` và bắt buộc **kiểm kê + bấm thử 100% component có action trên màn hình** (mọi nút header/toolbar, dropdown/filter, context menu 3 chấm, nút trong modal/drawer/empty state, click/dblclick tương tác) kèm đo phản hồi main thread (`requestAnimationFrame` `< 1500 ms` + hết `.dash-spinner`, không thoát sớm trước khi callback dây chuyền chạy xong).

## Quy tắc cập nhật Data Model Explorer (task 31)
Khi task tạo/xóa/thay đổi TABLE, COLUMN, DATATYPE, NULLABILITY, PK, FK, UNIQUE, INDEX hoặc CONSTRAINT, AI bắt buộc:
1. Cập nhật migration/model đúng workflow (Alembic revision chạy được trên SQLite và Oracle).
2. Chạy `uv run poe schema-introspect` để regenerate `docs/data-model/schema-manifest.json` và `schema-history.json`.
3. Chạy kiểm tra drift (nút **Đồng bộ schema** ở page `/data-model` hoặc `check_live_drift`); drift phải = 0 hoặc được ghi rõ lý do trong decisions.md.
4. Chạy test Data Model Explorer (`tests/unit/test_schema_inspector.py`, `tests/unit/test_schema_drift.py`, `tests/unit/test_page_data_model.py`).
5. Mở page `/data-model` kiểm tra table/column mới xuất hiện đúng phân hệ.
6. Commit các artifact đã regenerate cùng patch của task (manifest/history là file commit, không gitignore).
Page `/data-model` chỉ đọc (READ ONLY): không sửa schema từ UI, không tự tạo migration, không tự sửa drift phát hiện được. CI kiểm tra manifest stale (`uv run poe schema-introspect --check`) và fail khi manifest chưa regenerate.

## Quy tắc nghiệp vụ cốt lõi
- Đọc Excel: mọi cột dạng chuỗi trước, chuẩn hóa sau theo kiểu khai báo. Tiền/số lượng so bằng Decimal, không float.
- `p_from`, `p_to` là ngày giờ người dùng nhập khi chạy (giờ Việt Nam, gồm cả hai đầu), áp cho cả DB và Excel. KHÔNG lấy min/max ngày trong file. Dòng Excel ngoài khoảng phải được đếm và hiển thị.
- Nguồn DB mặc định khai báo bằng bảng/view + cột lọc; hệ thống sinh SELECT có bind param, định danh lấy từ danh sách cột của DB và được quote. SQL tự viết là chế độ nâng cao, phải qua SQL guard.
- Template có version; run ghi version đã dùng; kết quả và tham số run DONE không sửa.
- Dữ liệu tạm (Excel đã nạp, file gốc, cache) **chỉ xóa khi người dùng yêu cầu** (spec 04 mục 12). Hệ thống chỉ cảnh báo khi vượt ngưỡng. Sau khi xóa, giao diện nói rõ "Dữ liệu Excel gốc đã xóa lúc …".
- Thay đổi người dùng, template, data source, issue, mọi lần xóa dữ liệu tạm: ghi `RECON_AUDIT_LOG` trong cùng transaction.

## Giao diện (chi tiết: rule `ui-dash`)
Máy tính trước (1440×900, dùng được 1366×768). Tiếng Việt có dấu, giữ thuật ngữ Template, Profile, Measure, Group by, Data Source, Run, Dry-run. Không emoji, không dấu chấm than. Màu trạng thái luôn kèm icon và chữ. Mỗi bảng/màn có 4 trạng thái: đang tải, trống, lỗi (giữ dữ liệu cũ + Thử lại), có dữ liệu. Mã, số hóa đơn, SQL dùng font mono.

Phong cách: Fluent Compact + Master–Detail (chi tiết rule ui-dash, mẫu designs/reference/preview-fluent.html). Không áp dụng docs/design/DESIGN_STYLE_PROMPTS.md trừ khi được yêu cầu.

## Bảo mật môi trường
KHÔNG đọc `.env` (biến nằm trong `.env.example`; cần biến mới thì thêm vào đó và báo người dùng điền). KHÔNG ghi vào Oracle UAT/PROD. Test chỉ dùng schema test do người dùng chỉ định.

## Lệnh (`uv run poe <tên>`)
- `install` (`uv sync`), `dev` (Dash cổng 8050 + worker), `worker`, `test`, `test-engine` (không cần Oracle), `test-oracle` (cần VPN + biến ORACLE_TEST_*), `typecheck`, `lint`, `format`, `security-check`.
- `db-migrate` (Alembic trên `RECON_DB_URL`), `db-seed` (user mẫu, template DTP, Data Source test), `theme` (sinh theme DMC), `design-system` (sinh DESIGN_SYSTEM.md + tokens.css), `e2e`, `tasks-dashboard`, `memory-check`, `memory-reindex`.
- Quản trị: `uv run python -m app.cli create-admin`, `reset-password`, `purge-temp`, `migrate-metadata` (thêm dần theo task).

## Project learning memory (chi tiết: skill `bai-hoc`)
Trước khi sửa code:
1. Đọc `docs/ai-memory/README.md` (progressive loading — không nạp toàn bộ `lessons/`).
2. Xác định các bài học `active` khớp với file dự kiến sửa (`docs/ai-memory/by-source/`), công nghệ và error signature (`search_lessons.py`).
3. Chỉ đọc các file bài học liên quan; áp dụng `Prevention checklist` trước khi code và ghi rõ ID bài học trong `plan.md`.

Sau khi xử lý một lỗi không tầm thường:
1. Xác minh nguyên nhân gốc và permanent fix bằng test hoặc bằng chứng tương đương.
2. Chạy workflow `/bai-hoc ghi` (`.agents/skills/bai-hoc/SKILL.md`), ưu tiên cập nhật bài học hiện hữu thay vì tạo trùng lặp (`detect_duplicates.py`).
3. Ưu tiên bổ sung automated regression guard hơn quy tắc tài liệu thuần túy; chạy `uv run poe memory-check`.
4. Tuyệt đối không lưu secret, thông tin xác thực hoặc dữ liệu production nhạy cảm.

## Skill bổ sung & thứ tự ưu tiên
- **Ưu tiên quy trình dự án:** Khi làm hoặc đóng task trong `docs/tasks/`, luôn ưu tiên [`AGENTS.md`](AGENTS.md) và các skill nội bộ (`.agents/skills/lam-task`, `dong-task`, `bai-hoc`, `ra-soat-ui`, `toi-uu-hieu-nang`, `tao-task`) cao hơn skill plugin ngoài (giữ đúng luồng `plan.md`, test trước, dừng chờ `"continue"`, chỉ commit khi được đồng ý, không tự tách worktree nếu không được yêu cầu).
- **Từ `obra/superpowers`** (cài qua Marketplace plugin `antigravity-plugins-partners/plugin/superpowers`):
  - Dùng bổ trợ trực tiếp: `systematic-debugging` (truy nguyên nhân gốc khi debug), `brainstorming` (chốt thiết kế trước `/tao-task` cho tính năng mới), `requesting-code-review` và `receiving-code-review` (rà soát diff/phản hồi review), `dispatching-parallel-agents` (chạy song song tác vụ độc lập).
  - Các skill trùng vòng đời với `lam-task`/`dong-task` (`using-superpowers`, `writing-plans`, `executing-plans`, `subagent-driven-development`, `test-driven-development`, `using-git-worktrees`, `finishing-a-development-branch`, `verification-before-completion`): chỉ tham khảo kỹ thuật bổ sung, không ghi đè quy trình `docs/tasks/`.
- **Từ `dietrichgebert/ponytail`** (bổ sung chọn lọc vào workspace, bỏ qua hooks/script POSIX, **tích hợp tự động vào `lam-task` & `dong-task`**):
  - `ponytail-review` ([`.agents/skills/ponytail-review/SKILL.md`](.agents/skills/ponytail-review/SKILL.md)): bắt buộc chạy tự động khi lập `plan.md` (chống viết lặp helper, kiểm soát O(N)/RBAC), sau mỗi bước và khi đóng task (`Must fix` / `Should fix` = 0, `Verdict: Ship.`); rà soát cả caller/callee liên quan theo thứ tự đúng logic, an toàn, chịu tải, đủ test, tốc độ và gọn nhẹ.
- **Benchmark & tối ưu hiệu năng (`toi-uu-hieu-nang`)** ([`.agents/skills/toi-uu-hieu-nang/SKILL.md`](.agents/skills/toi-uu-hieu-nang/SKILL.md)): **bắt buộc giao subagent riêng** (`Performance Benchmark Optimizer`, không để agent đang code tự chạy) để đo baseline cô lập bằng `bench_page.py`, chẩn đoán `NullPool` / SQL / `UI-012` / lazy-load tab–modal / `CAND-UI-005` / `rAF`, tối ưu tối thiểu và đo lại Trước → Sau; đã tích hợp vào `lam-task`.

