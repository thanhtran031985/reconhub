---
name: toi-uu-hieu-nang
description: Dùng khi kiểm tra, profile, benchmark hoặc tối ưu trang Dash chậm, lag, giật main-thread, nhiều HTTP 204/POST lúc mount, phình DOM/layoutHashes (UI-012) hoặc mở nhiều kết nối SQLite NullPool. Áp dụng cả khi người dùng nói "kiểm tra trang chậm", "tối ưu hiệu năng", "benchmark", "profile" hoặc gọi /toi-uu-hieu-nang.
---

# Kiểm tra & tối ưu benchmark trang Dash (ReconHub)

**Nguyên tắc cốt lõi:** Tách vai bằng **subagent riêng** → đo trước khi sửa → xác định đúng nút cổ chai (DB / I/O / payload / callback / DOM) → sửa tối thiểu đúng chỗ → đo lại trước/sau + chạy đủ test & E2E. Không tối ưu mù theo phỏng đoán.

## 0. Quy tắc bắt buộc: Chạy bằng subagent riêng

**Agent đang code tính năng KHÔNG được tự chạy benchmark/tối ưu hiệu năng trong cùng ngữ cảnh.** Bắt buộc tách ra một subagent độc lập để đo khách quan và không làm loãng context code chính:

- Khi cần kiểm tra, đo baseline, profile hoặc tối ưu hiệu năng (kể cả khi được gọi từ `/lam-task` hay trực tiếp qua `/toi-uu-hieu-nang`), agent chính phải gọi `invoke_subagent` với:
  - `TypeName`: `"self"`
  - `Role`: `"Performance Benchmark Optimizer"`
  - `Model`: `"inherit"`
  - `Prompt`: bắt buộc đọc `.agents/skills/toi-uu-hieu-nang/SKILL.md` và nêu rõ:
    - Chế độ: **`audit-only`** (chỉ chạy Bước 1–2, báo cáo số đo & đề xuất, không sửa code) hoặc **`optimize`** (chạy đủ Bước 1–5 sau khi người dùng đã duyệt sửa).
    - Tham số màn hình: `--route`, `--tables`, `--wait-selector`, `--layout-arg` (nếu có).
    - Phạm vi file được phép sửa (chỉ ở chế độ `optimize`) và test unit/E2E liên quan.
- **Nhiệm vụ agent chính sau khi giao:** dừng gọi tool chờ thông báo từ subagent; không tự chạy song song `bench_page.py` hay tự sửa tối ưu trùng phạm vi. Khi subagent trả kết quả, chuyển nguyên bảng Trước → Sau (hoặc bảng chẩn đoán) cho người dùng.
- Chỉ khi chính **bạn là subagent được giao vai `Performance Benchmark Optimizer`** mới thực thi trực tiếp Mục 2 bên dưới.

## 1. Khi nào áp dụng (và khi nào dừng)

- **Bắt buộc chạy benchmark khi:**
  - Người dùng báo trang mở chậm, click lag, giật cuộn hoặc phản hồi lâu.
  - Task tạo/sửa trang UI nhiều bảng/dòng/node, sửa `layout()`, thêm callback tần suất cao, hoặc viết JS canvas/explorer/grid.
  - Task thêm nhiều lời gọi service tuần tự trong `layout()` hoặc `load_*`.
- **Ngưỡng đạt (dừng tối ưu sâu khi đã đạt hết các ngưỡng sau):**

| Chỉ số | Ngưỡng tốt | Cảnh báo cần tối ưu |
| --- | --- | --- |
| `layout()` Python (warm) | `< 50 ms` | `≥ 100 ms` |
| Số kết nối SQLite trong `layout()` | `1` (bundle) | `≥ 3` kết nối tuần tự (`NullPool`) |
| `dash_nodes` trong `layout()` | `< 400` | `≥ 500` hoặc có `ALL` dict ID lặp theo cột/dòng |
| Payload JSON `layout()` | `< 150 KB` | `≥ 250 KB` |
| `requestAnimationFrame` (`rAF`) | `< 30 ms` | `≥ 100 ms` (cứng chặn `< 1500 ms` theo `AGENTS.md`) |
| POST/204 thừa khi mở trang hoặc đổi filter/tab | Không gọi DB/preview khi modal/tab đóng | Bắn dry-run/preview/reload cả tab ẩn lúc mount |

## 2. Quy trình 5 bước (thực thi bên trong subagent)

### Bước 1 — Chạy Baseline cô lập
Không probe server dev `127.0.0.1:8050` bằng `curl`/script và không copy nguyên file `data/recon_app.db` (có thể nặng > 1 GB). Chạy script tiện ích đi kèm để dựng SQLite tạm gọn (~200 KB) và đo cả Python lẫn Chromium:

```powershell
uv run python .agents/skills/toi-uu-hieu-nang/scripts/bench_page.py `
  --route /inbound-apis `
  --tables RECON_INBOUND_API,RECON_INBOUND_API_TARGET,RECON_INBOUND_API_LOG,RECON_DATASET,RECON_DATASET_COL,RECON_LOOKUP_TYPE,RECON_LOOKUP_CODE `
  --wait-selector "#ia-main-tabs"
```

Với trang có tham số động (VD `/report-models/1`), truyền thêm `--layout-arg 1`. Nếu chỉ cần đo server nhanh trước, thêm `--skip-browser`.

Khi cần đo tương tác cụ thể (click card, expand bảng > 100 cột, search, zoom, chuyển tab, mở modal), đo thêm: thời gian hoàn tất thao tác, số POST (`200`/`204`), `dom`, `rAF`, và xác nhận `console_errors = 0`, `page_errors = 0`.

### Bước 2 — Chẩn đoán theo bảng tra cứu nhanh

| Triệu chứng đo được | Nguyên nhân gốc phổ biến | Hướng xử lý gọn, đúng chuẩn ReconHub |
| --- | --- | --- |
| `sql_ms` thấp nhưng `layout()` warm `≥ 80 ms`, nhiều `PRAGMA` / `connect` | SQLite file dùng `NullPool` ([engine.py](file:///d:/reconhub/app/db/engine.py)); mỗi `@service` mở 1 connection mới + 4 `PRAGMA` | Tách helper `*_in_conn(conn)` và gom thành 1 hàm `@service def get_*_bundle(ctx)` mở đúng 1 connection |
| Lặp `SELECT ... RECON_USER_ROLE` | Gọi quyền chưa qua cache | Dùng `user_role_codes` / `has_role` / `is_admin` trong `app/services/perm.py` (đã cache TTL) |
| 1–2 query SQL chiếm phần lớn byte hoặc thời gian | Đọc `CLOB`/`META_JSON` khi chỉ cần list, `ast.parse` lạnh, N+1 trong vòng lặp | Chiếu cột (column projection), cache theo `mtime`/revision, `chunked_ints()` cho `IN (...)` (`DB-002`) |
| `open_ms` cao, `dom` > 2,000, có POST từ tab/modal ẩn | Dựng sẵn Tabulator/grid/log detail của tab ẩn, hoặc gọi preview trong modal đang đóng | Lazy-load tab ẩn (`loaded: False`), chỉ mount controller JS khi `activeTab` khớp, chặn callback bằng `State(modal_id, "opened")` |
| `mount_posts` nhiều `200`/`204`, bấm 1 nút kéo 3–6 `204` | Callback thay thế cả container chứa toolbar (remount Input), hoặc thiếu short-circuit `prev == next` | Đặt toolbar ngoài container bị thay thế; áp dụng short-circuit (`UI-015`); kiểm tra `CAND-UI-005` (không trộn Input tĩnh với dynamic `ALL`) |
| `dash_nodes ≥ 500`, JSON decode chậm, click lag do `layoutHashes` | Quá nhiều component Dash/dict-ID `ALL` lặp lại (Explorer, Canvas, cây cột) (`UI-012`) | Render bằng DOM thuần trong `app/ui/assets/*.js` (`DocumentFragment` + `createElement`/`createElementNS` + `textContent`, cấm `innerHTML` dữ liệu động, không hex cứng), dùng Event Delegation + inline SVG 12×12. **Cấm server callback output vào host div do JS sở hữu** |

### Bước 3 — Triển khai tối ưu tối thiểu
- **Chỉ kiểm tra?** Dừng lại sau Bước 2, xuất bảng chẩn đoán + đề xuất và chờ người dùng đồng ý trước khi sửa code.
- **Được duyệt sửa?**
  - Sửa gọn đúng nút cổ chai đo được; không refactor code lân cận không liên quan.
  - Giữ nguyên chữ ký hàm Python mà unit test đang gọi trực tiếp (hoặc dùng tham số mặc định tương thích ngược và tách wrapper `@callback` mỏng khi cần tách static vs `ALL` Input).
  - Nếu lazy-load nội dung modal mà nút đóng/xác nhận nằm bên trong, **bắt buộc** tách callback mở modal (chỉ Input tĩnh) và callback đóng/submit (chỉ Input động) để tránh lỗi `CAND-UI-005`.
  - Bắt buộc dọn import thừa, biến/store chết (`rms-canvas-click-store`, v.v.) do chính lượt tối ưu tạo ra.

### Bước 4 — Xác minh & đo lại After
Chạy đủ chuỗi kiểm tra theo thứ tự:
1. `uv run mypy <các file đã sửa>`
2. `uv run ruff check <các file đã sửa>`
3. Unit test liên quan (`uv run pytest tests/unit/... -v`)
4. E2E test liên quan (`uv run pytest tests/e2e/... -v`) — xác nhận mọi action chính (kể cả modal lazy-load, tab lazy-load, lưu/phát hành) chạy thật không lỗi.
5. Chạy lại `bench_page.py` với cùng tham số để lấy số After.

### Bước 5 — Báo cáo Trước → Sau
Xuất bảng so sánh ngắn gọn (không kể chuyện dài):

```markdown
| Chỉ số | Trước | Sau | Thay đổi |
| --- | ---: | ---: | ---: |
| `layout()` Python (cold / warm) | ... | ... | ... |
| Số query SQL / kết nối `NullPool` | ... | ... | ... |
| `dash_nodes` / JSON payload | ... | ... | ... |
| `_pages_content` (enc / dec) | ... | ... | ... |
| `dom` / `mount_posts` (`200`/`204`) | ... | ... | ... |
| Thao tác chính (`rAF`, POST count) | ... | ... | ... |
| `console_errors` / `page_errors` | ... | ... | ... |
```

Đính kèm link `file:///` tới các file đã sửa, lệnh kiểm tra đã chạy và nhắc khởi động lại dev server `http://127.0.0.1:8050` nếu không bật auto-reload.

## 3. Lỗi thường gặp khi benchmark

| Sai lầm | Cách đúng |
| --- | --- |
| Copy nguyên `data/recon_app.db` (`shutil.copy2` bị `WinError 33` hoặc chậm vì DB > 1 GB) | Dùng `bench_page.py` chỉ copy bảng cần thiết (`mode=ro`) sang temp DB (~200 KB) |
| Import trực tiếp `from app.ui.pages import <page>` sau `from app.ui.app import server` gây lỗi duplicate page registry | Luôn lấy `layout` qua `dash.page_registry` |
| Nhầm chi phí `NullPool` connect với truy vấn SQL chậm | Luôn đối chiếu `warm_ms` vs `warm_sql_ms` và `warm_pragmas` |
| Đánh đồng `dom_init` cao với `UI-012` và viết lại pure-DOM khi `layout()` mới là nút cổ chai | Kiểm tra `dash_nodes` + `rAF` trước; chỉ chuyển pure-DOM khi `dash_nodes ≥ 500` hoặc có `ALL` dict ID lặp lớn |
| Lazy-load modal mà quên tách callback mở (static) khỏi callback hủy/xác nhận (dynamic) | Tách làm 2 callback riêng (`CAND-UI-005`) và chạy E2E bấm mở modal |
| Quên rằng server callback vẫn output vào `#host-id` sau khi JS đã tự render bằng `replaceChildren` | Gỡ toàn bộ `Output("#host-id", ...)` khỏi server callback để tránh React `NotFoundError: removeChild` |
