"""Unit tests Bước 1 — Schema CSDL RECON_RELAY_*, Migration 0048, Dialect Claim & DTO/Config."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, event, insert, inspect, select
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from app.core.config import Settings, get_relay_public_base_url, get_settings
from app.db.dialect import get_dialect
from app.db.metadata import (
    recon_relay_health_log,
    recon_relay_hop_log,
    recon_relay_message,
    recon_relay_route,
)
from app.schemas.errors import ErrorCode
from app.schemas.relay import (
    RelayCallbackIn,
    RelayMockRunIn,
    RelayPurgePayloadsIn,
    RelayRouteCreate,
    RelayRouteDetail,
    RelayRouteUpdate,
)

RELAY_TABLES = (
    "RECON_RELAY_ROUTE",
    "RECON_RELAY_MESSAGE",
    "RECON_RELAY_HOP_LOG",
    "RECON_RELAY_HEALTH_LOG",
)

EXPECTED_INDEXES: dict[str, set[str]] = {
    "RECON_RELAY_ROUTE": {"ix_relay_rt_active"},
    "RECON_RELAY_MESSAGE": {
        "ix_relay_msg_rt_created",
        "ix_relay_msg_b_queue",
        "ix_relay_msg_a_queue",
        "ix_relay_msg_deadline",
        "ix_relay_msg_overall",
    },
    "RECON_RELAY_HOP_LOG": {"ix_relay_hop_msg_time"},
    "RECON_RELAY_HEALTH_LOG": {"ix_relay_hlth_rt_side_ts"},
}


def _make_migrated_sqlite_engine(db_path: Path) -> Engine:
    db_url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    eng = create_engine(db_url, connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _conn_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return eng


def _insert_route(eng: Engine, code: str, *, now: datetime) -> int:
    with eng.begin() as conn:
        res = conn.execute(
            insert(recon_relay_route).values(
                CODE=code,
                NAME=f"Tuyến {code}",
                IS_ACTIVE="Y",
                IS_MOCK_ROUTE="N",
                A_AUTH_MODE="HMAC_SHA256",
                B_TARGET_URL="https://system-b.example.local/api/receive",
                CREATED_BY="admin",
                CREATED_AT=now,
            )
        )
        row_id = conn.execute(select(recon_relay_route.c.ID).where(recon_relay_route.c.CODE == code)).scalar_one()
        assert res is not None
        return int(row_id)


def _insert_message(
    eng: Engine,
    route_id: int,
    *,
    correlation_id: str,
    idempotency_key: str,
    now: datetime,
    overall_status: str = "ACCEPTED",
    b_status: str = "PENDING_SEND",
    a_push_status: str = "NOT_READY",
    next_retry_at: datetime | None = None,
    locked_by: str | None = None,
    locked_at: datetime | None = None,
) -> int:
    with eng.begin() as conn:
        conn.execute(
            insert(recon_relay_message).values(
                ROUTE_ID=route_id,
                CORRELATION_ID=correlation_id,
                IDEMPOTENCY_KEY=idempotency_key,
                OVERALL_STATUS=overall_status,
                B_STATUS=b_status,
                A_PUSH_STATUS=a_push_status,
                NEXT_RETRY_AT=next_retry_at,
                LOCKED_BY=locked_by,
                LOCKED_AT=locked_at,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        msg_id = conn.execute(
            select(recon_relay_message.c.ID).where(recon_relay_message.c.CORRELATION_ID == correlation_id)
        ).scalar_one()
        return int(msg_id)


def test_relay_tables_compile_sqlite_and_oracle() -> None:
    tables = (
        recon_relay_route,
        recon_relay_message,
        recon_relay_hop_log,
        recon_relay_health_log,
    )
    for tbl in tables:
        assert len(tbl.name) <= 30, f"Tên bảng vượt 30 ký tự Oracle: {tbl.name}"
        for col in tbl.columns:
            assert len(col.name) <= 30, f"Tên cột vượt 30 ký tự Oracle: {tbl.name}.{col.name}"
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))  # type: ignore[no-untyped-call]
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle


def test_relay_migration_roundtrip_tables_and_indexes(tmp_path: Path) -> None:
    db_path = tmp_path / "relay_mig.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    # 1. upgrade head
    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    insp = inspect(eng)
    existing_tables = set(insp.get_table_names())
    for tbl_name in RELAY_TABLES:
        assert tbl_name in existing_tables, f"Thiếu bảng {tbl_name} sau upgrade head"
        idx_names = {str(ix.get("name") or "") for ix in insp.get_indexes(tbl_name)}
        assert EXPECTED_INDEXES[tbl_name].issubset(idx_names), f"Thiếu index trên {tbl_name}: {idx_names}"
    eng.dispose()

    # 2. downgrade 0047_ai_analyst_verified_queries
    command.downgrade(cfg, "0047_ai_analyst_verified_queries")
    eng2 = create_engine(db_url)
    insp2 = inspect(eng2)
    tables_after_down = set(insp2.get_table_names())
    for tbl_name in RELAY_TABLES:
        assert tbl_name not in tables_after_down, f"Bảng {tbl_name} chưa được gỡ khi downgrade"
    eng2.dispose()

    # 3. upgrade head lần 2
    command.upgrade(cfg, "head")
    eng3 = create_engine(db_url)
    insp3 = inspect(eng3)
    tables_after_reup = set(insp3.get_table_names())
    for tbl_name in RELAY_TABLES:
        assert tbl_name in tables_after_reup, f"Thiếu bảng {tbl_name} sau upgrade head lần 2"
        idx_names = {str(ix.get("name") or "") for ix in insp3.get_indexes(tbl_name)}
        assert EXPECTED_INDEXES[tbl_name].issubset(idx_names)
    eng3.dispose()


def test_relay_message_idempotency_unique_per_route(tmp_path: Path) -> None:
    eng = _make_migrated_sqlite_engine(tmp_path / "relay_idem.db")
    try:
        now = datetime(2026, 12, 16, 8, 0, 0)
        route_1 = _insert_route(eng, "ROUTE_A", now=now)
        route_2 = _insert_route(eng, "ROUTE_B", now=now)

        _insert_message(eng, route_1, correlation_id="corr-1", idempotency_key="idem-shared", now=now)

        # Trùng IDEMPOTENCY_KEY trên cùng ROUTE_ID phải lỗi IntegrityError
        with pytest.raises(IntegrityError):
            _insert_message(eng, route_1, correlation_id="corr-2", idempotency_key="idem-shared", now=now)

        # Cùng IDEMPOTENCY_KEY trên ROUTE_ID khác phải cho phép
        msg_r2 = _insert_message(eng, route_2, correlation_id="corr-3", idempotency_key="idem-shared", now=now)
        assert msg_r2 > 0
    finally:
        eng.dispose()


def test_dialect_claim_send_b_and_push_a_sequential_filters_and_exclusions(tmp_path: Path) -> None:
    eng = _make_migrated_sqlite_engine(tmp_path / "relay_claim.db")
    try:
        dialect = get_dialect(eng)
        now = datetime(2026, 12, 16, 9, 0, 0)
        route_ok = _insert_route(eng, "RT_OK", now=now)
        route_open_cb = _insert_route(eng, "RT_CB_OPEN", now=now)

        # Tạo 4 message cho pha SEND_B: 2 sẵn sàng (route_ok), 1 retry tương lai, 1 route đang mở circuit breaker
        m_ready_1 = _insert_message(
            eng,
            route_ok,
            correlation_id="corr-b1",
            idempotency_key="k-b1",
            now=now - timedelta(seconds=30),
        )
        m_ready_2 = _insert_message(
            eng,
            route_ok,
            correlation_id="corr-b2",
            idempotency_key="k-b2",
            now=now - timedelta(seconds=10),
            next_retry_at=now - timedelta(seconds=1),
        )
        m_future = _insert_message(
            eng,
            route_ok,
            correlation_id="corr-b-future",
            idempotency_key="k-b-future",
            now=now - timedelta(seconds=20),
            next_retry_at=now + timedelta(minutes=5),
        )
        m_cb_open = _insert_message(
            eng,
            route_open_cb,
            correlation_id="corr-b-cb",
            idempotency_key="k-b-cb",
            now=now - timedelta(seconds=40),
        )

        claimed_1 = dialect.claim_next_relay_send_b("worker-1", now=now, exclude_route_ids=[route_open_cb])
        claimed_2 = dialect.claim_next_relay_send_b("worker-2", now=now, exclude_route_ids=[route_open_cb])
        claimed_none = dialect.claim_next_relay_send_b("worker-3", now=now, exclude_route_ids=[route_open_cb])

        assert claimed_1 == m_ready_1
        assert claimed_2 == m_ready_2
        assert claimed_none is None
        assert claimed_1 != claimed_2
        assert m_future not in (claimed_1, claimed_2)
        assert m_cb_open not in (claimed_1, claimed_2)

        # Khi circuit breaker đóng lại, m_cb_open có thể được claim
        claimed_cb = dialect.claim_next_relay_send_b("worker-1", now=now)
        assert claimed_cb == m_cb_open

        # Kiểm tra pha PUSH_A
        p_ready_1 = _insert_message(
            eng,
            route_ok,
            correlation_id="corr-a1",
            idempotency_key="k-a1",
            now=now - timedelta(seconds=15),
            overall_status="B_COMPLETED",
            b_status="CALLBACK_RECEIVED",
            a_push_status="PENDING_PUSH",
        )
        p_future = _insert_message(
            eng,
            route_ok,
            correlation_id="corr-a-future",
            idempotency_key="k-a-future",
            now=now - timedelta(seconds=25),
            overall_status="B_COMPLETED",
            b_status="CALLBACK_RECEIVED",
            a_push_status="PENDING_PUSH",
            next_retry_at=now + timedelta(minutes=2),
        )
        p_cb_open = _insert_message(
            eng,
            route_open_cb,
            correlation_id="corr-a-cb",
            idempotency_key="k-a-cb",
            now=now - timedelta(seconds=35),
            overall_status="B_COMPLETED",
            b_status="CALLBACK_RECEIVED",
            a_push_status="PENDING_PUSH",
        )

        pa_1 = dialect.claim_next_relay_push_a("push-w1", now=now, exclude_route_ids=[route_open_cb])
        pa_2 = dialect.claim_next_relay_push_a("push-w2", now=now, exclude_route_ids=[route_open_cb])
        assert pa_1 == p_ready_1
        assert pa_2 is None
        assert p_future != pa_1
        assert p_cb_open != pa_1

        # Kiểm tra trạng thái DB sau khi claim PUSH_A
        with eng.connect() as conn:
            row = conn.execute(
                select(
                    recon_relay_message.c.A_PUSH_STATUS,
                    recon_relay_message.c.OVERALL_STATUS,
                    recon_relay_message.c.LOCKED_BY,
                ).where(recon_relay_message.c.ID == p_ready_1)
            ).one()
            assert row.A_PUSH_STATUS == "SENDING"
            assert row.OVERALL_STATUS == "DELIVERING_TO_A"
            assert row.LOCKED_BY == "push-w1"
    finally:
        eng.dispose()


def test_dialect_claim_concurrent_workers_no_duplicate_ids(tmp_path: Path) -> None:
    eng = _make_migrated_sqlite_engine(tmp_path / "relay_concurrent.db")
    try:
        dialect = get_dialect(eng)
        now = datetime(2026, 12, 16, 10, 0, 0)
        route_id = _insert_route(eng, "RT_CONC", now=now)

        total_msgs = 10
        expected_ids: set[int] = set()
        for idx in range(total_msgs):
            mid = _insert_message(
                eng,
                route_id,
                correlation_id=f"corr-c-{idx}",
                idempotency_key=f"idem-c-{idx}",
                now=now + timedelta(seconds=idx),
            )
            expected_ids.add(mid)

        def _worker_loop(worker_name: str) -> list[int]:
            got: list[int] = []
            while True:
                mid = dialect.claim_next_relay_send_b(worker_name, now=now + timedelta(seconds=30))
                if mid is None:
                    break
                got.append(mid)
            return got

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker_loop, "conc-worker-1")
            f2 = pool.submit(_worker_loop, "conc-worker-2")
            res_1 = f1.result()
            res_2 = f2.result()

        # Không có message ID nào bị claim trùng giữa 2 worker
        assert set(res_1).isdisjoint(set(res_2))
        assert set(res_1) | set(res_2) == expected_ids
        assert len(res_1) + len(res_2) == total_msgs
    finally:
        eng.dispose()


def test_dialect_recover_stale_relay_locks(tmp_path: Path) -> None:
    eng = _make_migrated_sqlite_engine(tmp_path / "relay_stale.db")
    try:
        dialect = get_dialect(eng)
        now = datetime(2026, 12, 16, 11, 0, 0)
        stale_before = now - timedelta(minutes=10)
        route_id = _insert_route(eng, "RT_STALE", now=now)

        stale_b = _insert_message(
            eng,
            route_id,
            correlation_id="corr-stale-b",
            idempotency_key="k-stale-b",
            now=now - timedelta(minutes=20),
            overall_status="SENDING_TO_B",
            b_status="SENDING",
            a_push_status="NOT_READY",
            locked_by="dead-worker-1",
            locked_at=now - timedelta(minutes=15),
        )
        fresh_b = _insert_message(
            eng,
            route_id,
            correlation_id="corr-fresh-b",
            idempotency_key="k-fresh-b",
            now=now - timedelta(minutes=3),
            overall_status="SENDING_TO_B",
            b_status="SENDING",
            a_push_status="NOT_READY",
            locked_by="live-worker-1",
            locked_at=now - timedelta(minutes=2),
        )
        stale_a = _insert_message(
            eng,
            route_id,
            correlation_id="corr-stale-a",
            idempotency_key="k-stale-a",
            now=now - timedelta(minutes=25),
            overall_status="DELIVERING_TO_A",
            b_status="CALLBACK_RECEIVED",
            a_push_status="SENDING",
            locked_by="dead-worker-2",
            locked_at=now - timedelta(minutes=12),
        )
        fresh_a = _insert_message(
            eng,
            route_id,
            correlation_id="corr-fresh-a",
            idempotency_key="k-fresh-a",
            now=now - timedelta(minutes=4),
            overall_status="DELIVERING_TO_A",
            b_status="CALLBACK_RECEIVED",
            a_push_status="SENDING",
            locked_by="live-worker-2",
            locked_at=now - timedelta(minutes=1),
        )
        stale_a_err = _insert_message(
            eng,
            route_id,
            correlation_id="corr-stale-a-err",
            idempotency_key="k-stale-a-err",
            now=now - timedelta(minutes=26),
            overall_status="DELIVERING_TO_A",
            b_status="CALLBACK_ERROR",
            a_push_status="SENDING",
            locked_by="dead-worker-3",
            locked_at=now - timedelta(minutes=14),
        )

        stats = dialect.recover_stale_relay_locks(stale_before=stale_before, now=now)
        assert stats == {"send_b_recovered": 1, "push_a_recovered": 2}

        with eng.connect() as conn:
            rows = {
                int(r.ID): r
                for r in conn.execute(
                    select(
                        recon_relay_message.c.ID,
                        recon_relay_message.c.B_STATUS,
                        recon_relay_message.c.A_PUSH_STATUS,
                        recon_relay_message.c.OVERALL_STATUS,
                        recon_relay_message.c.LOCKED_BY,
                        recon_relay_message.c.LOCKED_AT,
                    )
                ).fetchall()
            }

        assert rows[stale_b].B_STATUS == "PENDING_SEND"
        assert rows[stale_b].OVERALL_STATUS == "ACCEPTED"
        assert rows[stale_b].LOCKED_BY is None
        assert rows[stale_b].LOCKED_AT is None

        assert rows[fresh_b].B_STATUS == "SENDING"
        assert rows[fresh_b].LOCKED_BY == "live-worker-1"

        assert rows[stale_a].A_PUSH_STATUS == "PENDING_PUSH"
        assert rows[stale_a].OVERALL_STATUS == "B_COMPLETED"
        assert rows[stale_a].LOCKED_BY is None
        assert rows[stale_a].LOCKED_AT is None

        # Finding #14: bảo toàn trạng thái B_ERROR khi B_STATUS='CALLBACK_ERROR'
        assert rows[stale_a_err].A_PUSH_STATUS == "PENDING_PUSH"
        assert rows[stale_a_err].OVERALL_STATUS == "B_ERROR"
        assert rows[stale_a_err].LOCKED_BY is None
        assert rows[stale_a_err].LOCKED_AT is None

        assert rows[fresh_a].A_PUSH_STATUS == "SENDING"
        assert rows[fresh_a].LOCKED_BY == "live-worker-2"
    finally:
        eng.dispose()


def test_dialect_oracle_claim_avoids_fetch_first_with_for_update() -> None:
    """Hồi quy ORA-02014 (#2): Oracle claim tách 2 bước (FETCH FIRST rồi SELECT ... FOR UPDATE SKIP LOCKED)."""
    from contextlib import contextmanager
    from types import SimpleNamespace
    from typing import Any

    ora_dialect = oracle.dialect()  # type: ignore[no-untyped-call]
    executed_sql: list[str] = []

    class _FakeResult:
        def __init__(self, rows: list[tuple[Any, ...]]) -> None:
            self._rows = rows

        def fetchall(self) -> list[tuple[Any, ...]]:
            return list(self._rows)

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

    class _FakeConn:
        def execute(self, stmt: Any) -> _FakeResult:
            sql_text = str(stmt.compile(dialect=ora_dialect))
            executed_sql.append(sql_text)
            idx = len(executed_sql)
            if idx == 1:
                # Bước 1: trả 2 ứng viên (ID 101 bị khóa bởi worker khác, ID 102 khóa thành công)
                return _FakeResult([(101,), (102,)])
            if idx == 2:
                # Bước 2a: ID 101 đang bị worker khác giữ khóa -> SKIP LOCKED trả rỗng
                return _FakeResult([])
            if idx == 3:
                # Bước 2b: ID 102 khóa thành công
                return _FakeResult([(102,)])
            return _FakeResult([])

    class _FakeOracleEngine:
        dialect = SimpleNamespace(name="oracle")

        @contextmanager
        def begin(self):  # type: ignore[no-untyped-def]
            yield _FakeConn()

    d = get_dialect(_FakeOracleEngine())  # type: ignore[arg-type]
    claimed = d.claim_next_relay_send_b("ora-worker-1", now=datetime(2026, 12, 16, 12, 0, 0))
    assert claimed == 102
    assert len(executed_sql) == 4

    cand_sql = executed_sql[0].upper()
    lock_sql = executed_sql[1].upper()
    upd_sql = executed_sql[3].upper()

    # Không bao giờ gộp FETCH FIRST với FOR UPDATE trên cùng 1 câu SELECT
    assert "FETCH FIRST" in cand_sql
    assert "FOR UPDATE" not in cand_sql
    assert "FOR UPDATE SKIP LOCKED" in lock_sql
    assert "FETCH FIRST" not in lock_sql
    assert "NEXT_RETRY_AT" in lock_sql
    assert upd_sql.startswith("UPDATE")


def test_relay_dtos_defaults_and_validation() -> None:
    route = RelayRouteCreate(
        code="DTP_ERP_Sync-01",
        name="Tuyến đồng bộ hóa đơn DTP sang ERP",
        b_target_url="https://erp.example.local/api/v1/submit",
    )
    assert route.code == "DTP_ERP_Sync-01"
    assert route.b_callback_embed_mode == "JSON_BODY"
    assert route.b_callback_url_key == "callback.url"
    assert route.b_callback_token_key == "callback.token"
    assert route.b_correlation_key == "callback.correlation_id"
    assert route.retention_warn_days == 30
    assert route.max_retries == 5
    assert route.b_wait_timeout_sec == 300
    assert route.a_push_enabled is True

    # Từ chối mã tuyến sai quy ước ^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$
    for bad_code in ("a", "-bad", "_bad", "bad code", "bad@code", "A" * 65):
        with pytest.raises(ValidationError):
            RelayRouteCreate(
                code=bad_code,
                name="Tên tuyến",
                b_target_url="https://erp.example.local/api",
            )

    # Từ chối URL đích không phải http/https hoặc nhúng user:pass
    with pytest.raises(ValidationError):
        RelayRouteCreate(code="VALID_01", name="Test", b_target_url="ftp://example.local/x")
    with pytest.raises(ValidationError):
        RelayRouteCreate(code="VALID_02", name="Test", b_target_url="https://user:pass@example.local/x")

    # Chế độ CONNECTOR yêu cầu b_connector_id
    with pytest.raises(ValidationError):
        RelayRouteCreate(
            code="VALID_03",
            name="Test",
            b_target_url="https://example.local/x",
            b_auth_type="CONNECTOR",
        )

    # RelayRouteUpdate cho phép partial update kèm expected_row_version
    upd = RelayRouteUpdate(expected_row_version=2, b_wait_timeout_sec=600)
    assert upd.expected_row_version == 2
    assert upd.b_wait_timeout_sec == 600

    # RelayCallbackIn chấp nhận trường mở rộng tùy ý từ Hệ thống B
    cb = RelayCallbackIn.model_validate(
        {
            "status": "success",
            "result": {"invoice_no": "HD-001", "approved": True},
            "erp_trace_id": "ERP-999",
            "custom_flag": 1,
        }
    )
    assert cb.status == "SUCCESS"
    assert cb.result == {"invoice_no": "HD-001", "approved": True}
    assert cb.model_extra == {"erp_trace_id": "ERP-999", "custom_flag": 1}

    # RelayRouteDetail mặc định không trả plain secret
    detail = RelayRouteDetail(
        id=1,
        code="DEMO_01",
        name="Tuyến mẫu",
        b_target_url="https://b.example.local/receive",
        has_a_secret=True,
        created_by="admin",
        created_at=datetime.now(timezone.utc),
    )
    assert detail.has_a_secret is True
    assert detail.plain_a_secret is None
    assert detail.plain_b_callback_secret is None

    # Mock & Purge DTO defaults
    mock_in = RelayMockRunIn(route_id=1, payload={"order_id": "SO-1"})
    assert mock_in.scenario == "SUCCESS"
    assert mock_in.delay_ms == 800
    purge_in = RelayPurgePayloadsIn()
    assert purge_in.older_than_days == 30


def test_relay_error_codes_present() -> None:
    expected = (
        "RELAY_ROUTE_NOT_FOUND",
        "RELAY_ROUTE_CODE_EXISTS",
        "RELAY_ROUTE_INACTIVE",
        "RELAY_ROUTE_ACTIVE_LOCKED",
        "RELAY_MESSAGE_NOT_FOUND",
        "RELAY_AUTH_INVALID",
        "RELAY_CALLBACK_TOKEN_INVALID",
        "RELAY_CALLBACK_TOKEN_USED",
        "RELAY_CALLBACK_TOKEN_EXPIRED",
        "RELAY_CALLBACK_REJECTED",
        "RELAY_PAYLOAD_TOO_LARGE",
        "RELAY_REPLY_URL_NOT_ALLOWED",
        "RELAY_INVALID_STATE",
        "RELAY_CIRCUIT_OPEN",
        "RELAY_MOCK_DISABLED",
    )
    for code in expected:
        assert hasattr(ErrorCode, code), f"Thiếu ErrorCode.{code}"
        assert getattr(ErrorCode, code) == code


def test_relay_public_base_url_fallback_order(monkeypatch: pytest.MonkeyPatch) -> None:
    def _clear_all() -> None:
        for env_key in (
            "RECON_RELAY_PUBLIC_BASE_URL",
            "RECON_PUBLIC_BASE_URL",
            "PUBLIC_BASE_URL",
            "RECON_RELAY_API_HOST",
            "RECON_RELAY_API_PORT",
        ):
            monkeypatch.delenv(env_key, raising=False)
        get_settings.cache_clear()

    try:
        # 1. Mặc định không có biến môi trường nào -> http://127.0.0.1:8060
        _clear_all()
        s = Settings(_env_file=None)  # type: ignore[call-arg]
        assert s.RECON_RELAY_API_HOST == "127.0.0.1"
        assert s.RECON_RELAY_API_PORT == 8060
        assert s.RECON_RELAY_ENABLE_MOCK_B is False
        assert s.RECON_RELAY_RETENTION_WARN_DAYS == 30

        monkeypatch.setattr("app.core.config.get_settings", lambda: Settings(_env_file=None))  # type: ignore[call-arg]
        assert get_relay_public_base_url() == "http://127.0.0.1:8060"

        # 2. Có PUBLIC_BASE_URL
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://recon.corp.local/")
        assert get_relay_public_base_url() == "https://recon.corp.local"

        # 3. RECON_PUBLIC_BASE_URL ghi đè PUBLIC_BASE_URL
        monkeypatch.setenv("RECON_PUBLIC_BASE_URL", "https://hub.corp.local///")
        assert get_relay_public_base_url() == "https://hub.corp.local"

        # 4. RECON_RELAY_PUBLIC_BASE_URL có ưu tiên cao nhất
        monkeypatch.setenv("RECON_RELAY_PUBLIC_BASE_URL", "https://relay.corp.local:8443/")
        assert get_relay_public_base_url() == "https://relay.corp.local:8443"
    finally:
        get_settings.cache_clear()
