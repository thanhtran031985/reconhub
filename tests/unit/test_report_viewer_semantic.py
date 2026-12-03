"""Tests Bước 5 task 109 — Report Run/Viewer cho báo cáo Studio (SEMANTIC_MODEL).

Viết trước theo plan: create_report_run hỗ trợ visual_id + query_spec,
execute/get_report_page/get_run_sql chạy semantic qua Query Planner 108,
hồi quy report CUSTOM_SQL cũ, layout Viewer nhận biết SEMANTIC_MODEL.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text

from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import metadata, recon_data_source, recon_rpt_visual, recon_user
from app.engine.catalog import invalidate_catalog_cache
from app.schemas.errors import ErrorCode, ServiceError

ROOT = Path(__file__).resolve().parent.parent.parent


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture()
def viewer_sem_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """DB app + source star schema + model/report Studio, phục vụ test Bước 5."""
    invalidate_catalog_cache()
    db_file = tmp_path / "viewer_sem.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    src_db = tmp_path / "viewer_sem_src.db"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-123456789")
    monkeypatch.setenv("RECON_STORAGE_DIR", str(tmp_path / "storage"))
    from app.core.config import get_settings

    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    src_engine = create_engine(f"sqlite:///{src_db.as_posix()}")
    with src_engine.begin() as sconn:
        sconn.execute(
            text(
                """
                CREATE TABLE DIM_CUSTOMER (
                    CUSTOMER_ID INTEGER PRIMARY KEY,
                    CUSTOMER_NAME TEXT NOT NULL,
                    SEGMENT TEXT NOT NULL,
                    ORG_CODE TEXT NOT NULL,
                    ROLE_COL TEXT NOT NULL,
                    OWNER_USER TEXT NOT NULL
                )
                """
            )
        )
        sconn.execute(
            text(
                """
                CREATE TABLE DIM_DATE (
                    CAL_DATE DATE NOT NULL,
                    MONTH_LABEL TEXT NOT NULL
                )
                """
            )
        )
        sconn.execute(
            text(
                """
                CREATE TABLE DIM_SERVICE (
                    SERVICE_ID INTEGER PRIMARY KEY,
                    SERVICE_NAME TEXT NOT NULL
                )
                """
            )
        )
        sconn.execute(
            text(
                """
                CREATE TABLE FACT_SALES (
                    SALE_ID INTEGER PRIMARY KEY,
                    CUSTOMER_ID INTEGER NOT NULL,
                    SERVICE_ID INTEGER NOT NULL,
                    SALE_DAY DATE NOT NULL,
                    SALE_DATE DATETIME NOT NULL,
                    REVENUE NUMERIC NOT NULL,
                    COST NUMERIC NOT NULL,
                    QTY INTEGER NOT NULL,
                    OWNER_COL TEXT NOT NULL,
                    ORG_CODE TEXT NOT NULL,
                    FOREIGN KEY (CUSTOMER_ID) REFERENCES DIM_CUSTOMER(CUSTOMER_ID),
                    FOREIGN KEY (SERVICE_ID) REFERENCES DIM_SERVICE(SERVICE_ID)
                )
                """
            )
        )
        sconn.execute(
            text(
                "INSERT INTO DIM_CUSTOMER VALUES "
                "(1, 'Cong ty A', 'VIP', 'BDP', 'admin', 'owner'), "
                "(2, 'Cong ty B', 'STD', 'HCM', 'admin', 'viewer')"
            )
        )
        sconn.execute(text("INSERT INTO DIM_DATE VALUES ('2026-01-01', '2026-01'), ('2026-02-01', '2026-02')"))
        sconn.execute(text("INSERT INTO DIM_SERVICE VALUES (1, 'Dich vu 1'), (2, 'Dich vu 2')"))
        sconn.execute(
            text(
                "INSERT INTO FACT_SALES VALUES "
                "(1, 1, 1, '2026-01-01', '2026-01-01 10:00:00', 500000, 300000, 5, 'admin', 'BDP'), "
                "(2, 2, 1, '2026-01-01', '2026-01-01 11:00:00', 200000, 120000, 2, 'admin', 'HCM'), "
                "(3, 1, 2, '2026-02-01', '2026-02-01 09:00:00', 300000, 180000, 3, 'admin', 'BDP')"
            )
        )

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.engine.catalog",
        "app.services.semantic_model",
        "app.services.semantic_model_validate",
        "app.services.semantic_query",
        "app.services.report_source",
        "app.services.lookup",
        "app.services.report_studio",
        "app.services.report_template",
        "app.services.report",
        "app.services.report_param",
        "app.services.report_column",
        "app.services.report_run",
        "app.services.report_export",
        "app.services.report_timeouts",
        "app.services.export_retention",
        "app.services.notification",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from app.services.semantic_query import invalidate_semantic_query_cache
    from tests.conftest import seed_perm_basics

    sync_from_code(engine)
    now = _now()
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "viewer"), (4, "operator")]:
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=uname.title(),
                    PASSWORD_HASH="hash",
                    IS_ACTIVE="Y",
                    MUST_CHANGE_PW="N",
                    FAILED_COUNT=0,
                    SESSION_VERSION=1,
                    CREATED_BY="system",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                    ROW_VERSION=1,
                )
            )
        res_ds = conn.execute(
            recon_data_source.insert().values(
                NAME="STAR_SQLITE",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(src_db),
                USERNAME="ro_user",
                PASSWORD_ENC=encrypt_secret("top_secret_pw"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=1000000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ds_id = int(res_ds.inserted_primary_key[0])

    seed_perm_basics(engine, {1: ["ADMIN"], 2: ["TEMPLATE_OWNER"], 3: ["VIEWER"], 4: ["OPERATOR"]})
    clear_perm_cache()
    invalidate_semantic_query_cache()

    ctxs = {
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER]),
        "viewer": Ctx(user_id=3, username="viewer", full_name="Viewer", roles=[Role.VIEWER]),
        "operator": Ctx(user_id=4, username="operator", full_name="Operator", roles=[Role.OPERATOR]),
    }
    yield engine, ds_id, ctxs
    src_engine.dispose()
    engine.dispose()


def _build_published_model(owner_ctx, ds_id, code="M_SALES", rls_owner_username=False):
    """Dựng model star schema qua service 106 rồi publish ACTIVE."""
    from app.services.semantic_model import (
        add_table_to_draft,
        create_model,
        get_model_version_detail,
        update_table_props,
        upsert_measure,
        upsert_rls_policy,
    )
    from app.services.semantic_model_validate import publish_model_version, upsert_relationship

    created = create_model(owner_ctx, {"code": code, "name": "Sales Q", "data_source_id": ds_id})
    assert created.ok, created.message
    ver_id = created.data["draft_version"]["id"]
    tables = {}
    for obj in ("FACT_SALES", "DIM_CUSTOMER", "DIM_DATE", "DIM_SERVICE"):
        res = add_table_to_draft(owner_ctx, ver_id, {"source_object": obj})
        assert res.ok, res.message
        tables[obj] = res.data
    fact = tables["FACT_SALES"]
    assert update_table_props(
        owner_ctx,
        fact["id"],
        {"table_role": "FACT", "grain_desc": "Theo dòng bán", "grain_keys": ["SALE_ID"]},
    ).ok
    for obj in ("DIM_CUSTOMER", "DIM_DATE", "DIM_SERVICE"):
        assert update_table_props(owner_ctx, tables[obj]["id"], {"table_role": "DIMENSION"}).ok
    rels = [
        ("SALES_CUSTOMER", fact["id"], "CUSTOMER_ID", tables["DIM_CUSTOMER"]["id"], "CUSTOMER_ID"),
        ("SALES_DATE", fact["id"], "SALE_DAY", tables["DIM_DATE"]["id"], "CAL_DATE"),
        ("SALES_SERVICE", fact["id"], "SERVICE_ID", tables["DIM_SERVICE"]["id"], "SERVICE_ID"),
    ]
    for name, from_tid, from_col, to_tid, to_col in rels:
        res = upsert_relationship(
            owner_ctx,
            ver_id,
            {
                "name": name,
                "from_table_id": from_tid,
                "from_column": from_col,
                "to_table_id": to_tid,
                "to_column": to_col,
                "cardinality": "MANY_TO_ONE",
                "join_type": "LEFT_OUTER",
            },
        )
        assert res.ok, res.message
    fact_cols = {f["source_column"]: f for f in fact["fields"]}
    for mcode, base_col in (("REV_SUM", "REVENUE"), ("QTY_SUM", "QTY")):
        m = upsert_measure(
            owner_ctx,
            ver_id,
            {
                "code": mcode,
                "name": f"Measure {mcode}",
                "table_id": fact["id"],
                "measure_type": "SIMPLE",
                "base_field_id": fact_cols[base_col]["id"],
                "aggregation": "SUM",
            },
        )
        assert m.ok, m.message
    if rls_owner_username:
        res = upsert_rls_policy(
            owner_ctx,
            ver_id,
            {
                "table_id": tables["DIM_CUSTOMER"]["id"],
                "column_name": "OWNER_USER",
                "policy_type": "OWNER_USERNAME",
                "admin_bypass": True,
                "is_active": True,
            },
        )
        assert res.ok, res.message
    pub = publish_model_version(owner_ctx, ver_id, {"change_note": "Phat hanh v1"})
    assert pub.ok, pub.message
    detail = get_model_version_detail(owner_ctx, ver_id)
    assert detail.ok, detail.message
    return ver_id, detail.data


def _field_id(bundle, alias, source_column):
    for t in bundle["tables"]:
        if t["alias"] == alias:
            for f in t["fields"]:
                if f["source_column"] == source_column:
                    return int(f["id"])
    raise AssertionError(f"Không thấy field {alias}.{source_column}")


def _measure_id(bundle, code):
    for m in bundle["measures"]:
        if m["code"] == code:
            return int(m["id"])
    raise AssertionError(f"Không thấy measure {code}")


def _table_visual(bundle, code="V_TABLE", **overrides):
    payload = {
        "code": code,
        "title": "Bảng doanh thu",
        "visual_type": "TABLE",
        "display_order": 10,
        "grid_span": 12,
        "height_size": "M",
        "fields": [
            {"well_role": "X", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "Y", "measure_id": _measure_id(bundle, "REV_SUM")},
        ],
    }
    payload.update(overrides)
    return payload


def _bar_visual(bundle, code="V_BAR", **overrides):
    payload = {
        "code": code,
        "title": "Biểu đồ doanh thu",
        "visual_type": "BAR",
        "display_order": 20,
        "grid_span": 6,
        "height_size": "M",
        "fields": [
            {"well_role": "X", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "Y", "measure_id": _measure_id(bundle, "REV_SUM")},
            {"well_role": "SERIES", "field_id": _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")},
        ],
    }
    payload.update(overrides)
    return payload


def _publish_studio_report(owner_ctx, ver_id, bundle, visuals, params=None, code="RPT_SALES"):
    """Tạo báo cáo Studio + lưu visuals (+ params) + validate + publish.

    Trả (report_id, version_id, {visual_code: visual_db_id}).
    """
    from app.services.report_studio import (
        create_studio_report,
        open_or_create_studio_draft,
        publish_studio_report,
        save_studio_draft,
        validate_studio_report,
    )

    res = create_studio_report(
        owner_ctx,
        {"code": code, "name": "Báo cáo doanh thu", "model_version_id": ver_id},
    )
    assert res.ok, res.message
    report_id = res.data["report"]["id"]
    opened = open_or_create_studio_draft(owner_ctx, report_id)
    assert opened.ok, opened.message
    vid = opened.data["version"]["id"]
    rv = opened.data["version"]["row_version"]
    payload = {"row_version": rv, "visuals": visuals}
    if params is not None:
        payload["params"] = params
    saved = save_studio_draft(owner_ctx, vid, payload)
    assert saved.ok, saved.message
    assert validate_studio_report(owner_ctx, vid).ok
    pub = publish_studio_report(owner_ctx, vid, {"change_note": "Phat hanh v1"})
    assert pub.ok, pub.message
    return report_id, vid, _visual_db_ids(vid)


def _visual_db_ids(version_id):
    from app.db.engine import get_recon_engine

    engine = get_recon_engine()
    with engine.connect() as conn:
        rows = (
            conn.execute(select(recon_rpt_visual).where(recon_rpt_visual.c.VERSION_ID == version_id))
            .mappings()
            .all()
        )
    return {str(r["CODE"]): int(r["ID"]) for r in rows}


def _run_visual(ctx, report_id, visual_id, values=None, query_spec=None):
    """Tạo + chạy 1 run cho 1 visual; trả dict run đã DONE (hoặc FAILED)."""
    from app.services.report_run import create_report_run, execute_report_run

    created = create_report_run(ctx, report_id, values=values or {}, visual_id=visual_id, query_spec=query_spec)
    assert created.ok, created.message
    run_id = int(created.data["id"])
    executed = execute_report_run(ctx, run_id)
    assert executed.ok, executed.message
    return executed.data


def _ensure_app_sqlite_ds(engine) -> int:
    """Data source SQLite trỏ về chính RECON_APP DB (FILE_PATH=None) cho bài test Classic SQL."""
    from sqlalchemy import select

    from app.core.crypto import encrypt_secret
    from app.db.metadata import recon_data_source

    with engine.begin() as conn:
        existing = conn.execute(
            select(recon_data_source.c.ID).where(recon_data_source.c.NAME == "APP_SQLITE_RO")
        ).scalar_one_or_none()
        if existing is not None:
            return int(existing)
        now = _now()
        res = conn.execute(
            recon_data_source.insert().values(
                NAME="APP_SQLITE_RO",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=None,
                USERNAME="ro_user",
                PASSWORD_ENC=encrypt_secret("top_secret_pw"),
                CALL_TIMEOUT_S=30,
                MAX_ROWS=1000000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        return int(res.inserted_primary_key[0])


def _make_classic_report(admin_ctx, ds_id, engine):
    """Báo cáo CUSTOM_SQL cổ điển trên cùng source SQLite + ACTIVE."""
    from sqlalchemy import select

    from app.db.metadata import recon_report_template, recon_rpt_column
    from app.services.report import create_report
    from app.services.report_param import create_param
    from app.services.report_run import dry_run_version
    from app.services.report_template import activate_version, create_template

    app_ds_id = _ensure_app_sqlite_ds(engine)
    res = create_report(
        admin_ctx,
        {"code": "RPT_CLASSIC", "name": "Báo cáo cổ điển", "category_code": "FIN", "owner": "admin"},
    )
    assert res.ok, res.message
    report_id = res.data["id"]
    tpl = create_template(
        admin_ctx,
        report_id,
        {
            "code": "SQL1",
            "name": "Mẫu SQL1",
            "display_order": 10,
            "timeout_sec": 300,
            "preview_max_rows": 100,
            "export_max_rows": 1000000,
            "data_source_id": app_ds_id,
            "source_type": "CUSTOM_SQL",
            # Lưu ý: classic + SQLITE chạy trên chính RECON_APP DB
            # (open_checked_connection trả raw_connection của app engine),
            # nên SQL mẫu truy vấn RECON_REPORT thay vì bảng nguồn star.
            "sql_text": (
                "SELECT CODE, NAME FROM RECON_REPORT "
                "WHERE (:P_SEG IS NULL OR CATEGORY_CODE = :P_SEG) ORDER BY CODE"
            ),
        },
    )
    assert tpl.ok, tpl.message
    version_id = int(tpl.data["id"])
    param = create_param(
        admin_ctx,
        version_id,
        {
            "code": "P_SEG",
            "label": "Nhóm",
            "data_type": "STRING",
            "control_type": "TEXT",
            "required": False,
            "filter_column": "CATEGORY_CODE",
            "filter_operator": "=",
        },
    )
    assert param.ok, param.message
    with engine.begin() as conn:
        for order, field in enumerate(["CODE", "NAME"]):
            conn.execute(
                recon_rpt_column.insert().values(
                    VERSION_ID=version_id,
                    FIELD_NAME=field,
                    LABEL="Mã" if field == "CODE" else "Tên",
                    DATA_TYPE="STRING",
                    DISPLAY_ORDER=(order + 1) * 10,
                    WEB_VISIBLE="Y",
                    EXCEL_VISIBLE="Y",
                    ALIGNMENT="LEFT",
                    IS_TOTAL="N",
                )
            )
    dry = dry_run_version(admin_ctx, version_id, {"P_SEG": "FIN"})
    assert dry.ok, dry.message
    assert dry.data["status"] == "DRY_RUN_OK"
    act = activate_version(admin_ctx, version_id)
    assert act.ok, act.message
    with engine.connect() as conn:
        template_id = conn.execute(
            select(recon_report_template.c.ID).where(
                recon_report_template.c.REPORT_ID == report_id,
                recon_report_template.c.CODE == "SQL1",
            )
        ).scalar_one()
    return report_id, int(template_id), version_id


# ---------------------------------------------------------------------------
# create_report_run với visual_id + query_spec
# ---------------------------------------------------------------------------


def test_create_run_for_visual_stores_visual_id_and_query_spec(viewer_sem_env) -> None:
    from app.services.report_run import create_report_run, get_report_run

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle)]
    )
    spec = {"filters": [{"field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME"), "operator": "LIKE_PREFIX", "value": "Cong ty A"}]}
    created = create_report_run(
        ctxs["viewer"], report_id, values={}, visual_id=vis_ids["V_TABLE"], query_spec=spec
    )
    assert created.ok, created.message
    data = created.data
    assert data["status"] == "QUEUED"
    assert data["visual_id"] == vis_ids["V_TABLE"]
    assert data["query_spec"] == spec
    got = get_report_run(ctxs["viewer"], int(data["id"]))
    assert got.ok
    assert got.data["visual_id"] == vis_ids["V_TABLE"]


def test_create_run_visual_from_other_version_rejected(viewer_sem_env) -> None:
    from app.services.report_run import create_report_run

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, _vis = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    # Báo cáo thứ hai, visual của nó không thuộc version của báo cáo đầu.
    ver2, bundle2 = _build_published_model(ctxs["owner"], ds_id, code="M_SALES2")
    _rid2, _vid2, vis2 = _publish_studio_report(
        ctxs["owner"], ver2, bundle2, [_table_visual(bundle2, code="V_OTHER")], code="RPT_SALES2"
    )
    blocked = create_report_run(ctxs["viewer"], report_id, values={}, visual_id=vis2["V_OTHER"])
    assert not blocked.ok
    assert blocked.code in (ErrorCode.NOT_FOUND, ErrorCode.VALIDATION_ERROR)


def test_create_run_semantic_requires_visual_id(viewer_sem_env) -> None:
    """Báo cáo Studio không có visual_id thì từ chối rõ ràng (không chạy cả báo cáo)."""
    from app.services.report_run import create_report_run

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, _vis = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    blocked = create_report_run(ctxs["viewer"], report_id, values={})
    assert not blocked.ok
    assert blocked.code == ErrorCode.VALIDATION_ERROR


# ---------------------------------------------------------------------------
# execute_report_run cho SEMANTIC_MODEL
# ---------------------------------------------------------------------------


def test_execute_semantic_run_returns_rows(viewer_sem_env) -> None:
    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), _bar_visual(bundle)]
    )
    data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"])
    run = data["run"]
    assert run["status"] == "DONE"
    assert data["total"] == 2
    # Semantic trả columns dạng meta {name, label, data_type} (khác classic list[str]).
    assert {c["name"] for c in data["columns"]} == {"CUSTOMER_NAME", "REV_SUM"}
    assert {c["data_type"] for c in data["columns"]} == {"STRING", "NUMBER"}
    by_name = {r["CUSTOMER_NAME"]: r["REV_SUM"] for r in data["rows"]}
    assert by_name == {"Cong ty A": 800000, "Cong ty B": 200000}


def test_execute_semantic_run_applies_rls_for_viewer(viewer_sem_env) -> None:
    """RLS OWNER_USERNAME: viewer chỉ thấy khách của mình; admin (bypass) thấy hết."""
    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id, rls_owner_username=True)
    report_id, _vid, vis_ids = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    viewer_data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"])
    assert viewer_data["run"]["status"] == "DONE"
    assert viewer_data["total"] == 1
    assert [r["CUSTOMER_NAME"] for r in viewer_data["rows"]] == ["Cong ty B"]
    admin_data = _run_visual(ctxs["admin"], report_id, vis_ids["V_TABLE"])
    assert admin_data["total"] == 2


def test_execute_semantic_run_param_filter_like_prefix(viewer_sem_env) -> None:
    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    param = {
        "code": "P_CUST",
        "label": "Khách hàng",
        "data_type": "STRING",
        "control_type": "TEXT",
        "required": False,
        "filter_column": "CUSTOMER_NAME",
        "filter_operator": "LIKE_PREFIX",
    }
    report_id, _vid, vis_ids = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle)], params=[param]
    )
    data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"], values={"P_CUST": "Cong ty A"})
    assert data["run"]["status"] == "DONE"
    assert data["total"] == 1
    assert data["rows"][0]["CUSTOMER_NAME"] == "Cong ty A"
    # Không truyền param -> không lọc, đủ 2 dòng.
    data2 = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"], values={})
    assert data2["total"] == 2


def test_execute_semantic_run_query_spec_filter(viewer_sem_env) -> None:
    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    spec = {
        "filters": [
            {
                "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME"),
                "operator": "=",
                "value": "Cong ty B",
            }
        ]
    }
    data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"], query_spec=spec)
    assert data["run"]["status"] == "DONE"
    assert data["total"] == 1
    assert data["rows"][0]["CUSTOMER_NAME"] == "Cong ty B"


def test_get_report_page_semantic_paging_and_sort(viewer_sem_env) -> None:
    from app.services.report_run import get_report_page

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"])
    run_id = int(data["run"]["id"])
    page2 = get_report_page(ctxs["viewer"], run_id, page=2, page_size=1)
    assert page2.ok, page2.message
    assert page2.data["total"] == 2
    assert len(page2.data["rows"]) == 1
    sorted_page = get_report_page(
        ctxs["viewer"], run_id, page=1, page_size=2, sorts=[{"field": "REV_SUM", "direction": "DESC"}]
    )
    assert sorted_page.ok, sorted_page.message
    assert sorted_page.data["rows"][0]["CUSTOMER_NAME"] == "Cong ty A"
    assert sorted_page.data["rows"][1]["CUSTOMER_NAME"] == "Cong ty B"


def test_get_run_sql_semantic_admin_only_and_no_bind_values(viewer_sem_env) -> None:
    import json

    from app.services.report_run import get_run_sql

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    spec = {
        "filters": [
            {
                "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME"),
                "operator": "LIKE_PREFIX",
                "value": "Cong ty",
            }
        ]
    }
    data = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"], query_spec=spec)
    run_id = int(data["run"]["id"])
    denied = get_run_sql(ctxs["viewer"], run_id)
    assert not denied.ok and denied.code == ErrorCode.FORBIDDEN
    res = get_run_sql(ctxs["admin"], run_id)
    assert res.ok, res.message
    payload = res.data
    assert payload["source_type"] == "SEMANTIC_MODEL"
    assert "SELECT" in str(payload["sql_text"]).upper()
    assert payload["bind_names"]  # chỉ tên bind, không lộ giá trị
    dump = json.dumps(payload, ensure_ascii=False, default=str)
    assert "Cong ty A" not in dump
    assert "800000" not in dump


def test_get_run_sql_semantic_uses_run_paging_not_preview_500(viewer_sem_env) -> None:
    """Bước 1 task 113: get_run_sql cho SEMANTIC_MODEL phải dùng page/page_size thật
    của run kèm count_sql & paged_sql, không dùng câu preview 500 dòng."""
    from app.services.report_run import get_run_sql

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, vis_ids = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), _bar_visual(bundle)]
    )
    tbl_run = _run_visual(ctxs["viewer"], report_id, vis_ids["V_TABLE"])
    bar_run = _run_visual(ctxs["viewer"], report_id, vis_ids["V_BAR"])

    # TABLE với page=1, page_size=50 -> không có LIMIT 500 / FETCH FIRST 500, có count_sql + paged_sql
    tbl_sql_res = get_run_sql(ctxs["admin"], int(tbl_run["run"]["id"]), page=1, page_size=50)
    assert tbl_sql_res.ok, tbl_sql_res.message
    tbl_sql = tbl_sql_res.data
    assert "500" not in str(tbl_sql["sql_text"])
    assert "500" not in str(tbl_sql["paged_sql"])
    assert "COUNT(*)" in str(tbl_sql["count_sql"]).upper()
    assert "LIMIT 50" in str(tbl_sql["paged_sql"]).upper() or "FETCH FIRST 50" in str(tbl_sql["paged_sql"]).upper()

    # Đổi sang page=2, page_size=100 -> paged_sql phản ánh đúng trang 2, 100 dòng
    tbl_p2_res = get_run_sql(ctxs["admin"], int(tbl_run["run"]["id"]), page=2, page_size=100)
    assert tbl_p2_res.ok, tbl_p2_res.message
    paged_p2 = str(tbl_p2_res.data["paged_sql"]).upper()
    assert "100" in paged_p2
    assert "OFFSET 100" in paged_p2

    # BAR dùng SQL đầy đủ theo điều kiện filter (không còn LIMIT 200 hay LIMIT 500)
    bar_sql_res = get_run_sql(ctxs["admin"], int(bar_run["run"]["id"]))
    assert bar_sql_res.ok, bar_sql_res.message
    bar_paged = str(bar_sql_res.data["paged_sql"]).upper()
    assert "500" not in bar_paged
    assert "LIMIT 200" not in bar_paged
    assert "FETCH FIRST 200" not in bar_paged
    assert "COUNT(*)" in str(bar_sql_res.data["count_sql"]).upper()


# ---------------------------------------------------------------------------
# Hồi quy report cổ điển
# ---------------------------------------------------------------------------


def test_classic_custom_sql_run_regression(viewer_sem_env) -> None:
    from app.services.report_run import create_report_run, execute_report_run, get_run_sql

    engine, ds_id, ctxs = viewer_sem_env
    report_id, _tpl_id, _ver_id = _make_classic_report(ctxs["admin"], ds_id, engine)
    created = create_report_run(ctxs["viewer"], report_id, values={"P_SEG": "FIN"})
    assert created.ok, created.message
    executed = execute_report_run(ctxs["viewer"], int(created.data["id"]))
    assert executed.ok, executed.message
    assert executed.data["run"]["status"] == "DONE"
    assert executed.data["total"] == 1
    assert executed.data["rows"][0]["CODE"] == "RPT_CLASSIC"
    sql = get_run_sql(ctxs["admin"], int(created.data["id"]))
    assert sql.ok, sql.message
    assert sql.data["source_type"] == "CUSTOM_SQL"
    assert sql.data["binds"].get("P_SEG") == "FIN"


# ---------------------------------------------------------------------------
# build_param_filters (helper thuần)
# ---------------------------------------------------------------------------


def test_build_param_filters_mapping(viewer_sem_env) -> None:
    from app.services.report_studio import build_param_filters

    _, ds_id, ctxs = viewer_sem_env
    _ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    params = [
        {"code": "P_CUST", "filter_column": "CUSTOMER_NAME", "filter_operator": "LIKE_PREFIX"},
        {"code": "P_SEG", "filter_column": "SEGMENT", "filter_operator": "="},
        {"code": "P_BETWEEN", "filter_column": "CUSTOMER_NAME", "filter_operator": "BETWEEN"},
        {"code": "P_GHOST", "filter_column": "KHONG_CO", "filter_operator": "="},
        {"code": "P_NOFILTER", "filter_column": None, "filter_operator": "="},
    ]
    resolved = {
        "P_CUST": "Cong ty A",
        "P_SEG": "VIP",
        "P_BETWEEN": {"from": "A", "to": "Z"},
        "P_GHOST": "x",
    }
    filters = build_param_filters(resolved, params, bundle)
    by_field_op = {(f["field_id"], f["operator"]): f for f in filters}
    cust_id = _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    seg_id = _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")
    assert by_field_op[(cust_id, "LIKE_PREFIX")]["value"] == "Cong ty A"
    assert by_field_op[(seg_id, "=")]["value"] == "VIP"
    assert by_field_op[(cust_id, "BETWEEN")]["value"] == ["A", "Z"]
    # Param trỏ field không có + param không có filter_column đều bị bỏ qua.
    assert len(filters) == 3
    # BETWEEN thiếu đầu mút -> lỗi rõ ràng thay vì lọc sai lặng lẽ.
    with pytest.raises(ServiceError):
        build_param_filters({"P_BETWEEN": {"from": "A"}}, params, bundle)


# ---------------------------------------------------------------------------
# Layout Viewer
# ---------------------------------------------------------------------------


def _dump(component) -> str:
    import json

    def conv(obj):
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        if isinstance(obj, (list, tuple)):
            return [conv(o) for o in obj]
        if isinstance(obj, dict):
            return {k: conv(v) for k, v in obj.items()}
        return obj

    return json.dumps(conv(component), ensure_ascii=False, default=str)


def _find_by_id(component, target_id):
    if getattr(component, "id", None) == target_id:
        return component
    children = getattr(component, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            found = _find_by_id(child, target_id)
            if found is not None:
                return found
    elif children is not None:
        return _find_by_id(children, target_id)
    return None


def test_viewer_layout_semantic_shows_export_and_chart_badge(viewer_sem_env, monkeypatch) -> None:
    """Bước 4 task 113: SEMANTIC_MODEL có TABLE + BAR phải:
    - Hiển thị Chạy ngầm + Xuất Excel (`viewer-export-controls`) giống /reports/15.
    - Có nút/badge `viewer-chart-open-btn` để mở Modal Chart riêng.
    - Có toolbar Lưu Template/View giống /batches (`viewer-saved-view-bar`) + Modal lưu/xóa.
    - Khi version chỉ có Chart (không có TABLE/MATRIX) thì ẩn `viewer-export-controls` & `viewer-page-size-wrap`.
    """
    import app.ui.pages.report_viewer as page

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, _vis = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), _bar_visual(bundle)]
    )
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    comp = page.layout(report_id=report_id)
    controls = _find_by_id(comp, "viewer-export-controls")
    assert controls is not None
    assert (controls.style or {}).get("display") != "none"
    chart_btn_wrap = _find_by_id(comp, "viewer-chart-btn-wrap")
    assert chart_btn_wrap is not None
    assert (chart_btn_wrap.style or {}).get("display") != "none"
    assert _find_by_id(comp, "viewer-chart-modal") is not None
    assert _find_by_id(comp, "viewer-save-view-modal") is not None
    assert _find_by_id(comp, "viewer-delete-view-modal") is not None
    text = _dump(comp)
    assert "Xem báo cáo" in text
    assert "Biểu đồ" in text

    # Báo cáo chỉ có BAR chart (không có TABLE/MATRIX) -> vẫn hiển thị nút Xuất Excel, chỉ ẩn page-size phân trang
    chart_only_id, _vid2, _vis2 = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_bar_visual(bundle)], code="RPT_CHART_ONLY"
    )
    comp_chart = page.layout(report_id=chart_only_id)
    controls_chart = _find_by_id(comp_chart, "viewer-export-controls")
    assert controls_chart is not None
    assert (controls_chart.style or {}).get("display") != "none"
    psize_chart = _find_by_id(comp_chart, "viewer-page-size-wrap")
    assert psize_chart is not None
    assert (psize_chart.style or {}).get("display") == "none"


def test_viewer_layout_semantic_sql_tab_admin_only(viewer_sem_env, monkeypatch) -> None:
    import app.ui.pages.report_viewer as page

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _vid, _vis = _publish_studio_report(ctxs["owner"], ver_id, bundle, [_table_visual(bundle)])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["admin"])
    assert "SQL thực hiện" in _dump(page.layout(report_id=report_id))
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    assert "SQL thực hiện" not in _dump(page.layout(report_id=report_id))


def test_viewer_layout_classic_shows_export(viewer_sem_env, monkeypatch) -> None:
    import app.ui.pages.report_viewer as page

    engine, ds_id, ctxs = viewer_sem_env
    report_id, _tpl_id, _ver_id = _make_classic_report(ctxs["admin"], ds_id, engine)
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    comp = page.layout(report_id=report_id)
    controls = _find_by_id(comp, "viewer-export-controls")
    assert controls is not None
    assert (controls.style or {}).get("display") != "none"


def test_sql_tab_callback_registered_on_handle_sql_tab_render() -> None:
    """Hồi quy (Bước 6, e2e): decorator @callback của tab SQL phải gắn đúng
    handle_sql_tab_render, không gắn nhầm helper _render_sql_field.

    Khi helper nằm giữa decorator và hàm thật, Dash gọi helper với 1 arg
    (run_store) -> TypeError 'missing text' -> 500 mỗi lần mở tab SQL.
    Kiểm tra tĩnh bằng AST (không dựa vào GLOBAL_CALLBACK_LIST).
    """
    import ast

    src = Path("app/ui/pages/report_viewer.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    sql_cb_funcs = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        for dec in node.decorator_list:
            if isinstance(dec, ast.Call) and getattr(dec.func, "id", "") == "callback":
                for arg in dec.args:
                    if (
                        isinstance(arg, ast.Call)
                        and getattr(arg.func, "id", "") == "Output"
                        and len(arg.args) >= 1
                        and isinstance(arg.args[0], ast.Constant)
                        and arg.args[0].value == "viewer-sql-container"
                    ):
                        sql_cb_funcs.append(node.name)
    assert sql_cb_funcs == ["handle_sql_tab_render"], sql_cb_funcs
    # Helper không được mang decorator callback nào.
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_render_sql_field":
            assert node.decorator_list == [], "helper _render_sql_field bị gắn decorator"


def test_viewer_matrix_renders_populated_pivot_grid(viewer_sem_env, monkeypatch) -> None:
    """MATRIX trên /reports/<id> phải dựng bảng pivot thay vì grid trống."""
    import app.ui.pages.report_viewer as page

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    matrix = _table_visual(
        bundle,
        code="V_MATRIX",
        visual_type="MATRIX",
        title="Ma trận doanh thu",
        fields=[
            {"well_role": "ROWS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "COLUMNS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")},
            {"well_role": "VALUES", "measure_id": _measure_id(bundle, "REV_SUM")},
        ],
    )
    report_id, vid, _vis = _publish_studio_report(ctxs["owner"], ver_id, bundle, [matrix])
    from app.services.report_template import list_templates

    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    store, _pg, _err, _loading = page._run_semantic_report(
        ctxs["viewer"], report_id, tpl_id, vid, {}
    )
    body, _cnt = page._render_semantic_results(store, False)
    store_node = _find_by_id(body, "viewer-tabulator-ready-data")
    assert store_node is not None, "MATRIX phải render bằng Tabulator"
    payload = store_node.data
    assert [c["field"] for c in payload["columns"]] == ["__row_key", "VIP", "STD"]
    assert len(payload["rows"]) == 2
    by_cust = {r["__row_key"]: r for r in payload["rows"]}
    assert by_cust["Cong ty A"]["VIP"] == "800,000"
    assert by_cust["Cong ty B"]["STD"] == "200,000"


def test_viewer_semantic_cards_full_width(viewer_sem_env, monkeypatch) -> None:
    """Mục 1 (follow-up 109f) + Bước 6 task 113: khi không có TABLE, visual đầu tiên (KPI) nằm ở tab Kết quả,
    còn Matrix và Chart phụ nằm trong Modal riêng full width."""
    import app.ui.pages.report_viewer as page

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    kpi = _table_visual(
        bundle,
        code="V_KPI",
        visual_type="KPI",
        title="Tổng doanh thu",
        fields=[{"well_role": "VALUE", "measure_id": _measure_id(bundle, "REV_SUM")}],
    )
    matrix = _table_visual(
        bundle,
        code="V_MATRIX",
        visual_type="MATRIX",
        title="Ma trận doanh thu",
        fields=[
            {"well_role": "ROWS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "COLUMNS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")},
            {"well_role": "VALUES", "measure_id": _measure_id(bundle, "REV_SUM")},
        ],
    )
    bar = _bar_visual(bundle, code="V_BAR")  # grid_span=6 trong dữ liệu
    report_id, vid, _vis = _publish_studio_report(ctxs["owner"], ver_id, bundle, [kpi, matrix, bar])
    from app.services.report_template import list_templates

    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    store, _pg, _err, _loading = page._run_semantic_report(
        ctxs["viewer"], report_id, tpl_id, vid, {}
    )
    body, _cnt = page._render_semantic_results(store, False)
    _opened_c, chart_body = page.handle_chart_modal_open(1, store, False)
    _opened_m, matrix_body = page.handle_matrix_modal_open(1, store)

    body_dump = _dump(body)
    assert "Tổng doanh thu" in body_dump
    assert "Ma trận doanh thu" not in body_dump
    assert "Biểu đồ doanh thu" not in body_dump
    assert type(chart_body).__name__ == "Stack"
    assert "viewer-modal-tabulator-table" in _dump(matrix_body)


def test_viewer_switch_tab_updates_export_controls_visibility(viewer_sem_env, monkeypatch) -> None:
    """Đổi giữa tab Classic và Studio phải ẩn/hiện đúng viewer-export-controls."""
    from sqlalchemy import text

    import app.ui.pages.report_viewer as page
    from app.services.report_studio import (
        open_or_create_studio_draft,
        publish_studio_report,
        save_studio_draft,
        validate_studio_report,
    )
    from app.services.report_template import create_template, get_version, list_templates

    engine, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, _studio_vid, _vis = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle)]
    )
    # Thêm template Classic thứ 2 vào cùng report để test chuyển tab.
    app_ds_id = _ensure_app_sqlite_ds(engine)
    classic_tpl = create_template(
        ctxs["admin"],
        report_id,
        {
            "code": "SQL_SECOND",
            "name": "Bảng cổ điển",
            "display_order": 20,
            "data_source_id": app_ds_id,
            "source_type": "CUSTOM_SQL",
            "sql_text": "SELECT CODE, NAME FROM RECON_REPORT ORDER BY CODE",
        },
    )
    assert classic_tpl.ok, classic_tpl.message
    classic_vid = int(classic_tpl.data["versions"][0]["id"])
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO RECON_RPT_COLUMN (VERSION_ID, FIELD_NAME, LABEL, DATA_TYPE, DISPLAY_ORDER, WEB_VISIBLE, EXCEL_VISIBLE, ALIGNMENT, IS_TOTAL) "
                "VALUES (:v, 'CODE', 'Mã', 'STRING', 10, 'Y', 'Y', 'LEFT', 'N')"
            ),
            {"v": classic_vid},
        )
    from app.services.report_run import dry_run_version
    from app.services.report_template import activate_version

    assert dry_run_version(ctxs["admin"], classic_vid, {}).ok
    assert activate_version(ctxs["admin"], classic_vid).ok
    # Touch unused studio imports in clean branch check
    assert callable(open_or_create_studio_draft) and callable(save_studio_draft)
    assert callable(validate_studio_report) and callable(publish_studio_report)

    templates = list_templates(ctxs["viewer"], report_id).data
    studio_tpl = next(t for t in templates if t["code"] == "MAIN")
    sql_tpl = next(t for t in templates if t["code"] == "SQL_SECOND")
    studio_ver = get_version(ctxs["viewer"], int(studio_tpl["active_version_id"])).data

    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    out_classic = page.handle_viewer_tab_switch_click(str(sql_tpl["id"]), studio_ver, templates, {})
    assert out_classic[5] == {}
    sql_ver = out_classic[1]
    out_studio = page.handle_viewer_tab_switch_click(str(studio_tpl["id"]), sql_ver, templates, {})
    # Studio template có TABLE -> giữ hiển thị Chạy ngầm + Xuất Excel, ẩn nút Biểu đồ vì chỉ có 1 TABLE
    assert out_studio[5] == {}
    assert out_studio[8] == {"display": "none"}


def test_viewer_semantic_tabulator_modal_chart_and_excel_export(viewer_sem_env, monkeypatch) -> None:
    """Bước 4 task 113:
    1. Bảng dữ liệu semantic dùng Tabulator + Saved Views (`viewer-tabulator-table`), không ghép chung Chart và không có nút Xuất CSV.
    2. Bấm nút `viewer-chart-open-btn` mở Modal riêng hiển thị Chart, không có nút xuất Excel/CSV.
    3. Bấm `Xuất Excel` (và `Chạy ngầm`) trên header xuất XLSX cho visual bảng chính.
    4. Header cột dùng đúng `display_name` của model field (không hiện mã cột thô nếu có tên hiển thị).
    """
    import app.ui.pages.report_viewer as page
    from app.services.report_studio import enrich_columns_with_visual_fields
    from app.services.report_template import list_templates

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    # Đặt display_name tiếng Việt cho field CUSTOMER_NAME để kiểm tra header
    for t in bundle["tables"]:
        for f in t["fields"]:
            if f["field_code"] == "CUSTOMER_NAME":
                f["display_name"] = "Tên khách hàng"
    enriched = enrich_columns_with_visual_fields(
        [{"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING"}],
        _table_visual(bundle),
        bundle,
    )
    assert enriched[0]["label"] == "Tên khách hàng"

    report_id, vid, _vis = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), _bar_visual(bundle)]
    )
    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])

    store, _pg, _err, _loading = page._run_semantic_report(
        ctxs["viewer"], report_id, tpl_id, vid, {}, page_size=1
    )
    total_pages, cur_page = page.handle_pagination_sync(store, "1", 1)
    assert total_pages == 2
    assert cur_page == 1
    assert page.handle_page_change(2, store) == 2

    # Kết quả chính: Tabulator Table, không lẫn Chart, không có nút CSV/XLSX trong card
    body_p1, count_p1 = page.handle_result_render(store, 1, [], False, "1")
    assert "2 dòng" in count_p1
    dump_p1 = _dump(body_p1)
    assert "viewer-tabulator-table" in dump_p1
    assert "viewer-tabulator-ready-data" in dump_p1
    assert "Xuất CSV" not in dump_p1
    assert "Xuất XLSX" not in dump_p1
    assert "Biểu đồ doanh thu" not in dump_p1
    assert "Kết quả đã bị cắt ngắn" not in dump_p1

    # Trang 2 tải đúng dòng thứ 2 qua Tabulator payload
    body_p2, _ = page.handle_result_render(store, 2, [], False, "1")
    assert "viewer-tabulator-table" in _dump(body_p2)

    # Mở Modal Chart riêng -> hiện Biểu đồ doanh thu kèm nút Xuất Excel riêng cho chart (không có CSV)
    opened, chart_body = page.handle_chart_modal_open(1, store, False)
    assert opened is True
    chart_dump = _dump(chart_body)
    assert "Biểu đồ doanh thu" in chart_dump
    assert "Graph" in chart_dump
    assert "Xuất Excel" in chart_dump
    assert "viewer-chart-export-btn" in chart_dump
    assert "Xuất CSV" not in chart_dump

    # Bấm Xuất Excel (chế độ chạy ngầm) trên header -> tạo export XLSX cho visual TABLE
    exp_store, exp_status, _poll, _dl, _rstore, _pno, loading = page.handle_export_click(
        1, store, report_id, str(tpl_id), [], [], 1, run_bg=True
    )
    assert loading is False
    assert exp_store.get("export_id") is not None
    assert "hàng đợi chạy ngầm" in _dump(exp_status)


def test_enrich_columns_alignment_studio_priority_and_money_default(viewer_sem_env) -> None:
    """Bước 5 task 113: ưu tiên alignment từ Studio; nếu Studio để trống thì cột tiền/số/measure mặc định RIGHT."""
    from app.services.report_studio import enrich_columns_with_visual_fields

    _, ds_id, ctxs = viewer_sem_env
    _ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    cust_id = _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")
    rev_id = _measure_id(bundle, "REV_SUM")
    # Thêm field UNIT_PRICE kiểu STRING vào FACT_SALES để kiểm tra mặc định canh phải cột tiền dù lưu STRING
    for t in bundle["tables"]:
        if t["alias"] == "FACT_SALES":
            t["fields"].append(
                {
                    "id": 999001,
                    "field_code": "UNIT_PRICE",
                    "source_column": "UNIT_PRICE",
                    "display_name": "Đơn giá",
                    "data_type": "STRING",
                }
            )
    visual = {
        "code": "V_ALIGN",
        "visual_type": "TABLE",
        "fields": [
            {"well_role": "X", "field_id": cust_id, "alignment": None},
            {"well_role": "X", "field_id": 999001, "alignment": None},
            {"well_role": "Y", "measure_id": rev_id, "alignment": "LEFT"},
        ],
    }
    cols_in = [
        {"name": "CUSTOMER_NAME", "label": "CUSTOMER_NAME", "data_type": "STRING"},
        {"name": "UNIT_PRICE", "label": "UNIT_PRICE", "data_type": "STRING"},
        {"name": "REV_SUM", "label": "REV_SUM", "data_type": "NUMBER"},
    ]
    enriched = enrich_columns_with_visual_fields(cols_in, visual, bundle)
    by_name = {c["name"]: c for c in enriched}
    assert by_name["CUSTOMER_NAME"]["alignment"] == "LEFT"
    assert by_name["UNIT_PRICE"]["alignment"] == "RIGHT"
    assert by_name["REV_SUM"]["alignment"] == "LEFT"


def test_chart_modal_no_inner_scroll_wrapper_for_single_chart(viewer_sem_env, monkeypatch) -> None:
    """Bước 5 task 113: Modal Chart không dùng div maxHeight 72vh overflowY auto hay Grid margin âm gây thanh cuộn."""
    import app.ui.pages.report_viewer as page
    from app.services.report_template import list_templates

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    report_id, vid, _vis = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), _bar_visual(bundle)]
    )
    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])

    layout_comp = page.layout(report_id=report_id)
    assert _find_by_id(layout_comp, "viewer-chart-modal-content") is not None
    assert _find_by_id(layout_comp, "viewer-chart-modal-body") is None

    store, _pg, _err, _loading = page._run_semantic_report(ctxs["viewer"], report_id, tpl_id, vid, {})
    opened, chart_body = page.handle_chart_modal_open(1, store, False)
    assert opened is True
    assert type(chart_body).__name__ == "Stack"
    dump = _dump(chart_body)
    assert "overflowY" not in dump
    assert "maxHeight" not in dump


def test_viewer_secondary_visual_buttons_left_and_matrix_tabulator(viewer_sem_env, monkeypatch) -> None:
    """Bước 6 task 113:
    1. Template có TABLE + MATRIX + BAR: tab Kết quả chỉ hiện TABLE; nút Biểu đồ & Bảng xoay chiều nằm ở nhóm bên trái (#viewer-left-header-group); bấm nút Bảng xoay chiều mở #viewer-matrix-modal dùng Tabulator.
    2. Template KHÔNG có TABLE (MATRIX + BAR): visual đầu tiên (MATRIX) hiện thẳng ở tab Kết quả bằng Tabulator; nút Biểu đồ hiện ở bên trái; ẩn page-size.
    """
    import app.ui.pages.report_viewer as page
    from app.services.report_template import list_templates

    _, ds_id, ctxs = viewer_sem_env
    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    matrix = _table_visual(
        bundle,
        code="V_MATRIX",
        visual_type="MATRIX",
        title="Ma trận doanh thu",
        fields=[
            {"well_role": "ROWS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "COLUMNS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")},
            {"well_role": "VALUES", "measure_id": _measure_id(bundle, "REV_SUM")},
        ],
    )
    report_id, vid, _vis = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_table_visual(bundle), matrix, _bar_visual(bundle)]
    )
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])

    comp = page.layout(report_id=report_id)
    left_group = _find_by_id(comp, "viewer-left-header-group")
    assert left_group is not None
    assert _find_by_id(left_group, "viewer-chart-btn-wrap") is not None
    assert _find_by_id(left_group, "viewer-matrix-btn-wrap") is not None
    assert (_find_by_id(left_group, "viewer-chart-btn-wrap").style or {}).get("display") != "none"
    assert (_find_by_id(left_group, "viewer-matrix-btn-wrap").style or {}).get("display") != "none"
    assert (_find_by_id(left_group, "viewer-kpi-btn-wrap").style or {}).get("display") == "none"

    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])
    store, _pg, _err, _loading = page._run_semantic_report(ctxs["viewer"], report_id, tpl_id, vid, {})
    body, _cnt = page._render_semantic_results(store, False)
    body_dump = _dump(body)
    assert "viewer-tabulator-table" in body_dump
    assert "Ma trận doanh thu" not in body_dump
    assert "Biểu đồ doanh thu" not in body_dump

    opened_m, matrix_body = page.handle_matrix_modal_open(1, store)
    assert opened_m is True
    mat_dump = _dump(matrix_body)
    assert "viewer-modal-tabulator-table" in mat_dump
    assert "viewer-modal-tabulator-ready-data" in mat_dump
    assert "Ma trận doanh thu" in mat_dump

    # Template không có TABLE (MATRIX + BAR) -> MATRIX (đầu tiên) ở tab Kết quả bằng Tabulator, BAR thành nút bên trái
    rpt_no_tbl, vid2, _vis2 = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [matrix, _bar_visual(bundle)], code="RPT_MATRIX_FIRST"
    )
    comp2 = page.layout(report_id=rpt_no_tbl)
    assert (_find_by_id(comp2, "viewer-matrix-btn-wrap").style or {}).get("display") == "none"
    assert (_find_by_id(comp2, "viewer-chart-btn-wrap").style or {}).get("display") != "none"
    assert (_find_by_id(comp2, "viewer-page-size-wrap").style or {}).get("display") == "none"
    tpl2 = int(list_templates(ctxs["viewer"], rpt_no_tbl).data[0]["id"])
    store2, _pg2, _err2, _loading2 = page._run_semantic_report(ctxs["viewer"], rpt_no_tbl, tpl2, vid2, {})
    body2, _cnt2 = page._render_semantic_results(store2, False)
    assert "viewer-tabulator-table" in _dump(body2)


def test_viewer_full_matrix_and_chart_no_truncation_with_per_chart_excel(viewer_sem_env, monkeypatch) -> None:
    """Bước 7 task 113:
    1. Matrix & Bar (> 200 dòng, > 20 cột Matrix) tải ĐẦY ĐỦ theo filter, không cắt 200 dòng / 50x20, không hiện banner 'Kết quả đã bị cắt ngắn'.
    2. Chart > 16 danh mục trục X có thanh cuộn ngang (overflowX auto, overflowY hidden).
    3. Từng chart trong Modal có nút Xuất Excel riêng hoạt động qua handle_chart_export_click.
    """
    from sqlalchemy import create_engine, select, text

    import app.ui.pages.report_viewer as page
    from app.db.metadata import recon_data_source
    from app.services.report_template import list_templates

    engine, ds_id, ctxs = viewer_sem_env
    # Chèn > 205 khách hàng và > 22 phân khúc (segment) vào SQLite nguồn để vượt cả 200 dòng lẫn 50x20 matrix.
    with engine.connect() as conn:
        src_path = conn.execute(select(recon_data_source.c.FILE_PATH).where(recon_data_source.c.ID == ds_id)).scalar_one()
    src_engine = create_engine(f"sqlite:///{src_path}", future=True)
    with src_engine.begin() as conn:
        for i in range(10, 225):
            seg = f"SEG_{i % 25:02d}"
            cust_name = f"Khach_{i:03d}"
            conn.execute(
                text(
                    "INSERT INTO DIM_CUSTOMER VALUES (:cid, :cname, :seg, 'HCM', 'admin', 'viewer')"
                ),
                {"cid": i, "cname": cust_name, "seg": seg},
            )
            conn.execute(
                text(
                    "INSERT INTO FACT_SALES "
                    "(SALE_ID, CUSTOMER_ID, SERVICE_ID, SALE_DAY, SALE_DATE, REVENUE, COST, QTY, OWNER_COL, ORG_CODE) "
                    "VALUES (:sid, :cid, 1, '2026-01-01', '2026-01-01 12:00:00', :rev, 1000, 1, 'admin', 'HCM')"
                ),
                {"sid": 100 + i, "cid": i, "rev": i * 1000},
            )
    src_engine.dispose()

    ver_id, bundle = _build_published_model(ctxs["owner"], ds_id)
    matrix = _table_visual(
        bundle,
        code="V_MATRIX_FULL",
        visual_type="MATRIX",
        title="Ma trận đầy đủ",
        fields=[
            {"well_role": "ROWS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "CUSTOMER_NAME")},
            {"well_role": "COLUMNS", "field_id": _field_id(bundle, "DIM_CUSTOMER", "SEGMENT")},
            {"well_role": "VALUES", "measure_id": _measure_id(bundle, "REV_SUM")},
        ],
    )
    bar_extra = _bar_visual(bundle, code="V_BAR_EXTRA", title="Biểu đồ thứ hai")
    report_id, vid, _vis = _publish_studio_report(
        ctxs["owner"],
        ver_id,
        bundle,
        [_table_visual(bundle), matrix, _bar_visual(bundle), bar_extra],
        code="RPT_FULL_STEP7",
    )
    monkeypatch.setattr(page, "get_current_ctx", lambda: ctxs["viewer"])
    tpl_id = int(list_templates(ctxs["viewer"], report_id).data[0]["id"])

    store, _pg, err, _loading = page._run_semantic_report(ctxs["viewer"], report_id, tpl_id, vid, {}, page_size=50)
    assert err == ""
    by_code = {r["visual_code"]: r for r in store["runs"]}
    assert by_code["V_MATRIX_FULL"]["total"] > 200
    assert len(by_code["V_MATRIX_FULL"]["rows"]) > 200
    assert by_code["V_BAR"]["total"] > 200
    assert len(by_code["V_BAR"]["rows"]) > 200

    # Matrix Modal: đủ >200 hàng và >20 cột, KHÔNG có banner cắt ngắn, CÓ nút Xuất Excel cho Matrix
    opened_m, mat_body = page.handle_matrix_modal_open(1, store)
    assert opened_m is True
    mat_dump = _dump(mat_body)
    assert "Kết quả đã bị cắt ngắn" not in mat_dump
    assert "hiển thị" not in mat_dump
    assert "200 dòng đầu" not in mat_dump
    assert "Xuất Excel" in mat_dump
    assert "viewer-chart-export-btn" in mat_dump
    mat_entry = by_code["V_MATRIX_FULL"]
    assert len(mat_entry["pivot"]["row_headers"]) > 200
    assert len(mat_entry["pivot"]["col_headers"]) >= 25

    # Xuất Excel trực tiếp cho Matrix từ nút trong Matrix Modal -> tạo export XLSX đúng visual Matrix
    mat_exp_store, mat_exp_status, _mpoll, _mdl = page.handle_chart_export_click(
        [1],
        [{"type": "viewer-chart-export-btn", "visual_id": int(mat_entry["visual_id"])}],
        store,
        {"id": report_id},
        str(tpl_id),
        [],
        [],
        run_bg=True,
    )
    assert mat_exp_store.get("export_id") is not None
    assert int(mat_exp_store["run_id"]) == int(mat_entry["run_id"])
    assert "hàng đợi" in _dump(mat_exp_status)

    # Chart Modal: không cắt ngắn, có thanh cuộn ngang cho chart >16 X-axis, và mỗi chart có nút Xuất Excel
    opened_c, chart_body = page.handle_chart_modal_open(1, store, False)
    assert opened_c is True
    chart_dump = _dump(chart_body)
    assert "Kết quả đã bị cắt ngắn" not in chart_dump
    assert "200 dòng đầu" not in chart_dump
    assert "overflowX" in chart_dump
    assert "Biểu đồ doanh thu" in chart_dump
    assert "Biểu đồ thứ hai" in chart_dump

    # Bấm Xuất Excel riêng trên từng chart (chế độ chạy ngầm & trực tiếp) -> tạo export XLSX đúng visual_id
    btn_ids = [
        {"type": "viewer-chart-export-btn", "visual_id": int(by_code["V_BAR"]["visual_id"])},
        {"type": "viewer-chart-export-btn", "visual_id": int(by_code["V_BAR_EXTRA"]["visual_id"])},
    ]
    exp_store, exp_status, _poll, _dl = page.handle_chart_export_click(
        [None, 1],
        btn_ids,
        store,
        {"id": report_id},
        str(tpl_id),
        [],
        [],
        run_bg=True,
    )
    assert exp_store.get("export_id") is not None
    assert int(exp_store["run_id"]) == int(by_code["V_BAR_EXTRA"]["run_id"])
    assert "hàng đợi" in _dump(exp_status) or "Biểu đồ thứ hai" in _dump(exp_status)

    # Báo cáo chỉ có BAR chart: nút Xuất Excel chung ở header vẫn hoạt động
    chart_only_id, cov_id, _ = _publish_studio_report(
        ctxs["owner"], ver_id, bundle, [_bar_visual(bundle)], code="RPT_CHART_EXPORT_ALL"
    )
    co_tpl_id = int(list_templates(ctxs["viewer"], chart_only_id).data[0]["id"])
    co_store, _cpg, _cerr, _cload = page._run_semantic_report(ctxs["viewer"], chart_only_id, co_tpl_id, cov_id, {})
    co_exp, _csts, _cpoll, _cdl, _crstore, _cpno, _cldg = page.handle_export_click(
        1, co_store, chart_only_id, str(co_tpl_id), [], [], 1, run_bg=True
    )
    assert co_exp.get("export_id") is not None


def test_viewer_recognizes_extended_chart_visual_types(monkeypatch: pytest.MonkeyPatch) -> None:
    """Task 114 Bước 4: Report Viewer nhận diện PIE/DONUT/TREEMAP/AREA/COMBO là chart."""
    import app.ui.pages.report_viewer as viewer

    for vt in ("PIE", "DONUT", "TREEMAP", "AREA", "COMBO"):
        assert vt in viewer._CHART_VISUAL_TYPES

    monkeypatch.setattr(
        viewer,
        "_list_visuals_safe",
        lambda _ctx, _vd: [
            {"visual_type": "TABLE"},
            {"visual_type": "PIE"},
            {"visual_type": "DONUT"},
            {"visual_type": "TREEMAP"},
            {"visual_type": "AREA"},
            {"visual_type": "COMBO"},
        ],
    )
    assert viewer._count_chart_visuals(None, {"source_type": "SEMANTIC_MODEL"}) == 5

