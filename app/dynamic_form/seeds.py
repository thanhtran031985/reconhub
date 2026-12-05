"""Seed chuẩn data-driven cho toàn bộ 9 entity nhóm CẤU HÌNH dùng Dynamic Form (Task 116–117).

Đặt tại app/dynamic_form/seeds.py để dùng chung giữa /form-designer và các màn hình nghiệp vụ,
tránh import chéo giữa các module trong app/ui/pages/ (UI-001).
Tuyệt đối KHÔNG bao giờ đưa cột bí mật (như PASSWORD_ENC) vào danh sách trường CORE.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from app.dynamic_form import repository as repo
from app.dynamic_form.designer_state import default_span_for, place_field, placed_field_codes
from app.dynamic_form.models import DataType, EntityMeta, FieldMeta


@dataclass(frozen=True)
class _CoreFieldSpec:
    code: str
    label: str
    data_type: DataType = "TEXT"
    required: bool = False
    max_len: int | None = None
    min_val: int | float | None = None
    max_val: int | float | None = None
    default_value: str | None = None
    lov_code: str | None = None
    immutable_on_edit: bool = False
    searchable: bool = False
    show_in_list: bool = False
    help_text: str | None = None
    visible_when: dict[str, Any] | None = None


@dataclass(frozen=True)
class _EntitySeedSpec:
    entity_code: str
    entity_name: str
    table_name: str
    pk_column: str
    list_title_field: str
    list_subtitle_field: str
    menu_code: str
    fields: tuple[_CoreFieldSpec, ...]
    sections: tuple[tuple[str, str, tuple[tuple[tuple[str, int], ...], ...]], ...]


def _cf(
    code: str,
    label: str,
    data_type: DataType = "TEXT",
    *,
    required: bool = False,
    max_len: int | None = None,
    min_val: int | float | None = None,
    max_val: int | float | None = None,
    default_value: str | None = None,
    lov_code: str | None = None,
    immutable_on_edit: bool = False,
    searchable: bool = False,
    show_in_list: bool = False,
    help_text: str | None = None,
    visible_when: dict[str, Any] | None = None,
) -> _CoreFieldSpec:
    return _CoreFieldSpec(
        code=code,
        label=label,
        data_type=data_type,
        required=required,
        max_len=max_len,
        min_val=min_val,
        max_val=max_val,
        default_value=default_value,
        lov_code=lov_code,
        immutable_on_edit=immutable_on_edit,
        searchable=searchable,
        show_in_list=show_in_list,
        help_text=help_text,
        visible_when=visible_when,
    )


DFF_SEED_ORDER: tuple[str, ...] = (
    "LOV",
    "TEMPLATE",
    "BATCH_DEF",
    "DATA_SOURCE",
    "LOOKUP_TYPE",
    "LOOKUP_CODE",
    "REPORT_MODEL",
    "REPORT_STUDIO",
    "MAIL_TEMPLATE",
)

_ENTITY_SEED_SPECS: dict[str, _EntitySeedSpec] = {
    "LOV": _EntitySeedSpec(
        entity_code="LOV",
        entity_name="Thư viện LOV",
        table_name="RECON_RPT_SHARED_LOV",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="report_lov",
        fields=(
            _cf(
                "CODE",
                "Mã LOV",
                required=True,
                max_len=60,
                immutable_on_edit=True,
                searchable=True,
                show_in_list=True,
                help_text="Chữ cái, số, gạch dưới; giữ cố định sau khi tạo.",
            ),
            _cf(
                "NAME",
                "Tên hiển thị",
                required=True,
                max_len=200,
                searchable=True,
                show_in_list=True,
                help_text="Tên hiển thị khi chọn trong Report Studio / Quản trị báo cáo.",
            ),
            _cf(
                "IS_ACTIVE",
                "Trạng thái",
                "LOV",
                lov_code="__SYS_YES_NO__",
                default_value="Y",
                required=True,
                show_in_list=True,
            ),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=1000),
            _cf(
                "LOV_TYPE",
                "Loại nguồn dữ liệu LOV",
                "LOV",
                lov_code="__SYS_LOV_TYPES__",
                default_value="SQL",
                required=True,
                show_in_list=True,
            ),
            _cf(
                "STATIC_JSON",
                "Danh sách giá trị tĩnh (mỗi dòng: value|label)",
                "TEXTAREA",
                help_text="Phần trước dấu | lưu làm giá trị lọc, phần sau hiển thị cho người dùng.",
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "STATIC"},
            ),
            _cf(
                "DATA_SOURCE_ID",
                "Data Source nguồn",
                "LOV",
                lov_code="__SYS_DATA_SOURCES__",
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
            ),
            _cf(
                "CACHE_SECONDS",
                "Cache (giây, 0–3600)",
                "NUMBER",
                default_value="300",
                min_val=0,
                max_val=3600,
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
            ),
            _cf(
                "MAX_ROWS",
                "Tối đa dòng",
                "NUMBER",
                default_value="5000",
                min_val=1,
                max_val=5000,
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
            ),
            _cf(
                "SQL_TEXT",
                "Câu lệnh SQL LOV (SELECT-only, bắt buộc alias VALUE và LABEL)",
                "CODE_SQL",
                default_value="SELECT CODE AS VALUE, NAME AS LABEL FROM ...",
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
            ),
            _cf(
                "LOOKUP_TYPE",
                "Loại danh mục hệ thống (Lookup Type)",
                "LOV",
                lov_code="__SYS_LOOKUP_TYPES__",
                visible_when={"field": "LOV_TYPE", "op": "eq", "value": "LOOKUP"},
            ),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin cơ bản",
                (
                    (("CODE", 4), ("NAME", 5), ("IS_ACTIVE", 3)),
                    (("DESCRIPTION", 12),),
                ),
            ),
            (
                "SEC_SOURCE",
                "Nguồn dữ liệu LOV",
                (
                    (("LOV_TYPE", 12),),
                    (("STATIC_JSON", 12),),
                    (("DATA_SOURCE_ID", 6), ("CACHE_SECONDS", 3), ("MAX_ROWS", 3)),
                    (("SQL_TEXT", 12),),
                    (("LOOKUP_TYPE", 12),),
                ),
            ),
        ),
    ),
    "TEMPLATE": _EntitySeedSpec(
        entity_code="TEMPLATE",
        entity_name="Templates đối soát",
        table_name="RECON_TEMPLATE",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="template",
        fields=(
            _cf("CODE", "Mã template", required=True, max_len=60, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("NAME", "Tên template", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("STATUS", "Trạng thái", required=True, max_len=10, default_value="DRAFT", show_in_list=True),
            _cf("OWNER", "Chủ sở hữu", required=True, max_len=60, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=1000),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("CODE", 4), ("NAME", 8)),
                    (("STATUS", 6), ("OWNER", 6)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "BATCH_DEF": _EntitySeedSpec(
        entity_code="BATCH_DEF",
        entity_name="Bộ đối soát",
        table_name="RECON_BATCH_DEF",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="batch_def",
        fields=(
            _cf("CODE", "Mã bộ đối soát", required=True, max_len=60, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("NAME", "Tên bộ đối soát", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("STATUS", "Trạng thái", required=True, max_len=10, default_value="DRAFT", show_in_list=True),
            _cf("MAX_PARALLEL_PER_DS", "Số luồng song song tối đa / DS", "NUMBER", required=True, default_value="2", min_val=1, max_val=4),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=1000),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("CODE", 4), ("NAME", 8)),
                    (("STATUS", 6), ("MAX_PARALLEL_PER_DS", 6)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "DATA_SOURCE": _EntitySeedSpec(
        entity_code="DATA_SOURCE",
        entity_name="Data Sources",
        table_name="RECON_DATA_SOURCE",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="ENV",
        menu_code="data_source",
        fields=(
            _cf("NAME", "Tên nguồn dữ liệu", required=True, max_len=60, searchable=True, show_in_list=True),
            _cf("ENV", "Môi trường", required=True, max_len=10, default_value="DEV", show_in_list=True),
            _cf("DB_TYPE", "Loại CSDL", required=True, max_len=10, default_value="ORACLE", show_in_list=True),
            _cf("HOST", "Máy chủ (Host)", max_len=200),
            _cf("PORT", "Cổng (Port)", "NUMBER", default_value="1521", min_val=1, max_val=65535),
            _cf("SERVICE_NAME", "Service Name", max_len=100),
            _cf("DEFAULT_SCHEMA", "Schema mặc định", max_len=60),
            _cf("USERNAME", "Tài khoản kết nối", max_len=60),
            _cf("IS_ACTIVE", "Trạng thái", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True, show_in_list=True),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("NAME", 5), ("ENV", 3), ("DB_TYPE", 4)),
                    (("HOST", 5), ("PORT", 3), ("SERVICE_NAME", 4)),
                    (("DEFAULT_SCHEMA", 4), ("USERNAME", 4), ("IS_ACTIVE", 4)),
                ),
            ),
        ),
    ),
    "LOOKUP_TYPE": _EntitySeedSpec(
        entity_code="LOOKUP_TYPE",
        entity_name="Loại danh mục hệ thống",
        table_name="RECON_LOOKUP_TYPE",
        pk_column="LOOKUP_TYPE",
        list_title_field="TYPE_NAME",
        list_subtitle_field="LOOKUP_TYPE",
        menu_code="lookup",
        fields=(
            _cf("LOOKUP_TYPE", "Mã loại danh mục", required=True, max_len=50, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("TYPE_NAME", "Tên loại danh mục", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("IS_SYSTEM", "Danh mục hệ thống", "LOV", lov_code="__SYS_YES_NO__", default_value="N", required=True),
            _cf("IS_ACTIVE", "Trạng thái", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=500),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("LOOKUP_TYPE", 5), ("TYPE_NAME", 7)),
                    (("IS_SYSTEM", 6), ("IS_ACTIVE", 6)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "LOOKUP_CODE": _EntitySeedSpec(
        entity_code="LOOKUP_CODE",
        entity_name="Giá trị danh mục (Lookup Code)",
        table_name="RECON_LOOKUP_CODE",
        pk_column="LOOKUP_TYPE,LOOKUP_CODE",
        list_title_field="MEANING",
        list_subtitle_field="LOOKUP_CODE",
        menu_code="lookup",
        fields=(
            _cf("LOOKUP_TYPE", "Loại danh mục", "LOV", lov_code="__SYS_LOOKUP_TYPES__", required=True, immutable_on_edit=True, show_in_list=True),
            _cf("LOOKUP_CODE", "Mã giá trị", required=True, max_len=50, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("MEANING", "Ý nghĩa hiển thị", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("DISPLAY_ORDER", "Thứ tự hiển thị", "NUMBER", required=True, default_value="0"),
            _cf("COLOR_BADGE", "Màu nhãn", max_len=30),
            _cf("IS_SYSTEM", "Giá trị hệ thống", "LOV", lov_code="__SYS_YES_NO__", default_value="N", required=True),
            _cf("IS_ACTIVE", "Trạng thái", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=500),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("LOOKUP_TYPE", 4), ("LOOKUP_CODE", 4), ("MEANING", 4)),
                    (("DISPLAY_ORDER", 6), ("COLOR_BADGE", 6)),
                    (("IS_SYSTEM", 6), ("IS_ACTIVE", 6)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "REPORT_MODEL": _EntitySeedSpec(
        entity_code="REPORT_MODEL",
        entity_name="Mô hình báo cáo",
        table_name="RECON_RPT_MODEL",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="report_model",
        fields=(
            _cf("CODE", "Mã mô hình", required=True, max_len=60, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("NAME", "Tên mô hình", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("DATA_SOURCE_ID", "Data Source nguồn", "LOV", lov_code="__SYS_DATA_SOURCES__", required=True, show_in_list=True),
            _cf("IS_ARCHIVED", "Đã lưu trữ", "LOV", lov_code="__SYS_YES_NO__", default_value="N", required=True, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=500),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("CODE", 4), ("NAME", 8)),
                    (("DATA_SOURCE_ID", 8), ("IS_ARCHIVED", 4)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "REPORT_STUDIO": _EntitySeedSpec(
        entity_code="REPORT_STUDIO",
        entity_name="Báo cáo Studio",
        table_name="RECON_REPORT",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="report_studio",
        fields=(
            _cf("CODE", "Mã báo cáo", required=True, max_len=60, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("NAME", "Tên báo cáo", required=True, max_len=200, searchable=True, show_in_list=True),
            _cf("CATEGORY_CODE", "Nhóm báo cáo", max_len=60, show_in_list=True),
            _cf("OWNER", "Chủ sở hữu", required=True, max_len=60, show_in_list=True),
            _cf("IS_VISIBLE", "Hiển thị trên trung tâm", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True),
            _cf("IS_ACTIVE", "Trạng thái", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=500),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("CODE", 4), ("NAME", 8)),
                    (("CATEGORY_CODE", 6), ("OWNER", 6)),
                    (("IS_VISIBLE", 6), ("IS_ACTIVE", 6)),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
    "MAIL_TEMPLATE": _EntitySeedSpec(
        entity_code="MAIL_TEMPLATE",
        entity_name="Mẫu Email Studio",
        table_name="RECON_MAIL_TEMPLATE",
        pk_column="ID",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="mail_template_studio",
        fields=(
            _cf("CODE", "Mã mẫu email", required=True, max_len=64, immutable_on_edit=True, searchable=True, show_in_list=True),
            _cf("NAME", "Tên mẫu email", required=True, max_len=255, searchable=True, show_in_list=True),
            _cf("MENU_CODE", "Phân hệ nghiệp vụ", required=True, max_len=64, show_in_list=True),
            _cf("EVENT_CODE", "Mã sự kiện", required=True, max_len=64, show_in_list=True),
            _cf("IS_ACTIVE", "Trạng thái", "LOV", lov_code="__SYS_YES_NO__", default_value="Y", required=True, show_in_list=True),
            _cf("DESCRIPTION", "Mô tả", "TEXTAREA", max_len=500),
        ),
        sections=(
            (
                "SEC_GENERAL",
                "Thông tin chung",
                (
                    (("CODE", 4), ("NAME", 8)),
                    (("MENU_CODE", 6), ("EVENT_CODE", 6)),
                    (("IS_ACTIVE", 6),),
                    (("DESCRIPTION", 12),),
                ),
            ),
        ),
    ),
}

DFF_ENTITIES: frozenset[str] = frozenset(_ENTITY_SEED_SPECS.keys())
DFF_CORE_FIELD_CODES: dict[str, frozenset[str]] = {
    code: frozenset(f.code for f in spec.fields)
    for code, spec in _ENTITY_SEED_SPECS.items()
}


def build_dff_entity_seed(entity_code: str) -> tuple[EntityMeta, list[FieldMeta], dict[str, Any]]:
    """Dựng (EntityMeta, danh sách FieldMeta CORE, layout_json 12 cột) cho một entity DFF."""
    code = str(entity_code).strip().upper()
    spec = _ENTITY_SEED_SPECS.get(code)
    if spec is None:
        raise KeyError(f"Entity DFF '{entity_code}' chưa được khai báo trong seeds.")

    entity = EntityMeta(
        entity_code=spec.entity_code,
        entity_name=spec.entity_name,
        table_name=spec.table_name,
        pk_column=spec.pk_column,
        ext_column="EXT_ATTRS",
        list_title_field=spec.list_title_field,
        list_subtitle_field=spec.list_subtitle_field,
        menu_code=spec.menu_code,
    )

    fields: list[FieldMeta] = []
    for fs in spec.fields:
        val_json: dict[str, Any] = {}
        if fs.max_len is not None:
            val_json["max_len"] = fs.max_len
        if fs.min_val is not None:
            val_json["min"] = fs.min_val
        if fs.max_val is not None:
            val_json["max"] = fs.max_val
        fields.append(
            FieldMeta(
                entity_code=spec.entity_code,
                field_code=fs.code,
                label=fs.label,
                data_type=fs.data_type,
                storage="CORE",
                column_name=fs.code,
                help_text=fs.help_text,
                required=fs.required,
                default_value=fs.default_value,
                lov_code=fs.lov_code,
                validation_json=val_json,
                visible_when=copy.deepcopy(fs.visible_when),
                immutable_on_edit=fs.immutable_on_edit,
                searchable=fs.searchable,
                show_in_list=fs.show_in_list,
            )
        )

    sections_json: list[dict[str, Any]] = []
    for sec_code, sec_label, sec_rows in spec.sections:
        rows_json = [[{"f": f_code, "span": span} for f_code, span in row] for row in sec_rows]
        sections_json.append(
            {
                "code": sec_code,
                "label": sec_label,
                "show_title": True,
                "bordered": True,
                "rows": rows_json,
            }
        )

    layout: dict[str, Any] = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Thông tin chung",
                "visible": True,
                "sections": sections_json,
            }
        ]
    }
    return entity, fields, layout


def build_lov_entity_seed() -> tuple[EntityMeta, list[FieldMeta], dict[str, Any]]:
    """Tương thích ngược Task 116: trả về seed chuẩn cho entity LOV."""
    return build_dff_entity_seed("LOV")


LOV_CORE_FIELDS_MAP: dict[str, FieldMeta] = {f.field_code: f for f in build_lov_entity_seed()[1]}
LOV_CORE_FIELD_CODES: frozenset[str] = DFF_CORE_FIELD_CODES["LOV"]


def ensure_dff_entity_seed(entity_code: str, actor: str = "system") -> EntityMeta:
    """Đảm bảo entity DFF tồn tại và có đủ/đúng các trường CORE chuẩn (giữ nguyên mọi trường EXT)."""
    code = str(entity_code).strip().upper()
    seed_ent, seed_fields, seed_layout = build_dff_entity_seed(code)
    existing = repo.get_entity(code, use_cache=False)
    if existing is None:
        repo.upsert_entity(seed_ent, actor=actor)
        repo.save_draft(code, seed_fields, seed_layout, actor=actor)
        return seed_ent

    if (
        existing.table_name != seed_ent.table_name
        or existing.pk_column != seed_ent.pk_column
        or existing.ext_column != seed_ent.ext_column
        or existing.list_title_field != seed_ent.list_title_field
        or existing.list_subtitle_field != seed_ent.list_subtitle_field
        or existing.menu_code != seed_ent.menu_code
    ):
        repo.upsert_entity(seed_ent, actor=actor)
        existing = seed_ent

    cur_fields, cur_layout = repo.get_draft(code)
    seed_by_code = {f.field_code: f for f in seed_fields}
    changed = False

    reconciled_fields: list[FieldMeta] = []
    for f in cur_fields:
        # Chặn tuyệt đối cột nhạy cảm nếu từng bị khai báo thủ công
        if "PASSWORD" in f.field_code.upper() or (f.column_name and "PASSWORD" in f.column_name.upper()):
            changed = True
            continue
        seed_f = seed_by_code.get(f.field_code)
        if seed_f is not None:
            needs_reconcile = (
                f.storage != "CORE"
                or f.column_name != seed_f.column_name
                or (f.field_code == "DESCRIPTION" and f.data_type != seed_f.data_type)
            )
            if needs_reconcile:
                reconciled_fields.append(copy.deepcopy(seed_f))
                changed = True
                continue
        reconciled_fields.append(f)

    cur_by_code = {f.field_code: f for f in reconciled_fields}
    missing = [copy.deepcopy(f) for f in seed_fields if f.field_code not in cur_by_code]
    layout_json = copy.deepcopy(cur_layout.layout_json or {})
    for tab in layout_json.get("tabs") or []:
        for sec in tab.get("sections") or []:
            if str(sec.get("label") or "").startswith("Ngữ cảnh "):
                sec["label"] = "Thông tin chung"
                changed = True
    has_ext_fields = any(f.storage == "EXT" for f in reconciled_fields)
    if (
        not missing
        and not has_ext_fields
        and repo.get_published(code) is None
        and any(
            len(row) >= 4 and all(int(c.get("span") or 0) <= 3 for c in row)
            for tab in (layout_json.get("tabs") or [])
            for sec in (tab.get("sections") or [])
            for row in (sec.get("rows") or [])
        )
    ):
        layout_json = copy.deepcopy(seed_layout)
        changed = True
    if missing:
        reconciled_fields.extend(missing)
        placed = set(placed_field_codes(layout_json))
        tabs = layout_json.get("tabs") or []
        secs = (tabs[0].get("sections") or []) if tabs else []
        target_sec = max(0, len(secs) - 1)
        for mf in missing:
            if mf.field_code not in placed:
                layout_json = place_field(
                    layout_json,
                    mf.field_code,
                    tab_idx=0,
                    sec_idx=target_sec,
                    span=default_span_for(mf.data_type),
                )
                placed.add(mf.field_code)
        changed = True

    if changed:
        repo.save_draft(code, reconciled_fields, layout_json, actor=actor)
    return existing


def ensure_lov_entity_seed(actor: str = "system") -> EntityMeta:
    """Tương thích ngược Task 116: đảm bảo entity LOV tồn tại và đủ trường CORE."""
    return ensure_dff_entity_seed("LOV", actor=actor)


def ensure_all_dff_seeds(actor: str = "system") -> list[EntityMeta]:
    """Khởi tạo / đồng bộ toàn bộ 9 entity DFF của nhóm CẤU HÌNH."""
    return [ensure_dff_entity_seed(code, actor=actor) for code in DFF_SEED_ORDER]
