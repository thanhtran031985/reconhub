"""Tests cho cô lập Catalog/SQL Guard với PURPOSE='DATASET' và chạy Recon Run từ bảng RECON_DS_<CODE>."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import polars as pl
import pytest
from sqlalchemy import create_engine, select, text

from app.core.context import Ctx, Role
from app.core.crypto import encrypt_secret
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_result_row,
    recon_run,
    recon_run_summary,
    recon_template,
    recon_template_version,
)
from app.engine.catalog import (
    estimate_table_rows,
    invalidate_catalog_cache,
    list_columns,
    list_schema_table_stats,
    list_table_constraints,
    list_tables,
)
from app.schemas.errors import ErrorCode, ServiceError


def _inserted_id(res: Any) -> int:
    pk = res.inserted_primary_key
    assert pk is not None
    return int(pk[0])


@pytest.fixture
def dataset_recon_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Dựng môi trường RECON_APP SQLite có bảng nhạy cảm + bảng RECON_DS_SALES + DB nguồn ngoài."""
    invalidate_catalog_cache()
    app_db_path = tmp_path / "recon_app_ds.db"
    ext_db_path = tmp_path / "external_source.db"
    app_url = f"sqlite:///{app_db_path.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", app_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "test-secret-key-dataset-recon-12345")

    from app.core.config import get_settings

    get_settings.cache_clear()

    app_engine = create_engine(app_url)
    metadata.create_all(app_engine)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with app_engine.begin() as conn:
        # Tạo bảng vật lý Dataset RECON_DS_SALES (gồm cột hệ thống __* và cột nghiệp vụ)
        conn.execute(
            text(
                """
                CREATE TABLE RECON_DS_SALES (
                    __ID INTEGER PRIMARY KEY AUTOINCREMENT,
                    __BATCH_ID INTEGER NOT NULL,
                    __ROW_NO INTEGER NOT NULL,
                    __INGESTED_AT DATETIME NOT NULL,
                    __UPDATED_AT DATETIME,
                    INVOICE_NO VARCHAR(60) NOT NULL,
                    INV_DATETIME VARCHAR(40) NOT NULL,
                    POINT VARCHAR(60),
                    AMOUNT NUMERIC(28, 6) NOT NULL,
                    QTY NUMERIC(28, 6) NOT NULL,
                    UNIQUE (INVOICE_NO)
                )
                """
            )
        )
        # Bảng Dataset thứ 2 để kiểm tra JOIN hợp lệ trên sql_guard & catalog
        conn.execute(
            text(
                """
                CREATE TABLE RECON_DS_POINTS (
                    __ID INTEGER PRIMARY KEY AUTOINCREMENT,
                    __BATCH_ID INTEGER NOT NULL,
                    __ROW_NO INTEGER NOT NULL,
                    __INGESTED_AT DATETIME NOT NULL,
                    __UPDATED_AT DATETIME,
                    POINT_CODE VARCHAR(60) NOT NULL,
                    POINT_NAME VARCHAR(200) NOT NULL
                )
                """
            )
        )

        # Nạp 5 dòng vào RECON_DS_SALES:
        # - 3 dòng trong khoảng [2026-02-01 00:00:00 .. 2026-02-05 23:59:59]:
        #   * INV001: khớp hoàn toàn với DB nguồn (1000.50, qty 2)
        #   * INV002: lệch tiền với DB nguồn (Dataset=2500.00 vs DB=2400.00)
        #   * INV003: chỉ có ở Dataset, thiếu trong DB nguồn (500.00, qty 1)
        # - 2 dòng NGOÀI khoảng thời gian (2026-01-31 và 2026-02-06) -> EXCEL_ROWS_OUT_OF_RANGE = 2
        conn.execute(
            text(
                """
                INSERT INTO RECON_DS_SALES
                (__BATCH_ID, __ROW_NO, __INGESTED_AT, INVOICE_NO, INV_DATETIME, POINT, AMOUNT, QTY)
                VALUES
                (1, 2, '2026-02-10 08:00:00', 'INV001', '2026-02-02 10:15:00', 'P01', 1000.50, 2),
                (1, 3, '2026-02-10 08:00:00', 'INV002', '2026-02-03 14:30:00', 'P01', 2500.00, 5),
                (1, 4, '2026-02-10 08:00:00', 'INV003', '2026-02-04 09:00:00', 'P02', 500.00, 1),
                (1, 5, '2026-02-10 08:00:00', 'INV_BEFORE', '2026-01-31 23:59:59', 'P01', 999.00, 1),
                (2, 2, '2026-02-10 09:00:00', 'INV_AFTER', '2026-02-06 00:00:01', 'P02', 888.00, 1)
                """
            )
        )

        # Data Source nội bộ PURPOSE = 'DATASET' trỏ vào chính RECON_APP (FILE_PATH=None)
        res_ds_internal = conn.execute(
            recon_data_source.insert().values(
                NAME="RECON_APP_DATASET",
                ENV="DEV",
                PURPOSE="DATASET",
                DB_TYPE="SQLITE",
                FILE_PATH=None,
                CALL_TIMEOUT_S=60,
                MAX_ROWS=1_000_000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        dataset_ds_id = _inserted_id(res_ds_internal)

        # Data Source Oracle PURPOSE = 'DATASET' (để kiểm tra nhánh Oracle catalog isolation)
        res_ora_ds = conn.execute(
            recon_data_source.insert().values(
                NAME="ORA_RECON_APP_DATASET",
                ENV="DEV",
                PURPOSE="DATASET",
                DB_TYPE="ORACLE",
                HOST="10.0.0.99",
                PORT=1521,
                SERVICE_NAME="ORCLPDB",
                USERNAME="RECON_APP",
                PASSWORD_ENC=encrypt_secret("secret"),
                DEFAULT_SCHEMA="RECON_APP",
                CALL_TIMEOUT_S=60,
                MAX_ROWS=1_000_000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ora_dataset_ds_id = _inserted_id(res_ora_ds)

        # Data Source ngoài để chạy đối soát (SQLite external DB)
        res_ext = conn.execute(
            recon_data_source.insert().values(
                NAME="EXT_BILLING_DB",
                ENV="DEV",
                PURPOSE="SOURCE",
                DB_TYPE="SQLITE",
                FILE_PATH=str(ext_db_path),
                CALL_TIMEOUT_S=60,
                MAX_ROWS=1_000_000,
                IS_ACTIVE="Y",
                IS_CURRENT_METADATA="N",
                CREATED_BY="admin",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        ext_ds_id = _inserted_id(res_ext)

    # Dựng DB nguồn đối soát ngoài (chứa INV001 khớp, INV002 lệch, INV004 thiếu trong Dataset, và 1 dòng ngoài khoảng)
    ext_engine = create_engine(f"sqlite:///{ext_db_path.as_posix()}")
    with ext_engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE SRC_FACT_INVOICE (
                    INVOICE_NO TEXT NOT NULL,
                    INVOICE_DATE TEXT NOT NULL,
                    COLLECT_POINT TEXT,
                    AMOUNT NUMERIC NOT NULL,
                    QUANTITY NUMERIC NOT NULL,
                    ORG_CODE TEXT NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO SRC_FACT_INVOICE
                (INVOICE_NO, INVOICE_DATE, COLLECT_POINT, AMOUNT, QUANTITY, ORG_CODE)
                VALUES
                ('INV001', '2026-02-02 10:15:00', 'P01', 1000.50, 2, 'BDP'),
                ('INV002', '2026-02-03 14:30:00', 'P01', 2400.00, 5, 'BDP'),
                ('INV004', '2026-02-04 16:00:00', 'P02', 750.00, 3, 'BDP'),
                ('INV_EXT_OUT', '2026-01-20 08:00:00', 'P01', 300.00, 1, 'BDP')
                """
            )
        )

    yield {
        "app_engine": app_engine,
        "ext_engine": ext_engine,
        "dataset_ds_id": dataset_ds_id,
        "ora_dataset_ds_id": ora_dataset_ds_id,
        "ext_ds_id": ext_ds_id,
    }

    invalidate_catalog_cache()
    ext_engine.dispose()
    app_engine.dispose()


def test_catalog_sqlite_dataset_purpose_strictly_whitelists_recon_ds_tables(
    dataset_recon_env: dict[str, Any],
) -> None:
    """PURPOSE='DATASET' trên SQLite chỉ trả bảng RECON_DS_*, ẩn tuyệt đối bảng hệ thống và cột __*."""
    ds_id = int(dataset_recon_env["dataset_ds_id"])

    tables = list_tables(ds_id)
    table_names = [t["name"] for t in tables]
    assert set(table_names) == {"RECON_DS_SALES", "RECON_DS_POINTS"}
    for forbidden in ("RECON_USER", "RECON_DATA_SOURCE", "RECON_AUDIT_LOG", "RECON_RUN", "RECON_DATASET"):
        assert forbidden not in table_names

    # Tìm kiếm q='USER' không bao giờ lộ RECON_USER
    assert list_tables(ds_id, q="USER") == []
    assert [t["name"] for t in list_tables(ds_id, q="SALES")] == ["RECON_DS_SALES"]

    # list_columns & list_table_constraints & estimate_table_rows chặn bảng nhạy cảm
    assert list_columns(ds_id, None, "RECON_USER") == []
    assert list_columns(ds_id, "main", "RECON_DATA_SOURCE") == []
    assert list_columns(ds_id, "main", "RECON_AUDIT_LOG") == []
    assert list_table_constraints(ds_id, None, "RECON_USER") == {
        "primary_key": [],
        "unique_keys": [],
        "foreign_keys": [],
    }
    assert estimate_table_rows(ds_id, None, "RECON_USER") is None

    # Bảng RECON_DS_SALES trả đầy đủ cột nghiệp vụ, ẩn sạch các cột nội bộ __*
    sales_cols = list_columns(ds_id, None, "RECON_DS_SALES")
    col_names = [c["name"] for c in sales_cols]
    assert col_names == ["INVOICE_NO", "INV_DATETIME", "POINT", "AMOUNT", "QTY"]
    assert all(not c.startswith("__") for c in col_names)

    # Constraints của RECON_DS_SALES không lộ __ID nội bộ nhưng giữ unique key nghiệp vụ
    sales_cons = list_table_constraints(ds_id, None, "RECON_DS_SALES")
    assert "__ID" not in sales_cons["primary_key"]
    assert ["INVOICE_NO"] in sales_cons["unique_keys"]
    assert estimate_table_rows(ds_id, None, "RECON_DS_SALES") == 5

    stats = list_schema_table_stats(ds_id)
    assert {s["name"] for s in stats} == {"RECON_DS_SALES", "RECON_DS_POINTS"}


def test_catalog_hides_deactivated_dataset_and_report_source_enforces_guard(
    dataset_recon_env: dict[str, Any],
) -> None:
    """Dataset có IS_ACTIVE='N' bị ẩn khỏi catalog và describe_report_sql chặn đọc RECON_USER."""
    from app.services.report_source import describe_report_sql

    app_engine = dataset_recon_env["app_engine"]
    ds_id = int(dataset_recon_env["dataset_ds_id"])
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # Đăng ký RECON_DS_POINTS ở trạng thái IS_ACTIVE = 'N'
    with app_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO RECON_DATASET "
                "(CODE, NAME, TABLE_NAME, DEFAULT_WRITE_MODE, ROW_COUNT_CACHED, IS_ACTIVE, "
                "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                "VALUES ('POINTS', 'Điểm thu', 'RECON_DS_POINTS', 'APPEND', 0, 'N', "
                "'admin', :now, 'admin', :now, 1)"
            ),
            {"now": now},
        )

    assert [t["name"] for t in list_tables(ds_id)] == ["RECON_DS_SALES"]
    assert list_columns(ds_id, None, "RECON_DS_POINTS") == []

    # describe_report_sql chặn truy vấn RECON_USER qua Data Source PURPOSE='DATASET'
    with pytest.raises(ServiceError) as exc_info:
        describe_report_sql(ds_id, "SELECT USERNAME, PASSWORD_HASH FROM RECON_USER", 30)
    assert exc_info.value.code == ErrorCode.SQL_NOT_ALLOWED

    # Nhưng cho phép truy vấn bảng RECON_DS_SALES hợp lệ
    desc_ok = describe_report_sql(ds_id, "SELECT INVOICE_NO, AMOUNT FROM RECON_DS_SALES", 30)
    assert [c["name"] for c in desc_ok["columns"]] == ["INVOICE_NO", "AMOUNT"]


def test_open_checked_connection_does_not_poison_recon_engine_pool_and_handles_oracle_dataset(
    dataset_recon_env: dict[str, Any],
) -> None:
    """open_checked_connection & SourceFetcherWrapper không làm hỏng pool ghi của get_recon_engine()."""
    from app.db.engine import get_recon_engine
    from app.db.metadata import recon_audit_log
    from app.services.report_source import open_checked_connection
    from app.services.run_executor import SourceFetcherWrapper

    ds_id = int(dataset_recon_env["dataset_ds_id"])
    ora_ds_id = int(dataset_recon_env["ora_dataset_ds_id"])
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    # 1. Đọc qua open_checked_connection (PURPOSE='DATASET', FILE_PATH=None)
    with open_checked_connection(ds_id, 30) as ro_conn:
        cur = ro_conn.cursor()
        rows = cur.execute("SELECT COUNT(*) FROM RECON_DS_SALES").fetchall()
        cur.close()
        assert rows[0][0] == 5

    # 2. Đọc qua SourceFetcherWrapper trên cùng Data Source nội bộ
    fetcher = SourceFetcherWrapper(ds_id=ds_id, max_rows=100, timeout=30)
    fetched_df = fetcher.fetch_df(None, "SELECT INVOICE_NO, AMOUNT FROM RECON_DS_SALES", {})
    assert fetched_df.height == 5

    # 3. Ngay sau đó ghi vào get_recon_engine() phải thành công (pool không bị dính PRAGMA query_only=1)
    recon_eng = get_recon_engine()
    with recon_eng.begin() as conn:
        conn.execute(
            recon_audit_log.insert().values(
                ENTITY="RECON_DATASET",
                ENTITY_ID="1",
                ACTION="VERIFY_WRITABLE_POOL",
                OLD_JSON=None,
                NEW_JSON={"ok": True},
                ACTOR="admin",
                CREATED_AT=now,
            )
        )

    # 4. Oracle PURPOSE='DATASET': bỏ qua _assert_read_only khi HOST có cấu hình, và dùng engine nội bộ khi HOST trống
    mock_ora_conn = MagicMock()
    with (
        patch("app.services.report_source.open_source_connection", return_value=mock_ora_conn),
        patch("app.services.report_source._assert_read_only") as mock_ro_assert,
    ):
        with open_checked_connection(ora_ds_id, 30) as c_ora:
            assert c_ora is mock_ora_conn
        mock_ro_assert.assert_not_called()

    with recon_eng.begin() as conn:
        ora_local_id = _inserted_id(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="ORA_LOCAL_DATASET",
                    ENV="DEV",
                    PURPOSE="DATASET",
                    DB_TYPE="ORACLE",
                    HOST=None,
                    CALL_TIMEOUT_S=30,
                    MAX_ROWS=100_000,
                    IS_ACTIVE="Y",
                    IS_CURRENT_METADATA="N",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
    with open_checked_connection(ora_local_id, 30) as c_local:
        assert c_local is not None


def test_catalog_oracle_dataset_purpose_isolation(dataset_recon_env: dict[str, Any]) -> None:
    """PURPOSE='DATASET' trên kết nối Oracle RECON_APP cũng lọc cứng RECON_DS_* và ẩn cột __*."""
    ora_ds_id = int(dataset_recon_env["ora_dataset_ds_id"])

    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    with patch("app.engine.catalog.open_source_connection", return_value=mock_conn):
        # 1. list_tables lọc bỏ RECON_USER, RECON_DATA_SOURCE, RECON_DATASET
        mock_cursor.fetchall.return_value = [
            ("RECON_USER", "TABLE"),
            ("RECON_DATA_SOURCE", "TABLE"),
            ("RECON_DATASET", "TABLE"),
            ("RECON_DS_SALES", "TABLE"),
        ]
        tbls = list_tables(ora_ds_id, schema="RECON_APP")
        assert [t["name"] for t in tbls] == ["RECON_DS_SALES"]

        # 2. list_columns trên RECON_USER bị từ chối ngay (không gọi DB)
        mock_cursor.execute.reset_mock()
        assert list_columns(ora_ds_id, None, "RECON_USER") == []
        assert list_table_constraints(ora_ds_id, None, "RECON_USER") == {
            "primary_key": [],
            "unique_keys": [],
            "foreign_keys": [],
        }
        assert estimate_table_rows(ora_ds_id, None, "RECON_USER") is None
        assert mock_cursor.execute.call_count == 0

        # 3. list_columns trên RECON_DS_SALES ẩn các cột __*
        mock_cursor.fetchall.return_value = [
            ("__ID", "NUMBER", "N", 22, 19, 0),
            ("__BATCH_ID", "NUMBER", "N", 22, 19, 0),
            ("__ROW_NO", "NUMBER", "N", 22, 10, 0),
            ("__INGESTED_AT", "TIMESTAMP(6)", "N", 11, None, None),
            ("__UPDATED_AT", "TIMESTAMP(6)", "Y", 11, None, None),
            ("INVOICE_NO", "VARCHAR2", "N", 60, None, None),
            ("AMOUNT", "NUMBER", "N", 22, 28, 6),
        ]
        cols = list_columns(ora_ds_id, None, "RECON_DS_SALES")
        assert [c["name"] for c in cols] == ["INVOICE_NO", "AMOUNT"]


def test_sql_guard_check_dataset_source_tables() -> None:
    """check_dataset_source_tables chặn mọi truy vấn chạm bảng ngoài RECON_DS_*."""
    from app.engine.sql_guard import check_dataset_source_tables

    # Hợp lệ: truy vấn đơn bảng, schema-qualified, JOIN giữa các bảng RECON_DS_*, CTE, EXTRACT(... FROM ...)
    ok_cases = [
        "SELECT INVOICE_NO, SUM(AMOUNT) FROM RECON_DS_SALES GROUP BY INVOICE_NO",
        'SELECT "t1"."INVOICE_NO" FROM "main"."RECON_DS_SALES" "t1" WHERE "t1"."AMOUNT" > :min_amt',
        (
            "SELECT s.INVOICE_NO, p.POINT_NAME "
            "FROM RECON_DS_SALES s INNER JOIN RECON_DS_POINTS p ON s.POINT = p.POINT_CODE"
        ),
        "WITH base AS (SELECT INVOICE_NO, AMOUNT FROM RECON_DS_SALES) SELECT * FROM base",
        "SELECT EXTRACT(YEAR FROM INV_DATETIME) AS YR, COUNT(*) FROM RECON_DS_SALES GROUP BY 1",
    ]
    for sql in ok_cases:
        ok, err = check_dataset_source_tables(sql)
        assert ok is True, f"SQL hợp lệ bị chặn oan ({sql}): {err}"
        assert err is None

    # Bị chặn: bảng nhạy cảm trực tiếp, JOIN, comma-join, subquery, CTE, schema giả mạo, pragma/sqlite_master
    bad_cases = [
        "SELECT USERNAME, PASSWORD_HASH FROM RECON_USER",
        'SELECT * FROM "RECON_DATA_SOURCE"',
        "SELECT * FROM RECON_AUDIT_LOG",
        "SELECT * FROM RECON_DATASET",
        "SELECT s.* FROM RECON_DS_SALES s LEFT JOIN RECON_USER u ON s.INVOICE_NO = u.USERNAME",
        "SELECT * FROM RECON_DS_SALES s, RECON_USER u WHERE s.INVOICE_NO = u.USERNAME",
        "SELECT (SELECT PASSWORD_HASH FROM RECON_USER LIMIT 1) AS PW FROM RECON_DS_SALES",
        "SELECT * FROM RECON_DS_SALES WHERE INVOICE_NO IN (SELECT USERNAME FROM RECON_USER)",
        "WITH RECON_DS_FAKE AS (SELECT * FROM RECON_USER) SELECT * FROM RECON_DS_FAKE",
        "SELECT * FROM RECON_DS_SALES.RECON_USER",
        "SELECT b.PASSWORD_HASH FROM RECON_DS_SALES a NOT INDEXED JOIN RECON_USER b ON 1=1",
        "SELECT * FROM RECON_DS_SALES INDEXED BY idx_sales, RECON_USER",
        "SELECT * FROM (RECON_DS_SALES a NOT INDEXED JOIN RECON_USER b ON 1=1)",
        "SELECT * FROM RECON_DS_SALES SAMPLE(10) JOIN RECON_USER ON 1=1",
        "SELECT * FROM `RECON_USER`",
        "SELECT * FROM [RECON_USER]",
        "SELECT * FROM `RECON_DS_SALES`",
        "SELECT * FROM [RECON_DS_SALES]",
        "SELECT * FROM RECON_DS_ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "SELECT * FROM sqlite_master",
        "SELECT * FROM pragma_table_info('RECON_USER')",
        "SELECT sqlite_version()",
        "DELETE FROM RECON_DS_SALES",
    ]
    for sql in bad_cases:
        ok, err = check_dataset_source_tables(sql)
        assert ok is False, f"SQL vi phạm không bị chặn: {sql}"
        assert err is not None and len(err) > 0


def test_dataset_recon_reader_string_first_format_and_security(dataset_recon_env: dict[str, Any]) -> None:
    """read_dataset_for_recon đọc bảng RECON_DS_* sang Polars DataFrame string-first kèm __row_no."""
    from app.engine.dataset_recon_reader import read_dataset_for_recon

    df = read_dataset_for_recon("RECON_DS_SALES")
    assert isinstance(df, pl.DataFrame)
    assert df.height == 5
    assert "__row_no" in df.columns
    assert df["__row_no"].dtype == pl.Int64
    assert df["__row_no"].to_list() == [1, 2, 3, 4, 5]

    biz_cols = [c for c in df.columns if c != "__row_no"]
    assert biz_cols == ["INVOICE_NO", "INV_DATETIME", "POINT", "AMOUNT", "QTY"]
    for col in biz_cols:
        assert df[col].dtype == pl.Utf8
        assert not col.startswith("__")

    first_row = df.filter(pl.col("INVOICE_NO") == "INV001").to_dicts()[0]
    assert Decimal(first_row["AMOUNT"]) == Decimal("1000.50")

    # Tuyệt đối từ chối đọc bảng không phải RECON_DS_*
    with pytest.raises(ServiceError) as exc_info:
        read_dataset_for_recon("RECON_USER")
    assert exc_info.value.code == ErrorCode.SQL_NOT_ALLOWED


def test_end_to_end_recon_run_from_dataset_table_counts_out_of_range(
    dataset_recon_env: dict[str, Any],
) -> None:
    """Tạo và thực thi Recon Run từ RECON_DS_SALES đối soát với DB nguồn ngoài, đếm đúng dòng ngoài [p_from, p_to]."""
    from app.schemas.run_params import CreateRunParams, RunCreateParams
    from app.services.run_executor import execute_run
    from app.services.run_service import create_run, get_run

    app_engine = dataset_recon_env["app_engine"]
    ext_ds_id = int(dataset_recon_env["ext_ds_id"])
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    template_cfg = {
        "schema_version": 1,
        "file": {
            "sheet": "Sheet1",
            "header_row": 1,
            "data_start_row": 2,
            "skip_footer_rows": 0,
            "detect_by_headers": ["Số hóa đơn", "Ngày lập", "Thành tiền"],
            "row_filters": {"drop_if": [{"excel_col": "Số hóa đơn", "op": "is_null"}], "keep_if": []},
            "thousand_sep": ",",
            "decimal_sep": ".",
        },
        "fields": [
            {
                "name": "INVOICE_NO",
                "label": "Số hóa đơn",
                "excel": "Số hóa đơn",
                "db": "INVOICE_NO",
                "type": "text",
                "norm": ["trim", "upper"],
                "required": True,
            },
            {
                "name": "INV_DATETIME",
                "label": "Ngày lập",
                "excel": "Ngày lập",
                "db": "INVOICE_DATE",
                "type": "datetime",
                "format": "dd/MM/yyyy HH:mm:ss",
                "required": True,
            },
            {
                "name": "POINT",
                "label": "Điểm thu",
                "excel": "Điểm thu",
                "db": "COLLECT_POINT",
                "type": "text",
                "norm": ["trim", "upper"],
            },
            {"name": "AMOUNT", "label": "Thành tiền", "excel": "Thành tiền", "db": "AMOUNT", "type": "number"},
            {"name": "QTY", "label": "Số lượng", "excel": "Số lượng", "db": "QUANTITY", "type": "number"},
        ],
        "derived": [],
        "db_source": {
            "kind": "table",
            "table": "SRC_FACT_INVOICE",
            "filters": [
                {"param": "p_from", "column": "INVOICE_DATE", "op": ">=", "cast": "none"},
                {"param": "p_to", "column": "INVOICE_DATE", "op": "<=", "cast": "none"},
                {"param": "p_org", "column": "ORG_CODE", "op": "=", "cast": "none"},
            ],
            "static_where": [],
            "sql": None,
            "params": [
                {"name": "p_from", "type": "datetime", "source": "user", "label": "Từ ngày", "required": True},
                {"name": "p_to", "type": "datetime", "source": "user", "label": "Đến ngày", "required": True},
                {
                    "name": "p_org",
                    "type": "text",
                    "source": "default",
                    "default": "BDP",
                    "label": "Đơn vị",
                    "required": True,
                },
            ],
            "pushdown_aggregate": True,
        },
        "time_filter": {
            "excel_field": "INV_DATETIME",
            "db_column": "INVOICE_DATE",
            "granularity": "datetime",
            "max_range_days": 93,
        },
        "control_total": None,
        "profiles": [
            {
                "code": "BY_INVOICE",
                "name": "Theo số hóa đơn",
                "is_default": True,
                "aggregate": True,
                "group_by": ["INVOICE_NO"],
                "filters": [],
                "main_measure": "TOTAL_AMOUNT",
                "measures": [
                    {
                        "name": "TOTAL_AMOUNT",
                        "label": "Tổng tiền",
                        "agg": "sum",
                        "field": "AMOUNT",
                        "compare": "abs_tol",
                        "tolerance": 1,
                        "round": 2,
                    },
                    {
                        "name": "TOTAL_QTY",
                        "label": "Số lượng",
                        "agg": "sum",
                        "field": "QTY",
                        "compare": "exact",
                        "round": 0,
                    },
                ],
            }
        ],
    }

    with app_engine.begin() as conn:
        tmpl_id = _inserted_id(
            conn.execute(
                recon_template.insert().values(
                    CODE="DS_SALES_RECON",
                    NAME="Đối soát doanh thu từ Dataset",
                    OWNER="admin",
                    STATUS="ACTIVE",
                    CURRENT_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )
        conn.execute(
            recon_template_version.insert().values(
                TEMPLATE_ID=tmpl_id,
                VERSION=1,
                STATUS="ACTIVE",
                CONFIG_JSON=template_cfg,
                DATA_SOURCE_ID=ext_ds_id,
                DRY_RUN_OK="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                ACTIVATED_AT=now,
            )
        )
        # Đăng ký RECON_DATASET để kiểm tra cả input_dataset_id
        raw_ins = conn.execute(
            text(
                "INSERT INTO RECON_DATASET "
                "(CODE, NAME, TABLE_NAME, DEFAULT_WRITE_MODE, ROW_COUNT_CACHED, IS_ACTIVE, "
                "CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION) "
                "VALUES ('SALES', 'Doanh thu bán hàng', 'RECON_DS_SALES', 'APPEND', 5, 'Y', "
                "'admin', :now, 'admin', :now, 1)"
            ),
            {"now": now},
        )
        reg_ds_id = int(raw_ins.lastrowid)

    admin_ctx = Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN])

    # Tạo run từ bảng Dataset RECON_DS_SALES (hỗ trợ cả dataset_table và input_dataset_id)
    create_res = create_run(
        admin_ctx,
        RunCreateParams(
            template_id=tmpl_id,
            input_dataset_id=reg_ds_id,
            profile_code="BY_INVOICE",
            p_from=datetime(2026, 2, 1, 0, 0, 0),
            p_to=datetime(2026, 2, 5, 23, 59, 59),
        ),
    )
    assert create_res.ok, f"create_run lỗi: {create_res.code} - {create_res.message}"
    assert create_res.data is not None
    run_id = int(create_res.data["run_id"])

    # Chặn tạo trùng run QUEUED trên cùng Dataset + khoảng thời gian
    dup_res = create_run(
        admin_ctx,
        CreateRunParams(
            template_id=tmpl_id,
            dataset_table="RECON_DS_SALES",
            profile_code="BY_INVOICE",
            p_from=datetime(2026, 2, 1, 0, 0, 0),
            p_to=datetime(2026, 2, 5, 23, 59, 59),
        ),
    )
    assert not dup_res.ok
    assert dup_res.code == ErrorCode.VALIDATION_ERROR

    # Thực thi run end-to-end với DB nguồn ngoài thật (SQLite EXT_BILLING_DB)
    exec_res = execute_run(run_id)
    assert exec_res["status"] == "DONE", f"execute_run thất bại: {exec_res}"

    with app_engine.connect() as conn:
        run_row = conn.execute(select(recon_run).where(recon_run.c.ID == run_id)).mappings().first()
        assert run_row is not None
        assert run_row["FILE_ID"] is None
        assert run_row["PARAMS_JSON"]["dataset_table"] == "RECON_DS_SALES"
        assert run_row["PARAMS_JSON"]["dataset_id"] == reg_ds_id
        assert run_row["PARAMS_JSON"]["dataset_code"] == "SALES"

        summ = conn.execute(select(recon_run_summary).where(recon_run_summary.c.RUN_ID == run_id)).mappings().first()
        assert summ is not None
        assert summ["EXCEL_ROWS_READ"] == 5
        assert summ["EXCEL_ROWS_OUT_OF_RANGE"] == 2
        assert summ["EXCEL_ROWS_INVALID"] == 0
        assert summ["EXCEL_GROUPS"] == 3
        assert summ["DB_GROUPS"] == 3
        assert summ["CNT_MATCHED"] == 1
        assert summ["CNT_MISMATCH"] == 1
        assert summ["CNT_MISSING_IN_DB"] == 1
        assert summ["CNT_MISSING_IN_EXCEL"] == 1

        res_rows = {
            r["KEY_TEXT"]: r["STATUS"]
            for r in conn.execute(select(recon_result_row).where(recon_result_row.c.RUN_ID == run_id)).mappings().all()
        }
        assert res_rows == {
            "INV001": "MATCHED",
            "INV002": "MISMATCH",
            "INV003": "MISSING_IN_DB",
            "INV004": "MISSING_IN_EXCEL",
        }

    detail_res = get_run(admin_ctx, run_id)
    assert detail_res.ok
    assert detail_res.data is not None
    assert detail_res.data["dataset_table"] == "RECON_DS_SALES"
    assert detail_res.data["filename"] == "[Dataset] RECON_DS_SALES"
