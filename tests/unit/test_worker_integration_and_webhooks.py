"""Unit & E2E pipeline tests cho Worker Integration Cycle & Outbound Webhook Event Hooks (Wave 3)."""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from sqlalchemy import Engine, create_engine, select, text

from app.core.config import build_public_url
from app.core.context import Ctx, Role
from app.db.helpers import pk_from_insert
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_report,
    recon_report_run,
    recon_report_template,
    recon_rpt_column,
    recon_rpt_export,
    recon_rpt_tpl_ver,
    recon_run,
    recon_template,
    recon_template_version,
    recon_user,
    recon_webhook_outbox,
)
from app.engine.webhook_sig import sign_webhook_payload, verify_webhook_hmac
from app.routes.webhook_routes import webhook_bp
from app.schemas.errors import ServiceError
from app.services.dataset import create_dataset, ingest_records_or_df_to_dataset
from app.services.integration_flow import create_integration_flow
from app.services.webhook_inbound import create_webhook_endpoint
from app.services.webhook_outbound import create_webhook_subscription
from worker.export_runner import ReportExportWorker
from worker.runner import ReconWorker


@pytest.fixture
def wave3_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    db_file = tmp_path / "wave3_worker_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-wave3-key-123456789")

    from app.core.config import get_settings
    from app.db.engine import dispose_db_engines, get_db_engine
    from app.engine.catalog import invalidate_catalog_cache
    from app.services.menu_sync import sync_from_code
    from app.services.perm import clear_perm_cache
    from tests.conftest import seed_perm_basics

    get_settings.cache_clear()
    dispose_db_engines()
    invalidate_catalog_cache()

    engine = get_db_engine()
    metadata.create_all(engine)

    sync_from_code(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin",
                FULL_NAME="Admin",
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
    seed_perm_basics(engine, {1: ["ADMIN"]})
    clear_perm_cache()

    ctxs = {
        "admin": Ctx(user_id=1, username="admin", full_name="Admin", roles=[Role.ADMIN]),
    }
    try:
        yield engine, tmp_path, ctxs
    finally:
        engine.dispose()
        dispose_db_engines()
        invalidate_catalog_cache()
        clear_perm_cache()
        get_settings.cache_clear()


@pytest.fixture
def local_receiver() -> Any:
    received: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            received.append(
                {
                    "headers_ci": {k.lower(): v for k, v in self.headers.items()},
                    "raw_body": raw_body,
                    "json": json.loads(raw_body.decode("utf-8")),
                }
            )
            resp = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/events", received
    finally:
        server.shutdown()
        server.server_close()


def test_worker_integration_cycle_isolates_subsystem_errors(
    wave3_env: tuple[Engine, Path, dict[str, Ctx]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _, _ = wave3_env
    worker = ReconWorker(engine=engine)

    calls: list[str] = []

    def _boom_flows(*_args: Any, **_kwargs: Any) -> int:
        calls.append("flows")
        raise RuntimeError("simulated cron failure")

    def _ok_inbox(*_args: Any, **_kwargs: Any) -> int:
        calls.append("inbox")
        return 3

    def _ok_outbox(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        calls.append("outbox")
        return {"claimed": 2, "delivered": 2, "retried": 0, "dead_letter": 0}

    monkeypatch.setattr("worker.runner.claim_and_run_due_flows", _boom_flows)
    monkeypatch.setattr("worker.runner.process_pending_webhook_inbox", _ok_inbox)
    monkeypatch.setattr("worker.runner.deliver_pending_outbox", _ok_outbox)

    stats = worker.run_integration_cycle()
    assert calls == ["flows", "inbox", "outbox"]
    assert stats["flows_run"] == 0
    assert stats["inbox_processed"] == 3
    assert stats["outbox_delivered"] == 2


def test_ingest_failed_and_report_export_ready_hooks(
    wave3_env: tuple[Engine, Path, dict[str, Ctx]],
    local_receiver: tuple[str, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, _, ctxs = wave3_env
    admin = ctxs["admin"]
    receiver_url, received = local_receiver

    r_sub = create_webhook_subscription(
        admin,
        {
            "code": "SUB_INGEST_AND_EXPORT",
            "name": "Sub Ingest Fail & Export",
            "target_url": receiver_url,
            "events": ["INGEST_FAILED", "REPORT_EXPORT_READY"],
            "secret": "sub-export-secret-12345",
            "allow_private_net": True,
        },
    )
    assert r_sub.ok

    # 1. Trigger INGEST_FAILED via invalid number row
    r_ds = create_dataset(
        admin,
        {
            "code": "FAIL_HOOK_DS",
            "name": "Fail Hook DS",
            "default_write_mode": "APPEND",
            "columns": [
                {"col_name": "ITEM_ID", "label": "Mã", "data_type": "STRING", "is_required": True},
                {"col_name": "AMOUNT", "label": "Tiền", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert r_ds.ok and r_ds.data is not None
    ds_id = int(r_ds.data["id"])

    with pytest.raises(ServiceError):
        ingest_records_or_df_to_dataset(
            ds_id,
            [{"ITEM_ID": "X1", "AMOUNT": "NOT_A_NUMBER"}],
            actor="admin",
            source_type="REST_API",
            engine=engine,
        )

    # 2. Trigger REPORT_EXPORT_READY via ReportExportWorker._run_export
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        rep_id = pk_from_insert(
            conn.execute(
                recon_report.insert().values(
                    CODE="RPT_EXP_HOOK",
                    NAME="Báo cáo Export Hook",
                    OWNER="admin",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                )
            )
        )
        tpl_id = pk_from_insert(
            conn.execute(
                recon_report_template.insert().values(
                    REPORT_ID=rep_id,
                    CODE="TPL_EXP",
                    NAME="Mẫu Export",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                )
            )
        )
        ver_id = pk_from_insert(
            conn.execute(
                recon_rpt_tpl_ver.insert().values(
                    TEMPLATE_ID=tpl_id,
                    VERSION_NO=1,
                    STATUS="ACTIVE",
                    SOURCE_TYPE="CUSTOM_SQL",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_BY="admin",
                    UPDATED_AT=now,
                )
            )
        )
        conn.execute(
            recon_rpt_column.insert().values(
                VERSION_ID=ver_id,
                FIELD_NAME="COL_A",
                LABEL="Cột A",
                DATA_TYPE="STRING",
                DISPLAY_ORDER=1,
                WEB_VISIBLE="Y",
                EXCEL_VISIBLE="Y",
                ALIGNMENT="LEFT",
                IS_TOTAL="N",
            )
        )
        rrun_id = pk_from_insert(
            conn.execute(
                recon_report_run.insert().values(
                    REPORT_ID=rep_id,
                    TEMPLATE_ID=tpl_id,
                    VERSION_ID=ver_id,
                    PARAMS_JSON={},
                    STATUS="DONE",
                    ROW_COUNT=42,
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    FINISHED_AT=now,
                )
            )
        )
        exp_id = pk_from_insert(
            conn.execute(
                recon_rpt_export.insert().values(
                    RUN_ID=rrun_id,
                    FORMAT="XLSX",
                    STATUS="RUNNING",
                    PART_COUNT=1,
                    PROGRESS_PCT=0,
                    CREATED_BY="admin",
                    CREATED_AT=now,
                )
            )
        )

    def _fake_iter_batches(detail: dict[str, Any], resolved: dict[str, Any], batch_size: int = 5000) -> Any:
        yield ["COL_A"], [{"COL_A": f"ROW_{idx}"} for idx in range(42)]

    monkeypatch.setattr("app.services.report_export._iter_batches", _fake_iter_batches)
    exp_worker = ReportExportWorker(engine=engine)
    exp_worker._run_export(exp_id)

    # Kiểm chứng chỉ có ĐÚNG 1 bản tin REPORT_EXPORT_READY trong outbox (không bắn trùng)
    with engine.connect() as conn:
        export_ready_rows = (
            conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.EVENT_TYPE == "REPORT_EXPORT_READY"))
            .mappings()
            .all()
        )
        assert len(export_ready_rows) == 1

    # Deliver both queued events via ReconWorker.run_integration_cycle
    r_worker = ReconWorker(engine=engine)
    cycle = r_worker.run_integration_cycle()
    assert cycle["outbox_delivered"] == 2
    assert [ev["json"]["event_type"] for ev in received] == ["INGEST_FAILED", "REPORT_EXPORT_READY"]
    assert received[0]["json"]["data"]["dataset_id"] == ds_id
    exp_data = received[1]["json"]["data"]
    assert exp_data["export_id"] == exp_id
    assert exp_data["run_id"] == rrun_id
    assert exp_data["report_id"] == rep_id
    assert exp_data["report_code"] == "RPT_EXP_HOOK"
    assert exp_data["report_name"] == "Báo cáo Export Hook"
    assert exp_data["format"] == "XLSX"
    assert exp_data["row_count"] == 42
    assert exp_data["part_count"] == 1
    assert isinstance(exp_data["file_size"], int) and exp_data["file_size"] > 0
    assert exp_data["created_by"] == "admin"
    expected_dl_url = build_public_url(f"/download/report-export/{exp_id}")
    assert exp_data["download_path"] == expected_dl_url
    assert exp_data["download_path"].startswith(("http://", "https://"))


def test_full_e2e_inbound_webhook_to_dataset_to_recon_run_to_outbound_hmac_delivery(
    wave3_env: tuple[Engine, Path, dict[str, Ctx]],
    local_receiver: tuple[str, list[dict[str, Any]]],
) -> None:
    engine, tmp_path, ctxs = wave3_env
    admin = ctxs["admin"]
    receiver_url, received = local_receiver

    # 1. Prepare external read-only SQLite source DB with 2 invoices (INV_01=100, INV_02=250)
    ext_db = tmp_path / "oracle_sim_source.db"
    ext_eng = create_engine(f"sqlite:///{ext_db.as_posix()}")
    with ext_eng.begin() as sconn:
        sconn.execute(
            text(
                """
                CREATE TABLE SRC_INVOICES (
                    INV_NO VARCHAR(50) NOT NULL,
                    TX_DATE DATE NOT NULL,
                    AMOUNT NUMERIC(28, 6) NOT NULL
                )
                """
            )
        )
        sconn.execute(
            text("INSERT INTO SRC_INVOICES VALUES ('INV_01', '2026-03-10', 100.00), ('INV_02', '2026-03-10', 250.00)")
        )
    ext_eng.dispose()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with engine.begin() as conn:
        src_ds_id = pk_from_insert(
            conn.execute(
                recon_data_source.insert().values(
                    NAME="EXT_SQLITE_SRC",
                    ENV="DEV",
                    PURPOSE="SOURCE",
                    DB_TYPE="SQLITE",
                    FILE_PATH=str(ext_db),
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        )

        tpl_cfg = {
            "schema_version": 1,
            "file": {"sheet": "Sheet1", "header_row": 1, "data_start_row": 2},
            "fields": [
                {
                    "name": "INV_NO",
                    "label": "Số HĐ",
                    "excel": "INV_NO",
                    "db": "INV_NO",
                    "type": "text",
                    "required": True,
                },
                {
                    "name": "TX_DATE",
                    "label": "Ngày HĐ",
                    "excel": "TX_DATE",
                    "db": "TX_DATE",
                    "type": "date",
                    "required": True,
                },
                {
                    "name": "AMOUNT",
                    "label": "Số tiền",
                    "excel": "AMOUNT",
                    "db": "AMOUNT",
                    "type": "number",
                    "required": True,
                },
            ],
            "time_filter": {"excel_field": "TX_DATE", "db_column": "TX_DATE", "granularity": "date"},
            "db_source": {
                "kind": "table",
                "table": "SRC_INVOICES",
                "params": [
                    {"name": "p_from", "type": "datetime", "source": "user", "label": "Từ ngày", "required": True},
                    {"name": "p_to", "type": "datetime", "source": "user", "label": "Đến ngày", "required": True},
                ],
                "filters": [
                    {"param": "p_from", "column": "TX_DATE", "op": ">=", "cast": "trunc_day"},
                    {"param": "p_to", "column": "TX_DATE", "op": "<=", "cast": "trunc_day"},
                ],
            },
            "profiles": [
                {
                    "code": "BY_INV",
                    "name": "Theo số hóa đơn",
                    "is_default": True,
                    "group_by": ["INV_NO"],
                    "measures": [
                        {
                            "name": "SUM_AMT",
                            "label": "Tổng tiền",
                            "field": "AMOUNT",
                            "agg": "sum",
                            "compare": "abs_tol",
                            "tolerance": 0.01,
                        }
                    ],
                    "main_measure": "SUM_AMT",
                }
            ],
        }
        tmpl_id = pk_from_insert(
            conn.execute(
                recon_template.insert().values(
                    CODE="TPL_WH_RECON",
                    NAME="Đối soát Webhook Invoice",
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
                CONFIG_JSON=tpl_cfg,
                DATA_SOURCE_ID=src_ds_id,
                DRY_RUN_OK="Y",
                CREATED_BY="admin",
                CREATED_AT=now,
                ACTIVATED_AT=now,
            )
        )

    # 2. Create Dataset SALES_WH
    r_ds = create_dataset(
        admin,
        {
            "code": "SALES_WH",
            "name": "Sales Webhook Dataset",
            "default_write_mode": "UPSERT",
            "business_keys": ["INV_NO"],
            "partition_col": "TX_DATE",
            "columns": [
                {
                    "col_name": "INV_NO",
                    "label": "Số HĐ",
                    "data_type": "STRING",
                    "is_required": True,
                    "is_business_key": True,
                },
                {"col_name": "TX_DATE", "label": "Ngày HĐ", "data_type": "DATE", "is_required": True},
                {"col_name": "AMOUNT", "label": "Số tiền", "data_type": "NUMBER", "is_required": True},
            ],
        },
    )
    assert r_ds.ok and r_ds.data is not None
    ds_id = int(r_ds.data["id"])

    # 3. Create Integration Flow (WEBHOOK -> UPSERT -> TRIGGER_TEMPLATE_RUN)
    r_flow = create_integration_flow(
        admin,
        {
            "code": "FLOW_WH_SALES",
            "name": "Luồng Webhook Sales",
            "source_type": "WEBHOOK",
            "target_dataset_id": ds_id,
            "write_mode": "UPSERT",
            "dedup_policy": "LAST_WINS",
            "range_mode": "PAYLOAD_MIN_MAX",
            "source_config": {"records_json_path": "$.items"},
            "field_mapping": [
                {"source": "invoice_no", "target": "INV_NO"},
                {"source": "tx_date", "target": "TX_DATE"},
                {"source": "amount", "target": "AMOUNT"},
            ],
            "post_action_type": "TRIGGER_TEMPLATE_RUN",
            "post_action_config": {"template_id": tmpl_id},
        },
    )
    assert r_flow.ok and r_flow.data is not None
    flow_id = int(r_flow.data["id"])

    # 4. Create Inbound Webhook Endpoint & Outbound Webhook Subscription
    inbound_secret = "inbound-hmac-secret-xyz987"
    r_ep = create_webhook_endpoint(
        admin,
        {
            "code": "EP_SALES_PUSH",
            "name": "Cổng nhận Sales",
            "flow_id": flow_id,
            "auth_mode": "HMAC_SHA256",
            "secret": inbound_secret,
        },
    )
    assert r_ep.ok

    outbound_secret = "outbound-hmac-secret-abc123"
    r_sub = create_webhook_subscription(
        admin,
        {
            "code": "SUB_E2E_ALL",
            "name": "Nhận toàn bộ sự kiện E2E",
            "target_url": receiver_url,
            "events": ["INGEST_COMPLETED", "RECON_RUN_COMPLETED", "RECON_MISMATCH_DETECTED"],
            "secret": outbound_secret,
            "allow_private_net": True,
        },
    )
    assert r_sub.ok

    # 5. Send signed POST /api/v1/webhooks/EP_SALES_PUSH (INV_01=100 matches, INV_02=200 != 250 mismatch!)
    flask_app = Flask(__name__)
    flask_app.register_blueprint(webhook_bp)
    client = flask_app.test_client()

    body_bytes = json.dumps(
        {
            "items": [
                {"invoice_no": "INV_01", "tx_date": "2026-03-10", "amount": "100.00"},
                {"invoice_no": "INV_02", "tx_date": "2026-03-10", "amount": "200.00"},
            ]
        }
    ).encode("utf-8")
    ts_now = int(time.time())
    in_sig = sign_webhook_payload(inbound_secret, ts_now, body_bytes)

    http_resp = client.post(
        "/api/v1/webhooks/EP_SALES_PUSH",
        data=body_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": str(ts_now),
            "X-Webhook-Signature": in_sig,
            "Idempotency-Key": "evt-sales-001",
        },
    )
    assert http_resp.status_code == 202

    # 6. ReconWorker processes Inbox -> Dataset -> Recon Run -> Outbound HMAC deliveries!
    worker = ReconWorker(engine=engine)
    c1 = worker.run_integration_cycle()
    assert c1["inbox_processed"] == 1
    assert c1["outbox_delivered"] == 1  # INGEST_COMPLETED delivered!

    ran_job = worker.poll_once()
    assert ran_job is True  # Triggered Recon Run executed!

    c2 = worker.run_integration_cycle()
    assert c2["outbox_delivered"] == 2  # RECON_RUN_COMPLETED + RECON_MISMATCH_DETECTED delivered!

    assert [ev["json"]["event_type"] for ev in received] == [
        "INGEST_COMPLETED",
        "RECON_RUN_COMPLETED",
        "RECON_MISMATCH_DETECTED",
    ]

    # Verify every delivered event carries a valid HMAC-SHA256 signature!
    for req in received:
        ts_h = req["headers_ci"]["x-reconhub-timestamp"]
        sig_h = req["headers_ci"]["x-reconhub-signature"]
        valid, err = verify_webhook_hmac(outbound_secret, req["raw_body"], sig_h, ts_h, now_ts=int(ts_h))
        assert valid is True, err

    assert received[0]["json"]["data"]["inserted_rows"] == 2
    assert received[1]["json"]["data"]["cnt_matched"] == 1
    assert received[1]["json"]["data"]["cnt_mismatch"] == 1
    assert received[2]["json"]["data"]["discrepancy_count"] == 1

    with engine.connect() as conn:
        runs = conn.execute(select(recon_run)).mappings().all()
        assert len(runs) == 1
        assert runs[0]["STATUS"] == "DONE"

        outbox_all = conn.execute(select(recon_webhook_outbox)).mappings().all()
        assert len(outbox_all) == 3
        assert all(r["STATUS"] == "DELIVERED" for r in outbox_all)

    # 7. Send corrective webhook (INV_02 -> 250.00 matching DB) -> UPSERT updates INV_02 -> 0 discrepancies -> NO RECON_MISMATCH_DETECTED!
    received.clear()
    fix_bytes = json.dumps({"items": [{"invoice_no": "INV_02", "tx_date": "2026-03-10", "amount": "250.00"}]}).encode(
        "utf-8"
    )
    ts_fix = int(time.time())
    resp_fix = client.post(
        "/api/v1/webhooks/EP_SALES_PUSH",
        data=fix_bytes,
        headers={
            "Content-Type": "application/json",
            "X-Webhook-Timestamp": str(ts_fix),
            "X-Webhook-Signature": sign_webhook_payload(inbound_secret, ts_fix, fix_bytes),
            "Idempotency-Key": "evt-sales-002",
        },
    )
    assert resp_fix.status_code == 202

    worker.run_integration_cycle()
    assert worker.poll_once() is True
    worker.run_integration_cycle()

    assert [ev["json"]["event_type"] for ev in received] == [
        "INGEST_COMPLETED",
        "RECON_RUN_COMPLETED",
    ]
    assert received[0]["json"]["data"]["updated_rows"] == 1
    assert received[1]["json"]["data"]["cnt_matched"] == 2
    assert received[1]["json"]["data"]["discrepancy_count"] == 0


def test_prepare_sqlite_binds_preserves_midnight_upper_bound_for_datetime_and_date() -> None:
    import sqlite3

    from app.services.run_executor import _prepare_sqlite_binds

    binds = _prepare_sqlite_binds(
        {
            "p_from": datetime(2026, 3, 10, 0, 0, 0),
            "p_to": datetime(2026, 3, 10, 0, 0, 0),
            "range_to": datetime(2026, 3, 15, 0, 0, 0),
        }
    )
    assert binds["p_from"] == "2026-03-10"
    assert binds["p_to"] == "2026-03-10 00:00:00"
    assert binds["range_to"] == "2026-03-15 00:00:00"

    # Verify exact-midnight [p_from, p_to] matches both DATE ('2026-03-10') and DATETIME ('2026-03-10 00:00:00')
    # while excluding '2026-03-10 00:00:01'
    sq = sqlite3.connect(":memory:")
    sq.execute("CREATE TABLE T (ID TEXT, DT TEXT)")
    sq.executemany(
        "INSERT INTO T VALUES (?, ?)",
        [
            ("DATE_ONLY", "2026-03-10"),
            ("DT_MIDNIGHT", "2026-03-10 00:00:00"),
            ("DT_AFTER", "2026-03-10 00:00:01"),
            ("DT_BEFORE", "2026-03-09 23:59:59"),
        ],
    )
    matched = [
        r[0]
        for r in sq.execute(
            "SELECT ID FROM T WHERE DT >= :p_from AND DT <= :p_to ORDER BY ID",
            binds,
        ).fetchall()
    ]
    sq.close()
    assert matched == ["DATE_ONLY", "DT_MIDNIGHT"]
