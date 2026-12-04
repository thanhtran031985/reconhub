"""GenericSaveService — lưu dữ liệu Hybrid (CORE + EXT) theo metadata PUBLISHED (Task 115)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy import MetaData, Table, inspect, select
from sqlalchemy.exc import IntegrityError

import app.db.engine as db_engine
from app.core.audit import write_audit_log
from app.core.context import Ctx
from app.dynamic_form import repository as repo
from app.dynamic_form.coercion import CoercionError, coerce_bool_with_format, coerce_value
from app.dynamic_form.lov_helper import resolve_lov_options_by_code
from app.dynamic_form.models import EntityMeta, SaveResult
from app.dynamic_form.rules import evaluate_readonly_map, evaluate_visibility_map
from app.dynamic_form.validation import validate_field_value
from app.services.perm import effective_menus, is_admin


def _placed_field_codes(layout_json: dict[str, Any]) -> set[str]:
    placed: set[str] = set()
    for tab in layout_json.get("tabs") or []:
        for sec in tab.get("sections") or []:
            for row in sec.get("rows") or []:
                for cell in row:
                    if cell.get("f"):
                        placed.add(str(cell["f"]))
    return placed


def _reflect_table(conn: Any, table_name: str) -> Table:
    md = MetaData()
    return Table(table_name, md, autoload_with=conn)


def _lov_allowed_values(ctx: Ctx, lov_code: str) -> set[str]:
    opts = resolve_lov_options_by_code(ctx, lov_code)
    return {o["value"] for o in opts}


def _parse_ext(raw_ext: Any) -> dict[str, Any]:
    if isinstance(raw_ext, dict):
        return dict(raw_ext)
    if not raw_ext:
        return {}
    try:
        parsed = json.loads(str(raw_ext))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def load_record_values(
    entity_code: str,
    record_id: str | int,
    *,
    use_draft: bool = False,
) -> dict[str, Any]:
    """Đọc 1 bản ghi theo entity_code và gộp CORE + ext_attrs thành {FIELD_CODE: value}."""
    entity = repo.get_entity(entity_code)
    if entity is None:
        return {}
    meta_pair = repo.get_draft(entity_code) if use_draft else repo.get_published(entity_code)
    if meta_pair is None:
        return {}
    fields, _ = meta_pair

    engine = db_engine.get_recon_engine()
    with engine.connect() as conn:
        tbl = _reflect_table(conn, entity.table_name)
        pk_col = tbl.c[entity.pk_column]
        row = conn.execute(select(tbl).where(pk_col == record_id)).mappings().first()
    if row is None:
        return {}

    ext_dict = _parse_ext(row.get(entity.ext_column))
    out: dict[str, Any] = {}
    for f in fields:
        if f.storage == "CORE" and f.column_name and f.column_name in row:
            out[f.field_code] = row[f.column_name]
        elif f.storage == "EXT":
            out[f.field_code] = ext_dict.get(f.field_code)
    return out


def save_record(
    entity_code: str,
    mode: Literal["new", "edit"],
    record_id: str | int | None,
    values: dict[str, Any],
    ctx: Ctx,
    *,
    dry_run: bool = False,
    use_draft: bool = False,
) -> SaveResult:
    """Lưu hoặc chạy thử (dry_run) một bản ghi theo metadata PUBLISHED (hoặc nháp khi preview)."""
    entity: EntityMeta | None = repo.get_entity(entity_code)
    if entity is None or not entity.is_active:
        return SaveResult(ok=False, message=f"Entity '{entity_code}' chưa được đăng ký hoặc đang tắt.")

    engine = db_engine.get_recon_engine()
    is_adm = is_admin(ctx, engine=engine) or "ADMIN" in {
        r.value if hasattr(r, "value") else str(r) for r in ctx.roles
    }
    if entity.menu_code and not is_adm and entity.menu_code not in effective_menus(ctx, engine=engine):
        return SaveResult(ok=False, message="Bạn không có quyền thao tác chức năng này.")

    meta_pair = repo.get_draft(entity_code) if use_draft else repo.get_published(entity_code)
    if meta_pair is None:
        return SaveResult(ok=False, message=f"Entity '{entity_code}' chưa có phiên bản form được phát hành.")
    fields, layout = meta_pair

    placed = _placed_field_codes(layout.layout_json)
    active_fields = [f for f in fields if f.status == "ACTIVE" and f.field_code in placed]
    by_code = {f.field_code: f for f in active_fields}

    existing_row: dict[str, Any] = {}
    existing_ext: dict[str, Any] = {}
    existing_values: dict[str, Any] = {}

    with engine.connect() as conn:
        cols_info = inspect(conn).get_columns(entity.table_name)
        cols_meta = {c["name"].upper(): c["name"] for c in cols_info}
        cols_nullable = {c["name"].upper(): bool(c.get("nullable", True)) for c in cols_info}
        tbl = _reflect_table(conn, entity.table_name)
        if mode == "edit":
            if record_id is None:
                return SaveResult(ok=False, message="Thiếu mã bản ghi khi cập nhật.")
            row = conn.execute(select(tbl).where(tbl.c[entity.pk_column] == record_id)).mappings().first()
            if row is None:
                return SaveResult(ok=False, message="Không tìm thấy bản ghi cần cập nhật.")
            existing_row = dict(row)
            existing_ext = _parse_ext(existing_row.get(entity.ext_column))
            for f in active_fields:
                if f.storage == "CORE" and f.column_name and f.column_name in existing_row:
                    existing_values[f.field_code] = existing_row[f.column_name]
                elif f.storage == "EXT":
                    existing_values[f.field_code] = existing_ext.get(f.field_code)

    role_codes = {r.value if hasattr(r, "value") else str(r) for r in ctx.roles}
    locked_codes: set[str] = set()
    for f in active_fields:
        if (
            f.readonly
            or (mode == "edit" and f.immutable_on_edit)
            or any(f.role_rules.get(rc) in ("HIDDEN", "READONLY") for rc in role_codes)
        ):
            locked_codes.add(f.field_code)

    # Merge để đánh giá rules (chỉ nhận key thuộc metadata, giữ nguyên giá trị cũ cho field bị khóa)
    merged_raw: dict[str, Any] = dict(existing_values)
    if mode == "new":
        for f in active_fields:
            if f.field_code in locked_codes and f.field_code not in merged_raw and f.default_value not in (None, ""):
                try:
                    merged_raw[f.field_code] = coerce_value(f.data_type, f.default_value, f.format_json)
                except CoercionError:
                    merged_raw[f.field_code] = f.default_value
    for k, v in (values or {}).items():
        if k in by_code and k not in locked_codes:
            f_meta = by_code[k]
            if f_meta.data_type == "BOOL" and isinstance(v, bool):
                merged_raw[k] = coerce_bool_with_format(v, f_meta.format_json)
            else:
                merged_raw[k] = v

    vis_map = evaluate_visibility_map(active_fields, merged_raw)
    ro_map = evaluate_readonly_map(active_fields, merged_raw, mode=mode)

    errors: dict[str, str] = {}
    core_updates: dict[str, Any] = {}
    ext_updates: dict[str, Any] = {}
    skipped: list[str] = []

    for f in active_fields:
        fc = f.field_code
        is_vis = vis_map.get(fc, True)
        is_ro = ro_map.get(fc, False)
        role_hidden = any(f.role_rules.get(rc) == "HIDDEN" for rc in role_codes)
        role_ro = any(f.role_rules.get(rc) == "READONLY" for rc in role_codes)
        if not is_vis or is_ro or role_hidden or role_ro:
            skipped.append(fc)
            continue

        raw_val = (values or {}).get(fc)
        try:
            coerced = coerce_value(f.data_type, raw_val, f.format_json)
        except CoercionError as exc:
            errors[fc] = str(exc)
            continue

        lov_vals = _lov_allowed_values(ctx, f.lov_code) if f.data_type in ("LOV", "MULTI_LOV") and f.lov_code else None
        err_msg = validate_field_value(f, coerced, lov_values=lov_vals)
        if err_msg:
            errors[fc] = err_msg
            continue

        if f.storage == "CORE":
            if not f.column_name or f.column_name.upper() not in cols_meta:
                errors[fc] = f"Cột CORE '{f.column_name}' không tồn tại trong bảng {entity.table_name}."
                continue
            real_col = cols_meta[f.column_name.upper()]
            core_updates[real_col] = coerced
        else:
            ext_updates[fc] = coerced

    if errors:
        return SaveResult(ok=False, errors=errors, message="Dữ liệu chưa hợp lệ. Vui lòng kiểm tra lại.")

    merged_ext = dict(existing_ext)
    merged_ext.update(ext_updates)
    ext_col_real = cols_meta.get(entity.ext_column.upper())

    if dry_run:
        return SaveResult(
            ok=True,
            record_id=record_id,
            message="Kiểm tra & lưu thử thành công (không ghi dữ liệu).",
            dry_run_payload={
                "entity_code": entity_code,
                "mode": mode,
                "layout_version": layout.version,
                "core": core_updates,
                "ext_attrs": merged_ext,
                "skipped": skipped,
            },
        )

    final_values = dict(core_updates)
    if mode == "new":
        for f in active_fields:
            if (
                f.field_code in skipped
                and f.storage == "CORE"
                and f.column_name
                and f.column_name.upper() in cols_meta
            ):
                col_up = f.column_name.upper()
                real_col = cols_meta[col_up]
                if not cols_nullable.get(col_up, True) and real_col not in final_values and f.default_value not in (None, ""):
                    try:
                        final_values[real_col] = coerce_value(f.data_type, f.default_value, f.format_json)
                    except CoercionError:
                        pass
    if ext_col_real:
        final_values[ext_col_real] = json.dumps(merged_ext, ensure_ascii=False)

    try:
        with engine.begin() as conn:
            tbl = _reflect_table(conn, entity.table_name)
            col_names_up = {c.name.upper(): c.name for c in tbl.columns}
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            if mode == "new":
                for std_col, std_val in (
                    ("CREATED_BY", ctx.username),
                    ("CREATED_AT", now),
                    ("UPDATED_BY", ctx.username),
                    ("UPDATED_AT", now),
                    ("ROW_VERSION", 1),
                ):
                    real = col_names_up.get(std_col)
                    if real and real not in final_values:
                        final_values[real] = std_val
                ins = tbl.insert().values(**final_values)
                result = conn.execute(ins)
                inserted_pk = result.inserted_primary_key
                new_id = inserted_pk[0] if inserted_pk else record_id
                write_audit_log(
                    conn,
                    entity=f"DF:{entity_code}",
                    entity_id=str(new_id or ""),
                    action="INSERT",
                    actor=ctx.username,
                    old_data=None,
                    new_data={"layout_version": layout.version, **core_updates, "ext_attrs": merged_ext},
                )
                return SaveResult(ok=True, record_id=new_id, message="Đã tạo mới thành công.")
            else:
                for std_col, std_val in (
                    ("UPDATED_BY", ctx.username),
                    ("UPDATED_AT", now),
                ):
                    real = col_names_up.get(std_col)
                    if real and real not in final_values:
                        final_values[real] = std_val
                upd = tbl.update().where(tbl.c[entity.pk_column] == record_id).values(**final_values)
                conn.execute(upd)
                write_audit_log(
                    conn,
                    entity=f"DF:{entity_code}",
                    entity_id=str(record_id),
                    action="UPDATE",
                    actor=ctx.username,
                    old_data=existing_row,
                    new_data={"layout_version": layout.version, **core_updates, "ext_attrs": merged_ext},
                )
                return SaveResult(ok=True, record_id=record_id, message="Đã cập nhật thành công.")
    except IntegrityError as exc:
        return SaveResult(
            ok=False,
            message="Dữ liệu bị trùng hoặc vi phạm ràng buộc toàn vẹn.",
            errors={"_global": str(exc.orig) if exc.orig else str(exc)},
        )
