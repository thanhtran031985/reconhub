"""Unit tests cho Step 3 Task 1015: Dataset Soft-Delete, CRUD mở rộng, Out-of-Order & Multi-Target Cha–Con nguyên tử."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, text

from app.engine.dataset_ddl import (
    build_create_dataset_table_ddls,
    create_physical_dataset_table,
    ensure_dataset_lifecycle_columns,
)
from app.engine.dataset_writer import (
    MultiTargetWriteSpec,
    compare_event_version,
    execute_multi_target_write,
    fetch_existing_key_states,
    write_dataframe_to_dataset,
)
from app.schemas.dataset import (
    RESERVED_DATASET_COLUMNS,
    DatasetColSpec,
    DatasetCreateDTO,
    DatasetDataType,
    DedupPolicy,
    WriteMode,
)
from app.schemas.errors import ServiceError


@pytest.fixture
def sqlite_engine(tmp_path: Path) -> Engine:
    db_path = tmp_path / "ds_crud_parent_child.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    yield engine
    engine.dispose()


def _order_header_cols() -> list[DatasetColSpec]:
    return [
        DatasetColSpec(
            col_name="ORDER_ID",
            label="Mã đơn hàng",
            data_type=DatasetDataType.STRING,
            max_length=60,
            is_required=True,
            is_business_key=True,
        ),
        DatasetColSpec(
            col_name="CUSTOMER_CODE",
            label="Mã khách hàng",
            data_type=DatasetDataType.STRING,
            max_length=40,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="TOTAL_AMOUNT",
            label="Tổng tiền",
            data_type=DatasetDataType.NUMBER,
            precision=28,
            scale=6,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="NOTE",
            label="Ghi chú",
            data_type=DatasetDataType.STRING,
            max_length=200,
            is_required=False,
        ),
    ]


def _order_line_cols() -> list[DatasetColSpec]:
    return [
        DatasetColSpec(
            col_name="ORDER_ID",
            label="Mã đơn hàng",
            data_type=DatasetDataType.STRING,
            max_length=60,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="LINE_NO",
            label="Số dòng",
            data_type=DatasetDataType.NUMBER,
            precision=10,
            scale=0,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="SKU_CODE",
            label="Mã hàng",
            data_type=DatasetDataType.STRING,
            max_length=60,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="LINE_AMOUNT",
            label="Thành tiền",
            data_type=DatasetDataType.NUMBER,
            precision=28,
            scale=6,
            is_required=True,
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Reserved Columns, Lifecycle DDL & Legacy Upgrade
# ---------------------------------------------------------------------------


def test_reserved_lifecycle_columns_and_oracle_ddl() -> None:
    assert {"__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION"} <= RESERVED_DATASET_COLUMNS

    for reserved in ("__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION"):
        with pytest.raises(ValidationError):
            DatasetColSpec(col_name=reserved, label="Forbidden", data_type="STRING")

    ddls = build_create_dataset_table_ddls(
        "RECON_DS_O2C_ORDER",
        _order_header_cols(),
        business_keys=["ORDER_ID"],
        dialect="ORACLE",
    )
    create_sql = ddls[0]
    assert '"__IS_DELETED" VARCHAR2(1) DEFAULT \'N\' NOT NULL' in create_sql
    assert '"__DELETED_AT" TIMESTAMP' in create_sql
    assert '"__EVENT_VERSION" VARCHAR2(128)' in create_sql


def test_ensure_dataset_lifecycle_columns_upgrades_legacy_table_idempotently(sqlite_engine: Engine) -> None:
    legacy_table = "RECON_DS_LEGACY_ORD"
    with sqlite_engine.begin() as conn:
        conn.execute(
            text(
                f"""
                CREATE TABLE "{legacy_table}" (
                    "__ID" INTEGER PRIMARY KEY AUTOINCREMENT,
                    "__BATCH_ID" INTEGER NOT NULL,
                    "__ROW_NO" INTEGER NOT NULL,
                    "__INGESTED_AT" TIMESTAMP NOT NULL,
                    "__UPDATED_AT" TIMESTAMP,
                    "ORDER_ID" VARCHAR(60) NOT NULL,
                    "TOTAL_AMOUNT" NUMERIC(28, 6) NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                f"""
                INSERT INTO "{legacy_table}"
                ("__BATCH_ID", "__ROW_NO", "__INGESTED_AT", "__UPDATED_AT", "ORDER_ID", "TOTAL_AMOUNT")
                VALUES (1, 1, '2026-03-01 00:00:00', NULL, 'OLD-1', 100)
                """
            )
        )

    added_first = ensure_dataset_lifecycle_columns(sqlite_engine, legacy_table)
    assert added_first == ["__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION"]

    # Idempotent on second call
    added_second = ensure_dataset_lifecycle_columns(sqlite_engine, legacy_table)
    assert added_second == []

    with sqlite_engine.connect() as conn:
        cols = [str(r[1]) for r in conn.execute(text(f'PRAGMA table_info("{legacy_table}")')).fetchall()]
        assert "__IS_DELETED" in cols
        assert "__DELETED_AT" in cols
        assert "__EVENT_VERSION" in cols

        row = conn.execute(
            text(f'SELECT "ORDER_ID", "__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION" FROM "{legacy_table}"')
        ).mappings().one()
        assert row["ORDER_ID"] == "OLD-1"
        assert row["__IS_DELETED"] == "N"
        assert row["__DELETED_AT"] is None
        assert row["__EVENT_VERSION"] is None


# ---------------------------------------------------------------------------
# 2. INSERT, UPDATE, UPSERT, SOFT_DELETE, HARD_DELETE
# ---------------------------------------------------------------------------


def test_crud_insert_update_upsert_soft_delete_and_hard_delete(sqlite_engine: Engine) -> None:
    cols = _order_header_cols()
    dto = DatasetCreateDTO(
        code="O2C_CRUD",
        name="O2C CRUD Test",
        columns=cols,
        business_keys=["ORDER_ID"],
    )
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    t1 = datetime(2026, 3, 1, 8, 0, 0)
    df_ins = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-1", "ORD-2"],
            "CUSTOMER_CODE": ["CUST-A", "CUST-B"],
            "TOTAL_AMOUNT": [Decimal("100.00"), Decimal("200.00")],
            "NOTE": ["Initial 1", "Initial 2"],
        }
    )
    s_ins = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_ins,
        batch_id=1,
        write_mode="INSERT",
        ingested_at=t1,
        event_versions=["1", "1"],
    )
    assert s_ins.inserted_rows == 2
    assert s_ins.write_mode == WriteMode.APPEND

    # UPDATE existing + ignore missing key (partial columns: only ORDER_ID + TOTAL_AMOUNT)
    t2 = datetime(2026, 3, 1, 9, 0, 0)
    df_upd = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-1", "ORD-MISSING"],
            "TOTAL_AMOUNT": [Decimal("150.50"), Decimal("999.00")],
        }
    )
    s_upd = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_upd,
        batch_id=2,
        write_mode="UPDATE",
        business_keys=["ORDER_ID"],
        ingested_at=t2,
        event_versions=["2", "2"],
    )
    assert s_upd.updated_rows == 1
    assert s_upd.inserted_rows == 0

    with sqlite_engine.connect() as conn:
        r1 = conn.execute(
            text(
                f'SELECT "CUSTOMER_CODE", "TOTAL_AMOUNT", "NOTE", "__EVENT_VERSION", "__IS_DELETED" '
                f'FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-1\''
            )
        ).mappings().one()
        assert r1["CUSTOMER_CODE"] == "CUST-A"  # untouched required col preserved
        assert Decimal(str(r1["TOTAL_AMOUNT"])) == Decimal("150.50")
        assert r1["NOTE"] == "Initial 1"  # omitted nullable col preserved
        assert r1["__EVENT_VERSION"] == "2"
        assert r1["__IS_DELETED"] == "N"

    # SOFT_DELETE ORD-1 (key-only DataFrame)
    t3 = datetime(2026, 3, 1, 10, 0, 0)
    df_del1 = pl.DataFrame({"ORDER_ID": ["ORD-1"]})
    s_sdel = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_del1,
        batch_id=3,
        write_mode=WriteMode.DELETE,
        business_keys=["ORDER_ID"],
        delete_policy="SOFT_DELETE",
        ingested_at=t3,
        event_versions=["3"],
    )
    assert s_sdel.deleted_rows == 1

    # Re-deleting already soft-deleted ORD-1 must report 0 deleted_rows
    s_sdel_again = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_del1,
        batch_id=4,
        write_mode=WriteMode.DELETE,
        business_keys=["ORDER_ID"],
        delete_policy="SOFT_DELETE",
        ingested_at=t3,
        event_versions=["4"],
    )
    assert s_sdel_again.deleted_rows == 0

    with sqlite_engine.connect() as conn:
        r1_del = conn.execute(
            text(
                f'SELECT "__IS_DELETED", "__DELETED_AT", "__UPDATED_AT", "__BATCH_ID", "__EVENT_VERSION" '
                f'FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-1\''
            )
        ).mappings().one()
        assert r1_del["__IS_DELETED"] == "Y"
        assert r1_del["__DELETED_AT"] == "2026-03-01 10:00:00"
        assert r1_del["__BATCH_ID"] == 3
        assert r1_del["__EVENT_VERSION"] == "3"

    # UPSERT resurrects soft-deleted ORD-1 with newer version + inserts ORD-3
    t4 = datetime(2026, 3, 1, 11, 0, 0)
    df_resurrect = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-1", "ORD-3"],
            "CUSTOMER_CODE": ["CUST-A2", "CUST-C"],
            "TOTAL_AMOUNT": [Decimal("175.00"), Decimal("300.00")],
            "NOTE": ["Resurrected", "New 3"],
        }
    )
    s_ups = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_resurrect,
        batch_id=5,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        ingested_at=t4,
        event_versions=["5", "1"],
    )
    assert s_ups.updated_rows == 1
    assert s_ups.inserted_rows == 1

    with sqlite_engine.connect() as conn:
        r1_res = conn.execute(
            text(
                f'SELECT "CUSTOMER_CODE", "TOTAL_AMOUNT", "__IS_DELETED", "__DELETED_AT", "__EVENT_VERSION" '
                f'FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-1\''
            )
        ).mappings().one()
        assert r1_res["CUSTOMER_CODE"] == "CUST-A2"
        assert Decimal(str(r1_res["TOTAL_AMOUNT"])) == Decimal("175")
        assert r1_res["__IS_DELETED"] == "N"
        assert r1_res["__DELETED_AT"] is None
        assert r1_res["__EVENT_VERSION"] == "5"

    # HARD_DELETE physically removes ORD-2
    s_hdel = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame({"ORDER_ID": ["ORD-2"]}),
        batch_id=6,
        write_mode=WriteMode.DELETE,
        business_keys=["ORDER_ID"],
        delete_policy="HARD_DELETE",
        event_versions=["2"],
    )
    assert s_hdel.deleted_rows == 1

    with sqlite_engine.connect() as conn:
        remaining_ids = [
            str(r[0]) for r in conn.execute(text(f'SELECT "ORDER_ID" FROM "{tbl}" ORDER BY "ORDER_ID"')).fetchall()
        ]
        assert remaining_ids == ["ORD-1", "ORD-3"]


# ---------------------------------------------------------------------------
# 3. ACTION_DRIVEN Mixed Batch & Same-Key Deterministic Ordering
# ---------------------------------------------------------------------------


def test_action_driven_mixed_batch_and_deterministic_same_key_sequence(sqlite_engine: Engine) -> None:
    cols = _order_header_cols()
    dto = DatasetCreateDTO(code="O2C_ACT", name="Action Driven", columns=cols, business_keys=["ORDER_ID"])
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    # Seed ORD-1 and ORD-2
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-1", "ORD-2"],
                "CUSTOMER_CODE": ["C1", "C2"],
                "TOTAL_AMOUNT": [Decimal("100"), Decimal("200")],
                "NOTE": ["s1", "s2"],
            }
        ),
        batch_id=1,
        write_mode=WriteMode.APPEND,
        event_versions=["1", "1"],
    )

    # Single ACTION_DRIVEN batch:
    # - INSERT ORD-3
    # - UPDATE ORD-1 (amount 100 -> 111)
    # - DELETE ORD-2 (null non-key cols allowed on DELETE!)
    # - INSERT ORD-4 then UPDATE ORD-4 (amount 400 -> 444) in same batch!
    df_mixed = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-3", "ORD-1", "ORD-2", "ORD-4", "ORD-4"],
            "CUSTOMER_CODE": ["C3", "C1", None, "C4", "C4"],
            "TOTAL_AMOUNT": [Decimal("300"), Decimal("111"), None, Decimal("400"), Decimal("444")],
            "NOTE": ["new 3", "upd 1", None, "ins 4", "upd 4"],
        }
    )
    summary = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        df_mixed,
        batch_id=2,
        write_mode=WriteMode.ACTION_DRIVEN,
        business_keys=["ORDER_ID"],
        row_actions=["INSERT", "UPDATE", "DELETE", "INSERT", "UPDATE"],
        event_versions=["1", "2", "2", "1", "2"],
        delete_policy="SOFT_DELETE",
    )
    assert summary.write_mode == WriteMode.ACTION_DRIVEN
    assert summary.inserted_rows == 2  # ORD-3, ORD-4
    assert summary.updated_rows == 2  # ORD-1, ORD-4
    assert summary.deleted_rows == 1  # ORD-2
    assert summary.skipped_stale == 0

    with sqlite_engine.connect() as conn:
        rows = {
            str(r["ORDER_ID"]): r
            for r in conn.execute(
                text(f'SELECT "ORDER_ID", "TOTAL_AMOUNT", "NOTE", "__IS_DELETED", "__EVENT_VERSION" FROM "{tbl}"')
            )
            .mappings()
            .all()
        }
        assert Decimal(str(rows["ORD-1"]["TOTAL_AMOUNT"])) == Decimal("111")
        assert rows["ORD-1"]["__IS_DELETED"] == "N"
        assert rows["ORD-2"]["__IS_DELETED"] == "Y"
        assert Decimal(str(rows["ORD-3"]["TOTAL_AMOUNT"])) == Decimal("300")
        assert Decimal(str(rows["ORD-4"]["TOTAL_AMOUNT"])) == Decimal("444")
        assert rows["ORD-4"]["NOTE"] == "upd 4"
        assert rows["ORD-4"]["__EVENT_VERSION"] == "2"


# ---------------------------------------------------------------------------
# 4. REPLACE_BY_PARENT_KEY (Soft & Hard Delete + Empty Child Clear)
# ---------------------------------------------------------------------------


def test_replace_by_parent_key_soft_and_hard_delete_isolation(sqlite_engine: Engine) -> None:
    cols = _order_line_cols()
    dto = DatasetCreateDTO(code="O2C_LINE", name="Order Lines", columns=cols)
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    seed_lines = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-A", "ORD-A", "ORD-B"],
            "LINE_NO": [Decimal("1"), Decimal("2"), Decimal("1")],
            "SKU_CODE": ["SKU-1", "SKU-2", "SKU-B1"],
            "LINE_AMOUNT": [Decimal("10"), Decimal("20"), Decimal("99")],
        }
    )
    write_dataframe_to_dataset(sqlite_engine, tbl, cols, seed_lines, batch_id=1, write_mode=WriteMode.APPEND)

    # A. SOFT_DELETE replace for ORD-A -> old ORD-A lines soft-deleted, new ORD-A line inserted, ORD-B untouched
    new_a_lines = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-A"],
            "LINE_NO": [Decimal("1")],
            "SKU_CODE": ["SKU-NEW-A"],
            "LINE_AMOUNT": [Decimal("55")],
        }
    )
    s_soft = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        new_a_lines,
        batch_id=2,
        write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
        parent_keys=["ORDER_ID"],
        delete_policy="SOFT_DELETE",
    )
    assert s_soft.deleted_rows == 2
    assert s_soft.inserted_rows == 1

    with sqlite_engine.connect() as conn:
        active_a = conn.execute(
            text(f'SELECT "SKU_CODE" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-A\' AND "__IS_DELETED" = \'N\'')
        ).fetchall()
        deleted_a = conn.execute(
            text(f'SELECT "SKU_CODE" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-A\' AND "__IS_DELETED" = \'Y\'')
        ).fetchall()
        active_b = conn.execute(
            text(f'SELECT "SKU_CODE" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-B\' AND "__IS_DELETED" = \'N\'')
        ).fetchall()
        assert [str(r[0]) for r in active_a] == ["SKU-NEW-A"]
        assert sorted(str(r[0]) for r in deleted_a) == ["SKU-1", "SKU-2"]
        assert [str(r[0]) for r in active_b] == ["SKU-B1"]

    # B. Empty child df with explicit parent_key_tuples clears all lines of ORD-A without touching ORD-B
    s_clear = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(),
        batch_id=3,
        write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
        parent_keys=["ORDER_ID"],
        parent_key_tuples=[("ORD-A",)],
        delete_policy="SOFT_DELETE",
    )
    assert s_clear.deleted_rows == 1
    assert s_clear.inserted_rows == 0

    with sqlite_engine.connect() as conn:
        active_a_cnt = conn.execute(
            text(f'SELECT COUNT(*) FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-A\' AND "__IS_DELETED" = \'N\'')
        ).scalar_one()
        active_b_cnt = conn.execute(
            text(f'SELECT COUNT(*) FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-B\' AND "__IS_DELETED" = \'N\'')
        ).scalar_one()
        assert active_a_cnt == 0
        assert active_b_cnt == 1

    # C. HARD_DELETE replace on ORD-B physically removes old ORD-B row and inserts replacement
    new_b_lines = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-B", "ORD-B"],
            "LINE_NO": [Decimal("1"), Decimal("2")],
            "SKU_CODE": ["SKU-B-NEW1", "SKU-B-NEW2"],
            "LINE_AMOUNT": [Decimal("40"), Decimal("60")],
        }
    )
    s_hard = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        new_b_lines,
        batch_id=4,
        write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
        parent_keys=["ORDER_ID"],
        delete_policy="HARD_DELETE",
    )
    assert s_hard.deleted_rows == 1
    assert s_hard.inserted_rows == 2

    with sqlite_engine.connect() as conn:
        all_b = [
            str(r[0])
            for r in conn.execute(
                text(f'SELECT "SKU_CODE" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-B\' ORDER BY "LINE_NO"')
            ).fetchall()
        ]
        assert all_b == ["SKU-B-NEW1", "SKU-B-NEW2"]


# ---------------------------------------------------------------------------
# 5. Out-of-Order Version Protection (Numeric Decimal & ISO Timestamps)
# ---------------------------------------------------------------------------


def test_compare_event_version_helper() -> None:
    # Empty / None always allowed
    assert compare_event_version(None, "10") == 1
    assert compare_event_version("", "10") == 1
    assert compare_event_version("10", None) == 1
    assert compare_event_version("10", "") == 1

    # Numeric Decimal comparison ("10" > "2")
    assert compare_event_version("10", "2") == 1
    assert compare_event_version("2", "10") == -1
    assert compare_event_version(10, 2) == 1
    assert compare_event_version("10", "10.0") == 0

    # ISO-8601 timestamps with Z and timezone offset normalization
    assert compare_event_version("2026-03-01T10:00:00Z", "2026-03-01T09:59:59Z") == 1
    assert compare_event_version("2026-03-01T09:59:59Z", "2026-03-01T10:00:00Z") == -1
    assert compare_event_version("2026-03-01T17:00:00+07:00", "2026-03-01T10:00:00Z") == 0
    assert compare_event_version("2026-03-01T17:01:00+07:00", "2026-03-01T10:00:00Z") == 1

    # String fallback
    assert compare_event_version("v2", "v1") == 1
    assert compare_event_version("v1", "v2") == -1
    assert compare_event_version("v2", "v2") == 0


def test_out_of_order_version_guard_numeric_and_iso(sqlite_engine: Engine) -> None:
    cols = _order_header_cols()
    dto = DatasetCreateDTO(code="O2C_VER", name="Version Guard", columns=cols, business_keys=["ORDER_ID"])
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    # Numeric versions: "2" -> "10" (updates!) -> stale "9" (skipped!)
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-N"],
                "CUSTOMER_CODE": ["C1"],
                "TOTAL_AMOUNT": [Decimal("200")],
                "NOTE": ["v2"],
            }
        ),
        batch_id=1,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["2"],
    )

    s_v10 = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-N"],
                "CUSTOMER_CODE": ["C1"],
                "TOTAL_AMOUNT": [Decimal("1000")],
                "NOTE": ["v10"],
            }
        ),
        batch_id=2,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["10"],
    )
    assert s_v10.updated_rows == 1
    assert s_v10.skipped_stale == 0

    # Stale UPSERT version "9" -> skipped, v10 data untouched
    s_stale_upd = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-N"],
                "CUSTOMER_CODE": ["C-OLD"],
                "TOTAL_AMOUNT": [Decimal("900")],
                "NOTE": ["v9-stale"],
            }
        ),
        batch_id=3,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["9"],
    )
    assert s_stale_upd.updated_rows == 0
    assert s_stale_upd.skipped_stale == 1

    # Stale DELETE version "9" -> skipped, row NOT deleted
    s_stale_del = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame({"ORDER_ID": ["ORD-N"]}),
        batch_id=4,
        write_mode=WriteMode.DELETE,
        business_keys=["ORDER_ID"],
        event_versions=["9"],
    )
    assert s_stale_del.deleted_rows == 0
    assert s_stale_del.skipped_stale == 1

    with sqlite_engine.connect() as conn:
        row_n = conn.execute(
            text(f'SELECT "TOTAL_AMOUNT", "NOTE", "__IS_DELETED", "__EVENT_VERSION" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-N\'')
        ).mappings().one()
        assert Decimal(str(row_n["TOTAL_AMOUNT"])) == Decimal("1000")
        assert row_n["NOTE"] == "v10"
        assert row_n["__IS_DELETED"] == "N"
        assert row_n["__EVENT_VERSION"] == "10"

    # ISO timestamp versions: 10:00Z -> stale 09:59Z (skipped) -> newer 17:01+07:00 (= 10:01Z, updates)
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-ISO"],
                "CUSTOMER_CODE": ["C2"],
                "TOTAL_AMOUNT": [Decimal("500")],
                "NOTE": ["10:00Z"],
            }
        ),
        batch_id=5,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["2026-03-01T10:00:00Z"],
    )

    s_iso_stale = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-ISO"],
                "CUSTOMER_CODE": ["C2"],
                "TOTAL_AMOUNT": [Decimal("499")],
                "NOTE": ["stale"],
            }
        ),
        batch_id=6,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["2026-03-01T09:59:59Z"],
    )
    assert s_iso_stale.skipped_stale == 1
    assert s_iso_stale.updated_rows == 0

    s_iso_new = write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-ISO"],
                "CUSTOMER_CODE": ["C2"],
                "TOTAL_AMOUNT": [Decimal("600")],
                "NOTE": ["10:01Z"],
            }
        ),
        batch_id=7,
        write_mode=WriteMode.UPSERT,
        business_keys=["ORDER_ID"],
        event_versions=["2026-03-01T17:01:00+07:00"],
    )
    assert s_iso_new.skipped_stale == 0
    assert s_iso_new.updated_rows == 1

    with sqlite_engine.connect() as conn:
        row_iso = conn.execute(
            text(f'SELECT "TOTAL_AMOUNT", "NOTE" FROM "{tbl}" WHERE "ORDER_ID" = \'ORD-ISO\'')
        ).mappings().one()
        assert Decimal(str(row_iso["TOTAL_AMOUNT"])) == Decimal("600")
        assert row_iso["NOTE"] == "10:01Z"


# ---------------------------------------------------------------------------
# 6. Multi-Target Atomic Parent–Child Executor & Full Rollback
# ---------------------------------------------------------------------------


def test_multi_target_write_atomic_commit_and_parent_child_rollback(sqlite_engine: Engine) -> None:
    hdr_cols = _order_header_cols()
    line_cols = _order_line_cols()

    hdr_dto = DatasetCreateDTO(code="MT_ORDER", name="MT Order", columns=hdr_cols, business_keys=["ORDER_ID"])
    line_dto = DatasetCreateDTO(code="MT_LINE", name="MT Line", columns=line_cols)
    create_physical_dataset_table(sqlite_engine, hdr_dto)
    create_physical_dataset_table(sqlite_engine, line_dto)

    # A. Failure in Child (null parent key -> ValueError) MUST roll back Parent Header!
    hdr_df_fail = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-ROLLBACK-1"],
            "CUSTOMER_CODE": ["CUST-X"],
            "TOTAL_AMOUNT": [Decimal("500")],
            "NOTE": ["Should rollback"],
        }
    )
    line_df_null_key = pl.DataFrame(
        {
            "ORDER_ID": [None],
            "LINE_NO": [Decimal("1")],
            "SKU_CODE": ["SKU-BAD"],
            "LINE_AMOUNT": [Decimal("500")],
        }
    )
    with pytest.raises(ValueError, match="rỗng/null"):
        execute_multi_target_write(
            sqlite_engine,
            [
                MultiTargetWriteSpec(
                    step_order=1,
                    target_name="order_header",
                    table_name=hdr_dto.table_name,
                    columns=hdr_cols,
                    df=hdr_df_fail,
                    batch_id=101,
                    write_mode=WriteMode.UPSERT,
                    business_keys=["ORDER_ID"],
                ),
                MultiTargetWriteSpec(
                    step_order=2,
                    target_name="order_lines",
                    table_name=line_dto.table_name,
                    columns=line_cols,
                    df=line_df_null_key,
                    batch_id=102,
                    write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                    parent_keys=["ORDER_ID"],
                ),
            ],
        )

    with sqlite_engine.connect() as conn:
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{hdr_dto.table_name}"')).scalar_one() == 0
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{line_dto.table_name}"')).scalar_one() == 0

    # B. Failure in Child (REJECT_DUPLICATE -> ServiceError) MUST also roll back Parent Header!
    line_df_dup = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-ROLLBACK-2", "ORD-ROLLBACK-2"],
            "LINE_NO": [Decimal("1"), Decimal("1")],
            "SKU_CODE": ["SKU-1", "SKU-2"],
            "LINE_AMOUNT": [Decimal("100"), Decimal("200")],
        }
    )
    with pytest.raises(ServiceError) as exc_info:
        execute_multi_target_write(
            sqlite_engine,
            [
                MultiTargetWriteSpec(
                    step_order=1,
                    target_name="order_header",
                    table_name=hdr_dto.table_name,
                    columns=hdr_cols,
                    df=hdr_df_fail,
                    batch_id=103,
                    write_mode=WriteMode.UPSERT,
                    business_keys=["ORDER_ID"],
                ),
                MultiTargetWriteSpec(
                    step_order=2,
                    target_name="order_lines",
                    table_name=line_dto.table_name,
                    columns=line_cols,
                    df=line_df_dup,
                    batch_id=104,
                    write_mode=WriteMode.UPSERT,
                    business_keys=["ORDER_ID", "LINE_NO"],
                    dedup_policy=DedupPolicy.REJECT_DUPLICATE,
                ),
            ],
        )
    assert exc_info.value.code == "DATASET_WRITE_CONFLICT"

    with sqlite_engine.connect() as conn:
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{hdr_dto.table_name}"')).scalar_one() == 0
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{line_dto.table_name}"')).scalar_one() == 0

    # C. Happy path: pass Child spec BEFORE Parent spec to verify step_order sorting
    hdr_df_ok = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-OK-1"],
            "CUSTOMER_CODE": ["CUST-OK"],
            "TOTAL_AMOUNT": [Decimal("300")],
            "NOTE": ["Atomic OK"],
        }
    )
    line_df_ok = pl.DataFrame(
        {
            "ORDER_ID": ["ORD-OK-1", "ORD-OK-1"],
            "LINE_NO": [Decimal("1"), Decimal("2")],
            "SKU_CODE": ["SKU-1", "SKU-2"],
            "LINE_AMOUNT": [Decimal("100"), Decimal("200")],
        }
    )
    res = execute_multi_target_write(
        sqlite_engine,
        [
            MultiTargetWriteSpec(
                step_order=2,
                target_name="order_lines",
                table_name=line_dto.table_name,
                columns=line_cols,
                df=line_df_ok,
                batch_id=202,
                write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                parent_keys=["ORDER_ID"],
            ),
            MultiTargetWriteSpec(
                step_order=1,
                target_name="order_header",
                table_name=hdr_dto.table_name,
                columns=hdr_cols,
                df=hdr_df_ok,
                batch_id=201,
                write_mode=WriteMode.UPSERT,
                business_keys=["ORDER_ID"],
                event_versions=["1"],
            ),
        ],
    )
    assert [name for name, _ in res.per_target] == ["order_header", "order_lines"]
    assert res.total_received == 3
    assert res.total_inserted == 3
    assert res.total_updated == 0
    assert res.total_deleted == 0
    assert res.total_skipped_stale == 0

    with sqlite_engine.connect() as conn:
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{hdr_dto.table_name}"')).scalar_one() == 1
        assert conn.execute(text(f'SELECT COUNT(*) FROM "{line_dto.table_name}"')).scalar_one() == 2


# ---------------------------------------------------------------------------
# 7. Strict Guardrails (Empty/Null Keys & Non-RECON_DS_* Tables)
# ---------------------------------------------------------------------------


def test_guardrails_empty_keys_null_keys_and_non_dataset_tables(sqlite_engine: Engine) -> None:
    cols = _order_header_cols()
    dto = DatasetCreateDTO(code="GUARD_DS", name="Guard DS", columns=cols, business_keys=["ORDER_ID"])
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    # Seed 1 row to verify failed guardrails NEVER delete/modify existing data
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["KEEP-1"],
                "CUSTOMER_CODE": ["C1"],
                "TOTAL_AMOUNT": [Decimal("100")],
                "NOTE": ["Safe"],
            }
        ),
        batch_id=1,
        write_mode=WriteMode.APPEND,
    )

    # 1. Empty business_keys on DELETE / UPDATE / UPSERT / ACTION_DRIVEN -> ValueError & 0 rows deleted
    with pytest.raises(ValueError):
        write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame({"ORDER_ID": ["KEEP-1"]}),
            batch_id=2,
            write_mode=WriteMode.DELETE,
            business_keys=[],
        )

    with pytest.raises(ValueError):
        write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame({"ORDER_ID": ["KEEP-1"], "TOTAL_AMOUNT": [Decimal("999")]}),
            batch_id=2,
            write_mode="UPDATE",
            business_keys=(),
        )

    with pytest.raises(ValueError):
        write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame({"ORDER_ID": ["KEEP-1"]}),
            batch_id=2,
            write_mode=WriteMode.ACTION_DRIVEN,
            business_keys=[],
            row_actions=["DELETE"],
        )

    # 2. Null or whitespace-only business key value -> ValueError & 0 rows deleted
    for bad_key in (None, "", "   "):
        with pytest.raises(ValueError):
            write_dataframe_to_dataset(
                sqlite_engine,
                tbl,
                cols,
                pl.DataFrame({"ORDER_ID": [bad_key]}),
                batch_id=3,
                write_mode=WriteMode.DELETE,
                business_keys=["ORDER_ID"],
            )

    # 3. Empty parent_keys or null parent_key_tuples on REPLACE_BY_PARENT_KEY -> ValueError
    with pytest.raises(ValueError):
        write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame(),
            batch_id=4,
            write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
            parent_keys=[],
            parent_key_tuples=[("KEEP-1",)],
        )

    with pytest.raises(ValueError):
        write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame(),
            batch_id=4,
            write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
            parent_keys=["ORDER_ID"],
            parent_key_tuples=[(None,)],
        )

    # Verify KEEP-1 is still 100% intact and active!
    with sqlite_engine.connect() as conn:
        row = conn.execute(
            text(f'SELECT "ORDER_ID", "TOTAL_AMOUNT", "__IS_DELETED" FROM "{tbl}"')
        ).mappings().one()
        assert row["ORDER_ID"] == "KEEP-1"
        assert Decimal(str(row["TOTAL_AMOUNT"])) == Decimal("100")
        assert row["__IS_DELETED"] == "N"

    # 4. Non-RECON_DS_* tables MUST raise ValueError across all entry points
    for bad_table in ("RECON_USER", "RECON_INBOUND_API", "USERS", "RECON_DS_bad; DROP TABLE"):
        with pytest.raises(ValueError):
            ensure_dataset_lifecycle_columns(sqlite_engine, bad_table)

        with pytest.raises(ValueError):
            write_dataframe_to_dataset(
                sqlite_engine,
                bad_table,
                cols,
                pl.DataFrame({"ORDER_ID": ["X"]}),
                batch_id=5,
                write_mode=WriteMode.DELETE,
                business_keys=["ORDER_ID"],
            )

        with pytest.raises(ValueError):
            execute_multi_target_write(
                sqlite_engine,
                [
                    MultiTargetWriteSpec(
                        step_order=1,
                        target_name="bad",
                        table_name=bad_table,
                        columns=cols,
                        df=pl.DataFrame({"ORDER_ID": ["X"]}),
                        batch_id=5,
                        write_mode=WriteMode.DELETE,
                        business_keys=["ORDER_ID"],
                    )
                ],
            )


# ---------------------------------------------------------------------------
# 8. Finding #4: Parent-Child Stale Guard, Cascade Delete & REPLACE_BY_PARENT_KEY event_versions
# ---------------------------------------------------------------------------


def test_multi_target_stale_parent_does_not_overwrite_newer_child_lines(sqlite_engine: Engine) -> None:
    hdr_cols = _order_header_cols()
    line_cols = _order_line_cols()
    hdr_dto = DatasetCreateDTO(code="STALE_ORD", name="Stale Ord", columns=hdr_cols, business_keys=["ORDER_ID"])
    line_dto = DatasetCreateDTO(code="STALE_LINE", name="Stale Line", columns=line_cols)
    create_physical_dataset_table(sqlite_engine, hdr_dto)
    create_physical_dataset_table(sqlite_engine, line_dto)

    # Seed v10 header + v10 child lines
    seed_res = execute_multi_target_write(
        sqlite_engine,
        [
            MultiTargetWriteSpec(
                step_order=1,
                target_name="order_header",
                table_name=hdr_dto.table_name,
                columns=hdr_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-10"],
                        "CUSTOMER_CODE": ["CUST-10"],
                        "TOTAL_AMOUNT": [Decimal("1000")],
                        "NOTE": ["v10-header"],
                    }
                ),
                batch_id=1,
                write_mode=WriteMode.UPSERT,
                business_keys=["ORDER_ID"],
                event_versions=["10"],
            ),
            MultiTargetWriteSpec(
                step_order=2,
                target_name="order_lines",
                table_name=line_dto.table_name,
                columns=line_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-10", "ORD-10"],
                        "LINE_NO": [Decimal("1"), Decimal("2")],
                        "SKU_CODE": ["SKU-V10-A", "SKU-V10-B"],
                        "LINE_AMOUNT": [Decimal("400"), Decimal("600")],
                    }
                ),
                batch_id=2,
                write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                parent_keys=["ORDER_ID"],
                event_versions=["10", "10"],
            ),
        ],
    )
    assert seed_res.total_inserted == 3

    # Out-of-order stale parent (event_version=5 < 10) with older child lines (even WITHOUT child event_versions!)
    stale_res = execute_multi_target_write(
        sqlite_engine,
        [
            MultiTargetWriteSpec(
                step_order=1,
                target_name="order_header",
                table_name=hdr_dto.table_name,
                columns=hdr_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-10"],
                        "CUSTOMER_CODE": ["CUST-OLD"],
                        "TOTAL_AMOUNT": [Decimal("500")],
                        "NOTE": ["v5-stale-header"],
                    }
                ),
                batch_id=3,
                write_mode=WriteMode.UPSERT,
                business_keys=["ORDER_ID"],
                event_versions=["5"],
            ),
            MultiTargetWriteSpec(
                step_order=2,
                target_name="order_lines",
                table_name=line_dto.table_name,
                columns=line_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-10"],
                        "LINE_NO": [Decimal("1")],
                        "SKU_CODE": ["SKU-V5-STALE"],
                        "LINE_AMOUNT": [Decimal("500")],
                    }
                ),
                batch_id=4,
                write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                parent_keys=["ORDER_ID"],
            ),
        ],
    )
    assert stale_res.total_inserted == 0
    assert stale_res.total_updated == 0
    assert stale_res.total_deleted == 0
    assert stale_res.total_skipped_stale == 2  # 1 stale header + 1 skipped child line

    # Standalone REPLACE_BY_PARENT_KEY with stale event_versions="5" < existing active "10" MUST also skip!
    s_direct_stale = write_dataframe_to_dataset(
        sqlite_engine,
        line_dto.table_name,
        line_cols,
        pl.DataFrame(
            {
                "ORDER_ID": ["ORD-10"],
                "LINE_NO": [Decimal("1")],
                "SKU_CODE": ["SKU-DIRECT-V5"],
                "LINE_AMOUNT": [Decimal("500")],
            }
        ),
        batch_id=5,
        write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
        parent_keys=["ORDER_ID"],
        event_versions=["5"],
    )
    assert s_direct_stale.deleted_rows == 0
    assert s_direct_stale.inserted_rows == 0
    assert s_direct_stale.skipped_stale == 1

    # Verify v10 header & v10 child lines are 100% intact and active!
    with sqlite_engine.connect() as conn:
        hdr_row = (
            conn.execute(
                text(
                    f'SELECT "NOTE", "__EVENT_VERSION", "__IS_DELETED" '
                    f'FROM "{hdr_dto.table_name}" WHERE "ORDER_ID" = \'ORD-10\''
                )
            )
            .mappings()
            .one()
        )
        assert hdr_row["NOTE"] == "v10-header"
        assert hdr_row["__EVENT_VERSION"] == "10"
        assert hdr_row["__IS_DELETED"] == "N"

        active_lines = conn.execute(
            text(
                f'SELECT "SKU_CODE", "__EVENT_VERSION" FROM "{line_dto.table_name}" '
                f'WHERE "ORDER_ID" = \'ORD-10\' AND "__IS_DELETED" = \'N\' ORDER BY "LINE_NO"'
            )
        ).fetchall()
        assert [(str(r[0]), str(r[1])) for r in active_lines] == [
            ("SKU-V10-A", "10"),
            ("SKU-V10-B", "10"),
        ]
        deleted_cnt = conn.execute(
            text(f'SELECT COUNT(*) FROM "{line_dto.table_name}" WHERE "__IS_DELETED" = \'Y\'')
        ).scalar_one()
        assert deleted_cnt == 0


def test_multi_target_parent_delete_with_lines_soft_deletes_without_inserting_children(sqlite_engine: Engine) -> None:
    hdr_cols = _order_header_cols()
    line_cols = _order_line_cols()
    hdr_dto = DatasetCreateDTO(code="DEL_ORD", name="Del Ord", columns=hdr_cols, business_keys=["ORDER_ID"])
    line_dto = DatasetCreateDTO(code="DEL_LINE", name="Del Line", columns=line_cols)
    create_physical_dataset_table(sqlite_engine, hdr_dto)
    create_physical_dataset_table(sqlite_engine, line_dto)

    # Seed ORD-DEL and ORD-KEEP with child lines
    execute_multi_target_write(
        sqlite_engine,
        [
            MultiTargetWriteSpec(
                step_order=1,
                target_name="order_header",
                table_name=hdr_dto.table_name,
                columns=hdr_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-DEL", "ORD-KEEP"],
                        "CUSTOMER_CODE": ["C1", "C2"],
                        "TOTAL_AMOUNT": [Decimal("300"), Decimal("200")],
                        "NOTE": ["to-del", "keep"],
                    }
                ),
                batch_id=1,
                write_mode=WriteMode.UPSERT,
                business_keys=["ORDER_ID"],
                event_versions=["1", "1"],
            ),
            MultiTargetWriteSpec(
                step_order=2,
                target_name="order_lines",
                table_name=line_dto.table_name,
                columns=line_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-DEL", "ORD-DEL", "ORD-KEEP"],
                        "LINE_NO": [Decimal("1"), Decimal("2"), Decimal("1")],
                        "SKU_CODE": ["SKU-D1", "SKU-D2", "SKU-K1"],
                        "LINE_AMOUNT": [Decimal("100"), Decimal("200"), Decimal("200")],
                    }
                ),
                batch_id=2,
                write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                parent_keys=["ORDER_ID"],
                event_versions=["1", "1", "1"],
            ),
        ],
    )

    # Parent action="DELETE" for ORD-DEL while payload still carries `lines` for ORD-DEL,
    # alongside action="UPSERT" for ORD-KEEP in the SAME atomic multi-target batch!
    del_res = execute_multi_target_write(
        sqlite_engine,
        [
            MultiTargetWriteSpec(
                step_order=1,
                target_name="order_header",
                table_name=hdr_dto.table_name,
                columns=hdr_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-DEL", "ORD-KEEP"],
                        "CUSTOMER_CODE": [None, "C2"],
                        "TOTAL_AMOUNT": [None, Decimal("250")],
                        "NOTE": [None, "updated"],
                    }
                ),
                batch_id=3,
                write_mode=WriteMode.ACTION_DRIVEN,
                business_keys=["ORDER_ID"],
                row_actions=["DELETE", "UPSERT"],
                event_versions=["2", "2"],
                delete_policy="SOFT_DELETE",
            ),
            MultiTargetWriteSpec(
                step_order=2,
                target_name="order_lines",
                table_name=line_dto.table_name,
                columns=line_cols,
                df=pl.DataFrame(
                    {
                        "ORDER_ID": ["ORD-DEL", "ORD-KEEP"],
                        "LINE_NO": [Decimal("1"), Decimal("1")],
                        "SKU_CODE": ["SKU-SHOULD-NOT-INSERT", "SKU-K1-NEW"],
                        "LINE_AMOUNT": [Decimal("300"), Decimal("250")],
                    }
                ),
                batch_id=4,
                write_mode=WriteMode.REPLACE_BY_PARENT_KEY,
                parent_keys=["ORDER_ID"],
                event_versions=["2", "2"],
                delete_policy="SOFT_DELETE",
            ),
        ],
    )
    # Header: 1 deleted (ORD-DEL), 1 updated (ORD-KEEP)
    # Lines: 3 deleted (2 old ORD-DEL + 1 old ORD-KEEP), 1 inserted (ONLY ORD-KEEP's new line!)
    assert del_res.per_target[0][1].deleted_rows == 1
    assert del_res.per_target[0][1].updated_rows == 1
    assert del_res.per_target[1][1].deleted_rows == 3
    assert del_res.per_target[1][1].inserted_rows == 1

    with sqlite_engine.connect() as conn:
        hdr_del = conn.execute(
            text(f'SELECT "__IS_DELETED" FROM "{hdr_dto.table_name}" WHERE "ORDER_ID" = \'ORD-DEL\'')
        ).scalar_one()
        assert hdr_del == "Y"

        active_del_lines = conn.execute(
            text(
                f'SELECT "SKU_CODE" FROM "{line_dto.table_name}" '
                f'WHERE "ORDER_ID" = \'ORD-DEL\' AND "__IS_DELETED" = \'N\''
            )
        ).fetchall()
        assert active_del_lines == []

        all_del_skus = [
            str(r[0])
            for r in conn.execute(
                text(f'SELECT "SKU_CODE" FROM "{line_dto.table_name}" WHERE "ORDER_ID" = \'ORD-DEL\'')
            ).fetchall()
        ]
        assert "SKU-SHOULD-NOT-INSERT" not in all_del_skus
        assert sorted(all_del_skus) == ["SKU-D1", "SKU-D2"]

        active_keep_skus = [
            str(r[0])
            for r in conn.execute(
                text(
                    f'SELECT "SKU_CODE" FROM "{line_dto.table_name}" '
                    f'WHERE "ORDER_ID" = \'ORD-KEEP\' AND "__IS_DELETED" = \'N\''
                )
            ).fetchall()
        ]
        assert active_keep_skus == ["SKU-K1-NEW"]


# ---------------------------------------------------------------------------
# 9. Finding #10 & #7: Batched HARD/SOFT DELETE (0 N+1) + fetch_existing_key_states
# ---------------------------------------------------------------------------


def test_batch_hard_and_soft_delete_no_n_plus_1_and_fetch_existing_key_states(sqlite_engine: Engine) -> None:
    cols = _order_header_cols()
    dto = DatasetCreateDTO(code="BATCH_DEL", name="Batch Delete", columns=cols, business_keys=["ORDER_ID"])
    create_physical_dataset_table(sqlite_engine, dto)
    tbl = dto.table_name

    # Seed 25 rows (ORD-00 .. ORD-24)
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame(
            {
                "ORDER_ID": [f"ORD-{i:02d}" for i in range(25)],
                "CUSTOMER_CODE": [f"C-{i}" for i in range(25)],
                "TOTAL_AMOUNT": [Decimal(i * 10) for i in range(25)],
                "NOTE": ["seed"] * 25,
            }
        ),
        batch_id=1,
        write_mode=WriteMode.APPEND,
        event_versions=["1"] * 25,
    )

    # Pre-soft-delete ORD-00 .. ORD-04 (5 rows)
    write_dataframe_to_dataset(
        sqlite_engine,
        tbl,
        cols,
        pl.DataFrame({"ORDER_ID": [f"ORD-{i:02d}" for i in range(5)]}),
        batch_id=2,
        write_mode=WriteMode.DELETE,
        business_keys=["ORDER_ID"],
        delete_policy="SOFT_DELETE",
        event_versions=["2"] * 5,
    )

    # Verify public helper fetch_existing_key_states (active_only=False vs True)
    key_specs = [cols[0]]
    with sqlite_engine.connect() as conn:
        all_states = fetch_existing_key_states(
            conn,
            tbl,
            key_specs,
            [("ORD-00",), ("ORD-05",), ("ORD-MISSING",)],
            active_only=False,
        )
        assert all_states == {("ORD-00",): ("2", "Y"), ("ORD-05",): ("1", "N")}

        active_states = fetch_existing_key_states(
            conn,
            tbl,
            key_specs,
            [("ORD-00",), ("ORD-05",), ("ORD-MISSING",)],
            active_only=True,
        )
        assert active_states == {("ORD-05",): ("1", "N")}

    # A. SOFT_DELETE 15 rows (ORD-00..ORD-04 already deleted + ORD-05..ORD-14 active) ->
    # MUST skip already-deleted rows and execute ONE executemany UPDATE (not 15 separate UPDATEs)!
    soft_sqls: list[tuple[str, bool, int]] = []

    def _capture_soft(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
    ) -> None:
        if statement.strip().upper().startswith("UPDATE"):
            param_cnt = len(parameters) if executemany and isinstance(parameters, (list, tuple)) else 1
            soft_sqls.append((statement, bool(executemany), param_cnt))

    event.listen(sqlite_engine, "before_cursor_execute", _capture_soft)
    try:
        s_soft = write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame({"ORDER_ID": [f"ORD-{i:02d}" for i in range(15)]}),
            batch_id=3,
            write_mode=WriteMode.DELETE,
            business_keys=["ORDER_ID"],
            delete_policy="SOFT_DELETE",
            event_versions=["3"] * 15,
        )
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", _capture_soft)

    assert s_soft.deleted_rows == 10
    assert len(soft_sqls) == 1
    assert soft_sqls[0][1] is True  # executemany
    assert soft_sqls[0][2] == 10  # only the 10 active rows, skipped 5 already soft-deleted!

    # B. HARD_DELETE 10 rows (ORD-15..ORD-24) -> MUST execute ONE batched DELETE ... IN (...) SQL!
    hard_sqls: list[str] = []

    def _capture_hard(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: Any
    ) -> None:
        if statement.strip().upper().startswith("DELETE"):
            hard_sqls.append(statement)

    event.listen(sqlite_engine, "before_cursor_execute", _capture_hard)
    try:
        s_hard = write_dataframe_to_dataset(
            sqlite_engine,
            tbl,
            cols,
            pl.DataFrame({"ORDER_ID": [f"ORD-{i:02d}" for i in range(15, 25)]}),
            batch_id=4,
            write_mode=WriteMode.DELETE,
            business_keys=["ORDER_ID"],
            delete_policy="HARD_DELETE",
            event_versions=["4"] * 10,
        )
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", _capture_hard)

    assert s_hard.deleted_rows == 10
    assert len(hard_sqls) == 1
    assert " IN (" in hard_sqls[0].upper()

    with sqlite_engine.connect() as conn:
        remaining = conn.execute(text(f'SELECT COUNT(*) FROM "{tbl}"')).scalar_one()
        assert remaining == 15  # 15 soft-deleted rows remain, 10 hard-deleted physically removed
