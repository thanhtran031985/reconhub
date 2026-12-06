"""Unit & integration tests cho Dataset Service — Bước 3 Task 120 (TDD: test viết trước)."""

from __future__ import annotations

import io
import zipfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import xlsxwriter
from sqlalchemy import Engine, create_engine, select

from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_data_source,
    recon_dataset,
    recon_ingest_batch,
    recon_user,
)
from app.engine.catalog import invalidate_catalog_cache, list_columns, list_tables
from app.engine.dataset_recon_reader import read_dataset_for_recon
from app.schemas.errors import ErrorCode
from app.services.dataset import (
    add_dataset_column,
    create_dataset,
    ensure_internal_dataset_source,
    get_dataset_detail,
    ingest_dataset_upload,
    ingest_records_or_df_to_dataset,
    list_active_dataset_options,
    list_datasets,
    list_ingest_batches,
    preview_dataset_upload,
    query_dataset_sample,
    rollback_ingest_batch,
    update_dataset,
)
from app.services.semantic_model import add_table_to_draft, create_model


def _make_xlsx_bytes(rows: list[list[Any]], sheet_name: str = "Sheet1") -> bytes:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    ws = wb.add_worksheet(sheet_name)
    for r_idx, row in enumerate(rows):
        ws.write_row(r_idx, 0, row)
    wb.close()
    return buf.getvalue()


def _sales_create_payload(code: str = "SALES_DAILY") -> dict[str, Any]:
    return {
        "code": code,
        "name": f"Doanh thu {code}",
        "description": "Bảng doanh thu chuẩn",
        "default_write_mode": "UPSERT",
        "business_keys": ["ORDER_ID"],
        "partition_col": "TX_DATE",
        "org_col": "ORG_CODE",
        "columns": [
            {
                "col_name": "ORDER_ID",
                "label": "Mã đơn hàng",
                "data_type": "STRING",
                "max_length": 60,
                "is_required": True,
                "is_business_key": True,
            },
            {
                "col_name": "ORG_CODE",
                "label": "Mã đơn vị",
                "data_type": "STRING",
                "max_length": 30,
                "is_required": True,
                "norm_rules": ["trim", "upper"],
            },
            {
                "col_name": "TX_DATE",
                "label": "Ngày giao dịch",
                "data_type": "DATE",
                "is_required": True,
            },
            {
                "col_name": "CREATED_TS",
                "label": "Thời điểm tạo",
                "data_type": "DATETIME",
                "is_required": False,
            },
            {
                "col_name": "AMOUNT",
                "label": "Số tiền",
                "data_type": "NUMBER",
                "precision": 28,
                "scale": 6,
                "is_required": True,
            },
        ],
    }


@pytest.fixture
def ds_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Engine, dict[str, Ctx]]:
    invalidate_catalog_cache()
    db_file = tmp_path / "dataset_svc_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-key-123456789")

    from app.core.config import get_settings
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    get_settings.cache_clear()
    engine = create_engine(db_url)
    metadata.create_all(engine)

    for mod_path in (
        "app.db.engine",
        "app.services.perm",
        "app.services.menu_sync",
        "app.engine.catalog",
        "app.engine.dataset_recon_reader",
        "app.services.semantic_model",
        "app.services.dataset",
    ):
        monkeypatch.setattr(f"{mod_path}.get_recon_engine", lambda: engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        for uid, uname in [(1, "admin"), (2, "owner"), (3, "operator"), (4, "viewer")]:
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

    seed_perm_basics(
        engine,
        {
            1: ["ADMIN"],
            2: ["TEMPLATE_OWNER"],
            3: ["OPERATOR"],
            4: ["VIEWER"],
        },
    )
    clear_perm_cache()

    ctxs = {
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
        "owner": Ctx(user_id=2, username="owner", full_name="Owner", roles=[Role.TEMPLATE_OWNER]),
        "operator": Ctx(user_id=3, username="operator", full_name="Operator", roles=[Role.OPERATOR]),
        "viewer": Ctx(user_id=4, username="viewer", full_name="Viewer", roles=[Role.VIEWER]),
    }
    return engine, ctxs


# ---------------------------------------------------------------------------
# 1. RBAC across all 4 roles
# ---------------------------------------------------------------------------


def test_dataset_rbac_across_4_roles(ds_env: tuple[Engine, dict[str, Ctx]]) -> None:
    _, ctxs = ds_env
    admin = ctxs["admin"]
    owner = ctxs["owner"]
    operator = ctxs["operator"]
    viewer = ctxs["viewer"]

    # VIEWER denied everything on datasets menu
    assert list_datasets(viewer).code == ErrorCode.FORBIDDEN
    assert list_active_dataset_options(viewer).code == ErrorCode.FORBIDDEN
    assert create_dataset(viewer, _sales_create_payload("V_BAD")).code == ErrorCode.FORBIDDEN
    assert ensure_internal_dataset_source(viewer).code == ErrorCode.FORBIDDEN

    # OPERATOR denied schema mutations & rollback
    assert create_dataset(operator, _sales_create_payload("OP_BAD")).code == ErrorCode.FORBIDDEN
    assert ensure_internal_dataset_source(operator).code == ErrorCode.FORBIDDEN

    # TEMPLATE_OWNER and ADMIN allowed schema creation & updates
    r_owner = create_dataset(owner, _sales_create_payload("OWNER_DS"))
    assert r_owner.ok is True and r_owner.data is not None
    ds_id = int(r_owner.data["id"])

    r_admin = create_dataset(admin, _sales_create_payload("ADMIN_DS"))
    assert r_admin.ok is True

    assert update_dataset(operator, ds_id, {"name": "Blocked"}).code == ErrorCode.FORBIDDEN
    assert (
        add_dataset_column(operator, ds_id, {"col_name": "EXTRA", "label": "Extra", "data_type": "STRING"}).code
        == ErrorCode.FORBIDDEN
    )

    assert update_dataset(owner, ds_id, {"name": "Owner Updated"}).ok is True
    assert add_dataset_column(admin, ds_id, {"col_name": "EXTRA", "label": "Extra", "data_type": "STRING"}).ok is True

    # OPERATOR CAN list, view detail, preview, upload/ingest, and query sample!
    r_list = list_datasets(operator)
    assert r_list.ok is True and len(r_list.data or []) == 2

    r_opts = list_active_dataset_options(operator)
    assert r_opts.ok is True and len(r_opts.data or []) == 2

    r_detail = get_dataset_detail(operator, ds_id)
    assert r_detail.ok is True and r_detail.data is not None
    assert r_detail.data["name"] == "Owner Updated"

    csv_bytes = (
        b"ORDER_ID,ORG_CODE,TX_DATE,CREATED_TS,AMOUNT,EXTRA\nORD1,hcm,2026-03-01,2026-03-01 08:00:00,125000.50,note1\n"
    )
    r_prev = preview_dataset_upload(operator, ds_id, "sales.csv", csv_bytes)
    assert r_prev.ok is True and r_prev.data is not None
    assert r_prev.data["valid_rows"] == 1

    r_ing = ingest_dataset_upload(operator, ds_id, "sales.csv", csv_bytes, write_mode="APPEND")
    assert r_ing.ok is True and r_ing.data is not None
    batch_id = int(r_ing.data["batch"]["id"])

    r_sample = query_dataset_sample(operator, ds_id, limit=10)
    assert r_sample.ok is True and r_sample.data is not None
    assert len(r_sample.data["rows"]) == 1
    assert r_sample.data["rows"][0]["ORG_CODE"] == "HCM"

    # OPERATOR denied rollback; TEMPLATE_OWNER allowed rollback
    assert rollback_ingest_batch(operator, batch_id).code == ErrorCode.FORBIDDEN
    assert get_dataset_detail(viewer, ds_id).code == ErrorCode.FORBIDDEN
    assert preview_dataset_upload(viewer, ds_id, "sales.csv", csv_bytes).code == ErrorCode.FORBIDDEN
    assert ingest_dataset_upload(viewer, ds_id, "sales.csv", csv_bytes).code == ErrorCode.FORBIDDEN
    assert query_dataset_sample(viewer, ds_id).code == ErrorCode.FORBIDDEN
    assert rollback_ingest_batch(viewer, batch_id).code == ErrorCode.FORBIDDEN

    r_rb = rollback_ingest_batch(owner, batch_id)
    assert r_rb.ok is True and r_rb.data is not None
    assert r_rb.data["batch"]["status"] == "ROLLED_BACK"


# ---------------------------------------------------------------------------
# 2. File Upload Security Guards (>50MB, disallowed ext, magic bytes, binary CSV)
# ---------------------------------------------------------------------------


def test_upload_security_guards(ds_env: tuple[Engine, dict[str, Ctx]]) -> None:
    _, ctxs = ds_env
    owner = ctxs["owner"]
    operator = ctxs["operator"]

    ds_res = create_dataset(owner, _sales_create_payload("SEC_DS"))
    assert ds_res.ok and ds_res.data is not None
    ds_id = int(ds_res.data["id"])

    # 1. File > 50 MB -> FILE_TOO_LARGE
    huge_payload = b"A" * (50 * 1024 * 1024 + 1)
    assert preview_dataset_upload(operator, ds_id, "huge.csv", huge_payload).code == ErrorCode.FILE_TOO_LARGE
    assert ingest_dataset_upload(operator, ds_id, "huge.csv", huge_payload).code == ErrorCode.FILE_TOO_LARGE

    # 2. Disallowed extensions (.exe, .xlsm macro, .xls) -> FILE_TYPE_NOT_ALLOWED
    for bad_name in ("malware.exe", "macro.xlsm", "legacy.xls", "script.bat"):
        assert preview_dataset_upload(operator, ds_id, bad_name, b"ORDER_ID\n1").code == ErrorCode.FILE_TYPE_NOT_ALLOWED
        assert ingest_dataset_upload(operator, ds_id, bad_name, b"ORDER_ID\n1").code == ErrorCode.FILE_TYPE_NOT_ALLOWED

    # 3. Fake .xlsx without PK\x03\x04 magic bytes -> FILE_TYPE_NOT_ALLOWED
    fake_xlsx = b"NOT_A_ZIP_HEADER_123456"
    assert preview_dataset_upload(operator, ds_id, "fake.xlsx", fake_xlsx).code == ErrorCode.FILE_TYPE_NOT_ALLOWED
    assert ingest_dataset_upload(operator, ds_id, "fake.xlsx", fake_xlsx).code == ErrorCode.FILE_TYPE_NOT_ALLOWED

    # 4. Renamed macro .xlsm disguised as .xlsx containing vbaProject.bin -> FILE_TYPE_NOT_ALLOWED
    macro_zip_buf = io.BytesIO()
    with zipfile.ZipFile(macro_zip_buf, "w") as zf:
        zf.writestr("xl/vbaProject.bin", b"VBA_MACRO_PAYLOAD")
    macro_xlsx = macro_zip_buf.getvalue()
    assert preview_dataset_upload(operator, ds_id, "disguised.xlsx", macro_xlsx).code == ErrorCode.FILE_TYPE_NOT_ALLOWED

    # 5. Binary / null-byte .csv -> FILE_TYPE_NOT_ALLOWED
    null_csv = b"ORDER_ID,AMOUNT\nORD1,\x00100.50\n"
    assert preview_dataset_upload(operator, ds_id, "null.csv", null_csv).code == ErrorCode.FILE_TYPE_NOT_ALLOWED
    assert ingest_dataset_upload(operator, ds_id, "null.csv", null_csv).code == ErrorCode.FILE_TYPE_NOT_ALLOWED


# ---------------------------------------------------------------------------
# 3. Create Dataset, Internal DataSource Idempotency, Concurrency & Audit Log
# ---------------------------------------------------------------------------


def test_create_update_dataset_internal_ds_and_audit(ds_env: tuple[Engine, dict[str, Ctx]]) -> None:
    engine, ctxs = ds_env
    admin = ctxs["admin"]

    r1 = create_dataset(admin, _sales_create_payload("DTP_SALES"))
    assert r1.ok and r1.data is not None
    ds_id = int(r1.data["id"])
    internal_ds_id = int(r1.data["internal_data_source_id"])

    # Duplicate code rejected with DATASET_CODE_EXISTS
    r_dup = create_dataset(admin, _sales_create_payload("DTP_SALES"))
    assert not r_dup.ok and r_dup.code == ErrorCode.DATASET_CODE_EXISTS

    # Idempotent ensure_internal_dataset_source returns the exact same DS ID
    r_ens = ensure_internal_dataset_source(admin)
    assert r_ens.ok and r_ens.data is not None
    assert int(r_ens.data["id"]) == internal_ds_id
    assert r_ens.data["purpose"] == "DATASET"
    assert r_ens.data["name"] == "RECON_APP_DATASET"

    # Optimistic concurrency on update_dataset
    r_upd_ok = update_dataset(admin, ds_id, {"name": "DTP Sales v2", "expected_row_version": 1})
    assert r_upd_ok.ok and r_upd_ok.data is not None
    assert r_upd_ok.data["row_version"] == 2

    r_stale = update_dataset(admin, ds_id, {"name": "Stale", "expected_row_version": 1})
    assert not r_stale.ok and r_stale.code == ErrorCode.STALE_DATA

    # Verify RECON_AUDIT_LOG recorded CREATE and UPDATE in same transactions
    with engine.connect() as conn:
        ds_sources = conn.execute(
            select(recon_data_source).where(recon_data_source.c.NAME == "RECON_APP_DATASET")
        ).fetchall()
        assert len(ds_sources) == 1

        audits = conn.execute(
            select(recon_audit_log.c.ENTITY, recon_audit_log.c.ACTION)
            .where(recon_audit_log.c.ENTITY == "RECON_DATASET")
            .where(recon_audit_log.c.ENTITY_ID == str(ds_id))
            .order_by(recon_audit_log.c.ID)
        ).fetchall()
        assert [str(a[1]) for a in audits] == ["CREATE", "UPDATE"]


# ---------------------------------------------------------------------------
# 4. All 4 Write Modes, Batch Counts, ROW_COUNT_CACHED, Flow Helper & Rollback
# ---------------------------------------------------------------------------


def test_ingest_all_4_write_modes_flow_helper_and_rollback_rules(ds_env: tuple[Engine, dict[str, Ctx]]) -> None:
    engine, ctxs = ds_env
    owner = ctxs["owner"]
    operator = ctxs["operator"]

    r_ds = create_dataset(owner, _sales_create_payload("MULTI_MODE"))
    assert r_ds.ok and r_ds.data is not None
    ds_id = int(r_ds.data["id"])

    # 1. APPEND batch 1 (.csv) & APPEND batch 2 (.xlsx)
    csv_b1 = (
        b"ORDER_ID;ORG_CODE;TX_DATE;CREATED_TS;AMOUNT\n"
        b"O_JAN_1;hcm;2026-01-10;2026-01-10 08:00:00;100.50\n"
        b"O_FEB_1;hn;2026-02-05;2026-02-05 09:00:00;200.25\n"
    )
    b1 = ingest_dataset_upload(operator, ds_id, "jan_feb.csv", csv_b1, write_mode="APPEND")
    assert b1.ok and b1.data is not None
    assert b1.data["batch"]["inserted_rows"] == 2
    assert b1.data["row_count_cached"] == 2
    b1_id = int(b1.data["batch"]["id"])
    b1_sample = query_dataset_sample(operator, ds_id, batch_id=b1_id)
    assert b1_sample.ok and b1_sample.data is not None and b1_sample.data["total_rows"] == 2

    xlsx_b2 = _make_xlsx_bytes(
        [
            ["ORDER_ID", "ORG_CODE", "TX_DATE", "CREATED_TS", "AMOUNT"],
            ["O_FEB_2", "dn", "2026-02-15", "2026-02-15 10:00:00", "300.75"],
        ]
    )
    b2 = ingest_dataset_upload(operator, ds_id, "feb2.xlsx", xlsx_b2, write_mode="APPEND")
    assert b2.ok and b2.data is not None
    assert b2.data["row_count_cached"] == 3
    b2_id = int(b2.data["batch"]["id"])

    # Rollback APPEND batch 2 -> deletes O_FEB_2, updates ROW_COUNT_CACHED to 2, marks ROLLED_BACK
    rb2 = rollback_ingest_batch(owner, b2_id)
    assert rb2.ok and rb2.data is not None
    assert rb2.data["batch"]["status"] == "ROLLED_BACK"
    assert rb2.data["row_count_cached"] == 2

    # Rolling back an already-rolled-back batch -> INGEST_ROLLBACK_NOT_ALLOWED
    rb2_again = rollback_ingest_batch(owner, b2_id)
    assert not rb2_again.ok and rb2_again.code == ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED
    assert rollback_ingest_batch(owner, 999999).code == ErrorCode.INGEST_BATCH_NOT_FOUND

    # 2. Internal helper ingest_records_or_df_to_dataset with source_type='REST_API' & UPSERT
    api_summary = ingest_records_or_df_to_dataset(
        ds_id,
        [
            {"ORDER_ID": "O_FEB_1", "ORG_CODE": "hn", "TX_DATE": "2026-02-05", "AMOUNT": "999.00"},
            {"ORDER_ID": "O_MAR_1", "ORG_CODE": "ct", "TX_DATE": "2026-03-10", "AMOUNT": "400.00"},
        ],
        actor="worker_flow",
        source_type="REST_API",
        source_ref="FLOW_ERP_SYNC",
        flow_id=42,
        write_mode="UPSERT",
        dedup_policy="LAST_WINS",
        engine=engine,
    )
    assert api_summary["batch"]["source_type"] == "REST_API"
    assert api_summary["batch"]["flow_id"] == 42
    assert api_summary["batch"]["updated_rows"] == 1
    assert api_summary["batch"]["inserted_rows"] == 1
    assert api_summary["row_count_cached"] == 3
    upsert_batch_id = int(api_summary["batch"]["id"])

    # Rollback on UPSERT batch rejected with INGEST_ROLLBACK_NOT_ALLOWED
    assert rollback_ingest_batch(owner, upsert_batch_id).code == ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED

    # 3. Internal helper with source_type='WEBHOOK' & REPLACE_RANGE on February
    wh_summary = ingest_records_or_df_to_dataset(
        ds_id,
        [
            {"ORDER_ID": "O_FEB_REPL", "ORG_CODE": "hcm", "TX_DATE": date(2026, 2, 20), "AMOUNT": Decimal("750.00")},
        ],
        actor="webhook_worker",
        source_type="WEBHOOK",
        source_ref="EVT_001",
        write_mode="REPLACE_RANGE",
        range_from="2026-02-01",
        range_to="2026-02-28",
        engine=engine,
    )
    assert wh_summary["batch"]["deleted_rows"] == 1  # O_FEB_1 deleted; O_JAN_1 & O_MAR_1 preserved
    assert wh_summary["batch"]["inserted_rows"] == 1
    assert wh_summary["row_count_cached"] == 3
    range_batch_id = int(wh_summary["batch"]["id"])
    assert rollback_ingest_batch(owner, range_batch_id).code == ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED

    # 4. TRUNCATE_LOAD upload replaces all 3 rows with 1 row
    trunc_csv = b"ORDER_ID,ORG_CODE,TX_DATE,AMOUNT\nMASTER_ONLY,HCM,2026-04-01,8888.88\n"
    b_trunc = ingest_dataset_upload(operator, ds_id, "master.csv", trunc_csv, write_mode="TRUNCATE_LOAD")
    assert b_trunc.ok and b_trunc.data is not None
    assert b_trunc.data["batch"]["deleted_rows"] == 3
    assert b_trunc.data["batch"]["inserted_rows"] == 1
    assert b_trunc.data["row_count_cached"] == 1
    trunc_batch_id = int(b_trunc.data["batch"]["id"])
    assert rollback_ingest_batch(owner, trunc_batch_id).code == ErrorCode.INGEST_ROLLBACK_NOT_ALLOWED

    # 5. Row validation error handling (strict default rejects & logs FAILED batch; partial mode records REJECTED_ROWS)
    bad_csv = b"ORDER_ID,ORG_CODE,TX_DATE,AMOUNT\nGOOD_1,HCM,2026-04-02,50.00\nBAD_1,HCM,2026-04-02,NOT_A_NUM\n"
    b_strict = ingest_dataset_upload(operator, ds_id, "bad.csv", bad_csv, write_mode="APPEND")
    assert not b_strict.ok and b_strict.code == ErrorCode.DATASET_INVALID_SCHEMA

    b_partial = ingest_dataset_upload(
        operator,
        ds_id,
        "partial.csv",
        bad_csv,
        write_mode="APPEND",
        reject_on_row_errors=False,
    )
    assert b_partial.ok and b_partial.data is not None
    assert b_partial.data["batch"]["total_rows"] == 2
    assert b_partial.data["batch"]["inserted_rows"] == 1
    assert b_partial.data["batch"]["rejected_rows"] == 1
    assert b_partial.data["row_count_cached"] == 2

    batches_res = list_ingest_batches(operator, ds_id)
    assert batches_res.ok and len(batches_res.data or []) >= 6

    with engine.connect() as conn:
        ds_row = conn.execute(select(recon_dataset).where(recon_dataset.c.ID == ds_id)).mappings().one()
        assert int(ds_row["ROW_COUNT_CACHED"]) == 2
        assert ds_row["LAST_INGESTED_AT"] is not None

        failed_batches = (
            conn.execute(
                select(recon_ingest_batch)
                .where(recon_ingest_batch.c.DATASET_ID == ds_id)
                .where(recon_ingest_batch.c.STATUS == "FAILED")
            )
            .mappings()
            .all()
        )
        assert len(failed_batches) == 1
        assert int(failed_batches[0]["REJECTED_ROWS"]) == 1


# ---------------------------------------------------------------------------
# 5. End-to-End Integration: Catalog Isolation, Semantic Model & Recon Reader
# ---------------------------------------------------------------------------


def test_end_to_end_catalog_semantic_model_and_recon_reader(ds_env: tuple[Engine, dict[str, Ctx]]) -> None:
    engine, ctxs = ds_env
    owner = ctxs["owner"]
    operator = ctxs["operator"]

    r_ds = create_dataset(owner, _sales_create_payload("E2E_INV"))
    assert r_ds.ok and r_ds.data is not None
    ds_id = int(r_ds.data["id"])
    internal_ds_id = int(r_ds.data["internal_data_source_id"])

    csv_payload = (
        b"ORDER_ID,ORG_CODE,TX_DATE,CREATED_TS,AMOUNT\n"
        b"INV_01,hcm,2026-03-01,2026-03-01 09:00:00,1500000.25\n"
        b"INV_02,hn,2026-03-02,2026-03-02 10:30:00,2500000.75\n"
    )
    r_ing = ingest_dataset_upload(operator, ds_id, "inv.csv", csv_payload, write_mode="APPEND")
    assert r_ing.ok

    # A. Catalog sees ONLY RECON_DS_E2E_INV and NEVER RECON_USER / RECON_AUDIT_LOG
    tables = list_tables(internal_ds_id)
    table_names = [t["name"] for t in tables]
    assert table_names == ["RECON_DS_E2E_INV"]
    assert "RECON_USER" not in table_names
    assert list_columns(internal_ds_id, "main", "RECON_USER") == []

    cols = list_columns(internal_ds_id, "main", "RECON_DS_E2E_INV")
    assert [c["name"] for c in cols] == ["ORDER_ID", "ORG_CODE", "TX_DATE", "CREATED_TS", "AMOUNT"]

    # B. Semantic Model creates & adds RECON_DS_E2E_INV cleanly on RECON_APP_DATASET
    m_res = create_model(
        owner,
        {
            "code": "SM_E2E_INV",
            "name": "Mô hình Hóa đơn Dataset",
            "data_source_id": internal_ds_id,
        },
    )
    assert m_res.ok and m_res.data is not None
    draft_ver_id = int(m_res.data["draft_version"]["id"])

    t_res = add_table_to_draft(
        owner,
        draft_ver_id,
        {
            "source_object": "RECON_DS_E2E_INV",
            "object_type": "TABLE",
            "alias": "INV",
        },
    )
    assert t_res.ok and t_res.data is not None
    field_types = {f["source_column"]: f["data_type"] for f in t_res.data["fields"]}
    assert field_types == {
        "ORDER_ID": "STRING",
        "ORG_CODE": "STRING",
        "TX_DATE": "DATE",
        "CREATED_TS": "DATETIME",
        "AMOUNT": "NUMBER",
    }

    # C. Recon reader reads ingested rows accurately
    recon_df = read_dataset_for_recon("RECON_DS_E2E_INV", engine=engine)
    assert recon_df.height == 2
    assert "__row_no" in recon_df.columns
    assert recon_df["ORDER_ID"].to_list() == ["INV_01", "INV_02"]
    assert recon_df["ORG_CODE"].to_list() == ["HCM", "HN"]
    assert recon_df["AMOUNT"].to_list() == ["1500000.25", "2500000.75"]


def test_max_columns_cap_and_no_disk_write_on_404_or_inactive_upload(
    ds_env: tuple[Engine, dict[str, Ctx]],
) -> None:
    _, ctxs = ds_env
    owner = ctxs["owner"]
    operator = ctxs["operator"]

    from app.core.config import get_settings

    datasets_storage = Path(get_settings().RECON_STORAGE_DIR) / "datasets"

    # 1. Uploading to 404 dataset writes ZERO files to storage/datasets/
    csv_ok = b"C1\nval1\n"
    r_404 = ingest_dataset_upload(operator, 999999, "orphan.csv", csv_ok)
    assert not r_404.ok and r_404.code == ErrorCode.DATASET_NOT_FOUND
    assert not datasets_storage.exists() or list(datasets_storage.iterdir()) == []

    # 2. Create 100-column dataset -> adding 101st column rejected by MAX_DATASET_COLUMNS
    cols_100 = [{"col_name": f"COL_{i:03d}", "label": f"Cột {i}", "data_type": "STRING"} for i in range(1, 101)]
    r_max = create_dataset(
        owner,
        {
            "code": "MAX_COLS_DS",
            "name": "100 Columns Dataset",
            "default_write_mode": "APPEND",
            "columns": cols_100,
        },
    )
    assert r_max.ok and r_max.data is not None
    max_ds_id = int(r_max.data["id"])

    r_101 = add_dataset_column(owner, max_ds_id, {"col_name": "COL_101", "label": "Cột 101", "data_type": "STRING"})
    assert not r_101.ok and r_101.code == ErrorCode.DATASET_INVALID_SCHEMA

    # 3. Deactivate dataset -> ingest_dataset_upload rejected BEFORE writing file to storage/datasets/
    assert update_dataset(owner, max_ds_id, {"is_active": False}).ok
    r_inact = ingest_dataset_upload(operator, max_ds_id, "blocked.csv", b"COL_001\nx\n")
    assert not r_inact.ok and r_inact.code == ErrorCode.VALIDATION_ERROR
    assert not datasets_storage.exists() or list(datasets_storage.iterdir()) == []
