# PROMPT / SPEC — Dynamic Form & Form Designer (ReconHub)

> **Dành cho AI coding agent (Claude Code / Antigravity).** Đọc toàn bộ tài liệu trước khi làm. Tài liệu này là nguồn sự thật (source of truth) cho chức năng. Prototype tham chiếu giao diện/hành vi: `docs/prototypes/ReconHub_Form_Designer_Prototype.html`.

---

## 0. CHẾ ĐỘ LÀM VIỆC (BẮT BUỘC)

1. **Chế độ mặc định: GENERATE-TASK-ONLY.** Lần chạy đầu tiên, agent **chỉ** được:
   - Đọc mã nguồn hiện tại, `CLAUDE.md`, `docs/lessons/*` (nếu có) và tài liệu này.
   - Tạo/cập nhật file task theo mục 13 vào `docs/tasks/dynamic-form/`.
   - Ghi lại câu hỏi mở / giả định vào `docs/tasks/dynamic-form/OPEN_QUESTIONS.md`.
   - **KHÔNG** sửa code, **KHÔNG** chạy migration.
2. Chỉ triển khai task khi người dùng chỉ định rõ: *"Thực hiện task DF-xx"*. Mỗi lần chỉ làm đúng task được giao.
3. **Không mở rộng phạm vi.** Không refactor, đổi tên, format lại file/màn hình ngoài phạm vi task. Thấy vấn đề ngoài phạm vi → ghi vào `OPEN_QUESTIONS.md`.
4. **Không đổi stack, không thêm thư viện** ngoài danh sách mục 2 nếu chưa được duyệt.
5. Trạng thái task chỉ dùng: `todo | in_progress | completed | partial | blocked`. `completed` chỉ khi **tất cả** tiêu chí nghiệm thu đạt và có bằng chứng (lệnh đã chạy + kết quả). Unit test **không** thay thế integration test.
6. Trước mỗi task: đọc `docs/lessons/` để tránh lặp lỗi cũ. Sau khi sửa được một lỗi thật: ghi bài học (triệu chứng → nguyên nhân → cách sửa → cách xác minh).
7. Khi không chắc API của thư viện (Dash / dash-mantine-components) → kiểm tra phiên bản đang cài (`uv pip show ...`) và đọc docstring/source thay vì đoán.

---

## 1. BỐI CẢNH & MỤC TIÊU

### 1.1. Vấn đề hiện tại
Mỗi màn hình CRUD (ví dụ **Thư viện LOV**, **Nguồn dữ liệu**) được code cứng: layout, callback load, insert/update, validate. Thêm 1 field phải sửa **5 chỗ** × N màn hình.

### 1.2. Mục tiêu
Thêm/sửa field **chỉ bằng cấu hình (metadata)**, không sửa code màn hình:
- Đăng ký field không giới hạn số lượng.
- Chọn kiểu dữ liệu, định dạng, LOV dùng chung, giá trị mặc định, ràng buộc.
- Kéo thả vị trí theo Tab → Section → Dòng → lưới 12 cột.
- Điều kiện ẩn/hiện, chỉ đọc, khoá khi sửa.
- Xem trước, publish theo phiên bản, khôi phục phiên bản cũ.
- Một **renderer chung** + một **save service chung** dùng cho mọi màn hình đã đăng ký.

### 1.3. Mô hình lưu trữ đã chốt: **HYBRID**
| Loại field | Lưu ở đâu | Khi nào dùng |
|---|---|---|
| `CORE` | Cột thật trong bảng nghiệp vụ | Field lõi, có sẵn, cần ràng buộc DB / join / index |
| `EXT` | Key trong cột JSON `ext_attrs` (TEXT) của bảng nghiệp vụ | Field đăng ký thêm — **không ALTER TABLE lúc runtime** |

Không dùng: tự sinh DDL lúc runtime, EAV.

### 1.4. Phạm vi
**Trong phạm vi**
- Bảng metadata + migration.
- Metadata repository + cache.
- Rules engine (visible/readonly) dạng JSON DSL.
- Dynamic Form Renderer (Dash pattern-matching callbacks).
- Generic Save Service (coerce → validate → tách CORE/EXT → SQL tham số hoá → audit).
- Màn hình **Form Designer** (theo prototype).
- Pilot: chuyển màn hình **Thư viện LOV** sang dynamic.

**Ngoài phạm vi (không làm)**
- Wizard nhiều bước (đăng ký template đối soát), Model Studio, Report Studio — chỉ có thể nhúng vùng "Thông tin bổ sung" ở giai đoạn sau, **không** chuyển toàn bộ.
- Lưới dữ liệu (grid) động, import/export metadata giữa môi trường (ghi lại làm backlog).
- Field kiểu file đính kèm, công thức tính toán.

---

## 2. STACK & RÀNG BUỘC KỸ THUẬT

- Python, quản lý bằng **uv**. Không Docker. Phát triển trên **Windows**, phải chạy được trên Linux.
- UI: **Python Dash + dash-mantine-components (DMC)** — dùng phiên bản đang có trong dự án.
- DB nội bộ: **SQLite** (cần JSON1: `json_extract`, `json_patch`, `json_set` — kiểm tra `SELECT sqlite_version();`, yêu cầu ≥ 3.38).
- Oracle chỉ là nguồn dữ liệu (cho LOV kiểu SQL) qua kết nối Data Source hiện có — **không** thay đổi.
- Phong cách UI: **Fluent Compact + Master–Detail**, control nhỏ gọn, icon có tooltip, hạn chế cuộn toàn trang.
- Kéo thả: **không dùng CDN**. Giai đoạn 1 dùng nút di chuyển; giai đoạn 2 dùng HTML5 Drag & Drop thuần trong `assets/` + clientside callback (không thêm thư viện JS nếu chưa duyệt).
- Không dùng `eval/exec` cho rule. Không ghép chuỗi giá trị người dùng vào SQL.

---

## 3. KIẾN TRÚC

```
Form Designer (UI cấu hình) ──publish──► meta_entity / meta_field / meta_form_layout (SQLite)
                                                │
                       MetaRepository (cache theo entity + version)
                                                │
            ┌───────────────────────────────────┼──────────────────────────────┐
            ▼                                   ▼                              ▼
  DynamicFormRenderer               RulesEngine (Python + JS)        GenericSaveService
  (dựng component từ layout)        visible_when / readonly           coerce → validate → split
            │                                                          CORE/EXT → SQL → audit
            └──────── LovService (Thư viện LOV hiện có, cache) ────────┘
```

### 3.1. Cấu trúc thư mục đề xuất
> Điều chỉnh theo cấu trúc thực tế của dự án; nếu khác, ghi lý do trong task DF-01.

```
app/
  dynamic_form/
    __init__.py
    models.py            # dataclass: EntityMeta, FieldMeta, LayoutMeta, Rule
    repository.py        # đọc/ghi metadata, versioning, cache
    rules.py             # đánh giá JSON DSL (Python)
    coercion.py          # chuyển kiểu theo data_type
    validation.py        # validate theo metadata
    save_service.py      # insert/update chung + audit
    renderer.py          # metadata → DMC components
    callbacks.py         # pattern-matching callbacks dùng chung
    ids.py               # hàm tạo id component chuẩn
    errors.py
  pages/
    form_designer/
      layout.py
      callbacks.py
      state.py           # thao tác layout thuần Python (move/insert/span) – testable
  assets/
    dynamic_form_rules.js     # clientside: ẩn/hiện tức thì
    form_designer_dnd.js      # giai đoạn 2
migrations/
  00xx_dynamic_form.sql
docs/tasks/dynamic-form/
tests/dynamic_form/
```

---

## 4. MÔ HÌNH DỮ LIỆU

### 4.1. DDL (SQLite)

```sql
CREATE TABLE IF NOT EXISTS meta_entity (
  entity_code          TEXT PRIMARY KEY,                 -- 'LOV', 'DATA_SOURCE'
  entity_name          TEXT NOT NULL,
  table_name           TEXT NOT NULL,                    -- bảng vật lý (whitelist)
  pk_column            TEXT NOT NULL,
  ext_column           TEXT NOT NULL DEFAULT 'ext_attrs',
  list_title_field     TEXT,
  list_subtitle_field  TEXT,
  menu_code            TEXT,                             -- liên kết phân quyền menu hiện có
  is_active            INTEGER NOT NULL DEFAULT 1,
  created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_by TEXT, updated_at TEXT
);

-- Bản NHÁP đang chỉnh (designer làm việc trên bảng này)
CREATE TABLE IF NOT EXISTS meta_field (
  entity_code        TEXT NOT NULL REFERENCES meta_entity(entity_code),
  field_code         TEXT NOT NULL,          -- ^[A-Z][A-Z0-9_]{1,49}$, khoá sau publish
  label              TEXT NOT NULL,
  help_text          TEXT,
  data_type          TEXT NOT NULL CHECK (data_type IN
                     ('TEXT','TEXTAREA','NUMBER','DATE','BOOL','LOV','MULTI_LOV','CODE_SQL')),
  storage            TEXT NOT NULL DEFAULT 'EXT' CHECK (storage IN ('CORE','EXT')),
  column_name        TEXT,                   -- bắt buộc khi CORE
  required           INTEGER NOT NULL DEFAULT 0,
  default_value      TEXT,
  lov_code           TEXT,                   -- tham chiếu Thư viện LOV
  lov_binds          TEXT,                   -- JSON {"P_TINH":"PROVINCE_CODE"}
  format_json        TEXT,                   -- JSON, xem 4.3
  validation_json    TEXT,                   -- JSON, xem 4.3
  visible_when       TEXT,                   -- JSON rule, xem mục 5
  readonly_when      TEXT,                   -- JSON rule hoặc NULL
  readonly           INTEGER NOT NULL DEFAULT 0,
  immutable_on_edit  INTEGER NOT NULL DEFAULT 0,
  searchable         INTEGER NOT NULL DEFAULT 0,
  show_in_list       INTEGER NOT NULL DEFAULT 0,
  role_rules         TEXT,                   -- JSON {"VIEWER":"READONLY","OPS":"HIDDEN"}
  status             TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','INACTIVE')),
  created_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_by TEXT, updated_at TEXT,
  PRIMARY KEY (entity_code, field_code)
);

CREATE TABLE IF NOT EXISTS meta_form_layout (
  entity_code   TEXT NOT NULL REFERENCES meta_entity(entity_code),
  version       INTEGER NOT NULL,             -- 0 = DRAFT
  status        TEXT NOT NULL CHECK (status IN ('DRAFT','PUBLISHED','ARCHIVED')),
  layout_json   TEXT NOT NULL,
  fields_json   TEXT,                         -- snapshot meta_field khi publish (NULL với DRAFT)
  note          TEXT,
  published_by  TEXT, published_at TEXT,
  updated_by    TEXT, updated_at TEXT,
  PRIMARY KEY (entity_code, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_layout_one_published
  ON meta_form_layout(entity_code) WHERE status = 'PUBLISHED';

CREATE TABLE IF NOT EXISTS meta_audit (
  audit_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  entity_code  TEXT NOT NULL,
  record_id    TEXT NOT NULL,
  action       TEXT NOT NULL CHECK (action IN ('INSERT','UPDATE')),
  field_code   TEXT NOT NULL,
  old_value    TEXT,
  new_value    TEXT,
  layout_version INTEGER,
  changed_by   TEXT NOT NULL,
  changed_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_meta_audit_rec ON meta_audit(entity_code, record_id);
```

Bảng nghiệp vụ được đăng ký phải có cột: `ALTER TABLE <table> ADD COLUMN ext_attrs TEXT DEFAULT '{}'` (thực hiện trong migration, chỉ khi cột chưa tồn tại — kiểm tra bằng `PRAGMA table_info`).

### 4.2. Quy tắc versioning
- **Runtime** (màn hình nghiệp vụ) chỉ đọc bản `PUBLISHED` (`fields_json` + `layout_json` của version đó) — **không** đọc `meta_field` nháp.
- **Designer** làm việc trên `meta_field` + `meta_form_layout(version=0, DRAFT)`.
- **Publish** (một transaction): validate cấu hình (mục 9.6) → bản `PUBLISHED` cũ → `ARCHIVED` → insert version mới `max(version)+1` với snapshot fields + layout → xoá cache.
- **Khôi phục**: nạp snapshot version chọn vào bản nháp (không tự publish).
- **Huỷ nháp**: nạp lại bản PUBLISHED hiện tại vào bản nháp.

### 4.3. JSON contract

**layout_json**
```json
{
  "tabs": [
    {
      "code": "CONFIG", "label": "Cấu hình LOV",
      "sections": [
        {
          "code": "MAIN", "label": "Thông tin chung",
          "rows": [
            [{"f": "LOV_CODE", "span": 5}, {"f": "LOV_NAME", "span": 5}, {"f": "IS_ACTIVE", "span": 2}],
            [{"f": "DESCRIPTION", "span": 12}]
          ]
        }
      ]
    }
  ]
}
```
Ràng buộc: `span` 1–12; tổng `span` mỗi dòng ≤ 12; mỗi field xuất hiện **tối đa 1 lần**; không có dòng rỗng; mã tab/section duy nhất trong phạm vi cha.

**format_json**
| data_type | Khoá | Mặc định |
|---|---|---|
| NUMBER | `decimals` (0–6), `thousand_sep` (bool) | 0, true |
| DATE | `date` ∈ `DD/MM/YYYY`, `YYYY-MM-DD`, `DD-MON-YYYY`, `MM/YYYY` | `DD/MM/YYYY` |

> Định dạng chỉ áp dụng khi **hiển thị**. Giá trị lưu: NUMBER = số; DATE = chuỗi ISO `YYYY-MM-DD`.

**validation_json**: `max_len`, `regex`, `min`, `max` (chỉ khoá phù hợp kiểu, khoá rỗng bị bỏ).

**Giá trị lưu trong `ext_attrs`** (theo `field_code`):
| data_type | Kiểu JSON |
|---|---|
| TEXT, TEXTAREA, CODE_SQL, LOV | string \| null |
| NUMBER | number \| null |
| DATE | `"YYYY-MM-DD"` \| null |
| BOOL | true/false |
| MULTI_LOV | array string |

---

## 5. RULES ENGINE (JSON DSL)

### 5.1. Cú pháp
```json
{"field": "SOURCE_TYPE", "op": "eq", "value": "SQL"}
{"and": [ <rule>, <rule> ]}
{"or":  [ <rule>, <rule> ]}
```
`op` ∈ `eq | neq | in | empty | not_empty`.
- `in`: `value` là mảng hoặc chuỗi phân tách dấu phẩy.
- `empty`: null, `""`, `[]`, `false`.
- So sánh dạng chuỗi sau khi chuẩn hoá (MULTI_LOV → nối dấu phẩy).

### 5.2. Ngữ nghĩa
- Field điều khiển bị ẩn → field phụ thuộc cũng ẩn (đánh giá đệ quy, giới hạn độ sâu 10, phát hiện vòng lặp khi publish).
- Field **ẩn**: không validate, **không ghi** khi lưu (giữ nguyên giá trị cũ trong DB/ext_attrs).
- Field **readonly** hoặc `immutable_on_edit` ở chế độ sửa: hiển thị disabled, **server bỏ qua** giá trị gửi lên.
- Rule phải được đánh giá **giống nhau** ở Python (`rules.py`, nguồn chuẩn khi lưu) và JS (`dynamic_form_rules.js`, chỉ để UX). Viết bộ test dùng chung dữ liệu (`tests/dynamic_form/rules_cases.json`) để kiểm tra cả hai.

---

## 6. DYNAMIC FORM RENDERER

### 6.1. ID component chuẩn (`ids.py`)
```python
{"type": "df-input", "form": <form_key>, "field": <FIELD_CODE>}
{"type": "df-wrap",  "form": <form_key>, "field": <FIELD_CODE>}   # khung để ẩn/hiện
{"type": "df-error", "form": <form_key>, "field": <FIELD_CODE>}
```
`form_key` = `"<ENTITY_CODE>"` (cho phép nhiều form khác entity trên cùng trang).

### 6.2. Ánh xạ kiểu → component DMC
| data_type | Component | Ghi chú |
|---|---|---|
| TEXT | `TextInput` | `maxLength` theo validation |
| TEXTAREA | `Textarea` | autosize, minRows 2 |
| CODE_SQL | `Textarea` | font monospace, minRows 4 |
| NUMBER | `NumberInput` | `decimalScale`, `thousandSeparator`, min/max |
| DATE | `DatePickerInput` (hoặc component ngày tương ứng của phiên bản DMC đang dùng) | `valueFormat` theo format |
| BOOL | `Switch` | |
| LOV | `Select` | `searchable`, `clearable`, data từ LovService |
| MULTI_LOV | `MultiSelect` | |

Mỗi field: label (+ dấu `*` nếu bắt buộc), description = help_text, vùng lỗi bên dưới.
Bố cục: Tab → `Tabs`; Section → `Paper`/`Fieldset` có tiêu đề; Dòng → `Grid`; ô → `GridCol(span=…)`. Trên màn hình hẹp: mỗi ô full width.

### 6.3. API
```python
build_form(entity_code: str, mode: Literal["new","edit"], record: dict | None, user) -> Component
load_values(entity_code, record_id) -> dict[str, Any]       # gộp CORE + ext_attrs
```

### 6.4. Callback dùng chung (`callbacks.py`) — đăng ký **một lần** cho mọi form
1. **Rules (clientside)**: `Input(df-input ALL value)` → `Output(df-wrap ALL style)`, `Output(df-input ALL disabled)`. Đọc rule từ `dcc.Store` metadata của form.
2. **Cascading LOV**: field có `lov_binds` → khi field cha đổi, gọi LovService với bind tương ứng, cập nhật `data` của field con, xoá giá trị con nếu không còn hợp lệ.
3. **Save**: nút Lưu của trang gọi `GenericSaveService.save(...)`; trả lỗi về `df-error ALL children` + thông báo.

Trang nghiệp vụ chỉ cần: danh sách master (trái) + `build_form` (phải) + nút Lưu. Không viết callback riêng cho từng field.

---

## 7. GENERIC SAVE SERVICE

```python
save(entity_code: str, mode: Literal["new","edit"], record_id: str | None,
     values: dict[str, Any], user: User) -> SaveResult  # {ok, record_id, errors: {FIELD: msg}}
```
Quy trình (một transaction):
1. Nạp metadata **PUBLISHED** từ server (không tin metadata/client gửi lên). Bỏ qua key không có trong metadata.
2. Kiểm tra quyền menu/entity của user (cơ chế phân quyền hiện có) + `role_rules`.
3. Với chế độ edit: đọc bản ghi hiện tại (CORE + ext_attrs).
4. Tính tập field **hiển thị** bằng `rules.py` trên giá trị sau merge.
5. Bỏ field: INACTIVE, không đặt trên layout, ẩn, readonly, immutable (khi edit).
6. **Coerce** theo kiểu (NUMBER chấp nhận `1.234,5` và `1234.5` → số; DATE → ISO; BOOL; MULTI_LOV → list).
7. **Validate**: required, max_len, regex (dùng `re.search`; người cấu hình tự dùng `^…$` nếu cần khớp toàn chuỗi; giới hạn theo mục 9.5), min/max, giá trị LOV phải thuộc danh sách (LOV SQL: kiểm tra qua LovService có cache).
8. Nếu lỗi → trả `errors`, **không** ghi gì.
9. Tách: CORE → `{column_name: value}`; EXT → dict.
10. SQL **tham số hoá**; tên bảng/cột chỉ lấy từ metadata và phải khớp `PRAGMA table_info` (whitelist), quote bằng `"…"`.
    - INSERT: `INSERT INTO "t" ("c1",…,"ext_attrs",created_by,created_at) VALUES (?,…,?,?,CURRENT_TIMESTAMP)`
    - UPDATE: `ext_attrs = json_patch(COALESCE(ext_attrs,'{}'), ?)` (giữ key cũ không gửi lên). Lưu ý `json_patch` xoá key nếu giá trị `null` → để **giữ key với null**, dùng `json_set` theo từng key thay vì `json_patch` khi có giá trị null.
11. Ghi `meta_audit` cho từng field thay đổi (old ≠ new), kèm `layout_version`.
12. Trả `record_id`.

Ràng buộc unique (vd `LOV_CODE`) vẫn do DB/CORE xử lý; bắt `IntegrityError` → map thành lỗi field thân thiện.

---

## 8. MÀN HÌNH FORM DESIGNER (theo prototype)

Route đề xuất: `/admin/form-designer`. Quyền: chỉ Admin (hoặc quyền menu riêng `FORM_DESIGNER`).

### 8.1. Bố cục
- **Header**: tiêu đề "Form Designer" + mô tả ngắn; badge "Bản nháp chưa publish" (khi có thay đổi); badge "Đang dùng vN"; nút **Phiên bản**, **Metadata JSON**, **Xem trước**, **Publish** (primary).
- **Cột trái (≈290px)**: Select entity + nút **＋ Field**; ô tìm kiếm; nhóm **Chưa đặt lên form (n)** (cũng là vùng thả để gỡ field) và **Đã đặt (n)**. Mỗi item: nhãn, mã, tag kiểu, tag CORE/EXT, `*` nếu bắt buộc, `OFF` nếu INACTIVE.
- **Cột giữa**: Tabs (+ nút **＋ Tab**), canvas các Section, mỗi Section có các dòng lưới 12 cột; cuối canvas nút **＋ Section**.
- **Cột phải (≈340px)**: panel thuộc tính theo đối tượng đang chọn (entity / tab / section / field).
- **Thanh kiểm tra (dưới)**: số lỗi/cảnh báo, mỗi mục bấm được để nhảy tới field.

### 8.2. Card field trên canvas
Hiển thị: nhãn, `*`, icon 👁 (có điều kiện hiển thị, tooltip mô tả rule), 🔒 (readonly), help text, mô phỏng control theo kiểu (giá trị mặc định đã format), `FIELD_CODE · CORE/EXT`, nút −/＋ độ rộng và `span/12`. Dòng tổng > 12 → viền đỏ + nhãn "Tổng độ rộng > 12".

### 8.3. Hành vi từng nút / thao tác
| Thao tác | Kết quả |
|---|---|
| Đổi entity | Nạp bản nháp entity đó, reset lựa chọn, tab về 0. Nếu đang có thay đổi chưa lưu nháp → hỏi xác nhận. |
| **＋ Field** | Tạo field `FIELD_n` (TEXT, EXT, ACTIVE), chọn field đó, toast "kéo vào canvas để hiển thị". |
| Bấm item / card | Chọn field, mở panel thuộc tính, chuyển tới tab chứa field. Enter/Space tương đương. |
| Kéo field → **khe giữa dòng** | Tạo dòng mới chứa field tại vị trí đó (span mặc định: TEXTAREA/CODE_SQL = 12, BOOL = 3, còn lại = 6). |
| Kéo field → **lên một card** | Chèn vào cùng dòng, **trước** card đó. |
| Kéo field → ô **＋ cuối dòng** | Thêm vào cuối dòng (ô chỉ hiện khi dòng còn chỗ). |
| Kéo field → vùng **Chưa đặt** | Gỡ khỏi layout (metadata field giữ nguyên). |
| −/＋ trên card | span ±1 trong [1,12]. |
| Panel: ← Trái / Phải → | Đổi chỗ với field kề trong dòng. |
| Panel: ↑ Nối dòng trên | Chuyển field lên cuối dòng phía trên. |
| Panel: ↵ Dòng riêng | Tách field ra dòng mới ngay dưới. |
| Panel: Gỡ khỏi form | Như thả về vùng Chưa đặt. |
| Panel: ＋ Đặt vào section đầu | (field chưa đặt) thêm dòng mới cuối section đầu của tab hiện tại. |
| Sau mọi thao tác layout | Xoá dòng rỗng, đánh dấu nháp, chạy lại kiểm tra. |
| **＋ Tab** | Thêm tab "Tab mới n" kèm 1 section rỗng, chọn tab đó. |
| Chọn tab → Xoá tab | Disabled khi chỉ còn 1 tab; field trong tab chuyển về "Chưa đặt". Cần xác nhận. |
| **＋ Section** | Thêm section rỗng cuối tab hiện tại. |
| Section: ↑/↓, Xoá | Đổi thứ tự; xoá (field về "Chưa đặt", cần xác nhận). |
| Xoá field | Field **chưa từng publish** → xoá hẳn, gỡ khỏi layout, xoá rule tham chiếu tới nó. Field **đã publish** → chuyển `INACTIVE` (dữ liệu cũ giữ nguyên). |
| **Xem trước** | Mở modal (mục 8.5). |
| **Metadata JSON** | Modal hiển thị JSON `meta_entity + meta_field + layout` của bản nháp, nút **Sao chép**. |
| **Phiên bản** | Modal bảng: Nháp (nếu có) + các version (trạng thái, thời gian, người publish, số field), nút **Khôi phục vào bản nháp** (cần xác nhận). |
| **Publish** | Có lỗi → chặn, toast số lỗi. Không có thay đổi → toast "Không có thay đổi". Hợp lệ → hộp xác nhận (ghi chú tuỳ chọn) → publish (mục 4.2) → toast "Đã publish vN", cập nhật badge. |

**Lưu nháp**: mọi thay đổi trong designer được lưu vào bản nháp (DB) **tự động có debounce ~800ms** hoặc qua nút "Lưu nháp" — agent chọn 1 cách, ghi rõ trong task DF-07; không được mất thay đổi khi reload trang.

### 8.4. Panel thuộc tính field
| Nhóm | Thuộc tính | Quy tắc |
|---|---|---|
| Chung | Mã field | `^[A-Z][A-Z0-9_]{1,49}$`, duy nhất trong entity, tự in hoa. **Khoá khi đã publish.** Đổi mã field nháp → cập nhật layout và rule tham chiếu. |
| | Nhãn *, Help text | |
| | Kiểu dữ liệu | Đổi kiểu → reset default; bỏ LOV nếu không phải LOV. Field đã publish đổi kiểu → cảnh báo, chặn nếu dữ liệu hiện có không chuyển được (kiểm tra khi publish). |
| | Trạng thái | ACTIVE / INACTIVE |
| | Lưu trữ | Segmented CORE / EXT. CORE → bắt buộc tên cột `^[a-z][a-z0-9_]*$`, không trùng, **phải tồn tại** trong bảng (kiểm tra `PRAGMA table_info`). Field đã publish **không** đổi storage (cần quy trình migrate dữ liệu — backlog). |
| Bố cục | Độ rộng 1–12, vị trí (Tab › Section › dòng), các nút di chuyển | |
| Dữ liệu & LOV | LOV dùng chung (Select từ Thư viện LOV, chỉ LOV đang hoạt động), giá trị mặc định (control phù hợp kiểu) | |
| Định dạng | NUMBER: số lẻ, phân cách nghìn + ví dụ trực tiếp; DATE: định dạng ngày | |
| Kiểm tra | Bắt buộc; TEXT/TEXTAREA/CODE_SQL: độ dài tối đa, regex; NUMBER: min/max | min ≤ max; regex biên dịch được |
| Điều kiện | Hiện khi field (chỉ field ACTIVE khác chính nó) + toán tử + giá trị (disabled với empty/not_empty); Luôn chỉ đọc; Khoá khi sửa | UI phiên bản 1 hỗ trợ 1 điều kiện; DSL hỗ trợ and/or (sửa qua JSON — backlog UI) |
| Danh sách | Dùng cho ô tìm kiếm; Hiển thị trên card danh sách | |

Input text: cập nhật khi gõ nhưng **không render lại panel** (giữ focus). Select/checkbox: cập nhật khi change.

### 8.5. Modal Xem trước
- Dựng bằng **chính renderer thật** (`build_form`) trên metadata **nháp**.
- Chế độ: **Tạo mới** (giá trị mặc định) / **Sửa bản ghi mẫu** (chọn 1 bản ghi thật của entity, chỉ đọc dữ liệu).
- Ẩn/hiện theo rule tức thì.
- **Kiểm tra & Lưu thử**: chạy `GenericSaveService` ở chế độ **dry-run** (rollback transaction, không ghi audit) → hiển thị lỗi theo field hoặc payload `{core, ext_attrs, skipped}` + câu SQL + params.
- **Đặt lại**: nạp lại giá trị ban đầu.

### 8.6. Kiểm tra cấu hình (chạy liên tục + bắt buộc khi publish)
**Lỗi (chặn publish)**
- Dòng có tổng span > 12; field xuất hiện > 1 lần trong layout; layout tham chiếu field không tồn tại.
- CORE thiếu/sai/trùng tên cột hoặc cột không tồn tại trong bảng.
- LOV/MULTI_LOV chưa chọn LOV hoặc LOV không tồn tại/không hoạt động.
- Rule tham chiếu field không tồn tại/INACTIVE/chính nó; vòng lặp phụ thuộc rule.
- Regex không hợp lệ; min > max; default không hợp lệ với kiểu/ràng buộc.
- Field ACTIVE + bắt buộc nhưng không đặt trên form.
- Mã field trùng hoặc sai định dạng.

**Cảnh báo (cho phép publish)**
- Field ACTIVE chưa đặt lên form; tab không có field; section rỗng.

---

## 9. BẢO MẬT & AN TOÀN

1. Không `eval`/`exec`; rule chỉ qua DSL.
2. SQL: chỉ tham số hoá giá trị; định danh (bảng/cột) phải nằm trong whitelist `PRAGMA table_info` + metadata.
3. Server không tin bất kỳ metadata, quyền, trạng thái readonly/hidden nào từ client.
4. Escape mọi text người dùng cấu hình khi render (label, help) — dùng component Dash, không `dangerously_allow_html`.
5. Regex người dùng: giới hạn độ dài pattern (≤ 200) và độ dài input kiểm tra (theo max_len hoặc ≤ 10.000 ký tự) để tránh ReDoS.
6. Designer và Publish yêu cầu quyền Admin; ghi `published_by`.
7. Field CODE_SQL chỉ là dữ liệu văn bản; **không** tự thực thi SQL người dùng nhập ở save service.

---

## 10. HIỆU NĂNG
- Cache metadata PUBLISHED theo `(entity_code, version)` trong bộ nhớ; xoá cache khi publish.
- LOV: dùng cache có sẵn của Thư viện LOV (theo cấu hình giây cache).
- Render form ≤ 50 field: < 300ms phía server (đo trong test).
- Index cho field EXT cần lọc (không làm tự động ở phiên bản này): hướng dẫn tạo `CREATE INDEX ... ON t(json_extract(ext_attrs,'$.FIELD'))` — ghi trong tài liệu, backlog cho tính năng tự tạo.

---

## 11. PILOT: CHUYỂN MÀN HÌNH THƯ VIỆN LOV

1. Seed metadata cho entity `LOV` khớp **100%** màn hình hiện tại (field, nhãn, help, thứ tự, độ rộng, ràng buộc, điều kiện SQL/STATIC).
2. Thêm `ext_attrs` vào bảng LOV.
3. Màn hình Thư viện LOV dùng `build_form` + `GenericSaveService`; giữ nguyên: danh sách bên trái, tab "Nơi đang sử dụng", nút "Kiểm tra SQL & Xem trước", toggle hoạt động, nút Làm mới/Tạo LOV/Lưu cập nhật.
4. Phần chức năng đặc thù (kiểm tra SQL LOV) giữ code riêng, gắn bằng **slot** (`extra_actions`) dưới field `SQL_TEXT` — không đưa logic đặc thù vào renderer chung.
5. Feature flag `DYNAMIC_FORM_LOV=on|off` để quay về màn hình cũ khi cần trong giai đoạn chuyển đổi.
6. Kiểm chứng: thêm field EXT `OWNER_TEAM` (LOV) qua Designer → publish → xuất hiện trên màn hình LOV, lưu/đọc lại đúng — **không sửa code**.

---

## 12. KIỂM THỬ

### 12.1. Unit (pytest)
- `rules.py`: mọi toán tử, and/or, đệ quy ẩn, vòng lặp; dùng chung `rules_cases.json` với JS (test JS chạy bằng script Python gọi lại logic tương đương hoặc kiểm thủ công có ghi bằng chứng — không thêm Node.js).
- `coercion.py`: số kiểu VN/US, rỗng, âm, rất lớn, ngày sai, BOOL, MULTI_LOV.
- `validation.py`: từng ràng buộc, regex sai, field ẩn/readonly bị bỏ qua.
- `state.py` (designer): move gap/card/rowend/unplace, span, xoá dòng rỗng, rename field cập nhật layout + rule.
- Kiểm tra cấu hình (mục 8.6): mỗi lỗi/cảnh báo có ít nhất 1 test.

### 12.2. Integration (SQLite thật, DB tạm)
- Migration chạy 2 lần không lỗi (idempotent).
- Publish → version tăng, đúng 1 PUBLISHED, cache được xoá.
- Save new/edit: CORE vào cột, EXT vào `ext_attrs`, key EXT cũ không gửi lên được giữ, audit ghi đúng field thay đổi.
- Field ẩn giữ nguyên giá trị cũ; immutable không đổi khi edit dù client gửi giá trị khác.
- Injection: tên cột giả mạo / giá trị chứa `'; DROP TABLE` → không thực thi, bị từ chối hoặc lưu như chuỗi.
- Dry-run preview không ghi dữ liệu và audit.

### 12.3. Kiểm thử thủ công (checklist UI — ghi kết quả vào file task)
- [ ] Tạo field mới, kéo vào canvas ở cả 3 kiểu vị trí thả, gỡ ra.
- [ ] Span −/＋, dòng > 12 hiện viền đỏ, Publish bị chặn.
- [ ] Đổi Loại nguồn SQL/STATIC trong Xem trước → ô SQL/Static ẩn hiện đúng.
- [ ] Lưu thử với lỗi bắt buộc/regex/min-max → lỗi hiện đúng field.
- [ ] Publish → màn hình LOV thật cập nhật; Khôi phục version cũ → Publish → quay lại như cũ.
- [ ] Reload trang designer không mất bản nháp.
- [ ] Màn hình hẹp (≈1024px, ≈768px) không vỡ layout.
- [ ] Chạy trên Windows và Linux (`uv run ...`).

---

## 13. DANH SÁCH TASK

> Lưu mỗi task thành file `docs/tasks/dynamic-form/DF-xx_<slug>.md` theo mẫu 13.1. Tạo `docs/tasks/dynamic-form/README.md` liệt kê task, phụ thuộc, trạng thái.

### 13.1. Mẫu file task
```markdown
# DF-xx — <Tên task>
- Trạng thái: todo
- Phụ thuộc: DF-..
- Phạm vi được sửa: <danh sách file/thư mục>
- Không được sửa: <danh sách>
## Mục tiêu
## Các bước
## Tiêu chí nghiệm thu
- [ ] ...
## Bằng chứng (điền khi làm)
- Lệnh đã chạy + kết quả:
## Ghi chú / vấn đề phát sinh
```

### 13.2. Task
| ID | Tên | Phụ thuộc | Tiêu chí nghiệm thu chính |
|---|---|---|---|
| **DF-01** | Khảo sát mã nguồn & chốt cấu trúc | — | Báo cáo: cấu trúc thư mục thực tế, cách phân quyền menu, LovService hiện có, phiên bản Dash/DMC/SQLite, file màn hình LOV; cập nhật mục 3.1 nếu khác. Không sửa code. |
| **DF-02** | Migration metadata + `ext_attrs` | DF-01 | DDL mục 4.1; idempotent; thêm `ext_attrs` cho bảng LOV; chạy 2 lần không lỗi. |
| **DF-03** | Models + MetaRepository + versioning | DF-02 | CRUD nháp, publish (transaction), rollback vào nháp, huỷ nháp, cache; integration test 12.2 phần publish. |
| **DF-04** | Rules engine (Python) + `rules_cases.json` | DF-03 | Đủ toán tử/and/or/đệ quy/phát hiện vòng lặp; unit test pass. |
| **DF-05** | Coercion + Validation + Config validator (8.6) | DF-03, DF-04 | Unit test 12.1 tương ứng pass. |
| **DF-06** | GenericSaveService (+ dry-run, audit) | DF-05 | Integration test 12.2 phần save/injection/dry-run pass. |
| **DF-07** | Renderer + callback dùng chung + rules clientside | DF-04 | Form dựng đúng từ metadata mẫu; ẩn/hiện tức thì; cascading LOV; Python và JS cho cùng kết quả với `rules_cases.json`. |
| **DF-08** | Designer — state thuần Python (`state.py`) | DF-03 | Unit test thao tác layout pass. |
| **DF-09** | Designer — UI 3 cột + panel thuộc tính + nút di chuyển (Giai đoạn 1, chưa kéo thả) | DF-07, DF-08 | Mọi thao tác mục 8.3 (trừ kéo thả) chạy; lưu nháp không mất khi reload. |
| **DF-10** | Designer — Xem trước, Metadata JSON, Phiên bản, Publish | DF-06, DF-09 | Theo mục 8.3/8.5; publish bị chặn khi có lỗi. |
| **DF-11** | Designer — Kéo thả HTML5 (Giai đoạn 2) | DF-09 | 4 kiểu thả hoạt động; không dùng CDN/thư viện mới; nút di chuyển vẫn hoạt động. |
| **DF-12** | Pilot Thư viện LOV + feature flag | DF-06, DF-07 | Mục 11 đạt; màn hình hoạt động tương đương bản cũ; flag off quay về bản cũ. |
| **DF-13** | Kiểm thử tổng & tài liệu | DF-10..12 | Checklist 12.3 có bằng chứng; `docs/dynamic-form/README.md` hướng dẫn đăng ký entity mới (Windows + Linux). |

### 13.3. Backlog (không làm trong đợt này)
UI and/or nhiều điều kiện; `readonly_when` UI; đổi storage EXT↔CORE có migrate; tự tạo index JSON; import/export metadata giữa môi trường; grid động; nhúng "Thông tin bổ sung" vào wizard template; field công thức; đa ngôn ngữ nhãn.

---

## 14. DEFINITION OF DONE (toàn chức năng)
- Thêm 1 field mới (bất kỳ kiểu nào) vào màn hình LOV **chỉ qua Designer**, không sửa code, sau Publish lưu/đọc đúng.
- Toàn bộ unit + integration test pass (`uv run pytest tests/dynamic_form`).
- Checklist thủ công 12.3 hoàn tất có bằng chứng.
- Không có thay đổi ngoài phạm vi các task đã duyệt.
- Bài học (nếu có lỗi phát sinh) đã ghi vào `docs/lessons/`.

---

## 15. LỆNH KHỞI ĐỘNG CHO AGENT (copy nguyên văn)

```
Đọc docs/specs/PROMPT_SPEC_Dynamic_Form_Designer.md, CLAUDE.md và docs/lessons/.
Chế độ: GENERATE-TASK-ONLY.
Thực hiện DF-01 (chỉ khảo sát, không sửa code), sau đó tạo các file task DF-01..DF-13
trong docs/tasks/dynamic-form/ theo mẫu mục 13.1 và README.md tổng hợp.
Ghi giả định/câu hỏi vào OPEN_QUESTIONS.md. Dừng lại và báo cáo, chờ tôi chỉ định task tiếp theo.
```
