"""Unit tests cho hạ tầng DFF dùng chung, Migration 0025, Seeds 9 Entity & Form Designer (Task 117 — Bước 1)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from dash import no_update
from dash.exceptions import PreventUpdate
from sqlalchemy import create_engine, inspect, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_lookup_code,
    recon_lookup_type,
    recon_rpt_shared_lov,
    recon_template,
    recon_user,
)
from app.dynamic_form import repository as df_repo
from app.dynamic_form.designer_state import place_field
from app.dynamic_form.dff_service import (
    can_write_dff_entity,
    enrich_rows_with_ext_columns,
    get_all_published_ext_columns,
    get_published_ext_fields,
    get_published_list_columns,
    has_published_ext_fields,
    load_dff_record_for_modal,
    parse_ext_json,
    save_record_ext_only,
)
from app.dynamic_form.models import FieldMeta
from app.dynamic_form.seeds import (
    DFF_CORE_FIELD_CODES,
    DFF_ENTITIES,
    DFF_SEED_ORDER,
    ensure_all_dff_seeds,
    ensure_dff_entity_seed,
    ensure_lov_entity_seed,
)
from app.dynamic_form.validation import validate_config
from app.services.perm import clear_perm_cache
from tests.conftest import seed_perm_basics

_NEW_EXT_TABLES = (
    "RECON_DATA_SOURCE",
    "RECON_TEMPLATE",
    "RECON_BATCH_DEF",
    "RECON_LOOKUP_TYPE",
    "RECON_LOOKUP_CODE",
    "RECON_REPORT",
    "RECON_MAIL_TEMPLATE",
    "RECON_RPT_MODEL",
)


@pytest.fixture
def dff_env(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    db_file = tmp_path / "dff_core_shared.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()
    df_repo.clear_cache()
    clear_perm_cache()

    engine = create_engine(db_url)
    metadata.create_all(engine)
    seed_perm_basics(engine)
    monkeypatch.setattr("app.db.engine.get_db_engine", lambda *_a, **_kw: engine)
    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        res_adm = conn.execute(
            recon_user.insert().values(
                USERNAME="adm_dff",
                FULL_NAME="Admin DFF",
                PASSWORD_HASH=hash_password("pass123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert res_adm.inserted_primary_key is not None
        adm_id = int(res_adm.inserted_primary_key[0])
        res_owner = conn.execute(
            recon_user.insert().values(
                USERNAME="owner_dff",
                FULL_NAME="Owner DFF",
                PASSWORD_HASH=hash_password("pass123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert res_owner.inserted_primary_key is not None
        owner_id = int(res_owner.inserted_primary_key[0])
        res_viewer = conn.execute(
            recon_user.insert().values(
                USERNAME="viewer_dff",
                FULL_NAME="Viewer DFF",
                PASSWORD_HASH=hash_password("pass123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert res_viewer.inserted_primary_key is not None
        viewer_id = int(res_viewer.inserted_primary_key[0])
        seed_perm_basics(
            engine,
            {
                adm_id: ["ADMIN"],
                owner_id: ["TEMPLATE_OWNER"],
                viewer_id: ["VIEWER"],
            },
            conn=conn,
        )

        # Seed sample records
        res_ds = conn.execute(
            recon_data_source.insert().values(
                NAME="ORA_PROD_CORE",
                ENV="PROD",
                PURPOSE="SOURCE",
                DB_TYPE="ORACLE",
                HOST="10.0.0.10",
                PORT=1521,
                SERVICE_NAME="ORCL",
                USERNAME="recon_ro",
                PASSWORD_ENC="gAAAAAB_SECRET_FERNET_CIPHERTEXT_DO_NOT_LEAK",
                DEFAULT_SCHEMA="DTP",
                IS_ACTIVE="Y",
                CREATED_BY="adm_dff",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        assert res_ds.inserted_primary_key is not None
        ds_id = int(res_ds.inserted_primary_key[0])
        res_tmpl = conn.execute(
            recon_template.insert().values(
                CODE="TMPL_DTP_01",
                NAME="Đối soát Hóa đơn DTP",
                DESCRIPTION="Template mẫu",
                OWNER="owner_dff",
                STATUS="ACTIVE",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
                ROW_VERSION=1,
            )
        )
        assert res_tmpl.inserted_primary_key is not None
        tmpl_id = int(res_tmpl.inserted_primary_key[0])
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="DEPT_GROUP",
                TYPE_NAME="Khối nghiệp vụ",
                DESCRIPTION="Phân loại khối",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE="DEPT_GROUP",
                LOOKUP_CODE="FINANCE",
                MEANING="Khối Tài chính Kế toán",
                DISPLAY_ORDER=1,
                COLOR_BADGE="teal",
                IS_DEFAULT="Y",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_rpt_shared_lov.insert().values(
                CODE="LOV_REGION",
                NAME="Danh sách Miền",
                LOV_TYPE="STATIC",
                STATIC_JSON=[
                    {"value": "NORTH", "label": "Miền Bắc"},
                    {"value": "SOUTH", "label": "Miền Nam"},
                ],
                CACHE_SECONDS=300,
                MAX_ROWS=5000,
                IS_ACTIVE="Y",
                CREATED_BY="adm_dff",
                CREATED_AT=now,
                UPDATED_AT=now,
                UPDATED_BY="adm_dff",
                ROW_VERSION=1,
            )
        )

    clear_perm_cache()
    yield {
        "engine": engine,
        "ds_id": ds_id,
        "tmpl_id": tmpl_id,
        "admin": Ctx(user_id=adm_id, username="adm_dff", full_name="Admin DFF", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=owner_id, username="owner_dff", full_name="Owner DFF", roles=[Role.TEMPLATE_OWNER]),
        "viewer": Ctx(user_id=viewer_id, username="viewer_dff", full_name="Viewer DFF", roles=[Role.VIEWER]),
    }
    df_repo.clear_cache()
    clear_perm_cache()
    engine.dispose()


def _walk(node: Any) -> Any:
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for ch in children:
            yield from _walk(ch)
    elif children is not None:
        yield from _walk(children)


def test_metadata_0025_ext_attrs_columns_and_idempotent_migration(tmp_path: Any) -> None:
    """8 bảng nhóm CẤU HÌNH đều có cột EXT_ATTRS (nullable, không server default) và migration 0025 idempotent."""
    import importlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    for tbl_name in _NEW_EXT_TABLES:
        tbl = metadata.tables[tbl_name]
        assert "EXT_ATTRS" in tbl.c, f"Thiếu EXT_ATTRS trong {tbl_name}"
        col = tbl.c["EXT_ATTRS"]
        assert col.nullable is True
        assert col.server_default is None

    mig = importlib.import_module("migrations.versions.0025_cau_hinh_ext_attrs")
    db_file = tmp_path / "mig0025.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        metadata.create_all(eng)
        with eng.begin() as conn:
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                # Chạy upgrade lần nữa khi cột đã có -> idempotent, không lỗi
                mig.upgrade()
                mig.downgrade()
        with eng.connect() as conn:
            insp = inspect(conn)
            for tbl_name in _NEW_EXT_TABLES:
                cols = {c["name"].upper() for c in insp.get_columns(tbl_name)}
                assert "EXT_ATTRS" not in cols
        with eng.begin() as conn:
            ctx2 = MigrationContext.configure(conn)
            with Operations.context(ctx2):
                mig.upgrade()
        with eng.connect() as conn:
            insp2 = inspect(conn)
            for tbl_name in _NEW_EXT_TABLES:
                cols2 = {c["name"].upper() for c in insp2.get_columns(tbl_name)}
                assert "EXT_ATTRS" in cols2
    finally:
        eng.dispose()


def test_all_9_dff_seeds_valid_and_no_password_enc(dff_env: dict[str, Any]) -> None:
    """Cả 9 entity DFF được khởi tạo đầy đủ, hợp lệ 0 lỗi validate_config và DATA_SOURCE không chứa PASSWORD_ENC."""
    entities = ensure_all_dff_seeds(actor="adm_dff")
    assert len(entities) == 9
    assert set(DFF_ENTITIES) == set(DFF_SEED_ORDER)
    assert len(DFF_ENTITIES) == 9

    # Backward compatibility cho ensure_lov_entity_seed
    lov_ent = ensure_lov_entity_seed(actor="adm_dff")
    assert lov_ent.entity_code == "LOV"

    eng = dff_env["engine"]
    with eng.connect() as conn:
        insp = inspect(conn)
        table_cols_map = {t: {c["name"] for c in insp.get_columns(t)} for t in insp.get_table_names()}

    for code in DFF_SEED_ORDER:
        ent = df_repo.get_entity(code)
        assert ent is not None
        fields, draft = df_repo.get_draft(code)
        field_codes = {f.field_code for f in fields}
        assert field_codes == DFF_CORE_FIELD_CODES[code]
        assert all("PASSWORD" not in fc.upper() for fc in field_codes)
        assert all(not (f.column_name and "PASSWORD" in f.column_name.upper()) for f in fields)

        val_res = validate_config(
            ent,
            fields,
            draft.layout_json,
            table_columns=table_cols_map[ent.table_name],
            active_lov_codes={"__SYS_YES_NO__", "__SYS_LOV_TYPES__", "__SYS_DATA_SOURCES__", "__SYS_LOOKUP_TYPES__"},
        )
        assert val_res["errors"] == [], f"Seed {code} có lỗi: {val_res['errors']}"
        assert val_res["warnings"] == [], f"Seed {code} có cảnh báo: {val_res['warnings']}"


def test_dff_service_single_and_composite_pk_rbac_merge_and_redaction(dff_env: dict[str, Any]) -> None:
    """Kiểm tra save_record_ext_only cho PK đơn (ID, LOOKUP_TYPE) & PK kép (TYPE::CODE), RBAC, JSON merge và che PASSWORD_ENC."""
    ensure_all_dff_seeds(actor="adm_dff")
    admin = dff_env["admin"]
    owner = dff_env["owner"]
    viewer = dff_env["viewer"]
    ds_id = dff_env["ds_id"]
    tmpl_id = dff_env["tmpl_id"]

    # 1. Publish DATA_SOURCE với 2 trường EXT (1 trường ẩn khi ENV != 'UAT')
    ds_fields, ds_draft = df_repo.get_draft("DATA_SOURCE")
    ds_fields.extend(
        [
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="SLA_TIER",
                label="Cấp độ SLA",
                data_type="TEXT",
                storage="EXT",
                required=True,
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="DATA_SOURCE",
                field_code="UAT_NOTE",
                label="Ghi chú UAT",
                data_type="TEXT",
                storage="EXT",
                required=True,
                visible_when={"field": "ENV", "op": "eq", "value": "UAT"},
            ),
        ]
    )
    ds_layout = place_field(ds_draft.layout_json, "SLA_TIER", tab_idx=0, sec_idx=0, span=6)
    ds_layout = place_field(ds_layout, "UAT_NOTE", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("DATA_SOURCE", ds_fields, ds_layout, actor="adm_dff")
    df_repo.publish("DATA_SOURCE", note="v1", actor="adm_dff")

    assert has_published_ext_fields("DATA_SOURCE") is True
    loaded_ds = load_dff_record_for_modal("DATA_SOURCE", str(ds_id))
    assert loaded_ds is not None
    core_ctx, init_ext, rec_title = loaded_ds
    assert "PASSWORD_ENC" not in core_ctx
    assert all("PASSWORD" not in k.upper() for k in core_ctx)
    assert init_ext == {}
    assert "ORA_PROD_CORE" in rec_title and "PROD" in rec_title

    # RBAC: TEMPLATE_OWNER & VIEWER bị từ chối trên DATA_SOURCE
    assert can_write_dff_entity(owner, "DATA_SOURCE") is False
    assert can_write_dff_entity(viewer, "DATA_SOURCE") is False
    denied = save_record_ext_only(owner, "DATA_SOURCE", ds_id, {"SLA_TIER": "GOLD"})
    assert denied.ok is False

    # Ghi trước 1 key ẩn vào DB để kiểm tra JSON merge không làm mất key cũ/ẩn
    with dff_env["engine"].begin() as conn:
        conn.execute(
            recon_data_source.update()
            .where(recon_data_source.c.ID == ds_id)
            .values(EXT_ATTRS=json.dumps({"UAT_NOTE": "giữ nguyên", "LEGACY_TAG": "v0"}))
        )

    # ENV đang là PROD nên UAT_NOTE bị ẩn (dù required=True vẫn không báo lỗi và không bị ghi đè!)
    saved_ds = save_record_ext_only(admin, "DATA_SOURCE", str(ds_id), {"SLA_TIER": "PLATINUM", "UAT_NOTE": ""})
    assert saved_ds.ok is True, saved_ds.errors

    with dff_env["engine"].connect() as conn:
        raw_ext = conn.execute(select(recon_data_source.c.EXT_ATTRS).where(recon_data_source.c.ID == ds_id)).scalar_one()
        parsed_ds_ext = parse_ext_json(raw_ext)
        assert parsed_ds_ext == {"SLA_TIER": "PLATINUM", "UAT_NOTE": "giữ nguyên", "LEGACY_TAG": "v0"}

        audit_rows = conn.execute(
            select(recon_audit_log).where(recon_audit_log.c.ENTITY == "DFF:DATA_SOURCE")
        ).mappings().all()
        assert len(audit_rows) == 1
        raw_audit_str = json.dumps(audit_rows[0]["OLD_JSON"]) + json.dumps(audit_rows[0]["NEW_JSON"])
        assert "PASSWORD_ENC" not in raw_audit_str
        assert "FERNET_CIPHERTEXT" not in raw_audit_str

    # 2. Publish TEMPLATE -> TEMPLATE_OWNER được phép sửa, VIEWER bị từ chối
    t_fields, t_draft = df_repo.get_draft("TEMPLATE")
    t_fields.append(
        FieldMeta(entity_code="TEMPLATE", field_code="BIZ_UNIT", label="Đơn vị nghiệp vụ", data_type="TEXT", storage="EXT")
    )
    t_layout = place_field(t_draft.layout_json, "BIZ_UNIT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("TEMPLATE", t_fields, t_layout, actor="adm_dff")
    df_repo.publish("TEMPLATE", note="v1", actor="adm_dff")

    assert can_write_dff_entity(viewer, "TEMPLATE") is False
    assert save_record_ext_only(viewer, "TEMPLATE", tmpl_id, {"BIZ_UNIT": "KT"}).ok is False
    assert can_write_dff_entity(owner, "TEMPLATE") is True
    assert save_record_ext_only(owner, "TEMPLATE", tmpl_id, {"BIZ_UNIT": "KT"}).ok is True

    # 3. Publish LOOKUP_TYPE (PK chuỗi đơn) & LOOKUP_CODE (PK phức hợp TYPE::CODE)
    lt_fields, lt_draft = df_repo.get_draft("LOOKUP_TYPE")
    lt_fields.append(FieldMeta(entity_code="LOOKUP_TYPE", field_code="STEWARD", label="Đầu mối", data_type="TEXT", storage="EXT"))
    df_repo.save_draft(
        "LOOKUP_TYPE",
        lt_fields,
        place_field(lt_draft.layout_json, "STEWARD", tab_idx=0, sec_idx=0, span=6),
        actor="adm_dff",
    )
    df_repo.publish("LOOKUP_TYPE", note="v1", actor="adm_dff")
    assert save_record_ext_only(admin, "LOOKUP_TYPE", "DEPT_GROUP", {"STEWARD": "Ban KSNB"}).ok is True

    lc_fields, lc_draft = df_repo.get_draft("LOOKUP_CODE")
    lc_fields.append(FieldMeta(entity_code="LOOKUP_CODE", field_code="GL_MAP", label="Mã tài khoản GL", data_type="TEXT", storage="EXT"))
    df_repo.save_draft(
        "LOOKUP_CODE",
        lc_fields,
        place_field(lc_draft.layout_json, "GL_MAP", tab_idx=0, sec_idx=0, span=6),
        actor="adm_dff",
    )
    df_repo.publish("LOOKUP_CODE", note="v1", actor="adm_dff")

    # Sai định dạng composite PK -> báo lỗi rõ ràng, không crash
    bad_pk = save_record_ext_only(admin, "LOOKUP_CODE", "INVALID_ONLY_ONE_PART", {"GL_MAP": "111"})
    assert bad_pk.ok is False

    # Đúng định dạng TYPE::CODE
    ok_pk = save_record_ext_only(admin, "LOOKUP_CODE", "DEPT_GROUP::FINANCE", {"GL_MAP": "331100"})
    assert ok_pk.ok is True
    loaded_lc = load_dff_record_for_modal("LOOKUP_CODE", "DEPT_GROUP::FINANCE")
    assert loaded_lc is not None
    assert loaded_lc[1] == {"GL_MAP": "331100"}
    assert "Khối Tài chính Kế toán" in loaded_lc[2]


def test_enrich_rows_with_ext_columns_no_n_plus_1_and_formatting(
    dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """enrich_rows_with_ext_columns phân giải nhãn LOV đúng 1 lần trên 40 dòng (0 N+1) và định dạng BOOL/DATE/MULTI_LOV."""
    import app.dynamic_form.dff_service as dff_svc
    from app.dynamic_form.lov_helper import resolve_lov_options_by_code as real_resolve

    ensure_dff_entity_seed("REPORT_STUDIO", actor="adm_dff")
    rs_fields, rs_draft = df_repo.get_draft("REPORT_STUDIO")
    rs_fields.extend(
        [
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="REGION",
                label="Miền phụ trách",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_REGION",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="SUB_REGIONS",
                label="Miền phối hợp",
                data_type="MULTI_LOV",
                storage="EXT",
                lov_code="LOV_REGION",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="CERTIFIED",
                label="Đã kiểm chứng",
                data_type="BOOL",
                storage="EXT",
                format_json={"bool_pair": "Y_N"},
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="EFFECTIVE_DATE",
                label="Ngày hiệu lực",
                data_type="DATE",
                storage="EXT",
                show_in_list=True,
            ),
            FieldMeta(
                entity_code="REPORT_STUDIO",
                field_code="INTERNAL_NOTE",
                label="Ghi chú nội bộ",
                data_type="TEXT",
                storage="EXT",
                show_in_list=False,
            ),
        ]
    )
    rs_layout = rs_draft.layout_json
    for fc in ("REGION", "SUB_REGIONS", "CERTIFIED", "EFFECTIVE_DATE", "INTERNAL_NOTE"):
        rs_layout = place_field(rs_layout, fc, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("REPORT_STUDIO", rs_fields, rs_layout, actor="adm_dff")
    df_repo.publish("REPORT_STUDIO", note="v1", actor="adm_dff")

    all_cols = get_all_published_ext_columns("REPORT_STUDIO")
    assert [(c["field"], c["default_visible"]) for c in all_cols] == [
        ("ext__REGION", True),
        ("ext__SUB_REGIONS", True),
        ("ext__CERTIFIED", True),
        ("ext__EFFECTIVE_DATE", True),
        ("ext__INTERNAL_NOTE", False),
    ]
    cols = get_published_list_columns("REPORT_STUDIO")
    assert [c["field"] for c in cols] == [
        "ext__REGION",
        "ext__SUB_REGIONS",
        "ext__CERTIFIED",
        "ext__EFFECTIVE_DATE",
    ]

    lov_calls: list[str] = []

    def _spy_resolve(ctx: Ctx | None, lov_code: str | None) -> list[dict[str, str]]:
        lov_calls.append(str(lov_code))
        return real_resolve(ctx, lov_code)

    monkeypatch.setattr(dff_svc, "resolve_lov_options_by_code", _spy_resolve)

    raw_rows = [
        {
            "id": i,
            "code": f"RPT_{i:02d}",
            "ext_attrs": json.dumps(
                {
                    "REGION": "NORTH" if i % 2 == 0 else "SOUTH",
                    "SUB_REGIONS": ["NORTH", "SOUTH"] if i == 0 else [],
                    "CERTIFIED": "Y" if i % 2 == 0 else "N",
                    "EFFECTIVE_DATE": "2026-12-05" if i == 0 else None,
                    "INTERNAL_NOTE": "secret-note",
                }
            ),
        }
        for i in range(40)
    ]

    enriched, col_specs = enrich_rows_with_ext_columns(dff_env["admin"], "REPORT_STUDIO", raw_rows)
    # Cả REGION và SUB_REGIONS dùng chung LOV_REGION -> chỉ gọi phân giải LOV đúng 1 lần duy nhất!
    assert lov_calls == ["LOV_REGION"]
    assert len(col_specs) == 5
    assert col_specs[-1] == {
        "code": "INTERNAL_NOTE",
        "field": "ext__INTERNAL_NOTE",
        "label": "Ghi chú nội bộ",
        "data_type": "TEXT",
        "default_visible": False,
    }
    assert len(enriched) == 40
    assert enriched[0]["has_dff"] is True
    assert enriched[0]["ext__REGION"] == "Miền Bắc"
    assert enriched[0]["ext__SUB_REGIONS"] == "Miền Bắc, Miền Nam"
    assert enriched[0]["ext__CERTIFIED"] == "Y"
    assert enriched[0]["ext__EFFECTIVE_DATE"] == "05/12/2026"
    assert enriched[0]["ext__INTERNAL_NOTE"] == "secret-note"

    assert enriched[1]["ext__REGION"] == "Miền Nam"
    assert enriched[1]["ext__SUB_REGIONS"] == ""
    assert enriched[1]["ext__CERTIFIED"] == "N"
    assert enriched[1]["ext__EFFECTIVE_DATE"] == ""


def test_dff_modal_tab_helpers_and_form_designer_upgrades(
    dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra dff_tab, dff_modal (không có -body, lưu ext_only) và form_designer (?entity= + show_in_list)."""
    import app.dynamic_form.callbacks as df_cb
    import app.ui.components.dff_modal as dff_modal
    import app.ui.pages.form_designer as fd_page
    from app.ui.components.dff_tab import dff_designer_button, extract_df_inputs_to_dict

    admin = dff_env["admin"]
    tmpl_id = dff_env["tmpl_id"]

    # 1. dff_tab helpers
    assert dff_designer_button("TEMPLATE", False) is None
    btn_node = dff_designer_button("TEMPLATE", True)
    assert "/form-designer?entity=TEMPLATE" in str(btn_node)

    extracted = extract_df_inputs_to_dict(
        [{"type": "df-input", "form": "F1", "field": "DEPT"}],
        ["Kế toán"],
        [{"type": "df-bool", "form": "F1", "field": "URGENT"}],
        [True],
    )
    assert extracted == {"DEPT": "Kế toán", "URGENT": True}

    # 2. form_designer: ?entity= query & show_in_list checkbox + badge "Bảng"
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: admin)
    tree = fd_page.layout(entity="TEMPLATE")
    stores = {
        n.id: getattr(n, "data", None)
        for n in _walk(tree)
        if isinstance(getattr(n, "id", None), str)
    }
    assert stores["fd-entity-store"] == "TEMPLATE"

    # Thêm 1 trường EXT cho TEMPLATE và bật show_in_list qua _update_field_properties
    fields, draft = df_repo.get_draft("TEMPLATE")
    fields.append(FieldMeta(entity_code="TEMPLATE", field_code="COST_CENTER", label="Trung tâm chi phí", data_type="TEXT", storage="EXT"))
    placed_layout = place_field(draft.layout_json, "COST_CENTER", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("TEMPLATE", fields, placed_layout, actor="adm_dff")

    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(triggered=[{"prop_id": "chk", "value": True}], triggered_id={"type": "fd-field-prop-chk", "prop": "show_list"}),
    )
    out_fields, out_layout, _, _ = fd_page._update_field_properties(
        vals=["COST_CENTER", "Trung tâm chi phí", "", "TEXT", "xs", "EXT", "", None, "", None, "eq", ""],
        chks=[False, False, False, True],
        val_ids=[
            {"prop": "code"},
            {"prop": "label"},
            {"prop": "help"},
            {"prop": "dtype"},
            {"prop": "size"},
            {"prop": "storage"},
            {"prop": "col"},
            {"prop": "lov"},
            {"prop": "default"},
            {"prop": "vis_field"},
            {"prop": "vis_op"},
            {"prop": "vis_val"},
        ],
        chk_ids=[{"prop": "req"}, {"prop": "ro"}, {"prop": "imm"}, {"prop": "show_list"}],
        selected_target={"kind": "field", "field": "COST_CENTER"},
        raw_fields=fd_page._fields_to_state(fields),
        layout_json=placed_layout,
        entity_code="TEMPLATE",
    )
    cc_dict = next(d for d in out_fields if d["field_code"] == "COST_CENTER")
    assert cc_dict["show_in_list"] is True

    pal, can, _bar = fd_page._render_designer_views(
        out_fields,
        out_layout,
        0,
        {"kind": "field", "field": "COST_CENTER"},
        "",
        "all",
        False,
        "TEMPLATE",
    )
    assert "Bảng" in str(pal)
    assert "Bảng" in str(can)

    # Kiểm tra _sync_entity_from_url_query chuyển sang LOOKUP_CODE
    synced = fd_page._sync_entity_from_url_query("?entity=LOOKUP_CODE", "TEMPLATE")
    assert synced[1] == "LOOKUP_CODE"
    with pytest.raises(PreventUpdate):
        fd_page._sync_entity_from_url_query("?entity=LOOKUP_CODE", "LOOKUP_CODE")

    # Publish TEMPLATE rồi mở dff_modal_shell & lưu qua callbacks._handle_dynamic_form_save (ext_only=True)
    df_repo.publish("TEMPLATE", note="v1", actor="adm_dff")
    pub_ext = get_published_ext_fields("TEMPLATE")
    assert pub_ext is not None and pub_ext[0][0].show_in_list is True

    shell = dff_modal.dff_modal_shell("TMPL_DFF_MODAL", "tmpl-dff-open-trigger")
    # Guard CAND-UI-004: không có bất kỳ ID chuỗi hậu tố -body nào trong dff_modal_shell
    for n in _walk(shell):
        nid = getattr(n, "id", None)
        if isinstance(nid, str):
            assert not nid.endswith("-body"), f"Vi phạm CAND-UI-004: {nid}"

    monkeypatch.setattr(dff_modal, "get_current_ctx", lambda: admin)
    opened, header, content, save_disabled = dff_modal.open_dff_modal_view(
        {"record_id": tmpl_id, "ts": 1},
        form_key="TMPL_DFF_MODAL",
        entity_code="TEMPLATE",
    )
    assert opened is True
    assert save_disabled is False
    assert "TMPL_DTP_01" in str(header)

    meta_store = next(
        getattr(n, "data", None)
        for n in _walk(content)
        if getattr(n, "id", None) == {"type": "df-meta", "form": "TMPL_DFF_MODAL"}
    )
    assert meta_store is not None and meta_store["ext_only"] is True

    monkeypatch.setattr(df_cb, "get_current_ctx", lambda: admin)
    errs, global_err, signal = df_cb._handle_dynamic_form_save(
        n_clicks=1,
        input_values=["CC_999"],
        input_ids=[{"type": "df-input", "form": "TMPL_DFF_MODAL", "field": "COST_CENTER"}],
        bool_values=[],
        bool_ids=[],
        error_ids=[{"type": "df-error", "form": "TMPL_DFF_MODAL", "field": "COST_CENTER"}],
        meta_store=meta_store,
    )
    assert errs == [""]
    assert global_err is None
    assert signal["ext_only"] is True
    assert signal["record_id"] == tmpl_id

    reloaded = load_dff_record_for_modal("TEMPLATE", tmpl_id)
    assert reloaded is not None and reloaded[1] == {"COST_CENTER": "CC_999"}


def test_viewer_and_owner_cannot_bypass_rbac_or_overwrite_core_via_df_meta_tampering(
    dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression #1: VIEWER không thể sửa/chèn TEMPLATE hay BATCH_DEF qua df-meta (ext_only=False / use_draft=True);
    TEMPLATE_OWNER không thể lách sang save_record ghi đè cột CORE hoặc dùng use_draft=True."""
    import app.dynamic_form.callbacks as df_cb
    from app.dynamic_form.save_service import save_record

    ensure_all_dff_seeds(actor="adm_dff")
    owner = dff_env["owner"]
    viewer = dff_env["viewer"]
    tmpl_id = dff_env["tmpl_id"]

    t_fields, t_draft = df_repo.get_draft("TEMPLATE")
    t_fields.append(FieldMeta(entity_code="TEMPLATE", field_code="TAG_EXT", label="Nhãn mở rộng", data_type="TEXT", storage="EXT"))
    t_layout = place_field(t_draft.layout_json, "TAG_EXT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("TEMPLATE", t_fields, t_layout, actor="adm_dff")
    df_repo.publish("TEMPLATE", note="v1", actor="adm_dff")

    # 1. VIEWER gọi trực tiếp save_record cho TEMPLATE và BATCH_DEF -> bị chặn
    assert save_record("TEMPLATE", "edit", tmpl_id, {"NAME": "HACKED"}, viewer).ok is False
    assert save_record("TEMPLATE", "new", None, {"CODE": "HACK", "NAME": "HACK", "STATUS": "DRAFT", "OWNER": "v"}, viewer).ok is False
    assert save_record("BATCH_DEF", "new", None, {"CODE": "B_HACK", "NAME": "HACK"}, viewer, use_draft=True).ok is False

    # 2. VIEWER giả mạo meta_store ext_only=False, use_draft=True qua callback _handle_dynamic_form_save
    monkeypatch.setattr(df_cb, "get_current_ctx", lambda: viewer)
    _errs, alert, sig = df_cb._handle_dynamic_form_save(
        n_clicks=1,
        input_values=["HACKED_NAME", "EVIL_TAG"],
        input_ids=[
            {"type": "df-input", "form": "TMPL_DFF", "field": "NAME"},
            {"type": "df-input", "form": "TMPL_DFF", "field": "TAG_EXT"},
        ],
        bool_values=[],
        bool_ids=[],
        error_ids=[{"type": "df-error", "form": "TMPL_DFF", "field": "TAG_EXT"}],
        meta_store={"entity_code": "TEMPLATE", "mode": "edit", "record_id": tmpl_id, "ext_only": False, "use_draft": True},
    )
    assert alert is not None
    assert sig is no_update

    # 3. TEMPLATE_OWNER cố tình gửi ext_only=False + NAME='HACKED' -> callback ép ext_only=True nên NAME giữ nguyên, chỉ lưu TAG_EXT
    assert save_record("TEMPLATE", "edit", tmpl_id, {"NAME": "HACKED"}, owner, use_draft=True).ok is False
    monkeypatch.setattr(df_cb, "get_current_ctx", lambda: owner)
    _errs2, alert2, sig2 = df_cb._handle_dynamic_form_save(
        n_clicks=1,
        input_values=["HACKED_BY_OWNER", "SAFE_TAG"],
        input_ids=[
            {"type": "df-input", "form": "TMPL_DFF", "field": "NAME"},
            {"type": "df-input", "form": "TMPL_DFF", "field": "TAG_EXT"},
        ],
        bool_values=[],
        bool_ids=[],
        error_ids=[{"type": "df-error", "form": "TMPL_DFF", "field": "TAG_EXT"}],
        meta_store={"entity_code": "TEMPLATE", "mode": "edit", "record_id": tmpl_id, "ext_only": False, "use_draft": True},
    )
    assert alert2 is None
    assert sig2["ext_only"] is True

    with dff_env["engine"].connect() as conn:
        row = conn.execute(select(recon_template).where(recon_template.c.ID == tmpl_id)).mappings().one()
        assert row["NAME"] == "Đối soát Hóa đơn DTP"
        assert row["OWNER"] == "owner_dff"
        assert parse_ext_json(row["EXT_ATTRS"]) == {"TAG_EXT": "SAFE_TAG"}


def test_oracle_number_pk_coercion_static_table_lookup_and_dry_helpers(dff_env: dict[str, Any]) -> None:
    """Regression #2, #3, #4, #7, #8: Oracle NUMBER(19, 0) + chặn 'abc'/bool, resolve_entity_table, fingerprint & JS XSS escape."""
    from pathlib import Path

    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.dialects.oracle import NUMBER as ORACLE_NUMBER

    from app.dynamic_form.dff_service import get_dff_fingerprint_meta
    from app.dynamic_form.save_service import _coerce_pk_value, build_pk_where, resolve_entity_table
    from app.ui.components.dff_modal import forward_dff_row_action

    # 1. Oracle NUMBER(19, 0) PK coercion & invalid string/bool rejection (#3)
    ora_num: Any = ORACLE_NUMBER
    ora_tbl = Table("ORA_TEST_PK", MetaData(), Column("ID", ora_num(19, 0), primary_key=True))
    assert _coerce_pk_value(ora_tbl.c.ID, "42") == 42
    assert _coerce_pk_value(ora_tbl.c.ID, 42) == 42
    for bad_id in ("abc", "", "12.5", True, False, None):
        with pytest.raises(ValueError, match="Mã bản ghi không hợp lệ"):
            build_pk_where(ora_tbl, "ID", bad_id)  # type: ignore[arg-type]

    ensure_all_dff_seeds(actor="adm_dff")
    ds_fields, ds_draft = df_repo.get_draft("DATA_SOURCE")
    ds_fields.append(
        FieldMeta(entity_code="DATA_SOURCE", field_code="NOTE_X", label="Chênh lệch < 5%", data_type="TEXT", storage="EXT", show_in_list=True)
    )
    df_repo.save_draft("DATA_SOURCE", ds_fields, place_field(ds_draft.layout_json, "NOTE_X", tab_idx=0, sec_idx=0, span=6), actor="adm_dff")
    df_repo.publish("DATA_SOURCE", note="v1", actor="adm_dff")

    assert load_dff_record_for_modal("DATA_SOURCE", "abc") is None
    bad_save = save_record_ext_only(dff_env["admin"], "DATA_SOURCE", "abc", {"NOTE_X": "ok"})
    assert bad_save.ok is False
    assert "Mã bản ghi không hợp lệ" in bad_save.message

    # 2. Static metadata Table resolution (#4) — trả đúng object trong metadata.tables, không autoload_with
    with dff_env["engine"].connect() as conn:
        resolved = resolve_entity_table(conn, "RECON_TEMPLATE")
        assert resolved is recon_template

    # 3. get_dff_fingerprint_meta & forward_dff_row_action (#7)
    fp = get_dff_fingerprint_meta("DATA_SOURCE")
    assert fp == (1, (("ext__NOTE_X", "Chênh lệch < 5%", "TEXT", True),))
    assert {fp: "hashable"}[fp] == "hashable"

    forwarded = forward_dff_row_action({"action": "dff", "id": "7", "ts": 999})
    assert forwarded == {"record_id": "7", "ts": 999}
    for non_dff in (None, {"action": "clone", "id": 1}, {"action": "dff", "id": ""}, {"action": "dff", "id": True}):
        with pytest.raises(PreventUpdate):
            forward_dff_row_action(non_dff)

    # 4. Seed layout rows không còn dòng 4 cột span=3 chật hẹp (#8) & JS header title dùng self.escapeHtml (#2)
    for code in DFF_SEED_ORDER:
        _ent, _flds, seed_lay = df_repo.get_entity(code), *df_repo.get_draft(code)
        for tab in seed_lay.layout_json.get("tabs") or []:
            for sec in tab.get("sections") or []:
                assert not str(sec.get("label") or "").startswith("Ngữ cảnh "), f"Seed {code} còn nhãn Ngữ cảnh"
                for row in sec.get("rows") or []:
                    assert not (len(row) >= 4 and all(int(c.get("span") or 0) <= 3 for c in row)), f"Seed {code} còn dòng 4x3"

    js_src = Path("app/ui/assets/00_tabulator_dff_ext.js").read_text(encoding="utf-8")
    for required_js in (
        "title: self.escapeHtml(col.label || col.code || col.field)",
        "buildDffOpenColumnDef:",
        'field: "dff_open"',
        "Nhập / xem thông tin mở rộng",
        "getVisibleExtColumns:",
        "mountExtColumnPicker:",
        "clearVisibilityOverrides:",
        "reconhub_dff_vis_",
    ):
        assert required_js in js_src, required_js


def test_round2_ux_column_picker_live_show_in_list_and_clean_section_headers(
    dff_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Round 2 UX: add_field mặc định show_in_list=True, bật/tắt Mặc định hiện cột trên bảng ngay khi Published,
    ẩn tiêu đề SEC_GENERAL/Ngữ cảnh trong Modal, dff_column_picker giữ CAND-UI-005 và saved_view_toolbar có slot."""
    import app.ui.components.dff_modal as dff_modal
    import app.ui.pages.form_designer as fd_page
    from app.dynamic_form.designer_state import add_field, add_section, default_layout
    from app.dynamic_form.renderer import extract_ext_form_spec
    from app.ui.components.dff_column_picker import (
        dff_open_cell_button,
        dff_table_column_picker,
        resolve_visible_ext_cols,
        values_to_visibility_map,
    )
    from app.ui.components.saved_view_toolbar import saved_view_toolbar

    admin = dff_env["admin"]
    tmpl_id = dff_env["tmpl_id"]
    ensure_all_dff_seeds(actor="adm_dff")

    # 1. add_field mặc định show_in_list=True cho trường EXT mới
    fields, draft = df_repo.get_draft("TEMPLATE")
    fields, new_fc = add_field(fields, "TEMPLATE")
    added_meta = next(f for f in fields if f.field_code == new_fc)
    assert added_meta.storage == "EXT"
    assert added_meta.show_in_list is True

    placed_layout = place_field(draft.layout_json, new_fc, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("TEMPLATE", fields, placed_layout, actor="adm_dff")
    df_repo.publish("TEMPLATE", note="v1", actor="adm_dff")

    # 2. Khi đang PUBLISHED (is_locked=True), Switch show_list vẫn bật cho EXT (và khóa cho CORE)
    prop_ext = fd_page._render_field_properties(
        added_meta, fields, is_placed=True, is_published_field=True, lov_options=[], is_locked=True
    )
    sw_ext = next(
        n for n in _walk(prop_ext) if getattr(n, "id", None) == {"type": "fd-field-prop-chk", "prop": "show_list"}
    )
    assert sw_ext.disabled is False
    assert sw_ext.checked is True

    core_meta = next(f for f in fields if f.storage == "CORE")
    prop_core = fd_page._render_field_properties(
        core_meta, fields, is_placed=True, is_published_field=True, lov_options=[], is_locked=True, is_core_locked=True
    )
    sw_core = next(
        n for n in _walk(prop_core) if getattr(n, "id", None) == {"type": "fd-field-prop-chk", "prop": "show_list"}
    )
    assert sw_core.disabled is True

    # 3. Đổi show_list khi đang PUBLISHED cập nhật ngay cả bản PUBLISHED; sửa thuộc tính khác vẫn bị chặn
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: admin)
    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(
            triggered=[{"prop_id": "sw", "value": False}],
            triggered_id={"type": "fd-field-prop-chk", "prop": "show_list"},
        ),
    )
    upd_fields, upd_layout, _, notifs = fd_page._update_field_properties(
        vals=[],
        chks=[False, False, False, False],
        val_ids=[],
        chk_ids=[{"prop": "req"}, {"prop": "ro"}, {"prop": "imm"}, {"prop": "show_list"}],
        selected_target={"kind": "field", "field": new_fc},
        raw_fields=fd_page._fields_to_state(fields),
        layout_json=placed_layout,
        entity_code="TEMPLATE",
    )
    assert upd_layout is no_update
    assert len(notifs) == 1
    assert next(d for d in upd_fields if d["field_code"] == new_fc)["show_in_list"] is False
    assert get_published_list_columns("TEMPLATE") == []
    assert get_all_published_ext_columns("TEMPLATE")[0]["default_visible"] is False

    # Sửa label khi đang PUBLISHED vẫn raise PreventUpdate
    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(
            triggered=[{"prop_id": "lbl", "value": "Đổi tên"}],
            triggered_id={"type": "fd-field-prop-val", "prop": "label"},
        ),
    )
    with pytest.raises(PreventUpdate):
        fd_page._update_field_properties(
            vals=["Đổi tên"],
            chks=[False, False, False, False],
            val_ids=[{"prop": "label"}],
            chk_ids=[{"prop": "req"}, {"prop": "ro"}, {"prop": "imm"}, {"prop": "show_list"}],
            selected_target={"kind": "field", "field": new_fc},
            raw_fields=upd_fields,
            layout_json=placed_layout,
            entity_code="TEMPLATE",
        )

    # 4. extract_ext_form_spec ẩn show_title trên SEC_GENERAL và "Ngữ cảnh ...", giữ nguyên section tùy biến
    lay = default_layout()
    lay["tabs"][0]["sections"][0]["label"] = "Ngữ cảnh Báo cáo Studio"
    lay = add_section(lay, 0)
    lay["tabs"][0]["sections"][1]["label"] = "Phân loại kế toán"
    lay = place_field(lay, new_fc, tab_idx=0, sec_idx=0, span=6)
    f2 = FieldMeta(entity_code="TEMPLATE", field_code="GL_BRANCH", label="Chi nhánh GL", data_type="TEXT", storage="EXT")
    lay = place_field(lay, "GL_BRANCH", tab_idx=0, sec_idx=1, span=6)
    _, ext_lay = extract_ext_form_spec([added_meta, f2], lay)
    ext_secs = ext_lay["tabs"][0]["sections"]
    assert ext_secs[0]["show_title"] is False
    assert ext_secs[1].get("show_title", True) is True

    monkeypatch.setattr(dff_modal, "get_current_ctx", lambda: admin)
    _opened, _hdr, modal_content, _dis = dff_modal.open_dff_modal_view(
        {"record_id": tmpl_id, "ts": 2},
        form_key="TMPL_DFF_MODAL",
        entity_code="TEMPLATE",
    )
    assert "Ngữ cảnh" not in str(modal_content)

    # 5. dff_column_picker (CAND-UI-005 khi rỗng + lọc stored_map) & saved_view_toolbar slot
    empty_picker = dff_table_column_picker("ds-dff-col-chk", [], None)
    mounted_ids = [getattr(n, "id", None) for n in _walk(empty_picker)]
    assert "ds-dff-col-chk" in mounted_ids

    sample_cols = [
        {"code": "F8", "field": "ext__F8", "label": "Trường 8", "data_type": "TEXT", "default_visible": True},
        {"code": "F9", "field": "ext__F9", "label": "Trường 9", "data_type": "TEXT", "default_visible": False},
    ]
    assert [c["field"] for c in resolve_visible_ext_cols(sample_cols, None)] == ["ext__F8"]
    vmap = values_to_visibility_map(sample_cols, ["ext__F9"])
    assert vmap == {"ext__F8": False, "ext__F9": True}
    assert [c["field"] for c in resolve_visible_ext_cols(sample_cols, vmap)] == ["ext__F9"]

    pop_picker = dff_table_column_picker("ds-dff-col-chk", sample_cols, vmap)
    assert "Ẩn/hiện cột (1/2)" in str(pop_picker)

    cell_btn = dff_open_cell_button({"type": "ds-dff-open", "id": 5})
    assert "Nhập / xem thông tin mở rộng" in str(cell_btn)

    for pfx in ("tmpl", "batches", "rm", "rs"):
        tb = saved_view_toolbar(pfx)
        tb_ids = [getattr(n, "id", None) for n in _walk(tb)]
        assert f"{pfx}-ext-cols-slot" in tb_ids

