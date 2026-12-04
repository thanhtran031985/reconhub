"""Tests for Task 116: EXT_ATTRS migration, System LOVs, LOV seed, Hybrid Save, and /report-lovs Dynamic Form."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text

from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_lookup_code,
    recon_lookup_type,
    recon_rpt_lov_cache,
    recon_rpt_shared_lov,
    recon_user,
)
from app.schemas.errors import ErrorCode


def test_shared_lov_has_ext_attrs_column_in_metadata() -> None:
    """RECON_RPT_SHARED_LOV metadata must define nullable EXT_ATTRS column."""
    assert "EXT_ATTRS" in recon_rpt_shared_lov.c
    col = recon_rpt_shared_lov.c["EXT_ATTRS"]
    assert col.nullable is True


def test_shared_lov_ext_attrs_migration_upgrade_downgrade_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Migration 0024 adds EXT_ATTRS, is idempotent, and cleanly downgrades."""
    db_file = tmp_path / "shared_lov_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    get_settings.cache_clear()

    try:
        cfg = Config("alembic.ini")
        cfg.set_main_option("sqlalchemy.url", db_url)
        command.upgrade(cfg, "head")
        command.upgrade(cfg, "head")

        engine = create_engine(db_url)
        try:
            cols = {c["name"]: c for c in inspect(engine).get_columns("RECON_RPT_SHARED_LOV")}
            assert "EXT_ATTRS" in cols
            assert cols["EXT_ATTRS"]["nullable"] is True

            command.downgrade(cfg, "0023_dynamic_form")
            cols_after_down = {
                c["name"] for c in inspect(engine).get_columns("RECON_RPT_SHARED_LOV")
            }
            assert "EXT_ATTRS" not in cols_after_down

            # Re-upgrade after downgrade
            command.upgrade(cfg, "head")
            cols_reup = {c["name"] for c in inspect(engine).get_columns("RECON_RPT_SHARED_LOV")}
            assert "EXT_ATTRS" in cols_reup
        finally:
            engine.dispose()
    finally:
        get_settings.cache_clear()


@pytest.fixture()
def df_lov_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.dynamic_form import repository as df_repo
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    df_repo.clear_cache()
    db_file = tmp_path / "df_lov.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    src_file = tmp_path / "df_lov_src.db"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-df-lov-1234567890")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    src_engine = create_engine(f"sqlite:///{src_file.as_posix()}")
    with src_engine.begin() as sconn:
        sconn.execute(text("CREATE TABLE DIM_DEPT (CODE TEXT PRIMARY KEY, NAME TEXT NOT NULL)"))
        sconn.execute(text("INSERT INTO DIM_DEPT VALUES ('KT', 'Kế toán'), ('KD', 'Kinh doanh')"))
    src_engine.dispose()

    import app.services.data_source  # noqa: F401
    import app.services.lookup  # noqa: F401
    import app.services.report_source  # noqa: F401
    import app.services.shared_lov  # noqa: F401

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.services.data_source",
        "app.services.lookup",
        "app.services.report_source",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.upper(),
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="seed",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        ds_id = int(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="SRC_DEPT",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(src_file),
                    USERNAME="ro",
                    PASSWORD_ENC=encrypt_secret("secret"),
                    CALL_TIMEOUT_S=30,
                    MAX_ROWS=10000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            ).inserted_primary_key[0]
        )
        conn.execute(
            recon_lookup_type.insert().values(
                LOOKUP_TYPE="DEPT_TYPE",
                TYPE_NAME="Loại phòng ban",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )
        conn.execute(
            recon_lookup_code.insert().values(
                LOOKUP_TYPE="DEPT_TYPE",
                LOOKUP_CODE="CORE",
                MEANING="Khối chính",
                DISPLAY_ORDER=1,
                IS_DEFAULT="Y",
                IS_SYSTEM="N",
                IS_ACTIVE="Y",
            )
        )

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"]})
    clear_perm_cache()

    yield {
        "engine": engine,
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles={Role.ADMIN}),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles={Role.TEMPLATE_OWNER}),
        "viewer": Ctx(user_id=3, username="viewer", full_name="Viewer", roles={Role.VIEWER}),
        "ds_id": ds_id,
    }
    df_repo.clear_cache()
    engine.dispose()
    get_settings.cache_clear()


def test_system_lov_providers_and_lov_seed(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.lov_helper import (
        SYSTEM_LOV_CODES,
        list_active_lov_codes,
        resolve_lov_options_by_code,
    )
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.dynamic_form.validation import validate_config

    admin = df_lov_env["admin"]
    owner = df_lov_env["owner"]
    ds_id = str(df_lov_env["ds_id"])

    active_codes = list_active_lov_codes(owner)
    for sys_code in ("__SYS_LOV_TYPES__", "__SYS_DATA_SOURCES__", "__SYS_LOOKUP_TYPES__", "__SYS_YES_NO__"):
        assert sys_code in SYSTEM_LOV_CODES
        assert sys_code in active_codes

    for ctx in (admin, owner):
        types_opts = resolve_lov_options_by_code(ctx, "__SYS_LOV_TYPES__")
        assert {o["value"] for o in types_opts} == {"STATIC", "SQL", "LOOKUP"}

        ds_opts = resolve_lov_options_by_code(ctx, "__SYS_DATA_SOURCES__")
        assert any(o["value"] == ds_id and "SRC_DEPT" in o["label"] for o in ds_opts)

        lk_opts = resolve_lov_options_by_code(ctx, "__SYS_LOOKUP_TYPES__")
        assert any(o["value"] == "DEPT_TYPE" for o in lk_opts)

        yn_opts = resolve_lov_options_by_code(ctx, "__SYS_YES_NO__")
        assert {o["value"] for o in yn_opts} == {"Y", "N"}

    # Seed đầy đủ 11 trường CORE + visible_when, validate_config 0 lỗi 0 cảnh báo
    ensure_lov_entity_seed("admin")
    ent = df_repo.get_entity("LOV", use_cache=False)
    assert ent is not None
    fields, layout = df_repo.get_draft("LOV")
    by_code = {f.field_code: f for f in fields}
    expected_core = {
        "CODE",
        "NAME",
        "IS_ACTIVE",
        "DESCRIPTION",
        "LOV_TYPE",
        "STATIC_JSON",
        "DATA_SOURCE_ID",
        "CACHE_SECONDS",
        "MAX_ROWS",
        "SQL_TEXT",
        "LOOKUP_TYPE",
    }
    assert expected_core.issubset(by_code.keys())
    assert by_code["STATIC_JSON"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "STATIC"}
    assert by_code["DATA_SOURCE_ID"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "SQL"}
    assert by_code["CACHE_SECONDS"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "SQL"}
    assert by_code["MAX_ROWS"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "SQL"}
    assert by_code["SQL_TEXT"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "SQL"}
    assert by_code["LOOKUP_TYPE"].visible_when == {"field": "LOV_TYPE", "op": "eq", "value": "LOOKUP"}

    table_cols = {c["name"] for c in inspect(df_lov_env["engine"]).get_columns("RECON_RPT_SHARED_LOV")}
    val = validate_config(
        ent,
        fields,
        layout.layout_json,
        table_columns=table_cols,
        active_lov_codes=list_active_lov_codes(admin),
    )
    assert val["errors"] == []
    assert val["warnings"] == []

    # Nâng cấp draft cũ (thiếu 4 field) vẫn giữ nguyên field EXT của Admin
    subset_fields = [f for f in fields if f.field_code in {"CODE", "NAME", "LOV_TYPE"}]
    subset_fields.append(
        FieldMeta(entity_code="LOV", field_code="OWNER_DEPT", label="Phòng ban", data_type="TEXT", storage="EXT")
    )
    df_repo.save_draft(
        "LOV",
        subset_fields,
        {
            "tabs": [
                {
                    "code": "MAIN",
                    "label": "Chung",
                    "visible": True,
                    "sections": [
                        {
                            "code": "SEC_1",
                            "label": "Cấu hình",
                            "rows": [[{"f": "CODE", "span": 4}, {"f": "NAME", "span": 4}, {"f": "LOV_TYPE", "span": 4}], [{"f": "OWNER_DEPT", "span": 6}]],
                        }
                    ],
                }
            ]
        },
        actor="admin",
    )
    ensure_lov_entity_seed("admin")
    upgraded_fields, _ = df_repo.get_draft("LOV")
    upgraded_codes = {f.field_code for f in upgraded_fields}
    assert expected_core.issubset(upgraded_codes)
    assert "OWNER_DEPT" in upgraded_codes


def test_save_shared_lov_dynamic_hybrid_core_and_ext_and_sql_guard(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.services.shared_lov import save_shared_lov_dynamic, update_shared_lov

    owner = df_lov_env["owner"]
    ds_id = str(df_lov_env["ds_id"])
    engine = df_lov_env["engine"]

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban phụ trách",
            data_type="TEXT",
            storage="EXT",
            required=True,
        )
    )
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="SECRET_NOTE",
            label="Ghi chú Lookup",
            data_type="TEXT",
            storage="EXT",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "LOOKUP"},
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    layout_json = place_field(layout_json, "SECRET_NOTE", tab_idx=0, sec_idx=1, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="v1", actor="admin")

    # 1. Thiếu trường EXT bắt buộc OWNER_DEPT -> VALIDATION_ERROR + field_errors
    res_missing = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_STATIC_01",
            "NAME": "LOV Tĩnh",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Nhóm A\nB|Nhóm B",
        },
    )
    assert not res_missing.ok
    assert res_missing.code == ErrorCode.VALIDATION_ERROR
    assert "OWNER_DEPT" in (res_missing.details or {}).get("field_errors", {})

    # 2. Tạo STATIC thành công -> lưu CORE + EXT_ATTRS + RECON_AUDIT_LOG
    res_static = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_STATIC_01",
            "NAME": "LOV Tĩnh",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Nhóm A\nB|Nhóm B",
            "OWNER_DEPT": "KHOI_TC",
        },
    )
    assert res_static.ok, res_static.message
    assert res_static.data is not None
    assert res_static.data["lov_type"] == "STATIC"
    assert res_static.data["static_json"] == [{"value": "A", "label": "Nhóm A"}, {"value": "B", "label": "Nhóm B"}]
    assert res_static.data["ext_attrs"] == {"OWNER_DEPT": "KHOI_TC"}
    with engine.connect() as conn:
        audit_cnt = conn.execute(
            select(recon_audit_log.c.ID).where(recon_audit_log.c.ENTITY == "RECON_RPT_SHARED_LOV")
        ).all()
        assert len(audit_cnt) >= 1

    # 3. Chặn SQL DML qua sql_guard
    res_bad_sql = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_SQL_BAD",
            "NAME": "LOV SQL Lỗi",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "SQL",
            "DATA_SOURCE_ID": ds_id,
            "CACHE_SECONDS": 300,
            "MAX_ROWS": 500,
            "SQL_TEXT": "DELETE FROM DIM_DEPT",
            "OWNER_DEPT": "KHOI_TC",
        },
    )
    assert not res_bad_sql.ok
    assert res_bad_sql.code == ErrorCode.SQL_NOT_ALLOWED
    assert "SQL_TEXT" in (res_bad_sql.details or {}).get("field_errors", {})

    # 4. Tạo SQL hợp lệ, chèn cache giả, sửa SQL -> xóa cache + tăng ROW_VERSION
    res_sql = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_SQL_01",
            "NAME": "LOV Phòng ban",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "SQL",
            "DATA_SOURCE_ID": ds_id,
            "CACHE_SECONDS": 120,
            "MAX_ROWS": 1000,
            "SQL_TEXT": "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
            "OWNER_DEPT": "KHOI_CNTT",
        },
    )
    assert res_sql.ok, res_sql.message
    assert res_sql.data is not None
    sql_id = int(res_sql.data["id"])
    import hashlib

    base_hash = hashlib.sha256(
        f"{ds_id}|SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE".encode()
    ).hexdigest()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        conn.execute(
            recon_rpt_lov_cache.insert().values(
                CACHE_KEY=f"{base_hash}:abc",
                PAYLOAD_JSON=[{"value": "KT", "label": "Kế toán"}],
                EXPIRES_AT=now,
                CREATED_AT=now,
            )
        )
    res_sql_upd = save_shared_lov_dynamic(
        owner,
        mode="edit",
        lov_id=sql_id,
        row_version=int(res_sql.data["row_version"]),
        values={
            "CODE": "LOV_SQL_01",
            "NAME": "LOV Phòng ban v2",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "SQL",
            "DATA_SOURCE_ID": ds_id,
            "CACHE_SECONDS": 180,
            "MAX_ROWS": 2000,
            "SQL_TEXT": "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT",
            "OWNER_DEPT": "KHOI_CNTT_V2",
        },
    )
    assert res_sql_upd.ok, res_sql_upd.message
    assert res_sql_upd.data is not None
    assert res_sql_upd.data["row_version"] == 2
    assert res_sql_upd.data["ext_attrs"]["OWNER_DEPT"] == "KHOI_CNTT_V2"
    with engine.connect() as conn:
        rem_cache = conn.execute(select(recon_rpt_lov_cache.c.CACHE_KEY)).all()
        assert rem_cache == []

    # 5. Field ẩn (SECRET_NOTE khi đổi LOOKUP -> STATIC) không bị ghi đè mất giá trị cũ
    res_lk = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_LK_01",
            "NAME": "LOV Danh mục",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "LOOKUP",
            "LOOKUP_TYPE": "DEPT_TYPE",
            "OWNER_DEPT": "KHOI_VH",
            "SECRET_NOTE": "Giữ nguyên",
        },
    )
    assert res_lk.ok, res_lk.message
    assert res_lk.data is not None
    lk_id = int(res_lk.data["id"])
    assert res_lk.data["ext_attrs"]["SECRET_NOTE"] == "Giữ nguyên"

    res_lk_to_static = save_shared_lov_dynamic(
        owner,
        mode="edit",
        lov_id=lk_id,
        row_version=int(res_lk.data["row_version"]),
        values={
            "CODE": "LOV_LK_01",
            "NAME": "LOV Đã chuyển Static",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "X|Mục X",
            "OWNER_DEPT": "KHOI_VH",
            "SECRET_NOTE": "BỊ GHI ĐÈ NẾU LỖI",
        },
    )
    assert res_lk_to_static.ok, res_lk_to_static.message
    assert res_lk_to_static.data is not None
    assert res_lk_to_static.data["ext_attrs"]["SECRET_NOTE"] == "Giữ nguyên"

    # 6. Fallback update_shared_lov không làm mất EXT_ATTRS hiện có
    res_fallback = update_shared_lov(
        owner,
        lk_id,
        {
            "name": "LOV Fallback Update",
            "lov_type": "STATIC",
            "static_json": [{"value": "X", "label": "Mục X"}],
            "cache_seconds": 300,
            "max_rows": 5000,
            "is_active": True,
            "row_version": int(res_lk_to_static.data["row_version"]),
        },
    )
    assert res_fallback.ok, res_fallback.message
    assert res_fallback.data is not None
    assert json.loads(
        df_lov_env["engine"]
        .connect()
        .execute(select(recon_rpt_shared_lov.c.EXT_ATTRS).where(recon_rpt_shared_lov.c.ID == lk_id))
        .scalar_one()
    ) == {"OWNER_DEPT": "KHOI_VH", "SECRET_NOTE": "Giữ nguyên"}


def _collect_ids(node) -> list[str]:
    found: list[str] = []
    cid = getattr(node, "id", None)
    if isinstance(cid, str):
        found.append(cid)
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for ch in children:
            found.extend(_collect_ids(ch))
    elif children is not None:
        found.extend(_collect_ids(children))
    return found


def test_report_lovs_fallback_vs_published_dynamic_form_and_static_ids(df_lov_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from collections import Counter

    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    admin = df_lov_env["admin"]
    owner = df_lov_env["owner"]

    # 1. Fallback mode (LOV chưa publish): không có tab Thông tin mở rộng
    monkeypatch.setattr(page, "get_current_ctx", lambda: admin)
    fallback_tree = page.layout()
    fallback_str = str(fallback_tree)
    assert "rlov-code-input" in fallback_str
    assert "Thông tin mở rộng" not in fallback_str

    # 2. Publish LOV chỉ có CORE (0 trường EXT): vẫn không hiện tab Thông tin mở rộng
    ensure_lov_entity_seed("admin")
    df_repo.publish("LOV", note="v1-core-only", actor="admin")
    core_only_str = str(page.layout())
    assert "Thông tin mở rộng" not in core_only_str

    # 3. Chuyển về Draft, thêm field EXT OWNER_DEPT & SQL_NOTE rồi Publish v2
    df_repo.unpublish("LOV", actor="admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban phụ trách",
            data_type="TEXT",
            storage="EXT",
        )
    )
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="SQL_NOTE",
            label="Ghi chú SQL",
            data_type="TEXT",
            storage="EXT",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    layout_json = place_field(layout_json, "SQL_NOTE", tab_idx=0, sec_idx=1, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="v2-with-ext", actor="admin")

    # Admin thấy tab Thông tin mở rộng + link /form-designer (không còn chữ Thông tin mở rộng (DFF) hay badge v2), và form chuẩn Tab 1 giữ nguyên
    pub_admin_tree = page.layout()
    pub_admin_str = str(pub_admin_tree)
    assert "Thông tin mở rộng" in pub_admin_str
    assert "Thông tin mở rộng (DFF)" not in pub_admin_str
    assert "v2" not in pub_admin_str
    assert "/form-designer" in pub_admin_str
    assert "rh-hover-border-btn" in pub_admin_str
    assert "OWNER_DEPT" in pub_admin_str
    assert "rlov-code-input" in pub_admin_str
    assert "rlov-test-sql-btn" in pub_admin_str
    assert "rlov-test-sql-result" in pub_admin_str

    # Template Owner (không phải Admin) thấy tab Thông tin mở rộng nhưng không thấy link /form-designer
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)
    pub_owner_str = str(page.layout())
    assert "Thông tin mở rộng" in pub_owner_str
    assert "/form-designer" not in pub_owner_str

    # Guard CAND-UI-005: mọi static string Input/State ID của report_lovs đều có mặt đúng 1 lần ở cả 2 chế độ
    from app.ui.app import create_app

    dash_app = create_app()
    static_cb_ids: set[str] = set()
    for cb_spec in dash_app.callback_map.values():
        for key in ("inputs", "state"):
            for item in cb_spec.get(key, []):
                cid = item.get("id")
                if isinstance(cid, str) and cid.startswith("rlov-"):
                    static_cb_ids.add(cid)

    for mode_name, tree in (("fallback", fallback_tree), ("published", pub_admin_tree)):
        id_counts = Counter(_collect_ids(tree))
        for cid in static_cb_ids:
            assert id_counts[cid] == 1, f"[{mode_name}] Static ID '{cid}' xuất hiện {id_counts[cid]} lần"


def test_report_lovs_dynamic_form_callbacks_sql_test_and_save(df_lov_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import dash

    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    owner = df_lov_env["owner"]
    ds_id = str(df_lov_env["ds_id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban phụ trách",
            data_type="TEXT",
            storage="EXT",
            required=True,
        )
    )
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="SQL_NOTE",
            label="Ghi chú SQL",
            data_type="TEXT",
            storage="EXT",
            visible_when={"field": "LOV_TYPE", "op": "eq", "value": "SQL"},
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    layout_json = place_field(layout_json, "SQL_NOTE", tab_idx=0, sec_idx=1, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="v1", actor="admin")

    # 1. Test SQL trực tiếp từ form chuẩn Tab 1
    preview_ui, notifs = page.handle_lov_sql_test(
        1,
        ds_id,
        "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
    )
    assert "Kế toán" in str(preview_ui)
    assert notifs

    # 2. Rule ngữ cảnh: đổi LOV_TYPE -> STATIC làm ẩn SQL_NOTE trong Tab EXT
    styles, metas = page.handle_sync_ext_context_rules(
        "STATIC",
        True,
        wrap_ids=[
            {"type": "df-wrap", "form": "RLOV_DF", "field": "OWNER_DEPT"},
            {"type": "df-wrap", "form": "RLOV_DF", "field": "SQL_NOTE"},
        ],
        meta_list=[{"entity_code": "LOV", "form_key": "RLOV_DF", "context_values": {}}],
        df_input_values=["KHOI_CB", ""],
        df_input_ids=[
            {"type": "df-input", "form": "RLOV_DF", "field": "OWNER_DEPT"},
            {"type": "df-input", "form": "RLOV_DF", "field": "SQL_NOTE"},
        ],
        df_bool_values=[],
        df_bool_ids=[],
    )
    assert styles == [{}, {"display": "none"}]
    assert metas[0]["context_values"]["LOV_TYPE"] == "STATIC"

    # 3. Lưu thiếu OWNER_DEPT -> trả inline df-error + tự chuyển sang tab "ext" + không phát df-saved-signal
    err_ids = [
        {"type": "df-error", "form": "RLOV_DF", "field": "OWNER_DEPT"},
        {"type": "df-error", "form": "RLOV_DF", "field": "SQL_NOTE"},
    ]
    st, _m, _d, _notifs_err, err_children, sig_err, next_tab = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_CB_01",
        "LOV Callback",
        "Mô tả",
        "SQL",
        ds_id,
        "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
        None,
        None,
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=["", "Ghi chú ban đầu"],
        df_input_ids=[
            {"type": "df-input", "form": "RLOV_DF", "field": "OWNER_DEPT"},
            {"type": "df-input", "form": "RLOV_DF", "field": "SQL_NOTE"},
        ],
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=err_ids,
        active_tab="config",
    )
    assert st is dash.no_update
    assert err_children[0] != ""
    assert sig_err is dash.no_update
    assert next_tab == "ext"

    # 4. Lưu đủ CORE + EXT -> thành công, detail render lại chứa KHOI_CB, phát df-saved-signal
    new_st, master_ui, detail_ui, _notifs_ok, _err_out, sig_ok, _tab_ok = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_CB_01",
        "LOV Callback",
        "Mô tả",
        "SQL",
        ds_id,
        "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT ORDER BY CODE",
        None,
        None,
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=["KHOI_CB", "Ghi chú SQL"],
        df_input_ids=[
            {"type": "df-input", "form": "RLOV_DF", "field": "OWNER_DEPT"},
            {"type": "df-input", "form": "RLOV_DF", "field": "SQL_NOTE"},
        ],
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=err_ids,
        active_tab="ext",
    )
    assert new_st["mode"] == "edit"
    assert new_st["selected_id"] is not None
    assert "LOV_CB_01" in str(master_ui)
    assert "KHOI_CB" in str(detail_ui)
    assert isinstance(sig_ok, dict) and sig_ok.get("entity_code") == "LOV"


def test_validate_config_rejects_ext_collision_column_name_and_fake_sys_lov() -> None:
    from app.dynamic_form.models import EntityMeta, FieldMeta
    from app.dynamic_form.validation import validate_config

    ent = EntityMeta(
        entity_code="LOV",
        entity_name="Thư viện LOV",
        table_name="RECON_RPT_SHARED_LOV",
        pk_column="ID",
        ext_column="EXT_ATTRS",
    )
    table_cols = {"ID", "CODE", "NAME", "DESCRIPTION", "IS_ACTIVE", "LOV_TYPE", "EXT_ATTRS"}
    fields = [
        FieldMeta(
            entity_code="LOV",
            field_code="DESCRIPTION",
            label="Mô tả",
            data_type="TEXT",
            storage="EXT",
            column_name=None,
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="CODE",
            label="Mã",
            data_type="TEXT",
            storage="EXT",
            column_name="CODE",
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="CUSTOM_WITH_COL",
            label="Custom có column_name",
            data_type="TEXT",
            storage="EXT",
            column_name="SOME_COL",
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="FAKE_LOV_F",
            label="LOV giả",
            data_type="LOV",
            storage="EXT",
            lov_code="__SYS_FAKE__",
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="FAKE_MLOV_F",
            label="Multi LOV giả",
            data_type="MULTI_LOV",
            storage="EXT",
            lov_code="__SYS_FAKE_MULTI__",
        ),
        FieldMeta(
            entity_code="LOV",
            field_code="VALID_SYS_F",
            label="LOV hệ thống hợp lệ",
            data_type="LOV",
            storage="EXT",
            lov_code="__SYS_YES_NO__",
        ),
    ]
    layout = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Chung",
                "sections": [
                    {
                        "code": "SEC_1",
                        "label": "Chính",
                        "rows": [
                            [{"f": "DESCRIPTION", "span": 6}, {"f": "CODE", "span": 6}],
                            [{"f": "CUSTOM_WITH_COL", "span": 6}, {"f": "FAKE_LOV_F", "span": 6}],
                            [{"f": "FAKE_MLOV_F", "span": 6}, {"f": "VALID_SYS_F", "span": 6}],
                        ],
                    }
                ],
            }
        ]
    }
    res = validate_config(
        ent,
        fields,
        layout,
        table_columns=table_cols,
        active_lov_codes={"__SYS_YES_NO__", "__SYS_LOV_TYPES__"},
    )
    errs = res["errors"]
    err_pairs = {(e["code"], e["field_code"]) for e in errs}
    assert ("EXT_COLUMN_COLLISION", "DESCRIPTION") in err_pairs
    assert ("EXT_COLUMN_COLLISION", "CODE") in err_pairs
    assert ("EXT_HAS_COLUMN_NAME", "CODE") in err_pairs
    assert ("EXT_HAS_COLUMN_NAME", "CUSTOM_WITH_COL") in err_pairs
    assert ("EXT_COLUMN_COLLISION", "CUSTOM_WITH_COL") not in err_pairs
    assert ("LOV_INACTIVE", "FAKE_LOV_F") in err_pairs
    assert ("LOV_INACTIVE", "FAKE_MLOV_F") in err_pairs
    assert ("LOV_INACTIVE", "VALID_SYS_F") not in err_pairs


def test_ensure_lov_entity_seed_repairs_corrupted_draft_keeps_ext_and_published_none(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field, placed_field_codes
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")

    corrupted: list[FieldMeta] = []
    for f in fields:
        if f.field_code == "DESCRIPTION":
            corrupted.append(
                FieldMeta(
                    entity_code="LOV",
                    field_code="DESCRIPTION",
                    label="Mô tả bị lệch",
                    data_type="TEXT",
                    storage="EXT",
                    column_name=None,
                    required=True,
                )
            )
        else:
            corrupted.append(f)

    corrupted.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban",
            data_type="TEXT",
            storage="EXT",
            required=True,
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", corrupted, layout_json, actor="admin")
    assert df_repo.get_published("LOV") is None

    ensure_lov_entity_seed("admin")

    assert df_repo.get_published("LOV") is None
    repaired_fields, repaired_layout = df_repo.get_draft("LOV")
    by_code = {f.field_code: f for f in repaired_fields}

    desc_f = by_code["DESCRIPTION"]
    assert desc_f.storage == "CORE"
    assert desc_f.column_name == "DESCRIPTION"
    assert desc_f.data_type == "TEXTAREA"
    assert desc_f.required is False
    assert desc_f.validation_json == {"max_len": 1000}

    assert "OWNER_DEPT" in by_code
    assert by_code["OWNER_DEPT"].storage == "EXT"
    assert by_code["OWNER_DEPT"].required is True
    assert "OWNER_DEPT" in placed_field_codes(repaired_layout.layout_json)


def test_extract_ext_form_spec_and_build_ext_form_exclude_core_even_if_stale_published(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.renderer import build_ext_form, extract_ext_form_spec
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.services.shared_lov import SHARED_LOV_CORE_COLUMNS

    admin = df_lov_env["admin"]
    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")

    # Giả lập snapshot PUBLISHED cũ bị lỗi: DESCRIPTION và CODE mang storage="EXT"
    stale_fields: list[FieldMeta] = []
    for f in fields:
        if f.field_code == "DESCRIPTION":
            stale_fields.append(
                FieldMeta(
                    entity_code="LOV",
                    field_code="DESCRIPTION",
                    label="Mô tả lỗi",
                    data_type="TEXT",
                    storage="EXT",
                    column_name=None,
                    required=True,
                )
            )
        elif f.field_code == "CODE":
            stale_fields.append(
                FieldMeta(
                    entity_code="LOV",
                    field_code="CODE",
                    label="Mã lỗi",
                    data_type="TEXT",
                    storage="EXT",
                    column_name="CODE",
                    required=True,
                )
            )
        else:
            stale_fields.append(f)

    df_repo.save_draft("LOV", stale_fields, draft_layout.layout_json, actor="admin")
    df_repo.publish("LOV", note="stale-core-as-ext", actor="admin")

    pub_pair = df_repo.get_published("LOV")
    assert pub_pair is not None
    ext_only, ext_layout = extract_ext_form_spec(
        pub_pair[0],
        pub_pair[1].layout_json,
        core_columns=set(SHARED_LOV_CORE_COLUMNS),
    )
    assert ext_only == []
    assert ext_layout == {"tabs": []}
    assert build_ext_form("LOV", "new", None, admin, form_key="RLOV_DF") is None

    # Khi có 1 field EXT thật cùng tồn tại với snapshot stale -> chỉ giữ field EXT thật
    df_repo.unpublish("LOV", actor="admin")
    stale_fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban phụ trách",
            data_type="TEXT",
            storage="EXT",
        )
    )
    layout_with_ext = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", stale_fields, layout_with_ext, actor="admin")
    df_repo.publish("LOV", note="stale-with-real-ext", actor="admin")

    pub_pair2 = df_repo.get_published("LOV")
    assert pub_pair2 is not None
    ext_only2, _ = extract_ext_form_spec(
        pub_pair2[0],
        pub_pair2[1].layout_json,
        core_columns=set(SHARED_LOV_CORE_COLUMNS),
    )
    assert [f.field_code for f in ext_only2] == ["OWNER_DEPT"]

    built = build_ext_form("LOV", "new", None, admin, form_key="RLOV_DF")
    assert built is not None
    comp_str = str(built[0])
    assert "OWNER_DEPT" in comp_str
    assert '"field": "DESCRIPTION"' not in comp_str
    assert '"field": "CODE"' not in comp_str


def test_handle_lov_save_enforces_required_ext_even_when_ids_empty(df_lov_env, monkeypatch: pytest.MonkeyPatch) -> None:
    import dash

    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    owner = df_lov_env["owner"]
    engine = df_lov_env["engine"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban bắt buộc",
            data_type="TEXT",
            storage="EXT",
            required=True,
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="req-ext", actor="admin")

    err_ids = [{"type": "df-error", "form": "RLOV_DF", "field": "OWNER_DEPT"}]
    st, _m, _d, notifs, err_children, sig, next_tab = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_BYPASS_01",
        "LOV Bypass Test",
        "Mô tả",
        "STATIC",
        None,
        None,
        None,
        "A|Mục A",
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=[],
        df_input_ids=[],
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=err_ids,
        active_tab="config",
    )
    assert st is dash.no_update
    assert sig is dash.no_update
    assert next_tab == "ext"
    assert "Phòng ban bắt buộc" in str(notifs)
    assert "bắt buộc" in str(err_children[0])

    with engine.connect() as conn:
        cnt = conn.execute(
            select(recon_rpt_shared_lov.c.ID).where(recon_rpt_shared_lov.c.CODE == "LOV_BYPASS_01")
        ).all()
        assert cnt == []


def test_core_context_11_fields_propagation_and_preserve_context_keys(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dash

    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    owner = df_lov_env["owner"]
    ds_id = str(df_lov_env["ds_id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.extend(
        [
            FieldMeta(
                entity_code="LOV",
                field_code="DS_EXTRA",
                label="Ghi chú Data Source",
                data_type="TEXT",
                storage="EXT",
                visible_when={"field": "DATA_SOURCE_ID", "op": "eq", "value": ds_id},
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="LK_EXTRA",
                label="Ghi chú Lookup Type",
                data_type="TEXT",
                storage="EXT",
                visible_when={"field": "LOOKUP_TYPE", "op": "eq", "value": "DEPT_TYPE"},
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="DESC_EXTRA",
                label="Ghi chú bổ sung khi có Mô tả",
                data_type="TEXT",
                storage="EXT",
                required=True,
                visible_when={"field": "DESCRIPTION", "op": "not_empty", "value": ""},
            ),
        ]
    )
    layout_json = place_field(draft_layout.layout_json, "DS_EXTRA", tab_idx=0, sec_idx=0, span=4)
    layout_json = place_field(layout_json, "LK_EXTRA", tab_idx=0, sec_idx=0, span=4)
    layout_json = place_field(layout_json, "DESC_EXTRA", tab_idx=0, sec_idx=0, span=4)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="ctx-11", actor="admin")

    # 1. render_lov_detail_panel truyền đủ 11 khóa CORE vào df-meta context_values
    panel = page.render_lov_detail_panel(
        owner,
        {
            "code": "LOV_CTX",
            "name": "LOV Context",
            "description": "Có mô tả",
            "lov_type": "SQL",
            "data_source_id": int(ds_id),
            "lookup_type": "DEPT_TYPE",
            "cache_seconds": 120,
            "max_rows": 999,
            "is_active": True,
        },
        mode="create",
    )
    panel_str = str(panel)
    for core_key in (
        "CODE",
        "NAME",
        "DESCRIPTION",
        "IS_ACTIVE",
        "LOV_TYPE",
        "DATA_SOURCE_ID",
        "LOOKUP_TYPE",
        "CACHE_SECONDS",
        "MAX_ROWS",
        "STATIC_JSON",
        "SQL_TEXT",
    ):
        assert f"'{core_key}'" in panel_str or f'"{core_key}"' in panel_str

    # 2. handle_sync_ext_context_rules giữ nguyên CODE/NAME/other keys trong context_values khi không truyền optional args
    wrap_ids = [
        {"type": "df-wrap", "form": "RLOV_DF", "field": "DS_EXTRA"},
        {"type": "df-wrap", "form": "RLOV_DF", "field": "LK_EXTRA"},
        {"type": "df-wrap", "form": "RLOV_DF", "field": "DESC_EXTRA"},
    ]
    init_meta = [
        {
            "entity_code": "LOV",
            "form_key": "RLOV_DF",
            "context_values": {
                "CODE": "KEEP_CODE",
                "NAME": "Giữ tên",
                "DESCRIPTION": "Giữ mô tả",
                "DATA_SOURCE_ID": ds_id,
                "LOOKUP_TYPE": "DEPT_TYPE",
            },
        }
    ]
    styles_keep, metas_keep = page.handle_sync_ext_context_rules(
        "SQL",
        True,
        wrap_ids=wrap_ids,
        meta_list=init_meta,
        df_input_values=["", "", ""],
        df_input_ids=[
            {"type": "df-input", "form": "RLOV_DF", "field": "DS_EXTRA"},
            {"type": "df-input", "form": "RLOV_DF", "field": "LK_EXTRA"},
            {"type": "df-input", "form": "RLOV_DF", "field": "DESC_EXTRA"},
        ],
        df_bool_values=[],
        df_bool_ids=[],
    )
    assert styles_keep == [{}, {}, {}]
    kept_ctx = metas_keep[0]["context_values"]
    assert kept_ctx["CODE"] == "KEEP_CODE"
    assert kept_ctx["NAME"] == "Giữ tên"
    assert kept_ctx["DESCRIPTION"] == "Giữ mô tả"
    assert kept_ctx["DATA_SOURCE_ID"] == ds_id
    assert kept_ctx["LOOKUP_TYPE"] == "DEPT_TYPE"
    assert kept_ctx["LOV_TYPE"] == "SQL"

    # Khi truyền trailing optional args rỗng -> cả 3 rule phụ thuộc DATA_SOURCE_ID / LOOKUP_TYPE / DESCRIPTION ẩn đi
    styles_hide, _ = page.handle_sync_ext_context_rules(
        "STATIC",
        True,
        wrap_ids=wrap_ids,
        meta_list=init_meta,
        df_input_values=["", "", ""],
        df_input_ids=[
            {"type": "df-input", "form": "RLOV_DF", "field": "DS_EXTRA"},
            {"type": "df-input", "form": "RLOV_DF", "field": "LK_EXTRA"},
            {"type": "df-input", "form": "RLOV_DF", "field": "DESC_EXTRA"},
        ],
        df_bool_values=[],
        df_bool_ids=[],
        description="",
        ds_val="",
        lookup_type="",
    )
    assert styles_hide == [{"display": "none"}, {"display": "none"}, {"display": "none"}]

    # 3. handle_lov_save truyền DESCRIPTION cho visible_when của DESC_EXTRA
    err_ids = [
        {"type": "df-error", "form": "RLOV_DF", "field": "DS_EXTRA"},
        {"type": "df-error", "form": "RLOV_DF", "field": "LK_EXTRA"},
        {"type": "df-error", "form": "RLOV_DF", "field": "DESC_EXTRA"},
    ]
    df_in_ids = [
        {"type": "df-input", "form": "RLOV_DF", "field": "DS_EXTRA"},
        {"type": "df-input", "form": "RLOV_DF", "field": "LK_EXTRA"},
        {"type": "df-input", "form": "RLOV_DF", "field": "DESC_EXTRA"},
    ]
    st_err, *_rest_err, err_out, _sig_err, next_tab_err = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_CTX_01",
        "LOV Context",
        "Mô tả khác rỗng",
        "STATIC",
        None,
        None,
        None,
        "A|Mục A",
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=["", "", ""],
        df_input_ids=df_in_ids,
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=err_ids,
        active_tab="config",
    )
    assert st_err is dash.no_update
    assert next_tab_err == "ext"
    assert err_out[2] != ""

    # Khi DESCRIPTION rỗng -> DESC_EXTRA ẩn -> lưu thành công và xóa sạch df-error
    st_ok, *_rest_ok, err_cleared, _sig_ok, _tab_ok = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_CTX_01",
        "LOV Context",
        "",
        "STATIC",
        None,
        None,
        None,
        "A|Mục A",
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=["", "", ""],
        df_input_ids=df_in_ids,
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=err_ids,
        active_tab="config",
    )
    assert st_ok["mode"] == "edit"
    assert err_cleared == ["", "", ""]


def test_empty_lov_option_set_rejects_invalid_values(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.save_service import save_record
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.services.shared_lov import (
        create_shared_lov,
        save_shared_lov_dynamic,
        validate_shared_lov_ext_fields,
    )

    admin = df_lov_env["admin"]
    owner = df_lov_env["owner"]
    ds_id = int(df_lov_env["ds_id"])

    # Tạo Shared LOV SQL hợp lệ nhưng trả 0 dòng
    empty_lov_res = create_shared_lov(
        owner,
        {
            "code": "LOV_EMPTY_SRC",
            "name": "LOV Rỗng",
            "lov_type": "SQL",
            "data_source_id": ds_id,
            "sql_text": "SELECT CODE AS VALUE, NAME AS LABEL FROM DIM_DEPT WHERE 1 = 0",
            "is_active": True,
        },
    )
    assert empty_lov_res.ok, empty_lov_res.message

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.extend(
        [
            FieldMeta(
                entity_code="LOV",
                field_code="EMPTY_PICK",
                label="Chọn đơn rỗng",
                data_type="LOV",
                storage="EXT",
                lov_code="LOV_EMPTY_SRC",
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="EMPTY_MULTI",
                label="Chọn nhiều rỗng",
                data_type="MULTI_LOV",
                storage="EXT",
                lov_code="LOV_EMPTY_SRC",
            ),
        ]
    )
    layout_json = place_field(draft_layout.layout_json, "EMPTY_PICK", tab_idx=0, sec_idx=0, span=6)
    layout_json = place_field(layout_json, "EMPTY_MULTI", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="empty-lov-check", actor="admin")

    res_single = validate_shared_lov_ext_fields(
        owner,
        mode="new",
        raw_ext_values={"EMPTY_PICK": "INVALID_VAL"},
    )
    assert not res_single.ok
    assert res_single.code == ErrorCode.VALIDATION_ERROR
    assert "EMPTY_PICK" in (res_single.details or {}).get("field_errors", {})

    res_multi = validate_shared_lov_ext_fields(
        owner,
        mode="new",
        raw_ext_values={"EMPTY_MULTI": ["INVALID_VAL"]},
    )
    assert not res_multi.ok
    assert res_multi.code == ErrorCode.VALIDATION_ERROR
    assert "EMPTY_MULTI" in (res_multi.details or {}).get("field_errors", {})

    res_dyn = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_BAD_EXT_OPT",
            "NAME": "LOV Bad Ext Option",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Mục A",
            "EMPTY_PICK": "INVALID_VAL",
        },
    )
    assert not res_dyn.ok
    assert res_dyn.code == ErrorCode.VALIDATION_ERROR
    assert "EMPTY_PICK" in (res_dyn.details or {}).get("field_errors", {})

    res_save_rec = save_record(
        "LOV",
        "new",
        None,
        {
            "CODE": "LOV_SAVE_REC_BAD",
            "NAME": "LOV Save Record Bad",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Mục A",
            "EMPTY_PICK": "INVALID_VAL",
            "EMPTY_MULTI": ["INVALID_VAL"],
        },
        admin,
    )
    assert not res_save_rec.ok
    assert "EMPTY_PICK" in res_save_rec.errors
    assert "EMPTY_MULTI" in res_save_rec.errors


def test_locked_ext_fields_preserve_existing_ext_during_rule_evaluation(df_lov_env) -> None:
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.save_service import save_record
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.services.shared_lov import (
        save_shared_lov_dynamic,
        validate_shared_lov_ext_fields,
    )

    admin = df_lov_env["admin"]
    owner = df_lov_env["owner"]
    engine = df_lov_env["engine"]

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.extend(
        [
            FieldMeta(
                entity_code="LOV",
                field_code="TIER",
                label="Phân hạng cố định",
                data_type="TEXT",
                storage="EXT",
                immutable_on_edit=True,
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="RO_FLAG",
                label="Cờ chỉ đọc",
                data_type="TEXT",
                storage="EXT",
                readonly=True,
                default_value="LOCKED",
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="TIER_NOTE",
                label="Ghi chú Gold",
                data_type="TEXT",
                storage="EXT",
                required=True,
                visible_when={"field": "TIER", "op": "eq", "value": "GOLD"},
            ),
            FieldMeta(
                entity_code="LOV",
                field_code="RO_NOTE",
                label="Ghi chú Locked",
                data_type="TEXT",
                storage="EXT",
                required=True,
                visible_when={"field": "RO_FLAG", "op": "eq", "value": "LOCKED"},
            ),
        ]
    )
    layout_json = draft_layout.layout_json
    for fc in ("TIER", "RO_FLAG", "TIER_NOTE", "RO_NOTE"):
        layout_json = place_field(layout_json, fc, tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="locked-ext-rules", actor="admin")

    created = save_shared_lov_dynamic(
        owner,
        mode="new",
        values={
            "CODE": "LOV_LOCKED_EXT",
            "NAME": "LOV Locked Ext",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Mục A",
            "TIER": "GOLD",
            "TIER_NOTE": "Ghi chú ban đầu",
            "RO_NOTE": "Ghi chú RO ban đầu",
        },
    )
    assert created.ok, created.message
    assert created.data is not None
    lid = int(created.data["id"])
    # Đảm bảo RO_FLAG="LOCKED" có trong EXT_ATTRS hiện có của bản ghi
    with engine.begin() as conn:
        conn.execute(
            recon_rpt_shared_lov.update()
            .where(recon_rpt_shared_lov.c.ID == lid)
            .values(
                EXT_ATTRS=json.dumps(
                    {
                        "TIER": "GOLD",
                        "RO_FLAG": "LOCKED",
                        "TIER_NOTE": "Ghi chú ban đầu",
                        "RO_NOTE": "Ghi chú RO ban đầu",
                    },
                    ensure_ascii=False,
                )
            )
        )

    # Giả mạo client gửi TIER="SILVER" & RO_FLAG="OPEN" để cố ẩn TIER_NOTE & RO_NOTE
    res_ext_val = validate_shared_lov_ext_fields(
        owner,
        mode="edit",
        lov_id=lid,
        raw_ext_values={"TIER": "SILVER", "RO_FLAG": "OPEN", "TIER_NOTE": "", "RO_NOTE": ""},
    )
    assert not res_ext_val.ok
    f_errs = (res_ext_val.details or {}).get("field_errors", {})
    assert "TIER_NOTE" in f_errs
    assert "RO_NOTE" in f_errs

    res_dyn_edit = save_shared_lov_dynamic(
        owner,
        mode="edit",
        lov_id=lid,
        row_version=int(created.data["row_version"]),
        values={
            "CODE": "LOV_LOCKED_EXT",
            "NAME": "LOV Locked Ext",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Mục A",
            "TIER": "SILVER",
            "RO_FLAG": "OPEN",
            "TIER_NOTE": "",
            "RO_NOTE": "",
        },
    )
    assert not res_dyn_edit.ok
    dyn_errs = (res_dyn_edit.details or {}).get("field_errors", {})
    assert "TIER_NOTE" in dyn_errs
    assert "RO_NOTE" in dyn_errs

    res_save_rec = save_record(
        "LOV",
        "edit",
        lid,
        {
            "CODE": "LOV_LOCKED_EXT",
            "NAME": "LOV Locked Ext",
            "IS_ACTIVE": "Y",
            "LOV_TYPE": "STATIC",
            "STATIC_JSON": "A|Mục A",
            "TIER": "SILVER",
            "RO_FLAG": "OPEN",
            "TIER_NOTE": "",
            "RO_NOTE": "",
        },
        admin,
    )
    assert not res_save_rec.ok
    assert "TIER_NOTE" in res_save_rec.errors
    assert "RO_NOTE" in res_save_rec.errors

    # Cập nhật hợp lệ: TIER vẫn giữ nguyên "GOLD" trong EXT_ATTRS
    res_ok = validate_shared_lov_ext_fields(
        owner,
        mode="edit",
        lov_id=lid,
        raw_ext_values={
            "TIER": "SILVER",
            "RO_FLAG": "OPEN",
            "TIER_NOTE": "Đã cập nhật Gold",
            "RO_NOTE": "Đã cập nhật RO",
        },
    )
    assert res_ok.ok, res_ok.message
    assert res_ok.data == {
        "TIER": "GOLD",
        "RO_FLAG": "LOCKED",
        "TIER_NOTE": "Đã cập nhật Gold",
        "RO_NOTE": "Đã cập nhật RO",
    }


def test_form_designer_rbac_rejects_non_admin_across_all_callbacks(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from dash import no_update
    from dash.exceptions import PreventUpdate

    import app.ui.pages.form_designer as fd_page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    raw_fields = fd_page._fields_to_state(fields)
    layout_json = draft_layout.layout_json

    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id="fd-add-ent-btn",
            triggered=[{"prop_id": "fd-add-ent-btn.n_clicks", "value": 1}],
            inputs_list=[],
        ),
    )

    for bad_ctx in (None, df_lov_env["viewer"], df_lov_env["owner"]):
        monkeypatch.setattr(fd_page, "get_current_ctx", lambda c=bad_ctx: c)

        with pytest.raises(PreventUpdate):
            fd_page._open_entity_modal(1, [])
        with pytest.raises(PreventUpdate):
            fd_page._autofill_entity_pk("RECON_RPT_SHARED_LOV", "new")
        with pytest.raises(PreventUpdate):
            fd_page._handle_master_entity_actions(
                1,
                None,
                [],
                "FAKE_ENT",
                "Fake",
                "RECON_RPT_SHARED_LOV",
                "ID",
                "EXT_ATTRS",
                "",
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._render_designer_views(raw_fields, layout_json, 0, None, "", "all", False, "LOV")
        with pytest.raises(PreventUpdate):
            fd_page._render_prop_panel({"kind": "field", "field": "CODE"}, 0, False, raw_fields, layout_json, "LOV")
        with pytest.raises(PreventUpdate):
            fd_page._handle_span_select_change(
                ["12"],
                [{"type": "fd-span-select", "field": "CODE"}],
                raw_fields,
                layout_json,
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._handle_canvas_and_layout_actions(
                1,
                [],
                [],
                [],
                [],
                [],
                [],
                None,
                raw_fields,
                layout_json,
                {"kind": "field", "field": "CODE"},
                0,
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._update_tab_properties(
                ["Hack"],
                [True],
                [{"prop": "label"}],
                [{"prop": "visible"}],
                0,
                raw_fields,
                layout_json,
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._update_section_properties(
                ["Hack"],
                [True],
                [{"prop": "label"}],
                [{"prop": "bordered"}],
                {"kind": "section", "sec": 0},
                0,
                raw_fields,
                layout_json,
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._update_field_properties(
                ["Hack"],
                [False],
                [{"prop": "label"}],
                [{"prop": "req"}],
                {"kind": "field", "field": "CODE"},
                raw_fields,
                layout_json,
                "LOV",
            )
        with pytest.raises(PreventUpdate):
            fd_page._open_preview_modal(1, "LOV", raw_fields, layout_json)
        with pytest.raises(PreventUpdate):
            fd_page._run_dry_run_preview(1, [], [], [], [], "LOV")
        with pytest.raises(PreventUpdate):
            fd_page._open_json_modal(1, "LOV", raw_fields, layout_json)
        with pytest.raises(PreventUpdate):
            fd_page._open_versions_modal(1, "LOV")

        monkeypatch.setattr(
            fd_page,
            "dash_ctx",
            SimpleNamespace(
                triggered_id="fd-publish-btn",
                triggered=[{"prop_id": "fd-publish-btn.n_clicks", "value": 1}],
                inputs_list=[],
            ),
        )
        u_dis, p_dis, af_dis, m_out, notifs = fd_page._handle_publish_toggle(1, None, "LOV", raw_fields, layout_json)
        assert u_dis is no_update and p_dis is no_update and af_dis is no_update and m_out is no_update
        assert "Không có quyền" in str(notifs)
        assert df_repo.get_published("LOV") is None
        assert df_repo.get_entity("FAKE_ENT", use_cache=False) is None


def test_form_designer_locks_ever_published_and_core_fields_server_side(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from dash.exceptions import PreventUpdate

    import app.ui.pages.form_designer as fd_page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    admin = df_lov_env["admin"]
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: admin)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban",
            data_type="TEXT",
            storage="EXT",
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="v1-lock-test", actor="admin")
    df_repo.unpublish("LOV", actor="admin")

    # Thêm 1 field mới chưa từng publish
    fields_draft, draft_layout2 = df_repo.get_draft("LOV")
    fields_draft.append(
        FieldMeta(
            entity_code="LOV",
            field_code="TEMP_NEW",
            label="Field mới",
            data_type="TEXT",
            storage="EXT",
        )
    )
    df_repo.save_draft("LOV", fields_draft, draft_layout2.layout_json, actor="admin")

    # 1. Field ever-published (OWNER_DEPT) sau khi unpublish vẫn bị khóa storage & field_code trên server
    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id={"type": "fd-field-prop-val", "prop": "storage"},
            triggered=[{"prop_id": "storage", "value": "CORE"}],
            inputs_list=[],
        ),
    )
    raw_state = fd_page._fields_to_state(fields_draft)
    with pytest.raises(PreventUpdate):
        fd_page._update_field_properties(
            ["RENAMED_DEPT", "CORE", "NAME"],
            [],
            [{"prop": "code"}, {"prop": "storage"}, {"prop": "col"}],
            [],
            {"kind": "field", "field": "OWNER_DEPT"},
            raw_state,
            draft_layout2.layout_json,
            "LOV",
        )

    # 2. Field CORE của LOV (DESCRIPTION) bị khóa code, storage, column_name (chỉ cho sửa label)
    out_fields, _, _, _ = fd_page._update_field_properties(
        ["DESC_HACK", "EXT", "NAME", "Mô tả đã đổi nhãn"],
        [],
        [{"prop": "code"}, {"prop": "storage"}, {"prop": "col"}, {"prop": "label"}],
        [],
        {"kind": "field", "field": "DESCRIPTION"},
        raw_state,
        draft_layout2.layout_json,
        "LOV",
    )
    by_code = {f["field_code"]: f for f in out_fields}
    assert "DESC_HACK" not in by_code
    assert by_code["DESCRIPTION"]["storage"] == "CORE"
    assert by_code["DESCRIPTION"]["column_name"] == "DESCRIPTION"
    assert by_code["DESCRIPTION"]["label"] == "Mô tả đã đổi nhãn"

    # 3. Cấm xóa field CORE của LOV qua del-field
    del_trig = {"type": "fd-prop-action", "action": "del-field"}
    monkeypatch.setattr(
        fd_page,
        "dash_ctx",
        SimpleNamespace(
            triggered_id=del_trig,
            triggered=[{"prop_id": "del-field", "value": 1}],
            inputs_list=[],
        ),
    )
    with pytest.raises(PreventUpdate):
        fd_page._handle_canvas_and_layout_actions(
            None,
            [],
            [1],
            [],
            [],
            [],
            [],
            None,
            out_fields,
            draft_layout2.layout_json,
            {"kind": "field", "field": "DESCRIPTION"},
            0,
            "LOV",
        )
    cur_after, _ = df_repo.get_draft("LOV")
    assert any(f.field_code == "DESCRIPTION" for f in cur_after)

    # 4. Field chưa từng publish (TEMP_NEW) vẫn đổi được mã field_code
    out_fields2, _, next_tgt, _ = fd_page._update_field_properties(
        ["TEMP_RENAMED"],
        [],
        [{"prop": "code"}],
        [],
        {"kind": "field", "field": "TEMP_NEW"},
        out_fields,
        draft_layout2.layout_json,
        "LOV",
    )
    assert any(f["field_code"] == "TEMP_RENAMED" for f in out_fields2)
    assert next_tgt == {"kind": "field", "field": "TEMP_RENAMED"}


def test_form_designer_preview_modal_dff_two_tabs_and_empty_ext_alert(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.form_designer as fd_page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    admin = df_lov_env["admin"]
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: admin)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    raw_fields = fd_page._fields_to_state(fields)

    opened_empty, comp_empty = fd_page._open_preview_modal(1, "LOV", raw_fields, draft_layout.layout_json)
    assert opened_empty is True
    empty_str = str(comp_empty)
    assert "Thông tin mở rộng (DFF)" in empty_str
    assert "Ngữ cảnh Form chuẩn (CORE)" in empty_str
    assert "Chưa có trường mở rộng (EXT) nào được gắn lên form" in empty_str

    # Thêm 1 trường EXT đặt lên layout -> tab DFF_EXT hiển thị trường EXT, không còn cảnh báo rỗng
    fields_with_ext = list(fields) + [
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban phụ trách",
            data_type="TEXT",
            storage="EXT",
        )
    ]
    layout_with_ext = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    opened_ext, comp_ext = fd_page._open_preview_modal(
        1,
        "LOV",
        fd_page._fields_to_state(fields_with_ext),
        layout_with_ext,
    )
    assert opened_ext is True
    ext_str = str(comp_ext)
    assert "Thông tin mở rộng (DFF)" in ext_str
    assert "Ngữ cảnh Form chuẩn (CORE)" in ext_str
    assert "OWNER_DEPT" in ext_str
    assert "Chưa có trường mở rộng (EXT) nào được gắn lên form" not in ext_str


def test_report_lovs_handles_cleared_number_inputs_without_value_error(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    owner = df_lov_env["owner"]
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="OWNER_DEPT",
            label="Phòng ban",
            data_type="TEXT",
            storage="EXT",
        )
    )
    layout_json = place_field(draft_layout.layout_json, "OWNER_DEPT", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="cleared-number-input", actor="admin")

    # Clearing dmc.NumberInput in browser sends "" (empty string)
    styles, metas = page.handle_sync_ext_context_rules(
        "STATIC",
        True,
        wrap_ids=[{"type": "df-wrap", "form": "RLOV_DF", "field": "OWNER_DEPT"}],
        meta_list=[{"entity_code": "LOV", "form_key": "RLOV_DF", "context_values": {}}],
        cache_seconds="",  # type: ignore[arg-type]
        max_rows="",  # type: ignore[arg-type]
    )
    assert styles == [{}]
    assert metas[0]["context_values"]["CACHE_SECONDS"] == 300
    assert metas[0]["context_values"]["MAX_ROWS"] == 5000

    st, *_rest = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_CLEARED_NUM",
        "LOV Cleared Num",
        "",
        "STATIC",
        None,
        None,
        None,
        "A|Mục A",
        "",  # type: ignore[arg-type]
        "",  # type: ignore[arg-type]
        True,
        "",
        "ALL",
        df_input_values=["KT"],
        df_input_ids=[{"type": "df-input", "form": "RLOV_DF", "field": "OWNER_DEPT"}],
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=[{"type": "df-error", "form": "RLOV_DF", "field": "OWNER_DEPT"}],
        active_tab="config",
    )
    assert isinstance(st, dict) and st["mode"] == "edit"


def test_report_lovs_sync_ext_context_rules_triggers_on_other_core_inputs() -> None:
    from app.ui.app import create_app

    dash_app = create_app()
    deps_resp = dash_app.server.test_client().get("/_dash-dependencies")
    assert deps_resp.status_code == 200
    sync_cb = None
    for cb_spec in dash_app.callback_map.values():
        input_ids = {item.get("id") for item in cb_spec.get("inputs", []) if isinstance(item, dict)}
        if "rlov-type-input" in input_ids and "rlov-active-input" in input_ids:
            sync_cb = cb_spec
            break
    assert sync_cb is not None
    input_ids = {item.get("id") for item in sync_cb.get("inputs", []) if isinstance(item, dict)}
    expected_inputs = {
        "rlov-type-input",
        "rlov-active-input",
        "rlov-code-input",
        "rlov-name-input",
        "rlov-desc-input",
        "rlov-ds-input",
        "rlov-lookup-input",
        "rlov-cache-input",
        "rlov-maxrows-input",
        "rlov-static-input",
        "rlov-sql-input",
    }
    missing = expected_inputs - input_ids
    assert not missing, f"Thiếu Input để kích hoạt handle_sync_ext_context_rules: {sorted(missing)}"


def test_report_lovs_static_lov_hides_ext_dependent_on_hidden_data_source(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.report_lovs as page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.rules import evaluate_visibility_map
    from app.dynamic_form.seeds import ensure_lov_entity_seed

    owner = df_lov_env["owner"]
    ds_id = str(df_lov_env["ds_id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: owner)

    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields.append(
        FieldMeta(
            entity_code="LOV",
            field_code="DS_NOT_EMPTY_REQ",
            label="Ghi chú khi có Data Source",
            data_type="TEXT",
            storage="EXT",
            required=True,
            visible_when={"field": "DATA_SOURCE_ID", "op": "not_empty", "value": ""},
        )
    )
    layout_json = place_field(draft_layout.layout_json, "DS_NOT_EMPTY_REQ", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, layout_json, actor="admin")
    df_repo.publish("LOV", note="ds-vis-parity", actor="admin")

    # Trong /form-designer, khi LOV_TYPE=STATIC thì DATA_SOURCE_ID bị ẩn nên DS_NOT_EMPTY_REQ cũng bị ẩn
    fd_vis = evaluate_visibility_map(fields, {"LOV_TYPE": "STATIC", "DATA_SOURCE_ID": ds_id})
    assert fd_vis["DS_NOT_EMPTY_REQ"] is False

    # Trên /report-lovs, render_lov_detail_panel và handle_lov_save cho STATIC LOV không được coi DS_NOT_EMPTY_REQ là hiển thị/bắt buộc
    panel = page.render_lov_detail_panel(
        owner,
        {
            "id": 99,
            "code": "L_STATIC",
            "name": "Static",
            "lov_type": "STATIC",
            "data_source_id": None,
            "static_json": [{"value": "A", "label": "A"}],
            "is_active": True,
        },
        mode="edit",
    )
    def _find_wrap_style(node, field_code: str):
        cid = getattr(node, "id", None)
        if isinstance(cid, dict) and cid.get("type") == "df-wrap" and cid.get("field") == field_code:
            return getattr(node, "style", None)
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            for ch in children:
                found = _find_wrap_style(ch, field_code)
                if found is not None:
                    return found
        elif children is not None:
            return _find_wrap_style(children, field_code)
        return None

    assert _find_wrap_style(panel, "DS_NOT_EMPTY_REQ") == {"display": "none"}

    st, *_rest = page.handle_lov_save(
        1,
        {"mode": "create", "selected_id": None, "row_version": 1},
        "LOV_STATIC_DS_HIDE",
        "LOV Static DS Hide",
        "",
        "STATIC",
        ds_id,  # rlov-ds-input ẩn vẫn giữ giá trị mặc định trong DOM
        "SELECT CODE AS VALUE, NAME AS LABEL FROM ...",
        None,
        "A|A",
        300,
        500,
        True,
        "",
        "ALL",
        df_input_values=[""],
        df_input_ids=[{"type": "df-input", "form": "RLOV_DF", "field": "DS_NOT_EMPTY_REQ"}],
        df_bool_values=[],
        df_bool_ids=[],
        df_error_ids=[{"type": "df-error", "form": "RLOV_DF", "field": "DS_NOT_EMPTY_REQ"}],
        active_tab="config",
    )
    assert isinstance(st, dict) and st["mode"] == "edit"


def test_ui_polish_no_dff_alerts_bool_pairs_checkbox_and_row_alignment(
    df_lov_env,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.ui.pages.form_designer as fd_page
    from app.dynamic_form import repository as df_repo
    from app.dynamic_form.coercion import coerce_value, parse_bool_checked
    from app.dynamic_form.designer_state import place_field
    from app.dynamic_form.models import FieldMeta
    from app.dynamic_form.renderer import build_form_from_meta
    from app.dynamic_form.seeds import ensure_lov_entity_seed
    from app.services.shared_lov import validate_shared_lov_ext_fields

    admin = df_lov_env["admin"]
    owner = df_lov_env["owner"]
    monkeypatch.setattr(fd_page, "get_current_ctx", lambda: admin)

    # 1. Kiểu BOOL: cặp giá trị Active / Inactive (true/false, yes/no, YES/NO, Y/N, 1/0)
    assert coerce_value("BOOL", True, {"bool_pair": "true_false"}) is True
    assert coerce_value("BOOL", False, {"bool_pair": "true_false"}) is False
    assert coerce_value("BOOL", True, {"bool_pair": "Y_N"}) == "Y"
    assert coerce_value("BOOL", False, {"bool_pair": "Y_N"}) == "N"
    assert coerce_value("BOOL", True, {"bool_pair": "yes_no"}) == "yes"
    assert coerce_value("BOOL", False, {"bool_pair": "yes_no"}) == "no"
    assert coerce_value("BOOL", True, {"bool_pair": "YES_NO"}) == "YES"
    assert coerce_value("BOOL", False, {"bool_pair": "YES_NO"}) == "NO"
    assert coerce_value("BOOL", True, {"bool_pair": "1_0"}) == 1
    assert coerce_value("BOOL", False, {"bool_pair": "1_0"}) == 0
    assert parse_bool_checked("Y", {"bool_pair": "Y_N"}) is True
    assert parse_bool_checked("N", {"bool_pair": "Y_N"}) is False
    assert parse_bool_checked("yes", {"bool_pair": "yes_no"}) is True
    assert parse_bool_checked("no", {"bool_pair": "yes_no"}) is False

    # 2. Switch vs Checkbox & thẳng hàng với trường DATE trên cùng 1 dòng
    f_date = FieldMeta(entity_code="LOV", field_code="F_DATE", label="Trường 13", data_type="DATE", storage="EXT")
    f_bool_chk = FieldMeta(
        entity_code="LOV",
        field_code="F_BOOL",
        label="Trường 14",
        data_type="BOOL",
        storage="EXT",
        format_json={"bool_widget": "checkbox", "bool_pair": "Y_N"},
    )
    row_layout = {
        "tabs": [
            {
                "code": "MAIN",
                "label": "Chung",
                "sections": [{"code": "S1", "label": "Nhóm 1", "rows": [[{"f": "F_DATE", "span": 6}, {"f": "F_BOOL", "span": 6}]]}],
            }
        ]
    }
    rendered = build_form_from_meta("LOV", [f_date, f_bool_chk], row_layout, "edit", {"F_BOOL": "Y"}, admin)
    rendered_str = str(rendered)
    assert "Checkbox" in rendered_str
    assert "df-bool-label-spacer" in rendered_str
    assert "df-bool-control" in rendered_str

    # 3. Form Designer: không còn các Alert DFF/lock rườm rà, có badge kiểu dữ liệu trên item đang chọn & nút hover viền
    ensure_lov_entity_seed("admin")
    fields, draft_layout = df_repo.get_draft("LOV")
    fields = list(fields) + [f_date, f_bool_chk]
    lj = place_field(draft_layout.layout_json, "F_DATE", tab_idx=0, sec_idx=0, span=6)
    lj = place_field(lj, "F_BOOL", tab_idx=0, sec_idx=0, span=6)
    df_repo.save_draft("LOV", fields, lj, actor="admin")
    df_repo.publish("LOV", note="v-polish", actor="admin")
    df_repo.unpublish("LOV", actor="admin")

    raw_state = fd_page._fields_to_state(fields)
    pal, can, _bar = fd_page._render_designer_views(
        raw_state,
        lj,
        0,
        {"kind": "field", "field": "F_BOOL"},
        "",
        "all",
        False,
        "LOV",
    )
    prop_bool = fd_page._render_prop_panel(
        {"kind": "field", "field": "F_BOOL"},
        0,
        False,
        raw_state,
        lj,
        "LOV",
    )
    prop_core = fd_page._render_prop_panel(
        {"kind": "field", "field": "CODE"},
        0,
        False,
        raw_state,
        lj,
        "LOV",
    )
    combined_fd = f"{pal} {can} {prop_bool} {prop_core}"
    assert "Mô hình DFF:" not in combined_fd
    assert "Thiết kế DFF cho LOV:" not in combined_fd
    assert "Trường này đã từng được Publish nên mã field" not in combined_fd
    assert "Trường CORE được khóa" not in combined_fd
    assert "rh-hover-border-btn" in str(prop_bool)
    assert "bool_widget" in str(prop_bool)
    assert "bool_pair" in str(prop_bool)
    assert "BOOL" in str(can)

    # 4. Lưu EXT qua validate_shared_lov_ext_fields lưu đúng "Y" / "N" theo bool_pair
    df_repo.publish("LOV", note="v-polish-2", actor="admin")
    ext_res = validate_shared_lov_ext_fields(
        owner,
        mode="new",
        raw_ext_values={"F_DATE": "2026-12-10", "F_BOOL": True},
        context_values={"LOV_TYPE": "STATIC"},
    )
    assert ext_res.ok
    assert ext_res.data == {"F_DATE": "2026-12-10", "F_BOOL": "Y"}



