"""Unit tests for Dataset schemas, physical DDL (SQLite & Oracle), preview, and 4 write modes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import polars as pl
import pytest
import xlsxwriter
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text

from app.db.dialect import DatabaseDialect
from app.engine.dataset_ddl import (
    add_physical_dataset_column,
    build_add_dataset_column_ddl,
    build_create_dataset_table_ddls,
    build_drop_dataset_table_ddl,
    create_physical_dataset_table,
    drop_physical_dataset_table,
)
from app.engine.dataset_writer import (
    delete_batch_rows,
    preview_dataset_file,
    read_raw_tabular_file,
    validate_and_prepare_dataset_df,
    write_dataframe_to_dataset,
)
from app.schemas.dataset import (
    DatasetAddColDTO,
    DatasetColSpec,
    DatasetCreateDTO,
    DatasetDataType,
    DatasetUpdateDTO,
    DedupPolicy,
    WriteMode,
    dataset_table_name,
)
from app.schemas.errors import ServiceError


@pytest.fixture
def sqlite_engine(tmp_path: Path) -> Engine:
    db_path = tmp_path / "dataset_writer_test.db"
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def _sales_columns() -> list[DatasetColSpec]:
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
            col_name="ORG_CODE",
            label="Mã đơn vị",
            data_type=DatasetDataType.STRING,
            max_length=30,
            is_required=True,
            norm_rules=["trim", "upper"],
        ),
        DatasetColSpec(
            col_name="TX_DATE",
            label="Ngày giao dịch",
            data_type=DatasetDataType.DATE,
            is_required=True,
        ),
        DatasetColSpec(
            col_name="CREATED_TS",
            label="Thời điểm tạo",
            data_type=DatasetDataType.DATETIME,
            is_required=False,
        ),
        DatasetColSpec(
            col_name="AMOUNT",
            label="Số tiền",
            data_type=DatasetDataType.NUMBER,
            precision=28,
            scale=6,
            is_required=True,
        ),
    ]


# ---------------------------------------------------------------------------
# 1. Schema & Identifier Validation Tests
# ---------------------------------------------------------------------------


def test_dataset_table_name_and_valid_create_dto() -> None:
    assert dataset_table_name("SALES_DAILY") == "RECON_DS_SALES_DAILY"
    code_20 = "A" * 20
    assert dataset_table_name(code_20) == f"RECON_DS_{code_20}"
    assert len(dataset_table_name(code_20)) == 29

    dto = DatasetCreateDTO(
        code="SALES_DAILY",
        name="Doanh thu ngày",
        description="Bảng doanh thu bán hàng theo ngày",
        columns=_sales_columns(),
        default_write_mode=WriteMode.UPSERT,
        partition_col="TX_DATE",
        org_col="ORG_CODE",
    )
    assert dto.table_name == "RECON_DS_SALES_DAILY"
    assert dto.business_keys == ["ORDER_ID"]

    upd = DatasetUpdateDTO(name="Doanh thu cập nhật", expected_row_version=2)
    assert upd.name == "Doanh thu cập nhật"


@pytest.mark.parametrize(
    "bad_code",
    [
        "",
        "1BAD",
        "DROP TABLE",
        "SALES; DROP TABLE",
        "sales_daily",
        "A" * 21,  # > 20 chars -> exceeds RECON_DS_ + 20 chars limit
        "__BAD",
        "SALES-DAILY",
    ],
)
def test_dataset_rejects_bad_codes_and_sql_injection(bad_code: str) -> None:
    with pytest.raises(ValueError):
        dataset_table_name(bad_code)

    with pytest.raises(ValidationError):
        DatasetCreateDTO(
            code=bad_code,
            name="Bad Dataset",
            columns=_sales_columns(),
        )


@pytest.mark.parametrize(
    "bad_col",
    [
        "__ID",
        "__BATCH_ID",
        "__ROW_NO",
        "__INGESTED_AT",
        "__UPDATED_AT",
        "__CUSTOM",
        "1BAD",
        "DROP TABLE",
        "AMT; DROP TABLE",
        "lower_col",
        "C" * 31,
    ],
)
def test_dataset_col_spec_rejects_reserved_and_invalid_columns(bad_col: str) -> None:
    with pytest.raises(ValidationError):
        DatasetColSpec(col_name=bad_col, label="Cột lỗi", data_type="STRING")

    with pytest.raises(ValidationError):
        DatasetAddColDTO(col_name=bad_col, label="Cột thêm lỗi", data_type="STRING")


def test_dataset_write_mode_requirements() -> None:
    cols_no_key = [
        DatasetColSpec(col_name="TX_DATE", label="Ngày", data_type="DATE", is_required=True),
        DatasetColSpec(col_name="AMOUNT", label="Tiền", data_type="NUMBER", is_required=True),
    ]
    # UPSERT requires BUSINESS_KEYS
    with pytest.raises(ValidationError, match="BUSINESS_KEYS"):
        DatasetCreateDTO(
            code="NO_KEY_DS",
            name="Thiếu khóa",
            columns=cols_no_key,
            default_write_mode="UPSERT",
        )

    # REPLACE_RANGE requires PARTITION_COL
    with pytest.raises(ValidationError, match="PARTITION_COL"):
        DatasetCreateDTO(
            code="NO_PART_DS",
            name="Thiếu cột ngày",
            columns=_sales_columns(),
            default_write_mode="REPLACE_RANGE",
            partition_col=None,
        )

    # PARTITION_COL must exist in columns
    with pytest.raises(ValidationError):
        DatasetCreateDTO(
            code="BAD_PART_DS",
            name="Sai cột ngày",
            columns=_sales_columns(),
            default_write_mode="REPLACE_RANGE",
            partition_col="UNKNOWN_COL",
        )

    # Duplicate column names rejected
    with pytest.raises(ValidationError):
        DatasetCreateDTO(
            code="DUP_COL_DS",
            name="Trùng cột",
            columns=[
                DatasetColSpec(col_name="AMT", label="Tiền 1", data_type="NUMBER"),
                DatasetColSpec(col_name="AMT", label="Tiền 2", data_type="NUMBER"),
            ],
        )


# ---------------------------------------------------------------------------
# 2. Physical DDL Tests (SQLite execution + Oracle dialect DDL verification)
# ---------------------------------------------------------------------------


def test_create_add_column_and_drop_physical_table_sqlite(sqlite_engine: Engine) -> None:
    dto = DatasetCreateDTO(
        code="SALES_DAILY",
        name="Doanh thu ngày",
        columns=_sales_columns(),
        business_keys=["ORDER_ID"],
        partition_col="TX_DATE",
        default_write_mode="UPSERT",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    with sqlite_engine.connect() as conn:
        ti = conn.execute(text('PRAGMA table_info("RECON_DS_SALES_DAILY")')).fetchall()
        col_names = [str(r[1]) for r in ti]
        assert col_names[:8] == [
            "__ID",
            "__BATCH_ID",
            "__ROW_NO",
            "__INGESTED_AT",
            "__UPDATED_AT",
            "__IS_DELETED",
            "__DELETED_AT",
            "__EVENT_VERSION",
        ]
        assert col_names[8:] == ["ORDER_ID", "ORG_CODE", "TX_DATE", "CREATED_TS", "AMOUNT"]

        idx_rows = conn.execute(text('PRAGMA index_list("RECON_DS_SALES_DAILY")')).fetchall()
        indexed_col_sets: list[list[str]] = []
        for idx in idx_rows:
            idx_name = str(idx[1])
            info = conn.execute(text(f'PRAGMA index_info("{idx_name}")')).fetchall()
            indexed_col_sets.append([str(r[2]) for r in info])

        assert ["__BATCH_ID"] in indexed_col_sets
        assert ["ORDER_ID"] in indexed_col_sets
        assert ["TX_DATE"] in indexed_col_sets

    # Add new column dynamically
    new_col = DatasetAddColDTO(
        col_name="NOTE_TEXT",
        label="Ghi chú",
        data_type="STRING",
        max_length=250,
    )
    add_physical_dataset_column(sqlite_engine, dto.table_name, new_col)

    with sqlite_engine.connect() as conn:
        ti_after = conn.execute(text('PRAGMA table_info("RECON_DS_SALES_DAILY")')).fetchall()
        assert "NOTE_TEXT" in [str(r[1]) for r in ti_after]

    # Reject dropping non-dataset system table
    with pytest.raises(ServiceError):
        drop_physical_dataset_table(sqlite_engine, "RECON_USER")

    drop_physical_dataset_table(sqlite_engine, dto.table_name)
    with sqlite_engine.connect() as conn:
        rem = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='RECON_DS_SALES_DAILY'")
        ).fetchall()
        assert rem == []


def test_oracle_ddl_generation_via_dialect() -> None:
    max_code = "A" * 20
    dto = DatasetCreateDTO(
        code=max_code,
        name="Max Oracle Identifier",
        columns=_sales_columns(),
        business_keys=["ORDER_ID", "ORG_CODE"],
        partition_col="TX_DATE",
        default_write_mode="UPSERT",
    )

    mock_ora_engine = MagicMock()
    mock_ora_engine.dialect.name = "oracle"
    ora_dialect = DatabaseDialect(mock_ora_engine)
    assert ora_dialect.is_oracle is True
    assert ora_dialect.dataset_sql_dialect_name() == "ORACLE"

    ddls = build_create_dataset_table_ddls(
        dto.table_name,
        dto.columns,
        business_keys=dto.business_keys,
        partition_col=dto.partition_col,
        dialect="ORACLE",
    )
    assert len(ddls) == 4  # CREATE TABLE + 3 CREATE INDEX
    create_sql = ddls[0]
    assert f'CREATE TABLE "RECON_DS_{max_code}"' in create_sql
    assert "GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY" in create_sql
    assert '"ORDER_ID" VARCHAR2(60 CHAR) NOT NULL' in create_sql
    assert '"AMOUNT" NUMBER(28, 6) NOT NULL' in create_sql
    assert '"TX_DATE" DATE NOT NULL' in create_sql
    assert '"CREATED_TS" TIMESTAMP' in create_sql
    assert "IF NOT EXISTS" not in create_sql

    for idx_sql in ddls[1:]:
        assert idx_sql.startswith('CREATE INDEX "')
        idx_ident = idx_sql.split('"')[1]
        assert len(idx_ident) <= 30

    alter_sql = build_add_dataset_column_ddl(
        dto.table_name,
        DatasetAddColDTO(col_name="EXTRA_AMT", label="Phụ phí", data_type="NUMBER", precision=18, scale=2),
        dialect="ORACLE",
    )
    assert alter_sql == f'ALTER TABLE "RECON_DS_{max_code}" ADD ("EXTRA_AMT" NUMBER(18, 2))'

    drop_sql = build_drop_dataset_table_ddl(dto.table_name, dialect="ORACLE")
    assert drop_sql == f'DROP TABLE "RECON_DS_{max_code}" PURGE'


# ---------------------------------------------------------------------------
# 3. Preview & Validation Tests (.csv comma/semicolon & .xlsx, Decimal, 50-row cap)
# ---------------------------------------------------------------------------


def test_preview_dataset_file_csv_semicolon_and_comma(tmp_path: Path) -> None:
    cols = _sales_columns()

    # Semicolon CSV with exact high-precision Decimals & row errors
    semi_csv = tmp_path / "sales_semi.csv"
    semi_csv.write_text(
        "ORDER_ID;ORG_CODE;TX_DATE;CREATED_TS;AMOUNT\n"
        "ORD001; hcm ;2026-03-01;2026-03-01 08:15:30;123456789012345678.123456\n"
        "ORD002;hn;02/03/2026;02/03/2026 09:00:00;0.10\n"
        ";dn;2026-03-03;;500.00\n"  # row 4: missing required ORDER_ID
        "ORD004;dn;2026-03-04;;NOT_A_NUM\n"  # row 5: invalid number
        "ORD005;dn;32/13/2026;;100.00\n",  # row 6: invalid date
        encoding="utf-8",
    )

    res_semi = preview_dataset_file(semi_csv, cols)
    assert res_semi.total_rows == 5
    assert res_semi.valid_rows == 2
    assert res_semi.rejected_rows == 3
    assert len(res_semi.preview_rows) == 2

    r0 = res_semi.preview_rows[0]
    assert r0["ORDER_ID"] == "ORD001"
    assert r0["ORG_CODE"] == "HCM"
    assert r0["TX_DATE"] == date(2026, 3, 1)
    assert r0["CREATED_TS"] == datetime(2026, 3, 1, 8, 15, 30)
    assert isinstance(r0["AMOUNT"], Decimal)
    assert r0["AMOUNT"] == Decimal("123456789012345678.123456")

    r1 = res_semi.preview_rows[1]
    assert r1["TX_DATE"] == date(2026, 3, 2)
    assert r1["AMOUNT"] == Decimal("0.10")

    err_by_row = {(e.row_no, e.col_name): e.error_code for e in res_semi.errors}
    assert err_by_row[(4, "ORDER_ID")] == "MISSING_REQUIRED"
    assert err_by_row[(5, "AMOUNT")] == "PARSE_NUMBER"
    assert err_by_row[(6, "TX_DATE")] == "PARSE_DATE"

    # Comma CSV
    comma_csv = tmp_path / "sales_comma.csv"
    comma_csv.write_text(
        "ORDER_ID,ORG_CODE,TX_DATE,CREATED_TS,AMOUNT\nORD010,BDP,2026-03-10,2026-03-10 12:00:00,9007199254740993\n",
        encoding="utf-8",
    )
    res_comma = preview_dataset_file(comma_csv, cols)
    assert res_comma.valid_rows == 1
    assert res_comma.rejected_rows == 0
    assert res_comma.preview_rows[0]["AMOUNT"] == Decimal("9007199254740993")


def test_preview_dataset_file_xlsx_50_row_limit_and_errors(tmp_path: Path) -> None:
    cols = _sales_columns()
    xlsx_path = tmp_path / "sales_65.xlsx"

    wb = xlsxwriter.Workbook(str(xlsx_path))
    ws = wb.add_worksheet("DuLieuBanHang")
    ws.write_row(0, 0, ["ORDER_ID", "ORG_CODE", "TX_DATE", "CREATED_TS", "AMOUNT"])

    # 60 valid rows
    for i in range(1, 61):
        ws.write_row(
            i,
            0,
            [
                f"ORD_{i:03d}",
                "hcm",
                "2026-03-15",
                "2026-03-15 10:20:30",
                f"{1000 + i}.123456",
            ],
        )
    # 3 invalid rows at physical Excel rows 62, 63, 64
    ws.write_row(61, 0, ["", "hcm", "2026-03-15", "", "100.00"])  # missing required
    ws.write_row(62, 0, ["ORD_BAD_NUM", "hcm", "2026-03-15", "", "12.34.56"])  # bad number
    ws.write_row(63, 0, ["ORD_BAD_DT", "hcm", "99/99/2026", "", "100.00"])  # bad date
    wb.close()

    res = preview_dataset_file(xlsx_path, cols)
    assert res.total_rows == 63
    assert res.valid_rows == 60
    assert res.rejected_rows == 3
    assert len(res.preview_rows) == 50  # capped at 50 preview rows
    assert res.preview_rows[0]["ORDER_ID"] == "ORD_001"
    assert res.preview_rows[0]["AMOUNT"] == Decimal("1001.123456")
    assert res.preview_rows[49]["ORDER_ID"] == "ORD_050"
    assert len(res.errors) == 3
    assert {e.error_code for e in res.errors} == {"MISSING_REQUIRED", "PARSE_NUMBER", "PARSE_DATE"}


# ---------------------------------------------------------------------------
# 4. Write Modes & Atomic Rollback Tests
# ---------------------------------------------------------------------------


def test_write_mode_append_and_batch_rollback(sqlite_engine: Engine, tmp_path: Path) -> None:
    dto = DatasetCreateDTO(
        code="APPEND_DS",
        name="Append Dataset",
        columns=_sales_columns(),
        default_write_mode="APPEND",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    df_b1 = pl.DataFrame(
        {
            "ORDER_ID": ["A1", "A2"],
            "ORG_CODE": ["HCM", "HN"],
            "TX_DATE": [date(2026, 3, 1), date(2026, 3, 2)],
            "CREATED_TS": [datetime(2026, 3, 1, 8, 0, 0), None],
            "AMOUNT": [Decimal("9007199254740993"), Decimal("250.125000")],
        }
    )
    s1 = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        df_b1,
        batch_id=1,
        write_mode="APPEND",
    )
    assert s1.inserted_rows == 2
    assert s1.updated_rows == 0
    assert s1.deleted_rows == 0

    # Batch 2 with > 1,000 rows to verify chunked executemany (1,000 + 250)
    n_b2 = 1250
    df_b2 = pl.DataFrame(
        {
            "ORDER_ID": [f"B_{i}" for i in range(n_b2)],
            "ORG_CODE": ["DN"] * n_b2,
            "TX_DATE": [date(2026, 3, 5)] * n_b2,
            "CREATED_TS": [None] * n_b2,
            "AMOUNT": [Decimal("10.50")] * n_b2,
        }
    )
    s2 = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        df_b2,
        batch_id=2,
        write_mode="APPEND",
    )
    assert s2.inserted_rows == 1250

    with sqlite_engine.connect() as conn:
        total = conn.execute(text(f'SELECT COUNT(*) FROM "{dto.table_name}"')).scalar_one()
        assert total == 1252
        b1_rows = conn.execute(
            text(
                f'SELECT "ORDER_ID", "AMOUNT", "__BATCH_ID" FROM "{dto.table_name}" WHERE "__BATCH_ID" = 1 ORDER BY "__ID"'
            )
        ).fetchall()
        assert b1_rows[0][0] == "A1"
        assert Decimal(str(b1_rows[0][1])) == Decimal("9007199254740993")
        assert Decimal(str(b1_rows[1][1])) == Decimal("250.125")

    # Rollback batch 2 via delete_batch_rows -> batch 1 preserved
    deleted = delete_batch_rows(sqlite_engine, dto.table_name, batch_id=2)
    assert deleted == 1250
    with sqlite_engine.connect() as conn:
        rem = conn.execute(text(f'SELECT COUNT(*) FROM "{dto.table_name}"')).scalar_one()
        assert rem == 2


def test_write_mode_upsert_single_and_composite_keys_and_dedup(sqlite_engine: Engine) -> None:
    # A. Composite business keys (ORG_CODE, ORDER_ID)
    cols = [
        DatasetColSpec(col_name="ORG_CODE", label="Đơn vị", data_type="STRING", is_required=True, is_business_key=True),
        DatasetColSpec(col_name="ORDER_ID", label="Mã đơn", data_type="STRING", is_required=True, is_business_key=True),
        DatasetColSpec(col_name="TX_DATE", label="Ngày", data_type="DATE", is_required=True),
        DatasetColSpec(col_name="AMOUNT", label="Tiền", data_type="NUMBER", is_required=True),
    ]
    dto = DatasetCreateDTO(
        code="UPSERT_COMP",
        name="Upsert Composite",
        columns=cols,
        business_keys=["ORG_CODE", "ORDER_ID"],
        default_write_mode="UPSERT",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    t1 = datetime(2026, 3, 1, 10, 0, 0)
    df1 = pl.DataFrame(
        {
            "ORG_CODE": ["HCM", "HCM"],
            "ORDER_ID": ["INV01", "INV02"],
            "TX_DATE": [date(2026, 3, 1), date(2026, 3, 1)],
            "AMOUNT": [Decimal("100.00"), Decimal("200.00")],
        }
    )
    s1 = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        df1,
        batch_id=10,
        write_mode="UPSERT",
        business_keys=dto.business_keys,
        ingested_at=t1,
    )
    assert s1.inserted_rows == 2
    assert s1.updated_rows == 0

    # Batch 2: intra-batch duplicate on (HCM, INV01) with LAST_WINS + new key (HN, INV01)
    t2 = datetime(2026, 3, 2, 12, 30, 0)
    df2 = pl.DataFrame(
        {
            "ORG_CODE": ["HCM", "HCM", "HN"],
            "ORDER_ID": ["INV01", "INV01", "INV01"],
            "TX_DATE": [date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 2)],
            "AMOUNT": [Decimal("150.00"), Decimal("999.50"), Decimal("300.00")],
        }
    )
    s2 = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        df2,
        batch_id=11,
        write_mode="UPSERT",
        business_keys=dto.business_keys,
        dedup_policy=DedupPolicy.LAST_WINS,
        ingested_at=t2,
    )
    assert s2.total_rows == 3
    assert s2.updated_rows == 1
    assert s2.inserted_rows == 1

    with sqlite_engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f'SELECT "ORG_CODE", "ORDER_ID", "TX_DATE", "AMOUNT", "__BATCH_ID", "__INGESTED_AT", "__UPDATED_AT" '
                    f'FROM "{dto.table_name}" ORDER BY "ORG_CODE", "ORDER_ID"'
                )
            )
            .mappings()
            .all()
        )
        assert len(rows) == 3
        by_key = {(r["ORG_CODE"], r["ORDER_ID"]): r for r in rows}

        # Updated row: LAST_WINS value 999.50, __BATCH_ID=11, __UPDATED_AT set, __INGESTED_AT preserved!
        u = by_key[("HCM", "INV01")]
        assert Decimal(str(u["AMOUNT"])) == Decimal("999.50")
        assert u["TX_DATE"] == "2026-03-02"
        assert u["__BATCH_ID"] == 11
        assert u["__INGESTED_AT"] == "2026-03-01 10:00:00"
        assert u["__UPDATED_AT"] == "2026-03-02 12:30:00"

        # Untouched row: (HCM, INV02) still batch 10, __UPDATED_AT None
        untouched = by_key[("HCM", "INV02")]
        assert untouched["__BATCH_ID"] == 10
        assert untouched["__UPDATED_AT"] is None

        # Newly inserted row: (HN, INV01) batch 11, __UPDATED_AT None
        ins = by_key[("HN", "INV01")]
        assert ins["__BATCH_ID"] == 11
        assert ins["__UPDATED_AT"] is None

    # B. REJECT_DUPLICATE rejects intra-batch duplicate without modifying DB
    with pytest.raises(ServiceError) as exc_info:
        write_dataframe_to_dataset(
            sqlite_engine,
            dto.table_name,
            dto.columns,
            df2,
            batch_id=12,
            write_mode="UPSERT",
            business_keys=dto.business_keys,
            dedup_policy=DedupPolicy.REJECT_DUPLICATE,
        )
    assert exc_info.value.code == "DATASET_WRITE_CONFLICT"

    with sqlite_engine.connect() as conn:
        cnt = conn.execute(text(f'SELECT COUNT(*) FROM "{dto.table_name}" WHERE "__BATCH_ID" = 12')).scalar_one()
        assert cnt == 0


def test_write_mode_replace_range_explicit_payload_minmax_and_atomic_rollback(sqlite_engine: Engine) -> None:
    dto = DatasetCreateDTO(
        code="RANGE_DS",
        name="Replace Range Dataset",
        columns=_sales_columns(),
        partition_col="TX_DATE",
        default_write_mode="REPLACE_RANGE",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    # Initial seed across Jan, Feb, Mar
    seed_df = pl.DataFrame(
        {
            "ORDER_ID": ["JAN_1", "FEB_1", "FEB_2", "MAR_1"],
            "ORG_CODE": ["HCM", "HCM", "HN", "DN"],
            "TX_DATE": [date(2026, 1, 15), date(2026, 2, 5), date(2026, 2, 20), date(2026, 3, 10)],
            "CREATED_TS": [None, None, None, None],
            "AMOUNT": [Decimal("100"), Decimal("200"), Decimal("300"), Decimal("400")],
        }
    )
    write_dataframe_to_dataset(sqlite_engine, dto.table_name, dto.columns, seed_df, batch_id=1, write_mode="APPEND")

    # 1. Explicit [range_from, range_to] covering all of Feb: deletes FEB_1 & FEB_2, keeps JAN_1 & MAR_1
    feb_replacement = pl.DataFrame(
        {
            "ORDER_ID": ["FEB_NEW"],
            "ORG_CODE": ["HCM"],
            "TX_DATE": [date(2026, 2, 12)],
            "CREATED_TS": [None],
            "AMOUNT": [Decimal("555.55")],
        }
    )
    s_feb = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        feb_replacement,
        batch_id=2,
        write_mode="REPLACE_RANGE",
        partition_col="TX_DATE",
        range_from=date(2026, 2, 1),
        range_to=date(2026, 2, 28),
    )
    assert s_feb.deleted_rows == 2
    assert s_feb.inserted_rows == 1
    assert s_feb.range_from == "2026-02-01"
    assert s_feb.range_to == "2026-02-28"

    with sqlite_engine.connect() as conn:
        ids = [
            str(r[0])
            for r in conn.execute(text(f'SELECT "ORDER_ID" FROM "{dto.table_name}" ORDER BY "TX_DATE"')).fetchall()
        ]
        assert ids == ["JAN_1", "FEB_NEW", "MAR_1"]

    # 2. Implicit payload min/max when range_from/range_to omitted: replaces [2026-03-01, 2026-03-15]
    mar_payload = pl.DataFrame(
        {
            "ORDER_ID": ["MAR_A", "MAR_B"],
            "ORG_CODE": ["HN", "HN"],
            "TX_DATE": [date(2026, 3, 1), date(2026, 3, 15)],
            "CREATED_TS": [None, None],
            "AMOUNT": [Decimal("10"), Decimal("20")],
        }
    )
    s_mar = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        mar_payload,
        batch_id=3,
        write_mode="REPLACE_RANGE",
        partition_col="TX_DATE",
    )
    assert s_mar.deleted_rows == 1  # MAR_1 on 2026-03-10 deleted
    assert s_mar.inserted_rows == 2
    assert s_mar.range_from == "2026-03-01"
    assert s_mar.range_to == "2026-03-15"

    # 3. Mid-transaction error in chunk 2 (> 1,000 rows) MUST roll back DELETE + chunk 1 INSERT!
    with sqlite_engine.begin() as conn:
        conn.execute(
            text(
                f"""
                CREATE TRIGGER trg_abort_range_boom
                BEFORE INSERT ON "{dto.table_name}"
                WHEN NEW."ORDER_ID" = 'BOOM_1050'
                BEGIN
                    SELECT RAISE(ABORT, 'Simulated DB crash in chunk 2');
                END;
                """
            )
        )

    n_fail = 1100
    fail_ids = [f"OK_{i}" for i in range(n_fail)]
    fail_ids[1050] = "BOOM_1050"
    fail_df = pl.DataFrame(
        {
            "ORDER_ID": fail_ids,
            "ORG_CODE": ["HCM"] * n_fail,
            "TX_DATE": [date(2026, 3, 5)] * n_fail,
            "CREATED_TS": [None] * n_fail,
            "AMOUNT": [Decimal("1.00")] * n_fail,
        }
    )

    with pytest.raises(Exception, match="Simulated DB crash in chunk 2"):
        write_dataframe_to_dataset(
            sqlite_engine,
            dto.table_name,
            dto.columns,
            fail_df,
            batch_id=4,
            write_mode="REPLACE_RANGE",
            partition_col="TX_DATE",
            range_from=date(2026, 3, 1),
            range_to=date(2026, 3, 31),
        )

    # Verify MAR_A and MAR_B (which were deleted at the start of batch 4!) are 100% intact and 0 batch 4 rows exist!
    with sqlite_engine.connect() as conn:
        surviving = [
            str(r[0])
            for r in conn.execute(
                text(f'SELECT "ORDER_ID" FROM "{dto.table_name}" ORDER BY "TX_DATE", "ORDER_ID"')
            ).fetchall()
        ]
        assert surviving == ["JAN_1", "FEB_NEW", "MAR_A", "MAR_B"]


def test_write_mode_truncate_load_and_atomic_rollback(sqlite_engine: Engine) -> None:
    dto = DatasetCreateDTO(
        code="MASTER_ORG",
        name="Master Org Dataset",
        columns=_sales_columns(),
        default_write_mode="TRUNCATE_LOAD",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    df_initial = pl.DataFrame(
        {
            "ORDER_ID": ["M1", "M2", "M3"],
            "ORG_CODE": ["HCM", "HN", "DN"],
            "TX_DATE": [date(2026, 1, 1)] * 3,
            "CREATED_TS": [None] * 3,
            "AMOUNT": [Decimal("10"), Decimal("20"), Decimal("30")],
        }
    )
    write_dataframe_to_dataset(sqlite_engine, dto.table_name, dto.columns, df_initial, batch_id=1, write_mode="APPEND")

    df_replace = pl.DataFrame(
        {
            "ORDER_ID": ["NEW_1", "NEW_2"],
            "ORG_CODE": ["HCM", "CT"],
            "TX_DATE": [date(2026, 4, 1)] * 2,
            "CREATED_TS": [None] * 2,
            "AMOUNT": [Decimal("77.77"), Decimal("88.88")],
        }
    )
    s_trunc = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        dto.columns,
        df_replace,
        batch_id=2,
        write_mode="TRUNCATE_LOAD",
    )
    assert s_trunc.deleted_rows == 3
    assert s_trunc.inserted_rows == 2

    with sqlite_engine.connect() as conn:
        ids = [
            str(r[0])
            for r in conn.execute(text(f'SELECT "ORDER_ID" FROM "{dto.table_name}" ORDER BY "ORDER_ID"')).fetchall()
        ]
        assert ids == ["NEW_1", "NEW_2"]

    # Mid-transaction failure during TRUNCATE_LOAD rolls back DELETE so NEW_1 & NEW_2 remain intact
    with sqlite_engine.begin() as conn:
        conn.execute(
            text(
                f"""
                CREATE TRIGGER trg_abort_trunc_boom
                BEFORE INSERT ON "{dto.table_name}"
                WHEN NEW."ORDER_ID" = 'TRUNC_BOOM'
                BEGIN
                    SELECT RAISE(ABORT, 'Truncate insert failed');
                END;
                """
            )
        )

    bad_trunc_df = pl.DataFrame(
        {
            "ORDER_ID": ["OK_1", "TRUNC_BOOM"],
            "ORG_CODE": ["HCM", "HCM"],
            "TX_DATE": [date(2026, 4, 2)] * 2,
            "CREATED_TS": [None] * 2,
            "AMOUNT": [Decimal("1"), Decimal("2")],
        }
    )
    with pytest.raises(Exception, match="Truncate insert failed"):
        write_dataframe_to_dataset(
            sqlite_engine,
            dto.table_name,
            dto.columns,
            bad_trunc_df,
            batch_id=3,
            write_mode="TRUNCATE_LOAD",
        )

    with sqlite_engine.connect() as conn:
        ids_after = [
            str(r[0])
            for r in conn.execute(text(f'SELECT "ORDER_ID" FROM "{dto.table_name}" ORDER BY "ORDER_ID"')).fetchall()
        ]
        assert ids_after == ["NEW_1", "NEW_2"]

    # Also verify read_raw_tabular_file & validate_and_prepare_dataset_df direct usage
    raw_csv_df = pl.DataFrame({"ORDER_ID": ["X1"], "ORG_CODE": ["hcm"], "TX_DATE": ["2026-05-01"], "AMOUNT": ["12.5"]})
    valid_df, errs, rej_cnt, missing_cols = validate_and_prepare_dataset_df(raw_csv_df, dto.columns)
    assert errs == []
    assert rej_cnt == 0
    assert missing_cols == []
    assert valid_df.height == 1


def test_read_raw_tabular_file_rejects_disallowed_extension(tmp_path: Path) -> None:
    bad_file = tmp_path / "malicious.exe"
    bad_file.write_bytes(b"MZ")
    with pytest.raises(ServiceError):
        read_raw_tabular_file(bad_file)


def test_already_prepared_prevents_double_multiply_and_value_map(sqlite_engine: Engine) -> None:
    cols = [
        DatasetColSpec(col_name="ORDER_ID", label="Mã đơn", data_type="STRING", is_required=True, is_business_key=True),
        DatasetColSpec(
            col_name="TIER",
            label="Hạng",
            data_type="STRING",
            is_required=True,
            norm_rules=[{"value_map": {"A": "B", "B": "C"}}],
        ),
        DatasetColSpec(
            col_name="AMOUNT",
            label="Tiền (nghìn)",
            data_type="NUMBER",
            precision=28,
            scale=6,
            is_required=True,
            norm_rules=[{"multiply": 1000}],
        ),
    ]
    dto = DatasetCreateDTO(code="NORM_ONCE", name="Norm Once", columns=cols, default_write_mode="APPEND")
    create_physical_dataset_table(sqlite_engine, dto)

    raw_df = pl.DataFrame({"ORDER_ID": ["O1"], "TIER": ["A"], "AMOUNT": ["15"]})
    valid_df, errs, rej, missing = validate_and_prepare_dataset_df(raw_df, cols)
    assert errs == [] and rej == 0 and missing == []
    assert valid_df["TIER"][0] == "B"
    assert valid_df["AMOUNT"][0] == Decimal("15000")

    # 1. Passing valid_df with already_prepared=True preserves TIER='B' and AMOUNT=15000
    write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        cols,
        valid_df,
        batch_id=1,
        write_mode="APPEND",
        already_prepared=True,
    )

    # 2. Passing pre-typed Decimal without already_prepared also does not double-multiply Decimal
    direct_dec_df = pl.DataFrame({"ORDER_ID": ["O2"], "TIER": ["X"], "AMOUNT": [Decimal("15000")]})
    write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        cols,
        direct_dec_df,
        batch_id=2,
        write_mode="APPEND",
    )

    with sqlite_engine.connect() as conn:
        rows = conn.execute(
            text(f'SELECT "ORDER_ID", "TIER", "AMOUNT" FROM "{dto.table_name}" ORDER BY "ORDER_ID"')
        ).fetchall()
        assert rows[0][0] == "O1"
        assert rows[0][1] == "B"
        assert Decimal(str(rows[0][2])) == Decimal("15000")
        assert rows[1][0] == "O2"
        assert Decimal(str(rows[1][2])) == Decimal("15000")


def test_replace_range_datetime_partition_subsecond_upper_bound(sqlite_engine: Engine) -> None:
    cols = [
        DatasetColSpec(col_name="EVENT_ID", label="Mã sự kiện", data_type="STRING", is_required=True),
        DatasetColSpec(col_name="EVENT_TS", label="Thời điểm", data_type="DATETIME", is_required=True),
        DatasetColSpec(col_name="AMOUNT", label="Tiền", data_type="NUMBER", is_required=True),
    ]
    dto = DatasetCreateDTO(
        code="SUBSEC_RANGE",
        name="Subsecond Datetime Partition",
        columns=cols,
        partition_col="EVENT_TS",
        default_write_mode="REPLACE_RANGE",
    )
    create_physical_dataset_table(sqlite_engine, dto)

    seed_df = pl.DataFrame(
        {
            "EVENT_ID": ["OLD_FEB_END", "MAR_START"],
            "EVENT_TS": [
                datetime(2026, 2, 28, 23, 59, 59, 500000),
                datetime(2026, 3, 1, 0, 0, 0),
            ],
            "AMOUNT": [Decimal("10"), Decimal("20")],
        }
    )
    write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        cols,
        seed_df,
        batch_id=1,
        write_mode="APPEND",
        already_prepared=True,
    )

    new_feb_df = pl.DataFrame(
        {
            "EVENT_ID": ["NEW_FEB_SUBSEC"],
            "EVENT_TS": [datetime(2026, 2, 28, 23, 59, 59, 500000)],
            "AMOUNT": [Decimal("99.99")],
        }
    )
    summary = write_dataframe_to_dataset(
        sqlite_engine,
        dto.table_name,
        cols,
        new_feb_df,
        batch_id=2,
        write_mode="REPLACE_RANGE",
        partition_col="EVENT_TS",
        range_from="2026-02-01",
        range_to="2026-02-28",
        already_prepared=True,
    )
    assert summary.deleted_rows == 1
    assert summary.inserted_rows == 1

    with sqlite_engine.connect() as conn:
        surviving = [
            str(r[0])
            for r in conn.execute(text(f'SELECT "EVENT_ID" FROM "{dto.table_name}" ORDER BY "EVENT_TS"')).fetchall()
        ]
        assert surviving == ["NEW_FEB_SUBSEC", "MAR_START"]


def test_dataset_update_dto_validates_partition_and_org_col() -> None:
    upd_blank = DatasetUpdateDTO(partition_col="   ", org_col="")
    assert upd_blank.partition_col is None
    assert upd_blank.org_col is None

    upd_ok = DatasetUpdateDTO(partition_col=" TX_DATE ", org_col=" ORG_CODE ")
    assert upd_ok.partition_col == "TX_DATE"
    assert upd_ok.org_col == "ORG_CODE"

    for bad in ("1BAD", "__ID", "DROP TABLE", "lower_col"):
        with pytest.raises(ValidationError):
            DatasetUpdateDTO(partition_col=bad)
        with pytest.raises(ValidationError):
            DatasetUpdateDTO(org_col=bad)
