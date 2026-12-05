"""Tầng dịch vụ DFF (Descriptive Flexfield — Thông tin mở rộng) dùng chung cho mọi màn hình (Task 117).

Đảm bảo:
- DRY: Một nguồn sự thật cho đọc metadata EXT, làm giàu cột bảng show_in_list, kiểm tra/ép kiểu EXT và lưu chỉ EXT_ATTRS.
- Hiệu năng O(N): Phân giải tùy chọn LOV đúng 1 lần trên mỗi lov_code khi dựng danh sách (0 N+1 query); lấy Table từ metadata tĩnh (0 catalog query trên Oracle VPN).
- An toàn & RBAC: Kiểm quyền theo menu_code + vai trò ghi, giao dịch nguyên tử 1 transaction, loại bỏ tuyệt đối PASSWORD_ENC khỏi context và audit log.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select

import app.db.engine as db_engine
from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.dynamic_form import repository as repo
from app.dynamic_form.coercion import (
    BOOL_PAIRS,
    CoercionError,
    coerce_bool_with_format,
    coerce_value,
    parse_bool_checked,
)
from app.dynamic_form.lov_helper import resolve_lov_options_by_code
from app.dynamic_form.models import EntityMeta, FieldMeta, SaveResult
from app.dynamic_form.renderer import _resolve_core_columns, extract_ext_form_spec
from app.dynamic_form.rules import evaluate_readonly_map, evaluate_visibility_map
from app.dynamic_form.save_service import (
    build_pk_where,
    can_write_dff_entity,
    is_sensitive_column_name,
    parse_ext_json,
    resolve_entity_table,
)
from app.dynamic_form.validation import validate_field_value
from app.services.perm import effective_menus, is_admin, user_role_codes

__all__ = [
    "can_read_dff_entity",
    "can_write_dff_entity",
    "enrich_rows_with_ext_columns",
    "get_all_published_ext_columns",
    "get_dff_fingerprint_meta",
    "get_published_ext_fields",
    "get_published_list_columns",
    "has_published_ext_fields",
    "load_dff_record_for_modal",
    "parse_ext_json",
    "save_record_ext_only",
    "validate_and_coerce_ext_payload",
]

_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T\s].*)?$")


def get_published_ext_fields(entity_code: str) -> tuple[list[FieldMeta], dict[str, Any], int] | None:
    """Trả (placed_ext_fields, ext_layout_json, version) của bản PUBLISHED nếu có ít nhất 1 trường EXT hợp lệ."""
    code = str(entity_code).strip().upper()
    pub = repo.get_published(code)
    if pub is None:
        return None
    fields, layout = pub
    core_cols = _resolve_core_columns(code)
    placed_ext, ext_layout = extract_ext_form_spec(
        fields,
        layout.layout_json,
        core_columns=core_cols or None,
    )
    if not placed_ext:
        return None
    return placed_ext, ext_layout, int(layout.version)


def has_published_ext_fields(entity_code: str) -> bool:
    """Kiểm tra entity có bản PUBLISHED chứa ít nhất 1 trường EXT đang hoạt động gắn trên layout hay không."""
    return get_published_ext_fields(entity_code) is not None


def get_all_published_ext_columns(entity_code: str) -> list[dict[str, Any]]:
    """Trả toàn bộ các trường EXT đang hoạt động trên bản PUBLISHED kèm cờ default_visible (show_in_list)."""
    pub_ext = get_published_ext_fields(entity_code)
    if pub_ext is None:
        return []
    placed_ext, _, _ = pub_ext
    return [
        {
            "code": f.field_code,
            "field": f"ext__{f.field_code}",
            "label": f.label,
            "data_type": f.data_type,
            "default_visible": bool(f.show_in_list),
        }
        for f in placed_ext
    ]


def get_published_list_columns(entity_code: str) -> list[dict[str, Any]]:
    """Danh sách đặc tả cột xem nhanh mặc định trên bảng (default_visible=True)."""
    return [c for c in get_all_published_ext_columns(entity_code) if c["default_visible"]]


def get_dff_fingerprint_meta(entity_code: str) -> tuple[Any, ...]:
    """Trả tuple bất biến (layout_version, ((field, label, data_type, default_visible), ...)) phục vụ cached_layout & SWR."""
    try:
        pub_ext = get_published_ext_fields(entity_code)
        if pub_ext is None:
            return (0, ())
        _, _, ver = pub_ext
        cols = tuple(
            (str(c["field"]), str(c["label"]), str(c["data_type"]), bool(c["default_visible"]))
            for c in get_all_published_ext_columns(entity_code)
        )
        return (int(ver), cols)
    except Exception:
        return (0, ())


def _format_ext_list_value(
    field: FieldMeta,
    raw_val: Any,
    lov_label_map: dict[str, str] | None = None,
) -> str:
    if raw_val is None or raw_val == "" or raw_val == []:
        return ""
    dtype = field.data_type
    if dtype == "LOV":
        s_val = str(raw_val)
        return lov_label_map.get(s_val, s_val) if lov_label_map is not None else s_val
    if dtype == "MULTI_LOV":
        items = (
            [str(x).strip() for x in raw_val if x is not None and str(x).strip() != ""]
            if isinstance(raw_val, list)
            else [p.strip() for p in str(raw_val).split(",") if p.strip()]
        )
        if not items:
            return ""
        if lov_label_map is None:
            return ", ".join(items)
        return ", ".join(lov_label_map.get(it, it) for it in items)
    if dtype == "BOOL":
        checked = parse_bool_checked(raw_val, field.format_json)
        pair_key = str((field.format_json or {}).get("bool_pair") or "true_false")
        if pair_key == "true_false":
            return "true" if checked else "false"
        active_val, inactive_val = BOOL_PAIRS.get(pair_key, ("true", "false"))
        return str(active_val if checked else inactive_val)
    if dtype == "DATE":
        if isinstance(raw_val, datetime):
            return raw_val.strftime("%d/%m/%Y")
        if isinstance(raw_val, date):
            return raw_val.strftime("%d/%m/%Y")
        s_date = str(raw_val).strip()
        m = _ISO_DATE_PREFIX_RE.match(s_date)
        if m:
            return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
        return s_date
    return str(raw_val)


def enrich_rows_with_ext_columns(
    ctx: Ctx | None,
    entity_code: str,
    rows: list[dict[str, Any]],
    raw_ext_key: str = "ext_attrs",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Gắn cờ has_dff và định dạng TOÀN BỘ các cột ext__<FIELD_CODE> đã publish (O(N), không N+1 LOV).

    Trả (enriched_rows, all_ext_col_specs) để giao diện có thể bật/tắt hiển thị bất kỳ cột EXT nào
    ngay lúc chạy mà không cần Unpublish, trong khi Modal luôn hiển thị 100% trường EXT.
    """
    code = str(entity_code).strip().upper()
    pub_ext = get_published_ext_fields(code)
    has_dff = pub_ext is not None
    all_fields = list(pub_ext[0]) if pub_ext else []
    col_specs = [
        {
            "code": f.field_code,
            "field": f"ext__{f.field_code}",
            "label": f.label,
            "data_type": f.data_type,
            "default_visible": bool(f.show_in_list),
        }
        for f in all_fields
    ]

    lov_maps_by_code: dict[str, dict[str, str]] = {}
    for f in all_fields:
        if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code and f.lov_code not in lov_maps_by_code:
            opts = resolve_lov_options_by_code(ctx, f.lov_code)
            lov_maps_by_code[f.lov_code] = {str(o["value"]): str(o["label"]) for o in opts}

    enriched: list[dict[str, Any]] = []
    for r in rows or []:
        item = dict(r)
        ext_map = parse_ext_json(item.get(raw_ext_key))
        item[raw_ext_key] = ext_map
        item["has_dff"] = has_dff
        for f in all_fields:
            lbl_map = lov_maps_by_code.get(f.lov_code) if f.lov_code else None
            item[f"ext__{f.field_code}"] = _format_ext_list_value(f, ext_map.get(f.field_code), lbl_map)
        enriched.append(item)
    return enriched, col_specs


def validate_and_coerce_ext_payload(
    ctx: Ctx,
    entity_code: str,
    ext_inputs: dict[str, Any] | None,
    *,
    core_context: dict[str, Any] | None = None,
    existing_ext: dict[str, Any] | None = None,
    mode: Literal["new", "edit"] = "edit",
    _preloaded_lov_allowed: dict[str, set[str]] | None = None,
) -> tuple[bool, dict[str, Any], dict[str, str], int | None]:
    """Kiểm tra, ép kiểu và hợp nhất các trường EXT đang hoạt động. Trả (ok, merged_ext, errors, version)."""
    code = str(entity_code).strip().upper()
    pub = repo.get_published(code)
    base_ext = parse_ext_json(existing_ext)
    if pub is None:
        return True, base_ext, {}, None

    fields, layout = pub
    core_cols = _resolve_core_columns(code)
    ext_fields, _ = extract_ext_form_spec(
        fields,
        layout.layout_json,
        core_columns=core_cols or None,
    )
    ver = int(layout.version)
    if not ext_fields:
        return True, base_ext, {}, ver

    role_codes = {r.value if hasattr(r, "value") else str(r) for r in ctx.roles} | user_role_codes(ctx)
    ext_by_code = {f.field_code: f for f in ext_fields}
    locked_codes: set[str] = {
        f.field_code
        for f in ext_fields
        if f.readonly
        or (mode == "edit" and f.immutable_on_edit)
        or any(f.role_rules.get(rc) in ("HIDDEN", "READONLY") for rc in role_codes)
    }

    submitted = dict(ext_inputs or {})
    eval_values: dict[str, Any] = dict(core_context or {})
    eval_values.update(base_ext)
    if mode == "new":
        for f in ext_fields:
            if f.field_code in locked_codes and f.field_code not in eval_values and f.default_value not in (None, ""):
                try:
                    eval_values[f.field_code] = coerce_value(f.data_type, f.default_value, f.format_json)
                except CoercionError:
                    eval_values[f.field_code] = f.default_value

    for k, v in submitted.items():
        if k in ext_by_code and k not in locked_codes:
            f_meta = ext_by_code[k]
            if f_meta.data_type == "BOOL" and isinstance(v, bool):
                eval_values[k] = coerce_bool_with_format(v, f_meta.format_json)
            else:
                eval_values[k] = v

    active_all = [f for f in fields if f.status == "ACTIVE"]
    vis_map = evaluate_visibility_map(active_all, eval_values) if core_context else evaluate_visibility_map(ext_fields, eval_values)
    ro_map = evaluate_readonly_map(ext_fields, eval_values, mode=mode)

    lov_allowed_cache: dict[str, set[str]] = dict(_preloaded_lov_allowed or {})
    field_errors: dict[str, str] = {}
    ext_updates: dict[str, Any] = {}

    for f in ext_fields:
        fc = f.field_code
        is_vis = vis_map.get(fc, True)
        is_ro = ro_map.get(fc, False)
        role_hidden = any(f.role_rules.get(rc) == "HIDDEN" for rc in role_codes)
        role_ro = any(f.role_rules.get(rc) == "READONLY" for rc in role_codes)
        if not is_vis or is_ro or role_hidden or role_ro:
            continue

        raw_val = submitted.get(fc)
        try:
            coerced = coerce_value(f.data_type, raw_val, f.format_json)
        except CoercionError as exc:
            field_errors[fc] = str(exc)
            continue

        lov_vals: set[str] | None = None
        if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code:
            if f.lov_code not in lov_allowed_cache:
                opts = resolve_lov_options_by_code(ctx, f.lov_code)
                lov_allowed_cache[f.lov_code] = {str(o["value"]) for o in opts}
            lov_vals = lov_allowed_cache[f.lov_code]

        err_msg = validate_field_value(f, coerced, lov_values=lov_vals)
        if err_msg:
            field_errors[fc] = err_msg
            continue
        ext_updates[fc] = coerced

    if field_errors:
        return False, base_ext, field_errors, ver

    merged = dict(base_ext)
    merged.update(ext_updates)
    return True, merged, {}, ver


def _normalize_core_val(val: Any) -> Any:
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, bytes):
        return None
    return val


def _extract_safe_core_context(row_map: dict[str, Any], ext_col_upper: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in row_map.items():
        k_up = str(k).upper()
        if k_up == ext_col_upper or k_up == "PASSWORD_ENC" or is_sensitive_column_name(k_up):
            continue
        out[k_up] = _normalize_core_val(v)
    return out


def _build_record_display_title(entity: EntityMeta, row_up: dict[str, Any], record_id: str | int) -> str:
    title_col = (entity.list_title_field or "").strip().upper()
    sub_col = (entity.list_subtitle_field or "").strip().upper()
    title_val = str(row_up.get(title_col) or "").strip() if title_col else ""
    sub_val = str(row_up.get(sub_col) or "").strip() if sub_col else ""
    if title_val and sub_val and title_val != sub_val:
        return f"{title_val} ({sub_val})"
    if title_val:
        return title_val
    if sub_val:
        return sub_val
    return str(record_id)


def can_read_dff_entity(ctx: Ctx | None, entity_code: str, *, engine: Any = None) -> bool:
    """Kiểm tra quyền xem bản ghi trong Modal DFF theo menu_code của entity và vai trò hệ thống."""
    if ctx is None:
        return False
    code = str(entity_code).strip().upper()
    ent = repo.get_entity(code)
    menu = ent.menu_code if ent else None
    eng = engine or db_engine.get_recon_engine()
    if code == "DATA_SOURCE" or menu == "data_source":
        return is_admin(ctx, engine=eng)
    if is_admin(ctx, engine=eng):
        return (not menu) or (menu in effective_menus(ctx, engine=eng))
    if menu:
        return menu in effective_menus(ctx, engine=eng)
    return True


def load_dff_record_for_modal(
    entity_code: str,
    record_id: str | int,
) -> tuple[dict[str, Any], dict[str, Any], str] | None:
    """Nạp bản ghi từ DB phục vụ Modal DFF. Trả (core_context, ext_dict, record_display_title) hoặc None."""
    code = str(entity_code).strip().upper()
    entity = repo.get_entity(code)
    if entity is None or not entity.is_active:
        return None

    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        tbl = resolve_entity_table(conn, entity.table_name)
        try:
            pk_cond = build_pk_where(tbl, entity.pk_column, record_id)
        except (KeyError, ValueError):
            return None
        row = conn.execute(select(tbl).where(pk_cond)).mappings().first()
    if row is None:
        return None

    ext_col_up = (entity.ext_column or "EXT_ATTRS").upper()
    raw_dict = dict(row)
    row_up = {str(k).upper(): v for k, v in raw_dict.items()}
    core_ctx = _extract_safe_core_context(raw_dict, ext_col_up)
    ext_dict = parse_ext_json(row_up.get(ext_col_up))
    rec_title = _build_record_display_title(entity, row_up, record_id)
    return core_ctx, ext_dict, rec_title


def save_record_ext_only(
    ctx: Ctx,
    entity_code: str,
    record_id: str | int,
    values: dict[str, Any],
) -> SaveResult:
    """Chỉ cập nhật cột EXT_ATTRS (và UPDATED_AT/UPDATED_BY nếu có) trong 1 giao dịch nguyên tử, kèm RBAC & Audit."""
    if ctx is None:
        return SaveResult(ok=False, message="Phiên đăng nhập đã hết hạn.")

    code = str(entity_code).strip().upper()
    entity = repo.get_entity(code)
    if entity is None or not entity.is_active:
        return SaveResult(ok=False, message=f"Entity '{code}' chưa được đăng ký hoặc đang tắt.")

    engine = db_engine.get_recon_engine()
    if not can_write_dff_entity(ctx, code, engine=engine):
        return SaveResult(ok=False, message="Bạn không có quyền cập nhật thông tin mở rộng cho mục này.")

    pub_ext = get_published_ext_fields(code)
    if pub_ext is None:
        return SaveResult(ok=False, message=f"Entity '{code}' hiện chưa có trường mở rộng nào được phát hành.")

    placed_ext, _, _ = pub_ext
    preloaded_lov: dict[str, set[str]] = {}
    for f in placed_ext:
        if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code and f.lov_code not in preloaded_lov:
            opts = resolve_lov_options_by_code(ctx, f.lov_code)
            preloaded_lov[f.lov_code] = {str(o["value"]) for o in opts}

    ext_col_up = (entity.ext_column or "EXT_ATTRS").upper()
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        tbl = resolve_entity_table(conn, entity.table_name)
        try:
            pk_cond = build_pk_where(tbl, entity.pk_column, record_id)
        except (KeyError, ValueError) as exc:
            return SaveResult(ok=False, message=str(exc))

        col_names_up = {c.name.upper(): c.name for c in tbl.columns}
        real_ext_col = col_names_up.get(ext_col_up)
        if not real_ext_col:
            return SaveResult(
                ok=False,
                message=f"Bảng '{entity.table_name}' chưa có cột lưu trữ mở rộng '{ext_col_up}'.",
            )

        row = conn.execute(select(tbl).where(pk_cond)).mappings().first()
        if row is None:
            return SaveResult(ok=False, message="Không tìm thấy bản ghi cần cập nhật.")
        raw_dict = dict(row)
        row_up = {str(k).upper(): v for k, v in raw_dict.items()}
        existing_ext = parse_ext_json(row_up.get(ext_col_up))
        core_ctx = _extract_safe_core_context(raw_dict, ext_col_up)

        ok, merged_ext, field_errors, ver = validate_and_coerce_ext_payload(
            ctx,
            code,
            values,
            core_context=core_ctx,
            existing_ext=existing_ext,
            mode="edit",
            _preloaded_lov_allowed=preloaded_lov,
        )
        if not ok:
            return SaveResult(
                ok=False,
                errors=field_errors,
                message="Dữ liệu mở rộng chưa hợp lệ. Vui lòng kiểm tra lại.",
            )

        upd_vals: dict[str, Any] = {
            real_ext_col: json.dumps(merged_ext, ensure_ascii=False),
        }
        if "UPDATED_BY" in col_names_up:
            upd_vals[col_names_up["UPDATED_BY"]] = ctx.username
        if "UPDATED_AT" in col_names_up:
            upd_vals[col_names_up["UPDATED_AT"]] = now

        conn.execute(tbl.update().where(pk_cond).values(**upd_vals))
        write_audit_log(
            conn,
            entity=f"DFF:{code}",
            entity_id=str(record_id),
            action="UPDATE_EXT",
            actor=ctx.username,
            old_data={"ext_attrs": existing_ext},
            new_data={"layout_version": ver, "ext_attrs": merged_ext},
            now=now,
        )

    if code in ("LOOKUP_TYPE", "LOOKUP_CODE"):
        try:
            from app.services import lookup as lookup_svc

            lookup_svc._lookup_cache.clear()
        except Exception:
            pass

    return SaveResult(ok=True, record_id=record_id, message="Đã lưu thông tin mở rộng.")
