from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Column, Connection, Integer, MetaData, String, Table, create_engine, select, text
from sqlalchemy.engine import Engine

from app.core.audit import (
    AuditLogEvent,
    get_audit_listeners,
    register_audit_listener,
    unregister_audit_listener,
    write_audit_log,
)
from app.db.metadata import recon_audit_log


@pytest.fixture
def audit_engine() -> Engine:
    """Engine SQLite in-memory tối giản chỉ có bảng RECON_AUDIT_LOG và bảng phụ cho listener."""
    engine = create_engine("sqlite:///:memory:")
    recon_audit_log.create(engine, checkfirst=True)
    return engine


@pytest.fixture
def outbox_table(audit_engine: Engine) -> Table:
    """Bảng phụ mô phỏng Transactional Outbox trên cùng DB."""
    local_meta = MetaData()
    tbl = Table(
        "TEST_AUDIT_OUTBOX",
        local_meta,
        Column("ID", Integer, primary_key=True, autoincrement=True),
        Column("EVENT_KEY", String(120), nullable=False),
        Column("ACTOR", String(60), nullable=False),
    )
    tbl.create(audit_engine, checkfirst=True)
    return tbl


@pytest.fixture(autouse=True)
def _restore_audit_listeners() -> Any:
    """Đảm bảo mọi listener đăng ký trong test đều được dọn sạch sau mỗi test."""
    before = set(get_audit_listeners())
    try:
        yield
    finally:
        for listener in get_audit_listeners():
            if listener not in before:
                unregister_audit_listener(listener)


def test_register_unregister_and_idempotency() -> None:
    calls: list[AuditLogEvent] = []

    def listener(conn: Connection, event: AuditLogEvent) -> None:
        calls.append(event)

    initial_count = len(get_audit_listeners())
    register_audit_listener(listener)
    register_audit_listener(listener)  # idempotent

    listeners = get_audit_listeners()
    assert isinstance(listeners, tuple)
    assert listeners.count(listener) == 1
    assert len(listeners) == initial_count + 1

    unregister_audit_listener(listener)
    assert listener not in get_audit_listeners()
    assert len(get_audit_listeners()) == initial_count

    # Không ném lỗi khi hủy đăng ký listener không tồn tại
    unregister_audit_listener(listener)


def test_listener_receives_masked_event_fields(audit_engine: Engine) -> None:
    captured: list[AuditLogEvent] = []

    def listener(conn: Connection, event: AuditLogEvent) -> None:
        captured.append(event)

    register_audit_listener(listener)
    ts = datetime(2026, 12, 8, 10, 30, 0)

    with audit_engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="data_source",
            entity_id=42,
            action="update",
            actor="admin",
            old_data={
                "name": "DS_OLD",
                "password": "old_plain_value",
                "api_key": "old_api_val",
                "headers": {"Authorization": "Bearer old_abc", "Cookie": "sid=old123"},
            },
            new_data={
                "name": "DS_NEW",
                "secret_token": "tok_new",
                "private_key": "pk_new",
                "password_enc": "gAAAAA_enc_val",
                "auth_headers": [
                    {"authorization": "Bearer new_xyz", "cookie": "sid=new456", "keep": "ok"},
                ],
                "updated_at": ts,
            },
            now=ts,
        )

    assert len(captured) == 1
    evt = captured[0]
    assert evt.entity == "DATA_SOURCE"
    assert evt.entity_id == "42"
    assert evt.action == "UPDATE"
    assert evt.actor == "admin"
    assert evt.created_at == ts

    assert evt.old_data == {
        "name": "DS_OLD",
        "password": "***",
        "api_key": "***",
        "headers": {"Authorization": "***", "Cookie": "***"},
    }
    assert evt.new_data == {
        "name": "DS_NEW",
        "secret_token": "***",
        "private_key": "***",
        "password_enc": "***",
        "auth_headers": [
            {"authorization": "***", "cookie": "***", "keep": "ok"},
        ],
        "updated_at": ts.isoformat(),
    }

    with pytest.raises(FrozenInstanceError):
        evt.entity = "MUTATED"  # type: ignore[misc]


def test_transactional_outbox_commits_and_rolls_back_atomically(
    audit_engine: Engine,
    outbox_table: Table,
) -> None:
    def listener(conn: Connection, event: AuditLogEvent) -> None:
        conn.execute(
            outbox_table.insert().values(
                EVENT_KEY=f"AUDIT.{event.entity}.{event.action}",
                ACTOR=event.actor,
            )
        )

    register_audit_listener(listener)

    # 1. Rollback transaction chính -> dữ liệu listener ghi trong SAVEPOINT phải rollback theo
    with pytest.raises(RuntimeError, match="forced_tx_rollback"):
        with audit_engine.begin() as conn:
            write_audit_log(
                conn=conn,
                entity="TEMPLATE",
                entity_id="T1",
                action="CREATE",
                actor="tester",
                new_data={"code": "T1"},
            )
            raise RuntimeError("forced_tx_rollback")

    with audit_engine.connect() as conn:
        assert conn.execute(select(recon_audit_log)).fetchall() == []
        assert conn.execute(select(outbox_table)).fetchall() == []

    # 2. Commit transaction chính -> cả RECON_AUDIT_LOG và outbox cùng commit nguyên tử
    with audit_engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="TEMPLATE",
            entity_id="T2",
            action="CREATE",
            actor="tester",
            new_data={"code": "T2"},
        )

    with audit_engine.connect() as conn:
        audit_rows = conn.execute(select(recon_audit_log)).fetchall()
        outbox_rows = conn.execute(select(outbox_table)).fetchall()
        assert len(audit_rows) == 1
        assert len(outbox_rows) == 1
        assert outbox_rows[0].EVENT_KEY == "AUDIT.TEMPLATE.CREATE"
        assert outbox_rows[0].ACTOR == "tester"


def test_listener_operational_error_rolls_back_savepoint_only(
    audit_engine: Engine,
    outbox_table: Table,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Listener lỗi OperationalError (thiếu bảng) không làm hỏng transaction chính hay listener khác."""
    mock_logger = MagicMock()
    monkeypatch.setattr("app.core.audit.get_logger", lambda _name=None: mock_logger)

    def broken_listener(conn: Connection, event: AuditLogEvent) -> None:
        # Ghi dở 1 dòng rồi chạm bảng không tồn tại -> toàn bộ savepoint của listener này phải bị hoàn tác
        conn.execute(
            outbox_table.insert().values(
                EVENT_KEY="BROKEN_PARTIAL",
                ACTOR=event.actor,
            )
        )
        conn.execute(text("SELECT 1 FROM RECON_NON_EXISTENT_WEBHOOK_TABLE"))

    def healthy_listener(conn: Connection, event: AuditLogEvent) -> None:
        conn.execute(
            outbox_table.insert().values(
                EVENT_KEY=f"HEALTHY.{event.entity}.{event.action}",
                ACTOR=event.actor,
            )
        )

    register_audit_listener(broken_listener)
    register_audit_listener(healthy_listener)

    with audit_engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id="99",
            action="UPDATE",
            actor="admin",
            new_data={"password": "do_not_log_this_secret"},
        )
        # Sau khi listener trước lỗi, cờ chống tái nhập phải được khôi phục để lần ghi kế tiếp vẫn kích hoạt listener
        write_audit_log(
            conn=conn,
            entity="USER",
            entity_id="100",
            action="DELETE",
            actor="admin",
        )

    with audit_engine.connect() as conn:
        audit_rows = conn.execute(select(recon_audit_log).order_by(recon_audit_log.c.ID)).fetchall()
        outbox_rows = conn.execute(select(outbox_table).order_by(outbox_table.c.ID)).fetchall()

    assert len(audit_rows) == 2
    assert audit_rows[0].ENTITY == "USER"
    assert audit_rows[0].ENTITY_ID == "99"
    assert audit_rows[1].ENTITY_ID == "100"

    # Bản ghi dở của broken_listener bị rollback bởi savepoint, bản ghi healthy_listener vẫn commit cho cả 2 lần
    assert [r.EVENT_KEY for r in outbox_rows] == [
        "HEALTHY.USER.UPDATE",
        "HEALTHY.USER.DELETE",
    ]

    assert mock_logger.warning.call_count == 2
    first_args, first_kwargs = mock_logger.warning.call_args_list[0]
    assert first_args == ("audit_listener_failed",)
    assert first_kwargs["entity"] == "USER"
    assert first_kwargs["action"] == "UPDATE"
    assert "RECON_NON_EXISTENT_WEBHOOK_TABLE" in first_kwargs["error"]
    assert "do_not_log_this_secret" not in str(first_kwargs)


def test_reentrancy_guard_prevents_infinite_recursion(audit_engine: Engine) -> None:
    received: list[tuple[str, str]] = []

    def recursive_listener(conn: Connection, event: AuditLogEvent) -> None:
        received.append((event.entity, event.action))
        # Gọi lồng write_audit_log bên trong listener -> phải ghi audit nhưng KHÔNG kích hoạt lại listener
        write_audit_log(
            conn=conn,
            entity="NESTED_AUDIT",
            entity_id="nested-1",
            action="AUTO",
            actor="system",
        )

    register_audit_listener(recursive_listener)

    with audit_engine.begin() as conn:
        write_audit_log(
            conn=conn,
            entity="RUN",
            entity_id="10",
            action="DONE",
            actor="worker",
        )
        # Sau khi write_audit_log đầu tiên kết thúc, ContextVar phải được reset để lần gọi sau hoạt động bình thường
        write_audit_log(
            conn=conn,
            entity="RUN",
            entity_id="11",
            action="DONE",
            actor="worker",
        )

    assert received == [("RUN", "DONE"), ("RUN", "DONE")]

    with audit_engine.connect() as conn:
        entities = [
            row.ENTITY
            for row in conn.execute(select(recon_audit_log.c.ENTITY).order_by(recon_audit_log.c.ID)).fetchall()
        ]
    assert entities == ["RUN", "NESTED_AUDIT", "RUN", "NESTED_AUDIT"]


def test_listener_invoked_when_connection_not_in_transaction(audit_engine: Engine) -> None:
    captured: list[AuditLogEvent] = []

    def listener(conn: Connection, event: AuditLogEvent) -> None:
        captured.append(event)

    register_audit_listener(listener)

    with audit_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        assert not conn.in_transaction()
        write_audit_log(
            conn=conn,
            entity="SETTING",
            entity_id="S1",
            action="UPDATE",
            actor="admin",
            new_data={"value": "on"},
        )

    assert len(captured) == 1
    assert captured[0].entity == "SETTING"
    assert captured[0].entity_id == "S1"


def test_listener_prefilter_skips_savepoint_and_handles_exception(
    audit_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prefilter trả False không mở SAVEPOINT và không gọi listener; lỗi prefilter được bắt an toàn."""
    from sqlalchemy import event as sa_event

    mock_logger = MagicMock()
    monkeypatch.setattr("app.core.audit.get_logger", lambda _name=None: mock_logger)

    called_events: list[AuditLogEvent] = []
    executed_sql: list[str] = []

    def _capture_sql(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        executed_sql.append(statement.strip().upper())

    def only_user_prefilter(_conn: Connection, event: AuditLogEvent) -> bool:
        return event.entity == "USER"

    def listener(_conn: Connection, event: AuditLogEvent) -> None:
        called_events.append(event)

    def broken_prefilter(_conn: Connection, _event: AuditLogEvent) -> bool:
        raise ValueError("prefilter_boom")

    def never_called_listener(_conn: Connection, event: AuditLogEvent) -> None:
        called_events.append(event)

    # Cô lập danh sách listener trong test này để đo chính xác số câu SQL (monkeypatch tự khôi phục cả prefilter gốc)
    monkeypatch.setattr("app.core.audit._AUDIT_LISTENERS", [])

    register_audit_listener(listener, prefilter=only_user_prefilter)
    register_audit_listener(never_called_listener, prefilter=broken_prefilter)

    sa_event.listen(audit_engine, "before_cursor_execute", _capture_sql)
    try:
        # 1. Entity không khớp prefilter -> đúng 1 câu INSERT INTO RECON_AUDIT_LOG, 0 SAVEPOINT
        executed_sql.clear()
        with audit_engine.begin() as conn:
            write_audit_log(conn, "SETTING", "1", "UPDATE", "admin")
        assert len(called_events) == 0
        assert len(executed_sql) == 1
        assert executed_sql[0].startswith("INSERT INTO")
        assert not any("SAVEPOINT" in stmt for stmt in executed_sql)
        assert mock_logger.warning.call_count == 1
        assert mock_logger.warning.call_args_list[0][0] == ("audit_listener_prefilter_failed",)

        # 2. Entity khớp prefilter -> mở SAVEPOINT và gọi listener
        executed_sql.clear()
        with audit_engine.begin() as conn:
            write_audit_log(conn, "USER", "2", "CREATE", "admin")
        assert len(called_events) == 1
        assert called_events[0].entity == "USER"
        assert any("SAVEPOINT" in stmt for stmt in executed_sql)
    finally:
        sa_event.remove(audit_engine, "before_cursor_execute", _capture_sql)
