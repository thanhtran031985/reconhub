"""Seed chuẩn cho các entity dùng Dynamic Form (Task 116).

Đặt tại app/dynamic_form/seeds.py để dùng chung giữa /form-designer và các màn hình nghiệp vụ,
tránh import chéo giữa các module trong app/ui/pages/ (UI-001).
"""

from __future__ import annotations

import copy
from typing import Any

from app.dynamic_form import repository as repo
from app.dynamic_form.designer_state import default_span_for, place_field, placed_field_codes
from app.dynamic_form.models import EntityMeta, FieldMeta

DFF_ENTITIES: frozenset[str] = frozenset({"LOV"})


def build_lov_entity_seed() -> tuple[EntityMeta, list[FieldMeta], dict[str, Any]]:
    """Trả về EntityMeta, danh sách 11 FieldMeta CORE và layout 12 cột chuẩn cho entity LOV."""
    entity = EntityMeta(
        entity_code="LOV",
        entity_name="Thư viện LOV",
        table_name="RECON_RPT_SHARED_LOV",
        pk_column="ID",
        ext_column="EXT_ATTRS",
        list_title_field="NAME",
        list_subtitle_field="CODE",
        menu_code="report_lov",
    )
    fields = [
        FieldMeta(
            entity_code="LOV",
            field_code="CODE",
            label="Mã LOV",
            data_type="TEXT",
            storage="CORE",
            column_name="CODE",
            help_text="Chữ cái, số, gạch dưới; giữ cố định sau khi tạo.",
            required=True,
            validation_json={"max_len": 60},
            immutable_on_edit=True,
            searchable=True,
            show_in_list=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="NAME",
            label="Tên hiển thị",
            data_type="TEXT",
            storage="CORE",
            column_name="NAME",
            help_text="Tên hiển thị khi chọn trong Report Studio / Quản trị báo cáo.",
            required=True,
            validation_json={"max_len": 200},
            searchable=True,
            show_in_list=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="IS_ACTIVE",
            label="Trạng thái",
            data_type="LOV",
            storage="CORE",
            column_name="IS_ACTIVE",
            lov_code="__SYS_YES_NO__",
            default_value="Y",
            required=True,
            show_in_list=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="DESCRIPTION",
            label="Mô tả",
            data_type="TEXTAREA",
            storage="CORE",
            column_name="DESCRIPTION",
            validation_json={"max_len": 1000},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="LOV_TYPE",
            label="Loại nguồn dữ liệu LOV",
            data_type="LOV",
            storage="CORE",
            column_name="LOV_TYPE",
            lov_code="__SYS_LOV_TYPES__",
            default_value="SQL",
            required=True,
            show_in_list=True,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="STATIC_JSON",
            label="Danh sách giá trị tĩnh (mỗi dòng: value|label)",
            data_type="TEXTAREA",
            storage="CORE",
            column_name="STATIC_JSON",
            help_text="Phần trước dấu | lưu làm giá trị lọc, phần sau hiển thị cho người dùng.",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "STATIC"},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="DATA_SOURCE_ID",
            label="Data Source nguồn",
            data_type="LOV",
            storage="CORE",
            column_name="DATA_SOURCE_ID",
            lov_code="__SYS_DATA_SOURCES__",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="CACHE_SECONDS",
            label="Cache (giây, 0–3600)",
            data_type="NUMBER",
            storage="CORE",
            column_name="CACHE_SECONDS",
            default_value="300",
            validation_json={"min": 0, "max": 3600},
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="MAX_ROWS",
            label="Tối đa dòng",
            data_type="NUMBER",
            storage="CORE",
            column_name="MAX_ROWS",
            default_value="5000",
            validation_json={"min": 1, "max": 5000},
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="SQL_TEXT",
            label="Câu lệnh SQL LOV (SELECT-only, bắt buộc alias VALUE và LABEL)",
            data_type="CODE_SQL",
            storage="CORE",
            column_name="SQL_TEXT",
            default_value="SELECT CODE AS VALUE, NAME AS LABEL FROM ...",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="LOOKUP_TYPE",
            label="Loại danh mục hệ thống (Lookup Type)",
            data_type="LOV",
            storage="CORE",
            column_name="LOOKUP_TYPE",
            lov_code="__SYS_LOOKUP_TYPES__",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "LOOKUP"},
        ),
    ]
    layout = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Thông tin chung",
                "visible": True,
                "sections": [
                    {
                        "code": "SEC_GENERAL",
                        "label": "Thông tin cơ bản",
                        "show_title": True,
                        "bordered": True,
                        "rows": [
                            [{"f": "CODE", "span": 4}, {"f": "NAME", "span": 5}, {"f": "IS_ACTIVE", "span": 3}],
                            [{"f": "DESCRIPTION", "span": 12}],
                        ],
                    },
                    {
                        "code": "SEC_SOURCE",
                        "label": "Nguồn dữ liệu LOV",
                        "show_title": True,
                        "bordered": True,
                        "rows": [
                            [{"f": "LOV_TYPE", "span": 12}],
                            [{"f": "STATIC_JSON", "span": 12}],
                            [{"f": "DATA_SOURCE_ID", "span": 6}, {"f": "CACHE_SECONDS", "span": 3}, {"f": "MAX_ROWS", "span": 3}],
                            [{"f": "SQL_TEXT", "span": 12}],
                            [{"f": "LOOKUP_TYPE", "span": 12}],
                        ],
                    },
                ],
            }
        ]
    }
    return entity, fields, layout


LOV_CORE_FIELDS_MAP: dict[str, FieldMeta] = {f.field_code: f for f in build_lov_entity_seed()[1]}
LOV_CORE_FIELD_CODES: frozenset[str] = frozenset(LOV_CORE_FIELDS_MAP.keys())


def ensure_lov_entity_seed(actor: str = "system") -> EntityMeta:
    """Đảm bảo entity LOV tồn tại và có đủ/đúng các trường CORE chuẩn (giữ nguyên các trường EXT)."""
    seed_ent, seed_fields, seed_layout = build_lov_entity_seed()
    existing = repo.get_entity("LOV", use_cache=False)
    if existing is None:
        repo.upsert_entity(seed_ent, actor=actor)
        repo.save_draft("LOV", seed_fields, seed_layout, actor=actor)
        return seed_ent

    cur_fields, cur_layout = repo.get_draft("LOV")
    seed_by_code = {f.field_code: f for f in seed_fields}
    changed = False

    reconciled_fields: list[FieldMeta] = []
    for f in cur_fields:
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
        repo.save_draft("LOV", reconciled_fields, layout_json, actor=actor)
    return existing
