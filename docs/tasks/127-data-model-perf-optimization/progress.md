# Tiến độ — Task 127: Tối ưu hiệu năng trang Mô hình dữ liệu (`/data-model`)

## Bảng theo dõi bước
| Bước | Nội dung | Trạng thái | Ghi chú |
|---|---|---|---|
| 1 | Tạo task 127 & chốt test contract tương thích ngược | ✅ | Hồ sơ task + `plan.md` đầy đủ |
| 2 | Triển khai Gói 1: Backend reflection (1 connection) & caching | ✅ | 6 unit test mới + 105 passed |
| 3 | Triển khai Gói 2: Tối ưu DOM/React & Lazy Drawers | ✅ | 3 unit test mới + 0 Mantine wrapper nặng trong canvas + 0 Tooltip / 4 icon trong explorer |
| 4 | Benchmark thực tế & kiểm thử Playwright E2E | ✅ | `tests/e2e/test_data_model_e2e.py` pass trên Chromium thật (1440×900 & 1366×768, Light & Dark) |
| 5 | Chạy toàn bộ kiểm tra & `ponytail-review` đóng task | ✅ | `125 passed`, `lint=0`, `typecheck=0`, `security=6/6`, `memory=OK`, `schema=up-to-date`, `ponytail-review: Ship.` |

## Kết quả đo đạc trước & sau tối ưu (DB dev SQLite: 75 model tables / 1.007 columns / 94 FKs / 126 history events)
| Chỉ số | Trước tối ưu | Sau tối ưu | Cải thiện |
|---|---|---|---|
| SQLite `connect` count trong `inspect_live_db` | `452` kết nối (75 bảng) | **`1` kết nối duy nhất** | **-99.8%** |
| `get_unique_constraints` calls | `150` lần (2×/bảng) | **`75` lần (1×/bảng)** | **-50%** |
| `_live_drift()` lần đầu (cold) | `12,094.1 ms` (12.1 s) | **`102.25 ms`** | **Nhanh hơn 118.3×** |
| `load_manifest + load_history + _live_drift` (warm TTL 60s) | `12,103.7 ms` | **`0.641 ms`** | **Nhanh hơn ~18,880×** |
| `render_canvas` Mantine wrappers (`Text`/`Stack`/`Group`) | `2,314` components | **`0` components** | **-100%** |
| `render_explorer` `dmc.Tooltip` | `75` Tooltip portals | **`0`** (dùng native `title`) | **-100%** |
| `render_explorer` `DashIconify` | `454` icons | **`4` icons** (4 chevron nhóm) | **-99.1%** |
| Callback Drawer chạy lúc mới mở trang | `3` callbacks (`~650 KB` + `884` node ẩn) | **`0` callbacks** (lazy khi mở Drawer) | **-100%** |
| Thời gian mở `/data-model` thực tế trên Chromium (E2E) | ~14–16 s | **`1,37 s` (cold) / `1,02 s` (warm)** | **Nhanh hơn ~10–15×** |
| Bấm action menu (`Xem columns` / `Center` / `Xem lịch sử`) | **`321,6 s`** (treo cứng vòng quay) | **`0,67 s`**, không treo spinner | **Nhanh hơn ~477×** |
| Bấm **Đồng bộ schema** trên 75 bảng (`75 → 75`) | **`322,6 s`** ("Page Unresponsive") | **`1,81 s`** (`main_thread_ping = 4 ms`) | **Nhanh hơn ~178×** |
| Xóa từ khóa tìm kiếm (2 bảng → 75 bảng) | `17,1 s` | **`0,67 s`** | **Nhanh hơn ~25×** |

## Xử lý triệt để lỗi treo "Page Unresponsive" khi bấm Đồng bộ schema & action menu
- **Nguyên nhân gốc xác định bằng Chrome CDP CPU Profiler**:
  - `dash_renderer.v4_5_0.min.js` (offset `243379`/`243628`) có nhánh `if ("dashChildrenUpdate" in ...)` duyệt toàn bộ `Object.entries(state.layoutHashes)` cho mỗi component mang cờ `dashChildrenUpdate` khi re-render.
  - Khi Explorer (75 `dmc.Menu` = 675 component) và ER Canvas (75 bảng + 1.007 cột + 94 FK lines = 7.669 Dash nodes) cùng nằm trong `state.layoutHashes` (~9.500 entries), mỗi lần `update_workspace` replace 75 bảng tạo ra ~6,4 triệu phép lặp `split(",")`, đóng băng main thread Chromium **196–322 giây** ("Page Unresponsive").
- **Khắc phục triệt để**:
  - Chuyển toàn bộ Explorer & ER Canvas runtime sang **Clientside `DocumentFragment` Renderer** (`app/ui/assets/data_model_canvas.js`, chỉ dùng `document.createElement` + `.textContent`, an toàn XSS) vẽ vào 2 host div rỗng (`#data-model-explorer-host`, `#data-model-canvas-host`) tách biệt hoàn toàn với skeleton của React.
  - Thay 75 `dmc.Menu` bằng **1 singleton context menu HTML thuần** (`#data-model-row-menu`) + Event Delegation cho toàn bộ 619 nút tương tác và 1 callback `handle_menu_action` không ghi thừa `data-model-ui-store` khi mode không đổi.
  - Giảm `state.layoutHashes` từ ~9.500 entries xuống ~90 entries; `update_workspace_runtime` chỉ truyền JSON spec ~75 KB; bấm Đồng bộ schema trên 75 bảng chỉ còn **1,81 giây** (`main_thread_ping = 4 ms`).

## Nâng cấp giao diện ER Diagram & cân đối nút thu nhỏ Chi tiết
- Thiết kế lại card ER Diagram đồng bộ `/report-models/1` (nền canvas trung tính, header card tràn viền + pill phân hệ + số cột, dòng cột cao 24px có badge `PK`/`FK`/`UQ`, 100% design tokens Light/Dark).
- Bổ sung thanh toolbar ER Diagram với **`Auto Layout`**, **`Undo vị trí`**, cụm Zoom (`-`, `%`, `+`, **`Fit`**), **94 đường nối SVG Cubic Bezier** nối chính xác cột-tới-cột kèm chấm đầu nối, hỗ trợ kéo thả card 60fps & Pan canvas.
- Gom nút thu nhỏ/mở lại vào nhóm `gap=0` ở cả bảng Chi tiết và Schema Explorer để căn sát mép phải cân đối (`12px` khớp nhau tuyệt đối).
- Đã ghi nhận bài học `UI-012` trong `docs/ai-memory/lessons/` và đồng bộ chỉ mục.

## Audit `ponytail-review`
- Đã rà soát toàn bộ diff và caller/callee liên quan; dọn CSS dead rule, siết guard lazy drawer (`if not opened`), bỏ import/ignore thừa, đảm bảo an toàn XSS (0 `innerHTML`) và React unmount safety (host div tách khỏi skeleton).
- Kết quả cuối: `127 passed`, `lint=0`, `typecheck=0`, `security=6/6`, `memory=OK`, `schema=up-to-date`, `Must fix = 0`, `Should fix = 0`, **`Verdict: Ship.`**.
