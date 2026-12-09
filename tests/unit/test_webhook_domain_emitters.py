"""Tests hành vi phát Domain Events cho Report Export & Batch Run — Task 125 Bước 3 & 5.

Kiểm chứng đơn vị (monkeypatch) và tích hợp E2E thật vào SQLite + Outbox + HTTP delivery:
- execute_export thành công (DONE) phát REPORT_EXPORT_READY trong cùng transaction kèm đủ payload & download_path.
- execute_export bị hủy giữa chừng KHÔNG phát REPORT_EXPORT_READY.
- _fail_export / execute_export lỗi (FAILED) phát REPORT_EXPORT_FAILED trong cùng transaction.
- _fail_export trên export đã CANCELLED KHÔNG phát REPORT_EXPORT_FAILED.
- sync_batch_status chuyển trạng thái sang hoàn tất (DONE / PARTIAL) phát BATCH_RUN_COMPLETED đúng 1 lần,
  và gọi lại trên batch đã xong KHÔNG phát lặp.
- Lỗi bất ngờ từ emit_outbound_event không làm hỏng luồng execute_export, _fail_export hay sync_batch_status.
- E2E thật (TC-FN-07 & TC-FN-08): không mock emitter, chạy thẳng vào SQLite + Subscription + Outbox + deliver_pending_outbox.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from unittest.mock import patch

from sqlalchemy import select, text, update

from app.core.config import build_public_url, get_settings
from app.db.metadata import (
    recon_batch_run,
    recon_batch_run_item,
    recon_report,
    recon_rpt_export,
    recon_webhook_outbox,
)
from app.schemas.errors import ErrorCode, ServiceError
from tests.unit.test_batch_run_service import (
    _make_data_source,
    _make_def,
    _make_template,
    admin_ctx,
    batch_run_env,
)
from tests.unit.test_batch_run_service import (
    operator_ctx as batch_operator_ctx,
)
from tests.unit.test_report_export_queue import (
    ROWS,
    _done_run,
    _mock_stream_conn,
    _request,
    export_env,
)
from tests.unit.test_report_run_execute import operator_ctx, run_env

__all__ = [
    "admin_ctx",
    "batch_operator_ctx",
    "batch_run_env",
    "export_env",
    "operator_ctx",
    "run_env",
]


def _make_recorder() -> tuple[list[dict[str, Any]], Any]:
    calls: list[dict[str, Any]] = []

    def _fake_emit(
        event_type: str,
        event_key: str | None,
        payload: dict[str, Any],
        *,
        template_id: int | None = None,
        dataset_id: int | None = None,
        conn: Any = None,
        engine: Any = None,
    ) -> int:
        calls.append(
            {
                "event_type": event_type,
                "event_key": event_key,
                "payload": dict(payload),
                "template_id": template_id,
                "dataset_id": dataset_id,
                "conn": conn,
                "in_tx": bool(conn is not None and conn.in_transaction()),
                "engine": engine,
            }
        )
        return 1

    return calls, _fake_emit


class TestReportExportDomainEvents:
    def test_execute_export_done_emits_report_export_ready(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "XLSX").data

        with export_env["engine"].connect() as conn:
            rpt_row = (
                conn.execute(
                    select(recon_report.c.CODE, recon_report.c.NAME).where(
                        recon_report.c.ID == export_env["report_id"]
                    )
                )
                .mappings()
                .one()
            )

        ora_conn, _ = _mock_stream_conn(ROWS)
        with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
            result = execute_export(exp["id"], engine=export_env["engine"])

        assert result["status"] == "DONE"
        assert len(calls) == 1
        ev = calls[0]
        assert ev["event_type"] == "REPORT_EXPORT_READY"
        assert ev["event_key"] == f"report-export-{exp['id']}"
        assert ev["conn"] is not None
        assert ev["in_tx"] is True

        payload = ev["payload"]
        assert payload["export_id"] == exp["id"]
        assert payload["run_id"] == run["id"]
        assert payload["report_id"] == export_env["report_id"]
        assert payload["report_code"] == str(rpt_row["CODE"])
        assert payload["report_name"] == str(rpt_row["NAME"])
        assert payload["format"] == "XLSX"
        assert payload["row_count"] == len(ROWS)
        assert payload["part_count"] == 1
        assert payload["file_size"] == result["file_size"]
        assert payload["file_size"] > 0
        assert payload["created_by"] == operator_ctx.username
        expected_url = build_public_url(f"/download/report-export/{exp['id']}")
        assert payload["download_path"] == expected_url
        assert payload["download_path"].startswith(("http://", "https://"))

    def test_execute_export_zip_split_emits_zip_format_and_part_count(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "CSV").data

        ora_conn, _ = _mock_stream_conn(ROWS)
        with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
            result = execute_export(exp["id"], max_rows_per_file=2, engine=export_env["engine"])

        assert result["status"] == "DONE"
        assert result["format"] == "ZIP"
        assert result["part_count"] == 2
        assert len(calls) == 1
        payload = calls[0]["payload"]
        assert payload["format"] == "ZIP"
        assert payload["part_count"] == 2
        assert payload["row_count"] == len(ROWS)
        assert payload["download_path"] == build_public_url(f"/download/report-export/{exp['id']}")

    def test_execute_export_ready_uses_configured_public_base_url(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://reconhub.company.vn/")
        get_settings.cache_clear()
        try:
            run = _done_run(operator_ctx, export_env)
            exp = _request(operator_ctx, export_env, run["id"], "XLSX").data

            ora_conn, _ = _mock_stream_conn(ROWS)
            with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
                result = execute_export(exp["id"], engine=export_env["engine"])

            assert result["status"] == "DONE"
            assert len(calls) == 1
            assert (
                calls[0]["payload"]["download_path"]
                == f"https://reconhub.company.vn/download/report-export/{exp['id']}"
            )
        finally:
            get_settings.cache_clear()

    def test_execute_export_ready_falls_back_to_localhost_dash_port_when_public_base_url_empty(
        self, export_env, operator_ctx, monkeypatch
    ):
        from app.services.report_export import execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)
        monkeypatch.setenv("PUBLIC_BASE_URL", "")
        monkeypatch.setenv("DASH_PORT", "8050")
        get_settings.cache_clear()
        try:
            run = _done_run(operator_ctx, export_env)
            exp = _request(operator_ctx, export_env, run["id"], "XLSX").data

            ora_conn, _ = _mock_stream_conn(ROWS)
            with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
                result = execute_export(exp["id"], engine=export_env["engine"])

            assert result["status"] == "DONE"
            assert len(calls) == 1
            assert (
                calls[0]["payload"]["download_path"]
                == f"http://localhost:8050/download/report-export/{exp['id']}"
            )
        finally:
            get_settings.cache_clear()

    def test_execute_export_cancelled_does_not_emit_ready(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import cancel_export, execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "CSV").data
        assert cancel_export(operator_ctx, exp["id"]).ok

        ora_conn, _ = _mock_stream_conn(ROWS)
        with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
            result = execute_export(exp["id"], engine=export_env["engine"])

        assert result["status"] == "CANCELLED"
        assert calls == []

    def test_fail_export_emits_report_export_failed(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import _fail_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "XLSX").data

        with export_env["engine"].connect() as conn:
            rpt_row = (
                conn.execute(
                    select(recon_report.c.CODE, recon_report.c.NAME).where(
                        recon_report.c.ID == export_env["report_id"]
                    )
                )
                .mappings()
                .one()
            )

        _fail_export(
            export_env["engine"],
            exp["id"],
            ServiceError(ErrorCode.INTERNAL_ERROR, "Lỗi kết nối Oracle khi truy xuất dữ liệu"),
        )

        assert len(calls) == 1
        ev = calls[0]
        assert ev["event_type"] == "REPORT_EXPORT_FAILED"
        assert ev["event_key"] == f"report-export-{exp['id']}"
        assert ev["conn"] is not None
        assert ev["in_tx"] is True

        payload = ev["payload"]
        assert payload["export_id"] == exp["id"]
        assert payload["run_id"] == run["id"]
        assert payload["report_id"] == export_env["report_id"]
        assert payload["report_code"] == str(rpt_row["CODE"])
        assert payload["report_name"] == str(rpt_row["NAME"])
        assert payload["format"] == "XLSX"
        assert "Oracle" in payload["error_message"]
        assert payload["created_by"] == operator_ctx.username

    def test_execute_export_service_error_emits_report_export_failed(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "CSV").data

        with patch(
            "app.services.report_source.open_source_connection",
            side_effect=ServiceError(ErrorCode.DS_CONNECT_FAILED, "Không kết nối được nguồn"),
        ):
            result = execute_export(exp["id"], engine=export_env["engine"])

        assert result["status"] == "FAILED"
        assert len(calls) == 1
        assert calls[0]["event_type"] == "REPORT_EXPORT_FAILED"
        assert calls[0]["event_key"] == f"report-export-{exp['id']}"
        assert calls[0]["payload"]["export_id"] == exp["id"]
        assert "Không kết nối được nguồn" in calls[0]["payload"]["error_message"]

    def test_fail_export_on_cancelled_does_not_emit_failed(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import _fail_export, cancel_export

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.report_export.emit_outbound_event", fake_emit)

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "XLSX").data
        assert cancel_export(operator_ctx, exp["id"]).ok

        _fail_export(
            export_env["engine"],
            exp["id"],
            ServiceError(ErrorCode.INTERNAL_ERROR, "Lỗi sau khi hủy"),
        )

        assert calls == []

    def test_export_resilient_when_emitter_raises(self, export_env, operator_ctx, monkeypatch):
        from app.services.report_export import _fail_export, execute_export

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise RuntimeError("webhook bus unexpected failure")

        monkeypatch.setattr("app.services.report_export.emit_outbound_event", _boom)

        run = _done_run(operator_ctx, export_env)
        exp1 = _request(operator_ctx, export_env, run["id"], "CSV", force=True).data
        ora_conn, _ = _mock_stream_conn(ROWS)
        with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
            done_res = execute_export(exp1["id"], engine=export_env["engine"])
        assert done_res["status"] == "DONE"

        exp2 = _request(operator_ctx, export_env, run["id"], "XLSX", force=True).data
        _fail_export(export_env["engine"], exp2["id"], ServiceError(ErrorCode.INTERNAL_ERROR, "Lỗi thử nghiệm"))
        with export_env["engine"].connect() as conn:
            st = conn.execute(
                select(recon_rpt_export.c.STATUS).where(recon_rpt_export.c.ID == exp2["id"])
            ).scalar_one()
        assert st == "FAILED"


def _seed_running_batch(
    engine: Any,
    admin_ctx: Any,
    operator_ctx: Any,
    item_statuses: list[str],
    code: str = "BATCH_WH",
) -> int:
    from app.services.batch_def import activate_batch_def
    from app.services.batch_run import create_batch_run

    ds_id = _make_data_source(engine)
    def_items = []
    for idx in range(len(item_statuses)):
        tid = _make_template(engine, f"{code}_T{idx + 1}", ds_id=ds_id)
        def_items.append(
            {
                "template_id": tid,
                "data_source_id": ds_id,
                "file_pattern": f"{code}_T{idx + 1}_*.xlsx",
                "seq_no": idx + 1,
                "priority": idx + 1,
                "multi_file": "N",
                "is_required": "Y",
                "params_override": {"p_ky": "{ky.thang}"},
            }
        )
    bdef = _make_def(engine, admin_ctx, code=code, items=def_items)
    assert activate_batch_def(admin_ctx, bdef["id"]).ok is True
    created = create_batch_run(operator_ctx, bdef["id"], "2026-03")
    assert created.ok, created.message
    batch_id = int(created.data["id"])
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        conn.execute(
            update(recon_batch_run)
            .where(recon_batch_run.c.ID == batch_id)
            .values(STATUS="RUNNING", STARTED_AT=now)
        )
        rows = (
            conn.execute(
                select(recon_batch_run_item.c.ID)
                .where(recon_batch_run_item.c.BATCH_RUN_ID == batch_id)
                .order_by(recon_batch_run_item.c.ID)
            )
            .scalars()
            .all()
        )
        for item_id, st in zip(rows, item_statuses, strict=True):
            conn.execute(
                update(recon_batch_run_item)
                .where(recon_batch_run_item.c.ID == int(item_id))
                .values(STATUS=st)
            )
    return batch_id


class TestBatchRunDomainEvents:
    def test_sync_batch_status_done_emits_once_and_no_duplicate_on_resync(
        self, batch_run_env, admin_ctx, batch_operator_ctx, monkeypatch
    ):
        from app.services.batch_run import sync_batch_status

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.batch_run.emit_outbound_event", fake_emit)

        batch_id = _seed_running_batch(batch_run_env, admin_ctx, batch_operator_ctx, ["DONE", "DONE"], code="B_DONE")

        res1 = sync_batch_status(batch_run_env, batch_id)
        assert res1["status"] == "DONE"
        assert len(calls) == 1

        ev = calls[0]
        assert ev["event_type"] == "BATCH_RUN_COMPLETED"
        assert ev["event_key"] == f"batch-run-{batch_id}"
        assert ev["conn"] is not None
        assert ev["in_tx"] is True

        payload = ev["payload"]
        assert payload["batch_id"] == batch_id
        assert payload["status"] == "DONE"
        assert payload["period_from"] is not None
        assert payload["period_to"] is not None
        assert payload["total_items"] == 2
        assert payload["done_items"] == 2
        assert payload["failed_items"] == 0
        assert payload["created_by"] == batch_operator_ctx.username

        # Gọi lại sync trên batch đã DONE không được phát lặp
        res2 = sync_batch_status(batch_run_env, batch_id)
        assert res2["status"] == "DONE"
        assert len(calls) == 1

    def test_sync_batch_status_partial_emits_once_with_failed_items(
        self, batch_run_env, admin_ctx, batch_operator_ctx, monkeypatch
    ):
        from app.services.batch_run import sync_batch_status

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.batch_run.emit_outbound_event", fake_emit)

        batch_id = _seed_running_batch(
            batch_run_env, admin_ctx, batch_operator_ctx, ["DONE", "FAILED"], code="B_PARTIAL"
        )

        res1 = sync_batch_status(batch_run_env, batch_id)
        assert res1["status"] == "PARTIAL"
        assert len(calls) == 1

        payload = calls[0]["payload"]
        assert payload["batch_id"] == batch_id
        assert payload["status"] == "PARTIAL"
        assert payload["total_items"] == 2
        assert payload["done_items"] == 1
        assert payload["failed_items"] == 1
        assert payload["created_by"] == batch_operator_ctx.username

        # Gọi lại sync trên batch đã PARTIAL không được phát lặp
        res2 = sync_batch_status(batch_run_env, batch_id)
        assert res2["status"] == "PARTIAL"
        assert len(calls) == 1

    def test_sync_batch_status_still_running_does_not_emit(
        self, batch_run_env, admin_ctx, batch_operator_ctx, monkeypatch
    ):
        from app.services.batch_run import sync_batch_status

        calls, fake_emit = _make_recorder()
        monkeypatch.setattr("app.services.batch_run.emit_outbound_event", fake_emit)

        batch_id = _seed_running_batch(
            batch_run_env, admin_ctx, batch_operator_ctx, ["DONE", "RUNNING"], code="B_RUN"
        )

        res = sync_batch_status(batch_run_env, batch_id)
        assert res["status"] == "RUNNING"
        assert calls == []

    def test_sync_batch_status_resilient_when_emitter_raises(
        self, batch_run_env, admin_ctx, batch_operator_ctx, monkeypatch
    ):
        from app.services.batch_run import sync_batch_status

        def _boom(*args: Any, **kwargs: Any) -> int:
            raise RuntimeError("webhook bus unexpected failure")

        monkeypatch.setattr("app.services.batch_run.emit_outbound_event", _boom)

        batch_id = _seed_running_batch(
            batch_run_env, admin_ctx, batch_operator_ctx, ["DONE"], code="B_RESILIENT"
        )

        res = sync_batch_status(batch_run_env, batch_id)
        assert res["status"] == "DONE"
        with batch_run_env.connect() as conn:
            st = conn.execute(
                text("SELECT STATUS FROM RECON_BATCH_RUN WHERE ID = :id"), {"id": batch_id}
            ).scalar_one()
        assert st == "DONE"


class _FakeHTTPResponse:
    def __init__(self, status: int = 200, body: bytes = b'{"ok":true}') -> None:
        self.status = status
        self._body = body

    def getcode(self) -> int:
        return self.status

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        return None


class _RecordingHTTPFetcher:
    def __init__(self, status: int = 200, body: bytes = b'{"ok":true}') -> None:
        self.status = status
        self.body = body
        self.requests: list[dict[str, Any]] = []

    def open(self, req: Any, timeout: int = 10) -> _FakeHTTPResponse:
        raw_bytes = bytes(req.data) if req.data is not None else b""
        parsed_body: Any = None
        if raw_bytes:
            parsed_body = json.loads(raw_bytes.decode("utf-8"))
        self.requests.append(
            {
                "url": str(req.full_url),
                "headers": {str(k).lower(): str(v) for k, v in req.header_items()},
                "raw_body": raw_bytes,
                "json": parsed_body,
                "timeout": timeout,
            }
        )
        return _FakeHTTPResponse(status=self.status, body=self.body)


def _private_test_resolver(_host: str, _port: int | None) -> list[str]:
    return ["10.20.30.40"]


def _bind_real_webhook_engine(monkeypatch: Any, engine: Any) -> None:
    from app.services.webhook_outbound import invalidate_webhook_subscription_cache

    monkeypatch.setattr("app.db.engine.get_recon_engine", lambda: engine)
    monkeypatch.setattr("app.services.webhook_outbound.get_recon_engine", lambda: engine)
    invalidate_webhook_subscription_cache()


class TestWebhookDomainEmittersE2E:
    """Kiểm chứng E2E thật (không mock emit_outbound_event) cho Report Export & Batch Run."""

    def test_tc_fn_07_report_export_ready_e2e_delivery(self, export_env, admin_ctx, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export
        from app.services.webhook_outbound import create_webhook_subscription, deliver_pending_outbox

        engine = export_env["engine"]
        report_id_1 = int(export_env["report_id"])
        _bind_real_webhook_engine(monkeypatch, engine)

        sub_teams = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_RPT_TEAMS",
                "name": "Teams báo cáo doanh thu",
                "target_url": "https://hooks.internal.local/teams",
                "events": ["REPORT_EXPORT_READY"],
                "event_filter": {"report_id": report_id_1},
                "payload_mode": "TEAMS_CARD",
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_teams.ok, sub_teams.message

        sub_other = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_RPT_OTHER",
                "name": "Webhook báo cáo khác",
                "target_url": "https://hooks.internal.local/other",
                "events": ["REPORT_EXPORT_READY"],
                "event_filter": {"report_id": 999999},
                "payload_mode": "STANDARD",
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_other.ok, sub_other.message

        sub_custom = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_RPT_CUSTOM",
                "name": "Custom JSON báo cáo",
                "target_url": "https://hooks.internal.local/custom",
                "events": ["REPORT_EXPORT_READY"],
                "payload_mode": "CUSTOM_JSON",
                "payload_template": '{"file": "{{data.report_code}}", "rows": {{data.row_count | 0}}, "url": "{{data.download_path}}"}',
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_custom.ok, sub_custom.message

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "XLSX").data

        with engine.connect() as conn:
            rpt_row = (
                conn.execute(select(recon_report.c.CODE, recon_report.c.NAME).where(recon_report.c.ID == report_id_1))
                .mappings()
                .one()
            )
        report_code = str(rpt_row["CODE"])

        ora_conn, _ = _mock_stream_conn(ROWS)
        with patch("app.services.report_source.open_source_connection", return_value=ora_conn):
            result = execute_export(exp["id"], engine=engine)
        assert result["status"] == "DONE"

        with engine.connect() as conn:
            outbox_rows = (
                conn.execute(select(recon_webhook_outbox).order_by(recon_webhook_outbox.c.ID.asc()))
                .mappings()
                .all()
            )

        teams_id = int(sub_teams.data["id"])
        other_id = int(sub_other.data["id"])
        custom_id = int(sub_custom.data["id"])

        teams_rows = [r for r in outbox_rows if int(r["SUBSCRIPTION_ID"]) == teams_id]
        other_rows = [r for r in outbox_rows if int(r["SUBSCRIPTION_ID"]) == other_id]
        custom_rows = [r for r in outbox_rows if int(r["SUBSCRIPTION_ID"]) == custom_id]

        # Không bị bắn trùng bởi AUDIT.RECON_RPT_EXPORT.* và lọc report_id chính xác
        assert len(teams_rows) == 1
        assert teams_rows[0]["EVENT_TYPE"] == "REPORT_EXPORT_READY"
        assert len(other_rows) == 0
        assert len(custom_rows) == 1
        assert custom_rows[0]["EVENT_TYPE"] == "REPORT_EXPORT_READY"
        assert len(outbox_rows) == 2

        fake_opener = _RecordingHTTPFetcher(status=200)
        stats = deliver_pending_outbox(
            allow_loopback_for_test=True,
            opener=fake_opener,
            resolver=_private_test_resolver,
            engine=engine,
        )
        assert stats == {"claimed": 2, "delivered": 2, "retried": 0, "dead_letter": 0}

        with engine.connect() as conn:
            delivered_rows = (
                conn.execute(select(recon_webhook_outbox).order_by(recon_webhook_outbox.c.ID.asc()))
                .mappings()
                .all()
            )
        assert all(r["STATUS"] == "DELIVERED" and r["LAST_HTTP_STATUS"] == 200 for r in delivered_rows)

        by_url = {req["url"]: req for req in fake_opener.requests}
        assert set(by_url.keys()) == {
            "https://hooks.internal.local/teams",
            "https://hooks.internal.local/custom",
        }

        expected_download_url = build_public_url(f"/download/report-export/{exp['id']}")
        assert expected_download_url.startswith(("http://", "https://"))

        teams_body = by_url["https://hooks.internal.local/teams"]["json"]
        assert teams_body["@type"] == "MessageCard"
        assert report_code in teams_body["title"]
        assert report_code in teams_body["text"]
        assert str(len(ROWS)) in teams_body["text"]
        assert expected_download_url in teams_body["text"]

        custom_body = by_url["https://hooks.internal.local/custom"]["json"]
        assert custom_body == {
            "file": report_code,
            "rows": len(ROWS),
            "url": expected_download_url,
        }

    def test_report_export_failed_e2e_delivery(self, export_env, admin_ctx, operator_ctx, monkeypatch):
        from app.services.report_export import execute_export
        from app.services.webhook_outbound import create_webhook_subscription, deliver_pending_outbox

        engine = export_env["engine"]
        report_id_1 = int(export_env["report_id"])
        _bind_real_webhook_engine(monkeypatch, engine)

        sub_fail = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_RPT_FAIL",
                "name": "Cảnh báo lỗi xuất báo cáo",
                "target_url": "https://hooks.internal.local/export-fail",
                "events": ["REPORT_EXPORT_FAILED"],
                "event_filter": {"report_id": report_id_1},
                "payload_mode": "TEAMS_CARD",
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_fail.ok, sub_fail.message

        sub_fail_other = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_RPT_FAIL_OTHER",
                "name": "Cảnh báo lỗi báo cáo khác",
                "target_url": "https://hooks.internal.local/export-fail-other",
                "events": ["REPORT_EXPORT_FAILED"],
                "event_filter": {"report_id": 999999},
                "payload_mode": "STANDARD",
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_fail_other.ok, sub_fail_other.message

        run = _done_run(operator_ctx, export_env)
        exp = _request(operator_ctx, export_env, run["id"], "CSV").data

        with engine.connect() as conn:
            report_code = str(
                conn.execute(select(recon_report.c.CODE).where(recon_report.c.ID == report_id_1)).scalar_one()
            )

        with patch(
            "app.services.report_source.open_source_connection",
            side_effect=ServiceError(ErrorCode.DS_CONNECT_FAILED, "Không kết nối được nguồn Oracle"),
        ):
            result = execute_export(exp["id"], engine=engine)
        assert result["status"] == "FAILED"

        with engine.connect() as conn:
            outbox_rows = conn.execute(select(recon_webhook_outbox)).mappings().all()
        assert len(outbox_rows) == 1
        assert int(outbox_rows[0]["SUBSCRIPTION_ID"]) == int(sub_fail.data["id"])
        assert outbox_rows[0]["EVENT_TYPE"] == "REPORT_EXPORT_FAILED"

        fake_opener = _RecordingHTTPFetcher(status=200)
        stats = deliver_pending_outbox(
            allow_loopback_for_test=True,
            opener=fake_opener,
            resolver=_private_test_resolver,
            engine=engine,
        )
        assert stats == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}
        assert len(fake_opener.requests) == 1
        body = fake_opener.requests[0]["json"]
        assert body["@type"] == "MessageCard"
        assert body["themeColor"] == "D13438"
        assert report_code in body["title"]
        assert "Không kết nối được nguồn Oracle" in body["text"]

    def test_tc_fn_08_batch_run_completed_e2e_delivery_and_no_duplicate(
        self, batch_run_env, admin_ctx, batch_operator_ctx, monkeypatch
    ):
        from app.services.batch_run import sync_batch_status
        from app.services.webhook_outbound import create_webhook_subscription, deliver_pending_outbox

        _bind_real_webhook_engine(monkeypatch, batch_run_env)

        sub_slack = create_webhook_subscription(
            admin_ctx,
            {
                "code": "SUB_BATCH_SLACK",
                "name": "Slack thông báo bộ đối soát",
                "target_url": "https://hooks.internal.local/slack",
                "events": ["BATCH_RUN_COMPLETED"],
                "payload_mode": "SLACK_CHAT",
                "allow_private_net": True,
            },
            allow_loopback_for_test=True,
            resolver=_private_test_resolver,
        )
        assert sub_slack.ok, sub_slack.message

        batch_id = _seed_running_batch(
            batch_run_env, admin_ctx, batch_operator_ctx, ["DONE", "DONE"], code="B_E2E_SLACK"
        )

        with batch_run_env.connect() as conn:
            batch_name = str(
                conn.execute(select(recon_batch_run.c.NAME).where(recon_batch_run.c.ID == batch_id)).scalar_one()
            )

        res1 = sync_batch_status(batch_run_env, batch_id)
        assert res1["status"] == "DONE"

        with batch_run_env.connect() as conn:
            outbox_rows = conn.execute(select(recon_webhook_outbox)).mappings().all()
        assert len(outbox_rows) == 1
        ob = outbox_rows[0]
        assert int(ob["SUBSCRIPTION_ID"]) == int(sub_slack.data["id"])
        assert ob["EVENT_TYPE"] == "BATCH_RUN_COMPLETED"
        assert ob["EVENT_KEY"] == f"batch-run-{batch_id}"
        assert ob["STATUS"] == "PENDING"
        assert ob["PAYLOAD_JSON"]["data"]["batch_id"] == batch_id
        assert ob["PAYLOAD_JSON"]["data"]["done_items"] == 2
        assert ob["PAYLOAD_JSON"]["data"]["total_items"] == 2
        assert ob["PAYLOAD_JSON"]["data"]["failed_items"] == 0

        fake_opener = _RecordingHTTPFetcher(status=200)
        stats = deliver_pending_outbox(
            allow_loopback_for_test=True,
            opener=fake_opener,
            resolver=_private_test_resolver,
            engine=batch_run_env,
        )
        assert stats == {"claimed": 1, "delivered": 1, "retried": 0, "dead_letter": 0}
        assert len(fake_opener.requests) == 1

        slack_req = fake_opener.requests[0]
        assert slack_req["url"] == "https://hooks.internal.local/slack"
        assert slack_req["headers"]["x-reconhub-event"] == "BATCH_RUN_COMPLETED"
        slack_text = slack_req["json"]["text"]
        assert "[ReconHub]" in slack_text
        assert "BATCH_RUN_COMPLETED" in slack_text
        assert "DONE" in slack_text
        assert batch_name in slack_text
        assert "2026-03" in slack_text

        with batch_run_env.connect() as conn:
            delivered_row = (
                conn.execute(select(recon_webhook_outbox).where(recon_webhook_outbox.c.ID == ob["ID"]))
                .mappings()
                .one()
            )
        assert delivered_row["STATUS"] == "DELIVERED"
        assert delivered_row["LAST_HTTP_STATUS"] == 200

        # Gọi lại sync_batch_status trên batch đã DONE không được tạo bản tin outbox lặp
        res2 = sync_batch_status(batch_run_env, batch_id)
        assert res2["status"] == "DONE"

        with batch_run_env.connect() as conn:
            total_outbox = conn.execute(select(recon_webhook_outbox.c.ID)).all()
        assert len(total_outbox) == 1

        stats_again = deliver_pending_outbox(
            allow_loopback_for_test=True,
            opener=fake_opener,
            resolver=_private_test_resolver,
            engine=batch_run_env,
        )
        assert stats_again == {"claimed": 0, "delivered": 0, "retried": 0, "dead_letter": 0}
