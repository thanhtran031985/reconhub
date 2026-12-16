"""Engine sinh & thực thi DDL bảng vật lý RECON_DS_<CODE> (SQLite & Oracle)."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, text

from app.db.dialect import (
    dataset_alter_add_column_sql,
    dataset_column_type_sql,
    dataset_create_index_sql,
    dataset_create_table_sql,
    dataset_drop_table_sql,
    dataset_lifecycle_columns_ddl_map,
    dataset_system_columns_ddl,
    normalize_dataset_dialect,
    resolve_conn_dialect_name,
)
from app.engine.sql_dialect import quote_identifier
from app.schemas.dataset import (
    DATASET_TABLE_PREFIX,
    DEFAULT_NUMBER_PRECISION,
    DEFAULT_NUMBER_SCALE,
    DEFAULT_STRING_MAX_LENGTH,
    DatasetAddColDTO,
    DatasetColSpec,
    DatasetCreateDTO,
    validate_dataset_col_name,
    validate_dataset_table_name,
)
from app.schemas.errors import ServiceError

_ERR_INVALID_SCHEMA = "DATASET_INVALID_SCHEMA"


def _ensure_valid_table_name(table_name: str) -> str:
    try:
        return validate_dataset_table_name(table_name)
    except ValueError as exc:
        raise ServiceError(_ERR_INVALID_SCHEMA, str(exc)) from exc


def _ensure_valid_col_name(col_name: str) -> str:
    try:
        return validate_dataset_col_name(col_name)
    except ValueError as exc:
        raise ServiceError(_ERR_INVALID_SCHEMA, str(exc)) from exc


def _col_sql_type(col: DatasetColSpec | DatasetAddColDTO, dialect: str) -> str:
    max_len = col.max_length if col.max_length is not None else DEFAULT_STRING_MAX_LENGTH
    prec = col.precision if col.precision is not None else DEFAULT_NUMBER_PRECISION
    scale = col.scale if col.scale is not None else DEFAULT_NUMBER_SCALE
    return dataset_column_type_sql(
        str(col.data_type),
        dialect,
        max_length=max_len,
        precision=prec,
        scale=scale,
    )


def build_create_dataset_table_ddls(
    table_name: str,
    columns: Sequence[DatasetColSpec],
    *,
    business_keys: Sequence[str] | None = None,
    partition_col: str | None = None,
    dialect: str = "SQLITE",
) -> list[str]:
    """Sinh danh sách câu lệnh DDL tạo bảng RECON_DS_<CODE> và các Index vật lý."""
    norm_dialect = normalize_dataset_dialect(dialect)
    safe_table = _ensure_valid_table_name(table_name)
    if not columns:
        raise ServiceError(_ERR_INVALID_SCHEMA, "Dataset bắt buộc có ít nhất 1 cột nghiệp vụ.")

    code_suffix = safe_table[len(DATASET_TABLE_PREFIX) :]
    quoted_table = quote_identifier(safe_table, norm_dialect)

    col_defs: list[str] = list(dataset_system_columns_ddl(norm_dialect))
    col_names_set: set[str] = set()
    for col in columns:
        safe_col = _ensure_valid_col_name(col.col_name)
        if safe_col in col_names_set:
            raise ServiceError(_ERR_INVALID_SCHEMA, f"Trùng tên cột '{safe_col}' khi tạo bảng {safe_table}.")
        col_names_set.add(safe_col)
        col_type = _col_sql_type(col, norm_dialect)
        null_clause = " NOT NULL" if (col.is_required or col.is_business_key) else ""
        col_defs.append(f"{quote_identifier(safe_col, norm_dialect)} {col_type}{null_clause}")

    eff_bks = list(business_keys) if business_keys is not None else [c.col_name for c in columns if c.is_business_key]
    for bk in eff_bks:
        _ensure_valid_col_name(bk)
        if bk not in col_names_set:
            raise ServiceError(
                _ERR_INVALID_SCHEMA, f"Khóa nghiệp vụ '{bk}' không nằm trong danh sách cột bảng {safe_table}."
            )

    eff_part = partition_col.strip() if partition_col and partition_col.strip() else None
    if eff_part is not None:
        _ensure_valid_col_name(eff_part)
        if eff_part not in col_names_set:
            raise ServiceError(
                _ERR_INVALID_SCHEMA, f"Cột phân vùng '{eff_part}' không nằm trong danh sách cột bảng {safe_table}."
            )

    ddls: list[str] = [dataset_create_table_sql(quoted_table, col_defs, norm_dialect)]

    # 1. Automatic index on __BATCH_ID (max length: 6 + 20 + 2 = 28 <= 30 chars)
    idx_batch = quote_identifier(f"IX_DS_{code_suffix}_B", norm_dialect)
    ddls.append(
        dataset_create_index_sql(
            idx_batch,
            quoted_table,
            quote_identifier("__BATCH_ID", norm_dialect),
            norm_dialect,
        )
    )

    # 2. Automatic index on BUSINESS_KEYS
    if eff_bks:
        idx_bk = quote_identifier(f"IX_DS_{code_suffix}_K", norm_dialect)
        quoted_bks = ", ".join(quote_identifier(k, norm_dialect) for k in eff_bks)
        ddls.append(dataset_create_index_sql(idx_bk, quoted_table, quoted_bks, norm_dialect))

    # 3. Automatic index on PARTITION_COL (tránh trùng ORA-01408 nếu trùng hệt BUSINESS_KEYS)
    if eff_part is not None and eff_bks != [eff_part]:
        idx_part = quote_identifier(f"IX_DS_{code_suffix}_P", norm_dialect)
        ddls.append(
            dataset_create_index_sql(
                idx_part,
                quoted_table,
                quote_identifier(eff_part, norm_dialect),
                norm_dialect,
            )
        )

    return ddls


def build_add_dataset_column_ddl(
    table_name: str,
    col: DatasetAddColDTO | DatasetColSpec,
    *,
    dialect: str = "SQLITE",
) -> str:
    """Sinh câu lệnh ALTER TABLE bổ sung cột mới (nullable vật lý để tương thích dữ liệu cũ)."""
    norm_dialect = normalize_dataset_dialect(dialect)
    safe_table = _ensure_valid_table_name(table_name)
    safe_col = _ensure_valid_col_name(col.col_name)
    if getattr(col, "is_business_key", False):
        raise ServiceError(_ERR_INVALID_SCHEMA, "Không thể thêm cột khóa nghiệp vụ mới vào bảng Dataset đã tạo.")

    col_type = _col_sql_type(col, norm_dialect)
    return dataset_alter_add_column_sql(
        quote_identifier(safe_table, norm_dialect),
        quote_identifier(safe_col, norm_dialect),
        col_type,
        norm_dialect,
    )


def build_drop_dataset_table_ddl(table_name: str, *, dialect: str = "SQLITE") -> str:
    """Sinh câu lệnh DROP TABLE chỉ cho phép bảng tiền tố RECON_DS_<CODE>."""
    norm_dialect = normalize_dataset_dialect(dialect)
    safe_table = _ensure_valid_table_name(table_name)
    return dataset_drop_table_sql(quote_identifier(safe_table, norm_dialect), norm_dialect)


def _exec_ddls(conn_or_engine: Engine | Connection, ddls: Sequence[str], *, ignore_ora_missing: bool = False) -> None:
    if isinstance(conn_or_engine, Engine):
        with conn_or_engine.begin() as conn:
            _exec_ddls_on_conn(conn, ddls, ignore_ora_missing=ignore_ora_missing)
    else:
        _exec_ddls_on_conn(conn_or_engine, ddls, ignore_ora_missing=ignore_ora_missing)


def _exec_ddls_on_conn(conn: Connection, ddls: Sequence[str], *, ignore_ora_missing: bool = False) -> None:
    for stmt in ddls:
        try:
            conn.execute(text(stmt))
        except Exception as exc:
            if ignore_ora_missing and "ORA-00942" in str(exc).upper():
                continue
            raise


def create_physical_dataset_table(
    conn_or_engine: Engine | Connection,
    dataset_or_table: DatasetCreateDTO | str,
    columns: Sequence[DatasetColSpec] | None = None,
    *,
    business_keys: Sequence[str] | None = None,
    partition_col: str | None = None,
) -> list[str]:
    """Tạo bảng vật lý RECON_DS_<CODE> và các Index chuẩn trên SQLite hoặc Oracle."""
    dialect = resolve_conn_dialect_name(conn_or_engine)
    if isinstance(dataset_or_table, DatasetCreateDTO):
        tbl = dataset_or_table.table_name
        cols: Sequence[DatasetColSpec] = dataset_or_table.columns
        bks: Sequence[str] | None = dataset_or_table.business_keys
        pcol = dataset_or_table.partition_col
    else:
        if columns is None:
            raise ServiceError(
                _ERR_INVALID_SCHEMA, "Cần truyền danh sách cột khi gọi create_physical_dataset_table với tên bảng."
            )
        tbl = dataset_or_table
        cols = columns
        bks = business_keys
        pcol = partition_col

    ddls = build_create_dataset_table_ddls(
        tbl,
        cols,
        business_keys=bks,
        partition_col=pcol,
        dialect=dialect,
    )
    _exec_ddls(conn_or_engine, ddls)
    return ddls


def add_physical_dataset_column(
    conn_or_engine: Engine | Connection,
    table_name: str,
    col: DatasetAddColDTO | DatasetColSpec,
) -> str:
    """Thực thi ALTER TABLE thêm cột mới vào bảng vật lý RECON_DS_<CODE>."""
    dialect = resolve_conn_dialect_name(conn_or_engine)
    ddl = build_add_dataset_column_ddl(table_name, col, dialect=dialect)
    _exec_ddls(conn_or_engine, [ddl])
    return ddl


def drop_physical_dataset_table(
    conn_or_engine: Engine | Connection,
    table_name: str,
    *,
    if_exists: bool = True,
) -> str:
    """Thực thi DROP TABLE an toàn (chỉ cho phép RECON_DS_<CODE>)."""
    dialect = resolve_conn_dialect_name(conn_or_engine)
    ddl = build_drop_dataset_table_ddl(table_name, dialect=dialect)
    _exec_ddls(conn_or_engine, [ddl], ignore_ora_missing=if_exists)
    return ddl


def _inspect_physical_table_columns(
    conn_or_engine: Engine | Connection,
    safe_table: str,
    dialect: str,
) -> set[str]:
    """Đọc danh sách tên cột viết hoa hiện có trên bảng vật lý (SQLite PRAGMA / SQLAlchemy inspect)."""
    if dialect == "SQLITE":
        quoted_table = quote_identifier(safe_table, dialect)
        pragma_sql = text(f"PRAGMA table_info({quoted_table})")
        if isinstance(conn_or_engine, Engine):
            with conn_or_engine.connect() as conn:
                rows = conn.execute(pragma_sql).fetchall()
        else:
            rows = conn_or_engine.execute(pragma_sql).fetchall()
        return {str(r[1]).upper() for r in rows}

    insp = sa.inspect(conn_or_engine)
    cols = insp.get_columns(safe_table)
    return {str(c["name"]).upper() for c in cols}


def ensure_dataset_lifecycle_columns(
    conn_or_engine: Engine | Connection,
    table_name: str,
) -> list[str]:
    """Đảm bảo bảng vật lý RECON_DS_* có đủ 3 cột vòng đời mềm (__IS_DELETED, __DELETED_AT, __EVENT_VERSION).

    QUAN TRỌNG (DB-002 / Oracle): Phải gọi TRƯỚC khi mở _atomic_tx vì lệnh DDL ALTER TABLE
    trên Oracle tự động thực hiện implicit commit.
    """
    safe_table = validate_dataset_table_name(table_name)
    dialect = resolve_conn_dialect_name(conn_or_engine)
    quoted_table = quote_identifier(safe_table, dialect)
    existing_cols = _inspect_physical_table_columns(conn_or_engine, safe_table, dialect)

    ddls: list[str] = []
    added: list[str] = []
    for col_name, col_spec in dataset_lifecycle_columns_ddl_map(dialect):
        if col_name.upper() not in existing_cols:
            ddls.append(
                dataset_alter_add_column_sql(
                    quoted_table,
                    quote_identifier(col_name, dialect),
                    col_spec,
                    dialect,
                )
            )
            added.append(col_name)

    if ddls:
        _exec_ddls(conn_or_engine, ddls)
    return added
